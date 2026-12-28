#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""专项测试：/status 状态页 + /f 文件分享站（2026-12-28，跑在真实服务上）。

覆盖：
  * GET /status、/status.json（本机 8210 / 公网落点 8219 / CF https://example.com）
  * 边缘/时序头（2026-12-28）：Expose-Headers 单值含 4 个名字、X-WB-Resp-Ms 可解析、
    Server-Timing 同值、/status Cache-Control=public,max-age=5、
    /status.json=public,max-age=2；/f 分享页与下载仍 no-store
  * 无 token 只读放行的范围（POST /status、/status/、/api/status 不被放行）
  * owner API：POST /api/share、GET /api/share/list、DELETE /api/share/{id}
  * 分享页 / 下载 / 计数 / 次数用尽 410 / 吊销 410 / 过期 410 / 并发不超卖
  * inbox_name 路径穿越、非法参数、默认值与上限夹取
  * 经 8219 公网来源（X-WB-Origin: public）带 token 无签名 POST 必须 403 E_READONLY
  * 与 root 四档权限的兼容性：/api/device/status 公网 token → public_request=true；本机 → false
  * 清理测试分享与临时文件，验证零残留

用法：
  python scripts\\test_site_features_20261228.py [--skip-public]
退出码：0 = 全部 PASS；1 = 有 FAIL。
token 只从 config.json 读进内存放进请求头，不打印、不写日志。
"""
import argparse
import hashlib
import http.client as http_client
import json
import os
import re
import shutil
import ssl
import sys
import tempfile
import time
import urllib.parse
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG_PATH = ROOT / "config.json"
SHARE_DIR = ROOT / "state" / "share"
INBOX = SHARE_DIR / "inbox"
FILES = SHARE_DIR / "files"
INDEX = SHARE_DIR / "index.json"
PORT_LOCAL = 8210
PORT_PROXY = 8219
PUBLIC_HOST = "example.com"
PUBLIC_BASE = "https://example.com"

RESULTS = []


def _utf8_stdio():
    for s in ("stdout", "stderr"):
        try:
            getattr(sys, s).reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def check(name, cond, detail=""):
    ok = bool(cond)
    RESULTS.append((name, ok))
    if ok:
        print("PASS  %s" % name)
    else:
        print("FAIL  %s%s" % (name, ("  | " + str(detail)[:400]) if detail != "" else ""))
    return ok


class Resp(object):
    def __init__(self, status, headers, body, raw_headers=None):
        self.status = status
        self.headers = headers
        self.body = body
        self.raw_headers = raw_headers or []

    @property
    def text(self):
        return self.body.decode("utf-8", "replace")

    def json(self):
        try:
            return json.loads(self.text)
        except Exception:
            return None

    def ct(self):
        return self.headers.get("content-type", "")


def http(method, path, port=None, host="127.0.0.1", headers=None, body=None,
         timeout=25, scheme=None):
    if scheme is None:
        scheme = "https" if host == PUBLIC_HOST else "http"
    hdrs = dict(headers or {})
    data = None
    if isinstance(body, (dict, list)):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif isinstance(body, str):
        data = body.encode("utf-8")
    elif isinstance(body, bytes):
        data = body
    if scheme == "https":
        conn = http_client.HTTPSConnection(host, timeout=timeout,
                                           context=ssl.create_default_context())
    else:
        conn = http_client.HTTPConnection(host, port=port, timeout=timeout)
    try:
        conn.request(method, path, body=data, headers=hdrs)
        r = conn.getresponse()
        raw = r.read()
        raw_headers = r.getheaders()
        return Resp(r.status, {k.lower(): v for k, v in raw_headers}, raw, raw_headers)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def header_values(resp, name):
    """原始响应头里同名头的所有值（用于发现重复的 expose 头）。"""
    return [v for k, v in (getattr(resp, "raw_headers", None) or [])
            if k.lower() == name.lower()]


def expose_names_ok(resp, need):
    """Access-Control-Expose-Headers 必须只出现一次，且恰好包含 need 里的名字。"""
    vals = header_values(resp, "access-control-expose-headers")
    if len(vals) != 1:
        return False, vals
    names = [x.strip().lower() for x in vals[0].split(",") if x.strip()]
    return sorted(names) == sorted(n.lower() for n in need), vals


def timing_ok(resp):
    """X-WB-Resp-Ms 为可解析的非负毫秒数（1 位小数），且 Server-Timing 同源同值。"""
    ms = resp.headers.get("x-wb-resp-ms", "")
    try:
        ok_ms = bool(re.fullmatch(r"\d+\.\d", ms)) and float(ms) >= 0.0
    except Exception:
        ok_ms = False
    st = resp.headers.get("server-timing", "")
    return ok_ms and st == ("app;dur=" + ms), (ms, st)


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        while True:
            c = f.read(1024 * 1024)
            if not c:
                break
            h.update(c)
    return h.hexdigest()


def read_index():
    try:
        return json.loads(INDEX.read_text(encoding="utf-8"))
    except Exception:
        return {"items": {}}


def token():
    return str((json.loads(CFG_PATH.read_text(encoding="utf-8-sig")).get("auth") or {}).get("token") or "")


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="wb /status + /f 专项测试（真实服务）")
    ap.add_argument("--skip-public", action="store_true", help="跳过 https://example.com 的 CF 公网检查")
    args = ap.parse_args(argv)
    tok = token()
    if not tok:
        print("FAIL  读不到 config.json auth.token")
        return 1

    def local(method, path, token_=False, **kw):
        h = dict(kw.pop("headers", None) or {})
        if token_:
            h["X-WB-Token"] = tok
        return http(method, path, port=PORT_LOCAL, headers=h, **kw)

    def proxy(method, path, token_=False, **kw):
        h = dict(kw.pop("headers", None) or {})
        if token_:
            h["X-WB-Token"] = tok
        return http(method, path, port=PORT_PROXY, headers=h, **kw)

    def pub(method, path, **kw):
        return http(method, path, host=PUBLIC_HOST, scheme="https", **kw)

    tag = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    payload = b"wb-share-test-payload-" + os.urandom(256 * 1024)
    payload_sha = sha256_bytes(payload)
    created_ids = []       # 所有成功创建的分享（清理用）
    staged_names = []      # 所有放进 inbox 的测试文件名（清理用）
    tmpdir = tempfile.mkdtemp(prefix="wbshare-test-")

    def stage(name, data):
        INBOX.mkdir(parents=True, exist_ok=True)
        (INBOX / name).write_bytes(data)
        if name not in staged_names:
            staged_names.append(name)
        return name

    def create(name, data=None, **extra):
        if data is not None:
            stage(name, data)
        body = {"inbox_name": name}
        body.update(extra)
        r = local("POST", "/api/share", token_=True, body=body)
        j = r.json()
        if r.status == 200 and isinstance(j, dict) and j.get("ok") and j.get("id"):
            created_ids.append(j["id"])
        return r, j

    def idx_item(sid):
        return (read_index().get("items") or {}).get(sid) or {}

    try:
        # ============================================================ 0. 基线
        r = local("GET", "/api/health")
        check("基线：本机 /api/health 200", r.status == 200 and r.json().get("ok") is True)
        r = proxy("GET", "/api/health")
        check("基线：8219 匿名 /api/health 200（原有行为不变）", r.status == 200 and r.json().get("ok") is True)

        # ============================================================ 1. /status 本地 + 8219
        p_local = local("GET", "/status")
        p_proxy = proxy("GET", "/status")
        p_html = p_proxy.text
        check("本机 GET /status 无 token → 200 HTML", p_local.status == 200 and "text/html" in p_local.ct(),
              (p_local.status, p_local.ct()))
        check("8219 GET /status 无 token → 200 HTML", p_proxy.status == 200 and "text/html" in p_proxy.ct(),
              (p_proxy.status, p_proxy.ct()))
        j_local = local("GET", "/status.json")
        j_proxy = proxy("GET", "/status.json")
        sj = j_proxy.json()
        check("本机 GET /status.json 无 token → 200 JSON ok", j_local.status == 200 and (j_local.json() or {}).get("ok") is True)
        check("8219 GET /status.json 无 token → 200 JSON ok", j_proxy.status == 200 and isinstance(sj, dict) and sj.get("ok") is True)
        required = ("ok", "service", "version", "time", "time_local", "uptime_sec",
                    "health", "mode", "model", "gpu", "ram", "queue", "jobs", "services", "links")
        check("status.json 顶层字段齐全", isinstance(sj, dict) and all(k in sj for k in required),
              [k for k in required if k not in (sj or {})])
        lk = (sj or {}).get("links") or {}
        check("status.json links 含 tailnet/public 布尔与 checked_at",
              all(k in lk for k in ("tailnet", "public", "checked_at")) and
              (lk.get("tailnet") is None or isinstance(lk.get("tailnet"), bool)) and
              (lk.get("public") is None or isinstance(lk.get("public"), bool)),
              lk)

        # 等第一次 links 自检（服务启动后约 5s 才完成）；测试若在刚重启后跑，这里轮询最多 25s
        deadline = time.time() + 25
        while time.time() < deadline:
            jj = proxy("GET", "/status.json").json() or {}
            if (jj.get("links") or {}).get("checked_at"):
                sj = jj
                break
            time.sleep(1)
        lk = (sj or {}).get("links") or {}
        check("links 自检已有 checked_at 与本地时间串", bool(lk.get("checked_at")) and bool(lk.get("checked_at_local")), lk)
        gpu = (sj or {}).get("gpu") or {}
        check("status.json gpu 块有 used/total/pct 或明确“该项暂缺”",
              (gpu.get("available") is True and gpu.get("total_mb") and gpu.get("pct") is not None) or
              (gpu.get("available") is False and gpu.get("text") == "该项暂缺"), gpu)
        ram = (sj or {}).get("ram") or {}
        check("status.json ram 块有 used/total 或明确“该项暂缺”",
              (ram.get("available") is True and ram.get("total_mb")) or
              (ram.get("available") is False and ram.get("text") == "该项暂缺"), ram)
        check("status.json mode/model/queue 均为可用或“该项暂缺”",
              all(((sj or {}).get(k) or {}).get("available") is not None for k in ("mode", "model", "queue")), sj)

        # 页面首屏必须可直接看到各项（不依赖 JS）
        for label in ("服务状态", "当前模式", "模型", "GPU 显存", "内存 RAM", "任务队列", "链路自检",
                      "每 10 秒自动刷新", "服务时间", "wb_api v"):
            check("状态页含「%s」" % label, label in p_html)
        check("状态页自包含：无外链脚本/样式/CDN、无 http(s):// 资源",
              ("<script src" not in p_html.lower() and "<link" not in p_html.lower()
               and "http://" not in p_html and "https://" not in p_html and "cdn" not in p_html.lower()))
        check("状态页内联 JS：fetch('/status.json') + 10000ms 定时刷新",
              "fetch('/status.json'" in p_html and "setInterval(refresh, 10000)" in p_html
              and "AbortController" in p_html)
        check("状态页 Cache-Control=public,max-age=5 + CSP + noindex",
              p_proxy.headers.get("cache-control") == "public, max-age=5"
              and "default-src 'none'" in p_proxy.headers.get("content-security-policy", "")
              and 'name="robots" content="noindex, nofollow"' in p_html)
        check("本机 /status Cache-Control=public,max-age=5",
              p_local.headers.get("cache-control") == "public, max-age=5",
              p_local.headers.get("cache-control"))
        check("/status.json Cache-Control=public,max-age=2（本机 + 8219）",
              j_local.headers.get("cache-control") == "public, max-age=2"
              and j_proxy.headers.get("cache-control") == "public, max-age=2",
              (j_local.headers.get("cache-control"), j_proxy.headers.get("cache-control")))

        # 边缘/时序头（2026-12-28）：4 个名字可被浏览器 JS 读取、耗时头可解析。
        expose_need = ("Server-Timing", "CF-Cache-Status", "cf-ray", "X-WB-Resp-Ms")
        for label, resp in (("/status 本机", p_local), ("/status 8219", p_proxy),
                            ("/status.json 本机", j_local), ("/status.json 8219", j_proxy)):
            ok_e, vals_e = expose_names_ok(resp, expose_need)
            check("%s Access-Control-Expose-Headers 为单一值且含 4 个名字" % label,
                  ok_e, vals_e)
            ok_t, detail_t = timing_ok(resp)
            check("%s X-WB-Resp-Ms 为可解析毫秒数且与 Server-Timing 同值" % label,
                  ok_t, detail_t)
            hdr_text = "\n".join("%s: %s" % (k, v) for k, v in resp.raw_headers)
            check("%s 响应头不含 token" % label, tok not in hdr_text)

        all_status_text = p_html + "\n" + j_proxy.text + "\n" + p_local.text
        check("状态页/JSON 不含 token", tok not in all_status_text)
        check("状态页/JSON 不含本机路径/用户名/邮箱",
              ("C:\\" not in all_status_text and "C:/" not in all_status_text
               and "user" not in all_status_text and "Users\\" not in all_status_text
               and not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", all_status_text)),
              "sensitive marker found")
        check("状态页/JSON 不含模型路径/启动脚本字段",
              "model_path" not in all_status_text and "start_script" not in all_status_text
              and "text_mode_script" not in all_status_text)
        # 内部异常时 fallback 文案（结构检查：每个 section 缺失时都有 text 字段约定）
        check("status.json 每个 section 都带 available 字段",
              all(((sj or {}).get(k) or {}).get("available") is not None
                  for k in ("mode", "model", "gpu", "ram", "queue", "services", "links", "qis")),
              {k: (sj or {}).get(k) for k in ("mode", "model", "gpu", "ram", "queue", "services", "links", "qis")})
        r = proxy("HEAD", "/status")
        check("8219 HEAD /status → 200 空 body", r.status == 200 and r.body == b"", (r.status, len(r.body)))
        r = proxy("HEAD", "/status.json")
        check("8219 HEAD /status.json → 200 空 body", r.status == 200 and r.body == b"", (r.status, len(r.body)))

        # ============================================================ 2. 只读放行范围不能被扩大
        r = proxy("GET", "/status/")
        check("8219 GET /status/（带斜杠）不被免 token 放行 → 401", r.status == 401, r.status)
        r = proxy("POST", "/status")
        check("8219 匿名 POST /status → 401", r.status == 401, r.status)
        r = proxy("POST", "/status", token_=True)
        check("8219 带 token POST /status → 403 E_READONLY", r.status == 403 and (r.json() or {}).get("error") == "E_READONLY",
              (r.status, r.text[:120]))
        r = proxy("GET", "/api/status")
        check("8219 匿名 GET /api/status 仍 401（只有 /status 免 token）", r.status == 401, r.status)
        r = proxy("GET", "/api/share/list")
        check("8219 匿名 GET /api/share/list 仍 401", r.status == 401, r.status)

        # ============================================================ 3. 与 root 权限分档的兼容性
        r = proxy("GET", "/api/device/status", token_=True)
        jd = r.json() or {}
        check("权限分档：8219 带 token /api/device/status → 200 且 public_request=true",
              r.status == 200 and jd.get("public_request") is True, (r.status, jd))
        r = local("GET", "/api/device/status", token_=True)
        jd = r.json() or {}
        check("权限分档：本机带 token /api/device/status → 200 且 public_request=false",
              r.status == 200 and jd.get("public_request") is False, (r.status, jd))
        r = proxy("GET", "/api/device/status")
        check("权限分档：8219 匿名 /api/device/status 仍 401", r.status == 401, r.status)

        # ============================================================ 4. 分享创建（本机 owner）
        name1 = "测试分享-中文-%s.bin" % tag
        r, j = create(name1, payload, expires_hours=168, max_downloads=2)
        sid1 = (j or {}).get("id") or ""
        check("POST /api/share（本机 owner）→ 200 且返回 ok/id/url/sha256/size",
              r.status == 200 and isinstance(j, dict) and j.get("ok") is True and sid1
              and j.get("sha256") == payload_sha and j.get("size") == len(payload)
              and j.get("max_downloads") == 2, (r.status, r.text[:200]))
        check("share id 长度≥16 且为 URL 安全随机串（不可猜）",
              bool(re.fullmatch(r"[A-Za-z0-9_-]{16,64}", sid1)) and len(sid1) >= 16, sid1)
        check("返回 url = https://example.com/f/<id>", (j or {}).get("url") == PUBLIC_BASE + "/f/" + sid1,
              (j or {}).get("url"))
        check("创建后 inbox 原件已移走", not (INBOX / name1).exists())
        f1 = FILES / sid1
        check("files/<id> 副本存在且 sha256 与原件一致", bool(sid1) and f1.is_file() and sha256_file(f1) == payload_sha)
        e1 = idx_item(sid1)
        need = ("id", "name", "size", "sha256", "created", "expires_at", "max_downloads", "downloads", "revoked")
        check("index.json 元数据字段齐全且值正确",
              all(k in e1 for k in need) and e1.get("sha256") == payload_sha and e1.get("name") == name1
              and e1.get("size") == len(payload) and e1.get("max_downloads") == 2
              and e1.get("downloads") == 0 and e1.get("revoked") is False, e1)
        check("index.json 条目不暴露本机路径", "path" not in e1 and "file" not in e1 and str(SHARE_DIR) not in json.dumps(e1, ensure_ascii=False))

        # 分享页
        r = local("GET", "/f/%s" % sid1)
        hp = r.text
        check("本机 GET /f/<id> 无 token → 200 HTML 分享页", r.status == 200 and "text/html" in r.ct(), (r.status, r.ct()))
        check("分享页含 文件名 / 大小 / sha256 前12 / 下载按钮",
              name1 in hp and payload_sha[:12] in hp
              and ("/f/%s/download" % sid1) in hp and "下载文件" in hp)
        check("分享页显示剩余下载次数 2 / 2 次", "2 / 2 次" in hp)
        check("分享页 no-store + noindex + 自包含（无外链）",
              r.headers.get("cache-control") == "no-store" and "noindex" in hp
              and "http://" not in hp and "https://" not in hp and "<script" not in hp)

        # 下载 #1 #2 #3
        r = local("GET", "/f/%s/download" % sid1)
        check("本机下载 #1 → 200 且内容 sha256 一致", r.status == 200 and sha256_bytes(r.body) == payload_sha,
              (r.status, len(r.body)))
        cd = r.headers.get("content-disposition", "")
        check("下载头：attachment + RFC5987 中文名 + Content-Length + octet-stream + no-store",
              cd.startswith("attachment;") and ("filename*=UTF-8''" + urllib.parse.quote(name1, safe="")) in cd
              and r.headers.get("content-length") == str(len(payload))
              and r.headers.get("content-type", "").startswith("application/octet-stream")
              and r.headers.get("cache-control") == "no-store", (cd, r.headers.get("content-type"), r.headers.get("content-length")))
        check("下载 #1 后计数 = 1", idx_item(sid1).get("downloads") == 1, idx_item(sid1).get("downloads"))
        r = local("GET", "/f/%s/download" % sid1)
        check("下载 #2 → 200 且内容一致", r.status == 200 and sha256_bytes(r.body) == payload_sha)
        check("下载 #2 后计数 = 2", idx_item(sid1).get("downloads") == 2)
        r = local("GET", "/f/%s/download" % sid1)
        check("达到 max_downloads 后下一次下载 → 410", r.status == 410 and (r.json() or {}).get("error") == "E_GONE",
              (r.status, r.text[:120]))
        r = local("GET", "/f/%s" % sid1)
        check("次数用尽后分享页 → 410 HTML「分享已失效」",
              r.status == 410 and "text/html" in r.ct() and "分享已失效" in r.text, (r.status, r.ct()))
        check("次数用尽后计数不再增长", idx_item(sid1).get("downloads") == 2)

        # HEAD 不消耗次数
        name_h = "head-%s.bin" % tag
        r, jh = create(name_h, payload, expires_hours=1, max_downloads=5)
        sidh = (jh or {}).get("id") or ""
        r = local("HEAD", "/f/%s/download" % sidh)
        check("HEAD /f/<id>/download → 200 空 body 且带 Content-Length",
              r.status == 200 and r.body == b"" and r.headers.get("content-length") == str(len(payload)),
              (r.status, r.headers.get("content-length"), len(r.body)))
        check("HEAD 不消耗下载次数（仍为 0）", idx_item(sidh).get("downloads") == 0, idx_item(sidh).get("downloads"))
        r = local("GET", "/f/%s/download" % sidh)
        check("HEAD 之后的 GET 下载仍成功且计数=1",
              r.status == 200 and r.body == payload and idx_item(sidh).get("downloads") == 1)

        # 默认值与上限夹取
        name_d = "default-%s.bin" % tag
        r, jd = create(name_d, b"defaults")
        check("默认参数：expires_hours=168、max_downloads=50",
              r.status == 200 and jd and abs((jd.get("expires_at", 0) - jd.get("created", 0)) - 168 * 3600) < 5
              and jd.get("max_downloads") == 50, jd and {k: jd.get(k) for k in ("expires_hours", "max_downloads")})
        name_c = "clamp-%s.bin" % tag
        r, jc = create(name_c, b"clamp", expires_hours=99999, max_downloads=99999)
        check("超上限被夹到 720h / 1000 次",
              r.status == 200 and jc and abs((jc.get("expires_at", 0) - jc.get("created", 0)) - 720 * 3600) < 5
              and jc.get("max_downloads") == 1000, jc and {k: jc.get(k) for k in ("expires_hours", "max_downloads")})

        # ============================================================ 5. 吊销
        name_r = "revoke-%s.txt" % tag
        r, jr = create(name_r, b"revoke-me\n" * 8, max_downloads=5)
        sidr = (jr or {}).get("id") or ""
        r = local("GET", "/f/%s/download" % sidr)
        check("吊销前下载一次成功", r.status == 200 and r.body == b"revoke-me\n" * 8)
        r = local("DELETE", "/api/share/%s" % sidr, token_=True)
        jdel = r.json() or {}
        check("DELETE /api/share/<id>（owner）→ 200 revoked=true", r.status == 200 and jdel.get("ok") is True and jdel.get("revoked") is True,
              (r.status, r.text[:120]))
        r = local("GET", "/f/%s" % sidr)
        check("吊销后分享页 → 410 HTML", r.status == 410 and "text/html" in r.ct())
        r = local("GET", "/f/%s/download" % sidr)
        check("吊销后下载 → 410", r.status == 410 and (r.json() or {}).get("error") == "E_GONE")
        check("吊销后副本已删除", not (FILES / sidr).exists())
        lst = local("GET", "/api/share/list", token_=True).json() or {}
        it = next((x for x in (lst.get("items") or []) if x.get("id") == sidr), None)
        check("list 中该条 revoked=true / state=gone / remaining=0",
              it is not None and it.get("revoked") is True and it.get("state") == "gone" and it.get("remaining_downloads") == 0, it)
        r = local("DELETE", "/api/share/%s" % ("A" * 24), token_=True)
        check("DELETE 不存在的 id → 404", r.status == 404)

        # ============================================================ 6. 非法入参 / 穿越 / 参数校验
        base_n = len(read_index().get("items") or {})
        bad_names = ["../config.json", "..\\config.json", "sub/../../config.json", "C:\\Windows\\win.ini",
                     "a/b.txt", "..", ".", "con", "CON.txt", "x\x00y.bin", ""]
        sts = [local("POST", "/api/share", token_=True, body={"inbox_name": bn}).status for bn in bad_names]
        check("非法 inbox_name（穿越/绝对路径/保留名/空/控制符）全部 400 且无新增",
              all(s == 400 for s in sts) and len(read_index().get("items") or {}) == base_n, sts)
        r = local("POST", "/api/share", token_=True, body={"inbox_name": "no-such-%s.bin" % tag})
        check("inbox 里不存在的文件 → 404", r.status == 404, (r.status, r.text[:120]))
        name_v = "valid-%s.bin" % tag
        stage(name_v, b"x")
        r = local("POST", "/api/share", token_=True, body={"inbox_name": 123})
        check("inbox_name 非字符串 → 400", r.status == 400, r.status)
        r = local("POST", "/api/share", token_=True, body={"inbox_name": name_v, "expires_hours": 0})
        check("expires_hours=0 → 400", r.status == 400, r.status)
        r = local("POST", "/api/share", token_=True, body={"inbox_name": name_v, "expires_hours": "abc"})
        check("expires_hours 非数字 → 400", r.status == 400, r.status)
        r = local("POST", "/api/share", token_=True, body={"inbox_name": name_v, "max_downloads": 0})
        check("max_downloads=0 → 400", r.status == 400, r.status)
        r = local("POST", "/api/share", token_=True, body="{not json", headers={"Content-Type": "application/json"})
        check("请求体不是 JSON → 400", r.status == 400, r.status)
        check("校验失败的请求没有消耗 inbox 原件", (INBOX / name_v).is_file())

        # URL 穿越 / 编码穿越：绝不能读到 config.json 或别的分享元数据
        for p in ("/f/../config.json", "/f/..%2F..%2Fconfig.json", "/f/%2e%2e%2f%2e%2e%2fconfig.json",
                  "/f/%s/download/..%%2F..%%2F..%%2Fconfig.json" % sid1,
                  "/f/%s/..%%2F..%%2Ffiles%%2F%s" % (sid1, sidh)):
            r = proxy("GET", p)
            low = r.body.lower()
            # 401 的 E_AUTH JSON 里出现 “X-WB-Token” 字样是正常的，不算泄露；
            # 这里只把 200、或带出分享/凭据字段当失败。
            bad = ((r.status == 200) or (b'"expires_at"' in low) or (b'"sha256"' in low)
                   or (b'"token"' in low) or (b"comfy" in low) or (b"browser" in low))
            check("URL 穿越被挡：GET %s → 非 200 且不泄露" % p[:60], not bad, (r.status, r.text[:80]))

        # ============================================================ 7. 过期 → 410
        name_e = "expire-%s.bin" % tag
        r, je = create(name_e, b"expire-me", expires_hours=0.0007, max_downloads=5)
        side = (je or {}).get("id") or ""
        r0 = local("GET", "/f/%s" % side)
        check("短过期分享创建后立即访问 → 200", bool(side) and r0.status == 200, r0.status)
        st = None
        deadline = time.time() + 15
        while time.time() < deadline:
            st = local("GET", "/f/%s" % side).status
            if st == 410:
                break
            time.sleep(0.4)
        check("到期后分享页 → 410 HTML", st == 410 and "过期" in local("GET", "/f/%s" % side).text, st)
        r = local("GET", "/f/%s/download" % side)
        check("到期后下载 → 410", r.status == 410 and (r.json() or {}).get("error") == "E_GONE", r.status)

        # ============================================================ 8. 并发下载不超卖
        name_cc = "conc-%s.bin" % tag
        r, jcc = create(name_cc, os.urandom(64 * 1024), max_downloads=3)
        sidcc = (jcc or {}).get("id") or ""

        def _dl(_i):
            try:
                return http("GET", "/f/%s/download" % sidcc, port=PORT_LOCAL).status
            except Exception:
                return -1

        with ThreadPoolExecutor(max_workers=10) as ex:
            sts = list(ex.map(_dl, range(10)))
        cnt = idx_item(sidcc).get("downloads")
        check("并发 10 个下载、上限 3：恰好 3 个 200 + 7 个 410，计数=3",
              sorted(sts) == [200, 200, 200] + [410] * 7 and cnt == 3, (sorted(sts), cnt))
        check("并发耗尽后分享页 → 410", local("GET", "/f/%s" % sidcc).status == 410)

        # ============================================================ 9. 经 8219（公网来源）：只读可读、写被拒、owner API 不可用
        name_p = "公网分享-%s.bin" % tag
        r, jp = create(name_p, payload, max_downloads=10)
        sidp = (jp or {}).get("id") or ""
        r = proxy("GET", "/f/%s" % sidp)
        check("8219 公网 GET /f/<id> 无 token → 200 HTML 含文件名", r.status == 200 and "text/html" in r.ct() and name_p in r.text,
              (r.status, r.ct()))
        r = proxy("GET", "/f/%s/download" % sidp)
        check("8219 公网下载 → 200 且内容 sha256 一致（计数=1）",
              r.status == 200 and sha256_bytes(r.body) == payload_sha and idx_item(sidp).get("downloads") == 1,
              (r.status, len(r.body), idx_item(sidp).get("downloads")))
        r = proxy("HEAD", "/f/%s" % sidp)
        check("8219 HEAD /f/<id> → 200", r.status == 200, r.status)
        check("8219 HEAD 不消耗次数（仍为 1）", idx_item(sidp).get("downloads") == 1)
        r = proxy("GET", "/f/")
        check("8219 GET /f/ → 404 且无 listing（不出现任何 id/文件名）",
              r.status == 404 and sidp not in r.text and name_p not in r.text and "download" not in r.text.lower(),
              (r.status, r.text[:100]))
        r = proxy("GET", "/f/%s" % ("A" * 24))
        check("8219 GET /f/<不存在的 id> → 404 HTML", r.status == 404 and "text/html" in r.ct(), r.status)

        # owner API：公网只读身份（token-only）一律不可用
        r = proxy("GET", "/api/share/list", token_=True)
        jl = r.json() or {}
        check("8219 带 token GET /api/share/list → 403 E_FORBIDDEN（owner-only）",
              r.status == 403 and jl.get("error") == "E_FORBIDDEN", (r.status, r.text[:120]))
        r = proxy("POST", "/api/share", token_=True, body={"inbox_name": name_p})
        jb = r.json() or {}
        check("8219 带 token 无签名 POST /api/share → 403 E_READONLY", r.status == 403 and jb.get("error") == "E_READONLY",
              (r.status, r.text[:120]))
        r = proxy("DELETE", "/api/share/%s" % sidp, token_=True)
        jb = r.json() or {}
        check("8219 带 token 无签名 DELETE /api/share/<id> → 403 E_READONLY",
              r.status == 403 and jb.get("error") == "E_READONLY", (r.status, r.text[:120]))
        r = proxy("POST", "/api/share", body={"inbox_name": name_p})
        check("8219 匿名 POST /api/share → 401", r.status == 401, r.status)
        check("公网拒写后分享仍有效、副本仍在",
              local("GET", "/f/%s" % sidp).status == 200 and (FILES / sidp).is_file()
              and idx_item(sidp).get("revoked") is False)
        # 本机伪造 public 头：带 token 也只读；owner API 的 handler 守门也生效
        r = local("POST", "/api/share", token_=True, headers={"X-WB-Origin": "public"}, body={"inbox_name": name_p})
        check("本机伪造 public 头 + token POST /api/share → 403 E_READONLY",
              r.status == 403 and (r.json() or {}).get("error") == "E_READONLY", (r.status, r.text[:120]))
        r = local("GET", "/api/share/list", token_=True, headers={"X-WB-Origin": "public"})
        check("本机伪造 public 头 + token GET /api/share/list → 403 E_FORBIDDEN",
              r.status == 403 and (r.json() or {}).get("error") == "E_FORBIDDEN", (r.status, r.text[:120]))

        # ============================================================ 10. CF 公网（https://example.com）
        if args.skip_public:
            print("SKIP  公网 CF 检查（--skip-public）")
        else:
            try:
                r = pub("GET", "/status")
                check("CF https://example.com/status → 200 HTML 中文状态页",
                      r.status == 200 and "text/html" in r.ct() and "服务状态" in r.text, (r.status, r.ct()))
                check("CF /status Cache-Control=public,max-age=5 + expose 4 名字 + 耗时头数字",
                      r.headers.get("cache-control") == "public, max-age=5"
                      and expose_names_ok(r, expose_need)[0]
                      and bool(re.fullmatch(r"\d+\.\d", r.headers.get("x-wb-resp-ms", ""))),
                      (r.headers.get("cache-control"), r.headers.get("access-control-expose-headers"),
                       r.headers.get("x-wb-resp-ms")))
                r = pub("GET", "/status.json")
                jcf = r.json() or {}
                check("CF https://example.com/status.json → 200 JSON ok",
                      r.status == 200 and jcf.get("ok") is True and "links" in jcf, (r.status, r.text[:120]))
                check("CF /status.json Cache-Control=public,max-age=2 + expose 4 名字 + 耗时头数字",
                      r.headers.get("cache-control") == "public, max-age=2"
                      and expose_names_ok(r, expose_need)[0]
                      and bool(re.fullmatch(r"\d+\.\d", r.headers.get("x-wb-resp-ms", ""))),
                      (r.headers.get("cache-control"), r.headers.get("access-control-expose-headers"),
                       r.headers.get("x-wb-resp-ms")))
                r = pub("GET", "/f/%s" % sidp)
                check("CF https://example.com/f/<id> → 200 HTML 含文件名",
                      r.status == 200 and "text/html" in r.ct() and name_p in r.text, (r.status, r.ct()))
                check("CF /f/<id> 页面仍 no-store（未被边缘缓存）",
                      r.headers.get("cache-control") == "no-store",
                      r.headers.get("cache-control"))
                r = pub("GET", "/f/%s/download" % sidp)
                check("CF 公网下载 → 200 内容 sha256 一致（计数=2）",
                      r.status == 200 and sha256_bytes(r.body) == payload_sha and idx_item(sidp).get("downloads") == 2,
                      (r.status, len(r.body), idx_item(sidp).get("downloads")))
                check("CF /f/<id>/download 仍 no-store（计数/吊销不被边缘缓存绕过）",
                      r.headers.get("cache-control") == "no-store",
                      r.headers.get("cache-control"))
            except Exception as e:
                check("CF https://example.com 公网检查", False, "%s: %s" % (type(e).__name__, e))

        # 清理前最后确认 index.json 是合法 JSON
        try:
            raw = INDEX.read_text(encoding="utf-8")
            parsed = json.loads(raw)
            ok_json = isinstance(parsed, dict) and isinstance(parsed.get("items"), dict)
        except Exception:
            ok_json = False
        check("index.json 始终是合法 JSON（原子写）", ok_json)

    finally:
        # ---------------- 清理：purge 所有测试分享 + inbox 残留 + 临时目录
        for sid in created_ids:
            try:
                local("DELETE", "/api/share/%s?purge=1" % sid, token_=True)
            except Exception:
                pass
        for sid in created_ids:
            for suffix in ("", ".part"):
                try:
                    p = FILES / (sid + suffix)
                    if p.exists():
                        p.unlink()
                except Exception:
                    pass
        for nm in staged_names:
            try:
                p = INBOX / nm
                if p.exists():
                    p.unlink()
            except Exception:
                pass
        try:
            shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:
            pass
        try:
            items = read_index().get("items") or {}
            left_idx = [s for s in created_ids if s in items]
            left_files = [s for s in created_ids if (FILES / s).exists() or (FILES / (s + ".part")).exists()]
            left_inbox = [n for n in staged_names if (INBOX / n).exists()]
            check("清理后零残留：index 无测试条目、files 无测试副本、inbox 无测试文件",
                  not left_idx and not left_files and not left_inbox,
                  {"index": left_idx, "files": left_files, "inbox": left_inbox})
        except Exception as e:
            check("清理后零残留检查", False, repr(e))

    passed = sum(1 for _, ok in RESULTS if ok)
    failed = len(RESULTS) - passed
    print("-" * 64)
    print("PASS=%d FAIL=%d TOTAL=%d" % (passed, failed, len(RESULTS)))
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
