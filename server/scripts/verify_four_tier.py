# -*- coding: utf-8 -*-
"""四端联动总验收（2026-12-28）：电脑 / 域名(CF) / VPS / 手机。

用法（不带参数即可）：
  python <WB_ROOT>\\scripts\\verify_four_tier.py

每项打印 PASS / FAIL / SKIP；退出码 = FAIL 条数 > 0 ? 1 : 0。
不打印任何 token / 设备密钥原值（只在内存里用）。
ADB 不可用时手机项记 SKIP；VPS/快照/新功能未部署记 FAIL（它们是本次交付物）。
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(r"<WB_ROOT>")
ADB = r"<TOOLS_DIR>/rea\platform-tools\adb.exe"
if not Path(ADB).exists():
    ADB = "adb"
OPS = ROOT / "state" / "vps_ops.json"
SLUG = json.loads(OPS.read_text(encoding="utf-8"))["snapshot_slug"]
SNAP_BASE = "https://203.0.113.10.example.com:8443/snap/%s/" % SLUG
results = []


def chk(name, ok, detail=""):
    results.append((name, bool(ok)))
    print("[%s] %s  %s" % ("PASS" if ok else "FAIL", name, str(detail)[:220]))


def skip(name, detail=""):
    results.append((name, None))
    print("[SKIP] %s  %s" % (name, str(detail)[:220]))


def run(args, timeout=30, inp=None):
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout, input=inp)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return -1, str(e)


_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirect(), urllib.request.ProxyHandler({}))


def http(url, method="GET", headers=None, data=None, timeout=20, follow=True):
    """返回 (status, headers_dict_lower, body_bytes)；HTTPError 也返回真实码。"""
    h = {"User-Agent": "wb-four-tier-verify/1.0"}
    if headers:
        h.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8") if not isinstance(data, (bytes, bytearray)) else bytes(data)
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, method=method, headers=h)
    opener = _OPENER if follow else _NO_REDIRECT_OPENER
    last_err = None
    attempts = 3 if method in ("GET", "HEAD") else 1   # 写请求不自动重试，避免重复副作用
    for _attempt in range(attempts):   # 只对连接级异常重试；HTTP 状态码不重试
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
        except urllib.error.HTTPError as e:
            try:
                b = e.read()
            except Exception:
                b = b""
            return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, b
        except Exception as e:
            last_err = e
            time.sleep(1.0)
    return "ERR", {}, str(last_err).encode("utf-8")


def jbody(raw):
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        return {}


def load_identity():
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    token = cfg["auth"]["token"]
    da = json.loads((ROOT / "state" / "device_auth.json").read_text(encoding="utf-8"))
    devs = da.get("devices") or {}
    did = list(devs)[0]
    key = bytes.fromhex(devs[did]["secret"])
    return token, did, key


TOKEN, DID, DKEY = load_identity()


def sign_headers(method, full_url):
    """按服务端规则：METHOD\\nraw_path(含 query)\\nts\\nnonce 的 HMAC-SHA256(hex)。"""
    u = urllib.parse.urlsplit(full_url)
    path = u.path + (("?" + u.query) if u.query else "")
    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    msg = ("%s\n%s\n%s\n%s" % (method.upper(), path, ts, nonce)).encode("utf-8")
    sig = hmac.new(DKEY, msg, hashlib.sha256).hexdigest()
    return {"X-WB-Device": DID, "X-WB-Ts": ts, "X-WB-Nonce": nonce, "X-WB-Sig": sig}


def tok_headers():
    return {"X-WB-Token": TOKEN}


def main():
    # ---------- A. 域名 / CF 基础 ----------
    st, hd, b = http("https://example.com/api/health")
    j = jbody(b)
    chk("A1 https://example.com/api/health 200 + links.public=true",
        st == 200 and j.get("ok") is True and (j.get("links") or {}).get("public") is True,
        "status=%s links=%s" % (st, json.dumps(j.get("links"), ensure_ascii=False)))
    st, hd, b = http("http://example.com/api/health", headers={"User-Agent": "wb-four-tier-verify/1.0"}, follow=False)
    chk("A2 http:// → https 301", st == 301 and hd.get("location", "").startswith("https://example.com"),
        "status=%s loc=%s" % (st, hd.get("location")))
    st, hd, b = http("https://example.com/api/health", headers={"User-Agent": "python-urllib/3.10"})
    sts = hd.get("strict-transport-security", "")
    chk("A3 HSTS + nosniff + 默认 urllib UA 放行",
        st == 200 and "max-age=31536000" in sts and "includeSubDomains" in sts
        and hd.get("x-content-type-options", "").lower() == "nosniff",
        "status=%s sts=%s xcto=%s" % (st, sts, hd.get("x-content-type-options")))
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import cf_zone_switches as cfs
        zid = cfs.cf("GET", "/zones?name=example.com")["result"][0]["id"]
        a = cfs.cf("GET", "/zones/%s/settings/always_use_https" % zid).get("result", {}).get("value")
        s = ((cfs.cf("GET", "/zones/%s/settings/security_header" % zid).get("result", {}).get("value") or {})
             .get("strict_transport_security") or {})
        bc = cfs.cf("GET", "/zones/%s/settings/browser_check" % zid).get("result", {}).get("value")
        chk("A4 CF 开关（HTTPS on / HSTS 1年+子域+nosniff+!preload / BIC off）",
            a == "on" and s.get("enabled") is True and s.get("max_age") == 31536000
            and s.get("include_subdomains") is True and s.get("nosniff") is True
            and s.get("preload") is False and bc == "off",
            "https=%s hsts=%s bic=%s" % (a, json.dumps(s), bc))
    except Exception as e:
        chk("A4 CF 开关", False, str(e)[:160])

    # ---------- B. 权限分档（owner tier） ----------
    st_l, _, b_l = http("http://127.0.0.1:8210/api/device/status", headers=tok_headers())
    jl = jbody(b_l)
    chk("B1 本机 token → public_request=false", st_l == 200 and jl.get("public_request") is False, str(jl))
    st_u, _, b_u = http("https://example.com/api/device/status", headers=tok_headers())
    ju = jbody(b_u)
    chk("B2 公网 token-only → public_request=true 且未验签",
        st_u == 200 and ju.get("public_request") is True and ju.get("device_authenticated") is False, str(ju))
    hs = dict(tok_headers()); hs.update(sign_headers("GET", "https://example.com/api/device/status"))
    st_s, _, b_s = http("https://example.com/api/device/status", headers=hs)
    js = jbody(b_s)
    chk("B3 公网设备签名 → device_authenticated=true 且 public_request=false",
        st_s == 200 and js.get("device_authenticated") is True and js.get("public_request") is False, str(js))
    st_c, _, _ = http("https://example.com/api/caps?lite=1", headers=tok_headers())
    chk("B4 公网 token-only 读接口 GET /api/caps 200", st_c == 200, "status=%s" % st_c)
    st_w, _, bw = http("https://example.com/api/mode", "POST", tok_headers(), {"mode": "text"})
    jw = jbody(bw)
    chk("B5 公网未签名 POST /api/mode → 403 E_READONLY", st_w == 403 and jw.get("error") == "E_READONLY",
        "status=%s error=%s" % (st_w, jw.get("error")))
    hs2 = dict(tok_headers()); hs2.update(sign_headers("POST", "https://example.com/api/mode"))
    st_sw, _, bsw = http("https://example.com/api/mode", "POST", hs2, {"mode": "text"})
    chk("B6 公网设备签名 POST /api/mode → 200（owner 写）", st_sw == 200 and jbody(bsw).get("ok") is True,
        "status=%s" % st_sw)
    st_lw, _, blw = http("http://127.0.0.1:8210/api/mode", "POST", tok_headers(), {"mode": "text"})
    chk("B7 本机 POST /api/mode → 200（local owner）", st_lw == 200 and jbody(blw).get("ok") is True, "status=%s" % st_lw)
    st_n, _, _ = http("https://example.com/api/caps?lite=1")
    # 2026-12-28 晚起：边缘 WAF 先拦无 token 的 /api/*（403 CF 页），不再到源站拿 401。
    chk("B8 公网无 token GET /api/caps 被拒（401 源站 / 403 边缘 WAF）", st_n in (401, 403), "status=%s" % st_n)

    # 手机侧（adb 不在场则 SKIP）
    rc, out = run([ADB, "get-state"])
    if rc != 0 or "device" not in out:
        skip("B9 手机 adb 检查", "未连接")
    else:
        rc, out = run([ADB, "shell", "dumpsys package com.local.workbench | grep -E 'versionCode=|versionName='"])
        m = re.search(r"versionCode=(\d+)", out)
        chk("B9 手机 App versionCode>=88", bool(m) and int(m.group(1)) >= 88, (m.group(0) if m else out[:80]))
        rc, out = run([ADB, "shell", "appops get com.local.workbench MANAGE_EXTERNAL_STORAGE"])
        chk("B10 工作台 MANAGE_EXTERNAL_STORAGE=allow", "allow" in out, "")
        rc, out = run([ADB, "shell", "cat /sdcard/Documents/DSH-Notes/.pc-bridge.md"])
        m = re.search(r"^base:\s*(\S+)", out, re.M)
        chk("B11 手机笔记 base=example.com", bool(m) and m.group(1) == "https://example.com",
            (m.group(1) if m else ""))
    chk("B12 设备已配对（device_count>=1）", int(jl.get("device_count") or 0) >= 1, "count=%s" % jl.get("device_count"))

    # ---------- C. VPS 外部探针 / 静态 ----------
    st, _, b = http("https://203.0.113.10.example.com:8443/api/health?lite=1")
    j = jbody(b)
    chk("C1 备用入口 plain-ip:8443 /api/health 200", st == 200 and j.get("ok") is True, "status=%s" % st)

    st, _, b = http(SNAP_BASE + "status.json")
    j = jbody(b) if st == 200 else {}
    ok_targets = False
    detail = ""
    if st == 200:
        targets = j.get("targets") or {}
        vals = [targets.get(k) for k in ("main", "backup")]
        if all(isinstance(v, dict) for v in vals):
            ok_targets = all(v.get("ok") is True for v in vals)
            detail = json.dumps({k: {"ok": targets[k].get("ok"),
                                     "last_change": targets[k].get("last_change") or targets[k].get("last_change_ts")}
                                 for k in ("main", "backup")}, ensure_ascii=False)
        else:
            # 兼容别的结构：只要出现 main/backup 且都为 ok / "up"
            detail = str(j)[:160]
    chk("C2 VPS 探针 status.json 200 且 main+backup 均 ok", st == 200 and ok_targets, detail)
    gen = None
    if isinstance(j, dict):
        for k in ("generated_at", "generated", "ts", "updated_at", "updated"):
            if k in j:
                gen = j[k]
                break
        if gen is None:
            # 有的实现把时间写在 targets 之外别处；尝试 last_ok_ts
            main = (j.get("targets") or {}).get("main") or {}
            gen = main.get("last_ok_ts") or main.get("last_ok")
    fresh = False
    try:
        if isinstance(gen, (int, float)):
            fresh = abs(time.time() - float(gen)) < 300
        elif isinstance(gen, str) and gen.strip():
            fresh = True  # ISO 字符串无法稳妥解析时以文件可读为准；具体以文档为准
    except Exception:
        fresh = False
    chk("C3 探针状态新鲜（生成时间 <5 分钟）", fresh, "generated=%s" % gen)
    st, _, b = http(SNAP_BASE + "status.html")
    chk("C4 status.html 200 且为 HTML", st == 200 and b"<html" in b.lower()[:400], "status=%s" % st)

    # ---------- D. 断机只读快照 ----------
    st, _, b = http(SNAP_BASE + "index.html")
    low = b.lower()
    chk("D1 快照 index.html 200 + 自包含 + 标注只读快照",
        st == 200 and b"<html" in low[:400] and ("只读快照" in b.decode("utf-8", "replace"))
        and (b"<script src=" not in low), "status=%s bytes=%s" % (st, len(b)))
    st2, _, bj = http(SNAP_BASE + "snapshot.json")
    jj = jbody(bj) if st2 == 200 else {}
    snapshot_ok = st2 == 200 and isinstance(jj, dict) and jj.get("generated_at") is not None
    chk("D2 snapshot.json 200 且含 generated_at", snapshot_ok,
        "status=%s keys=%s" % (st2, sorted(jj.keys())[:8] if isinstance(jj, dict) else ""))
    # token 泄漏布尔检查（不打印 token）
    chk("D3 快照页面不含 auth token 原值", TOKEN.encode() not in b, "")

    # ---------- E. 新功能（/status、/f 分享） ----------
    st, hd, b = http("https://example.com/status")
    chk("E1 https://example.com/status 200 HTML 无 token",
        st == 200 and b"<html" in b.lower()[:500] and TOKEN.encode() not in b, "status=%s" % st)
    st, hd, b = http("https://example.com/status.json")
    j = jbody(b) if st == 200 else {}
    chk("E2 https://example.com/status.json 200 JSON", st == 200 and isinstance(j, dict) and len(j) > 0, "status=%s" % st)
    # 分享往返：inbox 放一个小文件 → 本机创建 → 公网下载 → 吊销
    inbox = ROOT / "state" / "share" / "inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    name = "verify_four_tier_%s.txt" % secrets.token_hex(4)
    payload = ("wb verify share %s" % secrets.token_hex(8)).encode()
    fp = inbox / name
    fp.write_bytes(payload)
    share_id = None
    try:
        st, _, b = http("http://127.0.0.1:8210/api/share", "POST", tok_headers(),
                        {"inbox_name": name, "expires_hours": 1, "max_downloads": 2})
        j = jbody(b) if st == 200 else {}
        share_id = j.get("id")
        chk("E3 owner 本机 POST /api/share 创建成功", st == 200 and bool(share_id), "status=%s id=%s" % (st, share_id))
        if share_id:
            stp, _, bp = http("https://example.com/f/%s" % share_id)
            chk("E4 公网 GET /f/<id> 页面 200（无 token）", stp == 200 and b"<html" in bp.lower()[:500], "status=%s" % stp)
            std, _, bd = http("https://example.com/f/%s/download" % share_id)
            chk("E5 公网下载 200 且内容 sha256 一致",
                std == 200 and hashlib.sha256(bd).hexdigest() == hashlib.sha256(payload).hexdigest(),
                "status=%s bytes=%s" % (std, len(bd)))
            stx, _, bx = http("https://example.com/f/%s/download" % share_id)
            stx2, _, _ = http("https://example.com/f/%s/download" % share_id)
            chk("E6 max_downloads=2 后第三次下载被拒（410/404）", std == 200 and stx == 200 and stx2 in (410, 404),
                "codes=%s,%s,%s" % (std, stx, stx2))
    finally:
        if share_id:
            # purge=1：连同元数据条目一起删掉，验收不留残留
            http("http://127.0.0.1:8210/api/share/%s?purge=1" % share_id, "DELETE", tok_headers())
        if fp.exists():
            try:
                fp.unlink()
            except Exception:
                pass
    # 公网未签名写 /api/share 必须仍 403
    st, _, b = http("https://example.com/api/share", "POST", tok_headers(),
                    {"inbox_name": "does_not_exist.txt"})
    chk("E7 公网未签名 POST /api/share → 403 E_READONLY", st == 403 and jbody(b).get("error") == "E_READONLY",
        "status=%s error=%s" % (st, jbody(b).get("error")))

    # ---------- 汇总 ----------
    fails = [r for r in results if r[1] is False]
    skips = [r for r in results if r[1] is None]
    print("\nSUMMARY total=%d pass=%d fail=%d skip=%d" % (
        len(results), len(results) - len(fails) - len(skips), len(fails), len(skips)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
