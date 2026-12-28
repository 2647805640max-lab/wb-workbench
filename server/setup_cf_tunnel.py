#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把 example.com 接到 Cloudflare named tunnel（替代 ssh -R / VPS 8443）。

前置（都完成后才能跑 --create）：
  1. dash.cloudflare.com 添加 example.com，状态 Active（NS 已从阿里云改到 CF）
  2. 本机跑过 `cloudflared tunnel login`，生成 ~/.cloudflared/cert.pem
     （会弹浏览器，登录后点 Authorize）

用法：
  python setup_cf_tunnel.py --check           # 检查前置条件
  python setup_cf_tunnel.py --create          # 建 tunnel + 写 config + 路由 DNS + 校验
  python setup_cf_tunnel.py --verify          # 实测 https://example.com
  python setup_cf_tunnel.py --print-task      # 打印开机自启任务说明（2026-12-28 起为 token 方式）

设计：
  - 幂等：tunnel 已存在就复用；config.yml 每次覆盖重写
  - 上游固定 127.0.0.1:8219（wb_pubproxy，会加 X-WB-Origin: public → 只读）
  - 不碰 wb_api / 手机 base —— 切换是另一条 --cutover 手工步骤
"""

import json
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CF = HERE / "cloudflared.exe"
CF_DIR = Path.home() / ".cloudflared"
CERT = CF_DIR / "cert.pem"
CONFIG = CF_DIR / "config.yml"
TUNNEL_NAME = "wb-pc"
HOSTNAME = "example.com"
UPSTREAM = "http://127.0.0.1:8219"


def run(args, **kw):
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", **kw)


def cf(*args, **kw):
    """跑 cloudflared.exe，返回 (rc, stdout+stderr)"""
    p = run([str(CF), *args], **kw)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def check():
    ok = True
    if not CF.exists():
        print("[FAIL] 找不到 cloudflared.exe:", CF)
        ok = False
    else:
        rc, out = cf("--version")
        print("[ ok ] cloudflared:", out.strip().splitlines()[0] if out.strip() else "?")
    if not CERT.exists():
        print("[FAIL] 缺 ~/.cloudflared/cert.pem —— 先跑: cloudflared.exe tunnel login")
        ok = False
    else:
        print("[ ok ] cert.pem 存在")
    # 上游活着没
    try:
        with urllib.request.urlopen("http://127.0.0.1:8219/api/health", timeout=5) as r:
            print("[ ok ] 上游 8219:", r.status)
    except Exception as e:
        print("[FAIL] 上游 8219 不通:", e)
        ok = False
    # 域名解析是否已到 CF（NS 生效后才有）
    try:
        import socket
        ip = socket.gethostbyname(HOSTNAME)
        print("[info] %s -> %s" % (HOSTNAME, ip))
    except Exception:
        print("[info] %s 尚无解析（NS 未生效/路由未建）" % HOSTNAME)
    return ok


def tunnel_id():
    rc, out = cf("tunnel", "list", "--output", "json")
    if rc != 0:
        return None, out
    try:
        data = json.loads(out)
    except Exception:
        return None, out
    for t in data:
        if t.get("name") == TUNNEL_NAME:
            return t.get("id"), ""
    return None, ""


def create():
    if not CERT.exists():
        print("[FAIL] 先 cloudflared tunnel login")
        return 1
    tid, err = tunnel_id()
    if tid:
        print("[info] tunnel 已存在:", TUNNEL_NAME, tid)
    else:
        rc, out = cf("tunnel", "create", TUNNEL_NAME)
        print(out.strip()[-500:])
        tid, _ = tunnel_id()
        if not tid:
            print("[FAIL] 建 tunnel 失败")
            return 1
    # 写 config.yml
    CF_DIR.mkdir(parents=True, exist_ok=True)
    cred = CF_DIR / ("%s.json" % tid)
    cfg = (
        "tunnel: %s\n"
        "credentials-file: %s\n"
        "protocol: auto\n\n"
        "ingress:\n"
        "  - hostname: %s\n"
        "    service: %s\n"
        "    originRequest:\n"
        "      noTLSVerify: true\n"
        "      connectTimeout: 10s\n"
        "  - service: http_status:404\n"
    ) % (tid, str(cred).replace("\\", "/"), HOSTNAME, UPSTREAM)
    CONFIG.write_text(cfg, encoding="utf-8")
    print("[ ok ] 写入", CONFIG)
    rc, out = cf("tunnel", "--config", str(CONFIG), "ingress", "validate")
    print(out.strip()[:400])
    rc, out = cf("tunnel", "route", "dns", TUNNEL_NAME, HOSTNAME)
    print((out or "").strip()[-300:])
    rc, out = cf("tunnel", "route", "dns", TUNNEL_NAME, "www." + HOSTNAME)
    print((out or "").strip()[-300:])
    print("\n下一步：")
    print("  前台试跑: cloudflared.exe tunnel --config %s run" % CONFIG)
    print("  成功后: python setup_cf_tunnel.py --verify")
    print("  再装服务/计划任务: python setup_cf_tunnel.py --print-task")
    return 0


def verify():
    for url in ("https://%s/api/health" % HOSTNAME, "https://www.%s/api/health" % HOSTNAME):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "cf-verify"}), timeout=15) as r:
                body = r.read(300).decode("utf-8", "replace")
                print(url, "->", r.status, body[:200])
        except Exception as e:
            print(url, "-> FAIL", e)
    return 0


def print_task():
    print(r'''
# 2026-12-28 现场实测：wb-pc 是用 `tunnel --no-autoupdate run --token ...` 跑的
# 受管 tunnel，本机没有 ~/.cloudflared/config.yml，也没有 credentials 文件。
# 所以「tunnel --config ... run」的旧写法不适用。实际开机自启用
# （管理员 PowerShell 执行一次，UAC 确认）：
#   powershell -NoProfile -ExecutionPolicy Bypass -File <WB_ROOT>\scripts\install_cf_tunnel_task.ps1
# 它注册 WB-CF-Tunnel：AtStartup / SYSTEM / 无超时 / 失败重启 3 次；
# token 复制到 C:\ProgramData\wb-cf-tunnel\tunnel_token.txt（ACL 仅 SYSTEM+Administrators），
# 运行参数用 --token-file（命令行不带明文 token），日志 C:\ProgramData\wb-cf-tunnel\cloudflared.log。
# 验收（管理员跑可实测任务/属主，非管理员核对安装结果文件）：
#   python <WB_ROOT>\scripts\verify_cf_setup.py
#
# 以下为历史写法，仅当将来改回 credentials/config.yml 方式的 named tunnel 才适用：
# schtasks /Create /TN "WB-CF-Tunnel" /TR "\"%s\" tunnel --config \"%s\" run" /SC ONSTART /RU SYSTEM /RL HIGHEST /F
# schtasks /Run /TN "WB-CF-Tunnel"
#
# 备用：装成 Windows 服务（需要把 config 复制到 systemprofile 下）
# copy %s C:\Windows\System32\config\systemprofile\.cloudflared\config.yml
# "%s" service install
''' % (CF, CONFIG, CONFIG, CF))


if __name__ == "__main__":
    arg = sys.argv[1] if len(sys.argv) > 1 else "--check"
    if arg == "--check":
        sys.exit(0 if check() else 1)
    elif arg == "--create":
        sys.exit(create())
    elif arg == "--verify":
        sys.exit(verify())
    elif arg == "--print-task":
        print_task()
    else:
        print(__doc__)
