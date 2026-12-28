#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""PC → 手机 发文件（单文件 ≤30MB）。

2026-12-18 起默认通道 = **私人工作台 App「文件」页**（phone_outbox → 手机壳 /api/pc/outbox*）：
    文件复制进 state/phone_outbox/，模型回复完 App 的「文件」页签就会出现（带预览/保存），
    新到还会发系统通知；不依赖飞书。
旧通道飞书仍保留：CLI 加 --feishu，或直接调 send_paths_feishu(paths, text)（手机装了飞书时秒到）。

用法:
    python tools/to_phone.py 路径 [路径 ...]            # 默认发到私人工作台
    python tools/to_phone.py --text "说明一句" a.jpg
    python tools/to_phone.py --no-text a.jpg
    python tools/to_phone.py --feishu a.jpg             # 老通道：发飞书

规则:
    ≤30MB（两种通道同一条上限），任一不合格整批不发
    jpg/jpeg/png/webp/gif 且 ≤10MB → kind=image（App 里直接显示预览）；其它 kind=file
"""
import json
import os
import ssl
import sys
import time
import urllib.error
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

ssl._create_default_https_context = ssl._create_unverified_context

CFG = "<KB_DIR>/scripts/feishu_config.json"
OPEN_ID = "<FEISHU_OPEN_ID>"
API = "https://open.feishu.cn/open-apis"
MAX_MB = 30.0
IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")
IMG_INLINE_MB = 10.0


def get_token():
    cfg = json.load(open(CFG, encoding="utf-8"))
    app_id = cfg["app_id"]
    app_secret = cfg["app_secret"]
    body = json.dumps({"app_id": app_id, "app_secret": app_secret}).encode()
    req = urllib.request.Request(
        API + "/auth/v3/tenant_access_token/internal", data=body,
        headers={"Content-Type": "application/json"})
    js = json.loads(urllib.request.urlopen(req, timeout=20).read())
    tok = js.get("tenant_access_token", "")
    if not tok:
        raise Exception("取 token 失败: " + str(js))
    return tok


def _post(path, tok, body, ctype):
    """返回 (http_status, 响应字典)。飞书超限时给的是裸 400，必须在这里接住。"""
    req = urllib.request.Request(API + path, data=body, headers={
        "Authorization": "Bearer " + tok, "Content-Type": ctype})
    try:
        r = urllib.request.urlopen(req, timeout=180)
        return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        raw = ""
        try:
            raw = e.read().decode("utf-8", "ignore")[:300]
        except Exception:
            pass
        return e.code, {"code": -1, "msg": "HTTP %s %s" % (e.code, raw)}


def upload_image(tok, path):
    boundary = "----ToPhoneBoundary7MA4YW"
    fn = os.path.basename(path)
    data = open(path, "rb").read()
    p = ["--" + boundary,
         'Content-Disposition: form-data; name="image_type"', "", "message",
         "--" + boundary,
         'Content-Disposition: form-data; name="image"; filename="' + fn + '"',
         "Content-Type: image/jpeg", "", ""]
    body = "\r\n".join(p).encode("utf-8") + data + b"\r\n--" + boundary.encode() + b"--\r\n"
    st, js = _post("/im/v1/images", tok, body,
                   "multipart/form-data; boundary=" + boundary)
    if js.get("code") != 0:
        raise Exception("upload_image HTTP %s %s" % (st, js))
    return js["data"]["image_key"]


def upload_file(tok, path):
    boundary = "----ToPhoneBoundary7MA4YW"
    fn = os.path.basename(path)
    data = open(path, "rb").read()
    p = ["--" + boundary,
         'Content-Disposition: form-data; name="file_type"', "", "stream",
         "--" + boundary,
         'Content-Disposition: form-data; name="file_name"', "", fn,
         "--" + boundary,
         'Content-Disposition: form-data; name="file"; filename="' + fn + '"',
         "Content-Type: application/octet-stream", "", ""]
    body = "\r\n".join(p).encode("utf-8") + data + b"\r\n--" + boundary.encode() + b"--\r\n"
    st, js = _post("/im/v1/files", tok, body,
                   "multipart/form-data; boundary=" + boundary)
    if js.get("code") != 0:
        raise Exception("upload_file HTTP %s %s" % (st, js))
    return js["data"]["file_key"]


def send_msg(tok, text=None, img_key=None, file_key=None):
    if img_key:
        mt, content = "image", json.dumps({"image_key": img_key})
    elif file_key:
        mt, content = "file", json.dumps({"file_key": file_key})
    else:
        mt, content = "text", json.dumps({"text": text})
    body = json.dumps({"receive_id": OPEN_ID, "msg_type": mt,
                       "content": content}).encode()
    st, js = _post("/im/v1/messages?receive_id_type=open_id", tok, body,
                   "application/json")
    return js


def send_paths(paths, text=None):
    """把一批本机文件放进**私人工作台 App 的「文件」页**（默认通道；单文件 ≤30MB）。

    实际存储在 phone_outbox（state/phone_outbox），由 wb_api 的 /api/outbox* 暴露，
    手机壳新增的 /api/pc/outbox* 代理来取。复制件与源文件解耦：模型发完再改/删源文件不影响。
    不抛异常；返回结构化 dict，ok 只在全部成功时 True；至少一个文件不合格 → 整批不发。
    """
    try:
        import phone_outbox
        return phone_outbox.add_files(paths, text=text)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "total": len(list(paths or [])), "sent": [], "failed": [],
                "text_sent": None, "refused": False, "channel": "app",
                "message": "写入工作台出件箱失败：%s" % str(e)[:200]}


def send_paths_feishu(paths, text=None):
    """把一批本地文件发到手机（飞书旧通道）。不抛异常，返回结构化 dict。

    res = {"ok": bool, "total": n, "sent": [...], "failed": [...],
           "text_sent": bool|None, "message": str, "refused": bool}
    规则：先整批校验（存在 + ≤30MB），任一不合格整批不发（避免半投递）。
    """
    res = {"ok": False, "total": 0, "sent": [], "failed": [],
           "text_sent": None, "message": "", "refused": False, "channel": "feishu"}
    items = [str(p) for p in (paths or []) if str(p or "").strip()]
    res["total"] = len(items)
    if not items:
        res["message"] = "没有给文件路径"
        return res

    bad = []
    for p in items:
        if not os.path.isfile(p):
            bad.append({"path": p, "name": os.path.basename(p), "why": "不存在"})
        elif os.path.getsize(p) / 1048576.0 > MAX_MB:
            bad.append({"path": p, "name": os.path.basename(p),
                        "why": "%.1fMB 超过飞书 30MB 上限" % (os.path.getsize(p) / 1048576.0)})
    if bad:
        res["failed"] = bad
        res["refused"] = True
        res["message"] = "整批未发：%d 个文件不存在或超过 30MB" % len(bad)
        return res

    try:
        tok = get_token()
    except Exception as e:
        res["message"] = "飞书取 token 失败：%s" % e
        return res

    if text:
        try:
            r = send_msg(tok, text=text)
            res["text_sent"] = (r.get("code") == 0)
        except Exception as e:
            res["text_sent"] = False
            res["text_error"] = str(e)[:200]
        time.sleep(1)

    for p in items:
        fn = os.path.basename(p)
        mb = round(os.path.getsize(p) / 1048576.0, 2)
        ext = os.path.splitext(fn)[1].lower()
        try:
            if ext in IMG_EXT and mb <= IMG_INLINE_MB:
                r = send_msg(tok, img_key=upload_image(tok, p))
                tag = "img"
            else:
                r = send_msg(tok, file_key=upload_file(tok, p))
                tag = "file"
            code = r.get("code")
            if code == 0:
                res["sent"].append({"path": p, "name": fn, "mb": mb, "mode": tag})
            else:
                res["failed"].append({"path": p, "name": fn, "why": "code=%s msg=%s" % (code, r.get("msg"))})
        except Exception as e:
            res["failed"].append({"path": p, "name": fn, "why": str(e)[:200]})
        time.sleep(1)

    res["ok"] = (len(res["sent"]) == len(items)) and not res["failed"]
    res["message"] = "送达 %d/%d" % (len(res["sent"]), len(items))
    return res


def main():
    args = sys.argv[1:]
    text = None
    feishu = False
    while args and args[0] in ("--no-text", "--text", "--feishu"):
        a = args.pop(0)
        if a == "--feishu":
            feishu = True
        elif a == "--text":
            text = args.pop(0) if args else None
    if not args:
        print("用法: python tools/to_phone.py [--text 标题] [--feishu] <文件> [...]")
        return 2

    res = send_paths_feishu(args, text=text) if feishu else send_paths(args, text=text)
    if res.get("refused"):
        for b in res["failed"]:
            print("拒绝 %s : %s" % (b["path"], b["why"]))
        return 3
    if res["total"] and not res["sent"] and not res["failed"] and not res.get("ok"):
        print(res.get("message"))
        return 1
    if res.get("channel") == "app":
        for it in res["sent"]:
            print("%-4s %-40s %5.1fMB id=%s" % (it.get("kind"), it["name"], it["mb"], it["id"]), flush=True)
        for it in res["failed"]:
            print("FAIL %-40s %s" % (it.get("name") or it.get("path"), it.get("why")), flush=True)
        print("=== %s ===" % res.get("message", ""), flush=True)
        return 0 if res["ok"] else 1
    if text is not None:
        print("OK 文字 code=%s" % (0 if res.get("text_sent") else "FAIL"), flush=True)
    for it in res["sent"]:
        print("%-4s %-40s %5.1fMB code=0" % (it["mode"], it["name"], it["mb"]), flush=True)
    for it in res["failed"]:
        print("FAIL %-40s %s" % (it.get("name") or it.get("path"), it.get("why")), flush=True)
    print("=== 送达 %d/%d ===" % (len(res["sent"]), res["total"]), flush=True)
    return 0 if res["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
