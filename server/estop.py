# -*- coding: utf-8 -*-
"""S1-X 紧急停止最小闸门。

The emergency stop is a separate state file shared by all tool processes.
It is intentionally *not* persisted as task state: activating it must not
delete tasks/files or rewrite already-successful outcomes.  Side-effect tools
call `status()`/`is_active()` before starting new work and report a truthful
`E_EMERGENCY_STOP` failure.  Read-only endpoints may keep working.
"""
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def state_path():
    p = os.environ.get("WB_ESTOP_FILE")
    if p:
        return Path(p)
    return ROOT / "state" / "estop.json"


class EmergencyStopError(RuntimeError):
    code = "E_EMERGENCY_STOP"

    def __init__(self, tool="", reason=""):
        self.tool = tool or ""
        self.reason = reason or ""
        self.code = "E_EMERGENCY_STOP"
        super().__init__("紧急停止生效中%s：不允许开始新的有副作用工具%s（没有删除任务/文件）"
                         % (("：" + self.reason) if self.reason else "",
                            ("（" + tool + "）") if tool else ""))


def status():
    """Return an honest snapshot. Missing/corrupt state means NOT active."""
    p = state_path()
    if not p.exists():
        return {"active": False, "reason": "", "by": "", "activated_at": 0.0, "path": str(p)}
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(d, dict):
            raise ValueError("bad state")
        return {"active": True, "reason": str(d.get("reason") or ""),
                "by": str(d.get("by") or ""), "activated_at": float(d.get("activated_at") or 0),
                "path": str(p)}
    except Exception as e:
        # Do not silently turn a corrupt stop file into permission to write.
        return {"active": True, "reason": "state file unreadable: %s" % e,
                "by": "system", "activated_at": 0.0, "path": str(p)}


def is_active():
    return bool(status().get("active"))


def activate(reason="", by="user"):
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    rec = {"active": True, "reason": str(reason or ""), "by": str(by or "user"),
           "activated_at": time.time()}
    tmp = str(p) + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False)
        f.flush()
        try:
            os.fsync(f.fileno())
        except Exception:
            pass
    os.replace(tmp, p)
    out = dict(rec)
    out["path"] = str(p)
    return out


def clear():
    p = state_path()
    try:
        p.unlink()
    except FileNotFoundError:
        pass
    return {"active": False, "reason": "", "by": "", "activated_at": 0.0, "path": str(p)}


def assert_not_stopped(tool=""):
    st = status()
    if st.get("active"):
        raise EmergencyStopError(tool, st.get("reason") or "")
