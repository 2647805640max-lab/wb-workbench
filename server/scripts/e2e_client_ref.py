#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""E2E 参考客户端（PC 端 Python；纯 cryptography + 标准库，不含任何秘密）。

对应 docs/E2E-LINK-20261229.md §2 与项目根 wb_e2e.py（服务端）。可当库用：

    from e2e_client_ref import E2EClient
    # 公网入口：https://sub.example.com（首选）；https://backup.example.com（备用）。
    # 主域 https://example.com 的 /e2e、/e2e/pub 自 2026-12-29 闸门起被 CF WAF 全部 403
    # （普通业务路径不受影响），E2E 请走 gate / backup。
    c = E2EClient("https://sub.example.com", dev="dev-…", device_secret_hex="…")  # secret 只在内存
    c.pub()                       # GET /e2e/pub；TOFU pin 到 self.pin（首次）
    c.enroll()                    # 内层 HMAC 用 device secret；成功后身份公钥进注册表
    r = c.request("GET", "/api/status")
    r.status, r.headers, r.body   # 已解密的内层响应（body 为 bytes）
    r.json()
    with c.open_stream("GET", "/api/events?tag=ref") as s:
        for chunk in s.iter_chunks(max_bytes=8192):
            ...                        # 已解密的 SSE 原始字节

协议要点（与 wb_e2e.py 顶部 docstring 一致）：
  * 曲线 P-256；公钥 SPKI DER 的标准 base64；ECDH shared = 32B x 坐标。
  * req_key  = HKDF(shared, salt,  "wb-e2e-v1|key|"+op)
    resp_key = HKDF(shared, salt2, "wb-e2e-v1|key|resp|"+op)
  * tran = "wb-e2e-v1|"+op+"|"+dev+"|"+epk+"|"+salt+"|"+str(ts)+"|"+nonce
  * 请求 nonce：16 随机字节的 hex（32 字符）；AES-GCM nonce = 该 16B 的前 12 字节
    （服务端也接受 12B hex=24 字符；本客户端按契约 §2.3 发 32 字符）。
  * 缓冲响应：AAD = tran+"|resp"；明文 {"st","h","b"(b64)}。
  * 流式：响应头 X-WB-E2E-Salt(16B b64)/X-WB-E2E-Prefix(8B b64)；
    帧 = [4B BE L][12B nonce=prefix8||counter4(BE)][L-12B ct+tag]；
    AAD = tran+"|stream|"+str(counter)。无结束帧，HTTP EOF 结束。

安全：本模块不打印任何密钥/secret；异常信息里只有 HTTP 状态与 error code。
"""
import base64
import hashlib
import hmac
import http.client
import json
import os
import secrets
import ssl
import struct
import sys
import time
import urllib.parse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF


# ---------------------------------------------------------------- 编码 / 密码学原语

def b64e(b):
    return base64.b64encode(b).decode("ascii")


def b64d(s):
    if isinstance(s, bytes):
        s = s.decode("ascii")
    return base64.b64decode(s, validate=True)


def hkdf(shared, salt, info):
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=salt,
                info=info.encode("utf-8")).derive(shared)


def fp_of_spki(spki_der):
    """PC 指纹 = sha256(SPKI DER) 前 16 字节 hex。"""
    return hashlib.sha256(spki_der).digest()[:16].hex()


def pub_spki_b64(priv):
    return b64e(priv.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo))


def tran_of(op, dev, epk_b64, salt_b64, ts, nonce):
    return "wb-e2e-v1|%s|%s|%s|%s|%d|%s" % (op, dev, epk_b64, salt_b64, int(ts), nonce)


class E2EError(Exception):
    """HTTP 层错误（明文错误 JSON 或传输/解密失败）。不含秘密。"""

    def __init__(self, status, code, message, raw=b""):
        super().__init__("%s %s: %s" % (status, code, message))
        self.status = int(status)
        self.code = str(code)
        self.message = str(message)
        self.raw = raw


def _plain_error(status, data):
    try:
        j = json.loads(data.decode("utf-8"))
        return E2EError(status, j.get("error") or "", j.get("message") or "", raw=data[:1024])
    except Exception:
        return E2EError(status, "", "HTTP %d（非 JSON 错误）" % status, raw=data[:256])


# ---------------------------------------------------------------- 构造 / 打开信封

_UNSET = object()


def build_envelope(pc_ecdh_pub_b64, dev, op, inner_obj, sign_key=None, ts=None, nonce=None):
    """构造一个信封。返回 (env, ctx)。

    ctx 保存 tran/shared/op，用于解密对应响应（勿丢）。
    op="enroll" 时 sig=""；op="req" 时必须给 sign_key（设备长期 ECDSA 私钥）。
    """
    if op not in ("req", "enroll"):
        raise ValueError("op 必须是 req 或 enroll")
    pc_pub = (serialization.load_der_public_key(b64d(pc_ecdh_pub_b64))
              if isinstance(pc_ecdh_pub_b64, str) else pc_ecdh_pub_b64)
    eph = ec.generate_private_key(ec.SECP256R1())
    epk_b64 = pub_spki_b64(eph)
    salt_b = os.urandom(16)
    salt_b64 = b64e(salt_b)
    ts = int(time.time()) if ts is None else int(ts)
    nonce = secrets.token_hex(16) if nonce is None else nonce      # 32 hex = 16B
    tran = tran_of(op, dev, epk_b64, salt_b64, ts, nonce)
    shared = eph.exchange(ec.ECDH(), pc_pub)
    req_key = hkdf(shared, salt_b, "wb-e2e-v1|key|" + op)
    pt = json.dumps(inner_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    gcm_nonce = bytes.fromhex(nonce)[:12]
    ct = AESGCM(req_key).encrypt(gcm_nonce, pt, tran.encode("utf-8"))
    sig = ""
    if op == "req":
        if sign_key is None:
            raise ValueError("op=req 需要 sign_key")
        sig = b64e(sign_key.sign(tran.encode("utf-8"), ec.ECDSA(hashes.SHA256())))
    env = {"v": 1, "op": op, "dev": dev, "alg": "P256", "epk": epk_b64, "salt": salt_b64,
           "ts": ts, "nonce": nonce, "sig": sig, "ct": b64e(ct)}
    ctx = {"op": op, "dev": dev, "tran": tran, "shared": shared, "ts": ts, "nonce": nonce}
    return env, ctx


def open_buffered(data, ctx):
    """解密缓冲响应（HTTP 200 的 JSON 信封）。返回 {"st","h","b"(b64 字符串)}。"""
    try:
        env = json.loads(data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data)
        if not isinstance(env, dict) or env.get("v") != 1 or env.get("alg") != "P256":
            raise ValueError("bad response envelope")
        salt2 = b64d(env["salt2"])
        nonce2 = b64d(env["nonce2"])
        ct = b64d(env["ct"])
        if len(salt2) != 16 or len(nonce2) != 12:
            raise ValueError("bad salt2/nonce2")
        rk = hkdf(ctx["shared"], salt2, "wb-e2e-v1|key|resp|" + ctx["op"])
        pt = AESGCM(rk).decrypt(nonce2, ct, (ctx["tran"] + "|resp").encode("utf-8"))
        inner = json.loads(pt.decode("utf-8"))
        if not isinstance(inner, dict) or "st" not in inner:
            raise ValueError("bad inner response")
        return {"st": int(inner.get("st") or 0), "h": inner.get("h") or {},
                "b": inner.get("b") or ""}
    except Exception as e:
        raise E2EError(200, "E_CLIENT_DECRYPT", "响应解密失败：%s" % type(e).__name__)


class E2EResponse:
    """已解密的内层响应。.body 是原始 bytes；.json() 解析 JSON。"""

    def __init__(self, inner, raw_envelope=b"", http_headers=None):
        self.status = int(inner.get("st") or 0)
        self.headers = dict(inner.get("h") or {})
        self.body = b64d(inner.get("b") or "")
        self.inner = inner
        self.raw_envelope = raw_envelope
        self.http_headers = dict(http_headers or {})

    def json(self):
        return json.loads(self.body.decode("utf-8"))

    def text(self):
        return self.body.decode("utf-8", "replace")

    def __repr__(self):
        return "<E2EResponse st=%d len=%d>" % (self.status, len(self.body))


class StreamDecoder:
    """流式帧解码器：feed(密文字节) → [明文字节块]。"""

    MAX_FRAME = 12 + 1024 * 1024

    def __init__(self, ctx, salt_b64, prefix_b64):
        salt2 = b64d(salt_b64)
        prefix = b64d(prefix_b64)
        if len(salt2) != 16 or len(prefix) != 8:
            raise ValueError("bad X-WB-E2E-Salt/X-WB-E2E-Prefix")
        self.prefix = prefix
        self.tran = ctx["tran"]
        self.rk = hkdf(ctx["shared"], salt2, "wb-e2e-v1|key|resp|" + ctx["op"])
        self.aes = AESGCM(self.rk)
        self.counter = 0
        self.buf = bytearray()

    def feed(self, data):
        self.buf.extend(data)
        out = []
        while len(self.buf) >= 4:
            L = struct.unpack(">I", bytes(self.buf[:4]))[0]
            if L < 12 + 16 or L > self.MAX_FRAME:
                raise ValueError("bad frame length %d" % L)
            if len(self.buf) < 4 + L:
                break
            frame = bytes(self.buf[4:4 + L])
            del self.buf[:4 + L]
            nonce = frame[:12]
            ct = frame[12:]
            if nonce[:8] != self.prefix:
                raise ValueError("bad frame prefix")
            c = struct.unpack(">I", nonce[8:12])[0]
            if c != self.counter:
                raise ValueError("bad frame counter %d != %d" % (c, self.counter))
            aad = (self.tran + "|stream|" + str(c)).encode("utf-8")
            out.append(self.aes.decrypt(nonce, ct, aad))
            self.counter += 1
        return out


class E2EStream:
    """流式响应（已解密的明文块迭代）。用 with 或 close() 关闭底层连接。"""

    def __init__(self, conn, resp, decoder, http_headers):
        self._conn = conn
        self._resp = resp
        self.decoder = decoder
        self.http_headers = dict(http_headers or {})
        self._closed = False

    def iter_chunks(self, max_bytes=None):
        total = 0
        while True:
            if max_bytes is not None and total >= max_bytes:
                break
            try:
                data = self._resp.read1(8192)
            except Exception as e:
                self.close()
                raise E2EError(200, "E_CLIENT_STREAM", "读取流失败：%s" % type(e).__name__)
            if not data:
                self.close()
                break
            for pt in self.decoder.feed(data):
                if not pt:
                    continue
                if max_bytes is not None and total + len(pt) > max_bytes:
                    pt = pt[:max_bytes - total]
                total += len(pt)
                yield pt
                if max_bytes is not None and total >= max_bytes:
                    break

    def close(self):
        if self._closed:
            return
        self._closed = True
        try:
            self._resp.close()
        except Exception:
            pass
        try:
            self._conn.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


# ---------------------------------------------------------------- 客户端

class E2EClient:
    def __init__(self, base_url, dev, device_secret_hex=None, timeout=60.0,
                 ssl_context=None, pin=None):
        self.base = str(base_url).rstrip("/")
        u = urllib.parse.urlsplit(self.base)
        if u.scheme not in ("http", "https") or not u.hostname:
            raise ValueError("base_url 需为 http(s)://host[:port]")
        self.scheme = u.scheme
        self.host = u.hostname
        self.port = u.port or (443 if u.scheme == "https" else 80)
        self.base_path = (u.path or "").rstrip("/")
        self.dev = str(dev)
        self._secret_hex = device_secret_hex          # 只在 enroll 用；不打印
        self.timeout = float(timeout)
        self.ssl_context = ssl_context or ssl.create_default_context()
        self.pin = pin                                 # TOFU pin 的 fp（可选）
        self.pc_ecdh_pub_b64 = None
        self.pc_ecdh_pub = None
        self.pc_fp = None
        self.ecdh_priv = None
        self.sign_key = None
        self.ecdh_pub_b64 = None
        self.sign_pub_b64 = None
        self.enrolled = False

    # ---- 设备身份（长期 ECDH + ECDSA；首次 enroll 前生成）
    def identity(self):
        if self.ecdh_priv is None or self.sign_key is None:
            self.ecdh_priv = ec.generate_private_key(ec.SECP256R1())
            self.sign_key = ec.generate_private_key(ec.SECP256R1())
            self.ecdh_pub_b64 = pub_spki_b64(self.ecdh_priv)
            self.sign_pub_b64 = pub_spki_b64(self.sign_key)
        return self.ecdh_pub_b64, self.sign_pub_b64

    def rotate_identity(self):
        """换一套新身份（旧注册信息保留在服务端直到再次 enroll 覆盖）。"""
        self.ecdh_priv = None
        self.sign_key = None
        return self.identity()

    def snapshot_identity(self):
        return {"ecdh_priv": self.ecdh_priv, "sign_key": self.sign_key,
                "ecdh_pub_b64": self.ecdh_pub_b64, "sign_pub_b64": self.sign_pub_b64}

    def restore_identity(self, snap):
        self.ecdh_priv = snap.get("ecdh_priv")
        self.sign_key = snap.get("sign_key")
        self.ecdh_pub_b64 = snap.get("ecdh_pub_b64")
        self.sign_pub_b64 = snap.get("sign_pub_b64")

    # ---- 低层 HTTP
    def _connect(self, timeout=None):
        t = self.timeout if timeout is None else float(timeout)
        if self.scheme == "https":
            return http.client.HTTPSConnection(self.host, self.port, timeout=t,
                                               context=self.ssl_context)
        return http.client.HTTPConnection(self.host, self.port, timeout=t)

    def _path(self, path):
        return (self.base_path or "") + path

    def _http(self, method, path, body=None, headers=None, timeout=None):
        conn = self._connect(timeout)
        try:
            hdrs = {"User-Agent": "wb-e2e-ref/1", "Connection": "close", "Accept": "*/*"}
            if headers:
                hdrs.update(headers)
            conn.request(method, self._path(path), body=body, headers=hdrs)
            r = conn.getresponse()
            data = r.read()
            return r.status, {k.lower(): v for k, v in r.getheaders()}, data
        finally:
            conn.close()

    # ---- GET /e2e/pub（TOFU pin）
    def pub(self, force=False):
        if self.pc_ecdh_pub is not None and not force:
            return {"ok": True, "v": 1, "alg": "P256",
                    "ecdh_pub": self.pc_ecdh_pub_b64, "fp": self.pc_fp}
        status, hdrs, data = self._http("GET", "/e2e/pub")
        if status != 200:
            raise _plain_error(status, data)
        try:
            j = json.loads(data.decode("utf-8"))
            if not (isinstance(j, dict) and j.get("ok") is True and j.get("v") == 1
                    and j.get("alg") == "P256" and j.get("ecdh_pub")):
                raise ValueError("bad /e2e/pub payload")
            der = b64d(j["ecdh_pub"])
            calc = fp_of_spki(der)
            if calc != j.get("fp"):
                raise ValueError("fp 与 ecdh_pub 不匹配")
            pub = serialization.load_der_public_key(der)
            if not (isinstance(pub, ec.EllipticCurvePublicKey)
                    and isinstance(pub.curve, ec.SECP256R1)):
                raise ValueError("not P-256")
        except E2EError:
            raise
        except Exception as e:
            raise E2EError(status, "E_PUB", "非法 /e2e/pub 响应：%s" % type(e).__name__)
        if self.pin and self.pin != j["fp"]:
            raise E2EError(status, "E_PIN", "PC 指纹与已 pin 的不一致（可能的中间人）")
        self.pin = self.pin or j["fp"]
        self.pc_ecdh_pub_b64 = j["ecdh_pub"]
        self.pc_ecdh_pub = pub
        self.pc_fp = j["fp"]
        return j

    def _need_pc(self):
        if self.pc_ecdh_pub is None:
            self.pub()
        return self.pc_ecdh_pub_b64

    # ---- POST /e2e（原始字节）
    def post_raw(self, body_bytes, timeout=None):
        return self._http("POST", "/e2e", body=body_bytes,
                          headers={"Content-Type": "application/json"}, timeout=timeout)

    def post_envelope(self, env, timeout=None):
        body = json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return self.post_raw(body, timeout=timeout)

    # ---- enroll
    def build_enroll(self, ts=None, nonce=None, hmac_override=None, ecdh_pub=None,
                     sign_pub=None, dev=None):
        """构造 enroll 信封（ts/nonce 内外一致）。hmac_override 仅测试用。"""
        pc_pub_b64 = self._need_pc()
        dev = self.dev if dev is None else dev
        ecdh_pub_b64, sign_pub_b64 = self.identity()
        if ecdh_pub is not None or sign_pub is not None:
            ecdh_pub_b64 = ecdh_pub if ecdh_pub is not None else ecdh_pub_b64
            sign_pub_b64 = sign_pub if sign_pub is not None else sign_pub_b64
        if not self._secret_hex:
            raise ValueError("enroll 需要 device_secret_hex")
        ts = int(time.time()) if ts is None else int(ts)
        nonce = secrets.token_hex(16) if nonce is None else nonce
        msg = ("wb-e2e-enroll-v1|%s|%s|%s|%d|%s"
               % (dev, ecdh_pub_b64, sign_pub_b64, ts, nonce)).encode("utf-8")
        if hmac_override is None:
            mac = hmac.new(bytes.fromhex(self._secret_hex), msg, hashlib.sha256).hexdigest()
        else:
            mac = hmac_override
        inner = {"dev": dev, "ecdh_pub": ecdh_pub_b64, "sign_pub": sign_pub_b64,
                 "ts": ts, "nonce": nonce, "hmac": mac}
        return build_envelope(pc_pub_b64, dev, "enroll", inner, sign_key=None,
                              ts=ts, nonce=nonce)

    def enroll(self, timeout=None):
        env, ctx = self.build_enroll()
        status, hdrs, data = self.post_envelope(env, timeout=timeout)
        if status != 200:
            self.enrolled = False
            raise _plain_error(status, data)
        res = open_buffered(data, ctx)
        obj = None
        try:
            obj = json.loads(b64d(res.get("b") or "").decode("utf-8"))
        except Exception:
            obj = None
        if res.get("st") != 200 or not isinstance(obj, dict) or not obj.get("ok"):
            obj = obj if isinstance(obj, dict) else {}
            raise E2EError(res.get("st") or 502, obj.get("error") or "E_ENROLL",
                           obj.get("message") or "enroll 被拒绝")
        self.enrolled = True
        return obj

    # ---- req（缓冲）
    def build_request(self, method, path, headers=None, body=b"", ts=None, nonce=None,
                      sign_key=_UNSET):
        pc_pub_b64 = self._need_pc()
        self.identity()
        sk = self.sign_key if sign_key is _UNSET else sign_key
        inner = {"m": str(method).upper(), "p": path,
                 "h": dict(headers or {}), "b": b64e(body or b"")}
        return build_envelope(pc_pub_b64, self.dev, "req", inner, sign_key=sk,
                              ts=ts, nonce=nonce)

    def request(self, method, path, headers=None, body=b"", timeout=None, ts=None,
                nonce=None, sign_key=_UNSET):
        env, ctx = self.build_request(method, path, headers=headers, body=body,
                                      ts=ts, nonce=nonce, sign_key=sign_key)
        status, hdrs, data = self.post_envelope(env, timeout=timeout)
        if status != 200:
            raise _plain_error(status, data)
        res = open_buffered(data, ctx)
        return E2EResponse(res, raw_envelope=data, http_headers=hdrs)

    # ---- req（流式）
    def open_stream(self, method, path, headers=None, body=b"", timeout=None, ts=None,
                    nonce=None, sign_key=_UNSET):
        """发请求；若响应是流式则返回 E2EStream；若是缓冲（上游失败等）则抛 E2EError。"""
        env, ctx = self.build_request(method, path, headers=headers, body=body,
                                      ts=ts, nonce=nonce, sign_key=sign_key)
        t = self.timeout if timeout is None else float(timeout)
        conn = self._connect(t)
        try:
            payload = json.dumps(env, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            conn.request("POST", self._path("/e2e"), body=payload,
                         headers={"Content-Type": "application/json", "Connection": "close",
                                  "User-Agent": "wb-e2e-ref/1"})
            r = conn.getresponse()
            hdrs = {k.lower(): v for k, v in r.getheaders()}
            if r.status != 200:
                data = r.read()
                raise _plain_error(r.status, data)
            ctype = (hdrs.get("content-type") or "").lower()
            if ctype.startswith("application/x-wb-e2e-stream"):
                dec = StreamDecoder(ctx, hdrs.get("x-wb-e2e-salt") or "",
                                    hdrs.get("x-wb-e2e-prefix") or "")
                return E2EStream(conn, r, dec, hdrs)
            data = r.read()
            res = open_buffered(data, ctx)
            try:
                obj = json.loads(b64d(res.get("b") or "").decode("utf-8"))
            except Exception:
                obj = {}
            if not isinstance(obj, dict):
                obj = {}
            raise E2EError(res.get("st") or 502, obj.get("error") or "E_NOT_STREAM",
                           obj.get("message") or "服务端未返回流式响应")
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            raise


# ---------------------------------------------------------------- 小 CLI（只打印公开信息）

def _main(argv):
    # 用法: python e2e_client_ref.py pub <base_url>
    if len(argv) >= 3 and argv[1] == "pub":
        c = E2EClient(argv[2], dev="dev-pub-probe", timeout=20)
        j = c.pub()
        print(json.dumps({"ok": j.get("ok"), "v": j.get("v"), "alg": j.get("alg"),
                          "fp": j.get("fp")}, ensure_ascii=False))
        return 0
    print("用法: python scripts/e2e_client_ref.py pub <base_url>", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(_main(sys.argv))
