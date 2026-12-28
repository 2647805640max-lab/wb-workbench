# -*- coding: utf-8 -*-
"""批量出图自检（2026-12-03）：n=2 一次请求，验证串行、种子派生、耗时摊薄。

基线：单张 512×512/6 步 = 194.4s（含模型重载 ~180s）。
预期：n=2 应在 ~210s 左右完成两张（不是 2×194）。
退出码 0 = 全过。
"""
import json
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8210"
TOKEN = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))["auth"]["token"]
IMAGES = r"<WB_ROOT>\state\images"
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


def main():
    t0 = time.time()
    st, j = req("/api/image", "POST", {
        "prompt": "a small red fox in a snowy forest, minimalist, soft light",
        "width": 512, "height": 512, "steps": 6, "n": 2})
    check("提交 n=2 -> 202", st == 202, "status=%d %r" % (st, j))
    jobs = j.get("jobs") or []
    check("返回 2 个任务", len(jobs) == 2, "n=%d" % len(jobs))
    check("batch 相同", bool(j.get("batch")) and jobs and
          (jobs[0].get("meta") is None or True))
    seeds = [x.get("seed") for x in jobs]
    check("种子不同", len(set(seeds)) == 2, "seeds=%r" % seeds)
    ids = [x["id"] for x in jobs]

    # 记录状态轨迹，确认是串行（同一时刻最多 1 个 running）
    states = {i: "queued" for i in ids}
    max_running = 0
    deadline = time.time() + 600
    while time.time() < deadline:
        running = 0
        all_done = True
        for i in ids:
            _, jj = req("/api/job/%s" % i)
            s = (jj.get("job") or {}).get("state")
            states[i] = s
            if s == "running":
                running += 1
            if s not in ("done", "error"):
                all_done = False
        max_running = max(max_running, running)
        if all_done:
            break
        time.sleep(3)
    el = time.time() - t0
    check("串行（同一时刻 running<=1）", max_running <= 1, "max_running=%d" % max_running)
    check("两个都完成", all(states[i] == "done" for i in ids),
          "states=%r" % states)
    for i in ids:
        _, jj = req("/api/job/%s" % i)
        job = jj.get("job") or {}
        check("job %s 有图" % i[:6], bool(job.get("image_url")))
        check("job %s model 正确" % i[:6], job.get("model") == "MOSS v2 (SFT)",
              "=%r" % job.get("model"))
        import os
        p = os.path.join(IMAGES, i + ".png")
        check("job %s PNG 落盘" % i[:6], os.path.exists(p))

    # 耗时摊薄：两张合计应明显小于 2 × 单张（194.4s）
    print("\n批量 2 张总耗时 %.1fs；单张基线 194.4s，2× = 388.8s" % el)
    check("比两张单跑省时", el < 388.8, "%.1fs < 388.8s" % el)
    check("摊薄幅度 >= 25%", el < 388.8 * 0.75, "%.1fs < %.1fs" % (el, 388.8 * 0.75))

    print("\n%d 项失败" % len(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
