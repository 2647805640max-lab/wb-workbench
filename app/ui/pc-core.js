/* 私人工作台 0.0.1 · 壳公共层（pc-core.js）
 *
 * 只放壳里各视图共用的东西：事件总线、DOM 小工具、转义、markdown 渲染、
 * 本机 /api/pc/* 请求、握手状态机、主题、toast。
 * 不依赖任何旧壳文件（shell.js / page-chat.js / theme.css）。
 *
 * 接口契约：docs/specs/pc-shell-0.0.1-api.md
 */
(function (global) {
  'use strict';

  var C = (global.WBPC = {});
  C.VERSION = '0.0.10';
  global.WB_UI_BUILD = '2026-12-29.2';   /* vc90 UI（底部 5 栏导航/资料子标签/电脑独立页/离线横幅）+ vc91 安全收口（去内嵌 token、明文仅限回环） */

  /* 只读常量（契约 §3.2）：公网状态 / VPS 探针 / 断机快照（不依赖电脑） */
  C.CONFIG = {
    STATUS_URL: 'https://example.com/status.json',
    STATUS_PAGE: 'https://example.com/status',
    VPS_STATUS_URL: 'https://snap.example.com/38926ea39ccfe41bb848/status.json',
    SNAPSHOT_URL: 'https://snap.example.com/38926ea39ccfe41bb848/',
    BACKUP_URL: 'https://backup.example.com',
    SNAP_SLUG: '38926ea39ccfe41bb848'
  };

  /* ---------------- 事件总线 ---------------- */
  var handlers = {};
  C.on = function (name, fn) {
    (handlers[name] = handlers[name] || []).push(fn);
    return function () { C.off(name, fn); };
  };
  C.off = function (name, fn) {
    var list = handlers[name] || [];
    for (var i = list.length - 1; i >= 0; i--) if (list[i] === fn) list.splice(i, 1);
  };
  C.emit = function (name, data) {
    var list = (handlers[name] || []).slice();
    for (var i = 0; i < list.length; i++) {
      try { list[i](data); } catch (e) { try { console.error('[pc] ' + name, e); } catch (e2) { /* 忽略 */ } }
    }
  };

  /* ---------------- 状态 ---------------- */
  /* conn: 'checking' 正在握手 | 'ok' 握手成功 | 'fail' 握手失败
     hs: 握手成功响应（modelName / mode / rttMs …）
     err: 失败原因（中文）
     view: 'chat' | 'image' | 'tasks' | 'brief' | 'files' | 'share' | 'computer' | 'localimg'
     busy: 对话是否正在流式生成（由 pc-chat.js 维护） */
  C.state = {
    conn: 'checking',
    hs: null,
    err: '',
    hsAt: 0,
    hsFailAt: 0,
    view: 'chat',
    busy: false
  };

  /* ---------------- DOM 小工具 ---------------- */
  C.$ = function (id) { return document.getElementById(id); };
  C.esc = function (s) {
    return String(s == null ? '' : s)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
  };
  C.el = function (tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = String(text);
    return n;
  };
  /* 内联图标：index.html 里有 <symbol id="i-xxx"> 的 SVG sprite */
  C.icon = function (name, cls) {
    return '<svg class="icon' + (cls ? ' ' + cls : '') + '" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  };
  C.clamp = function (n, a, b) { return Math.max(a, Math.min(b, n)); };
  C.delay = function (ms) { return new Promise(function (r) { setTimeout(r, ms); }); };
  C.pad2 = function (v) { return (v < 10 ? '0' : '') + v; };
  C.fmtTime = function (d) {
    d = d instanceof Date ? d : new Date(d || Date.now());
    return C.pad2(d.getHours()) + ':' + C.pad2(d.getMinutes());
  };
  C.fmtRtt = function (ms) {
    var n = Number(ms);
    if (!(n > 0)) return '';
    return n >= 1000 ? (n / 1000).toFixed(1) + 's' : Math.round(n) + ' ms';
  };

  /* ---------------- markdown ----------------
   * 用离线内置的 marked + DOMPurify（同 pcbridge 插件的老做法）：
   * 模型输出是不可信文本，必须过滤；加载失败退回纯文本 + 换行。 */
  var mdReady = false;
  try {
    if (global.marked && global.DOMPurify) {
      global.marked.setOptions({ gfm: true, breaks: false });
      mdReady = true;
    }
  } catch (e) { mdReady = false; }
  C.mdReady = function () { return mdReady; };
  C.markdown = function (text) {
    var s = String(text == null ? '' : text);
    if (!mdReady) return C.esc(s).replace(/\n/g, '<br>');
    try {
      var html = global.marked.parse(s, { gfm: true, breaks: false });
      return global.DOMPurify.sanitize(html, {
        ADD_ATTR: ['target'],
        FORBID_TAGS: ['style', 'form', 'input', 'textarea', 'iframe', 'object', 'embed'],
        FORBID_ATTR: ['onerror', 'onload', 'onclick']
      });
    } catch (e) {
      return C.esc(s).replace(/\n/g, '<br>');
    }
  };

  /* ---------------- 本机请求 ---------------- */
  function wrapErr(e) {
    if (e && e.name === 'AbortError') {
      var a = new Error('请求超时');
      a.code = 'E_TIMEOUT';
      return a;
    }
    var msg = (e && (e.message || e.code)) || String(e);
    if (/failed to fetch|networkerror|load failed|network request failed/i.test(msg)) msg = '本机服务无响应，请稍后重试';
    var err = new Error(msg);
    err.code = (e && e.code) || '';
    err.kind = (e && e.kind) || '';
    return err;
  }

  /* 非 2xx 错误体 → {message, code}（request 与 sse 共用）。
     PC 后端统一：{ok:false,error:"E_SHARE",message:"人话原因"} → e.message=人话原因、e.code=E_SHARE；
     只返回 error（旧接口的中文说明，或缺少 message）时 message 回退到 error；非 E_* / 缺 code 时回退 HTTP<status>。 */
  function httpErrInfo(j, status) {
    var human = (j && (j.message || j.error)) || ('HTTP ' + status);
    var code = (j && (j.code || (typeof j.error === 'string' && /^E_[A-Z0-9_]+$/.test(j.error) ? j.error : ''))) || ('HTTP' + status);
    return { message: human, code: code };
  }

  /* GET/POST JSON。path 以 / 开头（如 '/api/pc/config'）。超时默认 20s。 */
  function request(method, path, body, opt) {
    opt = opt || {};
    var ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = null;
    var timeout = opt.timeout || 20000;
    if (ctl) timer = setTimeout(function () { try { ctl.abort(); } catch (e) { /* 忽略 */ } }, timeout);
    var init = { method: method, cache: 'no-store', headers: {} };
    if (ctl) init.signal = ctl.signal;
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    return fetch(path, init).then(function (r) {
      if (timer) clearTimeout(timer);
      return r.text().then(function (t) {
        var j = null;
        try { j = JSON.parse(t); } catch (e) { j = null; }
        if (!r.ok) {
          throw wrapErr(httpErrInfo(j, r.status));
        }
        if (j == null) throw wrapErr({ message: '本机返回格式异常' });
        return j;
      });
    }, function (e) { if (timer) clearTimeout(timer); throw wrapErr(e); });
  }
  C.get = function (path, opt) { return request('GET', path, undefined, opt); };
  C.post = function (path, body, opt) { return request('POST', path, body == null ? {} : body, opt); };

  /* SSE（POST）。h.onOpen() / h.onEvent(obj) / h.onDone()；返回 Promise，正常读完 resolve。
   * 与旧壳 /api/chat 一样按行解析 data: 后的 JSON；非 data: 行（: ping 注释）忽略。 */
  C.sse = function (path, body, h, signal) {
    h = h || {};
    return fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body == null ? {} : body),
      signal: signal
    }).then(function (r) {
      if (!r.ok) {
        return r.text().then(function (t) {
          var j = null;
          try { j = JSON.parse(t); } catch (e) { /* 忽略 */ }
          throw wrapErr(httpErrInfo(j, r.status));
        });
      }
      if (!r.body || !r.body.getReader) {
        /* 极老 WebView 兜底：整包读完再按行解析 */
        return r.text().then(function (all) {
          if (h.onOpen) h.onOpen();
          all.split('\n').forEach(function (line) {
            var s = line.trim();
            if (s.indexOf('data:') !== 0) return;
            var payload = s.slice(5).trim();
            if (!payload) return;
            try { if (h.onEvent) h.onEvent(JSON.parse(payload)); } catch (e) { /* 忽略 */ }
          });
          if (h.onDone) h.onDone();
        });
      }
      if (h.onOpen) h.onOpen();
      var reader = r.body.getReader();
      var dec = new TextDecoder('utf-8');
      var buf = '';
      function pump() {
        return reader.read().then(function (res) {
          if (res.done) { if (h.onDone) h.onDone(); return; }
          buf += dec.decode(res.value, { stream: true });
          var lines = buf.split('\n');
          buf = lines.pop();
          for (var i = 0; i < lines.length; i++) {
            var s = lines[i].trim();
            if (s.indexOf('data:') !== 0) continue;
            var payload = s.slice(5).trim();
            if (!payload || payload === '[DONE]') continue;
            var o;
            try { o = JSON.parse(payload); } catch (e) { continue; }
            if (h.onEvent) h.onEvent(o);
          }
          return pump();
        });
      }
      return pump();
    });
  };

  /* ---------------- 握手 ----------------
   * 打开即主动握：GET /api/pc/handshake。成功才允许发送。
   * 失败时自动按退避重试（8s/15s/30s，页面隐藏或已成功后停）；
   * 任何时候都可以 C.handshake(true) 强制重试。 */
  var hsSeq = 0;
  var retryTimer = null;
  var retryCount = 0;
  var RETRY_STEPS = [8000, 15000, 30000];

  function clearRetry() {
    if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
  }
  function scheduleRetry() {
    clearRetry();
    if (C.state.conn === 'ok') return;
    if (typeof document !== 'undefined' && document.hidden) return;
    var wait = RETRY_STEPS[Math.min(retryCount, RETRY_STEPS.length - 1)];
    retryCount++;
    retryTimer = setTimeout(function () {
      retryTimer = null;
      if (C.state.conn === 'ok') return;
      C.handshake(false, { silent: true }).catch(function () { /* 状态里已有错误 */ });
    }, wait);
  }
  C.stopRetry = function () { clearRetry(); retryCount = 0; };

  C.handshake = function (refresh, opt) {
    opt = opt || {};
    var seq = ++hsSeq;
    clearRetry();
    /* 已是 ok 的重复握手（如切回前台刷新）不要闪成「正在握手」；用户主动重试/断线后重试才显示 checking */
    if (C.state.conn !== 'ok' || refresh) {
      C.state.conn = 'checking';
      C.state.err = '';
      C.emit('conn', C.state);
    }
    var q = refresh ? '?refresh=1' : '';
    return C.get('/api/pc/handshake' + q, { timeout: opt.timeout || 30000 }).then(function (j) {
      if (seq !== hsSeq) return C.state.hs;   /* 迟到的旧结果作废 */
      if (j && j.ok) {
        C.state.conn = 'ok';
        C.state.hs = j;
        C.state.err = '';
        C.state.hsAt = Date.now();
        retryCount = 0;
        clearRetry();
        C.emit('conn', C.state);
        return j;
      }
      C.state.conn = 'fail';
      C.state.hs = j || null;
      C.state.err = (j && j.error) || '连不上电脑';
      C.state.errKind = (j && j.kind) || 'offline';
      C.state.hsFailAt = Date.now();
      C.emit('conn', C.state);
      scheduleRetry();
      if (opt.silent) return j || { ok: false, error: C.state.err };
      var e = new Error(C.state.err);
      e.code = C.state.errKind;
      throw e;
    }, function (e) {
      if (seq !== hsSeq) return C.state.hs;
      C.state.conn = 'fail';
      C.state.hs = null;
      C.state.err = (e && e.message) || '连不上电脑';
      C.state.errKind = 'other';
      C.state.hsFailAt = Date.now();
      C.emit('conn', C.state);
      scheduleRetry();
      if (opt.silent) return { ok: false, error: C.state.err };
      throw e;
    });
  };

  /* 发送/生图前调用：已握手成功直接通过；否则当场再握一次，失败就抛错（调用方不得继续）。 */
  C.ensureConnected = function () {
    if (C.state.conn === 'ok' && C.state.hs) return Promise.resolve(C.state.hs);
    return C.handshake(true).then(function (j) {
      if (!j || !j.ok) throw new Error((j && j.error) || '连不上电脑');
      return j;
    });
  };

  /* 握手成功后刷新 model / mode 等快照（不闪 checking）。 */
  C.refreshHandshake = function () {
    return C.handshake(false, { silent: true });
  };

  /* ---------------- toast ---------------- */
  var toastTimer = null;
  C.toast = function (msg, kind) {
    var box = C.$('toast');
    if (!box) return;
    var text = box.querySelector('#toastText') || box;
    if (C.$('toastText')) C.$('toastText').textContent = String(msg || '');
    else text.textContent = String(msg || '');
    box.className = 'toast' + (kind ? ' toast--' + kind : '');
    box.hidden = false;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { box.hidden = true; }, 2600);
  };

  /* ---------------- 主题 ---------------- */
  var THEME_KEY = 'wb_theme';
  C.theme = function () {
    var t = 'dark';
    try { t = global.localStorage.getItem(THEME_KEY) || 'dark'; } catch (e) { /* 忽略 */ }
    return t === 'light' ? 'light' : 'dark';
  };
  C.applyTheme = function (t) {
    t = t === 'light' ? 'light' : 'dark';
    try { document.documentElement.setAttribute('data-theme', t); } catch (e) { /* 忽略 */ }
    try { global.localStorage.setItem(THEME_KEY, t); } catch (e) { /* 忽略 */ }
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.setAttribute('content', t === 'light' ? '#f4f7fc' : '#050b16');
    C.emit('theme', t);
  };
  C.toggleTheme = function () {
    var next = C.theme() === 'light' ? 'dark' : 'light';
    C.applyTheme(next);
    return next;
  };
  C.applyTheme(C.theme());

  /* ---------------- 会话 / 可见性 ---------------- */
  /* 页面重新可见：还没握手成功就立刻再握一次；已经成功且超过 20 秒没握过就静默刷新一次。 */
  document.addEventListener('visibilitychange', function () {
    if (document.hidden) { clearRetry(); return; }
    if (C.state.conn !== 'ok') {
      retryCount = 0;
      C.handshake(true, { silent: true }).catch(function () { /* 状态里已有错误 */ });
    } else if (Date.now() - C.state.hsAt > 20000) {
      C.refreshHandshake();
    }
  });
})(window);
