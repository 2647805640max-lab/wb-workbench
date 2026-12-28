# -*- coding: utf-8 -*-
"""中断恢复实测：直连 Pi 任务跑到一半杀 wb_api → 重启后账本应 retained 为 interrupted。

用法：
  python _test_task_persist_interrupt.py start   # 发起长任务，等到有思考/正文后断开连接并退出
  （然后外部：停 wb_api → 启动 wb_api）
  python _test_task_persist_interrupt.py verify  # 重启后核对
  python _test_task_persist_interrupt.py cleanup
"""
import asyncio
import json
import sqlite3
import sys
import time
from pathlib import Path

import aiohttp

ROOT = Path(__file__).resolve().parent
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
BASE = "http://127.0.0.1:8210"
H = {"X-WB-Token": CFG["auth"]["token"]}
STATE = ROOT / "_taskpersist_interrupt_last.json"
PASS, FAIL = [0], []


def ok(cond, name, extra=""):
    if cond:
        PASS[0] += 1
        print("  [PASS] %s %s" % (name, extra))
    else:
        FAIL.append(name)
        print("  [FAIL] %s %s" % (name, extra))


async def cmd_start():
    sid = "dsh-taskpersist-int-" + time.strftime("%H%M%S")
    prompt = ("请写一篇不少于 800 字的中文短文，主题是：任务持久化的意义。"
              "不要调用任何工具，直接写正文。")
    types = {}
    think = 0
    text = ""
    got = 0
    body = {"messages": [{"role": "user", "content": prompt}], "session_id": sid,
            "max_rounds": 4, "temperature": 0.0}
    async with aiohttp.ClientSession() as s:
        async with s.post(BASE + "/api/agent/stream", json=body, headers=H,
                          timeout=aiohttp.ClientTimeout(total=120, sock_read=120)) as r:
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
                        t = ev.get("type")
                        types[t] = types.get(t, 0) + 1
                        if t == "thinking":
                            think += len(ev.get("text") or "")
                            got += 1
                        elif t == "delta":
                            text += ev.get("text") or ""
                            got += 1
                        elif t == "done":
                            print("  (task finished before kill; retry timing)")
                if got >= 5 or len(text) >= 10:
                    break
    STATE.write_text(json.dumps({"sid": sid, "think": think, "text": text,
                                 "types": types, "ts": time.time()},
                                ensure_ascii=False), encoding="utf-8")
    print("  READY sid=%s partial_thinking=%d partial_text=%d types=%s"
          % (sid, think, len(text), types))
    print("  NOW KILL+restart wb_api, then run verify.")


async def cmd_verify():
    st = json.loads(STATE.read_text(encoding="utf-8"))
    sid = st["sid"]
    async with aiohttp.ClientSession() as s:
        async with s.get(BASE + "/api/tasks?limit=200", headers=H,
                         timeout=aiohttp.ClientTimeout(total=30)) as r:
            j = await r.json()
        hits = [t for t in (j.get("items") or []) if t.get("session_id") == sid]
        ok(len(hits) >= 1, "重启后 /api/tasks 有这条直连任务", str(len(hits)))
        if not hits:
            return
        item = hits[0]
        tid = item["id"]
        async with s.get(BASE + "/api/tasks/" + tid, headers=H,
                         timeout=aiohttp.ClientTimeout(total=30)) as r:
            t = (await r.json()).get("task") or {}
        rf = t.get("result_full") or {}
        ok(t.get("source") == "direct", "source=direct")
        ok(t.get("state") == "failed", "中断后 state 不是假 running", str(t.get("state")))
        ok(bool(rf.get("interrupted")) is True, "result_full.interrupted=true")
        ok(("重启" in (t.get("error") or "")) or ("中断" in (t.get("error") or "")),
           "error 写明重启中断", (t.get("error") or "")[:80])
        ok(len(rf.get("thinking") or "") > 0 or len(rf.get("text") or "") > 0,
           "已持久化部分产出（thinking/text）",
           "think=%d text=%d" % (len(rf.get("thinking") or ""), len(rf.get("text") or "")))
        ok(any(x.get("state") == "failed" for x in (t.get("timeline") or [])),
           "timeline 含 failed", str([x.get("state") for x in t.get("timeline") or []]))
        async with s.get(BASE + "/api/agent/job?session_id=" + sid, headers=H,
                         timeout=aiohttp.ClientTimeout(total=30)) as r:
            jj = await r.json()
        ok(jj.get("status") == "interrupted", "旧 agent/job 报 interrupted", str(jj.get("status")))
        ok(jj.get("task_id") == tid, "agent/job 带同一 task_id")
        ok((jj.get("thinking") or "") == (rf.get("thinking") or "")
           or (jj.get("text") or "") == (rf.get("text") or ""),
           "agent/job 与账本的已保存内容一致")
        STATE.write_text(json.dumps(dict(st, tid=tid), ensure_ascii=False), encoding="utf-8")


async def cmd_cleanup():
    st = json.loads(STATE.read_text(encoding="utf-8"))
    tid = st.get("tid")
    async with aiohttp.ClientSession() as s:
        async with s.delete(BASE + "/api/sessions/" + st["sid"], headers=H,
                            timeout=aiohttp.ClientTimeout(total=20)) as r:
            print("  DELETE session ->", r.status)
    if tid:
        db = ROOT / "state" / "tasks.db"
        c = sqlite3.connect(str(db))
        c.execute("DELETE FROM tasks WHERE id=?", (tid,))
        c.commit()
        print("  task rows left:", c.execute("SELECT COUNT(*) FROM tasks WHERE id=?", (tid,)).fetchone()[0])
        c.close()
    try:
        STATE.unlink()
    except Exception:
        pass


def main():
    which = sys.argv[1] if len(sys.argv) > 1 else "start"
    asyncio.run({"start": cmd_start, "verify": cmd_verify, "cleanup": cmd_cleanup}[which]())
    print("\nRESULT: %d PASS, %d FAIL%s" % (PASS[0], len(FAIL),
                                             (" -> " + ",".join(FAIL)) if FAIL else ""))
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
