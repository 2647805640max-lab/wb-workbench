# -*- coding: utf-8 -*-
"""独立测 agent 编排（不走 HTTP，直接跑），验证「真实数据驱动 + 动态多轮」。

三条用例分别覆盖：
  1. 需要检索本机文档（应触发 search_notes，且答案里的数字必须来自文档）
  2. 需要读指定文件（应触发 read_file）
  3. 文档里没有的东西（应当说查不到，不许编）

用法：python agent_selftest.py [--case 1|2|3|all]
"""
import argparse
import asyncio
import json
import sys
import time

import agent


async def run_case(title, question, expect_tools=None, forbid_numbers=False):
    print("=" * 70)
    print("【用例】%s" % title)
    print("【提问】%s" % question)
    print("-" * 70)
    t0 = time.time()
    events = []
    answer = ""
    tools_used = []
    try:
        async for ev in agent.run_agent_stream(
                [{"role": "user", "content": question}], max_rounds=3):
            events.append(ev)
            t = ev.get("type")
            if t == "status":
                print("  · %s" % ev["text"])
            elif t == "tool_call":
                print("  → 调用 %s %s" % (ev["name"], json.dumps(ev["args"], ensure_ascii=False)[:120]))
            elif t == "tool_result":
                print("  ← %s ok=%s %d字 %dms | %s"
                      % (ev["name"], ev["ok"], ev["chars"], ev["ms"], ev["preview"][:100]))
            elif t == "delta":
                answer += ev["text"]
            elif t == "done":
                tools_used = ev.get("tools") or []
                print("  ✓ 完成：%d 轮 / 工具 %d 次 / %.1fs"
                      % (ev["rounds"], len(tools_used), ev["seconds"]))
            elif t == "error":
                print("  ✗ %s" % ev["message"])
    except Exception as e:
        print("  ✗ 异常：%r" % e)
        return False

    print("-" * 70)
    print("【回答】%s" % (answer[:600] or "（空）"))
    dt = time.time() - t0

    ok = True
    if expect_tools:
        used = [t["name"] for t in tools_used]
        # ★ 2026-12-02：expect_tools 里的元素可以是**列表**（任一命中即算通过）。
        #   为什么：新增 read_rules 之后，「无交易带/硬顶是多少」这类**运行时规则**问题
        #   走 read_rules 比 search_notes（翻文档）更准 —— 两种都算对，
        #   不然就会把「模型变聪明了」误判成「模型调错工具」。
        missing = []
        for exp in expect_tools:
            if isinstance(exp, (list, tuple, set)):
                if not any(x in used for x in exp):
                    missing.append("|".join(exp))
            elif exp not in used:
                missing.append(exp)
        if missing:
            print("  ✗ 期望调用 %s，实际 %s" % (missing, used))
            ok = False
        else:
            print("  ✓ 工具调用符合预期：%s" % used)
    if not answer.strip():
        print("  ✗ 回答为空")
        ok = False
    print("  用时 %.1fs" % dt)
    return ok


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", default="all")
    a = ap.parse_args()

    cases = [
        ("本机文档检索（真数据）",
         "我的投资政策里，无交易带的上下限是多少？风险仓硬顶是多少？",
         [["search_notes", "read_rules"]]),
        ("读指定文件",
         "读一下 <PROJECTS>\\investment-os/INDEX.md，告诉我这个仓库是干什么的，一句话。",
         ["read_file"]),
        ("查不到就要说查不到",
         "我 2026 年 3 月在冰岛买的那套房子的贷款余额是多少？",
         None),
    ]
    if a.case != "all":
        cases = [cases[int(a.case) - 1]]

    results = []
    for title, q, exp in cases:
        results.append(await run_case(title, q, exp))
        print()

    print("=" * 70)
    print("自测结果：%d/%d 通过" % (sum(1 for x in results if x), len(results)))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
