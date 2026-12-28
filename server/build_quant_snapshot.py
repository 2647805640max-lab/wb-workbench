# -*- coding: utf-8 -*-
"""把时间线库里的量化流水导出成「理财插件」的离线数据块。

## 为什么是「导出」而不是让插件联网
finhub 插件的定位写死在 module.json 里：**不联网、不写数据、只读随包快照**。
如果让它去调 PC 的 /api/*，就得引入 token、网络失败态、超时……等于把它变成另一个
PC 算力插件，既违背定位也会和「PC 算力」功能重叠（用户要求：解耦、不臃肿）。

⇒ 沿用插件已有的模式：PC 侧生成数据 → 内嵌进 index.js + 同目录 quant.json。
   两者内容一致，和现有 SNAPSHOT 完全同构（改法可预期、可自检）。

## 解耦的三条设计
1. **独立数据块**：`/* QUANT:BEGIN */ ... /* QUANT:END */`，与 SNAPSHOT 互不影响。
2. **空则隐藏**：QUANT 为空数组时，插件里**一个字节都不渲染**（不占位、不干扰）。
3. **默认折叠**：用原生 <details>，默认收起，不撑长看板。

用法：
    python build_quant_snapshot.py            # 生成并注入
    python build_quant_snapshot.py --dry-run  # 只看会写什么
"""
import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

import vector_store

PLUGIN = Path(r"<PLUGINS>/finhub-v3")
INDEX = PLUGIN / "index.js"
# 2026-12-09：真正的 UI 是 app/index.html（PWA），数据从 app/data/*.json 读。
# 原来写插件根目录的 quant.json 没人读，改写到 app/data/ 下。
QUANT_JSON = PLUGIN / "app" / "data" / "quant.json"

BEGIN = "/* QUANT:BEGIN */"
END = "/* QUANT:END */"
MAX_ITEMS = 12
MAX_TEXT = 220


def _rows_recent(pool):
    """按时间直取最近的 quant 记录。

    2026-12-09 改：原来走 vector_store.search 的语义 top-k，结果被每小时刷屏的
    「持仓完整性」重复条目占满（36 条去重后只剩 1 条）。流水看板要的是「最近发生了
    什么」，不是「哪条最像关键词」——直接按 ts 倒序取，再按「标题+日期」去重。
    """
    rows = []
    try:
        import sqlite3
        con = sqlite3.connect(str(vector_store.DB))
        cur = con.execute(
            "select ts, title, text, source from timeline "
            "where kind='quant' order by ts desc limit ?", (pool,))
        for ts, title, text, source in cur:
            date = ""
            try:
                date = time.strftime("%Y-%m-%d %H:%M", time.localtime(int(ts)))
            except (TypeError, ValueError, OSError):
                date = str(ts or "")[:16]
            rows.append({"ts": ts, "date": date, "title": title or "",
                         "text": text or "", "source": source or ""})
        con.close()
    except Exception:
        rows = []
    if rows:
        return rows
    # 兜底：库读不到时退回原语义搜索（宁可少，不可崩）
    rows = vector_store.search("量化 行情 因子 仓位 巡检 完整性", k=pool,
                               kinds=["quant"])
    rows.sort(key=lambda r: -(r.get("ts") or 0))
    return rows


def collect(limit=MAX_ITEMS, pool=400):
    """从 timeline 库取最近的量化流水（按时间，不按相似度）。"""
    rows = _rows_recent(pool)
    items = []
    seen = set()
    for r in rows:
        text = (r.get("text") or "").strip()
        if not text:
            continue
        title = (r.get("title") or "").strip()
        day = (r.get("date") or "")[:10]
        # 标题里常自带时间戳（巡检 2026-12-09T16:51:02+08:00），去掉后再判重，
        # 否则同一类事件每半小时就会占一条。
        base = re.sub(r"\d{4}-\d{2}-\d{2}([T ]\d{2}:\d{2}(:\d{2})?([+-]\d{2}:?\d{2})?)?",
                      "", title).strip() or title[:20]
        sig = (base, day)
        if sig in seen:
            continue
        seen.add(sig)
        items.append({
            "date": r.get("date") or "",
            "title": title[:60],
            "text": text[:MAX_TEXT],
            "source": (r.get("source") or "")[:60],
        })
        if len(items) >= limit:
            break
    return items


def build_doc(items):
    return {
        "_note": "由 <WB_ROOT>/build_quant_snapshot.py 从时间线向量库导出；"
                 "勿手改。2026-12-09 起只有这一个副本（app/data/quant.json），"
                 "PWA 自己 fetch 渲染，不再内嵌进 index.js。",
        "generatedAt": __import__("time").strftime("%Y-%m-%d %H:%M:%S"),
        "schema": "quant-flow/v1",
        "producer": "invesment-os/contracts + timeline.db",
        "count": len(items),
        "items": items,
    }


def inject(index_text, doc):
    """把 QUANT 块替换进 index.js。没有标记就插在 SNAPSHOT:END 之后。

    ★ 必须用 lambda 作 replacement：`re.sub` 会把替换串里的 `\\` 当反向引用，
      而我们的数据里有 `<WB_ROOT>` 这类路径 → 会写出半截字符串、把 JS 改坏
      （2026-12-03 实测踩到，node --check 报 Invalid or unexpected token）。
    """
    block = (BEGIN + "\nvar QUANT = " +
             json.dumps(doc, ensure_ascii=False, indent=2) + ";\n" + END)
    if BEGIN in index_text and END in index_text:
        new = re.sub(re.escape(BEGIN) + r".*?" + re.escape(END),
                     lambda m: block, index_text, flags=re.S)
        return new, "replaced"
    # 首次：插到 SNAPSHOT:END 之后
    marker = "/* SNAPSHOT:END */"
    if marker not in index_text:
        return index_text, "no-anchor"
    new = index_text.replace(marker, marker + "\n\n" + block, 1)
    return new, "inserted"


def patch_render(index_text):
    """给 htmlBody 追加量化块 + 补样式。幂等：已打过就跳过。"""
    changed = []

    # 1) htmlBody 末尾追加
    old_body = ("      htmlIssues(d) + htmlVerdict(d) + htmlPending(d) + htmlHistory(d);")
    if "htmlQuant(d)" not in index_text:
        if old_body in index_text:
            index_text = index_text.replace(
                old_body,
                "      htmlIssues(d) + htmlVerdict(d) + htmlPending(d) + htmlHistory(d) +\n"
                "      htmlQuant(d);", 1)
            changed.append("htmlBody")

    # 2) 插入 htmlQuant 函数（放在 htmlBody 之前）
    if "function htmlQuant(" not in index_text:
        fn = '''
  /* ---------------- 量化流水（独立数据块，空则完全不渲染） ----------------
     解耦：数据来自 QUANT 常量（由 PC 侧 build_quant_snapshot.py 注入），
     不联网、不读写其他快照。QUANT 为空时返回空串 —— 页面上不占任何位置。 */
  function htmlQuant() {
    var q = (typeof QUANT !== 'undefined' && QUANT) ? QUANT : null;
    if (!q || !q.items || !q.items.length) return '';
    function fmtTs(s) { return String(s == null ? '' : s).slice(0, 16); }
    var rows = q.items.map(function (it) {
      return '<div class="fq-item">' +
        '<div class="fq-h"><b>' + esc(it.title || '') + '</b>' +
        '<span class="fq-date">' + esc(it.date || '') + '</span></div>' +
        '<div class="fq-t">' + esc(it.text || '') + '</div>' +
        (it.source ? '<div class="fq-s">' + esc(it.source) + '</div>' : '') +
        '</div>';
    }).join('');
    return '<details class="fh-sec fq-sec"><summary class="fq-sum">' +
      '量化流水 <i>' + q.items.length + ' 条 · ' + esc(fmtTs(q.generatedAt)) +
      ' · 点开看</i></summary>' + rows + '</details>';
  }

'''
        anchor = "  function htmlBody(d) {"
        if anchor in index_text:
            index_text = index_text.replace(anchor, fn + anchor, 1)
            changed.append("htmlQuant")

    # 3) 样式
    if ".fq-item{" not in index_text:
        style_anchor = "      '.fh-dim{color:#8b9bb4;font-size:12px}',"
        add = style_anchor + """
      '.fq-sec{padding:0;overflow:hidden}',
      '.fq-sum{list-style:none;cursor:pointer;padding:12px;font-size:13px;color:#9fb2cc;font-weight:600;display:flex;justify-content:space-between;align-items:center}',
      '.fq-sum::-webkit-details-marker{display:none}',
      '.fq-sum i{font-style:normal;font-size:11px;color:#6f819c;font-weight:400}',
      '.fq-sum:after{content:"▾";color:#6f819c;font-size:11px;margin-left:6px}',
      '.fh-sec[open] .fq-sum:after{content:"▴"}',
      '.fq-item{padding:10px 12px;border-top:1px solid #22304a}',
      '.fq-h{display:flex;justify-content:space-between;gap:8px;font-size:12.5px;color:#cfe0ff}',
      '.fq-date{font-size:11px;color:#6f819c;white-space:nowrap}',
      '.fq-t{font-size:12px;color:#a9b8cd;margin-top:4px;line-height:1.5}',
      '.fq-s{font-size:10.5px;color:#6f819c;margin-top:3px}',"""
        if style_anchor in index_text:
            index_text = index_text.replace(style_anchor, add, 1)
            changed.append("style")

    return index_text, changed


def _atomic_write(path, text):
    """B1 修复：同目录 tmp 文件写入 + flush + fsync + os.replace，
    避免「先截断再写」中途挂掉留下半截文件。"""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    try:
        os.replace(tmp, path)
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _backup_before_overwrite(path, keep=5):
    """B2 修复：覆盖前留一份 <name>.bak_<YYYYmmdd_HHMMSS>，只保留最近 keep 份。"""
    stamp = time.strftime("%Y%m%d_%H%M%S")
    bak = path.with_name("%s.bak_%s" % (path.name, stamp))
    with open(path, "rb") as fi, open(bak, "wb") as fo:
        shutil.copyfileobj(fi, fo)
    olds = sorted(path.parent.glob(path.name + ".bak_*"))
    for old in olds[:-keep]:
        try:
            old.unlink()
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    items = collect()
    doc = build_doc(items)

    print("量化流水：%d 条" % len(items))
    for it in items[:5]:
        print("  %s %s" % (it["date"], (it["title"] or it["text"])[:60]))

    if a.dry_run:
        print("dry-run：将写 %s（%d 条），不落盘" % (QUANT_JSON, len(items)))
        return 0

    # 2026-12-09 改道：数据写 app/data/quant.json（PWA 自己 fetch 渲染），
    # 不再依赖 index.js 里的 QUANT 锚点（壳页面已经没有了）。
    QUANT_JSON.parent.mkdir(parents=True, exist_ok=True)
    if not items and QUANT_JSON.exists():
        print("本轮 0 条：保留已有 quant.json，不用空数据覆盖旧的好数据")
        return 2
    if QUANT_JSON.exists():
        _backup_before_overwrite(QUANT_JSON)
    _atomic_write(QUANT_JSON, json.dumps(doc, ensure_ascii=False, indent=2))
    print("quant.json 已写：%d 字节 → %s" % (QUANT_JSON.stat().st_size, QUANT_JSON))

    # 旧版「内嵌进 index.js」通道保留：只在壳里真有锚点时才顺手维护，失败不影响数据。
    if INDEX.exists():
        src = INDEX.read_text(encoding="utf-8")
        out, how = inject(src, doc)
        out, changed = patch_render(out)
        if how != "no-anchor" and out != src:
            _backup_before_overwrite(INDEX)
            _atomic_write(INDEX, out)
            print("index.js 已同步内嵌：%d → %d 字节" % (len(src), len(out)))
        else:
            print("index.js 跳过：%s（壳页面不再内嵌数据，属预期）" % how)
    return 0


if __name__ == "__main__":
    sys.exit(main())
