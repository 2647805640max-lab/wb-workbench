# -*- coding: utf-8 -*-
"""tool_executions 工具副作用账本（v2.0 Phase 1）。

为什么需要它
------------
任务提交层的 idem_keys 只防「重复提交任务」，不防「任务内部工具被重跑」。
本模块给每次工具调用登记 intent（STARTED）与结果（SUCCEEDED/FAILED），
提供：
  · 每个工具调用的 effect_class（READ/WRITE/EXECUTE/EXTERNAL/DESTRUCTIVE）；
  · 幂等键 ``task_id:tool_name:operation_index``（无 task_id 时用 run_id 作用域）；
  · 同一幂等键重复调用：已完成返回缓存结果；未完成/未知则拒绝再次执行（E_EFFECT_UNKNOWN）；
  · task_has_effects()/run_has_effects() 给任务重试与 Pi 秒崩重试做「副作用门」。

设计约束（v2.0 方案）：
  · 账本与任务库同一个 SQLite（WB_TASKS_DB / state/tasks.db），WAL + busy_timeout；
  · 工具在独立常驻 MCP 进程里执行，所以本模块不 import wb_api/tasks 的重依赖；
  · begin 失败时，非 READ 工具必须 fail-closed（不执行），READ 工具仍可放行；
  · 只做「防重复 + 留证据」，不假装能回滚外部系统；无法核验的留给人工（UNKNOWN）。
"""
import hashlib
import json
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

_HERE = Path(__file__).resolve().parent
DB_PATH = None  # 可被测试 monkeypatch；None 时按 WB_TASKS_DB / state/tasks.db
RUNS_DIR = None  # 测试可指向临时 run 账本目录；None 时用 state/context/runs

# 28 个现有工具的副作用分类。分类偏保守：任何不确定的都算非 READ。
EFFECT_BY_TOOL = {
    # 只读
    "search_notes": "READ", "web_search": "READ", "fetch_url": "READ",
    "read_file": "READ", "list_dir": "READ", "search_prompts": "READ",
    "read_holdings": "READ", "fetch_news": "READ", "search_timeline": "READ",
    "read_rules": "READ", "truth_check": "READ", "picture_check": "READ",
    "search_memory": "READ", "get_runtime_info": "READ", "sandbox_status": "READ",
    "read_output": "READ", "search_files": "READ", "list_pending": "READ",
    "show_patch": "READ",
    # 写 / 外部 / 执行
    "write_holdings": "WRITE", "edit_file": "WRITE", "apply_patch": "WRITE",
    "commit_patch": "WRITE", "discard_patch": "WRITE", "brief_refresh": "EXTERNAL",
    "send_to_phone": "EXTERNAL", "github_pull": "EXTERNAL",
    "run_sandboxed": "EXECUTE",
}
NONREAD = ("WRITE", "EXECUTE", "EXTERNAL", "DESTRUCTIVE", "UNKNOWN")

_SCHEMA = """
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


def db_path():
    if DB_PATH is not None:
        return Path(DB_PATH)
    env = os.environ.get("WB_TASKS_DB")
    if env:
        return Path(env)
    return _HERE / "state" / "tasks.db"


def classify(tool_name):
    return EFFECT_BY_TOOL.get(str(tool_name or ""), "UNKNOWN")


def _connect():
    p = db_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(p), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=10000")
    try:
        c.execute("PRAGMA synchronous=FULL")
    except Exception:
        pass
    c.executescript(_SCHEMA)
    return c


def _canonical_hash(obj):
    try:
        raw = json.dumps(obj if obj is not None else {}, sort_keys=True, ensure_ascii=False,
                         separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode("utf-8", "ignore")).hexdigest()
    except Exception:
        return ""


def _run_meta(run_id):
    """从 context_guard 的 run 账本读 task_id（meta 里由 _prep_rotation 写入）。"""
    if not run_id:
        return {}
    try:
        if RUNS_DIR is not None:
            p = Path(RUNS_DIR) / ("%s.json" % run_id)
            return (json.loads(p.read_text(encoding="utf-8")).get("meta") or {})
        import context_guard as _cg
        st = _cg.read_run(run_id)
        return st.get("meta") or {}
    except Exception:
        pass
    try:
        p = _HERE / "state" / "context" / "runs" / ("%s.json" % run_id)
        return (json.loads(p.read_text(encoding="utf-8")).get("meta") or {})
    except Exception:
        return {}


def resolve_task_id(run_id):
    return str(_run_meta(run_id).get("task_id") or "")


def natural_key_for(tool_name, arguments=None):
    """重复调用按"内容"去重的工具：同一任务内相同参数的第二次调用直接返回首次结果。

    仅用于天然幂等的外发动作：send_to_phone（同一批文件/文案不重发）、
    brief_refresh（无参，重复刷新只启动一次）。run_sandboxed 等可合法重复执行的工具
    仍按 operation_index 计数，不在此列。
    """
    if str(tool_name or "") in ("send_to_phone", "brief_refresh"):
        return _canonical_hash(arguments or {})[:16]
    return None


def begin(run_id, tool_name, arguments=None, actor=""):
    """登记一次工具调用 intent。

    返回 dict:
      {"skip": False, "execution_id", "task_id", "effect_class", "operation_index", "idempotency_key"}
      {"skip": True, "blocked": False, "status": "SUCCEEDED", "cached_text": "..."}  # 同键已完成
      {"skip": True, "blocked": True, "status": "...", "error": "E_EFFECT_UNKNOWN"} # 同键未完成/未知
    失败抛异常（由调用方对非 READ fail-closed）。
    """
    tool = str(tool_name or "")
    eff = classify(tool)
    rid = str(run_id or "").strip()
    task_id = resolve_task_id(rid) if rid else ""
    # v2.0 WP-04（收口）：中央急停闸门在账本入口也执行一次。wb-coding MCP 的 14 个工具
    # 直接走 _DISPATCH，不经过 tools.run_tool；此前只有 commit_patch 自己检查 estop，
    # run_sandboxed/github_pull/edit_file/apply_patch 在急停中仍可执行。非 READ 一律
    # fail-closed（含 estop 模块不可用/状态损坏——estop.status() 对损坏文件返回 active）。
    if eff != "READ":
        try:
            import estop as _es
            if _es.is_active():
                _st = _es.status()
                return {"skip": True, "blocked": True, "status": "ESTOP",
                        "error": "E_EMERGENCY_STOP", "task_id": task_id,
                        "effect_class": eff,
                        "message": "紧急停止生效中：工具 %s 被拒绝，没有任何落盘/启动（%s）"
                                   % (tool, (_st.get("reason") or "")[:120])}
        except Exception as _e:
            return {"skip": True, "blocked": True, "status": "ESTOP",
                    "error": "E_EMERGENCY_STOP", "task_id": task_id,
                    "effect_class": eff,
                    "message": "急停状态不可读（%r）：按 fail-closed 拒绝非只读工具 %s" % (_e, tool)}
    ih = _canonical_hash(arguments)
    now = time.time()
    c = _connect()
    try:
        c.execute("BEGIN IMMEDIATE")
        scope = task_id or ("run:" + rid if rid else ("local:%d" % os.getpid()))
        row = c.execute("SELECT COALESCE(MAX(operation_index), -1) FROM tool_executions "
                        "WHERE COALESCE(task_id,'')=? AND COALESCE(run_id,'')=? AND tool_name=?",
                        (task_id, rid, tool)).fetchone()
        op = int(row[0] or 0) + 1
        _nk = natural_key_for(tool, arguments)
        key = ("%s:%s:nk:%s" % (scope, tool, _nk)) if _nk else ("%s:%s:%d" % (scope, tool, op))
        old = c.execute("SELECT * FROM tool_executions WHERE idempotency_key=?", (key,)).fetchone()
        if old is not None:
            if old["status"] == "SUCCEEDED":
                try:
                    cached = json.loads(old["result_json"] or "{}").get("text", "")
                except Exception:
                    cached = ""
                c.rollback()
                return {"skip": True, "blocked": False, "status": "SUCCEEDED",
                        "cached_text": cached, "task_id": task_id,
                        "effect_class": eff, "operation_index": op, "idempotency_key": key}
            c.rollback()
            return {"skip": True, "blocked": True, "status": old["status"],
                    "error": "E_EFFECT_UNKNOWN", "task_id": task_id,
                    "effect_class": eff, "operation_index": op, "idempotency_key": key}
        eid = "eff_" + uuid.uuid4().hex
        attempt = ""
        if task_id:
            try:
                ar = c.execute("SELECT attempt_id FROM task_attempts WHERE task_id=? "
                               "ORDER BY attempt_number DESC LIMIT 1", (task_id,)).fetchone()
                attempt = ar[0] if ar else ""
            except Exception:
                attempt = ""
        c.execute("INSERT INTO tool_executions(execution_id,task_id,run_id,attempt_id,operation_index,"
                  "tool_name,effect_class,idempotency_key,status,input_hash,started_at,actor) "
                  "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                  (eid, task_id or None, rid or None, attempt or None, op, tool, eff, key,
                   "STARTED", ih, now, actor or ""))
        c.commit()
        return {"skip": False, "execution_id": eid, "task_id": task_id, "effect_class": eff,
                "operation_index": op, "idempotency_key": key}
    except Exception:
        try:
            c.rollback()
        except Exception:
            pass
        raise
    finally:
        c.close()


def finish(execution_id, ok, text="", raw=None, error=None):
    """写回工具执行结果；状态 SUCCEEDED/FAILED。任何异常不抛给工具调用方。"""
    try:
        try:
            text_s = str(text if text is not None else "")
        except Exception:
            text_s = ""
        payload = {"text": text_s[:20000], "ok": bool(ok)}
        err_s = None
        if error is not None:
            err_s = json.dumps({"error": str(error)[:2000]}, ensure_ascii=False)
        with _connect() as c:
            c.execute("UPDATE tool_executions SET status=?, finished_at=?, result_json=?, error_json=? "
                      "WHERE execution_id=?",
                      ("SUCCEEDED" if ok else "FAILED", time.time(),
                       json.dumps(payload, ensure_ascii=False), err_s, execution_id))
            c.commit()
        return True
    except Exception:
        return False


def has_effects(task_id=None, run_id=None, include_failed=True):
    """该任务/该 run 是否已有非 READ 工具调用（含 STARTED/SUCCEEDED/UNKNOWN/FAILED）。"""
    statuses = ("STARTED", "SUCCEEDED", "UNKNOWN", "FAILED") if include_failed else (
        "STARTED", "SUCCEEDED", "UNKNOWN")
    try:
        c = _connect()
        try:
            if task_id:
                q = ("SELECT 1 FROM tool_executions WHERE task_id=? AND effect_class!='READ' "
                     "AND status IN (%s) LIMIT 1" % ",".join("?" * len(statuses)))
                r = c.execute(q, (task_id,) + statuses).fetchone()
                if r:
                    return True
            if run_id:
                q = ("SELECT 1 FROM tool_executions WHERE run_id=? AND effect_class!='READ' "
                     "AND status IN (%s) LIMIT 1" % ",".join("?" * len(statuses)))
                r = c.execute(q, (run_id,) + statuses).fetchone()
                return bool(r)
            return False
        finally:
            c.close()
    except Exception:
        # 账本读不到时按"可能已有副作用"处理：宁可不自动重试
        return True


def task_has_effects(task_id):
    return has_effects(task_id=task_id)


def run_has_effects(run_id):
    return has_effects(run_id=run_id)


def list_for_task(task_id, limit=200):
    try:
        c = _connect()
        try:
            rows = c.execute("SELECT * FROM tool_executions WHERE task_id=? ORDER BY started_at ASC LIMIT ?",
                             (task_id, int(limit))).fetchall()
            return [dict(r) for r in rows]
        finally:
            c.close()
    except Exception:
        return []
