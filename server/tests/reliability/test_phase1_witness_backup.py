# -*- coding: utf-8 -*-
"""v2.0 WP-10/WP-06 专项：witness 已结束任务不误报 dead + 驻留定时备份检查（全临时目录）。

跑法：python tests\\reliability\\test_phase1_witness_backup.py
覆盖：
  W1 witness.check：任务已终态（done）→ verdict=idle；无 state 且探针端口拒绝 → dead（说明必须传 state）
  W2 h_witness：对登记表里每条任务按账本真实状态（含 done）填 state → done 任务 verdict=idle 而非 dead
  W3 _run_agent_job 结束（finally）主动 witness.clear(task_id)
  B1 auto_backup_if_due：首次生成 daily 备份；24h 内不重复；超过 24h 再生成
  B2 wb_api 启动链路包含 _backup_loop 定时巡检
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
    def __init__(self, query=None):
        self.query = query or {}


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wb_v2_wit_"))
    old_env = {k: os.environ.get(k) for k in ("WB_ROOT", "WB_TASKS_DB")}
    os.environ["WB_ROOT"] = str(tmp)
    os.environ["WB_TASKS_DB"] = str(tmp / "tasks.db")
    try:
        import witness
        import tasks
        import wb_api
        tasks.DB_PATH = tmp / "tasks.db"; tasks.init()
        old_reg = dict(witness.REG)
        old_wrote = witness._WROTE.get("t")
        try:
            witness.REG.clear()
            # W1
            t = tasks.create_direct_task(engine="pi", params={}, session_id="", title="wit-done")
            tid = t["id"]
            witness.register(tid, "agent", {"type": "port", "host": "127.0.0.1", "port": 1}, detail="test")
            witness.REG[tid]["since"] = time.time() - 5; witness.REG[tid]["last_progress"] = time.time() - 5
            r_done = witness.check(tid, state="done")
            chk("W1a check(state=done) → idle（不是 dead）", r_done.get("verdict") == "idle", r_done.get("verdict"))
            r_none = witness.check(tid, state=None)
            chk("W1b check(state=None) 对已关闭端口 → dead（证明必须传 state）", r_none.get("verdict") == "dead", r_none.get("verdict"))

            # W2 h_witness with DB state done
            tasks.transition_task(tid, "running", "done", "finish")
            # 清掉 W1 的 last_checked 不影响；重新登记确保存在
            if tid not in witness.REG:
                witness.register(tid, "agent", {"type": "port", "host": "127.0.0.1", "port": 1}, detail="test")
            resp = asyncio.run(wb_api.h_witness(Req()))
            data = json.loads(resp.text)
            item = next((x for x in data.get("items") or [] if x.get("task_id") == tid), {})
            chk("W2 h_witness 对已 done 任务返回 verdict=idle（非 dead）", item.get("verdict") == "idle" and item.get("task_state") == "done", item)

            # W3 _run_agent_job finally clears witness
            t3 = tasks.create_direct_task(engine="pi", params={}, session_id="", title="wit-job"); tid3 = t3["id"]
            witness.register(tid3, "agent", {"type": "port", "host": "127.0.0.1", "port": 1}, detail="job")
            job = {"task_id": tid3, "sid": "", "status": "running", "subs": set(), "text": "", "tools": [],
                   "started": time.time(), "ended": None}
            async def fake_prep(*a, **k): return ""
            async def fake_stream(*a, **k):
                yield {"type": "done", "returncode": 0, "context_tokens": 0}
            orig = (wb_api._prep_rotation, wb_api._make_agent_stream, wb_api._job_save, wb_api._job_emit, wb_api._pi_state_set)
            try:
                wb_api._prep_rotation = fake_prep
                wb_api._make_agent_stream = fake_stream
                wb_api._job_save = lambda *a, **k: None
                wb_api._job_emit = lambda *a, **k: None
                wb_api._pi_state_set = lambda *a, **k: None
                asyncio.run(wb_api._run_agent_job(job, [{"role": "user", "content": "hi"}], {"_task_id": tid3}, None))
            finally:
                (wb_api._prep_rotation, wb_api._make_agent_stream, wb_api._job_save, wb_api._job_emit, wb_api._pi_state_set) = orig
            chk("W3 _run_agent_job 结束后 witness 登记被清除", tid3 not in witness.REG and job.get("status") == "done", (tid3 in witness.REG, job.get("status")))
        finally:
            witness.REG.clear(); witness.REG.update(old_reg)
            if old_wrote is not None:
                witness._WROTE["t"] = old_wrote

        # B1 auto_backup_if_due
        b0 = tasks.auto_backup_if_due(24.0, 14)
        bdir = tasks.DB_PATH.parent / "backup"
        dailies = lambda: sorted(bdir.glob("tasks-daily-*.db"))
        chk("B1a 首次调用生成 daily 备份", bool(b0) and Path(b0).exists() and len(dailies()) == 1, (b0, len(dailies())))
        b1 = tasks.auto_backup_if_due(24.0, 14)
        chk("B1b 24h 内再次调用不重复备份", b1 == "" and len(dailies()) == 1, (b1, len(dailies())))
        old = time.time() - 25 * 3600
        for p in dailies():
            os.utime(p, (old, old))
        b2 = tasks.auto_backup_if_due(24.0, 14)
        chk("B1c 超过 24h 重新生成 daily 备份", bool(b2) and Path(b2).exists() and len(dailies()) == 2, (b2, len(dailies())))

        # B2 wiring
        src = (ROOT / "wb_api.py").read_text(encoding="utf-8")
        chk("B2 wb_api 启动并巡检 _backup_loop", "_BACKUP_TASK[\"t\"] = asyncio.ensure_future(_backup_loop())" in src)
    finally:
        for k, v in old_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(tmp, ignore_errors=True)
    print("\n通过 %d 条 / 失败 %d 条" % (N - len(FAIL), len(FAIL)))
    print("=== RESULT: %d passed, %d failed ===" % (N - len(FAIL), len(FAIL)))
    if FAIL:
        print("FAILED:", FAIL)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
