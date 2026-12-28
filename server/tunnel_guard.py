#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
cloudflared 快速隧道守护：PC 断线/换域名后自动重连，并把新地址同步到手机配置。

为什么需要它（实测 2026-11-30）：
  cloudflared 快速隧道（trycloudflare.com）**每次重启都会换随机域名**，
  手机端 .pc-bridge.md 里写死的 base 立刻失效 → 用户出门前必须手动改。
  本脚本：起隧道 → 读出真实域名 → 写回本地配置 → 通过 adb push 到手机 →
  改完后自动重启工作台 App 让它重读配置。隧道断了自动重试（换域名也会同步）。

★ 两个踩过的坑（都必须靠本脚本的逻辑避开）：
  1) **匿名隧道有配额**：Tunnelstore 会返回 429 "quick tunnel provisioning failed"。
     每次重启 = 重新申请一份配额。所以：
       - 已有健康隧道 → **绝不重启**（复用）；
       - 429 → 指数退避重试（120s / 300s / 600s），不是死循环猛刷。
  2) **429 期间旧隧道已死**：这时不能一直等，要按退避节奏重试，直到拿到新域名。

用法：
  python tunnel_guard.py              # 前台守护（Ctrl+C 停）
  python tunnel_guard.py --once       # 只跑一次：起隧道→同步→退出（隧道进程留在后台）
  python tunnel_guard.py --no-push    # 不同步到手机
  python tunnel_guard.py --status     # 只看当前状态，不动任何东西
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLOUDFLARED = HERE / "cloudflared.exe"
LOG = HERE / "cloudflared-tunnel.log"
METRICS_PORT = 20241
LOCAL_CFG = HERE / ".pc-bridge.md"
PHONE_CFG = "/sdcard/Documents/DSH-Notes/.pc-bridge.md"
PHONE_PKG = "com.local.workbench.sec"
ADB = r"<TOOLS_DIR>/rea\platform-tools\adb.exe"
TOKEN = ""       # 2026-12-08 审计 P2-9：不再硬编码。__init 时从 config.json 读（单一事实源）


def _load_token():
    """令牌只有一个事实源：config.json 的 auth.token。

    以前这里写死的是旧令牌，轮换后它会把**过期令牌**推给手机 —— 宽限期一过手机就 401，
    且看守卫日志只会看到「已推送」，查不出是令牌不对。
    """
    global TOKEN
    try:
        _c = json.loads((HERE / "config.json").read_text(encoding="utf-8"))
        TOKEN = (_c.get("auth") or {}).get("token") or ""
    except Exception as e:
        print("[guard] 读 config.json 令牌失败：%r" % (e,), flush=True)
        TOKEN = os.environ.get("WB_TOKEN") or ""


_load_token()
BACKOFF = [120, 300, 600, 600, 600]      # 429 时的退避秒数


LOCK = HERE / ".guard.lock"
_LOCK_FH = None


def acquire_lock() -> bool:
    """单实例锁：两个守护同时跑会互相 taskkill cloudflared，把好隧道杀掉。
    实测 2026-11-30 23:05 就是这样丢的（23:05:22 拿到域名 -> 23:05:47 进程退出）。
    """
    import msvcrt
    f = open(LOCK, "a+")
    try:
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        f.close()
        return False
    f.seek(0)
    f.truncate()
    f.write(str(os.getpid()))
    f.flush()
    global _LOCK_FH
    _LOCK_FH = f
    return True


def log(msg: str) -> None:
    print("[%s] %s" % (time.strftime("%H:%M:%S"), msg), flush=True)


def run_cmd(args, timeout=None, shell=False, cwd=None):
    """统一的 subprocess 包装。

    ★ 2026-12-08 修复：原来各处写 subprocess.run(..., text=True)，
      text=True 会用 locale 编码解码；本机控制台是 GBK、而进程里
      PYTHONIOENCODING/UTF-8 模式可能已开成 utf-8，于是 tasklist /
      taskkill / adb 输出的中文（如「无效参数」）一进来就
      UnicodeDecodeError: 'utf-8' codec can't decode byte 0xb3 —
      _readerthread 整条线程崩掉，日志每 5 分钟刷一次 traceback。
      这里显式指定 utf-8 + errors=replace：解不出来就替换成 ？，
      绝不因为一行输出把守护线程打死。
    """
    return subprocess.run(args, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          timeout=timeout, shell=shell, cwd=cwd)


# ---------------------------------------------------------------- cloudflared

def cf_running() -> bool:
    p = run_cmd(["tasklist", "/FI", "IMAGENAME eq cloudflared.exe"])
    return "cloudflared.exe" in (p.stdout or "")


def kill_cf() -> None:
    run_cmd(["taskkill", "/F", "/IM", "cloudflared.exe"])
    time.sleep(2)


def start_tunnel():
    """用 cmd start 起 cloudflared。

    Popen 带 DETACHED_PROCESS|CREATE_BREAKAWAY_FROM_JOB 在这台机器上会抛 OSError；
    只带 NEW_PROCESS_GROUP 又会被父进程退出带走（2026-12-01 00:30 / 00:33 两次实测：
    进程数归零、域名变 502/530）。cmd start /b 实测可靠。
    """
    cmdline = ('start /b cmd /c ""%s" tunnel --url http://127.0.0.1:8210 '
               '--no-autoupdate > "%s" 2>&1"' % (CLOUDFLARED, LOG))
    subprocess.run(cmdline, shell=True, cwd=str(HERE))
    return None


def hostname_from_metrics() -> str:
    """从 cloudflared 本地 metrics 里读 userHostname（比解析日志可靠）。"""
    try:
        with _direct_open("http://127.0.0.1:%d/metrics" % METRICS_PORT, timeout=6) as r:
            raw = r.read().decode("utf-8", "replace")
    except Exception:
        return ""
    m = re.search(r'userHostname="(https://[^"]+)"', raw)
    return m.group(1) if m else ""


def hostname_from_log() -> str:
    try:
        txt = LOG.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    m = re.search(r"(https://[a-z0-9-]+\.trycloudflare\.com)", txt)
    return m.group(1) if m else ""


def _direct_open(url, timeout=12):
    """直连（不用系统/环境变量里的代理）。

    ★ 必须这样：本机 HTTPS_PROXY 指向 sing-box 的 7890，本月流量已耗尽，
      走它必然失败；如果健康检查走代理，会把活隧道误判成死隧道然后反复重启，
      直接把 Cloudflare 匿名隧道配额烧光（2026-12-01 00:27 实测踩到）。
    """
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(url, timeout=timeout)


def health(base: str) -> str:
    try:
        with _direct_open(base + "/api/health", timeout=15) as r:
            return r.read().decode("utf-8", "replace")[:120]
    except Exception as e:
        return "ERR %s" % e


def log_says_429() -> bool:
    try:
        txt = LOG.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return False
    return "429" in txt and "quick tunnel provisioning failed" in txt


# ---------------------------------------------------------------- 配置同步

def _healthy(url: str, timeout: float = 3) -> bool:
    """直连探活（不走系统代理）。"""
    try:
        with _direct_open(url.rstrip("/") + "/api/health", timeout=timeout) as r:
            return getattr(r, "status", 200) == 200
    except Exception:
        return False


def _prefer_best(fallback: str) -> str:
    """按优先级挑一个手机 base 写进配置。

    2026-12-08 更新：主路已换成 VPS 反向隧道 + TLS（不占手机 VPN 槽），
    所以 TLS 地址排第一；Tailscale 退为备路（它要抢 Android 唯一的 VPN 位，
    和用户的代理 App 冲突）；cloudflared quick tunnel 每次重启都换域名，
    只能当最后兜底。

    ★ 老版本这里叫 _prefer_tailscale，无条件把 100.x 写进 base ——
      在 TLS 已经跑通的今天，那等于让手机每次先去连一条要开 VPN 的路。
    """
    order = [
        ("https://203.0.113.10.example.com:8443", "TLS 反向隧道"),
        ("http://100.64.0.1:8210", "Tailscale"),
    ]
    for url, name in order:
        if _healthy(url):
            return url
    return fallback


def write_local_cfg(base: str) -> None:
    base = _prefer_best(base)
    LOCAL_CFG.write_text(
        "# PC 算力桥接配置（改完保存，插件下次打开生效）\n"
        "base: %s\n"
        "token: %s\n"
        "model: qwen36\n" % (base, TOKEN),
        encoding="utf-8")


def push_to_phone(base: str) -> bool:
    """把配置推到手机并重启工作台 App（让插件重读 .pc-bridge.md）。"""
    write_local_cfg(base)
    if not Path(ADB).exists():
        log("adb 不存在，跳过推送：%s" % ADB)
        return False
    try:
        r = run_cmd([ADB, "push", str(LOCAL_CFG), PHONE_CFG], timeout=60)
        if r.returncode != 0:
            log("adb push 失败：%s" % (r.stderr or r.stdout).strip()[:160])
            return False
        run_cmd([ADB, "shell", "am", "force-stop", PHONE_PKG], timeout=30)
        run_cmd([ADB, "shell", "am", "start", "-n",
                 "%s/com.local.workbench.MainActivity" % PHONE_PKG], timeout=30)
        log("已推送到手机并重启工作台 App")
        return True
    except Exception as e:
        log("推送异常：%s" % e)
        return False


def publish_endpoint(base: str) -> bool:
    """把当前地址发布到 GitHub（手机在外面时靠它发现新域名，不用人改手机）。

    仓库里只放 base + model，**不放 token**（token 只在手机本地笔记库和 PC config.json）。
    手机直连 api.github.com 实测 200，所以这条通道在 5G 下也通。
    """
    try:
        r = run_cmd([sys.executable, str(HERE / "publish_endpoint.py"),
                     "--base", base, "--no-push"], timeout=90)
        ok = r.returncode == 0
        log("发布地址到 GitHub：%s" % ("成功" if ok else
             ((r.stderr or r.stdout).strip()[:160])))
        return ok
    except Exception as e:
        log("发布异常：%s" % e)
        return False


# ---------------------------------------------------------------- 主流程

def status() -> int:
    base = hostname_from_metrics() or hostname_from_log()
    log("cloudflared 进程：%s" % ("在跑" if cf_running() else "没跑"))
    log("当前地址：%s" % (base or "（无）"))
    log("健康检查：%s" % (health(base) if base else "（无地址）"))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="只同步一次后退出")
    ap.add_argument("--no-push", action="store_true", help="不同步到手机")
    ap.add_argument("--status", action="store_true", help="只看状态")
    args = ap.parse_args()

    if args.status:
        return status()

    if not acquire_lock():
        log("已有另一个守护实例在跑（单实例锁生效），本实例退出")
        return 3
    if not CLOUDFLARED.exists():
        log("找不到 cloudflared.exe：%s" % CLOUDFLARED)
        return 2

    last_base = ""
    attempt = 0

    while True:
        # ── 1) 先看能不能复用已有健康隧道（省配额，别重启）
        base = hostname_from_metrics() or hostname_from_log()
        if cf_running() and base and not health(base).startswith("ERR"):
            if base != last_base:
                log("复用已有健康隧道：%s" % base)
                publish_endpoint(_prefer_best(base))
                if not args.no_push:
                    push_to_phone(base)
                last_base = base
            else:
                log("复用已有健康隧道：%s（地址未变）" % base)
        else:
            # ── 2) 没有健康隧道 → 起一个
            kill_cf()
            log("启动 cloudflared 隧道 …")
            start_tunnel()          # cmd start 起，父进程退出也不带走
            base = ""
            deadline = time.time() + 75
            while time.time() < deadline:
                time.sleep(3)
                base = hostname_from_metrics() or hostname_from_log()
                if base and health(base).startswith("{"):
                    break
                base = ""
            if not base:
                if log_says_429():
                    wait = BACKOFF[min(attempt, len(BACKOFF) - 1)]
                    attempt += 1
                    log("匿名隧道配额被限流（429），退避 %ds 后重试（第 %d 次）"
                        % (wait, attempt))
                    time.sleep(wait)
                    continue
                log("60 秒内没拿到域名，10 秒后重试")
                time.sleep(10)
                continue
            attempt = 0
            log("隧道地址：%s" % base)
            publish_endpoint(_prefer_best(base))
            if base != last_base:
                if not args.no_push:
                    push_to_phone(base)
                last_base = base

        # ── 3) 守护循环：隧道死了或健康检查连续失败 → 回到上面重连
        fails = 0
        while True:
            time.sleep(20)
            if not cf_running():
                log("cloudflared 进程退出，重连")
                break
            if health(base).startswith("ERR"):
                fails += 1
                log("健康检查失败 %d/2" % fails)
                if fails >= 2:
                    log("连续两次失败，重连隧道")
                    break
            else:
                fails = 0
            if args.once:
                log("--once 模式：隧道在后台运行，守护退出")
                return 0
        if args.once:
            log("--once 模式：隧道未就绪，退出")
            return 1
        time.sleep(5)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        log("已停止")
        sys.exit(0)
