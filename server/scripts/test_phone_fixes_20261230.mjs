#!/usr/bin/env node
/* scripts/test_phone_fixes_20261230.mjs — 手机修复验收（vc96 / 0.0.15，FIX-BRIEF-20261229 契约）
 *
 * 独立验收套件（regress 负责）：真实 assets/ui 23 个文件（不做构建）+ Edge headless CDP + 本机 mock fetch。
 * 不联网（只 127.0.0.1 临时 harness；fetch 全被 mock；外部 URL 一律返回本地罐头），不写生产目录/state。
 *
 * 覆盖（对齐 FIX-BRIEF §B/§F/§C）：
 *   A. 静态契约：版本、ES5、23 文件、iframe sandbox、RETRY_STEPS、__wbNet/__wbResume/online/offline、
 *      SSE 看门狗/E_STREAM_IDLE/尾行 flush/外部 abort、DOMPurify hook、未读 ack 请求与本地状态更新、
 *      urlOf 白名单、saveToPhone AbortController+120s+超时 toast+复位 saving、帧内 __wbBack 先关 Sheet。
 *   B. 浏览器行为：
 *      B1 __wbBack 关设置 Sheet / 历史 Sheet / 电脑页→对话 / 对话页 false；
 *      B2 __wbNet('offline'/'online') + window online/offline 事件 + __wbResume（15s 阈值）；
 *      B3 markdown：rel="noopener noreferrer"、无 target、https/mailto 保留、javascript:/vbscript:/data: 去 href；
 *      B4 分享列表 URL：外域/协议相对 → 回落 https://example.com/f/<id>；本站 https 与 /f/ 保留；
 *      B5 未读：真实总数 54 + badge、展开 20 条 +「还有 34 条未读」、单条已读 clear=1&sid=（54→53）、
 *         全部已读 clear=1（→0、badge 隐藏、缓存 count=0、服务端 mock sids 清空）；
 *      B6 SSE：尾行无换行也解出、空闲看门狗 E_STREAM_IDLE、持续 ping 重置计时、外部 abort 不误报看门狗；
 *      B7 全程无未捕获 JS 错误。
 *
 * 用法：node scripts\\test_phone_fixes_20261230.mjs
 * 退出码：0=全过；1=有 FAIL；2=环境错误（无 Edge/页面起不来）。
 * 说明：saveToPhone 的 120s 超时只做静态契约检查（真实等待 120s 不适合放进每次验收；ui-fix 另有页面级自测）。
 */
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import http from 'node:http';
import { spawn } from 'node:child_process';

const UI = process.env.WB_UI_DIR || '<WB_ROOT>\\_phone_pull\\wb_dec_vc87\\assets\\ui';
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let pass = 0, fail = 0, skipped = 0; const FAILED = [];
function ok(cond, name, detail) { if (cond) { pass++; console.log('PASS ' + name); } else { fail++; FAILED.push(name); console.log('FAIL ' + name + (detail != null ? '  [' + String(detail).slice(0, 300) + ']' : '')); } }
function skip(name, why) { skipped++; console.log('SKIP ' + name + (why ? '  [' + why + ']' : '')); }
function info(msg) { console.log('INFO ' + msg); }

if (!fs.existsSync(path.join(UI, 'index.html'))) { console.log('ERROR UI 目录不存在：' + UI); process.exit(2); }

/* ================= A. 静态契约 ================= */
console.log('\n== A. 静态契约（源码级） ==');
const core = fs.readFileSync(path.join(UI, 'pc-core.js'), 'utf8');
const chat = fs.readFileSync(path.join(UI, 'pc-chat.js'), 'utf8');
const tasks = fs.readFileSync(path.join(UI, 'pc-tasks.js'), 'utf8');
const share = fs.readFileSync(path.join(UI, 'pc-share.js'), 'utf8');
const image = fs.readFileSync(path.join(UI, 'pc-image.js'), 'utf8');
const idx = fs.readFileSync(path.join(UI, 'index.html'), 'utf8');

ok(/C\.VERSION\s*=\s*'0\.0\.15'/.test(core) && /WB_UI_BUILD\s*=\s*'2026-12-30\.1'/.test(core), 'pc-core.js C.VERSION=0.0.15 / WB_UI_BUILD=2026-12-30.1');
ok(/RETRY_STEPS\s*=\s*\[3000,\s*6000,\s*12000,\s*20000,\s*30000\]/.test(core), 'RETRY_STEPS = [3000,6000,12000,20000,30000]（DP-02）');
ok(/global\.__wbNet\s*=\s*function/.test(core) && /global\.__wbResume\s*=\s*function/.test(core), 'pc-core.js 定义 window.__wbNet / window.__wbResume（契约 B）');
ok(/addEventListener\('online'/.test(core) && /addEventListener\('offline'/.test(core), 'pc-core.js 自监听 online/offline（双保险）');
ok(/idleMs\s*=\s*opt\.idleMs\s*==\s*null\s*\?\s*45000/.test(core) && /E_STREAM_IDLE/.test(core), 'C.sse idleMs 默认 45000 + E_STREAM_IDLE（契约 B）');
ok(/if \(res\.done\)[\s\S]{0,220}?buf \+= dec\.decode\(\)/.test(core), 'C.sse res.done 先 buf += dec.decode() 再解析尾行');
ok(/ext\.addEventListener\('abort'/.test(core) && /onExtAbort/.test(core), 'C.sse 外部 signal 转发到内部 AbortController');
ok(/afterSanitizeAttributes/.test(core) && /rel',\s*'noopener noreferrer'/.test(core) && !/ADD_ATTR:\s*\['target'\]/.test(core), 'DOMPurify afterSanitizeAttributes 补 rel=noopener noreferrer、移除 target（UI-04）');
ok(/S\.sheetOpen\)\s*\{\s*closeSheet\(\);\s*return true;/.test(chat) && /global\.__wbBack\s*=\s*function/.test(chat), '__wbBack 先关 Sheet（S.sheetOpen → closeSheet → return true，DP-01）');
ok(/settingsSheet/.test(chat) && /historySheet/.test(chat) && /function closeSheet/.test(chat), 'closeSheet 同时处理设置/历史会话 Sheet');
{
  const cjrStart = chat.indexOf('function checkJobAfterRestore() {');
  const cjrBody = cjrStart >= 0 ? chat.slice(cjrStart, cjrStart + 420) : '';
  const cjrCode = cjrBody.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
  ok(cjrStart >= 0 && /if \(C\.state\.conn !== 'ok' \|\| !S\.sessionId\) return;/.test(cjrCode) && !/S\.busy/.test(cjrCode), 'checkJobAfterRestore 不再被 S.busy 直接阻断（DP-03）', cjrCode.slice(0, 140));
}
ok(/data-unread-ack="all"/.test(tasks) && /data-unread-ack="' \+ i/.test(tasks), 'pc-tasks.js：未读头「全部已读」+ 每条「已读」按钮（data-unread-ack）');
ok(/\/api\/pc\/sync\/unread\?clear=1/.test(tasks) && /encodeURIComponent\(sid\)/.test(tasks), '未读 ack 请求 /api/pc/sync/unread?clear=1[&sid=encodeURIComponent(sid)]');
ok(/renderUnread\(\)/.test(tasks) && /saveUnreadCache\(\)/.test(tasks) && /已全部标为已读/.test(tasks) && /已标为已读/.test(tasks), '未读 ack 成功后 renderUnread/saveUnreadCache + 两种 toast 文案');
ok(/hasMore/.test(tasks) && /count\s*-\s*shown|\bshown\b/.test(tasks), '未读列表用 hasMore 提示「还有 N 条未读」(count-shown，兼容旧无 count)');
ok(/function urlOf/.test(share) && /\^https:\\\/\\\/wb\\\.club\\\/f\\\//.test(share) && /fallbackShareUrl/.test(share), 'pc-share urlOf 只认 https://example.com/f/ 或 /f/，其余回落（UI-05）');
ok(/function saveToPhone[\s\S]{0,3200}?new AbortController/.test(image) && /120000/.test(image) && /timedOut\s*=\s*true;[\s\S]{0,80}?ctl\.abort\(\)/.test(image) && /保存超时，请稍后再试/.test(image), 'saveToPhone：AbortController + 120000ms 定时 abort + 超时 toast（UI-03）');
ok(/function saveToPhone[\s\S]{0,3600}?S\.saving = false;[\s\S]{0,200}?updateSaveBtn\(\);[\s\S]{0,300}?catch\(function \(e\) \{[\s\S]{0,200}?S\.saving = false;/.test(image), 'saveToPhone：成功/失败路径都复位 S.saving=false 并 updateSaveBtn（不会永久卡「保存中」）');
ok(/id="localimgFrame"[^>]*sandbox="allow-scripts allow-same-origin allow-forms allow-popups"/.test(idx) && !/id="localimgFrame"[^>]*allow-top-navigation/.test(idx), 'index.html localimgFrame sandbox 不含 allow-top-navigation（UI-10）');
const filesNow = fs.readdirSync(UI).filter((f) => fs.statSync(path.join(UI, f)).isFile());
ok(filesNow.length === 23, 'assets/ui 仍为 23 个文件', filesNow.length);
const es5 = ['pc-core.js', 'pc-chat.js', 'pc-image.js', 'pc-tasks.js', 'pc-computer.js', 'pc-share.js', 'pc-brief.js', 'pc-files.js', 'pc-monitor.js'];
const stripComments = (t) => t.replace(/\/\*[\s\S]*?\*\//g, '').replace(/^\s*\/\/.*$/gm, '');
let es5bad = '';
for (const n of es5) {
  const t = stripComments(fs.readFileSync(path.join(UI, n), 'utf8'));
  if (/=>/.test(t)) es5bad += n + ':arrow;';
  if (/`/.test(t)) es5bad += n + ':backtick;';
  if (/^\s*(let|const)\s+\w/m.test(t)) es5bad += n + ':let/const;';
}
ok(es5bad === '', '9 个 UI JS 无箭头函数/模板字符串/let/const（ES5 兼容旧 WebView）', es5bad);
ok(/if \(document\.hidden\) return;/.test(chat), 'UI-06 轮询/flush 有 document.hidden 门控');
ok(/setTimeout\(function \(\) \{ timedOut = true;[\s\S]{0,80}?ctl\.abort\(\)/.test(image), 'saveToPhone 超时计时器到点 abort 内部 AbortController');

/* ================= B. 浏览器（Edge headless + CDP） ================= */
function findEdge() { return ['C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe', 'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe', 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'].find((p) => fs.existsSync(p)); }
const EDGE = findEdge();
if (!EDGE) { console.log('ERROR 未找到 Edge/Chrome'); process.exit(2); }
info('UI=' + UI + '  Edge=' + EDGE);

const BOOT = String.raw`
(function(){
  var nowSec = Math.floor(Date.now() / 1000);
  function clone(o) { return JSON.parse(JSON.stringify(o)); }
  try { localStorage.clear(); } catch (e) {}
  var sids = [];
  for (var si = 0; si < 54; si++) sids.push('s' + si);
  window.__MOCK = {
    unreadSids: sids,
    shares: [
      { id: 'shr1', name: 'a.png', size: 100, state: 'ok', revoked: false, expired: false, exhausted: false, expires_at: nowSec + 3600, created: nowSec - 60, downloads: 0, max_downloads: 5, url: 'https://evil.example/f/x' },
      { id: 'shr2', name: 'b.png', size: 100, state: 'ok', revoked: false, expired: false, exhausted: false, expires_at: nowSec + 3600, created: nowSec - 60, downloads: 0, max_downloads: 5, url: '//evil.example/f/y' },
      { id: 'shr3', name: 'c.png', size: 100, state: 'ok', revoked: false, expired: false, exhausted: false, expires_at: nowSec + 3600, created: nowSec - 60, downloads: 0, max_downloads: 5, url: 'https://example.com/f/shr3' },
      { id: 'shr4', name: 'd.png', size: 100, state: 'ok', revoked: false, expired: false, exhausted: false, expires_at: nowSec + 3600, created: nowSec - 60, downloads: 0, max_downloads: 5, url: '/f/shr4' }
    ]
  };
  window.__REQS = []; window.__FETCHES = []; window.__ERRS = [];
  window.addEventListener('error', function (e) { window.__ERRS.push('ERR ' + (e.message || '') + ' @' + (e.filename || '') + ':' + (e.lineno || 0)); });
  window.addEventListener('unhandledrejection', function (e) { var r = e.reason; window.__ERRS.push('REJ ' + String((r && (r.stack || r.message)) || r)); });
  function resp(obj, status) {
    status = status || 200;
    return Promise.resolve({ ok: status >= 200 && status < 300, status: status, headers: { get: function () { return null; } },
      json: function () { return Promise.resolve(clone(obj)); }, text: function () { return Promise.resolve(typeof obj === 'string' ? obj : JSON.stringify(obj)); } });
  }
  function unreadResp() {
    var s = window.__MOCK.unreadSids;
    var items = s.slice(0, 20).map(function (sid, i) { return { session_id: sid, title: '任务' + i, text: '正文' + i, status: 'done', at: nowSec - i * 60 }; });
    return { ok: true, count: s.length, unread: items, hasMore: s.length > items.length, sids: s.slice(), ver: 'u-' + s.join('-') };
  }
  window.fetch = function (url, init) {
    var u = String(url || ''); var method = String((init && init.method) || 'GET').toUpperCase();
    window.__FETCHES.push(method + ' ' + u); window.__REQS.push({ m: method, u: u });
    if (u.indexOf('https://example.com/status.json') === 0) return resp({ ok: true, service: 'wb_api', version: '1.1.0', time: nowSec, time_local: '2026-12-30 00:00:00', uptime_sec: 100, degraded: false, mode: { available: true, mode: 'text', switching: false }, model: { available: true, name: 'm' }, services: { available: true, llm_up: true, comfy_up: false }, health: { level: 'ok', text: '运行正常' }, gpu: { available: true, used_mb: 1000, total_mb: 8000, pct: 12 }, ram: { available: true, total_mb: 32000, used_mb: 16000, pct: 50 }, queue: { available: true, waiting: 0, running: 0 }, jobs: { total: 1, running: 0 }, links: { available: true, tailnet: true, public: true }, qis: { available: false } });
    if (u.indexOf('https://snap.example.com/') === 0) return resp({ generated_at: '2026-12-30T00:00:00+08:00', probe_interval_seconds: 60, overall: { state: 'ok', text: '双通道正常' }, summary: 'ok', targets: {}, history: [] });
    if (u.indexOf('https://') === 0 || u.indexOf('http://') === 0) return Promise.reject(new TypeError('Failed to fetch'));
    if (u.indexOf('/api/pc/handshake') === 0) return resp({ ok: true, modelName: 'mock-model', mode: 'text', rttMs: 40, version: '1.0.10' });
    if (u.indexOf('/api/pc/whoami') === 0) return resp({ ok: true, role: 'owner', readonly: false, via: 'local', e2e: false });
    if (u.indexOf('/api/pc/config') === 0) return resp({ ok: true, base: 'http://127.0.0.1:8790', model: 'mock-model' });
    if (u.indexOf('/api/pc/sync/unread') === 0) {
      if (!/[?&]clear=1/.test(u)) return resp(unreadResp());
      var msid = /[?&]sid=([^&]+)/.exec(u);
      var before = window.__MOCK.unreadSids.length;
      if (msid) { var sid = decodeURIComponent(msid[1]); window.__MOCK.unreadSids = window.__MOCK.unreadSids.filter(function (x) { return x !== sid; }); return resp({ ok: true, count: window.__MOCK.unreadSids.length, unread: [], sids: window.__MOCK.unreadSids.slice(), hasMore: window.__MOCK.unreadSids.length > 0, cleared: before - window.__MOCK.unreadSids.length }); }
      window.__MOCK.unreadSids = [];
      return resp({ ok: true, count: 0, unread: [], sids: [], hasMore: false, cleared: before });
    }
    if (u.indexOf('/api/pc/share-inbox') === 0) {
      if (/action=list/.test(u)) return resp({ ok: true, items: [], pending: null });
      if (/action=delete/.test(u)) return resp({ ok: true });
      if (/action=deeplink/.test(u)) return resp({ ok: true, pending: null });
      return resp({ ok: true, items: [], pending: null });
    }
    if (u.indexOf('/api/pc/share/list') === 0) return resp({ ok: true, count: window.__MOCK.shares.length, items: clone(window.__MOCK.shares) });
    if (u.indexOf('/api/pc/sync/live') === 0 || u.indexOf('/api/pc/resource') === 0) return resp({ ok: true, gpu: { used_mb: 1, total_mb: 8 }, ram: {}, queue: {}, mode: 'text' });
    if (u.indexOf('/api/pc/sync/tasks') === 0 || u.indexOf('/api/pc/tasks') === 0) return resp({ ok: true, tasks: [], items: [], counts: { all: 0, waiting: 0, running: 0, done: 0, failed: 0 }, ver: 't1' });
    if (u.indexOf('/api/pc/sync/brief') === 0) return resp({ ok: true, notModified: true, ver: 'b1' });
    if (u.indexOf('/api/pc/session/last') === 0) return resp({ ok: true, session: null, messages: [] });
    if (u.indexOf('/api/pc/outbox') === 0) return resp({ ok: true, items: [], total: 0 });
    if (u.indexOf('/api/pc/sessions') === 0) return resp({ ok: true, sessions: [] });
    return resp({ ok: true, items: [], count: 0 });
  };
})();`;

const HTML0 = fs.readFileSync(path.join(UI, 'index.html'), 'utf8');
const HTML = HTML0.replace('<script src="marked.min.js"></script>', '<script>\n' + BOOT + '\n</script>\n<script src="marked.min.js"></script>');
if (HTML === HTML0) { console.log('ERROR 无法向 index.html 注入 mock（缺 <script src="marked.min.js">）'); process.exit(2); }
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8', '.svg': 'image/svg+xml' };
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

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'wb-phone-fixes-'));
const child = spawn(EDGE, ['--headless=new', '--disable-gpu', '--no-sandbox', '--disable-extensions', '--no-first-run', '--disable-background-networking', '--mute-audio', '--remote-debugging-port=0', '--user-data-dir=' + path.join(tmp, 'prof'), 'about:blank'], { stdio: ['ignore', 'pipe', 'pipe'] });
let stderr = '', wsBrowser = '';
await new Promise((resolve, reject) => {
  const to = setTimeout(() => reject(new Error('DevTools 启动超时 ' + stderr.slice(-300))), 20000);
  child.stderr.on('data', (d) => { stderr += d; const m = /DevTools listening on (ws:\/\/\S+)/.exec(stderr); if (m && !wsBrowser) { wsBrowser = m[1]; clearTimeout(to); resolve(); } });
  child.on('exit', (c) => { clearTimeout(to); reject(new Error('Edge 退出 ' + c + ': ' + stderr.slice(-200))); });
});
const cdpPort = new URL(wsBrowser).port;
let pageWs = '';
for (let i = 0; i < 40 && !pageWs; i++) {
  try { const list = await (await fetch('http://127.0.0.1:' + cdpPort + '/json/list')).json(); const t = list.find((x) => x.type === 'page'); if (t) pageWs = t.webSocketDebuggerUrl; } catch (e) { /* retry */ }
  if (!pageWs) await sleep(150);
}
if (!pageWs) { console.log('ERROR 拿不到 page WebSocket'); process.exit(2); }
const ws = new WebSocket(pageWs);
await new Promise((res, rej) => { ws.addEventListener('open', () => res()); ws.addEventListener('error', () => rej(new Error('ws err'))); });
let id = 0; const pending = new Map();
ws.addEventListener('message', (ev) => { let m; try { m = JSON.parse(ev.data); } catch (e) { return; } if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); if (m.error) p.reject(new Error(m.error.message)); else p.resolve(m.result); } });
function send(method, params = {}) { const i = ++id; return new Promise((resolve, reject) => { pending.set(i, { resolve, reject }); ws.send(JSON.stringify({ id: i, method, params })); }); }
async function evalJs(expression) {
  const r = await Promise.race([
    send('Runtime.evaluate', { expression, awaitPromise: true, returnByValue: true, userGesture: true }),
    new Promise((_, rej) => setTimeout(() => rej(new Error('eval 超时（20s；页面内 Promise 可能永远不会 settle）')), 20000)),
  ]);
  if (r.exceptionDetails) throw new Error('eval exception: ' + String((r.exceptionDetails.exception && r.exceptionDetails.exception.description) || r.exceptionDetails.text || '').slice(0, 400));
  return r.result ? r.result.value : undefined;
}
async function waitFor(expr, timeout = 9000, interval = 80) { const t0 = Date.now(); let last = ''; while (Date.now() - t0 < timeout) { try { const v = await evalJs(expr); if (v) return v; } catch (e) { last = String(e.message || e); } await sleep(interval); } throw new Error('waitFor timeout: ' + expr.slice(0, 110) + ' last=' + last.slice(0, 120)); }
async function goto(url) { await send('Page.navigate', { url }); await waitFor("document.readyState === 'complete' && !!window.WBPC && !!window.WBMonitor", 15000); await sleep(250); }
await send('Page.enable');
await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
let fatal = null;
try {

/* ---- B1. 版本 + __wbBack ---- */
console.log('\n== B1. 页面内版本 / __wbBack 关 Sheet ==');
await goto(base + '/');
await waitFor("window.WBPC && WBPC.state.conn === 'ok'", 8000);
ok(await evalJs("WBPC.VERSION === '0.0.15' && window.WB_UI_BUILD === '2026-12-30.1'"), '页面内 WBPC.VERSION=0.0.15 / WB_UI_BUILD=2026-12-30.1', await evalJs("WBPC.VERSION + '/' + window.WB_UI_BUILD"));
ok(await evalJs("typeof window.__wbNet === 'function' && typeof window.__wbResume === 'function' && typeof window.__wbBack === 'function'"), 'window.__wbNet / __wbResume / __wbBack 均为函数');
await evalJs("document.getElementById('settingsBtn').click()"); await waitFor("!document.getElementById('settingsSheet').hidden", 3000);
ok(await evalJs("(function(){var r=window.__wbBack(); return r===true && document.getElementById('settingsSheet').hidden && document.getElementById('scrim').hidden;})()"), '__wbBack：设置 Sheet 打开时 → 关闭并返回 true（不退出 App）');
await evalJs("document.getElementById('sessMenuBtn').click()"); await waitFor("!document.getElementById('historySheet').hidden", 3000);
ok(await evalJs("(function(){var r=window.__wbBack(); return r===true && document.getElementById('historySheet').hidden && document.getElementById('scrim').hidden;})()"), '__wbBack：历史会话 Sheet 打开时 → 关闭并返回 true');
ok(await evalJs("window.__wbBack() === false"), '__wbBack：对话页无 Sheet 时返回 false（交原生退出）');
ok(await evalJs("(function(){window.__wbSetView('computer'); var r=window.__wbBack(); return r===true && WBPC.state.view==='chat';})()"), '__wbBack：电脑页 → 对话（既有顺序保留）');

/* ---- B2. __wbNet / __wbResume ---- */
console.log('\n== B2. __wbNet/__wbResume + online/offline 事件 ==');
const h0 = await evalJs("window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/handshake')===0}).length");
await evalJs("window.__wbNet('offline')"); await sleep(120);
const off = await evalJs("(function(){return {conn:WBPC.state.conn, kind:WBPC.state.errKind, err:WBPC.state.err, bar:!document.getElementById('offlineBar').hidden};})()");
ok(off.conn === 'fail' && off.kind === 'offline' && /设备网络已断开/.test(off.err) && off.bar === true, '__wbNet("offline") → conn=fail / errKind=offline / 「设备网络已断开」/ 离线横幅可见', JSON.stringify(off));
await evalJs("window.__wbNet('online')");
await waitFor("WBPC.state.conn === 'ok' && document.getElementById('offlineBar').hidden", 8000);
const h1 = await evalJs("window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/handshake')===0}).length");
ok(h1 > h0, '__wbNet("online") → 立即重新握手并回到已连接', h0 + '->' + h1);
await evalJs("window.dispatchEvent(new Event('offline'))"); await sleep(100);
ok(await evalJs("WBPC.state.conn === 'fail' && WBPC.state.errKind === 'offline'"), 'window offline 事件 → 立即翻离线（双保险）');
await evalJs("window.dispatchEvent(new Event('online'))"); await waitFor("WBPC.state.conn === 'ok'", 8000);
ok(true, 'window online 事件 → 自动重握手回已连接');
const r0 = await evalJs("window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/handshake')===0}).length");
await evalJs("window.__wbResume()"); await sleep(200);
const r1 = await evalJs("window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/handshake')===0}).length");
ok(r1 === r0, '__wbResume：hsAt 新鲜（<15s）时不重复握手', r0 + '->' + r1);
await evalJs("WBPC.state.hsAt = Date.now() - 60000; window.__wbResume();"); await sleep(400);
const r2 = await evalJs("window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/handshake')===0}).length");
ok(r2 > r0, '__wbResume：hsAt 超过 15s → 静默刷新握手', r0 + '->' + r2);

/* ---- B3. markdown ---- */
console.log('\n== B3. C.markdown：DOMPurify rel / 协议过滤 ==');
const md = await evalJs("WBPC.markdown('<a href=\"https://example.com\" target=\"_blank\">x</a> [y](mailto:a@b.c) [z](javascript:window.__pwn=1) [q](https://e.org/p)')");
ok(/rel="noopener noreferrer"/.test(md) && !/target=/.test(md), 'markdown：链接带 rel="noopener noreferrer" 且无 target', md);
ok(/href="https:\/\/e\.org\/p"/.test(md) && /href="mailto:a@b\.c"/.test(md), 'markdown：https 与 mailto 链接保留', md);
ok(!/javascript:/i.test(md), 'markdown：javascript: 链接被去掉', md);
const badHref = await evalJs("(function(){var h=WBPC.markdown('<a href=\"vbscript:x\">v</a> <a href=\"data:text/html,<script>1<\\/script>\">d</a>'); var d=document.createElement('div'); d.innerHTML=h; var a=d.querySelectorAll('a'); for (var i=0;i<a.length;i++) if (a[i].getAttribute('href')) return 'LEAK:'+a[i].getAttribute('href'); return 'ok';})()");
ok(badHref === 'ok', 'markdown：vbscript:/data:text/html 链接 href 被去除', badHref);

/* ---- B4. 分享 URL ---- */
console.log('\n== B4. 分享 URL 白名单（urlOf） ==');
await evalJs("document.querySelector('#bvNav [data-view=data]').click()"); await sleep(300);
await evalJs("document.getElementById('dataTabShare').click()");
await waitFor("document.querySelectorAll('#shareRoot [data-shr-id]').length === 4", 7000);
const hrefs = await evalJs("(function(){var out={};var rows=document.querySelectorAll('#shareRoot [data-shr-id]');for(var i=0;i<rows.length;i++){var r=rows[i];var a=r.querySelector('a.shr-btn--open');out[r.getAttribute('data-shr-id')]=a?a.getAttribute('href'):null;}return out;})()");
ok(hrefs.shr1 === 'https://example.com/f/shr1' && hrefs.shr2 === 'https://example.com/f/shr2', 'urlOf：外域 https 与协议相对 //host 的 url 均回落 https://example.com/f/<id>', JSON.stringify(hrefs));
ok(hrefs.shr3 === 'https://example.com/f/shr3' && hrefs.shr4 === '/f/shr4', 'urlOf：本站 https://example.com/f/… 与相对 /f/… 原样保留', JSON.stringify(hrefs));

/* ---- B5. 未读 ack ---- */
console.log('\n== B5. 未读：真实总数 + 单条已读 / 全部已读 ==');
await evalJs("document.querySelector('#bvNav [data-view=tasks]').click()");
await waitFor("!document.getElementById('tasksView').hidden", 4000);
await waitFor("!document.getElementById('tasksUnread').hidden && /54 条未读/.test(document.getElementById('tasksUnread').textContent)", 7000);
ok(await evalJs("/54 条未读/.test(document.getElementById('tasksUnread').textContent) && document.getElementById('navTasksBadge').textContent === '54'"), '未读头/底栏 badge 显示真实总数 54（旧 bug 为 20）', await evalJs("document.getElementById('tasksUnread').textContent.slice(0,60) + ' | badge=' + document.getElementById('navTasksBadge').textContent"));
await evalJs("document.querySelector('#tasksUnread [data-unread-toggle]').click()"); await sleep(200);
const expandedTxt = await evalJs("document.getElementById('tasksUnread').textContent") || '';
// pc-tasks.js UNREAD_SHOW=6：展开渲染前 6 条全文（T.unread 本身是前 20 条全文），页脚 = count(54) - shown(6) = 48。
ok(/还有 48 条未读/.test(expandedTxt), '展开：渲染 6 条全文 +「还有 48 条未读」(count - shown，54-6)', expandedTxt.replace(/\s+/g, ' ').slice(0, 160));
ok(await evalJs("document.querySelectorAll('#tasksUnread [data-unread-ack]').length === 7 && !!document.querySelector('#tasksUnread [data-unread-ack=\"all\"]')"), '展开态：1 个「全部已读」+ 6 个单条「已读」按钮', await evalJs("document.querySelectorAll('#tasksUnread [data-unread-ack]').length"));
await evalJs("document.querySelector('#tasksUnread [data-unread-ack=\"0\"]').click()");
await waitFor("window.__REQS.some(function(x){return x.u.indexOf('/api/pc/sync/unread?clear=1&sid=')===0})", 5000);
await sleep(400);
const single = await evalJs("(function(){var r=window.__REQS.filter(function(x){return x.u.indexOf('/api/pc/sync/unread?clear=1')===0});return {last:r.length?r[r.length-1].u:'', txt:document.getElementById('tasksUnread').textContent, badge:document.getElementById('navTasksBadge').textContent};})()");
ok(/clear=1&sid=s0/.test(single.last), '单条已读 → GET /api/pc/sync/unread?clear=1&sid=s0', single.last);
ok(/53 条未读/.test(single.txt) && single.badge === '53', '单条已读成功后本地 54→53、badge 同步 53', JSON.stringify({ badge: single.badge, txt: single.txt.slice(0, 40) }));
await evalJs("document.querySelector('#tasksUnread [data-unread-ack=\"all\"]').click()");
await waitFor("window.__REQS.some(function(x){return x.u === '/api/pc/sync/unread?clear=1'})", 5000);
await waitFor("document.getElementById('tasksUnread').hidden === true", 5000);
const afterAll = await evalJs("(function(){return {badgeHidden:document.getElementById('navTasksBadge').hidden, badgeTxt:document.getElementById('navTasksBadge').textContent, cache:localStorage.getItem('wb_unread_cache_v2')};})()");
ok(afterAll.badgeHidden === true && afterAll.badgeTxt === '' && /\"count\":0/.test(afterAll.cache || ''), '全部已读 → 请求 clear=1、未读区/badge 隐藏、本地缓存 count=0', JSON.stringify({ badgeHidden: afterAll.badgeHidden, badgeTxt: afterAll.badgeTxt, cache: String(afterAll.cache).slice(0, 80) }));
ok(await evalJs("window.__MOCK.unreadSids.length") === 0, 'mock 服务端未读列表清空（sids=0）');

/* ---- B6. SSE ---- */
console.log('\n== B6. WBPC.sse：尾行 flush / 空闲看门狗 / ping 重置 / 外部 abort ==');
const sseTail = await evalJs(`(async function(){
  var orig = window.fetch;
  function mk(text, close) { return function () { return Promise.resolve({ ok: true, status: 200, body: new ReadableStream({ start: function (c) { c.enqueue(new TextEncoder().encode(text)); if (close) setTimeout(function () { c.close(); }, 30); } }), text: function () { return Promise.resolve(''); } }); }; }
  var ev = [], done = 0, err = null;
  window.fetch = mk('data: {"t":"A"}\\n\\ndata: {"done":true}', true);
  try { await WBPC.sse('/x', {}, { onEvent: function (o) { ev.push(o); }, onDone: function () { done++; } }); } catch (e) { err = String(e && e.message); }
  window.fetch = orig;
  return { ev: ev, done: done, err: err };
})()`);
ok(sseTail.ev.length === 2 && sseTail.ev[0].t === 'A' && sseTail.ev[1].done === true && sseTail.done === 1, 'SSE 尾行 flush：最后一帧无换行也解出（A + done），onDone 恰好 1 次', JSON.stringify(sseTail));
const sseIdle = await evalJs(`(async function(){
  var orig = window.fetch;
  function mkStream(init, encode) {
    return new ReadableStream({ start: function (controller) {
      var signal = init && init.signal;
      if (signal) signal.addEventListener('abort', function () { try { controller.error(new DOMException('Aborted', 'AbortError')); } catch (e) { /* 已关闭 */ } });
      controller.enqueue(new TextEncoder().encode(encode));
    } });
  }
  window.fetch = function (url, init) {
    return Promise.resolve({ ok: true, status: 200, body: mkStream(init, ': ping\\n\\n'), text: function () { return Promise.resolve(''); } });
  };
  var ev = [], done = 0, err = null; var t0 = Date.now();
  try { await WBPC.sse('/x', {}, { onEvent: function (o) { ev.push(o); }, onDone: function () { done++; } }, null, { idleMs: 300 }); }
  catch (e) { err = { code: e && e.code, name: e && e.name, message: e && e.message }; }
  var ms = Date.now() - t0; window.fetch = orig;
  return { ev: ev.length, done: done, err: err, ms: ms };
})()`);
ok(sseIdle.err && sseIdle.err.code === 'E_STREAM_IDLE' && sseIdle.done === 0 && sseIdle.ms >= 250 && sseIdle.ms < 3000, 'SSE 空闲看门狗：ping 后无 chunk → 约 idleMs 后 abort，code=E_STREAM_IDLE，未误触发 onDone', JSON.stringify(sseIdle));
const ssePing = await evalJs(`(async function(){
  var orig = window.fetch;
  window.fetch = function () { return Promise.resolve({ ok: true, status: 200, body: new ReadableStream({ start: function (c) { var n = 0; var iv = setInterval(function () { n++; if (n <= 6) { c.enqueue(new TextEncoder().encode(': ping\\n\\n')); } else { clearInterval(iv); c.enqueue(new TextEncoder().encode('data: {"t":"ok"}\\n\\n')); c.close(); } }, 80); } }), text: function () { return Promise.resolve(''); } }); };
  var ev = [], done = 0, err = null;
  try { await WBPC.sse('/x', {}, { onEvent: function (o) { ev.push(o); }, onDone: function () { done++; } }, null, { idleMs: 250 }); } catch (e) { err = String(e && (e.code || e.message)); }
  window.fetch = orig;
  return { ev: ev.length, done: done, err: err };
})()`);
ok(ssePing.ev === 1 && ssePing.done === 1 && !ssePing.err, 'SSE 看门狗：持续 ping（间隔<idleMs）不断重置计时，正常收尾不误杀', JSON.stringify(ssePing));
const sseAbort = await evalJs(`(async function(){
  var orig = window.fetch;
  window.fetch = function (url, init) {
    return Promise.resolve({ ok: true, status: 200, body: new ReadableStream({ start: function (c) {
      var signal = init && init.signal;
      if (signal) signal.addEventListener('abort', function () { try { c.error(new DOMException('Aborted', 'AbortError')); } catch (e) { /* 已关闭 */ } });
      c.enqueue(new TextEncoder().encode(': ping\\n\\n'));
    } }), text: function () { return Promise.resolve(''); } });
  };
  var ac = new AbortController(); var err = null; setTimeout(function () { ac.abort(); }, 60);
  try { await WBPC.sse('/x', {}, {}, ac.signal, { idleMs: 5000 }); } catch (e) { err = { code: e && e.code, message: e && e.message }; }
  window.fetch = orig;
  return err;
})()`);
ok(sseAbort && sseAbort.code !== 'E_STREAM_IDLE', 'SSE 外部 signal abort（用户停止）不误报 E_STREAM_IDLE', JSON.stringify(sseAbort));

/* ---- B7. 未捕获 JS 错误 ---- */
const errs = await evalJs('window.__ERRS || []');
ok(errs.length === 0, '全程无未捕获 JS 错误', (errs || []).slice(0, 3).join(' | '));

} catch (e) {
  fatal = e;
  ok(false, '浏览器场景执行未抛异常（环境/页面错误）', String((e && e.stack) || e).slice(0, 400));
} finally {
  try { ws.close(); } catch (e) { /* ignore */ }
  try { server.close(); } catch (e) { /* ignore */ }
  try { child.kill(); } catch (e) { /* ignore */ }
  await sleep(150);
  try { fs.rmSync(tmp, { recursive: true, force: true }); } catch (e) { /* ignore */ }
}
console.log('\n==== phone-fixes 汇总：PASS ' + pass + ' / FAIL ' + fail + ' / SKIP ' + skipped + ' ====');
if (fail) { console.log('失败项：'); FAILED.forEach((x) => console.log(' - ' + x)); process.exit(1); }
if (fatal) process.exit(2);
process.exit(0);
