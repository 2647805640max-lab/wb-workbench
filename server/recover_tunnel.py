#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""恢复 cloudflared 匿名隧道，并把新地址发布到 GitHub（手机靠它自动发现）。

为什么不用 tunnel_guard：
  2026-12-01 00:27 守护的 health() 走了死代理（HTTPS_PROXY=127.0.0.1:7890，
  本月流量已耗尽），把健康隧道误判成坏的 → taskkill 重启 → 撞 429 配额 →
  唯一可用的域名被搞没。为避免再犯，本脚本：
    * 所有探测都用 ProxyHandler({}) 硬直连；
    * 429 时用长发退避（5/10/20/30 分钟），不短间隔猛刷；
    * 用 cmd start 起 cloudflared（Popen 的 DETACHED/BREAKAWAY 组合在这台机器抛异常）；
    * 成功一次就发布 endpoint 到 GitHub 然后退出。

用法：
  python recover_tunnel.py           # 一直重试到成功
  python recover_tunnel.py --once    # 只试一次
"""
import argparse
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CF = HERE / "cloudflared.exe"
LOG = HERE / "cloudflared-tunnel.log"
METRICS = "http://127.0.0.1:20241/metrics"
BACKOFF = [300, 600, 1200, 1800, 1800, 1800]


def log(m):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), m), flush=True)


def direct(url, timeout=15):
    """不走系统/环境变量代理的请求（本机 7890 已无流量，走它必失败）。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(url, timeout=timeout)


def kill_cf():
    subprocess.run(["taskkill", "/F", "/IM", "cloudflared.exe"],
                   capture_output=True, text=True)
    time.sleep(2)


def start_cf():
    """用 cmd start 起 cloudflared。

    Popen 直接带 DETACHED_PROCESS|CREATE_BREAKAWAY_FROM_JOB 在这台机器上会抛
    OSError（2026-12-01 00:31 实测）；只带 NEW_PROCESS_GROUP 又会被父进程退出带走。
    cmd start /b 实测可靠：父进程退出了子进程还在。
    """
    cmdline = ('start /b cmd /c ""%s" tunnel --url http://127.0.0.1:8210 '
               '--no-autoupdate > "%s" 2>&1"' % (CF, LOG))
    subprocess.run(cmdline, shell=True, cwd=str(HERE))


def try_metrics():
    try:
        with direct(METRICS, timeout=6) as r:
            raw = r.read().decode("utf-8", "replace")
        m = re.search(r'userHostname="(https://[^"]+)"', raw)
        return m.group(1) if m else ""
    except Exception:
        return ""


def try_log():
    try:
        txt = LOG.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    m = re.search(r"(https://[a-z0-9-]+\.trycloudflare\.com)", txt)
    return m.group(1) if m else ""


def healthy(base):
    try:
        with direct(base + "/api/health", timeout=15) as r:
            return b'"ok": true' in r.read()
    except Exception:
        return False


def publish(base):
    r = subprocess.run([sys.executable, str(HERE / "publish_endpoint.py"),
                        "--base", base, "--model", "qwen36", "--no-push"],
                       capture_output=True, text=True, timeout=120)
    ok = r.returncode == 0
    log("发布到 GitHub：%s" % ("成功" if ok else ((r.stderr or r.stdout).strip()[:200])))
    return ok


def attempt():
    """起一次隧道；成功返回 base，失败返回空串。"""
    kill_cf()
    log("启动 cloudflared …")
    start_cf()
    end = time.time() + 75
    last = ""
    while time.time() < end:
        time.sleep(4)
        b = try_metrics() or try_log()
        if b and b != last:
            lastsafe = b
            log("拿到域名：%s" % b)
            last = b
        if last and healthy(last):
            log("健康检查通过")
            return last
    if "429" in (LOG.read_text(encoding="utf-8", errors="replace")
                 if LOG.exists() else ""):
        return ""
    log("75 秒内没拿到可用隧道")
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    a = ap.parse_args()

    if not CF.exists():
        log("找不到 cloudflared.exe")
        return 2

    i = 0
    while True:
        base = attempt()
        if base:
            publish(base)
            log("完成。手机插件打开时会自动从 GitHub 取到这个地址。")
            return 0
        if a.once:
            log("--once：本次未成功（大概率还是 429 配额）")
            return 1
        wait = BACKOFF[min(i, len(BACKOFF) - 1)]
        i += 1
        log("未成功（多半是 429 匿名隧道配额），%d 分钟后重试（第 %d 次）"
            % (wait // 60, i))
        time.sleep(wait)


if __name__ == "__main__":
    sys.exit(main())
