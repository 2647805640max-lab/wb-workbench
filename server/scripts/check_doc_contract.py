#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""check_doc_contract.py — 机器守住的文档契约检查（用户 2026-12-11 要求）。

三件事：
  (a) 预算：AGENTS.md <=4096 字节、README.md <=6144 字节，超了 FAIL；
  (b) 本机私有事实：绝对路径(X:\\ 或 /c/)、IPv4、端口、主机名，命中 WARN；
  (c) 结论矛盾：同一关键词出现「一个肯定一个否定」/「两个不同数字」，FAIL，
      输出 关键词 / 两处原文行号 / 冲突点。

退出码：0=通过(允许 WARN)；1=有 FAIL；2=文件读不到等错误。
自带 --selftest：假文档含 2 处矛盾，断言检出 2 处、干净文档 0 误报。
"""
import argparse
import io
import re
import sys

AGENTS_BUDGET = 4096
README_BUDGET = 6144

# ---------- (a) 预算 ----------

def check_budget(root):
    """返回 [(文件名, 字节数, 上限, ok)]"""
    import os
    results = []
    for name, limit in (("AGENTS.md", AGENTS_BUDGET), ("README.md", README_BUDGET)):
        p = os.path.join(root, name)
        try:
            size = os.path.getsize(p)
        except OSError:
            results.append((name, None, limit, None))  # 缺文件：跳过，不崩
            continue
        results.append((name, size, limit, size <= limit))
    return results

# ---------- (b) 本机私有事实 ----------

RE_WINPATH = re.compile(r"\b[A-Za-z]:[\\/][^\s`\"'，。；）)】]*")
RE_MSYSPATH = re.compile(r"(?<![\w/])/(?:[cdegz])/[^\s`\"'，。；）)】]*")
RE_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")
RE_PORT = re.compile(r"(?i)(?:端口|port)\s*[:：=]?\s*(\d{2,5})\b|(?<![\d.])(?::)(\d{4,5})\b")
RE_HOST = re.compile(r"(?i)\blocalhost\b|\b[\w-]+\.(?:local|lan|internal|localdomain)\b")

def check_private_facts(lines):
    """返回 [(类别, 行号, 命中内容, 原文行)]"""
    hits = []
    for i, line in enumerate(lines, 1):
        for cat, rx in (("路径", RE_WINPATH), ("路径", RE_MSYSPATH),
                        ("IP", RE_IPV4), ("端口", RE_PORT), ("主机名", RE_HOST)):
            for m in rx.finditer(line):
                frag = m.group(0).strip()
                if frag:
                    hits.append((cat, i, frag, line.strip()[:80]))
    return hits

# ---------- (c) 结论矛盾 ----------

# 开关词：先长后短，避免「开启」被「关」抢走
POS_TERMS = ["开启", "打开", "启用", "已开", "默认开", "开"]
NEG_TERMS = ["关闭", "禁用", "已关", "默认关", "关", "停"]
STRIP_PREFIX = ("已", "默认", "不", "未", "将", "别", "勿")

RE_NUM = re.compile(r"([\u4e00-\u9fa5A-Za-z_]{2,10})\s*(\d+(?:\.\d+)?)\s*(%|GB|MB|KB|ms|秒|分钟|天|次)?")

def _subject_before(text, end_idx):
    """取关键词前最多 10 个字符作为主语，剥掉极性修饰词。"""
    seg = text[:end_idx]
    m = re.search(r"([\u4e00-\u9fa5A-Za-z_]{2,10})\s*$", seg)
    if not m:
        return ""
    subj = m.group(1)
    while len(subj) > 1 and subj[0] in STRIP_PREFIX:
        subj = subj[1:]
    return subj

def find_switch_claims(lines):
    """返回 {主语: [(极性, 行号, 原文)]}"""
    claims = {}
    for i, line in enumerate(lines, 1):
        consumed = []  # (start, end)
        for terms, pol in ((POS_TERMS, "+"), (NEG_TERMS, "-")):
            for term in terms:
                start = 0
                while True:
                    idx = line.find(term, start)
                    if idx < 0:
                        break
                    if not any(s <= idx < e for s, e in consumed):
                        consumed.append((idx, idx + len(term)))
                        subj = _subject_before(line, idx)
                        if subj:
                            claims.setdefault(subj, []).append((pol, i, line.strip()[:80]))
                    start = idx + 1
    return claims

def find_num_claims(lines):
    """返回 {(关键词, 单位): [(数字, 行号, 原文)]}"""
    claims = {}
    for i, line in enumerate(lines, 1):
        for m in RE_NUM.finditer(line):
            kw, num, unit = m.group(1), m.group(2), m.group(3) or ""
            claims.setdefault((kw, unit), []).append((num, i, line.strip()[:80]))
    return claims

def check_contradictions(lines):
    """返回 [{keyword, kind, spots:[(行号, 原文, 值)], point}]"""
    conflicts = []
    # 1) 同开关一肯一否
    for subj, claims in find_switch_claims(lines).items():
        poss = [c for c in claims if c[0] == "+"]
        negs = [c for c in claims if c[0] == "-"]
        if poss and negs:
            spots = [(c[1], c[2], "肯定" if c[0] == "+" else "否定") for c in poss + negs]
            conflicts.append({
                "keyword": subj, "kind": "开关状态",
                "spots": spots,
                "point": "同一对象既写肯定又写否定",
            })
    # 2) 同关键词不同数字
    for (kw, unit), claims in find_num_claims(lines).items():
        nums = {c[0] for c in claims}
        if len(nums) >= 2:
            spots = [(c[1], c[2], c[0] + unit) for c in claims]
            conflicts.append({
                "keyword": kw + ("(" + unit + ")" if unit else ""),
                "kind": "数字阈值",
                "spots": spots,
                "point": "同一关键词出现不同数值: " + " vs ".join(sorted(nums)),
            })
    return conflicts

# ---------- 汇总 ----------

def run_checks(root):
    import os
    lines = []
    agents_path = os.path.join(root, "AGENTS.md")
    try:
        with io.open(agents_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError as e:
        return {"error": "读不到 AGENTS.md: %s" % e}
    return {
        "budget": check_budget(root),
        "private": check_private_facts(lines),
        "conflicts": check_contradictions(lines),
    }

def report(res):
    out = []
    fails = 0
    if "error" in res:
        return [res["error"]], 2
    out.append("== (a) 预算 ==")
    for name, size, limit, ok in res["budget"]:
        if size is None:
            out.append("  %-10s 不存在，跳过" % name)
        elif ok:
            out.append("  %-10s %d/%d 字节  PASS" % (name, size, limit))
        else:
            fails += 1
            out.append("  %-10s %d/%d 字节  FAIL(超 %d)" % (name, size, limit, size - limit))
    out.append("== (b) 本机私有事实 (WARN) ==")
    if not res["private"]:
        out.append("  无命中")
    for cat, ln, frag, src in res["private"]:
        out.append("  WARN [%s] 第%d行 命中 %r | %s" % (cat, ln, frag, src))
    out.append("== (c) 结论矛盾 (FAIL) ==")
    if not res["conflicts"]:
        out.append("  未检出矛盾")
    for c in res["conflicts"]:
        fails += 1
        out.append("  FAIL 关键词=%s 类型=%s 冲突点=%s" % (c["keyword"], c["kind"], c["point"]))
        for ln, src, val in c["spots"]:
            out.append("        第%d行 [%s] %s" % (ln, val, src))
    return out, (1 if fails else 0)

# ---------- 自测 ----------

DIRTY_DOC = """# 假文档
风险仓上限 30%
风险仓上限 25%
MTP 开关 已关闭
MTP 开关 默认开启
"""

CLEAN_DOC = """# 干净文档
本脚本用于检查文档契约。
运行方式见仓库根目录的说明。
"""

def selftest():
    ok = True
    dirty = DIRTY_DOC.splitlines()
    conflicts = check_contradictions(dirty)
    if len(conflicts) == 2:
        kws = sorted(c["keyword"] for c in conflicts)
        print("  [1] 假文档检出 %d 处矛盾: %s -> PASS" % (len(conflicts), kws))
    else:
        ok = False
        print("  [1] 假文档应检出 2 处，实际 %d 处 -> FAIL" % len(conflicts))
        for c in conflicts:
            print("      %s: %s" % (c["keyword"], c["point"]))
    # 两处矛盾应各含至少两个不同行号
    for c in conflicts:
        lns = {s[0] for s in c["spots"]}
        if len(lns) < 2:
            ok = False
            print("  [2] 矛盾 %s 缺少两个不同行号 -> FAIL" % c["keyword"])
    else:
        print("  [2] 每处矛盾均标出两处原文行号 -> PASS")
    clean = CLEAN_DOC.splitlines()
    cc = check_contradictions(clean)
    pf = check_private_facts(clean)
    if not cc and not pf:
        print("  [3] 干净文档 0 误报(矛盾%d/私有%d) -> PASS" % (len(cc), len(pf)))
    else:
        ok = False
        print("  [3] 干净文档误报: 矛盾=%s 私有=%s -> FAIL" % (cc, pf))
    # 预算函数用假文件测
    import os, tempfile
    d = tempfile.mkdtemp()
    with io.open(os.path.join(d, "AGENTS.md"), "w", encoding="utf-8") as f:
        f.write("x" * (AGENTS_BUDGET + 1))
    r = check_budget(d)
    if r[0][3] is False:
        print("  [4] 超预算判 FAIL -> PASS")
    else:
        ok = False
        print("  [4] 超预算未判 FAIL -> FAIL")
    print("selftest:", "ALL PASS" if ok else "FAILED")
    return 0 if ok else 1

def main():
    ap = argparse.ArgumentParser(description="AGENTS.md/README.md 文档契约检查")
    ap.add_argument("--root", default=None, help="仓库根目录，默认脚本所在目录的上级")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        sys.exit(selftest())
    import os
    root = args.root or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    res = run_checks(root)
    lines_out, code = report(res)
    for ln in lines_out:
        print(ln)
    print("exit=%d" % code)
    sys.exit(code)

if __name__ == "__main__":
    main()
