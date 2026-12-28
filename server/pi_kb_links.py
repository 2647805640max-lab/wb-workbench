# -*- coding: utf-8 -*-
"""pi_kb_links.py —— 把"断链处置"交给 pi 判断（默认 dry-run，只出决策，不动 vault）。

背景（2026-12-10）：
  知识库图像体检发现 447 个断链名 / 650 条断边，其中 436 个名字在主库里没有卡片。
  机械规则只能判出 8 条（路径写法错），剩下的是语义判断：
      link   改指向已有的近似卡（异写/全称/繁体）
      create 该建一张新概念卡（有需求、库里确实没有）
      drop   该删链接（临时提及、书名非概念、重复）

  这类判断机器做不可靠（实测 difflib 会把「意识形态（马克思的意义上）」匹到「马克思」），
  所以交给 pi，但**只让它出决策，不碰文件**。落盘走 --apply，且必须先过人工抽检。

用法：
  python pi_kb_links.py --limit 5              # 试跑 5 条，看决策质量
  python pi_kb_links.py --limit 50             # 继续跑，已决策的自动跳过（幂等）
  python pi_kb_links.py --apply --only link    # 只执行 link 类（改指向），改前 tar 备份
  python pi_kb_links.py --report               # 看已积累的决策分布

决策落盘：state/audit/pi_decisions.jsonl（一行一条，含 name/action/target/why/session）
"""
import argparse
import asyncio
import io
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

AUDIT = os.path.join(HERE, "state", "audit", "kb_graph_audit.json")
DEC = os.path.join(HERE, "state", "audit", "pi_decisions.jsonl")
VAULT = os.environ.get("KB_ROOT", r"<KB_DIR>")
WITH_TOOLS = os.environ.get("KB_LINKS_TOOLS", "0") == "1"
SEP = re.compile(r"[\\/]+")

SYS = """你在做知识库断链处置。每条任务给你一个名字（被若干处 [[...]] 引用但库里没有这张卡）。
你的活是判断处置方式，**四选一**：

link   —— 库里已有承载同一概念的另一张卡，只是名字不同（繁简、全称/简称、书名带副标题）→ 给 target
create —— 独立概念，库里确实没有，被引用 ≥2 次 → 值得建卡
keep   —— 是真实概念/实体，但只被引用 1 次（还没到建卡门槛）→ **保留断链，什么都不做**
drop   —— **根本不是概念**：模板占位符（xxx/yyy/zzz/主题1/{主题}）、章节标题、技术词、
          人名+书名混写、同一对象已有正卡覆盖的重复写法 → 删链接

硬规则：
1. 不许瞎编 target。只能用我给的候选里的名字，或判定 create/keep/drop。
2. **拿不准一律 keep**——保留一条断链的代价是零（它本来就是"待写"标记），
   而错连会污染真值层，误删会让作者的意图永久消失。
3. 只有明确不是概念的东西才 drop。判断依据是名字的形状和引用上下文：
   · 含 xxx/yyy/zzz/{{}}/主题N 的 → drop（模板残留）
   · 章节标题（"分工和工场手工业"） → drop，正卡落在拆分后的概念上
   · 真人名/技术词（wikilinks、CLAUDE.md） → drop
4. 单次引用 ≠ 该删。单次引用但确实是概念的 → keep。
5. 只输出一行 JSON，不要解释、不要 markdown 代码块：
{"name":"...","action":"link|create|keep|drop","target":"...或空","why":"≤30字"}"""


# 2026-12-10 实测：允许调工具时 30% 的任务撞 60s 工具超时，判出来的 why 全是"检索超时/待定"，
# 而且耗时从 13s 飙到 166–258s。候选和上下文本来就已经在 prompt 里了，工具是纯负担。
# 加这一句后同样两条（知识/国家）从 166–258s 降到 13s，理由反而更准（会主动避开错连）。
NO_TOOLS = """

★ 本轮**禁止调用任何工具**。候选名单、引用它的文件、上下文都已经在任务里给全了，
   没有任何信息需要你去检索。直接给那一行 JSON。"""


def load_audit():
    d = json.load(io.open(AUDIT, encoding="utf-8"))
    return d


def candidates(name, names):
    """给 pi 的候选：归一后相似度 top4（只作参考，不保证对）"""
    import difflib

    def nz(s):
        return "".join(ch for ch in s if ch.isalnum()).lower()

    k = nz(name)
    scored = []
    for n in names:
        r = difflib.SequenceMatcher(None, k, nz(n)).ratio()
        if r >= 0.45:
            scored.append((round(r, 2), n))
    scored.sort(reverse=True)
    return scored[:4]


def load_decided():
    done = {}
    if os.path.exists(DEC):
        for line in io.open(DEC, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
                done[d["name"]] = d
            except Exception:
                pass
    return done


def pick_task(d, limit, only_action=None):
    """按被引用次数降序取任务；跳过已决策"""
    done = load_decided()
    items = [x for x in d["D_真不存在"] if x["name"] not in done]
    if only_action:
        items = [x for x in items if done.get(x["name"], {}).get("action") == only_action]
    items.sort(key=lambda x: -x["uses"])
    return items[:limit]


def parse_line(text):
    """从 pi 输出里抠出那一行 JSON"""
    for line in reversed([l.strip() for l in text.splitlines() if l.strip()]):
        if line.startswith("```"):
            continue
        m = re.search(r"\{.*\}", line)
        if not m:
            continue
        try:
            return json.loads(m.group(0))
        except Exception:
            continue
    return None


def parse_many(text):
    """批量输出：一行一个 JSON 对象，逐行解析（忽略解释文字/代码围栏）"""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("```"):
            continue
        m = re.search(r"\{.*\}", line)
        if not m:
            continue
        try:
            d = json.loads(m.group(0))
        except Exception:
            continue
        if d.get("name"):
            out.append(d)
    return out


async def ask_batch(items, names):
    """一次给 pi 多条（实测 6 条/21s，摊到每条 3.5s；单条调用要 13–40s 且方差大）"""
    import hashlib
    import pi_engine as pe

    lines = []
    cand_map = {}
    for i, x in enumerate(items, 1):
        c = candidates(x["name"], names)
        cand_map[x["name"]] = [n for _, n in c]
        lines.append("%d) 名字：%s ｜ 被引 %d 处 ｜ 候选：%s ｜ 上下文出处：%s" % (
            i, x["name"], x["uses"],
            "、".join("%s(%.2f)" % (n, r) for r, n in c) or "无",
            (x.get("sources") or ["?"])[0]))

    sys_extra = SYS + NO_TOOLS + (
        "\n\n★ 这次一次给 %d 条：**一行一个 JSON 对象**，共 %d 行，顺序与输入一致，"
        "不要数组括号、不要解释、不要代码块。" % (len(items), len(items)))
    prompt = "批量断链处置：\n" + "\n".join(lines)
    sid = "kbb-" + hashlib.md5(prompt.encode("utf-8")).hexdigest()[:12]

    text = []
    t0 = time.time()
    async for ev in pe.run_pi_stream([{"role": "user", "content": prompt}],
                                     session_id=sid, extra_system=sys_extra,
                                     thinking="low", max_rounds=1):
        if ev.get("type") == "delta":
            text.append(ev.get("text") or "")
        elif ev.get("type") == "error":
            return [], str(ev.get("message"))[:200]

    got = parse_many("".join(text))
    sec = round((time.time() - t0) / max(len(items), 1), 1)
    valid = []
    for d in got:
        nm = d.get("name", "").strip()
        # 名字必须能在本批里对上（防止模型改写名字）
        match = next((x for x in items if x["name"] == nm or x["name"] in nm or nm in x["name"]), None)
        if not match:
            continue
        d["name"] = match["name"]
        d["uses"] = match["uses"]
        d["cands"] = cand_map.get(match["name"], [])
        d["sec"] = sec
        valid.append(d)
    return valid, None


async def ask(item, names, sample_src):
    import pi_engine as pe
    cands = candidates(item["name"], names)
    ctx = "\n".join("  · %s" % s for s in sample_src[:3]) or "  · （无）"
    prompt = (
        "任务：断链处置\n"
        "名字：%s\n"
        "被引用：%d 处（来自 %d 个文件）\n"
        "引用它的文件：\n%s\n"
        "库里相似候选（仅供参考，可能都是错的）：%s\n"
        "上下文片段：%s\n"
        % (item["name"], item["uses"], item["by"], ctx,
           "、".join("%s(%.2f)" % (n, r) for r, n in cands) or "（无）",
           (item.get("sources") or ["?"])[0])
    )
    text = []
    t0 = time.time()
    # pi 的 session id 只允许 ASCII 字母数字/-/_/.，中文名要转哈希
    import hashlib
    sid = "kbfix-" + hashlib.md5(item["name"].encode("utf-8")).hexdigest()[:12]
    sys_extra = SYS if WITH_TOOLS else (SYS + NO_TOOLS)
    async for ev in pe.run_pi_stream([{"role": "user", "content": prompt}],
                                     session_id=sid,
                                     extra_system=sys_extra, thinking="low",
                                     max_rounds=2 if WITH_TOOLS else 1):
        if ev.get("type") == "delta":
            text.append(ev.get("text") or "")
        elif ev.get("type") == "error":
            return {"name": item["name"], "action": "error",
                    "error": str(ev.get("message"))[:200], "sec": round(time.time() - t0, 1)}
    out = "".join(text)
    d = parse_line(out)
    if not d:
        return {"name": item["name"], "action": "unparsed", "raw": out[:300],
                "sec": round(time.time() - t0, 1)}
    d["name"] = item["name"]
    d["uses"] = item["uses"]
    d["cands"] = [n for _, n in cands]
    d["sec"] = round(time.time() - t0, 1)
    return d


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=5)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--normalize", action="store_true",
                    help="确定性纠偏 drop 判定（路径式->link，靠引用不足判的->keep）")
    ap.add_argument("--redo", default="",
                    help="重判：只挑当前判成这些动作的名字（如 drop,vague）")
    ap.add_argument("--with-tools", action="store_true",
                    help="允许 pi 调工具（慢 10 倍且 30%% 撞超时，默认关闭）")
    a = ap.parse_args()
    global WITH_TOOLS
    if a.with_tools:
        WITH_TOOLS = True

    d = load_audit()
    if a.report:
        done = load_decided()
        from collections import Counter
        c = Counter(x["action"] for x in done.values())
        print(json.dumps({"decided": len(done), "by_action": c.most_common()},
                         ensure_ascii=False, indent=1))
        return

    if a.normalize:
        normalize_decisions()
        return
    if a.apply:
        apply_decisions(a.only)
        return

    import picture_logic as pl
    names = [o["name"] for o in pl.build_index().values()]
    if a.redo:
        done = load_decided()
        want = [x.strip() for x in a.redo.split(",") if x.strip()]
        items = []
        for x in d["D_真不存在"]:
            r0 = done.get(x["name"])
            if not r0:
                continue
            a0 = r0.get("action")
            is_vague = ("待定" in (r0.get("why") or "")) or ("超时" in (r0.get("why") or ""))
            if a0 in want or ("vague" in want and is_vague):
                items.append(x)
        items.sort(key=lambda x: -x["uses"])
        tasks = items[:a.limit]
        print("重判 %d 条（原判 %s）" % (len(tasks), a.redo))
    else:
        tasks = pick_task(d, a.limit)
    print("待判 %d 条（断链唯一名 %d，已决策 %d）" % (len(tasks), len(d["D_真不存在"]), len(load_decided())))

    os.makedirs(os.path.dirname(DEC), exist_ok=True)
    BATCH = int(os.environ.get("KB_LINKS_BATCH", "6"))
    ok, done_n, t_start = 0, 0, time.time()
    for s in range(0, len(tasks), BATCH):
        chunk = tasks[s:s + BATCH]
        got, err = await ask_batch(chunk, names)
        if err:
            print("  批次 %d 失败：%s" % (s // BATCH + 1, err))
            await asyncio.sleep(2)
            got, err = await ask_batch(chunk, names)
        gotnames = {d["name"] for d in got}
        # 漏判的单条补
        for item in chunk:
            if item["name"] in gotnames:
                continue
            r = await ask(item, names, item.get("sources") or [])
            if r.get("action") in ("link", "create", "keep", "drop"):
                got.append(r)
        for r in got:
            if r.get("action") not in ("link", "create", "keep", "drop"):
                continue
            ok += 1
            done_n += 1
            with io.open(DEC, "a", encoding="utf-8") as f:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        print("  进度 %d/%d（累计有效 %d，%.1f 分钟）" % (
            min(s + BATCH, len(tasks)), len(tasks), ok, (time.time() - t_start) / 60))
    print("有效决策 %d/%d，写入 %s" % (ok, len(tasks), DEC))


# ---------------------------------------------------------------- 确定性纠偏
# 2026-12-10 实测：pi 会用"仅1处引用/不达建卡门槛"当理由判 drop，跟硬规则 4 冲突。
# 这类判断不能靠模型自纠，用确定性规则覆盖，宁 keep 不误删。
PH_RE = re.compile(r"(xxx|yyy|zzz|aaa|bbb|主题\d|\{主题\}|主题/|路径/|笔记名)", re.I)
NON_CONCEPT = ("占位", "模板", "章节标题", "标题", "技术词", "Obsidian", "双向链接",
               "人名", "真人名", "作者", "计数", "标签", "混写", "箭头", "德文",
               "目录", "文档标签", "备注")
WEAK_ONLY = ("仅1", "只有1", "仅一", "未达", "不达", "不足", "门槛", "阈值",
             "不满足", "1处", "一次")


def normalize_decisions():
    """把 drop 里站不住的改判：路径式能解析的 -> link；靠'引用不够'判的 -> keep"""
    import picture_logic as pl
    pl.build_index()
    rows = load_decided()
    fixed = {"link": [], "keep": [], "unchanged": []}
    for nm, r in rows.items():
        if r.get("action") != "drop":
            continue
        why = r.get("why") or ""
        base = os.path.splitext(SEP.split(nm)[-1])[0].strip()
        hit = pl.resolve(base)
        if SEP.search(nm) and hit and hit != nm:
            r["action"], r["target"] = "link", hit
            r["why"] = "[纠偏·路径式] 指向已有卡：%s" % hit
            fixed["link"].append(nm)
        elif PH_RE.search(nm):
            fixed["unchanged"].append(nm)          # 占位符，drop 成立
        elif any(m in why for m in NON_CONCEPT) and not any(w in why for w in WEAK_ONLY):
            fixed["unchanged"].append(nm)          # 明确非概念，drop 成立
        else:
            r["action"] = "keep"
            r["why"] = "[纠偏] " + why[:26]
            fixed["keep"].append(nm)
    with io.open(DEC, "w", encoding="utf-8") as f:
        for r in sorted(rows.values(), key=lambda x: -(x.get("uses") or 0)):
            f.write(json.dumps(r, ensure_ascii=False) + chr(10))
    print(json.dumps({"改判 link": len(fixed["link"]), "改判 keep": len(fixed["keep"]),
                      "drop 保留": len(fixed["unchanged"])}, ensure_ascii=False))
    print("改 keep 例：", fixed["keep"][:12])
    print("改 link 例：", fixed["link"][:8])
    return fixed


def apply_decisions(only_action=""):
    """执行决策。默认只处理 link（改指向，最安全）；create 需 --only create 显式指定。"""
    import tarfile
    from datetime import datetime

    decs = [d for d in load_decided().values() if d.get("action") in ("link", "create", "drop")]
    if only_action:
        decs = [d for d in decs if d["action"] == only_action]
    if not decs:
        print("没有可执行的决策")
        return

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    bak = os.path.join(HERE, "state", "audit", "vault_backup_%s.tar.gz" % stamp)
    with tarfile.open(bak, "w:gz") as t:
        t.add(VAULT, arcname="kb")
    print("已备份：%s（%.1f MB）" % (bak, os.path.getsize(bak) / 1e6))

    changed_files, rewrites = 0, 0
    for d in decs:
        nm, target = d["name"], (d.get("target") or "").strip()
        if d["action"] == "link" and target:
            pat = re.compile(r"\[\[" + re.escape(nm) + r"(\|[^\]]*)?\]\]")
            for dp, dn, fn in os.walk(VAULT):
                dn[:] = [x for x in dn if not x.startswith(".") and x not in
                         ("_raw", "_archive", "_index_backup_20260623", "_reflow_20261114",
                          "_ocr_qwen36", "_organize_20260925", "_inbox", "_translate",
                          "_reports", "_machine", "_scripts")]
                for f in fn:
                    if not f.endswith(".md"):
                        continue
                    p = os.path.join(dp, f)
                    try:
                        s = io.open(p, encoding="utf-8", errors="ignore").read()
                    except Exception:
                        continue
                    new = pat.sub(lambda m: "[[%s%s]]" % (target, m.group(1) or ""), s)
                    if new != s:
                        io.open(p, "w", encoding="utf-8", newline="").write(new)
                        changed_files += 1
                        rewrites += len(pat.findall(s))
    print("改了 %d 个文件 / %d 处链接" % (changed_files, rewrites))
    print("回滚：tar -xzf %s -C <目标>" % bak)


if __name__ == "__main__":
    asyncio.run(main())
