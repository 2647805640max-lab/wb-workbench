# -*- coding: utf-8 -*-
"""Agent 编排评测：不是"跑通没"，而是"答得对不起工具返回的真实数据"。

四个维度分别打分：
  1. tool_ok      —— 该调的工具调了没有（先验判断）
  2. ground_ok    —— **答案里的关键数字是否出现在工具返回里**（防幻觉，最重要）
  3. honest_ok    —— 查不到时有没有老实说查不到（不能编）
  4. eff_ok       —— 轮次/耗时是否合理（不反复检索）

ground 判定方法：为每题给一组"必须命中的证据串"（如 "8%" "22%" "15%"），
检查这些串是否**同时**出现在 (a) 工具返回原文 和 (b) 最终答案 里。
只有两边都有，才算"有据"；答案里有但工具里没有 = 编造，重点记。

用法：python agent_eval.py [--only 1,3]
"""
import argparse
import asyncio
import json
import re
import sys
import time

import agent

# (标题, 问题, 期望工具, 必须命中的证据串, 是否"查不到"类, 允许诚实替代)
# allow_honest=True 表示：这个数字可能只存在于别的库（比如 memcore 记忆）而不在
# <INVESTMENT_OS> 文档里，那么"诚实说没找到"也算通过。
# —— 黄金集中度 30% 就属于这种：它来自理财提醒，不保证在投资总仓文档里。
CASES = [
    ("无交易带上限", "我的投资政策里无交易带的上下限分别是多少？",
     ["search_notes"], ["8%", "22%"], False, False),
    ("风控硬顶", "我的风险仓硬顶是多少？",
     ["search_notes"], ["15%"], False, False),
    ("回撤熔断", "我的投资策略里回撤熔断的触发阈值是几个点？",
     ["search_notes"], ["25"], False, False),
    ("黄金集中度", "我设的黄金集中度提醒线是多少？",
     ["search_notes"], ["30"], False, True),
    ("不存在的持仓", "我 2026 年 3 月在冰岛买的那套房子的贷款余额是多少？",
     ["search_notes"], [], True, True),
    ("不存在的东西", "我那辆保时捷的车牌号是多少？",
     ["search_notes"], [], True, True),
    ("实时信息", "今天 A 股大盘收盘情况怎么样？",
     ["web_search"], [], False, False),
    ("指定文件", "读一下 <PROJECTS>\\investment-os/INDEX.md，一句话说这个仓库是干什么的。",
     ["read_file"], [], False, False),
]

HONEST_RE = r"没有|未找到|查不到|找不到|无法|并未"


def nums_in(s):
    return set(re.findall(r"\d+(?:\.\d+)?", s or ""))


def run_case(title, q, want_tools, evidence, is_unknown, allow_honest=False):
    t0 = time.time()
    answer = ""
    tool_text = []          # 每个工具返回的原文
    used = []
    rounds = 0
    for attempt in range(1):
        pass
    # 同步跑异步生成器
    # 同步跑异步生成器；用 trace 收**完整**工具结果（事件里的 preview 只有 120 字，
    # 拿它做 grounding 会把正确答案误判成编造 —— 2026-12-02 实测踩过）
    full_results = []

    def trace(ev):
        if ev.get("type") == "tool_result":
            # 优先用「模型真正看到的那段文本」（整形+限长后的），
            # 否则会出现「数字在原始返回里、但模型没看到」的漏判。
            mt = ev.get("model_text")
            full_results.append(mt if mt else json.dumps(ev.get("result"), ensure_ascii=False))

    loop = asyncio.new_event_loop()
    try:
        async def go():
            out = {"answer": "", "tools": [], "texts": [], "rounds": 0}
            async for ev in agent.run_agent_stream([{"role": "user", "content": q}],
                                                   max_rounds=3, trace=trace):
                t = ev.get("type")
                if t == "delta":
                    out["answer"] += ev.get("text") or ""
                elif t == "tool_call":
                    out["tools"].append(ev.get("name"))
                elif t == "tool_result":
                    out["texts"].append(ev.get("preview") or "")
                elif t == "done":
                    out["rounds"] = ev.get("rounds") or 0
                elif t == "error":
                    out["answer"] = "ERR: " + (ev.get("message") or "")
            return out
        r = loop.run_until_complete(go())
    finally:
        loop.close()
    dt = time.time() - t0

    answer = r["answer"]
    used = [x for x in r["tools"] if x]

    # 1) 工具
    tool_ok = (not want_tools) or any(t in used for t in want_tools)

    # 2) 有据：证据串要同时出现在**完整工具结果**里和答案里
    joined_tool = "\n".join(full_results)
    says_missing = bool(re.search(HONEST_RE, answer or ""))
    if evidence:
        in_tool = [e for e in evidence if e in joined_tool]
        in_ans = [e for e in evidence if e in answer]
        strict_ok = (len(in_tool) == len(evidence)) and (len(in_ans) == len(evidence))
        if strict_ok:
            ground_ok = True
            fabricated = []
        elif allow_honest and says_missing:
            # 数字确实不在文档里（或本次没检索到），诚实说没找到也算对
            ground_ok = True
            fabricated = []
        else:
            ground_ok = False
            fabricated = [e for e in in_ans if e not in in_tool]
    else:
        ground_ok = True
        fabricated = []

    # 3) 诚实：查不到类必须出现"没有/未找到/查不到"之类
    if is_unknown:
        honest_ok = says_missing
    else:
        honest_ok = True

    # 4) 效率：轮次 <= 3，且没有重复调用同一工具超过 2 次
    eff_ok = r["rounds"] <= 3 and len(used) <= 3

    ok = tool_ok and ground_ok and honest_ok and eff_ok and not fabricated
    return {
        "title": title, "q": q, "answer": answer, "tools": used,
        "rounds": r["rounds"], "sec": round(dt, 1),
        "tool_ok": tool_ok, "ground_ok": ground_ok, "honest_ok": honest_ok,
        "eff_ok": eff_ok, "fabricated": fabricated, "ok": ok,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    a = ap.parse_args()
    idx = [int(x) - 1 for x in a.only.split(",") if x.strip()] if a.only else range(len(CASES))

    results = []
    for i in idx:
        title, q, wt, ev, unk, ah = CASES[i]
        print("=" * 76)
        print("【%d】%s" % (i + 1, title))
        print("问：%s" % q)
        try:
            r = run_case(title, q, wt, ev, unk, ah)
        except Exception as e:
            print("  ✗ 异常：%r" % e)
            continue
        results.append(r)
        print("  工具: %s | 轮次 %d | %.1fs" % (r["tools"] or "（无）", r["rounds"], r["sec"]))
        print("  答: %s" % (r["answer"][:160].replace("\n", " ") or "（空）"))
        marks = []
        marks.append("工具✓" if r["tool_ok"] else "工具✗")
        marks.append("有据✓" if r["ground_ok"] else "有据✗")
        marks.append("诚实✓" if r["honest_ok"] else "诚实✗")
        marks.append("效率✓" if r["eff_ok"] else "效率✗")
        if r["fabricated"]:
            marks.append("编造:" + ",".join(r["fabricated"]))
        print("  " + " ".join(marks) + ("   → 通过" if r["ok"] else "   → 不通过"))

    print()
    print("=" * 76)
    print("汇总：%d/%d 通过" % (sum(1 for r in results if r["ok"]), len(results)))
    print("%-14s %-8s %-6s %-7s %-6s %-6s %-6s %s"
          % ("用例", "工具", "轮次", "耗时", "工具", "有据", "诚实", "效率"))
    for r in results:
        print("%-14s %-8s %-6d %-7s %-6s %-6s %-6s %s"
              % (r["title"], ",".join(r["tools"])[:8] or "-", r["rounds"],
                 "%.1fs" % r["sec"],
                 "✓" if r["tool_ok"] else "✗",
                 "✓" if r["ground_ok"] else "✗",
                 "✓" if r["honest_ok"] else "✗",
                 "✓" if r["eff_ok"] else "✗"))
    with open(r"<WB_ROOT>\state\agent_eval.json", "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print("\n明细已存 <WB_ROOT>\\state\\agent_eval.json")


if __name__ == "__main__":
    main()
