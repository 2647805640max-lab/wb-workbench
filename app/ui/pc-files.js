/* 私人工作台 0.0.1 · 文件视图（pc-files.js）
 *
 * 电脑本地模型通过 send_to_phone 发来的图片/文件 → PC state/phone_outbox →
 * 手机壳新路由 /api/pc/outbox（列表）、/api/pc/outbox/file?id=（二进制）、
 * /api/pc/outbox/save（POST {id,name}：原生保存到 下载/私人工作台/）。
 * 壳这条链是 classes2.dex 的 PcOutbox（smali 路由补丁）——旧壳没有这些路由时会显示错误，不白屏。
 */
(function (global) {
  'use strict';
  var C = global.WBPC;
  if (!C) return;

  var SEEN_KEY = 'wb_outbox_seen';
  var CACHE_KEY = 'wb_outbox_cache_v2';
  var POLL_MS = 8000;

  var S = {
    inited: false,
    visible: false,
    loading: false,
    seq: 0,
    items: [],
    err: '',
    loaded: false,
    timer: 0,
    sig: '',
    saving: {},
    saved: {},
    sharing: {},     /* outbox id -> true：分享创建请求进行中（防连点；失败恢复） */
    notifiedMax: 0,
    meta: '',
    latest: 0,        /* 时间码：已同步到的最大 ts；下轮带 since 只取更新的 */
    fromCache: false
  };
  var el = {};
  var refreshing = false;

  function noop() {}
  function $(id) { return document.getElementById(id); }
  function esc(s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  }
  function fmtSize(n) {
    n = Number(n) || 0;
    if (n < 1024) return n + ' B';
    if (n < 1048576) return (n / 1024).toFixed(n < 10240 ? 1 : 0) + ' KB';
    return (n / 1048576).toFixed(1) + ' MB';
  }
  function fmtWhen(ts) {
    var d = new Date((Number(ts) || 0) * 1000);
    if (!d.getTime()) return '';
    var p = function (v) { return (v < 10 ? '0' : '') + v; };
    var now = new Date();
    var hm = p(d.getHours()) + ':' + p(d.getMinutes());
    if (d.getFullYear() === now.getFullYear() && d.getMonth() === now.getMonth() && d.getDate() === now.getDate()) return '今天 ' + hm;
    return p(d.getMonth() + 1) + '-' + p(d.getDate()) + ' ' + hm;
  }
  function getSeen() {
    try { var v = Number(global.localStorage.getItem(SEEN_KEY)); return isFinite(v) && v > 0 ? v : 0; } catch (e) { return 0; }
  }
  function setSeen(ts) {
    try { global.localStorage.setItem(SEEN_KEY, String(ts)); } catch (e) { /* 忽略 */ }
  }
  function maxTs(items) {
    var m = 0;
    for (var i = 0; i < (items || []).length; i++) { var t = Number(items[i].ts) || 0; if (t > m) m = t; }
    return m;
  }
  function showDot(on) {
    var d = $('filesDot');
    if (d) d.hidden = !on;
  }

  function buildShell() {
    var root = $('filesRoot');
    if (!root) return false;
    root.innerHTML =
      '<div class="fl-page">' +
        '<div class="fl-bar">' +
          '<span class="fl-bar__title">电脑发来的图片和文件</span>' +
          '<span class="fl-bar__meta" id="flMeta"></span>' +
          '<button class="fl-btn" id="flRefresh" type="button">刷新</button>' +
        '</div>' +
        '<div class="fl-scroll" id="flScroll"></div>' +
      '</div>' +
      '<div class="fl-light" id="flLight" hidden><img id="flLightImg" alt=""></div>';
    el.root = root;
    el.scroll = $('flScroll');
    el.meta = $('flMeta');
    el.light = $('flLight');
    el.lightImg = $('flLightImg');
    var rb = $('flRefresh');
    if (rb) rb.addEventListener('click', function () { refresh(true); });
    if (el.scroll) el.scroll.addEventListener('click', onScrollClick);
    if (el.light) el.light.addEventListener('click', function () { el.light.hidden = true; });
    return true;
  }

  function itemById(id) {
    for (var i = 0; i < S.items.length; i++) if (S.items[i].id === id) return S.items[i];
    return null;
  }

  function onScrollClick(ev) {
    var n = ev.target;
    while (n && n !== el.scroll) {
      if (n.getAttribute) {
        if (n.getAttribute('data-fl-save')) { saveItem(n.getAttribute('data-fl-save')); return; }
        if (n.hasAttribute('data-share-outbox')) { shareItem(n.getAttribute('data-share-outbox')); return; }
        if (n.getAttribute('data-fl-view')) {
          var it = itemById(n.getAttribute('data-fl-view'));
          if (it && el.light && el.lightImg) {
            el.lightImg.src = '/api/pc/outbox/file?id=' + encodeURIComponent(it.id);
            el.lightImg.alt = it.name || '';
            el.light.hidden = false;
          }
          return;
        }
      }
      n = n.parentNode;
    }
  }

  function cardHTML(it) {
    var id = esc(it.id);
    var isImg = it.kind === 'image';
    var h = '<article class="fl-item' + (isImg ? ' fl-item--img' : '') + '" data-fl-id="' + id + '">';
    if (isImg) {
      h += '<div class="fl-thumb" data-fl-view="' + id + '" role="button" tabindex="0" aria-label="查看大图">' +
             '<img src="/api/pc/outbox/file?id=' + encodeURIComponent(it.id) + '" alt="' + esc(it.name || '图片') + '" loading="lazy" data-fl-img="' + id + '">' +
           '</div>';
    }
    h += '<div class="fl-body">' +
           '<div class="fl-name">' + (isImg ? '' : '<span class="fl-ext">' + esc((it.name || '').split('.').pop().slice(0, 6).toUpperCase()) + '</span>') +
             '<span class="fl-name__t">' + esc(it.name || '未命名') + '</span></div>' +
           '<div class="fl-sub">' + esc(fmtSize(it.size)) + ' · ' + esc(fmtWhen(it.ts)) + '</div>' +
           (it.text ? '<div class="fl-caption">' + esc(it.text) + '</div>' : '') +
           '<div class="fl-actions"><button class="fl-act" type="button" data-fl-save="' + id + '">' +
             (S.saved[id] ? '已保存 ✓' : (S.saving[id] ? '保存中…' : '保存到手机')) +
           '</button><button class="fl-act fl-act--share" type="button" data-share-outbox="' + id + '" aria-label="分享 ' + esc(it.name || '文件') + '"' +
             (S.sharing[it.id] ? ' disabled aria-busy="true">分享中…' : '>分享') + '</button></div>' +
         '</div></article>';
    return h;
  }

  function renderList() {
    if (!el.scroll) return;
    var keep = el.scroll.scrollTop;
    var html = '';
    if (S.err) {
      html = '<div class="fl-empty">' + esc(S.err) + '</div>';
    } else if (!S.loaded) {
      html = '<div class="fl-empty">读取中…</div>';
    } else if (!S.items.length) {
      html = '<div class="fl-empty">还没有收到文件。<br>对电脑上的模型说「把这个发到我手机」或「发到工作台」，' +
             '它用 send_to_phone 发来的图片和文件会出现在这里。<br>单个文件 ≤30MB，电脑保留 14 天。</div>';
    } else {
      html = '<div class="fl-note">这些是电脑上本地模型发给你的文件。点图片可看大图；点「保存到手机」存到「下载/私人工作台」。</div>';
      for (var i = 0; i < S.items.length; i++) html += cardHTML(S.items[i]);
    }
    el.scroll.innerHTML = html;
    el.scroll.scrollTop = keep;
  }

  function updateMeta() {
    if (el.meta) el.meta.textContent = S.loaded ? (S.items.length ? (S.items.length + ' 个') : '') : '';
  }

  /* ---- 手机本地缓存 + 时间码增量（2026-12-18）----
     文件清单存 localStorage：打开先画缓存；每轮带 since=<latest> 只取 ts 更新的条目，
     PC 回 {delta:true, items:[新条目], latest, total}。合并后数量与 total 不一致（PC 删过旧条目）
     或收到 badSince → 自动退回全量一次。 */
  function loadCache() {
    try {
      var c = JSON.parse(global.localStorage.getItem(CACHE_KEY) || 'null');
      if (c && Array.isArray(c.items)) {
        S.items = c.items;
        S.latest = Number(c.latest) || 0;
        S.saved = c.saved || {};
        S.loaded = true;
        S.fromCache = true;
        S.sig = '';
      }
    } catch (e) { /* 忽略 */ }
  }
  function saveCache() {
    try {
      global.localStorage.setItem(CACHE_KEY, JSON.stringify({items: S.items, latest: S.latest, saved: S.saved, savedAt: Date.now()}));
    } catch (e) { /* 配额满：忽略 */ }
  }
  function mergeItems(base, add) {
    var map = {};
    var i;
    for (i = 0; i < (add || []).length; i++) if (add[i] && add[i].id) map[add[i].id] = add[i];
    for (i = 0; i < (base || []).length; i++) if (base[i] && base[i].id && !map[base[i].id]) map[base[i].id] = base[i];
    var out = [];
    for (var k in map) if (Object.prototype.hasOwnProperty.call(map, k)) out.push(map[k]);
    out.sort(function (a, b) { return (Number(b.ts) || 0) - (Number(a.ts) || 0); });
    return out.slice(0, 100);
  }
  function applyResult(items, isFull) {
    S.err = '';
    S.loaded = true;
    S.items = items;
    var mx = 0;
    for (var i = 0; i < items.length; i++) { var t = Number(items[i].ts) || 0; if (t > mx) mx = t; }
    S.latest = Math.max(Number(S.latest) || 0, mx);
    var sig = JSON.stringify(items.map(function (x) { return [x.id, x.name, x.size, x.ts, x.kind, x.text || '']; }));
    if (sig !== S.sig) { S.sig = sig; if (S.visible) renderList(); }
    updateMeta();
    saveCache();
    handleSeen(items);
  }

  function refresh(force, full) {
    if (refreshing) return;
    refreshing = true;
    var my = ++S.seq;
    var useSince = !full && S.latest > 0;
    var url = '/api/pc/outbox' + (useSince ? '?since=' + encodeURIComponent(String(S.latest)) : '');
    C.get(url, { timeout: 15000 }).then(function (j) {
      if (my !== S.seq) return;
      refreshing = false; S.loading = false;
      if (!j || j.ok === false) {
        S.err = '读取失败：' + ((j && (j.message || j.error)) || '电脑没有返回文件列表');
        S.loaded = true;
        if (S.visible) renderList();
        return;
      }
      if (j.delta) {
        var merged = mergeItems(S.items, j.items || []);
        var total = Number(j.total);
        if (isFinite(total) && total >= 0 && merged.length !== total && total <= 100) {
          /* 服务端条目数对不上（可能过期清理删了旧条目）→ 拉一次全量 */
          S.loaded = true;
          if (S.visible) { /* 先按合并结果画 */ }
          applyResult(merged, false);
          refreshing = false;
          refresh(true, true);
          return;
        }
        applyResult(merged, false);
        return;
      }
      applyResult((j.items || []).slice(), true);
    }, function (e) {
      if (my !== S.seq) return;
      refreshing = false; S.loading = false;
      S.loaded = true;
      if (S.items.length) { S.stale = true; if (S.visible) { renderList(); updateMeta(); } return; }
      S.err = '连不上电脑：' + ((e && e.message) || '读取失败');
      if (S.visible) { renderList(); updateMeta(); }
    });
  }

  var firstSeenSkipped = false;
  function handleSeen(items) {
    var mx = maxTs(items);
    var seen = getSeen();
    if (!seen && !firstSeenSkipped) {
      /* 第一次用这个页面：已有的老文件只当历史，不弹提醒 */
      firstSeenSkipped = true;
      setSeen(mx);
      S.notifiedMax = mx;
      seen = mx;
    }
    var fresh = [];
    for (var i = 0; i < items.length; i++) if ((Number(items[i].ts) || 0) > seen) fresh.push(items[i]);
    if (S.visible) {
      if (mx > seen) { setSeen(mx); }
      S.notifiedMax = Math.max(S.notifiedMax, mx);
      showDot(false);
      return;
    }
    if (fresh.length) {
      showDot(true);
      if (mx > S.notifiedMax) {
        S.notifiedMax = mx;
        notifyNew(fresh);
      }
    }
  }

  function notifyNew(items) {
    var names = items.map(function (x) { return x.name || '文件'; }).join('、');
    var title = '电脑发来 ' + items.length + ' 个文件';
    var body = names.slice(0, 120);
    try { C.toast(title + '：' + body, 'ok'); } catch (e) { /* 忽略 */ }
    try {
      C.post('/api/notify', { title: title, body: body, high: true }).catch(noop);
    } catch (e) { /* 忽略：通知权限没给也不影响文件页 */ }
  }

  function saveItem(id) {
    var it = itemById(id);
    if (!it || S.saving[id]) return;
    S.saving[id] = true;
    paintSaveBtn(id);
    C.post('/api/pc/outbox/save', { id: it.id, name: it.name || 'file' }, { timeout: 300000 }).then(function (j) {
      S.saving[id] = false;
      if (j && j.ok) {
        S.saved[id] = true;
        C.toast('已保存到手机：' + (j.path || j.name || '下载/私人工作台'), 'ok');
      } else {
        C.toast('保存失败：' + ((j && (j.message || j.error)) || '未知错误'), 'err');
      }
      paintSaveBtn(id);
    }, function (e) {
      S.saving[id] = false;
      C.toast('保存失败（可能 PC 离线或网络慢）：' + ((e && e.message) || ''), 'err');
      paintSaveBtn(id);
    });
  }

  function paintSaveBtn(id) {
    if (!el.scroll) return;
    var btns = el.scroll.querySelectorAll('[data-fl-save]');
    for (var i = 0; i < btns.length; i++) {
      if (btns[i].getAttribute('data-fl-save') !== id) continue;
      btns[i].disabled = !!S.saving[id];
      btns[i].textContent = S.saved[id] ? '已保存 ✓' : (S.saving[id] ? '保存中…' : '保存到手机');
    }
  }

  /* 分享：交给 pc-share.js（WBShare.createFromOutbox）走 /api/pc/share/create；
     成功/失败都由 WBShare toast。这里只负责防连点（data-busy 由 disabled/aria-busy 表达）与失败恢复。 */
  function shareItem(id) {
    if (!id || S.sharing[id]) return;
    if (!global.WBShare || typeof global.WBShare.createFromOutbox !== 'function') {
      C.toast('分享功能不可用：需要新版 App', 'err');
      return;
    }
    S.sharing[id] = true;
    paintShareBtn(id);
    var p = null;
    try { p = global.WBShare.createFromOutbox(id); } catch (e) { p = null; }
    Promise.resolve(p).then(function (res) {
      delete S.sharing[id];
      paintShareBtn(id);
      if (!res) C.toast('分享失败：未知错误', 'err');
      /* res.ok === false：WBShare 已经 toast 过错误；res.ok === true：WBShare 已 toast「已创建分享链接」 */
    }, function (e) {
      delete S.sharing[id];
      paintShareBtn(id);
      C.toast('分享失败：' + ((e && e.message) || '未知错误'), 'err');
    });
  }

  function paintShareBtn(id) {
    if (!el.scroll) return;
    var btns = el.scroll.querySelectorAll('[data-share-outbox]');
    for (var i = 0; i < btns.length; i++) {
      if (btns[i].getAttribute('data-share-outbox') !== id) continue;
      var busy = !!S.sharing[id];
      btns[i].disabled = busy;
      if (busy) { btns[i].setAttribute('aria-busy', 'true'); btns[i].textContent = '分享中…'; }
      else { btns[i].removeAttribute('aria-busy'); btns[i].textContent = '分享'; }
    }
  }

  /* 2026-12-28：文件页可见（S.visible）时保持每 8s 轮询；页面在前台但停在别的 tab 时不再 8s 空转，
     降频为每 OFFVIEW_EVERY 个 tick（6×8s=48s）拉一次 since 增量。该增量仍走 applyResult → handleSeen：
     有新文件时照旧点亮 #filesDot 并 notifyNew()，只是最多晚 48s；#filesDot 依赖这轮轮询，不能简单关掉。 */
  var OFFVIEW_EVERY = 6;
  var tickN = 0;
  function tick() {
    if (document.hidden) return;
    if (!(C.state && C.state.conn === 'ok')) return;
    tickN++;
    if (S.visible) { tickN = 0; refresh(false); return; }
    if (tickN % OFFVIEW_EVERY === 0) refresh(false);
  }
  function startTimer() {
    if (S.timer) return;
    S.timer = setInterval(tick, POLL_MS);
  }

  function init() {
    if (S.inited) return;
    if (!buildShell()) return;
    S.inited = true;
    loadCache();
    startTimer();
    try {
      document.addEventListener('visibilitychange', function () {
        /* 回到前台：立即同步一次（可见时刷新列表；不可见时只更新红点/通知）；隐藏时 tick 自己会停 */
        if (document.hidden) return;
        if (!(C.state && C.state.conn === 'ok')) return;
        tickN = 0;
        refresh(false);
      });
    } catch (e) { /* 忽略 */ }
  }

  function onShow() {
    init();
    S.visible = true;
    renderList();
    refresh(true);
  }
  function onHide() {
    S.visible = false;
    if (el.light) el.light.hidden = true;
  }

  global.WBPCFiles = { init: init, onShow: onShow, onHide: onHide, refresh: refresh, _S: S };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})(window);
