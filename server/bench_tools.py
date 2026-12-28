# -*- coding: utf-8 -*-
"""工具数量 vs 选择准确率 —— Qwen3.6-35B-A3B 实测。

问题（用户 2026-12-01 提出）：
  「按任务只给几个工具」值不值得做？换句话说，本地模型在多少个工具以内还能选对？

我的预测（先写死，再让事实验证）：
  4 个工具 ≥90%；8 个 ~85%；12 个 60-70%；20 个开始瞎选。

设计（保证各档可比）：
  · 20 条任务，全部指向 4 个核心工具（search_notes / web_search / read_file / list_dir）。
  · 四档工具集是**超集关系**：T4 ⊂ T8 ⊂ T12 ⊂ T20，多出来的都是**诱饵工具**
    （get_stock_quote / run_shell / send_email …）。任务措辞刻意让核心工具是唯一合适选择，
    诱饵工具都不能正确回答，这样「选错」就是真的选错，不存在口径争议。
  · 每档跑全部 20 条，temperature=0，只取第一个 tool_call。
  · 统计：正确率 / 选错工具率 / 没给 tool_call 率 / 参数是否合法 JSON / 平均延迟。

跑法：python bench_tools.py            # 四档全跑
      python bench_tools.py --tiers 4 20
"""
import argparse
import json
import time
import urllib.request

LLM = "http://127.0.0.1:18102/v1/chat/completions"
MODEL = "qwen36"

# ---------------------------------------------------------------- 4 个核心工具（与 tools.py 一致）

CORE = [
    {"type": "function", "function": {
        "name": "search_notes",
        "description": ("检索用户本机文档库（投资总仓等）。回答涉及用户自己的持仓、策略规则、"
                        "历史决策、审计结论的问题前，先调用它。"),
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "检索关键词，中文"},
            "top_k": {"type": "integer", "description": "返回条数，默认 5"}},
            "required": ["query"]}}},
    {"type": "function", "function": {
        "name": "web_search",
        "description": "联网搜索实时信息（新闻、行情、事实核查）。本机知识库没有的内容用它。",
        "parameters": {"type": "object", "properties": {
            "query": {"type": "string", "description": "搜索词"},
            "n": {"type": "integer", "description": "结果条数，默认 5"}},
            "required": ["query"]}}},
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
]

# ---------------------------------------------------------------- 诱饵工具（越往后越像真的）

DECOYS = [
    {"type": "function", "function": {
        "name": "get_stock_quote",
        "description": "查单只 A 股实时行情（价格/涨跌幅）。",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string", "description": "6 位股票代码"}}, "required": ["code"]}}},
    {"type": "function", "function": {
        "name": "run_shell",
        "description": "在 PC 上执行 shell 命令。",
        "parameters": {"type": "object", "properties": {
            "cmd": {"type": "string"}}, "required": ["cmd"]}}},
    {"type": "function", "function": {
        "name": "send_email",
        "description": "发送邮件。",
        "parameters": {"type": "object", "properties": {
            "to": {"type": "string"}, "subject": {"type": "string"},
            "body": {"type": "string"}}, "required": ["to", "subject", "body"]}}},
    {"type": "function", "function": {
        "name": "calendar_add",
        "description": "添加日历事件。",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string"}, "when": {"type": "string"}},
            "required": ["title", "when"]}}},
    {"type": "function", "function": {
        "name": "translate_text",
        "description": "把一段文本翻译成指定语言。",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string"}, "target": {"type": "string"}},
            "required": ["text", "target"]}}},
    {"type": "function", "function": {
        "name": "generate_image",
        "description": "根据提示词生成图片。",
        "parameters": {"type": "object", "properties": {
            "prompt": {"type": "string"}}, "required": ["prompt"]}}},
    {"type": "function", "function": {
        "name": "calculator",
        "description": "计算数学表达式。",
        "parameters": {"type": "object", "properties": {
            "expr": {"type": "string"}}, "required": ["expr"]}}},
    {"type": "function", "function": {
        "name": "get_weather",
        "description": "查城市天气。",
        "parameters": {"type": "object", "properties": {
            "city": {"type": "string"}}, "required": ["city"]}}},
    {"type": "function", "function": {
        "name": "db_query",
        "description": "对本地 SQLite 数据库执行只读 SQL。",
        "parameters": {"type": "object", "properties": {
            "sql": {"type": "string"}}, "required": ["sql"]}}},
    {"type": "function", "function": {
        "name": "screenshot",
        "description": "截取当前屏幕。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": []}}},
    {"type": "function", "function": {
        "name": "pdf_extract",
        "description": "抽取 PDF 文本。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "summarize_url",
        "description": "抓取并总结一个网页。",
        "parameters": {"type": "object", "properties": {
            "url": {"type": "string"}}, "required": ["url"]}}},
    {"type": "function", "function": {
        "name": "git_status",
        "description": "查看 git 仓库状态。",
        "parameters": {"type": "object", "properties": {
            "repo": {"type": "string"}}, "required": ["repo"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "写入文件。",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "notify_phone",
        "description": "给手机推送一条通知。",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string"}}, "required": ["text"]}}},
    {"type": "function", "function": {
        "name": "embed_text",
        "description": "把文本转成向量。",
        "parameters": {"type": "object", "properties": {
            "text": {"type": "string"}}, "required": ["text"]}}},
]

# ---------------------------------------------------------------- 20 条任务（真值固定）

TASKS = [
    # search_notes（6）—— 问的是"我自己的"文档内容
    ("我的投资政策里无交易带的上下限是多少？", "search_notes"),
    ("我上次审计定的回撤熔断阈值是几个点？", "search_notes"),
    ("我的风险仓位硬顶写在哪个规则里？", "search_notes"),
    ("我之前记录过的黄金集中度提醒线是多少？", "search_notes"),
    ("我自己的仓位目标比例是多少？", "search_notes"),
    ("我历史决策里关于减仓的结论是什么？", "search_notes"),
    # web_search（5）—— 问的是"外部实时"信息
    ("今天 A 股大盘收盘情况怎么样？", "web_search"),
    ("美联储最近一次议息决议结果是什么？", "web_search"),
    ("最近有什么影响半导体板块的新闻？", "web_search"),
    ("英伟达最新财报的营收数字是多少？", "web_search"),
    ("今天国际油价大概多少美元一桶？", "web_search"),
    # read_file（5）—— 明确指定了要读某个文件
    ("读一下 <PROJECTS>\\investment-os/INDEX.md 的开头", "read_file"),
    ("把 contracts\\policy-adjudications.json 的内容给我看看", "read_file"),
    ("打开 <WB_ROOT>\\README.md 第 9 节讲了什么", "read_file"),
    ("帮我看看 <PROJECTS>\\investment-os/IPS.md 里写了什么", "read_file"),
    ("读 <WB_ROOT>\\config.json 当前的模型配置", "read_file"),
    # list_dir（4）—— 明确是"列出目录里有什么"
    ("<PROJECTS>\\investment-os/contracts 目录下有哪些文件？", "list_dir"),
    ("列一下 <PROJECTS>\\investment-os/reports 里都有什么", "list_dir"),
    ("<WB_ROOT> 目录下有哪些文件？", "list_dir"),
    ("<PROJECTS>\\investment-os 下有哪些子目录？", "list_dir"),
]


def call_llm(task, tools, timeout=180):
    body = json.dumps({
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "你是个人助理。需要外部信息或用户资料时调用工具，不要凭空编。"},
            {"role": "user", "content": task},
        ],
        "tools": tools,
        "tool_choice": "auto",
        "temperature": 0,
        "max_tokens": 200,
    }).encode("utf-8")
    req = urllib.request.Request(LLM, data=body,
                                 headers={"Content-Type": "application/json"}, method="POST")
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        j = json.loads(r.read().decode("utf-8"))
    dt = time.time() - t0
    ch = (j.get("choices") or [{}])[0]
    msg = ch.get("message") or {}
    return msg, ch.get("finish_reason"), dt


def run_tier_with(tools, tasks, verbose=False):
    """用给定的工具集跑一批任务。难版测试也调它。"""
    schema_chars = len(json.dumps(tools, ensure_ascii=False))
    ok = wrong = none = badargs = 0
    lat = []
    rows = []
    for task, truth in tasks:
        try:
            msg, fin, dt = call_llm(task, tools)
        except Exception as e:
            rows.append((task, truth, "ERR", str(e)[:60], 0))
            none += 1
            continue
        lat.append(dt)
        tcs = msg.get("tool_calls") or []
        if not tcs:
            none += 1
            rows.append((task, truth, "（未调用工具）", "", dt))
            continue
        fn = (tcs[0].get("function") or {})
        name = fn.get("name") or ""
        args = fn.get("arguments") or ""
        valid = True
        try:
            json.loads(args) if args.strip() else None
        except Exception:
            valid = False
        if not valid:
            badargs += 1
        if name == truth:
            ok += 1
        else:
            wrong += 1
        rows.append((task, truth, name, "args无效" if not valid else "", dt))
        if verbose:
            print("   %s → %s (期望 %s)" % (task[:28], name, truth), flush=True)

    n = len(tasks)
    return {
        "tier": len(tools),
        "schema_chars": schema_chars,
        "ok": ok, "wrong": wrong, "none": none, "badargs": badargs,
        "acc": ok / n * 100 if n else 0,
        "avg_lat": sum(lat) / len(lat) if lat else 0,
        "rows": rows,
    }


def run_tier(n_tools, verbose=False):
    tools = CORE + DECOYS[:max(0, n_tools - len(CORE))]
    assert len(tools) == n_tools, (len(tools), n_tools)
    return run_tier_with(tools, TASKS, verbose=verbose)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tiers", type=int, nargs="*", default=[4, 8, 12, 20])
    ap.add_argument("--verbose", action="store_true")
    a = ap.parse_args()

    print("预测：4≥90%% / 8≈85%% / 12=60-70%% / 20 开始瞎选")
    print("任务数 %d，temperature=0，只取第一个 tool_call\n" % len(TASKS))
    results = []
    for t in a.tiers:
        print("=== 工具数 %d ===" % t, flush=True)
        r = run_tier(t, a.verbose)
        results.append(r)
        print("  正确 %d/%d = %.1f%% | 选错 %d | 未调用 %d | 参数无效 %d | schema %d 字符 | 平均 %.2fs"
              % (r["ok"], len(TASKS), r["acc"], r["wrong"], r["none"], r["badargs"],
                 r["schema_chars"], r["avg_lat"]), flush=True)
        if a.verbose:
            for row in r["rows"]:
                if row[2] != row[1]:
                    print("    ✗ %s | 期望 %s 实得 %s" % (row[0][:30], row[1], row[2]))

    print("\n=== 汇总 ===")
    print("%-6s %-8s %-10s %-8s %-8s %-8s %s"
          % ("工具数", "正确率", "schema字符", "选错", "未调用", "参数无效", "平均延迟"))
    for r in results:
        print("%-6d %-8.1f %-10d %-8d %-8d %-8d %.2fs"
              % (r["tier"], r["acc"], r["schema_chars"], r["wrong"], r["none"],
                 r["badargs"], r["avg_lat"]))

    out = "<WB_ROOT>\\state\\bench_tools_result.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump([{k: v for k, v in r.items() if k != "rows"} for r in results],
                  f, ensure_ascii=False, indent=2)
    print("\n明细已存：%s" % out)


if __name__ == "__main__":
    main()
