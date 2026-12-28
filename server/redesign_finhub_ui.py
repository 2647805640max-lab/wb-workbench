# -*- coding: utf-8 -*-
"""理财插件 UI 整体重做：首屏只给「该不该动」，其余收进分区折叠。

## 重做的三个具体病灶（来自渲染现状截图）
1. **顶部重复告警**：`快照已过期` 和 `持仓快照过期` 说的是同一件事，各占一条红条。
2. **技术码外露**：HOLDINGS_STALE / POLICY_UNRESOLVED / POL-xxx 直接糊在首屏。
3. **历史审计长文占屏**：「现在什么情况」里有大段"回测在偷看答案"之类的审计叙述，
   日常使用时是噪音，把真正要看的仓位挤到中段。

## 重做后的结构
  顶栏（一行：标题 + 状态点 + 数据时间 + 刷新）
  摘要卡（当前仓位 / 距硬顶 / 结论）   ← 首屏就这三样
  告警（合并去重，最多 2 条）
  ▸ 明细（再平衡 · 回撤 · 门禁拦截）     折叠
  ▸ 待办与结论（待办项 · 历史结论）       折叠
  ▸ 量化流水（行情/因子/巡检/完整性）     折叠
  页脚（数据时间 + 不联网声明）

原则：**不删任何数据**，只改呈现层次；原有渲染函数全部保留复用。
幂等：重复执行不会叠加。
"""
import re
from pathlib import Path

INDEX = Path(r"<PLUGINS>/finhub-v3\index.js")
MARK = "/* UI-REDESIGN:v1 */"

NEW_HEAD = r'''
  /* ===== UI 重做 v1：精简顶栏（告警合并到下方统一处理） ===== */
  function htmlTop(d) {
    var di = d.decisionIntegrity || {};
    var gen = d.generatedAt || '';
    var stale = snapshotStale(d, S.staleDays);
    var tone = di.status === 'OK' ? 'ok' : (di.status === 'BLOCK' ? 'bad' : 'warn');
    return '<div class="fh-top">' +
      '<div class="fh-top-l"><b>理财</b>' +
        '<span class="fh-dot fh-' + tone + '"></span>' +
        '<span class="fh-top-s">' + esc(di.status || '—') + '</span>' +
      '</div>' +
      '<div class="fh-top-r">' +
        '<span class="fh-time">' + esc(shortTime(gen)) + (stale ? ' · 过期' : '') + '</span>' +
        '<button class="fh-btn" data-act="refresh" type="button">刷新</button>' +
      '</div>' +
    '</div>';
  }

  /* ===== 首屏摘要：只回答「现在多少 / 离硬顶多远 / 能不能动」 ===== */
  function htmlSummary(d) {
    var t = d.today || {};
    var p = t.position || {};
    var r = t.rebalance || {};
    var di = d.decisionIntegrity || {};
    var cur = p.currentPct, hard = p.hardMaxPct;
    var gap = (cur != null && hard != null) ? (Number(hard) - Number(cur)) : null;
    var action = String(r.action || '—').toUpperCase();
    return '<div class="fh-sum">' +
      '<div class="fh-sum-a">' +
        '<div class="fh-sum-k">当前仓位</div>' +
        '<div class="fh-sum-v fh-' + (p.stale ? 'warn' : 'ok') + '">' + pct(cur) + '</div>' +
        '<div class="fh-sum-h">' + (p.stale ? '推算值' : '有效') +
          ' · 目标 ' + pct(p.authorityPct) + '</div>' +
      '</div>' +
      '<div class="fh-sum-b">' +
        '<div class="fh-sum-k">距硬顶</div>' +
        '<div class="fh-sum-v">' + (gap == null ? '—' : num(gap) + ' pt') + '</div>' +
        '<div class="fh-sum-h">硬顶 ' + pct(hard) + '</div>' +
      '</div>' +
      '<div class="fh-sum-c">' +
        '<div class="fh-sum-k">结论</div>' +
        '<div class="fh-sum-v fh-' + (action === 'HOLD' ? 'ok' : 'warn') + '">' + esc(action) + '</div>' +
        '<div class="fh-sum-h">' + (di.canRecommend ? '可给动作' : '不可给动作') + '</div>' +
      '</div>' +
    '</div>';
  }

  /* ===== 告警合并：同类只留一条，技术码降为脚注 ===== */
  function htmlAlertMerged(d) {
    var di = d.decisionIntegrity || {};
    var fresh = d._freshness || {};
    var stale = snapshotStale(d, S.staleDays);
    var issues = di.issues || [];
    var codes = [];
    for (var i = 0; i < issues.length; i++) {
      var c = issues[i] && (issues[i].code || issues[i].id);
      if (c && codes.indexOf(String(c)) < 0) codes.push(String(c));
    }
    var lines = [];
    if (stale) {
      lines.push('持仓快照已过期 ' + num(snapshotAgeDays(d)) +
                 ' 天：仓位与减仓额是推算值，不是实时真值。');
    }
    if (fresh && fresh.worst === 'critical' && !stale) {
      lines.push(fresh.banner || '数据新鲜度 critical');
    }
    if (!di.canRecommend && !stale) {
      lines.push('当前数据不可用于给出动作，先补齐数据再谈决策。');
    }
    if (!lines.length) return '';
    var html = '<div class="fh-alert2">' + esc(lines[0]) + '</div>';
    if (codes.length) {
      html += '<details class="fh-fold fh-fold-mini"><summary>为什么（' +
        codes.length + ' 项检查未过）</summary><div class="fh-fold-b">' +
        codes.map(function (c) { return '<code>' + esc(c) + '</code>'; }).join(' ') +
        '</div></details>';
    }
    return html;
  }

  /* ===== 折叠区 ===== */
  function fold(title, hint, body) {
    if (!body) return '';
    return '<details class="fh-fold"><summary>' + esc(title) +
      '<i>' + esc(hint || '') + '</i></summary>' +
      '<div class="fh-fold-b">' + body + '</div></details>';
  }

  function htmlFolds(d) {
    var detail = htmlRebalance(d) + htmlDrawdown(d) + htmlIssues(d);
    var todo = htmlPending(d) + htmlVerdict(d) + htmlHistory(d);
    return fold('明细', '再平衡 · 回撤 · 门禁', detail) +
           fold('待办与结论', '', todo) +
           (typeof htmlQuant === 'function' ? htmlQuant(true) : '');
  }

'''

NEW_BODY = r'''
  function htmlBody(d) {
    return htmlTop(d) + htmlSummary(d) + htmlAlertMerged(d) + htmlFolds(d);
  }

'''

NEW_STYLE = r'''
      /* ===== UI 重做 v1 ===== */
      '.fh-top{display:flex;justify-content:space-between;align-items:center;margin-bottom:12px}',
      '.fh-top-l{display:flex;align-items:center;gap:8px}',
      '.fh-top-l b{font-size:17px;color:#eaf1fb}',
      '.fh-dot{width:8px;height:8px;border-radius:50%}',
      '.fh-dot.fh-ok{background:#2ecc71}.fh-dot.fh-bad{background:#ff6b5e}.fh-dot.fh-warn{background:#f5a623}',
      '.fh-top-s{font-size:11.5px;color:#8b9bb4}',
      '.fh-top-r{display:flex;align-items:center;gap:8px}',
      '.fh-sum{display:grid;grid-template-columns:1.15fr 1fr 1fr;gap:8px;margin-bottom:12px}',
      '.fh-sum>div{background:#151d2e;border:1px solid #22304a;border-radius:12px;padding:11px 10px}',
      '.fh-sum-k{font-size:10.5px;color:#7f90a8;margin-bottom:3px}',
      '.fh-sum-v{font-size:21px;font-weight:800;letter-spacing:-.5px;color:#eaf1fb}',
      '.fh-sum-v.fh-ok{color:#2ecc71}.fh-sum-v.fh-warn{color:#f5a623}.fh-sum-v.fh-bad{color:#ff6b5e}',
      '.fh-sum-h{font-size:10px;color:#6f819c;margin-top:3px;line-height:1.35}',
      '.fh-alert2{background:rgba(231,76,60,.12);border-left:3px solid #ff6b5e;padding:9px 11px;border-radius:8px;margin-bottom:10px;font-size:12.5px;color:#ffb4ad;line-height:1.5}',
      '.fh-fold{background:#151d2e;border:1px solid #22304a;border-radius:12px;margin-bottom:8px;overflow:hidden}',
      '.fh-fold>summary{list-style:none;cursor:pointer;padding:12px;font-size:13px;color:#9fb2cc;font-weight:600;display:flex;justify-content:space-between;align-items:center}',
      '.fh-fold>summary::-webkit-details-marker{display:none}',
      '.fh-fold>summary i{font-style:normal;font-size:11px;color:#6f819c;font-weight:400}',
      '.fh-fold>summary:after{content:"▾";color:#6f819c;font-size:11px;margin-left:8px}',
      '.fh-fold[open]>summary:after{content:"▴"}',
      '.fh-fold-b{padding:0 12px 12px}',
      '.fh-fold-mini{margin-top:-4px;background:transparent;border:0}',
      '.fh-fold-mini>summary{padding:4px 2px;font-size:11px;color:#7f90a8;font-weight:400}',
      '.fh-fold-mini code{background:#1a2233;color:#9fb2cc;font-size:10px;padding:1px 5px;border-radius:4px;margin-right:4px}',
'''

NEW_QUANT = r'''
  /* 量化流水：重做后作为折叠区使用（acceptFold=true 时返回 details） */
  function htmlQuant(acceptFold) {
    var q = (typeof QUANT !== 'undefined' && QUANT) ? QUANT : null;
    if (!q || !q.items || !q.items.length) return '';
    var rows = q.items.map(function (it) {
      return '<div class="fq-item">' +
        '<div class="fq-h"><b>' + esc(it.title || '') + '</b>' +
        '<span class="fq-date">' + esc(it.date || '') + '</span></div>' +
        '<div class="fq-t">' + esc(it.text || '') + '</div>' +
        (it.source ? '<div class="fq-s">' + esc(it.source) + '</div>' : '') +
        '</div>';
    }).join('');
    var inner = rows;
    if (acceptFold) {
      return '<details class="fh-fold"><summary>量化流水<i>' + q.items.length +
        ' 条 · ' + esc(shortTime(q.generatedAt)) + '</i></summary>' +
        '<div class="fh-fold-b" style="padding:0">' + inner + '</div></details>';
    }
    return inner;
  }

'''


def main():
    src = INDEX.read_text(encoding="utf-8")
    if MARK in src:
        print("已重做过（幂等跳过）")
        return

    orig_len = len(src)

    # 1) 替换 htmlBody
    body_re = re.compile(r"\n  function htmlBody\(d\) \{.*?\n  \}\n", re.S)
    if not body_re.search(src):
        print("FAIL: 找不到 htmlBody")
        return
    src = body_re.sub(NEW_BODY, src, count=1)

    # 2) 插入新函数（放在 htmlBody 之前）
    anchor = "\n  function htmlBody(d) {"
    src = src.replace(anchor, NEW_HEAD + anchor, 1)

    # 3) 替换 htmlQuant（支持 acceptFold 参数）
    q_re = re.compile(r"\n  function htmlQuant\(\) \{.*?\n  \}\n", re.S)
    if q_re.search(src):
        src = q_re.sub(NEW_QUANT, src, count=1)
    else:
        # 还没注入过 QUANT 函数：直接插在 htmlBody 前
        src = src.replace(anchor, NEW_QUANT + anchor, 1)

    # 4) 追加样式
    style_anchor = "      '.fq-s{font-size:10.5px;color:#6f819c;margin-top:3px}',"
    if style_anchor in src:
        src = src.replace(style_anchor, style_anchor + NEW_STYLE, 1)
    else:
        # 没有 fq 样式时插到 .fh-dim 之后
        alt = "      '.fh-dim{color:#8b9bb4;font-size:12px}',"
        if alt in src:
            src = src.replace(alt, alt + NEW_STYLE, 1)

    # 5) render() 不再调 htmlHead（已被 htmlTop 取代，否则旧告警重复出现）
    render_old = ("    S.root.innerHTML = '<div class=\"fh-wrap\">' +\n"
                  "      htmlHead(S.data) +\n"
                  "      htmlBody(S.data) +")
    render_new = ("    S.root.innerHTML = '<div class=\"fh-wrap\">' +\n"
                  "      htmlBody(S.data) +")
    if render_old in src:
        src = src.replace(render_old, render_new, 1)
        print("  render(): 已移除旧 htmlHead")

    # 6) 打标记
    src = src.replace("\n(function () {\n  'use strict';",
                      "\n" + MARK + "\n(function () {\n  'use strict';", 1)

    INDEX.write_text(src, encoding="utf-8")
    print("重做完成：%d → %d 字节" % (orig_len, len(src)))


if __name__ == "__main__":
    main()
