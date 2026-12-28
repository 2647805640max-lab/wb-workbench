# -*- coding: utf-8 -*-
"""Agent 运行日志（JSONL）—— **日后改进的唯一数据源**。

为什么必须留（2026-12-02 用户要求）：
  编排层的每一次改动都是「拿真实日志驱动的」（上一轮的 13 次 search_notes、
  8 次连续 web_search 都是从日志里挖出来的）。没有日志，下一轮就只能靠猜。

设计原则：**每条记录都能直接当回归样本**。
  · 能算出「工具选对没有」   → tool_calls[].name + args
  · 能算出「答案有没有据」   → grounding（答案里的数字在不在工具返回里）
  · 能算出「上下文花了多少」 → context.final_tokens / budget / schema_tokens
  · 能看出「闸门拦没拦」     → gates[]
  · 能看出「压缩触发没有」   → compaction[]
  · 能复现                 → question + model + 参数

存放：<WB_ROOT>\\state\\agent_logs\\agent-YYYYMMDD.jsonl（**只追加**）
日志写失败**绝不能影响对话** → 所有写操作都包在 try 里。
"""
import hashlib
import json
import os
import time
import uuid
from collections import Counter
from pathlib import Path

LOG_DIR = Path(r"<WB_ROOT>\state\agent_logs")
MAX_ANSWER_CHARS = 6000      # 答案最多留 6000 字（再长对复盘没用）
MAX_ARGS_CHARS = 300
MAX_TOOL_TEXT_CHARS = 1200   # ★ 2026-12-02 评审 C-D6：工具返回正文必须留一份，
#   否则日志**没法复核「答案里的数字到底在不在工具返回里」** ——
#   之前只有 name/ok/ms/chars，声称「每条记录都能当回归样本」是站不住的。
MAX_TOOLS_PER_TURN = 12


def log_path(day=None):
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    d = day or time.strftime("%Y%m%d")
    return LOG_DIR / ("agent-%s.jsonl" % d)


def write(record):
    """追加一条记录。返回是否写成功；**永不抛异常**。"""
    try:
        rec = dict(record or {})
        rec.setdefault("ts", time.strftime("%Y-%m-%d %H:%M:%S"))
        rec.setdefault("turn_id", uuid.uuid4().hex[:12])
        rec.setdefault("pid", os.getpid())
        ans = rec.get("answer")
        if isinstance(ans, str) and len(ans) > MAX_ANSWER_CHARS:
            rec["answer"] = ans[:MAX_ANSWER_CHARS]
            rec["answer_truncated"] = True
        # ★ 评审 C-D6：工具返回正文截断留一份（可重放、可复核有据性）
        trs = rec.get("tool_results") or []
        for t in trs:
            txt = t.pop("text", None)
            if isinstance(txt, str) and txt:
                t["text"] = txt[:MAX_TOOL_TEXT_CHARS]
                t["text_chars"] = len(txt)
                t["text_truncated"] = len(txt) > MAX_TOOL_TEXT_CHARS
        if len(trs) > MAX_TOOLS_PER_TURN:
            rec["tool_results"] = trs[:MAX_TOOLS_PER_TURN]
            rec["tool_results_omitted"] = len(trs) - MAX_TOOLS_PER_TURN
        # ★ 评审 C-D6：session_id 缺失 = 异常样本（说明这轮不是从 App 来的）
        rec["no_session"] = not bool(rec.get("session_id"))
        with log_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def write_map(**kv):
    """任务 ↔ 会话 的映射记录（只追加，永不抛异常）。

    为什么单独一个文件：agent_log 的 agent-*.jsonl 是「一轮对话一条」，
    里面有 session_id 但没有 task_id；而 wb_api 的队列知道 task_id 不知道工具细节。
    两边靠这个映射表对上，才能回答「这个任务到底调了什么工具、动了哪些文件」。
    """
    try:
        rec = dict(kv or {})
        rec.setdefault("ts", time.strftime("%Y-%m-%d %H:%M:%S"))
        rec.setdefault("ts_epoch", time.time())
        with taskmap_path().open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


def taskmap_path(when=None):
    return LOG_DIR / ("taskmap-%s.jsonl" % time.strftime("%Y%m%d", time.localtime(when)))


def read_map(task_id, days=7):
    out = []
    if not LOG_DIR.exists():
        return out
    for p in sorted(LOG_DIR.glob("taskmap-*.jsonl"))[-max(1, int(days or 1)):]:
        try:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if rec.get("task_id") == task_id:
                        out.append(rec)
        except Exception:
            continue
    return out


def _epoch_of(rec):
    e = rec.get("ts_epoch")
    if isinstance(e, (int, float)):
        return float(e)
    try:
        return time.mktime(time.strptime(str(rec.get("ts")), "%Y-%m-%d %H:%M:%S"))
    except Exception:
        return None


def task_trace(task_id, session_id="", t0=None, t1=None, days=7):
    """把一个任务的全链路摊开：映射事件 + 每一轮的模型/工具/耗时/结果。

    匹配优先级：
      1) 记录里带 task_id（本轮改造后新产生的日志）；
      2) 老记录没 task_id，就用 session_id + 任务时间窗兜底（避免历史记录查不到）。
    """
    maps = read_map(task_id, days)
    recs_all = read_all(days)
    recs = [r for r in recs_all if r.get("task_id") == task_id]
    matched_by = "task_id" if recs else ""
    if not recs and session_id:
        lo = (float(t0) - 120) if t0 else 0.0
        hi = (float(t1) + 300) if t1 else (time.time() + 60)
        for r in recs_all:
            if str(r.get("session_id") or "") != str(session_id):
                continue
            e = _epoch_of(r)
            if e is None or not (lo <= e <= hi):
                continue
            recs.append(r)
        if recs:
            matched_by = "session_id+时间窗"

    turns = []
    n_calls = n_fail = 0
    total_s = 0.0
    for r in recs:
        tc = r.get("tool_calls") or []
        tr = r.get("tool_results") or []
        n_calls += len(tc)
        n_fail += sum(1 for x in tr if x.get("ok") is False)
        try:
            total_s += float(r.get("seconds") or 0)
        except Exception:
            pass
        turns.append({
            "ts": r.get("ts"),
            "seconds": r.get("seconds"),
            "model": r.get("model"),
            "engine": r.get("engine") or "",
            "question": (r.get("question") or "")[:200],
            "answer_chars": r.get("answer_chars"),
            "tool_calls": [{"name": x.get("name"), "args": x.get("args")} for x in tc],
            "tool_results": [{"name": x.get("name"), "ok": x.get("ok"),
                              "ms": x.get("ms"), "chars": x.get("chars")} for x in tr],
            "gates": r.get("gates") or [],
            "error": r.get("error") or "",
        })

    summary = {
        "task_id": task_id,
        "session_id": session_id,
        "events": len(maps),
        "turns": len(turns),
        "tool_calls": n_calls,
        "tool_failures": n_fail,
        "model_seconds": round(total_s, 1),
        "matched_by": matched_by,
        "engines": sorted({(m.get("engine") or "?") for m in maps} | {t["engine"] for t in turns if t["engine"]}),
    }
    return {"summary": summary, "events": maps, "turns": turns}


def read_all(days=7):
    """读最近 N 天的日志记录。"""
    out = []
    if not LOG_DIR.exists():
        return out
    files = sorted(LOG_DIR.glob("agent-*.jsonl"))[-max(1, int(days or 1)):]
    for p in files:
        try:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        out.append(json.loads(line))
                    except Exception:
                        continue
        except Exception:
            continue
    return out


def report(days=7):
    """把日志汇总成「改进用的事实表」。返回 dict。"""
    recs = read_all(days)
    tools = Counter()
    calls = Counter()
    rounds = []
    ctx = []
    ungrounded_turns = 0
    gate_hits = Counter()
    compactions = 0
    junk = 0
    errors = 0
    seconds = []
    for r in recs:
        for tc in (r.get("tool_calls") or []):
            calls[tc.get("name")] += 1
        for tr in (r.get("tool_results") or []):
            tools[tr.get("name")] += 1
        d = r.get("done") or {}
        if d.get("rounds"):
            rounds.append(int(d["rounds"]))
        if d.get("context_tokens"):
            ctx.append(int(d["context_tokens"]))
        if d.get("ungrounded"):
            ungrounded_turns += 1
        for g in (r.get("gates") or []):
            gate_hits[g.get("reason") or "?"] += 1
        compactions += len(r.get("compaction") or [])
        if d.get("junk"):
            junk += 1
        if r.get("error"):
            errors += 1
        if r.get("seconds"):
            seconds.append(float(r["seconds"]))

    def avg(xs):
        return round(sum(xs) / float(len(xs)), 1) if xs else 0

    return {
        "log_dir": str(LOG_DIR),
        "files": len(list(LOG_DIR.glob("agent-*.jsonl"))) if LOG_DIR.exists() else 0,
        "turns": len(recs),
        "tool_calls": dict(calls.most_common()),
        "tool_results": dict(tools.most_common()),
        "avg_rounds": avg(rounds),
        "avg_context_tokens": avg(ctx),
        "max_context_tokens": max(ctx) if ctx else 0,
        "avg_seconds": avg(seconds),
        "ungrounded_turns": ungrounded_turns,
        "ungrounded_rate": round(ungrounded_turns / float(len(recs)), 3) if recs else 0,
        "gate_hits": dict(gate_hits.most_common()),
        "compactions": compactions,
        "junk_answers": junk,
        "errors": errors,
    }


def export_cases(out_path, days=7, only_ungrounded=False):
    """导出「可复现回归样本」：问题 + 工具轨迹 + 答案 + 有据与否。

    日志留着是为了改进；导出成样本是为了**能当回归跑**（每条都能重放）。
    """
    recs = read_all(days)
    cases = []
    for r in recs:
        d = r.get("done") or {}
        ungrounded = d.get("ungrounded") or []
        if only_ungrounded and not ungrounded:
            continue
        cases.append({
            "turn_id": r.get("turn_id"),
            "ts": r.get("ts"),
            "question": r.get("question"),
            "tool_calls": [{"name": c.get("name"), "args": c.get("args")}
                           for c in (r.get("tool_calls") or [])],
            "answer": (r.get("answer") or "")[:1200],
            "rounds": d.get("rounds"),
            "context_tokens": d.get("context_tokens"),
            "ungrounded": ungrounded,
            "gates": [g.get("reason") for g in (r.get("gates") or [])],
        })
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as f:
        for c in cases:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    digest = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return {"path": str(p), "cases": len(cases), "sha256_16": digest}


if __name__ == "__main__":
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "report":
        print(json.dumps(report(), ensure_ascii=False, indent=2))
    elif cmd == "export":
        out = sys.argv[2] if len(sys.argv) > 2 else r"<WB_ROOT>\state\agent_logs\cases.jsonl"
        only = "--ungrounded" in sys.argv
        print(json.dumps(export_cases(out, only_ungrounded=only), ensure_ascii=False))
