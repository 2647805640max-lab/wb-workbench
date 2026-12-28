# -*- coding: utf-8 -*-
"""动态上下文 v1.0 复测脚本（bench/）。

跑法（在 wb_pcapi 根目录）：
    python bench\\context_v1_bench.py

产出：bench/context_v1_bench_result.json
  1. 真值解析质量：调用 _bench_truth_recall.py（独立 GT；91 个原子 + 变异）
     —— 对比 v1.0 改造前固定记录：78.5% (73/93)，2026-12-21 22:12 实测
  2. 构造延迟：warm build_turn 3 个查询（L3 tokens / 路由选中 / gate 计数）
  3. 轮内护栏：一条 30k 字符结果外置后的 tokens 节省 + 复现 turn-limit stub
  4. 预算账本：L1/L2/L3/L4/预留（不把 90–96k 当硬常量，读 config）

注意：这是本地复测（会读真实 vault/rules/holdings），不修改真值。
"""
import copy
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / "context_v1_bench_result.json"
sys.path.insert(0, str(ROOT))

QUERIES = [
    "我的持仓和规则上限是什么",
    "帮我读 README 第 40 章并总结",
    "上次关于米尔顿·弗里德曼的笔记还记得吗，偏好是什么",
]


def bench_truth():
    out = {"before_fixed_record": {"acc_pct": 78.5, "correct": 73, "atoms": 93,
                                   "note": "2026-12-21 21:19 实测：嵌套括号全部漏判"},
           "after": {}}
    try:
        t0 = time.time()
        p = subprocess.run([sys.executable, str(ROOT / "_bench_truth_recall.py")],
                           cwd=str(ROOT), capture_output=True, timeout=180)
        res = json.loads((ROOT / "_bench_truth_recall_result.json").read_text(encoding="utf-8"))
        pic = res.get("picture") or {}
        out["after"] = {"acc_pct": pic.get("acc_pct"), "correct": pic.get("correct"),
                        "atoms": pic.get("atoms"), "by_op": pic.get("by_op"),
                        "wrong": [w.get("expr") for w in (pic.get("wrong") or [])][:10],
                        "claims_mut_acc_pct": (res.get("claims") or {}).get("mut_acc_pct"),
                        "coverage": res.get("coverage"), "seconds": round(time.time() - t0, 1),
                        "rc": p.returncode}
    except Exception as e:
        out["after"] = {"error": "%s: %s" % (type(e).__name__, e)}
    return out


def bench_latency():
    import context_manager as cm
    mgr = cm.ContextManager()
    rows = []
    for q in QUERIES:
        t0 = time.time()
        try:
            r = mgr.build_turn(utext=q, sid="", readonly=False, ctx_tokens=0)
            rows.append({"q": q, "ms": round((time.time() - t0) * 1000, 1),
                         "l3_tokens": r["l3"]["tokens"],
                         "resident_tokens": r["l3"]["resident_tokens"],
                         "recall_tokens": r["l3"]["recall_tokens"],
                         "regions": r["l3"]["regions"],
                         "candidates": len(r["candidates"]),
                         "gate_counts": r["gate_counts"].get("counts"),
                         "route_selected": [s["name"] for s in r["route"]["selected"]],
                         "tools_allowed_n": len(r["route"]["allowed"]),
                         "l2_tools": r["ledger"]["l2_tools"],
                         "selected_buckets": [c.get("bucket") for c in r["candidates"]],
                         "would_buckets": [c.get("would_bucket") for c in r["candidates"]]})
        except Exception as e:
            rows.append({"q": q, "error": "%s: %s" % (type(e).__name__, e)})
    return {"queries": rows, "note": "warm 计时（同一进程连续 3 次）；含 kb RAG + memory（若词触发）"}


def bench_guard():
    import context_config as cc
    import context_guard as cg
    import context_manager as cm
    try:
        cfg = copy.deepcopy(cc.load())
        d = tempfile.mkdtemp(prefix="ctxv1_bench_guard_")
        cfg["in_round_guard"]["run_dir"] = str(Path(d) / "runs")
        cfg["in_round_guard"]["overflow_dir"] = str(Path(d) / "overflow")
        rid = cg.new_run({"bench": 1}, cfg=cfg)
        raw = json.dumps({"ok": True, "text": "x" * 30000, "hint": "读文件"})
        o, info = cg.apply_guard(rid, "read_file", raw, cfg=cfg)
        st = cg.read_run(rid, cfg=cfg)
        return {"raw_chars": len(raw), "raw_tokens": info["raw_tokens"],
                "delivered_tokens": info["delivered_tokens"],
                "saved_pct": round(100.0 * (1 - info["delivered_tokens"] / max(1, info["raw_tokens"])), 1),
                "action": info["action"], "overflow_exists": bool(info["saved_path"] and Path(info["saved_path"]).exists()),
                "turn_limit_tokens": cfg["in_round_guard"]["turn_tool_delta_limit"],
                "single_limit_tokens": cfg["in_round_guard"]["single_tool_result_limit"]}
    except Exception as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}


def bench_ledger():
    import context_config as cc
    import context_manager as cm
    cfg = cc.load()
    mgr = cm.ContextManager(cfg)
    led = mgr.ledger(ctx_tokens=48000, l1_text="x" * 2139, l2_tokens=1000,
                     l3_tokens=1500, l3_resident=1100, l3_recall=400)
    return {"thresholds": mgr.thresholds(), "classify_48k": mgr.classify(48000),
            "classify_94208": mgr.classify(94208),
            "ledger_48k_sample": {k: led.get(k) for k in
                                  ("l1_static", "l2_tools", "l3_injected", "l4_working_memory",
                                   "output_reserve", "window", "hard_cap", "stage", "budget_ok")}}


def main():
    t0 = time.time()
    res = {"generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "truth": bench_truth(), "latency": bench_latency(),
           "guard": bench_guard(), "ledger": bench_ledger(),
           "total_seconds": None}
    res["total_seconds"] = round(time.time() - t0, 1)
    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1)[:4000])
    print("written:", OUT)


if __name__ == "__main__":
    main()
