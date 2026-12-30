# -*- coding: utf-8 -*-
"""出图任务的持久化存储（SQLite）。

为什么需要（2026-12-03 用户反馈）：
  · 手机提交提示词后，只要断连（弱网/后台被杀），就**再也看不到这张图**；
  · 因为任务元数据只存在 `wb_api` 的内存字典 `JOBS` 里，进程一重启、或手机一轮询不上，记录就没了。
  但**图片文件其实是持久的**（state/images/<jobid>.png 一直在盘上，今天已经 42 张）。
  所以缺的只是"元数据持久化 + 历史列表接口"。

设计：
  · 表 jobs(id PK, prompt, negative, width, height, steps, seed,
             state, progress, message, error,
             created, started, finished, image_path)
  · wb_api 内存里的 JOBS 仍然当热缓存；查不到就回落 DB。
  · 启动时把最近 N 条载入内存，这样"重启后历史还在"。
  · 全部用同步 sqlite3（本地盘、单进程、写入很少），不引入额外依赖。
"""
import json
import logging
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

_HERE = Path(__file__).resolve().parent        # 审计 P2-11：默认路径由代码位置派生
DB_PATH = Path(os.environ.get("WB_JOBS_DB") or (_HERE / "state" / "jobs.db"))
_LOCK = threading.Lock()
_LOG = logging.getLogger("wb.jobstore")

# 影像扩展字段（2026-12-29）：只存进 meta JSON，旧库无需 ALTER。
_META_KEYS = ("engine", "kind", "loras", "ref_ids", "ref_paths", "ref_count",
              "h3_mode", "duration", "fps", "resolution", "video_path",
              "poster_path", "video_bytes",
              # 2026-12-30 OA-02：draft（3 步草案）与 length（H3 实际帧数）此前漏存，
              # 重启恢复的队列任务会从草案退化成正式 4 步、H3 时长失真。
              "draft", "length")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    prompt TEXT,
    negative TEXT,
    width INTEGER,
    height INTEGER,
    steps INTEGER,
    seed INTEGER,
    cfg REAL,
    model TEXT,
    state TEXT,
    progress INTEGER,
    message TEXT,
    error TEXT,
    created REAL,
    started REAL,
    finished REAL,
    image_path TEXT,
    meta TEXT
);
CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_state ON jobs(state);
"""

# 收藏表（2026-12-03 二次改造）：用户嘴里的"私人偏好库"。
# 与 jobs 分开的原因：jobs 是**每次出图的流水**（会自动淘汰/回填），
# favorites 是**人工挑选过的稳定副本**，带 note/tags，要能导出 JSON 给大模型做 few-shot。
_FAV_SCHEMA = """
CREATE TABLE IF NOT EXISTS favorites (
    id TEXT PRIMARY KEY,
    prompt TEXT,
    negative TEXT,
    width INTEGER,
    height INTEGER,
    steps INTEGER,
    seed INTEGER,
    cfg REAL,
    model TEXT,
    note TEXT,
    tags TEXT,
    image_path TEXT,
    webp_path TEXT,
    created REAL,
    favorited REAL
);
CREATE INDEX IF NOT EXISTS idx_fav_time ON favorites(favorited DESC);
"""


def _conn():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(str(DB_PATH), timeout=10)
    c.row_factory = sqlite3.Row
    try:
        c.execute("PRAGMA busy_timeout=10000")
        c.execute("PRAGMA synchronous=FULL")
    except Exception:
        pass
    return c


def _backup_before_migration(c):
    """v2.0 Phase 1：旧库 ALTER 前先做完整 online backup（带完整性校验）。"""
    try:
        import hashlib
        bdir = DB_PATH.parent / "backup"
        bdir.mkdir(parents=True, exist_ok=True)
        dest = bdir / ("%s-before-migrate-%s.db" % (DB_PATH.stem, time.strftime("%Y%m%d-%H%M%S")))
        if dest.exists():
            dest = bdir / (dest.name[:-3] + "-%d.db" % os.getpid())
        dst = sqlite3.connect(str(dest))
        try:
            c.backup(dst)
            chk = dst.execute("PRAGMA integrity_check").fetchone()[0]
        finally:
            dst.close()
        if str(chk).lower() != "ok":
            raise RuntimeError("迁移前备份完整性失败：%r" % (chk,))
        dest.with_suffix(dest.suffix + ".sha256").write_text(
            "%s  %s\n" % (hashlib.sha256(dest.read_bytes()).hexdigest(), dest.name), encoding="utf-8")
        return str(dest)
    except Exception as e:
        raise RuntimeError("jobs.db 迁移前备份失败，拒绝迁移：%r" % (e,))


def init():
    with _LOCK, _conn() as c:
        try:
            c.execute("PRAGMA journal_mode=WAL")
        except Exception:
            pass
        cols = [r[1] for r in c.execute("PRAGMA table_info(jobs)").fetchall()]
        if cols and any(k not in cols for k in ("golden", "golden_note", "golden_at", "cfg", "model")):
            _backup_before_migration(c)
        c.executescript(_SCHEMA)
        c.executescript(_FAV_SCHEMA)
        # 新建库时 _SCHEMA 已带 cfg/model 列；刷新一次，避免下面的 ALTER 重复加列
        cols = [r[1] for r in c.execute("PRAGMA table_info(jobs)").fetchall()]
        # 迁移：老库没有 golden 列就补上（2026-12-03 点赞功能）
        if "golden" not in cols:
            c.execute("ALTER TABLE jobs ADD COLUMN golden INTEGER DEFAULT 0")
        if "golden_note" not in cols:
            c.execute("ALTER TABLE jobs ADD COLUMN golden_note TEXT DEFAULT ''")
        if "golden_at" not in cols:
            c.execute("ALTER TABLE jobs ADD COLUMN golden_at REAL")
        # 迁移：把 CFG / 模型版本也落库（之前只在内存里，导出时拿不到）
        if "cfg" not in cols:
            c.execute("ALTER TABLE jobs ADD COLUMN cfg REAL DEFAULT 0")
        if "model" not in cols:
            c.execute("ALTER TABLE jobs ADD COLUMN model TEXT DEFAULT ''")
        c.commit()
        _migrate_golden(c)
        fcols = [r[1] for r in c.execute("PRAGMA table_info(favorites)").fetchall()]
        if "webp_path" not in fcols:
            c.execute("ALTER TABLE favorites ADD COLUMN webp_path TEXT")
            c.commit()
    return str(DB_PATH)


def _migrate_golden(c):
    """把改造前点过赞的 jobs 迁进 favorites（只迁有图的，失败就跳过）。"""
    try:
        have = {r[0] for r in c.execute("SELECT id FROM favorites").fetchall()}
        rows = c.execute("SELECT * FROM jobs WHERE golden=1").fetchall()
        added = 0
        for r in rows:
            j = _row_to_job(r)
            if j["id"] in have:
                continue
            src = Path(j.get("image_path") or "") if j.get("image_path") else None
            if src is None or not src.exists():
                g = _IMAGES_DIR / (j["id"] + ".png")
                src = g if g.exists() else None
            if src is None:
                continue
            try:
                FAV_DIR.mkdir(parents=True, exist_ok=True)
                dst = FAV_DIR / (j["id"] + ".png")
                if not dst.exists():
                    shutil.copy2(str(src), str(dst))
            except Exception:
                continue
            c.execute("""INSERT INTO favorites
                (id,prompt,negative,width,height,steps,seed,cfg,model,note,tags,
                 image_path,created,favorited)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (j["id"], j.get("prompt") or "", j.get("negative") or "",
                       j.get("width") or 0, j.get("height") or 0, j.get("steps") or 0,
                       j.get("seed") or 0, j.get("cfg") or 0, j.get("model") or "",
                       j.get("golden_note") or "", "[]", str(dst),
                       j.get("created") or time.time(),
                       j.get("golden_at") or time.time()))
            added += 1
        if added:
            c.commit()
    except Exception:
        pass


def upsert(job):
    """把任务当前状态写进库（幂等，随时可调）。"""
    if not job or not job.get("id"):
        return
    meta = dict(job.get("meta") or {})
    for k in _META_KEYS:
        if job.get(k) is not None:
            meta[k] = job[k]
    row = (
        str(job.get("id")),
        job.get("prompt") or "",
        job.get("negative") or "",
        int(job.get("width") or 0),
        int(job.get("height") or 0),
        int(job.get("steps") or 0),
        int(job.get("seed") or 0),
        float(job.get("cfg") or 0),
        job.get("model") or "",
        job.get("state") or "queued",
        int(job.get("progress") or 0),
        job.get("message") or "",
        job.get("error") or "",
        float(job.get("created") or time.time()),
        job.get("started"),
        job.get("finished"),
        job.get("image_path") or "",
        json.dumps(meta, ensure_ascii=False),
    )
    try:
        with _LOCK, _conn() as c:
            c.execute("""INSERT INTO jobs
                (id,prompt,negative,width,height,steps,seed,cfg,model,state,progress,
                 message,error,created,started,finished,image_path,meta)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                 state=excluded.state, progress=excluded.progress,
                 message=excluded.message, error=excluded.error,
                 started=excluded.started, finished=excluded.finished,
                 image_path=excluded.image_path, meta=excluded.meta""", row)
            c.commit()
    except Exception as e:
        # 持久化失败不能影响出图本身，但**不能静默**（OA-03：以前 except: pass，
        # 上游 _persist 的「job 持久化失败」日志永远不会触发，DB 锁/磁盘满时状态无声丢失）。
        _LOG.warning("jobstore.upsert 失败（job=%s 状态未落库）：%r", job.get("id"), e)


def get(jid):
    try:
        with _LOCK, _conn() as c:
            r = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            return _row_to_job(r) if r else None
    except Exception:
        return None


def _row_to_job(r):
    if not r:
        return None
    j = dict(r)
    try:
        j["meta"] = json.loads(j.get("meta") or "{}")
    except Exception:
        j["meta"] = {}
    for k in _META_KEYS:
        if k in j["meta"] and (k not in j or j.get(k) in (None, "")):
            j[k] = j["meta"][k]
    return j


def recent(limit=20, only_done=False, with_image_only=False):
    """最近的生成记录（新的在前）。给手机端"打开就能看到历史"。"""
    q = "SELECT * FROM jobs"
    cond = []
    if only_done:
        cond.append("state='done'")
    if with_image_only:
        cond.append("image_path IS NOT NULL AND image_path != ''")
    if cond:
        q += " WHERE " + " AND ".join(cond)
    q += " ORDER BY created DESC LIMIT ?"
    try:
        with _LOCK, _conn() as c:
            rows = c.execute(q, (int(limit),)).fetchall()
    except Exception:
        return []
    out = []
    for r in rows:
        j = _row_to_job(r)
        p = j.get("image_path") or ""
        # 老记录（回填的）image_path 是空的，但文件名就是 id → 用约定路径兜底
        if not p:
            guess = Path(os.environ.get("WB_IMAGES_DIR", r"<WB_ROOT>\state\images")) / (j["id"] + ".png")
            if guess.exists():
                p = str(guess)
        out.append({
            "id": j["id"],
            "prompt": j.get("prompt") or "",
            "width": j.get("width"), "height": j.get("height"),
            "steps": j.get("steps"),
            "seed": j.get("seed"),
            "cfg": j.get("cfg"),
            "model": j.get("model") or "",
            "state": j.get("state"),
            "created": j.get("created"),
            "finished": j.get("finished"),
            "error": j.get("error") or "",
            "has_image": bool(p and Path(p).exists()),
            "meta": j.get("meta") or {},
        })
    return out


def backfill_from_images(images_dir, default_prompt="（历史图，提示词未记录）"):
    """把磁盘上已有但库里没有的 PNG 补进历史。

    为什么要这个：改造前只有内存记录，盘上已经有几十张图但库里是空的。
    不回填的话，用户第一次打开"历史"会看到空白，等于没解决问题。
    job 文件名就是 id（state/images/<jobid>.png），所以能直接对上。
    """
    d = Path(images_dir)
    if not d.exists():
        return 0
    added = 0
    try:
        with _LOCK, _conn() as c:
            known = {r[0] for r in c.execute("SELECT id FROM jobs").fetchall()}
            for p in sorted(d.glob("*.png")):
                jid = p.stem
                if jid in known:
                    continue
                st = p.stat()
                c.execute("""INSERT INTO jobs
                    (id,prompt,negative,width,height,steps,seed,state,progress,
                     message,error,created,started,finished,image_path,meta)
                    VALUES (?,?,'',0,0,0,0,'done',100,'历史记录','',
                            ?,NULL,?,'','{}')""",
                          (jid, default_prompt, st.st_mtime, st.st_mtime))
                added += 1
            c.commit()
    except Exception:
        return added
    return added


def load_recent(limit=30):
    """启动时把最近的任务载入内存缓存。"""
    try:
        with _LOCK, _conn() as c:
            rows = c.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT ?",
                             (int(limit),)).fetchall()
    except Exception:
        return []
    return [_row_to_job(r) for r in rows]


def stats():
    try:
        with _LOCK, _conn() as c:
            total = c.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
            done = c.execute("SELECT COUNT(*) FROM jobs WHERE state='done'").fetchone()[0]
            err = c.execute("SELECT COUNT(*) FROM jobs WHERE state='error'").fetchone()[0]
        return {"total": total, "done": done, "error": err, "db": str(DB_PATH)}
    except Exception as e:
        return {"error": repr(e), "db": str(DB_PATH)}


if __name__ == "__main__":
    print("init:", init())
    print("stats:", stats())
    for x in recent(5)[:5]:
        print(" ", x["id"], x["state"], (x["prompt"] or "")[:30], x["has_image"])


# ---------------------------------------------------------------- 收藏（favorites / 金色提示词）
#
# 2026-12-03 二次改造，对应用户原话：
#   · 结构化保存：收藏时把**图片另存一份**到 state/favorites/<id>.png，
#     并把 prompt / seed / 尺寸 / 步数 / CFG / 模型版本 写进 favorites 表；
#   · Few-shot 提示词库：收藏库导出 state/golden_prompts.json 给大模型当参考样本；
#   · 一键垫图：前端拿收藏项的参数回填输入框即可（本模块只负责把参数完整吐出来）。
#
# 为什么另开一张表而不是继续用 jobs.golden：
#   jobs 是每次出图的流水（会被回填/淘汰），favorites 是人工挑过的稳定副本，
#   还要带 note/tags/模型版本，并且要能单独导出。混在流水里迟早被回填逻辑搅乱。

_IMAGES_DIR = Path(os.environ.get("WB_IMAGES_DIR", r"<WB_ROOT>\state\images"))
FAV_DIR = Path(os.environ.get("WB_FAV_DIR", r"<WB_ROOT>\state\favorites"))
GOLDEN_JSON = Path(os.environ.get("WB_GOLDEN_JSON", r"<WB_ROOT>\state\golden_prompts.json"))
VAULT_DIR = Path(os.environ.get("WB_PROMPTS_VAULT", r"<WB_ROOT>\state\prompts-vault"))


def _tags_of(raw):
    try:
        v = json.loads(raw or "[]")
        return v if isinstance(v, list) else []
    except Exception:
        return []


def _load_fav(r):
    if not r:
        return None
    d = dict(r)
    d["tags"] = _tags_of(d.get("tags"))
    return d


def favorite(jid, note="", tags=None):
    """收藏一条出图记录（幂等）。

    返回 (ok, fav_dict)。false 的原因：记录不存在、或原图已不在盘上。
    图片会复制到 state/favorites/，原始 PNG 不动（历史/回放仍用 state/images）。
    """
    tags = tags if isinstance(tags, list) else []
    try:
        with _LOCK, _conn() as c:
            r = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
            if not r:
                return False, None
            j = _row_to_job(r)
            src = Path(j.get("image_path") or "") if j.get("image_path") else None
            if src is None or not src.exists():
                g = _IMAGES_DIR / (jid + ".png")
                src = g if g.exists() else None
            if src is None:
                return False, None
            FAV_DIR.mkdir(parents=True, exist_ok=True)
            dst = FAV_DIR / (jid + ".png")
            need_copy = (not dst.exists()) or (dst.stat().st_size != src.stat().st_size)
            if need_copy:
                shutil.copy2(str(src), str(dst))
            # 如果这张图已经压过 WebP，收藏时就把路径带上（否则前端拿不到 ?fmt=webp）
            wp = _IMAGES_DIR / "webp" / (jid + ".webp")
            webp_path = str(wp) if wp.exists() else None
            now = time.time()
            c.execute("""INSERT INTO favorites
                (id,prompt,negative,width,height,steps,seed,cfg,model,note,tags,
                 image_path,webp_path,created,favorited)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET
                 note=excluded.note, tags=excluded.tags, cfg=excluded.cfg,
                 model=excluded.model, webp_path=excluded.webp_path,
                 favorited=excluded.favorited""",
                      (jid, j.get("prompt") or "", j.get("negative") or "",
                       int(j.get("width") or 0), int(j.get("height") or 0),
                       int(j.get("steps") or 0), int(j.get("seed") or 0),
                       float(j.get("cfg") or 0), j.get("model") or "",
                       (note or "")[:300], json.dumps(tags, ensure_ascii=False),
                       str(dst), webp_path, float(j.get("created") or now), now))
            c.execute("UPDATE jobs SET golden=1, golden_note=?, golden_at=? WHERE id=?",
                      ((note or "")[:300], now, jid))
            c.commit()
            fr = c.execute("SELECT * FROM favorites WHERE id=?", (jid,)).fetchone()
        return True, _load_fav(fr)
    except Exception:
        return False, None


def delete(jid):
    """删一条出图记录：jobs 行 + favorites 行 + 收藏副本 + prompts-vault 的 md。

    返回删掉的明细（给手机端如实回报，不装成功）。原图 PNG 由 wb_api 删。
    """
    out = {"jobs": 0, "favorites": 0, "files": []}
    try:
        with _LOCK, _conn() as c:
            out["jobs"] = c.execute("DELETE FROM jobs WHERE id=?", (jid,)).rowcount
            out["favorites"] = c.execute("DELETE FROM favorites WHERE id=?", (jid,)).rowcount
            c.commit()
    except Exception:
        return out
    for p in (FAV_DIR / (jid + ".png"), VAULT_DIR / (jid + ".md")):
        try:
            if p.exists():
                p.unlink()
                out["files"].append(str(p))
        except Exception:
            pass
    return out


def unfavorite(jid):
    """取消收藏：删表行 + 清 golden 位 + 删收藏目录里的副本（原图不动）。"""
    try:
        with _LOCK, _conn() as c:
            existed = c.execute("SELECT 1 FROM favorites WHERE id=?", (jid,)).fetchone()
            c.execute("DELETE FROM favorites WHERE id=?", (jid,))
            c.execute("UPDATE jobs SET golden=0, golden_note='', golden_at=NULL WHERE id=?",
                      (jid,))
            c.commit()
        if not existed:
            return False
        for p in (FAV_DIR / (jid + ".png"), VAULT_DIR / (jid + ".md")):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        return True
    except Exception:
        return False


def list_favorites(limit=50):
    try:
        with _LOCK, _conn() as c:
            rows = c.execute("SELECT * FROM favorites ORDER BY favorited DESC LIMIT ?",
                             (int(limit),)).fetchall()
    except Exception:
        return []
    return [_load_fav(r) for r in rows]


def get_favorite(jid):
    try:
        with _LOCK, _conn() as c:
            r = c.execute("SELECT * FROM favorites WHERE id=?", (jid,)).fetchone()
        return _load_fav(r)
    except Exception:
        return None


def is_golden(jid):
    try:
        with _LOCK, _conn() as c:
            r = c.execute("SELECT 1 FROM favorites WHERE id=?", (jid,)).fetchone()
            return bool(r)
    except Exception:
        return False


# 兼容旧调用（有些测试脚本还在用 set_golden / list_golden）
def set_golden(jid, on=True, note=""):
    if on:
        ok, fav = favorite(jid, note=note)
        return ok, fav
    return unfavorite(jid), None


def list_golden(limit=50):
    return list_favorites(limit)


def few_shot(k=5):
    """给大模型写提示词用的 few-shot 样本：最近收藏的 k 条（含完整参数）。"""
    return list_favorites(limit=max(1, int(k)))


def _fav_for_md(fav):
    """接受 favorites 行或 jobs 行，统一成写 md 需要的字段。"""
    if fav.get("favorited") is not None and fav.get("image_path"):
        return fav
    return {
        "id": fav["id"],
        "prompt": fav.get("prompt") or "",
        "negative": fav.get("negative") or "",
        "width": fav.get("width"), "height": fav.get("height"),
        "steps": fav.get("steps"),
        "seed": fav.get("seed"), "cfg": fav.get("cfg"),
        "model": fav.get("model") or "",
        "note": fav.get("golden_note") or fav.get("note") or "",
        "tags": fav.get("tags") if isinstance(fav.get("tags"), list) else [],
        "image_path": fav.get("image_path") or "",
        "favorited": fav.get("golden_at") or time.time(),
    }


def export_prompt_md(job):
    """把一条收藏写成 markdown 放进 prompts-vault（给 RAG 用）。

    为什么是 md：用户要的是"能被检索"的提示词库；rag_index 索引的就是 md。
    """
    VAULT_DIR.mkdir(parents=True, exist_ok=True)
    f = _fav_for_md(job)
    jid = f["id"]
    p = VAULT_DIR / ("%s.md" % jid)
    lines = [
        "# 出图提示词 %s" % jid,
        "",
        "- 收藏时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S",
                                    time.localtime(f.get("favorited") or time.time())),
        "- 种子 Seed：%s" % (f.get("seed") if f.get("seed") is not None else ""),
        "- 尺寸：%sx%s　步数：%s　CFG：%s" % (
            f.get("width") or "", f.get("height") or "",
            f.get("steps") or "", f.get("cfg") if f.get("cfg") is not None else ""),
        "- 模型：%s" % (f.get("model") or ""),
        "- 图片：%s" % (f.get("image_path") or str(
            Path(os.environ.get("WB_IMAGES_DIR", r"<WB_ROOT>\state\images")) / (jid + ".png"))),
    ]
    if f.get("tags"):
        lines.append("- 标签：%s" % ", ".join(str(t) for t in f["tags"]))
    if f.get("note"):
        lines.append("- 备注：%s" % f["note"])
    lines += ["", "## 正向提示词", "", (f.get("prompt") or "").strip(), ""]
    neg = (f.get("negative") or "").strip()
    if neg:
        lines += ["## 负向提示词", "", neg, ""]
    p.write_text("\n".join(lines), encoding="utf-8")
    return p


def export_favorites_json():
    """把所有收藏导出成 golden_prompts.json（用户原话里的 JSON，给 few-shot 用）。"""
    items = list_favorites(1000)
    out = []
    for j in items:
        out.append({
            "id": j["id"],
            "prompt": j.get("prompt") or "",
            "negative": j.get("negative") or "",
            "seed": j.get("seed"),
            "width": j.get("width"), "height": j.get("height"),
            "steps": j.get("steps"),
            "cfg": j.get("cfg"),
            "model": j.get("model") or "",
            "note": j.get("note") or "",
            "tags": j.get("tags") or [],
            "favorited": j.get("favorited"),
            "image": j.get("image_path") or "",
        })
    GOLDEN_JSON.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_JSON.write_text(json.dumps({"count": len(out), "items": out},
                                      ensure_ascii=False, indent=2), encoding="utf-8")
    return len(out)


# 旧名字保留，别的脚本还在调
export_golden_json = export_favorites_json
