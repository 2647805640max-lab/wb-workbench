#!/usr/bin/env node
/* scripts/test_pc_monitor_20261228.mjs — 可复跑专项测试（2026-12-28，vc90）
 *
 * 用法：D:\nodejs\node.exe scripts\test_pc_monitor_20261228.mjs [--live] [--no-dom]
 *  1) Node vm 载入 pc-monitor.js 的纯函数（无 document 分支就是给这里用的）：白名单/格式化/状态机/采样环/SVG/缓存。
 *  1b) vc90 链路时序：X-WB-Resp-Ms / Server-Timing(cfRequestDuration/app/cfOrigin) / CF-Cache-Status 解析；
 *      缺失/非数字/非法头 → N/A/null；往返 ms 进入同一 60 点采样环 + sparkline('r')；dataHTML/buildView 渲染。
 *  2) Edge headless（系统 Edge + 本进程起的 127.0.0.1 HTTP harness + 真实 pc-monitor.js/css）跑两个 DOM 场景：
 *     stale：旧缓存 + fetch 失败 → 黄条；恢复 fetch（带响应头）→ 绿、值更新、SVG 出现、链路行显示；再切到无头 fetch → N/A；
 *            5s 自动轮询；Esc/遮罩关闭；关闭后停轮询；触摸目标 ≥44px。
 *     red  ：无缓存 + fetch 连续失败 → 骨架「读取中…」；第 3 次失败（~15s）→ 红条。
 *  3) --live：再拉一次真实 https://example.com/status.json 驱动 normalize/dataHTML（网络不可用记 SKIP，不算 FAIL）。
 *  静态：PcChat/LocalServer/全部 smali 不得再含 api.github.com / endpoint.json；PcChat 候选固定 example.com → backup.example.com；
 *        apktool.yml 90/0.0.9、pc-core.js C.VERSION=0.0.9。
 * 退出码：0=全过（允许 SKIP）；1=有 FAIL。fixture 是 2026-12-28 22:24:02 的线上真实快照（见 docs/PHONE-UI-20261228.md）。
 */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import os from 'node:os';
import http from 'node:http';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const UI = path.join(ROOT, '_phone_pull', 'wb_dec_vc87', 'assets', 'ui');
const MON_SRC = fs.readFileSync(path.join(UI, 'pc-monitor.js'), 'utf8');
const CSS_SRC = fs.readFileSync(path.join(UI, 'pc-monitor.css'), 'utf8');
const ARGS = new Set(process.argv.slice(2));

const FIXTURE = {
  ok: true, service: 'wb_api', version: '1.1.0', time: 1798467842.585043, time_local: '2026-12-28 22:24:02',
  started_at: 1798464073.9153256, uptime_sec: 3768, degraded: false,
  mode: { available: true, mode: 'text', label: '文本模式', switching: false, target: null, progress: 0 },
  model: { available: true, alias: 'qwen4-35b-a3b-custom-qwen4-35b-a3b-abliterated-ud-iq4-xs', name: 'trunk40-UD-IQ4_XS', quant: '', n_ctx: 131072, vision: true },
  services: { available: true, llm_up: true, comfy_up: false },
  health: { level: 'ok', text: '运行正常' },
  gpu: { available: true, used_mb: 7612, total_mb: 8188, free_mb: 576, pct: 93.0, temp_c: 46, util_pct: 23 },
  ram: { available: true, total_mb: 32387, used_mb: 26510, free_mb: 5877, pct: 81.9 },
  queue: { available: true, waiting: 0, running: 0, all: 418, done: 404, failed: 9, cancelled: 5 },
  jobs: { total: 30, running: 0 },
  links: { available: true, tailnet: true, public: true, tailnet_peers: 0, checked_at: 1798467795.8109756, checked_at_local: '2026-12-28 22:23:15' },
  qis: { available: true, ok: true, asOf: '2026-12-28', stale: false, count: 68 },
  model_switch: { active: false }
};

let pass = 0, fail = 0, skipped = 0;
const FAILED = [];
function ok(cond, name) {
  if (cond) { pass++; console.log('PASS ' + name); }
  else { fail++; FAILED.push(name); console.log('FAIL ' + name); }
}
function has(hay, needle, name) { ok(String(hay).indexOf(needle) >= 0, name + '（含「' + needle + '」）'); }
function lacks(hay, needle, name) { ok(String(hay).indexOf(needle) < 0, name + '（不含「' + needle + '」）'); }
const strip = (h) => String(h).replace(/<[^>]*>/g, ' ');

/* ============================ 1. 纯函数单测（Node vm，无 document） ============================ */
console.log('\n== 1. 纯函数单测 (vm, 无 document) ==');
const sandbox = { console };
sandbox.window = sandbox;
vm.createContext(sandbox);
vm.runInContext(MON_SRC, sandbox, { filename: 'pc-monitor.js' });
const I = sandbox.WBMonitor && sandbox.WBMonitor._internals;
ok(!!I, 'pc-monitor.js 在无 document 环境可加载并暴露 WBMonitor._internals');

const now = Date.parse('2026-12-28T22:30:00+08:00');
const snap = I.normalize(FIXTURE);
ok(snap.ok === true && snap.version === '1.1.0' && snap.uptime_sec === 3768, 'normalize 保留白名单标量');
ok(!('alias' in snap.model), 'normalize 丢弃 model.alias');
ok(!('started_at' in snap), 'normalize 丢弃 started_at');
ok(!('free_mb' in snap.gpu), 'normalize 丢弃 gpu.free_mb');
ok(!('service' in snap), 'normalize 丢弃 service 等未展示字段');
ok(I.healthInfo(snap).cls === 'ok' && I.healthInfo(snap).text === '运行正常', 'healthInfo ok → 绿「运行正常」');

/* 真实快照驱动渲染 */
const html = I.dataHTML(snap, [], now);
has(html, '7.4 / 8.0 GB', 'GPU used/total GB');
has(html, '93%', 'GPU 百分比');
has(html, '46°C', 'GPU 温度');
has(html, '利用率 23%', 'GPU 利用率');
has(html, '25.9 / 31.6 GB', 'RAM used/total GB');
has(html, '81.9%', 'RAM 百分比');
has(html, '空闲 5.7 GB', 'RAM 空闲 GB');
has(html, '执行 0 · 等待 0', '队列主值 running/waiting');
has(html, '累计 418 · 完成 404 · 失败 9 · 取消 5', '队列累计放在次行（不是待办）');
has(html, '后台任务 0 / 30', 'jobs running/total');
has(html, 'Tailscale 正常', 'links tailnet 徽章');
has(html, '公网 正常', 'links public 徽章');
has(html, '上次自检 22:23:15', 'links checked_at_local HH:MM:SS');
has(html, '（47 秒前）', 'links 相对时间用 payload.time − checked_at');
has(html, 'LLM 在线', 'services llm_up');
has(html, 'ComfyUI 未运行', 'services comfy_up=false → 未运行');
ok(/mon-chip--neutral">ComfyUI 未运行/.test(html), 'ComfyUI 未运行 → 中性灰而非红色');
has(html, '68 条', 'QIS 条数');
has(html, '数据日 12-28', 'QIS 数据日');
has(html, '未过期', 'QIS 非过期文案');
has(html, 'trunk40-UD-IQ4_XS', '模型短名');
has(html, '128K 上下文 · 视觉', '模型上下文/视觉');
has(html, '文本模式', '模式 label');
lacks(html, 'qwen4-35b-a3b-custom', '渲染不含 alias 长串');
lacks(html, 'undefined', '渲染不含 undefined');
lacks(html, 'NaN', '渲染不含 NaN');
ok((html.match(/mon-bar/g) || []).length === 2, 'GPU + RAM 两条进度条');

/* 缺失 / NaN / unavailable 降级 */
const bad = I.normalize({ ok: false, degraded: true, health: { level: 'warn', text: '风扇异常' }, gpu: { available: false }, ram: { available: true, used_mb: null, total_mb: NaN, pct: NaN }, queue: { available: false }, links: { available: false }, qis: { available: false }, services: { available: false }, mode: { available: false }, model: { available: false } });
const badHtml = I.dataHTML(bad, [], now);
has(badHtml, 'GPU 数据暂缺', 'GPU unavailable → 暂缺');
has(badHtml, '内存数据暂缺', 'RAM 数值缺失/NaN → 暂缺');
has(badHtml, '队列数据暂缺', '队列 unavailable → 暂缺');
has(badHtml, '链路未检测', 'links unavailable → 未检测');
has(badHtml, 'QIS 状态暂缺', 'QIS unavailable → 暂缺');
has(badHtml, '服务状态暂缺', 'services unavailable → 暂缺');
has(badHtml, '服务降级中', 'degraded → 降级提示');
lacks(badHtml, 'undefined', '缺失数据不含 undefined');
lacks(badHtml, 'NaN', '缺失数据不含 NaN');
ok(I.healthInfo(bad).cls === 'warn' && /降级/.test(I.healthInfo(bad).text), 'degraded → 药丸变黄并标「降级」');
ok(I.dataHTML(I.normalize({}), [], now).indexOf('undefined') < 0 && I.dataHTML(I.normalize({}), [], now).indexOf('NaN') < 0, '空 payload 不产生 undefined/NaN');
const qisStale = I.normalize({ ...FIXTURE, qis: { available: true, ok: true, asOf: '2026-12-27', stale: true, count: 68 } });
has(I.dataHTML(qisStale, [], now), '数据过期', 'QIS stale → 数据过期');
has(I.dataHTML(qisStale, [], now), '只当旧闻看', 'QIS stale → 提示旧闻');
ok(I.healthInfo(I.normalize({ ...FIXTURE, health: { level: 'error', text: '服务异常' } })).cls === 'err', 'health error → 红');
const xss = I.dataHTML(I.normalize({ ...FIXTURE, model: { available: true, name: '<img src=x onerror=alert(1)>', n_ctx: 1 } }), [], now);
has(xss, '&lt;img src=x onerror=alert(1)&gt;', '模型名 HTML 被转义');
lacks(xss, '<img src=x', '模型名不产生真实 <img> 标签');
const sw = I.normalize({ ...FIXTURE, mode: { available: true, mode: 'text', label: '文本模式', switching: true, target: 'image', progress: 42 } });
has(I.dataHTML(sw, [], now), '切换中 → image', 'mode.switching → 切换中 → target');
has(I.dataHTML(sw, [], now), '进度 42%', 'mode.switching → 进度');

/* 状态机：黄条 / 红条 / 恢复 */
const fresh = { snap, fetchedAt: now - 12000, openedAt: now - 20000, failures: 0, now, samples: [], err: '' };
const vFresh = I.buildView(fresh);
ok(vFresh.banner === null, '成功 12s → 无横幅');
ok(vFresh.pill.cls === 'ok', '成功 → 药丸绿');
has(vFresh.meta, '更新于 22:24:02', 'meta 用 payload time_local');
has(vFresh.meta, '已运行 1 小时 2 分钟', 'meta 含 uptime');
has(vFresh.meta, '每 5 秒刷新', 'meta 写明 5 秒轮询');
has(vFresh.footer, 'wb_api v1.1.0', 'footer 版本');
ok(vFresh.version === 'v1.1.0', 'buildView.version');

const vWarn = I.buildView({ ...fresh, fetchedAt: now - 31000 });
ok(vWarn.banner && vWarn.banner.level === 'warn', '上次成功 31s → 黄条');
has(vWarn.banner.text, '数据已过期，上次成功', '黄条文案');
ok(/\d{2}:\d{2}:\d{2}/.test(vWarn.banner.text), '黄条含上次 HH:MM:SS');
ok(vWarn.data.indexOf('7.4 / 8.0 GB') >= 0, '黄条时保留旧值（不空白）');

const vRedAge = I.buildView({ ...fresh, fetchedAt: now - 61000 });
ok(vRedAge.banner && vRedAge.banner.level === 'err', '上次成功 61s → 红条');
has(vRedAge.banner.text, '的旧数据', '红条注明旧数据时间');
ok(vRedAge.data.indexOf('7.4 / 8.0 GB') >= 0, '红条时仍保留旧值');

const vRedFails = I.buildView({ ...fresh, fetchedAt: now - 1000, failures: 3, err: '网络不可达（离线或跨域被拦截）' });
ok(vRedFails.banner && vRedFails.banner.level === 'err', '连续失败 3 次 → 红条（即使数据还新）');
has(vRedFails.banner.text, '无法读取电脑状态', '红条文案');
const vOneFail = I.buildView({ ...fresh, fetchedAt: now - 1000, failures: 1, err: 'HTTP 503' });
ok(vOneFail.banner === null, '失败 1 次且数据新鲜 → 不弹横幅');
has(vOneFail.meta, '刷新失败（第 1 次）', '失败 1 次 → meta 提示重试');
const vWait = I.buildView({ ...fresh, fetchedAt: now - 1000, failures: 1, retryAt: now + 4000, err: 'HTTP 503' });
has(vWait.meta, '4 秒后重试', 'meta 含退避倒计时');

const vCold = I.buildView({ snap: null, fetchedAt: 0, openedAt: now - 2000, failures: 0, now, samples: [] });
ok(vCold.banner === null && vCold.pill.cls === 'unknown', '冷启动读取中 → 无横幅 + 药丸未知');
has(vCold.data, '读取中…', '冷启动显示读取中');
ok((vCold.data.match(/mon-skel/g) || []).length >= 4, '冷启动 2×2 骨架');
const vColdFail = I.buildView({ snap: null, fetchedAt: 0, openedAt: now - 3000, failures: 1, now, samples: [], err: 'Failed to fetch' });
ok(vColdFail.banner && vColdFail.banner.level === 'warn', '冷启动首次失败 → 黄条（不是直接红）');
const vCold3 = I.buildView({ snap: null, fetchedAt: 0, openedAt: now - 16000, failures: 3, now, samples: [], err: 'Failed to fetch' });
ok(vCold3.banner && vCold3.banner.level === 'err', '冷启动失败 3 次 → 红条');
has(vCold3.banner.text, '已重试 3 次', '冷启动红条含重试次数');
const vCold60 = I.buildView({ snap: null, fetchedAt: 0, openedAt: now - 61000, failures: 1, now, samples: [], err: 'x' });
ok(vCold60.banner && vCold60.banner.level === 'err', '冷启动 >60s 即使只失败 1 次 → 红条');
const recovered = I.buildView({ ...fresh, fetchedAt: now, failures: 0, err: '' });
ok(recovered.banner === null && recovered.pill.cls === 'ok', '恢复成功后横幅消失、药丸恢复绿色');

ok(JSON.stringify(I.BACKOFF) === '[5000,10000,20000,30000,60000]', '退避序列 5→10→20→30→60s');
ok(I.POLL_MS === 5000 && I.TIMEOUT_MS === 8000 && I.STALE_MS === 30000 && I.FAIL_MS === 60000, '周期 5s / 超时 8s / 黄 30s / 红 60s 常量');
ok(I.SAMPLE_MAX === 60 && I.SAMPLE_WINDOW === 300000 && I.GAP_MS === 15000, '采样 60 点 / 5 分钟 / 断点 15s 常量');
ok(I.MON_URL === 'https://example.com/status.json' && I.PAGE_URL === 'https://example.com/status', '固定 URL 常量');
has(MON_SRC, "credentials: 'omit'", 'fetch 带 credentials: omit');
has(MON_SRC, "cache: 'no-store'", 'fetch 带 cache: no-store');
has(MON_SRC, "method: 'GET'", 'fetch 只做 GET');

/* 采样环 + SVG */
let samples = [];
for (let i = 0; i < 61; i++) samples = I.appendSample(samples, now - 300000 + i * 5000, 10 + (i % 50));
ok(samples.length === I.SAMPLE_MAX, 'appendSample 环形上限 60 点');
ok(samples[samples.length - 1].t === now - 300000 + 60 * 5000, 'appendSample 追加最新点');
ok(I.appendSample(samples, now, NaN).length === samples.length, 'NaN 采样不入队');
ok(I.appendSample(samples, now, null).length === samples.length, 'null 采样不入队');
const pruned = I.appendSample([{ t: now - 400000, u: 50 }, { t: now - 1000, u: 40 }], now, 30);
ok(pruned.length === 2 && pruned[0].t === now - 1000, 'appendSample 丢弃 5 分钟外的旧点');

const sp = I.sparkline(samples, 'u', { now, windowMs: 300000 });
ok(sp && sp.count === 60 && sp.segs === 1, '5 分钟满环 60 点 → 1 段（点间隔 5s ≤ 15s 不断开）');
ok(/<svg class="mon-spark" viewBox="0 0 240 44"/.test(sp.svg), '手写 SVG viewBox 240×44');
ok((sp.svg.match(/<polyline/g) || []).length === 1, '连续采样 → 1 条 polyline');
ok(sp.svg.indexOf('vector-effect="non-scaling-stroke"') > 0, 'polyline 用 non-scaling-stroke');
ok(sp.svg.indexOf('NaN') < 0 && sp.svg.indexOf('undefined') < 0, 'sparkline 无 NaN/undefined');
const spGap = I.sparkline([{ t: now - 60000, u: 10 }, { t: now - 55000, u: 20 }, { t: now - 20000, u: 30 }, { t: now - 15000, u: 40 }], 'u', { now, min: 0, max: 100 });
ok(spGap.segs === 2 && spGap.count === 4, '间隔 35s > 15s → 拆成 2 段（不跨缺口连线）');
ok((spGap.svg.match(/<polyline/g) || []).length === 2, '缺口 → 2 条 polyline');
const spY = I.sparkline([{ t: now - 300000, u: 100 }, { t: now - 295000, u: 50 }, { t: now - 290000, u: 0 }], 'u', { now, min: 0, max: 100 });
has(spY.svg, 'points="0.0,4.0 4.0,22.0 8.0,40.0"', 'Y 映射：100→顶 4、50→中 22、0→底 40；X 左端=5 分钟前');
const spOne = I.sparkline([{ t: now - 30000, u: 42 }], 'u', { now, min: 0, max: 100 });
ok(spOne && spOne.count === 1 && spOne.segs === 1 && /points="[^"]+ [^"]+"/.test(spOne.svg), '单点仍画一小段（不崩）');
ok(I.sparkline([], 'u', { now }) === null, '无采样 → null（渲染「该项暂缺」）');
ok(I.sparkline([{ t: now - 5000, u: NaN }, { t: now - 1000 }, { t: now - 400000, u: 50 }], 'u', { now }) === null, 'NaN/缺失/过期点全部过滤 → null');
const dataNoSamples = I.dataHTML(snap, [], now);
has(dataNoSamples, '该项暂缺（等待成功采样）', '无采样趋势显示「该项暂缺」');
has(dataNoSamples, '最近 5 分钟 · 5 秒采样', '趋势标签写明时间窗/频率');
has(dataNoSamples, '单位 %（纵轴 0–100）', '趋势标签写明单位');
const dataWithSamples = I.dataHTML(snap, spGap ? [{ t: now - 60000, u: 10 }, { t: now - 55000, u: 20 }, { t: now - 45000, u: 30 }] : [], now);
has(dataWithSamples, '采样 3/60', '有采样时显示点数');
ok(/<svg class="mon-spark"/.test(dataWithSamples), 'dataHTML 内嵌 sparkline SVG');

/* 缓存解析 */
const cache = I.parseCache({ v: 1, fetchedAt: now - 1000, data: FIXTURE, samples: [{ t: now - 5000, u: 50 }, { t: 'bad', u: 1 }, { t: now - 4000, u: NaN }, { t: now - 60000, u: 1 }].concat(Array.from({ length: 80 }, (_, k) => ({ t: now - 80000 - k, u: 1 }))) });
ok(cache && cache.fetchedAt === now - 1000, 'parseCache 接受 v1 缓存');
ok(cache.data && !('alias' in cache.data.model) && !('started_at' in cache.data), 'parseCache 再归一化：缓存里也不带 alias/started_at');
ok(cache.samples.length === 60 && cache.samples[0].t === now - 5000 && cache.samples[0].u === 50, 'parseCache 采样截到 60 且过滤坏点');
ok(cache.samples[1].t === now - 4000 && cache.samples[1].u === null, 'parseCache 的 NaN 值变 null（不崩）');
ok(I.parseCache({ v: 2, fetchedAt: now, data: FIXTURE }) === null, 'parseCache 拒绝未知版本');
ok(I.parseCache({ v: 1, fetchedAt: 0, data: FIXTURE }) === null, 'parseCache 拒绝无 fetchedAt');
ok(I.parseCache(null) === null && I.parseCache('x') === null, 'parseCache 拒绝损坏数据');

/* ============================ 1b. vc90 链路时序单测 ============================ */
console.log('\n== 1b. vc90 链路时序（响应头解析/降级/采样/趋势/渲染） ==');
const HG = (o) => ({ get: (k) => Object.prototype.hasOwnProperty.call(o, String(k).toLowerCase()) ? o[String(k).toLowerCase()] : null });
const nhFull = I.netHeaders(HG({ 'x-wb-resp-ms': '120.4', 'server-timing': 'cfCacheStatus;desc="DYNAMIC",cfEdge;dur=31,app;dur=120.4,cfRequestDuration;dur=118.2', 'cf-cache-status': 'dynamic' }), 380.6);
ok(nhFull.rttMs === 380.6, 'netHeaders：往返 ms 保留 performance.now 测量值');
ok(nhFull.originMs === 120.4 && nhFull.originSrc === 'x-wb-resp-ms', '源站优先 X-WB-Resp-Ms（压过 Server-Timing）');
ok(nhFull.cacheStatus === 'DYNAMIC', 'cf-cache-status 小写输入 → 大写 DYNAMIC');
const nhNoX = I.netHeaders(HG({ 'server-timing': 'cfRequestDuration;dur=98.5,cfOrigin;dur=150', 'cf-cache-status': 'HIT' }), 200);
ok(nhNoX.originMs === 98.5 && nhNoX.originSrc === 'server-timing:cfRequestDuration', '无 X-WB-Resp-Ms → Server-Timing cfRequestDuration');
const nhApp = I.netHeaders(HG({ 'server-timing': 'app;dur=77.7', 'cf-cache-status': 'MISS' }), 200);
ok(nhApp.originMs === 77.7 && nhApp.originSrc === 'server-timing:app', 'Server-Timing app;dur 兜底（后端 _timed 头）');
const nhCfo = I.netHeaders(HG({ 'server-timing': 'cfEdge;dur=31,cfOrigin;dur=698' }), 800);
ok(nhCfo.originMs === 698 && nhCfo.originSrc === 'server-timing:cfOrigin', '只有 CF 自带 cfOrigin 时用它当源站（现网 Server-Timing 形态）');
const nhNone = I.netHeaders(undefined, NaN);
ok(nhNone.rttMs === null && nhNone.originMs === null && nhNone.cacheStatus === '' && nhNone.originSrc === '', '无响应头 + rtt=NaN → 全部 null/空串（不产生 NaN）');
const nhBad = I.netHeaders(HG({ 'x-wb-resp-ms': 'NaN', 'server-timing': 'cfRequestDuration;dur=abc,app;dur=Infinity', 'cf-cache-status': '<script>' }), Infinity);
ok(nhBad.originMs === null && nhBad.cacheStatus === '' && nhBad.rttMs === null, '非数字头（NaN/abc/Infinity）忽略；非法缓存状态丢弃');
const nhEmpty = I.netHeaders({}, 12);
ok(nhEmpty.originMs === null && nhEmpty.cacheStatus === '' && nhEmpty.rttMs === 12, '空头对象不抛错');
const nhPlain = I.netHeaders({ 'X-WB-Resp-Ms': '12', 'CF-Cache-Status': 'bypass' }, 30);
ok(nhPlain.originMs === 12 && nhPlain.cacheStatus === 'BYPASS', '普通对象头（非 Headers）也大小写不敏感');
ok(I.parseMs(' 8 ') === 8 && I.parseMs('12.5') === 12.5 && I.parseMs(0) === 0, 'parseMs 接受合理数字');
ok(I.parseMs('12ms') === null && I.parseMs('') === null && I.parseMs(null) === null && I.parseMs(-1) === null && I.parseMs('NaN') === null && I.parseMs('Infinity') === null, 'parseMs 拒绝带单位/空/负/NaN/Infinity');
const stp = I.parseServerTiming('cfCacheStatus;desc="DYNAMIC",cfEdge;dur=31,app;dur="12.3"');
ok(stp.cfEdge === 31 && stp.app === 12.3 && !('cfCacheStatus' in stp), 'parseServerTiming 只收数值 dur（忽略 desc）');
ok(I.netLine({ rttMs: 380, originMs: 120, cacheStatus: 'DYNAMIC' }) === '链路：往返 380ms · 源站 120ms · CF 缓存 DYNAMIC', 'netLine 完整格式');
ok(I.netLine({ rttMs: 380.4, originMs: null, cacheStatus: '' }) === '链路：往返 380ms · 源站 N/A · CF 缓存 N/A', 'netLine 缺失头 → N/A（无 undefined/NaN）');
ok(I.netLine(null) === '链路：往返 N/A · 源站 N/A · CF 缓存 N/A', 'netLine(null) 也安全');
const vNet = I.buildView({ ...fresh, snap: I.normalize(FIXTURE), net: nhFull });
has(vNet.net, '链路：往返 381ms · 源站 120.4ms · CF 缓存 DYNAMIC', 'buildView.net 生成链路行');
ok(vNet.data.indexOf('链路往返趋势') >= 0 && vNet.data.indexOf('当前 381ms') >= 0, 'dataHTML 渲染往返趋势卡片 + 当前值');
const vNoNet = I.buildView({ ...fresh, snap: I.normalize(FIXTURE) });
ok(vNoNet.net === '', '无 net 时 buildView.net 为空串（DOM 隐藏该行）');
/* 合并采样环：u 与 r 同一 60 点 */
let rs = [];
rs = I.appendSample(rs, now - 10000, 23, 380);
ok(rs.length === 1 && rs[0].u === 23 && rs[0].r === 380, 'appendSample 第 4 参 rtt 入同一采样点');
rs = I.appendSample(rs, now - 5000, NaN, 420.5);
ok(rs.length === 2 && rs[1].u === null && rs[1].r === 420.5, 'GPU 缺失但 rtt 有效 → 仍入队（u=null, r 有效）');
ok(I.appendSample(rs, now, NaN, NaN).length === 2, 'u 与 rtt 都 NaN → 不入队');
let rs61 = [];
for (let i = 0; i < 61; i++) rs61 = I.appendSample(rs61, now - 300000 + i * 5000, 10, 200 + i);
ok(rs61.length === 60 && rs61[rs61.length - 1].r === 260 && rs61[0].r === 201, '带 rtt 的采样环仍截到 60 点、保留最新');
const spR = I.sparkline(rs61, 'r', { now: now - 300000 + 60 * 5000, min: 0, label: '链路往返 ms' });
ok(spR && spR.count === 60 && spR.segs === 1 && spR.hi === 300 && /链路往返 ms/.test(spR.svg), 'sparkline key=r：自动纵轴上限 300ms、标签含单位');
ok(spR.svg.indexOf('NaN') < 0 && spR.svg.indexOf('undefined') < 0, '往返趋势 SVG 无 NaN/undefined');
const rsMixed = I.appendSample([], now, 50, null);
ok(rsMixed.length === 1 && rsMixed[0].u === 50 && !('r' in rsMixed[0]), '只有 GPU 采样时不写 r 字段（兼容 vc89 缓存）');
const dNoR = I.dataHTML(snap, [{ t: now - 8000, u: 20 }, { t: now - 4000, u: 30 }], now, null);
has(dNoR, '链路往返趋势', '无往返采样仍渲染卡片');
has(dNoR, '当前 N/A', '无往返采样 → 当前 N/A');
lacks(dNoR, 'NaN', '无往返采样不含 NaN');
const dR = I.dataHTML(snap, rs, now, { rttMs: 380, originMs: 120, cacheStatus: 'DYNAMIC' });
has(dR, '采样 2/60', '往返趋势复用 60 点计数');
has(dR, '纵轴 0–500ms', '往返趋势写明纵轴上限（rtt max 420.5 → 500ms）');
has(dR, '当前 380ms', '当前值来自本次 fetch 测量');
const cacheR = I.parseCache({ v: 1, fetchedAt: now, data: FIXTURE, samples: [{ t: now - 1000, u: 20, r: 333.3 }, { t: now - 2000, u: 21, r: 'NaN' }] });
ok(cacheR.samples[0].r === 333.3 && cacheR.samples[1].r === null, 'parseCache 保留 r 并把坏 r 归一为 null');

/* 静态/隔离检查 */
console.log('\n== 静态检查 ==');
const INDEX = fs.readFileSync(path.join(UI, 'index.html'), 'utf8');
const TASKS = fs.readFileSync(path.join(UI, 'pc-tasks.js'), 'utf8');
const CHAT = fs.readFileSync(path.join(UI, 'pc-chat.js'), 'utf8');
const FILES = fs.readFileSync(path.join(UI, 'pc-files.js'), 'utf8');
const BRIEF = fs.readFileSync(path.join(UI, 'pc-brief.js'), 'utf8');
const CORE = fs.readFileSync(path.join(UI, 'pc-core.js'), 'utf8');
const APKTOOL = fs.readFileSync(path.join(ROOT, '_phone_pull', 'wb_dec_vc87', 'apktool.yml'), 'utf8');
has(INDEX, '<link rel="stylesheet" href="pc-monitor.css">', 'index 引用 pc-monitor.css');
has(INDEX, '<script src="pc-monitor.js"></script>', 'index 引用 pc-monitor.js');
ok(INDEX.indexOf('pc-polish.css') < INDEX.indexOf('pc-monitor.css'), 'pc-monitor.css 在 pc-polish.css 之后（样式表末尾）');
ok(INDEX.indexOf('pc-files.js') < INDEX.indexOf('pc-monitor.js') && INDEX.indexOf('pc-monitor.js') < INDEX.indexOf('</body>'), 'pc-monitor.js 在 pc-files.js 之后');
const syms = ['i-cpu', 'i-gauge', 'i-thermometer', 'i-activity', 'i-wifi', 'i-server', 'i-external'];
ok(syms.every((s) => INDEX.indexOf('<symbol id="' + s + '"') > 0), 'index sprite 追加 7 个 Lucide symbol');
has(INDEX, 'Lucide 图标子集', 'index 保留 Lucide 来源/许可注释');
lacks(INDEX, 'Content-Security-Policy', 'index 无 CSP meta（无需放行 connect-src）');
ok(/id="taskRes"[^>]*role="button"[^>]*tabindex="0"[^>]*aria-haspopup="dialog"[^>]*aria-label="查看电脑状态/.test(TASKS), 'pc-tasks.js：#taskRes 加 role/tabindex/aria-haspopup/aria-label');
has(FILES, 'var OFFVIEW_EVERY = 6;', 'pc-files.js：off-view 轻量检查间隔 6 tick=48s');
has(FILES, 'if (S.visible) { tickN = 0; refresh(false); return; }', 'pc-files.js：tick 按 S.visible 门控');
ok(/S\.visible\) \{ tickN = 0; refresh\(false\); return; \}\s*if \(tickN % OFFVIEW_EVERY === 0\) refresh\(false\)/.test(FILES), 'pc-files.js：不可见时仅降频增量检查（保留红点）');
has(FILES, 'handleSeen(items)', 'pc-files.js：红点/通知 handleSeen 仍在');
has(FILES, 'showDot(true)', 'pc-files.js：#filesDot 红点逻辑仍在');
has(CHAT, 'var UPLOAD_CHUNK_TIMEOUT_MS = 60000;', 'pc-chat.js：单块 60s 超时');
has(CHAT, 'var UPLOAD_CHUNK_RETRY_DELAYS = [500, 1500];', 'pc-chat.js：块级重试 2 次（0.5s/1.5s）');
has(CHAT, 'new AbortController()', 'pc-chat.js：AbortController');
has(CHAT, 'e.retryable === false', 'pc-chat.js：不可重试错误不重试');
has(CHAT, 'att.cancelled', 'pc-chat.js：取消/失效不重试');
has(CHAT, 'attempts > UPLOAD_CHUNK_RETRY_DELAYS.length', 'pc-chat.js：总 3 次尝试上限');
has(CHAT, 'att._missing = (att._missing || []).filter', 'pc-chat.js：成功后从 _missing 移除（续传逻辑保留）');
has(BRIEF, 'news && d.news.generatedAt', 'pc-brief.js：用 news.generatedAt');
has(BRIEF, 'd.trending && d.trending.generatedAt', 'pc-brief.js：用 trending.generatedAt');
has(BRIEF, '缓存 · 可能过期', 'pc-brief.js：过期时显示「缓存 · 可能过期」');
has(BRIEF, 'br-stale', 'pc-brief.js：过期提示条');
lacks(BRIEF, "meta.textContent = '更新于 ' + fmtTime()", 'pc-brief.js：不再用当前时间冒充更新于');
has(CORE, "C.VERSION = '0.0.10'", 'pc-core.js：C.VERSION=0.0.10（vc91，原 vc90 断言随版本升）');
ok(CORE.indexOf("global.WB_UI_BUILD = '2026-12-29.") >= 0, 'pc-core.js：WB_UI_BUILD=2026-12-29.x（vc91）');
has(APKTOOL, 'versionCode: 91', 'apktool.yml：versionCode 91（vc91）');
has(APKTOOL, 'versionName: 0.0.10', 'apktool.yml：versionName 0.0.10（vc91）');
has(MON_SRC, 'performance.now', 'pc-monitor.js：往返用 performance.now 测量');
has(MON_SRC, "'x-wb-resp-ms'", 'pc-monitor.js：读取 x-wb-resp-ms');
has(MON_SRC, "'server-timing'", 'pc-monitor.js：读取 server-timing');
has(MON_SRC, "'cf-cache-status'", 'pc-monitor.js：读取 cf-cache-status');
has(MON_SRC, "'cfRequestDuration'", 'pc-monitor.js：Server-Timing 解析 cfRequestDuration');
has(MON_SRC, '手机→CF→PC 总往返', 'pc-monitor.js：注明往返口径（fetch 发起→响应头到达）');

/* vc90 原生侧静态断言：去 GitHub 发现 + 候选固定 */
const DEC = path.join(ROOT, '_phone_pull', 'wb_dec_vc87');
const PCCHAT = fs.readFileSync(path.join(DEC, 'smali', 'com', 'local', 'workbench', 'PcChat.smali'), 'utf8');
const LOCALSERVER = fs.readFileSync(path.join(DEC, 'smali', 'com', 'local', 'workbench', 'LocalServer.smali'), 'utf8');
lacks(PCCHAT, 'api.github.com', 'PcChat.smali 不再访问 GitHub API');
lacks(PCCHAT, 'endpoint.json', 'PcChat.smali 不再引用 endpoint.json');
lacks(PCCHAT.toLowerCase(), 'github', 'PcChat.smali 无任何 github 痕迹');
lacks(PCCHAT.toLowerCase(), 'tailscale', 'PcChat.smali 无旧 tailscale 候选/文案');
lacks(PCCHAT.toLowerCase(), 'plain-ip', 'PcChat.smali 无旧 plain-ip 候选');
lacks(PCCHAT, 'DISCOVER_URL', 'PcChat.smali 移除 DISCOVER_URL 字段');
lacks(LOCALSERVER, 'api.github.com', 'LocalServer.smali 不含 api.github.com');
lacks(LOCALSERVER, 'endpoint.json', 'LocalServer.smali 不含 endpoint.json');
lacks(LOCALSERVER.toLowerCase(), 'tailscale', 'LocalServer.smali 无 tailscale 候选');
lacks(LOCALSERVER.toLowerCase(), 'plain-ip', 'LocalServer.smali 无 plain-ip 候选');
const fcStart = PCCHAT.indexOf('.method private static fetchCandidates');
const fcBody = fcStart >= 0 ? PCCHAT.slice(fcStart, PCCHAT.indexOf('.end method', fcStart)) : '';
ok(fcStart >= 0, 'PcChat.smali 仍有 fetchCandidates()（保留候选获取入口）');
lacks(fcBody, 'java/net/URL', 'fetchCandidates 不再构造 URL / 发网络请求');
lacks(fcBody, 'HttpURLConnection', 'fetchCandidates 不再用 HttpURLConnection');
ok(fcBody.indexOf('"https://example.com"') > 0 && fcBody.indexOf('"https://backup.example.com"') > fcBody.indexOf('"https://example.com"'), 'fetchCandidates 固定顺序：example.com → backup.example.com（主优先）');
ok((PCCHAT.match(/"https:\/\/wb\.club"/g) || []).length === 2, 'PcChat.smali 主 base 2 处（DEF_BASE / fetchCandidates；load 默认由 vc91 安全收口去掉），无端口');
ok((PCCHAT.match(/"https:\/\/backup\.wb\.club"/g) || []).length === 1, 'PcChat.smali backup 只出现在候选列表 1 处');
const cbStart = PCCHAT.indexOf('.method static chooseBase');
const cbBody = cbStart >= 0 ? PCCHAT.slice(cbStart, PCCHAT.indexOf('.end method', cbStart)) : '';
ok(cbStart >= 0, 'PcChat.smali 仍有 chooseBase()');
lacks(cbBody, 'PcPrefs;->lastBase', 'chooseBase 不再把 PcPrefs.lastBase 回注候选（旧 plain-ip 残留）');
lacks(cbBody, 'trimBase', 'chooseBase 不再优先探测配置里的旧 base');
has(cbBody, 'probeHealth', 'chooseBase 保留逐候选 /api/health 探测');
has(cbBody, 'candidates', 'chooseBase 仍通过 candidates() 获取候选列表');
has(cbBody, 'sChosenBase', 'chooseBase 保留命中缓存（sChosenBase / sBaseAt）');
has(PCCHAT, 'invalidateBase', 'PcChat 保留 invalidateBase（失败后清缓存重试/回退机制）');
/* 全部 smali：不得再有指向 wb-bridge/endpoint.json 的 GitHub 发现链 */
const smaliHits = [];
for (const d of ['smali', 'smali_classes2', 'smali_classes3', 'smali_classes4']) {
  const p = path.join(DEC, d);
  if (!fs.existsSync(p)) continue;
  for (const f of fs.readdirSync(p, { recursive: true })) {
    const n = String(f);
    if (!n.endsWith('.smali')) continue;
    const s = fs.readFileSync(path.join(p, n), 'utf8');
    if (s.indexOf('api.github.com') >= 0 || s.indexOf('wb-bridge/contents') >= 0) smaliHits.push(d + '/' + n);
  }
}
ok(smaliHits.length === 0, '全部 smali 无 api.github.com / wb-bridge/contents 引用（实际命中 ' + smaliHits.length + ' 个文件）');
ok(CSS_SRC.replace(/\/\*[\s\S]*?\*\//g, '').indexOf('!important') < 0, 'pc-monitor.css 无 !important');
ok(!/(^|[\s,}])(html|body|\*|button|a|div|span|section)\s*[{,]/.test(CSS_SRC.replace(/\/\*[\s\S]*?\*\//g, '')), 'pc-monitor.css 无全局元素选择器');
ok(!/(cdn|unpkg|jsdelivr|googleapis|gstatic)/i.test(MON_SRC.replace(/\/\*[\s\S]*?\*\//g, '')), 'pc-monitor.js 无外部 CDN/字体引用');
lacks(INDEX.slice(INDEX.indexOf('pc-monitor.css') - 200), 'googleapis', 'index 新增部分无外部 CDN');

/* ============================ 2. Edge headless DOM harness ============================ */
function harnessHTML(caseName) {
  const isStale = caseName === 'stale';
  return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>mon-harness-' + caseName + '</title>' +
    '<link rel="stylesheet" href="/pc-monitor.css"></head><body>' +
    '<div id="taskRes" role="button" tabindex="0" aria-haspopup="dialog" aria-label="查看电脑状态"><span>显存 7.4 / 8.0 GB · 内存空闲 5.7 GB</span></div>' +
    '<pre id="testout">PENDING</pre>' +
    '<script>\n' +
    'window.WBPC = { state: { conn: "ok" }, esc: function (s) { return String(s == null ? "" : s).replace(/[&<>"\']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", "\\"": "&quot;", "\'": "&#39;" }[c]; }); }, icon: function (name) { return \'<svg class="icon"><use href="#i-\' + name + \'"></use></svg>\'; } };\n' +
    'window.__FIXTURE = ' + JSON.stringify(FIXTURE) + ';\n' +
    'window.__FAIL = true;\n' +
    'window.__HEAD = true;\n' +
    'window.__FETCHES = 0;\n' +
    'window.fetch = function (url, init) { window.__FETCHES++; if (window.__FAIL) return Promise.reject(new Error("Failed to fetch")); var r = { ok: true, status: 200, json: function () { return Promise.resolve(window.__FIXTURE); } }; if (window.__HEAD) r.headers = { get: function (k) { var h = { "x-wb-resp-ms": "120.0", "server-timing": "cfRequestDuration;dur=118.2,cfEdge;dur=31", "cf-cache-status": "DYNAMIC" }; return h[String(k).toLowerCase()] || null; } }; return Promise.resolve(r); };\n' +
    'try { localStorage.removeItem("wb_mon_1"); if (' + (isStale ? 'true' : 'false') + ') localStorage.setItem("wb_mon_1", JSON.stringify({ v: 1, fetchedAt: Date.now() - 45000, data: window.__FIXTURE, samples: [{ t: Date.now() - 60000, u: 10 }, { t: Date.now() - 55000, u: 20 }, { t: Date.now() - 45000, u: 30 }] })); } catch (e) {}\n' +
    '</script>\n' +
    '<script src="/pc-monitor.js"></script>\n' +
    '<script>\n' +
    '(async function () {\n' +
    '  var out = [];\n' +
    '  function ok(c, n) { out.push((c ? "PASS " : "FAIL ") + n); }\n' +
    '  function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }\n' +
    '  function txt(id) { var e = document.getElementById(id); return e ? e.textContent : ""; }\n' +
    '  function all() { var s = document.getElementById("monSheet"); return s ? s.textContent : ""; }\n' +
    '  try {\n' +
    '    if (document.readyState !== "complete") await new Promise(function (r) { window.addEventListener("load", r); });\n' +
    '    ok(!!window.WBMonitor, "WBMonitor 已挂载");\n' +
    '    var sheet = document.getElementById("monSheet");\n' +
    '    ok(!!sheet && sheet.hidden === true, "打开前 Sheet 已创建且 hidden");\n' +
    '    ok(sheet.getAttribute("role") === "dialog" && sheet.getAttribute("aria-modal") === "true" && sheet.getAttribute("aria-labelledby") === "monTitle", "Sheet role=dialog / aria-modal / aria-labelledby");\n' +
    '    ok(document.getElementById("monStatusLink").getAttribute("href") === "https://example.com/status" && !document.getElementById("monStatusLink").hasAttribute("target"), "完整状态页是普通 <a href>（无 target=_blank）");\n' +
    (isStale
      ? '    document.getElementById("taskRes").click();\n' +
        '    ok(window.WBMonitor.isOpen() === true && sheet.hidden === false, "#taskRes 点击打开 Sheet");\n' +
        '    ok(document.body.classList.contains("mon-open"), "打开时 body.mon-open（滚动锁定）");\n' +
        '    await sleep(250);\n' +
        '    var data1 = txt("monData");\n' +
        '    ok(data1.indexOf("7.4 / 8.0 GB") >= 0 && data1.indexOf("93%") >= 0, "缓存先渲染：GPU 值可见");\n' +
        '    ok(data1.indexOf("25.9 / 31.6 GB") >= 0 && data1.indexOf("81.9%") >= 0, "RAM 值可见");\n' +
        '    ok(data1.indexOf("执行 0 · 等待 0") >= 0 && data1.indexOf("累计 418 · 完成 404 · 失败 9 · 取消 5") >= 0, "队列 running/waiting 主值 + 累计次行");\n' +
        '    ok(data1.indexOf("Tailscale 正常") >= 0 && data1.indexOf("公网 正常") >= 0 && data1.indexOf("上次自检 22:23:15") >= 0, "links 徽章 + 自检时间");\n' +
        '    ok(data1.indexOf("68 条") >= 0 && data1.indexOf("数据日 12-28") >= 0 && data1.indexOf("未过期") >= 0, "QIS 值");\n' +
        '    ok(data1.indexOf("LLM 在线") >= 0 && data1.indexOf("ComfyUI 未运行") >= 0, "services 徽章");\n' +
        '    ok(document.querySelectorAll("#monData .mon-bar").length === 2, "两条进度条");\n' +
        '    var banner = document.getElementById("monBanner");\n' +
        '    ok(banner.hidden === false && banner.className.indexOf("mon-banner--warn") >= 0 && banner.textContent.indexOf("数据已过期，上次成功") >= 0, "旧缓存 45s + 失败 → 黄条（过期）");\n' +
        '    ok(/\\d{2}:\\d{2}:\\d{2}/.test(banner.textContent), "黄条含上次成功 HH:MM:SS");\n' +
        '    ok(txt("monPill") === "运行正常" && document.getElementById("monPill").className.indexOf("mon-pill--ok") >= 0, "药丸：运行正常/绿");\n' +
        '    ok(txt("monMeta").indexOf("已运行 1 小时 2 分钟") >= 0 && txt("monMeta").indexOf("每 5 秒刷新") >= 0, "meta 含 uptime 与 5s 刷新说明");\n' +
        '    ok(txt("monFoot").indexOf("wb_api v1.1.0") >= 0 && txt("monVer") === "v1.1.0", "版本 v1.1.0 显示在头部/底部");\n' +
        '    ok(all().indexOf("undefined") < 0 && all().indexOf("NaN") < 0 && sheet.innerHTML.indexOf("undefined") < 0, "Sheet 文本无 undefined/NaN");\n' +
        '    ok(sheet.innerHTML.indexOf("qwen4-35b-a3b-custom") < 0, "DOM 不出现 alias 长串");\n' +
        '    ok(all().indexOf("trunk40-UD-IQ4_XS") >= 0 && all().indexOf("128K 上下文") >= 0, "模型短名/上下文");\n' +
        '    ok(document.getElementById("monData").querySelectorAll("svg.mon-spark").length === 1, "缓存里的 3 个采样画出 1 条趋势线");\n' +
        '    ok(document.getElementById("monNet").hidden === true && txt("monNet") === "", "尚未成功 fetch → 链路行隐藏（不显示空值/N/A）");\n' +
        '    var cw = getComputedStyle(document.getElementById("monClose"));\n' +
        '    ok(cw.width === "44px" && cw.height === "44px", "关闭按钮触控目标 44×44");\n' +
        '    ok(document.getElementById("monRetry").getBoundingClientRect().height >= 44 && document.getElementById("monStatusLink").getBoundingClientRect().height >= 44, "底部按钮高度 ≥44px");\n' +
        '    var f0 = window.__FETCHES;\n' +
        '    ok(f0 >= 1, "打开立即 fetch 一次");\n' +
        '    window.__FAIL = false;\n' +
        '    window.WBMonitor.refresh();\n' +
        '    await sleep(250);\n' +
        '    ok(banner.hidden === true, "恢复成功后横幅消失");\n' +
        '    ok(txt("monMeta").indexOf("更新于 22:24:02") >= 0 && txt("monMeta").indexOf("刷新失败") < 0, "meta 更新为 payload time_local 且无失败提示");\n' +
        '    ok(sheet.getAttribute("data-status") === null, "data-status 清除");\n' +
        '    ok(txt("monData").indexOf("7.4 / 8.0 GB") >= 0, "恢复后保留/刷新 GPU 值");\n' +
        '    ok(document.querySelectorAll("#monData svg.mon-spark polyline").length >= 1, "恢复后趋势线存在（polyline）");\n' +
        '    ok(document.getElementById("monNet").hidden === false && /^链路：往返 \\d+ms · 源站 120ms · CF 缓存 DYNAMIC$/.test(txt("monNet")), "恢复后顶部显示 链路：往返 Nms · 源站 120ms · CF 缓存 DYNAMIC");\n' +
        '    ok(document.querySelectorAll("#monData svg.mon-spark").length === 2, "GPU 趋势 + 链路往返趋势 两张手写 SVG（复用 sparkline）");\n' +
        '    ok(txt("monData").indexOf("链路往返趋势") >= 0 && /当前 \\d+ms/.test(txt("monData")) && txt("monData").indexOf("采样 1/60") >= 0, "往返趋势卡片：当前值 + 采样 1/60");\n' +
        '    ok(sheet.innerHTML.indexOf("undefined") < 0 && sheet.innerHTML.indexOf("NaN") < 0, "带响应头渲染无 undefined/NaN");\n' +
        '    var c2 = JSON.parse(localStorage.getItem("wb_mon_1"));\n' +
        '    ok(c2 && c2.v === 1 && c2.samples.length === 4 && c2.fetchedAt > 0, "成功后写 localStorage 缓存（4 个采样点）");\n' +
        '    ok(c2 && c2.data.model && !("alias" in c2.data.model), "缓存只存白名单（无 alias）");\n' +
        '    ok(c2 && c2.samples.length === 4 && c2.samples[3].r !== undefined && c2.samples[3].r !== null, "缓存样本带往返 r（GPU 与 RTT 同环）");\n' +
        '    window.__HEAD = false; window.WBMonitor.refresh(); await sleep(250);\n' +
        '    ok(document.getElementById("monNet").hidden === false && txt("monNet").indexOf("源站 N/A") >= 0 && txt("monNet").indexOf("CF 缓存 N/A") >= 0 && /往返 \\d+ms/.test(txt("monNet")), "无响应头 fetch → 往返仍显示、源站 N/A、CF 缓存 N/A");\n' +
        '    ok(txt("monData").indexOf("undefined") < 0 && txt("monData").indexOf("NaN") < 0 && txt("monNet").indexOf("undefined") < 0 && txt("monNet").indexOf("NaN") < 0, "缺头渲染无 undefined/NaN");\n' +
        '    window.__HEAD = true;\n' +
        '    await sleep(5600);\n' +
        '    ok(window.__FETCHES > f0 + 1, "5s 后自动轮询（fetch 次数增加）");\n' +
        '    document.getElementById("monBody").scrollTop = 100;\n' +
        '    document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));\n' +
        '    ok(sheet.hidden === true && !document.body.classList.contains("mon-open") && window.WBMonitor.isOpen() === false, "Esc 关闭并解除 body.mon-open");\n' +
        '    var f1 = window.__FETCHES;\n' +
        '    await sleep(5800);\n' +
        '    ok(window.__FETCHES === f1, "关闭后停止轮询（5.8s 内无新 fetch）");\n' +
        '    document.getElementById("taskRes").dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", bubbles: true }));\n' +
        '    ok(window.WBMonitor.isOpen() === true && sheet.hidden === false, "#taskRes 键盘 Enter 打开 Sheet");\n' +
        '    ok(document.getElementById("monBody").scrollTop === 0, "重新打开时滚动回到顶部");\n' +
        '    await sleep(200);\n' +
        '    document.getElementById("monScrim").click();\n' +
        '    ok(sheet.hidden === true && window.WBMonitor.isOpen() === false, "点击遮罩关闭");\n' +
        '    document.getElementById("taskRes").click();\n' +
        '    await sleep(100);\n' +
        '    document.getElementById("monClose").click();\n' +
        '    ok(sheet.hidden === true, "× 关闭按钮关闭");\n'
      : '    document.getElementById("taskRes").click();\n' +
        '    ok(window.WBMonitor.isOpen() === true && sheet.hidden === false, "#taskRes 点击打开 Sheet");\n' +
        '    await sleep(300);\n' +
        '    var banner = document.getElementById("monBanner");\n' +
        '    ok(txt("monData").indexOf("读取中…") >= 0 && document.querySelectorAll("#monData .mon-skel").length === 4, "冷启动：骨架 + 读取中…");\n' +
        '    ok(banner.hidden === false && banner.className.indexOf("mon-banner--warn") >= 0 && banner.textContent.indexOf("暂时读不到电脑状态") >= 0, "首次失败（无数据）→ 黄条提示重试");\n' +
        '    ok(all().indexOf("undefined") < 0 && all().indexOf("NaN") < 0, "失败态无 undefined/NaN");\n' +
        '    await sleep(5200);\n' +
        '    ok(banner.className.indexOf("mon-banner--warn") >= 0, "第 2 次失败（~5s）仍黄条、退避 10s");\n' +
        '    await sleep(10100);\n' +
        '    ok(banner.hidden === false && banner.className.indexOf("mon-banner--err") >= 0 && banner.textContent.indexOf("无法读取电脑状态") >= 0, "第 3 次连续失败（~15s）→ 红条");\n' +
        '    ok(banner.textContent.indexOf("已重试 3 次") >= 0, "红条含重试次数 3");\n' +
        '    ok(txt("monPill") === "读取中…" && document.querySelectorAll("#monData .mon-skel").length === 4, "从未成功时仍保留读取中骨架");\n' +
        '    ok(document.getElementById("monMeta").textContent.indexOf("刷新失败（第 3 次）") >= 0, "meta 显示失败次数/重试倒计时");\n' +
        '    ok(window.__FETCHES === 3, "3 次失败 = 3 次 fetch（退避没有额外打点）");\n') +
    '  } catch (e) { out.push("FAIL exception: " + ((e && e.stack) || e)); }\n' +
    '  document.getElementById("testout").textContent = out.join("\\n");\n' +
    '})();\n' +
    '</script></body></html>';
}

function runEdge(url, tmp, budgetMs, label) {
  return new Promise((resolve) => {
    const edge = ['C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe', 'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe', 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'].find((p) => fs.existsSync(p));
    if (!edge) return resolve({ skip: true, reason: '未找到 Edge/Chrome' });
    const prof = path.join(tmp, 'prof-' + label);
    const args = ['--headless=new', '--disable-gpu', '--no-sandbox', '--disable-extensions', '--no-first-run', '--disable-background-networking',
      '--user-data-dir=' + prof, '--virtual-time-budget=' + budgetMs, '--dump-dom', url];
    const child = spawn(edge, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let out = '', err = '';
    child.stdout.on('data', (d) => { out += d; });
    child.stderr.on('data', (d) => { err += d; });
    const t = setTimeout(() => { try { child.kill(); } catch (e) {} }, 90000);
    child.on('close', (code) => { clearTimeout(t); resolve({ code, out, err, edge }); });
    child.on('error', (e) => { clearTimeout(t); resolve({ code: -1, out, err: String(e) }); });
  });
}

async function domTests() {
  console.log('\n== 2. Edge headless DOM 测试（真实 pc-monitor.js/css + 本地 HTTP harness + 固定 fixture） ==');
  if (ARGS.has('--no-dom')) { skipped++; console.log('SKIP --no-dom'); return; }
  const sandboxTmp = fs.mkdtempSync(path.join(os.tmpdir(), 'wb-mon-test-'));
  const server = http.createServer((req, res) => {
    try {
      const u = new URL(req.url, 'http://127.0.0.1');
      if (u.pathname === '/pc-monitor.js') { res.writeHead(200, { 'content-type': 'application/javascript; charset=utf-8' }); return res.end(MON_SRC); }
      if (u.pathname === '/pc-monitor.css') { res.writeHead(200, { 'content-type': 'text/css; charset=utf-8' }); return res.end(CSS_SRC); }
      if (u.pathname === '/h/stale') { res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' }); return res.end(harnessHTML('stale')); }
      if (u.pathname === '/h/red') { res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' }); return res.end(harnessHTML('red')); }
      res.writeHead(404); res.end('not found');
    } catch (e) { res.writeHead(500); res.end(String(e)); }
  });
  await new Promise((r) => server.listen(0, '127.0.0.1', r));
  const port = server.address().port;
  try {
    for (const [name, budget] of [['stale', 22000], ['red', 19000]]) {
      const r = await runEdge('http://127.0.0.1:' + port + '/h/' + name, sandboxTmp, budget, name);
      if (r.skip) { skipped++; console.log('SKIP ' + name + ': ' + r.reason); continue; }
      const m = /<pre id="testout">([\s\S]*?)<\/pre>/.exec(r.out || '');
      const body = m ? m[1].replace(/&quot;/g, '"').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&') : '';
      const lines = body.split('\n').filter((l) => /^(PASS|FAIL) /.test(l));
      if (!lines.length) {
        fail++; FAILED.push('DOM ' + name + ' 无输出');
        console.log('FAIL DOM-' + name + ' 无输出（exit=' + r.code + '，stderr 末尾：' + (r.err || '').slice(-300) + '）');
        continue;
      }
      for (const l of lines) {
        if (l.startsWith('PASS ')) { pass++; console.log('PASS [' + name + '] ' + l.slice(5)); }
        else { fail++; FAILED.push('[' + name + '] ' + l.slice(5)); console.log('FAIL [' + name + '] ' + l.slice(5)); }
      }
    }
  } finally {
    await new Promise((r) => server.close(r));
    try { fs.rmSync(sandboxTmp, { recursive: true, force: true }); } catch (e) {}
  }
}

/* ============================ 3. 真实 status.json 驱动一次 ============================ */
async function liveTest() {
  console.log('\n== 3. 真实 status.json（--live） ==');
  if (!ARGS.has('--live')) { skipped++; console.log('SKIP 未传 --live（默认用 22:24:02 真实快照 fixture）'); return; }
  try {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 10000);
    const r = await fetch('https://example.com/status.json', { signal: ctl.signal, cache: 'no-store' });
    clearTimeout(t);
    const j = await r.json();
    ok(r.ok, 'GET https://example.com/status.json → HTTP ' + r.status);
    ok((r.headers.get('access-control-allow-origin') || '') === '*', 'CORS access-control-allow-origin = *');
    const liveHtml = I.dataHTML(I.normalize(j), [], Date.now());
    ok(liveHtml.indexOf('undefined') < 0 && liveHtml.indexOf('NaN') < 0, '真实 payload 渲染无 undefined/NaN');
    has(liveHtml, 'GPU 显存', '真实 payload 渲染出 GPU 块');
    has(liveHtml, 'QIS 简报', '真实 payload 渲染出 QIS 块');
    const liveNet = I.netHeaders(r.headers, 123.4);
    ok(liveNet.rttMs === 123.4 && (liveNet.originMs === null || liveNet.originMs >= 0) && typeof liveNet.cacheStatus === 'string', '实时响应头解析成数值/空值（不抛错、不产生 NaN）');
    ok(!/NaN|undefined/.test(I.netLine(liveNet)), '实时响应头 → 链路行无 NaN/undefined');
    console.log('LIVE 时序头：x-wb-resp-ms=' + (r.headers.get('x-wb-resp-ms') || 'N/A') + ' server-timing=' + (r.headers.get('server-timing') || 'N/A') + ' cf-cache-status=' + (r.headers.get('cf-cache-status') || 'N/A') + ' → ' + I.netLine(liveNet) + '（originSrc=' + (liveNet.originSrc || 'N/A') + '）');
    console.log('LIVE 摘要：version=' + j.version + ' time_local=' + j.time_local + ' health=' + (j.health && j.health.text));
  } catch (e) {
    skipped++; console.log('SKIP 实时请求失败（网络原因，不计 FAIL）：' + ((e && e.message) || e));
  }
}

await domTests();
await liveTest();
console.log('\n==== 汇总：PASS ' + pass + ' / FAIL ' + fail + ' / SKIP ' + skipped + ' ====');
if (fail) console.log('失败项：\n - ' + FAILED.join('\n - '));
/* 不调 process.exit：--live 时 undici keep-alive 句柄还在，Windows 上 process.exit 会触发 libuv
   「Assertion failed: !(handle->flags & UV_HANDLE_CLOSING)」（0xC0000409）而吞掉退出码；用 exitCode 自然退出。 */
process.exitCode = fail ? 1 : 0;
