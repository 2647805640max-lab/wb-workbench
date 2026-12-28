# -*- coding: utf-8 -*-
"""_test_idem_live.py — S1-0 幂等的前置 HTTP 实测（活服务，20 并发同 client_msg_id）。

验证:
  T0 建测试会话；
  T1 20 并发 POST /api/agent/submit（同 key、同 body）→ 全 200、全同 task_id、仅 1 个 direct task 行；
  T2 等任务 done 且正文非空；
  T3 完成后再重放同 key → 同 task_id、idempotent=true、status=done，不新建；
  T4 同 key 改内容 → 409 E_IDEM_CONFLICT，不新建 task；
  T5 清理测试任务/会话/idem 映射并核对零残留。
用法: python _test_idem_live.py
退出码 0=全过。
"""
import concurrent.futures
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8210"
ROOT = Path(r"<WB_ROOT>")
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
TOKEN = CFG["auth"]["token"]
DB = ROOT / "state" / "tasks.db"
N = 0
FAIL = 0


def check(name, ok, detail=""):
    global N, FAIL
    N += 1
    if not ok:
        FAIL += 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail) if detail else ""))
    return bool(ok)


def call(method, path, body=None, headers=None, timeout=60):
    h = {"X-WB-Token": TOKEN}
    if headers:
        h.update(headers)
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        h["Content-Type"] = "application/json"
    req = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, {"raw": raw}


def main():
    st, j = call("POST", "/api/sessions", {})
    sid = ((j or {}).get("session") or {}).get("id")
    if not sid:
        print("FAIL 建会话", st, j)
        return 1
    cmid = "test-idemlive-" + str(int(time.time() * 1000))
    body = {
        "session_id": sid, "client_msg_id": cmid,
        "messages": [{"role": "user", "content": "只回答数字 43，一个字符都不要多说，也不要调用工具。"}],
        "max_rounds": 1, "thinking": False, "max_tokens": 256,
    }
    tid = None
    try:
        def one(_):
            return call("POST", "/api/agent/submit", body, timeout=90)

        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
            results = list(ex.map(one, range(20)))
        statuses = [a for a, _ in results]
        ids = {(r or {}).get("task_id") for _, r in results}
        check("T1a 20 并发全部 200 且拿到同一 task_id",
              all(s == 200 for s in statuses) and len(ids) == 1 and None not in ids,
              {"statuses": {s: statuses.count(s) for s in set(statuses)}, "ids": len(ids)})
        tid = next(iter(ids)) if ids else None
        con = sqlite3.connect(str(DB), timeout=15)
        n_sid = con.execute("SELECT COUNT(*) FROM tasks WHERE session_id=?", (sid,)).fetchone()[0]
        rows = con.execute("SELECT id,state,source,idem_key FROM tasks WHERE session_id=?", (sid,)).fetchall()
        con.close()
        check("T1b 该会话只落 1 个 direct task（不是 20 个）",
              n_sid == 1 and rows and rows[0][0] == tid, {"n": n_sid, "rows": rows[:3]})
        check("T1c 至少 19 个响应用 idempotent 标记（复用）",
              sum(1 for _, r in results if r.get("idempotent")) >= 19,
              {"idempotent": sum(1 for _, r in results if r.get("idempotent")),
               "reused": sum(1 for _, r in results if r.get("reused"))})

        task = {}
        deadline = time.time() + 200
        while time.time() < deadline:
            st, jd = call("GET", "/api/tasks/" + str(tid), timeout=20)
            task = (jd or {}).get("task") or {}
            if task.get("state") in ("done", "failed", "cancelled"):
                break
            time.sleep(1.5)
        txt = str((task.get("result_full") or {}).get("text") or "").strip()
        check("T2 任务 done 且正文非空", task.get("state") == "done" and bool(txt),
              {"state": task.get("state"), "text": txt[:40], "error": task.get("error")})

        st, r2 = call("POST", "/api/agent/submit", body, timeout=60)
        check("T3 完成后再重放同 key → 同 task_id + idempotent + done",
              st == 200 and r2.get("task_id") == tid and r2.get("idempotent") is True
              and r2.get("status") == "done", {"status": st, "resp": {k: r2.get(k) for k in ("task_id", "status", "idempotent")}})

        bad = dict(body)
        bad["messages"] = [{"role": "user", "content": "changed-content-for-idem-conflict"}]
        st, r3 = call("POST", "/api/agent/submit", bad, timeout=60)
        check("T4 同 key 不同内容 → 409 E_IDEM_CONFLICT",
              st == 409 and r3.get("error") == "E_IDEM_CONFLICT",
              {"status": st, "error": r3.get("error")})
        con = sqlite3.connect(str(DB), timeout=15)
        n_after_conflict = con.execute("SELECT COUNT(*) FROM tasks WHERE session_id=?", (sid,)).fetchone()[0]
        n_map = con.execute("SELECT COUNT(*) FROM idem_keys WHERE key=?", (cmid,)).fetchone()[0]
        con.close()
        check("T4b conflict 不新建 task；idem 映射仍只 1 行",
              n_after_conflict == 1 and n_map == 1, {"tasks": n_after_conflict, "map": n_map})
    finally:
        try:
            if tid:
                call("DELETE", "/api/tasks/" + str(tid), timeout=20)
            call("DELETE", "/api/sessions/" + sid, timeout=20)
            con = sqlite3.connect(str(DB), timeout=15)
            con.execute("DELETE FROM idem_keys WHERE key=?", (cmid,))
            con.commit()
            n_task = con.execute("SELECT COUNT(*) FROM tasks WHERE session_id=?", (sid,)).fetchone()[0]
            n_key = con.execute("SELECT COUNT(*) FROM idem_keys WHERE key=?", (cmid,)).fetchone()[0]
            con.close()
            st_get, _ = call("GET", "/api/tasks/" + str(tid), timeout=20) if tid else (404, {})
            check("T5 清理后零残留", n_task == 0 and n_key == 0 and st_get == 404,
                  {"tasks": n_task, "idem": n_key, "get": st_get})
        except Exception as e:
            print("清理异常", repr(e))
    print("\n通过 %d 条 / 失败 %d 条" % (N - FAIL, FAIL))
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
