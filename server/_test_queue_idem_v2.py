# -*- coding: utf-8 -*-
"""_test_queue_idem_v2.py — /api/tasks 的持久幂等（离线、临时 DB、不起 worker）

覆盖 S1-0 的队列路径：
  Q1 text 同 key 同 body → 202 后重放 200 dedup；仅 1 task、1 idem 映射
  Q2 同 key 改 messages → 409 E_IDEM_CONFLICT；无新 task
  Q3 20 并发（线程）同 key 同 body → 1 created + 19 hit，仅 1 行
  Q4 task 变 failed 后重放 → 仍回旧 task，不重建
  Q5 映射过期 → 允许重建（新 task id、映射指向新 task）
  Q6 批量 image n=2 同 key：首批 2 task（各带 job_id）；重放 200 返回同 2 个 task id
  Q7 批量 image 改 prompt → 409；无新 task；无 idem 的 image 仍照旧建 2 个
  Q8 映射 TTL ≥24h
"""
import asyncio
import concurrent.futures
import json
import os
import sys
import tempfile
import threading
import time

TMP = os.path.join(tempfile.gettempdir(), "wb_qidem_test_%d.db" % time.time_ns())
os.environ["WB_TASKS_DB"] = TMP
ROOT = r"<WB_ROOT>"
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
import tasks  # noqa: E402
import sqlite3  # noqa: E402

N = FAIL = 0


def check(name, ok, detail=""):
    global N, FAIL
    N += 1
    if not ok:
        FAIL += 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail)[:260] if detail != "" else ""))
    return bool(ok)


class Host:
    def log(self, m): pass
    def cors_headers(self): return {}
    async def execute(self, task, emit): return {"text": "x"}
    def make_image_job(self, task): return {"id": "job-" + task["id"]}
    def direct_tasks(self): return []
    def normalize_image(self, body):
        # 2026-12-30：/api/tasks kind=image 现在先过宿主 normalize_image（MA-01）。
        # 本套件只测幂等/入队，给一个等价的最小归一桩。
        p = dict(body or {})
        p.setdefault("engine", "moss")
        p["kind"] = "video" if p.get("engine") == "h3" else "image"
        p.setdefault("negative", "")
        p.setdefault("width", 1024)
        p.setdefault("height", 1024)
        p.setdefault("steps", 4)
        p.setdefault("cfg", 1.0)
        p.setdefault("draft", False)
        p.setdefault("model", "MOSS")
        p.setdefault("loras", None)
        p.setdefault("ref_ids", [])
        p.setdefault("ref_paths", [])
        p.setdefault("ref_count", 0)
        return p


class Req:
    def __init__(self, body, headers=None):
        self._body = body
        self.headers = headers or {}

    async def json(self):
        return json.loads(json.dumps(self._body))


def submit(body, headers=None):
    r = asyncio.run(tasks.h_submit(Req(body, headers)))
    try:
        data = json.loads(r.text)
    except Exception:
        data = {"raw": str(getattr(r, "text", ""))[:100]}
    return r.status, data


def body_text(session, content, key=None, engine="chat"):
    b = {"kind": "text", "engine": engine, "session_id": session,
         "params": {"messages": [{"role": "user", "content": content}]}}
    if key is not None:
        b["idem_key"] = key
    return b


def body_img(prompt, n=2, key=None):
    b = {"kind": "image", "params": {"prompt": prompt, "n": n}}
    if key is not None:
        b["idem_key"] = key
    return b


def rows_for_session(sid):
    c = sqlite3.connect(TMP); c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute("SELECT * FROM tasks WHERE session_id=? ORDER BY created", (sid,))]
    finally:
        c.close()


def main():
    tasks.init()
    tasks.bind(tasks.Queue(Host()))
    # ---- Q1/Q2 text ----
    sid = "qidem-sess"
    b = body_text(sid, "Q1 hello", key="qkey-1")
    st, d1 = submit(b)
    check("Q1a 首次 text submit → 202 + task_id", st == 202 and bool(d1.get("task", {}).get("id")), (st, d1.get("task", {}).get("id")))
    tid = d1.get("task", {}).get("id")
    st, d2 = submit(b)
    check("Q1b 同 key 同 body 重放 → 200 dedup/idempotent，同 task_id",
          st == 200 and d2.get("dedup") is True and d2.get("idempotent") is True
          and d2.get("task", {}).get("id") == tid, (st, {k: d2.get(k) for k in ("dedup", "idempotent")}))
    rr = rows_for_session(sid)
    check("Q1c 只有 1 个 task 行", len(rr) == 1 and rr[0]["state"] == "waiting",
          [(r["id"], r["state"]) for r in rr])
    c = sqlite3.connect(TMP)
    nmap = c.execute("SELECT COUNT(*) FROM idem_keys WHERE key='qkey-1'").fetchone()[0]
    ttl = c.execute("SELECT expires-created FROM idem_keys WHERE key='qkey-1'").fetchone()[0]
    c.close()
    check("Q1d 映射只有 1 行、TTL=24h", nmap == 1 and abs(ttl - 86400) < 2, (nmap, ttl))

    st, d3 = submit(body_text(sid, "Q2 changed content", key="qkey-1"))
    check("Q2 同 key 不同内容 → 409 E_IDEM_CONFLICT，不新建",
          st == 409 and d3.get("error") == "E_IDEM_CONFLICT" and len(rows_for_session(sid)) == 1,
          (st, d3.get("error"), len(rows_for_session(sid))))

    # ---- Q3 20 并发线程同 key ----
    b3 = body_text("qidem-conc", "Q3 concurrent", key="qkey-conc")
    barrier = threading.Barrier(20)

    def one(_):
        barrier.wait(timeout=20)
        return submit(b3)

    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        outs = list(ex.map(one, range(20)))
    ids = {d.get("task", {}).get("id") for _s, d in outs}
    ncreated = sum(1 for s, _d in outs if s == 202)
    nhit = sum(1 for s, _d in outs if s == 200 and _d.get("dedup"))
    check("Q3a 20 并发同 key → 同 task_id，1 个 202 created、19 个 200 hit",
          len(ids) == 1 and ncreated == 1 and nhit == 19 and all(s in (200, 202) for s, _d in outs),
          {"ids": len(ids), "created": ncreated, "hit": nhit})
    check("Q3b tasks 行=1、idem_keys 行=1",
          len(rows_for_session("qidem-conc")) == 1,
          {"tasks": len(rows_for_session("qidem-conc"))})
    c = sqlite3.connect(TMP)
    nm = c.execute("SELECT COUNT(*) FROM idem_keys WHERE key='qkey-conc'").fetchone()[0]
    c.close()
    check("Q3c 并发后映射 1 行", nm == 1, nm)

    # ---- Q4 failed 后重放 ----
    c = sqlite3.connect(TMP)
    c.execute("UPDATE tasks SET state='failed', error='boom', finished=? WHERE id=?", (time.time(), tid)); c.commit(); c.close()
    st, d4 = submit(b)
    check("Q4 原任务 failed 后同 key 重放仍回旧 task、不新建",
          st == 200 and d4.get("task", {}).get("id") == tid and len(rows_for_session(sid)) == 1,
          (st, d4.get("task", {}).get("id"), d4.get("task", {}).get("state")))

    # ---- Q5 过期可重建 ----
    c = sqlite3.connect(TMP); c.execute("UPDATE idem_keys SET expires=0 WHERE key='qkey-1'"); c.commit(); c.close()
    st, d5 = submit(b)
    newt = d5.get("task", {}).get("id")
    check("Q5 映射过期后同 key 可建新 task（id 变化）",
          st == 202 and newt and newt != tid and len(rows_for_session(sid)) == 2,
          (st, newt, tid, len(rows_for_session(sid))))

    # ---- Q6/Q7 batch image ----
    def count_img(prompt):
        c = sqlite3.connect(TMP)
        n = c.execute("SELECT COUNT(*) FROM tasks WHERE kind='image' AND title=?", (prompt,)).fetchone()[0]
        c.close(); return n

    bimg = body_img("Q6 batch cat", n=2, key="qbatch-6")
    st, i1 = submit(bimg)
    ts1 = [x.get("id") for x in (i1.get("tasks") or [])]
    check("Q6a 批量 image n=2 首次 → 202、2 个 task、各带 job_id",
          st == 202 and i1.get("n") == 2 and len(ts1) == 2 and all(x.get("job_id") for x in i1.get("tasks", [])),
          (st, i1.get("n"), ts1))
    check("Q6b 首次后 DB 有 2 个 image task", count_img("Q6 batch cat") == 2, count_img("Q6 batch cat"))
    st, i2 = submit(bimg)
    ts2 = [x.get("id") for x in (i2.get("tasks") or [])]
    check("Q6c 重放 → 200 dedup、同 2 个 task id、不多建",
          st == 200 and i2.get("dedup") is True and sorted(ts2) == sorted(ts1) and count_img("Q6 batch cat") == 2,
          (st, i2.get("dedup"), ts2, count_img("Q6 batch cat")))
    st, i3 = submit(body_img("Q7 changed prompt", n=2, key="qbatch-6"))
    check("Q7a 批量同 key 改 prompt → 409、原 2 个不增",
          st == 409 and i3.get("error") == "E_IDEM_CONFLICT" and count_img("Q6 batch cat") == 2,
          (st, i3.get("error")))
    st, i4 = submit(body_img("Q7 no key", n=2, key=None))
    check("Q7b 无 idem 的旧 image 批量请求仍照旧 202 建 2 个",
          st == 202 and i4.get("n") == 2 and len(i4.get("tasks") or []) == 2 and count_img("Q7 no key") == 2,
          (st, i4.get("n"), count_img("Q7 no key")))

    print("\n通过 %d 条 / 失败 %d 条" % (N - FAIL, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
