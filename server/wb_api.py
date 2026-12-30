#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""工作台远程 API（PC 侧）

手机上的「私人工作台」App 通过 HTTP 调用本机 PC 上的模型：
  POST /api/chat   → 转发到 llama-server（OpenAI 兼容）
  POST /api/image  → 提交到 ComfyUI（MOSS-Image），异步出图
  GET  /api/job/<id>          → 查进度
  GET  /api/job/<id>/image    → 取 PNG

设计约束（都来自实测，不靠想象）：
  - ComfyUI 只监听 127.0.0.1，本服务只做转发，绝不碰 ComfyUI 的 --listen。
  - 所有接口带令牌鉴权（X-WB-Token 或 Authorization: Bearer）。
  - 带 CORS，因为手机的 WebView（http://127.0.0.1:8791）是跨域调用。
  - 出图串行（max_concurrent=1）：8GB 显存不允许两个任务并行。
  - Windows 控制台默认 GBK，日志一律 UTF-8 且 stdout 强制 UTF-8。

启动：python wb_api.py
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path

import aiohttp
import sessions as sessions_store
import imgstore
import agent as agent_runner
import model_profile
import caps as caps_mod
import mdplain
import phone_outbox
import estop
import device_auth
import wb_share
import wb_status_page
import wb_e2e
import media_gen
import gpu_arbiter
from aiohttp import web

for _s in ("stdout", "stderr"):
    try:
        getattr(sys, _s).reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = Path(__file__).resolve().parent
CFG_PATH = ROOT / "config.json"
VERSION = "1.1.0"          # 2026-12-08：审计修复批次（P0-2/3/4、P1-5/6/7/8、P2-10/11/12）
LOG_MAX = 5 * 1024 * 1024
LOG_KEEP = 5
_log_fh = None
_log_size = 0


# ---------------------------------------------------------------- 日志

def _open_log():
    global _log_fh, _log_size
    if _log_fh is None:
        d = ROOT / "logs"
        d.mkdir(parents=True, exist_ok=True)
        p = d / "wb_api.log"
        _log_size = p.stat().st_size if p.exists() else 0
        _log_fh = open(p, "a", encoding="utf-8")
    return _log_fh


def _rotate_log():
    global _log_fh, _log_size
    if _log_fh is None:
        return
    try:
        _log_fh.close()
    except Exception:
        pass
    d = ROOT / "logs"
    for i in range(LOG_KEEP - 1, 0, -1):
        src = d / ("wb_api.log.%d" % i)
        dst = d / ("wb_api.log.%d" % (i + 1))
        if src.exists():
            try:
                if dst.exists():
                    dst.unlink()
                src.replace(dst)
            except Exception:
                pass
    p = d / "wb_api.log"
    if p.exists():
        try:
            p.replace(d / "wb_api.log.1")
        except Exception:
            pass
    _log_fh = None
    _log_size = 0


def log(msg):
    global _log_size
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        fh = _open_log()
        fh.write(line + "\n")
        fh.flush()
        _log_size += len(line.encode("utf-8"))
        if _log_size > LOG_MAX:
            _rotate_log()
    except Exception:
        pass


# ---------------------------------------------------------------- 结构化性能日志（2026-12-30 加）
# 目的：手机端体感慢的「基准采集面」。只追加写，不 print、不影响主流程、失败静默。
# 落 logs/perf-YYYYMMDD.jsonl，每行一个 JSON：{"ts","ev",...}。
# 采集点：switch（谁触发/耗时）、stream_done / stream_abort（SSE 首字/分片/断开）、
#         slots_fail（/slots 探活超时聚合）、idle_switchback、agent_done、image_enqueue。
_perf_state = {"fh": None, "day": ""}


def perf(ev, **kv):
    try:
        day = time.strftime("%Y%m%d")
        if _perf_state["day"] != day or _perf_state["fh"] is None:
            try:
                if _perf_state["fh"] is not None:
                    _perf_state["fh"].close()
            except Exception:
                pass
            d = ROOT / "logs"
            d.mkdir(parents=True, exist_ok=True)
            _perf_state["fh"] = open(d / ("perf-%s.jsonl" % day), "a", encoding="utf-8")
            _perf_state["day"] = day
        rec = {"ts": time.strftime("%Y-%m-%d %H:%M:%S"), "ev": ev}
        rec.update(kv)
        _perf_state["fh"].write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
        _perf_state["fh"].flush()
    except Exception:
        pass


# ---------------------------------------------------------------- 配置

def load_cfg():
    cfg = json.loads(CFG_PATH.read_text(encoding="utf-8"))
    for key, rel in (cfg.get("paths") or {}).items():
        if key == "state":
            cfg.setdefault("_state", str((ROOT / rel).resolve()))
        elif key == "images":
            cfg.setdefault("_images", str((ROOT / rel).resolve()))
        elif key == "logs":
            cfg.setdefault("_logs", str((ROOT / rel).resolve()))
    Path(cfg["_state"]).mkdir(parents=True, exist_ok=True)
    Path(cfg["_images"]).mkdir(parents=True, exist_ok=True)
    auth = cfg.setdefault("auth", {})
    if not auth.get("token"):
        auth["token"] = secrets.token_hex(16)
        CFG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        log("首次运行：已生成新令牌并写回 config.json")
    return cfg


CFG = None
TOKEN = None
JOBS = {}
JOB_ORDER = []
MAX_JOBS = 30

# 出图任务持久化（2026-12-03）：内存只是热缓存，库才是真相。
# 手机断连/进程重启后，历史仍然查得到 —— 这是用户明确要的"断连也能看到图"。
try:
    import jobstore
except Exception as _e:      # 库坏了也不能让服务起不来
    jobstore = None
    log("⚠ jobstore 不可用：%r" % _e)

# 统一任务队列（2026-12-06）：文本与图像任务共用一个 FIFO 队列。
# 坏掉也只退化成「提交即执行」的旧行为，不让服务起不来。
try:
    import tasks as tasks_mod
except Exception as _e:
    tasks_mod = None
    log("⚠ tasks 队列不可用：%r" % _e)

# 资源观测 + 指标时序（2026-12-08 V2 施工项①②）。
# 只读 vram_lock 的命名互斥体与 nvidia-smi，不建第二套锁。
try:
    import resmon
except Exception as _e:
    resmon = None
    log("⚠ resmon 不可用（/api/resource、/api/metrics 没有）：%r" % _e)


# ---------------------------------------------------------------- 限流
# 2026-12-08：原来只有令牌鉴权，没有任何频率/体积约束。
# 一条跑飞的循环（或令牌泄露被人扫）就能把 8GB 的机器拖死。
# 采用「每分钟固定窗口」而不是复杂漏桶：单机、单用户、可解释优先。
#   读（GET/HEAD）默认 600/min、写（POST/PUT/PATCH/DELETE）默认 120/min。
#   健康检查与 SSE 事件流不计费（手机重连、探活不该被限）。
# 用环境变量可调，不改代码就能放宽：
#   WB_RL_READ_PER_MIN / WB_RL_WRITE_PER_MIN / WB_RL_OFF=1
RL_READ_PER_MIN = 600
RL_WRITE_PER_MIN = 120
_RL = {}
_RL_LOCK = threading.Lock()
_RL_EXEMPT = ("/api/health", "/v1/health", "/api/events", "/fh/today.txt", "/fh/brief.txt")


def _rl_limits():
    global RL_READ_PER_MIN, RL_WRITE_PER_MIN
    if _RL.get("__init__"):
        return
    _RL["__init__"] = True
    try:
        RL_READ_PER_MIN = env_int("WB_RL_READ_PER_MIN", RL_READ_PER_MIN)
        RL_WRITE_PER_MIN = env_int("WB_RL_WRITE_PER_MIN", RL_WRITE_PER_MIN)
    except Exception:
        pass


def rl_off():
    return str(os.environ.get("WB_RL_OFF") or "").strip() in ("1", "true", "yes")


def _rl_check(key, is_write):
    """返回 (是否放行, 本窗口计数, 上限)。"""
    _rl_limits()
    # 审计 P2-12：限流窗口是「进程内经过时间」，用 monotonic —— NTP 校时/手动改时间
    # 会让 wall clock 跳变，跳回过去时整个窗口计数会被清空（等于短暂解除限流）。
    now = time.monotonic()
    win = int(now // 60)
    slot = "w" if is_write else "r"
    cap = RL_WRITE_PER_MIN if is_write else RL_READ_PER_MIN
    with _RL_LOCK:
        if len(_RL) > 600:                 # 防止无限增长（换手机/换 IP）
            for k in [k for k in _RL if not str(k).startswith("__")][:200]:
                _RL.pop(k, None)
        b = _RL.get(key)
        if not isinstance(b, dict) or b.get("win") != win:
            b = {"win": win, "r": 0, "w": 0}
            _RL[key] = b
        b[slot] = int(b.get(slot, 0)) + 1
        return b[slot] <= cap, b[slot], cap


def _persist(job):
    """把任务当前状态写库。任何状态变化都调它；失败只记日志，不影响出图。"""
    if jobstore is None or not job:
        return
    try:
        jobstore.upsert(job)
    except Exception as e:
        log("job 持久化失败 %s：%r" % (job.get("id"), e))
SEM = None


# ---------------------------------------------------------------- 工具

def client_ip(request):
    peer = request.transport.get_extra_info("peername") if request.transport else None
    return peer[0] if peer else "?"


def job_public(job):
    engine = job.get("engine") or "moss"
    kind = job.get("kind") or ("video" if engine == "h3" else "image")
    done = job["state"] == "done"
    vid_ok = False
    if done and kind == "video":
        try:
            vid_ok = bool(CFG) and (Path(CFG["_state"]) / "videos" / (job["id"] + ".mp4")).is_file()
        except Exception:
            vid_ok = False
    return {
        "id": job["id"],
        "state": job["state"],
        "progress": job["progress"],
        "message": job["message"],
        "error": job["error"],
        "prompt": job["prompt"],
        "width": job["width"],
        "height": job["height"],
        "steps": job.get("steps"),
        "seed": job.get("seed"),
        "cfg": job.get("cfg"),
        "draft": bool(job.get("draft")),
        "model": job.get("model") or "",
        "seconds": round((job.get("finished") or time.time()) - job["created"], 1),
        "image_url": ("/api/job/%s/image" % job["id"]) if done else None,
        "kind": kind,
        "engine": engine,
        "loras": job.get("loras") or [],
        "ref_count": int(job.get("ref_count") or 0),
        "has_video": bool(vid_ok),
        "video_url": ("/api/job/%s/video" % job["id"]) if vid_ok else None,
        "duration": job.get("duration"),
        "fps": job.get("fps"),
        "resolution": job.get("resolution"),
        "h3_mode": job.get("h3_mode"),
        "created": job["created"],
    }


PREV_TOKENS = {}          # 旧令牌 -> 失效时间戳（轮换后的宽限期）
PREV_TOKENS_PATH = ROOT / "state" / "prev_tokens.json"


def _prev_load():
    """★ 2026-12-08：宽限期必须跨重启存活。
    踩过的坑：轮换后旧令牌只放内存，进程一重启就全丢 →
    手机还拿着旧令牌直接 401，宽限期等于白做。
    """
    try:
        d = json.loads(PREV_TOKENS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}
    now = time.time()
    return {k: float(v) for k, v in (d or {}).items()
            if isinstance(v, (int, float)) and v > now}


def _prev_save():
    try:
        PREV_TOKENS_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = PREV_TOKENS_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(PREV_TOKENS), encoding="utf-8")
        tmp.replace(PREV_TOKENS_PATH)
    except Exception as e:
        log("宽限期令牌落盘失败：%r" % e)


_AUTH_SEEN = {}           # 令牌指纹 -> 上次记录时间（节流，只记指纹前 6 位，不落明文）


def _auth_note(v, kind):
    """认证通过时记一笔「用的是哪把令牌」。

    为什么要这个（2026-12-08）：令牌轮换后有 7 天宽限，手机若还揣着旧令牌，
    到期那天会突然 401，事后完全看不出是哪天开始坏的。记指纹（sha1 前 6 位，
    不是明文）就能反查：拿当前令牌的指纹一比，就知道手机用的是新是旧。
    """
    try:
        fp = hashlib.sha1(v.encode("utf-8", "ignore")).hexdigest()[:6]
        now = time.time()
        if now - _AUTH_SEEN.get(fp, 0) < 300:
            return
        _AUTH_SEEN[fp] = now
        log("认证通过：令牌指纹=%s 类型=%s" % (fp, kind))
    except Exception:
        pass


def _token_ok(v):
    """当前令牌，或仍在宽限期内的旧令牌。"""
    if not v:
        return False
    # 2026-12-16：常量时间比较，避免公网测时延逐字节猜 token
    if hmac.compare_digest(str(v), str(TOKEN)):
        _auth_note(v, "新")
        return True
    for _pt, exp in list(PREV_TOKENS.items()):
        if hmac.compare_digest(str(v), str(_pt)):
            if exp > time.time():
                _auth_note(v, "旧·宽限剩%dh" % max(0, int((exp - time.time()) // 3600)))
                return True
            PREV_TOKENS.pop(_pt, None)
            return False
    return False


# 2026-12-08 审计 P1-7：`?token=` 只允许在「浏览器直接加载资源」的端点用。
# 为什么不能一刀切关掉：手机端画廊/预览图是 <img src=".../api/image?id=..&token=..">，
# <img> 没法带请求头，关掉会让所有图片 401。
# 为什么必须收窄：query 会进 VPS 上 Caddy 的访问日志和任何中间层日志，
# 只有「必须走 URL」的资源才配这个例外；agent/tasks/write/approve 这类一律只认请求头。
_QUERY_TOKEN_PATHS = ("/api/image", "/api/img/", "/api/images/", "/img/", "/fh/", "/ui/mode")


def _query_token_allowed(request):
    p = request.path or ""
    if request.method not in ("GET", "HEAD"):
        return False
    if any(p.startswith(x) for x in _QUERY_TOKEN_PATHS):
        return True
    # ★ 2026-12-09 回归修复：手机端所有图片走 /api/job/<id>/image（<img src> 只能把令牌放 URL），
    #   而昨晚 P1-7 把 query 令牌收窄成上面四个前缀时漏了它 → 手机画廊全 401、图全是空白。
    #   只放这一个后缀，绝不放开整个 /api/job/（否则任务详情也能用 query 令牌读）。
    if p.startswith("/api/job/") and p.endswith("/image") and p.count("/") == 4:
        return True
    if p.startswith("/api/job/") and p.endswith("/video") and p.count("/") == 4:
        return True
    return False


def auth_ok(request):
    if request.path == "/api/health":
        return True
    h = request.headers.get("X-WB-Token") or ""
    if h and _token_ok(h):
        return True
    a = request.headers.get("Authorization") or ""
    if a.lower().startswith("bearer ") and _token_ok(a[7:].strip()):
        return True
    if _query_token_allowed(request):
        q = request.query.get("token") or ""
        # /fh/*.txt 的文档（工作台自动化）写的是 ?k=<token>；它是 GET 只读纯文本，
        # 与 ?token= 等价。2026-12-20 实测之前带 k 一律 401（auth_ok 只读 token）。
        if not q and request.path.startswith("/fh/"):
            q = request.query.get("k") or ""
        if q and _token_ok(q):
            return True
    return False


def _req_key(request):
    """限流分桶用的键：优先令牌，没有就用来源 IP。"""
    t = (request.headers.get("X-WB-Token") or "").strip()
    if not t:
        a = (request.headers.get("Authorization") or "").strip()
        t = a[7:].strip() if a.lower().startswith("bearer ") else ""
    if not t:
        t = (request.query.get("token") or "").strip()
    if t:
        return "t:" + hashlib.sha256(t.encode("utf-8")).hexdigest()[:12]
    return "ip:" + (request.remote or "?")


# 2026-12-08：公网来源标记。由本机 wb_pubproxy.py 加（SSH 反向隧道的本地落点），
# 正常情况下从外面来不了这个头；就算伪造，也只是把自己的权限降级成只读。
PUBLIC_HEADER = "X-WB-Origin"

# 2026-12-28：公网只读写闸门。公网（经 8219/CF 或 VPS 备用入口）且未带已配对
# 手机设备签名的请求（wb_public=True）只能读；非 GET/HEAD/OPTIONS 一律拒写。
# 例外：纯只读对话入口（agent 收到 _public 后只挂只读工具集）与设备首次配对。
# 本机请求（无 public 头）与已配对手机签名请求不受影响。
# 2026-12-29 03:35 收口：公网「未签名写入」白名单**只留配对引导**。
# 手机 vc94 起全链路走 E2E（/e2e 信封 → owner），PcChat 的 chat/会话 CRUD 不再需要
# 走公网明文写；于是把 /api/chat*、/api/agent*、/api/text/plain、/api/prompt/assist
# 与 /api/sessions* 全部移出白名单 —— 拿 token 而没有设备签名的人不能对话（省 GPU）、
# 不能建/删会话。E2E 一旦没开（notes 的 e2e: on 与 marker 都没了），手机上会直接 403，
# 属于「不静默降级」，日志有「公网拒写（未签名）」可查。
_PUBLIC_READONLY_POSTS = frozenset({
    "/api/device/pair",
})
# 2026-12-29 03:35：会话 CRUD 也不再走公网明文（vc94 走 E2E），此处前缀表清空。
_PUBLIC_WRITE_PREFIXES = ()


def _public_write_allowed(path):
    p = path or ""
    if p in _PUBLIC_READONLY_POSTS:
        return True
    for pre in _PUBLIC_WRITE_PREFIXES:
        if p == pre or p.startswith(pre + "/"):
            return True
    return False


def _header_token_ok(request):
    """请求头里是否带了当前（或宽限期内）的 X-WB-Token / Authorization: Bearer。"""
    try:
        h = request.headers.get("X-WB-Token") or ""
        if h and _token_ok(h):
            return True
        a = request.headers.get("Authorization") or ""
        if a.lower().startswith("bearer ") and _token_ok(a[7:].strip()):
            return True
    except Exception:
        pass
    return False


def _public_token_full():
    """公网 token-only 是否等同 owner（2026-12-29 审计 API-01）。

    缺省 **False（只读）**；只有显式 WB_PUBLIC_TOKEN_FULL=1 才恢复旧的「公网 token=全权限」。
    （老实现缺省 "1"，任何绕过 start_wb_api.cmd 的启动都会静默变回全权限。）
    """
    return os.environ.get("WB_PUBLIC_TOKEN_FULL", "0").strip() == "1"


def is_public_request(request):
    # 2026-12-21：公网请求若携带已配对手机的设备 HMAC 证明，则视同本机可信身份，
    # 不再按公网降级。头由 wb_pubproxy 仍会设为 public；这里的证明必须经 guard 验签。
    try:
        if request.get("wb_device_auth"):
            return False
    except Exception:
        pass
    if (request.headers.get(PUBLIC_HEADER) or "").strip().lower() != "public":
        return False
    #   2026-12-29 审计 API-01 改向：「公网带 token = 全权限」现在必须**显式开启**
    #   （WB_PUBLIC_TOKEN_FULL=1 才恢复）。缺省 / =0（start_wb_api.cmd 固定 =0）→ 公网 token-only
    #   一律只读：读只放 _public_read_allowed 白名单，写一律 403。别把缺省改回去——任何绕过
    #   start_wb_api.cmd 的启动都不该静默变回全权限。
    if _public_token_full():
        try:
            if _header_token_ok(request):
                return False
        except Exception:
            pass
    return True


# 2026-12-28 站点功能：公网只读页面/能力 URL，仅 GET/HEAD 免 token。
#   /status、/status.json —— 状态页（wb_status_page.py，数据只读、无隐私）
#   /f/...                —— 文件分享站（wb_share.py，随机 id 即凭据，无 listing）
# 只放行读；写闸门（_PUBLIC_READONLY_POSTS）与此无关，POST /status 等仍按原规则拒。
_PUBLIC_GET_EXACT = ("/status", "/status.json")
_PUBLIC_GET_PREFIXES = ("/f/",)


def _public_get_allowed(request):
    if request.method not in ("GET", "HEAD"):
        return False
    p = request.path or ""
    return p in _PUBLIC_GET_EXACT or p.startswith(_PUBLIC_GET_PREFIXES)


# 2026-12-29 审计 API-02：公网（wb_public=True）的 GET/HEAD 也只放只读白名单。
#   放：健康 / 状态 / 模式 / 能力 / 身份 / 状态页 / 分享站 / 自动化纯文本（/fh/* 是文档化的公网摘要，?k=<token> 只读）。
#   拒：会话、任务、图库、上传、出件箱、brief、events 等业务数据 → 403 E_READONLY，必须 owner
#      （本机 / E2E 内层 / 已配对设备 HMAC —— is_public_request 对它们返回 False，不受影响）。
_PUBLIC_READ_EXACT = ("/api/health", "/api/status", "/api/mode", "/api/caps", "/api/whoami",
                      "/status", "/status.json")
_PUBLIC_READ_PREFIXES = ("/f/", "/fh/")


def _public_read_allowed(path):
    p = path or ""
    return p in _PUBLIC_READ_EXACT or p.startswith(_PUBLIC_READ_PREFIXES)


# 2026-12-29：真实权限自检（给手机主界面显示「全部权限 / 只读」用）。
# 角色判定只看 guard 已经验过的身份标记，不信任任何客户端自报：
#   wb_public=True                         → public 只读
#   wb_device_auth（已配对设备 HMAC）       → owner（设备签名）
#   无 public 且无设备签名（本机/已验签请求）→ owner（本机）
#   其中带 X-WB-E2E-Device（仅 wb_e2e 内部转发会加，wb_pubproxy 剥外部伪造）→ owner via e2e
async def h_whoami(request):
    wb_public = bool(request.get("wb_public"))
    dav = request.get("wb_device_auth")
    e2e_dev = (request.headers.get("X-WB-E2E-Device") or "").strip()
    if e2e_dev and not wb_public:
        role, via, e2e = "owner", "e2e", True
    elif dav:
        role, via, e2e = "owner", "device_hmac", False
    elif wb_public:
        role, via, e2e = "public", "token_readonly", False
    else:
        role, via, e2e = "owner", "local", False
    dev_id = ""
    if isinstance(dav, dict):
        dev_id = str(dav.get("device_id") or "")
    if not dev_id and e2e:
        dev_id = e2e_dev
    return web.json_response({"ok": True, "role": role,
                              "readonly": role != "owner",
                              "via": via, "e2e": bool(e2e),
                              "device_id": dev_id,
                              "public_token_full": _public_token_full()},
                             headers={"Cache-Control": "no-store"})


@web.middleware
async def guard(request, handler):
    if request.method == "OPTIONS":
        return await handler(request)
    # 2026-12-30 基准采集：公网请求的落点机房（CF-Ray 尾缀）——只记「变化」
    # （手机走公网时才有这个头；本机直连没有。用来对照 link_check 里本机探测的 colo）
    try:
        _ray = (request.headers.get("cf-ray") or "").strip()
        if _ray:
            _colo = _ray.rsplit("-", 1)[-1]
            if _colo and _colo != _CF_COLO["v"]:
                _CF_COLO["v"] = _colo
                log("公网落点变化：colo=%s path=%s" % (_colo, request.path))
                perf("cf_colo", colo=_colo, path=request.path)
    except Exception:
        pass
    # 2026-12-29 E2E 网关：/e2e（密文信封）与 /e2e/pub（PC 公钥）自带协议级认证/加密，
    # 跳过静态 token 与 public 闸门；限流/大小/解密/验签由 wb_e2e 内部处理（每 IP 限流）。
    if request.path in ("/e2e", "/e2e/pub"):
        return await handler(request)
    request["wb_device_auth"] = None
    try:
        _dev = device_auth.verify_request(request)
    except Exception:
        _dev = None
    if _dev is not None:
        request["wb_device_auth"] = _dev
    # 已配对手机的每请求 HMAC 证明可独立通过认证（带静态 token 的旧客户端仍兼容）；
    # 未带有效设备证明的公网请求保持原 public 降级。
    if _dev is None and not auth_ok(request) and not _public_get_allowed(request):
        return web.json_response({"ok": False, "error": "E_AUTH",
                                  "message": "缺少或错误的 X-WB-Token"},
                                  status=401)
    request["wb_public"] = is_public_request(request)
    # 2026-12-29 审计 API-02：公网（wb_public=True）的 GET/HEAD 也只放只读白名单；
    # 其余（会话/任务/图库/上传/出件箱…）一律 403，必须 owner（本机 / E2E 内层 / 设备 HMAC）。
    if (request["wb_public"] and request.method in ("GET", "HEAD")
            and not _public_read_allowed(request.path)):
        log("公网拒读（未签名）：%s %s" % (request.method, request.path))
        return web.json_response({"ok": False, "error": "E_READONLY",
                                  "message": "公网读取需要已配对手机的设备签名（owner）"},
                                 status=403)
    # 2026-12-28：公网只读写闸门（详见 _PUBLIC_READONLY_POSTS）。拒绝记日志，方便
    # 排查手机端是否有未签名的写请求被误伤。
    if (request["wb_public"] and request.method not in ("GET", "HEAD", "OPTIONS")
            and not _public_write_allowed(request.path)):
        log("公网拒写（未签名）：%s %s" % (request.method, request.path))
        return web.json_response({"ok": False, "error": "E_READONLY",
                                  "message": "公网写入需要已配对手机的设备签名（owner）"},
                                 status=403)
    # ★ 2026-12-08：频率约束（鉴权之后按令牌分桶，避免一个坏循环拖死机器）
    if not rl_off() and request.path not in _RL_EXEMPT:
        is_write = request.method not in ("GET", "HEAD")
        ok, n, cap = _rl_check(_req_key(request), is_write)
        if not ok:
            log("限流：%s %s 本分钟第 %d 次（上限 %d）" % (request.method, request.path, n, cap))
            return web.json_response(
                {"ok": False, "error": "E_RATE",
                 "message": "请求过于频繁（%d/%d 每分钟），稍后再试" % (n, cap)},
                status=429, headers={"Retry-After": "20"})
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception as e:
        # 2026-12-08 审计 P1-8：异常原文只进本机日志，响应体不给（500 会经隧道直达公网）。
        # 想定位就按 ref 到 logs 里搜同一行。
        ref = "%08x" % int(time.time() * 1000 % 0xFFFFFFFF)
        log("!! handler error ref=%s: %r" % (ref, e))
        return web.json_response({"ok": False, "error": "E_INTERNAL",
                                  "message": "服务端内部错误（ref=%s）" % ref},
                                 status=500)


def cors_headers():
    return {
        "Access-Control-Allow-Origin": "*",
        # ★ 2026-12-06：DELETE 是任务/作品删除要用的；Idempotency-Key 是提交任务的幂等键。
        #   少写一个，浏览器预检就直接失败（手机端表现为「Failed to fetch」，看不出是 CORS）。
        "Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
        "Access-Control-Allow-Headers": "Authorization, Content-Type, X-WB-Token, Idempotency-Key, X-WB-Device, X-WB-Ts, X-WB-Nonce, X-WB-Sig",
        "Access-Control-Max-Age": "600",
    }


# 2026-12-30 基准采集（链路错位排查）：每个经 Cloudflare 进来的请求落一行 pub_req ——
#   谁（CF-Connecting-IP 末段打码 / UA）、哪个入口（CF-Ray 尾缀机房 + 有没有 X-WB-Origin 公网标记）、
#   哪条路径（含 query）、服务端耗时 ms 与状态码。
# 只写 logs/perf-YYYYMMDD.jsonl，不参与任何判定、不改行为。
@web.middleware
async def pub_trace(request, handler):
    try:
        ray = (request.headers.get("cf-ray") or "").strip()
    except Exception:
        ray = ""
    if not ray:
        return await handler(request)
    t0 = time.time()
    st = None
    try:
        resp = await handler(request)
        st = getattr(resp, "status", None)
        return resp
    finally:
        try:
            ua = (request.headers.get("User-Agent") or "")[:48]
            ip = (request.headers.get("CF-Connecting-IP") or "").strip()
            if "." in ip:
                ip = ip.rsplit(".", 1)[0] + ".x"
            else:
                ip = ip[:40]
            perf("pub_req", path=request.path,
                 q=(request.rel_url.raw_query_string or "")[:60],
                 m=request.method, colo=(ray.rsplit("-", 1)[-1] if ray else ""),
                 ip=ip, ua=ua, self=(1 if "selfcheck" in ua else 0),
                 org=(request.headers.get("X-WB-Origin") or ""),
                 st=st, ms=int(round((time.time() - t0) * 1000)))
        except Exception:
            pass


@web.middleware
async def cors(request, handler):
    resp = await handler(request)
    for k, v in cors_headers().items():
        resp.headers[k] = v
    return resp


# ---------------------------------------------------------------- 后端探测

async def comfy_alive(session):
    # 先看端口：没在监听就没必要等 connect 超时（Windows 上连一个已关闭的本地端口实测要 ~2s）
    try:
        port = int(CFG["comfy"]["base"].rstrip("/").rsplit(":", 1)[-1])
        if not _port_listening(port):
            return False, "端口未监听"
    except Exception:
        pass
    try:
        async with session.get(CFG["comfy"]["base"] + "/system_stats",
                               timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return False, "HTTP %d" % r.status
            d = await r.json()
            devs = d.get("devices") or []
            vram = ""
            if devs:
                vram = "%.1f/%.1fGB" % (devs[0].get("vram_free", 0) / 1e9,
                                        devs[0].get("vram_total", 0) / 1e9)
            return True, vram
    except Exception as e:
        return False, type(e).__name__


async def llm_alive(session):
    # 同上：llama-server 被停掉时（出图模式），connect 要等 ~2s 才失败；
    # 先查端口能把 /api/mode 从 4s 拉到毫秒级（手机每 5s 轮询它）。
    try:
        port = int(CFG["llm"]["base"].rstrip("/").rsplit(":", 1)[-1])
        if not _port_listening(port):
            return False, "端口未监听"
    except Exception:
        pass
    try:
        async with session.get(CFG["llm"]["base"] + "/v1/models",
                               timeout=aiohttp.ClientTimeout(total=4)) as r:
            if r.status != 200:
                return False, "HTTP %d" % r.status
            d = await r.json()
            names = [m.get("id") for m in (d.get("data") or [])]
            return True, ", ".join(n for n in names if n)
    except Exception as e:
        return False, type(e).__name__


# ---------------------------------------------------------------- 显存护栏
#
# 2026-11-30 事故：llama-server（-ngl 99，约 4~5GB 显存）+ ComfyUI MOSS-Image
# （TE 模型 5567MB staged）在同一张 8GB 卡上同时跑，提交出图后整机卡死，
# 20:43:19 意外关机 → 20:44:37 重启（Kernel-Power 41）。
# 教训：8GB 显存的机器上，**出图和文本模型不能同时占显存**。
# 这里的护栏做两件事：
#   1) 提交前查空闲显存，不够就拒绝（宁可不出图，也不要把机器拖垮）
#   2) 出图期间持有 <COMFYUI_DIR>\vram_lock.py 用的同一个命名互斥体
#      "Local\ComfyVramLock-8GB"，避免和它们的 watchdog / 另一个 ComfyUI 实例撞车

MUTEX_NAME = "Local\\ComfyVramLock-8GB"

# 单一 GPU 仲裁器（gpu_arbiter.GpuArbiter）：所有 GPU 动作的唯一租约来源。
ARBITER = None
ALL_MEDIA_PORTS = (8192, 8191, 8193, 8188)


def _arb():
    global ARBITER
    if ARBITER is None:
        ARBITER = gpu_arbiter.GpuArbiter(sys.modules[__name__])
    return ARBITER


def _smi(args, timeout=6):
    """跑 nvidia-smi，超时就返回 None（拿不到就当不安全处理，绝不无限等待）。"""
    try:
        p = subprocess.run(["nvidia-smi"] + args, capture_output=True, timeout=timeout,
                           creationflags=0x08000000)
        return p.stdout.decode("utf-8", "replace")
    except Exception:
        return None


_GPU_CACHE = {"t": 0.0, "v": None}
# /api/status 专用的显存闸门缓存（见 vram_gate_cached 的说明）
_VGATE_CACHE = {"t": 0.0, "v": None}
_VGATE_TTL = 4.0


def vram_gate_cached():
    """/api/status 展示用的显存闸门快照（4 秒缓存）。

    为什么加缓存（2026-12-06，用户反馈「延迟好高」）：
        vram_check() 每次要跑 2 次 nvidia-smi + 3 次 tasklist + 2 次 netstat，
        实测稳定 1.14s。手机端每亮一次屏都要拉 /api/status，叠上隧道 RTT
        就是肉眼可见的卡。闸门只有**出图前**需要绝对新鲜，展示用 4 秒滞后无影响。
        真正的出图校验仍然直接调 vram_check()，不走这个缓存。
    """
    now = time.time()
    v = _VGATE_CACHE["v"]
    if v is not None and (now - _VGATE_CACHE["t"]) < _VGATE_TTL:
        return v
    v = vram_check()
    _VGATE_CACHE.update({"t": now, "v": v})
    return v


def gpu_state(fresh=False):
    """返回 (used_mb, total_mb, holders[list])；查询失败返回 None。

    2026-12-04：加 2.5s 缓存。手机每 2-5 秒轮询 /api/mode，而这里每次跑两遍
    nvidia-smi（实测单次 /api/mode 4.1-4.3s），再叠隧道 RTT 就很容易撞上
    手机的 15s 超时（真机出现过「请求超时」横幅）。显存状态 2.5s 足够新。
    """
    now = time.time()
    if not fresh and _GPU_CACHE["v"] is not None and (now - _GPU_CACHE["t"]) < 2.5:
        return _GPU_CACHE["v"]
    txt = _smi(["--query-gpu=memory.used,memory.total", "--format=csv,noheader,nounits"])
    if not txt or not txt.strip():
        return None
    try:
        first = txt.strip().splitlines()[0]
        used, total = [int(x.strip()) for x in first.split(",")]
    except Exception:
        return None
    holders = []
    t2 = _smi(["--query-compute-apps=pid,process_name,used_memory",
               "--format=csv,noheader,nounits"])
    if t2:
        for line in t2.strip().splitlines():
            parts = [x.strip() for x in line.split(",")]
            if len(parts) >= 2:
                holders.append((parts[0], parts[1], parts[2] if len(parts) > 2 else "?"))
    out = (used, total, holders)
    _GPU_CACHE.update({"t": now, "v": out})
    return out


_GPU_PIDMEM_CACHE = {"t": 0.0, "v": {}}


def _gpu_mem_of_pid(pid, cache_sec=3.0):
    """指定 PID 的专用显存（MB），取不到返回 None。

    为什么需要（2026-12-30 实测事故）：Windows WDDM 下 `nvidia-smi --query-compute-apps`
    的 used_memory 全是 [N/A]（整机 used=5734MB，但 holders 每行都 N/A）→ 闸门看不到
    8192 自己占的 5247MB，把它全算成「别人的占用」，第一张图成功后每张都 E_VRAM。
    Windows 自带的 PDH 计数器 `\\GPU Process Memory(*)\\Dedicated Usage` 按 PID 有值
    （实测 pid=8192 实例：加载 qwen21 时 5247MB / 整机 5734；/free 后 2249MB / 整机 2030）。
    只取目标 PID 的那 1~2 个实例，缓存 3 秒。
    """
    try:
        pid = int(pid)
    except Exception:
        return None
    now = time.time()
    cv = _GPU_PIDMEM_CACHE
    if cv["v"] and now - cv["t"] < cache_sec and pid in cv["v"]:
        return cv["v"][pid]
    out = {}
    try:
        import win32pdh
        a, b = win32pdh.EnumObjectItems(None, None, "GPU Process Memory", win32pdh.PERF_DETAIL_WIZARD)
        pref = "pid_%d_" % pid
        insts = [x for x in list(a or []) + list(b or []) if str(x).startswith(pref)]
        if insts:
            q = win32pdh.OpenQuery()
            hs = []
            for inst in insts:
                try:
                    hs.append((win32pdh.AddCounter(q, "\\GPU Process Memory(%s)\\Dedicated Usage" % inst), inst))
                except Exception:
                    pass
            for _ in range(2):
                try:
                    win32pdh.CollectQueryData(q)
                except Exception:
                    pass
                time.sleep(0.05)
            best = 0
            for h, inst in hs:
                try:
                    _stat, val = win32pdh.GetFormattedCounterValue(h, win32pdh.PDH_FMT_LARGE)
                    if val and val > 0:
                        best = max(best, int(val) // (1024 * 1024))
                except Exception:
                    continue
            win32pdh.CloseQuery(q)
            out[pid] = best
    except Exception:
        out = {}
    if out:
        cv.update({"t": now, "v": out})
        return out.get(pid)
    return None


def _tasklist_running(image_names):
    """返回正在运行的进程名集合（只查指定几个，避免全量扫描）。"""
    running = set()
    for name in image_names:
        try:
            p = subprocess.run(["tasklist", "/FI", "IMAGENAME eq %s" % name, "/NH"],
                               capture_output=True, timeout=8, creationflags=0x08000000)
            txt = p.stdout.decode("utf-8", "replace")
            if name.lower() in txt.lower() and "no tasks" not in txt.lower():
                running.add(name)
        except Exception:
            pass
    return running


def _port_listening(port):
    try:
        p = subprocess.run(["netstat", "-ano"], capture_output=True, timeout=8,
                           creationflags=0x08000000)
        for line in p.stdout.decode("utf-8", "replace").splitlines():
            if ":%d " % port in line and "LISTENING" in line:
                return True
    except Exception:
        pass
    return False


def _vram_budget(engine):
    """每引擎峰值预算+余量（MiB），可在 config media.vram_budget.<engine> 覆盖。"""
    base = {"moss": (6300, 500), "qwen21": (6600, 500), "h3": (6800, 400), "text": (7400, 0)}
    e = ((CFG.get("media") or {}).get("vram_budget") or {}).get(engine) or {}
    pk, mg = base.get(engine, (2000, 500))
    try:
        return int(e.get("peak_mb") or pk), int(e.get("margin_mb") or mg)
    except Exception:
        return pk, mg


def vram_gate(engine="moss"):
    """预算式显存闸门（第一原理）。返回 (ok, message)。

    旧实现「8192 的 ComfyUI PID 在持有者里就放行」是短路漏洞（审计 SW-01）：
    它不核算 8191 残留/其它持有者。现在：
      · 非白名单持有者（含文本进程、另一个 ComfyUI、其它 CUDA 程序）占的显存一律扣除；
      · 允许集合 = 本次目标实例自己的 PID（8192 或 8191）；但它只有
        「同一引擎已驻留」或「实例空载（<900MB）」时才算无害；否则先 /free（由 arbiter 做）；
      · 可支配 = total - 非白名单占用；要求 >= 峰值 + 余量（已驻留时只要求 300MB 余量）；
      · nvidia-smi 失败 / 文本进程在跑 -> 拒绝（fail-closed）。
    """
    if engine == "text":
        need, _ = _vram_budget("text")
        st = gpu_state(fresh=True)
        if st is None:
            return False, "读不到显存状态（nvidia-smi 无响应），拒绝加载文本模型"
        used, total, _holders = st
        avail = total - used
        if avail < need:
            return False, ("文本模型需要约 %.1fGB 可用显存，现在只有 %.1fGB（总 %dMB，已用 %dMB）；"
                           "可能有别的程序占着 GPU。" % (need / 1024.0, avail / 1024.0, total, used))
        return True, "可支配 %.1fGB / 需要 %.1fGB（text）" % (avail / 1024.0, need / 1024.0)
    st = gpu_state(fresh=True)
    if st is None:
        return False, ("读不到显存状态（nvidia-smi 无响应或超时）。为安全起见拒绝加载，"
                       "请确认显卡驱动没被卡住后重试。")
    used, total, holders = st
    if CFG["comfy"].get("block_llm_process", True):
        busy = _tasklist_running(["llama-server.exe", "llama-cli.exe", "llama-completion.exe",
                                  "strata.exe", "strata-vision.exe"])
        if busy:
            return False, ("文本模型进程正在占用显存（%s）。8GB 显存的机器上出图/视频和文本模型"
                           "不能同时跑 —— 2026-11-30 就是这么崩的。" % ", ".join(sorted(busy)))
    port = 8191 if engine == "h3" else 8192
    own_pid = _port_pid(port)
    own = {str(own_pid)} if own_pid else set()
    own_used = 0
    other_used = 0
    for h in holders:
        pid = str(h[0])
        try:
            um = int(float(str(h[2]).strip()))
        except Exception:
            um = 0
        if pid in own:
            own_used += um
        else:
            other_used += um
    if own_pid and own_used == 0:
        # WDDM 上 nvidia-smi 的 per-process 显存是 [N/A]（上面 um=0）→ own_used 恒 0：
        # 既认不出「模型已驻留」，也认不出「自己占的内存可复用」→ 第一张成功后每张 E_VRAM。
        try:
            own_used = int(_gpu_mem_of_pid(int(own_pid)) or 0)
        except Exception:
            own_used = 0
    # used 含桌面/浏览器等非 compute 占用；只把目标实例自己的占用当作「可复用」
    non_own = max(0, used - own_used)
    avail_mb = total - non_own
    avail_mb = max(0, min(total, avail_mb))
    arb = ARBITER
    # 驻留标记必须由实测背书：目标实例此刻真的占着 >=1500MB 才算「同引擎模型已驻留」；
    # 进程崩了/被外部 /free 掉/换了模型时，旧的 _resident 不能让闸门只要求 300MB（红队 C2）。
    _peak_for_res, _ = _vram_budget(engine)
    # 阈值取峰值的 60%（2026-12-30 实测：qwen21 真加载后 own_used=5247MB，只占峰值预算 6600 的
    # 79.5% —— 原 80% 阈值把「真在卡上」误判成「没驻留」，已驻留的重载被按待加载要 6.9GB 拒掉）。
    # /free 后的 ~2GB 缓存、H3 空载 ~1GB，都在 60% 以下，区分度仍够。
    _res_threshold = max(1500, int(_peak_for_res * 0.6))
    resident = bool(arb is not None and getattr(arb, "_resident", None) == engine
                    and own_used >= _res_threshold)
    peak, margin = _vram_budget(engine)
    # 目标实例「空载」阈值：/free 后 ComfyUI 进程仍缓存 ~2.2GB（整机 2030MB 里大部分是它），
    # 所以阈值放到峰值的一半（qwen21 3300 / moss 3150 / h3 3600）：
    # 真驻留旧模型（>5GB）仍会被拦；/free 后的缓存不算「旧模型」。
    _idle_limit = max(1200, int(peak * 0.5))
    if not resident and own_used > _idle_limit:
        return False, ("目标影像实例（:%d）仍占用 %dMB 显存（/free 未生效或驻留了上一个模型），"
                       "拒绝再加载一个模型" % (int(port), own_used))
    need = 300 if resident else (peak + margin)
    if avail_mb < need:
        return False, ("显存预算不足：可支配 %.1fGB（总 %dMB，非目标占用 %dMB，目标实例占用 %dMB）"
                       " / 需要 %.1fGB（%s 峰值预算 %dMB + 余量 %dMB）。"
                       "先停掉占显存的程序（其它 ComfyUI、浏览器硬件加速、动态壁纸）。"
                       % (avail_mb / 1024.0, total, non_own, own_used, need / 1024.0,
                          engine, peak, margin))
    return True, ("可支配 %.1fGB / 需要 %.1fGB（%s %s）"
                  % (avail_mb / 1024.0, need / 1024.0, engine,
                     "已驻留" if resident else "待加载"))


def vram_check(engine="moss"):
    """兼容旧调用名：返回 (ok, message)。"""
    return vram_gate(engine)


def _mutex_acquire():
    """尝试拿显存互斥体。返回 handle 或 None。"""
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.restype = ctypes.c_void_p
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        k32.WaitForSingleObject.restype = ctypes.c_ulong
        h = k32.CreateMutexW(None, True, MUTEX_NAME)
        if not h:
            return None
        rc = k32.WaitForSingleObject(ctypes.c_void_p(h), 0)
        if rc in (0x00000000, 0x00000080):      # WAIT_OBJECT_0 / WAIT_ABANDONED
            if rc == 0x00000080:
                # 前一个持有者崩溃未 Release：我们已成为属主，必须 Release 归还
                log("命名互斥体处于 abandoned 状态：视为已获取（前一持有者异常退出）")
            return (ctypes, k32, ctypes.c_void_p(h))
        k32.CloseHandle(ctypes.c_void_p(h))
        return None
    except Exception as e:
        log("互斥体获取异常：%r" % (e,))
        return None


def _mutex_release(handle):
    if not handle:
        return
    ctypes, k32, h = handle
    try:
        k32.ReleaseMutex(h)
        k32.CloseHandle(h)
    except Exception:
        pass


# ---------------------------------------------------------------- 出图

def _accel_cfg():
    """蒸馏加速 LoRA 配置；没开（或没写名字）就返回 None。"""
    a = (CFG.get("defaults") or {}).get("accel") or {}
    if not a.get("enabled") or not (a.get("name") or "").strip():
        return None
    return a


def _accel_for(job):
    """按请求取本次真正要用的 accel 配置（draft=True 时换成草案 LoRA）。

    2026-12-29：3 步草案（akhaliq lora_3step）只在「批量抽卡先出预览」时用，
    正式图仍走 accel 本体（4 步）。返回处理后的 accel dict（可能换过 name/steps）。
    """
    a = _accel_cfg()
    if not a:
        return None
    if isinstance(job, dict) and job.get("draft"):
        dd = a.get("draft") or {}
        if (dd.get("name") or "").strip():
            a = dict(a)
            a["name"] = dd["name"]
            a["steps"] = int(dd.get("steps") or 3)
    return a


def _effective_image_params(steps, cfg, draft=False):
    """加速开着时把步数/CFG 拉到 DMD 口径（2026-12-29 实测）。

    DMD 是蒸馏模型：CFG 必须 1（>1 会过曝发灰），8 步最佳。但手机 UI 的高级
    默认写着 28 步 / CFG 4.5（APK 里的常量）——所以步数取「1..12 照用，>12
    视为没动高级 → 用 accel.steps」，CFG 一律 1.0。返回 (steps, cfg)。
    draft=True：忽略请求步数，直接用草案档（3 步）。
    """
    a = _accel_for({"draft": draft})
    if not a:
        return steps, cfg
    try:
        st = int(steps)
    except Exception:
        st = 0
    if draft:
        st = int(a.get("steps") or 3)
    elif st < 1 or st > 12:
        st = int(a.get("steps") or 8)
    try:
        cc = float(a.get("cfg", 1.0))
    except Exception:
        cc = 1.0
    return st, cc


def _bypass_slg(w):
    """把 SkipLayerGuidanceDiTSimple（模板节点 8）从链路里摘掉，上下游直连。

    加速模式（8 步 + CFG1）下它没正收益，却多跑一倍采样：同条件实测
    带 SLG 40s / 不带 15s。找不到节点就什么都不做（返回 False）。
    """
    for nid in list(w.keys()):
        node = w.get(nid) or {}
        if node.get("class_type") != "SkipLayerGuidanceDiTSimple":
            continue
        up = (node.get("inputs") or {}).get("model")
        for other in w.values():
            if other is node:
                continue
            inp = other.get("inputs") or {}
            for k, v in list(inp.items()):
                if isinstance(v, list) and len(v) == 2 and str(v[0]) == str(nid):
                    inp[k] = up
        del w[nid]
        return True
    return False


def _apply_lora(w, lcfg, accel=None, extra=None):
    """把 LoRA 链插到 UNET 和它的下游之间（MOSS 图上是 1 → 12 → 13 → 7）。

    链顺序：accel（蒸馏加速）在前、角色 LoRA 在后（与 2026-12-29 A/B 实测一致）。
    返回角色 LoRA 是否真的插进去了（决定 trigger 词要不要自动加）；
    只开了 accel 时返回 False，但 accel 节点照样接上了。
    """
    chain = []
    if accel and (accel.get("name") or "").strip():
        chain.append(((accel.get("name") or "").strip(), float(accel.get("strength", 1.0))))
    if extra is not None:
        # 2026-12-29：显式 loras 列表只挂加速 + 用户选的 LoRA，不再套旧的默认角色 LoRA
        for it in extra:
            chain.append((it["name"], float(it.get("strength", 1.0))))
        char_on = bool(extra)
    else:
        char_on = bool(lcfg.get("enabled") and (lcfg.get("name") or "").strip())
        if char_on:
            chain.append(((lcfg.get("name") or "").strip(), float(lcfg.get("strength", 0.6))))
    if not chain:
        return False
    unet_id = None
    for nid, node in w.items():
        if node.get("class_type") == "MOSSImageUNETLoader":
            unet_id = nid
            break
    if not unet_id:
        return False
    nums = [int(k) for k in w if str(k).isdigit()]
    nxt = (max(nums) if nums else 0) + 1
    src = unet_id
    new_ids = []
    for name, strength in chain:
        nid = str(nxt)
        nxt += 1
        new_ids.append(nid)
        w[nid] = {
            "class_type": "LoraLoaderModelOnly",
            "inputs": {"lora_name": name, "strength_model": strength, "model": [src, 0]},
        }
        src = nid
    # 所有原来吃 UNET 的输入改吃链尾（跳过新建的 LoRA 节点，否则会自环）
    for nid, node in w.items():
        if nid in new_ids:
            continue
        inputs = node.get("inputs") or {}
        for k, v in list(inputs.items()):
            if isinstance(v, list) and len(v) == 2 and str(v[0]) == str(unet_id) and v[1] == 0:
                inputs[k] = [src, 0]
    return char_on


def _with_trigger(text, lcfg):
    """LoRA 触发词只加一次，已经写过就不重复加。"""
    trig = (lcfg.get("trigger") or "").strip()
    if not trig or not text:
        return text
    if trig.lower() in text.lower():
        return text
    return trig + ", " + text


def _moss_lora_name_ok(name):
    """MOSS 旧字段 lora.name 的白名单校验（红队 P1：旧实现把 body.lora.name 原样写进工作流）。"""
    n = media_gen._clean_lora_name(name)
    if not n or n != name:
        return False
    try:
        d = CFG.get("defaults") or {}
        allowed = set()
        for x in ((d.get("lora") or {}).get("name"),):
            if x:
                allowed.add(str(x))
        if n in allowed:
            return True
        return bool(media_gen._lora_exists(sys.modules[__name__], "moss", n))
    except Exception:
        return False


def build_workflow(job):
    eng = job.get("engine") or "moss"
    if eng == "qwen21":
        return media_gen.build_qwen_workflow(sys.modules[__name__], job)
    if eng == "h3":
        return media_gen.build_h3_workflow(sys.modules[__name__], job)
    tpl = json.loads((ROOT / CFG["comfy"]["workflow"]).read_text(encoding="utf-8"))
    d = CFG["defaults"]
    w = json.loads(json.dumps(tpl))
    lcfg = dict(d.get("lora") or {})
    ov = job.get("lora")
    if isinstance(ov, dict):
        lcfg.update(ov)          # 单张覆盖：{"strength":0.8} 或 {"enabled":false}
    elif ov is False:
        lcfg["enabled"] = False
    extra = job.get("loras") if isinstance(job.get("loras"), list) else None
    if extra is not None:
        # 用户显式列表里若仍有 Malfoid，继续加回它的触发词；没有就不加
        _has_malf = any("malfoid" in str(x.get("name") or "").lower() for x in extra)
        lcfg = {"enabled": False, "trigger": ("M4lfoid" if _has_malf else "")}
        for _it in extra:
            _nm = _it.get("name") if isinstance(_it, dict) else _it
            if not _moss_lora_name_ok(str(_nm or "")):
                raise media_gen.MediaError("E_LORA", "MOSS LoRA 不在白名单：%s" % (_nm,))
    _ln = str(lcfg.get("name") or "").strip()
    if _ln and not _moss_lora_name_ok(_ln):
        raise media_gen.MediaError("E_LORA", "MOSS LoRA 不在白名单：%s" % _ln)
    acc = _accel_for(job)
    lora_on = _apply_lora(w, lcfg, acc, extra=extra)
    if acc:
        _bypass_slg(w)
    # 节点号与 moss-image-8gb-api.json 一致：4=正提示 5=负提示 6=尺寸 7=shift 9=采样器
    w["4"]["inputs"]["text"] = _with_trigger(job["prompt"], lcfg) if lora_on else job["prompt"]
    w["5"]["inputs"]["text"] = job["negative"]
    w["6"]["inputs"]["width"] = job["width"]
    w["6"]["inputs"]["height"] = job["height"]
    w["7"]["inputs"]["shift"] = d.get("shift", 5.0)
    w["9"]["inputs"]["seed"] = job["seed"]
    w["9"]["inputs"]["steps"] = job["steps"]
    w["9"]["inputs"]["cfg"] = job["cfg"]
    w["9"]["inputs"]["sampler_name"] = d.get("sampler_name", "euler")
    w["9"]["inputs"]["scheduler"] = d.get("scheduler", "sgm_uniform")
    w["11"]["inputs"]["filename_prefix"] = "wb"
    return w


def model_version():
    """当前出图模型版本标签（从工作流模板的 unet_name 推出来）。

    为什么不写死 "MOSS v1/v2"：换工作流文件就能换权重，
    标签必须跟着实际权重走，否则收藏记录里的 model 字段会骗人。
    sft → v2，base → v1，其它就用文件名。
    """
    try:
        tpl = json.loads((ROOT / CFG["comfy"]["workflow"]).read_text(encoding="utf-8"))
        unet = ""
        for node in tpl.values():
            if node.get("class_type") == "MOSSImageUNETLoader":
                unet = (node.get("inputs") or {}).get("unet_name") or ""
                break
        if not unet:
            return ""
        low = unet.lower()
        if "sft" in low:
            label = "MOSS v2 (SFT)"
        elif "base" in low:
            label = "MOSS v1 (Base)"
        else:
            label = Path(unet).stem
        lcfg = (CFG.get("defaults") or {}).get("lora") or {}
        if lcfg.get("enabled") and lcfg.get("name"):
            label += " + %s@%s" % (Path(lcfg["name"]).stem, lcfg.get("strength", 0.6))
        return label
    except Exception:
        return ""


async def _cancel_media_prompt(engine, job):
    """取消/超时/失败后的 GPU 清理（I4）：让 ComfyUI 停止该 prompt，并 /free 目标实例。

    必须在释放独占租约之前调用（run_image_job 的 finally 内）。
    """
    mod = sys.modules[__name__]
    pid = job.get("prompt_id")
    if engine == "h3":
        base = (((CFG.get("media") or {}).get("h3") or {}).get("base") or "http://127.0.0.1:8191")
    else:
        base = CFG["comfy"]["base"]
    gone = False
    if pid:
        try:
            gone = await media_gen.cancel_prompt(mod, base, pid, timeout=20)
        except Exception as e:
            log("cancel_prompt(%s) 异常：%r" % (pid, e))
    try:
        await media_gen.free_engine(mod, base, timeout=30)
    except Exception as e:
        log("free_engine(%s) 异常：%r" % (base, e))
    job["_cleanup"] = {"prompt_gone": bool(gone) if pid else True}
    if pid and not gone:
        log("job %s prompt %s 未能确认终止；下一次加载前 arbiter 会做预算/释放校验"
            % (job.get("id"), pid))


async def run_image_job(job):
    """单条影像 job 的完整执行（GpuArbiter 独占租约内）：ensure -> 提交/等待 -> 清理。"""
    engine = job.get("engine") or "moss"
    lease_engine = engine if engine in gpu_arbiter.MEDIA_ENGINES else "moss"
    arb = _arb()
    try:
        async with arb.media_lease(lease_engine, owner=str(job.get("id") or "?")):
            try:
                await arb.ensure_engine(lease_engine)
            except gpu_arbiter.GpuError as e:
                job.update({"state": "error", "error": e.message, "error_code": e.code,
                            "message": "失败", "finished": time.time()})
                _persist(job)
                log("job %s 引擎准备失败（%s）：%s" % (job.get("id"), e.code, e.message))
                arb.note_job_result(lease_engine, False)
                return
            try:
                if engine == "h3":
                    await media_gen.run_h3(sys.modules[__name__], job)
                    return
                base = CFG["comfy"]["base"]
                timeout = CFG["comfy"].get("timeout_sec", 600)
                client_id = uuid.uuid4().hex
                t0 = time.time()
                if engine == "qwen21":
                    try:
                        await media_gen.prepare_qwen(sys.modules[__name__], job)
                    except media_gen.MediaError as e:
                        job.update({"state": "error", "error": e.message, "message": "失败",
                                    "finished": time.time()})
                        _persist(job)
                        log("job %s 参照图准备失败: %s" % (job["id"], e.message))
                        return
                    try:
                        timeout = max(timeout, int((CFG.get("media") or {}).get("qwen", {}).get("timeout_sec") or 1200))
                    except Exception:
                        timeout = max(timeout, 1200)
                await _comfy_run(job, base, timeout, client_id, t0)
            except asyncio.CancelledError:
                if job.get("state") != "done":
                    job.update({"state": "error", "error": "已停止", "message": "已停止",
                                "finished": time.time()})
                    _persist(job)
                raise
            finally:
                if job.get("state") != "done":
                    try:
                        await _cancel_media_prompt(lease_engine, job)
                    except Exception as e:
                        log("job %s GPU 清理异常：%r" % (job.get("id"), e))
                arb.note_job_result(lease_engine, job.get("state") == "done")
    except gpu_arbiter.GpuBusy as e:
        job.update({"state": "error", "error": e.message, "error_code": e.code,
                    "message": "失败", "finished": time.time()})
        _persist(job)
        log("job %s 拿不到 GPU 租约：%s" % (job.get("id"), e.message))


async def _comfy_run(job, base, timeout, client_id, t0):
    async with aiohttp.ClientSession() as session:
        # 1) 提交
        wf = build_workflow(job)
        try:
            async with session.post(base + "/prompt",
                                    json={"prompt": wf, "client_id": client_id},
                                    timeout=aiohttp.ClientTimeout(total=30)) as r:
                raw = await r.text()
                if r.status != 200:
                    raise RuntimeError("ComfyUI /prompt HTTP %d: %s" % (r.status, raw[:400]))
                data = json.loads(raw)
        except Exception as e:
            job["state"] = "error"
            job["error"] = "提交失败：%s" % e
            log("job %s 提交失败: %s" % (job["id"], e))
            return
        pid = data.get("prompt_id")
        job["prompt_id"] = pid
        job["state"] = "running"
        job["started"] = time.time()
        log("job %s 已提交 prompt_id=%s (%dx%d steps=%d)" %
            (job["id"], pid, job["width"], job["height"], job["steps"]))

        # 2) 等结果：优先 WS 进度，失败就退回轮询 /history
        images = None
        try:
            images = await _await_ws(session, base, client_id, pid, job, timeout)
        except Exception as e:
            log("job %s WS 通道不可用（%s），改走轮询" % (job["id"], e))
            images = await _await_poll(session, base, pid, job, timeout)
        if not images:
            job["state"] = "error"
            job["error"] = job.get("error") or "超时或无输出"
            job["finished"] = time.time()
            log("job %s 失败: %s" % (job["id"], job["error"]))
            return

        # 3) 取图
        first = images[0]
        try:
            async with session.get(base + "/view",
                                   params={"filename": first["filename"],
                                           "subfolder": first.get("subfolder", ""),
                                           "type": first.get("type", "output")},
                                   timeout=aiohttp.ClientTimeout(total=60)) as r:
                if r.status != 200:
                    raise RuntimeError("/view HTTP %d" % r.status)
                data = await r.read()
        except Exception as e:
            job["state"] = "error"
            job["error"] = "取图失败：%s" % e
            job["finished"] = time.time()
            return
        out = Path(CFG["_images"]) / ("%s.png" % job["id"])
        out.write_bytes(data)
        job["image_path"] = str(out)
        job["image_bytes"] = len(data)
        job["state"] = "done"
        job["progress"] = 100
        job["finished"] = time.time()
        _persist(job)                   # 出图完成立刻落库（手机可能已经断了）
        log("job %s 完成 %.1fs  %d bytes -> %s" %
            (job["id"], job["finished"] - job["started"], len(data), out.name))
        # 出图后顺手压一份 WebP（手机端省流量 / 归档；失败只记日志，不影响出图）
        if os.environ.get("WB_AUTO_WEBP", "1") not in ("0", "false", ""):
            try:
                import imgmanage
                await asyncio.to_thread(imgmanage.convert_one, str(out), job["id"])
            except Exception as e:
                log("自动 WebP 失败 %s：%r" % (job["id"], e))


async def _await_ws(session, base, client_id, pid, job, timeout):
    ws_url = base.replace("http://", "ws://").replace("https://", "wss://") + "/ws?clientId=" + client_id
    async with session.ws_connect(ws_url, heartbeat=20, timeout=aiohttp.ClientTimeout(total=timeout)) as ws:
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                msg = await asyncio.wait_for(ws.receive(), timeout=10)
            except asyncio.TimeoutError:
                continue
            if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING,
                            aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                break                      # WS 断了立刻转 history 轮询，不空转到 timeout（MA-06）
            if msg.type != aiohttp.WSMsgType.TEXT:
                await asyncio.sleep(0.05)
                continue
            try:
                d = json.loads(msg.data)
            except Exception:
                continue
            t = d.get("type")
            if t == "progress":
                v = d.get("data") or {}
                if v.get("max"):
                    job["progress"] = int(100.0 * v.get("value", 0) / v["max"])
            # 进度每涨 10% 落一次库（限频写入）
            if job["progress"] - int(job.get("_persisted_pct") or 0) >= 10:
                job["_persisted_pct"] = job["progress"]
                _persist(job)
            elif t == "executing":
                v = d.get("data") or {}
                if v.get("node") is None and v.get("prompt_id") == pid:
                    break
            elif t == "execution_error" or t == "execution_interrupted":
                job["error"] = "ComfyUI 报错：" + json.dumps(d.get("data"), ensure_ascii=False)[:300]
                return None
    return await _history_images(session, base, pid, job)


async def _await_poll(session, base, pid, job, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        imgs = await _history_images(session, base, pid, job)
        if imgs:
            return imgs
        await asyncio.sleep(2.0)
    return None


async def _history_images(session, base, pid, job):
    try:
        async with session.get(base + "/history/" + pid,
                               timeout=aiohttp.ClientTimeout(total=10)) as r:
            if r.status != 200:
                return None
            d = await r.json()
    except Exception:
        return None
    entry = (d or {}).get(pid)
    if not entry:
        return None
    status = (entry.get("status") or {})
    if status.get("status_str") == "error":
        job["error"] = "ComfyUI 执行错误：" + json.dumps(status.get("messages"), ensure_ascii=False)[:300]
        return None
    outs = ((entry.get("outputs") or {}))
    imgs = []
    for node_out in outs.values():
        for im in (node_out.get("images") or []):
            imgs.append(im)
    return imgs or None


def _port_pid(port):
    """返回监听该端口的 PID（取不到返回 None）。"""
    try:
        p = subprocess.run(["netstat", "-ano"], capture_output=True, timeout=10,
                           creationflags=0x08000000)
        for line in p.stdout.decode("utf-8", "replace").splitlines():
            if ":%d " % port in line and "LISTENING" in line:
                parts = line.split()
                if len(parts) >= 5 and parts[-1].isdigit():
                    return int(parts[-1])
    except Exception:
        pass
    return None


KILLABLE_IMAGES = frozenset({"llama-server.exe", "llama-cli.exe", "llama-completion.exe",
                             "strata.exe", "strata-vision.exe"})


def _image_of_pid(pid):
    """PID 的镜像名（小写）；取不到返回空串。用于停止前身份校验，避免误杀。"""
    try:
        p = subprocess.run(["tasklist", "/FI", "PID eq %s" % int(pid), "/NH"],
                           capture_output=True, timeout=8, creationflags=0x08000000)
        low = p.stdout.decode("utf-8", "replace").lower()
        for name in ("strata-vision.exe", "strata.exe", "llama-server.exe", "llama-cli.exe",
                     "llama-completion.exe", "python.exe", "pythonw.exe"):
            if name in low:
                return name
    except Exception:
        pass
    return ""


def _kill_image(name):
    killed = []
    if str(name).lower() not in KILLABLE_IMAGES:
        log("拒绝按镜像名停未知进程：%s" % name)
        return killed
    try:
        p = subprocess.run(["taskkill", "/IM", name, "/F", "/T"], capture_output=True, timeout=20,
                           creationflags=0x08000000)
        txt = p.stdout.decode("utf-8", "replace")
        if "SUCCESS" in txt.upper():
            killed.append(name)
    except Exception:
        pass
    return killed


def _start_detached(cmd_path):
    """后台启动一个 .cmd，**且不被本进程的生死牵连**。

    2026-12-02 实测教训：原来用 Popen(..., DETACHED_PROCESS|NEW_PROCESS_GROUP)，
    在 wb_api 被 kill 时，它启动的 llama-server 也被一起带走（Windows Job 对象连带）。
    重启服务就把模型停了，手机端直接不可用。
    改用 `cmd /c start /b` 启动：实测能真正脱离父进程。
    """
    try:
        # 注意不能用 capture_output：start 起的长驻进程会继承管道句柄，
        # subprocess 调用会一直等管道关闭（踩过，测试脚本永久挂住）。
        subprocess.run(
            'start /b cmd /c ""%s""' % cmd_path,
            shell=True, cwd=str(ROOT),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=30, creationflags=0x08000000)
        return True
    except Exception as e:
        log("启动 %s 失败：%r" % (cmd_path, e))
        return False


def ram_free_mb():
    try:
        import ctypes
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return int(st.ullAvailPhys / 1048576)
    except Exception:
        return None


# ---------------------------------------------------------------- 设备指标（真实采集）
# 设计方案 §3.5 要 GPU 使用率 / 显存 / CPU / RAM / GPU 温度。
# 以前 caps.py 把这些列在 absent 里（没有数据源），现在补上真实采集：
#   · GPU 利用率/温度：nvidia-smi 多查两个字段
#   · CPU：GetSystemTimes 两次采样做差（不引入 psutil）
#   · RAM：GlobalMemoryStatusEx 拿总量（原来只有空闲值）

_SYS_CACHE = {"t": 0.0, "v": None}
_SYS_TTL = 2.0
_CPU = {"idle": 0, "kern": 0, "user": 0, "t": 0.0, "pct": None}
_GPUM_CACHE = {"t": 0.0, "v": None}


def _ft(x):
    return (int(x.dwHighDateTime) << 32) | int(x.dwLowDateTime)


def cpu_percent(block=False):
    """整机 CPU 占用（%）。第一次调用没有参照系，block=True 时现场采两次。"""
    try:
        import ctypes

        class FILETIME(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_ulong),
                        ("dwHighDateTime", ctypes.c_ulong)]

        def _sample():
            i, k, u = FILETIME(), FILETIME(), FILETIME()
            ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(i), ctypes.byref(k),
                                                  ctypes.byref(u))
            return _ft(i), _ft(k), _ft(u)

        i1, k1, u1 = _sample()
        now = time.time()
        prev = _CPU
        if not prev["t"]:
            if not block:
                _CPU.update({"idle": i1, "kern": k1, "user": u1, "t": now})
                return None
            time.sleep(0.25)
            i1, k1, u1 = _sample()
            now = time.time()
        d_idle = i1 - prev["idle"]
        d_total = (k1 - prev["kern"]) + (u1 - prev["user"])
        _CPU.update({"idle": i1, "kern": k1, "user": u1, "t": now})
        if d_total <= 0:
            return prev["pct"]
        # kernel 时间里含 idle，所以 busy = total - idle
        pct = max(0.0, min(100.0, (1.0 - float(d_idle) / float(d_total)) * 100.0))
        _CPU["pct"] = round(pct, 1)
        return _CPU["pct"]
    except Exception:
        return None


def ram_info():
    try:
        import ctypes

        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        st = MEMORYSTATUSEX()
        st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        total = int(st.ullTotalPhys / 1048576)
        free = int(st.ullAvailPhys / 1048576)
        return {"total_mb": total, "free_mb": free, "used_mb": max(0, total - free),
                "pct": round(max(0, total - free) * 100.0 / total, 1) if total else None}
    except Exception:
        return None


def gpu_metrics():
    """显存之外的 GPU 指标：利用率 %、温度 ℃（2.5 秒缓存）。"""
    now = time.time()
    if _GPUM_CACHE["v"] is not None and now - _GPUM_CACHE["t"] < 2.5:
        return _GPUM_CACHE["v"]
    out = {"util_pct": None, "temp_c": None}
    txt = _smi(["--query-gpu=utilization.gpu,temperature.gpu",
                "--format=csv,noheader,nounits"], timeout=4)
    if txt and txt.strip():
        try:
            parts = [x.strip() for x in txt.strip().splitlines()[0].split(",")]
            out["util_pct"] = int(float(parts[0]))
            out["temp_c"] = int(float(parts[1]))
        except Exception:
            pass
    _GPUM_CACHE.update({"t": now, "v": out})
    return out


def sys_info():
    """设备监控的一整块真实数据（2 秒缓存）。任何一项拿不到就是 None，不编造。"""
    now = time.time()
    if _SYS_CACHE["v"] is not None and now - _SYS_CACHE["t"] < _SYS_TTL:
        return _SYS_CACHE["v"]
    r = ram_info() or {}
    g = gpu_metrics() or {}
    v = {"cpu_pct": cpu_percent(),
         "ram_total_mb": r.get("total_mb"), "ram_free_mb": r.get("free_mb"),
         "ram_used_mb": r.get("used_mb"), "ram_pct": r.get("pct"),
         "gpu_util_pct": g.get("util_pct"), "gpu_temp_c": g.get("temp_c")}
    _SYS_CACHE.update({"t": now, "v": v})
    return v


# ---------------------------------------------------------------- 模型清单（真实枚举）
# 设计方案 §3.5「模型管理」：已安装模型列表 / 当前加载模型 / 模型状态 / 请求切换与进度。
# 数据来源都是真的：启动脚本里的 -m 路径、盘上的文件大小、工作流里的 unet_name、
# 端口探测出来的引擎状态。没有启动脚本的模型只列出来，不假装能切。

MODEL_PRESETS = {
    # 2026-12-20: the text backend is Strata.  The old llama.cpp presets (official /
    # heretic) were removed from this list on purpose, so the phone's model switch
    # cannot silently put llama.cpp back into production.  Rollback scripts stay
    # on disk for a manual rollback only.
    # 2026-12-25: production text model = Qwen4-35B-A3B abliterated (UD-IQ4_XS, GGUF).
    # Same engine/port as before; the official build stays on disk and is launchable
    # with start_llm_gpu_strata_official.cmd (preset qwen4-prod-128k) as the rollback.
    "strata-qwen4": {"script": "start_llm_gpu_strata.cmd",
                     "name": "Qwen4-35B-A3B abliterated · Strata（UD-IQ4_XS，128K，MTP）",
                     "note": "生产后端：Strata 引擎 + 破限版 GGUF，128K，MTP；实测 64–70 tok/s（decoding 中位，四用例）",
                     "model_path": r"<LLM_MODELS>\Qwen4-35B-A3B-abliterated-GGUF\Qwen4-35B-A3B-abliterated-UD-IQ4_XS-00001-of-00002.gguf"},
}
MODEL_SWITCH = {"active": False, "target": "", "phase": "", "progress": 0,
                "started_at": 0.0, "error": "", "log": []}


def _script_model_path(script):
    """从启动脚本里读 -m "路径"（拿不到返回 None）。"""
    paths = _script_paths(script)
    return paths[0] if paths else None


def _script_paths(script):
    """从启动脚本里读出**所有**模型文件路径（-m 主权重 + --mmproj 视觉投影）。

    2026-12-06 实测事故：heretic 脚本的 --mmproj 写成了 <LLM_MODELS>\\...，
    而文件在 E:\\ —— 切换时先把正在跑的 llama 停了，再启动失败，PC 就**没有文本模型**了。
    所以切换前必须把脚本里每个路径都核对一遍，缺一个就拒绝切换。
    """
    out = []
    try:
        txt = (ROOT / script).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return out
    for m in re.finditer(r'(?:-m|--mmproj)\s+"([^"]+)"', txt):
        out.append(m.group(1))
    if not out:
        m = re.search(r"-m\s+(\S+)", txt)
        if m:
            out.append(m.group(1))
    return out


def _model_files(main_path):
    """主权重 + 同目录分片 + mmproj（都只报真实存在的）。"""
    out = []
    try:
        p = Path(main_path)
        if p.exists():
            stem = re.sub(r"-\d{5}-of-\d{5}$", "", p.stem)
            for f in sorted(p.parent.glob(stem + "*.gguf")):
                out.append({"name": f.name, "bytes": f.stat().st_size, "path": str(f)})
            for f in sorted(p.parent.glob("mmproj*.gguf")):
                out.append({"name": f.name, "bytes": f.stat().st_size, "path": str(f),
                            "role": "mmproj"})
    except Exception:
        pass
    return out


def _scan_extra_models(known_dirs):
    """没有启动脚本的模型：只列出来（不可从手机切换）。"""
    out = []
    for root in (r"<LLM_MODELS>", r"<LLM_MODELS>"):
        try:
            base = Path(root)
            if not base.exists():
                continue
            for d in sorted(base.iterdir()):
                if not d.is_dir() or str(d).lower() in known_dirs:
                    continue
                files = [f for f in d.glob("*.gguf") if not f.name.lower().startswith("mmproj")]
                if not files:
                    continue
                out.append({
                    "id": "dir:" + d.name,
                    "name": d.name,
                    "note": "已安装，但没有启动脚本 —— 只能在 PC 上手动加载",
                    "script": "",
                    "installed": True,
                    "switchable": False,
                    "bytes": sum(f.stat().st_size for f in files),
                    "files": [{"name": f.name, "bytes": f.stat().st_size} for f in files[:6]],
                })
        except Exception:
            continue
    return out


def model_inventory():
    """文本/图像模型清单 + 真实状态。"""
    st = MODE_STATE
    switching = st.get("mode") == "switching"
    target = st.get("target")
    cur_script = ((CFG.get("modes") or {}).get("text") or {}).get("start") or ""
    text = []
    known_dirs = set()
    for pid, spec in MODEL_PRESETS.items():
        mp = spec.get("model_path") or _script_model_path(spec["script"])
        files = _model_files(mp) if mp else []
        installed = bool(files)
        # 脚本里写的每个路径都得真的在（少一个就会「停了旧的、起不来新的」）
        missing = [p for p in _script_paths(spec["script"]) if not Path(p).exists()]
        if spec.get("model_path") and not Path(spec["model_path"]).exists():
            missing.append(spec["model_path"])
        if mp:
            known_dirs.add(str(Path(mp).parent).lower())
        if switching and target == "text":
            state = "loading" if cur_script == spec["script"] else "unloading"
        elif st.get("mode") == "text":
            state = "ready" if cur_script == spec["script"] else "unloaded"
        elif st.get("mode") == "image":
            state = "unloaded"
        elif switching and target == "image":
            state = "unloading" if cur_script == spec["script"] else "unloaded"
        elif st.get("mode") == "error":
            state = "error"
        else:
            state = "unloaded"
        text.append({
            "id": pid, "name": spec["name"], "note": spec["note"],
            "script": spec["script"], "model_path": mp,
            "installed": installed, "switchable": installed and not missing,
            "missing": missing,
            "bytes": sum(f["bytes"] for f in files),
            "files": [{"name": f["name"], "bytes": f["bytes"]} for f in files],
            "loaded": state == "ready", "state": state,
        })
    text += _scan_extra_models(known_dirs)
    # 图像模型：工作流里的 unet_name 就是真权重
    img = []
    try:
        tpl = json.loads((ROOT / CFG["comfy"]["workflow"]).read_text(encoding="utf-8"))
        unet = ""
        for node in tpl.values():
            if node.get("class_type") == "MOSSImageUNETLoader":
                unet = (node.get("inputs") or {}).get("unet_name") or ""
                break
    except Exception:
        unet = ""
    if unet:
        if switching and target == "image":
            istate = "loading"
        elif st.get("mode") == "image":
            istate = "ready"
        elif switching and target == "text":
            istate = "unloading"
        elif st.get("mode") == "error":
            istate = "error"
        else:
            istate = "unloaded"
        img.append({"id": "moss-image", "name": model_version() or Path(unet).stem,
                    "note": "ComfyUI 工作流权重（%s）" % unet, "engine": "ComfyUI",
                    "installed": True, "switchable": False,
                    "loaded": istate == "ready", "state": istate,
                    "files": [{"name": unet, "bytes": None}]})
    return {
        "ok": True,
        "text": text,
        "image": img,
        "current": {"text_script": cur_script,
                    "mode": st.get("mode"), "switching": switching, "target": target},
        "switching": dict(MODEL_SWITCH),
        "policy": {"switch": "换文本模型要重启 llama-server（约 20–60 秒），"
                             "有任务在跑或排队时不允许",
                   "protect": "手动切换也遵守当前任务保护"},
    }


async def h_models(request):
    inv = model_inventory()
    try:
        inv["image_models"] = media_gen.image_models(sys.modules[__name__])
    except Exception as e:
        log("附加 image_models 失败：%r" % (e,))
    return web.json_response(inv)


async def h_image_models(request):
    d = {"ok": True}
    d.update(media_gen.image_models(sys.modules[__name__]))
    return web.json_response(d)


async def h_models_switch(request):
    """POST /api/models/switch {id} —— 换文本模型预设（跑 _switch_model.py --restart）。"""
    try:
        body = await request.json()
    except Exception:
        body = {}
    mid = (body.get("id") or "").strip()
    if mid not in MODEL_PRESETS:
        return web.json_response({"ok": False, "error": "E_MODEL",
                                  "message": "只能切到：%s" % "、".join(MODEL_PRESETS)}, 400)
    if MODEL_SWITCH["active"]:
        return web.json_response({"ok": False, "error": "E_BUSY",
                                  "message": "已经有一个模型切换在进行"}, 409)
    cur_script = ((CFG.get("modes") or {}).get("text") or {}).get("start") or ""
    if cur_script == MODEL_PRESETS[mid]["script"]:
        return web.json_response({"ok": True, "started": False, "message": "已经是这个模型"})
    if MODE_STATE.get("mode") != "text" or MODE_STATE.get("switching"):
        return web.json_response({"ok": False, "error": "E_MODE",
                                  "message": "现在不是文本引擎（%s）。先切回文本引擎再换模型。"
                                             % MODE_STATE.get("mode")}, 409)
    busy = _queue_busy_reason()
    if busy:
        return web.json_response({"ok": False, "error": "E_BUSY", "message": busy}, 409)
    # ★ 切换前把脚本里的每个权重路径都核对一遍：缺文件就拒绝，
    #   否则会「先把正在跑的模型停掉，再启动失败」→ PC 上一个模型都没有（2026-12-06 实测）。
    missing = [p for p in _script_paths(MODEL_PRESETS[mid]["script"]) if not Path(p).exists()]
    if MODEL_PRESETS[mid].get("model_path") and not Path(MODEL_PRESETS[mid]["model_path"]).exists():
        missing.append(MODEL_PRESETS[mid]["model_path"])
    if missing:
        return web.json_response(
            {"ok": False, "error": "E_FILES",
             "message": "启动脚本 %s 里的模型文件不存在：%s。已拒绝切换（不动正在跑的模型）。"
                        % (MODEL_PRESETS[mid]["script"], "；".join(missing))}, status=409)
    script = ROOT / "_switch_model.py"
    if not script.exists():
        return web.json_response({"ok": False, "error": "E_NOSCRIPT",
                                  "message": "PC 上没有 _switch_model.py，无法从手机切换"}, 500)
    # 失败时要回滚到「切换前那个预设」：按启动脚本反查它的 id
    prev_id = None
    for _pid, _spec in MODEL_PRESETS.items():
        if _spec["script"] == cur_script:
            prev_id = _pid
            break
    MODEL_SWITCH.update({"active": True, "target": mid, "phase": "准备中", "progress": 3,
                         "started_at": time.time(), "error": "", "log": []})

    async def _run():
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, str(script), mid, "--restart",
                cwd=str(ROOT), stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT)
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                txt = line.decode("utf-8", "replace").strip()
                if not txt:
                    continue
                MODEL_SWITCH["log"] = (MODEL_SWITCH["log"] + [txt])[-12:]
                if "停止" in txt:
                    MODEL_SWITCH.update({"phase": "停止当前模型", "progress": 15})
                elif "启动" in txt:
                    MODEL_SWITCH.update({"phase": "加载新模型", "progress": 40})
                elif "就绪" in txt:
                    MODEL_SWITCH.update({"phase": "模型已就绪，校验中", "progress": 85})
                elif "自检通过" in txt:
                    MODEL_SWITCH.update({"phase": "完成", "progress": 100})
                elif txt.startswith("!!"):
                    MODEL_SWITCH["error"] = txt
            rc = await proc.wait()
            if rc == 0:
                # 配置被脚本改了：把内存里的 CFG 换成新的，否则下次切引擎会用旧脚本
                try:
                    global CFG
                    CFG = load_cfg()
                except Exception as e:
                    log("模型切换后重载配置失败：%r" % e)
                _RUNTIME_CACHE["at"] = 0.0
                MODEL_SWITCH.update({"phase": "完成", "progress": 100, "error": ""})
                log("文本模型已切换到 %s" % mid)
            else:
                err = MODEL_SWITCH["error"] or ("切换脚本退出码 %d" % rc)
                log("文本模型切换失败 rc=%d：%s" % (rc, err))
                # ★ 失败必须回滚：脚本已经把旧模型停了，不拉回来 PC 就没有文本模型
                if prev_id:
                    MODEL_SWITCH.update({"phase": "失败，正在回滚到 %s" % prev_id,
                                         "error": err, "progress": 60})
                    try:
                        p2 = await asyncio.create_subprocess_exec(
                            sys.executable, str(script), prev_id, "--restart",
                            cwd=str(ROOT), stdout=asyncio.subprocess.PIPE,
                            stderr=asyncio.subprocess.STDOUT)
                        out2 = await p2.stdout.read()
                        rc2 = await p2.wait()
                        try:
                            CFG = load_cfg()
                        except Exception:
                            pass
                        _RUNTIME_CACHE["at"] = 0.0
                        tail = (out2.decode("utf-8", "replace").strip().splitlines() or [""])[-1]
                        MODEL_SWITCH.update({
                            "phase": "已回滚到 %s" % prev_id if rc2 == 0 else "回滚也失败了",
                            "error": err + ("；已回滚到 %s（%s）" % (prev_id, tail) if rc2 == 0
                                            else "；回滚失败 rc=%d，请手动跑 _switch_model.py" % rc2)})
                        log("模型切换回滚 %s rc=%d" % (prev_id, rc2))
                    except Exception as e:
                        MODEL_SWITCH.update({"phase": "回滚异常",
                                             "error": err + "；回滚异常：%r" % e})
                else:
                    MODEL_SWITCH.update({"phase": "失败", "error": err})
        except Exception as e:
            MODEL_SWITCH.update({"phase": "异常", "error": "%s: %s" % (type(e).__name__, e)})
            log("模型切换异常：%r" % e)
        finally:
            MODEL_SWITCH["active"] = False

    asyncio.ensure_future(_run())
    return web.json_response({"ok": True, "started": True, "target": mid,
                              "switching": dict(MODEL_SWITCH)})


def _queue_busy_reason():
    """有任务在跑/在排队时的说明（没有就返回空串）。"""
    try:
        if tasks_mod and tasks_mod.Q:
            c = tasks_mod.counts()
            if c.get("running"):
                return "有任务正在执行（%d 个），等它结束再切换" % c["running"]
            if c.get("waiting"):
                return "队列里还有 %d 个任务在等，先让它们跑完" % c["waiting"]
    except Exception:
        pass
    if any(j.get("status") == "running" for j in _AGENT_JOBS.values()):
        return "有对话任务在后台跑，等它结束再切换"
    return ""


def _blocking_prestop(spec):
    """切换时的"停止"阶段全是阻塞调用（taskkill / netstat），
    必须放进线程跑（asyncio.to_thread），否则会把事件循环卡住，
    导致 POST /api/mode 迟迟不返回 —— 手机端就表现为"点了没反应"。
    实测：不挪的话 POST 要 2.7s，挪了之后 <0.3s。"""
    stopped = []
    for name in spec.get("stop_images") or []:
        stopped += _kill_image(name)
    allowed = {str(x).lower() for x in (spec.get("stop_images") or [])}
    allowed |= {"python.exe", "pythonw.exe"}
    for port in spec.get("stop_ports") or []:
        pid = _port_pid(int(port))
        if pid:
            img = _image_of_pid(pid)
            if img not in allowed:
                log("端口 %s 的 pid=%s 镜像=%r 不在可停名单，拒绝误杀" % (port, pid, img))
                continue
            try:
                subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"],
                               capture_output=True, timeout=20, creationflags=0x08000000)
                stopped.append("pid %d(:%s)" % (pid, port))
            except Exception:
                pass
    return stopped


def _phase(text, pct=None, detail=None):
    """更新切换阶段，给手机端显示细粒度进度。

    用户要求（2026-12-02）：切换是重体力活，不能让界面干转圈，要明确告诉
    现在在干什么（"正在清理 Qwen 显存 → 正在加载 MOSS 权重 → 渲染中"）。
    这里把 phase/progress/detail 一起写进 MODE_STATE，GET /api/mode 透传。
    """
    st = MODE_STATE
    st["phase"] = text
    if pct is not None:
        st["progress"] = max(0, min(100, int(pct)))
    if detail is not None:
        st["detail"] = detail
    log("  [切换进度 %s%%] %s%s" % (st.get("progress", 0), text,
                                   (" · " + str(detail)) if detail else ""))


def _vram_brief():
    """给进度提示用的一句显存现状。"""
    try:
        g = gpu_state()
        if not g:
            return ""
        return "显存 %d/%d MiB（空闲 %d）" % (g[0], g[1], g[1] - g[0])
    except Exception:
        return ""


async def switch_mode(mode, engine=None, reason="switch_mode"):
    """四模型工作区切换（text / image，image 可带 engine=moss|qwen21|h3）。

    真正的互斥、显存预算、释放/拉起、状态发布都在 gpu_arbiter.GpuArbiter。
    保留本函数名与返回形状，供旧调用点/测试兼容。
    """
    modes = CFG.get("modes") or {}
    if mode not in modes:
        return {"ok": False, "error": "E_MODE", "message": "未知模式 %s" % mode}
    return await _arb().switch(mode, engine=engine, reason=reason)


# ---------------------------------------------------------------- HTTP 接口


# ---------------------------------------------------------------- 模式切换状态机
# 2026-12-02 加：切换要 50-80 秒，同步接口会让手机端像死机。
# 改成后台任务 + 轮询进度（手机端每 2 秒 GET /api/mode）。
MODE_STATE = {
    "mode": None,          # 'text' | 'image' | 'switching'
    "target": None,        # 切换中的目标模式
    "phase": "",           # 人话阶段描述
    "progress": 0,         # 0-100 粗估进度（给手机端画进度条）
    "detail": "",          # 补充信息（显存现状之类）
    "started_at": 0.0,
    "finished_at": 0.0,
    "error": None,
    "last_stopped": [],
}
# 切换卡死判定：超过这个秒数还停在 switching，就当作失败并解锁
def env_int(name, default):
    """读整数环境变量；变量不存在、是空串或不是数字都用默认值。

    2026-12-07 实测踩到：PowerShell 里 `$env:X = $null` 在 Windows PowerShell 上会留下
    一个**空串**环境变量，`int("")` 直接抛 ValueError → wb_api 起不来。用这个包一层。
    """
    v = os.environ.get(name)
    if v is None or not str(v).strip():
        return default
    try:
        return int(str(v).strip())
    except Exception:
        log("环境变量 %s=%r 不是整数，用默认值 %s" % (name, v, default))
        return default


def patch_proactor_accept():
    """★ 2026-12-07 实测事故：Python 3.10 的 proactor 在 accept 抛 OSError 时会**关掉监听 socket**。

    源码位置 `<PYTHON_DIR>\\lib\\asyncio\\proactor_events.py:842-849`：
        except OSError as exc:
            ...
            sock.close()          # ← 监听 socket 没了，之后进程还活着但端口不再监听
    触发条件非常日常：客户端连上后立刻断开（手机 App 被 force-stop，隧道那一段 RST）
    → AcceptEx 返回 WinError 64「指定的网络名不再可用」。
    实测：`adb shell am force-stop com.local.workbench` 之后几秒内，8210 就从 LISTENING 消失，
    netstat 只剩已建立的连接；手机端表现是永远「重连中」，而 PC 上进程还在、没有任何报错。

    修法：把 `_start_serving` 换成「出错不关监听 socket、延时后重新挂 accept」的版本。
    只覆盖非 SSL（我们这条链路是 Caddy 终止 TLS → ssh 隧道 → 本机明文）；SSL 仍走原版。
    任何异常都不让本函数抛（补丁失败就退回 stdlib 行为，不能因此起不来）。
    """
    try:
        from asyncio import proactor_events as _pe
        from asyncio import exceptions as _exc
        # 真正的类在 windows_events.ProactorEventLoop（proactor_events 里只有 BaseProactorEventLoop）
        try:
            from asyncio import windows_events as _we
            _cls = _we.ProactorEventLoop
        except Exception:
            _cls = _pe.BaseProactorEventLoop

        if getattr(_cls, "_wb_patched", False):
            return True
        _orig = _cls._start_serving

        def _start_serving(self, protocol_factory, sock, sslcontext=None, server=None,
                           backlog=100, ssl_handshake_timeout=None):
            if sslcontext is not None:
                return _orig(self, protocol_factory, sock, sslcontext=sslcontext, server=server,
                             backlog=backlog, ssl_handshake_timeout=ssl_handshake_timeout)
            state = {"fails": 0, "last_err": 0.0}

            def loop(f=None):
                try:
                    if f is not None:
                        conn, addr = f.result()
                        protocol = protocol_factory()
                        self._make_socket_transport(conn, protocol, extra={"peername": addr})
                    if self.is_closed():
                        return
                    f = self._proactor.accept(sock)
                    state["fails"] = 0
                except OSError as exc:
                    if sock.fileno() == -1:
                        return                      # 正常关闭流程
                    state["fails"] += 1
                    delay = min(5.0, 0.2 * (2 ** min(state["fails"] - 1, 5)))
                    log("accept 出错（%s），监听 socket 保留，%.1fs 后重试（第 %d 次）"
                        % (exc, delay, state["fails"]))
                    self.call_later(delay, loop)
                    return
                except _exc.CancelledError:
                    sock.close()
                    return
                except Exception as exc:            # 其它异常也不能把监听 socket 关掉
                    state["fails"] += 1
                    state["last_err"] = time.monotonic()
                    log("accept 异常（%r），监听 socket 保留，1s 后重试" % (exc,))
                    self.call_later(1.0, loop)
                    return
                else:
                    self._accept_futures[sock.fileno()] = f
                    f.add_done_callback(loop)

            self.call_soon(loop)

        _cls._start_serving = _start_serving
        _cls._wb_patched = True
        log("已打 accept 容错补丁（监听 socket 不会因一次异常连接被关掉）")
        return True
    except Exception as e:
        log("accept 容错补丁装载失败（退回 stdlib 行为）：%r" % (e,))
        return False


MODE_STUCK_SEC = env_int("WB_MODE_STUCK_SEC", 360)


def _mode_snapshot():
    st = MODE_STATE
    now = time.time()
    elapsed = round(now - st["started_at"], 1) if st["started_at"] else 0
    # 卡死自愈：切换超过 MODE_STUCK_SEC 还没结束，判定为失败并解锁，
    # 否则 mode 会永远停在 switching，之后的切换请求全被拒（死锁）。
    if st["mode"] == "switching" and elapsed > MODE_STUCK_SEC:
        arb = ARBITER
        really_switching = bool(arb is not None and arb._switching)
        if really_switching:
            # 真实切换仍在跑（wait_sec 可到 900s）：不伪造超时，也不改状态（SW-06）
            pass
        else:
            # 只是状态残留、没有真实切换任务 → 收敛到 error，可重试
            log("模式状态停在 switching 但无真实切换任务 %.0fs，判定失败并解锁" % elapsed)
            st.update({"mode": "error", "target": None,
                       "error_code": "E_TIMEOUT",
                       "error": "切换超时（%.0fs），已解锁可重试" % elapsed,
                       "phase": "切换超时"})
    return {
        "mode": st["mode"],
        "target": st["target"],
        "phase": st["phase"],
        "progress": int(st.get("progress") or 0),
        "detail": st.get("detail") or "",
        "elapsed_sec": elapsed,
        "switching": st["mode"] == "switching",
        "error": st["error"],
        # ★ 评审 B-F5：真实错误码（E_RAM/E_START/E_MODE/…）单独给一个字段，
        #   客户端按码处理（可重试 / 要切模式 / 显存不足），不用去猜中文散文。
        "error_code": st.get("error_code") or "",
        "observed": st.get("observed") or "",
        "last_stopped": st["last_stopped"],
        # ComfyUI 是否"常驻但模型已卸"——新版策略下的正常状态，
        # 让手机端能显示「ComfyUI 待用（不占显存）」
        "comfy_idle": bool(st.get("comfy_idle")),
        # 「保持出图模式」：到期前空闲巡看不回切（2026-12-03 加）
        "hold_until": round(_IDLE.get("hold_until", 0.0), 1),
        "hold_remaining": max(0, int(_IDLE.get("hold_until", 0.0) - time.time())),
    }


async def _do_switch(target, engine=None):
    """后台执行切换：只调用仲裁器（它负责进度/状态发布/失败收敛）。返回结果 dict。"""
    try:
        res = await _arb().switch(target, engine=engine, reason="do_switch")
        log("模式切换 -> %s：ok=%s %s" % (target, res.get("ok"), res.get("message") or ""))
        return res
    except asyncio.CancelledError:
        st = MODE_STATE
        st.update({"mode": "error", "target": None, "phase": "已取消",
                   "error_code": "E_CANCELLED", "error": "切换已取消", "finished_at": time.time()})
        raise
    except Exception as e:
        MODE_STATE.update({"mode": "error", "target": None,
                           "error": "%s: %s" % (type(e).__name__, e),
                           "error_code": "E_SWITCH", "phase": "切换异常",
                           "finished_at": time.time()})
        log("模式切换异常：%r" % (e,))
        return {"ok": False, "error": "E_SWITCH", "message": str(e)}


async def _refresh_mode_idle():
    """只做观测（不覆盖仲裁器维护的权威状态）。返回 (comfy_up, llm_up) 或 None(切换中)。"""
    st = MODE_STATE
    arb = ARBITER
    if st.get("mode") == "switching" or (arb is not None and arb._switching):
        return None
    c_up = l_up = h_up = False
    try:
        async with aiohttp.ClientSession() as sess:
            c_up, _ = await comfy_alive(sess)
            l_up, _ = await llm_alive(sess)
    except Exception:
        pass
    try:
        h_up = await media_gen._probe("http://127.0.0.1:8191", timeout=2)
    except Exception:
        h_up = False
    if l_up:
        observed = "text"
    elif c_up or h_up:
        observed = "image"
    else:
        observed = "none"
    st["observed"] = observed
    # 只有没有权威状态（None/none/unknown）且没有租约时才补写；error 保留给用户看清（SW-14）
    if arb is not None:
        leased = arb.has_lease()
    else:
        leased = False
    if not leased and st.get("mode") in (None, "none", "unknown"):
        st["mode"] = observed
        if observed == "image" and not _IDLE.get("last_image_at"):
            _IDLE["last_image_at"] = time.time()
    st["comfy_idle"] = bool(l_up and c_up)
    return c_up, l_up


async def h_mode_get(request):
    """当前模式 + 切换进度（手机端每 2 秒轮询它）。"""
    probed = await _refresh_mode_idle()
    if probed is None:
        async with aiohttp.ClientSession() as s:
            c_up, _ = await comfy_alive(s)
            l_up, _ = await llm_alive(s)
    else:
        c_up, l_up = probed
    try:
        h3_up = await media_gen._probe("http://127.0.0.1:8191", timeout=2)
    except Exception:
        h3_up = False
    g = gpu_state()
    snap = _mode_snapshot()
    return web.json_response(dict({
        "ok": True,
        "comfy_up": c_up, "llm_up": l_up,
        "ram_free_mb": ram_free_mb(),
        "gpu": ({"used_mb": g[0], "total_mb": g[1], "free_mb": g[1] - g[0]} if g else None),
        "both_up": bool(c_up and l_up),
        "h3_up": bool(h3_up),
        "arbiter": (_arb().status() if ARBITER is not None else None),
        "modes": [m for m in (CFG.get("modes") or {}).keys()
                  if not m.startswith("_") and m != "default"],
        # ★ 2026-12-06：设备监控的真实指标 + 队列计数 + 模型切换进度
        "sys": sys_info(),
        "queue": (tasks_mod.counts() if (tasks_mod is not None and tasks_mod.Q is not None) else None),
        "model_switch": dict(MODEL_SWITCH),
    }, **snap))


_MODE_UI = """<!doctype html>
<html lang="zh"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>模式切换</title>
<style>
:root{color-scheme:dark}
body{margin:0;padding:18px;font-family:system-ui,-apple-system,"PingFang SC",sans-serif;
background:#111;color:#eee}
h1{font-size:19px;margin:0 0 14px}
.card{background:#1c1c1e;border-radius:14px;padding:14px 16px;margin-bottom:14px}
.kv{display:flex;justify-content:space-between;font-size:15px;padding:4px 0;color:#bbb}
.kv b{color:#fff;font-weight:600}
.btns{display:grid;grid-template-columns:1fr 1fr;gap:12px}
button{border:0;border-radius:14px;padding:20px 0;font-size:17px;font-weight:700;
color:#fff;background:#2c2c2e;transition:.15s}
button:active{transform:scale(.97)}
button.on{background:#0a84ff}
button.busy{opacity:.45}
#msg{font-size:14px;color:#8e8e93;min-height:20px;margin-top:12px;line-height:1.5}
</style></head><body>
<h1>本机模型 · 切换</h1>
<div class="card">
  <div class="kv">当前模式 <b id="mode">…</b></div>
  <div class="kv">文本模型 <b id="llm">…</b></div>
  <div class="kv">出图模型 <b id="comfy">…</b></div>
  <div class="kv">显存空闲 <b id="vram">…</b></div>
  <div class="kv">进度 <b id="phase">…</b></div>
</div>
<div class="btns">
  <button id="btext" onclick="go('text')">文本<br><span style="font-size:12px;font-weight:400">qwen4</span></button>
  <button id="bimage" onclick="go('image')">出图<br><span style="font-size:12px;font-weight:400">MOSS-Image</span></button>
</div>
<div id="msg">切换要 15 秒到 2 分钟，页面会自己刷新状态，别关。</div>
<script>
const TOKEN = "__TOKEN__";
const A = location.origin;
let busy = false;
function set(id,v){document.getElementById(id).textContent=v}
function coloring(m){
  document.getElementById('btext').classList.toggle('on', m==='text');
  document.getElementById('bimage').classList.toggle('on', m==='image');
}
async function poll(){
  try{
    const r = await fetch(A+'/api/mode',{headers:{'X-WB-Token':TOKEN}});
    const d = await r.json();
    set('mode', d.switching ? ('切换中 → '+(d.target||'')) : (d.mode||'?'));
    set('llm', d.llm_up?'运行中':'已停止');
    set('comfy', d.comfy_up?'运行中':'已停止');
    set('vram', d.gpu? (d.gpu.free_mb+' MB') : '—');
    set('phase', d.phase||'—');
    coloring(d.mode);
    const b = d.switching || busy;
    document.getElementById('btext').disabled = b;
    document.getElementById('bimage').disabled = b;
    document.getElementById('btext').classList.toggle('busy', b);
    document.getElementById('bimage').classList.toggle('busy', b);
    if(d.error){ set('msg', '失败：'+d.error); }
    else if(!d.switching && d.mode){ set('msg', d.mode==='text'?'文本模型就绪，可以聊天了':'出图模型就绪，可以生成图片了'); }
  }catch(e){ set('msg','连不上电脑：'+e.message); }
}
async function go(m){
  if(busy) return; busy = true;
  set('msg','正在切换到'+ (m==='text'?'文本':'出图') +'模式…');
  try{
    const r = await fetch(A+'/api/mode',{method:'POST',
      headers:{'X-WB-Token':TOKEN,'Content-Type':'application/json'},
      body:JSON.stringify({mode:m})});
    const d = await r.json();
    if(!d.ok) set('msg','发起失败：'+(d.message||d.error||''));
  }catch(e){ set('msg','发起失败：'+e.message); }
  busy = false; poll();
}
poll(); setInterval(poll, 2000);
</script></body></html>
"""


async def h_mode_ui(request):
    """手机用的极简切换页：/ui/mode?token=<令牌>（t= 也认）"""
    tok = request.query.get("token") or request.query.get("t") or ""
    if not _token_ok(tok):
        return web.Response(text="token 不对：地址后面要带 ?t=<令牌>", status=401)
    return web.Response(text=_MODE_UI.replace("__TOKEN__", tok),
                        content_type="text/html", charset="utf-8")


async def h_mode_post(request):
    """发起切换：**立即返回**，真正的停/启在后台跑。

    手机端拿到 {started:true, target} 之后轮询 GET /api/mode 看进度。
    重复点击不会叠加：已有切换任务在跑时直接返回当前状态。
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    mode = (body.get("mode") or "").strip()
    if mode not in ("text", "image"):
        return web.json_response({"ok": False, "error": "E_MODE",
                                  "message": "mode 只能是 text 或 image"}, status=400)

    # ★ 2026-12-06 外部审计：切出图模式会**停掉 llama-server**，正在跑的对话任务
    #   会被直接腰斩（任务还在后台，模型没了 → 吐一半失败）。有任务在跑就不许切。
    _running_jobs = [j for j in _AGENT_JOBS.values() if j.get("status") == "running"]
    if mode == "image" and _running_jobs:
        return web.json_response(
            {"ok": False, "error": "E_BUSY",
             "message": "有对话任务在后台跑（已生成 %d 字），等它结束再切出图模式"
                        % len(_running_jobs[0].get("text") or "")}, status=409)

    # ★ 2026-12-06：统一队列里有任务正在执行 → 手动切换也要让路。
    #   设计方案 §3.5：「手动切换也必须遵守当前任务保护规则，不能绕过统一调度」。
    if tasks_mod is not None and tasks_mod.Q is not None:
        _qc = tasks_mod.counts()
        if _qc.get("running") or _qc.get("waiting") or tasks_mod.Q.current:
            return web.json_response(
                {"ok": False, "error": "E_BUSY",
                 "message": "有任务正在执行或排队（%d 个），等它结束再切换引擎"
                            % (int(_qc.get("running") or 0) + int(_qc.get("waiting") or 0))},
                status=409)
    # ★ 2026-12-30（SW-07）：直连影像任务（无队列降级路径也走这里）通过 JOBS 登记。
    #   只有仲裁器知道真实占用：有任何租约/独占就拒，不再由各入口各写一份不完整守卫。
    _arb_now = _arb()
    if _arb_now.has_lease():
        if MODE_STATE.get("mode") == mode and not _arb_now._switching:
            # 目标就是当前模式（例如正在出图时又点「出图」）：幂等返回，不报忙
            return web.json_response(dict({"ok": True, "started": False,
                                           "message": "已经是%s模式" % mode},
                                          **_mode_snapshot()))
        return web.json_response(
            {"ok": False, "error": "E_BUSY",
             "message": "还有任务占用 GPU：%s；等它结束再切换引擎" % _arb_now.busy_reason()},
            status=409)
    _running_img = [j for j in JOBS.values() if j.get("state") in ("running", "queued")]
    if _running_img and mode != MODE_STATE.get("mode"):
        return web.json_response(
            {"ok": False, "error": "E_BUSY",
             "message": "有影像任务正在执行/排队（%d 个），等它结束再切换引擎" % len(_running_img)},
            status=409)

    # 不在 POST 里做端口探测：那是阻塞式的，会把响应拖到 2 秒以上（实测 2.25s）。
    # 状态由 GET /api/mode 维护（手机端本来就每 2 秒轮询它）；这里只读已知状态。
    # 先取一次快照：它会做「卡死自愈」（switching 超时自动判失败并解锁），
    # 所以下面的判断用的是自愈后的真实状态，不会被卡死的 switching 永久拒绝。
    _mode_snapshot()
    st = MODE_STATE
    if st["mode"] == "switching":
        return web.json_response(dict({"ok": True, "started": False,
                                       "message": "已有切换在进行中"},
                                      **_mode_snapshot()))
    if st["mode"] == mode:
        return web.json_response(dict({"ok": True, "started": False,
                                       "message": "已经是%s模式" % mode},
                                      **_mode_snapshot()))

    task = asyncio.ensure_future(_do_switch(mode))
    # 不再等后台任务（哪怕 0.2s 也会让响应变慢）：立刻返回，客户端去轮询进度
    return web.json_response(dict({"ok": True, "started": True, "target": mode,
                                   "mode": "switching", "switching": True,
                                   "phase": "已发起切换", "elapsed_sec": 0,
                                   "error": None, "last_stopped": []}))


# ---------------------------------------------------------------- 链路自检（2026-12-10）
# 手机端有三条入口：公网 TLS（example.com:8443 → VPS → SSH 反向隧道 → wb_pubproxy）、
# Tailscale（100.64.0.1:8210，tailscale serve 裸 TCP 转发到回环）、手填。
# /api/health 带一份**缓存的**自检结果，手机端切线路时能直接看哪条活着。
# 自检在后台每 60 秒跑一次，health 本身只读缓存 —— health 仍是最轻的（手机拿它预热连接）。
_LINKS = {"checked_at": None, "tailnet": None, "tailnet_peers": None, "public": None}
_LINKS_TASK = {"t": None}
_LINKS_INTERVAL = 60.0
# 2026-12-30 基准采集：每次公网探测的耗时/状态/落点机房（CF-Ray 尾缀）留在 _PROBE_META 里
_PROBE_META = {"ok": None, "ms": None, "status": None, "colo": "", "err": ""}
_PUBLIC_ATTEMPTS = {"n": 0}
_TM_PREV = {}
_CF_COLO = {"v": ""}
_BACKUP_TASK = {"t": None}
_BACKUP_CHECK_SEC = 6 * 3600
_BACKUP_KEEP = 14


async def _backup_loop():
    """v2.0 WP-06：长期驻留时也保证每日在线备份（启动时已立即检查过一次）。"""
    while True:
        await asyncio.sleep(_BACKUP_CHECK_SEC)
        try:
            if tasks_mod is not None and tasks_mod.instance_lock_held():
                await asyncio.to_thread(tasks_mod.auto_backup_if_due, 24.0, _BACKUP_KEEP)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("定时备份巡检失败（不阻塞服务）：%r" % (e,))


def _probe_health(url, timeout):
    """打一次 /api/health?lite=1。绕开本机代理环境变量（实测 curl 会走代理 → 误判成不通）。

    2026-12-28：带一个自定义 UA —— 走 Cloudflare 时，Browser Integrity Check 会把
    默认的 Python-urllib UA 挡成 403（error 1010），自检会误报 public=false。

    2026-12-30：顺手把本次探测的耗时/状态/落点机房（CF-Ray 尾缀）写进 _PROBE_META，
    供 _links_refresh 落 perf 基准（返回值仍是 bool，行为不变）。
    """
    t0 = time.time()
    try:
        import ssl as _ssl
        ctx = _ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = _ssl.CERT_NONE
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ctx))
        req = urllib.request.Request(url, headers={"User-Agent": "wb-api-selfcheck/1.1"})
        with opener.open(req, timeout=timeout) as r:
            ray = (r.headers.get("cf-ray") or "")
            _PROBE_META.update({"ok": r.status == 200,
                                "ms": int(round((time.time() - t0) * 1000)),
                                "status": int(getattr(r, "status", 0) or 0),
                                "colo": ray.rsplit("-", 1)[-1] if ray else "",
                                "err": ""})
            return r.status == 200
    except Exception as e:
        try:
            _PROBE_META.update({"ok": False,
                                "ms": int(round((time.time() - t0) * 1000)),
                                "status": 0, "colo": "",
                                "err": (type(e).__name__ + ": " + str(e))[:100]})
        except Exception:
            pass
        return False


_TS_EXE_CACHE = {"v": ""}


def _tailscale_exe():
    """定位 tailscale CLI：环境变量 TAILSCALE_EXE → ProgramFiles 标准安装路径 → PATH。"""
    if _TS_EXE_CACHE["v"]:
        return _TS_EXE_CACHE["v"]
    import shutil as _shutil
    cands = []
    env_exe = (os.environ.get("TAILSCALE_EXE") or "").strip()
    if env_exe:
        cands.append(env_exe)
    pf = (os.environ.get("ProgramFiles") or "").strip() or ("C:" + os.sep + "Program Files")
    cands.append(os.path.join(pf, "Tailscale", "tailscale.exe"))
    pf86 = (os.environ.get("ProgramFiles(x86)") or "").strip()
    if pf86:
        cands.append(os.path.join(pf86, "Tailscale", "tailscale.exe"))
    w = _shutil.which("tailscale")
    if w:
        cands.append(w)
    found = next((c for c in cands if c and os.path.exists(c)), "")
    _TS_EXE_CACHE["v"] = found
    return found or None


def _probe_tailnet(timeout=5.0):
    """Tailscale 通路探测：读 tailscaled 的后端状态，**不再让本机 curl 自己的 tailnet IP**。

    2026-12-14 实测（本机）：访问 100.64.0.1:8210 时 TCP 2ms 就握手成功（tailscaled 接了），
    但 HTTP 永远 10 秒无响应 —— Windows 上「自己访问自己 tailnet IP」的 hairpin 走不通。
    旧实现用 _probe_health 探 tailnet，于是每 60 秒必报一次 False，日志反复刷
    「链路自检变化：tailnet True → False」，而服务端其实一直是好的（01:53 仍在正常认证）。
    手机端若照这个值切线路，就会被误报带着来回跳。

    现在改成读 `tailscale status --json`：
      BackendState == "Running" 且 Self.Online 为真 → 本机在 tailnet 里在线，serve 通道活着。
    返回 (ok, peers)：ok 为 None 表示「探测不出来」（CLI 缺失/超时/解析失败）——
    未知绝不写成 False，否则又是一次误报。
    """
    exe = _tailscale_exe()
    if not exe:
        return None, None
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW：别弹黑框
    try:
        p = subprocess.run([exe, "status", "--json"], stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=timeout, **kw)
        if p.returncode != 0:
            return None, None
        d = json.loads((p.stdout or b"").decode("utf-8", "replace") or "{}")
    except Exception as e:
        log("tailnet 探测失败（按未知处理）：%r" % e)
        return None, None
    self_info = d.get("Self") or {}
    ok = bool(d.get("BackendState") == "Running" and self_info.get("Online"))
    peers = sum(1 for v in (d.get("Peer") or {}).values() if v.get("Online"))
    return ok, peers


_LINK_PUBLIC_TIMEOUT = 15.0     # 2026-12-29：10s → 15s（公网隧道慢时别误判）


def _probe_public_link(url):
    """公网链路探测（2026-12-29 去抖）：单次失败重试 1 次；连续 2 次都失败才返回 False。

    用户反馈「链接不稳」：旧实现一次 10s 超时就翻 False，手机被误报带着来回切线路。
    现在一次抖动（首探失败、复探成功）不再算失败；首个成功立即返回 True（不要求连续成功）。
    """
    if _probe_health(url, _LINK_PUBLIC_TIMEOUT):
        _PUBLIC_ATTEMPTS["n"] = 1
        return True
    _PUBLIC_ATTEMPTS["n"] = 2
    return _probe_health(url, _LINK_PUBLIC_TIMEOUT)


def _tunnel_metrics():
    """2026-12-30：读本机 cloudflared 的 Prometheus 指标（127.0.0.1:20242），压成一行基准数。

    失败/端口没开返回 {}（不影响链路自检本体）。
    返回：ha（HA 连接数）、colos（当前注册到的边缘机房，逗号分隔）、
          req/err/c200/c401/c502（累计）+ d_req/d_err/d_502（与上一次采样的差值）。
    """
    try:
        with urllib.request.urlopen("http://127.0.0.1:20242/metrics", timeout=2) as r:
            txt = r.read().decode("utf-8", "replace")
    except Exception:
        return {}
    ha = None
    colos = []
    vals = {"req": 0, "err": 0, "c200": 0, "c401": 0, "c502": 0}
    try:
        for ln in txt.splitlines():
            if ln.startswith("cloudflared_tunnel_ha_connections "):
                ha = int(float(ln.rsplit(" ", 1)[1]))
            elif ln.startswith("cloudflared_tunnel_server_locations{") and ln.rstrip().endswith(" 1"):
                m = re.search(r'edge_location="([^"]+)"', ln)
                if m and m.group(1) not in colos:
                    colos.append(m.group(1))
            elif ln.startswith("cloudflared_tunnel_total_requests "):
                vals["req"] = int(float(ln.rsplit(" ", 1)[1]))
            elif ln.startswith("cloudflared_tunnel_request_errors "):
                vals["err"] = int(float(ln.rsplit(" ", 1)[1]))
            elif ln.startswith("cloudflared_tunnel_response_by_code{status_code=\"200\"") :
                vals["c200"] = int(float(ln.rsplit(" ", 1)[1]))
            elif ln.startswith("cloudflared_tunnel_response_by_code{status_code=\"401\"") :
                vals["c401"] = int(float(ln.rsplit(" ", 1)[1]))
            elif ln.startswith("cloudflared_tunnel_response_by_code{status_code=\"502\"") :
                vals["c502"] = int(float(ln.rsplit(" ", 1)[1]))
    except Exception:
        return {}
    prev = _TM_PREV or {}
    out = {"ha": ha, "colos": ",".join(colos), "req": vals["req"], "err": vals["err"],
           "c200": vals["c200"], "c401": vals["c401"], "c502": vals["c502"],
           "d_req": vals["req"] - int(prev.get("req", vals["req"])),
           "d_err": vals["err"] - int(prev.get("err", vals["err"])),
           "d_502": vals["c502"] - int(prev.get("c502", vals["c502"]))}
    _TM_PREV.clear()
    _TM_PREV.update({"req": vals["req"], "err": vals["err"], "c502": vals["c502"]})
    return out


def _links_refresh():
    cfg = CFG.get("links") or {}
    pub = (cfg.get("public") or "").strip()
    tn_ok, tn_peers = _probe_tailnet()
    res = {"checked_at": time.time(),
           "tailnet": tn_ok,
           "tailnet_peers": tn_peers,
           "public": _probe_public_link(pub.rstrip("/") + "/api/health?lite=1") if pub else None}
    if _LINKS.get("checked_at") is not None:
        for k in ("tailnet", "public"):
            # 已知 → 未知 / 未知 → 已知 不算「变化」：重启或 CLI 抖动不该刷假告警
            # public 已是去抖后的值：日志只在确认变化时出现（单次探测失败/重试不在日志里刷）
            if _LINKS.get(k) is None or res[k] is None:
                continue
            if _LINKS.get(k) != res[k]:
                log("链路自检变化：%s %s → %s（tailnet 在线 peer=%s）"
                    % (k, _LINKS.get(k), res[k], tn_peers))
    # 2026-12-30 基准采集：每 60s 一行 link_check（公网探测耗时/状态/落点机房 + 隧道指标）
    try:
        _km = dict(_tunnel_metrics())
        _km.update({"public": res["public"], "tailnet": tn_ok, "peers": tn_peers,
                    "attempts": _PUBLIC_ATTEMPTS["n"],
                    "ms": _PROBE_META.get("ms"), "status": _PROBE_META.get("status"),
                    "colo": _PROBE_META.get("colo"),
                    "probe_err": _PROBE_META.get("err") or ""})
        perf("link_check", **_km)
    except Exception:
        pass
    _LINKS.update(res)


async def _links_loop():
    # on_startup 早于 site.start()，第一次自检必须等监听端口真的起来，
    # 否则会把「还没监听」误判成「链路不通」（2026-12-10 实测：tailnet 先探 → false，public 后探 → true）。
    await asyncio.sleep(5.0)
    while True:
        try:
            await asyncio.to_thread(_links_refresh)
        except Exception as e:
            log("链路自检异常：%r" % e)
        await asyncio.sleep(_LINKS_INTERVAL)


async def h_health(request):
    # ★ 2026-12-10：手机端拿 /api/health 预热连接（空闲 >15 秒打一次），它必须一直最轻。
    #   ?lite=1 只回 {"ok":true}，连协议版本和链路自检都不算。
    if request.query.get("lite"):
        return web.json_response({"ok": True})
    # ★ 评审 B-F8：协议版本要可查。agent 的 SSE 事件协议版本 = agent.PROTOCOL_VERSION，
    #   /api/health 把它带出来，客户端/第三方能判断「我能不能读这个流」。
    return web.json_response({"ok": True, "service": "wb_api", "version": VERSION,
                              "protocol": getattr(agent_runner, "PROTOCOL_VERSION", ""),
                              "links": dict(_LINKS),
                              "time": time.time()})


_RUNTIME_CACHE = {"data": None, "at": 0.0}
_RUNTIME_TTL = 45.0


def runtime_summary(force=False):
    """给插件用的运行时模型摘要（**带缓存**）。

    为什么单独一个函数：`/api/status` 被手机插件频繁调用（每次刷新都打），
    而完整运行时信息要发 2 个 HTTP + 读启动脚本 + 扫磁盘文件，不能每次都算。
    这里 45s 缓存，且**任何异常都退回上次结果/空** —— 状态接口绝不能因此挂掉。

    插件拿它动态渲染：上下文上限、模型全名、n_ctx 提示、是否支持视觉。
    """
    now = time.time()
    if (not force and _RUNTIME_CACHE["data"] is not None
            and (now - _RUNTIME_CACHE["at"]) < _RUNTIME_TTL):
        return _RUNTIME_CACHE["data"]
    try:
        import tools as _tools
        ok, _text, raw = _tools.run_tool_for_model("get_runtime_info", {}, None)
        meta = raw.get("server_meta") or {}
        files = raw.get("model_files_on_disk") or []
        model_path = (raw.get("props") or {}).get("model_path") or ""
        # 模型全名从 GGUF 文件名还原：去掉 -00001-of-00002 与扩展名。
        # props.model_path 是 llama-server 自己报的加载路径，比配置里的 alias 可靠。
        name = os.path.basename(model_path) if model_path else ""
        if name:
            name = re.sub(r"-\d{5}-of-\d{5}(?=\.gguf$)", "", name)
            name = re.sub(r"\.gguf$", "", name, flags=re.I)
        out = {
            "ok": bool(ok),
            "alias": raw.get("alias"),
            "model_name": name or None,
            "model_path": model_path or None,
            "n_ctx": meta.get("n_ctx") or (raw.get("props") or {}).get("n_ctx"),
            "n_ctx_train": meta.get("n_ctx_train"),
            "n_params": meta.get("n_params"),
            "quant": meta.get("quant"),
            "gguf_bytes": meta.get("gguf_size_bytes"),
            "model_bytes_total": raw.get("model_bytes_total"),
            "model_files": [f.get("name") for f in files],
            "modalities": raw.get("input_modalities") or [],
            "vision": bool(raw.get("input_modalities")
                           and "image" in (raw.get("input_modalities") or [])),
            "llm_up": raw.get("llm_up", True),
            "start_script": (raw.get("start_script") or {}).get("script"),
            "reasoning_budget": (raw.get("start_script") or {}).get("reasoning_budget"),
            "text_mode_script": (raw.get("config") or {}).get("text_mode_script"),
        }
    except Exception as e:
        out = _RUNTIME_CACHE["data"] or {"ok": False, "error": str(e)[:160]}
    _RUNTIME_CACHE["data"] = out
    _RUNTIME_CACHE["at"] = now
    return out


async def h_status(request):
    out = {"ok": True, "service": "wb_api", "version": VERSION,
           "pc": {"host": request.host, "client": client_ip(request)},
           "comfy": {"base": CFG["comfy"]["base"], "up": False, "detail": ""},
           "llm": {"base": CFG["llm"]["base"], "model": CFG["llm"].get("model"),
                   "up": False, "detail": ""},
           "jobs": {"total": len(JOBS), "running": sum(1 for j in JOBS.values() if j["state"] == "running")}}
    # ★ 2026-12-04：给插件的运行时真值（模型全名/n_ctx/量化/模态/体积）。
    #   插件不再写死 16384 与「Qwen3.6」，全部从这里动态取。
    # 2026-12-30（OA-04）：runtime_summary(含 urlopen)、nvidia-smi、psutil 都可能慢；
    # 全部放线程，别在事件循环里同步等（/api/status 冷启动曾 ~1s，期间所有轮询停摆）。
    out["runtime"] = await asyncio.to_thread(runtime_summary)
    g = await asyncio.to_thread(gpu_state)
    if g:
        used, total, holders = g
        out["gpu"] = {"used_mb": used, "total_mb": total,
                      "free_mb": total - used,
                      "holders": [{"pid": h[0], "process": h[1], "mem": h[2]} for h in holders]}
    else:
        out["gpu"] = {"error": "nvidia-smi 无响应"}
    vok, vmsg = await asyncio.to_thread(vram_gate_cached)
    out["vram_gate"] = {"ok": vok, "message": vmsg,
                        "need_mb": int(CFG["comfy"].get("min_free_vram_mb", 6800))}
    # ★ 2026-12-06：CPU / RAM 总量 / GPU 利用率与温度（真实采集，见 sys_info）
    out["sys"] = await asyncio.to_thread(sys_info)
    _now = time.time()
    out["events"] = {
        "subscribers": len(_EVENT_SUBS),
        "ping_ttl": EVENTS_PING_TTL, "maxlife": EVENTS_MAXLIFE,
        # 每个订阅者一行：谁、连了多久、多久没心跳（排障和自测都靠它）
        "clients": [{"cid": (i.get("cid") or ""), "tag": (i.get("tag") or ""),
                     "age": round(_now - i.get("born", _now), 1),
                     "since_ping": round(_now - _EVENT_PING.get(i.get("cid") or "", i.get("born", _now)), 1)}
                    for i in _EVENT_SUBS.values()],
    }
    if tasks_mod is not None and tasks_mod.Q is not None:
        out["queue"] = tasks_mod.counts()
    out["model_switch"] = dict(MODEL_SWITCH)
    async with aiohttp.ClientSession() as s:
        up, detail = await comfy_alive(s)
        out["comfy"]["up"] = up
        out["comfy"]["detail"] = detail
        up, detail = await llm_alive(s)
        out["llm"]["up"] = up
        out["llm"]["detail"] = detail
    return web.json_response(out)


_CTX_CACHE = {"data": None, "at": 0.0}
_CTX_TTL = 5.0
# 2026-12-30：/slots 探活超时改为 60s 聚合一条（原来每次轮询都写一行，一天 700+ 行噪音）
_SLOTS_FAIL = {"at": 0.0, "n": 0}


async def ctx_usage():
    """真实上下文占用：取 llama-server 单槽位的 n_prompt_tokens。

    为什么是这个数：`-np 1` 只有一个槽位，n_ctx=131072 是窗口上限；
    真正吃进去的是**最近一次请求**的 prompt tokens（system+历史+工具输出）。
    空闲时保留上一轮的值，所以它是「上一轮实际用量」，不是估算。
    5 秒缓存：caps?lite=1 要维持 50ms 级响应，不能每次都等 /slots。
    """
    now = time.time()
    if _CTX_CACHE["data"] is not None and now - _CTX_CACHE["at"] < _CTX_TTL:
        return _CTX_CACHE["data"]
    out = None
    try:
        base = (CFG.get("llm") or {}).get("base") or "http://127.0.0.1:18102"

        def _probe():
            raw = urllib.request.urlopen(base.rstrip("/") + "/slots", timeout=1.5).read()
            return json.loads(raw)

        slots = await asyncio.to_thread(_probe)
        for s in (slots or []):
            win = int(s.get("n_ctx") or 0)
            used = s.get("n_prompt_tokens")
            if win and used is not None:
                used = int(used)
                out = {"window": win, "used": used,
                       "pct": round(used * 100.0 / win, 1),
                       "processing": bool(s.get("is_processing")),
                       "source": "llama-server /slots（单槽位实测）"}
                break
    except Exception as e:
        _sf = _SLOTS_FAIL
        _sf["n"] += 1
        _nw = time.time()
        if _nw - _sf["at"] >= 60.0:
            _md = (globals().get("MODE_STATE") or {}).get("mode") or "-"
            log("caps: /slots 取上下文失败 ×%d/60s mode=%s %r" % (_sf["n"], _md, e))
            perf("slots_fail", n=_sf["n"], mode=_md, err=repr(e)[:120])
            _sf["at"] = _nw
            _sf["n"] = 0
    _CTX_CACHE["data"] = out
    _CTX_CACHE["at"] = time.time()
    return out


async def h_caps(request):
    """GET /api/caps —— 手机端 UI 与 PC 后端的对齐契约。

    手机端照设计稿做界面时，先读这个接口：real 里是拿得到的真数据，
    absent 里是后端没有的字段（必须隐藏，禁止编造）。
    """
    g = gpu_state()
    gpu = ({"used_mb": g[0], "total_mb": g[1], "free_mb": g[1] - g[0]}
           if g else None)
    # 同 /api/mode：先按端口探一次，避免 mode 还是 null（手机端会当成「不知道」）。
    try:
        await _refresh_mode_idle()
    except Exception as e:
        log("caps: 模式探测失败 %r" % e)
    try:
        rt = await asyncio.to_thread(runtime_summary)
    except Exception as e:
        log("caps: runtime_summary 取失败 %r" % e)
        rt = {}
    snap = _mode_snapshot()
    try:
        snap["ram_free_mb"] = ram_free_mb()
    except Exception:
        pass
    try:
        ctx = await ctx_usage()
    except Exception as e:
        log("caps: 上下文占用取失败 %r" % e)
        ctx = None
    m = caps_mod.build(
        version=VERSION,
        protocol=getattr(agent_runner, "PROTOCOL_VERSION", ""),
        cfg=CFG, runtime=rt, gpu=gpu, mode_snap=snap, ctx=ctx,
        jobs_total=len(JOBS),
        jobs_running=sum(1 for j in JOBS.values() if j["state"] == "running"),
        sys=sys_info(),
        queue=(tasks_mod.counts() if (tasks_mod is not None and tasks_mod.Q is not None) else None),
        models=model_inventory())
    # ?lite=1：只回总览轮询要用的实时快照（约 400 字节，整包 10KB）。
    # 手机在 3 秒 RTT 的中继链路上轮询时，省下的是真金白银的等待时间。
    if request.query.get("lite") in ("1", "true", "yes"):
        return web.json_response({"ok": True, "generated": m["generated"],
                                  "now": m["now"]})
    return web.json_response(m)


# 客户端没给 system 时用的默认提示（2026-12-02 加，量化见 _probe_chatquality.py）
DEFAULT_SYSTEM = (
    "你是用户的私人助理，运行在他自己的电脑上。"
    "回答用中文，简洁直接，不要长篇铺陈。"
    "信息不足时先反问澄清，不要编造事实、日期或数字，不要写故事或角色扮演。"
)


def _inject_default_system(body, msgs):
    """客户端没给 system 就补一条默认的。返回 (body, msgs)。"""
    if body.get("system"):
        return body, msgs
    for m in (msgs or []):
        if m.get("role") == "system":
            return body, msgs
    body = dict(body)
    body["system"] = DEFAULT_SYSTEM
    return body, msgs


def _want_plain(body, request=None):
    """客户端要不要求「纯文本降级」（手机端还没开 markdown 渲染时的保险）。

    三种写法都认：请求体 {"plain": true}、?plain=1、头 X-Text-Format: plain。
    """
    try:
        if body and body.get("plain"):
            return True
        if request is not None:
            if str(request.query.get("plain", "")).lower() in ("1", "true", "yes"):
                return True
            if str(request.headers.get("X-Text-Format", "")).lower() == "plain":
                return True
    except Exception:
        pass
    return False


def _msgs_chars(msgs):
    """统计消息字符数。content 可能是字符串，也可能是多模态数组
    （[{"type":"text","text":...},{"type":"image_url",...}]）——后者不能直接 len()。"""
    total = 0
    for m in msgs:
        c = m.get("content")
        if isinstance(c, str):
            total += len(c)
        elif isinstance(c, list):
            for part in c:
                if isinstance(part, dict):
                    if part.get("type") == "text":
                        total += len(str(part.get("text") or ""))
                    elif part.get("type") == "image_url":
                        total += 1        # 图片按 1 计（真实 token 数由上游算）
                elif isinstance(part, str):
                    total += len(part)
    return total


# 允许从 PC 本地读图的目录（白名单，防止被当成任意文件读取器）
_IMG_ROOTS = [str(Path(r"<WB_ROOT>\state")),
              str(Path(r"<PLUGINS>\obsidian-migrate"))]
_IMG_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
_IMG_MAX_BYTES = 8 * 1024 * 1024


def _is_private_url(url):
    """URL 是否指向本机/回环 —— llama-server 会拒（400 host is not a public address）。"""
    if not isinstance(url, str):
        return False
    u = url.strip().lower()
    if not u.startswith(("http://", "https://", "file:")):
        return False
    try:
        host = u.split("://", 1)[1].split("/", 1)[0].rsplit("@", 1)[-1]
        host = host.split(":")[0].strip("[]")
    except Exception:
        return False
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1", "host.docker.internal")


def _inline_img_refs(msgs):
    """把 `/api/img/chat/<hash>` 短引用还原成 data URL —— **只在出站这一层**。

    ★ 2026-12-06 实测（用户手机端报 400 的直接原因）：llama-server 只认 data URL。
        · 本地绝对路径   → 500 `Invalid base64 value`
        · 相对引用       → 400 `Failed to load image or audio file`
        · data URL       → 正常
      第一轮发图时手机带的是 base64，所以能通；第二轮把历史一起回放，
      里面已经是短引用，于是整条请求被 llama-server 拒掉。
      磁盘上继续存短引用（会话文件不会重新膨胀），还原只发生在这里。

    文件丢失时降级成文字占位，别让一张坏图把整轮对话打 400。
    """
    n = 0
    for m in (msgs or []):
        c = m.get("content")
        if not isinstance(c, list):
            continue
        for i, part in enumerate(list(c)):
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            iu = part.get("image_url")
            url = (iu.get("url") if isinstance(iu, dict) else iu) or ""
            if not isinstance(url, str) or url.startswith("data:"):
                continue
            p = imgstore.to_local_path(url)      # 相对引用与绝对 URL 都认
            if not p:
                # ★ 2026-12-06：私有地址（127.0.0.1 / localhost）llama-server 一定拒
                #   （`host is not a public address`，400）；本地路径/相对路径则报
                #   `Invalid base64 value`（500）。这两种都先降级成文字占位，
                #   别让整轮对话挂掉；公网 http(s) 图仍原样留着让 llama-server 自己下。
                if _is_private_url(url) or not url.startswith(("http://", "https://")):
                    c[i] = {"type": "text", "text": "（一张历史图片已丢失）"}
                    log("历史图片引用不可用（已降级）：%s" % url)
                continue
            try:
                raw = open(p, "rb").read()
            except Exception as e:
                c[i] = {"type": "text", "text": "（一张历史图片读取失败）"}
                log("历史图片读取失败 %s: %r" % (p, e))
                continue
            mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                    ".webp": "image/webp", ".gif": "image/gif"}.get(
                        os.path.splitext(p)[1].lower(), "image/png")
            c[i] = {"type": "image_url",
                    "image_url": {"url": "data:%s;base64,%s"
                                         % (mime, base64.b64encode(raw).decode("ascii"))}}
            n += 1
    if n:
        log("已还原 %d 张历史图片为 base64（磁盘仍存短引用）" % n)
        if n > 12:
            log("⚠ 本轮携带 %d 张图，token 开销较大；考虑开新对话" % n)
    return n


def _expand_attachment(body):
    """把 body 里的图片附件挂到最后一条 user 消息上。支持多张。

    2026-12-02 加多图。实测 token 成本（_probe_image_tokens.py）：
        0 张 prompt=18
        1 张 1080x1600 → 1702 tokens（线性，每张 +1702）
        1 张降 768px  → 386 tokens
        1 张降 512px  → 196 tokens
    所以手机端会先降采样（长边 1024，约 700 token/张）再发。
    服务端这里再做一道**硬上限**，防别的客户端塞爆 16K 上下文。

    支持的入参（任选其一，可组合）：
        image_url  : 单个 data URL / http URL
        image_path : 单个本机路径
        images     : [{url} | {path} | "url" | "path", ...] 多张（新的）
        image_urls : ["url", ...] / image_paths: ["path", ...]
    """
    msgs = body.get("messages")

    # 收集所有待挂的 url（path 先转成 data url）
    urls = []

    def add_url(u):
        u = (u or "").strip()
        if u:
            urls.append(u)

    def add_path(pth):
        pth = (pth or "").strip()
        if not pth:
            return None
        try:
            p = Path(pth).expanduser().resolve()
        except Exception as e:
            return "图片路径无效：%s" % e
        if p.suffix.lower() not in _IMG_EXT:
            return "只支持 %s" % ", ".join(sorted(_IMG_EXT))
        allowed = any(str(p).lower().startswith(r.lower()) for r in _IMG_ROOTS)
        if not allowed:
            return ("出于安全只允许读这些目录下的图片：" + "、".join(_IMG_ROOTS)
                    + "（把图放进去或改用 image_url）")
        if not p.exists():
            return "文件不存在：%s" % p
        if p.stat().st_size > _IMG_MAX_BYTES:
            return "图片超过 8MB：%.1fMB" % (p.stat().st_size / 1048576)
        raw = p.read_bytes()
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".bmp": "image/bmp"}[p.suffix.lower()]
        add_url("data:%s;base64,%s" % (mime, base64.b64encode(raw).decode("ascii")))
        return None

    add_url(body.get("image_url"))
    if (body.get("image_path") or "").strip():
        e = add_path(body.get("image_path"))
        if e:
            return msgs, e

    for key in ("image_urls", "image_paths"):
        for v in (body.get(key) or []):
            if key == "image_urls":
                add_url(v)
            else:
                e = add_path(v)
                if e:
                    return msgs, e

    for item in (body.get("images") or []):
        if isinstance(item, str):
            if item.startswith("data:") or item.startswith("http"):
                add_url(item)
            else:
                e = add_path(item)
                if e:
                    return msgs, e
        elif isinstance(item, dict):
            if item.get("url"):
                add_url(item["url"])
            elif item.get("path"):
                e = add_path(item["path"])
                if e:
                    return msgs, e

    # 消息里已经带的 image_url 也算进上限
    existing = 0
    for m in (msgs or []):
        c = m.get("content")
        if isinstance(c, list):
            existing += sum(1 for x in c
                            if isinstance(x, dict) and x.get("type") == "image_url")

    if not urls:
        return msgs, None

    # 硬上限：手机端已经限 4 张，这里留点余量给别的客户端，但绝不放开
    max_imgs = int(CFG.get("defaults", {}).get("max_images", 6))
    if existing + len(urls) > max_imgs:
        log("图片数量超限：已有 %d + 新增 %d > %d" % (existing, len(urls), max_imgs))
        urls = urls[:max(0, max_imgs - existing)]
        if not urls:
            return msgs, "图片太多：一条消息最多 %d 张（16K 上下文限制）" % max_imgs

    if not msgs:
        return msgs, "messages 不能为空"

    # 找到最后一条 user 消息，把它变成多模态
    idx = len(msgs) - 1
    while idx >= 0 and msgs[idx].get("role") != "user":
        idx -= 1
    if idx < 0:
        return msgs, "没有 user 消息可挂图片"

    old = msgs[idx].get("content")
    parts = []
    if isinstance(old, str):
        if old.strip():
            parts.append({"type": "text", "text": old})
    elif isinstance(old, list):
        parts.extend(old)
    for u in urls:
        parts.append({"type": "image_url", "image_url": {"url": u}})
    msgs = list(msgs)
    msgs[idx] = dict(msgs[idx], content=parts)
    # 2026-12-20 审计：h_chat 只把 _expand_attachment 的返回值拿去记日志，_agent_collect
    # 仍从 body["messages"] 取（旧的纯文本）→ 顶层 image_url/images 被静默丢弃。
    # 这里写回 body，让所有按 body 往下传的调用方都拿到带图消息。
    body["messages"] = msgs
    log("已挂 %d 张图（已有 %d 张）" % (len(urls), existing))
    return msgs, None


async def h_chat(request):
    """非流式对话 = agent（pi）编排。纯聊天通道已删（2026-12-17）。

    口径（用户原话）：「聊天我可以找网页端的模型，用不着聊天模式，就是让它干活的」。
    所以原来透传 llama 的 /api/chat 与 /api/chat/stream 都收敛成 agent 一次订阅。
    """
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    msgs = body.get("messages")
    if not msgs:
        return web.json_response({"ok": False, "error": "E_INPUT",
                                  "message": "messages 不能为空"}, status=400)
    msgs, attach_err = _expand_attachment(body)
    if attach_err:
        return web.json_response({"ok": False, "error": "E_ATTACH",
                                  "message": attach_err}, status=400)
    t0 = time.time()
    text, think, err = await _agent_collect(request, body)
    sid = (body.get("session_id") or "").strip()
    if err:
        log("chat 失败 %.1fs：%s" % (time.time() - t0, str(err)[:160]))
        return web.json_response({"ok": False, "error": "E_AGENT", "message": str(err),
                                  "seconds": round(time.time() - t0, 2)}, status=502)
    log("chat %.1fs  in=%d out=%d（agent）" % (time.time() - t0,
                                               _msgs_chars(msgs), len(text)))
    out_text = mdplain.to_plain(text) if _want_plain(body, request) else text
    return web.json_response({"ok": True, "model": "agent(pi)", "text": out_text,
                              "thinking": think, "plain": out_text is not text,
                              "seconds": round(time.time() - t0, 2),
                              "session_id": sid or None})


async def _agent_collect(request, body):
    """订阅一次 /api/agent/stream，把正文收齐（非流式接口 /api/chat 用）。

    返回 (text, think, err)。replace 事件按语义**重置**正文（流式那边只能追加）。
    """
    fwd = {k: body[k] for k in ("messages", "session_id", "max_rounds",
                                "temperature", "max_tokens", "thinking")
           if body.get(k) is not None}
    base = (os.environ.get("WB_SELF_BASE")
            or "http://127.0.0.1:%d" % int(((CFG.get("server") or {}).get("port")) or 8210))
    up_hdrs = {"Content-Type": "application/json", "X-WB-Token": TOKEN}
    if is_public_request(request):
        up_hdrs[PUBLIC_HEADER] = "public"
    text = think = err = ""
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(base + "/api/agent/stream", json=fwd, headers=up_hdrs,
                              timeout=aiohttp.ClientTimeout(
                                  total=CFG["llm"].get("timeout_sec", 300) + 3600,
                                  sock_read=1800)) as r:
                if r.status != 200:
                    return "", "", "agent 返回 %d：%s" % (r.status, (await r.text())[:300])
                # 2026-12-20 审计：同 agent.py 的 chunk 边界问题——一条 SSE data 行
                # 被网络切块时，逐 chunk decode/split 会两边都丢。统一用按行缓冲的解析器。
                async for ev in agent_runner._iter_sse_json(r.content):
                    t = ev.get("type")
                    if t == "delta":
                        text += ev.get("text") or ""
                    elif t == "replace":
                        text = ev.get("text") or ""
                    elif t == "thinking":
                        think += ev.get("text") or ""
                    elif t == "error":
                        err = ev.get("message") or ev.get("error") or "agent 出错"
                        break
    except Exception as e:
        return text, think, str(e)
    return text, think, err


# ---------------------------------------------------------------- SSE 心跳（2026-12-10）
# 手机端实测「点发送后一动不动，然后突然一大段」。链路上有两处都在憋：
#   1) llama-server 在 prefill 完之前一个字节都不吐（长上下文可达几十秒）；
#   2) 中间的 Caddy（Go net/http）WriteHeader 只是记账，**要等第一个 body 字节**
#      才把响应头真正写给客户端。实测 37 秒 prefill：手机 37.15 s 才拿到响应头，
#      和第一个字节同一时刻；PC 本机直连是 2 ms（prepare() 早就发了）。
# 所以 prepare() 之后**立刻**先写一行注释心跳，把响应头逼出去；之后每 2 秒一行，
# 第一个正文块写出之前停掉。以 `:` 开头的行，浏览器与手机端解析器都会忽略，
# 老客户端行为不变；停的时候等手上那一行写完，注释不会插进 data: 行中间。
# 间隔取 2 秒而不是 2.5：手机实测 2.5 秒档有一次被抖到 3.57 秒，超出「2–3 秒」的要求。
SSE_PING_INTERVAL = 2.0


def _hb_start(resp, interval=SSE_PING_INTERVAL):
    """起一个 SSE 注释心跳。返回 dict，交给 _hb_stop 收（幂等）。"""
    stop = asyncio.Event()

    async def _loop():
        try:
            await resp.write(b": ping\n\n")          # 立刻一行：逼中间层把响应头刷给客户端
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=interval)
                    return
                except asyncio.TimeoutError:
                    pass
                await resp.write(b": ping\n\n")
        except asyncio.CancelledError:
            raise
        except Exception:
            return                                 # 客户端已断：安静收工，别把心跳异常变成主流程错误

    return {"task": asyncio.create_task(_loop()), "stop": stop}


async def _hb_stop(hb):
    """停心跳，并等它把手上的那一行写完（保证不与正文交错）。幂等。"""
    if not hb or hb.get("stop") is None:
        return
    stop = hb["stop"]
    task = hb["task"]
    hb["stop"] = None
    stop.set()
    if task.done():
        return
    try:
        await asyncio.wait_for(task, timeout=1.0)
    except asyncio.TimeoutError:
        task.cancel()
    except Exception:
        pass


async def _chat_stream_via_agent(request, body, msgs):
    """对话 → agent（pi）编排，把 agent 事件翻成 OpenAI SSE。

    2026-12-17：原先手机 App（个人工作台）的 LocalServer 规则是「纯文本 →
    /api/agent/stream（带工具）；含图片数组 → /api/chat/stream」，而后者原来是
    透传 llama 的无工具通道，模型会吐 `<tool_call>` 文本没人执行 —— 用户看到的就是
    「不干活」；且历史里只要有一张图，之后每轮都掉在纯聊天里。
    用户口径：「聊天我可以找网页端模型，用不着聊天模式」→ 纯聊天通道整体删掉，
    两个接口一律走 agent。pi_engine 从 2026-12-06 起支持图片（落盘后 @路径 喂 mmproj），
    输出仍用 OpenAI chunk 形状（App 这条通道只认它）。
    """
    hdrs = {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
    }
    hdrs.update(cors_headers())
    resp = web.StreamResponse(headers=hdrs)
    await resp.prepare(request)
    _hb = _hb_start(resp)
    t0 = time.time()

    def _chunk(delta, finish=None):
        return ("data: " + json.dumps(
            {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]},
            ensure_ascii=False) + "\n\n").encode("utf-8")

    fwd = {k: body[k] for k in ("messages", "session_id", "max_rounds",
                                "temperature", "max_tokens", "thinking")
           if body.get(k) is not None}
    base = (os.environ.get("WB_SELF_BASE")
            or "http://127.0.0.1:%d" % int(((CFG.get("server") or {}).get("port")) or 8210))
    up_hdrs = {"Content-Type": "application/json", "X-WB-Token": TOKEN}
    if is_public_request(request):
        up_hdrs[PUBLIC_HEADER] = "public"      # 公网来的别在这里升权成全工具集
    out_chars = 0
    n_deltas = 0          # 2026-12-30：SSE 分片计数（基准：首字/分片数）
    n_thinks = 0
    t_first = 0.0         # 首个 delta 落地的时刻（TTFT，真实发给客户端的）
    plain_on = _want_plain(body, request)
    buffered = {"text": ""}
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(base + "/api/agent/stream", json=fwd, headers=up_hdrs,
                              timeout=aiohttp.ClientTimeout(
                                  total=CFG["llm"].get("timeout_sec", 300) + 3600,
                                  sock_read=1800)) as r:
                if r.status != 200:
                    txt = (await r.text())[:300]
                    await _hb_stop(_hb)
                    await resp.write(_chunk({"content": "（agent 返回 %d：%s）"
                                                        % (r.status, txt)}))
                    await resp.write(b"data: [DONE]\n\n")
                    await resp.write_eof()
                    log("chat/stream→agent 上游 %d：%s" % (r.status, txt[:120]))
                    return resp
                # 2026-12-20 审计：同上，按行缓冲解析，防 SSE data 行跨 chunk 丢事件。
                async for ev in agent_runner._iter_sse_json(r.content):
                    t = ev.get("type")
                    if t == "delta" or t == "replace":
                        txt = ev.get("text") or ""
                        if txt:
                            if t == "replace":
                                buffered["text"] = txt
                            else:
                                buffered["text"] += txt
                            out_chars += len(txt)
                            n_deltas += 1
                            if not t_first:
                                t_first = time.time()
                            if not plain_on:
                                await _hb_stop(_hb)
                                await resp.write(_chunk({"content": txt}))
                    elif t == "thinking":
                        txt = ev.get("text") or ""
                        if txt:
                            n_thinks += 1
                            await _hb_stop(_hb)
                            await resp.write(_chunk({"reasoning_content": txt}))
                    elif t == "error":
                        msg = ev.get("message") or ev.get("error") or "agent 出错"
                        await _hb_stop(_hb)
                        await resp.write(("data: " + json.dumps(
                            {"error": msg, "code": ev.get("error") or "E_AGENT"},
                            ensure_ascii=False) + "\n\n").encode("utf-8"))
                        break
                    # status / tool_call / tool_result / done 等：App 这条通道没有对应事件，跳过
    except asyncio.CancelledError:
        await _hb_stop(_hb)
        _el = time.time() - t0
        log("chat/stream→agent 客户端断开 (%.1fs)" % _el)
        perf("stream_abort", sid=(body.get("session_id") or "-"),
             sec=round(_el, 1), in_chars=_msgs_chars(msgs), msgs=len(msgs),
             out_chars=out_chars, deltas=n_deltas,
             ttft=(round(t_first - t0, 1) if t_first else None))
        raise
    except Exception as e:
        await _hb_stop(_hb)
        try:
            await resp.write(("data: " + json.dumps(
                {"type": "error", "error": "E_STREAM", "message": str(e)},
                ensure_ascii=False) + "\n\n").encode("utf-8"))
        except Exception:
            pass
    await _hb_stop(_hb)
    if plain_on:
        try:
            full = mdplain.to_plain(buffered["text"])
            if full:
                await resp.write(_chunk({"content": full}))
        except Exception as e:
            log("plain 收尾失败：%r" % e)
    try:
        await resp.write(_chunk({}, finish="stop"))
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
    except Exception:
        pass
    log("chat/stream→agent %.1fs  in=%d  ~out=%d字  %d msgs  sid=%s"
        % (time.time() - t0, _msgs_chars(msgs), out_chars, len(msgs),
           (body.get("session_id") or "-")))
    # 2026-12-30 基准采集：TTFT（首字）、分片数、总耗时 → 日后优化对比用
    perf("stream_done", sid=(body.get("session_id") or "-"),
         sec=round(time.time() - t0, 1), in_chars=_msgs_chars(msgs), msgs=len(msgs),
         out_chars=out_chars, deltas=n_deltas, thinks=n_thinks,
         ttft=(round(t_first - t0, 1) if t_first else None),
         plain=bool(plain_on))
    return resp


async def h_chat_stream(request):
    """流式对话 = agent（pi）编排。纯聊天（透传 llama）通道已删（2026-12-17）。

    保留的是 OpenAI chunk 形状（choices[].delta.content / reasoning_content + [DONE]），
    因为手机 App 这条通道只认这个形状；pi 的 status/tool_call/tool_result 事件不透出。
    """
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    msgs = body.get("messages")
    if not msgs:
        return web.json_response({"ok": False, "error": "E_INPUT",
                                  "message": "messages 不能为空"}, status=400)
    msgs, attach_err = _expand_attachment(body)
    if attach_err:
        return web.json_response({"ok": False, "error": "E_ATTACH",
                                  "message": attach_err}, status=400)
    return await _chat_stream_via_agent(request, body, msgs)


async def _llm_alive(timeout=2.0):
    """文本模型在不在场（出图模式会停掉 llama-server）。"""
    try:
        base = (CFG.get("llm") or {}).get("base") or "http://127.0.0.1:18102"
        async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=timeout)) as s:
            async with s.get(base.rstrip("/") + "/health") as r:
                return r.status == 200
    except Exception:
        return False


_SESSION_LOCKS = {}


def _session_lock(sid):
    """同一会话的 agent 流串行化（并发会把会话历史写乱）。"""
    if not sid:
        return None
    lk = _SESSION_LOCKS.get(sid)
    if lk is None:
        lk = asyncio.Lock()
        _SESSION_LOCKS[sid] = lk
    return lk


async def h_agent_unread(request):
    """所有未读的会话结果，**含完整正文** —— 手机重连时一次取回。

    2026-12-09：比 /api/agent/job 更省事（不必逐个 session 查）。
    2026-12-29 审计 C（用户反馈「20 个未读点不掉」）：旧实现把 list_unread() 默认 limit=20 的
    返回条数当 count（真实未读 54 只报 20），且 clear=1 只清前 20 条。现在：
      count = 真实未读总数；unread = 前 20 条全文；hasMore = total > len(unread)；
      sids  = 全部未读 session_id（轻量，≤500）；ver 覆盖 {count, unread, sids}；
      ?clear=1            → 清**全部**未读，返回 count=0, unread=[], cleared=<n>；
      ?clear=1&sid=<id>   → 只清该会话，返回 count=<剩余总数>, cleared=0|1；
      notModified 响应也带 count / hasMore / ver。
    具体拼装与 /api/sessions/unread 共用 sessions_store.unread_bundle()（两处语义一致）。
    """
    q = request.query
    try:
        payload = sessions_store.unread_bundle(
            clear=(q.get("clear") or "").lower() in ("1", "true", "yes"),
            sid=(q.get("sid") or "").strip(),
            ver=(q.get("ver") or ""))
    except Exception as e:
        return web.json_response({"ok": False, "error": "E_INTERNAL",
                                  "message": str(e)}, status=500)
    return web.json_response(payload)


async def h_agent_pending(request):
    """列出「等用户确认」的写入（手机端确认按钮的数据源）。"""
    platform = request.query.get("platform") or ""
    try:
        items = agent_runner.toolset.pending_writes(platform or None)
    except Exception as e:
        return web.json_response({"ok": False, "error": "E_INTERNAL",
                                  "message": str(e)}, status=500)
    # 对外只暴露手机端需要的字段：**不吐服务端绝对路径**（2026-12-02 评审 F3）
    out = []
    for x in items:
        # 2026-12-17：手机 0.0.1 壳的审批条读 title/detail/id（原来只给 approval_id/platform，
        # 手机上只能显示成「工具调用」且没有详情）。补别名与可读文案，approval_id 保持不变。
        _plat = x.get("platform") or ""
        _date = x.get("date") or ""
        _n = x.get("items")
        _total = x.get("total")
        out.append({"id": x.get("approval_id"),
                    "approval_id": x.get("approval_id"),
                    "title": ("写入持仓：%s %s" % (_plat, _date)).strip(" ：") or "写入持仓",
                    "detail": "共 %s 元 / %s 项%s；点「允许」才会写进持仓库"
                              % (_total if _total is not None else "?", _n if _n is not None else "?",
                                 ("（现金 %s）" % x.get("cash")) if x.get("cash") not in (None, 0) else ""),
                    "platform": x.get("platform"),
                    "date": x.get("date"),
                    "total": x.get("total"),
                    "holdings_count": x.get("items"),
                    "created": x.get("created")})
    return web.json_response({"ok": True, "count": len(out), "pending": out})


async def h_agent_approve(request):
    """人工确认一次写入（Human-in-the-loop 的 HTTP 口）—— **确认即写入**。

    用法：POST {"approval_id": "...", "platform": "支付宝"}

    ★ 2026-12-02 评审 B-F1 修正：原来这里只落凭证（grant_approval）**不写库**，
      返回 ok=true 但持仓库一个字节没变 —— 典型的**假成功**（用户点「确认」以为写进去了）。
      现在改成：确认 → 落凭证 → **真正写入**（apply_staged）→ 返回真实结果与证据。
    ★ B-F2 修正：approval_id 不在待确认列表里时**不再凭空造一张凭证**，直接 404。
    """
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON",
                                  "message": "请求体不是合法 JSON"}, status=400)
    aid = str(body.get("approval_id") or body.get("id") or body.get("approvalId") or "").strip()
    platform = str(body.get("platform") or "").strip()
    # 2026-12-17 手机审批条适配：手机只发 {approve: true/false, session_id}、不带 approval_id。
    #   · 旧实现在没带 approval_id 时「取最后一条 pending 直接写入」，**完全无视 approve 字段**
    #     → 手机上点「拒绝」= 同意并写库（审计发现，P0）。
    #   · 现在：approve 缺省仍按同意（老调用不变）；显式 approve=false → 拒绝：只清待确认，不写。
    #   · 没带 approval_id 且同时有多条待确认 → 400 要求指定，不再瞎挑。
    _want = body.get("approve", True)
    if isinstance(_want, str):
        _want = _want.strip().lower() not in ("0", "false", "no", "off", "deny", "reject")
    want_approve = bool(_want)
    items = agent_runner.toolset.pending_writes(platform or None)
    if not aid:
        if not items:
            return web.json_response({"ok": False, "error": "E_NOTFOUND",
                                      "message": "没有待确认的写入"}, status=404)
        if len(items) > 1:
            return web.json_response({"ok": False, "error": "E_AMBIGUOUS",
                                      "message": "同时有 %d 条待确认写入，请求必须带 approval_id" % len(items)},
                                     status=400)
        rec = items[-1]
        aid = rec.get("approval_id")
    else:
        rec = next((x for x in items if x.get("approval_id") == aid), None)
        if rec is None:
            return web.json_response({"ok": False, "error": "E_NOTFOUND",
                                      "message": "没有这条待确认写入（approval_id=%s）" % aid,
                                      "approval_id": aid}, status=404)
    if not want_approve:
        agent_runner.toolset.clear_pending(aid)
        _left = len(agent_runner.toolset.pending_writes())
        log("agent/approve 用户拒绝 approval_id=%s platform=%s（未写入，剩余待确认 %s）"
            % (aid, rec.get("platform"), _left))
        return web.json_response({"ok": True, "rejected": True, "written": False,
                                  "approval_id": aid, "remaining": _left})
    ok_grant, why = agent_runner.toolset.grant_approval(
        aid, rec.get("platform"), rec.get("date"), rec.get("total"),
        body.get("user_msg") or "HTTP 确认",
        staging_file=rec.get("staging_file"))     # 审计 P1-5：凭证绑到这份内容上
    if not ok_grant:
        return web.json_response({"ok": False, "error": "E_APPROVAL",
                                  "message": str(why)}, status=400)
    ok_write, res = agent_runner.toolset.apply_staged(aid)
    if not ok_write:
        return web.json_response({"ok": False, "error": "E_APPLY",
                                  "message": str(res.get("error") or res.get("hint")
                                                 or "写入失败"),
                                  "detail": res}, status=409)
    log("agent/approve 已写入 approval_id=%s platform=%s total=%s"
        % (aid, rec.get("platform"), rec.get("total")))
    return web.json_response({"ok": True, "written": True, "approval_id": aid,
                              "platform": rec.get("platform"), "date": rec.get("date"),
                              "total": rec.get("total"),
                              "holdings_count": rec.get("items"),
                              "evidence": res.get("evidence")})


# ---------------------------------------------------------------- 后台任务（断连不停跑）
# ★ 2026-12-06 实测：手机走 Tailscale 中继，4 分钟的长连接会断。14:00 那次
#   「qis 因子改进」跑到第 3 轮（上下文 41k），14:04 客户端一断 → 请求协程被取消
#   → llama-server 收到 cancel task → 整轮白干，会话里只留半句。
#   改成「任务与连接解耦」：真活跑在 asyncio.create_task 里，SSE 只是订阅者。
#   客户端断线只退订，任务照常跑完、结果照常写进会话；网络好了重开界面拉历史即可。
_AGENT_JOBS = {}          # key -> job
_AGENT_JOBS_TTL = 3600    # 完成后保留 1 小时，供重连回放/去重
# ★ 2026-12-06 外部审计：300 → 1800。手机断线超过 5 分钟再重发，
#   原来会整轮重跑（白烧 2~4 分钟 GPU）；现在半小时内直接复用已完成结果。
_AGENT_REUSE_SEC = 1800
# ★ 2026-12-06 外部审计补强：任务状态落盘。
#   内存里的 job 一旦 wb_api 重启就全没了 → /api/agent/job 返回 none，
#   手机端「后台在跑」的进度也一起丢（测试期间 wb_api 重启了 6 次）。
#   现在每次进度变化（≤1.5s 一次）写 state/agent_jobs/<sid>.json；
#   重启后能读回：跑一半的标 interrupted 并保留已生成文字。
_JOBS_DIR = ROOT / "state" / "agent_jobs"
_JOBS_KEEP_SEC = 86400    # 盘上快照留 24 小时


def _job_key(sid):
    return sid or "_anon"


def _job_path(sid):
    s = re.sub(r"[^A-Za-z0-9_-]", "", str(sid or ""))[:64] or "_anon"
    return _JOBS_DIR / (s + ".json")


def _apply_job_to_ledger(job):
    """把直连 agent job 的状态同步进统一 tasks 账本（见 tasks.py source='direct'）。

    2026-12-14：此前直连 /api/agent/stream 的任务只在 _AGENT_JOBS 内存 + JSON 快照里，
    任务中心/统一列表看不到、TTL 一过就消失。现在同一执行同时写 tasks 表：
      state/phase/timeline + result(text/thinking/tools/done)
    队列任务（job 上有 queue_task）由 tasks.Queue 自己维护，不走这里。
    """
    tid = job.get("task_id")
    if not tid or tasks_mod is None:
        return
    try:
        t = tasks_mod.get(tid)
        if not t:
            return
        _prev_state = t.get("state")
        st = job.get("status") or "running"
        state = {"done": "done", "cancelled": "cancelled",
                 "error": "failed", "interrupted": "failed"}.get(st, "running")
        # 终态不可回退：账本已经收尾，就不能被迟到的 running 写回
        if t.get("state") in tasks_mod.TERMINAL and state == "running":
            return
        now = time.time()
        t["state"] = state
        t["phase"] = {"done": "完成", "cancelled": "已停止", "error": "失败",
                      "interrupted": "中断"}.get(st, "执行中")
        if job.get("error"):
            t["error"] = job.get("error") or ""
        elif state in ("done", "running"):
            t["error"] = ""
        if job.get("recovery_state"):
            t["recovery_state"] = job.get("recovery_state")
            t["recovery_detail"] = str(job.get("recovery_detail") or "")[:1000]
        if job.get("started") and not t.get("started"):
            t["started"] = job.get("started")
        if state in tasks_mod.TERMINAL:
            t["finished"] = job.get("ended") or t.get("finished") or now
        de = job.get("done_ev") or job.get("done") or {}
        res = {
            "text": job.get("text") or "",
            "thinking": job.get("thinking") or (de.get("reasoning") or ""),
            "tools": job.get("tools") or [],
            "interrupted": bool(job.get("interrupted")),
            "unread": bool(job.get("unread")),
            "delivered": bool(job.get("delivered")),
            "saved": bool(job.get("saved")),
        }
        for k in ("seconds", "model", "rounds", "context_tokens", "budget", "junk"):
            if de.get(k) is not None:
                res[k] = de.get(k)
        if de:
            # reasoning 已是 result.thinking，不在 done 里重复存一份
            res["done"] = {k: v for k, v in de.items() if k != "reasoning"}
        t["result"] = res
        tl = t.get("timeline") or []
        if not tl or tl[-1].get("state") != state:
            tl.append({"t": round(now, 3), "state": state,
                       "note": (job.get("error") or t.get("phase") or "")[:200]})
            t["timeline"] = tl
        tasks_mod.save(t)
        # 2026-12-14 深夜：直连任务状态变了也推给 /api/events 订阅者（手机不再 5s 轮询）
        if _prev_state != state:
            try:
                _events_emit({"type": "task", "task": tasks_mod.public(t, brief=True)})
            except Exception:
                pass
    except Exception as e:
        log("任务账本同步失败（direct %s）：%r" % (tid, e))


def _job_save(job, force=False):
    # 2026-12-16 修复：队列任务（queue_task）的账本由 tasks.Queue 维护；若也写
    # state/agent_jobs/<sid>.json（task_id=null），重启时 _jobs_load 会把它回填成
    # 幽灵 direct 任务，并且与直连任务共用快照互相覆盖。
    if job.get("queue_task"):
        return
    now = time.time()
    if not force and now - (job.get("_saved_at") or 0) < 1.5:
        return
    job["_saved_at"] = now
    try:
        _JOBS_DIR.mkdir(parents=True, exist_ok=True)
        d = {k: job.get(k) for k in ("sid", "status", "text", "started",
                                     "ended", "error", "user_sig", "saved",
                                     "interrupted", "unread", "task_id",
                                     "thinking", "public")}
        de = job.get("done_ev") or {}
        d["done"] = {k: de.get(k) for k in ("seconds", "model", "rounds",
                                            "context_tokens", "budget", "junk")
                     if de.get(k) is not None}
        d["tools"] = [x.get("name") if isinstance(x, dict) else x
                      for x in (job.get("tools") or [])]
        _job_path(job.get("sid")).write_text(
            json.dumps(d, ensure_ascii=False), encoding="utf-8")
    except Exception as e:
        log("任务快照写盘失败：%r" % e)
    # 同一节流周期里把状态同步到统一任务账本（直连任务特有的 task_id）
    _apply_job_to_ledger(job)


def _kill_orphan_pi(sid):
    """wb_api 被强杀（taskkill /F）时，pi 子进程会留成孤儿继续占着模型。

    只杀命令行里同时含 `pi-coding-agent` 和 `--session-id wb-<sid>` 的 node，
    精确到本次会话，不误伤用户其它 node 进程（2026-12-06 实测踩到：
    重启 wb_api 后旧 pi 还在跑，新一轮挤在一起，两边都慢到像卡死）。
    """
    import subprocess as _sp
    s = re.sub(r"[^A-Za-z0-9_-]", "", str(sid or ""))
    if not s:
        return 0
    tag = "wb-" + s
    n = 0
    try:
        out = _sp.run(
            ["powershell", "-NoProfile", "-Command",
             "Get-CimInstance Win32_Process -Filter \"Name='node.exe'\" | "
             "Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=25,
            encoding="utf-8", errors="replace").stdout
        data = json.loads(out) if (out or "").strip() else []
        if isinstance(data, dict):
            data = [data]
        for p in data:
            cl = p.get("CommandLine") or ""
            if "pi-coding-agent" in cl and tag in cl:
                pid = int(p.get("ProcessId") or 0)
                if pid:
                    _sp.run(["taskkill", "/F", "/PID", str(pid)],
                            capture_output=True, timeout=15)
                    n += 1
    except Exception as e:
        log("清理孤儿 pi 失败：%r" % e)
    if n:
        log("清理孤儿 pi %d 个（session=%s）" % (n, s))
    return n


def _jobs_load():
    """启动时把上次的 job 状态读回来；跑一半的标 interrupted（保留已生成文字）。

    2026-12-14：同一份状态也同步进统一 tasks 账本（source='direct'）；改动前的旧 JSON
    快照没有 task_id，这里补登记一条 direct 历史任务并回写 task_id（不重复建）。
    """
    n = n_int = 0
    if tasks_mod is not None:
        try:
            tasks_mod.init()      # make_app 阶段早于 _on_startup；先确保 source 列已迁移
        except Exception as e:
            log("任务账本预初始化失败（第 1 步）：%r" % e)
    try:
        _JOBS_DIR.mkdir(parents=True, exist_ok=True)
        for p in _JOBS_DIR.glob("*.json"):
            try:
                d = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
            sid = d.get("sid") or p.stem
            if d.get("status") == "running":
                d["status"] = "interrupted"
                d["interrupted"] = True
                d["ended"] = time.time()
                d["error"] = ("服务端重启，本轮中断（已生成 %d 字）。重发同一句可继续。"
                              % len(d.get("text") or ""))
                n_int += 1
                # 会话里别留「有问无答」的悬空记录
                try:
                    _s = sessions_store.load(sid) or {}
                    _m = _s.get("messages") or []
                    if _m and _m[-1].get("role") == "user":
                        sessions_store.append(
                            sid, "assistant",
                            "（本轮中断：服务端重启，已生成 %d 字）"
                            % len(d.get("text") or ""),
                            {"interrupted": True})
                except Exception:
                    pass
                # ★ 加固：重启砍掉的任务也算"你不在时收尾的"，挂未读让手机看见
                try:
                    d["unread"] = True
                    sessions_store.mark_unread(sid, {
                        "status": "interrupted",
                        "chars": len(d.get("text") or ""),
                        "text": "（本轮中断：服务端重启，已生成 %d 字）"
                                % len(d.get("text") or ""),
                        "seconds": None,
                    })
                except Exception:
                    pass
            # ---- 2026-12-14：统一任务账本（tasks.db, source='direct'）----
            if tasks_mod is not None:
                try:
                    _tid = d.get("task_id") or ""
                    if not _tid:
                        _stitle = ""
                        try:
                            _stitle = " ".join(str((sessions_store.load(sid) or {}).get("title") or "").split())[:60]
                        except Exception:
                            _stitle = ""
                        if not _stitle:
                            _stitle = (("历史直连 · " + (d.get("text") or "").replace("\n", " ")[:40])
                                       if d.get("text") else "历史直连任务")
                        _tt = tasks_mod.create_direct_task(
                            engine=str(d.get("engine") or "pi"), params={},
                            session_id=("" if sid == "_anon" else sid),
                            title=_stitle)
                        _tid = _tt["id"]
                        d["task_id"] = _tid
                        d["_ledger_new"] = True
                    _lt = tasks_mod.get(_tid)
                    if _lt is not None:
                        _sm = {"done": "done", "cancelled": "cancelled", "error": "failed",
                               "interrupted": "failed", "running": "running"}
                        _new = _sm.get(d.get("status") or "", "failed")
                        # 账本已终态而快照还没来得及写 → 以账本终态为准，不能回退成 running
                        if _lt.get("state") in tasks_mod.TERMINAL and _new == "running":
                            _new = _lt.get("state")
                        _lt["state"] = _new
                        if _new == "failed" and d.get("status") == "interrupted":
                            _lt["phase"] = "中断"
                        _lt["error"] = d.get("error") or ""
                        if d.get("_ledger_new") and d.get("started"):
                            # 回填的老快照：时间用原始 started/ended（create 时默认填了 now）
                            _lt["created"] = float(d.get("started") or 0) or _lt.get("created")
                            _tl = _lt.get("timeline") or []
                            if _tl:
                                _tl[0]["t"] = round(float(d.get("started") or 0), 3)
                                _tl[0]["note"] = "历史快照回填（改动前的直连 agent job）"
                                _lt["timeline"] = _tl
                        _lt["started"] = d.get("started") or _lt.get("started")
                        _lt["finished"] = d.get("ended") or _lt.get("finished")
                        _r = dict(_lt.get("result") or {})
                        _r.update({"text": d.get("text") or "",
                                   "thinking": _r.get("thinking") or d.get("thinking") or "",
                                   "tools": d.get("tools") or _r.get("tools") or [],
                                   "interrupted": bool(d.get("interrupted")),
                                   "unread": bool(d.get("unread"))})
                        _dd = d.get("done") or {}
                        for _k in ("seconds", "model", "rounds", "context_tokens",
                                   "budget", "junk"):
                            if _dd.get(_k) is not None:
                                _r[_k] = _dd[_k]
                        if _dd:
                            _r["done"] = _dd
                        _lt["result"] = _r
                        tasks_mod.save(_lt)
                except Exception as e:
                    log("快照 → 任务账本同步失败（%s）：%r" % (sid, e))
            d["subs"] = set()
            d["task"] = None
            _AGENT_JOBS[_job_key(sid)] = d
            if d.get("interrupted") or d.get("_ledger_new"):
                _job_save(d, force=True)   # 盘上也要改成 interrupted，别留着 running
                if d.get("_ledger_new") and d.get("ended") and tasks_mod is not None:
                    try:
                        # 回填行的完成时间线用原始 ended，不用回填时刻
                        _lt2 = tasks_mod.get(d.get("task_id") or "")
                        if _lt2 and _lt2.get("timeline"):
                            _lt2["timeline"][-1]["t"] = round(float(d["ended"]), 3)
                            tasks_mod.save(_lt2)
                    except Exception:
                        pass
                if n_int <= 3:             # 顺手清掉上一代进程留下的孤儿 pi（最多查 3 个）
                    _kill_orphan_pi(sid)
            n += 1
    except Exception as e:
        log("任务快照载入失败：%r" % e)
    if n:
        log("任务快照载入 %d 条（其中中断 %d 条）" % (n, n_int))


def _job_purge():
    now = time.time()
    for k, j in list(_AGENT_JOBS.items()):
        if j.get("ended") and now - j["ended"] > _AGENT_JOBS_TTL:
            _AGENT_JOBS.pop(k, None)
    # 盘上快照也别无限堆
    try:
        for p in _JOBS_DIR.glob("*.json"):
            if now - p.stat().st_mtime > _JOBS_KEEP_SEC:
                p.unlink()
    except Exception:
        pass


_FAKE_TOOL_PAT = ("<tool_call>", "</tool_call>", "tool_calls_1:", "```tool",
                  "read_file(path=", "apply_patch(path=", "search_files(pattern=")


def _fake_toolcall(text):
    """正文里出现「伪工具调用」语法 → 模型把调用写成了文字，pi 不会执行。

    2026-12-08 实测：一次审计任务 0 次真实工具调用、11 秒"完成"，
    正文是 "<tool_call>tool_calls_1: read_file(path=...)"，任务却记 done。
    """
    t = str(text or "")
    if not t:
        return False
    low = t.lower()
    return any(p.lower() in low for p in _FAKE_TOOL_PAT)


def _msgs_sig(msgs):
    """最后一条 user 消息的指纹 —— 判断手机是不是在重发同一个请求。"""
    try:
        last = None
        for m in (msgs or []):
            if isinstance(m, dict) and m.get("role") == "user":
                last = m
        if last is None:
            return ""
        c = last.get("content")
        if isinstance(c, list):
            parts = []
            for x in c:
                if not isinstance(x, dict):
                    continue
                if x.get("type") == "text":
                    parts.append(x.get("text") or "")
                elif x.get("type") == "image_url":
                    iu = x.get("image_url")
                    u = (iu.get("url") if isinstance(iu, dict) else iu) or ""
                    parts.append("IMG:" + str(u)[:80])
            c = "|".join(parts)
        return hashlib.sha1(str(c).encode("utf-8", "ignore")).hexdigest()
    except Exception:
        return ""


def _job_emit(job, ev):
    """把事件推给所有订阅者；没人看也照跑（任务不依赖连接）。"""
    for q in list(job.get("subs") or ()):
        try:
            q.put_nowait(ev)
        except Exception:
            pass


def _agent_engine():
    """当前 agent 引擎名（config / WB_ENGINE 覆盖，默认 pi）。"""
    _e = os.environ.get("WB_ENGINE") or \
        (((CFG or {}).get("agent") or {}).get("engine")) or "pi"
    return str(_e).strip().lower() or "pi"


def _make_agent_stream(msgs, params, sid, task_id=""):
    """按 config/环境变量选引擎，返回事件异步生成器（保持既有行为）。

    task_id：任务账本 id（队列任务或直连 direct 任务），透传给引擎写进日志 ——
    这是「任务→工具轨迹」唯一能对上的线索（agent_log 里原本只有 session_id）。
    """
    _engine = _agent_engine()
    if _engine == "pi":
        try:
            import pi_engine as _pi
            return _pi.run_pi_stream(
                msgs, max_rounds=params.get("max_rounds"),
                temperature=params.get("temperature"),
                max_tokens=params.get("max_tokens"),
                thinking=params.get("thinking"), session_id=sid,
                handoff=params.get("_handoff") or "",
                pi_sid=params.get("_pi_sid") or "",
                readonly=bool(params.get("_public")), task_id=task_id,
                tools=params.get("_tools_allow") or None,
                run_id=params.get("_run_id") or "",
                routing=params.get("_route") or None)
        except Exception as e:
            log("Pi 引擎装载失败，回退 custom: %s" % e)
    return agent_runner.run_agent_stream(
        msgs, max_rounds=params.get("max_rounds"),
        temperature=params.get("temperature"),
        max_tokens=params.get("max_tokens"),
        thinking=params.get("thinking"), session_id=sid, task_id=task_id,
        readonly=bool(params.get("_public")))


async def _prefill_progress(job, stop_ev, every=5):
    """2026-12-13：首字之前每 5s 报一次 llama 预处理进度。

    为什么需要：99k 上下文的 prefill 实测要十几分钟，这段时间 llama 不吐任何 token，
    后端只发心跳（注释行），手机端看到的就是"卡住/网络在抖"。这里把 /slots 的真实
    进度当 status 事件推下去，用户能看到「预处理 97685/99346（98%）」而不是干等。
    只在 is_processing 且还没处理完时发，收到首字后由调用方 set(stop_ev) 立即停。
    """
    base = ((CFG.get("llm") or {}).get("base") or "http://127.0.0.1:18102").rstrip("/")
    last = ""
    t_start = time.time()
    while not stop_ev.is_set():
        try:
            async with aiohttp.ClientSession() as s:
                async with s.get(base + "/slots",
                                 timeout=aiohttp.ClientTimeout(total=3)) as r:
                    if r.status == 200:
                        arr = await r.json()
                        sl = (arr or [{}])[0] if isinstance(arr, list) else {}
                        tot = int(sl.get("n_prompt_tokens") or 0)
                        done = int(sl.get("n_prompt_tokens_processed") or 0)
                        if sl.get("is_processing") and done > 0:
                            # llama 是分批 prefill，n_prompt_tokens 会边跑边涨 → 百分比会往回跳
                            # （实测 88% → 77%），看着像 bug。只报单调的「已处理 + 已等多久」。
                            msg = "预处理中… 已处理 %d token（已等 %ds）" % (
                                done, int(time.time() - t_start))
                            if msg != last:
                                last = msg
                                _job_emit(job, {"type": "status", "text": msg})
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_ev.wait(), timeout=every)
        except asyncio.TimeoutError:
            pass


# ======================================================================
# 2026-12-13：A/C 上下文接力（方案一 · 规则摘要；默认按 48k 轮换）
#   设计约束（对齐 pi_engine 的动态拼接策略）：
#   · procedure 只在 SYSTEM_PROMPT，这里**只产出内容块**，不碰 procedure；
#   · 接力块拼在 prompt 前（与 WB_PI_REPLAY 同一层），pi 侧 session 用 --session-id 换新；
#   · 摘要必须真的进入下一轮历史，否则就是漂移（这是实测踩过的坑）。
# ======================================================================
_CTX_ROTATE = int(os.environ.get("WB_PI_ROTATE_TOKENS", "48000"))   # 0 = 关闭轮换
_CTX_WARN = int(os.environ.get("WB_PI_WARN_TOKENS", "32000"))
_HANDOFF_MAX = int(os.environ.get("WB_PI_HANDOFF_MAX", "1500"))
_NO_KEEP_RE = re.compile(r"不要写进接力|别写进|别记|不用记|口令|密码|一次性|保密")


def _rule_handoff(messages, max_chars=None):
    """方案一：规则摘要（实测 3 轮事实 100% 保留、0 成本）。

    组成：用户原话（过滤「别记/口令/密码」类）+ 最近工具结论 + 上轮结论。
    护栏：排除段（防把诱饵搬进接力）+ 字数硬上限（防线性膨胀）。
    """
    limit = max_chars or _HANDOFF_MAX
    msgs = [m for m in (messages or []) if isinstance(m, dict)]
    users, tools, last_asst = [], [], ""
    for m in msgs:
        c = m.get("content")
        if isinstance(c, list):
            c = " ".join(str(x.get("text", "")) for x in c if isinstance(x, dict))
        c = " ".join(str(c or "").split())
        if not c:
            continue
        role = m.get("role")
        if role == "user":
            if _NO_KEEP_RE.search(c):
                continue
            users.append(c[:400])
        elif role in ("tool", "function"):
            # 2026-12-20 实测：旧版只收 user/assistant，工具结论完全不进摘要 →
            # 轮换后新段落看不到上一段查到的数据。取最近工具结论（去重、最短摘要）。
            if not _NO_KEEP_RE.search(c):
                tools.append(c[:240])
        elif role == "assistant":
            last_asst = c[:400]
    users = users[-8:]
    # 去重保序，只留最后 6 条不同结论
    seen, uniq_tools = set(), []
    for t in tools:
        if t not in seen:
            seen.add(t)
            uniq_tools.append(t)
    uniq_tools = uniq_tools[-6:]
    out = ["【接力·规则摘要】"]
    out += ["用户要求：" + u for u in users]
    if uniq_tools:
        out.append("最近工具结论（数据证据，需细节时再用 read_file 核实）：")
        out += ["- " + t for t in uniq_tools]
    if last_asst:
        out.append("上轮结论：" + last_asst)
    text = "\n".join(out)
    if len(text) > limit:
        text = text[:limit] + "…（已截断）"
    return text


def _pi_state(sid):
    try:
        return (sessions_store.load(sid) or {}).get("pi") or {}
    except Exception:
        return {}


def _pi_state_set(session_id, **kw):
    if not session_id:
        return
    try:
        s = sessions_store.load(session_id) or {}
        pi = dict(s.get("pi") or {})
        pi.update(kw)
        s["pi"] = pi
        sessions_store.save(s)
    except Exception as e:
        log("pi 状态落盘失败：%r" % e)


def _task_handoff(tid):
    """A：把前置任务的产物写成接力块。取不到就返回空串（宁可不接力也不编）。"""
    if not tid:
        return ""
    try:
        import tasks as _tasks
        t = _tasks.get(str(tid))
        if not t:
            return ""
        title = str(t.get("title") or t.get("prompt") or "")[:80]
        try:
            concl = _tasks._result_summary(t) or ""
        except Exception:
            concl = str(t.get("result") or "")
        concl = " ".join(str(concl).split())[:400]
        lines = ["【接力·前置任务已完成】", "任务：%s（id=%s）" % (title, tid)]
        if concl:
            lines.append("结论：" + concl)
        lines.append("要求：需要细节时用 read_file/search_files 去核实产物，不许凭记忆补。")
        return "\n".join(lines)
    except Exception as e:
        log("前置任务接力失败 tid=%s：%r" % (tid, e))
        return ""


async def _prep_rotation_legacy(sid, params, utext="", public=False):
    """旧版（48k 规则轮换 + 字符切片接力）—— 仅在 context.enabled=false 时回退用。"""
    note = ""
    st = _pi_state(sid) if sid else {}
    pi_sid = str(st.get("sid") or "")
    ctx = int(st.get("ctx") or 0)
    # ★ sqlite 连接有线程亲和性：任务库查询必须丢到线程池，绝不能在事件循环线程里碰，
    #   否则会与队列 worker 的全局连接打架（实测直接把进程干死过一次）。
    handoff_a = str((params or {}).get("handoff") or "").strip()
    if handoff_a:
        note = "已接上手动指定的前置上下文"
    if (params or {}).get("after_task_id"):
        try:
            handoff_a = await asyncio.to_thread(_task_handoff, params.get("after_task_id"))
        except Exception as e:
            log("前置任务接力查询失败（降级为不接力）：%r" % e)
            handoff_a = ""
    if handoff_a:
        params["_handoff"] = handoff_a
        note = "已接上前置任务的产物"
    if _CTX_ROTATE and ctx >= _CTX_ROTATE:
        base = pi_sid or (sid or "anon")
        # 只剥**尾部**的 -rN，别把 sid 里本来带的 "-r"（如 dsh-rot-test）截断
        base = re.sub(r"-r\d+$", "", base)
        round_no = int(st.get("round") or 0) + 1
        new_sid = "%s-r%d" % (base, round_no)
        msgs = ((sessions_store.load(sid) or {}).get("messages") or []) if sid else []
        h = _rule_handoff(msgs)
        if h:
            params["_handoff"] = (h + ("\n\n" + handoff_a if handoff_a else ""))
        params["_pi_sid"] = new_sid
        _pi_state_set(sid, sid=new_sid, round=round_no, ctx=0)
        # 摘要落盘：独立目录 state/handoff + 独立库名 handoff，供以后新会话 RAG 命中
        if h and not public:      # ★ 公网会话不把私密摘要落进全局库
            try:
                import handoff_store as _hs
                await asyncio.to_thread(_hs.save, sid, round_no, h, ctx)
                await asyncio.to_thread(_hs.prune)
            except Exception as e:
                log("接力摘要落盘失败（不影响本轮）：%r" % e)
        note = ("上下文 %dk 到轮换线，已接续第 %d 段（规则摘要 %d 字）"
                % (ctx // 1000, round_no, len(params.get("_handoff") or "")))
    elif ctx >= _CTX_WARN:
        note = note or ("上下文 %dk，接近轮换线 %dk" % (ctx // 1000, _CTX_ROTATE // 1000))
    # 新会话/新段：从接力库找相似历史，当**目录线索**拼在最前（不是事实依据）
    if utext and len(str(utext)) >= 4 and not public:   # ★ 公网会话不召回私密历史
        try:
            import handoff_store as _hs
            hits = await asyncio.to_thread(_hs.recall, str(utext))
        except Exception:
            hits = []
        if hits:
            lines = ["【历史会话目录（只作定位线索；事实必须回原会话/文件核实）】"]
            for hh in hits:
                lines.append("- %s（相关度 %s）：%s" % (hh["file"], hh["score"], hh["text"]))
            block = "\n".join(lines)
            params["_handoff"] = block + ("\n\n" + params["_handoff"] if params.get("_handoff") else "")
            params["_handoff_files"] = [hh["file"] for hh in hits]
    if pi_sid and not params.get("_pi_sid"):
        params["_pi_sid"] = pi_sid
    return note


async def _prep_rotation(sid, params, utext="", public=False):
    """v1.0 动态上下文管线（2026-12-21）—— 替代「48k 规则轮换 + 字符切片」。

    每轮：
      1. 四区常驻索引/约束/快照（自我认知区稳定前缀在最前）
      2. RAG 候选召回（kb/invest/qa + memory + handoff 目录，带源超时）
      3. truth_gate 多态核验（shadow 默认只记录；active 才按分桶硬门控）
      4. 打分 → 分桶 → 统一 ContextManager 在 L3 硬预算内拼装
      5. 任务判定 + 工具路由（active 时下发 --tools 白名单；其余 deferred 由 tool_search 按需加载）
      6. ctx ≥ hard_compress（默认 94208）→ 结构化槽位 handoff 换段（合并重写，非字符切片）
    ctx 到 soft_fold/soft_compress 只提示/收紧 L3；pi compaction 是最后兜底。
    任何一步失败都降级（无 L3 / 旧轮换），不让上下文层把整轮打挂。
    """
    if not isinstance(params, dict):
        params = {}
    try:
        import context_config as _cc
        _cfg = _cc.load()
    except Exception as _e:
        log("v1.0 配置读取失败，退回旧管线: %r" % _e)
        return await _prep_rotation_legacy(sid, params, utext, public)
    if not _cfg.get("enabled", True):
        return await _prep_rotation_legacy(sid, params, utext, public)

    import context_manager as _cm
    import context_metrics as _cmet
    import context_guard as _cg

    st = _pi_state(sid) if sid else {}
    pi_sid = str(st.get("sid") or "")
    ctx = int(st.get("ctx") or 0)
    round_no = int(st.get("round") or 0)
    note = ""

    # ---- 手动 / 前置任务接力（保留旧能力；作为 L3 之外的独立内容块）----
    handoff_a = str(params.get("handoff") or "").strip()
    if handoff_a:
        note = "已接上手动指定的前置上下文"
    if params.get("after_task_id"):
        try:
            handoff_a = await asyncio.to_thread(_task_handoff, params.get("after_task_id"))
        except Exception as e:
            log("前置任务接力查询失败（降级为不接力）：%r" % e)
            handoff_a = ""
    if handoff_a:
        note = "已接上前置任务的产物"

    mgr = _cm.ContextManager(_cfg)
    turn = None
    try:
        turn = await asyncio.to_thread(
            mgr.build_turn, utext=utext, sid=sid or "", readonly=bool(public), ctx_tokens=ctx)
    except Exception as e:
        log("v1.0 上下文构建失败（本轮无 L3 注水，仍走结构化轮换）：%r" % (e,))
        # v2.0 WP-08：失败不再只留在 wb_api.log —— 写任务事件账本（若关联 task_id）。
        try:
            if tasks_mod is not None and params.get("_task_id"):
                tasks_mod.record_event(params.get("_task_id"), "context.build_failed",
                                       {"sid": sid or "", "error": repr(e)[:400]})
        except Exception:
            pass

    stage = mgr.classify(ctx)
    th = mgr.thresholds()
    rotated = False
    new_sid = ""
    handoff_md = ""
    doc = None
    rot_metrics = {}

    if _cfg.get("rotation_enabled", True) and ctx >= th["hard_compress"]:
        try:
            base = pi_sid or (sid or "anon")
            base = re.sub(r"-r\d+$", "", base)          # 只剥尾部 -rN
            round_no = int(st.get("round") or 0) + 1
            new_sid = "%s-r%d" % (base, round_no)
            msgs = ((sessions_store.load(sid) or {}).get("messages") or []) if sid else []
            msgs = list(msgs)
            if utext:
                last_u = ""
                for _m in reversed(msgs):
                    if isinstance(_m, dict) and _m.get("role") == "user":
                        _c = _m.get("content")
                        if isinstance(_c, list):
                            _c = " ".join(str(x.get("text", "")) for x in _c
                                          if isinstance(x, dict))
                        last_u = " ".join(str(_c or "").split())
                        break
                if last_u != " ".join(str(utext).split()):
                    msgs.append({"role": "user", "content": utext})
            import handoff_store as _hs
            prev_doc = None
            try:
                prev_doc = _hs.load_doc(sid, round_no - 1) or None
                if prev_doc is None:
                    _l = _hs.latest(sid) or {}
                    prev_doc = _l.get("doc")
            except Exception:
                prev_doc = None
            prev_slots = (prev_doc or {}).get("slots")
            doc = await asyncio.to_thread(
                _hs.build_from_messages, msgs, prev_slots, None, sid, round_no, ctx)
            comp = _cfg.get("compression") or {}
            if comp.get("include_legacy_rule_handoff") and msgs:
                doc["legacy_text"] = _rule_handoff(msgs)
            handoff_md = _hs.render_md(doc)
            if not public:              # 公网会话不把私密 handoff 落进库（旧约束保留）
                try:
                    # v2.0 F018：轮换落盘后重建 handoff RAG（旧实现 rebuild=False，
                    # 目录索引停在旧文件：2026-12-22 实测 files=9 vs 目录 11）。
                    await asyncio.to_thread(_hs.save, sid, round_no, None, ctx,
                                            None, True, None, doc)
                    await asyncio.to_thread(_hs.prune)
                except Exception as e:
                    log("结构化 handoff 落盘失败（不影响本轮）：%r" % e)
            rotated = True
            cin = len((prev_slots or {}).get("hard_constraints") or [])
            cout = len(((doc.get("slots") or {}).get("hard_constraints")) or [])
            rot_metrics = {"constraints_in": cin, "constraints_out": cout,
                           "summary_chars": len(handoff_md),
                           "summary_max_chars": int(comp.get("summary_max_chars") or 3500),
                           "inflated": len(handoff_md) > int(comp.get("summary_max_chars") or 3500)}
            # v2.0 WP-08：轮换后仍超限 / 硬约束全部丢失 → 不静默继续，转 WAITING_REVIEW
            # （顶层 state 仍用旧枚举，recovery 子对象追加；不切新段、不调 Pi）。
            _review_reasons = []
            if rot_metrics["inflated"]:
                _why_len = "handoff %d 字 > summary_max_chars %d" % (
                    rot_metrics["summary_chars"], rot_metrics["summary_max_chars"])
                if (doc.get("size") or {}).get("hard_overflow"):
                    # 2026-12-28：低优先级槽位都淘汰完了仍超限 → 是 hard_constraints 本身太长，明确报因。
                    _hc = (doc.get("slots") or {}).get("hard_constraints") or []
                    _why_len += ("（低优先级槽位已全部淘汰，只剩 %d 条 hard_constraints 共约 %d 字本身超限；"
                                 "需人工精简硬约束或调大 summary_max_chars）"
                                 % (len(_hc), sum(len(str(x.get("text") or "")) for x in _hc)))
                _review_reasons.append(_why_len)
            if cin > 0 and cout == 0:
                _review_reasons.append("硬约束从 %d 条降为 0 条" % cin)
            if _review_reasons:
                _why = "；".join(_review_reasons)
                params["_review_required"] = _why
                note = "上下文轮换后仍需人工审核（WAITING_REVIEW）：" + _why
                log("上下文轮换需人工审核 sid=%s task=%s：%s" % (sid or "-", params.get("_task_id") or "-", _why))
                try:
                    if tasks_mod is not None and params.get("_task_id"):
                        tasks_mod.record_event(params.get("_task_id"), "context.review_required",
                                               {"sid": sid or "", "reasons": _review_reasons,
                                                "task_id": params.get("_task_id") or ""})
                except Exception:
                    pass
            else:
                _pi_state_set(sid, sid=new_sid, round=round_no, ctx=0)
                params["_pi_sid"] = new_sid
                note = ("上下文 %dk ≥ 硬压缩线 %dk：已切到第 %d 段（结构化 handoff %d 字 / 约束 %d→%d 条）"
                        % (ctx // 1000, th["hard_compress"] // 1000, round_no,
                           len(handoff_md), cin, cout))
        except Exception as e:
            log("结构化轮换失败（退回旧规则轮换）：%r" % (e,))
            try:
                if tasks_mod is not None and params.get("_task_id"):
                    tasks_mod.record_event(params.get("_task_id"), "context.rotation_failed",
                                           {"sid": sid or "", "error": repr(e)[:400]})
            except Exception:
                pass
            try:
                return await _prep_rotation_legacy(sid, params, utext, public)
            except Exception as e2:
                log("旧轮换也失败（本轮不换段）：%r" % (e2,))
    elif stage == "soft_compress":
        note = note or ("上下文 %dk 过 soft_compress 线 %dk：本次收紧 L3 注水，未换段"
                        % (ctx // 1000, th["soft_compress"] // 1000))
    elif stage == "soft_fold":
        note = note or ("上下文 %dk 过 soft_fold 线 %dk（提示）"
                        % (ctx // 1000, th["soft_fold"] // 1000))
    if pi_sid and not params.get("_pi_sid"):
        params["_pi_sid"] = pi_sid

    # ---- 拼本次 prompt：L3（四区常驻+召回） → 结构化接力 → 前置任务 ----
    parts = []
    if turn and turn.get("l3_text"):
        parts.append(turn["l3_text"])
    if handoff_md:
        parts.append(handoff_md.strip())
    if handoff_a:
        parts.append(handoff_a.strip())
    params["_handoff"] = "\n\n".join(parts).strip()

    # ---- 工具路由：active 时下发 --tools 白名单 ----
    route = (turn or {}).get("route") or {}
    try:
        if route.get("mode") == "active" and route.get("allowed"):
            params["_tools_allow"] = list(route["allowed"])
        else:
            params.pop("_tools_allow", None)
        params["_route"] = {"mode": route.get("mode"),
                            "selected": [s.get("name") for s in (route.get("selected") or [])],
                            "allowed_count": len(route.get("allowed") or []),
                            "note": route.get("note") or ""}
    except Exception:
        params.pop("_tools_allow", None)

    # ---- 本轮 run_id（轮内护栏账本键；pi_engine 会用它写 mcp 头）----
    try:
        params["_run_id"] = _cg.new_run({"sid": sid or "", "public": bool(public),
                                          "round": round_no,
                                          "task_id": str(params.get("_task_id") or "")})
    except Exception:
        params["_run_id"] = ""

    # ---- 观测埋点（一轮一行）----
    try:
        led = (turn or {}).get("ledger") or {}
        sel_names = [s.get("name") for s in (route.get("selected") or [])]
        _cmet.record(
            "turn_prepare", sid=sid or "", public=bool(public), stage=stage,
            gate_mode=(turn or {}).get("gate_mode") or _cfg.get("truth_gate", {}).get("mode"),
            build_ms=(turn or {}).get("build_ms") or 0,
            actual_ctx_last_turn=ctx,
            l1_static=led.get("l1_static", 0), l2_tools=led.get("l2_tools", 0),
            l3_injected=led.get("l3_injected", 0),
            l3_resident=led.get("l3_resident", 0), l3_recall=led.get("l3_recall", 0),
            l3_budget_effective=led.get("l3_budget_effective", led.get("l3_budget")),
            l3_budget_base=led.get("l3_budget_base"),
            budget_ok=led.get("budget_ok"), projected_upper=led.get("projected_upper"),
            headroom=led.get("headroom"),
            tools_selected=sel_names, tools_allow=list(params.get("_tools_allow") or []),
            high_risk_selected=[s.get("name") for s in (route.get("selected") or [])
                                if s.get("risk_level") == "high"],
            gate_counts=(turn or {}).get("gate_counts") or {},
            recall_n=len((turn or {}).get("candidates") or []),
            rotation=rotated, round=round_no,
            run_id=params.get("_run_id") or "",
            handoff_chars=len(params.get("_handoff") or ""),
            **({"rotation_metrics": rot_metrics} if rotated else {}))
        if rotated:
            _cmet.record("rotation", sid=sid or "", round=round_no, ctx=ctx,
                         stage=stage, **rot_metrics)
        _cmet.refresh()
    except Exception:
        pass
    if not note and turn:
        note = "L3 %d tok（常驻 %d + 召回 %d）/ 选中工具 %d 个 / gate=%s" % (
            (turn.get("ledger") or {}).get("l3_injected", 0),
            (turn.get("l3") or {}).get("resident_tokens", 0),
            (turn.get("l3") or {}).get("recall_tokens", 0),
            len((turn.get("route") or {}).get("selected") or []),
            (turn.get("gate_mode") or "shadow"))
    return note


async def _run_agent_job(job, msgs, params, lock):
    """文本租约包装：agent/pi 运行期间持有共享文本租约，切媒体时等它结束（I7）。"""
    async with _arb().text_lease(owner="agent:%s" % (job.get("sid") or "-")):
        return await _run_agent_job_impl(job, msgs, params, lock)


async def _run_agent_job_impl(job, msgs, params, lock):
    """独立 task 里跑完整个多轮 agent；与 HTTP 连接生命周期无关。"""
    sid = job.get("sid") or ""
    # v2.0 Phase 1：把 task_id 带到上下文 run 账本 meta，供独立 MCP 进程的副作用账本关联任务。
    try:
        if isinstance(params, dict) and not params.get("_task_id"):
            params["_task_id"] = str(job.get("queue_task") or job.get("task_id") or "")
    except Exception:
        pass
    final_text = ""
    final_thinking = ""      # 2026-12-13：思考全文（原来丢弃）
    tool_log = []
    done_ev = {}
    err_ev = {}
    acquired_lock = False
    _pf_stop = None
    _pf_task = None
    try:
        if lock is not None:
            try:
                await asyncio.wait_for(lock.acquire(), timeout=30)
                acquired_lock = True
            except asyncio.TimeoutError:
                raise RuntimeError("这个会话已经有请求在跑了，等它结束再发")
        _utext = ""
        for _m in reversed(msgs or []):
            if isinstance(_m, dict) and _m.get("role") == "user":
                _c = _m.get("content")
                if isinstance(_c, list):
                    _c = " ".join(str(x.get("text", "")) for x in _c if isinstance(x, dict))
                _utext = " ".join(str(_c or "").split())
                break
        _rot_note = await _prep_rotation(sid, params, _utext,
                                        public=bool((params or {}).get("_public")))
        if _rot_note:
            _job_emit(job, {"type": "status", "text": _rot_note})
            log("接力/轮换 sid=%s：%s" % (sid or "-", _rot_note))
        if (params or {}).get("_review_required"):
            # v2.0 WP-08：上下文轮换后仍超限/关键约束丢失 → 不调 Pi，任务进人工审核。
            job["recovery_state"] = "WAITING_REVIEW"
            job["recovery_detail"] = str(params.get("_review_required") or "")[:1000]
            job["error"] = "上下文轮换后需人工审核（WAITING_REVIEW）：" + job["recovery_detail"]
            raise RuntimeError(job["error"])
        _pf_stop = asyncio.Event()
        _pf_task = asyncio.create_task(_prefill_progress(job, _pf_stop))
        async for ev in _make_agent_stream(msgs, params, sid,
                                           task_id=(job.get("queue_task") or job.get("task_id") or "")):
            t = ev.get("type")
            if t in ("thinking", "delta", "tool_call"):
                _pf_stop.set()          # 出字了就别再报预处理进度
            if t == "thinking":
                # 2026-12-13：思考流式下发 + 累计，落库进 meta.thinking（重连/回查都能补回）
                final_thinking += ev.get("text") or ""
                job["thinking"] = final_thinking
            elif t == "delta":
                final_text += ev.get("text") or ""
            elif t == "replace":
                final_text = ev.get("text") or ""
            elif t == "tool_call":
                tool_log.append({"name": ev.get("name"), "args": ev.get("args")})
                job["tools"] = tool_log
            elif t == "done":
                done_ev = ev
            elif t == "error":
                err_ev = ev                 # 2026-12-16：原来忽略 error 帧，超时/非零退出仍记 done（假成功）
            job["text"] = final_text
            job["done_ev"] = done_ev
            _job_save(job)                       # 进度落盘（≤1.5s 一次）
            _job_emit(job, {k: v for k, v in ev.items() if k != "_model_text"})
            await asyncio.sleep(0)          # 让出事件循环，SSE 才能及时吐
        if err_ev:
            job["status"] = "error"
            job["error"] = (err_ev.get("message") or err_ev.get("error")
                            or "Pi 运行出错")
        else:
            job["status"] = "done"
        _pi_state_set(sid, ctx=int(done_ev.get("context_tokens") or 0),
                      sid=params.get("_pi_sid") or _pi_state(sid).get("sid") or "")
    except asyncio.CancelledError:
        job["status"] = "cancelled"
        job["error"] = "服务端任务被取消"
        _job_emit(job, {"type": "error", "error": "E_CANCELLED", "message": job["error"]})
        raise
    except Exception as e:
        job["status"] = "error"
        job["error"] = "%s: %s" % (type(e).__name__, e)
        log("agent 后台任务失败：%s" % job["error"])
        _job_emit(job, {"type": "error", "error": "E_INTERNAL", "message": job["error"]})
    finally:
        if _pf_stop is not None:
            _pf_stop.set()
        if _pf_task is not None:
            try:
                _pf_task.cancel()
            except Exception:
                pass
        job["ended"] = time.time()
        job["done_ev"] = done_ev
        job["tools"] = tool_log
        # v2.0 WP-10：直连任务没有队列 worker 的清理路径 → 结束时主动摘掉 witness 登记，
        # 免得已结束的 Pi 探针留在登记表里被当成 dead。
        try:
            import witness as _wt
            _wt.clear(job.get("queue_task") or job.get("task_id") or "")
        except Exception:
            pass
        # 2026-12-16：只有自己确实 acquire 成功才 release；等锁超时/被取消时不能释放别人的锁
        if acquired_lock and lock is not None:
            try:
                lock.release()
            except Exception:
                pass
        if sid and final_text:
            try:
                _chain = {"round": (_pi_state(sid) or {}).get("round") or 0,
                          "handoff_chars": len(str(params.get("_handoff") or "")),
                          "dir_hits": list(params.get("_handoff_files") or [])}
                sessions_store.append(sid, "assistant", final_text, {
                    "tools": [x["name"] for x in tool_log],
                    "thinking": final_thinking,
                    "chain": _chain,
                    "seconds": done_ev.get("seconds"),
                    "model": done_ev.get("model") or (CFG.get("llm") or {}).get("model"),
                    "rounds": done_ev.get("rounds"),
                    "context_tokens": done_ev.get("context_tokens"),
                    "budget": done_ev.get("budget"),
                    "guard": done_ev.get("guard"),
                    "run_id": done_ev.get("run_id"),
                    "tools_allow": done_ev.get("tools_allow"),
                    "junk": bool(done_ev.get("junk")),
                })
                job["saved"] = True
            except Exception as e:
                log("agent 会话落库失败：%r" % e)
        elif sid and job.get("status") in ("error", "cancelled"):
            # ★ 2026-12-06 外部审计：失败时原来会话里留一条「有问无答」，
            #   手机看起来像永远卡住。补一条明确的失败记录（含原因），
            #   这样历史/重开界面都能看到发生了什么。
            try:
                sessions_store.append(sid, "assistant",
                                      "（本轮未完成：%s）" % (job.get("error") or "未知错误"),
                                      {"error": True})
            except Exception:
                pass
        _job_save(job, force=True)
        _job_emit(job, {"type": "__job_end__", "status": job.get("status")})
        # ★ 加固（2026-12-06）：整轮没有任何客户端真的收到收尾事件 → 会话挂未读，
        #   手机下次打开列表就能看见红点，不用干等它自己猜任务有没有跑完。
        #   注意：这里必须延迟 3 秒再判 —— 任务刚结束时 SSE 可能还没把 done 写出去，
        #   当场判会误标（实测踩到：全程连着的任务也被标了未读，靠 _send 里的清除兜回来）。
        if sid and not job.get("delivered") and \
                job.get("status") in ("done", "error", "cancelled"):
            async def _mark_unread_later(_job=job, _sid=sid, _text=final_text):
                try:
                    await asyncio.sleep(3)
                    # 这 3 秒里客户端收到了 done（delivered）→ 不算离线；
                    # 已经被 ack 过（acked）→ 别再补标，否则红点会被"复活"
                    if _job.get("delivered") or _job.get("acked"):
                        return
                    _job["unread"] = True
                    ok = sessions_store.mark_unread(_sid, {
                        "status": _job.get("status"),
                        "chars": len(_text),
                        "text": _text,
                        "seconds": round((_job.get("ended") or time.time())
                                         - (_job.get("started") or time.time()), 1),
                    })
                    _job_save(_job, force=True)
                    if ok:
                        log("任务离线收尾 → 已挂未读 sid=%s（%d 字）"
                            % (_sid, len(_text)))
                except Exception as exc:
                    log("未读标记失败：%r" % exc)
            try:
                asyncio.ensure_future(_mark_unread_later())
            except Exception as e:
                log("未读标记排队失败：%r" % e)
        log("agent 任务结束 sid=%s status=%s 字数=%d 用时=%.1fs 已落库=%s"
            % (sid or "-", job.get("status"), len(final_text),
               (job["ended"] - job["started"]), bool(job.get("saved"))))
        # 2026-12-30 基准采集：工具调用次数 / 上下文 token / 思考字数 → 日后优化对比
        try:
            perf("agent_done", sid=(sid or "-"), status=job.get("status") or "",
                 chars=len(final_text), think_chars=len(final_thinking),
                 tools=len(tool_log),
                 tool_names=",".join(str(x.get("name") or "") for x in tool_log)[:80],
                 ctx_tok=int((done_ev or {}).get("context_tokens") or 0),
                 sec=round(job["ended"] - job["started"], 1),
                 saved=bool(job.get("saved")))
        except Exception:
            pass


def _job_from_ledger(t):
    """统一任务账本的一条 direct 任务 → 旧 /api/agent/job 的响应形状（兼容层）。

    2026-12-14：内存没有、JSON 快照也被清掉时，仍能从 tasks.db 回出会话最新一条
    direct 任务（text/thinking/tools/done/state），手机断线重连不再返回 none。
    """
    if not t:
        return None
    r = t.get("result") or {}
    st = t.get("state")
    if st == "done":
        status = "done"
    elif st == "cancelled":
        status = "cancelled"
    elif st in ("running", "waiting"):
        status = "running"
    else:
        err = str(t.get("error") or "")
        status = "interrupted" if (r.get("interrupted") or "服务端重启" in err
                                   or "服务端已重启" in err) else "error"
    done = dict(r.get("done") or {})
    for k in ("seconds", "model", "rounds", "context_tokens", "budget", "junk"):
        if r.get(k) is not None and k not in done:
            done[k] = r.get(k)
    return {
        "sid": t.get("session_id") or "", "status": status,
        "text": r.get("text") or "",
        "thinking": r.get("thinking") or done.get("reasoning") or "",
        "started": t.get("started"), "ended": t.get("finished"),
        "error": t.get("error") or "", "saved": bool(r.get("saved") or st == "done"),
        "interrupted": bool(r.get("interrupted")), "unread": bool(r.get("unread")),
        "done": done, "tools": r.get("tools") or [],
        "task_id": t.get("id") or "",
    }


async def h_agent_job(request):
    """查某个会话的后台任务状态（手机重连后据此取结果）。

    ★ 2026-12-06：内存里没有时**回读盘上快照**（wb_api 重启过也能答，
    跑一半的会显示 interrupted + 已生成文字），不再直接返回 none。
    ★ 2026-12-14：连 JSON 快照都没有时回落到统一任务账本（tasks.db 最近的 direct 任务）。
    """
    sid = (request.query.get("session_id") or "").strip()
    job = _AGENT_JOBS.get(_job_key(sid))
    if not job and sid:
        try:
            d = json.loads(_job_path(sid).read_text(encoding="utf-8"))
            if isinstance(d, dict):
                d["subs"] = set()
                d["task"] = None
                # 盘上说 running，本进程却没有这个 task → 上一代进程死了没人收尾。
                # 一律按 interrupted 报（fail-closed：宁可说没跑完，不能假装还在跑）。
                if d.get("status") == "running":
                    d["status"] = "interrupted"
                    d["interrupted"] = True
                    d["ended"] = d.get("ended") or time.time()
                    d["error"] = d.get("error") or (
                        "服务端已重启，本轮中断（已生成 %d 字）。重发同一句可继续。"
                        % len(d.get("text") or ""))
                    _job_save(d, force=True)
                job = d
                _AGENT_JOBS[_job_key(sid)] = d
        except Exception:
            job = None
    if not job and sid and tasks_mod is not None:
        try:
            _lt = tasks_mod.latest_direct_task(sid)
            _lj = _job_from_ledger(_lt) if _lt else None
            if _lj:
                _lj["subs"] = set()
                _lj["task"] = None
                job = _lj
                _AGENT_JOBS[_job_key(sid)] = _lj
                log("agent/job 无快照 → 回落任务账本 sid=%s task=%s" % (sid, _lt.get("id")))
        except Exception as e:
            log("agent/job 任务账本回落失败：%r" % e)
    if not job:
        return web.json_response({"ok": True, "status": "none", "running": False,
                                  "text": "", "session_id": sid, "unread": False})
    # ★ 加固：?ack=1 表示"手机已经看到结果了"，顺手把红点灭掉
    was_unread = bool(job.get("unread"))
    if was_unread and (request.query.get("ack") or "").lower() in ("1", "true", "yes"):
        try:
            job["unread"] = False
            job["acked"] = True     # 挡住 finally 里那个延迟 3 秒的补标任务
            sessions_store.clear_unread(sid)
            _job_save(job, force=True)
        except Exception:
            pass
    return web.json_response({
        "ok": True, "session_id": sid, "status": job.get("status"),
        "running": job.get("status") == "running",
        "text": job.get("text") or "", "error": job.get("error"),
        "started": job.get("started"), "ended": job.get("ended"),
        "saved": bool(job.get("saved")),
        "interrupted": bool(job.get("interrupted")),
        "unread": was_unread,
        # 2026-12-14：任务账本的 id / 思考全文（旧客户端忽略新字段即可）
        "task_id": job.get("task_id") or "",
        "thinking": job.get("thinking") or (job.get("done_ev") or {}).get("reasoning") or "",
        "done": job.get("done_ev") or job.get("done") or {},
        # 盘上存的是名字，内存里是 {name,args} —— 两种都要能读（2026-12-06 实测踩到）
        "tools": [x.get("name") if isinstance(x, dict) else x
                  for x in (job.get("tools") or [])],
    })


async def h_agent_cancel(request):
    """取消某个会话正在跑的后台任务（手机「停止」按钮）。

    ★ 2026-12-06 外部审计：任务与连接解耦后，断本地连接 ≠ 停止任务。
    没有这个端点的话，手机上点「停止」只是不再看，PC 上照跑 —— 假按钮。
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    sid = (body.get("session_id") or request.query.get("session_id") or "").strip()
    job = _AGENT_JOBS.get(_job_key(sid))
    if not job or job.get("status") != "running":
        return web.json_response({"ok": True, "cancelled": False,
                                  "status": (job or {}).get("status") or "none"})
    task = job.get("task")
    if task is not None and not task.done():
        try:
            task.cancel()
        except Exception:
            pass
    job["status"] = "cancelled"
    job["error"] = "用户手动停止"
    _job_save(job, force=True)
    log("agent 任务被用户取消 sid=%s" % (sid or "-"))
    return web.json_response({"ok": True, "cancelled": True, "session_id": sid})


# ======================================================================
# 2026-12-13：D 旁路秒回（不占模型槽）
#   只处理**确定性**问题：现在几点/几号/星期几、模型在不在、显存。
#   刻意保守：命中就给答案，没命中照常走 agent，绝不猜。
# ======================================================================
_BYPASS_TIME_RE = re.compile(r"^(现在|当前)?\s*(几点|什么时间|日期|几号|周几|星期几|今天.*(几号|星期|日期))[？?。\s]*$")
_BYPASS_STAT_RE = re.compile(r"(模型|llama|GPU|显卡|显存|内存|PC|电脑).{0,6}(在不在|状态|可用|还活着|多少|占用)")


def _gpu_mem_line():
    try:
        import subprocess
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=4,
                             creationflags=0x08000000)
        used, total = [x.strip() for x in (out.stdout or "").strip().split(",")[:2]]
        return "显存 %s / %s MiB" % (used, total)
    except Exception:
        return ""


async def _bypass_answer(text):
    """命中就返回一段纯文本答案，否则 None。"""
    s = (text or "").strip()
    if not s or len(s) > 40:
        return None
    try:
        if _BYPASS_TIME_RE.search(s):
            from datetime import datetime
            now = datetime.now()
            wk = "一二三四五六日"[now.weekday()]
            return "现在是 %s（星期%s）。" % (now.strftime("%Y-%m-%d %H:%M:%S"), wk)
        if _BYPASS_STAT_RE.search(s):
            alive = await _llm_alive(timeout=2.0)
            gpu = await asyncio.to_thread(_gpu_mem_line)
            return "文本模型：%s%s" % ("在线" if alive else "不在场（可能在出图模式）",
                                      ("；" + gpu) if gpu else "")
    except Exception as e:
        log("旁路回答失败：%r" % e)
    return None


async def h_handoff_list(request):
    """GET /api/handoff —— 接力摘要库清单 + 统计（手机端展示用）。"""
    try:
        import handoff_store as _hs
        files = sorted(_hs.DIR.glob("*.md"), key=lambda q: q.stat().st_mtime, reverse=True)
        items = []
        for f in files[:50]:
            try:
                head = open(f, encoding="utf-8", errors="replace").read(600)
            except Exception:
                head = ""
            items.append({"file": f.name, "bytes": f.stat().st_size,
                          "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime)),
                          "preview": " ".join(head.split())[-200:]})
        return web.json_response({"ok": True, "lib": _hs.LIB, "dir": str(_hs.DIR),
                                  "stats": _hs.stats(), "items": items})
    except Exception as e:
        return web.json_response({"ok": False, "error": "E_HANDOFF", "message": str(e)}, status=500)


def _agent_parse_opts(body):
    """解析 /api/agent/stream 与 /api/agent/submit 共用的参数（2026-12-14 抽取）。"""
    # ★ 2026-12-04：max_rounds 不传就**自适应**（由 agent 按真实 n_ctx 决定）。
    #   以前写死 4，是 16K 时代的产物；128K 下等于白扔 7/8 容量。
    #   显式传值仍然尊重（上限 12 防客户端把延迟/预算顶爆）。
    max_rounds = None
    if body.get("max_rounds") is not None:
        try:
            max_rounds = max(1, min(12, int(body["max_rounds"])))
        except Exception:
            max_rounds = None
    # ★ 2026-12-02 评审 B-F10：以前这两个参数被**静默忽略**（手机上的两个滑块形同虚设）。
    #   现在真正生效，并做上限钳制（别让客户端把上下文预算顶爆）。
    # ★ Qwen4（2026-12-04）：不传 temperature 就用模型画像的采样参数
    #   （思考 1.0/0.95/20，非思考 0.7/0.80/20 + presence_penalty 1.5）。
    #   以前这里硬写 0.6 —— 两套参数哪套都不是。
    temperature = None
    if body.get("temperature") is not None:
        try:
            temperature = float(body["temperature"])
        except Exception:
            temperature = None
    thinking = body.get("thinking")
    if thinking is not None:
        thinking = bool(thinking)
    # ★ 2026-12-04：回答上限默认 1500 → 2500（128K 下预算充裕，长答案不再被截）。
    #   这是**上限**不是必用量，不影响短回答的延迟。
    try:
        max_tokens = int(body.get("max_tokens") or 2500)
    except Exception:
        max_tokens = 2500
    if temperature is not None:
        temperature = max(0.0, min(2.0, temperature))
    max_tokens = max(256, min(4096, max_tokens))
    return {"max_rounds": max_rounds, "temperature": temperature,
            "thinking": thinking, "max_tokens": max_tokens}


_AGENT_WIRE_SEP = "\x01"


def _agent_unwire_sid(body):
    """v2 手机 LocalServer 只透传 session_id、不透传 client_msg_id（原生代码限制）。

    新壳将该幂等键附在 session_id 末尾：`<sid>\\x01<client_msg_id>`；这里在进入任何
    业务逻辑前拆回 `session_id` 和顶层 `client_msg_id`。没有分隔符的旧请求不受影响。
    """
    raw = body.get("session_id")
    if isinstance(raw, str) and _AGENT_WIRE_SEP in raw:
        sid, _sep, cmid = raw.partition(_AGENT_WIRE_SEP)
        body["session_id"] = sid.strip()
        cm = cmid.strip()[:80]
        if cm and not str(body.get("client_msg_id") or "").strip():
            body["client_msg_id"] = cm


def _agent_cmid(request, body):
    """取并校验 client_msg_id（兼容 Idempotency-Key 头）。返回 (id, error)。"""
    cmid = str(body.get("client_msg_id") or request.headers.get("Idempotency-Key") or "").strip()
    if cmid and (len(cmid) > 80 or not re.fullmatch(r"[A-Za-z0-9_.:\-]+", cmid)):
        return None, "client_msg_id 非法（只允许字母数字 _ . : -，≤80）"
    if cmid:
        body["client_msg_id"] = cmid
    return cmid, ""


def _agent_request_sha(sid, msgs, opts, body, public=False):
    """同一条用户意图的请求指纹：内容/会话/参数/通道任一不同都算不同请求。"""
    obj = {"v": 2, "sid": sid or "", "msgs": msgs or [], "opts": opts or {},
           "after_task_id": str(body.get("after_task_id") or "")[:64],
           "handoff": body.get("handoff") or "", "public": bool(public)}
    raw = json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(raw.encode("utf-8", "ignore")).hexdigest()


def _agent_idem_lookup(cmid, req_sha):
    """('miss'|'hit'|'conflict', rec)；只看持久 idem_keys，不再用 tasks.find_idem 的旧窗口。"""
    if not cmid or tasks_mod is None:
        return "miss", None
    rec = tasks_mod.idem_get(cmid)
    if not rec:
        return "miss", None
    if (rec.get("request_sha") or "") != (req_sha or ""):
        return "conflict", rec
    return "hit", rec


def _agent_replay_job_from_task(t, sid, sig, cur_public):
    """幂等命中旧任务且没有活 job 时，造一个只读回放 job（不启动执行，不写会话）。"""
    res = t.get("result") or {}
    st = t.get("state")
    status = {"done": "done", "failed": "error", "cancelled": "error"}.get(st, "error")
    job = {"sid": sid, "status": status, "text": res.get("text") or "", "subs": set(),
           "started": t.get("started") or t.get("created"), "ended": t.get("finished"),
           "error": t.get("error") or None, "user_sig": sig, "task": None,
           "task_id": t.get("id"), "saved": True, "public": cur_public,
           "delivered": True, "unread": False,
           "thinking": res.get("thinking") or "", "tools": res.get("tools") or []}
    _d = res.get("done")
    if isinstance(_d, dict):
        job["done_ev"] = _d
    return job


async def _agent_ensure_job(request, body, msgs, opts):
    """拿到（或新建）这一轮会话的 agent job。返回 (job, mode, err_message)。

    2026-12-14 深夜：从 h_agent_stream 里抽出，新的 POST /api/agent/submit 也走
    同一条「取/建 job」路径（同一 session 同一组 messages 在跑/刚完成 → 复用同 job，
    所以 submit → 重发 stream 订阅 不会重复执行）。
    """
    sid = (body.get("session_id") or "").strip()
    # 2026-12-20：手机发件箱的幂等键（client_msg_id）必须是“持久映射 + 同事务建任务”。
    # 旧 tasks.find_idem 的 900 秒窗口/无唯一约束不再作为这里的去重依据。
    cur_public = bool(request.get("wb_public"))
    _cmid, _cmerr = _agent_cmid(request, body)
    if _cmerr:
        return None, "input", _cmerr
    _req_sha = _agent_request_sha(sid, msgs, opts, body, cur_public) if _cmid else ""
    max_rounds = opts.get("max_rounds")
    temperature = opts.get("temperature")
    thinking = opts.get("thinking")
    max_tokens = opts.get("max_tokens")
    # ★ 2026-12-06：任务与连接解耦（断连不停跑）。
    #   同一会话只跑一个 job：重连/重发 → 订阅正在跑的那个；
    #   刚跑完的同一请求（5 分钟内）→ 直接回放结果，不重复干活。
    sid_key = _job_key(sid)
    sig = _msgs_sig(msgs)
    job = _AGENT_JOBS.get(sid_key)
    reuse = False
    _ist, _irec = ("miss", None)
    if _cmid:
        _ist, _irec = _agent_idem_lookup(_cmid, _req_sha)
        if _ist == "conflict":
            return None, "conflict", ("client_msg_id 已被另一条不同内容/参数的请求占用；"
                                       "自动重发请原样重试，重新提问请换新 id。")
    # 旧客户端（没有 client_msg_id）保留“同 session 同最后一条 user”的兼容复用。
    # **带 client_msg_id 的新请求不能走这条旧路**：手动重试可能发相同文字但用新 id，
    # 若仍按签名回放旧 job，会永远不产生第二次执行（2026-12-20 真机回归抓到）。
    if job and job.get("status") == "running" and not _cmid:
        # 2026-12-16：公网/本机不是同一条通道 —— 不能复用对方的 job（会拿到私网全工具集结果）
        if bool(job.get("public")) != cur_public:
            return None, "busy", "这个会话正在另一条通道里跑，等它结束再发。"
        if sig and job.get("user_sig") and sig != job.get("user_sig"):
            # 上一轮还在跑，这次是**新**问题：不能把旧流当答案，明确回忙
            return None, "busy", "上一轮还在后台跑，等它结束再发（结果会自动出现在会话里）。"
        reuse = True
        log("agent 任务已在跑，本次只订阅（sid=%s 已生成 %d 字）"
            % (sid or "-", len(job.get("text") or "")))
    elif job and job.get("user_sig") == sig and job.get("status") == "done" \
            and bool(job.get("public")) == cur_public \
            and job.get("ended") and time.time() - job["ended"] < _AGENT_REUSE_SEC \
            and not _cmid:
        reuse = True
        log("同一个请求刚跑完（%.0fs 前，%s），直接回放结果"
            % (time.time() - job["ended"], job.get("status")))
    # 幂等命中：没有同会话活 job 时（例如 stream 先到 / 服务重启后），
    # 不新起 job/不改旧任务 —— 有旧结果就造只读回放 job；旧任务仍在跑就回忙，
    # 让调用方按 task_id 去查。真正的并发唯一性由 create_direct_task_once 的事务保证。
    if _cmid and not reuse:
        if _ist == "hit":
            _it = tasks_mod.get(_irec.get("task_id") or "") if tasks_mod is not None else None
            if _it is None:
                return None, "gone", "该 client_msg_id 对应的任务记录已不存在；不会自动重新执行。"
            _live = None
            for _j in _AGENT_JOBS.values():
                if _j.get("task_id") == _it.get("id") and _j.get("status") == "running":
                    _live = _j
                    break
            if _live is not None and bool(_live.get("public")) == cur_public:
                return _live, "reuse", ""
            if _it.get("state") in ("waiting", "running"):
                return None, "busy", ("已有相同请求在执行（task_id=%s），请查任务，不要再次发起。"
                                      % _it.get("id"))
            _rj = _agent_replay_job_from_task(_it, sid, sig, cur_public)
            _AGENT_JOBS[sid_key] = _rj
            log("agent 幂等命中旧任务 %s → 只读回放，不重复执行" % _it.get("id"))
            return _rj, "reuse", ""
    if not reuse:
        if job and job.get("status") == "running":
            # 带新 client_msg_id 的 miss 没走“按签名复用旧 job”的兼容路径；
            # 同会话已有另一个 job 在跑时不能造第二个并发 job。
            return None, "busy", "上一轮还在后台跑，等它结束再发（结果会自动出现在会话里）。"
        _job_purge()
        job = {"sid": sid, "status": "running", "text": "", "subs": set(),
               "started": time.time(), "ended": None, "error": None,
               "user_sig": sig, "task": None, "saved": False, "public": cur_public,
               # ★ 加固：delivered=收尾事件真的写给了某个客户端；没人看就不再置位
               "delivered": False, "unread": False}
        # ★ 2026-12-14：直连 /api/agent/stream 的 Pi 任务也入统一任务账本（tasks.db,
        #   source='direct'）→ /api/tasks 能列出/查详情，重启后还在；_run_agent_job
        #   每次 _job_save 同步 state/text/thinking/tools。失败不影响执行（降级旧路径）。
        try:
            if tasks_mod is not None:
                _ltitle = ""
                for _mm in reversed(msgs or []):
                    if isinstance(_mm, dict) and _mm.get("role") == "user":
                        _cc = _mm.get("content")
                        if isinstance(_cc, list):
                            _cc = " ".join(str(x.get("text") or "") for x in _cc
                                           if isinstance(x, dict))
                        _ltitle = " ".join(str(_cc or "").split())[:60]
                        break
                _lsnap = tasks_mod._sanitize({
                    "messages": msgs, "max_rounds": max_rounds,
                    "temperature": temperature, "max_tokens": max_tokens,
                    "thinking": thinking,
                    "after_task_id": (body.get("after_task_id") or "")[:64],
                    "handoff": body.get("handoff") or "",
                })
                _lt, _ihow = tasks_mod.create_direct_task_once(
                    engine=_agent_engine(), params=_lsnap,
                    session_id=sid, title=_ltitle or "文本任务",
                    idem_key=_cmid, idem_sha=_req_sha)
                if _ihow == "hit":
                    # 另一创建者已先落库（正常单进程不走这；防交叉进程/重入）。
                    if _lt is None:
                        return None, "gone", "该 client_msg_id 对应的任务记录已不存在；不会自动重新执行。"
                    if _lt.get("state") in ("waiting", "running"):
                        return None, "busy", ("已有相同请求在执行（task_id=%s），请查任务，不要再次发起。"
                                              % _lt.get("id"))
                    _hit_job = _agent_replay_job_from_task(_lt, sid, sig, cur_public)
                    _AGENT_JOBS[sid_key] = _hit_job
                    log("agent 幂等命中旧任务 %s → 只读回放，不重复执行" % _lt.get("id"))
                    return _hit_job, "reuse", ""
                job["task_id"] = _lt["id"]
        except Exception as e:
            if type(e).__name__ == "IdemConflict":
                return None, "conflict", ("client_msg_id 已被另一条不同内容/参数的请求占用；"
                                           "自动重发请原样重试，重新提问请换新 id。")
            # v2.0 Phase 1：持久化优先于执行。入账失败不能继续跑出无 task_id 的幽灵任务。
            log("直连任务入账失败，拒绝执行（持久化优先）：%r" % e)
            return None, "persist", ("任务入账失败，未开始执行；请稍后重试（不会产生无账本的任务）。")
        if not job.get("task_id"):
            return None, "persist", ("任务入账失败（缺少 task_id），未开始执行；请稍后重试。")
        _AGENT_JOBS[sid_key] = job
        # 提问先落库：任务要跑几分钟，这期间界面/历史里也该看得见
        if sid:
            try:
                last_user = None
                for m in msgs:
                    if m.get("role") == "user":
                        last_user = m
                if last_user is not None:
                    # ★ 手机断线后重发同一条 → 别把提问重复写进会话
                    _dup = False
                    try:
                        _sess = sessions_store.load(sid) or {}
                        _prev = (_sess.get("messages") or [])
                        if _prev and _prev[-1].get("role") == "user" \
                                and _prev[-1].get("content") == last_user.get("content"):
                            _dup = True
                    except Exception:
                        pass
                    if not _dup:
                        sessions_store.append(sid, "user", last_user.get("content"))
            except Exception as e:
                log("用户消息落库失败：%r" % e)
        lock = _session_lock(sid)
        job["task"] = asyncio.create_task(_run_agent_job(job, msgs, {
            "max_rounds": max_rounds, "temperature": temperature,
            "max_tokens": max_tokens, "thinking": thinking,
            # 2026-12-13（A）：前置任务接力 —— 显式挑字段，别让调用方随便塞
            "after_task_id": (body.get("after_task_id") or "")[:64],
            "handoff": body.get("handoff") or "",
            # 2026-12-08：公网来的请求只挂只读工具集（没有 run_sandboxed/edit_file）
            "_public": bool(request.get("wb_public")),
        }, lock))
        _job_save(job, force=True)
        log("agent 后台任务已启动 sid=%s（与连接解耦）" % (sid or "-"))
    return job, ("reuse" if reuse else "started"), ""


async def h_agent_stream(request):
    """Agent 编排：真实工具调用 + 动态多轮，SSE 输出。"""
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    _agent_unwire_sid(body)
    msgs = body.get("messages")
    if not msgs:
        return web.json_response({"ok": False, "error": "E_INPUT",
                                  "message": "messages 不能为空"}, status=400)
    # 2026-12-20 审计：直连 agent 也支持顶层图片附件（与 /api/chat 同一套校验）。
    msgs, _attach_err = _expand_attachment(body)
    if _attach_err:
        return web.json_response({"ok": False, "error": "E_ATTACH",
                                  "message": _attach_err}, status=400)
    sid = (body.get("session_id") or "").strip()
    _opts = _agent_parse_opts(body)
    _cmid_in, _cmerr_in = _agent_cmid(request, body)
    if _cmerr_in:
        return web.json_response({"ok": False, "error": "E_INPUT",
                                  "message": _cmerr_in}, status=400)
    max_rounds = _opts["max_rounds"]
    temperature = _opts["temperature"]
    thinking = _opts["thinking"]
    max_tokens = _opts["max_tokens"]

    hdrs = {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
    }
    hdrs.update(cors_headers())
    resp = web.StreamResponse(headers=hdrs)
    await resp.prepare(request)
    # D：确定性小问题旁路 —— 不建任务、不占模型槽
    try:
        _lu = None
        for _m in msgs:
            if isinstance(_m, dict) and _m.get("role") == "user":
                _lu = _m
        _utext = (_lu or {}).get("content")
        if isinstance(_utext, list):
            _utext = " ".join(str(x.get("text", "")) for x in _utext if isinstance(x, dict))
        _by = await _bypass_answer(str(_utext or ""))
    except Exception:
        _by = None
    if _by:
        try:
            await resp.write(("data: " + json.dumps({"type": "delta", "text": _by},
                                                    ensure_ascii=False) + "\n\n").encode("utf-8"))
            await resp.write(("data: " + json.dumps(
                {"type": "done", "rounds": 0, "tools": [], "seconds": 0.0,
                 "bypass": True, "model": "local-bypass"}, ensure_ascii=False) + "\n\n").encode("utf-8"))
            await resp.write_eof()
        except Exception:
            pass
        log("旁路秒回：%s" % str(_utext or "")[:30])
        return resp

    _hb = _hb_start(resp)          # ★ 2026-12-10：prefill / 工具执行期间的心跳

    # ★ 2026-12-09：断线补发。
    #   实测事故：手机 21:09 断开，21:22 PC 后台跑完 2515 字，用户重连后
    #   界面停在断点、看不到结果，以为"PC 端超时断了"。
    #   PC 侧早就挂了未读（sessions.unread），但前端不一定会去取。
    #   这里在流一开始主动推一帧 recover：认这个 type 就能直接上屏，
    #   不认也就多收一帧、不影响后面正常输出（降级安全）。
    _recovered = None
    if sid:
        try:
            _u = (sessions_store.load(sid) or {}).get("unread") or {}
            _txt = str(_u.get("text") or "")
            _think = str(_u.get("thinking") or "")
            if not _txt:
                _s = sessions_store.load(sid) or {}
                for _m in reversed(_s.get("messages") or []):
                    if _m.get("role") == "assistant":
                        _txt = str(_m.get("content") or "")
                        _think = str((_m.get("meta") or {}).get("thinking") or "")
                        break
            if _txt:
                _recovered = _txt
                await _hb_stop(_hb)
                await resp.write(("data: " + json.dumps(
                    {"type": "recover", "session_id": sid,
                     "status": _u.get("status") or "done",
                     "chars": len(_txt), "text": _txt,
                     "thinking": _think,
                     "reasoning_chars": len(_think),
                     "message": "上次你不在时跑完的结果（%d 字），已补上"
                                % len(_txt)},
                    ensure_ascii=False) + "\n\n").encode("utf-8"))
                sessions_store.clear_unread(sid)
                log("重连补发未读结果 sid=%s（%d 字）" % (sid, len(_txt)))
        except Exception as _e:
            log("补发未读失败：%r" % _e)

    # ★ 出图模式会停掉 llama-server（腾显存）→ 提前探测，给结构化错误码，
    #   而不是让用户等 2 秒超时后看一句英文 socket 错误（评审 A-F05）。
    if not await _llm_alive():
        await _hb_stop(_hb)
        try:
            await resp.write(("data: " + json.dumps(
                {"type": "error", "error": "E_LLM_OFFLINE",
                 "message": "文本模型不在场（出图模式占着显存，会停掉 llama-server）。"
                            "请先切回文本模式再问。"},
                ensure_ascii=False) + "\n\n").encode("utf-8"))
        except Exception:
            pass
        try:
            await resp.write_eof()
        except Exception:
            pass
        return resp

    _job, _jmode, _jerr = await _agent_ensure_job(request, body, msgs, _opts)
    if _jerr:
        _jcode = {"conflict": "E_IDEM_CONFLICT", "gone": "E_IDEM_GONE",
                  "input": "E_INPUT", "persist": "E_PERSIST"}.get(_jmode, "E_BUSY")
        await _hb_stop(_hb)
        try:
            await resp.write(("data: " + json.dumps(
                {"type": "error", "error": _jcode, "message": _jerr},
                ensure_ascii=False) + "\n\n").encode("utf-8"))
            await resp.write_eof()
        except Exception:
            pass
        return resp
    job = _job


    # 订阅：先补当前进度，再收增量。客户端断线只退订，任务继续。
    q = asyncio.Queue(maxsize=4000)
    job.setdefault("subs", set()).add(q)
    try:
        plain_on = _want_plain(body, request)

        async def _send(ev, _raw=False):
            # plain 模式：丢掉逐字 delta，只在收尾时发一次转换后的全文
            if plain_on and not _raw:
                t = ev.get("type")
                if t == "delta":
                    return
                if t == "replace" and isinstance(ev.get("text"), str):
                    ev = dict(ev, text=mdplain.to_plain(ev["text"]))
                elif t == "done":
                    txt = job.get("text") or ""
                    if txt:
                        await _send({"type": "replace",
                                     "text": mdplain.to_plain(txt)}, _raw=True)
                    ev = dict(ev, plain=True)
            # ★ 2026-12-10：注释心跳只在**真正的正文/终态帧**之前停。
            #   保活 ping、status、tool_call 期间继续按 2 秒一行 —— 工具执行可能跑几分钟，
            #   期间只有这些帧，光靠原来 5 秒一次的保活帧达不到「每 2–3 秒一行」。
            #   注释只会落在帧与帧之间：每一帧都是一次 resp.write，不会被插进中间。
            if ev.get("type") in ("delta", "replace", "done", "error", "recover"):
                await _hb_stop(_hb)
            await resp.write(("data: " + json.dumps(ev, ensure_ascii=False) + "\n\n").encode("utf-8"))
            # ★ 加固：真写出去才算"送达"。手机拿到 done → 清未读；没拿到 → finally 里挂未读
            if ev.get("type") == "done":
                job["delivered"] = True
                try:
                    if job.get("unread"):
                        job["unread"] = False
                        job["acked"] = True
                        sessions_store.clear_unread(job.get("sid") or "")
                        _job_save(job, force=True)
                except Exception:
                    pass

        # 2026-12-14：首帧告诉客户端 task_id（凭它可查 /api/tasks/{id}，也用于断线恢复）
        if job.get("task_id"):
            await _send({"type": "task", "task_id": job.get("task_id"),
                         "session_id": sid, "status": job.get("status")}, _raw=True)
        if job.get("text"):
            await _send({"type": "replace", "text": job["text"]})
        _done_src = job.get("done_ev") or job.get("done")
        if job.get("status") != "running" and _done_src:
            # 重连/重发回放：补一条 done，前端才会算时长、显示工具与 token
            await _send(dict(_done_src, type="done"))
        elif job.get("status") not in ("running", None):
            # 失败/中断：也要给前端一个明确的终态，别让它干等心跳
            await _send({"type": "done", "status": job.get("status"),
                         "error": job.get("error")})
        while True:
            if job.get("status") != "running" and q.empty():
                break
            try:
                ev = await asyncio.wait_for(q.get(), timeout=5.0)
            except asyncio.TimeoutError:
                # 心跳：保住长连接，也顺手复查任务是否已收尾
                if job.get("status") == "running":
                    await _send({"type": "ping", "t": int(time.time())})
                continue
            if ev.get("type") == "__job_end__":
                break
            await _send(ev)
        job["subs"].discard(q)
        await _hb_stop(_hb)
        try:
            await resp.write_eof()
        except Exception:
            pass
    except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
        job["subs"].discard(q)
        await _hb_stop(_hb)
        log("客户端断开 → 后台任务继续跑（sid=%s 状态=%s）"
            % (sid or "-", job.get("status")))
    except asyncio.CancelledError:
        job["subs"].discard(q)
        await _hb_stop(_hb)
        log("客户端断开（协程被取消）→ 后台任务继续跑（sid=%s 状态=%s）"
            % (sid or "-", job.get("status")))
    except Exception as e:
        job["subs"].discard(q)
        await _hb_stop(_hb)
        log("SSE 写回失败：%r（后台任务继续）" % e)
    return resp


async def h_agent_submit(request):
    """POST /api/agent/submit — 2026-12-14 深夜：只提交、不拖 SSE。

    body 与 /api/agent/stream 相同。马上回 {ok, task_id, session_id, status, reused}；
    PC 后台继续跑（和连接解耦）。之后：
      · GET /api/tasks/{task_id} 取状态/全文/thinking（重启后也在）
      · 或再 POST /api/agent/stream 同一 body（复用同一 job，不会重复执行）去收流
    幂等：同一 session 同一 messages 在跑/刚跑完 → 同一 task_id。
    确定性小问题旁路直接回 {bypass:true,text}；模型不在场 → 503 E_LLM_OFFLINE。
    """
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    _agent_unwire_sid(body)
    msgs = body.get("messages")
    if not msgs:
        return web.json_response({"ok": False, "error": "E_INPUT",
                                  "message": "messages 不能为空"}, status=400)
    # 2026-12-20 审计：/api/agent/submit 也统一展开顶层图片附件并写回 body。
    msgs, _attach_err = _expand_attachment(body)
    if _attach_err:
        return web.json_response({"ok": False, "error": "E_ATTACH",
                                  "message": _attach_err}, status=400)
    sid = (body.get("session_id") or "").strip()
    _opts = _agent_parse_opts(body)
    _cmid, _cmerr = _agent_cmid(request, body)
    if _cmerr:
        return web.json_response({"ok": False, "error": "E_INPUT",
                                  "message": _cmerr}, status=400)
    _req_sha = (_agent_request_sha(sid, msgs, _opts, body, bool(request.get("wb_public")))
                if _cmid else "")

    def _idem_hit():
        if not _cmid or tasks_mod is None:
            return None
        _st, _rec = _agent_idem_lookup(_cmid, _req_sha)
        if _st == "conflict":
            return web.json_response(
                {"ok": False, "error": "E_IDEM_CONFLICT",
                 "message": "client_msg_id 已被另一条不同内容/参数的请求占用；"
                            "自动重发请原样重试，重新提问请换新 id。",
                 "idempotent": False}, status=409)
        if _st != "hit":
            return None
        _t = tasks_mod.get(_rec.get("task_id") or "")
        if _t is None:
            return web.json_response(
                {"ok": False, "error": "E_IDEM_GONE",
                 "message": "该 client_msg_id 对应的任务记录已不存在；不会自动重新执行。",
                 "task_id": _rec.get("task_id")}, status=410)
        return web.json_response({
            "ok": True, "bypass": False, "task_id": _t.get("id"),
            "session_id": _t.get("session_id") or sid,
            "status": _t.get("state") or "running",
            "reused": True, "idempotent": True, "source": "direct"})

    _hit = _idem_hit()
    if _hit is not None:
        return _hit

    _by = None
    try:
        _lu = None
        for _m in msgs:
            if isinstance(_m, dict) and _m.get("role") == "user":
                _lu = _m
        _utext = (_lu or {}).get("content")
        if isinstance(_utext, list):
            _utext = " ".join(str(x.get("text", "")) for x in _utext if isinstance(x, dict))
        _by = await _bypass_answer(str(_utext or ""))
    except Exception:
        _by = None
    if _by:
        return web.json_response({"ok": True, "bypass": True, "text": _by,
                                  "task_id": None, "session_id": sid,
                                  "status": "done", "reused": False})

    _hit = _idem_hit()
    if _hit is not None:
        return _hit

    if not await _llm_alive():
        return web.json_response(
            {"ok": False, "error": "E_LLM_OFFLINE",
             "message": "文本模型不在场（出图模式占着显存，会停掉 llama-server）。"
                        "请先切回文本模式再问。"}, status=503)
    # 再查一次：_llm_alive 是 await，期间可能有并发的同 key 请求刚建好任务。
    _hit = _idem_hit()
    if _hit is not None:
        return _hit
    job, _mode, _err = await _agent_ensure_job(request, body, msgs, _opts)
    if _err:
        _code = {"conflict": "E_IDEM_CONFLICT", "gone": "E_IDEM_GONE",
                 "input": "E_INPUT", "persist": "E_PERSIST"}.get(_mode, "E_BUSY")
        _http = 400 if _mode == "input" else (410 if _mode == "gone" else (503 if _mode == "persist" else 409))
        return web.json_response({"ok": False, "error": _code, "message": _err},
                                 status=_http)
    return web.json_response({
        "ok": True, "bypass": False,
        "task_id": job.get("task_id"),
        "session_id": sid,
        "status": job.get("status"),
        "reused": _mode == "reuse",
        "source": "direct",
    })


# ---------------------------------------------------------------- 统一任务队列的执行器
# tasks.py 只管队列/状态/HTTP；真正干活在这里（要用到本模块里一堆现成的东西）。
# 规则（设计方案 §3.4）：单 worker 严格 FIFO；执行前才切引擎；失败自动重试一次。

def _task_append_user(sid, msgs):
    """把这一轮的提问落进会话（重发/重试时不重复写）。"""
    if not sid:
        return
    try:
        last_user = None
        for m in (msgs or []):
            if isinstance(m, dict) and m.get("role") == "user":
                last_user = m
        if last_user is None:
            return
        sess = sessions_store.load(sid) or {}
        prev = sess.get("messages") or []
        if prev and prev[-1].get("role") == "user" \
                and prev[-1].get("content") == last_user.get("content"):
            return
        sessions_store.append(sid, "user", last_user.get("content"))
    except Exception as e:
        log("队列任务：用户消息落库失败：%r" % e)


def _task_make_image_job(task, job_id=None):
    """按任务参数快照建一条出图记录（JOBS + 库），返回 job。

    纵深防御：params 一律经 media_gen.normalize_image_request 归一/校验后再建 job；
    ref_paths 不接受客户端提供，只由 ref_ids 在 state/refs 下重新推导。
    """
    p = dict(task.get("params") or {})
    p.pop("ref_paths", None)
    try:
        _norm = media_gen.normalize_image_request(sys.modules[__name__], p)
    except media_gen.MediaError as e:
        raise RuntimeError("影像任务参数非法（%s）：%s" % (e.code, e.message))
    _norm.pop("n", None)
    p.update(_norm)
    d = CFG["defaults"]
    idx = int(p.get("index") or 0)
    seed = p.get("seed")
    if seed is None or str(seed) == "":
        seed = int(time.time() * 1000 + idx * 7919) % (2 ** 31)
    else:
        seed = int(seed) + idx
    job = {
        "id": job_id or uuid.uuid4().hex[:12],
        "state": "queued",
        "progress": 0,
        "message": "排队中",
        "error": None,
        "prompt": (p.get("prompt") or "").strip(),
        "negative": p.get("negative", d.get("negative", "")),
        "width": int(p.get("width") or d.get("width", 1024)),
        "height": int(p.get("height") or d.get("height", 1024)),
        "steps": int(p.get("steps") or d.get("steps", 24)),
        "cfg": float(p.get("cfg", d.get("cfg", 3.0))),
        "seed": seed,
        "lora": p.get("lora"),
        "draft": bool(p.get("draft")),
        "model": str(p.get("model") or model_version() or ""),
        "created": time.time(),
        "started": None,
        "finished": None,
        "image_path": None,
        "meta": {"task": task["id"], "index": idx, "n": int(p.get("batch_n") or 1)},
    }
    eng = p.get("engine") or "moss"
    job.update({"engine": eng, "kind": p.get("kind") or ("video" if eng == "h3" else "image"),
                "ref_count": int(p.get("ref_count") or 0)})
    for k in ("loras", "ref_ids", "ref_paths", "h3_mode", "duration", "fps",
              "length", "resolution"):
        if p.get(k) is not None:
            job[k] = p.get(k)
    JOBS[job["id"]] = job
    JOB_ORDER.append(job["id"])
    while len(JOB_ORDER) > MAX_JOBS:
        old = JOB_ORDER.pop(0)
        JOBS.pop(old, None)
    _persist(job)
    return job


async def _workspace_ready(ws, task=None):
    """目标工作区是不是**真的**就绪（不信 MODE_STATE，直接探进程与端口）。

    engine 感知（SW-08/MA-09）：H3 任务只要求 8191 就绪 + 文本/8192/8193/8188 全停，
    不再被 8192 ComfyUI 的启动绑架。
    """
    try:
        engine = ((task or {}).get("params") or {}).get("engine") or ""
        async with aiohttp.ClientSession() as s:
            c_up, _ = await comfy_alive(s)
            l_up, _ = await llm_alive(s)
        busy = await asyncio.to_thread(
            _tasklist_running, ["llama-server.exe", "llama-cli.exe", "llama-completion.exe",
                                "strata.exe", "strata-vision.exe"])
        if ws == "text":
            # 注意：文本就绪 = 文本模型在应答 + 没有媒体实例在监听；**不能要求 not busy**
            # （busy 里包含 strata.exe/llama-server.exe，文本自己就在里面 → 恒 False，红队 B6）。
            return bool(l_up) and not any(_port_listening(p) for p in ALL_MEDIA_PORTS)
        if engine == "h3":
            if l_up or busy:
                return False
            h_up = await media_gen._probe("http://127.0.0.1:8191", timeout=3)
            return bool(h_up) and not _port_listening(8192) and not _port_listening(8193) and not _port_listening(8188)
        if not c_up or l_up or busy:
            return False
        return not (_port_listening(8191) or _port_listening(8193) or _port_listening(8188))
    except Exception:
        return False


def _blocking_image_jobs(task):
    """当前这个图像任务必须让路的出图记录。

    只认两种「真的有人在跑」：
      · 不属于任何队列任务的 running 记录（老接口 /api/image 直连跑着的）；
      · 属于「仍在 running 的队列任务」的 running 记录。
    其它一律不算阻塞：
      · queued —— 对应的队列任务本来就还没轮到，等它没意义；
      · 任务已结束（done/failed/cancelled/不存在）却停在 running 的僵尸记录 ——
        2026-12-07 实测风险：这种记录会让下一个图像任务在 _task_ensure_workspace 里
        白等到 3600 秒上限（队列看起来像卡死）。
    """
    jid = task.get("job_id")
    out = []
    for j in JOBS.values():
        if j.get("state") != "running" or j.get("id") == jid:
            continue
        owner = (j.get("meta") or {}).get("task")
        if not owner:
            out.append(j)                     # 直连 / 老路径，保守让路
            continue
        try:
            t = tasks_mod.get(owner) if tasks_mod is not None else None
        except Exception:
            t = None
        if t is not None and t.get("state") == "running":
            out.append(j)
    return out


async def _task_ensure_workspace(ws, task):
    """等资源空出来，再把 PC 切到任务需要的工作区。返回 (ok, err)。

    「当前任务优先保护」在这里落地：
      · 别的任务还在跑（直连的 agent / 图像 job）→ 等，不抢占
      · 引擎正在切换 → 等它切完
      · 都空出来了才发起切换；切换失败要如实报错（不硬上）
    """
    deadline = time.time() + 3600
    waited = 0.0
    logged = False
    while time.time() < deadline:
        if MODE_STATE.get("mode") == "switching" or MODE_STATE.get("target"):
            await asyncio.sleep(1.0)
            continue
        # 2026-12-20 审计：原来只对 ws=="text" 等直连 agent；队列要切 image 时
        # 直接进下面的 image 分支 → 条件满足就 _do_switch("image") 杀文本进程，
        # 正在跑/流式输出的直连 agent 被腰斩。保护必须两个方向都生效。
        if any(j.get("status") == "running" for j in _AGENT_JOBS.values()):
            if not logged and ws == "image":
                logged = True
                log("队列任务 %s：等待正在运行的直连 agent 结束，再切出图模式" % task["id"])
            await asyncio.sleep(1.0)
            continue
        if ws == "image":
            blk = _blocking_image_jobs(task)
            if blk:
                if not logged:
                    logged = True
                    log("队列任务 %s：等 %d 个正在跑的出图记录（%s）"
                        % (task["id"], len(blk), ", ".join(str(b.get("id")) for b in blk[:3])))
                waited += 1.0
                if waited >= 120 and int(waited) % 60 == 0:
                    log("队列任务 %s：已等 %.0f 秒，仍有出图记录在跑"
                        % (task["id"], waited))
                await asyncio.sleep(1.0)
                continue
        break
    if await _workspace_ready(ws, task):
        try:
            await _refresh_mode_idle()
        except Exception:
            pass
        return True, ""
    engine = ((task or {}).get("params") or {}).get("engine") or ""
    target_engine = "h3" if (ws == "image" and engine == "h3") else None
    log("队列任务 %s：PC 现在是 %s，切到 %s%s…" % (
        task["id"], MODE_STATE.get("mode"), ws, ("(h3)" if target_engine else "")))
    try:
        res = await _arb().switch(ws, engine=target_engine, reason="queue")
    except Exception as e:
        return False, "引擎切换异常：%s: %s" % (type(e).__name__, e)
    if res.get("ok") and await _workspace_ready(ws, task):
        if ws == "image":
            _touch_image_activity()
        return True, ""
    if res.get("ok"):
        return False, "切换到%s引擎后自检未通过" % ("图像" if ws == "image" else "文本")
    return False, (res.get("message") or res.get("error") or
                   "切换到%s引擎失败" % ("图像" if ws == "image" else "文本"))


async def _task_exec_image(task, emit):
    jid = task.get("job_id")
    job = JOBS.get(jid) if jid else None
    if job is None and jid and jobstore is not None:
        try:
            job = jobstore.get(jid)
            if job:
                JOBS[jid] = job
        except Exception:
            job = None
    if job is None:
        job = _task_make_image_job(task, job_id=jid)
        task["job_id"] = job["id"]
    # 重试前把上一轮的痕迹清掉，别让手机看到「失败」和「完成」同时存在
    job.update({"state": "queued", "progress": 0, "message": "排队中", "error": None,
                "started": None, "finished": None, "image_path": None})
    for _k in ("video_path", "poster_path", "video_bytes"):
        job.pop(_k, None)
    job.pop("prompt_id", None)
    _persist(job)
    _touch_image_activity()
    # 2026-12-30 基准采集：队列任务真正开始执行（queue_wait = 入队到开工的等待，含切模式时间）
    try:
        _created = float(task.get("created") or 0) or 0.0
        perf("image_task_start", task=task.get("id"), jid=job.get("id"),
             engine=job.get("engine") or "",
             queue_wait=(round(time.time() - _created, 1) if _created else None))
    except Exception:
        pass
    # 2026-12-08：登记「在等 ComfyUI」，探活方式 = 端口回连（ComfyUI 挂了秒级判定 dead）
    try:
        import witness as _wt
        _ch, _cp = _wt._split_base(CFG["comfy"]["base"])
        _wt.register(task["id"], "comfy_http", {"type": "port", "host": _ch, "port": _cp},
                     detail="ComfyUI %s" % CFG["comfy"]["base"])
    except Exception:
        pass
    emit({"type": "status", "text": "已提交到 ComfyUI"})
    runner = asyncio.ensure_future(run_image_job(job))
    last = None
    try:
        while not runner.done():
            await asyncio.sleep(1.0)
            # ComfyUI 提交成功后 job["message"] 不会变（一直是「排队中」），这里补成人话
            if job.get("state") == "running" and (job.get("message") or "") in ("排队中", ""):
                job["message"] = "生成中"
            cur = (job.get("state"), int(job.get("progress") or 0), job.get("message") or "")
            if cur != last:
                last = cur
                try:            # 出图每有变化（状态/步数）就算一次推进
                    import witness as _wt
                    _wt.progress(task["id"], note="%s %s%%" % (cur[0], cur[1]))
                except Exception:
                    pass
                emit({"type": "progress", "state": cur[0], "progress": cur[1], "message": cur[2]})
        await runner
    except asyncio.CancelledError:
        runner.cancel()
        try:
            await runner
        except Exception:
            pass
        job.update({"state": "error", "error": "用户停止", "message": "已停止",
                    "finished": time.time()})
        _persist(job)
        raise
    except Exception as e:
        try:
            runner.cancel()
        except Exception:
            pass
        # ★ 2026-12-07：这里原来只 cancel 不落状态，出图记录会永远停在 running。
        #   下一张图在 _task_ensure_workspace 里看到「有 running 记录」就白等到 3600 秒上限。
        if job.get("state") not in ("done", "error"):
            job.update({"state": "error",
                        "error": "执行异常：%s" % (str(e) or type(e).__name__),
                        "message": "失败", "finished": time.time()})
            _persist(job)
        raise
    if job.get("state") != "done":
        # 兜底：run_image_job 的某些分支会留下非 done 的状态，确保记录是终态
        if job.get("state") not in ("error",):
            job.update({"state": "error", "error": job.get("error") or "出图未完成",
                        "finished": time.time()})
            _persist(job)
        raise RuntimeError(job.get("error") or "出图失败")
    _touch_image_activity()
    emit({"type": "progress", "state": "done", "progress": 100, "message": "完成"})
    res = {"job_id": job["id"], "image_url": "/api/job/%s/image" % job["id"],
           "seconds": round((job.get("finished") or time.time())
                            - (job.get("started") or job.get("created") or time.time()), 1),
           "seed": job.get("seed"), "model": job.get("model"),
           "kind": job.get("kind") or "image", "engine": job.get("engine") or "moss"}
    if res["kind"] == "video":
        res["video_url"] = "/api/job/%s/video" % job["id"]
    return res


def _sse_lines(buf, chunk):
    """把字节流切成完整的 data: 行，返回 (lines, 剩余缓冲)。"""
    buf += chunk.decode("utf-8", "ignore")
    lines = buf.split("\n")
    return lines[:-1], lines[-1]


async def _task_exec_chat(task, emit):
    """文本租约包装（队列 chat 任务直连 /v1/chat/completions）。"""
    async with _arb().text_lease(owner="chat:%s" % (task.get("id") or "-")):
        return await _task_exec_chat_impl(task, emit)


async def _task_exec_chat_impl(task, emit):
    p = dict(task.get("params") or {})
    sid = (task.get("session_id") or "").strip()
    msgs = p.get("messages") or []
    msgs, err = _expand_attachment(p)
    if err:
        raise RuntimeError(err)
    _inline_img_refs(msgs)
    p, msgs = _inject_default_system(p, msgs)
    d = CFG["defaults"]
    thinking = bool(p.get("thinking")) if p.get("thinking") is not None else False
    _samp = model_profile.sampling(thinking)
    if p.get("temperature") is not None:
        try:
            _samp["temperature"] = float(p["temperature"])
        except Exception:
            pass
    # 2026-12-20 审计：thinking 时 max_tokens 是「思考+正文」总上限；原来只给
    # 2048 没加思考预留，推理段吃满后正文为空却仍被当 done（假成功）。
    _answer_tokens = p.get("max_tokens", d.get("max_tokens", 2048))
    if thinking:
        try:
            _reserve = int(os.environ.get("WB_REASONING_RESERVE", "1536") or 0)
            _answer_tokens = model_profile.gen_tokens(_answer_tokens, True, _reserve)
        except Exception:
            pass
    payload = {
        "model": p.get("model") or CFG["llm"].get("model") or "local",
        "messages": ([{"role": "system", "content": p["system"]}] + list(msgs))
                    if p.get("system") else list(msgs),
        "max_tokens": _answer_tokens,
        "stream": True,
    }
    payload.update(_samp)
    if os.environ.get("WB_TEMPLATE_KWARGS", "1") != "0":
        payload["chat_template_kwargs"] = model_profile.template_kwargs(thinking, None, True)
    _task_append_user(sid, msgs)
    t0 = time.time()
    acc = ""
    think = ""
    timings = None
    model = ""
    finish_reason = ""
    # 2026-12-08：登记「在等文本模型」，探活方式 = 端口回连。
    # 这样卡死判定不需要任何时间阈值：模型进程没了 = 秒级判定 dead。
    try:
        import witness as _wt
        _lh, _lp = _wt._split_base(CFG["llm"]["base"])
        _wt.register(task["id"], "llama_http", {"type": "port", "host": _lh, "port": _lp},
                     detail="文本模型 %s" % CFG["llm"]["base"])
    except Exception:
        pass
    emit({"type": "status", "text": "已提交到文本模型"})
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(CFG["llm"]["base"] + "/v1/chat/completions", json=payload,
                              timeout=aiohttp.ClientTimeout(
                                  # 2026-12-20 审计：和 agent 路径对齐（总时长含长思考/长 prefill；
                                  # 原来 total=300s 会掐死 >5 分钟的生成，sock_read=900 被 total 覆盖）。
                                  total=CFG["llm"].get("timeout_sec", 300) + 3600,
                                  sock_read=1800)) as r:
                if r.status != 200:
                    raise RuntimeError("文本模型返回 HTTP %d：%s"
                                       % (r.status, (await r.text())[:300]))
                buf = ""
                async for chunk in r.content.iter_any():
                    lines, buf = _sse_lines(buf, chunk)
                    for line in lines:
                        line = line.strip()
                        if not line.startswith("data: "):
                            continue
                        q = line[6:]
                        if q == "[DONE]":
                            continue
                        try:
                            o = json.loads(q)
                        except Exception:
                            continue
                        ch = (o.get("choices") or [{}])[0]
                        dl = ch.get("delta") or {}
                        # 每吐一段内容 = 一次推进（刷新 witness 的空闲计时）
                        if dl.get("content") or dl.get("reasoning_content"):
                            try:
                                import witness as _wt
                                _wt.progress(task["id"])
                            except Exception:
                                pass
                        if dl.get("reasoning_content"):
                            think += dl["reasoning_content"]
                            # 2026-12-13：思考全文下发（原来只发「思考中…N 字」）。
                            # 客户端不认这个 type 就忽略，降级安全。
                            emit({"type": "thinking", "text": dl["reasoning_content"]})
                        if dl.get("content"):
                            acc += dl["content"]
                            emit({"type": "delta", "text": dl["content"]})
                        if ch.get("finish_reason"):
                            finish_reason = ch["finish_reason"]
                            timings = ch.get("timings") or None
                            model = o.get("model") or ""
    except asyncio.CancelledError:
        if sid:
            try:
                sessions_store.append(sid, "assistant",
                                      "（本轮被停止，已生成 %d 字）" % len(acc), {"error": True})
            except Exception:
                pass
        raise
    secs = round(time.time() - t0, 2)
    # 2026-12-20 审计：空正文（思考吃满/上游没吐）不能静默 done 并写一条空 assistant。
    if not acc.strip():
        if finish_reason == "length" and think:
            raise RuntimeError("模型把输出上限全用在思考上（推理 %d 字符），没有给出正文答案"
                               "（finish_reason=length）" % len(think))
        raise RuntimeError("模型没有输出正文（finish_reason=%s）" % (finish_reason or "未知"))
    if sid:
        try:
            sessions_store.append(sid, "assistant", acc,
                                  {"seconds": secs, "model": model or payload["model"],
                                   "thinking": think,
                                   "tokens": (timings or {}).get("predicted_n")})
        except Exception as e:
            log("队列任务：会话落库失败：%r" % e)
    return {"text": acc, "model": model or payload["model"], "seconds": secs,
            "tokens": (timings or {}).get("predicted_n"),
            "tok_per_s": (timings or {}).get("predicted_per_second")}


async def _task_exec_agent(task, emit):
    p = dict(task.get("params") or {})
    sid = (task.get("session_id") or "").strip()
    msgs = p.get("messages") or []
    max_rounds = None
    if p.get("max_rounds") is not None:
        try:
            max_rounds = max(1, min(12, int(p["max_rounds"])))
        except Exception:
            max_rounds = None
    temperature = None
    if p.get("temperature") is not None:
        try:
            temperature = max(0.0, min(2.0, float(p["temperature"])))
        except Exception:
            temperature = None
    try:
        max_tokens = int(p.get("max_tokens") or 2500)
    except Exception:
        max_tokens = 2500
    max_tokens = max(256, min(4096, max_tokens))
    thinking = p.get("thinking")
    if thinking is not None:
        thinking = bool(thinking)
    job = {"sid": sid, "status": "running", "text": "", "subs": set(),
           "started": time.time(), "ended": None, "error": None,
           "user_sig": _msgs_sig(msgs), "task": None, "saved": False,
           "delivered": False, "unread": False, "queue_task": task["id"]}
    _AGENT_JOBS[_job_key(sid)] = job
    # 2026-12-08：先按「在等文本模型」登记；pi 子进程起来后由 pi_engine 换成更精确的
    # pid 探针（进程没了 = 秒级判定 dead，不依赖任何时间阈值）。
    try:
        import witness as _wt
        _lh, _lp = _wt._split_base(CFG["llm"]["base"])
        _wt.register(task["id"], "agent", {"type": "port", "host": _lh, "port": _lp},
                     detail="agent 会话 %s" % (sid or "-"))
    except Exception:
        pass
    # 2026-12-08：任务开工时先落一条映射（task_id ↔ session_id），
    # 这样即使任务中途崩了、日志没写完，也知道「这个任务用的是哪个会话」。
    try:
        import agent_log as _alog
        _alog.write_map(task_id=task["id"], session_id=sid, engine="agent",
                        event="start", kind=task.get("kind"),
                        messages=len(msgs or []))
    except Exception:
        pass
    _task_append_user(sid, msgs)
    lock = _session_lock(sid)
    q = asyncio.Queue(maxsize=4000)
    job["subs"].add(q)
    # 参数固定成变量：伪工具调用重试时要用同一份。
    params = {"max_rounds": max_rounds, "temperature": temperature,
              "max_tokens": max_tokens, "thinking": thinking,
              # 2026-12-08 审计 P0-3：这个标记在 tasks.py 提交时已经打在 params 里，
              # 原来在这里被丢掉了 —— 结果公网提交的队列任务照样拿到全量工具集。
              "_public": bool(p.get("_public"))}
    runner = asyncio.create_task(_run_agent_job(job, msgs, params, lock))
    job["task"] = runner
    _job_save(job, force=True)
    emit({"type": "status", "text": "Agent 已启动"})
    try:
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                if runner.done():
                    break
                continue
            if ev.get("type") == "__job_end__":
                break
            emit({k: v for k, v in ev.items() if k != "_model_text"})
        await runner
    except asyncio.CancelledError:
        runner.cancel()
        try:
            await runner
        except Exception:
            pass
        raise
    finally:
        job["subs"].discard(q)
    if job.get("status") != "done":
        if job.get("recovery_state"):
            task["recovery_state"] = job.get("recovery_state")
            task["recovery_detail"] = str(job.get("recovery_detail") or "")[:1000]
        raise RuntimeError(job.get("error") or "执行未完成（%s）" % job.get("status"))

    # ★ 2026-12-08：假完成兜底。
    #   现象：模型把工具调用写成正文（"<tool_call>… read_file(path=…)"），pi 不执行，
    #   于是任务 done、tool_calls=0、正文却像"我读完了"。用户看到的就是「没在跑」。
    #   判定：0 次真实工具调用 + 正文里有伪调用语法 → 重做一次（只一次）。
    if not (job.get("tools") or []) and _fake_toolcall(job.get("text") or ""):
        log("伪工具调用（0 次真实调用）→ 自动重做一次：task=%s" % task["id"])
        _prev = job.get("text") or ""
        emit({"type": "status", "text": "上一轮把工具调用写成了正文，正在重做"})
        job.update({"text": "", "tools": [], "done_ev": {}, "status": "running",
                    "error": None, "started": time.time(), "ended": None,
                    "subs": set([q]), "saved": False, "retried": True})
        _msgs2 = list(msgs) + [
            {"role": "assistant", "content": _prev[:1500]},
            {"role": "user",
             "content": "你刚才把工具调用写成了正文，系统没有执行，等于什么都没做。"
                        "请改用原生工具调用重做这一步；不要在正文里写 <tool_call>、"
                        "read_file(...) 这类伪代码。"}]
        r2 = asyncio.create_task(_run_agent_job(job, _msgs2, params, lock))
        job["task"] = r2
        try:
            while True:
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    if r2.done():
                        break
                    continue
                if ev.get("type") == "__job_end__":
                    break
                emit({k: v for k, v in ev.items() if k != "_model_text"})
            await r2
        finally:
            job["subs"].discard(q)
        if job.get("status") != "done":
            raise RuntimeError(job.get("error") or "重做仍未完成（%s）" % job.get("status"))

    try:
        if tasks_mod and tasks_mod.Q and tasks_mod.Q.subscriber_count(task["id"]):
            job["delivered"] = True          # 手机正看着这条流，别再挂未读红点
    except Exception:
        pass
    return {"text": job.get("text") or "", "done": job.get("done_ev") or {},
            "tools": [x.get("name") if isinstance(x, dict) else x
                      for x in (job.get("tools") or [])],
            "seconds": round((job.get("ended") or time.time())
                             - (job.get("started") or time.time()), 1)}


async def _task_execute(task, emit):
    if task["kind"] == "image":
        return await _task_exec_image(task, emit)
    if task.get("engine") == "agent":
        return await _task_exec_agent(task, emit)
    return await _task_exec_chat(task, emit)


async def h_task_trace(request):
    """任务全链路轨迹：task_id ↔ session_id ↔ 每一轮的工具调用/耗时/结果。

    2026-12-08 新增。之前 agent_logs 只记 session_id，队列只知道 task_id，
    两边对不上 —— 用户问「这个任务到底调了什么工具、动了哪些文件」无从回答。
    """
    tid = (request.match_info.get("tid") or "").strip()
    t = None
    if tasks_mod is not None:
        try:
            t = tasks_mod.get(tid)
        except Exception:
            t = None
    if not t:
        return web.json_response({"ok": False, "error": "E_NOTFOUND",
                                  "message": "任务不存在"}, status=404)
    try:
        import agent_log as _alog
        tr = _alog.task_trace(tid, session_id=(t.get("session_id") or ""),
                              t0=t.get("created"), t1=t.get("finished"))
    except Exception as e:
        return web.json_response({"ok": False, "error": "E_TRACE",
                                  "message": "取轨迹失败：%r" % e}, status=500)
    s = tr.get("summary") or {}
    return web.json_response({
        "ok": True,
        "task": {"id": t.get("id"), "state": t.get("state"), "kind": t.get("kind"),
                 "engine": t.get("engine") or "",
                 "session_id": t.get("session_id") or "",
                 "started": t.get("started"), "finished": t.get("finished"),
                 "error": t.get("error") or ""},
        "trace_available": bool(s.get("turns") or s.get("events")),
        "summary": s,
        "events": tr.get("events") or [],
        "turns": tr.get("turns") or [],
        "note": ("老任务（2026-12-08 之前）没有 task_id，只能用 session_id + 时间窗兜底匹配；"
                 "matched_by 字段说明了这条记录是靠什么对上的。" if not s.get("matched_by") == "task_id" else ""),
    })


def _task_direct_tasks():
    """已退役（2026-12-14）：直连任务已入统一 tasks 账本，由 /api/tasks 直接列出。

    旧实现会把 _AGENT_JOBS 里 running 的任务拼成 `agent:<sid>` 的伪任务追加到列表里，
    与账本行重复，且完成后就消失。保留函数返回空列表，避免 /api/tasks 的调用点改坏。
    """
    return []


# ---------------------------------------------------------------- 事件流（手机端一条长连接）
# 2026-12-06 实测：手机 → VPS:8443 → SSH 反向隧道 → PC:8210 这条链路上，
#   **新建一次连接**要 DNS 1.1s + TLS 1.5s ≈ 2.6s，复用后只要 ~0.75s。
# 所以把「状态轮询」换成一条 SSE 长连接：
#   · 连接只建一次；模式/显存/队列/任务状态由 PC 主动推
#   · 顺带把连接焐热，其它一次性请求（提交、详情）也省掉握手
#   · 手机端断线自己重连；连不上就退回原来的轮询兜底（wb-core.js 里两套都在）

_EVENT_SUBS = {}            # q -> {"cid": str, "born": float}
_EVENT_PING = {}            # cid -> 最近一次心跳时间
_EVENT_LAST = {"key": None}
_EVENT_PROBE = {"comfy_up": None, "llm_up": None}

# 订阅者回收（2026-12-07 实测出来的泄漏，见 h_events 的说明）
EVENTS_MAXLIFE = env_int("WB_EVENTS_MAXLIFE", 720)     # 无心跳客户端：最长活多久
EVENTS_CID_MAXLIFE = env_int("WB_EVENTS_CID_MAXLIFE", 21600)  # 有心跳的：6 小时兜底
EVENTS_PING_TTL = env_int("WB_EVENTS_PING_TTL", 50)    # 心跳超时
EVENTS_MAX_SUBS = env_int("WB_EVENTS_MAX_SUBS", 24)    # 硬上限（超出丢最老的）
_CLOSE = {"type": "__close__"}


def _events_drop(q, why):
    """摘掉一条订阅，并让它的 handler 立刻退出。"""
    info = _EVENT_SUBS.pop(q, None)
    if info is None:
        return
    try:
        q.put_nowait(_CLOSE)
    except Exception:
        pass
    log("事件流订阅回收（%s，cid=%s tag=%s，存活 %.0fs）；当前 %d 个"
        % (why, info.get("cid") or "-", info.get("tag") or "-",
           time.time() - info.get("born", time.time()), len(_EVENT_SUBS)))


def _events_sweep():
    """回收：心跳超时的、超龄的、超过硬上限的。

    规则（2026-12-07 被测试纠正过一次）：
      · 带 cid（会发心跳）的订阅者 —— 只看心跳；最长寿命放到 6 小时当兜底，
        **不能**用普通 maxlife 杀它，否则正常客户端每 maxlife 秒被踢一次（实测踩到）。
      · 不带 cid（老客户端，不会发心跳）的订阅者 —— 只能靠 maxlife 兜底回收。
    """
    now = time.time()
    for q, info in list(_EVENT_SUBS.items()):
        cid = info.get("cid")
        born = info.get("born", now)
        if cid:
            seen = _EVENT_PING.get(cid, born)
            if now - seen > EVENTS_PING_TTL:
                _events_drop(q, "心跳超时 %.0fs" % (now - seen))
            elif now - born > EVENTS_CID_MAXLIFE:
                _events_drop(q, "超过最长寿命 %ds" % EVENTS_CID_MAXLIFE)
        elif now - born > EVENTS_MAXLIFE:
            _events_drop(q, "无心跳客户端超过寿命 %ds" % EVENTS_MAXLIFE)
    if len(_EVENT_SUBS) > EVENTS_MAX_SUBS:
        oldest = sorted(_EVENT_SUBS.items(), key=lambda kv: kv[1].get("born", 0))
        for q, _info in oldest[:len(_EVENT_SUBS) - EVENTS_MAX_SUBS]:
            _events_drop(q, "超过订阅上限 %d" % EVENTS_MAX_SUBS)
    # 顺手清掉早就不用了的心跳记录
    for cid, seen in list(_EVENT_PING.items()):
        if now - seen > EVENTS_PING_TTL * 4:
            _EVENT_PING.pop(cid, None)


async def _events_reaper():
    while True:
        try:
            await asyncio.sleep(10.0)
            _events_sweep()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("事件流回收异常：%r" % e)


def _events_emit(ev):
    # v2.0 WP-07：task 类实时帧尽量附上该任务最新持久事件 sequence 作为 SSE id 游标；
    # 其它帧（metrics/state/ping）无持久 id，客户端 lastEventId 保持在上一个持久事件。
    try:
        if isinstance(ev, dict) and ev.get("type") == "task" and tasks_mod is not None:
            _tid = (ev.get("task") or {}).get("id")
            if _tid:
                _eid = tasks_mod.latest_event_id(_tid)
                if _eid:
                    ev = dict(ev)
                    ev["_event_id"] = _eid
    except Exception:
        pass
    for q in list(_EVENT_SUBS):
        try:
            q.put_nowait(ev)
        except asyncio.QueueFull:
            # 队列满了 = 这个客户端早就不消费了。摘掉，别让它一直占着。
            _events_drop(q, "队列已满（客户端不消费）")
        except Exception:
            pass


async def h_events_ping(request):
    """GET /api/events/ping?cid=… —— 客户端心跳（证明自己还活着）。

    SSE 是单向的，服务端**无法**从连接本身判断客户端是不是已经没了：
    手机 App 被强杀后，隧道那头的 socket 仍然是「可写」的（对端是本机 ssh 客户端，
    它一直 ACK），写不出去也不报错 —— 所以必须由客户端定期自报平安。
    """
    cid = (request.query.get("cid") or "").strip()[:64]
    if cid:
        _EVENT_PING[cid] = time.time()
    return web.json_response({"ok": True, "cid": cid or None,
                              "ttl": EVENTS_PING_TTL, "maxlife": EVENTS_MAXLIFE})


async def _events_state():
    """给手机端的状态快照（模式 + 设备指标 + 队列计数 + 模型切换进度）。

    2026-12-30（OA-04）：gpu_state/ram_free_mb/sys_info 放线程（SSE 巡看每 2 秒一次）。
    """
    snap = _mode_snapshot()
    g = await asyncio.to_thread(gpu_state)
    snap.update({
        "comfy_up": _EVENT_PROBE["comfy_up"],
        "llm_up": _EVENT_PROBE["llm_up"],
        "gpu": ({"used_mb": g[0], "total_mb": g[1], "free_mb": g[1] - g[0]} if g else None),
        "ram_free_mb": await asyncio.to_thread(ram_free_mb),
    })
    return {
        "type": "state",
        "mode": snap,
        "sys": await asyncio.to_thread(sys_info),
        "queue": (tasks_mod.counts() if (tasks_mod is not None and tasks_mod.Q is not None) else None),
        "model_switch": dict(MODEL_SWITCH),
    }


def _events_key(st):
    """只拿「该立刻推」的东西当签名；CPU/内存/温度这类抖动指标走 10 秒一次的 metrics 帧。"""
    m = st.get("mode") or {}
    g = m.get("gpu") or {}
    q = st.get("queue") or {}
    ms = st.get("model_switch") or {}
    return json.dumps([
        m.get("mode"), m.get("target"), m.get("switching"), m.get("phase"),
        int(m.get("progress") or 0), m.get("error"), m.get("error_code"),
        m.get("comfy_up"), m.get("llm_up"), int(m.get("hold_remaining") or 0) // 60,
        int(g.get("used_mb") or 0) // 256, int(g.get("total_mb") or 0),
        q.get("waiting"), q.get("running"), q.get("done"), q.get("failed"), q.get("cancelled"),
        ms.get("active"), ms.get("phase"), int(ms.get("progress") or 0), ms.get("error"),
    ], default=str)


def _metrics_frame(st):
    m = st.get("mode") or {}
    return {"type": "metrics", "sys": st.get("sys") or {},
            "gpu": m.get("gpu"), "ram_free_mb": m.get("ram_free_mb")}


async def _events_watch():
    """后台巡看：状态变了就推（2 秒一拍）；抖动指标每 10 秒推一次 metrics。"""
    tick = 0
    last_metrics = None
    while True:
        try:
            await asyncio.sleep(2.0)
            tick += 1
            probed = await _refresh_mode_idle()
            if probed is not None:
                _EVENT_PROBE.update({"comfy_up": probed[0], "llm_up": probed[1]})
            st = await _events_state()
            key = _events_key(st)
            if key != _EVENT_LAST["key"]:
                _EVENT_LAST["key"] = key
                _events_emit(st)
            if tick % 5 == 0:
                mf = _metrics_frame(st)
                mk = json.dumps(mf, sort_keys=True, default=str)
                if mk != last_metrics:
                    last_metrics = mk
                    _events_emit(mf)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("事件巡看异常：%r" % e)


async def h_events(request):
    """GET /api/events —— 一条 SSE 长连接：首帧给全量状态，之后只推变化。

    ★ 2026-12-07 实测泄漏与修法（先做错了一次，记在这里别重犯）：
      现象：手机 App 强杀后，订阅者只增不减（实测 8 → 9 → 10，从不回落）。
      我第一次的判断是「写阻塞在 drain 上」，于是给每次写加了 6 秒超时 —— **错**。
      写测试（_test_events_leak.py）证明：半开连接的 socket 一直是可写的
      （对端是本机 ssh 客户端，一直 ACK），写既不阻塞也不报错，所以超时永远不触发。
      正解是**应用层心跳**：客户端每 20 秒 GET /api/events/ping?cid=…，
      服务端超过 EVENTS_PING_TTL 没收到就回收；再加「最长寿命」和「订阅数硬上限」兜底。
    """
    hdrs = {
        "Content-Type": "text/event-stream; charset=utf-8",
        "Cache-Control": "no-cache, no-transform",
        "X-Accel-Buffering": "no",
    }
    hdrs.update(cors_headers())
    resp = web.StreamResponse(headers=hdrs)
    await resp.prepare(request)
    cid = (request.query.get("cid") or "").strip()[:64]
    tag = (request.query.get("tag") or "").strip()[:32]      # 仅用于排障/自测识别，不参与回收判断
    q = asyncio.Queue(maxsize=2000)
    _EVENT_SUBS[q] = {"cid": cid, "tag": tag, "born": time.time()}
    if cid:
        _EVENT_PING[cid] = time.time()

    async def _w(ev, frame_id=None):
        try:
            if isinstance(ev, dict) and "_event_id" in ev:
                ev = dict(ev)
                frame_id = frame_id or ev.pop("_event_id", None)
                ev.pop("_event_id", None)
        except Exception:
            pass
        s = (("id: %s\n" % frame_id) if frame_id else "") + "data: " + json.dumps(ev, ensure_ascii=False) + "\n\n"
        await asyncio.wait_for(resp.write(s.encode("utf-8")), timeout=6.0)

    try:
        try:
            probed = await _refresh_mode_idle()
            if probed is not None:
                _EVENT_PROBE.update({"comfy_up": probed[0], "llm_up": probed[1]})
        except Exception:
            pass
        # v2.0 WP-07：带 Last-Event-ID 重连 → 先从 task_events 账本补发遗漏的持久事件
        # （带 id: 游标），再下发当前 state/tasks 快照；旧客户端不带游标时行为不变。
        try:
            _le_raw = (request.headers.get("Last-Event-ID") or request.query.get("after_event_id") or "").strip()
            if _le_raw and tasks_mod is not None:
                try:
                    _le_after = int(_le_raw)
                except Exception:
                    _le_after = 0
                if _le_after > 0:
                    for _e in tasks_mod.recent_events(after_event_id=_le_after, limit=500):
                        await _w({"type": "task_event", "event": _e}, frame_id=_e.get("event_id"))
        except Exception:
            pass
        await _w(await _events_state())
        if tasks_mod is not None and tasks_mod.Q is not None:
            order = tasks_mod.waiting_order()
            items = tasks_mod.listing("active", 20)
            await _w({"type": "tasks",
                      "items": [tasks_mod.public(t, order=order) for t in items],
                      "counts": tasks_mod.counts()})
        while True:
            try:
                ev = await asyncio.wait_for(q.get(), timeout=8.0)
            except asyncio.TimeoutError:
                await _w({"type": "ping", "t": int(time.time())})
                continue
            if ev is _CLOSE or ev.get("type") == "__close__":
                break
            await _w(ev)
        try:
            await resp.write_eof()
        except Exception:
            pass
    except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError,
            asyncio.CancelledError):
        pass
    except asyncio.TimeoutError:
        log("事件流写超时（客户端已不可达），回收这条订阅")
    except Exception as e:
        log("事件流写回失败：%r" % e)
    finally:
        _EVENT_SUBS.pop(q, None)
    return resp


class _TaskHost:
    """tasks.Queue 需要的回调（避免 tasks.py 反向 import 本模块）。"""

    def log(self, m):
        log(m)

    def cors_headers(self):
        return cors_headers()

    async def ensure_workspace(self, ws, task):
        return await _task_ensure_workspace(ws, task)

    async def execute(self, task, emit):
        return await _task_execute(task, emit)

    def make_image_job(self, task):
        return _task_make_image_job(task)

    def normalize_image(self, body):
        """给 /api/tasks kind=image 用的唯一校验入口（与 /api/image 同源）。"""
        return media_gen.normalize_image_request(sys.modules[__name__], body)

    def direct_tasks(self):
        return _task_direct_tasks()

    def on_task_change(self, task):
        """任务状态变了 → 推给所有事件流订阅者（手机端不用轮询）。"""
        try:
            if tasks_mod is None:
                return
            order = tasks_mod.waiting_order()
            _events_emit({"type": "task",
                          "task": tasks_mod.public(task, order=order),
                          "counts": tasks_mod.counts()})
        except Exception:
            pass
        # ★ 2026-12-07：图像任务被取消/失败时，把它那条 JOBS 记录也结掉。
        #   否则 jobs.db 里永远留着 queued/running（实测攒了 9 条 queued + 1 条 running），
        #   空闲巡看看到「还有任务在跑」就永远不回切文本模式。
        try:
            if (task.get("kind") == "image" and task.get("job_id")
                    and task.get("state") in ("cancelled", "failed")):
                job = JOBS.get(task["job_id"])
                if job and job.get("state") in ("queued", "running"):
                    job.update({
                        "state": "error",
                        "error": ("已从队列删除" if task.get("state") == "cancelled"
                                  else (task.get("error") or "任务失败")),
                        "finished": time.time(),
                    })
                    _persist(job)
        except Exception as e:
            log("同步出图记录状态失败：%r" % e)


# ---------------------------------------------------------------- 空闲自动回切
# 出图完一直停在 image 模式 → 文本模型是停的 → 手机对话不可用（0.8B 已删，没兜底）。
# 所以空闲 IDLE_SEC 秒后自动切回 text。IMAGE_IDLE_SEC 可用环境变量覆盖。
IMAGE_IDLE_SEC = env_int("WB_IMAGE_IDLE_SEC", 180)
# 「保持出图模式」上限（用户明确要留着的时长，到期照常回切）
IMAGE_HOLD_MAX_SEC = env_int("WB_IMAGE_HOLD_MAX_SEC", 3600)
_IDLE = {"last_image_at": 0.0, "watch_task": None, "hold_until": 0.0}
_WIT = {"task": None}       # 等待登记巡看（卡死判定的可判定版本）


async def h_witness(request):
    """等待登记表的实时判定：任务在等谁、那个东西还活着吗。

    这是「卡死」的可判定版本——查系统状态，不是猜时间。
    """
    try:
        import witness as _wt
    except Exception as e:
        return web.json_response({"ok": False, "error": "E_NOWITNESS",
                                  "message": "witness 不可用：%r" % e}, status=500)
    tid = (request.query.get("task_id") or "").strip()
    if tid:
        st = None
        if tasks_mod is not None:
            try:
                _t = tasks_mod.get(tid)
                st = (_t or {}).get("state")
            except Exception:
                st = None
        return web.json_response({"ok": True, "witness": _wt.check(tid, state=st)})
    states = {}
    if tasks_mod is not None:
        try:
            # v2.0 WP-10 修复：以前只给 active 任务填 state，已 done 的登记在 snapshot 里
            # state=None → check() 去探活已退出的子进程 → 误报 dead（12-22 实测 2 条
            # done 任务仍显示 dead）。这里对每条登记都查账本真实状态（含终态）。
            for _tid in list(getattr(_wt, "REG", {}).keys()):
                _t = tasks_mod.get(_tid)
                states[_tid] = (_t or {}).get("state") or "missing"
        except Exception:
            pass
    orph = {"alive": [], "dead": []}
    try:
        orph["alive"], orph["dead"] = _wt.orphan_engines()
    except Exception:
        pass
    return web.json_response({"ok": True, "now": time.time(),
                              "items": _wt.snapshot(states=states),
                              "orphans": orph,
                              "baselines_sec": _wt.baselines(),
                              "how": "verdict=dead 零阈值（对手方进程退出/端口拒连）；"
                                     "suspect 用该子系统自己历史的 p99×%.0f，不用全局常数" % _wt.K})


async def _witness_watchdog():
    """每 15 秒巡看一次：运行中的任务还在等谁，那个东西还活着吗。

    第一性原理：不按总时长判死。对手方死了是**秒级可判定**的事；
    对手方活着但长时间不推进，只标「疑似」，绝不自动杀任务
    —— 卡死的责任方通常是被等的服务，杀任务等于杀受害者。
    """
    while True:
        try:
            await asyncio.sleep(15)
            if tasks_mod is None or tasks_mod.Q is None:
                continue
            # 2026-12-08（I2）：先做存在性核对 —— 记录说在跑，就得真有东西在跑它。
            # 这一步零阈值、零猜测：worker.current 就是唯一权威。
            try:
                fixed = tasks_mod.reconcile_running(log)
                if fixed:
                    _events_emit({"type": "notice",
                                  "text": "存在性核对：%d 个任务记录在跑但无执行者，已纠正为失败"
                                          % len(fixed)})
            except Exception as e:
                log("存在性核对异常：%r" % e)
            import witness as _wt
            for t in tasks_mod.listing("running", limit=20):
                w = _wt.check(t["id"], state=t.get("state"))
                if w.get("verdict") != "dead":
                    continue
                prefix = "等待对象已死"
                if (t.get("phase") or "").startswith(prefix):
                    continue
                try:
                    tasks_mod.Q._phase(t, "%s：%s" % (prefix, (w.get("reason") or "")[:70]))
                except Exception:
                    pass
                log("witness：任务 %s %s（未自动中止，等用户决定）" % (t["id"], w.get("reason")))
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("witness 巡看异常：%r" % e)


async def _idle_watchdog():
    """后台巡看：出图模式空闲太久就切回文本。"""
    while True:
        try:
            await asyncio.sleep(20)
            if not _IDLE["last_image_at"]:
                continue
            # error 状态也要能被自动回切重试（redteam RT-12）：空闲回切失败会落 error，
            # 若这里只认 image，就永远不会再试。
            if (MODE_STATE.get("mode") not in ("image", "error")
                    or MODE_STATE.get("switching")):
                continue
            if _arb().has_lease():
                _IDLE["last_image_at"] = time.time()
                continue
            # 「保持出图模式」期间不回切：用户明说了这批还要接着出图。
            # 代价是文本对话暂时不可用 —— 界面必须显式提示（前端 holdHint 在做这件事）。
            if time.time() < _IDLE["hold_until"]:
                continue
            # ★ 2026-12-06：统一队列里有任务在等/在跑 → 绝不回切。
            #   否则会把刚排队的出图任务腰斩（实测：切文本把 llama 拉起来，
            #   下一张图被显存闸门拒，任务白失败一次）。
            if tasks_mod is not None and tasks_mod.Q is not None:
                _c = tasks_mod.counts()
                if _c.get("waiting") or _c.get("running") or tasks_mod.Q.current:
                    _IDLE["last_image_at"] = time.time()
                    continue
            running = any(j.get("state") in ("running", "queued") for j in JOBS.values())
            if running:
                _IDLE["last_image_at"] = time.time()
                continue
            idle = time.time() - _IDLE["last_image_at"]
            if idle >= IMAGE_IDLE_SEC:
                log("出图模式已空闲 %.0fs（阈值 %ds），自动切回文本模式"
                    % (idle, IMAGE_IDLE_SEC))
                perf("idle_switchback", idle=round(idle, 1),
                     threshold=IMAGE_IDLE_SEC, mode=MODE_STATE.get("mode") or "")
                _IDLE["last_image_at"] = 0.0
                asyncio.ensure_future(_idle_auto_text())
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log("空闲巡看异常：%r" % e)


def _touch_image_activity():
    _IDLE["last_image_at"] = time.time()
    try:
        if ARBITER is not None:
            ARBITER._last_image_at = _IDLE["last_image_at"]
            ARBITER.save_state()
    except Exception:
        pass


async def _idle_auto_text():
    """空闲回切包装：失败时恢复计时，下一轮空闲巡看会再试（不把自动回切一次失败变成永久失效）。"""
    try:
        res = await _do_switch("text")
        if not (res or {}).get("ok"):
            _IDLE["last_image_at"] = time.time()
            log("空闲回切失败，恢复空闲计时（约 %ds 后重试）：%s"
                % (IMAGE_IDLE_SEC, (res or {}).get("message") or (res or {}).get("error")))
    except Exception as e:
        _IDLE["last_image_at"] = time.time()
        log("空闲回切异常，恢复空闲计时：%r" % (e,))


async def h_image_hold(request):
    """保持出图模式：POST {seconds: 600}。

    为什么需要（2026-12-03 实测）：空闲巡看 180s 就切回文本，而 MOSS 模型重载要 ~180s。
    用户思考 3 分钟再出下一张，就要多付一次重载。这里让用户显式说「这批还要接着出」。
    seconds=0 表示取消保持。
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    try:
        sec = float(body.get("seconds", 600))
    except Exception:
        sec = 600.0
    sec = max(0.0, min(float(IMAGE_HOLD_MAX_SEC), sec))
    _arb().set_hold(sec)
    left = max(0, int(_IDLE["hold_until"] - time.time())) if sec else 0
    log("保持出图模式：%s（剩余 %ds）" % ("开启" if sec else "取消", left))
    return web.json_response({"ok": True, "hold_remaining": left,
                              "hold_until": round(_IDLE["hold_until"], 1),
                              "max_sec": IMAGE_HOLD_MAX_SEC})


async def h_image_hold_get(request):
    left = max(0, int(_IDLE.get("hold_until", 0.0) - time.time()))
    return web.json_response({"ok": True, "hold_remaining": left,
                              "hold_until": round(_IDLE.get("hold_until", 0.0), 1),
                              "max_sec": IMAGE_HOLD_MAX_SEC})


async def h_image(request):
    """影像提交入口：MOSS（旧）/ Qwen2.1（参照图+LoRA+4步）/ H3（图生视频）。

    所有参数只走 media_gen.normalize_image_request（与 /api/tasks kind=image 同源），
    提交时即返回 400（E_ENGINE/E_INPUT/E_H3/E_REF/E_LORA/E_RANGE），不静默截断。
    """
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    if not isinstance(body, dict):
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    mod = sys.modules[__name__]
    try:
        norm = await asyncio.to_thread(media_gen.normalize_image_request, mod, body)
    except media_gen.MediaError as e:
        return web.json_response({"ok": False, "error": e.code, "message": e.message}, status=e.status)
    engine = norm["engine"]
    try:
        n = int(body.get("n") or norm.get("n") or 1)
    except Exception:
        return web.json_response({"ok": False, "error": "E_INPUT", "message": "n 必须是整数"}, status=400)
    n = max(1, min(4, n))
    if engine == "h3":
        n = 1
    base_seed = body.get("seed")
    _base_seed_int = None
    if base_seed is not None and str(base_seed) != "":
        try:
            _base_seed_int = int(base_seed)
        except Exception:
            return web.json_response(
                {"error": {"message": "seed 必须是整数", "code": "E_INPUT",
                           "type": "invalid_request_error"}}, status=400)
    batch_id = uuid.uuid4().hex[:8] if n > 1 else ""
    jobs = []
    for i in range(n):
        try:
            if base_seed is not None and str(base_seed) != "":
                seed = int(base_seed) + i
            else:
                seed = int(time.time() * 1000 + i * 7919) % (2 ** 31)
        except Exception:
            return web.json_response({"ok": False, "error": "E_INPUT", "message": "seed 必须是整数"},
                                     status=400)
        job = {
            "id": uuid.uuid4().hex[:12],
            "state": "queued",
            "progress": 0,
            "message": "排队中" if n == 1 else "排队中 %d/%d" % (i + 1, n),
            "error": None,
            "prompt": norm["prompt"],
            "negative": norm["negative"],
            "width": norm["width"],
            "height": norm["height"],
            "steps": norm["steps"],
            "cfg": norm["cfg"],
            "seed": seed,
            "lora": norm.get("lora") if engine == "moss" else None,
            "draft": bool(norm.get("draft")),
            "engine": engine,
            "kind": norm["kind"],
            "model": norm.get("model") or "",
            "created": time.time(),
            "started": None,
            "finished": None,
            "image_path": None,
            "ref_count": int(norm.get("ref_count") or 0),
            "meta": ({"batch": batch_id, "index": i, "n": n} if n > 1 else {}),
        }
        if norm.get("loras") is not None:
            job["loras"] = norm["loras"]
        if norm.get("ref_ids"):
            job["ref_ids"] = norm["ref_ids"]
            job["ref_paths"] = norm["ref_paths"]
        if engine == "qwen21":
            job["resolution"] = norm.get("resolution")
        if engine == "h3":
            job.update({"h3_mode": norm["h3_mode"], "duration": norm["duration"],
                        "fps": norm.get("fps") or 24, "length": norm["length"]})
        jobs.append(job)

    # ---- 统一队列路径：只入队，不切引擎/不过闸门（由队列 worker 串行执行）----
    if tasks_mod is not None and tasks_mod.Q is not None:
        made = []
        for job in jobs:
            JOBS[job["id"]] = job
            JOB_ORDER.append(job["id"])
            while len(JOB_ORDER) > MAX_JOBS:
                old = JOB_ORDER.pop(0)
                JOBS.pop(old, None)
            _persist(job)
            t = tasks_mod.Q.submit("image", "image", {
                "prompt": job["prompt"], "negative": job["negative"],
                "width": job["width"], "height": job["height"], "steps": job["steps"],
                "cfg": job["cfg"], "seed": job["seed"], "lora": job.get("lora"),
                "draft": bool(job.get("draft")), "model": job.get("model"),
                "engine": job.get("engine"), "kind": job.get("kind"),
                "loras": job.get("loras"), "ref_ids": job.get("ref_ids"),
                "ref_paths": job.get("ref_paths"), "ref_count": job.get("ref_count"),
                "h3_mode": job.get("h3_mode"), "duration": job.get("duration"),
                "fps": job.get("fps"), "length": job.get("length"),
                "resolution": job.get("resolution"), "normalized": True,
                "index": (job.get("meta") or {}).get("index", 0), "batch_n": n,
            }, title=(job["prompt"] or "")[:60], job_id=job["id"])
            job.setdefault("meta", {})["task"] = t["id"]
            _persist(job)
            made.append(t)
            # 2026-12-30 基准采集：入队（还没开始切模式；后续 switch/task_start 与它配对看等待链）
            perf("image_enqueue", task=t.get("id"), jid=job.get("id"),
                 engine=job.get("engine") or "", kind=job.get("kind") or "",
                 w=int(job.get("width") or 0), h=int(job.get("height") or 0),
                 steps=int(job.get("steps") or 0), n=n)
        order = tasks_mod.waiting_order()
        if n == 1:
            return web.json_response({"ok": True, "job": job_public(jobs[0]),
                                      "task": tasks_mod.public(made[0], order=order)},
                                     status=202)
        return web.json_response({"ok": True, "n": n, "batch": batch_id,
                                  "jobs": [job_public(j) for j in jobs],
                                  "tasks": [tasks_mod.public(x, order=order) for x in made]},
                                 status=202)

    # ---- 无队列降级路径：经仲裁器切到目标工作区，再 spawn（租约在 run_image_job 内）----
    arb = _arb()
    cur = MODE_STATE.get("mode") or ""
    active = (arb.status().get("active") or "")
    need_switch = (cur != "image")
    if engine == "h3" and active != "h3":
        need_switch = True
    if engine != "h3" and active == "h3":
        need_switch = True
    if need_switch:
        log("影像请求：当前不是目标工作区（mode=%s active=%s engine=%s），自动切换…"
            % (cur or "-", active or "-", engine))
        sw = await switch_mode("image", engine=("h3" if engine == "h3" else None), reason="h_image")
        if not sw.get("ok"):
            return web.json_response({"ok": False,
                                      "error": sw.get("error") or "E_MODE",
                                      "message": "自动切到出图模式失败：%s"
                                                 % (sw.get("message") or sw.get("error")),
                                      "stopped": sw.get("stopped")}, status=503)
    _touch_image_activity()
    for job in jobs:
        JOBS[job["id"]] = job
        JOB_ORDER.append(job["id"])
        while len(JOB_ORDER) > MAX_JOBS:
            old = JOB_ORDER.pop(0)
            JOBS.pop(old, None)
        _persist(job)
        asyncio.create_task(_image_runner(job))
    if n == 1:
        return web.json_response({"ok": True, "job": job_public(jobs[0])}, status=202)
    return web.json_response({"ok": True, "n": n, "batch": batch_id,
                              "jobs": [job_public(j) for j in jobs]}, status=202)


async def _image_runner(job):
    async with SEM:
        job["state"] = "running"
        meta = job.get("meta") or {}
        if int(meta.get("n") or 1) > 1:
            job["message"] = "生成中 %d/%d" % (int(meta.get("index") or 0) + 1,
                                              int(meta["n"]))
        else:
            job["message"] = "生成中"
        job["started"] = time.time()
        _persist(job)
        try:
            await run_image_job(job)
        except Exception as e:
            job["state"] = "error"
            job["error"] = str(e)
            job["finished"] = time.time()
            _persist(job)
            log("job %s 异常: %r" % (job["id"], e))
        finally:
            _persist(job)               # 无论成败都落一次终态


# 2026-12-20 审计：jid 只应是 12 位十六进制。之前直接把 jid 拼进文件路径
# （state/images/<jid>.png、webp/<jid>.webp），URL 里 %5C 解码成 \ 后可
# 用 ..\host-btns-aligned 读出 state 下任意 png（已实测 200）。只认十六进制 id，
# 并在文件构造处用 resolve()+is_relative_to 做第二道闸。
_JID_RE = re.compile(r"^[0-9a-f]{8,32}$")


def _jid_ok(jid):
    return bool(_JID_RE.fullmatch(str(jid or "")))


async def h_job(request):
    jid = request.match_info.get("jid")
    if not _jid_ok(jid):
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
    job = JOBS.get(jid)
    if not job and jobstore is not None:
        job = jobstore.get(jid)          # 内存淘汰/进程重启后从库里捞
        if job:
            JOBS[jid] = job
    if not job:
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
    return web.json_response({"ok": True, "job": job_public(job)})


async def h_job_delete(request):
    """DELETE /api/job/{jid} —— 删一条出图记录（作品详情页的「删除」）。

    只允许删终态（done/error）；queued/running 的任务要走队列规则，不能删。
    返回删掉的明细，手机端据此如实提示。
    """
    jid = request.match_info.get("jid")
    if not _jid_ok(jid):
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
    job = JOBS.get(jid)
    if job is None and jobstore is not None:
        try:
            job = jobstore.get(jid)
        except Exception:
            job = None
    if job and job.get("state") in ("queued", "running"):
        return web.json_response({"ok": False, "error": "E_RUNNING",
                                  "message": "这张图的任务还在队列里（%s），不能删" % job.get("state")},
                                 status=409)
    removed = {"db": False, "png": False, "webp": False, "thumbs": 0, "files": []}
    if jobstore is not None:
        try:
            r = jobstore.delete(jid)
            removed["db"] = bool(r.get("jobs"))
            removed["files"] += r.get("files") or []
        except Exception as e:
            log("删记录失败 %s：%r" % (jid, e))
    for p, key in ((Path(CFG["_images"]) / (jid + ".png"), "png"),
                   (Path(CFG["_images"]) / "webp" / (jid + ".webp"), "webp")):
        try:
            if p.exists():
                p.unlink()
                removed[key] = True
                removed["files"].append(str(p))
        except Exception:
            pass
    vp = _resolve_video(jid)
    if vp is not None:
        try:
            vp.unlink()
            removed["video"] = True
            removed["files"].append(str(vp))
        except Exception:
            pass
    try:
        td = ROOT / CFG["paths"]["state"] / "thumbs"
        for p in td.glob("%s_w*.jpg" % jid):
            p.unlink()
            removed["thumbs"] += 1
    except Exception:
        pass
    JOBS.pop(jid, None)
    try:
        if jid in JOB_ORDER:
            JOB_ORDER.remove(jid)
    except Exception:
        pass
    log("删除出图记录 %s：%s" % (jid, json.dumps(removed, ensure_ascii=False)))
    return web.json_response({"ok": True, "id": jid, "removed": removed})


async def h_images(request):
    """历史生成列表。手机一打开就能拉，不依赖当次提交/连接。

    参数：limit（默认 20，最大 100）、only_done（默认 true）。
    """
    try:
        limit = int(request.query.get("limit", "20"))
    except Exception:
        limit = 20
    limit = max(1, min(100, limit))
    only_done = request.query.get("only_done", "1") not in ("0", "false", "")
    if jobstore is None:
        return web.json_response({"ok": False, "error": "E_NOSTORE"}, status=503)
    items = jobstore.recent(limit=limit, only_done=only_done)
    # 补上可直接取图的地址
    for it in items:
        meta = it.pop("meta", None) or {}
        eng = meta.get("engine") or "moss"
        kind = meta.get("kind") or ("video" if eng == "h3" else "image")
        it["engine"] = eng
        it["kind"] = kind
        it["loras"] = meta.get("loras") or []
        it["ref_count"] = int(meta.get("ref_count") or 0)
        it["duration"] = meta.get("duration")
        it["fps"] = meta.get("fps")
        it["h3_mode"] = meta.get("h3_mode")
        it["has_video"] = bool(kind == "video" and it.get("state") == "done" and _resolve_video(it["id"]))
        it["video_url"] = ("/api/job/%s/video" % it["id"]) if it["has_video"] else None
        if it.get("has_image"):
            it["image_url"] = "/api/job/%s/image" % it["id"]
        try:
            it["golden"] = (jobstore is not None and jobstore.is_golden(it["id"]))
        except Exception:
            it["golden"] = False
    return web.json_response({"ok": True, "count": len(items), "items": items})


def _resolve_image(jid):
    """找到某个 job 的原图路径（内存 → 库 → 文件名约定）。返回 (Path|None)。"""
    if not _jid_ok(jid):
        return None
    job = JOBS.get(jid)
    p = Path(job["image_path"]) if (job and job.get("image_path")) else None
    if p is not None and p.exists():
        return p
    if jobstore is not None:
        j2 = jobstore.get(jid)
        if j2 and j2.get("image_path"):
            p2 = Path(j2["image_path"])
            if p2.exists():
                return p2
    images_dir = (ROOT / CFG["paths"]["images"]).resolve()
    p3 = (images_dir / (jid + ".png")).resolve()
    try:
        if not p3.is_relative_to(images_dir):
            return None
    except Exception:
        return None
    return p3 if p3.exists() else None


def _thumb_path(src, width):
    d = ROOT / CFG["paths"]["state"] / "thumbs"
    d.mkdir(parents=True, exist_ok=True)
    return d / ("%s_w%d.jpg" % (src.stem, width))


def _make_thumb(src, width):
    """生成（或复用）缩略图，返回路径；失败返回 None。"""
    dst = _thumb_path(src, width)
    if dst.exists() and dst.stat().st_mtime >= src.stat().st_mtime:
        return dst
    try:
        from PIL import Image
        im = Image.open(src)
        im = im.convert("RGB")
        w, h = im.size
        if w > width:
            im = im.resize((width, max(1, round(h * width / w))), Image.LANCZOS)
        im.save(dst, "JPEG", quality=82, optimize=True)
        return dst
    except Exception as e:
        log("缩略图生成失败 %s：%r" % (src.name, e))
        return None


def _resolve_webp(jid):
    """找某个 job 的 WebP 压缩版（收藏优先，其次 images/webp 约定路径）。"""
    if not _jid_ok(jid):
        return None
    if jobstore is not None:
        try:
            fav = jobstore.get_favorite(jid)
            if fav and fav.get("webp_path"):
                wp = Path(fav["webp_path"])
                if wp.exists():
                    return wp
        except Exception:
            pass
    for base in (ROOT / CFG["paths"]["images"], Path(CFG["_images"])):
        wp = Path(base) / "webp" / (jid + ".webp")
        if wp.exists():
            return wp
    return None


async def h_job_image(request):
    """取图。支持 ?w=256 拿缩略图（网格用），?fmt=webp 拿压缩版。

    2026-12-03：一屏 12 张原图合计 12MB，弱网下全是空白格；
    改用 256px 缩略图后约 250KB，省约 50 倍。
    """
    jid = request.match_info.get("jid")
    if not _jid_ok(jid):
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
    if (request.query.get("fmt") or "") == "webp":
        wp = _resolve_webp(jid)
        if wp is not None:
            return web.FileResponse(wp, headers={"Content-Type": "image/webp",
                                                 "Cache-Control": "public, max-age=86400"})
    p = _resolve_image(jid)
    if p is None:
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)

    # ?dl=1：让浏览器直接下载（Content-Disposition: attachment）。
    # 2026-12-04 手机存图的唯一可行通道：App 的文件沙箱只允许写 .md/.txt（Vault.isTextFile），
    # PNG 根本写不进去；而 App 的 WebViewClient 会把非 127.0.0.1 的链接交给系统浏览器（ACTION_VIEW）。
    # 所以前端顶层跳到这个地址 → 浏览器按附件下载到手机 Downloads。
    if (request.query.get("dl") or "") in ("1", "true"):
        return web.FileResponse(p, headers={
            "Content-Type": "image/png",
            "Content-Disposition": 'attachment; filename="pc-%s.png"' % jid,
            "Cache-Control": "no-store",
        })

    try:
        w = int(request.query.get("w", "0") or 0)
    except Exception:
        w = 0
    if 32 <= w <= 2048:
        tp = await asyncio.to_thread(_make_thumb, p, w)
        if tp is not None and tp.exists():
            return web.FileResponse(
                tp, headers={"Content-Type": "image/jpeg",
                             "Cache-Control": "public, max-age=86400"})
        # 缩略图失败就退回原图，不能因为这个不给图
    return web.FileResponse(p, headers={"Content-Type": "image/png"})


def _resolve_video(jid):
    """H3 视频规范路径：state/videos/<jid>.mp4（jid 白名单 + resolve 防穿越）。"""
    if not _jid_ok(jid):
        return None
    vdir = (Path(CFG["_state"]) / "videos").resolve()
    p = (vdir / (jid + ".mp4")).resolve()
    try:
        return p if p.is_relative_to(vdir) and p.is_file() else None
    except Exception:
        return None


def _video_headers(jid, dl=False):
    h = {"Content-Type": "video/mp4", "Cache-Control": "private, max-age=300"}
    if dl:
        h["Content-Disposition"] = 'attachment; filename="wb-%s.mp4"' % jid
        h["Cache-Control"] = "no-store"
    return h


async def h_job_video(request):
    """GET /api/job/{jid}/video → MP4（支持 ?dl=1）。手机原生走 /image?fmt=mp4。"""
    jid = request.match_info.get("jid")
    vp = _resolve_video(jid)
    if vp is None:
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
    dl = (request.query.get("dl") or "") in ("1", "true")
    return web.FileResponse(vp, headers=_video_headers(jid, dl))


_orig_h_job_image = h_job_image


async def h_job_image(request):
    """图片/封面沿用旧实现；fmt=mp4 走视频（原生 imageBytes 唯一可用通道）。"""
    jid = request.match_info.get("jid")
    if (request.query.get("fmt") or "").lower() == "mp4":
        vp = _resolve_video(jid)
        if vp is None:
            return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
        dl = (request.query.get("dl") or "") in ("1", "true")
        return web.FileResponse(vp, headers=_video_headers(jid, dl))
    return await _orig_h_job_image(request)


async def h_golden_like(request):
    """收藏 / 取消收藏一条出图记录。

    收藏时（2026-12-03 二次改造）：
      1. 图片复制到 state/favorites/<id>.png（稳定副本，原始 PNG 不动）
      2. prompt/seed/尺寸/步数/CFG/模型版本 写进 favorites 表
      3. 导出 golden_prompts.json（few-shot 的唯一数据源）+ prompts-vault md（给 RAG）
      4. 重建 prompts 向量库（库很小，秒级）
    """
    jid = request.match_info.get("jid")
    if not _jid_ok(jid):
        return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
    _j = JOBS.get(jid)
    if _j is None and jobstore is not None:
        try:
            _j = jobstore.get(jid)
        except Exception:
            _j = None
    if _j and ((_j.get("kind") or "") == "video" or (_j.get("engine") or "") == "h3"):
        return web.json_response({"ok": False, "error": "E_VIDEO_FAV",
                                  "message": "视频不支持收藏"}, status=400)
    try:
        body = await request.json()
    except Exception:
        body = {}
    on = bool(body.get("on", True))
    note = str(body.get("note") or "")[:200]
    tags = body.get("tags") if isinstance(body.get("tags"), list) else []

    if jobstore is None:
        return web.json_response({"ok": False, "error": "E_NOSTORE"}, status=503)

    if not on:
        ok = jobstore.unfavorite(jid)
        if not ok:
            return web.json_response({"ok": False, "error": "E_NOTFOUND"}, status=404)
        try:
            jobstore.export_favorites_json()
            # md 删了，向量库也得跟着重建，否则检索还会召回已删的提示词
            import rag_index
            await asyncio.to_thread(rag_index.build, str(jobstore.VAULT_DIR),
                                    "prompts", True)
        except Exception as e:
            log("取消收藏后重建提示词库失败：%r" % e)
        log("取消收藏 %s" % jid)
        return web.json_response({"ok": True, "id": jid, "golden": False})

    ok, fav = jobstore.favorite(jid, note=note, tags=tags)
    if not ok or not fav:
        return web.json_response({"ok": False, "error": "E_NOTFOUND",
                                  "message": "记录或图片不存在"}, status=404)

    md_path = None
    rag = None
    if True:
        try:
            p = jobstore.export_prompt_md(fav)
            md_path = str(p)
            n = jobstore.export_favorites_json()
            # 重建提示词库（只有几条到几十条，很快）
            import rag_index
            await asyncio.to_thread(rag_index.build, str(jobstore.VAULT_DIR),
                                    "prompts", True)
            rag = {"ok": True, "library": "prompts", "exported": n}
        except Exception as e:
            rag = {"ok": False, "error": repr(e)[:120]}
            log("收藏提示词入库失败 %s：%r" % (jid, e))

    log("收藏 %s note=%r tags=%s md=%s rag=%s" % (jid, note, tags, md_path, rag))
    return web.json_response({"ok": True, "id": jid, "golden": True,
                              "md": md_path, "rag": rag, "favorite": fav})


def _fav_public(j):
    """favorites 行 → 手机端能直接用的 JSON（含图片地址，重绘要用的参数都在）。"""
    p = Path(j.get("image_path") or "")
    webp = Path(j.get("webp_path") or "") if j.get("webp_path") else None
    return {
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
        "has_image": bool(p.exists()) if str(p) else False,
        "has_webp": bool(webp and webp.exists()),
        "image_url": "/api/job/%s/image" % j["id"],
        "webp_url": ("/api/job/%s/image?fmt=webp" % j["id"]) if (webp and webp.exists()) else None,
    }


async def h_golden_list(request):
    """收藏库列表（手机端的"我的收藏"，重绘/变体都从这里点）。"""
    try:
        limit = int(request.query.get("limit", "50"))
    except Exception:
        limit = 50
    limit = max(1, min(200, limit))
    if jobstore is None:
        return web.json_response({"ok": False, "error": "E_NOSTORE"}, status=503)
    items = [_fav_public(j) for j in jobstore.list_favorites(limit)]
    return web.json_response({"ok": True, "count": len(items), "items": items})


async def h_fewshot(request):
    """few-shot 样本（GET /api/favorites/fewshot?k=5）：收藏库里最近 k 条。

    这是"让大模型按我的审美写提示词"的数据源；前端也可以直接展示用了哪几条。
    """
    try:
        k = int(request.query.get("k", "5"))
    except Exception:
        k = 5
    k = max(1, min(20, k))
    if jobstore is None:
        return web.json_response({"ok": False, "error": "E_NOSTORE"}, status=503)
    items = [_fav_public(j) for j in jobstore.few_shot(k)]
    return web.json_response({"ok": True, "count": len(items), "items": items})


PROMPT_WRITER_SYS = (
    "你是文生图提示词写手。用户会给你几条他自己的收藏（他满意的提示词），"
    "以及一个想法。请**模仿这些收藏的用词、语序和细节密度**，写一条新的提示词。\n"
    "硬性要求：\n"
    "1. 只输出提示词本身，不要解释、不要编号、不要 Markdown 代码块；\n"
    "2. 用与收藏相同的语言（收藏是中文就写中文，英文就写英文）；\n"
    "3. 一条写完，控制在 200 字/词以内；\n"
    "4. 不要照抄任何一条收藏，要从里面提炼共有的审美取向。"
)


async def h_prompt_assist(request):
    """文本租约包装：提示词辅助会直连文本模型。"""
    async with _arb().text_lease(owner="prompt_assist"):
        return await _h_prompt_assist_impl(request)


async def _h_prompt_assist_impl(request):
    """按收藏库（few-shot）写一条新提示词。

    POST /api/prompt/assist {idea, k=5}
    需要文本模型在跑；出图模式下 llama-server 是停的 → 明确报错，让前端先切文本。
    """
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    idea = (body.get("idea") or "").strip()
    if not idea:
        return web.json_response({"ok": False, "error": "E_INPUT",
                                  "message": "idea 不能为空"}, status=400)
    try:
        k = int(body.get("k", 5))
    except Exception:
        k = 5
    k = max(1, min(10, k))
    if jobstore is None:
        return web.json_response({"ok": False, "error": "E_NOSTORE"}, status=503)
    examples = jobstore.few_shot(k)
    if not examples:
        return web.json_response(
            {"ok": False, "error": "E_NOSHOT",
             "message": "收藏库还是空的：先出几张图，满意的点 ★ 收藏，再来写。"}, status=400)

    lines = []
    for i, e in enumerate(examples, 1):
        lines.append("【收藏%d】%s" % (i, (e.get("prompt") or "").strip()))
        extra = "尺寸 %sx%s，步数 %s，CFG %s" % (
            e.get("width"), e.get("height"), e.get("steps"), e.get("cfg"))
        if e.get("note"):
            extra += "，备注「%s」" % e["note"]
        lines.append("（%s）" % extra)
    user = ("我满意的提示词：\n%s\n\n我的新想法：%s\n\n请写一条新的提示词。"
            % ("\n".join(lines), idea))

    d = CFG["defaults"]
    payload = {
        "model": CFG["llm"].get("model") or "local",
        "messages": [
            {"role": "system", "content": PROMPT_WRITER_SYS},
            {"role": "user", "content": user},
        ],
        "temperature": float(body.get("temperature", 0.8)),
        "max_tokens": 400,
        "stream": False,
    }
    t0 = time.time()
    try:
        async with aiohttp.ClientSession() as s:
            async with s.post(CFG["llm"]["base"] + "/v1/chat/completions",
                              json=payload,
                              timeout=aiohttp.ClientTimeout(total=120)) as r:
                raw = await r.text()
                if r.status != 200:
                    raise RuntimeError("llama HTTP %d: %s" % (r.status, raw[:200]))
                data = json.loads(raw)
        text = (data["choices"][0]["message"]["content"] or "").strip()
    except Exception as e:
        log("prompt assist 失败：%r" % e)
        return web.json_response(
            {"ok": False, "error": "E_LLM_DOWN",
             "message": "文本模型没起（出图模式下会被停）。先在首页切回文本模式再试。"},
            status=503)
    # 模型偶尔会裹代码块/引号，剥掉
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    text = text.strip().strip('"').strip("“”").strip()
    log("prompt assist %.1fs  examples=%d  out=%d字" % (time.time() - t0, k, len(text)))
    return web.json_response({
        "ok": True,
        "text": text,
        "used": [{"id": e["id"], "prompt": e.get("prompt") or ""} for e in examples],
        "seconds": round(time.time() - t0, 2),
    })


async def h_catch_all(request):
    """兜底路由：CORS 预检回 204，其它方法一律 404。

    ★ 2026-12-06 功能验收发现：原来只注册 OPTIONS /{tail:.*} 用来做 CORS 预检，
      aiohttp 会把该路径当成"已存在的资源"，于是 **任何未注册路径的 GET 都变成
      405 Method Not Allowed**（实测 /api/nope → 405），排查接口拼错时会误判成
      方法用错。改成通配兜底：OPTIONS 仍 204，其余显式 404。
    """
    if request.method == "OPTIONS":
        return web.Response(status=204)
    raise web.HTTPNotFound()


# ---------------------------------------------------------------- 启动

# ---------------------------------------------------------------- 理财摘要（给手机「自动化」抓）

FH_TODAY = r"<PROJECTS>/investment-os/contracts/fh-today.txt"


async def h_fh_today(request):
    """GET /fh/today.txt?k=<token> —— 只读、脱敏、纯文本。

    工作台「自动化」v0.1.0 只能 GET + 比对内容、不能带 header，所以令牌走 query。
    内容由 <INVESTMENT_OS>\tools\fh-today.py 生成，本接口只原样吐出。
    """
    k = request.query.get("k") or request.query.get("token") or ""
    if not k or not hmac.compare_digest(str(k), str((CFG.get("auth") or {}).get("token") or "")):
        return web.Response(status=401, text="E401 token")
    if not os.path.exists(FH_TODAY):
        return web.Response(status=503, text="E503 no digest")
    with open(FH_TODAY, encoding="utf-8") as f:
        body = f.read()
    return web.Response(text=body, content_type="text/plain", charset="utf-8",
                        headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- 每日简报（新闻详读 + GitHub 日榜）
# 2026-12-16：工作台「每日简报」页的数据。两份 JSON 由 projects\daily-news 的
#   local_digest.py（本地模型 qwen4 写稿 → workbench_news.json）
#   github_trending.py（抓 github.com/trending → github_trending.json）
# 生成；本接口只读，不采集、不缓存（文件很小，手机每次开页拉一次就够）。
BRIEF_DIR = os.path.join(os.path.expanduser("~"), "projects", "daily-news")
BRIEF_NEWS = os.path.join(BRIEF_DIR, "workbench_news.json")
BRIEF_GH = os.path.join(BRIEF_DIR, "github_trending.json")


def _brief_load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f), ""
    except Exception as e:  # noqa: BLE001
        return None, "%s: %s" % (type(e).__name__, e)


def _brief_text() -> str:
    """纯文本摘要（给「自动化」web_watch 规则比对内容变化用）。"""
    news, e1 = _brief_load(BRIEF_NEWS)
    gh, e2 = _brief_load(BRIEF_GH)
    lines = ["每日简报 %s" % time.strftime("%Y-%m-%d")]
    if news:
        lines.append("新闻详读 %s（本地模型，%d 条）：" % (news.get("date", "?"), len(news.get("items") or [])))
        for it in (news.get("items") or [])[:4]:
            lines.append("  %s. %s" % (it.get("n"), it.get("title", "")))
    else:
        lines.append("新闻详读：未取到（%s）" % e1)
    if gh:
        items = gh.get("items") or []
        top = "、".join("%s/%s +%s★" % (x.get("owner"), x.get("repo"), x.get("starsToday"))
                       for x in items[:3])
        lines.append("GitHub 日榜 %s（%d 条）：%s" % (gh.get("date", "?"), len(items), top))
    else:
        lines.append("GitHub 日榜：未取到（%s）" % e2)
    lines.append("（工作台 → 每日简报）")
    return "\n".join(lines)


async def h_brief(request):
    """GET /api/brief —— 每日简报：新闻详读 + GitHub 日榜（需 X-WB-Token）。"""
    news, e1 = _brief_load(BRIEF_NEWS)
    gh, e2 = _brief_load(BRIEF_GH)
    errs = [x for x in (e1, e2) if x]
    qis = None
    try:
        qis = resmon.qis_payload() if resmon is not None else None
    except Exception:
        qis = None
    # 2026-12-18：给简报加内容版本号 ver（只由内容算，不含 generatedAt/ts，否则每次都变）。
    # 手机带缓存的 ver 来问：没变只回一个 ~80 字节的 notModified，不再把 28KB 正文反复搬一遍。
    _body = {"ok": bool(news or gh), "news": news, "trending": gh, "qis": qis, "errors": errs}
    try:
        _ver = hashlib.sha1(json.dumps(_body, sort_keys=True, ensure_ascii=False,
                                       default=str).encode("utf-8")).hexdigest()[:16]
    except Exception:
        _ver = ""
    hdrs = {"Cache-Control": "no-store", "ETag": 'W/"%s"' % _ver} if _ver else {"Cache-Control": "no-store"}
    if _ver and (request.query.get("ver") or "") == _ver:
        return web.json_response({"ok": True, "notModified": True, "ver": _ver}, headers=hdrs)
    _out = dict(_body)
    _out["generatedAt"] = time.strftime("%Y-%m-%d %H:%M:%S")
    if _ver:
        _out["ver"] = _ver
    return web.json_response(_out, headers=hdrs)


async def h_fh_brief(request):
    """GET /fh/brief.txt?token=<token> —— 每日简报纯文本（不带头，走 query 令牌，同 /fh/today.txt）。"""
    k = request.query.get("k") or request.query.get("token") or ""
    if not k or not hmac.compare_digest(str(k), str((CFG.get("auth") or {}).get("token") or "")):
        return web.Response(status=401, text="E401 token")
    return web.Response(text=_brief_text(), content_type="text/plain", charset="utf-8",
                        headers={"Cache-Control": "no-store"})


async def _on_startup(app):
    """启动后台巡看：出图模式空闲太久自动切回文本。

    背景：手机端删了 0.8B 兜底模型，PC 停在出图模式时文本模型是停的，
    手机对话会直接不可用。所以必须自动回切（默认空闲 180 秒）。
    """
    # 单一 GPU 仲裁器：启动即创建（恢复 hold/idle 持久状态）
    try:
        _arb()
        log("GPU 仲裁器已就绪（text 共享 / moss·qwen21·h3 独占；预算闸门 + 取消清理 + 状态 generation）")
    except Exception as _ae:
        log("GPU 仲裁器初始化失败：%r" % (_ae,))
    # ★ v1.0（2026-12-21）：动态上下文后台预热（rag/jieba、memcore 词表、picture 索引）。
    #   不预热的话首轮 build_turn 冷启动 ~8s（jieba+memcore+工具目录）；预热线程失败不影响服务。
    try:
        import threading
        import context_regions as _cr
        threading.Thread(target=_cr.prewarm, name="ctx-v1-prewarm", daemon=True).start()
        log("动态上下文 v1.0 预热已排入后台（context_regions.prewarm）")
    except Exception as _e:
        log("动态上下文 v1.0 预热启动失败（不影响服务）：%r" % _e)
    if _IDLE["watch_task"] is None or _IDLE["watch_task"].done():
        _IDLE["watch_task"] = asyncio.ensure_future(_idle_watchdog())
        log("空闲自动回切已启用：出图模式空闲 %ds 后切回文本" % IMAGE_IDLE_SEC)
    if _WIT["task"] is None or _WIT["task"].done():
        _WIT["task"] = asyncio.ensure_future(_witness_watchdog())
        log("等待登记巡看已启用：每 15 秒查一次运行中任务「在等谁、对手方是否还活着」")
    # ★ 2026-12-10：链路自检（结果进 /api/health 的 links）
    if _LINKS_TASK["t"] is None or _LINKS_TASK["t"].done():
        _LINKS_TASK["t"] = asyncio.ensure_future(_links_loop())
        log("链路自检已启用：每 %d 秒一次，结果在 /api/health 的 links 里" % int(_LINKS_INTERVAL))
    # v2.0 WP-06：长期驻留进程也要每日备份（此前只在启动时 auto_backup_if_due 一次）。
    try:
        if tasks_mod is not None and tasks_mod.instance_lock_held():
            if _BACKUP_TASK.get("t") is None or _BACKUP_TASK["t"].done():
                _BACKUP_TASK["t"] = asyncio.ensure_future(_backup_loop())
                log("任务库定时备份巡检已启用：每 6 小时检查一次（距上次 daily 备份≥24h 才做）")
    except Exception as _e:
        log("定时备份巡检启动失败：%r" % (_e,))
    # ★ 2026-12-06：统一任务队列（FIFO）。上次没跑完的任务如实标成中断，不假装还在跑。
    if tasks_mod is not None and not tasks_mod.instance_lock_held():
        log("⚠ 未取得单实例执行锁（另一个 wb_api 实例存活）：跳过任务恢复与队列 worker，避免把活任务误判 failed")
    elif tasks_mod is not None:
        try:
            tasks_mod.init()
            tasks_mod.recover_after_restart(log)
            q = tasks_mod.Queue(_TaskHost())
            tasks_mod.bind(q)
            q.start()
            log("统一任务队列已启动：文本+图像共用一个 FIFO，单 worker 串行，失败自动重试 %d 次"
                % tasks_mod.RETRY_MAX)
            # v2.0 Phase 1：启动时（取得单实例锁后）如距上次 daily 备份≥24h，先做在线备份。
            try:
                _bk = await asyncio.to_thread(tasks_mod.auto_backup_if_due, 24.0, 14)
                if _bk:
                    log("任务库自动备份完成：%s" % _bk)
            except Exception as _bke:
                log("任务库自动备份失败（不阻塞启动）：%r" % (_bke,))
            # ★ 2026-12-07：清理「没有对应活跃队列任务」的 queued/running 出图记录。
            #   实测 jobs.db 里攒了 9 条 queued + 1 条 running（被取消的任务、服务端重启时
            #   被打断的任务），它们让空闲巡看以为「还有任务在跑」→ 永远不回切文本模式。
            #   只清没有活跃队列任务的，waiting/running 的队列任务对应的记录不动。
            try:
                active_job_ids = {t.get("job_id") for t in tasks_mod.listing("active", 200)
                                  if t.get("job_id")}
                stale = 0
                for jid, j in list(JOBS.items()):
                    if j.get("state") in ("queued", "running") and jid not in active_job_ids:
                        j.update({"state": "error",
                                  "error": "未完成（服务端重启或已从队列移除）",
                                  "finished": time.time()})
                        _persist(j)
                        stale += 1
                if stale:
                    log("出图记录清理：%d 条 queued/running 标记为未完成（活跃任务 %d 条保留）"
                        % (stale, len(active_job_ids)))
            except Exception as e:
                log("出图记录清理失败：%r" % e)
        except Exception as e:
            log("任务队列启动失败（退化成提交即执行）：%r" % e)
    # CPU 占用需要两次采样才有值：启动时先采一次，免得手机第一次轮询拿到 null
    try:
        await asyncio.to_thread(cpu_percent, True)
    except Exception:
        pass
    # 事件流巡看（状态变了就推给手机端的长连接）+ 订阅回收
    try:
        asyncio.ensure_future(_events_watch())
        asyncio.ensure_future(_events_reaper())
        log("事件流已启用：GET /api/events（状态变化主动推）；"
            "心跳超时 %ds / 最长寿命 %ds / 订阅上限 %d"
            % (EVENTS_PING_TTL, EVENTS_MAXLIFE, EVENTS_MAX_SUBS))
    except Exception as e:
        log("事件巡看启动失败：%r" % e)
    # ★ 2026-12-07 实测：重启时如果 PC 正停在出图模式，_IDLE 是空的，
    #   空闲巡看会一直跳过 → 文本模型永远起不来（手机发消息才靠队列自愈）。
    #   这里启动后探一次：停在出图模式且队列空闲，就把计时起点补上，让它照常自动回切。
    async def _kick_idle_if_image():
        try:
            await asyncio.sleep(3)
            await _refresh_mode_idle()
            busy = False
            if tasks_mod is not None and tasks_mod.Q is not None:
                c = tasks_mod.counts()
                busy = bool(c.get("waiting") or c.get("running"))
            if MODE_STATE.get("mode") == "image" and not busy and not _IDLE.get("last_image_at"):
                _IDLE["last_image_at"] = time.time()
                log("启动时 PC 停在出图模式且队列空闲：已补上计时，%ds 后自动切回文本"
                    % IMAGE_IDLE_SEC)
        except Exception as e:
            log("启动自检失败：%r" % e)
    try:
        asyncio.ensure_future(_kick_idle_if_image())
    except Exception:
        pass


async def h_openai_models(request):
    """OpenAI 兼容的模型列表——App 内置生图模块靠它确认远端引擎可用。"""
    return web.json_response({"object": "list", "data": [
        {"id": "moss-image", "object": "model", "owned_by": "wb_pcapi"},
        {"id": "qwen4", "object": "model", "owned_by": "wb_pcapi"},
    ]})


async def h_openai_images(request):
    """OpenAI 兼容出图：POST /v1/images/generations。

    为什么要加这个（2026-12-02 手机反馈"图能看到却存不下来"）：
      pcbridge 插件在 WebView iframe 里**没有任何落盘通道**
        · navigator.share → App 的 WebView 没开
        · WB.core.fs      → 这个版本的核心能力里没有 fs
        · <a download>    → 宿主没实现下载回调，静默无效
        · /api/core/fs/*  → 需要 shell 的 X-WB-Token，插件拿不到（403）
      而 App **自带的「生图」模块**支持远端引擎（有「自动发现 PC」按钮、
      dex 里有 /v1/images/generations 和 b64_json），它出图会原生保存到
      /sdcard/Pictures/DSH-Images —— 相册里直接能看到。
      所以这里补上 OpenAI 兼容接口，让内置模块把 PC 当引擎用。

    参数：{"prompt","n","size":"1024x1024","steps","response_format":"b64_json"|"url"}
    返回：{"created","data":[{"b64_json":...} 或 {"url":...}]}
    """
    try:
        body = await request.json()
    except Exception:
        # ★ 评审 B-F5④：OpenAI 兼容口原来只有 {"error":{"message":…}}，**错误码全丢**。
        #   保留 OpenAI 形状（兼容），但在 error 对象里加 code 字段。
        return web.json_response(
            {"error": {"message": "请求体不是合法 JSON", "code": "E_JSON",
                       "type": "invalid_request_error"}}, status=400)

    prompt = (body.get("prompt") or "").strip()
    if not prompt:
        return web.json_response(
            {"error": {"message": "prompt 不能为空", "code": "E_INPUT",
                       "type": "invalid_request_error"}}, status=400)

    # 2026-12-30（红队 RT-08）：OpenAI 兼容口也走统一校验，不再自己 clamp 256..1536 / 原样收 lora。
    _normbody = dict(body)
    _normbody["engine"] = "moss"
    _normbody["prompt"] = prompt
    _size = str(body.get("size") or "1024x1024").lower()
    try:
        _w, _h = [int(x) for x in _size.split("x")]
    except Exception:
        _w = _h = 1024
    _normbody["width"], _normbody["height"] = _w, _h
    try:
        _nn = media_gen.normalize_image_request(sys.modules[__name__], _normbody)
    except media_gen.MediaError as e:
        return web.json_response(
            {"error": {"message": e.message, "code": e.code,
                       "type": "invalid_request_error"}}, status=e.status)
    w, h = _nn["width"], _nn["height"]
    steps = _nn["steps"]
    n = _nn.get("n") or 1
    prompt = _nn["prompt"]
    _lora_override = _nn.get("lora")
    _model_label = _nn.get("model") or ""
    fmt = str(body.get("response_format") or "b64_json")

    # ★ 2026-12-06：有统一队列时不在这里切引擎/过闸门（会腰斩正在跑的任务），
    #   交给队列 worker；这个接口仍然阻塞等图出来，行为对调用方不变。
    queue_on = tasks_mod is not None and tasks_mod.Q is not None
    if not queue_on:
        # 出图前确保处于出图模式（复用 /api/image 里的那段逻辑）
        await _refresh_mode_idle()
        if MODE_STATE["mode"] != "image":
            log("OpenAI 出图请求：自动切到出图模式…")
            sw = await switch_mode("image")
            if not sw.get("ok"):
                return web.json_response(
                    {"error": {"message": "切出图模式失败：%s"
                                         % (sw.get("message") or sw.get("error")),
                               "code": sw.get("error_code") or sw.get("error") or "E_MODE",
                               "type": "mode_error"}}, status=503)
            MODE_STATE.update({"mode": "image", "target": None, "phase": "就绪",
                               "finished_at": time.time()})
        _touch_image_activity()

        ok, vmsg = False, ""
        for _ in range(6):
            ok, vmsg = await asyncio.to_thread(vram_check)
            if ok:
                break
            await asyncio.sleep(2)
        if not ok:
            return web.json_response(
                {"error": {"message": "显存闸门拒绝：%s" % vmsg, "code": "E_VRAM",
                           "type": "resource_error"}}, status=503)

    data_list = []
    created = int(time.time())
    d = CFG["defaults"]
    # 2026-12-28: 同一次 n>1 请求内每张 seed 递增，与 h_image 的 seed 派生逻辑一致；
    # 原实现指定 seed 时 n 张共用同一种子，会出 n 张相同图（seed 空串也按未指定处理）。
    base_seed = body.get("seed")
    _base_seed_int = None
    if base_seed is not None and str(base_seed) != "":
        try:
            _base_seed_int = int(base_seed)
        except Exception:
            return web.json_response(
                {"error": {"message": "seed 必须是整数", "code": "E_INPUT",
                           "type": "invalid_request_error"}}, status=400)
    # ★ 2026-12-29 蒸馏加速：与 h_image 同口径（steps/cfg 归一到 accel 配置）
    _oas, _oac = _nn["steps"], _nn["cfg"]
    for i in range(n):
        # 复用已验证的出图流水线：建 job → 队列/执行器 → 轮询到 done
        job = {
            "id": uuid.uuid4().hex[:12], "state": "queued", "progress": 0,
            "message": "排队中", "error": None, "prompt": prompt,
            "negative": _nn["negative"],
            "width": w, "height": h, "steps": _oas,
            "cfg": _oac,
            "lora": _lora_override,
            "model": _model_label,
            "seed": (_base_seed_int + i if _base_seed_int is not None
                     else int(time.time() * 1000 + i * 7919) % (2 ** 31)),
            "created": time.time(), "started": None, "finished": None,
            "image_path": None,
        }
        JOBS[job["id"]] = job
        JOB_ORDER.append(job["id"])
        while len(JOB_ORDER) > MAX_JOBS:
            JOBS.pop(JOB_ORDER.pop(0), None)
        _persist(job)
        if queue_on:
            t = tasks_mod.Q.submit("image", "image", {
                "prompt": job["prompt"], "negative": job["negative"],
                "width": job["width"], "height": job["height"], "steps": job["steps"],
                "cfg": job["cfg"], "seed": job["seed"], "lora": job.get("lora"),
                "draft": bool(job.get("draft")),
                "model": job.get("model"), "index": i, "batch_n": n,
            }, title=(job["prompt"] or "")[:60], job_id=job["id"])
            job.setdefault("meta", {})["task"] = t["id"]
            _persist(job)
        else:
            asyncio.create_task(_image_runner(job))

        deadline = time.time() + int(d.get("wait_sec", 600))
        while time.time() < deadline:
            await asyncio.sleep(2)
            if job["state"] in ("done", "error"):
                break
        if job["state"] != "done" or not job.get("image_path"):
            return web.json_response(
                {"error": {"message": "出图失败：%s" % (job.get("error") or "超时"),
                           "code": "E_JOB", "type": "generation_error"}}, status=504)
        try:
            img_bytes = Path(job["image_path"]).read_bytes()
        except Exception as e:
            return web.json_response(
                {"error": {"message": "读图失败：%r" % e, "code": "E_IO",
                           "type": "io_error"}}, status=500)

        item = {"revised_prompt": prompt}
        if fmt == "url":
            item["url"] = str(request.url.with_path("/api/job/%s/image" % job["id"]))
        else:
            item["b64_json"] = base64.b64encode(img_bytes).decode("ascii")
        data_list.append(item)

    log("OpenAI 出图完成 n=%d %dx%d steps=%d fmt=%s" % (n, w, h, steps, fmt))
    return web.json_response({"created": created, "data": data_list})


async def h_openai_health(request):
    return web.json_response({"ok": True, "service": "wb_pcapi-openai", "version": VERSION})


async def h_text_plain(request):
    """POST /api/text/plain {text} | {texts:[...]} → 纯文本降级（纯 CPU 的 mdplain 转换，不需要 GPU 租约）。

    给手机端补渲染器之前用：已经落在会话里的 markdown 历史，
    可以一次性转成一屏能读的纯文本，不用 PC 重跑模型。
    """
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    texts = body.get("texts")
    if isinstance(texts, list):
        return web.json_response({"ok": True,
                                  "plains": [mdplain.to_plain(t) for t in texts]})
    t = body.get("text")
    if t is None:
        return web.json_response({"ok": False, "error": "E_INPUT",
                                  "message": "需要 text 或 texts"}, status=400)
    return web.json_response({"ok": True, "plain": mdplain.to_plain(t)})


async def h_auth_rotate(request):
    """轮换令牌。默认只演算（dry_run），确认后带 dry_run=false 才真换。

    为什么要宽限期（2026-12-08）：
      手机里的 .pc-bridge.md 是静态写死的 token，一换立刻 401 掉线。
      所以旧令牌默认保留 24 小时，够人从从容容把新值写进手机；
      宽限期到点自动失效，不用再回来删。
    """
    global TOKEN
    try:
        body = await request.json() if request.can_read_body else {}
    except Exception:
        body = {}
    if not isinstance(body, dict):
        body = {}
    dry = body.get("dry_run")
    dry = True if dry is None else bool(dry)
    try:
        grace_h = float(body.get("grace_hours") or 24)
    except Exception:
        grace_h = 24.0
    grace_h = max(0.0, min(grace_h, 720.0))
    new = secrets.token_hex(16)
    if dry:
        return web.json_response({
            "ok": True, "dry_run": True, "candidate": new, "grace_hours": grace_h,
            "note": "没动任何东西。确认要换就再 POST 一次，带 {\"dry_run\": false}"})
    old = TOKEN
    try:
        raw = json.loads(CFG_PATH.read_text(encoding="utf-8"))
        raw.setdefault("auth", {})["token"] = new
        tmp = CFG_PATH.with_suffix(".tmp")
        tmp.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(CFG_PATH)
    except Exception as e:
        return web.json_response({"ok": False, "error": "E_WRITE",
                                  "message": "写 config.json 失败，令牌未变：%r" % (e,)},
                                 status=500)
    if grace_h > 0 and old:
        PREV_TOKENS[old] = time.time() + grace_h * 3600
        _prev_save()          # ★ 必须落盘，否则重启后宽限期失效
    TOKEN = new
    CFG.setdefault("auth", {})["token"] = new
    log("令牌已轮换：旧令牌保留 %.1f 小时。新令牌写进手机 .pc-bridge.md" % grace_h)
    return web.json_response({
        "ok": True, "dry_run": False, "token": new, "grace_hours": grace_h,
        "note": "把 token 写进手机 .pc-bridge.md 并重开插件；旧令牌在宽限期内仍可用"})



# ================= 2026-12-15：分块上传（30MB / 断点续传） =================
# 动机：整包 30MB 走公网入口实测 185s 后被 Caddy 502 + 打死 SSH 隧道。
# 现在按 1MB 分块，每块独立请求（可在断线后只补没收到的块），最后合并 + sha256 校验。
UPLOAD_CHUNK = 1024 * 1024
UPLOAD_MAX = 30 * 1024 * 1024
_UPLOAD_ID_RE = re.compile(r"^up_[0-9a-f]{16}$")


def _upload_root():
    d = Path(ROOT) / "state" / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _upload_dir(uid):
    if not isinstance(uid, str) or not _UPLOAD_ID_RE.match(uid):
        return None
    return _upload_root() / uid


def _upload_meta_read(uid):
    d = _upload_dir(uid)
    if d is None:
        return None
    try:
        mp = d / "meta.json"
        if mp.is_file():
            return json.loads(mp.read_text(encoding="utf-8"))
    except Exception:
        pass
    return None


def _upload_meta_write(uid, meta):
    d = _upload_dir(uid)
    if d is None:
        raise ValueError("bad upload id")
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "meta.json.tmp"
    tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / "meta.json")


def _upload_chunk_path(uid, idx):
    return _upload_dir(uid) / "chunks" / ("%06d.part" % idx)


def _upload_received(meta):
    uid = meta["upload_id"]
    out = []
    for i in range(int(meta.get("chunks_total") or 0)):
        f = _upload_chunk_path(uid, i)
        try:
            want = min(UPLOAD_CHUNK, int(meta["size"]) - i * UPLOAD_CHUNK)
            if f.is_file() and f.stat().st_size == want:
                out.append(i)
        except Exception:
            pass
    return out


def _upload_reply(meta, **extra):
    rec = _upload_received(meta)
    total = int(meta.get("chunks_total") or 0)
    d = {
        "ok": True, "upload_id": meta["upload_id"], "name": meta.get("name", ""),
        "size": meta.get("size", 0), "chunk_size": UPLOAD_CHUNK,
        "chunks_total": total, "received": rec,
        "missing": [i for i in range(total) if i not in rec],
        "done": bool(meta.get("done")), "sha256": meta.get("sha256", ""),
        "mime": meta.get("mime", ""), "created": meta.get("created", 0),
        "max_bytes": UPLOAD_MAX,
    }
    if meta.get("done"):
        d["file_id"] = meta["upload_id"]
        d["path"] = meta.get("path", "")
    d.update(extra)
    return d


async def h_upload_init(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    name = str(body.get("name") or "").replace("\\", "/").split("/")[-1].strip() or "file.bin"
    try:
        size = int(body.get("size") or 0)
    except Exception:
        size = 0
    if size <= 0:
        return web.json_response({"ok": False, "error": "E_SIZE",
                                  "message": "size 必须为正整数（字节）"}, status=400)
    if size > UPLOAD_MAX:
        return web.json_response({"ok": False, "error": "E_TOO_BIG",
                                  "message": "超过上限 %.1fMB（%d 字节）" % (UPLOAD_MAX / 1048576, UPLOAD_MAX)},
                                 status=413)
    sha = str(body.get("sha256") or "").lower().strip()
    if sha and (len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha)):
        return web.json_response({"ok": False, "error": "E_SHA256"}, status=400)
    mime = str(body.get("mime") or "")
    # 同一个 sha256+size 已完整传过 → 直接复用，不重传（幂等）
    if sha:
        for mp in _upload_root().glob("*/meta.json"):
            try:
                em = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                continue
            if em.get("done") and em.get("sha256") == sha and em.get("size") == size:
                log("上传复用已有文件 %s（%s, %d 字节）" % (em["upload_id"], em.get("name"), size))
                return web.json_response(_upload_reply(em, reused=True))
    uid = "up_" + secrets.token_hex(8)
    while _upload_meta_read(uid) is not None:
        uid = "up_" + secrets.token_hex(8)
    d = _upload_dir(uid)
    (d / "chunks").mkdir(parents=True, exist_ok=True)
    meta = {"upload_id": uid, "name": name, "size": size, "sha256": sha, "mime": mime,
            "chunk_size": UPLOAD_CHUNK, "chunks_total": (size + UPLOAD_CHUNK - 1) // UPLOAD_CHUNK,
            "created": time.time(), "done": False, "path": ""}
    _upload_meta_write(uid, meta)
    log("上传开始 %s：%s（%.2fMB，%d 块）" % (uid, name, size / 1048576.0, meta["chunks_total"]))
    return web.json_response(_upload_reply(meta))


async def h_upload_status(request):
    uid = request.query.get("id", "")
    meta = _upload_meta_read(uid)
    if meta is None:
        return web.json_response({"ok": False, "error": "E_NOT_FOUND"}, status=404)
    return web.json_response(_upload_reply(meta))


async def h_upload_chunk(request):
    uid = request.query.get("id", "")
    meta = _upload_meta_read(uid)
    if meta is None:
        return web.json_response({"ok": False, "error": "E_NOT_FOUND"}, status=404)
    try:
        idx = int(request.query.get("index", "-1"))
    except Exception:
        idx = -1
    if idx < 0 or idx >= int(meta.get("chunks_total") or 0):
        return web.json_response({"ok": False, "error": "E_INDEX"}, status=400)
    if meta.get("done"):
        return web.json_response(_upload_reply(meta, index=idx, already=True))
    data = await request.read()
    want = min(UPLOAD_CHUNK, int(meta["size"]) - idx * UPLOAD_CHUNK)
    if len(data) != want:
        return web.json_response({"ok": False, "error": "E_LENGTH",
                                  "message": "chunk %d 应为 %d 字节，收到 %d" % (idx, want, len(data))},
                                 status=400)
    want_sha = (request.headers.get("X-Chunk-SHA256") or "").lower().strip()
    actual_sha = hashlib.sha256(data).hexdigest()
    if want_sha and want_sha != actual_sha:
        return web.json_response({"ok": False, "error": "E_CHUNK_HASH",
                                  "message": "chunk %d sha256 不符" % idx}, status=400)
    f = _upload_chunk_path(uid, idx)
    tmp = f.with_suffix(".part.tmp")
    tmp.write_bytes(data)
    os.replace(tmp, f)
    rec = _upload_received(meta)
    log("上传块 %s #%d/%d（%d 字节）→ 已收 %d/%d" % (
        uid, idx, int(meta["chunks_total"]), len(data), len(rec), int(meta["chunks_total"])))
    return web.json_response({"ok": True, "index": idx, "received": rec,
                              "next_missing": [i for i in range(int(meta["chunks_total"])) if i not in rec]})


async def h_upload_complete(request):
    body = {}
    try:
        body = await request.json()
    except Exception:
        body = {}
    uid = request.query.get("id", "") or str(body.get("id") or "")
    meta = _upload_meta_read(uid)
    if meta is None:
        return web.json_response({"ok": False, "error": "E_NOT_FOUND"}, status=404)
    if meta.get("done"):
        return web.json_response(_upload_reply(meta, reused=True))
    rec = _upload_received(meta)
    total = int(meta["chunks_total"])
    missing = [i for i in range(total) if i not in rec]
    if missing:
        return web.json_response({"ok": False, "error": "E_INCOMPLETE", "missing": missing,
                                  "message": "还有 %d 块没收到" % len(missing)}, status=409)
    d = _upload_dir(uid)
    final = d / "file.bin"
    tmp = d / "file.bin.tmp"
    h = hashlib.sha256()
    with open(tmp, "wb") as w:
        for i in range(total):
            with open(_upload_chunk_path(uid, i), "rb") as r:
                while True:
                    b = r.read(1024 * 1024)
                    if not b:
                        break
                    h.update(b)
                    w.write(b)
    actual = h.hexdigest()
    if meta.get("sha256") and meta["sha256"] != actual:
        try:
            tmp.unlink()
        except Exception:
            pass
        return web.json_response({"ok": False, "error": "E_SHA_MISMATCH",
                                  "message": "合并后 sha256 不符", "actual": actual,
                                  "expected": meta["sha256"]}, status=400)
    os.replace(tmp, final)
    meta["done"] = True
    meta["sha256"] = actual
    meta["path"] = str(final)
    meta["finished"] = time.time()
    _upload_meta_write(uid, meta)
    log("上传完成 %s：%s（%d 字节，sha256=%s…）" % (uid, meta.get("name"), meta["size"], actual[:12]))
    return web.json_response(_upload_reply(meta))


async def h_upload_list(request):
    items = []
    try:
        for mp in _upload_root().glob("*/meta.json"):
            try:
                m = json.loads(mp.read_text(encoding="utf-8"))
            except Exception:
                continue
            items.append({"upload_id": m.get("upload_id"), "name": m.get("name"),
                          "size": m.get("size"), "done": bool(m.get("done")),
                          "created": m.get("created", 0), "sha256": m.get("sha256", ""),
                          "received": len(_upload_received(m)),
                          "chunks_total": m.get("chunks_total", 0)})
    except Exception:
        pass
    items.sort(key=lambda x: x.get("created") or 0, reverse=True)
    return web.json_response({"ok": True, "items": items[:100], "count": len(items)})


# ================= 2026-12-18：PC → 私人工作台 App 出件箱（替代 send_to_phone 的飞书通道） =================
# 手机壳（smali 补丁）新增 /api/pc/outbox* 三条路由代理到这里；走既有 X-WB-Token 鉴权与限流。
async def h_outbox_list(request):
    try:
        limit = int(request.query.get("limit") or 100)
    except Exception:
        limit = 100
    since = request.query.get("since")
    try:
        data = await asyncio.to_thread(phone_outbox.listing, limit, since)
    except Exception as e:
        log("outbox 列表失败：%r" % e)
        return web.json_response({"ok": False, "error": "E_OUTBOX", "message": "读取失败"}, status=500)
    return web.json_response(data, headers={"Cache-Control": "no-store"})


async def h_outbox_file(request):
    iid = request.match_info.get("id") or request.query.get("id") or ""
    r = await asyncio.to_thread(phone_outbox.resolve, iid)
    if not r:
        return web.json_response({"ok": False, "error": "E_OUTBOX_NOTFOUND",
                                  "message": "文件不存在或已过期"}, status=404)
    path, meta = r
    headers = {"Content-Type": meta.get("mime") or "application/octet-stream",
               "Cache-Control": "private, max-age=300",
               "X-Content-Type-Options": "nosniff"}
    if (request.query.get("dl") or "") in ("1", "true"):
        import urllib.parse as _up
        headers["Cache-Control"] = "no-store"
        headers["Content-Disposition"] = ("attachment; filename*=UTF-8''"
                                          + _up.quote(str(meta.get("name") or "file")))
    return web.FileResponse(path, headers=headers)


def register_outbox(app):
    app.router.add_get("/api/outbox", h_outbox_list)
    app.router.add_get("/api/outbox/file/{id}", h_outbox_file)
    app.router.add_get("/api/outbox/file", h_outbox_file)


def register_upload(app):
    app.router.add_post("/api/upload/init", h_upload_init)
    app.router.add_get("/api/upload/status", h_upload_status)
    app.router.add_put("/api/upload/chunk", h_upload_chunk)
    app.router.add_post("/api/upload/chunk", h_upload_chunk)
    app.router.add_post("/api/upload/complete", h_upload_complete)
    app.router.add_get("/api/upload/list", h_upload_list)



# ================= 2026-12-16：本地语音转写（faster-whisper small, CPU） =================
# 只读：拿已完成的上传音频（upload_id）→ 转文字返回；不联网（模型已下到 models/faster-whisper-small）。
_ASR_MODEL = None
_ASR_LOCK = threading.Lock()
_ASR_READY = {"ok": False, "error": "not loaded"}


def _asr_model_dir():
    return Path(ROOT) / "models" / "faster-whisper-small"


def _asr_transcribe(path):
    global _ASR_MODEL
    with _ASR_LOCK:
        if _ASR_MODEL is None:
            from faster_whisper import WhisperModel
            wm = WhisperModel(str(_asr_model_dir()), device="cpu", compute_type="int8")
            _ASR_MODEL = wm
            _ASR_READY["ok"] = True
        segs, info = _ASR_MODEL.transcribe(path, beam_size=1, vad_filter=True)
        text = "".join(x.text for x in segs).strip()
        try:
            import zhconv
            text = zhconv.convert(text, "zh-cn")
        except Exception:
            pass
        return {"text": text, "language": getattr(info, "language", ""),
                "duration": getattr(info, "duration", None)}


async def h_asr(request):
    try:
        body = await request.json()
    except Exception:
        return web.json_response({"ok": False, "error": "E_JSON"}, status=400)
    uid = str(body.get("upload_id") or "")
    meta = _upload_meta_read(uid)
    if meta is None or not meta.get("done") or not meta.get("path"):
        return web.json_response({"ok": False, "error": "E_NOT_FOUND",
                                  "message": "先传完音频（upload_id 要 done）"}, status=404)
    try:
        ap = Path(meta["path"])
    except Exception:
        return web.json_response({"ok": False, "error": "E_NOT_FOUND"}, status=404)
    if not ap.is_file():
        return web.json_response({"ok": False, "error": "E_MISSING_FILE"}, status=404)
    try:
        loop = asyncio.get_running_loop()
        out = await loop.run_in_executor(None, _asr_transcribe, str(ap))
    except Exception as e:
        log("asr 失败：%r" % e)
        return web.json_response({"ok": False, "error": "E_ASR", "message": str(e)[:300]}, status=500)
    log("asr 完成 %s：%s 字 / %.1fs" % (meta.get("name"), len(out.get("text") or ""),
                                        out.get("duration") or 0))
    return web.json_response(dict(out, ok=True))


def register_asr(app):
    app.router.add_post("/api/asr", h_asr)


async def h_device_pair(request):
    """Bootstrap-bound device key. The secret is returned once and never logged.

    First phone may pair through the authenticated tunnel (token in header);
    after a device exists, new devices must pair from a non-public/local
    request. An existing device id can never re-fetch its secret remotely.
    """
    try:
        body = await request.json()
    except Exception:
        body = {}
    did = str(body.get("device_id") or "").strip()
    name = str(body.get("name") or "phone")[:80]
    try:
        _pub = bool(is_public_request(request))
    except Exception:
        _pub = True
    rec, err = device_auth.pair_device(did, name, allow_new_when_others=not _pub)
    if err:
        msg = {"E_DEVICE_ID": "device_id 格式不合法",
               "E_DEVICE_EXISTS": "该设备已配对；不会重复下发密钥",
               "E_DEVICE_BOUND": "已有配对设备；新设备必须从本机非公网通道配对"}.get(err, err)
        return web.json_response({"ok": False, "error": err, "message": msg},
                                 status=400 if err == "E_DEVICE_ID" else 403)
    log("设备配对成功 device=%s name=%s public=%s" % (did[:20], name[:40], _pub))
    return web.json_response({"ok": True, "device_id": rec["device_id"],
                              "secret": rec["secret"], "algorithm": rec["algorithm"]})


async def h_device_status(request):
    """Diagnostics without secrets: shows whether this request was device-authenticated."""
    _d = request.get("wb_device_auth") or None
    return web.json_response({"ok": True, "device_authenticated": bool(_d),
                              "device_id": (_d or {}).get("device_id") or "",
                              "public_request": bool(is_public_request(request)),
                              "device_count": device_auth.device_count()})


async def h_estop(request):
    """S1-X 紧急停止最小闭环：只阻止后续有副作用工具并取消当前运行的 agent job。
    不删除任务/文件，不回滚已经成功的写；读操作不受影响。"""
    if request.method == "GET":
        return web.json_response({"ok": True, "estop": estop.status()})
    try:
        body = await request.json()
    except Exception:
        body = {}
    want = body.get("active", body.get("on", True))
    if isinstance(want, str):
        want = want.strip().lower() not in ("0", "false", "no", "off", "")
    if not want:
        estop.clear()
        return web.json_response({"ok": True, "estop": estop.status()})
    estop.activate(reason=str(body.get("reason") or "")[:300], by=str(body.get("by") or "api")[:40])
    cancelled = 0
    try:
        for _k, _j in list(_AGENT_JOBS.items()):
            if not isinstance(_j, dict) or _j.get("status") != "running":
                continue
            _t = _j.get("task")
            if _t is not None and not _t.done():
                try:
                    _t.cancel()
                except Exception:
                    pass
            _j["status"] = "cancelled"
            _j["error"] = "紧急停止"
            try:
                _job_save(_j, force=True)
            except Exception:
                pass
            cancelled += 1
    except Exception:
        pass
    # v2.0 Phase 1：急停同时中止统一队列当前正在跑的任务（图像/文本/队列 agent），
    # 不再只取消 _AGENT_JOBS；等待中的任务不删除，但后续副作用工具会被中央闸门拒绝。
    try:
        _tq = getattr(tasks_mod, "Q", None) if tasks_mod is not None else None
        if _tq is not None and getattr(_tq, "current", None):
            _cur_tid = _tq.current
            _qt, _qerr = _tq.abort(_cur_tid)
            if not _qerr:
                cancelled += 1
                log("紧急停止：已中止队列当前任务 %s" % _cur_tid)
    except Exception:
        pass
    return web.json_response({
        "ok": True, "estop": estop.status(), "cancelled_running_jobs": cancelled,
        "note": "紧急停止只阻止后续有副作用工具并取消当前运行任务；不删除任务/文件；已完成写入不回滚。",
    })


async def h_reviews(request):
    """v2.0 WP-08：待人工审核任务列表（recovery=WAITING_REVIEW / UNKNOWN）。只读。"""
    if tasks_mod is None:
        return web.json_response({"ok": False, "error": "E_UNAVAILABLE", "items": []}, status=503)
    items = []
    for t in tasks_mod.list_reviews(500):
        try:
            items.append(tasks_mod.public(t, detail=False))
        except Exception:
            pass
    return web.json_response({"ok": True, "items": items,
                              "counts": {"WAITING_REVIEW": sum(1 for x in items if (x.get("recovery") or {}).get("state") == "WAITING_REVIEW"),
                                         "UNKNOWN": sum(1 for x in items if (x.get("recovery") or {}).get("state") == "UNKNOWN")}})


async def h_task_review(request):
    """v2.0 WP-08：人工审核动作（ack/resolve 或 retry_new）。

    · ack/resolve：只标记 recovery=REVIEWED 并写 review.acked 事件；不改终态任务行。
    · retry：不复活已终态任务；新建一个 queue agent 任务（params 带 _retry_of），
      旧任务 recovery=RETRY_QUEUED + review.retry_queued 事件；UNKNOWN 必须显式
      confirm_side_effects=true 且给出 note，防误重放副作用。
    """
    if tasks_mod is None:
        return web.json_response({"ok": False, "error": "E_UNAVAILABLE"}, status=503)
    tid = (request.match_info.get("tid") or "").strip()
    t = tasks_mod.get(tid)
    if not t:
        return web.json_response({"ok": False, "error": "E_NOTFOUND", "message": "任务不存在"}, status=404)
    old_rs = t.get("recovery_state") or ""
    if old_rs not in ("WAITING_REVIEW", "UNKNOWN"):
        return web.json_response({"ok": False, "error": "E_NOT_REVIEWABLE",
                                  "message": "该任务当前不在待审核状态（%s）" % (old_rs or "无")}, status=409)
    try:
        body = await request.json()
    except Exception:
        body = {}
    decision = str(body.get("decision") or "").strip().lower()
    note = str(body.get("note") or "").strip()[:500]
    operator = str(body.get("operator") or "api").strip()[:40] or "api"
    if decision in ("ack", "resolve"):
        nt = tasks_mod.set_recovery(tid, "REVIEWED",
                                   ("原状态 %s；审核人 %s：%s" % (old_rs, operator, note or "已确认"))[:1000])
        tasks_mod.record_event(tid, "review.acked", {"previous": old_rs, "operator": operator, "note": note})
        return web.json_response({"ok": True, "decision": "ack", "task": tasks_mod.public(nt, detail=False)})
    if decision in ("retry", "retry_new"):
        if old_rs == "UNKNOWN":
            if not bool(body.get("confirm_side_effects")):
                return web.json_response({"ok": False, "error": "E_REVIEW_CONFIRM_REQUIRED",
                                          "message": "该任务结果为 UNKNOWN（可能有副作用）；必须显式传 confirm_side_effects=true 并写明 note 才能新建重试任务"}, status=409)
            if not note:
                return web.json_response({"ok": False, "error": "E_REVIEW_NOTE_REQUIRED",
                                          "message": "重试 UNKNOWN 任务必须填写人工核验 note"}, status=409)
        params = dict(t.get("params") or {})
        for _k in ("_run_id", "_handoff", "_tools_allow", "_route", "_review_required", "_task_id"):
            params.pop(_k, None)
        if t.get("kind") != "text" or not params.get("messages"):
            return web.json_response({"ok": False, "error": "E_RETRY_UNSUPPORTED",
                                      "message": "仅支持带 messages 的文本 agent 任务自动转重试；图像/其它类型请人工处理"}, status=409)
        q = getattr(tasks_mod, "Q", None)
        if q is None:
            return web.json_response({"ok": False, "error": "E_QUEUE_UNAVAILABLE"}, status=503)
        newp = dict(params)
        newp["_retry_of"] = tid
        newp["_retry_approved_by"] = operator
        newp["_retry_note"] = note
        nt = q.submit("text", "agent", newp, session_id=t.get("session_id") or "",
                      title=("重试：" + (t.get("title") or "任务"))[:60])
        tasks_mod.set_recovery(tid, "RETRY_QUEUED",
                              ("已转新任务 %s；审核人 %s：%s" % (nt["id"], operator, note or "人工确认重试"))[:1000])
        tasks_mod.record_event(tid, "review.retry_queued",
                               {"new_task_id": nt["id"], "previous": old_rs, "operator": operator,
                                "note": note, "confirm_side_effects": bool(body.get("confirm_side_effects"))})
        return web.json_response({"ok": True, "decision": "retry", "new_task_id": nt["id"],
                                  "task": tasks_mod.public(nt, detail=False)})
    return web.json_response({"ok": False, "error": "E_REVIEW_DECISION",
                              "message": "decision 只支持 ack/resolve/retry"}, status=400)


async def h_notifications(request):
    """S1-B：只读通知投影（不建新表、不是权威）。

    - 任务终态（done/failed，直接与队列来源都在 tasks 表）→ 每条 task 一条；
    - 当前待确认写入 → 每个 approval 一条（稳定 id，处理后自然消失）；
    - 最近一次模型切换的完成/失败 → 按 started_at+结果 为稳定 id。
    客户端用稳定 id 去重；since（epoch 秒）只过滤任务/模式事件，避免历史刷屏。
    """
    try:
        since = float(request.query.get("since") or 0)
    except Exception:
        since = 0.0
    now = time.time()
    items = []
    try:
        rows = tasks_mod.listing("all", 200) if tasks_mod else []
    except Exception:
        rows = []
    for t in rows or []:
        st = t.get("state")
        if st not in ("done", "failed"):
            continue
        ts = float(t.get("finished") or t.get("started") or t.get("created") or 0)
        if ts <= since:
            continue
        items.append({
            "id": "task:%s:%s" % (t.get("id"), st),
            "kind": "task_done" if st == "done" else "task_failed",
            "ts": round(ts, 3),
            "task_id": t.get("id") or "",
            "session_id": t.get("session_id") or "",
            "state": st,
            "title": "任务完成" if st == "done" else "任务失败",
        })
    try:
        pend = agent_runner.toolset.pending_writes() if agent_runner is not None else []
    except Exception:
        pend = []
    for x in pend or []:
        aid = str(x.get("approval_id") or x.get("id") or "").strip()
        if not aid:
            continue
        items.append({
            "id": "approval:%s" % aid,
            "kind": "approval_pending",
            "ts": round(now, 3),
            "task_id": "",
            "session_id": "",
            "state": "pending",
            "title": "有一项操作待确认",
            "approval_id": aid,
        })
    try:
        _st = MODE_STATE
        _ft = float(_st.get("finished_at") or 0)
        _m = _st.get("mode")
        if _ft > since and _m in ("text", "image", "error"):
            _ok = _m in ("text", "image")
            items.append({
                "id": "mode:%d:%s" % (int(float(_st.get("started_at") or _ft)), "ok" if _ok else "failed"),
                "kind": "mode_switched" if _ok else "mode_failed",
                "ts": round(_ft, 3),
                "task_id": "",
                "session_id": "",
                "state": "done" if _ok else "failed",
                "title": "模型切换完成" if _ok else "模型切换失败",
            })
    except Exception:
        pass
    items.sort(key=lambda x: float(x.get("ts") or 0))
    return web.json_response({"ok": True, "now": round(now, 3), "count": len(items), "items": items})


def make_app():
    app = web.Application(middlewares=[cors, pub_trace, guard],
                          client_max_size=48 * 1024 * 1024)
    # 任务库初始化 + 回填盘上已有图片 + 把最近任务载入内存
    if jobstore is not None:
        try:
            jobstore.init()
            added = jobstore.backfill_from_images(
                str(ROOT / CFG["paths"]["images"]))
            rows = jobstore.load_recent(MAX_JOBS)
            for j in reversed(rows):
                JOBS[j["id"]] = j
                if j["id"] not in JOB_ORDER:
                    JOB_ORDER.append(j["id"])
            log("任务库就绪：回填 %d 张历史图，载入 %d 条任务" % (added, len(rows)))
        except Exception as e:
            log("任务库初始化失败：%r" % e)
    # ★ 2026-12-06：把上次的 agent 任务状态读回来（跑一半的标 interrupted）
    #   —— wb_api 重启后手机仍能查到「上一轮跑到哪/为什么没完」。
    # v2.0 Phase 1：先取单实例执行锁；拿不到锁说明旧进程还活着，不加载/改写其任务
    # （e967：新进程启动恢复曾把旧进程正在跑的 direct 任务误标 failed）。
    _lock_ok = False
    if tasks_mod is not None:
        try:
            _lock_ok = bool(tasks_mod.acquire_instance_lock())
            if not _lock_ok:
                log("⚠ 另一个 wb_api 实例持有执行锁：跳过任务快照恢复（不改写其运行中任务）")
        except Exception as e:
            log("单实例锁获取异常：%r" % e)
    else:
        _lock_ok = True
    if _lock_ok:
        try:
            _jobs_load()
        except Exception as e:
            log("任务快照载入异常：%r" % e)
    # 启动后台巡看：出图模式空闲太久自动切回文本（否则手机对话没兜底）
    app.on_startup.append(_on_startup)
    app.router.add_get("/fh/today.txt", h_fh_today)
    app.router.add_get("/fh/brief.txt", h_fh_brief)
    app.router.add_get("/api/brief", h_brief)
    app.router.add_get("/api/health", h_health)
    app.router.add_get("/api/notifications", h_notifications)
    app.router.add_get("/api/estop", h_estop)
    app.router.add_post("/api/estop", h_estop)
    app.router.add_post("/api/device/pair", h_device_pair)
    app.router.add_get("/api/device/status", h_device_status)
    app.router.add_get("/api/mode", h_mode_get)
    app.router.add_get("/ui/mode", h_mode_ui)
    app.router.add_post("/api/mode", h_mode_post)
    app.router.add_get("/api/status", h_status)
    app.router.add_get("/api/witness", h_witness)
    app.router.add_get("/api/caps", h_caps)
    app.router.add_post("/api/chat", h_chat)
    app.router.add_post("/api/text/plain", h_text_plain)
    app.router.add_post("/api/chat/stream", h_chat_stream)
    app.router.add_post("/api/agent/stream", h_agent_stream)
    app.router.add_post("/api/agent/submit", h_agent_submit)
    app.router.add_get("/api/handoff", h_handoff_list)
    app.router.add_get("/api/agent/job", h_agent_job)
    app.router.add_post("/api/agent/cancel", h_agent_cancel)
    app.router.add_get("/api/agent/pending", h_agent_pending)
    app.router.add_get("/api/agent/unread", h_agent_unread)
    app.router.add_post("/api/agent/approve", h_agent_approve)
    app.router.add_post("/api/image", h_image)
    app.router.add_post("/api/image/hold", h_image_hold)
    app.router.add_get("/api/image/hold", h_image_hold_get)
    # OpenAI 兼容（给手机内置「生图」模块当远端引擎用 —— 它出图会原生存相册）
    app.router.add_get("/v1/models", h_openai_models)
    app.router.add_post("/v1/images/generations", h_openai_images)
    app.router.add_get("/v1/health", h_openai_health)
    app.router.add_get("/api/job/{jid}", h_job)
    app.router.add_delete("/api/job/{jid}", h_job_delete)
    app.router.add_get("/api/images", h_images)
    app.router.add_post("/api/job/{jid}/like", h_golden_like)
    app.router.add_get("/api/golden", h_golden_list)
    app.router.add_get("/api/favorites", h_golden_list)
    app.router.add_get("/api/favorites/fewshot", h_fewshot)
    app.router.add_post("/api/prompt/assist", h_prompt_assist)
    app.router.add_get("/api/job/{jid}/image", h_job_image)
    app.router.add_get("/api/job/{jid}/video", h_job_video)
    app.router.add_get("/api/models", h_models)
    app.router.add_get("/api/image/models", h_image_models)
    app.router.add_post("/api/models/switch", h_models_switch)
    app.router.add_get("/api/events", h_events)
    app.router.add_get("/api/events/ping", h_events_ping)
    app.router.add_post("/api/auth/rotate", h_auth_rotate)
    if resmon is not None:
        def _q_provider():
            if tasks_mod is None:
                return None, None
            c = tasks_mod.counts() or {}
            return c.get("waiting"), c.get("running")

        def _mode_provider():
            return (MODE_STATE or {}).get("mode") or ""

        try:
            resmon.register(app, {"queue": _q_provider, "mode": _mode_provider})
        except Exception as e:
            log("⚠ resmon 挂载失败（/api/resource 没有）：%r" % e)
    if tasks_mod is not None:
        tasks_mod.register(app)          # /api/tasks*（统一 FIFO 队列）
        try:
            app.router.add_get("/api/tasks/{tid}/trace", h_task_trace)
        except Exception as e:
            log("⚠ /api/tasks/{id}/trace 挂载失败：%r" % e)
    # v2.0 WP-08：待人工审核列表 + 审核动作（ack/resolve/retry→新建 queue agent 任务）
    app.router.add_get("/api/reviews", h_reviews)
    app.router.add_post("/api/tasks/{tid}/review", h_task_review)
    try:
        register_upload(app)
    except Exception as e:
        log("⚠ 上传路由挂载失败：%r" % e)
    try:
        register_asr(app)
    except Exception as e:
        log("⚠ ASR 路由挂载失败：%r" % e)
    try:
        register_outbox(app)
    except Exception as e:
        log("⚠ 出件箱路由挂载失败：%r" % e)
    # 2026-12-28 站点功能：/status 状态页 + /f 文件分享站（必须在兜底路由之前）
    try:
        wb_status_page.register(app, api=sys.modules[__name__])
    except Exception as e:
        log("⚠ 状态页路由挂载失败：%r" % e)
    try:
        wb_share.register(app, log=log, resolve_job=_resolve_image,
                          resolve_outbox=phone_outbox.resolve)
    except Exception as e:
        log("⚠ 文件分享路由挂载失败：%r" % e)
    sessions_store.register(app)
    imgstore.register(app)          # /api/img/chat/<hash>.<ext> 对话图
    # 2026-12-29 E2E 网关：CF 只见 POST /e2e 密文；内部转发回本机 8210 的既有业务路由。
    # token 传 callable：/api/auth/rotate 轮换后内部转发仍用活令牌。
    wb_e2e.register(app, log=log, cfg=CFG, token=lambda: TOKEN)
    app.router.add_get("/api/whoami", h_whoami)
    # ★ 兜底路由必须最后加：aiohttp 按注册顺序匹配，先加会把所有具体路由吞掉
    app.router.add_route("*", "/{tail:.*}", h_catch_all)
    return app


def main():
    global CFG, TOKEN, SEM
    patch_proactor_accept()          # 必须在事件循环起来之前打（否则监听 socket 一出错就没了）
    CFG = load_cfg()
    TOKEN = CFG["auth"]["token"]
    PREV_TOKENS.update(_prev_load())   # 宽限期跨重启保留
    SEM = asyncio.Semaphore(CFG["comfy"].get("max_concurrent", 1))
    host = CFG["server"].get("host", "0.0.0.0")
    port = int(CFG["server"].get("port", 8210))
    log("wb_api v%s 启动 监听 %s:%d" % (VERSION, host, port))
    # 2026-12-08：令牌不再打印。历史日志里已经泄露过 3 次，这类明文每次重启都会再泄一次。
    log("令牌已就绪（%d 位，只在 config.json 与本机 .pc-bridge.md 里）" % len(TOKEN or ""))
    # 2026-12-29 审计 API-01：启动时把「公网 token-only 生效档位」写清楚（不打印 token）。
    _ptf = _public_token_full()
    log("公网 token-only 权限：%s（WB_PUBLIC_TOKEN_FULL=%s，缺省=只读）"
        % ("owner/全权限（显式开启）" if _ptf else "只读 public（需设备签名/E2E 才可写）",
           "1" if _ptf else "0"))
    log("ComfyUI=%s  LLM=%s" % (CFG["comfy"]["base"], CFG["llm"]["base"]))
    web.run_app(make_app(), host=host, port=port, print=None)


if __name__ == "__main__":
    main()
