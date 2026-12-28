# -*- coding: utf-8 -*-
"""上下文预算与压缩（16K 的守门人）。

为什么单独一个模块：
  上下文计算是**纯函数**，必须能「不跑模型」就单测。用户验收标准是
  「可数证据」，所以这里每个函数都返回**可数的量**（token 数、条数、字符数），
  不返回「大概」。

三条硬规则（agent.py 每轮请求前都会走一遍）：
  1. **每轮算账**：msgs + 工具 schema + max_tokens ≤ 16384（llama-server 的 -c 16384）。
     实测痛点：原来只对**进来的历史**做了一次 trim，而工具结果是**每轮累加**的，
     4 轮 × 2 个工具 × 2400 字 ≈ 1.9 万字符，很容易撞上限。
  2. **超软阈值（8192）压缩历史**：中间对话换成「事实卡 + 操作记录」，
     只留最近 8 条尾巴。事实卡是**逐字抽取**的数字，不靠模型复述 → 不会幻觉。
  3. **超硬阈值砍工具结果**：把老的 tool 消息换成占位（**保留消息本身**，
     否则 assistant.tool_calls 与 tool 消息配对断了，llama.cpp 的 chat template 会报错）。

顺带说明为什么事实卡不交给模型总结：
  模型复述数字会漂（今天就吃过亏：总资产 41,403.35 / 88,365.08 都是模型自己拼的）。
  所以「事实」由 Python 从工具返回里**逐字段抄**，只有「用户偏好/当前目标」
  这类自然语言才交给模型（可选，WB_COMPACT_LLM=1，默认开，带超时与兜底）。
"""
import json
import os

# 2026-12-04（Qwen4 接入）：上限不再写死。
#   · llama-server 的 -c 改了以后，agent 的预算必须跟着变，否则要么白砍历史、
#     要么静默超限（这是「静默失效」里最难查的一种）。
#   · agent 启动时会用 /props 的真实 n_ctx 调 set_ctx_limit()。
CTX_LIMIT = int(os.environ.get("WB_CTX_LIMIT", "16384"))        # llama-server -c
COMPACT_TRIGGER = int(os.environ.get("WB_COMPACT_TRIGGER", str(CTX_LIMIT // 2)))
RESERVE = int(os.environ.get("WB_CTX_RESERVE", "400"))          # chat template / 协议开销余量
KEEP_TAIL = 8               # 压缩时保留最近几条消息
MAX_DIGEST_CHARS = int(os.environ.get("WB_DIGEST_CHARS", "1200"))  # 摘要最大字符数
# Qwen4 有原生视觉：一张图不是 0 token。估算值只用于**预算**（真实占用看 /tokenize）。
IMAGE_TOKEN_COST = int(os.environ.get("WB_IMAGE_TOKENS", "1024"))
PLACEHOLDER = "(结果因上下文预算被省略；关键数字见【本轮已确认的事实】)"


def set_ctx_limit(n, digest_chars=None):
    """运行时改上下文上限（agent 从 llama-server /props 拿到真实 n_ctx 后调用）。"""
    global CTX_LIMIT, COMPACT_TRIGGER, MAX_DIGEST_CHARS
    n = int(n)
    if n < 2048:
        return {"ok": False, "reason": "n_ctx=%d 太小，拒绝" % n, "ctx_limit": CTX_LIMIT}
    CTX_LIMIT = n
    COMPACT_TRIGGER = int(os.environ.get("WB_COMPACT_TRIGGER", str(n // 2)))
    if digest_chars is None:
        digest_chars = max(1200, min(4000, n // 14))
    MAX_DIGEST_CHARS = int(digest_chars)
    return {"ok": True, "ctx_limit": CTX_LIMIT, "compact_trigger": COMPACT_TRIGGER,
            "digest_chars": MAX_DIGEST_CHARS}


def budget_for(schema_t, gen_tokens, ctx_limit=None, reserve=None):
    """可给「消息」的 token 预算 = n_ctx − 工具 schema − 生成上限 − 协议余量。

    gen_tokens **已经包含思考预留**（见 model_profile.gen_tokens），不要重复扣。
    """
    lim = int(ctx_limit or CTX_LIMIT)
    rsv = int(RESERVE if reserve is None else reserve)
    return max(512, lim - int(schema_t) - int(gen_tokens) - rsv)


def has_image(m):
    """这条消息里有没有图片（Qwen4 视觉输入）。"""
    c = (m or {}).get("content")
    if isinstance(c, list):
        for x in c:
            if isinstance(x, dict) and (x.get("type") == "image_url" or "image_url" in x):
                return True
    return False


def strip_orphan_tools(msgs):
    """删掉「没有对应 assistant.tool_calls」的 tool 消息，返回 (新 msgs, 删除条数)。

    ★ 2026-12-04 自查发现的老 bug：压缩历史（keep_tail 切片）可能正好切在
      assistant.tool_calls 与它的 tool 结果之间 → 尾巴开头留下孤儿 tool 消息。
      llama.cpp 的 chat template 会直接报错（"tool message without tool_calls"）。
      以前只防住了「占位」路径（保留消息），没防住「压缩」路径。
    """
    ids = set()
    for m in msgs or []:
        if m.get("role") == "assistant":
            for tc in (m.get("tool_calls") or []):
                if isinstance(tc, dict) and tc.get("id"):
                    ids.add(tc["id"])
    out, removed = [], 0
    for m in msgs or []:
        if m.get("role") == "tool":
            tcid = m.get("tool_call_id")
            if tcid and tcid not in ids:
                removed += 1
                continue
        out.append(m)
    return out, removed


# ---------------------------------------------------------------- token 估算

def est_tokens(s):
    """粗估 token：中文约 1 token/字，西文约 4 字符/token。

    比这个更准的办法是 llama-server 的 /tokenize（实测可用，见 agent.py
    的 count_tokens_exact）。这里保持纯函数、不发网络请求，方便单测与热路径。
    """
    if not s:
        return 0
    s = str(s)
    cjk = sum(1 for ch in s if ord(ch) > 0x2E80)
    return cjk + (len(s) - cjk) // 4


def msg_tokens(m):
    """一条消息的 token 估算（含 tool_calls 的 JSON 与图片）。

    ★ 2026-12-04：以前 list 型 content 只取 text，图片算 0 token —— Qwen4 有原生视觉，
      一张截图不记账就等于预算失真（静默超限）。现在每张图按 IMAGE_TOKEN_COST 记账。
    """
    c = m.get("content")
    imgs = 0
    if isinstance(c, list):
        parts = []
        for x in c:
            if not isinstance(x, dict):
                continue
            if x.get("type") == "image_url" or "image_url" in x:
                imgs += 1
            else:
                parts.append(str(x.get("text", "")))
        c = " ".join(parts)
    t = est_tokens(c or "") + imgs * IMAGE_TOKEN_COST
    if m.get("tool_calls"):
        t += est_tokens(json.dumps(m["tool_calls"], ensure_ascii=False))
    return t + 6


def msgs_tokens(msgs):
    """一组消息的总 token 估算。"""
    return sum(msg_tokens(m) for m in msgs or [])


def schema_tokens(tools):
    """工具 schema 的 token 成本（OpenAI tools 数组）。"""
    return est_tokens(json.dumps(tools or [], ensure_ascii=False))


# ---------------------------------------------------------------- 事实抽取

def extract_fact(name, result):
    """从工具返回里**逐字段抄**出「以后还要用的事实」。

    这是「事实卡」的唯一来源。原则：**只抄，不推断**。
    抄不到的就不写 —— 宁可摘要短，也不要写出一个模型没见过的数字。
    """
    if not isinstance(result, dict):
        return ""
    ok = result.get("ok")
    try:
        if name == "read_holdings":
            parts = []
            if result.get("answer_total") is not None:
                parts.append("answer_total=%s" % result["answer_total"])
            plats = result.get("platforms") or []
            if plats:
                parts.append("平台合计：" + "、".join(
                    "%s=%s(%s)" % (p.get("platform"), p.get("total"), p.get("date"))
                    for p in plats[:6] if p.get("count_in_total") is not False))
            mm = result.get("must_mention") or []
            if mm:
                parts.append("必须说明：" + "；".join(str(x)[:80] for x in mm[:2]))
            return "read_holdings → " + "，".join(parts) if parts else ""

        if name == "search_notes":
            # ★ 2026-12-03：weak-only 检索已被 agent 证据门替换成 abstain bundle，
            #   事实卡必须如实说「无可用作答证据」，不能写成「0 命中」误导模型。
            status = result.get("evidence_status")
            if status == "NO_RELIABLE_EVIDENCE":
                return "search_notes → 没有可用于作答的依据（只有弱相关片段，已拦下）"
            if status == "RAG_WEAK_WEB_RESULTS":
                items = ((result.get("web_search") or {}).get("items") or [])
                return "search_notes → 本机无依据；联网核验 %d 条" % len(items)
            hits = result.get("hits") or []
            if not hits:
                return "search_notes → 0 命中（索引里没有）"
            return "search_notes(%s) → 命中 %d：%s" % (
                result.get("query") or "", len(hits),
                "；".join("%s:%s(%s)" % (h.get("path"), h.get("line"), h.get("score"))
                          for h in hits[:4]))

        if name == "web_search":
            items = result.get("items") or []
            if not items:
                return "web_search → 0 条"
            return "web_search(%s) → %d 条：%s" % (
                result.get("query") or "", len(items),
                "；".join(str(x.get("title"))[:40] for x in items[:3]))

        if name == "read_file":
            return "read_file(%s) → 共 %s 行，展示了 %s 行" % (
                result.get("path"), result.get("lines"), result.get("shown"))

        if name == "list_dir":
            return "list_dir(%s) → %s 项" % (result.get("path"), result.get("count"))

        if name == "fetch_news":
            items = result.get("items") or []
            return "fetch_news → %d 条标题（%s…）" % (
                len(items), "；".join(str(x.get("title"))[:24] for x in items[:3]))

        if name == "search_memory":
            hits = result.get("hits") or []
            return "search_memory(%s) → 命中 %d：%s" % (
                result.get("query") or "", len(hits),
                "；".join(str(h.get("key"))[:40] for h in hits[:3]))

        if name == "write_holdings":
            if result.get("staged_only"):
                return "write_holdings(%s) → 已暂存 %s 项 / 合计 %s（**未写入**，等用户确认）" % (
                    result.get("platform"), result.get("items"), result.get("total"))
            if ok:
                return "write_holdings(%s) → 已写入持仓库" % result.get("platform")
            return "write_holdings(%s) → 失败：%s" % (
                result.get("platform"), str(result.get("error"))[:80])
    except Exception:
        return ""
    return ""


# ---------------------------------------------------------------- 历史压缩

def build_digest(dropped, max_chars=MAX_DIGEST_CHARS):
    """把被丢掉的那段对话压成「用户问过什么 + 做过什么操作 + 拿到了什么事实」。

    只保留三类信息：
      · 用户的诉求（原文截断，不改写）
      · 工具操作（工具名 + 关键参数）
      · 工具产出的事实（逐字段抄，见 extract_fact）
    客套话、模型的解释、重复的答案一律丢。
    """
    lines = []
    for m in dropped or []:
        role = m.get("role")
        try:
            if role == "user":
                txt = m.get("content")
                if isinstance(txt, list):
                    txt = " ".join(str(x.get("text", "")) for x in txt if isinstance(x, dict))
                txt = " ".join(str(txt or "").split())
                if txt:
                    lines.append("用户：%s" % txt[:120])
            elif role == "assistant" and m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    fn = (tc or {}).get("function") or {}
                    args = " ".join(str(fn.get("arguments") or "").split())
                    lines.append("调用：%s(%s)" % (fn.get("name"), args[:80]))
            elif role == "tool":
                raw = m.get("content")
                res = None
                if isinstance(raw, str):
                    try:
                        res = json.loads(raw)
                    except Exception:
                        res = None
                elif isinstance(raw, dict):
                    res = raw
                nm = m.get("name") or ""
                fact = extract_fact(nm, res) if res is not None else ""
                if fact:
                    lines.append("结果：%s" % fact)
        except Exception:
            continue
    # 去重 + 保持顺序
    seen = set()
    uniq = []
    for ln in lines:
        if ln in seen:
            continue
        seen.add(ln)
        uniq.append(ln)
    out = "\n".join(uniq)
    if len(out) > max_chars:
        out = out[:max_chars] + "…(摘要已截断)"
    return out


def compact_history(history, keep_tail=KEEP_TAIL, max_digest_chars=MAX_DIGEST_CHARS):
    """把进来的历史压成 (保留的尾巴, 摘要)。

    原来这里直接 trim（丢最早的），等于**把用户早先的诉求和已查到的数字一起丢掉**，
    模型后面只能靠猜。现在丢之前先留一份摘要。
    """
    msgs = list(history or [])
    if len(msgs) <= keep_tail:
        return msgs, ""
    dropped, tail = msgs[:-keep_tail], msgs[-keep_tail:]
    # 尾巴开头若是 tool 消息，说明它的 assistant 被切掉了 → 挪进 dropped，别留孤儿。
    while tail and tail[0].get("role") == "tool":
        dropped = dropped + [tail.pop(0)]
    return tail, build_digest(dropped, max_digest_chars)


def fit_context(msgs, budget, keep_tail=KEEP_TAIL):
    """保证 msgs 的 token 总量 ≤ budget。返回 (新 msgs, 报告)。

    报告是可数的：before/after/dropped/action —— 用来在日志和测试里核对。
    """
    msgs = [dict(m) for m in (msgs or [])]
    used = msgs_tokens(msgs)
    report = {"before": used, "after": used, "action": "none",
              "dropped": 0, "placeholdered": 0}
    if used <= budget:
        return msgs, report

    # ① 先压历史：丢掉中间，保留 system + 最近 keep_tail 条
    body = msgs[1:]
    if len(body) > keep_tail:
        dropped, tail = body[:-keep_tail], body[-keep_tail:]
        while tail and tail[0].get("role") == "tool":
            dropped = dropped + [tail.pop(0)]
        report["action"] = "compact"
        report["dropped"] = len(dropped)
        report["digest"] = build_digest(dropped)
        msgs = [msgs[0]] + tail
        msgs, _n = strip_orphan_tools(msgs)
        report["orphan_tools"] = report.get("orphan_tools", 0) + _n
        used = msgs_tokens(msgs)

    # ② 还超：把最老的 tool 结果换成占位（**保留消息**，配对不能断）
    #    带图片的消息不碰：图没了模型就看不见截图，等于静默丢证据。
    if used > budget:
        for m in msgs[1:]:
            if m.get("role") == "tool" and not has_image(m) \
                    and len(str(m.get("content") or "")) > 80:
                m["content"] = PLACEHOLDER
                report["placeholdered"] += 1
                used = msgs_tokens(msgs)
                if used <= budget:
                    break

    # ③ 还超：继续丢最老的历史（但永远保留最后一条 user，且不丢带图片的消息）
    i = 1
    while used > budget and i < len(msgs) - 1:
        if msgs[i].get("role") == "user" and i == len(msgs) - 1:
            i += 1
            continue
        if has_image(msgs[i]):
            i += 1
            continue
        used -= msg_tokens(msgs[i])
        del msgs[i]
        report["dropped"] += 1
        if report["action"] == "none":
            report["action"] = "drop"
    # ③ 之后再清一次孤儿：丢历史时可能把 assistant 丢了、tool 留下
    msgs, _n = strip_orphan_tools(msgs)
    report["orphan_tools"] = report.get("orphan_tools", 0) + _n
    report["after"] = msgs_tokens(msgs)
    return msgs, report


def build_system(base, facts=None, digest=""):
    """拼 system prompt：基础铁律 + 当前时间(调用方加) + 事实卡 + 历史摘要。

    事实卡放最前面（模型最先看到的），历史摘要放后面。
    """
    out = base
    if facts:
        out += "\n\n【本轮已确认的事实】（工具返回里逐字抄来的，可直接引用，别自己重算）\n"
        out += "\n".join("- " + f for f in facts if f)
    if digest:
        out += ("\n\n【历史摘要】（更早的对话已压缩，只保留事实与操作记录）\n"
                + digest)
    return out
