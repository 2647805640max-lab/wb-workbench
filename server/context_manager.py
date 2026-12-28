# -*- coding: utf-8 -*-
"""统一 ContextManager —— 单一预算管家（v1.0, 2026-12-21）。

替代原来「48k 规则轮换 (_prep_rotation) + pi 内置 compaction」两个互不知情的预算逻辑。

职责（方案 §9 / §5.2 / §6）：
  · 实时 token 账本：L1 静态 / L2 工具 / L3 注入(四区常驻+本次召回) / L4 工作记忆 / 输出预留
  · 阈值决策：soft_fold → soft_compress → hard_compress(结构化轮换) → pi_fallback(最后兜底)
  · 四区常驻硬预算 + 按分数淘汰；绝不挤占输出预留（l3 ≤ budgets.l3_injected）
  · 打分：来源 × 时间衰减 × 相关度 × 真值因子 × 用户优先级 × 使用反馈 − 冲突惩罚（0-1）
  · 分桶：full_inject ≥ .80 / summary_pointer ≥ .55 / pointer_only ≥ .35 / drop
  · 消歧：shadow 模式只记录 would_bucket，不硬门控（先 shadow 再 active）
  · 轮内护栏的阈值语义与账本口径也在这里（执行在 context_guard.py / MCP 侧）

token 估算是**确定性启发式**（CJK 0.65 tok/字，其余 1/3.6 字），只用于预算与对比，
不冒充 tokenizer 精确数；真实上下文数仍取 pi 的 usage.totalTokens（落进 ledger.actual）。
"""
import copy
import hashlib
import json
import math
import os
import re
import time
from pathlib import Path

import context_config as cc

ROOT = Path(__file__).resolve().parent

_CTRL_PROMPT_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def clean_text(s):
    """去掉 NUL / 控制字符。

    2026-12-21 真实需求验收踩到的严重 bug：知识库有一本 .mobi 转换的 OCR 垃圾 chunk
    （`大卫·哈维 - 世界的逻辑.mobi.md`）带 \\x00 和一堆 \\x08 → 它进了 L3 → 作为 pi argv/prompt
    → subprocess 抛 `ValueError: embedded null character`，**整轮请求直接失败**。
    prompts / argv 里绝不能有 NUL；控制字符留着也没用。
    """
    if s is None:
        return ""
    if not isinstance(s, str):
        s = str(s)
    s = s.replace("\x00", "")
    s = _CTRL_PROMPT_RE.sub("", s)
    try:
        s = s.encode("utf-8", "ignore").decode("utf-8")
    except Exception:
        pass
    return s


def control_ratio(s):
    """控制字符（除 \\n\\r\\t）占非空文本的比例；用于判定 OCR 垃圾 chunk。"""
    if not isinstance(s, str) or not s:
        return 0.0
    n = sum(1 for ch in s if (ord(ch) < 32 and ch not in "\n\r\t") or ord(ch) == 127)
    return n / float(len(s))

_CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\u3000-\u303f\uff00-\uffef]")
_SENT = re.compile(r"[。！？；.!?;\n]")


def estimate_tokens(text):
    """确定性 token 估算（heuristic-v1）。不是 tokenizer。

    2026-12-21 用 SYSTEM_PROMPT 2,139 字 / pi 实测 1,278 tok 校过量级。
    """
    if text is None:
        return 0
    if not isinstance(text, str):
        try:
            text = json.dumps(text, ensure_ascii=False)
        except Exception:
            text = str(text)
    if not text:
        return 0
    cjk = len(_CJK.findall(text))
    other = len(text) - cjk
    return int(math.ceil(cjk * 0.65 + other / 3.6))


def estimate_json_tokens(obj):
    try:
        return estimate_tokens(json.dumps(obj, ensure_ascii=False))
    except Exception:
        return 0


def fingerprint(text):
    return hashlib.sha1(str(text or "").encode("utf-8", "replace")).hexdigest()[:16]


def _cfg_path(cfg, dotted, default=None):
    cur = cfg
    for k in dotted.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return default
    return cur


def age_days(iso, now=None):
    if not iso:
        return None
    try:
        import datetime as _dt
        s = str(iso).strip().replace("Z", "+00:00")
        d = _dt.datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=_dt.timezone.utc)
        return max(0.0, ((now or time.time()) - d.timestamp()) / 86400.0)
    except Exception:
        return None


# ---------------------------------------------------------------- 打分（§6）

def _norm_relevance(raw):
    """原始检索分（BM25 类，无上界）→ 0-1。log 压缩；缺省 0.5。"""
    try:
        x = float(raw)
    except Exception:
        return 0.5
    if x <= 0:
        return 0.05
    return max(0.0, min(1.0, math.log1p(x) / math.log1p(120.0)))


def score_candidate(cand, cfg=None, now=None):
    """score = w_s*S + w_t*T + w_r*R + w_v*V + w_u*P + w_u2*U − w_c*C（clamp 0-1）.

    返回带 explain 的候选副本（score / score_explain / bucket / would_bucket）。
    「用户显式优先级 / pinned」= 1.0，否则 default_user_priority。
    """
    cfg = cfg or cc.load()
    sc = cfg.get("scoring") or {}
    w = sc.get("weights") or {}
    src_w = (sc.get("source_weights") or {}).get(cand.get("region"), 0.5)
    hl = (sc.get("half_life_days") or {}).get(cand.get("region"), 30)
    ad = age_days(cand.get("observed_at"), now)
    if ad is None:
        t_factor = 0.5
    else:
        t_factor = 0.5 ** (ad / max(1.0, float(hl)))
    rel = _norm_relevance(cand.get("relevance_raw"))
    tf = (sc.get("truth_factors") or {}).get(cand.get("truth_status"), 0.8)
    pinned = bool(cand.get("pinned"))
    up = 1.0 if pinned else float(sc.get("default_user_priority", 0.3))
    usage = float(cand.get("usage") if cand.get("usage") is not None
                  else sc.get("default_usage", 0.5))
    conflict = 1.0 if (cand.get("truth_status") == "X" or cand.get("conflict")) else 0.0
    parts = {
        "source": float(w.get("source", 0.30)) * src_w,
        "time": float(w.get("time", 0.20)) * t_factor,
        "relevance": float(w.get("relevance", 0.25)) * rel,
        "truth": float(w.get("truth", 0.15)) * tf,
        "user_priority": float(w.get("user_priority", 0.10)) * up,
        "usage": float(w.get("usage", 0.05)) * usage,
        "conflict_penalty": -float(w.get("conflict_penalty", 0.20)) * conflict,
    }
    total = max(0.0, min(1.0, sum(parts.values())))
    b = sc.get("buckets") or {}
    if pinned:
        bucket = "full_inject"
    elif total >= float(b.get("full_inject", 0.80)):
        bucket = "full_inject"
    elif total >= float(b.get("summary_pointer", 0.55)):
        bucket = "summary_pointer"
    elif total >= float(b.get("pointer_only", 0.35)):
        bucket = "pointer_only"
    else:
        bucket = "drop"
    d = dict(cand)
    d["score"] = round(total, 4)
    d["bucket"] = bucket
    d["score_explain"] = {
        "weights": w, "factors": {"source": src_w, "time": round(t_factor, 4),
                                   "relevance": round(rel, 4), "truth": tf,
                                   "user_priority": up, "usage": usage,
                                   "conflict": conflict},
        "age_days": None if ad is None else round(ad, 2),
        "half_life_days": hl, "parts": {k: round(v, 4) for k, v in parts.items()},
        "score": round(total, 4), "bucket": bucket,
    }
    return d


def bucket_for_score(score, cfg=None):
    sc = (cfg or cc.load()).get("scoring") or {}
    b = sc.get("buckets") or {}
    if score >= float(b.get("full_inject", 0.80)):
        return "full_inject"
    if score >= float(b.get("summary_pointer", 0.55)):
        return "summary_pointer"
    if score >= float(b.get("pointer_only", 0.35)):
        return "pointer_only"
    return "drop"


# ---------------------------------------------------------------- 文本预算

def trim_text_to_tokens(text, cap_tokens, mark="…（超预算截断）"):
    """按行优先截断到 ≤ cap_tokens：先整行丢尾部，再退到字符级。"""
    if not text or cap_tokens is None or cap_tokens <= 0:
        return ""
    if estimate_tokens(text) <= cap_tokens:
        return text
    lines = text.splitlines()
    out = []
    for ln in lines:
        trial = "\n".join(out + [ln])
        if estimate_tokens(trial + "\n" + mark) > cap_tokens:
            break
        out.append(ln)
    if out:
        res = "\n".join(out).rstrip() + "\n" + mark
        if estimate_tokens(res) <= cap_tokens:
            return res
    # 单行过长：按字符缩
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if estimate_tokens(text[:mid] + "\n" + mark) <= cap_tokens:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + "\n" + mark


# ---------------------------------------------------------------- ContextManager

class ContextManager:
    """单一预算管家。纯计算；不做 IO（除了读配置）。"""

    def __init__(self, cfg=None):
        self.cfg = cfg if cfg is not None else cc.load()

    # -- 阈值决策 ---------------------------------------------------------
    def thresholds(self):
        t = dict(self.cfg.get("thresholds") or {})
        return {
            "soft_fold": int(t.get("soft_fold", 65536)),
            "soft_compress": int(t.get("soft_compress", 81920)),
            "hard_compress": int(self.cfg.get("compression", {}).get("rotation_line")
                                 or t.get("hard_compress", 94208)),
            "pi_fallback": int(t.get("pi_fallback", 111000)),
        }

    def classify(self, ctx_tokens):
        """返回 none / soft_fold / soft_compress / hard_compress / pi_fallback。"""
        try:
            x = int(ctx_tokens or 0)
        except Exception:
            x = 0
        th = self.thresholds()
        if x >= th["pi_fallback"]:
            return "pi_fallback"
        if x >= th["hard_compress"]:
            return "hard_compress"
        if x >= th["soft_compress"]:
            return "soft_compress"
        if x >= th["soft_fold"]:
            return "soft_fold"
        return "none"

    def should_rotate(self, ctx_tokens):
        if not self.cfg.get("rotation_enabled", True):
            return False
        return self.classify(ctx_tokens) in ("hard_compress", "pi_fallback")

    def rotation_line(self):
        return self.thresholds()["hard_compress"]

    # -- L2 工具账本 --------------------------------------------------------
    def l2_tokens(self, tool_names=None, readonly=False):
        """基础+选中工具的 description+schema token 估算。"""
        try:
            import tool_router as tr
        except Exception:
            return 0
        acc = tr.token_accounting(readonly=readonly)
        names = tool_names or []
        total = 0
        for pi_name in names:
            short = pi_name.split("__")[-1] if "__" in pi_name else pi_name
            if short == "tool_search" or pi_name == "tool_search":
                total += 180           # pi 内建 tool_search 的固定开销（估）
                continue
            it = acc.get(short)
            if it:
                total += int(it.get("schema") or it.get("desc") or 0) + 20
        return total

    # -- L3 拼装 -----------------------------------------------------------
    def effective_l3_cap(self, stage="none"):
        """按 stage 收紧 L3 硬预算（2026-12-21 启用：软阈值不再只是提示）。

        none → l3_injected；soft_fold → ×0.75；soft_compress/hard/pi_fallback → ×0.5。
        保证至少有 400 token 余量（防配置写极小值把四区全裁空）。
        """
        cfg = self.cfg
        base = int(_cfg_path(cfg, "budgets.l3_injected", 8000))
        factors = _cfg_path(cfg, "budgets.l3_stage_factors", {}) or {}
        try:
            f = float(factors.get(stage, 1.0))
        except Exception:
            f = 1.0
        return max(400, int(base * max(0.05, min(1.0, f))))

    def assemble_l3(self, resident, candidates, mode=None, gate_mode=None, l3_cap=None):
        """把四区常驻 + 打分后的候选 拼进 L3，硬预算内按优先级淘汰。

        resident: context_regions.build_resident() 的返回
        candidates: score_candidate 之后的候选（active 用 bucket，shadow 强制摘要）
        l3_cap: 本 stage 的有效 L3 硬预算（None → budgets.l3_injected）
        返回 {text, tokens, resident_tokens, recall_tokens, regions, selected, dropped}
        """
        cfg = self.cfg
        gm = gate_mode or str((cfg.get("truth_gate") or {}).get("mode") or "shadow")
        caps = cfg.get("region_caps") or {}
        if l3_cap is None:
            l3_cap = int(_cfg_path(cfg, "budgets.l3_injected", 8000))
        l3_cap = int(l3_cap)
        regs = {r: caps.get(k) for r, k in (
            ("self_awareness", "self_awareness"), ("user_profile", "user_profile_current"),
            ("workspace", "workspace_active"), ("knowledge", "knowledge_index"))}
        blocks = []
        for _b in list((resident or {}).get("regions") or []):
            _bb = dict(_b)
            _bb["text"] = clean_text(_bb.get("text") or "")
            blocks.append(_bb)
        norm = []
        for b in blocks:
            reg = b.get("region")
            cap = int(regs.get(reg) or l3_cap)
            txt = trim_text_to_tokens(b.get("text") or "", cap)
            norm.append({"region": reg, "title": b.get("title") or reg, "text": txt,
                         "tokens": estimate_tokens(txt), "items": b.get("items") or [],
                         "cap": cap, "truncated": estimate_tokens(b.get("text") or "") > cap})
        # 总预算：超了就从低优先级（knowledge → workspace → user_profile）整段裁/去
        priority = ["self_awareness", "user_profile", "workspace", "knowledge"]
        norm.sort(key=lambda x: priority.index(x["region"]) if x["region"] in priority else 99)
        total = sum(x["tokens"] for x in norm)
        dropped_regions = []
        while total > l3_cap and norm:
            victim = None
            for reg in reversed(priority):
                cand = next((x for x in norm if x["region"] == reg and x["tokens"] > 0), None)
                if cand:
                    victim = cand
                    break
            if victim is None:
                break
            over = total - l3_cap
            new_cap = max(0, victim["tokens"] - max(over, 24))
            new_txt = trim_text_to_tokens(victim["text"], new_cap) if new_cap > 10 else ""
            total -= victim["tokens"] - estimate_tokens(new_txt)
            victim["text"] = new_txt
            victim["tokens"] = estimate_tokens(new_txt)
            victim["truncated"] = True
            if not new_txt:
                dropped_regions.append(victim["region"])
            norm = [x for x in norm if x["text"]]
            if not norm:
                break
        norm.sort(key=lambda x: priority.index(x["region"]) if x["region"] in priority else 99)
        resident_text = "\n\n".join(x["text"] for x in norm if x["text"])
        resident_tokens = estimate_tokens(resident_text)

        # 候选：active 按 bucket；shadow 全部以摘要+指针展示（would_bucket 另记）
        left = max(0, l3_cap - resident_tokens)
        scored = sorted(candidates or [], key=lambda c: -float(c.get("score") or 0))
        selected, recall_lines, dropped = [], [], []
        consumed = 0
        for c in scored:
            would = c.get("would_bucket") or c.get("bucket") or "summary_pointer"
            if gm == "active":
                bucket = c.get("bucket") or would
            else:
                bucket = "summary_pointer"            # shadow：只记录不阻断
            c2 = dict(c)
            c2["would_bucket"] = would
            if gm == "active" and bucket == "drop":
                c2["bucket"] = "drop"
                dropped.append(c2)
                continue
            # 预算内：优先摘要行；不够就降为仅指针；再不够丢弃
            line_full = _render_candidate(c2, "summary_pointer") if bucket != "pointer_only" \
                else _render_candidate(c2, "pointer_only")
            line_ptr = _render_candidate(c2, "pointer_only")
            t_full, t_ptr = estimate_tokens(line_full), estimate_tokens(line_ptr)
            if consumed + t_full <= left:
                recall_lines.append(line_full)
                c2["bucket"] = bucket if gm == "active" else "summary_pointer"
                c2["injected"] = "full" if bucket == "full_inject" else (
                    "summary" if bucket != "pointer_only" else "pointer")
                consumed += t_full + 1
                selected.append(c2)
            elif consumed + t_ptr <= left or (gm == "active" and bucket == "pointer_only"
                                               and consumed + t_ptr <= left + 80):
                recall_lines.append(line_ptr)
                c2["bucket"] = "pointer_only"
                c2["injected"] = "pointer"
                consumed += t_ptr + 1
                selected.append(c2)
            else:
                c2["bucket"] = "drop"
                c2["injected"] = "none"
                c2["dropped_why"] = "L3 预算不足（按分数排序）"
                dropped.append(c2)
        recall_text = ""
        if recall_lines:
            recall_text = ("【本轮召回】%s（每条带 区·真值态·分桶·分数·日期；" % (
                "shadow：仅记录不阻断" if gm != "active" else "active 门控")) + "\n" + "\n".join(recall_lines)
        text = resident_text + (("\n\n" + recall_text) if recall_text else "")
        if estimate_tokens(text) > l3_cap:
            text = trim_text_to_tokens(text, l3_cap)
        return {"text": text, "tokens": estimate_tokens(text),
                "resident_tokens": resident_tokens, "recall_tokens": estimate_tokens(recall_text),
                "regions": [{"region": x["region"], "tokens": x["tokens"],
                             "truncated": x["truncated"]} for x in norm],
                "selected": selected, "dropped": dropped,
                "dropped_regions": dropped_regions, "l3_cap": l3_cap,
                "gate_mode": gm}

    # -- 整轮账本 -----------------------------------------------------------
    def ledger(self, *, ctx_tokens=0, l1_text="", l2_tokens=0, l3_tokens=0,
               l3_resident=0, l3_recall=0, l4_tokens=None, l3_budget_effective=None):
        """L1-L4 + 输出预留 账本（不改变任何东西，只算）。

        口径：
          l1_static   = estimate(SYSTEM_PROMPT)（不含 procedure 之外的动态段）
          l2_tools    = 基础+选中工具 schema 估算
          l3_injected = 四区常驻 + 本轮召回（硬 ≤ budgets.l3_injected）
          l4_working  = pi 上轮实测 totalTokens（含 pi session 历史；精确值以 pi usage 为准）
          output_reserve = 配置预留
          hard_cap    = model_window - output_reserve
        """
        cfg = self.cfg
        b = cfg.get("budgets") or {}
        th = self.thresholds()
        win = int(cfg.get("model_window") or 131072)
        reserve = int(cfg.get("output_reserve") or 16384)
        l1 = estimate_tokens(l1_text)
        l4 = int(ctx_tokens or 0) if l4_tokens is None else int(l4_tokens)
        projected = max(l4, l3_resident + l3_recall) + l1 + int(l2_tokens or 0)
        hard_cap = win - reserve
        stage = self.classify(ctx_tokens)
        base_l3 = int(b.get("l3_injected") or 8000)
        eff_l3 = (int(l3_budget_effective) if l3_budget_effective is not None
                  else self.effective_l3_cap(stage))
        led = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "window": win, "output_reserve": reserve, "hard_cap": hard_cap,
            "l1_static": l1, "l1_budget": int(b.get("l1_static") or 2000),
            "l2_tools": int(l2_tokens or 0), "l2_budget": int(b.get("l2_tools") or 2000),
            "l3_injected": int(l3_tokens or 0),
            "l3_budget": eff_l3, "l3_budget_base": base_l3,
            "l3_budget_effective": eff_l3,
            "l3_resident": int(l3_resident or 0), "l3_recall": int(l3_recall or 0),
            "l4_working_memory": l4,
            "l4_budget": int(b.get("l4_working_memory") or 40000),
            "actual_ctx_last_turn": int(ctx_tokens or 0),
            "projected_upper": projected, "headroom": hard_cap - projected,
            "thresholds": th, "stage": stage,
            "budget_ok": {"l1": l1 <= int(b.get("l1_static") or 2000),
                          "l2": int(l2_tokens or 0) <= int(b.get("l2_tools") or 2000),
                          "l3": int(l3_tokens or 0) <= eff_l3},
        }
        return led

    # -- 一轮：常驻 + 召回 + 门控 + 打分 + 拼装 + 路由（同步；调用方丢线程）--
    def build_turn(self, *, utext, sid="", readonly=False, ctx_tokens=0, l1_text="",
                   cfg=None, log_gate=True):
        cfg = cfg or self.cfg
        t0 = time.time()
        import context_regions as cr
        import truth_gate as tg
        import tool_router as tr
        gm = str((cfg.get("truth_gate") or {}).get("mode") or "shadow")
        # 2026-12-21：软阈值真实生效——按 stage 收紧 L3 硬预算（soft_fold ×.75 / soft_compress ×.5）
        stage = self.classify(ctx_tokens)
        cap_eff = self.effective_l3_cap(stage)
        resident = cr.build_resident(cfg=cfg, sid=sid, readonly=readonly)
        raw = cr.recall_candidates(utext, cfg=cfg, sid=sid, public=readonly)
        cands = tg.annotate_candidates(raw, cfg=cfg)
        scored = [score_candidate(c, cfg=cfg) for c in cands]
        # shadow: 记录 would_bucket，注入形式不硬门控
        if gm != "active":
            for c in scored:
                c["would_bucket"] = c.get("bucket")
        l3 = self.assemble_l3(resident, scored, gate_mode=gm, l3_cap=cap_eff)
        route = tr.route(utext, readonly=readonly, cfg=cfg)
        l1 = l1_text
        if not l1:
            try:
                import pi_engine as _pe
                l1 = _pe.SYSTEM_PROMPT
            except Exception:
                l1 = ""
        l2_tok = 0
        if route.get("allowed"):
            l2_tok = self.l2_tokens(route.get("allowed"), readonly=readonly)
        elif not route.get("allowed") and route.get("mode") == "off":
            # 旧行为：全量 28 工具（实测约 4.4k tokens）
            l2_tok = self.l2_tokens([it["pi_name"] for it in tr.build_catalog(readonly=readonly)
                                     if it.get("pi_name")], readonly=readonly)
        led = self.ledger(ctx_tokens=ctx_tokens, l1_text=l1, l2_tokens=l2_tok,
                          l3_tokens=l3["tokens"], l3_resident=l3["resident_tokens"],
                          l3_recall=l3["recall_tokens"],
                          l3_budget_effective=l3["l3_cap"])
        items = []
        for c in scored:
            it = dict(c)
            if gm != "active":
                it["bucket"] = c.get("would_bucket") or c.get("bucket")
            items.append(it)
        if log_gate:
            try:
                tg.log_gate("turn:%s" % sid if sid else "turn", items, mode=gm, cfg=cfg,
                            extra={"stage": led["stage"], "recall_n": len(raw),
                                   "l3_budget_effective": led.get("l3_budget_effective")})
            except Exception:
                pass
        elapsed_ms = round((time.time() - t0) * 1000, 1)
        return {"resident": resident, "candidates": scored, "items": items,
                "l3": l3, "l3_text": l3["text"], "route": route, "ledger": led,
                "gate_mode": gm, "build_ms": elapsed_ms, "stage": stage,
                "gate_counts": tg.gate_health(items)}


def _render_candidate(c, bucket):
    """渲染单条召回候选（预算行）。"""
    region_mark = {"knowledge": "知", "workspace": "工", "user_profile": "画",
                   "self_awareness": "我", "chat": "聊"}.get(c.get("region"), "?")
    ptr = c.get("pointer") or {}
    ref = ""
    if ptr.get("file"):
        ref = " ⟨%s%s⟩" % (str(ptr.get("file")).replace("\\", "/")[-100:],
                           (":%s" % ptr.get("line")) if ptr.get("line") else "")
    elif ptr.get("entry_id"):
        ref = " ⟨mem:%s⟩" % str(ptr.get("entry_id"))[:60]
    head = "- [%s·%s·%s s=%.2f %s] %s" % (
        region_mark, c.get("truth_status") or "U_UNCOVERED", bucket,
        float(c.get("score") or 0), (c.get("observed_at") or "")[:10],
        str(c.get("title") or "")[:56])
    if bucket == "pointer_only":
        return clean_text(head + " （仅指针）" + ref)
    body = " ".join(str(c.get("summary") or c.get("content") or "").split())[:300]
    return clean_text(head + " " + body + ref)


if __name__ == "__main__":
    import sys
    mgr = ContextManager()
    q = " ".join(sys.argv[1:]) or "我的持仓和规则上限，还有上次关于米尔顿·弗里德曼的笔记"
    r = mgr.build_turn(utext=q, sid="", ctx_tokens=0)
    print(json.dumps({"route": {k: r["route"].get(k) for k in ("mode", "allowed", "selected", "note")},
                      "ledger": r["ledger"], "gate_counts": r["gate_counts"],
                      "build_ms": r["build_ms"], "l3_tokens": r["l3"]["tokens"],
                      "regions": r["l3"]["regions"]}, ensure_ascii=False, indent=1, default=str)[:4000])
    print("\n--- L3 head ---\n" + r["l3_text"][:1500])
