# -*- coding: utf-8 -*-
"""事件流订阅者回收测试（2026-12-07）。

要证明的三件事（都按**自己的 tag/cid** 认，不看总数 —— 总数会被别的客户端的回收干扰）：
  A. 不发心跳的连接（= 手机 App 被强杀后的半开连接）会被回收；
  B. 正常发心跳的连接能一直活着（不会被误杀）；
  C. 心跳停掉之后会被回收。

为什么不能靠「写超时」：半开连接的 socket 一直可写（对端是本机 ssh 客户端，一直 ACK），
写既不阻塞也不报错 —— 第一版修法就是这么错的（实测订阅数 2 → 3 不回落）。

跑法（服务端要用短参数，测试才不用等 12 分钟）：
    set WB_EVENTS_MAXLIFE=30
    set WB_EVENTS_PING_TTL=10
    python wb_api.py &
    python _test_events_leak.py
"""
import json
import sys
import threading
import time
import urllib.request

BASE = "http://127.0.0.1:8210"
TOKEN = "TEST_TOKEN_PLACEHOLDER"
HDR = {"X-WB-Token": TOKEN}
PASS = 0
FAIL = 0


def ok(cond, name, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  PASS %s %s" % (name, extra))
    else:
        FAIL += 1
        print("  FAIL %s %s" % (name, extra))


def events():
    req = urllib.request.Request(BASE + "/api/status", headers=HDR)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read().decode())["events"]


def clients():
    return events().get("clients") or []


def has_tag(tag):
    return any((c.get("tag") or "") == tag for c in clients())


def ping(cid):
    req = urllib.request.Request(BASE + "/api/events/ping?cid=" + cid, headers=HDR)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode())


def open_stream(cid=None, tag=None):
    """开一条真实的 SSE 连接（后台线程读；不读也不影响本测试的结论）。"""
    qs = []
    if cid:
        qs.append("cid=" + cid)
    if tag:
        qs.append("tag=" + tag)
    url = BASE + "/api/events" + (("?" + "&".join(qs)) if qs else "")
    req = urllib.request.Request(url, headers=HDR)
    r = urllib.request.urlopen(req, timeout=15)
    stop = {"v": False}

    def _drain():
        try:
            while not stop["v"]:
                if not r.readline():
                    break
        except Exception:
            pass
    threading.Thread(target=_drain, daemon=True).start()
    return r, stop


def wait_gone(pred, timeout, label):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if not pred():
            return time.time() - t0
        time.sleep(1.5)
    print("    !! %s 超时未回收" % label)
    return None


def main():
    e = events()
    ttl, maxlife = int(e.get("ping_ttl") or 0), int(e.get("maxlife") or 0)
    print("服务端参数：心跳超时 %ds / 无心跳客户端寿命 %ds / 当前订阅 %d"
          % (ttl, maxlife, e.get("subscribers") or 0))
    if ttl <= 0 or maxlife <= 0:
        print("读不到服务端参数，退出")
        return 2
    stamp = int(time.time())

    # ---------- A：不发心跳（半开） ----------
    print("[A] 不发心跳的连接应被回收")
    tag_a = "halfopen-%d" % stamp
    r, stop = open_stream(None, tag_a)
    time.sleep(1.5)
    ok(has_tag(tag_a), "连上后按 tag 认得到")
    t = wait_gone(lambda: has_tag(tag_a), maxlife + 45, "半开连接")
    ok(t is not None, "被回收", "耗时 %.0fs（寿命 %ds）" % (t or -1, maxlife))
    stop["v"] = True
    try:
        r.close()
    except Exception:
        pass

    # ---------- B：正常心跳 ----------
    print("[B] 正常发心跳的连接应一直活着")
    cid = "alive-%d" % stamp
    tag_b = "alive-tag-%d" % stamp
    r, stop = open_stream(cid, tag_b)
    time.sleep(1.5)
    ok(has_tag(tag_b), "连上后按 tag 认得到")
    alive = True
    t0 = time.time()
    while time.time() - t0 < maxlife + 25:          # 活过「无心跳客户端寿命」也不该被杀
        ping(cid)
        time.sleep(min(3.0, max(1.0, ttl / 3.0)))
        if not has_tag(tag_b):
            alive = False
            break
    ok(alive, "心跳正常时不被回收", "存活 %.0fs（> %ds）" % (time.time() - t0, maxlife))

    # ---------- C：心跳停掉 ----------
    print("[C] 心跳停掉后应被回收")
    t = wait_gone(lambda: has_tag(tag_b), ttl + 45, "停跳连接")
    ok(t is not None, "被回收", "耗时 %.0fs（心跳超时 %ds）" % (t or -1, ttl))
    stop["v"] = True
    try:
        r.close()
    except Exception:
        pass

    time.sleep(2)
    print("")
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
