/* 私人工作台 0.0.1 · 新壳对话逻辑（pc-chat.js）
 *
 * 负责：握手 UI、会话恢复/新对话、发送/流式/停止、模式切回文本、语音、
 * 上传与附件条、设置面板、主题、视图切换、空态/错误、滚动、复制、DOM 裁剪。
 * 只依赖公共层 WBPC（pc-core.js）；不依赖任何旧壳文件。
 *
 * 接口契约：docs/specs/pc-shell-0.0.1-api.md
 * UI 约定：docs/specs/pc-shell-0.0.1-ui.md
 */
(function (global) {
  'use strict';

  var C = global.WBPC;
  if (!C) return;

  var VERSION = '0.0.1';
  var MAX_NODES = 60;                    /* 线程里最多保留的 DOM 消息数 */
  var SWITCH_TEXT = '正在把电脑切回文本引擎（约 50–80 秒）…';
  var POLL_MS = 1800;
  var MODE_TIMEOUT_MS = 6 * 60 * 1000;
  var MAX_IMG_SIDE = 1568;
  var IMG_QUALITY = 0.85;
  var MAX_TEXT_CHARS = 60000;
  var MAX_IMAGES = 9;
  var MAX_INPUT_H = 132;
  var VOICE_WATCHDOG_MS = 90000;
  var RESUME_TEXT = '连接断开，PC 仍在跑，已接上…';
  var PENDING_POLL_MS = 2500;
  var JOB_POLL_MS = 2000;

  var el = {};

  /* ===== 2026-12-20：离线发件箱 =====
     断网时点发送的纯文本先存 localStorage（键 wb_offline_queue_v1），
     输入框上方列出「待发送 · 已存手机」；握手成功（conn==='ok'）后按先来后到
     逐条走原来的 beginTurn 流程发出（对话气泡 + 流式都照旧）。 */
  var OUTBOX_KEY = 'wb_offline_queue_v1';
  var OBX = [];                       /* [{id, sessionId, text, createdAt, attempts, state, lastError}] */
  var obxBusy = false;
  var obxTimer = null;

  /* ===== S1-C：引用前缀 / 长按菜单 / 重试 ===== */
  var QUOTE_PREFIX = '';              /* 输入框最前面的 `> 被引用消息` 文本；取消引用就删掉它 */
  var userMenuEl = null, userMenuMsg = null;
  var _lpTimer = null, _lpX = 0, _lpY = 0;

  var S = {
    view: 'chat',
    lastDataView: 'brief',              /* vc91：底栏「资料」记住上次的子视图（默认简报） */
    perm: null,                         /* vc93：/api/pc/whoami 真实权限（owner=全部权限 / public=只读） */
    permBusy: false,
    busy: false,
    stopRequested: false,
    sendSeq: 0,                         /* 每次 send 的轮次令牌：stop/newChat 后旧 ensureConnected 回调作废 */
    ctl: null,
    currentMsg: null,
    streamStarted: false,
    sessionId: '',
    sessionPromise: null,
    epoch: 0,
    messages: [],
    attachments: [],
    stick: true,
    savedScroll: 0,
    restoreDone: false,
    knownMode: '',
    voiceListening: false,
    voiceTranscribing: false,
    voiceTimer: null,
    sheetOpen: false,
    lastFocus: null,
    config: null,
    cfgDirty: false,
    cfgReqId: 0,
    saving: false,
    scrollQueued: false,
    _emptySig: '',
    _connAnnounce: '',
    _rt: null,
    attSeq: 0,

    /* 第二轮：后台继续 / 工具审批 / 断线续跑 / 保活 */
    pendingList: [],
    pending: null,
    pendingTimer: null,
    pendingFetching: false,
    pendingEpoch: 0,
    approveBusy: false,
    handledPending: {},
    _pendingToastKey: '',
    keepAliveOn: false,
    lastStopAt: 0,
    jobChecking: false,
    jobCheckAt: 0,
    restoring: false                   /* 2026-12-20：restoreLast 请求进行中（此时不要从发件箱发消息） */
  };

  /* =========================================================
   * 小工具
   * ======================================================= */
  function $(id) { return document.getElementById(id); }
  function noop() {}
  function log(e) { try { console.error('[pcshell]', e); } catch (e2) { /* 忽略 */ } }
  function setText(id, text) {
    var n = $(id);
    if (n) n.textContent = text == null ? '' : String(text);
  }
  function esc(s) { return C.esc(s); }
  function reflow() { return; }

  function cacheEls() {
    el.app = $('app');
    el.connPill = $('connPill');
    el.connSub = $('connSub');
    el.permChip = $('permChip');
    el.newChatBtn = $('newChatBtn');
    el.settingsBtn = $('settingsBtn');
    /* vc91 壳层：顶栏标题 / 底部 5 栏 / 资料子标签 / 电脑页 / 离线横幅（旧 #modeSeg、#engineMeta 已从 DOM 移除） */
    el.topTitle = $('topTitle');
    el.sessMenuBtn = $('sessMenuBtn');
    el.bvNav = $('bvNav');
    el.dataView = $('dataView');
    el.dataSeg = $('dataSeg');
    el.briefView = $('briefView');
    el.filesView = $('filesView');
    el.shareView = $('shareView');
    el.computerView = $('computerView');
    el.computerRoot = $('computerRoot');
    el.localimgView = $('localimgView');
    el.localimgFrame = $('localimgFrame');
    el.offlineBar = $('offlineBar');
    el.offlineBarStatus = $('offlineBarStatus');
    el.offlineBarSnap = $('offlineBarSnap');
    el.filesDot = $('filesDot');
    el.navDataDot = $('navDataDot');
    el.chatView = $('chatView');
    el.thread = $('thread');
    el.empty = $('emptyState');
    el.imageView = $('imageView');
    el.imageRoot = $('imageRoot');
    el.tasksView = $('tasksView');
    el.tasksRoot = $('tasksRoot');
    el.composer = $('composer');
    el.attachBar = $('attachBar');
    el.input = $('input');
    el.voiceBtn = $('voiceBtn');
    el.uploadBtn = $('uploadBtn');
    el.sendBtn = $('sendBtn');
    el.sendLabel = $('sendLabel');
    el.composerHint = $('composerHint');
    el.fileInput = $('fileInput');
    el.scrim = $('scrim');
    el.settingsSheet = $('settingsSheet');
    el.toast = $('toast');
    el.liveStatus = $('liveStatus');
    el.fab = $('backToLatest');
  }

  function announce(text) {
    if (!el.liveStatus) return;
    el.liveStatus.textContent = '';
    setTimeout(function () {
      if (el.liveStatus) el.liveStatus.textContent = String(text || '');
    }, 40);
  }

  function modeName(mode) {
    return mode === 'image' ? '图像引擎' : '文本引擎';
  }

  /* 引擎小字里的延迟：600ms → 0.6s */
  function fmtEngineRtt(ms) {
    var n = Number(ms);
    if (!(n > 0)) return '';
    if (n >= 100) return (n / 1000).toFixed(1) + 's';
    return Math.round(n) + 'ms';
  }

  function fmtDur(ms) {
    var s = Math.max(0, Number(ms) || 0) / 1000;
    if (s < 10) return s.toFixed(1) + 's';
    return Math.round(s) + 's';
  }

  function fmtMs(ms) {
    var n = Number(ms);
    if (!(n >= 0)) return '';
    return n >= 1000 ? (n / 1000).toFixed(1) + 's' : Math.round(n) + ' ms';
  }

  function stopErr() {
    var e = new Error('已停止');
    e.code = 'E_STOPPED';
    e.name = 'AbortError';
    return e;
  }

  function isStopErr(e) {
    return !!S.stopRequested || !!(e && (e.code === 'E_STOPPED' || e.name === 'AbortError'));
  }

  /* =========================================================
   * 额外节点（index.html 没有的：回到最新）
   * ======================================================= */
  function buildExtraNodes() {
    if (!el.chatView) return;
    var fab = document.createElement('button');
    fab.type = 'button';
    fab.id = 'backToLatest';
    fab.className = 'fab-latest';
    fab.hidden = true;
    fab.setAttribute('aria-label', '回到最新消息');
    fab.innerHTML = C.icon('chevron') + '<span>回到最新</span>';
    el.chatView.appendChild(fab);
    el.fab = fab;

    /* Agent 工具审批条：放在聊天视图底部（输入卡片上方），不遮输入 */
    var bar = document.createElement('div');
    bar.id = 'approveBar';
    bar.className = 'approve';
    bar.hidden = true;
    bar.setAttribute('role', 'group');
    bar.setAttribute('aria-label', 'Agent 请求确认');
    bar.innerHTML =
      '<div class="approve__head">' +
        '<span class="approve__dot" aria-hidden="true"></span>' +
        '<span class="approve__kicker">Agent 请求确认</span>' +
      '</div>' +
      '<div class="approve__body">' +
        '<p class="approve__action" id="approveAction"></p>' +
        '<p class="approve__detail" id="approveDetail" hidden></p>' +
      '</div>' +
      '<div class="approve__actions">' +
        '<button type="button" class="approve__btn approve__btn--deny" id="approveDeny">拒绝</button>' +
        '<button type="button" class="approve__btn approve__btn--allow" id="approveAllow">允许</button>' +
      '</div>';
    el.chatView.appendChild(bar);
    el.approveBar = bar;
    el.approveAction = $('approveAction');
    el.approveDetail = $('approveDetail');
    el.approveAllow = $('approveAllow');
    el.approveDeny = $('approveDeny');
  }

  /* =========================================================
   * Sprint1（2026-12-19）：设置 → 系统自检（只读本机状态，不含令牌）
   * ======================================================= */
  function fmtAgoShort(ms) {
    if (!ms) return '—';
    var s = Math.max(0, Math.round((Date.now() - ms) / 1000));
    if (s < 60) return s + ' 秒前';
    if (s < 3600) return Math.round(s / 60) + ' 分钟前';
    if (s < 86400) return Math.round(s / 3600) + ' 小时前';
    return Math.round(s / 86400) + ' 天前';
  }
  function diagCache(key) {
    try {
      var raw = global.localStorage ? global.localStorage.getItem(key) : null;
      if (!raw) return { ok: false, raw: 0 };
      var o = JSON.parse(raw);
      return { ok: true, raw: raw.length, o: o || {} };
    } catch (e) { return { ok: false, raw: 0 }; }
  }
  function shortVer(v) { v = String(v || ''); if (!v) return '无 ver'; return 'ver ' + (v.length > 10 ? v.slice(0, 10) + '…' : v); }
  function paintDiag() {
    var box = $('diagBox'); if (!box) return;
    var st = C.state || {};
    var hs = st.hs || {};
    var rows = [];
    var lines = [];
    function add(k, v, cls, line) { rows.push({ k: k, v: v, cls: cls || '' }); lines.push(k + '：' + v + (line ? ' | ' + line : '')); }
    var connTxt = st.conn === 'ok' ? ('已连接' + (hs.modelName ? ' · ' + hs.modelName : '') + (C.fmtRtt(hs.rttMs) ? ' · RTT ' + C.fmtRtt(hs.rttMs) : ''))
      : (st.conn === 'checking' ? '正在握手…' : ('未连接 · ' + (st.err || '—')));
    add('连接', connTxt, st.conn === 'ok' ? 'is-ok' : 'is-warn', st.hsAt ? ('握手 ' + C.fmtTime(st.hsAt) + ' ' + fmtAgoShort(st.hsAt)) : '');
    add('地址', (S.config && S.config.base) || hs.base || '—');
    add('在线探测', S.diagProbe || '未测', (S.diagProbe || '').indexOf('ok') === 0 ? 'is-ok' : ((S.diagProbe || '').indexOf('失败') === 0 ? 'is-warn' : ''));
    var b = diagCache('wb_brief_cache_v1');
    add('简报缓存', b.ok ? (shortVer(b.o.ver) + ' · ' + Math.round(b.raw / 1024) + ' KB · ' + fmtAgoShort(b.o.savedAt)) : '无', b.ok ? 'is-ok' : 'is-warn');
    var t = diagCache('wb_tasks_cache_v2');
    add('任务缓存', t.ok ? ((t.o.items ? t.o.items.length : 0) + ' 条 · ' + shortVer(t.o.ver) + ' · ' + fmtAgoShort(t.o.savedAt)) : '无', t.ok ? 'is-ok' : 'is-warn');
    var u = diagCache('wb_unread_cache_v2');
    add('未读缓存', u.ok ? ((u.o.count != null ? u.o.count : (u.o.unread ? u.o.unread.length : 0)) + ' 条 · ' + shortVer(u.o.ver) + ' · ' + fmtAgoShort(u.o.savedAt)) : '无', u.ok ? 'is-ok' : '');
    var f = diagCache('wb_outbox_cache_v2');
    add('文件缓存', f.ok ? ((f.o.items ? f.o.items.length : 0) + ' 个 · ' + Math.round(f.raw / 1024) + ' KB · ' + fmtAgoShort(f.o.savedAt)) : '无', f.ok ? 'is-ok' : '');
    var q = null; try { q = JSON.parse(global.localStorage.getItem('wb_offline_queue_v1') || 'null'); } catch (e) { /* 忽略 */ }
    add('离线队列', q && q.items ? (q.items.length + ' 条待发') : '0 条（离线队列功能未启用）');
    add('离线语音', 'App 进程内 sherpa-onnx + SenseVoiceSmall(int8)；状态由原生持有，点语音试说最准');
    add('运行环境', 'UI ' + (global.WB_UI_BUILD || C.VERSION) + ' · ' + (global.navigator && global.navigator.onLine === false ? '系统网络离线' : '系统网络在线') + ' · ' + (global.innerWidth || 0) + '×' + (global.innerHeight || 0) + ' @' + (global.devicePixelRatio || 1) + 'x');
    add('最近错误', st.conn !== 'ok' && st.err ? st.err : '无');
    var h = '';
    for (var i = 0; i < rows.length; i++) {
      h += '<div class="diag-row"><span class="diag-row__k">' + esc(rows[i].k) + '</span><span class="diag-row__v ' + rows[i].cls + '">' + esc(rows[i].v) + '</span></div>';
    }
    box.innerHTML = h;
    S.diagText = '【私人工作台自检】' + (global.WB_UI_BUILD || C.VERSION) + '\n' + lines.join('\n');
  }
  function refreshDiag() {
    S.diagProbe = '测量中…';
    paintDiag();
    var t0 = (global.performance && global.performance.now) ? global.performance.now() : Date.now();
    C.get('/api/pc/sync/live', { timeout: 8000 }).then(function (j) {
      var ms = Math.round(((global.performance && global.performance.now) ? global.performance.now() : Date.now()) - t0);
      S.diagProbe = 'ok ' + ms + ' ms' + (j && j.ok ? '' : ' · 返回异常');
      paintDiag();
    }, function (e) {
      S.diagProbe = '失败：' + ((e && e.message) || '请求失败');
      paintDiag();
    });
  }

  /* =========================================================
   * 设置面板内容（启动时渲染一次，ID 稳定）
   * ======================================================= */
  function renderSheet() {
    if (!el.settingsSheet) return;
    el.settingsSheet.innerHTML =
      '<div class="sheet__head">' +
        '<span class="sheet__grab" aria-hidden="true"></span>' +
        '<h2 class="sheet__title" id="settingsTitle">设置</h2>' +
        '<button class="iconbtn" id="cfgClose" type="button" aria-label="关闭设置" title="关闭">' +
          C.icon('close') +
        '</button>' +
      '</div>' +
      '<div class="sheet__body">' +
        '<section class="sect" aria-labelledby="sectConn">' +
          '<h3 class="sect__title" id="sectConn">电脑连接</h3>' +
          '<p class="sect__note">地址、令牌与模型保存在你电脑上的同一份配置里；手机页面不保存令牌，也不会回显。</p>' +
          '<label class="field"><span class="field__label">电脑地址</span>' +
            '<input class="field__input" id="cfgBase" type="url" inputmode="url" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="https://…">' +
          '</label>' +
          '<label class="field"><span class="field__label">访问令牌</span>' +
            '<input class="field__input" id="cfgToken" type="password" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="留空保持不变">' +
            '<span class="field__hint" id="cfgTokenHint">已保存的令牌不会回显</span>' +
          '</label>' +
          '<label class="field"><span class="field__label">模型</span>' +
            '<input class="field__input" id="cfgModel" type="text" autocomplete="off" autocapitalize="off" spellcheck="false" placeholder="qwen4">' +
            '<span class="field__hint">模型标识（留空用当前模型）</span>' +
          '</label>' +
          '<button class="btn btn--primary btn--block" id="cfgSave" type="button">保存并重新握手</button>' +
        '</section>' +
        '<section class="sect" aria-labelledby="sectNow">' +
          '<h3 class="sect__title" id="sectNow">当前连接</h3>' +
          '<div class="kv"><span class="kv__k">状态</span><span class="kv__v" id="cfgState">—</span></div>' +
          '<div class="kv"><span class="kv__k">电脑地址</span><span class="kv__v" id="cfgBaseNow">—</span></div>' +
          '<div class="kv"><span class="kv__k">模型</span><span class="kv__v" id="cfgModelNow">—</span></div>' +
          '<div class="kv"><span class="kv__k">延迟</span><span class="kv__v" id="cfgRttNow">—</span></div>' +
          '<div class="kv"><span class="kv__k">握手时间</span><span class="kv__v" id="cfgAtNow">—</span></div>' +
        '</section>' +
        '<section class="sect" aria-labelledby="sectTheme">' +
          '<h3 class="sect__title" id="sectTheme">外观</h3>' +
          '<div class="theme-row">' +
            '<div class="theme-row__copy"><strong>主题</strong><span>当前：<b id="themeNow">深色</b> · 暗色深海蓝 / 亮色通透</span></div>' +
            '<button class="btn btn--ghost" id="themeBtn" type="button">切换到浅色</button>' +
          '</div>' +
        '</section>' +
        '<section class="sect" aria-labelledby="sectModel">' +
          '<h3 class="sect__title" id="sectModel">文本模型（电脑端）</h3>' +
          '<p class="sect__note">切换会重启电脑上的文本引擎（约 20–60 秒）；有任务在跑时不允许切换。</p>' +
          '<div id="pcModels"><div class="kv__v">读取中…</div></div>' +
          '<button class="btn btn--ghost btn--block" id="pcModelsReload" type="button">刷新模型列表</button>' +
        '</section>' +
        '<section class="sect" aria-labelledby="sectDiag">' +
          '<h3 class="sect__title" id="sectDiag">系统自检</h3>' +
          '<p class="sect__note">只在本机读取状态，不发送令牌、不写电脑。</p>' +
          '<div id="diagBox"><div class="diag-row"><span class="diag-row__k">自检</span><span class="diag-row__v">读取中…</span></div></div>' +
          '<div class="diag-acts">' +
            '<button class="btn btn--ghost" id="diagRefresh" type="button">重新检测</button>' +
            '<button class="btn btn--ghost" id="diagCopy" type="button">复制诊断</button>' +
          '</div>' +
        '</section>' +
        '<section class="sect" aria-labelledby="sectAbout">' +
          '<h3 class="sect__title" id="sectAbout">关于</h3>' +
          '<div class="about-version">私人工作台 <span>' + VERSION + '</span></div>' +
          '<p class="about-note">PC 算力已并入壳：打开就是电脑上的本地模型对话。旧壳的首页/模块、本机对话、知识库与插件市场等已退役；pcbridge 插件的生图能力已并入本壳的「生图」页。</p>' +
        '</section>' +
      '</div>';
  }

  /* 2026-12-21：历史会话从设置面板搬到主界面顶栏（原标题位置） */
  function renderHistorySheet() {
    var hs = document.getElementById('historySheet');
    if (!hs) return;
    hs.innerHTML =
      '<div class="sheet__head">' +
        '<span class="sheet__grab" aria-hidden="true"></span>' +
        '<h2 class="sheet__title" id="historyTitle">历史会话</h2>' +
        '<button class="iconbtn" id="histClose" type="button" aria-label="关闭历史会话" title="关闭">' +
          C.icon('close') +
        '</button>' +
      '</div>' +
      '<div class="sheet__body">' +
        '<p class="sect__note" id="histSyncInfo">连上电脑后自动同步；离线时可查看手机缓存。</p>' +
        '<div id="pcSessList"><div class="kv__v">读取中…</div></div>' +
      '</div>';
    var c = $('histClose');
    if (c) c.addEventListener('click', closeSheet);
  }

  function openHistorySheet() {
    var hs = document.getElementById('historySheet');
    if (!hs) return;
    if (S.sheetOpen) return;
    S.sheetOpen = true;
    S.lastFocus = document.activeElement;
    if (el.scrim) el.scrim.hidden = false;
    hs.hidden = false;
    if (document.body) document.body.classList.add('sheet-open');
    loadPcSessions();
  }

  function updateThemeUI() {
    var light = C.theme() === 'light';
    var btn = $('themeBtn');
    if (btn) btn.textContent = light ? '切换到深色' : '切换到浅色';
    var now = $('themeNow');
    if (now) now.textContent = light ? '浅色' : '深色';
  }

  function updateTokenHint() {
    var hint = $('cfgTokenHint');
    if (!hint) return;
    var cfg = S.config;
    if (cfg && typeof cfg.hasToken === 'boolean') {
      hint.textContent = cfg.hasToken ? '已保存令牌，留空则不改动' : '尚未配置令牌，请粘贴访问令牌';
    } else {
      hint.textContent = '已保存的令牌不会回显，留空则不改动';
    }
  }

  function updateSheetInfo() {
    var st = C.state;
    var hs = st.hs || {};
    var cfg = S.config || {};
    var stateText;
    if (st.conn === 'ok') stateText = '已连接';
    else if (st.conn === 'checking') stateText = '正在握手…';
    else stateText = '未连接 · ' + (st.err || '握手失败');
    setText('cfgState', stateText);
    setText('cfgBaseNow', cfg.base || hs.base || '未配置');
    setText('cfgModelNow', hs.modelName || cfg.model || '—');
    setText('cfgRttNow', st.conn === 'ok' ? (C.fmtRtt(hs.rttMs) || '—') : '—');
    setText('cfgAtNow', st.hsAt ? C.fmtTime(st.hsAt) : '—');
  }

  function fillConfigFields(cfg) {
    cfg = cfg || {};
    var baseEl = $('cfgBase');
    var modelEl = $('cfgModel');
    if (baseEl) baseEl.value = cfg.base || '';
    if (modelEl) modelEl.value = cfg.model || '';
    var tokenEl = $('cfgToken');
    if (tokenEl) tokenEl.value = '';
    updateTokenHint();
  }

  function loadConfig(force) {
    var reqId = ++S.cfgReqId;
    return C.get('/api/pc/config').then(function (j) {
      if (reqId !== S.cfgReqId || !S.sheetOpen) return null;
      if (j && j.ok === false) throw new Error(j.error || '读取配置失败');
      S.config = j || {};
      if (!S.cfgDirty) fillConfigFields(S.config);
      updateTokenHint();
      updateSheetInfo();
      return S.config;
    }, function () {
      /* 配置读取失败时保留握手快照里的地址与模型 */
      return null;
    });
  }

  function openSheet() {
    if (S.sheetOpen || !el.settingsSheet) return;
    S.sheetOpen = true;
    S.cfgDirty = false;
    S.lastFocus = document.activeElement;
    S.cfgReqId = (S.cfgReqId || 0) + 1;
    var cfg = S.config || {};
    var hs = C.state.hs || {};
    var tokenEl = $('cfgToken');
    if (tokenEl) tokenEl.value = '';
    var baseEl = $('cfgBase');
    var modelEl = $('cfgModel');
    if (baseEl) baseEl.value = cfg.base || hs.base || '';
    if (modelEl) modelEl.value = cfg.model || hs.model || '';
    updateTokenHint();
    updateSheetInfo();
    updateThemeUI();
    if (el.scrim) el.scrim.hidden = false;
    el.settingsSheet.hidden = false;
    if (document.body) document.body.classList.add('sheet-open');
    loadConfig(true);
    loadPcModels();
    try { refreshDiag(); } catch (e) { /* 忽略 */ }
    var mr = $('pcModelsReload');
    if (mr && mr.getAttribute('data-bound') !== '1') {
      mr.setAttribute('data-bound', '1');
      mr.addEventListener('click', function () { loadPcModels(); });
    }

  }

  function closeSheet() {
    if (!S.sheetOpen) return;
    S.sheetOpen = false;
    S.cfgReqId = (S.cfgReqId || 0) + 1;
    if (el.settingsSheet) el.settingsSheet.hidden = true;
    var hsheet = document.getElementById('historySheet');
    if (hsheet) hsheet.hidden = true;
    if (el.scrim) el.scrim.hidden = true;
    if (document.body) document.body.classList.remove('sheet-open');
    var f = S.lastFocus;
    S.lastFocus = null;
    if (f && typeof f.focus === 'function') {
      try { f.focus(); } catch (e) { /* 忽略 */ }
    }
  }

  function saveConfig() {
    if (S.saving) return;
    var saveBtn = $('cfgSave');
    var baseEl = $('cfgBase');
    var tokenEl = $('cfgToken');
    var modelEl = $('cfgModel');
    var base = baseEl ? String(baseEl.value || '').replace(/^\s+|\s+$/g, '') : '';
    var token = tokenEl ? String(tokenEl.value || '').replace(/^\s+|\s+$/g, '') : '';
    var model = modelEl ? String(modelEl.value || '').replace(/^\s+|\s+$/g, '') : '';
    var body = {};
    if (base) body.base = base;
    if (token) body.token = token;
    if (model) body.model = model;
    if (!body.base && !body.token && !body.model) {
      C.toast('没有要保存的改动', 'warn');
      return;
    }
    /* 地址先在前端拦一道：不合法不写配置（也不发请求） */
    if (body.base && !/^https?:\/\/[^\s/]+/i.test(body.base)) {
      C.toast('地址不合法：需要 http:// 或 https:// 开头', 'error');
      if (baseEl) { try { baseEl.focus(); } catch (e) { /* 忽略 */ } }
      return;
    }
    S.saving = true;
    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.textContent = '保存中…';
    }
    function resetBtn() {
      S.saving = false;
      var b = $('cfgSave');
      if (b) {
        b.disabled = false;
        b.textContent = '保存并重新握手';
      }
    }
    C.post('/api/pc/config', body).then(function (j) {
      if (j && j.ok === false) {
        resetBtn();
        C.toast((j && j.error) || '保存失败', 'error');
        return;
      }
      S.config = j || {};
      if (S.config.hasToken == null) {
        S.config.hasToken = !!token || !!(S.config.hasToken);
      }
      S.cfgDirty = false;
      /* 面板保持打开：用户能看到「正在握手 → 已连接」的变化；令牌框清空不回显 */
      if (tokenEl) tokenEl.value = '';
      if (baseEl && S.config.base) baseEl.value = S.config.base;
      if (modelEl && S.config.model) modelEl.value = S.config.model;
      updateTokenHint();
      resetBtn();
      updateSheetInfo();
      C.toast('已保存，正在重新握手…', 'ok');
      C.handshake(true).catch(noop);
    }, function (e) {
      resetBtn();
      C.toast('保存失败：' + ((e && e.message) || '请求失败'), 'error');
    });
  }

  /* =========================================================
   * 顶栏 / 握手状态
   * ======================================================= */
  /* vc91：顶栏引擎小字随旧顶部分段一起移除；这里只记录模式供内部判断（各调用点保留，只是不再画顶栏） */
  function noteMode(mode) {
    if (mode) S.knownMode = mode;
  }

  /* vc93：握手成功后向服务端确认真实权限并显示徽标；只读/全部权限由服务端 /api/pc/whoami 判定，不在前端猜。 */
  function renderPermChip() {
    if (!el.permChip) return;
    if (C.state.conn !== 'ok' || !S.perm) {
      el.permChip.hidden = true;
      el.permChip.textContent = '';
      el.permChip.className = 'permchip';
      el.permChip.removeAttribute('title');
      el.permChip.removeAttribute('aria-label');
      return;
    }
    var p = S.perm, cls = 'permchip', txt = '', detail = '';
    if (p.ok && p.role === 'owner') {
      cls = 'permchip permchip--owner'; txt = '全部权限';
      detail = '全部权限（owner）' + (p.e2e ? ' · E2E 加密' : (p.via === 'device_hmac' ? ' · 设备签名' : ' · 本机'));
    } else if (p.ok && p.role === 'public') {
      cls = 'permchip permchip--readonly'; txt = '只读';
      detail = '只读权限（public）· 仅可读取与对话';
    } else {
      cls = 'permchip permchip--unknown'; txt = '权限?';
      detail = '未能读取权限（请稍后重连或检查服务端）';
    }
    el.permChip.hidden = false;
    el.permChip.className = cls;
    el.permChip.textContent = txt;
    el.permChip.title = detail;
    el.permChip.setAttribute('aria-label', '当前权限：' + detail);
  }
  function refreshPerm() {
    if (C.state.conn !== 'ok') { S.perm = null; renderPermChip(); return; }
    if (S.permBusy) return;
    S.permBusy = true;
    C.get('/api/pc/whoami', { timeout: 8000 }).then(function (j) {
      S.permBusy = false;
      S.perm = (j && j.ok) ? j : { ok: false };
      renderPermChip();
    }, function () {
      S.permBusy = false;
      S.perm = { ok: false };
      renderPermChip();
    });
  }

  function updateConnUI() {
    var st = C.state;
    var hs = st.hs || {};
    if (el.connPill) {
      el.connPill.classList.remove('conn--checking', 'conn--ok', 'conn--fail');
      el.connPill.classList.add('conn--' + st.conn);
    }
    /* 2026-12-21：去掉产品名标题；状态行只留绿点 + 模型名（失败仍显示原因） */
    var sub;
    var full;
    if (st.conn === 'checking') {
      sub = '正在与电脑握手…';
      full = '正在与电脑握手…';
      if (el.connPill) {
        el.connPill.title = full;
        el.connPill.setAttribute('aria-label', full);
      }
    } else if (st.conn === 'ok') {
      var model = hs.modelName || hs.model || '电脑';
      sub = model;
      var ptxt = '';
      if (S.perm && S.perm.ok) ptxt = S.perm.role === 'owner' ? ('全部权限' + (S.perm.e2e ? '·E2E加密' : '')) : '只读权限';
      full = '已连接 · ' + model + (ptxt ? ' · ' + ptxt : '') + '，点击查看连接信息';
      if (el.connPill) {
        el.connPill.title = full;
        el.connPill.setAttribute('aria-label', full);
      }
    } else {
      var reason = st.err || '连不上电脑';
      sub = '未连接 · ' + reason + ' · 点按重试';
      full = '未连接 · ' + reason + '，点击重新握手';
      if (el.connPill) {
        el.connPill.title = full;
        el.connPill.setAttribute('aria-label', full);
      }
    }
    setText('connSub', sub);
    renderPermChip();
    noteMode();
  }

  /* 2026-12-21：顶栏原“私人工作台”位置 = 历史会话入口；有当前会话时显示它的首句。 */
  function updateSessPickTitle() {
    var t = '';
    if (S.messages && S.messages.length) {
      for (var i = 0; i < S.messages.length; i++) {
        var m = S.messages[i];
        if (m && m.role === 'user') {
          t = String(m.text || (typeof m.content === 'string' ? m.content : '') || '').replace(/\s+/g, ' ').trim();
          if (t) break;
        }
      }
    }
    if (!t) t = '历史会话';
    if (t.length > 22) t = t.slice(0, 22) + '…';
    setText('sessNowTitle', t);
    var b = $('sessMenuBtn');
    if (b) { b.title = '历史会话 · ' + t; b.setAttribute('aria-label', '历史会话：' + t); }
  }

  function attachmentsUploading() {
    var up = false;
    S.attachments.forEach(function (a) {
      if (a && a.kind === 'file' && a.state === 'uploading') up = true;
    });
    return up;
  }

  function updateSendBtn() {
    if (!el.sendBtn) return;
    var busy = S.busy;
    var connected = C.state.conn === 'ok';
    var uploading = attachmentsUploading();
    var hasText = !!(el.input && String(el.input.value || '').replace(/^\s+|\s+$/g, ''));
    var sendable = 0;
    var failedFiles = 0;
    S.attachments.forEach(function (a) {
      if (!a) return;
      if (a.kind === 'file') {
        if (a.state === 'done') sendable++;
        else if (a.state === 'failed') failedFiles++;
      } else sendable++;
    });
    var hasContent = hasText || sendable > 0;
    var label = el.sendLabel || el.sendBtn.querySelector('span');
    var use = el.sendBtn.querySelector('use');
    if (el.composer) {
      if (busy) el.composer.classList.add('is-busy');
      else el.composer.classList.remove('is-busy');
    }
    if (busy) {
      el.sendBtn.disabled = false;
      el.sendBtn.classList.remove('is-idle');
      el.sendBtn.classList.add('is-stop');
      if (label) label.textContent = '停止';
      if (use) use.setAttribute('href', '#i-stop');
      el.sendBtn.title = '停止生成';
      el.sendBtn.setAttribute('aria-label', '停止生成');
      return;
    }
    el.sendBtn.classList.remove('is-stop');
    if (label) label.textContent = '发送';
    if (use) use.setAttribute('href', '#i-send');
    /* 2026-12-20：断网也允许点发送 —— 纯文本会进离线发件箱（不再要求先握手成功）。
       仍只在文件上传中禁用；输入为空只弱化、不 disabled（点击会提示） */
    el.sendBtn.disabled = uploading;
    if (uploading || !hasContent) el.sendBtn.classList.add('is-idle');
    else el.sendBtn.classList.remove('is-idle');
    var tip;
    if (uploading) tip = '文件上传中…';
    else if (!hasContent && failedFiles) tip = '文件上传失败，请重试或删除';
    else if (!hasContent) tip = '输入消息或添加附件';
    else if (!connected) tip = '发送（断网先存手机）';
    else tip = '发送';
    el.sendBtn.title = tip;
    el.sendBtn.setAttribute('aria-label', tip);
  }

  function updateHint() {
    if (!el.composerHint) return;
    var conn = C.state.conn;
    var txt;
    if (S.busy) txt = '正在生成回答，点「停止」可中断';
    else if (attachmentsUploading()) txt = '文件上传中…';
    else if (OBX.length) txt = '待发送 ' + OBX.length + ' 条 · 连上电脑后自动发送';
    else if (conn === 'ok') txt = '';                 /* 2026-12-18：底部不再显示「消息只经过你的电脑」 */
    else if (conn === 'checking') txt = '正在与电脑握手';
    else txt = '与电脑握手成功后才能发送';
    el.composerHint.textContent = txt;
    syncComposerVar();                  /* vc91：提示行出现/消失会改变 composer 高度 → 更新 toast 底距变量 */
  }

  /* vc96：conn 变 ok 时把当前非对话视图的数据刷新一次（任务/分享/简报/文件/电脑/影像各自导出的 refresh） */
  function refreshCurrentViewOnReconnect() {
    try {
      if (!S.view || S.view === 'chat' || S.view === 'localimg') return;
      var api = viewApi(S.view);
      if (!api) return;
      if (S.view === 'tasks') { if (typeof api.refreshAll === 'function') api.refreshAll(true); }
      else if (S.view === 'brief' && typeof api.refresh === 'function') api.refresh(false);
      else if (typeof api.refresh === 'function') api.refresh(true);
    } catch (e) { /* 忽略：视图刷新失败不影响重连 */ }
  }

  function onConn() {
    var st = C.state;
    var cameOnline = (S._connAnnounce !== 'ok' && st.conn === 'ok');
    if (st.conn === 'ok' && st.hs && st.hs.mode) S.knownMode = st.hs.mode;
    updateConnUI();
    syncOfflineBar();                   /* vc91：离线横幅跟随握手状态（电脑页不显示） */
    updateSendBtn();
    updateHint();
    updateEmpty();
    if (S.sheetOpen) updateSheetInfo();
    if (st.conn !== S._connAnnounce) {
      S._connAnnounce = st.conn;
      if (st.conn === 'ok') announce('已连接电脑');
      else if (st.conn === 'fail') announce('与电脑握手失败：' + (st.err || ''));
      else announce('正在与电脑握手');
    }
    if (st.conn === 'ok') {
      refreshPerm();                     /* vc93：握手成功后取真实权限并显示「全部权限 / 只读」 */
      if (!S.restoreDone && !S.messages.length && !S.busy) {
        restoreLast();
      } else if (S.restoreDone && S.messages.length) {
        /* 重连/握手刷新后：挂上仍在跑的 job、同步审批（vc96：不再被 S.busy 挡住） */
        checkJobAfterRestore();
        pollPendingOnce(true, S.pendingEpoch);
      }
      if (cameOnline) refreshCurrentViewOnReconnect();
      obxKick();   /* 2026-12-20：连上了就试着发离线存下的消息（restore 未完成时 obxFlush 会等） */
    } else {
      S.perm = null;
      renderPermChip();
    }
  }

  function onConnPill() {
    var conn = C.state.conn;
    if (conn === 'fail') {
      C.handshake(true).catch(noop);
    } else if (conn === 'ok') {
      setView('computer');              /* vc91：连接正常 → 电脑页（电脑状态 Sheet 仍由任务页 #taskRes 打开） */
    }
  }

  /* =========================================================
   * 空态
   * ======================================================= */
  function greetText() {
    var h = new Date().getHours();
    if (h >= 0 && h < 5) return '凌晨好';
    if (h >= 5 && h < 11) return '早上好';
    if (h >= 11 && h < 13) return '中午好';
    if (h >= 13 && h < 18) return '下午好';
    return '晚上好';
  }

  function emptyHTML() {
    var st = C.state;
    var hs = st.hs || {};
    if (st.conn === 'ok') {
      var model = hs.modelName || hs.model || '';
      return '<div class="empty__inner">' +
        '<p class="empty__greet">' + esc(greetText()) + '</p>' +
        '<h2 class="empty__title">有什么可以帮你？</h2>' +
        '<p class="empty__desc">消息直达电脑上的本地模型，不经过云端。</p>' +
        (model ? '<div class="empty__model"><span>' + esc(model) + '</span></div>' : '') +
        '</div>';
    }
    if (st.conn === 'checking') {
      return '<div class="empty__inner empty__inner--checking">' +
        '<div class="empty__spinner" aria-hidden="true"></div>' +
        '<h2 class="empty__title">正在与电脑握手…</h2>' +
        '<p class="empty__desc">正在确认电脑上的本地模型，连接成功后就可以发消息。</p>' +
        '</div>';
    }
    var err = st.err || '连不上电脑';
    var hint;
    if (st.errKind === 'noconfig') hint = '到右上角「设置」填写电脑地址与令牌。';
    else if (st.errKind === 'auth') hint = '令牌被电脑拒绝，到「设置」里更新访问令牌。';
    else if (st.errKind === 'offline') hint = '确认电脑已开机、工作台在运行，并且和手机在同一网络（或地址可从外网访问）。';
    else if (st.errKind === 'timeout') hint = '电脑响应太慢，稍后再试一次。';
    else hint = '点下方按钮再握一次手，或到「设置」里检查连接配置。';
    return '<div class="empty__inner">' +
      '<h2 class="empty__title">连不上电脑</h2>' +
      '<p class="empty__desc empty__desc--err">' + esc(err) + '</p>' +
      '<p class="empty__hint">' + esc(hint) + '</p>' +
      '<div class="empty__actions">' +
        '<button type="button" class="btn btn--primary" id="emptyRetry" data-act="retry">' + C.icon('refresh') + '<span>重新握手</span></button>' +
        '<button type="button" class="btn btn--ghost" data-act="settings">' + C.icon('sliders') + '<span>连接设置</span></button>' +
      '</div>' +
      '</div>';
  }

  function updateEmpty() {
    if (!el.empty || !el.thread) return;
    updateSessPickTitle();
    var has = S.messages.length > 0;
    if (has) {
      el.thread.hidden = false;
      el.empty.hidden = true;
      if (S._emptySig !== '') {
        el.empty.innerHTML = '';
        S._emptySig = '';
      }
      updateFab();
      return;
    }
    el.thread.hidden = true;
    el.empty.hidden = false;
    var st = C.state;
    var hs = st.hs || {};
    var sig = st.conn + '|' + (st.err || '') + '|' + (hs.modelName || hs.model || '') + '|' + (S.knownMode || hs.mode || '') + '|' + (hs.base || '');
    if (sig === S._emptySig) {
      updateFab();
      return;
    }
    S._emptySig = sig;
    el.empty.innerHTML = emptyHTML();
    updateFab();
  }

  function onEmptyClick(ev) {
    var n = ev.target;
    while (n && n !== el.empty) {
      if (n.getAttribute && n.getAttribute('data-act')) break;
      n = n.parentNode;
    }
    if (!n || n === el.empty) return;
    var act = n.getAttribute('data-act');
    if (act === 'retry') C.handshake(true).catch(noop);
    else if (act === 'settings') openSheet();
  }

  /* =========================================================
   * 滚动
   * ======================================================= */
  function nearBottom() {
    if (!el.thread || el.thread.hidden) return true;
    var d = el.thread.scrollHeight - el.thread.scrollTop - el.thread.clientHeight;
    return d < 120;
  }

  function updateFab() {
    if (!el.fab) return;
    var show = false;
    if (S.view === 'chat' && S.messages.length > 0 && el.thread && !el.thread.hidden && !nearBottom()) {
      show = el.thread.scrollHeight - el.thread.clientHeight > 60;
    }
    el.fab.hidden = !show;
  }

  function scrollBottom() {
    if (el.thread && !el.thread.hidden) el.thread.scrollTop = el.thread.scrollHeight;
    updateFab();
  }

  function maybeScroll() {
    if (!S.stick) { updateFab(); return; }
    if (S.scrollQueued) return;
    S.scrollQueued = true;
    var run = function () {
      S.scrollQueued = false;
      if (S.stick) scrollBottom();
      else updateFab();
    };
    if (typeof global.requestAnimationFrame === 'function') global.requestAnimationFrame(run);
    else setTimeout(run, 16);
  }

  function onThreadScroll() {
    S.stick = nearBottom();
    if (!S.stick && el.thread) S.savedScroll = el.thread.scrollTop;
    updateFab();
  }

  /* =========================================================
   * 消息渲染
   * ======================================================= */
  function normalizeContent(content) {
    var texts = [];
    var images = [];
    if (typeof content === 'string') {
      texts.push(content);
    } else if (content && typeof content.length === 'number' && typeof content !== 'string') {
      for (var i = 0; i < content.length; i++) {
        var p = content[i];
        if (p == null) continue;
        if (typeof p === 'string') { texts.push(p); continue; }
        var type = p.type || '';
        if (type === 'text' || type === 'input_text') {
          if (p.text != null) texts.push(String(p.text));
        } else if (type === 'image_url') {
          var u = p.image_url;
          if (u && typeof u === 'object') u = u.url;
          if (u) images.push(String(u));
        } else if (type === 'image' || type === 'input_image') {
          var u2 = p.url || p.image_url || p.source && p.source.url;
          if (u2) images.push(String(u2));
        }
      }
    } else if (content && typeof content === 'object') {
      if (content.text != null) texts.push(String(content.text));
    }
    return { text: texts.join('\n'), images: images };
  }

  function safeImgUrl(u) {
    u = String(u || '');
    if (/^data:image\//i.test(u)) return u;
    if (/^https?:\/\//i.test(u)) return u;
    if (/^\/(?!\/)/.test(u) || /^\.\//.test(u)) return u;
    return '';
  }

  function userNodeHTML(m) {
    var imgs = [];
    (m.images || []).forEach(function (u) {
      var s = safeImgUrl(u);
      if (s) imgs.push(s);
    });
    var text = m.text || '';
    var h = '<div class="msg msg--user" data-i="' + m.idx + '">';
    if (imgs.length || text) {
      h += '<div class="msg__bubble' + (!text ? ' msg__bubble--imgonly' : '') + '">';
      if (imgs.length) {
        h += '<div class="msg__imgs">';
        imgs.forEach(function (u) {
          h += '<img class="msg__img" src="' + esc(u) + '" alt="图片" loading="lazy">';
        });
        h += '</div>';
      }
      if (text) h += '<div class="msg__text">' + esc(text) + '</div>';
      h += '</div>';
    }
    if (m.at && C.fmtTime) h += '<div class="msg__time">' + esc(C.fmtTime(m.at)) + '</div>';
    h += '</div>';
    return h;
  }

  function isWriteTool(name) {
    return /(write|edit|apply|run|exec)/i.test(String(name || ''));
  }

  function fmtToolText(v) {
    if (v == null) return '';
    var s;
    if (typeof v === 'string') s = v;
    else { try { s = JSON.stringify(v, null, 2); } catch (e) { s = String(v); } }
    if (s.length > 12000) s = s.slice(0, 12000) + '\n…（已截断）';
    return s;
  }

  function briefText(v) {
    if (v == null || v === '') return '';
    var s;
    if (typeof v === 'string') s = v;
    else { try { s = JSON.stringify(v); } catch (e) { s = String(v); } }
    s = s.replace(/\s+/g, ' ').replace(/^\s+|\s+$/g, '');
    if (s.length > 60) s = s.slice(0, 60) + '…';
    return s;
  }

  function toolSummary(steps) {
    var names = [];
    steps.forEach(function (s) {
      var n = s.name || '工具';
      if (names.indexOf(n) < 0) names.push(n);
    });
    var txt = names.join(' · ');
    if (txt.length > 42) txt = txt.slice(0, 42) + '…';
    return txt;
  }

  function stepIcon(status) {
    if (status === 'running') return '<svg class="icon is-spin" aria-hidden="true"><use href="#i-refresh"></use></svg>';
    if (status === 'failed') return C.icon('alert');
    return C.icon('check');
  }

  function stepLabel(st, runningRow, failRow) {
    var label = runningRow ? '运行中' : (failRow ? '失败' : '完成');
    if (!runningRow && st.ms != null && st.ms !== '') {
      var ms = fmtMs(st.ms);
      if (ms) label += ' · ' + ms;
    }
    return label;
  }

  function procHTML(a, open) {
    var steps = a.steps || [];
    var n = steps.length;
    var title = n ? ('过程 ' + n + ' 步') : '思考过程';
    var live = !!(a.streaming && !a.finalized);
    var h = '<div class="proc' + (live ? ' is-live' : '') + '" data-open="' + (open ? '1' : '0') + '">';
    h += '<button type="button" class="proc__head" data-act="proc" aria-expanded="' + (open ? 'true' : 'false') + '">';
    h += '<span class="proc__dot" aria-hidden="true"></span>';
    h += '<span class="proc__title">' + esc(title) + '</span>';
    if (n) h += '<span class="proc__sum">' + esc(toolSummary(steps)) + '</span>';
    h += '<span class="proc__toggle">' + (open ? '收起' : '展开') + '</span>';
    h += C.icon('chevron', 'proc__chev');
    h += '</button>';
    h += '<div class="proc__body">';
    if (a.think) {
      h += '<div class="proc__think-wrap"><div class="proc__think-label">思考过程</div><div class="proc__think">' + esc(a.think) + '</div></div>';
    }
    steps.forEach(function (st, i) {
      var key = 's' + i;
      var stOpen = !!a.stepOpen[key];
      var mut = isWriteTool(st.name);
      var phase = st.phase || '';
      var state = st.state || '';
      var runningRow = phase !== 'done' && !a.finalized;
      var failRow = phase === 'done' && state === 'fail';
      /* 用户主动拒绝（审批点拒绝）不是「失败」：步骤显示「已拒绝」，不标红 */
      var deniedRow = failRow && /用户拒绝|已拒绝|拒绝|denied/i.test(String(st.preview || '') + ' ' + String(st.args || ''));
      if (deniedRow) failRow = false;
      var status = runningRow ? 'running' : (deniedRow ? 'denied' : (failRow ? 'failed' : 'done'));
      var label = runningRow ? '运行中' : (deniedRow ? '已拒绝' : (failRow ? '失败' : '完成'));
      if (!runningRow && st.ms != null && st.ms !== '') {
        var msTxt = fmtMs(st.ms);
        if (msTxt) label += ' · ' + msTxt;
      }
      var brief = briefText(st.args != null && st.args !== '' ? st.args : st.preview);
      h += '<div class="proc__step' + (mut ? ' is-mut' : '') + '" data-state="' + status + '" data-mut="' + (mut ? '1' : '0') + '" data-open="' + (stOpen ? '1' : '0') + '">';
      h += '<button type="button" class="proc__row" data-act="step" data-i="' + i + '" aria-expanded="' + (stOpen ? 'true' : 'false') + '">';
      h += '<span class="proc__ic" aria-hidden="true">' + stepIcon(status) + '</span>';
      h += '<span class="proc__name">' + esc(st.name || '工具') + '</span>';
      if (brief) h += '<span class="proc__arg">' + esc(brief) + '</span>';
      if (mut) h += '<span class="proc__tag">写操作</span>';
      h += '<span class="proc__state">' + esc(label) + '</span>';
      h += C.icon('chevron', 'proc__chev');
      h += '</button>';
      h += '<div class="proc__detail">';
      var argsText = fmtToolText(st.args);
      var previewText = fmtToolText(st.preview);
      if (argsText) h += '<div class="proc__kv"><span class="proc__k">参数</span><span class="proc__v">' + esc(argsText) + '</span></div>';
      if (previewText) h += '<div class="proc__kv"><span class="proc__k">结果</span><span class="proc__v">' + esc(previewText) + '</span></div>';
      if (!argsText && !previewText) {
        h += '<div class="proc__kv"><span class="proc__k">说明</span><span class="proc__v">' + (runningRow ? '正在执行…' : '没有更多细节') + '</span></div>';
      }
      h += '</div></div>';
    });
    h += '</div></div>';
    return h;
  }

  function footHTML(a) {
    var metaParts = [];
    if (a.endedAt && C.fmtTime) metaParts.push(C.fmtTime(a.endedAt));
    else if (a.startedAt && C.fmtTime) metaParts.push(C.fmtTime(a.startedAt));
    if (a.endedAt && a.startedAt) metaParts.push('— ' + fmtDur(a.endedAt - a.startedAt));
    if (a.model) metaParts.push(a.model);
    var h = '<div class="msg__foot">';
    if (a.status === 'stopped') {
      h += '<span class="msg__flag msg__flag--stop">已停止</span>';
    } else if (a.status === 'error') {
      h += '<span class="msg__flag msg__flag--err">未完成</span>';
    }
    if (metaParts.length) h += '<span class="msg__meta">' + esc(metaParts.join(' · ')) + '</span>';
    h += '<span class="msg__spacer"></span>';
    if (a.text) {
      h += '<button type="button" class="msg__copy" data-act="copy" data-i="' + a.idx + '" aria-label="复制" title="复制">' +
        C.icon('copy') +
        '<span class="msg__copy-label">复制</span>' +
      '</button>';
    }
    /* S1-C：错误/被停止的未完成块才有“重试”；点过一次后旧失败记录不再出按钮。 */
    if ((a.status === 'error' || a.status === 'stopped') && !a._retried) {
      h += '<button type="button" class="msg__copy msg__retry" data-act="retry" data-i="' + a.idx +
        '" aria-label="重试" title="重试"><span>重试</span></button>';
    }
    h += '</div>';
    return h;
  }

  /* Sprint1：给已渲染的 markdown 代码块加「复制代码」按钮（包裹 .prewrap，不改 markdown 输出） */
  function decorateCodeBlocks(col) {
    if (!col || !col.querySelectorAll) return;
    var pres = col.querySelectorAll('.msg__body--md pre');
    for (var i = 0; i < pres.length; i++) {
      var pre = pres[i];
      if (pre.parentNode && pre.parentNode.classList && pre.parentNode.classList.contains('prewrap')) continue;
      var wrap = document.createElement('div');
      wrap.className = 'prewrap';
      pre.parentNode.insertBefore(wrap, pre);
      wrap.appendChild(pre);
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'precopy';
      btn.setAttribute('data-act', 'precopy');
      btn.setAttribute('aria-label', '复制代码');
      btn.innerHTML = C.icon('copy') + '<span class="precopy__label">复制</span>';
      wrap.appendChild(btn);
    }
  }

  /* vc96 task-10：对话里出现的生成图（/api/pc/job/image?...）复用 pc-core 的影像本地缓存：
     命中 IDB → objectURL（离线也能看）；未命中 → 网络取 blob 存 IDB 再换 objectURL。只处理 <img src>。 */
  function hydrateJobImgs(root) {
    try {
      if (!root || !root.querySelectorAll || !C.hydrateImgs) return;
      var imgs = root.querySelectorAll('img[src]');
      for (var i = 0; i < imgs.length; i++) {
        var s = imgs[i].getAttribute('src');
        if (s && /^\/api\/pc\/job\/image\?/.test(s)) {
          imgs[i].removeAttribute('src');
          imgs[i].setAttribute('data-wbsrc', s);
        }
      }
      C.hydrateImgs(root);
    } catch (e) { /* 忽略：缓存增强失败不影响显示 */ }
  }

  function renderAssistant(a) {
    if (!a || !a.node) return;
    var col = a.node.querySelector('.msg__col');
    if (!col) return;
    var openProc = a.procUser != null ? !!a.procUser : !!(a.streaming && !a.finalized);
    var hasProc = (a.steps && a.steps.length) || a.think;
    var streaming = !!(a.streaming && !a.finalized);
    var h = '';
    if (hasProc) h += procHTML(a, openProc);
    if (a.notices && a.notices.length) {
      h += '<div class="msg__notices">';
      a.notices.forEach(function (n) { h += '<div class="mnotice">' + esc(n) + '</div>'; });
      h += '</div>';
    }
    if (a.stage && !a.finalized && (a.stageActive || !a.text)) {
      h += '<div class="msg__stage" role="status">' +
        '<span class="msg__stage-dots" aria-hidden="true"><i></i><i></i><i></i></span>' +
        '<span class="msg__stage-text">' + esc(a.stage) + '</span>' +
        '</div>';
    }
    if (a.text) {
      if (streaming) {
        h += '<div class="msg__body msg__body--streaming"><span class="msg__streamtext">' + esc(a.text) + '</span><span class="msg__caret" aria-hidden="true"></span></div>';
      } else {
        h += '<div class="msg__body msg__body--md">' + C.markdown(a.text) + '</div>';
      }
    } else if (a.finalized && a.status === 'done' && !a.error) {
      h += '<div class="msg__body msg__body--empty">电脑没有返回正文。</div>';
    }
    if (a.error) {
      var heading = a.preDispatch ? '消息未发送' : (a.text ? '回答中断' : '没有收到回答');
      h += '<div class="msg__error" role="alert">' + C.icon('alert') +
        '<div class="msg__error-copy"><strong>' + esc(heading) + '</strong>' +
        '<span>' + esc(a.error) + (a.errorCode ? '<em>' + esc(a.errorCode) + '</em>' : '') + '</span>' +
        '</div></div>';
    }
    if (a.finalized && (a.text || a.error || a.status === 'stopped')) {
      h += footHTML(a);
    }
    col.innerHTML = h;
    if (a.finalized && !streaming) decorateCodeBlocks(col);
    hydrateJobImgs(col);
  }

  function createAssistantNode(a) {
    var node = document.createElement('div');
    node.className = 'msg msg--assistant';
    node.setAttribute('data-i', String(a.idx));
    node.innerHTML = '<div class="msg__avatar" aria-hidden="true">PC</div><div class="msg__col"></div>';
    a.node = node;
    if (el.thread) el.thread.appendChild(node);
    trimThread();
    renderAssistant(a);
  }

  function appendMessageNode(m) {
    if (!el.thread) return;
    if (m.role === 'user') {
      var tmp = document.createElement('div');
      tmp.innerHTML = userNodeHTML(m);
      hydrateJobImgs(tmp);
      var node = tmp.firstElementChild;
      if (!node) return;
      m.node = node;
      el.thread.appendChild(node);
    } else {
      createAssistantNode(m);
      return;
    }
    trimThread();
  }

  function trimThread() {
    if (!el.thread) return;
    while (el.thread.children.length > MAX_NODES) {
      el.thread.removeChild(el.thread.firstElementChild);
    }
  }

  function msgFromNode(node) {
    while (node && node !== el.thread) {
      if (node.classList && node.classList.contains('msg')) {
        var idx = parseInt(node.getAttribute('data-i'), 10);
        return S.messages[idx] || null;
      }
      node = node.parentNode;
    }
    return null;
  }

  function onThreadClick(ev) {
    /* Sprint1：点对话里的图片打开大图查看器 */
    var tn = ev.target;
    if (tn && tn.tagName === 'IMG' && el.thread && el.thread.contains(tn)) {
      if (tn.classList.contains('msg__img') || (tn.closest && tn.closest('.msg__body--md'))) {
        openImageViewer(tn.currentSrc || tn.src || '');
        return;
      }
    }
    var node = ev.target;
    var act = null;
    while (node && node !== el.thread) {
      if (node.getAttribute && node.getAttribute('data-act')) { act = node; break; }
      node = node.parentNode;
    }
    if (!act) return;
    var name = act.getAttribute('data-act');
    if (name === 'precopy') {
      var wrap = act.parentNode;
      var codeEl = wrap && wrap.querySelector ? wrap.querySelector('pre code') : null;
      if (codeEl) doCopy(codeEl.innerText || codeEl.textContent || '', act);
      return;
    }
    if (name === 'copy') {
      var idx = parseInt(act.getAttribute('data-i'), 10);
      var cm = S.messages[idx];
      if (cm && cm.text) doCopy(cm.text, act);
      return;
    }
    if (name === 'retry') {
      var ridx = parseInt(act.getAttribute('data-i'), 10);
      retryAssistant(S.messages[ridx]);
      return;
    }
    var m = msgFromNode(act);
    if (!m || m.role !== 'assistant') return;
    if (name === 'proc') {
      var cur = m.procUser != null ? !!m.procUser : !!(m.streaming && !m.finalized);
      m.procUser = !cur;
      renderAssistant(m);
      updateFab();
      return;
    }
    if (name === 'step') {
      var i = parseInt(act.getAttribute('data-i'), 10);
      if (!(i >= 0)) return;
      var key = 's' + i;
      m.stepOpen[key] = !m.stepOpen[key];
      renderAssistant(m);
      updateFab();
    }
  }

  function legacyCopy(text) {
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
      document.body.removeChild(ta);
      return !!ok;
    } catch (e3) {
      return false;
    }
  }

  function copyText(text) {
    try {
      if (global.navigator && global.navigator.clipboard && global.navigator.clipboard.writeText) {
        return global.navigator.clipboard.writeText(text).then(function () { return true; }, function () { return legacyCopy(text); });
      }
    } catch (e) { /* 忽略 */ }
    return Promise.resolve(legacyCopy(text));
  }

  function doCopy(text, btn) {
    copyText(text).then(function (ok) {
      if (ok) {
        C.toast('已复制', 'ok');
        if (btn) {
          var label = btn.querySelector('.msg__copy-label') || btn.querySelector('.precopy__label');
          if (label) {
            label.textContent = '已复制';
            setTimeout(function () {
              if (label && label.parentNode) label.textContent = '复制';
            }, 1500);
          }
        }
      } else {
        C.toast('复制失败，请长按正文手动复制', 'warn');
      }
    });
  }

  /* =========================================================
   * S1-C：对话重试 / 引用 / 长按操作（复制、引用、重新发送）
   * ======================================================= */
  function userMsgForAssistant(a) {
    if (!a) return null;
    var u = S.messages[a.idx - 1];
    if (u && u.role === 'user') return u;
    for (var i = (a.idx || 0) - 1; i >= 0; i--) {
      if (S.messages[i] && S.messages[i].role === 'user') return S.messages[i];
    }
    return null;
  }

  function quoteReset() {
    QUOTE_PREFIX = '';
    if (el.quoteBar) el.quoteBar.hidden = true;
  }

  function quoteBarEnsure() {
    if (el.quoteBar || !el.composer) return el.quoteBar;
    var bar = document.createElement('div');
    bar.id = 'quoteBar';
    bar.hidden = true;
    bar.style.cssText = 'margin:0 0 6px;padding:5px 10px;border-radius:10px;border:1px solid rgba(139,180,255,.35);background:rgba(90,140,255,.1);color:#cfd9ea;font-size:12px;line-height:1.5;';
    bar.innerHTML = '<span>引用一条消息（已加到输入框最前）</span> '
      + '<button type="button" id="quoteCancelBtn" style="border:1px solid rgba(255,255,255,.22);border-radius:8px;background:transparent;color:inherit;font-size:11px;padding:2px 8px;">取消引用</button>';
    el.composer.insertBefore(bar, el.outbox || el.composer.firstChild);
    el.quoteBar = bar;
    return bar;
  }

  function quoteBarSync() {
    if (!el.quoteBar || !el.input) return;
    var cur = String(el.input.value || '');
    if (!QUOTE_PREFIX || cur.indexOf(QUOTE_PREFIX) !== 0) {
      if (QUOTE_PREFIX) QUOTE_PREFIX = '';
      el.quoteBar.hidden = true;
    } else {
      el.quoteBar.hidden = false;
    }
  }

  function quoteMessage(m) {
    if (!m || !m.text || !el.input) return;
    var q = String(m.text).split(/\r?\n/).map(function (line) { return '> ' + line; }).join('\n') + '\n\n';
    var cur = String(el.input.value || '');
    if (QUOTE_PREFIX && cur.indexOf(QUOTE_PREFIX) === 0) cur = cur.slice(QUOTE_PREFIX.length);
    el.input.value = q + cur;
    QUOTE_PREFIX = q;
    quoteBarEnsure();
    el.quoteBar.hidden = false;
    autoGrow();
    updateSendBtn();
    try { el.input.focus(); } catch (e) { /* 忽略 */ }
    try { el.input.setSelectionRange(el.input.value.length, el.input.value.length); } catch (e) { /* 忽略 */ }
    C.toast('已引用到输入框最前', 'ok');
  }

  function quoteCancel() {
    if (!el.input) return;
    var cur = String(el.input.value || '');
    if (QUOTE_PREFIX && cur.indexOf(QUOTE_PREFIX) === 0) {
      el.input.value = cur.slice(QUOTE_PREFIX.length);
    }
    quoteReset();
    autoGrow();
    updateSendBtn();
    updateHint();
    try { el.input.focus(); } catch (e) { /* 忽略 */ }
  }

  /* 真正“重试”按钮：已发出的请求用新 client_msg_id 重新发问（保留旧失败记录）；
     尚未发出的 draft 走原地重跑，复用原 client_msg_id。 */
  function retryAssistant(a) {
    if (!a || S.busy || a._retried) return;
    var u = userMsgForAssistant(a);
    if (!u || u.role !== 'user') { C.toast('找不到这条提问，无法重试', 'warn'); return; }
    if ((u.images && u.images.length) || (u.obxAtts && u.obxAtts > 0)) {
      C.toast('带图片/附件的消息请重新选择后发送', 'warn');
      return;
    }
    var txt = String(u.text || '');
    if (!txt) { C.toast('原消息没有可重试的文本', 'warn'); return; }

    if (!a.requestAttempted && u.unsent) {
      var fresh = makeAssistantObj();
      fresh.idx = a.idx;
      fresh.clientMsgId = u.clientMsgId || a.clientMsgId || obxNewId();
      fresh._obxId = a._obxId || '';
      fresh.node = a.node;
      S.messages[a.idx] = fresh;
      S.currentMsg = fresh;
      S.busy = true; C.state.busy = true;
      S.stopRequested = false; S.streamStarted = false; S.ctl = null;
      ++S.sendSeq;
      keepalive(true);
      renderAssistant(fresh);
      updateSendBtn(); updateHint(); updateEmpty();
      runTurn(fresh, u).catch(function (err) { handleTurnFailure(fresh, err); });
      return;
    }

    if (C.state.conn !== 'ok') {
      var q = obxEnqueue(txt);
      if (q) {
        a._retried = true;
        renderAssistant(a);
        C.toast('网络不稳，重试已存手机，连上电脑后自动发送', 'warn');
        updateSendBtn(); updateHint();
        try { C.handshake(false, { silent: true }).catch(noop); } catch (e) { /* 忽略 */ }
      } else {
        C.toast('手机本机存储已满/不可用，重试没存下', 'error');
      }
      return;
    }

    a._retried = true;
    renderAssistant(a);
    S.busy = true; C.state.busy = true;
    S.stopRequested = false; S.streamStarted = false; S.ctl = null;
    ++S.sendSeq;
    keepalive(true);
    updateSendBtn(); updateHint();
    beginTurn(txt, [], { clientMsgId: obxNewId() });
  }

  /* 长按用户消息 → 复制 / 引用 / 重新发送。重发先塞回输入框再走 send()，
     从而和普通发送、离线 Outbox 完全同一条路，不绕过 S1-A。 */
  function resendMessage(m) {
    if (S.busy) { C.toast('正在处理上一条，稍后再试', 'warn'); return; }
    if (!m || !m.text) return;
    if ((m.images && m.images.length) || (m.obxAtts && m.obxAtts > 0)) {
      C.toast('带图片/附件的消息请重新选择后发送', 'warn'); return;
    }
    if (S.attachments && S.attachments.length) {
      C.toast('当前附件栏不为空：请先发送或清除附件再重发', 'warn'); return;
    }
    if (!el.input) return;
    el.input.value = String(m.text);
    el.input.dispatchEvent(new Event('input', { bubbles: true }));
    send();
  }

  function closeUserMenu() {
    if (userMenuEl) userMenuEl.style.display = 'none';
    userMenuMsg = null;
  }

  function openUserMenu(m) {
    if (!m || m.role !== 'user' || !m.text) return;
    if (!userMenuEl) {
      var box = document.createElement('div');
      box.id = 'userMenu';
      box.style.cssText = 'position:fixed;top:0;left:0;right:0;bottom:0;z-index:3000;display:none;align-items:flex-end;justify-content:center;background:rgba(0,0,0,.35);';
      var bs = 'display:block;width:100%;text-align:left;border:0;border-radius:10px;background:transparent;color:#e8e8e8;font-size:15px;padding:13px 12px;';
      box.innerHTML = '<div style="width:100%;max-width:520px;margin:12px;padding:10px;border-radius:16px;background:#1c1d22;box-shadow:0 10px 30px rgba(0,0,0,.45);">'
        + '<div id="userMenuText" style="font-size:12px;opacity:.65;padding:4px 10px 8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;"></div>'
        + '<button type="button" data-um="copy" style="' + bs + '">复制</button>'
        + '<button type="button" data-um="quote" style="' + bs + '">引用</button>'
        + '<button type="button" data-um="resend" style="' + bs + '">重新发送</button>'
        + '<button type="button" data-um="cancel" style="' + bs + 'color:#9aa0ad;">取消</button>'
        + '</div>';
      box.addEventListener('click', function (ev) {
        var t = ev.target;
        while (t && t !== box && !(t.getAttribute && t.getAttribute('data-um'))) t = t.parentNode;
        if (!t || t === box) { closeUserMenu(); return; }
        var act = t.getAttribute('data-um');
        var mm = userMenuMsg;
        closeUserMenu();
        if (!mm) return;
        if (act === 'copy') {
          copyText(mm.text).then(function (ok) { C.toast(ok ? '已复制' : '复制失败，请长按正文手动复制', ok ? 'ok' : 'warn'); });
        } else if (act === 'quote') {
          quoteMessage(mm);
        } else if (act === 'resend') {
          resendMessage(mm);
        }
      });
      document.body.appendChild(box);
      userMenuEl = box;
    }
    userMenuMsg = m;
    var tx = $('userMenuText');
    if (tx) tx.textContent = String(m.text || '').replace(/\s+/g, ' ').slice(0, 100);
    userMenuEl.style.display = 'flex';
  }

  function _lpCancel() {
    if (_lpTimer) { clearTimeout(_lpTimer); _lpTimer = null; }
  }
  function onThreadPointerDown(ev) {
    if (ev.pointerType === 'mouse' && ev.button && ev.button !== 0) return;
    var n = ev.target && ev.target.closest ? ev.target.closest('.msg--user') : null;
    if (!n) return;
    _lpCancel();
    _lpX = ev.clientX || 0; _lpY = ev.clientY || 0;
    _lpTimer = setTimeout(function () {
      _lpTimer = null;
      var mm = msgFromNode(n);
      if (mm && mm.role === 'user') openUserMenu(mm);
    }, 500);
  }
  function onThreadPointerMove(ev) {
    if (!_lpTimer) return;
    if (Math.abs((ev.clientX || 0) - _lpX) > 10 || Math.abs((ev.clientY || 0) - _lpY) > 10) _lpCancel();
  }
  function onThreadPointerUp() { _lpCancel(); }
  function onThreadContextMenu(ev) {
    var n = ev.target && ev.target.closest ? ev.target.closest('.msg--user') : null;
    if (!n) return;
    ev.preventDefault();
    _lpCancel();
    var mm = msgFromNode(n);
    if (mm && mm.role === 'user') openUserMenu(mm);
  }

  function onThreadImgError(ev) {
    var t = ev.target;
    if (t && t.classList && t.classList.contains('msg__img')) {
      t.style.display = 'none';
    }
  }

  /* Sprint1：图片大图查看（点开遮罩，点任意处/返回键关闭） */
  function openImageViewer(src) {
    if (!src) return;
    var box = $('imgview');
    var img = $('imgviewImg');
    if (!box || !img) return;
    img.src = src;
    box.hidden = false;
    if (document.body) document.body.classList.add('imgview-open');
  }
  function closeImageViewer() {
    var box = $('imgview');
    if (!box || box.hidden) return;
    box.hidden = true;
    if (document.body) document.body.classList.remove('imgview-open');
    var img = $('imgviewImg');
    if (img) img.removeAttribute('src');
  }

  /* =========================================================
   * 第二轮：保活 / 工具审批 / 断线续跑
   * ======================================================= */
  function makeAssistantObj() {
    return {
      role: 'assistant', placeholder: true, idx: 0,
      status: 'pending', streaming: true, finalized: false,
      text: '', think: '', steps: [], notices: [], stage: '正在连接电脑…', stageActive: true,
      startedAt: Date.now(), endedAt: 0, model: '', error: '', errorCode: '',
      gotError: false, preDispatch: false, doneSeen: false, requestAttempted: false,
      procUser: null, stepOpen: {}, node: null, _rt: null,
      resuming: false, resumed: false
    };
  }

  /* ---- 保活：每次发送/续跑配对一次 {on:true} / {on:false}；切后台/切生图不关 ---- */
  function keepalive(on) {
    try {
      if (on) {
        if (S.keepAliveOn) return;
        S.keepAliveOn = true;
        C.post('/api/keepalive', { on: true }).catch(noop);
      } else {
        if (!S.keepAliveOn) return;
        S.keepAliveOn = false;
        C.post('/api/keepalive', { on: false }).catch(noop);
      }
    } catch (e) { /* 忽略：保活失败不影响对话 */ }
  }

  /* ---- 工具审批 ---- */
  function pendingKey(p) {
    if (!p) return '';
    if (p.id != null && p.id !== '') return 'id:' + p.id;
    if (p.tool_call_id != null && p.tool_call_id !== '') return 'tc:' + p.tool_call_id;
    if (p.call_id != null && p.call_id !== '') return 'tc:' + p.call_id;
    var nm = p.name || p.tool || p.title || '';
    return nm ? ('nm:' + nm) : '';
  }

  function extractPending(j) {
    if (!j || typeof j !== 'object') return [];
    var raw = null;
    if (j.pending != null) raw = j.pending;
    else if (j.approvals != null) raw = j.approvals;
    else if (j.items != null) raw = j.items;
    else if (j.data != null && typeof j.data === 'object') raw = (j.data.pending != null ? j.data.pending : j.data);
    if (!raw) return [];
    if (!Array.isArray(raw)) raw = [raw];
    var out = [];
    raw.forEach(function (x) {
      if (x && typeof x === 'object') out.push(x);
    });
    return out;
  }

  function pendingActionTitle(p) {
    return String(p.title || p.name || p.tool || p.description || '工具调用');
  }

  function pendingDetailText(p) {
    var d = '';
    if (p.detail != null && p.detail !== '') d = typeof p.detail === 'string' ? p.detail : briefText(p.detail);
    if (!d && p.path != null && p.path !== '') d = String(p.path);
    if (!d) {
      var src = p.args != null ? p.args : (p.arguments != null ? p.arguments : p.params);
      if (src != null && src !== '') {
        var s;
        if (typeof src === 'string') s = src;
        else { try { s = JSON.stringify(src); } catch (e) { s = String(src); } }
        s = String(s).replace(/\s+/g, ' ').replace(/^\s+|\s+$/g, '');
        d = s.length > 140 ? s.slice(0, 140) + '…' : s;
      }
    }
    if (d.length > 400) d = d.slice(0, 400) + '…';
    return d;
  }

  function renderApproveBar() {
    if (!el.approveBar) return;
    if (!S.pending) {
      el.approveBar.hidden = true;
      if (el.chatView) el.chatView.classList.remove('has-approve');
      S._pendingToastKey = '';
      return;
    }
    var p = S.pending;
    var title = pendingActionTitle(p);
    var detail = pendingDetailText(p);
    if (el.approveAction) el.approveAction.textContent = title;
    if (el.approveDetail) {
      if (detail) {
        el.approveDetail.hidden = false;
        el.approveDetail.textContent = detail;
      } else {
        el.approveDetail.hidden = true;
        el.approveDetail.textContent = '';
      }
    }
    if (el.approveAllow) el.approveAllow.disabled = !!S.approveBusy;
    if (el.approveDeny) el.approveDeny.disabled = !!S.approveBusy;
    el.approveBar.hidden = false;
    if (el.chatView) el.chatView.classList.add('has-approve');
    if (S.stick && S.view === 'chat') maybeScroll();
  }

  function setPending(list) {
    list = Array.isArray(list) ? list : [];
    if (!list.length) {
      S.pendingList = [];
      S.pending = null;
      renderApproveBar();
      return;
    }
    S.pendingList = list;
    S.pending = list[0];
    renderApproveBar();
    var k = pendingKey(S.pending);
    if (S.view !== 'chat' && k && k !== S._pendingToastKey) {
      S._pendingToastKey = k;
      C.toast('Agent 请求确认，切回对话处理', 'warn');
    }
  }

  function answerPending(allow) {
    if (S.approveBusy || !S.pending) return;
    var p = S.pending;
    var body = { approve: !!allow };
    if (p.id != null && p.id !== '') body.id = p.id;
    if (p.tool_call_id != null && p.tool_call_id !== '') body.tool_call_id = p.tool_call_id;
    body.session_id = p.session_id || S.sessionId || '';
    S.approveBusy = true;
    renderApproveBar();
    C.post('/api/pc/agent/approve', body, { timeout: 20000 }).then(function (j) {
      S.approveBusy = false;
      if (j && j.ok === false) {
        renderApproveBar();
        C.toast((j && j.error) || '审批失败，请重试', 'error');
        return;
      }
      var k = pendingKey(p);
      if (k) S.handledPending[k] = true;
      var list = [];
      S.pendingList.forEach(function (x) { if (x !== p) list.push(x); });
      S.pendingList = list;
      S.pending = list[0] || null;
      renderApproveBar();
      C.toast(allow ? '已允许' : '已拒绝', 'ok');
      if (S.busy) pollPendingOnce(false, S.pendingEpoch);
    }, function (e) {
      S.approveBusy = false;
      renderApproveBar();
      C.toast('审批失败：' + ((e && e.message) || '请求失败'), 'error');
    });
  }

  function pollPendingOnce(force, epoch) {
    if (S.pendingFetching) return;
    if (!force && !S.busy) return;
    if (epoch == null) epoch = S.pendingEpoch;
    S.pendingFetching = true;
    C.get('/api/pc/agent/pending', { timeout: 8000 }).then(function (j) {
      S.pendingFetching = false;
      if (epoch !== S.pendingEpoch) return;
      if (!force && !S.busy) return;
      if (!j || j.ok === false) return;
      var list = extractPending(j).filter(function (p) {
        var k = pendingKey(p);
        return !(k && S.handledPending[k]);
      });
      setPending(list);
    }, function () {
      S.pendingFetching = false;
    });
  }

  function stopPendingPoll(clear) {
    if (S.pendingTimer) {
      clearInterval(S.pendingTimer);
      S.pendingTimer = null;
    }
    S.pendingEpoch++;
    S.pendingFetching = false;
    if (clear) {
      S.pendingList = [];
      S.pending = null;
      S.approveBusy = false;
      renderApproveBar();
    }
  }

  function startPendingPoll() {
    stopPendingPoll(false);
    var epoch = S.pendingEpoch;
    pollPendingOnce(true, epoch);
    S.pendingTimer = setInterval(function () { pollPendingOnce(false, epoch); }, PENDING_POLL_MS);
  }

  /* ---- 断线续跑（/api/pc/agent/job） ---- */
  function jobInfo(j) {
    if (!j || typeof j !== 'object') return null;
    if (j.ok === false) {
      return {
        ok: false, notFound: true, running: false, done: false, explicitNotRunning: false,
        text: null, error: (j.error || ''), status: '', code: (j.code || j.kind || '')
      };
    }
    var o = (j.job && typeof j.job === 'object') ? j.job : j;
    var running;
    if (typeof o.running === 'boolean') running = o.running;
    else if (typeof o.done === 'boolean') running = !o.done;
    else if (o.status != null && o.status !== '') {
      var st = String(o.status);
      if (/^(running|queued|pending|waiting|active|started|in_progress)$/i.test(st)) running = true;
      else if (/^(done|complete|completed|finished|success|succeeded|interrupted|error|failed|cancelled|canceled|none|idle|stopped)$/i.test(st)) running = false;
    }
    if (running === undefined && o.state != null && o.state !== '') {
      var sa = String(o.state);
      running = /^(running|queued|pending|waiting|active)$/i.test(sa);
    }
    var text = null;
    if (typeof o.text === 'string') text = o.text;
    else if (typeof o.content === 'string') text = o.content;
    else if (typeof o.answer === 'string') text = o.answer;
    var error = '';
    if (typeof o.error === 'string') error = o.error;
    else if (o.error && typeof o.error === 'object') error = o.error.message || o.error.error || '';
    var status = String(o.status || o.state || '');
    if (!error && (/^(error|failed)$/i.test(status) || /^error$/i.test(String(o.state || '')))) error = o.message || '任务出错';
    var doneFlag = o.done === true || /^(done|complete|completed|finished|success|succeeded)$/i.test(status);
    return {
      ok: true, notFound: false,
      running: running === true,
      done: doneFlag,
      explicitNotRunning: running === false,
      text: text, error: error, status: status,
      code: String(o.error_code || o.errorCode || o.code || '')
    };
  }

  function failJob(a, msg, code) {
    if (!a || a.finalized) return;
    a.error = msg || '任务出错';
    a.errorCode = code || '';
    a.gotError = true;
    a.preDispatch = false;
    finalize(a, 'error');
  }

  function attachJobState(a, info) {
    if (typeof info.text === 'string' && info.text.length) a.text = info.text;
    a.resumed = true;
    a.stage = RESUME_TEXT;
    a.stageActive = true;
    renderAssistant(a);
    maybeScroll();
  }

  function pollJobLoop(a, sid, fallbackMsg, fallbackCode) {
    var fails = 0;
    function tick() {
      if (a.finalized || S.stopRequested) return Promise.resolve();
      if (S.currentMsg && S.currentMsg !== a) return Promise.resolve();
      return C.delay(JOB_POLL_MS).then(function () {
        if (a.finalized || S.stopRequested) return;
        if (S.sessionId && S.sessionId !== sid) return;
        return C.get('/api/pc/agent/job?session_id=' + encodeURIComponent(sid), { timeout: 10000 }).then(function (j) {
          if (a.finalized || S.stopRequested) return;
          var info = jobInfo(j);
          if (!info || info.notFound) {
            failJob(a, (info && info.error) || fallbackMsg, (info && info.code) || fallbackCode || 'E_JOB');
            return;
          }
          fails = 0;
          if (info.running) {
            attachJobState(a, info);
            return tick();
          }
          if (info.error) { failJob(a, info.error, info.code || 'E_JOB'); return; }
          var hasText = typeof info.text === 'string' && info.text.length > 0;
          if (hasText) a.text = info.text;
          if (hasText || info.done) {
            a.resumed = true;
            finalize(a, 'done');
            return;
          }
          failJob(a, fallbackMsg, fallbackCode || 'E_JOB');
        }, function (e) {
          if (a.finalized || S.stopRequested) return;
          fails++;
          if (fails >= 5) { failJob(a, fallbackMsg, fallbackCode || 'E_IO'); return; }
          return tick();
        });
      });
    }
    return tick();
  }

  /* SSE 非用户中断：先查 job；running 则挂上去每 2s 轮询；查不到/error 走原有错误处理 */
  function resumeAfterDrop(a, errText, origCode) {
    if (!a || a.finalized || a.resuming || S.stopRequested) return;
    a.resuming = true;
    var sid = S.sessionId || '';
    if (!sid) { failJob(a, errText, origCode || 'E_STREAM'); return; }
    setStage(a, '连接断开，正在确认 PC 任务…');
    C.get('/api/pc/agent/job?session_id=' + encodeURIComponent(sid), { timeout: 10000 }).then(function (j) {
      if (a.finalized || S.stopRequested || S.currentMsg !== a) return;
      var info = jobInfo(j);
      if (!info || info.notFound) {
        failJob(a, errText, (info && info.code) || origCode || 'E_STREAM');
        return;
      }
      if (info.running) {
        attachJobState(a, info);
        pollJobLoop(a, sid, errText, origCode);
        return;
      }
      if (info.error) { failJob(a, info.error, info.code || 'E_JOB'); return; }
      var hasText = typeof info.text === 'string' && info.text.length > 0;
      if (hasText || info.done) {
        if (hasText) a.text = info.text;
        a.resumed = true;
        finalize(a, 'done');
        return;
      }
      failJob(a, errText, origCode || 'E_STREAM');
    }, function () {
      if (a.finalized || S.stopRequested) return;
      failJob(a, errText, origCode || 'E_STREAM');
    });
  }

  /* 页面加载恢复会话 / 切回前台 / 重连后：挂上仍在跑的 job 或同步最终文本 */
  function attachRunningJob(sid, info) {
    if (S.busy || S.sessionId !== sid || C.state.conn !== 'ok') return;
    if (S.lastStopAt && Date.now() - S.lastStopAt < 15000) return;
    var last = S.messages[S.messages.length - 1];
    var a = null;
    if (last && last.role === 'assistant') {
      if (!last.finalized || last.streaming || last.status === 'pending') return;
      a = last;
      a.finalized = false;
      a.streaming = true;
      a.status = 'pending';
      a.placeholder = true;
      a.error = '';
      a.errorCode = '';
      a.gotError = false;
      a.doneSeen = false;
      a.preDispatch = false;
      a.endedAt = 0;
      a.resuming = false;
      a.resumed = true;
      a.startedAt = Date.now();
      a.steps = a.steps || [];
      a.notices = a.notices || [];
      a.think = a.think || '';
      a.stepOpen = a.stepOpen || {};
      a.procUser = null;
      if (!a.node) createAssistantNode(a);
    } else {
      a = makeAssistantObj();
      a.idx = S.messages.length;
      a.resumed = true;
      a.requestAttempted = true;
      S.messages.push(a);
      createAssistantNode(a);
    }
    if (typeof info.text === 'string' && info.text.length) a.text = info.text;
    a.stage = RESUME_TEXT;
    a.stageActive = true;
    S.currentMsg = a;
    S.busy = true;
    C.state.busy = true;
    S.stopRequested = false;
    S.streamStarted = true;
    S.ctl = null;
    S.stick = true;
    renderAssistant(a);
    updateEmpty();
    updateSendBtn();
    updateHint();
    updateFab();
    scrollBottom();
    keepalive(true);
    startPendingPoll();
    pollJobLoop(a, sid, '与电脑的连接中断了，请重试', 'E_JOB');
  }

  function applyJobTextOnLoad(text) {
    if (!text) return;
    var last = S.messages[S.messages.length - 1];
    if (last && last.role === 'assistant') {
      if (last.streaming || last.status === 'pending' || !last.finalized) return;
      if (last.text === text) return;
      last.text = text;
      last.content = text;
      last.status = 'done';
      last.error = '';
      last.errorCode = '';
      last.gotError = false;
      renderAssistant(last);
      updateFab();
    } else if (last && last.role === 'user') {
      var a = makeAssistantObj();
      a.idx = S.messages.length;
      a.text = text;
      a.content = text;
      a.stage = '';
      a.stageActive = false;
      a.finalized = true;
      a.streaming = false;
      a.placeholder = false;
      a.status = 'done';
      a.startedAt = 0;
      a.endedAt = 0;
      S.messages.push(a);
      createAssistantNode(a);
      updateEmpty();
      updateFab();
      maybeScroll();
    }
  }

  function handleJobErrorOnLoad(msg, code) {
    if (!msg) return;
    var last = S.messages[S.messages.length - 1];
    if (last && last.role === 'assistant') {
      if (last.streaming || last.status === 'pending' || !last.finalized) failJob(last, msg, code);
      return;
    }
    if (last && last.role === 'user') {
      var a = makeAssistantObj();
      a.idx = S.messages.length;
      a.error = msg;
      a.errorCode = code || '';
      a.gotError = true;
      a.preDispatch = false;
      a.stage = '';
      a.stageActive = false;
      a.finalized = true;
      a.streaming = false;
      a.placeholder = false;
      a.status = 'error';
      a.startedAt = 0;
      a.endedAt = 0;
      S.messages.push(a);
      createAssistantNode(a);
      updateEmpty();
      maybeScroll();
    }
  }

  function checkJobAfterRestore() {
    /* vc96：不再用 S.busy 挡 job 补查 —— 流还活着时 SSE 空闲看门狗（45s）会兜底；这里只做 jobChecking/jobCheckAt 去重 */
    if (C.state.conn !== 'ok' || !S.sessionId) return;
    if (!S.messages.length) return;
    if (S.lastStopAt && Date.now() - S.lastStopAt < 15000) return;
    if (S.jobChecking) return;
    if (S.jobCheckAt && Date.now() - S.jobCheckAt < 2500) return;
    S.jobChecking = true;
    S.jobCheckAt = Date.now();
    var sid = S.sessionId;
    C.get('/api/pc/agent/job?session_id=' + encodeURIComponent(sid), { timeout: 10000 }).then(function (j) {
      S.jobChecking = false;
      if (S.sessionId !== sid || C.state.conn !== 'ok') return;
      if (S.lastStopAt && Date.now() - S.lastStopAt < 15000) return;
      var info = jobInfo(j);
      if (!info || info.notFound) return;
      if (info.running) { attachRunningJob(sid, info); return; }
      if (info.error) { handleJobErrorOnLoad(info.error, info.code); return; }
      if (typeof info.text === 'string' && info.text.length) applyJobTextOnLoad(info.text);
    }, function () {
      S.jobChecking = false;
    });
  }

  function afterRestore() {
    if (C.state.conn !== 'ok' || !S.messages.length) return;
    checkJobAfterRestore();
    pollPendingOnce(true, S.pendingEpoch);
  }

  function onForeground() {
    if (document.hidden) return;
    shareInboxPoll();                   /* S1-D：回前台拉本地分享收件箱（本地 LocalServer，不依赖 PC 在线） */
    shareDeepLinkPoll();                /* S1-B：通知点开后消费一次性深链 */
    obxKick();                          /* 2026-12-20：回前台也试一把离线发件箱 */
    if (C.state.conn !== 'ok' || !S.messages.length) return;
    /* vc96：不因 S.busy 提前 return —— 卡住/被杀后回前台也能自己补查 job 接上结果（流活着时由 SSE 看门狗兜底） */
    if (S.lastStopAt && Date.now() - S.lastStopAt < 15000) return;
    checkJobAfterRestore();
    pollPendingOnce(true, S.pendingEpoch);
  }

  /* =========================================================
   * 会话恢复 / 新对话
   * ======================================================= */
  /* ---- 2026-12-17：PC 端模型切换 / 会话管理（设置面板）---- */
  function fmtDT(v) {
    if (!v) return '';
    var d = new Date(Number(v) * 1000);
    if (isNaN(d.getTime())) d = new Date(v);
    if (isNaN(d.getTime())) return '';
    return C.pad2(d.getMonth() + 1) + '-' + C.pad2(d.getDate()) + ' ' + C.pad2(d.getHours()) + ':' + C.pad2(d.getMinutes());
  }

  function loadPcModels() {
    var box = $('pcModels');
    if (!box) return;
    if (C.state.conn !== 'ok') { box.innerHTML = '<div class="kv__v">未连接电脑</div>'; return; }
    box.innerHTML = '<div class="kv__v">读取中…</div>';
    C.get('/api/pc/models', { timeout: 15000 }).then(function (j) {
      var b = $('pcModels');
      if (!b) return;
      if (!j || j.ok === false) {
        b.innerHTML = '<div class="kv__v">' + C.esc((j && (j.message || j.error)) || '读取模型失败') + '</div>';
        return;
      }
      var cur = (j.current && j.current.text_script) || '';
      var sw = j.switching || {};
      var list = j.text || [];
      var h = '';
      if (sw.active) h += '<div class="kv"><span class="kv__k">切换中</span><span class="kv__v">' + C.esc(sw.phase || '') + ' ' + (Number(sw.progress) || 0) + '%</span></div>';
      if (!list.length) h += '<div class="kv__v">没有可切换的文本模型</div>';
      for (var i = 0; i < list.length; i++) {
        var m = list[i] || {};
        var isCur = !!(m.script && cur && m.script === cur);
        var bad = (m.installed === false);
        h += '<div class="kv" style="align-items:center">' +
             '<span class="kv__v"><b>' + C.esc(m.name || m.id) + '</b>' + (isCur ? ' · 当前' : '') +
             (m.note ? '<br><small>' + C.esc(m.note) + '</small>' : '') +
             (bad ? '<br><small>缺文件：' + C.esc((m.missing || []).join('、')) + '</small>' : '') + '</span>' +
             (isCur ? '' : '<button type="button" class="btn btn--ghost btn--sm" data-pcmodel="' + C.esc(m.id) + '"' + (bad ? ' disabled' : '') + '>切换</button>') +
             '</div>';
      }
      b.innerHTML = h;
      var btns = b.querySelectorAll('[data-pcmodel]');
      for (var k = 0; k < btns.length; k++) {
        btns[k].addEventListener('click', function () {
          var btn = this;
          var id = btn.getAttribute('data-pcmodel') || '';
          if (!id) return;
          if (btn.getAttribute('data-arm') !== '1') {
            btn.setAttribute('data-arm', '1');
            btn.textContent = '确认切换';
            return;
          }
          btn.disabled = true;
          btn.textContent = '切换中…';
          C.post('/api/pc/models/switch', { id: id }, { timeout: 30000 }).then(function (r) {
            if (r && r.ok === false) { C.toast((r && (r.message || r.error)) || '切换失败', 'error'); loadPcModels(); return; }
            C.toast((r && r.message) || ('已开始切换到 ' + id), 'ok');
            loadPcModels();
          }, function (e) {
            C.toast('切换失败：' + ((e && e.message) || '请求失败'), 'error');
            loadPcModels();
          });
        });
      }
    }, function () {
      var b2 = $('pcModels');
      if (b2) b2.innerHTML = '<div class="kv__v">读取失败（网络）</div>';
    });
  }

  /* 2026-12-21：历史会话移到顶栏；手机本地缓存（目录全量 + 最近/打开过的正文），断网可看。 */
  var SESS_LIST_CACHE_KEY = 'wb_sessions_cache_v1';
  var SESS_BODY_CACHE_PREFIX = 'wb_session_body_v1_';
  var SESS_BODY_META_KEY = 'wb_sessbody_meta_v1';
  var SESS_BODY_BUDGET = 2500000;          /* UI-02：正文缓存总量预算（字符）；超出按 LRU 淘汰最久未用的 */
  var _histPrefetchRunning = false;
  var _sessCacheWarned = false;
  function _sessListCacheRead() {
    try { var o = JSON.parse(global.localStorage.getItem(SESS_LIST_CACHE_KEY) || 'null');
      return (o && Array.isArray(o.items)) ? o : null; } catch (e) { return null; }
  }
  function _sessListCacheWrite(arr) {
    try { global.localStorage.setItem(SESS_LIST_CACHE_KEY, JSON.stringify(
      { at: Date.now(), items: (arr || []).slice(0, 200) })); } catch (e) { /* 配额满不阻塞在线 */ }
  }
  function _sessBodyMetaRead() {
    try {
      var o = JSON.parse(global.localStorage.getItem(SESS_BODY_META_KEY) || 'null');
      if (o && typeof o === 'object' && !Array.isArray(o)) return o;
    } catch (e) { /* 忽略 */ }
    return {};
  }
  function _sessBodyMetaWrite(m) {
    try { global.localStorage.setItem(SESS_BODY_META_KEY, JSON.stringify(m)); return true; } catch (e) { return false; }
  }
  function _sessBodyMetaTotal(m) {
    var t = 0;
    for (var k in m) if (Object.prototype.hasOwnProperty.call(m, k)) t += Number(m[k] && m[k].n) || 0;
    return t;
  }
  function _sessBodyCacheWarn() {
    if (_sessCacheWarned) return;
    _sessCacheWarned = true;
    try { if (C.toast) C.toast('本机缓存已满，旧会话缓存已清理', 'warn'); } catch (e) { /* 忽略 */ }
  }
  /* 淘汰最久未用的正文，直到总量回到预算内；keepId 是刚写入/刚访问的那条，不动它 */
  function _sessBodyEvict(meta, keepId) {
    var keys = [];
    for (var k in meta) if (Object.prototype.hasOwnProperty.call(meta, k)) keys.push(k);
    keys.sort(function (a, b) { return (Number(meta[a] && meta[a].at) || 0) - (Number(meta[b] && meta[b].at) || 0); });
    var total = _sessBodyMetaTotal(meta);
    for (var i = 0; i < keys.length && total > SESS_BODY_BUDGET; i++) {
      var id = keys[i];
      if (id === keepId) continue;
      total -= Number(meta[id] && meta[id].n) || 0;
      try { global.localStorage.removeItem(SESS_BODY_CACHE_PREFIX + id); } catch (e2) { /* 忽略 */ }
      delete meta[id];
    }
    return total;
  }
  function _sessBodyCachePut(sObj) {
    if (!sObj || !sObj.id) return;
    var raw;
    try { raw = JSON.stringify(sObj); } catch (e) { return; }
    if (raw.length > 1500000) return;
    var id = String(sObj.id);
    var meta = _sessBodyMetaRead();
    meta[id] = { at: Date.now(), n: raw.length };
    _sessBodyEvict(meta, id);
    var ok = false;
    try { global.localStorage.setItem(SESS_BODY_CACHE_PREFIX + id, raw); ok = true; }
    catch (e1) {
      /* 配额不够（实际配额小于预算）：把其它最旧的清掉再试一次；仍失败就放弃本条并提示一次 */
      _sessBodyEvict(meta, id);
      try { global.localStorage.setItem(SESS_BODY_CACHE_PREFIX + id, raw); ok = true; } catch (e3) { ok = false; }
    }
    if (!ok) {
      try { global.localStorage.removeItem(SESS_BODY_CACHE_PREFIX + id); } catch (e4) { /* 忽略 */ }
      delete meta[id];
      _sessBodyMetaWrite(meta);
      _sessBodyCacheWarn();
      return;
    }
    if (!_sessBodyMetaWrite(meta)) {
      try { global.localStorage.removeItem(SESS_BODY_CACHE_PREFIX + id); } catch (e5) { /* 忽略 */ }
      delete meta[id];
      _sessBodyCacheWarn();
    }
  }
  function _sessBodyCacheGet(id) {
    try {
      var raw = global.localStorage.getItem(SESS_BODY_CACHE_PREFIX + id);
      if (!raw) return null;
      try {
        var meta = _sessBodyMetaRead();
        if (meta[id]) meta[id].at = Date.now();
        else { meta[id] = { at: Date.now(), n: raw.length }; _sessBodyEvict(meta, id); }
        _sessBodyMetaWrite(meta);
      } catch (e0) { /* LRU 触摸失败不影响读取 */ }
      return JSON.parse(raw);
    } catch (e) { return null; }
  }
  function _sessBodyCacheForget(id) {
    try { global.localStorage.removeItem(SESS_BODY_CACHE_PREFIX + id); } catch (e) {}
    try { var meta = _sessBodyMetaRead(); if (meta[id]) { delete meta[id]; _sessBodyMetaWrite(meta); } } catch (e2) { /* 忽略 */ }
  }
  function _histInfo(txt) { var n = $('histSyncInfo'); if (n) n.textContent = txt; }
  function _histPrefetch(arr) {
    if (_histPrefetchRunning || C.state.conn !== 'ok') return;
    var want = [];
    for (var i = 0; i < arr.length && i < 24; i++) {
      var x = arr[i] || {};
      var c = _sessBodyCacheGet(x.id);
      if (!c || Number(c.updated || 0) + 0.001 < Number(x.updated || 0)) want.push(x);
    }
    if (!want.length) return;
    _histPrefetchRunning = true;
    var n = 0;
    function step() {
      if (!want.length || C.state.conn !== 'ok') { _histPrefetchRunning = false; return; }
      var x = want.shift();
      C.get('/api/pc/session/get?id=' + encodeURIComponent(x.id), { timeout: 15000 }).then(function (j) {
        if (j && j.ok !== false && j.session) { _sessBodyCachePut(j.session); n++; }
      }, function () {}).then(function () {
        setTimeout(step, 30);
      });
    }
    setTimeout(step, 100);
  }
  function renderPcSessions(arr) {
    var b = $('pcSessList');
    if (!b) return;
    if (!arr.length) { b.innerHTML = '<div class="kv__v">电脑上还没有会话</div>'; return; }
    var h = '';
    for (var i = 0; i < arr.length; i++) {
      var x = arr[i] || {};
      var cur = !!(S.sessionId && x.id === S.sessionId);
      var title = String(x.title || '(无标题)');
      if (title.length > 42) title = title.slice(0, 42) + '…';
      var cached = !!_sessBodyCacheGet(x.id);
      h += '<div class="kv sessrow" style="align-items:center;gap:8px">' +
           '<button type="button" class="sessrow__main" data-pcsess="' + C.esc(x.id) + '">' +
             '<b>' + C.esc(title) + '</b>' + (cur ? ' · 当前' : '') +
             '<small>' + C.esc(fmtDT(x.updated)) + ' · ' + (Number(x.count) || 0) + ' 条' + (cached ? ' · 已缓存' : '') + '</small>' +
           '</button>' +
           '<span style="flex:none;white-space:nowrap">' +
             '<button type="button" class="btn btn--ghost btn--sm" data-pcsessdel="' + C.esc(x.id) + '">删除</button>' +
           '</span></div>';
    }
    b.innerHTML = h;
    var openBtns = b.querySelectorAll('[data-pcsess]');
    for (var a = 0; a < openBtns.length; a++) {
      openBtns[a].addEventListener('click', function () {
        var id = this.getAttribute('data-pcsess') || '';
        openPcSession(id);
      });
    }
    var delBtns = b.querySelectorAll('[data-pcsessdel]');
    for (var cc = 0; cc < delBtns.length; cc++) {
      delBtns[cc].addEventListener('click', function () {
        var btn = this;
        var id = btn.getAttribute('data-pcsessdel') || '';
        if (!id) return;
        if (C.state.conn !== 'ok') { C.toast('需要连接电脑后才能删除，会同步删除电脑端', 'warn'); return; }
        if (btn.getAttribute('data-arm') !== '1') { btn.setAttribute('data-arm', '1'); btn.textContent = '确认删除'; return; }
        btn.disabled = true;
        btn.textContent = '删除中…';
        C.post('/api/pc/session/delete', { id: id }, { timeout: 15000 }).then(function (r) {
          if (r && r.ok === false) { C.toast((r && (r.message || r.error)) || '删除失败', 'error'); loadPcSessions(); return; }
          C.toast('已删除会话（电脑与手机缓存同步）', 'ok');
          _sessBodyCacheForget(id);
          var cachedList = _sessListCacheRead();
          if (cachedList) { cachedList.items = cachedList.items.filter(function (x) { return x.id !== id; }); _sessListCacheWrite(cachedList.items); }
          if (S.sessionId && S.sessionId === id) {
            S.sessionId = '';
            S.messages = [];
            if (el.thread) el.thread.innerHTML = '';
            try { updateEmpty(); scrollBottom(); } catch (e) { /* 忽略 */ }
          }
          loadPcSessions();
        }, function (e) {
          C.toast('删除失败：' + ((e && e.message) || '请求失败'), 'error');
          loadPcSessions();
        });
      });
    }
  }
  function loadPcSessions() {
    var box = $('pcSessList');
    if (!box) return;
    var cachedList = _sessListCacheRead();
    if (C.state.conn !== 'ok') {
      if (cachedList && cachedList.items.length) {
        renderPcSessions(cachedList.items);
        _histInfo('电脑未连接 · 显示手机缓存目录（' + cachedList.items.length + ' 条），已打开过的正文可离线查看');
      } else {
        box.innerHTML = '<div class="kv__v">未连接电脑；手机还没缓存历史会话</div>';
        _histInfo('电脑未连接');
      }
      return;
    }
    box.innerHTML = '<div class="kv__v">读取中…</div>';
    C.get('/api/pc/sessions', { timeout: 15000 }).then(function (j) {
      var b = $('pcSessList');
      if (!b) return;
      if (!j || j.ok === false) {
        if (cachedList && cachedList.items.length) { renderPcSessions(cachedList.items); _histInfo('电脑返回错误 · 显示手机缓存'); }
        else b.innerHTML = '<div class="kv__v">' + C.esc((j && (j.message || j.error)) || '读取会话失败') + '</div>';
        return;
      }
      var arr = j.sessions || [];
      _sessListCacheWrite(arr);
      renderPcSessions(arr);
      _histInfo('已与电脑同步 · 目录 ' + arr.length + ' 条；最近 24 条与打开过的正文自动存手机');
      _histPrefetch(arr);
    }, function () {
      var b2 = $('pcSessList');
      if (!b2) return;
      if (cachedList && cachedList.items.length) { renderPcSessions(cachedList.items); _histInfo('电脑未连接 · 显示手机缓存目录'); }
      else b2.innerHTML = '<div class="kv__v">读取失败（网络）</div>';
    });
  }

  /* 服务端会话消息带 ts（秒，sessions.py）；恢复历史时还原成毫秒时间戳（Sprint1：历史消息也有时间） */
  function msgTimeMs(m) {
    var t = Number((m && (m.ts != null ? m.ts : m.at)) || 0);
    if (!(t > 0)) return 0;
    return t < 1e12 ? t * 1000 : t;
  }

  function applySessionObject(sObj, id) {
    var msgs = sObj.messages || [];
    var out = [];
    for (var i = 0; i < msgs.length; i++) {
      var m = msgs[i] || {};
      var role = m.role === 'user' ? 'user' : (m.role === 'assistant' ? 'assistant' : '');
      if (!role) continue;
      var norm = normalizeContent(m.content);
      if (!norm.text && !norm.images.length) continue;
      if (role === 'user') {
        out.push({ role: 'user', content: m.content, text: norm.text, images: norm.images, unsent: false, at: msgTimeMs(m) });
      } else {
        out.push({
          role: 'assistant', content: norm.text, text: norm.text,
          status: 'done', streaming: false, finalized: true,
          startedAt: 0, endedAt: msgTimeMs(m), steps: [], notices: [], think: '', model: '',
          procUser: null, stepOpen: {}, error: '', errorCode: '', node: null
        });
      }
    }
    S.sessionId = sObj.id || id;
    S.messages = out;
    for (var k = 0; k < S.messages.length; k++) S.messages[k].idx = k;
    if (el.thread) {
      el.thread.innerHTML = '';
      for (var q = 0; q < S.messages.length; q++) {
        try { appendMessageNode(S.messages[q]); } catch (e) { /* 忽略 */ }
      }
    }
    try { updateEmpty(); updateFab(); scrollBottom(); announce('已切换会话'); } catch (e2) { /* 忽略 */ }
    try { if (typeof afterRestore === 'function') afterRestore(); } catch (e3) { /* 忽略 */ }
    obxKick();
  }

  function openPcSession(id) {
    if (!id) return;
    function show(sObj, fromCache) {
      _sessBodyCachePut(sObj);
      applySessionObject(sObj, id);
      closeSheet();
      if (fromCache) C.toast('电脑未连接，已打开手机缓存会话', 'warn');
    }
    C.get('/api/pc/session/get?id=' + encodeURIComponent(id), { timeout: 15000 }).then(function (j) {
      if (!j || j.ok === false || !j.session) {
        var c = _sessBodyCacheGet(id);
        if (c) { show(c, true); return; }
        C.toast((j && (j.message || j.error)) || '打开会话失败', 'error');
        return;
      }
      show(j.session, false);
    }, function () {
      var c = _sessBodyCacheGet(id);
      if (c) { show(c, true); return; }
      C.toast('打开会话失败（网络）：手机还没缓存这条会话的正文', 'error');
    });
  }

  function restoreLast() {
    if (S.restoreDone) return;
    S.restoreDone = true;
    S.restoring = true;
    var epoch = S.epoch;
    C.get('/api/pc/session/last').then(function (j) {
      if (epoch !== S.epoch) { S.restoring = false; return; }
      if (!j || j.ok === false) { S.restoring = false; S.restoreDone = false; return; } /* 业务失败也允许下次握手再试 */
      if (S.messages.length || S.busy) { S.restoring = false; return; }
      S.sessionId = j.id || S.sessionId || '';
      var msgs = j.messages || [];
      if (!msgs.length) { S.restoring = false; afterRestore(); obxKick(); return; }
      var added = [];
      for (var i = 0; i < msgs.length; i++) {
        var m = msgs[i] || {};
        var role = m.role === 'user' ? 'user' : (m.role === 'assistant' ? 'assistant' : '');
        if (!role) continue;
        var norm = normalizeContent(m.content);
        if (!norm.text && !norm.images.length) continue;
        if (role === 'user') {
          added.push({ role: 'user', content: m.content, text: norm.text, images: norm.images, unsent: false, at: msgTimeMs(m) });
        } else {
          added.push({
            role: 'assistant', content: norm.text, text: norm.text,
            status: 'done', streaming: false, finalized: true,
            startedAt: 0, endedAt: msgTimeMs(m), steps: [], notices: [], think: '', model: '',
            procUser: null, stepOpen: {}, error: '', errorCode: '', node: null
          });
        }
      }
      if (!added.length) { S.restoring = false; afterRestore(); obxKick(); return; }
      S.messages = added;
      el.thread.innerHTML = '';
      for (var k = 0; k < S.messages.length; k++) {
        S.messages[k].idx = k;
        appendMessageNode(S.messages[k]);
      }
      S.stick = true;
      updateEmpty();
      updateFab();
      scrollBottom();
      announce('已恢复上次对话');
      S.restoring = false;
      afterRestore();
      obxKick();   /* 2026-12-20：会话恢复完，再把离线存下的消息发出去 */
    }, function () {
      if (epoch !== S.epoch) { S.restoring = false; return; }
      S.restoring = false;
      S.restoreDone = false; /* 网络失败，下次连上再试 */
    });
  }

  function createSession() {
    return C.post('/api/pc/session', {}).then(function (j) {
      if (j && j.ok !== false && j.id) {
        S.sessionId = j.id;
        return S.sessionId;
      }
      var e = new Error('新建会话失败：' + ((j && j.error) || '电脑没有返回会话 id'));
      e.code = 'E_SESSION';
      throw e;
    }, function (e) {
      var x = new Error('新建会话失败：' + ((e && e.message) || '请求失败'));
      x.code = (e && e.code) || 'E_SESSION';
      throw x;
    });
  }

  function ensureSession() {
    if (S.sessionId) return Promise.resolve(S.sessionId);
    if (S.sessionPromise) {
      return S.sessionPromise.then(function () {
        if (S.sessionId) return S.sessionId;
        return createSession();
      });
    }
    return createSession();
  }

  function newChat() {
    if (S.busy) stop();
    stopPendingPoll(true);
    keepalive(false);
    S.epoch++;
    S.sendSeq++;                        /* 即使 stop() 提前返回，也作废旧 send 的握手回调 */
    S.stopRequested = false;
    S.sessionId = '';
    S.sessionPromise = null;
    if (S.currentMsg && S.currentMsg._rt) { clearTimeout(S.currentMsg._rt); S.currentMsg._rt = null; }   /* UI-11：先清流式渲染定时器再置空 */
    S.messages = [];
    S.currentMsg = null;
    S.attachments.forEach(function (a) { if (a && a.kind === 'file') a.cancelled = true; });
    S.attachments = [];
    S.restoreDone = true;
    S.stick = true;
    S.savedScroll = 0;
    S.lastStopAt = 0;
    S.handledPending = {};
    S._pendingToastKey = '';
    if (S.voiceListening) resetVoice();
    renderAttach();
    if (el.input) { el.input.value = ''; autoGrow(); }
    quoteReset();
    if (el.fileInput) el.fileInput.value = '';
    if (el.thread) el.thread.innerHTML = '';
    updateEmpty();
    updateSendBtn();
    updateHint();
    updateFab();
    if (C.state.conn === 'ok') {
      var epoch = S.epoch;
      var p = C.post('/api/pc/session', {}).then(function (j) {
        if (epoch !== S.epoch) return S.sessionId;
        S.sessionPromise = null;
        if (j && j.ok !== false && j.id) {
          S.sessionId = j.id;
          return S.sessionId;
        }
        S.sessionId = '';
        C.toast('新会话创建失败，发送时会再试', 'warn');
        return '';
      }, function () {
        if (epoch !== S.epoch) return S.sessionId;
        S.sessionPromise = null;
        S.sessionId = '';
        C.toast('新会话创建失败，发送时会再试', 'warn');
        return '';
      });
      S.sessionPromise = p;
    }
  }

  /* =========================================================
   * 发送 / 模式切换 / 流式
   * ======================================================= */
  /* =========================================================
   * 2026-12-20：离线发件箱
   * 旧行为：握手没成功时点发送 → toast「消息未发送」，文字留在输入框（而且连不上时按钮还是灰的）。
   * 新行为：纯文本 → 存 localStorage，输入框上方列「待发送 · 已存手机」；连上电脑自动逐条
   * 按正常流程发出。带图片/文件的仍走原路径（失败留在输入区，不丢）。不依赖服务端改动：
   * 同 session 同 messages 重复 POST，wb_api 的 _agent_ensure_job 本来就会复用同一个 job。
   * ======================================================= */
  function obxLoad() {
    try {
      var o = JSON.parse(global.localStorage.getItem(OUTBOX_KEY) || 'null');
      OBX = (o && Array.isArray(o.items) ? o.items : []).filter(function (x) {
        return x && x.id && typeof x.text === 'string';
      }).map(function (x) {
        /* 上次没发完就退出/被杀：sending 也当 queued 重新来；terminal 失败项保持 needs_attention 等人工动作 */
        x.state = (x.state === 'failed' || x.state === 'needs_attention') ? 'needs_attention' : 'queued';
        x.attempts = Number(x.attempts) || 0;
        x.next_retry_at = Number(x.next_retry_at) || 0;
        x.lastError = x.lastError || '';
        x.source = x.source || 'text';
        return x;
      });
    } catch (e) { OBX = []; }
    obxRender();
  }
  function obxSave() {
    try {
      global.localStorage.setItem(OUTBOX_KEY, JSON.stringify({ v: 1, items: OBX, at: Date.now() }));
      return true;
    } catch (e) { return false; }
  }
  function obxNewId() {
    return 'm-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
  }
  function obxEnqueue(text, opt) {
    opt = opt || {};
    var forcedId = opt.id ? String(opt.id) : '';
    if (forcedId) {
      for (var j = 0; j < OBX.length; j++) if (OBX[j].id === forcedId) return OBX[j];
    }
    var it = { id: forcedId || obxNewId(), sessionId: (opt.sessionId != null ? opt.sessionId : (S.sessionId || '')),
               text: String(text || ''), createdAt: Date.now(), attempts: 0,
               state: 'queued', lastError: '', source: opt.source || 'text',
               next_retry_at: 0, task_id: '' };
    var prev = OBX.slice();
    OBX.push(it);
    if (!obxSave()) { OBX = prev; return null; }
    obxRender(); updateHint();
    return it;
  }
  function obxRemove(id) {
    var n = OBX.length;
    OBX = OBX.filter(function (x) { return x.id !== id; });
    if (OBX.length !== n) { obxSave(); obxRender(); updateHint(); }
  }
  function obxBackoffMs(attempts) {
    var n = Math.max(1, Number(attempts) || 1);
    return Math.min(8000, 1000 * Math.pow(2, Math.min(n - 1, 3)));   /* 1s,2s,4s,8s cap：网络恢复后≤8s 内可再发 */
  }
  function obxComplete(id) {
    if (!id) return;
    var before = OBX.length;
    OBX = OBX.filter(function (x) { return x.id !== id; });
    if (OBX.length !== before) { obxSave(); obxRender(); updateHint(); }
  }
  function obxMarkAttention(id, msg) {
    if (!id) return;
    for (var i = 0; i < OBX.length; i++) {
      if (OBX[i].id === id) {
        OBX[i].state = 'needs_attention';
        OBX[i].lastError = String(msg || '发送失败');
        OBX[i].next_retry_at = 0;
        obxSave(); obxRender(); updateHint();
        return;
      }
    }
  }
  /* 2026-12-21 真机反馈：明明已收到回答，界面还显示“排队/待发送”。
     自愈：当前线程里若已有同一 clientMsgId 的 done 回答，立即从 Outbox 清掉；
     恢复出的历史消息没有 clientMsgId，则用 [文本 + 时间 + 后随 done 回答] 对账。 */
  function obxReconcileSettled() {
    if (!OBX.length || !S.messages || !S.messages.length) return;
    var done = {};
    for (var i = 0; i < S.messages.length; i++) {
      var m = S.messages[i];
      if (m && m.role === 'assistant' && m.finalized && m.status === 'done' &&
          m.clientMsgId && String(m.text || m.content || '').trim()) done[m.clientMsgId] = 1;
    }
    if (!Object.keys(done).length) return;
    var before = OBX.length;
    OBX = OBX.filter(function (x) { return !(x && x.id && done[x.id]); });
    if (OBX.length !== before) { obxSave(); obxRender(); updateHint(); }
  }
  function obxReconcileRestored() {
    if (!OBX.length || !S.messages || !S.messages.length) return;
    var drop = {};
    OBX.forEach(function (it) {
      if (!it || !it.id) return;
      if (it.sessionId && S.sessionId && it.sessionId !== S.sessionId) return;
      for (var i = S.messages.length - 1; i >= 0; i--) {
        var u = S.messages[i];
        if (!u || u.role !== 'user' || !u.text || String(u.text) !== String(it.text)) continue;
        var uAt = Number(u.at) || 0, cAt = Number(it.createdAt) || 0;
        if (uAt > 0 && cAt > 0 && uAt + 3000 < cAt) break;   /* 更早的同文消息不算 */
        for (var j = i + 1; j < S.messages.length; j++) {
          var a = S.messages[j];
          if (!a) continue;
          if (a.role === 'user') break;
          if (a.role === 'assistant' && a.finalized && a.status === 'done' &&
              String(a.text || a.content || '').trim()) { drop[it.id] = 1; break; }
        }
        break;
      }
    });
    if (!Object.keys(drop).length) return;
    var before = OBX.length;
    OBX = OBX.filter(function (x) { return !(x && drop[x.id]); });
    if (OBX.length !== before) { obxSave(); obxRender(); updateHint(); }
  }
  function obxRetry(id) {
    for (var i = 0; i < OBX.length; i++) {
      if (OBX[i].id !== id) continue;
      if (S.busy || obxBusy) { C.toast('正忙，稍后再试', 'warn'); return; }
      OBX[i].id = obxNewId();            /* 用户手动重试 = 新意图，新 client_msg_id */
      OBX[i].state = 'queued';
      OBX[i].attempts = 0;
      OBX[i].next_retry_at = 0;
      OBX[i].lastError = '';
      OBX[i].task_id = '';
      obxSave(); obxRender(); updateHint(); obxKick();
      return;
    }
  }
  function obxRender() {
    var bar = el.outbox;
    if (!bar) return;
    if (!OBX.length) { bar.hidden = true; bar.innerHTML = ''; return; }
    var h = '<div style="font-weight:600;color:#f0b95a;margin-bottom:2px">待发送 · 已存手机（' + OBX.length + '）</div>';
    OBX.forEach(function (it) {
      var other = it.sessionId && S.sessionId && it.sessionId !== S.sessionId;
      var st = it.state === 'sending' ? '正在发送…'
        : ((it.state === 'failed' || it.state === 'needs_attention') ? ('需要处理：' + (it.lastError || '发送失败'))
          : (it.attempts > 0 ? ('网络不稳，已存手机，稍后自动重试（第 ' + it.attempts + ' 次）')
            : (other ? '另一个会话 · 连上电脑后自动发送' : '网络不稳，已存手机，恢复后自动发送')));
      h += '<div style="display:flex;gap:8px;align-items:center;padding:3px 0">'
        + '<span style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">' + C.esc(it.text) + '</span>'
        + '<span style="flex:none;opacity:.75;font-size:11px">' + C.esc(st) + '</span>'
        + ((it.state === 'needs_attention' || it.state === 'failed')
            ? '<button type="button" data-obx="retry" data-id="' + C.esc(it.id) + '" style="flex:none;border:1px solid rgba(255,255,255,.28);border-radius:8px;background:transparent;color:inherit;font-size:11px;padding:2px 7px">重试</button>'
            : '')
        + '<button type="button" data-obx="del" data-id="' + C.esc(it.id) + '" style="flex:none;border:1px solid rgba(255,255,255,.22);border-radius:8px;background:transparent;color:inherit;font-size:11px;padding:2px 7px">删除</button>'
        + '</div>';
    });
    bar.innerHTML = h;
    bar.hidden = false;
  }
  function onOutboxClick(ev) {
    var t = ev.target;
    var btn = t && t.closest ? t.closest('[data-obx]') : null;
    if (!btn) return;
    if (btn.getAttribute('data-obx') === 'del') obxRemove(btn.getAttribute('data-id'));
    else if (btn.getAttribute('data-obx') === 'retry') obxRetry(btn.getAttribute('data-id'));
  }
  function obxEligible(it) {
    if (!it || it.state !== 'queued') return false;
    if (it.next_retry_at && Date.now() < it.next_retry_at) return false;
    if (it.sessionId && S.sessionId && it.sessionId !== S.sessionId) return false;
    return true;
  }
  function obxKick() {
    setTimeout(function () { try { obxFlush(); } catch (e) { log(e); } }, 0);
  }
  function obxFlush() {
    if (document.hidden) return;              /* UI-06：后台不 flush 离线发件箱（回前台/连上电脑会 obxKick） */
    if (obxBusy || S.busy || S.restoring || !S.restoreDone) return;
    if (C.state.conn !== 'ok') return;
    try { obxReconcileSettled(); obxReconcileRestored(); } catch (e) { /* 自愈失败不阻塞正常队列 */ }
    var it = null;
    for (var i = 0; i < OBX.length; i++) { if (obxEligible(OBX[i])) { it = OBX[i]; break; } }
    if (!it) return;
    obxBusy = true;
    try {
      /* 留在队列里标 sending，直到 finalize 再删：这样失败可转 needs_attention，
         pending/在途可显示；若 POST 前断网，obxSalvage 原地回 queued 并排退避。 */
      var itId = String(it.id || '');
      it.state = 'sending';
      it.attempts = (Number(it.attempts) || 0) + 1;
      it.next_retry_at = 0;
      it.lastError = '';
      obxSave(); obxRender(); updateHint();
      S.busy = true;
      C.state.busy = true;
      S.stopRequested = false;
      S.streamStarted = false;
      S.ctl = null;
      ++S.sendSeq;
      keepalive(true);
      updateSendBtn();
      updateHint();
      beginTurn(it.text, [], { clientMsgId: itId, obxId: itId });
      C.toast('已连上电脑，正在发送存下的消息…', 'info');
    } catch (e) {
      log(e);
      var back = obxEnqueue(it.text, { sessionId: it.sessionId, id: itId });
      if (back) { back.state = 'queued'; back.next_retry_at = Date.now() + obxBackoffMs(back.attempts || 1); }
      obxSave(); obxRender();
      obxBusy = false;
      updateSendBtn(); updateHint();
      return;
    }
    obxBusy = false;
  }
  /* 请求还没发出去就失败（握手之后、POST 之前断网）：把这一轮撤回发件箱。
     返回 true = 已收进发件箱，调用方不要再走 failJob。 */
  function obxSalvage(a) {
    if (!a || a.requestAttempted) return false;
    var u = S.messages[a.idx - 1];
    if (!u || u.role !== 'user' || !u.unsent) return false;
    if ((u.images && u.images.length) || u.obxAtts) return false;   /* 带附件的保守处理：仍显示失败 */
    var it = obxEnqueue(u.text, { sessionId: S.sessionId || '', id: u.clientMsgId || '' });
    if (!it) return false;
    it.state = 'queued';
    it.next_retry_at = Date.now() + obxBackoffMs(it.attempts || 1);
    it.lastError = '';
    try { it.text = String(u.text || it.text); } catch (e) { /* 忽略 */ }
    obxSave(); obxRender(); updateHint();
    try { if (u.node && u.node.parentNode) u.node.parentNode.removeChild(u.node); } catch (e) { /* 忽略 */ }
    try { if (a.node && a.node.parentNode) a.node.parentNode.removeChild(a.node); } catch (e) { /* 忽略 */ }
    if (S.messages[a.idx - 1] === u && S.messages[a.idx] === a) S.messages.splice(a.idx - 1, 2);
    a.finalized = true; a.streaming = false; a.gotError = true;
    S.currentMsg = null;
    if (S.ctl) { try { S.ctl.abort(); } catch (e) { /* 忽略 */ } S.ctl = null; }
    S.busy = false; C.state.busy = false; S.streamStarted = false;
    keepalive(false); stopPendingPoll(true);
    updateSendBtn(); updateHint(); updateEmpty(); updateFab();
    return true;
  }
  function obxBoot() {
    if (!el.composer || el.outbox) return;
    var bar = document.createElement('div');
    bar.id = 'outboxBar';
    bar.hidden = true;
    bar.style.cssText = 'margin:0 0 8px;padding:8px 10px;border-radius:12px;border:1px solid rgba(245,183,90,.45);background:rgba(245,183,90,.08);color:#eddcb8;font-size:12.5px;line-height:1.5;';
    el.composer.insertBefore(bar, el.composer.firstChild);
    el.outbox = bar;
    bar.addEventListener('click', onOutboxClick);
    obxLoad();
    obxTimer = setInterval(function () { try { obxFlush(); } catch (e) { log(e); } }, 3000);
  }

  function buildRequestMessages() {
    var out = [];
    S.messages.forEach(function (m) {
      if (m.role === 'user') {
        if (m.unsent) return;
        out.push({ role: 'user', content: m.content });
      } else {
        if (m.status === 'pending') return;
        if (m.status === 'error') return;
        var t = m.text || '';
        if (!t) return;
        out.push({ role: 'assistant', content: t });
      }
    });
    return out;
  }

  function setStage(a, label) {
    if (!a || a.finalized) return;
    a.stage = label;
    a.stageActive = true;
    renderAssistant(a);
    maybeScroll();
  }

  function updateEngineSwitching() {
    /* vc91：顶栏引擎小字已移除；切换提示由消息阶段文案（SWITCH_TEXT）承担 */
  }

  function waitForText(a) {
    var start = Date.now();
    var fails = 0;
    setStage(a, SWITCH_TEXT);
    updateEngineSwitching();
    function loop() {
      if (S.stopRequested || (a && a.finalized)) return Promise.reject(stopErr());
      if (Date.now() - start > MODE_TIMEOUT_MS) {
        var te = new Error('电脑切回文本引擎超时（超过 6 分钟），请稍后重试');
        te.code = 'E_MODE_TIMEOUT';
        return Promise.reject(te);
      }
      return C.delay(POLL_MS).then(function () {
        if (S.stopRequested || (a && a.finalized)) return Promise.reject(stopErr());
        return C.get('/api/pc/mode').then(function (m) {
          if (m && m.ok === false) {
            fails++;
            if (fails >= 3) {
              var e = new Error(m.error || '查询电脑引擎状态失败');
              e.code = m.code || '';
              throw e;
            }
            return loop();
          }
          fails = 0;
          m = m || {};
          var switching = !!m.switching;
          var target = m.target || '';
          var mode = m.mode || '';
          if (mode === 'text' && !switching && !target) return null;
          if (!switching && m.error && mode !== 'text') {
            var e2 = new Error(m.error || '电脑切回文本引擎失败');
            e2.code = m.error_code || '';
            throw e2;
          }
          return loop();
        }, function (e) {
          fails++;
          if (fails >= 3) {
            var e3 = new Error('查询电脑引擎状态失败：' + ((e && e.message) || '网络错误'));
            throw e3;
          }
          return loop();
        });
      });
    }
    return loop();
  }

  function checkAndSwitchMode(a) {
    if (S.stopRequested || a.finalized) return Promise.reject(stopErr());
    setStage(a, '正在确认电脑引擎…');
    return C.get('/api/pc/mode').then(function (m) {
      if (m && m.ok === false) {
        var e = new Error(m.error || '无法确认电脑引擎状态');
        e.code = m.code || '';
        throw e;
      }
      m = m || {};
      var hasMode = !!m.mode;
      var mode = m.mode || (C.state.hs && C.state.hs.mode) || 'text';
    noteMode(hasMode ? mode : null);
      var switchingToImage = !!(m.switching && m.target && m.target !== 'text');
      var needWait = (mode !== 'text') || switchingToImage;
      if (!needWait) return null;
      var alreadyToText = !!(m.switching && m.target === 'text');
      var start;
      if (alreadyToText) {
        start = Promise.resolve(m);
      } else {
        start = C.post('/api/pc/mode', { mode: 'text' }, { timeout: 30000 }).then(function (r) {
          if (r && r.ok === false) {
            var e2 = new Error('电脑拒绝切回文本引擎：' + (r.error || '未知原因'));
            e2.code = r.code || '';
            throw e2;
          }
          return r;
        }, function (e2) {
          var x = new Error('电脑拒绝切回文本引擎：' + ((e2 && e2.message) || '请求失败'));
          x.code = (e2 && e2.code) || '';
          throw x;
        });
      }
      return start.then(function () {
        return waitForText(a);
      }).then(function () {
        noteMode('text');
        try { C.refreshHandshake(); } catch (e3) { /* 忽略 */ }
      }, function (err) {
        noteMode(S.knownMode || null);
        throw err;
      });
    }, function (e) {
      if (isStopErr(e)) throw stopErr();
      var err = new Error('无法确认电脑引擎状态：' + ((e && e.message) || '查询失败'));
      err.code = (e && e.code) || '';
      throw err;
    });
  }

  function onTool(a, t) {
    if (!t) return;
    var name = String(t.name || '工具');
    var round = t.round != null ? t.round : 0;
    var phase = t.phase === 'done' ? 'done' : 'call';
    var steps = a.steps;
    var idx = -1;
    for (var i = steps.length - 1; i >= 0; i--) {
      if (steps[i].name === name && steps[i].round === round) {
        if (phase === 'call' && steps[i].phase === 'done') { idx = -1; }
        else idx = i;
        break;
      }
    }
    if (idx < 0) {
      if (phase === 'call') {
        steps.push({ name: name, round: round, phase: 'call', state: t.state || 'running', ms: null, args: t.args != null ? t.args : '', preview: t.preview != null ? t.preview : '' });
      } else {
        steps.push({ name: name, round: round, phase: 'done', state: t.state || 'ok', ms: t.ms != null ? t.ms : null, args: t.args != null ? t.args : '', preview: t.preview != null ? t.preview : '' });
      }
    } else {
      var st = steps[idx];
      st.phase = phase;
      if (t.state) st.state = t.state;
      if (t.ms != null) st.ms = t.ms;
      if (t.args != null) st.args = t.args;
      if (t.preview != null) st.preview = t.preview;
    }
  }

  function onDelta(a, s) {
    if (!s) return;
    a.text += s;
    a.stageActive = false;
    var body = a.node ? a.node.querySelector('.msg__body') : null;
    var span = a.node ? a.node.querySelector('.msg__streamtext') : null;
    if (body && span && body.classList.contains('msg__body--streaming')) {
      span.textContent = a.text;
    } else {
      renderAssistant(a);
    }
    maybeScroll();
  }

  function scheduleRender(a) {
    if (a._rt) return;
    a._rt = setTimeout(function () {
      a._rt = null;
      if (a.finalized || !a.streaming) return;
      renderAssistant(a);
      maybeScroll();
    }, 140);
  }

  function defaultStage(stage) {
    return stage === 'tool' ? '正在调用工具…' : '正在问 PC 上的模型…';
  }

  function recoverTextFrom(r) {
    if (r == null) return null;
    if (typeof r === 'string') return r;
    if (typeof r !== 'object') return null;
    if (typeof r.text === 'string') return r.text;
    if (typeof r.content === 'string') return r.content;
    return null;
  }

  /* 屏幕上是否已经有一条同样正文的助手消息（排除本轮正在流式的那条） */
  function sameAssistantText(text, exclude) {
    var t = String(text == null ? '' : text).trim();
    if (!t) return null;
    for (var i = S.messages.length - 1; i >= 0; i--) {
      var m = S.messages[i];
      if (!m || m === exclude || m.role !== 'assistant') continue;
      if (String(m.text || m.content || '').trim() === t) return m;
    }
    return null;
  }

  /* recover 帧 = 「上次你不在时跑完的结果，已补上」（PC 在流开始时补发上一轮结果），
     不是本轮正在生成的正文。处理原则：
       · 上一轮回答已经在屏幕上 → 直接忽略（不重复贴、绝不写进本轮流式消息）；
       · 本地缺这条（真的错过了）→ 作为一条独立的历史回答插到本轮消息之前，并附 PC 的补发说明；
       · 其它 session 的补发 → 忽略。 */
  function applyRecover(a, r) {
    if (r == null) return;
    var rt = recoverTextFrom(r);
    if (rt == null || !String(rt).trim()) return;
    var rsid = (typeof r === 'object' && r.session_id != null) ? String(r.session_id) : '';
    if (rsid && S.sessionId && rsid !== String(S.sessionId)) return;
    if (sameAssistantText(rt, a)) return;
    var note = (typeof r === 'object' && r.message != null) ? String(r.message) : '';
    var na = makeAssistantObj();
    na.text = rt;
    na.content = rt;
    if (typeof r === 'object' && typeof r.thinking === 'string') na.think = r.thinking;
    na.stage = '';
    na.stageActive = false;
    na.placeholder = false;
    na.streaming = false;
    na.finalized = true;
    na.status = 'done';
    na.startedAt = 0;
    na.endedAt = 0;
    na.resumed = true;
    na.notices.push(note || '上次你不在时跑完的结果，已补上');
    if (a && !a.finalized && S.messages.indexOf(a) >= 0) {
      /* 插到本轮流式消息之前（DOM 同步移动，不打断当前消息的节点引用） */
      var ai = S.messages.indexOf(a);
      na.idx = ai;
      S.messages.splice(ai, 0, na);
      for (var k = ai + 1; k < S.messages.length; k++) {
        S.messages[k].idx = k;
        if (S.messages[k].node) { try { S.messages[k].node.setAttribute('data-i', String(k)); } catch (e) { /* 忽略 */ } }
      }
      createAssistantNode(na);
      if (el.thread && na.node && a.node && a.node.parentNode === el.thread) {
        try { el.thread.insertBefore(na.node, a.node); } catch (e2) { /* 忽略 */ }
      }
      maybeScroll();
    } else {
      na.idx = S.messages.length;
      S.messages.push(na);
      createAssistantNode(na);
      updateEmpty();
      maybeScroll();
    }
  }

  function handleEvent(a, o) {
    if (!o) return;
    /* recover：PC 补发上一轮结果 —— 独立成条/去重，不覆盖本轮流式正文（见 applyRecover） */
    if (o.recover != null) {
      try { applyRecover(a, o.recover); } catch (eR) { /* 忽略补发异常，不影响本轮流式 */ }
      /* 若同一事件还带 done，则照常收尾本轮 */
      if (o.done && a && !a.finalized) {
        a.doneSeen = true;
        if (o.model) a.model = String(o.model);
        finalize(a, 'done');
      }
      return;
    }
    if (!a || a.finalized) return;
    var needRender = false;
    if (o.model) a.model = String(o.model);
    if (o.stage != null) {
      a.stage = String(o.label || defaultStage(o.stage));
      a.stageActive = true;
      needRender = true;
    }
    if (o.t != null) onDelta(a, String(o.t));
    if (o.replace != null) {
      a.text = String(o.replace);
      a.stageActive = false;
      needRender = true;
    }
    if (o.think != null) {
      a.think += String(o.think);
      scheduleRender(a);
    }
    if (o.tool) {
      onTool(a, o.tool);
      needRender = true;
    }
    if (o.notice != null) {
      a.notices.push(String(o.notice));
      needRender = true;
    }
    /* gate：需要用户确认（阶段行/提示条） */
    if (o.gate != null) {
      var g = o.gate;
      var reason = '';
      if (typeof g === 'string') reason = g;
      else if (g && typeof g === 'object') reason = String(g.reason || g.name || g.detail || g.message || g.label || '');
      a.notices.push('需要确认：' + reason);
      needRender = true;
      announce('需要确认：' + reason);
    }
    /* compact：上下文压缩提示 */
    if (o.compact != null) {
      var cp = o.compact;
      var after = '?';
      if (cp && typeof cp === 'object') {
        if (cp.after != null && cp.after !== '') after = cp.after;
        else if (cp.tokens_after != null) after = cp.tokens_after;
        else if (cp.after_tokens != null) after = cp.after_tokens;
      }
      a.notices.push('上下文压缩 → ' + after + ' token');
      needRender = true;
    }
    if (o.error != null) {
      a.error = String(o.error);
      a.errorCode = o.code ? String(o.code) : '';
      a.gotError = true;
      finalize(a, 'error');
      return;
    }
    if (o.done) {
      a.doneSeen = true;
      if (o.model) a.model = String(o.model);
      finalize(a, a.gotError ? 'error' : 'done');
      return;
    }
    if (needRender) {
      renderAssistant(a);
      maybeScroll();
    }
  }

  function onStreamEnd(a) {
    if (!a || a.finalized || a.resuming) return;
    if (a.gotError) { finalize(a, 'error'); return; }
    if (a.doneSeen) { finalize(a, 'done'); return; }
    if (S.stopRequested) { finalize(a, 'stopped'); return; }
    /* 没收到 done 就结束：可能断线，先查 PC 上的 job 再决定 */
    resumeAfterDrop(a, '与电脑的连接中断了，请重试', 'E_STREAM');
  }

  function finalize(a, status) {
    if (!a || a.finalized) return;
    a.finalized = true;
    a.streaming = false;
    a.status = status;
    a.placeholder = false;
    a.endedAt = Date.now();
    a.stage = '';
    a.stageActive = false;
    if (a._rt) { clearTimeout(a._rt); a._rt = null; }
    a.content = a.text || '';
    if (status === 'error' && !a.error) a.error = '发送失败';
    /* clientMsgId 是队列 id 的权威值；_obxId 只是便捷字段。丢失 _obxId 时也必须清掉已成功项。 */
    var _obxKey = a._obxId || a.clientMsgId || '';
    if (_obxKey) {
      if (status === 'done') obxComplete(_obxKey);
      else if (status === 'error' || status === 'stopped') obxMarkAttention(_obxKey, status === 'stopped' ? '已停止' : (a.error || '发送失败'));
    }
    if (status === 'done' && a.resumed && !a._resumeNote) {
      a._resumeNote = true;
      a.notices.push('连接断开后已接上，回答已完整取回');
    }
    renderAssistant(a);
    var wasCurrent = S.currentMsg === a;
    if (wasCurrent) {
      S.busy = false;
      C.state.busy = false;
      S.currentMsg = null;
      S.ctl = null;
      S.streamStarted = false;
      keepalive(false);
      stopPendingPoll(true);
      updateSendBtn();
      updateHint();
      updateEmpty();
    }
    maybeScroll();
    if (status === 'done') announce('回答完成');
    else if (status === 'stopped') announce('已停止生成');
    else if (status === 'error') announce('回答失败：' + (a.error || ''));
  }

  function handleTurnFailure(a, err) {
    if (!a || a.finalized) return;
    if (S.stopRequested || isStopErr(err)) {
      if (!a.finalized) finalize(a, 'stopped');
      return;
    }
    /* 2026-12-20：断网发生在请求真正发出之前（确认引擎/建会话就失败了）→ 收回离线发件箱，
       不让它显示成「消息未发送」然后丢在聊天记录里。业务错（比如电脑拒绝切回文本）照旧报错。 */
    var _code = String((err && err.code) || '');
    var _msg = String((err && err.message) || '');
    var _netish = C.state.conn !== 'ok' || !_code || /TIMEOUT|E_IO|E_STREAM|E_NET|offline|network|timeout/i.test(_code)
      || /网络|超时|连不上|握手|本机服务无响应|failed to fetch/i.test(_msg);
    if (!a.requestAttempted && _netish && obxSalvage(a)) {
      C.toast('网络不稳，消息已存手机，连上电脑后自动发送', 'warn');
      announce('网络不稳，消息已存手机');
      return;
    }
    a.error = (err && err.message) || '发送失败';
    a.errorCode = (err && err.code) || '';
    if (!a.requestAttempted) a.preDispatch = true;
    a.gotError = true;
    noteMode(S.knownMode || null);
    finalize(a, 'error');
  }

  function runStream(a) {
    if (S.stopRequested || a.finalized) return Promise.reject(stopErr());
    a.requestAttempted = true;
    setStage(a, '正在问 PC 上的模型…');
    var messages = buildRequestMessages();
    /* 2026-12-20 v2：在 POST 前就定下这条用户意图的持久幂等键；重发/回收沿用同 id。
       LocalServer 原生只透传 session_id、不透传额外字段，故线上把幂等键用 \\u0001
       附在 session_id 末尾（服务端 h_agent_stream 入口先拆回）。纯本机 mock 也认这个。 */
    var wireSid = S.sessionId;
    if (a.clientMsgId) wireSid += '\u0001' + a.clientMsgId;
    var body = { messages: messages, session_id: wireSid, max_tokens: 2048 };
    if (a.clientMsgId) body.client_msg_id = a.clientMsgId;
    S.streamStarted = true;
    var signal = S.ctl ? S.ctl.signal : undefined;
    return C.sse('/api/pc/chat', body, {
      onOpen: function () { /* noop */ },
      onEvent: function (o) { handleEvent(a, o); },
      onDone: function () { onStreamEnd(a); }
    }, signal, { idleMs: 45000 }).then(function () {
      onStreamEnd(a);
    }, function (e) {
      if (S.stopRequested || a.finalized || a.resuming) return;
      if (e && e.name === 'AbortError') { finalize(a, 'stopped'); return; }
      var msg = '与电脑的连接中断了：' + ((e && e.message) || '请求失败');
      if (e && e.code && /^HTTP/i.test(String(e.code))) {
        failJob(a, msg, String(e.code));
        return;
      }
      /* 非用户停止的网络/流中断：先查 PC 上的 job，可能仍在跑 */
      resumeAfterDrop(a, msg, (e && e.code) || 'E_STREAM');
    });
  }

  function runTurn(a, userMsg) {
    if (S.stopRequested || a.finalized) return Promise.reject(stopErr());
    setStage(a, '正在确认电脑引擎…');
    return checkAndSwitchMode(a).then(function () {
      if (S.stopRequested || a.finalized) throw stopErr();
      return ensureSession();
    }).then(function () {
      if (S.stopRequested || a.finalized) throw stopErr();
      userMsg.unsent = false;
      return runStream(a);
    });
  }

  function beginTurn(text, atts, opt) {
    if (S.stopRequested) return;
    opt = opt || {};
    var clientMsgId = String(opt.clientMsgId || obxNewId());
    var fullText = text;
    var images = [];
    var textFiles = [];
    var pcFiles = [];
    atts.forEach(function (a) {
      if (!a) return;
      if (a.kind === 'image') {
        images.push(a.dataUrl);
      } else if (a.kind === 'text') {
        textFiles.push(a);
        fullText += (fullText ? '\n\n' : '') + '【文件：' + a.name + '】\n' + a.text;
      } else if (a.kind === 'file') {
        pcFiles.push(a);
        fullText += (fullText ? '\n\n' : '') + '【附件：' + a.name + ' 已上传到 PC：' + (a.path || '') + '（可用 read_file 等工具读取）】';
      }
    });
    var content;
    if (images.length) {
      content = [{ type: 'text', text: fullText }];
      images.forEach(function (u) {
        content.push({ type: 'image_url', image_url: { url: u } });
      });
    } else {
      content = fullText;
    }
    var displayText = text;
    if (textFiles.length) {
      displayText += (displayText ? '\n\n' : '') + textFiles.map(function (a) { return '【文件：' + a.name + '】'; }).join('\n');
    }
    if (pcFiles.length) {
      displayText += (displayText ? '\n\n' : '') + pcFiles.map(function (a) { return '【附件：' + a.name + '】'; }).join('\n');
    }
    var userMsg = {
      role: 'user', content: content, text: displayText, images: images,
      unsent: true, idx: S.messages.length, node: null, at: Date.now(),
      clientMsgId: clientMsgId,
      obxAtts: (atts && atts.length) ? atts.length : 0   /* 2026-12-20：带附件不入离线发件箱 */
    };
    S.messages.push(userMsg);
    appendMessageNode(userMsg);

    /* 清空输入区与附件（发送动作已提交） */
    if (el.input) el.input.value = '';
    quoteReset();
    autoGrow();
    clearAttachments();
    if (el.fileInput) el.fileInput.value = '';
    S.stick = true;
    scrollBottom();

    var a = makeAssistantObj();
    a.clientMsgId = clientMsgId;
    a._obxId = opt.obxId ? String(opt.obxId) : '';
    a.idx = S.messages.length;
    S.messages.push(a);
    S.currentMsg = a;
    createAssistantNode(a);
    updateEmpty();
    updateSendBtn();
    updateHint();
    maybeScroll();

    S.ctl = new AbortController();
    startPendingPoll();
    runTurn(a, userMsg).catch(function (err) {
      handleTurnFailure(a, err);
    });
  }

  function send() {
    if (S.busy) return;
    var text = el.input ? String(el.input.value || '').replace(/^\s+|\s+$/g, '') : '';
    var _obxSource = S.voiceDraft ? 'voice' : 'text';   /* S1-A：语音转写文本入 Outbox 时保留 source */
    S.voiceDraft = false;
    var uploading = false;
    var failedFiles = 0;
    var sendable = [];
    S.attachments.forEach(function (a) {
      if (!a) return;
      if (a.kind === 'file') {
        if (a.state === 'uploading') uploading = true;
        else if (a.state === 'failed') failedFiles++;
        else if (a.state === 'done') sendable.push(a);
      } else {
        sendable.push(a);
      }
    });
    if (uploading) {
      C.toast('文件上传中，请稍候…', 'warn');
      updateSendBtn();
      return;
    }
    var atts = sendable.slice();
    if (!text && !atts.length) {
      if (failedFiles) C.toast('文件上传失败，请重试或删除后再发送', 'warn');
      else C.toast('先输入消息或添加附件', 'warn');
      if (el.input) { try { el.input.focus(); } catch (e) { /* 忽略 */ } }
      updateSendBtn();
      return;
    }
    /* 2026-12-20：现在握手没成功也可以发送 —— 纯文本进离线发件箱（存手机），
       连上电脑后由 obxFlush 自动逐条发出；带图片/文件的仍按原路（失败会留在输入区）。 */
    if (C.state.conn !== 'ok' && text && !atts.length) {
      var qit = obxEnqueue(text, { source: _obxSource });
      if (qit) {
        if (el.input) { el.input.value = ''; autoGrow(); }
        quoteReset();
        S.stick = true;
        scrollBottom();
        C.toast('网络不稳，已存手机，连上电脑后自动发送', 'warn');
        try { C.handshake(false, { silent: true }).catch(noop); } catch (e) { /* 忽略 */ }
      } else {
        C.toast('手机本机存储已满/不可用，消息没存下', 'error');
      }
      updateSendBtn();
      updateHint();
      return;
    }
    S.busy = true;
    C.state.busy = true;
    S.stopRequested = false;
    S.streamStarted = false;
    S.ctl = null;
    var sendSeq = ++S.sendSeq;          /* 旧回调只认自己的令牌；stop/newChat 会 ++ 使其作废 */
    keepalive(true);
    updateSendBtn();
    updateHint();
    C.ensureConnected().then(function () {
      if (sendSeq !== S.sendSeq) return;   /* 已停止 / 已新对话 / 已有新发送：本次不得再发 */
      if (S.stopRequested) return;
      beginTurn(text, atts);
    }, function (err) {
      if (sendSeq !== S.sendSeq) return;   /* stop() 已经清过 busy / keepalive，不要重复清 */
      S.busy = false;
      C.state.busy = false;
      keepalive(false);
      /* 2026-12-20：握手这一下失败（刚断网）→ 纯文本进离线发件箱，不丢字 */
      if (text && !atts.length) {
        var q2 = obxEnqueue(text, { source: _obxSource });
        if (q2) {
          if (el.input) { el.input.value = ''; autoGrow(); }
          quoteReset();
          C.toast('网络不稳，已存手机，连上电脑后自动发送', 'warn');
          updateSendBtn();
          updateHint();
          return;
        }
      }
      updateSendBtn();
      updateHint();
      C.toast('与电脑握手失败，消息未发送：' + ((err && err.message) || '请稍后重试'), 'error');
    });
  }

  function stop() {
    if (!S.busy) return;
    S.stopRequested = true;
    S.sendSeq++;                        /* 作废任何还在等 ensureConnected 的旧 send 回调 */
    S.lastStopAt = Date.now();
    var a = S.currentMsg;
    var ctl = S.ctl;
    var sid = S.sessionId || '';
    var hadStream = S.streamStarted;
    if (a && !a.finalized) {
      finalize(a, 'stopped');
    } else {
      S.busy = false;
      C.state.busy = false;
      S.currentMsg = null;
      S.ctl = null;
      S.streamStarted = false;
      updateSendBtn();
      updateHint();
      updateEmpty();
    }
    if (ctl) {
      try { ctl.abort(); } catch (e) { /* 忽略 */ }
    }
    if (hadStream) {
      C.post('/api/pc/cancel', { session_id: sid }).catch(noop);
    }
    stopPendingPoll(true);
    keepalive(false);
  }

  function onSendClick() {
    if (S.busy) stop();
    else send();
  }

  /* =========================================================
   * 输入框 / 键盘
   * ======================================================= */
  function autoGrow() {
    var input = el.input;
    if (!input) return;
    input.style.height = 'auto';
    var max = MAX_INPUT_H;
    try {
      var cs = global.getComputedStyle ? global.getComputedStyle(input) : null;
      if (cs && cs.maxHeight) {
        var m = parseFloat(cs.maxHeight);
        if (m > 0) max = m;
      }
    } catch (e) { /* 忽略 */ }
    var sh = input.scrollHeight || 0;
    var h = Math.min(sh, max);
    if (h < 28) h = 28;
    input.style.height = h + 'px';
    input.style.overflowY = sh > max ? 'auto' : 'hidden';
  }

  function onInputKeydown(ev) {
    ev = ev || global.event || {};
    var isEnter = ev.key === 'Enter' || ev.keyCode === 13;
    if (!isEnter) return;
    if (ev.shiftKey || ev.isComposing || ev.keyCode === 229) return;
    ev.preventDefault();
    if (S.busy) return;
    send();
  }

  function onDocKeydown(ev) {
    if (ev.key === 'Escape' || ev.key === 'Esc' || ev.keyCode === 27) {
      var iv = $('imgview');
      if (iv && !iv.hidden) { ev.preventDefault(); closeImageViewer(); return; }
    }
    if ((ev.key === 'Escape' || ev.key === 'Esc' || ev.keyCode === 27) && S.sheetOpen) {
      ev.preventDefault();
      closeSheet();
    }
  }

  /* =========================================================
   * 附件：上传 / 降采样 / 文本读取
   * ======================================================= */
  function fmtSize(n) {
    n = Number(n) || 0;
    if (n < 1024) return Math.round(n) + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(n < 10240 ? 1 : 0) + ' KB';
    return (n / 1024 / 1024).toFixed(1) + ' MB';
  }

  function renderAttach() {
    if (!el.attachBar) return;
    var list = S.attachments;
    if (!list.length) {
      el.attachBar.hidden = true;
      el.attachBar.innerHTML = '';
      return;
    }
    el.attachBar.hidden = false;
    var h = '';
    list.forEach(function (a, i) {
      var name = a.name || (a.kind === 'image' ? '图片' : (a.kind === 'file' ? '文件' : '文本'));
      var meta = '';
      if (a.kind === 'image') meta = (a.w || 0) + '×' + (a.h || 0);
      else if (a.kind === 'text') meta = '文本' + (a.truncated ? ' · 已截断' : '');
      else if (a.kind === 'file') {
        if (a.state === 'failed') meta = fmtSize(a.size) + ' · 上传失败';
        else if (a.state === 'done') meta = fmtSize(a.size) + ' · 已上传';
        else meta = fmtSize(a.size) + ' · 上传中 ' + Math.max(0, Math.min(99, Math.round(a.progress || 0))) + '%';
      }
      h += '<div class="attach__item" data-kind="' + a.kind + '"' + (a.kind === 'file' ? ' data-state="' + esc(a.state || '') + '"' : '') + '>';
      if (a.kind === 'image') {
        h += '<img class="attach__thumb" src="' + esc(a.dataUrl) + '" alt="已选图片">';
      } else {
        h += '<span class="attach__ic" aria-hidden="true">' + C.icon(a.kind === 'file' ? 'terminal' : 'copy') + '</span>';
      }
      h += '<span class="attach__name"><span class="attach__title">' + esc(name) + '</span><small class="attach__meta">' + esc(meta) + '</small></span>';
      if (a.kind === 'file' && a.state === 'failed') {
        h += '<button type="button" class="attach__retry" data-retry="' + i + '" aria-label="重试上传 ' + esc(name) + '" title="重试上传">重试</button>';
      }
      h += '<button type="button" class="attach__x" data-remove="' + i + '" aria-label="移除 ' + esc(name) + '" title="移除">' + C.icon('close') + '</button>';
      h += '</div>';
    });
    el.attachBar.innerHTML = h;
  }

  function clearAttachments() {
    S.attachments.forEach(function (a) {
      if (a && a.kind === 'file') a.cancelled = true;
    });
    S.attachments = [];
    renderAttach();
    updateSendBtn();
    updateHint();
  }

  function onAttachClick(ev) {
    var n = ev.target;
    var remove = -1;
    var retry = -1;
    while (n && n !== el.attachBar) {
      if (n.getAttribute) {
        if (n.getAttribute('data-remove') != null) { remove = parseInt(n.getAttribute('data-remove'), 10); break; }
        if (n.getAttribute('data-retry') != null) { retry = parseInt(n.getAttribute('data-retry'), 10); break; }
      }
      n = n.parentNode;
    }
    if (n && n !== el.attachBar && remove >= 0 && remove < S.attachments.length) {
      var att = S.attachments[remove];
      if (att && att.kind === 'file') att.cancelled = true;
      S.attachments.splice(remove, 1);
      renderAttach();
      updateSendBtn();
      updateHint();
      return;
    }
    if (n && n !== el.attachBar && retry >= 0 && retry < S.attachments.length) {
      retryAttachment(S.attachments[retry]);
    }
  }

  function shrinkImage(file) {
    return new Promise(function (resolve) {
      var url = null;
      try { url = URL.createObjectURL(file); } catch (e) { resolve(null); return; }
      var img = new Image();
      img.onload = function () {
        try {
          var w = img.naturalWidth || img.width || 0;
          var h = img.naturalHeight || img.height || 0;
          if (!(w > 0) || !(h > 0)) { try { URL.revokeObjectURL(url); } catch (e0) { /* 忽略 */ } resolve(null); return; }
          var k = Math.min(1, MAX_IMG_SIDE / Math.max(w, h));
          var tw = Math.max(1, Math.round(w * k));
          var th = Math.max(1, Math.round(h * k));
          var cv = document.createElement('canvas');
          cv.width = tw;
          cv.height = th;
          var ctx = cv.getContext('2d');
          ctx.fillStyle = '#ffffff';
          ctx.fillRect(0, 0, tw, th);
          ctx.drawImage(img, 0, 0, tw, th);
          var dataUrl;
          try { dataUrl = cv.toDataURL('image/jpeg', IMG_QUALITY); }
          catch (e1) { dataUrl = cv.toDataURL('image/png'); }
          try { URL.revokeObjectURL(url); } catch (e2) { /* 忽略 */ }
          resolve({ dataUrl: dataUrl, w: tw, h: th });
        } catch (e3) {
          try { URL.revokeObjectURL(url); } catch (e4) { /* 忽略 */ }
          resolve(null);
        }
      };
      img.onerror = function () {
        try { URL.revokeObjectURL(url); } catch (e) { /* 忽略 */ }
        resolve(null);
      };
      img.src = url;
    });
  }

  function rawDataUrl(file) {
    return new Promise(function (resolve) {
      try {
        var fr = new FileReader();
        fr.onload = function () { resolve(String(fr.result || '') || null); };
        fr.onerror = function () { resolve(null); };
        fr.readAsDataURL(file);
      } catch (e) { resolve(null); }
    });
  }

  function readImageFile(file) {
    return shrinkImage(file).then(function (res) {
      if (res) return res;
      if (file.size > 4 * 1024 * 1024) return null;
      return rawDataUrl(file).then(function (u) {
        return u ? { dataUrl: u, w: 0, h: 0 } : null;
      });
    });
  }

  function readTextFile(file) {
    return new Promise(function (resolve) {
      try {
        var blob = (file.size > 300000) ? file.slice(0, 300000) : file;
        var fr = new FileReader();
        fr.onload = function () {
          var raw = String(fr.result == null ? '' : fr.result);
          var truncated = raw.length > MAX_TEXT_CHARS || file.size > blob.size;
          resolve({ text: raw.slice(0, MAX_TEXT_CHARS), truncated: truncated });
        };
        fr.onerror = function () { resolve(null); };
        fr.readAsText(blob, 'utf-8');
      } catch (e) { resolve(null); }
    });
  }

  /* ---- 非图片文件：上传到 PC（init → 分块 PUT → complete；失败可 status 续传/重试） ---- */
  function isAttAlive(att) {
    return !!att && !att.cancelled && S.attachments.indexOf(att) >= 0;
  }

  function fileReaderBuf(blob, resolve, reject) {
    try {
      var fr = new FileReader();
      fr.onload = function () { resolve(fr.result); };
      fr.onerror = function () { reject(new Error('读取文件失败')); };
      fr.readAsArrayBuffer(blob);
    } catch (e) { reject(e); }
  }

  function blobToArrayBuffer(blob) {
    return new Promise(function (resolve, reject) {
      try {
        if (blob && typeof blob.arrayBuffer === 'function') {
          blob.arrayBuffer().then(resolve, function () { fileReaderBuf(blob, resolve, reject); });
          return;
        }
      } catch (e) { /* fallthrough */ }
      fileReaderBuf(blob, resolve, reject);
    });
  }

  function sha256Hex(buf) {
    return new Promise(function (resolve) {
      try {
        if (!global.crypto || !global.crypto.subtle || typeof global.crypto.subtle.digest !== 'function') {
          resolve('');
          return;
        }
        global.crypto.subtle.digest('SHA-256', buf).then(function (h) {
          try {
            var arr = new Uint8Array(h);
            var s = '';
            for (var i = 0; i < arr.length; i++) s += (arr[i] < 16 ? '0' : '') + arr[i].toString(16);
            resolve(s);
          } catch (e) { resolve(''); }
        }, function () { resolve(''); });
      } catch (e2) { resolve(''); }
    });
  }

  /* 2026-12-28（vc89）：分块上传加超时与块级重试。
     - 单块单次尝试 60s 超时（AbortController；块 1MB，约 <17KB/s 视为卡死）。选 60s 而非 90s：最坏 3 次尝试 180s 内必出结果，
       不把「上传中」无限挂住；慢网通常只是某一两块卡住，重试会续上。
     - retryable=false 的错误（HTTP 4xx（408/429 除外）、服务端明确 code 失效）不重试；取消/附件被移除也不重试。
     - 不改上传协议与 /api/pc/upload/* 契约；_missing 仍由 initUpload / status 返回，成功一块才从 _missing 移除。 */
  var UPLOAD_CHUNK_TIMEOUT_MS = 60000;
  var UPLOAD_CHUNK_RETRY_DELAYS = [500, 1500];   /* 最多 2 次重试（共 3 次尝试），间隔 0.5s / 1.5s */

  function putUploadChunk(uploadId, index, buf) {
    var url = '/api/pc/upload/chunk?id=' + encodeURIComponent(uploadId) + '&index=' + index;
    var ctl = null;
    try { if (typeof AbortController === 'function') ctl = new AbortController(); } catch (e) { ctl = null; }
    var timedOut = false;
    var timer = ctl ? setTimeout(function () { timedOut = true; try { ctl.abort(); } catch (e) { /* 忽略 */ } }, UPLOAD_CHUNK_TIMEOUT_MS) : null;
    function done() { if (timer) { clearTimeout(timer); timer = null; } }
    var init = {
      method: 'PUT',
      headers: { 'Content-Type': 'application/octet-stream' },
      body: buf,
      cache: 'no-store'
    };
    if (ctl) init.signal = ctl.signal;
    return fetch(url, init).then(function (r) {
      return r.text().then(function (t) {
        done();
        var j = null;
        try { j = JSON.parse(t); } catch (e) { j = null; }
        if (!r.ok) {
          var he = new Error((j && (j.error || j.message)) || ('上传失败（HTTP ' + r.status + '）'));
          he.retryable = !(r.status >= 400 && r.status < 500 && r.status !== 408 && r.status !== 429);
          throw he;
        }
        if (j && j.ok === false) {
          var je = new Error(j.error || '上传分块失败');
          var jc = String((j && j.code) || '');
          if (jc) je.code = jc;
          je.retryable = !/(expired|invalid|not.?found|no.?such|gone|cancel|too.?large|quota)/i.test(jc);
          throw je;
        }
        return j || {};
      });
    }, function (e) {
      done();
      if (timedOut || (e && e.name === 'AbortError')) {
        var te = new Error('分块上传超时（' + Math.round(UPLOAD_CHUNK_TIMEOUT_MS / 1000) + ' 秒）');
        te.code = 'CHUNK_TIMEOUT';
        te.retryable = true;
        throw te;
      }
      var m = (e && e.message) || '网络错误';
      var ne = new Error(/failed to fetch|networkerror|load failed|network request failed/i.test(m) ? '本机服务无响应' : m);
      ne.retryable = true;
      throw ne;
    });
  }

  function initUpload(att, sha) {
    return C.post('/api/pc/upload/init', { name: att.name, size: att.size || 0, sha256: sha || '' }, { timeout: 20000 }).then(function (j) {
      if (j && j.ok === false) {
        var e = new Error(j.error || '初始化上传失败'); e.code = j.code || ''; throw e;
      }
      if (!j || !j.upload_id) throw new Error('上传初始化没有返回 upload_id');
      att.uploadId = String(j.upload_id);
      att.path = j.path || att.path || '';
      att.fileId = j.file_id || att.fileId || '';
      var chunkSize = Number(j.chunk_size) || 1048576;
      var total = Number(j.chunks_total);
      if (!(total >= 0)) total = Math.max(1, Math.ceil((att.size || 0) / chunkSize));
      att._chunkSize = chunkSize;
      att._total = total;
      att._missing = [];
      if (Array.isArray(j.missing)) {
        j.missing.forEach(function (x) {
          var n = Number(x);
          if (n >= 0 && n < total && att._missing.indexOf(n) < 0) att._missing.push(n);
        });
      } else if (!(j.done || j.reused)) {
        var start = Number(j.received) || 0;
        for (var i = start; i < total; i++) att._missing.push(i);
      }
      var doneOrReused = !!(j.done || j.reused);
      var ready = doneOrReused || att._missing.length === 0;
      if (ready) att.progress = 100;
      else att.progress = Math.round(((total - att._missing.length) / Math.max(1, total)) * 100);
      renderAttach();
      return { ready: ready, doneOrReused: doneOrReused, path: att.path || '' };
    }, function (e) {
      var x = new Error('上传初始化失败：' + ((e && e.message) || '请求失败'));
      x.code = e && e.code;
      throw x;
    });
  }

  function uploadChunks(att) {
    var file = att._file;
    var missing = (att._missing || []).slice();
    var total = Math.max(1, att._total || 1);
    var chain = Promise.resolve();
    /* 单块：首试 + 最多 2 次重试（0.5s / 1.5s 退避）；每次重试前重新确认附件仍有效、未被取消 */
    function sendChunk(idx) {
      var start = idx * att._chunkSize;
      var end = Math.min(att.size || 0, start + att._chunkSize);
      var attempts = 0;
      function attempt() {
        if (!isAttAlive(att) || att.cancelled) return Promise.reject(new Error('已取消'));
        return blobToArrayBuffer(file.slice(start, end)).then(function (buf) {
          if (!isAttAlive(att) || att.cancelled) throw new Error('已取消');
          return putUploadChunk(att.uploadId, idx, buf).then(function (res) {
            if (!isAttAlive(att)) return res;
            att._missing = (att._missing || []).filter(function (x) { return x !== idx; });
            var doneN = Math.max(0, (att._total || 0) - att._missing.length);
            att.progress = Math.min(99, Math.round((doneN / total) * 100));
            renderAttach();
            return res;
          }, function (e) {
            attempts++;
            if (attempts > UPLOAD_CHUNK_RETRY_DELAYS.length) throw e;
            if (e && e.retryable === false) throw e;
            if (!isAttAlive(att) || att.cancelled) throw e;
            var wait = UPLOAD_CHUNK_RETRY_DELAYS[attempts - 1];
            return C.delay(wait).then(function () {
              if (!isAttAlive(att) || att.cancelled) throw e;
              return attempt();
            });
          });
        });
      }
      return attempt();
    }
    missing.forEach(function (idx) {
      chain = chain.then(function () {
        if (!isAttAlive(att) || att.cancelled) return;
        return sendChunk(idx);
      });
    });
    return chain;
  }

  function completeUpload(att) {
    return C.post('/api/pc/upload/complete', { id: att.uploadId }, { timeout: 30000 }).then(function (j) {
      if (j && j.ok === false) {
        var e = new Error(j.error || '完成上传失败'); e.code = j.code || ''; throw e;
      }
      var path = (j && j.path) || att.path || '';
      if (!path) throw new Error('上传完成但没有返回文件路径');
      att.progress = 100;
      return { path: path, file_id: (j && j.file_id) || att.fileId || '' };
    }, function (e) {
      var x = new Error('完成上传失败：' + ((e && e.message) || '请求失败'));
      x.code = e && e.code;
      throw x;
    });
  }

  function finishUpload(att, res) {
    if (!isAttAlive(att)) return;
    att.state = 'done';
    att.progress = 100;
    att.path = (res && res.path) || att.path || '';
    att.fileId = (res && res.file_id) || att.fileId || '';
    att.error = '';
    att._file = null;
    att._missing = null;
    renderAttach();
    updateSendBtn();
    updateHint();
  }

  function markUploadFailed(att, msg) {
    if (!isAttAlive(att)) return;
    att.state = 'failed';
    att.error = msg || '上传失败';
    renderAttach();
    updateSendBtn();
    updateHint();
  }

  function handleUploadFailure(att, msg) {
    if (!isAttAlive(att)) return;
    /* 文本类文件上传失败：退回旧的「拼进正文」方式，保证还能发给 PC */
    if (att._textLike && att._file) {
      var file = att._file;
      readTextFile(file).then(function (res) {
        if (!isAttAlive(att)) return;
        if (!res) {
          markUploadFailed(att, msg);
          C.toast('文件上传失败：' + (msg || '请重试'), 'error');
          return;
        }
        var idx = S.attachments.indexOf(att);
        if (idx < 0) return;
        S.attachments[idx] = { kind: 'text', name: att.name, text: res.text, truncated: !!res.truncated };
        renderAttach();
        updateSendBtn();
        updateHint();
        C.toast('文件上传失败，已改为随消息发送文本：' + att.name, 'warn');
      });
      return;
    }
    markUploadFailed(att, msg);
    C.toast('文件上传失败：' + (msg || '请重试'), 'error');
  }

  function uploadAttachment(att) {
    if (!att || att.kind !== 'file') return;
    var file = att._file;
    if (!file) { markUploadFailed(att, '文件不可用，请重新选择'); return; }
    att.state = 'uploading';
    att.error = '';
    if (!(att.progress > 0)) att.progress = 0;
    renderAttach();
    updateSendBtn();
    updateHint();
    blobToArrayBuffer(file).then(function (buf) {
      return sha256Hex(buf);
    }).then(function (sha) {
      if (!isAttAlive(att)) return null;
      att._sha = sha || '';
      return initUpload(att, att._sha).then(function (init) {
        if (!isAttAlive(att)) return null;
        if (init.doneOrReused && init.path) return { path: init.path, file_id: att.fileId || '' };
        if (init.ready) return completeUpload(att);
        return uploadChunks(att).then(function () {
          if (!isAttAlive(att)) return null;
          return completeUpload(att);
        });
      });
    }).then(function (res) {
      if (!res || !isAttAlive(att)) return;
      finishUpload(att, res);
    }).catch(function (e) {
      if (!isAttAlive(att)) return;
      handleUploadFailure(att, (e && e.message) || '上传失败');
    });
  }

  function retryAttachment(att) {
    if (!att || att.kind !== 'file' || att.state === 'uploading') return;
    if (!att._file) { C.toast('请重新选择文件：' + (att.name || ''), 'warn'); return; }
    att.state = 'uploading';
    att.error = '';
    renderAttach();
    updateSendBtn();
    updateHint();
    if (!att.uploadId) { uploadAttachment(att); return; }
    C.get('/api/pc/upload/status?id=' + encodeURIComponent(att.uploadId), { timeout: 15000 }).then(function (j) {
      if (!isAttAlive(att)) return null;
      if (j && j.ok === false) throw new Error(j.error || '查询上传状态失败');
      var total = Number(j && j.chunks_total);
      if (!(total >= 0)) total = att._total || 1;
      att._total = total;
      att._chunkSize = Number(j && j.chunk_size) || att._chunkSize || 1048576;
      if (j && Array.isArray(j.missing)) {
        att._missing = [];
        j.missing.forEach(function (x) {
          var n = Number(x);
          if (n >= 0 && n < total && att._missing.indexOf(n) < 0) att._missing.push(n);
        });
      } else if (!att._missing) {
        att._missing = [];
        for (var i = 0; i < total; i++) att._missing.push(i);
      }
      if (j && j.path) att.path = j.path;
      if (j && j.file_id) att.fileId = j.file_id;
      var doneOrReused = !!(j && (j.done || j.reused));
      if ((doneOrReused || !att._missing.length) && att.path) {
        return { path: att.path, file_id: att.fileId || '' };
      }
      if (doneOrReused || !att._missing.length) return completeUpload(att);
      att.progress = Math.round(((total - att._missing.length) / Math.max(1, total)) * 100);
      renderAttach();
      return uploadChunks(att).then(function () {
        if (!isAttAlive(att)) return null;
        return completeUpload(att);
      });
    }).then(function (res) {
      if (!res || !isAttAlive(att)) return;
      finishUpload(att, res);
    }).catch(function (e) {
      if (!isAttAlive(att)) return;
      handleUploadFailure(att, (e && e.message) || '上传失败');
    });
  }

  function textLikeFile(name, type) {
    return /^text\//i.test(type) || /\.(txt|md|markdown|json|csv|log|yaml|yml|xml|html?)$/i.test(name) || /(json|xml|yaml)/i.test(type);
  }

  function addFile(file) {
    if (!file) return Promise.resolve();
    var name = file.name || '文件';
    var type = String(file.type || '');
    var isImage = /^image\//i.test(type) || /\.(png|jpe?g|webp|gif|bmp|heic|heif|avif)$/i.test(name);
    if (isImage) {
      var imgCount = 0;
      S.attachments.forEach(function (a) { if (a.kind === 'image') imgCount++; });
      if (imgCount >= MAX_IMAGES) {
        C.toast('最多添加 ' + MAX_IMAGES + ' 张图片', 'warn');
        return Promise.resolve();
      }
      return readImageFile(file).then(function (res) {
        if (!res || !res.dataUrl) {
          C.toast('这张图片读取失败：' + name, 'error');
          return;
        }
        S.attachments.push({ kind: 'image', name: name, dataUrl: res.dataUrl, w: res.w, h: res.h });
        renderAttach();
        updateSendBtn();
      });
    }
    /* 其它文件（文本/PDF/压缩包…）先上传到 PC，由 Agent 工具读取 */
    S.attSeq = (S.attSeq || 0) + 1;
    var att = {
      id: 'a' + Date.now() + '-' + S.attSeq,
      kind: 'file',
      name: name,
      size: Number(file.size) || 0,
      uploadId: '',
      path: '',
      fileId: '',
      state: 'uploading',
      progress: 0,
      error: '',
      _file: file,
      _textLike: textLikeFile(name, type),
      _sha: '',
      _chunkSize: 1048576,
      _total: 0,
      _missing: [],
      cancelled: false
    };
    S.attachments.push(att);
    renderAttach();
    updateSendBtn();
    updateHint();
    uploadAttachment(att);
    return Promise.resolve();
  }

  function onFilesPicked() {
    var input = el.fileInput;
    if (!input) return;
    var files = [];
    try { files = Array.prototype.slice.call(input.files || []); } catch (e) { files = []; }
    input.value = '';
    if (!files.length) return;
    var chain = Promise.resolve();
    files.forEach(function (f) {
      chain = chain.then(function () { return addFile(f); });
    });
    chain.then(function () {
      renderAttach();
      updateSendBtn();
    }, function () {
      renderAttach();
      updateSendBtn();
    });
  }

  /* =========================================================
   * 语音输入（原生）
   * ======================================================= */
  function resetVoice() {
    S.voiceListening = false;
    S.voiceTranscribing = false;
    if (S.voiceTimer) { clearTimeout(S.voiceTimer); S.voiceTimer = null; }
    if (el.voiceBtn) {
      el.voiceBtn.classList.remove('is-listening');
      el.voiceBtn.setAttribute('aria-pressed', 'false');
      var sp = el.voiceBtn.querySelector('span');
      if (sp) sp.textContent = '语音输入';
    }
  }

  /* 离线语音（0.0.1 重做）：原生在 App 内录音，再发给本机 SenseVoice 转写；全程不出手机。
     点第一下开始听（按钮变「正在听…」），再点一下结束并识别（「正在识别…」）；结果走 WBVoiceResult。 */
  function setVoiceLabel(text) {
    if (!el.voiceBtn) return;
    var sp = el.voiceBtn.querySelector('span');
    if (sp) sp.textContent = text;
  }

  function onVoiceClick() {
    if (!el.voiceBtn) return;
    if (S.voiceListening) {
      if (S.voiceTranscribing) return;         /* 正在识别：等结果，别重复点 */
      S.voiceTranscribing = true;
      setVoiceLabel('正在识别…');
      if (S.voiceTimer) clearTimeout(S.voiceTimer);
      S.voiceTimer = setTimeout(function () { resetVoice(); }, 30000);
      try { global.location.href = 'wb://voice-stop'; } catch (e) { /* 忽略 */ }
      return;
    }
    S.voiceListening = true;
    S.voiceTranscribing = false;
    el.voiceBtn.classList.add('is-listening');
    el.voiceBtn.setAttribute('aria-pressed', 'true');
    setVoiceLabel('正在听…');
    if (S.voiceTimer) clearTimeout(S.voiceTimer);
    S.voiceTimer = setTimeout(function () { resetVoice(); }, VOICE_WATCHDOG_MS);
    try {
      if (typeof global.WBVoiceListening === 'function') {
        try { global.WBVoiceListening(true); } catch (e0) { /* 忽略 */ }
      }
      global.location.href = 'wb://voice';
    } catch (e) { /* 原生未接入时靠 WBVoiceResult/watchdog 复原 */ }
  }

  function insertInputText(text) {
    var input = el.input;
    if (!input) return;
    var v = String(input.value || '');
    var start = v.length;
    var end = v.length;
    if (document.activeElement === input && typeof input.selectionStart === 'number') {
      start = input.selectionStart;
      end = input.selectionEnd;
    }
    var ins = String(text || '');
    var before = v.slice(0, start);
    var after = v.slice(end);
    input.value = before + ins + after;
    var pos = before.length + ins.length;
    try { input.setSelectionRange(pos, pos); } catch (e) { /* 忽略 */ }
    autoGrow();
    updateSendBtn();
    try { input.focus(); } catch (e2) { /* 忽略 */ }
  }

  function handleVoiceResult(r) {
    r = r || {};
    var status = String(r.status || '');
    if (!el.voiceBtn) cacheEls();
    if (status === 'transcribing') {
      /* 已停录音，正在本机离线转写：保持「正在识别…」态，等 ok / error / unavailable 收尾 */
      S.voiceListening = true;
      S.voiceTranscribing = true;
      if (el.voiceBtn) {
        el.voiceBtn.classList.add('is-listening');
        el.voiceBtn.setAttribute('aria-pressed', 'true');
      }
      setVoiceLabel('正在识别…');
      if (S.voiceTimer) clearTimeout(S.voiceTimer);
      S.voiceTimer = setTimeout(function () { resetVoice(); }, 45000);
      return;
    }
    resetVoice();
    if (status === 'ok') {
      var text = String(r.text || '');
      if (!text) {
        C.toast('没有识别到内容，再说一次', 'warn');
        if (el.input) { try { el.input.focus(); } catch (e) { /* 忽略 */ } }
        return;
      }
      insertInputText(text);
      S.voiceDraft = true;                /* S1-A：此后经 Outbox 发送时记录 source=voice */
    } else if (status === 'cancel') {
      /* 复原按钮态即可 */
    } else if (status === 'denied') {
      C.toast('需要麦克风权限才能语音输入', 'warn');
    } else if (status === 'unavailable') {
      /* 2026-12-18：原生已带具体原因（离线 ASR 服务 127.0.0.1:8792 未启动 = 手机 DSH 本机引擎没在跑），照原话提示 */
      C.toast(r.message || '这台手机没有可用的语音识别服务（离线识别需手机 DSH 本机引擎在运行）', 'warn');
    } else if (status === 'error') {
      C.toast(r.message || '语音识别失败', 'error');
    }
    /* 其它未知状态：仅复原按钮态 */
  }
  global.WBVoiceResult = handleVoiceResult;

  /* =========================================================
   * 视图切换（vc91：底部 5 栏 + 资料子标签 + 电脑页 + 离线横幅）
   * ======================================================= */
  var VIEWS = ['chat', 'image', 'tasks', 'brief', 'files', 'share', 'computer', 'localimg'];
  var DATA_VIEWS = ['brief', 'files', 'share'];
  var TOP_TITLE = { image: '影像', tasks: '任务', data: '资料', brief: '资料', files: '资料', share: '资料', computer: '电脑', localimg: '本机生图' };

  function inData(v) { return v === 'brief' || v === 'files' || v === 'share'; }
  function mainTabOf(v) {
    if (inData(v)) return 'data';
    if (v === 'localimg') return 'image';
    return v;
  }
  /* 每个逻辑视图对应的模块；模块尚未加载 / 缺方法都不得抛错（typeof 守卫） */
  function viewApi(v) {
    if (v === 'image') return global.WBPCImage;
    if (v === 'tasks') return global.WBPCTasks;
    if (v === 'brief') return global.WBBrief;
    if (v === 'files') return global.WBPCFiles;
    if (v === 'share') return global.WBShare;
    if (v === 'computer') return global.WBComputer;
    return null;
  }
  function callViewApi(v, name) {
    if (!v || v === 'chat' || v === 'localimg') return;   /* 对话 / 本机生图不进模块状态机 */
    var api = viewApi(v);
    if (api && typeof api[name] === 'function') {
      try { api[name](); } catch (e) { log(e); }
    }
  }

  /* 底栏高亮主栏（data-view，aria-current="page" + .is-on）；资料子标签高亮当前子视图（APG Tabs：aria-selected + roving tabindex） */
  function syncNav(tab) {
    if (el.bvNav) {
      var items = el.bvNav.querySelectorAll('[data-view]');
      for (var i = 0; i < items.length; i++) {
        var on = items[i].getAttribute('data-view') === tab;
        if (on) items[i].classList.add('is-on'); else items[i].classList.remove('is-on');
        if (on) items[i].setAttribute('aria-current', 'page'); else items[i].removeAttribute('aria-current');
      }
    }
    if (el.dataSeg) {
      /* 不在资料页时，roving tabindex 仍锚在 lastDataView 上（首次 Tab 进入不会丢失焦点） */
      var activeSub = inData(S.view) ? S.view : S.lastDataView;
      var tabs = el.dataSeg.querySelectorAll('[data-subview]');
      for (var j = 0; j < tabs.length; j++) {
        var onSub = tabs[j].getAttribute('data-subview') === activeSub;
        if (onSub) tabs[j].classList.add('is-on'); else tabs[j].classList.remove('is-on');
        tabs[j].setAttribute('aria-selected', onSub ? 'true' : 'false');
        tabs[j].setAttribute('tabindex', onSub ? '0' : '-1');
      }
    }
  }

  /* 顶栏：对话 = 会话切换 + 新对话；其它页 = 页面标题。连接胶囊 / 设置常驻 */
  function syncTop(view) {
    var isChat = view === 'chat';
    if (el.sessMenuBtn) el.sessMenuBtn.hidden = !isChat;
    if (el.newChatBtn) el.newChatBtn.hidden = !isChat;
    if (el.topTitle) {
      el.topTitle.hidden = isChat;
      if (!isChat) el.topTitle.textContent = TOP_TITLE[view] || '私人工作台';
    }
  }

  /* 离线横幅：握手失败且不在电脑页时显示（电脑页自带空/错态）；初始也按当前状态渲染一次 */
  function syncOfflineBar() {
    if (!el.offlineBar) return;
    var show = C.state.conn === 'fail' && S.view !== 'computer';
    el.offlineBar.hidden = !show;
    if (document.body) {
      if (show) document.body.classList.add('wb-offline');
      else document.body.classList.remove('wb-offline');
    }
  }

  /* #filesDot 由 pc-files.js 直接读写 hidden；镜像到底栏「资料」项的小圆点 */
  function syncDataDot() {
    if (el.navDataDot) el.navDataDot.hidden = !(el.filesDot && !el.filesDot.hidden);
  }

  /* 把 composer 实际高度写进 body 的 --wb-composer-h（UI-REF §4.3：toast 底距别用魔法数） */
  function syncComposerVar() {
    try {
      if (!document.body) return;
      var h = 0;
      if (S.view === 'chat' && el.composer && !el.composer.hidden) h = Math.round(el.composer.getBoundingClientRect().height);
      document.body.style.setProperty('--wb-composer-h', h + 'px');
    } catch (e0) { /* 忽略 */ }
  }

  function setView(view) {
    if (VIEWS.indexOf(view) < 0) view = 'chat';
    if (S.view === view) {
      syncNav(mainTabOf(view));
      syncTop(view);
      syncOfflineBar();
      syncDataDot();
      return;
    }
    var prev = S.view;
    if (prev === 'chat' && el.thread) {
      S.savedScroll = el.thread.scrollTop;
      S.stick = nearBottom();
    }
    if (inData(view)) S.lastDataView = view;
    S.view = view;
    C.state.view = view;

    var dataOn = inData(view);
    if (el.chatView) el.chatView.hidden = view !== 'chat';
    if (el.imageView) el.imageView.hidden = view !== 'image';
    if (el.tasksView) el.tasksView.hidden = view !== 'tasks';
    if (el.dataView) el.dataView.hidden = !dataOn;
    if (el.briefView) el.briefView.hidden = view !== 'brief';
    if (el.filesView) el.filesView.hidden = view !== 'files';
    if (el.shareView) el.shareView.hidden = view !== 'share';
    if (el.computerView) el.computerView.hidden = view !== 'computer';
    if (el.localimgView) el.localimgView.hidden = view !== 'localimg';
    if (view === 'localimg') {
      var limF = el.localimgFrame || document.getElementById('localimgFrame');
      if (limF && (!limF.getAttribute('src') || limF.getAttribute('src') === 'about:blank')) {
        limF.src = 'http://127.0.0.1:8082/';
      }
    }
    if (el.composer) el.composer.hidden = view !== 'chat';
    if (document.body) {
      var bcl = document.body.classList;
      bcl.remove('view-chat', 'view-image', 'view-tasks', 'view-brief', 'view-files', 'view-share', 'view-computer', 'view-localimg', 'view-data');
      bcl.remove('tab-chat', 'tab-image', 'tab-tasks', 'tab-data', 'tab-computer');
      bcl.add('view-' + view);
      bcl.add('tab-' + mainTabOf(view));
    }
    syncNav(mainTabOf(view));
    syncTop(view);
    syncOfflineBar();
    syncDataDot();
    syncComposerVar();

    /* 生命周期：先让旧视图休眠，再唤醒新视图（对话流式不在这里停止，后台继续） */
    callViewApi(prev, 'onHide');
    callViewApi(view, 'onShow');

    if (view === 'chat') {
      if (S.stick) scrollBottom();
      else if (el.thread && !el.thread.hidden) el.thread.scrollTop = S.savedScroll || 0;
      updateEmpty();
      updateSendBtn();
      updateHint();
      updateFab();
      if (C.state.conn === 'ok' && C.state.hsAt && (Date.now() - C.state.hsAt > 8000)) {
        try { C.refreshHandshake(); } catch (e5) { /* 忽略 */ }
      }
    }
  }

  global.__wbSetView = setView;
  global.__wbOpenLocalImg = function () { setView('localimg'); };
  global.__wbReloadLocalImg = function () {
    var f = document.getElementById('localimgFrame');
    if (f) f.src = 'http://127.0.0.1:8082/?_=' + Date.now();
  };

  /* 原生返回键（evaluateJavascript 调用）：① 关电脑状态 Sheet ② 本机生图 → 生图 ③ 非对话 → 对话 ④ false 交原生退出 */
  global.__wbBack = function () {
    /* DP-01：先关设置/历史会话 Sheet（openHistorySheet 也置 S.sheetOpen；closeSheet 两者都关） */
    try { if (S.sheetOpen) { closeSheet(); return true; } } catch (eS) { /* 忽略 */ }
    try {
      var mon = global.WBMonitor;
      if (mon && typeof mon.isOpen === 'function' && mon.isOpen()) {
        if (typeof mon.close === 'function') mon.close();
        return true;
      }
    } catch (e0) { log(e0); }
    if (S.view === 'localimg') { setView('image'); return true; }
    if (S.view !== 'chat') { setView('chat'); return true; }
    return false;
  };

  /* 底栏点击：data → 上次的资料子视图（默认简报）；其余直接切主栏 */
  function onBvNavClick(ev) {
    var n = ev.target;
    while (n && n !== el.bvNav) {
      if (n.getAttribute && n.getAttribute('data-view')) break;
      n = n.parentNode;
    }
    if (!n || n === el.bvNav) return;
    var v = n.getAttribute('data-view');
    if (v === 'data') setView(inData(S.lastDataView) ? S.lastDataView : 'brief');
    else if (v === 'chat' || v === 'image' || v === 'tasks' || v === 'computer') setView(v);
  }

  function onDataSegClick(ev) {
    var n = ev.target;
    while (n && n !== el.dataSeg) {
      if (n.getAttribute && n.getAttribute('data-subview')) break;
      n = n.parentNode;
    }
    if (!n || n === el.dataSeg) return;
    var sub = n.getAttribute('data-subview');
    if (inData(sub)) setView(sub);
  }

  /* tablist 键盘：←/→ 循环（Home/End 首尾）；焦点跟随选中标签 */
  function onDataSegKeydown(ev) {
    var key = ev && ev.key;
    if (key !== 'ArrowLeft' && key !== 'ArrowRight' && key !== 'Home' && key !== 'End') return;
    if (!inData(S.view)) return;
    var cur = DATA_VIEWS.indexOf(S.view);
    if (cur < 0) cur = 0;
    if (key === 'ArrowRight') cur = (cur + 1) % DATA_VIEWS.length;
    else if (key === 'ArrowLeft') cur = (cur + DATA_VIEWS.length - 1) % DATA_VIEWS.length;
    else if (key === 'Home') cur = 0;
    else cur = DATA_VIEWS.length - 1;
    ev.preventDefault();
    setView(DATA_VIEWS[cur]);
    var tabs = el.dataSeg ? el.dataSeg.querySelectorAll('[data-subview]') : [];
    for (var i = 0; i < tabs.length; i++) {
      if (tabs[i].getAttribute('data-subview') === DATA_VIEWS[cur]) {
        try { tabs[i].focus(); } catch (e1) { /* 忽略 */ }
        break;
      }
    }
  }

  function bindShellNav() {
    if (el.bvNav) el.bvNav.addEventListener('click', onBvNavClick);
    if (el.dataSeg) {
      el.dataSeg.addEventListener('click', onDataSegClick);
      el.dataSeg.addEventListener('keydown', onDataSegKeydown);
    }
    if (el.offlineBarStatus) el.offlineBarStatus.addEventListener('click', function () { setView('computer'); });
    if (el.offlineBarSnap) {
      /* 断机快照在 VPS 上，不依赖电脑；新窗口打开，不让 WebView 丢掉当前页 */
      var snap = (C.CONFIG && C.CONFIG.SNAPSHOT_URL) || 'https://snap.example.com/38926ea39ccfe41bb848/';
      el.offlineBarSnap.setAttribute('href', snap);
      el.offlineBarSnap.setAttribute('target', '_blank');
      el.offlineBarSnap.setAttribute('rel', 'noopener noreferrer');
    }
    /* #filesDot.hidden 变化 → 底栏「资料」小圆点同步（观察属性：pc-files.js 直接写 .hidden 也能触发） */
    try {
      if (global.MutationObserver && el.filesDot) {
        new global.MutationObserver(function () { syncDataDot(); }).observe(el.filesDot, { attributes: true, attributeFilter: ['hidden'] });
      }
    } catch (e2) { /* 忽略 */ }
    /* composer 高度变化（提示行 / 附件条 / 字号缩放）→ 重算 toast 底距 */
    try {
      if (global.ResizeObserver && el.composer) {
        new global.ResizeObserver(function () { syncComposerVar(); }).observe(el.composer);
      }
    } catch (e3) { /* 忽略 */ }
    global.addEventListener('resize', function () { syncComposerVar(); });
    syncDataDot();
    syncComposerVar();
  }

  /* 键盘弹起时底栏临时让位（UI-REF §6.4：M3 允许键盘覆盖 nav；尽力而为，WebView 真机行为需验证）
   * 判据：visualViewport 高度差 > 150 且当前焦点在输入控件；无 visualViewport 时什么都不做。 */
  function setupKeyboard() {
    var vv = global.visualViewport;
    if (!vv || !vv.addEventListener) return;
    function apply() {
      try {
        var ae = document.activeElement;
        var editing = !!(ae && (ae.tagName === 'INPUT' || ae.tagName === 'TEXTAREA' || ae.isContentEditable));
        var kb = (global.innerHeight || 0) - vv.height - (vv.offsetTop || 0);
        var open = editing && kb > 150;
        if (document.body) document.body.classList.toggle('kb-open', open);
      } catch (e0) { /* 忽略 */ }
    }
    vv.addEventListener('resize', apply);
    vv.addEventListener('scroll', apply);
    document.addEventListener('focusin', function () { setTimeout(apply, 60); });
    document.addEventListener('focusout', function () { setTimeout(apply, 60); });
    apply();
  }

  /* =========================================================
   * 绑定 / 启动
   * ======================================================= */
  function bindSheet() {
    var close = $('cfgClose');
    if (close) close.addEventListener('click', closeSheet);
    var save = $('cfgSave');
    if (save) save.addEventListener('click', saveConfig);
    var tb = $('themeBtn');
    if (tb) tb.addEventListener('click', function () { C.toggleTheme(); });
    var dr = $('diagRefresh');
    if (dr) dr.addEventListener('click', function () { refreshDiag(); });
    var dc = $('diagCopy');
    if (dc) dc.addEventListener('click', function () {
      var txt = S.diagText || '【私人工作台自检】无内容';
      copyText(txt).then(function (ok) { C.toast(ok ? '诊断信息已复制' : '复制失败', ok ? 'ok' : 'warn'); });
    });
    var base = $('cfgBase');
    if (base) base.addEventListener('input', function () { S.cfgDirty = true; });
    var model = $('cfgModel');
    if (model) model.addEventListener('input', function () { S.cfgDirty = true; });
  }

  /* =========================================================
   * S1-D：系统分享收件箱 → 输入区（仅文本切片；本地 /api/pc/share-inbox）
   * ======================================================= */
  var _sharePollBusy = false, _shareShownId = '', _shareFileInflight = '', _shareFilesDone = {};
  var _shareOffer = null;          /* vc96 SS-06：待确认的系统分享 { id, kind, name, text, mime, it } */
  var _shareAsked = {};            /* 已询问过的收件箱 id（同一 id 只问一次） */
  var _shareOfferBusy = false;
  function shareInboxBlobFromB64(b64, mime) {
    var bin = atob(String(b64 || ''));
    var len = bin.length;
    var u8 = new Uint8Array(len);
    for (var i = 0; i < len; i++) u8[i] = bin.charCodeAt(i);
    return new Blob([u8], { type: mime || 'application/octet-stream' });
  }
  function shareInboxDelete(id, cb) {
    try {
      var p = C.get('/api/pc/share-inbox?action=delete&id=' + encodeURIComponent(String(id || '')), { timeout: 8000 });
      if (p && p.then) p.then(function () { if (cb) cb(true); }, function () { if (cb) cb(false); });
      else if (cb) cb(false);
    } catch (e) { if (cb) cb(false); }
  }
  function shareInboxTakeFile(it) {
    if (!it || !it.id || _shareFilesDone[it.id] || _shareFileInflight) return;
    _shareFileInflight = it.id;
    C.get('/api/pc/share-inbox?action=get&id=' + encodeURIComponent(it.id), { timeout: 45000 }).then(function (j) {
      _shareFileInflight = '';
      if (!j || !j.ok || !j.item || !j.data) { delete _shareAsked[it.id]; return; }
      var blob = shareInboxBlobFromB64(j.data, it.mime || 'application/octet-stream');
      var name = it.name || ('分享文件-' + String(it.id).slice(-6));
      var file;
      try { file = new File([blob], name, { type: it.mime || blob.type || 'application/octet-stream' }); }
      catch (e) { file = blob; file.name = name; }
      _shareFilesDone[it.id] = true;
      var p = addFile(file);
      if (p && p.then) p.then(function () { updateSendBtn(); }, function () {});
      shareInboxDelete(it.id);
      C.toast('已从系统分享加入附件托盘', 'ok');
    }, function () { _shareFileInflight = ''; delete _shareAsked[it.id]; });
  }
  function shareOfferEnsureBar() {
    if (el.shareOffer) return el.shareOffer;
    if (!el.composer) return null;
    var bar = document.createElement('div');
    bar.id = 'shareOfferBar';
    bar.hidden = true;
    bar.style.cssText = 'margin:0 0 8px;padding:8px 10px;border-radius:12px;border:1px solid rgba(90,160,255,.45);background:rgba(90,140,255,.10);color:#dbe6fb;font-size:12.5px;line-height:1.5;display:flex;gap:8px;align-items:center;flex-wrap:wrap;';
    el.composer.insertBefore(bar, el.composer.firstChild);
    bar.addEventListener('click', function (ev) {
      var t = ev.target;
      while (t && t !== bar && !(t.getAttribute && t.getAttribute('data-share-offer'))) t = t.parentNode;
      if (!t || t === bar) return;
      var act = t.getAttribute('data-share-offer');
      if (act === 'import') shareOfferAccept();
      else if (act === 'ignore') shareOfferDismiss();
    });
    el.shareOffer = bar;
    return bar;
  }
  function shareOfferRender() {
    var bar = shareOfferEnsureBar();
    if (!bar) return;
    if (!_shareOffer) { bar.hidden = true; bar.innerHTML = ''; return; }
    var o = _shareOffer;
    var what = (o.kind === 'text') ? ('文本：' + String(o.text || '').replace(/\s+/g, ' ').slice(0, 24)) : ('文件：' + String(o.name || '未命名'));
    bar.innerHTML = '<span style="flex:1 1 160px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">收到系统分享（' + C.esc(what) + '），要导入吗？</span>'
      + '<button type="button" data-share-offer="import" style="flex:none;border:1px solid rgba(120,180,255,.5);border-radius:8px;background:transparent;color:#cfe0ff;font-size:12px;padding:3px 10px"' + (_shareOfferBusy ? ' disabled' : '') + '>导入</button>'
      + '<button type="button" data-share-offer="ignore" style="flex:none;border:1px solid rgba(255,255,255,.22);border-radius:8px;background:transparent;color:inherit;font-size:12px;padding:3px 10px">忽略</button>';
    bar.hidden = false;
  }
  function shareOfferDismiss() {
    if (!_shareOffer || _shareOfferBusy) return;
    var id = _shareOffer.id;
    _shareOffer = null;
    shareOfferRender();
    shareInboxDelete(id);
  }
  function shareOfferAccept() {
    if (!_shareOffer || _shareOfferBusy) return;
    var o = _shareOffer;
    if (o.kind === 'text') {
      if (el.input) {
        if (!el.input.value) el.input.value = String(o.text || '');
        else insertInputText(String(o.text || ''));
      }
      autoGrow(); updateSendBtn(); updateHint(); quoteBarSync();
      _shareOffer = null;
      shareOfferRender();
      shareInboxDelete(o.id);
      C.toast('已从系统分享导入输入框，可继续编辑', 'ok');
      try { el.input.focus(); el.input.setSelectionRange(el.input.value.length, el.input.value.length); } catch (e) { /* 忽略 */ }
      return;
    }
    if (o.kind === 'image' || o.kind === 'file') {
      if (_shareFileInflight) { C.toast('上一个分享文件还在导入，请稍候', 'warn'); return; }
      _shareOffer = null;
      shareOfferRender();
      shareInboxTakeFile(o.it);
    }
  }
  /* 同一 id 只询问一次；已有一条在等确认时不叠加。返回 true 表示本轮不用再看后面的条目 */
  function shareOfferPropose(it) {
    if (!it || !it.id) return false;
    if (_shareOffer) return true;
    if (_shareAsked[it.id]) return false;
    _shareAsked[it.id] = 1;
    _shareOffer = { id: it.id, kind: it.kind, name: it.name || '', text: typeof it.text === 'string' ? it.text : '', mime: it.mime || '', it: it };
    shareOfferRender();
    return true;
  }
  function shareInboxPoll() {
    if (document.hidden) return;               /* UI-06：后台不轮询本地收件箱 */
    if (_sharePollBusy) return;
    _sharePollBusy = true;
    C.get('/api/pc/share-inbox?action=list', { timeout: 8000 }).then(function (j) {
      _sharePollBusy = false;
      if (!j || !j.ok || !j.items || !j.items.length) return;
      for (var i = 0; i < j.items.length; i++) {
        var it = j.items[i];
        if (!it || !it.id) continue;
        if (it.kind === 'text' && it.text) { if (shareOfferPropose(it)) return; continue; }
        if (it.kind === 'image' || it.kind === 'file') { if (shareOfferPropose(it)) return; }
      }
    }, function () { _sharePollBusy = false; });
  }

  /* =========================================================
   * S1-B：通知深链 → 任务详情 / 待确认（LocalServer 本地桥，不依赖 PC 在线）
   * ======================================================= */
  var _deepLinkBusy = false;
  function shareDeepLinkPoll() {
    if (document.hidden) return;             /* UI-06：后台不轮询通知深链 */
    if (_deepLinkBusy) return;
    _deepLinkBusy = true;
    C.get('/api/pc/share-inbox?action=deeplink', { timeout: 8000 }).then(function (j) {
      _deepLinkBusy = false;
      if (!j || !j.ok || !j.pending) return;
      var p = j.pending;
      var tid = String(p.task_id || '');
      if (tid) {
        setView('tasks');
        setTimeout(function () {
          try {
            var api = global.WBPCTasks;
            if (api && typeof api.openDetail === 'function') api.openDetail(tid);
          } catch (e) { /* 忽略 */ }
        }, 600);
        return;
      }
      if (String(p.kind || '') === 'approval_pending') {
        setView('chat');
        C.toast('有一项操作待确认', 'warn');
        try { pollPendingOnce(true, S.pendingEpoch); } catch (e) { /* 忽略 */ }
        return;
      }
      C.toast('已打开工作台', 'ok');
    }, function () { _deepLinkBusy = false; });
  }

  function bind() {
    if (el.connPill) el.connPill.addEventListener('click', onConnPill);
    if (el.newChatBtn) el.newChatBtn.addEventListener('click', newChat);
    if (el.settingsBtn) el.settingsBtn.addEventListener('click', openSheet);
    var sessMenuBtn = $('sessMenuBtn');
    if (sessMenuBtn) sessMenuBtn.addEventListener('click', openHistorySheet);
    if (el.input) {
      el.input.addEventListener('input', function () { autoGrow(); updateSendBtn(); quoteBarSync(); });
      el.input.addEventListener('keydown', onInputKeydown);
    }
    if (el.composer) el.composer.addEventListener('click', function (ev) {
      if (ev.target && ev.target.id === 'quoteCancelBtn') quoteCancel();
    });
    if (el.sendBtn) el.sendBtn.addEventListener('click', onSendClick);
    if (el.voiceBtn) el.voiceBtn.addEventListener('click', onVoiceClick);
    if (el.uploadBtn) el.uploadBtn.addEventListener('click', function () {
      if (el.fileInput) el.fileInput.click();
    });
    if (el.fileInput) el.fileInput.addEventListener('change', onFilesPicked);
    if (el.attachBar) el.attachBar.addEventListener('click', onAttachClick);
    if (el.thread) {
      el.thread.addEventListener('scroll', onThreadScroll, { passive: true });
      el.thread.addEventListener('click', onThreadClick);
      el.thread.addEventListener('error', onThreadImgError, true);
      /* S1-C：约 500ms 长按用户消息 → 复制/引用/重新发送；contextmenu 也走同一菜单 */
      el.thread.addEventListener('pointerdown', onThreadPointerDown, { passive: true });
      el.thread.addEventListener('pointermove', onThreadPointerMove, { passive: true });
      el.thread.addEventListener('pointerup', onThreadPointerUp, { passive: true });
      el.thread.addEventListener('pointercancel', onThreadPointerUp, { passive: true });
      el.thread.addEventListener('contextmenu', onThreadContextMenu);
    }
    if (el.empty) el.empty.addEventListener('click', onEmptyClick);
    var ivBox = $('imgview');
    if (ivBox) ivBox.addEventListener('click', closeImageViewer);
    if (el.scrim) el.scrim.addEventListener('click', closeSheet);
    if (el.approveAllow) el.approveAllow.addEventListener('click', function () { answerPending(true); });
    if (el.approveDeny) el.approveDeny.addEventListener('click', function () { answerPending(false); });
    if (el.fab) el.fab.addEventListener('click', function () {
      S.stick = true;
      scrollBottom();
      updateFab();
    });
    document.addEventListener('keydown', onDocKeydown);
    document.addEventListener('visibilitychange', onForeground);
    /* 页面卸载/刷新时释放可能还挂着的保活（keepalive 自身幂等，重复调用不会多减） */
    try {
      global.addEventListener('pagehide', function () { keepalive(false); });
    } catch (e) { /* 忽略 */ }
    bindSheet();
    bindShellNav();
  }

  function boot() {
    cacheEls();
    if (!el.thread || !el.sendBtn || !el.input) return;
    buildExtraNodes();
    obxBoot();                          /* 2026-12-20：离线发件箱条 + 读队列 + 3s 兜底重试 */
    shareInboxPoll();                   /* S1-D：启动即拉本地分享收件箱（强杀重开后仍在） */
    shareDeepLinkPoll();                /* S1-B：通知点开后的一次性深链 */
    setInterval(function () { shareInboxPoll(); shareDeepLinkPoll(); }, 4000);
    renderSheet();
    renderHistorySheet();
    bind();
    setupKeyboard();
    C.on('conn', onConn);
    C.on('theme', function () { updateThemeUI(); });
    /* vc91：初始 view=chat；先清空 S.view 再走一遍 setView，统一应用显隐 / 底栏高亮 / 顶栏 / 离线横幅 */
    S.view = '';
    setView('chat');
    if (el.attachBar) el.attachBar.hidden = true;
    updateThemeUI();
    updateConnUI();
    updateSendBtn();
    updateHint();
    updateEmpty();
    updateFab();
    autoGrow();
    C.handshake().catch(function () { /* 失败状态由 conn 事件渲染 */ });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})(window);
