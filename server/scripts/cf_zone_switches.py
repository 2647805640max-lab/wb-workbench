# -*- coding: utf-8 -*-
"""example.com 的 Cloudflare Zone 安全开关（P0-3，2026-12-28）。

只改 example.com 这一个 zone 的 3 个设置：
  - always_use_https: on
  - hsts: enabled（max_age 31536000, include_subdomains true, preload false, nosniff true）
  - browser_integrity_check: off

用法：
  python cf_zone_switches.py           # 只读，打印当前值
  python cf_zone_switches.py --apply   # 改完后打印新值

token 从 ~/.secrets/cloudflare_token.txt 读入内存，绝不打印；任何输出里只有 zone id / 设置值。
"""
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

TOKEN_FILE = Path.home() / ".secrets" / "cloudflare_token.txt"
ZONE_NAME = "example.com"
BASE = "https://api.cloudflare.com/client/v4"


def token():
    return TOKEN_FILE.read_text(encoding="utf-8").strip()


def cf(method, path, body=None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        BASE + path, data=data, method=method,
        headers={
            "Authorization": "Bearer " + token(),
            "Content-Type": "application/json",
            "User-Agent": "wb-cf-zone-switches/1.0",
        })
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return json.loads(raw)
        except Exception:
            return {"success": False, "errors": [{"message": "HTTP %s" % e.code}]}


def main():
    apply = "--apply" in sys.argv
    zones = cf("GET", "/zones?name=" + ZONE_NAME)
    if not zones.get("success") or not zones.get("result"):
        print("ZONE LOOKUP FAILED:", json.dumps(zones.get("errors"), ensure_ascii=False))
        return 1
    z = zones["result"][0]
    zid = z["id"]
    print("zone=%s id=%s status=%s" % (z["name"], zid, z["status"]))

    # CF API 的真实设置名：HSTS = security_header（内含 strict_transport_security），
    # Browser Integrity Check = browser_check。口语名 hsts / browser_integrity_check 会 1003。
    paths = {
        "always_use_https": "/zones/%s/settings/always_use_https" % zid,
        "security_header": "/zones/%s/settings/security_header" % zid,
        "browser_check": "/zones/%s/settings/browser_check" % zid,
    }
    for name, p in paths.items():
        r = cf("GET", p)
        print("BEFORE %-26s %s" % (name, json.dumps(r.get("result"), ensure_ascii=False)
                                   if r.get("success") else "ERR " + json.dumps(r.get("errors"), ensure_ascii=False)))

    if not apply:
        print("(dry-run only; pass --apply to change)")
        return 0

    patch = {
        "always_use_https": {"value": "on"},
        "security_header": {"value": {"strict_transport_security": {
            "enabled": True, "max_age": 31536000, "include_subdomains": True,
            "preload": False, "nosniff": True}}},
        "browser_check": {"value": "off"},
    }
    rc = 0
    for name, body in patch.items():
        r = cf("PATCH", paths[name], body)
        print("PATCH  %-26s success=%s %s" % (name, r.get("success"),
              json.dumps(r.get("result"), ensure_ascii=False) if r.get("success")
              else json.dumps(r.get("errors"), ensure_ascii=False)))
        if not r.get("success"):
            rc = 1
    for name, p in paths.items():
        r = cf("GET", p)
        print("AFTER  %-26s %s" % (name, json.dumps(r.get("result"), ensure_ascii=False)
                                   if r.get("success") else "ERR " + json.dumps(r.get("errors"), ensure_ascii=False)))
    return rc


if __name__ == "__main__":
    sys.exit(main())
