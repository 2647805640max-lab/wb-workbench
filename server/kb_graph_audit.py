# -*- coding: utf-8 -*-
"""kb_graph_audit.py —— 知识库"图像"体检：把断链/同名冲突/空壳卡分成"能机械修"和"要人判断"两类。

为什么先做这个（2026-12-10）：
  图片层判定器建好了，但底座有洞：20% 的边指向不存在的名字。
  在断链上调函数，等于在沙地上盖楼。先把洞分类，机械的批处理，判断的交给 pi/人。

输出：
  state/audit/kb_graph_audit.json  机器可读（pi 按这个干活）
  state/audit/kb_graph_audit.md    人看

用法：
  python kb_graph_audit.py            # 全量
  python kb_graph_audit.py --top 20   # 只看前 20 条
"""
import io
import os
import re
import json
import sys
import collections

VAULT = os.environ.get("KB_ROOT", r"<KB_DIR>")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "state", "audit")

EXCLUDED = ("_raw", "_archive", "_index_backup_20260623", "_reflow_20261114",
            "_ocr_qwen36", "_organize_20260925", "_inbox", "_translate", "_reports",
            "_stubs", "_scripts", "_templates", "_machine", ".obsidian", "memory",
            "00_Inbox", "__pycache__")

SEP = re.compile(r"[\\/]+")


def norm(s):
    """归一：去空白/间隔号/括号差异，统一大小写"""
    s = re.sub(r"[\s·・]+", "", s or "")
    s = s.replace("（", "(").replace("）", ")").replace("：", ":")
    return s.lower()


def scan_all(root):
    """全库文件名索引（含排除区），用于判断"目标是不是在排除区里" """
    by_stem = collections.defaultdict(list)
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if not d.startswith(".")]
        for f in fn:
            if not f.endswith(".md"):
                continue
            full = os.path.join(dp, f)
            rel = os.path.relpath(full, root).replace("\\", "/")
            by_stem[os.path.splitext(f)[0]].append(rel)
    return by_stem


def main():
    top = 20
    if "--top" in sys.argv:
        top = int(sys.argv[sys.argv.index("--top") + 1])

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import picture_logic as pl

    idx = pl.build_index(refresh=True)
    all_stems = scan_all(VAULT)
    norm_stems = {}
    for stem, paths in all_stems.items():
        norm_stems.setdefault(norm(stem), []).append(stem)

    edges = sum(len(o["links"]) for o in idx.values())
    dang = collections.Counter()
    srcs = collections.defaultdict(list)
    for n, o in idx.items():
        for t in o["links"]:
            if not pl.resolve(t):
                dang[t] += 1
                srcs[t].append(o["path"])

    # ---- 断链分类 ----
    buckets = collections.defaultdict(list)
    for name, cnt in dang.most_common():
        base = os.path.splitext(SEP.split(name)[-1])[0].strip()
        if SEP.search(name) and (base in all_stems or norm(base) in norm_stems):
            kind, fix = "A_路径式", "取末段即可修：[[%s]]" % base
        elif base in all_stems:
            where = all_stems[base][0]
            kind = "B_目标在排除区" if any(where.startswith(e + "/") or where.startswith(e) for e in EXCLUDED) else "B_目标存在"
            fix = "目标文件：%s" % where
        elif norm(base) in norm_stems:
            kind, fix = "C_格式差异", "归一后匹配到：%s" % norm_stems[norm(base)][0]
        else:
            kind, fix = "D_真不存在", "需建卡或删链接"
        buckets[kind].append({"name": name, "uses": cnt, "by": len(srcs[name]),
                              "fix": fix, "sources": srcs[name][:3]})

    # ---- 同名冲突 ----
    PH = {"redirect", "stub", "concept-stub", "", "(无type)"}
    collisions = []
    for n, o in idx.items():
        cs = o.get("collisions") or []
        real = [c for c in cs if (c["type"] or "") not in PH]
        if len(cs) > 1:
            types = sorted({c["type"] or "(无type)" for c in real})
            collisions.append({"name": n, "cards": len(cs), "real_types": types,
                               "conflicting": len(types) > 1,
                               "detail": cs})
    real_conf = [c for c in collisions if c["conflicting"]]

    # ---- 空壳卡 ----
    stubs = sorted(((n, len(srcs.get(n, []))) for n, o in idx.items() if o.get("stub")),
                   key=lambda x: -x[1])

    report = {
        "generated": True, "vault": VAULT,
        "objects": len(idx), "edges": edges,
        "dangling_unique": len(dang), "dangling_uses": sum(dang.values()),
        "dangling_ratio": round(sum(dang.values()) / max(edges, 1), 4),
        "buckets": {k: len(v) for k, v in buckets.items()},
        "claims_count": 0,
        "collisions_total": len(collisions),
        "collisions_real": len(real_conf),
        "stubs": len(stubs),
        "stubs_linked": sum(1 for _, c in stubs if c),
        "machine_fixable": sum(len(buckets[k]) for k in ("A_路径式", "C_格式差异")),
        "needs_judgment": sum(len(buckets[k]) for k in ("B_目标在排除区", "B_目标存在", "D_真不存在")),
    }

    os.makedirs(OUT, exist_ok=True)
    with io.open(os.path.join(OUT, "kb_graph_audit.json"), "w", encoding="utf-8") as f:
        json.dump({"summary": report,
                   "A_路径式": buckets["A_路径式"],
                   "B_目标在排除区": buckets["B_目标在排除区"],
                   "B_目标存在": buckets["B_目标存在"],
                   "C_格式差异": buckets["C_格式差异"],
                   "D_真不存在": buckets["D_真不存在"],
                   "collisions": collisions,
                   "stubs": [{"name": n, "inbound": c} for n, c in stubs]},
                  f, ensure_ascii=False, indent=1)

    lines = []
    lines.append("# 知识库图像体检\n")
    lines.append("对象 **%d** / 边 **%d** / 断链 **%d 条**（唯一名 %d，占 %.1f%%）\n" % (
        report["objects"], edges, report["dangling_uses"], len(dang), report["dangling_ratio"] * 100))
    lines.append("## 断链分诊\n")
    lines.append("| 类别 | 唯一名 | 说明 |\n|---|---|---|")
    lines.append("| A 路径式 | %d | 链接写了 `学科/concepts/X`，取末段就能修 |" % len(buckets["A_路径式"]))
    lines.append("| C 格式差异 | %d | 繁简/空格/括号差异，归一后能匹配 |" % len(buckets["C_格式差异"]))
    lines.append("| B 目标在排除区 | %d | 对象在 `_raw/_stubs/_archive` 里，主库看不见 |" % len(buckets["B_目标在排除区"]))
    lines.append("| B 目标存在 | %d | 文件在库内但 title 与链接名不一致 |" % len(buckets["B_目标存在"]))
    lines.append("| D 真不存在 | %d | 要建卡或删链接 |" % len(buckets["D_真不存在"]))
    lines.append("\n**可机械修 %d 条，需判断 %d 条**\n" % (report["machine_fixable"], report["needs_judgment"]))
    lines.append("## 同名多卡\n")
    lines.append("总计 %d 处，其中**类型真冲突 %d 处**（同名指两件不同东西）\n" % (
        report["collisions_total"], report["collisions_real"]))
    lines.append("| 名字 | 卡数 | 类型 | 位置 |\n|---|---|---|---|")
    for c in real_conf[:top]:
        locs = "；".join("%s(%s)" % (d["path"], d["type"]) for d in c["detail"])
        lines.append("| %s | %d | %s | %s |" % (c["name"], c["cards"], "/".join(c["real_types"]), locs))
    lines.append("\n## 空壳卡（有名字无内容）\n")
    lines.append("共 %d 张，其中 %d 张被别处链接引用（= 有需求但没写）\n" % (report["stubs"], report["stubs_linked"]))
    lines.append("| 名字 | 入链数 |\n|---|---|")
    for n, c in stubs[:top]:
        if c:
            lines.append("| %s | %d |" % (n, c))
    lines.append("\n## D 类（真不存在）TOP\n")
    lines.append("| 名字 | 被引用 |\n|---|---|")
    for b in buckets["D_真不存在"][:top]:
        lines.append("| %s | %d |" % (b["name"], b["uses"]))

    with io.open(os.path.join(OUT, "kb_graph_audit.md"), "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")

    print(json.dumps(report, ensure_ascii=False, indent=1))
    print("\n写入：%s" % OUT)
    print("可机械修 %d / 需判断 %d" % (report["machine_fixable"], report["needs_judgment"]))


if __name__ == "__main__":
    main()
