# -*- coding: utf-8 -*-
"""资源观测与指标时序（V2 施工图 落地项 ①②）。

为什么单独一个模块（2026-12-08）：
  · 原来只有 `/api/status` 的「此刻快照」，4 秒缓存，没有任何历史；
    想回答「昨天这时候 MTP 接受率是多少」「切图模式平均要多久」只能翻日志手算。
  · 资源侧已经有 `<COMFYUI_DIR>\\vram_lock.py` 的 Windows 命名互斥体（权威），
    这里**只读查询、绝不重建第二套锁**——图纸最初要新建 Resource Manager + 租约表，
    那会造出两套互不知情的锁，这个是收口版。

提供三件事：
  1. GET /api/resource         —— 资源视图：显存/内存/队列/模式/互斥体持有者/进程存活
  2. GET /api/metrics          —— 最近 N 分钟汇总（按请求聚合的 t/s、TTFT、接受率）
  3. GET /api/metrics/history  —— 时序点（显存/内存/队列深度），给画曲线用

数据落 `state/metrics.db`（SQLite，WAL）：
  samples(ts, vram_used_mb, vram_total_mb, ram_free_mb, q_waiting, q_running,
          mode, llm_up, comfy_up, mutex_held)          —— 每 10s 一点
  llm_reqs(ts, task, prompt_tokens, prompt_tps, gen_tokens, gen_tps,
           total_ms, accept_rate, accept_len, ttft_ms)  —— 每个完成请求一行

零新依赖：显存用 nvidia-smi，内存用 GlobalMemoryStatusEx，互斥体用 ctypes。
"""

import asyncio
import ctypes
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from pathlib import Path

from aiohttp import web

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "state" / "metrics.db"
LLM_LOG = ROOT / "logs" / "llm.log"
POS_PATH = ROOT / "state" / "metrics_llm.pos"


def _cfg_port(key, default):
    """服务端口从 config.json 取（2026-12-20 审计：这里曾写死 8188，实际是 8192）。"""
    try:
        c = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
        b = str((c.get(key) or {}).get("base") or "").rstrip("/")
        return int(b.rsplit(":", 1)[-1])
    except Exception:
        return default


LLM_PORT = _cfg_port("llm", 18102)
COMFY_PORT = _cfg_port("comfy", 8192)

SAMPLE_SEC = float(os.environ.get("WB_METRICS_SAMPLE_SEC", "10"))
RETENTION_DAYS = float(os.environ.get("WB_METRICS_RETENTION_DAYS", "7"))
MUTEX_NAME = "Local\\ComfyVramLock-8GB"

_LOCK = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    ts REAL PRIMARY KEY,
    vram_used_mb INTEGER, vram_total_mb INTEGER, ram_free_mb INTEGER,
    q_waiting INTEGER, q_running INTEGER,
    mode TEXT, llm_up INTEGER, comfy_up INTEGER, mutex_held INTEGER
);
CREATE INDEX IF NOT EXISTS idx_samples_ts ON samples(ts DESC);
CREATE TABLE IF NOT EXISTS llm_reqs (
    ts REAL, task TEXT,
    prompt_tokens INTEGER, prompt_tps REAL,
    gen_tokens INTEGER, gen_tps REAL,
    total_ms REAL, accept_rate REAL, accept_len REAL, ttft_ms REAL,
    PRIMARY KEY (ts, task)
);
CREATE INDEX IF NOT EXISTS idx_reqs_ts ON llm_reqs(ts DESC);
-- 2026-12-08（I6）：指标挂在**任务**上，不挂在 llama 槽位上。
--   llm_reqs.task 是 llama-server 自己的槽位号（实测就是 "42285" 这种），
--   跟我们的 task_id 没有任何对应关系，拿它当任务指标等于认错人。
--   真实来源是任务结束那一刻的 usage（pi/agent 给 input/output/totalTokens，
--   chat 给 predicted_n），在主键上写一次即可，不需要事后猜。
CREATE TABLE IF NOT EXISTS task_usage (
    task_id TEXT PRIMARY KEY,
    ts REAL,
    kind TEXT, engine TEXT, model TEXT,
    seconds REAL, rounds INTEGER,
    tool_calls INTEGER, tool_failures INTEGER,
    prompt_tokens INTEGER, gen_tokens INTEGER, cache_read INTEGER,
    total_tokens INTEGER, tok_per_s REAL, result_chars INTEGER,
    state TEXT
);
CREATE INDEX IF NOT EXISTS idx_usage_ts ON task_usage(ts DESC);
"""


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA busy_timeout=10000")
        c.execute("PRAGMA synchronous=FULL")
    except Exception:
        pass
    return c


def init():
    with _LOCK, _conn() as c:
        try:
            c.execute("PRAGMA journal_mode=WAL")
        except Exception:
            pass
        c.executescript(_SCHEMA)
        c.commit()
    return str(DB_PATH)


# ------------------------------------------------------------------ 探测

_k32 = ctypes.WinDLL("kernel32", use_last_error=True) if os.name == "nt" else None


class _MEMSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def ram_free_mb():
    if _k32 is None:
        return None
    try:
        m = _MEMSTATUSEX()
        m.dwLength = ctypes.sizeof(_MEMSTATUSEX)
        if not _k32.GlobalMemoryStatusEx(ctypes.byref(m)):
            return None
        return int(m.ullAvailPhys / (1024 * 1024))
    except Exception:
        return None


def vram_mb(timeout=3):
    """(used, total)；拿不到就 (None, None)——不当 0，避免画成假曲线。"""
    try:
        p = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            capture_output=True, timeout=timeout, text=True,
            creationflags=0x08000000)
        if p.returncode != 0:
            return None, None
        first = (p.stdout or "").strip().splitlines()[0]
        u, t = [x.strip() for x in first.split(",")[:2]]
        return int(float(u)), int(float(t))
    except Exception:
        return None, None


def mutex_state():
    """查 vram_lock.py 用的那个命名互斥体：free / held / absent / error。

    只 OpenMutex + WaitForSingleObject(0)，绝不 CreateMutex——
    创建会「顺手持有」，那就成了第二套锁。
    """
    if _k32 is None:
        return "error"
    try:
        SYNCHRONIZE = 0x00100000
        h = _k32.OpenMutexW(SYNCHRONIZE, False, MUTEX_NAME)
        if not h:
            return "absent"
        try:
            r = _k32.WaitForSingleObject(h, 0)
            if r == 0x00000000:      # WAIT_OBJECT_0
                return "free"
            if r == 0x00000102:      # WAIT_TIMEOUT -> 有人在持有
                return "held"
            if r == 0x00000080:      # WAIT_ABANDONED
                return "free"
            return "error"
        finally:
            _k32.CloseHandle(h)
    except Exception:
        return "error"


def _port_up(port, timeout=0.4):
    import socket
    s = socket.socket()
    s.settimeout(timeout)
    try:
        return s.connect_ex(("127.0.0.1", int(port))) == 0
    finally:
        s.close()


# --------------------------------------------------------- llm.log 解析

_RE_TASK = re.compile(r"\|\s*task\s+(\d+)")
_RE_PROMPT = re.compile(r"prompt eval time\s*=\s*([\d.]+) ms\s*/\s*(\d+) tokens"
                        r"(?:\s*\([^)]*?([\d.]+) tokens per second\))?")
_RE_EVAL = re.compile(r"(?<!prompt )(?<!/)eval time\s*=\s*([\d.]+) ms\s*/\s*(\d+) tokens"
                      r"(?:\s*\([^)]*?([\d.]+) tokens per second\))?")
_RE_TOTAL = re.compile(r"total time\s*=\s*([\d.]+) ms\s*/\s*(\d+) tokens")
_RE_ACC = re.compile(r"draft acceptance\s*=\s*([\d.]+)\s*\(\s*(\d+) accepted\s*/\s*(\d+) generated\)"
                     r",\s*mean len\s*=\s*([\d.]+)")
_RE_GEN = re.compile(r"n_gen\s*=\s*(\d+),\s*tg\s*=\s*([\d.]+) t/s")


# 2026-12-10（ingest 修复配套）：parse_lines 的单任务累积状态 cur。
# 原来每次 ingest 都从零开始累积，批次边界恰好落在一个请求中间时
# （比如 draft acceptance 行下一轮才到），这个请求的尾字段就永久丢了，
# 「分批吸收」与「一次读完」对不上。现在把未完成的 cur 跨调用保留：
#   · ingest 每轮把 cur 存进 pos 文件的 "cur" 键（随 offset 一起原子落盘）；
#   · 进程重启后从 pos 恢复，语义不变；pos 损坏则退回无状态（与旧行为一致）。
# 单进程单线程消费（asyncio.to_thread 串行调用），不存在并发写 cur 的问题。
_CUR = {}

_CUR_KEYS = ("task", "prompt_ms", "prompt_tokens", "prompt_tps",
             "gen_ms", "gen_tps", "gen_tokens", "total_ms",
             "accept_rate", "accept_len")


def _cur_save():
    """把未完成的 cur 收成可 JSON 序列化的形状。"""
    return {k: _CUR[k] for k in _CUR_KEYS if k in _CUR}


def _cur_restore():
    """从 pos 文件恢复 cur；没有/坏了就清空（与旧行为一致，不炸）。"""
    _CUR.clear()
    try:
        d = _read_pos().get("cur")
        if isinstance(d, dict):
            for k in _CUR_KEYS:
                if k in d:
                    _CUR[k] = d[k]
    except Exception:
        _CUR.clear()


def _flush(pending, rows):
    """把一个 task 的累积结果收成一行。"""
    if not pending:
        return
    t = pending.pop("task", None)
    if t is None:
        return
    gen_tokens = pending.get("gen_tokens")
    gen_tps = pending.get("gen_tps")
    if gen_tokens is None or gen_tps is None:
        # 没有 n_gen 行（比如只有 prompt）就不算生成任务
        if pending.get("total_ms") is None:
            return
    rows.append({
        "ts": time.time(),
        "task": str(t),
        "prompt_tokens": pending.get("prompt_tokens"),
        "prompt_tps": pending.get("prompt_tps"),
        "gen_tokens": gen_tokens,
        "gen_tps": gen_tps,
        "total_ms": pending.get("total_ms"),
        "accept_rate": pending.get("accept_rate"),
        "accept_len": pending.get("accept_len"),
        "ttft_ms": pending.get("prompt_ms"),
    })


def parse_lines(lines, carry=None):
    """把 llm.log 的若干行解析成请求行。纯函数，便于故障注入单测。"""
    rows = []
    cur = carry if carry is not None else {}
    # carry 模式（ingest 增量）下，结尾不能无条件 _flush：半截任务提前落库，
    # 它的尾行下一轮会另起一个 cur，造成同任务两行（重复入库）。
    defer_tail_flush = carry is not None

    def ensure(tid):
        if cur.get("task") != tid:
            _flush(cur, rows)
            cur.clear()
            cur["task"] = tid

    for ln in lines:
        m = _RE_TASK.search(ln)
        if not m:
            continue
        tid = m.group(1)
        if "print_timing" not in ln:
            # 别的行也带 task id（slot release 等），只用来收尾
            if "release" in ln and cur.get("task") == tid:
                _flush(cur, rows)
            continue
        ensure(tid)
        mm = _RE_PROMPT.search(ln)
        if mm:
            cur["prompt_ms"] = float(mm.group(1))
            cur["prompt_tokens"] = int(mm.group(2))
            if mm.group(3):
                cur["prompt_tps"] = float(mm.group(3))
            continue
        mm = _RE_EVAL.search(ln)
        if mm and "prompt eval" not in ln:
            cur["gen_ms"] = float(mm.group(1))
            if mm.group(3):
                cur["gen_tps"] = float(mm.group(3))
            continue
        mm = _RE_TOTAL.search(ln)
        if mm:
            cur["total_ms"] = float(mm.group(1))
            continue
        mm = _RE_ACC.search(ln)
        if mm:
            cur["accept_rate"] = float(mm.group(1))
            cur["accept_len"] = float(mm.group(4))
            _flush(cur, rows)        # 接受率是最后一行，收到即落
            continue
        mm = _RE_GEN.search(ln)
        if mm:
            cur["gen_tokens"] = int(mm.group(1))
            cur["gen_tps"] = float(mm.group(2))
    if not defer_tail_flush:
        _flush(cur, rows)
    return rows


def _read_pos():
    try:
        return json.loads(POS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_pos(d):
    try:
        tmp = POS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(d), encoding="utf-8")
        tmp.replace(POS_PATH)
    except Exception:
        pass


def ingest_llm_log():
    """增量吸 llm.log：只读新增部分，文件被截断/轮转就从头来。

    offset 契约（2026-12-10 修复）：严格的文件**字节**位置 = 已消化掉的字节数。
    原实现用文本模式读，universal newlines 把 CRLF 转成 LF，且用「解码后文本再
    encode」估算字节数，还假设行尾只有 1 字节 —— 三者叠加导致 offset 每轮漂移
    （每行少算约 1 字节），分批吸收时重复入库/漏行。现在一律二进制读、
    只推进到最后一个完整行尾（\n 字节）为止，半行留到下一轮。
    """
    if not LLM_LOG.exists():
        _CUR.clear()          # 日志没了，悬着的半截任务也作废，不留脏状态
        return 0
    st = LLM_LOG.stat()
    pos = _read_pos()
    off = int(pos.get("offset") or 0)
    rotated = st.st_size < off            # 轮转/截断
    if st.st_size < off:            # 轮转/截断
        off = 0
        _CUR.clear()               # 新文件从头来，旧文件的半截任务不能续在这里
    if st.st_size == off:
        return 0
    rows = []
    with open(LLM_LOG, "rb") as f:
        f.seek(off)
        chunk = f.read(2 * 1024 * 1024)   # 单轮最多 2MB（字节），避免一次读太多
    if not chunk:
        return 0
    # 只消化完整行：切到最后一个 \n（含）为止；\n 不会出现在 UTF-8 多字节
    # 序列内部，所以这样切永远不会把字符切半。半行留在下一轮。
    nl = chunk.rfind(b"\n")
    if nl < 0:
        return 0            # 还没有完整行，offset 不动，下轮再看
    off += nl + 1           # off 严格等于已消化的字节数
    text = chunk[: nl + 1].decode("utf-8", errors="replace")
    lines = text.splitlines()
    # 轮转时不能 _cur_restore：pos 里存的是旧文件的半截任务，
    # 恢复到新文件头上会把旧数据串进来（实测踩过：截断后旧 cur 复活）。
    if not rotated:
        _cur_restore()
    rows = parse_lines(lines, carry=_CUR)
    if rows:
        with _LOCK, _conn() as c:
            for r in rows:
                c.execute("""INSERT OR REPLACE INTO llm_reqs
                    (ts,task,prompt_tokens,prompt_tps,gen_tokens,gen_tps,total_ms,
                     accept_rate,accept_len,ttft_ms) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                          (r["ts"], r["task"], r["prompt_tokens"], r["prompt_tps"],
                           r["gen_tokens"], r["gen_tps"], r["total_ms"],
                           r["accept_rate"], r["accept_len"], r["ttft_ms"]))
            c.commit()
    _write_pos({"offset": off, "cur": _cur_save()})
    return len(rows)


# ------------------------------------------------------------------ 采样

_STATE = {"started": None, "ticks": 0, "last_error": "", "providers": {}}


# ------------------------------------------------------------------ 任务指标（I6）
# 指标必须挂在**我们自己的 task_id** 上。llama-server 日志里的 task 是它的槽位号，
# 和队列任务没有对应关系；从日志反推等于认错人。
# 这里只在任务结束那一刻写一次，来源是引擎自己上报的 usage —— 已经发生的事实，不用猜。

def _norm_usage(result):
    """把三种引擎的返回值收敛成统一口径：prompt/gen/cache/total/tok_s。

    · pi / agent ：result["usage"] = {input, output, cacheRead, totalTokens}（累计快照）
    · chat       ：result["tokens"] = predicted_n，result["tok_per_s"]
    · image      ：没有 token 概念，返回空
    """
    u = {}
    r = result or {}
    src = r.get("usage") if isinstance(r.get("usage"), dict) else None
    if not src and isinstance(r.get("done"), dict):
        src = r["done"].get("usage") or r["done"].get("done") or None
    if isinstance(src, dict) and src:
        u["prompt_tokens"] = src.get("input")
        u["gen_tokens"] = src.get("output")
        u["cache_read"] = src.get("cacheRead")
        u["total_tokens"] = src.get("totalTokens")
        if u["total_tokens"] is None and src.get("total_tokens") is not None:
            u["total_tokens"] = src.get("total_tokens")
        if u["gen_tokens"] is None and src.get("completion_tokens") is not None:
            u["gen_tokens"] = src.get("completion_tokens")
        if u["prompt_tokens"] is None and src.get("prompt_tokens") is not None:
            u["prompt_tokens"] = src.get("prompt_tokens")
    if u.get("gen_tokens") is None and r.get("tokens") is not None:
        u["gen_tokens"] = r.get("tokens")
    if u.get("tok_per_s") is None and r.get("tok_per_s") is not None:
        u["tok_per_s"] = r.get("tok_per_s")
    secs = r.get("seconds")
    if u.get("tok_per_s") is None and u.get("gen_tokens") and secs:
        try:
            u["tok_per_s"] = round(float(u["gen_tokens"]) / float(secs), 2)
        except Exception:
            pass
    return u


def record_task(task, result=None, state=None, error=""):
    """任务结束/失败时写一行指标：task_id 是主键，重复写只更新最后状态。

    只记录事实：花多少 token、跑多久、几轮、几个工具、失败几次。
    记录失败绝不能影响任务本身，所以整段吞异常。
    """
    try:
        if not isinstance(task, dict):
            return False
        tid = str(task.get("id") or "").strip()
        if not tid:
            return False
        r = result if isinstance(result, dict) else {}
        d = r.get("done") if isinstance(r.get("done"), dict) else {}
        u = _norm_usage(r) or _norm_usage(d)
        t0, t1 = task.get("started"), task.get("finished")
        secs = r.get("seconds")
        if secs is None and t0 and t1:
            secs = round(float(t1) - float(t0), 1)
        # 工具统计要兼容两种形状：
        #   · _task_exec_agent 返回 tools = ["read_file", ...]（纯名字字符串）
        #   · pi 的 done 事件返回 tools = [{"name":..., "ok":True}, ...]（带成功标记）
        # 失败数只认能判定的 dict；纯名字无法判定，就不算失败（不瞎报）。
        tools = r.get("tools") or []
        if not tools:
            tools = d.get("tools") or []
        n_tools = 0
        n_fail = 0
        for x in (tools or []):
            if isinstance(x, dict):
                n_tools += 1
                if x.get("ok") is False or x.get("outcome") == "failed":
                    n_fail += 1
            elif isinstance(x, str) and x.strip():
                n_tools += 1
        row = (
            tid, time.time(),
            str(task.get("kind") or ""), str(task.get("engine") or ""),
            str(r.get("model") or d.get("model") or task.get("model") or ""),
            secs, (r.get("rounds") if r.get("rounds") is not None else d.get("rounds")),
            n_tools, n_fail,
            u.get("prompt_tokens"), u.get("gen_tokens"), u.get("cache_read"),
            u.get("total_tokens"), u.get("tok_per_s"),
            (len(str(r.get("text") or "")) or None),
            str(state or task.get("state") or ""),
        )
        with _LOCK, _conn() as c:
            c.execute("""INSERT INTO task_usage
                (task_id,ts,kind,engine,model,seconds,rounds,tool_calls,tool_failures,
                 prompt_tokens,gen_tokens,cache_read,total_tokens,tok_per_s,
                 result_chars,state)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(task_id) DO UPDATE SET
                  ts=excluded.ts, state=excluded.state,
                  seconds=COALESCE(excluded.seconds, seconds),
                  rounds=COALESCE(excluded.rounds, rounds),
                  -- 下面这些「只增不减」：重试可能会用 0 token 覆盖掉上一次的真实用量，
                  -- 而 SQLite 的 MAX(a,b) 遇 NULL 会返回 NULL，COALESCE 又不认 0 是空，
                  -- 所以显式用 CASE 比大小（NULL 当 0 处理，但绝不用 0 覆盖已有正值）。
                  tool_calls=CASE WHEN COALESCE(excluded.tool_calls,0) > COALESCE(tool_calls,0)
                                  THEN excluded.tool_calls ELSE tool_calls END,
                  tool_failures=CASE WHEN COALESCE(excluded.tool_failures,0) > COALESCE(tool_failures,0)
                                     THEN excluded.tool_failures ELSE tool_failures END,
                  prompt_tokens=CASE WHEN COALESCE(excluded.prompt_tokens,0) > COALESCE(prompt_tokens,0)
                                     THEN excluded.prompt_tokens ELSE prompt_tokens END,
                  gen_tokens=CASE WHEN COALESCE(excluded.gen_tokens,0) > COALESCE(gen_tokens,0)
                                  THEN excluded.gen_tokens ELSE gen_tokens END,
                  cache_read=CASE WHEN COALESCE(excluded.cache_read,0) > COALESCE(cache_read,0)
                                  THEN excluded.cache_read ELSE cache_read END,
                  total_tokens=CASE WHEN COALESCE(excluded.total_tokens,0) > COALESCE(total_tokens,0)
                                    THEN excluded.total_tokens ELSE total_tokens END,
                  tok_per_s=COALESCE(excluded.tok_per_s, tok_per_s),
                  result_chars=CASE WHEN COALESCE(excluded.result_chars,0) > COALESCE(result_chars,0)
                                    THEN excluded.result_chars ELSE result_chars END,
                  model=CASE WHEN excluded.model<>'' THEN excluded.model ELSE model END""",
                      row)
            c.commit()
        return True
    except Exception:
        return False


def task_usage(tid=None, limit=50):
    """读回任务指标。tid 给了就查单条，否则返回最近 limit 条。"""
    try:
        with _LOCK, _conn() as c:
            if tid:
                r = c.execute("SELECT * FROM task_usage WHERE task_id=?",
                              (str(tid),)).fetchone()
                return dict(r) if r else None
            rows = c.execute("SELECT * FROM task_usage ORDER BY ts DESC LIMIT ?",
                             (int(limit),)).fetchall()
            return [dict(x) for x in rows]
    except Exception:
        return None if tid else []


def sample_once():
    p = _STATE["providers"]
    vu, vt = vram_mb()
    qw = qr = None
    try:
        if p.get("queue"):
            qw, qr = p["queue"]()
    except Exception:
        pass
    mode = ""
    try:
        if p.get("mode"):
            mode = p["mode"]() or ""
    except Exception:
        pass
    row = {
        "ts": time.time(),
        "vram_used_mb": vu, "vram_total_mb": vt,
        "ram_free_mb": ram_free_mb(),
        "q_waiting": qw, "q_running": qr,
        "mode": mode,
        "llm_up": 1 if _port_up(LLM_PORT) else 0,
        "comfy_up": 1 if _port_up(COMFY_PORT) else 0,
        "mutex_held": 1 if mutex_state() == "held" else 0,
    }
    with _LOCK, _conn() as c:
        c.execute("""INSERT OR REPLACE INTO samples
            (ts,vram_used_mb,vram_total_mb,ram_free_mb,q_waiting,q_running,
             mode,llm_up,comfy_up,mutex_held) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                  (row["ts"], row["vram_used_mb"], row["vram_total_mb"],
                   row["ram_free_mb"], row["q_waiting"], row["q_running"],
                   row["mode"], row["llm_up"], row["comfy_up"], row["mutex_held"]))
        c.commit()
    _STATE["ticks"] += 1
    if _STATE["ticks"] % 360 == 0:      # 约每小时清一次过期
        cutoff = time.time() - RETENTION_DAYS * 86400
        with _LOCK, _conn() as c:
            c.execute("DELETE FROM samples WHERE ts < ?", (cutoff,))
            c.execute("DELETE FROM llm_reqs WHERE ts < ?", (cutoff,))
            c.commit()
    return row


async def _sampler():
    # 2026-12-09：事件循环延迟探针。
    # 为什么需要：轮3 那批 asyncio.to_thread 修复说明「同步阻塞把循环卡住」是这类服务的通病，
    # 而它平时不报错、只在高峰期表现为「整机都慢」。这里量的是「该醒的点实际晚了多少」，
    # 每轮采样对比一次，lag 涨上去就说明有人在循环里干重活。零新增任务，复用已有采样节奏。
    expect = time.monotonic() + SAMPLE_SEC
    while True:
        try:
            await asyncio.to_thread(ingest_llm_log)
            await asyncio.to_thread(sample_once)
            _STATE["last_error"] = ""
        except Exception as e:
            _STATE["last_error"] = repr(e)
        now = time.monotonic()
        lag_ms = max(0.0, (now - expect) * 1000.0)
        _STATE["lag_ms"] = round(lag_ms, 1)
        _STATE["lag_max_ms"] = round(max(_STATE.get("lag_max_ms", 0.0), lag_ms), 1)
        hist = _STATE.setdefault("lag_hist", [])
        hist.append(round(lag_ms, 1))
        del hist[:-20]
        expect = now + SAMPLE_SEC
        await asyncio.sleep(SAMPLE_SEC)


# ------------------------------------------------------------------ HTTP

def _q(seconds, limit=2000):
    cutoff = time.time() - float(seconds)
    with _LOCK, _conn() as c:
        s = [dict(r) for r in c.execute(
            "SELECT * FROM samples WHERE ts >= ? ORDER BY ts ASC LIMIT ?",
            (cutoff, limit))]
        r = [dict(x) for x in c.execute(
            "SELECT * FROM llm_reqs WHERE ts >= ? ORDER BY ts ASC LIMIT ?",
            (cutoff, limit))]
    return s, r


def _agg(samples, reqs):
    """聚合：把「最近 N 分钟」压成几个能看的数。"""
    out = {"samples": len(samples), "reqs": len(reqs)}

    def _nums(key):
        return [x[key] for x in samples if x.get(key) is not None]

    v = _nums("vram_used_mb")
    r = _nums("ram_free_mb")
    if v:
        out["vram_used_mb"] = {"min": min(v), "max": max(v),
                               "avg": round(sum(v) / len(v), 1),
                               "last": v[-1]}
    if r:
        out["ram_free_mb"] = {"min": min(r), "max": max(r),
                              "avg": round(sum(r) / len(r), 1),
                              "last": r[-1]}
    g = [x["gen_tps"] for x in reqs if x.get("gen_tps")]
    if g:
        g = sorted(g)
        out["gen_tps"] = {"n": len(g), "min": round(g[0], 2),
                          "median": round(g[len(g) // 2], 2),
                          "max": round(g[-1], 2)}
    a = [x["accept_rate"] for x in reqs if x.get("accept_rate")]
    if a:
        a = sorted(a)
        out["accept_rate"] = {"n": len(a), "min": round(a[0], 5),
                              "median": round(a[len(a) // 2], 5),
                              "max": round(a[-1], 5)}
    t = [x["ttft_ms"] for x in reqs if x.get("ttft_ms")]
    if t:
        t = sorted(t)
        out["ttft_ms"] = {"n": len(t), "median": round(t[len(t) // 2], 1),
                          "max": round(t[-1], 1)}
    p = [x["prompt_tps"] for x in reqs if x.get("prompt_tps")]
    if p:
        p = sorted(p)
        out["prefill_tps"] = {"n": len(p), "median": round(p[len(p) // 2], 2)}
    modes = [x.get("mode") for x in samples if x.get("mode")]
    if modes:
        out["mode_last"] = modes[-1]
    return out


_BRIEF_DIR = os.path.join(os.path.expanduser("~"), "projects", "daily-news")


_QIS_PATH = os.environ.get("WB_QIS_PATH", r"<PROJECTS>/investment-os/contracts/factors-qis.json")


def qis_payload():
    """QIS 因子打分摘要（只读 contracts/factors-qis.json）—— 给手机「简报 → 持仓/大盘」卡片。

    「说人话」用：score 是 68 只 ETF 的相对排名（0~100 分），不是收益预测。
    weight（研究级分配）**故意不发给手机** —— 会被读成「该买这么多」。
    只读、不缓存；文件最多 ~64KB，20s 一次的简报轮询读得起。
    """
    try:
        with open(_QIS_PATH, encoding="utf-8") as f:
            j = json.load(f)
    except Exception as e:
        return {"ok": False, "error": "读不到 QIS 因子结果：%s" % str(e)[:120]}
    fac = j.get("factors") or {}
    if not isinstance(fac, dict) or not fac:
        return {"ok": False, "error": "QIS 因子结果里没有 factors"}

    # 三因子的横截面百分位（0~100）：直接用产物里的 diagnostics.rank_vectors，口径与
    # qis-factors.rank_percentile 相同（(0,1] 并列取平均秩）。
    rv = ((j.get("diagnostics") or {}).get("effectiveFactorCount") or {}).get("rank_vectors") or {}

    def _pct(name, code):
        try:
            v = (rv.get(name) or {}).get(code)
            return round(float(v) * 100) if v is not None else None
        except Exception:
            return None

    lst = []
    for code, v in fac.items():
        try:
            sc = float(v.get("score"))
        except Exception:
            continue
        lst.append({
            "code": code,
            "name": v.get("name") or code,
            "score": round(sc * 100),
            "mom": _pct("momentum", code),
            "vol": _pct("negVol", code),
            "sma": _pct("smaDev", code),
            "lag": v.get("lagDays"),
        })
    if not lst:
        return {"ok": False, "error": "QIS factors 里没有可用的 score"}
    lst.sort(key=lambda x: (-x["score"], x["code"]))

    today = time.strftime("%Y-%m-%d")
    asof = str(j.get("asOf") or "")
    errs = j.get("errors") or []
    ok = (not errs) and j.get("status") == "ok"
    return {
        "ok": bool(ok),
        "asOf": asof,
        "generatedAt": j.get("generatedAt") or "",
        "n": len(lst),
        "formulaId": j.get("scoreFormulaId") or "",
        "stale": bool(asof and asof != today),
        "errors": errs,
        "warnings": j.get("warnings") or [],
        "status": j.get("status") or "",
        "caliber": j.get("caliber_status") or "",
        "list": lst,
        "factors": [
            {"label": "近半年涨得好不好", "weight": 50},
            {"label": "最近 20 天稳不稳", "weight": 20},
            {"label": "价格比 60 日均线高多少", "weight": 30},
        ],
    }


def brief_payload():
    """每日简报（新闻详读 + GitHub 日榜）—— 给手机壳「简报」视图读。

    手机走原生代理 GET /api/pc/resource 拿本响应，取 .brief。
    文件由 projects/daily-news/{local_digest.py, github_trending.py} 生成
    （cron 09:25/09:30，或在对话里让模型调 brief_refresh）。只读、不缓存。
    """
    def _load(name):
        try:
            with open(os.path.join(_BRIEF_DIR, name), encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
    news = _load("workbench_news.json")
    gh = _load("github_trending.json")
    qis = qis_payload()
    if not news and not gh:
        return {"ok": False, "error": "简报还没生成", "qis": qis}
    return {"ok": True, "news": news, "trending": gh, "qis": qis,
            "serverTime": time.strftime("%Y-%m-%d %H:%M:%S")}


async def h_resource(request):
    p = _STATE["providers"]
    vu, vt = await asyncio.to_thread(vram_mb)
    qw = qr = None
    try:
        if p.get("queue"):
            qw, qr = p["queue"]()
    except Exception:
        pass
    mode = ""
    try:
        if p.get("mode"):
            mode = p["mode"]() or ""
    except Exception:
        pass
    return web.json_response({
        "ok": True,
        "ts": time.time(),
        "gpu": {"vram_used_mb": vu, "vram_total_mb": vt,
                "vram_free_mb": (vt - vu) if (vu is not None and vt) else None,
                "mutex": await asyncio.to_thread(mutex_state)},
        "ram": {"free_mb": await asyncio.to_thread(ram_free_mb)},
        "queue": {"waiting": qw, "running": qr},
        "mode": mode,
        "services": {
            "llm_18102": await asyncio.to_thread(_port_up, LLM_PORT),  # key kept for old clients
            "comfy_8188": await asyncio.to_thread(_port_up, COMFY_PORT),  # key kept; actual port from config
        },
        "sampler": {"started": _STATE["started"], "ticks": _STATE["ticks"],
                    "sample_sec": SAMPLE_SEC, "last_error": _STATE["last_error"]},
        # 事件循环延迟：lag_ms 是最近一次，lag_max_ms 是自启动以来最差的一跳
        "loop": {"lag_ms": _STATE.get("lag_ms"),
                 "lag_max_ms": _STATE.get("lag_max_ms"),
                 "recent": _STATE.get("lag_hist", [])},
        # 每日简报（新闻详读 + GitHub 日榜）：手机壳「简报」视图经 /api/pc/resource 读
        "brief": await asyncio.to_thread(brief_payload),
    })


async def h_resource_live(request):
    """2026-12-18：/api/resource 的精简版 —— 不含 brief（~20KB）。手机「任务」页每 5s 只轮询实时指标，
    以前每次都被迫把简报正文一起搬（28.8KB → ~9KB）。旧 /api/resource 保持不动（向后兼容旧壳）。"""
    p = _STATE["providers"]
    vu, vt = await asyncio.to_thread(vram_mb)
    qw = qr = None
    try:
        if p.get("queue"):
            qw, qr = p["queue"]()
    except Exception:
        pass
    mode = ""
    try:
        if p.get("mode"):
            mode = p["mode"]() or ""
    except Exception:
        pass
    return web.json_response({
        "ok": True,
        "ts": time.time(),
        "gpu": {"vram_used_mb": vu, "vram_total_mb": vt,
                "vram_free_mb": (vt - vu) if (vu is not None and vt) else None,
                "mutex": await asyncio.to_thread(mutex_state)},
        "ram": {"free_mb": await asyncio.to_thread(ram_free_mb)},
        "queue": {"waiting": qw, "running": qr},
        "mode": mode,
        "services": {"llm_18102": await asyncio.to_thread(_port_up, LLM_PORT),
                     "comfy_8188": await asyncio.to_thread(_port_up, COMFY_PORT)},
        "sampler": {"started": _STATE["started"], "ticks": _STATE["ticks"],
                    "sample_sec": SAMPLE_SEC, "last_error": _STATE["last_error"]},
        "loop": {"lag_ms": _STATE.get("lag_ms"), "lag_max_ms": _STATE.get("lag_max_ms")},
    }, headers={"Cache-Control": "no-store"})


async def h_task_usage(request):
    """任务级指标：GET /api/tasks/{tid}/usage 或 /api/task_usage?limit=50

    返回的是「这个任务花了多少 token / 跑多久 / 几轮 / 几个工具 / 失败几次」。
    和 llm_reqs 的区别：那张表记的是 llama 每次请求（槽位号），这里记的是我们的任务。
    """
    tid = (request.match_info.get("tid") or request.query.get("task_id") or "").strip()
    try:
        if tid:
            row = await asyncio.to_thread(task_usage, tid)
            if not row:
                return web.json_response({"ok": False, "error": "E_NOUSAGE",
                                          "message": "这个任务还没有指标记录"
                                                     "（可能是 2026-12-08 之前的老任务，或还没结束）"},
                                         status=404)
            return web.json_response({"ok": True, "usage": row})
        try:
            limit = max(1, min(500, int(request.query.get("limit") or 50)))
        except Exception:
            limit = 50
        rows = await asyncio.to_thread(task_usage, None, limit)
        return web.json_response({"ok": True, "count": len(rows), "items": rows})
    except Exception as e:
        return web.json_response({"ok": False, "error": "E_USAGE",
                                  "message": "%r" % e}, status=500)


async def h_metrics(request):
    try:
        minutes = float(request.query.get("minutes") or 60)
    except Exception:
        minutes = 60
    s, r = await asyncio.to_thread(_q, minutes * 60)
    return web.json_response({"ok": True, "window_min": minutes,
                             "summary": _agg(s, r),
                             "recent_reqs": sorted(r, key=lambda x: -x["ts"])[:20]})


async def h_history(request):
    try:
        minutes = float(request.query.get("minutes") or 60)
    except Exception:
        minutes = 60
    s, _ = await asyncio.to_thread(_q, minutes * 60, 5000)
    return web.json_response({"ok": True, "window_min": minutes,
                             "count": len(s), "points": s})


def register(app, providers=None):
    """挂进 wb_api：register(app, {"queue": fn, "mode": fn})。"""
    init()
    _STATE["providers"] = providers or {}
    _STATE["started"] = time.time()
    app.router.add_get("/api/resource", h_resource)
    app.router.add_get("/api/resource/live", h_resource_live)
    app.router.add_get("/api/task_usage", h_task_usage)
    app.router.add_get("/api/tasks/{tid}/usage", h_task_usage)
    app.router.add_get("/api/metrics", h_metrics)
    app.router.add_get("/api/metrics/history", h_history)

    async def _boot(app_):
        asyncio.create_task(_sampler())

    app.on_startup.append(_boot)
    return True

