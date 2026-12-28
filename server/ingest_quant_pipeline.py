# -*- coding: utf-8 -*-
"""桥：把本机现成的量化产物（<INVESTMENT_OS>\\contracts\\*.json）灌进时间线向量库。

## 为什么只需要一道桥
本机量化轮子**已经齐全且每天在跑**（Windows 计划任务 \\DSH\\*）：
  pipeline(30min) / factors(08:30) / digest(09:00) / brief(16:05) / weekly-check(周日)
产物固定写在 `<INVESTMENT_OS>\\contracts\\*.json`，每个文件自带
`producer / asOf / boundary`（口径与纪律声明）。
缺的只是「读这些 JSON → 写进 timeline 库」这一步 —— 本文件就是这一步。

## 三条设计约束
1. **只搬数值与口径，不搬整份 JSON**：
   board.json 有 472KB，整份塞进向量库既没意义又污染检索。
   每个文件只取「结论级字段」，拼成一句人话 + 关键数字。
2. **保留 asOf（数据时间）**：timeline 的 ts 用文件里的 asOf / generatedAt，
   不用"现在" —— 否则问「最近」时会把 3 天前的数当今天的。
3. **保留 boundary 到 meta**：模型引用时能带上「只描述行情，不给买卖建议」这类边界，
   减少它越界给建议的概率。

用法：
    python ingest_quant_pipeline.py            # 增量灌（重复自动跳过）
    python ingest_quant_pipeline.py --stats
"""
import argparse
import json
import time
from collections import Counter
from pathlib import Path

import vector_store

CONTRACTS = Path(r"<PROJECTS>/investment-os/contracts")
AUDIT_BRIEF = Path(r"<PROJECTS>/investment-os/_audit/brief")
REPORTS = Path.home() / ".dsh" / "reports"


# 跳过报告：[(来源文件, 字段)]。任何 ts 解析不出 / 关键数值非法的记录都不入库，
# 但必须留痕 —— 绝不许 None 流到 vector_store（那里会把 None 变成 time.time()，
# 把 3 天前的数冒充成今天的）。
SKIP_REPORT = []


def _skip(source, field):
    SKIP_REPORT.append((source, field))


def _pick_ts(source, *candidates):
    """按候选顺序取第一个能解析的 ts。candidates = [(值, 字段名), ...]。
    全部解析失败 → 返回 None（调用方必须据此跳过该条）并记入 SKIP_REPORT。
    注意：判断一律用 is None —— ts=0 是合法 falsy，不许用 or 串。
    """
    for v, f in candidates:
        ts = _ts_from(v)
        if ts is not None:
            return ts
    _skip(source, candidates[0][1])
    return None


def _num(v):
    """数值字段安全转换：None / "" / 非数字 一律返回 None（不许静默补 0）。"""
    if v is None:
        return None
    try:
        return float(str(v).strip())
    except Exception:
        return None


def _load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


def _ts_from(s, default=None):
    """把 '2026-12-03 23:36:01' / '2026-12-03' / ISO 转成 unix 秒。"""
    if not s:
        return default
    t = str(s).strip().replace("T", " ").replace("+08:00", "")
    for fmt, ln in (("%Y-%m-%d %H:%M:%S", 19), ("%Y-%m-%d %H:%M", 16),
                    ("%Y-%m-%d", 10)):
        try:
            return int(time.mktime(time.strptime(t[:ln], fmt)))
        except Exception:
            continue
    return default


# ---------------------------------------------------------------- 每个文件的提取规则

def from_market_vibe():
    d = _load(CONTRACTS / "market-vibe.json")
    if not d:
        return []
    ov = d.get("overall") or {}
    idx = d.get("indices") or []
    parts = []
    for x in idx[:6]:
        if not isinstance(x, dict):
            continue
        # ★ 真实字段名是 chgPct / dd60Pct / ret5Pct（不是 changePct/drawdownPct）。
        #   第一版按猜的字段名取，结果只剩指数名、涨跌幅全丢（信息损失）。
        nm = x.get("name") or x.get("code")
        seg = str(nm)
        chg = x.get("chgPct")
        dd = x.get("dd60Pct")
        if chg is not None:
            seg += " %+.2f%%" % float(chg)
        if dd is not None:
            seg += "(60日回撤 %.1f%%)" % float(dd)
        if x.get("state"):
            seg += "[%s]" % x["state"]
        parts.append(seg)
    hint = ov.get("hint") or ""
    text = "行情汇总：%s。上涨 %s / 下跌 %s。%s。%s" % (
        ov.get("state") or "未知", ov.get("upCount"), ov.get("downCount"),
        "；".join(parts), hint)
    ts = _pick_ts("market-vibe", (d.get("generatedAt"), "generatedAt"),
                  (d.get("asOf"), "asOf"))
    if ts is None:
        # _pick_ts 已记入 SKIP_REPORT；这里直接放弃整条，避免 run() 的兜底
        # 再记一次造成跳过数翻倍。
        return []
    return [{"text": text.strip("。") + "。", "title": "行情 %s" % (d.get("asOf") or ""),
             "source": d.get("producer") or "market-vibe",
             "ts": ts,
             "meta": {"asOf": d.get("asOf"), "caliber": d.get("caliber"),
                      "boundary": d.get("boundary"),
                      "deepDrawdown": ov.get("deepDrawdown"),
                      "schema": d.get("schema")}}]


def from_factors_live():
    d = _load(CONTRACTS / "factors-live.json")
    if not d:
        return []
    sm = d.get("summary") or {}
    one = sm.get("one_line")
    if not one:
        return []
    touched = sm.get("threshold_touched") or []
    text = "三因子：%s。%s" % (
        one, ("触阈：%s" % "、".join(str(x) for x in touched)) if touched else "未触阈")
    ts = _pick_ts("factors-live", (d.get("generatedAt"), "generatedAt"))
    if ts is None:
        return []
    return [{"text": text, "title": "三因子 %s" % (d.get("generatedAt") or ""),
             "source": d.get("producer") or "factor-ingress",
             "ts": ts,
             "meta": {"dataAsOf": d.get("dataAsOf"),
                      "consumer": d.get("consumer"),
                      "touched": touched}}]


def from_position_history(limit=10):
    d = _load(CONTRACTS / "position-history.json")
    if not d:
        return []
    items = (d.get("items") or [])[-limit:]
    out = []
    for it in items:
        if not isinstance(it, dict):
            continue
        cur = _num(it.get("currentPct"))
        hard = it.get("hardMaxPct")
        auth = it.get("authorityPct")
        if cur is None:
            # 仓位口径是给用户看的钱：currentPct 缺失/非法绝不许补 0
            # （"当前 0.00%" 会被当真实仓位读走），整条跳过并留痕。
            _skip("position-history", "currentPct")
            continue
        ts = _pick_ts("position-history", (it.get("date"), "date"))
        if ts is None:
            continue
        hard = _num(hard)
        auth = _num(auth)
        # hard/auth 是边界辅助字段，缺失不致命 → 文本印「未给」，不整条丢。
        hard_txt = ("%.2f%%" % hard) if hard is not None else "未给"
        auth_txt = ("%.2f%%" % auth) if auth is not None else "未给"
        text = ("仓位历史 %s：当前 %.2f%%，硬顶 %s，权威口径 %s。来源 %s"
                % (it.get("date"), cur, hard_txt, auth_txt,
                   it.get("source") or ""))
        if hard is not None:
            gap = hard - cur
            text += "；距硬顶还有 %.2f 个点" % gap
        out.append({"text": text, "title": "仓位 %s" % it.get("date"),
                    "source": "position-history.json",
                    "ts": ts,
                    "meta": {"currentPct": cur, "hardMaxPct": hard,
                             "authorityPct": auth, "dataAsOf": it.get("dataAsOf")}})
    return out


def from_patrol():
    d = _load(CONTRACTS / "patrol.json")
    if not d:
        return []
    tasks = d.get("tasks") or []
    bad = [t for t in tasks if isinstance(t, dict) and t.get("verdict") != "ok"]
    detail = "；".join("%s=%s" % (t.get("name"), t.get("verdict")) for t in tasks[:6])
    text = "巡检 %s：整体 %s。%s" % (d.get("checkedAt"), d.get("overall"), detail)
    ts = _pick_ts("patrol", (d.get("checkedAt"), "checkedAt"))
    if ts is None:
        return []
    return [{"text": text, "title": "巡检 %s" % (d.get("checkedAt") or ""),
             "source": "patrol.json", "ts": ts,
             "meta": {"overall": d.get("overall"),
                      "failed": [t.get("name") for t in bad]}}]


def from_holdings_integrity():
    d = _load(CONTRACTS / "holdings-integrity.json")
    if not d:
        return []
    issues = d.get("issues") or []
    text = ("持仓完整性：status=%s，可以给建议=%s。%s"
            % (d.get("status"), d.get("canRecommend"),
               ("问题：" + "；".join(str(i)[:120] for i in issues[:3])) if issues else "无问题"))
    ts = _pick_ts("holdings-integrity", (d.get("checkedAt"), "checkedAt"))
    if ts is None:
        return []
    return [{"text": text, "title": "持仓完整性 %s" % (d.get("status") or ""),
             "source": "holdings-integrity.json",
             "ts": ts,
             "meta": {"status": d.get("status"),
                      "canRecommend": d.get("canRecommend"),
                      "policy": d.get("policy")}}]


def from_board():
    """决策看板：只取结论级字段（文件 472KB，绝不整份入库）。"""
    d = _load(CONTRACTS / "board.json")
    if not d:
        return []
    out = []
    verdict = d.get("verdict")
    if isinstance(verdict, dict):
        txt = "决策看板结论：%s" % json.dumps(
            {k: v for k, v in verdict.items() if k in
             ("state", "action", "reason", "summary", "level", "decision")},
            ensure_ascii=False)[:400]
    else:
        txt = "决策看板结论：%s" % str(verdict)[:300]
    ts = _pick_ts("board", (d.get("generatedAt"), "generatedAt"))
    if ts is None:
        return []
    out.append({"text": txt, "title": "决策看板 %s" % (d.get("generatedAt") or ""),
                "source": "board.json", "ts": ts,
                "meta": {"schema": d.get("schema"), "generatedBy": d.get("generatedBy"),
                         "freshness": d.get("_freshness"),
                         "missing": d.get("_missing")}})
    today = d.get("today")
    if today:
        out.append({"text": "今日要点：%s" % json.dumps(today, ensure_ascii=False)[:500],
                    "title": "今日要点 %s" % (d.get("generatedAt") or ""),
                    "source": "board.json#today", "ts": ts,
                    "meta": {}})
    return out


def from_brief():
    """每日简报 markdown（_audit/brief/YYYY-MM-DD.md），取前若干段。"""
    if not AUDIT_BRIEF.exists():
        return []
    out = []
    files = sorted(AUDIT_BRIEF.glob("*.md"))[-3:]
    for p in files:
        try:
            raw = p.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        day = p.stem
        # 只取「结论 / 判定 / 待办」类小节，跳过超长表格
        buf, keep = [], []
        for line in raw.splitlines():
            if line.startswith("## "):
                if buf:
                    keep.append("\n".join(buf))
                buf = [line]
            elif len(line) < 400:
                buf.append(line)
        if buf:
            keep.append("\n".join(buf))
        for seg in keep[:6]:
            seg = seg.strip()
            if len(seg) < 40:
                continue
            ts = _pick_ts("brief", (day, "date"))
            if ts is None:
                continue
            out.append({"text": seg[:900], "title": "简报 %s" % day,
                        "source": "brief/%s.md" % day,
                        "ts": ts, "meta": {"file": str(p)}})
    return out


BUILDERS = [
    ("market_vibe", from_market_vibe),
    ("factors_live", from_factors_live),
    ("position_history", from_position_history),
    ("patrol", from_patrol),
    ("holdings_integrity", from_holdings_integrity),
    ("board", from_board),
    ("brief", from_brief),
]


def run():
    total_added = total_skip = 0
    report = {}
    for name, fn in BUILDERS:
        try:
            items = fn()
        except Exception as e:
            report[name] = {"error": str(e)[:120]}
            continue
        # 双保险：ts 为 None 的记录绝不进 vector_store（那里 None → time.time()，
        # 会把旧数据冒充成今天）。builder 已按字段留痕，这里兜底计数。
        good = []
        for it in items:
            if it.get("ts") is None:
                _skip(it.get("source") or name, "ts")
                continue
            good.append(it)
        dropped = len(items) - len(good)
        a, s = vector_store.add_many("quant", good)
        report[name] = {"items": len(good), "added": a, "skipped": s,
                        "dropped_no_ts": dropped}
        total_added += a
        total_skip += s
    return total_added, total_skip, report


def _skip_summary():
    """把 SKIP_REPORT 按 来源.字段 汇总成一行，例如：
    跳过 4 条：market-vibe.generatedAt 3 条、board.generatedAt 1 条"""
    if not SKIP_REPORT:
        return ""
    c = Counter(SKIP_REPORT)
    parts = ["%s.%s %d 条" % (s, f, n) for (s, f), n in c.most_common()]
    return "跳过 %d 条：%s" % (len(SKIP_REPORT), "、".join(parts))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stats", action="store_true")
    a = ap.parse_args()
    if a.stats:
        print(json.dumps(vector_store.stats(), ensure_ascii=False, indent=2))
        return
    added, skip, rep = run()
    print("灌入完成：新增 %d / 跳过(重复) %d" % (added, skip))
    line = _skip_summary()
    if line:
        print(line)
    for k, v in rep.items():
        print("  %-20s %s" % (k, json.dumps(v, ensure_ascii=False)))
    st = vector_store.stats()
    print("库现状：total=%s by_kind=%s"
          % (st["total"], {k: v["count"] for k, v in st["by_kind"].items()}))


if __name__ == "__main__":
    main()
