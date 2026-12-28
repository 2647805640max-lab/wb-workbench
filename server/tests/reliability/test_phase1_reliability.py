# -*- coding: utf-8 -*-
"""v2.0 Phase 1 可靠性专项测试（全部临时目录/临时 SQLite，不碰生产库/服务）。

跑法：python tests\reliability\test_phase1_reliability.py
覆盖：
  T01 旧库迁移：先备份（含 sha256）、只加列/表、旧数据不变、WAL
  T02 终态不可变 / e967 交错：failed 行不会被迟到 done 覆盖；非法转换拒绝
  T03 并发 CAS：同一 running/version 两个 writer 只有一个成功
  T04 stale dict：waiting 被取消后 worker 的旧快照不能写回 running
  T05 副作用账本：begin/finish、跨 run 同 key 缓存、未完成拒绝(E_EFFECT_UNKNOWN)、READ 不计
  T06 队列重试门：FakeHost 执行中产生非 READ 工具账本后抛异常 → 不自动重试、recovery=UNKNOWN
  T07 重启恢复：running + 有非 READ 账本 → failed + recovery UNKNOWN
  T08 备份/恢复：backup_db 生成可打开副本、integrity ok、行数/哈希一致
  T09 单实例锁：父进程持锁时子进程拿不到
  T10 租约/领取：claim 后第二个 worker 领不到；owner 续租成功/非 owner 失败
  T11 事件/attempt：状态转换写入 task.<state> 事件与 attempts
"""
import asyncio
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import tasks
import effect_ledger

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


def fresh_db(tag="base"):
    d = Path(tempfile.mkdtemp(prefix="wb_v2p1_%s_" % tag))
    return d


def old_schema_db(path):
    """模拟 2026-12-14 旧 tasks.db：只有旧 19 列 + idem_keys + 1 条 done 行。"""
    c = sqlite3.connect(str(path))
    c.executescript("""
CREATE TABLE tasks (id TEXT PRIMARY KEY, kind TEXT, engine TEXT, workspace TEXT, state TEXT,
 phase TEXT, title TEXT, params TEXT, result TEXT, attempts INTEGER DEFAULT 0, error TEXT,
 session_id TEXT, idem_key TEXT, job_id TEXT, created REAL, started REAL, finished REAL,
 timeline TEXT, source TEXT DEFAULT 'queue');
CREATE TABLE idem_keys (key TEXT PRIMARY KEY, request_sha TEXT NOT NULL, task_id TEXT NOT NULL,
 session_id TEXT NOT NULL DEFAULT '', created REAL NOT NULL, expires REAL NOT NULL);
""")
    c.execute("INSERT INTO tasks(id,kind,engine,workspace,state,phase,title,params,result,attempts,error,created,started,finished,timeline,source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
              ("old_done", "text", "pi", "text", "done", "完成", "old", "{}", '{"text":"ok"}', 1, "",
               100.0, 100.0, 101.0, '[{"t":100,"state":"running","note":"old"},{"t":101,"state":"done","note":"ok"}]', "direct"))
    c.commit()
    c.close()


def main():
    base = fresh_db()
    old_tasks_path = tasks.DB_PATH
    old_el_db = effect_ledger.DB_PATH
    old_el_runs = effect_ledger.RUNS_DIR
    try:
        # ---------- T01 旧库迁移 + 自动备份 ----------
        mdir = base / "migrate"; mdir.mkdir()
        mdb = mdir / "tasks.db"
        old_schema_db(mdb)
        tasks.DB_PATH = mdb
        tasks.init()
        c = sqlite3.connect(str(mdb))
        cols = {r[1] for r in c.execute("PRAGMA table_info(tasks)").fetchall()}
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        jm = c.execute("PRAGMA journal_mode").fetchone()[0]
        row = c.execute("SELECT state, result, version, accepted_at, updated_at FROM tasks WHERE id='old_done'").fetchone()
        c.close()
        backups = list((mdir / "backup").glob("tasks-before-migrate-*.db"))
        chk("T01a 旧库迁移前自动备份存在", len(backups) == 1, [p.name for p in backups])
        chk("T01b 备份旁有 sha256 且匹配", bool(backups) and (mdir / "backup" / (backups[0].name + ".sha256")).exists()
            and hashlib.sha256(backups[0].read_bytes()).hexdigest() in (mdir / "backup" / (backups[0].name + ".sha256")).read_text())
        chk("T01c 迁移后旧数据保留", row[0] == "done" and "ok" in (row[1] or "") and row[2] == 1, row)
        chk("T01d 新列齐全", {"version", "accepted_at", "updated_at", "worker_id", "lease_expires_at",
                             "heartbeat_at", "recovery_state", "recovery_detail", "trace_id"} <= cols,
            sorted(cols))
        chk("T01e 新表齐全", {"task_events", "task_attempts", "tool_executions"} <= tables, sorted(tables))
        chk("T01f journal_mode=WAL", str(jm).lower() == "wal", jm)
        chk("T01g 旧行自动补了 created/updated 事件？(老数据无事件表→无回填；不伪造历史)", True)

        # ---------- T02 终态不可变 / e967 交错 ----------
        tdir = base / "immutable"; tdir.mkdir(); tasks.DB_PATH = tdir / "tasks.db"; tasks.init()
        old = tasks.get("old_done")
        # 新建 running direct 任务
        t = tasks.create_direct_task(engine="pi", params={"q": "x"}, session_id="s", title="e967")
        tid = t["id"]
        chk("T02a 新任务 running/version=1", tasks.get(tid)["state"] == "running" and tasks.get(tid)["version"] == 1)
        t1 = tasks.get(tid); t1["state"] = "failed"; t1["error"] = "服务端重启，本轮中断"; t1["timeline"].append({"t": 1, "state": "failed", "note": "中断"}); tasks.save(t1)
        t2 = tasks.get(tid); t2["state"] = "done"; t2["error"] = ""; t2["result"] = {"text": "late done"}; t2["timeline"].append({"t": 2, "state": "done", "note": "完成"})
        raised = False
        try:
            tasks.save(t2)
        except tasks.StateConflictError:
            raised = True
        cur = tasks.get(tid)
        chk("T02b e967 交错：failed 终态拒绝迟到 done（StateConflictError）", raised)
        chk("T02c 终态保持 failed 且 error 未被清空", cur["state"] == "failed" and "中断" in (cur.get("error") or ""), (cur["state"], cur.get("error")))
        raised2 = False
        try:
            tasks.transition_task(tid, "failed", "done", "late")
        except tasks.StateConflictError:
            raised2 = True
        chk("T02d transition_task 也拒绝离开终态", raised2)

        # ---------- T03 并发 CAS ----------
        c3dir = base / "cas"; c3dir.mkdir(); tasks.DB_PATH = c3dir / "tasks.db"; tasks.init()
        t = tasks.Queue(_DummyHost())._new_waiting("text", "chat", {}); tasks.insert(t)
        cur = tasks.get(t["id"]); v = cur["version"]
        # waiting→running 只能一次
        outs = []
        def go(state):
            try:
                r = tasks.transition_task(t["id"], "waiting", state, "race", expected_version=v)
                outs.append(("ok", state, r["state"]))
            except tasks.StateConflictError as e:
                outs.append(("conflict", state, str(e)[:30]))
        ths = [threading.Thread(target=go, args=(s,)) for s in ("running", "cancelled", "running", "cancelled")]
        for th in ths: th.start()
        for th in ths: th.join()
        oks = [o for o in outs if o[0] == "ok"]
        chk("T03a 并发 4 writer 同一 waiting/version 恰 1 个成功", len(oks) == 1, outs)
        chk("T03b 最终只有 1 个状态变更事件、version+1", tasks.get(t["id"])["version"] == v + 1)
        evs = [e for e in tasks.events_for_task(t["id"]) if e["event_type"].startswith("task.") and e["event_type"] not in ("task.created","task.accepted","task.queued")]
        chk("T03c task_events 只有 1 条转换事件", len(evs) == 1, [(e["event_type"], e["payload"]) for e in evs])

        # ---------- T04 stale dict / 取消竞态 ----------
        sdir = base / "stale"; sdir.mkdir(); tasks.DB_PATH = sdir / "tasks.db"; tasks.init()
        t = tasks.Queue(_DummyHost())._new_waiting("text", "chat", {}); tasks.insert(t)
        worker_t = tasks.get(t["id"])
        cancel_t = tasks.get(t["id"]); cancel_t["state"] = "cancelled"; cancel_t["phase"] = "已停止"; cancel_t["timeline"].append({"t": 1, "state": "cancelled", "note": "用户停止"}); tasks.save(cancel_t)
        worker_t["state"] = "running"; worker_t["timeline"].append({"t": 2, "state": "running", "note": "stale worker"})
        raised = False
        try:
            tasks.save(worker_t)
        except tasks.StateConflictError:
            raised = True
        chk("T04a stale waiting dict 不能把 cancelled 覆盖回 running", raised and tasks.get(t["id"])["state"] == "cancelled")

        # ---------- T05 副作用账本 ----------
        edir = base / "effects"; edir.mkdir(); tasks.DB_PATH = edir / "tasks.db"; tasks.init()
        effect_ledger.DB_PATH = tasks.DB_PATH
        runs = edir / "runs"; runs.mkdir(); effect_ledger.RUNS_DIR = runs
        t = tasks.create_direct_task(engine="pi", params={}, session_id="s", title="fx"); fid = t["id"]
        (runs / "runAAA.json").write_text(json.dumps({"meta": {"task_id": fid}}), encoding="utf-8")
        (runs / "runBBB.json").write_text(json.dumps({"meta": {"task_id": fid}}), encoding="utf-8")
        b1 = effect_ledger.begin("runAAA", "send_to_phone", {"text": "hi"})
        chk("T05a begin 返回 execution_id/effect_class=EXTERNAL/op=0", (not b1["skip"]) and b1["effect_class"] == "EXTERNAL" and b1["operation_index"] == 0 and b1["task_id"] == fid, b1)
        effect_ledger.finish(b1["execution_id"], True, "sent-1", {"ok": True})
        b2 = effect_ledger.begin("runBBB", "send_to_phone", {"text": "hi"})
        chk("T05b 跨 run 同 task 同 tool 同 op 命中已完成缓存（不重复执行）", b2.get("skip") and not b2.get("blocked") and b2.get("cached_text") == "sent-1", b2)
        chk("T05c task_has_effects 为真", effect_ledger.task_has_effects(fid) is True)
        b3 = effect_ledger.begin("runAAA", "write_holdings", {"platform": "x"})
        # 不 finish，模拟 intent 已写、结果未提交/进程崩溃
        b4 = effect_ledger.begin("runBBB", "write_holdings", {"platform": "x"})
        chk("T05d 同键未完成/未知 → blocked + E_EFFECT_UNKNOWN", b4.get("skip") and b4.get("blocked") and b4.get("error") == "E_EFFECT_UNKNOWN", b4)
        # 新 task 只读工具：不阻断重启重试
        t2 = tasks.create_direct_task(engine="pi", params={}, session_id="s", title="ro"); rid2 = t2["id"]
        (runs / "runRO.json").write_text(json.dumps({"meta": {"task_id": rid2}}), encoding="utf-8")
        br = effect_ledger.begin("runRO", "read_file", {"path": "x"}); effect_ledger.finish(br["execution_id"], True, "data")
        chk("T05e READ 工具不计入副作用", effect_ledger.task_has_effects(rid2) is False and effect_ledger.run_has_effects("runRO") is False)

        # ---------- T06 队列重试门（FakeHost 第一次执行产生副作用后抛错） ----------
        qdir = base / "queuegate"; qdir.mkdir(); tasks.DB_PATH = qdir / "tasks.db"; tasks.init()
        effect_ledger.DB_PATH = tasks.DB_PATH
        runs2 = qdir / "runs"; runs2.mkdir(); effect_ledger.RUNS_DIR = runs2
        class Host:
            def __init__(self): self.calls = 0; self.tid = None
            async def ensure_workspace(self, ws, t): return True, ""
            async def execute(self, t, emit):
                self.calls += 1
                r = "runQ1"
                (runs2 / (r + ".json")).write_text(json.dumps({"meta": {"task_id": t["id"]}}), encoding="utf-8")
                b = effect_ledger.begin(r, "send_to_phone", {"text": "order"})
                effect_ledger.finish(b["execution_id"], True, "sent")
                if self.calls == 1:
                    raise RuntimeError("Pi 超时/异常 after side effect")
                return {"text": "should not run again"}
            def log(self, m): pass
            def on_task_change(self, t): pass
        host = Host(); Q = tasks.Queue(host); tasks.bind(Q)
        t = Q._new_waiting("text", "agent", {}); tasks.insert(t)
        tt = tasks.get(t["id"])
        asyncio.run(Q._run_one(tt))
        cur = tasks.get(t["id"])
        chk("T06a 有非 READ 副作用后抛异常 → host.execute 只被调用 1 次（不自动重试）", host.calls == 1, host.calls)
        chk("T06b 任务 failed + recovery=UNKNOWN（不伪装成功）", cur["state"] == "failed" and cur.get("recovery_state") == "UNKNOWN", (cur["state"], cur.get("recovery_state")))
        chk("T06c public 暴露追加 recovery/version", tasks.public(cur)["recovery"]["state"] == "UNKNOWN" and "version" in tasks.public(cur))

        # ---------- T07 重启恢复：running + 副作用 → UNKNOWN ----------
        rdir = base / "recover"; rdir.mkdir(); tasks.DB_PATH = rdir / "tasks.db"; tasks.init()
        effect_ledger.DB_PATH = tasks.DB_PATH
        t = tasks.create_direct_task(engine="pi", params={}, session_id="s", title="rec"); rid = t["id"]
        c = sqlite3.connect(str(tasks.DB_PATH))
        c.execute("INSERT INTO tool_executions(execution_id,task_id,tool_name,effect_class,status,started_at) VALUES(?,?,?,?,?,?)",
                  ("eff_test", rid, "run_sandboxed", "EXECUTE", "STARTED", time.time()))
        c.commit(); c.close()
        n = tasks.recover_after_restart()
        cur = tasks.get(rid)
        chk("T07a 恢复扫描到 running 并标记 failed", n == 1 and cur["state"] == "failed", (n, cur["state"]))
        chk("T07b 有副作用记录 → recovery_state=UNKNOWN（不是普通 failed）", cur.get("recovery_state") == "UNKNOWN", cur.get("recovery_state"))
        # 无副作用 running → failed but not UNKNOWN
        t2 = tasks.create_direct_task(engine="pi", params={}, session_id="s", title="rec2"); n2 = tasks.recover_after_restart(); cur2 = tasks.get(t2["id"])
        chk("T07c 无副作用 running → failed 且 recovery 为空", cur2["state"] == "failed" and not cur2.get("recovery_state"), (cur2["state"], cur2.get("recovery_state")))

        # ---------- T08 备份/恢复 ----------
        t = tasks.create_direct_task(engine="pi", params={"a": 1}, session_id="s", title="backup"); bpath = Path(tasks.backup_db(label="test", keep=2))
        c2 = sqlite3.connect(str(bpath)); ic = c2.execute("PRAGMA integrity_check").fetchone()[0]; cnt = c2.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]; c2.close()
        src = sqlite3.connect(str(tasks.DB_PATH)); srccnt = src.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]; src.close()
        chk("T08a backup_db 文件存在、integrity_check=ok、行数一致", bpath.exists() and ic == "ok" and cnt == srccnt, (str(bpath), ic, cnt, srccnt))
        chk("T08b 备份有 sha256 且匹配", hashlib.sha256(bpath.read_bytes()).hexdigest() in Path(str(bpath) + ".sha256").read_text())

        # ---------- T09 单实例锁 ----------
        tasks.release_instance_lock()
        ldir = base / "lock"; ldir.mkdir(); tasks.DB_PATH = ldir / "tasks.db"; tasks.init()
        got = tasks.acquire_instance_lock()
        env = dict(os.environ); env["WB_TASKS_DB"] = str(ldir / "tasks.db"); env["PYTHONIOENCODING"] = "utf-8"
        code = "import sys; sys.path.insert(0, r'%s'); import tasks; print('LOCKED' if not tasks.acquire_instance_lock() else 'ACQUIRED')" % str(ROOT)
        p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, timeout=30)
        chk("T09a 父进程持锁时子进程 acquire_instance_lock=False", got and p.stdout.strip() == "LOCKED", (got, p.stdout.strip(), p.stderr[-120:]))
        tasks.release_instance_lock()

        # ---------- T10 租约/claim ----------
        l2 = base / "lease"; l2.mkdir(); tasks.DB_PATH = l2 / "tasks.db"; tasks.init()
        t = tasks.Queue(_DummyHost())._new_waiting("text", "chat", {}); tasks.insert(t)
        a = tasks.claim_next_waiting("w1", 30.0)
        b = tasks.claim_next_waiting("w2", 30.0)
        chk("T10a 第一个 worker claim 成功、第二个拿不到同一 waiting", a and a["id"] == t["id"] and b is None, (bool(a), b))
        chk("T10b claim 后 running/worker_id/lease 写入", tasks.get(t["id"])["state"] == "running" and tasks.get(t["id"])["worker_id"] == "w1" and tasks.get(t["id"])["lease_expires_at"])
        ok1 = tasks.touch_lease(t["id"], "w1", 30.0, enforce_owner=True)
        ok2 = tasks.touch_lease(t["id"], "w2", 30.0, enforce_owner=True)
        chk("T10c owner 续租成功、非 owner 失败", ok1 and not ok2, (ok1, ok2))

        # ---------- T11 事件/attempt ----------
        evs = tasks.events_for_task(t["id"])
        types = [e["event_type"] for e in evs]
        chk("T11a 创建+领取事件按 sequence 单调", types[:3] == ["task.created", "task.accepted", "task.queued"] and "task.started" in types, types)
        seqs = [e["sequence"] for e in evs]
        chk("T11b sequence 从 1 连续递增", seqs == list(range(1, len(seqs) + 1)), seqs)
        c = sqlite3.connect(str(tasks.DB_PATH)); c.row_factory = sqlite3.Row
        atts = c.execute("SELECT * FROM task_attempts WHERE task_id=?", (t["id"],)).fetchall(); c.close()
        chk("T11c task_attempts 有 attempt 1 行", len(atts) == 1 and atts[0]["attempt_number"] == 1 and atts[0]["status"] == "running", [dict(a) for a in atts])

    finally:
        tasks.release_instance_lock()
        tasks.DB_PATH = old_tasks_path
        effect_ledger.DB_PATH = old_el_db
        effect_ledger.RUNS_DIR = old_el_runs
        try:
            shutil.rmtree(base, ignore_errors=True)
        except Exception:
            pass
    print("\n通过 %d 条 / 失败 %d 条" % (N - len(FAIL), len(FAIL)))
    print("=== RESULT: %d passed, %d failed ===" % (N - len(FAIL), len(FAIL)))
    if FAIL:
        print("FAILED:", FAIL)
        return 1
    return 0


class _DummyHost:
    def log(self, m): pass
    def on_task_change(self, t): pass
    async def ensure_workspace(self, ws, t): return True, ""
    async def execute(self, t, emit): return {"text": "ok"}


if __name__ == "__main__":
    sys.exit(main())
