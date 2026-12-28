# -*- coding: utf-8 -*-
"""冷启动批量对照：先切回文本（卸掉 MOSS），再跑 n=2，量"模型重载只付一次"的真实收益。

预期：约 200s（重载 ~180s + 2×~10s 采样）；
对照：两张分开冷跑 = 2 × 194.4s = 388.8s。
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


def wait_mode(target, timeout=300):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, j = req("/api/mode")
        if j.get("mode") == target and not j.get("switching"):
            return time.time() - t0
        time.sleep(3)
    return -1


def main():
    # 1) 切回文本，确保 MOSS 被 /free 卸掉（冷启动条件）
    st, j = req("/api/mode", "POST", {"mode": "text"})
    dt = wait_mode("text")
    check("已切回文本（模型已卸）", dt >= 0, "%.0fs" % dt)

    # 2) 冷启动批量 n=2
    t0 = time.time()
    st, j = req("/api/image", "POST", {
        "prompt": "a tiny paper boat on a calm lake at dawn, minimalist",
        "width": 512, "height": 512, "steps": 6, "n": 2})
    check("提交 n=2 -> 202", st == 202, "status=%d %r" % (st, j.get("error")))
    ids = [x["id"] for x in (j.get("jobs") or [])]
    check("2 个任务", len(ids) == 2)

    deadline = time.time() + 700
    states = {}
    while time.time() < deadline:
        done = True
        for i in ids:
            _, jj = req("/api/job/%s" % i)
            states[i] = (jj.get("job") or {}).get("state")
            if states[i] not in ("done", "error"):
                done = False
        if done:
            break
        time.sleep(3)
    el = time.time() - t0
    check("两张开全部完成", all(v == "done" for v in states.values()), "%r" % states)
    print("\n冷启动 n=2 总耗时 %.1fs（对照：两张分开冷跑 388.8s，省 %.1fs / %.0f%%）"
          % (el, 388.8 - el, (388.8 - el) / 388.8 * 100))
    check("比分开冷跑省 >= 40%", el < 388.8 * 0.6, "%.1fs" % el)

    print("\n%d 项失败" % len(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
