# -*- coding: utf-8 -*-
"""v2.0 Phase 1 数据备份脚本（可手动/计划任务调用）。

备份：
  · state/tasks.db（任务/事件/尝试/工具账本，在线 backup API + integrity_check + SHA-256）
  · state/jobs.db、state/metrics.db（在线 backup API + integrity_check）
  · state/facts.jsonl、state/context/lessons.jsonl、state/context/memory_writes.jsonl、
    state/handoff/ 下最新 handoff 文件（按文件复制 + SHA-256 清单）
  · config.json 仅在 --with-config 时复制（含敏感配置，默认不备份到 docs/公开处）
默认输出 <TMP_DIR>\\wb-backup\\<时间戳>（可用 --out 覆盖）；不打印任何配置/内容。

用法：
  python backup_state.py
  python backup_state.py --out <BACKUP_DIR> --with-config
"""
import argparse
import hashlib
import json
import os
import shutil
import sqlite3
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "state"


def _sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _backup_db(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect("file:" + str(src).replace("\\", "/") + "?mode=ro", uri=True, timeout=10)
    try:
        d = sqlite3.connect(str(dst))
        try:
            c.backup(d)
            chk = d.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            d.close()
    finally:
        c.close()
    if str(chk).lower() != "ok":
        raise RuntimeError("integrity_check failed: %r" % (chk,))
    return _sha(dst)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=r"<TMP_DIR>\wb-backup")
    ap.add_argument("--with-config", action="store_true")
    args = ap.parse_args()
    ts = time.strftime("%Y%m%d-%H%M%S")
    out = Path(args.out) / ts
    out.mkdir(parents=True, exist_ok=True)
    manifest = {"ts": ts, "source_root": str(HERE), "files": {}}
    for name in ("tasks.db", "jobs.db", "metrics.db"):
        src = STATE / name
        if not src.exists():
            continue
        dst = out / name
        manifest["files"]["db/" + name] = {"bytes": dst.stat().st_size if dst.exists() else 0,
                                            "sha256": _backup_db(src, dst)}
    for rel in ("facts.jsonl", "context/lessons.jsonl", "context/memory_writes.jsonl"):
        src = STATE / rel
        if src.exists():
            dst = out / "state" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
            manifest["files"]["state/" + rel] = {"bytes": dst.stat().st_size, "sha256": _sha(dst)}
    hd = STATE / "handoff"
    if hd.exists():
        for p in sorted(hd.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True)[:12]:
            if p.is_file():
                dst = out / "state" / "handoff" / p.name
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, dst)
                manifest["files"]["state/handoff/" + p.name] = {"bytes": dst.stat().st_size, "sha256": _sha(dst)}
    if args.with_config:
        cfg = HERE / "config.json"
        if cfg.exists():
            dst = out / "config.json"
            shutil.copy2(cfg, dst)
            manifest["files"]["config.json"] = {"bytes": dst.stat().st_size, "sha256": _sha(dst)}
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "manifest.sha256").write_text(_sha(out / "manifest.json") + "  manifest.json\n", encoding="utf-8")
    print(json.dumps({"ok": True, "out": str(out), "files": list(manifest["files"].keys()),
                      "db_integrity": "ok"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        print(json.dumps({"ok": False, "error": repr(e)}, ensure_ascii=False), file=sys.stderr)
        sys.exit(2)
