# -*- coding: utf-8 -*-
"""会话接力 / 结构化 handoff 槽位账本（v1.0, 2026-12-21 升级）。

旧版（2026-12-13）`_rule_handoff` 把用户话/工具结论拼成文本再 `text[:limit]` 字符切片
—— 实测会把关键数字、表格结构、半个括号切掉（架构图 §④）。v1.0：
  · 结构化槽位账本：hard_constraints（不可丢）/ goal_acceptance / done_artifacts /
    open_issues / key_numbers / tool_conclusions / user_requests（见 schema/handoff.json）
  · 截断按结构边界（Markdown 段落 / JSON 闭合 / 代码块围栏 / 表格保留表头）；
    不切半个括号；关键数字单独成槽位，不参与文字切片。
  · 每次轮换 **合并重写**（merge+dedupe，不是无限追加），有硬上限（summary_max_chars）。
  · 同时落盘 `<sid>-r<n>.json`（机器读，结构）+ `.md`（人读/进 RAG 目录）。
  · 旧版 .md 仍可读（兼容）：latest() 会从 md 回退解析。

生命周期沿用：
  · save() 写一份 handoff，默认重建 handoff RAG 库（独立库，不和 invest/qa/kb 混）
  · prune() 按 TTL + 文件数清；recall() 只返回本目录命中，当「定位线索」不当事实。
"""
import io
import json
import os
import re
import sys
import time
import uuid
from pathlib import Path

ROOT = Path(r"<WB_ROOT>")
DIR = Path(os.environ.get("WB_HANDOFF_DIR", str(ROOT / "state" / "handoff")))
LIB = os.environ.get("WB_HANDOFF_LIB", "handoff")
MAX_FILES = int(os.environ.get("WB_HANDOFF_MAX_FILES", "200"))
TTL_DAYS = float(os.environ.get("WB_HANDOFF_TTL_DAYS", "14"))

SAFE = re.compile(r"[^0-9A-Za-z_.\-]+")
SLOTS = ("hard_constraints", "goal_acceptance", "done_artifacts", "open_issues",
         "key_numbers", "tool_conclusions", "user_requests")
SLOT_LABELS = {
    "hard_constraints": "固定约束（不可丢）",
    "goal_acceptance": "当前目标/验收标准",
    "done_artifacts": "已完成事项 + 产物路径",
    "open_issues": "未决问题 / 错误栈",
    "key_numbers": "关键数字 / 关键结论",
    "tool_conclusions": "最近工具结论（一行一条 + 指针）",
    "user_requests": "最近用户请求",
}
SLOT_CAPS = {"hard_constraints": 24, "goal_acceptance": 6, "done_artifacts": 20,
             "open_issues": 12, "key_numbers": 24, "tool_conclusions": 20,
             "user_requests": 10}

_NO_KEEP_RE = re.compile(r"不要写进接力|别写进|别记|不用记|口令|密码|一次性|保密")
_CTX_CONSTRAINT = re.compile(r"(必须|不要|禁止|只能|不许|务必|一律|铁律|硬约束|不得|严禁|"
                             r"约束|上限|底线|必须用|不许用|only|never|must)")
_PATH_RE = re.compile(r"((?:[A-Za-z]:[\\/]|\.{0,2}[\\/])?(?:[\w\u4e00-\u9fff.\- ]+[\\/])*"
                      r"[\w\u4e00-\u9fff.\- ]+\.(?:py|md|json|jsonl|txt|yaml|yml|"
                      r"ts|js|html|css|png|jpg|zip|log|csv|db))")
_NUM_RE = re.compile(r"(?<![A-Za-z0-9_])(-?\d[\d,]*(?:\.\d+)?\s*(?:%|％|元|万元|亿元|万|亿|k|K|tokens?|字|天|秒|ms|s|MB|GB|行|条|个|倍|x))|"
                     r"(?<![A-Za-z0-9_])([A-Z]{2,}[_-]\d+)(?![A-Za-z0-9_])")


def _safe(sid):
    return SAFE.sub("_", str(sid or "anon"))[:60]


def _name(sid, round_no):
    return "%s-r%d.md" % (_safe(sid), int(round_no or 0))


def _json_name(sid, round_no):
    return "%s-r%d.json" % (_safe(sid), int(round_no or 0))


def _now_iso():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ---------------------------------------------------------------- 槽位工具

def empty_slots():
    return {k: [] for k in SLOTS}


def _entry(text, ts=None, pointer=None, **kw):
    t = " ".join(str(text or "").split())
    d = {"text": t[:600], "ts": ts if ts is not None else time.time()}
    if pointer:
        d["pointer"] = pointer if isinstance(pointer, dict) else {"file": str(pointer)}
    d.update(kw)
    return d


def _dedupe(entries, cap):
    out, seen = [], set()
    for e in entries or []:
        if isinstance(e, str):
            e = _entry(e)
        if not isinstance(e, dict) or not e.get("text"):
            continue
        k = re.sub(r"\s+", "", e["text"])[:240]
        if k in seen:
            continue
        seen.add(k)
        out.append(e)
    return out[:cap]


def normalize_slots(slots):
    out = empty_slots()
    if isinstance(slots, dict):
        for k in SLOTS:
            arr = slots.get(k) or []
            if isinstance(arr, (str, dict)):
                arr = [arr]
            norm = []
            for e in arr:
                if isinstance(e, str):
                    e = _entry(e)
                if isinstance(e, dict) and e.get("text"):
                    norm.append(e)
            out[k] = _dedupe(norm, SLOT_CAPS[k])
    return out


def merge_slots(prev, new):
    """合并重写（不是追加）：new 在前、prev 在后；同槽位按文本去重后按上限截。

    「不可丢的固定约束」在 24 条上限内全部保留（新的优先；超上限才淘汰最旧的）。
    """
    p = normalize_slots(prev)
    n = normalize_slots(new)
    out = {}
    for k in SLOTS:
        out[k] = _dedupe(n[k] + p[k], SLOT_CAPS[k])
    return out


# ---------------------------------------------------------------- 结构化截断（不切半个括号）

def _fence_state(text):
    """返回 (是否在代码块里, 括号深度, 是否在引号里)。"""
    fence = False
    depth = 0
    quote = ""
    i = 0
    n = len(text)
    at_line_start = True
    while i < n:
        if at_line_start and text.startswith("```", i):
            fence = not fence
            j = text.find("\n", i)
            i = n if j < 0 else j + 1
            at_line_start = True
            continue
        c = text[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = ""
        else:
            if fence:
                pass
            elif c in ('"', "'"):
                quote = c
            elif c in "([{":
                depth += 1
            elif c in ")]}":
                depth = max(0, depth - 1)
        at_line_start = (c == "\n")
        i += 1
    return fence, depth, bool(quote)


def _table_fix(out, rest):
    """若 out 末尾正处在 markdown 表格中间，保证表头仍在（若被切掉则重拼表头）。"""
    lines = out.splitlines()
    if not lines or "|" not in lines[-1]:
        return out
    # 找最后一个表格块的开头
    j = len(lines) - 1
    while j > 0 and "|" in lines[j - 1]:
        j -= 1
    block_start = j
    header = lines[block_start:block_start + 2]
    # 只保留表头+已保留的行，并加「还有 N 行」提示
    if len(lines) - block_start >= 2 and "---" in lines[block_start + 1]:
        return out.rstrip() + "\n…（表格余下 %d 行；完整见指针）" % max(1, rest.count("\n"))
    return out


def structure_aware_trim(text, max_chars, mark="…（按结构边界截断）"):
    """按结构边界截断：优先段落/行/句号，其次闭合代码围栏与括号。不切半个括号。"""
    t = str(text or "")
    limit = int(max_chars or 0)
    if limit <= 0 or len(t) <= limit:
        return t
    if limit < 40:
        for cut in range(min(len(t), max(1, limit - 1)), 0, -1):
            f, d, q = _fence_state(t[:cut])
            if d == 0 and not q and not f:
                return t[:cut].rstrip() + "…"
        return t[:1] + "…"
    budget = limit - len(mark) - 8
    cand = t[:budget]
    cut = -1
    # 1) 双换行（段落）
    i = cand.rfind("\n\n")
    if i >= budget * 0.55:
        cut = i + 2
    # 2) 单换行（整行）
    if cut < 0:
        i = cand.rfind("\n")
        if i >= budget * 0.55:
            cut = i + 1
    # 3) 句末
    if cut < 0:
        for p in ("。", "！", "？", "；", ". ", "! ", "? ", "; "):
            i = cand.rfind(p)
            if i > cut:
                cut = i + len(p)
    if cut < 0:
        cut = budget
    out = t[:cut].rstrip()
    fence, depth, quote = _fence_state(out)
    if fence:
        out += "\n```"
    if depth > 0 or quote:
        # 不伪造闭合括号：退回到最后一个**顶层且括号闭合**的边界（可退到 0）
        probe = t[:cut]
        for back in range(len(probe) - 1, 0, -1):
            if probe[back] in "\n。；;.，, ":
                f2, d2, q2 = _fence_state(probe[:back])
                if d2 == 0 and not q2:
                    out = probe[:back].rstrip()
                    if f2:
                        out += "\n```"
                    break
        else:
            out = ""
    if out and "|" in out.splitlines()[-1]:
        out = _table_fix(out, t[len(out):])
    res = (out + "\n" + mark).strip()
    if len(res) > limit:
        # 表格注/约束提示可能让结果略超 → 先按整行回退，保证 len ≤ max_chars
        keep = max(0, limit - len(mark) - 1)
        o2 = out[:keep]
        j = o2.rfind("\n")
        if j > 0:
            o2 = o2[:j]
        res = (o2.rstrip() + "\n" + mark).strip()
        if len(res) > limit:
            # 兜底：回退到括号/引号未破损的位置（不伪造闭合括号）
            cut = min(len(t), limit - 1)
            while cut > 0:
                f3, d3, q3 = _fence_state(t[:cut])
                if d3 == 0 and not q3:
                    tail = "\n" + ("```" if f3 else "") if f3 else ""
                    cand = t[:cut].rstrip() + (tail + "…" if tail else "…")
                    if len(cand) <= limit:
                        res = cand
                        break
                cut -= 1
            else:
                res = res[:limit]
    return res.strip()


def cut_structure(text, limit):
    return structure_aware_trim(text, limit)


# ---------------------------------------------------------------- 从消息构建槽位

def _split_clauses(c):
    # 逗号也切：同一句里的「必须保留 X，不要记口令 Y」才能只删敏感半句、保住约束半句
    return [x.strip() for x in re.split(r"(?<=[。！？!?；;，,])\s*|\n+", c or "") if x.strip()]


def _safe_clauses(c):
    """只删「含有口令/别记 的句子」，不整条丢——否则同一句里的硬约束会被误杀。"""
    if not _NO_KEEP_RE.search(c or ""):
        return c or ""
    keep = [p for p in _split_clauses(c) if not _NO_KEEP_RE.search(p)]
    return " ".join(keep)


def build_from_messages(messages, prev=None, max_chars=None, sid="", round_no=0, ctx=0):
    """规则抽取（零 LLM）：用户约束/请求、结论、工具结论、路径、数字、未决。"""
    slots = empty_slots()
    msgs = [m for m in (messages or []) if isinstance(m, dict)]
    assist_texts = []
    for m in msgs[-80:]:
        role = m.get("role")
        c0 = m.get("content")
        if isinstance(c0, list):
            c0 = " ".join(str(x.get("text", "")) for x in c0 if isinstance(x, dict))
        c0 = " ".join(str(c0 or "").split())
        if not c0:
            continue
        c = _safe_clauses(c0)                 # 敏感句级过滤（保留同句其余部分）
        if not c:
            continue
        ts = m.get("ts")
        if role == "user":
            for clause in _split_clauses(c)[:12]:
                # 疑问句（「上限是多少？」）是在提问，不是用户下的约束
                if clause.rstrip().endswith(("？", "?")) or re.search(
                        r"(是什么|是多少|多少|吗|呢)[？?]?$", clause.rstrip()):
                    continue
                if _CTX_CONSTRAINT.search(clause):
                    slots["hard_constraints"].append(_entry(clause, ts, pinned=True))
            slots["user_requests"].append(_entry(c, ts))
            if re.search(r"(目标|验收|完成|交付|验收标准)", c):
                slots["goal_acceptance"].append(_entry(c[:320], ts))
        elif role in ("tool", "function"):
            p = {"file": m.get("name") or "tool"} if m.get("name") else None
            slots["tool_conclusions"].append(_entry(c[:280], ts, p, tool=m.get("name")))
        elif role == "assistant":
            assist_texts.append((c, ts))
            for mm in _PATH_RE.finditer(c):
                slots["done_artifacts"].append(_entry(mm.group(1), ts,
                                                         {"file": mm.group(1)}))
            for sent in _split_clauses(c):
                if re.search(r"(未决|待办|TODO|下一步|遗留|还需|尚未|未完成)", sent, re.I):
                    slots["open_issues"].append(_entry(sent[:240], ts))
        # 关键数字：全角色（敏感句已剔除）
        for mm in _NUM_RE.finditer(c):
            num = (mm.group(1) or mm.group(2) or "").strip()
            if not num:
                continue
            lo, hi = max(0, mm.start() - 26), min(len(c), mm.end() + 26)
            slots["key_numbers"].append(_entry(num, ts, ctx="…" + c[lo:hi] + "…"))
    if assist_texts:
        last, ts = assist_texts[-1]
        slots["tool_conclusions"].append(_entry("上轮结论：" + last[:300], ts))
    for k in ("user_requests", "tool_conclusions", "hard_constraints", "done_artifacts",
              "open_issues", "key_numbers", "goal_acceptance"):
        slots[k] = list(reversed(slots[k]))       # 最新在前；合并时新的优先
    for k in SLOTS:
        slots[k] = _dedupe(slots[k], SLOT_CAPS[k])
    if prev:
        slots = merge_slots(prev, slots)
    return make_doc(sid, round_no, slots, max_chars=max_chars, ctx=ctx)


def _slots_char_count(slots):
    return sum(len(str(e.get("text") or "")) + 8 for k in SLOTS for e in (slots.get(k) or []))


def _summary_limit(default=3500):
    try:
        import context_config as cc
        return int((cc.load().get("compression") or {}).get("summary_max_chars") or default)
    except Exception:
        return default


def _slots_hash(slots):
    return __import__("hashlib").sha1(
        json.dumps(slots, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


# 低优先级优先丢：user_requests → tool_conclusions → done_artifacts → open_issues →
# goal_acceptance → key_numbers → hard_constraints（永不丢）
_FIT_ORDER = ["user_requests", "tool_conclusions", "done_artifacts", "open_issues",
              "goal_acceptance", "key_numbers", "hard_constraints"]


def _fit_doc(doc, mc, dropped=None, truncated=False):
    """就地按「渲染后的 md 长度（含 source_hash）」淘汰低优先级槽位；hard_constraints 永不丢。

    ★ 2026-12-28 根因修复（第二层）：
      12-23 的修复把口径改成渲染后 md 长度，但顺序错了 —— 先
      `doc["size"]["rendered_chars"] = len(render_md(doc))`（handoff_store 旧 399 行），
      下一行才写 `doc["source_hash"]`（旧 400 行）。而 source_hash 会出现在 render_md 的
      HTML 注释头里（旧 412-413 行），正好 16 个字符。于是真实 md 永远比量出来的长 16：
      12-24 01:17 任务 fcffee5eb448 实测 4006 > 4000、12-25 01:54 任务 0938fb23acd0
      实测 4010 > 4000（现场 doc 3e7e4a72617c-r1：size.rendered_chars=3994，真实 md=4010）。
      现在 hash 在循环内每次一起算、一起量；最终 size.rendered_chars 与真实 len(render_md) 相等。
    ★ legacy_text（旧版摘要，≤1200 字）不参与挤占：先摘掉它再裁槽位，放回后由
      _render_md_limit 按剩余预算动态截/舍，绝不因为它去丢槽位或让 md 超限。
    ★ 只剩 hard_constraints 仍超限：不切正文、不丢条目，置 size.hard_overflow=True，
      由 wb_api 明确报 WAITING_REVIEW（不再静默）。
    """
    dropped = dropped if dropped is not None else doc.setdefault("dropped_by_slot", {})
    size = doc.setdefault("size", {})
    slots = doc["slots"]
    # 单条过长：按结构边界裁（不是 char slice）；hard_constraints 也按 420 字/条封顶。
    for k in SLOTS:
        for e in slots.get(k) or []:
            t = str(e.get("text") or "")
            if len(t) > 420:
                e["text"] = structure_aware_trim(t, 420)
    legacy = doc.pop("legacy_text", None)

    def _refresh():
        doc["source_hash"] = _slots_hash(slots)
        size["slots_chars"] = _slots_char_count(slots)
        size["slot_counts"] = {k: len(slots.get(k) or []) for k in SLOTS}
        doc["truncated"] = bool(truncated or dropped)

    _refresh()
    rendered = len(_render_md_limit(doc, mc))
    while rendered > mc:
        victim = None
        for k in _FIT_ORDER:
            if k == "hard_constraints":
                continue
            if slots.get(k):
                victim = k
                break
        if not victim:
            break
        slots[victim].pop()              # 丢最后一条（最旧）
        dropped[victim] = dropped.get(victim, 0) + 1
        _refresh()
        rendered = len(_render_md_limit(doc, mc))
    if legacy is not None:
        doc["legacy_text"] = legacy
        # 放回旧版摘要后由 render 动态截/舍；槽位本身仍超限时（硬约束病态超长）继续如实记录。
        rendered = len(_render_md_limit(doc, mc))
    size["rendered_chars"] = rendered
    size["limit_chars"] = int(mc)
    size["hard_overflow"] = bool(rendered > mc)
    if rendered > mc:
        size["over_by"] = rendered - mc
        doc["truncated"] = True
    else:
        size.pop("over_by", None)
    return rendered, bool(rendered > mc)


def make_doc(sid, round_no, slots, max_chars=None, ctx=0, prev_round=None,
             source="rule-handoff-v1", truncated=False, extra=None):
    """把槽位包成 schema v1.0 的 doc；超 max_chars 时按**低优先级槽位**淘汰，不切字符串。"""
    mc = max_chars or _summary_limit()
    slots = normalize_slots(slots)
    dropped = {}
    doc = {"schema_version": "1.0", "sid": str(sid or ""), "round": int(round_no or 0),
           "updated_at": _now_iso(), "source": source,
           "version": int(round_no or 0) + 1, "state": "active",
           "prev_round": prev_round,
           "context_tokens_at_rotation": int(ctx or 0),
           "slots": slots,
           "size": {"slots_chars": 0, "rendered_chars": 0, "slot_counts": {}},
           "truncated": bool(truncated), "dropped_by_slot": dropped}
    _fit_doc(doc, mc, dropped=dropped, truncated=truncated)
    if extra:
        doc.update(extra)
        # extra 可能改 legacy_text 等参与渲染的字段 → 以最终渲染长度为准重算（并如实标记超限）。
        try:
            _r = len(render_md(doc))
            doc.setdefault("size", {})["rendered_chars"] = _r
            doc["size"]["hard_overflow"] = bool(_r > mc)
            if _r > mc:
                doc["size"]["over_by"] = _r - mc
                doc["truncated"] = True
        except Exception:
            pass
    return doc


def _render_md_limit(doc, limit):
    """render_md 的带预算版本：legacy_text 只吃剩余预算（放不下就整段不进 md）。"""
    d = doc or {}
    slots = normalize_slots(d.get("slots") or {})
    head = ["# 接力·结构化 handoff · %s r%s" % (d.get("sid") or "-", d.get("round", 0)),
            "<!-- schema handoff.json v1.0 · %s · source=%s · hash=%s -->" % (
                d.get("updated_at") or "", d.get("source") or "", d.get("source_hash") or "")]
    blocks = []
    for k in SLOTS:
        arr = slots.get(k) or []
        if not arr:
            continue
        blk = ["\n## " + SLOT_LABELS[k]]
        for e in arr:
            t = str(e.get("text") or "").strip()
            ptr = e.get("pointer") or {}
            if isinstance(ptr, dict) and ptr.get("file"):
                t += "  `%s`" % ptr.get("file")
            blk.append("- " + t.replace("\n", " "))
        blocks.append("\n".join(blk))
    tail = "\n<!-- /handoff · 合并重写于 %s -->" % (d.get("updated_at") or "")
    legacy = d.get("legacy_text")
    if legacy:
        # 2026-12-28：旧版摘要曾固定最多 1200 字且在 make_doc 量完长度之后才由 wb_api 注入
        # （wb_api.py:3906-3908），启用 include_legacy_rule_handoff → 必超闸门。
        # 现在它只能用「槽位渲染完后的剩余预算」，连标题/截断标记一起算；不够就整段不进 md。
        base_len = len("\n".join(head + blocks + [tail])) + 1
        pfx = "\n## 旧版摘要（只读兼容）\n"
        room = int(limit) - base_len - len(pfx) - 60
        leg = str(legacy)
        if room >= 120:
            show = leg[:min(1200, room)]
            mark = ""
            if len(show) < len(leg):
                mark = "\n…（旧版摘要按预算只保留前 %d/%d 字）" % (len(show), len(leg))
            blocks.append(pfx + show + mark)
    out = head + blocks + [tail]
    return "\n".join(out) + "\n"


def render_md(doc):
    """结构化槽位 → 人读/RAG 的 markdown（每次重写，不追加旧摘要）。"""
    lim = _summary_limit()
    try:
        _dl = int(((doc or {}).get("size") or {}).get("limit_chars") or 0)
        if _dl > 0:
            lim = min(lim, _dl)   # 生成时按更小上限裁过 → 旧版摘要不能借后来调大的配置再长回去
    except Exception:
        pass
    return _render_md_limit(doc, lim)


def _fm(doc):
    ts = doc.get("updated_at") or _now_iso()
    return ["---", "schema: handoff/v1", "sid: %s" % (doc.get("sid") or ""),
            "round: %s" % doc.get("round", 0), "ctx: %s" % doc.get("context_tokens_at_rotation", 0),
            "ts: %s" % ts, "hash: %s" % (doc.get("source_hash") or ""),
            "tags: %s" % json.dumps(["接力", "会话"], ensure_ascii=False), "---", ""]


# ---------------------------------------------------------------- 保存 / 读取 / 清理

def _rebuild():
    sys.path.insert(0, str(ROOT))
    import rag_index
    rag_index.build(str(DIR), LIB, quiet=True)


def save(sid, round_no, summary, ctx=0, tags=None, rebuild=True, slots=None,
         doc=None, prev_round=None, truncated=False):
    """写一份 handoff（结构化 doc 或旧文本 summary 都接）。返回 .md 路径。

    · summary 是 dict → 当 doc（含 slots）
    · slots 给了 → make_doc
    · 否则旧文本 → 包装成 doc（legacy_text + 从文本尽量解析数字=key_numbers）
    """
    mc = None
    try:
        import context_config as cc
        mc = int((cc.load().get("compression") or {}).get("summary_max_chars") or 3500)
    except Exception:
        pass
    if doc is None:
        if isinstance(summary, dict):
            doc = summary
        elif slots is not None:
            doc = make_doc(sid, round_no, slots, max_chars=mc, ctx=ctx,
                           prev_round=prev_round, truncated=truncated)
        else:
            text = (str(summary or "")).strip()
            if not text:
                return ""
            # 旧文本兼容：改成结构化壳，数字抽成 key_numbers（不丢）
            sl = empty_slots()
            sl["tool_conclusions"].append(_entry(structure_aware_trim(text, mc or 3500)))
            for mm in _NUM_RE.finditer(text):
                sl["key_numbers"].append(_entry((mm.group(1) or mm.group(2) or "").strip()))
            doc = make_doc(sid, round_no, sl, max_chars=mc, ctx=ctx, prev_round=prev_round,
                           source="legacy-text-port", truncated=truncated)
            doc["legacy_text"] = text
    if not doc or not (doc.get("slots") or ""):
        return ""
    doc = dict(doc)
    doc.setdefault("schema_version", "1.0")
    # 写入契约（主干三）：槽位逐条过闸门，脏条目隔离到 handoff_rejected.jsonl，不进常驻。
    # v2.0 F018：闸门异常时 fail-closed —— 不写任何 handoff 文件（旧实现吞异常后仍把原始
    # slots 落盘，属于 fail-open）。
    try:
        import memory_contract as _mc
        _clean, _rej = _mc.gate_handoff_slots(doc.get("slots") or {}, sid=sid, round_no=round_no)
        doc["slots"] = _clean
        doc["contract"] = {"version": _mc.CONTRACT_VERSION, "rejected": len(_rej)}
        # 2026-12-28：契约闸门可能改写/补齐槽位文本；落盘前按同一把「渲染后 md 长度」尺再校一次，
        # 免得 wb_api 量的是闸门之前的长度、写进文件/索引的却是更长的版本。与 make_doc 同源。
        try:
            _mc_fit = _summary_limit()
            try:
                _dl = int((doc.get("size") or {}).get("limit_chars") or 0)
                if _dl > 0:
                    _mc_fit = min(_mc_fit, _dl)   # 生成时按更小上限裁过 → 落盘也不能长回去
            except Exception:
                pass
            doc["slots"] = normalize_slots(doc.get("slots") or {})
            if len(render_md(doc)) > _mc_fit:
                _fit_doc(doc, _mc_fit, dropped=doc.setdefault("dropped_by_slot", {}),
                         truncated=bool(doc.get("truncated")))
            else:
                doc["source_hash"] = _slots_hash(doc["slots"])
                doc.setdefault("size", {})["rendered_chars"] = len(render_md(doc))
                doc["size"]["limit_chars"] = _mc_fit
                doc["size"]["hard_overflow"] = False
        except Exception as _e_fit:
            print("handoff_store: 闸门后 refit 失败（保留闸门结果）%r" % (_e_fit,), file=sys.stderr)
    except Exception as _e:
        print("handoff_store: 契约闸门异常，拒绝落盘 %r" % _e, file=sys.stderr)
        raise RuntimeError("handoff 契约闸门异常，拒绝落盘：%r" % (_e,))
    doc["sid"] = str(doc.get("sid") or sid or "")
    doc["round"] = int(doc.get("round") if doc.get("round") is not None else round_no or 0)
    doc["updated_at"] = doc.get("updated_at") or _now_iso()
    if tags:
        doc["tags"] = tags
    DIR.mkdir(parents=True, exist_ok=True)
    jp = DIR / _json_name(sid, round_no)
    mp = DIR / _name(sid, round_no)
    # v2.0 F018：JSON/MD 先各自写唯一 tmp + flush/fsync，再替换；同一 handoff 文件锁
    # 串行化并发 save（旧实现固定 .json.tmp/.md.tmp，两个写者会互撞）。
    body = "\n".join(_fm(doc)) + render_md(doc)
    _tag = "%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
    tmpj = jp.with_name(jp.name + ".tmp." + _tag)
    tmpm = mp.with_name(mp.name + ".tmp." + _tag)
    try:
        with io.open(tmpj, "w", encoding="utf-8", newline="") as f:
            json.dump(doc, f, ensure_ascii=False, indent=1)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        with io.open(tmpm, "w", encoding="utf-8", newline="") as f:
            f.write(body)
            f.flush()
            try:
                os.fsync(f.fileno())
            except Exception:
                pass
        with _mc._file_lock(jp):
            os.replace(tmpj, jp)
            os.replace(tmpm, mp)
    finally:
        for _t in (tmpj, tmpm):
            try:
                if _t.exists():
                    _t.unlink()
            except Exception:
                pass
    if rebuild:
        try:
            _rebuild()
        except Exception as e:
            print("handoff_store: 重建索引失败 %r" % e, file=sys.stderr)
    return str(mp)


def load_doc(sid, round_no):
    p = DIR / _json_name(sid, round_no)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def latest(sid=None, prefer_json=True):
    """取最新 handoff（给工作区常驻块）。返回 {path, doc, summary, updated_at}。"""
    if not DIR.exists():
        return None
    js = sorted(DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if sid:
        pref = _safe(sid)
        sel = [p for p in js if p.name.startswith(pref + "-r")]
        if sel:
            js = sel
    for p in js[:1]:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            sl = doc.get("slots") or {}
            brief = []
            for k in ("goal_acceptance", "hard_constraints", "done_artifacts",
                      "open_issues", "key_numbers"):
                arr = sl.get(k) or []
                if arr:
                    brief.append("%s:%s" % (SLOT_LABELS[k].split("(")[0].split(" ")[0],
                                            " / ".join(str(x.get("text") if isinstance(x, dict)
                                                              else x)[:60] for x in arr[:2])))
            return {"path": str(p), "doc": doc, "summary": " ｜ ".join(brief) or "（空槽位）",
                    "updated_at": doc.get("updated_at") or _iso_mtime(p)}
        except Exception:
            pass
    mds = sorted(DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    if sid:
        sel = [p for p in mds if p.name.startswith(_safe(sid) + "-r")]
        if sel:
            mds = sel
    if mds:
        body = mds[0].read_text(encoding="utf-8", errors="replace")
        if body.startswith("---"):
            _end = body.find("\n---", 3)
            if _end > 0:
                body = body[_end + 4:]
        return {"path": str(mds[0]), "doc": None,
                "summary": " ".join(body.split())[:320], "updated_at": _iso_mtime(mds[0])}
    return None


def _iso_mtime(p):
    try:
        return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(Path(p).stat().st_mtime))
    except Exception:
        return _now_iso()


def prune(max_files=None, ttl_days=None, rebuild=True):
    """按 TTL + 文件上限清理（成对删 .md/.json）；返回 (removed, kept)。"""
    max_files = MAX_FILES if max_files is None else max_files
    ttl_days = TTL_DAYS if ttl_days is None else ttl_days
    if not DIR.exists():
        return 0, 0
    files = sorted(DIR.glob("*.md"), key=lambda p: p.stat().st_mtime, reverse=True)
    cutoff = time.time() - ttl_days * 86400
    removed = 0
    for i, p in enumerate(files):
        try:
            too_old = ttl_days > 0 and p.stat().st_mtime < cutoff
            too_many = max_files > 0 and i >= max_files
            if too_old or too_many:
                jp = p.with_suffix(".json")
                p.unlink()
                if jp.exists():
                    jp.unlink()
                removed += 1
        except OSError:
            pass
    kept = len(list(DIR.glob("*.md")))
    if removed and rebuild:
        try:
            _rebuild()
        except Exception:
            pass
    return removed, kept


def recall(query, top=2, min_score=2.0, max_chars=200):
    """从 handoff 库检索相关历史会话目录（只作定位线索，不当事实依据）。"""
    q = (query or "").strip()
    if len(q) < 4:
        return []
    try:
        sys.path.insert(0, str(ROOT))
        import rag_index
        hits = rag_index.search(LIB, q, top=max(top * 3, 6)) or []
    except Exception:
        return []
    out = []
    for h in hits:
        p = str(h.get("path") or "").replace("\\", "/")
        name = os.path.basename(p)
        if not name or not (DIR / name).exists():
            continue
        try:
            score = float(h.get("score") or 0)
        except Exception:
            score = 0.0
        if score < min_score:
            continue
        txt = " ".join(str(h.get("text") or "").split())[:max_chars]
        out.append({"file": os.path.basename(p), "score": round(score, 1), "text": txt})
        if len(out) >= top:
            break
    return out


def stats():
    md = sorted(DIR.glob("*.md")) if DIR.exists() else []
    js = sorted(DIR.glob("*.json")) if DIR.exists() else []
    return {"dir": str(DIR), "lib": LIB, "files": len(md), "json_files": len(js),
            "bytes": sum(p.stat().st_size for p in md),
            "oldest": (md[-1].name if md else None),
            "newest": (md[0].name if md else None)}


if __name__ == "__main__":
    import sys as _s
    cmd = _s.argv[1] if len(_s.argv) > 1 else "stats"
    if cmd == "stats":
        print(json.dumps(stats(), ensure_ascii=False, indent=2))
    elif cmd == "prune":
        print(prune())
    elif cmd == "rebuild":
        _rebuild()
        print("rebuilt", LIB)
    elif cmd == "recall":
        print(json.dumps(recall(_s.argv[2] if len(_s.argv) > 2 else "测试"),
                         ensure_ascii=False, indent=2))
    elif cmd == "latest":
        print(json.dumps(latest(_s.argv[2] if len(_s.argv) > 2 else None),
                         ensure_ascii=False, indent=1, default=str)[:2000])
    elif cmd == "trimtest":
        t = _s.argv[2] if len(_s.argv) > 2 else "x = (1, 2, 3)\n"
        print(structure_aware_trim(t, int(_s.argv[3]) if len(_s.argv) > 3 else 20))
    else:
        print("用法: handoff_store.py stats|prune|rebuild|recall <q>|latest [sid]|trimtest <t> <n>")
