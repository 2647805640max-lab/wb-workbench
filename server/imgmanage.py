# -*- coding: utf-8 -*-
"""出图文件的本地压缩与管理（2026-12-03）。

对应需求：
  · 本地图片压缩：新出的图自动压成 WebP（手机端省流量 / 归档）。
  · 按日期 / 风格自动分类打标签：写进 media 表，另生成一份人看的 index.md。

约定：
  · **原图永远不动**（state/images/<id>.png 是历史/重绘的源），
    压缩版放 state/images/webp/<id>.webp，PNG 仍是唯一真源。
  · 收藏过的图会把 webp_path 回填到 favorites 表，接口 ?fmt=webp 直接吐压缩版。

用法：
  python imgmanage.py scan              # 把还没压的 PNG 全压一遍
  python imgmanage.py scan --recheck    # 连已经压过的也重压（阈值/质量改了才用）
  python imgmanage.py watch             # 常驻：每 30 秒扫一次新图
  python imgmanage.py index             # 重新生成 state/images/index.md
  python imgmanage.py stats             # 打印压缩收益
"""
import json
import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
IMAGES_DIR = Path(os.environ.get("WB_IMAGES_DIR", str(ROOT / "state" / "images")))
WEBP_DIR = IMAGES_DIR / "webp"
DB_PATH = Path(os.environ.get("WB_JOBS_DB", str(ROOT / "state" / "jobs.db")))
INDEX_MD = IMAGES_DIR / "index.md"

_LOCK = threading.Lock()

_SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    id TEXT PRIMARY KEY,
    png_path TEXT,
    webp_path TEXT,
    png_bytes INTEGER,
    webp_bytes INTEGER,
    width INTEGER,
    height INTEGER,
    date TEXT,
    tags TEXT,
    prompt TEXT,
    created REAL,
    converted REAL
);
CREATE INDEX IF NOT EXISTS idx_media_date ON media(date);
"""

# 风格关键词 → 标签。只做"能解释得清"的词表匹配，不调模型（零 token、可复现）。
STYLE_TAGS = {
    "赛博": "赛博朋克", "cyber": "赛博朋克", "neuromancer": "赛博朋克",
    "水墨": "水墨", "ink": "水墨", "国风": "国风", "中国画": "国风",
    "写实": "写实", "photo": "写实", "photoreal": "写实", "realistic": "写实",
    "动漫": "动漫", "anime": "动漫", "二次元": "动漫", "漫画": "动漫",
    "3d": "3D", "octane": "3D", "渲染": "3D", "render": "3D",
    "油画": "油画", "oil": "油画", "painting": "油画",
    "胶片": "胶片", "film": "胶片", "analog": "胶片",
    "极简": "极简", "minimal": "极简",
    "霓虹": "霓虹", "neon": "霓虹",
    "奇幻": "奇幻", "fantasy": "奇幻",
    "城市": "城市", "urban": "城市", "city": "城市", "街": "城市",
    "人像": "人像", "portrait": "人像",
    "风景": "风景", "landscape": "风景",
    "建筑": "建筑", "architecture": "建筑",
    "太空": "太空", "space": "太空", "宇宙": "太空",
    "猫": "猫", "cat": "猫", "狗": "狗", "dog": "狗",
}


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    return c


def init():
    with _LOCK, _conn() as c:
        c.executescript(_SCHEMA)
        c.commit()
    return str(DB_PATH)


def tags_for(prompt, note=""):
    text = ((prompt or "") + " " + (note or "")).lower()
    out = []
    for kw, tag in STYLE_TAGS.items():
        if kw in text and tag not in out:
            out.append(tag)
    return out


def _update_favorite_webp(jid, webp_path):
    try:
        with _LOCK, _conn() as c:
            c.execute("UPDATE favorites SET webp_path=? WHERE id=?", (str(webp_path), jid))
            c.commit()
    except Exception:
        pass


def convert_one(png_path, jid=None):
    """把一张 PNG 压成 WebP。幂等：已存在且不旧于源文件就直接返回。

    返回 {"ok":bool, "id","webp","png_bytes","webp_bytes","skipped":bool}。
    """
    src = Path(png_path)
    if not src.exists():
        return {"ok": False, "id": jid or src.stem, "error": "源图不存在"}
    jid = jid or src.stem
    WEBP_DIR.mkdir(parents=True, exist_ok=True)
    dst = WEBP_DIR / (jid + ".webp")
    if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
        _update_favorite_webp(jid, dst)
        return {"ok": True, "id": jid, "webp": str(dst),
                "png_bytes": src.stat().st_size, "webp_bytes": dst.stat().st_size,
                "skipped": True}
    try:
        from PIL import Image
        with Image.open(src) as im:
            im = im.convert("RGB")
            w, h = im.size
            im.save(str(dst), "WEBP", quality=82, method=4)
    except Exception as e:
        try:
            dst.unlink()
        except Exception:
            pass
        return {"ok": False, "id": jid, "error": repr(e)[:200]}
    png_bytes, webp_bytes = src.stat().st_size, dst.stat().st_size
    # 更新 media 表（tags 从 jobs 的 prompt 补）
    try:
        prompt = ""
        with _LOCK, _conn() as c:
            r = c.execute("SELECT prompt FROM jobs WHERE id=?", (jid,)).fetchone()
            if r:
                prompt = r[0] or ""
            fr = c.execute("SELECT note FROM favorites WHERE id=?", (jid,)).fetchone()
            note = fr[0] if fr else ""
            c.execute("""INSERT INTO media
                (id,png_path,webp_path,png_bytes,webp_bytes,width,height,date,tags,
                 prompt,created,converted)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                 webp_path=excluded.webp_path, webp_bytes=excluded.webp_bytes,
                 width=excluded.width, height=excluded.height,
                 date=excluded.date, tags=excluded.tags,
                 converted=excluded.converted""",
                      (jid, str(src), str(dst), png_bytes, webp_bytes, w, h,
                       time.strftime("%Y-%m-%d", time.localtime(src.stat().st_mtime)),
                       json.dumps(tags_for(prompt, note), ensure_ascii=False),
                       prompt, src.stat().st_mtime, time.time()))
            c.commit()
    except Exception:
        pass
    _update_favorite_webp(jid, dst)
    return {"ok": True, "id": jid, "webp": str(dst),
            "png_bytes": png_bytes, "webp_bytes": webp_bytes, "skipped": False}


def scan(recheck=False):
    """扫一遍 images 目录。recheck=True 时连已压过的也重压。"""
    init()
    if not IMAGES_DIR.exists():
        return {"ok": True, "total": 0, "converted": 0, "saved_bytes": 0}
    pngs = sorted(IMAGES_DIR.glob("*.png"))
    done = 0
    saved = 0
    failed = []
    for p in pngs:
        dst = WEBP_DIR / (p.stem + ".webp")
        if dst.exists() and not recheck and dst.stat().st_mtime >= p.stat().st_mtime:
            _update_favorite_webp(p.stem, dst)   # 已压过的也要把路径回填给收藏
            continue
        r = convert_one(p)
        if r.get("ok"):
            done += 1
            saved += max(0, r["png_bytes"] - r["webp_bytes"])
        else:
            failed.append((p.name, r.get("error")))
    return {"ok": True, "total": len(pngs), "converted": done,
            "saved_bytes": saved, "failed": failed}


def stats():
    init()
    with _LOCK, _conn() as c:
        row = c.execute("SELECT COUNT(*), COALESCE(SUM(png_bytes),0), "
                        "COALESCE(SUM(webp_bytes),0) FROM media").fetchone()
        n, pb, wb = row[0], row[1], row[2]
    pngs = len(list(IMAGES_DIR.glob("*.png"))) if IMAGES_DIR.exists() else 0
    webps = len(list(WEBP_DIR.glob("*.webp"))) if WEBP_DIR.exists() else 0
    return {"indexed": n, "png_files": pngs, "webp_files": webps,
            "png_bytes": pb, "webp_bytes": wb,
            "ratio": (round(wb / pb, 3) if pb else None),
            "saved_bytes": max(0, pb - wb)}


def build_index():
    """生成人看的 index.md：按日期分组，带风格标签和压缩收益。"""
    init()
    with _LOCK, _conn() as c:
        rows = c.execute("SELECT * FROM media ORDER BY date DESC, id DESC").fetchall()
    lines = ["# 出图索引（自动生成，别手改）", "",
             "> 日期分组 + 风格标签。原图 state/images/*.png，压缩版 webp/*.webp。", ""]
    cur_date = None
    for r in rows:
        d = dict(r)
        if d["date"] != cur_date:
            cur_date = d["date"]
            lines += ["## %s" % cur_date, ""]
        try:
            tags = json.loads(d.get("tags") or "[]")
        except Exception:
            tags = []
        tag_s = (" `" + "` `".join(tags) + "`") if tags else ""
        prompt = (d.get("prompt") or "").replace("\n", " ")[:80]
        lines.append("- `%s`%s %s（%d→%d KB）" % (
            d["id"], tag_s, prompt,
            (d.get("png_bytes") or 0) // 1024, (d.get("webp_bytes") or 0) // 1024))
    lines.append("")
    INDEX_MD.write_text("\n".join(lines), encoding="utf-8")
    return str(INDEX_MD)


def watch(interval=30):
    print("watch: 每 %ds 扫一次新图（Ctrl+C 退出）" % interval)
    while True:
        r = scan()
        if r["converted"]:
            print("[%s] 新压 %d 张，省 %.1f MB" % (
                time.strftime("%H:%M:%S"), r["converted"], r["saved_bytes"] / 1048576))
            build_index()
        time.sleep(interval)


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "scan"
    if cmd == "scan":
        r = scan(recheck="--recheck" in argv)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        build_index()
        return 0 if not r["failed"] else 1
    if cmd == "watch":
        watch(int(argv[argv.index("--interval") + 1]) if "--interval" in argv else 30)
        return 0
    if cmd == "index":
        print(build_index())
        return 0
    if cmd == "stats":
        print(json.dumps(stats(), ensure_ascii=False, indent=2))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
