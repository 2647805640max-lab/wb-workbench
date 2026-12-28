# -*- coding: utf-8 -*-
"""_blocking_image_jobs 的判定测试（2026-12-07 修的僵尸记录白等）。

要证明的规则：
  · 自己的记录（queued）不算阻塞
  · 别的「还在排队」的队列任务的 queued 记录不算阻塞
  · 属于「仍在 running 的队列任务」的 running 记录 → 阻塞
  · 任务已结束（done/failed/cancelled/不存在）却停在 running 的僵尸记录 → **不阻塞**
  · 不属于任何队列任务的 running 记录（老接口直连）→ 阻塞（保守）

跑法：python _test_blocking_jobs.py
（只 import wb_api 并替换内存里的 JOBS / tasks_mod，不起服务、不碰真库。）
"""
import sys
import types

sys.path.insert(0, r"<WB_ROOT>")

import wb_api  # noqa: E402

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


class FakeTasks:
    """冒充 tasks 模块：get(id) 返回预设的任务行。"""

    def __init__(self, rows):
        self.rows = rows

    def get(self, tid):
        return self.rows.get(tid)


def run(case_name, jobs, task_rows, task, expect_ids):
    wb_api.JOBS = jobs
    wb_api.tasks_mod = FakeTasks(task_rows)
    got = [j["id"] for j in wb_api._blocking_image_jobs(task)]
    ok(sorted(got) == sorted(expect_ids), case_name,
       "got=%s expect=%s" % (sorted(got), sorted(expect_ids)))


def main():
    cur = {"id": "T1", "job_id": "J1"}

    print("[1] 自己的记录与排队中的记录都不算阻塞")
    run("queued 记录全忽略",
        jobs={"J1": {"id": "J1", "state": "queued", "meta": {"task": "T1"}},
              "J2": {"id": "J2", "state": "queued", "meta": {"task": "T2"}}},
        task_rows={"T1": {"id": "T1", "state": "running"},
                   "T2": {"id": "T2", "state": "waiting"}},
        task=cur, expect_ids=[])

    print("[2] 仍在跑的队列任务的 running 记录 → 阻塞")
    run("别的任务真在跑",
        jobs={"J1": {"id": "J1", "state": "queued", "meta": {"task": "T1"}},
              "J2": {"id": "J2", "state": "running", "meta": {"task": "T2"}}},
        task_rows={"T1": {"id": "T1", "state": "running"},
                   "T2": {"id": "T2", "state": "running"}},
        task=cur, expect_ids=["J2"])

    print("[3] 僵尸记录（任务已结束却停在 running）→ 不阻塞")
    for st in ("done", "failed", "cancelled"):
        run("任务 %s 的僵尸记录" % st,
            jobs={"J1": {"id": "J1", "state": "queued", "meta": {"task": "T1"}},
                  "J9": {"id": "J9", "state": "running", "meta": {"task": "T9"}}},
            task_rows={"T1": {"id": "T1", "state": "running"},
                       "T9": {"id": "T9", "state": st}},
            task=cur, expect_ids=[])
    run("任务记录已不存在的僵尸记录",
        jobs={"J9": {"id": "J9", "state": "running", "meta": {"task": "T404"}}},
        task_rows={}, task=cur, expect_ids=[])

    print("[4] 老接口直连的 running 记录（没有 meta.task）→ 保守阻塞")
    run("无主 running 记录",
        jobs={"J7": {"id": "J7", "state": "running", "meta": {}}},
        task_rows={}, task=cur, expect_ids=["J7"])

    print("[5] 混合场景：只留下真正在跑的那条")
    run("混合",
        jobs={"J1": {"id": "J1", "state": "queued", "meta": {"task": "T1"}},
              "J2": {"id": "J2", "state": "queued", "meta": {"task": "T2"}},
              "J3": {"id": "J3", "state": "running", "meta": {"task": "T3"}},
              "J9": {"id": "J9", "state": "running", "meta": {"task": "T9"}},
              "J7": {"id": "J7", "state": "running", "meta": {}}},
        task_rows={"T1": {"id": "T1", "state": "running"},
                   "T2": {"id": "T2", "state": "waiting"},
                   "T3": {"id": "T3", "state": "running"},
                   "T9": {"id": "T9", "state": "failed"}},
        task=cur, expect_ids=["J3", "J7"])

    print("")
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
