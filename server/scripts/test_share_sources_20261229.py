#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""专项测试：/api/share 新来源 source=job|outbox（vc91，2026-12-29，跑在真实服务上）。

覆盖：
  * POST /api/share {"source":"job","id":<jid>} → 200 ok/id/url/sha256/size/name=wb-<jid>.png；
    job 原图（state/images/<jid>.png）仍在、sha256 未变（不移动/不删除源文件）
  * POST /api/share {"source":"outbox","id":<oid>,expires_hours,max_downloads} → 200；
    显示名取 meta.name；state/phone_outbox/<oid>.bin|json 仍在；原始上传文件仍在
  * /f/<id> 页面 200；/f/<id>/download 200 且 sha256/大小与源一致；Cache-Control no-store
  * 8219 公网只读（匿名）也能打开/下载新来源；8219 带 token 无签名 POST → 403 E_READONLY；
    本机伪造 X-WB-Origin: public + token POST → 403 E_READONLY；8219 匿名 POST → 401
  * 坏 source / 坏 id（路径、大写、非 hex、数字）/ 不存在 / 目录/越界解析（单测已覆盖越界）→ 4xx 且不新增
  * 旧 {"inbox_name":...} 路径仍通过且原件照旧被移走；source 与 inbox_name 同时给时 source 生效、inbox 原件不动
  * 吊销后 /f/ 与 download → 410；purge 后副本删除
  * 2026-12-29 task-9：零残留断言改为「相对基线」——容忍测前既有的历史条目（如 2 条 revoked 的 vc92 apk 分享），
    断言测后 index/files 与测前既有集合完全一致、且本测试创建的条目/副本全部清除（不再要求 items==0）。
    测前基线只记录不判 FAIL（旧版在带历史残留的机器上必假 FAIL 4 项）。
  * 关联的 outbox 测试条目（phone_outbox.add_files 新建）与临时文件全部清理

用法：
  python scripts\\test_share_sources_20261229.py [--skip-public]
退出码：0 = 全部 PASS；1 = 有 FAIL。
token 只从 config.json 读进内存放进请求头，不打印、不写日志；输出不包含任何密钥。
"""
import argparse
import hashlib
import http.client as http_client
import json
import os
import re
import shutil
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG_PATH = ROOT / "config.json"
SHARE_DIR = ROOT / "state" / "share"
INBOX = SHARE_DIR / "inbox"
FILES = SHARE_DIR / "files"
INDEX = SHARE_DIR / "index.json"
OUTBOX_DIR = ROOT / "state" / "phone_outbox"
IMAGES_DIR = ROOT / "state" / "images"
PORT_LOCAL = 8210
PORT_PROXY = 8219
PUBLIC_BASE = "https://example.com"
SID_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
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
    def __init__(self, status, headers, body):
        self.status = status
        self.headers = headers
        self.body = body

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


def http(method, path, port=None, host="127.0.0.1", headers=None, body=None, timeout=40):
    hdrs = dict(headers or {})
    data = None
    if isinstance(body, (dict, list)):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    elif isinstance(body, str):
        data = body.encode("utf-8")
    elif isinstance(body, bytes):
        data = body
    conn = http_client.HTTPConnection(host, port=port, timeout=timeout)
    try:
        conn.request(method, path, body=data, headers=hdrs)
        r = conn.getresponse()
        raw = r.read()
        return Resp(r.status, {k.lower(): v for k, v in r.getheaders()}, raw)
    finally:
        try:
            conn.close()
        except Exception:
            pass


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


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
        d = json.loads(INDEX.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {"items": {}}
    except Exception:
        return {"items": {}}


def token():
    return str((json.loads(CFG_PATH.read_text(encoding="utf-8-sig")).get("auth") or {}).get("token") or "")


def files_now():
    try:
        return sorted(p.name for p in FILES.iterdir() if p.is_file())
    except Exception:
        return []


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(description="wb /api/share source=job|outbox 专项测试（真实服务）")
    ap.add_argument("--skip-public", action="store_true", help="跳过经 8219 公网代理的检查")
    args = ap.parse_args(argv)
    tok = token()
    if not tok:
        print("FAIL  读不到 config.json auth.token")
        return 1
    sys.path.insert(0, str(ROOT))
    import phone_outbox  # 仅用于新建/清理本测试自己的 outbox 条目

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

    tag = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    created_ids = []
    outbox_ids = []
    staged = []
    tmpdir = tempfile.mkdtemp(prefix="wbshare-src-")
    cleanup_errors = []

    def create(body, via_proxy=False, token_=True, raw=None, headers=None):
        fn = proxy if via_proxy else local
        if raw is not None:
            r = fn("POST", "/api/share", token_=token_, body=raw, headers=headers or {})
        else:
            r = fn("POST", "/api/share", token_=token_, body=body)
        j = r.json()
        if r.status == 200 and isinstance(j, dict) and j.get("ok") and j.get("id"):
            created_ids.append(j["id"])
        return r, j

    def idx_item(sid):
        return (read_index().get("items") or {}).get(sid) or {}

    def purge(sid):
        return local("DELETE", "/api/share/%s?purge=1" % sid, token_=True)

    try:
        # ============================================================ 0. 基线
        r = local("GET", "/api/health")
        check("基线：本机 8210 /api/health 200", r.status == 200 and (r.json() or {}).get("ok") is True, r.status)
        if not args.skip_public:
            r = proxy("GET", "/api/health")
            check("基线：8219 /api/health 200", r.status == 200, r.status)
        # ---- 相对基线（task-9）：记录测前既有条目/副本；既有残留不判 FAIL，只用于"测后无新增"对比 ----
        base_items_all = read_index().get("items") or {}
        base_item_ids = set(base_items_all.keys())
        base_files = files_now()
        base_files_set = set(base_files)
        print("INFO 测前既有 share：items=%d %s；files=%d %s（相对基线，不计入残留判定）"
              % (len(base_item_ids), sorted(base_item_ids)[:5], len(base_files), base_files[:5]))
        check("基线：share index 可读（items 为 dict）",
              isinstance(base_items_all, dict), type(base_items_all).__name__)

        # ============================================================ 1. 准备真实来源
        r = local("GET", "/api/images?limit=100&only_done=1", token_=True)
        imgs = (r.json() or {}).get("items") or []
        jid = None
        job_src = None
        for it in imgs:
            q = IMAGES_DIR / (str(it.get("id") or "") + ".png")
            if it.get("has_image") and it.get("id") and q.is_file():
                jid, job_src = str(it["id"]), q
                break
        check("选到一个有原图的真实 job（state/images/<jid>.png 存在）", bool(jid), "no job with image file")
        job_sha = sha256_file(job_src) if job_src else ""
        job_size = job_src.stat().st_size if job_src else 0

        src_bytes = b"wb-share-outbox-source-" + os.urandom(2048)
        src_sha = sha256_bytes(src_bytes)
        src_file = Path(tmpdir) / ("share-src-%s.txt" % tag)
        src_file.write_bytes(src_bytes)
        res = phone_outbox.add_files([str(src_file)], text="wb-share-sources test")
        oid = (res.get("sent") or [{}])[0].get("id") if res.get("ok") else None
        if oid:
            outbox_ids.append(oid)
        check("创建真实 outbox 条目（phone_outbox.add_files → ok）", bool(oid) and res.get("ok") is True, res.get("message"))
        outbox_bin = OUTBOX_DIR / (str(oid) + ".bin")
        outbox_meta = OUTBOX_DIR / (str(oid) + ".json")
        check("outbox 源文件就位（.bin + .json）",
              outbox_bin.is_file() and outbox_meta.is_file() and sha256_file(outbox_bin) == src_sha)

        # ============================================================ 2. source=job 创建
        r, j = create({"source": "job", "id": jid})
        sid_job = (j or {}).get("id") if r.status == 200 else None
        check("POST /api/share {source:job,id} → 200 ok", r.status == 200 and (j or {}).get("ok") is True,
              (r.status, r.text[:200]))
        check("job 分享返回 id/url/sha256/size（= 源文件）",
              bool(sid_job) and bool(SID_RE.fullmatch(sid_job or ""))
              and (j or {}).get("url") == PUBLIC_BASE + "/f/" + sid_job
              and (j or {}).get("sha256") == job_sha and (j or {}).get("size") == job_size,
              (sid_job, (j or {}).get("sha256"), job_sha))
        check("job 分享 name = wb-<jid>.png", (j or {}).get("name") == "wb-%s.png" % jid, (j or {}).get("name"))
        check("job 源文件仍在且 sha256 未变（未移动/未删除）",
              job_src.is_file() and sha256_file(job_src) == job_sha)

        # ============================================================ 3. source=outbox 创建
        r, j = create({"source": "outbox", "id": oid, "expires_hours": 1, "max_downloads": 3})
        sid_out = (j or {}).get("id") if r.status == 200 else None
        check("POST /api/share {source:outbox,id,...} → 200 ok", r.status == 200 and (j or {}).get("ok") is True,
              (r.status, r.text[:200]))
        check("outbox 分享返回 id/url/sha256/size（= outbox .bin）",
              bool(sid_out) and bool(SID_RE.fullmatch(sid_out or ""))
              and (j or {}).get("url") == PUBLIC_BASE + "/f/" + sid_out
              and (j or {}).get("sha256") == src_sha and (j or {}).get("size") == len(src_bytes),
              (sid_out, (j or {}).get("sha256"), src_sha))
        check("outbox 分享 name 用 meta.name 安全化", (j or {}).get("name") == src_file.name, (j or {}).get("name"))
        check("outbox 分享 expires_hours=1 / max_downloads=3 生效",
              float((j or {}).get("expires_hours") or 0) == 1.0 and (j or {}).get("max_downloads") == 3,
              ((j or {}).get("expires_hours"), (j or {}).get("max_downloads")))
        check("outbox 源文件仍在且未变（.bin sha256 一致、.json 仍在）",
              outbox_bin.is_file() and sha256_file(outbox_bin) == src_sha and outbox_meta.is_file())
        check("outbox 原始上传文件仍在（add_files 的源）", src_file.is_file() and sha256_file(src_file) == src_sha)

        # ============================================================ 4. index / 副本
        idx = read_index().get("items") or {}
        check("index 含 job/outbox 两条新分享", sid_job in idx and sid_out in idx, list(idx))
        check("index 条目不暴露本机路径",
              all("path" not in idx_item(s) and "file" not in idx_item(s)
                  and str(SHARE_DIR) not in json.dumps(idx_item(s), ensure_ascii=False)
                  for s in (sid_job, sid_out)))
        check("files/ 下有两条副本且 sha256 与源一致",
              (FILES / str(sid_job)).is_file() and sha256_file(FILES / str(sid_job)) == job_sha
              and (FILES / str(sid_out)).is_file() and sha256_file(FILES / str(sid_out)) == src_sha)

        # ============================================================ 5. /f/ 页面与下载
        for label, sid, sha, size in (("job", sid_job, job_sha, job_size),
                                      ("outbox", sid_out, src_sha, len(src_bytes))):
            r = local("GET", "/f/%s" % sid)
            hp = r.text
            check("%s 分享页 /f/<id>（无 token）→ 200 HTML 且含下载链接" % label,
                  r.status == 200 and "text/html" in r.ct() and ("/f/%s/download" % sid) in hp and "下载文件" in hp,
                  (r.status, r.ct()))
            r = local("GET", "/f/%s/download" % sid)
            check("%s 本机下载 → 200 且 sha256/大小与源一致" % label,
                  r.status == 200 and sha256_bytes(r.body) == sha and len(r.body) == size,
                  (r.status, len(r.body), sha256_bytes(r.body)[:12] if r.body else ""))
            check("%s 下载 Cache-Control: no-store（不走边缘缓存）" % label,
                  "no-store" in r.headers.get("cache-control", ""), r.headers.get("cache-control"))
            if not args.skip_public:
                r = proxy("GET", "/f/%s" % sid)
                check("%s 8219 公网匿名分享页 → 200" % label, r.status == 200, r.status)
                r = proxy("GET", "/f/%s/download" % sid)
                check("%s 8219 公网匿名下载 → 200 且 sha256 一致" % label,
                      r.status == 200 and sha256_bytes(r.body) == sha, (r.status, len(r.body)))

        # ============================================================ 6. 公网 only-token 仍只读
        r = proxy("POST", "/api/share", token_=True, body={"source": "job", "id": jid})
        jb = r.json() or {}
        check("8219 带 token 无签名 POST /api/share {source:job} → 403 E_READONLY",
              r.status == 403 and jb.get("error") == "E_READONLY", (r.status, r.text[:120]))
        r = proxy("POST", "/api/share", token_=True, body={"source": "outbox", "id": oid})
        jb = r.json() or {}
        check("8219 带 token 无签名 POST /api/share {source:outbox} → 403 E_READONLY",
              r.status == 403 and jb.get("error") == "E_READONLY", (r.status, r.text[:120]))
        r = local("POST", "/api/share", token_=True, headers={"X-WB-Origin": "public"},
                  body={"source": "job", "id": jid})
        jb = r.json() or {}
        check("本机伪造 X-WB-Origin: public + token POST {source:job} → 403 E_READONLY",
              r.status == 403 and jb.get("error") == "E_READONLY", (r.status, r.text[:120]))
        r = proxy("POST", "/api/share", body={"source": "outbox", "id": oid})
        check("8219 匿名 POST /api/share {source:outbox} → 401", r.status == 401, r.status)
        idx_after_reject = set((read_index().get("items") or {}).keys())
        check("公网拒写后 share index 未新增（= 测前既有 %d 条 + 本测试 2 条）" % len(base_item_ids),
              idx_after_reject == base_item_ids | {sid_job, sid_out},
              (len(idx_after_reject), sorted(idx_after_reject - base_item_ids - {sid_job, sid_out})))

        # ============================================================ 7. 坏请求全部拒绝
        bad_cases = [
            ({"source": "job", "id": "../%s" % jid}, 400, "E_BAD_ID", "job id 含路径穿越"),
            ({"source": "job", "id": "%s/../../config.json" % jid}, 400, "E_BAD_ID", "job id 含斜杠"),
            ({"source": "job", "id": jid.upper()}, 400, "E_BAD_ID", "job id 大写（非白名单）"),
            ({"source": "job", "id": "zzzzzzzz"}, 400, "E_BAD_ID", "job id 非十六进制"),
            ({"source": "job", "id": 123}, 400, "E_BAD_ID", "job id 非字符串"),
            ({"source": "outbox", "id": "../../etc/passwd"}, 400, "E_BAD_ID", "outbox id 路径穿越"),
            ({"source": "outbox", "id": "DEADBEEFDEAD"}, 400, "E_BAD_ID", "outbox id 大写"),
            ({"source": "job", "id": "deadbeefdeadbeef"}, 404, "E_NO_SOURCE", "不存在的 job"),
            ({"source": "outbox", "id": "deadbeefdead"}, 404, "E_NO_SOURCE", "不存在的 outbox"),
            ({"source": "inbox", "id": jid}, 400, "E_BAD_SOURCE", "source=inbox 不合法"),
            ({"source": "job"}, 400, "E_BAD_ID", "缺 id"),
            ({"id": jid}, 400, "E_BAD_NAME", "只有 id 没有 source → 仍走旧路径（缺 inbox_name）"),
        ]
        for body, st, code, name in bad_cases:
            r = local("POST", "/api/share", token_=True, body=body)
            jj = r.json() or {}
            check("坏请求被拒：%s → %d %s" % (name, st, code),
                  r.status == st and jj.get("error") == code, (r.status, jj.get("error")))
        r = local("POST", "/api/share", token_=True, body="{not json", headers={"Content-Type": "application/json"})
        check("坏 JSON → 400 E_BAD_JSON", r.status == 400 and (r.json() or {}).get("error") == "E_BAD_JSON",
              (r.status, r.text[:100]))
        idx_after_bad = set((read_index().get("items") or {}).keys())
        files_after_bad = set(files_now())
        check("坏请求全部被拒后无新增（index = 既有 %d + 2；files = 既有 %d + 2）"
              % (len(base_item_ids), len(base_files)),
              idx_after_bad == base_item_ids | {sid_job, sid_out}
              and files_after_bad == base_files_set | {str(sid_job), str(sid_out)},
              (len(idx_after_bad), sorted(idx_after_bad - base_item_ids),
               sorted(files_after_bad - base_files_set)))
        check("坏请求后 job/outbox 源文件仍在",
              job_src.is_file() and outbox_bin.is_file() and outbox_meta.is_file() and src_file.is_file())

        # ============================================================ 8. source 优先 + 旧 inbox_name 仍可用
        mixed_name = "mixed-%s.bin" % tag
        mixed_bytes = b"mixed-inbox-must-not-be-touched-" + os.urandom(32)
        INBOX.mkdir(parents=True, exist_ok=True)
        (INBOX / mixed_name).write_bytes(mixed_bytes)
        staged.append(mixed_name)
        r, j = create({"source": "job", "id": jid, "inbox_name": mixed_name})
        sid_mixed = (j or {}).get("id") if r.status == 200 else None
        check("source + inbox_name 同时给：source 生效（200，name=wb-<jid>.png）",
              r.status == 200 and (j or {}).get("name") == "wb-%s.png" % jid, (r.status, (j or {}).get("name")))
        check("source 生效时 inbox 同名原件未被读取/未被删除（仍在且内容未变）",
              (INBOX / mixed_name).is_file() and (INBOX / mixed_name).read_bytes() == mixed_bytes)
        if sid_mixed:
            purge(sid_mixed)
            if sid_mixed in created_ids:
                created_ids.remove(sid_mixed)

        legacy_name = "legacy-%s.bin" % tag
        legacy_bytes = b"legacy-inbox-payload-" + os.urandom(2048)
        legacy_sha = sha256_bytes(legacy_bytes)
        (INBOX / legacy_name).write_bytes(legacy_bytes)
        staged.append(legacy_name)
        r, j = create({"inbox_name": legacy_name})
        sid_leg = (j or {}).get("id") if r.status == 200 else None
        check("旧 {\"inbox_name\":...} 路径仍通过（200 + sha256/size 一致）",
              r.status == 200 and (j or {}).get("sha256") == legacy_sha and (j or {}).get("size") == len(legacy_bytes),
              (r.status, (j or {}).get("sha256")))
        check("旧 inbox_name 路径：索引落盘后原件照旧被移走（行为不变）", not (INBOX / legacy_name).exists())
        r = local("GET", "/f/%s" % sid_leg)
        check("旧路径分享页 200", r.status == 200, r.status)
        r = local("GET", "/f/%s/download" % sid_leg)
        check("旧路径下载 sha256 一致", r.status == 200 and sha256_bytes(r.body) == legacy_sha, r.status)

        # ============================================================ 9. 吊销 / purge
        r = local("DELETE", "/api/share/%s" % sid_job, token_=True)
        jd = r.json() or {}
        check("DELETE /api/share/<job 分享 id>（owner 吊销）→ 200 revoked=true",
              r.status == 200 and jd.get("ok") is True and jd.get("revoked") is True, (r.status, jd))
        r = local("GET", "/f/%s" % sid_job)
        check("吊销后 /f/<job id> → 410", r.status == 410, r.status)
        r = local("GET", "/f/%s/download" % sid_job)
        check("吊销后 /f/<job id>/download → 410", r.status == 410, r.status)
        check("吊销后 job 源文件仍在（吊销只动分享副本）", job_src.is_file() and sha256_file(job_src) == job_sha)

        r = purge(sid_job)
        check("DELETE /api/share/<job id>?purge=1 → 200 purged=true",
              r.status == 200 and (r.json() or {}).get("purged") is True, (r.status, r.text[:120]))
        r = purge(sid_out)
        check("DELETE /api/share/<outbox id>?purge=1 → 200 purged=true",
              r.status == 200 and (r.json() or {}).get("purged") is True, (r.status, r.text[:120]))
        check("purge 后 index 不再含这两条、files 副本已删",
              sid_job not in (read_index().get("items") or {}) and sid_out not in (read_index().get("items") or {})
              and not (FILES / str(sid_job)).exists() and not (FILES / str(sid_out)).exists())

        # ============================================================ 10. 测后清理
        for sid in list(created_ids):
            try:
                r = purge(sid)
                if r.status not in (200, 404):
                    cleanup_errors.append((sid, r.status))
            except Exception as e:
                cleanup_errors.append((sid, repr(e)))
        created_ids = []
        for o in list(outbox_ids):
            try:
                phone_outbox.delete(o)
            except Exception as e:
                cleanup_errors.append(("outbox:" + str(o), repr(e)))
        for name in staged:
            try:
                p = INBOX / name
                if p.exists():
                    p.unlink()
            except Exception as e:
                cleanup_errors.append(("inbox:" + name, repr(e)))
        check("清理动作无报错（purge / outbox.delete / inbox 暂存）", not cleanup_errors, cleanup_errors)

        # ============================================================ 11. 零残留
        items_left = read_index().get("items") or {}
        files_left = files_now()
        leftover_ids = sorted(set(items_left.keys()) - base_item_ids)
        leftover_files = sorted(set(files_left) - base_files_set)
        check("清理后 share index 无新增残留（仅剩测前既有 %d 条）" % len(base_item_ids),
              not leftover_ids and base_item_ids.issubset(set(items_left.keys())),
              (len(items_left), "leftover_new=" + str(leftover_ids)))
        check("清理后 state/share/files/ 无新增残留（与测前既有 %d 个一致）" % len(base_files),
              set(files_left) == base_files_set,
              ("leftover_new=" + str(leftover_files), "missing_base=" + str(sorted(base_files_set - set(files_left)))))
        check("清理后 outbox 测试条目已删除（bin/json 均不存在）",
              not (OUTBOX_DIR / (str(oid) + ".bin")).exists() and not (OUTBOX_DIR / (str(oid) + ".json")).exists())
        check("测后 job 源文件仍在且 sha256 未变", job_src.is_file() and sha256_file(job_src) == job_sha)
        check("测后原始上传临时文件仍在（只读）", src_file.is_file() and sha256_file(src_file) == src_sha)
    finally:
        for sid in list(created_ids):
            try:
                purge(sid)
            except Exception:
                pass
        for o in list(outbox_ids):
            try:
                phone_outbox.delete(o)
            except Exception:
                pass
        try:
            shutil.rmtree(tmpdir, ignore_errors=True)
        except Exception:
            pass

    passed = sum(1 for _, ok in RESULTS if ok)
    failed = len(RESULTS) - passed
    print("\n==== share-sources 汇总：PASS %d / FAIL %d ====" % (passed, failed))
    if failed:
        print("失败项：")
        for name, ok in RESULTS:
            if not ok:
                print(" - " + name)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
