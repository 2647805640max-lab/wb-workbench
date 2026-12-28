# -*- coding: utf-8 -*-
"""轮内工具结果护栏 + 大输出外置（v1.0, 2026-12-21）。

方案 §9.3 / §11：
  · 每次工具返回后增量计 token；
  · 单次输出超阈值（默认 6000 tok）→ 立即外置到工作区文件，上下文只回
    「摘要 + 路径 + 关键行号」；需要时用 read_file 二次精读；
  · 单轮（一个用户请求）工具总增量上限（默认 24000 tok）→ 超了强制收束；
  · 轮前检查拦不住单轮工具风暴 —— 这层在 MCP server 返回结果之前执行。

跨进程状态
----------
pi 同时连两个 MCP HTTP server（wb-tools / wb-coding），每个工具返回都来自不同
进程；同一轮的账本必须共享。做法：
  · pi_engine 每轮生成 run_id，写进本次运行的 mcp.json 的 X-WB-Context-Run 头；
  · wb_mcp_http 中间件把该头塞进 contextvar → 工具 handler 里 current_run() 拿到；
  · 账本 = state/context/runs/<run_id>.json（O_EXCL 文件锁，msvcrt 不用）；
  · 外置文件 = state/context/overflow/<run_id>/<seq>_<tool>.txt。

没有 run_id（手工 stdio server / 直接 MCP 调用）→ 原样透传（legacy 安全）。
"""
import contextlib
import contextvars
import json
import os
import re
import time
import uuid
from pathlib import Path

import context_config as cc

ROOT = Path(__file__).resolve().parent

CURRENT_RUN = contextvars.ContextVar("wb_context_run", default="")
_RUN_RE = re.compile(r"^[0-9a-f]{8,32}$")


def set_current_run(run_id):
    try:
        CURRENT_RUN.set(str(run_id or ""))
    except Exception:
        pass


def reset_current_run(token):
    try:
        CURRENT_RUN.reset(token)
    except Exception:
        pass


def current_run():
    try:
        v = CURRENT_RUN.get() or ""
        return v if _RUN_RE.match(v) else ""
    except Exception:
        return ""


def _gcfg(cfg=None):
    return (cfg or cc.load()).get("in_round_guard") or {}


def _root_path(rel):
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p


def run_dir(cfg=None):
    return _root_path(_gcfg(cfg).get("run_dir") or "state/context/runs")


def overflow_root(cfg=None):
    return _root_path(_gcfg(cfg).get("overflow_dir") or "state/context/overflow")


def _run_file(run_id, cfg=None):
    return run_dir(cfg) / ("%s.json" % run_id)


def _tokens(text):
    try:
        from context_manager import estimate_tokens
        return estimate_tokens(text)
    except Exception:
        return max(1, len(str(text or "")) // 3)


# ---------------------------------------------------------------- run 账本

def new_run(meta=None, cfg=None):
    """生成一个 run_id，写初账本；顺手清理过期的 run/overflow 目录。"""
    rid = uuid.uuid4().hex[:12]
    d = run_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    st = {"run_id": rid, "started": time.time(), "calls": 0,
          "turn_tool_tokens": 0, "raw_tool_tokens": 0, "peak_turn_tool_tokens": 0,
          "single_exceeded": 0, "externalized": 0, "turn_limit_hit": 0,
          "history": [], "meta": meta or {}}
    _atomic_write(_run_file(rid, cfg), json.dumps(st, ensure_ascii=False))
    try:
        _cleanup_old(cfg)
    except Exception:
        pass
    return rid


def _cleanup_old(cfg=None, keep_days=None):
    keep = float(keep_days if keep_days is not None else _gcfg(cfg).get("keep_days", 2))
    cutoff = time.time() - keep * 86400
    n = 0
    for base in (run_dir(cfg), overflow_root(cfg)):
        if not base.exists():
            continue
        for p in base.iterdir():
            try:
                if p.stat().st_mtime < cutoff:
                    if p.is_dir():
                        import shutil
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        p.unlink()
                    n += 1
            except Exception:
                pass
    return n


def _atomic_write(p, text):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".%d.tmp" % os.getpid())
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)


def _load_state(run_id, cfg=None):
    try:
        return json.loads(_run_file(run_id, cfg).read_text(encoding="utf-8"))
    except Exception:
        return {"run_id": run_id, "started": time.time(), "calls": 0,
                "turn_tool_tokens": 0, "raw_tool_tokens": 0,
                "peak_turn_tool_tokens": 0, "single_exceeded": 0,
                "externalized": 0, "turn_limit_hit": 0, "history": [], "meta": {}}


def read_run(run_id, cfg=None):
    if not run_id or not _RUN_RE.match(str(run_id)):
        return {}
    return _load_state(run_id, cfg)


@contextlib.contextmanager
def _lock(run_id, cfg=None, timeout=2.0):
    d = run_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    p = d / (".%s.lock" % run_id)
    t0 = time.time()
    got = False
    while True:
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            got = True
            break
        except FileExistsError:
            try:
                if p.exists() and time.time() - p.stat().st_mtime > 10:
                    p.unlink()              # 死锁残留
                    continue
            except Exception:
                pass
            if time.time() - t0 > timeout:
                break
            time.sleep(0.004)
    try:
        yield got
    finally:
        if got:
            try:
                p.unlink()
            except Exception:
                pass


# ---------------------------------------------------------------- 外置摘要

_KEY_RE = re.compile(r"(error|hint|truncated|saved|path|file|line|offset|ok|fail|错误|失败|"
                     r"成功|合计|总计|关键|结论|异常|Traceback|Warning|返回|结果)", re.I)


def _brief(x, n=160):
    s = " ".join(str(x or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _summarize(text, limit_chars=700, preview_chars=240):
    """结构化摘要（非简单截头）：JSON → 关键字段/数组计数/首尾样本；文本→首尾+关键行。"""
    text = str(text or "")
    try:
        obj = json.loads(text)
    except Exception:
        obj = None
    if isinstance(obj, dict):
        parts = []
        ok = obj.get("ok")
        if ok is not None:
            parts.append("ok=%s" % ok)
        for k, v in obj.items():
            if k == "ok":
                continue
            if isinstance(v, (str, int, float, bool)) or v is None:
                parts.append("%s=%s" % (k, _brief(v, 160)))
            elif isinstance(v, list):
                parts.append("%s[%d]" % (k, len(v)))
                for x in v[:2]:
                    parts.append("  · " + _brief(json.dumps(x, ensure_ascii=False), 150))
                if len(v) > 2:
                    parts.append("  · …末条: " + _brief(json.dumps(v[-1], ensure_ascii=False), 120))
            elif isinstance(v, dict):
                parts.append("%s={%s}" % (k, "、".join(list(v.keys())[:8])))
        s = "\n".join(parts)
        if len(s) > limit_chars:
            s = s[:limit_chars].rsplit("\n", 1)[0] + "\n…"
        return s or _brief(text, preview_chars)
    if isinstance(obj, list):
        s = "list[%d]: %s … %s" % (len(obj), _brief(json.dumps(obj[0], ensure_ascii=False), 160) if obj else "",
                                   _brief(json.dumps(obj[-1], ensure_ascii=False), 160) if obj else "")
        return s[:limit_chars]
    lines = text.splitlines()
    picked, used = [], 0
    for ln in lines[:6] + [l for l in lines if _KEY_RE.search(l)][:8] + lines[-3:]:
        t = _brief(ln, 220)
        if t and t not in picked and used + len(t) <= limit_chars - 30:
            picked.append(t)
            used += len(t) + 1
    if not picked:
        return _brief(text, preview_chars)
    return "\n".join(picked)[:limit_chars]


def _safe_tool(name):
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", str(name or "tool"))[:40]


def _externalize(run_id, seq, tool_name, text, cfg=None):
    d = overflow_root(cfg) / run_id
    d.mkdir(parents=True, exist_ok=True)
    p = d / ("%03d_%s.txt" % (seq, _safe_tool(tool_name)))
    tmp = p.with_name(p.name + ".%d.tmp" % os.getpid())
    tmp.write_text(str(text or ""), encoding="utf-8")
    os.replace(tmp, p)
    return p


def _guard_event(cfg, rec):
    try:
        p = ROOT / "state" / "context" / "guard_events.jsonl"
        p.parent.mkdir(parents=True, exist_ok=True)
        rec = dict(rec or {})
        rec.setdefault("event", "guard_tool")      # context_metrics.summarize 按这个聚合
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 主入口

def apply_guard(run_id, tool_name, text, cfg=None, meta=None):
    """在 MCP 返回前过护栏。返回 (new_text, info)。

    无 run_id / guard 关闭 → 原样返回（info.action = passthrough）。
    """
    cfg = cfg or cc.load()
    g = _gcfg(cfg)
    if not run_id or not _RUN_RE.match(str(run_id)) or not g.get("enabled", True):
        return text, {"action": "passthrough"}
    single = int(g.get("single_tool_result_limit") or 6000)
    turn_limit = int(g.get("turn_tool_delta_limit") or 24000)
    ext_on = bool(g.get("externalize_over_limit", True))
    summary_chars = int(g.get("summary_chars") or 700)
    raw_tokens = _tokens(text)

    with _lock(run_id, cfg) as got:
        st = _load_state(run_id, cfg)
        st["calls"] = int(st.get("calls") or 0) + 1
        seq = st["calls"]
        before = int(st.get("turn_tool_tokens") or 0)
        action = "accept"
        out = text
        path = ""
        force_converge = False
        if raw_tokens > single:
            st["single_exceeded"] = int(st.get("single_exceeded") or 0) + 1
            action = "externalized" if ext_on else "truncated"
        if before + raw_tokens > turn_limit:
            st["turn_limit_hit"] = int(st.get("turn_limit_hit") or 0) + 1
            action = "externalized" if ext_on else "truncated"
            force_converge = True
        if action in ("externalized", "truncated"):
            try:
                ok0 = None
                try:
                    _o = json.loads(text)
                    if isinstance(_o, dict) and "ok" in _o:
                        ok0 = _o.get("ok")
                except Exception:
                    pass
                if before >= turn_limit:
                    # 已到单轮上限：不再回摘要（防止靠摘要继续膨胀），只回指针+收束指令
                    action = "turn_limit_stub"
                    path = str(_externalize(run_id, seq, tool_name, text, cfg)) if ext_on else ""
                    stub = {"ok": ok0 if ok0 is not None else True, "truncated": True,
                            "externalized": bool(path),
                            "guard": {"action": action, "raw_tokens": raw_tokens,
                                      "turn_tool_tokens": before, "turn_limit": turn_limit},
                            "saved_path": path,
                            "message": "【轮内护栏】本轮工具返回已累计 %d tokens（上限 %d）。"
                                       "停止继续调用工具，立刻总结当前进展；需要细节按 saved_path 用 read_file 精读。" % (
                                           before, turn_limit)}
                    out = json.dumps(stub, ensure_ascii=False)
                    delivered = _tokens(out)
                else:
                    path = str(_externalize(run_id, seq, tool_name, text, cfg)) if ext_on else ""
                    summary = _summarize(text, summary_chars, int(g.get("preview_chars") or 240))
                    if action == "truncated":
                        summary = summary[: max(120, summary_chars // 2)]
                    payload = {"ok": ok0 if ok0 is not None else True,
                               "truncated": True, "externalized": bool(path),
                               "guard": {"action": action, "raw_tokens": raw_tokens,
                                         "single_limit": single, "turn_limit": turn_limit,
                                         "turn_tool_tokens": before, "run_id": run_id},
                               "summary": summary, "saved_path": path,
                               "hint": ("工具原始输出约 %d tokens（单次上限 %d）。完整输出已外置到 "
                                        "saved_path；上下文只保留摘要。需要细节用 read_file(path=saved_path, "
                                        "offset=..., limit=...) 或 search_files 精读关键行，别整篇重读。"
                                        % (raw_tokens, single)) if path else
                                       "输出超限，已截断；不要整篇重读，按需缩小范围。"}
                    if force_converge:
                        payload["force_converge"] = (
                            "【轮内护栏】本轮工具累计已达/超过上限 %d tokens。"
                            "先总结当前进展、停止继续调工具；确需细节只读 saved_path 的关键行。" % turn_limit)
                    out = json.dumps(payload, ensure_ascii=False)
                    delivered = _tokens(out)
                    if action == "externalized":
                        st["externalized"] = int(st.get("externalized") or 0) + 1
            except Exception as e:
                # 护栏自身失败不能吞掉工具结果：退回原样（安全降级）
                out = text
                delivered = raw_tokens
                action = "guard_error:%s" % type(e).__name__
        else:
            delivered = raw_tokens
        st["turn_tool_tokens"] = before + delivered
        st["raw_tool_tokens"] = int(st.get("raw_tool_tokens") or 0) + raw_tokens
        st["peak_turn_tool_tokens"] = max(int(st.get("peak_turn_tool_tokens") or 0),
                                          st["turn_tool_tokens"])
        hist = st.get("history") or []
        hist.append({"n": seq, "tool": tool_name, "raw_tokens": raw_tokens,
                     "delivered_tokens": delivered, "action": action,
                     "saved_path": path})
        st["history"] = hist[-50:]
        _atomic_write(_run_file(run_id, cfg), json.dumps(st, ensure_ascii=False))
    info = {"action": action, "raw_tokens": raw_tokens, "delivered_tokens": delivered,
            "turn_tool_tokens": st["turn_tool_tokens"], "turn_limit": turn_limit,
            "single_limit": single, "saved_path": path, "n": seq, "tool": tool_name,
            "externalized": bool(path)}
    _guard_event(cfg, dict({"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "run_id": run_id}, **info))
    return out, info


def run_stats(run_id, cfg=None):
    """给 pi_engine 的 done 事件用：本轮护栏汇总。"""
    st = read_run(run_id, cfg)
    if not st:
        return {}
    return {"calls": st.get("calls", 0),
            "raw_tool_tokens": st.get("raw_tool_tokens", 0),
            "delivered_tool_tokens": st.get("turn_tool_tokens", 0),
            "peak_turn_tool_tokens": st.get("peak_turn_tool_tokens", 0),
            "single_exceeded": st.get("single_exceeded", 0),
            "externalized": st.get("externalized", 0),
            "turn_limit_hit": st.get("turn_limit_hit", 0)}
