# -*- coding: utf-8 -*-
"""_test_idem_mixed_live.py — S1-0 最后一项：submit 和 stream 混合 20 并发同 key。

20 个线程同一 barrier 出发：10 个 POST /api/agent/submit + 10 个 POST /api/agent/stream，
同 session、同 messages、同 client_msg_id。断言：
  - 所有响应都是 200；
  - 20 条路径拿到的 task_id 完全一致（submit JSON / stream task 事件）；
  - tasks 表该 session 恰 1 行、source=direct、idem_key 有值，等至终态 done；
  - 清理 task/session/idem 映射（允许残留少量日志，不影响）。
用法 python _test_idem_mixed_live.py
"""
import concurrent.futures
import json
import sqlite3
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8210"
ROOT = Path(r"<WB_ROOT>")
TOKEN = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))["auth"]["token"]
DB = ROOT / "state" / "tasks.db"
P = F = 0


def check(name, ok, detail=""):
    global P, F
    P += 1 if ok else 0
    F += 0 if ok else 1
    print(("PASS  " if ok else "FAIL  ") + name + ("  | " + str(detail)[:300] if detail != "" else ""), flush=True)
    return bool(ok)


def req(method, path, body=None, timeout=30):
    h = {"X-WB-Token": TOKEN}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8"); h["Content-Type"] = "application/json"
    r = urllib.request.Request(BASE + path, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(r, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return e.code, {"raw": e.read().decode("utf-8", "replace")[:200]}


def stream_call(body):
    h = {"X-WB-Token": TOKEN, "Content-Type": "application/json"}
    r = urllib.request.Request(BASE + "/api/agent/stream",
                               data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                               headers=h, method="POST")
    tids = set(); errs = []; kinds = set(); status = None
    try:
        with urllib.request.urlopen(r, timeout=260) as resp:
            status = resp.status
            for raw in resp:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    o = json.loads(line[5:].strip())
                except Exception:
                    continue
                if isinstance(o, dict):
                    if o.get("task_id"):
                        tids.add(str(o.get("task_id")))
                    if o.get("type") in ("task", "done", "error"):
                        kinds.add(str(o.get("type")))
                    if o.get("type") == "error":
                        errs.append(str(o.get("error") or o.get("message") or "")[:120])
    except Exception as e:
        errs.append("EXC:" + repr(e)[:120])
    return status, tids, kinds, errs


def main():
    st, sj = req("POST", "/api/sessions", {})
    sid = ((sj or {}).get("session") or {}).get("id")
    if not sid:
        print("FAIL 建会话", st, sj); return 1
    cmid = "test-idemmixed-" + str(int(time.time() * 1000))
    body = {"session_id": sid, "client_msg_id": cmid,
            "messages": [{"role": "user", "content": "只回答数字 42，一个字符都不要多说，也不要调用工具。"}],
            "max_rounds": 1, "thinking": False, "max_tokens": 256}
    barrier = threading.Barrier(20)
    tid = None

    def do_submit(_):
        barrier.wait(timeout=20)
        return ("submit", req("POST", "/api/agent/submit", body, timeout=90))

    def do_stream(_):
        barrier.wait(timeout=20)
        return ("stream", stream_call(body))

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
            fs = [ex.submit(do_submit, i) for i in range(10)] + [ex.submit(do_stream, i) for i in range(10)]
            results = [f.result() for f in fs]
        subs = [v for kind, v in results if kind == "submit"]
        strs = [v for kind, v in results if kind == "stream"]
        sub_ids = {(r or {}).get("task_id") for st, r in subs if st == 200}
        str_ids = set()
        str_errs = []
        for st, tids, kinds, errs in strs:
            str_ids |= tids
            str_errs += errs
        ids = set(sub_ids) | str_ids
        check("混合 20 并发全部 HTTP 200",
              all(st == 200 for st, _ in subs) and all(st == 200 for st, _, _, _ in strs),
              {"submit": sorted({st for st, _ in subs}), "stream": sorted({st for st, _, _, _ in strs})})
        tid = next(iter(ids)) if len(ids) == 1 else None
        check("submit/stream 两种入口最终只有一个 task_id", len(ids) == 1 and None not in ids,
              {"ids": len(ids), "sample": list(ids)[:3], "stream_errs": str_errs[:2]})
        check("submit 响应中出现 idempotent/reused 复用标记", any((r or {}).get("idempotent") for st, r in subs),
              {"n_idem": sum(1 for st, r in subs if (r or {}).get("idempotent")),
               "reused": sum(1 for st, r in subs if (r or {}).get("reused"))})
        check("stream 全部收到 task/done 事件且没有 error", str_errs == [] and all(("task" in k or "done" in k) for _, _, k, _ in strs),
              {"stream_errs": str_errs[:3], "kinds": [sorted(k) for _, _, k, _ in strs[:2]]})
        con = sqlite3.connect(str(DB), timeout=15); con.row_factory = sqlite3.Row
        rows = con.execute("SELECT id,state,source,idem_key FROM tasks WHERE session_id=?", (sid,)).fetchall()
        con.close()
        check("DB：该会话恰 1 行 direct task 且 idem_key 有值",
              len(rows) == 1 and rows[0]["source"] == "direct" and rows[0]["idem_key"] == cmid
              and rows[0]["id"] == tid, [tuple(r) for r in rows])
        # wait done if not already
        state = rows[0]["state"] if rows else ""
        deadline = time.time() + 180
        while tid and state not in ("done", "failed", "cancelled") and time.time() < deadline:
            time.sleep(2.0)
            st, jd = req("GET", "/api/tasks/" + tid)
            state = ((jd or {}).get("task") or {}).get("state") or state
        check("任务最终 done", state == "done", state)
        # 保存 task 终态正文是否非空
        if tid:
            st, jd = req("GET", "/api/tasks/" + tid)
            tt = (jd or {}).get("task") or {}
            txt = str((tt.get("result_full") or {}).get("text") or "").strip()
            check("任务正文非空", bool(txt), txt[:40])
        # 完成后用同 key 重放 submit 一次，仍同 task
        st, again = req("POST", "/api/agent/submit", body, timeout=30)
        check("done 后 submit 重放 → 同 task_id + idempotent",
              st == 200 and again.get("task_id") == tid and again.get("idempotent") is True,
              {"status": st, "id": again.get("task_id"), "idempotent": again.get("idempotent")})
    finally:
        try:
            if tid:
                req("DELETE", "/api/tasks/" + tid)
            req("DELETE", "/api/sessions/" + sid)
            con = sqlite3.connect(str(DB), timeout=15)
            con.execute("DELETE FROM idem_keys WHERE key=?", (cmid,)); con.commit()
            n_task = con.execute("SELECT COUNT(*) FROM tasks WHERE session_id=?", (sid,)).fetchone()[0]
            n_key = con.execute("SELECT COUNT(*) FROM idem_keys WHERE key=?", (cmid,)).fetchone()[0]
            con.close()
            check("清理后该会话 task=0、idem=0", n_task == 0 and n_key == 0, {"tasks": n_task, "idem": n_key})
        except Exception as e:
            print("cleanup EXC", repr(e))
    print("\n通过 %d 条 / 失败 %d 条" % (P, F))
    return 0 if F == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
