# -*- coding: utf-8 -*-
"""统一队列的**真机联调**（打的是正在跑的 wb_api，不是离线桩）。

跑法：python _test_tasks_live.py [chat|agent|image|all]
"""
import asyncio
import json
import sys
import time

import aiohttp

BASE = "http://127.0.0.1:8210"
TOKEN = "TEST_TOKEN_PLACEHOLDER"
H = {"X-WB-Token": TOKEN}
PASS = 0
FAIL = 0


def ok(cond, name, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS %s %s" % (name, extra))
    else:
        FAIL += 1
        print("  FAIL %s %s" % (name, extra))


async def post(s, path, body):
    async with s.post(BASE + path, json=body, headers=H,
                      timeout=aiohttp.ClientTimeout(total=60)) as r:
        return r.status, await r.json()


async def get(s, path):
    async with s.get(BASE + path, headers=H, timeout=aiohttp.ClientTimeout(total=30)) as r:
        return r.status, await r.json()


async def wait_done(s, tid, timeout=900, label=""):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, j = await get(s, "/api/tasks/%s" % tid)
        t = j.get("task") or {}
        if t.get("state") in ("done", "failed", "cancelled"):
            return t
        await asyncio.sleep(2)
    print("  !! 等待超时 %s" % label)
    return None


async def stream(s, tid, max_events=40):
    """读 SSE，打印前若干条事件，返回事件类型计数。"""
    kinds = {}
    got_snapshot = False
    got_end = False
    async with s.get(BASE + "/api/tasks/%s/stream" % tid, headers=H,
                     timeout=aiohttp.ClientTimeout(total=900)) as r:
        buf = ""
        async for chunk in r.content.iter_any():
            buf += chunk.decode("utf-8", "ignore")
            lines = buf.split("\n")
            buf = lines[-1]
            for line in lines[:-1]:
                line = line.strip()
                if not line.startswith("data: "):
                    continue
                try:
                    ev = json.loads(line[6:])
                except Exception:
                    continue
                k = ev.get("type")
                kinds[k] = kinds.get(k, 0) + 1
                if k == "snapshot":
                    got_snapshot = True
                if k == "__end__":
                    got_end = True
                if sum(kinds.values()) <= max_events:
                    txt = json.dumps(ev, ensure_ascii=False)
                    print("    ev %s" % txt[:180])
            if got_end:
                break
    return kinds, got_snapshot, got_end


async def main():
    which = (sys.argv[1] if len(sys.argv) > 1 else "all")
    async with aiohttp.ClientSession() as s:
        if which in ("chat", "all"):
            print("[chat] 文本任务（对话引擎）")
            st, j = await post(s, "/api/tasks", {
                "kind": "text", "engine": "chat",
                "params": {"messages": [{"role": "user", "content": "只回答一个数字：1+1=?"}],
                           "max_tokens": 64, "temperature": 0.2}})
            ok(st == 202 and j.get("ok"), "提交返回 202", str(st))
            tid = j["task"]["id"]
            kinds, snap, end = await stream(s, tid)
            ok(snap, "流里有 snapshot")
            ok(end, "流以 __end__ 收尾")
            ok(kinds.get("delta", 0) > 0, "有逐字 delta", str(kinds))
            t = await wait_done(s, tid, 120, "chat")
            ok(t and t["state"] == "done", "任务完成", t and t["state"])
            ok(t and t["attempts"] == 1, "执行 1 次")
            ok(t and (t.get("result") or {}).get("chars", 0) > 0, "有结果文本",
               str((t or {}).get("result")))
            print("    timeline=%s" % json.dumps((t or {}).get("timeline"), ensure_ascii=False)[:300])

        if which in ("agent", "all"):
            print("[agent] 文本任务（执行引擎，带工具）")
            st, j = await post(s, "/api/tasks", {
                "kind": "text", "engine": "agent",
                "params": {"messages": [{"role": "user", "content": "现在几点？用一句话回答"}],
                           "max_rounds": 2}})
            ok(st == 202, "提交返回 202", str(st))
            tid = j["task"]["id"]
            t = await wait_done(s, tid, 300, "agent")
            ok(t and t["state"] == "done", "任务完成", t and t["state"])
            if t:
                print("    result=%s" % json.dumps(t.get("result"), ensure_ascii=False)[:300])
                print("    timeline=%s" % json.dumps(t.get("timeline"), ensure_ascii=False)[:300])

        if which in ("image", "all"):
            print("[image] 图像任务（会切引擎，耐心等）")
            st, j = await post(s, "/api/tasks", {
                "kind": "image",
                "params": {"prompt": "a single red apple on a white table, product photo",
                           "width": 512, "height": 512, "steps": 6, "n": 2}})
            ok(st == 202, "提交返回 202", str(st))
            tasks = j.get("tasks") or [j.get("task")]
            ok(len(tasks) == 2, "n=2 拆成 2 个任务", str(len(tasks)))
            ids = [x["id"] for x in tasks]
            # 第二个还在等 → 查位次，再删掉一个等待任务验证「等待可删」
            await asyncio.sleep(1)
            _, lst = await get(s, "/api/tasks?state=active")
            pos = {x["id"]: x.get("position") for x in lst.get("items", [])}
            print("    位次=%s" % json.dumps(pos, ensure_ascii=False))
            ok(pos.get(ids[1]) == 1, "第二个任务位次 1", str(pos.get(ids[1])))
            t1 = await wait_done(s, ids[0], 900, "image#1")
            ok(t1 and t1["state"] == "done", "第一张完成", t1 and t1["state"])
            if t1:
                ok((t1.get("result") or {}).get("image_url"), "有图片地址",
                   str(t1.get("result")))
                print("    timeline=%s" % json.dumps(t1.get("timeline"), ensure_ascii=False)[:400])
            t2 = await wait_done(s, ids[1], 900, "image#2")
            ok(t2 and t2["state"] == "done", "第二张完成", t2 and t2["state"])

            print("[image] 等待任务可删 / 执行中不可删")
            st, j = await post(s, "/api/tasks", {
                "kind": "image",
                "params": {"prompt": "a blue cup, product photo", "width": 512,
                           "height": 512, "steps": 6, "n": 2}})
            ids = [x["id"] for x in (j.get("tasks") or [])]
            await asyncio.sleep(1.5)
            _, d1 = await get(s, "/api/tasks/%s" % ids[0])
            st1 = d1["task"]["state"]
            async with s.delete(BASE + "/api/tasks/%s" % ids[1], headers=H,
                                timeout=aiohttp.ClientTimeout(total=20)) as rr:
                dj = await rr.json()
            ok(dj.get("ok") and dj["task"]["state"] == "cancelled", "等待任务删除成功",
               json.dumps(dj, ensure_ascii=False)[:160])
            if st1 == "running":
                async with s.delete(BASE + "/api/tasks/%s" % ids[0], headers=H,
                                    timeout=aiohttp.ClientTimeout(total=20)) as rr:
                    rj = await rr.json()
                ok((not rj.get("ok")) and rj.get("error") == "E_RUNNING",
                   "执行中任务删不掉", json.dumps(rj, ensure_ascii=False)[:160])
            t = await wait_done(s, ids[0], 900, "image#3")
            ok(t and t["state"] == "done", "留下的那张完成", t and t["state"])

        _, c = await get(s, "/api/tasks?limit=3")
        print("counts=%s" % json.dumps(c.get("counts"), ensure_ascii=False))
    print("")
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(asyncio.get_event_loop().run_until_complete(main()))
