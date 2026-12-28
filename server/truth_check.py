# -*- coding: utf-8 -*-
"""真值核验器（确定性，不经过模型）。

为什么要有它：提示词能让模型"显得"在核验，但真值判断必须可复现。
这个脚本只做一件事 —— 拿「断言」去「事实源」现场比对，输出真值与证据。

v1.0（2026-12-21）多态真值：U 不再是一个筐，细分 9 态
    T         断言与事实源当前值一致，且源比断言新或同版
    F         断言被事实源否定（如 file.contains 找不到 / 明确否证）
    X         冲突：不一致；同一 subject 多值；不静默择一
    S         一致但源已过期（> MAX_STALE_DAYS）→ 可用须标日期
    U_NOREF   事实源/文件/路径不存在（无指称）
    U_UNPARSED 断言自身写坏（未知 source、缺 key、表达式解析失败）
    U_UNCOVERED 源里没有覆盖这条断言（如 rules.json 没有该 key）
    U_STALE   源不可读/已失效但可追溯
    U_TIMEOUT 判定超时（由 truth_gate 层包超时）

兼容：resolve() 仍返回旧的 T/S/U/X（U_* → U）；新代码用 resolve_gate()/check_all_gate()。
"""
import argparse
import io
import json
import os
import sys
import time
from pathlib import Path

WB = Path(os.environ.get("WB_PCAPI_ROOT") or r"<WB_ROOT>")
CLAIMS = WB / "state" / "truth" / "claims.jsonl"
RULES = Path(os.environ.get("WB_RULES_PATH") or os.path.expanduser(r"~\.dsh\finwatch\rules.json"))
MAX_STALE_DAYS = 120          # 事实源超过这么久没动，即便数值一致也只给 S

_GATE_STATES = ("T", "F", "X", "S", "U_NOREF", "U_UNPARSED", "U_UNCOVERED",
                "U_STALE", "U_TIMEOUT")


def legacy_status(gate):
    """多态 → 旧粗粒度。"""
    if gate in ("T", "F", "X", "S"):
        return gate
    return "U"


def load_rules():
    """运行时规则（引擎实际执行的那份）。返回 (dict, meta)。"""
    try:
        raw = json.loads(RULES.read_text(encoding="utf-8"))
    except Exception as e:
        return {}, {"ok": False, "error": "rules.json 读不到：%s" % e,
                    "gate": "U_NOREF" if not RULES.exists() else "U_STALE"}
    r = raw.get("rules", raw)
    if not isinstance(r, dict):
        return {}, {"ok": False, "error": "rules.json 结构不认识", "gate": "U_UNPARSED"}
    mt = RULES.stat().st_mtime
    return r, {"ok": True, "path": str(RULES), "mtime": mt,
               "date": time.strftime("%Y-%m-%d", time.localtime(mt)),
               "age_days": round((time.time() - mt) / 86400.0, 1),
               "version": r.get("version")}


def resolve_gate(claim, rules, rmeta):
    """唯一判定入口（多态）。返回 (gate_status, 当前值, 说明)。"""
    if not isinstance(claim, dict):
        return "U_UNPARSED", None, "断言不是 JSON 对象"
    src = (claim.get("source") or "rules").strip().lower()

    if src == "rules":
        key = claim.get("key") or ""
        if not key:
            return "U_UNPARSED", None, "断言缺少 key"
        if not rmeta.get("ok"):
            return rmeta.get("gate") or "U_STALE", None, rmeta.get("error") or "rules.json 不可用"
        if key not in rules:
            return "U_UNCOVERED", None, "rules.json 里没有键 %s，无法赋值" % key
        cur = rules[key]
        want = claim.get("value")
        if isinstance(want, (int, float)) and isinstance(cur, (int, float)):
            same = abs(float(cur) - float(want)) < 1e-9
        else:
            same = (str(cur).strip() == str(want).strip())
        src_desc = "rules.json v%s（%s）" % (rmeta.get("version"), rmeta.get("date"))
        if same:
            if rmeta.get("age_days", 0) > MAX_STALE_DAYS:
                return "S", cur, "一致，但源已 %s 天没更新（%s）" % (rmeta.get("age_days"), src_desc)
            return "T", cur, "一致 ← %s" % src_desc
        return "X", cur, "断言 %s ≠ 现值 %s ← %s" % (want, cur, src_desc)

    if src == "file":
        p = Path(claim.get("path") or "")
        if not claim.get("path") or not p.exists():
            return "U_NOREF", None, "文件不存在：%s" % p
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except Exception as e:
            return "U_NOREF", None, "读不了：%s" % e
        needle = claim.get("contains") or ""
        if needle and needle not in txt:
            return "F", None, "文件里找不到该断言原文（%s）" % p
        mt = p.stat().st_mtime
        age = (time.time() - mt) / 86400.0
        desc = "%s（mtime %s）" % (p.name, time.strftime("%Y-%m-%d", time.localtime(mt)))
        return ("S" if age > MAX_STALE_DAYS else "T"), None, "原文命中 ← " + desc

    return "U_UNPARSED", None, "未知 source：%s" % src


def resolve(claim, rules, rmeta):
    """旧接口：返回 (T/S/U/X, 当前值, 说明)。多态状态折回 U。"""
    st, cur, why = resolve_gate(claim, rules, rmeta)
    return legacy_status(st), cur, why


def check_all_gate(claims):
    """多态版 check_all：rows[i] 带 gate_status（另带 status=旧粗粒度）。"""
    rules, rmeta = load_rules()
    rows = []
    for c in claims:
        st, cur, why = resolve_gate(c, rules, rmeta)
        rows.append({"claim": c, "status": legacy_status(st), "gate_status": st,
                     "current": cur, "why": why})

    # 交叉冲突：同一个 subject 的两条断言，值不同且都声称有效
    by_subj = {}
    for r in rows:
        if r["gate_status"] in ("T", "S", "X", "F"):
            by_subj.setdefault(r["claim"].get("subject") or "", []).append(r)
    cross = []
    for subj, group in by_subj.items():
        vals = {json.dumps(g["claim"].get("value"), ensure_ascii=False) for g in group}
        if len(vals) > 1:
            cross.append({"subject": subj,
                          "values": [{"value": g["claim"].get("value"),
                                      "as_of": g["claim"].get("as_of"),
                                      "by": g["claim"].get("asserted_by")} for g in group]})
    return rows, cross, rmeta


def check_all(claims):
    """旧接口：rows[i]["status"] ∈ T/S/U/X（保持不变）。"""
    rows, cross, rmeta = check_all_gate(claims)
    for r in rows:
        r.pop("gate_status", None)
    return rows, cross, rmeta


def _load_claims(path):
    claims = []
    for line in io.open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("//"):
            continue
        try:
            claims.append(json.loads(line))
        except Exception:
            # v1.0：坏行单独记 U_UNPARSED，不再静默丢弃
            claims.append({"_parse_error": line[:120]})
    return claims


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--claims", default=str(CLAIMS))
    a = ap.parse_args()

    p = Path(a.claims)
    if not p.exists():
        print("没有断言文件：%s" % p)
        print("先用 --seed 生成，或手写 claims.jsonl（格式见文件头注释）")
        return 2
    claims = _load_claims(p)
    # 坏行→U_UNPARSED
    fixed = []
    for c in claims:
        if isinstance(c, dict) and c.get("_parse_error") is not None:
            fixed.append({"id": "badline", "source": "__bad__", "_parse_error": c["_parse_error"]})
        else:
            fixed.append(c)
    rows, cross, rmeta = check_all_gate(fixed)
    bad = [r for r in rows if r["gate_status"] in ("X", "F")] + cross

    if a.json:
        print(json.dumps({"rows": rows, "cross_conflicts": cross,
                          "rules_meta": rmeta,
                          "verdict": "CONFLICT" if bad else "OK"},
                         ensure_ascii=False, indent=2, default=str))
        return 1 if bad else 0

    print("事实源：%s v%s（%s，%s 天前）" % (rmeta.get("path"), rmeta.get("version"),
                                            rmeta.get("date"), rmeta.get("age_days")))
    print("=" * 78)
    for r in rows:
        c = r["claim"]
        print("[%s] %-16s 断言=%s%s（%s，%s） ｜ %s"
              % (r["gate_status"], (c.get("subject") or "")[:16], c.get("value"),
                 c.get("unit") or "", c.get("as_of") or "-",
                 (c.get("asserted_by") or "-")[:18], r["why"]))
    if cross:
        print("-" * 78)
        print("★ 交叉冲突（同一 subject 两个不同值）：")
        for x in cross:
            print("  %s：%s" % (x["subject"],
                                " ｜ ".join("%s（%s，%s）" % (v["value"], v["as_of"], v["by"])
                                            for v in x["values"])))
    print("=" * 78)
    keys = ("T", "F", "X", "S", "U_NOREF", "U_UNPARSED", "U_UNCOVERED", "U_STALE", "U_TIMEOUT")
    cnt = {k: sum(1 for r in rows if r["gate_status"] == k) for k in keys}
    print(" ｜ ".join("%s=%d" % (k, v) for k, v in cnt.items() if v) +
          " ｜ 交叉冲突 %d ｜ 判定：%s"
          % (len(cross), "存在冲突，不可直接作答" if bad else "全部可赋值"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
