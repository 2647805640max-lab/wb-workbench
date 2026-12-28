#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""picture_logic.py —— 逻辑图像论的可执行落地（确定性，不经过模型）

为什么用 Obsidian vault 当基底
------------------------------------------------
维特根斯坦《逻辑哲学论》里，命题之所以能说事实，是因为命题与事实
**共有逻辑形式**：命题是事实的"图像"，图像的元素是对象，元素在图像里
的排列方式（配置）对应对象在事态里的排列方式。

普通 RAG 给的是"文本相似度"，它没有形式可比；而 vault 恰好自带形式：

    vault 里的东西          《逻辑哲学论》里的东西
    ----------------------  ----------------------------
    卡片的 type             对象的逻辑类型（concept/entity/source）
    卡片 title / 文件名     名称（名字必须有指称，否则无意义）
    ## 定义 / ## 要点 等    命题的槽位（形式的内部结构）
    [[wikilink]]            配置：对象之间的联系方式
    学科目录 / subject      命题所属的语言游戏
    updated / created       断言的有效时间

于是一个"命题"在这里可以写成**结构化的原子式**，由机器现场判定真假：

    EXISTS(全景敞视主义)              有指称吗（卡片存在吗）
    TYPE(全景敞视主义)=concept        类型对不对
    SLOT(全景敞视主义)∋定义           图像里有这个槽位吗
    LINK(全景敞视主义->规训权力)      两个对象在配置里相连吗
    DOMAIN(全景敞视主义)=哲学         属于哪个语言游戏

复合命题用真值函数组合：AND / OR / NOT / -> 。**复合命题的真值只由
原子命题的真值决定**，这就是"真值函数"的本义，也是它跟"模型再猜一遍"
的根本区别：同一个式子，任何时候跑，结论都一样。

四档真值（与 truth_check 对齐）
------------------------------------------------
    T  成立
    F  不成立
    U  无指称 / 无此槽位 / 无法判定（Tractatus: 无意义的命题不画像）
    X  矛盾（同一对象同时被断言为 A 和非 A）→ 必须报出，不许二选一

X 是**吸收元**：X AND 任何 = X。这是有意的偏离经典逻辑（经典里 F AND X = F），
理由：本系统是审计用的，输入端一旦自相矛盾，就不允许被一个 F 悄悄埋掉，
必须先暴露。需要经典语义时设 CLASSICAL=True。

用法
------------------------------------------------
    python picture_logic.py --stats
    python picture_logic.py -e "EXISTS(全景敞视主义) AND LINK(全景敞视主义->规训权力)"
    python picture_logic.py --picture 全景敞视主义
    python picture_logic.py --selftest
"""
import os
import re
import json
import sys

VAULT = os.environ.get("KB_ROOT", r"<KB_DIR>")
CLASSICAL = False          # False = X 吸收（审计口径）

SKIP_DIRS = {
    ".obsidian", "_archive", "_raw", "_reflow_20261114", "_ocr_qwen36",
    "_index_backup_20260623", "_organize_20260925", "_inbox",
    "_translate", "_scripts", "_reports", "00_Inbox", "memory", "_templates",
    "_machine", "__pycache__", ".git",
}

FM_KEYS_TYPE = ("type",)
FM_KEYS_DOMAIN = ("subject", "domain")
FM_KEYS_UPDATED = ("updated", "last_updated", "created")

_INDEX = None              # name -> object dict
_ALIAS = None              # lowercased alias -> canonical name
_DUP = None                # name -> [ {path,type} ] 同名多卡（矛盾来源）


# ---------------------------------------------------------------- 索引构建

def _parse_frontmatter(text):
    m = re.match(r"^---\r?\n(.*?)\r?\n---[ \t]*\r?\n?", text, re.S)
    if not m:
        return {}, text
    fm = {}
    for line in m.group(1).split("\n"):
        if ":" not in line or line.lstrip().startswith("#"):
            continue
        k, _, v = line.partition(":")
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and " " not in k:
            fm[k] = v
    return fm, text[m.end():]


def _unquote(v):
    if isinstance(v, str):
        return v.strip().strip('"').strip("'")
    return v


def build_index(root=None, refresh=False):
    """扫 vault，建 name -> {type, domain, slots, links, path, updated}"""
    global _INDEX, _ALIAS, _DUP
    if _INDEX is not None and not refresh:
        return _INDEX
    root = root or VAULT
    idx, alias, dup = {}, {}, {}
    for dp, dn, fn in os.walk(root):
        dn[:] = [d for d in dn if d not in SKIP_DIRS and not d.startswith(".")]
        for f in fn:
            if not f.endswith(".md"):
                continue
            path = os.path.join(dp, f)
            try:
                text = open(path, encoding="utf-8", errors="ignore").read()
            except Exception:
                continue
            fm, body = _parse_frontmatter(text)
            title = _unquote(fm.get("title")) or os.path.splitext(f)[0]
            typ = _unquote(fm.get("type"))
            dom = ""
            for k in FM_KEYS_DOMAIN:
                if fm.get(k):
                    dom = _unquote(fm[k])
                    break
            if not dom:
                rel = os.path.relpath(path, root).replace("\\", "/")
                dom = rel.split("/")[0] if "/" in rel else ""
            upd = ""
            for k in FM_KEYS_UPDATED:
                if fm.get(k):
                    upd = _unquote(fm[k])
                    break
            slots = [s.strip() for s in re.findall(r"^#{2,3}\s+(.+?)\s*$", body, re.M)]
            links = []
            for m in re.finditer(r"\[\[([^\]\|#]+)(?:[#\|][^\]]*)?\]\]", body):
                t = m.group(1).strip()
                if t and t not in links:
                    links.append(t)
            # 同一名字多份（redirect/备份）：正本优先
            name = title
            rel_norm = os.path.relpath(path, root).replace("\\", "/")
            dup.setdefault(name, []).append({"path": rel_norm, "type": typ, "_rel": rel_norm})
            prev = idx.get(name)
            is_stub = rel_norm.startswith("_stubs/")
            # 排序：正式卡 > 普通 > stub > redirect
            rank = (2 if typ and typ != "redirect" else 0) \
                 + (1 if "/concepts/" in rel_norm or "/entities/" in rel_norm else 0) \
                 - (5 if is_stub else 0)
            if prev is not None:
                if rank <= prev["_rank"]:
                    continue
            obj = {"name": name, "type": typ, "domain": dom, "slots": slots,
                   "links": links, "path": rel_norm,
                   "updated": upd, "stub": is_stub, "_rank": rank}
            idx[name] = obj
            alias[name.lower()] = name
            alias.setdefault("__norm__" + _norm_name(name), name)
            stem = os.path.splitext(f)[0]
            alias.setdefault(stem.lower(), name)
            alias.setdefault("__norm__" + _norm_name(stem), name)
            for a in re.split(r"[,;，；]", _unquote(fm.get("aliases", "")) or ""):
                a = a.strip()
                if a:
                    alias.setdefault(a.lower(), name)
    for n, o in idx.items():
        cs = dup.get(n) or []
        # 占位卡（redirect / stub）只是指针，不算"另一张内容卡"，不构成矛盾
        PH = {"redirect", "stub", "concept-stub", "", "(无type)"}
        real = [c for c in cs if (c["type"] or "") not in PH]
        o["collisions"] = [{"path": c["_rel"], "type": c["type"] or "(无type)"} for c in cs] if len(cs) > 1 else []
        o["conflicting"] = len({(c["type"] or "") for c in real}) > 1
    _INDEX, _ALIAS, _DUP = idx, alias, dup
    return idx


def resolve(name):
    """名称 -> 正本名（卡片名 / 文件名 / 别名 / 路径式链接），无指称返回 None"""
    build_index()
    name = (name or "").strip()
    if not name:
        return None
    if name in _INDEX:
        return name
    hit = _ALIAS.get(name.lower())
    if hit:
        return hit
    # 路径式链接：哲学/concepts/意识形态幻象 -> 取末段
    if "/" in name or "\\" in name:
        base = re.split(r"[/\\]", name)[-1].strip()
        if base in _INDEX:
            return base
        hit = _ALIAS.get(base.lower())
        if hit:
            return hit
    # 全角/半角括号、空白、间隔号归一（v1.0：2026-12-21 修「亚当·斯密（Adam Smith）」查不到）
    # 说明：解析阶段会把结构括号归一成半角，所以真实卡名里的全角括号必须在这里等价匹配。
    norm = _norm_name(name)
    hit = _ALIAS.get(("__norm__" + norm).lower())
    if hit:
        return hit
    for k, v in _INDEX.items():
        if _norm_name(k) == norm:
            return v["name"]
    return None


def _norm_name(s):
    return (re.sub(r"[\s·]+", "", str(s or ""))
            .replace("（", "(").replace("）", ")")
            .replace("＝", "=")).lower()


# ---------------------------------------------------------------- 多态真值状态（v1.0, 2026-12-21）
#
# 2026-12-21 实测：93 个图像原子只有 78.5% 对，错的 20 个全部是名字里带
# 半角/嵌套括号（如「米尔顿·弗里德曼 (Milton Friedman)」「甲 (乙 (丙))」）。
# 根因：旧 _tokenize 的 `[^()]*` 不能吃嵌套括号 → 整个原子被漏掉 → evaluate
# 没花掉任何 token，返回 T 却只判了空集（假真）。必须按**配对括号**扫描。
# 同时把 U 拆成 9 态（接入形式选择器用）：U_NOREF / U_UNPARSED / U_UNCOVERED /
# U_STALE / U_TIMEOUT（后三者由 truth_gate 层产出）。
GATE_STATES = ("T", "F", "X", "S", "U_NOREF", "U_UNPARSED", "U_UNCOVERED",
               "U_STALE", "U_TIMEOUT")


def _coarse(st):
    """多态状态 → 旧的粗粒度 T/F/U/X（对旧调用方兼容）。"""
    if st in ("T", "F", "X", "S"):
        return "T" if st == "S" else st
    return "U"


def _normalize_expr(s):
    """全角括号/等号归一 + 去掉首尾空白。只归一括号，不动名字里的字。"""
    if not isinstance(s, str):
        return ""
    return (s.replace("（", "(").replace("）", ")").replace("＝", "=")
             .replace("\u3000", " ").strip())


def _find_match(s, start):
    """s[start] == '(' → 返回配对 ')' 的下标（跳过引号内的括号/转义）。
    找不到返回 -1。支持嵌套与 Unicode 名字。"""
    depth = 0
    quote = ""
    i = start
    n = len(s)
    while i < n:
        c = s[i]
        if quote:
            if c == "\\" and i + 1 < n:
                i += 2
                continue
            if c == quote:
                quote = ""
        elif c in ('"', "'", "“", "「"):
            quote = {"“": "”", "「": "」"}.get(c, c)
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _find_quote_close(s, i):
    """引号是否闭合：用于判断配对是否在字符串里。"""
    q = s[i]
    end = {"“": "”", "「": "」"}.get(q, q)
    j = i + 1
    while j < len(s):
        if s[j] == "\\":
            j += 2
            continue
        if s[j] == end:
            return j
        j += 1
    return -1


_ATOM_HEAD = re.compile(r"^(EXISTS|TYPE|SLOT|LINK|DOMAIN)\s*\(", re.I | re.S)


def _split_atom(text):
    """把 `OP(含嵌套括号的名字)=值` 拆成 (op, arg, rhs)；格式不对返回 None。"""
    s = _normalize_expr(text)
    m = _ATOM_HEAD.match(s)
    if not m:
        return None
    op = m.group(1).upper()
    start = m.end() - 1
    close = _find_match(s, start)
    if close < 0:
        return None
    arg = s[start + 1:close].strip()
    rest = s[close + 1:].strip()
    rhs = ""
    if rest:
        if rest[0] != "=":
            return None
        rhs = rest[1:].strip()
    # 引号包裹的名字/值：去一层引号（保留名字内部括号）
    def _unq(v):
        v = (v or "").strip()
        if len(v) >= 2 and v[0] in ('"', "'", "“", "「") and v[-1] in ('"', "'", "”", "」"):
            return v[1:-1].strip()
        return v
    return op, _unq(arg), _unq(rhs)


# 多态原子：返回 (gate_state, evidence)。gate_state ∈
#   T/F/X / U_NOREF（无指称）/ U_UNPARSED（式子写坏）/ U_UNCOVERED（源里没这个字段）
def atom_eval_gate(text):
    s = _normalize_expr(text)
    parts = _split_atom(s)
    if not parts:
        return "U_UNPARSED", {"why": "不是可判定的原子式（括号/等号不配对或缺少字段）：%r" % s[:120]}
    op, arg, rhs = parts
    if not arg:
        return "U_UNPARSED", {"why": "%s 的括号里没有名字" % op}

    if op == "LINK":
        sep_used = None
        for sep in ("->", "→", "=>", ">", ","):
            if sep in arg:
                sep_used = sep
                break
        if sep_used is None:
            return "U_UNPARSED", {"why": "LINK 需要 A->B 两个名字（缺分隔符）"}
        a_raw, b_raw = arg.split(sep_used, 1)
        a_raw, b_raw = a_raw.strip(), b_raw.strip()
        if not a_raw or not b_raw:
            return "U_UNPARSED", {"why": "LINK 左右两端都要有名字"}
        a, b = resolve(a_raw), resolve(b_raw)
        if not a:
            return "U_NOREF", {"why": "左端无指称（vault 里没有这张卡片）", "missing": a_raw}
        if not b:
            return "U_NOREF", {"why": "右端无指称（vault 里没有这张卡片）", "missing": b_raw}
        obj = _INDEX[a]
        hit = [t for t in obj["links"] if resolve(t) == b]
        if hit:
            return "T", {"from": a, "to": b, "via": hit[0], "path": obj["path"]}
        rev = _INDEX.get(b)
        rev_hit = bool(rev and any(resolve(t) == a for t in rev["links"]))
        return "F", {"from": a, "to": b, "path": obj["path"],
                     "note": "正向无此 link" + ("；反向存在（无向连接）" if rev_hit else "")}

    name = resolve(arg)
    if not name:
        return "U_NOREF", {"why": "无指称：vault 里没有这张卡片", "missing": arg.strip()}
    obj = _INDEX[name]

    # 表达式残缺优先判 U_UNPARSED（不能因为对象同名多卡就先返回 X —— 式子本身没写全）
    if op in ("TYPE", "SLOT", "DOMAIN") and not rhs:
        return "U_UNPARSED", {"why": "%s 需要 = 期望值（式子残缺）" % op}

    # 形式类算子才受"同名多卡"影响：存在是真的（有指称），但"是什么类型"无唯一答案 → X
    if obj.get("conflicting") and op in ("TYPE", "SLOT", "DOMAIN"):
        return "X", {"name": name,
                     "why": "同一名字在 vault 里有多张类型不同的卡片，形式不唯一，无法唯一成像；须指明是哪张",
                     "collisions": obj["collisions"]}

    if op == "EXISTS":
        ev = {"name": name, "path": obj["path"], "type": obj["type"]}
        if obj.get("collisions"):
            ev["note"] = "同名有 %d 张卡，已取正本；要判类型/槽位须指明具体哪张" % len(obj["collisions"])
            ev["collisions"] = obj["collisions"]
        if obj.get("stub"):
            ev["note"] = "空壳卡：名字有指称，但内容未写（_stubs）——可当『存在』，不可当依据"
        return "T", ev
    if op == "TYPE":
        if not rhs:
            return "U_UNPARSED", {"why": "TYPE 需要 = 期望类型"}
        if not obj["type"]:
            return "U_UNCOVERED", {"name": name, "why": "该卡片没有 type 字段（源里未覆盖）"}
        ok = obj["type"].lower() == rhs.lower()
        return ("T" if ok else "F"), {"name": name, "type": obj["type"], "expected": rhs}
    if op == "SLOT":
        if not rhs:
            return "U_UNPARSED", {"why": "SLOT 需要 = 槽位名"}
        if not obj["slots"]:
            return "U_UNCOVERED", {"name": name, "why": "该卡片无任何标题槽位（空壳/未成形），形式无法比对",
                                   "stub": obj.get("stub", False)}
        hit = [s2 for s2 in obj["slots"] if rhs in s2]
        return ("T" if hit else "F"), {"name": name, "slots": obj["slots"], "expected": rhs}
    if op == "DOMAIN":
        if not rhs:
            return "U_UNPARSED", {"why": "DOMAIN 需要 = 期望学科"}
        if not obj["domain"]:
            return "U_UNCOVERED", {"name": name, "why": "无学科归属（源里未覆盖）"}
        ok = rhs and (rhs in obj["domain"])
        return ("T" if ok else "F"), {"name": name, "domain": obj["domain"], "expected": rhs}
    return "U_UNPARSED", {"why": "未知算子 %s" % op}


def atom_eval(text):
    """解析并判定单个原子式，返回 (粗粒度 T/F/U/X, 证据 dict)。

    兼容旧调用方：证据里同时带 gate_status（多态）。新代码用 atom_eval_gate。
    """
    st, ev = atom_eval_gate(text)
    ev = dict(ev or {})
    ev["gate_status"] = st
    return _coarse(st), ev


# ---------------------------------------------------------------- 真值函数

def tv_and(a, b):
    a, b = _coarse(a), _coarse(b)
    if "X" in (a, b):
        return "X" if not CLASSICAL or "F" not in (a, b) else "F"
    if "F" in (a, b):
        return "F"
    if "U" in (a, b):
        return "U"
    return "T"


def tv_or(a, b):
    a, b = _coarse(a), _coarse(b)
    if "X" in (a, b):
        return "X" if not CLASSICAL or "T" not in (a, b) else "T"
    if "T" in (a, b):
        return "T"
    if "U" in (a, b):
        return "U"
    return "F"


def tv_not(a):
    return {"T": "F", "F": "T", "U": "U", "X": "X"}[_coarse(a)]


def tv_impl(a, b):
    return tv_or(tv_not(a), b)


_BIN = {"AND": tv_and, "&&": tv_and, "&": tv_and,
        "OR": tv_or, "||": tv_or, "|": tv_or,
        "->": tv_impl, "→": tv_impl, "IMPLIES": tv_impl}


def _tokenize(s):
    """配对括号感知的 tokenizer（2026-12-21 重写）。

    旧版正则 `[A-Za-z]+\\s*\\([^()]*\\)` 遇到名字里的嵌套括号会整段漏掉，
    evaluate 于是「没花掉 token」→ 返回 T。新版：
      · 原子 = OP + 用 _find_match 找到的**配对的**括号内容（可嵌套、可含引号）；
      · `=rhs` 一直读到顶层布尔运算符 / 右括号 / 字符串结束；
      · 归一全角括号、等号；
      · 任何无法识别的残余 → ('BAD', 文本)，由 evaluate 返回 U_UNPARSED（不是 U 也不是 T）。
    """
    toks = []
    i, n = 0, len(s)
    kws = re.compile(r"(AND|OR|NOT|IMPLIES)\b", re.I)
    while i < n:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break
        c = s[i]
        if c == "(":
            toks.append("(")
            i += 1
            continue
        if c == ")":
            toks.append(")")
            i += 1
            continue
        two = s[i:i + 2]
        if two in ("->", "=>", "&&", "||"):
            toks.append(two)
            i += 2
            continue
        if c in ("→", "&", "|"):
            toks.append(c)
            i += 1
            continue
        m = kws.match(s, i)
        if m:
            toks.append(m.group(1).upper())
            i = m.end()
            continue
        m = _ATOM_HEAD.match(s[i:])
        if m:
            open_idx = i + m.end() - 1
            close = _find_match(s, open_idx)
            if close < 0:
                toks.append(("BAD", s[i:i + 80]))
                i = n
                continue
            j = close + 1
            while j < n and s[j].isspace():
                j += 1
            rhs = ""
            if j < n and s[j] == "=":
                j += 1
                while j < n and s[j].isspace():
                    j += 1
                rhs_start = j
                depth = 0
                quote = ""
                while j < n:
                    ch = s[j]
                    if quote:
                        if ch == "\\" and j + 1 < n:
                            j += 2
                            continue
                        if ch == quote:
                            quote = ""
                    elif ch in ('"', "'", "“", "「"):
                        quote = {"“": "”", "「": "」"}.get(ch, ch)
                    elif ch == "(":
                        depth += 1
                    elif ch == ")":
                        if depth == 0:
                            break
                        depth -= 1
                    elif depth == 0 and ch.isspace():
                        k = j
                        while k < n and s[k].isspace():
                            k += 1
                        if (k < n and (kws.match(s, k) or s[k:k + 2] in ("->", "=>", "&&", "||")
                                       or s[k] in ("→", "&", "|"))):
                            break
                    j += 1
                rhs = s[rhs_start:j].strip()
                atom_txt = s[i:close + 1] + (("=" + rhs) if rhs else "")
                toks.append(atom_txt)
                i = j
                continue
            toks.append(s[i:close + 1])
            i = close + 1
            continue
        # 无法识别：吃成一个 BAD 记号（后续 evaluate 返回 U_UNPARSED）
        k = i
        while k < n and not s[k].isspace() and s[k] not in "()":
            k += 1
        toks.append(("BAD", s[i:max(k, i + 1)]))
        i = max(k, i + 1)
    return toks


def _summary_gate(value, atoms):
    """复合式的多态摘要：值确定时取确定值；U 时按原子里的具体原因挑最可操作的。"""
    if value in ("T", "F", "X"):
        return value
    present = {a.get("gate_status") or "U" for a in atoms}
    for st in ("U_UNPARSED", "U_TIMEOUT", "U_NOREF", "U_UNCOVERED", "U_STALE", "S", "U"):
        if st in present:
            return st
    return "U_UNCOVERED"


def evaluate(expr):
    """递归下降求值：原子 / NOT / AND / OR / ->，返回真值与证据链。

    返回里同时有（v1.0）：
      · value       旧粗粒度 T/F/X/U（兼容 tools/bench）
      · gate_status 多态 T/F/X/U_NOREF/U_UNPARSED/U_UNCOVERED…
      · atoms[]     每个原子的 {atom, value, gate_status, evidence}
    解析失败 → ok=False, gate_status=U_UNPARSED（绝不返回 T）。
    """
    raw_expr = expr
    s = _normalize_expr(expr)
    if not s:
        return {"ok": False, "error": "空表达式", "expr": raw_expr,
                "gate_status": "U_UNPARSED", "value": None, "atoms": []}
    toks = _tokenize(s)
    bad = [t for t in toks if isinstance(t, tuple)]
    if bad:
        return {"ok": False, "error": "无法识别的内容：%r" % (bad[0][1][:80],),
                "expr": raw_expr, "gate_status": "U_UNPARSED", "value": None, "atoms": []}
    if not toks:
        return {"ok": False, "error": "没有可判定的记号", "expr": raw_expr,
                "gate_status": "U_UNPARSED", "value": None, "atoms": []}
    pos = [0]
    atoms = []

    def peek():
        return toks[pos[0]].upper() if pos[0] < len(toks) else None

    def take():
        if pos[0] >= len(toks):
            raise ValueError("意外结束：缺少操作数")
        t = toks[pos[0]]
        pos[0] += 1
        return t

    def parse_not():
        if peek() == "NOT":
            take()
            return tv_not(parse_not())
        return parse_primary()

    def parse_primary():
        if peek() == "(":
            take()
            v = parse_or()
            if peek() == ")":
                take()
            else:
                raise ValueError("括号没有闭合")
            return v
        raw = take()
        if raw == ")" or raw in _BIN or raw == "NOT":
            raise ValueError("这里应当是原子式，得到 %r" % raw)
        tv, ev = atom_eval_gate(raw)
        atoms.append({"atom": raw.strip(), "value": _coarse(tv),
                      "gate_status": tv, "evidence": ev})
        return tv

    def parse_and():
        v = parse_not()
        while peek() in ("AND", "&&", "&"):
            take()
            v = tv_and(v, parse_not())
        return v

    def parse_or():
        v = parse_and()
        while peek() in ("OR", "||", "|", "->", "→", "IMPLIES"):
            op = take().upper()
            fn = _BIN.get(op, tv_or)
            v = fn(v, parse_and())
        return v

    try:
        val = _coarse(parse_or())
    except Exception as e:
        return {"ok": False, "error": "解析失败：%s" % e, "expr": raw_expr,
                "gate_status": "U_UNPARSED", "value": None, "atoms": atoms}
    if pos[0] < len(toks):
        return {"ok": False, "error": "多余记号：%s" % (toks[pos[0]:],),
                "expr": raw_expr, "gate_status": "U_UNPARSED", "value": None,
                "atoms": atoms}
    if peek() == ")":
        return {"ok": False, "error": "多余的右括号", "expr": raw_expr,
                "gate_status": "U_UNPARSED", "value": None, "atoms": atoms}
    meaning = {"T": "成立，图像与实在相符",
               "F": "不成立，图像与实在不符",
               "U": "无指称/无槽位 → 该命题不成像（无意义），不能当依据",
               "X": "矛盾：同一对象被同时断言为 A 与非 A，必须报出"}
    return {"ok": True, "expr": raw_expr, "value": val,
            "gate_status": _summary_gate(val, atoms),
            "meaning": meaning[val], "atoms": atoms}


# ---------------------------------------------------------------- 图像投影

def picture(name):
    """把一个对象投影成"图像"：元素（对象）+ 配置（关系）+ 形式（槽位）"""
    n = resolve(name)
    if not n:
        return {"ok": False, "error": "无指称：%r 在 vault 里不存在" % name,
                "meaning": "无名称即无对象；这样的命题不画像"}
    o = _INDEX[n]
    objects, config = [], []
    for t in o["links"]:
        r = resolve(t)
        objects.append({"name": r or t, "type": _INDEX[r]["type"] if r else "",
                        "dangling": r is None})
        config.append({"from": n, "rel": "links_to", "to": r or t})
    return {"ok": True, "form": {"type": o["type"], "slots": o["slots"],
                                 "domain": o["domain"], "updated": o["updated"]},
            "objects": objects, "config": config, "path": o["path"],
            "note": "对象=名称所指；配置=wikilink 排列；dangling=True 表示该名字在 vault 里无指称"}


# ---------------------------------------------------------------- 自检

def selftest():
    build_index(refresh=True)
    print("索引对象数: %d" % len(_INDEX))
    cases = []

    # 1 单原子：有指称
    cases.append(("EXISTS(全景敞视主义)", "T"))
    # 2 无指称 -> U（无意义，不是假）
    cases.append(("EXISTS(不存在的概念ABCXYZ)", "U"))
    # 3 类型
    cases.append(("TYPE(全景敞视主义)=concept", "T"))
    cases.append(("TYPE(全景敞视主义)=source", "F"))
    # 4 槽位
    cases.append(("SLOT(全景敞视主义)=定义", "T"))
    cases.append(("SLOT(全景敞视主义)=参考文献", "F"))
    # 5 配置（有向 link）
    cases.append(("LINK(全景敞视主义->规训权力)", "T"))
    # 6 组合：AND
    cases.append(("EXISTS(全景敞视主义) AND TYPE(全景敞视主义)=concept", "T"))
    cases.append(("EXISTS(全景敞视主义) AND TYPE(全景敞视主义)=source", "F"))
    # 7 无指称参与 AND -> U（不是 F）
    cases.append(("EXISTS(全景敞视主义) AND EXISTS(不存在的概念ABCXYZ)", "U"))
    # 8 NOT
    cases.append(("NOT TYPE(全景敞视主义)=source", "T"))
    # 9 矛盾式：A 且非 A -> 组合出 F？不，这里给 X 版见下
    cases.append(("TYPE(全景敞视主义)=concept AND NOT TYPE(全景敞视主义)=concept", "F"))

    ok = 0
    for expr, want in cases:
        r = evaluate(expr)
        got = r.get("value")
        flag = "PASS" if got == want else "FAIL"
        ok += got == want
        print("  [%s] %-62s 期望 %s 实得 %s" % (flag, expr[:62], want, got))

    # ---- 夹具：把四档都钉死在合成小库上（不依赖真实 vault 内容） ----
    import io, tempfile, shutil as _sh

    fx = tempfile.mkdtemp(prefix="pl_fx_")
    try:
        def w(rel, text):
            p = os.path.join(fx, rel)
            os.makedirs(os.path.dirname(p), exist_ok=True)
            io.open(p, "w", encoding="utf-8").write(text)

        def fm(t, title):
            return "---\ntype: " + t + "\ntitle: " + title + "\nsubject: 哲学\n---\n\n"

        # 同名两卡、类型不同 -> 形式不唯一
        w("哲学/concepts/甲概念.md",
          fm("concept", "甲概念") + "# 甲概念\n\n## 定义\n\n甲。\n\n## 要点\n\n见[[乙概念]]\n")
        w("哲学/sources/甲概念.md",
          fm("source", "甲概念") + "# 甲概念\n\n正文\n")
        # 正常卡
        w("哲学/concepts/乙概念.md",
          fm("concept", "乙概念") + "# 乙概念\n\n## 定义\n\n乙。\n")
        # 空壳卡：有名字，无内容
        w("_stubs/丙概念.md", fm("redirect", "丙概念"))
        # v1.0 解析回归：名字带半角/嵌套/全角括号（2026-12-21 实测错的 20 个全是这类）
        w("哲学/concepts/甲 (乙 (丙)).md",
          fm("concept", "甲 (乙 (丙))") + "# 甲 (乙 (丙))\n\n## 定义\n\n嵌套括号。\n")
        w("哲学/concepts/丁 （戊 （己））.md",
          fm("source", "丁 （戊 （己））") + "# 丁\n\n正文\n")

        build_index(root=fx, refresh=True)

        fx_cases = [
            # ---- v1.0 括号回归（期望值都是粗粒度 value；gate_status 另验）----
            ("EXISTS(甲 (乙 (丙)))", "T"),
            ("TYPE(甲 (乙 (丙)))=concept", "T"),
            ("SLOT(甲 (乙 (丙)))=定义", "T"),
            ("NOT EXISTS(甲 (乙 (丙)))", "F"),
            ("EXISTS(甲 (乙 (丙))) AND EXISTS(乙概念)", "T"),
            ("EXISTS(甲 （乙 （丙））)", "T"),
            ("TYPE(丁 （戊 （己））)=source", "T"),
            ("LINK(甲 (乙 (丙))->乙概念)", "F"),
            ("EXISTS(甲 (乙 (丙))", None),
            ("EXISTS(甲 (乙 (丙))) AND", None),
            ("TYPE(甲 (乙 (丙)))", "U"),
            ("EXISTS(甲概念)", "T"),
            ("TYPE(甲概念)=concept", "X"),
            ("SLOT(甲概念)=定义", "X"),
            ("TYPE(乙概念)=concept", "T"),
            ("SLOT(乙概念)=定义", "T"),
            ("LINK(甲概念->乙概念)", "T"),
            ("DOMAIN(乙概念)=哲学", "T"),
            ("EXISTS(丙概念)", "T"),
            ("SLOT(丙概念)=定义", "U"),
            ("EXISTS(子虚乌有)", "U"),
            ("EXISTS(子虚乌有) AND EXISTS(乙概念)", "U"),
            ("TYPE(甲概念)=concept AND EXISTS(乙概念)", "X"),
            ("TYPE(甲概念)=concept OR EXISTS(子虚乌有)", "X"),
            ("NOT TYPE(甲概念)=concept", "X"),
        ]
        nf = 0
        for expr, want in fx_cases:
            got = evaluate(expr).get("value")
            flag = "PASS" if got == want else "FAIL"
            nf += got == want
            print("  [%s] %-44s 期望 %s 实得 %s" % (flag, expr, want, got))
        print("  夹具自检: %d/%d PASS" % (nf, len(fx_cases)))
        ok += nf
        cases = cases + fx_cases
    finally:
        _sh.rmtree(fx, ignore_errors=True)
        build_index(refresh=True)

    # X 吸收：人为构造矛盾输入
    print("\n真值表（X 吸收模式）:")
    for a in ("T", "F", "U", "X"):
        for b in ("T", "F", "U", "X"):
            print("    AND(%s,%s)=%s  OR(%s,%s)=%s" % (a, b, tv_and(a, b), a, b, tv_or(a, b)))
    assert tv_and("F", "X") == "X", "X 必须吸收 F"
    print("\n自检: %d/%d PASS" % (ok, len(cases)))
    return ok == len(cases)


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] == "--selftest":
        sys.exit(0 if selftest() else 1)
    if a[0] == "--stats":
        idx = build_index()
        from collections import Counter
        c = Counter(o["type"] or "(无type)" for o in idx.values())
        d = Counter(o["domain"] for o in idx.values())
        dangling = sum(1 for o in idx.values() for t in o["links"] if not resolve(t))
        links = sum(len(o["links"]) for o in idx.values())
        print(json.dumps({"objects": len(idx), "by_type": c.most_common(),
                          "by_domain": d.most_common(12),
                          "links_total": links, "links_dangling": dangling},
                         ensure_ascii=False, indent=1))
        sys.exit(0)
    if a[0] == "--picture":
        print(json.dumps(picture(" ".join(a[1:])), ensure_ascii=False, indent=1))
        sys.exit(0)
    if a[0] in ("-e", "--eval"):
        r = evaluate(" ".join(a[1:]))
        print(json.dumps(r, ensure_ascii=False, indent=1))
        sys.exit(0 if r.get("ok") else 1)
    print(__doc__)
