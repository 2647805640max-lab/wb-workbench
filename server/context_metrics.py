# -*- coding: utf-8 -*-
"""动态上下文 v1.0 观测指标（JSONL 埋点 + 聚合快照）。

方案 §14.1 指标：轮内峰值 token；单次/单轮工具输出超限次数；压缩触发次数/耗时/
保留率；摘要膨胀率；约束丢失率；真值核验 U 率/解析失败率/超时率；门控误杀率/shadow
有用率；工具选择准确率/缺工具回退次数；Prompt 构建延迟；缓存命中率；高风险拦截率。

这里是**事实账本**：谁调用谁 record。聚合用 summarize()（纯本地、零 LLM）。
读取：state/context/metrics.jsonl（一轮一行事件，带 event 名）。
"""
import json
import os
import time
from pathlib import Path

import context_config as cc

ROOT = Path(__file__).resolve().parent


def _path(cfg=None, key="metrics_jsonl"):
    cfg = cfg or cc.load()
    p = (cfg.get("observability") or {}).get(key) or "state/context/metrics.jsonl"
    return Path(p) if os.path.isabs(str(p)) else ROOT / str(p)


def record(event, cfg=None, **fields):
    """追加一条指标事件。失败静默（指标不能拖垮主流程）。"""
    try:
        cfg = cfg or cc.load()
        p = _path(cfg, "metrics_jsonl")
        p.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event}
        rec.update(fields)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        return rec
    except Exception:
        return None


def read_events(limit=3000, cfg=None):
    p = _path(cfg, "metrics_jsonl")
    if not p.exists():
        return []
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    out = []
    for line in lines[-int(limit):]:
        try:
            out.append(json.loads(line))
        except Exception:
            continue
    return out


def _pct(vals, q):
    if not vals:
        return None
    xs = sorted(vals)
    i = min(len(xs) - 1, max(0, int(round(q * (len(xs) - 1)))))
    return xs[i]


def summarize(events=None, cfg=None):
    """聚合：最多用最近 3000 条事件。返回可直接写 snapshot.json 的 dict。"""
    ev = list(events) if events is not None else read_events(cfg=cfg or cc.load())
    # guard_events.jsonl 是独立文件（MCP 进程写；不是 metrics.jsonl）→ 合并进来一起聚合
    if events is None:
        try:
            gp = _path(cfg, "metrics_jsonl").parent / "guard_events.jsonl"
            if gp.exists():
                for line in gp.read_text(encoding="utf-8", errors="replace").splitlines()[-3000:]:
                    try:
                        e = json.loads(line)
                        e.setdefault("event", "guard_tool")
                        ev.append(e)
                    except Exception:
                        continue
        except Exception:
            pass
    turns = [e for e in ev if e.get("event") == "turn_prepare"]
    dones = [e for e in ev if e.get("event") == "turn_done"]
    rots = [e for e in ev if e.get("event") == "rotation"]
    # guard_events.jsonl 早期版本没写 event 字段（只有 run_id/action/delivered_tokens）→ 两者都认
    guards = [e for e in ev if e.get("event") == "guard_tool"
              or ("run_id" in e and "action" in e and "delivered_tokens" in e)]
    outs = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "events_total": len(ev),
        "turns_prepared": len(turns),
        "turns_done": len(dones),
        "context": {},
        "prompt_build": {},
        "gate": {},
        "guard": {},
        "rotation": {},
        "tools": {},
    }
    # --- context
    ctxs = [int(e.get("context_tokens") or 0) for e in dones if e.get("context_tokens") is not None]
    lastctx = [int(e.get("actual_ctx_last_turn") or 0) for e in turns]
    outs["context"] = {
        "peak_context_tokens": max(ctxs + lastctx) if (ctxs or lastctx) else 0,
        "avg_context_tokens": round(sum(ctxs) / len(ctxs), 1) if ctxs else 0,
        "n_measured": len(ctxs),
        "last_stage": turns[-1].get("stage") if turns else None,
    }
    ms = [float(e.get("build_ms") or 0) for e in turns if e.get("build_ms") is not None]
    outs["prompt_build"] = {"n": len(ms), "p50_ms": _pct(ms, 0.5), "p95_ms": _pct(ms, 0.95),
                            "max_ms": max(ms) if ms else None}
    # --- gate（从 turn_prepare 的 gate_counts 汇总）
    gc = {}
    gtotal = 0
    for e in turns:
        g = e.get("gate_counts") or {}
        for k, v in (g.get("counts") or {}).items():
            gc[k] = gc.get(k, 0) + int(v)
            gtotal += int(v)
    u = sum(v for k, v in gc.items() if k.startswith("U_"))
    outs["gate"] = {
        "n": gtotal, "counts": gc,
        "u_rate": round(u / gtotal, 4) if gtotal else None,
        "parse_fail_rate": round(gc.get("U_UNPARSED", 0) / gtotal, 4) if gtotal else None,
        "timeout_rate": round(gc.get("U_TIMEOUT", 0) / gtotal, 4) if gtotal else None,
        "modes": sorted({str(e.get("gate_mode")) for e in turns if e.get("gate_mode")}),
    }
    # --- guard（优先 guard_tool 事件；否则从 turn_done.guard 聚合）
    g_single = sum(int(e.get("single_exceeded") or 0) for e in dones)
    g_turn = sum(int(e.get("turn_limit_hit") or 0) for e in dones)
    g_ext = sum(int(e.get("externalized") or 0) for e in dones)
    outs["guard"] = {
        "tools": len(guards),
        "single_exceeded": (sum(1 for e in guards if e.get("action") == "externalized")
                            or g_single),
        "turn_limit_hit": (sum(1 for e in guards if e.get("action") == "turn_limit_stub")
                           or g_turn),
        "externalized": (sum(1 for e in guards if e.get("externalized")) or g_ext),
        "raw_tokens": sum(int(e.get("raw_tokens") or 0) for e in guards) or
                      sum(int(e.get("raw_tool_tokens") or 0) for e in dones),
        "delivered_tokens": sum(int(e.get("delivered_tokens") or 0) for e in guards) or
                            sum(int(e.get("delivered_tool_tokens") or 0) for e in dones),
        "max_turn_tool_tokens": max([int(e.get("turn_tool_tokens") or 0) for e in guards] +
                                    [int(e.get("delivered_tool_tokens") or 0) for e in dones] or [0]),
    }
    # --- rotation
    r = {"count": len(rots)}
    if rots:
        cin = sum(int(e.get("constraints_in") or 0) for e in rots)
        cout = sum(int(e.get("constraints_out") or 0) for e in rots)
        r.update({"constraints_in": cin, "constraints_out": cout,
                  "constraint_loss_rate": round(max(0, cin - cout) / cin, 4) if cin else 0.0,
                  "summary_chars_max": max(int(e.get("summary_chars") or 0) for e in rots),
                  "summary_chars_avg": round(sum(int(e.get("summary_chars") or 0)
                                                 for e in rots) / len(rots), 1),
                  "inflated": sum(1 for e in rots if e.get("inflated"))})
    outs["rotation"] = r
    # --- tools
    sel = {}
    for e in turns:
        for n in (e.get("tools_selected") or []):
            sel[n] = sel.get(n, 0) + 1
    fb = sum(1 for e in dones if "tool_search" in (e.get("tools") or []))
    l2 = [int(e.get("l2_tools") or 0) for e in turns if e.get("l2_tools") is not None]
    outs["tools"] = {
        "selected_counts": dict(sorted(sel.items(), key=lambda kv: -kv[1])[:30]),
        "tool_search_fallback_turns": fb,
        "l2_tokens_avg": round(sum(l2) / len(l2), 1) if l2 else None,
        "l2_tokens_max": max(l2) if l2 else None,
    }
    # --- high risk
    outs["risk"] = {"high_risk_selected": sum(1 for e in turns if e.get("high_risk_selected"))}
    return outs


def refresh(cfg=None, events=None):
    cfg = cfg or cc.load()
    snap = summarize(events=events, cfg=cfg)
    try:
        p = (cfg.get("observability") or {}).get("snapshot_json") or "state/context/snapshot.json"
        p = Path(p) if os.path.isabs(str(p)) else ROOT / str(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, p)
    except Exception:
        pass
    return snap


def trim(cfg=None, keep=None):
    """事件文件太长时保留最近 keep 条（默认 cfg.observability.keep_events）。"""
    cfg = cfg or cc.load()
    keep = int(keep or (cfg.get("observability") or {}).get("keep_events") or 5000)
    p = _path(cfg, "metrics_jsonl")
    if not p.exists():
        return 0
    lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
    if len(lines) <= keep:
        return 0
    tmp = p.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(lines[-keep:]) + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return len(lines) - keep


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "snapshot":
        print(json.dumps(refresh(), ensure_ascii=False, indent=1)[:4000])
    else:
        print(json.dumps(summarize(), ensure_ascii=False, indent=1)[:4000])
