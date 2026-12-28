# -*- coding: utf-8 -*-
"""长期事实记忆检索（复用 DSH 的 memcore 记忆库，只读）。

为什么不自己建一套记忆：
  用户在 DSH 侧已经有 1600+ 条长期记忆（~/.dsh/memcore/memcore.jsonl），
  里面就是「用户偏好、历史决策、持仓口径、审计结论」这些**长期事实**。
  再建一套就是制造第二份真值（用户最烦这个，见记忆「投资总仓」那篇：
  同一套体系被多个会话各实现一遍，最后互不知道）。
  ⇒ 本模块**只读** memcore，不写、不删、不改。

为什么用 BM25 而不是向量：
  · 本机 sentence_transformers 是段错误（exit 0xC0000005，已知坑）→ 向量路不通。
  · memcore 里有 1600 条短文本，jieba+BM25 足够准。
  · 零新增依赖、零下载、零外部服务。

分层记忆的分工：
  · 短期：本次会话最近几轮 → agent.py 的滑动窗口（msgs 里的尾巴）
  · 长期事实：memcore → 本模块（search_memory 工具，按需拉，不常驻上下文）
  · 知识库：<INVESTMENT_OS> 文档 → rag_index.search（search_notes 工具）
"""
import json
import math
import os
import re
import time
from pathlib import Path

import rag_index

DEFAULT_PATH = Path(os.path.expanduser(r"~\.dsh\memcore\memcore.jsonl"))

_CACHE = {"stamp": None, "entries": None, "df": None, "N": 0}

# 记忆条目字段（memcore.jsonl 的一行 = 一条记录）
_VALID_KEYS = ("key", "value")


def _path():
    p = os.environ.get("MEMCORE_JSONL")
    return Path(p) if p else DEFAULT_PATH


def _stamp(p):
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except Exception:
        return None


def _is_alive(rec, now_ms):
    """这条记忆现在还算不算数。

    memcore 的语义：同一个 key 会有多版，新版 supersedes 旧版；
    被显式失效（tInvalid）或已过期的不能返回。
    """
    if rec.get("tInvalid"):
        return False
    exp = rec.get("expiresAt")
    if exp and int(exp) <= now_ms:
        return False
    st = (rec.get("status") or "").lower()
    if st in ("invalid", "deleted", "expired"):
        return False
    return True


def _load():
    """读 memcore → 同一 key 只留最新版本 → 算 df/idf。带 mtime 缓存。"""
    p = _path()
    stamp = _stamp(p)
    if stamp is None:
        return [], {}, 0
    if _CACHE["stamp"] == stamp and _CACHE["entries"] is not None:
        return _CACHE["entries"], _CACHE["df"], _CACHE["N"]

    now_ms = int(time.time() * 1000)
    latest = {}
    try:
        with p.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line[0] != "{":
                    continue
                try:
                    rec = json.loads(line)
                except Exception:
                    continue
                key = rec.get("key")
                if not key:
                    continue
                if not _is_alive(rec, now_ms):
                    # 失效的也要记住，免得旧版被当成最新
                    prev = latest.get(key)
                    if prev is None or int(rec.get("createdAt") or 0) > int(prev.get("createdAt") or 0):
                        latest[key] = rec
                    continue
                prev = latest.get(key)
                if prev is None or int(rec.get("createdAt") or 0) >= int(prev.get("createdAt") or 0):
                    latest[key] = rec
    except Exception:
        return [], {}, 0

    entries = []
    df = {}
    for key, rec in latest.items():
        if not _is_alive(rec, now_ms):
            continue
        val = str(rec.get("value") or "")
        tags = rec.get("tags") or []
        if isinstance(tags, str):
            tags = [tags]
        blob = "%s %s %s" % (key, " ".join(str(t) for t in tags), val)
        toks = set(rag_index.tokenize(blob))
        entries.append({
            "key": key,
            "value": val,
            "kind": rec.get("kind") or "fact",
            "tags": [str(t) for t in tags][:8],
            "createdAt": int(rec.get("createdAt") or 0),
            "tokens": toks,
            "text": blob,
        })
        for t in toks:
            df[t] = df.get(t, 0) + 1

    _CACHE.update({"stamp": stamp, "entries": entries, "df": df, "N": len(entries)})
    return entries, df, len(entries)


def search(query, top=5, tag=None, kind=None, max_chars=300):
    """检索长期记忆。返回 (hits, meta)。

    打分：BM25 风格的 idf 加权命中数 + 轻微的新鲜度加权。
    门槛：命中 ≥2 个词（单词查询命中 1 个即可），与 rag_index 的规则一致
    —— 检索层只管召回，相关性交模型判断。
    """
    q = (query or "").strip()
    meta = {"source": str(_path()), "total": 0, "query": q}
    if not q:
        return [], meta
    entries, df, N = _load()
    meta["total"] = N
    if not entries:
        return [], meta

    toks = list(dict.fromkeys(rag_index.tokenize(q)))
    if not toks:
        return [], meta
    idf = {}
    for t in toks:
        d = df.get(t, 0)
        if d <= 0:
            continue
        idf[t] = math.log(1 + (N - d + 0.5) / (d + 0.5))
    if not idf:
        return [], meta

    need = 1 if len(toks) <= 1 else 2
    now = time.time()
    scored = []
    for e in entries:
        if tag and tag not in e["tags"]:
            continue
        if kind and e["kind"] != kind:
            continue
        hit = e["tokens"] & set(idf)
        if len(hit) < need:
            continue
        score = sum(idf[t] for t in hit)
        # 新鲜度：1 年半衰，轻微加权（别让旧记忆直接出局）
        age_days = max(0.0, (now - (e["createdAt"] / 1000.0)) / 86400.0)
        score *= (0.85 + 0.15 * (0.5 ** (age_days / 365.0)))
        scored.append((score, e, len(hit)))
    scored.sort(key=lambda x: -x[0])
    hits = []
    for score, e, nh in scored[:max(1, int(top or 5))]:
        hits.append({
            "key": e["key"],
            "value": e["value"][:max_chars],
            "kind": e["kind"],
            "tags": e["tags"],
            "date": time.strftime("%Y-%m-%d", time.localtime(e["createdAt"] / 1000.0))
                    if e["createdAt"] else "",
            "score": round(score, 3),
            "matched": nh,
        })
    return hits, meta


def stats():
    entries, df, N = _load()
    return {"path": str(_path()), "entries": N, "vocab": len(df),
            "exists": _path().exists()}


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "偏好"
    hits, meta = search(q, top=8)
    print(json.dumps(meta, ensure_ascii=False))
    for h in hits:
        print("[%s] %s (%s)\n   %s" % (h["score"], h["key"], h["date"], h["value"][:200]))
