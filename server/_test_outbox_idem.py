# -*- coding: utf-8 -*-
"""_test_outbox_idem.py — 2026-12-20 手机发件箱：服务端幂等自检

跑真服务（http://127.0.0.1:8210），用一个小问题建一个真任务：
  T1  同一 client_msg_id 连提两次       → 同一个 task_id；第二次 idempotent=true
  T2  换用 Idempotency-Key 头重放        → 同一个 task_id
  T3  任务跑完                           → done，正文非空
  T4  完成后再重放（等任务真结束）        → 仍同一 task_id、status=done，不再新建任务
  T5  落库检查：tasks.idem_key = cmid；该会话只有 1 条 direct 任务；会话里 user/assistant 各 1 条
  T6  清理：删测试会话、删测试任务（--keep 则保留）

用法：python _test_outbox_idem.py [--keep]
退出码 0 = 全过。
"""
import json
import sqlite3
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8210"
HERE = Path(r"<WB_ROOT>")
CFG = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
TOKEN = CFG["auth"]["token"]
DB = HERE / "state" / "tasks.db"
KEEP = "--keep" in sys.argv

results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail) if detail else ""))
    return ok


def call(method, path, body=None, headers=None, timeout=40):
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
        check("建测试会话", False, (st, j))
        return 1
    check("建测试会话", True, sid)
    cmid = "test-obx-" + time.strftime("%Y%m%d-%H%M%S") + "-" + str(int(time.time() * 1000) % 100000)
    body = {
        "session_id": sid,
        "client_msg_id": cmid,
        "messages": [{"role": "user", "content": "只回答数字 42，一个字符都不要多说，也不要调用工具。"}],
        "max_rounds": 1,
        "thinking": False,
    }
    task_id = None
    try:
        st, r1 = call("POST", "/api/agent/submit", body, timeout=60)
        task_id = r1.get("task_id")
        check("T0 首次提交拿到 task_id", st == 200 and bool(task_id) and not r1.get("bypass"),
              {"status": st, "task_id": task_id, "bypass": r1.get("bypass"), "error": r1.get("error"),
               "message": r1.get("message")})
        if not task_id:
            return 1

        st, r2 = call("POST", "/api/agent/submit", body, timeout=60)
        check("T1 同 client_msg_id 重放 → 同 task_id + idempotent", r2.get("task_id") == task_id and r2.get("idempotent") is True,
              {"status": st, "task_id": r2.get("task_id"), "idempotent": r2.get("idempotent"),
               "reused": r2.get("reused"), "state": r2.get("status")})

        st, r3 = call("POST", "/api/agent/submit",
                      {k: v for k, v in body.items() if k != "client_msg_id"},
                      headers={"Idempotency-Key": cmid}, timeout=60)
        check("T2 Idempotency-Key 头重放 → 同 task_id", r3.get("task_id") == task_id,
              {"status": st, "task_id": r3.get("task_id"), "idempotent": r3.get("idempotent")})

        # 等任务终态
        t = None
        deadline = time.time() + 240
        while time.time() < deadline:
            st, jd = call("GET", "/api/tasks/" + task_id, timeout=20)
            t = (jd or {}).get("task") or {}
            if t.get("state") in ("done", "failed", "cancelled"):
                break
            time.sleep(1.5)
        state = (t or {}).get("state")
        rf = (t or {}).get("result_full") or {}
        check("T3 任务到达 done 且正文非空", state == "done" and bool(str(rf.get("text") or "").strip()),
              {"state": state, "error": (t or {}).get("error"), "text": str(rf.get("text") or "")[:40]})

        st, r4 = call("POST", "/api/agent/submit", body, timeout=60)
        check("T4 完成后再重放 → 同 task_id 且 status=done", r4.get("task_id") == task_id and r4.get("status") == "done",
              {"task_id": r4.get("task_id"), "status": r4.get("status"), "idempotent": r4.get("idempotent")})

        # 落库（等 _apply_job_to_ledger 节流落盘）
        time.sleep(1.5)
        try:
            con = sqlite3.connect(str(DB), timeout=10)
            row = con.execute("SELECT id, state, idem_key, session_id, source, title FROM tasks WHERE id=?", (task_id,)).fetchone()
            n_direct = con.execute("SELECT COUNT(*) FROM tasks WHERE session_id=? AND source='direct'", (sid,)).fetchone()[0]
            con.close()
        except Exception as e:
            row, n_direct = None, -1
            check("T5 直读 tasks.db", False, repr(e))
        check("T5a tasks.idem_key 落库 = client_msg_id", bool(row) and row[2] == cmid, row)
        check("T5b 该会话只有 1 个 direct 任务", n_direct == 1, {"n_direct": n_direct})

        st, js = call("GET", "/api/sessions/" + sid, timeout=20)
        msgs = ((js or {}).get("session") or {}).get("messages") or []
        roles = [m.get("role") for m in msgs]
        check("T5c 会话里 user/assistant 各 1 条（没重复提问）", roles.count("user") == 1 and roles.count("assistant") == 1, roles)
    finally:
        if not KEEP:
            try:
                if task_id:
                    call("DELETE", "/api/tasks/" + task_id)
                call("DELETE", "/api/sessions/" + sid)
                con = sqlite3.connect(str(DB), timeout=10)
                n_task = con.execute("SELECT COUNT(*) FROM tasks WHERE session_id=?", (sid,)).fetchone()[0]
                con.close()
                st, jt = call("GET", "/api/tasks/" + task_id) if task_id else (0, {})
                check("T6 清理（任务/会话已删）", n_task == 0 and st == 404, {"n_task": n_task, "task_get_status": st})
                print("清理完毕，测试会话会残留于 sessions 存储文件？", "DELETE 已调用：" + str(st))
            except Exception as e:
                print("清理异常：", repr(e))
        else:
            print("保留测试会话:", sid, "任务:", task_id, "cmid:", cmid)

    failed = [r for r in results if not r[1]]
    print("\n== 汇总: %d/%d 通过 ==" % (len(results) - len(failed), len(results)))
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
