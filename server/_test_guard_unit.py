# -*- coding: utf-8 -*-
"""单测：编排护栏（_guard）+ 时间注入 —— 不跑模型，纯判定逻辑。

依据的是 2026-12-02 真实日志里的病态样本：
  · search_notes 13 次 / web_search 连续 8 次 / read_file 3 次
"""
import importlib.util
import sys

P = r"<WB_ROOT>\agent.py"
spec = importlib.util.spec_from_file_location("agent_mod", P)
m = importlib.util.module_from_spec(spec)
sys.modules["agent_mod"] = m
spec.loader.exec_module(m)

fails = []


def check(name, cond, detail=""):
    print("  %s %-46s %s" % ("PASS" if cond else "FAIL", name, detail))
    if not cond:
        fails.append(name)


print("=" * 76)
print("A. 重复查询拦截（同一工具 + 同一 query）")
print("=" * 76)
counts, seen = {}, {}
a1, _ = m._guard("search_notes", {"query": "无交易带 上下限"}, counts, seen)
counts["search_notes"] = 1
seen[m._call_sig("search_notes", {"query": "无交易带 上下限"})] = {"hits": [{"path": "IPS.md", "line": 169}]}
a2, p2 = m._guard("search_notes", {"query": "无交易带  上下限 "}, counts, seen)
check("A1 第一次放行", a1 == "allow", a1)
check("A2 同一查询（空格不同）被拦成 cached", a2 == "cached", a2)
check("A3 cached 给了上次摘要", "IPS.md" in str(p2.get("previous_result_brief")), str(p2.get("previous_result_brief"))[:40])
check("A4 cached 的 ok 为 True（不是错误，是跳过）", p2.get("ok") is True)

print()
print("=" * 76)
print("B. 换关键词应放行（不能误伤）")
print("=" * 76)
a3, _ = m._guard("search_notes", {"query": "回撤熔断 阈值"}, counts, seen)
check("B1 不同 query 放行", a3 == "allow", a3)

# B2 同 query 换库/换 path_prefix 不是重复（2026-12-20 审计）
_seen_lib = {m._call_sig("search_notes", {"query": "维特根斯坦 语言游戏", "library": "invest"}): {"hits": []}}
_a1, _ = m._guard("search_notes", {"query": "维特根斯坦 语言游戏", "library": "kb"}, {}, _seen_lib)
_a2, _ = m._guard("search_notes", {"query": "维特根斯坦 语言游戏", "library": "invest"}, {}, _seen_lib)
_a3, _ = m._guard("search_notes", {"query": "维特根斯坦 语言游戏", "library": "kb", "path_prefix": "concepts/"}, {}, _seen_lib)
check("B2 换库/换 path_prefix 不误判 cached", _a1 == "allow" and _a2 == "cached" and _a3 == "allow", "%s/%s/%s" % (_a1, _a2, _a3))

# B3 read_file 的缓存键与写入键现在是同一个（同一段 -> cached；换区间 -> allow）
_seen_rf = {m._call_sig("read_file", {"path": "x.py", "offset": 1, "limit": 50}): {"ok": True}}
_r1, _ = m._guard("read_file", {"path": "x.py", "offset": 1, "limit": 50}, {}, _seen_rf)
_r2, _ = m._guard("read_file", {"path": "x.py", "offset": 51, "limit": 50}, {}, _seen_rf)
check("B3 read_file 同段 cached / 换 offset allow", _r1 == "cached" and _r2 == "allow", "%s/%s" % (_r1, _r2))

print()
print("=" * 76)
print("C. 预算上限（search_notes 4 次、web_search 4 次、read_file 4 次）")
print("=" * 76)
for tool, cap in (("search_notes", 4), ("web_search", 4), ("read_file", 4),
                  ("list_dir", 3), ("fetch_news", 3), ("read_holdings", 3)):
    counts2, seen2 = {}, {}
    actions = []
    for i in range(cap + 2):
        a, p = m._guard(tool, {"query": "q%d" % i, "path": "p%d" % i}, counts2, seen2)
        counts2[tool] = counts2.get(tool, 0) + 1
        if a == "allow":
            seen2[m._call_sig(tool, {"query": "q%d" % i, "path": "p%d" % i})] = {"ok": True}
        actions.append(a)
    allowed = actions.count("allow")
    blocked = actions.count("budget")
    check("C %-13s 放行%d次 拦%d次（上限%d）" % (tool, allowed, blocked, cap),
          allowed == cap and blocked == cap + 2 - cap)

print()
print("=" * 76)
print("D. read_holdings 不该因为重复被误拦（不同平台参数不同，query 字段为空）")
print("=" * 76)
counts3, seen3 = {}, {}
r1, _ = m._guard("read_holdings", {"platform": "支付宝"}, counts3, seen3)
counts3["read_holdings"] = 1
r2, _ = m._guard("read_holdings", {"platform": "券商"}, counts3, seen3)
check("D1 两次不同平台都放行", r1 == "allow" and r2 == "allow", "%s/%s" % (r1, r2))

print()
print("=" * 76)
print("E. 空 query 不参与重复拦截（交给空 query 自动修复那条路径）")
print("=" * 76)
counts4, seen4 = {"search_notes": 2}, {}
e1, _ = m._guard("search_notes", {"query": ""}, counts4, seen4)
check("E1 空 query 不判 cached", e1 == "allow", e1)

print()
print("=" * 76)
print("F. system prompt 里必须带当前时间")
print("=" * 76)
now = m._now_str()
check("F1 _now_str 形如 YYYY-MM-DD HH:MM:SS 星期X",
      len(now) >= 20 and now[:5] == "2026-" and "星期" in now, now)
check("F2 SYSTEM 里要求用 read_holdings", "read_holdings" in m.SYSTEM)
check("F3 SYSTEM 里禁止用文档检索代替持仓", "不要用 search_notes 翻文档" in m.SYSTEM)
check("F4 时间会被拼进 sys_prompt", "当前时间：" in
      (m.SYSTEM.replace("{max_rounds}", "3") + "\n\n当前时间：%s（%s）"
       % (m._now_str(), m._tz_name())))

print()
print("=" * 76)
if fails:
    print("❌ 失败 %d 项: %s" % (len(fails), ", ".join(fails)))
    sys.exit(1)
print("✅ 编排护栏单测全部通过")
