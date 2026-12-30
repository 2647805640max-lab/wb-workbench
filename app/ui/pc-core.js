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
  C.VERSION = '0.0.15';
  global.WB_UI_BUILD = '2026-12-30.1';   /* vc96：SSE 看门狗/尾行 flush、online 重握手、未读 ack、缓存预算、链接加固 */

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
  var mdHookInstalled = false;
  /* UI-04：markdown 链接加固 —— 只留 http/https/mailto；强补 rel="noopener noreferrer"；不新开窗口（外链交给原生 shouldOverrideUrlLoading） */
  function installMdHook() {
    if (mdHookInstalled) return;
    try {
      if (!global.DOMPurify || typeof global.DOMPurify.addHook !== 'function') return;
      global.DOMPurify.addHook('afterSanitizeAttributes', function (node) {
        try {
          if (!node || node.nodeName !== 'A') return;
          var href = node.getAttribute ? node.getAttribute('href') : '';
          if (href && !/^(https?:|mailto:)/i.test(String(href).replace(/^\s+/, ''))) {
            node.removeAttribute('href');
            return;
          }
          node.setAttribute('rel', 'noopener noreferrer');
          node.removeAttribute('target');
        } catch (e) { /* 忽略单个链接的加固失败 */ }
      });
      mdHookInstalled = true;
    } catch (e) { mdHookInstalled = false; }
  }
  try {
    if (global.marked && global.DOMPurify) {
      global.marked.setOptions({ gfm: true, breaks: false });
      installMdHook();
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

  /* DP-02/03：网络类失败（拿不到 HTTP 响应）→ 立刻翻离线并排退避重试；之后任一请求成功 → 2s 内补握手一次 */
  var recoverTimer = null;
  function isTransportErr(err) {
    if (!err) return false;
    var code = String(err.code || '');
    if (code === '') return true;
    if (code === 'HTTP502' || code === 'HTTP503' || code === 'HTTP504') return true;
    return false;
  }
  function noteNetFail(err) {
    if (!isTransportErr(err)) return;
    if (C.state.conn !== 'ok') return;
    C.state.conn = 'fail';
    C.state.err = '与电脑的连接中断了（网络错误）';
    C.state.errKind = 'offline';
    C.state.hsFailAt = Date.now();
    try { C.emit('conn', C.state); } catch (e) { /* 忽略 */ }
    scheduleRetry();
  }
  function noteNetOk() {
    if (C.state.conn === 'ok') return;
    if (recoverTimer) return;
    recoverTimer = setTimeout(function () {
      recoverTimer = null;
      if (C.state.conn !== 'ok') C.handshake(false, { silent: true }).catch(function () { /* 状态里已有错误 */ });
    }, 2000);
  }

  /* GET/POST JSON。path 以 / 开头（如 '/api/pc/config'）。超时默认 20s。opt.signal 可选（外部取消）。 */
  function request(method, path, body, opt) {
    opt = opt || {};
    var ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var timer = null;
    var timeout = opt.timeout || 20000;
    if (ctl) timer = setTimeout(function () { try { ctl.abort(); } catch (e) { /* 忽略 */ } }, timeout);
    var onExt = null;
    if (opt.signal && ctl) {
      var ext = opt.signal;
      if (ext.aborted) { try { ctl.abort(); } catch (eS) { /* 忽略 */ } }
      else {
        onExt = function () { try { ctl.abort(); } catch (eS2) { /* 忽略 */ } };
        try { ext.addEventListener('abort', onExt); } catch (eS3) { onExt = null; }
      }
    }
    function settle() {
      if (timer) { clearTimeout(timer); timer = null; }
      if (onExt && opt.signal) { try { opt.signal.removeEventListener('abort', onExt); } catch (eS4) { /* 忽略 */ } onExt = null; }
    }
    var init = { method: method, cache: 'no-store', headers: {} };
    if (ctl) init.signal = ctl.signal;
    else if (opt.signal) init.signal = opt.signal;
    if (body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body);
    }
    return fetch(path, init).then(function (r) {
      settle();
      return r.text().then(function (t) {
        var j = null;
        try { j = JSON.parse(t); } catch (e) { j = null; }
        if (!r.ok) {
          var he = wrapErr(httpErrInfo(j, r.status));
          he.httpStatus = r.status;
          noteNetFail(he);
          throw he;
        }
        if (j == null) {
          var be = wrapErr({ message: '本机返回格式异常' });
          be.code = 'E_BAD_JSON';
          throw be;
        }
        noteNetOk();
        return j;
      });
    }, function (e) {
      settle();
      var we = wrapErr(e);
      noteNetFail(we);
      throw we;
    });
  }
  C.get = function (path, opt) { return request('GET', path, undefined, opt); };
  C.post = function (path, body, opt) { return request('POST', path, body == null ? {} : body, opt); };

  /* SSE（POST）。h.onOpen() / h.onEvent(obj) / h.onDone()；返回 Promise，正常读完 resolve。
   * UI-01：尾行 flush（res.done 时 dec.decode() 收尾并把 buf 里最后一帧也解析）+ 45s 空闲看门狗（每个 chunk 重置，
   * 超时内部 AbortController abort，错误 code='E_STREAM_IDLE'）。opt.idleMs 可调（默认 45000，<=0 关闭）。 */
  C.sse = function (path, body, h, signal, opt) {
    h = h || {};
    opt = opt || {};
    var idleMs = opt.idleMs == null ? 45000 : Number(opt.idleMs);
    var ctl = typeof AbortController !== 'undefined' ? new AbortController() : null;
    var idleTimer = null, idleHit = false, extAborted = false;
    var ext = signal || null;
    function onExtAbort() { extAborted = true; if (ctl) { try { ctl.abort(); } catch (e) { /* 忽略 */ } } }
    if (ext && ctl) {
      if (ext.aborted) onExtAbort();
      else { try { ext.addEventListener('abort', onExtAbort); } catch (e) { /* 忽略 */ } }
    }
    function disarmIdle() { if (idleTimer) { clearTimeout(idleTimer); idleTimer = null; } }
    function armIdle() {
      if (!ctl || !(idleMs > 0)) return;
      disarmIdle();
      idleTimer = setTimeout(function () { idleTimer = null; idleHit = true; try { ctl.abort(); } catch (e) { /* 忽略 */ } }, idleMs);
    }
    function finish() {
      disarmIdle();
      if (ext && ctl) { try { ext.removeEventListener('abort', onExtAbort); } catch (e) { /* 忽略 */ } }
    }
    function idleErr() {
      var x = new Error('电脑长时间没有响应（空闲超过 ' + Math.round(idleMs / 1000) + ' 秒），正在确认结果…');
      x.code = 'E_STREAM_IDLE';
      x.name = 'StreamIdleError';
      return x;
    }
    var init = {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body == null ? {} : body)
    };
    if (ctl) init.signal = ctl.signal;
    else if (ext) init.signal = ext;
    function emitLine(line) {
      var s = String(line == null ? '' : line).trim();
      if (s.indexOf('data:') !== 0) return;
      var payload = s.slice(5).trim();
      if (!payload || payload === '[DONE]') return;
      var o;
      try { o = JSON.parse(payload); } catch (e) { return; }
      if (h.onEvent) h.onEvent(o);
    }
    armIdle();
    return fetch(path, init).then(function (r) {
      if (!r.ok) {
        finish();
        return r.text().then(function (t) {
          var j = null;
          try { j = JSON.parse(t); } catch (e) { /* 忽略 */ }
          throw wrapErr(httpErrInfo(j, r.status));
        });
      }
      if (!r.body || !r.body.getReader) {
        /* 极老 WebView 兜底：整包读完再按行解析 */
        return r.text().then(function (all) {
          finish();
          if (h.onOpen) h.onOpen();
          all.split('\n').forEach(emitLine);
          if (h.onDone) h.onDone();
        });
      }
      if (h.onOpen) h.onOpen();
      var reader = r.body.getReader();
      var dec = new TextDecoder('utf-8');
      var buf = '';
      function pump() {
        return reader.read().then(function (res) {
          if (res.done) {
            finish();
            buf += dec.decode();                        /* flush 残留多字节字符 */
            if (buf) {
              var tail = buf.split('\n');
              buf = '';
              for (var k = 0; k < tail.length; k++) emitLine(tail[k]);   /* 最后一帧即使没有换行也解析 */
            }
            if (h.onDone) h.onDone();
            return;
          }
          armIdle();                                    /* 任何 chunk（含 : ping 注释）都重置空闲计时 */
          buf += dec.decode(res.value, { stream: true });
          var lines = buf.split('\n');
          buf = lines.pop();
          for (var i = 0; i < lines.length; i++) emitLine(lines[i]);
          return pump();
        });
      }
      return pump();
    }).then(function (v) {
      finish();
      return v;
    }, function (e) {
      var wasIdle = idleHit;
      finish();
      if (wasIdle && !extAborted) throw idleErr();
      var we = wrapErr(e);
      if (!extAborted && !idleHit) noteNetFail(we);
      throw we;
    });
  };

  /* ---------------- 影像本地缓存（IndexedDB，vc96 task-10） ----------------
   * 库 wb_imgcache_v1 / store imgs；key=图片 URL（如 /api/pc/job/image?id=X&fmt=webp&w=320）；
   * value={key,blob,size,at,used}。预算 200MB / 400 条，按 used 最旧 LRU；QuotaExceeded 先淘汰再重试一次。
   * IDB 不可用 / 任何失败 → 静默退回网络直连，不阻断页面、不报错。视频 mp4 本体不进缓存（只缓存 poster 图）。 */
  var IMG_DB_NAME = 'wb_imgcache_v1', IMG_STORE = 'imgs';
  var IMG_MAX_BYTES = 200 * 1024 * 1024, IMG_MAX_ITEMS = 400;
  var IMG_FETCH_TIMEOUT = 90000, IMG_OBJ_MAX = 80;
  var _imgDbPromise = null, _imgObjUrls = {}, _imgObjOrder = [], _imgInflight = {}, _imgMiss = {};
  function _imgDbOpen() {
    if (_imgDbPromise) return _imgDbPromise;
    _imgDbPromise = new Promise(function (resolve) {
      try {
        if (!global.indexedDB) { resolve(null); return; }
        var req = global.indexedDB.open(IMG_DB_NAME, 1);
        req.onupgradeneeded = function () {
          try {
            var db = req.result;
            if (!db.objectStoreNames.contains(IMG_STORE)) {
              var ost = db.createObjectStore(IMG_STORE);
              ost.createIndex('used', 'used', { unique: false });
            }
          } catch (e) { /* 忽略 */ }
        };
        req.onsuccess = function () { resolve(req.result || null); };
        req.onerror = function () { resolve(null); };
        req.onblocked = function () { resolve(null); };
      } catch (e) { resolve(null); }
    });
    return _imgDbPromise;
  }
  function _imgCacheGet(url) {
    url = String(url || '');
    if (!url) return Promise.resolve(null);
    return _imgDbOpen().then(function (db) {
      if (!db) return null;
      return new Promise(function (resolve) {
        try {
          var tx = db.transaction(IMG_STORE, 'readwrite');
          var ost = tx.objectStore(IMG_STORE);
          var rq = ost.get(url);
          rq.onsuccess = function () {
            var rec = rq.result;
            if (!rec || !rec.blob) { resolve(null); return; }
            try { rec.used = Date.now(); ost.put(rec, url); } catch (e2) { /* LRU 触摸失败不影响读取 */ }
            resolve(rec.blob);
          };
          rq.onerror = function () { resolve(null); };
        } catch (e) { resolve(null); }
      });
    }).catch(function () { return null; });
  }
  /* 一次写事务：游标按 used 升序（最旧优先）累加 size/条数；超预算/超条数的旧条目 cursor.delete()，最后 put 新记录。
     aggressive=true（QuotaExceeded 重试）：先无条件删掉最旧的 50 条再试。 */
  function _imgPutAttempt(db, url, blob, size, aggressive) {
    return new Promise(function (resolve) {
      try {
        var tx = db.transaction(IMG_STORE, 'readwrite');
        var ost = tx.objectStore(IMG_STORE);
        var idx = ost.index('used');
        var total = 0, count = 0, deleted = 0;
        function putNow() {
          try {
            var pr = ost.put({ key: url, blob: blob, size: size, at: Date.now(), used: Date.now() }, url);
            if (pr && pr.onerror) pr.onerror = function () { /* 错误冒泡到 tx → onerror/onabort */ };
          } catch (ePut) {
            try { tx.abort(); } catch (eAb) { resolve(false); }
          }
        }
        /* 第一遍：统计旧记录（不含同 key 旧值）的条数与总字节 */
        var cur = idx.openCursor();
        cur.onsuccess = function () {
          var c = cur.result;
          if (c) {
            if (c.key !== url) { var rec = c.value || {}; total += Number(rec.size) || 0; count++; }
            c.continue();
            return;
          }
          /* 第二遍：从最旧（used 升序）开始删，直到旧记录 ≤ MAX-1 条 且 total+size ≤ 预算；aggressive 再多删 50 条 */
          var cur2 = idx.openCursor();
          cur2.onsuccess = function () {
            var c2 = cur2.result;
            if (c2) {
              if (c2.key === url) { c2.delete(); c2.continue(); return; }
              var r2 = c2.value || {};
              var overCount = count > IMG_MAX_ITEMS - 1;
              var overBytes = total + size > IMG_MAX_BYTES;
              if (overCount || overBytes || (aggressive && deleted < 50)) {
                total -= Number(r2.size) || 0;
                count -= 1;
                deleted += 1;
                c2.delete();
                c2.continue();
                return;
              }
              putNow();
              return;
            }
            putNow();
          };
        };
        tx.oncomplete = function () { resolve(true); };
        tx.onerror = function () { resolve(false); };
        tx.onabort = function () { resolve(false); };
      } catch (e) { resolve(false); }
    });
  }
  function _imgDropOldest(db, n) {
    return new Promise(function (resolve) {
      try {
        var tx = db.transaction(IMG_STORE, 'readwrite');
        var cur = tx.objectStore(IMG_STORE).index('used').openCursor();
        var d = 0;
        cur.onsuccess = function () {
          var c = cur.result;
          if (c && d < n) { c.delete(); d++; c.continue(); }
        };
        tx.oncomplete = function () { resolve(true); };
        tx.onerror = function () { resolve(false); };
        tx.onabort = function () { resolve(false); };
      } catch (e) { resolve(false); }
    });
  }
  function _imgCachePut(url, blob) {
    url = String(url || '');
    if (!url || !blob || !(Number(blob.size) > 0)) return Promise.resolve(false);
    var size = Number(blob.size) || 0;
    if (size > IMG_MAX_BYTES) return Promise.resolve(false);
    return _imgDbOpen().then(function (db) {
      if (!db) return false;
      return _imgPutAttempt(db, url, blob, size, false).then(function (ok1) {
        if (ok1) return true;
        /* QuotaExceeded / abort：再淘汰最旧的 50 条后重试一次；仍失败就放弃缓存（不报错） */
        return _imgDropOldest(db, 50).then(function () {
          return _imgPutAttempt(db, url, blob, size, true);
        }).then(function (ok2) { return !!ok2; }, function () { return false; });
      });
    }).catch(function () { return false; });
  }
  function _imgCacheStats() {
    return _imgDbOpen().then(function (db) {
      if (!db) return { count: 0, bytes: 0, items: [], available: false };
      return new Promise(function (resolve) {
        try {
          var tx = db.transaction(IMG_STORE, 'readonly');
          var rq = tx.objectStore(IMG_STORE).getAll();
          rq.onsuccess = function () {
            var arr = rq.result || [], bytes = 0, items = [];
            for (var i = 0; i < arr.length; i++) {
              var r = arr[i] || {};
              bytes += Number(r.size) || 0;
              items.push({ key: r.key, size: r.size, used: r.used });
            }
            resolve({ count: arr.length, bytes: bytes, items: items, available: true });
          };
          rq.onerror = function () { resolve({ count: 0, bytes: 0, items: [], available: true }); };
        } catch (e) { resolve({ count: 0, bytes: 0, items: [], available: true }); }
      });
    }).catch(function () { return { count: 0, bytes: 0, items: [], available: false }; });
  }
  function _imgCacheClear() {
    return _imgDbOpen().then(function (db) {
      if (!db) return false;
      return new Promise(function (resolve) {
        try {
          var tx = db.transaction(IMG_STORE, 'readwrite');
          tx.objectStore(IMG_STORE).clear();
          tx.oncomplete = function () { resolve(true); };
          tx.onerror = function () { resolve(false); };
          tx.onabort = function () { resolve(false); };
        } catch (e) { resolve(false); }
      });
    }).catch(function () { return false; });
  }
  C.imgcache = {
    get: _imgCacheGet, put: _imgCachePut, stats: _imgCacheStats, clear: _imgCacheClear,
    dropOldest: function (n) { return _imgDbOpen().then(function (db) { return db ? _imgDropOldest(db, n || 50) : false; }); },
    MAX_BYTES: IMG_MAX_BYTES, MAX_ITEMS: IMG_MAX_ITEMS
  };

  /* cache-first 图片注入（pc-image / pc-chat 共用）：
     - data-wbsrc 的 img、data-wbposter 的 video(poster)：命中 IDB → objectURL；未命中 → 网络 fetch（90s 超时）→ 存 IDB → objectURL；
     - 离线且刚失败（30s 内负缓存）不重试；网络失败无缓存 → 保持占位（不写坏 src）。
     objectURL 池上限 80，超出按插入顺序 revoke 最旧的。 */
  function imgCacheable(url) {
    url = String(url || '');
    return /^\/api\/pc\/job\/image\?/.test(url) && url.indexOf('fmt=mp4') < 0;
  }
  function imgObjUrl(key, blob) {
    if (_imgObjUrls[key]) return _imgObjUrls[key];
    try {
      var u = global.URL.createObjectURL(blob);
      _imgObjUrls[key] = u;
      _imgObjOrder.push(key);
      while (_imgObjOrder.length > IMG_OBJ_MAX) {
        var old = _imgObjOrder.shift();
        if (old !== key && _imgObjUrls[old]) {
          try { global.URL.revokeObjectURL(_imgObjUrls[old]); } catch (e) { /* 忽略 */ }
          delete _imgObjUrls[old];
        }
      }
      return u;
    } catch (e) { return ''; }
  }
  function imgFetchBlob(url) {
    if (_imgInflight[url]) return _imgInflight[url];
    var ctl = null;
    try { if (typeof AbortController !== 'undefined') ctl = new AbortController(); } catch (e) { ctl = null; }
    var tmr = ctl ? setTimeout(function () { try { ctl.abort(); } catch (e2) { /* 忽略 */ } }, IMG_FETCH_TIMEOUT) : null;
    var init = { cache: 'no-store' };
    if (ctl) init.signal = ctl.signal;
    var p = fetch(url, init).then(function (r) {
      if (tmr) { clearTimeout(tmr); tmr = null; }
      if (!r || !r.ok) throw new Error('HTTP ' + (r ? r.status : '?'));
      return r.blob();
    }).then(function (blob) {
      if (!blob || !blob.size) throw new Error('空图片');
      delete _imgMiss[url];
      try { C.imgcache.put(url, blob); } catch (e3) { /* 缓存失败不影响显示 */ }
      return blob;
    }).catch(function (e4) {
      if (tmr) { clearTimeout(tmr); tmr = null; }
      _imgMiss[url] = Date.now();
      throw e4;
    });
    _imgInflight[url] = p;
    p.then(function () { delete _imgInflight[url]; }, function () { delete _imgInflight[url]; });
    return p;
  }
  function hydrateImgUrl(url, apply) {
    url = String(url || '');
    if (!url || typeof apply !== 'function') return;
    if (!imgCacheable(url) || !C.imgcache) { apply(url); return; }
    if (_imgObjUrls[url]) { apply(_imgObjUrls[url]); return; }
    var offline = false;
    try { offline = (typeof global.navigator !== 'undefined' && global.navigator.onLine === false); } catch (e) { offline = false; }
    if (offline && _imgMiss[url] && (Date.now() - _imgMiss[url] < 30000)) return;   /* 离线未命中：保持占位，不无限重试 */
    _imgCacheGet(url).then(function (blob) {
      if (blob) { var ou = imgObjUrl(url, blob); if (ou) { apply(ou); return null; } }
      return imgFetchBlob(url);
    }).then(function (blob2) {
      if (!blob2) return;
      var ou2 = imgObjUrl(url, blob2);
      if (ou2) apply(ou2);
    }, function () { /* 网络失败且无缓存：保持占位/alt */ });
  }
  function hydrateImgs(root) {
    if (!root || !root.querySelectorAll) return;
    var imgs = root.querySelectorAll('img[data-wbsrc]');
    for (var i = 0; i < imgs.length; i++) {
      (function (img) {
        var u = img.getAttribute('data-wbsrc');
        if (!u) return;
        img.removeAttribute('data-wbsrc');
        hydrateImgUrl(u, function (src) { img.setAttribute('src', src); });
      })(imgs[i]);
    }
    var vids = root.querySelectorAll('video[data-wbposter]');
    for (var j = 0; j < vids.length; j++) {
      (function (v) {
        var u = v.getAttribute('data-wbposter');
        if (!u) return;
        v.removeAttribute('data-wbposter');
        hydrateImgUrl(u, function (src) { v.setAttribute('poster', src); });
      })(vids[j]);
    }
  }
  function revokeImgUrls() {
    for (var k in _imgObjUrls) {
      if (Object.prototype.hasOwnProperty.call(_imgObjUrls, k)) {
        try { global.URL.revokeObjectURL(_imgObjUrls[k]); } catch (e) { /* 忽略 */ }
      }
    }
    _imgObjUrls = {};
    _imgObjOrder = [];
  }
  C.hydrateImgs = hydrateImgs;
  C.hydrateImgUrl = hydrateImgUrl;
  C.revokeImgUrls = revokeImgUrls;
  C.imgCacheableUrl = imgCacheable;

  /* ---------------- 握手 ----------------
   * 打开即主动握：GET /api/pc/handshake。成功才允许发送。
   * 失败时自动按退避重试（8s/15s/30s，页面隐藏或已成功后停）；
   * 任何时候都可以 C.handshake(true) 强制重试。 */
  var hsSeq = 0;
  var retryTimer = null;
  var retryCount = 0;
  var RETRY_STEPS = [3000, 6000, 12000, 20000, 30000];

  function clearRetry() {
    if (retryTimer) { clearTimeout(retryTimer); retryTimer = null; }
  }
  function scheduleRetry() {
    clearRetry();
    if (C.state.conn === 'ok') return;
    /* vc96 修复：已确认设备网络断开（原生 NetworkCallback/浏览器 offline）时不再自动重试，
       否则每次重试都把「未连接 · 设备网络已断开」翻成「正在与电脑握手…」，
       直到一次握手超时才回到未连接（真机实测 11s 才显离线）。等 online/原生回调/用户点击再握手。 */
    if (C.state.errKind === 'offline') return;
    if (typeof document !== 'undefined' && document.hidden) return;
    var wait = RETRY_STEPS[Math.min(retryCount, RETRY_STEPS.length - 1)];
    retryCount++;
    retryTimer = setTimeout(function () {
      retryTimer = null;
      if (C.state.conn === 'ok') return;
      if (C.state.errKind === 'offline') return;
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
    var hsTimeout = opt.timeout || (refresh ? 15000 : (C.state.conn === 'ok' ? 30000 : 12000));
    return C.get('/api/pc/handshake' + q, { timeout: hsTimeout }).then(function (j) {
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
    if (document.hidden) {
      clearRetry();
      /* DP-06：退后台时收起软键盘（只 blur 可编辑元素，不动按钮焦点语义） */
      try {
        var ae = document.activeElement;
        if (ae && (ae.tagName === 'INPUT' || ae.tagName === 'TEXTAREA' || ae.isContentEditable) && typeof ae.blur === 'function') ae.blur();
      } catch (eb) { /* 忽略 */ }
      return;
    }
    /* DP-03：回前台 — 未连上立刻重握；已连但握手快照超过 15s 就静默刷新（并发由 hsSeq 去重） */
    if (C.state.conn !== 'ok') {
      retryCount = 0;
      C.handshake(true, { silent: true }).catch(function () { /* 状态里已有错误 */ });
    } else if (Date.now() - C.state.hsAt > 15000) {
      C.refreshHandshake();
    }
  });

  /* ---------------- 原生→JS 事件（契约 B）：网络变化 / 回前台 ----------------
   * 原生 MainActivity 的 NetworkCallback 调 window.__wbNet('online'|'offline')、onResume 调 window.__wbResume()；
   * 浏览器自己的 online/offline 事件也走同一入口（双保险、幂等）。除这两个外不新增任何原生 JS 接口。 */
  function forceOffline(reason) {
    clearRetry();
    C.state.conn = 'fail';
    C.state.hs = null;
    C.state.err = reason || '设备网络已断开';
    C.state.errKind = 'offline';
    C.state.hsFailAt = Date.now();
    try { C.emit('conn', C.state); } catch (e) { /* 忽略 */ }
  }
  global.__wbNet = function (state) {
    var s = String(state == null ? '' : state);
    try {
      if (s === 'offline') {
        if (C.state.conn !== 'fail' || C.state.errKind !== 'offline') forceOffline('设备网络已断开');
        return;
      }
      if (s === 'online') {
        retryCount = 0;
        C.handshake(true, { silent: true }).catch(function () { /* 状态里已有错误 */ });
      }
    } catch (e) { /* 忽略 */ }
  };
  global.__wbResume = function () {
    try {
      if (C.state.conn !== 'ok') {
        retryCount = 0;
        C.handshake(true, { silent: true }).catch(function () { /* 状态里已有错误 */ });
      } else if (Date.now() - C.state.hsAt > 15000) {
        C.refreshHandshake();
      }
      try { C.emit('foreground', C.state); } catch (e0) { /* 忽略 */ }
    } catch (e1) { /* 忽略 */ }
  };
  try {
    global.addEventListener('online', function () { try { global.__wbNet('online'); } catch (e2) { /* 忽略 */ } });
    global.addEventListener('offline', function () { try { global.__wbNet('offline'); } catch (e3) { /* 忽略 */ } });
  } catch (e4) { /* 忽略 */ }
})(window);
