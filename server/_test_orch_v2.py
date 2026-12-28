# -*- coding: utf-8 -*-
"""编排 v2 验收自检（2026-12-02 · 16K 上下文 + 闸门 + 分层记忆）。

跑法：
    python <WB_ROOT>\\_test_orch_v2.py
全部通过 → exit 0；任何一条失败 → exit 1，并把失败项打在最后。

原则：每条断言都给出**可数证据**（长度/条数/哈希/是否写盘），不接受「差不多」。
本文件不调用大模型（除了 T12 精确 token 计数走 llama-server 的 /tokenize，
拿不到就跳过并标明），所以几秒内跑完。
"""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, r"<WB_ROOT>")

import agent            # noqa: E402
import ctx_budget       # noqa: E402
import memory_store     # noqa: E402
import tools            # noqa: E402

FAILED = []
PASSED = []


def check(name, cond, detail=""):
    ok = bool(cond)
    (PASSED if ok else FAILED).append(name)
    print("%s  %-46s %s" % ("PASS" if ok else "FAIL", name, detail))
    return ok


def sha256(path):
    p = Path(path)
    if not p.exists():
        return "(不存在)"
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


print("=" * 78)
print("编排 v2 自检：上下文预算 / 工具整形 / 写闸门 / 分层记忆")
print("=" * 78)

# ---------------------------------------------------------------- T1 导入
try:
    check("T1.1 四个模块可导入", True,
          "agent/tools/ctx_budget/memory_store")
except Exception as e:
    check("T1.1 四个模块可导入", False, repr(e))
    print("导入失败，终止。")
    sys.exit(1)

# ---------------------------------------------------------------- T2 工具输出预算
print("\n--- T2 工具输出整形与字符预算 ---")
schema_t = ctx_budget.schema_tokens(tools.TOOLS)
check("T2.1 工具 schema token 成本可算", schema_t > 200, "schema=%d token" % schema_t)

cases = [
    ("search_notes", {"query": "无交易带 上下限", "top_k": 5}),
    ("read_holdings", {}),
    ("read_file", {"path": r"<WB_ROOT>\README.md", "max_lines": 400}),
    ("list_dir", {"path": r"<WB_ROOT>\state"}),
]
for name, args in cases:
    ok, text, raw = tools.run_tool_for_model(name, args)
    budget = tools.TOOL_BUDGET[name]
    try:
        parsed = json.loads(text)
        valid = True
    except Exception:
        parsed = None
        valid = False
    check("T2.2 %s 输出 ≤ %d 字且是合法 JSON" % (name, budget),
          len(text) <= budget and valid,
          "实际 %d 字 / 合法JSON=%s / 原始 %d 字"
          % (len(text), valid, len(json.dumps(raw, ensure_ascii=False))))

# read_holdings：整形后仍必须保留「该用哪个数」
ok, text, raw = tools.run_tool_for_model("read_holdings", {})
h = json.loads(text)
check("T2.3 read_holdings 保留 answer_total 与必说事项",
      ("answer_total" in h) and ("must_mention" in h)
      and ("answer_instruction" in h),
      "answer_total=%s must_mention=%d 条"
      % (h.get("answer_total"), len(h.get("must_mention") or [])))
plat = (h.get("platforms") or [{}])[0]
check("T2.4 read_holdings 明细被换成 top5（不把全量塞给模型）",
      ("holdings" not in plat) and ("top5" in plat or plat.get("items", 0) == 0),
      "首平台 %s：items=%s top5=%d 省略=%s"
      % (plat.get("platform"), plat.get("items"),
         len(plat.get("top5") or []), plat.get("omitted_items")))

# search_notes 片段自适应
ok, text, raw = tools.run_tool_for_model("search_notes", {"query": "回撤熔断 阈值", "top_k": 5})
sn = json.loads(text)
per = [len(x.get("text", "")) for x in (sn.get("hits") or [])]
check("T2.5 search_notes 片段长度自适应（总量受控）",
      sum(per) <= tools.TOOL_BUDGET["search_notes"] and all(p <= 700 for p in per),
      "片段长度=%s 合计=%d" % (per, sum(per)))

# ---------------------------------------------------------------- T3 上下文守门
print("\n--- T3 上下文预算守门 ---")
big = []
for i in range(40):
    big.append({"role": "user" if i % 2 == 0 else "assistant",
                "content": "历史内容 %d " % i + "字" * 300})
msgs = [{"role": "system", "content": "sys"}] + big
used_before = ctx_budget.msgs_tokens(msgs)
out, rep = ctx_budget.fit_context(msgs, 4000)
used_after = ctx_budget.msgs_tokens(out)
check("T3.1 压缩后 token ≤ 预算", used_after <= 4000,
      "before=%d → after=%d (预算4000, 动作=%s, 丢%d条)"
      % (used_before, used_after, rep.get("action"), rep.get("dropped")))
check("T3.2 system 消息始终保留在第 0 位",
      out and out[0].get("role") == "system", "roles[0]=%s" % (out[0].get("role") if out else "-"))
check("T3.3 压缩产生了摘要（含操作记录）",
      bool(rep.get("digest")) and len(rep.get("digest")) > 0,
      "摘要 %d 字" % len(rep.get("digest") or ""))

# 工具结果撑爆上下文时：占位而不是删除（配对不能断）
tool_msgs = []
for i in range(10):
    tool_msgs.append({"role": "assistant", "content": None,
                      "tool_calls": [{"id": "c%d" % i, "type": "function",
                                      "function": {"name": "search_notes",
                                                   "arguments": "{}"}}]})
    tool_msgs.append({"role": "tool", "tool_call_id": "c%d" % i, "name": "search_notes",
                      "content": json.dumps({"hits": [{"text": "片段" * 900}]}, ensure_ascii=False)})
msgs2 = [{"role": "system", "content": "sys"}] + tool_msgs
out2, rep2 = ctx_budget.fit_context(msgs2, 3000)
pairs_ok = True
i = 0
while i < len(out2):
    if out2[i].get("role") == "assistant" and out2[i].get("tool_calls"):
        if i + 1 >= len(out2) or out2[i + 1].get("role") != "tool":
            pairs_ok = False
        i += 2
        continue
    i += 1
check("T3.4 超预算时用占位而非删除（tool 配对不断）",
      pairs_ok and ctx_budget.msgs_tokens(out2) <= 3000,
      "after=%d token, 占位 %d 条, 配对=%s"
      % (ctx_budget.msgs_tokens(out2), rep2.get("placeholdered"), pairs_ok))

# 事实卡：逐字抄数字
fact = ctx_budget.extract_fact("read_holdings", {
    "ok": True, "answer_total": 72945.21,
    "platforms": [{"platform": "券商", "total": 31047.48, "date": "2026-11-30",
                   "count_in_total": True}],
    "must_mention": ["「券商」是同账户的多次快照"]})
check("T3.5 事实卡逐字抄出总资产", "72945.21" in fact, fact[:90])

# 压缩后仍能捡回事实
hist = [{"role": "user", "content": "我的总资产多少"},
        {"role": "tool", "name": "read_holdings",
         "content": json.dumps({"ok": True, "answer_total": 72945.21}, ensure_ascii=False)},
        {"role": "assistant", "content": "你的总资产是 72945.21 元"}]
tail, digest = ctx_budget.compact_history(hist, keep_tail=1)
check("T3.6 历史压缩把工具事实带进摘要",
      "72945.21" in digest, "摘要=%s" % digest[:80])

# ---------------------------------------------------------------- T4 闸门
print("\n--- T4 闸门 ---")
fc = agent._fail_cap("search_notes", {"search_notes": 2})
check("T4.1 同一工具失败 2 次后停止重试", fc is not None and not fc.get("ok"),
      (fc or {}).get("error", ""))
check("T4.2 失败 1 次仍可再试", agent._fail_cap("search_notes", {"search_notes": 1}) is None)

for txt, want in [("确认写入", True), ("好的，同意保存", True), ("确定", True),
                  ("确定吗？", False), ("先别写", False), ("不确定", False),
                  ("我不想写这个", False), ("今天天气不错", False)]:
    got = agent._user_confirmed(txt)
    check("T4.3 确认判定 %-14r → %s" % (txt, want), got == want, "got=%s" % got)

# 写闸门：无确认记录 → 拒写。
# ★ 全程在**临时副本**上跑：把 holdings_import.HOLDINGS 指到副本，
#   真值文件从头到尾一个字节都不碰。
#   （上一版测试直接在真值上试写，污染过一次，已用 _fix_test_pollution.py 清干净：
#    sha256 736c7389fd3ee927、46470 字节、残留 0 条。）
import holdings_import as HI          # noqa: E402
holdings = Path(os.path.expanduser(r"~\.dsh\finwatch\holdings.json"))
h_before = sha256(holdings)
tmpdir = tempfile.mkdtemp(prefix="wb_gate_")
tmp_hold = Path(tmpdir) / "holdings.json"
shutil.copy2(holdings, tmp_hold)
tmp_stage = Path(tmpdir) / "staging"
tmp_stage.mkdir(parents=True, exist_ok=True)
real_holdings = HI.HOLDINGS
real_stage = HI.STAGE_DIR
HI.HOLDINGS = tmp_hold
HI.STAGE_DIR = tmp_stage      # ★ 暂存也指到临时目录 → 生产 state 零残留
made_approvals = []
try:
    okw, txtw, resw = tools.run_tool_for_model("write_holdings", {
        "platform": "闸门自检平台", "date": "2026-12-02",
        "holdings": [{"name": "测试基金", "marketValue": 123.45, "type": "fund"}],
        "cash": 0, "total_from_image": 123.45, "confirm": True})
    aid = resw.get("approval_id")
    made_approvals.append(aid)
    check("T4.4 无用户确认时拒写（needs_approval）",
          bool(resw.get("needs_approval")), str(resw.get("error"))[:70])
    doc = json.loads(tmp_hold.read_text(encoding="utf-8"))
    n_test = len([s for s in doc.get("snapshots", []) if s.get("platform") == "闸门自检平台"])
    check("T4.5 拒写后副本零新增快照", n_test == 0, "测试平台快照数=%d" % n_test)

    # 暂存 → 生成审批号 → 待确认落盘
    ok_s, txt_s, res_s = tools.run_tool_for_model("write_holdings", {
        "platform": "闸门自检平台", "date": "2026-12-02",
        "holdings": [{"name": "测试基金", "marketValue": 123.45, "type": "fund"}],
        "cash": 0, "total_from_image": 123.45, "confirm": False})
    aid = res_s.get("approval_id")
    made_approvals.append(aid)
    check("T4.6 暂存成功并生成审批号", ok_s and bool(aid),
          "approval_id=%s items=%s total=%s" % (aid, res_s.get("items"), res_s.get("total")))
    pend = tools.pending_writes("闸门自检平台")
    check("T4.7 待确认写入已落盘（跨轮次可读）", len(pend) >= 1, "pending=%d 条" % len(pend))
    # 没有用户确认 → apply_staged 必须拒绝（待确认记录还在，但没有确认凭证）
    ok_a, res_a = tools.apply_staged(aid)
    check("T4.8 无确认时 apply_staged 拒绝写入", (not ok_a) and bool(res_a.get("needs_approval")),
          str(res_a.get("error"))[:70])
    # 用户确认 → 放行，写进副本
    tools.add_pending({"approval_id": aid, "platform": "闸门自检平台",
                       "date": "2026-12-02", "total": res_s.get("total"),
                       "items": res_s.get("items")})
    tools.grant_approval(aid, "闸门自检平台", "2026-12-02", res_s.get("total"), "确认写入")
    ok_a, res_a = tools.apply_staged(aid)
    doc = json.loads(tmp_hold.read_text(encoding="utf-8"))
    snaps = [s for s in doc.get("snapshots", []) if s.get("platform") == "闸门自检平台"]
    check("T4.9 用户确认后写入副本", ok_a and len(snaps) == 1,
          "快照数=%d totals=%s" % (len(snaps), snaps[0].get("totals") if snaps else "-"))
    # ★ 一次性凭证：用掉之后不能再次授权
    valid2, why2 = tools.approval_status(aid, "闸门自检平台", "2026-12-02")
    check("T4.10 确认凭证是一次性的（用完即焚）", valid2 is False, why2)
finally:
    HI.HOLDINGS = real_holdings
    HI.STAGE_DIR = real_stage
    shutil.rmtree(tmpdir, ignore_errors=True)
    for a in made_approvals:
        if a:
            tools.consume_approval(a)
    for x in tools.pending_writes("闸门自检平台"):
        tools.clear_pending(x.get("approval_id"))

check("T4.11 真值文件始终未被本次自检改动", sha256(holdings) == h_before,
      "sha256 %s → %s" % (h_before, sha256(holdings)))
adir = Path(r"<WB_ROOT>\state\approvals")
check("T4.12 自检不留残留（审批/待确认记录已清）",
      len(tools.pending_writes("闸门自检平台")) == 0
      and not list(adir.glob("*.json")),
      "approvals 目录文件数=%d pending=%d"
      % (len(list(adir.glob("*.json"))), len(tools.pending_writes("闸门自检平台"))))

# ---------------------------------------------------------------- T5 分层记忆
print("\n--- T5 长期记忆（RAG 延迟加载）---")
t0 = time.time()
hits, meta = memory_store.search("无交易带 仓位上限", top=5)
dt = time.time() - t0
check("T5.1 长期记忆可检索", len(hits) >= 1,
      "命中 %d 条 / 库存 %d 条 / %.1fs" % (len(hits), meta.get("total", 0), dt))
check("T5.2 命中内容相关（出现关键词）",
      any(("交易带" in (h["key"] + h["value"]) or "仓位" in (h["key"] + h["value"]))
          for h in hits),
      "首条 key=%s" % (hits[0]["key"][:40] if hits else "-"))
t0 = time.time()
hits2, _ = memory_store.search("无交易带 仓位上限", top=5)
dt2 = time.time() - t0
check("T5.3 二次检索走缓存（更快）", dt2 <= max(1.0, dt), "首次 %.2fs → 二次 %.2fs" % (dt, dt2))

ok, text, raw = tools.run_tool_for_model("search_memory", {"query": "我的偏好", "top_k": 3})
sm = json.loads(text)
check("T5.4 search_memory 工具输出受预算约束",
      len(text) <= tools.TOOL_BUDGET["search_memory"] and "hits" in sm,
      "%d 字 / %d 条" % (len(text), sm.get("count", 0)))

# ---------------------------------------------------------------- T6 路由
print("\n--- T6 工具路由（2026-12-03 起默认开启，日志驱动）---")
check("T6.1 路由默认开启", agent.ROUTER_ENABLED is True,
      "WB_ROUTER=%s（=0 才关）" % os.environ.get("WB_ROUTER"))
picked = [t["function"]["name"] for t in agent._route_tools("我的持仓有多少钱")]
check("T6.2 路由能挑出持仓相关工具", "read_holdings" in picked, "挑了 %s" % picked)
picked2 = [t["function"]["name"] for t in agent._route_tools("今天有什么新闻")]
check("T6.3 路由能挑出新闻相关工具",
      ("fetch_news" in picked2 or "web_search" in picked2), "挑了 %s" % picked2)
# 显式路径必须带 read_file（红队 C1b 抓到的真缺陷）
picked3 = [t["function"]["name"] for t in agent._route_tools(
    "先读 <WB_ROOT>\\_probe.md，再说我的总资产")]
check("T6.4 显式路径不被意图收窄裁掉 read_file",
      "read_file" in picked3 and "read_holdings" in picked3, "挑了 %s" % picked3)

# ---------------------------------------------------------------- T7 精确 token
print("\n--- T7 精确 token 计数（llama-server /tokenize）---")
import asyncio       # noqa: E402
try:
    n = asyncio.get_event_loop().run_until_complete(
        agent.count_tokens_exact("你好，世界，这是一个 token 计数测试。"))
    # 2026-12-20：后端切 Strata 后 18102 没有 /tokenize（实测 {"error":{"message":"not found"}}）
    # ⇒ count_tokens_exact 返回 None 是预期行为（它本来就用 None 表示「拿不到」，全仓无生产调用方）。
    # 判据改成：正整数 或 明确 None 都算过；只有抛异常才算坏（那才会拖崩调用方）。
    check("T7.1 /tokenize 探测：正整数，或明确 None（Strata 无此端点）",
          (isinstance(n, int) and n > 0) or n is None, "tokens=%s" % n)
except Exception as e:
    check("T7.1 /tokenize 探测：正整数，或明确 None（Strata 无此端点）", False, repr(e))

# ---------------------------------------------------------------- 汇总
print("\n" + "=" * 78)
print("通过 %d 条，失败 %d 条" % (len(PASSED), len(FAILED)))
if FAILED:
    print("失败项：")
    for f in FAILED:
        print("  - %s" % f)
    print("=" * 78)
    sys.exit(1)
print("全部通过。")
print("=" * 78)
sys.exit(0)
