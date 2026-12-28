# -*- coding: utf-8 -*-
"""归因评测（主干二）—— 回答「各区到底有没有被用上」，而不是「服务没死」。

为什么要这个：实测 2026-12-22，端到端三道题全答对，但答案全是模型自己调工具查的
——常驻区/召回区一个字没进答案也没人知道。没有归因，灯亮着不等于开关好用。

两条轨道，一个判据表：
  offline(q)：跑一遍 build_turn（不出网）→ 期望证据有没有被**注入**（常驻/召回）+ 命中哪一区
  live(q)   ：真打 /api/agent/submit → 拿答案文本 + tools → 期望证据是否出现在答案里

归因四分法（每题只归一档，按「答案里的证据从哪来」）：
  常驻区  = 证据在答案里，且在本轮常驻块里        → 常驻区真的起作用
  召回区  = 证据在答案里，在 L3 召回里但不在常驻   → 召回链路起作用
  模型自取 = 证据在答案里，但本轮 L3 里根本没有     → 靠工具自查/参数记忆，区没功劳
  未答出  = 证据不在答案里                        → 没答对

留出原则：eval_set.jsonl 里 `insample=false` 的是调试时没用过的题；只看它们才算泛化。

用法：
  python attribution.py offline            # 只跑离线（快，秒级×题数）
  python attribution.py live --n 4         # 跑前 4 题真活（慢，30–60s/题）
  python attribution.py report             # 读最近一次报告
"""
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
EVAL = os.path.join(ROOT, "state", "context", "eval_set.jsonl")
OUT = os.path.join(ROOT, "state", "context", "attribution_report.json")
BASE = "http://127.0.0.1:8210"


def _norm(s):
    s = str(s or "").lower()
    s = s.replace("，", ",").replace("　", " ").replace("％", "%")
    return re.sub(r"[\s,]", "", s)


def load_eval(path=EVAL):
    out = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out


def _evidence_state(entry, text):
    """证据字符串是否出现在 text。返回命中的那个 evidence（没命中 None）。"""
    t = _norm(text)
    for e in entry.get("expect") or []:
        if _norm(e) and _norm(e) in t:
            return e
    return None


def offline(entry, mgr=None):
    """离线：这一题的期望证据有没有被注入（常驻 / 召回 / 都没）。"""
    import context_config as cc
    import context_manager as cm
    cfg = cc.load()
    mgr = mgr or cm.ContextManager(cfg)
    t0 = time.time()
    turn = mgr.build_turn(utext=entry["q"], sid="", readonly=False, ctx_tokens=0, log_gate=False)
    regs = (turn["resident"] or {}).get("regions") or []
    if isinstance(regs, dict):
        regs = list(regs.values())
    resident_text = "\n".join(str((b or {}).get("text") or "") for b in regs)
    l3_text = str(turn.get("l3_text") or "")
    cands = turn.get("candidates") or []
    ev_res = _evidence_state(entry, resident_text)
    ev_l3 = _evidence_state(entry, l3_text)
    ev_cand = None
    for c in cands:
        blob = "%s %s %s" % (c.get("title") or "", c.get("summary") or "", c.get("content") or "")
        hit = _evidence_state(entry, blob)
        if hit:
            ev_cand = "%s@%s" % (hit, c.get("region"))
            break
    return {
        "id": entry["id"], "q": entry["q"], "expect": entry.get("expect"),
        "expect_source": entry.get("expect_source"), "insample": bool(entry.get("insample")),
        "in_resident": bool(ev_res), "in_l3": bool(ev_l3), "in_candidate": bool(ev_cand),
        "cand_hit": ev_cand,
        "candidates_n": len(cands), "recall_regions": _region_hist(cands),
        "l3_tokens": (turn.get("ledger") or {}).get("l3_injected"),
        "build_ms": turn.get("build_ms"), "ms": round((time.time() - t0) * 1000),
        "gate_status": _gate_hist(cands),
    }


def _region_hist(cands):
    h = {}
    for c in cands:
        r = c.get("region") or "?"
        h[r] = h.get(r, 0) + 1
    return h


def _gate_hist(cands):
    h = {}
    for c in cands:
        s = str(c.get("truth_status") or "?")
        h[s] = h.get(s, 0) + 1
    return h


def _token():
    """接口鉴权令牌（config.json → auth.token）。不打印、不写进报告。"""
    try:
        c = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
        return str(((c.get("auth") or {}).get("token") or ""))
    except Exception:
        return ""


def _http(method, path, body=None, timeout=60):
    url = BASE + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method,
                                 headers={"Content-Type": "application/json",
                                          "X-WB-Token": _token()})
    op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with op.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        return {"error": "HTTP %d" % e.code, "body": e.read().decode("utf-8", "replace")[:200]}


def live(entry, timeout_s=300, sid=None):
    """真活：提交一条任务 → 等 done → 取答案与工具清单。

    ★ 每题必须新开会话：同一会话上一轮没结束会 409 E_BUSY（实测 8/10 题因此失败）。
    ★ 超时要 abort，否则那轮一直占着会话、把后面所有题都堵成 E_BUSY。
    """
    if not sid:
        r0 = _http("POST", "/api/sessions", {}) or {}
        sid = ((r0.get("session") or {}).get("id")) or ""
        if not sid:
            return {"id": entry["id"], "error": "建会话失败: %s" % str(r0)[:120],
                    "state": "session_error"}
    body = {"session_id": sid, "client_msg_id": "attr-%s-%d" % (entry["id"], int(time.time())),
            "messages": [{"role": "user", "content": entry["q"]}],
            "max_rounds": 3, "thinking": False}
    t0 = time.time()
    r = _http("POST", "/api/agent/submit", body, timeout=60)
    tid = (r or {}).get("task_id")
    if not tid:
        return {"id": entry["id"], "error": "submit 失败: %s" % str(r)[:160], "sid": sid,
                "state": "submit_error"}
    text, tools, state = "", [], "?"
    while time.time() - t0 < timeout_s:
        time.sleep(3)
        try:
            t = _http("GET", "/api/tasks/" + str(tid), timeout=30) or {}
        except Exception:
            continue
        task = t.get("task") or t
        state = task.get("state") or task.get("status") or "?"
        rf = task.get("result_full") or task.get("result") or {}
        if state in ("done", "failed", "cancelled", "error"):
            text = str(rf.get("text") or rf.get("content") or task.get("text") or "")
            tools = rf.get("tools") or task.get("tools") or []
            break
    else:
        try:
            _http("POST", "/api/tasks/%s/abort" % tid, {}, timeout=20)
        except Exception:
            pass
        state = "timeout"
    return {"id": entry["id"], "sid": sid, "task_id": tid, "state": state,
            "text": text, "tools": tools, "seconds": round(time.time() - t0, 1)}


def classify(entry, off, ans_text):
    """归因四分法。返回 (档, 命中的证据)。"""
    ev = _evidence_state(entry, ans_text)
    if not ev:
        return "未答出", None
    if off.get("in_resident"):
        return "常驻区", ev
    if off.get("in_l3"):
        return "召回区", ev
    return "模型自取", ev


def run(n=0, do_live=False, live_timeout=300, ids=None, merge=False):
    entries = load_eval()
    if ids:
        want = set(ids)
        entries = [e for e in entries if e["id"] in want]
    elif n:
        entries = entries[:n]
    rows = []
    import context_manager as cm
    import context_config as cc
    mgr = cm.ContextManager(cc.load())
    for e in entries:
        off = offline(e, mgr=mgr)
        row = {"id": e["id"], "q": e["q"], "expect": e.get("expect"),
               "expect_source": e.get("expect_source"), "insample": bool(e.get("insample")),
               "offline": off}
        if do_live:
            lv = live(e, timeout_s=live_timeout)
            ev = _evidence_state(e, lv.get("text") or "")
            bucket, _ = classify(e, off, lv.get("text") or "")
            row["live"] = {"state": lv.get("state"), "seconds": lv.get("seconds"),
                           "tools": lv.get("tools"), "answer_head": (lv.get("text") or "")[:160],
                           "answer": lv.get("text") or "",
                           "error": lv.get("error")}
            row["bucket"] = bucket
            row["answered_evidence"] = ev
        rows.append(row)
        print("· %s 离线: 常驻=%s L3=%s 候选=%s | %s" % (
            e["id"], off["in_resident"], off["in_l3"], off.get("cand_hit"),
            ("live=%s %ss" % (row.get("bucket"), row["live"]["seconds"])) if do_live else ""))
        sys.stdout.flush()

    prev = {}
    if merge and os.path.exists(OUT):
        try:
            prev = {r["id"]: r for r in (json.load(open(OUT, encoding="utf-8")).get("rows") or [])}
        except Exception:
            prev = {}
    if prev:
        for r in rows:
            prev[r["id"]] = r
        rows = [prev[k] for k in sorted(prev, key=lambda x: (len(x), x))]

    agg = {"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "n": len(rows),
           "offline_resident_hit": sum(1 for r in rows if r["offline"]["in_resident"]),
           "offline_injected": sum(1 for r in rows if r["offline"]["in_l3"]),
           "candidates_n_avg": round(sum(r["offline"]["candidates_n"] for r in rows) / max(1, len(rows)), 1),
           "build_ms_avg": round(sum(float(r["offline"].get("build_ms") or 0) for r in rows) / max(1, len(rows)), 1)}
    if do_live:
        buckets = {}
        for r in rows:
            buckets[r.get("bucket", "?")] = buckets.get(r.get("bucket", "?"), 0) + 1
        agg["buckets"] = buckets
        agg["tools_used"] = sum(1 for r in rows if (r.get("live") or {}).get("tools"))
        agg["seconds_avg"] = round(sum(float((r.get("live") or {}).get("seconds") or 0)
                                       for r in rows) / max(1, len(rows)), 1)
        he = [r for r in rows if not r.get("insample")]
        agg["heldout"] = {
            "n": len(he),
            "buckets": _count(r.get("bucket", "?") for r in he),
            "injected": sum(1 for r in he if r["offline"]["in_l3"]),
        }
    rep = {"agg": agg, "rows": rows}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=1)
    return rep


def _count(it):
    d = {}
    for x in it:
        d[x] = d.get(x, 0) + 1
    return d


def print_report(rep=None):
    if rep is None:
        rep = json.load(open(OUT, encoding="utf-8"))
    a = rep["agg"]
    print("归因评测 %s ｜ 题 %d ｜ 常驻命中 %d ｜ 被注入 %d ｜ 候选均 %.1f ｜ build %.0fms" % (
        a["at"], a["n"], a["offline_resident_hit"], a["offline_injected"],
        a["candidates_n_avg"], a["build_ms_avg"]))
    for r in rep["rows"]:
        b = r.get("bucket")
        print("  %-4s %s %s | 常驻=%s L3=%s 候选=%s%s" % (
            r["id"], ("[留出]" if not r.get("insample") else "[样本内]"),
            (b or "-"), r["offline"]["in_resident"], r["offline"]["in_l3"],
            r["offline"].get("cand_hit"),
            (" tools=%d %ss" % (len((r.get("live") or {}).get("tools") or []),
                                (r.get("live") or {}).get("seconds"))) if r.get("live") else ""))
    if a.get("buckets"):
        print("  归因分布:", json.dumps(a["buckets"], ensure_ascii=False))
    if a.get("heldout"):
        print("  留出集:", json.dumps(a["heldout"], ensure_ascii=False))


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "report"
    if cmd == "offline":
        print_report(run(0, do_live=False))
    elif cmd == "live":
        n, ids, merge, tmo = 0, None, False, 300
        for i, x in enumerate(sys.argv):
            if x == "--n" and i + 1 < len(sys.argv):
                n = int(sys.argv[i + 1])
            if x == "--ids" and i + 1 < len(sys.argv):
                ids = [s.strip() for s in sys.argv[i + 1].split(",") if s.strip()]
            if x == "--merge":
                merge = True
            if x == "--timeout" and i + 1 < len(sys.argv):
                tmo = int(sys.argv[i + 1])
        print_report(run(n, do_live=True, live_timeout=tmo, ids=ids, merge=merge))
    else:
        print_report()
