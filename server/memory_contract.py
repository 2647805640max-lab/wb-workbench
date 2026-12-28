# -*- coding: utf-8 -*-
"""记忆写入契约（memory write contract, mc/1.0）—— 四个记忆区共用的**唯一**写入闸门。

为什么要有这个文件（不是按毛病打补丁）：
  实测 2026-12-22：lessons.jsonl 从来没被任何代码创建、facts.jsonl 成了死账本、
  handoff 把「Pi 子进程退出码 3221226505」和「① 找到 holdings.json」写进常驻区、
  memory_store 只读也没人声明「这个区不可写」。
  共同点不是四个 bug，而是**写入侧没有任何契约**：每个入口自己决定什么算合法，
  失败时 return "" / try-except-pass，于是「静默地死掉」没人知道。

这个模块只做三件事：
  1. VALIDATORS —— 按 kind 声明的校验器（声明式，规则表在 DATA 区，不在散落 if 里）
  2. write()   —— 唯一写入口：校验不过 → 抛 MemoryContractError + 写失败台账（响）
  3. health()  —— 每个区一条：「可写吗 / 写进去过吗 / 多久没动 / 最近失败几次 /
                  回读探针通不通」，任何一项红就是红（不报错 ≠ 正常）

区声明（REGIONS）也是单一事实源：谁可写、写到哪个载体、怎么回读验证。
  · self_awareness : 运行时拼装，**不可写**（显式声明，不再是「忘了写」）
  · user_profile   : ~/.dsh/finwatch/holdings.json + rules.json（审批后写入）
  · workspace      : state/handoff/*.json + state/context/lessons.jsonl + state/facts.jsonl
  · knowledge      : rag_index informat（索引构建时间 = 写入痕迹）

约定：每条落盘记录都带 `_prov`（writer/source/ts/contract），后续归因按它算。
"""
import io
import json
import os
import platform
import re
import sys
import time
import uuid
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

CONTRACT_VERSION = "mc/1.0"
ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"
CTX = STATE / "context"
LESSONS = CTX / "lessons.jsonl"
# 台账两份可用环境变量指走（自测写负面用例时不能污染生产台账，否则体检表被测试打红）
WRITE_LOG = Path(os.environ.get("WB_MEMORY_WRITE_LOG") or (CTX / "memory_writes.jsonl"))
FAIL_LOG = Path(os.environ.get("WB_MEMORY_FAIL_LOG") or (CTX / "memory_write_fail.jsonl"))
HANDOFF_REJ = CTX / "handoff_rejected.jsonl"
FACTS = STATE / "facts.jsonl"
HANDOFF_DIR = STATE / "handoff"
FINWATCH = Path(os.path.expanduser(r"~\.dsh\finwatch"))


class MemoryContractError(ValueError):
    """写入不合契约。**必须**让调用方看见——不允许被静默吞掉。"""

    def __init__(self, kind, violations, region=None):
        self.kind = kind
        self.violations = list(violations)
        self.region = region
        super().__init__("记忆写入被拒(%s/%s)：%s" % (region or "-", kind,
                                                    "；".join(self.violations)))


# ---------------------------------------------------------------- 校验规则（声明式）

# handoff 槽位噪声规则：一条一条写在表里，加新规则只改这张表。
# (规则名, 正则, 适用槽位, 期望的最小上下文词数)
SLOT_NOISE_RULES = (
    ("crash_noise", re.compile(r"退出码|exit\s*code|0xC0000409|3221226505|Traceback|"
                               r"尚未建立|未完成："), None, 0),
    ("extract_fragment", re.compile(r"^[①-⑩]?\s*[\d]*\s*[\.、\)]?\s*"
                                    r"(找到|读到|读取|查看|搜索|翻到|看到|"
                                    r"read|reads|found|find|search|searched|looked|opened|checked)\s+",
                                    re.I),
     ("done_artifacts",), 0),
    ("one_word", re.compile(r"^.{0,3}$"), ("user_requests", "goal_acceptance"), 0),
)
# handoff 里必须站得住的槽位（至少一个非空，否则这份交接等于没交接）
HANDOFF_REQUIRED_ANY = ("goal_acceptance", "hard_constraints")


def _ctx_words(ctx):
    """关键数字必须带上下文：去掉数字/符号后还剩多少字。"""
    if not ctx:
        return 0
    return len(re.sub(r"[\d\s.,%:：，。、（）()\[\]/\\|+\-*=~≈·…—]", "", str(ctx)))


def slot_violations(slot, entry):
    """检查一个 handoff 槽位条目。返回违规列表（空=通过）。"""
    text = " ".join(str((entry or {}).get("text") if isinstance(entry, dict) else entry or "").split())
    if not text:
        return ["空文本"]
    out = []
    for name, rx, slots, _ in SLOT_NOISE_RULES:
        if slots is not None and slot not in slots:
            continue
        if rx.search(text):
            out.append("%s: %s" % (name, text[:40]))
    if slot == "key_numbers" and _ctx_words((entry or {}).get("ctx")) < 6:
        out.append("bare_number: %s（缺上下文，不许裸数进常驻）" % text[:24])
    if len(text) > 420:
        out.append("too_long: %d 字" % len(text))
    return out


def gate_handoff_slots(slots, sid="", round_no=0):
    """handoff 槽位入库闸门：逐条校验，坏的隔离到 handoff_rejected.jsonl。

    返回 (clean_slots, rejected)。**不静默**：被拒条目立刻留痕。
    """
    clean, rejected = {}, []
    for slot, arr in (slots or {}).items():
        keep = []
        for e in (arr or []):
            bad = slot_violations(slot, e)
            if bad:
                rejected.append({"slot": slot, "violations": bad,
                                 "text": str((e or {}).get("text") if isinstance(e, dict) else e)[:240]})
                continue
            keep.append(e)
        clean[slot] = keep
    if rejected:
        _append_jsonl(HANDOFF_REJ, [dict(r, ts=time.time(), sid=sid, round=round_no)
                                    for r in rejected])
        for r in rejected:
            sys.stderr.write("memory_contract: 拦截 handoff 脏条目 [%s] %s\n"
                             % (r["slot"], r["violations"][0]))
    return clean, rejected


# ---------------------------------------------------------------- kind → region / 存储

KIND_REGION = {"lesson": "workspace", "fact": "workspace", "handoff": "workspace"}
KIND_STORE = {"lesson": LESSONS, "fact": FACTS}


def _v_lesson(rec):
    v = []
    for k in ("text", "trigger", "fix"):
        if not str(rec.get(k) or "").strip():
            v.append("缺字段 %s" % k)
    if len(str(rec.get("text") or "").strip()) < 6:
        v.append("text 太短（<6 字）")
    if rec.get("ts") and not isinstance(rec.get("ts"), (int, float)):
        v.append("ts 必须是 epoch 秒")
    if not (rec.get("_prov") or {}).get("source"):
        v.append("缺来源（source）")
    return v


def _v_fact(rec):
    """复用 facts_ttl 的 schema：fact 必须有 as_of/ttl_hours/recheck，否则不算事实。"""
    v = []
    ft = _facts_ttl()
    if ft is None:
        return ["facts_ttl 不可用（校验器依赖缺失，按拒绝处理）"]
    try:
        st, detail = ft.classify(rec, ft.datetime.now(ft.CST))
    except Exception as e:
        return ["classify 异常: %r" % e]
    if st in ("BAD", "ERROR"):
        v.append("%s: %s" % (st, detail))
    for k in ("id", "kind", "claim"):
        if not rec.get(k):
            v.append("缺字段 %s" % k)
    return v


_FT_CACHE = {}


def _facts_ttl():
    """按文件路径加载 tools/facts_ttl.py（tools/ 被同名 tools.py 遮蔽，不能当包导入）。"""
    if "m" in _FT_CACHE:
        return _FT_CACHE["m"]
    try:
        import importlib.util
        p = ROOT / "tools" / "facts_ttl.py"
        spec = importlib.util.spec_from_file_location("_wb_facts_ttl", str(p))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
    except Exception as e:
        sys.stderr.write("memory_contract: facts_ttl 加载失败 %r\n" % e)
        m = None
    _FT_CACHE["m"] = m
    return m


VALIDATORS = {"lesson": _v_lesson, "fact": _v_fact}


def validate(kind, rec):
    fn = VALIDATORS.get(kind)
    if not fn:
        return ["未知 kind: %r（只认 %s）" % (kind, "/".join(sorted(VALIDATORS) + ["handoff"]))]
    return fn(rec or {})


# ---------------------------------------------------------------- 落盘 / 台账

from contextlib import contextmanager as _contextmanager


@_contextmanager
def _file_lock(path, timeout=15.0, stale_after=300.0):
    """v2.0 F018：跨进程写锁（O_EXCL 锁文件；超时/陈旧锁清理）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    lp = path.with_name(path.name + ".lock")
    deadline = time.time() + float(timeout)
    fd = None
    while True:
        try:
            fd = os.open(str(lp), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(os.getpid()).encode("ascii", "ignore"))
            except Exception:
                pass
            break
        except FileExistsError:
            try:
                if time.time() - lp.stat().st_mtime > float(stale_after):
                    lp.unlink()
                    continue
            except FileNotFoundError:
                continue
            except Exception:
                pass
            if time.time() > deadline:
                raise TimeoutError("memory 文件锁被占用：%s" % lp)
            time.sleep(0.02)
    try:
        yield
    finally:
        try:
            os.close(fd)
        except Exception:
            pass
        try:
            lp.unlink()
        except Exception:
            pass


def _atomic_replace_bytes(path, data):
    """同目录唯一 tmp → flush/fsync → os.replace；失败不破坏旧文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("%s.tmp.%d.%s" % (path.name, os.getpid(), uuid.uuid4().hex[:6]))
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(tmp, path)
        try:
            dfd = os.open(str(path.parent), os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except Exception:
            pass
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


def _append_jsonl_unlocked(path, rows, old_bytes=None):
    """持有 path 锁时调用：读旧字节 → 追加完整行 → 原子替换（不会出现半行）。"""
    if old_bytes is None:
        old_bytes = path.read_bytes() if path.exists() else b""
    base = old_bytes or b""
    if base and not base.endswith(b"\n"):
        base += b"\n"
    lines = b"".join((json.dumps(r, ensure_ascii=False) + "\n").encode("utf-8")
                     for r in (rows if isinstance(rows, list) else [rows]))
    _atomic_replace_bytes(path, base + lines)
    return old_bytes


def _append_jsonl(path, rows):
    """v2.0 F018：加锁 + tmp/fsync/replace 的整文件原子追加（不再裸 append）。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(path):
        return _append_jsonl_unlocked(path, rows)


def _log_fail(region, kind, violations, rec, writer="unknown"):
    row = {"ts": time.time(), "region": region, "kind": kind, "violations": violations,
           "writer": writer, "preview": json.dumps(rec, ensure_ascii=False)[:300]}
    try:
        _append_jsonl(FAIL_LOG, row)
    except Exception as e:                      # 连失败台账都写不上 → 只能喊出来
        sys.stderr.write("memory_contract: 失败台账写不进: %r\n" % e)
    sys.stderr.write("memory_contract: 拒绝写入 %s/%s: %s\n" % (region, kind, violations))


def write(kind, rec, writer="unknown", source="", region=None):
    """唯一写入口。校验 → 落盘 → 留痕；不过就抛 MemoryContractError（不静默）。"""
    region = region or KIND_REGION.get(kind) or "workspace"
    rec = dict(rec or {})
    rec.setdefault("ts", time.time())
    rec.setdefault("status", "active")
    prov = {"writer": writer, "source": source or rec.get("source") or "",
            "ts": rec["ts"], "contract": CONTRACT_VERSION}
    rec["_prov"] = prov
    bad = validate(kind, rec)
    if bad:
        _log_fail(region, kind, bad, rec, writer)
        raise MemoryContractError(kind, bad, region)
    path = KIND_STORE.get(kind)
    if path is None:
        _log_fail(region, kind, ["kind 无落盘载体"], rec, writer)
        raise MemoryContractError(kind, ["kind 无落盘载体"], region)
    # v2.0 F018：主记录与写台账在同一个主文件锁内完成；主记录原子替换 + 回读校验；
    # 写台账失败或回读不匹配时把主文件原子回滚到旧字节，再抛错（不留下"主记录已写、台账没写"）。
    path.parent.mkdir(parents=True, exist_ok=True)
    with _file_lock(path):
        old_bytes = path.read_bytes() if path.exists() else None
        try:
            _append_jsonl_unlocked(path, rec, old_bytes)
            last = [ln for ln in path.read_text(encoding="utf-8", errors="strict").splitlines() if ln.strip()]
            got = json.loads(last[-1]) if last else None
            if not isinstance(got, dict) or got.get("ts") != rec.get("ts") or got.get("_prov") != rec.get("_prov"):
                raise MemoryContractError(kind, ["回读校验不一致（写入未确认）"], region)
            _append_jsonl(WRITE_LOG, {"ts": rec["ts"], "region": region, "kind": kind,
                                      "id": rec.get("id") or rec.get("text", "")[:40],
                                      "writer": writer, "source": prov["source"]})
        except Exception:
            try:
                if old_bytes is None:
                    if path.exists():
                        path.unlink()
                else:
                    _atomic_replace_bytes(path, old_bytes)
            except Exception:
                pass
            raise
    return rec


def close_lesson(text_prefix, status="closed", drop=False):
    """把 lessons 里匹配的记录置为 closed（或 drop=True 直接删掉探针行）。返回动了几条。"""
    if not LESSONS.exists():
        return 0
    rows, n = [], 0
    for line in LESSONS.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            d = json.loads(line)
        except Exception:
            continue
        if str(d.get("text") or "").startswith(text_prefix):
            d["status"] = status
            n += 1
            if drop:
                continue
        rows.append(d)
    # v2.0 F018：唯一 tmp + fsync + 锁 + 原子替换（旧实现固定 .tmp 名且无 fsync）
    with _file_lock(LESSONS):
        data = "".join(json.dumps(d, ensure_ascii=False) + "\n" for d in rows).encode("utf-8")
        _atomic_replace_bytes(LESSONS, data)
    return n


def _count_jsonl(path, only_active=False):
    if not path.exists():
        return {"exists": False, "n": 0, "age_days": None}
    n = 0
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line[0] != "{":
            continue
        if only_active:
            try:
                d = json.loads(line)
            except Exception:
                continue
            if str(d.get("status") or "active") in ("closed", "archived", "resolved"):
                continue
        n += 1
    age = max(0.0, (time.time() - path.stat().st_mtime) / 86400.0)
    return {"exists": True, "n": n, "age_days": round(age, 2)}


def _fail_count(since_hours=24.0, region=None):
    """近 N 小时的写入被拒次数；region 给了就只数该区（拒绝要归到具体的区，不能全局连坐）。"""
    if not FAIL_LOG.exists():
        return 0
    cut = time.time() - since_hours * 3600
    n = 0
    for line in FAIL_LOG.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            row = json.loads(line)
        except Exception:
            continue
        if float(row.get("ts") or 0) < cut:
            continue
        if region and row.get("region") != region:
            continue
        n += 1
    return n


# ---------------------------------------------------------------- 回读探针（每个区一个）

CANARY_TEXT = "【契约探针】lessons 写入→常驻回读链路检查，读到即说明这条路通的"


def _probe_workspace():
    """真写一条 → 走常驻同一个读函数回读 → 立刻置 closed。"""
    out = []
    for p, info in (("lessons", _count_jsonl(LESSONS, only_active=True)),
                    ("facts", _count_jsonl(FACTS))):
        if not info["exists"]:
            out.append("%s: 文件不存在（该区从未被写入）" % p)
        elif info["n"] == 0:
            out.append("%s: 0 条有效记录" % p)
    try:
        write("lesson", {"text": CANARY_TEXT, "trigger": "contract canary",
                         "fix": "无需处理，探针跑完会自己置 closed", "project": "_contract",
                         "pinned": False, "canary": True},
              writer="memory_contract.canary", source="canary")
        import context_regions as cr
        got = [x for x in (cr._lessons(limit=60) or [])
               if str(x.get("text") or "").startswith("【契约探针】")]
        n_closed = close_lesson("【契约探针】", status="closed", drop=True)
        if not got:
            out.append("回读失败：写入成功但常驻 _lessons() 读不到")
        else:
            out.append("回读 OK：写入→常驻可见→探针行已清除(%d)" % n_closed)
    except Exception as e:
        out.append("canary 异常: %r" % e)
    # 存量记录也要过校验（死账本/坏记录不能戴着绿灯）
    n_bad = 0
    for line in (FACTS.read_text(encoding="utf-8", errors="replace").splitlines()
                 if FACTS.exists() else []):
        line = line.strip()
        if not line or line.startswith(("//", "#")):
            continue
        try:
            d = json.loads(line)
        except Exception:
            n_bad += 1
            continue
        v = validate("fact", dict(d, _prov={"source": d.get("source") or ""}))
        if v:
            n_bad += 1
            out.append("存量违规 %s: %s" % (d.get("id"), "；".join(v)))
    if n_bad:
        out.append("facts.jsonl 存量违规 %d 条（校验器一直存在但没接在写入口上）" % n_bad)
    return (not any(("不存在" in o or "0 条" in o or "失败" in o or "异常" in o
                     or "违规" in o) for o in out)), out


def _probe_user_profile():
    out, ok = [], True
    hp = FINWATCH / "holdings.json"
    rp = FINWATCH / "rules.json"
    for name, p in (("holdings", hp), ("rules", rp)):
        if not p.exists():
            out.append("%s: 不存在(%s)" % (name, p))
            ok = False
            continue
        age = (time.time() - p.stat().st_mtime) / 86400.0
        out.append("%s: mtime %.1f 天前" % (name, age))
        if name == "holdings" and age > 3:   # 持仓是按天刷新的，旧了就是错的「当前值」
            out.append("holdings: 陈旧 %.1f 天（阈值 3）→ 常驻里当作当前值在注入" % age)
            ok = False
        elif name == "rules" and age > 30:   # 规则不常改：只提示，不当红
            out.append("⚠ rules.json %.1f 天未变（若规则本就没改则正常，但常驻仍标它「运行时真值」）" % age)
    try:
        import tools as _t
        r = _t.t_read_holdings()
        out.append("回读 answer_total=%s" % (r.get("answer_total") if isinstance(r, dict) else "err"))
    except Exception as e:
        out.append("回读 holdings 异常: %r" % e)
        ok = False
    return ok, out


def _probe_knowledge():
    out, ok = [], True
    try:
        import rag_index
    except Exception as e:
        return False, ["rag_index 不可用: %r" % e]
    for lib in ("kb", "invest", "qa"):
        try:
            inf = rag_index.info(lib) or {}
        except Exception as e:
            out.append("%s: info 异常 %r" % (lib, e))
            ok = False
            continue
        built = str(inf.get("built") or "")
        age = None
        if built:
            try:
                age = (time.time() - time.mktime(time.strptime(built[:19], "%Y-%m-%d %H:%M:%S"))) / 86400.0
            except Exception:
                age = None
        out.append("%s: %s 文件/%s 块, 构建 %s%s" % (lib, inf.get("files"), inf.get("chunks"), built or "?",
                                              "（%.1f 天前）" % age if age is not None else ""))
        if age is not None and age > 7:   # kb 索引预期每周内重建
            out.append("%s: 索引 %.1f 天未重建（阈值 7）→ 常驻索引数字已过期" % (lib, age))
            ok = False
    try:
        t0 = time.time()
        hits = rag_index.search("invest", "QIS 因子", top=3)
        out.append("检索探针: %d 命中 %.0fms" % (len(hits or []), (time.time() - t0) * 1000))
        if not hits:
            out.append("检索探针无命中 → 该区读路径可能断了")
            ok = False
    except Exception as e:
        out.append("检索探针异常: %r" % e)
        ok = False
    return ok, out


def _probe_self_awareness():
    """不可写区：探针只查「常驻里写的跟实测对不对」——声明必须能被实测验证。"""
    out, ok = [], True
    try:
        import context_regions as cr
        blk = cr.self_awareness_resident() or {}
        text = str(blk.get("text") or "")
        if not text:
            return False, ["self_awareness 常驻块为空"]
        out.append("常驻块 %d 字" % len(text))
        out.append("不可写（运行时拼装，区声明 writable=false）")
        # 事实比对①：常驻里声明的 OS 版本 vs 实测（Win11 的 major 仍是 10，要看 build≥22000）
        real = ""
        try:
            wv = sys.getwindowsversion()
            real = "Windows %d" % (11 if wv.build >= 22000 else 10)
        except Exception:
            try:
                real = "Linux" if sys.platform.startswith("linux") else platform.platform()
            except Exception:
                real = ""
        m = re.search(r"Windows\s*(\d+)", text)
        if m and real and ("Windows %s" % m.group(1)) != real:
            out.append("声明冲突: 常驻写 Windows %s，实测 %s（build=%s）"
                       % (m.group(1), real, getattr(sys.getwindowsversion(), "build", "?")))
            ok = False
        # 事实比对②：常驻里声明的 n_ctx vs 实测
        try:
            import tools as _t
            raw = (_t.run_tool_for_model("get_runtime_info", {}, None) or (False, "", {}))[2]
            n_ctx = ((raw or {}).get("server_meta") or {}).get("n_ctx") or ((raw or {}).get("props") or {}).get("n_ctx")
            out.append("实测服务 n_ctx=%s" % n_ctx)
            m2 = re.search(r"n_ctx=(\d+)", text)
            if m2 and n_ctx and str(n_ctx) != m2.group(1):
                out.append("声明冲突: 常驻写 n_ctx=%s，实测 %s" % (m2.group(1), n_ctx))
                ok = False
        except Exception as e:
            out.append("运行时探针异常: %r" % e)
    except Exception as e:
        return False, ["self_awareness 探针异常: %r" % e]
    return ok, out


REGIONS = {
    "self_awareness": {
        "title": "自我认知区", "writable": False,
        "why": "运行时拼装（日期/模型/工具目录），没有写入通道——这里显式声明，不当成漏写",
        "probe": _probe_self_awareness, "store": None,
    },
    "user_profile": {
        "title": "用户画像区", "writable": True, "store": str(FINWATCH),
        "why": "持仓/规则写入走审批（tools.write_holdings / rule_candidates approve），契约只做入库校验",
        "probe": _probe_user_profile,
    },
    "workspace": {
        "title": "工作区", "writable": True, "store": str(CTX),
        "why": "handoff（轮换自动写，过槽位闸门）+ lessons/facts（只能经本模块 write() 写）",
        "probe": _probe_workspace,
    },
    "knowledge": {
        "title": "知识库区", "writable": True, "store": "rag_index:kb/invest/qa",
        "why": "写入=重建索引（rag_index.build）；契约查构建时间与检索探针",
        "probe": _probe_knowledge,
    },
}


def health(probe=True, now=None):
    """四个区一张体检表。任何一项不过 → 该区 ok=False → 总 red=True。"""
    out = {"contract": CONTRACT_VERSION, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "red": False, "regions": {}}
    fails = _fail_count(24.0)
    out["fails_24h"] = fails
    for name, reg in REGIONS.items():
        detail, ok = [], True
        if probe:
            try:
                ok, detail = reg["probe"]()
            except Exception as e:
                ok, detail = False, ["探针崩溃: %r" % e]
        if name == "workspace":
            detail.append("lessons 有效 %d 条 / facts %d 条" %
                          (_count_jsonl(LESSONS, only_active=True)["n"], _count_jsonl(FACTS)["n"]))
            rej = _count_jsonl(HANDOFF_REJ)
            if rej["n"]:
                detail.append("handoff 脏条目累计被拦 %d 条（不含在今日 ok 判定里）" % rej["n"])
        rf = _fail_count(24.0, name)
        if rf:
            ok = False
            detail.append("近 24h 本区写入被拒 %d 次（见 memory_write_fail.jsonl）" % rf)
        out["regions"][name] = {"title": reg["title"], "writable": reg["writable"],
                                "why": reg["why"], "ok": bool(ok), "detail": detail,
                                "warnings": [d for d in detail if d.startswith("⚠")]}
        if not ok:
            out["red"] = True
    return out


def format_health(h):
    lines = ["【记忆区体检 %s】契约 %s ｜ 近24h被拒 %d 次" % (h["at"], h["contract"], h["fails_24h"])]
    for name, r in h["regions"].items():
        lines.append("%s %s（%s）%s" % ("✗" if not r["ok"] else "✓", r["title"],
                                       "可写" if r["writable"] else "只读", ""))
        for d in r["detail"]:
            lines.append("    " + d)
    lines.append("总判定：" + ("红（有区不在正常工作）" if h["red"] else "绿"))
    return "\n".join(lines)


# ---------------------------------------------------------------- 存量数据校验

def validate_stores():
    """扫现有载体：按契约规则逐条查，返回 (records_checked, violations)。"""
    checked, bad = 0, []
    for line_no, line in enumerate(FACTS.read_text(encoding="utf-8", errors="replace").splitlines(), 1) if FACTS.exists() else []:
        line = line.strip()
        if not line or line.startswith(("//", "#")):
            continue
        try:
            d = json.loads(line)
        except Exception as e:
            bad.append("facts.jsonl:%d JSON 错 %r" % (line_no, e))
            continue
        checked += 1
        v = validate("fact", dict(d, _prov={"source": d.get("source") or ""}))
        if v:
            bad.append("facts.jsonl:%d %s → %s" % (line_no, d.get("id"), "；".join(v)))
    if LESSONS.exists():
        for line_no, line in enumerate(LESSONS.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception as e:
                bad.append("lessons.jsonl:%d JSON 错 %r" % (line_no, e))
                continue
            checked += 1
            v = validate("lesson", dict(d, _prov=d.get("_prov") or {"source": d.get("source") or "legacy"}))
            if v:
                bad.append("lessons.jsonl:%d %s → %s" % (line_no, str(d.get("text"))[:30], "；".join(v)))
    # 最新 handoff 的槽位按同一张规则表复检（不改文件，只报）
    try:
        import handoff_store as hs
        lat = hs.latest() or {}
        doc = lat.get("doc") or {}
        for slot, arr in (doc.get("slots") or {}).items():
            for e in arr or []:
                checked += 1
                v = slot_violations(slot, e)
                if v:
                    bad.append("handoff[%s] %s → %s" % (slot, str((e or {}).get("text"))[:30], "；".join(v)))
    except Exception as e:
        bad.append("handoff 复检异常: %r" % e)
    return checked, bad


def quarantine(path, keep_fn, why="不合契约"):
    """把载体里不合契约的存量行挪到 <name>.quarantine.jsonl，返回挪了几条。

    存量坏记录不删：挪走留证，载体的读路径就不必再带着它们。
    """
    if not path.exists():
        return 0
    q = path.with_name(path.stem + ".quarantine.jsonl")
    keep, moved = [], []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(("//", "#")):
            keep.append(line)
            continue
        try:
            d = json.loads(line)
        except Exception:
            moved.append({"raw": line[:400], "why": "JSON 解析失败"})
            continue
        bad = keep_fn(d)
        if bad:
            moved.append(dict(d, _quarantine={"why": why, "violations": bad, "ts": time.time()}))
        else:
            keep.append(line)
    if not moved:
        return 0
    _append_jsonl(q, moved)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with io.open(tmp, "w", encoding="utf-8", newline="") as f:
        for line in keep:
            f.write(line + "\n")
    os.replace(tmp, path)
    return len(moved)


def repair(dry_run=False):
    """存量修复：不合契约的记录挪到 *.quarantine.jsonl（不删）；最新 handoff 过闸门重写。"""
    out = {}

    def _fact_bad(d):
        return validate("fact", dict(d, _prov={"source": d.get("source") or ""}))

    def _lesson_bad(d):
        return validate("lesson", dict(d, _prov=d.get("_prov") or
                                      {"source": d.get("source") or "legacy-pre-contract"}))

    out["facts_quarantined"] = 0 if dry_run else quarantine(FACTS, _fact_bad)
    out["lessons_quarantined"] = 0 if dry_run else quarantine(LESSONS, _lesson_bad)
    # 最新 handoff：备份后按同一张规则表重写
    try:
        import handoff_store as hs
        lat = hs.latest() or {}
        doc = lat.get("doc") or {}
        if doc.get("slots"):
            clean, rej = gate_handoff_slots(doc["slots"], sid=doc.get("sid"), round_no=doc.get("round", 0))
            out["handoff_rejected"] = len(rej)
            if rej and not dry_run:
                bak = STATE / "backup" / ("handoff-%s-r%s.bak.json" % (doc.get("sid"), doc.get("round")))
                bak.parent.mkdir(parents=True, exist_ok=True)
                bak.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
                hs.save(doc.get("sid"), int(doc.get("round") or 0), summary=None, slots=clean,
                        doc=dict(doc, slots=clean), rebuild=True)
                out["handoff_backup"] = str(bak)
        else:
            out["handoff_rejected"] = 0
    except Exception as e:
        out["handoff_error"] = repr(e)
    return out


# ---------------------------------------------------------------- CLI

def _main(argv):
    cmd = argv[1] if len(argv) > 1 else "health"
    if cmd == "repair":
        print(json.dumps(repair(dry_run="--dry-run" in argv), ensure_ascii=False, indent=1))
        return 0
    if cmd == "health":
        h = health(probe=True)
        print(format_health(h) if "--json" not in argv else
              json.dumps(h, ensure_ascii=False, indent=1))
        return 1 if h["red"] else 0
    if cmd == "validate":
        n, bad = validate_stores()
        print("复查 %d 条，违规 %d 条" % (n, len(bad)))
        for b in bad:
            print("  ✗ " + b)
        return 1 if bad else 0
    if cmd == "lesson":
        text = argv[2] if len(argv) > 2 else ""
        kv = dict(a.split("=", 1) for a in argv[3:] if "=" in a)
        try:
            r = write("lesson", {"text": text, "trigger": kv.get("trigger", ""),
                                 "fix": kv.get("fix", ""), "project": kv.get("project", ""),
                                 "pointer": kv.get("pointer", ""), "pinned": kv.get("pinned") == "1"},
                      writer="cli", source=kv.get("source", "cli"))
            print("写入 OK: %s" % r["text"][:60])
            return 0
        except MemoryContractError as e:
            print("写入被拒: %s" % e)
            return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
