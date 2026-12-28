#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PC -> VPS 断机只读快照推送（wb-vps-snapshot/v1）。

做什么
------
1. 在本机读数据：GET http://127.0.0.1:8210/api/brief（token 内存读 config.json）
   失败时退回读 daily-news 数据文件；持仓用 tools.t_read_holdings()，
   失败时退回读同一份 holdings.json（只读）。
2. 渲染自包含 index.html（无外部 CDN/JS/CSS，深色，移动端友好，中文）
   和 snapshot.json（结构化最小集，不含 token / 本机路径）。
3. 加文件锁防重入；经 SSH 把两个文件原子替换到 VPS 静态目录
   /var/www/wb-snapshot/<slug>/（stdin 传内容，先写 *.tmp 再 mv）。
4. 日志 logs/vps_snapshot.log 只记：时间 / ok / 字节数 / 条目数 / 耗时 / 错误摘要。

设计约束
--------
* 数据源永远是 PC；VPS 只保存 PC 推来的只读副本，不做第二数据源。
* 单块数据缺失 → 页面明确写「该项暂缺」；全部数据块都缺失 → 不覆盖旧快照并退出 1。
* 文件大小上限 500KB；渲染后、推送前都检查 token 原值是否泄漏，出现即中止。
* 退出码：0 = 推送成功（或另一个实例正在跑，本次跳过）；1 = 失败。

用法
----
    python scripts\\vps_snapshot_push.py            # 正常推送
    python scripts\\vps_snapshot_push.py --no-push  # 只在本机渲染，不 SSH
"""
from __future__ import annotations

import hashlib
import html
import io
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime

try:  # Python 3.10 有 zoneinfo；没有也能退回系统时区
    from datetime import timezone  # noqa: F401
except Exception:  # pragma: no cover
    pass

# ------------------------------------------------------------------ 常量 / 路径
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOME = os.path.expanduser("~")
CONFIG_PATH = os.path.join(BASE_DIR, "config.json")
OPS_PATH = os.path.join(BASE_DIR, "state", "vps_ops.json")
STATE_DIR = os.path.join(BASE_DIR, "state")
LOCAL_OUT_DIR = os.path.join(STATE_DIR, "vps_snapshot")
LOCK_PATH = os.path.join(STATE_DIR, "vps_snapshot.lock")
LOG_PATH = os.path.join(BASE_DIR, "logs", "vps_snapshot.log")

SSH_EXE = r"C:\Windows\System32\OpenSSH\ssh.exe"
VPS_HOST = "203.0.113.10"
VPS_USER = "root"
DEFAULT_SLUG = "38926ea39ccfe41bb848"
DEFAULT_ROOT = "/var/www/wb-snapshot"

# 本机数据源（只读）
BRIEF_DIR = os.path.join(HOME, "projects", "daily-news")
BRIEF_NEWS_FILE = os.path.join(BRIEF_DIR, "workbench_news.json")
BRIEF_GH_FILE = os.path.join(BRIEF_DIR, "github_trending.json")
HOLDINGS_FILE = os.path.join(HOME, ".dsh", "finwatch", "holdings.json")
LIVE_FILE = os.path.join(HOME, "projects", "investment-os", "contracts", "finhub-live.json")

MAX_BYTES = 500 * 1024
API_TIMEOUT = 8
SSH_TIMEOUT = 45
LOG_MAX_BYTES = 512 * 1024

# 运行时状态（仅内存）
_TOKEN = ""
_NOW = None


class SnapshotError(RuntimeError):
    """可预期失败：消息会被脱敏后写日志，不含敏感数据。"""


# ------------------------------------------------------------------ 基础工具
def _num(v):
    try:
        if v is None or isinstance(v, bool):
            return None
        return float(v)
    except Exception:
        return None


def _int(v):
    try:
        if v is None or isinstance(v, bool):
            return None
        return int(v)
    except Exception:
        return None


def _r2(v):
    n = _num(v)
    return None if n is None else round(n, 2)


def _read_json_file(path):
    try:
        with io.open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


_PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:\\[^\s，。；;、）)\]】\"']+"),
    re.compile(r"[A-Za-z]:/[^\s，。；;、）)\]】\"']+"),
    re.compile(r"~[/\\][^\s，。；;、）)\]】\"']+"),
    re.compile(r"(?<![\w:])/(?:var|home|etc|root|usr|tmp|opt|srv)/[^\s，。；;、）)\]】\"']+"),
]
_PLACEHOLDER = "[已隐去]"


def _redact_text(s):
    """把 token 原值和本机/系统路径替换掉（用于所有要展示或写日志的文本）。"""
    s = str(s if s is not None else "")
    if _TOKEN:
        s = s.replace(_TOKEN, _PLACEHOLDER)
    for rx in _PATH_PATTERNS:
        s = rx.sub(_PLACEHOLDER, s)
    return s


def _clean(s, maxlen=400):
    """规范化外部文本：控制字符、路径脱敏、截断。之后输出前还必须 HTML 转义。"""
    s = str(s if s is not None else "")
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = "".join(ch if (ch in "\n\t" or ord(ch) >= 32) else " " for ch in s)
    s = "\n".join(line.rstrip() for line in s.split("\n"))
    s = re.sub(r"\n{3,}", "\n\n", s).strip()
    s = _redact_text(s)
    if len(s) > maxlen:
        s = s[: maxlen - 1].rstrip() + "…"
    return s


def _err_summary(exc):
    """异常 → 一行脱敏摘要（不写堆栈、不写文件路径、不带 token）。"""
    name = type(exc).__name__
    try:
        msg = str(exc)
    except Exception:
        msg = ""
    msg = _redact_text(msg)
    msg = re.sub(r"\s+", " ", msg).strip()
    # 本机 / VPS 目录结构一律不写进日志
    msg = re.sub(r"/var/www/[^\s'\"，。；]*", "[vps-path]", msg)
    out = ("%s: %s" % (name, msg)) if msg else name
    return out[:220]


def _now_local():
    return datetime.now().astimezone()


def _fmt_offset(dt):
    off = dt.utcoffset()
    if off is None:
        return "本地时间"
    total = int(off.total_seconds())
    sign = "+" if total >= 0 else "-"
    total = abs(total)
    return "UTC%s%02d:%02d" % (sign, total // 3600, (total % 3600) // 60)


def _fmt_epoch(epoch):
    try:
        return datetime.fromtimestamp(float(epoch)).astimezone()
    except Exception:
        return datetime.now().astimezone()


# ------------------------------------------------------------------ 日志
def _append_log(line):
    """追加一行日志；超过 512KB 时只保留最近 200 行，防无限增长。"""
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > LOG_MAX_BYTES:
            with io.open(LOG_PATH, encoding="utf-8", errors="replace") as f:
                tail = f.read().splitlines()[-200:]
            tmp = LOG_PATH + ".trim"
            with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(tail) + "\n")
                f.write(line + "\n")
            os.replace(tmp, LOG_PATH)
            return
        with io.open(LOG_PATH, "a", encoding="utf-8", newline="\n") as f:
            f.write(line + "\n")
    except Exception:
        # 日志写失败不影响推送结果，但 stdout（手动跑时）仍由调用方打印
        pass


def _log(ok, **kv):
    parts = [_NOW.strftime("%Y-%m-%dT%H:%M:%S%z") if _NOW else "", "ok=%d" % (1 if ok else 0)]
    for k in ("pushed", "dry", "skipped", "bytes", "news", "gh", "qis", "platforms", "rows",
              "missing", "elapsed", "err"):
        if k in kv and kv[k] is not None and kv[k] != "":
            v = kv[k]
            if k == "err":
                v = str(v).replace("\n", " ").replace("\r", " ")[:240]
            parts.append("%s=%s" % (k, v))
    line = " ".join(p for p in parts if p)
    _append_log(line)
    try:
        print(line)
    except Exception:
        pass
    return line


# ------------------------------------------------------------------ 文件锁（防重入）
class RunLock(object):
    """跨进程非阻塞文件锁；进程退出（含被杀）时由操作系统自动释放，无陈旧锁问题。"""

    def __init__(self, path):
        self.path = path
        self.f = None

    def acquire(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, "a+b")
        if os.name == "nt":
            import msvcrt
            self.f.seek(0, os.SEEK_END)
            if self.f.tell() == 0:
                self.f.write(b"0")
                self.f.flush()
            self.f.seek(0)
            try:
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                self.f.close()
                self.f = None
                return False
        else:  # pragma: no cover - Windows 生产环境
            import fcntl
            try:
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self.f.close()
                self.f = None
                return False
        return True

    def release(self):
        if self.f is None:
            return
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            else:  # pragma: no cover
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_UN)
        except Exception:
            pass
        try:
            self.f.close()
        except Exception:
            pass
        self.f = None


# ------------------------------------------------------------------ 配置 / 数据采集
def _load_config():
    cfg = _read_json_file(CONFIG_PATH)
    if not isinstance(cfg, dict):
        return {}, ""
    token = str((cfg.get("auth") or {}).get("token") or "") if isinstance(cfg.get("auth"), dict) else ""
    return cfg, token


def _load_ops():
    ops = _read_json_file(OPS_PATH)
    if not isinstance(ops, dict):
        ops = {}
    slug = str(ops.get("snapshot_slug") or DEFAULT_SLUG).strip()
    if not re.fullmatch(r"[0-9a-f]{8,64}", slug or ""):
        slug = DEFAULT_SLUG
    root = str(ops.get("vps_snapshot_root") or DEFAULT_ROOT).rstrip("/")
    if not root.startswith("/var/www/"):
        root = DEFAULT_ROOT
    host = str(ops.get("vps_host") or VPS_HOST).strip() or VPS_HOST
    url_base = str(ops.get("snapshot_url_base") or "").strip()
    return {"slug": slug, "root": root, "host": host, "url_base": url_base}


def _api_port(cfg):
    srv = cfg.get("server") if isinstance(cfg.get("server"), dict) else {}
    port = _int(srv.get("port"))
    return port if port and 0 < port < 65536 else 8210


def collect_brief(cfg, token):
    """返回 (data|None, source, err)。先走本机 /api/brief，失败退回读数据文件。"""
    port = _api_port(cfg)
    api_err = ""
    if token:
        try:
            url = "http://127.0.0.1:%d/api/brief" % port
            req = urllib.request.Request(url, headers={"X-WB-Token": token, "Accept": "application/json"})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=API_TIMEOUT) as resp:
                if getattr(resp, "status", 200) == 200:
                    data = json.loads(resp.read().decode("utf-8", "replace"))
                    if isinstance(data, dict) and (data.get("news") or data.get("trending") or data.get("qis")):
                        return data, "api", ""
                    api_err = "api-empty"
                else:
                    api_err = "api-http-%s" % getattr(resp, "status", "?")
        except Exception as e:
            api_err = "api-" + type(e).__name__
    else:
        api_err = "no-token"

    # 回退：直接读 daily-news 的两份 JSON（与 /api/brief 同源）
    news = _read_json_file(BRIEF_NEWS_FILE)
    gh = _read_json_file(BRIEF_GH_FILE)
    if isinstance(news, dict) or isinstance(gh, dict):
        news = news if isinstance(news, dict) else None
        gh = gh if isinstance(gh, dict) else None
        try:
            basis = json.dumps({"news": news, "trending": gh}, sort_keys=True, ensure_ascii=False, default=str)
            ver = "file-" + hashlib.sha1(basis.encode("utf-8")).hexdigest()[:8]
        except Exception:
            ver = "file"
        data = {
            "ok": bool(news or gh),
            "news": news,
            "trending": gh,
            "qis": None,
            "errors": [],
            "generatedAt": _NOW.strftime("%Y-%m-%d %H:%M:%S"),
            "ver": ver,
        }
        return data, "file", ""
    return None, "none", api_err or "unavailable"


def _read_live():
    live = _read_json_file(LIVE_FILE)
    return live if isinstance(live, dict) else None


def _holdings_from_file():
    """tools.t_read_holdings 的只读回退实现（同口径：同账户组只取最新快照计入总计）。"""
    doc = _read_json_file(HOLDINGS_FILE)
    if not isinstance(doc, dict):
        return None
    snaps = doc.get("snapshots") or []
    latest = {}
    for s in snaps:
        if not isinstance(s, dict):
            continue
        pl = str(s.get("platform") or "").strip()
        if not pl:
            continue
        ds = str(s.get("date") or "")
        if pl not in latest or ds > str(latest[pl].get("date") or ""):
            latest[pl] = s
    if not latest:
        return None

    groups = []
    for pl in sorted(latest):
        for g in groups:
            if any(pl in x or x in pl for x in g):
                g.append(pl)
                break
        else:
            groups.append([pl])

    platforms = []
    grand = 0.0
    warnings = []
    for g in groups:
        members = []
        for pl in g:
            s = latest[pl]
            hs = [h for h in (s.get("holdings") or []) if isinstance(h, dict)]
            mv = round(sum((_num(h.get("marketValue")) or 0.0) for h in hs), 2)
            cash = round(_num(s.get("cash")) or 0.0, 2)
            members.append({
                "platform": pl,
                "date": s.get("date"),
                "marketValue": mv,
                "cash": cash,
                "total": round(mv + cash, 2),
                "items": len(hs),
                "holdings": [{"name": h.get("name"), "code": h.get("code"), "type": h.get("type"),
                              "marketValue": h.get("marketValue")} for h in hs],
            })
        rep = max(members, key=lambda x: str(x["date"] or ""))
        grand += rep["total"]
        for m in members:
            m["is_representative"] = (m["platform"] == rep["platform"])
        platforms.extend(members)
        if len(members) > 1:
            warnings.append("「%s」这组看起来是同一个账户的多次快照（日期 %s），总计只按最新的「%s」计算，没有相加，避免重复计算。"
                            % ("、".join(g), " / ".join(str(m["date"]) for m in members), rep["platform"]))
    platforms.sort(key=lambda x: (not x["is_representative"], -x["total"]))
    for p in platforms:
        p["count_in_total"] = bool(p["is_representative"])
    res = {
        "ok": True,
        "answer_total": round(grand, 2),
        "grand_total": round(grand, 2),
        "as_of": {p["platform"]: p["date"] for p in platforms},
        "platforms": platforms,
        "warnings": warnings,
    }
    live = _read_live()
    if live:
        res["live"] = live
    return res


def collect_holdings():
    """返回 (result|None, source, err)。优先 tools.t_read_holdings()，失败退回同源文件。"""
    err = ""
    try:
        if BASE_DIR not in sys.path:
            sys.path.insert(0, BASE_DIR)
        import tools as wb_tools  # noqa: PLC0415
        r = wb_tools.t_read_holdings()
        if isinstance(r, dict) and r.get("ok") and r.get("platforms"):
            return r, "tools", ""
        err = "tools-empty"
    except Exception as e:
        err = "tools-" + type(e).__name__
    try:
        r2 = _holdings_from_file()
        if isinstance(r2, dict) and r2.get("ok") and r2.get("platforms"):
            return r2, "file", ""
        err += "/file-empty"
    except Exception as e:
        err += "/file-" + type(e).__name__
    return None, "none", err


# ------------------------------------------------------------------ 规范化（白名单字段）
def _safe_url(u, maxlen=400):
    try:
        s = str(u or "").strip()
        if not s or len(s) > maxlen or any(ord(c) < 32 for c in s):
            return ""
        p = urllib.parse.urlparse(s)
        if p.scheme in ("http", "https") and p.netloc:
            return s
    except Exception:
        pass
    return ""


def _norm_brief(data):
    out = {"brief_ver": "", "news": None, "trending": None, "qis": None}
    if not isinstance(data, dict):
        return out
    out["brief_ver"] = _clean(str(data.get("ver") or ""), 32)

    news = data.get("news") if isinstance(data.get("news"), dict) else None
    if news:
        items = []
        for it in (news.get("items") or [])[:12]:
            if not isinstance(it, dict):
                continue
            title = _clean(str(it.get("title") or ""), 140)
            fact = _clean(str(it.get("fact") or ""), 900)
            read = _clean(str(it.get("read") or ""), 600)
            if not (title or fact or read):
                continue
            items.append({"n": _int(it.get("n")) or (len(items) + 1), "title": title, "fact": fact, "read": read})
        heads = {}
        hl = news.get("headlines") if isinstance(news.get("headlines"), dict) else {}
        for k in ("ai", "china", "fin", "global", "hot"):
            arr = hl.get(k) if isinstance(hl.get(k), list) else []
            arr2 = []
            for x in arr[:8]:
                t = _clean(str(x or ""), 120)
                if t:
                    arr2.append(t)
            if arr2:
                heads[k] = arr2
        out["news"] = {
            "date": _clean(str(news.get("date") or ""), 20),
            "generated_at": _clean(str(news.get("generatedAt") or ""), 30),
            "items": items,
            "headlines": heads,
        }

    tr = data.get("trending") if isinstance(data.get("trending"), dict) else None
    if tr:
        items = []
        for it in (tr.get("items") or [])[:15]:
            if not isinstance(it, dict):
                continue
            own = _clean(str(it.get("owner") or ""), 50)
            repo = _clean(str(it.get("repo") or ""), 80)
            url = _safe_url(it.get("url"))
            if not url and re.fullmatch(r"[A-Za-z0-9._-]+", str(it.get("owner") or "")) and \
                    re.fullmatch(r"[A-Za-z0-9._-]+", str(it.get("repo") or "")):
                url = "https://github.com/%s/%s" % (it.get("owner"), it.get("repo"))
            items.append({
                "rank": _int(it.get("rank")) or (len(items) + 1),
                "owner": own,
                "repo": repo,
                "url": url,
                "desc": _clean(str(it.get("desc") or ""), 160),
                "desc_cn": _clean(str(it.get("desc_cn") or ""), 160),
                "lang": _clean(str(it.get("lang") or ""), 24),
                "stars_today": _int(it.get("starsToday")),
                "stars_total": _int(it.get("starsTotal")),
            })
        out["trending"] = {"date": _clean(str(tr.get("date") or ""), 20), "items": items}

    q = data.get("qis") if isinstance(data.get("qis"), dict) else None
    if q and isinstance(q.get("list"), list) and q.get("list"):
        lst = []
        for it in q.get("list") or []:
            if not isinstance(it, dict):
                continue
            name = _clean(str(it.get("name") or ""), 30)
            code = _clean(str(it.get("code") or ""), 12)
            if not (name or code):
                continue
            sc = _num(it.get("score"))
            lst.append({"code": code, "name": name, "score": (round(sc, 2) if sc is not None else None)})
        lst.sort(key=lambda x: -(x["score"] if x["score"] is not None else -1e12))
        out["qis"] = {
            "as_of": _clean(str(q.get("asOf") or ""), 20),
            "status": _clean(str(q.get("status") or ""), 20),
            "stale": bool(q.get("stale")),
            "total": _int(q.get("n")) or len(lst),
            "top": lst[:12],
        }
    return out


def _reasons(x):
    out = []
    if isinstance(x, list):
        for it in x[:6]:
            t = _clean(str(it), 300)
            if t:
                out.append(t)
    return out


def _norm_holdings(r):
    """只取白名单字段；丢弃 producer / 路径 / 内部说明。"""
    if not isinstance(r, dict) or not r.get("ok"):
        return None
    plats = []
    rows = 0
    as_of = {}
    for p in r.get("platforms") or []:
        if not isinstance(p, dict):
            continue
        pname = _clean(str(p.get("platform") or "未命名平台"), 40) or "未命名平台"
        pdate = _clean(str(p.get("date") or ""), 20)
        hs = []
        for h in p.get("holdings") or []:
            if not isinstance(h, dict):
                continue
            nm = _clean(str(h.get("name") or ""), 80)
            code = _clean(str(h.get("code") or ""), 24)
            if not (nm or code):
                continue
            mv = _num(h.get("marketValue"))
            hs.append({
                "name": nm or code,
                "code": code,
                "type": _clean(str(h.get("type") or ""), 24),
                "market_value": (round(mv, 2) if mv is not None else None),
            })
        hs.sort(key=lambda x: -(x["market_value"] if x["market_value"] is not None else -1e12))
        rows += len(hs)
        plats.append({
            "platform": pname,
            "date": pdate,
            "market_value": _r2(p.get("marketValue")),
            "cash": _r2(p.get("cash")),
            "total": _r2(p.get("total")),
            "items": _int(p.get("items")) if _int(p.get("items")) is not None else len(hs),
            "count_in_total": bool(p.get("count_in_total", p.get("is_representative"))),
            "holdings": hs,
        })
        if pdate:
            as_of[pname] = pdate
    if not plats:
        return None

    total = _r2(r.get("answer_total"))
    if total is None:
        total = _r2(r.get("grand_total"))

    live = None
    lv = r.get("live") if isinstance(r.get("live"), dict) else None
    if lv:
        pf_in = lv.get("portfolio") if isinstance(lv.get("portfolio"), dict) else {}
        pf = {}
        keymap = [
            ("wealth", "wealth"), ("risky", "risky"), ("gold", "gold"), ("lowRisk", "low_risk"),
            ("cash", "cash"), ("positionPct", "position_pct"), ("goldPct", "gold_pct"),
            ("targetPct", "target_pct"), ("bandLowPct", "band_low_pct"), ("bandHighPct", "band_high_pct"),
            ("hardMaxPct", "hard_max_pct"), ("goldAlertPct", "gold_alert_pct"), ("goldMaxPct", "gold_max_pct"),
        ]
        for src, dst in keymap:
            n = _r2(pf_in.get(src))
            if n is not None:
                pf[dst] = n
        if isinstance(pf_in.get("inBand"), bool):
            pf["in_band"] = pf_in.get("inBand")
        gate_in = lv.get("gate") if isinstance(lv.get("gate"), dict) else {}
        gate = {
            "level": _clean(str(gate_in.get("level") or ""), 12),
            "can_recommend": bool(gate_in.get("canRecommend")),
            "block_reasons": _reasons(gate_in.get("blockReasons")),
            "warn_reasons": _reasons(gate_in.get("warnReasons")),
        }
        live = {
            "as_of": _clean(str(lv.get("asOf") or ""), 30),
            "generated_at": _clean(str(lv.get("generatedAt") or ""), 30),
            "portfolio": pf,
            "gate": gate,
        }
        if not pf and not gate["level"] and not gate["block_reasons"]:
            live = None

    warns = []
    for w in (r.get("warnings") or [])[:8]:
        t = _clean(str(w), 320)
        if t:
            warns.append(t)

    return {
        "ok": True,
        "total": total,
        "as_of": as_of,
        "warnings": warns,
        "platforms": plats,
        "live": live,
        "rows": rows,
    }


def _build_payload(brief_raw, brief_src, brief_err, hold_raw, hold_src, hold_err, now):
    nb = _norm_brief(brief_raw) if brief_raw else {"brief_ver": "", "news": None, "trending": None, "qis": None}
    nh = _norm_holdings(hold_raw) if hold_raw else None

    missing = {}
    if not nb.get("news") or not nb["news"].get("items"):
        missing["news"] = "本机接口与新闻数据文件均未取到" if not brief_raw else "新闻数据为空"
        if nb.get("news") and not nb["news"].get("items") and nb["news"].get("headlines"):
            missing["news"] = "新闻详读条目为空，仅余标题快讯"
    if not nb.get("trending") or not nb["trending"].get("items"):
        missing["trending"] = "本机接口与 GitHub 日榜文件均未取到" if not brief_raw else "GitHub 日榜数据为空"
    if not nb.get("qis") or not nb["qis"].get("top"):
        if brief_src == "file":
            missing["qis"] = "本机接口不可用（简报由数据文件回退），QIS 随接口暂缺"
        else:
            missing["qis"] = "QIS 数据暂缺"
    if nh is None:
        missing["holdings"] = "持仓接口与数据文件均不可用"
    elif not nh.get("live"):
        missing["live"] = "实时口径(live)暂缺，仅显示持仓快照汇总"

    dv = {
        "brief": nb.get("brief_ver") or "",
        "news_date": (nb.get("news") or {}).get("date") or "",
        "trending_date": (nb.get("trending") or {}).get("date") or "",
        "qis_as_of": (nb.get("qis") or {}).get("as_of") or "",
        "holdings_as_of": (nh or {}).get("as_of") or {},
        "holdings_live_as_of": ((nh or {}).get("live") or {}).get("as_of") or "",
    }
    core = {
        "brief": {"news": nb.get("news"), "trending": nb.get("trending"), "qis": nb.get("qis")},
        "holdings": nh,
        "missing": missing,
    }
    try:
        basis = json.dumps(core, sort_keys=True, ensure_ascii=False, default=str)
        ver = hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]
    except Exception:
        ver = "nohash"
    payload = {
        "schema": "wb-vps-snapshot/v1",
        "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
        "generated_tz": _fmt_offset(now),
        "generated_ts": int(now.timestamp()),
        "snapshot_version": ver,
        "data_version": dv,
        **core,
    }
    info = {
        "news": len((nb.get("news") or {}).get("items") or []),
        "gh": len((nb.get("trending") or {}).get("items") or []),
        "qis": len((nb.get("qis") or {}).get("top") or []),
        "platforms": len((nh or {}).get("platforms") or []),
        "rows": (nh or {}).get("rows") or 0,
        "blocks": sum(1 for x in (nb.get("news"), nb.get("trending"), nb.get("qis"), nh) if x),
        "brief_src": brief_src,
        "holdings_src": hold_src,
    }
    return payload, info


# ------------------------------------------------------------------ HTML 渲染
def esc(s):
    return html.escape(str(s if s is not None else ""), quote=True)


def _money(v):
    n = _num(v)
    return "—" if n is None else "¥{:,.2f}".format(n)


def _pct(v):
    n = _num(v)
    return "—" if n is None else "{:.2f}%".format(n)


def _score(v):
    n = _num(v)
    if n is None:
        return "—"
    return ("%d" % int(round(n))) if abs(n - round(n)) < 1e-9 else ("%.1f" % n)


_TYPE_LABEL = {
    "stock": "股票", "etf": "ETF", "fund": "基金", "bond": "债券", "cash": "现金",
    "gold": "黄金", "deposit": "存款", "wealth": "理财", "insurance": "保险",
    "ctf": "期货", "option": "期权", "other": "其他",
}


def _missing_block(label, why):
    return ('<div class="missing">%s：该项暂缺<span class="why">%s</span></div>'
            % (esc(label), esc(why or "数据不可用")))


def _render_news_section(payload):
    nb = payload.get("brief") or {}
    miss = payload.get("missing") or {}
    out = []
    news = nb.get("news")
    if not news or not (news.get("items") or news.get("headlines")):
        out.append(_missing_block("新闻详读", miss.get("news")))
    else:
        meta = []
        if news.get("date"):
            meta.append("日期 %s" % esc(news["date"]))
        if news.get("generated_at"):
            meta.append("生成于 %s" % esc(news["generated_at"]))
        out.append('<div class="subhead">新闻详读 <span class="muted">· %s</span></div>' % " · ".join(meta))
        items = news.get("items") or []
        if not items:
            out.append(_missing_block("新闻详读", miss.get("news")))
        for it in items:
            block = ['<article class="news">']
            block.append('<h3><span class="n">%s</span><span>%s</span></h3>'
                         % (esc(it.get("n")), esc(it.get("title") or "（无标题）")))
            if it.get("fact"):
                block.append('<p class="fact"><span class="lab">事实</span>%s</p>' % esc(it["fact"]))
            if it.get("read"):
                block.append('<p class="read"><span class="lab">解读</span>%s</p>' % esc(it["read"]))
            block.append("</article>")
            out.append("".join(block))
        heads = news.get("headlines") or {}
        if heads:
            labels = [("ai", "AI"), ("china", "国内"), ("fin", "财经"), ("global", "国际"), ("hot", "热搜")]
            li = []
            for key, label in labels:
                for x in heads.get(key) or []:
                    li.append('<li><span class="cat">%s</span>%s</li>' % (esc(label), esc(x)))
            if li:
                out.append('<div class="subhead">其他快讯</div><ul class="heads">%s</ul>' % "".join(li))

    tr = nb.get("trending")
    if not tr or not tr.get("items"):
        out.append(_missing_block("GitHub 日榜", miss.get("trending")))
    else:
        meta = []
        if tr.get("date"):
            meta.append("日期 %s" % esc(tr["date"]))
        out.append('<div class="subhead">GitHub 日榜 <span class="muted">· %s</span></div>' % " · ".join(meta))
        li = []
        for it in tr.get("items") or []:
            full = ("%s/%s" % (it.get("owner") or "", it.get("repo") or "")).strip("/") or "（仓库名缺失）"
            url = it.get("url") or ""
            if url:
                title_html = ('<a href="%s" target="_blank" rel="noopener noreferrer nofollow">%s</a>'
                              % (esc(url), esc(full)))
            else:
                title_html = "<strong>%s</strong>" % esc(full)
            desc = it.get("desc_cn") or it.get("desc") or ""
            if it.get("desc_cn") and it.get("desc"):
                desc_html = '<div class="desc">%s</div><div class="desc muted">%s</div>' % (esc(it["desc_cn"]), esc(it["desc"]))
            else:
                desc_html = '<div class="desc">%s</div>' % esc(desc) if desc else ""
            tags = []
            if it.get("lang"):
                tags.append('<span class="pill">%s</span>' % esc(it["lang"]))
            if it.get("stars_today") is not None:
                tags.append("今日 +%s ★" % esc(it["stars_today"]))
            if it.get("stars_total") is not None:
                tags.append("总计 %s ★" % esc(it["stars_total"]))
            li.append('<li><span class="rank">%s</span><div class="body">%s%s<div class="tags">%s</div></div></li>'
                      % (esc(it.get("rank")), title_html, desc_html, " ".join(tags)))
        out.append('<ul class="gh">%s</ul>' % "".join(li))
    return "".join(out)


def _render_holdings_section(payload):
    h = payload.get("holdings")
    miss = payload.get("missing") or {}
    if not h:
        return _missing_block("持仓汇总", miss.get("holdings"))
    out = []
    live = h.get("live") if isinstance(h.get("live"), dict) else None
    pf = (live or {}).get("portfolio") or {}
    gate = (live or {}).get("gate") or None
    total = h.get("total")

    kpis = []
    if live and pf.get("wealth") is not None:
        sub = []
        if live.get("as_of"):
            sub.append("截至 %s" % live["as_of"])
        if live.get("generated_at"):
            sub.append("估值生成于 %s" % live["generated_at"])
        kpis.append('<div class="kpi big"><div class="k">总资产（live 口径）</div><div class="v">%s</div>'
                    '<div class="s">%s</div></div>' % (_money(pf["wealth"]), esc(" · ".join(sub) or "实时口径")))
        if total is not None:
            kpis.append('<div class="kpi big"><div class="k">持仓快照合计（同账户只取最新）</div><div class="v">%s</div>'
                        '<div class="s">read_holdings 口径，与 live 口径并列展示</div></div>' % _money(total))
    else:
        kpis.append('<div class="kpi big"><div class="k">总资产（持仓快照口径）</div><div class="v">%s</div>'
                    '<div class="s">同一账户只取最新快照，未重复相加</div></div>' % _money(total))

    if live and pf:
        if pf.get("position_pct") is not None:
            s = []
            if pf.get("target_pct") is not None:
                s.append("目标 %s" % _pct(pf["target_pct"]))
            if pf.get("band_low_pct") is not None and pf.get("band_high_pct") is not None:
                s.append("区间 %s–%s" % (_pct(pf["band_low_pct"]), _pct(pf["band_high_pct"])))
            if pf.get("in_band") is not None:
                s.append("在区间内" if pf.get("in_band") else "超出区间")
            kpis.append('<div class="kpi"><div class="k">仓位</div><div class="v">%s</div><div class="s">%s</div></div>'
                        % (_pct(pf["position_pct"]), esc(" · ".join(s))))
        if pf.get("gold_pct") is not None:
            s = []
            if pf.get("gold_alert_pct") is not None:
                s.append("警戒 %s" % _pct(pf["gold_alert_pct"]))
            if pf.get("gold_max_pct") is not None:
                s.append("上限 %s" % _pct(pf["gold_max_pct"]))
            kpis.append('<div class="kpi"><div class="k">黄金占比</div><div class="v">%s</div><div class="s">%s</div></div>'
                        % (_pct(pf["gold_pct"]), esc(" · ".join(s))))
        if pf.get("low_risk") is not None:
            kpis.append('<div class="kpi"><div class="k">低风险资产</div><div class="v">%s</div></div>' % _money(pf["low_risk"]))
        if pf.get("cash") is not None:
            kpis.append('<div class="kpi"><div class="k">现金</div><div class="v">%s</div></div>' % _money(pf["cash"]))
    out.append('<div class="kpis">%s</div>' % "".join(kpis))
    if not live:
        out.append('<div class="notes">%s</div>' % esc("实时口径（live）该项暂缺，仅显示持仓快照汇总。"))

    if gate:
        lvl = str(gate.get("level") or "").lower()
        cls = lvl if lvl in ("red", "yellow", "green") else "unknown"
        cn = {"red": "红", "yellow": "黄", "green": "绿"}.get(lvl, lvl or "未知")
        advice = "可给建议" if gate.get("can_recommend") else "只报数，不建议买卖"
        reasons = list(gate.get("block_reasons") or []) + list(gate.get("warn_reasons") or [])
        rhtml = ""
        if reasons:
            rhtml = "<ul>%s</ul>" % "".join("<li>%s</li>" % esc(x) for x in reasons)
        out.append('<div class="gate %s"><span class="dot"></span><span><strong>风控闸门：%s</strong> · %s</span>%s</div>'
                   % (cls, esc(cn), esc(advice), rhtml))

    for p in h.get("platforms") or []:
        rep = bool(p.get("count_in_total"))
        tag = ('<span class="tag-new">计入总计</span>' if rep
               else '<span class="tag-old">旧快照 · 不计入总计</span>')
        meta = []
        if p.get("date"):
            meta.append("快照日期 %s" % p["date"])
        if p.get("market_value") is not None:
            meta.append("证券市值 %s" % _money(p.get("market_value")))
        if p.get("cash") is not None:
            meta.append("现金 %s" % _money(p.get("cash")))
        meta.append("共 %s 项" % esc(p.get("items")))
        rows = []
        for hr in p.get("holdings") or []:
            sub = []
            if hr.get("code"):
                sub.append(str(hr["code"]))
            t = _TYPE_LABEL.get(str(hr.get("type") or "").lower(), str(hr.get("type") or ""))
            if t:
                sub.append(t)
            subhtml = '<span class="sub">%s</span>' % esc(" · ".join(sub)) if sub else ""
            rows.append('<tr><td>%s %s</td><td class="amt">%s</td></tr>'
                        % (esc(hr.get("name") or "—"), subhtml, _money(hr.get("market_value"))))
        table = ('<table class="hl">%s</table>' % "".join(rows)) if rows else '<div class="notes">无持仓明细</div>'
        out.append('<div class="plat %s"><div class="ph"><span class="pname">%s %s</span><span class="tot">%s</span></div>'
                   '<div class="pmeta">%s</div>%s</div>'
                   % ("" if rep else "old", esc(p.get("platform")), tag, _money(p.get("total")),
                      esc(" · ".join(meta)), table))

    warns = h.get("warnings") or []
    if warns:
        out.append('<div class="subhead">口径提醒</div><ul class="warn">%s</ul>'
                   % "".join("<li>%s</li>" % esc(w) for w in warns))
    out.append('<p class="notes">金额单位为人民币元；持仓为只读副本，不构成投资建议。</p>')
    return "".join(out)


def _render_qis_section(payload):
    q = (payload.get("brief") or {}).get("qis")
    miss = payload.get("missing") or {}
    if not q or not q.get("top"):
        return _missing_block("QIS 量化观察", miss.get("qis"))
    sub = []
    if q.get("as_of"):
        sub.append("asOf %s" % q["as_of"])
    if q.get("status"):
        sub.append("状态 %s" % q["status"])
    if q.get("total"):
        sub.append("样本 %s" % q["total"])
    sub.append("展示评分前 %d" % len(q["top"]))
    if q.get("stale"):
        sub.append("数据标记为过期")
    li = []
    for i, it in enumerate(q["top"], 1):
        li.append('<li><span class="qrank">%d</span><span class="qname">%s <span class="sub">%s</span></span>'
                  '<span class="qscore">%s</span></li>'
                  % (i, esc(it.get("name") or "—"), esc(it.get("code") or ""), _score(it.get("score"))))
    return ('<div class="notes">QIS 模型评分（仅供观察，不构成买卖建议）· %s</div>'
            '<ol class="qis">%s</ol>' % (esc(" · ".join(sub)), "".join(li)))


_CSS = """
:root{color-scheme:dark}
*{box-sizing:border-box}
html{-webkit-text-size-adjust:100%}
body{margin:0;background:#0b0f17;color:#e6e9ef;font:16px/1.65 system-ui,-apple-system,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif}
.wrap{max-width:780px;margin:0 auto;padding:14px 12px 36px}
.hero{background:linear-gradient(160deg,#13233f 0%,#111827 62%,#0f172a 100%);border:1px solid #1e3a5f;border-radius:16px;padding:16px 16px 14px}
.hero .tag{display:inline-block;background:#0ea5e9;color:#04121f;font-weight:700;font-size:12.5px;letter-spacing:.02em;padding:4px 10px;border-radius:999px;line-height:1.5}
.hero h1{font-size:21px;margin:10px 0 8px;line-height:1.35}
.meta{display:grid;grid-template-columns:1fr;gap:6px;margin:8px 0 0;padding:0}
.meta div{display:flex;flex-wrap:wrap;gap:6px;align-items:baseline}
.meta dt{color:#8aa0b8;font-size:12.5px;min-width:62px}
.meta dd{margin:0;font-size:13.5px;color:#dbe6f3;word-break:break-word}
code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:.92em;background:#0b1626;border:1px solid #24324a;border-radius:5px;padding:0 4px;color:#a5d8ff}
.muted{color:#8fa3b8}
.hint{font-size:12.5px;color:#93a4b8;margin:10px 0 0}
nav.toc{display:flex;gap:8px;margin:12px 0 0;flex-wrap:wrap}
nav.toc a{flex:1 1 auto;text-align:center;text-decoration:none;color:#cfe3f7;background:#111a2b;border:1px solid #1f2d44;border-radius:10px;padding:9px 8px;font-size:13.5px}
section.card{background:#111827;border:1px solid #1f2937;border-radius:14px;padding:14px 14px 12px;margin-top:12px}
h2{font-size:17px;margin:0 0 10px;padding-left:9px;border-left:4px solid #38bdf8;line-height:1.35}
h2 .badge{font-weight:500;font-size:12px;color:#9fb3c8;margin-left:6px}
.missing{border:1px dashed #5b4a1f;background:#1a1608;color:#f5d08a;border-radius:10px;padding:10px 12px;font-size:14px;margin:8px 0}
.missing .why{display:block;color:#b9a57a;font-size:12.5px;margin-top:2px}
.subhead{font-size:13.5px;color:#9fb3c8;margin:14px 0 8px;font-weight:600}
.news{border-top:1px solid #1f2937;padding:11px 0 4px}
.news h3{font-size:15.5px;margin:0 0 6px;line-height:1.5;display:flex;gap:8px}
.news .n{flex:0 0 22px;height:22px;border-radius:6px;background:#0c4a6e;color:#bae6fd;font-size:12px;display:inline-flex;align-items:center;justify-content:center;margin-top:2px}
.news p{margin:4px 0 6px;font-size:14.5px;color:#d7dde6;white-space:pre-line}
.news .lab{display:inline-block;font-size:11.5px;color:#7dd3fc;border:1px solid #164e63;background:#0b2533;border-radius:4px;padding:0 4px;margin-right:5px;vertical-align:1px}
.news .read{color:#b8c4d4}
ul.heads{list-style:none;margin:0;padding:0}
ul.heads li{padding:6px 0;border-top:1px solid #1b2638;font-size:13.5px}
.cat{display:inline-block;font-size:11px;color:#fcd34d;border:1px solid #5b4a1f;background:#231b08;border-radius:4px;padding:0 5px;margin-right:6px;vertical-align:1px}
ul.gh{list-style:none;margin:0;padding:0}
ul.gh li{display:flex;gap:9px;padding:9px 0;border-top:1px solid #1f2937}
.gh .rank{flex:0 0 24px;color:#7f93a8;font-size:13px;padding-top:2px;text-align:right}
.gh .body{flex:1;min-width:0}
.gh a{color:#7dd3fc;text-decoration:none;font-weight:600;font-size:14.5px;word-break:break-all}
.gh .desc{font-size:13px;color:#a9b7c8;margin-top:2px}
.gh .tags{margin-top:4px;font-size:12px;color:#8fa3b8;display:flex;flex-wrap:wrap;gap:8px;align-items:center}
.pill{background:#0b2533;border:1px solid #164e63;color:#7dd3fc;border-radius:999px;padding:0 7px;font-size:11.5px}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin:2px 0 12px}
.kpi{background:#0d1524;border:1px solid #1e2b3f;border-radius:11px;padding:10px 11px;min-width:0}
.kpi .k{font-size:12px;color:#8fa3b8}
.kpi .v{font-size:19px;font-weight:700;margin-top:2px;font-variant-numeric:tabular-nums;color:#f1f5f9;word-break:break-word}
.kpi .s{font-size:11.5px;color:#8fa3b8;margin-top:2px}
.kpi.big{grid-column:1/-1}
.kpi.big .v{font-size:25px;color:#7dd3fc}
.gate{display:flex;flex-wrap:wrap;align-items:center;gap:8px;border-radius:11px;padding:9px 11px;margin:0 0 12px;font-size:13.5px;border:1px solid #1f2937;background:#0d1524}
.gate .dot{width:10px;height:10px;border-radius:50%;display:inline-block;background:#94a3b8}
.gate.red{border-color:#7f1d1d;background:#1c0f10}
.gate.red .dot{background:#f87171}
.gate.yellow{border-color:#78350f;background:#1b1508}
.gate.yellow .dot{background:#fbbf24}
.gate.green{border-color:#14532d;background:#0b1a12}
.gate.green .dot{background:#34d399}
.gate ul{margin:2px 0 0;padding-left:18px;flex-basis:100%;color:#cbd5e1;font-size:13px}
.plat{border:1px solid #1e2b3f;border-radius:12px;background:#0d1524;padding:11px 12px;margin:9px 0}
.plat.old{border-style:dashed}
.plat .ph{display:flex;flex-wrap:wrap;gap:6px;align-items:center;justify-content:space-between}
.plat .pname{font-weight:700;font-size:15px}
.plat .tot{font-weight:700;font-size:16px;font-variant-numeric:tabular-nums;color:#f8fafc}
.tag-old{font-size:11px;border-radius:999px;padding:1px 7px;background:#2b2413;border:1px solid #5b4a1f;color:#f5d08a;white-space:nowrap}
.tag-new{font-size:11px;border-radius:999px;padding:1px 7px;background:#0b2533;border:1px solid #164e63;color:#7dd3fc;white-space:nowrap}
.plat .pmeta{font-size:12.5px;color:#8fa3b8;margin-top:3px}
table.hl{width:100%;border-collapse:collapse;margin-top:8px}
table.hl td{padding:5px 0;border-top:1px solid #1b2638;font-size:13.5px;vertical-align:top;word-break:break-word}
table.hl td.amt{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap;padding-left:10px;color:#e2e8f0}
table.hl .sub{color:#7f93a8;font-size:11.5px;margin-left:4px}
ul.warn{margin:8px 0 0;padding-left:18px;font-size:13px;color:#f5d08a}
ul.warn li{margin:4px 0}
.notes{font-size:12.5px;color:#8fa3b8;margin-top:9px}
ol.qis{list-style:none;margin:8px 0 0;padding:0}
ol.qis li{display:flex;align-items:center;gap:9px;padding:6px 0;border-top:1px solid #1b2638;font-size:13.5px}
.qrank{flex:0 0 22px;color:#7f93a8;text-align:right;font-size:12.5px}
.qname{flex:1;min-width:0;word-break:break-word}
.qname .sub{color:#7f93a8;font-size:11.5px;margin-left:4px}
.qscore{font-variant-numeric:tabular-nums;font-weight:700;color:#7dd3fc}
footer{margin-top:14px;padding:12px 4px 0;font-size:12.5px;color:#8fa3b8;line-height:1.75}
footer strong{color:#cbd5e1}
@media (min-width:600px){.wrap{padding:20px 16px 44px}.hero{padding:20px 20px 16px}.hero h1{font-size:24px}section.card{padding:18px 18px 14px}}
"""


def render_html(payload):
    dv = payload.get("data_version") or {}
    dates = [str(v) for v in (dv.get("holdings_as_of") or {}).values() if v]
    hold_date = max(dates) if dates else "—"
    brief_ver = dv.get("brief") or "—"
    gen = "%s（%s）" % (payload.get("generated_at") or "—", payload.get("generated_tz") or "本地时间")
    news_ct = len(((payload.get("brief") or {}).get("news") or {}).get("items") or [])
    gh_ct = len(((payload.get("brief") or {}).get("trending") or {}).get("items") or [])
    qis_ct = len(((payload.get("brief") or {}).get("qis") or {}).get("top") or [])
    plat_ct = len((payload.get("holdings") or {}).get("platforms") or [])

    body = []
    body.append('<header class="hero">')
    body.append('<div class="tag">只读快照 · 数据源=本机 PC · 本机失联时看这一页</div>')
    body.append('<h1>个人工作台 · 离线只读快照</h1>')
    body.append('<dl class="meta">')
    body.append('<div><dt>生成时间</dt><dd>%s</dd></div>' % esc(gen))
    body.append('<div><dt>数据版本</dt><dd>简报 <code>%s</code> · 持仓截至 <code>%s</code> · 快照 <code>%s</code></dd></div>'
                % (esc(brief_ver), esc(hold_date), esc(payload.get("snapshot_version") or "—")))
    body.append("</dl>")
    body.append('<p class="hint">本页是 PC 定时推送到 VPS 的静态只读副本，不会自动刷新，也不会向 PC 发起任何请求；'
                '你看到的是最近一次成功推送的内容。若 PC 失联，页面上的生成时间会停住，请以该时间为准。</p>')
    body.append("</header>")

    body.append('<nav class="toc"><a href="#brief">每日简报</a><a href="#holdings">持仓汇总</a><a href="#qis">QIS 量化观察</a></nav>')

    body.append('<section class="card" id="brief">')
    body.append('<h2>每日简报<span class="badge">新闻 %d 条 · GitHub 日榜 %d 条</span></h2>' % (news_ct, gh_ct))
    body.append(_render_news_section(payload))
    body.append("</section>")

    body.append('<section class="card" id="holdings">')
    body.append('<h2>持仓汇总<span class="badge">%d 个平台快照</span></h2>' % plat_ct
                if payload.get("holdings") else '<h2>持仓汇总</h2>')
    body.append(_render_holdings_section(payload))
    body.append("</section>")

    body.append('<section class="card" id="qis">')
    body.append('<h2>QIS 量化观察<span class="badge">评分前 %d</span></h2>' % qis_ct if qis_ct else '<h2>QIS 量化观察</h2>')
    body.append(_render_qis_section(payload))
    body.append("</section>")

    body.append("<footer>")
    body.append("<p><strong>只读说明：</strong>本页由本机 PC 生成并推送到 VPS 的静态副本。VPS 只保存 PC 推来的只读副本、不可写，"
                "不采集数据，也不做第二数据源；数据源始终是本机 PC。</p>")
    body.append("<p><strong>时效说明：</strong>推送周期为每 10 分钟一次。PC 在线时页面内容最多滞后约一个周期；PC 失联时内容停在最近一次成功推送，"
                "页面不会报错也不会假装是实时数据——请以顶部「生成时间」为准。</p>")
    body.append("<p><strong>隐私说明：</strong>本页通过不可猜测的专属链接访问（capability URL），无登录态；持有链接即可查看，请勿转发。"
                "页面与同目录 JSON 均不含令牌、密码或本机路径；持仓数值只出现在本只读副本中。</p>")
    body.append('<p class="muted">wb-vps-snapshot/v1 · 快照版本 <code>%s</code> · 生成于 %s</p>'
                % (esc(payload.get("snapshot_version") or "—"), esc(gen)))
    body.append("</footer>")

    doc = (
        '<!doctype html>\n<html lang="zh-CN">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        '<meta name="robots" content="noindex,nofollow,noarchive">\n'
        '<meta name="referrer" content="no-referrer">\n'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:; base-uri \'none\'; form-action \'none\'">\n'
        '<title>断机只读快照 · 个人工作台</title>\n<style>' + _CSS + "</style>\n</head>\n<body>\n"
        '<div class="wrap">\n' + "\n".join(body) + "\n</div>\n</body>\n</html>\n"
    )
    return doc


# ------------------------------------------------------------------ 本地 / 远端写入
def _write_local(name, data):
    os.makedirs(LOCAL_OUT_DIR, exist_ok=True)
    tmp = os.path.join(LOCAL_OUT_DIR, name + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, os.path.join(LOCAL_OUT_DIR, name))


def _ssh(cmd, data=b"", timeout=SSH_TIMEOUT):
    args = [
        SSH_EXE,
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=12",
        "-o", "ServerAliveInterval=10",
        "-o", "ServerAliveCountMax=2",
        "%s@%s" % (VPS_USER, VPS_HOST),
        cmd,
    ]
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        p = subprocess.run(args, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        raise SnapshotError("ssh timeout (%ss)" % timeout)
    return p.returncode, p.stdout, p.stderr


def _sh_quote(s):
    """远端命令里的固定路径（单引号包裹），并限定字符集防注入。"""
    s = str(s)
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", s) or ".." in s:
        raise SnapshotError("unsafe remote path")
    return "'" + s + "'"


def push_file(ops, remote_name, data):
    """原子替换单个远端文件：stdin → *.tmp → chmod → mv；再核对远端字节数。"""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", remote_name):
        raise SnapshotError("unsafe remote filename")
    d = "%s/%s" % (ops["root"].rstrip("/"), ops["slug"])
    qd = _sh_quote(d)
    qf = _sh_quote("%s/%s" % (d, remote_name))
    qt = _sh_quote("%s/%s.tmp" % (d, remote_name))
    # umask 077 先保证临时文件私有；chmod 755/644 让以 caddy 用户运行的静态服务可读。
    cmd = (
        "set -e; umask 077; "
        "mkdir -p %s; "
        "chmod 755 /var/www /var/www/wb-snapshot %s 2>/dev/null || true; "
        "cat > %s; "
        "chmod 644 %s; "
        "mv -f %s %s; "
        "chmod 644 %s; "
        "wc -c < %s"
    ) % (_sh_quote(ops["root"]), qd, qt, qt, qt, qf, qf, qf)
    rc, out, err = _ssh(cmd, data=data)
    if rc != 0:
        tail = _redact_text(err.decode("utf-8", "replace"))
        tail = re.sub(r"\s+", " ", tail).strip()
        raise SnapshotError("ssh push %s failed rc=%d: %s" % (remote_name, rc, tail[:160]))
    try:
        remote_size = int(out.decode("ascii", "replace").strip().splitlines()[-1].strip())
    except Exception:
        raise SnapshotError("ssh push %s: cannot parse remote size" % remote_name)
    if remote_size != len(data):
        raise SnapshotError("ssh push %s: size mismatch local=%d remote=%d" % (remote_name, len(data), remote_size))
    return remote_size


# ------------------------------------------------------------------ 主流程
def run(dry_run=False):
    global _NOW
    os.makedirs(STATE_DIR, exist_ok=True)
    os.makedirs(LOCAL_OUT_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    _NOW = _now_local()

    lock = RunLock(LOCK_PATH)
    if not lock.acquire():
        _log(True, skipped="locked", elapsed="0.00s")
        return 0
    t0 = time.time()
    try:
        cfg, token = _load_config()
        globals()["_TOKEN"] = token
        ops = _load_ops()
        now = _now_local()

        brief_raw, brief_src, brief_err = collect_brief(cfg, token)
        hold_raw, hold_src, hold_err = collect_holdings()

        payload, info = _build_payload(brief_raw, brief_src, brief_err, hold_raw, hold_src, hold_err, now)
        if info["blocks"] == 0:
            raise SnapshotError("no data blocks available (brief=%s, holdings=%s); kept previous snapshot"
                                % (brief_err or "none", hold_err or "none"))

        html_text = render_html(payload)
        html_bytes = html_text.encode("utf-8")
        json_text = json.dumps(payload, ensure_ascii=False, indent=1) + "\n"
        json_bytes = json_text.encode("utf-8")

        # 泄漏闸门：token 原值绝不能出现在任何输出里
        if token and (token in html_text or token in json_text):
            raise SnapshotError("token leak detected in rendered output; aborted")
        if len(html_bytes) > MAX_BYTES or len(json_bytes) > MAX_BYTES:
            raise SnapshotError("size limit exceeded: index=%d json=%d limit=%d"
                                % (len(html_bytes), len(json_bytes), MAX_BYTES))

        _write_local("index.html", html_bytes)
        _write_local("snapshot.json", json_bytes)

        miss_keys = [k for k in (payload.get("missing") or {}) if k in ("news", "trending", "qis", "holdings")]
        elapsed = time.time() - t0
        base_kv = dict(
            bytes="%d/%d" % (len(html_bytes), len(json_bytes)),
            news=info["news"], gh=info["gh"], qis=info["qis"],
            platforms=info["platforms"], rows=info["rows"],
            missing=",".join(miss_keys) or "none",
            elapsed="%.2fs" % elapsed,
        )

        if dry_run:
            _log(True, dry=1, **base_kv)
            return 0

        push_file(ops, "index.html", html_bytes)
        push_file(ops, "snapshot.json", json_bytes)
        elapsed = time.time() - t0
        base_kv["elapsed"] = "%.2fs" % elapsed
        _log(True, pushed=1, **base_kv)
        return 0
    except Exception as e:
        elapsed = time.time() - t0
        _log(False, pushed=0, dry=1 if dry_run else None, elapsed="%.2fs" % elapsed, err=_err_summary(e))
        return 1
    finally:
        lock.release()


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    dry = "--no-push" in argv
    return run(dry_run=dry)


if __name__ == "__main__":
    sys.exit(main())
