# -*- coding: utf-8 -*-
"""/f 文件分享站（capability URL）与 owner 管理 API —— 2026-12-28 新增。

设计约束
--------
* 公网只读（guard 只对 GET/HEAD 的 /status、/status.json、/f/ 免 token）：
    GET  /f/{sid}            分享页（自包含 HTML）
    GET  /f/{sid}/download   流式下载（每开始一次下载计数 +1）
  sid 是唯一凭据（secrets.token_urlsafe(18) → 24 字符，不可猜），没有列表页；
  /f/ 根目录固定 404，不做任何 listing。
* owner API（仅本机或已配对设备签名；wb_public=True 的一律 403）：
    POST   /api/share                {"inbox_name","expires_hours","max_downloads"}   ← 旧形式，保留
           /api/share                {"source":"job"|"outbox","id":"<id>","expires_hours"?,"max_downloads"?}  ← 2026-12-29 vc91
    GET    /api/share/list
    DELETE /api/share/{sid}[?purge=1]
* 来源（2026-12-29）：
    inbox_name  — 旧路径：从 state/share/inbox/<name> 复制副本，索引落盘后移除原件；
    source=job  — 经 wb_api 注入的解析器（wb_api._resolve_image）找 job 原图，显示名 wb-<jid>.png；
    source=outbox — 经 phone_outbox.resolve(id) 找 (bin 路径, meta)，显示名用 meta.name 安全化。
    job/outbox 的源文件只读：只复制到 files/<sid>，绝不移动/删除。
* 存储 <wb_pcapi>/state/share/（可用环境变量 WB_SHARE_DIR 覆盖）：
    inbox/        待分享文件（owner 放进来的原件；仅旧 inbox_name 路径成功后移除原件）
    files/<sid>   分享副本
    index.json    元数据（{"version":1,"updated":ts,"items":{sid:{...}}}，原子写）

安全边界
--------
* 文件名只做展示与 Content-Disposition；磁盘上的名字永远是随机 sid，不拿用户
  文件名拼路径（杜绝路径穿越 / 保留设备名问题）。inbox_name 仍严格校验 basename。
* 每次下载先在进程内锁里校验并原子递增计数、写盘，再开始发送文件。
* 任何一项校验失败都只回 404/410/400 等人话 JSON/HTML，不泄露本机路径或异常原文。
"""
import asyncio
import hashlib
import html
import json
import math
import os
import re
import secrets
import shutil
import threading
import time
from pathlib import Path
from urllib.parse import quote

from aiohttp import web

import phone_outbox

ROOT = Path(__file__).resolve().parent
SHARE_ROOT = Path(os.environ.get("WB_SHARE_DIR") or str(ROOT / "state" / "share"))
DEFAULT_BASE = "https://example.com"

MAX_FILE_BYTES = 2 * 1024 ** 3          # 2 GiB
MAX_EXPIRES_HOURS = 720.0               # 30 天
MAX_DOWNLOADS = 1000
DEFAULT_EXPIRES_HOURS = 168.0           # 7 天
DEFAULT_MAX_DOWNLOADS = 50

GC_GRACE_SEC = 7 * 86400                # 过期/吊销后再保留 7 天给 410 与排障
ORPHAN_GRACE_SEC = 3600                 # files/ 里无主文件 / .part 残片 1 小时后清
_NAME_MAX = 160

_SID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_CTRL_RE = re.compile(r"[\x00-\x1f\x7f]")
_WIN_RESERVED = {"con", "prn", "aux", "nul",
                 "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
                 "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9"}

_LOCK = threading.RLock()
_LOG = lambda _m: None                  # register(app, log=...) 注入 wb_api.log
# vc91：解析器由 wb_api.make_app 注入（wb_share 不 import wb_api，避免循环 import）
_RESOLVE_JOB = None                     # jid -> Path|None（wb_api._resolve_image）
_RESOLVE_OUTBOX = None                  # oid -> (Path, meta)|None（phone_outbox.resolve）


class ShareError(Exception):
    def __init__(self, status, code, message):
        Exception.__init__(self, message)
        self.status = status
        self.code = code
        self.message = message


def _paths():
    inbox = SHARE_ROOT / "inbox"
    files = SHARE_ROOT / "files"
    inbox.mkdir(parents=True, exist_ok=True)
    files.mkdir(parents=True, exist_ok=True)
    return inbox, files


def _index_path():
    return SHARE_ROOT / "index.json"


def _public_base():
    return (os.environ.get("WB_PUBLIC_BASE") or DEFAULT_BASE).rstrip("/")


def _empty_index():
    return {"version": 1, "updated": 0.0, "items": {}}


def _load_index_locked():
    """读 index.json；损坏时改名留档并从空索引开始（不让状态页/下载 500）。"""
    p = _index_path()
    try:
        raw = p.read_text(encoding="utf-8")
        if not raw.strip():
            return _empty_index()
        data = json.loads(raw)
        if not isinstance(data, dict) or not isinstance(data.get("items"), dict):
            raise ValueError("index 结构不对")
        return data
    except FileNotFoundError:
        return _empty_index()
    except Exception as e:
        try:
            bad = p.with_name("index.json.corrupt-%d" % int(time.time()))
            os.replace(str(p), str(bad))
            _LOG("share index 损坏，已另存为 %s 并重建：%r" % (bad.name, e))
        except Exception:
            pass
        return _empty_index()


def _save_index_locked(idx):
    """原子写：同目录临时文件 → fsync → os.replace。"""
    p = _index_path()
    idx["updated"] = time.time()
    tmp = p.with_name("index.json.tmp-%d-%s" % (os.getpid(), secrets.token_hex(4)))
    data = json.dumps(idx, ensure_ascii=False, indent=1)
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(data)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(str(tmp), str(p))
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except Exception:
            pass


def _rm_file(path):
    try:
        if path.is_file():
            path.unlink()
    except Exception as e:
        _LOG("share 删除副本失败：%r" % e)


# ------------------------------------------------------------------ 校验/视图

def _clean_inbox_name(name):
    """inbox_name 必须是单个普通文件名：无目录、无穿越、无控制字符。"""
    if not isinstance(name, str):
        raise ShareError(400, "E_BAD_NAME", "inbox_name 必须是字符串")
    name = name.strip()
    if not name:
        raise ShareError(400, "E_BAD_NAME", "inbox_name 不能为空")
    if len(name) > _NAME_MAX:
        raise ShareError(400, "E_BAD_NAME", "inbox_name 太长（最多 %d 字符）" % _NAME_MAX)
    if _CTRL_RE.search(name):
        raise ShareError(400, "E_BAD_NAME", "inbox_name 含控制字符")
    if "/" in name or "\\" in name or ":" in name:
        raise ShareError(400, "E_BAD_NAME", "inbox_name 只能是文件名，不能带路径")
    if name in (".", "..") or ".." in name:
        raise ShareError(400, "E_BAD_NAME", "inbox_name 不能包含 ..")
    if name != os.path.basename(name):
        raise ShareError(400, "E_BAD_NAME", "inbox_name 只能是文件名，不能带路径")
    if name.endswith(".") or name.endswith(" "):
        raise ShareError(400, "E_BAD_NAME", "inbox_name 不能以点或空格结尾")
    if name.split(".", 1)[0].lower() in _WIN_RESERVED:
        raise ShareError(400, "E_BAD_NAME", "inbox_name 是 Windows 保留设备名")
    return name


def _clamp_number(v, default, lo, hi, field):
    """校验数值并夹到 [lo, hi]；返回 (float 值, 是否被夹)。"""
    if v is None:
        return default, False
    if isinstance(v, bool):
        raise ShareError(400, "E_BAD_PARAM", "%s 必须是数字" % field)
    try:
        x = float(v)
    except Exception:
        raise ShareError(400, "E_BAD_PARAM", "%s 必须是数字" % field)
    if math.isnan(x) or math.isinf(x):
        raise ShareError(400, "E_BAD_PARAM", "%s 必须是有限数字" % field)
    if x <= 0:
        raise ShareError(400, "E_BAD_PARAM", "%s 必须大于 0" % field)
    clamped = x > hi
    return (hi if clamped else x), clamped


def _entry_expired(e, now=None):
    now = time.time() if now is None else now
    try:
        return float(e.get("expires_at") or 0) <= now
    except Exception:
        return True


def _entry_exhausted(e):
    try:
        return int(e.get("downloads") or 0) >= int(e.get("max_downloads") or 0)
    except Exception:
        return True


def _entry_state(e, now=None):
    """返回 ok / gone（吊销、过期、次数用尽）。"""
    if e.get("revoked"):
        return "gone"
    if _entry_expired(e, now):
        return "gone"
    if _entry_exhausted(e):
        return "gone"
    return "ok"


def _public_view(e):
    now = time.time()
    exp = float(e.get("expires_at") or 0)
    md = int(e.get("max_downloads") or 0)
    dl = int(e.get("downloads") or 0)
    state = _entry_state(e, now)
    return {
        "id": e.get("id"), "name": e.get("name"), "size": int(e.get("size") or 0),
        "sha256": e.get("sha256"), "created": e.get("created"),
        "expires_at": exp, "expires_hours": e.get("expires_hours"),
        "max_downloads": md, "downloads": dl,
        # 已吊销/过期/用尽的条目剩余次数按 0 展示（下载入口此时已是 410）
        "remaining_downloads": max(0, md - dl) if state == "ok" else 0,
        "revoked": bool(e.get("revoked")), "revoked_at": e.get("revoked_at"),
        "expired": exp <= now, "exhausted": dl >= md,
        "state": state,
        "url": _public_base() + "/f/" + str(e.get("id") or ""),
    }


# ------------------------------------------------------------------ 惰性 GC

def _gc_locked(idx, now):
    """清理过期/吊销超过宽限期的条目与副本、files/ 下无主文件。有改动返回 True。"""
    items = idx["items"]
    changed = False
    for sid in list(items.keys()):
        e = items.get(sid) or {}
        if not isinstance(e, dict):
            items.pop(sid, None)
            changed = True
            continue
        exp = float(e.get("expires_at") or 0)
        revoked_at = float(e.get("revoked_at") or 0)
        drop = False
        if e.get("revoked"):
            drop = (revoked_at + GC_GRACE_SEC) < now if revoked_at else False
        if exp + GC_GRACE_SEC < now:
            drop = True
        if drop:
            items.pop(sid, None)
            if _SID_RE.match(sid):
                _rm_file(SHARE_ROOT / "files" / sid)
            changed = True
    try:
        fdir = SHARE_ROOT / "files"
        if fdir.is_dir():
            for f in fdir.iterdir():
                if not f.is_file():
                    continue
                if f.name in items:
                    continue
                try:
                    if (now - f.stat().st_mtime) > ORPHAN_GRACE_SEC:
                        f.unlink()
                        changed = True
                except Exception:
                    pass
    except Exception:
        pass
    return changed


def _load_and_maybe_gc_locked():
    idx = _load_index_locked()
    if _gc_locked(idx, time.time()):
        try:
            _save_index_locked(idx)
        except Exception as e:
            _LOG("share GC 写 index 失败：%r" % e)
    return idx


# ------------------------------------------------------------------ 核心操作（同步，供 to_thread 或快速调用）

_ID_RE = re.compile(r"[0-9a-f]{8,32}")          # job id 与 outbox id 同一白名单（与 wb_api._jid_ok / phone_outbox._ID_RE 一致）


def _safe_source_name(name, fallback):
    """outbox 的 meta.name → 安全显示名：去控制字符/目录/保留名，仍不安全就用 fallback（不因此拒绝分享）。"""
    s = _CTRL_RE.sub("", str(name or "")).strip()
    s = s.replace("\\", "/").rsplit("/", 1)[-1].strip()
    s = s.replace(":", "_")
    if (not s or s in (".", "..") or ".." in s or s.endswith(".") or s.endswith(" ")
            or s.split(".", 1)[0].lower() in _WIN_RESERVED):
        return fallback
    return s[:_NAME_MAX]


def _resolve_source(body, src_kind):
    """source=job|outbox → (源文件真实路径 Path, 安全显示名)；只读，不移动/不删除。

    校验：id 严格白名单（job/outbox 都是 8–32 位小写十六进制）→ 注入的解析器 →
    非符号链接、普通文件、outbox 必须落在 phone_outbox.STORE/<id>.bin；大小上限在调用处统一判。
    """
    raw_id = body.get("id")
    if not isinstance(raw_id, str):
        raise ShareError(400, "E_BAD_ID", "id 必须是字符串")
    sid = raw_id.strip()
    if _ID_RE.fullmatch(sid) is None:
        raise ShareError(400, "E_BAD_ID", "%s id 不合法（只允许 8–32 位小写十六进制）" % src_kind)
    if src_kind == "job":
        resolver = _RESOLVE_JOB
        display = "wb-%s.png" % sid
        if resolver is None:
            raise ShareError(500, "E_SHARE", "job 来源未启用（缺少解析器）")
    else:
        resolver = _RESOLVE_OUTBOX
        display = None
        if resolver is None:
            raise ShareError(500, "E_SHARE", "outbox 来源未启用（缺少解析器）")
    try:
        resolved = resolver(sid)
    except Exception as e:
        _LOG("share 解析 %s 来源失败：%r" % (src_kind, e))
        raise ShareError(500, "E_SHARE", "解析来源失败（详情见本机日志）")
    meta = None
    if src_kind == "job":
        path = resolved[0] if isinstance(resolved, (tuple, list)) and resolved else resolved
    else:
        path, meta = (resolved[0], resolved[1]) if isinstance(resolved, (tuple, list)) and len(resolved) >= 2 else (None, None)
    if path is None:
        raise ShareError(404, "E_NO_SOURCE", "没有找到这个%s" % ("生图结果" if src_kind == "job" else "出件箱文件"))
    try:
        p = Path(path)
        if p.is_symlink():
            raise ShareError(400, "E_BAD_SOURCE", "来源不能是符号链接")
        real = p.resolve(strict=True)
    except ShareError:
        raise
    except Exception:
        raise ShareError(404, "E_NO_SOURCE", "没有找到这个来源文件")
    if not real.is_file():
        raise ShareError(400, "E_BAD_SOURCE", "来源不是普通文件")
    if src_kind == "outbox":
        # 独立越界校验：即使注入的解析器被替换，outbox 也只能读 state/phone_outbox/<id>.bin
        try:
            store = phone_outbox.STORE.resolve()
            if real.parent != store or real.name != (sid + ".bin"):
                raise ShareError(400, "E_BAD_SOURCE", "outbox 路径越界")
        except ShareError:
            raise
        except Exception:
            raise ShareError(400, "E_BAD_SOURCE", "outbox 路径越界")
        display = _safe_source_name((meta or {}).get("name"), sid + ".bin")
    return real, display


def _create_share(body):
    if not isinstance(body, dict):
        raise ShareError(400, "E_BAD_JSON", "请求体必须是 JSON 对象")
    exp_h, _ = _clamp_number(body.get("expires_hours"), DEFAULT_EXPIRES_HOURS,
                             0.0, MAX_EXPIRES_HOURS, "expires_hours")
    md_f, _ = _clamp_number(body.get("max_downloads"), DEFAULT_MAX_DOWNLOADS,
                            0.0, MAX_DOWNLOADS, "max_downloads")
    md = int(md_f)
    if md < 1:
        raise ShareError(400, "E_BAD_PARAM", "max_downloads 至少为 1")
    inbox, fdir = _paths()
    raw_source = body.get("source")
    if raw_source is not None:
        # vc91：source=job|outbox —— 只读取/复制来源，绝不移动或删除源文件
        if not isinstance(raw_source, str) or raw_source.strip() not in ("job", "outbox"):
            raise ShareError(400, "E_BAD_SOURCE", "source 只能是 job 或 outbox")
        src_kind = raw_source.strip()
        ipath, name = _resolve_source(body, src_kind)
        legacy_inbox = False
    else:
        # 旧路径：{"inbox_name": ...}，完全保留（索引落盘后移除 inbox 原件）
        src_kind = "inbox"
        legacy_inbox = True
        name = _clean_inbox_name(body.get("inbox_name"))
        ipath = inbox / name
        try:
            if ipath.is_symlink():
                raise ShareError(400, "E_BAD_INBOX", "inbox 里不能是符号链接")
            if not ipath.exists():
                raise ShareError(404, "E_NO_INBOX_FILE", "inbox 里没有这个文件：%s" % name)
            if not ipath.is_file():
                raise ShareError(400, "E_BAD_INBOX", "inbox 里的同名项不是普通文件")
            # 双保险：解析后的真实路径必须仍在 inbox 里
            if ipath.resolve().parent != inbox.resolve():
                raise ShareError(400, "E_BAD_INBOX", "inbox 路径越界")
        except ShareError:
            raise
        except Exception as e:
            raise ShareError(500, "E_SHARE", "读取 inbox 文件失败：%s" % type(e).__name__)
    try:
        size = ipath.stat().st_size
    except ShareError:
        raise
    except Exception as e:
        raise ShareError(500, "E_SHARE", "读取来源文件失败：%s" % type(e).__name__)
    if size > MAX_FILE_BYTES:
        raise ShareError(413, "E_TOO_LARGE",
                         "文件超过上限 %d GiB" % (MAX_FILE_BYTES // (1024 ** 3)))

    # 1) 复制到 files/<sid>.part 同时算 sha256（不在锁内，避免大文件堵住下载计数）
    sid = secrets.token_urlsafe(18)
    while _SID_RE.match(sid) is None:
        sid = secrets.token_urlsafe(18)
    part = fdir / (sid + ".part")
    final = fdir / sid
    h = hashlib.sha256()
    try:
        with open(ipath, "rb") as src, open(part, "wb") as dst:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                h.update(chunk)
                dst.write(chunk)
            dst.flush()
            try:
                os.fsync(dst.fileno())
            except Exception:
                pass
        os.replace(str(part), str(final))
    except Exception as e:
        _rm_file(part)
        raise ShareError(500, "E_SHARE", "复制文件失败：%s" % type(e).__name__)
    digest = h.hexdigest()
    now = time.time()
    entry = {
        "id": sid, "name": name, "size": size, "sha256": digest,
        "created": now, "expires_at": now + exp_h * 3600.0,
        "expires_hours": exp_h, "max_downloads": md, "downloads": 0,
        "revoked": False, "revoked_at": None,
    }
    # 2) 原子写索引（锁内再读最新 index，避免覆盖并发写入）
    with _LOCK:
        try:
            idx = _load_index_locked()
            items = idx["items"]
            if sid in items:        # 24 字符随机 id 撞车：概率可忽略，撞了就报错让调用方重试
                raise ShareError(500, "E_SHARE", "分享 id 冲突，请重试")
            entry["id"] = sid
            items[sid] = entry
            _gc_locked(idx, now)
            _save_index_locked(idx)
        except ShareError:
            _rm_file(final)
            raise
        except Exception as e:
            _rm_file(final)
            raise ShareError(500, "E_SHARE", "写分享索引失败：%s" % type(e).__name__)
    # 3) 索引已落盘：只有旧 inbox_name 路径移走 inbox 原件；job/outbox 源文件保持原样
    if legacy_inbox:
        try:
            ipath.unlink()
        except Exception as e:
            _LOG("share：inbox 原件移除失败（不影响分享）：%r" % e)
    _LOG("share 创建 id=%s size=%d expires_h=%.2f max_downloads=%d source=%s"
         % (sid, size, exp_h, md, src_kind))
    return _public_view(entry)


def _list_shares():
    with _LOCK:
        idx = _load_and_maybe_gc_locked()
        items = list(idx["items"].values())
    items.sort(key=lambda e: float(e.get("created") or 0), reverse=True)
    return [_public_view(e) for e in items if isinstance(e, dict)]


def _revoke_share(sid, purge=False):
    if not isinstance(sid, str) or not _SID_RE.match(sid):
        raise ShareError(404, "E_NOT_FOUND", "没有这个分享")
    with _LOCK:
        idx = _load_index_locked()
        items = idx["items"]
        e = items.get(sid)
        if not isinstance(e, dict):
            raise ShareError(404, "E_NOT_FOUND", "没有这个分享")
        if purge:
            items.pop(sid, None)
        else:
            e["revoked"] = True
            if not e.get("revoked_at"):
                e["revoked_at"] = time.time()
        _rm_file(SHARE_ROOT / "files" / sid)
        _save_index_locked(idx)
    _LOG("share %s id=%s" % ("purge" if purge else "revoke", sid))
    return {"id": sid, "revoked": True, "purged": bool(purge)}


def _lookup(sid):
    """返回 (state, entry副本)；state ∈ missing / gone / ok。"""
    if not isinstance(sid, str) or not _SID_RE.match(sid):
        return "missing", None
    with _LOCK:
        idx = _load_index_locked()
        e = idx["items"].get(sid)
        if not isinstance(e, dict):
            return "missing", None
        st = _entry_state(e)
        if st == "ok" and not (SHARE_ROOT / "files" / sid).is_file():
            st = "gone"
        return st, dict(e)


def _prepare_download(sid, count):
    """校验并（count=True 时）原子递增下载计数。返回 (state, entry, path)。"""
    if not isinstance(sid, str) or not _SID_RE.match(sid):
        return "missing", None, None
    with _LOCK:
        idx = _load_index_locked()
        e = idx["items"].get(sid)
        if not isinstance(e, dict):
            return "missing", None, None
        st = _entry_state(e)
        path = SHARE_ROOT / "files" / sid
        if st == "ok" and not path.is_file():
            st = "gone"
        if st != "ok":
            return st, dict(e), None
        if count:
            try:
                e["downloads"] = int(e.get("downloads") or 0) + 1
            except Exception:
                e["downloads"] = 1
            e["last_download_at"] = time.time()
            _save_index_locked(idx)      # 先落盘再发送；发送失败也不回滚
        return "ok", dict(e), path


# ------------------------------------------------------------------ 响应头/格式化

# 分享页 / 下载 / API 一律 no-store，严禁加 public/max-age 或任何可被 CDN 缓存的头：
#   * 下载会原子消耗 downloads 计数，并受 max_downloads / expires_at / revoked 约束；
#   * 分享页展示的是「剩余次数/是否已失效」实时状态；
#   * 若边缘/浏览器缓存了 200 页面或 200 下载体，吊销（DELETE）与次数用尽（410）
#     都会被旧缓存绕过 —— 一次缓存命中就少记一次下载，吊销后还能继续拿到文件。
# 将来若要缓存，必须是显式 cacheable 的「无吊销、无次数限制」模式，或改成 R2
# 签名 URL（签名自带到期，下载不再由本 API 计数）。
def _no_store(extra=None):
    h = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
         "Referrer-Policy": "no-referrer"}
    if extra:
        h.update(extra)
    return h


_HTML_CSP = ("default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
             "form-action 'none'")


def _safe_display_name(name):
    """展示/响应头用：去掉控制字符（含 CR/LF），限长。"""
    s = str(name or "")
    s = _CTRL_RE.sub("", s)
    return s[:400]


def _content_disposition(name):
    """attachment + RFC 5987 filename*（UTF-8），ASCII 回退用下划线代替非 ASCII。"""
    s = _safe_display_name(name)
    fallback = "".join(ch if (32 <= ord(ch) < 127 and ch not in '"\\;') else "_"
                       for ch in s) or "download"
    return "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (fallback, quote(s, safe=""))


def _fmt_size(n):
    try:
        n = float(n)
    except Exception:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return ("%d %s" % (n, unit)) if unit == "B" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "—"


def _fmt_ts(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except Exception:
        return "—"


def _fmt_left(sec):
    try:
        sec = int(sec)
    except Exception:
        return "—"
    if sec <= 0:
        return "已过期"
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return "%d 天 %d 小时" % (d, h)
    if h:
        return "%d 小时 %d 分" % (h, m)
    return "%d 分 %d 秒" % (m, rem % 60)


# ------------------------------------------------------------------ HTML

_SHARE_CSS = """
:root{color-scheme:dark}
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:#0b1020;color:#e6ecf7;
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  -webkit-text-size-adjust:100%}
.wrap{max-width:560px;margin:0 auto;padding:28px 16px 40px}
.card{background:#121a2e;border:1px solid #23304d;border-radius:16px;padding:22px 20px;
  box-shadow:0 10px 30px rgba(0,0,0,.35)}
.brand{display:flex;align-items:center;gap:10px;font-size:13px;color:#8ea0c0;letter-spacing:.06em;
  text-transform:uppercase;margin-bottom:14px}
.dot{width:8px;height:8px;border-radius:50%;background:#4ade80;box-shadow:0 0 10px #4ade80}
h1{font-size:22px;line-height:1.35;margin:0 0 8px;word-break:break-all}
.sub{color:#8ea0c0;font-size:13px;margin-bottom:18px}
.row{display:flex;justify-content:space-between;gap:14px;padding:11px 0;border-top:1px solid #1d2942;
  font-size:14px}
.row .k{color:#8ea0c0;flex:none}
.row .v{text-align:right;word-break:break-all}
.mono{font-family:ui-monospace,SFMono-Regular,Consolas,"Liberation Mono",monospace}
.btn{display:block;text-align:center;text-decoration:none;background:#3b82f6;color:#fff;font-weight:600;
  font-size:16px;padding:14px 18px;border-radius:12px;margin-top:20px;transition:background .15s}
.btn:hover{background:#2f6fe0}
.tip{margin-top:14px;color:#8ea0c0;font-size:12px;line-height:1.6}
.warn{color:#fbbf24}
.bad{color:#f87171}
.err h1{color:#f87171}
.err .brand .dot{background:#f87171;box-shadow:0 0 10px #f87171}
@media (max-width:360px){.wrap{padding:18px 10px 30px}.card{padding:18px 14px}}
"""


def _page_shell(title, body, extra_class=""):
    return (
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">\n"
        "<meta name=\"robots\" content=\"noindex, nofollow\">\n"
        "<meta name=\"color-scheme\" content=\"dark\">\n"
        "<title>%s</title>\n<style>%s</style>\n</head>\n"
        "<body><main class=\"wrap %s\">\n%s\n</main></body>\n</html>\n"
        % (html.escape(title), _SHARE_CSS, extra_class, body)
    )


def _render_share_page(e, now):
    sid = str(e.get("id") or "")
    name = _safe_display_name(e.get("name"))
    size = int(e.get("size") or 0)
    sha12 = str(e.get("sha256") or "")[:12]
    exp = float(e.get("expires_at") or 0)
    md = int(e.get("max_downloads") or 0)
    dl = int(e.get("downloads") or 0)
    left = max(0, md - dl)
    rows = [
        ("文件大小", html.escape(_fmt_size(size))),
        ("SHA-256", "<span class=\"mono\" title=\"%s\">%s…</span>"
         % (html.escape(str(e.get("sha256") or "")), html.escape(sha12))),
        ("创建时间", html.escape(_fmt_ts(e.get("created")))),
        ("到期时间", html.escape(_fmt_ts(exp))),
        ("剩余有效期", html.escape(_fmt_left(exp - now))),
        ("剩余下载次数", html.escape("%d / %d 次" % (left, md))),
    ]
    body = [
        "<section class=\"card\">",
        "<div class=\"brand\"><span class=\"dot\"></span><span>文件分享 · example.com</span></div>",
        "<h1>%s</h1>" % html.escape(name),
        "<div class=\"sub\">通过分享链接直接下载；链接本身就是访问凭据。</div>",
    ]
    for k, v in rows:
        body.append("<div class=\"row\"><span class=\"k\">%s</span><span class=\"v\">%s</span></div>" % (k, v))
    body.append("<a class=\"btn\" href=\"/f/%s/download\" rel=\"noreferrer\">下载文件</a>" % html.escape(sid))
    body.append("<div class=\"tip\">下载会消耗 1 次剩余次数（本次下载后剩 %d 次）。"
                "链接到期或次数用完后自动失效，请勿转发给不信任的人。</div>" % max(0, left - 1))
    body.append("</section>")
    return _page_shell("%s · 文件分享" % name, "\n".join(body))


def _render_error_page(status, title, message):
    body = (
        "<section class=\"card err\">"
        "<div class=\"brand\"><span class=\"dot\"></span><span>文件分享 · example.com</span></div>"
        "<h1>%s</h1><div class=\"sub\">%s</div>"
        "<div class=\"tip\">如果这是别人发给你的链接，请联系分享者重新生成。</div>"
        "</section>" % (html.escape(title), html.escape(message))
    )
    return _page_shell("%s · 文件分享" % title, body)


def _html_resp(text, status=200, extra_headers=None):
    h = _no_store({"Content-Security-Policy": _HTML_CSP})
    if extra_headers:
        h.update(extra_headers)
    return web.Response(text=text, status=status, content_type="text/html",
                        charset="utf-8", headers=h)


def _json_err(status, code, message):
    return web.json_response({"ok": False, "error": code, "message": message},
                             status=status, headers=_no_store())


def _owner_denied(request):
    """owner API 守门：guard 之后的 wb_public 必须严格是 False。"""
    if request.get("wb_public") is not False:
        return _json_err(403, "E_FORBIDDEN",
                         "分享管理仅限本机或已配对设备（owner）；公网只读身份不可用")
    return None


# ------------------------------------------------------------------ handlers

async def h_share_create(request):
    denied = _owner_denied(request)
    if denied is not None:
        return denied
    try:
        body = await request.json()
    except Exception:
        return _json_err(400, "E_BAD_JSON", "请求体必须是 JSON")
    try:
        view = await asyncio.to_thread(_create_share, body)
    except ShareError as e:
        return _json_err(e.status, e.code, e.message)
    except Exception as e:
        _LOG("share 创建异常：%r" % e)
        return _json_err(500, "E_SHARE", "创建分享失败（详情见本机日志）")
    return web.json_response({"ok": True, **view}, headers=_no_store())


async def h_share_list(request):
    denied = _owner_denied(request)
    if denied is not None:
        return denied
    try:
        items = await asyncio.to_thread(_list_shares)
    except Exception as e:
        _LOG("share 列表异常：%r" % e)
        return _json_err(500, "E_SHARE", "读取分享列表失败（详情见本机日志）")
    return web.json_response({"ok": True, "count": len(items), "items": items},
                             headers=_no_store())


async def h_share_revoke(request):
    denied = _owner_denied(request)
    if denied is not None:
        return denied
    sid = request.match_info.get("sid") or ""
    purge = str(request.query.get("purge") or "").strip().lower() in ("1", "true", "yes")
    try:
        res = await asyncio.to_thread(_revoke_share, sid, purge)
    except ShareError as e:
        return _json_err(e.status, e.code, e.message)
    except Exception as e:
        _LOG("share 吊销异常：%r" % e)
        return _json_err(500, "E_SHARE", "吊销失败（详情见本机日志）")
    return web.json_response({"ok": True, **res}, headers=_no_store())


async def h_share_page(request):
    sid = request.match_info.get("sid") or ""
    state, e = await asyncio.to_thread(_lookup, sid)
    if state == "missing":
        return _html_resp(_render_error_page(404, "分享不存在", "没有找到这个分享链接。"), status=404)
    if state == "gone":
        reason = "链接已被分享者撤销。" if e.get("revoked") else (
            "链接已过期。" if _entry_expired(e) else "下载次数已用完。")
        return _html_resp(_render_error_page(410, "分享已失效", reason), status=410)
    return _html_resp(_render_share_page(e, time.time()))


async def h_share_download(request):
    sid = request.match_info.get("sid") or ""
    is_head = request.method == "HEAD"
    state, e, path = await asyncio.to_thread(_prepare_download, sid, not is_head)
    if state == "missing":
        return _json_err(404, "E_NOT_FOUND", "没有这个分享")
    if state == "gone":
        return _json_err(410, "E_GONE", "分享已失效（过期、已撤销或下载次数已用完）")
    name = _safe_display_name(e.get("name"))
    headers = _no_store({
        "Content-Disposition": _content_disposition(name),
        "Content-Length": str(int(e.get("size") or 0)),
        "Content-Type": "application/octet-stream",
        "Accept-Ranges": "bytes",
    })
    if is_head:
        resp = web.StreamResponse(status=200, reason="OK", headers=headers)
        await resp.prepare(request)
        return resp
    try:
        resp = web.FileResponse(path, headers=headers, status=200)
        return resp
    except Exception as e2:
        _LOG("share 下载响应构造失败：%r" % e2)
        return _json_err(500, "E_SHARE", "下载失败（详情见本机日志）")


async def h_share_root(request):
    """GET /f/ 根目录：绝不 listing。"""
    return _html_resp(_render_error_page(404, "分享不存在", "没有找到这个分享链接。"), status=404)


def register(app, log=None, resolve_job=None, resolve_outbox=None):
    """在 wb_api.make_app() 的兜底路由之前调用。

    vc91：resolve_job / resolve_outbox 由 wb_api 注入（wb_api._resolve_image / phone_outbox.resolve），
    wb_share 不 import wb_api，避免循环 import；两者都可以为 None（对应 source 返回 E_SHARE）。
    """
    global _LOG, _RESOLVE_JOB, _RESOLVE_OUTBOX
    if log is not None:
        _LOG = log
    if resolve_job is not None:
        _RESOLVE_JOB = resolve_job
    if resolve_outbox is not None:
        _RESOLVE_OUTBOX = resolve_outbox
    try:
        _paths()
    except Exception as e:
        _LOG("share 存储目录创建失败：%r" % e)
    app.router.add_post("/api/share", h_share_create)
    app.router.add_get("/api/share/list", h_share_list)
    app.router.add_delete("/api/share/{sid}", h_share_revoke)
    # 更具体的 /download 先注册；aiohttp 按段数匹配，两条路径不冲突
    app.router.add_get("/f/{sid}/download", h_share_download)
    app.router.add_get("/f/{sid}", h_share_page)
    app.router.add_get("/f/", h_share_root)
    return True
