/* 私人工作台 0.0.10 · 资料 → 分享（pc-share.js）  vc91 / ui-data
 *
 * 分享记录页 + 创建/吊销的公共入口（文件卡、生图详情都走这里）。
 * 本机路由（LocalServer 代理到电脑）：
 *   GET  /api/pc/share/list
 *   POST /api/pc/share/create  {source:'job'|'outbox', id, expires_hours?, max_downloads?}
 *   POST /api/pc/share/revoke  {id}
 * 旧版 App / 代理未就绪时可能 404 或返回 HTML → 页头下方给出可重试的降级条。
 *
 * 对外：window.WBShare = { init, onShow, onHide, refresh, createFromJob, createFromOutbox, revoke }
 * createFrom* 返回的 Promise 永不 reject：成功 resolve 服务端结果（ok:true + 链接字段），
 * 失败 resolve { ok:false, error, message }，同时已经 toast 过错误。
 */
(function (global) {
  'use strict';
  var C = global.WBPC;
  if (!C) return;

  var POLL_MS = 15000;
  var UNREADY_MSG = '分享服务未就绪（需要新版 App 或电脑端更新）';
  var LABELS = { ok: '有效', revoked: '已撤销', expired: '已过期', exhausted: '次数用完', gone: '已失效' };
  var TONES = { ok: 'ok', revoked: 'muted', expired: 'warn', exhausted: 'warn', gone: 'muted' };

  var S = {
    inited: false,
    visible: false,
    loading: false,
    loaded: false,
    err: '',
    errKind: '',          /* '' | 'unready' | 'error' */
    items: [],
    timer: 0,
    seq: 0,
    inFlight: null,
    uiBusy: false,        /* 只有首次加载 / 手动刷新时让刷新按钮转圈，15s 后台轮询不闪 */
    confirmId: '',        /* 正在二次确认吊销的分享 id */
    revoking: {},         /* id -> Promise（进行中的吊销，防连点） */
    creating: {},         /* 'source:id' -> Promise（进行中的创建，防连点） */
    copyFailId: '',       /* 自动复制失败的分享 id：展开只读输入框 */
    copiedId: '',         /* 刚复制成功的分享 id：按钮短暂显示「已复制」 */
    copiedTimer: 0,
    _listHtml: null,
    _errHtml: null
  };
  var el = { root: null, list: null, err: null, refresh: null };

  function esc(s) { return C.esc ? C.esc(s) : String(s == null ? '' : s); }
  function toast(msg, kind) { try { if (C.toast) C.toast(msg, kind); } catch (e) { /* 忽略 */ } }
  function icon(name, cls) {
    return '<svg class="icon' + (cls ? ' ' + cls : '') + '" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  }
  function num(v) { var n = Number(v); return isFinite(n) ? n : NaN; }

  /* 后端时间戳是 Unix 秒（wb_share.py: time.time()）；也容忍毫秒，避免出现 1970 / NaN。 */
  function toMs(v) {
    var n = num(v);
    if (!isFinite(n) || n <= 0) return 0;
    if (n < 1e12) n *= 1000;
    return n;
  }

  function fmtSize(v) {
    var n = num(v);
    if (!isFinite(n) || n < 0) return '';
    if (n < 1024) return Math.round(n) + ' B';
    if (n < 1048576) return (n / 1024).toFixed(1) + ' KB';
    if (n < 1073741824) return (n / 1048576).toFixed(1) + ' MB';
    return (n / 1073741824).toFixed(1) + ' GB';
  }

  /* 剩余时间：>1 天「剩 N 天」，>1 小时「剩 N 小时」，否则「剩 N 分钟」；已过期「已过期」 */
  function remainingText(expiresAt, nowMs) {
    var ms = toMs(expiresAt);
    if (!ms) return '';
    var diff = ms - nowMs;
    if (diff <= 0) return '已过期';
    if (diff > 86400000) return '剩 ' + Math.ceil(diff / 86400000) + ' 天';
    if (diff > 3600000) return '剩 ' + Math.ceil(diff / 3600000) + ' 小时';
    return '剩 ' + Math.max(1, Math.ceil(diff / 60000)) + ' 分钟';
  }

  /* 创建时间相对值（秒级时间戳；未来/无效返回空，不显示怪值） */
  function createdText(created, nowMs) {
    var ms = toMs(created);
    if (!ms) return '';
    var diff = nowMs - ms;
    if (diff < 60000) return '刚刚创建';
    if (diff < 3600000) return Math.floor(diff / 60000) + ' 分钟前创建';
    if (diff < 86400000) return Math.floor(diff / 3600000) + ' 小时前创建';
    return Math.floor(diff / 86400000) + ' 天前创建';
  }

  /* revoked / expired / exhausted 优先；都未置位时看 state；state 为 ok 时再用 expires_at / downloads 兜底。
     返回 ok|revoked|expired|exhausted|gone。 */
  function stateOf(it, nowMs) {
    if (!it) return 'gone';
    if (it.revoked === true) return 'revoked';
    if (it.expired === true) return 'expired';
    if (it.exhausted === true) return 'exhausted';
    if (it.state === 'ok') {
      var exp = toMs(it.expires_at);
      if (exp && exp <= nowMs) return 'expired';
      var dl = num(it.downloads), mx = num(it.max_downloads);
      if (isFinite(mx) && mx > 0 && isFinite(dl) && dl >= mx) return 'exhausted';
      return 'ok';
    }
    return 'gone';
  }

  function fallbackShareUrl(id) { return 'https://example.com/f/' + encodeURIComponent(String(id)); }
  function urlOf(it) {
    if (!it) return '';
    var u = it.url;
    if (typeof u === 'string' && u) {
      /* UI-05（vc96）：只认本站 https://example.com/f/ 开头，或本站相对路径 /f/；
         其余（http、外域、//host 协议相对）一律丢弃，回落成 https://example.com/f/<id> */
      if (/^https:\/\/wb\.club\/f\//i.test(u)) return u;
      if (/^\/f\//.test(u)) return u;
    }
    if (it.id != null && String(it.id) !== '') return fallbackShareUrl(it.id);
    return '';
  }

  function findItem(id) {
    for (var i = 0; i < S.items.length; i++) {
      if (S.items[i] && String(S.items[i].id) === String(id)) return S.items[i];
    }
    return null;
  }

  function isUnready(e) {
    if (!e) return false;
    var code = String(e.code || '');
    if (/^HTTP(404|405|501)$/i.test(code)) return true;
    var msg = String(e.message || '');
    if (msg.indexOf('本机返回格式异常') >= 0) return true;   /* 200 + HTML → WBPC 抛「格式异常」 */
    if (/^HTTP (404|405|501)\b/i.test(msg)) return true;
    return false;
  }

  function errMsgOf(e, fallback) {
    if (isUnready(e)) return UNREADY_MSG;
    return (e && e.message) || fallback;
  }

  /* ---------------- 复制链接 ----------------
     ① navigator.clipboard.writeText → ② 隐藏 textarea + execCommand('copy')
     → ③ 由调用方展开只读输入框，让用户长按/点选复制。 */
  function legacyCopy(text) {
    var ta = null, ok = false;
    try {
      ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.setAttribute('aria-hidden', 'true');
      ta.style.position = 'fixed';
      ta.style.top = '0';
      ta.style.left = '-9999px';
      ta.style.opacity = '0';
      ta.style.fontSize = '16px';   /* 避免 iOS/WebView 聚焦时缩放 */
      document.body.appendChild(ta);
      try { ta.focus(); } catch (e) { /* 忽略 */ }
      try { ta.select(); ta.setSelectionRange(0, text.length); } catch (e) { /* 忽略 */ }
      ok = !!(document.execCommand && document.execCommand('copy') === true);
    } catch (e) { ok = false; }
    try { if (ta && ta.parentNode) ta.parentNode.removeChild(ta); } catch (e) { /* 忽略 */ }
    return ok;
  }
  function copyToClipboard(text) {
    return new Promise(function (resolve) {
      var done = false;
      function finish(ok) { if (done) return; done = true; resolve(!!ok); }
      var p = null;
      try {
        if (global.navigator && global.navigator.clipboard && typeof global.navigator.clipboard.writeText === 'function') {
          p = global.navigator.clipboard.writeText(String(text));
        }
      } catch (e) { p = null; }
      if (p && typeof p.then === 'function') {
        p.then(function () { finish(true); }, function () { finish(legacyCopy(String(text))); });
        return;
      }
      finish(legacyCopy(String(text)));
    });
  }

  /* ---------------- 骨架 ---------------- */
  function buildShell() {
    var root = document.getElementById('shareRoot');
    if (!root) return false;
    root.innerHTML =
      '<div class="shr-page">' +
        '<header class="shr-head">' +
          '<div class="shr-head__txt">' +
            '<h2 class="shr-head__title">分享记录</h2>' +
            '<p class="shr-head__sub">链接公开可读，可随时吊销</p>' +
          '</div>' +
          '<button type="button" class="shr-refresh" id="shrRefresh" data-shr-refresh aria-label="刷新分享记录">' +
            icon('refresh', 'shr-refresh__icon') +
            '<span class="shr-refresh__t">刷新</span>' +
          '</button>' +
        '</header>' +
        '<div class="shr-err" id="shrErr" role="alert" hidden></div>' +
        '<div class="shr-list" id="shrList" role="list" aria-live="polite"></div>' +
      '</div>';
    el.root = root;
    el.list = document.getElementById('shrList');
    el.err = document.getElementById('shrErr');
    el.refresh = document.getElementById('shrRefresh');
    if (!el.list || !el.err) return false;
    S._listHtml = null;
    S._errHtml = null;
    root.addEventListener('click', onClick);
    root.addEventListener('keydown', onKeydown);
    return true;
  }

  /* ---------------- 渲染 ---------------- */
  function chipClass(key) { return 'shr-chip shr-chip--' + (TONES[key] || 'muted'); }

  function downloadsText(it) {
    var dl = num(it.downloads);
    var mx = num(it.max_downloads);
    if (!isFinite(dl) && !isFinite(mx)) return '';
    if (!isFinite(dl)) dl = 0;
    dl = Math.max(0, Math.floor(dl));
    if (isFinite(mx) && mx > 0) return '下载 ' + dl + '/' + Math.floor(mx);
    return '下载 ' + dl + ' 次';
  }

  function cardHTML(it, nowMs) {
    var id = String(it.id);
    var eid = esc(id);
    var key = stateOf(it, nowMs);
    var usable = key === 'ok';
    var name = (it.name == null || String(it.name) === '') ? '未命名文件' : String(it.name);
    var url = urlOf(it);

    var meta = [];
    var sz = fmtSize(it.size);
    if (sz) meta.push('<span class="shr-meta__i">' + esc(sz) + '</span>');
    var dlText = downloadsText(it);
    if (dlText) meta.push('<span class="shr-meta__i">' + esc(dlText) + '</span>');
    var remText = '';
    if (key === 'revoked') remText = '';
    else if (key === 'expired') remText = '已过期';
    else remText = remainingText(it.expires_at, nowMs);
    if (remText) {
      meta.push('<span class="shr-meta__i' + (remText === '已过期' || key === 'expired' || key === 'exhausted' ? ' shr-meta__i--warn' : '') + '">' + esc(remText) + '</span>');
    }
    var ct = createdText(it.created, nowMs);
    if (ct) meta.push('<span class="shr-meta__i shr-meta__i--muted">' + esc(ct) + '</span>');

    var copybox = '';
    if (S.copyFailId === id && usable && url) {
      copybox = '<div class="shr-linkrow">' +
        '<input class="shr-linkbox" type="text" readonly value="' + esc(url) + '" data-shr-link="' + eid + '" aria-label="分享链接，长按复制" spellcheck="false" autocomplete="off">' +
        '<span class="shr-linkrow__hint">长按链接复制</span>' +
      '</div>';
    }

    var acts = '<div class="shr-acts">';
    acts += '<button type="button" class="shr-btn shr-btn--copy' + (S.copiedId === id ? ' is-done' : '') + '" data-shr-copy="' + eid + '"' +
      (usable ? '' : ' disabled aria-disabled="true"') + '>' + (S.copiedId === id ? '已复制' : '复制链接') + '</button>';
    if (usable && url) {
      acts += '<a class="shr-btn shr-btn--open" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">打开' + icon('external', 'shr-btn__icon') + '</a>';
    } else {
      acts += '<button type="button" class="shr-btn shr-btn--open" disabled aria-disabled="true">打开' + icon('external', 'shr-btn__icon') + '</button>';
    }
    if (!it.revoked) {
      if (S.revoking[id]) {
        acts += '<button type="button" class="shr-btn shr-btn--revoke" disabled aria-busy="true">吊销中…</button>';
      } else if (S.confirmId === id) {
        acts += '<button type="button" class="shr-btn shr-btn--danger" data-shr-revoke-confirm="' + eid + '">确认吊销</button>';
        acts += '<button type="button" class="shr-btn shr-btn--cancel" data-shr-cancel="' + eid + '">取消</button>';
      } else {
        acts += '<button type="button" class="shr-btn shr-btn--revoke" data-shr-revoke="' + eid + '" aria-label="吊销 ' + esc(name) + ' 的分享">吊销</button>';
      }
    }
    acts += '</div>';

    return '<article class="shr-row' + (usable ? '' : ' shr-row--gone') + '" role="listitem" data-shr-id="' + eid + '" data-shr-state="' + key + '">' +
      '<div class="shr-row__top">' +
        '<h3 class="shr-name" title="' + esc(name) + '">' + esc(name) + '</h3>' +
        '<span class="' + chipClass(key) + '">' + LABELS[key] + '</span>' +
      '</div>' +
      (meta.length ? '<div class="shr-meta">' + meta.join('') + '</div>' : '') +
      copybox +
      acts +
    '</article>';
  }

  function emptyHTML() {
    return '<div class="shr-empty">' +
      '<span class="shr-empty__icon" aria-hidden="true">' + icon('share') + '</span>' +
      '<p class="shr-empty__t">还没有分享</p>' +
      '<p class="shr-empty__d">在文件或生图结果里点「分享」，或由电脑端创建</p>' +
    '</div>';
  }
  function loadingHTML() {
    var row = '<div class="shr-skel__row">' +
      '<span class="shr-skel__bar shr-skel__bar--name"></span>' +
      '<span class="shr-skel__bar shr-skel__bar--chip"></span>' +
      '<span class="shr-skel__bar shr-skel__bar--meta"></span>' +
      '<span class="shr-skel__bar shr-skel__bar--acts"></span>' +
    '</div>';
    return '<div class="shr-skel" aria-hidden="true">' + row + row + row + '</div>' +
      '<span class="shr-sr">读取中…</span>';
  }

  /* 重绘时如果焦点在列表内某个按钮上，换完 innerHTML 后还给它（轮询刷新不丢焦点）。 */
  function focusKey(n) {
    if (!n || !n.getAttribute) return null;
    var attrs = ['data-shr-copy', 'data-shr-revoke', 'data-shr-revoke-confirm', 'data-shr-cancel', 'data-shr-link'];
    for (var i = 0; i < attrs.length; i++) {
      if (n.hasAttribute(attrs[i])) return { attr: attrs[i], val: n.getAttribute(attrs[i]) };
    }
    return null;
  }
  function findInList(attr, val) {
    if (!el.list) return null;
    var list = el.list.querySelectorAll('[' + attr + ']');
    for (var i = 0; i < list.length; i++) if (list[i].getAttribute(attr) === val) return list[i];
    return null;
  }
  function selectLinkInput(input) {
    if (!input) return;
    try { input.focus(); } catch (e) { /* 忽略 */ }
    try { input.setSelectionRange(0, String(input.value || '').length); } catch (e) { /* 忽略 */ }
  }

  function paint() {
    if (!S.inited || !el.list) return;
    var nowMs = Date.now();

    /* 错误条（页头下方） */
    var errOn = !!S.err;
    var errHtml = errOn
      ? icon('alert', 'shr-err__icon') + '<span class="shr-err__msg">' + esc(S.err) + '</span>' +
        '<button type="button" class="shr-btn shr-btn--retry" data-shr-retry>重试</button>'
      : '';
    if (S._errHtml !== errHtml) {
      el.err.innerHTML = errHtml;
      S._errHtml = errHtml;
      el.err.hidden = !errOn;
    }
    var errCls = 'shr-err' + (S.errKind === 'unready' ? ' shr-err--warn' : '');
    if (el.err.className !== errCls) el.err.className = errCls;

    /* 刷新按钮 */
    if (el.refresh) {
      if (el.refresh.disabled !== !!S.uiBusy) el.refresh.disabled = !!S.uiBusy;
      if (S.uiBusy) el.refresh.classList.add('is-busy'); else el.refresh.classList.remove('is-busy');
      var busyStr = S.uiBusy ? 'true' : 'false';
      if (el.refresh.getAttribute('aria-busy') !== busyStr) el.refresh.setAttribute('aria-busy', busyStr);
      var rt = el.refresh.querySelector('.shr-refresh__t');
      var rtxt = S.uiBusy ? '刷新中' : '刷新';
      if (rt && rt.textContent !== rtxt) rt.textContent = rtxt;
      var label = S.uiBusy ? '正在刷新分享记录' : '刷新分享记录';
      if (el.refresh.getAttribute('aria-label') !== label) el.refresh.setAttribute('aria-label', label);
    }

    /* 列表：有错且无缓存 → 只显示错误条；首次加载 → 读取中；空 → 空态；否则卡片 */
    var html;
    if (S.err && !S.items.length) html = '';
    else if (!S.loaded) html = loadingHTML();
    else if (!S.items.length) html = emptyHTML();
    else {
      html = '<div class="shr-group" role="presentation">';
      for (var i = 0; i < S.items.length; i++) {
        if (S.items[i] && S.items[i].id != null) html += cardHTML(S.items[i], nowMs);
      }
      html += '</div>';
    }

    var busy = S.loading ? 'true' : 'false';
    if (el.list.getAttribute('aria-busy') !== busy) el.list.setAttribute('aria-busy', busy);

    if (S._listHtml === html) return;
    var active = document.activeElement;
    var fk = (active && el.list.contains(active)) ? focusKey(active) : null;
    S._listHtml = html;
    el.list.innerHTML = html;
    if (fk) {
      var target = findInList(fk.attr, fk.val);
      if (target) {
        if (fk.attr === 'data-shr-link') selectLinkInput(target);
        else { try { target.focus(); } catch (e) { /* 忽略 */ } }
      }
    }
  }

  /* ---------------- 列表读取 ---------------- */
  function refresh(manual) {
    if (!S.inited) init();
    if (!S.inited) return Promise.resolve({ ok: false, items: [], error: 'E_NO_ROOT', message: '分享页容器不存在' });
    if (manual) {
      S.uiBusy = true;
      S.inFlight = null;   /* 手动刷新可以顶掉后台轮询的旧请求（seq 作废旧结果） */
    }
    if (S.inFlight) { if (manual) paint(); return S.inFlight; }
    var my = ++S.seq;
    S.loading = true;
    if (!S.loaded) S.uiBusy = true;
    paint();

    var p = C.get('/api/pc/share/list', { timeout: 15000 }).then(function (j) {
      if (my !== S.seq) return { stale: true };
      if (j && j.ok !== false) {
        var items = [];
        if (j && Array.isArray(j.items)) {
          for (var i = 0; i < j.items.length; i++) {
            var it = j.items[i];
            if (it && typeof it === 'object' && it.id != null && String(it.id) !== '') items.push(it);
          }
        }
        S.items = items;
        S.err = '';
        S.errKind = '';
        S.loaded = true;
        if (S.confirmId && !findItem(S.confirmId)) S.confirmId = '';
        if (S.copyFailId && !findItem(S.copyFailId)) S.copyFailId = '';
        return { ok: true, items: items, count: items.length };
      }
      var msg = (j && (j.message || j.error)) || '电脑没有返回分享记录';
      S.err = msg;
      S.errKind = 'error';
      S.loaded = true;
      return { ok: false, error: (j && j.error) || 'E_FAIL', message: msg, items: S.items.slice() };
    }, function (e) {
      if (my !== S.seq) return { stale: true };
      var kind = isUnready(e) ? 'unready' : 'error';
      var msg = (kind === 'unready') ? UNREADY_MSG : ((e && e.message) || '读取分享记录失败');
      S.err = msg;
      S.errKind = kind;
      S.loaded = true;
      return {
        ok: false,
        error: (e && e.code) || 'E_NET',
        message: msg,
        unready: kind === 'unready',
        items: S.items.slice()
      };
    }).then(function (res) {
      if (my !== S.seq) return res;
      S.loading = false;
      S.uiBusy = false;
      if (S.inFlight === p) S.inFlight = null;
      paint();
      return res;
    });
    S.inFlight = p;
    return p;
  }

  /* ---------------- 创建分享 ---------------- */
  function normalizeCreated(j) {
    var it = {}, k;
    for (k in j) if (Object.prototype.hasOwnProperty.call(j, k)) it[k] = j[k];
    if (it.url == null || it.url === '') it.url = urlOf(it);
    if (it.downloads == null) it.downloads = 0;
    if (it.state == null) it.state = it.revoked ? 'gone' : 'ok';
    if (it.created == null) it.created = Date.now() / 1000;
    if (it.expires_at == null && it.expires_hours != null) {
      var base = toMs(it.created), hrs = num(it.expires_hours);
      if (base && isFinite(hrs)) it.expires_at = base / 1000 + hrs * 3600;
    }
    return it;
  }

  function createShare(source, id, opts) {
    id = (id == null ? '' : String(id));
    if (!id) {
      var m0 = '缺少文件编号，无法分享';
      toast(m0, 'err');
      return Promise.resolve({ ok: false, error: 'E_BAD_PARAM', message: m0 });
    }
    var key = source + ':' + id;
    if (S.creating[key]) return S.creating[key];
    if (!C.post) {
      var m1 = '分享功能不可用（核心脚本未就绪）';
      toast(m1, 'err');
      return Promise.resolve({ ok: false, error: 'E_NO_CORE', message: m1 });
    }
    var body = { source: source, id: id };
    if (opts && opts.expires_hours != null) body.expires_hours = opts.expires_hours;
    if (opts && opts.max_downloads != null) body.max_downloads = opts.max_downloads;

    var p = C.post('/api/pc/share/create', body, { timeout: 65000 }).then(function (j) {
      if (j && j.ok !== false && (j.url || (j.id != null && String(j.id) !== ''))) {
        var item = normalizeCreated(j);
        var itemId = (item.id != null) ? String(item.id) : '';
        if (itemId !== '') {
          var rest = [];
          for (var i = 0; i < S.items.length; i++) {
            if (String(S.items[i].id) !== itemId) rest.push(S.items[i]);
          }
          S.items = [item].concat(rest);
          S.loaded = true;
          if (S.visible) refresh(true); else paint();
        }
        var url = urlOf(item);
        toast('已创建分享链接', 'ok');
        var cp = url ? copyToClipboard(url) : Promise.resolve(false);
        cp.then(function (copied) {
          if (copied) {
            toast('链接已复制', 'ok');
            S.copyFailId = '';
            if (itemId !== '') {
              S.copiedId = itemId;
              if (S.visible) paint();
              if (S.copiedTimer) clearTimeout(S.copiedTimer);
              S.copiedTimer = setTimeout(function () {
                if (S.copiedId === itemId) { S.copiedId = ''; if (S.visible) paint(); }
              }, 1600);
            }
          } else {
            toast('已创建，可在分享页复制');
          }
        });
        return j;
      }
      var msg = (j && (j.message || j.error)) || '创建分享失败';
      toast(msg, 'err');
      return { ok: false, error: (j && j.error) || 'E_FAIL', message: msg };
    }, function (e) {
      var msg = errMsgOf(e, '创建分享失败');
      toast(msg, 'err');
      return { ok: false, error: (e && e.code) || 'E_NET', message: msg, unready: isUnready(e) };
    });
    S.creating[key] = p;
    var clear = function () { if (S.creating[key] === p) delete S.creating[key]; };
    p.then(clear, clear);
    return p;
  }

  function createFromJob(jobId, opts) { return createShare('job', jobId, opts); }
  function createFromOutbox(id, opts) { return createShare('outbox', id, opts); }

  /* ---------------- 吊销 ---------------- */
  function revoke(id) {
    id = (id == null ? '' : String(id));
    if (!id) return Promise.resolve({ ok: false, error: 'E_BAD_PARAM', message: '缺少分享编号' });
    if (S.revoking[id]) return S.revoking[id];
    if (!C.post) {
      var mu = '分享功能不可用（核心脚本未就绪）';
      toast(mu, 'err');
      return Promise.resolve({ ok: false, error: 'E_NO_CORE', message: mu });
    }

    var p = C.post('/api/pc/share/revoke', { id: id }, { timeout: 16000 }).then(function (j) {
      if (j && j.ok !== false) {
        var it = findItem(id);
        if (it) {
          it.revoked = true;
          it.revoked_at = (j && j.revoked_at != null) ? j.revoked_at : (Date.now() / 1000);
          it.state = 'gone';
        }
        if (S.confirmId === id) S.confirmId = '';
        S.copyFailId = S.copyFailId === id ? '' : S.copyFailId;
        toast('已吊销', 'ok');
        if (S.visible) refresh(true); else paint();
        return j;
      }
      var msg = (j && (j.message || j.error)) || '吊销失败';
      toast(msg, 'err');
      return { ok: false, error: (j && j.error) || 'E_FAIL', message: msg };
    }, function (e) {
      var msg = errMsgOf(e, '吊销失败');
      toast(msg, 'err');
      return { ok: false, error: (e && e.code) || 'E_NET', message: msg, unready: isUnready(e) };
    });
    S.revoking[id] = p;
    var clear = function () {
      if (S.revoking[id] === p) delete S.revoking[id];
      if (S.visible) paint();
    };
    p.then(clear, clear);
    if (S.visible) paint();
    return p;
  }

  /* ---------------- 卡片交互 ---------------- */
  function onCopy(id) {
    var it = findItem(id);
    if (!it) return;
    if (stateOf(it, Date.now()) !== 'ok') return;
    var url = urlOf(it);
    if (!url) { toast('没有可复制的链接', 'err'); return; }
    copyToClipboard(url).then(function (ok) {
      if (!findItem(id)) { paint(); return; }
      if (ok) {
        S.copyFailId = '';
        S.copiedId = String(id);
        toast('链接已复制', 'ok');
        if (S.visible) paint();
        if (S.copiedTimer) clearTimeout(S.copiedTimer);
        S.copiedTimer = setTimeout(function () {
          if (S.copiedId === String(id)) { S.copiedId = ''; if (S.visible) paint(); }
        }, 1600);
      } else {
        S.copiedId = '';
        S.copyFailId = String(id);
        toast('无法自动复制，请长按链接手动复制', 'err');
        if (S.visible) {
          paint();
          selectLinkInput(findInList('data-shr-link', String(id)));
        }
      }
    });
  }

  function askRevoke(id) {
    var it = findItem(id);
    if (!it || it.revoked === true || S.revoking[id]) return;
    S.confirmId = String(id);
    paint();
    var b = findInList('data-shr-revoke-confirm', String(id));
    if (b) { try { b.focus(); } catch (e) { /* 忽略 */ } }
  }
  function cancelRevoke(id) {
    if (S.confirmId !== String(id)) return;
    S.confirmId = '';
    paint();
    var b = findInList('data-shr-revoke', String(id));
    if (b) { try { b.focus(); } catch (e) { /* 忽略 */ } }
  }
  function doRevoke(id) {
    S.confirmId = '';
    revoke(id);
  }

  function onClick(ev) {
    var n = ev.target;
    while (n && n !== el.root) {
      if (n.getAttribute) {
        if (n.hasAttribute('data-shr-refresh') || n.hasAttribute('data-shr-retry')) {
          if (n.disabled) return;
          refresh(true);
          return;
        }
        if (n.hasAttribute('data-shr-copy')) { onCopy(n.getAttribute('data-shr-copy')); return; }
        if (n.hasAttribute('data-shr-revoke')) { askRevoke(n.getAttribute('data-shr-revoke')); return; }
        if (n.hasAttribute('data-shr-revoke-confirm')) { doRevoke(n.getAttribute('data-shr-revoke-confirm')); return; }
        if (n.hasAttribute('data-shr-cancel')) { cancelRevoke(n.getAttribute('data-shr-cancel')); return; }
        if (n.hasAttribute('data-shr-link')) { selectLinkInput(n); return; }
      }
      n = n.parentNode;
    }
  }

  function onKeydown(ev) {
    var k = ev.key || ev.keyCode;
    if (k === 'Escape' || k === 'Esc' || k === 27) {
      if (S.confirmId) {
        var id = S.confirmId;
        ev.preventDefault();
        cancelRevoke(id);
      }
    }
  }

  /* ---------------- 生命周期 ---------------- */
  function startTimer() {
    if (S.timer) return;
    S.timer = setInterval(function () {
      if (!S.visible) return;
      if (document.hidden) return;
      refresh(false);
    }, POLL_MS);
    /* 旧 WebView 上 setInterval 可能返回 0：不把 0 当「已启动」，用单独标记防重复 */
    if (!S.timer) S.timer = -1;
  }
  function stopTimer() {
    if (S.timer) { clearInterval(S.timer); S.timer = 0; }
  }

  function init() {
    if (S.inited) return;
    if (!buildShell()) return;
    S.inited = true;
    document.addEventListener('visibilitychange', function () {
      if (document.hidden) return;
      if (S.visible) refresh(false);
    });
  }

  function onShow() {
    init();
    if (!S.inited) return;
    S.visible = true;
    S.confirmId = '';
    paint();
    startTimer();
    refresh(true);
  }

  function onHide() {
    S.visible = false;
    S.confirmId = '';
    stopTimer();
  }

  global.WBShare = {
    init: init,
    onShow: onShow,
    onHide: onHide,
    refresh: refresh,
    createFromJob: createFromJob,
    createFromOutbox: createFromOutbox,
    revoke: revoke,
    _S: S
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})(window);
