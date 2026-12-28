/* 私人工作台 · 电脑状态 Sheet（pc-monitor.js）· 2026-12-28 vc90
 * 数据：GET https://example.com/status.json（公开只读，CORS=* 已实测；docs/UI-WHEELS-SURVEY-20261228.md §6）。
 * 入口：#taskRes（任务页资源条）；不新增顶栏 tab。只读白名单字段，不渲染 alias/started_at，动态文本全 esc。
 * 轮询：打开立即拉一次 + 每 5s；仅 Sheet 打开且页面可见；关闭/后台暂停；visibilitychange 恢复；8s 超时（AbortController）。
 * 失败退避 5→10→20→30→60s；>30s 黄条；连续失败 ≥3 或 >60s 红条；旧值保留。缓存 localStorage['wb_mon_1']（白名单+时间戳+≤60 采样点）。
 * 趋势：手写 SVG polyline（GPU 利用率 % + 链路往返 ms，最近 5 分钟，间隔 >15s 断开）。纯函数挂 WBMonitor._internals 供 scripts/test_pc_monitor_20261228.mjs 单测。
 * 链路时序（vc90）：往返 = performance.now() 从发 fetch 到响应头到达；源站耗时优先 X-WB-Resp-Ms，其次 Server-Timing 的 cfRequestDuration/app/cfOrigin；
 *   CF 缓存取 cf-cache-status。响应头未暴露/缺失/非数字一律降级成 N/A（绝不显示 undefined/NaN），不影响原有轮询/退避/黄红条。 */
(function (global) {
  'use strict';
  var C = global.WBPC || {};
  var MON_URL = 'https://example.com/status.json', PAGE_URL = 'https://example.com/status', LS_KEY = 'wb_mon_1';
  var POLL_MS = 5000, TIMEOUT_MS = 8000, STALE_MS = 30000, FAIL_MS = 60000, BACKOFF = [5000, 10000, 20000, 30000, 60000];
  var SAMPLE_MAX = 60, SAMPLE_WINDOW = 300000, GAP_MS = 15000;

  /* ---------- 纯函数：格式化 ---------- */
  function num(v) { return (typeof v === 'number' && isFinite(v)) ? v : null; }
  function str(v, max) { return typeof v === 'string' ? v.slice(0, max || 80) : ''; }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function p2(n) { return (n < 10 ? '0' : '') + n; }
  function esc(s) {
    if (typeof C.esc === 'function') { try { return C.esc(String(s == null ? '' : s)); } catch (e) { /* 兜底 */ } }
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }
  function clock(ts) { if (!(ts > 0)) return ''; var d = new Date(ts); return p2(d.getHours()) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds()); }
  function hms(s) { var m = /(\d{1,2}:\d{2}(?::\d{2})?)\s*$/.exec(String(s || '')); return m ? m[1] : ''; }
  function fmtPct(v) { v = num(v); return v == null ? '—' : Math.round(v * 10) / 10 + '%'; }
  function fmtNum(v) { v = num(v); return v == null ? '—' : String(Math.round(v * 10) / 10); }
  function fmtInt(v) { v = num(v); return v == null ? '—' : String(Math.round(v)); }
  function fmtGB(mb) { mb = num(mb); return mb == null ? '—' : (mb / 1024).toFixed(1); }
  function fmtMs(v) { v = num(v); return v == null ? 'N/A' : (Math.round(v * 10) / 10) + 'ms'; }
  function fmtRtt(v) { v = num(v); return v == null ? 'N/A' : Math.round(v) + 'ms'; }

  /* ---------- 纯函数：链路时序响应头（缺失/非数字一律 null 或空串，不产生 NaN/undefined） ---------- */
  /* Headers 对象或普通对象都接受，名字大小写不敏感 */
  function hget(headers, name) {
    if (!headers) return '';
    try {
      if (typeof headers.get === 'function') { var v = headers.get(name); return v == null ? '' : String(v); }
      if (typeof headers === 'object') {
        var lk = String(name).toLowerCase();
        for (var k in headers) if (Object.prototype.hasOwnProperty.call(headers, k) && String(k).toLowerCase() === lk) return headers[k] == null ? '' : String(headers[k]);
      }
    } catch (e) { /* 忽略：读取失败按缺头处理 */ }
    return '';
  }
  /* 只接受非负有限数字；字符串必须整体是数字（"12ms"/"NaN"/"Infinity"/"" 一律 null） */
  function parseMs(v) {
    if (typeof v === 'number') return (isFinite(v) && v >= 0) ? v : null;
    if (typeof v !== 'string') return null;
    var s = v.trim();
    if (!/^\d+(\.\d+)?$/.test(s)) return null;
    var n = Number(s);
    return (isFinite(n) && n >= 0) ? n : null;
  }
  /* Server-Timing: cfCacheStatus;desc="DYNAMIC",cfEdge;dur=31,app;dur=12.3 → {cfEdge:31, app:12.3}（只留数值 dur，desc 等忽略） */
  function parseServerTiming(v) {
    var out = {};
    if (typeof v !== 'string' || !v) return out;
    var parts = v.split(',');
    for (var i = 0; i < parts.length && i < 32; i++) {
      var seg = parts[i].split(';');
      var name = seg[0].trim();
      if (!name || !/^[A-Za-z0-9_-]{1,64}$/.test(name)) continue;
      for (var j = 1; j < seg.length; j++) {
        var m = /^\s*dur\s*=\s*"?([^";]+)"?\s*$/.exec(seg[j]);
        if (m) { var d = parseMs(m[1]); if (d != null) out[name] = d; break; }
      }
    }
    return out;
  }
  /* 源站耗时优先级：X-WB-Resp-Ms（PC handler 自报）> Server-Timing cfRequestDuration > app > cfOrigin。
     CF 缓存状态只接受字母数字/空格/下划线/连字符，超长或乱码 → ''。 */
  function netHeaders(headers, rtt) {
    var originMs = parseMs(hget(headers, 'x-wb-resp-ms')), originSrc = originMs != null ? 'x-wb-resp-ms' : '';
    if (originMs == null) {
      var st = parseServerTiming(hget(headers, 'server-timing'));
      var order = ['cfRequestDuration', 'app', 'cfOrigin'];
      for (var i = 0; i < order.length; i++) if (st[order[i]] != null) { originMs = st[order[i]]; originSrc = 'server-timing:' + order[i]; break; }
    }
    var cs = hget(headers, 'cf-cache-status').trim().toUpperCase();
    if (!/^[A-Z0-9 _-]{1,32}$/.test(cs)) cs = '';
    return { rttMs: parseMs(rtt), originMs: originMs, originSrc: originSrc, cacheStatus: cs };
  }
  function netLine(net) {
    net = net || {};
    return '链路：往返 ' + fmtRtt(net.rttMs) + ' · 源站 ' + fmtMs(net.originMs) + ' · CF 缓存 ' + (net.cacheStatus || 'N/A');
  }
  function fmtCtx(n) {
    n = num(n); if (n == null) return '';
    return n >= 1048576 ? (n / 1048576).toFixed(1) + 'M' : (n >= 1024 ? Math.round(n / 1024) + 'K' : String(n));
  }
  function fmtAgo(ms) {
    if (!isFinite(ms) || ms < 0) ms = 0;
    var s = Math.floor(ms / 1000);
    if (s < 1) return '刚刚';
    if (s < 60) return s + ' 秒前';
    if (s < 3600) return Math.floor(s / 60) + ' 分钟前';
    return Math.floor(s / 3600) + ' 小时 ' + Math.floor((s % 3600) / 60) + ' 分钟前';
  }
  function fmtUptime(sec) {
    sec = num(sec); if (sec == null || sec < 0) return '—';
    sec = Math.floor(sec);
    var d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
    if (d > 0) return d + ' 天 ' + h + ' 小时';
    if (h > 0) return h + ' 小时 ' + m + ' 分钟';
    if (m > 0) return m + ' 分钟';
    return sec + ' 秒';
  }
  function shortDate(s) { s = str(s, 20); var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s); return m ? m[2] + '-' + m[3] : (s || '—'); }
  function pctFrom(p, used, total) {
    p = num(p); if (p != null) return p;
    used = num(used); total = num(total);
    return (used != null && total != null && total > 0) ? used / total * 100 : null;
  }
  function icon(name) {
    if (typeof C.icon === 'function') { try { return C.icon(name, 'mon-ico'); } catch (e) { /* 兜底 */ } }
    return '<svg class="icon mon-ico" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  }

  /* ---------- 纯函数：白名单归一化（alias/started_at/free_mb/未知键一律丢弃） ---------- */
  function normalize(raw) {
    var r = (raw && typeof raw === 'object') ? raw : {};
    function o(k) { var v = r[k]; return (v && typeof v === 'object') ? v : {}; }
    var h = o('health'), m = o('mode'), mo = o('model'), sv = o('services'), g = o('gpu'), ra = o('ram'),
      q = o('queue'), jb = o('jobs'), li = o('links'), qi = o('qis'), ms = o('model_switch');
    return {
      ok: r.ok === true, version: str(r.version, 24), time: num(r.time), time_local: str(r.time_local, 40),
      uptime_sec: num(r.uptime_sec), degraded: r.degraded === true,
      health: { level: str(h.level, 12), text: str(h.text, 60) },
      mode: { available: m.available === true, label: str(m.label, 30), switching: m.switching === true, target: str(m.target, 30), progress: num(m.progress) },
      model: { available: mo.available === true, name: str(mo.name, 60), n_ctx: num(mo.n_ctx), vision: mo.vision === true, quant: str(mo.quant, 16) },
      services: { available: sv.available === true, llm_up: sv.llm_up === true, comfy_up: sv.comfy_up === true },
      gpu: { available: g.available === true, used_mb: num(g.used_mb), total_mb: num(g.total_mb), pct: num(g.pct), temp_c: num(g.temp_c), util_pct: num(g.util_pct) },
      ram: { available: ra.available === true, used_mb: num(ra.used_mb), total_mb: num(ra.total_mb), pct: num(ra.pct), free_mb: num(ra.free_mb) },
      queue: { available: q.available === true, waiting: num(q.waiting), running: num(q.running), all: num(q.all), done: num(q.done), failed: num(q.failed), cancelled: num(q.cancelled) },
      jobs: { running: num(jb.running), total: num(jb.total) },
      links: { available: li.available === true, tailnet: li.tailnet === true, public: li.public === true, checked_at: num(li.checked_at), checked_at_local: str(li.checked_at_local, 40) },
      qis: { available: qi.available === true, ok: qi.ok === true, asOf: str(qi.asOf, 20), stale: qi.stale === true, count: num(qi.count) },
      model_switch: { active: ms.active === true }
    };
  }

  /* ---------- 纯函数：采样环 + SVG polyline ---------- */
  /* 同一个 60 点环：u = GPU 利用率 %，r = 链路往返 ms（vc90）。两项都缺失/NaN 才不入队（兼容 vc89 的 3 参调用）。 */
  function appendSample(list, now, util, rtt) {
    list = Array.isArray(list) ? list.slice() : [];
    var u = num(util), r = num(rtt);
    if (u == null && r == null) return list;
    list = list.filter(function (s) { return s && num(s.t) != null && s.t > now - SAMPLE_WINDOW && s.t <= now + 2000; });
    var e = { t: now, u: u };
    if (r != null) e.r = r;
    list.push(e);
    return list.length > SAMPLE_MAX ? list.slice(list.length - SAMPLE_MAX) : list;
  }

  /* 返回 {svg,count,segs,lo,hi} 或 null；X 轴=最近 5 分钟（右端=now）；间隔 >gap 断开，不跨缺口连线。 */
  function sparkline(samples, key, opt) {
    opt = opt || {};
    var now = num(opt.now) != null ? opt.now : Date.now();
    var win = num(opt.windowMs) != null ? opt.windowMs : SAMPLE_WINDOW;
    var gap = num(opt.gapMs) != null ? opt.gapMs : GAP_MS;
    var W = 240, H = 44, P = 4, pts = [], i;
    for (i = 0; i < (samples || []).length; i++) {
      var s = samples[i]; if (!s) continue;
      var t = num(s.t), v = num(s[key]);
      if (t == null || v == null || t < now - win - 1000 || t > now + 2000) continue;
      pts.push({ t: t, v: v });
    }
    if (!pts.length) return null;
    pts.sort(function (a, b) { return a.t - b.t; });
    var lo = num(opt.min) != null ? opt.min : 0, hi = num(opt.max);
    if (hi == null) { var mx = 0; for (i = 0; i < pts.length; i++) if (pts[i].v > mx) mx = pts[i].v; hi = Math.max(100, Math.ceil(mx / 100) * 100); }
    if (!(hi > lo)) hi = lo + 1;
    var t0 = now - win;
    function X(t) { return (t - t0) / win * W; }
    function Y(v) { return P + (1 - (clamp(v, lo, hi) - lo) / (hi - lo)) * (H - 2 * P); }
    var segs = [], cur = [];
    for (i = 0; i < pts.length; i++) {
      if (cur.length && pts[i].t - cur[cur.length - 1].t > gap) { segs.push(cur); cur = []; }
      cur.push(pts[i]);
    }
    if (cur.length) segs.push(cur);
    var out = [];
    for (i = 0; i < segs.length; i++) {
      var sg = segs[i], xy = [], x0, y0;
      if (sg.length === 1) { x0 = X(sg[0].t); y0 = Y(sg[0].v); xy.push(x0.toFixed(1) + ',' + y0.toFixed(1), (x0 + 0.8).toFixed(1) + ',' + y0.toFixed(1)); }
      else for (var j = 0; j < sg.length; j++) xy.push(X(sg[j].t).toFixed(1) + ',' + Y(sg[j].v).toFixed(1));
      out.push('<polyline class="mon-spark__line" points="' + xy.join(' ') + '" vector-effect="non-scaling-stroke"/>');
    }
    return {
      svg: '<svg class="mon-spark" viewBox="0 0 ' + W + ' ' + H + '" preserveAspectRatio="none" role="img" aria-label="' +
        esc((opt.label || '趋势') + '，最近 5 分钟') + '"><line class="mon-spark__axis" x1="0" y1="' + (H - 0.5) + '" x2="' + W + '" y2="' + (H - 0.5) +
        '" vector-effect="non-scaling-stroke"/>' + out.join('') + '</svg>',
      count: pts.length, segs: segs.length, lo: lo, hi: hi
    };
  }

  /* ---------- 纯函数：渲染 HTML ---------- */
  function bar(p, label) {
    var v = num(p), w = v == null ? 0 : clamp(v, 0, 100);
    return '<span class="mon-bar" role="img" aria-label="' + esc(label) + ' ' + (v == null ? '未知' : Math.round(v * 10) / 10 + '%') +
      '"><i style="width:' + Math.round(w * 10) / 10 + '%"></i></span>';
  }
  function skel() {
    return '<div class="mon-skelgrid" aria-hidden="true"><span class="mon-skel"></span><span class="mon-skel"></span>' +
      '<span class="mon-skel"></span><span class="mon-skel"></span></div><div class="mon-muted mon-center">读取中…</div>';
  }
  function healthInfo(snap) {
    if (!snap) return { cls: 'unknown', text: '读取中…' };
    var lv = String((snap.health && snap.health.level) || '').toLowerCase();
    var text = (snap.health && snap.health.text) || '';
    var cls = (lv === 'ok') ? 'ok' : ((lv === 'warn' || lv === 'warning') ? 'warn' : ((lv === 'error' || lv === 'critical' || lv === 'err') ? 'err' : (snap.ok ? 'ok' : 'unknown')));
    if ((snap.degraded || snap.ok === false) && cls !== 'err') cls = 'warn';
    if (!text) text = { ok: '运行正常', warn: '有警告', err: '异常', unknown: '状态未知' }[cls] || '状态未知';
    if (snap.degraded || snap.ok === false) text += ' · 降级';
    return { cls: cls, text: text };
  }
  function gpuSub(g) {
    var s = num(g.temp_c) != null ? icon('thermometer') + ' ' + esc(fmtNum(g.temp_c) + '°C') : '';
    if (num(g.util_pct) != null) s += (s ? ' · ' : '') + '利用率 ' + esc(fmtPct(g.util_pct));
    return s || '温度/利用率暂缺';
  }
  function ramSub(r) { return num(r.free_mb) != null ? '空闲 ' + esc(fmtGB(r.free_mb)) + ' GB' : '空闲内存暂缺'; }
  function memCard(ico, title, o, label, miss, sub) {
    var p = pctFrom(o.pct, o.used_mb, o.total_mb);
    var h = '<div class="mon-card"><div class="mon-card__h">' + icon(ico) + '<span>' + title + '</span></div>';
    if (!o.available || (p == null && num(o.used_mb) == null && num(o.total_mb) == null)) return h + '<div class="mon-muted">' + miss + '</div></div>';
    return h + '<div class="mon-line"><span class="mon-main">' + esc(fmtGB(o.used_mb) + ' / ' + fmtGB(o.total_mb) + ' GB') +
      '</span><b class="mon-main">' + esc(fmtPct(p)) + '</b></div>' + bar(p, label) + '<div class="mon-sub">' + sub(o) + '</div></div>';
  }
  function chip(cls, text) { return '<span class="mon-chip mon-chip--' + cls + '">' + text + '</span>'; }

  function dataHTML(snap, samples, now, net) {
    if (!snap) return skel();
    now = num(now) != null ? now : Date.now();
    var h = '', md = snap.mode || {}, mo = snap.model || {};
    if (snap.degraded || snap.ok === false) h += '<div class="mon-degraded">' + icon('alert') + '<span>服务降级中：部分功能可能不可用</span></div>';

    /* 模式 / 模型（不显示 alias） */
    var mm = '—', msub = '模式状态不可用';
    if (md.available) {
      if (md.switching) { mm = '切换中' + (md.target ? ' → ' + md.target : ''); msub = num(md.progress) != null ? '进度 ' + Math.round(clamp(md.progress, 0, 100)) + '%' : '切换中'; }
      else { mm = md.label || '—'; msub = '未在切换'; }
    }
    if (snap.model_switch && snap.model_switch.active) msub += ' · 模型切换中';
    var subs = [];
    if (mo.available) {
      if (num(mo.n_ctx) > 0) subs.push(fmtCtx(mo.n_ctx) + ' 上下文');
      if (mo.vision) subs.push('视觉');
      if (mo.quant) subs.push(mo.quant);
      if (!subs.length) subs.push('—');
    } else subs.push('模型信息不可用');
    h += '<div class="mon-grid2"><div class="mon-box"><div class="mon-k">当前模式</div><div class="mon-v">' + esc(mm) + '</div><div class="mon-sub">' + esc(msub) + '</div></div>' +
      '<div class="mon-box"><div class="mon-k">模型</div><div class="mon-v mon-v--name">' + esc(mo.available ? (mo.name || '—') : '—') + '</div><div class="mon-sub">' + esc(subs.join(' · ')) + '</div></div></div>';

    h += memCard('cpu', 'GPU 显存', snap.gpu || {}, 'GPU 显存占用', 'GPU 数据暂缺', gpuSub);
    h += memCard('gauge', '内存', snap.ram || {}, '内存占用', '内存数据暂缺', ramSub);

    /* 迷你趋势：手写 SVG polyline，无第三方图表库 */
    var gu = sparkline(samples, 'u', { min: 0, max: 100, now: now, label: 'GPU 利用率 %' });
    h += '<div class="mon-card"><div class="mon-card__h">' + icon('activity') + '<span>GPU 利用率趋势</span><span class="mon-sub mon-right">最近 5 分钟 · 5 秒采样</span></div>' +
      (gu ? gu.svg + '<div class="mon-sub">单位 %（纵轴 0–100）· 采样 ' + gu.count + '/60</div>' : '<div class="mon-muted mon-spark__none">该项暂缺（等待成功采样）</div><div class="mon-sub">单位 %（纵轴 0–100）</div>') + '</div>';

    /* 链路往返趋势（vc90）：复用同一个采样环（samples[i].r）与同一个 sparkline()，不另造图表代码。
       当前值优先取本次 fetch 的测量；没有（例如缓存恢复后还没成功拉过）就退回最近一个带 r 的采样。 */
    var curRtt = net && num(net.rttMs) != null ? net.rttMs : null;
    if (curRtt == null && Array.isArray(samples)) for (var ri = samples.length - 1; ri >= 0; ri--) { if (samples[ri] && num(samples[ri].r) != null) { curRtt = samples[ri].r; break; } }
    var rn = sparkline(samples, 'r', { min: 0, now: now, label: '链路往返 ms' });
    h += '<div class="mon-card"><div class="mon-card__h">' + icon('activity') + '<span>链路往返趋势</span><span class="mon-sub mon-right">最近 5 分钟 · 5 秒采样</span></div>' +
      (rn ? rn.svg + '<div class="mon-sub">当前 ' + esc(fmtRtt(curRtt)) + ' · 采样 ' + rn.count + '/60 · 纵轴 0–' + Math.round(rn.hi) + 'ms</div>'
          : '<div class="mon-muted mon-spark__none">该项暂缺（等待成功采样）</div><div class="mon-sub">当前 ' + esc(fmtRtt(curRtt)) + ' · 单位 ms</div>') + '</div>';

    /* 队列：主值只看 running/waiting；all 是累计不是待办 */
    var q = snap.queue || {}, jb = snap.jobs || {};
    h += '<div class="mon-card"><div class="mon-card__h">' + icon('tasks') + '<span>任务队列</span></div>';
    if (!q.available) h += '<div class="mon-muted">队列数据暂缺</div>';
    else {
      h += '<div class="mon-main">执行 ' + esc(fmtInt(q.running)) + ' · 等待 ' + esc(fmtInt(q.waiting)) + '</div>';
      var qs = [];
      if (num(q.all) != null) qs.push('累计 ' + Math.round(q.all));
      if (num(q.done) != null) qs.push('完成 ' + Math.round(q.done));
      if (num(q.failed) != null) qs.push('失败 ' + Math.round(q.failed));
      if (num(q.cancelled) != null) qs.push('取消 ' + Math.round(q.cancelled));
      h += '<div class="mon-sub">' + esc(qs.length ? qs.join(' · ') : '累计数据暂缺') + '</div>';
      if (num(jb.running) != null || num(jb.total) != null) h += '<div class="mon-sub">后台任务 ' + esc(fmtInt(jb.running)) + ' / ' + esc(fmtInt(jb.total)) + '</div>';
    }
    h += '</div>';

    /* 链路：布尔 + 自检时间；相对时间用 payload.time − checked_at，避免手机时钟偏差 */
    var li = snap.links || {};
    h += '<div class="mon-card"><div class="mon-card__h">' + icon('wifi') + '<span>链路自检</span></div>';
    if (!li.available) h += '<div class="mon-muted">链路未检测</div>';
    else {
      h += '<div class="mon-chips">' + chip(li.tailnet ? 'ok' : 'err', 'Tailscale ' + (li.tailnet ? '正常' : '异常')) +
        chip(li.public ? 'ok' : 'err', '公网 ' + (li.public ? '正常' : '异常')) +
        (num(li.tailnet_peers) != null ? chip('neutral', '对端 ' + Math.round(li.tailnet_peers)) : '') + '</div>';
      var at = hms(li.checked_at_local), rel = '';
      if (num(li.checked_at) != null && num(snap.time) != null) {
        var dsec = snap.time - li.checked_at; if (dsec < 0) dsec = 0;
        rel = '（' + (dsec < 60 ? Math.round(dsec) + ' 秒前' : Math.round(dsec / 60) + ' 分钟前') + '）';
      }
      h += '<div class="mon-sub">' + (at ? '上次自检 ' + esc(at) + esc(rel) : '自检时间暂缺') + '</div>';
    }
    h += '</div>';

    /* 服务：ComfyUI 未运行在文本模式属正常 → 中性灰，不标红 */
    var sv = snap.services || {};
    h += '<div class="mon-card"><div class="mon-card__h">' + icon('server') + '<span>服务</span></div>';
    if (!sv.available) h += '<div class="mon-muted">服务状态暂缺</div>';
    else {
      h += '<div class="mon-chips">' + chip(sv.llm_up ? 'ok' : 'err', 'LLM ' + (sv.llm_up ? '在线' : '离线')) +
        chip(sv.comfy_up ? 'ok' : 'neutral', 'ComfyUI ' + (sv.comfy_up ? '运行中' : '未运行')) + '</div>';
      if (!sv.comfy_up) h += '<div class="mon-sub">文本模式下 ComfyUI 未运行属正常</div>';
    }
    h += '</div>';

    /* QIS：stale 由服务端判定 */
    var qi = snap.qis || {};
    h += '<div class="mon-card"><div class="mon-card__h">' + icon('brief') + '<span>QIS 简报</span>' +
      (qi.available ? '<span class="mon-chip mon-chip--' + (qi.stale ? 'warn' : (qi.ok ? 'ok' : 'err')) + ' mon-right">' + (qi.stale ? '数据过期' : (qi.ok ? '正常' : '异常')) + '</span>' : '') + '</div>';
    if (!qi.available) h += '<div class="mon-muted">QIS 状态暂缺</div>';
    else {
      var qp = [];
      if (num(qi.count) != null) qp.push(Math.round(qi.count) + ' 条');
      qp.push('数据日 ' + shortDate(qi.asOf));
      qp.push(qi.stale ? '已过期' : '未过期');
      h += '<div class="mon-sub">' + esc(qp.join(' · ')) + '</div>';
      if (qi.stale) h += '<div class="mon-warnline">QIS 数据不是最新的（数据日 ' + esc(shortDate(qi.asOf)) + '），只当旧闻看</div>';
    }
    return h + '</div>';
  }

  /* 头部/横幅/底部：只依赖状态，1 秒刷新一次不重画数据区 */
  function chromeView(st) {
    st = st || {};
    var now = num(st.now) != null ? st.now : Date.now();
    var snap = st.snap || null, failures = num(st.failures) || 0, fetchedAt = num(st.fetchedAt) || 0, openedAt = num(st.openedAt) || 0;
    var err = str(st.err, 120), ref = fetchedAt > 0 ? fetchedAt : openedAt, age = ref > 0 ? Math.max(0, now - ref) : 0;
    var level = '', msg = '';
    if (!snap) {
      if (failures >= 3 || age > FAIL_MS) { level = 'err'; msg = '无法读取电脑状态' + (err ? '：' + err : '') + '（已重试 ' + failures + ' 次）'; }
      else if (failures >= 1 || age > STALE_MS) { level = 'warn'; msg = '暂时读不到电脑状态' + (err ? '：' + err : '') + '，正在重试…'; }
    } else if (failures >= 3 || age > FAIL_MS) {
      level = 'err'; msg = '无法读取电脑状态' + (err ? '：' + err : '') + '；以下为 ' + clock(fetchedAt) + ' 的旧数据';
    } else if (age > STALE_MS) {
      level = 'warn'; msg = '数据已过期，上次成功 ' + clock(fetchedAt) + '（' + fmtAgo(age) + '）';
    }
    var meta = snap
      ? '更新于 ' + (hms(snap.time_local) || '—') + '（' + fmtAgo(fetchedAt > 0 ? now - fetchedAt : 0) + '）· 已运行 ' + fmtUptime(snap.uptime_sec) + ' · 每 5 秒刷新'
      : (failures ? '暂时读不到电脑状态 · 正在重试' : '正在读取电脑状态…');
    if (failures > 0) {
      var ra = num(st.retryAt) || 0, wait = ra > now ? Math.ceil((ra - now) / 1000) : 0;
      meta += ' · 刷新失败（第 ' + failures + ' 次）' + (wait > 0 ? '，' + wait + ' 秒后重试' : '，正在重试');
    }
    return { meta: meta, net: st.net ? netLine(st.net) : '', pill: healthInfo(snap), banner: level ? { level: level, text: msg } : null, status: { level: level || 'ok', age: age, failures: failures } };
  }
  function buildView(st) {
    st = st || {};
    var v = chromeView(st), now = num(st.now) != null ? st.now : Date.now();
    v.data = st.snap ? dataHTML(st.snap, st.samples || [], now, st.net) : skel();
    v.version = st.snap && st.snap.version ? 'v' + st.snap.version : '';
    v.footer = st.snap ? ('wb_api ' + (st.snap.version ? 'v' + st.snap.version : '') + ' · 已运行 ' + fmtUptime(st.snap.uptime_sec)) : '尚无数据';
    return v;
  }
  function parseCache(raw) {
    if (!raw || typeof raw !== 'object' || raw.v !== 1) return null;
    var fetchedAt = num(raw.fetchedAt);
    if (!(fetchedAt > 0) || !raw.data || typeof raw.data !== 'object') return null;
    var samples = [];
    if (Array.isArray(raw.samples)) {
      for (var i = 0; i < raw.samples.length && samples.length < SAMPLE_MAX; i++) {
        var s = raw.samples[i]; if (!s) continue;
        var t = num(s.t); if (t == null) continue;
        samples.push({ t: t, u: num(s.u), r: num(s.r) });
      }
    }
    return { fetchedAt: fetchedAt, data: normalize(raw.data), samples: samples };
  }

  var INTERNALS = {
    MON_URL: MON_URL, PAGE_URL: PAGE_URL, LS_KEY: LS_KEY, POLL_MS: POLL_MS, TIMEOUT_MS: TIMEOUT_MS, STALE_MS: STALE_MS, FAIL_MS: FAIL_MS,
    BACKOFF: BACKOFF, SAMPLE_MAX: SAMPLE_MAX, SAMPLE_WINDOW: SAMPLE_WINDOW, GAP_MS: GAP_MS, normalize: normalize, parseCache: parseCache,
    sparkline: sparkline, appendSample: appendSample, dataHTML: dataHTML, chromeView: chromeView, buildView: buildView,
    healthInfo: healthInfo, fmtAgo: fmtAgo, fmtUptime: fmtUptime, pctFrom: pctFrom, clock: clock,
    hget: hget, parseMs: parseMs, parseServerTiming: parseServerTiming, netHeaders: netHeaders, netLine: netLine, fmtMs: fmtMs, fmtRtt: fmtRtt,
    /* vc91：电脑页复用既有格式化（纯追加导出，不改任何函数输出/行为）。 */
    fmtPct: fmtPct, fmtNum: fmtNum, fmtInt: fmtInt, fmtGB: fmtGB, fmtCtx: fmtCtx, hms: hms
  };

  /* ================= 浏览器运行时（Node 单测无 document，直接返回内部函数） ================= */
  if (typeof document === 'undefined') { global.WBMonitor = { _internals: INTERNALS }; return; }

  var st = { open: false, built: false, snap: null, fetchedAt: 0, openedAt: 0, failures: 0, err: '', samples: [], net: null,
    inFlight: false, ctl: null, reqSeq: 0, nextTimer: 0, uiTimer: 0, retryAt: 0, lastFocus: null };
  var el = {};

  function loadCache() {
    try {
      var c = parseCache(JSON.parse(global.localStorage.getItem(LS_KEY) || 'null'));
      if (c) { st.snap = c.data; st.fetchedAt = c.fetchedAt; st.samples = c.samples; }
    } catch (e) { /* 损坏缓存忽略 */ }
  }
  function saveCache() {
    try {
      global.localStorage.setItem(LS_KEY, JSON.stringify({ v: 1, fetchedAt: st.fetchedAt, data: normalize(st.snap), samples: st.samples.slice(-SAMPLE_MAX) }));
    } catch (e) { /* 配额满/隐私模式忽略 */ }
  }
  function current() {
    return { snap: st.snap, fetchedAt: st.fetchedAt, openedAt: st.openedAt, failures: st.failures, now: Date.now(), samples: st.samples, err: st.err, retryAt: st.retryAt, net: st.net };
  }
  function renderData() { if (el.data) el.data.innerHTML = st.snap ? dataHTML(st.snap, st.samples, Date.now(), st.net) : skel(); }
  function updateChrome() {
    var v = chromeView(current());
    if (el.meta) el.meta.textContent = v.meta;
    if (el.net) { el.net.hidden = !v.net; el.net.textContent = v.net || ''; }
    if (el.pill) { el.pill.className = 'mon-pill mon-pill--' + v.pill.cls; el.pill.textContent = v.pill.text; }
    if (el.banner) {
      el.banner.hidden = !v.banner;
      if (v.banner) { el.banner.className = 'mon-banner mon-banner--' + v.banner.level; el.banner.textContent = v.banner.text; }
      else el.banner.textContent = '';
    }
    if (el.ver) el.ver.textContent = st.snap && st.snap.version ? 'v' + st.snap.version : '';
    if (el.foot) el.foot.textContent = st.snap ? ('wb_api ' + (st.snap.version ? 'v' + st.snap.version : '') + ' · 已运行 ' + fmtUptime(st.snap.uptime_sec)) : '尚无数据';
    if (el.sheet) {
      if (v.banner) el.sheet.setAttribute('data-status', v.banner.level); else el.sheet.removeAttribute('data-status');
    }
  }
  function build() {
    if (st.built) return;
    st.built = true;
    var wrap = document.createElement('div');
    wrap.innerHTML =
      '<div class="scrim mon-scrim" id="monScrim" hidden></div>' +
      '<section class="sheet mon-sheet" id="monSheet" role="dialog" aria-modal="true" aria-labelledby="monTitle" hidden>' +
        '<div class="sheet__head mon-head"><span class="sheet__grab" aria-hidden="true"></span><h2 class="sheet__title" id="monTitle">电脑状态</h2>' +
          '<span class="mon-pill mon-pill--unknown" id="monPill">读取中…</span><span class="mon-ver" id="monVer"></span>' +
          '<button class="iconbtn mon-x" id="monClose" type="button" aria-label="关闭电脑状态">' + icon('close') + '</button></div>' +
        '<div class="sheet__body mon-body" id="monBody"><div class="mon-meta" id="monMeta">正在读取电脑状态…</div>' +
          '<div class="mon-net" id="monNet" hidden></div>' +
          '<div class="mon-banner" id="monBanner" role="status" aria-live="polite" hidden></div><div id="monData"></div></div>' +
        '<div class="mon-foot"><div class="mon-foot__note" id="monFoot">尚无数据</div><div class="mon-foot__btns">' +
          '<button class="mon-btn" id="monRetry" type="button">' + icon('refresh') + '<span>立即刷新</span></button>' +
          '<a class="mon-btn mon-btn--link" id="monStatusLink" href="' + PAGE_URL + '" rel="noopener noreferrer">' + icon('external') + '<span>打开完整状态页</span></a>' +
        '</div></div></section>';
    var frag = document.createDocumentFragment();
    while (wrap.firstChild) frag.appendChild(wrap.firstChild);
    document.body.appendChild(frag);
    ['monScrim', 'monSheet', 'monPill', 'monVer', 'monClose', 'monMeta', 'monNet', 'monBanner', 'monData', 'monFoot', 'monRetry', 'monStatusLink', 'monBody'].forEach(function (id) {
      el[{ monScrim: 'scrim', monSheet: 'sheet', monPill: 'pill', monVer: 'ver', monClose: 'close', monMeta: 'meta', monNet: 'net', monBanner: 'banner', monData: 'data', monFoot: 'foot', monRetry: 'retry', monStatusLink: 'link', monBody: 'body' }[id]] = document.getElementById(id);
    });
    el.close.addEventListener('click', close);
    el.scrim.addEventListener('click', close);
    el.retry.addEventListener('click', manualRefresh);
    document.addEventListener('click', function (ev) {   /* 入口委托：#taskRes 由 pc-tasks.js 动态创建 */
      var n = ev.target;
      while (n && n !== document) { if (n.id === 'taskRes') { open(); return; } n = n.parentNode; }
    });
    document.addEventListener('keydown', onKey);
    document.addEventListener('visibilitychange', onVisibility);
  }
  function onKey(ev) {
    var k = ev.key || '';
    if ((k === 'Enter' || k === ' ' || ev.keyCode === 13 || ev.keyCode === 32) && ev.target && ev.target.id === 'taskRes') { ev.preventDefault(); open(); return; }
    if (!st.open) return;
    if (k === 'Escape' || k === 'Esc' || ev.keyCode === 27) { ev.preventDefault(); close(); }
  }
  function onVisibility() {
    if (!st.open) return;
    if (document.hidden) { pause(); return; }
    startUi();
    if (st.nextTimer) { clearTimeout(st.nextTimer); st.nextTimer = 0; }
    poll();
  }
  function startUi() {
    if (st.uiTimer) clearInterval(st.uiTimer);
    st.uiTimer = setInterval(function () { if (st.open && !document.hidden) updateChrome(); }, 1000);
  }
  function pause() {
    st.reqSeq++;
    if (st.ctl) { try { st.ctl.abort(); } catch (e) { /* 忽略 */ } }
    st.ctl = null; st.inFlight = false;
    if (st.nextTimer) { clearTimeout(st.nextTimer); st.nextTimer = 0; }
    if (st.uiTimer) { clearInterval(st.uiTimer); st.uiTimer = 0; }
    st.retryAt = 0;
  }
  function schedule() {
    if (!st.open || document.hidden) return;
    var delay = st.failures > 0 ? BACKOFF[Math.min(st.failures - 1, BACKOFF.length - 1)] : POLL_MS;
    st.retryAt = Date.now() + delay;
    if (st.nextTimer) clearTimeout(st.nextTimer);
    st.nextTimer = setTimeout(function () { st.nextTimer = 0; poll(); }, delay);
    updateChrome();
  }
  function onOk(j, rtt, net) {
    var now = Date.now(), snap = normalize(j);
    st.snap = snap; st.fetchedAt = now; st.failures = 0; st.err = ''; st.rtt = rtt; st.net = net || null;
    st.samples = appendSample(st.samples, now, snap.gpu && snap.gpu.util_pct, rtt);
    saveCache();
    renderData();
    schedule();
  }
  function onFail(msg) { st.failures = Math.min(999, st.failures + 1); st.err = msg || '读取失败'; schedule(); }
  /* 高精度单调时钟；老 WebView 没有 performance.now 时退回 Date.now（只是精度差，不会崩） */
  function perfNow() {
    try { if (global.performance && typeof global.performance.now === 'function') return global.performance.now(); } catch (e) { /* 忽略 */ }
    return Date.now();
  }
  function poll() {
    if (!st.open || document.hidden || st.inFlight) return;
    if (typeof global.fetch !== 'function') { onFail('当前环境不支持 fetch'); return; }
    st.inFlight = true;
    var my = ++st.reqSeq, ctl = null;
    try { if (typeof global.AbortController === 'function') ctl = new global.AbortController(); } catch (e) { ctl = null; }
    st.ctl = ctl;
    var timeoutHit = false;
    var tmr = setTimeout(function () { timeoutHit = true; if (ctl) { try { ctl.abort(); } catch (e) { /* 忽略 */ } } }, TIMEOUT_MS);
    var t0 = perfNow();
    var init = { method: 'GET', cache: 'no-store', credentials: 'omit', mode: 'cors', headers: { 'Accept': 'application/json' } };
    if (ctl) init.signal = ctl.signal;
    var p;
    try { p = global.fetch(MON_URL, init); } catch (e) { p = Promise.reject(e); }
    Promise.resolve(p).then(function (r) {
      if (!r || !r.ok) throw new Error('HTTP ' + (r ? r.status : '?'));
      var rtt = perfNow() - t0;   /* 手机→CF→PC 总往返：发起 fetch 到响应头到达（不含 JSON 解析） */
      var nh = netHeaders(r.headers, rtt);
      return Promise.resolve(r.json()).then(function (j) { return { j: j, net: nh }; });
    }).then(function (res) {
      if (my !== st.reqSeq) return;
      clearTimeout(tmr); st.inFlight = false; st.ctl = null;
      if (!res || !res.j || typeof res.j !== 'object') throw new Error('返回格式异常');
      onOk(res.j, res.net.rttMs, res.net);
    }).catch(function (e) {
      if (my !== st.reqSeq) return;
      clearTimeout(tmr); st.inFlight = false; st.ctl = null;
      var msg;
      if (timeoutHit || (e && e.name === 'AbortError')) msg = '请求超时（8 秒）';
      else {
        msg = (e && e.message) || '网络错误';
        if (/failed to fetch|networkerror|load failed|network request failed/i.test(msg)) msg = '网络不可达（离线或跨域被拦截）';
      }
      onFail(msg);
    });
  }
  function manualRefresh() {
    if (!st.open || st.inFlight) return;
    if (st.nextTimer) { clearTimeout(st.nextTimer); st.nextTimer = 0; }
    st.retryAt = 0;
    updateChrome();
    poll();
  }
  function open() {
    if (!st.built) init();
    if (!el.sheet || st.open) return;
    st.open = true; st.openedAt = Date.now(); st.failures = 0; st.err = ''; st.retryAt = 0;
    st.lastFocus = document.activeElement;
    el.scrim.hidden = false; el.sheet.hidden = false;
    if (el.body) el.body.scrollTop = 0;   /* 每次打开从顶部看起（DOM 复用，避免沿用上次滚动位置） */
    if (document.body) document.body.classList.add('mon-open');
    renderData(); updateChrome();
    try { if (el.close && el.close.focus) el.close.focus(); } catch (e) { /* 忽略 */ }
    startUi();
    poll();
  }
  function close() {
    if (!st.open) return;
    st.open = false;
    pause();
    if (el.scrim) el.scrim.hidden = true;
    if (el.sheet) el.sheet.hidden = true;
    if (document.body) document.body.classList.remove('mon-open');
    var f = st.lastFocus; st.lastFocus = null;
    if (f && typeof f.focus === 'function') { try { f.focus(); } catch (e) { /* 忽略 */ } }
  }
  function init() { if (st.built) return; loadCache(); build(); }

  global.WBMonitor = {
    open: open, close: close, refresh: manualRefresh, isOpen: function () { return !!st.open; }, _st: st, _internals: INTERNALS
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})(window);
