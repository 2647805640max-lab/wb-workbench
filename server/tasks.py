# -*- coding: utf-8 -*-
"""统一任务队列（FIFO）—— 文本任务与图像任务共用一个资源池。

依据《PC 算力工作台 移动端 UI 设计方案 v1.0》§3.4「已确认的队列规则」：
    提交 → 自动入队；严格 FIFO；不允许调序；
    等待任务可删除、不可编辑；执行中任务不可抢占 / 中断 / 删除 / 修改；
    失败自动重试一次，仍失败则记录原因、跳过并继续后续任务；
    当前任务完成并保存结果后，才允许卸载旧模型、加载目标模型。

与旧接口的关系（都不破坏）：
    · POST /api/image  不再立刻 `asyncio.create_task(_image_runner)`，改成建队列任务；
      JOBS 里的 job 记录照旧，`GET /api/job/{id}` 的行为不变（老页面还能轮询）。
    · POST /api/tasks   新接口：文本（chat / agent）与图像统一入队。
    · 直连的 /api/chat/stream、/api/agent/stream 保持原样（老页面还在用），
      但队列在切引擎之前会等这些直连任务结束，不会把它们腰斩。

本模块只管「队列 + 状态 + 持久化 + HTTP」；真正怎么执行由 wb_api 注入的
host 回调完成（避免循环 import：wb_api 是 __main__，不能被本模块 import）。
"""
import asyncio
import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from pathlib import Path

from aiohttp import web

_HERE = Path(__file__).resolve().parent        # 审计 P2-11
DB_PATH = Path(os.environ.get("WB_TASKS_DB") or (_HERE / "state" / "tasks.db"))
_LOCK = threading.Lock()

MAX_KEEP = 400          # 库里最多保留多少条（超出删最老的终态任务）
RETRY_MAX = 1           # 失败自动重试次数（设计：自动重试一次）
IDEM_TTL = 900.0        # 旧 /api/tasks 队列幂等窗口（秒）；v2 新契约见 IDEM_KEY_TTL
IDEM_KEY_TTL = float(os.environ.get("WB_IDEM_KEY_TTL") or 86400.0)  # client_msg_id 持久映射（至少 24h）
RESOURCE_WAIT_SEC = 25  # 资源不足时隔多少秒再试
RESOURCE_WAIT_MAX = 10  # 最多等多少次（约 4 分钟），再多就判失败
TERMINAL = ("done", "failed", "cancelled")
STATES = ("waiting", "running") + TERMINAL
LEASE_SEC = float(os.environ.get("WB_TASK_LEASE_SEC") or 30.0)
HEARTBEAT_SEC = float(os.environ.get("WB_TASK_HEARTBEAT_SEC") or 5.0)
_INSTANCE_LOCK = {"fh": None, "ok": False}


def acquire_instance_lock():
    """单实例执行锁（Windows msvcrt / POSIX fcntl）。旧进程仍活着时新进程拿不到锁，
    启动恢复不得把旧进程正在跑的任务误判 failed（e967 事故的最小防线）。"""
    if _INSTANCE_LOCK["ok"]:
        return True
    try:
        import msvcrt
        path = DB_PATH.parent / "wb_api.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(path, "a+b")
        fh.seek(0, os.SEEK_END)
        if fh.tell() == 0:
            fh.write(b"0")
            fh.flush()
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            fh.close()
            return False
        try:
            fh.seek(0)
            fh.write(("%d" % os.getpid()).encode("ascii").ljust(8, b" "))
            fh.flush()
        except Exception:
            pass
        _INSTANCE_LOCK["fh"] = fh
        _INSTANCE_LOCK["ok"] = True
        return True
    except ImportError:
        try:
            import fcntl
            path = DB_PATH.parent / "wb_api.lock"
            fh = open(path, "a+b")
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                fh.close()
                return False
            _INSTANCE_LOCK["fh"] = fh
            _INSTANCE_LOCK["ok"] = True
            return True
        except Exception:
            return False
    except Exception:
        return False


def instance_lock_held():
    return bool(_INSTANCE_LOCK["ok"])


def release_instance_lock():
    """只供测试/优雅关闭使用；正常进程退出时 OS 自动释放文件锁。"""
    fh = _INSTANCE_LOCK.get("fh")
    _INSTANCE_LOCK["fh"] = None
    _INSTANCE_LOCK["ok"] = False
    if fh is not None:
        try:
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        try:
            fh.close()
        except Exception:
            pass


def _task_has_effects_c(c, task_id):
    try:
        row = c.execute("SELECT 1 FROM tool_executions WHERE task_id=? AND effect_class!='READ' "
                        "AND status IN ('STARTED','SUCCEEDED','UNKNOWN','FAILED') LIMIT 1",
                        (task_id,)).fetchone()
        return bool(row)
    except Exception:
        return False


def task_has_effects(task_id):
    """任务是否已有非 READ 工具执行/意图（用于禁止自动重试，防重复副作用）。"""
    try:
        with _LOCK, _conn() as c:
            return _task_has_effects_c(c, task_id)
    except Exception:
        # 读不到账本时按'可能有副作用'处理，宁可不自动重试
        return True


def ensure_attempt(t):
    """在 attempt 开始时确保 task_attempts 有对应行（用于重试 attempts=2..）。"""
    with _LOCK, _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        _ensure_attempt(c, t, status="running")
        c.commit()
    return t
# v2.0 Phase 1（2026-12-22）：顶层 state 保持旧五态（兼容 C3），新增 version/CAS、
# 事件账本、attempt 账本、租约与 recovery 子对象。恢复语义（UNKNOWN/WAITING_REVIEW 等）
# 写在 recovery_state 列，旧客户端仍只看到旧枚举。
LEGAL_TRANSITIONS = {
    "waiting": {"waiting", "running", "cancelled", "failed"},
    "running": {"running", "waiting", "done", "failed", "cancelled"},
    "done": {"done"},
    "failed": {"failed"},
    "cancelled": {"cancelled"},
}
EVENT_BY_STATE = {"waiting": "task.queued", "running": "task.started",
                  "done": "task.succeeded", "failed": "task.failed",
                  "cancelled": "task.cancelled"}


class StateConflictError(RuntimeError):
    """状态/版本冲突：非法转换、终态回写、或 CAS 失败。"""


def _append_event(c, task_id, event_type, payload=None, trace_id="", created_at=None):
    """在调用者已持有的事务连接上追加事件（同一事务，失败一起回滚）。"""
    seq = (c.execute("SELECT COALESCE(MAX(sequence),0) FROM task_events WHERE task_id=?",
                     (task_id,)).fetchone()[0] or 0) + 1
    c.execute("INSERT INTO task_events(event_uid,task_id,sequence,event_type,payload_json,"
              "trace_id,created_at) VALUES(?,?,?,?,?,?,?)",
              ("evt_" + uuid.uuid4().hex, task_id, int(seq), event_type,
               json.dumps(payload or {}, ensure_ascii=False, default=str),
               trace_id or "", float(created_at or time.time())))
    return int(seq)


def _backfill_events(c):
    """旧库升级：给没有任何事件的既有任务补最小历史（created/accepted/末态），
    只追加事件，不改旧任务行/不改 timeline；已有事件的跳过（幂等）。"""
    try:
        rows = c.execute(
            "SELECT id,state,kind,source,created,started,finished,trace_id FROM tasks t "
            "WHERE NOT EXISTS (SELECT 1 FROM task_events e WHERE e.task_id=t.id)").fetchall()
    except Exception:
        return 0
    n = 0
    for r in rows:
        try:
            tid = r["id"]; st = r["state"]; src = r["source"] or "queue"
            created = float(r["created"] or time.time())
            trace = r["trace_id"] or ""
            _append_event(c, tid, "task.created", {"state": st, "source": src, "kind": r["kind"],
                                                    "backfill": True}, trace, created)
            _append_event(c, tid, "task.accepted", {"state": st, "backfill": True}, trace, created)
            et = EVENT_BY_STATE.get(st, "task.state_changed")
            _append_event(c, tid, et, {"to": st, "backfill": True},
                          trace, float(r["finished"] or r["started"] or created))
            n += 1
        except Exception:
            pass
    return n


def _ensure_attempt(c, t, status="running", error=None, result=None):
    """记录 attempt（task_attempts）；同一 (task_id, attempt_number) 幂等。"""
    if not t or not t.get("id"):
        return None
    attempt_no = max(1, int(t.get("attempts") or 1))
    aid = "%s:a%d" % (t["id"], attempt_no)
    now = time.time()
    c.execute("INSERT OR IGNORE INTO task_attempts(attempt_id,task_id,attempt_number,started_at,"
              "status,worker_id) VALUES(?,?,?,?,?,?)",
              (aid, t["id"], attempt_no, t.get("started") or now, "running",
               t.get("worker_id") or ""))
    if status in ("done", "failed", "cancelled"):
        c.execute("UPDATE task_attempts SET status=?, finished_at=?, error_json=?, result_json=? "
                  "WHERE attempt_id=? AND finished_at IS NULL",
                  (status, time.time(),
                   json.dumps(error, ensure_ascii=False, default=str) if error else None,
                   json.dumps(result, ensure_ascii=False, default=str) if result is not None else None,
                   aid))
    return aid

# 资源类错误：不是任务本身失败，而是 PC 暂时没资源（内存/显存/引擎起不来）。
# 这类错误回到等待队列、过一会儿再试，不消耗「失败自动重试一次」的名额。
_RESOURCE_HINTS = ("内存", "显存", "闸门", "E_RAM", "E_VRAM", "E_START", "E_TIMEOUT",
                   "启动超时", "切换超时", "可用内存", "没连上", "不在场")


def is_resource_error(msg):
    m = str(msg or "")
    return any(h in m for h in _RESOURCE_HINTS)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    kind TEXT,
    engine TEXT,
    workspace TEXT,
    state TEXT,
    phase TEXT,
    title TEXT,
    params TEXT,
    result TEXT,
    attempts INTEGER DEFAULT 0,
    error TEXT,
    session_id TEXT,
    idem_key TEXT,
    job_id TEXT,
    created REAL,
    started REAL,
    finished REAL,
    timeline TEXT,
    source TEXT DEFAULT 'queue',
    version INTEGER NOT NULL DEFAULT 1,
    accepted_at REAL,
    updated_at REAL,
    retry_count INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER NOT NULL DEFAULT 0,
    worker_id TEXT,
    lease_expires_at REAL,
    heartbeat_at REAL,
    priority INTEGER NOT NULL DEFAULT 2,
    trace_id TEXT,
    next_retry_at REAL,
    recovery_state TEXT NOT NULL DEFAULT '',
    recovery_detail TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created DESC);
CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state);
CREATE INDEX IF NOT EXISTS idx_tasks_idem ON tasks(idem_key);
CREATE TABLE IF NOT EXISTS idem_keys (
    key TEXT PRIMARY KEY,
    request_sha TEXT NOT NULL,
    task_id TEXT NOT NULL,
    session_id TEXT NOT NULL DEFAULT '',
    created REAL NOT NULL,
    expires REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_idem_keys_expires ON idem_keys(expires);
CREATE TABLE IF NOT EXISTS task_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_uid TEXT UNIQUE,
    task_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    payload_json TEXT,
    trace_id TEXT,
    created_at REAL NOT NULL,
    UNIQUE(task_id, sequence)
);
CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, sequence);
CREATE INDEX IF NOT EXISTS idx_task_events_created ON task_events(created_at);
CREATE TABLE IF NOT EXISTS task_attempts (
    attempt_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    attempt_number INTEGER NOT NULL,
    started_at REAL,
    finished_at REAL,
    status TEXT NOT NULL,
    error_json TEXT,
    result_json TEXT,
    worker_id TEXT,
    UNIQUE(task_id, attempt_number)
);
CREATE INDEX IF NOT EXISTS idx_task_attempts_task ON task_attempts(task_id);
CREATE TABLE IF NOT EXISTS tool_executions (
    execution_id TEXT PRIMARY KEY,
    task_id TEXT,
    run_id TEXT,
    attempt_id TEXT,
    operation_index INTEGER,
    tool_name TEXT NOT NULL,
    effect_class TEXT NOT NULL DEFAULT 'UNKNOWN',
    idempotency_key TEXT UNIQUE,
    status TEXT NOT NULL,
    input_hash TEXT,
    started_at REAL,
    finished_at REAL,
    result_json TEXT,
    error_json TEXT,
    verify_json TEXT,
    actor TEXT
);
CREATE INDEX IF NOT EXISTS idx_tool_exec_task ON tool_executions(task_id);
CREATE INDEX IF NOT EXISTS idx_tool_exec_run ON tool_executions(run_id);
"""

# 旧库需要补齐的 tasks 列（只加列，不改旧列/旧枚举）
_TASKS_EXTRA_COLUMNS = [
    ("version", "INTEGER NOT NULL DEFAULT 1"),
    ("accepted_at", "REAL"),
    ("updated_at", "REAL"),
    ("retry_count", "INTEGER NOT NULL DEFAULT 0"),
    ("max_retries", "INTEGER NOT NULL DEFAULT 0"),
    ("worker_id", "TEXT"),
    ("lease_expires_at", "REAL"),
    ("heartbeat_at", "REAL"),
    ("priority", "INTEGER NOT NULL DEFAULT 2"),
    ("trace_id", "TEXT"),
    ("next_retry_at", "REAL"),
    ("recovery_state", "TEXT NOT NULL DEFAULT ''"),
    ("recovery_detail", "TEXT NOT NULL DEFAULT ''"),
]


# ---------------------------------------------------------------- 存储

def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    # v2.0 Phase 1：显式连接参数。journal_mode=WAL 在 init() 里持久化设置；
    # 这里保证每个连接都有忙等/同步/外键设置（读/写都受益）。
    try:
        c.execute("PRAGMA busy_timeout=10000")
        c.execute("PRAGMA synchronous=FULL")
        c.execute("PRAGMA foreign_keys=ON")
    except Exception:
        pass
    return c


def _backup_before_migration(c):
    """旧库结构升级前做一次完整 online backup（带 SHA-256 与完整性校验）。

    只在新库已存在且缺列/缺表时触发；备份失败则抛错拒绝迁移（宁可不升级）。
    """
    if not DB_PATH.exists() or DB_PATH.stat().st_size == 0:
        return ""
    try:
        bdir = DB_PATH.parent / "backup"
        bdir.mkdir(parents=True, exist_ok=True)
        name = "%s-before-migrate-%s.db" % (DB_PATH.stem, time.strftime("%Y%m%d-%H%M%S"))
        dest = bdir / name
        if dest.exists():
            dest = bdir / (name[:-3] + "-%d.db" % os.getpid())
        dst = sqlite3.connect(str(dest))
        try:
            c.backup(dst)
            chk = dst.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            dst.close()
        if str(chk).lower() != "ok":
            raise RuntimeError("迁移前备份完整性校验失败：%r" % (chk,))
        import hashlib
        digest = hashlib.sha256(dest.read_bytes()).hexdigest()
        dest.with_suffix(dest.suffix + ".sha256").write_text(
            "%s  %s\n" % (digest, dest.name), encoding="utf-8")
        return str(dest)
    except Exception as e:
        raise RuntimeError("迁移前备份失败，拒绝迁移：%r" % (e,))


def backup_db(dest_dir=None, label="daily", keep=14):
    """v2.0 Phase 1：在线备份任务库（SQLite backup API）+ 完整性校验 + SHA-256 + 保留清理。

    不停写、不锁死业务；由启动/脚本调用。返回备份文件绝对路径。
    """
    import hashlib
    bdir = Path(dest_dir) if dest_dir else (DB_PATH.parent / "backup")
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = bdir / ("%s-%s-%s.db" % (DB_PATH.stem, label, stamp))
    if dest.exists():
        dest = bdir / ("%s-%s-%s-%d.db" % (DB_PATH.stem, label, stamp, os.getpid()))
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    try:
        dst = sqlite3.connect(str(dest))
        try:
            c.backup(dst)
            chk = dst.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            dst.close()
    finally:
        c.close()
    if str(chk).lower() != "ok":
        raise RuntimeError("备份完整性校验失败：%r" % (chk,))
    digest = hashlib.sha256(dest.read_bytes()).hexdigest()
    dest.with_suffix(dest.suffix + ".sha256").write_text(
        "%s  %s\n" % (digest, dest.name), encoding="utf-8")
    # 只清理同 label 的旧备份，保留最近 keep 份；不删迁移前备份（before-migrate）
    try:
        olds = sorted(bdir.glob("%s-%s-*.db" % (DB_PATH.stem, label)),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        for p in olds[int(keep):]:
            try:
                p.unlink()
                p.with_suffix(p.suffix + ".sha256").unlink(missing_ok=True)
            except Exception:
                pass
    except Exception:
        pass
    return str(dest)


def auto_backup_if_due(interval_hours=24.0, keep=14):
    """如果距上次 daily 备份超过 interval_hours，则做一次在线备份（启动时调用）。"""
    try:
        bdir = DB_PATH.parent / "backup"
        olds = sorted(bdir.glob("%s-daily-*.db" % DB_PATH.stem),
                      key=lambda p: p.stat().st_mtime, reverse=True) if bdir.exists() else []
        if olds and (time.time() - olds[0].stat().st_mtime) < float(interval_hours) * 3600:
            return ""
        return backup_db(label="daily", keep=keep)
    except Exception:
        return ""


def init():
    with _LOCK:
        c = _conn()
        try:
            try:
                c.execute("PRAGMA journal_mode=WAL")
            except Exception:
                pass
            existing_cols = {r[1] for r in c.execute("PRAGMA table_info(tasks)").fetchall()}
            existing_tables = {r[0] for r in c.execute(
                "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            need_cols = [n for n, _d in _TASKS_EXTRA_COLUMNS if n not in existing_cols]
            need_tables = [t for t in ("task_events", "task_attempts", "tool_executions")
                           if t not in existing_tables]
            if existing_cols and (need_cols or need_tables):
                _backup_before_migration(c)
            c.executescript(_SCHEMA)
            # 2026-12-14：老库没有 source 列；v2.0 Phase 1：补新列（只加列，不重命名/删除）。
            for col, decl in [("source", "TEXT DEFAULT 'queue'")] + _TASKS_EXTRA_COLUMNS:
                if col not in existing_cols:
                    try:
                        c.execute("ALTER TABLE tasks ADD COLUMN %s %s" % (col, decl))
                    except sqlite3.OperationalError as e:
                        if "duplicate column" not in str(e).lower():
                            raise
            try:
                c.execute("DELETE FROM idem_keys WHERE expires <= ?", (time.time(),))
            except Exception:
                pass
            _backfill_events(c)
            c.commit()
        finally:
            c.close()
    return str(DB_PATH)


def _row(r):
    if not r:
        return None
    d = dict(r)
    for k in ("params", "result", "timeline"):
        try:
            d[k] = json.loads(d.get(k) or ("[]" if k == "timeline" else "{}"))
        except Exception:
            d[k] = [] if k == "timeline" else {}
    if not isinstance(d.get("timeline"), list):
        d["timeline"] = []
    return d


def _insert_on(c, t):
    """在调用者已持有的连接上插入任务行 + created/accepted/(queued|started) 事件；不 commit。"""
    now = time.time()
    src = t.get("source") or "queue"
    created = float(t.get("created") or now)
    accepted = float(t.get("accepted_at") or created)
    max_retries = t.get("max_retries")
    if max_retries is None:
        max_retries = 0 if src == "direct" else RETRY_MAX
    c.execute("""INSERT INTO tasks
        (id,kind,engine,workspace,state,phase,title,params,result,attempts,error,
         session_id,idem_key,job_id,created,started,finished,timeline,source,
         version,accepted_at,updated_at,retry_count,max_retries,priority,trace_id)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (t["id"], t["kind"], t.get("engine") or "", t["workspace"], t["state"],
               t.get("phase") or "", t.get("title") or "",
               json.dumps(t.get("params") or {}, ensure_ascii=False),
               json.dumps(t.get("result") or {}, ensure_ascii=False),
               int(t.get("attempts") or 0), t.get("error") or "",
               t.get("session_id") or "", t.get("idem_key") or "", t.get("job_id") or "",
               created, t.get("started"), t.get("finished"),
               json.dumps(t.get("timeline") or [], ensure_ascii=False),
               src, 1, accepted, now, int(t.get("retry_count") or 0), int(max_retries),
               int(t.get("priority") or 2), t.get("trace_id") or ""))
    t["version"] = 1
    t["accepted_at"] = accepted
    t["updated_at"] = now
    _append_event(c, t["id"], "task.created",
                  {"state": t["state"], "source": src, "kind": t["kind"]},
                  t.get("trace_id") or "", now)
    _append_event(c, t["id"], "task.accepted", {"state": t["state"]},
                  t.get("trace_id") or "", now)
    if t["state"] == "waiting":
        _append_event(c, t["id"], "task.queued", {}, t.get("trace_id") or "", now)
    elif t["state"] == "running":
        _append_event(c, t["id"], "task.started", {}, t.get("trace_id") or "", now)
        _ensure_attempt(c, t, status="running")
    return t


def insert(t):
    with _LOCK, _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        _insert_on(c, t)
        c.commit()
    return t


def _save_tx(c, t, expected_state=None, expected_version=None):
    """事务内保存（调用者已 BEGIN IMMEDIATE）。校验旧状态/终态/版本，写事件与 attempt。

    顶层 state 仍只允许旧五态（C3 兼容）；终态行只允许同态的非状态字段补齐，
    任何改 state 的写入（含迟到 done/failed）抛 StateConflictError。
    """
    tid = t["id"]
    row = c.execute("SELECT state, version, trace_id, attempts FROM tasks WHERE id=?",
                    (tid,)).fetchone()
    if not row:
        raise StateConflictError("任务不存在：%s" % tid)
    cur_state = row["state"]
    cur_version = int(row["version"] or 1) if "version" in row.keys() else 1
    trace = (row["trace_id"] if "trace_id" in row.keys() else "") or ""
    new_state = t.get("state") or cur_state
    if expected_state is not None and cur_state != expected_state:
        raise StateConflictError("状态已变化：期望 %s 实际 %s（%s）" % (expected_state, cur_state, tid))
    if expected_version is not None and cur_version != int(expected_version):
        raise StateConflictError("版本冲突：期望 v%s 实际 v%s（%s）" % (expected_version, cur_version, tid))
    if cur_state in TERMINAL and new_state != cur_state:
        raise StateConflictError("终态不可改写：%s -> %s（%s）" % (cur_state, new_state, tid))
    if new_state not in LEGAL_TRANSITIONS.get(cur_state, set()):
        raise StateConflictError("非法状态转换：%s -> %s（%s）" % (cur_state, new_state, tid))
    state_changed = new_state != cur_state
    new_version = cur_version + (1 if state_changed else 0)
    now = time.time()
    trace_new = t.get("trace_id") or trace
    c.execute("""UPDATE tasks SET
        state=?, phase=?, title=?, params=?, result=?, attempts=?, error=?,
        session_id=?, job_id=?, started=?, finished=?, timeline=?, source=?,
        created=?, version=?, updated_at=?, trace_id=?,
        recovery_state=COALESCE(?, recovery_state), recovery_detail=COALESCE(?, recovery_detail),
        worker_id=COALESCE(?, worker_id), lease_expires_at=COALESCE(?, lease_expires_at),
        heartbeat_at=COALESCE(?, heartbeat_at)
        WHERE id=? AND state=? AND version=?""",
              (new_state, t.get("phase") or "", t.get("title") or "",
               json.dumps(t.get("params") or {}, ensure_ascii=False),
               json.dumps(t.get("result") or {}, ensure_ascii=False),
               int(t.get("attempts") or 0), t.get("error") or "",
               t.get("session_id") or "", t.get("job_id") or "",
               t.get("started"), t.get("finished"),
               json.dumps(t.get("timeline") or [], ensure_ascii=False),
               t.get("source") or "queue",
               float(t.get("created") or now), new_version, now, trace_new,
               t.get("recovery_state"), t.get("recovery_detail"),
               t.get("worker_id"), t.get("lease_expires_at"), t.get("heartbeat_at"),
               tid, cur_state, cur_version))
    if c.execute("SELECT changes()").fetchone()[0] != 1:
        raise StateConflictError("状态写入 CAS 失败：%s %s(v%s)" % (tid, cur_state, cur_version))
    t["state"] = new_state
    t["version"] = new_version
    t["updated_at"] = now
    if trace_new:
        t["trace_id"] = trace_new
    if state_changed:
        tl = t.get("timeline") or []
        note = ""
        if tl and isinstance(tl[-1], dict):
            note = tl[-1].get("note") or ""
        _append_event(c, tid, EVENT_BY_STATE.get(new_state, "task.state_changed"),
                      {"from": cur_state, "to": new_state, "reason": note,
                       "phase": t.get("phase") or ""}, trace_new, now)
        if new_state == "running":
            _ensure_attempt(c, t, status="running")
        elif new_state in TERMINAL:
            _ensure_attempt(c, t, status=new_state,
                            error=t.get("error") or None, result=t.get("result"))
    return t


def save(t):
    """保存任务。兼容旧调用点，但不再允许无条件改 state（v2.0 Phase 1）。"""
    with _LOCK:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            _save_tx(c, t)
            c.commit()
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            raise
        finally:
            c.close()
    return t


def transition_task(task_id, expected_state, new_state, reason="", expected_version=None,
                    phase=None, error=None, trace_id=None):
    """单一状态转换入口：CAS（state+version）+ 同事务事件/attempt。

    expected_version=None 时仍按当前 state 做 CAS；传版本更严格（并发下只有一个成功）。
    仅允许 LEGAL_TRANSITIONS；终态不可离开。返回更新后的任务 dict；失败抛 StateConflictError。
    """
    with _LOCK:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                raise StateConflictError("任务不存在：%s" % task_id)
            t = _row(row)
            cur_state = t["state"]
            cur_ver = int(t.get("version") or 1)
            if cur_state != expected_state:
                raise StateConflictError("状态已变化：期望 %s 实际 %s（%s）" % (expected_state, cur_state, task_id))
            if cur_state in TERMINAL:
                raise StateConflictError("终态不可改写：%s -> %s（%s）" % (cur_state, new_state, task_id))
            if new_state not in LEGAL_TRANSITIONS.get(cur_state, set()) or new_state == cur_state:
                raise StateConflictError("非法状态转换：%s -> %s（%s）" % (cur_state, new_state, task_id))
            if expected_version is not None and cur_ver != int(expected_version):
                raise StateConflictError("版本冲突：期望 v%s 实际 v%s（%s）" % (expected_version, cur_ver, task_id))
            t["state"] = new_state
            if phase is not None:
                t["phase"] = phase
            if error is not None:
                t["error"] = error
            if trace_id:
                t["trace_id"] = trace_id
            tl = t.get("timeline") or []
            tl.append({"t": round(time.time(), 3), "state": new_state, "note": reason})
            t["timeline"] = tl
            if new_state == "running" and not t.get("started"):
                t["started"] = time.time()
            if new_state in TERMINAL:
                t["finished"] = time.time()
            _save_tx(c, t, expected_state=cur_state, expected_version=cur_ver)
            c.commit()
            return t
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            raise
        finally:
            c.close()


def set_recovery(task_id, recovery_state, detail="", trace_id=None):
    """更新追加的 recovery 对象（不改顶层 state，兼容旧客户端/C3）。"""
    with _LOCK, _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("UPDATE tasks SET recovery_state=?, recovery_detail=?, updated_at=? WHERE id=?",
                  (recovery_state or "", (detail or "")[:1000], time.time(), task_id))
        c.execute("SELECT changes()")
        _append_event(c, task_id, "task.recovery_changed",
                      {"recovery_state": recovery_state or "", "detail": (detail or "")[:500]},
                      trace_id or "")
        c.commit()
    t = get(task_id)
    return t


def touch_lease(task_id, worker_id, lease_sec=30.0, enforce_owner=True):
    """心跳续租；enforce_owner=True 时只续自己的租约。返回是否成功。"""
    now = time.time()
    with _LOCK, _conn() as c:
        c.execute("BEGIN IMMEDIATE")
        if enforce_owner:
            cur = c.execute("UPDATE tasks SET heartbeat_at=?, lease_expires_at=?, worker_id=? "
                            "WHERE id=? AND worker_id=? AND state='running'",
                            (now, now + float(lease_sec), worker_id, task_id, worker_id))
        else:
            cur = c.execute("UPDATE tasks SET heartbeat_at=?, lease_expires_at=?, worker_id=? "
                            "WHERE id=? AND state='running'",
                            (now, now + float(lease_sec), worker_id, task_id))
        ok = cur.rowcount == 1
        c.commit()
    return ok


def claim_next_waiting(worker_id, lease_sec=30.0):
    """原子领取下一条 waiting 任务（avoid 双 worker/重启重叠重复执行）。

    返回已置 running 的任务 dict（并写 attempt/event/租约）；没有则 None。
    """
    now = time.time()
    with _LOCK:
        c = _conn()
        try:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT * FROM tasks WHERE state='waiting' ORDER BY created ASC LIMIT 1").fetchone()
            if not row:
                c.rollback()
                return None
            t = _row(row)
            # 资源等待未到的任务不领（兼容旧 _run_one 的 hold，但不再依赖内存 hold）
            if t.get("next_retry_at") and float(t["next_retry_at"]) > now:
                c.rollback()
                return None
            t["state"] = "running"
            t["worker_id"] = worker_id
            t["lease_expires_at"] = now + float(lease_sec)
            t["heartbeat_at"] = now
            if not t.get("started"):
                t["started"] = now
            _save_tx(c, t, expected_state="waiting", expected_version=int(t.get("version") or 1))
            c.commit()
            return t
        except Exception:
            try:
                c.rollback()
            except Exception:
                pass
            raise
        finally:
            c.close()


def events_for_task(task_id, after_sequence=0, limit=500):
    """按 sequence 读任务事件（只增不改；供事件接口/重放/测试）。"""
    with _LOCK, _conn() as c:
        rows = c.execute("SELECT * FROM task_events WHERE task_id=? AND sequence>? "
                         "ORDER BY sequence ASC LIMIT ?", (task_id, int(after_sequence), int(limit))).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
        except Exception:
            d["payload"] = {}
        out.append(d)
    return out


def record_event(task_id, event_type, payload=None):
    """给已有任务追加一条非状态事件（如 context.build_failed），返回 sequence；失败不抛。"""
    if not task_id:
        return 0
    try:
        with _LOCK, _conn() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute("SELECT trace_id FROM tasks WHERE id=?", (task_id,)).fetchone()
            if not row:
                c.rollback()
                return 0
            seq = _append_event(c, task_id, event_type, payload or {}, row["trace_id"] or "")
            c.commit()
            return seq
    except Exception:
        return 0


def list_reviews(limit=200):
    """列出待人工审核的任务（recovery_state=WAITING_REVIEW / UNKNOWN）。"""
    try:
        with _LOCK, _conn() as c:
            rows = c.execute("SELECT * FROM tasks WHERE recovery_state IN ('WAITING_REVIEW','UNKNOWN') "
                             "ORDER BY updated_at DESC, created DESC LIMIT ?", (int(limit),)).fetchall()
        return [_row(r) for r in rows]
    except Exception:
        return []


def latest_event_id(task_id):
    """该任务最新一条持久事件的 sequence（供 SSE 帧附带 id 游标）；无则 0。"""
    try:
        with _LOCK, _conn() as c:
            r = c.execute("SELECT COALESCE(MAX(sequence),0) FROM task_events WHERE task_id=?",
                          (task_id,)).fetchone()
            return int(r[0] or 0) if r else 0
    except Exception:
        return 0


def sse_task_frame(task_event, seq=None):
    """把持久任务事件封装为 SSE 帧（带 id 游标，旧客户端忽略 id 行即可）。"""
    sid = seq if seq is not None else task_event.get("sequence")
    data = {"type": "task_event", "event": task_event}
    return (("id: %s\n" % sid) if sid else "") + "data: " + json.dumps(data, ensure_ascii=False) + "\n\n"


def recent_events(after_event_id=0, limit=500):
    """全局按 event_id 读事件（供 SSE Last-Event-ID / 事件表接口）。"""
    with _LOCK, _conn() as c:
        rows = c.execute("SELECT * FROM task_events WHERE event_id>? ORDER BY event_id ASC LIMIT ?",
                         (int(after_event_id), int(limit))).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["payload"] = json.loads(d.pop("payload_json") or "{}")
        except Exception:
            d["payload"] = {}
        out.append(d)
    return out


def get(tid):
    try:
        with _LOCK, _conn() as c:
            return _row(c.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
    except Exception:
        return None


def next_waiting():
    """FIFO：最早提交的等待任务。"""
    try:
        with _LOCK, _conn() as c:
            return _row(c.execute(
                "SELECT * FROM tasks WHERE state='waiting' ORDER BY created ASC LIMIT 1"
            ).fetchone())
    except Exception:
        return None


def listing(state=None, limit=80):
    q = "SELECT * FROM tasks"
    args = []
    if state and state != "all":
        if state == "active":
            q += " WHERE state IN ('waiting','running')"
        else:
            q += " WHERE state=?"
            args.append(state)
    q += " ORDER BY created DESC LIMIT ?"
    args.append(int(limit))
    try:
        with _LOCK, _conn() as c:
            return [_row(r) for r in c.execute(q, args).fetchall()]
    except Exception:
        return []


def waiting_order():
    """等待任务的 FIFO 顺序（id 列表），用来算「队列位次」。"""
    try:
        with _LOCK, _conn() as c:
            return [r[0] for r in c.execute(
                "SELECT id FROM tasks WHERE state='waiting' ORDER BY created ASC").fetchall()]
    except Exception:
        return []


def counts():
    out = {"all": 0, "waiting": 0, "running": 0, "done": 0, "failed": 0, "cancelled": 0}
    try:
        with _LOCK, _conn() as c:
            for st, n in c.execute("SELECT state, COUNT(*) FROM tasks GROUP BY state").fetchall():
                out["all"] += n
                if st in out:
                    out[st] = n
    except Exception:
        pass
    return out


def find_idem(key):
    if not key:
        return None
    try:
        with _LOCK, _conn() as c:
            r = c.execute(
                "SELECT * FROM tasks WHERE idem_key=? ORDER BY created DESC LIMIT 1",
                (key,)).fetchone()
            return _row(r)
    except Exception:
        return None


class IdemConflict(Exception):
    """同一个 client_msg_id 被不同请求内容/会话占用：拒绝静默复用旧 task。"""
    def __init__(self, key, rec=None):
        self.key = key
        self.rec = rec or {}
        super().__init__("幂等键冲突：%s" % key)


def idem_get(key, now=None):
    """取一个未过期的 client_msg_id 映射；过期就地删除并返回 None。

    以前只查 tasks.idem_key（按 key 取最新一行、无唯一约束、非原子、TTL 900s）。
    v2 的新契约用 idem_keys 表 + create_direct_task_once 的同事务建映射。
    """
    if not key:
        return None
    now = time.time() if now is None else float(now)
    try:
        with _LOCK, _conn() as c:
            r = c.execute("SELECT * FROM idem_keys WHERE key=?", (key,)).fetchone()
            if not r:
                return None
            if float(r["expires"] or 0) <= now:
                c.execute("DELETE FROM idem_keys WHERE key=?", (key,))
                c.commit()
                return None
            return dict(r)
    except Exception:
        return None


def create_direct_task(kind="text", engine="pi", params=None, session_id="",
                       title="", task_id=None, idem_key=""):
    """直连（不走 FIFO 队列）的 Pi 任务也写进同一本 tasks 账。

    与队列任务共用 tasks 表与 public 形状（GET /api/tasks 能看到、{id} 能查结果），
    source='direct' 标出来源 —— 队列 worker 不拥有它，reconcile_running 也不能
    把它当「没有执行者的 running」纠正掉（它的执行者是 wb_api 的 agent job）。
    需要幂等的调用必须用 create_direct_task_once（同事务建 idem_keys 映射）。
    """
    now = time.time()
    t = {
        "id": task_id or uuid.uuid4().hex[:12],
        "kind": kind, "engine": engine or "pi", "workspace": "text",
        "state": "running", "phase": "执行中", "title": title or "",
        "params": params or {}, "result": {}, "attempts": 1, "error": "",
        "session_id": session_id or "", "idem_key": idem_key or "", "job_id": "",
        "created": now, "started": now, "finished": None,
        "timeline": [{"t": round(now, 3), "state": "running",
                      "note": "直连提交（/api/agent/stream），已落入持久化任务账"}],
        "source": "direct",
    }
    insert(t)
    return t


def create_direct_task_once(kind="text", engine="pi", params=None, session_id="",
                            title="", task_id=None, idem_key="", idem_sha="",
                            idem_ttl=None):
    """带 client_msg_id 的直连任务：建任务与建幂等映射在同一 SQLite 事务。

    返回 (task_or_None, "created" | "hit")：
      · 无 idem_key → 正常创建，返回 (task, "created")；
      · 同 key + 同 request_sha 未过期 → 不新建，返回 (旧 task/可能 None, "hit")；
      · 同 key + 不同 request_sha → raise IdemConflict（调用者返回 409）。
    过期映射会被删除后再建新任务；新映射有效期 IDEM_KEY_TTL。
    """
    if not idem_key:
        return create_direct_task(kind=kind, engine=engine, params=params,
                                  session_id=session_id, title=title,
                                  task_id=task_id, idem_key=idem_key), "created"
    now = time.time()
    ttl = IDEM_KEY_TTL if idem_ttl is None else float(idem_ttl)
    t = {
        "id": task_id or uuid.uuid4().hex[:12],
        "kind": kind, "engine": engine or "pi", "workspace": "text",
        "state": "running", "phase": "执行中", "title": title or "",
        "params": params or {}, "result": {}, "attempts": 1, "error": "",
        "session_id": session_id or "", "idem_key": idem_key, "job_id": "",
        "created": now, "started": now, "finished": None,
        "timeline": [{"t": round(now, 3), "state": "running",
                      "note": "直连提交（client_msg_id 幂等），已落入持久化任务账"}],
        "source": "direct",
    }
    with _LOCK, _conn() as c:
        r = c.execute("SELECT * FROM idem_keys WHERE key=?", (idem_key,)).fetchone()
        if r and float(r["expires"] or 0) > now:
            if (r["request_sha"] or "") != (idem_sha or ""):
                raise IdemConflict(idem_key, dict(r))
            old = _row(c.execute("SELECT * FROM tasks WHERE id=?",
                                 (r["task_id"],)).fetchone())
            return old, "hit"
        if r:
            c.execute("DELETE FROM idem_keys WHERE key=?", (idem_key,))
        _insert_on(c, t)
        c.execute("INSERT INTO idem_keys(key,request_sha,task_id,session_id,created,expires) "
                  "VALUES(?,?,?,?,?,?)",
                  (idem_key, idem_sha or "", t["id"], t["session_id"], now, now + ttl))
        c.commit()
    return t, "created"


def latest_direct_task(session_id):
    """该会话最近的一条直连任务（/api/agent/job 无内存快照时的持久化回落）。"""
    if not session_id:
        return None
    try:
        with _LOCK, _conn() as c:
            r = c.execute(
                "SELECT * FROM tasks WHERE session_id=? AND source='direct' "
                "AND kind='text' ORDER BY created DESC LIMIT 1",
                (session_id,)).fetchone()
            return _row(r)
    except Exception:
        return None


def purge():
    """只删终态的老任务；等待/执行中的一条都不动。"""
    try:
        with _LOCK, _conn() as c:
            rows = c.execute(
                "SELECT id,state FROM tasks ORDER BY created DESC").fetchall()
            drop = [r[0] for r in rows[MAX_KEEP:]
                    if r[1] in TERMINAL]
            for tid in drop:
                c.execute("DELETE FROM tasks WHERE id=?", (tid,))
            c.commit()
    except Exception:
        pass


def recover_after_restart(log=None):
    """进程重启后：上次跑一半的任务不能假装还在跑。

    2026-12-08（I2）修正：原来一律标 failed，是「按记录改记录」，不看事实。
    可引擎子进程不一定随父进程退出 —— 它可能还活着，只是管道断了、永远交付不了。
    现在的做法是先查事实：
        · 引擎进程还活着  → 孤儿，明确写进中断原因（该杀的孤儿，不留悬念）
        · 引擎进程已退出  → 确实是中断
    两种都标 failed（因为结果已经收不回来了），但**原因不同**，能对得上账。
    """
    n = 0
    alive, dead = [], []
    try:
        import witness as _wt
        alive, dead = _wt.orphan_engines()
    except Exception:
        pass
    orphan_pids = {}
    for it in alive:
        orphan_pids[str(it.get("task_id"))] = it.get("pid")

    unknown = 0
    try:
        for t in listing("running", limit=200):
            pid = orphan_pids.get(str(t.get("id")))
            had_effect = task_has_effects(t["id"])
            t["state"] = "failed"
            t["phase"] = "中断"
            if had_effect:
                t["recovery_state"] = "UNKNOWN"
                t["recovery_detail"] = ("重启时发现任务已有非 READ 工具调用/副作用记录；"
                                        "不能确认外部结果，禁止自动重跑，需人工核验。")
                unknown += 1
            if pid:
                t["error"] = ("服务端重启；引擎进程 %s 仍在运行（已失去结果管道），"
                              "任务结果无法回收" % pid)
                note = "服务端重启，引擎进程 %s 成孤儿（未自动杀，见 witness）" % pid
            else:
                t["error"] = "服务端重启，任务被中断（未自动重跑）"
                note = "服务端重启，任务中断"
            if had_effect:
                note += "；检测到已调用副作用工具 → UNKNOWN，待人工核验"
            t["finished"] = time.time()
            t["timeline"].append({"t": time.time(), "state": "failed", "note": note})
            save(t)
            n += 1
    except Exception as e:
        if log:
            log("队列恢复异常：%r" % (e,))
    if n and log:
        log("队列恢复：%d 个上次未跑完的任务标记为中断（其中 %d 个引擎进程仍存活=孤儿，%d 个副作用待核验=UNKNOWN）"
            % (n, len(orphan_pids), unknown))
    return n


def reconcile_running(log=None):
    """存在性见证（I2）：声称 running 的任务，必须真有执行者，否则用事实纠正。

    单 worker 进程，判据是事实不是阈值：
        · 只有 self.current 那个任务，且它的 current_task 还没结束，才算真的在执行
        · 数据库里其余「running」全是假状态 —— 记录说在跑，但没有任何东西在跑它

    这一步不做任何时间判断，也不猜：worker 自己就是「谁在执行」的唯一权威。

    2026-12-14：source='direct' 的 Pi 任务也在这张表里，但执行者不是队列 worker
    （是 wb_api 的 agent job，内存 _AGENT_JOBS + 进程内 asyncio.Task）。它们**跳过**
    本核对；重启后的直连任务由 _jobs_load 按快照纠正，不能在这里被误杀。
    """
    fixed = []
    try:
        Q = _Q_REF[0]
        if Q is None or Q.worker is None or Q.worker.done():
            return fixed          # worker 没在跑，别乱判
        cur = Q.current
        cur_task = Q.current_task
        live_current = bool(cur) and cur_task is not None and not cur_task.done()
        for t in listing("running", limit=200):
            if (t.get("source") or "queue") == "direct":
                continue                    # 直连任务由 agent job 自己管（非队列 worker）
            tid = t.get("id")
            if tid == cur and live_current:
                continue                    # 真在执行，不动
            if Q.abort_id == tid:
                continue                    # 正在被停止，状态由 abort 路径收尾
            # 假的 running：没有执行者
            t["state"] = "failed"
            t["phase"] = "中断"
            t["error"] = ("存在性核对：记录显示执行中，但队列里没有任何执行者"
                          "（worker current=%s）" % (cur or "空"))
            t["finished"] = t.get("finished") or time.time()
            t["timeline"].append({"t": time.time(), "state": "failed",
                                  "note": "存在性核对发现无执行者，用事实纠正为失败"})
            save(t)
            fixed.append(tid)
            if log:
                log("存在性核对：任务 %s 无执行者，纠正为 failed" % tid)
    except Exception:
        pass
    return fixed


# ---------------------------------------------------------------- 对外形状

_DATA_URL = re.compile(r"^data:[^;]+;base64,", re.I)
_B64_BLOB = re.compile(r"^[A-Za-z0-9+/=]{80,}$")


def _sanitize(obj, depth=0):
    """参数快照里的大块 base64 不外发（手机本地有原件），换成占位。

    只认「data URL」或「整段都是 base64 字符」的东西；普通长文本（长答案、长提示词）
    必须原样保留 —— 早期版本用 `obj[:32].isalnum()` 判断，中文长答案会被误杀成占位。
    """
    if depth > 6:
        return "…"
    if isinstance(obj, str):
        if _DATA_URL.match(obj):
            return "[图片数据 %d 字节]" % len(obj)
        if len(obj) > 8000 and _B64_BLOB.match(obj[:80]):
            return "[图片数据 %d 字节]" % len(obj)
        return obj
    if isinstance(obj, list):
        return [_sanitize(x, depth + 1) for x in obj]
    if isinstance(obj, dict):
        return {k: _sanitize(v, depth + 1) for k, v in obj.items()}
    return obj


def _result_summary(t, brief=False):
    r = t.get("result") or {}
    out = {}
    if t["kind"] == "text":
        txt = r.get("text") or ""
        out["chars"] = len(txt)
        # 2026-12-14 深夜：brief=1 的列表不带 preview（143 条列表 115KB→ 大头是它）；
        # 详情 / API 兼容调用仍走完整 preview。
        if not brief:
            out["preview"] = txt.replace("\n", " ")[:160]
        # 2026-12-14：直连 Pi 任务也会把思考与工具数写进 result → 列表就能看出
        # 「跑到哪/产出了多少」，不用等详情（全部省略字段保持旧客户端兼容）。
        if r.get("thinking"):
            out["thinking_chars"] = len(r.get("thinking") or "")
        if r.get("tools"):
            out["tool_count"] = len(r.get("tools") or [])
        if r.get("interrupted"):
            out["interrupted"] = True
    else:
        jid = r.get("job_id") or t.get("job_id")
        if jid:
            out["job_id"] = jid
            # 只有真出图了才给地址（失败/取消的任务不能显示成有图）
            if t.get("state") == "done":
                out["image_url"] = "/api/job/%s/image" % jid
    if not brief:
        for k in ("seconds", "model", "rounds", "tokens"):
            if r.get(k) is not None:
                out[k] = r.get(k)
    return out


def public(t, detail=False, order=None, eta=None, brief=False):
    if not t:
        return None
    pos = 0
    if t["state"] == "waiting":
        order = order if order is not None else waiting_order()
        try:
            pos = order.index(t["id"]) + 1
        except ValueError:
            pos = 0
    o = {
        "id": t["id"],
        "kind": t["kind"],
        "engine": t.get("engine") or "",
        "workspace": t["workspace"],
        "state": t["state"],
        "phase": t.get("phase") or "",
        "title": t.get("title") or "",
        "attempts": int(t.get("attempts") or 0),
        # 2026-12-14：直连任务没有自动重试（重试是队列 worker 的能力）；别对它宣称「最多 2 次」。
        "retry_max": 0 if (t.get("source") or "queue") == "direct" else RETRY_MAX,
        "error": t.get("error") or "",
        "session_id": t.get("session_id") or "",
        "job_id": t.get("job_id") or "",
        # 2026-12-14：任务来源。queue=统一 FIFO 队列；direct=直连 /api/agent/stream 的
        # Pi 任务（与队列共用账本，但它不走队列 worker）。
        "source": t.get("source") or "queue",
        "created": t.get("created"),
        "started": t.get("started"),
        "finished": t.get("finished"),
        "position": pos,
        "result": _result_summary(t, brief=brief),
    }
    if brief:
        # 列表卡片不用的字段：要详情时再 GET /api/tasks/{id}
        for _k in ("engine", "workspace", "phase"):
            o.pop(_k, None)
    # v2.0 Phase 1：只追加字段（旧客户端忽略）。顶层 state 仍是旧五态。
    try:
        if t.get("version") is not None:
            o["version"] = int(t.get("version") or 1)
        if t.get("recovery_state"):
            o["recovery"] = {"state": t.get("recovery_state"),
                             "detail": t.get("recovery_detail") or ""}
        if t.get("updated_at"):
            o["updated_at"] = t.get("updated_at")
        if t.get("lease_expires_at") and t.get("state") == "running":
            o["lease_expires_at"] = t.get("lease_expires_at")
    except Exception:
        pass
    # 预计等待：只有「排队中」才有意义；字段是新增的，老客户端忽略即可
    # eta 传的是 {task_id: {eta_sec, eta_min, ahead}}，这里按本任务 id 取
    if t["state"] == "waiting" and eta:
        e = eta.get(t["id"]) if isinstance(eta, dict) else None
        if e:
            o["eta_sec"] = int(e.get("eta_sec") or 0)
            o["eta_min"] = float(e.get("eta_min") or 0)
            o["ahead"] = int(e.get("ahead") or 0)
    if detail:
        # 2026-12-08：详情页直接带上「它在等谁、对手方还活着吗」
        # —— 卡死判定查状态，不猜时间。只有详情才计算，列表页不带。
        try:
            import witness as _wt
            o["witness"] = _wt.check(t["id"], state=t.get("state"))
        except Exception:
            pass
        o["params"] = _sanitize(t.get("params") or {})
        o["result_full"] = _sanitize(t.get("result") or {})
        o["timeline"] = t.get("timeline") or []
    return o


# ---------------------------------------------------------------- 队列

class Queue:
    """单 worker、严格 FIFO。同一时刻只有一个任务在跑。"""

    def __init__(self, host):
        self.host = host
        self.wake = asyncio.Event()
        self.live = {}            # tid -> {"text": str, "subs": set(), "ended": bool}
        self.current = None       # 正在跑的任务 id
        self.current_task = None
        self.abort_id = None
        self.hold = {}            # tid -> 最早再试的时间戳（资源不足时排队等）
        self.hold_count = {}      # tid -> 已经因为资源不足等过几次
        self.worker = None
        self.stopped = True
        self.worker_id = "queue:%d:%s" % (os.getpid(), uuid.uuid4().hex[:6])

    # ---- 事件 / 订阅 ----
    def _live(self, tid):
        return self.live.setdefault(tid, {"text": "", "subs": set(), "ended": False})

    def emit(self, tid, ev):
        L = self.live.get(tid)
        if not L:
            return
        t = ev.get("type")
        if t == "delta":
            L["text"] += ev.get("text") or ""
        elif t == "replace":
            L["text"] = ev.get("text") or ""
        for q in list(L["subs"]):
            try:
                q.put_nowait(ev)
            except Exception:
                pass

    def _emitter(self, tid):
        def _emit(ev):
            self.emit(tid, ev)
        return _emit

    def snapshot(self, tid):
        t = get(tid)
        if not t:
            return None
        L = self._live(tid)
        return {"type": "snapshot", "task": public(t, detail=False),
                "text": L["text"], "ended": t["state"] in TERMINAL}

    def subscribe(self, tid):
        L = self._live(tid)
        q = asyncio.Queue(maxsize=8000)
        L["subs"].add(q)
        return self.snapshot(tid), q

    def unsubscribe(self, tid, q):
        L = self.live.get(tid)
        if L:
            L["subs"].discard(q)

    def _prune_live(self):
        """purge() 只删 DB 行；live 里的全文缓冲（每个累计 delta）也要一起回收。

        2026-12-16：原来 live 无界增长（每次 submit/snapshot/subscribe 都 setdefault），
        长期运行会一直占内存。
        """
        try:
            kept = {t["id"] for t in listing(limit=MAX_KEEP + 50)}
            for tid in list(self.live):
                if tid not in kept:
                    self.live.pop(tid, None)
        except Exception:
            pass

    def subscriber_count(self, tid):
        L = self.live.get(tid)
        return len(L["subs"]) if L else 0

    # ---- 状态变更 ----
    def _note(self, t, state, note):
        t["timeline"].append({"t": round(time.time(), 3), "state": state, "note": note})

    def _set(self, t, state, phase=None, note=None, error=None):
        # 审计 P1（终态不可回退）：一旦进入终态（尤其 cancelled），后续任何路径
        # 都不允许再改写这条记录 —— 重试/done/failed 不得把它复活或覆盖。
        if t.get("state") in TERMINAL:
            return
        t["state"] = state
        if phase is not None:
            t["phase"] = phase
        if error is not None:
            t["error"] = error
        if state == "running":
            if not t.get("started"):
                t["started"] = time.time()
            t["worker_id"] = self.worker_id
            t["lease_expires_at"] = time.time() + LEASE_SEC
            t["heartbeat_at"] = time.time()
        if state in TERMINAL:
            t["finished"] = time.time()
        if note:
            self._note(t, state, note)
        save(t)
        self.emit(t["id"], {"type": "task", "task": public(t, detail=False)})
        if state in TERMINAL:
            L = self._live(t["id"])
            L["ended"] = True
            self.emit(t["id"], {"type": "__end__", "state": state})
        self._notify(t)

    def _notify(self, t):
        """状态变化也推给「全局事件流」的订阅者（手机端一条长连接收所有变化）。"""
        try:
            fn = getattr(self.host, "on_task_change", None)
            if fn:
                fn(t)
        except Exception:
            pass

    def _phase(self, t, phase):
        if t.get("phase") == phase:
            return
        t["phase"] = phase
        save(t)
        self.emit(t["id"], {"type": "task", "task": public(t, detail=False)})

    # ---- 提交 / 删除 / 停止 ----
    def _new_waiting(self, kind, engine, params, session_id="", idem_key="", title="",
                     job_id="", task_id=None, now=None):
        now = time.time() if now is None else now
        return {
            "id": task_id or uuid.uuid4().hex[:12],
            "kind": kind,
            "engine": engine or ("image" if kind == "image" else "chat"),
            "workspace": "image" if kind == "image" else "text",
            "state": "waiting",
            "phase": "排队中",
            "title": title or "",
            "params": params or {},
            "result": {},
            "attempts": 0,
            "error": "",
            "session_id": session_id or "",
            "idem_key": idem_key or "",
            "job_id": job_id or "",
            "created": now,
            "started": None,
            "finished": None,
            "timeline": [{"t": round(now, 3), "state": "waiting", "note": "已提交，进入队列"}],
        }

    def _after_enqueue(self, t):
        self._live(t["id"])
        self.wake.set()
        self._notify(t)

    def submit(self, kind, engine, params, session_id="", idem_key="", title="",
               job_id="", task_id=None):
        t = self._new_waiting(kind, engine, params, session_id, idem_key, title,
                              job_id, task_id)
        insert(t)
        self._after_enqueue(t)
        return t

    def submit_once(self, kind, engine, params, session_id="", idem_key="",
                    idem_sha="", title="", job_id="", task_id=None, idem_ttl=None):
        """S1-0：/api/tasks 的持久幂等提交（与 create_direct_task_once 共用 idem_keys）。

        无 idem_key → 旧行为；同 key 同 sha → 回旧 task（failed/cancelled 也不重建）；
        同 key 不同 sha → IdemConflict；过期才可重建。建 task 与建映射同一事务。
        """
        if not idem_key:
            return self.submit(kind, engine, params, session_id=session_id,
                               idem_key="", title=title, job_id=job_id,
                               task_id=task_id), "created"
        now = time.time()
        ttl = IDEM_KEY_TTL if idem_ttl is None else float(idem_ttl)
        t = self._new_waiting(kind, engine, params, session_id, idem_key, title,
                              job_id, task_id, now=now)
        with _LOCK, _conn() as c:
            r = c.execute("SELECT * FROM idem_keys WHERE key=?", (idem_key,)).fetchone()
            if r and float(r["expires"] or 0) > now:
                if (r["request_sha"] or "") != (idem_sha or ""):
                    raise IdemConflict(idem_key, dict(r))
                old = _row(c.execute("SELECT * FROM tasks WHERE id=?",
                                     (r["task_id"],)).fetchone())
                return old, "hit"
            if r:
                c.execute("DELETE FROM idem_keys WHERE key=?", (idem_key,))
            _insert_on(c, t)
            c.execute("INSERT INTO idem_keys(key,request_sha,task_id,session_id,created,expires) "
                      "VALUES(?,?,?,?,?,?)",
                      (idem_key, idem_sha or "", t["id"], t["session_id"], now, now + ttl))
            c.commit()
        self._after_enqueue(t)
        return t, "created"

    def submit_batch_once(self, kind, engine, params_list, session_id="", idem_base="",
                          idem_sha="", title="", idem_ttl=None):
        """批量 image 的同批幂等：base key + base#1.. 全部在**同一事务**建 task/mapping。

        返回 (tasks, "created"|"hit"|"gone")。命中时按原映射返回整批（即使部分已终态）；
        base 与任一子键 sha 不一致/残留不完整 → IdemConflict。无 idem_base 仍按旧循环。
        """
        params_list = list(params_list or [])
        if not params_list:
            return [], "created"
        if not idem_base:
            return [self.submit(kind, engine, p, session_id=session_id, title=title)
                    for p in params_list], "created"
        keys = [idem_base] + ["%s#%d" % (idem_base, i) for i in range(1, len(params_list))]
        now = time.time()
        ttl = IDEM_KEY_TTL if idem_ttl is None else float(idem_ttl)
        with _LOCK, _conn() as c:
            r0 = c.execute("SELECT * FROM idem_keys WHERE key=?", (idem_base,)).fetchone()
            if r0 and float(r0["expires"] or 0) > now:
                if (r0["request_sha"] or "") != (idem_sha or ""):
                    raise IdemConflict(idem_base, dict(r0))
                out = []
                for k in keys:
                    rr = c.execute("SELECT * FROM idem_keys WHERE key=?", (k,)).fetchone()
                    if not rr or float(rr["expires"] or 0) <= now:
                        return None, "gone"
                    if (rr["request_sha"] or "") != (idem_sha or ""):
                        raise IdemConflict(idem_base, dict(rr))
                    tt = _row(c.execute("SELECT * FROM tasks WHERE id=?",
                                        (rr["task_id"],)).fetchone())
                    if tt is None:
                        return None, "gone"
                    out.append(tt)
                return out, "hit"
            # 无有效 base：只把该批已过期/留下无效的旧子键清掉；仍有有效子键=映射不一致。
            for k in keys:
                rr = c.execute("SELECT * FROM idem_keys WHERE key=?", (k,)).fetchone()
                if rr and float(rr["expires"] or 0) > now:
                    raise IdemConflict(idem_base, dict(rr))
                if rr:
                    c.execute("DELETE FROM idem_keys WHERE key=?", (k,))
            new = [self._new_waiting(kind, engine, p, session_id, k, title,
                                     task_id=None, now=now)
                   for p, k in zip(params_list, keys)]
            for t in new:
                _insert_on(c, t)
            for t, k in zip(new, keys):
                c.execute("INSERT INTO idem_keys(key,request_sha,task_id,session_id,created,expires) "
                          "VALUES(?,?,?,?,?,?)",
                          (k, idem_sha or "", t["id"], t["session_id"], now, now + ttl))
            c.commit()
        for t in new:
            self._after_enqueue(t)
        return new, "created"

    def remove(self, tid):
        """删除：等待中的任务可以直接删（设计允许）；执行中的不行。"""
        t = get(tid)
        if not t:
            return None, ("E_NOTFOUND", "任务不存在")
        if t["state"] == "running":
            return t, ("E_RUNNING", "执行中的任务不能删除（也不能中断/抢占）")
        if t["state"] == "waiting":
            self._set(t, "cancelled", phase="已删除", note="等待中被删除")
            return t, None
        # 终态：只删记录，不动队列
        try:
            with _LOCK, _conn() as c:
                c.execute("DELETE FROM tasks WHERE id=?", (tid,))
                c.commit()
        except Exception as e:
            return t, ("E_DB", "删除失败：%r" % e)
        self.live.pop(tid, None)
        return t, None

    def abort(self, tid):
        """停止正在跑的任务 —— 设计文档说执行中不可中断；这个入口只给
        「卡死自救」用（文本工作区输入区的停止按钮），任务中心不暴露。"""
        t = get(tid)
        if not t:
            return None, ("E_NOTFOUND", "任务不存在")
        if t["state"] == "waiting":
            self._set(t, "cancelled", phase="已停止", note="等待中被停止")
            return t, None
        if t["state"] != "running":
            return t, ("E_NOTRUNNING", "任务不在执行中（当前 %s）" % t["state"])
        if self.current != tid or self.current_task is None or self.current_task.done():
            return t, ("E_NOTCURRENT", "任务已不在执行")
        self.abort_id = tid
        try:
            self.current_task.cancel()
        except Exception:
            pass
        return t, None

    # ---- worker ----
    def start(self):
        if self.worker is None or self.worker.done():
            self.stopped = False
            self.worker = asyncio.ensure_future(self._loop())

    async def stop(self):
        self.stopped = True
        self.wake.set()
        if self.worker and not self.worker.done():
            self.worker.cancel()
            try:
                await self.worker
            except Exception:
                pass

    async def _heartbeat(self, tid):
        """执行期间续租（5s 一次；只续自己的租约）。失败只记日志不打断任务。"""
        while True:
            try:
                await asyncio.sleep(HEARTBEAT_SEC)
                touch_lease(tid, self.worker_id, LEASE_SEC, enforce_owner=True)
            except asyncio.CancelledError:
                return
            except Exception:
                await asyncio.sleep(1.0)

    async def _loop(self):
        while not self.stopped:
            t0 = next_waiting()
            if not t0:
                self.wake.clear()
                try:
                    await asyncio.wait_for(self.wake.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    pass
                continue
            # 资源不足被「按住」的任务：原地等，不让后面的插队（严格 FIFO）
            if self.hold.get(t0["id"], 0) > time.time():
                await asyncio.sleep(2.0)
                continue
            # v2.0 Phase 1：不再"先 SELECT 再直接跑"——用原子 claim（waiting→running CAS）
            # 防止取消/删除后的 stale dict 被写回 running，也防止两个 worker 重复执行同一任务。
            try:
                t = claim_next_waiting(self.worker_id, LEASE_SEC)
            except StateConflictError as e:
                self.host.log("队列 claim 状态冲突，跳过本轮：%s" % e)
                await asyncio.sleep(0.2)
                continue
            except Exception as e:
                self.host.log("队列 claim 失败：%r" % e)
                await asyncio.sleep(1.0)
                continue
            if not t:
                continue
            self.current = t["id"]
            self.current_task = asyncio.ensure_future(self._guard_run_one(t))
            hb = asyncio.ensure_future(self._heartbeat(t["id"]))
            try:
                await self.current_task
            except asyncio.CancelledError:
                if not self.stopped:
                    self.host.log("队列 worker 被取消（任务 %s）" % t["id"])
            except Exception as e:
                self.host.log("队列 worker 异常：%r" % e)
            finally:
                try:
                    hb.cancel()
                except Exception:
                    pass
                # 2026-12-08：任务结束就把「等待登记」摘掉，否则下次查询会拿到过期快照
                try:
                    import witness as _wt
                    _wt.clear(t["id"])
                except Exception:
                    pass
                self.current = None
                self.current_task = None
                self.abort_id = None
                purge()
                self._prune_live()

    async def _guard_run_one(self, t):
        """审计 P1（停止竞态）最外层兜底：无论 CancelledError 从 _run_one 的哪个
        await 窗口冒出来（包括将来新增的窗口），只要是用户停止，就在这里收敛成
        cancelled 终态并正常返回，绝不让它漏进 worker 循环把 worker 打死。"""
        tid = t["id"]
        try:
            return await self._run_one(t)
        except asyncio.CancelledError:
            if self.abort_id == tid:
                self._set(t, "cancelled", phase="已停止",
                          note="用户停止本任务", error="用户停止本任务")
                self.abort_id = None   # 清掉，避免污染下一个任务
                return None
            raise

    async def _run_one(self, t):
        emit = self._emitter(t["id"])
        tid = t["id"]
        while True:
            attempt = int(t.get("attempts") or 0) + 1
            t["attempts"] = attempt
            self._set(t, "running", phase="等待资源",
                      note=("第 %d 次执行（自动重试）" % attempt) if attempt > 1 else "开始执行")
            try:
                ensure_attempt(t)
            except Exception:
                pass
            try:
                ok, err = await self.host.ensure_workspace(t["workspace"], t)
                if not ok:
                    raise RuntimeError(err or "引擎切换失败")
                self._phase(t, "执行中")
                result = await self.host.execute(t, emit)
            except asyncio.CancelledError:
                if self.abort_id == tid:
                    self._set(t, "cancelled", phase="已停止", note="用户停止本任务",
                              error="用户停止本任务")
                    self.abort_id = None   # 审计 P1：停止处理完立即清掉，别污染下一个任务
                    return
                raise
            except Exception as e:
                msg = str(e) or repr(e)
                t["error"] = msg
                # v2.0 WP-08：上下文轮换需人工审核 → 不做自动重试，保留 WAITING_REVIEW 子状态。
                if t.get("recovery_state") == "WAITING_REVIEW":
                    self._set(t, "failed", phase="待人工审核",
                              note="上下文轮换后需人工审核（WAITING_REVIEW），不自动重试：%s" % msg[:140])
                    self._record_usage(t, t.get("result"), "failed", msg[:200])
                    return
                # v2.0 Phase 1：副作用门。只要本任务已有一条非 READ 工具执行/意图
                # （tool_executions），任何异常都不得自动重试整任务——结果未知转人工核验。
                _fx = task_has_effects(tid)
                if _fx:
                    t["recovery_state"] = "UNKNOWN"
                    t["recovery_detail"] = ("检测到已调用有副作用的工具，任务异常后禁止自动重试；"
                                            "请人工核验后再决定重试/补偿。")
                    self._set(t, "failed", phase="结果待核验",
                              note="检测到已产生副作用的工具调用 → 禁止自动重试，转 UNKNOWN 人工核验：%s"
                                   % msg[:140])
                    self._record_usage(t, t.get("result"), "failed", msg[:200])
                    return
                # 资源不够（内存/显存/引擎没起来）不是「任务失败」：回到等待，过一会儿再试，
                # 不消耗那一次自动重试。最多等 RESOURCE_WAIT_MAX 次，再多就当真失败。
                if is_resource_error(msg) and self.hold_count.get(tid, 0) < RESOURCE_WAIT_MAX:
                    n = self.hold_count.get(tid, 0) + 1
                    self.hold_count[tid] = n
                    self.hold[tid] = time.time() + RESOURCE_WAIT_SEC
                    t["attempts"] = attempt - 1          # 这次不算执行
                    self._set(t, "waiting", phase="等待资源",
                              note="资源不足，%d 秒后再试（第 %d/%d 次）：%s"
                                   % (RESOURCE_WAIT_SEC, n, RESOURCE_WAIT_MAX, msg[:140]))
                    return
                if attempt <= RETRY_MAX:
                    self._set(t, "running", phase="重试中",
                              note="第 %d 次失败：%s → 自动重试一次" % (attempt, msg[:140]))
                    # 审计 P1（停止竞态）：取消可能正好落在这个「重试中」sleep 窗口里。
                    # 原代码这里没有任何捕获：CancelledError 会一路冒到 worker 循环，
                    # 记录永远停在 running/重试中，worker 还可能被一起打掉。
                    # 在这里统一收敛：用户停止 → cancelled 终态、正常返回，不打死 worker。
                    try:
                        await asyncio.sleep(2.0)
                    except asyncio.CancelledError:
                        if self.abort_id == tid:
                            self._set(t, "cancelled", phase="已停止",
                                      note="用户停止本任务", error="用户停止本任务")
                            self.abort_id = None   # 清掉，避免污染下一个任务
                            return
                        raise
                    continue
                self._set(t, "failed", phase="失败",
                          note="重试后仍失败，跳过并继续后续任务：%s" % msg[:180])
                self._record_usage(t, t.get("result"), "failed", msg[:200])
                return
            else:
                t["result"] = result or {}
                self.hold.pop(tid, None)
                self.hold_count.pop(tid, None)
                # 2026-12-08（I6）：任务结束时把指标写到 task_id 上。
                # 用我们自己发请求时已经拿到的 usage，不从 llama 日志反推槽位。
                self._record_usage(t, result, "done", "")
                self._set(t, "done", phase="完成", note="完成并已保存结果", error="")
                return

    @staticmethod
    def _record_usage(t, result=None, state=None, error=""):
        """写任务级指标；任何失败都只记日志，绝不影响任务结果。"""
        try:
            import resmon
            resmon.record_task(t, result, state=state or t.get("state"), error=error)
        except Exception:
            pass


# ---------------------------------------------------------------- HTTP

Q = None          # 全局队列（wb_api 启动时创建）
_Q_REF = [None]   # 同上，给模块内函数读（早于 bind 定义处的代码用它）


def bind(queue):
    global Q
    Q = queue
    _Q_REF[0] = queue


def _json(o, status=200):
    return web.json_response(o, status=status)


def _tasks_req_sha(body):
    """S1-0：/api/tasks 的请求指纹（不含幂等键本身；参数/会话/引擎任一变更都不复用）。"""
    try:
        obj = {k: v for k, v in (body or {}).items() if k != "idem_key"}
        raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode("utf-8", "ignore")).hexdigest()
    except Exception:
        return ""


async def h_submit(request):
    try:
        body = await request.json()
    except Exception:
        return _json({"ok": False, "error": "E_JSON", "message": "请求体不是 JSON"}, 400)
    kind = (body.get("kind") or "").strip()
    idem = (body.get("idem_key") or request.headers.get("Idempotency-Key") or "").strip()
    if kind == "image":
        raw = body.get("params") or {}
        if not isinstance(raw, dict):
            return _json({"ok": False, "error": "E_INPUT", "message": "params 必须是对象"}, 400)
        # 唯一校验入口（与 /api/image 同源）：engine / 数值包络 / LoRA 白名单 / 参照图。
        # 旧实现只查 prompt 非空、params 原样入队 → 任意 lora_name / resolution=16384 /
        # ref_paths 指向任意本机文件（media-audit MA-01）。这里必须先归一，非法即 4xx。
        _norm = getattr(Q.host, "normalize_image", None)
        if _norm is None:
            return _json({"ok": False, "error": "E_INTERNAL",
                          "message": "队列宿主缺少 normalize_image，拒绝未校验的影像任务"}, 500)
        try:
            # 参照图解码/缩放可能耗时（MA-12）：不要阻塞事件循环
            p = await asyncio.to_thread(_norm, raw)
        except Exception as e:
            _code = getattr(e, "code", None)
            if _code:
                return _json({"ok": False, "error": _code,
                              "message": getattr(e, "message", str(e))},
                             getattr(e, "status", 400) or 400)
            raise
        prompt = (p.get("prompt") or "").strip()
        if not prompt:
            return _json({"ok": False, "error": "E_INPUT", "message": "prompt 不能为空"}, 400)
        try:
            n = int(p.get("n") or raw.get("n") or 1)
        except Exception:
            return _json({"ok": False, "error": "E_INPUT", "message": "n 必须是整数"}, 400)
        n = max(1, min(4, n))
        if p.get("kind") == "video":
            n = 1
        params_list = []
        for i in range(n):
            params = dict(p)
            params["n"] = 1
            params["index"] = i
            params["batch_n"] = n
            params["normalized"] = True
            params_list.append(params)
        try:
            made, how = Q.submit_batch_once("image", "image", params_list,
                                              idem_base=idem, idem_sha=_tasks_req_sha(body),
                                              title=prompt[:60])
        except IdemConflict:
            return _json({"ok": False, "error": "E_IDEM_CONFLICT", "idempotent": False,
                          "message": "同一 Idempotency-Key 的请求内容不同，拒绝复用旧任务"}, 409)
        if how == "gone":
            return _json({"ok": False, "error": "E_IDEM_GONE", "idempotent": False,
                          "message": "该 Idempotency-Key 对应的旧任务记录已不存在；不会重新执行"}, 410)
        order = waiting_order()
        if how == "hit":
            return _json({"ok": True, "dedup": True, "idempotent": True, "reused": True,
                          "n": len(made),
                          "task": public(made[0], detail=False, order=order),
                          "tasks": [public(x, detail=False, order=order) for x in made],
                          "position": public(made[0], order=order).get("position")}, 200)
        for t in made:
            job = Q.host.make_image_job(t)
            t["job_id"] = job["id"]
            save(t)
        return _json({"ok": True, "n": len(made),
                      "task": public(made[0], detail=False, order=order),
                      "tasks": [public(x, detail=False, order=order) for x in made]}, 202)
    if kind == "text":
        p = body.get("params") or {}
        # 2026-12-08：公网来源标记（本机 wb_pubproxy.py 加的）→ agent 只用只读工具集
        if (request.headers.get("X-WB-Origin") or "").strip().lower() == "public":
            p["_public"] = True
        msgs = p.get("messages") or []
        if not msgs:
            return _json({"ok": False, "error": "E_INPUT", "message": "messages 不能为空"}, 400)
        engine = (body.get("engine") or p.get("engine") or "agent").strip()
        if engine not in ("chat", "agent"):
            engine = "chat"
        title = ""
        for m in reversed(msgs):
            if isinstance(m, dict) and m.get("role") == "user":
                c = m.get("content")
                if isinstance(c, list):
                    c = " ".join(x.get("text") or "" for x in c if isinstance(x, dict))
                title = str(c or "").strip().replace("\n", " ")[:60]
                break
        try:
            t, how = Q.submit_once("text", engine, p,
                                    session_id=(body.get("session_id") or "").strip(),
                                    idem_key=idem, idem_sha=_tasks_req_sha(body),
                                    title=title or "文本任务")
        except IdemConflict:
            return _json({"ok": False, "error": "E_IDEM_CONFLICT", "idempotent": False,
                          "message": "同一 Idempotency-Key 的请求内容不同，拒绝复用旧任务"}, 409)
        order = waiting_order()
        if how == "hit" and t is None:
            return _json({"ok": False, "error": "E_IDEM_GONE", "idempotent": False,
                          "message": "该 Idempotency-Key 对应的旧任务记录已不存在；不会重新执行"}, 410)
        if how == "hit":
            return _json({"ok": True, "dedup": True, "idempotent": True, "reused": True,
                          "task": public(t, detail=False, order=order),
                          "position": public(t, order=order).get("position")}, 200)
        return _json({"ok": True, "task": public(t, detail=False, order=order),
                      "position": public(t, order=order).get("position")}, 202)
    return _json({"ok": False, "error": "E_KIND", "message": "kind 只能是 text 或 image"}, 400)


async def h_list(request):
    state = (request.query.get("state") or "all").strip()
    try:
        limit = int(request.query.get("limit", "60"))
    except Exception:
        limit = 60
    limit = max(1, min(200, limit))
    brief = str(request.query.get("brief") or "").lower() in ("1", "true", "yes")
    items = listing(state, limit)
    order = waiting_order()
    try:
        import eta as _eta
        eta_map, eta_sum = _eta.for_queue()
    except Exception:
        eta_map, eta_sum = {}, {}
    extra = []
    try:
        extra = Q.host.direct_tasks() or []
    except Exception:
        extra = []
    body = {
        "ok": True,
        "counts": counts(),
        "items": [public(t, detail=False, order=order, eta=eta_map, brief=brief)
                  for t in items] + extra,
        "queue_eta": eta_sum,
        "policy": {
            "order": "FIFO（按提交顺序）",
            "reorder": False,
            "waiting_delete": True,
            "waiting_edit": False,
            "running_interrupt": False,
            "retry": "失败自动重试 %d 次" % RETRY_MAX,
        },
    }
    # 2026-12-18：内容版本 ver。手机带着缓存里的 ver 来轮询（每 3s），没变 → 只回 ~90 字节
    # notModified 而不是 24.8KB 全表；任务在跑/列表变化时 ver 自然变，手机再拿全量。
    # ★ 审查修正（20:40）：eta_sec / queue_eta 是按 now 算的每秒衰减量（有 running 任务时每次请求都变），
    #   实测会让 ver 每轮都变 → 缓存整段失效。手机任务页根本不读 eta（grep 确认），所以 ver 只对
    #   「稳定内容」算：counts / policy / items（剔除 eta_sec）；queue_eta 不进 ver。
    try:
        _stable = {
            "counts": body["counts"],
            "policy": body["policy"],
            # eta_min 也是每秒/每 6 秒随 elapsed 变的派生字段（2026-12-20 审计），
            # 只剔 eta_sec 时 running+waiting 场景 ver 仍每几秒变一次，notModified 失效。
            "items": [{k: v for k, v in it.items()
                       if k not in ("eta_sec", "eta_min")} for it in body["items"]],
        }
        _ver = hashlib.sha1(json.dumps(_stable, sort_keys=True, ensure_ascii=False,
                                       default=str).encode("utf-8")).hexdigest()[:16]
    except Exception:
        _ver = ""
    if _ver and (request.query.get("ver") or "") == _ver:
        return _json({"ok": True, "notModified": True, "ver": _ver, "counts": body["counts"]})
    if _ver:
        body["ver"] = _ver
    return _json(body)


async def h_detail(request):
    t = get(request.match_info.get("tid"))
    if not t:
        return _json({"ok": False, "error": "E_NOTFOUND", "message": "任务不存在"}, 404)
    try:
        import eta as _eta
        _e = {t["id"]: _eta.for_one(t["id"])} if t["state"] == "waiting" else {}
    except Exception:
        _e = {}
    return _json({"ok": True, "task": public(t, detail=True, eta=_e)})


async def h_delete(request):
    t, err = Q.remove(request.match_info.get("tid"))
    if err:
        code, msg = err
        return _json({"ok": False, "error": code, "message": msg,
                      "task": public(t, detail=False) if t else None},
                     404 if code == "E_NOTFOUND" else 409)
    return _json({"ok": True, "task": public(t, detail=False)})


async def h_abort(request):
    t, err = Q.abort(request.match_info.get("tid"))
    if err:
        code, msg = err
        return _json({"ok": False, "error": code, "message": msg}, 404 if code == "E_NOTFOUND" else 409)
    return _json({"ok": True, "task": public(t, detail=False)})


async def h_stream(request):
    """任务事件流（SSE）。断线重连先给 snapshot（当前全文 + 状态），再给增量。"""
    tid = request.match_info.get("tid")
    t = get(tid)
    if not t:
        return _json({"ok": False, "error": "E_NOTFOUND", "message": "任务不存在"}, 404)
    hdrs = {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
    }
    try:
        hdrs.update(Q.host.cors_headers())
    except Exception:
        pass
    resp = web.StreamResponse(headers=hdrs)
    await resp.prepare(request)

    async def _w(ev):
        await resp.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8"))

    # v2.0 WP-07 最小闭环：带 Last-Event-ID / after_sequence 重连时，先从 task_events
    # 账本补发遗漏的持久状态事件（带 id: 游标），再给当前 snapshot + live。
    # 没有游标的旧客户端行为不变（不补发，只 snapshot，和旧版一致）。
    try:
        _cur_raw = (request.headers.get("Last-Event-ID") or request.query.get("after_sequence") or "").strip()
        if _cur_raw:
            try:
                _after = int(_cur_raw)
            except Exception:
                with _LOCK, _conn() as _c:
                    _r = _c.execute("SELECT sequence FROM task_events WHERE event_uid=? AND task_id=?",
                                    (_cur_raw, tid)).fetchone()
                    _after = int(_r[0]) if _r else 0
            _missed = events_for_task(tid, after_sequence=_after, limit=500)
            for _e in _missed:
                await resp.write(sse_task_frame(_e).encode("utf-8"))
    except Exception:
        pass

    snap, q = Q.subscribe(tid)
    try:
        await _w(snap)
        if snap.get("ended"):
            await _w({"type": "__end__", "state": snap["task"]["state"]})
            await resp.write_eof()
            return resp
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=5.0)
            except asyncio.TimeoutError:
                cur = get(tid)
                if cur and cur["state"] in TERMINAL:
                    await _w({"type": "__end__", "state": cur["state"]})
                    break
                await _w({"type": "ping", "t": int(time.time())})
                continue
            await _w(ev)
            if ev.get("type") == "__end__":
                break
        await resp.write_eof()
    except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
            asyncio.CancelledError):
        pass
    except Exception as e:
        try:
            Q.host.log("任务流写回失败：%r" % e)
        except Exception:
            pass
    finally:
        Q.unsubscribe(tid, q)
    return resp


async def h_task_events(request):
    """v2.0 Phase 1 追加接口：按 sequence 读取任务事件账本（只增不改）。

    GET /api/tasks/{tid}/events?after_sequence=0&limit=200
    也接受 Last-Event-ID 头（数字序列或 event_uid；event_uid 时从对应 seq 之后开始）。
    """
    tid = (request.match_info.get("tid") or "").strip()
    if not get(tid):
        return _json({"ok": False, "error": "E_NOTFOUND", "message": "任务不存在"}, 404)
    after = 0
    raw = (request.headers.get("Last-Event-ID") or request.query.get("after_sequence") or "0").strip()
    try:
        after = int(raw)
    except Exception:
        # event_uid 游标：查对应 sequence
        try:
            with _LOCK, _conn() as c:
                r = c.execute("SELECT sequence FROM task_events WHERE event_uid=? AND task_id=?",
                              (raw, tid)).fetchone()
                after = int(r[0]) if r else 0
        except Exception:
            after = 0
    try:
        limit = max(1, min(1000, int(request.query.get("limit") or 200)))
    except Exception:
        limit = 200
    evs = events_for_task(tid, after_sequence=after, limit=limit)
    return _json({"ok": True, "task_id": tid, "after_sequence": after, "events": evs,
                  "last_sequence": evs[-1]["sequence"] if evs else after})


def register(app):
    app.router.add_post("/api/tasks", h_submit)
    app.router.add_get("/api/tasks", h_list)
    app.router.add_get("/api/tasks/{tid}", h_detail)
    app.router.add_delete("/api/tasks/{tid}", h_delete)
    app.router.add_post("/api/tasks/{tid}/abort", h_abort)
    app.router.add_get("/api/tasks/{tid}/stream", h_stream)
    app.router.add_get("/api/tasks/{tid}/events", h_task_events)
