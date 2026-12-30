# -*- coding: utf-8 -*-
"""v2.0 WP-08 上下文溢出→人工审核/事件可观测 专项（临时 DB，不调用模型/Pi）。

跑法：python tests\reliability\test_phase1_context.py
覆盖：
  C1 record_event：非状态事件追加到 task_events（sequence 连续、不改 state/version）
  C2 队列 WAITING_REVIEW：host 设任务 recovery=WAITING_REVIEW 后抛错 → 不自动重试、failed+WAITING_REVIEW
  C3 _run_agent_job 审核门：params._review_required 设置时 → 不进入 _make_agent_stream，
     job.status=error + recovery_state=WAITING_REVIEW；_apply_job_to_ledger 落库为 failed+WAITING_REVIEW
  C4 关键路径含 context.build_failed / context.rotation_failed / context.review_required 事件记录
"""
import asyncio
import os
import shutil
import sys
import tempfile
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


class _Host:
    def __init__(self):
        self.calls = 0
    def log(self, m): pass
    def on_task_change(self, t): pass
    async def ensure_workspace(self, ws, t): return True, ""
    async def execute(self, t, emit):
        self.calls += 1
        t["recovery_state"] = "WAITING_REVIEW"
        t["recovery_detail"] = "handoff 超限（测试注入）"
        raise RuntimeError("上下文轮换后需人工审核（WAITING_REVIEW）")


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wb_v2_ctx_"))
    old_db = os.environ.get("WB_TASKS_DB")
    os.environ["WB_TASKS_DB"] = str(tmp / "tasks.db")
    try:
        import tasks
        import wb_api
        tasks.DB_PATH = tmp / "tasks.db"; tasks.init()
        # 2026-12-30：本测试曾把注入的 user 消息写进生产 state/sessions/s3.json（regress-runner R-03）。
        # 把会话目录与 SSD 镜像都重定向到临时目录，跑完零生产写入。
        _old_ssd = os.environ.get("WB_HISTORY_SSD_DIR")
        os.environ["WB_HISTORY_SSD_DIR"] = str(tmp / "history_ssd")
        _old_wb_root = os.environ.get("WB_ROOT")
        os.environ["WB_ROOT"] = str(tmp)      # witness_rt.json 也写临时目录，不碰生产
        _sess_mod = wb_api.sessions_store
        _orig_sess_dir = _sess_mod.DIR
        _orig_sess_index = _sess_mod.INDEX
        _sess_mod.DIR = tmp / "sessions"
        _sess_mod.INDEX = tmp / "sessions" / "index.json"

        # C1 record_event
        t = tasks.create_direct_task(engine="pi", params={}, session_id="s", title="ctx-evt"); tid = t["id"]
        v0 = tasks.get(tid)["version"]
        seq = tasks.record_event(tid, "context.build_failed", {"sid": "s", "error": "injected"})
        evs = tasks.events_for_task(tid)
        cur = tasks.get(tid)
        chk("C1a record_event 返回 sequence 且事件可见", seq >= 4 and any(e["event_type"] == "context.build_failed" and e["payload"].get("error") == "injected" for e in evs), (seq, [e["event_type"] for e in evs]))
        chk("C1b record_event 不改 state/version", cur["state"] == "running" and cur["version"] == v0, (cur["state"], cur["version"], v0))
        chk("C1c event sequence 连续递增", [e["sequence"] for e in evs] == list(range(1, len(evs) + 1)), [e["sequence"] for e in evs])

        # C2 queue WAITING_REVIEW gate
        H = _Host(); Q = tasks.Queue(H); tasks.bind(Q)
        tw = Q._new_waiting("text", "chat", {}); tasks.insert(tw)
        tt = tasks.get(tw["id"])
        asyncio.run(Q._run_one(tt))
        cur2 = tasks.get(tw["id"])
        chk("C2a WAITING_REVIEW 异常 → 只执行 1 次（不自动重试）", H.calls == 1, H.calls)
        chk("C2b 任务 failed + recovery WAITING_REVIEW", cur2["state"] == "failed" and cur2.get("recovery_state") == "WAITING_REVIEW", (cur2["state"], cur2.get("recovery_state")))

        # C3 _run_agent_job review gate
        tj = tasks.create_direct_task(engine="pi", params={}, session_id="s3", title="ctx-review"); jid = tj["id"]
        job = {"task_id": jid, "sid": "s3", "status": "running", "subs": set(), "text": "", "tools": [],
               "started": __import__("time").time(), "ended": None}
        params = {"_task_id": jid}
        called = {"stream": 0, "save": 0}
        async def fake_prep(sid, p, utext="", public=False):
            p["_review_required"] = "handoff 5000 字 > summary_max_chars 3500（测试注入）"
            return "上下文轮换后仍需人工审核（WAITING_REVIEW）"
        async def fake_stream(*a, **k):
            called["stream"] += 1
            if False:
                yield {}
        orig = (wb_api._prep_rotation, wb_api._make_agent_stream, wb_api._job_save, wb_api._job_emit, wb_api._pi_state_set)
        try:
            wb_api._prep_rotation = fake_prep
            wb_api._make_agent_stream = fake_stream
            wb_api._job_save = lambda *a, **k: called.__setitem__("save", called["save"] + 1)
            wb_api._job_emit = lambda *a, **k: None
            wb_api._pi_state_set = lambda *a, **k: None
            asyncio.run(wb_api._run_agent_job(job, [{"role": "user", "content": "hi"}], params, None))
        finally:
            (wb_api._prep_rotation, wb_api._make_agent_stream, wb_api._job_save, wb_api._job_emit, wb_api._pi_state_set) = orig
        chk("C3a _review_required → 不进入 _make_agent_stream（不调 Pi）", called["stream"] == 0, called)
        chk("C3b job.status=error + recovery_state=WAITING_REVIEW", job.get("status") == "error" and job.get("recovery_state") == "WAITING_REVIEW", (job.get("status"), job.get("recovery_state"), job.get("error")))
        # apply to real temp ledger
        wb_api._apply_job_to_ledger(job)
        cur3 = tasks.get(jid)
        chk("C3c 账本落库 failed + recovery WAITING_REVIEW + error 原因", cur3["state"] == "failed" and cur3.get("recovery_state") == "WAITING_REVIEW" and "WAITING_REVIEW" in (cur3.get("error") or ""), (cur3["state"], cur3.get("recovery_state"), cur3.get("error")))

        # C4 wiring strings
        src = (ROOT / "wb_api.py").read_text(encoding="utf-8")
        for evn in ("context.build_failed", "context.rotation_failed", "context.review_required"):
            chk("C4 关键路径含事件记录 %s" % evn, evn in src)

    finally:
        try:
            if "_sess_mod" in locals():
                _sess_mod.DIR = _orig_sess_dir
                _sess_mod.INDEX = _orig_sess_index
            if "_old_ssd" in locals():
                if _old_ssd is None:
                    os.environ.pop("WB_HISTORY_SSD_DIR", None)
                else:
                    os.environ["WB_HISTORY_SSD_DIR"] = _old_ssd
            if "_old_wb_root" in locals():
                if _old_wb_root is None:
                    os.environ.pop("WB_ROOT", None)
                else:
                    os.environ["WB_ROOT"] = _old_wb_root
        except Exception:
            pass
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
