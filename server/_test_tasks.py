# -*- coding: utf-8 -*-
"""统一队列 tasks.py 的离线自测（不碰真服务、不碰真库）。

跑法：python _test_tasks.py
"""
import asyncio
import os
import sys
import tempfile
import time

TMP = os.path.join(tempfile.gettempdir(), "wb_tasks_test_%d.db" % int(time.time()))
os.environ["WB_TASKS_DB"] = TMP
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import tasks  # noqa: E402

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


class Host:
    def __init__(self):
        self.order = []
        self.busy = asyncio.Event()
        self._res_done = {}

    def log(self, m):
        pass

    def cors_headers(self):
        return {}

    async def ensure_workspace(self, ws, task):
        return True, ""

    async def execute(self, task, emit):
        self.order.append(task["id"])
        p = task.get("params") or {}
        if p.get("hold"):
            self.busy.set()
            await asyncio.sleep(p["hold"])
        if p.get("res_once") and not self._res_done.get(task["id"]):
            self._res_done[task["id"]] = 1
            raise RuntimeError("切换到 image 模式前需要至少 6000MB 可用内存，现在只有 5772MB")
        if p.get("fail"):
            raise RuntimeError("boom")
        emit({"type": "delta", "text": "hello"})
        await asyncio.sleep(0.02)
        return {"text": "hello"}

    def make_image_job(self, task):
        return {"id": "job-" + task["id"]}

    def direct_tasks(self):
        return []


async def main():
    tasks.init()
    host = Host()
    q = tasks.Queue(host)
    tasks.bind(q)

    # ---- 1. FIFO + 串行 ----
    print("[1] FIFO 顺序与串行")
    ids = []
    for i in range(3):
        t = q.submit("text", "chat", {"messages": [{"role": "user", "content": "q%d" % i}]},
                     title="q%d" % i)
        ids.append(t["id"])
    q.start()
    for _ in range(100):
        await asyncio.sleep(0.05)
        if all((tasks.get(i) or {}).get("state") == "done" for i in ids):
            break
    ok(host.order == ids, "按提交顺序执行", str(host.order == ids))
    ok(all(tasks.get(i)["state"] == "done" for i in ids), "三个都完成")
    ok(all(tasks.get(i)["attempts"] == 1 for i in ids), "各执行 1 次")

    # ---- 2. 失败自动重试一次 ----
    print("[2] 失败自动重试一次，仍失败则跳过")
    bad = q.submit("text", "chat", {"messages": [{"role": "user", "content": "x"}],
                                    "fail": True}, title="bad")
    after = q.submit("text", "chat", {"messages": [{"role": "user", "content": "y"}]},
                     title="after")
    for _ in range(200):
        await asyncio.sleep(0.05)
        if tasks.get(after["id"])["state"] == "done":
            break
    b = tasks.get(bad["id"])
    ok(b["state"] == "failed", "坏任务最终失败", b["state"])
    ok(b["attempts"] == 2, "一共执行 2 次（1 + 自动重试 1）", str(b["attempts"]))
    ok(any("自动重试" in (x.get("note") or "") for x in b["timeline"]), "时间线记了重试")
    ok(tasks.get(after["id"])["state"] == "done", "后面的任务没被坏任务卡住")

    # ---- 3. 等待位次 / 删除等待任务 / 执行中不可删 ----
    print("[3] 位次、删除等待任务、执行中不可删")
    host.busy.clear()
    slow = q.submit("text", "chat", {"messages": [{"role": "user", "content": "slow"}],
                                     "hold": 1.2}, title="slow")
    w1 = q.submit("image", "image", {"prompt": "a"}, title="w1")
    w2 = q.submit("image", "image", {"prompt": "b"}, title="w2")
    await asyncio.sleep(0.2)
    order = tasks.waiting_order()
    ok(tasks.public(tasks.get(w1["id"]), order=order)["position"] == 1, "w1 位次 1")
    ok(tasks.public(tasks.get(w2["id"]), order=order)["position"] == 2, "w2 位次 2")
    ok(tasks.public(tasks.get(slow["id"]), order=order)["position"] == 0, "执行中位次 0")
    t_del, err = q.remove(slow["id"])
    ok(err is not None and err[0] == "E_RUNNING", "执行中不能删", str(err))
    t_del, err = q.remove(w1["id"])
    ok(err is None and t_del["state"] == "cancelled", "等待任务可删")
    ok(tasks.public(tasks.get(w2["id"]))["position"] == 1, "删掉后位次前移")
    for _ in range(200):
        await asyncio.sleep(0.05)
        if tasks.get(w2["id"])["state"] == "done" and tasks.get(slow["id"])["state"] == "done":
            break
    ok(tasks.get(slow["id"])["state"] == "done", "慢任务完成")
    ok(tasks.get(w2["id"])["state"] == "done", "w2 接着跑完")

    # ---- 4. 停止执行中的任务（卡死自救）----
    print("[4] 停止执行中的任务")
    host.busy.clear()
    stuck = q.submit("text", "chat", {"messages": [{"role": "user", "content": "stuck"}],
                                      "hold": 5}, title="stuck")
    await asyncio.sleep(0.3)
    t_ab, err = q.abort(stuck["id"])
    ok(err is None, "abort 受理", str(err))
    for _ in range(100):
        await asyncio.sleep(0.05)
        if tasks.get(stuck["id"])["state"] in ("cancelled", "done", "failed"):
            break
    ok(tasks.get(stuck["id"])["state"] == "cancelled", "任务被停止",
       tasks.get(stuck["id"])["state"])

    # ---- 5. 幂等键 ----
    print("[5] 幂等键去重")
    q.submit("text", "chat", {"messages": [{"role": "user", "content": "i"}]},
             idem_key="k1", title="idem")
    again = tasks.find_idem("k1")
    ok(again is not None and again["title"] == "idem", "按幂等键查得到")

    # ---- 6. 计数 ----
    print("[6] 计数")
    c = tasks.counts()
    ok(c["all"] >= 6 and c["done"] >= 4, "计数正确", str(c))

    # ---- 7. 资源不足 → 回到等待，不消耗那一次自动重试 ----
    print("[7] 资源不足回到等待（不消耗重试名额）")
    tasks.RESOURCE_WAIT_SEC = 0.2
    res = q.submit("image", "image", {"prompt": "x", "res_once": True}, title="res")
    for _ in range(200):
        await asyncio.sleep(0.05)
        if tasks.get(res["id"])["state"] in ("done", "failed"):
            break
    rt = tasks.get(res["id"])
    ok(rt["state"] == "done", "资源恢复后完成", rt["state"])
    ok(rt["attempts"] == 1, "只算 1 次执行（资源等待不算失败重试）", str(rt["attempts"]))
    ok(any("资源不足" in (x.get("note") or "") for x in rt["timeline"]), "时间线记了资源等待")
    tasks.RESOURCE_WAIT_SEC = 25

    await q.stop()
    print("")
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    try:
        os.remove(TMP)
    except Exception:
        pass
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(asyncio.get_event_loop().run_until_complete(main()))
