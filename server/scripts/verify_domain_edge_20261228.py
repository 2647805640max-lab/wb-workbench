# -*- coding: utf-8 -*-
"""域名驱动架构优化验收（2026-12-28 23:20；2026-12-29 task-9 调整）：
  - 同域备用入口 backup.example.com + snap.example.com
  - WAF 边缘拦截未授权 /api/*（放行 health/pair/query-token 图片路径）
  - Cache Rules：status 微缓存(2s/5s) + /api/*、/f/* 绕过；/f 仍 no-store
  - status 响应头 expose/x-wb-resp-ms/server-timing
  - 手机 vc90 与旧入口/新入口健康
  - 2026-12-29：旧 plain-ip:8443 入口已随 0ae8e12 关停（TCP 拒绝连接，regress 2026-12-29 22:57 实测），
    原 A3 断言改为 SKIP 并在输出里注明原因（见 main() 的 A3 注释）；其余断言不变。
运行：python scripts\verify_domain_edge_20261228.py
退出码 = 失败数>0 ? 1 : 0；不打印 token。
"""
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(r"<WB_ROOT>")
SLUG = json.loads((ROOT / "state" / "vps_ops.json").read_text(encoding="utf-8"))["snapshot_slug"]
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
TOKEN = CFG["auth"]["token"]
OPEN = urllib.request.build_opener(urllib.request.ProxyHandler({}))
res = []


def chk(name, ok, detail=""):
    res.append((name, bool(ok)))
    print("[%s] %s  %s" % ("PASS" if ok else "FAIL", name, str(detail)[:220]))


def req(url, headers=None, timeout=20):
    h = {"User-Agent": "wb-domain-edge-verify/1.0"}
    h.update(headers or {})
    r = urllib.request.Request(url, headers=h)
    for attempt in range(3):
        try:
            with OPEN.open(r, timeout=timeout) as x:
                return x.status, {k.lower(): v for k, v in x.headers.items()}, x.read()
        except urllib.error.HTTPError as e:
            try:
                b = e.read()
            except Exception:
                b = b""
            return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, b
        except Exception as e:
            last = e
            time.sleep(0.8)
    return "ERR", {}, str(last).encode()


def main():
    skips = []
    # ---- A. 入口 ----
    # A3 旧入口 203.0.113.10.example.com:8443：2026-12-29 随 0ae8e12 关停（:8443 积极拒绝、:443 可连；
    # 见 <TMP_DIR>\wb_frontend_audit_20261229\findings\regress.md §3.3）。不再作为 FAIL 断言，记 SKIP + 原因。
    # 不要把它加回断言：主入口/备用/snap 的健康仍由 A1/A2/A4-A6 覆盖。
    skips.append("A3 old plain-ip:8443 入口已关停（0ae8e12；2026-12-29 实测 TCP 拒绝连接），不再断言")
    print("[SKIP] A3 old plain-ip health（https://203.0.113.10.example.com:8443/api/health?lite=1）已随 0ae8e12 关停，跳过")
    for name, url in (("A1 main health", "https://example.com/api/health?lite=1"),
                      ("A2 backup health", "https://backup.example.com/api/health?lite=1")):
        st, hd, b = req(url)
        try:
            j = json.loads(b.decode("utf-8", "replace"))
        except Exception:
            j = {}
        chk(name + " 200 ok", st == 200 and j.get("ok") is True, "status=%s" % st)
    st, hd, b = req("https://snap.example.com/%s/" % SLUG)
    chk("A4 snap.example.com index 200", st == 200 and len(b) > 5000 and b"<html" in b.lower()[:400],
        "status=%s bytes=%s" % (st, len(b)))
    st, hd, b = req("https://snap.example.com/%s/status.json" % SLUG)
    chk("A5 snap.example.com status.json 200", st == 200 and len(b) > 100, "status=%s bytes=%s" % (st, len(b)))
    st, hd, b = req("https://snap.example.com/%s/status.html" % SLUG)
    chk("A6 snap.example.com status.html 200", st == 200 and b"<html" in b.lower()[:400], "status=%s" % st)

    # ---- B. WAF ----
    st, hd, b = req("https://example.com/api/caps?lite=1")
    chk("B1 no-token /api/caps blocked at edge (403 HTML)", st == 403 and b"html" in b[:200].lower(),
        "status=%s" % st)
    st, hd, b = req("https://example.com/api/caps?lite=1", {"X-WB-Token": TOKEN})
    chk("B2 token /api/caps 200", st == 200, "status=%s" % st)
    st, hd, b = req("https://example.com/api/health?lite=1")
    chk("B3 no-token /api/health 200 (exempt)", st == 200, "status=%s" % st)
    st, hd, b = req("https://example.com/api/image?token=bad")
    chk("B4 query-token /api/image reaches origin (401 not edge 403)", st == 401, "status=%s" % st)
    st, hd, b = req("https://example.com/api/job/x/image?token=bad")
    chk("B5 query-token /api/job/x/image reaches origin (401)", st == 401, "status=%s" % st)
    st, hd, b = req("https://backup.example.com/api/caps?lite=1")
    chk("B6 backup host also edge-blocked (WAF zone-wide)", st == 403, "status=%s" % st)

    # ---- C. status 头 + 微缓存 ----
    st, hd, b = req("https://example.com/status.json")
    exp = (hd.get("access-control-expose-headers") or "")
    chk("C1 /status.json expose-headers 4 names",
        all(x.lower() in exp.lower() for x in ("Server-Timing", "CF-Cache-Status", "cf-ray", "X-WB-Resp-Ms")),
        exp[:100])
    import re as _re
    _xr = (hd.get("x-wb-resp-ms") or "").strip()
    _st = hd.get("server-timing") or ""
    chk("C2 /status.json x-wb-resp-ms numeric + server-timing present",
        _re.fullmatch(r"\d+(\.\d+)?", _xr) is not None and bool(_st),
        "x=%s st=%s" % (_xr, _st))
    ccs, statuses = set(), []
    for i in range(6):
        st, hd, b = req("https://example.com/status.json")
        ccs.add((hd.get("cache-control") or "").strip())
        statuses.append(hd.get("cf-cache-status", ""))
        if i:
            time.sleep(0.35)
    chk("C3 /status.json Cache-Control=max-age=2 & cf-cache HIT seen",
        any("max-age=2" in c for c in ccs) and any(s == "HIT" for s in statuses),
        "cc=%s cfs=%s" % (sorted(ccs), statuses))
    st, hd, b = req("https://example.com/status")
    chk("C4 /status Cache-Control 5s + expose",
        "max-age=5" in (hd.get("cache-control") or "")
        and "cf-cache-status" in (hd.get("access-control-expose-headers") or "").lower(),
        hd.get("cache-control", ""))
    # ---- D. 绕过缓存/不缓存 ----
    for i in range(3):
        st, hd, b = req("https://example.com/api/health?lite=1")
        chk("D%d /api/health not cached (DYNAMIC)" % (i + 1), hd.get("cf-cache-status", "") != "HIT",
            hd.get("cf-cache-status", ""))
    st, hd, b = req("https://example.com/f/nonexistent-edge-verify")
    chk("D4 /f is not edge-cached & no-store", hd.get("cf-cache-status") != "HIT" and "no-store" in (hd.get("cache-control") or ""),
        "cf=%s cc=%s" % (hd.get("cf-cache-status"), hd.get("cache-control")))

    # ---- E. 手机 ----
    import subprocess
    def run(a):
        try:
            p = subprocess.run(a, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
            return p.returncode, (p.stdout or "") + (p.stderr or "")
        except Exception as e:
            return -1, str(e)
    rc, out = run(["adb", "get-state"])
    if rc == 0 and "device" in out:
        rc, out = run(["adb", "shell", "dumpsys package com.local.workbench | grep -E 'versionCode=|versionName='"])
        import re
        m = re.search(r"versionCode=(\d+)", out)
        chk("E1 手机 App versionCode>=90", bool(m) and int(m.group(1)) >= 90, m.group(0) if m else out[:80])
    else:
        # 2026-12-29：手机离线时与 verify_four_tier 一致记 SKIP（环境缺失，不算失败）；
        # 手机在线时仍要求 versionCode>=90。退出码只由 FAIL 决定。
        skips.append("E1 adb 手机未连接（离线跳过）")
        print("[SKIP] E1 手机 adb 未连接（手机离线；插回后复跑本项）")

    fails = [r for r in res if not r[1]]
    print("\nSUMMARY total=%d pass=%d fail=%d skip=%d" % (len(res) + len(skips), len(res) - len(fails), len(fails), len(skips)))
    return 1 if fails else 0


if __name__ == "__main__":
    raise SystemExit(main())
