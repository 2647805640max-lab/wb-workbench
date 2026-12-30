/* 私人工作台 0.0.1 · 简报视图（第 4 个视图：每日新闻详读 + GitHub 每日热榜）
 *
 * 数据：GET /api/pc/resource 响应里的 brief 字段（PC 端挂在 /api/resource 上）
 *   brief = {
 *     ok, serverTime,
 *     news:     { date, generatedAt, by, items:[{n,title,fact,read}], quotes, headlines },
 *     trending: { date, generatedAt, items:[{rank,owner,repo,desc,desc_cn,lang,starsToday,starsTotal}] }
 *   }
 * 交互：进入视图立即拉一次，可见时每 20s 轮询；点标题展开「事实 / 读法」。
 * 暴露：window.WBBrief = { init, onShow, onHide }
 */
(function (global) {
  'use strict';

  var C = global.WBPC || {};
  var S = {
    inited: false, visible: false, timer: 0, loading: false, seq: 0,
    data: null, err: '', open: {}, fetchedAt: 0, wire: true,
    ver: '', cachedAt: 0, stale: false
  };
  var LS_BRIEF = 'wb_brief_cache_v1';

  /* 2026-12-18：简报缓存留手机，带内容版本 ver 去问 PC（/api/pc/sync/brief?ver=…）——
     内容没变 PC 只回 ~80 字节 notModified；变了才回 28KB 正文。旧壳没有同步路由时退 /api/pc/resource。 */
  function loadBriefCache() {
    try {
      var raw = global.localStorage.getItem(LS_BRIEF);
      if (!raw) return;
      var c = JSON.parse(raw);
      if (c && c.data && typeof c.ver === 'string' && c.ver) { S.data = c.data; S.ver = c.ver; S.cachedAt = c.savedAt || 0; }
    } catch (e) { /* 忽略 */ }
  }
  function saveBriefCache() {
    try {
      if (S.data && S.ver) global.localStorage.setItem(LS_BRIEF, JSON.stringify({ver: S.ver, data: S.data, savedAt: Date.now()}));
    } catch (e) { /* 配额满：忽略 */ }
  }

  function esc(s) {
    if (C && typeof C.esc === 'function') {
      try { return C.esc(String(s == null ? '' : s)); } catch (e) { /* 继续走本地兜底 */ }
    }
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function byId(id) { return document.getElementById(id); }

  /* 2026-12-28（vc89）：不再用手机当前时间冒充「更新于」。
     数据自身时间 = news.generatedAt / trending.generatedAt 取较新者（PC 本地 'YYYY-MM-DD HH:MM:SS'）；
     都缺失才退回缓存 savedAt、再退回上次成功拉取时刻。 */
  function parseWhen(v) {
    if (typeof v === 'number' && isFinite(v) && v > 0) return v > 1e12 ? v : v * 1000;
    if (typeof v === 'string') {
      var m = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?/.exec(v);
      if (m) {
        var d = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0));
        var t = d.getTime();
        if (isFinite(t)) return t;
      }
      var t2 = Date.parse(v);
      if (isFinite(t2)) return t2;
    }
    return 0;
  }
  function fmtStamp(ts) {
    if (!(ts > 0)) return '';
    var d = new Date(ts), now = new Date();
    function p(n) { return (n < 10 ? '0' : '') + n; }
    var hm = p(d.getHours()) + ':' + p(d.getMinutes());
    if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) return hm;
    return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + hm;
  }
  function dataTime(d) {
    if (!d) return 0;
    var a = parseWhen(d.news && d.news.generatedAt);
    var b = parseWhen(d.trending && d.trending.generatedAt);
    var t = Math.max(a || 0, b || 0);
    if (t > 0) return t;
    if (S.cachedAt > 0) return S.cachedAt;
    return S.fetchedAt > 0 ? S.fetchedAt : 0;
  }

  function buildShell() {
    var root = byId('briefRoot');
    if (!root) return false;
    root.innerHTML =
      '<div class="br-page">' +
        '<div class="br-bar">' +
          '<span class="br-bar__title">简报</span>' +
          '<span class="br-bar__meta" id="brMeta">读取中…</span>' +
          '<button class="br-btn" id="brRefresh" type="button">刷新</button>' +
        '</div>' +
        '<div class="br-scroll" id="brScroll">' +
          '<div class="br-note">在对话里对模型说「更新我的每日简报」，电脑会立刻重抓新闻详读与 GitHub 热榜（约 2 分钟）。</div>' +
          '<div id="brBody"></div>' +
        '</div>' +
      '</div>';
    var btn = byId('brRefresh');
    if (btn) btn.addEventListener('click', function () { refresh(true); });
    var body = byId('brBody');
    if (body) {
      body.addEventListener('click', function (ev) {
        var n = ev.target;
        while (n && n !== body) {
          if (n.getAttribute && n.getAttribute('data-br-open') !== null) break;
          n = n.parentNode;
        }
        if (!n || n === body) return;
        var i = n.getAttribute('data-br-open');
        S.open[i] = !S.open[i];
        var item = n.parentNode;
        var bd = item ? item.querySelector('.br-item__body') : null;
        if (bd) bd.hidden = !S.open[i];
        if (item) item.classList.toggle('is-open', !!S.open[i]);
      });
    }
    return true;
  }

  /* ===== 2026-12-16 新增：QIS 因子打分（说人话版） =====
     qis 来自 PC /api/resource → brief.qis（wb_api resmon.qis_payload）。
     内容：三把尺子（近半年涨幅 50% / 最近 20 天波动 20% / 离 60 日均线 30%）+ 相对排名 + 免责声明。
     只讲「相对强弱排名」，绝不写「该买 / 必涨 / 预期收益」；weight（分配）不显示。 */
  function renderQis(q) {
    if (!q) return '';
    if (!q.ok) {
      return '<div class="br-qis br-qis--off">' +
               '<div class="br-qis__head"><span class="br-qis__title">QIS 因子打分</span></div>' +
               '<div class="br-qis__err">今天没有 QIS 结果：' + esc(q.error || '（原因未知）') + '</div>' +
             '</div>';
    }
    var list = (q.list || []).slice();
    if (!list.length) return '';
    var n = list.length;
    var top = list.slice(0, 5);
    var bottom = list.slice(-3).reverse();
    var i, x, sc;
    var h = '<div class="br-qis">';

    h += '<div class="br-qis__head"><span class="br-qis__title">QIS 因子打分</span>' +
         '<span class="br-qis__meta">' + esc(q.asOf || '') + ' 收盘 · ' + n + ' 只</span></div>';

    h += '<p class="br-qis__lead">把 ' + n + ' 只 ETF 用三把尺子量了一遍：' +
         '<b>近半年涨得好不好</b>（占一半）、<b>最近 20 天稳不稳</b>（两成）、' +
         '<b>价格比 60 日均线高多少</b>（三成）。</p>';

    h += '<details class="br-qis__how"><summary>三把尺子具体怎么量</summary><ul>' +
         '<li><b>近半年涨得好不好（占 50%）</b>：过去约 126 个交易日（约半年）的涨幅，越能涨分越高。</li>' +
         '<li><b>最近 20 天稳不稳（占 20%）</b>：过去 20 天的波动越小分越高（上蹿下跳的扣分）。</li>' +
         '<li><b>价格比 60 日均线高多少（占 30%）</b>：现价相对 60 日均线的位置，在均线上方越多分越高。</li>' +
         '</ul><p class="br-qis__how-note">每一把尺子都先在 ' + n + ' 只里排个 0~100 的名次分，再按 5 : 2 : 3 加成「综合分」。</p></details>';

    h += '<div class="br-qis__sub">综合分前 5</div><ol class="br-qis__list">';
    for (i = 0; i < top.length; i++) {
      x = top[i];
      sc = Math.round(Number(x.score) || 0);
      if (sc < 0) sc = 0; if (sc > 100) sc = 100;
      h += '<li class="br-qis__row">' +
             '<span class="br-qis__rk">' + (i + 1) + '</span>' +
             '<span class="br-qis__nm">' + esc(x.name || x.code) + '</span>' +
             '<span class="br-qis__bar"><i style="width:' + sc + '%"></i></span>' +
             '<span class="br-qis__sc">' + sc + '</span>' +
           '</li>';
    }
    h += '</ol>';

    h += '<p class="br-qis__bottom"><span>排最后 3 只：</span>';
    for (i = 0; i < bottom.length; i++) {
      x = bottom[i];
      if (i) h += ' · ';
      h += esc(x.name || x.code) + ' ' + Math.round(Number(x.score) || 0);
    }
    h += '</p>';

    h += '<details class="br-qis__all"><summary>看全部 ' + n + ' 只（从高到低）</summary><ol class="br-qis__full">';
    for (i = 0; i < list.length; i++) {
      x = list[i];
      h += '<li><span class="br-qis__frk">' + (i + 1) + '</span>' +
           '<span class="br-qis__fnm">' + esc(x.name || x.code) + '</span>' +
           '<span class="br-qis__fsc">' + Math.round(Number(x.score) || 0) + '</span></li>';
    }
    h += '</ol></details>';

    if (q.stale) {
      h += '<p class="br-qis__stale">注意：这份 QIS 数据不是今天的（' + esc(q.asOf || '') + '），只当旧闻看。</p>';
    }
    h += '<p class="br-qis__warn">这是「相对强弱排名」：分数高只是说最近相对强，' +
         '<b>不是涨跌预测，也不是买卖建议</b>。真正买什么、买多少由投资引擎决定。</p>';
    h += '<p class="br-qis__src">数据截至 ' + esc(q.asOf || '') + ' 收盘 · 口径 ' + esc(q.formulaId || 'qis-score/v2') + '</p>';
    h += '</div>';
    return h;
  }

  /* 「持仓 / 大盘收盘 + QIS 因子打分」卡：不依赖有没有新闻，新闻为空也要显示。 */
  function renderQuotes(news, qis) {
    news = news || {};
    if (!news.quotes && !qis) return '';
    var key2 = 'q';
    var open2 = !!S.open[key2];
    return '<article class="br-item br-item--quote' + (open2 ? ' is-open' : '') + '">' +
             '<button class="br-item__head" type="button" data-br-open="q">' +
               '<span class="br-item__title">持仓 / 大盘收盘</span>' +
               '<svg class="icon br-item__chev" aria-hidden="true"><use href="#i-chevron"></use></svg>' +
             '</button>' +
             '<div class="br-item__body"' + (open2 ? '' : ' hidden') + '>' +
               (news.quotes ? '<pre class="br-quote">' + esc(news.quotes) + '</pre>' : '') +
               /* 2026-12-16：在「持仓 / 大盘收盘」卡里嵌 QIS 因子打分前端 */
               renderQis(qis) +
             '</div>' +
           '</article>';
  }

  function renderNews(news, qis) {
    if (!news || !(news.items || []).length) {
      return '<section class="br-sec">' +
        '<div class="br-empty">今天还没有新闻详读（等 09:30 自动生成，或在对话里说「更新我的每日简报」）。</div>' +
        renderQuotes(news, qis) +
        '</section>';
    }
    var h = '<section class="br-sec">';
    h += '<div class="br-sec__head"><span class="br-sec__title">每日新闻详读</span>' +
         '<span class="br-sec__meta">' + esc(news.date || '') +
         (news.by ? ' · ' + esc(news.by) : '') + ' · ' + (news.items || []).length + ' 条</span></div>';
    for (var i = 0; i < news.items.length; i++) {
      var it = news.items[i] || {};
      var key = 'n' + i;
      var open = !!S.open[key];
      h += '<article class="br-item' + (open ? ' is-open' : '') + '">' +
             '<button class="br-item__head" type="button" data-br-open="' + key + '">' +
               '<span class="br-item__n">' + esc(it.n != null ? it.n : (i + 1)) + '</span>' +
               '<span class="br-item__title">' + esc(it.title || '') + '</span>' +
               '<svg class="icon br-item__chev" aria-hidden="true"><use href="#i-chevron"></use></svg>' +
             '</button>' +
             '<div class="br-item__body"' + (open ? '' : ' hidden') + '>' +
               (it.fact ? '<div class="br-item__label">事实</div><p class="br-item__p">' + esc(it.fact) + '</p>' : '') +
               (it.read ? '<div class="br-item__label">读法</div><p class="br-item__p">' + esc(it.read) + '</p>' : '') +
             '</div>' +
           '</article>';
    }
    h += renderQuotes(news, qis);
    h += '</section>';
    return h;
  }

  function renderGh(gh) {
    if (!gh || !(gh.items || []).length) {
      return '<section class="br-sec"><div class="br-sec__head"><span class="br-sec__title">GitHub 每日热榜</span></div>' +
             '<div class="br-empty">今天还没有 GitHub 热榜（等 09:25 自动抓取）。</div></section>';
    }
    var h = '<section class="br-sec">';
    h += '<div class="br-sec__head"><span class="br-sec__title">GitHub 每日热榜</span>' +
         '<span class="br-sec__meta">' + esc(gh.date || '') + ' · ' + (gh.items || []).length + ' 条</span></div>';
    for (var i = 0; i < gh.items.length; i++) {
      var x = gh.items[i] || {};
      var full = (x.owner ? x.owner + '/' : '') + (x.repo || '');
      var meta = [];
      if (x.lang) meta.push(esc(x.lang));
      if (x.starsToday != null) meta.push('+' + esc(x.starsToday) + '★ 今日');
      if (x.starsTotal != null) meta.push('共 ' + esc(x.starsTotal) + '★');
      h += '<div class="br-gh__row">' +
             '<span class="br-gh__rank">' + esc(x.rank != null ? x.rank : (i + 1)) + '</span>' +
             '<div class="br-gh__main">' +
               '<div class="br-gh__name">' + esc(full) + '</div>' +
               (x.desc_cn || x.desc ? '<div class="br-gh__desc">' + esc(x.desc_cn || x.desc) + '</div>' : '') +
               (meta.length ? '<div class="br-gh__meta">' + meta.join(' · ') + '</div>' : '') +
             '</div>' +
           '</div>';
    }
    h += '</section>';
    return h;
  }

  function render() {
    var body = byId('brBody');
    var meta = byId('brMeta');
    if (!body) return;
    if (S.err) {
      if (meta) meta.textContent = '未取到';
      body.innerHTML = '<div class="br-empty">' + esc(S.err) + '</div>';
      return;
    }
    var d = S.data;
    if (!d) {
      if (meta) meta.textContent = '';
      body.innerHTML = '<div class="br-empty">简报还没生成：早上 09:25（GitHub）/ 09:30（新闻详读）自动更新，或对模型说「更新我的每日简报」。</div>';
      return;
    }
    var dataWhen = fmtStamp(dataTime(d));
    var cacheOnly = !S.fetchedAt && S.cachedAt > 0;   /* 刚打开、先用手机缓存画的，还没刷新回来 */
    if (meta) {
      if (S.stale) {
        meta.textContent = '缓存 · 可能过期' + (dataWhen ? ' · 数据时间 ' + dataWhen : '') +
          (S.cachedAt > 0 ? ' · 缓存于 ' + fmtStamp(S.cachedAt) : '');
      } else if (cacheOnly) {
        meta.textContent = '缓存 · 数据时间 ' + (dataWhen || '—') + ' · 刷新中…';
      } else {
        meta.textContent = (dataWhen ? '更新于 ' + dataWhen : '已更新') + ' · 20s 自动刷新';
      }
    }
    var staleNote = S.stale
      ? '<div class="br-stale">刷新失败：以下为缓存内容' + (dataWhen ? '（数据时间 ' + esc(dataWhen) + '）' : '') +
        '，可能已过期；每 20 秒会自动重试。</div>'
      : '';
    body.innerHTML = staleNote + renderNews(d.news, d.qis) + renderGh(d.trending);
  }

  function refresh(force) {
    if (S.loading) return;
    if (!force && document.hidden) return;
    S.loading = true;
    S.seq += 1;
    var mySeq = S.seq;
    if (!C || typeof C.get !== 'function') { S.loading = false; S.err = 'WBPC 未就绪'; render(); return; }
    var done = function (j, fromFallback) {
      if (mySeq !== S.seq) return;
      S.loading = false;
      S.err = '';
      S.stale = false;
      S.fetchedAt = Date.now();
      if (!fromFallback && j && j.notModified) {
        if (S.data && j.ver) { S.data.ver = j.ver; S.ver = j.ver; }
        render();
        return;
      }
      var b = null;
      if (fromFallback) b = (j && j.brief) || null;
      else if (j && j.ok !== false && (j.news !== undefined || j.trending !== undefined || j.qis !== undefined)) b = j;
      if (b) {
        S.data = b;
        S.ver = (fromFallback ? (b.ver || '') : (j.ver || ''));
        saveBriefCache();
      } else if (!S.data) {
        S.data = null; S.ver = '';
      }
      render();
    };
    var fail = function (e) {
      if (mySeq !== S.seq) return;
      S.loading = false;
      if (S.data) { S.stale = true; render(); return; }   /* 有手机缓存就继续显示，不清空 */
      S.err = '连不上电脑或简报未送达：' + ((e && e.message) || '读取失败');
      render();
    };
    var url = '/api/pc/sync/brief' + (S.ver ? '?ver=' + encodeURIComponent(S.ver) : '');
    C.get(url, { timeout: 12000 }).then(function (j) {
      done(j, false);
    }, function () {
      /* 旧壳没有 /api/pc/sync/brief：退回原 /api/pc/resource（向后兼容） */
      C.get('/api/pc/resource', { timeout: 12000 }).then(function (j2) { done(j2, true); }, fail);
    }).catch(fail);
  }

  function startTimer() {
    if (S.timer) clearInterval(S.timer);
    S.timer = setInterval(function () { if (S.visible) refresh(false); }, 20000);
  }

  function init() {
    if (S.inited) return;
    if (!buildShell()) return;
    S.inited = true;
    S.wire = true;
    loadBriefCache();
    if (S.data) render();
    if (C && typeof C.on === 'function') {
      try {
        C.on('conn', function () {
          if (S.visible) { S.loading = false; refresh(false); }
        });
      } catch (e) { /* 忽略 */ }
    }
  }

  function onShow() {
    init();
    S.visible = true;
    refresh(false);
    startTimer();
  }

  function onHide() {
    S.visible = false;
    if (S.timer) { clearInterval(S.timer); S.timer = 0; }
  }

  global.WBBrief = { init: init, onShow: onShow, onHide: onHide, refresh: refresh };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})(window);
