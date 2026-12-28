# -*- coding: utf-8 -*-
"""/status 与 /status.json —— 公网只读的实时状态页（2026-12-28 新增）。

* 无 token：guard 只对 GET/HEAD 的 /status、/status.json 放行。
* 只读：不调用任何会切模式/生图/写状态的接口；只是读现有缓存与探测函数
  （wb_api.gpu_state / sys_info / _mode_snapshot / _refresh_mode_idle /
  runtime_summary / _LINKS / JOBS / tasks_mod.counts / resmon.qis_payload）。
* 隐私：不输出 token、本机路径、邮箱、主机名/用户名。模型只给 alias 与权重
  文件名（basename），错误一律折叠成"该项暂缺"。
* 容错：每块数据独立 try/except；整页采集失败也回 200（degraded），不 500。
* 页面：自包含 HTML（内联 CSS/JS，无 CDN），深色、移动端友好、中文；
  10 秒轮询 /status.json 原地刷新。
* 边缘缓存（2026-12-28）：/status.json → public, max-age=2；/status → public,
  max-age=5。配合 Cloudflare Cache Rule（仅这两条路径）做 2s/5s 边缘微缓存；
  响应不含 token、路径、Set-Cookie，且数据本身 2s 内存缓存，所以允许公共缓存。
  /f/* 分享与下载绝不走这里，也绝不能加可缓存头（见 wb_share.py 说明）。
* 时序/可观测头（2026-12-28）：X-WB-Resp-Ms（本 handler 生成响应耗时，毫秒 1 位
  小数）+ Server-Timing: app;dur=<同值>，并在 Access-Control-Expose-Headers 里
  放行 Server-Timing, CF-Cache-Status, cf-ray, X-WB-Resp-Ms，方便手机端区分
  「总往返」与「PC 源站生成耗时」。注意：边缘缓存命中时这两个值来自回源那次，
  不是本次边缘响应耗时（看 CF-Cache-Status 区分）。
"""
import asyncio
import html
import os
import time

from aiohttp import web

_START = time.time()
_CACHE = {"t": 0.0, "v": None}
_TTL = 2.0
_API = None
_MISSING_TEXT = "该项暂缺"

# 暴露给浏览器 JS 可读的响应头（与 wb_api.cors 中间件不冲突：它只写 Allow-*）。
_CORS_EXPOSE = "Server-Timing, CF-Cache-Status, cf-ray, X-WB-Resp-Ms"
_CACHE_JSON = "public, max-age=2"   # 配合 CF Cache Rule 2s 边缘微缓存；手机 5s 轮询近实时
_CACHE_PAGE = "public, max-age=5"   # 页面 10s 轮询；5s 边缘缓存仍近实时


def _missing():
    return {"available": False, "text": _MISSING_TEXT}


def _clean(v, limit=120):
    """展示用字符串：去控制字符、限长。"""
    s = "".join(ch for ch in str(v or "") if 32 <= ord(ch) != 127)
    return s[:limit]


def _int_or_none(v):
    try:
        return int(v)
    except Exception:
        return None


def _num_or_none(v):
    try:
        f = float(v)
        if f != f or f in (float("inf"), float("-inf")):
            return None
        return f
    except Exception:
        return None


def _fmt_ts(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(float(ts)))
    except Exception:
        return "—"


def _fmt_uptime(sec):
    try:
        sec = int(max(0, sec))
    except Exception:
        return "—"
    d, rem = divmod(sec, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    if d:
        return "%d 天 %d 小时 %d 分" % (d, h, m)
    if h:
        return "%d 小时 %d 分" % (h, m)
    if m:
        return "%d 分 %d 秒" % (m, s)
    return "%d 秒" % s


# ------------------------------------------------------------------ 数据采集

def _fallback(version=""):
    now = time.time()
    m = _missing
    return {
        "ok": True, "service": "wb_api", "version": _clean(version, 32),
        "time": now, "time_local": _fmt_ts(now),
        "started_at": _START, "uptime_sec": int(max(0, now - _START)),
        "degraded": True,
        "health": {"level": "unknown", "text": _MISSING_TEXT},
        "mode": m(), "model": m(), "gpu": m(), "ram": m(), "queue": m(),
        "jobs": {"total": None, "running": None},
        "services": m(), "links": m(), "qis": m(),
        "model_switch": {"active": False},
    }


async def _collect(api):
    now = time.time()
    d = {
        "ok": True, "service": "wb_api",
        "version": _clean(getattr(api, "VERSION", ""), 32),
        "time": now, "time_local": _fmt_ts(now),
        "started_at": _START, "uptime_sec": int(max(0, now - _START)),
        "degraded": False,
    }

    # ---- 模式 + 两个模型服务是否在线（只探测端口/健康，不切模式）
    l_up = c_up = None
    try:
        probe = getattr(api, "_refresh_mode_idle", None)
        r = await probe() if probe is not None else None
        if isinstance(r, (tuple, list)) and len(r) == 2:
            c_up, l_up = bool(r[0]), bool(r[1])
    except Exception:
        pass
    try:
        snap = api._mode_snapshot() or {}
        m = snap.get("mode")
        label = {"text": "文本模式", "image": "出图模式", "switching": "切换中…",
                 "none": "未启动", "error": "异常"}.get(m, "未知")
        d["mode"] = {
            "available": True, "mode": m, "label": label,
            "switching": bool(snap.get("switching")),
            "target": _clean(snap.get("target") or "", 16) or None,
            "progress": _int_or_none(snap.get("progress")) or 0,
        }
    except Exception:
        d["mode"] = _missing()

    # ---- 模型（只给 alias / 权重文件名 / 量化 / 上下文，不给路径）
    try:
        rt = await asyncio.to_thread(api.runtime_summary) or {}
        alias = _clean(rt.get("alias") or "", 96)
        name = _clean(os.path.basename(str(rt.get("model_name") or "")), 160)
        d["model"] = {
            "available": bool(alias or name), "alias": alias, "name": name,
            "quant": _clean(rt.get("quant") or "", 24),
            "n_ctx": _int_or_none(rt.get("n_ctx")),
            "vision": bool(rt.get("vision")),
        }
    except Exception:
        d["model"] = _missing()

    # ---- 服务（文本/出图）
    try:
        if l_up is None and c_up is None:
            d["services"] = _missing()
        else:
            d["services"] = {"available": True, "llm_up": l_up, "comfy_up": c_up}
    except Exception:
        d["services"] = _missing()

    # ---- 整体健康
    ups = [x for x in (l_up, c_up) if x is not None]
    if ups:
        if any(ups):
            d["health"] = {"level": "ok", "text": "运行正常"}
        else:
            d["health"] = {"level": "degraded", "text": "部分服务未就绪"}
    else:
        d["health"] = {"level": "unknown", "text": "状态未知"}

    # ---- 系统指标（GPU 温度/利用率、RAM）
    sysi = {}
    try:
        sysi = await asyncio.to_thread(api.sys_info) or {}
    except Exception:
        sysi = {}
    try:
        g = await asyncio.to_thread(api.gpu_state)
        if g and len(g) >= 2:
            used, total = int(g[0]), int(g[1])
            pct = round(used * 100.0 / total, 1) if total else None
            d["gpu"] = {
                "available": True, "used_mb": used, "total_mb": total,
                "free_mb": max(0, total - used), "pct": pct,
                "temp_c": _int_or_none(sysi.get("gpu_temp_c")),
                "util_pct": _int_or_none(sysi.get("gpu_util_pct")),
            }
        else:
            d["gpu"] = _missing()
    except Exception:
        d["gpu"] = _missing()
    try:
        total_mb = _int_or_none(sysi.get("ram_total_mb"))
        if total_mb:
            d["ram"] = {
                "available": True, "total_mb": total_mb,
                "used_mb": _int_or_none(sysi.get("ram_used_mb")),
                "free_mb": _int_or_none(sysi.get("ram_free_mb")),
                "pct": _num_or_none(sysi.get("ram_pct")),
            }
        else:
            d["ram"] = _missing()
    except Exception:
        d["ram"] = _missing()

    # ---- 任务队列 + 输出任务
    try:
        tm = getattr(api, "tasks_mod", None)
        if tm is not None and getattr(tm, "Q", None) is not None:
            c = tm.counts() or {}
            d["queue"] = {
                "available": True,
                "waiting": int(c.get("waiting") or 0),
                "running": int(c.get("running") or 0),
                "all": int(c.get("all") or 0),
                "done": int(c.get("done") or 0),
                "failed": int(c.get("failed") or 0),
                "cancelled": int(c.get("cancelled") or 0),
            }
        else:
            d["queue"] = _missing()
    except Exception:
        d["queue"] = _missing()
    try:
        jobs = getattr(api, "JOBS", {}) or {}
        d["jobs"] = {"total": len(jobs),
                     "running": sum(1 for j in jobs.values()
                                    if isinstance(j, dict) and j.get("state") == "running")}
    except Exception:
        d["jobs"] = {"total": None, "running": None}

    # ---- 链路自检缓存（wb_api 每 60s 刷新）
    try:
        L = dict(getattr(api, "_LINKS", {}) or {})
        ca = _num_or_none(L.get("checked_at"))
        d["links"] = {
            "available": True,
            "tailnet": L.get("tailnet") if isinstance(L.get("tailnet"), bool) else None,
            "public": L.get("public") if isinstance(L.get("public"), bool) else None,
            "tailnet_peers": _int_or_none(L.get("tailnet_peers")),
            "checked_at": ca, "checked_at_local": _fmt_ts(ca) if ca else None,
        }
    except Exception:
        d["links"] = _missing()

    # ---- QIS 因子摘要（只给 ok/asOf/stale/count，绝不带 error 原文）
    try:
        rm = getattr(api, "resmon", None)
        if rm is None:
            d["qis"] = _missing()
        else:
            q = await asyncio.to_thread(rm.qis_payload) or {}
            d["qis"] = {"available": True, "ok": bool(q.get("ok")),
                        "asOf": _clean(q.get("asOf") or "", 20),
                        "stale": bool(q.get("stale")),
                        "count": _int_or_none(q.get("n")) or 0}
    except Exception:
        d["qis"] = _missing()

    try:
        ms = getattr(api, "MODEL_SWITCH", {}) or {}
        d["model_switch"] = {"active": bool(ms.get("active"))}
    except Exception:
        d["model_switch"] = {"active": False}
    return d


async def get_status(api=None):
    """带 2 秒缓存的状态快照；任何异常都回降级快照，不抛。"""
    api = api or _API
    now = time.time()
    if _CACHE["v"] is not None and (now - _CACHE["t"]) < _TTL:
        return _CACHE["v"]
    version = ""
    try:
        version = getattr(api, "VERSION", "") if api is not None else ""
    except Exception:
        pass
    if api is None:
        data = _fallback(version)
    else:
        try:
            data = await _collect(api)
        except Exception:
            data = _fallback(version)
    _CACHE["t"] = time.time()
    _CACHE["v"] = data
    return data


# ------------------------------------------------------------------ 展示串（Python 首屏与 JS 刷新保持一致）

def _mode_strings(mode, services):
    if not isinstance(mode, dict) or mode.get("available") is False:
        return _MISSING_TEXT, _MISSING_TEXT
    label = mode.get("label") or "未知"
    if mode.get("switching"):
        val = "切换中 · 目标 %s" % (mode.get("target") or "?")
        hint = "进度 %s%%" % (mode.get("progress") or 0)
        return val, hint
    svc = ""
    if isinstance(services, dict) and services.get("available"):
        llm = services.get("llm_up")
        comfy = services.get("comfy_up")
        svc = "文本模型%s · 出图模型%s" % (
            "在线" if llm else ("离线" if llm is False else "未知"),
            "在线" if comfy else ("离线" if comfy is False else "未知"))
    return label, (svc or _MISSING_TEXT)


def _model_strings(model):
    if not isinstance(model, dict) or not model.get("available"):
        return _MISSING_TEXT, _MISSING_TEXT
    val = model.get("name") or model.get("alias") or _MISSING_TEXT
    parts = []
    if model.get("alias") and model.get("name") and model.get("alias") != model.get("name"):
        parts.append("别名 %s" % model.get("alias"))
    if model.get("n_ctx"):
        try:
            parts.append("%dK 上下文" % int(round(int(model["n_ctx"]) / 1024.0)))
        except Exception:
            pass
    if model.get("quant"):
        parts.append(str(model.get("quant")))
    if model.get("vision"):
        parts.append("支持视觉")
    return val, (" · ".join(parts) or _MISSING_TEXT)


def _gpu_strings(gpu):
    if not isinstance(gpu, dict) or not gpu.get("available"):
        return _MISSING_TEXT, "—", 0, _MISSING_TEXT
    val = "%d / %d MB" % (gpu.get("used_mb") or 0, gpu.get("total_mb") or 0)
    pct = gpu.get("pct")
    pct_s = ("%s%%" % pct) if pct is not None else "—"
    bar = max(0, min(100, float(pct or 0)))
    temp = gpu.get("temp_c")
    util = gpu.get("util_pct")
    hint = "温度 %s · 利用率 %s" % (
        ("%d ℃" % temp) if temp is not None else "—",
        ("%d%%" % util) if util is not None else "—")
    return val, pct_s, bar, hint


def _ram_strings(ram, jobs=None):
    if not isinstance(ram, dict) or not ram.get("available"):
        return _MISSING_TEXT, "—", 0, _MISSING_TEXT
    total = ram.get("total_mb") or 0
    used = ram.get("used_mb") or 0
    free = ram.get("free_mb") or 0
    val = "%.1f / %.1f GB" % (used / 1024.0, total / 1024.0)
    pct = ram.get("pct")
    pct_s = ("%s%%" % pct) if pct is not None else "—"
    bar = max(0, min(100, float(pct or 0)))
    return val, pct_s, bar, "空闲 %.1f GB" % (free / 1024.0)


def _queue_strings(queue, jobs):
    if not isinstance(queue, dict) or not queue.get("available"):
        return _MISSING_TEXT, _MISSING_TEXT
    val = "等待 %d · 运行 %d" % (queue.get("waiting") or 0, queue.get("running") or 0)
    j = jobs if isinstance(jobs, dict) else {}
    jt = j.get("total")
    jr = j.get("running")
    hint = "队列累计 %d 条 · 输出任务 %s（运行 %s）" % (
        queue.get("all") or 0, "—" if jt is None else jt, "—" if jr is None else jr)
    return val, hint


def _links_strings(links):
    if not isinstance(links, dict) or links.get("available") is False:
        return "Tailnet 未知", "unknown", "公网 未知", "unknown", _MISSING_TEXT
    def one(name, v):
        if v is True:
            return "%s 正常" % name, "ok"
        if v is False:
            return "%s 异常" % name, "bad"
        return "%s 未知" % name, "unknown"
    t_txt, t_cls = one("Tailnet", links.get("tailnet"))
    p_txt, p_cls = one("公网", links.get("public"))
    if links.get("checked_at_local"):
        hint = "自检时间 %s" % links.get("checked_at_local")
        if links.get("tailnet_peers") is not None:
            hint += " · 在线节点 %s" % links.get("tailnet_peers")
    else:
        hint = "自检尚未完成"
    return t_txt, t_cls, p_txt, p_cls, hint


def _misc_string(opts):
    qis = opts.get("qis") if isinstance(opts.get("qis"), dict) else {}
    if qis.get("available"):
        if qis.get("ok"):
            state = "已过期" if qis.get("stale") else "正常"
        else:
            state = "异常"
        q = "因子数据 %s%s · %s 项" % (state, ("（%s）" % qis.get("asOf")) if qis.get("asOf") else "",
                                    qis.get("count") or 0)
    else:
        q = "因子数据 " + _MISSING_TEXT
    ms = opts.get("model_switch") if isinstance(opts.get("model_switch"), dict) else {}
    return "%s · 模型切换 %s" % (q, "进行中" if ms.get("active") else "空闲")


def _health_initial(health):
    h = health if isinstance(health, dict) else {}
    lvl = h.get("level") or "unknown"
    if lvl not in ("ok", "degraded", "unknown"):
        lvl = "unknown"
    return _clean(h.get("text") or _MISSING_TEXT, 40), lvl


# ------------------------------------------------------------------ HTML/CSS/JS

_CSS = """
:root{color-scheme:dark;--bg:#0b1020;--card:#121a2e;--line:#23304d;--fg:#e6ecf7;--mut:#8ea0c0;
--acc:#3b82f6;--ok:#4ade80;--warn:#fbbf24;--bad:#f87171}
*{box-sizing:border-box}
html,body{margin:0;padding:0;background:var(--bg);color:var(--fg);
font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
-webkit-text-size-adjust:100%}
.wrap{max-width:760px;margin:0 auto;padding:24px 14px 36px}
.top{display:flex;flex-direction:column;gap:6px;margin-bottom:16px}
.title-row{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
h1{font-size:22px;margin:0;letter-spacing:.02em}
.pill{font-size:12px;font-weight:600;padding:4px 10px;border-radius:999px;border:1px solid var(--line);color:var(--mut)}
.pill.ok{color:#0b1020;background:var(--ok);border-color:var(--ok)}
.pill.degraded{color:#0b1020;background:var(--warn);border-color:var(--warn)}
.pill.unknown{color:var(--fg);background:#27324d;border-color:#27324d}
.sub{color:var(--mut);font-size:12px}
.grid{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px 16px 14px;
box-shadow:0 8px 24px rgba(0,0,0,.25);min-height:104px}
.card.wide{grid-column:1 / -1;min-height:0}
.k{color:var(--mut);font-size:12px;letter-spacing:.06em;margin-bottom:8px}
.v{font-size:20px;font-weight:650;line-height:1.3;word-break:break-word}
.v.small{font-size:15px}
.pct{float:right;font-size:15px;color:var(--mut);font-weight:600;margin-left:8px}
.bar{height:7px;background:#1d2942;border-radius:999px;overflow:hidden;margin-top:10px}
.bar>i{display:block;height:100%;width:0;background:var(--acc);border-radius:999px;transition:width .4s}
.bar>i.hot{background:var(--warn)}
.hint{color:var(--mut);font-size:12px;line-height:1.6;margin-top:8px;word-break:break-word}
.badges{display:flex;gap:8px;flex-wrap:wrap;font-size:14px}
.badge{padding:4px 10px;border-radius:999px;border:1px solid var(--line)}
.badge.ok{color:var(--ok);border-color:rgba(74,222,128,.45);background:rgba(74,222,128,.08)}
.badge.bad{color:var(--bad);border-color:rgba(248,113,113,.45);background:rgba(248,113,113,.08)}
.badge.unknown{color:var(--mut)}
.foot{color:var(--mut);font-size:12px;line-height:1.9;margin-top:16px;text-align:center}
.netwarn{min-height:18px;color:var(--warn);font-size:12px;margin-top:10px}
@media (max-width:560px){.grid{grid-template-columns:1fr}.wrap{padding:18px 10px 28px}
.v{font-size:19px}.card{padding:14px}}
@media (prefers-reduced-motion:reduce){.bar>i{transition:none}}
"""

_JS = """
(function(){
  var $ = function(id){ return document.getElementById(id); };
  function set(id, text){ var el = $(id); if (el) el.textContent = text; }
  function avail(s){ return !!(s && s.available !== false); }
  function MISS(){ return '\u8be5\u9879\u6682\u7f3a'; }
  function str(v){ return (v === null || v === undefined) ? '' : String(v); }
  function fmtUptime(sec){
    sec = Math.max(0, parseInt(sec || 0, 10) || 0);
    var d = Math.floor(sec/86400), h = Math.floor((sec%86400)/3600), m = Math.floor((sec%3600)/60), s = sec%60;
    if (d) return d + ' \u5929 ' + h + ' \u5c0f\u65f6 ' + m + ' \u5206';
    if (h) return h + ' \u5c0f\u65f6 ' + m + ' \u5206';
    if (m) return m + ' \u5206 ' + s + ' \u79d2';
    return s + ' \u79d2';
  }
  function barEl(id, pct){
    var el = $(id); if (!el) return;
    var w = Math.max(0, Math.min(100, Number(pct) || 0));
    el.style.width = w + '%';
    el.className = (w >= 88) ? 'hot' : '';
  }
  function oneLink(name, v){
    if (v === true) return [name + ' \u6b63\u5e38', 'ok'];
    if (v === false) return [name + ' \u5f02\u5e38', 'bad'];
    return [name + ' \u672a\u77e5', 'unknown'];
  }
  function apply(d){
    if (!d || !d.ok) return;
    var h = d.health || {};
    var pill = $('healthPill');
    if (pill){ pill.textContent = h.text || MISS(); pill.className = 'pill ' + (h.level || 'unknown'); }
    set('updatedAt', '\u66f4\u65b0\u4e8e ' + (d.time_local || '\u2014'));

    var mode = d.mode || {}, svc = d.services || {};
    if (avail(mode)){
      if (mode.switching){
        set('modeVal', '\u5207\u6362\u4e2d \u00b7 \u76ee\u6807 ' + (mode.target || '?'));
        set('modeHint', '\u8fdb\u5ea6 ' + (mode.progress || 0) + '%');
      } else {
        set('modeVal', mode.label || '\u672a\u77e5');
        if (avail(svc)){
          set('modeHint', '\u6587\u672c\u6a21\u578b' + (svc.llm_up ? '\u5728\u7ebf' : (svc.llm_up === false ? '\u79bb\u7ebf' : '\u672a\u77e5')) +
            ' \u00b7 \u51fa\u56fe\u6a21\u578b' + (svc.comfy_up ? '\u5728\u7ebf' : (svc.comfy_up === false ? '\u79bb\u7ebf' : '\u672a\u77e5')));
        } else { set('modeHint', MISS()); }
      }
    } else { set('modeVal', MISS()); set('modeHint', MISS()); }

    var model = d.model || {};
    if (avail(model) && (model.name || model.alias)){
      set('modelVal', model.name || model.alias);
      var parts = [];
      if (model.alias && model.name && model.alias !== model.name) parts.push('\u522b\u540d ' + model.alias);
      if (model.n_ctx) parts.push(Math.round(Number(model.n_ctx)/1024) + 'K \u4e0a\u4e0b\u6587');
      if (model.quant) parts.push(str(model.quant));
      if (model.vision) parts.push('\u652f\u6301\u89c6\u89c9');
      set('modelHint', parts.length ? parts.join(' \u00b7 ') : MISS());
    } else { set('modelVal', MISS()); set('modelHint', MISS()); }

    var gpu = d.gpu || {};
    if (avail(gpu)){
      set('gpuVal', (gpu.used_mb || 0) + ' / ' + (gpu.total_mb || 0) + ' MB');
      set('gpuPct', gpu.pct === null || gpu.pct === undefined ? '\u2014' : gpu.pct + '%');
      barEl('gpuBar', gpu.pct);
      set('gpuHint', '\u6e29\u5ea6 ' + (gpu.temp_c === null || gpu.temp_c === undefined ? '\u2014' : gpu.temp_c + ' \u2103') +
        ' \u00b7 \u5229\u7528\u7387 ' + (gpu.util_pct === null || gpu.util_pct === undefined ? '\u2014' : gpu.util_pct + '%'));
    } else {
      set('gpuVal', MISS()); set('gpuPct', '\u2014'); barEl('gpuBar', 0); set('gpuHint', MISS());
    }

    var ram = d.ram || {};
    if (avail(ram) && ram.total_mb){
      set('ramVal', ((ram.used_mb || 0)/1024).toFixed(1) + ' / ' + (ram.total_mb/1024).toFixed(1) + ' GB');
      set('ramPct', ram.pct === null || ram.pct === undefined ? '\u2014' : ram.pct + '%');
      barEl('ramBar', ram.pct);
      set('ramHint', '\u7a7a\u95f2 ' + ((ram.free_mb || 0)/1024).toFixed(1) + ' GB');
    } else {
      set('ramVal', MISS()); set('ramPct', '\u2014'); barEl('ramBar', 0); set('ramHint', MISS());
    }

    var q = d.queue || {}, jobs = d.jobs || {};
    if (avail(q)){
      set('queueVal', '\u7b49\u5f85 ' + (q.waiting || 0) + ' \u00b7 \u8fd0\u884c ' + (q.running || 0));
      set('queueHint', '\u961f\u5217\u7d2f\u8ba1 ' + (q.all || 0) + ' \u6761 \u00b7 \u8f93\u51fa\u4efb\u52a1 ' +
        (jobs.total === null || jobs.total === undefined ? '\u2014' : jobs.total) +
        '\uff08\u8fd0\u884c ' + (jobs.running === null || jobs.running === undefined ? '\u2014' : jobs.running) + '\uff09');
    } else { set('queueVal', MISS()); set('queueHint', MISS()); }

    var links = d.links || {};
    var t = oneLink('Tailnet', links.tailnet), p = oneLink('\u516c\u7f51', links.public);
    var te = $('linkTailnet'), pe = $('linkPublic');
    if (te){ te.textContent = t[0]; te.className = 'badge ' + t[1]; }
    if (pe){ pe.textContent = p[0]; pe.className = 'badge ' + p[1]; }
    if (links.available !== false && links.checked_at_local){
      set('linksHint', '\u81ea\u68c0\u65f6\u95f4 ' + links.checked_at_local +
        (links.tailnet_peers === null || links.tailnet_peers === undefined ? '' : ' \u00b7 \u5728\u7ebf\u8282\u70b9 ' + links.tailnet_peers));
    } else { set('linksHint', links.available === false ? MISS() : '\u81ea\u68c0\u5c1a\u672a\u5b8c\u6210'); }

    var qis = d.qis || {}, ms = d.model_switch || {};
    var qtext;
    if (avail(qis)){
      qtext = '\u56e0\u5b50\u6570\u636e ' + (qis.ok ? (qis.stale ? '\u5df2\u8fc7\u671f' : '\u6b63\u5e38') : '\u5f02\u5e38') +
        (qis.asOf ? '\uff08' + qis.asOf + '\uff09' : '') + ' \u00b7 ' + (qis.count || 0) + ' \u9879';
    } else { qtext = '\u56e0\u5b50\u6570\u636e ' + MISS(); }
    set('miscLine', qtext + ' \u00b7 \u6a21\u578b\u5207\u6362 ' + (ms.active ? '\u8fdb\u884c\u4e2d' : '\u7a7a\u95f2'));

    set('verLine', 'wb_api v' + (d.version || '\u2014'));
    set('timeLine', '\u670d\u52a1\u65f6\u95f4 ' + (d.time_local || '\u2014'));
    set('upLine', '\u5df2\u8fd0\u884c ' + fmtUptime(d.uptime_sec));
  }
  var busy = false;
  function refresh(){
    if (busy) return; busy = true;
    var ctl = (typeof AbortController !== 'undefined') ? new AbortController() : null;
    var timer = setTimeout(function(){ if (ctl) ctl.abort(); }, 8000);
    fetch('/status.json', {cache:'no-store', credentials:'omit', signal: ctl ? ctl.signal : undefined})
      .then(function(r){ if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(function(d){ apply(d); set('netWarn', ''); })
      .catch(function(e){ set('netWarn', '\u5237\u65b0\u5931\u8d25\uff1a' + (e && e.name === 'AbortError' ? '\u8d85\u65f6' : '\u7f51\u7edc\u4e0d\u53ef\u7528') + '\uff08\u4ecd\u663e\u793a\u4e0a\u4e00\u6b21\u6570\u636e\uff09'); })
      .then(function(){ clearTimeout(timer); busy = false; });
  }
  setInterval(refresh, 10000);
  if (typeof document !== 'undefined'){
    document.addEventListener('visibilitychange', function(){ if (!document.hidden) refresh(); });
  }
})();
"""

_PAGE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
<meta name="color-scheme" content="dark">
<title>服务状态 · example.com</title>
<style>__CSS__</style>
</head>
<body>
<main class="wrap">
<header class="top">
  <div class="title-row"><h1>服务状态</h1><span id="healthPill" class="pill __HCLS__">__HTXT__</span></div>
  <div class="sub"><span id="updatedAt">更新于 __TIMEL__</span> · 每 10 秒自动刷新</div>
</header>
<section class="grid">
  <article class="card">
    <div class="k">当前模式</div>
    <div class="v" id="modeVal">__MODEVAL__</div>
    <div class="hint" id="modeHint">__MODEHINT__</div>
  </article>
  <article class="card">
    <div class="k">模型</div>
    <div class="v small" id="modelVal">__MODELVAL__</div>
    <div class="hint" id="modelHint">__MODELHINT__</div>
  </article>
  <article class="card">
    <div class="k">GPU 显存</div>
    <div class="v"><span id="gpuVal">__GPUVAL__</span><span class="pct" id="gpuPct">__GPUPCT__</span></div>
    <div class="bar"><i id="gpuBar" style="width:__GPUBAR__%"></i></div>
    <div class="hint" id="gpuHint">__GPUHINT__</div>
  </article>
  <article class="card">
    <div class="k">内存 RAM</div>
    <div class="v"><span id="ramVal">__RAMVAL__</span><span class="pct" id="ramPct">__RAMPCT__</span></div>
    <div class="bar"><i id="ramBar" style="width:__RAMBAR__%"></i></div>
    <div class="hint" id="ramHint">__RAMHINT__</div>
  </article>
  <article class="card">
    <div class="k">任务队列</div>
    <div class="v" id="queueVal">__QUEUEVAL__</div>
    <div class="hint" id="queueHint">__QUEUEHINT__</div>
  </article>
  <article class="card">
    <div class="k">链路自检</div>
    <div class="v badges"><span class="badge __TCLS__" id="linkTailnet">__TTXT__</span><span class="badge __PCLS__" id="linkPublic">__PTXT__</span></div>
    <div class="hint" id="linksHint">__LINKSHINT__</div>
  </article>
  <article class="card wide">
    <div class="k">数据与其他</div>
    <div class="hint" id="miscLine">__MISC__</div>
  </article>
</section>
<div id="netWarn" class="netwarn" role="status" aria-live="polite"></div>
<footer class="foot">
  <span id="verLine">wb_api v__VER__</span> · <span id="timeLine">服务时间 __TIMEL__</span> · <span id="upLine">已运行 __UPTIME__</span>
</footer>
</main>
<script>__JS__</script>
</body>
</html>
"""


def _esc(v):
    return html.escape(str(v if v is not None else ""), quote=True)


def render_page(d):
    """服务端首屏渲染（无 JS 也能看）；JS 每 10 秒用 /status.json 原地刷新。"""
    try:
        health_txt, health_cls = _health_initial(d.get("health"))
        mode_val, mode_hint = _mode_strings(d.get("mode"), d.get("services"))
        model_val, model_hint = _model_strings(d.get("model"))
        gpu_val, gpu_pct, gpu_bar, gpu_hint = _gpu_strings(d.get("gpu"))
        ram_val, ram_pct, ram_bar, ram_hint = _ram_strings(d.get("ram"), d.get("jobs"))
        queue_val, queue_hint = _queue_strings(d.get("queue"), d.get("jobs"))
        t_txt, t_cls, p_txt, p_cls, links_hint = _links_strings(d.get("links"))
        misc = _misc_string(d)
        repl = {
            "__CSS__": _CSS, "__JS__": _JS,
            "__HCLS__": _esc(health_cls), "__HTXT__": _esc(health_txt),
            "__TIMEL__": _esc(d.get("time_local") or "—"),
            "__MODEVAL__": _esc(mode_val), "__MODEHINT__": _esc(mode_hint),
            "__MODELVAL__": _esc(model_val), "__MODELHINT__": _esc(model_hint),
            "__GPUVAL__": _esc(gpu_val), "__GPUPCT__": _esc(gpu_pct),
            "__GPUBAR__": _esc(round(float(gpu_bar), 1)), "__GPUHINT__": _esc(gpu_hint),
            "__RAMVAL__": _esc(ram_val), "__RAMPCT__": _esc(ram_pct),
            "__RAMBAR__": _esc(round(float(ram_bar), 1)), "__RAMHINT__": _esc(ram_hint),
            "__QUEUEVAL__": _esc(queue_val), "__QUEUEHINT__": _esc(queue_hint),
            "__TTXT__": _esc(t_txt), "__TCLS__": _esc(t_cls),
            "__PTXT__": _esc(p_txt), "__PCLS__": _esc(p_cls),
            "__LINKSHINT__": _esc(links_hint), "__MISC__": _esc(misc), "__VER__": _esc(d.get("version") or ""),
            "__UPTIME__": _esc(_fmt_uptime(d.get("uptime_sec") or 0)),
        }
        out = _PAGE
        for k, v in repl.items():
            out = out.replace(k, v)
        return out
    except Exception:
        # 渲染兜底：最小可用页（仍然是 200 HTML，不 500）
        return ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
                "<title>服务状态 · example.com</title></head>"
                "<body style=\"background:#0b1020;color:#e6ecf7;font-family:sans-serif;padding:24px\">"
                "<h1>服务状态</h1><p>页面渲染暂不可用，数据请见 <a style=\"color:#3b82f6\" "
                "href=\"/status.json\">/status.json</a>。</p></body></html>")


def _headers(cache_control="no-store"):
    return {
        "Cache-Control": cache_control,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Access-Control-Expose-Headers": _CORS_EXPOSE,
    }


def _html_headers(cache_control="no-store"):
    h = _headers(cache_control)
    h["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'")
    return h


def _resp_ms(t0):
    """handler 起点到现在的耗时（毫秒，1 位小数）。计时异常一律回 "0.0"，绝不因此抛错。"""
    try:
        ms = (time.perf_counter() - t0) * 1000.0
        if ms != ms or ms < 0:
            ms = 0.0
        return "%.1f" % ms
    except Exception:
        return "0.0"


def _timed(h, t0):
    """取数/渲染完成后写入耗时头：X-WB-Resp-Ms 与标准 Server-Timing（同源同值）。"""
    ms = _resp_ms(t0)
    h["X-WB-Resp-Ms"] = ms
    h["Server-Timing"] = "app;dur=%s" % ms
    return h


async def h_status_json(request):
    t0 = time.perf_counter()
    d = await get_status()
    return web.json_response(d, headers=_timed(_headers(_CACHE_JSON), t0))


async def h_status_page(request):
    t0 = time.perf_counter()
    d = await get_status()
    body = render_page(d)
    return web.Response(text=body, content_type="text/html", charset="utf-8",
                        headers=_timed(_html_headers(_CACHE_PAGE), t0))


def register(app, api=None):
    """在 wb_api.make_app() 的兜底路由之前调用：api=sys.modules[__name__]。"""
    global _API
    _API = api
    app.router.add_get("/status", h_status_page)
    app.router.add_get("/status.json", h_status_json)
    return True
