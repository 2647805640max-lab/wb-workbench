# -*- coding: utf-8 -*-
"""对话图片落盘 + 短引用（2026-12-06 实测后新增）

为什么要有它
------------
一条带图的 user 消息里，data URL 是 99k~186k 字符。44 条消息的会话因此到 708 KB，
而每轮请求都会把整段历史回放给模型 —— 实测单轮 prefill 要 61,788 token。

而 pi 其实只要能拿到文件路径就能自己把图喂给 mmproj：同一个看图任务，
走文件路径时 input 只有 2,929 token，画面描述准确。所以 base64 完全不必进历史。

规矩
----
  · data:image/...;base64,... → 按内容 sha1 落盘 state/images/chat/<hash>.<ext>
    （同图自动去重，你连发三次同一张只存一份）
  · 消息里只留 {"type":"image_url","image_url":{"url":"/api/img/chat/<hash>.<ext>"}}
  · 手机端按相对 URL 取图（和 /api/job/<id>/image 同一套用法）
  · pi_engine 用 to_local_path() 还原成磁盘路径，以 @path 传给 pi
  · 非 data: 的（http URL、本地绝对路径）原样保留，不动

★ 安全：只回传 <16位hex>.<png|jpg|webp|gif>，其余一律 404，不做目录穿越。
"""
import base64
import hashlib
import os
import re
import urllib.parse
from pathlib import Path

from aiohttp import web

IMG_DIR = Path(r"<WB_ROOT>\state\images\chat")
REF_PREFIX = "/api/img/chat/"
_SAFE_NAME = re.compile(r"^[0-9a-f]{16}\.(png|jpg|webp|gif)$")
MAX_BYTES = 12 * 1024 * 1024          # 单图硬上限，超了不入库（原样保留 data URL）

_MIME_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _ensure():
    IMG_DIR.mkdir(parents=True, exist_ok=True)


def _url_of(part):
    """从 image_url 部件里取出 url 字符串（兼容 dict / 裸字符串两种写法）。"""
    iu = part.get("image_url")
    if isinstance(iu, dict):
        return iu.get("url") or ""
    if isinstance(iu, str):
        return iu
    return ""


def put_data_url(url):
    """data URL → 落盘并返回 /api/img/chat/<hash>.<ext>；不是 data URL 就返回 None。"""
    if not isinstance(url, str) or not url.startswith("data:"):
        return None
    try:
        head, b64 = url.split(",", 1)
        mime = head[5:].split(";")[0].strip().lower() or "image/png"
        ext = _MIME_EXT.get(mime)
        if ext is None:                     # 不认识的类型不做手术，宁可原样留着
            return None
        raw = base64.b64decode(b64, validate=False)
        if not raw or len(raw) > MAX_BYTES:
            return None
        h = hashlib.sha1(raw).hexdigest()[:16]
        _ensure()
        p = IMG_DIR / (h + ext)
        if not p.exists():
            tmp = p.with_suffix(p.suffix + ".tmp")
            tmp.write_bytes(raw)
            os.replace(tmp, p)              # 原子落盘，避免半张图
        return REF_PREFIX + p.name
    except Exception:
        return None


def normalize_content(content):
    """把 content 里的 data URL 图换成短引用；返回 (新 content, 是否改过)。"""
    if not isinstance(content, list):
        return content, False
    changed = False
    out = []
    for part in content:
        if isinstance(part, dict) and part.get("type") == "image_url":
            url = _url_of(part)
            ref = put_data_url(url)
            if ref:
                out.append({"type": "image_url", "image_url": {"url": ref}})
                changed = True
                continue
        out.append(part)
    return out, changed


def normalize_history(messages):
    """就地压缩一组消息里的图片。返回改了几条。"""
    n = 0
    for m in (messages or []):
        if not isinstance(m, dict):
            continue
        c, changed = normalize_content(m.get("content"))
        if changed:
            m["content"] = c
            n += 1
    return n


def to_local_path(ref):
    """引用 → 磁盘路径；不是我们的引用、或文件不在，返回 None。

    ★ 2026-12-06 加：不只认相对形式。WebView / 手机插件回放历史时会把
      `/api/img/chat/x.jpg` 补成 `http://127.0.0.1:8210/api/img/chat/x.jpg`
      或隧道域名下的绝对 URL。原实现只认 REF_PREFIX 开头，于是整条 URL
      漏网直发 llama-server，被判 `host is not a public address: 127.0.0.1`（400）。
      改成在任意位置找 REF_PREFIX，两种形式都还原成本地文件。
    """
    if not isinstance(ref, str):
        return None
    def _ok(p):
        p = Path(p)
        if os.path.normcase(str(p.parent)) != os.path.normcase(str(IMG_DIR)):
            return None
        if not _SAFE_NAME.match(p.name) or not p.exists():
            return None
        return str(p)

    i = ref.find(REF_PREFIX)
    if i >= 0:
        name = ref[i + len(REF_PREFIX):].split("?")[0].split("#")[0].strip("/")
        if not _SAFE_NAME.match(name):
            return None
        return _ok(IMG_DIR / name)
    # file:///D:/... 或直接丢过来的本机绝对路径：只认图库目录内的文件
    if ref.lower().startswith("file:"):
        return _ok(urllib.parse.unquote(ref[5:].lstrip("/")))
    return _ok(ref)


# ---------------------------------------------------------------- HTTP 层

async def h_get(request):
    name = request.match_info.get("name", "")
    if not _SAFE_NAME.match(name):
        raise web.HTTPNotFound()
    p = IMG_DIR / name
    if not p.exists():
        raise web.HTTPNotFound()
    ext = p.suffix.lower()
    ct = {".png": "image/png", ".jpg": "image/jpeg",
          ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "application/octet-stream")
    return web.FileResponse(p, headers={"Content-Type": ct,
                                        "Cache-Control": "public, max-age=31536000"})


def register(app):
    app.router.add_get("/api/img/chat/{name}", h_get)
