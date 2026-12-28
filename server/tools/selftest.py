# -*- coding: utf-8 -*-
"""wb_api 自检：可数证据 + 退出码。

用法：
  python tools\\selftest.py                 # 全部（含真出图，约 1-3 分钟）
  python tools\\selftest.py --no-image      # 跳过出图
  python tools\\selftest.py --base http://127.0.0.1:8210 --token xxx

退出码：0 = 全部通过；1 = 有失败项；2 = 参数/环境错。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def read_token(base):
    cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
    return cfg["auth"]["token"], cfg


def call(url, method="GET", body=None, token=None, timeout=60):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-WB-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except Exception as e:
        return 0, str(e).encode("utf-8", "replace")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8210")
    ap.add_argument("--token", default=None)
    ap.add_argument("--no-image", action="store_true")
    ap.add_argument("--prompt", default="一只柴犬坐在窗台上看雨，手机摄影风格")
    args = ap.parse_args()

    token, cfg = read_token(args.base)
    token = args.token or token
    base = args.base.rstrip("/")
    results = []

    def check(name, ok, detail=""):
        results.append((name, ok, detail))
        print("[%s] %-28s %s" % ("PASS" if ok else "FAIL", name, detail))
        return ok

    # 1) health（免鉴权）
    st, raw = call(base + "/api/health", timeout=15)
    ok = st == 200 and b'"ok": true' in raw
    check("health 无鉴权可访问", ok, "HTTP %s" % st)

    # 2) 无 token 必须被拒
    st, raw = call(base + "/api/status", timeout=15)
    check("无令牌被拒(401)", st == 401, "HTTP %s" % st)

    # 3) 错 token 必须被拒
    st, raw = call(base + "/api/status", token="deadbeef" * 4, timeout=15)
    check("错令牌被拒(401)", st == 401, "HTTP %s" % st)

    # 4) 带 token 通过
    st, raw = call(base + "/api/status", token=token, timeout=20)
    ok = st == 200
    status = {}
    if ok:
        status = json.loads(raw.decode("utf-8"))
    check("带令牌 status(200)", ok, "HTTP %s" % st)
    if ok:
        print("      comfy.up=%s  llm.up=%s" % (status["comfy"]["up"], status["llm"]["up"]))

    # 5) CORS 预检
    req = urllib.request.Request(base + "/api/chat", method="OPTIONS")
    req.add_header("Origin", "http://127.0.0.1:8791")
    req.add_header("Access-Control-Request-Method", "POST")
    req.add_header("Access-Control-Request-Headers", "content-type,x-wb-token")
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            acao = r.headers.get("Access-Control-Allow-Origin")
            st = r.status
    except urllib.error.HTTPError as e:
        st, acao = e.code, e.headers.get("Access-Control-Allow-Origin")
    except Exception as e:
        st, acao = 0, str(e)
    check("CORS 预检通过", st in (200, 204) and acao == "*", "HTTP %s ACAO=%s" % (st, acao))

    # 6) chat
    t0 = time.time()
    st, raw = call(base + "/api/chat", method="POST", token=token, timeout=300,
                   body={"messages": [{"role": "user", "content": "用一句话说明什么是注意力机制"}]})
    dt = time.time() - t0
    ok = st == 200
    text = ""
    if ok:
        try:
            text = json.loads(raw.decode("utf-8")).get("text", "")
        except Exception:
            text = ""
    else:
        text = raw.decode("utf-8", "replace")[:200]
    check("chat 有正文", ok and len(text) > 10, "%.1fs 字数=%d" % (dt, len(text)))
    if text:
        print("      回复: %s" % text[:120].replace("\n", " "))

    if args.no_image:
        print("--- 跳过出图 ---")
    else:
        # 7) image：提交 -> 轮询 -> 取 PNG
        st, raw = call(base + "/api/image", method="POST", token=token, timeout=30,
                       body={"prompt": args.prompt, "width": 768, "height": 768, "steps": 20})
        ok = st == 202
        job = {}
        if ok:
            job = json.loads(raw.decode("utf-8")).get("job", {})
        check("image 提交(202)", ok and bool(job.get("id")), "job=%s" % job.get("id"))
        jid = job.get("id")
        if jid:
            deadline = time.time() + 600
            state = "?"
            prog = 0
            while time.time() < deadline:
                time.sleep(3)
                st, raw = call(base + "/api/job/" + jid, token=token, timeout=20)
                if st != 200:
                    continue
                j = json.loads(raw.decode("utf-8")).get("job", {})
                state = j.get("state")
                prog = j.get("progress") or 0
                if state in ("done", "error"):
                    break
            check("image 跑完(done)", state == "done", "state=%s progress=%d%%" % (state, prog))
            st, raw = call(base + "/api/job/" + jid + "/image", token=token, timeout=60)
            ok = st == 200 and raw[:8] == PNG_MAGIC and len(raw) > 10000
            check("image 是合法 PNG", ok, "HTTP %s bytes=%d magic=%s" % (st, len(raw), raw[:8] == PNG_MAGIC))
            if ok:
                out = os.path.join(ROOT, "state", "selftest-image.png")
                with open(out, "wb") as f:
                    f.write(raw)
                print("      已保存 %s" % out)

    npass = sum(1 for _, ok, _ in results if ok)
    nfail = len(results) - npass
    print("=== PASS %d / FAIL %d ===" % (npass, nfail))
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
