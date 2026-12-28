#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""metrics.db / llm_reqs 体检 + 幂等标记清洗。

背景（依据 <WB_ROOT>\resmon.py 的解析逻辑，2026-12-11）：
  llm_reqs 每行来自 llama-server 日志的增量解析（parse_lines/_flush）：
    · accept_rate/accept_len 只有 MTP/投机解码开着、且日志里有
      "draft acceptance" 行时才有 → 为空多半是【口径不同】（spec 关闭），不是丢数据；
    · prompt_tps/gen_tps 是可选捕获组（日志行没带 "(x tokens per second)" 括号就为空）
      → tokens 在而 tps 空 =【口径不同】；
    · ttft_ms = prompt_ms，prompt eval 行缺失时为空；
    · prompt_tokens/gen_tokens/total_ms 为空或 0 =【采集缺失】（日志行没到/半截任务）。

  用法：
    python clean_llm_reqs.py            # 默认 dry-run：只打印体检表，不写库
    python clean_llm_reqs.py --dry-run  # 同上
    python clean_llm_reqs.py --apply    # 先备份 db，再给残缺行打 clean_state 标记

  约定：
    · 不删除任何行；只给 llm_reqs 增加/更新 clean_state 列（标记），不动其它表。
    · 幂等：只处理 clean_state IS NULL 的行；第二次 --apply 必然 CHANGED=0。
    · --apply 前用 sqlite 在线备份 API 落一份 state/metrics.db.bak_<时间戳>。
"""

import argparse
import shutil
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB = ROOT / "state" / "metrics.db"

NUMERIC_COLS = ["prompt_tokens", "prompt_tps", "gen_tokens", "gen_tps",
                "total_ms", "accept_rate", "accept_len", "ttft_ms"]
ALL_COLS = ["ts", "task"] + NUMERIC_COLS

# 残缺判据：核心采集字段为空或 0 才算「残缺」；
# accept_* / *_tps 为空属于口径（spec 关闭 / 日志无括号），不计入残缺。
GAP_FIELDS = ["prompt_tokens", "gen_tokens", "total_ms", "ttft_ms"]


def _fmt_ts(v):
    if v is None:
        return "-"
    try:
        return datetime.fromtimestamp(float(v)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(v)


def health_report(cur):
    """返回 (文本行列表, 统计 dict)。只读，不写。"""
    out = []
    total = cur.execute("SELECT COUNT(*) FROM llm_reqs").fetchone()[0]
    out.append("== llm_reqs 体检 ==")
    out.append(f"TOTAL={total}")

    # 各列空值 / 0 值 / 空串计数
    out.append("-- 列级残缺计数（NULL / =0 / =''）--")
    col_stats = {}
    for c in ALL_COLS:
        nulls = cur.execute(f"SELECT COUNT(*) FROM llm_reqs WHERE {c} IS NULL").fetchone()[0]
        if c in NUMERIC_COLS:
            zeros = cur.execute(f"SELECT COUNT(*) FROM llm_reqs WHERE {c} = 0").fetchone()[0]
        else:
            zeros = cur.execute(f"SELECT COUNT(*) FROM llm_reqs WHERE {c} = ''").fetchone()[0]
        empt = cur.execute(f"SELECT COUNT(*) FROM llm_reqs WHERE {c} = ''").fetchone()[0]
        col_stats[c] = {"null": nulls, "zero": zeros, "empty": empt}
        out.append(f"  {c:<14} NULL={nulls:<6} ZERO={zeros:<6} EMPTY={empt}")

    # 按 task 分布（task 实际是 llama 槽位号，见 resmon.py 注释）
    out.append("-- 按 task（llama 槽位号）分布 --")
    n_tasks = cur.execute("SELECT COUNT(DISTINCT task) FROM llm_reqs").fetchone()[0]
    out.append(f"  distinct task 数 = {n_tasks}")
    for task, n in cur.execute(
            "SELECT task, COUNT(*) n FROM llm_reqs GROUP BY task ORDER BY n DESC LIMIT 20"):
        out.append(f"  task={task!r:<12} rows={n}")

    # ts 范围
    lo, hi = cur.execute("SELECT MIN(ts), MAX(ts) FROM llm_reqs").fetchone()
    out.append("-- ts 范围 --")
    out.append(f"  earliest={_fmt_ts(lo)} ({lo})")
    out.append(f"  latest  ={_fmt_ts(hi)} ({hi})")

    # 残缺行分类：采集缺失 vs 口径不同
    # 残缺 = GAP_FIELDS 里任一为空或 0
    gap_where = " OR ".join(f"({f} IS NULL OR {f} = 0)" for f in GAP_FIELDS)
    n_gap = cur.execute(f"SELECT COUNT(*) FROM llm_reqs WHERE {gap_where}").fetchone()[0]
    # 口径性空值（不算残缺，但报数）
    n_acc_null = cur.execute(
        "SELECT COUNT(*) FROM llm_reqs WHERE accept_rate IS NULL").fetchone()[0]
    n_tps_null = cur.execute(
        "SELECT COUNT(*) FROM llm_reqs WHERE prompt_tps IS NULL OR gen_tps IS NULL").fetchone()[0]
    out.append("-- 残缺判定 --")
    out.append(f"  采集缺失行（prompt_tokens/gen_tokens/total_ms/ttft_ms 有空或0）= {n_gap}")
    out.append(f"  口径性空值：accept_rate IS NULL = {n_acc_null}（MTP/投机解码未开的请求，属正常口径）")
    out.append(f"  口径性空值：prompt_tps/gen_tps IS NULL = {n_tps_null}（日志行无 tps 括号，属正常口径）")

    # 缺失细分（一行可命中多类）
    out.append("-- 采集缺失细分（可重叠）--")
    for f in GAP_FIELDS:
        n = cur.execute(f"SELECT COUNT(*) FROM llm_reqs WHERE {f} IS NULL OR {f} = 0").fetchone()[0]
        out.append(f"  {f:<14} 空/0 = {n}")

    stats = {"total": total, "gap": n_gap,
             "acc_null": n_acc_null, "tps_null": n_tps_null,
             "cols": col_stats, "ts_min": lo, "ts_max": hi, "n_tasks": n_tasks}
    return out, stats


def gap_reasons(row):
    """给一行残缺原因列表（与 apply 打标一致）。"""
    reasons = []
    for f in GAP_FIELDS:
        v = row[f]
        if v is None or v == 0:
            reasons.append(f"{f}={'NULL' if v is None else '0'}")
    return reasons


def ensure_mark_column(cur):
    cols = [r[1] for r in cur.execute("PRAGMA table_info(llm_reqs)")]
    if "clean_state" not in cols:
        cur.execute("ALTER TABLE llm_reqs ADD COLUMN clean_state TEXT")
        return True
    return False


def backup_db(db_path):
    """sqlite 在线备份 API，落在 db 同目录：metrics.db.bak_<ts>。"""
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = db_path.with_name(f"{db_path.name}.bak_{ts}")
    src = sqlite3.connect(str(db_path), timeout=30)
    dst = sqlite3.connect(str(bak))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return bak


def apply_marks(db_path):
    """备份 + 打标。返回 (changed, added_col)。只 UPDATE llm_reqs。"""
    bak = backup_db(db_path)
    con = sqlite3.connect(str(db_path), timeout=30)
    try:
        cur = con.cursor()
        added = ensure_mark_column(cur)
        rows = cur.execute(
            "SELECT rowid, " + ", ".join(GAP_FIELDS) +
            " FROM llm_reqs WHERE clean_state IS NULL").fetchall()
        changed = 0
        for row in rows:
            reasons = gap_reasons(dict(zip(GAP_FIELDS, row[1:])))
            if reasons:
                cur.execute("UPDATE llm_reqs SET clean_state = ? WHERE rowid = ?",
                            (";".join(reasons), row[0]))
                changed += 1
        con.commit()
        return changed, added, bak
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description="llm_reqs 体检/幂等清洗（默认 dry-run）")
    ap.add_argument("--apply", action="store_true", help="真正写库（先备份）")
    ap.add_argument("--dry-run", action="store_true", help="只报数（默认行为）")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="metrics.db 路径")
    args = ap.parse_args(argv)

    db_path = Path(args.db)
    if not db_path.exists():
        print(f"DB_NOT_FOUND: {db_path}")
        return 2

    con = sqlite3.connect(str(db_path), timeout=30)
    try:
        cur = con.cursor()
        lines, stats = health_report(cur)
        # 已打标情况（第二次跑时能看到）
        cols = [r[1] for r in cur.execute("PRAGMA table_info(llm_reqs)")]
        if "clean_state" in cols:
            marked = cur.execute(
                "SELECT COUNT(*) FROM llm_reqs WHERE clean_state IS NOT NULL").fetchone()[0]
            lines.append(f"已打标行数 clean_state IS NOT NULL = {marked}")
            unmarked_gap = cur.execute(
                "SELECT COUNT(*) FROM llm_reqs WHERE clean_state IS NULL AND ("
                + " OR ".join(f"({f} IS NULL OR {f} = 0)" for f in GAP_FIELDS) + ")"
            ).fetchone()[0]
            lines.append(f"未打标的残缺行 = {unmarked_gap}")
        print("\n".join(lines))

        if args.apply:
            changed, added, bak = apply_marks(db_path)
            print(f"BACKUP={bak}")
            print("MODE=APPLY")
            if added:
                print("ADDED_COLUMN=clean_state")
            print(f"CHANGED={changed}")
        else:
            print("MODE=DRY-RUN (未写库；--apply 才会备份并打标)")
    finally:
        con.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
