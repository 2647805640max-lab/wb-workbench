# -*- coding: utf-8 -*-
"""等待登记表（witness）—— 任务卡没卡，查系统状态，不猜时间。

第一性原理
----------
一个任务"在跑"意味着它正阻塞在一件**具体的事**上。它还能不能走下去，只取决于两件事：
    ① 它等的那个对象还活着吗？
    ② 那个对象自己还在推进吗？

时间只是链路断了之后留下的影子。所以这里的判据分三层，绝不拿全局常数当第一判据：

    verdict = dead     对手方已死（进程退出 / 端口拒连）—— **零阈值，秒级可判定**
    verdict = suspect  对手方活着，但空闲时间超过**它自己历史节奏的 3 倍**（用 p99，不用拍脑袋的 300s）
    verdict = alive    对手方活着且推进正常
    verdict = unknown  没登记、或探活本身失败（不假装知道）

为什么 suspect 用「子系统自己的 p99」而不是全局常数：
    读文件、出图、跑测试的正常间隔差一个量级。把不同性质的东西平均成一个数，
    就是把判据变成猜测。baseline 全部来自本机真实历史：
        · 文本 / pi：llm_reqs 的 total_ms p99 + 工具调用 p99
        · 出图：ComfyUI 每步进度（没有历史就给 None，宁可 unknown 也不瞎猜）

只读：本模块不改队列、不杀任务。判定为 dead 时责任方是**被等的服务**，
动作应该是重启那个服务，不是杀掉受害者。
"""
import os
import socket
import time

K = 3.0                    # suspect 倍数（相对该子系统自己的 p99）
MIN_BASELINE = 20.0        # baseline 下限，避免 p99 太小时一点点抖动就报警
MAX_RECORDS = 64

REG = {}
_BASE = {"t": 0.0, "data": {}}


# ------------------------------------------------------------------ 探活原语

def pid_alive(pid):
    """进程还活着吗？返回 True/False/None（None=无法判定）。

    None = 无法判定（如 OpenProcess 权限不足 ERROR_ACCESS_DENIED=5、等待返回码异常），
    调用方不得把它当 dead。False = 明确不在（pid 无效/进程已退出，如 ERROR_INVALID_PARAMETER=87）。
    2026-12 审计 P1 修复：原实现 OpenProcess 返回 0 一律 return False，
    会把「权限不足的活进程」误判成死进程，误导运维去重启其实好好的服务。
    """
    try:
        pid = int(pid)
    except Exception:
        return None
    if pid <= 0:
        return None
    try:
        if os.name == "nt":
            import ctypes
            k = ctypes.windll.kernel32
            SYNCHRONIZE = 0x00100000
            WAIT_OBJECT_0 = 0x00000000        # 句柄 signaled = 进程已退出
            WAIT_TIMEOUT = 0x00000102         # 0ms 内未 signaled = 还活着
            h = k.OpenProcess(SYNCHRONIZE, False, pid)
            if not h:
                # 打不开要分原因：ERROR_ACCESS_DENIED(5)=权限不足 → 无法判定；
                # 其余（常见 ERROR_INVALID_PARAMETER=87=进程不存在/pid 无效）→ 已死。
                err = k.GetLastError()
                if err == 5:                      # ERROR_ACCESS_DENIED
                    return None
                return False
            try:
                rc = k.WaitForSingleObject(h, 0)
                if rc == WAIT_TIMEOUT:
                    return True
                if rc == WAIT_OBJECT_0:
                    return False
                return None                       # WAIT_FAILED 等异常返回码：无法判定
            finally:
                k.CloseHandle(h)
        else:
            os.kill(pid, 0)
            return True
    except Exception:
        return None                               # 探活异常 = 无法判定，不谎报 dead


_PORT_CACHE = {}


def port_alive(host, port, timeout=3.0):
    """端口还在服务吗？返回 (True/False/None, 细节)。

    ★ Windows 实测三次踩坑（都是这台机器的真实行为，别照抄通用写法）：
      ① settimeout()+connect_ex() 先返回 10035（连接进行中），看起来像"活着"；
      ② 改用 select 等结果，本机被拒端口上完全不返回（Windows select 对 connect 中的 socket 不可靠）；
      ③ 本机对**已关闭端口**的拒连不是立刻返回，而是约 2.0 秒后才给 ConnectionRefusedError
         （有本地转发/代理拦截 TCP），所以 0.6 秒超时会得到 TimeoutError 而不是"拒连"。
      结论：阻塞 connect + 线程超时，超时给 3 秒；结果缓存 2 秒，避免巡看时反复付这个延迟。
    """
    key = (str(host), int(port))
    now = time.time()
    hit = _PORT_CACHE.get(key)
    if hit and (now - hit[0]) < 2.0:
        return hit[1], hit[2]

    import threading
    res = {"v": None, "why": "探活未完成"}

    def _try():
        s = None
        try:
            s = socket.create_connection((str(host), int(port)), timeout=timeout)
            res["v"], res["why"] = True, "connect ok"
        except ConnectionRefusedError:
            res["v"], res["why"] = False, "连接被拒绝"
        except socket.timeout:
            res["v"], res["why"] = None, "探活超时（%ss）" % timeout
        except OSError as e:
            code = getattr(e, "errno", None) or getattr(e, "winerror", None)
            if code in (10061, 111, 61, 10013):
                res["v"], res["why"] = False, "连接被拒绝（rc=%s）" % code
            else:
                res["v"], res["why"] = None, "探活失败：%r" % (e,)
        except Exception as e:
            res["v"], res["why"] = None, "探活异常：%r" % (e,)
        finally:
            try:
                if s is not None:
                    s.close()
            except Exception:
                pass

    th = threading.Thread(target=_try, daemon=True)
    th.start()
    th.join(timeout + 0.4)
    try:
        _PORT_CACHE[key] = (time.time(), res["v"], res["why"])
    except Exception:
        pass
    return res["v"], res["why"]


def _split_base(base):
    """'http://127.0.0.1:18102' → ('127.0.0.1', 18102)"""
    try:
        s = str(base or "").split("//")[-1].split("/")[0]
        host, _, port = s.partition(":")
        return host or "127.0.0.1", int(port or 80)
    except Exception:
        return None, None


# ------------------------------------------------------------------ 基线

def baselines(refresh=False):
    """按子系统取「它自己的正常节奏」（秒）。全部来自本机历史。"""
    now = time.time()
    if not refresh and _BASE["data"] and (now - _BASE["t"]) < 300:
        return _BASE["data"]
    out = {}
    # 文本模型：llm_reqs 的 total_ms p99（含 prefill+decode）
    try:
        import sqlite3
        from pathlib import Path
        db = Path(__file__).resolve().parent / "state" / "metrics.db"
        if db.exists():
            c = sqlite3.connect(str(db), timeout=5)
            rows = [r[0] for r in c.execute(
                "SELECT total_ms FROM llm_reqs WHERE total_ms IS NOT NULL "
                "ORDER BY ts DESC LIMIT 200").fetchall()]
            c.close()
            if len(rows) >= 20:
                rows.sort()
                p99 = rows[max(0, int(len(rows) * 0.99) - 1)]
                out["llm_sec"] = round(float(p99) / 1000.0, 1)
    except Exception:
        pass
    # 工具调用：agent_logs 里的 ms p99（pi 两个事件之间可能夹着一次工具执行）
    try:
        import agent_log
        ms = []
        for r in agent_log.read_all(days=3):
            for x in (r.get("tool_results") or []):
                try:
                    ms.append(float(x.get("ms") or 0))
                except Exception:
                    pass
        if len(ms) >= 20:
            ms.sort()
            out["tool_sec"] = round(ms[max(0, int(len(ms) * 0.99) - 1)] / 1000.0, 1)
    except Exception:
        pass
    _BASE.update(t=now, data=out)
    return out


def _suspect_baseline(kind):
    """按等待对象类型给出「正常空闲」上限（秒）。拿不到历史就给 None，宁可 unknown。"""
    b = baselines()
    if kind in ("llama_http", "pi_proc", "agent"):
        parts = [v for v in (b.get("llm_sec"), b.get("tool_sec")) if v]
        if not parts:
            return None
        return max(MIN_BASELINE, sum(parts) * K)
    if kind == "comfy_http":
        return None            # 出图没有历史节奏可依，不瞎猜：只看死活
    return None


# ------------------------------------------------------------------ 登记表

def _trim():
    if len(REG) <= MAX_RECORDS:
        return
    for k in sorted(REG, key=lambda x: REG[x].get("since") or 0)[:len(REG) - MAX_RECORDS]:
        REG.pop(k, None)


def register(task_id, kind, oracle=None, detail="", note=""):
    """登记「任务 T 正在等 kind 这个对象」，并给出探活方式。

    oracle 形如：
        {"type": "pid",   "pid": 1234}
        {"type": "port",  "host": "127.0.0.1", "port": 18102}
        {"type": "call",  "fn": callable}          # 返回 True/False/None
    """
    if not task_id:
        return None
    now = time.time()
    rec = {
        "task_id": str(task_id), "kind": str(kind or "unknown"),
        "since": now, "last_progress": now, "progress_n": 0,
        "oracle": dict(oracle or {}), "detail": str(detail or "")[:160],
        "note": str(note or "")[:160], "last_verdict": "", "last_checked": 0.0,
    }
    REG[str(task_id)] = rec
    _trim()
    _persist()
    return rec


def progress(task_id, n=1, note=""):
    rec = REG.get(str(task_id or ""))
    if not rec:
        return False
    rec["last_progress"] = time.time()
    rec["progress_n"] = int(rec.get("progress_n") or 0) + int(n or 0)
    if note:
        rec["note"] = str(note)[:160]
    _persist()
    return True


def reregister(task_id, kind, oracle=None, detail="", keep_progress=True):
    """换等待对象（例如从「等模型」变成「等子进程」）时保留推进计数。"""
    old = REG.get(str(task_id or "")) or {}
    rec = register(task_id, kind, oracle=oracle, detail=detail,
                   note=old.get("note") or "")
    if rec and keep_progress and old:
        rec["progress_n"] = old.get("progress_n") or 0
        rec["last_progress"] = old.get("last_progress") or rec["last_progress"]
        rec["since"] = old.get("since") or rec["since"]
    return rec


def clear(task_id):
    out = REG.pop(str(task_id or ""), None)
    _persist()
    return out


# ------------------------------------------------------------------ 持久化
# 2026-12-08（I2）：登记表原来只在内存里，wb_api 一重启就全丢 —— 于是重启恢复
# 只能盲猜「上次都在跑的，一律算失败」。可引擎子进程不一定会跟着父进程退出，
# 它可能还在烧 GPU 却再也没人收结果（管道已断，永远交付不了）。
# 落盘一份，重启后就能查：这些进程还活着吗？活着就是孤儿，必须清掉。

_WROTE = {"t": 0.0}


def _reg_path():
    import os as _os
    root = _os.environ.get("WB_ROOT") or r"<WB_ROOT>"
    return _os.path.join(root, "state", "witness_rt.json")


def _persist(force=False):
    """把登记表落盘（节流：最多 2 秒一次，避免每个 pi 事件都写文件）。"""
    try:
        now = time.time()
        if not force and (now - _WROTE["t"]) < 2.0:
            return
        _WROTE["t"] = now
        import json as _json
        data = {}
        for k, v in list(REG.items()):
            o = v.get("oracle") or {}
            # callable 探针不能序列化，只留 pid/port 这类可重建的
            if o.get("type") in ("pid", "port"):
                data[k] = {"kind": v.get("kind"), "since": v.get("since"),
                           "pid": o.get("pid"), "host": o.get("host"),
                           "port": o.get("port"), "detail": v.get("detail")}
        p = _reg_path()
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            _json.dump({"ts": now, "reg": data}, f, ensure_ascii=False)
        import os as _os
        _os.replace(tmp, p)
    except Exception:
        pass


def load_persisted():
    """启动时读回上次的登记（只读，不重建探针）。返回 {tid: rec}。"""
    try:
        import json as _json
        p = _reg_path()
        with open(p, "r", encoding="utf-8") as f:
            d = _json.load(f)
        return d.get("reg") or {}
    except Exception:
        return {}


def orphan_engines():
    """重启后判定：上次登记的引擎进程，现在还活着吗？

    活着的就是「孤儿」——父进程（wb_api）已经重启，收结果的管道断了，
    它再跑也交付不了，只会空占显存/CPU。返回 (alive_list, dead_list)。

    注意：pid_alive 返回 None（无法判定，如权限不足）时 verdict="unknown"，
    绝不标 dead；unknown 条目仍进 dead 桶（保持二元组返回签名，调用方 tasks.py/
    wb_api.py 只消费 alive 桶做孤儿提示），但条目 verdict 字段是 "unknown"，
    展示方应按 verdict 字段区分，不要按桶名当死处理。
    """
    alive, dead = [], []
    for tid, rec in load_persisted().items():
        if rec.get("pid") is not None:
            a = pid_alive(rec.get("pid"))
            item = dict(rec, task_id=tid,
                        verdict=("alive" if a is True else ("dead" if a is False else "unknown")))
        elif rec.get("port") is not None:
            a, why = port_alive(rec.get("host"), rec.get("port"))
            item = dict(rec, task_id=tid,
                        verdict=("alive" if a is True else ("dead" if a is False else "unknown")))
        else:
            continue
        (alive if item["verdict"] == "alive" else dead).append(item)
    return alive, dead


# ------------------------------------------------------------------ 判定

def _probe(oracle):
    """返回 (alive: True/False/None, detail)"""
    o = oracle or {}
    t = o.get("type")
    if t == "pid":
        a = pid_alive(o.get("pid"))
        if a is True:
            return a, "进程 %s 存活" % o.get("pid")
        if a is False:
            return a, "进程 %s 已退出" % o.get("pid")
        return a, ("进程 %s 无法判定（OpenProcess 失败原因非「进程不存在」，如权限不足），不判 dead"
                   % o.get("pid"))
    if t == "port":
        return port_alive(o.get("host"), o.get("port"))
    if t == "call" and callable(o.get("fn")):
        try:
            v = o["fn"]()
            return (None if v is None else bool(v)), "自定义探针"
        except Exception as e:
            return None, "自定义探针异常：%r" % (e,)
    return None, "没有探活方式"


def check(task_id, now=None, state=None):
    """对一个任务给出判定。

    state：任务当前状态（"running"/"done"/…）。**必须传**，否则「子进程正常退出、
    任务已经完成」会被误报成 dead —— 实测就是这么报出来的（pi 跑完退出，earlier 判死）。
    规则：任务不在执行中 → verdict="idle"（登记只是历史快照，不是卡死）。
    """
    now = now or time.time()
    rec = REG.get(str(task_id or ""))
    if not rec:
        return {"task_id": str(task_id or ""), "verdict": "unknown",
                "reason": "未登记等待对象（不知道它在等谁）", "waited_sec": 0, "idle_sec": 0,
                "kind": "", "detail": "", "task_state": state or ""}
    alive, why = _probe(rec.get("oracle"))
    waited = round(max(0.0, now - float(rec.get("since") or now)), 1)
    idle = round(max(0.0, now - float(rec.get("last_progress") or now)), 1)
    kind = rec.get("kind") or ""
    base = _suspect_baseline(kind)
    out = {"task_id": rec["task_id"], "kind": kind, "detail": rec.get("detail") or "",
           "waited_sec": waited, "idle_sec": idle,
           "progress_n": rec.get("progress_n") or 0,
           "oracle": rec.get("oracle") or {}, "baseline_sec": base,
           "task_state": state or ""}

    if state and state != "running":
        out.update(verdict="idle",
                   reason="任务已不在执行（state=%s），这条登记只作历史快照" % state)
        rec["last_verdict"] = out["verdict"]
        rec["last_checked"] = now
        return out

    if alive is False:
        out.update(verdict="dead", reason="等待对象已死：%s" % why,
                   blame="被等的服务（不是任务本身）")
    elif alive is True:
        if base and idle > base:
            out.update(verdict="suspect",
                       reason="对手方活着但 %ss 没推进，超过它自己 p99 的 %.0f 倍（%.1fs）"
                              % (idle, K, base),
                       blame="不确定；先看被等的服务是不是卡住")
        else:
            out.update(verdict="alive",
                       reason="对手方存活，%s" % (("空闲 %.1fs 在正常区间" % idle) if base
                                                 else "推进正常"))
    else:
        out.update(verdict="unknown", reason="探活无法判定：%s" % why)
    rec["last_verdict"] = out["verdict"]
    rec["last_checked"] = now
    return out


def snapshot(states=None, now=None):
    """states: {task_id: state}，用来区分「还在跑的登记」和「跑完留下的快照」。"""
    now = now or time.time()
    states = states or {}
    return [check(k, now=now, state=states.get(k)) for k in list(REG.keys())]
