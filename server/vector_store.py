# -*- coding: utf-8 -*-
"""时间线向量库（独立库）：每日新闻摘要 / 量化结果 / 持仓流水。

## 为什么单开一个库，不塞进 invest 文档库
`rag_index` 里是**文档**（IPS.md、contracts/…），是"规则与结论"；
这里存的是**流水**（今天抓了什么新闻、算出了什么数、持仓怎么变的），是"时间序列事实"。
两者混在一起会互相污染召回（历史简报已经把 IPS.md 挤掉过一次）。
⇒ 分开建 `state/rag/timeline.db`，按 kind 分区。

## 为什么不引 ChromaDB
本机虽然装了 chromadb 1.5.8，但这里只需要「几千条 × 512 维」的暴力余弦，
numpy + SQLite 一行 blob 就够（和 rag_index 同一套路）。少一层依赖、少一个故障面。
**这是取舍，不是能力不足**：数据量到 10 万级再换 faiss（本机已装 1.13.2）。

## 为什么不用 sentence_transformers
本机实测 `import sentence_transformers` 直接段错误（-1073741819，两次复现）；
`transformers.AutoTokenizer` 也段错误（3221225477）。
⇒ 改用 **tokenizers + onnxruntime** 手工组装（都实测可用），ONNX 跑 CPU。

## 为什么用 fp32 而不是 int8（实测数据）
`_probe_embed_quality.py` 结果：
  int8 无前缀：排序全对，但最小差 +0.003（版权题几乎打平）
  int8 加前缀：排序反了 1 条
  fp32 无前缀：排序反了 1 条
  **fp32 + query 前缀：排序全对，平均差 +0.125**  ← 选这个
代价是模型 95MB、CPU 编码稍慢，但检索排序是对的。

用法（命令行）：
    python vector_store.py ingest --kind news --file digest.json
    python vector_store.py search "最近有什么值得注意的" --k 5
    python vector_store.py stats
"""
import argparse
import hashlib
import json
import re
import sqlite3
import time
from pathlib import Path

import numpy as np

import rag_index      # 复用 jieba 分词做关键词覆盖（不新增依赖）

DIR = Path(r"<WB_ROOT>\state\rag")
DB = DIR / "timeline.db"
MODEL_DIR = Path(r"<WB_ROOT>\models\bge-onnx")
ONNX_FP32 = MODEL_DIR / "onnx" / "model.onnx"
ONNX_INT8 = MODEL_DIR / "onnx" / "model_int8.onnx"
TOKENIZER = MODEL_DIR / "tokenizer.json"

# bge 官方推荐的查询指令（中文版）。实测加上它排序才对。
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
DIM = 512
MAX_CHARS = 1200          # 单条入库文本上限（别把整篇文章塞进来）

KINDS = ("news", "quant", "holdings", "note", "decision")

_SESS = {"sess": None, "names": None, "tk": None}


# ---------------------------------------------------------------- 嵌入

def _load():
    """懒加载 ONNX + tokenizer。失败就抛，不静默降级（静默降级=假成功）。"""
    if _SESS["sess"] is not None:
        return _SESS["sess"], _SESS["names"], _SESS["tk"]
    import onnxruntime as ort
    from tokenizers import Tokenizer

    path = ONNX_FP32 if ONNX_FP32.exists() else ONNX_INT8
    if not path.exists():
        raise RuntimeError("嵌入模型缺失：%s（先跑 fetch_embed_onnx.py）" % path)
    if not TOKENIZER.exists():
        raise RuntimeError("tokenizer 缺失：%s" % TOKENIZER)

    tk = Tokenizer.from_file(str(TOKENIZER))
    tk.enable_truncation(max_length=512)
    tk.enable_padding(pad_id=0, pad_token="[PAD]")
    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    # 关键：CPUExecutionProvider —— 不碰 CUDA、不抢 8GB 显存（另一会话在跑生图）
    sess = ort.InferenceSession(str(path), sess_options=so,
                                providers=["CPUExecutionProvider"])
    names = [i.name for i in sess.get_inputs()]
    _SESS.update({"sess": sess, "names": names, "tk": tk})
    return sess, names, tk


def embed(texts, is_query=False):
    """把文本编码成 (N, 512) 归一化向量。"""
    sess, names, tk = _load()
    if not texts:
        return np.zeros((0, DIM), dtype=np.float32)
    items = [((QUERY_PREFIX + t) if is_query else t) for t in texts]
    encs = tk.encode_batch(items)
    ids = np.array([e.ids for e in encs], dtype=np.int64)
    mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
    feed = {"input_ids": ids, "attention_mask": mask}
    if "token_type_ids" in names:
        feed["token_type_ids"] = np.zeros_like(ids)
    hidden = sess.run(None, feed)[0]
    m = mask[..., None].astype(np.float32)
    pooled = (hidden * m).sum(1) / np.clip(m.sum(1), 1e-6, None)
    norm = np.clip(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9, None)
    return (pooled / norm).astype(np.float32)


# ---------------------------------------------------------------- 存储

SCHEMA = """
CREATE TABLE IF NOT EXISTS timeline (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts INTEGER NOT NULL,          -- 事件时间（unix 秒）
  kind TEXT NOT NULL,           -- news / quant / holdings / note / decision
  title TEXT,
  text TEXT NOT NULL,
  source TEXT,
  meta TEXT,                    -- JSON 字符串
  url TEXT,
  h TEXT UNIQUE,                -- 去重指纹
  dim INTEGER,
  emb BLOB
);
CREATE INDEX IF NOT EXISTS idx_timeline_kind_ts ON timeline(kind, ts);
CREATE INDEX IF NOT EXISTS idx_timeline_ts ON timeline(ts);
"""


def _conn():
    DIR.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(DB))
    con.executescript(SCHEMA)
    return con


def _fingerprint(kind, ts, text):
    raw = "%s|%s|%s" % (kind, int(ts), (text or "")[:400])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def add(kind, text, title="", source="", meta=None, ts=None, url=""):
    """写一条。返回 (是否新增, id)。重复（同 kind+ts+text）不重复写。"""
    kind = str(kind)
    if kind not in KINDS:
        raise ValueError("kind 必须是 %s 之一，收到 %r" % (KINDS, kind))
    text = (text or "").strip()[:MAX_CHARS]
    if not text:
        return False, None
    ts = int(ts if ts is not None else time.time())
    h = _fingerprint(kind, ts, text)
    con = _conn()
    try:
        cur = con.execute("SELECT id FROM timeline WHERE h=?", (h,))
        row = cur.fetchone()
        if row:
            return False, row[0]
        vec = embed([text], is_query=False)[0]
        con.execute(
            "INSERT INTO timeline(ts,kind,title,text,source,meta,url,h,dim,emb) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (ts, kind, (title or "")[:200], text, source,
             json.dumps(meta or {}, ensure_ascii=False), url, h, DIM,
             vec.tobytes()))
        con.commit()
        return True, con.execute("SELECT last_insert_rowid()").fetchone()[0]
    finally:
        con.close()


def add_many(kind, items):
    """批量写。items: [{text,title,source,meta,ts,url}]。返回 (新增数, 跳过数)。"""
    added = skipped = 0
    for it in items:
        ok, _ = add(kind, it.get("text", ""), it.get("title", ""),
                    it.get("source", ""), it.get("meta"),
                    it.get("ts"), it.get("url", ""))
        added += 1 if ok else 0
        skipped += 0 if ok else 1
    return added, skipped


def stats():
    con = _conn()
    try:
        rows = con.execute(
            "SELECT kind, COUNT(*), MIN(ts), MAX(ts) FROM timeline GROUP BY kind"
        ).fetchall()
        total = con.execute("SELECT COUNT(*) FROM timeline").fetchone()[0]
    finally:
        con.close()
    out = {"db": str(DB), "total": total, "by_kind": {}}
    for kind, n, mn, mx in rows:
        out["by_kind"][kind] = {
            "count": n,
            "from": time.strftime("%Y-%m-%d", time.localtime(mn)) if mn else None,
            "to": time.strftime("%Y-%m-%d", time.localtime(mx)) if mx else None,
        }
    return out


# ---------------------------------------------------------------- 混合检索
#
# ★ 为什么必须混合，而不是纯向量（2026-12-03 实测）：
#   纯向量时，「我的持仓最近怎么变化的」返回的**全是新闻**（一条持仓都没有），
#   「那笔一万六的券商理财」真正该命中的条目排到第 3（分差仅 0.008）。
#   原因是 bge-small 对「短查询 vs 长流水」的语义对齐弱，且新闻文本里也满是
#   「市场/动态」这类泛词。⇒ 纯向量在这批数据上**不可用**，必须：
#     ① 先按意图推断 kind（持仓问题就别去搜新闻）
#     ② 向量分 + 关键词覆盖率加权
#   宁可多一层确定逻辑，也不做一个"看着能搜其实乱"的功能。

_KIND_HINTS = [
    ("holdings", ("持仓", "仓位", "资产", "快照", "账户", "券商", "支付宝", "银行理财",
                  "买入", "卖出", "加仓", "减仓", "浮盈", "盈亏")),
    ("news", ("新闻", "资讯", "早报", "快讯", "今天发生", "头条", "媒体报道")),
    ("quant", ("量化", "因子", "均线", "macd", "回撤", "波动率", "指标", "信号", "评分")),
    ("decision", ("决策", "裁定", "结论", "判断", "为什么这么定")),
    ("note", ("笔记", "记录", "备忘")),
]


def infer_kinds(query):
    """从提问推断该查哪一类流水。返回 None 表示不限制。"""
    q = (query or "").lower()
    for kind, keys in _KIND_HINTS:
        if any(k in q for k in keys):
            return [kind]
    return None


def _keyword_score(query, text):
    """查询词在文本里的覆盖度（0~1），用于给向量分做校正。"""
    try:
        toks = [t for t in rag_index.tokenize(query) if len(t) > 1]
    except Exception:
        toks = [t for t in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]{2,}", query)
                if len(t) > 1]
    toks = list(dict.fromkeys(toks))
    if not toks:
        return 0.0, []
    low = (text or "").lower()
    hit = [t for t in toks if t in low]
    return len(hit) / float(len(toks)), hit


_RECENCY_HINTS = ("最近", "最新", "今天", "昨天", "这几天", "近期", "刚刚", "上周",
                  "这个月", "变化", "有什么变化", "流水")


def _recency_bonus(query, ts):
    """查询带时间意图时，越新的记录加分（0~0.25）。

    实测必要性（2026-12-03）：问「我的持仓最近怎么变化的」，
    纯混合会优先返回 2026-10-12 的旧快照 —— 因为向量只比语义，不懂「最近」。
    """
    q = (query or "").lower()
    if not any(k in q for k in _RECENCY_HINTS):
        return 0.0
    age_days = max(0.0, (time.time() - float(ts)) / 86400.0)
    # 7 天内给满，90 天衰减到接近 0
    return 0.25 * max(0.0, 1.0 - age_days / 90.0)


def search(query, k=5, kinds=None, since_days=None, min_score=0.0,
           auto_kind=True, vec_weight=0.7, use_recency=True):
    """混合检索：向量相似度 + 关键词覆盖 + 时间新鲜度。

    返回按 score 排序；同时给出 vector/keyword/recency 分项，便于核查为什么召回它。
    """
    q = (query or "").strip()
    if not q:
        return []
    if kinds is None and auto_kind:
        kinds = infer_kinds(q)
    con = _conn()
    try:
        sql = "SELECT id,ts,kind,title,text,source,meta,url,dim,emb FROM timeline"
        where, args = [], []
        if kinds:
            where.append("kind IN (%s)" % ",".join("?" * len(kinds)))
            args.extend(kinds)
        if since_days:
            where.append("ts >= ?")
            args.append(int(time.time() - float(since_days) * 86400))
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = con.execute(sql, args).fetchall()
    finally:
        con.close()
    if not rows:
        return []
    qv = embed([q], is_query=True)[0]
    scored = []
    for (rid, ts, kind, title, text, source, meta, url, dim, emb) in rows:
        if not emb or dim != DIM:
            continue
        v = np.frombuffer(emb, dtype=np.float32)
        vsim = float(np.dot(qv, v))
        kw, hits = _keyword_score(q, (title or "") + " " + (text or ""))
        rec = _recency_bonus(q, ts) if use_recency else 0.0
        final = vec_weight * vsim + (1.0 - vec_weight) * kw + rec
        if final >= min_score:
            scored.append((final, vsim, kw, rec, hits, rid, ts, kind, title, text,
                           source, meta, url))
    scored.sort(key=lambda x: -x[0])
    out = []
    for (final, vsim, kw, rec, hits, rid, ts, kind, title, text, source, meta, url) \
            in scored[:max(1, int(k))]:
        out.append({"id": rid, "ts": ts,
                    "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)),
                    "kind": kind, "title": title, "text": text,
                    "source": source, "url": url,
                    "meta": json.loads(meta) if meta else {},
                    "score": round(final, 3),
                    "vector": round(vsim, 3), "keyword": round(kw, 2),
                    "recency": round(rec, 3),
                    "matched": hits[:6]})
    return out


# ---------------------------------------------------------------- 摄入器

def _split_digest_answer(ans):
    """把摘要正文切成条目。

    真实文件结构（实测）：
      {"feeds":[...], "items":12, "picked":12, "seconds":18.1, "answer":"<Markdown 摘要>"}
    注意 `items` 是**数字**不是数组 —— 第一版把它当数组解析，结果整份 JSON 被当成一条记录。
    """
    out = []
    cur = []
    for line in (ans or "").splitlines():
        s = line.strip()
        if not s:
            continue
        # 条目边界：以 ** 开头的加粗标题、数字序号、或 - 列表项
        is_head = (s.startswith("**") and s.endswith("**")) \
            or re.match(r"^\d+[.、)]\s", s) \
            or s.startswith("- ") or s.startswith("* ")
        if is_head and cur:
            out.append("\n".join(cur))
            cur = [s]
        else:
            cur.append(s)
    if cur:
        out.append("\n".join(cur))
    return [x for x in out if len(x) >= 20]


def ingest_news_digest(path):
    """把每日新闻摘要灌进库。

    支持三种真实形态：
      · {"answer": "<Markdown 摘要>", ...}  ← 本机实际产物
      · [str, ...] / {"items": [...]}
      · 纯 Markdown 文件
    """
    p = Path(path)
    if not p.exists():
        return 0, 0
    raw = p.read_text(encoding="utf-8", errors="replace")
    items = []
    day_ts = int(p.stat().st_mtime)
    if p.suffix.lower() == ".json":
        try:
            d = json.loads(raw)
        except Exception:
            d = None
        if isinstance(d, dict) and isinstance(d.get("answer"), str):
            for seg in _split_digest_answer(d["answer"]):
                items.append({"text": seg, "source": ",".join(d.get("feeds") or [])[:80],
                              "ts": day_ts})
        elif isinstance(d, dict):
            arr = d.get("items") or d.get("news") or []
            if isinstance(arr, list):
                for x in arr:
                    if isinstance(x, str):
                        items.append({"text": x, "ts": day_ts})
                    elif isinstance(x, dict):
                        items.append({
                            "text": x.get("summary") or x.get("text") or x.get("title") or "",
                            "title": x.get("title", ""), "source": x.get("source", ""),
                            "url": x.get("url", ""), "ts": x.get("ts") or day_ts})
        elif isinstance(d, list):
            for x in d:
                if isinstance(x, str):
                    items.append({"text": x, "ts": day_ts})
                elif isinstance(x, dict):
                    items.append({"text": x.get("summary") or x.get("text") or x.get("title") or "",
                                  "title": x.get("title", ""), "ts": x.get("ts") or day_ts})
    if not items:
        for b in re.split(r"\n\s*\n", raw):
            t = b.strip()
            if len(t) >= 20:
                items.append({"text": t, "source": p.name, "ts": day_ts})
    return add_many("news", items)


def ingest_quant(path_or_obj):
    """量化结果 → 一条可检索的文本。支持 dict 或 json 文件。"""
    obj = path_or_obj
    if isinstance(path_or_obj, (str, Path)):
        p = Path(path_or_obj)
        if not p.exists():
            return 0, 0
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return 0, 0
    items = obj if isinstance(obj, list) else [obj]
    rows = []
    for x in items:
        if not isinstance(x, dict):
            continue
        # 只存「人话摘要 + 原始键值」，不存整块大数组
        name = x.get("name") or x.get("ticker") or x.get("symbol") or "量化结果"
        keep = {k: v for k, v in x.items()
                if isinstance(v, (int, float, str, bool)) and k not in ("text",)}
        summary = "；".join("%s=%s" % (k, v) for k, v in list(keep.items())[:12])
        rows.append({"text": "%s：%s" % (name, summary), "title": str(name),
                     "source": x.get("source", "quant"), "ts": x.get("ts")})
    return add_many("quant", rows)


def ingest_holdings_flow(platform=None):
    """把 holdings.json 的**快照序列**转成流水（每平台每日期一条）。"""
    p = Path.home() / ".dsh" / "finwatch" / "holdings.json"
    if not p.exists():
        return 0, 0
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return 0, 0
    snaps = doc.get("snapshots") or []
    rows = []
    for s in snaps:
        plat = s.get("platform") or ""
        if platform and plat != platform:
            continue
        hs = s.get("holdings") or []
        mv = sum(float(h.get("marketValue") or 0) for h in hs)
        cash = float(s.get("cash") or 0)
        top = sorted(hs, key=lambda h: -float(h.get("marketValue") or 0))[:5]
        text = "%s %s 快照：合计 %.2f 元（%d 项，现金 %.2f）。前五大：%s" % (
            plat, s.get("date") or "", mv + cash, len(hs), cash,
            "、".join("%s %.2f" % (h.get("name"), float(h.get("marketValue") or 0))
                     for h in top))
        ts = None
        if s.get("ts"):
            ts = int(s["ts"]) // 1000
        elif s.get("date"):
            try:
                ts = int(time.mktime(time.strptime(s["date"], "%Y-%m-%d")))
            except Exception:
                ts = None
        rows.append({"text": text, "title": "%s %s" % (plat, s.get("date") or ""),
                     "source": "holdings.json", "ts": ts,
                     "meta": {"platform": plat, "date": s.get("date"),
                              "total": round(mv + cash, 2), "items": len(hs)}})
    return add_many("holdings", rows)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("ingest")
    i.add_argument("--kind", required=True, choices=list(KINDS))
    i.add_argument("--file", default="")
    i.add_argument("--text", default="")
    s = sub.add_parser("search")
    s.add_argument("query")
    s.add_argument("--k", type=int, default=5)
    s.add_argument("--kind", default="")
    s.add_argument("--days", type=float, default=0)
    sub.add_parser("stats")
    a = ap.parse_args()

    if a.cmd == "stats":
        print(json.dumps(stats(), ensure_ascii=False, indent=2))
    elif a.cmd == "search":
        kinds = [x for x in a.kind.split(",") if x] or None
        for r in search(a.query, k=a.k, kinds=kinds,
                        since_days=(a.days or None)):
            print("[%.3f] %s %s %s" % (r["score"], r["date"], r["kind"],
                                       (r["title"] or r["text"])[:70]))
    elif a.cmd == "ingest":
        if a.kind == "news":
            print(ingest_news_digest(a.file))
        elif a.kind == "quant":
            print(ingest_quant(a.file))
        elif a.kind == "holdings":
            print(ingest_holdings_flow())
        else:
            ok, rid = add(a.kind, a.text or a.file)
            print(("added %s" % rid) if ok else "skipped(重复)")


if __name__ == "__main__":
    main()
