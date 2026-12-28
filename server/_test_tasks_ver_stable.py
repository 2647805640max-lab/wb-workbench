# -*- coding: utf-8 -*-
"""审查回归：tasks ver 不应被 eta_sec（按 now 每秒衰减）带着抖 → 有 waiting/running 时也能命中 notModified。"""
import asyncio, json, sys, time
sys.path.insert(0, r"<WB_ROOT>")
import tasks, eta

class Req:
    def __init__(self, q): self.query = q

fake = {"id": "t-fake-eta", "kind": "text", "engine": "pi", "workspace": "chat", "state": "waiting",
        "phase": "排队中", "title": "fake waiting", "attempts": 0, "error": "", "session_id": "s",
        "job_id": "", "source": "queue", "created": time.time(), "started": None, "finished": None}
orig_listing = tasks.listing
orig_fq = eta.for_queue
n = [100]

def listing(state, limit):
    return [fake]

def fq(now=None, refresh=False):
    n[0] += 17          # 每次请求 eta 都变（模拟 running 任务的 ETA 秒级衰减）
    return ({"t-fake-eta": {"eta_sec": n[0], "eta_min": 1.0, "ahead": 0}},
            {"waiting": 1, "running": "", "eta_sec": n[0], "eta_min": 1.0})

tasks.listing = listing
eta.for_queue = fq
try:
    r1 = asyncio.run(tasks.h_list(Req({"limit": "5"})))
    b1 = json.loads(r1.body)
    r2 = asyncio.run(tasks.h_list(Req({"limit": "5"})))
    b2 = json.loads(r2.body)
    print("full ver1", b1.get("ver"), "ver2", b2.get("ver"), "same", b1.get("ver") == b2.get("ver"),
          "eta1", b1["items"][0].get("eta_sec") if b1.get("items") else None, "eta2", b2["items"][0].get("eta_sec") if b2.get("items") else None)
    r3 = asyncio.run(tasks.h_list(Req({"limit": "5", "ver": b1.get("ver")})))
    b3 = json.loads(r3.body)
    print("with ver1 ->", json.dumps(b3, ensure_ascii=False)[:140], "bytes", len(r3.body))
    ok = b1.get("ver") == b2.get("ver") and b3.get("notModified") is True and len(r3.body) < 300
    print("PASS" if ok else "FAIL")
    sys.exit(0 if ok else 1)
finally:
    tasks.listing = orig_listing
    eta.for_queue = orig_fq
