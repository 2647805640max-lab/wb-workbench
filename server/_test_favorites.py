# -*- coding: utf-8 -*-
"""收藏 / few-shot / 重绘参数 的接口自检（2026-12-03）。

可数断言，失败非 0 退出：
  1) /api/images 必须带 seed/cfg/model
  2) 收藏后：favorites 行完整、图片副本存在、golden_prompts.json 有这条
  3) /api/favorites 返回的参数够"重绘"用（prompt/seed/w/h/steps/cfg/model）
  4) /api/job/<id>/image?fmt=webp 返回 image/webp 且字节数 < 原图
  5) 取消收藏后行消失、副本删除、原图仍在
"""
import json
import sys
import urllib.parse
import urllib.request

BASE = "http://127.0.0.1:8210"
TOKEN = json.load(open(r"<WB_ROOT>\config.json", encoding="utf-8"))["auth"]["token"]
FAV = r"<WB_ROOT>\state\favorites"
IMAGES = r"<WB_ROOT>\state\images"
GOLDEN_JSON = r"<WB_ROOT>\state\golden_prompts.json"

fails = []


def req(path, method="GET", body=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(BASE + path, data=data, method=method,
                               headers={"X-WB-Token": TOKEN,
                                        "Content-Type": "application/json"})
    with urllib.request.urlopen(r, timeout=30) as resp:
        b = resp.read()
        return b if raw else json.loads(b.decode("utf-8"))


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (("  " + detail) if detail else ""))
    if not cond:
        fails.append(name)


def main():
    # 1) /api/images 字段
    j = req("/api/images?limit=20")
    items = j.get("items") or []
    check("images>0", len(items) > 0, "count=%d" % len(items))
    with_img = [x for x in items if x.get("has_image")]
    check("images 有图", len(with_img) > 0)
    # 优先挑新代码生成的记录（有 model 字段），老图 model 本来就空
    with_model = [x for x in with_img if x.get("model")]
    it = (with_model or with_img)[0]
    check("选用带 model 的记录", bool(with_model), "model=%r" % it.get("model"))
    for k in ("seed", "cfg", "model", "width", "height", "steps"):
        check("images.%s 存在" % k, k in it, "=%r" % it.get(k))

    jid = it["id"]
    png = "%s\\%s.png" % (IMAGES, jid)
    import os
    png_before = os.path.getsize(png) if os.path.exists(png) else -1

    # 2) 收藏
    r = req("/api/job/%s/like" % jid, "POST", {"on": True, "note": "自检收藏", "tags": ["自检"]})
    check("like ok", r.get("ok") is True)
    fav = r.get("favorite") or {}
    check("fav.prompt", bool(fav.get("prompt")))
    check("fav.seed", fav.get("seed") is not None, "=%r" % fav.get("seed"))
    check("fav.cfg", fav.get("cfg") is not None, "=%r" % fav.get("cfg"))
    check("fav.model", bool(fav.get("model")), "=%r" % fav.get("model"))
    check("fav.note", fav.get("note") == "自检收藏", "=%r" % fav.get("note"))
    check("fav.tags", fav.get("tags") == ["自检"], "=%r" % fav.get("tags"))
    check("fav 图片副本存在", os.path.exists("%s\\%s.png" % (FAV, jid)))
    check("原图仍在", os.path.exists(png))

    gj = json.load(open(GOLDEN_JSON, encoding="utf-8"))
    got = [x for x in gj.get("items", []) if x["id"] == jid]
    check("golden_prompts.json 有这条", len(got) == 1)
    if got:
        g = got[0]
        for k in ("prompt", "seed", "width", "height", "steps", "cfg", "model", "tags"):
            check("json.%s" % k, k in g, "=%r" % g.get(k))

    # 3) 收藏列表（重绘参数齐全）
    lst = req("/api/favorites?limit=50")
    check("favorites ok", lst.get("ok") is True)
    hit = [x for x in lst.get("items", []) if x["id"] == jid]
    check("favorites 含刚收藏", len(hit) == 1)
    if hit:
        h = hit[0]
        for k in ("prompt", "seed", "width", "height", "steps", "cfg", "model"):
            check("favorites.%s" % k, h.get(k) is not None, "=%r" % h.get(k))

    # 4) few-shot
    fs = req("/api/favorites/fewshot?k=5")
    check("fewshot ok", fs.get("ok") is True)
    check("fewshot 有样本", len(fs.get("items") or []) >= 1)

    # 5) webp
    wb = req("/api/job/%s/image?fmt=webp" % jid, raw=True)
    check("webp 是 WEBP 魔数", wb[:4] == b"RIFF" and wb[8:12] == b"WEBP",
          "header=%r" % wb[:12])
    if png_before > 0:
        check("webp 比 png 小", len(wb) < png_before,
              "%d < %d" % (len(wb), png_before))

    # 6) 取消收藏
    r2 = req("/api/job/%s/like" % jid, "POST", {"on": False})
    check("unlike ok", r2.get("ok") is True)
    check("副本已删", not os.path.exists("%s\\%s.png" % (FAV, jid)))
    check("原图仍在(2)", os.path.exists(png))
    lst2 = req("/api/favorites?limit=50")
    check("列表里没了", not any(x["id"] == jid for x in lst2.get("items", [])))

    print("\n%d 项失败" % len(fails))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
