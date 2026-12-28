# -*- coding: utf-8 -*-
"""wb_mcp_http 守护（3 个常驻实例）。

  18210  wb-tools 全量（写/执行都有）    → wb-coding 的 pi 目录 + ~/.pi/agent
  18211  wb-tools 只读（WB_TOOLS_READONLY=1）→ 公网只读 pi 目录
  18212  wb-coding 沙箱执行器            → wb-coding 的 pi 目录
三个实例各自独立 token，拿着只读端 token 打不到全量端。

判定：/healthz 免鉴权，校验返回的 server/ro 与端口规格一致（防端口被别的
进程占了却以为正常）。一次失败 5 秒后复测，两次都失败才拉起。正常时静默。
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

BASE = r"<WB_ROOT>"
CODING_SRV = r"<SANDBOX>/server"
PY = r"python"
LOG = os.path.join(BASE, "logs", "watch_mcp_http.log")

# (port, token_file, want_ro, module_path, name, cwd)
SPECS = [
    (18210, ".mcp_http_token", False,
     os.path.join(BASE, "wb_mcp_server.py"), "wb-tools", BASE),
    (18211, ".mcp_http_token_ro", True,
     os.path.join(BASE, "wb_mcp_server.py"), "wb-tools", BASE),
    (18212, ".mcp_http_token_coding", False,
     os.path.join(CODING_SRV, "wb_coding_mcp.py"), "wb-coding", CODING_SRV),
]
DETACHED = 0x00000008
NEW_GROUP = 0x00000200
NO_WINDOW = 0x08000000


def probe(port):
    try:
        op = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with op.open("http://127.0.0.1:%d/healthz" % port, timeout=4) as r:
            return True, json.loads(r.read(400).decode("utf-8", "replace"))
    except Exception as e:
        return False, str(e)[:120]


def log(msg):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write("[%s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
    except Exception:
        pass


def healthy(port, want_ro, name):
    ok, body = probe(port)
    if not ok or not isinstance(body, dict):
        return False
    return body.get("ok") is True and body.get("server") == name \
        and (name != "wb-tools" or bool(body.get("ro")) == want_ro)


def launch(port, tokfile, want_ro, module, cwd):
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    if want_ro:
        env["WB_TOOLS_READONLY"] = "1"
    logpath = os.path.join(BASE, "logs", "mcp_http_%d.log" % port)
    f = open(logpath, "a", encoding="utf-8")
    subprocess.Popen([PY, os.path.join(BASE, "wb_mcp_http.py"),
                      "--port", str(port), "--token-file", os.path.join(BASE, tokfile),
                      "--module", module],
                     cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                     stdout=f, stderr=f,
                     creationflags=DETACHED | NEW_GROUP | NO_WINDOW)


def main():
    out = 0
    for port, tokfile, want_ro, module, name, cwd in SPECS:
        if healthy(port, want_ro, name):
            continue
        time.sleep(5)
        if healthy(port, want_ro, name):
            continue
        _, body = probe(port)
        log("port %d (%s) 两次探测失败（%s），拉起" % (port, name, str(body)[:100]))
        try:
            launch(port, tokfile, want_ro, module, cwd)
        except Exception as e:
            log("拉起失败 %r" % e)
            out = 1
            continue
        for i in range(40):
            time.sleep(1.5)
            if healthy(port, want_ro, name):
                log("port %d (%s) 已恢复（约 %ds）" % (port, name, int((i + 1) * 1.5)))
                break
        else:
            log("port %d (%s) 拉起后 60 秒仍不通，看 logs/mcp_http_%d.log" % (port, name, port))
            out = 1
    return out


if __name__ == "__main__":
    sys.exit(main())
