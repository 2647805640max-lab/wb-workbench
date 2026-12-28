# -*- coding: utf-8 -*-
"""规则候选生成器：**只产出候选，绝不自动生效**。

用户 2026-12-03 的选择：「只生成候选，我人工审核后才生效」。

设计上的三条硬约束（都是为了防止"模型改交易规则"这类事故）：
  1. **候选与生效隔离**：候选只写 `state/rules-candidates/*.json`，
     `rules.json`（理财守望运行时的真值）**只能由 `approve` 显式写入**，且写前备份。
  2. **结构化 + 白名单校验**：模型/模板产出的规则必须能被解析成
     `{id, when:{metric, op, value, days?}, then:{action, note}}`，
     metric/op/action 全部走白名单；解析不了或字段不合法 → 直接丢弃并说明原因。
     宁可不产出，也不产出"看起来像规则但没人能执行"的东西。
  3. **每个候选必须带证据**：`evidence` 里放触发它的真实数据（哪天的数、多少），
     没有证据的候选不落盘 —— 否则就是模型凭空想象。

两种生成模式：
  · `--deterministic`（默认）：从时间线流水里直接算，不需要模型 → 快、可复现
  · `--llm`：让本地模型补候选（会和 agent 抢单槽 llama-server，慢，且必须过白名单校验）

用法：
    python rule_candidates.py propose                 # 确定性规则
    python rule_candidates.py propose --llm           # 让模型再补几条
    python rule_candidates.py list
    python rule_candidates.py approve <id>            # 写进 rules.json（备份后）
    python rule_candidates.py reject <id>
"""
import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path

import vector_store

CAND_DIR = Path(r"<WB_ROOT>\state\rules-candidates")
RULES_FILE = Path.home() / ".dsh" / "finwatch" / "rules.json"

# ---------------- 白名单：只允许这些字段，别的一律拒绝 ----------------
ALLOWED_METRICS = {
    "drawdownPct": "回撤百分比",
    "positionPct": "仓位百分比",
    "goldPct": "黄金占比百分比",
    "indexDrawdownPct": "大盘回撤百分比",
    "dailyChangePct": "单日涨跌幅",
    "volumeRatio": "成交量相对均值比",
    "platformPct": "单平台占比",
}
ALLOWED_OPS = {"gt": "大于", "lt": "小于", "gte": "大于等于", "lte": "小于等于"}
ALLOWED_ACTIONS = {
    "alert": "仅提醒（不改变任何仓位）",
    "suggest_reduce": "建议减仓（需人确认）",
    "suggest_add": "建议加仓（需人确认）",
    "review": "要求人工复核",
}
# rules.json 里实际存在的键（approve 时只能改这些，防止把不相干的键写坏）
WRITABLE_RULE_KEYS = {
    "noTradeBandPct", "targetPositionPct", "maxPositionPct", "maxDrawdownPct",
    "riskBudgetYearPct", "liquidityAlertPct", "indexDailyDropPct",
    "indexDrawdownPct", "indexLookbackDays", "reAlertHours",
    "goldAlertPct", "goldMaxPct",
}


def _ensure():
    CAND_DIR.mkdir(parents=True, exist_ok=True)


def _load_all():
    _ensure()
    out = []
    for p in sorted(CAND_DIR.glob("*.json")):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            continue
    return out


def validate(rule):
    """白名单校验。返回 (ok, 原因)。不合法就别落盘。"""
    if not isinstance(rule, dict):
        return False, "不是对象"
    w = rule.get("when") or {}
    t = rule.get("then") or {}
    if w.get("metric") not in ALLOWED_METRICS:
        return False, "metric 不在白名单：%r" % w.get("metric")
    if w.get("op") not in ALLOWED_OPS:
        return False, "op 不在白名单：%r" % w.get("op")
    try:
        float(w.get("value"))
    except Exception:
        return False, "value 不是数字"
    if t.get("action") not in ALLOWED_ACTIONS:
        return False, "action 不在白名单：%r" % t.get("action")
    if not (rule.get("evidence") or []):
        return False, "没有证据（evidence 为空）"
    if not str(rule.get("note") or "").strip():
        return False, "没有说明（note 为空）"
    return True, ""


def save(rule):
    ok, why = validate(rule)
    if not ok:
        return None, why
    _ensure()
    # ★ id 必须唯一：只用秒级时间戳会让同一秒内的多条候选撞号，
    #   后写的覆盖先写的 = 静默丢数据（2026-12-03 实测踩到）。
    h = hashlib.sha1((str(rule.get("title")) + json.dumps(
        rule.get("when") or {}, ensure_ascii=False)).encode("utf-8")).hexdigest()[:8]
    rid = rule.get("id") or ("rc_%s_%s" % (time.strftime("%Y%m%d%H%M%S"), h))
    rule = dict(rule)
    rule["id"] = rid
    rule.setdefault("status", "pending")
    rule.setdefault("created", time.strftime("%Y-%m-%d %H:%M:%S"))
    rule["validate"] = "passed"
    p = CAND_DIR / ("%s.json" % rid)
    p.write_text(json.dumps(rule, ensure_ascii=False, indent=2), encoding="utf-8")
    return rid, ""


# ---------------------------------------------------------------- 确定性候选

def propose_deterministic(days=30):
    """从真实流水里算候选。不需要模型，可复现。

    只做「数据支持得住」的候选；每条都带真实数字作为 evidence。
    """
    out = []
    hits = vector_store.search("持仓 快照 合计 仓位", k=20, kinds=["holdings"],
                               since_days=days)
    # 1) 最新快照与上一份的差异（同一平台）
    by_plat = {}
    for h in hits:
        plat = (h.get("meta") or {}).get("platform")
        if not plat:
            continue
        by_plat.setdefault(plat, []).append(h)
    for plat, rows in by_plat.items():
        rows.sort(key=lambda x: -x.get("ts", 0))
        if len(rows) < 2:
            continue
        cur, prev = rows[0], rows[1]
        cur_t = (cur.get("meta") or {}).get("total")
        prev_t = (prev.get("meta") or {}).get("total")
        if not cur_t or not prev_t:
            continue
        chg = (cur_t - prev_t) / float(prev_t) * 100.0
        if abs(chg) >= 3.0:
            out.append({
                "title": "%s 单日变化超过 3%%（实际 %+.2f%%）" % (plat, chg),
                "when": {"metric": "dailyChangePct", "op": "gt" if chg > 0 else "lt",
                         "value": round(abs(chg), 2)},
                "then": {"action": "alert",
                         "note": "变化超过 3%% 时提醒复核，避免把数据口径变化误当成买卖"},
                "evidence": [
                    {"date": cur.get("date"), "platform": plat, "total": cur_t},
                    {"date": prev.get("date"), "platform": plat, "total": prev_t},
                ],
                "note": "%s 从 %.2f 变到 %.2f（%+.2f%%），来源 holdings.json 快照序列。"
                        % (plat, prev_t, cur_t, chg),
                "source": "deterministic/dailyChange",
            })
    # 2) 黄金占比是否长期贴线
    try:
        import tools
        r = tools.t_read_rules()
        rules = r.get("rules") or {}
        gold_line = (rules.get("goldAlertPct") or {}).get("value")
        unacked = r.get("alerts") or []
        gold_alerts = [a for a in unacked
                       if "GOLD" in str(a.get("rule") or "").upper()]
        if gold_line and len(gold_alerts) >= 2:
            out.append({
                "title": "黄金反复触及提醒线（%s%%，已出现 %d 次）"
                         % (gold_line, len(gold_alerts)),
                "when": {"metric": "goldPct", "op": "gte", "value": float(gold_line)},
                "then": {"action": "review",
                         "note": "反复触线时要求人工复核阈值是否仍合适，不自动减仓"},
                "evidence": [{"alert": a.get("rule"), "msg": a.get("message")}
                             for a in gold_alerts[:3]],
                "note": "黄金作为防御资产单独监控；此处只建议复核阈值，不做减仓动作。",
                "source": "deterministic/goldRepeat",
            })
    except Exception:
        pass
    return out


# ---------------------------------------------------------------- 模型候选（可选）

LLM = "http://127.0.0.1:18102/v1/chat/completions"
LLM_MODEL = "qwen36"

PROMPT = """你是规则建议器。基于下面的**真实流水证据**，提出至多 2 条可执行的监控规则。

严格要求：
- 只输出 JSON 数组，不要任何解释文字。
- 每条格式：{"title": str, "when": {"metric": 枚举, "op": 枚举, "value": number},
  "then": {"action": 枚举, "note": str}, "evidence": [证据对象...], "note": str}
- metric 只能是：%s
- op 只能是：%s
- action 只能是：%s
- evidence 必须引用下面证据里的真实数字，不许编。
- 如果证据不足以支撑任何规则，输出 []

证据：
%s"""


def propose_llm(evidence_text, timeout=120):
    """让本地模型提候选。**结果必须过白名单**，不过就丢。"""
    import urllib.request
    body = json.dumps({
        "model": LLM_MODEL,
        "messages": [
            {"role": "system", "content": "你只输出 JSON，不要解释。"},
            {"role": "user", "content": PROMPT % (
                ",".join(ALLOWED_METRICS), ",".join(ALLOWED_OPS),
                ",".join(ALLOWED_ACTIONS), evidence_text)},
        ],
        "temperature": 0.2, "max_tokens": 900, "stream": False,
    }).encode("utf-8")
    req = urllib.request.Request(LLM, data=body,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        d = json.loads(r.read().decode("utf-8"))
    text = (d.get("choices") or [{}])[0].get("message", {}).get("content", "")
    m = text.find("[")
    n = text.rfind("]")
    if m < 0 or n <= m:
        return [], "模型没输出 JSON 数组"
    try:
        arr = json.loads(text[m:n + 1])
    except Exception as e:
        return [], "JSON 解析失败：%s" % e
    good, bad = [], []
    for x in arr:
        x = dict(x) if isinstance(x, dict) else {}
        x["source"] = "llm"
        ok, why = validate(x)
        (good if ok else bad).append((x, why))
    return good, bad


def evidence_text(days=30):
    parts = []
    for k in ("holdings", "quant", "news"):
        for h in vector_store.search("最近发生了什么", k=5, kinds=[k],
                                     since_days=days):
            parts.append("[%s][%s] %s" % (h.get("date"), h.get("kind"),
                                          (h.get("text") or "")[:220]))
    return "\n".join(parts[:12]) or "（无可用证据）"


# ---------------------------------------------------------------- 人审

def approve(rid):
    """把候选转成 rules.json 的一个键值修改。**写前备份，写后复读校验。**"""
    p = CAND_DIR / ("%s.json" % rid)
    if not p.exists():
        return False, "找不到候选 %s" % rid
    rule = json.loads(p.read_text(encoding="utf-8"))
    # 候选 → 规则键（只允许映射到白名单键；映射不上就要求人工指定）
    mapping = {
        ("goldPct", "gte"): "goldAlertPct",
        ("indexDrawdownPct", "gt"): "indexDrawdownPct",
        ("drawdownPct", "gt"): "maxDrawdownPct",
        ("positionPct", "gt"): "maxPositionPct",
    }
    key = mapping.get((rule["when"]["metric"], rule["when"]["op"]))
    if not key:
        return False, ("这条候选没有可自动映射的 rules.json 键（metric=%s op=%s）。"
                       "请人工决定是否要改，系统不猜。"
                       % (rule["when"]["metric"], rule["when"]["op"]))
    if key not in WRITABLE_RULE_KEYS:
        return False, "键 %s 不在可写白名单" % key
    if not RULES_FILE.exists():
        return False, "rules.json 不存在：%s" % RULES_FILE

    doc = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    target = doc.get("rules") if isinstance(doc.get("rules"), dict) else doc
    old = target.get(key)
    if old is not None and float(old) == float(rule["when"]["value"]):
        return False, "值没变化（%s 已经是 %s），不需要改" % (key, old)

    bak = RULES_FILE.with_suffix(".json.bak-%s" % time.strftime("%Y%m%d-%H%M%S"))
    shutil.copy2(RULES_FILE, bak)
    target[key] = rule["when"]["value"]
    if isinstance(doc.get("rules"), dict):
        doc["rules"] = target
    RULES_FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=2),
                          encoding="utf-8")
    # 复读校验：写不进去就回滚（不允许假成功）
    check = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    t2 = check.get("rules") if isinstance(check.get("rules"), dict) else check
    if float(t2.get(key) or 0) != float(rule["when"]["value"]):
        shutil.copy2(bak, RULES_FILE)
        return False, "写入后复读校验失败，已回滚（备份 %s）" % bak
    rule["status"] = "approved"
    rule["approved_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    rule["applied"] = {"key": key, "from": old, "to": rule["when"]["value"],
                       "backup": str(bak)}
    p.write_text(json.dumps(rule, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, "已写入 %s：%s → %s（备份 %s）" % (key, old, rule["when"]["value"], bak)


def reject(rid, why=""):
    p = CAND_DIR / ("%s.json" % rid)
    if not p.exists():
        return False, "找不到候选 %s" % rid
    rule = json.loads(p.read_text(encoding="utf-8"))
    rule["status"] = "rejected"
    rule["rejected_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    rule["reject_reason"] = why
    p.write_text(json.dumps(rule, ensure_ascii=False, indent=2), encoding="utf-8")
    return True, "已拒绝 %s" % rid


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("propose")
    p.add_argument("--llm", action="store_true", help="额外让本地模型提候选")
    p.add_argument("--days", type=int, default=30)
    sub.add_parser("list")
    a1 = sub.add_parser("approve")
    a1.add_argument("id")
    a2 = sub.add_parser("reject")
    a2.add_argument("id")
    a2.add_argument("--why", default="")
    a = ap.parse_args()

    if a.cmd == "propose":
        cands = propose_deterministic(days=a.days)
        print("确定性候选：%d 条" % len(cands))
        for c in cands:
            rid, why = save(c)
            print("  %s %s" % (("added " + rid) if rid else ("丢弃：" + why),
                               c.get("title", "")[:60]))
        if a.llm:
            good, bad = propose_llm(evidence_text(a.days))
            print("模型候选：合法 %d / 丢弃 %d" % (len(good), len(bad)))
            for x, why in good:
                rid, w = save(x)
                print("  %s %s" % (("added " + rid) if rid else ("丢弃：" + w),
                                   str(x.get("title"))[:60]))
            for x, why in bad:
                print("  丢弃（校验不过）：%s ← %s" % (why, str(x.get("title"))[:50]))
    elif a.cmd == "list":
        for r in _load_all():
            print("[%s] %-8s %s" % (r.get("status"), r.get("id"), r.get("title", "")[:70]))
    elif a.cmd == "approve":
        ok, msg = approve(a.id)
        print(("OK " if ok else "FAIL ") + msg)
    elif a.cmd == "reject":
        ok, msg = reject(a.id, a.why)
        print(("OK " if ok else "FAIL ") + msg)


if __name__ == "__main__":
    main()
