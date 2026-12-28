# -*- coding: utf-8 -*-
"""_test_memory_contract.py — 主干三（记忆写入契约）验收。

覆盖：
  A 拒绝要响：不合契约 → 抛 MemoryContractError + 写失败台账（不静默）
  B 合法写入：lesson/fact 落盘并带 _prov，回读可见
  C handoff 槽位闸门：噪声/碎片/裸数被隔离，干净条目留下
  D 契约接在真写入口：handoff_store.save() 落盘文件里不再有崩溃文本
  E 体检表：四区都有结论；工作区探针自我清理（不污染 lessons）
  F 泛化：没见过的措辞/语言/来源同样被同一张规则表判定
"""
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# 自测会写负面用例 → 台账指到临时目录，不能把生产体检表打红
_TMP = tempfile.mkdtemp(prefix="mc_test_")
os.environ.setdefault("WB_MEMORY_FAIL_LOG", os.path.join(_TMP, "fail.jsonl"))
os.environ.setdefault("WB_MEMORY_WRITE_LOG", os.path.join(_TMP, "writes.jsonl"))

import memory_contract as mc

PASS = FAIL = 0
FAILS = []


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("  ok  " + name)
    else:
        FAIL += 1
        FAILS.append(name)
        print("  FAIL %s  %s" % (name, extra))


def _tail(path):
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()[-1:] == "}"]


def _n_fail():
    return len(_tail(mc.FAIL_LOG))


print("A 拒绝要响")
n0 = _n_fail()
try:
    mc.write("lesson", {"text": "只有正文没有 trigger 和 fix", "trigger": "", "fix": ""},
             writer="test", source="test")
    raised = False
except mc.MemoryContractError as e:
    raised = True
    check("A1 缺 trigger/fix → 抛异常且列出缺字段", "trigger" in str(e) and "fix" in str(e), str(e))
check("A2 被拒时抛异常", raised)
check("A3 被拒写进失败台账(memory_write_fail.jsonl)", _n_fail() == n0 + 1, "%d→%d" % (n0, _n_fail()))
try:
    mc.write("fact", {"id": "t-bad-fact", "kind": "fact", "claim": "没有 recheck 的事实",
                      "as_of": "2026-12-22T10:00:00+08:00", "ttl_hours": 6},
             writer="test", source="test")
    raised2 = False
except mc.MemoryContractError as e:
    raised2 = True
    check("A4 fact 缺 recheck → 拒（复用 facts_ttl 的 schema）", "recheck" in str(e), str(e))
check("A4 抛异常", raised2)
try:
    mc.write("bogus", {"x": 1}, writer="test", source="test")
    raised3 = False
except mc.MemoryContractError:
    raised3 = True
check("A5 未知 kind → 拒", raised3)

print("B 合法写入")
MARK = "【契约自测】临时教训"
r = mc.write("lesson", {"text": MARK + "：写入必须带 trigger 与 fix", "trigger": "自测",
                       "fix": "跑完删掉", "project": "_contract", "pinned": False},
             writer="test", source="self-test")
check("B1 lesson 落盘", MARK[:8] in mc.LESSONS.read_text(encoding="utf-8"))
check("B2 记录带 _prov（writer/source/contract）",
      (r.get("_prov") or {}).get("contract") == mc.CONTRACT_VERSION
      and (r.get("_prov") or {}).get("writer") == "test")
check("B3 写入台账留痕", any(x.get("kind") == "lesson" and x.get("writer") == "test"
                       for x in _tail(mc.WRITE_LOG)))
import context_regions as cr
seen = [x for x in cr._lessons(limit=30) if str(x.get("text", "")).startswith("【契约自测】")]
check("B4 常驻读路径能读到刚写的 lesson", len(seen) == 1, len(seen))
mc.close_lesson("【契约自测】", status="closed", drop=True)
check("B5 清理后不再出现", not [x for x in cr._lessons(limit=30)
                          if str(x.get("text", "")).startswith("【契约自测】")])

print("C 槽位闸门")
dirty = {
    "hard_constraints": [{"text": "持仓必须按三平台合计口径"}],
    "goal_acceptance": [],
    "done_artifacts": [{"text": "① 找到 holdings.json"}, {"text": "docs/plan.md"}],
    "open_issues": [{"text": "（本轮未完成：Pi 子进程退出码 3221226505（非正常结束）"}],
    "key_numbers": [{"text": "91,460 元"}, {"text": "8.6%", "ctx": "…黄金占比 8.6% 超过提醒线…"}],
    "user_requests": [{"text": "确认"}],
    "tool_conclusions": [],
}
n_rej0 = len(_tail(mc.HANDOFF_REJ))
clean, rej = mc.gate_handoff_slots(dirty, sid="t", round_no=1)
check("C1 崩溃文本被拦(open_issues)", clean["open_issues"] == [] and
      any(r["slot"] == "open_issues" for r in rej))
check("C2 抓取碎片被拦(done_artifacts 只剩正常路径)",
      [e["text"] for e in clean["done_artifacts"]] == ["docs/plan.md"], clean["done_artifacts"])
check("C3 裸数被拦、带上下文的数字留下",
      [e["text"] for e in clean["key_numbers"]] == ["8.6%"], clean["key_numbers"])
check("C4 一句话请求被拦", clean["user_requests"] == [])
check("C5 硬约束原样保留", clean["hard_constraints"][0]["text"] == "持仓必须按三平台合计口径")
check("C6 被拒条目落盘到 handoff_rejected.jsonl", len(_tail(mc.HANDOFF_REJ)) > n_rej0)

print("D 接在真写入口（handoff_store.save）")
import handoff_store as hs
bad_slots = json.loads(json.dumps(dirty))
p = hs.save("contract_test_sid", 1, summary=None, slots=bad_slots, rebuild=False)
disk = json.loads(open(p.replace(".md", ".json"), encoding="utf-8").read())
blob = json.dumps(disk.get("slots"), ensure_ascii=False)
check("D1 落盘 doc 里没有崩溃文本", "退出码" not in blob and "3221226505" not in blob, blob[:200])
check("D2 落盘 doc 里没有抓取碎片", "① 找到" not in blob)
check("D3 doc 记录了契约闸门结果", (disk.get("contract") or {}).get("rejected", 0) >= 4, disk.get("contract"))
check("D4 干净槽位仍在", disk["slots"]["hard_constraints"][0]["text"].startswith("持仓必须"))
for f in (p, p.replace(".md", ".json")):
    try:
        os.remove(f)
    except OSError:
        pass

print("E 体检表")
mc.health(probe=True)                        # 预热一次：清掉历史遗留的探针行
before = len([1 for l in mc.LESSONS.read_text(encoding="utf-8").splitlines() if l.strip()]) if mc.LESSONS.exists() else 0
h = mc.health(probe=True)
after = len([1 for l in mc.LESSONS.read_text(encoding="utf-8").splitlines() if l.strip()]) if mc.LESSONS.exists() else 0
check("E1 四区都有结论", set(h["regions"]) == {"self_awareness", "user_profile", "workspace", "knowledge"})
check("E2 每区都有 ok/writable/detail", all("ok" in v and "writable" in v and v.get("detail")
                                         for v in h["regions"].values()))
check("E3 自我认知区被显式声明为只读（不是漏写）", h["regions"]["self_awareness"]["writable"] is False)
check("E4 探针自我清理：lessons 行数不变", before == after, "%d→%d" % (before, after))
check("E5 工作区探针报回读 OK", any("回读 OK" in d for d in h["regions"]["workspace"]["detail"]),
      h["regions"]["workspace"]["detail"])
check("E6 总判定与分区一致", h["red"] == (not all(v["ok"] for v in h["regions"].values())))

print("F 泛化（没见过的写法也要判对）")
cases = [
    ("硬约束里夹带退出码", "hard_constraints", {"text": "失败时打印 exit code 1 再重试"}, False),
    ("英文碎片", "done_artifacts", {"text": "3. read holdings.json"}, False),
    ("数字带短 ctx", "key_numbers", {"text": "12.5%", "ctx": "…12.5%…"}, False),
    ("正常中文结论", "done_artifacts", {"text": "持仓快照写入 holdings.json 完成（92,655 元）"}, True),
    ("正常带 ctx 数字", "key_numbers", {"text": "92,655 元", "ctx": "…三平台合计 92,655 元，与 answer_total 一致…"}, True),
    ("用户请求 6 字", "user_requests", {"text": "把报表导出一下"}, True),
]
for label, slot, entry, want in cases:
    got = not mc.slot_violations(slot, entry)
    check("F %s → %s" % (label, "通过" if want else "拦截"), got == want,
          "%s got=%s" % (mc.slot_violations(slot, entry), got))

print("\n结果：通过 %d / 失败 %d" % (PASS, FAIL))
if FAILS:
    print("失败项：" + "；".join(FAILS))
sys.exit(1 if FAIL else 0)
