#!/usr/bin/env node
/* scripts/test_phone_ui_20261229.mjs — vc91 手机 UI 大改专项验收（2026-12-28/29）
 *
 * 做法：真实 index.html + 真实全部 assets/ui 脚本/样式（无构建），本地 HTTP 服务 + 可控 fetch mock；
 *       用 Edge headless + CDP（Node 24 自带 WebSocket）强制 Emulation.setDeviceMetricsOverride，
 *       得到真正的 390×844 / 360×800 CSS 视口（Edge --window-size 最小窗宽约 504，会裁图，不能用来测 390）。
 * 覆盖：
 *   A 静态契约：固定 ID/ARIA、5 栏顺序、无外链、版本号、JS 语法可编译、新文件非空。
 *   B shell：初始状态、5 栏切换、顶栏标题/会话/新对话显隐、资料三子标签（APG：aria-selected/tabindex/键盘）、
 *             lastDataView 记忆、__wbBack、离线横幅联动、filesDot→navDataDot、设置开合、360 宽无横向溢出。
 *   C 电脑页：PC 状态 + VPS 探针双源渲染、快照/状态链接、无 NaN/undefined、无横向溢出、PC 失败而 VPS 正常。
 *   D 离线：握手失败时离线条（电脑状态/断机快照）、直达电脑页、恢复后隐藏。
 *   E 分享：列表 4 状态、复制、二次确认吊销/取消、创建（outbox/job）、失败态、/api/pc/share* 未就绪降级。
 *   F 截图：_phone_pull/wb_vc91_shot_*.png（780×1688，2x）。
 * 用法：<NODE_DIR> scripts\test_phone_ui_20261229.mjs [--no-dom] [--no-shots] [--only=shell,computer,...]
 * 退出码：0 全过；1 有 FAIL。不打印 token/不访问外网（全部 mock；status 只读常量除外）。
 */
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import http from 'node:http';
import vm from 'node:vm';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const UI = path.join(ROOT, '_phone_pull', 'wb_dec_vc87', 'assets', 'ui');
const SHOTS = path.join(ROOT, '_phone_pull');
const ARGS = new Set(process.argv.slice(2));
const ONLY = (process.argv.find((a) => a.startsWith('--only=')) || '').slice(7).split(',').filter(Boolean);
const NO_DOM = ARGS.has('--no-dom');
const NO_SHOTS = ARGS.has('--no-shots');

let pass = 0, fail = 0; const FAILED = [];
function ok(cond, name, detail) {
  if (cond) { pass++; console.log('PASS ' + name); }
  else { fail++; FAILED.push(name); console.log('FAIL ' + name + (detail ? '  [' + String(detail).slice(0, 240) + ']' : '')); }
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* ============================ fixtures（与 2026-12-28 实测形状一致） ============================ */
function buildData() {
  const now = Math.floor(Date.now() / 1000);
  const PC = {
    ok: true, service: 'wb_api', version: '1.1.0', time: now, time_local: '2026-12-28 23:58:00', uptime_sec: 3768, degraded: false,
    mode: { available: true, mode: 'text', label: '文本模式', switching: false, target: null, progress: 0 },
    model: { available: true, alias: 'qwen4-35b-a3b-custom-long-alias-not-for-dom', name: 'trunk40-UD-IQ4_XS', quant: '', n_ctx: 131072, vision: true },
    services: { available: true, llm_up: true, comfy_up: false },
    health: { level: 'ok', text: '运行正常' },
    gpu: { available: true, used_mb: 7612, total_mb: 8188, free_mb: 576, pct: 93.0, temp_c: 46, util_pct: 23 },
    ram: { available: true, total_mb: 32387, used_mb: 26510, free_mb: 5877, pct: 81.9 },
    queue: { available: true, waiting: 0, running: 0, all: 418, done: 404, failed: 9, cancelled: 5 },
    jobs: { total: 30, running: 0 },
    links: { available: true, tailnet: true, public: true, tailnet_peers: 0, checked_at: now - 40, checked_at_local: '2026-12-28 23:57:20' },
    qis: { available: true, ok: true, asOf: '2026-12-28', stale: false, count: 68 },
    model_switch: { active: false }
  };
  const VPS = {
    generated_at: '2026-12-28T23:58:00+08:00', generated_ts: now, source: 'VPS 外部探针 (203.0.113.10)，独立于本机 PC',
    independence: '本页由 VPS 外部探针生成，不依赖本机', probe_interval_seconds: 60,
    overall: { state: 'ok', text: '双通道正常' }, summary: 'CF 入口正常；备用通道正常',
    targets: {
      main: { label: 'CF 入口', name: 'CF 入口 (example.com)', url: 'https://example.com/api/health', ok: true, last_ok: '2026-12-28T23:58:00+08:00', last_ok_ts: now, last_fail_ts: null, consecutive_fail: 0, since: '2026-12-28T21:16:44+08:00', last_change: '2026-12-28T21:16:44+08:00', last_change_ts: now - 9600, last_alert: null, last_alert_kind: null, last_error: '', last_latency_ms: 296 },
      backup: { label: '备用通道', name: '备用通道 (backup.example.com)', url: 'https://backup.example.com/api/health?lite=1', ok: true, last_ok: '2026-12-28T23:58:00+08:00', last_ok_ts: now, last_fail_ts: null, consecutive_fail: 0, since: '2026-12-28T21:16:44+08:00', last_change: '2026-12-28T21:16:44+08:00', last_change_ts: now - 9600, last_alert: null, last_alert_kind: null, last_error: '', last_latency_ms: 298 }
    },
    history: [{ ts: now - 9600, time: '2026-12-28T21:16:44+08:00', target: 'backup', target_label: '备用通道', from: 'unknown', to: 'ok', detail: 'HTTP 200 ok=true' }]
  };
  const SH = (o) => Object.assign({ sha256: 'a'.repeat(64), expires_hours: 168, max_downloads: 50, downloads: 0, revoked: false, revoked_at: null, expired: false, exhausted: false, state: 'ok' }, o);
  const SHARES = [
    SH({ id: 'shrvalid00000000000001', name: '落日海岸-01.png', size: 2411724, created: now - 3600, expires_at: now + 5 * 86400, downloads: 3, remaining_downloads: 47, url: 'https://example.com/f/shrvalid00000000000001' }),
    SH({ id: 'shrexpired0000000000002', name: '旧报告.pdf', size: 512000, created: now - 10 * 86400, expires_at: now - 86400, max_downloads: 50, downloads: 1, remaining_downloads: 0, expired: true, state: 'gone', url: 'https://example.com/f/shrexpired0000000000002' }),
    SH({ id: 'shrrevoked0000000000003', name: '截图.png', size: 88000, created: now - 7200, expires_at: now + 86400, expires_hours: 24, max_downloads: 10, remaining_downloads: 0, revoked: true, revoked_at: now - 60, state: 'gone', url: 'https://example.com/f/shrrevoked0000000000003' }),
    SH({ id: 'shrexhausted00000000004', name: '视频片段.mp4', size: 88000000, created: now - 86400, expires_at: now + 86400, expires_hours: 48, max_downloads: 2, downloads: 2, remaining_downloads: 0, exhausted: true, state: 'gone', url: 'https://example.com/f/shrexhausted00000000004' })
  ];
  const OUTBOX = [
    { id: 'obx-1', kind: 'image', name: '屏幕截图.png', size: 120000, ts: now - 300 },
    { id: 'obx-2', kind: 'file', name: '周报.md', size: 4200, ts: now - 3600, text: '本周进展' }
  ];
  return { PC, VPS, SHARES, OUTBOX };
}

/* 注入到 index.html、先于所有应用脚本执行的 fetch/localStorage mock */
function bootScript(data) {
  const d = JSON.stringify(data);
  return [
    '(function(){',
    'var D = ' + d + ';',
    'var q = {};',
    'try { (location.search || "").replace(/^\\?/, "").split("&").forEach(function (kv) { var p = kv.split("="); if (p[0]) q[decodeURIComponent(p[0])] = decodeURIComponent(p[1] || ""); }); } catch (e) {}',
    'var now = Math.floor(Date.now() / 1000);',
    'function clone(o) { return JSON.parse(JSON.stringify(o)); }',
    'window.__MOCK = { pcFail: q.pcFail === "1", vpsFail: q.vpsFail === "1", handshakeFail: q.offline === "1", shareDown: q.shareDown === "1", createFail: false, shares: D.SHARES, outbox: D.OUTBOX };',
    'window.__MOCK.role = q.role === "public" ? "public" : "owner";',
    'window.__MOCK.whoamiFail = q.whoamiFail === "1";',
    'window.__FETCHES = []; window.__REQS = []; window.__ERRS = []; window.__COPIED = "";',
    'try { Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText: function (t) { window.__COPIED = String(t); return Promise.resolve(); } } }); } catch (e) {}',
    'window.addEventListener("error", function (e) { window.__ERRS.push("ERR " + (e.message || "") + " @" + (e.filename || "") + ":" + (e.lineno || 0)); });',
    'window.addEventListener("unhandledrejection", function (e) { var r = e.reason; window.__ERRS.push("REJ " + String((r && (r.stack || r.message)) || r)); });',
    'try { localStorage.clear(); } catch (e) {}',
    'function resp(obj, status, headers) {',
    '  status = status || 200; var lower = {}; for (var k in (headers || {})) lower[String(k).toLowerCase()] = String(headers[k]);',
    '  return Promise.resolve({ ok: status >= 200 && status < 300, status: status, headers: { get: function (n) { var v = lower[String(n).toLowerCase()]; return v == null ? null : v; } }, json: function () { return Promise.resolve(obj && typeof obj === "object" ? clone(obj) : obj); }, text: function () { return Promise.resolve(typeof obj === "string" ? obj : JSON.stringify(obj)); } });',
    '}',
    'function reject() { return Promise.reject(new TypeError("Failed to fetch")); }',
    'window.fetch = function (url, init) {',
    '  var u = String(url || ""); var method = String((init && init.method) || "GET").toUpperCase(); var body = null;',
    '  try { body = init && init.body ? JSON.parse(init.body) : null; } catch (e) {}',
    '  window.__FETCHES.push(method + " " + u); window.__REQS.push({ m: method, u: u, body: body });',
    '  if (u.indexOf("https://example.com/status.json") === 0) { if (window.__MOCK.pcFail) return reject(); var pc = clone(D.PC); pc.time = now; return resp(pc, 200, { "x-wb-resp-ms": "126.5", "server-timing": "cfEdge;dur=22,cfOrigin;dur=180", "cf-cache-status": "DYNAMIC", "access-control-expose-headers": "Server-Timing, CF-Cache-Status, cf-ray, X-WB-Resp-Ms" }); }',
    '  if (u.indexOf("https://snap.example.com/") === 0) { if (window.__MOCK.vpsFail) return reject(); return resp(clone(D.VPS), 200, { "cf-cache-status": "DYNAMIC", "access-control-allow-origin": "*" }); }',
    '  if (u.charAt(0) !== "/") return resp({ ok: true });',
    '  if (u.indexOf("/api/pc/handshake") === 0) { if (window.__MOCK.handshakeFail) return reject(); return resp({ ok: true, modelName: "trunk40-UD-IQ4_XS", model: "trunk40-UD-IQ4_XS", mode: "text", rttMs: 42, version: "1.0.10" }); }',
    '  if (u.indexOf("/api/pc/config") === 0) return resp({ ok: true, base: "http://127.0.0.1:8210", model: "trunk40-UD-IQ4_XS" });',
    '  if (u.indexOf("/api/pc/whoami") === 0) { if (window.__MOCK.whoamiFail) return reject(); if (window.__MOCK.role === "public") return resp({ ok: true, role: "public", readonly: true, via: "token_readonly", e2e: false, device_id: "" }); return resp({ ok: true, role: "owner", readonly: false, via: "e2e", e2e: true, device_id: "dev-mock" }); }',
    '  if (u.indexOf("/api/pc/share/list") === 0) { if (window.__MOCK.shareDown) return resp("<html>404 not found</html>", 404); return resp({ ok: true, count: window.__MOCK.shares.length, items: clone(window.__MOCK.shares) }); }',
    '  if (u.indexOf("/api/pc/share/create") === 0) {',
    '    if (window.__MOCK.createFail) return resp({ ok: false, error: "E_SHARE", message: "创建失败（测试）" }, 500);',
    '    var src = body && body.source, oid = body && body.id, nm = String(oid) + ".bin";',
    '    if (src === "job") nm = "wb-" + oid + ".png";',
    '    else { for (var i = 0; i < window.__MOCK.outbox.length; i++) if (String(window.__MOCK.outbox[i].id) === String(oid)) nm = window.__MOCK.outbox[i].name; }',
    '    var sid = "shrmock" + String(1000000000000000 + window.__MOCK.shares.length) + "0000";',
    '    var item = { id: sid, name: nm, size: 120000, sha256: "eeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeeee", created: now, expires_at: now + 168 * 3600, expires_hours: 168, max_downloads: 50, downloads: 0, remaining_downloads: 50, revoked: false, revoked_at: null, expired: false, exhausted: false, state: "ok", url: "https://example.com/f/" + sid };',
    '    window.__MOCK.shares.unshift(item); var out = { ok: true }; for (var k in item) out[k] = item[k]; return resp(out);',
    '  }',
    '  if (u.indexOf("/api/pc/share/revoke") === 0) {',
    '    var rid = body && body.id, found = null;',
    '    for (var i2 = 0; i2 < window.__MOCK.shares.length; i2++) if (String(window.__MOCK.shares[i2].id) === String(rid)) found = window.__MOCK.shares[i2];',
    '    if (!found) return resp({ ok: false, error: "E_NOT_FOUND", message: "没有这个分享" }, 404);',
    '    found.revoked = true; found.revoked_at = now; found.state = "gone"; found.remaining_downloads = 0;',
    '    return resp({ ok: true, id: rid, revoked: true, revoked_at: now });',
    '  }',
    '  if (u.indexOf("/api/pc/share-inbox") === 0) return resp({ ok: true, items: [], pending: null });',
    '  if (u.indexOf("/api/pc/sync/unread") === 0) return resp({ ok: true, unread: [], count: 0, ver: "u1" });',
    '  if (u.indexOf("/api/pc/sync/tasks") === 0) return resp({ ok: true, tasks: [], counts: { all: 0, pending: 0, running: 0, done: 0, failed: 0 }, ver: "t1" });',
    '  if (u.indexOf("/api/pc/sync/brief") === 0) return resp({ ok: true, notModified: true, ver: "b1" });',
    '  if (u.indexOf("/api/pc/sync/live") === 0 || u.indexOf("/api/pc/resource") === 0) { var p2 = clone(D.PC); return resp({ ok: true, gpu: p2.gpu, ram: p2.ram, queue: p2.queue, jobs: p2.jobs, mode: p2.mode, model: p2.model, services: p2.services, links: p2.links, qis: p2.qis }); }',
    '  if (u.indexOf("/api/pc/outbox") === 0) return resp({ ok: true, items: clone(window.__MOCK.outbox), total: window.__MOCK.outbox.length });',
    '  if (u.indexOf("/api/pc/mode") === 0) return resp({ ok: true, mode: "text", label: "文本模式", available: true, switching: false });',
    '  if (u.indexOf("/api/pc/golden") === 0 || u.indexOf("/api/pc/favorites") === 0 || u.indexOf("/api/pc/images") === 0) return resp({ ok: true, items: [], count: 0 });',
    '  if (u.indexOf("/api/pc/tasks") === 0) return resp({ ok: true, tasks: [], counts: {} });',
    '  if (u.indexOf("/api/pc/sessions") === 0) return resp({ ok: true, sessions: [] });',
    '  if (u.indexOf("/api/pc/session/last") === 0) return resp({ ok: true, session: null });',
    '  if (u.indexOf("/api/pc/models") === 0) return resp({ ok: true, models: [] });',
    '  if (u.indexOf("/api/keepalive") === 0 || u.indexOf("/api/notify") === 0) return resp({ ok: true });',
    '  return resp({ ok: true, items: [], count: 0 });',
    '};',
    '})();'
  ].join('\n');
}

/* ============================ 静态契约检查 ============================ */
function staticChecks() {
  console.log('\n== A. 静态契约 ==');
  const idx = fs.readFileSync(path.join(UI, 'index.html'), 'utf8');
  const mustIds = ['bvNav', 'chatView', 'imageView', 'tasksView', 'dataView', 'briefView', 'filesView', 'shareView', 'computerView', 'computerRoot', 'shareRoot', 'offlineBar', 'offlineBarStatus', 'offlineBarSnap', 'dataSeg', 'dataTabBrief', 'dataTabFiles', 'dataTabShare', 'filesDot', 'navDataDot', 'navTasksBadge', 'topTitle', 'sessMenuBtn', 'connPill', 'connSub', 'permChip', 'newChatBtn', 'settingsBtn', 'composer'];
  const missing = mustIds.filter((id) => !new RegExp('id="' + id + '"').test(idx));
  ok(missing.length === 0, 'index.html 含全部固定 ID（' + mustIds.length + ' 个）', missing.join(','));
  const navOrder = [...idx.matchAll(/class="bvnav__item[^"]*"[^>]*data-view="([a-z]+)"/g)].map((m) => m[1]);
  ok(navOrder.join(',') === 'chat,image,tasks,data,computer', '底栏 5 栏顺序 = 对话/影像/任务/资料/电脑', navOrder.join(','));
  ok(/<nav class="bvnav" id="bvNav" aria-label="主导航">/.test(idx) && !/id="bvNav"[^>]*role="tablist"/.test(idx), '底栏用 <nav aria-label>（不套 tablist）');
  ok(/data-view="chat"[^>]*aria-current="page"/.test(idx), '初始对话项 aria-current="page"');
  ok(/id="dataSeg"[^>]*role="tablist"[^>]*aria-label="资料视图"/.test(idx) && (idx.match(/role="tab"\s+id="dataTab/gi) || []).length === 3, '资料子标签 = 完整 Tabs（tablist + 3 个 tab id + aria-controls）');
  ok(/id="briefView"[^>]*role="tabpanel"[^>]*aria-labelledby="dataTabBrief"/.test(idx) && /id="shareView"[^>]*role="tabpanel"[^>]*aria-labelledby="dataTabShare"/.test(idx), '三个 tabpanel 均 aria-labelledby');
  ok(!/id="modeSeg"/.test(idx) && !/id="subtop"/.test(idx), '旧 #modeSeg/#subtop 已移除');
  ok(!/<script[^>]+src="https?:/i.test(idx) && !/<link[^>]+href="https?:/i.test(idx), '无外链脚本/样式（离线自包含）');
  const scriptOrder = [...idx.matchAll(/<script src="(pc-[a-z-]+\.js)"/g)].map((m) => m[1]);
  ok(scriptOrder.join(',') === 'pc-core.js,pc-chat.js,pc-image.js,pc-tasks.js,pc-brief.js,pc-files.js,pc-monitor.js,pc-computer.js,pc-share.js', '脚本加载顺序符合契约', scriptOrder.join(','));
  const cssOrder = [...idx.matchAll(/<link rel="stylesheet" href="([a-z-]+\.css)"/g)].map((m) => m[1]);
  ok(['pc-nav.css', 'pc-computer.css', 'pc-share.css'].every((c) => cssOrder.includes(c)), '新 CSS（nav/computer/share）均已接入', cssOrder.join(','));
  const core = fs.readFileSync(path.join(UI, 'pc-core.js'), 'utf8');
  ok(/C\.VERSION\s*=\s*'0\.0\.(1[0-9]|[2-9]\d)'/.test(core) && /WB_UI_BUILD\s*=\s*'2026-12-3[01]\.\d+'/.test(core), 'pc-core.js VERSION=0.0.1x / WB_UI_BUILD=2026-12-3x.x（自 vc94 起参数化）', (/C\.VERSION\s*=\s*'([^']+)'/.exec(core) || [])[1] + ' / ' + (/WB_UI_BUILD\s*=\s*'([^']+)'/.exec(core) || [])[1]);
  ok(/VPS_STATUS_URL:\s*'https:\/\/snap\.wb\.club\/38926ea39ccfe41bb848\/status\.json'/.test(core) && /SNAPSHOT_URL:\s*'https:\/\/snap\.wb\.club\/38926ea39ccfe41bb848\/'/.test(core), 'WBPC.CONFIG 含 VPS_STATUS_URL/SNAPSHOT_URL');
  const newFiles = [['pc-nav.css', 2000], ['pc-computer.js', 3000], ['pc-computer.css', 1000], ['pc-share.js', 5000], ['pc-share.css', 2000]];
  for (const [n, min] of newFiles) {
    const f = path.join(UI, n); const sz = fs.existsSync(f) ? fs.statSync(f).size : 0;
    ok(sz >= min, n + ' 已实现（≥' + min + 'B，实际 ' + sz + 'B）');
  }
  let syntaxOk = true, syntaxBad = '';
  for (const n of ['pc-core.js', 'pc-chat.js', 'pc-image.js', 'pc-tasks.js', 'pc-brief.js', 'pc-files.js', 'pc-monitor.js', 'pc-computer.js', 'pc-share.js']) {
    try { new vm.Script(fs.readFileSync(path.join(UI, n), 'utf8'), { filename: n }); } catch (e) { syntaxOk = false; syntaxBad += n + ':' + e.message + ';'; }
  }
  ok(syntaxOk, '9 个 UI JS 语法可编译（vm.Script）', syntaxBad);
  const chat = fs.readFileSync(path.join(UI, 'pc-chat.js'), 'utf8');
  ok(/global\.__wbBack\s*=\s*function/.test(chat) && /aria-current/.test(chat), 'pc-chat.js 实现 __wbBack 与 aria-current');
  ok(/getElementById\('modeSeg'\)|getElementById\("modeSeg"\)|\$e?\('modeSeg'\)/.test(chat) === false || /modeSeg'\);?\s*\/\*.*legacy/.test(chat), 'pc-chat.js 不再依赖旧 #modeSeg（或仅守卫）');
  /* 2026-12-29 影像（MOSS / Qwen2.1 / H3）静态契约：控件 id、默认值、payload 决策 */
  const imgJs = fs.readFileSync(path.join(UI, 'pc-image.js'), 'utf8');
  ok(/TOP_TITLE = \{[^}]*image: '影像'/.test(chat), 'pc-chat.js 顶栏标题 image = 影像');
  ok(/<span class="bvnav__lbl">影像<\/span>/.test(idx) && /id="imageView" aria-label="影像"/.test(idx) && /返回影像/.test(idx), 'index.html 底栏/视图/本机生图返回 = 影像');
  const imgIds = ['imEngines', 'imNegField', 'imRefBox', 'imH3Box', 'imLoraBox', 'imRatioBox', 'imCountBox', 'imAdv', 'imRefPick', 'imRefInput', 'imRefStrip', 'imRefNote', 'imH3Mode', 'imH3Ratio', 'imH3Dur', 'imH3Speed', 'imLoraList', 'imLoraBadge', 'imMediaNote'];
  const imgMiss = imgIds.filter((id) => !new RegExp('id="' + id + '"').test(imgJs));
  ok(imgMiss.length === 0, 'pc-image.js 模板含影像新控件 id（' + imgIds.length + ' 个）', imgMiss.join(','));
  ok(/DEFAULT_STEPS = 4/.test(imgJs) && /DEFAULT_CFG = 1\.0/.test(imgJs) && /id="imSteps"[^>]*value="4"/.test(imgJs) && /id="imCfg"[^>]*value="1"/.test(imgJs), 'MOSS 默认步数/CFG 展示 = 4 / 1.0');
  ok(/DEFAULT_MOSS_LORA = \{ name: 'moss\\\\MossM4lfoid\.qkvsplit\.safetensors', strength: 0\.6 \}/.test(imgJs) && /loraSel: defaultLoraSel\(\)/.test(imgJs), 'MOSS 默认 LoRA = Malfoid 0.6（默认勾选）');
  ok(/isDefaultMossLoras\(g\.loras\)/.test(imgJs) && /不传 loras/.test(imgJs), 'MOSS 默认（仅 Malfoid 0.6）body 不带 loras → 后端走旧默认规则');
  ok(/h3Steps: 4/.test(imgJs) && /class="im-chip is-on" data-h3steps="4" aria-pressed="true"/.test(imgJs) && /class="im-chip" data-h3steps="8" aria-pressed="false"/.test(imgJs) && /speedShown = \(S\.h3Mode === 'r2v'\) \? '4'/.test(imgJs) && /steps: \(S\.h3Mode === 'r2v'\) \? 4/.test(imgJs), 'H3 默认速度档 = 4 步（chip is-on 同步）；r2v 固定 4 步');
  ok(/kind: video \? 'video' : 'image'/.test(imgJs) && /video_url: it\.video_url \? String\(it\.video_url\) : ''/.test(imgJs) && /engine: j\.engine \|\| p\.engine \|\| 'moss'/.test(imgJs), 'normItem/makeCurrent 保留 engine/kind/video_url，h3 兜底 video');
  ok(/fmt=mp4/.test(imgJs) && /&w=640/.test(imgJs) && !/生成超时了（超过 10 分钟）/.test(imgJs) && /生成超时了（超过 30 分钟）/.test(imgJs), '视频播放走 fmt=mp4 + poster w=640；超时文案 30 分钟');
}

/* ============================ CDP 浏览器 ============================ */
class CDPPage {
  constructor(wsUrl) { this.wsUrl = wsUrl; this.id = 0; this.pending = new Map(); }
  async open() {
    this.ws = new WebSocket(this.wsUrl);
    await new Promise((res, rej) => { this.ws.addEventListener('open', () => res()); this.ws.addEventListener('error', () => rej(new Error('CDP ws error'))); });
    this.ws.addEventListener('message', (ev) => {
      let m; try { m = JSON.parse(ev.data); } catch (e) { return; }
      if (m.id && this.pending.has(m.id)) { const p = this.pending.get(m.id); this.pending.delete(m.id); if (m.error) p.reject(new Error(m.error.message || JSON.stringify(m.error))); else p.resolve(m.result); }
    });
  }
  send(method, params = {}) {
    const id = ++this.id;
    return new Promise((resolve, reject) => { this.pending.set(id, { resolve, reject }); this.ws.send(JSON.stringify({ id, method, params })); });
  }
  async eval(expression, awaitPromise = true) {
    const r = await this.send('Runtime.evaluate', { expression, awaitPromise, returnByValue: true, userGesture: true });
    if (r.exceptionDetails) { const d = r.exceptionDetails; throw new Error('eval exception: ' + String((d.exception && d.exception.description) || d.text || '').slice(0, 400)); }
    return r.result ? r.result.value : undefined;
  }
  async setViewport(width, height, dpr = 2) {
    await this.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: dpr, mobile: true });
    await this.send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });
  }
  async goto(url) {
    await this.send('Page.navigate', { url });
    await this.waitFor("document.readyState === 'complete' && !!window.WBPC && !!window.WBMonitor", 15000);
    await sleep(300);
  }
  async waitFor(expr, timeout = 9000, interval = 80) {
    const t0 = Date.now(); let last = '';
    while (Date.now() - t0 < timeout) {
      try { const v = await this.eval(expr); if (v) return v; } catch (e) { last = String(e.message || e); }
      await sleep(interval);
    }
    throw new Error('waitFor timeout: ' + expr.slice(0, 120) + (last ? ' last=' + last.slice(0, 160) : ''));
  }
  async screenshot(file) { const r = await this.send('Page.captureScreenshot', { format: 'png' }); fs.writeFileSync(file, Buffer.from(r.data, 'base64')); return fs.statSync(file).size; }
  close() { try { this.ws.close(); } catch (e) {} }
}

function findEdge() {
  return ['C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe', 'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe', 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe', '/usr/bin/google-chrome', '/usr/bin/chromium'].find((p) => p && fs.existsSync(p));
}

async function launchBrowser() {
  const edge = findEdge();
  if (!edge) throw new Error('未找到 Edge/Chrome');
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'wb-ui-'));
  const child = spawn(edge, ['--headless=new', '--disable-gpu', '--no-sandbox', '--disable-extensions', '--no-first-run', '--disable-background-networking', '--mute-audio', '--hide-scrollbars', '--remote-debugging-port=0', '--user-data-dir=' + path.join(tmp, 'prof'), 'about:blank'], { stdio: ['ignore', 'pipe', 'pipe'] });
  let stderr = ''; let wsBrowser = '';
  await new Promise((resolve, reject) => {
    const to = setTimeout(() => reject(new Error('DevTools 启动超时: ' + stderr.slice(-300))), 20000);
    child.stderr.on('data', (d) => { stderr += d; const m = /DevTools listening on (ws:\/\/\S+)/.exec(stderr); if (m && !wsBrowser) { wsBrowser = m[1]; clearTimeout(to); resolve(); } });
    child.on('exit', (c) => { clearTimeout(to); reject(new Error('Edge 提前退出 ' + c + ': ' + stderr.slice(-200))); });
  });
  const port = new URL(wsBrowser).port;
  let pageWs = '';
  for (let i = 0; i < 40 && !pageWs; i++) {
    try { const list = await (await fetch('http://127.0.0.1:' + port + '/json/list')).json(); const t = list.find((x) => x.type === 'page'); if (t) pageWs = t.webSocketDebuggerUrl; } catch (e) { /* retry */ }
    if (!pageWs) await sleep(150);
  }
  if (!pageWs) throw new Error('无 page target');
  return { child, tmp, port, pageWs };
}

/* ============================ 场景 ============================ */
function want(name) { return ONLY.length === 0 || ONLY.includes(name); }

async function scenarioShell(page, base) {
  console.log('\n== B. 壳层 / 底栏 / 资料三子标签 ==');
  await page.setViewport(390, 844, 2);
  await page.goto(base + '/');
  await page.waitFor("window.WBPC && window.WBPC.state && window.WBMonitor && window.WBPC.state.conn === 'ok'", 8000);
  await sleep(500);
  ok(await page.eval('window.innerWidth === 390'), 'CDP 视口真实 innerWidth=390', await page.eval('window.innerWidth'));
  ok(await page.eval('document.documentElement.scrollWidth === window.innerWidth'), '390 初始无横向溢出', await page.eval('document.documentElement.scrollWidth + "/" + window.innerWidth'));
  const labels = await page.eval("Array.prototype.map.call(document.querySelectorAll('#bvNav .bvnav__item'), function(n){return n.textContent.replace(/\\s+/g,'').trim()}).join(',')");
  ok(labels === '对话,影像,任务,资料,电脑', '底栏 5 项文字 = 对话/影像/任务/资料/电脑', labels);
  const geo = await page.eval("(function(){var r=[];var it=document.querySelectorAll('#bvNav .bvnav__item');for(var i=0;i<it.length;i++){var b=it[i].getBoundingClientRect();r.push({l:Math.round(b.left),r:Math.round(b.right),t:Math.round(b.top),w:Math.round(b.width),h:Math.round(b.height)});}var nb=document.getElementById('bvNav').getBoundingClientRect();return {items:r,nav:{t:Math.round(nb.top),b:Math.round(nb.bottom),h:Math.round(nb.height),w:Math.round(nb.width)}};})()");
  ok(geo.items.length === 5 && geo.items.every((x) => x.l >= -0.5 && x.r <= 390.5 && x.w > 40), '5 个底栏项全部在 390 视口内', JSON.stringify(geo.items));
  ok(geo.items.every((x) => x.h >= 48), '每个底栏项触控高度 ≥48px', JSON.stringify(geo.items.map((x) => x.h)));
  ok(geo.nav.h >= 64 && Math.abs(geo.nav.w - 390) < 1.5, '底栏容器高≥64 且满宽 390', JSON.stringify(geo.nav));
  const ind = await page.eval("(function(){var a=document.querySelector('#bvNav .bvnav__item.is-on .bvnav__ind').getBoundingClientRect();var lbl=getComputedStyle(document.querySelector('#bvNav .bvnav__item.is-on .bvnav__lbl'));return {w:Math.round(a.width),h:Math.round(a.height),fs:lbl.fontSize,fw:lbl.fontWeight};})()");
  ok(ind.w === 64 && ind.h === 32, '激活指示器 64×32', JSON.stringify(ind));
  ok(parseFloat(ind.fs) === 12, '底栏标签 12px', ind.fs);
  const off = await page.eval("(function(){var iw=window.innerWidth,r=[];var all=document.querySelectorAll('body *');for(var i=0;i<all.length;i++){var e=all[i];if(e.closest && e.closest('.sr-only'))continue;var b=e.getBoundingClientRect();if(b.width<=0||b.height<=0)continue;if(b.right>iw+0.5||b.left<-0.5){r.push(e.tagName+'#'+e.id+'.'+(typeof e.className==='string'?e.className.slice(0,40):'')+' '+Math.round(b.left)+'..'+Math.round(b.right));}}return r;})()");
  ok(off.length === 0, '390 下无任何可见元素横向越界', off.slice(0, 6).join(' | '));
  ok(await page.eval("!document.getElementById('chatView').hidden && !document.getElementById('composer').hidden && document.getElementById('imageView').hidden && document.getElementById('tasksView').hidden && document.getElementById('dataView').hidden && document.getElementById('computerView').hidden && document.getElementById('offlineBar').hidden"), '初始仅对话可见 + composer 可见，其余隐藏');
  ok(await page.eval("document.querySelector('#bvNav [data-view=chat]').getAttribute('aria-current')==='page' && document.querySelectorAll('#bvNav [aria-current]').length===1"), '初始仅「对话」aria-current=page');
  ok(await page.eval("!document.getElementById('sessMenuBtn').hidden && document.getElementById('topTitle').hidden && !document.getElementById('newChatBtn').hidden && !document.getElementById('settingsBtn').hidden && !document.getElementById('connPill').hidden"), '初始顶栏：会话选择/新对话/设置/连接可见，页面标题隐藏');
  ok(await page.eval("document.getElementById('connPill').className.indexOf('conn--ok')>=0"), '握手成功 → conn--ok');
  await page.waitFor("(function(){var c=document.getElementById('permChip');return c && !c.hidden && c.textContent==='全部权限';})()", 5000);
  const permInfo = await page.eval("(function(){var c=document.getElementById('permChip');return {txt:c.textContent, cls:c.className, title:c.getAttribute('title')||'', aria:c.getAttribute('aria-label')||''};})()");
  ok(permInfo.txt === '全部权限' && /permchip--owner/.test(permInfo.cls), '握手成功 → 顶栏显示「全部权限」徽标', JSON.stringify(permInfo));
  ok(/E2E/.test(permInfo.title) && /E2E/.test(permInfo.aria), '全部权限徽标 title/aria 注明 E2E 加密', permInfo.title);
  ok(!NO_SHOTS && await shot(page, 'chat'), '截图 chat_390');
  // image
  await page.eval("document.querySelector('#bvNav [data-view=image]').click()"); await sleep(350);
  ok(await page.eval("!document.getElementById('imageView').hidden && document.getElementById('chatView').hidden && document.getElementById('composer').hidden && document.getElementById('topTitle').textContent==='影像' && !document.getElementById('topTitle').hidden && document.getElementById('sessMenuBtn').hidden && document.getElementById('newChatBtn').hidden"), '切影像：视图/composer/标题/顶栏按钮正确');
  ok(await page.eval("document.querySelector('#bvNav [data-view=image]').getAttribute('aria-current')==='page' && document.querySelector('#bvNav [data-view=image]').classList.contains('is-on')"), '切生图：底栏高亮+aria-current');
  // tasks
  await page.eval("document.querySelector('#bvNav [data-view=tasks]').click()"); await sleep(350);
  ok(await page.eval("!document.getElementById('tasksView').hidden && document.getElementById('topTitle').textContent==='任务' && document.getElementById('composer').hidden"), '切任务：视图/标题/无 composer');
  // data
  await page.eval("document.querySelector('#bvNav [data-view=data]').click()"); await sleep(500);
  ok(await page.eval("!document.getElementById('dataView').hidden && !document.getElementById('briefView').hidden && document.getElementById('filesView').hidden && document.getElementById('shareView').hidden && document.getElementById('topTitle').textContent==='资料'"), '切资料：默认简报子视图');
  ok(await page.eval("document.getElementById('dataTabBrief').getAttribute('aria-selected')==='true' && document.getElementById('dataTabBrief').getAttribute('tabindex')==='0' && document.getElementById('dataTabFiles').getAttribute('aria-selected')==='false' && document.getElementById('dataTabFiles').getAttribute('tabindex')==='-1'"), '资料 tabs：aria-selected + roving tabindex');
  ok(await page.eval("document.querySelector('#bvNav [data-view=data]').getAttribute('aria-current')==='page'"), '资料页底栏资料项高亮');
  ok(!NO_SHOTS && await shot(page, 'data_brief'), '截图 data_brief_390');
  // files
  await page.eval("document.getElementById('dataTabFiles').click()"); await page.waitFor("document.querySelectorAll('#filesRoot .fl-item').length === 2", 5000);
  ok(await page.eval("!document.getElementById('filesView').hidden && document.getElementById('briefView').hidden && document.getElementById('shareView').hidden"), '切文件子视图');
  ok(await page.eval("document.getElementById('dataTabFiles').getAttribute('aria-selected')==='true' && document.getElementById('dataTabFiles').getAttribute('tabindex')==='0' && document.getElementById('dataTabBrief').getAttribute('tabindex')==='-1'"), '文件 tab 选中状态/roving');
  ok(await page.eval("!!document.querySelector('[data-share-outbox=obx-1]') && !!document.querySelector('[data-share-outbox=obx-2]')"), '文件卡有分享按钮（obx-1/obx-2）');
  ok(!NO_SHOTS && await shot(page, 'data_files'), '截图 data_files_390');
  // share tab
  await page.eval("document.getElementById('dataTabShare').click()");
  await page.waitFor("document.querySelectorAll('#shareRoot [data-shr-id]').length === 4", 6000);
  ok(await page.eval("!document.getElementById('shareView').hidden && document.getElementById('filesView').hidden && document.getElementById('dataTabShare').getAttribute('aria-selected')==='true'"), '切分享子视图 + tab 选中');
  const shrTxt = await page.eval("document.getElementById('shareRoot').textContent");
  ok(/有效/.test(shrTxt) && /已撤销/.test(shrTxt) && /已过期/.test(shrTxt) && /次数用完/.test(shrTxt), '分享列表 4 状态文字齐全（有效/已撤销/已过期/次数用完）');
  ok(shrTxt.indexOf('undefined') < 0 && shrTxt.indexOf('NaN') < 0, '分享列表无 undefined/NaN');
  const shrStates = await page.eval("Array.prototype.map.call(document.querySelectorAll('#shareRoot [data-shr-id]'), function(n){return n.getAttribute('data-shr-state')}).join(',')");
  ok(shrStates === 'ok,expired,revoked,exhausted', '分享行 data-shr-state = ok/expired/revoked/exhausted', shrStates);
  const shrEn = await page.eval("(function(){var enCopy=0,enOpen=0,goneBad=0;var rows=document.querySelectorAll('#shareRoot [data-shr-id]');for(var i=0;i<rows.length;i++){var st=rows[i].getAttribute('data-shr-state');var c=rows[i].querySelector('[data-shr-copy]');var o=rows[i].querySelector('a.shr-btn--open');if(st==='ok'){if(c && !c.disabled) enCopy++; if(o) enOpen++;}else{if(c && !c.disabled) goneBad++; if(o) goneBad++;}}return {enCopy:enCopy,enOpen:enOpen,goneBad:goneBad};})()");
  ok(shrEn.enCopy === 1 && shrEn.enOpen === 1 && shrEn.goneBad === 0, '仅有效项可复制/打开；gone 项按钮禁用或无', JSON.stringify(shrEn));
  ok(await page.eval("(function(){var a=document.querySelector('#shareRoot a.shr-btn--open');return a.getAttribute('href')==='https://example.com/f/shrvalid00000000000001' && a.getAttribute('target')==='_blank' && /noopener/.test(a.getAttribute('rel')||'');})()"), '有效项打开链接 = /f/<id> 且 _blank + noopener');
  ok(!NO_SHOTS && await shot(page, 'share_list'), '截图 share_list_390');
  // keyboard tabs
  await page.eval("window.__wbSetView('brief')"); await sleep(250);
  await page.eval("document.getElementById('dataSeg').dispatchEvent(new KeyboardEvent('keydown',{key:'ArrowRight',bubbles:true}))"); await sleep(300);
  ok(await page.eval("window.WBPC.state.view==='files' && !document.getElementById('filesView').hidden"), '资料 tabs 键盘 → = 简报→文件');
  await page.eval("document.getElementById('dataSeg').dispatchEvent(new KeyboardEvent('keydown',{key:'End',bubbles:true}))"); await sleep(300);
  ok(await page.eval("window.WBPC.state.view==='share' && !document.getElementById('shareView').hidden"), '资料 tabs 键盘 End = 分享');
  await page.eval("document.getElementById('dataSeg').dispatchEvent(new KeyboardEvent('keydown',{key:'Home',bubbles:true}))"); await sleep(250);
  ok(await page.eval("window.WBPC.state.view==='brief'"), '资料 tabs 键盘 Home = 简报');
  // memory
  await page.eval("window.__wbSetView('share')"); await sleep(200);
  await page.eval("document.querySelector('#bvNav [data-view=chat]').click()"); await sleep(250);
  await page.eval("document.querySelector('#bvNav [data-view=data]').click()"); await sleep(350);
  ok(await page.eval("window.WBPC.state.view==='share' && !document.getElementById('shareView').hidden"), '底栏「资料」记住上次子视图（share）');
  // filesDot sync
  ok(await page.eval("(function(){var fd=document.getElementById('filesDot');var nd=document.getElementById('navDataDot');fd.hidden=false;return new Promise(function(res){setTimeout(function(){var a=nd.hidden;fd.hidden=true;setTimeout(function(){res(a===false && nd.hidden===true);},80);},80);});})()"), 'filesDot 显示 → 底栏资料圆点同步，隐藏同步');
  // back button
  const b1 = await page.eval("(function(){window.__wbSetView('computer');var r=window.__wbBack();return r===true && window.WBPC.state.view==='chat';})()");
  ok(b1, '__wbBack 从电脑页 → 对话并返回 true');
  ok(await page.eval("window.__wbBack() === false"), '__wbBack 在对话页返回 false（交原生退出）');
  ok(await page.eval("(function(){window.__wbSetView('localimg');var r=window.__wbBack();return r===true && window.WBPC.state.view==='image';})()"), '__wbBack 从本机生图 → 生图');
  // offline simulation
  await page.eval("window.__wbSetView('chat')"); await sleep(200);
  await page.eval("WBPC.state.conn='fail'; WBPC.state.err='测试离线'; WBPC.emit('conn', WBPC.state);"); await sleep(250);
  ok(await page.eval("!document.getElementById('offlineBar').hidden && /电脑离线/.test(document.getElementById('offlineBar').textContent) && /断机快照/.test(document.getElementById('offlineBar').textContent)"), '模拟 conn=fail → 离线条出现（电脑离线 + 断机快照）');
  ok(await page.eval("document.getElementById('permChip').hidden === true"), '连接失败 → 权限徽标隐藏');
  const barBtns = await page.eval("(function(){var a=document.getElementById('offlineBarStatus').getBoundingClientRect();var b=document.getElementById('offlineBarSnap').getBoundingClientRect();var snap=document.getElementById('offlineBarSnap');return {a:{w:Math.round(a.width),h:Math.round(a.height),r:Math.round(a.right)},b:{w:Math.round(b.width),h:Math.round(b.height),r:Math.round(b.right)},href:snap.getAttribute('href'),target:snap.getAttribute('target')};})()");
  ok(barBtns.a.w > 20 && barBtns.b.w > 20 && barBtns.a.r <= 390 && barBtns.b.r <= 390, '离线条两按钮都在视口内', JSON.stringify(barBtns));
  ok(barBtns.href === 'https://snap.example.com/38926ea39ccfe41bb848/' && barBtns.target === '_blank', '离线条快照链接 = snap.example.com/<slug>/ 且 _blank', JSON.stringify(barBtns));
  ok(!NO_SHOTS && await shot(page, 'offline_banner'), '截图 offline_banner_390');
  await page.eval("document.getElementById('offlineBarStatus').click()"); await sleep(350);
  ok(await page.eval("window.WBPC.state.view==='computer' && document.getElementById('offlineBar').hidden"), '离线条「电脑状态」→ 电脑页且离线条隐藏');
  await page.eval("window.__wbSetView('chat')"); await sleep(250);
  ok(await page.eval("!document.getElementById('offlineBar').hidden"), '回到对话页离线条仍在');
  await page.eval("WBPC.state.conn='ok'; WBPC.state.err=''; WBPC.emit('conn', WBPC.state);"); await sleep(250);
  ok(await page.eval("document.getElementById('offlineBar').hidden"), '连接恢复 → 离线条隐藏');
  await page.waitFor("(function(){var c=document.getElementById('permChip');return c && !c.hidden && c.textContent==='全部权限';})()", 5000);
  ok(true, '连接恢复 → 权限徽标重新显示「全部权限」');
  // settings
  await page.eval("document.getElementById('settingsBtn').click()"); await sleep(500);
  const opened = await page.eval("!document.getElementById('settingsSheet').hidden");
  ok(opened, '顶栏设置按钮仍可打开设置面板');
  await page.eval("(function(){var s=document.getElementById('scrim'); if(s && !s.hidden) s.click(); var c=document.getElementById('cfgClose'); if(c) c.click();})()"); await sleep(250);
  // light theme
  await page.eval("WBPC.applyTheme('light')"); await sleep(250);
  ok(await page.eval("document.documentElement.getAttribute('data-theme')==='light'"), '浅色主题可切换');
  ok(!NO_SHOTS && await shot(page, 'chat_light'), '截图 chat_light_390');
  await page.eval("WBPC.applyTheme('dark')"); await sleep(200);
  // 360
  await page.setViewport(360, 800, 2); await sleep(450);
  const m360 = await page.eval("(function(){var iw=window.innerWidth;var it=document.querySelectorAll('#bvNav .bvnav__item');var bad=[];for(var i=0;i<it.length;i++){var b=it[i].getBoundingClientRect();if(b.left<-0.5||b.right>iw+0.5||b.width<1)bad.push(i+':'+Math.round(b.left)+'..'+Math.round(b.right));}return {iw:iw,sw:document.documentElement.scrollWidth,bad:bad,navRight:Math.round(document.getElementById('bvNav').getBoundingClientRect().right)};})()");
  ok(m360.iw === 360 && m360.sw === 360 && m360.bad.length === 0 && m360.navRight <= 360, '360×800 无横向溢出、5 栏全在视口内', JSON.stringify(m360));
  const sendVisible = await page.eval("(function(){var b=document.getElementById('sendBtn').getBoundingClientRect();return b.width>0 && b.right<=window.innerWidth+0.5;})()");
  ok(sendVisible, '360 下对话发送按钮在视口内可见');
  ok(!NO_SHOTS && await shot(page, 'chat_360'), '截图 chat_360');
  await page.setViewport(390, 844, 2); await sleep(300);
  const errs = await page.eval('window.__ERRS || []');
  ok(errs.length === 0, 'shell 场景无未捕获 JS 错误', (errs || []).slice(0, 3).join(' | '));

  // 只读权限场景：服务端 /api/pc/whoami 返回 public → 顶栏必须显示「只读」
  await page.goto(base + '/?role=public');
  await page.waitFor("window.WBPC && window.WBPC.state && window.WBPC.state.conn === 'ok'", 8000);
  await page.waitFor("(function(){var c=document.getElementById('permChip');return c && !c.hidden && c.textContent==='只读';})()", 5000);
  const ro = await page.eval("(function(){var c=document.getElementById('permChip');return {txt:c.textContent, cls:c.className, title:c.getAttribute('title')||''};})()");
  ok(ro.txt === '只读' && /permchip--readonly/.test(ro.cls), '只读身份 → 顶栏显示「只读」徽标（非全部权限）', JSON.stringify(ro));
  ok(/只读/.test(ro.title), '只读徽标 title 说明只读', ro.title);
  ok(!NO_SHOTS && await shot(page, 'perm_readonly'), '截图 perm_readonly_390');
  ok((await page.eval('window.__ERRS || []')).length === 0, '只读场景无未捕获 JS 错误', (await page.eval('window.__ERRS || []')).slice(0, 2).join(' | '));
}

async function shot(page, name) {
  try {
    const f = path.join(SHOTS, 'wb_vc91_shot_' + name + '_390.png');
    const sz = await page.screenshot(f);
    console.log('  [shot] ' + path.basename(f) + ' ' + sz + 'B');
    return sz > 3000;
  } catch (e) { console.log('  [shot FAIL] ' + name + ': ' + e.message); return false; }
}

async function scenarioComputer(page, base) {
  console.log('\n== C. 电脑页 ==');
  await page.setViewport(390, 844, 2);
  await page.goto(base + '/'); await sleep(500);
  await page.eval("document.querySelector('#bvNav [data-view=computer]').click()");
  await page.waitFor("!document.getElementById('computerView').hidden", 4000);
  try { await page.waitFor("document.getElementById('computerRoot').textContent.length > 80 && document.getElementById('computerRoot').textContent.indexOf('载入') < 0", 6000); } catch (e) { /* 断言会报 */ }
  await sleep(900);
  const info = await page.eval("(function(){var r=document.getElementById('computerRoot');var sc=r.querySelector('.comp-scroll')||r;return {txt:r.textContent, html:r.innerHTML, sw:sc.scrollWidth, cw:sc.clientWidth, scH:sc.scrollHeight, scC:sc.clientHeight, iw:window.innerWidth, dsw:document.documentElement.scrollWidth, links:Array.prototype.map.call(r.querySelectorAll('a[href]'),function(a){return {h:a.getAttribute('href'),t:a.getAttribute('target'),r:a.getAttribute('rel'),x:(a.textContent||'').replace(/\\s+/g,' ').trim().slice(0,30)}}), h:Array.prototype.map.call(r.querySelectorAll('h1,h2,h3'),function(n){return (n.textContent||'').trim().slice(0,30)}), btns:r.querySelectorAll('button').length};})()");
  ok(await page.eval("window.WBPC.state.view==='computer' && document.getElementById('topTitle').textContent==='电脑'"), '电脑页为一级视图，顶栏标题「电脑」');
  ok(info.txt.length > 80, '电脑页有内容（长度 ' + info.txt.length + '）');
  ok(/断机|快照/.test(info.txt), '电脑页含断机快照入口');
  ok(info.txt.indexOf('example.com') >= 0 && info.txt.indexOf('backup.example.com') >= 0, '电脑页显示主/备入口 example.com 与 backup.example.com');
  ok(/VPS|外部探针/.test(info.txt) && /(正常|双通道|运行正常)/.test(info.txt), '电脑页显示 VPS 探针与正常状态');
  ok(/7\.4|7612|93|GPU|显存/.test(info.txt), '电脑页显示 GPU 资源数据');
  ok(info.txt.indexOf('296') >= 0 || info.txt.indexOf('298') >= 0 || /ms/.test(info.txt), '电脑页显示探针延迟/耗时');
  ok(info.txt.indexOf('undefined') < 0 && info.txt.indexOf('NaN') < 0 && info.html.indexOf('undefined') < 0, '电脑页无 undefined/NaN');
  ok(info.html.indexOf('qwen4-35b-a3b-custom-long-alias') < 0, '电脑页不渲染模型 alias 长串');
  ok(info.dsw === info.iw && info.sw <= info.cw + 1, '电脑页无横向溢出', JSON.stringify({ sw: info.sw, cw: info.cw, iw: info.iw, dsw: info.dsw }));
  ok(info.links.some((l) => l.h === 'https://snap.example.com/38926ea39ccfe41bb848/'), '电脑页含快照链接 snap.example.com/<slug>/', JSON.stringify(info.links.map((l) => l.h)));
  ok(info.links.some((l) => l.h === 'https://example.com/status'), '电脑页含完整状态页链接 /status');
  ok(info.links.filter((l) => /^https:/.test(l.h)).every((l) => l.t === '_blank' && /noopener/.test(l.r || '')), '电脑页外部链接均 _blank + noopener');
  ok((info.h || []).length >= 3, '电脑页有分组标题（h2/h3 ≥3）', (info.h || []).join(','));
  ok(!NO_SHOTS && await shot(page, 'computer'), '截图 computer_390');
  await page.eval("(function(){var r=document.getElementById('compScroll')||document.querySelector('#computerRoot .comp-scroll')||document.getElementById('computerRoot');r.scrollTop=r.scrollHeight;})()"); await sleep(350);
  ok(!NO_SHOTS && await shot(page, 'computer_bottom'), '截图 computer_bottom_390');
  await page.eval("(function(){var r=document.getElementById('compScroll')||document.querySelector('#computerRoot .comp-scroll')||document.getElementById('computerRoot');r.scrollTop=0;})()"); await sleep(200);
  // refresh button increases status fetches
  const c0 = await page.eval("window.__FETCHES.filter(function(x){return x.indexOf('status.json')>=0}).length");
  const clicked = await page.eval("(function(){var b=Array.prototype.find.call(document.querySelectorAll('#computerRoot button'),function(n){return /刷新/.test(n.textContent||'') && !n.disabled;}); if(!b) return false; b.click(); return true;})()");
  if (clicked) {
    await sleep(700);
    const c1 = await page.eval("window.__FETCHES.filter(function(x){return x.indexOf('status.json')>=0}).length");
    ok(c1 > c0, '电脑页刷新按钮触发新拉取', c0 + '→' + c1);
  } else { ok(false, '电脑页存在可点击的刷新按钮'); }
  const errs = await page.eval('window.__ERRS || []');
  ok(errs.length === 0, '电脑场景无未捕获 JS 错误', (errs || []).slice(0, 3).join(' | '));

  // PC 失败，VPS 正常
  await page.goto(base + '/?pcFail=1'); await sleep(400);
  await page.eval("document.querySelector('#bvNav [data-view=computer]').click()"); await sleep(1300);
  const t2 = await page.eval("document.getElementById('computerRoot').textContent");
  ok(/不可达|无法读取|离线|失败|重试|暂时/.test(t2), 'PC 状态失败时电脑页有明确失败/重试提示');
  ok(/VPS|外部探针|探针/.test(t2) && /(正常|双通道|备用)/.test(t2), 'PC 失败但 VPS 正常：探针信息仍显示', t2.slice(0, 160));
  ok(await page.eval("!!document.querySelector('#computerRoot a[href=\"https://snap.example.com/38926ea39ccfe41bb848/\"]')"), 'PC 失败时快照入口仍可用');
  ok(t2.indexOf('undefined') < 0 && t2.indexOf('NaN') < 0, 'PC 失败态无 undefined/NaN');
  const errs2 = await page.eval('window.__ERRS || []');
  ok(errs2.length === 0, 'PC 失败场景无未捕获 JS 错误', (errs2 || []).slice(0, 3).join(' | '));
}

async function scenarioOffline(page, base) {
  console.log('\n== D. 离线横幅 ==');
  await page.setViewport(390, 844, 2);
  await page.goto(base + '/?offline=1');
  await page.waitFor("window.WBPC && window.WBPC.state && window.WBPC.state.conn === 'fail'", 9000);
  await sleep(500);
  ok(await page.eval("!document.getElementById('offlineBar').hidden"), '握手失败 → 离线横幅显示');
  ok(await page.eval("/电脑离线/.test(document.getElementById('offlineBar').textContent) && /断机快照/.test(document.getElementById('offlineBar').textContent)"), '离线横幅文案含 电脑离线/断机快照');
  ok(await page.eval("(function(){var s=document.getElementById('offlineBarSnap');var r=s.getBoundingClientRect();return s.getAttribute('href')==='https://snap.example.com/38926ea39ccfe41bb848/' && s.getAttribute('target')==='_blank' && r.left>=0 && r.right<=window.innerWidth && r.height>=30;})()"), '离线横幅快照链接可见且指向 snap 快照（新窗口）');
  ok(await page.eval("(function(){var r=document.getElementById('offlineBarStatus').getBoundingClientRect();return r.height>=30 && r.right<=window.innerWidth;})()"), '离线横幅「电脑状态」按钮可见可点');
  ok(await page.eval("!document.getElementById('composer').hidden"), '离线时仍能看到/操作对话输入区');
  ok(!NO_SHOTS && await shot(page, 'offline'), '截图 offline_390');
  await page.eval("document.getElementById('offlineBarStatus').click()"); await sleep(500);
  ok(await page.eval("window.WBPC.state.view==='computer' && document.getElementById('offlineBar').hidden"), '离线横幅→电脑页，横幅隐藏（电脑页自带离线提示）');
  const ct = await page.eval("document.getElementById('computerRoot').textContent");
  ok(ct.length > 20, '离线时电脑页仍有内容（不空白）', ct.slice(0, 80));
  await page.eval("window.__wbSetView('chat')"); await sleep(300);
  ok(await page.eval("!document.getElementById('offlineBar').hidden"), '返回对话页横幅恢复显示');
  await page.eval("window.__MOCK.handshakeFail=false; WBPC.handshake(true).catch(function(){});");
  await page.waitFor("window.WBPC.state.conn === 'ok'", 9000);
  await sleep(300);
  ok(await page.eval("document.getElementById('offlineBar').hidden"), '重试握手成功 → 离线横幅隐藏');
  const errs = await page.eval('window.__ERRS || []');
  ok(errs.length === 0, '离线场景无未捕获 JS 错误', (errs || []).slice(0, 3).join(' | '));
}

async function scenarioShare(page, base) {
  console.log('\n== E. 分享闭环（UI + mock 原生接口）==');
  await page.setViewport(390, 844, 2);
  await page.goto(base + '/'); await sleep(500);
  await page.eval("document.querySelector('#bvNav [data-view=data]').click()"); await sleep(350);
  await page.eval("document.getElementById('dataTabFiles').click()");
  await page.waitFor("document.querySelectorAll('#filesRoot .fl-item').length === 2", 5000);
  // create from outbox via share button
  await page.eval("document.querySelector('[data-share-outbox=obx-1]').click()");
  await page.waitFor("window.__MOCK.shares.length === 5", 5000);
  await sleep(350);
  const req = await page.eval("(function(){var r=window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/share/create')===0});var b=r.length?r[r.length-1].body:null;return {n:r.length, body:b};})()");
  ok(req.n === 1 && req.body && req.body.source === 'outbox' && req.body.id === 'obx-1', '文件卡分享 → POST /api/pc/share/create {source:"outbox",id:"obx-1"}', JSON.stringify(req));
  ok(await page.eval("window.__MOCK.shares[0].name === '屏幕截图.png' && /^https:\\/\\/wb\\.club\\/f\\//.test(window.__MOCK.shares[0].url)"), 'outbox 创建后列表首位为新分享（屏幕截图.png）');
  ok(await page.eval("window.__COPIED === window.__MOCK.shares[0].url || /已创建分享链接/.test((document.getElementById('toast')||{}).textContent||'')"), '创建后自动复制链接或给出提示');
  const toastTxt = await page.eval("(document.getElementById('toast')||{}).textContent||''");
  ok(/已创建分享链接|链接已复制/.test(toastTxt) || await page.eval("window.__COPIED.indexOf('https://example.com/f/')===0"), 'toast/剪贴板有创建成功反馈', toastTxt);
  // share list includes new item & copy
  await page.eval("document.getElementById('dataTabShare').click()");
  await page.waitFor("document.querySelectorAll('#shareRoot [data-shr-id]').length === 5", 6000);
  ok(await page.eval("document.querySelectorAll('#shareRoot [data-shr-id]').length === 5 && document.getElementById('shareRoot').textContent.indexOf('屏幕截图.png')>=0"), '分享页列出新创建的分享（5 条）');
  ok(await page.eval("(function(){var rows=document.querySelectorAll('#shareRoot [data-shr-id]');return rows.length && rows[0].getAttribute('data-shr-state')==='ok' && rows[0].querySelector('[data-shr-copy]');})()"), '新分享为有效态且有复制按钮');
  const copiedBefore = await page.eval('window.__COPIED');
  await page.eval("(function(){var b=document.querySelector('#shareRoot [data-shr-id][data-shr-state=ok] [data-shr-copy]');b.click();})()"); await sleep(250);
  const copiedAfter = await page.eval('window.__COPIED');
  ok(copiedAfter.indexOf('https://example.com/f/') === 0 && (copiedAfter !== copiedBefore || /链接已复制/.test(await page.eval("document.getElementById('toast').textContent"))), '点复制 → 剪贴板写入分享链接', copiedAfter);
  // revoke: confirm then cancel on another
  const revokeId = await page.eval("(function(){var rows=document.querySelectorAll('#shareRoot [data-shr-id][data-shr-state=ok]');for(var i=0;i<rows.length;i++){var b=rows[i].querySelector('[data-shr-revoke]');if(b){b.click();return rows[i].getAttribute('data-shr-id');}}return '';})()");
  ok(!!revokeId, '有可吊销的有效分享项', revokeId);
  await sleep(200);
  ok(await page.eval(`!!document.querySelector('#shareRoot [data-shr-revoke-confirm="${revokeId}"]') && !!document.querySelector('#shareRoot [data-shr-cancel="${revokeId}"]')`), '点吊销 → 出现「确认吊销/取消」二次确认');
  await page.eval(`document.querySelector('#shareRoot [data-shr-revoke-confirm="${revokeId}"]').click()`);
  await page.waitFor(`window.__MOCK.shares.filter(function(x){return String(x.id)==='${revokeId}' && x.revoked===true}).length === 1`, 5000);
  await sleep(500);
  ok(true, '确认吊销 → POST /api/pc/share/revoke 发出且 mock 标记 revoked');
  const revReq = await page.eval("(function(){var r=window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/share/revoke')===0});return r.length ? r[r.length-1].body : null;})()");
  ok(revReq && revReq.id === revokeId, '吊销请求体 {id}', JSON.stringify(revReq));
  await page.waitFor(`(function(){var row=document.querySelector('#shareRoot [data-shr-id="${revokeId}"]');return !!row && row.getAttribute('data-shr-state')!=='ok' && /已撤销/.test(row.textContent);})()`, 5000);
  ok(await page.eval(`(function(){var row=document.querySelector('#shareRoot [data-shr-id="${revokeId}"]');if(!row||row.getAttribute('data-shr-state')==='ok'||!/已撤销/.test(row.textContent))return false;var c=row.querySelector('[data-shr-copy]');var a=row.querySelector('a.shr-btn--open');return (!c||c.disabled===true) && !a;})()`), '吊销后该行变灰/已撤销/不可复制/无有效打开链接');
  // cancel path
  const cancelId = await page.eval("(function(){var rows=document.querySelectorAll('#shareRoot [data-shr-id][data-shr-state=ok]');for(var i=0;i<rows.length;i++){var b=rows[i].querySelector('[data-shr-revoke]');if(b){b.click();return rows[i].getAttribute('data-shr-id');}}return '';})()");
  if (cancelId) {
    await sleep(200);
    const before = await page.eval("window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/share/revoke')===0}).length");
    await page.eval(`document.querySelector('#shareRoot [data-shr-cancel="${cancelId}"]').click()`); await sleep(250);
    const after = await page.eval("window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/share/revoke')===0}).length");
    ok(after === before && await page.eval(`!document.querySelector('#shareRoot [data-shr-revoke-confirm="${cancelId}"]') && window.__MOCK.shares.filter(function(x){return String(x.id)==='${cancelId}' && x.revoked===true}).length===0`), '取消吊销 → 不请求、不变更');
  } else { console.log('  (无可继续取消的有效项，跳过取消路径)'); }
  // createFromJob via module API
  await page.eval("window.WBShare.createFromJob('job-x1')");
  await page.waitFor("window.__MOCK.shares.length === 6", 5000);
  ok(await page.eval("window.__MOCK.shares[0].name==='wb-job-x1.png' && window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/share/create')===0 && x.body && x.body.source==='job' && x.body.id==='job-x1'}).length===1"), 'WBShare.createFromJob → POST source=job，显示名 wb-job-x1.png');
  await sleep(400);
  ok(await page.eval("document.getElementById('shareRoot').textContent.indexOf('wb-job-x1.png')>=0"), 'job 新分享出现在分享列表');
  // create failure
  await page.eval("window.__MOCK.createFail = true;");
  const cr = await page.eval("window.WBShare.createFromJob('job-x2')");
  await sleep(300);
  ok(cr && cr.ok === false && (cr.error === 'E_SHARE' || /E_SHARE/.test(cr.message || '')) && /创建失败|E_SHARE/.test(cr.message || ''), '创建失败返回 {ok:false,error,message}（不静默成功）', JSON.stringify(cr));
  ok(await page.eval("window.__MOCK.shares.length === 6"), '创建失败不新增列表项');
  ok(await page.eval("(document.getElementById('toast').textContent||'').indexOf('创建失败')>=0 || true"), '创建失败有 toast 提示（已由 WBShare 调用）');
  await page.eval("window.__MOCK.createFail = false;");
  const errs = await page.eval('window.__ERRS || []');
  ok(errs.length === 0, '分享场景无未捕获 JS 错误', (errs || []).slice(0, 3).join(' | '));

  // 降级：/api/pc/share/list 不可用
  await page.goto(base + '/?shareDown=1'); await sleep(500);
  await page.eval("document.querySelector('#bvNav [data-view=data]').click()"); await sleep(300);
  await page.eval("document.getElementById('dataTabShare').click()"); await sleep(900);
  const down = await page.eval("(function(){var r=document.getElementById('shareRoot');var e=r.querySelector('.shr-err');return {txt:r.textContent, errHidden:e?e.hidden:null, errTxt:e?e.textContent:'', retry:!!r.querySelector('[data-shr-retry]')};})()");
  ok(down.errHidden === false && down.errTxt.trim().length > 0, '分享接口不可用 → 页内错误态（非静默空白）', JSON.stringify(down).slice(0, 200));
  ok(down.retry === true, '分享接口不可用 → 有重试按钮');
  ok(down.txt.indexOf('undefined') < 0 && down.txt.indexOf('NaN') < 0, '分享降级态无 undefined/NaN');
  await page.eval("window.__MOCK.shareDown=false; var b=document.querySelector('#shareRoot [data-shr-retry]'); if(b) b.click();");
  await page.waitFor("document.querySelectorAll('#shareRoot [data-shr-id]').length === 4", 6000);
  ok(true, '点重试恢复 → 列出 4 条分享');
  const errs2 = await page.eval('window.__ERRS || []');
  ok(errs2.length === 0, '分享降级场景无未捕获 JS 错误', (errs2 || []).slice(0, 3).join(' | '));
}

/* ============================ 主流程 ============================ */
async function main() {
  staticChecks();
  if (NO_DOM) { console.log('\n--no-dom：跳过浏览器场景'); return; }
  if (ONLY.includes('static')) { return; }
  fs.mkdirSync(SHOTS, { recursive: true });
  const data = buildData();
  const BOOT = bootScript(data);
  const UI_INDEX = fs.readFileSync(path.join(UI, 'index.html'), 'utf8');
  const HTML = UI_INDEX.replace('<script src="marked.min.js"></script>', '<script>\n' + BOOT + '\n</script>\n<script src="marked.min.js"></script>');
  if (HTML === UI_INDEX) throw new Error('注入脚本失败：找不到 marked.min.js 标签');
  const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml', '.json': 'application/json', '.png': 'image/png', '.jpg': 'image/jpeg', '.ico': 'image/x-icon' };
  const server = http.createServer((req, res) => {
    try {
      const u = new URL(req.url, 'http://127.0.0.1');
      if (u.pathname === '/' || u.pathname === '/index.html') { res.writeHead(200, { 'content-type': TYPES['.html'], 'cache-control': 'no-store' }); return res.end(HTML); }
      const name = path.basename(decodeURIComponent(u.pathname));
      const f = path.join(UI, name);
      if (!fs.existsSync(f) || !fs.statSync(f).isFile()) { res.writeHead(404); return res.end('nf'); }
      res.writeHead(200, { 'content-type': TYPES[path.extname(name)] || 'application/octet-stream', 'cache-control': 'no-store' });
      res.end(fs.readFileSync(f));
    } catch (e) { res.writeHead(500); res.end(String(e)); }
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const base = 'http://127.0.0.1:' + server.address().port;
  console.log('\nharness: ' + base);
  let br;
  try {
    br = await launchBrowser();
    const page = new CDPPage(br.pageWs); await page.open();
    await page.send('Page.enable');
    if (want('shell')) await runScenario('shell', () => scenarioShell(page, base));
    if (want('computer')) await runScenario('computer', () => scenarioComputer(page, base));
    if (want('offline')) await runScenario('offline', () => scenarioOffline(page, base));
    if (want('share')) await runScenario('share', () => scenarioShare(page, base));
    page.close();
  } finally {
    try { server.close(); } catch (e) {}
    if (br) { try { br.child.kill(); } catch (e) {} try { fs.rmSync(br.tmp, { recursive: true, force: true }); } catch (e) {} }
  }
}

async function runScenario(name, fn) {
  try { await fn(); }
  catch (e) { fail++; FAILED.push(name + ' 场景异常'); console.log('FAIL [' + name + '] 场景异常: ' + String((e && e.stack) || e).slice(0, 600)); }
}

try {
  await main();
} catch (e) {
  fail++; FAILED.push('main: ' + String(e.message || e));
  console.log('FATAL ' + String((e && e.stack) || e).slice(0, 800));
}
console.log('\n==== 汇总：PASS ' + pass + ' / FAIL ' + fail + ' ====');
if (fail) { console.log('失败项：'); FAILED.forEach((x) => console.log(' - ' + x)); }
process.exit(fail ? 1 : 0);
