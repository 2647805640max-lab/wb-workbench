# -*- coding: utf-8 -*-
"""端到端自检：真实出图 → 收藏 → few-shot → 提示词助手（2026-12-03）。

会真的切模式、真的出一张 512x512/6 步的图（约 2-4 分钟，含模型重载）。
退出码 0 = 全过。
"""
import json
import os
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8210"
TOKEN = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))["auth"]["token"]
IMAGES = r"<WB_ROOT>\state\images"
FAV = r"<WB_ROOT>\state\favorites"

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
    # 1) 真出图
    st, j = req("/api/image", "POST", {
        "prompt": "a white cat sitting on a wooden table, minimalist background, soft light",
        "width": 512, "height": 512, "steps": 6, "seed": 123456, "cfg": 3.0})
    check("提交出图", st == 202, "status=%d %r" % (st, j))
    if st != 202:
        return 1
    jid = j["job"]["id"]
    print("job:", jid)

    t0 = time.time()
    state = "queued"
    while time.time() - t0 < 420:
        st, jj = req("/api/job/%s" % jid)
        job = jj.get("job") or {}
        s = job.get("state")
        if s != state:
            state = s
            print("  [%3ds] %s %s%% %s" % (int(time.time() - t0), s,
                                           job.get("progress"), job.get("message")))
        if s in ("done", "error"):
            break
        time.sleep(3)
    check("出图完成", state == "done", "state=%s error=%r" % (state, job.get("error")))
    if state != "done":
        return 1

    # 2) 参数落库完整（这是收藏和重绘的前提）
    print("模型=%r seed=%r cfg=%r %sx%s steps=%s" % (
        job.get("model"), job.get("seed"), job.get("cfg"),
        job.get("width"), job.get("height"), job.get("steps")))
    check("model 字段= MOSS v2 (SFT)", job.get("model") == "MOSS v2 (SFT)",
          "=%r" % job.get("model"))
    check("seed 原样保留", job.get("seed") == 123456, "=%r" % job.get("seed"))
    check("cfg=3.0", job.get("cfg") == 3.0, "=%r" % job.get("cfg"))
    check("尺寸 512x512", job.get("width") == 512 and job.get("height") == 512)
    png = os.path.join(IMAGES, jid + ".png")
    webp = os.path.join(IMAGES, "webp", jid + ".webp")
    check("PNG 落盘", os.path.exists(png))
    check("出图后自动生成 WebP", os.path.exists(webp),
          "%d -> %d B" % (os.path.getsize(png), os.path.getsize(webp) if os.path.exists(webp) else -1))

    # 3) 收藏
    st, r = req("/api/job/%s/like" % jid, "POST", {"on": True, "note": "自检：白猫"})
    check("收藏 ok", st == 200 and r.get("ok"), "%s %r" % (st, r.get("error")))
    fav = r.get("favorite") or {}
    check("收藏副本 = favorites/<id>.png",
          os.path.exists(os.path.join(FAV, jid + ".png")))
    check("收藏带 model", fav.get("model") == "MOSS v2 (SFT)", "=%r" % fav.get("model"))
    check("收藏带 seed", fav.get("seed") == 123456)
    check("收藏带 cfg", fav.get("cfg") == 3.0)

    # 4) 图片模式下调提示词助手：必须明确报错，而不是挂住
    st, r = req("/api/prompt/assist", "POST", {"idea": "雨夜霓虹街道上一只撑伞的猫", "k": 3})
    check("出图模式下 assist 明确报错", st == 503 and r.get("error") == "E_LLM_DOWN",
          "status=%d %r" % (st, r.get("message")))

    # 5) 切回文本，再让大模型按收藏风格写一条
    print("切回文本模式…")
    st, r = req("/api/mode", "POST", {"mode": "text"})
    check("切文本已发起", st == 200, "%r" % r)
    ok_text = False
    t1 = time.time()
    while time.time() - t1 < 300:
        st, mm = req("/api/mode")
        if mm.get("mode") == "text" and not mm.get("switching"):
            ok_text = True
            break
        time.sleep(3)
    check("文本模式就绪", ok_text, "mode=%r" % mm.get("mode"))

    st, r = req("/api/prompt/assist",
                "POST", {"idea": "雨夜霓虹街道上一只撑伞的猫", "k": 3})
    txt = (r.get("text") or "").strip()
    check("assist 200", st == 200 and r.get("ok"), "status=%d %r" % (st, r))
    check("assist 返回提示词", len(txt) >= 8, "text=%r" % txt[:120])
    check("assist 用了 few-shot", len(r.get("used") or []) >= 1,
          "used=%d" % len(r.get("used") or []))
    print("生成的提示词：", txt[:200])

    # 6) 收尾：撤掉自检收藏（把库留给用户自己攒）
    st, _ = req("/api/job/%s/like" % jid, "POST", {"on": False})
    check("撤销收藏", st == 200)
    check("撤掉后副本已删", not os.path.exists(os.path.join(FAV, jid + ".png")))

    print("\n%d 项失败" % len(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
