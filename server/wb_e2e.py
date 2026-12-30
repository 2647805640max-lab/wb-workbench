# -*- coding: utf-8 -*-
"""wb_e2e.py — PC 侧 E2E 网关（服务端）。契约：docs/E2E-LINK-20261229.md §2。

CF / 中间人只看到 `POST /e2e`（密文信封）与 `GET /e2e/pub`（PC 公钥 + 指纹）。
路径、方法、头、请求体、响应体、状态码全部在密文里。

wb_api.py 接入方式（两处最小改动）：
    import wb_e2e
    ...
    # make_app() 里、兜底路由之前：
    wb_e2e.register(app, log=log, cfg=CFG, token=lambda: TOKEN)
    # guard() 顶部、OPTIONS 之后：
    if request.path in ("/e2e", "/e2e/pub"):
        return await handler(request)

密码学（与手机 / Java 端互通，见 scripts/e2e_client_ref.py）：
  * 曲线 P-256；公钥 = X.509 SubjectPublicKeyInfo DER 的标准 base64。
  * ECDH shared = 32 字节大端 x 坐标；HKDF-SHA256：
        req_key  = HKDF(shared, salt,  "wb-e2e-v1|key|" + op)
        resp_key = HKDF(shared, salt2, "wb-e2e-v1|key|resp|" + op)
  * AES-256-GCM，tag 128-bit（cryptography 的 AESGCM 输出 ct||tag）。
  * tran = "wb-e2e-v1|" + op + "|" + dev + "|" + epk + "|" + salt + "|" + str(ts) + "|" + nonce
  * 请求 AAD = utf8(tran)；缓冲响应 AAD = utf8(tran + "|resp")。
  * 信封 nonce：契约 §2.3 写 "<hex 32 字符>"（16B），§2.2 又写 GCM nonce 12B。
    本实现的兼容处理：nonce 允许 32 hex（16B）或 24 hex（12B）两种，
    GCM nonce = bytes.fromhex(nonce)[:12]（16B 时取前 12 字节）；
    tran/HMAC/AAD 用信封 nonce 的原字符串。参考客户端发 32 hex。

请求信封（POST /e2e, Content-Type: application/json）：
    {"v":1,"op":"req"|"enroll","dev":"dev-…","alg":"P256","epk":"<b64 SPKI>",
     "salt":"<b64 16B>","ts":<unix 秒>,"nonce":"<hex>","sig":"<b64 ECDSA DER 或空串>",
     "ct":"<b64 AES-GCM>"}
  * op=req    inner = {"m":"GET","p":"/api/...","h":{...白名单...},"b":"<b64 原始请求体或空串>"}；
              sig = ECDSA(SHA256, DER) over utf8(tran)，用注册表里该 dev 的 sign_pub 验签。
  * op=enroll inner = {"dev","ecdh_pub","sign_pub","ts","nonce","hmac"}；
              外层 sig 必须是 ""；inner 的 dev/ts/nonce 必须与外层完全相同；
              hmac = hex HMAC-SHA256(key=bytes.fromhex(device_auth.secret),
                      msg="wb-e2e-enroll-v1|"+dev+"|"+ecdh_pub+"|"+sign_pub+"|"+str(ts)+"|"+nonce)。
              通过后写入/覆盖 state/e2e_devices.json（名字取 device_auth 的 name）。

响应（HTTP 200，Cache-Control: no-store，CORS 由 wb_api 的 cors 中间件加）：
  * 缓冲：{"v":1,"alg":"P256","salt2":"<b64 16B>","nonce2":"<b64 12B>","ct":"<b64>"}；
    明文 = {"st":<上游状态码>,"h":{Content-Type,Content-Disposition,Retry-After},"b":"<b64 上游响应体>"}。
    enroll 成功也走这一形态：明文 {"st":200,"h":{"Content-Type":"application/json"},
    "b":"<b64({\"ok\":true,\"enrolled\":true,\"v\":1,\"dev\":…,\"fp\":…,\"ts\":…})>"}。
  * 流式（仅当上游 status==200 且 Content-Type 以 text/event-stream 开头）：
    响应头 Content-Type: application/x-wb-e2e-stream、X-WB-E2E-Salt: <b64 salt2 16B>、
    X-WB-E2E-Prefix: <b64 prefix 8B>、Cache-Control: no-store。
    帧 = [4B BE L][12B nonce=prefix8||counter4(BE，从 0)][L-12 B ct+tag]；
    AAD = utf8(tran + "|stream|" + str(counter))；明文=上游原始字节块（本实现按 ≤16KiB 切帧）。
    无结束帧，HTTP EOF 结束。
  * 明文错误（只在“尚未建立可信信道”时）：HTTP 400/401/403/413/429/500/405，
    {"ok":false,"error":"E_E2E_*","message":"…"} + Cache-Control: no-store。
    E2E code：E_E2E_REQUEST(400) E_E2E_TOO_LARGE(413) E_E2E_DECRYPT/E_E2E_SIG/E_E2E_TS/
    E_E2E_REPLAY/E_E2E_ENROLL/E_E2E_UNREGISTERED(401) E_E2E_UNPAIRED(403) E_E2E_RATE(429)。
    解密成功后的错误一律加密：inner 非法 → st=400 {"ok":false,"error":"E_E2E_PATH"|"E_E2E_INNER"}；
    上游转发失败 → st=502 {"ok":false,"error":"E_E2E_UPSTREAM"}；其它 → st=500 E_E2E_INTERNAL。

内部转发：只发往 127.0.0.1:<cfg.server.port>；加 X-WB-Token（wb_api 的活令牌），
绝不转发 X-WB-Origin（→ 上游 guard 视作本机 owner）；只转发白名单头
Content-Type/Accept/Accept-Language/Content-Disposition/Idempotency-Key；
timeout=(total=None, sock_connect=10, sock_read=None)；不跟随重定向；Cookie 不入 jar。

管理：python scripts/e2e_manage.py status|devices|revoke <dev>
状态文件：state/e2e_identity.json（私钥，0600 + Windows ACL 收紧，绝不打印）、
          state/e2e_devices.json（公开注册表：ecdh_pub/sign_pub/created/last_seen/name）。
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import re
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

from aiohttp import ClientSession, ClientTimeout, DummyCookieJar, TCPConnector, web
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from yarl import URL

import device_auth

ROOT = Path(__file__).resolve().parent

PROTO_V = 1
ALG = "P256"
CLOCK_SKEW_SEC = 300
NONCE_TTL_SEC = 600


def _env_int(name, default):
    try:
        v = os.environ.get(name)
        return int(v) if v else default
    except Exception:
        return default


# 契约 §2.3：信封 ≤4MiB、ct 解码后 ≤3MiB（1MiB 上传分片够用）；可用环境变量放宽。
MAX_ENVELOPE = _env_int("WB_E2E_MAX_ENVELOPE", 4 * 1024 * 1024)
MAX_CT = _env_int("WB_E2E_MAX_CT", 3 * 1024 * 1024)
MAX_EPK_B64 = 1024
MAX_SIG_B64 = 1024
MAX_HEADER_VAL = 4096
MAX_INNER_PATH = 8192
FRAME_CHUNK = 16 * 1024                  # 流式每帧明文上限
MAX_STREAM_FRAME = 12 + 1024 * 1024      # 解码端容忍上限（这里只发 ≤16KiB）
RATE_E2E_PER_MIN = _env_int("WB_E2E_RATE_PER_MIN", 600)
RATE_PUB_PER_MIN = _env_int("WB_E2E_PUB_RATE_PER_MIN", 120)

DEV_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{8,80}$")
# 32 hex = 16B（契约 §2.3），24 hex = 12B（兼容 §2.2 的 12B GCM nonce 写法）
NONCE_RE = re.compile(r"^(?:[0-9a-fA-F]{24}|[0-9a-fA-F]{32})$")
ALLOWED_METHODS = frozenset(("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"))
ALLOWED_INNER_HEADERS = {
    "content-type": "Content-Type",
    "accept": "Accept",
    "accept-language": "Accept-Language",
    "content-disposition": "Content-Disposition",
    "idempotency-key": "Idempotency-Key",
}
SAFE_RESP_HEADERS = ("Content-Type", "Content-Disposition", "Retry-After")


class E2EError(Exception):
    """协议层（明文错误）异常：code/message/status 直接回给客户端，不含敏感细节。"""

    def __init__(self, code, message, status=400):
        super().__init__(code)
        self.code = code
        self.message = message
        self.status = status


# ---------------------------------------------------------------- 小工具

def _b64e(b):
    return base64.b64encode(b).decode("ascii")


def _b64d(s):
    if not isinstance(s, str):
        raise ValueError("not str")
    return base64.b64decode(s.encode("ascii"), validate=True)


def _fp(spki_der):
    """PC 指纹：sha256(SPKI DER) 前 16 字节的 hex（32 字符）。"""
    return hashlib.sha256(spki_der).digest()[:16].hex()


def _hkdf(shared, salt, info):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=info.encode("utf-8")).derive(shared)


def _tran(op, dev, epk, salt, ts, nonce):
    return "wb-e2e-v1|%s|%s|%s|%s|%d|%s" % (op, dev, epk, salt, ts, nonce)


def _load_p256_pub(b64s):
    der = _b64d(b64s)
    if len(der) < 32 or len(der) > 1024:
        raise ValueError("bad pub len")
    pub = serialization.load_der_public_key(der)
    if not isinstance(pub, ec.EllipticCurvePublicKey) or not isinstance(pub.curve, ec.SECP256R1):
        raise ValueError("not P-256")
    return pub


def _warn(msg):
    try:
        print("[wb_e2e] " + msg, file=sys.stderr, flush=True)
    except Exception:
        pass


def _client_ip(request):
    try:
        cf = (request.headers.get("CF-Connecting-IP") or "").strip()
        if cf:
            return cf.split(",")[0].strip()[:64] or "?"
        return str(request.remote or "?")[:64]
    except Exception:
        return "?"


# 2026-12-29 审计 API-05：内层路径改为**前缀白名单**（真实存在的 /api/* 路由家族；按 root 匹配：
# 等于 root 或以 root + "/" 开头）。外层 ECDSA 验签 + 注册表仍是真正的门；这层是纵深防御，
# 不做最小权限（E2E = owner 等价）：拒绝 /api/e2e、未列出的 /api/*、穿越/编码歧义、非法 query。
# 注意：手机 Native 代理把 "path?query" 整体放进 inner.p（WbE2EProxy.java:551 -> WbE2E.send(req.target)），
# 所以**必须允许白名单路径上的 query**（如 /api/agent/unread?clear=1、/api/images?limit=20），
# 只对 /api/health 的 query 做白名单（仅 lite），因此 /api/health?x=1 会被拒。
_E2E_PATH_PREFIXES = (
    "/api/agent", "/api/asr", "/api/auth", "/api/brief", "/api/caps", "/api/chat",
    "/api/device", "/api/estop", "/api/events", "/api/favorites", "/api/file", "/api/files",
    "/api/golden", "/api/handoff", "/api/health", "/api/image", "/api/imagegen", "/api/images",
    "/api/img", "/api/job", "/api/metrics", "/api/mode", "/api/models", "/api/note",
    "/api/notes", "/api/notifications", "/api/outbox", "/api/prompt", "/api/resource",
    "/api/reviews", "/api/sessions", "/api/share", "/api/status", "/api/sync",
    "/api/task_usage", "/api/tasks", "/api/text", "/api/upload", "/api/whoami", "/api/witness",
)
# 这些路径的 query 只允许出现的参数名（其余白名单路径允许普通 query）
_E2E_QUERY_KEYS = {"/api/health": ("lite",)}


def _path_ok(p):
    """inner 路径闸门（2026-12-29 审计 API-05）：`/api/` 真实路由前缀白名单 + 严格 query。

    - 必须 `/api/` 开头；路径部分（`?` 之前）必须命中 `_E2E_PATH_PREFIXES` 之一；
    - 拒绝 `#`、`..`、反斜杠、控制字符/空格、`%2e/%2f/%5c/%00`、`//`、尾斜杠、空 query、多个 `?`；
    - `/api/health` 的 query 只允许 `lite`（`/api/health?x=1` → False；`/api/health?lite=1` → True）。
    """
    if not isinstance(p, str) or not p or len(p) > MAX_INNER_PATH:
        return False
    if not p.startswith("/api/"):
        return False
    if p.startswith("/e2e") or ".." in p or "\\" in p or "#" in p:
        return False
    if any(ord(c) < 0x20 or ord(c) == 0x7F or c == " " for c in p):
        return False
    low = p.lower()
    if "%2e" in low or "%2f" in low or "%5c" in low or "%00" in low:
        return False
    q = p.find("?")
    path_part = p if q < 0 else p[:q]
    query = "" if q < 0 else p[q + 1:]
    if "?" in query:
        return False
    if "//" in path_part or path_part.endswith("/"):
        return False
    # 路径部分必须命中真实路由前缀白名单
    if not any(path_part == root or path_part.startswith(root + "/")
               for root in _E2E_PATH_PREFIXES):
        return False
    if q >= 0:
        if not query:
            return False
        allowed = _E2E_QUERY_KEYS.get(path_part)
        if allowed is not None:
            for pair in query.split("&"):
                key = pair.split("=", 1)[0]
                if key not in allowed:
                    return False
    return True


def _safe_path(p):
    try:
        return str(p).split("?", 1)[0][:120]
    except Exception:
        return "?"


# ---------------------------------------------------------------- 状态文件

def state_dir():
    env = os.environ.get("WB_E2E_STATE_DIR")
    return Path(env) if env else (ROOT / "state")


def identity_path():
    return state_dir() / "e2e_identity.json"


def devices_path():
    return state_dir() / "e2e_devices.json"


def _write_json_atomic(path, obj, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = "%s.tmp.%d.%d" % (str(path), os.getpid(), threading.get_ident())
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        os.replace(tmp, path)
    finally:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except Exception:
            pass
    try:
        os.chmod(path, mode)
    except Exception:
        pass


def _harden_file(path):
    """尽量收紧文件 ACL：POSIX 0600；Windows 用 icacls 去掉继承、仅当前用户完全控制。

    只用于 e2e_identity.json（含私钥）。失败静默（不影响功能）。
    """
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass
    if os.name != "nt":
        return
    try:
        user = (os.environ.get("USERNAME") or "").strip()
        if not user:
            return
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", "%s:F" % user],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=15,
                       creationflags=0x08000000)   # CREATE_NO_WINDOW
    except Exception:
        pass


# ---------------------------------------------------------------- PC 身份

_IDENT_LOCK = threading.RLock()
_IDENT_CACHE = {"key": None, "data": None}


def get_identity():
    """加载（或首次生成）PC 长期 ECDH 身份。返回 {"priv","ecdh_pub","fp","created"}。

    绝不打印/返回私钥字节给调用方以外的任何地方；本模块不记录它。
    文件外部被替换时（mtime/size 变化）自动重读；损坏时重建（所有手机需重新 enroll）。
    """
    path = identity_path()
    with _IDENT_LOCK:
        try:
            st = path.stat()
            sig = (str(path), st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            sig = None
        except Exception:
            sig = None
        if sig is not None and _IDENT_CACHE["data"] is not None and _IDENT_CACHE["key"] == sig:
            return _IDENT_CACHE["data"]
        if sig is not None:
            try:
                d = json.loads(path.read_text(encoding="utf-8"))
                priv = serialization.load_der_private_key(
                    _b64d(d["ecdh_priv_pkcs8"]), password=None)
                if not (isinstance(priv, ec.EllipticCurvePrivateKey)
                        and isinstance(priv.curve, ec.SECP256R1)):
                    raise ValueError("not P-256")
                spki = priv.public_key().public_bytes(
                    serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
                data = {"priv": priv, "ecdh_pub": _b64e(spki), "fp": _fp(spki),
                        "created": int(d.get("created") or 0)}
                _IDENT_CACHE.update(key=sig, data=data)
                return data
            except Exception as e:
                _warn("身份文件不可用，重建：%r" % (type(e).__name__,))
        priv = ec.generate_private_key(ec.SECP256R1())
        spki = priv.public_key().public_bytes(
            serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        pkcs8 = priv.private_bytes(serialization.Encoding.DER,
                                   serialization.PrivateFormat.PKCS8,
                                   serialization.NoEncryption())
        now = int(time.time())
        obj = {"v": 1, "alg": ALG, "ecdh_priv_pkcs8": _b64e(pkcs8),
               "ecdh_pub": _b64e(spki), "created": now}
        _write_json_atomic(path, obj)
        _harden_file(path)
        data = {"priv": priv, "ecdh_pub": _b64e(spki), "fp": _fp(spki), "created": now}
        try:
            st = path.stat()
            _IDENT_CACHE.update(key=(str(path), st.st_mtime_ns, st.st_size), data=data)
        except Exception:
            _IDENT_CACHE.update(key=None, data=data)
        return data


def identity_status():
    """只读状态（不生成、不返回私钥）。"""
    path = identity_path()
    try:
        st = path.stat()
        d = json.loads(path.read_text(encoding="utf-8"))
        der = _b64d(d.get("ecdh_pub") or "")
        return {"exists": True, "fp": _fp(der), "created": int(d.get("created") or 0),
                "path": str(path), "bytes": st.st_size}
    except Exception:
        return {"exists": False, "fp": "", "created": 0, "path": str(path), "bytes": 0}


# ---------------------------------------------------------------- 设备注册表

_DEV_LOCK = threading.RLock()


def _load_devices_unlocked():
    p = devices_path()
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(d, dict) and isinstance(d.get("devices"), dict):
            d["v"] = 1
            return d
    except Exception:
        pass
    return {"v": 1, "devices": {}}


def _save_devices_unlocked(d):
    d["v"] = 1
    _write_json_atomic(devices_path(), d)


def load_devices():
    with _DEV_LOCK:
        return json.loads(json.dumps(_load_devices_unlocked()))


def get_device(dev):
    with _DEV_LOCK:
        r = _load_devices_unlocked()["devices"].get(dev)
        return dict(r) if isinstance(r, dict) else None


def upsert_device(dev, ecdh_pub, sign_pub, name=""):
    """enroll：写入/覆盖该 dev 的公钥；保留 created，last_seen 重置为 0 由 req 更新。"""
    now = time.time()
    with _DEV_LOCK:
        d = _load_devices_unlocked()
        devs = d["devices"]
        old = devs.get(dev) if isinstance(devs.get(dev), dict) else {}
        created = old.get("created") if old.get("created") else now
        rec = {"ecdh_pub": ecdh_pub, "sign_pub": sign_pub, "created": created,
               "last_seen": old.get("last_seen") or 0,
               "name": str(name or old.get("name") or "Android Workbench")[:80]}
        devs[dev] = rec
        _save_devices_unlocked(d)
        return dict(rec)


def remove_device(dev):
    with _DEV_LOCK:
        d = _load_devices_unlocked()
        if dev in d["devices"]:
            d["devices"].pop(dev, None)
            _save_devices_unlocked(d)
            return True
        return False


def touch_device(dev, now=None):
    """节流更新 last_seen（>30s 才落盘）。"""
    now = time.time() if now is None else now
    with _DEV_LOCK:
        d = _load_devices_unlocked()
        r = d["devices"].get(dev)
        if not isinstance(r, dict):
            return False
        try:
            if now - float(r.get("last_seen") or 0) < 30.0:
                return True
        except Exception:
            pass
        r["last_seen"] = now
        _save_devices_unlocked(d)
        return True


def key_fp(b64key):
    """展示用短指纹（sha256(SPKI DER)[:8] hex）；不是秘密。"""
    try:
        der = _b64d(b64key)
        return hashlib.sha256(der).digest()[:8].hex()
    except Exception:
        return ""


def list_devices_safe():
    """供 e2e_manage 展示：只给指纹，不给完整公钥/任何密钥。"""
    out = []
    for dev, r in (load_devices().get("devices") or {}).items():
        if not isinstance(r, dict):
            continue
        out.append({"device_id": dev, "name": r.get("name") or "",
                    "created": r.get("created") or 0, "last_seen": r.get("last_seen") or 0,
                    "ecdh_fp": key_fp(r.get("ecdh_pub") or ""),
                    "sign_fp": key_fp(r.get("sign_pub") or "")})
    out.sort(key=lambda x: x["device_id"])
    return out


def _device_auth_record(dev):
    """从 device_auth 状态文件读该设备记录（含 secret，仅在 enroll 时内存中使用）。"""
    try:
        p = Path(device_auth.state_path())
        d = json.loads(p.read_text(encoding="utf-8"))
        r = (d.get("devices") or {}).get(dev)
        return r if isinstance(r, dict) else None
    except Exception:
        return None


# ---------------------------------------------------------------- 信封校验与解密

def parse_and_decrypt(env, priv):
    """步骤 1+2：形状校验 → ECDH → HKDF → AES-GCM 解密 → inner JSON。

    失败抛 E2EError；成功返回包含 tran/shared/inner 的 dict。
    """
    if not isinstance(env, dict):
        raise E2EError("E_E2E_REQUEST", "信封必须是 JSON 对象", 400)
    v = env.get("v")
    if isinstance(v, bool) or v != PROTO_V:
        raise E2EError("E_E2E_REQUEST", "不支持的协议版本（v 必须为 1）", 400)
    if env.get("alg") != ALG:
        raise E2EError("E_E2E_REQUEST", "不支持的算法（alg 必须为 P256）", 400)
    op = env.get("op")
    if op not in ("req", "enroll"):
        raise E2EError("E_E2E_REQUEST", "op 必须为 req 或 enroll", 400)
    dev = env.get("dev")
    if not isinstance(dev, str) or not DEV_ID_RE.match(dev):
        raise E2EError("E_E2E_REQUEST", "dev 不合法", 400)
    ts = env.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, int) or ts < 0 or ts > 10 ** 11:
        raise E2EError("E_E2E_REQUEST", "ts 不合法（Unix 秒整数）", 400)
    nonce = env.get("nonce")
    if not isinstance(nonce, str) or not NONCE_RE.match(nonce):
        raise E2EError("E_E2E_REQUEST", "nonce 不合法（32 位 hex）", 400)
    salt = env.get("salt")
    epk = env.get("epk")
    sig = env.get("sig")
    ct = env.get("ct")
    for nm, val in (("salt", salt), ("epk", epk), ("sig", sig), ("ct", ct)):
        if not isinstance(val, str):
            raise E2EError("E_E2E_REQUEST", "字段 %s 缺失或类型错误" % nm, 400)
    if len(epk) > MAX_EPK_B64:
        raise E2EError("E_E2E_REQUEST", "epk 过长", 400)
    if len(sig) > MAX_SIG_B64:
        raise E2EError("E_E2E_REQUEST", "sig 过长", 400)
    try:
        peer = _load_p256_pub(epk)
    except Exception:
        raise E2EError("E_E2E_REQUEST", "epk 不是合法的 P-256 公钥", 400)
    try:
        salt_b = _b64d(salt)
    except Exception:
        raise E2EError("E_E2E_REQUEST", "salt 不是合法 base64", 400)
    if len(salt_b) != 16:
        raise E2EError("E_E2E_REQUEST", "salt 必须为 16 字节", 400)
    try:
        ct_b = _b64d(ct)
    except Exception:
        raise E2EError("E_E2E_REQUEST", "ct 不是合法 base64", 400)
    if len(ct_b) > MAX_CT:
        raise E2EError("E_E2E_TOO_LARGE", "ct 超过上限（%d 字节）" % MAX_CT, 413)
    if len(ct_b) < 16 + 2:
        raise E2EError("E_E2E_REQUEST", "ct 过短", 400)
    if op == "enroll" and sig != "":
        raise E2EError("E_E2E_REQUEST", "enroll 外层 sig 必须为空串", 400)
    if op == "req" and not sig:
        raise E2EError("E_E2E_SIG", "缺少设备签名", 401)
    tran = _tran(op, dev, epk, salt, ts, nonce)
    try:
        shared = priv.exchange(ec.ECDH(), peer)
        rk = _hkdf(shared, salt_b, "wb-e2e-v1|key|" + op)
        gcm_nonce = bytes.fromhex(nonce)[:12]
        pt = AESGCM(rk).decrypt(gcm_nonce, ct_b, tran.encode("utf-8"))
    except Exception:
        raise E2EError("E_E2E_DECRYPT", "信封解密失败", 401)
    try:
        inner = json.loads(pt.decode("utf-8"))
    except Exception:
        raise E2EError("E_E2E_DECRYPT", "inner 不是合法 JSON", 401)
    if not isinstance(inner, dict):
        raise E2EError("E_E2E_DECRYPT", "inner 必须是 JSON 对象", 401)
    return {"op": op, "dev": dev, "epk": epk, "salt": salt, "ts": ts, "nonce": nonce,
            "sig": sig, "tran": tran, "shared": shared, "inner": inner}


def _verify_sig(rec, tran, sig_b64):
    try:
        pub = _load_p256_pub(rec.get("sign_pub") or "")
        sig = _b64d(sig_b64)
        if len(sig) < 8 or len(sig) > 256:
            raise ValueError("bad sig len")
        pub.verify(sig, tran.encode("utf-8"), ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        raise E2EError("E_E2E_SIG", "设备签名校验失败", 401)
    except Exception:
        raise E2EError("E_E2E_SIG", "设备签名校验失败", 401)


def _enroll(ctx, dev, inner, info):
    ecdh_pub = inner.get("ecdh_pub")
    sign_pub = inner.get("sign_pub")
    mac = inner.get("hmac")
    for nm, val in (("ecdh_pub", ecdh_pub), ("sign_pub", sign_pub), ("hmac", mac)):
        if not isinstance(val, str) or not val or len(val) > 4096:
            raise E2EError("E_E2E_ENROLL", "enroll 内层字段 %s 缺失或不合法" % nm, 401)
    if inner.get("dev") != dev:
        raise E2EError("E_E2E_ENROLL", "enroll 内层 dev 与外层不一致", 401)
    its = inner.get("ts")
    if isinstance(its, bool) or not isinstance(its, int) or its != info["ts"]:
        raise E2EError("E_E2E_ENROLL", "enroll 内层 ts 与外层不一致", 401)
    if inner.get("nonce") != info["nonce"]:
        raise E2EError("E_E2E_ENROLL", "enroll 内层 nonce 与外层不一致", 401)
    for nm, val in (("ecdh_pub", ecdh_pub), ("sign_pub", sign_pub)):
        try:
            _load_p256_pub(val)
        except Exception:
            raise E2EError("E_E2E_ENROLL", "enroll 的 %s 不是合法 P-256 公钥" % nm, 401)
    rec = _device_auth_record(dev)
    if not rec or not rec.get("secret"):
        raise E2EError("E_E2E_UNPAIRED", "设备未在 device_auth 配对", 403)
    try:
        key = bytes.fromhex(str(rec["secret"]))
    except Exception:
        raise E2EError("E_E2E_UNPAIRED", "设备未在 device_auth 配对", 403)
    msg = ("wb-e2e-enroll-v1|%s|%s|%s|%d|%s"
           % (dev, ecdh_pub, sign_pub, info["ts"], info["nonce"])).encode("utf-8")
    want = hmac.new(key, msg, hashlib.sha256).hexdigest()
    got = mac.strip().lower()
    if len(got) != len(want) or not hmac.compare_digest(got, want):
        raise E2EError("E_E2E_ENROLL", "enroll HMAC 校验失败", 401)
    name = str(rec.get("name") or "")[:80]
    entry = upsert_device(dev, ecdh_pub, sign_pub, name)
    try:
        ctx.log("E2E enroll 成功 dev=%s name=%s" % (dev, name))
    except Exception:
        pass
    return entry


# ---------------------------------------------------------------- 每个 app 的上下文

class E2EContext:
    def __init__(self, log=None, cfg=None, token=None):
        self.log = log or (lambda m: None)
        self.cfg = cfg or {}
        self.token = token
        try:
            self.port = int((self.cfg.get("server") or {}).get("port") or 8210)
        except Exception:
            self.port = 8210
        self._session = None
        self._rate = {}
        self._rate_lock = threading.Lock()
        self._nonces = {}
        self._nonce_lock = threading.Lock()
        self.timeout = ClientTimeout(total=None, sock_connect=10, sock_read=None)

    # ---- 令牌（支持活令牌 callable：/api/auth/rotate 后仍有效）
    def get_token(self):
        t = self.token
        if callable(t):
            try:
                t = t()
            except Exception:
                t = None
        return str(t or "")

    # ---- 每 IP 每分钟限流（进程内、monotonic 窗口）
    def rate_ok(self, bucket, ip, cap):
        now = time.monotonic()
        win = int(now // 60)
        with self._rate_lock:
            if len(self._rate) > 4096:
                for k in list(self._rate.keys())[:1024]:
                    self._rate.pop(k, None)
            key = (bucket, ip)
            b = self._rate.get(key)
            if not isinstance(b, dict) or b.get("win") != win:
                b = {"win": win, "n": 0}
                self._rate[key] = b
            b["n"] += 1
            ok = b["n"] <= cap
            retry = max(1, 60 - int(now % 60))
            return ok, retry

    # ---- nonce 去重（per-device，TTL 600s；验证通过后才登记，防伪造包烧合法 nonce）
    def _nonce_key(self, dev, nonce):
        return dev + "|" + nonce.lower()

    def nonce_seen(self, dev, nonce, now):
        k = self._nonce_key(dev, nonce)
        with self._nonce_lock:
            if len(self._nonces) > 8192:
                for kk in [kk for kk, exp in self._nonces.items() if exp <= now]:
                    self._nonces.pop(kk, None)
                if len(self._nonces) > 16384:
                    for kk in list(self._nonces.keys())[:8192]:
                        self._nonces.pop(kk, None)
            exp = self._nonces.get(k)
            return bool(exp and exp > now)

    def nonce_record(self, dev, nonce, now):
        with self._nonce_lock:
            self._nonces[self._nonce_key(dev, nonce)] = now + NONCE_TTL_SEC

    # ---- 内部转发 session（惰性创建，复用连接；cookie 不入 jar）
    def session(self):
        s = self._session
        if s is None or s.closed:
            s = ClientSession(timeout=self.timeout,
                              connector=TCPConnector(limit=100, limit_per_host=0),
                              cookie_jar=DummyCookieJar(), auto_decompress=True)
            self._session = s
        return s

    async def close(self):
        s = self._session
        self._session = None
        if s is not None and not s.closed:
            try:
                await s.close()
            except Exception:
                pass

    # ---- 加密响应
    def encrypted_envelope(self, op, tran, shared, payload_bytes):
        salt2 = os.urandom(16)
        nonce2 = os.urandom(12)
        rk = _hkdf(shared, salt2, "wb-e2e-v1|key|resp|" + op)
        ct = AESGCM(rk).encrypt(nonce2, payload_bytes, (tran + "|resp").encode("utf-8"))
        return {"v": 1, "alg": ALG, "salt2": _b64e(salt2), "nonce2": _b64e(nonce2),
                "ct": _b64e(ct)}

    def encrypted_http_response(self, op, tran, shared, payload_bytes):
        return web.json_response(self.encrypted_envelope(op, tran, shared, payload_bytes),
                                 headers={"Cache-Control": "no-store"})

    def encrypted_json(self, op, tran, shared, st, obj, ctype="application/json; charset=utf-8"):
        """加密的“内层 JSON 响应”：明文 {"st","h","b"}（b = 内层响应体 b64）。"""
        raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        payload = {"st": int(st), "h": ({"Content-Type": ctype} if ctype else {}),
                   "b": _b64e(raw)}
        payload_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return self.encrypted_http_response(op, tran, shared, payload_bytes)

    # ---- inner 头白名单
    @staticmethod
    def _inner_headers(h):
        out = {}
        if not isinstance(h, dict):
            return out
        for k, v in h.items():
            if not isinstance(k, str) or not isinstance(v, str):
                continue
            canon = ALLOWED_INNER_HEADERS.get(k.strip().lower())
            if not canon:
                continue
            v = v.strip()
            if not v or len(v) > MAX_HEADER_VAL:
                continue
            if "\r" in v or "\n" in v or "\x00" in v:
                continue
            out[canon] = v
        return out

    # ---- 内部转发
    async def forward(self, request, op, tran, shared, inner, dev=None):
        try:
            m = inner.get("m")
            p = inner.get("p")
            h = inner.get("h")
            b = inner.get("b", "")
            if not isinstance(m, str) or m.strip().upper() not in ALLOWED_METHODS:
                raise E2EError("E_E2E_PATH", "inner 方法不允许", 400)
            m = m.strip().upper()
            if not _path_ok(p):
                raise E2EError("E_E2E_PATH", "inner 路径不合法", 400)
            if h is None:
                h = {}
            if not isinstance(h, dict):
                raise E2EError("E_E2E_INNER", "inner 请求头不合法", 400)
            if not isinstance(b, str):
                raise E2EError("E_E2E_INNER", "inner 请求体不合法（b 必须是 base64 字符串）", 400)
            if len(b) > MAX_ENVELOPE * 2:
                raise E2EError("E_E2E_INNER", "inner 请求体过大", 400)
            try:
                body = _b64d(b) if b else b""
            except Exception:
                raise E2EError("E_E2E_INNER", "inner 请求体 base64 不合法", 400)
        except E2EError as e:
            return self.encrypted_json(op, tran, shared, e.status,
                                       {"ok": False, "error": e.code, "message": e.message})
        headers = self._inner_headers(h)
        token = self.get_token()
        if token:
            headers["X-WB-Token"] = token
        # 2026-12-29：标注内层是经 E2E 进来的（仅 wb_e2e 内部转发会加；wb_pubproxy 会剥掉外部伪造的同名头）。
        # 只用于 /api/whoami 的权限展示；授权仍由外层 E2E 验签 + 本机 token 决定。
        if dev:
            headers["X-WB-E2E-Device"] = str(dev)
            headers["X-WB-E2E"] = "1"
        target = "http://127.0.0.1:%d%s" % (self.port, p)
        try:
            url = URL(target, encoded=True) if p.isascii() else URL(target)
        except Exception:
            return self.encrypted_json(op, tran, shared, 400,
                                       {"ok": False, "error": "E_E2E_PATH", "message": "inner 路径不合法"})
        data = body if body else (b"" if m in ("POST", "PUT", "PATCH") else None)
        try:
            async with self.session().request(m, url, data=data, headers=headers,
                                               allow_redirects=False,
                                               timeout=self.timeout) as up:
                ctype = up.headers.get("Content-Type") or ""
                if up.status == 200 and ctype.lower().startswith("text/event-stream"):
                    return await self._relay_stream(request, up, op, tran, shared)
                try:
                    raw = await up.read()
                except Exception as e:
                    self.log("E2E 上游读取失败 %s %s：%r" % (m, _safe_path(p), type(e).__name__))
                    return self.encrypted_json(op, tran, shared, 502,
                                               {"ok": False, "error": "E_E2E_UPSTREAM",
                                                "message": "上游响应读取失败"})
                out_h = {}
                for name in SAFE_RESP_HEADERS:
                    val = up.headers.get(name)
                    if val:
                        out_h[name] = val
                payload = json.dumps({"st": up.status, "h": out_h, "b": _b64e(raw)},
                                     ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                if up.status >= 500:
                    self.log("E2E 上游返回 %d %s %s" % (up.status, m, _safe_path(p)))
                return self.encrypted_http_response(op, tran, shared, payload)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.log("E2E 上游转发失败 %s %s：%r" % (m, _safe_path(p), type(e).__name__))
            return self.encrypted_json(op, tran, shared, 502,
                                       {"ok": False, "error": "E_E2E_UPSTREAM",
                                        "message": "上游转发失败"})

    async def _relay_stream(self, request, up, op, tran, shared):
        salt2 = os.urandom(16)
        prefix = os.urandom(8)
        rk = _hkdf(shared, salt2, "wb-e2e-v1|key|resp|" + op)
        resp = web.StreamResponse(status=200, headers={
            "Content-Type": "application/x-wb-e2e-stream",
            "X-WB-E2E-Salt": _b64e(salt2),
            "X-WB-E2E-Prefix": _b64e(prefix),
            "Cache-Control": "no-store",
        })
        await resp.prepare(request)
        aes = AESGCM(rk)
        aad_prefix = tran + "|stream|"
        counter = 0
        try:
            async for chunk in up.content.iter_any():
                if not chunk:
                    continue
                for i in range(0, len(chunk), FRAME_CHUNK):
                    piece = chunk[i:i + FRAME_CHUNK]
                    nonce = prefix + struct.pack(">I", counter)
                    ct = aes.encrypt(nonce, piece, (aad_prefix + str(counter)).encode("utf-8"))
                    await resp.write(struct.pack(">I", 12 + len(ct)) + nonce + ct)
                    counter += 1
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            pass                       # 客户端断开：上游随 async with 退出关闭
        except asyncio.CancelledError:
            raise
        except Exception as e:
            self.log("E2E 流式中断：%r" % (type(e).__name__,))
        try:
            await resp.write_eof()
        except Exception:
            pass
        return resp


# ---------------------------------------------------------------- handlers

def _err(code, message, status, extra=None):
    hdrs = {"Cache-Control": "no-store"}
    if extra:
        hdrs.update(extra)
    return web.json_response({"ok": False, "error": code, "message": message},
                             status=status, headers=hdrs)


async def handle_pub(request):
    ctx = request.app.get("wb_e2e")
    try:
        if ctx is None:
            raise RuntimeError("wb_e2e not registered")
        ok, retry = ctx.rate_ok("pub", _client_ip(request), RATE_PUB_PER_MIN)
        if not ok:
            return _err("E_E2E_RATE", "请求过于频繁，稍后再试", 429,
                        {"Retry-After": str(retry)})
        ident = get_identity()
        return web.json_response({"ok": True, "v": PROTO_V, "alg": ALG,
                                  "ecdh_pub": ident["ecdh_pub"], "fp": ident["fp"],
                                  "ts": int(time.time())},
                                 headers={"Cache-Control": "no-store"})
    except Exception as e:
        try:
            (ctx.log if ctx else _warn)("E2E /e2e/pub 失败：%r" % (type(e).__name__,))
        except Exception:
            pass
        return _err("E_E2E_INTERNAL", "服务端内部错误", 500)


async def handle_e2e(request):
    ctx = request.app.get("wb_e2e")
    if ctx is None:
        return _err("E_E2E_INTERNAL", "服务端内部错误", 500)
    info = None
    try:
        ok, retry = ctx.rate_ok("e2e", _client_ip(request), RATE_E2E_PER_MIN)
        if not ok:
            return _err("E_E2E_RATE", "请求过于频繁，稍后再试", 429,
                        {"Retry-After": str(retry)})
        if request.method != "POST":
            return _err("E_E2E_METHOD", "只支持 POST", 405)
        ctype = (request.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ctype != "application/json":
            return _err("E_E2E_REQUEST", "Content-Type 必须为 application/json", 400)
        cl = request.headers.get("Content-Length")
        if cl is not None:
            try:
                if int(cl) > MAX_ENVELOPE:
                    return _err("E_E2E_TOO_LARGE",
                                "信封超过上限（%d 字节）" % MAX_ENVELOPE, 413)
            except ValueError:
                pass
        try:
            raw = await request.read()
        except web.HTTPRequestEntityTooLarge:
            return _err("E_E2E_TOO_LARGE", "信封超过上限（%d 字节）" % MAX_ENVELOPE, 413)
        if len(raw) > MAX_ENVELOPE:
            return _err("E_E2E_TOO_LARGE", "信封超过上限（%d 字节）" % MAX_ENVELOPE, 413)
        try:
            env = json.loads(raw.decode("utf-8"))
        except Exception:
            return _err("E_E2E_REQUEST", "信封不是合法 JSON", 400)
        del raw
        ident = get_identity()
        info = parse_and_decrypt(env, ident["priv"])
        op, dev, tran, shared, inner = (info["op"], info["dev"], info["tran"],
                                        info["shared"], info["inner"])
        now = time.time()
        # 步骤 3：时间窗 + 重放检查（验证通过后才登记 nonce）
        if abs(now - info["ts"]) > CLOCK_SKEW_SEC:
            raise E2EError("E_E2E_TS", "信封时间戳超出允许窗口", 401)
        if ctx.nonce_seen(dev, info["nonce"], now):
            raise E2EError("E_E2E_REPLAY", "nonce 已使用（重放）", 401)
        if op == "enroll":
            _enroll(ctx, dev, inner, info)
            ctx.nonce_record(dev, info["nonce"], now)
            return ctx.encrypted_json(op, tran, shared, 200, {
                "ok": True, "enrolled": True, "v": 1, "dev": dev,
                "fp": ident["fp"], "ts": int(now)})
        # 步骤 4/5：注册表 + 验签
        rec = get_device(dev)
        if rec is None:
            raise E2EError("E_E2E_UNREGISTERED", "设备未注册（请先 enroll）", 401)
        _verify_sig(rec, tran, info["sig"])
        ctx.nonce_record(dev, info["nonce"], now)
        try:
            touch_device(dev, now)
        except Exception:
            pass
        return await ctx.forward(request, op, tran, shared, inner, dev=dev)
    except E2EError as e:
        # 2026-12-30 基准采集：E2E 拒绝以前完全不留痕（401 时钟错位 / 重放 / 未注册都看不见），
        # 手机端只表现为「点了没反应、又重发一次」。只补一行日志，不改返回、不改判定。
        try:
            ctx.log("E2E 拒绝 %s %s code=%s 方法=%s ip=%s dev=%s"
                    % (e.code, e.message, e.code, request.method,
                       _client_ip(request)[:20],
                       (info or {}).get("dev", "") if isinstance(info, dict) else ""))
        except Exception:
            pass
        return _err(e.code, e.message, e.status)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        try:
            ctx.log("E2E 处理异常：%r" % (type(e).__name__,))
        except Exception:
            pass
        if info is not None:
            try:
                return ctx.encrypted_json(info["op"], info["tran"], info["shared"], 500,
                                          {"ok": False, "error": "E_E2E_INTERNAL",
                                           "message": "服务端内部错误"})
            except Exception:
                pass
        return _err("E_E2E_INTERNAL", "服务端内部错误", 500)


# ---------------------------------------------------------------- 挂载

def register(app, log=None, cfg=None, token=None):
    """挂到 wb_api 的 app 上（必须在兜底路由之前调用）。返回 E2EContext。

    token: 字符串，或 callable（wb_api 传 lambda: TOKEN，令牌轮换后仍有效）。
    """
    ctx = E2EContext(log=log, cfg=cfg, token=token)
    app["wb_e2e"] = ctx
    app.router.add_get("/e2e/pub", handle_pub)
    app.router.add_post("/e2e", handle_e2e)

    async def _cleanup(_app):
        try:
            await ctx.close()
        except Exception:
            pass

    app.on_cleanup.append(_cleanup)
    try:
        get_identity()          # 契约：首次启动时生成（失败则首次 /e2e/pub 再试）
    except Exception as e:
        try:
            ctx.log("E2E 身份初始化失败：%r" % (type(e).__name__,))
        except Exception:
            pass
    return ctx
