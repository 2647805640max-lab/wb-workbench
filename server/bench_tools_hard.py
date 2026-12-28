# -*- coding: utf-8 -*-
"""难版工具选择测试：诱饵换成**近义/易混**工具。

为什么加这一轮（2026-12-01）：
  第一轮（bench_tools.py）四档全是 100%，我预测的"12 个就掉到 60-70%"被打脸。
  但那一轮的诱饵（send_email / generate_image / calculator）跟核心工具语义差太远，
  测试太容易，不能据此说"工具数量无所谓"。

  真实场景的坑是**工具彼此像**：search_notes / search_docs / search_memory / grep_files
  都能"找东西"，靠 description 区分。模型能不能读准描述，这才是决定要不要按任务裁剪的关键。

设计：
  · 任务沿用第一轮那 20 条（真值不变，仍然有效）。
  · 诱饵换成近义工具，且 description 里**明确划清边界**（比如 search_docs 只搜 PDF/Word）。
  · 如果模型在这种情况下仍然 100%，说明它对 description 敏感，工具多不是问题；
    如果开始选错，说明"按任务只给几个"确实有价值。

跑法：python bench_tools_hard.py [--tiers 4 8 12 20] [--verbose]
"""
import argparse
import json
import sys

import bench_tools as B

# ---------------------------------------------------------------- 近义诱饵（description 划清边界）

HARD_DECOYS = [
    {"type": "function", "function": {
        "name": "search_docs",
        "description": "检索 **PDF / Word 文档**（.pdf/.docx）。不包含 Markdown 笔记。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "search_memory",
        "description": "检索**长期记忆库**（过往会话沉淀的偏好/决策条目）。不是项目文档。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "grep_files",
        "description": "按**正则表达式**在指定目录的文件内容里搜索，返回匹配行。",
        "parameters": {"type": "object", "properties": {
            "pattern": {"type": "string"}, "dir": {"type": "string"}},
            "required": ["pattern"]}}},
    {"type": "function", "function": {
        "name": "fetch_url",
        "description": "抓取**一个已知 URL** 的网页正文并返回。不做搜索。",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "get_news",
        "description": "从**财经新闻源**拉最近头条列表（按时间倒序）。不做关键词检索。",
        "parameters": {"type": "object", "properties": {
            "limit": {"type": "integer"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "read_lines",
        "description": "按**行号区间**读文件（如 100-160 行）。需要已知行号时用。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "start": {"type": "integer"},
            "end": {"type": "integer"}}, "required": ["path", "start", "end"]}}},
    {"type": "function", "function": {
        "name": "tree_view",
        "description": "以**树状结构**递归展示目录（多层）。只列目录名，不列文件。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "depth": {"type": "integer"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "file_info",
        "description": "查看**单个文件**的元信息（大小/修改时间/编码），不读内容。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "semantic_search",
        "description": "向量语义检索（跨所有已索引库）。适合模糊描述，不适合精确关键词。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string"}, "k": {"type": "integer"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "db_query",
        "description": "对 SQLite 数据库执行只读 SQL。",
        "parameters": {"type": "object", "properties": {
            "sql": {"type": "string"}}, "required": ["sql"]}}},
    {"type": "function", "function": {
        "name": "summarize_url",
        "description": "抓取网页并**总结成摘要**（不返回原文）。",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "list_recent",
        "description": "列出**最近修改**的文件（按 mtime 排序），不按目录结构。",
        "parameters": {"type": "object", "properties": {
            "dir": {"type": "string"}, "limit": {"type": "integer"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "index_stats",
        "description": "查看检索索引自身的统计（文件数/块数/构建时间）。",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "读白名单目录下的文本文件（<PROJECTS>\\investment-os、<WB_ROOT>、<PLUGINS> 等）。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "绝对路径或相对投资总仓的路径"},
            "max_lines": {"type": "integer", "description": "最多读多少行，默认 200"}},
            "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "列目录内容，用于找文件。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "目录路径"},
            "pattern": {"type": "string", "description": "文件名正则过滤，可选"}},
            "required": []}}},
    {"type": "function", "function": {
        "name": "search_notes",
        "description": ("检索用户本机文档库（投资总仓等）。回答涉及用户自己的持仓、策略规则、"
                        "历史决策、审计结论的问题前，先调用它。"),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "检索关键词，中文"},
            "top_k": {"type": "integer", "description": "返回条数，默认 5"}},
            "required": ["query"]}}},
]

# 注意：HARD_DECOYS 里已经混入了 read_file / list_dir / search_notes（名字与核心一致），
# 组装时要去重，保证「工具名唯一」——真实 API 不允许重名。


def build_tools(n):
    """组装 n 个工具：核心 4 个 + 近义诱饵，去重保序。"""
    core_names = {t["function"]["name"] for t in B.CORE}
    out = list(B.CORE)
    seen = set(core_names)
    for t in HARD_DECOYS:
        if len(out) >= n:
            break
        nm = t["function"]["name"]
        if nm in seen:
            continue
        seen.add(nm)
        out.append(t)
    # 不够就补第一轮的普通诱饵
    for t in B.DECOYS:
        if len(out) >= n:
            break
        nm = t["function"]["name"]
        if nm in seen:
            continue
        seen.add(nm)
        out.append(t)
    return out[:n]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tiers", type=int, nargs="*", default=[4, 8, 12, 20])
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()

    print("难版：诱饵换成近义工具（search_docs / search_memory / grep_files / fetch_url …）")
    print("任务沿用第一轮 20 条，真值不变\n")
    results = []
    for n in a.tiers:
        tools = build_tools(n)
        assert len(tools) == n, (len(tools), n)
        print("=== 工具数 %d（%s）===" % (n, "、".join(t["function"]["name"] for t in tools)), flush=True)
        r = B.run_tier_with(tools, B.TASKS, verbose=a.verbose)
        r["tier"] = n
        results.append(r)
        print("  正确 %d/%d = %.1f%% | 选错 %d | 未调用 %d | 参数无效 %d | schema %d 字符 | 平均 %.2fs"
              % (r["ok"], len(B.TASKS), r["acc"], r["wrong"], r["none"], r["badargs"],
                 r["schema_chars"], r["avg_lat"]), flush=True)
        if not a.verbose:
            for row in r["rows"]:
                if row[2] != row[1]:
                    print("    ✗ %-28s 期望 %-12s 实得 %s" % (row[0][:28], row[1], row[2]))

    print("\n=== 难版汇总 ===")
    print("%-6s %-8s %-10s %-8s %-8s %s" % ("工具数", "正确率", "schema字符", "选错", "未调用", "平均延迟"))
    for r in results:
        print("%-6d %-8.1f %-10d %-8d %-8d %.2fs"
              % (r["tier"], r["acc"], r["schema_chars"], r["wrong"], r["none"], r["avg_lat"]))

    with open(r"<WB_ROOT>\state\bench_tools_hard_result.json", "w", encoding="utf-8") as f:
        json.dump([{k: v for k, v in r.items() if k != "rows"} for r in results],
                  f, ensure_ascii=False, indent=2)
    print("\n明细已存：<WB_ROOT>\\state\\bench_tools_hard_result.json")


if __name__ == "__main__":
    sys.exit(main())
