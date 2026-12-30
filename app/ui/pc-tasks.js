/* 私人工作台 0.0.1 · 任务页（pc-tasks.js）
 *
 * 「任务」第三视图：对齐 PC 后端 wb_api 的任务账本与观测：
 *   GET  /api/pc/tasks?limit=100        统一 FIFO 队列（文本 + 图像）列表 + counts
 *   GET  /api/pc/task?id=               单个任务详情（result_full / timeline / params）
 *   POST /api/pc/tasks/abort {id}       中止运行中的文本任务
 *   POST /api/pc/task/delete {id}       删除等待中的任务
 *   GET  /api/pc/agent/unread           未读结果（断线/离开期间的 Agent 产物）
 *   GET  /api/pc/resource               显存 / 内存 / 队列 / 当前模式
 *
 * 暴露 window.WBPCTasks = { init, onShow, onHide }；pc-chat.js 切视图时调用。
 * 页面只通过本机 loopback（原生代理），不接触 PC 令牌。
 */
(function (global) {
  'use strict';
  var C = global.WBPC;

  var T = {
    inited: false,
    visible: false,
    filter: 'all',
    typeFilter: 'all',
    tasks: [],
    counts: null,
    unread: [],
    unreadCount: 0,
    unreadOpen: {},
    unreadExpanded: false,   /* 2026-12-19 Sprint1：未读结果默认折叠成一行，点开再看 */
    hasMore: false,          /* vc96：后端 count 是真实总数，unread 只有前 20 条全文 */
    unreadSids: [],          /* vc96：全部未读 session_id（轻量，最多 500 个） */
    acking: '',              /* vc96：正在标记已读：'' | 'all' | 'u<idx>' */
    shown: 20,               /* 任务列表分页渲染：默认只画 20 张卡 */
    pageSize: 20,
    res: null,
    detail: null,
    detailId: '',
    detailLoading: false,
    detailSeq: 0,
    acting: '',
    aborted: {},
    tasksAt: 0,
    resAt: 0,
    unreadAt: 0,
    verTasks: '',
    verUnread: '',
    tasksFromCache: false,
    busyTasks: false,
    busyRes: false,
    busyUnread: false,
    tasksForce: false,
    resForce: false,
    unreadForce: false,
    timerT: null,
    timerR: null,
    timerU: null,
    reqSeq: 0
  };

  /* DOM 写入缓存：数据没变就不重绘（3s 轮询不闪、不丢选中/滚动） */
  var lastResHtml = '';
  var lastUnreadHtml = '';
  var lastFilterHtml = '';
  var lastListHtml = '';
  var lastDetailHtml = '';
  var UNREAD_SHOW = 6;

  var FILTERS = [
    ['all', '全部'],
    ['waiting', '等待中'],
    ['running', '执行中'],
    ['done', '已完成'],
    ['failed', '失败'],
    ['cancelled', '已停止']
  ];
  /* 2026-12-18 任务页差异化：状态筛选之外再按 任务类型 分（对话/出图），两种维度独立叠加 */
  var TYPE_FILTERS = [
    ['all', '全部类型'],
    ['text', '对话'],
    ['image', '出图']
  ];
  var lastTypeHtml = '';

  function $(id) { return document.getElementById(id); }
  function esc(s) { return C.esc(s); }
  function icon(name, cls) { return C.icon ? C.icon(name, cls) : ''; }
  function nz(v) { return v == null ? '' : String(v); }
  function toast(msg, kind) { try { C.toast(msg, kind); } catch (e) { /* 忽略 */ } }

  function pad2(n) { return n < 10 ? '0' + n : '' + n; }
  function fmtDT(sec) {
    var n = Number(sec);
    if (!(n > 0)) return '—';
    var d = new Date(n * 1000);
    return pad2(d.getMonth() + 1) + '-' + pad2(d.getDate()) + ' ' + pad2(d.getHours()) + ':' + pad2(d.getMinutes());
  }
  function fmtAgo(sec) {
    var n = Number(sec);
    if (!(n > 0)) return '';
    var s = Math.max(0, Math.round(Date.now() / 1000 - n));
    if (s < 8) return '刚刚';
    if (s < 60) return s + ' 秒前';
    if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
    if (s < 86400) return Math.floor(s / 3600) + ' 小时前';
    return Math.floor(s / 86400) + ' 天前';
  }
  function fmtGB(mb) {
    var n = Number(mb);
    if (!(n > 0)) return '—';
    return (n / 1024).toFixed(1) + ' GB';
  }
  function shortTxt(s, max) {
    s = String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
    if (s.length <= max) return s;
    return s.slice(0, max) + '…';
  }
  function clipText(s, max) {
    s = String(s == null ? '' : s);
    if (s.length <= max) return s;
    return s.slice(0, max) + '…';
  }
  function fmtGBn(mb) {
    var n = Number(mb);
    if (!(n >= 0) || !isFinite(n)) return '—';
    return (n / 1024).toFixed(1);
  }
  function copyText(text) {
    function legacy() {
      try {
        var ta = document.createElement('textarea');
        ta.value = text;
        ta.setAttribute('readonly', 'readonly');
        ta.style.position = 'fixed';
        ta.style.top = '-1000px';
        ta.style.left = '0';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        try { ta.focus(); ta.select(); ta.setSelectionRange(0, ta.value.length); } catch (e) { /* 忽略 */ }
        var ok = false;
        try { ok = document.execCommand('copy'); } catch (e2) { ok = false; }
        if (ta.parentNode) ta.parentNode.removeChild(ta);
        return !!ok;
      } catch (e3) {
        return false;
      }
    }
    try {
      if (global.navigator && global.navigator.clipboard && global.navigator.clipboard.writeText) {
        return global.navigator.clipboard.writeText(text).then(function () { return true; }, function () { return legacy(); });
      }
    } catch (e) { /* 忽略 */ }
    return Promise.resolve(legacy());
  }

  function stateKey(t) {
    var s = String((t && t.state) || '').toLowerCase();
    if (s === 'queued' || s === 'pending') return 'waiting';
    if (s === 'canceled' || s === 'aborted') return 'cancelled';
    if (s === 'error') return 'failed';
    if (s === 'ok' || s === 'success' || s === 'completed') return 'done';
    return s;
  }
  function unreadStateKey(status) {
    var s = String(status == null ? '' : status).toLowerCase();
    if (s === 'done' || s === 'ok' || s === 'success' || s === 'completed' || s === 'complete') return 'done';
    if (s === 'failed' || s === 'error' || s === 'fail') return 'failed';
    if (s === 'cancelled' || s === 'canceled' || s === 'aborted' || s === 'stopped') return 'cancelled';
    if (s === 'running' || s === 'executing') return 'running';
    if (s === 'waiting' || s === 'queued') return 'waiting';
    return s || 'done';
  }
  function stateTextByKey(s) {
    if (s === 'waiting') return '排队中';
    if (s === 'running') return '执行中';
    if (s === 'done') return '已完成';
    if (s === 'failed') return '失败';
    if (s === 'cancelled') return '已停止';
    return s || '未知';
  }
  function stateText(t) {
    var s = stateKey(t);
    if (s === 'waiting') return '排队中';
    if (s === 'running') return '执行中';
    if (s === 'done') return '已完成';
    if (s === 'failed') return '失败';
    if (s === 'cancelled') return '已停止';
    return s || '未知';
  }
  function kindText(t) {
    return t && t.kind === 'image' ? '出图' : (t && t.kind === 'text' ? '对话' : (t && t.kind) || '任务');
  }
  function kindBucket(t) { return t && t.kind === 'image' ? 'image' : 'text'; }
  function fmtDur(sec) {
    var n = Math.max(1, Math.round(Number(sec) || 0));
    if (n < 60) return n + ' 秒';
    var m = Math.floor(n / 60), s = n % 60;
    if (m < 60) return m + ' 分' + (s ? ' ' + s + ' 秒' : '');
    return Math.floor(m / 60) + ' 时 ' + (m % 60) + ' 分';
  }

  /* ---------------- 数据 ---------------- */
  function isConn() { return !!(C && C.state && C.state.conn === 'ok'); }

  /* ---- 本地缓存（2026-12-18）：任务列表/未读结果留手机上，带内容版本 ver 做增量对齐 ----
   * 任务页每 3s 轮询；原来每次都拿 24.8KB 全表。现在带 ver 去问，没变时 PC 只回 ~90B
   * notModified；本地缓存还在就先用缓存画一屏，不必等网络。localStorage 只存这两份（不存令牌）。 */
  var LS_TASKS = 'wb_tasks_cache_v2', LS_UNREAD = 'wb_unread_cache_v2';
  function lsGet(k) {
    try { var s = global.localStorage.getItem(k); return s ? JSON.parse(s) : null; } catch (e) { return null; }
  }
  function lsSet(k, v) {
    try { global.localStorage.setItem(k, JSON.stringify(v)); } catch (e) { /* 配额满：忽略 */ }
  }
  function restoreTasksCache() {
    var c = lsGet(LS_TASKS);
    if (c && Array.isArray(c.items)) {
      T.tasks = c.items;
      T.counts = c.counts || null;
      T.verTasks = c.ver || '';
      T.tasksAt = 0;              /* 0 → 允许立刻联网校验 */
      T.tasksFromCache = true;
    }
    var u = lsGet(LS_UNREAD);
    if (u && Array.isArray(u.unread)) {
      T.unread = u.unread;
      T.unreadCount = Number(u.count) || 0;
      T.hasMore = !!u.hasMore || T.unreadCount > T.unread.length;
      T.unreadSids = Array.isArray(u.sids) ? u.sids.slice(0, 500) : [];
      T.verUnread = u.ver || '';
      T.unreadAt = 0;
    }
  }
  function saveTasksCache() {
    if (!T.verTasks) return;
    lsSet(LS_TASKS, {ver: T.verTasks, counts: T.counts, items: T.tasks, savedAt: Date.now()});
  }
  function saveUnreadCache() {
    if (!T.verUnread && !(T.unreadAt > 0)) return;
    lsSet(LS_UNREAD, {ver: T.verUnread, count: T.unreadCount, hasMore: !!T.hasMore, sids: T.unreadSids || [], unread: T.unread, savedAt: Date.now()});
  }
  function applyTasks(j) {
    var items = (j.items || []).slice();
    for (var i = 0; i < items.length; i++) items[i] = guardState(items[i] && items[i].id, items[i]);
    T.tasks = items;
    T.counts = j.counts || null;
    T.verTasks = j.ver || '';
    T.tasksAt = Date.now();
    T.tasksFromCache = false;
    renderTasks();
    if (T.detailId) updateDetailFromList();
    saveTasksCache();
  }

  function loadTasks(force) {
    if (!T.visible || !isConn()) return Promise.resolve();
    if (T.busyTasks) { if (force) T.tasksForce = true; return Promise.resolve(); }
    if (!force && T.tasksAt && Date.now() - T.tasksAt < 1800) return Promise.resolve();
    T.busyTasks = true;
    var url = '/api/pc/sync/tasks?limit=100' + (T.verTasks ? '&ver=' + encodeURIComponent(T.verTasks) : '');
    return C.get(url, { timeout: 15000 }).then(function (j) {
      T.busyTasks = false;
      if (j && j.ok !== false) {
        if (j.notModified) {
          T.tasksAt = Date.now();
          if (j.counts) T.counts = j.counts;
        } else {
          applyTasks(j);
        }
      }
      if (T.tasksForce) {
        T.tasksForce = false;
        if (T.visible && isConn()) loadTasks(true);
      }
    }, function () {
      T.busyTasks = false;
      if (T.tasksForce) {
        T.tasksForce = false;
        if (T.visible && isConn()) loadTasks(true);
      }
    });
  }

  /* 实时指标：优先走精简的 /api/pc/sync/live（不含 brief 正文 ~9KB），旧壳没有这条路由时退回
     /api/pc/resource（28.8KB，向后兼容）。 */
  function fetchLive() {
    return C.get('/api/pc/sync/live', { timeout: 10000 }).then(function (j) {
      if (j && j.ok !== false && (j.gpu || j.queue || j.ram || j.mode)) return j;
      return C.get('/api/pc/resource', { timeout: 10000 });
    }, function () {
      return C.get('/api/pc/resource', { timeout: 10000 });
    });
  }

  function loadResource(force) {
    if (!T.visible || !isConn()) return Promise.resolve();
    if (T.busyRes) { if (force) T.resForce = true; return Promise.resolve(); }
    if (!force && T.resAt && Date.now() - T.resAt < 3500) return Promise.resolve();
    T.busyRes = true;
    return fetchLive().then(function (j) {
      T.busyRes = false;
      if (j && j.ok !== false) {
        T.res = j;
        T.resAt = Date.now();
        renderRes();
      }
      if (T.resForce) {
        T.resForce = false;
        if (T.visible && isConn()) loadResource(true);
      }
    }, function () {
      T.busyRes = false;
      if (T.resForce) {
        T.resForce = false;
        if (T.visible && isConn()) loadResource(true);
      }
    });
  }

  function loadUnread(force) {
    if (!T.visible || !isConn()) return Promise.resolve();
    if (T.busyUnread) { if (force) T.unreadForce = true; return Promise.resolve(); }
    if (!force && T.unreadAt && Date.now() - T.unreadAt < 5000) return Promise.resolve();
    T.busyUnread = true;
    var uurl = '/api/pc/sync/unread' + (T.verUnread ? '?ver=' + encodeURIComponent(T.verUnread) : '');
    return C.get(uurl, { timeout: 10000 }).then(function (j) {
      T.busyUnread = false;
      if (j && j.ok !== false) {
        if (j.notModified) {
          T.unreadAt = Date.now();
          if (j.count != null) T.unreadCount = Math.max(0, Number(j.count) || 0);
          if (j.hasMore != null) T.hasMore = !!j.hasMore;
          if (Array.isArray(j.sids)) T.unreadSids = j.sids.slice(0, 500);
          renderUnread();
          syncNavBadge(T.unreadCount);
        } else {
          var arr = (j.unread || j.items || []);
          T.unread = Array.isArray(arr) ? arr.slice() : [];
          var cnt = Number(j.count);
          T.unreadCount = isFinite(cnt) && j.count != null ? Math.max(0, cnt) : T.unread.length;
          T.hasMore = (j.hasMore != null) ? !!j.hasMore : (T.unreadCount > T.unread.length);
          if (Array.isArray(j.sids)) T.unreadSids = j.sids.slice(0, 500);
          T.verUnread = j.ver || '';
          T.unreadAt = Date.now();
          T.unreadOpen = {};
          renderUnread();
          saveUnreadCache();
        }
      }
      if (T.unreadForce) {
        T.unreadForce = false;
        if (T.visible && isConn()) loadUnread(true);
      }
    }, function () {
      T.busyUnread = false;
      if (T.unreadForce) {
        T.unreadForce = false;
        if (T.visible && isConn()) loadUnread(true);
      }
    });
  }

  function refreshAll(force) {
    loadResource(!!force);
    loadUnread(!!force);
    loadTasks(!!force);
  }

  /* ---------------- 渲染：资源条 ---------------- */
  function renderRes() {
    var box = $('taskRes');
    if (!box) return;
    var r = T.res;
    var html = '';
    if (!r) {
      html = '<span class="tk-res__item tk-res__muted">资源状态读取中…</span>';
    } else {
      var gpu = r.gpu || {};
      var q = r.queue || {};
      var total = gpu.vram_total_mb != null ? gpu.vram_total_mb : gpu.total_mb;
      var used = gpu.vram_used_mb != null ? gpu.vram_used_mb : gpu.used_mb;
      var free = gpu.vram_free_mb;
      if (used == null && total != null && free != null) used = Number(total) - Number(free);
      var parts = [];
      if (used != null && total != null && Number(total) > 0) {
        parts.push('<span class="tk-res__item" data-res="vram">显存 <b>' + esc(fmtGBn(used)) + '</b> / <b>' + esc(fmtGBn(total)) + '</b> GB</span>');
      } else if (used != null) {
        parts.push('<span class="tk-res__item" data-res="vram">显存 <b>' + esc(fmtGBn(used)) + '</b> GB</span>');
      } else {
        parts.push('<span class="tk-res__item" data-res="vram">显存 —</span>');
      }
      var ram = r.ram || {};
      var ramFree = ram.free_mb != null ? ram.free_mb : ram.free;
      if (ramFree != null) {
        parts.push('<span class="tk-res__item" data-res="ram">内存空闲 <b>' + esc(fmtGBn(ramFree)) + '</b> GB</span>');
      }
      var running = q.running;
      var waiting = q.waiting;
      if (running == null && waiting == null) {
        var c = filterCounts();
        running = c.running;
        waiting = c.waiting;
      }
      parts.push('<span class="tk-res__item" data-res="queue">队列 执行 <b>' + esc(running != null ? running : 0) + '</b> · 等待 <b>' + esc(waiting != null ? waiting : 0) + '</b></span>');
      var mode = String(r.mode || '');
      var modeTxt = '—';
      var warn = false;
      if (r.switching || mode === 'switching') { modeTxt = '切换中'; warn = true; }
      else if (mode === 'image') modeTxt = '图像引擎';
      else if (mode === 'text') modeTxt = '文本引擎';
      else if (mode) modeTxt = mode;
      parts.push('<span class="tk-res__item' + (warn ? ' is-warn' : '') + '" data-res="mode">模式 ' + esc(modeTxt) + '</span>');
      html = parts.join('<span class="tk-res__sep" aria-hidden="true">·</span>');
    }
    if (html === lastResHtml) return;
    lastResHtml = html;
    box.innerHTML = html;
  }

  /* ---------------- 渲染：未读结果 ---------------- */
  /* vc96（用户反馈 1）：未读 ack —— 全部已读 ?clear=1；单条已读 ?clear=1&sid=<session_id>。成功后本地清零并落缓存。 */
  function unreadSidOf(u, idx) {
    var s = '';
    if (u) {
      if (u.session_id != null && u.session_id !== '') s = u.session_id;
      else if (u.sid != null && u.sid !== '') s = u.sid;
      else if (u.sessionId != null && u.sessionId !== '') s = u.sessionId;
    }
    if ((s === '' || s == null) && T.unreadSids && T.unreadSids.length && idx != null && T.unreadSids[idx] != null) s = T.unreadSids[idx];
    return String(s == null ? '' : s);
  }
  function ackUnread(which) {
    if (T.acking) return;
    if (!isConn()) { toast('未连接电脑，稍后再试', 'warn'); return; }
    var whichStr = String(which == null ? '' : which);
    var isAll = whichStr === 'all';
    var idx = -1, sid = '';
    if (!isAll) {
      idx = parseInt(whichStr, 10);
      if (!(idx >= 0)) return;
      sid = unreadSidOf(T.unread && T.unread[idx], idx);
      if (!sid) { toast('这条结果没有会话编号，无法单独标记；可点「全部已读」', 'warn'); return; }
    }
    T.acking = isAll ? 'all' : ('u' + idx);
    renderUnread();
    var url = '/api/pc/sync/unread?clear=1' + (sid ? '&sid=' + encodeURIComponent(sid) : '');
    C.get(url, { timeout: isAll ? 20000 : 15000 }).then(function (j) {
      T.acking = '';
      if (j && j.ok === false) {
        toast('标记已读失败：' + ((j && (j.message || j.error)) || '未知错误'), 'error');
        renderUnread();
        loadUnread(true);
        return;
      }
      /* vc96 修复验收补充：服务端可能 ok:true 但 cleared=0（幽灵/并发）——不能乐观移除 */
      var _before = Number(T.unreadCount) || 0;
      var _after = (j && j.count != null && isFinite(Number(j.count))) ? Math.max(0, Number(j.count)) : null;
      var _cleared = (j && j.cleared != null) ? Number(j.cleared) : null;
      if (_cleared === 0 && _after != null && !(_after < _before)) {
        T.verUnread = '';
        toast('未读没有清掉，正在刷新…', 'warn');
        renderUnread();
        loadUnread(true);
        return;
      }
      if (sid) {
        var out = [];
        var list = T.unread || [];
        for (var k = 0; k < list.length; k++) {
          if (k === idx) continue;
          if (String(unreadSidOf(list[k], k)) === sid) continue;
          out.push(list[k]);
        }
        T.unread = out;
        var rem = (j && j.count != null && isFinite(Number(j.count))) ? Math.max(0, Number(j.count)) : Math.max(0, (Number(T.unreadCount) || 0) - 1);
        T.unreadCount = rem;
        T.hasMore = rem > T.unread.length;
        toast('已标为已读', 'ok');
      } else {
        T.unread = [];
        T.unreadCount = 0;
        T.hasMore = false;
        T.unreadSids = [];
        toast('已全部标为已读', 'ok');
      }
      T.verUnread = '';
      T.unreadAt = Date.now();
      T.unreadOpen = {};
      renderUnread();
      syncNavBadge(T.unreadCount);
      saveUnreadCache();
    }, function (e) {
      T.acking = '';
      toast('标记已读失败：' + ((e && e.message) || '网络错误，请稍后重试'), 'error');
      renderUnread();
      loadUnread(true);
    });
  }

  /* vc91：底部「任务」栏 badge 与未读计数同步（renderUnread 钩子；离开任务页后保留，不回零） */
  function syncNavBadge(count) {
    try {
      var b = document.getElementById('navTasksBadge');
      if (!b) return;
      var n = Math.max(0, Number(count) || 0);
      if (n > 0) {
        b.textContent = n > 99 ? '99+' : String(n);
        b.hidden = false;
      } else {
        b.textContent = '';
        b.hidden = true;
      }
    } catch (e) { /* 忽略：badge 只是增强，不影响任务页 */ }
  }

  function renderUnread() {
    var box = $('tasksUnread');
    var list = T.unread || [];
    var count = Number(T.unreadCount);
    if (!isFinite(count) || count < 0) count = list.length;
    syncNavBadge(count);
    if (!box) return;
    if (!(count > 0)) {
      if (lastUnreadHtml !== '' || !box.hidden) {
        lastUnreadHtml = '';
        box.hidden = true;
        box.innerHTML = '';
        if (box.classList) box.classList.remove('is-collapsed');
      }
      return;
    }
    var expanded = !!T.unreadExpanded;
    if (box.classList) box.classList.toggle('is-collapsed', !expanded);
    if (!expanded) {
      /* Sprint1（2026-12-19）：未读默认收成一行，把任务列表抢回首屏；点这行再展开原有明细 */
      var ackAllBusy = T.acking === 'all';
      var sum = '<div class="tk-unread__bar" style="display:flex;align-items:center;gap:6px">' +
        '<button type="button" class="tk-unread__summary" data-unread-toggle="1" aria-expanded="false" style="flex:1 1 auto;min-width:0">' +
        '<span class="tk-unread__dot" aria-hidden="true"></span>' +
        '<span class="tk-unread__title">' + esc(count) + ' 条未读结果</span>' +
        '<span class="tk-unread__hint">来自电脑 · 点开查看</span>' +
        icon('chevron', 'tk-unread__foldic') +
        '</button>' +
        '<button type="button" class="tk-btn tk-btn--ghost tk-btn--sm" data-unread-ack="all"' + (ackAllBusy ? ' disabled aria-busy="true"' : '') + ' style="flex:none">' + (ackAllBusy ? '标记中…' : '全部已读') + '</button>' +
        '</div>';
      if (sum !== lastUnreadHtml || box.hidden) {
        lastUnreadHtml = sum;
        box.hidden = false;
        box.innerHTML = sum;
      }
      return;
    }
    var show = list.slice(0, UNREAD_SHOW);
    var ackAllBusy2 = T.acking === 'all';
    var h = '<div class="tk-unread__head"><span class="tk-unread__dot" aria-hidden="true"></span><span class="tk-unread__title">' + esc(count) + ' 条未读结果</span><span class="tk-unread__hint">来自电脑的新结果</span>' +
      '<button type="button" class="tk-btn tk-btn--ghost tk-btn--sm" data-unread-ack="all"' + (ackAllBusy2 ? ' disabled aria-busy="true"' : '') + '>' + (ackAllBusy2 ? '标记中…' : '全部已读') + '</button>' +
      '<button type="button" class="tk-unread__fold" data-unread-toggle="1" aria-expanded="true">收起' + icon('chevron') + '</button></div>';
    if (!show.length) {
      h += '<p class="tk-unread__empty">有新的结果还没看，请到 PC 会话里查看。</p>';
    } else {
      h += '<div class="tk-unread__list">';
      for (var i = 0; i < show.length; i++) {
        var u = show[i] || {};
        var text = (typeof u.text === 'string') ? u.text : '';
        var previewRaw = (typeof u.preview === 'string') ? u.preview : '';
        var preview = shortTxt(previewRaw || text, 90);
        var open = !!T.unreadOpen[i];
        var st = unreadStateKey(u.status);
        var title = shortTxt(u.title || '未命名结果', 40);
        var meta = ['<span class="tk-state tk-state--' + esc(st) + '">' + esc(stateTextByKey(st)) + '</span>'];
        if (u.chars) meta.push('<span>' + esc(u.chars) + ' 字</span>');
        if (u.seconds != null && Number(u.seconds) > 0) meta.push('<span>' + esc(Math.round(Number(u.seconds))) + ' 秒</span>');
        h += '<div class="tk-unread__item' + (open ? ' is-open' : '') + '">';
        h += '<div class="tk-unread__row" role="button" tabindex="0" data-unread-idx="' + i + '" aria-expanded="' + (open ? 'true' : 'false') + '">'
          + '<div class="tk-unread__line"><span class="tk-unread__t">' + esc(title) + '</span><span class="tk-unread__at">' + esc(fmtDT(u.at)) + '</span></div>'
          + '<div class="tk-unread__meta">' + meta.join('') + '<span class="tk-unread__more">' + (open ? '收起' : '展开') + '</span><span class="tk-unread__chev" aria-hidden="true">' + icon('chevron') + '</span>'
          + '<button type="button" class="tk-btn tk-btn--ghost tk-btn--sm tk-unread__ack" data-unread-ack="' + i + '"' + (T.acking === ('u' + i) ? ' disabled aria-busy="true"' : '') + '>' + (T.acking === ('u' + i) ? '标记中…' : '已读') + '</button></div>'
          + (open ? '' : '<div class="tk-unread__preview">' + esc(preview || '（无摘要）') + '</div>')
          + '</div>';
        if (open) {
          if (text) {
            h += '<div class="tk-unread__body">' + esc(text) + '</div>'
              + '<div class="tk-unread__acts"><button type="button" class="tk-btn tk-btn--ghost tk-btn--sm" data-unread-copy="' + i + '">' + icon('copy') + '<span>复制全文</span></button></div>';
          } else {
            h += '<div class="tk-unread__note">正文在 PC 会话里</div>';
          }
        }
        h += '</div>';
      }
      h += '</div>';
      var more = count - show.length;
      if (more > 0) h += '<p class="tk-unread__foot">还有 ' + esc(more) + ' 条未读，请到 PC 会话查看。</p>';
    }
    if (h === lastUnreadHtml) {
      if (box.hidden) box.hidden = false;
      return;
    }
    lastUnreadHtml = h;
    box.hidden = false;
    box.innerHTML = h;
  }

  /* ---------------- 渲染：筛选 + 列表 ---------------- */
  function filterCounts() {
    var c = T.counts || {};
    var tasks = T.tasks || [];
    function cnt(key) {
      if (c[key] != null) return Number(c[key]) || 0;
      var n = 0;
      for (var i = 0; i < tasks.length; i++) if (stateKey(tasks[i]) === key) n++;
      return n;
    }
    return {
      all: c.all != null ? Number(c.all) || 0 : tasks.length,
      waiting: cnt('waiting'),
      running: cnt('running'),
      done: cnt('done'),
      failed: cnt('failed')
    };
  }

  function renderFilters() {
    var box = $('tasksFilters');
    if (!box) return;
    var c = filterCounts();
    var h = '';
    for (var i = 0; i < FILTERS.length; i++) {
      var k = FILTERS[i][0];
      h += '<button type="button" class="tk-chip' + (T.filter === k ? ' is-on' : '') + '" data-task-filter="' + k + '" aria-pressed="' + (T.filter === k ? 'true' : 'false') + '">' +
        esc(FILTERS[i][1]) + ' <span class="tk-chip__n">' + esc(c[k] != null ? c[k] : 0) + '</span></button>';
    }
    if (h === lastFilterHtml) return;
    lastFilterHtml = h;
    box.innerHTML = h;
  }

  function renderTypeFilters() {
    var box = $('tasksTypeFilters');
    if (!box) return;
    var c = {all: 0, text: 0, image: 0};
    var list = T.tasks || [];
    for (var i = 0; i < list.length; i++) {
      if (!list[i]) continue;
      c.all++;
      c[kindBucket(list[i])]++;
    }
    var h = '';
    for (var j = 0; j < TYPE_FILTERS.length; j++) {
      var k = TYPE_FILTERS[j][0];
      h += '<button type="button" class="tk-chip tk-chip--type' + (T.typeFilter === k ? ' is-on' : '') + '" data-task-type="' + k + '" aria-pressed="' + (T.typeFilter === k ? 'true' : 'false') + '">' +
        esc(TYPE_FILTERS[j][1]) + ' <span class="tk-chip__n">' + esc(c[k] || 0) + '</span></button>';
    }
    if (h === lastTypeHtml) return;
    lastTypeHtml = h;
    box.innerHTML = h;
  }

  function filteredTasks() {
    var out = [];
    var list = T.tasks || [];
    for (var i = 0; i < list.length; i++) {
      var t = list[i];
      if (!t) continue;
      if (T.filter !== 'all' && stateKey(t) !== T.filter) continue;
      if (T.typeFilter !== 'all' && kindBucket(t) !== T.typeFilter) continue;
      out.push(t);
    }
    out.sort(function (a, b) {
      var ca = Number(a.created) || 0, cb = Number(b.created) || 0;
      if (cb !== ca) return cb - ca;
      return String(b.id || '').localeCompare(String(a.id || ''));
    });
    return out;
  }

  function taskCard(t) {
    var st = stateKey(t);
    var pos = Number(t.position) || 0;
    var h = '<div class="tk-card" data-task-id="' + esc(t.id) + '" role="button" tabindex="0">';
    h += '<div class="tk-card__top">';
    h += '<span class="tk-kind tk-kind--' + esc(t.kind === 'image' ? 'image' : 'text') + '">' + icon(t.kind === 'image' ? 'image' : 'chat') + '<span>' + esc(kindText(t)) + '</span></span>';
    h += '<span class="tk-title">' + esc(shortTxt(t.title || '未命名任务', 48)) + '</span>';
    h += '<span class="tk-state tk-state--' + esc(st) + '">' + esc(stateText(t)) + '</span>';
    h += '</div>';
    h += '<div class="tk-card__meta">';
    var meta = [];
    if (st === 'waiting' && pos > 0) meta.push('第 ' + pos + ' 位');
    if (t.phase && t.phase !== stateText(t)) meta.push(String(t.phase));
    if (t.created) meta.push(fmtDT(t.created) + ' · ' + fmtAgo(t.created));
    if (t.started && t.finished && Number(t.finished) > Number(t.started)) meta.push('耗时 ' + fmtDur(Number(t.finished) - Number(t.started)));
    if (t.source === 'direct') meta.push('直连');
    h += esc(meta.join(' · '));
    h += '</div>';
    var line = '';
    if (st === 'failed' || st === 'cancelled') line = shortTxt(nz(t.error) || (t.result && t.result.preview) || '', 120);
    else if (st === 'done') line = shortTxt((t.result && t.result.preview) || '', 90);
    else if (st === 'running') line = '正在执行…' + (t.result && t.result.preview ? ' ' + shortTxt(t.result.preview, 60) : '');
    if (line) h += '<div class="tk-card__line' + (st === 'failed' ? ' is-err' : '') + '">' + esc(line) + '</div>';
    h += '</div>';
    return h;
  }

  function renderTasks() {
    if (!$('tasksFilters') || !$('taskList')) return;
    renderFilters();
    renderTypeFilters();
    var list = filteredTasks();
    var box = $('taskList');
    var h = '';
    if (!list.length) {
      var msg = T.filter === 'all' ? '还没有任务' : '这个筛选下没有任务';
      h = '<div class="tk-empty"><div class="tk-empty__t">' + esc(msg) + '</div><div class="tk-empty__s">' + (T.filter === 'all' ? '在对话或生图里发起的任务会出现在这里。' : '切换筛选看看其它任务。') + '</div></div>';
    } else {
      var page = Math.max(T.pageSize || 20, Number(T.shown) || 0);
      var slice = list.slice(0, page);
      for (var i = 0; i < slice.length; i++) h += taskCard(slice[i]);
      var rest = list.length - slice.length;
      if (rest > 0) {
        h += '<button type="button" class="tk-more" id="taskMore" data-task-more="1">加载更多 · 还有 ' + esc(rest) + ' 条</button>';
      } else if (list.length > (T.pageSize || 20)) {
        h += '<div class="tk-list__end">已显示全部 ' + esc(list.length) + ' 条</div>';
      }
    }
    if (h === lastListHtml) return;
    lastListHtml = h;
    box.innerHTML = h;
  }

  /* ---------------- 详情 ---------------- */
  function resultText(t) {
    if (!t) return '';
    var rf = t.result_full;
    if (typeof rf === 'string' && rf) return rf;
    if (rf && typeof rf === 'object') {
      if (typeof rf.text === 'string' && rf.text) return rf.text;
      if (typeof rf.content === 'string' && rf.content) return rf.content;
      if (typeof rf.full === 'string' && rf.full) return rf.full;
    }
    if (typeof t.text === 'string' && t.text) return t.text;
    if (t.result && typeof t.result === 'object' && typeof t.result.text === 'string' && t.result.text) return t.result.text;
    return '';
  }

  function detailStats(t) {
    var res = (t && t.result && typeof t.result === 'object') ? t.result : {};
    var out = [];
    if (res.chars != null && isFinite(Number(res.chars))) out.push(['字数', Math.round(Number(res.chars)) + ' 字']);
    if (res.seconds != null && isFinite(Number(res.seconds))) out.push(['耗时', Math.round(Number(res.seconds)) + ' 秒']);
    if (res.model) out.push(['模型', String(res.model)]);
    if (res.rounds != null && isFinite(Number(res.rounds))) out.push(['轮次', String(res.rounds)]);
    if (res.tool_count != null && isFinite(Number(res.tool_count))) out.push(['工具调用', String(res.tool_count) + ' 次']);
    if (res.thinking_chars != null && Number(res.thinking_chars) > 0) out.push(['思考', Math.round(Number(res.thinking_chars)) + ' 字']);
    return out;
  }

  function timelineHtml(tl) {
    if (!Array.isArray(tl) || !tl.length) return '';
    var h = '<div class="tk-detail__label">时间线</div><div class="tk-timeline">';
    var cands = ['t', 'at', 'ts', 'time', 'created'];
    for (var i = 0; i < tl.length; i++) {
      var x = tl[i];
      if (x == null) continue;
      if (typeof x === 'string') { h += '<div class="tk-tl__row"><span class="tk-tl__n">' + esc(x) + '</span></div>'; continue; }
      if (typeof x !== 'object') { h += '<div class="tk-tl__row"><span class="tk-tl__n">' + esc(String(x)) + '</span></div>'; continue; }
      var known = x.state != null || x.note != null || x.message != null;
      if (!known) {
        var js = '';
        try { js = JSON.stringify(x); } catch (e) { js = ''; }
        h += '<div class="tk-tl__row"><span class="tk-tl__n">' + esc(js) + '</span></div>';
        continue;
      }
      var raw = null;
      for (var c = 0; c < cands.length; c++) {
        if (x[cands[c]] != null && Number(x[cands[c]]) > 0) { raw = x[cands[c]]; break; }
      }
      var st = stateKey({ state: x.state });
      var note = x.note != null ? x.note : (x.message != null ? x.message : '');
      h += '<div class="tk-tl__row">'
        + (raw != null ? '<span class="tk-tl__t">' + esc(fmtDT(raw)) + '</span>' : '')
        + '<span class="tk-tl__s">' + esc(stateTextByKey(st)) + '</span>'
        + (note ? '<span class="tk-tl__n">' + esc(String(note)) + '</span>' : '')
        + '</div>';
    }
    h += '</div>';
    return h;
  }

  function detailHtml(t) {
    if (!t) return '<div class="tk-empty"><div class="tk-empty__t">读取中…</div></div>';
    var st = stateKey(t);
    var h = '';
    h += '<div class="tk-detail__head">';
    h += '<div class="tk-detail__t">' + esc(t.title || '任务详情') + '</div>';
    h += '<button type="button" class="tk-iconbtn" id="taskDClose" aria-label="关闭详情" title="关闭">' + icon('close') + '</button>';
    h += '</div>';
    h += '<div class="tk-detail__body">';
    h += '<div class="tk-detail__chips"><span class="tk-state tk-state--' + esc(st) + '">' + esc(stateText(t)) + '</span><span class="tk-kind">' + esc(kindText(t)) + '</span>' + (t.engine ? '<span class="tk-kind">' + esc(t.engine) + '</span>' : '') + (t.source === 'direct' ? '<span class="tk-kind">直连</span>' : '') + '</div>';
    if (t.error) h += '<div class="tk-detail__err"><b>错误：</b>' + esc(clipText(t.error, 2000)) + '</div>';
    var rows = [];
    if (t.phase) rows.push(['阶段', t.phase]);
    if (t.id) rows.push(['任务 ID', t.id]);
    if (t.session_id) rows.push(['会话', t.session_id]);
    if (t.job_id) rows.push(['出图任务', t.job_id]);
    if (t.workspace) rows.push(['工作区', t.workspace]);
    if (t.created) rows.push(['创建', fmtDT(t.created)]);
    if (t.started) rows.push(['开始', fmtDT(t.started)]);
    if (t.finished) rows.push(['结束', fmtDT(t.finished)]);
    if (t.started && t.finished && Number(t.finished) > Number(t.started)) rows.push(['耗时', Math.max(1, Math.round(Number(t.finished) - Number(t.started))) + ' 秒']);
    if (t.attempts != null) rows.push(['尝试', String(t.attempts) + (t.retry_max != null ? ' / 最多重试 ' + t.retry_max + ' 次' : '')]);
    if (st === 'waiting' && Number(t.position) > 0) rows.push(['排队位次', '第 ' + t.position + ' 位']);
    if (rows.length) {
      h += '<dl class="tk-kv">';
      for (var i = 0; i < rows.length; i++) h += '<dt>' + esc(rows[i][0]) + '</dt><dd>' + esc(rows[i][1]) + '</dd>';
      h += '</dl>';
    }
    var stats = detailStats(t);
    if (stats.length) {
      h += '<div class="tk-detail__label">结果概览</div><div class="tk-detail__stats">';
      for (var s = 0; s < stats.length; s++) h += '<span class="tk-stat">' + esc(stats[s][0]) + ' <b>' + esc(stats[s][1]) + '</b></span>';
      h += '</div>';
    }
    var txt = resultText(t);
    var preview = (t.result && typeof t.result.preview === 'string') ? t.result.preview : '';
    if (txt) h += '<div class="tk-detail__label">完整结果</div><div class="tk-detail__text">' + esc(txt) + '</div>';
    else if (preview) h += '<div class="tk-detail__label">结果摘要</div><div class="tk-detail__text">' + esc(clipText(preview, 2000)) + '</div>';
    if (t.params && typeof t.params === 'object') {
      var pj = '';
      try { pj = JSON.stringify(t.params, null, 2); } catch (e) { pj = ''; }
      if (pj) h += '<div class="tk-detail__label">参数</div><pre class="tk-detail__pre">' + esc(pj) + '</pre>';
    }
    h += timelineHtml(t.timeline);
    h += '</div>';
    h += '<div class="tk-detail__actions">';
    var acting = T.acting || '';
    var canAbort = st === 'running' && t.kind === 'text';
    var canDelete = st === 'waiting';
    if (canAbort) h += '<button type="button" class="tk-btn tk-btn--danger" id="taskAbort"' + (acting ? ' disabled' : '') + '>' + (acting === 'abort' ? '中止中…' : '中止任务') + '</button>';
    if (canDelete) h += '<button type="button" class="tk-btn tk-btn--ghost" id="taskDelete"' + (acting ? ' disabled' : '') + '>' + (acting === 'delete' ? '删除中…' : '删除任务') + '</button>';
    if (resultText(t)) h += '<button type="button" class="tk-btn tk-btn--ghost" id="taskCopy">' + (T.copiedAt && Date.now() - T.copiedAt < 2500 ? '已复制' : '复制结果') + '</button>';
    h += '<button type="button" class="tk-btn tk-btn--ghost" id="taskDClose2">关闭</button>';
    h += '</div>';
    return h;
  }

  function updateDetailFromList() {
    if (!T.detailId) return;
    var id = String(T.detailId);
    var t = null;
    for (var i = 0; i < T.tasks.length; i++) if (T.tasks[i] && String(T.tasks[i].id) === id) { t = T.tasks[i]; break; }
    if (!t) return;
    t = guardState(id, t);
    var prevState = T.detail ? stateKey(T.detail) : '';
    T.detail = mergeDetail(T.detail, t);
    paintDetail();
    /* 状态发生变化（如 running→done）时补拉一次详情，拿完整结果 / 时间线 */
    if (prevState && stateKey(t) !== prevState && !T.detailLoading && !T.acting) fetchDetail(id);
  }
  function mergeDetail(prev, next) {
    var out = {};
    var k;
    if (prev) for (k in prev) if (Object.prototype.hasOwnProperty.call(prev, k)) out[k] = prev[k];
    if (next) for (k in next) {
      if (!Object.prototype.hasOwnProperty.call(next, k) || next[k] === undefined || next[k] === null) continue;
      if (k === 'result' && typeof next[k] === 'object' && !Array.isArray(next[k])) {
        /* result 是嵌套对象：浅合并，保留详情里才有的统计字段，且不共享引用 */
        var base = (out.result && typeof out.result === 'object') ? out.result : {};
        var merged = {};
        var rk;
        for (rk in base) if (Object.prototype.hasOwnProperty.call(base, rk)) merged[rk] = base[rk];
        for (rk in next[k]) if (Object.prototype.hasOwnProperty.call(next[k], rk)) merged[rk] = next[k][rk];
        out.result = merged;
      } else {
        out[k] = next[k];
      }
    }
    return out;
  }
  function paintDetail() {
    var box = $('taskDetail');
    if (!box) return;
    if (!T.detailId) {
      lastDetailHtml = '';
      if (!box.hidden) box.hidden = true;
      if (box.innerHTML) box.innerHTML = '';
      return;
    }
    var h = '<div class="tk-detail__scrim" id="taskDScrim"></div><div class="tk-detail__sheet" role="dialog" aria-modal="true" aria-label="任务详情">' + detailHtml(T.detail) + '</div>';
    if (h === lastDetailHtml && !box.hidden) return;
    lastDetailHtml = h;
    var activeId = document.activeElement && document.activeElement.id;
    box.hidden = false;
    box.innerHTML = h;
    if (activeId === 'taskDClose' || activeId === 'taskDClose2' || activeId === 'taskAbort' || activeId === 'taskDelete') {
      var ae = $(activeId);
      if (ae && ae.focus) { try { ae.focus({ preventScroll: true }); } catch (e) { /* 忽略 */ } }
    }
  }
  function fetchDetail(id) {
    id = String(id == null ? '' : id);
    if (!id || !isConn()) return;
    var seq = ++T.detailSeq;
    T.detailLoading = true;
    C.get('/api/pc/task?id=' + encodeURIComponent(id), { timeout: 15000 }).then(function (j) {
      if (seq !== T.detailSeq || String(T.detailId) !== id) return;
      T.detailLoading = false;
      if (j && j.ok !== false && j.task) {
        T.detail = mergeDetail(T.detail, guardState(id, j.task));
        paintDetail();
      }
    }, function () {
      if (seq === T.detailSeq) T.detailLoading = false;
      /* 详情补充失败：保留列表里的信息，不打扰用户 */
    });
  }
  function openDetail(id) {
    id = String(id == null ? '' : id);
    T.detailId = id;
    T.detail = null;
    T.acting = '';
    T.detailLoading = false;
    T.detailSeq++;
    T.detail = taskById(id);
    paintDetail();
    if (!id) return;
    var closeBtn = $('taskDClose');
    if (closeBtn && closeBtn.focus) { try { closeBtn.focus({ preventScroll: true }); } catch (e) { /* 忽略 */ } }
    fetchDetail(id);
  }
  function closeDetail() {
    var id = T.detailId;
    T.detailId = '';
    T.detail = null;
    T.acting = '';
    T.detailLoading = false;
    T.detailSeq++;
    paintDetail();
    if (id) focusCard(id);
  }
  function focusCard(id) {
    var box = $('taskList');
    if (!box) return;
    var cards = box.querySelectorAll('[data-task-id]');
    for (var i = 0; i < cards.length; i++) {
      if (cards[i].getAttribute('data-task-id') === String(id)) {
        try { cards[i].focus({ preventScroll: true }); } catch (e) { try { cards[i].focus(); } catch (e2) { /* 忽略 */ } }
        return;
      }
    }
  }

  /* ---------------- 动作 ---------------- */
  function taskById(id) {
    id = String(id == null ? '' : id);
    for (var i = 0; i < T.tasks.length; i++) if (T.tasks[i] && String(T.tasks[i].id) === id) return T.tasks[i];
    return T.detail && String(T.detail.id) === id ? T.detail : null;
  }
  function setTaskStateInList(id, patch) {
    id = String(id == null ? '' : id);
    for (var i = 0; i < T.tasks.length; i++) {
      if (T.tasks[i] && String(T.tasks[i].id) === id) {
        T.tasks[i] = mergeDetail(T.tasks[i], patch);
        return true;
      }
    }
    return false;
  }
  /* 中止成功后短暂压住「又变回 running」的旧列表 / 旧详情响应，避免按钮闪回 */
  function guardState(id, t) {
    if (!t || typeof t !== 'object') return t;
    var key = String(id == null ? '' : id);
    var at = T.aborted[key];
    if (!at) return t;
    if (Date.now() - at > 15000) { delete T.aborted[key]; return t; }
    var s = stateKey(t);
    if (s === 'running' || s === 'waiting') return mergeDetail(t, { state: 'cancelled' });
    return t;
  }

  function abortTask(id) {
    id = String(id == null ? '' : id);
    var t = taskById(id);
    if (!t || stateKey(t) !== 'running' || t.kind !== 'text' || T.acting) return;
    T.acting = 'abort';
    paintDetail();
    C.post('/api/pc/tasks/abort', { id: id }, { timeout: 20000 }).then(function (j) {
      if (j && j.ok === false) {
        T.acting = '';
        if (T.detailId === id) paintDetail();
        toast('中止失败：' + (j.error || '未知错误'), 'error');
        return;
      }
      T.acting = '';
      T.aborted[id] = Date.now();
      toast('已中止', 'ok');
      setTaskStateInList(id, { state: 'cancelled' });
      if (T.detailId === id) {
        T.detail = mergeDetail(T.detail, { state: 'cancelled' });
        paintDetail();
      }
      renderTasks();
      T.tasksAt = 0;
      loadTasks(true);
      if (T.detailId === id && !T.detailLoading) fetchDetail(id);
    }, function (e) {
      T.acting = '';
      if (T.detailId === id) paintDetail();
      toast('中止失败：' + ((e && e.message) || '请稍后重试'), 'error');
    });
  }

  function deleteTask(id) {
    id = String(id == null ? '' : id);
    var t = taskById(id);
    if (!t || stateKey(t) !== 'waiting' || T.acting) return;
    T.acting = 'delete';
    paintDetail();
    C.post('/api/pc/task/delete', { id: id }, { timeout: 20000 }).then(function (j) {
      if (j && j.ok === false) {
        T.acting = '';
        if (T.detailId === id) paintDetail();
        toast('删除失败：' + (j.error || '未知错误'), 'error');
        return;
      }
      T.acting = '';
      toast('已删除', 'ok');
      T.tasks = T.tasks.filter(function (x) { return !(x && String(x.id) === id); });
      T.tasksAt = 0;
      if (T.detailId === id) closeDetail();
      renderTasks();
      loadTasks(true);
    }, function (e) {
      T.acting = '';
      if (T.detailId === id) paintDetail();
      toast('删除失败：' + ((e && e.message) || '请稍后重试'), 'error');
    });
  }

  /* ---------------- 事件 ---------------- */
  function onRootClick(ev) {
    var n = ev.target;
    while (n && n !== T.root) {
      if (n.getAttribute) {
        var f = n.getAttribute('data-task-filter');
        if (f) {
          if (T.filter !== f) { T.filter = f; T.shown = T.pageSize || 20; renderTasks(); }
          return;
        }
        var tf = n.getAttribute('data-task-type');
        if (tf) {
          if (T.typeFilter !== tf) { T.typeFilter = tf; T.shown = T.pageSize || 20; renderTasks(); }
          return;
        }
        if (n.getAttribute('data-task-more')) {
          T.shown = Math.max(T.pageSize || 20, Number(T.shown) || 0) + (T.pageSize || 20);
          renderTasks();
          return;
        }
        var ackWhat = n.getAttribute('data-unread-ack');
        if (ackWhat != null) { ackUnread(ackWhat); return; }
        if (n.getAttribute('data-unread-toggle')) {
          T.unreadExpanded = !T.unreadExpanded;
          renderUnread();
          return;
        }
        if (n.id === 'taskCopy') {
          var tx = resultText(T.detail || {});
          if (!tx) { toast('这条任务没有可复制的正文', 'warn'); return; }
          copyText(tx).then(function (ok) {
            if (ok) { T.copiedAt = Date.now(); toast('已复制结果全文', 'ok'); paintDetail(); }
            else toast('复制失败，请长按选择文字', 'error');
          });
          return;
        }
        var cp = n.getAttribute('data-unread-copy');
        if (cp != null) {
          var ci = parseInt(cp, 10);
          var u = T.unread[ci];
          var txt = (u && typeof u.text === 'string') ? u.text : '';
          if (!txt) { toast('没有可复制的正文', 'warn'); return; }
          copyText(txt).then(function (ok) {
            if (ok) toast('已复制', 'ok');
            else toast('复制失败，请长按选择文字', 'error');
          });
          return;
        }
        var uid = n.getAttribute('data-unread-idx');
        if (uid != null) {
          var i = parseInt(uid, 10);
          T.unreadOpen[i] = !T.unreadOpen[i];
          renderUnread();
          return;
        }
        var tid = n.getAttribute('data-task-id');
        if (tid) { openDetail(tid); return; }
        if (n.id === 'taskRefresh') {
          refreshAll(true);
          n.classList.add('is-spinning');
          setTimeout(function () { n.classList.remove('is-spinning'); }, 700);
          return;
        }
        if (n.id === 'taskDClose' || n.id === 'taskDClose2' || n.id === 'taskDScrim') { closeDetail(); return; }
        if (n.id === 'taskAbort') { abortTask(T.detailId); return; }
        if (n.id === 'taskDelete') { deleteTask(T.detailId); return; }
      }
      n = n.parentNode;
    }
  }

  function onKey(ev) {
    if ((ev.key === 'Escape' || ev.key === 'Esc') && T.detailId) { ev.preventDefault(); closeDetail(); return; }
    var isActivate = ev.key === 'Enter' || ev.key === ' ' || ev.key === 'Spacebar' || ev.keyCode === 13 || ev.keyCode === 32;
    if (isActivate && ev.target && ev.target.getAttribute) {
      if (ev.target.getAttribute('data-task-id') || ev.target.getAttribute('data-unread-idx')) {
        ev.preventDefault();
        ev.target.click();
      }
    }
  }

  /* ---------------- 轮询 / 生命周期 ---------------- */
  function stopTimers() {
    if (T.timerT) { clearInterval(T.timerT); T.timerT = null; }
    if (T.timerR) { clearInterval(T.timerR); T.timerR = null; }
    if (T.timerU) { clearInterval(T.timerU); T.timerU = null; }
  }
  function startTimers() {
    if (T.timerT) return;
    T.timerT = setInterval(function () { if (T.visible && !document.hidden) loadTasks(false); }, 3000);
    T.timerR = setInterval(function () { if (T.visible && !document.hidden) loadResource(); }, 5000);
    T.timerU = setInterval(function () { if (T.visible && !document.hidden) loadUnread(); }, 8000);
  }

  function onShow() {
    if (!ensureInit()) return;
    T.visible = true;
    renderRes();
    renderUnread();
    renderTasks();
    if (isConn()) refreshAll(true);
    startTimers();
  }
  function onHide() {
    T.visible = false;
    stopTimers();
    closeDetail();
  }

  function ensureInit() {
    if (T.inited) return true;
    T.root = $('tasksRoot');
    if (!T.root) return false;
    T.inited = true;
    restoreTasksCache();          /* 先用手机上的缓存画（离线也能看上次的任务/未读） */
    lastResHtml = '';
    lastUnreadHtml = '';
    lastFilterHtml = '';
    lastListHtml = '';
    lastDetailHtml = '';
    T.root.innerHTML =
      '<div class="tk-page">' +
      '  <div class="tk-res" id="taskRes" aria-live="polite" role="button" tabindex="0" aria-haspopup="dialog" aria-label="查看电脑状态：显存、内存、队列与链路"></div>' +
      '  <section class="tk-unread" id="tasksUnread" aria-label="未读结果" hidden></section>' +
      '  <div class="tk-head">' +
      '    <h2 class="tk-head__t">任务</h2>' +
      '    <button type="button" class="tk-refresh" id="taskRefresh" aria-label="刷新任务">' + icon('refresh') + '<span>刷新</span></button>' +
      '  </div>' +
      /* Sprint1：类型 + 状态筛选合并到一条横滑栏（仍是两个独立 group，事件不变） */
      '  <div class="tk-filterbar" id="tasksFilterBar">' +
      '    <div class="tk-filters tk-filters--type" id="tasksTypeFilters" role="group" aria-label="任务类型"></div>' +
      '    <div class="tk-filters" id="tasksFilters" role="group" aria-label="任务状态筛选"></div>' +
      '  </div>' +
      '  <div class="tk-list" id="taskList" aria-live="polite"></div>' +
      '</div>' +
      '<div class="tk-detail" id="taskDetail" hidden></div>';
    T.root.addEventListener('click', onRootClick);
    document.addEventListener('keydown', onKey);
    if (C && C.on) {
      C.on('conn', function () {
        if (!T.visible) return;
        if (isConn()) refreshAll(true);
        else { renderRes(); }
      });
    }
    document.addEventListener('visibilitychange', function () {
      if (!document.hidden && T.visible && isConn()) refreshAll(true);
    });
    renderRes();
    renderUnread();
    renderTasks();
    return true;
  }

  /* 兜底：shell-ui 没调 onShow/onHide 时按 #modeSeg 点击同步
   * 放到本轮事件之后：shell 的监听器先跑并更新视图；它处理了就不再兜底。
   * 若 shell 还没接第三视图（#tasksView 仍 hidden），这里自己切。 */
  function markSeg(view) {
    var seg = document.getElementById('modeSeg');
    if (!seg) return;
    var btns = seg.querySelectorAll('[data-view]');
    for (var i = 0; i < btns.length; i++) {
      var on = btns[i].getAttribute('data-view') === view;
      if (on) btns[i].classList.add('is-on'); else btns[i].classList.remove('is-on');
      btns[i].setAttribute('aria-selected', on ? 'true' : 'false');
    }
  }
  function fallbackShow(view) {
    var tv = $('tasksView'), cv = $('chatView'), iv = $('imageView'), comp = $('composer');
    var body = document.body;
    if (view === 'tasks') {
      if (!tv || !tv.hidden) return false;
      if (cv) cv.hidden = true;
      if (iv) iv.hidden = true;
      tv.hidden = false;
      if (comp) comp.hidden = true;
      if (body) { body.classList.remove('view-image', 'view-chat'); body.classList.add('view-tasks'); }
      if (C && C.state) C.state.view = 'tasks';
      markSeg('tasks');
      return true;
    }
    if (tv && !tv.hidden) {
      tv.hidden = true;
      if (view === 'image') {
        if (cv) cv.hidden = true;
        if (iv) iv.hidden = false;
        if (comp) comp.hidden = true;
        if (body) { body.classList.remove('view-tasks', 'view-chat'); body.classList.add('view-image'); }
        if (C && C.state) C.state.view = 'image';
        markSeg('image');
      } else {
        if (cv) cv.hidden = false;
        if (iv) iv.hidden = true;
        if (comp) comp.hidden = false;
        if (body) { body.classList.remove('view-tasks', 'view-image'); body.classList.add('view-chat'); }
        if (C && C.state) C.state.view = 'chat';
        markSeg('chat');
      }
      return true;
    }
    return false;
  }
  var seg = document.getElementById('modeSeg');
  if (seg) {
    seg.addEventListener('click', function (ev) {
      var n = ev.target;
      while (n && n !== seg) {
        if (n.getAttribute && n.getAttribute('data-view')) break;
        n = n.parentNode;
      }
      if (!n || n === seg) return;
      var view = n.getAttribute('data-view');
      setTimeout(function () {
        if (!T.inited) ensureInit();
        if (!T.inited) return;
        if (view === 'tasks') {
          fallbackShow('tasks');
          if (!T.visible) onShow();
        } else {
          fallbackShow(view);
          if (T.visible) onHide();
        }
      }, 0);
    });
  }

  global.WBPCTasks = { init: ensureInit, onShow: onShow, onHide: onHide, openDetail: openDetail, refreshAll: refreshAll };
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { ensureInit(); });
  } else {
    ensureInit();
  }
})(window);
