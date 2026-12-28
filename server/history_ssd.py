# -*- coding: utf-8 -*-
"""PC-side SSD mirror of conversation history (NOT Strata model KV).

Strata q4_lite's conversation cache is RAM-parked by the engine and has no
per-session save/restore-to-disk API in this build (0.1.84); we do not fake
that.  What we *can* make durable and delete-able is the user-visible history:
every sessions.save() also writes its JSON to the NVMe SSD archive below, and
sessions.delete() removes it along with the source.  Phone UI keeps a separate
localStorage cache of the list and recently opened sessions.
"""
import json
import os
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def archive_root():
    p = os.environ.get("WB_HISTORY_SSD_DIR")
    return Path(p) if p else Path(r"~/wb_pcapi_history_cache")


def sessions_dir():
    d = archive_root() / "sessions"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _safe_sid(sid):
    import re
    return re.sub(r"[^A-Za-z0-9_-]", "", str(sid or ""))[:64]


def _path(sid):
    sid = _safe_sid(sid)
    return sessions_dir() / (sid + ".json") if sid else None


def mirror(sess):
    """Atomic write of one conversation snapshot to the SSD archive."""
    try:
        if not isinstance(sess, dict):
            return False
        sid = _safe_sid(sess.get("id"))
        if not sid:
            return False
        p = sessions_dir() / (sid + ".json")
        tmp = p.with_suffix(".json.tmp.%d" % os.getpid())
        tmp.write_text(json.dumps(sess, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp), str(p))
        return True
    except Exception:
        return False


def remove(sid):
    try:
        p = _path(sid)
        if p is not None and p.exists():
            p.unlink()
            return True
    except Exception:
        pass
    return False


def status():
    d = archive_root() / "sessions"
    files = list(d.glob("*.json")) if d.exists() else []
    return {"root": str(archive_root()), "sessions": len(files),
            "bytes": sum(f.stat().st_size for f in files), "at": time.time()}


def backfill(only_missing=False):
    """Copy the existing state/sessions JSON files into the SSD archive."""
    src = ROOT / "state" / "sessions"
    n = 0
    for f in src.glob("*.json"):
        if f.name == "index.json":
            continue
        try:
            sess = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(sess, dict) or not sess.get("id"):
                continue
            p = _path(sess["id"])
            if only_missing and p is not None and p.exists():
                continue
            if mirror(sess):
                n += 1
        except Exception:
            continue
    return n


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "backfill":
        print("backfilled", backfill(), "sessions ->", archive_root())
    print(json.dumps(status(), ensure_ascii=False))
