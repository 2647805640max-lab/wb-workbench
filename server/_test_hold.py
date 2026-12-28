# -*- coding: utf-8 -*-
"""「保持出图模式」自检（需要服务以 WB_IMAGE_IDLE_SEC=8 启动，快速验证回切逻辑）。

断言：
  1) 不保持：空闲阈值到 → 自动切回 text（基线）
  2) 保持 120s：同样空闲时长 → 仍是 image
  3) 取消保持（seconds=0）→ 再空闲 → 切回 text
退出码 0 = 全过。
"""
import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8210"
TOKEN = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))["auth"]["token"]
fails = []


def req(path, method="GET", body=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={"X-WB-Token": TOKEN,
                                        "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8") or "{}")


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        fails.append(name)


def wait_mode(target, timeout=180):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, j = req("/api/mode")
        if j.get("mode") == target and not j.get("switching"):
            return time.time() - t0
        time.sleep(2)
    return -1


def mode():
    return req("/api/mode")[1]


def main():
    # 0) 起点：确保在 text
    req("/api/mode", "POST", {"mode": "text"})
    check("起点 text", wait_mode("text") >= 0)

    # 1) 基线：切 image 后不保持，空闲 8s + 巡看 20s → 应该自动回 text
    req("/api/mode", "POST", {"mode": "image"})
    check("切到 image", wait_mode("image") >= 0)
    dt = wait_mode("text", timeout=90)
    check("基线：空闲后自动回 text", dt >= 0, "%.0fs 后回切" % dt)

    # 2) 保持：切 image + hold 120s，等 50s，必须还在 image
    req("/api/mode", "POST", {"mode": "image"})
    check("再次切到 image", wait_mode("image") >= 0)
    st, h = req("/api/image/hold", "POST", {"seconds": 120})
    check("hold 接口 200", st == 200 and h.get("ok"), "%r" % h)
    check("hold_remaining>0", (h.get("hold_remaining") or 0) > 0, "=%r" % h.get("hold_remaining"))
    time.sleep(50)
    m = mode()
    check("保持期间不自动回切", m.get("mode") == "image" and not m.get("switching"),
          "mode=%r hold_remaining=%r" % (m.get("mode"), m.get("hold_remaining")))

    # 3) 取消保持 → 再空闲 → 回 text
    st, h2 = req("/api/image/hold", "POST", {"seconds": 0})
    check("取消 hold", st == 200 and h2.get("hold_remaining") == 0)
    dt2 = wait_mode("text", timeout=90)
    check("取消后空闲回 text", dt2 >= 0, "%.0fs 后回切" % dt2)

    print("\n%d 项失败" % len(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
