#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""facts_ttl.py — 给"数据"打时效性，把「会变的事实」和「不变的教训」分开管。

问题来源：agent 把「VPS 流量已用尽」（当时为真）当成永久事实，
充值恢复后仍按旧状态判断，导致误判。

根治办法不是让模型自觉，而是**格式上强制**：
  · fact   —— 世界状态，必须带 as_of + ttl_hours + recheck，超时自动降级为 STALE
  · lesson —— 因果教训，永不删除，但必须带 detect（怎么验前提）+ expire_when（何时失效）

用法：
  python facts_ttl.py check  [-f state/facts.jsonl] [--now 2026-12-14T19:00+08:00]
  python facts_ttl.py lint   [-f state/facts.jsonl]
  python facts_ttl.py inject [-f state/facts.jsonl]     # 输出可直接塞进提示词的块
  python facts_ttl.py check  -f notes/                  # 目录：递归扫 *.jsonl 和 *.md

支持两种载体：
  .jsonl —— 每行一个对象（推荐，单一数据源）
  .md    —— 读 YAML frontmatter 里的 id/kind/claim/as_of/ttl_hours/recheck 等键
"""

import argparse
import io
import json
import os
import re
import sys
from datetime import datetime, timezone, timedelta

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CST = timezone(timedelta(hours=8))

FACT_REQUIRED = ("id", "kind", "claim", "as_of", "ttl_hours", "recheck")
LESSON_REQUIRED = ("id", "kind", "claim", "because", "detect", "expire_when")


def parse_time(s):
    """解析 ISO 时间；无时区按 +08:00 处理。"""
    if not s or not isinstance(s, str):
        raise ValueError("空时间")
    t = s.strip().replace("Z", "+00:00")
    # 允许 2026-12-14 19:00 这种不带时区的
    for fmt in (None, "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.fromisoformat(t) if fmt is None else datetime.strptime(t, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=CST)
            return dt
        except Exception:
            continue
    raise ValueError("无法解析时间: %r" % s)


def human_age(delta_sec):
    if delta_sec < 0:
        return "未来 %s" % human_age(-delta_sec)
    h = delta_sec / 3600.0
    if h < 1:
        return "%.0f 分钟" % (delta_sec / 60)
    if h < 48:
        return "%.1f 小时" % h
    return "%.1f 天" % (h / 24)


def load_jsonl(path):
    out = []
    with io.open(path, "r", encoding="utf-8") as f:
        for ln, line in enumerate(f, 1):
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("//"):
                continue
            try:
                obj = json.loads(line)
            except Exception as e:
                out.append({"__error__": "%s:%d JSON 解析失败 %s" % (path, ln, e)})
                continue
            if isinstance(obj, dict):
                obj.setdefault("__src__", "%s:%d" % (os.path.basename(path), ln))
                out.append(obj)
    return out


FM_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n", re.S)


def load_md(path):
    """读 YAML frontmatter 的扁平键值（不依赖 pyyaml，够用即可）。"""
    with io.open(path, "r", encoding="utf-8", errors="replace") as f:
        text = f.read()
    m = FM_RE.match(text)
    if not m:
        return []
    meta = {}
    for line in m.group(1).splitlines():
        line = line.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        meta[k] = v
    if not meta:
        return []
    # 只有声明了 kind 的 md 才当数据记录，普通笔记不看
    if "kind" not in meta:
        return []
    meta.setdefault("id", os.path.splitext(os.path.basename(path))[0])
    meta["__src__"] = os.path.basename(path)
    return [meta]


def collect(target):
    if os.path.isdir(target):
        files = []
        for root, _dirs, names in os.walk(target):
            for n in names:
                if n.endswith((".jsonl", ".md")):
                    files.append(os.path.join(root, n))
        files.sort()
    else:
        files = [target]
    recs = []
    for p in files:
        try:
            recs.extend(load_jsonl(p) if p.endswith(".jsonl") else load_md(p))
        except Exception as e:
            recs.append({"__error__": "%s: %s" % (p, e)})
    return recs


def classify(rec, now):
    """返回 (state, detail)。state ∈ ERROR/LESSON/FRESH/STALE/BAD"""
    if "__error__" in rec:
        return "ERROR", rec["__error__"]
    kind = (rec.get("kind") or "").lower()
    if kind == "lesson":
        return "LESSON", rec.get("detect") or "未声明 detect"
    if kind != "fact":
        return "BAD", "kind 必须是 fact 或 lesson，实际 %r" % rec.get("kind")
    if not rec.get("recheck"):
        return "BAD", "fact 缺 recheck —— 不知道怎么重验，就不该作为可信事实入库"
    try:
        as_of = parse_time(rec.get("as_of"))
    except Exception as e:
        return "BAD", "as_of 无效: %s" % e
    try:
        ttl_h = float(rec.get("ttl_hours"))
    except Exception:
        return "BAD", "ttl_hours 缺失或非数字: %r" % rec.get("ttl_hours")
    age = (now - as_of).total_seconds()
    if age < 0:
        return "BAD", "as_of 在未来（时钟或录入错误）: %s" % rec.get("as_of")
    if age > ttl_h * 3600:
        return "STALE", "已过 %s / ttl %.1fh" % (human_age(age), ttl_h)
    return "FRESH", "观测于 %s 前 / ttl %.1fh" % (human_age(age), ttl_h)


def cmd_lint(recs):
    bad = 0
    for r in recs:
        if "__error__" in r:
            print("[格式错] %s" % r["__error__"])
            bad += 1
            continue
        kind = (r.get("kind") or "").lower()
        req = FACT_REQUIRED if kind == "fact" else (LESSON_REQUIRED if kind == "lesson" else None)
        if req is None:
            print("[格式错] %s: kind 必须是 fact/lesson（实际 %r）" % (r.get("__src__"), r.get("kind")))
            bad += 1
            continue
        miss = [k for k in req if not r.get(k)]
        if miss:
            print("[缺字段] %s (%s): 缺 %s" % (r.get("__src__"), r.get("id"), ", ".join(miss)))
            bad += 1
    total = len(recs)
    print("— lint 完成：%d 条，%d 条不合规" % (total, bad))
    return 1 if bad else 0


def cmd_check(recs, now):
    buckets = {}
    for r in recs:
        st, detail = classify(r, now)
        buckets.setdefault(st, []).append((r, detail))
    order = ["BAD", "ERROR", "STALE", "FRESH", "LESSON"]
    label = {
        "BAD": "❌ 格式不合规（必须修）",
        "ERROR": "❌ 读取失败",
        "STALE": "⚠️ 已过期 —— 只能当「上次观测」，决策前必须重验",
        "FRESH": "✅ 新鲜",
        "LESSON": "📌 教训（长期有效）",
    }
    for st in order:
        rows = buckets.get(st) or []
        if not rows:
            continue
        print("\n%s  [%d]" % (label[st], len(rows)))
        for r, detail in rows:
            rid = r.get("id") or r.get("__src__")
            print("  · %s" % rid)
            print("    %s" % (r.get("claim") or r.get("__error__") or ""))
            print("    → %s" % detail)
            if st == "STALE" and r.get("recheck"):
                print("    → 重验命令: %s" % r["recheck"])
    n_stale = len(buckets.get("STALE") or [])
    n_bad = len(buckets.get("BAD") or []) + len(buckets.get("ERROR") or [])
    print("\n— 合计 %d 条：新鲜 %d / 过期 %d / 教训 %d / 需修 %d"
          % (len(recs), len(buckets.get("FRESH") or []), n_stale,
             len(buckets.get("LESSON") or []), n_bad))
    return 1 if n_bad else 0


def cmd_inject(recs, now):
    """输出可直接塞进系统提示词的块：过期事实自动降级措辞。"""
    fresh, stale, lessons, bad = [], [], [], []
    for r in recs:
        st, detail = classify(r, now)
        if st == "FRESH":
            fresh.append((r, detail))
        elif st == "STALE":
            stale.append((r, detail))
        elif st == "LESSON":
            lessons.append((r, detail))
        else:
            bad.append((r, detail))

    print("## 已知事实（可直接用于判断）")
    if fresh:
        for r, detail in fresh:
            print("- %s（%s）" % (r.get("claim"), detail))
    else:
        print("- （无）")

    print("\n## 过期观测（**不得**作为当前状态依据，如需使用必须先执行重验命令）")
    if stale:
        for r, detail in stale:
            print("- %s（%s）" % (r.get("claim"), detail))
            if r.get("recheck"):
                print("  重验: %s" % r["recheck"])
    else:
        print("- （无）")

    print("\n## 教训（长期有效，先看 detect 确认前提是否仍成立）")
    if lessons:
        for r, _d in lessons:
            print("- %s" % r.get("claim"))
            if r.get("because"):
                print("  依据: %s" % r["because"])
            if r.get("detect"):
                print("  前提检测: %s" % r["detect"])
            if r.get("expire_when"):
                print("  何时失效: %s" % r["expire_when"])
    else:
        print("- （无）")

    if bad:
        print("\n## ⚠️ 以下记录格式不合规，已排除（需人工修）")
        for r, detail in bad:
            print("- %s: %s" % (r.get("id") or r.get("__src__"), detail))
    return 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["check", "lint", "inject"])
    ap.add_argument("-f", "--file", default=None, help="jsonl 文件或目录")
    ap.add_argument("--now", default=None, help="指定当前时间，便于回归测试")
    a = ap.parse_args()

    target = a.file
    if not target:
        here = os.path.dirname(os.path.abspath(__file__))
        for cand in ("../state/facts.jsonl", "../facts.jsonl", "facts.jsonl"):
            p = os.path.normpath(os.path.join(here, cand))
            if os.path.exists(p):
                target = p
                break
    if not target or not os.path.exists(target):
        print("找不到数据文件，请用 -f 指定（jsonl 或目录）")
        return 2

    now = parse_time(a.now) if a.now else datetime.now(CST)
    recs = collect(target)
    if not recs:
        print("没有可识别的记录（md 需在 frontmatter 里写 kind）")
        return 0
    if a.cmd == "lint":
        return cmd_lint(recs)
    if a.cmd == "check":
        return cmd_check(recs, now)
    return cmd_inject(recs, now)


if __name__ == "__main__":
    sys.exit(main())
