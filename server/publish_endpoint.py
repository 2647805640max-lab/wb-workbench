#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
发布 PC 桥接地址到 GitHub（手机端用它发现「PC 现在在哪」）。

为什么需要（实测 2026-11-30）：
  cloudflared 匿名快速隧道**每次重启都换随机域名**。手机在外面时没人能去改 base
  → 隧道一重启手机就连不上。所以需要一个「地址发现」通道：PC 把地址写到两端
  都能直连的地方，手机打开插件先去那儿取。

为什么用 GitHub：
  - 手机直连 api.github.com = 200（实测），raw.githubusercontent.com 不通 → 用 API 不用 raw；
  - PC 侧 api.github.com 也通；
  - 不消耗 VPS 那条每月 500G 代理流量。

★ 多候选（2026-12-01 加）：
  Tailscale 登录通了（PC = 100.64.0.1），那是**固定地址**，比隧道稳得多；
  但手机必须先装 Tailscale 并登录同一账号才能访问 100.x。
  所以 endpoint.json 同时给出 candidates 列表：
      [{name:'tailscale', base:'http://100.x.x.x:8210'},
       {name:'tunnel',    base:'https://xxx.trycloudflare.com'}]
  手机按顺序试，第一个 /api/health 通的就采用 —— 在不在 tailnet 都能用。

★ 安全边界（重要）：
  仓库里**只放地址和模型名，绝不放 X-WB-Token**。
  token 只存在于手机本地笔记库 `.pc-bridge.md` 和 PC 的 config.json 里。

用法：
  python publish_endpoint.py --base https://xxx.trycloudflare.com
  python publish_endpoint.py --base ... --no-push     # 只写仓库，不动手机
"""
import argparse
import base64
import json
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = "your-github-user/wb-bridge"
PATH_IN_REPO = "endpoint.json"
PHONE_CFG = "/sdcard/Documents/DSH-Notes/.pc-bridge.md"
PHONE_PKG = "com.local.workbench"          # 装机版已从这个包名跑（v0.12.11 / vc45）
ADB = r"<TOOLS_DIR>/rea\platform-tools\adb.exe"
TS = r"C:\Program Files\Tailscale\tailscale.exe"
SECRETS = Path(os.path.expanduser("~")) / ".secrets" / "wb_bridge_env.json"


def _gh_token():
    """GitHub token 只从环境变量或 ~/.secrets/wb_bridge_env.json 读。

    2026-12-08 审计 P0-4：原来明文写在源码里。这个 token 的写权限 = 「手机去哪找 PC」的
    指路牌，泄露后攻击者可把 base 指向自己的服务器，手机连上去就会把桥令牌和全部对话交出去。
    ⇒ 源码里一个字符都不留；没有凭据就不发布（宁可手机用旧地址，也不能拿空 token 去试）。
    """
    t = (os.environ.get("GH_TOKEN") or "").strip()
    if t:
        return t
    try:
        return str(json.loads(SECRETS.read_text(encoding="utf-8")).get("gh_token") or "").strip()
    except Exception:
        return ""


TOKEN = _gh_token()


def _bridge_token():
    """桥令牌的单一事实源是 config.json 的 auth.token（轮换后自动跟随）。"""
    try:
        return json.loads((HERE / "config.json").read_text(encoding="utf-8"))["auth"]["token"]
    except Exception:
        return (os.environ.get("WB_TOKEN") or "").strip()


BRIDGE_TOKEN = _bridge_token()


def log(m):
    print("[%s] %s" % (time.strftime("%H:%M:%S"), m), flush=True)


def api(method, path, body=None):
    h = {"Authorization": "Bearer " + TOKEN,
         "User-Agent": "wb-bridge",
         "Accept": "application/vnd.github+json"}
    if body is not None:
        h["Content-Type"] = "application/json"
    req = urllib.request.Request("https://api.github.com" + path,
                                 data=body.encode("utf-8") if body is not None else None,
                                 headers=h, method=method)
    # 显式不走代理：本机有 HTTPS_PROXY 但月初刚恢复，省额度也更稳
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def tailscale_ip():
    """读本机 Tailscale IPv4（没装/没登录返回空串）。"""
    if not Path(TS).exists():
        return ""
    try:
        r = subprocess.run([TS, "ip", "-4"], capture_output=True, text=True, timeout=15)
        out = (r.stdout or "").strip()
        return out.splitlines()[0].strip() if out else ""
    except Exception:
        return ""


def build_candidates(base):
    """按优先级给出候选地址。

    2026-12-08 改序：`base`（现在由 tunnel_guard._prefer_best 传进来，
    正常就是 VPS 反向隧道 + TLS）排第一；Tailscale 退第二。
    原因是 Tailscale 要占 Android 唯一的 VPN 槽，和用户的代理 App 冲突，
    只在 TLS 那条路打不通时才应该被用到。
    """
    cands = []
    if base:
        cands.append({"name": "tls" if base.startswith("https://") else "tunnel", "base": base})
    ts_ip = tailscale_ip()
    if ts_ip:
        ts_base = "http://%s:8210" % ts_ip
        if ts_base not in [c["base"] for c in cands]:
            cands.append({"name": "tailscale", "base": ts_base})
    return cands


def publish(base, model="qwen36"):
    payload = {
        "base": base,
        "model": model,
        "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    cands = build_candidates(base)
    if cands:
        payload["candidates"] = cands

    content = json.dumps(payload, ensure_ascii=False, indent=2)
    b64 = base64.b64encode(content.encode("utf-8")).decode("ascii")

    try:
        cur = api("GET", "/repos/%s/contents/%s" % (REPO, PATH_IN_REPO))
        sha = cur["sha"]
    except Exception:
        sha = None

    body = {"message": "chore: update bridge endpoint %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
            "content": b64}
    if sha:
        body["sha"] = sha
    api("PUT", "/repos/%s/contents/%s" % (REPO, PATH_IN_REPO), json.dumps(body))
    log("已发布到 %s/%s：%s（候选 %d 个）"
        % (REPO, PATH_IN_REPO, base, len(cands)))
    return payload


def push_phone(base, model="qwen36"):
    """把完整配置（含 token）推到手机本地笔记库。token 只走本地，不进仓库。"""
    if not Path(ADB).exists():
        log("adb 不存在，跳过推送")
        return False
    local = HERE / ".pc-bridge.md"
    local.write_text(
        "# PC 算力桥接配置（改完保存，插件下次打开生效）\n"
        "base: %s\n"
        "token: %s\n"
        "model: %s\n"
        # 2026-12-29：保留手机 E2E 开关行，避免每次推配置把 e2e: on 冲掉（手机端 WbE2EAndroid.isEnabled 读它）
        "e2e: on\n" % (base, BRIDGE_TOKEN, model),
        encoding="utf-8")
    r = subprocess.run([ADB, "push", str(local), PHONE_CFG],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        log("adb push 失败：%s" % (r.stderr or r.stdout).strip()[:150])
        return False
    subprocess.run([ADB, "shell", "am", "force-stop", PHONE_PKG],
                   capture_output=True, text=True, timeout=30)
    subprocess.run([ADB, "shell", "am", "start", "-n",
                    "%s/.MainActivity" % PHONE_PKG],
                   capture_output=True, text=True, timeout=30)
    log("已推送到手机并重启工作台 App")
    return True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--model", default="qwen36")
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()
    # 2026-12-08 审计 P0-4：没有 GitHub 凭据就**明确失败**，不要拿空 token 去试（会被 401 掩盖成「网络问题」）
    if not TOKEN:
        print("[X] 没有 GitHub 凭据：设置环境变量 GH_TOKEN，或把它写进 %s（键名 gh_token）" % SECRETS,
              flush=True)
        print("    （源码里已按审计要求删掉明文 token；地址发现通道因此写不进去，手机仍用旧地址）",
              flush=True)
        return 2
    publish(args.base, args.model)
    if not args.no_push:
        push_phone(args.base, args.model)
    return 0


if __name__ == "__main__":
    sys.exit(main())
