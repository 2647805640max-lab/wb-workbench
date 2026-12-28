# -*- coding: utf-8 -*-
"""v2.0 WP-07 事件游标/任务流重放辅助专项（临时 DB，不启服务）。

跑法：python tests\reliability\test_phase1_sse_replay.py
覆盖：
  S1 task_events 游标语义：after_sequence / after_event_id 只返回之后的持久事件
  S2 sse_task_frame：带 id: 游标 + data.type=task_event + 完整 event；旧客户端忽略 id 仍可读 data
  S3 latest_event_id 返回该任务最新 sequence
  S4 代码接线：tasks.h_stream / wb_api.h_events 均含 Last-Event-ID 重放路径
"""
import json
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


def main():
    tmp = Path(tempfile.mkdtemp(prefix="wb_v2_sse_"))
    old_db = os.environ.get("WB_TASKS_DB")
    os.environ["WB_TASKS_DB"] = str(tmp / "tasks.db")
    try:
        import tasks
        tasks.DB_PATH = tmp / "tasks.db"; tasks.init()
        t = tasks.Queue.__new__(tasks.Queue)  # only _new_waiting; no worker
        tw = {"id": "sse_t1", "kind": "text", "engine": "chat", "workspace": "text",
              "state": "waiting", "phase": "排队中", "title": "sse", "params": {}, "result": {},
              "attempts": 0, "error": "", "session_id": "", "idem_key": "", "job_id": "",
              "created": 100.0, "started": None, "finished": None,
              "timeline": [{"t": 100.0, "state": "waiting", "note": "test"}], "source": "queue"}
        tasks.insert(tw)
        tasks.claim_next_waiting("w1", 30.0)
        tasks.transition_task("sse_t1", "running", "done", "finish", expected_version=2)
        evs = tasks.events_for_task("sse_t1")
        seqs = [e["sequence"] for e in evs]
        chk("S1a 任务事件 sequence 完整", seqs == [1, 2, 3, 4, 5] and [e["event_type"] for e in evs][:4] == ["task.created", "task.accepted", "task.queued", "task.started"], seqs)
        after2 = tasks.events_for_task("sse_t1", after_sequence=2)
        chk("S1b after_sequence=2 只返回 seq>2", [e["sequence"] for e in after2] == [3, 4, 5], [e["sequence"] for e in after2])
        chk("S3 latest_event_id=5", tasks.latest_event_id("sse_t1") == 5, tasks.latest_event_id("sse_t1"))
        f = tasks.sse_task_frame(after2[0])
        lines = f.strip().split("\n")
        data = json.loads(lines[1][len("data: "):])
        chk("S2a SSE 帧首行 id: 3", lines[0] == "id: 3", lines[0])
        chk("S2b data 可被旧客户端解析（type=task_event + 原事件）", data.get("type") == "task_event" and (data.get("event") or {}).get("sequence") == 3 and data["event"].get("event_type") == "task.queued", data)
        chk("S2c 帧以空行结束", f.endswith("\n\n"))
        late = tasks.recent_events(after_event_id=0, limit=100)
        chk("S1c recent_events 全局按 event_id 升序", [e["event_id"] for e in late] == sorted(e["event_id"] for e in late) and len(late) == 5, (len(late), [e["event_id"] for e in late]))
        ts = (ROOT / "tasks.py").read_text(encoding="utf-8")
        ws = (ROOT / "wb_api.py").read_text(encoding="utf-8")
        chk("S4a tasks.h_stream 有 Last-Event-ID 重放", "Last-Event-ID" in ts and "sse_task_frame" in ts)
        chk("S4b wb_api.h_events 有 Last-Event-ID 重放/id 帧", "Last-Event-ID" in ws and "task_event" in ws and "frame_id" in ws)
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
