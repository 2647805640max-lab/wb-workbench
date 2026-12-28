# -*- coding: utf-8 -*-
"""端到端实测：直连 /api/agent/stream 的 Pi 任务 → 统一任务账本（source=direct）。

用法：
  python _test_task_persist_live.py send      # 发一轮小问题，验证 SSE 与账本/详情一致
  python _test_task_persist_live.py verify    # 重启 wb_api 后跑：验证任务仍在、状态/结果一致
  python _test_task_persist_live.py cleanup   # 删除本轮测试任务与会话
"""
import asyncio
import json
import sys
import time
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
BASE = "http://127.0.0.1:8210"
TOKEN = CFG["auth"]["token"]
H = {"X-WB-Token": TOKEN}
STATE = ROOT / "_taskpersist_live_last.json"
PASS = [0]
FAIL = []


def ok(cond, name, extra=""):
    if cond:
        PASS[0] += 1
        print("  [PASS] %s %s" % (name, extra))
    else:
        FAIL.append(name)
        print("  [FAIL] %s %s" % (name, extra))


async def get_json(s, path):
    async with s.get(BASE + path, headers=H, timeout=aiohttp.ClientTimeout(total=30)) as r:
        return r.status, await r.json()


async def run_stream(s, sid, prompt, timeout=300):
    types = {}
    final_text = ""
    done = None
    err = None
    body = {"messages": [{"role": "user", "content": prompt}],
            "session_id": sid, "max_rounds": 4, "temperature": 0.0}
    async with s.post(BASE + "/api/agent/stream", json=body, headers=H,
                      timeout=aiohttp.ClientTimeout(total=timeout, sock_read=timeout)) as r:
        print("  HTTP", r.status)
        buf = ""
        async for chunk in r.content.iter_any():
            buf += chunk.decode("utf-8", "replace")
            parts = buf.split("\n\n")
            buf = parts.pop()
            for part in parts:
                for line in part.split("\n"):
                    if not line.startswith("data: "):
                        continue
                    try:
                        ev = json.loads(line[6:])
                    except Exception:
                        continue
                    t = ev.get("type") or ("choice" if ev.get("choices") else "?")
                    types[t] = types.get(t, 0) + 1
                    if t == "delta":
                        final_text += ev.get("text") or ""
                    elif t == "replace":
                        final_text = ev.get("text") or ""
                    elif t == "done":
                        done = ev
                    elif t == "error":
                        err = ev
    return {"types": types, "text": final_text, "done": done, "error": err}


async def find_task(s, sid):
    code, j = await get_json(s, "/api/tasks?limit=200")
    hits = [t for t in (j.get("items") or [])
            if t.get("session_id") == sid and t.get("source") == "direct"]
    return hits[0] if hits else None


async def cmd_send():
    sid = "dsh-taskpersist-" + time.strftime("%H%M%S")
    prompt = "只回复两个字：持久"
    async with aiohttp.ClientSession() as s:
        t0 = time.time()
        res = await run_stream(s, sid, prompt)
        print("  stream %.1fs types=%s" % (time.time() - t0, res["types"]))
        ok(res["done"] is not None and res["error"] is None, "SSE 收到 done 且无 error",
           str(res["error"])[:160])
        txt = (res["text"] or "").strip()
        ok(len(txt) > 0, "SSE 有正文", repr(txt[:60]))
        item = await find_task(s, sid)
        ok(item is not None, "GET /api/tasks 能列出直连任务（source=direct）")
        if not item:
            return
        tid = item["id"]
        ok(item.get("state") == "done", "列表项 state=done", str(item.get("state")))
        ok(item.get("result", {}).get("chars") == len(txt), "列表项 chars==SSE 正文字数",
           str(item.get("result", {}).get("chars")))
        code, j = await get_json(s, "/api/tasks/%s" % tid)
        t = j.get("task") or {}
        rf = t.get("result_full") or {}
        ok(t.get("source") == "direct" and t.get("engine") == "pi", "详情 source=direct engine=pi")
        ok((rf.get("text") or "").strip() == txt, "详情 result_full.text == SSE 正文")
        dr = ((res["done"] or {}).get("reasoning") or "")
        ok((rf.get("thinking") or "") == dr, "详情 thinking == done.reasoning",
           "%d vs %d" % (len(rf.get("thinking") or ""), len(dr)))
        ok(len(t.get("timeline") or []) >= 2, "timeline >=2 条（running→done）",
           str([x.get("state") for x in t.get("timeline") or []]))
        code, jj = await get_json(s, "/api/agent/job?session_id=" + sid)
        ok(jj.get("status") == "done" and jj.get("task_id") == tid,
           "旧 /api/agent/job 兼容且带 task_id", "%s %s" % (jj.get("status"), jj.get("task_id")))
        ok(jj.get("text", "").strip() == txt, "agent/job.text 一致")
        STATE.write_text(json.dumps({"sid": sid, "tid": tid, "text": txt,
                                     "thinking_len": len(rf.get("thinking") or ""),
                                     "ts": time.time()}, ensure_ascii=False), encoding="utf-8")
        print("  SAVED", STATE.name, "sid=%s tid=%s" % (sid, tid))


async def cmd_verify():
    st = json.loads(STATE.read_text(encoding="utf-8"))
    sid, tid, text = st["sid"], st["tid"], st["text"]
    async with aiohttp.ClientSession() as s:
        code, j = await get_json(s, "/api/tasks/%s" % tid)
        ok(code == 200 and j.get("ok") is True, "重启后 GET /api/tasks/{id} 仍在")
        t = j.get("task") or {}
        rf = t.get("result_full") or {}
        ok(t.get("state") == "done", "重启后 state=done")
        ok((rf.get("text") or "").strip() == text.strip(), "重启后正文完整一致",
           "%d 字" % len(rf.get("text") or ""))
        ok(t.get("source") == "direct", "重启后 source=direct")
        code, jj = await get_json(s, "/api/agent/job?session_id=" + sid)
        ok(jj.get("status") == "done" and jj.get("task_id") == tid,
           "重启后 /api/agent/job 仍回同一条 task_id")
        ok(jj.get("text", "").strip() == text.strip(), "重启后 agent/job.text 一致")
        _, lst = await get_json(s, "/api/tasks?limit=200")
        ok(any(x.get("id") == tid for x in (lst.get("items") or [])),
           "重启后任务仍在 /api/tasks 列表")


async def cmd_cleanup():
    st = json.loads(STATE.read_text(encoding="utf-8"))
    async with aiohttp.ClientSession() as s:
        paths = ["/api/sessions/" + st["sid"]]
        for p in paths:
            async with s.delete(BASE + p, headers=H, timeout=aiohttp.ClientTimeout(total=20)) as r:
                print("  DELETE", p, r.status)
    # 任务行用 sqlite 精确按 id 删（没有公开的终态删除 API）
    import sqlite3
    db = ROOT / "state" / "tasks.db"
    c = sqlite3.connect(str(db))
    before = c.execute("SELECT COUNT(*) FROM tasks WHERE id=?", (st["tid"],)).fetchone()[0]
    c.execute("DELETE FROM tasks WHERE id=?", (st["tid"],))
    c.commit()
    after = c.execute("SELECT COUNT(*) FROM tasks WHERE id=?", (st["tid"],)).fetchone()[0]
    c.close()
    print("  task row before=%d after=%d" % (before, after))
    try:
        STATE.unlink()
    except Exception:
        pass
    ok(before == 1 and after == 0, "测试任务行已清理")


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "send"
    asyncio.run({"send": cmd_send, "verify": cmd_verify, "cleanup": cmd_cleanup}[which]())
    print("\nRESULT: %d PASS, %d FAIL%s" % (PASS[0], len(FAIL),
                                             (" -> " + ",".join(FAIL)) if FAIL else ""))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
