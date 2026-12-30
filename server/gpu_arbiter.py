# -*- coding: utf-8 -*-
"""单一 GPU 资源仲裁器（text / MOSS / Qwen-Image 2.1 / MiniMax H3 共用 8GB 卡）。

第一原理：这台机器只有一张 8GB 卡，四模型共用它是**一个不可分割的资源**。
所有「让谁上卡 / 让谁下卡 / 杀谁 / 卸谁 / 切模式」都必须先拿到这里的租约。

不变量
  I1 单一独占：任一时刻只有一种独占租约（moss / qwen21 / h3 / switching），
     或若干文本共享租约（text）；两者互斥。
  I2 预算先于动作：加载前用新鲜 nvidia-smi 计算可支配显存 >= 峰值预算 + 余量
     （api.vram_gate）；nvidia-smi 失败即拒绝（fail-closed）。
  I3 动作经租约：任务执行、手动/自动/空闲切换、取消清理、启动/停止/卸载进程，
     全部先拿同一租约；无租约只读探测。
  I4 取消 = 停 GPU：取消/超时先 interrupt / delete + 等终态 + /free + 校验，
     确认后才释放独占租约（由 media_gen.cancel_prompt / run_h3 完成，租约在本类）。
  I5 权威状态来自本类（带 generation）；端口/显存探测只是 observed。
  I6 失败收敛：切换失败/超时落确定终态并尽力回滚到上一个引擎。
  I7 文本共享：并发 agent/chat 共享 text 租约；切走时等它们结束。
  I8 无第二路径：直连 /api/image、队列 worker、H3 都走 media_lease。

用法（wb_api 内）：
  ARBITER = _arb()
  async with ARBITER.text_lease(owner): ...
  async with ARBITER.media_lease(engine, owner):       # engine in moss/qwen21/h3
      await ARBITER.ensure_engine(engine)               # 停冲突/释放/预算/拉起
      ... 提交 prompt、等结果 ...
  res = await ARBITER.switch("text"|"image", engine=None)   # 同 switch_mode 返回形状
"""
import asyncio
import json
import time
import uuid
from pathlib import Path

import aiohttp


class GpuBusy(Exception):
    def __init__(self, message, code="E_BUSY"):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


class GpuError(Exception):
    def __init__(self, message, code="E_GPU"):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


TEXT_ENGINE = "text"
MEDIA_ENGINES = ("moss", "qwen21", "h3")
ALL_MEDIA_PORTS = (8192, 8191, 8193, 8188)


def _port_of(base):
    try:
        return int(str(base).rstrip("/").rsplit(":", 1)[-1])
    except Exception:
        return None


def _parse_mb(v):
    try:
        return int(float(str(v).strip()))
    except Exception:
        return 0


class _MediaLease(object):
    def __init__(self, arb, engine, owner):
        self.arb = arb
        self.engine = engine
        self.owner = owner
        self.handle = None
        self.lid = None

    async def __aenter__(self):
        await self.arb._acquire_exclusive(self.engine, self.owner)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.arb._release_exclusive(self.engine, self.owner)
        return False


class _TextLease(object):
    def __init__(self, arb, owner):
        self.arb = arb
        self.owner = owner
        self.lid = None

    async def __aenter__(self):
        self.lid = await self.arb._acquire_text(self.owner)
        return self

    async def __aexit__(self, exc_type, exc, tb):
        await self.arb._release_text(self.lid)
        return False


class GpuArbiter(object):
    def __init__(self, api):
        self.api = api
        self._cond = None
        self._exclusive = None      # {"engine","owner","since"}
        self._text = {}             # lease_id -> {"owner","since"}
        self._switching = False
        self._gen = 0
        self._resident = None       # 模型仍在卡的媒体引擎（供 vram_gate 判断白名单）
        self._active = None         # 最近一次确认的引擎
        self._hold_until = 0.0
        self._last_image_at = 0.0
        self._last_error = ""
        self._last_error_code = ""
        self._load_state()

    # ------------------------------------------------ 持久化
    def _state_path(self):
        api = self.api
        try:
            root = Path(api.CFG.get("_state") or (api.ROOT / "state"))
        except Exception:
            root = Path(api.ROOT) / "state"
        return root / "gpu_arbiter.json"

    def _load_state(self):
        try:
            p = self._state_path()
            if p.is_file():
                d = json.loads(p.read_text(encoding="utf-8"))
                now = time.time()
                hu = float(d.get("hold_until") or 0)
                self._hold_until = hu if hu > now else 0.0
                la = float(d.get("last_image_at") or 0)
                self._last_image_at = la if (now - la) < 86400 else 0.0
                try:
                    if hasattr(self.api, "_IDLE") and isinstance(self.api._IDLE, dict):
                        self.api._IDLE["hold_until"] = self._hold_until
                        if self._last_image_at:
                            self.api._IDLE["last_image_at"] = self._last_image_at
                except Exception:
                    pass
        except Exception:
            pass

    def save_state(self):
        try:
            p = self._state_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            data = {
                "hold_until": self.hold_until(),
                "last_image_at": self._last_image_at,
                "generation": self._gen,
                "updated": time.time(),
            }
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
        except Exception:
            pass

    # ------------------------------------------------ 基础查询
    def _cond_obj(self):
        if self._cond is None:
            self._cond = asyncio.Condition()
        return self._cond

    def hold_until(self):
        try:
            hu = float(self.api._IDLE.get("hold_until") or 0)
            if hu:
                self._hold_until = hu
        except Exception:
            pass
        return self._hold_until

    def set_hold(self, seconds):
        try:
            sec = float(seconds)
        except Exception:
            sec = 0.0
        self._hold_until = (time.time() + sec) if sec > 0 else 0.0
        try:
            self.api._IDLE["hold_until"] = self._hold_until
        except Exception:
            pass
        self.save_state()
        return self._hold_until

    def touch_image_activity(self):
        self._last_image_at = time.time()
        try:
            self.api._IDLE["last_image_at"] = self._last_image_at
        except Exception:
            pass
        self.save_state()

    def status(self):
        # 只暴露资源层面的只读摘要；不暴露任务 id/owner/最近错误（可能是进程路径），
        # 因为 /api/mode 属公网只读白名单（红队 RT-09）。
        return {
            "switching": self._switching,
            "exclusive": ({"engine": self._exclusive.get("engine")}
                          if self._exclusive else None),
            "text_active": len(self._text),
            "resident": self._resident,
            "active": self._active,
            "generation": self._gen,
            "hold_until": self.hold_until(),
        }

    def has_lease(self):
        return bool(self._exclusive or self._text or self._switching)

    def busy_reason(self):
        if self._switching:
            return "正在切换引擎"
        if self._exclusive:
            e = self._exclusive.get("engine") or "?"
            return "有%s任务正在占用 GPU（%s）" % (
                {"moss": "生图", "qwen21": "生图", "h3": "视频"}.get(e, e),
                self._exclusive.get("owner") or "?")
        if self._text:
            return "有文本任务正在执行（%d 个）" % len(self._text)
        return ""

    def text_active(self):
        return len(self._text)

    def exclusive_engine(self):
        return self._exclusive.get("engine") if self._exclusive else None

    # ------------------------------------------------ 租约：文本（共享）
    async def _acquire_text(self, owner):
        cond = self._cond_obj()
        async with cond:
            while self._exclusive is not None or self._switching:
                await cond.wait()
            lid = uuid.uuid4().hex
            self._text[lid] = {"owner": str(owner or ""), "since": time.time()}
            return lid

    async def _release_text(self, lid):
        if not lid:
            return
        cond = self._cond_obj()
        async with cond:
            self._text.pop(lid, None)
            cond.notify_all()

    def text_lease(self, owner=""):
        return _TextLease(self, owner)

    # ------------------------------------------------ 租约：媒体（独占）
    async def _acquire_exclusive(self, engine, owner):
        api = self.api
        if engine not in MEDIA_ENGINES:
            raise GpuError("未知媒体引擎 %s" % engine, "E_ENGINE")
        cond = self._cond_obj()
        async with cond:
            while (self._exclusive is not None or self._switching or self._text):
                await cond.wait()
            self._exclusive = {"engine": engine, "owner": str(owner or ""),
                               "since": time.time()}
        handle = api._mutex_acquire()
        if handle is None:
            async with cond:
                self._exclusive = None
                cond.notify_all()
            raise GpuBusy("外部 GPU 互斥体被占用（另一个影像看门狗/ComfyUI 脚本正在跑？），稍后再试")
        async with cond:
            if self._exclusive is not None:
                self._exclusive["handle"] = handle

    async def _release_exclusive(self, engine, owner):
        api = self.api
        cond = self._cond_obj()
        async with cond:
            handle = (self._exclusive or {}).get("handle")
            self._exclusive = None
            cond.notify_all()
        if handle is not None:
            try:
                api._mutex_release(handle)
            except Exception:
                pass

    def media_lease(self, engine, owner=""):
        return _MediaLease(self, engine, owner)

    # ------------------------------------------------ 观测/辅助
    async def _probe(self, base, timeout=3):
        return await self.api.media_gen._probe(base, timeout=timeout)

    async def _comfy_up(self, port):
        api = self.api
        base = "http://127.0.0.1:%d" % int(port)
        try:
            return await api.media_gen._probe(base, timeout=3)
        except Exception:
            return False

    def _port_up(self, port):
        try:
            return bool(self.api._port_listening(int(port)))
        except Exception:
            return False

    async def _ports_down(self, ports, timeout=20.0):
        ports = [int(p) for p in ports if p]
        deadline = time.time() + timeout
        while True:
            left = [p for p in ports if self._port_up(p)]
            if not left:
                return True, ""
            if time.time() >= deadline:
                return False, "端口仍被占用：%s" % left
            await asyncio.sleep(1.0)

    async def _holders(self):
        api = self.api
        try:
            st = await asyncio.to_thread(api.gpu_state, True)
        except Exception:
            st = None
        if not st:
            return None
        return st

    async def _wait_compute_idle(self, timeout=30.0, allow_pids=None, allow_text=False):
        """等本机 ComfyUI/llama 等 python 进程从 GPU 持有者里消失（允许集合除外）。

        allow_text=True 时允许文本模型（llama/strata）继续持有显存（它本来就是目标）。
        """
        allow = {str(x) for x in (allow_pids or set())}
        # 允许文本模型继续持有显存时，只放行 18102 上的那个 pid（不按进程名放行全部 llama/strata，
        # 否则并发的另一个文本实例也会被当成目标 — redteam RT-14）。
        _text_pid = None
        if allow_text:
            try:
                _text_pid = self.api._port_pid(18102)
            except Exception:
                _text_pid = None
        deadline = time.time() + timeout
        last = ""
        while True:
            st = await self._holders()
            if st is None:
                return False, "nvidia-smi 读不到显存状态"
            used, total, holders = st
            busy = []
            for h in holders:
                pid = str(h[0])
                name = str(h[1] or "").lower()
                if pid in allow:
                    continue
                if allow_text and _text_pid is not None and pid == str(_text_pid):
                    continue
                if "python" in name or "llama" in name or "strata" in name or "comfy" in name:
                    busy.append((pid, h[1], h[2]))
            if not busy:
                return True, ""
            last = str(busy)
            if time.time() >= deadline:
                return False, "GPU 仍被占用：%s" % last
            await asyncio.sleep(1.5)

    # ------------------------------------------------ 停止/释放动作（仅在 _switching 或独占租约下调用）
    async def _stop_text_processes(self):
        api = self.api
        names = ["llama-server.exe", "llama-cli.exe", "llama-completion.exe",
                 "strata.exe", "strata-vision.exe"]
        for _ in range(2):
            try:
                await asyncio.to_thread(api._blocking_prestop, {
                    "stop_images": names, "stop_ports": [18102]})
            except Exception as e:
                api.log("停文本进程异常：%r" % (e,))
            try:
                busy = await asyncio.to_thread(api._tasklist_running, names)
            except Exception:
                busy = set()
            if not busy and not self._port_up(18102):
                return True, ""
            await asyncio.sleep(1.5)
        return False, "文本模型进程仍在：%s（或 18102 仍在监听）" % sorted(busy)

    async def _release_media(self, ports, label="影像实例"):
        """对指定端口：先 /free，再停 python 进程（校验进程名在 media_gen 内做）。"""
        api = self.api
        mg = api.media_gen
        for port in ports:
            base = "http://127.0.0.1:%d" % int(port)
            try:
                await mg.free_engine(api, base, timeout=15)
            except Exception:
                pass
        for port in ports:
            try:
                await asyncio.to_thread(mg._stop_py_on_port, api, int(port), label)
            except Exception as e:
                api.log("停止端口 %s %s 失败：%r" % (port, label, e))
        ok, det = await self._ports_down(ports, timeout=25.0)
        if ok:
            # 实例被停掉后它驻留的模型也没了：清掉驻留标记，下一次加载必须重新过预算
            if 8192 in ports and self._resident in ("moss", "qwen21"):
                self._resident = None
            if 8191 in ports and self._resident == "h3":
                self._resident = None
        return ok, det

    async def _release_all_media(self):
        api = self.api
        try:
            await api.media_gen.free_all_media(api)
        except Exception as e:
            api.log("free_all_media 异常：%r" % (e,))
        ok, det = await self._release_media(ALL_MEDIA_PORTS, "空闲影像实例")
        if ok:
            self._resident = None
        return ok, det

    async def _start_and_wait(self, script, probe, wait_sec, label):
        api = self.api
        try:
            ok = await asyncio.to_thread(api._start_detached, str(Path(api.ROOT) / script))
        except Exception as e:
            return False, "启动 %s 异常：%r" % (script, e)
        if not ok:
            return False, "启动 %s 失败（脚本没有跑起来）" % script
        deadline = time.time() + max(1.0, float(wait_sec))
        while time.time() < deadline:
            await asyncio.sleep(1.5)
            if await probe():
                return True, ""
        return False, "%s 在 %ds 内未就绪（看 logs/ 下对应日志）" % (label, int(wait_sec))

    async def _ensure_media_up(self, engine):
        """确保目标媒体实例监听就绪（不负责预算；预算在调用前做）。"""
        api = self.api
        if engine == "h3":
            base = ((api.CFG.get("media") or {}).get("h3") or {}).get("base") or "http://127.0.0.1:8191"
            if await self._probe(base):
                return True, ""
            h = (api.CFG.get("media") or {}).get("h3") or {}
            script = h.get("start") or "start_h3.cmd"
            if not (Path(api.ROOT) / script).is_file():
                return False, "找不到 %s，无法自动拉起 H3" % script
            wait = float(h.get("start_wait_sec") or 240)
            api.log("H3 实例未启动，自动拉起 %s（最多等 %ds）" % (script, int(wait)))
            return await self._start_and_wait(script, lambda: self._probe(base), wait, "H3 实例")
        modes = api.CFG.get("modes") or {}
        spec = modes.get("image") or {}
        if not self._port_up(8192):
            script = spec.get("start") or "start_comfy.cmd"
            wait = float(spec.get("wait_sec") or 300)
            api.log("8192 ComfyUI 未启动，执行 %s（最多等 %ds）" % (script, int(wait)))
            ok, det = await self._start_and_wait(
                script, lambda: self._comfy_up(8192), wait, "ComfyUI 8192")
            if not ok:
                return False, det
        for _ in range(10):
            if await self._comfy_up(8192):
                return True, ""
            await asyncio.sleep(1.5)
        return False, "ComfyUI 8192 端口在监听但 /system_stats 未就绪"

    # ------------------------------------------------ 引擎级准备（调用方持有独占媒体租约）
    async def ensure_engine(self, engine, progress=None):
        """在持有 media_lease(engine) 内调用：停冲突/释放/预算/拉起目标实例。

        不提交 prompt；不改变 MODE_STATE（由上层 publish_mode 负责）。
        失败抛 GpuError(code, message)。
        """
        api = self.api
        if engine not in MEDIA_ENGINES:
            raise GpuError("未知媒体引擎 %s" % engine, "E_ENGINE")

        def _p(txt, pct=None):
            try:
                api._phase(txt, pct)
            except Exception:
                pass

        # 1) 文本必须停
        _p("停止文本模型，腾出显存", 10)
        ok, det = await self._stop_text_processes()
        if not ok:
            raise GpuError(det, "E_BUSY")

        if engine == "h3":
            # 2) H3 独占：停掉 8192/8193/8188（释放 pinned 池），保留/拉起 8191
            _p("停止其它影像实例（释放 pinned 内存）", 25)
            ok, det = await self._release_media((8192, 8193, 8188), "空闲影像实例")
            if not ok:
                raise GpuError(det, "E_FREE")
            # 若上次驻留的不是 h3，先让 8191 卸载旧模型
            if self._resident != "h3":
                try:
                    await api.media_gen.free_engine(api, "http://127.0.0.1:8191", timeout=20)
                except Exception:
                    pass
                await self._wait_own_freed("h3")
                self._resident = None
            ok, det = await self._wait_compute_idle(timeout=20.0, allow_pids=self._own_pid("h3"))
            if not ok:
                raise GpuError(det, "E_FREE")
            _p("校验显存预算", 40)
            await self._budget("h3", f"video-{engine}")
            _p("启动/确认 H3 实例（8191）", 55)
            ok, det = await self._ensure_media_up("h3")
            if not ok:
                raise GpuError(det, "E_START")
            self._active = "h3"
            _p("就绪", 100)
            return True

        # MOSS / Qwen：8192 独占，停掉 H3/8193/8188（释放 pinned）
        _p("停止 H3 等旁路实例（释放 pinned 内存）", 25)
        ok, det = await self._release_media((8191, 8193, 8188), "空闲影像实例")
        if not ok:
            raise GpuError(det, "E_FREE")
        ok, det = await self._wait_compute_idle(timeout=20.0, allow_pids=self._own_pid("moss"))
        if not ok:
            raise GpuError(det, "E_FREE")
        # 目标 8192 若可能驻留着别的模型（未知 / 换了引擎）：**冷重启**（停进程 → 再起）。
        # 2026-12-30 实测：只 /free 不够 —— ComfyUI 进程 /free 后仍缓存约 2GB（整机 used
        # 2030MB），而 WDDM 上 nvidia-smi 的 per-process 显存全是 [N/A]，闸门没法把这段
        # 缓存算成「自己的可复用内存」→ 按待加载要 6.9GB → 预算永远不够（第一张图成功后
        # 每张都 E_VRAM）。停掉进程再冷启，used 回落到 ~800MB，预算按设计工作。
        if self._resident != engine:
            _p("卸载 8192 上的旧模型", 32)
            try:
                await api.media_gen.free_engine(api, api.CFG["comfy"]["base"], timeout=60)
            except Exception:
                pass
            await self._wait_own_freed(engine)          # 等 PDH 实测自己的显存真降下来
            ok, det = await self._wait_compute_idle(timeout=25.0, allow_pids=self._own_pid("moss"))
            if not ok:
                raise GpuError(det, "E_FREE")
            self._resident = None

        _p("校验显存预算", 40)
        await self._budget(engine, f"image-{engine}")
        _p("启动/确认 ComfyUI 8192", 55)
        ok, det = await self._ensure_media_up(engine)
        if not ok:
            raise GpuError(det, "E_START")
        self._active = engine
        _p("就绪", 100)
        return True

    def _own_pid(self, engine):
        """目标实例当前监听端口的 PID 集合（str）。"""
        port = 8191 if engine == "h3" else 8192
        try:
            pid = self.api._port_pid(port)
        except Exception:
            pid = None
        return {str(pid)} if pid else set()

    async def _wait_own_freed(self, engine, timeout=20.0):
        """等目标实例自己的显存真的降下来（PDH 按 PID 读；WDDM 上 nvidia-smi 不给 per-process）。

        实测 2026-12-30：/free 返回 200 后 1s 内还挂着 5247MB，几秒后才降到 ~2GB 缓存；
        不等就查预算，会用旧数字把闸门判死。降到峰值一半以内就算释放完。
        """
        api = self.api
        try:
            peak, _m = api._vram_budget(engine)
            limit = max(1200, int(peak * 0.5))
        except Exception:
            limit = 1200
        deadline = time.time() + timeout
        while True:
            own_used = 0
            for _pid in self._own_pid(engine):
                try:
                    own_used = max(own_used, int(api._gpu_mem_of_pid(int(_pid)) or 0))
                except Exception:
                    pass
            if own_used <= limit:
                return True
            if time.time() >= deadline:
                return False
            await asyncio.sleep(1.0)

    async def _budget(self, engine, label):
        api = self.api
        ok, msg = await asyncio.to_thread(api.vram_gate, engine)
        if not ok:
            raise GpuError(msg, "E_VRAM")
        return True, ""

    # ------------------------------------------------ 切换（工作区 text/image）
    def _publish(self, **kw):
        try:
            self.api.MODE_STATE.update(kw)
        except Exception:
            pass

    async def switch(self, target, engine=None, reason="api", drain_timeout=None):
        """切到 text / image（image 可带 engine=h3 → 视频工作区，不要求 8192）。"""
        api = self.api
        if target not in ("text", "image"):
            return {"ok": False, "error": "E_MODE", "message": "未知模式 %s" % target}
        if target == "image" and engine not in (None, "moss", "qwen21", "h3"):
            return {"ok": False, "error": "E_MODE", "message": "未知引擎 %s" % engine}
        if target == "text":
            engine = None
        if drain_timeout is None:
            try:
                drain_timeout = float(api.env_int("WB_GPU_DRAIN_SEC", 1800))
            except Exception:
                drain_timeout = 1800.0
        cond = self._cond_obj()
        async with cond:
            while self._switching:
                await cond.wait()
            self._switching = True
            self._gen += 1
            gen = self._gen
        started = time.time()
        self._publish(mode="switching", target=target, phase="准备中…", progress=2,
                      detail="", started_at=started, finished_at=0.0,
                      error=None, error_code="", last_stopped=[])
        prev = self._active or (self._pub_mode() if self._pub_mode() in ("text", "image") else None)
        handle = None
        res = None
        try:
            # 等已有租约排空（文本任务可能还在写）
            deadline = time.time() + max(1.0, drain_timeout)
            async with cond:
                while self._exclusive is not None or self._text:
                    rem = deadline - time.time()
                    if rem <= 0:
                        raise GpuBusy("还有任务占用 GPU（%s），%.0fs 内未结束" % (
                            self.busy_reason(), drain_timeout))
                    try:
                        await asyncio.wait_for(cond.wait(), min(rem, 5.0))
                    except asyncio.TimeoutError:
                        pass
            handle = api._mutex_acquire()
            if handle is None:
                raise GpuBusy("外部 GPU 互斥体被占用，无法切换")
            res = await self._transition(target, engine, reason, gen, prev)
        except GpuBusy as e:
            res = {"ok": False, "error": e.code, "message": e.message, "mode": target}
        except GpuError as e:
            res = {"ok": False, "error": e.code, "message": e.message, "mode": target}
        except asyncio.CancelledError:
            self._publish(mode="error", target=None, phase="已取消", error="切换已取消",
                          error_code="E_CANCELLED", finished_at=time.time())
            raise
        except Exception as e:
            res = {"ok": False, "error": "E_SWITCH",
                   "message": "%s: %s" % (type(e).__name__, e), "mode": target}
        finally:
            if handle is not None:
                try:
                    api._mutex_release(handle)
                except Exception:
                    pass
            async with cond:
                self._switching = False
                cond.notify_all()
        # 统一收敛状态
        if res is None:
            res = {"ok": False, "error": "E_SWITCH", "message": "切换未返回结果"}
        if res.get("ok"):
            self._publish(mode=target, target=None, phase="就绪", progress=100,
                          error=None, error_code="", finished_at=time.time(),
                          last_stopped=res.get("stopped") or [])
            self._active = "text" if target == "text" else (engine or prev or "image")
            if target == "text":
                self._resident = None
                try:
                    self.set_hold(0)
                except Exception:
                    pass
            else:
                self.touch_image_activity()
            self._last_error = ""
            self._last_error_code = ""
        else:
            code = res.get("error") or "E_SWITCH"
            msg = res.get("message") or code
            mode_now = res.get("mode_now") or (target if res.get("rolled_back") else "error")
            # RT-04b：无论走哪条失败分支（E_FREE/E_VRAM/E_RAM/E_START/E_BUSY），
            # 实际引擎已不可信 → 清掉"上一个引擎/驻留"标记，避免之后误判。
            self._active = None
            self._resident = None
            self._publish(mode=mode_now, target=None, phase=("切换失败" if mode_now == "error" else "已回滚"),
                          error=msg, error_code=code, finished_at=time.time())
            self._last_error = msg
            self._last_error_code = code
        try:
            _dur = time.time() - started
            # 2026-12-30：末尾补 why=<触发源>（api/queue/h_image/do_switch/idle…），前面格式不动
            api.log("ARBITER switch->%s engine=%s ok=%s gen=%d (%.0fs) %s why=%s" % (
                target, engine or "-", bool(res.get("ok")), gen, _dur,
                res.get("message") or "", reason or "-"))
            _pf = getattr(api, "perf", None)
            if _pf:
                _pf("switch", target=target, engine=engine or "", why=reason or "",
                    prev=prev or "", ok=bool(res.get("ok")), gen=gen,
                    sec=round(_dur, 1), err=(res.get("error") or ""),
                    msg=(res.get("message") or "")[:120])
        except Exception:
            pass
        return res

    def _pub_mode(self):
        try:
            return self.api.MODE_STATE.get("mode")
        except Exception:
            return None

    async def _transition(self, target, engine, reason, gen, prev):
        api = self.api
        modes = api.CFG.get("modes") or {}
        stopped = []
        if target == "text":
            api._phase("停止影像实例并释放显存/pinned", 15)
            ok, det = await self._release_all_media()
            if not ok:
                return {"ok": False, "error": "E_FREE",
                        "message": "影像实例未能全部停止：%s" % det, "stopped": stopped}
            ok, det = await self._wait_compute_idle(timeout=35.0, allow_text=True)
            if not ok:
                return {"ok": False, "error": "E_FREE", "message": det}
            # 文本已在跑（例如 8192 残留模型时要求切回 text，SW-05）：不再要求整卡预算，
            # 只要媒体实例已全部退出（上面已校验）；否则才做预算 + RAM + 启动。
            async with aiohttp.ClientSession() as s:
                l_up, _ = await api.llm_alive(s)
            if not l_up:
                # 显存预算（文本需要整卡）
                ok, det = await self._text_budget()
                if not ok:
                    return {"ok": False, "error": "E_VRAM", "message": det}
                api._phase("校验可用内存", 40)
                ram = await asyncio.to_thread(api.ram_free_mb)
                need = int((modes.get("text") or {}).get("min_free_ram_mb", 0))
                if ram is not None and need and ram < need:
                    return {"ok": False, "error": "E_RAM",
                            "message": "切换到 text 模式前需要至少 %dMB 可用内存，现在只有 %dMB。"
                                       "先关掉占内存的程序（浏览器标签页、另一个模型进程）。"
                                       % (need, ram), "stopped": stopped}
                api._phase("启动文本模型（Strata）", 45)
                script = (modes.get("text") or {}).get("start") or "start_llm_gpu_strata.cmd"
                ok, det = await self._start_and_wait(
                    script, lambda: self._llm_up(), float((modes.get("text") or {}).get("wait_sec") or 900),
                    "文本模型")
                if not ok:
                    return self._fail_result(prev, "E_START", det)
            # 就绪校验：llama 在 + 媒体端口全关
            left = [p for p in ALL_MEDIA_PORTS if self._port_up(p)]
            if left:
                # 有媒体实例在跑：再来一轮释放
                ok, det = await self._release_all_media()
                left = [p for p in ALL_MEDIA_PORTS if self._port_up(p)]
            if left:
                return self._fail_result(prev, "E_FREE", "切回文本后仍有媒体端口在监听：%s" % left)
            if not await self._llm_up():
                return self._fail_result(prev, "E_START", "文本模型启动后未就绪")
            return {"ok": True, "mode": "text", "stopped": stopped, "reused": False,
                    "message": "text 模式就绪"}
        # target == image
        api._phase("停止文本模型", 10)
        ok, det = await self._stop_text_processes()
        if not ok:
            return {"ok": False, "error": "E_BUSY", "message": det, "stopped": stopped}
        if engine == "h3":
            api._phase("停止 8192 等影像实例（释放 pinned）", 25)
            ok, det = await self._release_media((8192, 8193, 8188), "空闲影像实例")
            if not ok:
                return {"ok": False, "error": "E_FREE", "message": det}
            ok, det = await self._wait_compute_idle(timeout=25.0, allow_pids=self._own_pid("h3"))
            if not ok:
                return {"ok": False, "error": "E_FREE", "message": det}
            if self._resident != "h3":
                try:
                    await api.media_gen.free_engine(api, "http://127.0.0.1:8191", timeout=20)
                except Exception:
                    pass
                await self._wait_own_freed("h3")
                self._resident = None
            ok, det = await self._budget("h3", "video")
            if not ok:
                pass  # _budget raises
            api._phase("启动/确认 H3 实例（8191）", 55)
            ok, det = await self._ensure_media_up("h3")
            if not ok:
                return self._fail_result(prev, "E_START", det)
            if self._port_up(8192):
                await self._release_media((8192,), "空闲影像实例")
            self._active = "h3"
            return {"ok": True, "mode": "image", "engine": "h3", "stopped": stopped,
                    "reused": False, "message": "video(H3) 模式就绪"}
        # 通用 image 工作区（MOSS/Qwen）
        api._phase("停止 H3 等旁路实例（释放 pinned）", 25)
        ok, det = await self._release_media((8191, 8193, 8188), "空闲影像实例")
        if not ok:
            return {"ok": False, "error": "E_FREE", "message": det}
        ok, det = await self._wait_compute_idle(timeout=25.0, allow_pids=self._own_pid("moss"))
        if not ok:
            return {"ok": False, "error": "E_FREE", "message": det}
        api._phase("启动/确认 ComfyUI 8192", 55)
        ok, det = await self._ensure_media_up("moss")
        if not ok:
            return self._fail_result(prev, "E_START", det)
        self._active = "moss" if self._resident in (None, "moss") else self._resident
        return {"ok": True, "mode": "image", "stopped": stopped, "reused": False,
                "message": "image 模式就绪"}

    async def _llm_up(self):
        api = self.api
        try:
            async with aiohttp.ClientSession() as s:
                up, _ = await api.llm_alive(s)
            return bool(up)
        except Exception:
            return False

    async def _text_budget(self):
        api = self.api
        modes = api.CFG.get("modes") or {}
        need = int(((modes.get("text") or {}).get("min_free_vram_mb") or 7400))
        st = await asyncio.to_thread(api.gpu_state, True)
        if st is None:
            return False, "读不到显存状态（nvidia-smi 无响应），拒绝加载文本模型"
        used, total, holders = st
        avail = total - used
        if avail < need:
            return False, ("文本模型需要约 %.1fGB 可用显存，现在只有 %.1fGB（总 %dMB，已用 %dMB）；"
                           "可能有别的程序占着 GPU。先关掉浏览器硬件加速/动态壁纸等再切回文本。"
                           % (need / 1024.0, avail / 1024.0, total, used))
        return True, ""

    def _fail_result(self, prev, code, message):
        """切换失败的确定性收敛：不改状态机之外的进程，如实返回错误码与消息。

        设计取舍（redteam RT-04）：**不自动回滚**上一个引擎——切换失败多半是资源不足
        （E_VRAM/E_RAM/E_FREE），此时硬拉旧引擎会把 8GB 卡/内存再压一次并连锁失败。
        状态落 `error` + 真实错误码，下一次请求按需重新切换；进程已停/已起的事实如实反映在
        端口与显存上（`_refresh_mode_idle` 的 observed）。
        """
        # redteam RT-04 条件 c：失败后清"上一个引擎"，避免下一次切换据此误判。
        self._active = None
        # 但**驻留标记不能无条件清**：E_VRAM 这类失败发生在卸载之前，8192/8191 仍把模型
        # 完整放在卡上（2026-12-30 事故：一次 E_VRAM 把 _resident 抹成 None → 下一轮
        # 以为是「未知驻留」按待加载要 6.9GB → 已驻留的 qwen21 重载被永久拒掉）。
        # 只有实例端口真的不在了才清。
        try:
            if self._resident and not (self._port_up(8192) or self._port_up(8191)):
                self._resident = None
        except Exception:
            self._resident = None
        return {"ok": False, "error": code, "message": message}


    # ------------------------------------------------ 作业结果回填
    def note_job_result(self, engine, ok):
        if ok:
            self._resident = engine
            self._active = engine

        else:
            # 失败可能留下部分加载的模型；下一次 ensure 会保守处理
            if self._resident == engine:
                self._resident = None
