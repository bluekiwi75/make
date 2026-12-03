/* 디스(DS) 편집기 - Fabric.js v6 기반 경량 웹 편집기
   - 자유 모드: 지금까지의 편집기 그대로(브라우저 안에서만, PNG 저장, 인쇄 발급 불가)
   - 템플릿 모드(D13 1단계, PLAN A25): 지정된 글자 칸의 "내용"만 폼으로 바꾸고, 편집 명세 v1(PLAN 2.1)을 만든다
   - 서버(PLAN A24, A26): 로그인 회원(ds_csrf 쿠키가 있을 때)만 템플릿을 받아 오고 디자인을 자동 저장한다.
     비로그인이면 서버를 부르지 않는다(?product= 가 있을 때 공개 미리보기 한 장만 예외).
   화면에 넣는 모든 글자는 textContent로만 넣는다(innerHTML 금지). */
(function () {
  'use strict';

  /* ---------- 설정 (config.js가 없으면 이 기본값) ---------- */
  var CFG = Object.assign({
    apiBase: '', useServer: true, loginUrl: null, fontCss: null,
    autosaveDelayMs: 5000, autosaveMaxMs: 30000, retryMs: 15000,
    imageMaxBytes: 20000000, imageMaxPixels: 50000000, imageMaxSide: 10000,
    textMaxLen: 200, historyMax: 60, historyMaxChars: 30000000
  }, window.DS_CONFIG || {});
  var API = String(CFG.apiBase || '').replace(/\/+$/, '');
  var API_ORIGIN = location.origin;
  try { API_ORIGIN = new URL(API || '/', location.href).origin; } catch (e) { CFG.useServer = false; }
  if (API && !/^(https?:\/\/|\/)/i.test(API)) CFG.useServer = false;
  var CROSS = API_ORIGIN !== location.origin;
  var SERVER = !!CFG.useServer && location.protocol !== 'file:';

  var PRESETS = [
    { id: 'insta', name: '인스타 정사각형 1080×1080', w: 1080, h: 1080 },
    { id: 'story', name: '스토리 1080×1920', w: 1080, h: 1920 },
    { id: 'yt', name: '유튜브 썸네일 1280×720', w: 1280, h: 720 },
    { id: 'a4', name: 'A4 세로 (300DPI) 2480×3508', w: 2480, h: 3508 },
    { id: 'card', name: '명함 90×50mm (300DPI) 1063×591', w: 1063, h: 591 },
    { id: 'banner', name: '현수막 3:1 (미리보기) 3000×1000', w: 3000, h: 1000 },
    { id: 'custom', name: '직접 입력', w: 0, h: 0 }
  ];
  var STORE_KEY_V1 = 'ds-editor-v1';      // 옛 자동 보관 {w,h,json}
  var STORE_KEY = 'ds-editor-v2';         // {doc, design_id, rev, dirty}
  var DEFAULT_FONT = 'Noto Sans KR';
  var FONTS = [{ name: '노토 산스', family: DEFAULT_FONT, google: 'Noto+Sans+KR:wght@400;700;900' }];
  /* 서버 규칙과 같은 형식 (tools/ds_spec.py) */
  var PID_RE = /^[0-9A-Za-z][0-9A-Za-z_.-]{0,39}$/;
  var ASSET_ID_RE = /^A[0-9A-Za-z]{8,40}$/;
  var DESIGN_ID_RE = /^D[0-9A-Za-z]{8,40}$/;            // 편집 명세에 넣을 수 있는 디자인 번호
  var DESIGN_KEY_RE = /^[A-Za-z0-9_-]{1,64}$/;          // 서버 주소에 쓸 수 있는 디자인 번호
  var TPL_SRC_RE = /^assets\/(?:[A-Za-z0-9_-]{1,64}\/)?[A-Za-z0-9_-]{1,64}\.(?:png|jpe?g)$/;
  var BIDI_RE = /[\u202A-\u202E\u2066-\u2069\u200E\u200F]/g;
  var FIT_MIN = 0.6, FIT_TOL = 1.02;                    // render_job.py: 최대 60%까지 줄이고 2% 넘으면 넘침

  var $ = function (id) { return document.getElementById(id); };
  var W = 1080, H = 1080, zoom = 1;
  var mode = 'free', tpl = null;

  fabric.FabricObject.customProperties = ['dsName'];
  var canvas = new fabric.Canvas('c', {
    preserveObjectStacking: true,
    backgroundColor: '#ffffff',
    selectionColor: 'rgba(47,91,255,.12)',
    selectionBorderColor: '#2f5bff'
  });
  /* 캐시 비트맵을 쓰면 줌(축소) 상태에서 글자가 흐려지므로 끈다 */
  fabric.InteractiveFabricObject.ownDefaults.objectCaching = false;
  fabric.InteractiveFabricObject.ownDefaults.cornerStyle = 'circle';
  fabric.InteractiveFabricObject.ownDefaults.cornerColor = '#2f5bff';
  fabric.InteractiveFabricObject.ownDefaults.cornerSize = 11;
  fabric.InteractiveFabricObject.ownDefaults.transparentCorners = false;
  fabric.InteractiveFabricObject.ownDefaults.borderColor = '#2f5bff';

  /* ---------- 유틸 ---------- */
  var toastTimer;
  function toast(msg) {
    var t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove('show'); }, 2600);
  }
  var notices = {};
  function notice(key, msg) {
    if (msg) notices[key] = String(msg).slice(0, 300); else delete notices[key];
    var keys = Object.keys(notices);
    $('notice-text').textContent = keys.map(function (k) { return notices[k]; }).join('\n');
    $('notice').hidden = !keys.length;
    $('notice').setAttribute('data-keys', keys.join(' '));
  }
  $('notice-close').addEventListener('click', function () { notices = {}; notice('_'); });
  function debounce(fn, ms) {
    var t;
    return function () { clearTimeout(t); t = setTimeout(fn, ms); };
  }
  function targets() {
    var a = canvas.getActiveObject();
    if (!a) return [];
    return a.type === 'activeselection' ? a.getObjects() : [a];
  }
  function isText(o) { return o && (o.type === 'textbox' || o.type === 'text' || o.type === 'i-text'); }
  function hex(v, fb) {
    return typeof v === 'string' && /^#[0-9a-f]{6}$/i.test(v) ? v : (fb || '#000000');
  }
  function nfc(s) { return String(s == null ? '' : s).normalize('NFC'); }
  function cpLen(s) { return Array.from(s).length; }
  function cookie(n) {
    var m = document.cookie.match(new RegExp('(?:^|; )' + n + '=([^;]*)'));
    if (!m) return '';
    try { return decodeURIComponent(m[1]); } catch (e) { return ''; }
  }
  /* 서버 시각: A22 실제 응답은 updated(유닉스 초), 계약 초안은 updated_at(ISO). 둘 다 받는다 */
  function when(d) { return d ? (d.updated != null ? d.updated : d.updated_at) : null; }
  function fmtTime(v) {
    var d = typeof v === 'number' ? new Date(v < 1e12 ? v * 1000 : v) : new Date(String(v || ''));
    if (isNaN(d.getTime())) return '';
    return d.toLocaleString('ko-KR', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
  }
  function validPid(p) { return typeof p === 'string' && PID_RE.test(p) && p.indexOf('..') < 0; }
  function size(v, fb) { v = Number(v); return v >= 1 && v <= 20000 ? v : fb; }

  /* ---------- 크기 / 줌 ---------- */
  function fitZoom() {
    var st = $('stage');
    var aw = st.clientWidth - 48, ah = st.clientHeight - 48;
    if (aw < 80) aw = 80;
    if (ah < 80) ah = 80;
    return Math.min(aw / W, ah / H, 1);
  }
  function applySize(w, h, silent) {
    W = Math.round(w); H = Math.round(h);
    zoom = fitZoom();
    canvas.setDimensions({ width: Math.round(W * zoom), height: Math.round(H * zoom) });
    canvas.setZoom(zoom);
    canvas.requestRenderAll();
    $('cw').value = W; $('ch').value = H;
    $('hint').textContent = W + ' × ' + H + ' px · 화면 ' + Math.round(zoom * 100) + '%';
    if (!silent) snap();
    drawBoxes();
  }
  window.addEventListener('resize', debounce(function () { applySize(W, H, true); }, 120));

  var presetSel = $('preset');
  PRESETS.forEach(function (p) {
    var o = document.createElement('option');
    o.value = p.id; o.textContent = p.name;
    presetSel.appendChild(o);
  });
  function syncPresetSelect() {
    var m = PRESETS.filter(function (p) { return p.w === W && p.h === H; })[0];
    presetSel.value = m ? m.id : 'custom';
  }
  presetSel.addEventListener('change', function () {
    var p = PRESETS.filter(function (x) { return x.id === presetSel.value; })[0];
    if (p && p.w) applySize(p.w, p.h);
    else $('cw').focus();
  });
  $('apply-size').addEventListener('click', function () {
    if (mode === 'template') return;
    var w = parseInt($('cw').value, 10), h = parseInt($('ch').value, 10);
    if (!(w >= 100 && h >= 100 && w <= 20000 && h <= 20000)) { toast('가로·세로는 100~20000px 사이로 입력하세요'); return; }
    applySize(w, h); syncPresetSelect();
  });

  /* ---------- 글꼴 (fonts.json, REVIEW E5) ---------- */
  var fontsFailed = false;
  function cleanFamily(f) { return String(f || '').replace(/["\\;{}<>]/g, '').slice(0, 60); }
  function loadFont(family) {
    if (!document.fonts || !document.fonts.load) return Promise.resolve();
    family = cleanFamily(family);
    return document.fonts.load('700 20px "' + family + '"').then(function () {
      return document.fonts.load('400 20px "' + family + '"');
    }).catch(function () {});
  }
  function refreshTextLayout() {
    canvas.getObjects().forEach(function (o) {
      if (isText(o)) { o.dirty = true; if (o.initDimensions) o.initDimensions(); }
    });
    if (mode === 'template') refitAll();
    canvas.requestRenderAll();
  }
  function fontFail() {
    if (fontsFailed) return;
    fontsFailed = true;
    notice('font', '웹 글꼴을 불러오지 못해 기본 글꼴로 보입니다. 화면의 글자 모양·폭이 인쇄 결과와 다를 수 있습니다.');
  }
  function fillFontSelect() {
    var sel = $('font');
    sel.textContent = '';
    FONTS.forEach(function (f) {
      var o = document.createElement('option');
      o.value = f.family; o.textContent = f.name;
      sel.appendChild(o);
    });
  }
  function attachFontCss() {
    var list = FONTS.filter(function (f) { return f.google; });
    var href = CFG.fontCss || (list.length ? 'https://fonts.googleapis.com/css2?' +
      list.map(function (f) { return 'family=' + f.google; }).join('&') + '&display=swap' : null);
    if (!href) return;
    var l = document.createElement('link'), done = false;
    l.rel = 'stylesheet'; l.href = href;
    var t = setTimeout(function () { if (!done) fontFail(); }, 8000);
    l.onload = function () {
      done = true; clearTimeout(t);
      loadFont(DEFAULT_FONT).then(function () {
        var ok = document.fonts && document.fonts.check && document.fonts.check('400 20px "' + DEFAULT_FONT + '"');
        var faces = 0;
        if (document.fonts && document.fonts.forEach) document.fonts.forEach(function (f) { if (f.family.replace(/"/g, '') === DEFAULT_FONT && f.status === 'loaded') faces++; });
        if (!ok || !faces) fontFail();
        refreshTextLayout();
      });
    };
    l.onerror = function () { done = true; clearTimeout(t); fontFail(); };
    document.head.appendChild(l);
  }
  function initFonts() {
    var p = location.protocol === 'file:' ? Promise.reject(new Error('file')) :
      fetch('fonts.json', { cache: 'no-cache' }).then(function (r) { return r.ok ? r.json() : Promise.reject(new Error('fonts.json')); });
    return p.then(function (j) {
      var list = (j && Array.isArray(j.fonts) ? j.fonts : []).filter(function (f) {
        return f && typeof f.name === 'string' && /^[A-Za-z0-9 ]{1,40}$/.test(f.family || '') &&
          (f.google == null || /^[A-Za-z0-9+:;@,.]{1,80}$/.test(f.google));
      }).map(function (f) { return { name: f.name.slice(0, 30), family: f.family, google: f.google || null, server: f.server || null }; });
      if (list.length) FONTS = list;
      if (j && typeof j['default'] === 'string' && FONTS.some(function (f) { return f.family === j['default']; })) DEFAULT_FONT = j['default'];
    }).catch(function () { /* 파일로 열었거나 fonts.json이 없으면 기본 글꼴 하나 */ }).then(function () {
      fillFontSelect();
      attachFontCss();
      if (document.fonts && document.fonts.addEventListener) document.fonts.addEventListener('loadingdone', debounce(refreshTextLayout, 100));
    });
  }

  /* ---------- 그림 사본 모음 (실행 취소 기록이 그림을 매번 복사하지 않게, REVIEW E7) ---------- */
  var poolBySrc = new Map(), poolById = new Map(), poolSeq = 0;
  function poolPut(src) {
    var id = poolBySrc.get(src);
    if (!id) { id = ++poolSeq; poolBySrc.set(src, id); poolById.set(id, src); }
    return 'dspool:' + id;
  }
  function poolGet(ref) {
    var m = /^dspool:(\d+)$/.exec(ref || '');
    return m ? poolById.get(Number(m[1])) : null;
  }
  function poolGc() {
    var used = {};
    hist.forEach(function (s) { s.replace(/dspool:(\d+)/g, function (_, n) { used[n] = 1; return _; }); });
    poolById.forEach(function (src, id) { if (!used[id]) { poolById.delete(id); poolBySrc.delete(src); } });
  }
  /* 캔버스 JSON 안의 모든 그림 주소(src)를 fn으로 바꾼다. fn이 null을 돌려주면 그 개체를 뺀다. */
  function mapImgSrc(obj, fn) {
    if (!obj || typeof obj !== 'object') return obj;
    if (Array.isArray(obj.objects)) {
      obj.objects = obj.objects.map(function (o) { return mapImgSrc(o, fn); }).filter(Boolean);
    }
    if (obj.clipPath) { obj.clipPath = mapImgSrc(obj.clipPath, fn); if (!obj.clipPath) delete obj.clipPath; }
    ['backgroundImage', 'overlayImage'].forEach(function (k) {
      if (obj[k]) { obj[k] = mapImgSrc(obj[k], fn); if (!obj[k]) delete obj[k]; }
    });
    if (typeof obj.src === 'string') {
      var s = fn(obj.src);
      if (s == null) return null;
      obj.src = s;
    }
    return obj;
  }

  /* ---------- 불러온 JSON 검사 (외부 주소 차단, REVIEW E8) ---------- */
  var OK_TYPES = { rect: 1, circle: 1, ellipse: 1, triangle: 1, line: 1, path: 1, polygon: 1, polyline: 1,
    textbox: 1, text: 1, 'i-text': 1, image: 1, group: 1 };
  function safeImgSrc(s) {
    if (typeof s !== 'string') return false;
    if (/^data:image\/(png|jpeg|gif|webp);base64,[A-Za-z0-9+\/=\s]*$/.test(s)) return true;
    if (/\.\.|%2e|\\|[\s"'<>]/i.test(s)) return false;
    var u;
    try { u = new URL(s, location.href); } catch (e) { return false; }
    return u.origin === API_ORIGIN && !u.username && /^\/(?:[A-Za-z0-9_-]+\/)*api\/(templates|assets)\/[A-Za-z0-9_.\/-]+$/.test(u.pathname) &&
      u.href.indexOf(new URL(API || '/', location.href).href.replace(/\/$/, '') + '/api/') === 0;
  }
  function sanitizeCanvas(json) {
    var rep = { blocked: 0, removed: 0 };
    function obj(o) {
      if (!o || typeof o !== 'object' || Array.isArray(o)) { rep.removed++; return null; }
      var t = String(o.type || '').toLowerCase();
      if (!OK_TYPES[t]) { rep.removed++; return null; }
      if (t === 'image') {
        if (!safeImgSrc(o.src)) { rep.blocked++; return null; }
        delete o.filters; delete o.resizeFilter; delete o.crossOrigin;
      }
      paint(o);
      if (o.clipPath) { o.clipPath = obj(o.clipPath); if (!o.clipPath) delete o.clipPath; }
      if (t === 'group') o.objects = (Array.isArray(o.objects) ? o.objects : []).map(obj).filter(Boolean);
      else delete o.objects;
      if (typeof o.fontFamily === 'string') o.fontFamily = cleanFamily(o.fontFamily);
      return o;
    }
    function paint(o) {
      ['fill', 'stroke', 'backgroundColor', 'background'].forEach(function (k) {
        var v = o[k];
        if (v && typeof v === 'object') {
          if (v.type === 'linear' || v.type === 'radial') return;
          rep.blocked++; o[k] = null;       // 패턴(그림 주소를 가짐)은 받지 않는다
        } else if (typeof v === 'string' && /url\s*\(/i.test(v)) { rep.blocked++; o[k] = null; }
      });
    }
    if (!json || typeof json !== 'object') throw new Error('format');
    var out = { version: json.version, objects: (Array.isArray(json.objects) ? json.objects : []).map(obj).filter(Boolean) };
    var bg = { backgroundColor: json.backgroundColor, background: json.background };
    paint(bg);
    if (bg.backgroundColor) out.background = bg.backgroundColor;
    else if (bg.background) out.background = bg.background;
    if (json.backgroundImage) {
      var bi = obj(json.backgroundImage);
      if (bi) out.backgroundImage = bi;
    }
    if (json.overlayImage) { rep.blocked++; }
    return { json: out, blocked: rep.blocked, removed: rep.removed };
  }
  function hasDataUrl(json) {
    var found = false;
    mapImgSrc(JSON.parse(JSON.stringify(json || {})), function (s) { if (/^data:/i.test(s)) found = true; return s; });
    return found;
  }

  /* ---------- 그림 파일 확인 (화소 수·형식, REVIEW E9 / D20) ---------- */
  var IMG_FREE = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];
  var IMG_TPL = ['image/png', 'image/jpeg'];
  function sniffImage(b) {
    var n = b.length;
    function be16(i) { return (b[i] << 8) | b[i + 1]; }
    function be32(i) { return ((b[i] << 24) >>> 0) + (b[i + 1] << 16) + (b[i + 2] << 8) + b[i + 3]; }
    function le16(i) { return b[i] | (b[i + 1] << 8); }
    function le24(i) { return b[i] | (b[i + 1] << 8) | (b[i + 2] << 16); }
    if (n >= 24 && b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4E && b[3] === 0x47 && b[12] === 0x49 && b[13] === 0x48 && b[14] === 0x44 && b[15] === 0x52)
      return { type: 'image/png', w: be32(16), h: be32(20) };
    if (n >= 4 && b[0] === 0xFF && b[1] === 0xD8 && b[2] === 0xFF) {
      var i = 2;
      while (i + 9 < n) {
        if (b[i] !== 0xFF) { i++; continue; }
        var m = b[i + 1];
        if (m === 0xFF) { i++; continue; }
        if (m === 0xD8 || m === 0x01 || (m >= 0xD0 && m <= 0xD7)) { i += 2; continue; }
        if (m === 0xD9 || m === 0xDA) break;
        if (m >= 0xC0 && m <= 0xCF && m !== 0xC4 && m !== 0xC8 && m !== 0xCC)
          return { type: 'image/jpeg', w: be16(i + 7), h: be16(i + 5) };
        i += 2 + be16(i + 2);
      }
      return { type: 'image/jpeg', w: 0, h: 0, more: i >= n - 9 };
    }
    if (n >= 10 && b[0] === 0x47 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x38)
      return { type: 'image/gif', w: le16(6), h: le16(8) };
    if (n >= 30 && b[0] === 0x52 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x46 && b[8] === 0x57 && b[9] === 0x45 && b[10] === 0x42 && b[11] === 0x50) {
      var c = String.fromCharCode(b[12], b[13], b[14], b[15]);
      if (c === 'VP8 ') return { type: 'image/webp', w: le16(26) & 0x3FFF, h: le16(28) & 0x3FFF };
      if (c === 'VP8L') return { type: 'image/webp', w: 1 + (((b[22] & 0x3F) << 8) | b[21]), h: 1 + (((b[24] & 0x0F) << 10) | (b[23] << 2) | ((b[22] & 0xC0) >> 6)) };
      if (c === 'VP8X') return { type: 'image/webp', w: 1 + le24(24), h: 1 + le24(27) };
    }
    return null;
  }
  function typeNames(list) {
    return list.map(function (t) { return { 'image/png': 'PNG', 'image/jpeg': 'JPG', 'image/gif': 'GIF', 'image/webp': 'WEBP' }[t]; }).join(', ');
  }
  /* 디코딩하기 전에 파일 머리에서 형식과 화소 수를 확인한다 */
  function checkImageFile(file, allowed) {
    var bad = function (m) { return Promise.reject(new Error(m)); };
    if (!file) return bad('파일이 없습니다');
    if (file.size > CFG.imageMaxBytes) return bad('그림 파일은 ' + Math.round(CFG.imageMaxBytes / 1e6) + 'MB 이하만 넣을 수 있습니다');
    function read(nb) { return file.slice(0, nb).arrayBuffer().then(function (ab) { return sniffImage(new Uint8Array(ab)); }); }
    return read(512 * 1024).then(function (info) {
      if (info && info.type === 'image/jpeg' && !info.w && info.more && file.size > 512 * 1024) return read(8 * 1024 * 1024);
      return info;
    }).then(function (info) {
      if (!info || allowed.indexOf(info.type) < 0) return bad(typeNames(allowed) + ' 그림만 넣을 수 있습니다');
      if (!(info.w > 0 && info.h > 0)) return bad('그림 크기 정보를 읽지 못했습니다');
      if (Math.max(info.w, info.h) > CFG.imageMaxSide || info.w * info.h > CFG.imageMaxPixels)
        return bad('그림이 너무 큽니다 (' + info.w + '×' + info.h + 'px). 긴 변 ' + CFG.imageMaxSide + 'px, ' +
          Math.round(CFG.imageMaxPixels / 1e6) + '백만 화소 이하로 줄여 주세요');
      return info;
    });
  }

  /* ---------- 기록(실행 취소) ---------- */
  var hist = [], histChars = 0, hi = -1, lock = false;
  function updateUndo() {
    $('undo').disabled = hi <= 0;
    $('redo').disabled = hi >= hist.length - 1;
  }
  function stateString() {
    if (mode === 'template' && tpl) {
      var t = {}, i = {};
      tpl.texts.forEach(function (n) { t[n] = tpl.objs[n].text; });
      tpl.images.forEach(function (n) {
        var o = tpl.objs[n];
        i[n] = o === tpl.origImg[n] ? null : { r: o.dsRef || null, a: o.dsAssetId || null };
      });
      return JSON.stringify({ m: 't', w: W, h: H, t: t, i: i });
    }
    var json = canvas.toJSON();
    mapImgSrc(json, function (src) { return /^data:/.test(src) ? poolPut(src) : src; });
    return JSON.stringify({ w: W, h: H, json: json });
  }
  function resetHistory() { hist = []; histChars = 0; hi = -1; }
  var snapNow = function (quiet) {
    if (lock) return;
    var s = stateString();
    if (hist[hi] === s) return;
    hist.slice(hi + 1).forEach(function (x) { histChars -= x.length; });
    hist = hist.slice(0, hi + 1);
    hist.push(s); histChars += s.length;
    var trimmed = false;
    while (hist.length > 1 && (hist.length > CFG.historyMax || histChars > CFG.historyMaxChars)) {
      histChars -= hist.shift().length; trimmed = true;
    }
    if (trimmed) poolGc();
    hi = hist.length - 1;
    updateUndo();
    if (quiet === true) persist(); else changed();
  };
  var snap = debounce(snapNow, 160);

  function usedFonts(json) {
    var out = {};
    (json.objects || []).forEach(function (o) { if (o.fontFamily) out[o.fontFamily] = 1; });
    return Object.keys(out);
  }
  function restoreState(state) {
    if (state.m === 't') return applyTplState(state);
    lock = true;
    var json = JSON.parse(JSON.stringify(state.json));
    mapImgSrc(json, function (s) { var d = poolGet(s); return d || (/^dspool:/.test(s) ? null : s); });
    return Promise.all(usedFonts(json).map(loadFont)).then(function () {
      return canvas.loadFromJSON(json);
    }).then(function () {
      applySize(state.w, state.h, true);
      $('bg').value = hex(canvas.backgroundColor, '#ffffff');
      syncPresetSelect();
      refreshTextLayout();
      lock = false;
      refreshLayers(); syncPanel();
    }).catch(function (e) {
      lock = false;
      console.error(e);
      toast('불러오지 못했습니다. 파일을 확인하세요');
    });
  }
  function goto(i) {
    if (i < 0 || i >= hist.length) return;
    restoreState(JSON.parse(hist[i])).then(function () { hi = i; updateUndo(); changed(); });
  }
  $('undo').addEventListener('click', function () { snapNow(); goto(hi - 1); });
  $('redo').addEventListener('click', function () { goto(hi + 1); });

  ['object:added', 'object:removed', 'object:modified', 'text:changed'].forEach(function (ev) {
    canvas.on(ev, function () { if (mode === 'free') { snap(); refreshLayersSoon(); } });
  });

  /* ---------- 브라우저 임시 보관 (넘치면 알림, REVIEW E6) ---------- */
  var storeFailed = false;
  function persist() {
    var rec;
    try {
      rec = JSON.stringify({ doc: currentDoc(), design_id: srv.designId, rev: srv.rev, dirty: srv.dirty });
    } catch (e) { return; }
    try {
      localStorage.setItem(STORE_KEY, rec);
      try { localStorage.removeItem(STORE_KEY_V1); } catch (e2) { /* 무시 */ }
      if (storeFailed) { storeFailed = false; notice('store'); }
    } catch (e) {
      var quota = e && (e.name === 'QuotaExceededError' || e.code === 22 || e.code === 1014);
      if (!storeFailed) {
        storeFailed = true;
        notice('store', (quota ? '브라우저 저장 공간이 가득 차서' : '브라우저 저장소를 쓸 수 없어') +
          ' 작업이 브라우저에 자동 보관되지 않습니다. "편집 JSON"으로 파일을 저장해 두세요' +
          (srv.on ? ' (서버 저장은 계속됩니다).' : '.'));
      }
    }
  }
  function readLocal() {
    var v2 = null;
    try { v2 = JSON.parse(localStorage.getItem(STORE_KEY) || 'null'); } catch (e) { v2 = null; }
    if (v2 && v2.doc && v2.doc.app === 'ds-editor') return v2;
    var v1 = null;
    try { v1 = JSON.parse(localStorage.getItem(STORE_KEY_V1) || 'null'); } catch (e) { v1 = null; }
    if (v1 && v1.json) return { doc: { app: 'ds-editor', version: 1, width: v1.w, height: v1.h, canvas: v1.json } };
    return null;
  }

  /* ---------- 요소 추가 (자유 모드) ---------- */
  function place(o) {
    canvas.add(o);
    canvas.centerObject(o);
    canvas.setActiveObject(o);
    canvas.requestRenderAll();
  }
  function base() { return Math.round(Math.min(W, H) / 4); }

  function addText() {
    var size = Math.round(Math.min(W, H) * 0.07);
    var t = new fabric.Textbox('텍스트를 입력하세요', {
      width: Math.round(W * 0.6), fontSize: size, fontFamily: DEFAULT_FONT, fontWeight: '700',
      fill: '#17181c', textAlign: 'center', lineHeight: 1.25
    });
    loadFont(DEFAULT_FONT).then(function () { place(t); t.initDimensions(); canvas.requestRenderAll(); });
  }
  function addBlankText() {
    var size = Math.round(Math.min(W, H) * 0.07);
    var t = new fabric.Textbox('', {
      width: Math.round(W * 0.5), fontSize: size, fontFamily: DEFAULT_FONT, fontWeight: '700',
      fill: '#17181c', textAlign: 'left', lineHeight: 1.25, dsName: '새 텍스트'
    });
    loadFont(DEFAULT_FONT).then(function () {
      place(t);
      t.enterEditing();
      canvas.requestRenderAll();
      toast('바로 입력하세요. 다 쓰면 바깥을 눌러 마칩니다');
    });
  }
  /* 비어 있는 텍스트 박스는 편집을 마칠 때 지운다 */
  canvas.on('text:editing:exited', function (e) {
    var t = e && e.target;
    if (mode === 'free' && isText(t) && !String(t.text || '').trim()) { canvas.remove(t); canvas.requestRenderAll(); refreshLayers(); }
  });
  function addShape(kind) {
    var b = base(), o;
    if (kind === 'rect') o = new fabric.Rect({ width: b * 1.4, height: b, fill: '#2f5bff', rx: 0, ry: 0 });
    if (kind === 'circle') o = new fabric.Circle({ radius: b / 2, fill: '#f0b429' });
    if (kind === 'tri') o = new fabric.Triangle({ width: b, height: b, fill: '#e5484d' });
    if (kind === 'line') o = new fabric.Line([0, 0, b * 1.6, 0], { stroke: '#17181c', strokeWidth: Math.max(4, Math.round(b / 30)), strokeLineCap: 'round' });
    if (o) place(o);
  }
  document.querySelectorAll('[data-add]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      if (mode !== 'free') return;
      var k = btn.getAttribute('data-add');
      if (k === 'text') addText(); else if (k === 'blank') addBlankText(); else addShape(k);
    });
  });

  /* 그림: 머리 확인(형식·화소 수) 뒤 긴 변 2000px로 줄여 가볍게 넣는다 (원본은 로컬 서버가 처리) */
  function readImage(file, allowed) {
    return checkImageFile(file, allowed || IMG_FREE).then(function (info) {
      return new Promise(function (res, rej) {
        var url = URL.createObjectURL(file), img = new Image();
        img.onload = function () {
          var max = 2000, s = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
          var c = document.createElement('canvas');
          c.width = Math.round(img.naturalWidth * s); c.height = Math.round(img.naturalHeight * s);
          c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
          URL.revokeObjectURL(url);
          res(c.toDataURL(info.type === 'image/png' ? 'image/png' : 'image/jpeg', 0.92));
        };
        img.onerror = function () { URL.revokeObjectURL(url); rej(new Error('그림을 읽지 못했습니다')); };
        img.src = url;
      });
    });
  }
  function imgFail(e) { toast((e && e.message) || '그림을 읽지 못했습니다'); }
  function addImageFile(file) {
    return readImage(file).then(function (data) { return fabric.FabricImage.fromURL(data); }).then(function (fi) {
      fi.set('dsName', String(file.name || '그림').slice(0, 30));
      fi.scale(Math.min(W * 0.7 / fi.width, H * 0.7 / fi.height, 1));
      place(fi);
      return true;
    }).catch(function (e) { imgFail(e); return false; });
  }
  function addImageFiles(files) {
    if (mode !== 'free') { toast('템플릿 모드에서는 지정된 그림 칸만 바꿀 수 있습니다'); return; }
    var list = Array.prototype.slice.call(files || []);
    if (!list.length) return;
    var n = 0;
    list.reduce(function (p, f) { return p.then(function () { return addImageFile(f).then(function (ok) { if (ok) n++; }); }); }, Promise.resolve())
      .then(function () { if (n) toast('그림 ' + n + '장을 첨부했습니다' + (n < list.length ? ' (' + (list.length - n) + '장은 넣지 못함)' : '')); });
  }
  function replaceImage(file) {
    var old = canvas.getActiveObject();
    if (!old || old.type !== 'image' || !file) return;
    readImage(file).then(function (data) { return fabric.FabricImage.fromURL(data); }).then(function (fi) {
      var idx = canvas.getObjects().indexOf(old);
      fi.set({ left: old.left, top: old.top, angle: old.angle, opacity: old.opacity, dsName: old.dsName || String(file.name).slice(0, 30) });
      fi.scaleToWidth(old.getScaledWidth());
      canvas.remove(old);
      canvas.insertAt(idx, fi);
      canvas.setActiveObject(fi);
      canvas.requestRenderAll(); snap(); refreshLayers(); syncPanel();
      toast('그림을 교체했습니다 (위치와 크기 유지)');
    }).catch(imgFail);
  }
  $('add-image').addEventListener('click', function () { $('img-file').click(); });
  $('img-file').addEventListener('change', function (e) { addImageFiles(e.target.files); e.target.value = ''; });
  $('replace-img').addEventListener('click', function () { $('img-replace').click(); });
  $('img-replace').addEventListener('change', function (e) { replaceImage(e.target.files[0]); e.target.value = ''; });
  var stage = $('stage');
  stage.addEventListener('dragover', function (e) { e.preventDefault(); if (mode === 'free') stage.classList.add('drag'); });
  stage.addEventListener('dragleave', function () { stage.classList.remove('drag'); });
  stage.addEventListener('drop', function (e) {
    e.preventDefault(); stage.classList.remove('drag');
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) addImageFiles(e.dataTransfer.files);
  });
  document.addEventListener('paste', function (e) {
    var fs = e.clipboardData && e.clipboardData.files;
    if (fs && fs.length && mode === 'free') { e.preventDefault(); addImageFiles(fs); }
  });

  $('bg').addEventListener('input', function (e) {
    canvas.set('backgroundColor', e.target.value);
    canvas.requestRenderAll(); snap();
  });

  /* ---------- 속성 패널 (자유 모드) ---------- */
  function setProp(prop, val) {
    targets().forEach(function (o) { o.set(prop, val); o.dirty = true; });
    canvas.requestRenderAll(); snap();
  }
  function syncPanel() {
    if (mode === 'template') { syncTplSelection(); return; }
    var list = targets();
    var has = list.length > 0;
    $('p-empty').hidden = has;
    $('p-obj').hidden = !has;
    if (!has) return;
    var o = list[0];
    var text = list.every(isText);
    $('p-text').hidden = !text;
    var isGroup = o.type === 'group' && list.length === 1;
    $('p-group').hidden = !isGroup;
    $('p-image').hidden = !(o.type === 'image' && list.length === 1);
    $('p-style').hidden = o.type === 'group';
    var line = o.type === 'line';
    $('l-fill').hidden = line || o.type === 'image';
    $('fill').value = hex(o.fill, '#000000');
    $('stroke').value = hex(o.stroke, '#000000');
    $('sw').value = o.strokeWidth || 0;
    $('op').value = Math.round((o.opacity == null ? 1 : o.opacity) * 100);
    if (text) {
      if (document.activeElement !== $('txt')) $('txt').value = o.text || '';
      $('font').value = o.fontFamily;
      if ($('font').value !== o.fontFamily) {
        var opt = document.createElement('option');
        opt.value = opt.textContent = o.fontFamily; $('font').appendChild(opt); $('font').value = o.fontFamily;
      }
      $('fsize').value = Math.round(o.fontSize * (o.scaleY || 1));
      $('bold').classList.toggle('on', String(o.fontWeight) === 'bold' || Number(o.fontWeight) >= 600);
      $('italic').classList.toggle('on', o.fontStyle === 'italic');
      document.querySelectorAll('#align button').forEach(function (b) {
        b.classList.toggle('on', b.getAttribute('data-align') === o.textAlign);
      });
    }
  }
  ['selection:created', 'selection:updated', 'selection:cleared'].forEach(function (ev) {
    canvas.on(ev, function () { syncPanel(); if (mode === 'free') refreshLayers(); });
  });

  $('txt').addEventListener('input', function (e) {
    var o = canvas.getActiveObject();
    if (!isText(o) || mode !== 'free') return;
    o.set('text', e.target.value); o.initDimensions(); o.dirty = true;
    canvas.requestRenderAll(); snap(); refreshLayersSoon();
  });
  canvas.on('text:changed', function () { syncPanel(); });
  $('fill').addEventListener('input', function (e) { setProp('fill', e.target.value); });
  $('stroke').addEventListener('input', function (e) {
    setProp('stroke', e.target.value);
    if (!(parseFloat($('sw').value) > 0)) { $('sw').value = 4; setProp('strokeWidth', 4); }
  });
  $('sw').addEventListener('input', function (e) { setProp('strokeWidth', parseFloat(e.target.value)); });
  $('op').addEventListener('input', function (e) { setProp('opacity', parseInt(e.target.value, 10) / 100); });
  $('font').addEventListener('change', function (e) {
    var f = e.target.value;
    loadFont(f).then(function () {
      targets().forEach(function (o) { if (isText(o)) { o.set('fontFamily', f); o.initDimensions(); o.dirty = true; } });
      canvas.requestRenderAll(); snap();
    });
  });
  $('fsize').addEventListener('input', function (e) {
    var v = parseInt(e.target.value, 10);
    if (!(v >= 6)) return;
    targets().forEach(function (o) {
      if (!isText(o)) return;
      o.set({ fontSize: v, scaleX: 1, scaleY: 1 }); o.initDimensions(); o.dirty = true;
    });
    canvas.requestRenderAll(); snap();
  });
  $('bold').addEventListener('click', function () {
    var on = !$('bold').classList.contains('on');
    targets().forEach(function (o) { if (isText(o)) { o.set('fontWeight', on ? '700' : '400'); o.initDimensions(); } });
    canvas.requestRenderAll(); snap(); syncPanel();
  });
  $('italic').addEventListener('click', function () {
    var on = !$('italic').classList.contains('on');
    targets().forEach(function (o) { if (isText(o)) { o.set('fontStyle', on ? 'italic' : 'normal'); o.initDimensions(); } });
    canvas.requestRenderAll(); snap(); syncPanel();
  });
  document.querySelectorAll('#align button').forEach(function (b) {
    b.addEventListener('click', function () { setProp('textAlign', b.getAttribute('data-align')); syncPanel(); });
  });

  $('c-h').addEventListener('click', function () { targets().forEach(function (o) { canvas.centerObjectH(o); o.setCoords(); }); canvas.requestRenderAll(); snap(); });
  $('c-v').addEventListener('click', function () { targets().forEach(function (o) { canvas.centerObjectV(o); o.setCoords(); }); canvas.requestRenderAll(); snap(); });

  function withActive(fn) {
    var a = canvas.getActiveObject();
    if (a && mode === 'free') { fn(a); canvas.requestRenderAll(); snap(); refreshLayers(); }
  }
  $('front').addEventListener('click', function () { withActive(function (a) { canvas.bringObjectToFront(a); }); });
  $('back').addEventListener('click', function () { withActive(function (a) { canvas.sendObjectToBack(a); }); });
  $('fwd').addEventListener('click', function () { withActive(function (a) { canvas.bringObjectForward(a); }); });
  $('bwd').addEventListener('click', function () { withActive(function (a) { canvas.sendObjectBackwards(a); }); });

  function removeSelected() {
    if (mode !== 'free') return;
    var list = targets();
    if (!list.length) return;
    canvas.discardActiveObject();
    list.forEach(function (o) { canvas.remove(o); });
    canvas.requestRenderAll();
  }
  function duplicateSelected() {
    var a = canvas.getActiveObject();
    if (!a || mode !== 'free') return;
    a.clone().then(function (c) {
      canvas.discardActiveObject();
      c.set({ left: a.left + 30, top: a.top + 30 });
      if (c.type === 'activeselection') {
        c.canvas = canvas;
        c.forEachObject(function (o) { canvas.add(o); });
        c.setCoords();
      } else {
        canvas.add(c);
      }
      canvas.setActiveObject(c);
      canvas.requestRenderAll();
    });
  }
  $('del').addEventListener('click', removeSelected);
  $('dup').addEventListener('click', duplicateSelected);

  /* ---------- 레이어 목록 ---------- */
  var ICONS = { group: '▦', path: '✎', textbox: 'T', text: 'T', 'i-text': 'T', rect: '▭', circle: '◯', triangle: '△', line: '╱', image: '▣' };
  function refreshLayers() {
    var ol = $('layers');
    ol.textContent = '';
    if (mode !== 'free') return;
    var objs = canvas.getObjects().slice().reverse();
    if (!objs.length) {
      var e = document.createElement('li');
      e.className = 'empty'; e.textContent = '아직 요소가 없습니다';
      ol.appendChild(e); return;
    }
    var active = canvas.getActiveObjects();
    objs.forEach(function (o) {
      var li = document.createElement('li');
      if (active.indexOf(o) >= 0) li.className = 'sel';
      var ic = document.createElement('span'); ic.className = 'ic'; ic.textContent = ICONS[o.type] || '◇';
      var nm = document.createElement('span'); nm.className = 'nm';
      nm.textContent = isText(o) ? (o.text || '').replace(/\s+/g, ' ').slice(0, 24) || '텍스트' : o.dsName ? o.dsName :
        ({ rect: '사각형', circle: '원', triangle: '삼각형', line: '선', image: '이미지', group: '그룹', path: '패스' }[o.type] || o.type);
      li.appendChild(ic); li.appendChild(nm);
      li.addEventListener('click', function () { canvas.setActiveObject(o); canvas.requestRenderAll(); syncPanel(); refreshLayers(); });
      ol.appendChild(li);
    });
  }
  var refreshLayersSoon = debounce(refreshLayers, 80);

  /* ---------- 샘플·템플릿 레이어 만들기 ---------- */
  /* PSD 글꼴 이름 -> 편집기 글꼴/굵기 (없는 글꼴은 기본 글꼴로 대체). 대응표 통일은 A23 */
  function mapFont(name) {
    var n = String(name || '');
    var weight = /Black|Heavy/i.test(n) ? '900' : /Bold/i.test(n) ? '700' : /Light|Thin/i.test(n) ? '300' : /Medium/i.test(n) ? '500' : '400';
    var family = DEFAULT_FONT;
    if (/Myeongjo|Batang|Serif|Mincho/i.test(n)) family = /Batang/i.test(n) ? 'Gowun Batang' : 'Nanum Myeongjo';
    else if (/Jua/i.test(n)) family = 'Jua';
    else if (/Hyeon/i.test(n)) family = 'Do Hyeon';
    else if (/BlackHan/i.test(n)) family = 'Black Han Sans';
    return { family: family, weight: weight };
  }
  function num(v, fb) { v = Number(v); return isFinite(v) ? v : (fb || 0); }
  function color(v) { return typeof v === 'string' && /^(#[0-9a-f]{3,8}|transparent|rgba?\([\d.,\s%]+\))$/i.test(v) ? v : null; }
  function buildLayer(l) {
    if (l.kind === 'rect') {
      return new fabric.Rect({ left: num(l.x), top: num(l.y), width: num(l.w), height: num(l.h), fill: color(l.fill) || 'transparent',
        stroke: color(l.stroke), strokeWidth: num(l.sw), dsName: l.name });
    }
    if (l.kind === 'group') {
      var items = (Array.isArray(l.paths) ? l.paths : []).map(function (p) {
        return new fabric.Path(String(p.d || ''), { fill: color(p.fill) || 'transparent', stroke: color(p.stroke), strokeWidth: num(p.sw),
          opacity: p.op == null ? 1 : num(p.op, 1), fillRule: p.eo ? 'evenodd' : 'nonzero', strokeLineJoin: 'round' });
      });
      return new fabric.Group(items, { dsName: l.name });
    }
    if (l.kind === 'text') {
      var f = l.font ? mapFont(l.font) : { family: DEFAULT_FONT, weight: '700' };
      var o = { width: Math.round(num(l.w) * 1.3) + 10, fontSize: num(l.size, 20), fontFamily: f.family, fontWeight: f.weight, fill: color(l.fill) || '#000000',
        lineHeight: 1, dsName: l.name, opacity: l.op == null ? 1 : num(l.op, 1), charSpacing: num(l.spacing) };
      if (l.cx != null) {   /* PSD: 중심 기준으로 놓고 회전 적용 */
        o.originX = 'center'; o.originY = 'center'; o.left = num(l.cx); o.top = num(l.cy); o.textAlign = 'center'; o.angle = num(l.angle);
        o.width = Math.round(num(l.w) * 1.15) + 12;
      } else { o.left = num(l.x); o.top = num(l.y); o.textAlign = 'left'; }
      if (color(l.stroke) && l.sw) { o.stroke = color(l.stroke); o.strokeWidth = num(l.sw) * 2; o.paintFirst = 'stroke'; o.strokeLineJoin = 'round'; }
      var t = new fabric.Textbox(String(l.text == null ? '' : l.text), o);
      if (color(l.glow) && l.glow_size) t.set('shadow', new fabric.Shadow({ color: color(l.glow), blur: num(l.glow_size) * 1.5, offsetX: 0, offsetY: 0 }));
      if (l.cx != null && l.size) {   /* 글꼴이 달라 폭이 어긋나면 원본 글자 폭에 맞춰 크기를 보정 */
        var rad = num(l.angle) * Math.PI / 180;
        var target = Math.max(10, (num(l.w) - Math.abs(Math.sin(rad)) * l.size) / Math.max(0.5, Math.cos(rad)));
        t.initDimensions();
        var cur = t.calcTextWidth();
        if (cur > 0) { var k = Math.min(1.25, Math.max(0.6, target / cur)); if (Math.abs(k - 1) > 0.03) { t.set('fontSize', l.size * k); t.initDimensions(); } }
      }
      return t;
    }
    return null;
  }
  /* 이미지 레이어는 비동기로 불러온다. srcOf: 레이어의 src -> 실제 주소(허용하지 않으면 null) */
  function buildLayerAsync(l, srcOf) {
    if (l.kind === 'image') {
      var url = srcOf ? srcOf(l.src) : l.src;
      if (!url) return Promise.resolve({ blocked: true });
      return fabric.FabricImage.fromURL(url, CROSS ? { crossOrigin: 'use-credentials' } : {}).then(function (fi) {
        fi.set({ left: num(l.x), top: num(l.y), dsName: l.name, opacity: l.op == null ? 1 : num(l.op, 1) });
        if (l.w && fi.width) fi.scaleToWidth(num(l.w));
        return fi;
      }).catch(function () { return { failed: true }; });
    }
    return Promise.resolve(buildLayer(l));
  }
  function fontsOf(layers) {
    var fams = {};
    layers.forEach(function (l) { if (l.kind === 'text') fams[(l.font ? mapFont(l.font).family : DEFAULT_FONT)] = 1; });
    return Object.keys(fams).concat([DEFAULT_FONT]);
  }
  function loadSample(s) {
    setFreeMode();
    return Promise.all(fontsOf(s.layers).map(loadFont)).then(function () {
      canvas.discardActiveObject();
      canvas.clear();
      canvas.set('backgroundColor', '#ffffff');
      applySize(s.w, s.h, true);
      return Promise.all(s.layers.map(function (l) { return buildLayerAsync(l); })).then(function (objs) {
        objs.forEach(function (o) { if (o && o.type) canvas.add(o); });
      });
    }).then(function () {
      canvas.requestRenderAll();
      $('bg').value = '#ffffff';
      syncPresetSelect(); syncPanel(); refreshLayers(); refreshTextLayout();
      snapNow();
      toast('샘플을 레이어로 가져왔습니다 (' + s.layers.length + '개) · 취소로 되돌릴 수 있습니다');
    });
  }
  $('ungroup').addEventListener('click', function () {
    var g = canvas.getActiveObject();
    if (!g || g.type !== 'group' || mode !== 'free') return;
    var kids = g.removeAll();
    canvas.discardActiveObject();
    canvas.remove(g);
    kids.forEach(function (k, i) { k.set('dsName', (g.dsName || '개체') + ' ' + (i + 1)); canvas.add(k); k.setCoords(); });
    canvas.requestRenderAll(); snap(); refreshLayers(); syncPanel();
    toast('그룹을 풀었습니다. 조각을 개별로 선택해 편집하세요');
  });

  /* ---------- 템플릿 모드 (D13 1단계, PLAN A25) ---------- */
  var SAMPLES = window.DS_SAMPLES || [];
  function sampleProduct(s) { var m = /\((?:AI|PSD) ([^)\s]+)\)\s*$/.exec(s.name || ''); return m ? m[1] : null; }
  /* 묶인 샘플(서버 없이 시험용)을 템플릿으로: 이름이 하나뿐인 글자(PSD는 그림도)를 편집 가능으로 본다(make_catalog.py와 같은 규칙) */
  function sampleTemplate(s) {
    var cnt = {};
    s.layers.forEach(function (l) { cnt[l.kind + ':' + l.name] = (cnt[l.kind + ':' + l.name] || 0) + 1; });
    var psd = s.layers.some(function (l) { return l.kind === 'image'; });
    var uniq = function (kind) {
      return s.layers.filter(function (l) { return l.kind === kind && cnt[kind + ':' + l.name] === 1; }).map(function (l) { return l.name; });
    };
    return { source: 'sample', sample_id: s.id, product_id: sampleProduct(s) || s.id, w: s.w, h: s.h, layers: s.layers,
      editable: { texts: uniq('text'), images: psd ? uniq('image') : [] }, font_substituted: false };
  }
  function normTemplate(d, pid) {
    if (!d || typeof d !== 'object' || !Array.isArray(d.layers)) throw new Error('format');
    var ed = d.editable && typeof d.editable === 'object' ? d.editable : {};
    var strs = function (a) { return (Array.isArray(a) ? a : []).filter(function (x) { return typeof x === 'string' && x.length <= 100; }); };
    return { source: 'server', product_id: pid, w: size(d.w, 1000), h: size(d.h, 1000), layers: d.layers.slice(0, 2000),
      editable: { texts: strs(ed.texts), images: strs(ed.images) }, font_substituted: d.font_substituted === true,
      trim_mm: d.trim_mm, sizes_mm: d.sizes_mm };
  }
  function tplSrc(t) {
    if (t.source === 'sample') return function (s) { return safeImgSrc(s) ? s : null; };
    return function (s) {
      if (typeof s !== 'string' || !TPL_SRC_RE.test(s)) return null;
      return API + '/api/templates/' + encodeURIComponent(t.product_id) + '/' + s;
    };
  }
  function lockObj(o) {
    o.set({ selectable: false, evented: false, hasControls: false, lockMovementX: true, lockMovementY: true,
      lockScalingX: true, lockScalingY: true, lockRotation: true, lockSkewingX: true, lockSkewingY: true });
    if (isText(o)) o.set('editable', false);
  }
  function editableObj(o) {
    lockObj(o);
    o.set({ selectable: true, evented: true, hoverCursor: 'pointer', hasBorders: true });
  }
  function unlockObj(o) {
    o.set({ selectable: true, evented: true, hasControls: true, hasBorders: true, lockMovementX: false, lockMovementY: false,
      lockScalingX: false, lockScalingY: false, lockRotation: false, lockSkewingX: false, lockSkewingY: false, hoverCursor: null });
    if (isText(o)) o.set('editable', true);
  }
  function setModeUi() {
    document.body.classList.toggle('tpl', mode === 'template');
    canvas.selection = mode === 'free';
    var ml = $('mode-label');
    ml.hidden = false;
    ml.textContent = mode === 'template' ? '템플릿 모드 · ' + tpl.product_id : '자유 모드';
    ml.title = mode === 'template' ? '표시된 칸만 바꿀 수 있고 인쇄 발급용 명세를 만들 수 있습니다' : '자유 편집 (PNG 저장만, 인쇄 발급 불가)';
    applySize(W, H, true);
  }
  function setFreeMode() {
    if (mode === 'free') return;
    canvas.getObjects().forEach(unlockObj);
    mode = 'free'; tpl = null;
    $('tpl-fields').textContent = '';
    $('tpl-boxes').textContent = '';
    setModeUi();
    resetHistory();
  }
  /* 템플릿 데이터 t로 캔버스를 다시 만든다 */
  function openTemplate(t) {
    lock = true;
    var srcOf = tplSrc(t);
    return Promise.all(fontsOf(t.layers).map(loadFont)).then(function () {
      return Promise.all(t.layers.map(function (l) { return l && typeof l === 'object' ? buildLayerAsync(l, srcOf) : null; }));
    }).then(function (objs) {
      canvas.discardActiveObject();
      canvas.clear();
      canvas.set('backgroundColor', '#ffffff');
      $('bg').value = '#ffffff';
      W = t.w; H = t.h;
      var bad = 0, failed = 0, seen = {};
      var list = objs.filter(function (o) {
        if (o && o.blocked) bad++;
        if (o && o.failed) failed++;
        return o && o.type;
      });
      list.forEach(function (o) { var k = (isText(o) ? 't:' : o.type + ':') + o.dsName; seen[k] = (seen[k] || 0) + 1; });
      tpl = { source: t.source, sample_id: t.sample_id || null, product_id: t.product_id, data: t,
        texts: [], images: [], objs: {}, orig: {}, origImg: {}, base: {}, notes: {}, over: {} };
      list.forEach(function (o) {
        canvas.add(o);
        var n = o.dsName;
        if (isText(o) && t.editable.texts.indexOf(n) >= 0 && seen['t:' + n] === 1) {
          editableObj(o);
          tpl.texts.push(n); tpl.objs[n] = o; tpl.orig[n] = nfc(o.text);
          tpl.base[n] = { fontSize: o.fontSize, psd: o.originX === 'center' };
        } else if (o.type === 'image' && t.editable.images.indexOf(n) >= 0 && seen['image:' + n] === 1) {
          editableObj(o);
          tpl.images.push(n); tpl.objs[n] = o; tpl.origImg[n] = o;
        } else lockObj(o);
      });
      /* 화면 순서(위->아래, 왼->오)로 번호를 매긴다 */
      var order = function (a, b) {
        var A = tpl.objs[a].getBoundingRect(), B = tpl.objs[b].getBoundingRect();
        return Math.abs(A.top - B.top) > 8 ? A.top - B.top : A.left - B.left;
      };
      tpl.texts.sort(order); tpl.images.sort(order);
      mode = 'template';
      lock = false;
      setModeUi();
      buildFields();
      refitAll();
      canvas.requestRenderAll();
      notice('tpl', bad || failed ? '템플릿 그림 ' + (bad + failed) + '개를 불러오지 못했습니다' + (bad ? ' (허용하지 않는 주소 ' + bad + '개 차단)' : '') + '.' : null);
      notice('subst', t.font_substituted ? '이 상품의 원본 글꼴 일부가 대체 글꼴로 표시·인쇄됩니다.' : null);
      resetHistory();
      snapNow(true);
      updateUndo();
    }).catch(function (e) { lock = false; throw e; });
  }

  /* 글자 칸: 서버 렌더(render_job.py)와 같은 규칙으로 맞춘다.
     원래 글자보다 길면 최대 60%까지 줄이고(AI: 가로 비율, PSD: 글자 크기), 60%로도 2% 넘게 길면 "넘침". */
  function natWidth(o, text, fs) {
    o.set({ text: text, fontSize: fs, width: 100000, scaleX: 1 });
    o.initDimensions();
    return o.calcTextWidth();
  }
  function fitText(n) {
    var o = tpl.objs[n], b = tpl.base[n], cur = o.text;
    var wO = natWidth(o, tpl.orig[n], b.fontSize);
    var wN = natWidth(o, cur, b.fontSize);
    var ratio = wO > 0 ? wN / wO : (wN > 0 ? Infinity : 1);
    var k = ratio > 1 ? Math.max(FIT_MIN, 1 / ratio) : 1;
    var over = ratio * k > FIT_TOL + 1e-9;
    if (b.psd) {
      var fs = b.fontSize * k;
      var w = natWidth(o, cur, fs);
      o.set({ text: cur, fontSize: fs, width: Math.max(4, w + 2), scaleX: 1 });
    } else {
      o.set({ text: cur, fontSize: b.fontSize, width: Math.max(4, wN + 2), scaleX: k });
    }
    o.initDimensions(); o.setCoords(); o.dirty = true;
    tpl.over[n] = over;
    return { ratio: ratio, k: k, over: over };
  }
  function refitAll() {
    if (mode !== 'template' || !tpl) return;
    tpl.texts.forEach(function (n) { updateField(n, fitText(n)); });
    canvas.requestRenderAll();
    drawBoxes();
  }
  function cleanInput(s, multi) {
    s = String(s).replace(/\r\n?/g, '\n').replace(BIDI_RE, '');
    s = s.replace(/[\u0000-\u0009\u000B-\u001F\u007F-\u009F]/g, '');
    if (!multi) s = s.replace(/\n/g, ' ');
    return s;
  }
  function fieldLi(n) { return document.querySelector('#tpl-fields li[data-name="' + CSS.escape(n) + '"]'); }
  function updateField(n, fit, limitHit) {
    var li = fieldLi(n);
    if (!li) return;
    var o = tpl.objs[n];
    var inp = li.querySelector('input,textarea');
    if (inp && document.activeElement !== inp && inp.value !== o.text) inp.value = o.text;
    var len = cpLen(nfc(o.text));
    li.querySelector('.cnt').textContent = len + '/' + CFG.textMaxLen;
    var msg = li.querySelector('.msg');
    msg.className = 'msg';
    li.classList.toggle('over', !!fit.over);
    if (limitHit) { msg.textContent = CFG.textMaxLen + '자까지만 입력할 수 있습니다. 넘는 글자는 잘렸습니다.'; msg.classList.add('err'); }
    else if (fit.over) { msg.textContent = '글자가 너무 깁니다. 인쇄할 때 60%까지 줄여도 칸을 넘칩니다. 글자를 줄여 주세요.'; msg.classList.add('err'); }
    else if (fit.k < 0.999) { msg.textContent = '칸에 맞추려고 글자 폭을 ' + Math.round(fit.k * 100) + '%로 줄여 넣습니다.'; msg.classList.add('warn'); }
    else msg.textContent = '';
  }
  function setTplText(n, raw) {
    var o = tpl.objs[n];
    var multi = tpl.orig[n].indexOf('\n') >= 0;
    var v = cleanInput(raw, multi), hit = false;
    if (cpLen(nfc(v)) > CFG.textMaxLen) { v = Array.from(nfc(v)).slice(0, CFG.textMaxLen).join(''); hit = true; }
    o.set('text', v);
    var fit = fitText(n);
    updateField(n, fit, hit);
    canvas.requestRenderAll();
    drawBoxes();
    return { value: v, hit: hit };
  }
  function buildFields() {
    var ol = $('tpl-fields');
    ol.textContent = '';
    var no = 0;
    tpl.texts.forEach(function (n) {
      no++;
      var li = document.createElement('li');
      li.setAttribute('data-name', n); li.setAttribute('data-kind', 'text');
      var fh = document.createElement('div'); fh.className = 'fh';
      var b = document.createElement('span'); b.className = 'no'; b.textContent = String(no);
      var nm = document.createElement('label'); nm.className = 'nm'; nm.textContent = n;
      var cnt = document.createElement('span'); cnt.className = 'cnt';
      fh.appendChild(b); fh.appendChild(nm); fh.appendChild(cnt);
      var multi = tpl.orig[n].indexOf('\n') >= 0;
      var inp = document.createElement(multi ? 'textarea' : 'input');
      if (!multi) inp.type = 'text'; else inp.rows = 2;
      inp.id = 'tf-' + no; nm.htmlFor = inp.id;
      inp.value = tpl.objs[n].text;
      inp.setAttribute('autocomplete', 'off');
      inp.addEventListener('input', function () {
        var r = setTplText(n, inp.value);
        if (r.value !== inp.value) { var p = inp.selectionStart; inp.value = r.value; try { inp.setSelectionRange(p, p); } catch (e) { /* 무시 */ } }
        snap();
      });
      inp.addEventListener('focus', function () { selectSlot(n); });
      var msg = document.createElement('p'); msg.className = 'msg';
      li.appendChild(fh); li.appendChild(inp); li.appendChild(msg);
      ol.appendChild(li);
    });
    tpl.images.forEach(function (n) {
      no++;
      var li = document.createElement('li');
      li.setAttribute('data-name', n); li.setAttribute('data-kind', 'image');
      var fh = document.createElement('div'); fh.className = 'fh';
      var b = document.createElement('span'); b.className = 'no'; b.textContent = String(no);
      var nm = document.createElement('span'); nm.className = 'nm'; nm.textContent = n + ' (그림 칸)';
      var cnt = document.createElement('span'); cnt.className = 'cnt';
      fh.appendChild(b); fh.appendChild(nm); fh.appendChild(cnt);
      var row = document.createElement('div'); row.className = 'row';
      var btn = document.createElement('button'); btn.type = 'button'; btn.textContent = '그림 바꾸기';
      btn.addEventListener('click', function () { selectSlot(n); pendingSlot = n; $('tpl-img').click(); });
      btn.addEventListener('focus', function () { selectSlot(n); });
      var rb = document.createElement('button'); rb.type = 'button'; rb.textContent = '원래대로';
      rb.addEventListener('click', function () { setSlotImage(n, null, null).then(function () { snap(); }); });
      row.appendChild(btn); row.appendChild(rb);
      var msg = document.createElement('p'); msg.className = 'msg';
      msg.textContent = 'JPG·PNG, 20MB 이하. 칸을 채우도록 맞춥니다.';
      li.appendChild(fh); li.appendChild(row); li.appendChild(msg);
      ol.appendChild(li);
    });
    if (!no) {
      var e = document.createElement('li');
      e.textContent = '이 상품에는 편집할 수 있는 칸이 없습니다.';
      ol.appendChild(e);
    }
  }
  var pendingSlot = null;
  $('tpl-img').addEventListener('change', function (e) {
    var f = e.target.files[0], n = pendingSlot;
    e.target.value = ''; pendingSlot = null;
    if (!f || !n || mode !== 'template') return;
    readImage(f, IMG_TPL).then(function (data) { return setSlotImage(n, data, null); }).then(function () {
      snap();
      var li = fieldLi(n);
      if (li) {
        var m = li.querySelector('.msg'); m.className = 'msg warn';
        m.textContent = '화면 미리보기용입니다. 그림 업로드 연결(A27) 전이라 이 그림은 저장·인쇄 명세에 들어가지 않습니다.';
      }
      toast('그림을 바꿨습니다 (칸 채우기)');
    }).catch(imgFail);
  });
  /* 그림 칸에 그림 넣기 (src 없으면 원래 그림). 칸을 채우도록(cover) 맞추고 칸 밖은 잘라 낸다 */
  function setSlotImage(n, src, assetId) {
    var cur = tpl.objs[n], orig = tpl.origImg[n];
    var idx = canvas.getObjects().indexOf(cur);
    if (!src) {
      if (cur !== orig) { canvas.remove(cur); canvas.insertAt(idx, orig); tpl.objs[n] = orig; }
      canvas.requestRenderAll(); drawBoxes();
      return Promise.resolve();
    }
    return fabric.FabricImage.fromURL(src, CROSS && !/^data:/.test(src) ? { crossOrigin: 'use-credentials' } : {}).then(function (fi) {
      var bw = orig.getScaledWidth(), bh = orig.getScaledHeight(), bl = orig.left, bt = orig.top;
      var k = Math.max(bw / fi.width, bh / fi.height);
      fi.set({ scaleX: k, scaleY: k, left: bl + (bw - fi.width * k) / 2, top: bt + (bh - fi.height * k) / 2, opacity: orig.opacity,
        angle: orig.angle, dsName: n, clipPath: new fabric.Rect({ left: bl, top: bt, width: bw, height: bh, absolutePositioned: true }) });
      editableObj(fi);
      fi.dsAssetId = assetId || null;
      fi.dsRef = /^data:/.test(src) ? poolPut(src) : null;
      if (!fi.dsRef && !assetId) fi.dsRef = src;
      idx = canvas.getObjects().indexOf(tpl.objs[n]);
      canvas.remove(tpl.objs[n]);
      canvas.insertAt(idx, fi);
      tpl.objs[n] = fi;
      canvas.requestRenderAll(); drawBoxes();
    });
  }
  function applyTplState(st) {
    if (mode !== 'template' || !tpl) return Promise.resolve();
    lock = true;
    Object.keys(st.t || {}).forEach(function (n) { if (tpl.objs[n]) setTplText(n, st.t[n]); });
    var jobs = Object.keys(st.i || {}).map(function (n) {
      if (!tpl.objs[n]) return null;
      var v = st.i[n], o = tpl.objs[n];
      if (!v) return setSlotImage(n, null, null);
      if ((v.r && v.r === o.dsRef) || (v.a && v.a === o.dsAssetId)) return null;
      var src = v.r ? (poolGet(v.r) || v.r) : assetPreview(v.a);
      return src ? setSlotImage(n, src, v.a) : null;
    });
    return Promise.all(jobs).then(function () { lock = false; drawBoxes(); }, function () { lock = false; });
  }
  function assetPreview(id) {
    return SERVER && srv.on && ASSET_ID_RE.test(id || '') ? API + '/api/assets/' + encodeURIComponent(id) + '/preview' : null;
  }
  /* 편집 가능 칸 표시(캔버스 위 테두리와 번호) */
  function drawBoxes() {
    var box = $('tpl-boxes');
    box.textContent = '';
    if (mode !== 'template' || !tpl) return;
    var act = canvas.getActiveObject();
    tpl.texts.concat(tpl.images).forEach(function (n, i) {
      var o = tpl.objs[n];
      o.setCoords();
      var pts = o.getCoords();
      var xs = pts.map(function (p) { return p.x; }), ys = pts.map(function (p) { return p.y; });
      var x0 = Math.max(0, Math.min.apply(null, xs)), y0 = Math.max(0, Math.min.apply(null, ys));
      var x1 = Math.min(W, Math.max.apply(null, xs)), y1 = Math.min(H, Math.max.apply(null, ys));
      if (o.type === 'image' && o.clipPath) {
        var c = o.clipPath; x0 = Math.max(0, c.left); y0 = Math.max(0, c.top); x1 = Math.min(W, c.left + c.width); y1 = Math.min(H, c.top + c.height);
      }
      var d = document.createElement('div');
      d.className = 'box' + (tpl.over[n] ? ' over' : '') + (act === o ? ' cur' : '');
      d.setAttribute('data-name', n);
      d.style.left = (x0 * zoom - 3) + 'px'; d.style.top = (y0 * zoom - 3) + 'px';
      d.style.width = Math.max(6, (x1 - x0) * zoom + 6) + 'px'; d.style.height = Math.max(6, (y1 - y0) * zoom + 6) + 'px';
      var b = document.createElement('b'); b.textContent = String(i + 1);
      d.appendChild(b);
      box.appendChild(d);
    });
  }
  function selectSlot(n) {
    if (!tpl || !tpl.objs[n]) return;
    canvas.setActiveObject(tpl.objs[n]);
    canvas.requestRenderAll();
    syncTplSelection();
  }
  function syncTplSelection() {
    if (!tpl) return;
    var a = canvas.getActiveObject(), name = null;
    Object.keys(tpl.objs).forEach(function (n) { if (tpl.objs[n] === a) name = n; });
    document.querySelectorAll('#tpl-fields li').forEach(function (li) { li.classList.toggle('cur', li.getAttribute('data-name') === name); });
    drawBoxes();
    return name;
  }
  canvas.on('mouse:down', function (e) {
    if (mode !== 'template' || !e.target) return;
    var n = syncTplSelection();
    var li = n && fieldLi(n);
    if (li) { var f = li.querySelector('input,textarea,button'); if (f) setTimeout(function () { f.focus(); }, 0); }
  });

  /* 원본과 달라진 것만 (PLAN A25) */
  function getEdits() {
    if (mode !== 'template' || !tpl) return { texts: [], images: [] };
    var texts = [], images = [];
    tpl.texts.forEach(function (n) {
      var cur = nfc(tpl.objs[n].text);
      if (cur !== tpl.orig[n]) texts.push({ name: n, text: cur });
    });
    tpl.images.forEach(function (n) {
      var o = tpl.objs[n];
      if (o !== tpl.origImg[n] && o.dsAssetId) images.push({ name: n, asset_id: o.dsAssetId });
    });
    return { texts: texts, images: images };
  }
  function getEditIssues() {
    if (mode !== 'template' || !tpl) return [];
    var out = [];
    tpl.texts.forEach(function (n) { if (tpl.over[n]) out.push({ name: n, code: 'overflow', msg: '글자가 칸을 넘칩니다' }); });
    tpl.images.forEach(function (n) {
      var o = tpl.objs[n];
      if (o !== tpl.origImg[n] && !o.dsAssetId) out.push({ name: n, code: 'not_uploaded', msg: '업로드되지 않은 그림은 명세에 넣지 않습니다' });
    });
    return out;
  }
  /* 편집 명세 v1 (PLAN 2.1). 크기·인쇄 옵션은 발급 화면(A28)에서 붙인다 */
  function getSpec() {
    if (mode !== 'template' || !tpl) return null;
    var s = { spec_version: 1, product_id: tpl.product_id };
    if (srv.designId && DESIGN_ID_RE.test(srv.designId)) s.design_id = srv.designId;
    s.edits = getEdits();
    return s;
  }
  $('save-spec').addEventListener('click', function () {
    var s = getSpec();
    if (!s) return;
    var iss = getEditIssues();
    saveFile('ds-spec-' + s.product_id + '.json', new Blob([JSON.stringify(s, null, 1)], { type: 'application/json' })).then(function (ok) {
      if (ok) toast(iss.length ? '편집 명세를 저장했습니다. 확인할 칸이 ' + iss.length + '개 있습니다' : '편집 명세를 저장했습니다 (바뀐 칸 ' + (s.edits.texts.length + s.edits.images.length) + '개)');
    }, saveFailed);
  });
  $('to-free').addEventListener('click', function () {
    if (mode !== 'template') return;
    askConfirm('자유 모드로 바꾸면 위치·색·글꼴을 마음대로 고칠 수 있지만, 이 디자인으로는 인쇄 PDF를 발급할 수 없습니다. 바꿀까요?', '자유 모드로').then(function (yes) {
      if (!yes) return;
      setFreeMode();
      refreshLayers(); syncPanel();
      snapNow();
      toast('자유 모드로 바꿨습니다');
    });
  });

  /* ---------- 저장 / 내보내기 ---------- */
  function dataUrlToBlob(u) {
    var p = u.split(','), mime = /:(.*?);/.exec(p[0])[1], bin = atob(p[1]), n = bin.length, a = new Uint8Array(n);
    for (var i = 0; i < n; i++) a[i] = bin.charCodeAt(i);
    return new Blob([a], { type: mime });
  }
  /* 아티팩트 뷰어에서는 downloads 기능, 일반 브라우저에서는 a[download]로 저장 */
  function saveFile(name, blob) {
    var cap = (window.claude && typeof window.claude.use === 'function') ? window.claude.use('downloads') : Promise.resolve(null);
    return Promise.resolve(cap).then(function (d) {
      if (d && d.save) {
        return d.save({ filename: name, data: blob }).then(function () { return true; }, function (e) {
          if (e && e.code === 'declined') return false;
          throw e;
        });
      }
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url; a.download = name;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
      return true;
    });
  }
  function saveFailed(e) {
    toast(e && e.code === 'host_unavailable' ? '이 앱에서는 저장할 수 없습니다. 브라우저에서 열어 주세요' : '저장하지 못했습니다');
  }
  $('export').addEventListener('click', function () {
    canvas.discardActiveObject(); canvas.requestRenderAll(); drawBoxes();
    var blob;
    try { blob = dataUrlToBlob(canvas.toDataURL({ format: 'png', multiplier: 1 / zoom })); }
    catch (e) { toast('PNG를 만들지 못했습니다'); return; }
    saveFile('ds-design-' + W + 'x' + H + '.png', blob).then(function (ok) {
      if (ok) toast('PNG를 저장했습니다 (' + W + '×' + H + ')');
    }, saveFailed);
  });
  /* 저장 문서 (version 2, PLAN A22 형식). 템플릿 모드는 원본 레이어를 싣지 않고 편집분만 싣는다 */
  function currentDoc() {
    var d = { app: 'ds-editor', version: 2, mode: mode, product_id: mode === 'template' && tpl ? tpl.product_id : null, width: W, height: H };
    if (mode === 'template' && tpl) {
      /* 서버(A22)는 정해진 키만 받고 canvas는 해석하지 않으므로, 템플릿 출처는 canvas 안에 둔다 */
      d.canvas = { ds_template: tpl.source === 'sample' ? { source: 'sample', sample_id: tpl.sample_id } : { source: 'server' } };
      d.edits = getEdits();
    } else {
      d.canvas = canvas.toJSON();
      d.edits = { texts: [], images: [] };
    }
    return d;
  }
  $('save-json').addEventListener('click', function () {
    saveFile('ds-edit.json', new Blob([JSON.stringify(currentDoc())], { type: 'application/json' })).then(function (ok) {
      if (ok) toast('편집 JSON을 저장했습니다');
    }, saveFailed);
  });
  $('load-json').addEventListener('click', function () { $('json-file').click(); });
  $('json-file').addEventListener('change', function (e) {
    var f = e.target.files[0]; e.target.value = '';
    if (!f) return;
    if (f.size > 30e6) { toast('파일이 너무 큽니다'); return; }
    var r = new FileReader();
    r.onload = function () {
      var p;
      try { p = JSON.parse(r.result); } catch (err) { toast('디스 편집 JSON 파일이 아닙니다'); return; }
      openDoc(p, { keepHistory: true }).then(function () { toast('불러왔습니다'); }, function (err) {
        toast(err && err.userMsg ? err.userMsg : '디스 편집 JSON 파일이 아닙니다');
      });
    };
    r.readAsText(f);
  });

  function userErr(msg) { var e = new Error(msg); e.userMsg = msg; return e; }
  /* 저장 문서 열기: 옛 version 1 -> 자유 모드, version 2 템플릿 -> 템플릿을 다시 받아 편집분을 얹음 */
  function openDoc(doc, opt) {
    opt = opt || {};
    if (!doc || typeof doc !== 'object' || doc.app !== 'ds-editor') return Promise.reject(userErr('디스 편집 JSON 파일이 아닙니다'));
    if (doc.version === 2 && doc.mode === 'template') {
      if (!validPid(doc.product_id)) return Promise.reject(userErr('상품 번호 형식이 올바르지 않습니다'));
      var ref = doc.template || (doc.canvas && doc.canvas.ds_template) || null;
      return getTemplate(doc.product_id, ref).then(openTemplate).then(function () {
        return applyDocEdits(doc.edits);
      }).then(function () { resetHistory(); snapNow(opt.quiet === true); });
    }
    if (!doc.canvas || typeof doc.canvas !== 'object') return Promise.reject(userErr('디스 편집 JSON 파일이 아닙니다'));
    var san;
    try { san = sanitizeCanvas(doc.canvas); } catch (e) { return Promise.reject(userErr('디스 편집 JSON 파일이 아닙니다')); }
    notice('blocked', san.blocked || san.removed ? '불러온 파일에서 외부 주소 그림이나 지원하지 않는 개체 ' + (san.blocked + san.removed) + '개를 뺐습니다.' : null);
    var wasTpl = mode === 'template';
    setFreeMode();
    if (!opt.keepHistory || wasTpl) resetHistory();
    return restoreState({ w: size(doc.width, 1080), h: size(doc.height, 1080), json: san.json }).then(function () { snapNow(opt.quiet === true); });
  }
  function applyDocEdits(ed) {
    ed = ed && typeof ed === 'object' ? ed : {};
    var miss = 0;
    (Array.isArray(ed.texts) ? ed.texts : []).forEach(function (t) {
      if (t && typeof t.name === 'string' && typeof t.text === 'string' && tpl.objs[t.name] && tpl.texts.indexOf(t.name) >= 0) setTplText(t.name, t.text);
      else miss++;
    });
    var jobs = (Array.isArray(ed.images) ? ed.images : []).map(function (im) {
      if (!im || tpl.images.indexOf(im.name) < 0 || !ASSET_ID_RE.test(im.asset_id || '')) { miss++; return null; }
      var src = assetPreview(im.asset_id);
      if (!src) { miss++; return null; }
      return setSlotImage(im.name, src, im.asset_id).catch(function () { miss++; });
    });
    return Promise.all(jobs).then(function () {
      if (miss) notice('miss', '저장된 편집 중 ' + miss + '개를 지금 템플릿에 적용하지 못했습니다.');
    });
  }
  /* 템플릿 가져오기: 묶인 샘플 또는 서버(로그인 회원) */
  function getTemplate(pid, ref) {
    if (ref && ref.source === 'sample') {
      var s = SAMPLES.filter(function (x) { return x.id === ref.sample_id; })[0];
      return s ? Promise.resolve(sampleTemplate(s)) : Promise.reject(userErr('이 디자인의 샘플 템플릿이 이 편집기에 없습니다'));
    }
    if (srv.on) {
      return api('GET', '/api/templates/' + encodeURIComponent(pid)).then(function (r) {
        if (r.status === 200) return normTemplate(r.data, pid);
        if (r.status === 401) { loggedOut(); throw userErr('로그인이 필요합니다'); }
        if (r.status === 404) throw Object.assign(userErr('상품 번호 "' + pid + '"의 템플릿을 찾을 수 없습니다'), { notFound: true });
        throw userErr(serverMsg(r, '템플릿을 불러오지 못했습니다'));
      }, function () { throw userErr('서버에 연결하지 못해 템플릿을 불러오지 못했습니다'); });
    }
    var m = SAMPLES.filter(function (x) { return sampleProduct(x) === pid; })[0];
    if (m) return Promise.resolve(sampleTemplate(m));
    return Promise.reject(Object.assign(userErr('상품 번호 "' + pid + '"의 템플릿을 찾을 수 없습니다'), { notFound: true }));
  }

  /* 샘플 목록: 자유 편집으로 가져오기(기존) + 템플릿 모드로 열기 */
  (function () {
    var sel = $('load-sample');
    if (!SAMPLES.length) { sel.hidden = true; return; }
    var g1 = document.createElement('optgroup'); g1.label = '자유 편집으로 가져오기';
    var g2 = document.createElement('optgroup'); g2.label = '템플릿 모드로 열기';
    SAMPLES.forEach(function (s, i) {
      var o = document.createElement('option'); o.value = String(i); o.textContent = s.name; g1.appendChild(o);
      var t = document.createElement('option'); t.value = 't:' + i; t.textContent = s.name + ' · 템플릿'; g2.appendChild(t);
    });
    sel.appendChild(g1); sel.appendChild(g2);
    sel.addEventListener('change', function () {
      var v = sel.value; sel.value = '';
      var tplMode = v.indexOf('t:') === 0;
      var s = SAMPLES[parseInt(tplMode ? v.slice(2) : v, 10)];
      if (!s) return;
      if (tplMode) {
        detachDesign();
        openTemplate(sampleTemplate(s)).then(function () { toast('템플릿 모드로 열었습니다. 표시된 칸만 바꿀 수 있습니다'); persist(); })
          .catch(function (e) { console.error(e); toast('샘플을 불러오지 못했습니다'); });
      } else {
        loadSample(s).catch(function (e) { console.error(e); toast('샘플을 불러오지 못했습니다'); });
      }
    });
  })();

  /* ---------- 서버 (PLAN A24, A26) ---------- */
  var srv = { on: false, me: null, csrf: '', designId: null, rev: null, dirty: false, seq: 0, first: 0, timer: null,
    saving: null, again: false, conflict: null, retry: null, name: null };
  function api(method, path, body, opt) {
    opt = opt || {};
    var h = { 'Accept': 'application/json' };
    if (body !== undefined) h['Content-Type'] = 'application/json';
    if (method !== 'GET' && method !== 'HEAD') h['X-CSRF-Token'] = srv.csrf || cookie('ds_csrf');
    return fetch(API + path, {
      method: method, headers: h, body: body === undefined ? undefined : JSON.stringify(body),
      credentials: CROSS ? 'include' : 'same-origin', cache: 'no-store', redirect: 'error', keepalive: !!opt.keepalive
    }).then(function (r) {
      return r.text().then(function (t) {
        var j = null;
        try { j = t ? JSON.parse(t) : null; } catch (e) { j = null; }
        return { status: r.status, ok: r.ok, data: j };
      });
    });
  }
  function serverMsg(r, fb) {
    var m = r && r.data && typeof r.data.error === 'string' ? r.data.error : '';
    return (m ? m.slice(0, 160) : fb) + (r && r.status ? ' (' + r.status + ')' : '');
  }
  var STATUS = { local: '브라우저에 자동 보관', idle: '저장 안 된 새 디자인', pending: '저장 대기', saving: '저장 중…', saved: '저장됨',
    failed: '저장 실패 — 브라우저에 임시 보관', conflict: '다른 곳에서 수정됨', blocked: '서버에 저장할 수 없음 — 브라우저에 임시 보관' };
  function setStatus(st, why) {
    var el = $('save-status');
    el.setAttribute('data-state', st);
    el.textContent = STATUS[st] || '';
    el.title = why || '';
  }
  function initServer() {
    srv.on = false;
    if (!SERVER) { setStatus('local'); return Promise.resolve(); }
    /* 같은 주소에서는 ds_csrf 쿠키가 없으면 비로그인으로 보고 서버를 부르지 않는다 */
    if (!CROSS && !cookie('ds_csrf')) { setStatus('local'); return Promise.resolve(); }
    return api('GET', '/api/me').then(function (r) {
      if (r.status === 200 && r.data && typeof r.data.sub === 'string') {
        srv.on = true; srv.me = r.data; srv.csrf = typeof r.data.csrf === 'string' ? r.data.csrf : cookie('ds_csrf');
        $('my-designs').hidden = false;
        setStatus('idle');
      } else {
        if (r.status === 401) notice('login', '로그인이 만료되었습니다. 다시 로그인하면 서버에 저장됩니다. 지금은 브라우저에만 보관합니다.');
        setStatus('local');
      }
    }, function () {
      notice('login', '서버에 연결하지 못했습니다. 지금은 브라우저에만 보관합니다.');
      setStatus('local');
    });
  }
  function loggedOut() {
    if (!srv.on) return;
    srv.on = false; srv.dirty = false;
    clearTimeout(srv.timer); clearTimeout(srv.retry);
    $('my-designs').hidden = true;
    notice('login', '로그인이 만료되었습니다. 다시 로그인하면 서버에 저장됩니다. 지금은 브라우저에만 보관합니다.');
    setStatus('local');
  }
  function setUrlDesign(id) {
    try {
      var u = new URL(location.href);
      u.searchParams.delete('product');
      if (id) u.searchParams.set('design', id); else u.searchParams.delete('design');
      history.replaceState(null, '', u.pathname + u.search + u.hash);
    } catch (e) { /* 무시 */ }
  }
  function detachDesign() {
    srv.designId = null; srv.rev = null; srv.dirty = false; srv.name = null;
    clearTimeout(srv.timer);
    if (srv.on) { setUrlDesign(null); setStatus('idle'); }
  }
  /* 변경이 생길 때마다: 브라우저 보관 + (로그인이면) 자동 저장 예약 (D19: 5초 뒤, 계속 편집해도 30초 안에 한 번) */
  function changed() {
    if (srv.on) {
      srv.seq++; srv.dirty = true;
      if (!srv.first) srv.first = Date.now();
      if (!srv.conflict) { setStatus('pending'); scheduleSave(); }
    }
    persist();
  }
  function scheduleSave() {
    if (!srv.on || srv.conflict) return;
    clearTimeout(srv.timer);
    var d = Math.max(0, Math.min(CFG.autosaveDelayMs, srv.first + CFG.autosaveMaxMs - Date.now()));
    srv.timer = setTimeout(function () { flushSave(); }, d);
  }
  function scheduleRetry() {
    clearTimeout(srv.retry);
    srv.retry = setTimeout(function () { if (srv.dirty) flushSave(); }, CFG.retryMs);
  }
  function defaultName() {
    var d = new Date();
    var ds = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    return mode === 'template' && tpl ? tpl.product_id + ' 디자인 ' + ds : '새 디자인 ' + ds;
  }
  function flushSave(opt) {
    opt = opt || {};
    clearTimeout(srv.timer); srv.timer = null;
    if (!srv.on || (srv.conflict && !opt.force) || !srv.dirty) return Promise.resolve();
    if (srv.saving) { srv.again = true; return srv.saving; }
    srv.first = 0;
    var doc = currentDoc(), seq = srv.seq;
    if (doc.mode === 'free' && hasDataUrl(doc.canvas)) {
      setStatus('blocked', '그림이 든 자유 모드 디자인은 서버에 저장하지 않습니다(그림은 업로드한 것만 서버에 둡니다).');
      persist();
      return Promise.resolve();
    }
    var bodyLen = JSON.stringify(doc).length;
    if (bodyLen > 2000000) { setStatus('blocked', '디자인이 2MB를 넘어 서버에 저장할 수 없습니다'); return Promise.resolve(); }
    setStatus('saving');
    var req = srv.designId ?
      api('PUT', '/api/designs/' + encodeURIComponent(srv.designId), opt.force ? { rev: srv.rev, doc: doc, force: true } : { rev: srv.rev, doc: doc }) :
      api('POST', '/api/designs', { name: defaultName(), doc: doc });
    srv.saving = req.then(function (r) {
      if ((r.status === 200 || r.status === 201) && r.data) {
        if (!srv.designId) {
          if (typeof r.data.id !== 'string' || !DESIGN_KEY_RE.test(r.data.id)) throw new Error('bad id');
          srv.designId = r.data.id; setUrlDesign(r.data.id);
        }
        srv.rev = r.data.rev;
        if (srv.seq === seq) { srv.dirty = false; setStatus('saved', '서버 저장 ' + fmtTime(when(r.data))); }
        else setStatus('pending');
        clearTimeout(srv.retry);
        persist();
        return;
      }
      if (r.status === 409 && srv.designId && !(r.data && r.data.code === 'design_limit')) { showConflict(r.data || {}); return; }
      if (r.status === 401) { loggedOut(); return; }
      if (r.status === 404 && srv.designId) {
        notice('gone', '서버에서 이 디자인이 지워졌습니다. 계속 고치면 새 디자인으로 저장합니다.');
        srv.designId = null; srv.rev = null; setUrlDesign(null);
        setStatus('failed', '서버에서 지워짐'); scheduleRetry(); persist();
        return;
      }
      if (r.status >= 400 && r.status < 500 && r.status !== 408 && r.status !== 429) {
        setStatus('blocked', serverMsg(r, '서버가 저장을 거부했습니다'));
        persist();
        return;
      }
      setStatus('failed', serverMsg(r, '서버 오류')); scheduleRetry(); persist();
    }, function () {
      setStatus('failed', '네트워크에 연결되지 않았습니다. 연결되면 자동으로 저장합니다.');
      scheduleRetry(); persist();
    }).then(function () {
      srv.saving = null;
      if (srv.again) { srv.again = false; if (srv.dirty && !srv.conflict) scheduleSave(); }
    }, function () { srv.saving = null; setStatus('failed', '서버 응답 형식 오류'); });
    return srv.saving;
  }
  window.addEventListener('online', function () { if (srv.on && srv.dirty && !srv.conflict) flushSave(); });
  window.addEventListener('pagehide', function () {
    if (!srv.on || !srv.dirty || !srv.designId || srv.conflict || srv.saving) return;
    var doc = currentDoc();
    if (doc.mode === 'free' && hasDataUrl(doc.canvas)) return;
    var body = { rev: srv.rev, doc: doc };
    if (JSON.stringify(body).length < 60000) api('PUT', '/api/designs/' + encodeURIComponent(srv.designId), body, { keepalive: true }).catch(function () {});
  });

  /* 충돌 (D19): 덮어쓰지 않고 묻는다 */
  function showConflict(d) {
    srv.conflict = { rev: d.rev };
    clearTimeout(srv.timer);
    setStatus('conflict');
    var at = fmtTime(when(d));
    $('dlg-conflict-text').textContent = '이 디자인이 다른 창이나 기기에서 먼저 저장되었습니다' + (at ? ' (서버 저장 시각 ' + at + ')' : '') +
      '. 서버에 있는 것을 불러올까요, 지금 화면의 내 것으로 덮어쓸까요?';
    var dlg = $('dlg-conflict');
    if (!dlg.open) dlg.showModal();
  }
  $('dlg-conflict').addEventListener('cancel', function (e) { e.preventDefault(); });
  $('conflict-load').addEventListener('click', function () {
    $('dlg-conflict').close();
    var id = srv.designId;
    srv.conflict = null;
    openServerDesign(id).catch(function (e) { toast(e.userMsg || '불러오지 못했습니다'); });
  });
  $('conflict-overwrite').addEventListener('click', function () {
    $('dlg-conflict').close();
    var c = srv.conflict;
    srv.conflict = null;
    if (c && c.rev != null) srv.rev = c.rev;
    srv.dirty = true;
    flushSave({ force: true });
  });

  /* 서버 디자인 열기 */
  function openServerDesign(id, local) {
    if (!DESIGN_KEY_RE.test(id || '')) return Promise.reject(userErr('디자인 번호 형식이 올바르지 않습니다'));
    return api('GET', '/api/designs/' + encodeURIComponent(id)).then(function (r) {
      if (r.status === 401) { loggedOut(); throw userErr('로그인이 필요합니다'); }
      if (r.status === 404) throw userErr('디자인을 찾을 수 없습니다');
      if (r.status !== 200 || !r.data || !r.data.doc) throw userErr(serverMsg(r, '디자인을 불러오지 못했습니다'));
      var d = r.data;
      /* 브라우저에 아직 못 보낸 변경이 있으면 그것을 살린다 */
      /* 창을 닫을 때 보낸 마지막 저장이 서버에 닿았으면 브라우저 사본과 서버 내용이 같다 -> 충돌 아님 */
      if (local && local.dirty && local.doc && JSON.stringify(local.doc) === JSON.stringify(d.doc)) local = null;
      if (local && local.design_id === id && local.dirty && local.doc) {
        srv.designId = id; srv.name = d.name;
        if (local.rev === d.rev) {
          srv.rev = d.rev;
          return openDoc(local.doc, { quiet: true }).then(function () {
            srv.dirty = true; srv.seq++; srv.first = Date.now(); setStatus('pending'); scheduleSave();
            toast('저장되지 않았던 변경을 브라우저 임시 사본에서 되살렸습니다');
          });
        }
        srv.rev = local.rev;
        return openDoc(local.doc, { quiet: true }).then(function () {
          srv.dirty = true;
          showConflict(d);
        });
      }
      srv.designId = id; srv.rev = d.rev; srv.name = d.name; srv.dirty = false;
      return openDoc(d.doc, { quiet: true }).then(function () {
        setUrlDesign(id); setStatus('saved'); persist();
      });
    }, function () { throw userErr('서버에 연결하지 못했습니다'); });
  }

  /* ---------- 내 디자인 (PLAN A26) ---------- */
  var dsMsg = function (m) { $('designs-msg').textContent = m || ''; };
  function confirmDlgSetup() {
    var dlg = $('dlg-confirm'), resolver = null;
    function done(v) { if (dlg.open) dlg.close(); var r = resolver; resolver = null; if (r) r(v); }
    $('confirm-yes').addEventListener('click', function () { done(true); });
    $('confirm-no').addEventListener('click', function () { done(false); });
    dlg.addEventListener('cancel', function (e) { e.preventDefault(); done(false); });
    return function (text, yesLabel) {
      return new Promise(function (res) {
        resolver = res;
        $('dlg-confirm-text').textContent = text;
        $('confirm-yes').textContent = yesLabel || '확인';
        dlg.showModal();
      });
    };
  }
  var askConfirm = confirmDlgSetup();
  function cleanName(s) { return cleanInput(String(s || ''), false).trim().slice(0, 100); }
  function thumbOf(d) {
    if (typeof d.thumb_url === 'string') {
      try { var tu = new URL(d.thumb_url, new URL((API || '') + '/', location.href)).href; if (safeImgSrc(tu)) return tu; } catch (e) { /* 무시 */ }
    }
    if (d.mode === 'template' && validPid(d.product_id)) return API + '/api/templates/' + encodeURIComponent(d.product_id) + '/preview';
    return null;
  }
  function loadDesigns() {
    dsMsg('불러오는 중…');
    $('versions').hidden = true;
    return api('GET', '/api/designs').then(function (r) {
      if (r.status === 401) { loggedOut(); $('dlg-designs').close(); return; }
      if (r.status !== 200 || !r.data || !Array.isArray(r.data.designs)) { dsMsg(serverMsg(r, '목록을 불러오지 못했습니다')); return; }
      renderDesigns(r.data.designs);
    }, function () { dsMsg('서버에 연결하지 못했습니다'); });
  }
  function btn(label, fn, cls) {
    var b = document.createElement('button'); b.type = 'button'; b.textContent = label;
    if (cls) b.className = cls;
    b.addEventListener('click', fn);
    return b;
  }
  function renderDesigns(list) {
    var ul = $('designs-list');
    ul.textContent = '';
    dsMsg(list.length ? '디자인 ' + list.length + '개' : '저장된 디자인이 없습니다. 편집을 시작하면 자동으로 저장됩니다.');
    list.forEach(function (d) {
      if (!d || !DESIGN_KEY_RE.test(d.id || '')) return;
      var li = document.createElement('li');
      li.setAttribute('data-id', d.id);
      if (d.id === srv.designId) li.className = 'cur';
      var src = thumbOf(d), th;
      if (src) {
        th = document.createElement('img'); th.className = 'th'; th.alt = ''; th.loading = 'lazy';
        th.addEventListener('error', function () { var ph = document.createElement('span'); ph.className = 'th'; ph.textContent = '미리보기 없음'; th.replaceWith(ph); });
        th.src = src;
      } else { th = document.createElement('span'); th.className = 'th'; th.textContent = d.mode === 'free' ? '자유 모드' : '미리보기 없음'; }
      var info = document.createElement('div'); info.className = 'info';
      var b = document.createElement('b'); b.textContent = typeof d.name === 'string' && d.name ? d.name : '(이름 없음)';
      var sp = document.createElement('span');
      sp.textContent = '수정 ' + fmtTime(when(d)) + (d.mode === 'template' ? ' · 템플릿 ' + String(d.product_id || '').slice(0, 40) : ' · 자유 모드') + (d.id === srv.designId ? ' · 지금 편집 중' : '');
      info.appendChild(b); info.appendChild(sp);
      var acts = document.createElement('div'); acts.className = 'acts';
      acts.appendChild(btn('열기', function () { openFromList(d); }));
      acts.appendChild(btn('이름 바꾸기', function () { renameUi(li, info, b, d); }));
      acts.appendChild(btn('복제', function () { duplicateDesign(d); }));
      acts.appendChild(btn('버전', function () { showVersions(d); }));
      acts.appendChild(btn('삭제', function () { deleteDesign(d); }, 'danger'));
      li.appendChild(th); li.appendChild(info); li.appendChild(acts);
      ul.appendChild(li);
    });
  }
  function openFromList(d) {
    var go = function () {
      return openServerDesign(d.id).then(function () { $('dlg-designs').close(); toast('디자인을 열었습니다'); }, function (e) { dsMsg(e.userMsg || '열지 못했습니다'); });
    };
    if (srv.dirty) flushSave().then(go); else go();
  }
  function renameUi(li, info, b, d) {
    if (info.querySelector('input')) return;
    var inp = document.createElement('input'); inp.type = 'text'; inp.maxLength = 100; inp.value = b.textContent;
    inp.setAttribute('aria-label', '새 이름');
    var ok = btn('저장', function () {
      var nm = cleanName(inp.value);
      if (!nm) { dsMsg('이름을 입력하세요'); return; }
      var pre = d.id === srv.designId && srv.dirty ? flushSave() : Promise.resolve();
      pre.then(function () {
        var rev = d.id === srv.designId && srv.rev != null ? srv.rev : d.rev;
        return api('PUT', '/api/designs/' + encodeURIComponent(d.id), { rev: rev, name: nm });
      }).then(function (r) {
        if (r.status === 200) {
          if (d.id === srv.designId && r.data && r.data.rev != null) srv.rev = r.data.rev;
          toast('이름을 바꿨습니다'); loadDesigns();
        } else if (r.status === 409) { dsMsg('다른 곳에서 수정되어 목록을 새로 불러왔습니다. 다시 시도하세요.'); loadDesigns(); }
        else dsMsg(serverMsg(r, '이름을 바꾸지 못했습니다'));
      }, function () { dsMsg('서버에 연결하지 못했습니다'); });
    });
    info.insertBefore(inp, b); info.insertBefore(ok, b); b.hidden = true;
    inp.focus(); inp.select();
  }
  function duplicateDesign(d) {
    api('GET', '/api/designs/' + encodeURIComponent(d.id)).then(function (r) {
      if (r.status !== 200 || !r.data || !r.data.doc) { dsMsg(serverMsg(r, '복제하지 못했습니다')); return null; }
      return api('POST', '/api/designs', { name: cleanName((r.data.name || d.name || '디자인') + ' 사본'), doc: r.data.doc });
    }).then(function (r) {
      if (!r) return;
      if (r.status === 200 || r.status === 201) { toast('복제했습니다'); loadDesigns(); } else dsMsg(serverMsg(r, '복제하지 못했습니다'));
    }, function () { dsMsg('서버에 연결하지 못했습니다'); });
  }
  function deleteDesign(d) {
    askConfirm('"' + String(d.name || '').slice(0, 60) + '" 디자인을 지울까요? 되돌릴 수 없습니다.', '삭제').then(function (yes) {
      if (!yes) return;
      api('DELETE', '/api/designs/' + encodeURIComponent(d.id)).then(function (r) {
        if (r.status === 200 || r.status === 204) {
          if (d.id === srv.designId) { detachDesign(); persist(); }
          toast('지웠습니다'); loadDesigns();
        } else dsMsg(serverMsg(r, '지우지 못했습니다'));
      }, function () { dsMsg('서버에 연결하지 못했습니다'); });
    });
  }
  function showVersions(d) {
    var box = $('versions'), ul = $('versions-list');
    box.hidden = false; ul.textContent = '';
    $('versions-h').textContent = '버전 — ' + String(d.name || '').slice(0, 60);
    api('GET', '/api/designs/' + encodeURIComponent(d.id) + '/versions').then(function (r) {
      if (r.status !== 200 || !r.data || !Array.isArray(r.data.versions)) { dsMsg(serverMsg(r, '버전을 불러오지 못했습니다')); return; }
      if (!r.data.versions.length) { var e = document.createElement('li'); e.textContent = '남은 버전이 없습니다'; ul.appendChild(e); }
      r.data.versions.forEach(function (v) {
        if (!v || !/^[0-9A-Za-z_-]{1,40}$/.test(String(v.v))) return;
        var li = document.createElement('li');
        li.setAttribute('data-v', String(v.v));
        var sp = document.createElement('span');
        sp.textContent = (v.kind === 'named' ? '★ ' + String(v.name || '').slice(0, 60) : '자동 저장') + ' · ' + fmtTime(v.created != null ? v.created : v.created_at);
        li.appendChild(sp);
        li.appendChild(btn('되돌리기', function () { restoreVersion(d, v); }));
        ul.appendChild(li);
      });
    }, function () { dsMsg('서버에 연결하지 못했습니다'); });
  }
  function restoreVersion(d, v) {
    askConfirm('이 버전(' + fmtTime(v.created != null ? v.created : v.created_at) + ')으로 되돌릴까요? 지금 상태는 자동 저장 버전으로 남습니다.', '되돌리기').then(function (yes) {
      if (!yes) return;
      var pre = d.id === srv.designId && srv.dirty ? flushSave() : Promise.resolve();
      pre.then(function () {
        return api('POST', '/api/designs/' + encodeURIComponent(d.id) + '/versions/' + encodeURIComponent(String(v.v)) + '/restore', {});
      }).then(function (r) {
        if (r.status !== 200) { dsMsg(serverMsg(r, '되돌리지 못했습니다')); return; }
        if (d.id === srv.designId) {
          return openServerDesign(d.id).then(function () { toast('버전으로 되돌렸습니다'); $('dlg-designs').close(); });
        }
        toast('버전으로 되돌렸습니다'); loadDesigns();
      }, function () { dsMsg('서버에 연결하지 못했습니다'); });
    });
  }
  $('my-designs').addEventListener('click', function () {
    if (!srv.on) return;
    $('designs-keep').disabled = !srv.designId && !srv.dirty;
    $('dlg-designs').showModal();
    loadDesigns();
  });
  $('designs-close').addEventListener('click', function () { $('dlg-designs').close(); });
  $('designs-keep').addEventListener('click', function () {
    var nm = cleanName($('designs-vname').value) || ('버전 ' + fmtTime(Date.now()));
    if (!srv.designId && !srv.dirty) { dsMsg('먼저 편집해 저장하세요'); return; }
    var pre = srv.dirty ? flushSave() : Promise.resolve();
    pre.then(function () {
      if (!srv.designId) { dsMsg('먼저 서버에 저장되어야 합니다'); return null; }
      return api('POST', '/api/designs/' + encodeURIComponent(srv.designId) + '/versions', { name: nm });
    }).then(function (r) {
      if (!r) return;
      if (r.status === 200 || r.status === 201) { $('designs-vname').value = ''; toast('버전을 남겼습니다'); showVersions({ id: srv.designId, name: srv.name || nm }); }
      else dsMsg(serverMsg(r, '버전을 남기지 못했습니다'));
    }, function () { dsMsg('서버에 연결하지 못했습니다'); });
  });

  /* ---------- 비로그인 + ?product= : 공개 미리보기만 (D17) ---------- */
  function showGuest(pid) {
    var g = $('guest'), img = $('guest-img');
    return new Promise(function (res) {
      img.hidden = true;
      img.onload = function () {
        g.hidden = false;
        img.hidden = false;
        $('guest-text').textContent = '로그인한 회원만 이 템플릿(' + pid + ')을 편집할 수 있습니다. 지금은 작은 미리보기만 보입니다.';
        var a = $('guest-login');
        if (typeof CFG.loginUrl === 'string' && /^https?:\/\//i.test(CFG.loginUrl)) { a.href = CFG.loginUrl; a.hidden = false; }
        res(true);
      };
      img.onerror = function () { res(false); };
      img.src = API + '/api/templates/' + encodeURIComponent(pid) + '/preview';
    });
  }
  function guestNotFound(pid) {
    $('guest').hidden = false;
    $('guest-img').hidden = true;
    $('guest-text').textContent = '상품 번호 "' + pid + '"의 템플릿을 찾을 수 없습니다.';
  }
  $('guest-close').addEventListener('click', function () { $('guest').hidden = true; });

  /* ---------- 단축키 ---------- */
  document.addEventListener('keydown', function (e) {
    var tag = (e.target && e.target.tagName) || '';
    if (/INPUT|SELECT|TEXTAREA/.test(tag)) return;
    if (document.querySelector('dialog[open]')) return;
    var a = canvas.getActiveObject();
    if (a && a.isEditing) return;
    var mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
    if (mod && k === 'z') { e.preventDefault(); if (e.shiftKey) goto(hi + 1); else { snapNow(); goto(hi - 1); } }
    else if (mod && k === 'y') { e.preventDefault(); goto(hi + 1); }
    else if (mode !== 'free') return;
    else if (mod && k === 'd') { e.preventDefault(); duplicateSelected(); }
    else if (k === 'delete' || k === 'backspace') { if (a) { e.preventDefault(); removeSelected(); } }
    else if (a && k.indexOf('arrow') === 0) {
      e.preventDefault();
      var d = e.shiftKey ? 10 : 1;
      targets().forEach(function (o) {
        if (k === 'arrowleft') o.set('left', o.left - d);
        if (k === 'arrowright') o.set('left', o.left + d);
        if (k === 'arrowup') o.set('top', o.top - d);
        if (k === 'arrowdown') o.set('top', o.top + d);
        o.setCoords();
      });
      canvas.requestRenderAll(); snap();
    }
  });

  /* ---------- 시작 ---------- */
  function welcome() {
    setFreeMode();
    applySize(1080, 1080, true);
    syncPresetSelect();
    return loadFont(DEFAULT_FONT).then(function () {
      var t = new fabric.Textbox('디스 편집기', {
        width: 880, fontSize: 110, fontFamily: DEFAULT_FONT, fontWeight: '900',
        fill: '#17181c', textAlign: 'center', lineHeight: 1.2
      });
      var s = new fabric.Textbox('텍스트·도형·이미지를 추가해 보세요', {
        width: 880, fontSize: 44, fontFamily: DEFAULT_FONT, fontWeight: '400',
        fill: '#6a707c', textAlign: 'center'
      });
      var bar = new fabric.Rect({ width: 160, height: 12, fill: '#2f5bff' });
      lock = true;
      canvas.add(t, s, bar);
      lock = false;
      t.set({ left: 100, top: 400 }); s.set({ left: 100, top: 590 }); bar.set({ left: 460, top: 540 });
      canvas.discardActiveObject();
      canvas.requestRenderAll();
      refreshLayers(); snapNow(true);
    });
  }
  function restoreLocal(local) {
    if (srv.on && local.design_id && DESIGN_KEY_RE.test(local.design_id)) {
      return openServerDesign(local.design_id, local).catch(function () {
        srv.designId = null; srv.rev = null;
        return openDoc(local.doc, { quiet: true });
      });
    }
    return openDoc(local.doc, { quiet: true });
  }
  function startContent() {
    var qs = new URLSearchParams(location.search);
    var pid = qs.get('product'), did = qs.get('design');
    var local = readLocal();
    var fallback = function () {
      return (local ? restoreLocal(local) : Promise.reject()).catch(function () { return welcome(); });
    };
    if (did) {
      if (!srv.on) { notice('design', '저장된 디자인을 열려면 로그인이 필요합니다.'); return fallback(); }
      return openServerDesign(did, local).catch(function (e) { notice('design', e.userMsg || '디자인을 열지 못했습니다'); return fallback(); });
    }
    if (pid !== null) {
      if (!validPid(pid)) { notice('product', '상품 번호 형식이 올바르지 않습니다.'); return fallback(); }
      if (local && local.doc && local.doc.mode === 'template' && local.doc.product_id === pid && (!srv.on || local.design_id)) {
        return restoreLocal(local).catch(function () { return welcome(); });
      }
      var hasSample = SAMPLES.some(function (s) { return sampleProduct(s) === pid; });
      /* 비로그인: 서버의 공개 미리보기만. 미리보기가 없고 묶인 샘플이 있으면(서버 없는 시험용) 샘플 템플릿 */
      var pre = !srv.on && SERVER ? showGuest(pid) : Promise.resolve(false);
      return pre.then(function (shown) {
        if (shown) return fallback();
        if (!srv.on && !hasSample) { if (SERVER) guestNotFound(pid); return fallback(); }
        return openProduct(pid);
      });
    }
    return fallback();
  }
  function openProduct(pid) {
    return getTemplate(pid, null).then(openTemplate).then(function () {
      persist();
      toast('템플릿 ' + pid + '을(를) 열었습니다. 표시된 칸만 바꿀 수 있습니다');
    }, function (e) {
      notice('product', (e && e.userMsg) || '템플릿을 불러오지 못했습니다.');
      var local = readLocal();
      return (local ? restoreLocal(local) : Promise.reject()).catch(function () { return welcome(); });
    });
  }
  syncPresetSelect();
  updateUndo();
  setModeUi();
  var ready = initFonts().then(initServer).then(startContent).catch(function (e) { console.error(e); return welcome(); })
    .then(function () { syncPanel(); refreshLayers(); updateUndo(); document.body.setAttribute('data-ready', '1'); });

  window.__ds = {
    canvas: canvas,
    ready: ready,
    getSize: function () { return { w: W, h: H, zoom: zoom }; },
    getMode: function () { return mode; },
    getEdits: getEdits,
    getEditIssues: getEditIssues,
    getSpec: getSpec,
    getDoc: currentDoc,
    setTemplateText: function (n, v) { if (mode === 'template' && tpl && tpl.objs[n]) { var r = setTplText(n, v); snap(); return r.value; } return null; },
    flushSave: function () { return flushSave(); },
    histInfo: function () { return { n: hist.length, chars: histChars, pool: poolById.size, hi: hi }; },
    server: function () { return { on: srv.on, designId: srv.designId, rev: srv.rev, dirty: srv.dirty, conflict: !!srv.conflict }; }
  };
})();
