# -*- coding: utf-8 -*-
"""2026-12-18 阶段二红队测试：增量同步/资源/outbox 的边界与攻击面。

针对本次新增面：
  GET /api/brief?ver=        GET /api/resource/live      GET /api/tasks?ver=
  GET /api/agent/unread?ver= GET /api/outbox?since=       GET /api/outbox/file/{id}
只读（除 outbox 列表外不改数据）。全部走真实 wb_api（127.0.0.1:8210）。
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = r"<WB_ROOT>"
CFG = json.load(open(ROOT + r"\config.json", encoding="utf-8"))
TOK = CFG["auth"]["token"]
BASE = "http://127.0.0.1:8210"
P = F = 0


def chk(name, cond, detail=""):
    global P, F
    if cond:
        P += 1; print("[PASS]", name, detail)
    else:
        F += 1; print("[FAIL]", name, detail)


def req(path, method="GET", data=None, tok=TOK, timeout=30):
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if tok:
        r.add_header("X-WB-Token", tok)
    if data is not None:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=timeout) as x:
            return x.status, x.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return -1, str(e).encode()


# ---- 1. outbox file 路径穿越 / 非法 id ----
for bad in ["../../config.json", "..%2F..%2Fconfig.json", "..\\..\\config.json",
            "0", "0" * 40, "zzzzzzzzzzzz", "aa11bb22cc33/../x", "%2e%2e%2fconfig.json"]:
    s, b = req("/api/outbox/file/" + bad)
    txt = b[:200].decode("utf-8", "replace")
    chk("outbox file traversal rejected: " + bad[:28], s in (400, 404) and "token" not in txt.lower(), "status=%s len=%d" % (s, len(b)))

# ---- 2. outbox since 畸形 ----
for q in ["NaN", "Infinity", "-Infinity", "1e309", "-1", "0x10", "null", "__proto__", "null;drop"]:
    s, b = req("/api/outbox?limit=100&since=" + urllib.parse.quote(q))
    ok = False
    try:
        j = json.loads(b); ok = s == 200 and j.get("ok") is True and isinstance(j.get("items"), list)
    except Exception:
        pass
    chk("outbox since malformed '%s' -> no 500" % q[:14], ok, "status=%s len=%d" % (s, len(b)))

# ---- 3. since 极长 / 巨大 limit ----
s, b = req("/api/outbox?since=" + "9" * 300)
chk("outbox since 300 digits -> 200", s == 200, "status=%s" % s)
for lim in ("99999999", "-5", "0", "abc", "1e9"):
    s, b = req("/api/outbox?limit=" + lim)
    try:
        j = json.loads(b); ok = s == 200 and j.get("ok") is True and len(j.get("items", [])) <= 200
    except Exception:
        ok = False
    chk("outbox limit '%s' clamped -> <=200" % lim, ok, "status=%s" % s)

# ---- 4. tasks limit / ver 畸形 ----
for lim in ("99999999", "-1", "0", "abc"):
    s, b = req("/api/tasks?limit=" + lim)
    try:
        j = json.loads(b); ok = s == 200 and j.get("ok") is True and len(j.get("items", [])) <= 200
    except Exception:
        ok = False
    chk("tasks limit '%s' clamped" % lim, ok, "status=%s len=%d" % (s, len(b)))
s, b = req("/api/tasks?limit=5&ver=" + "a" * 5000)
chk("tasks ver 5000 chars -> 200 full", s == 200 and len(b) > 100, "status=%s len=%d" % (s, len(b)))
s, b = req("/api/brief?ver=" + "b" * 5000)
chk("brief ver 5000 chars -> 200 full", s == 200 and len(b) > 1000, "status=%s len=%d" % (s, len(b)))
s, b = req("/api/agent/unread?ver=" + "c" * 5000)
chk("unread ver 5000 chars -> 200 full", s == 200 and len(b) > 1000, "status=%s len=%d" % (s, len(b)))

# ---- 5. 错误的 method / 注入参数 ----
s, b = req("/api/outbox", method="POST", data=b"{}")
chk("POST /api/outbox not 5xx", s in (400, 404, 405), "status=%s" % s)
s, b = req("/api/outbox/save", method="POST", data=b"{}")
chk("POST /api/outbox/save unknown route -> 404/405", s in (404, 405), "status=%s" % s)
s, b = req("/api/outbox?since=1%27%20OR%201=1--")
chk("outbox since SQL-ish string -> 200", s == 200, "status=%s" % s)

# ---- 6. ver 命中校验：错误 ver 不得被当成 notModified ----
s, b = req("/api/brief?ver=deadbeefdeadbeef")
j = json.loads(b)
chk("brief wrong ver never notModified", j.get("notModified") is not True and "news" in j)
s, b = req("/api/tasks?limit=5&ver=deadbeefdeadbeef")
j = json.loads(b)
chk("tasks wrong ver never notModified", j.get("notModified") is not True and "items" in j)
s, b = req("/api/agent/unread?ver=deadbeefdeadbeef")
j = json.loads(b)
chk("unread wrong ver never notModified", j.get("notModified") is not True and "unread" in j)

# ---- 7. 新端点无鉴权全 401 ----
for p in ("/api/brief", "/api/resource/live", "/api/tasks?limit=3", "/api/agent/unread", "/api/outbox?since=0"):
    s, _ = req(p, tok="")
    chk("no-token 401 " + p, s == 401, "status=%s" % s)

# ---- 8. notModified 响应必须极小（防版本命中还带正文） ----
j = json.loads(req("/api/brief")[1]); v = j.get("ver")
s, b = req("/api/brief?ver=" + v)
chk("brief notModified tiny", s == 200 and len(b) < 200 and json.loads(b).get("notModified") is True, "len=%d" % len(b))
j = json.loads(req("/api/tasks?limit=100")[1]); v = j.get("ver")
s, b = req("/api/tasks?limit=100&ver=" + v)
chk("tasks notModified tiny", s == 200 and len(b) < 300 and json.loads(b).get("notModified") is True, "len=%d" % len(b))
j = json.loads(req("/api/agent/unread")[1]); v = j.get("ver")
s, b = req("/api/agent/unread?ver=" + v)
chk("unread notModified tiny", s == 200 and len(b) < 200 and json.loads(b).get("notModified") is True, "len=%d" % len(b))

print("SUMMARY:", "PASS" if F == 0 else "FAIL", "pass=%d fail=%d" % (P, F))
sys.exit(0 if F == 0 else 1)
