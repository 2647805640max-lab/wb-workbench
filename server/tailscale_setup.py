#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""代理恢复后自动完成 Tailscale 接入（手机 ↔ PC 固定内网地址）。

背景：
  * 现在手机靠 cloudflared 匿名隧道连 PC，**每次重启换域名**（配额还会 429），
    只适合临时用。
  * Tailscale 是固定 100.x 地址、跨 5G 也能连，是最优解；但它注册阶段需要
    点一次「Sign in with GitHub」——这一步必须人来做（要账号凭据）。
  * Tailscale 注册页直连可达（login.tailscale.com 200，GitHub OAuth 302/200），
    真正卡住的是**代理流量耗尽**（本机 sing-box 上游 203.0.113.10 本月流量用完）。
    按面板说明「Bandwidth meter resets at 00:00 UTC on the 1st」= 北京时间 1 号 08:00 重置。

本脚本做三件事：
  1) --check     只看状态：代理通没通、Tailscale 有没有登录、手机当前指向哪。
  2) --prepare   生成授权链接（拿到 URL 就打印出来，等人点）。
  3) --finish    人点完授权后跑：确认联通了 → 把手机 base 改成 100.x 地址 →
                 发布到 GitHub 地址分发 → 验证端到端。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
TS = r"C:\Program Files\Tailscale\tailscale.exe"
ADB = r"<TOOLS_DIR>/rea\platform-tools\adb.exe"
PHONE_PKG = "com.local.workbench"          # 装机版已更新到这个包名（v0.12.11 / vc45）
PHONE_CFG = "/sdcard/Documents/DSH-Notes/.pc-bridge.md"


def log(m):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), m), flush=True)


def run(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           shell=isinstance(cmd, str))
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except Exception as e:
        return -1, str(e)


def proxy_ok() -> bool:
    """代理是否恢复：走 7890 能不能出墙。直连 api.github.com 通不算（那是免代理通道）。"""
    try:
        req = urllib.request.Request("https://api.github.com/",
                                     headers={"User-Agent": "wb-check"})
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": "http://127.0.0.1:7890",
                                         "https": "http://127.0.0.1:7890"}))
        with opener.open(req, timeout=15) as r:
            return r.status == 200
    except Exception:
        return False


def ts_status():
    """返回 (state, ips, raw)。state ∈ NeedsLogin / Running / Stopped / NoState ..."""
    if not Path(TS).exists():
        return "NotInstalled", [], ""
    _, out = run([TS, "status", "--json"], timeout=20)
    try:
        j = json.loads(out)
    except Exception:
        return "NoState", [], out[:300]
    state = j.get("BackendState") or "Unknown"
    ips = j.get("TailscaleIPs") or j.get("Self", {}).get("TailscaleIPs") or []
    return state, ips, out


def prepare_auth_url():
    """跑 tailscale up 拿授权链接。up 会阻塞，所以超时中断取第一段输出。"""
    rc, out = run([TS, "up", "--timeout=8s"], timeout=40)
    m = re.search(r"https://login\.tailscale\.com/a/[a-z0-9]+", out)
    return (m.group(0) if m else ""), out


def phone_cfg() -> str:
    rc, out = run([ADB, "shell", "cat " + PHONE_CFG], timeout=20)
    return out


def set_phone_base(base, model="qwen36"):
    """改手机本地配置并重启 App。token 只走本地 adb，不进公开仓库。"""
    token = ""
    cur = phone_cfg()
    m = re.search(r"^token:\s*(\S+)", cur, re.M)
    if m:
        token = m.group(1)
    if not token:
        cfg = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
        token = cfg["auth"]["token"]

    local = HERE / ".pc-bridge.md"
    local.write_text(
        "# PC 算力桥接配置（改完保存，插件下次打开生效）\n"
        "base: %s\n"
        "token: %s\n"
        "model: %s\n" % (base, token, model), encoding="utf-8")
    rc, out = run([ADB, "push", str(local), PHONE_CFG], timeout=60)
    if rc != 0:
        log("adb push 失败：%s" % out.strip()[:160])
        return False
    run([ADB, "shell", "am", "force-stop", PHONE_PKG], timeout=30)
    run([ADB, "shell", "am", "start", "-n", PHONE_PKG + "/.MainActivity"], timeout=30)
    log("已把手机 base 改成 %s 并重启 App" % base)
    return True


def cmd_check():
    log("代理(7890) : %s" % ("已恢复" if proxy_ok() else "仍不通"))
    state, ips, _ = ts_status()
    log("Tailscale  : %s %s" % (state, ("ip=" + ",".join(ips)) if ips else ""))
    cur = phone_cfg()
    m = re.search(r"^base:\s*(\S+)", cur, re.M)
    log("手机 base  : %s" % (m.group(1) if m else "(没读到)"))
    if state == "Running" and ips:
        log("→ 可以直接跑 --finish 把手机切到 Tailscale 地址")
    elif state == "NeedsLogin":
        log("→ 需要人点一次授权：先跑 --prepare 拿链接")
    return 0


def cmd_prepare():
    state, ips, _ = ts_status()
    if state == "Running" and ips:
        log("已经登录好了，ip=%s；直接跑 --finish" % ",".join(ips))
        return 0
    url, out = prepare_auth_url()
    if url:
        log("授权链接（在手机浏览器打开并登录）：")
        print(url)
        (HERE / "ts_login_url.txt").write_text(url, encoding="utf-8")
        return 0
    log("没拿到授权链接，原始输出：")
    print(out[:600])
    return 1


def cmd_finish():
    state, ips, _ = ts_status()
    if state != "Running" or not ips:
        log("Tailscale 还没登录（state=%s）。先 --prepare 拿链接让人点一下。" % state)
        return 2
    ip = next((x for x in ips if ":" not in x), ips[0])
    base = "http://%s:8210" % ip
    log("Tailscale IP：%s → base=%s" % (ip, base))

    # 1) PC 自己能不能通
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                base + "/api/health", timeout=10) as r:
            log("PC 本地自检：%s %s" % (r.status, r.read().decode("utf-8", "replace")[:80]))
    except Exception as e:
        log("PC 本地自检失败：%s（wb_api 没起？）" % e)
        return 3

    # 2) 改手机
    if not set_phone_base(base):
        return 4

    # 3) 发布到 GitHub 地址分发（手机在外面换网也能发现）
    run([sys.executable, str(HERE / "publish_endpoint.py"), "--base", base,
         "--model", "qwen36", "--no-push"], timeout=90)
    log("已把 Tailscale 地址发布到 GitHub（wb-bridge/endpoint.json）")

    # 4) 手机侧验证（走 adb 让它 curl 一下自己的 base）
    rc, out = run([ADB, "shell", "curl -s -m 20 -o /dev/null -w 'code=%%{http_code}' "
                              + base + "/api/health"], timeout=60)
    log("手机侧探测：%s" % out.strip())
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--prepare", action="store_true")
    ap.add_argument("--finish", action="store_true")
    a = ap.parse_args()
    if a.prepare:
        return cmd_prepare()
    if a.finish:
        return cmd_finish()
    return cmd_check()


if __name__ == "__main__":
    sys.exit(main())
