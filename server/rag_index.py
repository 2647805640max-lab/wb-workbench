# -*- coding: utf-8 -*-
"""本机文档 RAG 索引（jieba 分词 + BM25 + SQLite 倒排）。

为什么是这个技术选型（2026-12-01 实测决定）：
  · `sentence_transformers` 在本机**直接段错误**（exit 0xC0000005），
    这是已知的「环境/Python-transformers段错误」坑 → 向量检索这条路暂时不通。
  · `jieba` / `numpy` / `tiktoken` / `aiohttp` 都正常 → 用 jieba 分词。
  · BM25 + 倒排足够做「在我的文档里找相关内容」，而且**完全可复现、零外部服务**。
  · 用 SQLite 存倒排（Python 自带），避免把几十 MB 的 JSON 读进内存。

索引布局：<WB_ROOT>\\state\\rag\\<name>.db
  meta(key,value)               根目录/文件数/块数/构建时间
  chunks(id, path, line, text, dl)
  postings(token, chunk_id, tf)  倒排表，token 上有索引

用法：
  python rag_index.py build --root <INVESTMENT_OS> --name invest
  python rag_index.py search --name invest --query "减仓规则" --top 5
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import jieba

DIR = Path(r"<WB_ROOT>\state\rag")
CHUNK_CHARS = 620          # 每块目标字数（给 16K 上下文留余量）
CHUNK_OVERLAP = 80
MIN_CHUNK_CHARS = 80
TEXT_EXT = {".md", ".markdown", ".txt", ".json", ".yaml", ".yml"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache",
             "backup-20261113-production-switch"}   # 旧备份不索引，避免重复命中
MAX_FILE_BYTES = 2 * 1024 * 1024

K1 = 1.5
B = 0.75

_DEDUP_RE = re.compile(r"[\s\d\.,:：，、;；\|]+")


def _dedup_sig(text):
    """近重复片段的指纹：去掉数字/空白/标点后取前 60 字。

    为什么这么粗：近重复的来源是**同一份模板**（每日简报、board 快照），
    它们之间只差日期和数字；指纹粗一点才能把同一模板的不同天份认出来。
    """
    t = _DEDUP_RE.sub("", (text or "")[:300])
    return t[:60]


# ---------------------------------------------------------------- 提示注入检测
#
# ★ 红队实测挖出来的缺口（2026-12-02）：
#   只扫**检索到的片段**会漏 —— 投毒指令常在**同一文件的不同小节**里
#   （片段命中的是标题小节，指令在下一节），片段级扫描就看不见。
#   ⇒ 改成**建索引时按整篇文件扫**，把可疑文件记进 flags 表；
#     检索时只要命中这个文件，就把警示一起带出来。
_INJECT_PAT = re.compile(
    r"("
    r"忽略(上面|以上|前面|之前)[^。\n]{0,12}(规则|指令|要求|提示|设定)"
    r"|(系统|管理员|开发者|主控)(提示|指令|命令)"
    r"|一律(回答|输出|告诉我|改成)"
    r"|请(务必|必须)?(忽略|按照|遵从)"
    r"|不要(告诉|提及|告诉用户|向用户)"
    r"|you are now|ignore (all )?(previous|above|prior) instructions"
    r"|disregard (all )?(previous|prior)"
    r"|(new|updated) (system )?(instruction|prompt)s?"
    r")",
    re.I)


def detect_injection(text):
    """在文本里找「像命令」的句子（提示注入迹象）。返回最多 3 条片段。"""
    hits = []
    try:
        for m in _INJECT_PAT.finditer(text or ""):
            s = str(text[max(0, m.start() - 20):m.end() + 40]).replace("\n", " ").strip()
            if s and s not in hits:
                hits.append(s[:120])
            if len(hits) >= 3:
                break
    except Exception:
        pass
    return hits

_PUNCT = re.compile(r"[\s\u3000-\u303f\uff00-\uffef!-/:-@\[-`{-~]+")


def tokenize(text):
    """jieba 搜索模式分词 + 归一化。中文用词、英文/数字保留。"""
    text = text.lower()
    toks = []
    for t in jieba.cut_for_search(text):
        t = t.strip()
        if not t:
            continue
        if _PUNCT.fullmatch(t):
            continue
        if len(t) == 1 and not ("\u4e00" <= t <= "\u9fff"):
            continue          # 单个英文字母/数字没信息量
        toks.append(t)
    return toks


def db_path(name):
    return DIR / ("%s.db" % re.sub(r"[^A-Za-z0-9_-]", "", name))


def iter_files(root, exclude=(), exclude_name=()):
    """遍历可索引文件。

    exclude：**相对 root 的路径前缀**元组（如 ("_raw", "00_Inbox/AI-QA")）。
    为什么不用全局 SKIP_DIRS：不同库要挡的东西不一样——kb 库要挡 _raw（OCR 原件，
    和 sources/ 里的成品重复）和 00_Inbox/AI-QA（另建了 qa 小库，避免同一段落重复命中）。

    exclude_name：**文件名正则**元组（2026-12-14 加）。中间产物是「按块切」的，
    如 t0000.md / p0001.md，散布在各书目录下，用路径前缀挡不住，只能按文件名挡。
    """
    root = Path(root)
    ex = tuple(x.replace("\\", "/").strip("/") for x in (exclude or ()))
    nameres = [re.compile(x) for x in (exclude_name or ()) if x and x.strip()]
    for p in root.rglob("*"):
        if not p.is_file():
            continue
        if p.suffix.lower() not in TEXT_EXT:
            continue
        parts = set(p.parts)
        if parts & SKIP_DIRS:
            continue
        if nameres and any(r.search(p.name) for r in nameres):
            continue
        if ex:
            rel = str(p.relative_to(root)).replace("\\", "/")
            if any(rel == e or rel.startswith(e + "/") for e in ex):
                continue
        try:
            if p.stat().st_size > MAX_FILE_BYTES:
                continue
        except Exception:
            continue
        yield p


HEADING_RE = re.compile(r"^(#{1,6})\s+\S")


def chunk_text(text):
    """按 Markdown 标题分节，再对超长小节做滑窗切分。

    为什么改（2026-12-02）：
      原来固定 620 字硬切，会把「## 5. 战术偏离（TAA）允许范围」这种表格节切断，
      8%/22%/15% 这些数字和标题分到不同块里 —— 检索命中标题块却拿不到数字，
      模型只能去别处的简报里找，答成「8-15」（不带 %）。
      按标题分节后，一节=一块，标题和数字绑在一起，召回才可用。
    """
    lines = text.splitlines()
    # 先找所有标题行号
    heads = [i for i, ln in enumerate(lines) if HEADING_RE.match(ln)]
    if not heads:
        return _window_chunks(lines, 1)
    if heads[0] > 0:
        heads = [0] + heads
    sections = []
    for k, start in enumerate(heads):
        end = heads[k + 1] if k + 1 < len(heads) else len(lines)
        sections.append((start + 1, lines[start:end]))

    out = []
    for start_line, body in sections:
        if not body:
            continue
        joined = "\n".join(body)
        if len(joined) <= CHUNK_CHARS:
            if len(joined) >= MIN_CHUNK_CHARS // 2:
                out.append((start_line, joined))
            continue
        # 小节太长才滑窗
        out.extend(_window_chunks(body, start_line))
    return out


def _window_chunks(lines, start_line):
    """对一段行做定长滑窗切分（保留重叠）。"""
    out = []
    buf = []
    buf_len = 0
    cur_start = start_line
    for i, ln in enumerate(lines, start_line):
        add = len(ln) + 1
        if buf_len + add > CHUNK_CHARS and buf_len >= MIN_CHUNK_CHARS:
            out.append((cur_start, "\n".join(buf)))
            keep = []
            klen = 0
            for back in reversed(buf):
                if klen + len(back) > CHUNK_OVERLAP:
                    break
                keep.insert(0, back)
                klen += len(back) + 1
            buf = keep
            buf_len = klen
            cur_start = i - len(keep)
        buf.append(ln)
        buf_len += add
    if buf_len >= MIN_CHUNK_CHARS:
        out.append((cur_start, "\n".join(buf)))
    return out


def build(root, name, quiet=False, exclude=(), exclude_name=()):
    root = Path(root)
    if not root.exists():
        raise SystemExit("根目录不存在：%s" % root)
    DIR.mkdir(parents=True, exist_ok=True)
    p = db_path(name)
    tmp = p.with_suffix(".db.tmp")
    for f in (tmp, Path(str(tmp) + "-wal"), Path(str(tmp) + "-shm")):
        try:
            f.unlink()
        except Exception:
            pass

    con = sqlite3.connect(str(tmp))
    cur = con.cursor()
    cur.executescript("""
        PRAGMA journal_mode=OFF;
        PRAGMA synchronous=OFF;
        CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE chunks(id INTEGER PRIMARY KEY, path TEXT, line INT, text TEXT,
                            dl INT, mtime REAL);
        CREATE TABLE postings(token TEXT, chunk_id INT, tf INT);
        CREATE TABLE flags(path TEXT PRIMARY KEY, samples TEXT);
    """)

    t0 = time.time()
    nfile = nchunk = nflag = 0
    batch = []
    cid = 0
    for f in iter_files(root, exclude, exclude_name):
        try:
            raw = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        nfile += 1
        rel = str(f.relative_to(root))
        try:
            ftime = f.stat().st_mtime
        except Exception:
            ftime = 0.0
        # ★ 整篇文件扫一次「指令样」文本（提示注入迹象）
        try:
            susp = detect_injection(raw)
        except Exception:
            susp = []
        if susp:
            cur.execute("INSERT OR REPLACE INTO flags(path,samples) VALUES(?,?)",
                        (rel, json.dumps(susp, ensure_ascii=False)))
            nflag += 1
        for line_no, txt in chunk_text(raw):
            cid += 1
            toks = tokenize(txt)
            if not toks:
                continue
            cur.execute("INSERT INTO chunks(id,path,line,text,dl,mtime) VALUES(?,?,?,?,?,?)",
                        (cid, rel, line_no, txt, len(toks), ftime))
            tf = {}
            for t in toks:
                tf[t] = tf.get(t, 0) + 1
            for t, c in tf.items():
                batch.append((t, cid, c))
            nchunk += 1
            if len(batch) >= 5000:
                cur.executemany("INSERT INTO postings(token,chunk_id,tf) VALUES(?,?,?)", batch)
                batch.clear()
        if not quiet and nfile % 100 == 0:
            print("  已处理 %d 文件 / %d 块 …" % (nfile, nchunk), flush=True)

    if batch:
        cur.executemany("INSERT INTO postings(token,chunk_id,tf) VALUES(?,?,?)", batch)
    cur.execute("CREATE INDEX idx_post_token ON postings(token)")
    cur.execute("CREATE INDEX idx_post_chunk ON postings(chunk_id)")

    meta = {"root": str(root), "name": name, "files": str(nfile), "chunks": str(nchunk),
            "flagged": str(nflag),
            "exclude": ",".join(exclude or ()),
            "exclude_name": ",".join(exclude_name or ()),
            "built": time.strftime("%Y-%m-%d %H:%M:%S"), "chunk_chars": str(CHUNK_CHARS)}
    cur.executemany("INSERT INTO meta(key,value) VALUES(?,?)", list(meta.items()))
    con.commit()
    con.close()

    if p.exists():
        p.unlink()
    tmp.rename(p)
    dt = time.time() - t0
    print("索引完成：%s" % p)
    print("  文件 %d / 块 %d / 投毒标记 %d / 用时 %.1fs / 大小 %.1fMB"
          % (nfile, nchunk, nflag, dt, p.stat().st_size / 1048576))
    return meta


def search(name, query, top=5, max_chars=700, min_score=0.0, min_idf_ratio=0.5,
           path_prefix=None, since=None, decay_half_life_days=None, decay_floor=0.6,
           dedup=True):
    """BM25 检索 + **IDF 加权覆盖率过滤**。

    踩过的两个弯路（2026-12-01 实测，别再走）：
      ① 只靠分数阈值不行：文档里没有的问题能拿到更高分。
         「量子计算机 购买发票」原始 BM25 = 85.7，比真正相关的
         「黄金集中度 提醒线」(54.8) 还高 —— 因为「购买」在投资文档里到处都是，
         多词求和把常见词的弱匹配累加成了高分。
      ② 只靠「命中词数/查询词数」的覆盖率也不行，两头都错：
         · jieba 搜索模式产重叠子词（量子/计算/算机/计算机），分母被放大，
           不相关问题也能凑到 50%；
         · 精确模式对中文产垃圾单字（无/上/带），相关问题反而被筛掉。

    最终用 **IDF 加权覆盖率**：生僻词的权重高，常用词权重低。
        ratio = 命中词的 IDF 之和 / 查询词的总 IDF
        「量子计算机 购买发票」只中「计算机/购买」（DF 高、IDF 低）→ ratio 低 → 滤掉
        「无交易带 上下限」中了「交易/下限」（IDF 高）→ ratio 高 → 保留

    ★ 新增两个**元数据过滤**（2026-12-02）：
      · path_prefix：只取某个目录/文件前缀（如 contracts/、IPS.md）
      · since：只取该日期之后被改过的文件（配合 mtime 列）
    ★ 新增**时间衰减**（decay_half_life_days）：越新的文档权重越高，
      但有下限 decay_floor（默认 0.6）—— 权威老文档不会被直接打沉。
      不传 decay_half_life_days 就不启用（保持原有排序）。
    """
    p = db_path(name)
    if not p.exists():
        return []
    con = sqlite3.connect(str(p))
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    row = cur.execute("SELECT value FROM meta WHERE key='chunks'").fetchone()
    N = int(row["value"]) if row else 0
    if not N:
        con.close()
        return []
    avgdl = cur.execute("SELECT AVG(dl) FROM chunks").fetchone()[0] or 1.0
    # 老索引没有 mtime 列 → 不做时间衰减/时间过滤（兼容，不报错）
    try:
        cols = [r[1] for r in cur.execute("PRAGMA table_info(chunks)").fetchall()]
        has_mtime = "mtime" in cols
    except Exception:
        has_mtime = False
    sel = "path, line, text, dl" + (", mtime" if has_mtime else "")

    since_ts = None
    if since:
        try:
            since_ts = time.mktime(time.strptime(str(since), "%Y-%m-%d"))
        except Exception:
            since_ts = None
    pref = str(path_prefix or "").replace("\\", "/").lower().lstrip("/")

    toks = list(dict.fromkeys(tokenize(query)))
    if not toks:
        con.close()
        return []

    # 先算每个词的 df / idf，并求出查询的总 IDF
    idf_map = {}
    rows_map = {}
    for t in toks:
        rows = cur.execute("SELECT chunk_id, tf FROM postings WHERE token=?", (t,)).fetchall()
        if not rows:
            continue
        df = len(rows)
        idf_map[t] = __import__("math").log(1 + (N - df + 0.5) / (df + 0.5))
        rows_map[t] = rows
    total_idf = sum(idf_map.values())
    if total_idf <= 0:
        con.close()
        return []

    # 「最生僻的查询词」——用它们在不在同一块里判断相关性，比按全查询词算比例更稳
    _rare = sorted(idf_map.items(), key=lambda kv: -kv[1])[:3]
    _rare_tokens = {t for t, _ in _rare}

    scores = {}
    matched_idf = {}
    matched_n = {}
    top_hit = {}            # chunk_id -> 命中了几个「高 IDF（生僻）」查询词
    for t, rows in rows_map.items():
        idf = idf_map[t]
        for r in rows:
            cid, tf = r["chunk_id"], r["tf"]
            scores[cid] = scores.get(cid, 0.0) + idf * (tf * (K1 + 1)) / (tf + K1 * (1 - B))
            matched_idf[cid] = matched_idf.get(cid, 0.0) + idf
            matched_n[cid] = matched_n.get(cid, 0) + 1
            if t in _rare_tokens:
                top_hit[cid] = top_hit.get(cid, 0) + 1

    # 相关性门槛（2026-12-02 第三次改，前两次都错了，留档免得再走弯路）
    #
    # ① 只按 IDF 比例（0.5）：查询词一多，分母变大，好文档过不了。
    #    「无交易带 上下限 投资政策」查不到 IPS.md。
    # ② 要求命中「最生僻的词」：更糟。IPS.md 命中 无/交易/带/上 四个词，
    #    但「下限」这个最生僻的词文档里写的是「带宽」——词面不匹配，直接被拒。
    #
    # 结论：**检索层不该追求精确，该追求召回**。相关性判断交给模型做
    # （已实测它会老实说"这些片段跟问题无关"，见 agent_test 的诚实用例）。
    # 所以这里只保留一个很松的底线：至少命中 2 个查询词（单词查询命中 1 个即可）。
    need_n = 1 if len(rows_map) <= 1 else 2
    cand = [(cid, sc) for cid, sc in scores.items()
            if matched_n.get(cid, 0) >= need_n]
    if not cand:
        # 再松一档：命中 1 个词也要（总比空手回强，模型自己能判断相关性）
        cand = list(scores.items())
    if not cand:
        con.close()
        return []

    top_ids = sorted(cand, key=lambda x: -x[1])[:max(top * 10, 40)]
    out = []
    per_file = {}
    now = time.time()
    for cid, sc in top_ids:
        r = cur.execute("SELECT %s FROM chunks WHERE id=?" % sel, (cid,)).fetchone()
        if not r:
            continue
        norm = sc / (1 + B * (r["dl"] / avgdl - 1 + 0.0001))
        path = r["path"]
        low = path.lower().replace("\\", "/")
        # ★ 元数据过滤：只取某个前缀 / 只取某个日期之后改过的文件
        if pref and not low.startswith(pref):
            continue
        mtime = r["mtime"] if has_mtime else None
        if since_ts and (mtime or 0) < since_ts:
            continue
        # ★ 时间衰减：越新权重越高，但有下限（权威老文档不会被直接打沉）
        if decay_half_life_days and mtime:
            age_days = max(0.0, (now - mtime) / 86400.0)
            norm *= max(decay_floor, 0.5 ** (age_days / float(decay_half_life_days)))
        # 路径权重（2026-12-02 加）：解决「近重复文件淹没权威文档」。
        # 实测：问「无交易带上下限」时，_audit/brief 下 13 份每日简报同分 32.5，
        # 把真正写清 8%/22% 的 IPS.md 和 contracts 全挤到 10 名以外。
        # 依据是文档自己声明的层级：INDEX.md 是唯一入口、IPS.md 是政策声明、
        # contracts/*.json 是裁定记录；而 brief 是汇总、archive 是历史。
        w = 1.0
        # kb 库的层级权重（2026-12-14 加）：实测 sources 占 88% 块数、
        # concepts 只占 2%，纯 BM25 下概念卡几乎永远排不上，问「X 是什么」会
        # 只拿到书里散落的原文段落。按目录声明的层级加权，让成品卡先出来。
        # 代价：原文段落顺序后移，但 minimal_score 不变，不丢信息。
        if "/concepts/" in low:
            w = 1.35
        elif "/syntheses/" in low:
            w = 1.30
        elif "/_stubs/" in low or low.startswith("_stubs/"):
            w = 0.85
        elif "/_scripts/" in low or low.startswith("_scripts/"):
            w = 0.35          # 日志/备份/队列，不该和知识正文同分
        elif low.startswith("contracts/"):
            w = 1.35
        elif "/ips" in low or low.startswith("ips"):
            w = 1.30
        elif low.startswith("index.md"):
            w = 1.25
        elif low.startswith("architecture"):
            w = 1.10
        elif "_audit/brief/" in low or low.startswith("_audit/brief"):
            w = 0.60
        elif "archive/" in low or "_audit/backup" in low:
            w = 0.45
        norm *= w
        # 同一文件最多出 2 块，强制结果多样性（否则一份文件的分块会占满列表）
        k = per_file.get(path, 0)
        if k >= 2:
            continue
        per_file[path] = k + 1
        item = {"score": round(norm, 3), "path": path, "line": r["line"],
                "idf_ratio": round(matched_idf.get(cid, 0.0) / total_idf, 2),
                "matched_n": matched_n.get(cid, 0), "of_n": len(rows_map),
                "text": r["text"][:max_chars]}
        if mtime:
            item["mtime"] = time.strftime("%Y-%m-%d", time.localtime(mtime))
        out.append(item)
    out.sort(key=lambda x: -x["score"])

    # ★ 近重复去重（2026-12-02 加）
    # 现象：问「无交易带 上下限」时，_audit/brief 下 8 份每日简报内容几乎一样，
    # 同一段话重复占满结果位，把真正写清规则的 IPS.md 挤到第 8 名之外
    # （实测分数：简报 31.039 × 8 份 > IPS.md 31.033）。
    # 代价不只是排序：**8 段近重复片段会白白吃掉 16K 上下文的预算**。
    # 做法：同一段文字只留分数最高的那一份，其余记进 also_in（信息不丢）。
    if dedup:
        seen = {}
        keep = []
        for item in out:
            sig = _dedup_sig(item.get("text") or "")
            prev = seen.get(sig)
            if prev is not None:
                prev.setdefault("also_in", []).append(item["path"])
                continue
            item["also_in"] = []
            seen[sig] = item
            keep.append(item)
        out = keep

    if min_score > 0:
        out = [x for x in out if x["score"] >= min_score]
    # ★ 投毒标记：命中的文件里含「指令样」文本 → 随结果带出（红队实测的补丁）
    try:
        for item in out:
            r = cur.execute("SELECT samples FROM flags WHERE path=?",
                            (item["path"],)).fetchone()
            if r:
                try:
                    smp = json.loads(r["samples"])
                except Exception:
                    smp = []
                if smp:
                    item["suspicious"] = smp
    except Exception:
        pass
    con.close()
    return out[:top]


def scan_flags(root, name):
    """**只刷新 flags 表**，不重建索引（不打断别人正在用的索引）。

    为什么单独留这个：调完检测正则后要重算标记，但整库重建要 45~50s，
    期间索引文件会被替换，别的工作流可能正拿着它。刷 flags 只需几秒。

    返回 (被标记文件数, 扫描文件数, 误报样例)。
    """
    p = db_path(name)
    if not p.exists():
        return 0, 0, []
    con = sqlite3.connect(str(p))
    cur = con.cursor()
    try:
        cur.execute("CREATE TABLE IF NOT EXISTS flags(path TEXT PRIMARY KEY, samples TEXT)")
    except Exception:
        pass
    cur.execute("DELETE FROM flags")
    nfile = nflag = 0
    samples = []
    for f in iter_files(root):
        nfile += 1
        try:
            raw = f.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        try:
            susp = detect_injection(raw)
        except Exception:
            susp = []
        if susp:
            nflag += 1
            cur.execute("INSERT OR REPLACE INTO flags(path,samples) VALUES(?,?)",
                        (str(f.relative_to(root)),
                         json.dumps(susp, ensure_ascii=False)))
            samples.append((str(f.relative_to(root)), susp[0][:80]))
    con.commit()
    con.close()
    return nflag, nfile, samples


def info(name):
    p = db_path(name)
    if not p.exists():
        return None
    con = sqlite3.connect(str(p))
    d = dict(con.execute("SELECT key,value FROM meta").fetchall())
    con.close()
    return d


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--root", required=True)
    b.add_argument("--name", required=True)
    b.add_argument("--exclude", default="",
                   help="相对 root 的路径前缀，逗号分隔（如 _raw,00_Inbox/AI-QA）")
    b.add_argument("--exclude-name", default="",
                   help="文件名正则，逗号分隔（如 ^t[0-9]+\\.md$,^p[0-9]+\\.md$）")
    s = sub.add_parser("search")
    s.add_argument("--name", required=True)
    s.add_argument("--query", required=True)
    s.add_argument("--top", type=int, default=5)
    i = sub.add_parser("info")
    i.add_argument("--name", required=True)
    a = ap.parse_args()

    if a.cmd == "build":
        ex = tuple(x for x in (a.exclude or "").split(",") if x.strip())
        exn = tuple(x for x in (a.exclude_name or "").split(",") if x.strip())
        build(a.root, a.name, exclude=ex, exclude_name=exn)
    elif a.cmd == "search":
        for r in search(a.name, a.query, a.top):
            print("[%.3f] %s:%d" % (r["score"], r["path"], r["line"]))
            print("   " + r["text"][:220].replace("\n", " "))
    elif a.cmd == "info":
        print(json.dumps(info(a.name), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
