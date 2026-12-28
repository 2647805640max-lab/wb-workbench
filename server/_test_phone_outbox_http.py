# -*- coding: utf-8 -*-
"""2026-12-18：/api/outbox* 真 HTTP 验收（需要 wb_api 在线）。"""
import hashlib, json, os, sys, time, urllib.request, urllib.error

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
CFG = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
TOK = CFG["auth"]["token"]
BASE = "http://127.0.0.1:8210"
P = F = 0


def chk(name, cond, detail=""):
    global P, F
    if cond:
        P += 1; print("[PASS]", name, detail)
    else:
        F += 1; print("[FAIL]", name, detail)


def get(path, token=TOK):
    req = urllib.request.Request(BASE + path)
    if token:
        req.add_header("X-WB-Token", token)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


import tools, phone_outbox
probe = os.path.join(ROOT, "_po_http_probe.txt")
open(probe, "wb").write("http probe 中文\n".encode("utf-8") * 50)
t0 = time.time()
r = tools.t_send_to_phone(paths=[probe], text="HTTP 验收")
chk("send_to_phone ok", r.get("ok") is True, r.get("message"))
iid = r["sent"][0]["id"]
want = open(probe, "rb").read()

s, h, b = get("/api/outbox")
d = json.loads(b)
chk("GET /api/outbox 200+ok", s == 200 and d.get("ok") is True)
names = [x["id"] for x in d.get("items", [])]
chk("listing contains new id", iid in names, "count=%d" % len(names))
s2, _, _ = get("/api/outbox", token="")
chk("no token 401", s2 == 401, "status=%s" % s2)

s, h, b = get("/api/outbox/file/" + iid)
chk("GET file by path bytes match", s == 200 and b == want, "len=%d ct=%s" % (len(b), h.get("Content-Type")))
chk("sha256 matches", hashlib.sha256(b).hexdigest() == hashlib.sha256(want).hexdigest())
s, h, b = get("/api/outbox/file?id=" + iid + "&dl=1")
chk("GET file?id&dl=1 attachment", s == 200 and b == want and "attachment" in (h.get("Content-Disposition") or ""),
    h.get("Content-Disposition", ""))
s, h, b = get("/api/outbox/file/000000000000")
chk("missing id 404 json", s == 404 and json.loads(b).get("error") == "E_OUTBOX_NOTFOUND")
s, h, b = get("/api/outbox/file/..%2F..%2Fconfig.json")
chk("traversal 404", s == 404)
s, h, b = get("/api/outbox", token="wrong")
chk("wrong token 401", s == 401)

# cleanup the probe item so state stays clean
phone_outbox.delete(iid)
try: os.remove(probe)
except OSError: pass
s, h, b = get("/api/outbox")
chk("after delete gone", iid not in [x["id"] for x in json.loads(b).get("items", [])])
print("SUMMARY:", "PASS" if F == 0 else "FAIL", "pass=%d fail=%d" % (P, F), "elapsed=%.1fs" % (time.time() - t0))
sys.exit(0 if F == 0 else 1)
