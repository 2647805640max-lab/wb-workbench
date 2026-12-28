# -*- coding: utf-8 -*-
"""监听 socket 存活测试（2026-12-07 实测事故的回归测试）。

事故：Python 3.10 的 proactor 在 accept 抛 OSError 时会 `sock.close()`
（`asyncio/proactor_events.py:842-849`），之后进程还活着但端口不再监听。
触发方式很日常：客户端连上后立刻 RST（手机 App 被 force-stop 时隧道那段就是这样）。

这个测试就复现那个触发方式：
  1) 连上 8210 后用 SO_LINGER(1,0) 立刻 RST 断开 —— AcceptEx 会拿到 WinError 64；
  2) 每批之后检查：端口还在 LISTENING、/api/health 还能 200。
不打补丁的版本在第一批之后就会「进程活着但连不上」。

跑法：python _test_accept_resilience.py [批次数]
"""
import json
import socket
import struct
import subprocess
import sys
import time
import urllib.request

HOST, PORT = "127.0.0.1", 8210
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


def health():
    try:
        with urllib.request.urlopen("http://%s:%d/api/health" % (HOST, PORT), timeout=8) as r:
            return r.status == 200 and json.loads(r.read().decode()).get("ok") is True
    except Exception as e:
        return "ERR %s" % e


def listening():
    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True,
                         errors="replace").stdout
    for line in out.splitlines():
        if ":%d " % PORT in line and "LISTENING" in line:
            return True
    return False


def rst_burst(n):
    """连上立刻 RST（不是优雅关闭）—— 复现 WinError 64。"""
    made = 0
    for _ in range(n):
        try:
            s = socket.create_connection((HOST, PORT), timeout=5)
            # SO_LINGER onoff=1, linger=0 → close() 发 RST
            s.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            s.sendall(b"GET /api/health HTTP/1.1\r\nHost: x\r\n\r\n")
            s.close()
            made += 1
        except Exception:
            pass
        time.sleep(0.02)
    return made


def main():
    rounds = int(sys.argv[1]) if len(sys.argv) > 1 else 6
    print("基线：health=%s listening=%s" % (health(), listening()))
    ok(health() is True, "基线 health 200")
    ok(listening(), "基线端口 LISTENING")

    for i in range(1, rounds + 1):
        n = rst_burst(40)
        time.sleep(1.2)
        h, l = health(), listening()
        ok(h is True and l, "第 %d 批（%d 个 RST 连接）后仍可服务" % (i, n),
           "health=%s listening=%s" % (h, l))
        if not (h is True and l):
            break

    print("")
    print("PASS=%d FAIL=%d" % (PASS, FAIL))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
