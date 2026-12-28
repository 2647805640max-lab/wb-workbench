# -*- coding: utf-8 -*-
"""example.com 公网通道验收自检（2026-12-28 P0-1/2/3 的可复跑判据）。

用法：
  python <WB_ROOT>\\scripts\\verify_cf_setup.py

逐项打印 PASS / FAIL / SKIP，退出码 = FAIL 数量 >0 ? 1 : 0。
不打印任何 token 原值；ADB 不可用时手机项记 SKIP，不判 FAIL。
"""
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(r"<WB_ROOT>")
ADB = r"<TOOLS_DIR>/rea\platform-tools\adb.exe"
TASK = "WB-CF-Tunnel"
PHONE_NOTE = "/sdcard/Documents/DSH-Notes/.pc-bridge.md"
results = []


def chk(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print("[%s] %s  %s" % ("PASS" if ok else "FAIL", name, detail))


def skip(name, detail=""):
    results.append((name, None, detail))
    print("[SKIP] %s  %s" % (name, detail))


def run(args, timeout=30):
    try:
        p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=timeout)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return -1, str(e)


def main():
    # 1. 计划任务 + SYSTEM 进程
    # 注意：以管理员身份注册的 SYSTEM 任务，非管理员 token 查询会 Access denied
    #（schtasks /Query、GetOwner、读 CommandLine 都会失败），所以非管理员时改为
    # 核对安装脚本留下的 setup-result.txt；要逐项实测请用管理员 PowerShell 跑本脚本。
    rc, out = run(["powershell", "-NoProfile", "-Command",
                   "([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent())"
                   ".IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)"])
    admin = "True" in out
    rc, out = run(["powershell", "-NoProfile", "-Command",
                   "(Get-Process cloudflared -ErrorAction SilentlyContinue | Measure-Object).Count"])
    n_proc = int(re.search(r"\d+", out).group(0)) if re.search(r"\d+", out) else 0
    chk("cloudflared 进程存在", n_proc >= 1, "count=%d" % n_proc)
    if admin:
        rc, out = run(["schtasks", "/Query", "/TN", TASK, "/FO", "LIST", "/V"])
        chk("任务存在", rc == 0, "rc=%d" % rc)
        if rc == 0:
            chk("任务 Run As User=SYSTEM", re.search(r"Run As User:\s*SYSTEM", out) is not None, "")
            chk("任务 Trigger=At startup", re.search(r"(At startup|启动时|在系统启动时)", out, re.I) is not None, "")
        rc, out = run(["powershell", "-NoProfile", "-Command",
                       "Get-CimInstance Win32_Process -Filter \"Name='cloudflared.exe'\" | "
                       "ForEach-Object { $o=Invoke-CimMethod -InputObject $_ -MethodName GetOwner; "
                       "\"$($_.ProcessId)|$($o.Domain)\\$($o.User)\" }"])
        procs = [x.strip() for x in out.splitlines() if "|" in x]
        chk("cloudflared owner=SYSTEM", any(x.endswith("\\SYSTEM") for x in procs),
            ", ".join(x.split("|")[-1] for x in procs))
        # 运行中的命令行不得带 --token 明文（应走 --token-file）
        rc, out = run(["powershell", "-NoProfile", "-Command",
                       "Get-CimInstance Win32_Process -Filter \"Name='cloudflared.exe'\" | "
                       "ForEach-Object { $_.CommandLine }"])
        chk("命令行不含 --token 明文", ("--token " not in out) and ("--token-file" in out), "")
    else:
        ev = Path(r"C:\ProgramData\wb-cf-tunnel\setup-result.txt")
        txt = ev.read_text(encoding="utf-8", errors="replace") if ev.exists() else ""
        ok = ("task registered: state=Ready" in txt and "runAs=SYSTEM" in txt
              and "MSFT_TaskBootTrigger" in txt and "limit=PT0S" in txt
              and "owner=NT AUTHORITY\\SYSTEM" in txt and "SETUP_DONE" in txt
              and "registered=True" in txt and "killed old temporary pid=" in txt)
        if ok:
            skip("任务存在/Run As=SYSTEM/AtStartup", "非管理员不实测；安装结果文件已核对")
            skip("cloudflared owner=SYSTEM", "非管理员不实测；安装结果文件已核对")
            skip("命令行不含 --token 明文", "非管理员不实测；wrapper 用 --token-file")
        else:
            chk("安装结果文件证据", False, str(ev))

    # 2. config.json / .pc-bridge.md
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8-sig"))
    chk("config.links.public=example.com", cfg["links"]["public"] == "https://example.com",
        cfg["links"]["public"])
    local_note = (ROOT / ".pc-bridge.md").read_text(encoding="utf-8")
    m = re.search(r"^base:\s*(\S+)", local_note, re.M)
    chk(".pc-bridge.md base=example.com", bool(m) and m.group(1) == "https://example.com",
        m.group(1) if m else "no base line")

    # 3. public health（links.public=true）
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request("https://example.com/api/health",
                                     headers={"User-Agent": "wb-api-selfcheck/1.1"})
        with opener.open(req, timeout=20) as r:
            body = json.loads(r.read().decode("utf-8"))
            chk("https health 200 + links.public=true",
                r.status == 200 and (body.get("links") or {}).get("public") is True,
                "status=%s links=%s" % (r.status, json.dumps(body.get("links"), ensure_ascii=False)))
    except Exception as e:
        chk("https health 200 + links.public=true", False, str(e)[:120])

    # 4. HTTP -> HTTPS 301
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        # 不跟随跳转
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a, **k):
                return None
        opener = urllib.request.build_opener(NoRedirect, urllib.request.ProxyHandler({}))
        try:
            opener.open("http://example.com/api/health", timeout=20)
            loc = ""
            code = 200
        except urllib.error.HTTPError as e:
            code = e.code
            loc = e.headers.get("Location", "")
        chk("http 301 -> https", code == 301 and loc.startswith("https://example.com"), "code=%s loc=%s" % (code, loc))
    except Exception as e:
        chk("http 301 -> https", False, str(e)[:120])

    # 5. HSTS + nosniff + 默认 urllib UA 不被 403
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open("https://example.com/api/health", timeout=20) as r:
            sts = r.headers.get("Strict-Transport-Security", "")
            xcto = r.headers.get("X-Content-Type-Options", "")
            chk("HSTS max-age=31536000; includeSubDomains",
                "max-age=31536000" in sts and "includeSubDomains" in sts, sts)
            chk("X-Content-Type-Options: nosniff", xcto.lower() == "nosniff", xcto)
            chk("默认 Python-urllib UA 不被 BIC 403", r.status == 200, "status=%d" % r.status)
    except Exception as e:
        chk("HSTS/浏览器完整性检查", False, str(e)[:120])

    # 6. CF API 只读复核（token 不打印）
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import cf_zone_switches as cfs  # noqa: E402
        zones = cfs.cf("GET", "/zones?name=example.com")
        zid = zones["result"][0]["id"]
        a = cfs.cf("GET", "/zones/%s/settings/always_use_https" % zid)
        s = cfs.cf("GET", "/zones/%s/settings/security_header" % zid)
        b = cfs.cf("GET", "/zones/%s/settings/browser_check" % zid)
        chk("CF always_use_https=on", a.get("result", {}).get("value") == "on", str(a.get("result", {}).get("value")))
        sts_v = (s.get("result", {}).get("value") or {}).get("strict_transport_security") or {}
        chk("CF HSTS enabled & 31536000 & subdomains & nosniff & !preload",
            sts_v.get("enabled") is True and sts_v.get("max_age") == 31536000
            and sts_v.get("include_subdomains") is True and sts_v.get("nosniff") is True
            and sts_v.get("preload") is False, json.dumps(sts_v))
        chk("CF browser_check=off", b.get("result", {}).get("value") == "off", str(b.get("result", {}).get("value")))
    except Exception as e:
        chk("CF API 只读复核", False, str(e)[:120])

    # 7. GitHub endpoint.json
    try:
        import base64
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(
            "https://api.github.com/repos/your-github-user/wb-bridge/contents/endpoint.json",
            headers={"User-Agent": "wb-check", "Accept": "application/vnd.github+json"})
        with opener.open(req, timeout=20) as r:
            d = json.loads(r.read().decode("utf-8"))
            payload = json.loads(base64.b64decode(d["content"]).decode("utf-8"))
            chk("endpoint.json base=example.com", payload.get("base") == "https://example.com",
                "%s model=%s" % (payload.get("base"), payload.get("model")))
    except Exception as e:
        chk("endpoint.json", False, str(e)[:120])

    # 8. 手机侧（ADB；不在场则 SKIP）
    if not Path(ADB).exists():
        skip("手机侧", "adb 不在")
    else:
        rc, out = run([ADB, "get-state"])
        if rc != 0 or "device" not in out:
            skip("手机侧", "未连接")
        else:
            rc, out = run([ADB, "shell", "cat", PHONE_NOTE])
            m = re.search(r"^base:\s*(\S+)", out, re.M)
            chk("手机笔记 base=example.com", rc == 0 and bool(m) and m.group(1) == "https://example.com",
                m.group(1) if m else ("rc=%d" % rc))
            rc, out = run([ADB, "shell", "appops", "get", "com.local.workbench", "MANAGE_EXTERNAL_STORAGE"])
            chk("工作台 MANAGE_EXTERNAL_STORAGE=allow", "allow" in out, out.strip()[:80])

    fails = [r for r in results if r[1] is False]
    skips = [r for r in results if r[1] is None]
    print("\nSUMMARY total=%d pass=%d fail=%d skip=%d" % (
        len(results), len(results) - len(fails) - len(skips), len(fails), len(skips)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
