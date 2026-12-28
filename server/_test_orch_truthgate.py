# -*- coding: utf-8 -*-
"""Agent 编排 truth-gate 专项回归（由 2026-12-03 真实日志驱动）。

覆盖的真实失败：
  1. 问 MOSS 生图版权 → RAG 命中投资/插件索引里只含「向量」一词的无关段落，模型编造版权机制。
  2. 后续轮次把上一轮聊天提示词当检索事实（短期对话污染）。
  3. 问本机生成图片 → 模型调 read_holdings + investment-os list_dir，而不是图片索引能力。
  4. 问 RAG 是不是向量 → 模型把 BM25/jieba 编成向量相似度检索。
  5. weak-only 检索不得作为最终事实依据。

此脚本离线可跑，不动真值、不联网、不调大模型。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, r"<WB_ROOT>")
import agent
import tools

FAILED, PASSED = [], []

def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print("%s %-54s %s" % ("PASS" if ok else "FAIL", name, detail))


# 1) 路由：图片检索不能带持仓/投资文档；规则问题应该选 read_rules + 文档
for q in ["能不能检查我之前生的图片", "我电脑里生成的图片在哪里",
          "查一下 ComfyUI 输出目录中的图片"]:
    names = {x["function"]["name"] for x in agent._route_tools(q)}
    check("路由图片意图排除理财工具", not ({"read_holdings", "read_rules"} & names),
          "%s -> %s" % (q, sorted(names)))

names = {x["function"]["name"] for x in agent._route_tools("MOSS生图模型有没有版权限制")}
check("路由版权/模型能力问题走知识库+联网",
      "search_notes" in names and "web_search" in names
      and "read_holdings" not in names,
      str(sorted(names)))

names = {x["function"]["name"] for x in agent._route_tools("我的黄金提醒线和仓位硬顶是多少")}
check("规则问题包括运行时 rules + 文档解释",
      "read_rules" in names and "search_notes" in names,
      str(sorted(names)))

# 2) RAG relevance policy：核心主语没匹配到时只能 weak，不能给确定性答案
for q, text, expect_weak in [
    ("MOSS 模型版权限制", "向量耦合是一种插件间通信方式，模块可提供服务。", True),
    ("MOSS 模型版权限制", "MOSS-Image 模型许可证规定仅限非商业使用。", False),
    ("检索我生成的图片", "向量索引可用来搜索文档片段。", True),
    ("无交易带上下限", "无交易带的下限是8%，定义上限22%。", False),
]:
    d = tools.classify_relevance(q, {"text": text, "path": "test.md", "idf_ratio": 0.6})
    check("relevance %-22s" % q, d["level"] == ("weak" if expect_weak else "usable"),
          "%s -> %s / %s" % (text[:42], d["level"], d["reason"]))

# 2b) 2026-12-20 修：全宽泛词查询原来在 matched_all 上 NameError（return 前还有死代码）。
for q, text in [("模型 图片 文件", "这些模型和图片都在文件里。"),
                ("模型 图片", "这些词一个都没出现。")]:
    try:
        d = tools.classify_relevance(q, {"text": text, "path": "test.md"})
        check("broad-only relevance %s" % q, d["level"] == "weak",
              "%s / matched_all=%s" % (d["reason"], d.get("matched_all")))
    except Exception as e:
        check("broad-only relevance %s" % q, False, "%s: %s" % (type(e).__name__, e))

# 2c) 2026-12-20 修：未知库名以前悄悄回退成 invest/qa/kb，隔离库检索会打到生产库。
check("custom library is searched as itself", tools._lib_chain("redteam") == ("redteam",),
      str(tools._lib_chain("redteam")))
check("invest still keeps the invest->qa->kb chain",
      tools._lib_chain("invest") == ("invest", "qa", "kb"), str(tools._lib_chain("invest")))

# 3) weak-only search result carries an explicit machine-readable stop flag
raw = {"ok": True, "count": 1, "library": "invest", "hits": [
    {"path": "_audit/workbench-sdk/PLUGIN-GUIDE.md", "line": 246,
     "score": 44.03, "idf_ratio": 0.6,
     "text": "A 插件要给 B 插件提供数据用服务；多个插件共享向量索引。"}
]}
policy = tools.apply_relevance_policy("MOSS模型版权限制", raw)
check("search_notes weak-only => abstain_required",
      policy.get("abstain_required") is True and not policy.get("usable_hits"),
      json.dumps(policy, ensure_ascii=False)[:220])
check("weak hits retained for context but marked weak",
      len(policy.get("hits", [])) == 1
      and isinstance(policy["hits"][0].get("relevance"), dict)
      and policy["hits"][0]["relevance"]["level"] == "weak",
      json.dumps(policy["hits"][0].get("relevance"), ensure_ascii=False)[:150])

# 4) Agent runtime has an explicit abstention guard for low-relevance search results
src = Path(r"<WB_ROOT>\agent.py").read_text(encoding="utf-8")
check("agent handles abstain_required before next model turn",
      "abstain_required" in src and "relevance_gate" in src,
      "search result weak-only stops evidence-based assertions")
check("SYSTEM says weak RAG is not evidence",
      "abstain_required" in agent.SYSTEM and "有出处 ≠ 有相关出处" in agent.SYSTEM,
      "system prompt contains hard relevance-evidence rule")

print("RESULT %d pass / %d fail" % (len(PASSED), len(FAILED)))
sys.exit(1 if FAILED else 0)
