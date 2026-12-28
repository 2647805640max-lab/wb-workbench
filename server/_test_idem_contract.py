# -*- coding: utf-8 -*-
"""_test_idem_contract.py — v2 client_msg_id 幂等契约（离线、临时库，不碰生产 tasks.db/服务）

验收:
  T1 20 并发同 key 同 sha → 恰 1 created + 19 hit；1 个 task 行、1 个 idem_keys 行
  T2 同 key 不同 request_sha → 抛 IdemConflict；不新建 task
  T3 不同 key 同内容 → 各自可建（key 才是幂等边界）
  T4 过期映射 → 可重新建新任务；idem_keys 指到新 task id
  T5 新映射 TTL ≥ 24h（默认 86400s）
  T6 事务原子性：注入 idem_keys insert 失败 → task 插入一起回滚，零残行
  T7 tasks.find_idem 旧读接口仍能按 idem_key 找到新 task（兼容）
退出码 0=全过；打印 “通过 N 条 / 失败 0 条” 供 _regress_all 计数。
"""
import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(r"<WB_ROOT>")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import tasks

N = 0
FAILED = 0


def check(name, ok, detail=""):
    global N, FAILED
    N += 1
    if not ok:
        FAILED += 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail) if detail else ""))
    return bool(ok)


def count_rows(db, table):
    c = sqlite3.connect(str(db))
    try:
        return c.execute("SELECT COUNT(*) FROM %s" % table).fetchone()[0]
    finally:
        c.close()


def main():
    old_db = tasks.DB_PATH
    tmp = Path(tempfile.mkdtemp(prefix="wb_idem_test_"))
    db = tmp / "tasks.db"
    tasks.DB_PATH = db
    try:
        tasks.init()
        # ---- T1 20 并发同 key ----
        outs = []
        lk = threading.Lock()

        def worker(i):
            r = tasks.create_direct_task_once(
                engine="pi", params={"i": i}, session_id="idem-test",
                title="same", idem_key="key-concurrent", idem_sha="sha-same")
            with lk:
                outs.append(r)

        ths = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
        for t in ths:
            t.start()
        for t in ths:
            t.join()
        created = [t for t, how in outs if how == "created"]
        hits = [t for t, how in outs if how == "hit"]
        ids = {t["id"] for t, _ in outs if t}
        check("T1a 20 并发恰 1 个 created、19 个 hit",
              len(created) == 1 and len(hits) == 19 and len(outs) == 20,
              {"created": len(created), "hit": len(hits)})
        check("T1b 20 个结果指向同一 task id", len(ids) == 1, ids)
        check("T1c 库里只有 1 个 task、1 个 idem_keys 行",
              count_rows(db, "tasks") == 1 and count_rows(db, "idem_keys") == 1,
              {"tasks": count_rows(db, "tasks"), "idem": count_rows(db, "idem_keys")})
        t0 = created[0] if created else {}
        rec = tasks.idem_get("key-concurrent") or {}
        check("T1d 映射 task_id 与 created 一致",
              rec.get("task_id") == t0.get("id") and rec.get("request_sha") == "sha-same", rec)

        # ---- T2 同 key 不同 sha → conflict ----
        raised = False
        try:
            tasks.create_direct_task_once(engine="pi", params={"bad": 1},
                                          session_id="idem-test", title="bad",
                                          idem_key="key-concurrent", idem_sha="sha-OTHER")
        except tasks.IdemConflict:
            raised = True
        check("T2a 同 key 不同 sha 抛 IdemConflict", raised)
        check("T2b conflict 后不新建 task/idem 行",
              count_rows(db, "tasks") == 1 and count_rows(db, "idem_keys") == 1,
              {"tasks": count_rows(db, "tasks")})

        # ---- T3 不同 key 同内容允许各自建 ----
        t2, how2 = tasks.create_direct_task_once(engine="pi", params={"same": 1},
                                                  session_id="idem-test", title="t2",
                                                  idem_key="key-other", idem_sha="sha-same")
        check("T3 不同 key 同 sha → created 新任务",
              how2 == "created" and t2["id"] != t0.get("id") and count_rows(db, "tasks") == 2,
              {"how": how2, "id": t2.get("id")})

        # ---- T4 过期后允许重建 ----
        c = sqlite3.connect(str(db))
        c.execute("UPDATE idem_keys SET expires=0 WHERE key='key-concurrent'")
        c.commit(); c.close()
        check("T4a 过期映射被 idem_get 视为 miss 并删除", tasks.idem_get("key-concurrent") is None)
        t3, how3 = tasks.create_direct_task_once(engine="pi", params={"new": 1},
                                                  session_id="idem-test", title="t3",
                                                  idem_key="key-concurrent", idem_sha="sha-same")
        rec3 = tasks.idem_get("key-concurrent") or {}
        check("T4b 过期后可建新任务且映射指向新 task",
              how3 == "created" and t3["id"] != t0.get("id") and rec3.get("task_id") == t3["id"],
              {"how": how3, "old": t0.get("id"), "new": t3.get("id"), "rec": rec3.get("task_id")})

        # ---- T5 TTL ----
        rec5 = tasks.idem_get("key-other") or {}
        ttl = float(rec5.get("expires") or 0) - float(rec5.get("created") or 0)
        check("T5 默认映射 TTL ≥ 24h", ttl >= 24 * 3600 - 2 and ttl <= 24 * 3600 + 2,
              {"ttl": ttl, "IDEM_KEY_TTL": tasks.IDEM_KEY_TTL})

        # ---- T6 事务原子性：idem_keys insert 失败时 task 一起回滚 ----
        before = count_rows(db, "tasks")
        c = sqlite3.connect(str(db))
        c.execute("CREATE TRIGGER fail_idem BEFORE INSERT ON idem_keys "
                  "WHEN NEW.key='key-atomic' BEGIN SELECT RAISE(ABORT,'boom'); END")
        c.commit(); c.close()
        boom = False
        try:
            tasks.create_direct_task_once(engine="pi", params={}, session_id="idem-test",
                                          title="atomic", idem_key="key-atomic", idem_sha="s")
        except Exception as e:
            boom = "boom" in str(e).lower()
        after = count_rows(db, "tasks")
        idem_atomic = tasks.idem_get("key-atomic")
        check("T6a 注入映射写失败 → 事务回滚，task 不残留",
              boom and after == before and idem_atomic is None,
              {"boom": boom, "before": before, "after": after, "idem": idem_atomic})
        c = sqlite3.connect(str(db)); c.execute("DROP TRIGGER fail_idem"); c.commit(); c.close()

        # ---- T7 旧 find_idem 兼容 ----
        old = tasks.find_idem("key-other")
        check("T7 find_idem 仍能找到新 task", old is not None and old.get("id") == t2.get("id"),
              (old or {}).get("id"))
    finally:
        tasks.DB_PATH = old_db
    print("\n通过 %d 条 / 失败 %d 条" % (N - FAILED, FAILED))
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
