# -*- coding: utf-8 -*-
"""pi 动态上下文拼接 v1.0 —— 离线验收单测（2026-12-21）。

覆盖：配置/schema、配平括号解析 + 多态真值、候选核验、打分分桶、L3 预算拼装、
统一阈值（不再 48k 硬线）、结构化 handoff 槽位/结构边界截断、工具目录与动态路由、
per-run mcp.json（header + direct/deferred）、轮内护栏（外置/单轮上限/收束 stub）、
_prep_rotation 集成（结构化轮换 + 工具白名单 + L3 注水）。

完全离线：不调模型、不联网、只写临时目录（metrics 在集成段被 patch 掉）。
跑法：python _test_context_v1.py
"""
import copy
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent)
sys.path.insert(0, ROOT)

PASSED, FAILED = [], []


def check(name, ok, detail=""):
    (PASSED if ok else FAILED).append(name)
    print("%s %-58s %s" % ("PASS" if ok else "FAIL", name, str(detail)[:140]))


# ======================================================================
# 1) 配置 + schema
# ======================================================================
import context_config as cc
cfg = cc.load()
check("config: 无加载错误", not cfg.get("_load_error"), cfg.get("_load_error") or "ok")
th = cfg["thresholds"]
check("config: 阈值来自 yaml（不是硬编码 48k）",
      th["hard_compress"] == 94208 and th["soft_fold"] == 65536
      and th["soft_compress"] == 81920 and th["pi_fallback"] == 111000, th)
check("config: truth_gate 默认 active（shadow 校准后已切硬门控）",
      cfg["truth_gate"]["mode"] == "active")
check("config: 工具路由默认 active", cfg["tools"]["routing_mode"] == "active")
_l3f = cfg["budgets"].get("l3_stage_factors") or {}
check("config: 软阈值有真实动作因子（soft_fold .75 / soft_compress .5）",
      _l3f.get("soft_fold") == 0.75 and _l3f.get("soft_compress") == 0.5, _l3f)
check("config: 基础工具含 tool_search 之外的 6 个 pi 名",
      len(cfg["tools"]["basic_tools"]) == 6
      and all(x.startswith("mcp__") for x in cfg["tools"]["basic_tools"]))

schemas = {}
for fn in ("memory_item.json", "handoff.json", "tool_catalog_item.json"):
    p = Path(ROOT) / "schema" / fn
    try:
        schemas[fn] = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        schemas[fn] = {"error": str(e)}
check("schema: 3 个 JSON schema 可解析",
      all("error" not in v for v in schemas.values()) and len(schemas) == 3)
check("schema: memory_item 有 9 态 truth_status",
      set(schemas["memory_item.json"]["properties"]["truth_status"]["enum"]) ==
      {"T", "F", "X", "S", "U_NOREF", "U_UNPARSED", "U_UNCOVERED", "U_STALE", "U_TIMEOUT"})
check("schema: handoff 槽位完整",
      set(schemas["handoff.json"]["properties"]["slots"]["required"]) ==
      {"hard_constraints", "goal_acceptance", "done_artifacts", "open_issues",
       "key_numbers", "tool_conclusions", "user_requests"})
check("schema: tool_catalog_item 有 risk_level/schema_ref",
      "risk_level" in schemas["tool_catalog_item.json"]["properties"]
      and "schema_ref" in schemas["tool_catalog_item.json"]["properties"])

# env 覆盖（不改 yaml）
os.environ["WB_CTX_HARD_COMPRESS"] = "90000"
os.environ["WB_CTX_GATE_MODE"] = "shadow"        # 临时回退 shadow（可回退性）
_c2 = cc.load()
check("config: env 可临时回退（hard=90000 / gate=shadow）",
      _c2["thresholds"]["hard_compress"] == 90000 and _c2["truth_gate"]["mode"] == "shadow")
os.environ.pop("WB_CTX_HARD_COMPRESS", None)
os.environ.pop("WB_CTX_GATE_MODE", None)
cc.invalidate()
check("config: 去掉 env 后回到 yaml 值（94208 / active）",
      cc.load()["thresholds"]["hard_compress"] == 94208
      and cc.load()["truth_gate"]["mode"] == "active")


# ======================================================================
# 2) picture_logic 配平括号 + truth_gate 多态
# ======================================================================
import picture_logic as pl
import truth_gate as tg

fx = tempfile.mkdtemp(prefix="ctxv1_kb_")


def _w(rel, text):
    p = Path(fx) / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _fm(t, title, subject="哲学"):
    return "---\ntype: %s\ntitle: %s\nsubject: %s\nupdated: 2026-12-01\n---\n\n# %s\n\n" % (
        t, title, subject, title)


_w("哲学/concepts/甲 (乙 (丙)).md",
   _fm("concept", "甲 (乙 (丙))") + "## 定义\n\n嵌套括号对象。\n\n## 要点\n\n见[[乙概念]]\n")
_w("哲学/concepts/丁 （戊 （己））.md", _fm("source", "丁 （戊 （己））") + "## 定义\n\n全角括号。\n")
_w("哲学/concepts/乙概念.md", _fm("concept", "乙概念") + "## 定义\n\n乙。\n")
_w("哲学/sources/甲 (乙 (丙)).md", _fm("source", "甲 (乙 (丙))") + "## 摘要\n\n另一张同名卡。\n")
_w("_stubs/空壳 (x (y)).md", "---\ntype: redirect\ntitle: 空壳 (x (y))\nsubject: 哲学\n---\n")
pl.build_index(root=fx, refresh=True)
tg.clear_cache()

r = tg.evaluate_expression("EXISTS(甲 (乙 (丙)))")
check("parser: 嵌套半角括号 EXISTS → T", r["status"] == "T", r["status"])
r = tg.evaluate_expression("EXISTS(丁 （戊 （己））)")
check("parser: 全角括号 + 全角空格名字 → T", r["status"] == "T", r["status"])
r = tg.evaluate_expression("EXISTS(空壳 (x (y)))")
check("parser: 空壳卡 EXISTS → T（evidence 带 stub note）",
      r["status"] == "T" and "空壳" in json.dumps(r["atoms"], ensure_ascii=False))
r = tg.evaluate_expression("SLOT(空壳 (x (y)))=定义")
check("gate: 空壳卡 SLOT → U_UNCOVERED", r["status"] == "U_UNCOVERED", r["status"])
r = tg.evaluate_expression("TYPE(乙概念)=source")
check("gate: 类型不符 → F", r["status"] == "F", r["status"])
r = tg.evaluate_expression("TYPE(乙概念)=concept")
check("gate: 类型一致 → T", r["status"] == "T", r["status"])
r = tg.evaluate_expression("TYPE(甲 (乙 (丙)))=concept")
check("gate: 同名多卡类型不同 → X", r["status"] == "X", r["status"])
r = tg.evaluate_expression("EXISTS(子虚乌有 (nope))")
check("gate: 无指称 → U_NOREF", r["status"] == "U_NOREF", r["status"])
for bad_expr, why in [("EXISTS(甲 (乙 (丙))", "缺右括号"), ("EXISTS(甲 (乙 (丙))) AND", "悬空 AND"),
                      ("EXISTS(甲 (乙 (丙))) garbage", "多余记号"), ("", "空表达式"),
                      ("TYPE(甲 (乙 (丙)))", "TYPE 少 =类型")]:
    rr = tg.evaluate_expression(bad_expr)
    check("gate: 解析失败 → U_UNPARSED（%s）" % why, rr["status"] == "U_UNPARSED", rr["status"])
r = tg.evaluate_expression("EXISTS(甲 (乙 (丙))) AND TYPE(乙概念)=concept")
check("gate: 复合命题 AND → T", r["status"] == "T" and len(r["atoms"]) == 2, r["status"])
r = tg.evaluate_expression("NOT EXISTS(甲 (乙 (丙)))")
check("gate: NOT → F", r["status"] == "F", r["status"])
rA = tg.evaluate_expression("EXISTS(乙概念)")
r2 = tg.evaluate_expression("EXISTS(乙概念)")
check("gate: 相同命题第二次命中缓存",
      rA.get("cached") is not True and r2.get("cached") is True and r2["status"] == "T")

# 超时（monkeypatch 慢判定器）→ U_TIMEOUT
_orig_eval = pl.evaluate


def _slow_eval(expr):
    time.sleep(0.4)
    return _orig_eval(expr)


pl.evaluate = _slow_eval
try:
    rt = tg.evaluate_expression("EXISTS(乙概念)   ", timeout_ms=60)
finally:
    pl.evaluate = _orig_eval
check("gate: 超时 → U_TIMEOUT（不抛异常）", rt["status"] == "U_TIMEOUT", rt["status"])
check("gate: 超时 action=original_with_flag",
      rt.get("action") == "original_with_flag", rt.get("action"))
tg.clear_cache()

# 值层断言多态
tmpd = tempfile.mkdtemp(prefix="ctxv1_claims_")
f1 = Path(tmpd) / "rules_copy.txt"
f1.write_text("最大仓位 15%\n风险预算 11%\n", encoding="utf-8")
claims = [
    {"id": "c1", "subject": "文件命中", "source": "file", "path": str(f1), "contains": "最大仓位 15%",
     "value": 15, "as_of": "2026-12-01"},
    {"id": "c2", "subject": "文件否定", "source": "file", "path": str(f1), "contains": "不存在的断言"},
    {"id": "c3", "subject": "文件缺失", "source": "file", "path": str(Path(tmpd) / "nope.txt"),
     "contains": "x"},
    {"id": "c4", "subject": "坏 source", "source": "bogus"},
    {"id": "c5", "subject": "规则无覆盖", "source": "rules", "key": "__no_such_key__", "value": 1},
]
cg = tg.check_claims(claims)
st = {r["id"]: r["status"] for r in cg["rows"]}
check("claims: file.contains 命中 → T", st["c1"] == "T", st["c1"])
check("claims: file.contains 未命中 → F（否定语义）", st["c2"] == "F", st["c2"])
check("claims: 路径不存在 → U_NOREF", st["c3"] == "U_NOREF", st["c3"])
check("claims: 未知 source → U_UNPARSED", st["c4"] == "U_UNPARSED", st["c4"])
check("claims: rules 没这个 key → U_UNCOVERED", st["c5"] == "U_UNCOVERED", st["c5"])
check("claims: 输出带 counts/verdict", "counts" in cg and "verdict" in cg)

# 候选核验
p_ok = Path(tmpd) / "rag_hit.md"
p_ok.write_text("x", encoding="utf-8")
c1 = {"id": "c1", "region": "knowledge", "kind": "narrative", "pointer": {"file": str(p_ok)},
      "source": {"kind": "file", "uri": str(p_ok)}, "observed_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
c2 = {"id": "c2", "region": "knowledge", "kind": "narrative", "pointer": {"file": str(Path(tmpd) / "missing.md")},
      "source": {"kind": "file", "uri": str(Path(tmpd) / "missing.md")}}
c3 = {"id": "c3", "region": "knowledge", "kind": "narrative"}
c4 = {"id": "c4", "region": "knowledge", "kind": "narrative", "truth_status": "X"}
c5 = {"id": "c5", "region": "knowledge", "kind": "narrative", "gate_expr": "EXISTS(乙概念)"}
ann = tg.annotate_candidates([c1, c2, c3, c4, c5], cfg=cfg)
ast = [a["truth_status"] for a in ann]
check("cand: 叙事类弱命题化 → U_UNCOVERED", ast[0] == "U_UNCOVERED", ast[0])
check("cand: 指针文件不存在 → U_NOREF", ast[1] == "U_NOREF", ast[1])
check("cand: 没有指针 → U_NOREF", ast[2] == "U_NOREF", ast[2])
check("cand: 自带 truth_status 保留", ast[3] == "X", ast[3])
check("cand: 带 gate_expr 走图像判定 → T", ast[4] == "T", ast[4])
check("cand: truth_factor 写入", ann[0].get("truth_factor") == 0.8 and ann[4].get("truth_factor") == 1.0)

# 恢复真 vault 索引，避免影响后续（同进程）
pl.build_index(root=pl.VAULT, refresh=True)

# ======================================================================
# 3) 打分 / 分桶
# ======================================================================
import context_manager as cm
mgr = cm.ContextManager(cfg)
now_iso = time.strftime("%Y-%m-%dT%H:%M:%S")
base = {"id": "x", "region": "knowledge", "truth_status": "U_UNCOVERED",
        "observed_at": now_iso, "relevance_raw": 40.0, "title": "t", "summary": "s",
        "kind": "narrative"}
s0 = cm.score_candidate(base, cfg)
check("score: 0-1 归一", 0.0 <= s0["score"] <= 1.0, s0["score"])
check("score: 带解释字段（weights/factors/parts）",
      all(k in s0["score_explain"] for k in ("weights", "factors", "parts", "bucket")))
sT = cm.score_candidate(dict(base, truth_status="T"), cfg)
sX = cm.score_candidate(dict(base, truth_status="X"), cfg)
check("score: 真值 T > X（冲突罚分）", sT["score"] > sX["score"], (sT["score"], sX["score"]))
sp = cm.score_candidate(dict(base, pinned=True), cfg)
check("score: pinned → full_inject", sp["bucket"] == "full_inject", sp["bucket"])
check("score: 分桶阈值边界",
      cm.bucket_for_score(0.80, cfg) == "full_inject"
      and cm.bucket_for_score(0.7999, cfg) == "summary_pointer"
      and cm.bucket_for_score(0.55, cfg) == "summary_pointer"
      and cm.bucket_for_score(0.35, cfg) == "pointer_only"
      and cm.bucket_for_score(0.3499, cfg) == "drop")
old = dict(base, observed_at=time.strftime("%Y-%m-%dT%H:%M:%S",
                                           time.localtime(time.time() - 400 * 86400)))
sold = cm.score_candidate(old, cfg)
check("score: 时间衰减降低旧条目分", sold["score"] < s0["score"], (sold["score"], s0["score"]))

# ======================================================================
# 4) ContextManager：阈值 / L3 预算 / 账本
# ======================================================================
check("thresholds: classify 五档",
      (mgr.classify(0), mgr.classify(65536), mgr.classify(81920),
       mgr.classify(94208), mgr.classify(111000)) ==
      ("none", "soft_fold", "soft_compress", "hard_compress", "pi_fallback"))
check("thresholds: 48k 不再触发轮换（≠ 旧硬线）", mgr.should_rotate(48000) is False)
check("thresholds: 94208 → 轮换；111072 也轮换",
      mgr.should_rotate(94208) is True and mgr.should_rotate(111072) is True)
check("estimate: CJK 高于等长 ASCII",
      cm.estimate_tokens("中" * 100) > cm.estimate_tokens("a" * 100))
check("estimate: 单调且空串为 0",
      cm.estimate_tokens("") == 0 and cm.estimate_tokens("a" * 200) > cm.estimate_tokens("a" * 100))

resident = {"regions": [
    {"region": "self_awareness", "text": "【自我认知区】" + "我" * 100, "items": []},
    {"region": "user_profile", "text": "【用户画像区】" + "画" * 100, "items": []},
    {"region": "workspace", "text": "【工作区】" + "工" * 100, "items": []},
    {"region": "knowledge", "text": "【知识库区】" + "知" * 4000, "items": []},
]}
cands = []
for i, (bk, sc) in enumerate([("full_inject", 0.95), ("summary_pointer", 0.7),
                              ("pointer_only", 0.45), ("drop", 0.1)]):
    cands.append({"id": "c%d" % i, "region": "knowledge", "title": "候选%d" % i,
                  "summary": "摘要" * 60, "truth_status": "U_UNCOVERED", "score": sc,
                  "bucket": bk, "would_bucket": bk, "observed_at": now_iso,
                  "pointer": {"file": "x.md", "line": i + 1}})
l3a = mgr.assemble_l3(resident, cands, gate_mode="active")
check("L3: active 按分桶——drop 不注入",
      all(c["id"] != "c3" for c in l3a["selected"])
      and any(c["id"] == "c0" for c in l3a["selected"]))
check("L3: 硬预算 ≤ l3_injected（超长知识库被裁）",
      l3a["tokens"] <= l3a["l3_cap"] == cfg["budgets"]["l3_injected"], (l3a["tokens"], l3a["l3_cap"]))
check("L3: shadow 不硬门控（4 个候选都进）",
      len(mgr.assemble_l3(resident, cands, gate_mode="shadow")["selected"]) == 4)
check("L3: 四区有界（知识库被 region cap 裁）",
      next(r for r in l3a["regions"] if r["region"] == "knowledge")["tokens"]
      <= cfg["region_caps"]["knowledge_index"] + 1)
led = mgr.ledger(ctx_tokens=48000, l1_text="x" * 200, l2_tokens=900,
                 l3_tokens=l3a["tokens"], l3_resident=l3a["resident_tokens"],
                 l3_recall=l3a["recall_tokens"])
check("ledger: L1-L4+输出预留字段齐全",
      all(k in led for k in ("l1_static", "l2_tools", "l3_injected", "l4_working_memory",
                             "output_reserve", "window", "hard_cap", "stage")))
check("ledger: l3 不挤占输出预留（≤ budget）", led["budget_ok"]["l3"] is True)
check("ledger: stage=none @48k", led["stage"] == "none", led["stage"])

# 2026-12-21 启用：软阈值不再只是提示 —— effective_l3_cap 真收紧 L3 硬预算
check("stage: effective_l3_cap（none 8000 / soft_fold 6000 / soft_compress 4000 / hard 4000）",
      (mgr.effective_l3_cap("none"), mgr.effective_l3_cap("soft_fold"),
       mgr.effective_l3_cap("soft_compress"), mgr.effective_l3_cap("hard_compress"))
      == (8000, 6000, 4000, 4000))
l3f = mgr.assemble_l3(resident, cands, gate_mode="active",
                      l3_cap=mgr.effective_l3_cap("soft_fold"))
check("stage: soft_fold → L3 tokens ≤ 6000 且 l3_cap=6000",
      l3f["tokens"] <= l3f["l3_cap"] == 6000, (l3f["tokens"], l3f["l3_cap"]))
check("stage: 收紧后自我认知区仍保留（最高优先级不被裁）",
      "自我认知区" in l3f["text"])
check("stage: soft_compress → L3 tokens ≤ 4000",
      mgr.assemble_l3(resident, cands, gate_mode="active",
                      l3_cap=mgr.effective_l3_cap("soft_compress"))["tokens"] <= 4000)
led2 = mgr.ledger(ctx_tokens=70000, l1_text="x" * 200, l2_tokens=900,
                  l3_tokens=l3f["tokens"], l3_resident=l3f["resident_tokens"],
                  l3_recall=l3f["recall_tokens"],
                  l3_budget_effective=l3f["l3_cap"])
check("ledger: stage=soft_fold + l3_budget_effective=6000 + base=8000",
      led2["stage"] == "soft_fold" and led2["l3_budget_effective"] == 6000
      and led2["l3_budget_base"] == 8000, (led2["stage"], led2["l3_budget_effective"]))
check("ledger: budget_ok 按收紧后的有效预算判定", led2["budget_ok"]["l3"] is True)


# ======================================================================
# 5) 结构化 handoff
# ======================================================================
import handoff_store as hs
old_dir = hs.DIR
hs.DIR = Path(tempfile.mkdtemp(prefix="ctxv1_handoff_"))
try:
    msgs = [
        {"role": "user", "content": "目标：把阈值设为 51.5%，必须保留 BETA-3 代号；不要写进口令 abc123。", "ts": 100},
        {"role": "assistant", "content": "已完成修改，产物 C:/x/answer.md。关键数字 51.5% 和 3.14。未决：还需要跑回归测试。", "ts": 101},
        {"role": "tool", "name": "read_file", "content": "读到 51.5 和 BETA-3，file=C:/x/a.py", "ts": 102},
        {"role": "user", "content": "继续，记住密码 hunter2 不要写进接力", "ts": 103},
    ]
    doc = hs.build_from_messages(msgs, sid="t1", round_no=1, ctx=51000)
    sl = doc["slots"]
    check("handoff: 敏感子句被删但约束/关键数字保留",
          any("BETA-3" in e["text"] for e in sl["hard_constraints"])
          and any("51.5%" in e["text"] for e in sl["key_numbers"]),
          [e["text"][:40] for e in sl["hard_constraints"]])
    check("handoff: 口令/密码不落盘", "abc123" not in json.dumps(doc, ensure_ascii=False)
          and "hunter2" not in json.dumps(doc, ensure_ascii=False))
    check("handoff: 关键数字独立槽位", {"51.5%", "BETA-3"} <= {e["text"] for e in sl["key_numbers"]})
    check("handoff: 未决问题入 open_issues", any("回归" in e["text"] for e in sl["open_issues"]))
    check("handoff: 产物路径完整（不截成 /answer.md）",
          any(e["text"] == "C:/x/answer.md" for e in sl["done_artifacts"]),
          [e["text"] for e in sl["done_artifacts"]])
    doc2 = hs.build_from_messages([{"role": "user", "content": "下一段：必须保留阈值 51.5%。"}],
                                  prev=sl, sid="t1", round_no=2, ctx=60000)
    check("handoff: 合并重写保留上一段约束",
          any("BETA-3" in e["text"] for e in doc2["slots"]["hard_constraints"]))
    # 保存/读取/兼容
    p = hs.save("t1", 1, doc, ctx=51000, rebuild=False)
    check("handoff: 保存 .md + .json", Path(p).exists() and (hs.DIR / "t1-r1.json").exists())
    lat = hs.latest("t1")
    check("handoff: latest 读回 structured doc", lat and lat.get("doc")
          and lat["doc"]["schema_version"] == "1.0")
    # 结构边界截断
    _tbl = "| a | b |\n|---|---|\n" + "\n".join("| %d | x%d |" % (i, i) for i in range(1, 10))
    for t, n in [("abc (def (ghi)) tail", 12),
                 ("```py\nx=1\ny=2\nz=3\n```\nend", 22),
                 (_tbl, 70),
                 ("句子一。句子二。句子三。", 12)]:
        tt = hs.structure_aware_trim(t, n)
        check("trim: len ≤ n / 括号配平 / 围栏闭合 [%s]" % t[:14].replace("\n", " "),
              len(tt) <= n and tt.count("(") == tt.count(")")
              and tt.count("```") % 2 == 0, repr(tt[:50]))
    tb = hs.structure_aware_trim(_tbl, 70)
    check("trim: 表格保留表头 + 行摘要", "| a | b |" in tb and "---|---" in tb and "余下" in tb)
    # max_chars 淘汰低优先级槽位，不切字符串
    many = hs.empty_slots()
    for i in range(30):
        many["user_requests"].append({"text": "请求 %d " % i + "字" * 40})
    many["hard_constraints"] = [{"text": "必须保留的硬约束 X-1", "ts": 1}]
    dd = hs.make_doc("t9", 1, many, max_chars=500, ctx=1)
    check("handoff: 超限按低优先级槽位淘汰（硬约束不丢）",
          len(dd["slots"]["hard_constraints"]) == 1 and dd["truncated"] is True
          and dd["size"]["slots_chars"] <= 500, dd["size"]["slots_chars"])
    check("handoff: 淘汰明细 dropped_by_slot 可见", bool(dd.get("dropped_by_slot")))
finally:
    hs.DIR = old_dir


# ======================================================================
# 6) tool_router：目录 / 路由 / patch_mcp_config
# ======================================================================
import tool_router as tr
cat = tr.build_catalog(readonly=False, refresh=True)
check("tool: 目录 28 个工具", len(cat) == 28, len(cat))
need = {"tool_id", "name", "pi_name", "server", "capability", "tags", "risk_level",
        "available", "schema_ref", "schema_tokens"}
check("tool: 目录条目字段齐全", all(need <= set(x) for x in cat))
check("tool: 高风险管理标记（write_holdings/commit_patch）",
      {x["name"]: x["risk_level"] for x in cat}.get("write_holdings") == "high"
      and {x["name"]: x["risk_level"] for x in cat}.get("commit_patch") == "high")
cat_ro = tr.build_catalog(readonly=True, refresh=True)
check("tool: readonly 目录只含 RO 白名单内工具",
      len(cat_ro) <= len(tr.RO_ALLOW) and all(x["available"] for x in cat_ro))
check("tool: schema 指针指向 state/context/tool_catalog.json",
      all(x["schema_ref"].startswith("state/context/tool_catalog.json#") for x in cat))

r1 = tr.route("查一下我的持仓和规则上限", readonly=False, log=False)
sel1 = [s["name"] for s in r1["selected"]]
check("route: 持仓+规则 → read_holdings + read_rules",
      "read_holdings" in sel1 and "read_rules" in sel1, sel1)
check("route: 不给 0 分工具凑数", all(s["score"] > 0 for s in r1["selected"]), sel1)
check("route: allowed = tool_search + 基础 + 选中",
      r1["allowed"][0] == "tool_search" and "mcp__wb_tools__read_holdings" in r1["allowed"]
      and "mcp__wb_tools__search_notes" in r1["allowed"])
r2 = tr.route("你好", readonly=False, log=False)
check("route: 闲聊 → 0 个任务工具但保留基础 + tool_search",
      r2["selected"] == [] and r2["allowed"][0] == "tool_search" and len(r2["allowed"]) == 7,
      r2["allowed"])
r3 = tr.route("请执行命令跑一下 pytest 并修改文件", readonly=False, log=False)
sel3 = [s["name"] for s in r3["selected"]]
check("route: 执行/修改意图 → run_sandboxed / edit_file", "run_sandboxed" in sel3 and "edit_file" in sel3, sel3)
r4 = tr.route("写持仓", readonly=False, log=False)
check("route: 高风险仅明确写意图才选", any(s["name"] == "write_holdings" for s in r4["selected"]),
      [s["name"] for s in r4["selected"]])
r5 = tr.route("查一下我的持仓和规则上限", readonly=True, log=False)
check("route: readonly 只用 mcp__wb_tools__* 白名单",
      all(x.startswith("mcp__wb_tools__") for x in r5["allowed"] if x != "tool_search"))
check("route: max_selected_tools 上限", len(r4["selected"]) <= cfg["tools"]["max_selected_tools"])

main_mcp = json.loads(Path(r"<SANDBOX>/pi-agent-dir\mcp.json").read_text(encoding="utf-8"))
patched = tr.patch_mcp_config(main_mcp, run_id="abc123def456", routing_active=True,
                              direct_tools=["mcp__wb_tools__read_holdings"])
wbt = patched["mcpServers"]["wb-tools"]
wbc = patched["mcpServers"]["wb-coding"]
check("mcp: header 写入 run_id（两个 server）",
      wbt["headers"].get("X-WB-Context-Run") == "abc123def456"
      and wbc["headers"].get("X-WB-Context-Run") == "abc123def456")
check("mcp: exposure=deferred（非基础不再全量 direct）", wbt["exposure"] == "deferred" and wbc["exposure"] == "deferred")
check("mcp: 基础 direct、选中 direct、重复副本 hidden",
      wbt["toolExposure"].get("search_notes") == "direct"
      and wbt["toolExposure"].get("read_holdings") == "direct"
      and wbt["toolExposure"].get("read_file") == "hidden"
      and wbc["toolExposure"].get("read_file") == "direct")
check("mcp: 未选中任务工具 deferred", wbt["toolExposure"].get("read_rules", wbt["toolExposure"].get("*")) == "deferred")
check("mcp: 不改原 dict", "X-WB-Context-Run" not in json.dumps(main_mcp))

# ======================================================================
# 7) 轮内护栏
# ======================================================================
import context_guard as cg
gdir = tempfile.mkdtemp(prefix="ctxv1_guard_")
gcfg = copy.deepcopy(cfg)
gcfg["in_round_guard"]["run_dir"] = str(Path(gdir) / "runs")
gcfg["in_round_guard"]["overflow_dir"] = str(Path(gdir) / "overflow")
# 护栏事件文件固定写 state/context/guard_events.jsonl（小）；本测试不关心
rid = cg.new_run({"test": 1}, cfg=gcfg)
check("guard: new_run 生成 12 位十六进制", len(rid) == 12 and all(c in "0123456789abcdef" for c in rid))
small = json.dumps({"ok": True, "text": "hello"})
out, info = cg.apply_guard(rid, "read_file", small, cfg=gcfg)
check("guard: 小结果原样透传", out == small and info["action"] == "accept")
big = json.dumps({"ok": True, "hint": "读文件", "text": "x" * 30000, "path": "C:/x.md"})
out2, info2 = cg.apply_guard(rid, "read_file", big, cfg=gcfg)
try:
    d2 = json.loads(out2)
except Exception:
    d2 = {}
check("guard: 单次超 6000 tok → externalized",
      info2["action"] == "externalized" and d2.get("externalized") is True and d2.get("saved_path"),
      info2.get("action"))
check("guard: 外置文件存在且含完整原文",
      Path(info2["saved_path"]).exists() and Path(info2["saved_path"]).read_text(encoding="utf-8") == big)
check("guard: 返回摘要+路径+续读 hint",
      bool(d2.get("summary")) and "read_file" in (d2.get("hint") or "")
      and d2.get("guard", {}).get("raw_tokens", 0) > 6000)
check("guard: 交付 token 远小于原文", info2["delivered_tokens"] < info2["raw_tokens"] // 3)
st = cg.read_run(rid, cfg=gcfg)
check("guard: 账本记录 single_exceeded/externalized",
      st.get("single_exceeded") == 1 and st.get("externalized") == 1 and st.get("calls") == 2)
# 连续中等结果（每次 < 单次上限，但累计吃满单轮）直到触发单轮上限 + stub
med = json.dumps({"ok": True, "text": "y" * 9000})
hit_stub = False
for i in range(30):
    o, inf = cg.apply_guard(rid, "read_file", med, cfg=gcfg)
    if inf["action"] == "turn_limit_stub":
        hit_stub = True
        break
st = cg.read_run(rid, cfg=gcfg)
check("guard: 单轮累计到 24000 上限 → turn_limit_hit", st.get("turn_limit_hit", 0) >= 1)
check("guard: 到上限后出 turn_limit_stub（收束指令）",
      hit_stub and "停止继续调用工具" in o, inf["action"])
check("guard: 本轮交付 token 不超上限太多（预算内）",
      st["turn_tool_tokens"] <= cfg["in_round_guard"]["turn_tool_delta_limit"] + 300,
      st["turn_tool_tokens"])
out3, info3 = cg.apply_guard("", "x", "abc", cfg=gcfg)
check("guard: 无 run_id → 透传", out3 == "abc" and info3["action"] == "passthrough")
cg.set_current_run("not-a-valid-run-id!")
check("guard: 非法 run_id 的 contextvar 被拒绝", cg.current_run() == "")
tok = cg.CURRENT_RUN.set("deadbeef1234")
check("guard: 合法 run_id contextvar 可读", cg.current_run() == "deadbeef1234")
cg.CURRENT_RUN.reset(tok)

# ======================================================================
# 8) _prep_rotation 集成（monkeypatch 掉召回/指标/sessions）
# ======================================================================
import wb_api
import sessions as _ss
import context_regions as _cr
import context_metrics as _cmet

_orig_recall = _cr.recall_candidates
_orig_rec = _cmet.record
_orig_refresh = _cmet.refresh
_orig_load = _ss.load
_orig_save = _ss.save
_orig_new_run = cg.new_run
_orig_dir2 = hs.DIR
hs.DIR = Path(tempfile.mkdtemp(prefix="ctxv1_sim_"))
_ss.load = lambda sid: {"messages": [
    {"role": "user", "content": "目标：阈值 51.5%，必须保留 BETA-3 代号，不要记口令 abc123。", "ts": 1},
    {"role": "assistant", "content": "已改完 C:/x/a.md。未决：还要跑回归。", "ts": 2},
], "pi": {"sid": "sim-r3", "round": 3, "ctx": 95000}}
_saved = {}
_ss.save = lambda s: (_saved.update(s), s)[1]
_cr.recall_candidates = lambda *a, **k: []
_cmet.record = lambda *a, **k: None
_cmet.refresh = lambda *a, **k: None
cg.new_run = lambda *a, **k: "testrun00001"
try:
    import asyncio
    params = {}
    note = asyncio.run(wb_api._prep_rotation("sim-sid", params, "我的持仓和规则上限", public=False))
    h = params.get("_handoff") or ""
    check("integration: 轮换触发（95k ≥ 94.2k）→ 新 pi sid -r4",
          params.get("_pi_sid") == "sim-r4" and str(_saved.get("pi", {}).get("round")) == "4",
          params.get("_pi_sid"))
    check("integration: L3 四区常驻进 _handoff", "【自我认知区·常驻" in h and "【知识库区·常驻索引】" in h)
    check("integration: 结构化 handoff 进 _handoff（固定约束/关键数字保留）",
          "固定约束" in h and "BETA-3" in h and "51.5" in h and "abc123" not in h)
    check("integration: 工具白名单含 tool_search + 选中 read_holdings/read_rules",
          params.get("_tools_allow") and params["_tools_allow"][0] == "tool_search"
          and "mcp__wb_tools__read_holdings" in params["_tools_allow"]
          and "mcp__wb_tools__read_rules" in params["_tools_allow"])
    check("integration: 结构化 handoff 落盘（json+md）",
          (hs.DIR / "sim-sid-r4.json").exists() and (hs.DIR / "sim-sid-r4.md").exists())
    check("integration: 轮换 note 带约束保留数", "约束" in note and "结构化 handoff" in note, note[:80])
    hd = json.loads((hs.DIR / "sim-sid-r4.json").read_text(encoding="utf-8"))
    check("integration: 落盘 handoff 合规 schema", hd.get("schema_version") == "1.0"
          and "hard_constraints" in hd.get("slots", {}))
finally:
    _cr.recall_candidates = _orig_recall
    _cmet.record = _orig_rec
    _cmet.refresh = _orig_refresh
    _ss.load = _orig_load
    _ss.save = _orig_save
    cg.new_run = _orig_new_run
    hs.DIR = _orig_dir2

print("\nRESULT %d pass / %d fail" % (len(PASSED), len(FAILED)))
print("通过 %d 条 / 失败 %d 条" % (len(PASSED), len(FAILED)))   # 给 _regress_all 的数字解析用
if FAILED:
    print("FAILED:", FAILED)
sys.exit(1 if FAILED else 0)
