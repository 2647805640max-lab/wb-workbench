# -*- coding: utf-8 -*-
"""会话持久化：把对话历史存在 PC 上，手机只做显示端。

为什么存 PC 而不是手机（2026-12-01 决定）：
  · 手机端原来 chat 是内存变量，一重开就全丢（用户实测反馈）。
  · 手机沙箱 Vault 只允许 .md/.markdown/.txt，存结构化对话很别扭；
    PC 侧直接写 JSON 干净。
  · 换手机/重装 App 历史不丢。
  · 以后做 RAG / 复盘时，PC 上这份历史可以直接被检索。

存储布局（<WB_ROOT>\state\sessions\）：
  index.json         [{id,title,created,updated,count}]  ← 列表用，避免读全部文件
  <id>.json          {id,title,created,updated,messages:[{role,content,ts,meta}]}

接口：
  GET    /api/sessions                列表（新→旧）
  POST   /api/sessions                新建 → {id}
  GET    /api/sessions/last           最近一个有消息的会话（含 messages）
  GET    /api/sessions/{sid}          单个会话（含 messages）
  POST   /api/sessions/{sid}/messages 追加一条 {role,content}
  PATCH  /api/sessions/{sid}          改标题 {title}
  DELETE /api/sessions/{sid}          删除
"""
import hashlib
import json
import os
import re
import time
import uuid
from pathlib import Path

from aiohttp import web

import imgstore

DIR = Path(r"<WB_ROOT>\state\sessions")
INDEX = DIR / "index.json"
MAX_MSGS = 400          # 单会话最多保留的消息条数（超出丢最早的，防文件无限长）
MAX_SESSIONS = 200      # 最多保留的会话数


def _ensure():
    DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- 原子写（审计 P2-10）
# 为什么：手机端多标签/断线重连会并发 append；原来的 write_text 是「清空再写」，
# 写到一半进程被重启就会留半截 JSON —— 会话列表直接空掉（解析失败返回 []）。
# 现在一律 tmp + os.replace（原子替换），并加一把进程内锁串行化同一进程的写入。
import os as _os
import threading as _threading
_WRITE_LOCK = _threading.Lock()


def _atomic_write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with _WRITE_LOCK:
        tmp.write_text(text, encoding="utf-8")
        _os.replace(str(tmp), str(path))


def _read_index():
    _ensure()
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except Exception:
        return []


def _write_index(items):
    _ensure()
    _atomic_write(INDEX, json.dumps(items, ensure_ascii=False, indent=2))


def _safe_sid(sid):
    return re.sub(r"[^A-Za-z0-9_-]", "", str(sid or ""))[:64]


def _path(sid):
    return DIR / ("%s.json" % sid)


def load(sid):
    sid = _safe_sid(sid)
    if not sid:
        return None
    try:
        return json.loads(_path(sid).read_text(encoding="utf-8"))
    except Exception:
        return None


def save(sess, touch=True, index=True):
    """写会话文件并更新 index。

    touch=False：不改 updated（清未读不该把会话顶到时间线最前 — OA-01）。
    index=False：只写会话文件，不重写整张 index（批量操作最后统一写一次）。
    """
    _ensure()
    sid = _safe_sid(sess.get("id"))
    if not sid:
        return None
    sess["id"] = sid
    msgs = sess.get("messages") or []
    if len(msgs) > MAX_MSGS:
        sess["messages"] = msgs[-MAX_MSGS:]
    sess["count"] = len(sess["messages"])
    if touch:
        sess["updated"] = time.time()
    # ★ 2026-12-06：写盘前把 base64 图换成短引用（imgstore）。
    #   原来一条图消息 99k~186k 字符，会话涨到 708 KB，每轮回放都在烧 prefill。
    #   压缩失败不影响保存（imgstore 内部吞异常，认不出的类型原样保留）。
    try:
        imgstore.normalize_history(sess["messages"])
    except Exception:
        pass
    _atomic_write(_path(sid), json.dumps(sess, ensure_ascii=False, indent=2))

    if index:
        idx = [x for x in _read_index() if x.get("id") != sid]
        item = {"id": sid,
                "title": sess.get("title") or "未命名",
                "created": sess.get("created") or sess["updated"],
                "updated": sess["updated"],
                "count": sess["count"]}
        # ★ 2026-12-06 加固：未读标记跟着会话走（index 里也要有，列表才画红点）
        # ★ 2026-12-09：全文留在会话文件里，**index 只放元数据**。
        #   以前 index 里塞整个 unread dict；一旦存全文，index 会被几十万字撑爆
        #   （每次 save 都要重写整张表）。
        if sess.get("unread"):
            _u = dict(sess["unread"])
            _full = _u.pop("text", "") or ""
            _u["has_text"] = bool(_full)
            _u["text_chars"] = len(_full)
            item["unread"] = _u
        idx.insert(0, item)
        idx.sort(key=lambda x: x.get("updated") or 0, reverse=True)
        _write_index(idx[:MAX_SESSIONS])
    # 2026-12-21：会话历史在 NVMe SSD 上再留一份（Strata 的模型 KV 由引擎 RAM 管理，不能伪造落盘）
    try:
        import history_ssd
        history_ssd.mirror(sess)
    except Exception:
        pass
    return sess


def mark_unread(sid, info=None):
    """任务在没有任何客户端连着的时候收尾 → 给会话挂未读标记。

    为什么需要在 PC 侧标（2026-12-06 实测事故）：手机 21:11 断连，任务
    21:13 后台跑完并落库，但手机端只在页面里收 SSE，回来时不知道已经
    有结果，界面停在断点，看起来像"断了"。PC 记一笔，手机一打开列表
    就看见红点，点进去 ack 清掉。
    """
    sid = _safe_sid(sid)
    if not sid:
        return False
    sess = load(sid)
    if sess is None:
        return False
    info = info or {}
    txt = str(info.get("text") or "")
    sess["unread"] = {
        "at": time.time(),
        "status": info.get("status") or "done",
        "chars": int(info.get("chars") if info.get("chars") is not None else len(txt)),
        "seconds": info.get("seconds"),
        "preview": txt.replace("\n", " ")[:120],
        # ★ 2026-12-09：正文全文（截断 20000 字）。原来只有 120 字预览，
        #   手机重连后拿不到完整结果，只能显示个开头 —— 这才是"接收不到回复"的根。
        "text": txt[:20000],
    }
    save(sess)
    return True


def list_unread(limit=20, max_chars=20000):
    """所有挂着未读的会话，**含完整正文** —— 手机重连时一次取回。

    2026-12-09：前端轮询一多，逐个 load 会话太碎；这里一次给全。
    老数据没存 text 的，从会话最后一条 assistant 消息补出来。
    """
    out = []
    for it in _read_index():
        if not it.get("unread"):
            continue
        sid = it.get("id")
        s = load(sid) or {}
        u = dict(s.get("unread") or it.get("unread") or {})
        txt = str(u.get("text") or "")
        if not txt:
            for m in reversed(s.get("messages") or []):
                if m.get("role") == "assistant":
                    txt = str(m.get("content") or "")
                    break
        u["text"] = txt[:max_chars]
        u["session_id"] = sid
        u["title"] = it.get("title")
        out.append(u)
        if len(out) >= limit:
            break
    return out


def clear_unread(sid):
    """手机看到结果后 ack：把未读标记清掉（会话文件 + index 一起清）。

    2026-12-30 修复：会话文件缺失的幽灵 index 条目（测试遗留，如 diag-img/dsh-*-probe）
    只在 index 里挂着 unread，旧实现 load() is None 直接 return False → 永远点不掉。
    现在无论文件是否存在，都从 index 摘掉该 sid 的 unread；返回是否清到东西。
    """
    sid = _safe_sid(sid)
    if not sid:
        return False
    had = False
    sess = load(sid)
    if sess is not None:
        had = sess.pop("unread", None) is not None
        if had:
            # 只清未读：不改 updated、不重写整张 index（下面统一改 index 一次）
            save(sess, touch=False, index=False)
    idx = _read_index()
    dirty = False
    for it in idx:
        if it.get("id") == sid and it.get("unread"):
            it.pop("unread", None)
            dirty = True
            had = True
    if dirty:
        _write_index(idx)
    return had


def unread_count():
    """有多少个会话挂着未读（手机底部/顶部红点用）。"""
    return sum(1 for x in _read_index() if x.get("unread"))


def unread_sids(max_items=500):
    """全部未读会话的 session_id（轻量：只读 index，新→旧），最多 max_items 个。

    2026-12-29 审计 C：count 要真实总数，但正文很长；sids 给前端做「全部已读/逐条已读」，
    以及判断某个 sid 是否仍未读。不读会话文件，不返回正文。
    """
    out = []
    for it in _read_index():
        if it.get("unread"):
            sid = it.get("id")
            if sid:
                out.append(sid)
                if len(out) >= max_items:
                    break
    return out


def clear_all_unread():
    """清掉**所有**未读（不是前 20 条）。返回实际清掉的会话数。

    2026-12-29 审计 C：旧实现只清 list_unread() 默认 limit=20 的前 20 条，剩下的一直挂着。
    """
    idx = _read_index()
    cleared = 0
    dirty = False
    for it in idx:
        if not it.get("unread"):
            continue
        dirty = True
        cleared += 1
        it.pop("unread", None)
        sid = it.get("id")
        try:
            sess = load(sid)
            if sess is not None and sess.pop("unread", None) is not None:
                # 批量：每个会话文件只落盘，不逐条重写 index、不改 updated（OA-01）
                save(sess, touch=False, index=False)
        except Exception:
            pass
    if dirty:
        _write_index(idx)
    return cleared


def unread_bundle(clear=False, sid="", ver=""):
    """未读统一响应体（2026-12-29 审计 C）：/api/agent/unread 与 /api/sessions/unread 共用。

    - count     : 真实未读总数（不再被 limit=20 截断）；
    - unread    : 前 20 条全文（list_unread 的默认 limit）；
    - hasMore   : total > len(unread)；
    - sids      : 全部未读 session_id（轻量，最多 500 个）；
    - ver       : 覆盖 {count, unread, sids} 的 16 位 sha1 前缀；命中 ver 且非 clear → 回 notModified；
    - clear=True 且无 sid : 清**全部**未读，返回 cleared=实际清掉数（此时 count=0 / unread=[]）；
    - clear=True 且带 sid : 只清该会话，返回 cleared=0|1 与剩余未读快照。
    """
    clear = bool(clear)
    sid = str(sid or "").strip()
    cleared = None
    if clear:
        if sid:
            try:
                cleared = 1 if clear_unread(sid) else 0
            except Exception:
                cleared = 0
        else:
            cleared = clear_all_unread()
    try:
        total = unread_count()
    except Exception:
        total = 0
    items = list_unread(limit=20) if total else []
    if total < len(items):          # 并发下 index 刚变：count 至少不小于本次返回条数
        total = len(items)
    sids = unread_sids(500)
    has_more = total > len(items)
    body = {"count": total, "unread": items, "sids": sids}
    _ver = ""
    try:
        _ver = hashlib.sha1(json.dumps(body, sort_keys=True, ensure_ascii=False,
                                       default=str).encode("utf-8")).hexdigest()[:16]
    except Exception:
        pass
    if _ver and not clear and ver and str(ver) == _ver:
        # 2026-12-29 审计 C：notModified 也带 count/hasMore/ver（轻量，不带 unread/sids）
        return {"ok": True, "notModified": True, "ver": _ver, "count": total, "hasMore": has_more}
    out = {"ok": True, "count": total, "unread": items, "hasMore": has_more, "sids": sids}
    if _ver:
        out["ver"] = _ver
    if clear:
        out["cleared"] = int(cleared or 0)
    return out


def create(title=""):
    now = time.time()
    sess = {"id": uuid.uuid4().hex[:12],
            "title": title or "新对话",
            "created": now,
            "updated": now,
            "messages": [],
            "count": 0}
    return save(sess)


def append(sid, role, content, meta=None):
    """追加一条消息。会话不存在就**按给定 id 新建**（不要随机换 id）。

    ★ 2026-12-06 外部审计：原来 `load(sid) or create()` —— 手机给的 sid 在
    盘上不存在时（被删/换机/首次落库），会新建一个**随机 id** 的会话，
    调用方以为写进了 sid，实际写进了别处：重开界面看不到这条回答。
    """
    sess = load(sid)
    if sess is None:
        if sid and _safe_sid(sid):
            now = time.time()
            sess = {"id": _safe_sid(sid), "title": "新对话",
                    "created": now, "updated": now, "messages": [], "count": 0}
        else:
            sess = create()
    msg = {"role": role, "content": content, "ts": time.time()}
    if meta:
        msg["meta"] = meta
    sess["messages"].append(msg)
    # 首条用户消息自动当标题
    if role == "user" and (sess.get("title") in (None, "", "新对话")):
        txt = content if isinstance(content, str) else ""
        sess["title"] = (txt.strip().replace("\n", " ")[:24] or "新对话")
    save(sess)
    return sess, msg


def delete(sid):
    sid = _safe_sid(sid)
    try:
        _path(sid).unlink()
    except Exception:
        pass
    # 会话的 SSD 历史镜像同步删除；接力摘要（该会话 -r*.md/.json）也清掉，避免删后还从接力库召回。
    try:
        import history_ssd
        history_ssd.remove(sid)
    except Exception:
        pass
    try:
        import handoff_store
        hpat = handoff_store._safe(sid) + "-r*"
        removed = 0
        for hp in handoff_store.DIR.glob(hpat):
            try:
                if hp.is_file():
                    hp.unlink()
                    removed += 1
            except Exception:
                pass
        if removed:
            try:
                handoff_store._rebuild()
            except Exception:
                pass
    except Exception:
        pass
    _write_index([x for x in _read_index() if x.get("id") != sid])
    return True


# ---------------------------------------------------------------- HTTP 层

async def h_list(request):
    return web.json_response({"ok": True, "sessions": _read_index()})


async def h_create(request):
    try:
        body = await request.json()
    except Exception:
        body = {}
    sess = create((body or {}).get("title") or "")
    return web.json_response({"ok": True, "session": {
        "id": sess["id"], "title": sess["title"], "messages": sess["messages"]}})


async def h_last(request):
    idx = _read_index()
    for it in idx:
        s = load(it["id"])
        if s and s.get("messages"):
            return web.json_response({"ok": True, "session": s})
    return web.json_response({"ok": True, "session": None})


async def h_unread(request):
    """所有挂着未读的会话，**含完整正文**（手机重连一次性取回）。

    2026-12-09：手机断线后界面收不到回复，本质是"结果在 PC 上、前端不去取"。
    这里给一条确定性的接口：连上就调一次，把上次跑完的全文全拿到。

    2026-12-29 审计 C（与 wb_api.h_agent_unread 同一套 unread_bundle）：
      count=真实未读总数；unread=前 20 条全文；hasMore/sids/ver；
      ?clear=1 清全部未读（cleared=清掉数）；?clear=1&sid=<id> 只清该会话；notModified 仍带 count/hasMore/ver。
    """
    q = request.query
    clear = (q.get("clear") or "").lower() in ("1", "true", "yes")
    sid = (q.get("sid") or "").strip()
    ver = q.get("ver") or ""
    try:
        payload = unread_bundle(clear=clear, sid=sid, ver=ver)
    except Exception:
        return web.json_response({"ok": False, "error": "E_INTERNAL"}, status=500)
    return web.json_response(payload)


async def h_get(request):
    sid = request.match_info["sid"]
    s = load(sid)
    if not s:
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
    return web.json_response({"ok": True, "session": s})


async def h_append(request):
    sid = request.match_info["sid"]
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    role = body.get("role") or "user"
    content = body.get("content")
    if content is None:
        return web.json_response({"ok": False, "error": "E_INPUT"}, status=400)
    sess, _ = append(sid, role, content, body.get("meta"))
    return web.json_response({"ok": True, "count": sess["count"]})


async def h_rename(request):
    sid = request.match_info["sid"]
    s = load(sid)
    if not s:
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
    try:
        body = await request.json()
    except Exception:
        body = {}
    s["title"] = (body.get("title") or s.get("title") or "未命名")[:60]
    save(s)
    return web.json_response({"ok": True})


async def h_delete(request):
    delete(request.match_info["sid"])
    return web.json_response({"ok": True})


async def h_read(request):
    """手机看过结果后 ack：清掉未读标记（不清也能用，只是红点不灭）。"""
    sid = request.match_info["sid"]
    had = clear_unread(sid)
    return web.json_response({"ok": True, "cleared": bool(had)})


def register(app):
    app.router.add_get("/api/sessions", h_list)
    app.router.add_post("/api/sessions", h_create)
    app.router.add_get("/api/sessions/last", h_last)
    # ★ 必须排在 /api/sessions/{sid} 之前，否则会被当成 sid="unread"
    app.router.add_get("/api/sessions/unread", h_unread)
    app.router.add_get("/api/sessions/{sid}", h_get)
    app.router.add_post("/api/sessions/{sid}/messages", h_append)
    app.router.add_post("/api/sessions/{sid}/read", h_read)
    app.router.add_patch("/api/sessions/{sid}", h_rename)
    app.router.add_delete("/api/sessions/{sid}", h_delete)
