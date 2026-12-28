# -*- coding: utf-8 -*-
"""PC → 私人工作台 App 的「出件箱」（2026-12-18）。

取代 send_to_phone 的飞书通道：本地模型把文件交给这里，手机 App 的「文件」页签
通过手机壳新增的 /api/pc/outbox* 路由（smali 补丁）来列/取/存。

存储（跨进程安全：tools MCP 子进程写，wb_api 读；各条独立文件，无共享索引）：
    state/phone_outbox/<id>.json   元数据 {id,name,size,sha256,kind,mime,ts,text}
    state/phone_outbox/<id>.bin    文件原文副本（独立于源文件，源文件改了/删了不受影响）

规则：
  · 单文件 ≤ 30 MB；任一不合格 → 整批不发（老规则）。
  · jpg/jpeg/png/webp/gif 且 ≤10MB → kind="image"（App 里直接显示预览），其它 kind="file"。
  · 保留 14 天、最多 200 条；每次写入顺手清理过期（.json/.bin 一起删）。
  · id 只允许 [0-9a-f]{8,32}；文件名只放在元数据里，磁盘路径不含用户文件名（防穿越）。
"""
import hashlib
import json
import mimetypes
import os
import re
import shutil
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STORE = ROOT / "state" / "phone_outbox"
MAX_MB = 30.0
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
IMG_INLINE_MB = 10.0
KEEP_DAYS = 14
KEEP_MAX = 200
_ID_RE = re.compile(r"^[0-9a-f]{8,32}$")
CHUNK = 1024 * 1024


def _ensure():
    STORE.mkdir(parents=True, exist_ok=True)


def _atomic_write(p, data):
    tmp = p.with_name(p.name + ".tmp-%d" % os.getpid())
    tmp.write_bytes(data)
    os.replace(tmp, p)


def _meta_path(iid):
    return STORE / (iid + ".json")


def _bin_path(iid):
    return STORE / (iid + ".bin")


def _load_meta(p):
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) and _ID_RE.match(str(d.get("id") or "")) else None
    except Exception:
        return None


def _cleanup(now=None):
    """保留最近 KEEP_MAX 条 / KEEP_DAYS 天内；超出的连 .bin/.json 一起删。"""
    now = now or time.time()
    metas = []
    try:
        for p in STORE.glob("*.json"):
            m = _load_meta(p)
            if m is None:
                # 损坏的元数据（或 .tmp）→ 不删除（可能是别的进程写到一半）；只跳过
                continue
            metas.append(m)
    except Exception:
        return 0
    metas.sort(key=lambda m: float(m.get("ts") or 0), reverse=True)
    drop = []
    for i, m in enumerate(metas):
        if i >= KEEP_MAX or (now - float(m.get("ts") or 0)) > KEEP_DAYS * 86400:
            drop.append(m["id"])
    n = 0
    for iid in drop:
        for p in (_meta_path(iid), _bin_path(iid)):
            try:
                p.unlink()
                n += 1
            except FileNotFoundError:
                pass
            except Exception:
                pass
    return n


def add_files(paths, text=None):
    """把一批本机文件放进 App 出件箱。不抛异常，返回结构化 dict。

    res = {ok,total,sent:[{id,name,size,mb,kind,sha256}],failed:[{path,name,why}],
           refused,text_sent,message,channel:"app",max_mb}
    语义与旧飞书版一致：先整批校验，任一不合格整批不发；ok 只在全部成功时为 True。
    """
    res = {"ok": False, "total": 0, "sent": [], "failed": [], "text_sent": None,
           "refused": False, "message": "", "channel": "app", "max_mb": MAX_MB}
    items = [str(p) for p in (paths or []) if str(p or "").strip()]
    res["total"] = len(items)
    if not items:
        res["message"] = "没有给文件路径"
        return res

    bad = []
    for raw in items:
        p = Path(raw).expanduser()
        try:
            isf = p.is_file()
        except Exception:
            isf = False
        if not isf:
            bad.append({"path": raw, "name": p.name, "why": "不存在"})
            continue
        try:
            size = p.stat().st_size
        except Exception as e:
            bad.append({"path": raw, "name": p.name, "why": "读不到大小：%s" % e})
            continue
        if size > MAX_MB * 1048576:
            bad.append({"path": raw, "name": p.name,
                        "why": "%.1fMB 超过 %dMB 上限" % (size / 1048576.0, int(MAX_MB))})
    if bad:
        res["failed"] = bad
        res["refused"] = True
        res["message"] = "整批未发：%d 个文件不存在或超过 %dMB" % (len(bad), int(MAX_MB))
        return res

    _ensure()
    caption = str(text or "").strip()[:400]
    for raw in items:
        p = Path(raw).expanduser()
        iid = uuid.uuid4().hex[:12]
        name = p.name
        ext = p.suffix.lower()
        size = p.stat().st_size
        mb = round(size / 1048576.0, 2)
        kind = "image" if (ext in IMG_EXT and size <= IMG_INLINE_MB * 1048576) else "file"
        mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
        h = hashlib.sha256()
        try:
            tmp = _bin_path(iid).with_name(iid + ".bin.part-%d" % os.getpid())
            with open(p, "rb") as src, open(tmp, "wb") as dst:
                while True:
                    chunk = src.read(CHUNK)
                    if not chunk:
                        break
                    h.update(chunk)
                    dst.write(chunk)
            os.replace(tmp, _bin_path(iid))
            meta = {"id": iid, "name": name, "size": size, "mb": mb, "kind": kind,
                    "mime": mime, "ts": round(time.time(), 3), "text": caption,
                    "sha256": h.hexdigest()}
            _atomic_write(_meta_path(iid), json.dumps(meta, ensure_ascii=False).encode("utf-8"))
            res["sent"].append({"id": iid, "name": name, "size": size, "mb": mb,
                                "kind": kind, "sha256": meta["sha256"]})
        except Exception as e:
            for q in (_bin_path(iid), _meta_path(iid)):
                try:
                    q.unlink()
                except Exception:
                    pass
            res["failed"].append({"path": raw, "name": name, "why": str(e)[:200]})
    try:
        _cleanup()
    except Exception:
        pass
    res["text_sent"] = bool(caption) if caption else None
    res["ok"] = (len(res["sent"]) == len(items)) and not res["failed"]
    res["message"] = "已放入私人工作台「文件」：%d/%d" % (len(res["sent"]), len(items))
    return res


def listing(limit=100, since=None):
    """列出出件箱（新的在前）。只返回手机端需要的字段；不给磁盘路径。

    2026-12-18 增量：`since=<ts>`（上一轮 latest）→ 只返回 ts 比它新的条目（时间码增量对齐）。
    手机端带着本地缓存合并；`latest` 供下一轮当 since 用；`total` 用来发现服务端删过条目
    （合并后数量 != total → 手机端改拉全量）。不带 since → 原样返回全量（向后兼容）。
    """
    try:
        limit = max(1, min(int(limit or 100), 200))
    except Exception:
        limit = 100
    since_f = None
    if since not in (None, ""):
        try:
            since_f = float(since)
        except Exception:
            since_f = None
    _ensure()
    metas = []
    try:
        for p in STORE.glob("*.json"):
            m = _load_meta(p)
            if not m:
                continue
            if not _bin_path(m["id"]).is_file():
                continue
            metas.append(m)
    except Exception:
        pass
    metas.sort(key=lambda m: float(m.get("ts") or 0), reverse=True)
    latest = float(metas[0].get("ts") or 0) if metas else 0.0
    total = len(metas)
    sel = metas
    delta = since_f is not None
    if delta:
        sel = [m for m in metas if float(m.get("ts") or 0) > since_f]
    out = []
    for m in sel[:limit]:
        out.append({"id": m["id"], "name": m.get("name") or "", "size": m.get("size") or 0,
                    "kind": m.get("kind") or "file", "mime": m.get("mime") or "application/octet-stream",
                    "ts": m.get("ts") or 0, "text": m.get("text") or ""})
    return {"ok": True, "items": out, "count": len(out), "total": total, "latest": latest,
            "delta": delta, "max_mb": MAX_MB, "keep_days": KEEP_DAYS}


def resolve(iid):
    """id → (bin_path, meta) 或 None。id 不合法直接 None。"""
    iid = str(iid or "")
    if not _ID_RE.match(iid):
        return None
    p = _bin_path(iid)
    if not p.is_file():
        return None
    m = _load_meta(_meta_path(iid))
    if not m or m.get("id") != iid:
        return None
    return p, m


def delete(iid):
    if not _ID_RE.match(str(iid or "")):
        return False
    n = 0
    for p in (_meta_path(iid), _bin_path(iid)):
        try:
            p.unlink()
            n += 1
        except FileNotFoundError:
            pass
        except Exception:
            pass
    return n > 0
