#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""E2E 网关服务端测试（2026-12-29）。跑在真实 wb_api 上（本机 + 公网 gate + 备用 backup）。

公网口径（2026-12-29 子域闸门上线后）：
  * 主域 https://example.com 的 /e2e、/e2e/pub 被 CF WAF 规则 #3 全部 403（CF HTML，到不了 wb_api）；
    普通业务路径（/api/health?lite=1、/status.json）仍 200。
  * 公网 E2E 入口 = https://sub.example.com（WAF 规则 #2 只放行 GET /e2e/pub、POST /e2e、OPTIONS）。
  * https://backup.example.com 备用，/e2e* 仍放行。
  * 本脚本所有 HTTPS 请求直连（http.client / urllib ProxyHandler({})），不受系统
    HTTPS_PROXY / HTTP_PROXY（本机桌面环境为 127.0.0.1:7890）影响。

覆盖：
  1) /e2e/pub：本机/公网/备用 200，fp 与本地身份一致，Cache-Control: no-store
  2) enroll：加密信封 → 解密 → 注册表出现测试设备（name 来自 device_auth）；重放拒绝
  3) req：GET /api/health、/api/status 缓冲响应解密后与直连一致；内部转发为本地 owner 语义
  4) POST：/api/upload/init（无效参数，无副作用）验证请求体/状态码传播
  5) SSE：GET /api/events 经 E2E 流式帧解密（5~8s 超时，读到首帧即停）
  6) 二进制：经 E2E 取一张真实图片，PNG/JPEG/WebP 魔数且 >1000 字节
  7) 篡改/负例：ct 改 1 字节、sig 改 1 字节、错签名密钥、过期/未来 ts、重放、未注册设备、
     未配对设备、错 HMAC、enroll 内外不一致、非法 inner 路径/方法、坏信封形状、超大信封；
     /e2e 与 /e2e/pub 每 IP 限流（合成 CF-Connecting-IP 独立分桶，不动本机/真实客户端桶）；
     所有响应不含 token / 私钥 / 设备 secret / 堆栈
  8) 公网 sub.example.com 与备用 backup.example.com：各做 pub + enroll + req；
     gate 上做 SSE 首帧时效（验证 CF 不缓冲）与 1MiB 请求体大包；
     main 域：GET /e2e/pub 与 POST /e2e → 403 CF HTML（非 wb_api JSON）；
     /api/health?lite=1、/status.json → 仍 200；gate 与 backup 的 /e2e/pub fp 一致且 == 本地
  9) e2e_manage.py status/devices/revoke：输出正常、revoke 立即生效且保留 device_auth
 10) 真实手机设备记录未被动过；测试设备清理后零残留（E2E 注册表 + device_auth）

临时设备用 device_auth.pair_device(..., allow_new_when_others=True) 创建，结束 revoke；
不打印任何 secret/token/私钥（脚本末尾断言 stdout 与明细里都不含它们）。

用法：python scripts\\test_e2e_server_20261229.py [--skip-public]
退出码：0 全部 PASS；1 有 FAIL。
"""
import argparse
import contextlib
import hashlib
import hmac
import http.client
import io
import json
import os
import secrets
import ssl
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ec as crypto_ec

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import device_auth          # noqa: E402
import wb_e2e               # noqa: E402
import e2e_client_ref as ec  # noqa: E402

LOCAL = "http://127.0.0.1:8210"
MAIN = "https://example.com"              # 主域：/e2e* 被 WAF #3 全部 403；普通业务路径仍 200
GATE = "https://sub.example.com"         # 公网 E2E 入口（WAF #2 只放行 /e2e、/e2e/pub、OPTIONS）
BACKUP = "https://backup.example.com"     # 备用入口（/e2e* 仍放行）
REAL_DEVICE = "dev-<DEVICE_ID>"

RESULTS = []
RUN_STATE = {"token": "", "sensitive": []}


def _direct_http(method, url, body=None, headers=None, timeout=30.0):
    """直连 HTTP(S)，显式忽略 HTTP_PROXY/HTTPS_PROXY：urllib + ProxyHandler({})。

    返回 (status, headers_lower_dict, body_bytes)；HTTP 4xx/5xx 也正常返回。
    """
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    h = {"User-Agent": "wb-e2e-test/1"}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=body, headers=h, method=method)
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def _is_cf_html_403(status, headers, body):
    """CF WAF 拒绝页：403 + text/html + server: cloudflare + CF 标记；不是 wb_api JSON。"""
    ct = (headers.get("content-type") or "").lower()
    server = (headers.get("server") or "").lower()
    text = body.decode("utf-8", "replace").lower()
    markers = ("attention required", "cf-error-details", "sorry, you have been blocked",
               "you have been blocked", "cloudflare")
    return (status == 403 and "text/html" in ct and "cloudflare" in server
            and any(m in text for m in markers))


def check(ok, name, detail=""):
    ok = bool(ok)
    RESULTS.append((ok, str(name), "" if detail is None else str(detail)))
    return ok


def _da_record(dev):
    try:
        p = Path(device_auth.state_path())
        d = json.loads(p.read_text(encoding="utf-8"))
        r = (d.get("devices") or {}).get(dev)
        return dict(r) if isinstance(r, dict) else None
    except Exception:
        return None


def _json_or_none(data):
    try:
        j = json.loads(data.decode("utf-8") if isinstance(data, (bytes, bytearray)) else data)
        return j if isinstance(j, dict) else None
    except Exception:
        return None


def _err_of(data):
    j = _json_or_none(data)
    return (j or {}).get("error") if isinstance(j, dict) else None


def run(skip_public=False):
    # ---------------- 准备：token / 身份 / 敏感串表（只在内存里，绝不打印）
    cfg = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
    token = str((cfg.get("auth") or {}).get("token") or "")
    ident = wb_e2e.get_identity()
    ident_fp = ident["fp"]
    ident_pub = ident["ecdh_pub"]
    try:
        idfile = json.loads(wb_e2e.identity_path().read_text(encoding="utf-8"))
        priv_b64 = str(idfile.get("ecdh_priv_pkcs8") or "")
    except Exception:
        priv_b64 = ""
    sensitive = []

    def add_secret(s):
        if s:
            sensitive.append(str(s))

    add_secret(token)
    add_secret(priv_b64)
    RUN_STATE["token"] = token
    RUN_STATE["sensitive"] = sensitive
    captured = []          # 所有原始响应体（用于泄漏扫描）

    def cap(data):
        try:
            captured.append(data.decode("utf-8", "replace")
                            if isinstance(data, (bytes, bytearray)) else str(data))
        except Exception:
            pass

    real_da_before = _da_record(REAL_DEVICE)
    real_reg_before = wb_e2e.get_device(REAL_DEVICE)

    # ---------------- 临时测试设备（device_auth 配对；allow_new_when_others=True）
    tid = "dev-e2e-test-" + secrets.token_hex(4)
    rec, err = device_auth.pair_device(tid, "E2E Test " + tid[-4:], allow_new_when_others=True)
    if not rec:
        raise RuntimeError("pair_device 失败: %s" % err)
    secret_hex = rec["secret"]
    add_secret(secret_hex)
    ours = [tid]
    extra_secrets = []

    def new_dev(tag):
        d = "dev-e2e-%s-%s" % (tag, secrets.token_hex(4))
        r, e = device_auth.pair_device(d, "E2E " + tag, allow_new_when_others=True)
        if not r:
            raise RuntimeError("pair_device 失败: %s" % e)
        add_secret(r["secret"])
        extra_secrets.append(r["secret"])
        ours.append(d)
        return d, r["secret"]

    def direct_get(path):
        conn = http.client.HTTPConnection("127.0.0.1", 8210, timeout=40)
        try:
            conn.request("GET", path, headers={"X-WB-Token": token})
            r = conn.getresponse()
            data = r.read()
            return r.status, data
        finally:
            conn.close()

    def direct_post(path, body, headers):
        conn = http.client.HTTPConnection("127.0.0.1", 8210, timeout=40)
        try:
            h = {"X-WB-Token": token}
            h.update(headers or {})
            conn.request("POST", path, body=body, headers=h)
            r = conn.getresponse()
            data = r.read()
            return r.status, data
        finally:
            conn.close()

    try:
        # ================= 1) /e2e/pub =================
        c = ec.E2EClient(LOCAL, tid, secret_hex, timeout=40)
        j = c.pub()
        check(j.get("ok") is True and j.get("v") == 1 and j.get("alg") == "P256",
              "1a /e2e/pub 本机 200 且 ok/v/alg 合法")
        check(j.get("fp") == ident_fp, "1b 本机 fp == 本地身份指纹", str(j.get("fp")))
        check(ec.fp_of_spki(ec.b64d(j["ecdh_pub"])) == j["fp"],
              "1c fp = sha256(SPKI DER)[:16] 的 hex")
        check(j.get("ecdh_pub") == ident_pub, "1d ecdh_pub 与 state/e2e_identity.json 一致")
        try:
            check(abs(float(j.get("ts") or 0) - time.time()) < 120, "1e pub.ts 为当前时间（±120s）")
        except Exception:
            check(False, "1e pub.ts 为当前时间（±120s）")
        st, hd, data = c._http("GET", "/e2e/pub")
        check(st == 200 and hd.get("cache-control") == "no-store",
              "1f /e2e/pub Cache-Control: no-store", str(hd.get("cache-control")))
        check((hd.get("access-control-allow-origin") or "") == "*",
              "1g /e2e/pub 带 CORS（既有 cors 中间件）", str(hd.get("access-control-allow-origin")))
        check(token.encode() not in data and ident_fp.encode() in data,
              "1h /e2e/pub 不含 token（公开信息只有公钥/指纹）")

        # ================= 2) enroll =================
        env, ctx = c.build_enroll()
        st, hd, data = c.post_envelope(env)
        cap(data)
        check(st == 200 and (hd.get("content-type") or "").startswith("application/json"),
              "2a enroll HTTP 200（加密信封）", "st=%s ct=%s" % (st, hd.get("content-type")))
        check(hd.get("cache-control") == "no-store", "2b enroll 响应 Cache-Control: no-store")
        check(b"enrolled" not in data and tid.encode() not in data and token.encode() not in data,
              "2c enroll 原始信封不含明文 dev/ok/token")
        res = ec.open_buffered(data, ctx)
        obj = None
        try:
            obj = json.loads(ec.b64d(res.get("b") or "").decode("utf-8"))
        except Exception:
            obj = None
        check(res.get("st") == 200 and isinstance(obj, dict) and obj.get("ok") is True
              and obj.get("enrolled") is True and obj.get("dev") == tid,
              "2d enroll 响应可解密且 ok/enrolled/dev 正确")
        reg = wb_e2e.get_device(tid)
        check(reg is not None and reg.get("sign_pub") == c.sign_pub_b64
              and reg.get("ecdh_pub") == c.ecdh_pub_b64,
              "2e 注册表出现测试设备且 sign_pub/ecdh_pub 与客户端一致")
        check(reg is not None and reg.get("name") == "E2E Test " + tid[-4:],
              "2f 注册表 name 来自 device_auth", (reg or {}).get("name"))
        check(bool(reg and reg.get("created")) and "last_seen" in (reg or {}),
              "2g 注册表含 created/last_seen")
        # 重放（同一 nonce / 同一密文）
        st2, hd2, d2 = c.post_envelope(env)
        cap(d2)
        check(st2 == 401 and _err_of(d2) == "E_E2E_REPLAY",
              "2h 重放同 nonce enroll → 401 E_E2E_REPLAY", "st=%s err=%s" % (st2, _err_of(d2)))
        check(hd2.get("cache-control") == "no-store", "2i 明文错误也带 Cache-Control: no-store")
        j2 = _json_or_none(d2) or {}
        check(set(j2.keys()) == {"ok", "error", "message"},
              "2j 明文错误只有 ok/error/message（无细节/堆栈）", ",".join(sorted(j2.keys())))

        # ================= 3) req 缓冲（GET） =================
        r = c.request("GET", "/api/health")
        jh = r.json()
        check(r.status == 200 and jh.get("ok") is True and jh.get("service") == "wb_api",
              "3a GET /api/health 经 E2E → 解密 200 ok")
        ds, dbody = direct_get("/api/health")
        dh = _json_or_none(dbody) or {}
        check(ds == 200 and all(jh.get(k) == dh.get(k) for k in ("ok", "service", "version")),
              "3b /api/health 与直连一致（ok/service/version）")
        check((r.headers.get("Content-Type") or "").startswith("application/json"),
              "3c 内层 Content-Type 回传", str(r.headers.get("Content-Type")))
        check(r.http_headers.get("cache-control") == "no-store",
              "3d E2E 响应 Cache-Control: no-store")
        check(token.encode() not in r.raw_envelope and b"/api/" not in r.raw_envelope
              and b"wb_api" not in r.raw_envelope,
              "3e 响应密文不含明文路径/token/wb_api")
        r2 = c.request("GET", "/api/status")
        js = r2.json() if r2.body else {}
        check(r2.status == 200 and js.get("ok") is True and js.get("service") == "wb_api"
              and isinstance(js.get("runtime"), dict),
              "3f GET /api/status 经 E2E 解密 200 且含 runtime")
        reg2 = wb_e2e.get_device(tid)
        check(bool(reg2 and float(reg2.get("last_seen") or 0) > 0),
              "3g req 后测试设备 last_seen 已更新")
        rds = c.request("GET", "/api/device/status")
        jds = rds.json() if rds.body else {}
        check(rds.status == 200 and jds.get("public_request") is False,
              "3h 内部转发为本地 owner 语义（public_request=false，未带 X-WB-Origin）",
              str(jds.get("public_request")))
        # 预构造并重放 req
        env_q, ctx_q = c.build_request("GET", "/api/health")
        stq, hdq, dq = c.post_envelope(env_q)
        cap(dq)
        rq = None
        try:
            rq = ec.E2EResponse(ec.open_buffered(dq, ctx_q), raw_envelope=dq)
        except Exception:
            rq = None
        check(stq == 200 and rq is not None and rq.status == 200,
              "3i 预构造 req 信封 → 解密 200")
        stq2, hdq2, dq2 = c.post_envelope(env_q)
        cap(dq2)
        check(stq2 == 401 and _err_of(dq2) == "E_E2E_REPLAY",
              "3j 重放同 nonce req → 401 E_E2E_REPLAY", "st=%s err=%s" % (stq2, _err_of(dq2)))

        # ================= 4) POST（无副作用） =================
        body_zero = b'{"size":0}'
        rp = c.request("POST", "/api/upload/init",
                       headers={"Content-Type": "application/json"}, body=body_zero)
        jp = rp.json() if rp.body else {}
        check(rp.status == 400 and jp.get("error") == "E_SIZE",
              "4a POST /api/upload/init（size=0）经 E2E → st=400 E_SIZE 传播",
              "st=%s err=%s" % (rp.status, jp.get("error")))
        dsp, dbodyp = direct_post("/api/upload/init", body_zero, {"Content-Type": "application/json"})
        djp = _json_or_none(dbodyp) or {}
        check(dsp == rp.status and djp.get("error") == jp.get("error"),
              "4b POST 结果与直连一致（400 E_SIZE）")
        r404 = c.request("POST", "/api/e2e-selftest-nope",
                         headers={"Content-Type": "application/json"}, body=b'{"x":1}')
        check(r404.status == 404, "4c POST 不存在路径 → 加密响应 st=404 传播", str(r404.status))
        big_size = 30 * 1024 * 1024 + 1     # > UPLOAD_MAX，上游在创建任何东西之前就 413
        rbig = c.request("POST", "/api/upload/init",
                         headers={"Content-Type": "application/json",
                                  "Idempotency-Key": "e2e-selftest"},
                         body=json.dumps({"name": "e2e-selftest.bin", "size": big_size}).encode("utf-8"))
        jbg = rbig.json() if rbig.body else {}
        check(rbig.status == 413 and jbg.get("error") == "E_TOO_BIG",
              "4d POST 请求体经 E2E 正确到达上游（size>UPLOAD_MAX → 413 E_TOO_BIG）",
              "st=%s err=%s" % (rbig.status, jbg.get("error")))
        check(rbig.raw_envelope is not None and b"/api/" not in rbig.raw_envelope,
              "4e POST 响应密文不含明文路径")

        # ================= 5) SSE 流式 =================
        got = b""
        stream_err = ""
        try:
            with c.open_stream("GET", "/api/events?tag=e2e-test-" + tid[-4:], timeout=5) as s:
                check((s.http_headers.get("content-type") or "") == "application/x-wb-e2e-stream",
                      "5a 流式响应 Content-Type: application/x-wb-e2e-stream",
                      str(s.http_headers.get("content-type")))
                check(bool(s.http_headers.get("x-wb-e2e-salt"))
                      and bool(s.http_headers.get("x-wb-e2e-prefix")),
                      "5b 流式响应带 X-WB-E2E-Salt / X-WB-E2E-Prefix")
                check(s.http_headers.get("cache-control") == "no-store",
                      "5c 流式响应 Cache-Control: no-store")
                t0 = time.time()
                for chunk in s.iter_chunks(max_bytes=131072):
                    got += chunk
                    if b"\n\n" in got:
                        break
                dt = time.time() - t0
                check(len(got) > 0 and b"data: " in got,
                      "5d 读到并解密首帧（data: 事件，%.2fs）" % dt, "bytes=%d" % len(got))
        except Exception as e:
            stream_err = "%s %s" % (type(e).__name__, str(e)[:120])
            check(False, "5a-5d SSE 经 E2E 流式解密", stream_err)
        if got:
            obj_s = None
            try:
                first = got.split(b"data: ", 1)[1].split(b"\n", 1)[0]
                obj_s = json.loads(first.decode("utf-8"))
            except Exception:
                obj_s = None
            check(isinstance(obj_s, dict) and obj_s.get("type") == "state",
                  "5e 首帧为合法 SSE JSON（type=state）",
                  str((obj_s or {}).get("type")) if isinstance(obj_s, dict) else "parse-fail")
        else:
            check(False, "5e 首帧为合法 SSE JSON（type=state）", "no data")

        # ================= 6) 二进制（真实图片） =================
        jid = None
        try:
            ri = c.request("GET", "/api/images?limit=10")
            ji = ri.json() if ri.body else {}
            cands = []
            if ri.status == 200 and isinstance(ji.get("items"), list):
                for it in ji["items"]:
                    if isinstance(it, dict) and (it.get("has_image") or it.get("image_url")):
                        cands.append(str(it.get("id") or ""))
            cands.append("5785a45f9236")
            try:
                for p in sorted((ROOT / "state" / "images").glob("*.png"))[:8]:
                    cands.append(p.stem)
            except Exception:
                pass
            rb = None
            for cand in [x for x in cands if x]:
                try:
                    rr = c.request("GET", "/api/job/%s/image" % cand)
                except ec.E2EError:
                    continue
                if rr.status == 200 and len(rr.body) > 1000:
                    jid, rb = cand, rr
                    break
            if rb is None:
                check(False, "6a/6b 经 E2E 取真实图片",
                      "未找到可用图（/api/images 与本地 state/images 候选均失败）")
            else:
                b = rb.body
                magic = (b[:8] == b"\x89PNG\r\n\x1a\n" or b[:3] == b"\xff\xd8\xff"
                         or (b[:4] == b"RIFF" and b[8:12] == b"WEBP"))
                check(rb.status == 200 and len(b) > 1000 and magic,
                      "6a 经 E2E 取图：200、>1000 字节、PNG/JPEG/WebP 魔数",
                      "jid=%s len=%d magic=%s" % (jid, len(b), magic))
                check((rb.headers.get("Content-Type") or "").startswith("image/"),
                      "6b 二进制响应内层 Content-Type 为 image/*",
                      str(rb.headers.get("Content-Type")))
                check(token.encode() not in rb.raw_envelope and b"\x89PNG" not in rb.raw_envelope,
                      "6c 图片响应密文不含原始 PNG 字节/token")
        except ec.E2EError as e:
            check(False, "6a/6b 经 E2E 取真实图片", "%s %s" % (e.status, e.code))
        except Exception as e:
            check(False, "6a/6b 经 E2E 取真实图片", type(e).__name__)

        # ================= 7) 篡改 / 负例 =================
        def post_raw(body, ctype="application/json"):
            st_, hd_, data_ = c._http("POST", "/e2e", body=body,
                                      headers={"Content-Type": ctype}, timeout=40)
            cap(data_)
            return st_, hd_, data_

        def expect_plain(st_, data_, want_st, want_code, name):
            jj = _json_or_none(data_) or {}
            ok = (st_ == want_st and jj.get("ok") is False and jj.get("error") == want_code)
            check(ok, name, "got st=%s err=%s" % (st_, jj.get("error") if jj else "non-json"))

        def post_env_obj(obj, ctype="application/json"):
            raw = obj if isinstance(obj, (bytes, bytearray)) else json.dumps(
                obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            return post_raw(raw, ctype)

        # 7a ct 篡改 1 字节（最后 1 字节，落在 tag 上）
        env, _ = c.build_request("GET", "/api/health")
        bad = dict(env)
        ctb = bytearray(ec.b64d(env["ct"]))
        ctb[-1] ^= 0x01
        bad["ct"] = ec.b64e(bytes(ctb))
        st_, hd_, data_ = c.post_envelope(bad)
        cap(data_)
        expect_plain(st_, data_, 401, "E_E2E_DECRYPT", "7a 改 ct 一字节 → 401 E_E2E_DECRYPT")

        # 7b ct 中段篡改 1 字节（落在密文体上）
        env, _ = c.build_request("GET", "/api/health")
        bad = dict(env)
        ctb = bytearray(ec.b64d(env["ct"]))
        ctb[len(ctb) // 2] ^= 0x80
        bad["ct"] = ec.b64e(bytes(ctb))
        st_, hd_, data_ = c.post_envelope(bad)
        cap(data_)
        expect_plain(st_, data_, 401, "E_E2E_DECRYPT", "7b 改 ct 密文体 1 字节 → 401 E_E2E_DECRYPT")

        # 7c sig 改 1 字节
        env, _ = c.build_request("GET", "/api/health")
        bad = dict(env)
        sb = bytearray(ec.b64d(env["sig"]))
        sb[-1] ^= 0x01
        bad["sig"] = ec.b64e(bytes(sb))
        st_, hd_, data_ = c.post_envelope(bad)
        cap(data_)
        expect_plain(st_, data_, 401, "E_E2E_SIG", "7c 改 sig 一字节 → 401 E_E2E_SIG")

        # 7d 用别的 ECDSA 密钥签名（错设备/错签名者）
        wrong_key = crypto_ec.generate_private_key(crypto_ec.SECP256R1())
        env, _ = c.build_request("GET", "/api/health", sign_key=wrong_key)
        st_, hd_, data_ = c.post_envelope(env)
        cap(data_)
        expect_plain(st_, data_, 401, "E_E2E_SIG", "7d 错签名密钥 → 401 E_E2E_SIG")

        # 7e 过期 ts / 未来 ts
        env, _ = c.build_request("GET", "/api/health", ts=int(time.time()) - 1000)
        st_, hd_, data_ = c.post_envelope(env)
        cap(data_)
        expect_plain(st_, data_, 401, "E_E2E_TS", "7e 过期 ts（now-1000s）→ 401 E_E2E_TS")
        env, _ = c.build_request("GET", "/api/health", ts=int(time.time()) + 1000)
        st_, hd_, data_ = c.post_envelope(env)
        cap(data_)
        expect_plain(st_, data_, 401, "E_E2E_TS", "7f 未来 ts（now+1000s）→ 401 E_E2E_TS")

        # 7g 未注册设备（格式合法、不在 e2e 注册表）
        c_unreg = ec.E2EClient(LOCAL, "dev-e2e-unreg-" + secrets.token_hex(4), None, timeout=40)
        c_unreg.pub()
        env_u, _ = c_unreg.build_request("GET", "/api/health")
        st_, hd_, data_ = c_unreg.post_envelope(env_u)
        cap(data_)
        expect_plain(st_, data_, 401, "E_E2E_UNREGISTERED",
                     "7g 未注册设备 req → 401 E_E2E_UNREGISTERED")

        # 7h 未配对设备 enroll（不在 device_auth）
        c_unp = ec.E2EClient(LOCAL, "dev-e2e-unpaired-" + secrets.token_hex(4),
                             secrets.token_hex(32), timeout=40)
        c_unp.pub()
        env_up, _ = c_unp.build_enroll()
        st_, hd_, data_ = c_unp.post_envelope(env_up)
        cap(data_)
        expect_plain(st_, data_, 403, "E_E2E_UNPAIRED",
                     "7h 未在 device_auth 配对的设备 enroll → 403 E_E2E_UNPAIRED")

        # 7i 已配对但 HMAC 错（错 secret）→ 401 E_E2E_ENROLL，且不写入注册表；之后正确 secret 可 enroll
        d_bad, sec_bad = new_dev("badhmac")
        c_wrong = ec.E2EClient(LOCAL, d_bad, secrets.token_hex(32), timeout=40)
        c_wrong.pub()
        env_b, _ = c_wrong.build_enroll()
        st_, hd_, data_ = c_wrong.post_envelope(env_b)
        cap(data_)
        expect_plain(st_, data_, 401, "E_E2E_ENROLL", "7i 错 HMAC enroll → 401 E_E2E_ENROLL")
        check(wb_e2e.get_device(d_bad) is None, "7j 错 HMAC 不写入 E2E 注册表")
        c_badok = ec.E2EClient(LOCAL, d_bad, sec_bad, timeout=40)
        c_badok.pub()
        try:
            o_ok = c_badok.enroll()
            check(o_ok.get("ok") is True and wb_e2e.get_device(d_bad) is not None,
                  "7k 同设备正确 secret 可正常 enroll（失败尝试未烧 nonce/未污染）")
        except ec.E2EError as e:
            check(False, "7k 同设备正确 secret 可正常 enroll", "%s %s" % (e.status, e.code))

        # 7l enroll 内层 nonce 与外层不一致（但 HMAC 对）→ 401 E_E2E_ENROLL
        try:
            ecdh_b64, sign_b64 = c_unp.identity()
            ts_m = int(time.time())
            n_in = secrets.token_hex(16)
            n_out = secrets.token_hex(16)
            msg = ("wb-e2e-enroll-v1|%s|%s|%s|%d|%s"
                   % (tid, ecdh_b64, sign_b64, ts_m, n_in)).encode("utf-8")
            mac_m = hmac.new(bytes.fromhex(secret_hex), msg, hashlib.sha256).hexdigest()
            inner_m = {"dev": tid, "ecdh_pub": ecdh_b64, "sign_pub": sign_b64,
                       "ts": ts_m, "nonce": n_in, "hmac": mac_m}
            env_m, _ = ec.build_envelope(c.pc_ecdh_pub_b64, tid, "enroll", inner_m,
                                         ts=ts_m, nonce=n_out)
            st_, hd_, data_ = c.post_envelope(env_m)
            cap(data_)
            expect_plain(st_, data_, 401, "E_E2E_ENROLL",
                         "7l enroll 内外 nonce 不一致 → 401 E_E2E_ENROLL")
        except Exception as e:
            check(False, "7l enroll 内外 nonce 不一致 → 401 E_E2E_ENROLL", type(e).__name__)
        # 7l 失败后 tid 原注册仍在
        check(wb_e2e.get_device(tid) is not None, "7m 失败 enroll 不影响已注册设备")

        # 7n 非法 inner 路径/方法：合法信封、加密错误响应 st=400 E_E2E_PATH
        bad_paths = [
            ("/e2e", "/e2e 绝对路径"),
            ("/e2e/pub", "/e2e/pub 绝对路径"),
            ("/api/../e2e", "含 .. 穿越到 /e2e"),
            ("/api/../api/auth/rotate", "含 .. 穿越到 /api/auth/rotate"),
            ("/api/status/../e2e/pub", "中段 .."),
            ("//evil.example/api/x", "协议相对 URL //host"),
            ("http://evil.example/api/status", "绝对 URL http://"),
            ("https://evil.example/api/status", "绝对 URL https://"),
            ("/api/%2e%2e/e2e", "编码穿越 %2e%2e"),
            ("/api/%2E%2E%2Fe2e", "编码穿越大写"),
            ("/api//x", "双斜杠"),
            ("/api/status#frag", "带 # 片段"),
            ("/other", "非 /api/ 前缀"),
            ("/api", "仅 /api"),
            ("/api/status\r\nX: y", "含 CRLF"),
        ]
        for p, label in bad_paths:
            try:
                rr = c.request("GET", p)
                jj = rr.json() if rr.body else {}
                check(rr.status == 400 and jj.get("error") == "E_E2E_PATH",
                      "7n 非法 inner 路径被拒（加密）: %s" % label,
                      "st=%s err=%s" % (rr.status, jj.get("error")))
            except ec.E2EError as e:
                check(False, "7n 非法 inner 路径被拒（加密）: %s" % label,
                      "%s %s" % (e.status, e.code))
        for mth in ("TRACE", "CONNECT"):
            try:
                rr = c.request(mth, "/api/health")
                jj = rr.json() if rr.body else {}
                check(rr.status == 400 and jj.get("error") == "E_E2E_PATH",
                      "7o 非法 inner 方法被拒（加密）: %s" % mth,
                      "st=%s err=%s" % (rr.status, jj.get("error")))
            except Exception as e:
                check(False, "7o 非法 inner 方法被拒（加密）: %s" % mth, type(e).__name__)
        # 确认越权路径未产生副作用：业务 token 仍有效（/api/auth/rotate 未被调用）
        ds2, _ = direct_get("/api/health")
        check(ds2 == 200, "7p 越权尝试后业务 token 仍有效（/api/auth/rotate 未被调用）")

        # 7q 坏信封形状
        base_env, _ = c.build_request("GET", "/api/health")
        st_, hd_, data_ = post_env_obj(b"not json")
        expect_plain(st_, data_, 400, "E_E2E_REQUEST", "7q 非 JSON 信封 → 400 E_E2E_REQUEST")
        st_, hd_, data_ = post_env_obj(base_env, "text/plain")
        expect_plain(st_, data_, 400, "E_E2E_REQUEST",
                     "7r Content-Type 非 application/json → 400 E_E2E_REQUEST")
        shape_cases = [
            ("v", 2, 400, "E_E2E_REQUEST", "v=2"),
            ("alg", "P384", 400, "E_E2E_REQUEST", "alg=P384"),
            ("op", "other", 400, "E_E2E_REQUEST", "op=other"),
            ("nonce", "abc", 400, "E_E2E_REQUEST", "nonce 太短"),
            ("nonce", "zz" * 16, 400, "E_E2E_REQUEST", "nonce 非 hex"),
            ("salt", "!!!", 400, "E_E2E_REQUEST", "salt 非 b64"),
            ("salt", ec.b64e(b"x" * 8), 400, "E_E2E_REQUEST", "salt 非 16B"),
            ("epk", "AAAA", 400, "E_E2E_REQUEST", "epk 非公钥"),
            ("ts", "x", 400, "E_E2E_REQUEST", "ts 非整数"),
            ("ct", "AAAA", 400, "E_E2E_REQUEST", "ct 过短"),
            ("ct", "!!!", 400, "E_E2E_REQUEST", "ct 非 b64"),
            ("sig", "!!!", 401, "E_E2E_SIG", "sig 非 b64"),
        ]
        for field, val, wst, wcode, label in shape_cases:
            e2 = dict(base_env)
            e2[field] = val
            st_, hd_, data_ = post_env_obj(e2)
            expect_plain(st_, data_, wst, wcode,
                         "7s 坏信封形状 %s → %d %s" % (label, wst, wcode))
        e2 = dict(base_env)
        e2.pop("ct", None)
        st_, hd_, data_ = post_env_obj(e2)
        expect_plain(st_, data_, 400, "E_E2E_REQUEST", "7t 缺字段 ct → 400 E_E2E_REQUEST")

        # 7u 超大信封（>MAX_ENVELOPE）→ 413 E_E2E_TOO_LARGE（明文），不进入解密
        huge = b'{"x":"' + b"A" * (wb_e2e.MAX_ENVELOPE + 64) + b'"}'
        st_, hd_, data_ = post_raw(huge)
        expect_plain(st_, data_, 413, "E_E2E_TOO_LARGE",
                     "7u 超大信封（>%d 字节）→ 413 E_E2E_TOO_LARGE" % wb_e2e.MAX_ENVELOPE)

        # 7v 错误响应不含 token/私钥/堆栈（扫描所有已捕获原始响应）
        all_text = "\n".join(captured)
        leaks = []
        if token and token in all_text:
            leaks.append("token")
        if priv_b64 and priv_b64 in all_text:
            leaks.append("priv_b64")
        for sec in [secret_hex] + extra_secrets:
            if sec and sec in all_text:
                leaks.append("device_secret")
        if "PRIVATE KEY" in all_text:
            leaks.append("PRIVATE KEY")
        if "Traceback" in all_text:
            leaks.append("Traceback")
        check(not leaks, "7v 所有响应（含错误）不含 token/私钥/设备 secret/堆栈",
              ",".join(sorted(set(leaks))))
        jerr = _json_or_none(data_) or {}
        check(set(jerr.keys()) == {"ok", "error", "message"},
              "7w 超大信封错误响应仅 ok/error/message（无内部细节）")

        # 7x/7y 每 IP 限流：合成 CF-Connecting-IP（TEST-NET-3）独立分桶，
        # 不消耗 127.0.0.1 或真实客户端（CF 传来的）的桶；服务端 _client_ip 优先取该头。
        def _burst(method, path, n, ip, body=b"x"):
            conn = http.client.HTTPConnection("127.0.0.1", 8210, timeout=30)
            statuses, last_hd, last_body = [], {}, b""
            try:
                hdr = {"CF-Connecting-IP": ip, "Connection": "keep-alive"}
                if body is not None:
                    hdr["Content-Type"] = "application/json"
                for _i in range(n):
                    conn.request(method, path, body=body, headers=hdr)
                    r = conn.getresponse()
                    last_body = r.read()
                    last_hd = {k.lower(): v for k, v in r.getheaders()}
                    statuses.append(r.status)
            finally:
                conn.close()
            return statuses, last_hd, last_body

        cap_e2e_rl = int(wb_e2e.RATE_E2E_PER_MIN)
        ip_rl_e2e = "203.0.113.%d" % (1 + secrets.randbelow(250))
        try:
            sts, lhd, lb = _burst("POST", "/e2e", cap_e2e_rl + 1, ip_rl_e2e)
            jl = _json_or_none(lb) or {}
            ok_rl = (len(sts) == cap_e2e_rl + 1
                     and all(x == 400 for x in sts[:cap_e2e_rl])
                     and sts[-1] == 429 and jl.get("error") == "E_E2E_RATE"
                     and bool(lhd.get("retry-after")))
            check(ok_rl,
                  "7x /e2e 每 IP 限流：前 %d 个 400，第 %d 个 429 E_E2E_RATE（含 Retry-After）"
                  % (cap_e2e_rl, cap_e2e_rl + 1),
                  "tail=%s err=%s" % (sts[-3:], jl.get("error")))
        except Exception as e:
            check(False, "7x /e2e 每 IP 限流：前 %d 个 400，第 %d 个 429 E_E2E_RATE（含 Retry-After）"
                  % (cap_e2e_rl, cap_e2e_rl + 1), type(e).__name__)
        cap_pub_rl = int(wb_e2e.RATE_PUB_PER_MIN)
        ip_rl_pub = "203.0.113.%d" % (1 + secrets.randbelow(250))
        try:
            sts, lhd, lb = _burst("GET", "/e2e/pub", cap_pub_rl + 1, ip_rl_pub, body=None)
            jl = _json_or_none(lb) or {}
            ok_rl = (len(sts) == cap_pub_rl + 1
                     and all(x == 200 for x in sts[:cap_pub_rl])
                     and sts[-1] == 429 and jl.get("error") == "E_E2E_RATE"
                     and bool(lhd.get("retry-after")))
            check(ok_rl,
                  "7y /e2e/pub 每 IP 限流：前 %d 个 200，第 %d 个 429 E_E2E_RATE（含 Retry-After）"
                  % (cap_pub_rl, cap_pub_rl + 1),
                  "tail=%s err=%s" % (sts[-3:], jl.get("error")))
        except Exception as e:
            check(False, "7y /e2e/pub 每 IP 限流：前 %d 个 200，第 %d 个 429 E_E2E_RATE（含 Retry-After）"
                  % (cap_pub_rl, cap_pub_rl + 1), type(e).__name__)

        # ================= 8) 公网 / 备用端点 =================
        if not skip_public:
            for label, base in (("公网 sub.example.com", GATE), ("备用 backup.example.com", BACKUP)):
                tag = "gate" if base == GATE else "bak"
                d2, s2 = new_dev(tag)
                c2 = ec.E2EClient(base, d2, s2, timeout=45)
                try:
                    jj = c2.pub()
                    check(jj.get("fp") == ident_fp and c2.pin == ident_fp,
                          "8a %s /e2e/pub 200 且 fp 与 PC 一致" % label, str(jj.get("fp")))
                except ec.E2EError as e:
                    check(False, "8a %s /e2e/pub 200 且 fp 与 PC 一致" % label,
                          "st=%s code=%s msg=%s" % (e.status, e.code, e.message[:80]))
                enrolled_ok = False
                try:
                    oo = c2.enroll()
                    enrolled_ok = (oo.get("ok") is True and oo.get("enrolled") is True
                                   and oo.get("dev") == d2)
                    check(enrolled_ok, "8b %s enroll 经 CF/VPS 成功（无 WAF 403）" % label)
                except ec.E2EError as e:
                    check(False, "8b %s enroll 经 CF/VPS 成功（无 WAF 403）" % label,
                          "st=%s code=%s msg=%s" % (e.status, e.code, e.message[:80]))
                if enrolled_ok:
                    try:
                        rr = c2.request("GET", "/api/health")
                        jj2 = rr.json()
                        check(rr.status == 200 and jj2.get("ok") is True
                              and jj2.get("service") == "wb_api",
                              "8c %s req GET /api/health 解密 200" % label,
                              "st=%s" % rr.status)
                        check(token.encode() not in rr.raw_envelope
                              and b"/api/" not in rr.raw_envelope
                              and b"wb_api" not in rr.raw_envelope,
                              "8d %s 响应密文不含明文路径/token" % label)
                    except ec.E2EError as e:
                        check(False, "8c %s req GET /api/health 解密 200" % label,
                              "st=%s code=%s msg=%s" % (e.status, e.code, e.message[:80]))
                        check(False, "8d %s 响应密文不含明文路径/token" % label)
                if base == GATE and enrolled_ok:
                    # 公网 SSE：验证 CF 不会把 x-wb-e2e-stream 缓冲到 EOF
                    try:
                        got2 = b""
                        with c2.open_stream("GET", "/api/events?tag=e2e-gate-sse", timeout=8) as s2x:
                            check((s2x.http_headers.get("content-type") or "")
                                  == "application/x-wb-e2e-stream",
                                  "8e gate 流式 Content-Type 正确",
                                  str(s2x.http_headers.get("content-type")))
                            t0 = time.time()
                            for chunk in s2x.iter_chunks(max_bytes=131072):
                                got2 += chunk
                                if b"\n\n" in got2:
                                    break
                            dt = time.time() - t0
                            check(got2.startswith(b"data: ") or b"data: " in got2,
                                  "8f gate SSE 首帧经 CF 在 %.2fs 内到达（不缓冲）" % dt,
                                  "bytes=%d" % len(got2))
                    except Exception as e:
                        check(False, "8e/8f gate SSE 流式经 CF 首帧到达",
                              "%s %s" % (type(e).__name__, str(e)[:100]))
                    # 手机 upload/chunk 场景：1MiB 请求体 → ≈1.9MiB 信封，必须能过 CF 与 4MiB 上限
                    try:
                        big_body = os.urandom(1024 * 1024)     # 非法 JSON → 上游 E_JSON，无副作用
                        t0 = time.time()
                        rbig2 = c2.request("POST", "/api/upload/init",
                                           headers={"Content-Type": "application/json"},
                                           body=big_body, timeout=120)
                        jb2 = rbig2.json() if rbig2.body else {}
                        check(rbig2.status == 400 and jb2.get("error") == "E_JSON",
                              "8g gate 1MiB 请求体（≈1.9MiB 信封）经 CF 可用且 st 正确（%.2fs）"
                              % (time.time() - t0),
                              "st=%s err=%s" % (rbig2.status, jb2.get("error")))
                    except Exception as e:
                        check(False, "8g gate 1MiB 请求体（≈1.9MiB 信封）经 CF 可用",
                              "%s %s" % (type(e).__name__, str(e)[:100]))

            # ---------- main 域 WAF 闸门 / gate 放行 证据（_direct_http 直连，忽略系统代理） ----------
            try:
                st_, hd_, b_ = _direct_http("GET", MAIN + "/e2e/pub")
                check(_is_cf_html_403(st_, hd_, b_) and b"ecdh_pub" not in b_ and b"E_E2E" not in b_,
                      "8h main GET /e2e/pub → 403 CF HTML（非 wb_api JSON）",
                      "st=%s ct=%s server=%s len=%d" % (st_, hd_.get("content-type"),
                                                         hd_.get("server"), len(b_)))
            except Exception as e:
                check(False, "8h main GET /e2e/pub → 403 CF HTML（非 wb_api JSON）", type(e).__name__)
            try:
                st_, hd_, b_ = _direct_http("POST", MAIN + "/e2e", body=b"{}",
                                            headers={"Content-Type": "application/json"})
                check(_is_cf_html_403(st_, hd_, b_) and b"E_E2E_REQUEST" not in b_,
                      "8i main POST /e2e {} → 403 CF HTML（未到达 wb_api）",
                      "st=%s ct=%s server=%s len=%d" % (st_, hd_.get("content-type"),
                                                         hd_.get("server"), len(b_)))
            except Exception as e:
                check(False, "8i main POST /e2e {} → 403 CF HTML（未到达 wb_api）", type(e).__name__)
            try:
                st_, hd_, b_ = _direct_http("GET", MAIN + "/api/health?lite=1")
                jj_ = _json_or_none(b_) or {}
                check(st_ == 200 and jj_.get("ok") is True,
                      "8j main GET /api/health?lite=1 仍 200（普通业务路径不受闸门影响）", "st=%s" % st_)
            except Exception as e:
                check(False, "8j main GET /api/health?lite=1 仍 200（普通业务路径不受闸门影响）",
                      type(e).__name__)
            try:
                st_, hd_, b_ = _direct_http("GET", MAIN + "/status.json")
                jj_ = _json_or_none(b_) or {}
                check(st_ == 200 and jj_.get("ok") is True and jj_.get("service") == "wb_api",
                      "8k main GET /status.json 仍 200", "st=%s" % st_)
            except Exception as e:
                check(False, "8k main GET /status.json 仍 200", type(e).__name__)
            try:
                st_g, hd_g, b_g = _direct_http("GET", GATE + "/e2e/pub")
                st_b, hd_b, b_b = _direct_http("GET", BACKUP + "/e2e/pub")
                jg = _json_or_none(b_g) or {}
                jb = _json_or_none(b_b) or {}
                check(st_g == 200 and st_b == 200
                      and jg.get("fp") == jb.get("fp") == ident_fp,
                      "8l gate 与 backup /e2e/pub 均 200 且 fp 一致（== 本地身份）",
                      "gate=%s/%s backup=%s/%s" % (st_g, jg.get("fp"), st_b, jb.get("fp")))
            except Exception as e:
                check(False, "8l gate 与 backup /e2e/pub 均 200 且 fp 一致（== 本地身份）",
                      type(e).__name__)
            try:
                st_, hd_, b_ = _direct_http("POST", GATE + "/e2e", body=b"{}",
                                            headers={"Content-Type": "application/json"})
                jj_ = _json_or_none(b_) or {}
                check(st_ == 400 and jj_.get("ok") is False and jj_.get("error") == "E_E2E_REQUEST",
                      "8m gate POST /e2e {} → 400 JSON E_E2E_REQUEST（闸门放行到 wb_api）",
                      "st=%s err=%s" % (st_, jj_.get("error")))
            except Exception as e:
                check(False, "8m gate POST /e2e {} → 400 JSON E_E2E_REQUEST（闸门放行到 wb_api）",
                      type(e).__name__)

        # ================= 9) e2e_manage.py =================
        py = sys.executable
        mgr = str(SCRIPTS / "e2e_manage.py")

        def run_mgr(*args):
            p = subprocess.run([py, mgr] + list(args), cwd=str(ROOT),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
            return (p.returncode, p.stdout.decode("utf-8", "replace"),
                    p.stderr.decode("utf-8", "replace"))

        def no_secret_in(text):
            if token and token in text:
                return False
            if priv_b64 and priv_b64 in text:
                return False
            for sec in [secret_hex] + extra_secrets:
                if sec and sec in text:
                    return False
            return "PRIVATE KEY" not in text

        rc, out, err = run_mgr("status")
        check(rc == 0 and ("E2E" in out) and (ident_fp in out) and no_secret_in(out + err),
              "9a e2e_manage.py status 正常（含指纹、无密钥）", "rc=%s" % rc)
        rc, out, err = run_mgr("devices")
        check(rc == 0 and (tid in out) and no_secret_in(out + err),
              "9b e2e_manage.py devices 列出测试设备且无密钥", "rc=%s" % rc)

        # revoke 专用设备：enroll → 可用 → e2e_manage revoke → 立刻被拒
        d_rev, s_rev = new_dev("revoke")
        c_rev = ec.E2EClient(LOCAL, d_rev, s_rev, timeout=40)
        c_rev.pub()
        try:
            c_rev.enroll()
            rr0 = c_rev.request("GET", "/api/health")
            pre_ok = (rr0.status == 200)
        except ec.E2EError:
            pre_ok = False
        check(pre_ok, "9c revoke 前测试设备可用")
        rc, out, err = run_mgr("revoke", d_rev)
        check(rc == 0 and wb_e2e.get_device(d_rev) is None and no_secret_in(out + err),
              "9d e2e_manage.py revoke 从 E2E 注册表删除设备（无密钥输出）", "rc=%s" % rc)
        check(_da_record(d_rev) is not None, "9e revoke 默认保留 device_auth 配对")
        unreg_ok, unreg_detail = False, ""
        try:
            c_rev.request("GET", "/api/health")
            unreg_detail = "no error"
        except ec.E2EError as e:
            unreg_ok = (e.status == 401 and e.code == "E_E2E_UNREGISTERED")
            unreg_detail = "%s %s" % (e.status, e.code)
        check(unreg_ok, "9f revoke 立即生效：该设备请求 → 401 E_E2E_UNREGISTERED", unreg_detail)
        rc, out, err = run_mgr("devices")
        check(rc == 0 and (d_rev not in out) and no_secret_in(out + err),
              "9g revoke 后 devices 不再列出该设备")
        rc, out, err = run_mgr("revoke", "dev-e2e-does-not-exist")
        check(rc == 0 and no_secret_in(out + err), "9h revoke 不存在设备为幂等成功（exit 0）",
              "rc=%s" % rc)

        # 主测试设备也用 e2e_manage revoke 清掉（验证清理后不在注册表）
        rc, out, err = run_mgr("revoke", tid)
        check(rc == 0 and wb_e2e.get_device(tid) is None and no_secret_in(out + err),
              "9i 主测试设备经 e2e_manage revoke 后不在 E2E 注册表", "rc=%s" % rc)
        rc, out, err = run_mgr("devices")
        check(rc == 0 and (tid not in out), "9j 清理后 devices 输出不含主测试设备")
        # 清理后主设备也立即被拒
        rej_ok = False
        try:
            c.request("GET", "/api/health")
        except ec.E2EError as e:
            rej_ok = (e.status == 401 and e.code == "E_E2E_UNREGISTERED")
        check(rej_ok, "9k 清理后主测试设备请求被拒（401 E_E2E_UNREGISTERED）")

    finally:
        # ---------------- 清理：E2E 注册表 + device_auth；真实手机设备零触碰 ----------------
        cleanup_errs = []
        for d in ours:
            try:
                wb_e2e.remove_device(d)
            except Exception as e:
                cleanup_errs.append("e2e:" + type(e).__name__)
            try:
                device_auth.revoke_device(d)
            except Exception as e:
                cleanup_errs.append("da:" + type(e).__name__)
        check(not cleanup_errs, "10a 测试设备清理无异常", ",".join(cleanup_errs))
        left_e2e = [d for d in ours if wb_e2e.get_device(d) is not None]
        left_da = [d for d in ours if _da_record(d) is not None]
        check(not left_e2e, "10b 测试设备已从 E2E 注册表清除（零残留）", ",".join(left_e2e))
        check(not left_da, "10c 测试设备已从 device_auth 清除（零残留）", ",".join(left_da))
        real_da_after = _da_record(REAL_DEVICE)
        real_reg_after = wb_e2e.get_device(REAL_DEVICE)
        check(real_da_before == real_da_after, "10d 真实手机设备 device_auth 记录未被改动")
        check(real_reg_before == real_reg_after, "10e 真实手机设备 E2E 记录未被改动")


def main(argv=None):
    global RESULTS
    ap = argparse.ArgumentParser(description="E2E 网关服务端测试")
    ap.add_argument("--skip-public", action="store_true", help="跳过公网/备用端点")
    ap.add_argument("--local-only", action="store_true", help="同 --skip-public")
    args = ap.parse_args(argv)
    RESULTS = []
    RUN_STATE["token"] = ""
    RUN_STATE["sensitive"] = []
    buf = io.StringIO()
    crashed = None
    with contextlib.redirect_stdout(buf):
        try:
            run(skip_public=bool(args.skip_public or args.local_only))
        except Exception as e:
            crashed = e
            traceback.print_exc(file=buf)
    out = buf.getvalue()
    tok = RUN_STATE.get("token") or ""
    sens = [s for s in (RUN_STATE.get("sensitive") or []) if s]
    if crashed is not None:
        check(False, "测试脚本执行未抛异常", type(crashed).__name__)
    # 泄漏断言：只在内存里比较；不打印秘密
    rendered = out + "\n" + "\n".join(("%s %s" % (n, d)) for _, n, d in RESULTS)
    leaks = []
    if tok and tok in rendered:
        leaks.append("token")
    for i, s in enumerate(sens):
        if s and s in rendered:
            leaks.append("sensitive#%d" % i)
    check(not leaks, "stdout/明细不含 token / 设备 secret / 私钥（断言）", ",".join(leaks))
    if out.strip():
        if leaks:
            print("（输出含敏感串，已抑制回显）")
        else:
            print(out.rstrip())
    for ok, name, detail in RESULTS:
        line = ("PASS" if ok else "FAIL") + " | " + name
        if detail:
            line += " | " + str(detail)[:300]
        print(line)
    npass = sum(1 for ok, _, _ in RESULTS if ok)
    nfail = len(RESULTS) - npass
    print("TOTAL PASS=%d FAIL=%d" % (npass, nfail))
    return 0 if nfail == 0 else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    sys.exit(main())
