#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""share_file.py —— 把文件发布为 example.com 的 /f/<id> 分享链接（2026-12-28）。

用法（在任意目录）：
  python <WB_ROOT>\\scripts\\share_file.py <文件路径>
  ... share_file.py <文件路径> --expires-hours 24 --max-downloads 5
  ... share_file.py --list
  ... share_file.py --revoke <id>            # 吊销并删除副本（记录保留，之后 410）
  ... share_file.py --revoke <id> --purge    # 连同元数据彻底删除（测试清理用）

做什么：
  1. 复制 <文件> 到 <wb_pcapi>/state/share/inbox/<basename>（仅 basename，不带目录）；
  2. 读 config.json 的 auth.token 放进请求头（只在内存里，绝不打印/落盘）；
  3. 调本机 http://127.0.0.1:8210/api/share（owner 通道，无公网来源头）；
  4. 打印分享链接 https://example.com/f/<id>。

环境变量：WB_LOCAL_BASE（默认 http://127.0.0.1:8210）、WB_PUBLIC_BASE（仅展示，服务端为准）。
只用标准库；不依赖 aiohttp/requests。
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CFG_PATH = ROOT / "config.json"
INBOX = ROOT / "state" / "share" / "inbox"
LOCAL_BASE = (os.environ.get("WB_LOCAL_BASE") or "http://127.0.0.1:8210").rstrip("/")

MAX_BYTES = 2 * 1024 ** 3          # 与 wb_share.MAX_FILE_BYTES 一致
MAX_EXPIRES_HOURS = 720.0
MAX_DOWNLOADS = 1000
NAME_MAX = 160
_WIN_RESERVED = {"con", "prn", "aux", "nul",
                 "com1", "com2", "com3", "com4", "com5", "com6", "com7", "com8", "com9",
                 "lpt1", "lpt2", "lpt3", "lpt4", "lpt5", "lpt6", "lpt7", "lpt8", "lpt9"}


def _utf8_stdio():
    for s in ("stdout", "stderr"):
        try:
            getattr(sys, s).reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _die(msg, code=1):
    print("✗ " + msg, file=sys.stderr)
    sys.exit(code)


def _token():
    """从 config.json 读 token —— 只放内存，任何错误信息都不带它。"""
    try:
        cfg = json.loads(CFG_PATH.read_text(encoding="utf-8-sig"))
        tok = str((cfg.get("auth") or {}).get("token") or "").strip()
    except Exception as e:
        raise RuntimeError("读 config.json 失败：%s" % type(e).__name__)
    if not tok:
        raise RuntimeError("config.json 里没有 auth.token")
    return tok


def _request(method, path, payload=None, timeout=60):
    """本机 owner 请求。返回 (status, json_or_text)；HTTP 错误也返回，不抛。"""
    url = LOCAL_BASE + path
    data = None
    headers = {"X-WB-Token": _token(), "Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            try:
                return r.status, json.loads(raw)
            except Exception:
                return r.status, raw
    except urllib.error.HTTPError as e:
        raw = ""
        try:
            raw = e.read().decode("utf-8", "replace")
        except Exception:
            pass
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw
    except urllib.error.URLError as e:
        raise RuntimeError("连不上本机 wb_api（%s）：%s" % (LOCAL_BASE, getattr(e, "reason", e)))
    except Exception as e:
        raise RuntimeError("请求本机 wb_api 失败：%s" % type(e).__name__)


def _api_error(status, body):
    if isinstance(body, dict):
        return "HTTP %s %s：%s" % (status, body.get("error") or "", body.get("message") or "")
    return "HTTP %s：%s" % (status, str(body)[:200])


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
    sec = int(sec)
    if sec <= 0:
        return "已过期"
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m = rem // 60
    if d:
        return "%d 天 %d 小时" % (d, h)
    if h:
        return "%d 小时 %d 分" % (h, m)
    return "%d 分" % m


def _check_name(name):
    if not name:
        _die("文件名不能为空")
    if len(name) > NAME_MAX:
        _die("文件名太长（最多 %d 字符）" % NAME_MAX)
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in name):
        _die("文件名含控制字符")
    if "/" in name or "\\" in name or ":" in name:
        _die("只能分享单个文件名，不能带路径/冒号")
    if name in (".", "..") or ".." in name:
        _die("文件名不能包含 ..")
    if name.endswith(".") or name.endswith(" "):
        _die("文件名不能以点或空格结尾")
    if name.split(".", 1)[0].lower() in _WIN_RESERVED:
        _die("文件名是 Windows 保留设备名")
    return name


def cmd_share(args):
    src = Path(args.path)
    if not src.exists():
        _die("文件不存在：%s" % src)
    if not src.is_file():
        _die("不是普通文件：%s" % src)
    name = _check_name(src.name)
    size = src.stat().st_size
    if size > MAX_BYTES:
        _die("文件 %s 超过 2 GiB 上限" % _fmt_size(size))
    eh = float(args.expires_hours)
    md = int(args.max_downloads)
    if eh <= 0:
        _die("--expires-hours 必须大于 0")
    if md < 1:
        _die("--max-downloads 至少为 1")
    if eh > MAX_EXPIRES_HOURS:
        print("提示：--expires-hours %.1f 超过上限，服务端会夹到 %.0f 小时（30 天）" % (eh, MAX_EXPIRES_HOURS))
    if md > MAX_DOWNLOADS:
        print("提示：--max-downloads %d 超过上限，服务端会夹到 %d" % (md, MAX_DOWNLOADS))

    INBOX.mkdir(parents=True, exist_ok=True)
    target = INBOX / name
    stage = INBOX / (".stage-%s.tmp" % uuid.uuid4().hex)
    try:
        with open(src, "rb") as fsrc, open(stage, "wb") as fdst:
            while True:
                buf = fsrc.read(1024 * 1024)
                if not buf:
                    break
                fdst.write(buf)
        os.replace(str(stage), str(target))
    except Exception as e:
        try:
            if stage.exists():
                stage.unlink()
        except Exception:
            pass
        _die("复制到 inbox 失败：%s" % type(e).__name__)

    try:
        status, body = _request("POST", "/api/share",
                                {"inbox_name": name, "expires_hours": eh, "max_downloads": md})
    except RuntimeError as e:
        _remove_quiet(target)
        _die(str(e))
    if status != 200 or not isinstance(body, dict) or not body.get("ok"):
        _remove_quiet(target)
        _die("创建分享失败：" + _api_error(status, body))

    print("已创建分享")
    print("  文件   : %s" % body.get("name"))
    print("  大小   : %s" % _fmt_size(body.get("size")))
    print("  ID     : %s" % body.get("id"))
    print("  链接   : %s" % body.get("url"))
    print("  到期   : %s（剩余 %s）" % (_fmt_ts(body.get("expires_at")),
                                     _fmt_left(float(body.get("expires_at") or 0) - time.time())))
    print("  次数   : 最多 %s 次" % body.get("max_downloads"))
    print("  SHA-256: %s" % body.get("sha256"))
    print(body.get("url"))


def _remove_quiet(p):
    try:
        if p.is_file():
            p.unlink()
    except Exception:
        pass


def cmd_list(_args):
    try:
        status, body = _request("GET", "/api/share/list")
    except RuntimeError as e:
        _die(str(e))
    if status != 200 or not isinstance(body, dict) or not body.get("ok"):
        _die("读取列表失败：" + _api_error(status, body))
    items = body.get("items") or []
    if not items:
        print("（还没有分享）")
        return
    now = time.time()
    print("%-24s  %-8s  %-11s  %-9s  %-19s  %s" % ("ID", "大小", "下载", "状态", "到期", "名称"))
    for it in items:
        if it.get("revoked"):
            state = "已吊销"
        elif it.get("expired"):
            state = "已过期"
        elif it.get("exhausted"):
            state = "次数用尽"
        else:
            state = "有效"
        left = float(it.get("expires_at") or 0) - now
        print("%-24s  %-8s  %-11s  %-9s  %-19s  %s" % (
            it.get("id"), _fmt_size(it.get("size")),
            "%s/%s" % (it.get("downloads"), it.get("max_downloads")),
            state, _fmt_ts(it.get("expires_at")), it.get("name")))
        if state == "有效":
            print("%-24s  %s" % ("", "剩余 %s" % _fmt_left(left)))
    print("共 %d 条" % len(items))


def cmd_revoke(args):
    sid = str(args.revoke or "").strip()
    if not sid:
        _die("--revoke 需要分享 id")
    path = "/api/share/" + urllib.parse.quote(sid, safe="")
    if args.purge:
        path += "?purge=1"
    try:
        status, body = _request("DELETE", path)
    except RuntimeError as e:
        _die(str(e))
    if status != 200 or not isinstance(body, dict) or not body.get("ok"):
        _die("吊销失败：" + _api_error(status, body))
    print(("已彻底删除 %s" if body.get("purged") else "已吊销 %s") % sid)


def main(argv=None):
    _utf8_stdio()
    ap = argparse.ArgumentParser(
        prog="share_file.py",
        description="把文件发布为 example.com 的 /f/<id> 分享链接（仅本机 owner 可用）")
    ap.add_argument("path", nargs="?", help="要分享的文件（只取文件名，不带目录）")
    ap.add_argument("--expires-hours", type=float, default=168.0, help="有效小时数，默认 168（7 天），上限 720")
    ap.add_argument("--max-downloads", type=int, default=50, help="最多下载次数，默认 50，上限 1000")
    ap.add_argument("--list", action="store_true", help="列出已有分享")
    ap.add_argument("--revoke", metavar="ID", help="吊销某个分享（删除副本）")
    ap.add_argument("--purge", action="store_true", help="与 --revoke 合用：连同元数据彻底删除")
    args = ap.parse_args(argv)
    if args.list and args.revoke:
        ap.error("--list 与 --revoke 不能同时用")
    if args.list or args.revoke:
        if args.path:
            ap.error("--list / --revoke 不能同时给文件路径")
        if args.list:
            cmd_list(args)
        else:
            cmd_revoke(args)
        return 0
    if not args.path:
        ap.error("需要文件路径，或 --list / --revoke <id>")
    cmd_share(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
