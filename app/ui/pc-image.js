/* 私人工作台 0.0.1 · 生图页（pc-image.js）— 补丁 2
 *
 * 全权渲染 #imageRoot：结果区（空态 / 生成中 / 完成 / 失败）、提示词 + 负面提示词、
 * 比例与张数（1–4 张排队）、高级参数（步数 / CFG / 种子）、批量任务清单 #imBatch、
 * 最近作品 #imGallery + 图库覆盖面板 #imGalleryPanel + 作品详情 #imDetail、
 * 收藏（#imFav / #imDFav / 星标）、复现（#imRepro / #imDRepro）、按收藏写（#imAssist）、
 * 保存到手机、原图查看。暴露 window.WBPCImage = { init, onShow, onHide }。
 *
 * 依赖 pc-core.js 的 WBPC（get/post/ensureConnected/refreshHandshake/on/toast/esc/icon/...）。
 * 契约：docs/specs/pc-shell-0.0.1-api.md §1/§4/§5；UI：docs/specs/pc-shell-0.0.1-ui.md §4。
 * 模式切换只在点「生成」时发生；onShow 只查询提示，绝不切模式、绝不取消对话。
 */
(function (global) {
  'use strict';

  var C = global.WBPC || {};
  var doc = global.document;

  /* ---------------- 常量 ---------------- */
  var RATIOS = [
    { k: '1:1', w: 1024, h: 1024 },
    { k: '2:3', w: 832, h: 1216 },
    { k: '3:2', w: 1216, h: 832 }
  ];
  var MODE_POLL_MS = 1800;
  var MODE_TIMEOUT_MS = 6 * 60 * 1000;
  var CHAT_POLL_MS = 700;
  var CHAT_WAIT_TIMEOUT_MS = 15 * 60 * 1000;
  var JOB_POLL_MS = 1200;
  var JOB_TIMEOUT_MS = 30 * 60 * 1000;
  var JOB_MAX_FAILS = 6;
  var GALLERY_LIMIT = 12;
  var GALLERY_ALL_LIMIT = 100;
  var GOLDEN_LIMIT = 60;
  var GALLERY_STALE_MS = 5000;
  var FAV_STALE_MS = 5000;
  var DEFAULT_STEPS = 4;
  var DEFAULT_CFG = 1.0;
  var DEFAULT_MOSS_LORA = { name: 'moss\\MossM4lfoid.qkvsplit.safetensors', strength: 0.6 };
  var ASSIST_TIMEOUT_MS = 160000;
  var ABORT = { aborted: true };
  var ID_RE = /^[A-Za-z0-9_-]{1,80}$/;
  var MAX_REFS = 4;
  var ENGINE_META = {
    moss: { name: 'MOSS', go: '生成', note: '4 步蒸馏加速 · 1024 内画质稳；提示词可用中文。' },
    qwen21: { name: 'Qwen-Image 2.1', go: '生成', note: '4 步 Lightning · CFG 1：可上传参照图，输出比例跟随第 1 张参照图；无参照为 1024×1024。' },
    h3: { name: 'MiniMax H3', go: '生成视频', note: 'Turbo 加速 · 图生视频，自带声音；首跑较慢，完成后可直接在页面播放。' }
  };
  var LORA_CHOICES = {
    moss: [
      { name: DEFAULT_MOSS_LORA.name, label: 'Malfoid 风格' }
    ],
    qwen21: [
      { name: 'qwen21_nsfw\\qwen21_fix_1.0_dora.safetensors', label: 'q21_fix_1.0_dora' },
      { name: 'qwen21_nsfw\\edit2511_nsfw_scottzilla.safetensors', label: 'edit2511_scottzilla' },
      { name: 'qwen21_nsfw\\q21_bigbreast_bigbutt.safetensors', label: 'q21_bigbreast_bigbutt' },
      { name: 'qwen21_nsfw\\q21_breasts_slider_v1.safetensors', label: 'q21_breasts_slider_v1' },
      { name: 'qwen21_nsfw\\q21_voluptuous_v1.safetensors', label: 'q21_voluptuous_v1' },
      { name: 'qwen21_nsfw\\q21nsfw_01_f23gg.safetensors', label: 'q21nsfw_01_f23gg' },
      { name: 'qwen21_nsfw\\q21nsfw_03_runninghub_aio.safetensors', label: 'q21nsfw_03_runninghub_aio' }
    ],
    h3: []
  };
  function defaultLoraSel() {
    var o = {};
    o[DEFAULT_MOSS_LORA.name] = DEFAULT_MOSS_LORA.strength;
    return { moss: o, qwen21: {}, h3: {} };
  }

  /* ---------------- 状态 ---------------- */
  var S = {
    inited: false,
    root: null,
    visible: false,
    busy: false,
    phase: '',          /* connect | chatwait | mode | submit | poll */
    token: 0,
    ratio: '1:1',
    dim: null,          /* 复现非标准尺寸时的临时宽高 {w,h} */
    n: 1,
    hint: '',
    formErr: '',
    error: '',
    current: null,      /* { id, prompt, negative, width, height, steps, cfg, seed, model } */
    batch: [],          /* 当前/上一批任务 [{id,seed,state,progress,error,job,position,fails,params}] */
    batchNote: '',
    gen: null,          /* 本轮提交的参数快照 */
    modeInfo: null,
    tasksMap: {},
    saving: false,
    lightboxOpen: false,
    panelOpen: false,
    detailOpen: false,
    detail: null,
    gallery: [],        /* 最近 12 张 */
    galleryAt: 0,
    galleryLoading: false,
    galleryForce: false,
    galleryAll: [],     /* 全部（最多 100） */
    galleryAllAt: 0,
    galleryAllLoading: false,
    galleryAllForce: false,
    goldenList: [],     /* 收藏（golden 集合，权威） */
    favSet: {},
    favAt: 0,
    favLoading: false,
    favForce: false,
    favBusy: false,
    galleryTab: 'all',
    assisting: false,
    hintToken: 0,
    keepAliveOn: false,   /* 原生保活计数必须成对：on 只发一次，false 只减一次 */
    pageHidden: false,    /* UI-07：App 退后台（document.hidden）时暂停轮询，保活不动 */
    submitCtl: null,      /* UI-08：/api/pc/image 提交的 AbortController */
    engine: 'moss',
    h3Mode: 'i2v',
    h3Dim: '640x640',
    h3Dur: 4,
    h3Steps: 4,
    refs: [],             /* 参照图 dataURL 数组（最多 4） */
    refBusy: false,
    loraSel: defaultLoraSel()
  };

  var els = null;
  var modeTimer = null;
  var modeFetching = false;
  var modeTick = null;
  var jobTimer = null;
  var jobFetching = false;
  var jobTick = null;
  var chatTimer = null;
  var chatTick = null;

  /* ---------------- 小工具 ---------------- */
  function byId(id) { return doc.getElementById(id); }
  function esc(s) { return C.esc ? C.esc(s) : String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;'); }
  function icon(name) {
    if (C.icon) return C.icon(name);
    return '<svg class="icon" aria-hidden="true"><use href="#i-' + name + '"></use></svg>';
  }
  /* 星标（sprite 里没有 star，自己内联一个；收藏态由 .is-on 填实） */
  function starIcon() {
    return '<svg class="im-star" viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.6l2.6 5.3 5.8.8-4.2 4.1 1 5.8L12 16.9 6.8 19.6l1-5.8-4.2-4.1 5.8-.8L12 3.6z"/></svg>';
  }
  function clampNum(n, a, b) { n = Number(n); if (!isFinite(n)) return a; return Math.max(a, Math.min(b, n)); }
  function hasCjk(s) { return /[\u4e00-\u9fff]/.test(String(s == null ? '' : s)); }
  function toast(msg, kind) { if (C.toast) C.toast(msg, kind); }
  function noop() { /* 忽略 */ }
  function announce(text) {
    var el = byId('liveStatus');
    if (!el) return;
    try { el.textContent = String(text || ''); } catch (e) { /* 忽略 */ }
  }
  function errTextFrom(e, fallback) {
    var m = '';
    if (e && (e.message || e.error)) m = String(e.message || e.error);
    else if (typeof e === 'string') m = e;
    m = m.replace(/\s+/g, ' ').trim();
    if (!m || !hasCjk(m)) return fallback || '操作失败，请稍后再试';
    return m;
  }
  function errCodeOf(x) {
    if (!x) return '';
    return String(x.code || x.error_code || '');
  }
  function closestAttr(node, attr, stop) {
    while (node && node !== stop) {
      if (node.getAttribute && node.getAttribute(attr) != null) return node;
      node = node.parentNode;
    }
    return null;
  }
  function ratioByKey(k) {
    for (var i = 0; i < RATIOS.length; i++) if (RATIOS[i].k === k) return RATIOS[i];
    return RATIOS[0];
  }
  function connState() { return (C.state && C.state.conn) || 'checking'; }
  function isConnected() { return connState() === 'ok'; }
  function snippet(s, n) {
    s = String(s == null ? '' : s).replace(/\s+/g, ' ').trim();
    n = n || 28;
    return s.length > n ? s.slice(0, n) + '…' : s;
  }

  /* ---------------- 数据规整 ---------------- */
  function normItem(it) {
    if (!it) return null;
    var id = (typeof it === 'string') ? it : it.id;
    if (id == null || id === '') return null;
    id = String(id);
    if (!ID_RE.test(id)) return null;
    if (typeof it !== 'object') return { id: id, prompt: '', negative: '', width: null, height: null, steps: null, cfg: null, seed: null, model: '', favorited: false };
    if (it.has_image === false) return null;
    if (it.state && it.state !== 'done' && it.has_image !== true) return null;
    var video = (it.kind === 'video' || it.engine === 'h3');
    return {
      id: id,
      prompt: it.prompt ? String(it.prompt) : '',
      negative: it.negative ? String(it.negative) : '',
      width: it.width || null,
      height: it.height || null,
      steps: it.steps != null ? it.steps : null,
      cfg: it.cfg != null ? it.cfg : null,
      seed: it.seed != null ? it.seed : null,
      model: it.model ? String(it.model) : '',
      engine: it.engine ? String(it.engine) : '',
      kind: video ? 'video' : 'image',
      has_video: !!it.has_video || (video && !!it.video_url),
      video_url: it.video_url ? String(it.video_url) : '',
      h3Mode: (it.h3_mode === 'i2v' || it.h3_mode === 't2v' || it.h3_mode === 'r2v') ? it.h3_mode : '',
      duration: it.duration != null ? it.duration : null,
      ref_count: it.ref_count || 0,
      loras: it.loras || [],
      favorited: !!it.favorited
    };
  }
  function normItems(r) {
    var items = (r && (r.items || r.images || r.list || r.tasks)) || [];
    var out = [];
    if (!items || !items.length) return out;
    for (var i = 0; i < items.length; i++) {
      var x = normItem(items[i]);
      if (x) out.push(x);
    }
    return out;
  }
  function extractJobs(r) {
    var out = [];
    function push(x) {
      if (x == null) return;
      var id = (typeof x === 'object') ? x.id : x;
      if (id == null || id === '') return;
      id = String(id);
      if (!ID_RE.test(id)) return;
      out.push({ id: id, seed: (x && typeof x === 'object' && x.seed != null) ? x.seed : null });
    }
    if (r && r.jobs && r.jobs.length) {
      for (var i = 0; i < r.jobs.length; i++) push(r.jobs[i]);
    } else if (r && r.job != null) {
      push(r.job);
    }
    return out;
  }
  function findItem(id) {
    id = String(id == null ? '' : id);
    if (!id) return null;
    var lists = [S.galleryAll || [], S.goldenList || [], S.gallery || []];
    for (var l = 0; l < lists.length; l++) {
      for (var i = 0; i < lists[l].length; i++) if (lists[l][i].id === id) return lists[l][i];
    }
    for (var k = 0; k < S.batch.length; k++) {
      if (S.batch[k].id === id && S.batch[k].state === 'done') return makeCurrent(S.batch[k]);
    }
    if (S.current && S.current.id === id) {
      var c = S.current;
      return { id: c.id, prompt: c.prompt || '', negative: c.negative || '', width: c.width || null, height: c.height || null, steps: c.steps, cfg: c.cfg, seed: c.seed, model: c.model || '', favorited: false };
    }
    return null;
  }

  /* ---------------- 影像：引擎 / 参照图 / LoRA 控件 ---------------- */
  function engMeta(k) { return ENGINE_META[k] || ENGINE_META.moss; }
  function loraChoices(k) { return LORA_CHOICES[k] || []; }
  function loraSel(k) { if (!S.loraSel[k]) S.loraSel[k] = {}; return S.loraSel[k]; }
  function selectedLoras() {
    var sel = loraSel(S.engine);
    var list = loraChoices(S.engine);
    var out = [];
    for (var i = 0; i < list.length; i++) {
      var n = list[i].name;
      if (Object.prototype.hasOwnProperty.call(sel, n)) {
        out.push({ name: n, strength: Math.round(clampNum(sel[n], 0, 1.5) * 100) / 100 });
      }
    }
    return out.slice(0, 3);
  }
  function isVideoItem(item) {
    return !!(item && (item.kind === 'video' || item.engine === 'h3' || item.has_video));
  }
  function isDefaultMossLoras(list) {
    return !!(list && list.length === 1 && list[0].name === DEFAULT_MOSS_LORA.name
      && Math.abs(Number(list[0].strength) - DEFAULT_MOSS_LORA.strength) < 0.0001);
  }
  /* 复现时把作品实际用过的用户 LoRA 回填到勾选状态。
     Qwen 的 loras 是精确清单（空 = 没选）；MOSS 空列表按旧默认处理（不覆盖当前勾选）。 */
  function applyItemLoras(item) {
    var src = (item && item.loras) || [];
    var known = loraChoices(S.engine);
    function pickKnown() {
      var out = {};
      for (var i = 0; i < src.length; i++) {
        var nm = src[i] && src[i].name;
        for (var k = 0; k < known.length; k++) {
          if (known[k].name === nm) out[nm] = Math.round(clampNum(src[i].strength, 0, 1.5) * 100) / 100;
        }
      }
      return out;
    }
    if (S.engine === 'qwen21') S.loraSel.qwen21 = pickKnown();
    else if (S.engine === 'moss' && src.length) {
      var m = pickKnown();
      if (Object.keys(m).length) S.loraSel.moss = m;
    }
  }
  function refLimit() { return S.engine === 'h3' ? 1 : MAX_REFS; }
  function updateRefNote() {
    var note = byId('imRefNote');
    if (!note) return;
    if (S.engine === 'qwen21') {
      note.textContent = S.refs.length ? ('已选 ' + S.refs.length + '/' + MAX_REFS + ' 张；输出比例跟随第 1 张') : '可选：最多 4 张。第 1 张决定输出比例与尺寸；不传则文生图 1024×1024。';
    } else if (S.engine === 'h3') {
      var need = S.h3Mode !== 't2v';
      note.textContent = S.h3Mode === 'i2v' ? (need ? '上传 1 张图作首帧；生成视频会从这张图动起来。' : '上传 1 张首帧图。')
        : (S.h3Mode === 'r2v' ? '上传 1 张角色/场景参照图，用来锁定身份与风格。' : '文生视频：不强制上传参照图。');
    } else {
      note.textContent = '';
    }
  }
  function renderRefStrip() {
    var box = byId('imRefStrip');
    if (!box) return;
    var max = refLimit();
    var h = '';
    for (var i = 0; i < S.refs.length; i++) {
      h += '<div class="im-refthumb"><img src="' + esc(S.refs[i]) + '" alt="参照图 ' + (i + 1) + '">'
        + '<button type="button" class="im-refdel" data-refdel="' + i + '" aria-label="移除参照图 ' + (i + 1) + '">×</button></div>';
    }
    box.innerHTML = h;
    var pick = byId('imRefPick');
    if (pick) {
      pick.disabled = !!(S.refBusy || S.refs.length >= max);
      pick.textContent = S.refBusy ? '处理中…' : (S.refs.length >= max ? '已达上限' : '＋ 上传参照图');
    }
    updateRefNote();
  }
  function fileToRef(file) {
    return new Promise(function (resolve, reject) {
      var fr = new FileReader();
      fr.onerror = function () { reject(new Error('读取文件失败')); };
      fr.onload = function () {
        var img = new Image();
        img.onerror = function () { reject(new Error('不是可识别的图片')); };
        img.onload = function () {
          try {
            var mw = img.naturalWidth || img.width;
            var mh = img.naturalHeight || img.height;
            if (!mw || !mh) throw new Error('图片尺寸无效');
            var sc = Math.min(1, 1024 / Math.max(mw, mh));
            var w = Math.max(1, Math.round(mw * sc));
            var hh = Math.max(1, Math.round(mh * sc));
            var cv = doc.createElement('canvas');
            cv.width = w; cv.height = hh;
            var ctx = cv.getContext('2d');
            ctx.fillStyle = '#ffffff';
            ctx.fillRect(0, 0, w, hh);
            ctx.drawImage(img, 0, 0, w, hh);
            var url = cv.toDataURL('image/jpeg', 0.82);
            if (url.length > 1200000) url = cv.toDataURL('image/jpeg', 0.68);
            resolve(url);
          } catch (e) { reject(e); }
        };
        img.src = String(fr.result || '');
      };
      fr.readAsDataURL(file);
    });
  }
  function addRefFiles(files) {
    var list = [];
    for (var i = 0; i < (files ? files.length : 0); i++) list.push(files[i]);
    if (!list.length || S.refBusy || S.busy) return;
    if (S.refs.length >= refLimit()) { toast('参照图已达上限', 'info'); return; }
    S.refBusy = true;
    renderRefStrip();
    function next() {
      if (!list.length || S.refs.length >= refLimit()) {
        S.refBusy = false; renderRefStrip(); return;
      }
      var f = list.shift();
      fileToRef(f).then(function (url) {
        var total = 0;
        for (var k = 0; k < S.refs.length; k++) total += S.refs[k].length;
        if (total + url.length > 3000000) {
          toast('参照图总量过大，请少选几张或换小图', 'error');
        } else if (S.refs.length < refLimit()) {
          S.refs.push(url);
        }
        next();
      }, function (e) {
        toast('参照图读取失败：' + (e && e.message ? e.message : '格式不支持'), 'error');
        next();
      });
    }
    next();
  }
  function renderLoraList() {
    var box = byId('imLoraList');
    if (!box) return;
    var list = loraChoices(S.engine);
    if (!list.length) { box.innerHTML = '<p class="im-loramuted">此模型暂无用户 LoRA</p>'; return; }
    var sel = loraSel(S.engine);
    var h = '';
    for (var i = 0; i < list.length; i++) {
      var n = list[i].name;
      var on = Object.prototype.hasOwnProperty.call(sel, n);
      var v = on ? sel[n] : 0.6;
      var cid = 'imLoraCb' + i;
      h += '<div class="im-lora' + (on ? ' is-on' : '') + '">'
        + '<input type="checkbox" id="' + cid + '" data-lora-check="' + esc(n) + '"' + (on ? ' checked' : '') + '>'
        + '<label for="' + cid + '">' + esc(list[i].label) + '</label>'
        + '<input type="range" min="0" max="1.5" step="0.05" value="' + Number(v).toFixed(2) + '" data-lora-range="' + esc(n) + '"' + (on ? '' : ' disabled') + ' aria-label="强度">'
        + '<span class="im-lora__v" data-lora-val="' + esc(n) + '">' + Number(v).toFixed(2) + '</span>'
        + '</div>';
    }
    box.innerHTML = h;
    var badge = byId('imLoraBadge');
    if (badge) badge.textContent = S.engine === 'qwen21' ? 'Lightning 4步已自动叠加' : '4步蒸馏已自动叠加';
  }
  function updateH3UI() {
    /* r2v 固定走 4 步 ref2v Turbo（后端 h3_steps 也强制 4），速度档不能显示成 8 步 */
    var speedShown = (S.h3Mode === 'r2v') ? '4' : String(S.h3Steps);
    var groups = [['imH3Mode', 'data-h3mode', S.h3Mode], ['imH3Ratio', 'data-h3ratio', S.h3Dim],
                  ['imH3Dur', 'data-h3dur', String(S.h3Dur)], ['imH3Speed', 'data-h3steps', speedShown]];
    for (var g = 0; g < groups.length; g++) {
      var root = byId(groups[g][0]);
      if (!root) continue;
      var btns = root.querySelectorAll('[' + groups[g][1] + ']');
      for (var i = 0; i < btns.length; i++) {
        var on = btns[i].getAttribute(groups[g][1]) === groups[g][2];
        if (on) btns[i].classList.add('is-on'); else btns[i].classList.remove('is-on');
        btns[i].setAttribute('aria-pressed', on ? 'true' : 'false');
      }
    }
    updateRefNote();
  }
  function syncEngineUI() {
    var eng = S.engine || 'moss';
    if (!els || !els.page) return;
    var eb = byId('imEngines');
    if (eb) {
      var bs = eb.querySelectorAll('[data-engine]');
      for (var i = 0; i < bs.length; i++) {
        var on = bs[i].getAttribute('data-engine') === eng;
        if (on) bs[i].classList.add('is-on'); else bs[i].classList.remove('is-on');
        bs[i].setAttribute('aria-selected', on ? 'true' : 'false');
      }
    }
    var neg = byId('imNegField'); if (neg) neg.hidden = eng !== 'moss';
    var refBox = byId('imRefBox'); if (refBox) refBox.hidden = eng === 'moss';
    var h3 = byId('imH3Box'); if (h3) h3.hidden = eng !== 'h3';
    var lb = byId('imLoraBox'); if (lb) lb.hidden = eng === 'h3';
    var rb = byId('imRatioBox'); if (rb) rb.hidden = eng !== 'moss';
    var cb = byId('imCountBox'); if (cb) cb.hidden = eng === 'h3';
    var adv = byId('imAdv'); if (adv) adv.hidden = eng !== 'moss';
    var note = byId('imMediaNote'); if (note) note.textContent = engMeta(eng).note;
    var inp = byId('imRefInput');
    if (inp) { inp.multiple = (eng === 'qwen21'); inp.setAttribute('accept', 'image/*'); }
    var rl = byId('imRefLabel'); if (rl) rl.textContent = eng === 'qwen21' ? '参照图（可多张）' : '首帧 / 参照图';
    if (els.prompt) {
      els.prompt.setAttribute('placeholder', eng === 'h3' ? '描述镜头、动作、场景与声音…' : (eng === 'qwen21' ? '描述画面；有参照图时可写“把…换成…”…' : '一句话描述要生成的画面…'));
    }
    if (eng === 'h3' && S.refs.length > 1) S.refs = S.refs.slice(0, 1);
    renderRefStrip();
    renderLoraList();
    updateH3UI();
    updateRatioUI();
    updateCountUI();
    renderGo();
    renderHint();
  }
  function setEngine(key) {
    if (S.busy || !ENGINE_META[key] || S.engine === key) return;
    S.engine = key;
    S.formErr = '';
    S.error = '';
    S.current = null;
    S.dim = null;
    syncEngineUI();
    renderStage();
  }

  /* ---------------- 模板 ---------------- */
  function template() {
    return ''
      + '<div class="im-page" id="imPage">'
      + '  <button type="button" class="im-local" id="imLocal" onclick="window.__wbOpenLocalImg && window.__wbOpenLocalImg()" title="用手机本地算力出图（local-t2i），不占用电脑">'
      + '    <span class="im-local__t">本机生图</span><span class="im-local__d">手机本地算力 · local-t2i · 不占电脑</span><span class="im-local__go">去本机生图 ›</span>'
      + '  </button>'
      + '  <div class="im-engines" id="imEngines" role="tablist" aria-label="影像模型">'
      + '    <button type="button" class="im-engine is-on" data-engine="moss" role="tab" aria-selected="true"><b>MOSS</b><span>4步出图</span></button>'
      + '    <button type="button" class="im-engine" data-engine="qwen21" role="tab" aria-selected="false"><b>Qwen 2.1</b><span>4步 · 参照图</span></button>'
      + '    <button type="button" class="im-engine" data-engine="h3" role="tab" aria-selected="false"><b>MiniMax H3</b><span>图生视频</span></button>'
      + '  </div>'
      + '  <div class="im-stage" id="imStage" aria-live="polite"></div>'
      + '  <section class="im-batch" id="imBatch" aria-label="本批任务" hidden>'
      + '    <div class="im-batch__head"><span class="im-batch__title">本批任务</span><span class="im-batch__count" id="imBatchCount"></span></div>'
      + '    <div class="im-batch__list" id="imBatchList"></div>'
      + '  </section>'
      + '  <section class="im-form" aria-label="影像设置">'
      + '    <div class="im-field">'
      + '      <div class="im-field__head">'
      + '        <label class="im-label" for="imPrompt">画面描述</label>'
      + '        <button type="button" class="im-assist" id="imAssist" title="按你的收藏风格写提示词">' + icon('sparkles') + '<span id="imAssistLabel">按收藏写</span></button>'
      + '      </div>'
      + '      <textarea id="imPrompt" class="im-prompt" rows="2" placeholder="一句话描述要生成的画面…" enterkeyhint="done" autocomplete="off" spellcheck="false" maxlength="2000" aria-label="画面描述"></textarea>'
      + '      <p class="im-assist-note" id="imAssistNote" hidden></p>'
      + '    </div>'
      + '    <div class="im-field" id="imNegField">'
      + '      <label class="im-label" for="imNeg">负面提示词</label>'
      + '      <textarea id="imNeg" class="im-prompt im-prompt--neg" rows="1" placeholder="不想出现的元素（可选）…" enterkeyhint="done" autocomplete="off" spellcheck="false" maxlength="1000" aria-label="负面提示词"></textarea>'
      + '    </div>'
      + '    <div class="im-group im-refbox" id="imRefBox" hidden>'
      + '      <div class="im-refhead"><span class="im-label" id="imRefLabel">参照图</span><button type="button" class="im-refpick" id="imRefPick">＋ 上传参照图</button><input type="file" id="imRefInput" accept="image/*" multiple hidden></div>'
      + '      <div class="im-refstrip" id="imRefStrip"></div>'
      + '      <p class="im-refnote" id="imRefNote"></p>'
      + '    </div>'
      + '    <div class="im-h3box" id="imH3Box" hidden>'
      + '      <div class="im-group"><span class="im-label">视频方式</span><div class="im-chips im-chips--h3" id="imH3Mode" role="group" aria-label="视频方式">'
      + '        <button type="button" class="im-chip is-on" data-h3mode="i2v" aria-pressed="true">首帧动起来</button>'
      + '        <button type="button" class="im-chip" data-h3mode="t2v" aria-pressed="false">文生视频</button>'
      + '        <button type="button" class="im-chip" data-h3mode="r2v" aria-pressed="false">参照锁角色</button>'
      + '      </div></div>'
      + '      <div class="im-group"><span class="im-label">画面比例</span><div class="im-chips im-chips--ratio" id="imH3Ratio" role="group" aria-label="视频比例">'
      + '        <button type="button" class="im-chip" data-h3ratio="480x640" aria-pressed="false"><span class="im-chip__k">竖屏</span><span class="im-chip__v">480×640</span></button>'
      + '        <button type="button" class="im-chip is-on" data-h3ratio="640x640" aria-pressed="true"><span class="im-chip__k">方形</span><span class="im-chip__v">640×640</span></button>'
      + '        <button type="button" class="im-chip" data-h3ratio="640x480" aria-pressed="false"><span class="im-chip__k">横屏</span><span class="im-chip__v">640×480</span></button>'
      + '      </div></div>'
      + '      <div class="im-group"><span class="im-label">时长</span><div class="im-chips im-chips--n" id="imH3Dur" role="group" aria-label="视频时长">'
      + '        <button type="button" class="im-chip" data-h3dur="3" aria-pressed="false">约 3 秒</button>'
      + '        <button type="button" class="im-chip is-on" data-h3dur="4" aria-pressed="true">约 4 秒</button>'
      + '        <button type="button" class="im-chip" data-h3dur="5" aria-pressed="false">约 5 秒</button>'
      + '      </div></div>'
      + '      <div class="im-group"><span class="im-label">速度</span><div class="im-chips im-chips--n" id="imH3Speed" role="group" aria-label="H3 速度档">'
      + '        <button type="button" class="im-chip is-on" data-h3steps="4" aria-pressed="true">4 步极速</button>'
      + '        <button type="button" class="im-chip" data-h3steps="8" aria-pressed="false">8 步稳</button>'
      + '      </div></div>'
      + '      <p class="im-refnote">H3 生成的视频自带声音；首跑需加载大模型，约 2–8 分钟。</p>'
      + '    </div>'
      + '    <div class="im-lorabox" id="imLoraBox">'
      + '      <div class="im-lorahead"><span class="im-label">LoRA 叠加</span><span class="im-lorabadge" id="imLoraBadge">4步加速已自动叠加</span></div>'
      + '      <div class="im-loralist" id="imLoraList"></div>'
      + '    </div>'
      + '    <div class="im-group" id="imRatioBox">'
      + '      <span class="im-label" id="imRatioLabel">比例</span>'
      + '      <div class="im-chips im-chips--ratio" id="imRatio" role="group" aria-labelledby="imRatioLabel">'
      + '        <button type="button" class="im-chip is-on" data-ratio="1:1" aria-pressed="true"><span class="im-chip__k">1:1</span><span class="im-chip__v">1024×1024</span></button>'
      + '        <button type="button" class="im-chip" data-ratio="2:3" aria-pressed="false"><span class="im-chip__k">竖图</span><span class="im-chip__v">832×1216</span></button>'
      + '        <button type="button" class="im-chip" data-ratio="3:2" aria-pressed="false"><span class="im-chip__k">横图</span><span class="im-chip__v">1216×832</span></button>'
      + '      </div>'
      + '    </div>'
      + '    <div class="im-group im-group--inline" id="imCountBox">'
      + '      <span class="im-label" id="imCountLabel">张数</span>'
      + '      <div class="im-chips im-chips--n" id="imCount" role="group" aria-labelledby="imCountLabel">'
      + '        <button type="button" class="im-chip is-on" data-n="1" aria-pressed="true">1 张</button>'
      + '        <button type="button" class="im-chip" data-n="2" aria-pressed="false">2 张</button>'
      + '        <button type="button" class="im-chip" data-n="3" aria-pressed="false">3 张</button>'
      + '        <button type="button" class="im-chip" data-n="4" aria-pressed="false">4 张</button>'
      + '      </div>'
      + '    </div>'
      + '    <details class="im-adv" id="imAdv">'
      + '      <summary class="im-adv__sum"><span>高级</span>' + icon('chevron') + '</summary>'
      + '      <div class="im-adv__grid">'
      + '        <label class="im-mini" for="imSteps"><span class="im-mini__k">步数</span><input class="im-input" id="imSteps" type="number" min="1" max="60" step="1" value="4" inputmode="numeric" autocomplete="off"></label>'
      + '        <label class="im-mini" for="imCfg"><span class="im-mini__k">CFG</span><input class="im-input" id="imCfg" type="number" min="0" max="20" step="0.5" value="1" inputmode="decimal" autocomplete="off"></label>'
      + '        <label class="im-mini" for="imSeed"><span class="im-mini__k">种子</span><input class="im-input" id="imSeed" type="text" inputmode="numeric" placeholder="留空随机" maxlength="12" autocomplete="off"></label>'
      + '      </div>'
      + '      <p class="im-adv__note">MOSS 默认 4 步 / CFG 1.0（>12 步按加速档 4 步执行）；种子留空则每次随机。</p>'
      + '    </details>'
      + '    <p class="im-medianote" id="imMediaNote"></p>'
      + '    <p class="im-hint" id="imHint" hidden></p>'
      + '    <button class="im-go" id="imGo" type="button" disabled aria-busy="false" title="先与电脑握手">'
      + icon('sparkles') + '<span id="imGoLabel">生成</span>'
      + '    </button>'
      + '  </section>'
      + '  <section class="im-gallery" id="imGallery" aria-label="最近作品" hidden>'
      + '    <div class="im-gallery__head">'
      + '      <h2 class="im-gallery__title">最近作品</h2>'
      + '      <button type="button" class="im-gallery__open" id="imGalleryOpen" aria-label="查看全部作品"><span>查看全部</span>' + icon('chevron') + '</button>'
      + '    </div>'
      + '    <div class="im-strip" id="imStrip"></div>'
      + '  </section>'
      + '</div>'
      + '<div class="im-lightbox" id="imLightbox" role="dialog" aria-modal="true" aria-label="查看原图" hidden>'
      + '  <button class="im-lightbox__close" id="imLightClose" type="button" aria-label="关闭原图">' + icon('close') + '</button>'
      + '  <img class="im-lightbox__img" id="imLightImg" alt="原图">'
      + '</div>'
      + '<div class="im-panel" id="imGalleryPanel" role="dialog" aria-modal="true" aria-label="作品图库" hidden>'
      + '  <div class="im-panel__sheet">'
      + '    <header class="im-panel__head"><h2 class="im-panel__title">作品图库</h2><button type="button" class="im-iconbtn" id="imGClose" aria-label="关闭图库">' + icon('close') + '</button></header>'
      + '    <div class="im-panel__tabs" role="tablist" aria-label="作品筛选">'
      + '      <button type="button" class="im-tab is-on" id="imGTabAll" role="tab" aria-selected="true"><span>全部</span><span class="im-tab__count" id="imGCountAll">0</span></button>'
      + '      <button type="button" class="im-tab" id="imGTabFav" role="tab" aria-selected="false"><span>收藏</span><span class="im-tab__count" id="imGCountFav">0</span></button>'
      + '    </div>'
      + '    <div class="im-panel__scroll" id="imGScroll">'
      + '      <div class="im-grid" id="imGrid"></div>'
      + '      <div class="im-panel__empty" id="imGEmpty" hidden></div>'
      + '    </div>'
      + '  </div>'
      + '</div>'
      + '<div class="im-detail" id="imDetail" role="dialog" aria-modal="true" aria-label="作品详情" hidden></div>';
  }

  /* ---------------- 初始化 ---------------- */
  function init() {
    if (S.inited) return;
    var root = byId('imageRoot');
    if (!root) return;
    S.root = root;
    S.inited = true;
    /* 浮层挂到 #app 下（不放进 #imageRoot）：避免被视图容器裁切，
       同时与壳的 #toast（.app 内 z-index 80）处于同一层叠上下文，toast 能浮在面板/详情/原图之上。 */
    var host = byId('app') || doc.body;
    var oldIds = ['imLightbox', 'imGalleryPanel', 'imDetail'];
    for (var oi = 0; oi < oldIds.length; oi++) {
      var old = byId(oldIds[oi]);
      if (old && old.parentNode) old.parentNode.removeChild(old);
    }
    root.innerHTML = template();
    for (var mi = 0; mi < oldIds.length; mi++) {
      var mv = byId(oldIds[mi]);
      if (mv && mv.parentNode !== host) host.appendChild(mv);
    }
    els = {
      page: byId('imPage'),
      stage: byId('imStage'),
      batch: byId('imBatch'),
      batchList: byId('imBatchList'),
      batchCount: byId('imBatchCount'),
      prompt: byId('imPrompt'),
      neg: byId('imNeg'),
      assist: byId('imAssist'),
      assistLabel: byId('imAssistLabel'),
      assistNote: byId('imAssistNote'),
      ratio: byId('imRatio'),
      count: byId('imCount'),
      adv: byId('imAdv'),
      steps: byId('imSteps'),
      cfg: byId('imCfg'),
      seed: byId('imSeed'),
      hint: byId('imHint'),
      go: byId('imGo'),
      goLabel: byId('imGoLabel'),
      gallery: byId('imGallery'),
      galleryOpen: byId('imGalleryOpen'),
      strip: byId('imStrip'),
      lightbox: byId('imLightbox'),
      lightClose: byId('imLightClose'),
      lightImg: byId('imLightImg'),
      panel: byId('imGalleryPanel'),
      panelSheet: null,
      gClose: byId('imGClose'),
      tabAll: byId('imGTabAll'),
      tabFav: byId('imGTabFav'),
      gCountAll: byId('imGCountAll'),
      gCountFav: byId('imGCountFav'),
      gScroll: byId('imGScroll'),
      grid: byId('imGrid'),
      gEmpty: byId('imGEmpty'),
      detail: byId('imDetail')
    };
    bind();
    autoGrowPrompt();
    autoGrowNeg();
    updateRatioUI();
    updateCountUI();
    renderGallery();
    renderStage();
    updateBatchUI();
    renderGo();
    renderHint();
    updateSaveBtn();
    updatePanelCounts();
    syncEngineUI();
  }

  function ensureInit() {
    if (!S.inited || !S.root || !S.root.parentNode) {
      S.inited = false;
      S.root = null;
      els = null;
      init();
    }
    return !!S.inited && !!els;
  }

  /* ---------------- 表单 ---------------- */
  function autoGrowEl(el, minH, maxH) {
    if (!el) return;
    el.style.height = 'auto';
    var sh = el.scrollHeight || minH;
    el.style.height = Math.min(Math.max(sh, minH), maxH) + 'px';
    el.style.overflowY = sh > maxH ? 'auto' : 'hidden';
  }
  function autoGrowPrompt() { if (els && els.prompt) autoGrowEl(els.prompt, 50, 150); }
  function autoGrowNeg() { if (els && els.neg) autoGrowEl(els.neg, 44, 110); }

  function scrollToStage(blurInput) {
    if (blurInput && doc.activeElement && doc.activeElement.tagName === 'TEXTAREA') {
      try { doc.activeElement.blur(); } catch (e) { /* 忽略 */ }
    }
    if (!els || !els.page) return;
    try { els.page.scrollTop = 0; } catch (e2) { /* 忽略 */ }
  }

  function setRatio(k) {
    var r = ratioByKey(k);
    if (!r) return;
    S.ratio = r.k;
    S.dim = null;
    updateRatioUI();
    clearFormErr();
  }

  function updateRatioUI() {
    if (!els || !els.ratio) return;
    var btns = els.ratio.querySelectorAll('[data-ratio]');
    for (var i = 0; i < btns.length; i++) {
      var on = btns[i].getAttribute('data-ratio') === S.ratio;
      if (on) btns[i].classList.add('is-on'); else btns[i].classList.remove('is-on');
      btns[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
  }

  function setCount(n) {
    n = parseInt(n, 10);
    S.n = (n >= 1 && n <= 4) ? n : 1;
    updateCountUI();
    clearFormErr();
  }

  function updateCountUI() {
    if (!els || !els.count) return;
    var btns = els.count.querySelectorAll('[data-n]');
    for (var i = 0; i < btns.length; i++) {
      var on = (parseInt(btns[i].getAttribute('data-n'), 10) || 1) === S.n;
      if (on) btns[i].classList.add('is-on'); else btns[i].classList.remove('is-on');
      btns[i].setAttribute('aria-pressed', on ? 'true' : 'false');
    }
  }

  function clearFormErr() {
    if (!S.formErr) return;
    S.formErr = '';
    renderHint();
  }

  function syncRatioFromDims(w, h, allowOverride) {
    w = Number(w); h = Number(h);
    if (w > 0 && h > 0) {
      for (var i = 0; i < RATIOS.length; i++) {
        if (RATIOS[i].w === w && RATIOS[i].h === h) {
          S.ratio = RATIOS[i].k;
          S.dim = null;
          updateRatioUI();
          return;
        }
      }
      S.dim = allowOverride ? { w: w, h: h } : null;
    } else {
      S.dim = null;
    }
    updateRatioUI();
  }

  /* 读取并规范化参数；出错返回 { error } */
  function readParams() {
    var dim = S.dim || ratioByKey(S.ratio);
    var steps = parseInt(els.steps.value, 10);
    if (isNaN(steps)) steps = DEFAULT_STEPS;
    steps = Math.round(clampNum(steps, 1, 60));
    var cfgRaw = String(els.cfg.value == null ? '' : els.cfg.value).replace(',', '.').trim();
    var cfg = parseFloat(cfgRaw);
    if (isNaN(cfg)) cfg = DEFAULT_CFG;
    cfg = Math.round(clampNum(cfg, 0, 20) * 100) / 100;
    els.steps.value = String(steps);
    els.cfg.value = String(cfg);

    var seedRaw = String(els.seed.value == null ? '' : els.seed.value).trim();
    var seed = null;
    if (seedRaw !== '') {
      if (!/^\d{1,12}$/.test(seedRaw)) return { error: '种子请填 0–999999999999 的整数，或留空随机' };
      seed = parseInt(seedRaw, 10);
      if (!isFinite(seed)) return { error: '种子请填 0–999999999999 的整数，或留空随机' };
    }
    var eng = S.engine || 'moss';
    if (eng === 'qwen21') {
      if (S.refBusy) return { error: '参照图还在处理，稍等一下' };
      return {
        engine: 'qwen21', negative: '', width: 1024, height: 1024,
        steps: 4, cfg: 1.0, seed: seed, n: clampNum(S.n, 1, 4),
        refs: S.refs.slice(0, MAX_REFS), loras: selectedLoras()
      };
    }
    if (eng === 'h3') {
      if (S.refBusy) return { error: '参照图还在处理，稍等一下' };
      if (S.h3Mode !== 't2v' && !S.refs.length) {
        return { error: S.h3Mode === 'i2v' ? '首帧动起来：先上传 1 张图作为首帧' : '参照锁角色：先上传 1 张角色/场景参照图' };
      }
      var hp = String(S.h3Dim || '640x640').split('x');
      var hw = parseInt(hp[0], 10) || 640, hhh = parseInt(hp[1], 10) || 640;
      return {
        engine: 'h3', negative: '', width: hw, height: hhh,
        steps: (S.h3Mode === 'r2v') ? 4 : (S.h3Steps || 4), cfg: 1.0, seed: seed, n: 1,
        h3Mode: S.h3Mode, duration: S.h3Dur || 4,
        refs: S.h3Mode === 't2v' ? [] : S.refs.slice(0, 1), loras: []
      };
    }
    return {
      engine: 'moss',
      negative: String(els.neg.value == null ? '' : els.neg.value).trim(),
      width: dim.w,
      height: dim.h,
      steps: steps,
      cfg: cfg,
      seed: seed,
      n: clampNum(S.n, 1, 4),
      loras: selectedLoras()
    };
  }

  function normalizeNumeric() {
    if (!els) return;
    var steps = parseInt(els.steps.value, 10);
    els.steps.value = String(isNaN(steps) ? DEFAULT_STEPS : Math.round(clampNum(steps, 1, 60)));
    var cfg = parseFloat(String(els.cfg.value == null ? '' : els.cfg.value).replace(',', '.'));
    els.cfg.value = String(isNaN(cfg) ? DEFAULT_CFG : Math.round(clampNum(cfg, 0, 20) * 100) / 100);
  }

  function fillFormFrom(item, all) {
    if (!item) return;
    if (item.engine && ENGINE_META[item.engine]) S.engine = item.engine;
    if (item.h3Mode === 'i2v' || item.h3Mode === 't2v' || item.h3Mode === 'r2v') S.h3Mode = item.h3Mode;
    if (els.prompt) { els.prompt.value = item.prompt || ''; autoGrowPrompt(); }
    if (els.neg) { els.neg.value = item.negative || ''; autoGrowNeg(); }
    if (all) {
      var steps = parseInt(item.steps, 10);
      els.steps.value = String(isNaN(steps) ? DEFAULT_STEPS : Math.round(clampNum(steps, 1, 60)));
      var cfg = parseFloat(item.cfg);
      els.cfg.value = String(isNaN(cfg) ? DEFAULT_CFG : Math.round(clampNum(cfg, 0, 20) * 100) / 100);
      els.seed.value = (item.seed != null && item.seed !== '') ? String(item.seed) : '';
      S.n = 1;
      updateCountUI();
      syncRatioFromDims(item.width, item.height, true);
      applyItemLoras(item);
    } else if (item.width && item.height) {
      syncRatioFromDims(item.width, item.height, false);
    }
    if (S.engine === 'h3' && item.width && item.height) S.h3Dim = item.width + 'x' + item.height;
    S.formErr = '';
    syncEngineUI();
    renderHint();
  }

  /* ---------------- 事件绑定 ---------------- */
  function bind() {
    els.prompt.addEventListener('input', function () {
      autoGrowPrompt();
      clearFormErr();
    });
    els.prompt.addEventListener('keydown', function (e) {
      if ((e.metaKey || e.ctrlKey) && (e.key === 'Enter' || e.keyCode === 13)) {
        e.preventDefault();
        startGenerate();
      }
    });
    els.neg.addEventListener('input', function () {
      autoGrowNeg();
      clearFormErr();
    });
    els.assist.addEventListener('click', runAssist);
    els.ratio.addEventListener('click', function (e) {
      var b = closestAttr(e.target, 'data-ratio', els.ratio);
      if (b) setRatio(b.getAttribute('data-ratio'));
    });
    els.count.addEventListener('click', function (e) {
      var b = closestAttr(e.target, 'data-n', els.count);
      if (b) setCount(parseInt(b.getAttribute('data-n'), 10) || 1);
    });
    els.steps.addEventListener('blur', normalizeNumeric);
    els.cfg.addEventListener('blur', normalizeNumeric);
    els.seed.addEventListener('input', clearFormErr);
    var engRoot = byId('imEngines');
    if (engRoot) engRoot.addEventListener('click', function (e) {
      var b = closestAttr(e.target, 'data-engine', engRoot);
      if (b) setEngine(b.getAttribute('data-engine'));
    });
    var rp = byId('imRefPick'), ri = byId('imRefInput');
    if (rp && ri) {
      rp.addEventListener('click', function () { if (!S.refBusy && !S.busy) ri.click(); });
      ri.addEventListener('change', function () {
        if (!S.busy && ri.files && ri.files.length) addRefFiles(ri.files);
        ri.value = '';
      });
    }
    var rs = byId('imRefStrip');
    if (rs) rs.addEventListener('click', function (e) {
      var b = closestAttr(e.target, 'data-refdel', rs);
      if (!b || S.busy) return;
      var i = parseInt(b.getAttribute('data-refdel'), 10);
      if (i >= 0 && i < S.refs.length) { S.refs.splice(i, 1); renderRefStrip(); }
    });
    function bindChips(id, attr, fn) {
      var r = byId(id);
      if (!r) return;
      r.addEventListener('click', function (e) {
        if (S.busy) return;
        var b = closestAttr(e.target, attr, r);
        if (!b) return;
        fn(b.getAttribute(attr));
        updateH3UI();
        clearFormErr();
      });
    }
    bindChips('imH3Mode', 'data-h3mode', function (v) { S.h3Mode = v; });
    bindChips('imH3Ratio', 'data-h3ratio', function (v) { S.h3Dim = v; });
    bindChips('imH3Dur', 'data-h3dur', function (v) { S.h3Dur = parseInt(v, 10) || 4; });
    bindChips('imH3Speed', 'data-h3steps', function (v) { S.h3Steps = parseInt(v, 10) || 4; });
    var ll = byId('imLoraList');
    if (ll) {
      ll.addEventListener('change', function (e) {
        var t = e.target;
        if (!t || !t.getAttribute || t.getAttribute('data-lora-check') == null) return;
        var name = t.getAttribute('data-lora-check');
        var sel = loraSel(S.engine);
        if (t.checked) {
          if (Object.keys(sel).length >= 3 && !Object.prototype.hasOwnProperty.call(sel, name)) {
            t.checked = false; toast('最多叠加 3 个 LoRA', 'info'); return;
          }
          var row = t.parentNode;
          var rg = row ? row.querySelector('[data-lora-range]') : null;
          sel[name] = rg ? Math.round(clampNum(parseFloat(rg.value) || 0.6, 0, 1.5) * 100) / 100 : 0.6;
        } else {
          delete sel[name];
        }
        renderLoraList();
      });
      ll.addEventListener('input', function (e) {
        var t = e.target;
        if (!t || !t.getAttribute || t.getAttribute('data-lora-range') == null) return;
        var name = t.getAttribute('data-lora-range');
        var row = t.parentNode;
        var cb = row ? row.querySelector('[data-lora-check]') : null;
        if (!cb || !cb.checked) return;
        var v = Math.round(clampNum(parseFloat(t.value) || 0, 0, 1.5) * 100) / 100;
        loraSel(S.engine)[name] = v;
        var val = row.querySelector('[data-lora-val]'); if (val) val.textContent = v.toFixed(2);
      });
    }
    els.go.addEventListener('click', startGenerate);
    els.stage.addEventListener('click', onStageClick);
    els.batchList.addEventListener('click', function (e) {
      var b = closestAttr(e.target, 'data-batch-id', els.batchList);
      if (b) selectResult(b.getAttribute('data-batch-id'));
    });
    els.strip.addEventListener('click', function (e) {
      var b = closestAttr(e.target, 'data-id', els.strip);
      if (b) openWork(b.getAttribute('data-id'));
    });
    /* 缩略图加载失败：隐藏 img、容器显示占位（error 不冒泡，用捕获） */
    els.strip.addEventListener('error', function (e) {
      var img = e.target;
      if (!img || img.tagName !== 'IMG' || !img.parentNode) return;
      img.style.display = 'none';
      if (img.parentNode.classList) img.parentNode.classList.add('is-broken');
    }, true);
    els.galleryOpen.addEventListener('click', openGalleryPanel);
    els.panel.addEventListener('click', onPanelClick);
    els.grid.addEventListener('error', function (e) {
      var img = e.target;
      if (!img || img.tagName !== 'IMG' || !img.parentNode) return;
      img.style.display = 'none';
      if (img.parentNode.classList) img.parentNode.classList.add('is-broken');
    }, true);
    els.detail.addEventListener('click', onDetailClick);
    els.detail.addEventListener('error', function (e) {
      var img = e.target;
      if (!img || img.id !== 'imDBig') return;
      var fb = img.getAttribute('data-fallback');
      if (fb && img.getAttribute('data-fb') !== '1') {
        img.setAttribute('data-fb', '1');
        applyCachedSrc(img, fb);
      } else {
        var b = byId('imDBigBtn');
        if (b && b.classList) b.classList.add('is-broken');
      }
    }, true);
    els.lightbox.addEventListener('click', function (e) {
      var node = e.target;
      while (node && node !== els.lightbox) {
        if (node.id === 'imLightClose') { closeLightbox(); return; }
        node = node.parentNode;
      }
      if (e.target === els.lightbox) closeLightbox();
    });
    doc.addEventListener('keydown', function (e) {
      if (e.key !== 'Escape' && e.keyCode !== 27) return;
      if (S.lightboxOpen) { e.preventDefault(); closeLightbox(); return; }
      if (S.detailOpen) { e.preventDefault(); closeDetail(); return; }
      if (S.panelOpen) { e.preventDefault(); closeGalleryPanel(); }
    });
    /* 兜底：pc-chat.js 没调 onShow/onHide 时，按 #modeSeg 点击同步显隐 */
    var seg = byId('modeSeg');
    if (seg) {
      seg.addEventListener('click', function (e) {
        var b = closestAttr(e.target, 'data-view', seg);
        if (!b) return;
        var view = b.getAttribute('data-view');
        if (view === 'image') {
          if (!S.visible) onShow();
        } else if (S.visible) {
          onHide();
        }
      });
    }
    if (C.on) {
      C.on('conn', function () {
        if (!S.inited || !els) return;
        renderGo();
        if (isConnected()) {
          if (S.visible && !S.busy) {
            queryModeHint();
            refreshGallery(false);
            refreshFavorites(false);
          }
        } else {
          S.hint = '';
          S.hintToken++;
          if (!S.busy) renderHint();
        }
      });
    }
  }

  /* ---------------- 结果区 ---------------- */
  function stageKind() {
    if (S.busy) return 'busy';
    if (S.error) return 'error';
    if (S.current) return 'done';
    return 'empty';
  }

  function emptyHtml() {
    return '<div class="im-empty">'
      + '<div class="im-empty__art" aria-hidden="true">' + icon('image') + '</div>'
      + '<p class="im-empty__title">描述你想要的画面</p>'
      + '<p class="im-empty__sub">写一句提示词，选好比例，点「生成」。</p>'
      + '</div>';
  }

  function errorHtml() {
    return '<div class="im-error" role="alert">'
      + '<div class="im-error__art" aria-hidden="true">' + icon('alert') + '</div>'
      + '<p class="im-error__title">这次没生成出来</p>'
      + '<p class="im-error__msg">' + esc(S.error || '请稍后再试') + '</p>'
      + '<button type="button" class="im-btn" id="imRetry">' + icon('refresh') + '<span>再试一次</span></button>'
      + '</div>';
  }

  function busyHtml() {
    return '<div class="im-progress" role="status">'
      + '<div class="im-progress__head">'
      + '<span class="im-spinner" aria-hidden="true"></span>'
      + '<span class="im-progress__title" id="imStageText"></span>'
      + '<span class="im-progress__pct" id="imStagePct" hidden></span>'
      + '</div>'
      + '<div class="im-bar is-indet" id="imBar" role="progressbar" aria-valuemin="0" aria-valuemax="100"><i id="imBarFill"></i></div>'
      + '<p class="im-progress__sub" id="imStageSub"></p>'
      + '</div>';
  }

  /* ---------------- 本地图片缓存（task-10 / vc96）：cache-first 注入 + 列表离线缓存 ---------------- */
  var GAL_CACHE_KEY = 'wb_img_list_cache_v1';
  var GAL_ALL_CACHE_KEY = 'wb_img_list_cache_v1_all';
  function hydrateEls(root) {
    try { if (root && C && C.hydrateImgs) C.hydrateImgs(root); } catch (e) { /* 缓存增强失败不影响显示 */ }
  }
  function applyCachedSrc(img, url) {
    if (!img || !url) return;
    try {
      if (C && C.hydrateImgUrl) { C.hydrateImgUrl(url, function (src) { img.setAttribute('src', src); }); return; }
    } catch (e) { /* 忽略 */ }
    img.setAttribute('src', url);
  }
  function saveListCache(key, items) {
    try { global.localStorage.setItem(key, JSON.stringify({ at: Date.now(), items: (items || []).slice(0, 120) })); } catch (e) { /* 配额满忽略 */ }
  }
  function loadListCache(key) {
    try {
      var o = JSON.parse(global.localStorage.getItem(key) || 'null');
      if (o && Array.isArray(o.items) && o.items.length) return o.items;
    } catch (e) { /* 忽略 */ }
    return null;
  }
  function galleryNote(txt) {
    if (!els || !els.gallery) return;
    var n = byId('imOfflineNote');
    if (!n) {
      n = doc.createElement('div');
      n.id = 'imOfflineNote';
      n.style.cssText = 'font-size:11px;line-height:1.5;color:#f0b95a;margin:4px 2px 0;';
      if (els.strip && els.strip.parentNode) els.strip.parentNode.insertBefore(n, els.strip);
    }
    n.textContent = txt || '';
    n.hidden = !txt;
  }
  function panelNote(txt) {
    if (!els || !els.gScroll || !els.grid) return;
    var n = byId('imPanelOfflineNote');
    if (!n) {
      n = doc.createElement('div');
      n.id = 'imPanelOfflineNote';
      n.style.cssText = 'font-size:11px;line-height:1.5;color:#f0b95a;margin:6px 2px 0;';
      els.gScroll.insertBefore(n, els.grid);
    }
    n.textContent = txt || '';
    n.hidden = !txt;
  }
  function useGalleryFallback() {
    var items = loadListCache(GAL_CACHE_KEY);
    if (items) {
      S.gallery = items.slice(0, GALLERY_LIMIT);
      S.galleryAt = 0;
      renderGallery();
      galleryNote('离线缓存 · 显示上次的作品列表（' + S.gallery.length + ' 条）');
      return true;
    }
    if (S.gallery && S.gallery.length) {
      S.galleryAt = 0;
      renderGallery();
      galleryNote('离线 · 显示已加载的作品列表');
      return true;
    }
    return false;
  }
  function useAllGalleryFallback() {
    var items = loadListCache(GAL_ALL_CACHE_KEY);
    if (items) {
      S.galleryAll = items.slice(0, GALLERY_ALL_LIMIT);
      S.galleryAllAt = 0;
      updatePanelCounts();
      if (S.panelOpen && S.galleryTab === 'all') renderGrid();
      panelNote('离线缓存 · 显示上次的全部作品（' + S.galleryAll.length + ' 条）');
      return true;
    }
    if (S.galleryAll && S.galleryAll.length) {
      S.galleryAllAt = 0;
      if (S.panelOpen && S.galleryTab === 'all') renderGrid();
      panelNote('离线 · 显示已加载的全部作品');
      return true;
    }
    return false;
  }

  function doneHtml() {
    var c = S.current || {};
    var id = String(c.id || '');
    var isVideo = isVideoItem(c);
    var params = [];
    if (c.width && c.height) params.push(c.width + '×' + c.height);
    if (isVideo) {
      if (c.duration) params.push('约 ' + c.duration + ' 秒');
      if (c.engine === 'h3') params.push('H3 · 带声音');
    } else {
      if (c.steps != null && c.steps !== '') params.push(c.steps + ' 步');
      if (c.engine === 'qwen21') params.push('4步 Lightning'); else if (c.cfg != null && c.cfg !== '') params.push('CFG ' + c.cfg);
    }
    if (c.seed != null && c.seed !== '') params.push('种子 ' + c.seed);
    var h = '<div class="im-result">';
    if (isVideo) {
      var vsrc = '/api/pc/job/image?id=' + encodeURIComponent(id) + '&fmt=mp4';
      var poster = '/api/pc/job/image?id=' + encodeURIComponent(id) + '&w=640';
      h += '<div class="im-video-wrap"><video class="im-video" id="imVideo" controls playsinline preload="metadata" data-wbposter="' + esc(poster) + '" src="' + esc(vsrc) + '"></video></div>';
    } else {
      var src = '/api/pc/job/image?id=' + encodeURIComponent(id) + '&fmt=webp';
      var fallback = '/api/pc/job/image?id=' + encodeURIComponent(id);
      h += '<button type="button" class="im-bigbtn" id="imBigBtn" aria-label="查看原图">'
        + '<img class="im-big" id="imBig" data-wbsrc="' + esc(src) + '" alt="生成结果" data-fallback="' + esc(fallback) + '">'
        + '<span class="im-bigbtn__tip">' + icon('image') + '<span>点开看原图</span></span>'
        + '</button>';
    }
    h += '<div class="im-result__bar"><div class="im-result__meta">';
    if (c.prompt) h += '<p class="im-result__prompt">' + esc(c.prompt) + '</p>';
    if (c.negative) h += '<p class="im-result__neg"><span class="im-result__k">负面</span>' + esc(c.negative) + '</p>';
    if (params.length) h += '<p class="im-result__params">' + esc(params.join(' · ')) + '</p>';
    h += '</div></div>';
    if (isVideo) {
      h += '<div class="im-result__acts">'
        + '<button type="button" class="im-btn" id="imRepro">' + icon('refresh') + '<span>用同样参数再来一条</span></button>'
        + '<button type="button" class="im-btn im-btn--primary" id="imAgain">' + icon('sparkles') + '<span>再生成一条</span></button>'
        + '</div>';
      h += '<p class="im-result__note">视频为 MP4（H.264 + 音频）。点播放器即可播放；如需保存，长按视频或使用系统录屏/下载。</p>';
    } else {
      var on = isFav(id);
      h += '<div class="im-result__acts">'
        + '<button type="button" class="im-btn im-btn--primary" id="imSave">' + icon('download') + '<span id="imSaveLabel">保存到手机</span></button>'
        + '<button type="button" class="im-btn im-fav' + (on ? ' is-on' : '') + '" id="imFav" aria-pressed="' + (on ? 'true' : 'false') + '">' + starIcon() + '<span id="imFavLabel">' + (on ? '已收藏' : '收藏') + '</span></button>'
        + '<button type="button" class="im-btn" id="imRepro">' + icon('refresh') + '<span>复现</span></button>'
        + '<button type="button" class="im-btn" id="imAgain">' + icon('sparkles') + '<span>再生成一张</span></button>'
        + '</div>';
    }
    if (S.batchNote) h += '<p class="im-result__note">' + esc(S.batchNote) + '</p>';
    h += '</div>';
    return h;
  }

  function renderStage() {
    if (!ensureInit()) return;
    var kind = stageKind();
    if (kind === 'busy') {
      els.stage.innerHTML = busyHtml();
      updateBusyProgress();
    } else if (kind === 'error') {
      els.stage.innerHTML = errorHtml();
    } else if (kind === 'done') {
      els.stage.innerHTML = doneHtml();
      bindBig();
      hydrateEls(els.stage);            /* task-10：cache-first（IDB 命中→objectURL，离线可看） */
    } else {
      els.stage.innerHTML = emptyHtml();
    }
    updateSaveBtn();
    updateGo();
    renderGallery();
  }

  function bindBig() {
    var img = byId('imBig');
    if (!img) return;
    img.addEventListener('error', function () {
      var fb = img.getAttribute('data-fallback');
      if (fb && img.getAttribute('data-fb') !== '1') {
        img.setAttribute('data-fb', '1');
        applyCachedSrc(img, fb);
      } else {
        var btn = byId('imBigBtn');
        if (btn && btn.classList) btn.classList.add('is-broken');
      }
    });
  }

  function onStageClick(e) {
    var node = e.target;
    while (node && node !== els.stage) {
      if (node.id === 'imSave') { saveToPhone(S.current && S.current.id); return; }
      if (node.id === 'imFav') { toggleFavCurrent(); return; }
      if (node.id === 'imRepro') { reproCurrent(); return; }
      if (node.id === 'imAgain' || node.id === 'imRetry') { startGenerate(); return; }
      if (node.id === 'imBigBtn') { openLightbox(S.current && S.current.id); return; }
      node = node.parentNode;
    }
  }

  function modePct(m) {
    if (!m || typeof m.progress !== 'number' || !isFinite(m.progress) || m.progress <= 0) return null;
    return Math.round(clampNum(m.progress, 0, 100));
  }

  function busyInfo() {
    var phase = S.phase;
    if (phase === 'connect') {
      return { title: '正在连接电脑…', pct: null, sub: '握手成功后会自动切到图像引擎。' };
    }
    if (phase === 'chatwait') {
      return { title: '当前对话还在回答，结束后自动切换到图像引擎…', pct: null, sub: '不会打断这次回答，对话结束后自动开始。' };
    }
    if (phase === 'mode') {
      var mp = modePct(S.modeInfo);
      var sub = '切换完成后会自动开始生成，请稍候。';
      if (S.modeInfo && typeof S.modeInfo.elapsed_sec === 'number' && S.modeInfo.elapsed_sec > 0) {
        sub = '切换完成后会自动开始生成 · 已用时 ' + Math.round(S.modeInfo.elapsed_sec) + ' 秒';
      }
      return { title: '正在把电脑切到图像引擎（约 50–80 秒）…', pct: mp, sub: sub };
    }
    if (phase === 'submit') {
      return { title: '正在提交生成任务…', pct: null, sub: '已连上图像引擎，马上开始出图。' };
    }
    /* poll：批量任务 */
    var total = S.batch.length;
    var running = null;
    var runningIdx = -1;
    var queued = null;
    var queuedIdx = -1;
    var doneN = 0;
    for (var i = 0; i < total; i++) {
      var s = S.batch[i];
      if (s.state === 'running' && runningIdx < 0) { running = s; runningIdx = i; }
      if (s.state === 'queued' && queuedIdx < 0) { queued = s; queuedIdx = i; }
      if (s.state === 'done') doneN++;
    }
    if (running) {
      var rp = (typeof running.progress === 'number' && isFinite(running.progress) && running.progress > 0) ? Math.round(clampNum(running.progress, 0, 100)) : null;
      var rsub = '生成完成后会自动显示在这里，请保持页面在前台。';
      var msg = running.job && running.job.message;
      if (msg && hasCjk(msg) && !/^生成中/.test(String(msg))) rsub = String(msg);
      else if (total > 1 && doneN > 0) rsub = '本批已完成 ' + doneN + '/' + total + ' 张，其余按顺序生成。';
      return {
        title: (total > 1 ? ('第 ' + (runningIdx + 1) + '/' + total + ' 张 · ') : '') + '正在生成画面…',
        pct: rp,
        sub: rsub
      };
    }
    if (queued) {
      return {
        title: (total > 1 ? ('第 ' + (queuedIdx + 1) + '/' + total + ' 张 · ') : '') + '已提交，排队等待…',
        pct: null,
        sub: total > 1 ? ('本批共 ' + total + ' 张，按顺序生成。') : '马上开始生成，请稍候。'
      };
    }
    return { title: '已提交，排队等待…', pct: null, sub: '马上开始生成，请稍候。' };
  }

  /* 只改进度区文字/条形，不重绘整个 stage（避免闪动） */
  function updateBusyProgress() {
    if (!S.busy || !els || !els.stage) return;
    var textEl = byId('imStageText');
    if (!textEl) return;
    var info = busyInfo();
    textEl.textContent = info.title;
    var pctEl = byId('imStagePct');
    if (pctEl) {
      if (info.pct == null) { pctEl.hidden = true; pctEl.textContent = ''; }
      else { pctEl.hidden = false; pctEl.textContent = info.pct + '%'; }
    }
    var subEl = byId('imStageSub');
    if (subEl) subEl.textContent = info.sub || '';
    var bar = byId('imBar');
    var fill = byId('imBarFill');
    if (bar) {
      if (info.pct == null) {
        bar.className = 'im-bar is-indet';
        bar.removeAttribute('aria-valuenow');
        if (fill) fill.style.width = '';
      } else {
        bar.className = 'im-bar';
        bar.setAttribute('aria-valuenow', String(info.pct));
        if (fill) fill.style.width = info.pct + '%';
      }
    }
  }

  function renderGo() {
    if (!ensureInit()) return;
    var connected = isConnected();
    var busy = !!S.busy;
    els.go.disabled = !connected || busy;
    els.go.setAttribute('aria-busy', busy ? 'true' : 'false');
    if (busy) els.go.classList.add('is-busy'); else els.go.classList.remove('is-busy');
    els.go.title = !connected ? '先与电脑握手' : (busy ? '正在生成，请稍候' : '');
    if (els.goLabel) els.goLabel.textContent = busy ? '生成中…' : engMeta(S.engine).go;
    if (els.assist) els.assist.disabled = !!(busy || S.assisting);
    var pick = byId('imRefPick');
    if (pick) pick.disabled = !!(busy || S.refBusy || S.refs.length >= refLimit());
  }
  function updateGo() { renderGo(); }

  function renderHint() {
    if (!ensureInit()) return;
    /* 顶栏已有握手胶囊 / 引擎小字，这里只显示：校验错误、文本引擎提醒 */
    var text = '';
    var tone = 'info';
    if (S.formErr) {
      text = S.formErr;
      tone = 'err';
    } else if (!S.busy && connState() === 'ok' && S.hint) {
      text = S.hint;
      tone = 'info';
    }
    if (!text) {
      els.hint.hidden = true;
      els.hint.textContent = '';
      els.hint.className = 'im-hint';
      return;
    }
    els.hint.hidden = false;
    els.hint.textContent = text;
    els.hint.className = 'im-hint im-hint--' + tone;
  }

  function updateSaveBtn() {
    if (!els) return;
    var ids = ['imSave', 'imDSave'];
    for (var i = 0; i < ids.length; i++) {
      var btn = byId(ids[i]);
      if (!btn) continue;
      btn.disabled = !!S.saving;
      var label = byId(ids[i] + 'Label');
      if (label) label.textContent = S.saving ? '保存中…' : '保存到手机';
    }
  }

  /* ---------------- 收藏 ---------------- */
  function isFav(id) { return !!(id && S.favSet[String(id)]); }

  function updateFavBtn(btn, labelEl, on) {
    if (!btn) return;
    if (on) btn.classList.add('is-on'); else btn.classList.remove('is-on');
    btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    if (labelEl) labelEl.textContent = on ? '已收藏' : '收藏';
  }

  function updateDetailFav() {
    if (!S.detail) return;
    var btn = byId('imDFav');
    if (!btn) return;
    var on = isFav(S.detail.id);
    updateFavBtn(btn, byId('imDFavLabel'), on);
    var cell = byId('imDBigBtn');
    if (cell) { /* 仅为避免空引用；无状态 */ }
  }

  function updateGridStars() {
    if (!els || !els.grid) return;
    var stars = els.grid.querySelectorAll('[data-fav-id]');
    for (var i = 0; i < stars.length; i++) {
      var id = stars[i].getAttribute('data-fav-id');
      var on = isFav(id);
      if (on) stars[i].classList.add('is-on'); else stars[i].classList.remove('is-on');
      stars[i].setAttribute('aria-pressed', on ? 'true' : 'false');
      stars[i].setAttribute('aria-label', on ? '取消收藏' : '收藏');
    }
  }

  function updatePanelCounts() {
    if (!els || !els.gCountAll) return;
    var allN = (S.galleryAll || []).length;
    var favN = (S.goldenList || []).length;
    els.gCountAll.textContent = String(allN);
    els.gCountFav.textContent = String(favN);
  }

  function syncFavUI() {
    if (!els) return;
    if (S.current) updateFavBtn(byId('imFav'), byId('imFavLabel'), isFav(S.current.id));
    updateDetailFav();
    updateGridStars();
    updatePanelCounts();
  }

  function toggleFavorite(id, on) {
    if (!id || S.favBusy) return;
    id = String(id);
    on = !!on;
    S.favBusy = true;
    C.post('/api/pc/job/like', { id: id, on: on }, { timeout: 30000 }).then(function (r) {
      S.favBusy = false;
      if (r && r.ok === false) throw new Error(errTextFrom(r, '收藏失败'));
      var next = (r && typeof r.on === 'boolean') ? r.on : on;
      if (next) S.favSet[id] = true; else delete S.favSet[id];
      syncFavUI();
      toast(next ? '已收藏' : '已取消收藏', 'ok');
      refreshFavorites(true);
    }, function (e) {
      S.favBusy = false;
      toast('收藏失败：' + errTextFrom(e, '请稍后再试'), 'error');
    }).catch(function (e) {
      S.favBusy = false;
      toast('收藏失败：' + errTextFrom(e, '请稍后再试'), 'error');
    });
  }

  function toggleFavCurrent() {
    if (!S.current) return;
    toggleFavorite(S.current.id, !isFav(S.current.id));
  }

  /* ---------------- 批量任务清单 #imBatch ---------------- */
  function batchVisible() {
    return S.batch.length > 0 && (S.busy || S.batch.length > 1);
  }

  function makeCurrent(slot) {
    var p = (slot && slot.params) || {};
    var j = (slot && slot.job) || {};
    return {
      id: slot.id,
      prompt: j.prompt || p.prompt || '',
      negative: j.negative || p.negative || '',
      width: j.width || p.width || null,
      height: j.height || p.height || null,
      steps: j.steps != null ? j.steps : p.steps,
      cfg: j.cfg != null ? j.cfg : p.cfg,
      seed: j.seed != null ? j.seed : (slot.seed != null ? slot.seed : p.seed),
      model: j.model || p.model || '',
      engine: j.engine || p.engine || 'moss',
      kind: j.kind || ((j.engine || p.engine) === 'h3' ? 'video' : 'image'),
      video_url: j.video_url || '',
      has_video: !!j.has_video,
      duration: j.duration != null ? j.duration : (p.duration || null),
      h3Mode: (j.h3_mode === 'i2v' || j.h3_mode === 't2v' || j.h3_mode === 'r2v') ? j.h3_mode : (p.h3Mode || ''),
      ref_count: j.ref_count || p.ref_count || 0,
      loras: j.loras || p.loras || []
    };
  }

  function initBatchUI() {
    if (!els || !els.batchList) return;
    var h = '';
    for (var i = 0; i < S.batch.length; i++) {
      var slot = S.batch[i];
      h += '<div class="im-batch__row" data-bid="' + esc(slot.id) + '">'
        + '<button type="button" class="im-batch__thumb" data-batch-id="' + esc(slot.id) + '" aria-label="查看第 ' + (i + 1) + ' 张"><span class="im-batch__ph">' + (i + 1) + '</span></button>'
        + '<div class="im-batch__main"><span class="im-batch__state"></span><span class="im-batch__sub"></span></div>'
        + '</div>';
    }
    els.batchList.innerHTML = h;
    updateBatchUI();
  }

  function updateBatchUI() {
    if (!ensureInit()) return;
    var show = batchVisible();
    els.batch.hidden = !show;
    if (!show) {
      /* 隐藏时清掉行（避免 n=1 完成后隐藏的缩略图仍留在 #imageRoot 里被误选中） */
      if (els.batchList) els.batchList.innerHTML = '';
      if (els.batchCount) els.batchCount.textContent = '';
      return;
    }
    var rows = els.batchList.querySelectorAll('.im-batch__row');
    var doneN = 0;
    var errN = 0;
    for (var i = 0; i < S.batch.length; i++) {
      var slot = S.batch[i];
      var state = slot.state || 'queued';
      if (state === 'done') doneN++;
      else if (state === 'error') errN++;
      var row = rows[i];
      if (!row) continue;
      var selected = !!(S.current && S.current.id === slot.id && state === 'done');
      row.className = 'im-batch__row is-' + state + (selected ? ' is-on' : '');
      var titleEl = row.querySelector('.im-batch__state');
      var subEl = row.querySelector('.im-batch__sub');
      var thumb = row.querySelector('.im-batch__thumb');
      var stateText;
      if (state === 'done') stateText = '已完成';
      else if (state === 'error') stateText = '失败';
      else if (state === 'running') stateText = '生成中 ' + Math.round(clampNum(slot.progress || 0, 0, 100)) + '%';
      else stateText = (slot.position != null && slot.position !== '') ? ('排队第 ' + slot.position + ' 位') : '排队中';
      if (titleEl) titleEl.textContent = '第 ' + (i + 1) + ' 张 · ' + stateText;
      if (subEl) subEl.textContent = state === 'error' ? (slot.error || '生成失败') : snippet((slot.params && slot.params.prompt) || (slot.job && slot.job.prompt) || '', 30);
      if (thumb) {
        if (state === 'done') {
          if (!thumb.querySelector('img')) {
            thumb.innerHTML = '<img data-wbsrc="' + esc('/api/pc/job/image?id=' + encodeURIComponent(slot.id) + '&fmt=webp&w=160') + '" alt="" loading="lazy" decoding="async">';
            hydrateEls(thumb);
          }
        } else if (state === 'error') {
          thumb.innerHTML = '<span class="im-batch__ph">' + icon('alert') + '</span>';
        } else if (state === 'running') {
          thumb.innerHTML = '<span class="im-batch__ph">' + Math.round(clampNum(slot.progress || 0, 0, 100)) + '%</span>';
        } else {
          thumb.innerHTML = '<span class="im-batch__ph">' + (i + 1) + '</span>';
        }
      }
    }
    if (els.batchCount) {
      els.batchCount.textContent = S.busy
        ? ('已完成 ' + doneN + '/' + S.batch.length)
        : (errN ? ('完成 ' + doneN + ' · 失败 ' + errN) : '全部完成');
    }
  }

  function selectResult(id) {
    if (S.busy) return;
    id = String(id == null ? '' : id);
    for (var i = 0; i < S.batch.length; i++) {
      var slot = S.batch[i];
      if (slot.id === id && slot.state === 'done') {
        S.current = makeCurrent(slot);
        S.error = '';
        renderStage();
        updateBatchUI();
        scrollToStage(false);
        return;
      }
    }
  }

  /* ---------------- 生成流程 ---------------- */
  function clearWaitTimers() {
    if (modeTimer) { clearTimeout(modeTimer); modeTimer = null; }
    if (jobTimer) { clearTimeout(jobTimer); jobTimer = null; }
    if (chatTimer) { clearTimeout(chatTimer); chatTimer = null; }
  }
  function stopModeWait() {
    if (modeTimer) { clearTimeout(modeTimer); modeTimer = null; }
    modeTick = null;
    modeFetching = false;
  }
  function stopJobWait() {
    if (jobTimer) { clearTimeout(jobTimer); jobTimer = null; }
    jobTick = null;
    jobFetching = false;
  }
  function stopChatWait() {
    if (chatTimer) { clearTimeout(chatTimer); chatTimer = null; }
    chatTick = null;
  }

  /* 保活：生成开始 on:true，结束/失败 on:false（配对；失败静默） */
  function keepalive(on) {
    try {
      on = !!on;
      if (on === !!S.keepAliveOn) return;   /* 已持有/已释放 → 不重复加减原生保活计数 */
      S.keepAliveOn = on;
      var p = C.post('/api/keepalive', { on: on }, { timeout: 8000 });
      if (p && p.catch) p.catch(noop);
    } catch (e) { /* 忽略 */ }
  }

  function startGenerate() {
    if (!ensureInit()) return;
    if (S.busy) return;
    S.formErr = '';
    var prompt = String(els.prompt.value || '').trim();
    if (!prompt) {
      S.formErr = '先写一句提示词，描述你想要的画面';
      renderHint();
      try { els.prompt.focus(); } catch (e) { /* 忽略 */ }
      return;
    }
    var p = readParams();
    if (p.error) {
      S.formErr = p.error;
      renderHint();
      return;
    }
    S.error = '';
    S.current = null;
    S.batchNote = '';
    S.batch = [];
    S.tasksMap = {};
    S.modeInfo = null;
    S.gen = {
      prompt: prompt,
      negative: p.negative,
      width: p.width,
      height: p.height,
      steps: p.steps,
      cfg: p.cfg,
      n: p.n,
      seed: p.seed,
      engine: p.engine || 'moss',
      refs: p.refs || [],
      loras: p.loras || [],
      h3Mode: p.h3Mode || '',
      duration: p.duration || 0
    };
    S.busy = true;
    S.phase = 'connect';
    var token = ++S.token;
    clearWaitTimers();
    stopModeWait();
    stopJobWait();
    stopChatWait();
    if (els.batchList) els.batchList.innerHTML = '';
    updateBatchUI();
    renderStage();
    renderGo();
    renderHint();
    scrollToStage(true);
    announce('开始生成');
    keepalive(true);

    C.ensureConnected().then(function () {
      if (token !== S.token) throw ABORT;
      /* 对话正在流式：不取消它，等它自然结束（每 700ms 看一次，≤15 分钟） */
      if (C.state && C.state.busy) {
        S.phase = 'chatwait';
        renderStage();
        return waitChatIdle(token);
      }
      return null;
    }).then(function () {
      if (token !== S.token) throw ABORT;
      S.phase = 'mode';
      stopChatWait();
      renderStage();
      return ensureImageMode(token);
    }).then(function () {
      if (token !== S.token) throw ABORT;
      S.phase = 'submit';
      stopModeWait();
      renderStage();
      return submitJobs(token);
    }).then(function (jobs) {
      if (token !== S.token) throw ABORT;
      S.batch = [];
      var snap = {
        prompt: S.gen.prompt,
        negative: S.gen.negative,
        width: S.gen.width,
        height: S.gen.height,
        steps: S.gen.steps,
        cfg: S.gen.cfg,
        seed: S.gen.seed,
        engine: S.gen.engine,
        refs: S.gen.refs,
        loras: S.gen.loras,
        h3Mode: S.gen.h3Mode,
        duration: S.gen.duration
      };
      for (var i = 0; i < jobs.length; i++) {
        S.batch.push({
          id: jobs[i].id,
          seed: (jobs[i].seed != null ? jobs[i].seed : null),
          state: 'queued',
          progress: 0,
          error: '',
          job: null,
          position: null,
          fails: 0,
          params: snap
        });
      }
      S.phase = 'poll';
      initBatchUI();
      renderStage();
      return pollBatch(token);
    }).then(function () {
      if (token !== S.token) return;
      finishSuccess(token);
    }).catch(function (e) {
      if (token !== S.token || e === ABORT) return;
      failGenerate(token, e, S.batch.length > 0);
    });
  }

  /* 等对话流式结束（只看 WBPC.state.busy，绝不调用取消接口） */
  function waitChatIdle(token) {
    return new Promise(function (resolve, reject) {
      var endAt = Date.now() + CHAT_WAIT_TIMEOUT_MS;
      var finished = false;
      function stop() {
        finished = true;
        if (chatTimer) { clearTimeout(chatTimer); chatTimer = null; }
        if (chatTick === tick) chatTick = null;
      }
      function schedule() {
        if (finished || chatTimer || token !== S.token) return;
        if (!S.visible || S.pageHidden) return;
        chatTimer = setTimeout(function () {
          chatTimer = null;
          if (chatTick === tick) tick();
        }, CHAT_POLL_MS);
      }
      function tick() {
        chatTimer = null;
        if (finished || token !== S.token) return;
        if (!S.visible || S.pageHidden) return;
        if (!(C.state && C.state.busy)) { stop(); resolve(); return; }
        if (Date.now() > endAt) {
          stop();
          reject(new Error('对话迟迟没有结束，已停止等待，请稍后再试'));
          return;
        }
        schedule();
      }
      chatTick = tick;
      tick();
    });
  }

  function modeTarget(m) {
    return (m && m.target) ? String(m.target) : '';
  }
  /* 已就绪：图像引擎、没在切、也没有待切目标（target 为空或是 image） */
  function modeReady(m) {
    if (!m || m.ok === false) return false;
    if (m.mode !== 'image' || m.switching) return false;
    var t = modeTarget(m);
    return !t || t === 'image';
  }

  /* 请求切到图像引擎；返回 Promise<Error|null>（null=已接受或已在切/已是图像） */
  function postModeImage() {
    return C.post('/api/pc/mode', { mode: 'image' }, { timeout: 30000 }).then(function (r) {
      if (r && r.ok === false) return new Error(errTextFrom(r, '切换图像引擎失败'));
      if (r && r.started === false) {
        var switchOn = !!r.switching;
        var target = modeTarget(r);
        var already = r.mode === 'image' && !switchOn;
        if (!already && !(switchOn && target === 'image')) {
          return new Error('切换图像引擎没有开始，请稍后再试');
        }
      }
      return null;
    }, function (e) {
      return new Error(errTextFrom(e, '切换图像引擎失败'));
    });
  }

  function ensureImageMode(token) {
    return C.get('/api/pc/mode', { timeout: 15000 }).then(function (m) {
      if (token !== S.token) throw ABORT;
      if (m && m.ok === false) throw new Error(errTextFrom(m, '读取 PC 引擎状态失败'));
      if (modeReady(m)) {
        S.modeInfo = m || null;
        updateHintFromMode(m);
        C.refreshHandshake();
        return null;
      }
      if (m && m.switching && modeTarget(m) === 'image') {
        S.modeInfo = m;
        return waitForMode(token, null);
      }
      /* 需要切：文本引擎 / 正在切回文本 / 目标不是图像 */
      return postModeImage().then(function (err) {
        if (token !== S.token) throw ABORT;
        return waitForMode(token, err);
      });
    });
  }

  function waitForMode(token, postError) {
    return new Promise(function (resolve, reject) {
      var endAt = Date.now() + MODE_TIMEOUT_MS;
      var failures = 0;
      var postRetries = 0;
      var finished = false;

      function stop() {
        finished = true;
        if (modeTimer) { clearTimeout(modeTimer); modeTimer = null; }
        if (modeTick === tick) modeTick = null;
        modeFetching = false;
      }
      function schedule() {
        if (finished || modeTimer || token !== S.token) return;
        if (!S.visible || S.pageHidden) return;
        modeTimer = setTimeout(function () {
          modeTimer = null;
          if (modeTick === tick) tick();
        }, MODE_POLL_MS);
      }
      function retryPost() {
        postError = null;
        return postModeImage();
      }
      function timeoutErr() {
        return new Error('切换图像引擎超时了（超过 6 分钟），请稍后再试');
      }
      function tick() {
        modeTimer = null;
        if (finished || token !== S.token) return;
        if (!S.visible || S.pageHidden) return; /* 隐藏/退后台时暂停；onShow/回前台再继续 */
        modeFetching = true;
        C.get('/api/pc/mode', { timeout: 15000 }).then(function (m) {
          modeFetching = false;
          if (finished || token !== S.token) return;
          if (m && m.ok === false) {
            failures++;
            if (postError) { stop(); reject(new Error(errTextFrom(postError, '切换图像引擎失败'))); return; }
            if (failures >= 3) { stop(); reject(new Error(errTextFrom(m, '读取 PC 引擎状态失败'))); return; }
            if (Date.now() > endAt) { stop(); reject(timeoutErr()); return; }
            schedule();
            return;
          }
          failures = 0;
          S.modeInfo = m || null;
          updateBusyProgress();
          if (modeReady(m)) {
            stop();
            updateHintFromMode(m);
            C.refreshHandshake();
            resolve(m);
            return;
          }
          if (m && m.error && !m.switching) {
            stop();
            reject(new Error(errTextFrom({ error: m.error }, '切换图像引擎失败')));
            return;
          }
          if (postError && !(m && m.switching)) {
            /* 第一次 POST 没成功、PC 也没在切：再试最多 2 次（例如上一次切回文本刚结束） */
            if (postRetries < 2) {
              postRetries++;
              retryPost().then(function (err) {
                if (finished || token !== S.token) return;
                postError = err;
                if (Date.now() > endAt) { stop(); reject(timeoutErr()); return; }
                schedule();
              });
              return;
            }
            stop();
            reject(new Error(errTextFrom(postError, '切换图像引擎失败')));
            return;
          }
          if (Date.now() > endAt) { stop(); reject(timeoutErr()); return; }
          schedule();
        }, function (e) {
          modeFetching = false;
          if (finished || token !== S.token) return;
          failures++;
          if (postError && failures >= 2) { stop(); reject(new Error(errTextFrom(postError, '切换图像引擎失败'))); return; }
          if (Date.now() > endAt) { stop(); reject(timeoutErr()); return; }
          schedule();
        });
      }
      modeTick = tick;
      tick();
    });
  }

  function submitJobs(token) {
    var g = S.gen || {};
    var body = {
      prompt: g.prompt,
      width: g.width,
      height: g.height,
      steps: g.steps,
      cfg: g.cfg,
      n: g.n,
      engine: g.engine || 'moss'
    };
    if (g.refs && g.refs.length) body.refs = g.refs;
    /* MOSS 默认（仅 Malfoid 0.6）不传 loras：让后端走旧默认规则（含 M4lfoid 触发词）。
       用户取消/调强度/加其它 LoRA 时才显式传列表。 */
    if (g.loras && !(body.engine === 'moss' && isDefaultMossLoras(g.loras))) body.loras = g.loras;
    if (g.h3Mode) { body.h3_mode = g.h3Mode; body.duration = g.duration || 4; }
    if (g.negative) body.negative = g.negative;
    if (g.seed != null) body.seed = g.seed;
    /* UI-08：提交可取消 —— AbortController 存 S.submitCtl；被取消（_byStop）静默结束，不弹错 */
    var submitCtl = null;
    try { if (typeof AbortController !== 'undefined') submitCtl = new AbortController(); } catch (eC) { submitCtl = null; }
    S.submitCtl = submitCtl || null;
    return C.post('/api/pc/image', body, { timeout: 900000, signal: submitCtl ? submitCtl.signal : undefined }).then(function (r) {
      if (S.submitCtl === submitCtl) S.submitCtl = null;
      if (token !== S.token) throw ABORT;
      if (r && r.ok === false) throw new Error(errTextFrom(r, 'PC 拒绝了这次生成'));
      var jobs = extractJobs(r);
      if (!jobs.length) throw new Error('提交后没有拿到任务编号，请稍后再试');
      return jobs;
    }, function (e) {
      if (S.submitCtl === submitCtl) S.submitCtl = null;
      if (submitCtl && submitCtl._byStop) throw ABORT;
      if (token !== S.token) throw ABORT;
      throw new Error(errTextFrom(e, '提交生成任务失败，请稍后再试'));
    });
  }
  function abortSubmit() {
    var c = S.submitCtl;
    if (!c) return;
    S.submitCtl = null;
    try { c._byStop = true; c.abort(); } catch (e) { /* 忽略 */ }
  }

  function pollBatch(token) {
    return new Promise(function (resolve, reject) {
      var endAt = Date.now() + JOB_TIMEOUT_MS;
      var finished = false;

      function stop() {
        finished = true;
        if (jobTimer) { clearTimeout(jobTimer); jobTimer = null; }
        if (jobTick === tick) jobTick = null;
        jobFetching = false;
      }
      function pendingSlots() {
        var a = [];
        for (var i = 0; i < S.batch.length; i++) {
          if (S.batch[i].state !== 'done' && S.batch[i].state !== 'error') a.push(S.batch[i]);
        }
        return a;
      }
      function schedule() {
        if (finished || jobTimer || token !== S.token) return;
        if (!S.visible || S.pageHidden) return;
        jobTimer = setTimeout(function () {
          jobTimer = null;
          if (jobTick === tick) tick();
        }, JOB_POLL_MS);
      }
      function timeoutErr() {
        return new Error('生成超时了（超过 30 分钟），请稍后再试');
      }
      function applyJob(slot, r) {
        if (r && r.ok === false) {
          slot.fails = (slot.fails || 0) + 1;
          if (slot.fails >= JOB_MAX_FAILS) {
            slot.state = 'error';
            slot.error = errTextFrom(r, '查询生成进度失败');
          }
          return;
        }
        var j = (r && r.job) || {};
        var st = String(j.state || slot.state || 'queued');
        slot.fails = 0;
        slot.job = j;
        slot.error = j.error ? String(j.error) : '';
        slot.progress = st === 'done' ? 100 : clampNum(j.progress, 0, 100);
        if (st === 'done') {
          slot.state = 'done';
          return;
        }
        if (st === 'error' || st === 'failed' || st === 'cancelled' || st === 'canceled') {
          slot.state = 'error';
          slot.error = errTextFrom({ error: j.error }, 'PC 生成失败');
          return;
        }
        slot.state = (st === 'running') ? 'running' : 'queued';
      }
      function applyJobsFail(slot, e) {
        slot.fails = (slot.fails || 0) + 1;
        if (slot.fails >= JOB_MAX_FAILS) {
          slot.state = 'error';
          slot.error = errTextFrom(e, '查询生成进度失败，请稍后再试');
        }
      }
      function applyTasks(r) {
        if (!r || r.ok === false) { S.tasksMap = {}; return; }
        var items = (r && (r.items || r.tasks || r.list)) || [];
        var map = {};
        for (var i = 0; i < items.length; i++) {
          var it = items[i] || {};
          var jid = (it.job_id != null) ? String(it.job_id) : ((it.jobId != null) ? String(it.jobId) : '');
          if (!jid) continue;
          if (it.position != null && it.position !== '') map[jid] = it.position;
        }
        S.tasksMap = map;
      }
      function tick() {
        jobTimer = null;
        if (finished || token !== S.token) return;
        if (!S.visible || S.pageHidden) return;
        var pend = pendingSlots();
        if (!pend.length) { stop(); resolve(); return; }
        jobFetching = true;
        var jobsP = [];
        for (var i = 0; i < pend.length; i++) {
          (function (slot) {
            jobsP.push(C.get('/api/pc/job?id=' + encodeURIComponent(slot.id), { timeout: 20000 }).then(function (r) {
              if (finished || token !== S.token) return;
              applyJob(slot, r);
            }, function (e) {
              if (finished || token !== S.token) return;
              applyJobsFail(slot, e);
            }));
          })(pend[i]);
        }
        var tasksP = C.get('/api/pc/tasks?limit=50', { timeout: 15000 }).then(function (r) {
          if (finished || token !== S.token) return;
          applyTasks(r);
        }, function () {
          if (finished || token !== S.token) return;
          S.tasksMap = {};
        });
        Promise.all(jobsP.concat([tasksP])).then(function () {
          jobFetching = false;
          if (finished || token !== S.token) return;
          var pending = pendingSlots();
          if (!pending.length) { stop(); resolve(); return; }
          if (Date.now() > endAt) { stop(); reject(timeoutErr()); return; }
          for (var k = 0; k < S.batch.length; k++) {
            var s = S.batch[k];
            if (s.state === 'queued') {
              var pos = S.tasksMap[s.id];
              s.position = (pos != null && pos !== '') ? pos : null;
            } else {
              s.position = null;
            }
          }
          updateBatchUI();
          updateBusyProgress();
          schedule();
        });
      }
      jobTick = tick;
      tick();
    });
  }

  function finishSuccess(token) {
    abortSubmit();
    keepalive(false);
    S.busy = false;
    S.phase = '';
    S.error = '';
    var doneSlots = [];
    var errSlots = [];
    for (var i = 0; i < S.batch.length; i++) {
      if (S.batch[i].state === 'done') doneSlots.push(S.batch[i]);
      else if (S.batch[i].state === 'error') errSlots.push(S.batch[i]);
    }
    if (!doneSlots.length) {
      var msg = (errSlots.length && errSlots[0].error) || '这次没有生成出图片，请再试一次';
      failGenerate(token, new Error(msg), S.batch.length > 0);
      return;
    }
    var lastDone = doneSlots[doneSlots.length - 1];
    S.current = makeCurrent(lastDone);
    S.batchNote = errSlots.length ? ('本批 ' + S.batch.length + ' 张中 ' + errSlots.length + ' 张失败') : '';
    S.gen = null;
    S.modeInfo = null;
    S.token++;
    clearWaitTimers();
    stopModeWait();
    stopJobWait();
    stopChatWait();
    S.hint = '';
    renderStage();
    updateBatchUI();
    renderGo();
    renderHint();
    announce('生成完成');
    refreshGallery(true);
    refreshFavorites(true);
  }

  function failGenerate(token, e, keepBatch) {
    abortSubmit();
    var msg = errTextFrom(e, '生成失败，请稍后再试');
    S.token++;
    clearWaitTimers();
    stopModeWait();
    stopJobWait();
    stopChatWait();
    keepalive(false);
    S.busy = false;
    S.phase = '';
    S.gen = null;
    S.modeInfo = null;
    S.current = null;
    S.error = msg;
    if (!keepBatch) {
      S.batch = [];
      S.batchNote = '';
      if (els && els.batchList) els.batchList.innerHTML = '';
    } else {
      S.batchNote = '';
    }
    renderStage();
    updateBatchUI();
    renderGo();
    renderHint();
    announce('生成失败：' + msg);
  }

  function resumeWaiting() {
    if (!S.visible || !S.busy || S.pageHidden) return;
    if (S.phase === 'chatwait' && chatTick && !chatTimer) chatTick();
    if (S.phase === 'mode' && modeTick && !modeFetching && !modeTimer) modeTick();
    if (S.phase === 'poll' && jobTick && !jobFetching && !jobTimer) jobTick();
  }

  /* ---------------- 模式提示 ---------------- */
  function updateHintFromMode(m) {
    if (!m || m.ok === false) return;
    /* 只在「当前是文本引擎」时提醒一次；切图/图像引擎等状态已在顶栏/进度区，不重复 */
    S.hint = (!m.switching && m.mode === 'text')
      ? 'PC 当前是文本引擎，生成时会自动切换（约 50–80 秒）'
      : '';
    renderHint();
  }

  function queryModeHint() {
    if (!isConnected() || S.busy || !S.visible) { renderHint(); return; }
    var token = ++S.hintToken;
    C.get('/api/pc/mode', { timeout: 15000 }).then(function (m) {
      if (token !== S.hintToken || !S.visible || S.busy) return;
      if (!m || m.ok === false) return;
      updateHintFromMode(m);
    }, noop);
  }

  /* ---------------- 图库 / 收藏 数据 ---------------- */
  function fetchList(path, timeout) {
    return C.get(path, { timeout: timeout || 20000 }).then(function (r) {
      if (r && r.ok === false) throw new Error(errTextFrom(r, '读取作品失败'));
      return normItems(r);
    });
  }
  function fetchGolden() {
    return fetchList('/api/pc/golden?limit=' + GOLDEN_LIMIT).catch(function () {
      return fetchList('/api/pc/favorites?limit=' + GOLDEN_LIMIT);
    });
  }

  /* 最近作品（limit=12） */
  function refreshGallery(force) {
    if (S.galleryLoading) {
      if (force) S.galleryForce = true;
      return;
    }
    if (!isConnected()) { useGalleryFallback(); return; }     /* task-10：离线 → localStorage 列表缓存 */
    if (!force && S.galleryAt && Date.now() - S.galleryAt < GALLERY_STALE_MS) return;
    if (!S.visible && !force) return;
    S.galleryLoading = true;
    S.galleryForce = false;
    fetchList('/api/pc/images?limit=' + GALLERY_LIMIT, 20000).then(function (items) {
      S.galleryLoading = false;
      S.gallery = items.slice(0, GALLERY_LIMIT);
      S.galleryAt = Date.now();
      saveListCache(GAL_CACHE_KEY, S.gallery);
      galleryNote('');
      renderGallery();
      if (S.galleryForce) { S.galleryForce = false; refreshGallery(true); }
    }, function () {
      S.galleryLoading = false;
      useGalleryFallback();                 /* 列表拉取失败 → 回退本地缓存并标「离线缓存」 */
      if (S.galleryForce) { S.galleryForce = false; refreshGallery(true); }
    });
  }

  /* 全部作品（limit=100） */
  function refreshAllGallery(force) {
    if (S.galleryAllLoading) {
      if (force) S.galleryAllForce = true;
      return;
    }
    if (!isConnected()) { useAllGalleryFallback(); return; }   /* task-10：离线 → 全部作品列表缓存 */
    if (!force && S.galleryAllAt && Date.now() - S.galleryAllAt < GALLERY_STALE_MS) return;
    S.galleryAllLoading = true;
    S.galleryAllForce = false;
    fetchList('/api/pc/images?limit=' + GALLERY_ALL_LIMIT, 20000).then(function (items) {
      S.galleryAllLoading = false;
      S.galleryAll = items.slice(0, GALLERY_ALL_LIMIT);
      S.galleryAllAt = Date.now();
      saveListCache(GAL_ALL_CACHE_KEY, S.galleryAll);
      panelNote('');
      updatePanelCounts();
      if (S.panelOpen && S.galleryTab === 'all') renderGrid();
      if (S.galleryAllForce) { S.galleryAllForce = false; refreshAllGallery(true); }
    }, function () {
      S.galleryAllLoading = false;
      useAllGalleryFallback();
      if (S.galleryAllForce) { S.galleryAllForce = false; refreshAllGallery(true); }
    });
  }

  /* 收藏（golden 集合，权威） */
  function refreshFavorites(force) {
    if (S.favLoading) {
      if (force) S.favForce = true;
      return;
    }
    if (!isConnected()) return;
    if (!force && S.favAt && Date.now() - S.favAt < FAV_STALE_MS) return;
    S.favLoading = true;
    S.favForce = false;
    fetchGolden().then(function (items) {
      S.favLoading = false;
      S.goldenList = items.slice(0, GOLDEN_LIMIT);
      S.favAt = Date.now();
      var map = {};
      for (var i = 0; i < S.goldenList.length; i++) map[S.goldenList[i].id] = true;
      S.favSet = map;
      syncFavUI();
      if (S.panelOpen && S.galleryTab === 'fav') renderGrid();
      if (S.favForce) { S.favForce = false; refreshFavorites(true); }
    }, function () {
      S.favLoading = false;
      if (S.favForce) { S.favForce = false; refreshFavorites(true); }
    });
  }

  function renderGallery() {
    if (!els || !els.gallery || !els.strip) return;
    var list = S.gallery || [];
    if (!list.length) {
      els.gallery.hidden = true;
      els.strip.innerHTML = '';
      return;
    }
    els.gallery.hidden = false;
    var h = '';
    for (var i = 0; i < list.length; i++) {
      var it = list[i];
      var on = !!(S.current && S.current.id === it.id);
      var thumb = '/api/pc/job/image?id=' + encodeURIComponent(it.id) + '&fmt=webp&w=320';
      var isVid = isVideoItem(it);
      h += '<button type="button" class="im-thumb' + (on ? ' is-on' : '') + (isVid ? ' is-video' : '') + '" data-id="' + esc(it.id) + '" aria-label="查看这张作品" aria-pressed="' + (on ? 'true' : 'false') + '" title="' + esc(it.prompt || '查看这张作品') + '">'
        + '<img data-wbsrc="' + esc(thumb) + '" alt="" loading="lazy" decoding="async">'
        + (isVid ? '<span class="im-play" aria-hidden="true">▶</span>' : '')
        + '</button>';
    }
    els.strip.innerHTML = h;
    hydrateEls(els.strip);
  }

  /* 点最近作品缩略图：切大图 + 回填提示词 / 负面（与旧行为一致） */
  function openWork(id) {
    if (S.busy) { toast('正在生成，等这张完成再看'); return; }
    var work = findItem(String(id || ''));
    if (!work) return;
    var sameWork = !!(S.current && S.current.id === work.id);
    S.current = {
      id: work.id,
      prompt: work.prompt || '',
      negative: work.negative || '',
      width: work.width || null,
      height: work.height || null,
      steps: work.steps != null ? work.steps : null,
      cfg: work.cfg != null ? work.cfg : null,
      seed: work.seed != null ? work.seed : null,
      model: work.model || '',
      engine: work.engine || 'moss',
      kind: work.kind || 'image',
      video_url: work.video_url || '',
      has_video: !!work.has_video,
      h3Mode: work.h3Mode || '',
      duration: work.duration != null ? work.duration : null,
      ref_count: work.ref_count || 0,
      loras: work.loras || []
    };
    S.error = '';
    S.batch = [];
    S.batchNote = '';
    if (els.batchList) els.batchList.innerHTML = '';
    /* 打开别的历史作品：旧参照图不属于它（历史接口不存 refs 数据），清掉避免误带进下一次生成 */
    if (!sameWork && (work.engine === 'qwen21' || work.engine === 'h3' || work.kind === 'video')) S.refs = [];
    updateBatchUI();
    fillFormFrom(work, false);
    renderStage();
    scrollToStage(false);
  }

  /* ---------------- 图库覆盖面板 ---------------- */
  function openGalleryPanel() {
    if (!ensureInit()) return;
    closeDetail();
    S.panelOpen = true;
    S.galleryTab = 'all';
    if (els.tabAll) { els.tabAll.classList.add('is-on'); els.tabAll.setAttribute('aria-selected', 'true'); }
    if (els.tabFav) { els.tabFav.classList.remove('is-on'); els.tabFav.setAttribute('aria-selected', 'false'); }
    els.panel.hidden = false;
    if (els.gScroll) els.gScroll.scrollTop = 0;
    updatePanelCounts();
    renderGrid();
    refreshAllGallery(true);
    refreshFavorites(true);
  }

  function closeGalleryPanel() {
    if (S.detailOpen) closeDetail();
    S.panelOpen = false;
    if (els && els.panel) els.panel.hidden = true;
  }

  function setGalleryTab(tab) {
    tab = (tab === 'fav') ? 'fav' : 'all';
    if (S.galleryTab === tab) return;
    S.galleryTab = tab;
    if (els.tabAll) {
      if (tab === 'all') els.tabAll.classList.add('is-on'); else els.tabAll.classList.remove('is-on');
      els.tabAll.setAttribute('aria-selected', tab === 'all' ? 'true' : 'false');
    }
    if (els.tabFav) {
      if (tab === 'fav') els.tabFav.classList.add('is-on'); else els.tabFav.classList.remove('is-on');
      els.tabFav.setAttribute('aria-selected', tab === 'fav' ? 'true' : 'false');
    }
    if (els.gScroll) els.gScroll.scrollTop = 0;
    renderGrid();
    if (tab === 'fav') refreshFavorites(false);
    else refreshAllGallery(false);
  }

  function renderGrid() {
    if (!ensureInit()) return;
    updatePanelCounts();
    var list = (S.galleryTab === 'fav') ? (S.goldenList || []) : (S.galleryAll || []);
    if (!list.length) {
      els.grid.innerHTML = '';
      els.gEmpty.hidden = false;
      els.gEmpty.textContent = S.galleryTab === 'fav'
        ? '还没有收藏的作品：点作品右上角的星标，就能在这里找到它。'
        : '还没有作品，去生成第一张吧。';
      return;
    }
    els.gEmpty.hidden = true;
    var h = '';
    for (var i = 0; i < list.length; i++) {
      var it = list[i];
      var on = isFav(it.id);
      var thumb = '/api/pc/job/image?id=' + encodeURIComponent(it.id) + '&fmt=webp&w=320';
      var isVid = isVideoItem(it);
      h += '<div class="im-cell' + (on ? ' is-fav' : '') + '" data-cell-id="' + esc(it.id) + '">'
        + '<button type="button" class="im-cell__open" data-open-id="' + esc(it.id) + '" aria-label="查看作品详情" title="' + esc(snippet(it.prompt, 40) || '查看作品详情') + '">'
        + '<img data-wbsrc="' + esc(thumb) + '" alt="" loading="lazy" decoding="async">'
        + (isVid ? '<span class="im-play" aria-hidden="true">▶</span>' : '')
        + '</button>'
        + (isVid ? '' : '<button type="button" class="im-cell__star' + (on ? ' is-on' : '') + '" data-fav-id="' + esc(it.id) + '" aria-label="' + (on ? '取消收藏' : '收藏') + '" aria-pressed="' + (on ? 'true' : 'false') + '">' + starIcon() + '</button>')
        + '</div>';
    }
    els.grid.innerHTML = h;
    hydrateEls(els.grid);
  }

  function onPanelClick(e) {
    if (e.target === els.panel) { closeGalleryPanel(); return; }
    var node = e.target;
    while (node && node !== els.panel) {
      if (node.id === 'imGClose') { closeGalleryPanel(); return; }
      if (node.id === 'imGTabAll') { setGalleryTab('all'); return; }
      if (node.id === 'imGTabFav') { setGalleryTab('fav'); return; }
      if (node.getAttribute) {
        var fid = node.getAttribute('data-fav-id');
        if (fid) { toggleFavorite(fid, !isFav(fid)); return; }
        var oid = node.getAttribute('data-open-id');
        if (oid) { openDetail(oid); return; }
      }
      node = node.parentNode;
    }
  }

  /* ---------------- 作品详情 ---------------- */
  var detailSharing = {};   /* 作品 id -> true：分享创建请求进行中（防连点；失败恢复） */

  function openDetail(id) {
    var item = findItem(id);
    if (!item) return;
    S.detail = item;
    S.detailOpen = true;
    renderDetail();
    if (els && els.detail) els.detail.hidden = false;
    var sc = byId('imDScroll');
    if (sc) sc.scrollTop = 0;
  }

  function closeDetail() {
    S.detailOpen = false;
    S.detail = null;
    if (els && els.detail) els.detail.hidden = true;
  }

  function renderDetail() {
    if (!els || !els.detail || !S.detail) return;
    var it = S.detail;
    var id = String(it.id);
    var on = isFav(id);
    var params = [];
    if (it.width && it.height) params.push(it.width + '×' + it.height);
    if (it.steps != null && it.steps !== '') params.push(it.steps + ' 步');
    if (it.cfg != null && it.cfg !== '') params.push('CFG ' + it.cfg);
    if (it.seed != null && it.seed !== '') params.push('种子 ' + it.seed);
    if (it.model) params.push(String(it.model));
    var sharing = !!detailSharing[id];
    var isVid = isVideoItem(it);
    var bigBlock = isVid
      ? '<div class="im-video-wrap"><video class="im-video" controls playsinline preload="metadata" data-wbposter="' + esc('/api/pc/job/image?id=' + encodeURIComponent(id) + '&w=640') + '" src="' + esc('/api/pc/job/image?id=' + encodeURIComponent(id) + '&fmt=mp4') + '"></video></div>'
      : '<button type="button" class="im-detail__bigbtn" id="imDBigBtn" aria-label="查看原图">'
        + '<img class="im-detail__big" id="imDBig" data-wbsrc="' + esc('/api/pc/job/image?id=' + encodeURIComponent(id) + '&fmt=webp') + '" alt="作品大图" data-fallback="' + esc('/api/pc/job/image?id=' + encodeURIComponent(id)) + '">'
        + '<span class="im-bigbtn__tip">' + icon('image') + '<span>点开看原图</span></span>'
        + '</button>';
    var actsBlock = isVid
      ? '<div class="im-detail__acts"><button type="button" class="im-btn" id="imDRepro">' + icon('refresh') + '<span>用同样参数再来一条</span></button></div>'
      : '<div class="im-detail__acts">'
        + '<button type="button" class="im-btn im-fav' + (on ? ' is-on' : '') + '" id="imDFav" aria-pressed="' + (on ? 'true' : 'false') + '">' + starIcon() + '<span id="imDFavLabel">' + (on ? '已收藏' : '收藏') + '</span></button>'
        + '<button type="button" class="im-btn" id="imDRepro">' + icon('refresh') + '<span>复现</span></button>'
        + '<button type="button" class="im-btn im-btn--share" id="imDShare" data-share-job="' + esc(id) + '"' + (sharing ? ' disabled aria-busy="true"' : '') + '>' + icon('share') + '<span id="imDShareLabel">' + (sharing ? '分享中…' : '分享') + '</span></button>'
        + '<button type="button" class="im-btn im-btn--primary" id="imDSave">' + icon('download') + '<span id="imDSaveLabel">保存到手机</span></button>'
        + '</div>';
    var h = '<div class="im-detail__sheet">'
      + '<header class="im-detail__head"><h2 class="im-detail__title">作品详情</h2><button type="button" class="im-iconbtn" id="imDClose" aria-label="关闭详情">' + icon('close') + '</button></header>'
      + '<div class="im-detail__scroll" id="imDScroll">'
      + bigBlock
      + '<div class="im-detail__meta">'
      + '<p class="im-detail__prompt">' + (it.prompt ? esc(it.prompt) : '（无提示词）') + '</p>'
      + (it.negative ? '<p class="im-detail__neg"><span class="im-detail__k">负面</span>' + esc(it.negative) + '</p>' : '')
      + (params.length ? '<p class="im-detail__params">' + esc(params.join(' · ')) + '</p>' : '')
      + '</div>'
      + actsBlock
      + '</div></div>';
    els.detail.innerHTML = h;
    hydrateEls(els.detail);
    updateSaveBtn();
  }

  function onDetailClick(e) {
    var node = e.target;
    while (node && node !== els.detail) {
      if (node.id === 'imDClose') { closeDetail(); return; }
      if (node.id === 'imDFav') {
        if (S.detail) toggleFavorite(S.detail.id, !isFav(S.detail.id));
        return;
      }
      if (node.id === 'imDRepro') { reproFromDetail(); return; }
      if (node.id === 'imDShare') { shareFromDetail(); return; }
      if (node.id === 'imDSave') { saveToPhone(S.detail && S.detail.id); return; }
      if (node.id === 'imDBigBtn') { openLightbox(S.detail && S.detail.id); return; }
      node = node.parentNode;
    }
  }

  /* 分享作品：交给 pc-share.js（WBShare.createFromJob）走 /api/pc/share/create。
     成功/失败由 WBShare toast；这里只做按钮忙碌态与失败恢复。 */
  function paintDetailShareBtn(id, busy) {
    var btn = byId('imDShare');
    if (!btn || btn.getAttribute('data-share-job') !== String(id)) return;
    btn.disabled = !!busy;
    if (busy) btn.setAttribute('aria-busy', 'true'); else btn.removeAttribute('aria-busy');
    var label = byId('imDShareLabel');
    if (label) label.textContent = busy ? '分享中…' : '分享';
  }
  function shareFromDetail() {
    if (!S.detail) return;
    var id = String(S.detail.id == null ? '' : S.detail.id);
    if (!id || detailSharing[id]) return;
    if (!global.WBShare || typeof global.WBShare.createFromJob !== 'function') {
      toast('分享功能不可用：需要新版 App', 'err');
      return;
    }
    detailSharing[id] = true;
    paintDetailShareBtn(id, true);
    var p = null;
    try { p = global.WBShare.createFromJob(id); } catch (e) { p = null; }
    Promise.resolve(p).then(function (res) {
      delete detailSharing[id];
      paintDetailShareBtn(id, false);
      if (!res) toast('分享失败：未知错误', 'err');
      /* res.ok === false：WBShare 已经 toast 过错误；res.ok === true：WBShare 已 toast「已创建分享链接」 */
    }, function (e) {
      delete detailSharing[id];
      paintDetailShareBtn(id, false);
      toast('分享失败：' + ((e && e.message) || '未知错误'), 'err');
    });
  }

  /* ---------------- 复现 ---------------- */
  /* 视频复现需要参照图时：历史记录不保存 dataURL，当前表单里没有就提示重新上传。
     返回空串 = 可复现；否则返回要 toast 的文案。 */
  function reproBlockedByRefs(item, clearRefs) {
    if (!isVideoItem(item)) return '';
    var mode = (item.h3Mode === 'i2v' || item.h3Mode === 't2v' || item.h3Mode === 'r2v') ? item.h3Mode : S.h3Mode;
    if (mode === 't2v') return '';
    if (!clearRefs && S.refs.length > 0) return '';
    return mode === 'r2v' ? '视频复现请重新上传 1 张参照图后再生成' : '视频复现请重新上传 1 张首帧图后再生成';
  }
  function reproItem(item) {
    if (!item || !item.id) return;
    if (S.busy) { toast('这一批还在生成，等它完成再复现'); return; }
    var msg = reproBlockedByRefs(item, false);
    if (msg) { toast(msg, 'info'); return; }
    fillFormFrom(item, true);
    startGenerate();
  }
  function reproCurrent() {
    if (S.current) reproItem(S.current);
  }
  function reproFromDetail() {
    if (!S.detail) return;
    if (S.busy) { toast('这一批还在生成，等它完成再复现'); return; }
    var d = S.detail;
    var same = !!(S.current && S.current.id === d.id);
    var msg = reproBlockedByRefs(d, !same);
    if (msg) { toast(msg, 'info'); return; }
    /* 历史作品详情没有参照图原图；只有「当前结果就是它」时才沿用表单里还留着的 refs */
    if (!same) S.refs = [];
    fillFormFrom(d, true);
    closeDetail();
    closeGalleryPanel();
    startGenerate();
  }

  /* ---------------- 按收藏写（提示词助手） ---------------- */
  function assistSetNote(text, tone) {
    if (!els || !els.assistNote) return;
    if (!text) {
      els.assistNote.hidden = true;
      els.assistNote.textContent = '';
      els.assistNote.className = 'im-assist-note';
      return;
    }
    els.assistNote.hidden = false;
    els.assistNote.textContent = text;
    els.assistNote.className = 'im-assist-note' + (tone ? ' im-assist-note--' + tone : '');
  }
  function assistSetBusy(busy) {
    S.assisting = !!busy;
    if (els && els.assist) {
      els.assist.disabled = !!(busy || S.busy);
      if (els.assistLabel) els.assistLabel.textContent = busy ? '正在写…' : '按收藏写';
    }
  }
  function assistFail(code, err) {
    code = String(code || '');
    if (code === 'E_NOSHOT') {
      assistSetNote('收藏库还是空的：先出几张图、点「收藏」，再来这里写。', 'warn');
      return;
    }
    if (code === 'E_LLM_DOWN') {
      assistSetNote('文本模型没起（出图会停掉文本引擎）：先在「对话」页切回文本引擎，再点一次。', 'warn');
      return;
    }
    assistSetNote('写提示词失败：' + errTextFrom(err, '请稍后再试'), 'err');
  }
  function runAssist() {
    if (!els || S.assisting || S.busy) return;
    var idea = String(els.prompt.value || '').trim();
    if (!idea) {
      assistSetNote('先写一句你想要的（中文即可），再点「按收藏写」。', 'info');
      try { els.prompt.focus(); } catch (e) { /* 忽略 */ }
      return;
    }
    assistSetBusy(true);
    assistSetNote('正在读收藏库，让 PC 上的模型按你的风格写…', 'info');
    var t0 = Date.now();
    C.post('/api/pc/prompt/assist', { idea: idea, k: 5 }, { timeout: ASSIST_TIMEOUT_MS }).then(function (r) {
      assistSetBusy(false);
      if (r && r.ok === false) {
        assistFail(errCodeOf(r), r);
        return;
      }
      var text = String((r && r.text) || '').trim();
      if (!text) {
        assistSetNote('写提示词失败：模型返回了空内容，请再点一次。', 'err');
        return;
      }
      if (!S.busy) {
        els.prompt.value = text;
        autoGrowPrompt();
        clearFormErr();
      }
      var used = (r && r.used && r.used.length) ? r.used.length : ((r && typeof r.count === 'number') ? r.count : 0);
      var sec = (r && r.seconds != null && !isNaN(Number(r.seconds))) ? Number(r.seconds) : (Math.round((Date.now() - t0) / 100) / 10);
      assistSetNote('已参考 ' + used + ' 条收藏写好（' + sec + ' 秒）', 'ok');
    }, function (e) {
      assistSetBusy(false);
      assistFail(errCodeOf(e), e);
    });
  }

  /* ---------------- 原图查看 ---------------- */
  function openLightbox(id) {
    if (!id || !els || !els.lightbox) return;
    /* task-10：原图也走本地缓存 —— 先全尺寸 webp（与详情大图同 URL，命中缓存/离线可看），失败再回落原图 */
    var tries = 0;
    var base = '/api/pc/job/image?id=' + encodeURIComponent(String(id));
    els.lightImg.removeAttribute('src');
    els.lightImg.onerror = function () {
      if (tries === 0) { tries = 1; applyCachedSrc(els.lightImg, base); }
    };
    applyCachedSrc(els.lightImg, base + '&fmt=webp');
    els.lightbox.hidden = false;
    S.lightboxOpen = true;
  }

  function closeLightbox() {
    if (!els || !els.lightbox) return;
    els.lightbox.hidden = true;
    S.lightboxOpen = false;
    els.lightImg.onerror = null;
    els.lightImg.removeAttribute('src');
  }

  /* ---------------- 保存到手机 ---------------- */
  function saveToPhone(id) {
    id = id || (S.current && S.current.id);
    if (S.saving || !id) return;
    id = String(id);
    S.saving = true;
    updateSaveBtn();
    /* UI-03（vc96）：取图 + 保存都受 120s 超时/AbortController 控制；挂起不再让按钮永久卡在“保存中…” */
    var ctl = null;
    try { if (typeof AbortController !== 'undefined') ctl = new AbortController(); } catch (eC) { ctl = null; }
    var timedOut = false;
    var tmr = ctl ? setTimeout(function () { timedOut = true; try { ctl.abort(); } catch (eT) { /* 忽略 */ } }, 120000) : null;
    function done() { if (tmr) { clearTimeout(tmr); tmr = null; } }
    function readBlobToDataUrl(blob) {
      if (!blob || !blob.size) throw new Error('取到的图片是空的，请稍后再试');
      return new Promise(function (resolve, reject) {
        var fr = new FileReader();
        fr.onload = function () { resolve(String(fr.result || '')); };
        fr.onerror = function () { reject(new Error('读取图片数据失败')); };
        fr.readAsDataURL(blob);
      });
    }
    var webpUrl = '/api/pc/job/image?id=' + encodeURIComponent(id) + '&fmt=webp';
    var origUrl = '/api/pc/job/image?id=' + encodeURIComponent(id);
    /* task-10：优先用 IDB 里的全尺寸 webp blob（离线也能存手机）；没缓存再走网络（仍受 120s 超时约束） */
    var cachedP = (C.imgcache && C.imgcache.get) ? C.imgcache.get(webpUrl).catch(function () { return null; }) : Promise.resolve(null);
    cachedP.then(function (cached) {
      if (cached && cached.size) return cached;
      var init = { cache: 'no-store' };
      if (ctl) init.signal = ctl.signal;
      return fetch(origUrl, init).then(function (r) {
        if (!r.ok) throw new Error('取图失败（HTTP ' + r.status + '），请稍后再试');
        return r.blob();
      }).then(function (blob) {
        if (!blob || !blob.size) throw new Error('取到的图片是空的，请稍后再试');
        if (C.imgcache && C.imgcache.put) { try { C.imgcache.put(origUrl, blob); } catch (eP) { /* 忽略 */ } }
        return blob;
      });
    }).then(function (blob) {
      return readBlobToDataUrl(blob);
    }).then(function (dataUrl) {
      if (!dataUrl) throw new Error('读取图片数据失败');
      return C.post('/api/pc/save-image', { dataUrl: dataUrl }, { timeout: 120000, signal: ctl ? ctl.signal : undefined });
    }).then(function (r) {
      done();
      if (r && r.ok === false) throw new Error(errTextFrom(r, '保存失败'));
      S.saving = false;
      updateSaveBtn();
      toast('已保存到相册', 'ok');
      announce('已保存到相册');
    }).catch(function (e) {
      done();
      S.saving = false;
      updateSaveBtn();
      if (timedOut || (e && (e.name === 'AbortError' || e.code === 'E_TIMEOUT'))) { toast('保存超时，请稍后再试', 'error'); return; }
      var reason = errTextFrom(e, '请稍后再试');
      toast('保存失败：' + reason, 'error');
    });
  }

  /* ---------------- 视图生命周期 ---------------- */
  function onShow() {
    if (!ensureInit()) return;
    var was = S.visible;
    S.visible = true;
    renderGo();
    renderHint();
    updateSaveBtn();
    if (S.busy) resumeWaiting();
    if (was) return;
    refreshGallery(false);                 /* task-10：离线也会回退本地作品列表缓存 */
    if (isConnected()) {
      queryModeHint();
      refreshFavorites(false);
    }
  }

  function onHide() {
    S.visible = false;
    if (modeTimer) { clearTimeout(modeTimer); modeTimer = null; }
    if (jobTimer) { clearTimeout(jobTimer); jobTimer = null; }
    if (chatTimer) { clearTimeout(chatTimer); chatTimer = null; }
    S.hintToken++;
    if (S.lightboxOpen) closeLightbox();
    if (S.detailOpen) closeDetail();
    if (S.panelOpen) closeGalleryPanel();
  }

  /* 页面卸载/刷新时释放尚未配对的保活（原生 holding 计数不会随 JS 销毁而自动归零） */
  try {
    global.addEventListener('pagehide', function () { keepalive(false); abortSubmit(); });
  } catch (e) { /* 忽略 */ }

  /* UI-07（vc96）：App 退后台 → 暂停 job/mode/chat 轮询（保活不动，PC 任务继续）；回前台 → 若还在生成立即续上 */
  document.addEventListener('visibilitychange', function () {
    S.pageHidden = !!document.hidden;
    if (document.hidden) {
      if (modeTimer) { clearTimeout(modeTimer); modeTimer = null; }
      if (jobTimer) { clearTimeout(jobTimer); jobTimer = null; }
      if (chatTimer) { clearTimeout(chatTimer); chatTimer = null; }
      return;
    }
    if (S.visible && S.busy) resumeWaiting();
  });
  S.pageHidden = !!(typeof document !== 'undefined' && document.hidden);

  /* ---------------- 导出 + 自启动 ---------------- */
  global.WBPCImage = {
    init: init, onShow: onShow, onHide: onHide,
    /* vc96：conn 变 ok / 重连后刷新当前影像页（模式提示 + 图库 + 收藏） */
    refresh: function () {
      if (!S.visible || !ensureInit()) return;
      refreshGallery(true);                /* 离线/失败走本地列表缓存 + IDB 图片 */
      if (isConnected()) { queryModeHint(); refreshFavorites(true); }
    }
  };

  if (doc.readyState === 'loading') {
    doc.addEventListener('DOMContentLoaded', function () { init(); });
  } else {
    init();
  }
})(window);
