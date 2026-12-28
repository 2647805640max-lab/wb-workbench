# -*- coding: utf-8 -*-
"""v2.0 WP-08 人工审核/释放 API 专项（临时 DB + fake request，不启动 HTTP/模型）。

跑法：python tests\reliability\test_phase1_review_api.py
覆盖：
  R1 GET /api/reviews 只列 WAITING_REVIEW/UNKNOWN
  R2 ack：recovery→REVIEWED、写 review.acked、顶层 state 仍 failed（不复活终态）；再次 ack → 409
  R3 retry(WAITING_REVIEW)：不复活旧任务；新建 queue agent 任务（waiting、_retry_of、note/operator），旧→RETRY_QUEUED + review.retry_queued
  R4 UNKNOWN retry：缺 confirm_side_effects → 409；缺 note → 409；都提供 → 新建任务并记录
  R5 无 messages 的图像任务 retry → 409 E_RETRY_UNSUPPORTED；未知 decision → 400
"""
import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
N = 0
FAIL = []


def chk(name, cond, extra=""):
    global N
    N += 1
    ok = bool(cond)
    if not ok:
        FAIL.append(name)
    print(("[PASS] " if ok else "[FAIL] ") + name + (("  " + str(extra)) if extra else ""))
    return ok


class Req:
    def __init__(self, tid=None, body=None):
        self.match_info = {"tid": tid} if tid is not None else {}
        self._body = body or {}
    async def json(self):
        return self._body


def body(resp):
    return json.loads(resp.text)


class _Host:
    def log(self, m): pass
    def on_task_change(self, t): pass
    async def ensure_workspace(self, ws, t): return True, ""
    async def execute(self, t, emit): return {"text": "ok"}


def make_failed(title, kind="text", params=None, sid="s", recovery="WAITING_REVIEW"):
    t = tasks.create_direct_task(engine="pi", params=params or {}, session_id=sid, title=title)
    cur = tasks.get(t["id"]); cur["state"] = "failed"; cur["error"] = "测试注入待审核"; cur["finished"] = time.time()
    cur["timeline"] = (cur.get("timeline") or []) + [{"t": time.time(), "state": "failed", "note": "测试注入"}]
    tasks.save(cur)
    tasks.set_recovery(t["id"], recovery, "测试注入：" + recovery)
    return t["id"]


def main():
    global tasks, wb_api
    tmp = Path(tempfile.mkdtemp(prefix="wb_v2_review_"))
    old_db = os.environ.get("WB_TASKS_DB")
    os.environ["WB_TASKS_DB"] = str(tmp / "tasks.db")
    try:
        import tasks
        import wb_api
        tasks.DB_PATH = tmp / "tasks.db"; tasks.init()
        Q = tasks.Queue(_Host()); tasks.bind(Q)

        # R1 list
        id_w = make_failed("waiting-review", params={"messages": [{"role": "user", "content": "继续"}]})
        id_u = make_failed("unknown-effect", params={"messages": [{"role": "user", "content": "发手机"}]}, recovery="UNKNOWN")
        id_ok = tasks.create_direct_task(engine="pi", params={}, session_id="s", title="done-one"); tasks.transition_task(id_ok["id"], "running", "done", "ok")
        d = body(asyncio.run(wb_api.h_reviews(Req())))
        ids = [x["id"] for x in d.get("items") or []]
        chk("R1 GET /api/reviews 只列待审核任务", d.get("ok") and id_w in ids and id_u in ids and id_ok["id"] not in ids, (ids, d.get("counts")))
        chk("R1b counts 正确", d.get("counts") == {"WAITING_REVIEW": 1, "UNKNOWN": 1}, d.get("counts"))

        # R2 ack
        res = body(asyncio.run(wb_api.h_task_review(Req(id_w, {"decision": "ack", "operator": "alice", "note": "已读，转人工处理"}))))
        tw = tasks.get(id_w)
        evs = [e["event_type"] for e in tasks.events_for_task(id_w)]
        chk("R2a ack → recovery REVIEWED、顶层仍 failed", res.get("ok") and tw["state"] == "failed" and tw.get("recovery_state") == "REVIEWED", (tw["state"], tw.get("recovery_state")))
        chk("R2b 写 review.acked 事件、detail 含审核人/备注", "review.acked" in evs and "alice" in (tw.get("recovery_detail") or "") and "已读" in (tw.get("recovery_detail") or ""), (evs, tw.get("recovery_detail")))
        res2 = asyncio.run(wb_api.h_task_review(Req(id_w, {"decision": "ack"})))
        chk("R2c 已审核任务再次 ack → 409 E_NOT_REVIEWABLE", res2.status == 409 and body(res2).get("error") == "E_NOT_REVIEWABLE", (res2.status, body(res2)))
        d2 = body(asyncio.run(wb_api.h_reviews(Req())))
        chk("R2d ack 后从待审核列表消失", id_w not in [x["id"] for x in d2.get("items") or []])

        # R3 retry WAITING_REVIEW
        id_retry = make_failed("retry-me", params={"messages": [{"role": "user", "content": "重试内容"}], "max_rounds": 3}, sid="sess-retry")
        res3 = body(asyncio.run(wb_api.h_task_review(Req(id_retry, {"decision": "retry", "operator": "bob", "note": "已调整上下文限制，人工确认重试"}))))
        old = tasks.get(id_retry); new = tasks.get(res3.get("new_task_id") or "")
        chk("R3a retry 返回新任务 id，新任务 waiting/queue/agent", bool(new) and new["state"] == "waiting" and new["source"] == "queue" and new["engine"] == "agent", (res3, new and {k: new.get(k) for k in ("id", "state", "source", "engine")}))
        chk("R3b 新任务 params 带 _retry_of/_retry_approved_by/_retry_note 且保留 messages", (new.get("params") or {}).get("_retry_of") == id_retry and (new.get("params") or {}).get("_retry_approved_by") == "bob" and (new.get("params") or {}).get("messages"))
        chk("R3c 旧任务仍 failed、recovery=RETRY_QUEUED（未复活终态）", old["state"] == "failed" and old.get("recovery_state") == "RETRY_QUEUED" and new["id"] in (old.get("recovery_detail") or ""), (old["state"], old.get("recovery_state"), old.get("recovery_detail")))
        evs3 = tasks.events_for_task(id_retry)
        chk("R3d 旧任务有 review.retry_queued 事件含 new_task_id", any(e["event_type"] == "review.retry_queued" and e["payload"].get("new_task_id") == new["id"] for e in evs3), [(e["event_type"], e["payload"].get("new_task_id")) for e in evs3])

        # R4 UNKNOWN confirm
        r4a = asyncio.run(wb_api.h_task_review(Req(id_u, {"decision": "retry", "operator": "bob", "note": "试一下"})))
        chk("R4a UNKNOWN 缺 confirm_side_effects → 409", r4a.status == 409 and body(r4a).get("error") == "E_REVIEW_CONFIRM_REQUIRED", (r4a.status, body(r4a)))
        r4b = asyncio.run(wb_api.h_task_review(Req(id_u, {"decision": "retry", "operator": "bob", "note": "", "confirm_side_effects": True})))
        chk("R4b UNKNOWN 缺 note → 409 E_REVIEW_NOTE_REQUIRED", r4b.status == 409 and body(r4b).get("error") == "E_REVIEW_NOTE_REQUIRED", (r4b.status, body(r4b)))
        r4c = body(asyncio.run(wb_api.h_task_review(Req(id_u, {"decision": "retry", "operator": "bob", "note": "已人工核验未发送，确认重试", "confirm_side_effects": True}))))
        old_u = tasks.get(id_u); new_u = tasks.get(r4c.get("new_task_id") or "")
        chk("R4c UNKNOWN 显式确认 + note → 新建任务，旧 RETRY_QUEUED，事件记 confirm_side_effects", r4c.get("ok") and new_u and new_u["state"] == "waiting" and old_u["state"] == "failed" and old_u.get("recovery_state") == "RETRY_QUEUED" and any(e["event_type"] == "review.retry_queued" and e["payload"].get("confirm_side_effects") is True for e in tasks.events_for_task(id_u)))

        # R5 unsupported / bad decision
        id_img = make_failed("image-task", params={}); # kind is text because create_direct_task; make an image task manually
        ti = Q._new_waiting("image", "image", {}); tasks.insert(ti); curi = tasks.get(ti["id"]); curi["state"] = "failed"; curi["finished"] = time.time(); curi["timeline"] = (curi.get("timeline") or []) + [{"t": time.time(), "state": "failed", "note": "注入"}]; tasks.save(curi); tasks.set_recovery(ti["id"], "WAITING_REVIEW", "注入")
        r5 = asyncio.run(wb_api.h_task_review(Req(ti["id"], {"decision": "retry", "operator": "bob", "note": "x"})))
        chk("R5a image/无 messages retry → 409 E_RETRY_UNSUPPORTED", r5.status == 409 and body(r5).get("error") == "E_RETRY_UNSUPPORTED", (r5.status, body(r5)))
        r5b = asyncio.run(wb_api.h_task_review(Req(ti["id"], {"decision": "unknown"})))
        chk("R5b 非法 decision → 400 E_REVIEW_DECISION", r5b.status == 400 and body(r5b).get("error") == "E_REVIEW_DECISION", (r5b.status, body(r5b)))

    finally:
        if old_db is None:
            os.environ.pop("WB_TASKS_DB", None)
        else:
            os.environ["WB_TASKS_DB"] = old_db
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n通过 %d 条 / 失败 %d 条" % (N - len(FAIL), len(FAIL)))
    print("=== RESULT: %d passed, %d failed ===" % (N - len(FAIL), len(FAIL)))
    if FAIL:
        print("FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
