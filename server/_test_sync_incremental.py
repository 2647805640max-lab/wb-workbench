# -*- coding: utf-8 -*-
"""2026-12-18: incremental sync API tests against live wb_api."""
import json, sys, time, urllib.request, urllib.error

ROOT = r"<WB_ROOT>"
CFG = json.load(open(ROOT + r"\config.json", encoding="utf-8"))
TOK = CFG["auth"]["token"]
BASE = "http://127.0.0.1:8210"
P = F = 0
def chk(name, cond, detail=""):
    global P, F
    if cond: P += 1; print("[PASS]", name, detail)
    else: F += 1; print("[FAIL]", name, detail)

def get(path, tok=TOK):
    req = urllib.request.Request(BASE + path)
    if tok: req.add_header("X-WB-Token", tok)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

s, b = get("/api/resource"); live_before = len(b)
s2, b2 = get("/api/resource/live"); live_after = len(b2)
chk("resource/live 200", s2 == 200 and json.loads(b2).get("ok") is True)
chk("live smaller (no brief)", live_after < live_before * 0.5, "before=%d after=%d" % (live_before, live_after))
d = json.loads(b2); chk("live has mode/gpu/queue & no brief", 'brief' not in d and 'gpu' in d and 'queue' in d and 'mode' in d)

# brief
s, b = get("/api/brief"); j = json.loads(b); ver = j.get("ver")
chk("brief has ver", s == 200 and bool(ver), "ver=%s size=%d" % (ver, len(b)))
s, b = get("/api/brief?ver=" + ver); j2 = json.loads(b)
chk("brief ver unchanged -> notModified small", j2.get("notModified") is True and len(b) < 200, "size=%d" % len(b))
s, b = get("/api/brief?ver=deadbeefdeadbeef"); j3 = json.loads(b)
chk("brief ver mismatch -> full", j3.get("ver") == ver and "news" in j3, "size=%d" % len(b))

# tasks
s, b = get("/api/tasks?limit=100"); tj = json.loads(b); tver = tj.get("ver")
chk("tasks has ver", s == 200 and bool(tver), "ver=%s size=%d" % (tver, len(b)))
s, b = get("/api/tasks?limit=100&ver=" + tver); tj2 = json.loads(b)
chk("tasks unchanged -> notModified", tj2.get("notModified") is True and len(b) < 200, "size=%d" % len(b))
s, b = get("/api/tasks?limit=100&ver=bad"); tj3 = json.loads(b)
chk("tasks bad ver -> full", tj3.get("ver") == tver and "items" in tj3)

# unread
s, b = get("/api/agent/unread"); uj = json.loads(b); uver = uj.get("ver")
chk("unread has ver", s == 200 and bool(uver), "ver=%s count=%s size=%d" % (uver, uj.get("count"), len(b)))
s, b = get("/api/agent/unread?ver=" + uver); uj2 = json.loads(b)
chk("unread unchanged -> notModified", uj2.get("notModified") is True and len(b) < 200, "size=%d" % len(b))
s, b = get("/api/agent/unread?ver=bad"); uj3 = json.loads(b)
chk("unread bad ver -> full", uj3.get("ver") == uver and "unread" in uj3)

# outbox since
s, b = get("/api/outbox?limit=100"); oj = json.loads(b); latest = oj.get("latest")
chk("outbox has latest", s == 200 and oj.get("ok") is True and "latest" in oj, "total=%s latest=%s size=%d" % (oj.get("total"), latest, len(b)))
s, b = get("/api/outbox?limit=100&since=%s" % latest); oj2 = json.loads(b)
chk("outbox since latest -> delta empty small", oj2.get("delta") is True and len(oj2.get("items", [])) == 0 and len(b) < 400, "size=%d" % len(b))
s, b = get("/api/outbox?limit=100&since=0"); oj3 = json.loads(b)
chk("outbox since 0 -> delta full items", oj3.get("delta") is True and len(oj3.get("items", [])) == len(oj.get("items", [])))
s, b = get("/api/outbox?limit=100&since=abc"); oj4 = json.loads(b)
chk("outbox bad since -> full compatible", oj4.get("ok") is True and oj4.get("delta") is False, "size=%d" % len(b))

# auth required
for p in ("/api/resource/live", "/api/brief", "/api/tasks?limit=5", "/api/outbox?since=0"):
    s, _ = get(p, tok="")
    chk("no token 401 for " + p, s == 401, "status=%s" % s)

print("SUMMARY:", "PASS" if F == 0 else "FAIL", "pass=%d fail=%d" % (P, F))
sys.exit(0 if F == 0 else 1)
