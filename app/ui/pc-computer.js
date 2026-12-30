/* 私人工作台 · 电脑页（pc-computer.js）· 2026-12-29 vc91
 * 一级页面（底部「电脑」栏，渲染到 #computerRoot）。接口：WBComputer{init,onShow,onHide,refresh}。
 *
 * 数据源（两张 JSON，各自独立轮询/退避/错误态/缓存，互不拖垮）：
 *   A. PC 实时状态 GET https://example.com/status.json —— 解析/格式化全部复用 WBMonitor._internals（normalize/healthInfo/
 *      sparkline/appendSample/netHeaders/fmt* 等），不复制第二套解析逻辑。
 *   B. VPS 外部探针 GET https://snap.example.com/<slug>/status.json —— 只读白名单字段；缺失/非法 → null/''，展示时一律 —/未检测，
 *      绝不出现 undefined/NaN；overall.state 只认 ok/warn/err，其它一律 unknown（灰/未检测，不默认绿）。
 *
 * 轮询：onShow 立即拉一次 + 5s；仅页面可见且处于电脑页时跑；onHide / 后台暂停（abort in-flight），缓存不丢。
 * 失败退避 5→10→20→30→60s；>30s 黄条（warn）；连续 ≥3 次或 >60s 红条（err）；旧值保留。
 * 往返 = performance.now() 从发 fetch 到响应头到达；源站耗时/CF 缓存走 netHeaders（响应头缺失 → N/A）。
 * 缓存 localStorage['wb_comp_1']（白名单 + fetchedAt + ≤60 个采样点），绝不写 Sheet 的缓存键。
 * Node（无 document）下只导出纯函数到 WBComputer._internals 供自测；浏览器下自动 init（幂等）。
 */
(function (global) {
  'use strict';

  var POLL_MS = 5000, TIMEOUT_MS = 8000, STALE_MS = 30000, FAIL_MS = 60000;
  var BACKOFF = [5000, 10000, 20000, 30000, 60000];
  var SAMPLE_MAX = 60, REFRESH_DONE_MS = 2600;
  var LS_KEY = 'wb_comp_1', CACHE_V = 1;

  var DEFAULTS = {
    STATUS_URL: 'https://example.com/status.json',
    STATUS_PAGE: 'https://example.com/status',
    VPS_STATUS_URL: 'https://snap.example.com/38926ea39ccfe41bb848/status.json',
    SNAPSHOT_URL: 'https://snap.example.com/38926ea39ccfe41bb848/',
    BACKUP_URL: 'https://backup.example.com'
  };
  var MAIN_URL = 'https://example.com';

  function cfg() {
    var c = (global.WBPC && global.WBPC.CONFIG) || {};
    return {
      statusUrl: (typeof c.STATUS_URL === 'string' && c.STATUS_URL) || DEFAULTS.STATUS_URL,
      statusPage: (typeof c.STATUS_PAGE === 'string' && c.STATUS_PAGE) || DEFAULTS.STATUS_PAGE,
      vpsStatusUrl: (typeof c.VPS_STATUS_URL === 'string' && c.VPS_STATUS_URL) || DEFAULTS.VPS_STATUS_URL,
      snapshotUrl: (typeof c.SNAPSHOT_URL === 'string' && c.SNAPSHOT_URL) || DEFAULTS.SNAPSHOT_URL,
      backupUrl: (typeof c.BACKUP_URL === 'string' && c.BACKUP_URL) || DEFAULTS.BACKUP_URL
    };
  }
  function mon() { var m = global.WBMonitor; return (m && m._internals) || null; }

  /* ================= 纯函数：基础 ================= */
  function num(v) { return (typeof v === 'number' && isFinite(v)) ? v : null; }
  function str(v, max) { return typeof v === 'string' ? v.slice(0, max || 80) : ''; }
  function clamp(v, a, b) { return Math.max(a, Math.min(b, v)); }
  function nonNeg(v) { v = num(v); return (v != null && v >= 0) ? v : null; }
  function esc(s) {
    var c = global.WBPC;
    if (c && typeof c.esc === 'function') { try { return c.esc(String(s == null ? '' : s)); } catch (e) { /* 兜底 */ } }
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }
  function icon(name) {
    var c = global.WBPC;
    if (c && typeof c.icon === 'function') { try { return c.icon(name, 'comp-ico'); } catch (e) { /* 兜底 */ } }
    return '<svg class="icon comp-ico" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  }

  /* ================= 纯函数：时间/数字格式化（复用 Sheet 的语义，缺值一律 —/N/A） ================= */
  function hmsOf(v) {
    if (typeof v !== 'string') return '';
    var m = /(?:^|[T\s])(\d{1,2}:\d{2}(?::\d{2})?)(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?\s*$/.exec(v);
    if (!m) return '';
    var parts = m[1].split(':');
    var hh = parts[0].length < 2 ? '0' + parts[0] : parts[0];
    return hh + ':' + parts[1] + (parts[2] ? ':' + parts[2] : '');
  }
  function tsMs(v) { v = num(v); return v == null ? null : (v > 1e12 ? v : v * 1000); }
  function clockFromTs(v) {
    var ms = tsMs(v); if (ms == null) return '';
    var M = mon(); if (M && typeof M.clock === 'function') return M.clock(ms);
    var d = new Date(ms), p2 = function (n) { return (n < 10 ? '0' : '') + n; };
    return p2(d.getHours()) + ':' + p2(d.getMinutes()) + ':' + p2(d.getSeconds());
  }
  function fmtPct(v) { var M = mon(); if (M && M.fmtPct) return M.fmtPct(v); v = num(v); return v == null ? '—' : Math.round(v * 10) / 10 + '%'; }
  function fmtNum(v) { var M = mon(); if (M && M.fmtNum) return M.fmtNum(v); v = num(v); return v == null ? '—' : String(Math.round(v * 10) / 10); }
  function fmtInt(v) { var M = mon(); if (M && M.fmtInt) return M.fmtInt(v); v = num(v); return v == null ? '—' : String(Math.round(v)); }
  function fmtGB(v) { var M = mon(); if (M && M.fmtGB) return M.fmtGB(v); v = num(v); return v == null ? '—' : (v / 1024).toFixed(1); }
  function fmtCtx(v) { var M = mon(); if (M && M.fmtCtx) return M.fmtCtx(v); v = num(v); if (v == null) return ''; return v >= 1048576 ? (v / 1048576).toFixed(1) + 'M' : (v >= 1024 ? Math.round(v / 1024) + 'K' : String(v)); }
  function fmtRtt(v) { var M = mon(); if (M && M.fmtRtt) return M.fmtRtt(v); v = num(v); return v == null ? 'N/A' : Math.round(v) + 'ms'; }
  function fmtMs(v) { var M = mon(); if (M && M.fmtMs) return M.fmtMs(v); v = num(v); return v == null ? 'N/A' : (Math.round(v * 10) / 10) + 'ms'; }
  function fmtUptime(v) { var M = mon(); if (M && M.fmtUptime) return M.fmtUptime(v); return '—'; }
  function fmtAgo(v) { var M = mon(); if (M && M.fmtAgo) return M.fmtAgo(v); return ''; }
  function shortDate(s) { s = str(s, 20); var m = /^(\d{4})-(\d{2})-(\d{2})/.exec(s); return m ? m[2] + '-' + m[3] : (s || '—'); }
  function pctFrom(p, used, total) {
    var M = mon();
    if (M && typeof M.pctFrom === 'function') return M.pctFrom(p, used, total);
    p = num(p); if (p != null) return p;
    used = num(used); total = num(total);
    return (used != null && total != null && total > 0) ? used / total * 100 : null;
  }

  /* ================= 纯函数：VPS 外部探针白名单归一化 ================= */
  function normState(v) {
    var s = str(v, 16).toLowerCase();
    if (s === 'ok') return 'ok';
    if (s === 'warn' || s === 'warning') return 'warn';
    if (s === 'err' || s === 'error' || s === 'critical') return 'err';
    return '';
  }
  function overallInfo(o) {
    o = (o && typeof o === 'object' && !Array.isArray(o)) ? o : {};
    var st = normState(o.state);
    return { state: st || 'unknown', cls: st || 'unknown', text: str(o.text, 60) };
  }
  function overallDisplay(info) {
    if (!info) return '未检测';
    if (info.text) return info.text;
    if (info.cls === 'ok') return '运行正常';
    if (info.cls === 'warn') return '有警告';
    if (info.cls === 'err') return '异常';
    return '未检测';
  }
  function normTarget(t) {
    t = (t && typeof t === 'object' && !Array.isArray(t)) ? t : {};
    var cf = num(t.consecutive_fail);
    return {
      label: str(t.label, 40), name: str(t.name, 80), url: str(t.url, 160),
      ok: t.ok === true ? true : (t.ok === false ? false : null),
      last_ok: str(t.last_ok, 48), last_ok_ts: num(t.last_ok_ts), last_fail_ts: num(t.last_fail_ts),
      consecutive_fail: (cf != null && cf >= 0) ? Math.floor(cf) : null,
      since: str(t.since, 48), last_change: str(t.last_change, 48), last_change_ts: num(t.last_change_ts),
      last_alert: str(t.last_alert, 80), last_alert_kind: str(t.last_alert_kind, 24),
      last_error: str(t.last_error, 200), last_latency_ms: nonNeg(t.last_latency_ms)
    };
  }
  function vpsNormalize(raw) {
    var r = (raw && typeof raw === 'object' && !Array.isArray(raw)) ? raw : {};
    var o = (r.overall && typeof r.overall === 'object' && !Array.isArray(r.overall)) ? r.overall : {};
    var tg = (r.targets && typeof r.targets === 'object' && !Array.isArray(r.targets)) ? r.targets : {};
    var hist = [];
    if (Array.isArray(r.history)) {
      for (var i = 0; i < r.history.length && hist.length < 8; i++) {
        var e = r.history[i];
        if (!e || typeof e !== 'object' || Array.isArray(e)) continue;
        hist.push({
          ts: num(e.ts), time: str(e.time, 48), target: str(e.target, 16), target_label: str(e.target_label, 40),
          from: str(e.from, 16), to: str(e.to, 16), detail: str(e.detail, 160)
        });
      }
    }
    var summary = '';
    if (typeof r.summary === 'string') summary = str(r.summary, 160);
    else if (r.summary && typeof r.summary === 'object' && typeof r.summary.text === 'string') summary = str(r.summary.text, 160);
    return {
      generated_at: str(r.generated_at, 48), generated_ts: num(r.generated_ts),
      source: str(r.source, 120), independence: str(r.independence, 100),
      probe_interval_seconds: nonNeg(r.probe_interval_seconds),
      overall: { state: normState(o.state), text: str(o.text, 60) },
      summary: summary,
      targets: { main: normTarget(tg.main), backup: normTarget(tg.backup) },
      history: hist
    };
  }
  function vpsTimeText(v) {
    if (!v) return '—';
    return hmsOf(v.generated_at) || (v.generated_ts != null ? clockFromTs(v.generated_ts) : '') || '—';
  }
  function targetOkText(t) {
    if (!t) return '—';
    return hmsOf(t.last_ok) || (t.last_ok_ts != null ? clockFromTs(t.last_ok_ts) : '') || '—';
  }
  function targetFailText(t) {
    if (!t) return '';
    return hmsOf(t.last_fail_ts) || (t.last_fail_ts != null ? clockFromTs(t.last_fail_ts) : '') || '';
  }
  /* 每路探针的展示模型：未知一律灰 + 未检测，不默认绿 */
  function vpsTargetView(v, key) {
    var t = (v && v.targets && v.targets[key]) ? v.targets[key] : null;
    var fallback = key === 'main' ? '主入口' : '备用入口';
    if (!t) return { key: key, label: fallback, name: fallback, url: '', tone: 'unknown', stateWord: '未检测', latencyText: '—', lastOkText: '—', lastFailText: '', failCount: 0, errorText: '' };
    var tone = t.ok === true ? 'ok' : (t.ok === false ? 'err' : 'unknown');
    var word = t.ok === true ? '正常' : (t.ok === false ? '无响应' : '未检测');
    return {
      key: key, label: t.label || fallback, name: t.name || t.label || fallback, url: t.url || '',
      tone: tone, stateWord: word,
      latencyText: t.last_latency_ms != null ? Math.round(t.last_latency_ms) + ' ms' : '—',
      lastOkText: targetOkText(t),
      lastFailText: targetFailText(t),
      failCount: (t.consecutive_fail != null && t.consecutive_fail > 0) ? t.consecutive_fail : 0,
      errorText: t.last_error || ''
    };
  }
  /* 最近 1–2 条历史（最新在前），全部白名单字段 */
  function vpsHistoryView(v) {
    var arr = (v && Array.isArray(v.history)) ? v.history : [];
    var out = [];
    for (var i = arr.length - 1; i >= 0 && out.length < 2; i--) {
      var e = arr[i]; if (!e) continue;
      var time = hmsOf(e.time) || (e.ts != null ? clockFromTs(e.ts) : '') || '—';
      var label = e.target_label || e.target || '—';
      var change = (e.from || '—') + ' → ' + (e.to || '—');
      if (!time && !label && !e.detail) continue;
      out.push({ time: time, label: label, change: change, detail: e.detail || '' });
    }
    return out;
  }

  /* ================= 纯函数：PC 状态机 + 综合展示模型（复用 Sheet 的阈值/健康语义） ================= */
  function rank(t) { return t === 'err' ? 3 : (t === 'warn' ? 2 : (t === 'unknown' ? 1 : 0)); }
  function worse(a, b) { return rank(b) > rank(a) ? b : (a || b || 'ok'); }

  function modeModelView(snap) {
    var md = (snap && snap.mode) || {}, mo = (snap && snap.model) || {};
    var modeText = '—', sub = [];
    if (md.available) {
      if (md.switching) {
        modeText = '切换中' + (md.target ? ' → ' + md.target : '');
        sub.push(num(md.progress) != null ? '进度 ' + Math.round(clamp(md.progress, 0, 100)) + '%' : '切换中');
      } else {
        modeText = md.label || '—';
      }
    }
    if (snap && snap.model_switch && snap.model_switch.active) sub.push('模型切换中');
    var modelText = '—';
    if (mo.available) {
      modelText = mo.name || '—';
      if (num(mo.n_ctx) > 0) sub.push(fmtCtx(mo.n_ctx) + ' 上下文');
      if (mo.vision) sub.push('视觉');
      if (mo.quant) sub.push(mo.quant);
    } else {
      sub.push('模型信息不可用');
    }
    return { modeText: modeText, modelText: modelText, sub: sub.join(' · ') };
  }

  /* 输入可带 now；阈值与 Sheet 一致：>30s 黄、≥3 次失败或 >60s 红；旧值保留（bad=true 即快照入口加重） */
  function pcStateOf(input) {
    input = input || {};
    var M = mon();
    var now = num(input.now) != null ? input.now : Date.now();
    var snap = input.snap || null;
    var failures = Math.max(0, num(input.failures) || 0);
    var fetchedAt = num(input.fetchedAt) || 0, openedAt = num(input.openedAt) || 0;
    var err = str(input.err, 120), retryAt = num(input.retryAt) || 0;
    var ref = fetchedAt > 0 ? fetchedAt : openedAt;
    var age = ref > 0 ? Math.max(0, now - ref) : 0;
    var stale = age > STALE_MS;
    var level = '';
    if (failures >= 3 || age > FAIL_MS) level = 'err';
    else if (failures >= 1 || stale) level = 'warn';
    var bad = failures > 0 || stale;
    var health = snap ? (M && M.healthInfo ? M.healthInfo(snap) : { cls: 'unknown', text: '状态未知' }) : null;
    var pill;
    if (health) {
      if (level === 'warn' || level === 'err') pill = { cls: level, text: '旧数据 · ' + health.text };
      else pill = { cls: health.cls, text: health.text };
    } else if (bad) {
      pill = { cls: level === 'err' ? 'err' : 'warn', text: failures > 0 ? (level === 'err' ? '不可达' : '暂时连不上') : '数据过期' };
    } else {
      pill = { cls: 'unknown', text: '读取中…' };
    }
    var meta;
    if (snap) {
      var hm = hmsOf(snap.time_local) || (num(snap.time) != null ? clockFromTs(snap.time) : '');
      meta = '更新于 ' + (hm || '—') + '（' + (fetchedAt > 0 ? fmtAgo(Math.max(0, now - fetchedAt)) : '—') + '）· 已运行 ' + fmtUptime(snap.uptime_sec) + ' · 每 5 秒刷新' +
        ((fetchedAt > 0 && (now - fetchedAt) > 120000) ? ' · 上次成功 ' + clockFromTs(fetchedAt) : '');
    } else {
      meta = failures ? '暂时读不到电脑状态 · 正在重试' : '正在读取电脑状态…';
    }
    if (failures > 0) {
      var wait = retryAt > now ? Math.ceil((retryAt - now) / 1000) : 0;
      meta += ' · 刷新失败（第 ' + failures + ' 次）' + (wait > 0 ? '，' + wait + ' 秒后重试' : '，正在重试');
    }
    var mm = modeModelView(snap);
    return {
      snap: snap, failures: failures, fetchedAt: fetchedAt, openedAt: openedAt, err: err, retryAt: retryAt,
      age: age, stale: stale, level: level, bad: bad, health: health, pill: pill, meta: meta,
      modeText: mm.modeText, modelText: mm.modelText, modeSub: mm.sub, rttMs: num(input.rttMs)
    };
  }

  /* VPS 状态机：unreachable = 本页拉不到探针或数据过期；overall 是探针自己对 PC 两路的结论（两者分开，不混淆） */
  function vpsStateOf(input) {
    input = input || {};
    var now = num(input.now) != null ? input.now : Date.now();
    var v = input.data || null;
    var failures = Math.max(0, num(input.failures) || 0);
    var fetchedAt = num(input.fetchedAt) || 0, openedAt = num(input.openedAt) || 0;
    var err = str(input.err, 120), retryAt = num(input.retryAt) || 0;
    var ref = fetchedAt > 0 ? fetchedAt : openedAt;
    var age = ref > 0 ? Math.max(0, now - ref) : 0;
    var stale = age > STALE_MS;
    var level = '';
    if (failures >= 3 || age > FAIL_MS) level = 'err';
    else if (failures >= 1 || stale) level = 'warn';
    var unreachable = failures > 0 || stale;
    var overall = v ? overallInfo(v.overall) : { state: 'unknown', cls: 'unknown', text: '' };
    var disp = overallDisplay(overall);
    var pill;
    if (!v) pill = unreachable ? { cls: level === 'err' ? 'err' : 'warn', text: '暂时不可达' } : { cls: 'unknown', text: '检查中…' };
    else if (unreachable) pill = { cls: level === 'err' ? 'err' : 'warn', text: '旧数据 · ' + disp };
    else pill = { cls: overall.cls, text: disp };
    var meta;
    if (v) {
      meta = '探针更新于 ' + vpsTimeText(v) + (v.probe_interval_seconds != null ? ' · 每 ' + Math.round(v.probe_interval_seconds) + ' 秒探测' : '') + ' · VPS 独立于电脑';
    } else {
      meta = failures ? '外部探针暂不可达 · 正在重试' : '正在读取外部探针…';
    }
    if (failures > 0) {
      var wait = retryAt > now ? Math.ceil((retryAt - now) / 1000) : 0;
      meta += ' · 刷新失败（第 ' + failures + ' 次）' + (wait > 0 ? '，' + wait + ' 秒后重试' : '，正在重试');
    }
    return {
      data: v, failures: failures, fetchedAt: fetchedAt, openedAt: openedAt, err: err, retryAt: retryAt,
      age: age, stale: stale, level: level, unreachable: unreachable,
      overall: overall, overallText: disp, pill: pill, meta: meta
    };
  }

  /* Hero：首屏一句结论 + 状态色；灰色只表示未知。PC 与 VPS 的状态在句子里分开表述，不混为一谈。 */
  function heroView(pc, vp) {
    pc = pc || {}; vp = vp || {};
    var hasPc = !!pc.snap, pcBad = !!pc.bad, health = pc.health || null;
    var hasVps = !!vp.data, vpUnreach = !!vp.unreachable;
    var ov = vp.overall || { state: 'unknown', cls: 'unknown', text: '' };
    var ovCls = ov.cls || 'unknown';
    var ovText = overallDisplay(ov);
    var rttHero = num(pc.rttMs);
    var healthCls = (health && (health.cls === 'warn' || health.cls === 'err')) ? health.cls : '';
    var pcLoading = !hasPc && !pcBad;
    var parts = [], tone;
    if (pcLoading) {
      tone = 'unknown';
      parts.push('正在读取电脑状态…');
    } else if (pcBad) {
      parts.push((pc.failures > 0 || !hasPc) ? '电脑不可达' : '电脑状态过期');
      tone = pc.level === 'err' ? 'err' : 'warn';
    } else {
      parts.push('电脑在线');
      if (healthCls) { parts.push(health.text); tone = healthCls; }
      else tone = 'ok';
    }
    if (vpUnreach) {
      parts.push('外部探针暂不可达');
      if (pcBad) { tone = 'err'; }        /* 两边都失败 → 红 */
      else tone = worse(tone, vp.level === 'err' ? 'err' : 'warn');
    } else if (!hasVps) {
      parts.push('正在检查外部探针…');
      tone = worse(tone, 'unknown');
    } else if (ovCls === 'ok') {
      parts.push(tone === 'ok' && !healthCls && !(rttHero != null && rttHero > 1500) ? '一切正常' : 'VPS 探针正常');
    } else if (ovCls === 'warn' || ovCls === 'err') {
      parts.push('外部探针：' + ovText);
      tone = worse(tone, ovCls);
    } else {
      parts.push('外部探针未检测');
      tone = worse(tone, 'unknown');
    }
    if (rttHero != null && rttHero > 3000) { parts.push('链路很慢，操作可能超时'); tone = worse(tone, 'err'); }
    else if (rttHero != null && rttHero > 1500) { parts.push('链路较慢'); tone = worse(tone, 'warn'); }
    if (pcBad && vpUnreach) tone = 'err';
    return { tone: tone || 'unknown', title: parts.join(' · ') };
  }

  /* 第二行短文案：390 宽保证一行、360 宽最多两行；相对秒数/失败次数由横幅与各分组说明，避免出现孤字换行。 */
  function heroSub(pc, vp) {
    var parts = [];
    if (pc && pc.snap) {
      var t = hmsOf(pc.snap.time_local) || (num(pc.snap.time) != null ? clockFromTs(pc.snap.time) : '');
      parts.push('电脑 ' + (t || '—') + (pc.bad ? '（旧）' : ''));
      /* DP-04：降级展示旧数据时在首屏标注上次成功时间 */
      if (pc.bad && pc.fetchedAt > 0) parts.push('上次成功 ' + clockFromTs(pc.fetchedAt));
    } else if (pc && pc.bad) {
      parts.push('电脑读取失败');
    } else {
      parts.push('电脑读取中…');
    }
    if (vp && vp.data) {
      parts.push('VPS ' + vpsTimeText(vp.data) + (vp.unreachable ? '（旧）' : ''));
    } else if (vp && vp.unreachable) {
      parts.push('VPS 不可达');
    } else {
      parts.push('VPS 检查中…');
    }
    parts.push('每 5 秒刷新');
    return parts.join(' · ');
  }

  /* 唯一 aria-live 的内容：状态条/横幅。文本只随状态变化（不含秒级倒计时，避免读屏刷屏）。 */
  function composeBanner(pc, vp) {
    if (!pc || !vp) return { level: '', text: '' };
    var pcBad = !!pc.bad, vpUnreach = !!vp.unreachable;
    var ov = vp.overall || { state: 'unknown', cls: 'unknown', text: '' };
    var health = pc.health || null;
    var pcHealthIssue = !pcBad && health && (health.cls === 'warn' || health.cls === 'err');
    var vpIssue = !vpUnreach && (ov.cls === 'warn' || ov.cls === 'err');
    if (!pcBad && !vpUnreach && !pcHealthIssue && !vpIssue) return { level: '', text: '' };
    var level;
    if (pcBad || vpUnreach) {
      if (pcBad && vpUnreach) level = 'err';
      else if (pc.level === 'err' || vp.level === 'err') level = 'err';
      else level = 'warn';
    } else if ((pcHealthIssue && health.cls === 'err') || (vpIssue && ov.cls === 'err')) {
      level = 'err';
    } else {
      level = 'warn';
    }
    var details = [];
    if (pcBad) {
      if (pc.failures > 0) {
        var d = (pc.err || '刷新失败') + '（第 ' + pc.failures + ' 次）';
        if (pc.snap) {
          var pt = hmsOf(pc.snap.time_local) || (num(pc.snap.time) != null ? clockFromTs(pc.snap.time) : '');
          d += '，以下为 ' + (pt || '—') + ' 的旧数据';
        } else d += '，正在重试';
        details.push(d);
      } else if (pc.stale) {
        details.push(pc.snap ? ('数据已 ' + Math.round(pc.age / 1000) + ' 秒未更新，正在重试') : '读取超时，正在重试');
      }
    }
    if (vpUnreach) {
      var vd;
      if (vp.failures > 0) {
        vd = '外部探针刷新失败（第 ' + vp.failures + ' 次）';
        if (vp.data) vd += '，显示 ' + vpsTimeText(vp.data) + ' 的旧数据';
        else vd += '，正在重试';
      } else {
        vd = vp.data ? ('探针数据已 ' + Math.round(vp.age / 1000) + ' 秒未更新，显示 ' + vpsTimeText(vp.data) + ' 的旧数据') : '探针数据未更新';
      }
      details.push(vd);
    }
    if (!pcBad && pcHealthIssue) details.push('电脑健康：' + health.text);
    if (!vpUnreach && vpIssue) details.push('外部探针报告：' + overallDisplay(ov));
    if (pcBad || vpUnreach) details.push('可点下方「刷新」重试');
    var title = heroView(pc, vp).title;
    return { level: level, text: title + '：' + details.join('；') };
  }

  /* ================= 纯函数：缓存 ================= */
  function parseCache(raw) {
    var out = { pc: null, vps: null };
    if (!raw || typeof raw !== 'object' || raw.v !== CACHE_V) return out;
    var M = mon();
    if (raw.pc && typeof raw.pc === 'object' && M) {
      var f = num(raw.pc.fetchedAt);
      if (f > 0 && raw.pc.data && typeof raw.pc.data === 'object') {
        var samples = [], arr = Array.isArray(raw.pc.samples) ? raw.pc.samples : [];
        for (var i = 0; i < arr.length && samples.length < SAMPLE_MAX; i++) {
          var s = arr[i]; if (!s || typeof s !== 'object') continue;
          var t = num(s.t); if (t == null) continue;
          samples.push({ t: t, u: num(s.u), r: num(s.r) });
        }
        out.pc = { fetchedAt: f, data: M.normalize(raw.pc.data), samples: samples };
      }
    }
    if (raw.vps && typeof raw.vps === 'object') {
      var vf = num(raw.vps.fetchedAt);
      if (vf > 0 && raw.vps.data && typeof raw.vps.data === 'object') out.vps = { fetchedAt: vf, data: vpsNormalize(raw.vps.data) };
    }
    return out;
  }

  var INTERNALS = {
    POLL_MS: POLL_MS, TIMEOUT_MS: TIMEOUT_MS, STALE_MS: STALE_MS, FAIL_MS: FAIL_MS, BACKOFF: BACKOFF,
    SAMPLE_MAX: SAMPLE_MAX, LS_KEY: LS_KEY, MAIN_URL: MAIN_URL,
    vpsNormalize: vpsNormalize, overallInfo: overallInfo, overallDisplay: overallDisplay, vpsTargetView: vpsTargetView,
    vpsHistoryView: vpsHistoryView, vpsTimeText: vpsTimeText, hmsOf: hmsOf, tsMs: tsMs, clockFromTs: clockFromTs,
    pcStateOf: pcStateOf, vpsStateOf: vpsStateOf, heroView: heroView, heroSub: heroSub, composeBanner: composeBanner,
    parseCache: parseCache, modeModelView: modeModelView
  };

  /* ================= Node（无 document）：只导出纯函数 ================= */
  if (typeof document === 'undefined') {
    global.WBComputer = { _internals: INTERNALS };
    return;
  }

  /* ================= 浏览器运行时 ================= */
  var st = {
    inited: false, built: false, shown: false, started: false, root: null,
    openedAt: 0, uiTimer: 0, refreshPending: false, refreshDoneAt: 0, refreshDoneTimer: 0,
    freshOk: false, waitSince: 0, pcHeld: null,   /* DP-04：本次会话是否成功刷新过；旧缓存暂存；等待起点 */
    lastBannerKey: '', view: null,
    pc: { snap: null, fetchedAt: 0, failures: 0, err: '', samples: [], net: null, inFlight: false, ctl: null, seq: 0, timer: 0, retryAt: 0 },
    vps: { data: null, fetchedAt: 0, failures: 0, err: '', inFlight: false, ctl: null, seq: 0, timer: 0, retryAt: 0 },
    boundVis: false, boundObs: false, boundNet: false, obs: null
  };
  var el = {};

  function q(id) { return st.root ? st.root.querySelector('#' + id) : null; }

  function loadCache() {
    st.waitSince = Date.now();
    try {
      var raw = JSON.parse(global.localStorage.getItem(LS_KEY) || 'null');
      var c = parseCache(raw);
      if (c.pc) {
        var age = Date.now() - c.pc.fetchedAt;
        /* DP-04：缓存超过 120s 且本次会话还没成功刷新过 → 首帧先骨架/“正在读取电脑状态…”，不拿旧快照当在线；
           8s 内仍没刷新成功再降级展示旧数据（元信息里带「上次成功 HH:MM:SS」）。 */
        if (age > 120000 && !st.freshOk) {
          st.pcHeld = c.pc;
          /* 兜底：8.2s 后无论 1s 定时器是否在跑（headless/后台可能 document.hidden）都降级展示旧数据 */
          try {
            setTimeout(function () {
              if (st.pcHeld) { releaseHeld(); if (st.built) renderData(); }
            }, 8200);
          } catch (eR) { /* 忽略 */ }
        } else {
          st.pc.snap = c.pc.data; st.pc.fetchedAt = c.pc.fetchedAt; st.pc.samples = c.pc.samples;
        }
      }
      if (c.vps) { st.vps.data = c.vps.data; st.vps.fetchedAt = c.vps.fetchedAt; }
    } catch (e) { /* 损坏缓存忽略 */ }
  }
  function releaseHeld() {
    if (!st.pcHeld) return;
    var h = st.pcHeld;
    st.pcHeld = null;
    st.pc.snap = h.data; st.pc.fetchedAt = h.fetchedAt; st.pc.samples = h.samples;
  }
  function saveCache() {
    try {
      global.localStorage.setItem(LS_KEY, JSON.stringify({
        v: CACHE_V,
        pc: st.pc.snap ? { fetchedAt: st.pc.fetchedAt, data: st.pc.snap, samples: st.pc.samples.slice(-SAMPLE_MAX) } : null,
        vps: st.vps.data ? { fetchedAt: st.vps.fetchedAt, data: st.vps.data } : null
      }));
    } catch (e) { /* 配额满/隐私模式忽略 */ }
  }

  /* ---------- HTML 片段（全部动态文本 esc） ---------- */
  function sectionTitle(ico, title, id) {
    return '<h2 class="comp-h2" id="' + id + '">' + icon(ico) + '<span>' + esc(title) + '</span></h2>';
  }
  function skelGrid(n) {
    var h = '<div class="comp-grid2" aria-hidden="true">';
    for (var i = 0; i < n; i++) h += '<span class="mon-skel"></span>';
    return h + '</div>';
  }
  function skelLines(n) {
    var h = '<div class="comp-skel-lines" aria-hidden="true">';
    for (var i = 0; i < n; i++) h += '<span class="comp-skel-line"></span>';
    return h + '</div>';
  }
  function bar(p, label) {
    var v = num(p), w = v == null ? 0 : clamp(v, 0, 100);
    return '<span class="mon-bar" role="img" aria-label="' + esc(label) + ' ' + (v == null ? '未知' : Math.round(v * 10) / 10 + '%') +
      '"><i style="width:' + Math.round(w * 10) / 100 + '%"></i></span>';
  }
  function metric(tone, title, value, sub, side) {
    return '<div class="comp-metric">' +
      '<div class="comp-metric__head"><span class="comp-metric__name">' + icon(tone) + '<span>' + esc(title) + '</span></span>' +
      (side != null ? '<span class="comp-metric__side">' + esc(side) + '</span>' : '') + '</div>' +
      '<div class="comp-metric__value">' + esc(value) + '</div>' +
      (sub ? '<div class="comp-metric__sub">' + esc(sub) + '</div>' : '') +
      '</div>';
  }

  function realtimeHTML() {
    var S = st.pc, M = mon();
    if (!S.snap) {
      if (S.failures > 0 && !st.pcHeld) return '<div class="comp-empty">电脑状态暂不可用' + (S.err ? '（' + esc(S.err) + '）' : '') + '，正在重试…</div>';
      return skelGrid(4) + '<div class="comp-note">' + (st.pcHeld ? '正在读取电脑状态…' : '读取中…') + '</div>';
    }
    var snap = S.snap;
    var html = '';
    if (snap.degraded || snap.ok === false) html += '<div class="mon-degraded">' + icon('alert') + '<span>服务降级中：部分功能可能不可用</span></div>';
    var md = snap.mode || {}, mo = snap.model || {}, g = snap.gpu || {}, ra = snap.ram || {}, q = snap.queue || {}, jb = snap.jobs || {};
    var mm = modeModelView(snap);
    var modeSub = '模型 ' + mm.modelText + (mm.sub && mm.sub !== '—' ? ' · ' + mm.sub : '');

    var gpuP = pctFrom(g.pct, g.used_mb, g.total_mb);
    var gpuMiss = !g.available || (gpuP == null && num(g.used_mb) == null && num(g.total_mb) == null);
    var gpuHtml;
    if (gpuMiss) {
      gpuHtml = metric('cpu', 'GPU 显存', '—', 'GPU 数据暂缺');
    } else {
      var gsub = [];
      if (num(g.temp_c) != null) gsub.push(fmtNum(g.temp_c) + '°C');
      if (num(g.util_pct) != null) gsub.push('利用率 ' + fmtPct(g.util_pct));
      gpuHtml = '<div class="comp-metric">' +
        '<div class="comp-metric__head"><span class="comp-metric__name">' + icon('cpu') + '<span>GPU 显存</span></span><span class="comp-metric__side">' + esc(fmtPct(gpuP)) + '</span></div>' +
        '<div class="comp-metric__value">' + esc(fmtGB(g.used_mb) + ' / ' + fmtGB(g.total_mb) + ' GB') + '</div>' +
        bar(gpuP, 'GPU 显存占用') +
        '<div class="comp-metric__sub">' + esc(gsub.length ? gsub.join(' · ') : '温度/利用率暂缺') + '</div>' +
        '</div>';
    }

    var ramP = pctFrom(ra.pct, ra.used_mb, ra.total_mb);
    var ramMiss = !ra.available || (ramP == null && num(ra.used_mb) == null && num(ra.total_mb) == null);
    var ramHtml;
    if (ramMiss) {
      ramHtml = metric('gauge', '内存', '—', '内存数据暂缺');
    } else {
      ramHtml = '<div class="comp-metric">' +
        '<div class="comp-metric__head"><span class="comp-metric__name">' + icon('gauge') + '<span>内存</span></span><span class="comp-metric__side">' + esc(fmtPct(ramP)) + '</span></div>' +
        '<div class="comp-metric__value">' + esc(fmtGB(ra.used_mb) + ' / ' + fmtGB(ra.total_mb) + ' GB') + '</div>' +
        bar(ramP, '内存占用') +
        '<div class="comp-metric__sub">' + esc(num(ra.free_mb) != null ? '空闲 ' + fmtGB(ra.free_mb) + ' GB' : '空闲内存暂缺') + '</div>' +
        '</div>';
    }

    var qHtml;
    if (!q.available) {
      qHtml = metric('tasks', '任务队列', '—', '队列数据暂缺');
    } else {
      var qs = [];
      if (num(q.all) != null) qs.push('累计 ' + Math.round(q.all));
      if (num(q.done) != null) qs.push('完成 ' + Math.round(q.done));
      if (num(q.failed) != null) qs.push('失败 ' + Math.round(q.failed));
      if (num(q.cancelled) != null) qs.push('取消 ' + Math.round(q.cancelled));
      var jobsLine = '';
      if (num(jb.running) != null || num(jb.total) != null) jobsLine = '后台任务 ' + fmtInt(jb.running) + ' / ' + fmtInt(jb.total);
      qHtml = '<div class="comp-metric">' +
        '<div class="comp-metric__head"><span class="comp-metric__name">' + icon('tasks') + '<span>任务队列</span></span></div>' +
        '<div class="comp-metric__value">' + esc('执行 ' + fmtInt(q.running) + ' · 等待 ' + fmtInt(q.waiting)) + '</div>' +
        '<div class="comp-metric__sub">' + esc(qs.length ? qs.join(' · ') : '累计数据暂缺') + '</div>' +
        (jobsLine ? '<div class="comp-metric__sub">' + esc(jobsLine) + '</div>' : '') +
        '</div>';
    }

    html += '<div class="comp-grid2">' +
      metric('sliders', '模式 · 模型', mm.modeText, modeSub) +
      gpuHtml + ramHtml + qHtml +
      '</div>';

    /* 服务 + QIS（ComfyUI 未运行在文本模式属正常 → 中性灰，不标红） */
    var sv = snap.services || {};
    html += '<div class="comp-divider"></div>';
    html += '<div class="comp-line"><span class="comp-line__k">服务</span><span class="comp-line__v">';
    if (!sv.available) html += '<span class="comp-na">服务状态暂缺</span>';
    else {
      html += '<span class="mon-chip mon-chip--' + (sv.llm_up ? 'ok' : 'err') + '">LLM ' + (sv.llm_up ? '在线' : '离线') + '</span>';
      html += '<span class="mon-chip mon-chip--' + (sv.comfy_up ? 'ok' : 'neutral') + '">ComfyUI ' + (sv.comfy_up ? '运行中' : '未运行') + '</span>';
    }
    html += '</span></div>';
    if (sv.available && !sv.comfy_up) html += '<div class="comp-note comp-indent">文本模式下 ComfyUI 未运行属正常</div>';

    var qi = snap.qis || {};
    html += '<div class="comp-line"><span class="comp-line__k">QIS 简报</span><span class="comp-line__v">';
    if (!qi.available) html += '<span class="comp-na">QIS 状态暂缺</span>';
    else {
      var qcls = qi.stale ? 'warn' : (qi.ok ? 'ok' : 'err');
      var qtxt = qi.stale ? '数据过期' : (qi.ok ? '正常' : '异常');
      html += '<span class="mon-chip mon-chip--' + qcls + '">' + qtxt + '</span>';
      var qp = [];
      if (num(qi.count) != null) qp.push(Math.round(qi.count) + ' 条');
      qp.push('数据日 ' + shortDate(qi.asOf));
      qp.push(qi.stale ? '已过期' : '未过期');
      html += '<span class="comp-line__sub">' + esc(qp.join(' · ')) + '</span>';
    }
    html += '</span></div>';
    if (qi.available && qi.stale) html += '<div class="mon-warnline">QIS 数据不是最新的（数据日 ' + esc(shortDate(qi.asOf)) + '），只当旧闻看</div>';
    return html;
  }

  function rowHTML(k, v, mono) {
    return '<div class="comp-row"><span class="comp-row__k">' + esc(k) + '</span><span class="comp-row__v' + (mono ? ' comp-row__v--mono' : '') + '">' + esc(v) + '</span></div>';
  }

  function linkHTML() {
    var S = st.pc, M = mon();
    if (!S.snap) return (S.failures > 0 && !st.pcHeld) ? '<div class="comp-empty">链路数据暂不可用，正在重试…</div>' : skelLines(3) + '<div class="comp-note">' + (st.pcHeld ? '正在读取电脑状态…' : '读取中…') + '</div>';
    var net = S.net || null;
    var html = '<div class="comp-rows">' +
      rowHTML('往返', fmtRtt(net ? net.rttMs : null), false) +
      rowHTML('源站', fmtMs(net ? net.originMs : null), false) +
      rowHTML('CF 缓存', (net && net.cacheStatus) ? net.cacheStatus : 'N/A', true) +
      rowHTML('来源', (net && net.originSrc) ? net.originSrc : 'N/A', true) +
      '</div>';
    var rttNow = num(net ? net.rttMs : null);
    if (rttNow != null && rttNow > 3000) html += '<div class="mon-warnline">链路很慢（' + esc(fmtRtt(rttNow)) + '）：操作可能超时</div>';
    else if (rttNow != null && rttNow > 1500) html += '<div class="mon-warnline">链路较慢（' + esc(fmtRtt(rttNow)) + '）</div>';
    /* 全页唯一一条 sparkline：链路往返 ms（最近 5 分钟，复用 Sheet 的 sparkline + 同一个 60 点采样环） */
    var curRtt = net && num(net.rttMs) != null ? net.rttMs : null;
    var samples = S.samples || [];
    if (curRtt == null) {
      for (var i = samples.length - 1; i >= 0; i--) {
        if (samples[i] && num(samples[i].r) != null) { curRtt = samples[i].r; break; }
      }
    }
    var sp = (M && typeof M.sparkline === 'function') ? M.sparkline(samples, 'r', { min: 0, now: Date.now(), label: '链路往返 ms' }) : null;
    if (sp) {
      html += '<div class="comp-spark">' + sp.svg + '</div>';
      html += '<div class="comp-note">链路往返 · 最近 5 分钟 · 当前 ' + esc(fmtRtt(curRtt)) + ' · 采样 ' + sp.count + '/60 · 纵轴 0–' + Math.round(sp.hi) + 'ms</div>';
    } else {
      html += '<div class="comp-spark-none">暂无往返采样，等待成功刷新</div>';
      html += '<div class="comp-note">链路往返 · 最近 5 分钟 · 当前 ' + esc(fmtRtt(curRtt)) + ' · 采样 0/60 · 纵轴 0–Nms</div>';
    }
    /* 链路自检：tailnet / public + 上次自检时间（相对时间用 payload.time − checked_at，避开手机时钟偏差） */
    var li = S.snap.links || {};
    html += '<div class="comp-divider"></div>';
    html += '<div class="comp-line"><span class="comp-line__k">链路自检</span><span class="comp-line__v">';
    if (!li.available) {
      html += '<span class="comp-na">链路未检测</span>';
    } else {
      html += '<span class="mon-chip mon-chip--' + (li.tailnet ? 'ok' : 'err') + '">Tailscale ' + (li.tailnet ? '正常' : '异常') + '</span>';
      html += '<span class="mon-chip mon-chip--' + (li.public ? 'ok' : 'err') + '">公网 ' + (li.public ? '正常' : '异常') + '</span>';
    }
    html += '</span></div>';
    if (li.available) {
      var at = hmsOf(li.checked_at_local) || (num(li.checked_at) != null ? clockFromTs(li.checked_at) : '');
      var rel = '';
      if (num(li.checked_at) != null && num(S.snap.time) != null) {
        var dsec = S.snap.time - li.checked_at;
        if (dsec < 0) dsec = 0;
        rel = '（' + (dsec < 60 ? Math.round(dsec) + ' 秒前' : Math.round(dsec / 60) + ' 分钟前') + '）';
      }
      html += '<div class="comp-note comp-indent">' + (at ? '上次自检 ' + esc(at) + esc(rel) : '自检时间暂缺') + '</div>';
    }
    return html;
  }

  function entryHTML() {
    var c = cfg(), online = '';
    try {
      if (typeof global.navigator !== 'undefined' && typeof global.navigator.onLine === 'boolean') online = global.navigator.onLine ? '在线' : '离线';
      else online = '未知';
    } catch (e) { /* 忽略 */ }
    var html = '<div class="comp-entries">' +
      '<div class="comp-entry"><span class="mon-chip mon-chip--neutral">主入口</span><span class="comp-entry__url">' + esc(MAIN_URL) + '</span></div>' +
      '<div class="comp-entry"><span class="mon-chip mon-chip--neutral">备用入口</span><span class="comp-entry__url">' + esc(c.backupUrl) + '</span></div>' +
      '</div>';
    html += '<p class="comp-note">自动切换由 App 原生候选顺序处理（example.com → backup.example.com）；本页只读展示，不主动探测主域。' +
      '设备网络：' + (online || '未知') + '（仅供参考）。</p>';
    return html;
  }

  function probeRowHTML(v, key) {
    var tv = vpsTargetView(v, key);
    var html = '<li class="comp-probe">' +
      '<div class="comp-probe__row"><span class="comp-pdot comp-pdot--' + tv.tone + '" aria-hidden="true"></span>' +
      '<span class="comp-probe__name">' + esc(tv.name) + '</span>' +
      '<span class="comp-probe__state comp-probe__state--' + tv.tone + '">' + esc(tv.stateWord) + '</span></div>' +
      '<div class="comp-probe__meta">延迟 ' + esc(tv.latencyText) + ' · 最近成功 ' + esc(tv.lastOkText) + '</div>';
    var bits = [];
    if (tv.failCount > 0) {
      bits.push('连续失败 ' + tv.failCount + ' 次');
      if (tv.lastFailText) bits.push('最近失败 ' + tv.lastFailText);
    }
    if (tv.errorText && (tv.failCount > 0 || tv.tone === 'err')) bits.push(tv.errorText);
    if (bits.length) html += '<div class="comp-probe__fail">' + icon('alert') + '<span>' + esc(bits.join(' · ')) + '</span></div>';
    return html + '</li>';
  }

  function vpsHTML() {
    var S = st.vps, v = S.data;
    if (!v) {
      if (S.failures > 0) {
        return '<div class="comp-empty comp-empty--err"><span class="mon-chip mon-chip--err">不可达</span><span>外部探针暂不可达</span></div>' +
          '<div class="comp-note">' + esc(S.err || '读取失败') + '（第 ' + S.failures + ' 次）· 正在重试…</div>';
      }
      return skelLines(3) + '<div class="comp-note">正在读取外部探针…</div>';
    }
    var ov = overallInfo(v.overall), ovText = overallDisplay(ov);
    var html = '';
    if (S.failures > 0) {
      html += '<div class="mon-banner comp-inlinebanner mon-banner--' + (S.level === 'err' ? 'err' : 'warn') + '">外部探针暂不可达；以下为 ' + esc(vpsTimeText(v)) + ' 的缓存值</div>';
    }
    html += '<div class="comp-probe__overall"><span class="comp-dot comp-dot--' + ov.cls + '" aria-hidden="true"></span><span class="comp-probe__overall-text">' + esc(ovText) + '</span></div>';
    if (v.summary) html += '<p class="comp-note">' + esc(v.summary) + '</p>';
    html += '<ul class="comp-probe__list">' + probeRowHTML(v, 'main') + probeRowHTML(v, 'backup') + '</ul>';
    var meta = '探针/快照更新 ' + esc(vpsTimeText(v));
    if (v.probe_interval_seconds != null) meta += ' · 每 ' + Math.round(v.probe_interval_seconds) + ' 秒探测';
    meta += ' · VPS 独立于电脑';
    html += '<p class="comp-note comp-probe__time">' + meta + '</p>';
    var hist = vpsHistoryView(v);
    if (hist.length) {
      html += '<div class="comp-history"><div class="comp-history__h">最近变化</div>';
      for (var i = 0; i < hist.length; i++) {
        var h = hist[i];
        html += '<div class="comp-history__row"><span class="comp-history__time">' + esc(h.time) + '</span><span class="comp-history__body">' +
          esc(h.label + ' ' + h.change + (h.detail ? ' · ' + h.detail : '')) + '</span></div>';
      }
      html += '</div>';
    }
    return html;
  }

  function heroHTML(pc, vp, now) {
    var hv = heroView(pc, vp);
    return '<div class="comp-hero__line"><span class="comp-dot comp-dot--' + hv.tone + ' comp-dot--hero" aria-hidden="true"></span>' +
      '<p class="comp-hero__title">' + esc(hv.title) + '</p></div>' +
      '<p class="comp-hero__sub">' + esc(heroSub(pc, vp, now)) + '</p>';
  }

  function shellHTML() {
    var c = cfg();
    return '' +
      '<div class="comp-scroll" id="compScroll">' +
        '<section class="comp-hero" aria-labelledby="compHeroHeading">' +
          '<h2 class="comp-sr" id="compHeroHeading">状态摘要</h2>' +
          '<div id="compHeroMain"></div>' +
          '<div class="comp-offline" id="compOffline" hidden>' +
            '<a class="comp-btn comp-btn--primary comp-btn--block" id="compOfflineBtn" href="' + esc(c.snapshotUrl) + '" target="_blank" rel="noopener noreferrer">打开断机快照 ↗</a>' +
            '<p class="comp-note">VPS 静态副本，不依赖电脑；电脑不可达时仍可查看</p>' +
          '</div>' +
        '</section>' +
        '<div class="mon-banner comp-banner" id="compBanner" role="status" aria-live="polite" hidden></div>' +
        '<section class="comp-card" aria-labelledby="compRealtimeHeading">' + sectionTitle('activity', '实时状态', 'compRealtimeHeading') +
          '<div class="comp-body" id="compRealtimeBody"></div></section>' +
        '<section class="comp-card" aria-labelledby="compLinkHeading">' + sectionTitle('wifi', '链路', 'compLinkHeading') +
          '<div class="comp-body" id="compLinkBody"></div></section>' +
        '<section class="comp-card" aria-labelledby="compEntryHeading">' + sectionTitle('link', '主备入口', 'compEntryHeading') +
          '<div class="comp-body" id="compEntryBody"></div></section>' +
        '<section class="comp-card" aria-labelledby="compVpsHeading">' + sectionTitle('server', 'VPS 外部探针', 'compVpsHeading') +
          '<div class="comp-body" id="compVpsBody"></div></section>' +
        '<section class="comp-card comp-snapcard" aria-labelledby="compSnapHeading">' + sectionTitle('download', '断机只读快照', 'compSnapHeading') +
          '<div class="comp-body" id="compSnapBody"><p class="comp-snap__desc">VPS 静态副本，不依赖电脑。电脑不可达时仍可查看最近一次状态。</p>' +
          '<div class="comp-snap__btns">' +
            '<a class="comp-btn comp-btn--primary" id="compSnapBtn" href="' + esc(c.snapshotUrl) + '" target="_blank" rel="noopener noreferrer">打开快照 ↗</a>' +
            '<a class="comp-btn" id="compStatusPageBtn" href="' + esc(c.statusPage) + '" target="_blank" rel="noopener noreferrer">完整状态页</a>' +
          '</div></div></section>' +
        '<footer class="comp-foot">' +
          '<div class="comp-foot__note" id="compFootNote">wb_api — · 尚无数据</div>' +
          '<div class="comp-foot__btns">' +
            '<button class="comp-btn comp-btn--primary" id="compRefresh" type="button">' + icon('refresh') + '<span id="compRefreshLbl">刷新</span></button>' +
            '<a class="comp-btn" id="compStatusLink" href="' + esc(c.statusPage) + '" target="_blank" rel="noopener noreferrer">打开完整状态页</a>' +
          '</div>' +
        '</footer>' +
      '</div>';
  }

  /* ---------- 渲染 ---------- */
  function renderData() {
    if (!st.built) return;
    try {
      if (el.realtime) el.realtime.innerHTML = realtimeHTML();
      if (el.link) el.link.innerHTML = linkHTML();
      if (el.entry) el.entry.innerHTML = entryHTML();
      if (el.vps) el.vps.innerHTML = vpsHTML();
    } catch (e) {
      try { console.error('[computer] render failed', e); } catch (e2) { /* 忽略 */ }
    }
    updateChrome();
  }

  /* 1s 轻量刷新：Hero 时间/状态、横幅（内容变化才写，避免读屏重复）、离线 CTA、页脚标签 */
  function updateChrome() {
    if (!st.built) return;
    var now = Date.now();
    if (st.pcHeld && (st.freshOk || (now - st.waitSince) > 8000)) { releaseHeld(); renderData(); return; }
    var pc = pcStateOf({ snap: st.pc.snap, failures: st.pcHeld ? 0 : st.pc.failures, fetchedAt: st.pc.fetchedAt, openedAt: st.openedAt, err: st.pcHeld ? '' : st.pc.err, retryAt: st.pc.retryAt, now: now, rttMs: (st.pc.net && num(st.pc.net.rttMs) != null) ? st.pc.net.rttMs : null });
    var vp = vpsStateOf({ data: st.vps.data, failures: st.vps.failures, fetchedAt: st.vps.fetchedAt, openedAt: st.openedAt, err: st.vps.err, retryAt: st.vps.retryAt, now: now });
    st.view = { pc: pc, vp: vp };
    if (el.heroMain) el.heroMain.innerHTML = heroHTML(pc, vp, now);
    if (el.offline) el.offline.hidden = !pc.bad;
    var bn = composeBanner(pc, vp);
    var key = bn.level + '|' + bn.text;
    if (key !== st.lastBannerKey) {
      st.lastBannerKey = key;
      if (bn.text) {
        el.banner.className = 'mon-banner comp-banner mon-banner--' + bn.level;
        el.banner.textContent = bn.text;
        el.banner.hidden = false;
      } else {
        el.banner.textContent = '';
        el.banner.hidden = true;
      }
    }
    if (el.footNote) {
      var fn = st.pc.snap ? ('wb_api ' + (st.pc.snap.version ? 'v' + st.pc.snap.version : '') + ' · 已运行 ' + fmtUptime(st.pc.snap.uptime_sec)) : 'wb_api — · 尚无数据';
      if (el.footNote.textContent !== fn) el.footNote.textContent = fn;
    }
    if (el.refreshLbl) {
      var lbl = st.refreshPending ? '刷新中…' : ((st.refreshDoneAt > 0 && (now - st.refreshDoneAt) < REFRESH_DONE_MS) ? '刚刷新' : '刷新');
      if (el.refreshLbl.textContent !== lbl) el.refreshLbl.textContent = lbl;
    }
  }

  function build() {
    if (st.built) return;
    if (!st.root) { st.root = document.getElementById('computerRoot'); if (!st.root) return; }
    st.root.innerHTML = shellHTML();
    el.heroMain = q('compHeroMain');
    el.offline = q('compOffline');
    el.banner = q('compBanner');
    el.realtime = q('compRealtimeBody');
    el.link = q('compLinkBody');
    el.entry = q('compEntryBody');
    el.vps = q('compVpsBody');
    el.footNote = q('compFootNote');
    el.refreshBtn = q('compRefresh');
    el.refreshLbl = q('compRefreshLbl');
    if (el.refreshBtn) el.refreshBtn.addEventListener('click', function (ev) { if (ev && ev.preventDefault) ev.preventDefault(); refresh(); });
    st.built = true;
  }

  function init() {
    if (st.built) return true;
    var root = document.getElementById('computerRoot');
    if (!root) return false;
    if (!st.inited) {
      st.inited = true;
      loadCache();
    }
    st.root = root;
    build();
    if (st.built) renderData();
    return st.built;
  }
  function ensureInit() { if (st.inited && st.built) return true; return init(); }

  /* ---------- 网络：超时 8s / 往返 performance.now / 开销头解析复用 netHeaders ---------- */
  function perfNow() {
    try { if (global.performance && typeof global.performance.now === 'function') return global.performance.now(); } catch (e) { /* 忽略 */ }
    return Date.now();
  }
  function errMsg(e, timeoutHit) {
    if (timeoutHit || (e && e.name === 'AbortError')) return '请求超时（8 秒）';
    var msg = (e && e.message) || '网络错误';
    if (/failed to fetch|networkerror|load failed|network request failed/i.test(msg)) msg = '网络不可达（离线或跨域被拦截）';
    return msg;
  }
  /* cb(errString|null, json, netHeadersResult)；不抛异常 */
  function fetchOnce(url, cb, holder) {
    if (typeof global.fetch !== 'function') { cb('当前环境不支持 fetch', null, null); return; }
    var ctl = null;
    try { if (typeof global.AbortController === 'function') ctl = new global.AbortController(); } catch (e) { ctl = null; }
    if (holder) holder.ctl = ctl;
    var timeoutHit = false;
    var tmr = setTimeout(function () { timeoutHit = true; if (ctl) { try { ctl.abort(); } catch (e) { /* 忽略 */ } } }, TIMEOUT_MS);
    var t0 = perfNow();
    var init = { method: 'GET', cache: 'no-store', credentials: 'omit', mode: 'cors', headers: { 'Accept': 'application/json' } };
    if (ctl) init.signal = ctl.signal;
    var p;
    try { p = global.fetch(url, init); } catch (e) { p = Promise.reject(e); }
    Promise.resolve(p).then(function (r) {
      if (!r || !r.ok) throw new Error('HTTP ' + (r ? r.status : '?'));
      var rtt = perfNow() - t0;
      var M = mon();
      var nh = (M && M.netHeaders) ? M.netHeaders(r.headers, rtt) : { rttMs: num(rtt), originMs: null, originSrc: '', cacheStatus: '' };
      return Promise.resolve(r.json()).then(function (j) { return { j: j, net: nh }; });
    }).then(function (res) {
      clearTimeout(tmr);
      if (holder && holder.ctl === ctl) holder.ctl = null;
      if (!res || !res.j || typeof res.j !== 'object' || Array.isArray(res.j)) { cb('返回格式异常', null, null); return; }
      cb(null, res.j, res.net);
    }).catch(function (e) {
      clearTimeout(tmr);
      if (holder && holder.ctl === ctl) holder.ctl = null;
      cb(errMsg(e, timeoutHit), null, null);
    });
  }

  function schedulePc() {
    if (st.pc.timer) { clearTimeout(st.pc.timer); st.pc.timer = 0; }
    if (!st.started || document.hidden) return;
    var delay = st.pc.failures > 0 ? BACKOFF[Math.min(st.pc.failures - 1, BACKOFF.length - 1)] : POLL_MS;
    st.pc.retryAt = Date.now() + delay;
    st.pc.timer = setTimeout(function () { st.pc.timer = 0; pollPc(); }, delay);
    updateChrome();
  }
  function scheduleVps() {
    if (st.vps.timer) { clearTimeout(st.vps.timer); st.vps.timer = 0; }
    if (!st.started || document.hidden) return;
    var delay = st.vps.failures > 0 ? BACKOFF[Math.min(st.vps.failures - 1, BACKOFF.length - 1)] : POLL_MS;
    st.vps.retryAt = Date.now() + delay;
    st.vps.timer = setTimeout(function () { st.vps.timer = 0; pollVps(); }, delay);
    updateChrome();
  }

  function onPcOk(j, net) {
    var M = mon();
    if (!M) return;
    var now = Date.now();
    var snap = M.normalize(j);
    st.pc.snap = snap;
    st.pc.fetchedAt = now;
    st.freshOk = true;
    st.pcHeld = null;
    st.pc.failures = 0;
    st.pc.err = '';
    st.pc.retryAt = 0;
    st.pc.net = net || null;
    st.pc.samples = M.appendSample(st.pc.samples, now, snap.gpu && snap.gpu.util_pct, net && net.rttMs);
    saveCache();
    renderData();
    schedulePc();
    maybeFinishRefresh();
  }
  function onPcFail(msg) {
    st.pc.failures = Math.min(999, st.pc.failures + 1);
    st.pc.err = msg || '读取失败';
    st.pc.retryAt = 0;
    renderData();
    schedulePc();
    maybeFinishRefresh();
  }
  function onVpsOk(j) {
    var now = Date.now();
    st.vps.data = vpsNormalize(j);
    st.vps.fetchedAt = now;
    st.vps.failures = 0;
    st.vps.err = '';
    st.vps.retryAt = 0;
    saveCache();
    renderData();
    scheduleVps();
    maybeFinishRefresh();
  }
  function onVpsFail(msg) {
    st.vps.failures = Math.min(999, st.vps.failures + 1);
    st.vps.err = msg || '读取失败';
    st.vps.retryAt = 0;
    renderData();
    scheduleVps();
    maybeFinishRefresh();
  }

  /* oneShot=true 时即使页面未启动也拉一次（手动刷新/首次），但不排下一次轮询 */
  function pollPc(oneShot) {
    var S = st.pc;
    if (S.inFlight) return;
    if (!st.started && !oneShot) return;
    if (!oneShot && document.hidden) return;
    S.inFlight = true;
    if (!st.openedAt) st.openedAt = Date.now();
    var my = ++S.seq;
    var url = cfg().statusUrl;
    if (!mon()) { S.inFlight = false; onPcFail('状态解析模块未加载'); return; }
    fetchOnce(url, function (err, j, net) {
      if (my !== S.seq) return;
      S.inFlight = false;
      S.ctl = null;
      if (err) onPcFail(err);
      else onPcOk(j, net);
    }, S);
  }
  function pollVps(oneShot) {
    var S = st.vps;
    if (S.inFlight) return;
    if (!st.started && !oneShot) return;
    if (!oneShot && document.hidden) return;
    S.inFlight = true;
    if (!st.openedAt) st.openedAt = Date.now();
    var my = ++S.seq;
    var url = cfg().vpsStatusUrl;
    fetchOnce(url, function (err, j) {
      if (my !== S.seq) return;
      S.inFlight = false;
      S.ctl = null;
      if (err) onVpsFail(err);
      else onVpsOk(j);
    }, S);
  }

  function maybeFinishRefresh() {
    if (!st.refreshPending) return;
    if (st.pc.inFlight || st.vps.inFlight) return;
    st.refreshPending = false;
    st.refreshDoneAt = Date.now();
    if (st.refreshDoneTimer) clearTimeout(st.refreshDoneTimer);
    st.refreshDoneTimer = setTimeout(function () {
      st.refreshDoneTimer = 0;
      st.refreshDoneAt = 0;
      updateChrome();
    }, REFRESH_DONE_MS + 120);
    updateChrome();
  }

  /* 手动刷新：同时拉两张 JSON；都结束后按钮显示「刚刷新」 */
  function refresh() {
    if (!ensureInit()) return;
    if (st.refreshDoneTimer) { clearTimeout(st.refreshDoneTimer); st.refreshDoneTimer = 0; }
    st.refreshDoneAt = 0;
    st.refreshPending = true;
    if (st.pc.timer) { clearTimeout(st.pc.timer); st.pc.timer = 0; }
    if (st.vps.timer) { clearTimeout(st.vps.timer); st.vps.timer = 0; }
    st.pc.retryAt = 0;
    st.vps.retryAt = 0;
    updateChrome();
    pollPc(true);
    pollVps(true);
    maybeFinishRefresh();
  }

  function startUi() {
    if (st.uiTimer) clearInterval(st.uiTimer);
    st.uiTimer = setInterval(function () { if (st.started && !document.hidden) updateChrome(); }, 1000);
  }
  function kick() {
    if (st.pc.timer) { clearTimeout(st.pc.timer); st.pc.timer = 0; }
    if (st.vps.timer) { clearTimeout(st.vps.timer); st.vps.timer = 0; }
    st.pc.retryAt = 0;
    st.vps.retryAt = 0;
    updateChrome();
    pollPc();
    pollVps();
  }
  function start() {
    if (!st.built) return;
    if (st.started) return;
    if (document.hidden) return;
    st.started = true;
    if (!st.openedAt) st.openedAt = Date.now();
    startUi();
    kick();
  }
  function pauseSource(S) {
    S.seq++;
    if (S.ctl) { try { S.ctl.abort(); } catch (e) { /* 忽略 */ } }
    S.ctl = null;
    S.inFlight = false;
    if (S.timer) { clearTimeout(S.timer); S.timer = 0; }
    S.retryAt = 0;
  }
  function pause() {
    st.started = false;
    pauseSource(st.pc);
    pauseSource(st.vps);
    if (st.uiTimer) { clearInterval(st.uiTimer); st.uiTimer = 0; }
    if (st.refreshPending) { st.refreshPending = false; st.refreshDoneAt = 0; }
    if (st.refreshDoneTimer) { clearTimeout(st.refreshDoneTimer); st.refreshDoneTimer = 0; }
  }

  function onShow() {
    if (!ensureInit()) { st.shown = true; return; }
    st.shown = true;
    if (st.started) { kick(); return; }   /* 兜底：shell 与显隐监听重复触发时也保证立即拉一次（inFlight 时不重复） */
    start();
  }
  function onHide() {
    st.shown = false;
    pause();
  }
  function onVisibility() {
    if (!st.shown) return;
    if (document.hidden) pause();
    else if (!st.started) start();
  }
  /* 兜底：shell 切换视图时改变 #computerView 的 hidden/class；即使没调用 onShow/onHide 也能启停（幂等） */
  function onViewMutation() {
    var v = document.getElementById('computerView');
    if (!v) return;
    if (!v.hidden) {
      if (!st.built) init();
      st.shown = true;
      if (!st.started) start();
    } else {
      st.shown = false;
      pause();
    }
  }
  function bindGlobal() {
    if (!st.boundVis) {
      document.addEventListener('visibilitychange', onVisibility);
      st.boundVis = true;
    }
    if (!st.boundNet) {
      st.boundNet = true;
      try {
        global.addEventListener('online', function () { if (st.built && st.shown) renderData(); });
        global.addEventListener('offline', function () { if (st.built && st.shown) renderData(); });
      } catch (eN) { /* 忽略：只是文案不即时，不影响轮询 */ }
    }
    if (!st.boundObs) {
      var v = document.getElementById('computerView');
      if (v && typeof MutationObserver === 'function') {
        try {
          st.obs = new MutationObserver(onViewMutation);
          st.obs.observe(v, { attributes: true, attributeFilter: ['hidden', 'class', 'style'] });
          st.boundObs = true;
        } catch (e) { /* 忽略：只能靠 onShow/onHide */ }
      }
    }
  }

  global.WBComputer = {
    init: init, onShow: onShow, onHide: onHide, refresh: refresh,
    _internals: INTERNALS, _st: st
  };

  /* 自动 init + 绑定（幂等）；shell 的 setView 仍会调用 onShow/onHide */
  function boot() { bindGlobal(); init(); }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})(window);
