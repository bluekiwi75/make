/* 디스(DS) 편집기 - Fabric.js v6 기반 경량 웹 편집기
   - 자유 모드: 지금까지의 편집기 그대로(브라우저 안에서만, PNG 저장, 인쇄 발급 불가)
   - 템플릿 모드(D13 1단계, PLAN A25): 지정된 글자 칸의 "내용"만 폼으로 바꾸고, 편집 명세 v1(PLAN 2.1)을 만든다
   - 서버(PLAN A24, A26): 로그인 회원(ds_csrf 쿠키가 있을 때)만 템플릿을 받아 오고 디자인을 자동 저장한다.
   - 그림 칸(PLAN A27): 로그인 회원이 고른 그림은 /api/assets로 올리고 asset_id로만 명세·저장에 넣는다(data: 주소 없음).
   - 발급(PLAN A28): 확인 창 -> POST /api/jobs -> 상태 조회(서버가 주는 poll_after_sec 간격) -> 다운로드 확인 화면(/d/…) 링크.
   - 서버 값(wave5-Q): 한도는 /api/me의 limits(비로그인 템플릿 모드는 /api/config), 그림 권리 확인은 me.rights + POST /api/rights,
     내 작업함은 GET /api/jobs. config.js의 같은 값은 서버가 주지 않을 때의 기본값이다.
   - 자유 모드 그림(PLAN A41, D28): 로그인 회원의 JPG·PNG는 /api/assets로 올리고 저장 문서에는 그림 주소(asset_id)만 넣는다.
     못 올린 그림(GIF·WEBP, 실패, 한도)이 있으면 그 디자인은 브라우저에만 보관하고 이유를 보인다.
     비로그인이면 서버를 부르지 않는다(?product= 가 있을 때 공개 미리보기 한 장만 예외).
   화면에 넣는 모든 글자는 textContent로만 넣는다(innerHTML 금지). */
(function () {
  'use strict';

  /* ---------- 설정 (config.js가 없으면 이 기본값) ---------- */
  var CFG = Object.assign({
    apiBase: '', useServer: true, loginUrl: null, fontCss: null,
    autosaveDelayMs: 5000, autosaveMaxMs: 30000, retryMs: 15000,
    imageMaxBytes: 20000000, imageMaxPixels: 50000000, imageMaxSide: 10000,
    textMaxLen: 200, historyMax: 60, historyMaxChars: 30000000,
    termsVersion: 'draft-0', termsText: null, termsUrl: null, contactUrl: null, pollMs: 5000, uploadTimeoutMs: 180000,
    minUploadPpi: 150, bleedChoices: [0, 1, 2, 3], bleedMaxMm: 3, sizeMinPct: 10, sizeMaxPct: 2000, sizeMaxLongMm: 5000,
    pageMaxMm: 5000, marksSlugMm: 5, rightsVersion: 'draft-0', designMaxBytes: 2000000, designMaxAssets: 20, freeUpload: true,
    previewPollMs: 1000, previewSlowSec: 20, previewTimeoutSec: 180, ackOverlapText: null, ackColorText: null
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
  var FONTS = [{ name: '노토 산스', family: DEFAULT_FONT, google: 'Noto+Sans+KR:wght@400;700;900' }];   // 자유 모드 글꼴 선택 목록
  /* 글꼴 대응표 (fonts.json version 2, 서버 렌더와 같은 표. 형식은 docs/notes/wave5-E.md). 파일을 못 읽으면 이 기본 표 */
  var FONT_TABLE = {
    weights: [[/Thin|Hairline|Light/i, 300], [/Black|Heavy|ExtraB|Ultra/i, 900], [/SemiB|DemiB|Demi/i, 600], [/Bold|-B$|_B$/i, 700], [/Medium/i, 500]],
    defWeight: 400, boldMin: 600,
    fonts: [{ id: 'noto-sans-kr', family: DEFAULT_FONT, res: [/NotoSansCJK|NotoSansKR|Noto Sans CJK|Noto Sans KR/i], server: true, ttfR: true, ttfB: true, adj: 1 }],
    fallback: 'noto-sans-kr'
  };
  /* 서버 규칙과 같은 형식 (tools/ds_spec.py) */
  var PID_RE = /^[0-9A-Za-z][0-9A-Za-z_.-]{0,39}$/;
  var ASSET_ID_RE = /^A[0-9A-Za-z]{8,40}$/;
  var TERMS_RE = /^[0-9A-Za-z._-]{1,20}$/;               // 약관·권리 확인 문구 판 (ds_queue TERMS_RE)
  var DESIGN_ID_RE = /^D[0-9A-Za-z]{8,40}$/;            // 편집 명세에 넣을 수 있는 디자인 번호
  var DESIGN_KEY_RE = /^[A-Za-z0-9_-]{1,64}$/;          // 서버 주소에 쓸 수 있는 디자인 번호
  var TPL_SRC_RE = /^assets\/(?:[A-Za-z0-9_-]{1,64}\/)?[A-Za-z0-9_-]{1,64}\.(?:png|jpe?g)$/;
  var BIDI_RE = /[\u202A-\u202E\u2066-\u2069\u200E\u200F]/g;
  var FIT_MIN = 0.6, FIT_TOL = 1.02;                    // render_job.py: 최대 60%까지 줄이고 2% 넘으면 넘침
  var ALIGN_KO = { left: '왼쪽', center: '가운데', right: '오른쪽' };
  var CLOSED_MSG = '이 상품은 편집 칸을 준비 중입니다. 운영자 확인이 끝나면 글자를 바꾸고 인쇄 파일을 만들 수 있습니다. 지금은 원본 모양만 볼 수 있습니다.';

  var $ = function (id) { return document.getElementById(id); };
  var W = 1080, H = 1080, zoom = 1;
  var mode = 'free', tpl = null;

  fabric.FabricObject.customProperties = ['dsName', 'dsAssetId'];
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

  /* ---------- 서버 한도 (wave5-Q: /api/me·/api/config의 limits). 없거나 형식이 틀린 값은 config.js 값을 그대로 쓴다 ---------- */
  var LIMIT_MAP = {
    bleed_max_mm: ['bleedMaxMm', 0], size_min_pct: ['sizeMinPct', 0], size_max_pct: ['sizeMaxPct', 1], size_max_long_mm: ['sizeMaxLongMm', 1],
    page_max_mm: ['pageMaxMm', 1], marks_slug_mm: ['marksSlugMm', 0], max_text_len: ['textMaxLen', 1], image_max_bytes: ['imageMaxBytes', 1],
    image_max_pixels: ['imageMaxPixels', 1], image_max_side: ['imageMaxSide', 1], design_max_bytes: ['designMaxBytes', 1],
    design_max_assets: ['designMaxAssets', 1]
  };
  var limitsFrom = 'config';     // 'server' | 'public' | 'config'
  function applyLimits(l, from) {
    if (!l || typeof l !== 'object' || Array.isArray(l)) return false;
    var n = 0;
    Object.keys(LIMIT_MAP).forEach(function (k) {
      var v = l[k], key = LIMIT_MAP[k][0], min = LIMIT_MAP[k][1];
      if (typeof v === 'number' && isFinite(v) && v >= min && v <= 1e12) { CFG[key] = v; n++; }
    });
    if (typeof l.bleed_max_mm === 'number' && isFinite(l.bleed_max_mm) && l.bleed_max_mm >= 0) {
      var top = Math.min(20, Math.floor(l.bleed_max_mm)), ch = [];
      for (var i = 0; i <= top; i++) ch.push(i);
      CFG.bleedChoices = ch;            // 도련 선택지: 0..bleed_max_mm 정수
    }
    if (n) limitsFrom = from || 'server';
    return n > 0;
  }
  var pubCfg = null, pubCfgTried = false;
  /* 비로그인: 템플릿 모드를 열 때 한 번만 공개 설정(GET /api/config)을 받아 한도를 맞춘다 (D17: 그 밖에는 서버를 부르지 않음) */
  function ensurePublicConfig() {
    if (pubCfgTried || !SERVER || srv.on) return Promise.resolve(pubCfg);
    pubCfgTried = true;
    return api('GET', '/api/config').then(function (r) {
      if (r.status === 200 && r.data && typeof r.data === 'object') {
        pubCfg = r.data;
        if (limitsFrom !== 'server') applyLimits(r.data.limits, 'public');
        syncTermsUi();
      }
      return pubCfg;
    }, function () { return null; });
  }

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
  /* 웹 글꼴이 늦게 도착하면(템플릿을 연 뒤) Fabric의 글자 폭 캐시(fabric.cache.charWidthsCache)에 대신 쓰인 글꼴의 폭이 남는다.
     캐시를 비우고 글자 크기·폭(템플릿 칸 맞춤, 고정 글자의 PSD 맞춤·줄바꿈 방지)을 다시 계산한다. */
  function refreshTextLayout() {
    if (fabric.cache && fabric.cache.clearFontCache) fabric.cache.clearFontCache();
    canvas.getObjects().forEach(function (o) {
      if (isText(o)) {
        o.dirty = true;
        if (o.initDimensions) o.initDimensions();
        if (mode === 'template' && tpl && tpl.objs[o.dsName] !== o) fitStatic(o);
      }
    });
    if (mode === 'template') refitAll();
    canvas.requestRenderAll();
    layoutSeq++;
  }
  var layoutSeq = 0;
  /* 지금 캔버스 글자에 쓰인 글꼴 모두를 불러온 뒤 다시 계산(글꼴 CSS가 늦게 붙은 경우) */
  function reloadCanvasFonts() {
    var fams = {};
    fams[DEFAULT_FONT] = 1;
    canvas.getObjects().forEach(function (o) { if (isText(o) && o.fontFamily) fams[o.fontFamily] = 1; });
    return Promise.all(Object.keys(fams).map(loadFont));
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
    var list = FONTS.filter(function (f) { return f.google; }).concat(cssOnly);
    var href = CFG.fontCss || (list.length ? 'https://fonts.googleapis.com/css2?' +
      list.map(function (f) { return 'family=' + f.google; }).join('&') + '&display=swap' : null);
    if (!href) return;
    var l = document.createElement('link'), done = false;
    l.rel = 'stylesheet'; l.href = href;
    var t = setTimeout(function () { if (!done) fontFail(); }, 8000);
    l.onload = function () {
      done = true; clearTimeout(t);
      reloadCanvasFonts().then(function () {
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
      var t = readFontTable(j);
      if (t) FONT_TABLE = t;
      var seen = {};
      var list = (j && Array.isArray(j.fonts) ? j.fonts : []).filter(function (f) {
        return f && typeof f.name === 'string' && /^[A-Za-z0-9 ]{1,40}$/.test(f.family || '') && f.pick !== false &&
          (f.google == null || /^[A-Za-z0-9+:;@,.]{1,80}$/.test(f.google)) && !seen[f.family] && (seen[f.family] = 1);
      }).map(function (f) { return { name: f.name.slice(0, 30), family: f.family, google: f.google || null }; });
      if (list.length) FONTS = list;
      /* 웹 글꼴 CSS에는 선택 목록에 없는 대응표 글꼴(서버 글꼴의 화면용)도 넣는다 */
      (j && Array.isArray(j.fonts) ? j.fonts : []).forEach(function (f) {
        if (f && typeof f.google === 'string' && /^[A-Za-z0-9+:;@,.]{1,80}$/.test(f.google) && /^[A-Za-z0-9 ]{1,40}$/.test(f.family || '') &&
          !FONTS.some(function (x) { return x.family === f.family; })) cssOnly.push({ family: f.family, google: f.google });
      });
      var def = j && j['default'], de = FONT_TABLE.fonts.filter(function (f) { return f.id === def; })[0];
      if (de && FONTS.some(function (f) { return f.family === de.family; })) DEFAULT_FONT = de.family;
      else if (typeof def === 'string' && FONTS.some(function (f) { return f.family === def; })) DEFAULT_FONT = def;   // version 1
    }).catch(function () { /* 파일로 열었거나 fonts.json이 없으면 기본 글꼴 하나 */ }).then(function () {
      fillFontSelect();
      attachFontCss();
      if (document.fonts && document.fonts.addEventListener) document.fonts.addEventListener('loadingdone', debounce(refreshTextLayout, 100));
    });
  }
  var cssOnly = [];
  /* fonts.json version 2 -> 대응표. 형식이 틀린 항목은 빼고, 쓸 수 있는 것이 없으면 null(기본 표 유지) */
  function readFontTable(j) {
    if (!j || j.version !== 2 || !Array.isArray(j.fonts)) return null;
    var re = function (src) {
      if (typeof src !== 'string' || !src || src.length > 80) return null;
      try { return new RegExp(src, 'i'); } catch (e) { return null; }
    };
    var weights = (Array.isArray(j.weight_rules) ? j.weight_rules : []).map(function (w) {
      var r = w && re(w.pattern), n = w && Number(w.weight);
      return r && n >= 100 && n <= 900 ? [r, n] : null;
    }).filter(Boolean);
    var fonts = j.fonts.map(function (f) {
      if (!f || typeof f.id !== 'string' || !/^[a-z0-9-]{1,40}$/.test(f.id) || !/^[A-Za-z0-9 ]{1,40}$/.test(f.family || '')) return null;
      var srv = f.server && typeof f.server === 'object' ? f.server : null;
      var sf = srv && typeof srv.family === 'string' && srv.family;
      var ttf = function (k) { return !!(sf && typeof srv[k] === 'string' && srv[k]); };
      /* width_adjust(선택): 화면 글꼴이 인쇄 글꼴과 다를 때(예: 나눔바른고딕 -> 화면 Nanum Gothic) 템플릿 모드에서 가로 폭에 곱하는 계수 */
      var wa = f.width_adjust;
      return { id: f.id, family: f.family, res: (Array.isArray(f.match) ? f.match : []).map(re).filter(Boolean), server: !!sf,
        ttfR: ttf('regular'), ttfB: ttf('bold'), adj: typeof wa === 'number' && wa >= 0.8 && wa <= 1.25 ? wa : 1 };
    }).filter(Boolean);
    var fb = fonts.filter(function (f) { return f.id === j.fallback && f.server; })[0];
    if (!fonts.length || !fb) return null;
    var dw = Number(j.default_weight), bm = Number(j.bold_min_weight);
    return { weights: weights, defWeight: dw >= 100 && dw <= 900 ? dw : 400, boldMin: bm >= 100 && bm <= 900 ? bm : 600, fonts: fonts, fallback: fb.id };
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
        var aid = assetIdOfSrc(o.src);            // 올린 그림(A41)은 번호를 주소에서 다시 읽는다(파일의 dsAssetId는 믿지 않음)
        if (aid) { o.src = assetPath(aid); o.dsAssetId = aid; } else delete o.dsAssetId;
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
  function decodeImage(file, info) {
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
  }
  function readImage(file, allowed) {
    return checkImageFile(file, allowed || IMG_FREE).then(function (info) { return decodeImage(file, info); });
  }
  function imgFail(e) { toast((e && e.message) || '그림을 읽지 못했습니다'); }

  /* ---------- 자유 모드 그림의 서버 보관 (PLAN A41, D28) ---------- */
  var ASSET_PATH_RE = /\/api\/assets\/(A[0-9A-Za-z]{8,40})\/preview$/;
  function assetPath(id) { return API + '/api/assets/' + encodeURIComponent(id) + '/preview'; }
  /* 캔버스 그림 주소가 이 서버의 업로드 그림 미리보기이면 그 번호 */
  function assetIdOfSrc(s) {
    if (typeof s !== 'string' || /^data:/i.test(s)) return null;
    var u;
    try { u = new URL(s, location.href); } catch (e) { return null; }
    if (u.origin !== API_ORIGIN || u.search || u.hash) return null;
    var m = ASSET_PATH_RE.exec(u.pathname);
    return m && u.pathname === new URL(assetPath(m[1]), location.href).pathname ? m[1] : null;
  }
  function freeAssetIds(json) {
    var ids = {};
    mapImgSrc(JSON.parse(JSON.stringify(json || {})), function (s) { var id = assetIdOfSrc(s); if (id) ids[id] = 1; return s; });
    return Object.keys(ids);
  }
  var freeLocalWhy = null;            // 이 디자인을 브라우저에만 두는 이유(마지막)
  var dataAsset = new Map();          // data: 주소 -> 올린 asset_id (저장 직전 변환용, 같은 그림을 두 번 올리지 않음)
  var dataFail = new Map();           // data: 주소 -> 다시 시도하지 않을 실패 이유
  var migrateAsked = false;           // 저장 직전 변환 때 권리 확인을 이번 창에서 이미 물었음
  function freeKeepLocal(why) {
    freeLocalWhy = why;
    notice('freeimg', why ? why + ' 그래서 이 디자인은 이 브라우저에만 보관됩니다. 다른 기기에서는 열 수 없고 브라우저 기록을 지우면 사라집니다. ' +
      '"편집 JSON"으로 내려받아 보관하세요.' : null);
  }
  /* 자유 모드에 넣을 그림 -> {src, assetId} 또는 브라우저 보관 {src: data:, local: 이유} */
  function freeImageSrc(file) {
    return checkImageFile(file, IMG_FREE).then(function (info) {
      /* 브라우저 보관. 다시 시도해도 같은 결과일 이유(형식·거부·한도)면 저장 직전 변환도 하지 않게 기억한다 */
      var local = function (why, retry) {
        return decodeImage(file, info).then(function (d) { if (why && !retry) dataFail.set(d, why); return { src: d, local: why }; });
      };
      if (!srv.on || !SERVER) return local(null);
      if (CFG.freeUpload === false) return local('설정에서 자유 모드 그림 올리기가 꺼져 있습니다.');
      if (IMG_TPL.indexOf(info.type) < 0) return local(typeNames([info.type]) + ' 그림은 서버에 올릴 수 없습니다(JPG·PNG만).');
      var have = freeAssetIds(canvas.toJSON()).length;
      if (have >= CFG.designMaxAssets) return local('디자인 하나에 서버 그림은 ' + CFG.designMaxAssets + '장까지입니다.');
      var go = rightsOk() ? Promise.resolve(true) : askRights();
      return go.then(function (ok) {
        if (!ok) { migrateAsked = true; return local('그림 권리 확인을 하지 않아 그림을 서버에 올리지 않았습니다.', true); }
        setStatus('saving', '그림을 올리는 중');
        toast('그림을 올리는 중…');
        return uploadChecked(file, function () {}).then(function (r) {
          if ((r.status === 201 || r.status === 200) && r.data && typeof r.data.asset_id === 'string' && ASSET_ID_RE.test(r.data.asset_id)) {
            var id = r.data.asset_id;
            if (r.data.w > 0 && r.data.h > 0) assetInfo[id] = { w: Number(r.data.w), h: Number(r.data.h) };
            return { src: assetPath(id), assetId: id };
          }
          if (r.status === 401) { loggedOut(); return local('로그인이 만료되어 그림을 서버에 올리지 못했습니다.', true); }
          var transient = r.status >= 500 || r.status === 408 || r.status === 429;
          return local('서버가 그림을 받지 않았습니다: ' + serverMsg(r, '알 수 없는 이유') + '.', transient);
        }, function (e) { return local((e && e.userMsg) || '그림을 서버에 올리지 못했습니다.', !(e && e.rights)); });
      }).then(function (res) {
        if (srv.on) setStatus(srv.dirty ? 'pending' : (srv.designId ? 'saved' : 'idle'));
        return res;
      });
    });
  }
  function fabricFromSrc(res) {
    var opt = CROSS && !/^data:/.test(res.src) ? { crossOrigin: 'use-credentials' } : {};
    return fabric.FabricImage.fromURL(res.src, opt).then(function (fi) {
      fi.dsAssetId = res.assetId || undefined;
      if (res.local) freeKeepLocal(res.local);
      return fi;
    }, function () { throw new Error(res.assetId ? '그림은 올렸지만 미리보기를 불러오지 못했습니다' : '그림을 읽지 못했습니다'); });
  }
  function addImageFile(file) {
    return freeImageSrc(file).then(fabricFromSrc).then(function (fi) {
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
    freeImageSrc(file).then(fabricFromSrc).then(function (fi) {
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
  function dataUrlInfo(u) {
    var m = /^data:(image\/(?:png|jpeg));base64,/.exec(u);
    return m ? m[1] : null;
  }
  /* 저장 직전 변환 (A41): 서버 문서에는 data: 주소를 넣을 수 없으므로(A22) 캔버스의 data: 그림을 올리고 그림 주소로 바꾼다.
     -> {doc} 또는 {local: 이유, retry: 다시 시도할 만한 실패인가} */
  function prepareFreeDoc(doc) {
    var datas = [];
    mapImgSrc(JSON.parse(JSON.stringify(doc.canvas)), function (s) { if (/^data:/i.test(s) && datas.indexOf(s) < 0) datas.push(s); return s; });
    var todo = datas.filter(function (d) { return !dataAsset.has(d); });
    var why = null;
    todo.forEach(function (d) {
      if (why) return;
      if (dataFail.has(d)) why = dataFail.get(d);
      else if (!dataUrlInfo(d)) why = 'GIF·WEBP 그림은 서버에 올릴 수 없습니다(JPG·PNG만).';
    });
    if (!why && CFG.freeUpload === false) why = '설정에서 자유 모드 그림 올리기가 꺼져 있습니다.';
    if (why) return Promise.resolve({ local: why });
    var pre = Promise.resolve(true);
    if (todo.length && !rightsOk()) {
      if (migrateAsked) return Promise.resolve({ local: '그림 권리 확인을 하지 않아 그림을 서버에 올리지 않았습니다.' });
      migrateAsked = true;
      pre = askRights();
    }
    return pre.then(function (ok) {
      if (!ok) return { local: '그림 권리 확인을 하지 않아 그림을 서버에 올리지 않았습니다.' };
      return todo.reduce(function (p, d) {
        return p.then(function (res) {
          if (res) return res;
          return uploadChecked(dataUrlToBlob(d), function () {}).then(function (r) {
            if ((r.status === 201 || r.status === 200) && r.data && typeof r.data.asset_id === 'string' && ASSET_ID_RE.test(r.data.asset_id)) {
              dataAsset.set(d, r.data.asset_id); return null;
            }
            if (r.status === 401) { loggedOut(); return { local: '로그인이 만료되었습니다.' }; }
            var w = '서버가 그림을 받지 않았습니다: ' + serverMsg(r, '알 수 없는 이유') + '.';
            if (r.status >= 400 && r.status < 500 && r.status !== 408 && r.status !== 429) { dataFail.set(d, w); return { local: w }; }
            return { local: w, retry: true };
          }, function (e) { return { local: (e && e.userMsg) || '그림을 서버에 올리지 못했습니다.', retry: !(e && e.rights) }; });
        });
      }, Promise.resolve(null)).then(function (res) {
        if (res) return res;
        var out = JSON.parse(JSON.stringify(doc));
        out.canvas = withAssetSrc(out.canvas, true);
        if (freeAssetIds(out.canvas).length > CFG.designMaxAssets) return { local: '디자인 하나에 서버 그림은 ' + CFG.designMaxAssets + '장까지입니다.' };
        return { doc: out };
      });
    });
  }
  /* 캔버스 JSON의 data: 그림을 올린 그림 주소로(올린 것만) 바꾸고 dsAssetId를 맞춘다 */
  function withAssetSrc(json, useUploaded) {
    (function walk(o) {
      if (!o || typeof o !== 'object') return;
      if (Array.isArray(o.objects)) o.objects.forEach(walk);
      if (o.clipPath) walk(o.clipPath);
      ['backgroundImage', 'overlayImage'].forEach(function (k) { if (o[k]) walk(o[k]); });
      if (typeof o.src === 'string') {
        var data = /^data:/i.test(o.src), id = data ? (useUploaded ? dataAsset.get(o.src) : null) : assetIdOfSrc(o.src);
        if (id) { o.src = assetPath(id); o.dsAssetId = id; } else delete o.dsAssetId;
      }
    })(json);
    return json;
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
  /* 원본(PSD·AI) 글꼴 이름 -> 편집기 글꼴/굵기. fonts.json 대응표(서버 렌더와 같은 표)를 따른다.
     printOnly(템플릿 모드): 서버 글꼴이 있는 항목만 쓰고, 맞는 것이 없으면 양쪽 모두 같은 대체 글꼴(fallback).
     ai(템플릿 모드의 AI 글자): 렌더(reportlab)는 TTF 파일이 있어야 그 글꼴로 인쇄하므로, 그 굵기의 TTF(server.regular/bold)가
     없는 항목(예: 노토 산스 — 서버 글꼴이 OTF/TTC)은 렌더처럼 대체 글꼴로 보인다(화면 = 인쇄). PSD 글자는 서버 글꼴 이름만 있으면 됨. */
  function mapFont(name, printOnly, ai) {
    var n = String(name || ''), T = FONT_TABLE, weight = T.defWeight, i;
    for (i = 0; i < T.weights.length; i++) if (T.weights[i][0].test(n)) { weight = T.weights[i][1]; break; }
    var hit = null, bold = weight >= T.boldMin;
    for (i = 0; i < T.fonts.length && !hit; i++) {
      var f = T.fonts[i];
      if ((!printOnly || f.server) && (!ai || (bold ? f.ttfB : f.ttfR)) && f.res.some(function (r) { return r.test(n); })) hit = f;
    }
    var fb = hit || T.fonts.filter(function (f) { return f.id === T.fallback; })[0] || { id: null, family: DEFAULT_FONT };
    return { family: fb.family, weight: String(weight), id: fb.id, bold: bold, substituted: !hit };
  }
  /* 대응표 항목의 화면 폭 보정 계수(width_adjust, 없으면 1) */
  function fontAdj(id) {
    var f = FONT_TABLE.fonts.filter(function (x) { return x.id === id; })[0];
    return f && f.adj ? f.adj : 1;
  }
  function num(v, fb) { v = Number(v); return isFinite(v) ? v : (fb || 0); }
  function color(v) { return typeof v === 'string' && /^(#[0-9a-f]{3,8}|transparent|rgba?\([\d.,\s%]+\))$/i.test(v) ? v : null; }
  function buildLayer(l, printOnly) {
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
      var f = l.font ? mapFont(l.font, printOnly, printOnly && l.cx == null) : { family: DEFAULT_FONT, weight: '700' };
      var adj = printOnly && f.id ? fontAdj(f.id) : 1;
      var o = { width: Math.round(num(l.w) * 1.3) + 10, fontSize: num(l.size, 20), fontFamily: f.family, fontWeight: f.weight, fill: color(l.fill) || '#000000',
        lineHeight: 1, dsName: l.name, opacity: l.op == null ? 1 : num(l.op, 1), charSpacing: num(l.spacing) };
      if (l.cx != null) {   /* PSD: 중심 기준으로 놓고 회전 적용 */
        o.originX = 'center'; o.originY = 'center'; o.left = num(l.cx); o.top = num(l.cy); o.textAlign = 'center'; o.angle = num(l.angle);
        o.width = Math.round(num(l.w) * 1.15) + 12;
      } else { o.left = num(l.x); o.top = num(l.y); o.textAlign = 'left'; }
      if (color(l.stroke) && l.sw) { o.stroke = color(l.stroke); o.strokeWidth = num(l.sw) * 2; o.paintFirst = 'stroke'; o.strokeLineJoin = 'round'; }
      var t = new fabric.Textbox(String(l.text == null ? '' : l.text), o);
      if (color(l.glow) && l.glow_size) t.set('shadow', new fabric.Shadow({ color: color(l.glow), blur: num(l.glow_size) * 1.5, offsetX: 0, offsetY: 0 }));
      if (printOnly) {
        /* 템플릿(인쇄용): 서버 렌더와 같은 규칙. PSD 글자는 렌더(FIT_JS)처럼 원래 크기로 놓고, 글자 칸(레이어 폭)보다 넓을 때만
           최소 FIT_MIN까지 줄인다(키우지 않음). 줄바꿈은 하지 않는다(렌더 white-space:pre). width_adjust는 가로 배율로. */
        t.dsAdj = adj;
        if (l.cx != null) {
          t.dsSize = num(l.size, 20); t.dsLayerW = num(l.w);
          if (l.size) {
            var rad = num(l.angle) * Math.PI / 180;
            t.dsFitW = Math.max(10, (num(l.w) - Math.abs(Math.sin(rad)) * l.size) / Math.max(0.5, Math.cos(rad)));
          }
        }
        fitStatic(t);
      } else if (l.cx != null && l.size) {   /* 자유 모드 샘플: 글꼴이 달라 폭이 어긋나면 원본 글자 폭에 맞춰 크기를 보정(인쇄와 무관) */
        var rad2 = num(l.angle) * Math.PI / 180;
        var target = Math.max(10, (num(l.w) - Math.abs(Math.sin(rad2)) * l.size) / Math.max(0.5, Math.cos(rad2)));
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
    return Promise.resolve(buildLayer(l, !!srcOf));    // srcOf가 있으면 템플릿(인쇄용) 레이어
  }
  function fontsOf(layers, printOnly) {
    var fams = {};
    layers.forEach(function (l) { if (l.kind === 'text') fams[(l.font ? mapFont(l.font, printOnly, printOnly && l.cx == null).family : DEFAULT_FONT)] = 1; });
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
    var pending = d.template === 'pending';
    return { source: 'server', product_id: pid, w: size(d.w, 1000), h: size(d.h, 1000), layers: d.layers.slice(0, 2000),
      editable: pending ? { texts: [], images: [] } : { texts: strs(ed.texts), images: strs(ed.images) }, font_substituted: d.font_substituted === true,
      trim_mm: d.trim_mm, sizes_mm: d.sizes_mm, bleed_default_mm: d.bleed_default_mm,
      template: pending ? 'pending' : (d.template === 'approved' ? 'approved' : null), text_fields: normFields(d.text_fields) };
  }
  /* 칸별 선택 사항(D31, make_catalog 공개본 text_fields): {칸: {align, max_chars}} (목록 [{name, align, max_chars}]도 받음) */
  var ALIGNS = { left: 1, center: 1, right: 1 };
  function normFields(tf) {
    var out = Object.create(null);
    var put = function (n, o) {
      if (typeof n !== 'string' || !n || n.length > 100 || !o || typeof o !== 'object' || Array.isArray(o)) return;
      var f = {};
      if (typeof o.align === 'string' && ALIGNS[o.align] === 1) f.align = o.align;
      var mc = o.max_chars;
      if (typeof mc === 'number' && isFinite(mc) && mc % 1 === 0 && mc > 0) f.max_chars = mc;
      out[n] = f;
    };
    if (Array.isArray(tf)) tf.slice(0, 500).forEach(function (o) { if (o && typeof o === 'object') put(o.name, o); });
    else if (tf && typeof tf === 'object') Object.keys(tf).slice(0, 500).forEach(function (n) { put(n, tf[n]); });
    return out;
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
    var closed = mode === 'template' && tpl && tpl.closed;
    document.body.classList.toggle('tpl-closed', !!closed);
    ['issue', 'preview-print', 'save-spec'].forEach(function (id) {
      var b = $(id); if (!b) return;
      b.disabled = !!closed;
      if (closed) b.setAttribute('aria-describedby', 'tpl-fields'); else b.removeAttribute('aria-describedby');
    });
    if (mode !== 'template') notice('tpl-closed', null);
    applySize(W, H, true);
  }
  function setFreeMode() {
    if (mode === 'free') return;
    canvas.getObjects().forEach(unlockObj);
    mode = 'free'; tpl = null;
    $('tpl-fields').textContent = '';
    $('tpl-boxes').textContent = '';
    notice('subst', null); notice('screenfont', null);
    setModeUi();
    resetHistory();
  }
  /* 템플릿 데이터 t로 캔버스를 다시 만든다 */
  function openTemplate(t) {
    lock = true;
    issueW = null;
    var srcOf = tplSrc(t);
    return Promise.all(fontsOf(t.layers, true).map(loadFont)).then(function () {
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
        texts: [], images: [], objs: {}, orig: {}, origImg: {}, base: {}, notes: {}, over: {}, uploading: {}, lowPpi: {},
        fields: t.text_fields || Object.create(null), closed: false };
      list.forEach(function (o) {
        canvas.add(o);
        var n = o.dsName;
        if (isText(o) && t.editable.texts.indexOf(n) >= 0 && seen['t:' + n] === 1) {
          editableObj(o);
          tpl.texts.push(n); tpl.objs[n] = o; tpl.orig[n] = nfc(o.text);
          tpl.base[n] = { fontSize: o.dsSize || o.fontSize, psd: o.originX === 'center', left: o.left, top: o.top, angle: o.angle || 0,
            fitW: o.dsFitW || 0, layerW: o.dsLayerW || 0, adj: o.dsAdj || 1 };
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
      /* D31: 승인 전(pending) 상품이거나 편집 칸이 하나도 없으면 "준비 중" — 편집·미리보기·발급을 막는다 */
      tpl.closed = t.template === 'pending' || (!tpl.texts.length && !tpl.images.length);
      mode = 'template';
      lock = false;
      pvReset();
      setModeUi();
      buildFields();
      syncSlotLocks();
      if (!srv.on) ensurePublicConfig().then(function (c) { if (c && tpl) refitAll(); });
      refitAll();
      canvas.requestRenderAll();
      notice('tpl', bad || failed ? '템플릿 그림 ' + (bad + failed) + '개를 불러오지 못했습니다' + (bad ? ' (허용하지 않는 주소 ' + bad + '개 차단)' : '') + '.' : null);
      /* 대체 글꼴: 변환기 표시(font_substituted) + 편집기가 렌더 규칙으로 다시 본 것(AI 글자의 TTF 없는 글꼴, 예: 노토 산스 -> 나눔고딕) */
      var tl = t.layers.filter(function (l) { return l && l.kind === 'text' && l.font; });
      tpl.fontSubst = t.font_substituted === true || tl.some(function (l) { return mapFont(l.font, true, l.cx == null).substituted; });
      var look = tl.map(function (l) { return mapFont(l.font, true, l.cx == null); }).filter(function (m) { return !m.substituted && fontAdj(m.id) !== 1; });
      notice('subst', tpl.fontSubst ? '이 상품의 원본 글꼴 일부가 대체 글꼴로 표시·인쇄됩니다.' : null);
      notice('screenfont', look.length ? '일부 글자는 화면에서 비슷한 글꼴로 보이고 인쇄는 원래 글꼴로 됩니다(글자 폭은 인쇄에 맞춰 보임).' : null);
      notice('tpl-closed', tpl.closed ? CLOSED_MSG : null);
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
  /* 정렬(D31: 운영자가 칸마다 지정, text_fields.align): 렌더처럼 원래 글자 상자의 왼쪽 끝/가운데/오른쪽 끝을 고정점으로 새 글자를 놓는다.
     지정이 없으면 지금까지처럼 AI는 왼쪽, PSD는 가운데. */
  function fieldAlign(n) {
    var f = tpl && tpl.fields[n];
    return f && f.align ? f.align : null;
  }
  function fieldMax(n) {
    var f = tpl && tpl.fields[n];
    return f && f.max_chars ? Math.min(CFG.textMaxLen, f.max_chars) : null;
  }
  function fieldLen(n, v) {      // ds_spec.validate와 같게: 칸 한도는 줄바꿈을 빼고 센다
    return fieldMax(n) ? cpLen(nfc(v).replace(/\n/g, '')) : cpLen(nfc(v));
  }
  /* 템플릿의 고정(편집 칸이 아닌) 글자: PSD는 렌더 규칙으로 크기를 맞추고, 모두 줄바꿈 없이 한 줄 그대로(Textbox 폭 = 글자 폭) */
  function fitStatic(o) {
    var adj = o.dsAdj || 1, txt = o.text;
    if (o.dsSize && o.dsFitW) {
      var w0 = natWidth(o, txt, o.dsSize) * adj;
      var k = w0 > o.dsFitW ? Math.max(FIT_MIN, o.dsFitW / w0) : 1;
      o.set('fontSize', o.dsSize * k);
    }
    var w = natWidth(o, txt, o.fontSize);
    o.set({ text: txt, width: Math.max(4, w + 2), scaleX: adj });
    o.initDimensions(); o.setCoords(); o.dirty = true;
  }
  function fitText(n) {
    var o = tpl.objs[n], b = tpl.base[n], cur = o.text, adj = b.adj || 1;
    var wO = natWidth(o, tpl.orig[n], b.fontSize);
    var wN = natWidth(o, cur, b.fontSize);
    /* PSD: 렌더(FIT_JS)처럼 원래 크기의 새 글자 폭(화면 보정 포함)을 글자 칸 폭과 비교. AI: 원래 글자 폭과 비교 */
    var ratio = b.psd && b.fitW ? wN * adj / b.fitW : wO > 0 ? wN / wO : (wN > 0 ? Infinity : 1);
    var k = ratio > 1 ? Math.max(FIT_MIN, 1 / ratio) : 1;
    var over = ratio * k > FIT_TOL + 1e-9;
    var al = fieldAlign(n);
    if (al) o.set('textAlign', al);      // 여러 줄이면 렌더처럼 줄마다 같은 기준으로
    if (b.psd) {
      var fs = b.fontSize * k;
      var w = natWidth(o, cur, fs), wd0 = w * adj, lw = b.layerW || wO * adj;
      /* 렌더처럼 원래 글자 상자(레이어 사각형)의 왼쪽·오른쪽 끝을 고정점으로 */
      var sh = al === 'left' ? (wd0 - lw) / 2 : al === 'right' ? (lw - wd0) / 2 : 0;
      var rad = b.angle * Math.PI / 180;
      o.set({ text: cur, fontSize: fs, width: Math.max(4, w + 2), scaleX: adj, left: b.left + sh * Math.cos(rad), top: b.top + sh * Math.sin(rad) });
    } else {
      var wd = wN * k * adj, wOd = wO * adj;
      var x = al === 'center' ? b.left + (wOd - wd) / 2 : al === 'right' ? b.left + wOd - wd : b.left;
      o.set({ text: cur, fontSize: b.fontSize, width: Math.max(4, wN + 2), scaleX: k * adj, left: x });
    }
    o.initDimensions(); o.setCoords(); o.dirty = true;
    /* 넘침 판정은 렌더처럼 정렬과 무관(가장 긴 줄 폭 / 원래 폭). 정렬은 놓는 자리에만 쓰여 겹침 위치가 렌더와 같아진다 */
    tpl.over[n] = over;
    return { ratio: ratio, k: k, over: over, align: al };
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
    var fm = fieldMax(n), max = fm || CFG.textMaxLen;
    li.querySelector('.cnt').textContent = fieldLen(n, o.text) + '/' + max;
    var msg = li.querySelector('.msg');
    msg.className = 'msg';
    li.classList.toggle('over', !!fit.over);
    if (limitHit) { msg.textContent = max + '자까지만 입력할 수 있습니다' + (fm ? '(이 칸의 글자 수 한도, 줄바꿈 제외)' : '') + '. 넘는 글자는 잘렸습니다.'; msg.classList.add('err'); }
    else if (fit.over) { msg.textContent = '글자가 너무 깁니다. 인쇄할 때 60%까지 줄여도 칸을 넘칩니다. 글자를 줄여 주세요.'; msg.classList.add('err'); }
    else if (fit.k < 0.999) { msg.textContent = '칸에 맞추려고 글자 폭을 ' + Math.round(fit.k * 100) + '%로 줄여 넣습니다.'; msg.classList.add('warn'); }
    else msg.textContent = '';
  }
  function setTplText(n, raw) {
    var o = tpl.objs[n];
    var multi = tpl.orig[n].indexOf('\n') >= 0;
    var v = cleanInput(raw, multi), hit = false, fm = fieldMax(n);
    if (cpLen(nfc(v)) > CFG.textMaxLen) { v = Array.from(nfc(v)).slice(0, CFG.textMaxLen).join(''); hit = true; }
    if (fm && fieldLen(n, v) > fm) {      // 칸별 한도(D31 max_chars): 줄바꿈을 빼고 fm자까지만 남긴다
      var cnt = 0, keep = [];
      Array.from(nfc(v)).forEach(function (ch) { if (ch === '\n') { if (cnt < fm) keep.push(ch); } else if (cnt < fm) { keep.push(ch); cnt++; } });
      v = keep.join(''); hit = true;
    }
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
      fh.appendChild(b); fh.appendChild(nm);
      if (fieldAlign(n)) {
        var al = document.createElement('span'); al.className = 'al'; al.textContent = ALIGN_KO[fieldAlign(n)];
        al.title = '인쇄할 때 원래 글자의 ' + ALIGN_KO[fieldAlign(n)] + '을 기준으로 새 글자를 놓습니다';
        fh.appendChild(al);
      }
      fh.appendChild(cnt);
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
      var btn = document.createElement('button'); btn.type = 'button'; btn.textContent = '그림 바꾸기'; btn.className = 'pick';
      btn.addEventListener('click', function () { pickSlotImage(n); });
      btn.addEventListener('focus', function () { selectSlot(n); });
      var rb = document.createElement('button'); rb.type = 'button'; rb.textContent = '원래대로';
      rb.addEventListener('click', function () {
        if (tpl.uploading[n]) return;
        setSlotImage(n, null, null).then(function () { snap(); slotMsg(n, '', slotHelp()); updateSlotPpi(n); syncSlotLocks(); });
      });
      row.appendChild(btn); row.appendChild(rb);
      var prog = document.createElement('progress'); prog.className = 'up'; prog.max = 100; prog.value = 0; prog.hidden = true;
      var msg = document.createElement('p'); msg.className = 'msg';
      msg.textContent = slotHelp();
      var ppi = document.createElement('p'); ppi.className = 'msg ppi'; ppi.hidden = true;
      li.appendChild(fh); li.appendChild(row); li.appendChild(prog); li.appendChild(msg); li.appendChild(ppi);
      ol.appendChild(li);
    });
    if (!no || tpl.closed) {
      var e = document.createElement('li');
      e.className = 'closed';
      e.textContent = CLOSED_MSG;
      ol.appendChild(e);
    }
  }
  var pendingSlot = null;
  $('tpl-img').addEventListener('change', function (e) {
    var f = e.target.files[0], n = pendingSlot;
    e.target.value = ''; pendingSlot = null;
    if (!f || !n || mode !== 'template' || !tpl || !tpl.objs[n]) return;
    if (srv.on) { uploadSlot(n, f); return; }
    /* 비로그인·서버 없음: 화면 미리보기만 (서버에 올리지 않으므로 명세·저장에 들어가지 않음) */
    readImage(f, IMG_TPL).then(function (data) { return setSlotImage(n, data, null); }).then(function () {
      snap();
      slotMsg(n, 'warn', '화면 미리보기만 합니다. 로그인하지 않아 그림을 서버에 올리지 않았으므로 이 그림은 저장·인쇄 명세에 들어가지 않습니다.');
      toast('그림을 바꿨습니다 (칸 채우기)');
    }).catch(function (err) { slotMsg(n, 'err', (err && err.message) || '그림을 읽지 못했습니다'); imgFail(err); });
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
    return Promise.all(jobs).then(function () { lock = false; drawBoxes(); updateAllSlots(); }, function () { lock = false; });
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
      if (tpl.uploading[n]) out.push({ name: n, code: 'uploading', msg: '그림을 올리는 중입니다' });
      else if (o !== tpl.origImg[n] && !o.dsAssetId) out.push({ name: n, code: 'not_uploaded', msg: '업로드되지 않은 그림은 명세에 넣지 않습니다' });
      else if (tpl.lowPpi[n]) out.push({ name: n, code: 'low_ppi', msg: '그림 해상도가 낮습니다 (약 ' + tpl.lowPpi[n] + 'ppi)' });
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
      d.canvas = withAssetSrc(canvas.toJSON(), false);   // 올린 그림은 정해진 주소 모양으로(브라우저 사본의 data: 그림은 그대로)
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
    assetHold = null;
    return dropMissingAssets(san.json).then(function (lost) {
      if (lost && srv.on) assetHold = '서버의 그림 ' + lost + '개를 불러오지 못했습니다. 그 그림이 빠진 채로 서버 디자인을 덮어쓰지 않도록 서버 저장을 멈췄습니다. 새로 고쳐 다시 열어 보세요.';
      notice('assetlost', !lost ? null : srv.on ? assetHold :
        '서버에 올린 그림 ' + lost + '개는 로그인해야 보입니다. 지금은 그 그림을 빼고 열었습니다.');
      var wasTpl = mode === 'template';
      setFreeMode();
      if (!opt.keepHistory || wasTpl) resetHistory();
      return restoreState({ w: size(doc.width, 1080), h: size(doc.height, 1080), json: san.json }).then(function () { snapNow(opt.quiet === true); });
    });
  }
  /* 자유 디자인의 올린 그림(A41)을 미리 불러 보고, 못 불러온 것(비로그인·지워짐)은 빼고 연다 -> 뺀 개수 */
  var assetHold = null;
  function dropMissingAssets(json) {
    var ids = freeAssetIds(json);
    if (!ids.length) return Promise.resolve(0);
    var bad = {};
    var checks = ids.map(function (id) {
      if (!srv.on || !SERVER) { bad[id] = 1; return null; }
      return fabric.util.loadImage(assetPath(id), CROSS ? { crossOrigin: 'use-credentials' } : {}).catch(function () { bad[id] = 1; });
    });
    return Promise.all(checks).then(function () {
      var lost = 0;
      mapImgSrc(json, function (s) { var id = assetIdOfSrc(s); if (id && bad[id]) { lost++; return null; } return s; });
      return lost;
    });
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
      return setSlotImage(im.name, src, im.asset_id).then(function () { return fetchAssetInfo(im.asset_id); }).catch(function () { miss++; });
    });
    return Promise.all(jobs).then(function () {
      updateAllSlots();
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
        return { status: r.status, ok: r.ok, data: j, retryAfter: r.headers.get('Retry-After') };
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
        applyLimits(r.data.limits, 'server');
        syncTermsUi();
        $('my-designs').hidden = false;
        $('my-jobs').hidden = false;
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
    $('my-jobs').hidden = true;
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
    if (assetHold && mode === 'free') { setStatus('blocked', assetHold); persist(); return Promise.resolve(); }
    var doc = currentDoc(), seq = srv.seq;
    var free = doc.mode === 'free';
    /* 자유 모드의 data: 그림은 저장 직전에 올려 그림 주소로 바꾼다(A41). 못 바꾸면 브라우저에만 보관하고 이유를 보인다(D28) */
    var prep = free && hasDataUrl(doc.canvas) ? prepareFreeDoc(doc) : Promise.resolve({ doc: doc });
    setStatus('saving', free && hasDataUrl(doc.canvas) ? '그림을 서버에 올리는 중' : '');
    var stop = {};
    srv.saving = prep.then(function (p) {
      if (!srv.on) throw stop;
      if (p.local) {
        setStatus('blocked', p.local); freeKeepLocal(p.local); persist();
        if (p.retry) scheduleRetry();
        throw stop;
      }
      if (free) freeKeepLocal(null);
      doc = p.doc;
      var bodyLen = JSON.stringify(doc).length;
      if (bodyLen > CFG.designMaxBytes) {
        setStatus('blocked', '디자인이 ' + Math.round(CFG.designMaxBytes / 1e5) / 10 + 'MB를 넘어 서버에 저장할 수 없습니다'); persist(); throw stop;
      }
      return srv.designId ?
        api('PUT', '/api/designs/' + encodeURIComponent(srv.designId), opt.force ? { rev: srv.rev, doc: doc, force: true } : { rev: srv.rev, doc: doc }) :
        api('POST', '/api/designs', { name: defaultName(), doc: doc });
    }).then(function (r) {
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
    }, function (e) {
      if (e === stop) return;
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
    if (!srv.on || !srv.dirty || !srv.designId || srv.conflict || srv.saving || (assetHold && mode === 'free')) return;
    var doc = currentDoc();
    if (doc.mode === 'free' && hasDataUrl(doc.canvas)) {
      doc.canvas = withAssetSrc(doc.canvas, true);          // 이미 올린 그림만 바꿀 수 있다(창을 닫는 중이라 새로 올리지 않음)
      if (hasDataUrl(doc.canvas)) return;
    }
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

  /* ---------- 그림 칸 업로드 (PLAN A27, D20) ---------- */
  function slotHelp() { return 'JPG·PNG, ' + Math.round(CFG.imageMaxBytes / 1e6) + 'MB 이하. 칸을 채우도록 맞춥니다.'; }
  var SLOT_CLOSED = '지금은 서버 설정상 그림 칸을 바꾼 인쇄 파일을 만들 수 없어 그림 바꾸기를 잠갔습니다. 글자 칸은 바꿔서 만들 수 있습니다.';
  var assetInfo = {};              // asset_id -> {w, h} (서버가 다시 인코딩한 인쇄용 사본의 화소 크기)
  var imageEditsClosed = false;    // 서버가 그림 바꾸기 발급을 거부(400 image_edits_closed)한 적이 있음
  function slotLi(n) { return fieldLi(n); }
  function slotMsg(n, kind, text) {
    var li = slotLi(n);
    if (!li) return;
    var m = li.querySelector('.msg:not(.ppi)');
    m.className = 'msg' + (kind ? ' ' + kind : '');
    m.textContent = text || '';
  }
  function slotProgress(n, p) {
    var li = slotLi(n);
    if (!li) return;
    var pr = li.querySelector('progress.up');
    if (p == null) { pr.hidden = true; return; }
    pr.hidden = false; pr.value = Math.round(Math.max(0, Math.min(1, p)) * 100);
  }
  function imagesClosedNow() {
    var v = srv.me ? srv.me.image_edits : undefined;
    return v === false || (imageEditsClosed && v !== true);    // 옛 서버(값 없음)는 400 image_edits_closed를 받은 뒤부터
  }
  /* 서버가 그림 바꾸기 발급을 닫아 두었으면(me.image_edits === false) 그림 칸을 처음부터 잠그고 안내한다 */
  function syncSlotLocks() {
    if (mode !== 'template' || !tpl) return;
    var closed = srv.on && imagesClosedNow();
    tpl.images.forEach(function (n) {
      var li = slotLi(n);
      if (!li) return;
      var b = li.querySelector('button.pick');
      b.disabled = closed;
      b.title = closed ? SLOT_CLOSED : '';
      li.classList.toggle('locked', closed);
      if (tpl.uploading[n]) return;
      var o = tpl.objs[n], m = li.querySelector('.msg:not(.ppi)');
      if (o !== tpl.origImg[n] && o.dsAssetId) slotMsg(n, '', uploadedText(n));
      else if (closed) slotMsg(n, 'warn', SLOT_CLOSED);
      else if (m.textContent === SLOT_CLOSED) slotMsg(n, '', slotHelp());
    });
  }
  function trimMm() {
    var t = tpl && tpl.data && tpl.data.trim_mm;
    return Array.isArray(t) && t.length === 2 && t.every(function (x) { return typeof x === 'number' && isFinite(x) && x > 0; }) ? t : null;
  }
  /* 출력 가로(mm): 발급 창에서 고른 값, 없으면 원본 재단 크기 */
  var issueW = null;
  function outWmm() { var t = trimMm(); return issueW || (t ? t[0] : null); }
  /* 넣은 칸 기준 유효 해상도(ppi). 칸을 채우도록(cover) 맞추므로 짧은 쪽 배율이 기준 */
  function slotPpi(n) {
    var o = tpl.objs[n], orig = tpl.origImg[n];
    if (o === orig || !o.dsAssetId) return null;
    var a = assetInfo[o.dsAssetId], w = outWmm();
    if (!a || !w) return null;
    var k = Math.max(orig.getScaledWidth() / a.w, orig.getScaledHeight() / a.h);   // 템플릿 px / 그림 px
    return 25.4 / (k * (w / W));
  }
  function updateSlotPpi(n) {
    var li = slotLi(n);
    if (!li || !tpl) return;
    var el = li.querySelector('.ppi'), o = tpl.objs[n];
    delete tpl.lowPpi[n];
    el.className = 'msg ppi';
    if (o === tpl.origImg[n] || !o.dsAssetId) { el.hidden = true; el.textContent = ''; return; }
    el.hidden = false;
    var v = slotPpi(n), w = outWmm();
    if (v == null) {
      el.textContent = w ? '그림 크기 정보를 받지 못해 해상도를 계산하지 못했습니다.' : '출력 크기를 알 수 없어 해상도를 계산하지 못했습니다.';
      return;
    }
    var r = Math.round(v), base = ' (출력 가로 ' + fmtMm(w) + 'mm 기준)';
    if (v < CFG.minUploadPpi) {
      tpl.lowPpi[n] = r;
      el.classList.add('warn');
      el.textContent = '해상도가 낮습니다: 이 칸에서 약 ' + r + 'ppi' + base + '. ' + CFG.minUploadPpi +
        'ppi보다 낮으면 인쇄물이 흐리거나 계단처럼 보일 수 있습니다. 더 큰 그림을 쓰거나 출력 크기를 줄여 보세요.';
    } else {
      el.textContent = '이 칸에서 유효 해상도 약 ' + r + 'ppi' + base + '.';
    }
  }
  function updateAllSlots() {
    if (mode !== 'template' || !tpl) return;
    tpl.images.forEach(function (n) {
      updateSlotPpi(n);
      var o = tpl.objs[n];
      if (o !== tpl.origImg[n] && o.dsAssetId && !tpl.uploading[n]) slotMsg(n, '', uploadedText(n));
    });
    syncSlotLocks();
  }
  function uploadedText(n) {
    var a = assetInfo[tpl.objs[n].dsAssetId];
    return '올린 그림' + (a ? ' ' + a.w + '×' + a.h + 'px' : '') + ' · 저장과 인쇄 명세에 들어갑니다.' +
      (imagesClosedNow() ? ' 다만 지금은 서버 설정상 그림을 바꾼 인쇄 파일은 만들 수 없습니다(글자만 바꾼 발급은 가능).' : '');
  }
  function fmtMm(v) { return String(Math.round(v * 10) / 10); }
  function fetchAssetInfo(id) {
    if (assetInfo[id] || !srv.on) return Promise.resolve();
    return api('GET', '/api/assets/' + encodeURIComponent(id)).then(function (r) {
      if (r.status === 200 && r.data && r.data.w > 0 && r.data.h > 0) assetInfo[id] = { w: Number(r.data.w), h: Number(r.data.h) };
    }, function () { /* 해상도 표시만 못 함 */ });
  }
  /* 그림 권리 확인 (D20, wave5-Q): 서버가 회원·문구 판마다 한 번 기록한다(POST /api/rights). 판단은 me.rights.acked.
     me에 rights가 없는 옛 서버면 예전처럼 이 브라우저에서 회원별로 한 번 기억한다. */
  function rightsInfo() { return srv.me && srv.me.rights && typeof srv.me.rights === 'object' && !Array.isArray(srv.me.rights) ? srv.me.rights : null; }
  function rightsKey() { return 'ds-rights-v1:' + (srv.me && srv.me.sub ? srv.me.sub : ''); }
  var rightsMem = false;
  function rightsOk() {
    var ri = rightsInfo();
    if (ri) return ri.required === false || ri.acked === true;
    if (rightsMem) return true;
    try { return !!localStorage.getItem(rightsKey()); } catch (e) { return false; }
  }
  /* 확인할 문구 판: 서버가 정한 판, 없으면 config.js의 rightsVersion */
  function rightsVersion() {
    var ri = rightsInfo();
    if (ri && typeof ri.terms_version === 'string' && TERMS_RE.test(ri.terms_version)) return ri.terms_version;
    var t = srvTerms();
    if (t && typeof t.rights_version === 'string' && TERMS_RE.test(t.rights_version)) return t.rights_version;
    var v = String(CFG.rightsVersion || '');
    return TERMS_RE.test(v) ? v : 'draft-0';
  }
  function rightsForget(d) {
    var ri = rightsInfo();
    if (ri) {
      ri.acked = false;
      if (d && typeof d.terms_version === 'string' && TERMS_RE.test(d.terms_version)) ri.terms_version = d.terms_version;
    } else {
      rightsMem = false;
      try { localStorage.removeItem(rightsKey()); } catch (e) { /* 무시 */ }
    }
  }
  var askRights = (function () {
    var dlg = $('dlg-rights'), resolver = null, busy = false;
    function msg(kind, t) { var m = $('rights-msg'); m.className = 'msg' + (kind ? ' ' + kind : ''); m.textContent = t || ''; }
    function done(v) {
      if (dlg.open) dlg.close();
      var r = resolver; resolver = null; if (r) r(v);
    }
    function sync() { $('rights-yes').disabled = busy || !$('rights-check').checked; $('rights-no').disabled = busy; }
    $('rights-check').addEventListener('change', sync);
    $('rights-yes').addEventListener('click', function () {
      if (!$('rights-check').checked || busy) return;
      var ri = rightsInfo();
      if (!ri) {      // 옛 서버: 이 브라우저에만 기억
        rightsMem = true;
        try { localStorage.setItem(rightsKey(), String(Date.now())); } catch (e) { /* 이번 창에서만 기억 */ }
        done(true); return;
      }
      var ver = rightsVersion();
      busy = true; sync(); msg('', '확인을 기록하는 중…');
      api('POST', '/api/rights', { terms_version: ver }).then(function (r) {
        busy = false;
        var d = r.data || {};
        if (r.status === 200 || r.status === 201) {
          ri.acked = true; ri.acked_version = typeof d.terms_version === 'string' ? d.terms_version : ver;
          if (typeof d.acked_at === 'number') ri.acked_at = d.acked_at;
          msg('', ''); done(true); return;
        }
        if (r.status === 409 && d.code === 'rights_version') {
          rightsForget(d);
          $('rights-check').checked = false; sync();
          $('rights-ver').textContent = '확인 문구 판 ' + rightsVersion();
          msg('warn', '확인 문구가 바뀌었습니다(판 ' + rightsVersion() + '). 문구를 다시 읽고 확인해 주세요.');
          return;
        }
        if (r.status === 401) { loggedOut(); msg('', ''); done(false); toast('로그인이 만료되어 그림을 올릴 수 없습니다'); return; }
        sync();
        msg('err', r.status === 403 ? '보안 확인에 실패했습니다. 페이지를 새로 고친 뒤 다시 시도하세요. (403)' :
          '확인을 기록하지 못했습니다: ' + serverMsg(r, '알 수 없는 이유'));
      }, function () {
        busy = false; sync();
        msg('err', '서버에 연결하지 못해 확인을 기록하지 못했습니다. 다시 시도하세요.');
      });
    });
    $('rights-no').addEventListener('click', function () { if (!busy) done(false); });
    dlg.addEventListener('cancel', function (e) { e.preventDefault(); if (!busy) done(false); });
    return function (note) {
      if (resolver) return Promise.resolve(false);      // 이미 열려 있음
      return new Promise(function (res) {
        resolver = res; busy = false;
        $('rights-check').checked = false; sync();
        $('rights-ver').textContent = '확인 문구 판 ' + rightsVersion();
        $('rights-max').textContent = Math.round(CFG.imageMaxBytes / 1e6) + 'MB';
        msg(note ? 'warn' : '', note || '');
        dlg.showModal();
      });
    };
  })();
  /* 업로드 + 서버가 권리 확인을 요구하면(403 rights_required) 확인 창을 다시 띄우고 한 번 더 */
  function uploadChecked(file, onProgress, retried) {
    return uploadAsset(file, onProgress).then(function (r) {
      if (r.status === 403 && r.data && r.data.code === 'rights_required' && !retried) {
        rightsForget(r.data);
        return askRights('서버에 그림 권리 확인 기록이 없습니다' + (rightsInfo() ? '(문구 판 ' + rightsVersion() + ')' : '') + '. 다시 확인해 주세요.').then(function (ok) {
          if (!ok) { var e = userErr('그림 권리 확인을 하지 않아 그림을 올리지 않았습니다.'); e.rights = true; throw e; }
          return uploadChecked(file, onProgress, true);
        });
      }
      return r;
    });
  }
  function pickSlotImage(n) {
    if (!tpl || !tpl.objs[n] || tpl.uploading[n]) return;
    if (srv.on && imagesClosedNow()) { slotMsg(n, 'warn', SLOT_CLOSED); return; }
    selectSlot(n);
    var go = function () { pendingSlot = n; $('tpl-img').click(); };
    if (srv.on && !rightsOk()) { askRights().then(function (ok) { if (ok) go(); }); return; }
    go();
  }
  function uploadAsset(file, onProgress) {
    return new Promise(function (res, rej) {
      var x = new XMLHttpRequest();
      x.open('POST', API + '/api/assets');
      x.withCredentials = CROSS;
      x.timeout = CFG.uploadTimeoutMs;
      x.setRequestHeader('Accept', 'application/json');
      x.setRequestHeader('Content-Type', /^image\/(png|jpeg)$/.test(file.type) ? file.type : 'application/octet-stream');
      x.setRequestHeader('X-CSRF-Token', srv.csrf || cookie('ds_csrf'));
      x.upload.onprogress = function (e) { if (e.lengthComputable && e.total) onProgress(e.loaded / e.total); };
      x.upload.onload = function () { onProgress(1); };
      x.onload = function () {
        var j = null;
        try { j = x.responseText ? JSON.parse(x.responseText) : null; } catch (e) { j = null; }
        res({ status: x.status, data: j });
      };
      x.onerror = function () { rej(userErr('네트워크 오류로 그림을 올리지 못했습니다. 연결을 확인하고 다시 시도하세요.')); };
      x.ontimeout = function () { rej(userErr('그림을 올리는 시간이 너무 오래 걸려 멈췄습니다. 다시 시도하세요.')); };
      x.send(file);
    });
  }
  function uploadSlot(n, f) {
    if (!rightsOk()) { askRights().then(function (ok) { if (ok) uploadSlot(n, f); }); return; }
    tpl.uploading[n] = true;
    slotMsg(n, '', '그림 확인 중…');
    var t = tpl;
    checkImageFile(f, IMG_TPL).then(function () {
      slotProgress(n, 0);
      slotMsg(n, '', '올리는 중… 0%');
      return uploadChecked(f, function (p) {
        slotProgress(n, p);
        slotMsg(n, '', p >= 1 ? '서버에서 그림을 확인하는 중…' : '올리는 중… ' + Math.round(p * 100) + '%');
      });
    }, function (e) { throw userErr(e.message || '그림을 읽지 못했습니다'); }).then(function (r) {
      if ((r.status === 201 || r.status === 200) && r.data && typeof r.data.asset_id === 'string' && ASSET_ID_RE.test(r.data.asset_id)) {
        var id = r.data.asset_id;
        if (r.data.w > 0 && r.data.h > 0) assetInfo[id] = { w: Number(r.data.w), h: Number(r.data.h) };
        if (t !== tpl) return;   // 그 사이 다른 템플릿을 열었음
        return setSlotImage(n, assetPreview(id), id).then(function () {
          tpl.uploading[n] = false;
          snap();
          slotMsg(n, '', uploadedText(n));
          updateSlotPpi(n);
          toast('그림을 올리고 칸에 넣었습니다');
        }, function () { throw userErr('그림은 올렸지만 미리보기를 불러오지 못했습니다. 다시 시도하세요.'); });
      }
      if (r.status === 401) { loggedOut(); throw userErr('로그인이 만료되어 그림을 올리지 못했습니다. 다시 로그인해 주세요.'); }
      if (r.status === 403) throw userErr('보안 확인에 실패해 그림을 올리지 못했습니다. 페이지를 새로 고친 뒤 다시 시도하세요. (403)');
      throw userErr('서버가 그림을 받지 않았습니다: ' + serverMsg(r, '알 수 없는 이유'));
    }).catch(function (e) {
      if (t !== tpl) return;
      slotMsg(n, 'err', (e && e.userMsg) || '그림을 올리지 못했습니다');
      toast((e && e.userMsg) || '그림을 올리지 못했습니다');
    }).then(function () {
      if (t !== tpl) return;
      tpl.uploading[n] = false;
      slotProgress(n, null);
    });
  }

  /* ---------- 발급 화면 (PLAN A28) ---------- */
  var JOB_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
  var DL_RE = /^\/d\/[A-Za-z0-9_.-]{8,600}$/;
  var TERMINAL = { ready: 1, downloaded: 1, expired: 1, failed: 1, hold: 1 };
  var STATE_KO = { queued: '대기 중', rendering: '만드는 중', reissue_queued: '재발급 준비 중', ready: '완료', downloaded: '완료 (받은 적 있음)',
    expired: '기간 지남', failed: '만들지 못함', hold: '보류됨' };
  var iss = { job: null, timer: null, spec: null, busy: false };
  function safeLink(u) {
    if (typeof u !== 'string') return null;
    if (/^https:\/\/[^\s"'<>\\]+$/i.test(u)) return u;
    if (/^\/(?!\/)[^\s"'<>\\]*$/.test(u)) return u;
    return null;
  }
  function pane(name) {
    ['iss-form', 'iss-job', 'iss-stop'].forEach(function (id) { $(id).hidden = id !== name; });
  }
  function linkBtn(label, href, primary) {
    var a = document.createElement('a');
    a.className = 'btn' + (primary ? '' : ' sub'); a.textContent = label; a.href = href;
    a.target = '_blank'; a.rel = 'noopener noreferrer';
    return a;
  }
  function contactAction() {
    var u = safeLink(CFG.contactUrl);
    return u ? linkBtn('문의하기', u, false) : null;
  }
  function mkLi(text, cls) { var e = document.createElement('li'); e.textContent = text; if (cls) e.className = cls; return e; }
  function stopScreen(title, text, actions) {
    stopPolling();
    $('stop-title').textContent = title;
    $('stop-text').textContent = text || '';
    var box = $('stop-actions'); box.textContent = '';
    (actions || []).forEach(function (a) { if (a) box.appendChild(a); });
    box.hidden = !box.children.length;
    pane('iss-stop');
    var d = $('dlg-issue'); if (!d.open) d.showModal();
  }
  function closeIssue() { stopPolling(); var d = $('dlg-issue'); if (d.open) d.close(); }
  $('iss-close').addEventListener('click', closeIssue);
  $('iss-cancel').addEventListener('click', closeIssue);
  $('dlg-issue').addEventListener('close', function () { stopPolling(); pvStop(); });

  /* 규격 목록: 카탈로그 sizes_mm + 직접 입력 (세로는 원본 비율, D12) */
  function sizeOptions() {
    var t = trimMm(), out = [], seen = {};
    if (!t) return out;
    var add = function (w, label) { var k = fmtMm(w); if (seen[k]) return; seen[k] = 1; out.push({ w: w, label: label }); };
    add(t[0], '원본 크기 ' + fmtMm(t[0]) + ' × ' + fmtMm(t[1]) + ' mm');
    (Array.isArray(tpl.data.sizes_mm) ? tpl.data.sizes_mm : []).slice(0, 30).forEach(function (s) {
      if (Array.isArray(s) && typeof s[0] === 'number' && s[0] > 0) add(s[0], fmtMm(s[0]) + ' × ' + fmtMm(s[0] * t[1] / t[0]) + ' mm');
    });
    return out;
  }
  function bleedDefault() {
    var b = tpl.data.bleed_default_mm;
    return typeof b === 'number' && b >= 0 && b <= CFG.bleedMaxMm ? b : 0;
  }
  function sizeCheck() {
    var t = trimMm();
    if (!t) return { ok: true, w: null };
    var custom = $('iss-size').value === 'custom';
    var w = custom ? parseFloat($('iss-w').value) : parseFloat($('iss-size').value);
    var h = w * t[1] / t[0];
    $('iss-hout').textContent = w > 0 ? fmtMm(h) : '-';
    var lo = t[0] * CFG.sizeMinPct / 100, hi = t[0] * CFG.sizeMaxPct / 100;
    var extra = 2 * Number($('iss-bleed').value || 0) + ($('iss-marks').checked ? 2 * CFG.marksSlugMm : 0);
    var longSide = Math.max(w, h), maxLong = Math.min(CFG.sizeMaxLongMm, CFG.pageMaxMm - extra);
    if (!(w > 0) || !isFinite(w)) return { ok: false, msg: '가로 크기(mm)를 입력하세요.' };
    if (w < lo - 1e-6 || w > hi + 1e-6) return { ok: false, msg: '가로는 ' + fmtMm(lo) + '~' + fmtMm(hi) + 'mm 사이로 고를 수 있습니다.' };
    if (longSide > maxLong + 1e-6) return { ok: false, msg: '긴 변이 ' + fmtMm(maxLong) + 'mm를 넘어 한 장의 PDF로 만들 수 없습니다' + (extra ? ' (도련·재단선 여백 포함)' : '') + '.' };
    return { ok: true, w: Math.round(w * 1000) / 1000, h: h };
  }
  /* 약관 판(D40, wave8-Q): 서버가 /api/me(비로그인은 /api/config)의 terms{version, rights_version, required, ready}로 알려 주면 그 값을 쓴다.
     서버가 주지 않는 옛 서버면 config.js termsVersion(예전 동작). 409 terms_changed로 받은 새 판은 termsBump에 두어 옛 서버에서도 다시 보낸다. */
  var termsBump = null;
  function srvTerms() {
    var t = srv.me && srv.on ? srv.me.terms : (pubCfg ? pubCfg.terms : null);
    return t && typeof t === 'object' && !Array.isArray(t) ? t : null;
  }
  function termsVer() {
    var t = srvTerms();
    if (t && typeof t.version === 'string' && TERMS_RE.test(t.version)) return t.version;
    if (termsBump) return termsBump;
    return String(CFG.termsVersion == null ? '' : CFG.termsVersion).trim();
  }
  /* 서버가 "약관이 아직 확정되지 않음"(ready:false)을 알리면 발급 단추 대신 "약관 준비 중". 편집·저장·미리보기는 그대로 */
  function termsWait() { var t = srvTerms(); return !!(t && t.ready === false); }
  function syncTermsUi() {
    var w = termsWait();
    $('issue').hidden = w;
    $('terms-wait').hidden = !w;
  }
  $('terms-wait').addEventListener('click', function () { openIssue(); });
  function issueSpec() {
    if (mode !== 'template' || !tpl) return null;
    var s = getSpec(), sc = sizeCheck();
    if (sc.w) s.size = { w_mm: sc.w };
    s.print = { bleed_mm: Number($('iss-bleed').value || 0), marks: !!$('iss-marks').checked };
    var tv = termsVer();
    if (tv) s.terms_version = tv;      // 빈 값이면 키를 뺀다 (wave5-Q 4번)
    return s;
  }
  function renderSummary() {
    var ul = $('iss-summary'); ul.textContent = '';
    var ed = getEdits();
    $('iss-pid').textContent = '· 상품 ' + tpl.product_id;
    ed.texts.forEach(function (t) {
      var v = t.text.replace(/\s+/g, ' ');
      ul.appendChild(mkLi('글자 "' + t.name + '" → "' + (cpLen(v) > 60 ? Array.from(v).slice(0, 60).join('') + '…' : v) + '"'));
    });
    ed.images.forEach(function (im) {
      var a = assetInfo[im.asset_id], low = tpl.lowPpi[im.name];
      ul.appendChild(mkLi('그림 "' + im.name + '" → 올린 그림' + (a ? ' ' + a.w + '×' + a.h + 'px' : '') +
        (low ? ' · 해상도 약 ' + low + 'ppi (' + CFG.minUploadPpi + 'ppi 미만, 흐리게 인쇄될 수 있음)' : ''), low ? 'warn' : ''));
    });
    getEditIssues().forEach(function (i) {
      if (i.code === 'not_uploaded') ul.appendChild(mkLi('그림 "' + i.name + '": 서버에 올리지 않은 그림이라 원본 그림으로 만듭니다.', 'warn'));
      if (i.code === 'overflow') ul.appendChild(mkLi('글자 "' + i.name + '": 칸을 넘칩니다. 글자를 줄여야 만들 수 있습니다.', 'err'));
      if (i.code === 'uploading') ul.appendChild(mkLi('그림 "' + i.name + '": 아직 올리는 중입니다.', 'err'));
    });
    if (!ed.texts.length && !ed.images.length) ul.appendChild(mkLi('바꾼 칸이 없습니다. 원본 그대로 만듭니다.'));
  }
  function renderNotes() {
    var ul = $('iss-notes'); ul.textContent = '';
    ul.appendChild(mkLi('화면의 색은 모니터에 따라 실제 인쇄물과 다르게 보일 수 있습니다.'));
    ul.appendChild(mkLi('자동 검사는 참고용이며 인쇄소의 파일 확인을 대신하지 않습니다. 인쇄 전에 인쇄소에서 파일을 확인받으세요.'));
    ul.appendChild(mkLi('완료되면 다운로드 확인 화면에서 받습니다. 받을 수 있는 기간과 횟수는 완료 화면에 표시됩니다.'));
    if (tpl.fontSubst || tpl.data.font_substituted) ul.appendChild(mkLi('이 상품의 원본 글꼴 일부가 대체 글꼴로 인쇄됩니다.', 'warn'));
    if (fontsFailed) ul.appendChild(mkLi('웹 글꼴을 불러오지 못해 편집기 화면의 글자 모양이 인쇄 결과와 다를 수 있습니다.', 'warn'));
    if (!trimMm()) ul.appendChild(mkLi('이 상품은 크기 정보가 없어 원본 크기로만 만들 수 있습니다.'));
  }
  function renderQuota() {
    var me = srv.me || {}, qd = me.quota, el = $('iss-quota'), tier = $('iss-tier');
    tier.className = 'msg'; tier.textContent = '';
    if (me.can_issue === false) {
      el.textContent = '';
      tier.classList.add('err');
      tier.textContent = '지금 회원 등급' + (typeof me.tier === 'string' ? '(' + me.tier.slice(0, 20) + ')' : '') +
        '으로는 인쇄 파일을 만들 수 없습니다. 편집과 저장은 계속할 수 있습니다.';
      return { block: true, hideSubmit: true };
    }
    if (termsWait()) {
      el.textContent = '';
      tier.classList.add('err');
      tier.textContent = '약관 준비 중: 약관이 아직 확정되지 않아 지금은 인쇄 파일을 만들 수 없습니다. 편집·저장·인쇄 결과 미리보기는 계속할 수 있습니다.';
      return { block: true, hideSubmit: true, termsWait: true };
    }
    if (qd && typeof qd === 'object') {
      el.textContent = '이번 달 남은 발급 ' + qd.month_left + '건 (한도 ' + qd.month_limit + '건) · 오늘 남은 발급 ' + qd.day_left + '건 (한도 ' + qd.day_limit + '건)';
      if (qd.month_left <= 0 || qd.day_left <= 0) {
        tier.classList.add('err');
        tier.textContent = qd.month_left <= 0 ? '이번 달 발급 한도를 모두 썼습니다.' : '오늘 발급 한도를 모두 썼습니다. 내일 다시 만들 수 있습니다.';
        return { block: true };
      }
    } else el.textContent = '남은 발급 건수를 확인하지 못했습니다. 요청하면 서버가 한도를 확인합니다.';
    if (me.terms_required === true && !termsVer()) {
      tier.classList.add('err');
      tier.textContent = '약관 판이 설정되지 않아 지금은 인쇄 파일을 만들 수 없습니다. 운영자에게 문의해 주세요.';
      return { block: true };
    }
    if (me.tier_fresh === false) tier.textContent = '만들기를 누르면 회원 등급을 다시 확인해야 할 수 있습니다.';
    return { block: false };
  }
  var formState = { block: false };
  function refreshSubmit() {
    if (!tpl) return;
    var sc = sizeCheck(), msg = $('iss-size-msg');
    msg.className = 'msg' + (sc.ok ? '' : ' err'); msg.textContent = sc.ok ? '' : sc.msg;
    if (sc.ok && sc.w && sc.w !== issueW) { issueW = sc.w; updateAllSlots(); renderSummary(); }
    var issues = getEditIssues().filter(function (i) { return i.code === 'overflow' || i.code === 'uploading'; });
    pvRender();
    var b = $('iss-submit');
    b.hidden = !!formState.hideSubmit;
    $('iss-terms-wait').hidden = !formState.termsWait;
    b.disabled = iss.busy || formState.block || !sc.ok || issues.length > 0 || !$('iss-agree').checked || !pvOk();
  }
  ['iss-size', 'iss-w', 'iss-bleed', 'iss-marks', 'iss-agree', 'pv-ack-overlap', 'pv-ack-color'].forEach(function (id) {
    $(id).addEventListener(id === 'iss-w' ? 'input' : 'change', function () {
      if (id === 'iss-size') {
        var c = $('iss-size').value === 'custom';
        $('iss-custom').hidden = !c;
        if (c && !$('iss-w').value) $('iss-w').value = fmtMm(outWmm() || 0);
      }
      refreshSubmit();
    });
  });
  /* ---------- 인쇄 결과 미리보기 (A40, D30) ----------
     POST /api/previews(편집 명세 v1, 발급 건수에 세지 않음) -> {id, status} -> GET /api/previews/<id> 조회
     -> ready면 GET /api/previews/<id>/png 그림 + overlaps 상자 표시. 서버 값은 모두 textContent로만 넣는다.
     만들기 단추: 지금 내용과 같은 미리보기 + ② 확인(색·인쇄 결과 차이) + (겹침·넘침이 있으면) ① 확인. 서버가 미리보기를
     지원하지 않으면(404·405·501) ②만 확인하고 예전처럼 만든다(그때는 서버 자동 검사가 겹침을 보류로 처리 — D30 1층). */
  var PV_ID_RE = /^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/;
  var PV_PNG_RE = /^\/api\/previews\/[A-Za-z0-9][A-Za-z0-9_-]{0,63}\/png(?:\?[A-Za-z0-9=&_.%-]{0,200})?$/;
  var PV_REASON = { overflow: '글자가 칸을 넘칠 수 있음', overlap: '다른 글자와 겹칠 수 있음', safe_margin: '재단선 안쪽 안전 여백 밖으로 나감',
    missing_glyph: '글꼴에 없는 글자가 있음', unsupported: '지원하지 않는 글자 속성' };
  var pv = null;
  function pvStop() {
    if (!pv) return;
    clearTimeout(pv.timer); pv.timer = null;
    clearInterval(pv.tick); pv.tick = null;
    clearInterval(pv.rtick); pv.rtick = null;
  }
  function pvReset() {
    pvStop();
    pv = { gen: (pv ? pv.gen : 0) + 1, state: 'none', id: null, key: null, data: null, err: '', t0: 0, phase: null, expiresAt: null };
    if ($('pv-ack-overlap')) { $('pv-ack-overlap').checked = false; $('pv-ack-color').checked = false; }
    if ($('iss-pv')) pvRender();
  }
  /* 미리보기와 발급이 같은 내용인지: 서버 spec_hash와 같은 항목(상품·크기·편집·인쇄 옵션) */
  function pvKey(spec) { return spec ? JSON.stringify([spec.product_id, spec.size || null, spec.edits, spec.print]) : null; }
  function pvExpired() { return !!(pv && pv.expiresAt && Date.now() > pv.expiresAt); }
  function pvCurrent() {
    if (!pv || pv.state !== 'ready' || pvExpired() || mode !== 'template' || !tpl) return false;
    return pvKey(issueSpec()) === pv.key;
  }
  function pvNeedOverlapAck() { return !!(pv && pv.data && (pv.data.overlaps.length || pv.data.blocking || pv.data.needsAck)); }
  /* 서버가 미리보기를 쓰지 못하게 알림(me.preview: enabled false = 서버에 렌더 설정 없음, allowed false = 이 등급은 미리보기 없음) */
  function pvNoService() {
    var mp = srv.me && srv.me.preview;
    if (!mp || typeof mp !== 'object') return null;
    if (mp.enabled === false) return 'unsupported';
    if (mp.allowed === false) return 'notallowed';
    return null;
  }
  function pvDayLeft() {
    var mp = srv.me && srv.me.preview;
    return mp && typeof mp === 'object' && typeof mp.day_left === 'number' && isFinite(mp.day_left) ? Math.max(0, mp.day_left) : null;
  }
  /* 이 회원의 하루 미리보기 한도(wave8-Q: /api/me preview.day_limit, 등급별). 없으면(옛 서버·한도 없음) null */
  function pvDayLimit() {
    var mp = srv.me && srv.me.preview;
    return mp && typeof mp === 'object' && typeof mp.day_limit === 'number' && isFinite(mp.day_limit) && mp.day_limit > 0 ? mp.day_limit : null;
  }
  function pvDayText() {
    var left = pvDayLeft(), lim = pvDayLimit();
    return left == null ? '' : '오늘 남은 미리보기 ' + left + '회' + (lim != null ? ' / 하루 ' + lim + '회' : '');
  }
  /* 오늘 미리보기를 다 씀(서버가 알려 준 남은 수 0): 미리보기 단추를 끄고 안내. 429 preview_day_limit과 같은 문구 */
  function pvDayOut() { return pvDayLeft() === 0; }
  /* 429 뒤 Retry-After가 아직 지나지 않았으면 남은 초(자동으로 다시 보내지 않고 회원이 누르게) */
  function pvWaitLeft() {
    return pv && pv.state === 'limited' && pv.retryAt ? Math.max(0, Math.ceil((pv.retryAt - Date.now()) / 1000)) : 0;
  }
  function pvOk() {
    if (!pv) return false;
    if (pv.state === 'unsupported' || pv.state === 'notallowed') return $('pv-ack-color').checked;
    return pvCurrent() && $('pv-ack-color').checked && (!pvNeedOverlapAck() || $('pv-ack-overlap').checked);
  }
  function pvBlockedReason() {
    if (!srv.on) return '로그인해야 미리보기를 만들 수 있습니다.';
    if (!tpl || tpl.closed) return CLOSED_MSG;
    if (!sizeCheck().ok) return '출력 크기를 먼저 바르게 정해 주세요.';
    if (getEditIssues().some(function (i) { return i.code === 'overflow' || i.code === 'uploading'; }))
      return '넘치는 글자나 아직 올리는 중인 그림이 있어 미리보기를 만들 수 없습니다. 먼저 고쳐 주세요.';
    if (pvDayOut()) return '오늘 만들 수 있는 미리보기 수를 모두 썼습니다' + (pvDayLimit() != null ? '(하루 ' + pvDayLimit() + '회)' : '') +
      '. 내일 다시 만들 수 있습니다. 이미 만든 미리보기가 지금 내용과 같으면 그대로 인쇄 파일을 만들 수 있습니다.';
    return '';
  }
  function pvElapsed() { return Math.max(0, Math.round((Date.now() - pv.t0) / 1000)); }
  function pvFail(state, msg) {
    pvStop();
    pv.state = state; pv.err = msg;
    pvRender(); refreshSubmit();
  }
  function pvStart() {
    if (mode !== 'template' || !tpl || !pv) return;
    if (pvBlockedReason() || pvWaitLeft() > 0) { pvRender(); return; }
    var ns = pvNoService();
    if (ns) { pvStop(); pv.state = ns; pvRender(); refreshSubmit(); return; }
    var spec = issueSpec();
    pvStop();
    var gen = ++pv.gen;
    pv.retryAt = 0; pv.bucket = '';
    pv.state = 'requesting'; pv.key = pvKey(spec); pv.id = null; pv.data = null; pv.err = ''; pv.t0 = Date.now(); pv.phase = null; pv.expiresAt = null;
    $('pv-ack-overlap').checked = false; $('pv-ack-color').checked = false;
    pvRender(); refreshSubmit();
    api('POST', '/api/previews', spec).then(function (r) {
      if (gen !== pv.gen) return;
      var d = r.data || {}, code = d.code;
      if ((r.status === 200 || r.status === 201 || r.status === 202) && typeof d.id === 'string' && PV_ID_RE.test(d.id)) {
        pv.id = d.id;
        var mp = srv.me && srv.me.preview;
        if (mp && typeof mp === 'object' && typeof d.day_left === 'number') mp.day_left = d.day_left;
        if (d.status === 'ready') { pvPoll(true); return; }     // 같은 내용의 준비된 미리보기를 서버가 다시 씀(reused): 정보를 받아 온다
        pvApply(d, r);
        return;
      }
      if (r.status === 401) { loggedOut(); pvFail('failed', '로그인이 만료되었습니다. 다시 로그인한 뒤 미리보기를 만들 수 있습니다.'); return; }
      if (r.status === 429) { pvLimited(r, d, code); return; }
      if (r.status === 404 || r.status === 405 || r.status === 501 || (r.status === 503 && code === 'preview_unavailable')) {
        pvStop(); pv.state = 'unsupported'; pvRender(); refreshSubmit(); return;
      }
      if (r.status === 403 && (code === 'tier_forbidden' || code === 'tier_recheck')) {
        pvFail('failed', '지금 회원 등급으로는 미리보기를 만들 수 없습니다: ' + serverMsg(r, '')); return;
      }
      if (r.status >= 400 && r.status < 500) { pvFail('failed', '미리보기 요청을 받지 않았습니다: ' + serverMsg(r, '')); return; }
      pvFail('failed', '서버에 문제가 있어 미리보기를 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요. ' + serverMsg(r, ''));
    }, function () {
      if (gen !== pv.gen) return;
      pvFail('failed', '서버에 연결하지 못해 미리보기를 요청하지 못했습니다. 연결을 확인하고 다시 시도해 주세요.');
    });
  }
  /* 미리보기 요청 429(wave8-Q D43): 하루 한도면 남은 수 0으로 두고 단추를 끈다. 요청 속도 한도면 Retry-After 초를 세어 보이고
     그 뒤에 회원이 "다시 시도"를 누르게 한다(자동 재시도 없음). 서버가 통 종류(bucket 또는 문자열 limit: pvip·pv…)를 주면 문구를 나눈다. */
  var PV_BUCKET = {
    pvip: '같은 인터넷 연결(사무실 등)에서 미리보기 요청이 몰려 잠시 받지 않습니다',
    pv: '미리보기를 짧은 시간에 너무 자주 요청했습니다',
    ipm: '같은 인터넷 연결(사무실 등)에서 요청이 몰려 잠시 받지 않습니다',
    m: '짧은 시간에 요청이 너무 많았습니다'
  };
  function pvLimited(r, d, code) {
    var secs = parseInt(r.retryAfter || d.retry_after || '', 10);
    secs = secs > 0 ? Math.min(secs, 7 * 86400) : 0;
    var bucket = typeof d.bucket === 'string' ? d.bucket : typeof d.limit === 'string' ? d.limit : '';
    var day = code === 'preview_day_limit' || code === 'day_limit', mp = srv.me && srv.me.preview, head;
    if (day) {
      head = '오늘 만들 수 있는 미리보기 수를 모두 썼습니다';
      if (mp && typeof mp === 'object') mp.day_left = 0;           // 남은 수 0 -> 단추 끔(새로 고친 /api/me가 다시 알려 줌)
    } else if (code === 'preview_active_limit') head = '만들고 있는 미리보기가 많습니다. 앞의 미리보기가 끝난 뒤 다시 요청해 주세요';
    else head = PV_BUCKET[bucket] || '미리보기 요청이 너무 많습니다';
    /* 요청 속도 한도의 서버 문구는 "N초 뒤에"가 고정이라 아래의 세는 초와 겹친다 -> 그때는 상태 번호만 */
    var counted = !day && secs > 0 && code === 'rate_limited';
    pvFail('limited', head + (d.error && !counted ? ' (' + serverMsg(r, '') + ')' : ' (' + r.status + ')') + '.' + (day ? retryAt(r) : ''));
    pv.retryAt = !day && secs ? Date.now() + secs * 1000 : 0;
    pv.bucket = PV_BUCKET[bucket] ? bucket : '';
    if (pv.retryAt) {
      var gen = pv.gen, tid = setInterval(function () {
        if (!pv || gen !== pv.gen || pv.state !== 'limited') { clearInterval(tid); return; }
        pvRender();
        if (!pvWaitLeft()) { clearInterval(tid); if (pv.rtick === tid) pv.rtick = null; }
      }, 1000);
      pv.rtick = tid;
    }
    pvRender();
  }
  function pvTimedOut() { return Date.now() - pv.t0 > Math.max(1, Number(CFG.previewTimeoutSec) || 180) * 1000; }
  function pvTimeout() {
    pvFail('timeout', '미리보기가 ' + pvElapsed() + '초 안에 끝나지 않아 기다리기를 멈췄습니다. 서버가 바쁠 수 있습니다. 잠시 뒤 다시 시도해 주세요.');
  }
  function pvSchedule(ms) {
    clearTimeout(pv.timer);
    if (ms == null) ms = Math.max(200, Number(CFG.previewPollMs) || 1000);
    var gen = pv.gen;
    pv.timer = setTimeout(function () { if (gen === pv.gen) pvPoll(); }, ms);
    if (!pv.tick) pv.tick = setInterval(function () { if (pv.state === 'waiting') pvRender(); }, 1000);
  }
  function pvApply(d, r) {
    var st = d.status;
    if (st === 'ready') { pvShow(d); return; }
    if (st === 'failed') {
      pvFail('failed', '미리보기를 만들지 못했습니다' + (typeof d.error === 'string' && d.error ? ' (사유: ' + d.error.slice(0, 200) + ')' : '') +
        '. 다시 시도해 주세요. 계속 실패하면 문의해 주세요.');
      return;
    }
    if (st === 'expired') { pvFail('failed', '미리보기를 볼 수 있는 기간이 지났습니다. 다시 만들어 주세요.'); return; }
    if (st !== 'queued' && st !== 'rendering') {
      pvFail('failed', (typeof d.error === 'string' && d.error ? d.error.slice(0, 200) + '. ' : '미리보기 상태를 알 수 없습니다. ') + '다시 만들어 주세요.');
      return;
    }
    pv.state = 'waiting'; pv.phase = st;
    if (pvTimedOut()) { pvTimeout(); return; }
    pvRender();
    pvSchedule(waitMs(d, r));
  }
  function pvPoll(force) {
    var gen = pv.gen, id = pv.id;
    if (!id || (!force && (pv.state !== 'waiting' || !$('dlg-issue').open))) return;
    api('GET', '/api/previews/' + encodeURIComponent(id)).then(function (r) {
      if (gen !== pv.gen) return;
      if (r.status === 200 && r.data && typeof r.data.status === 'string') { pvApply(r.data, r); return; }
      if (r.status === 401) { loggedOut(); pvFail('failed', '로그인이 만료되었습니다. 다시 로그인한 뒤 미리보기를 만들 수 있습니다.'); return; }
      if (r.status === 404) { pvFail('failed', '미리보기를 찾을 수 없습니다(기간이 지났거나 새 미리보기로 바뀌었습니다). 다시 만들어 주세요.'); return; }
      if (pvTimedOut()) { pvTimeout(); return; }
      if (r.status === 429 || r.status >= 500) { pv.note = r.status === 429 ? '상태 확인 요청이 잦아 조금 늦게 확인합니다.' : '상태를 확인하지 못해 잠시 뒤 다시 확인합니다.'; pvRender(); pvSchedule(waitMs(null, r)); return; }
      pvFail('failed', '미리보기 상태를 확인하지 못했습니다: ' + serverMsg(r, ''));
    }, function () {
      if (gen !== pv.gen) return;
      if (pvTimedOut()) { pvTimeout(); return; }
      pv.note = '연결이 끊겨 잠시 뒤 다시 확인합니다.'; pvRender(); pvSchedule(null);
    });
  }
  function pvBox(b) {
    return Array.isArray(b) && b.length === 4 && b.every(function (v) { return typeof v === 'number' && isFinite(v); }) ? b.slice() : null;
  }
  function pvTime(v) {
    if (typeof v === 'number' && isFinite(v) && v > 0) return v < 1e12 ? v * 1000 : v;
    if (typeof v === 'string' && v) { var t = Date.parse(v.length <= 19 ? v.replace(' ', 'T') : v); return isFinite(t) ? t : null; }
    return null;
  }
  function pvShow(d) {
    pvStop();
    var str = function (v, n) { return typeof v === 'string' ? v.slice(0, n) : ''; };
    var overlaps = (Array.isArray(d.overlaps) ? d.overlaps : []).filter(function (o) { return o && typeof o === 'object'; }).slice(0, 50).map(function (o) {
      return { name: str(o.name, 100) || '(이름 없음)', reason: PV_REASON[o.reason] ? o.reason : 'other', detail: str(o.detail, 200),
        other: str(o.other, 100), box: pvBox(o.box_px), otherBox: pvBox(o.other_box_px) };
    });
    var warnings = (Array.isArray(d.warnings) ? d.warnings : []).filter(function (w) { return typeof w === 'string' && w; }).slice(0, 20)
      .map(function (w) { return w.slice(0, 300); });
    pv.data = { overlaps: overlaps, warnings: warnings, blocking: d.blocking === true || (Array.isArray(d.blocking) && d.blocking.length > 0),
      needsAck: d.needs_ack_overlaps === true };
    pv.expiresAt = pvTime(d.expires);
    pv.state = 'loading';
    pvRender();
    var url = API + (typeof d.png_url === 'string' && PV_PNG_RE.test(d.png_url) ? d.png_url : '/api/previews/' + encodeURIComponent(pv.id) + '/png');
    var img = $('pv-img'), gen = pv.gen;
    img.onload = function () {
      if (gen !== pv.gen) return;
      pv.state = 'ready'; pv.err = '';
      pvRender(); refreshSubmit();
    };
    img.onerror = function () {
      if (gen !== pv.gen) return;
      pvFail('failed', '미리보기 그림을 불러오지 못했습니다. 다시 시도해 주세요.');
    };
    if (CROSS) img.crossOrigin = 'use-credentials'; else img.removeAttribute('crossorigin');
    img.src = url;
  }
  function pvDrawBoxes() {
    var box = $('pv-boxes'), img = $('pv-img');
    box.textContent = '';
    if (!pv.data || !img.naturalWidth) return;
    var iw = img.naturalWidth, ih = img.naturalHeight;
    var put = function (b, cls, label, name) {
      var x0 = Math.max(0, Math.min(b[0], b[2])), x1 = Math.min(iw, Math.max(b[0], b[2]));
      var y0 = Math.max(0, Math.min(b[1], b[3])), y1 = Math.min(ih, Math.max(b[1], b[3]));
      if (x1 <= x0 || y1 <= y0) { x1 = Math.min(iw, x0 + 2); y1 = Math.min(ih, y0 + 2); }
      var e = document.createElement('div');
      e.className = 'pvbox ' + cls;
      e.setAttribute('data-name', name);
      e.style.left = (x0 / iw * 100) + '%'; e.style.top = (y0 / ih * 100) + '%';
      e.style.width = ((x1 - x0) / iw * 100) + '%'; e.style.height = ((y1 - y0) / ih * 100) + '%';
      if (label) { var t = document.createElement('b'); t.textContent = label; e.appendChild(t); }
      box.appendChild(e);
    };
    pv.data.overlaps.forEach(function (o, i) {
      if (o.otherBox) put(o.otherBox, 'other', '', o.other);
      if (o.box) put(o.box, 'r-' + o.reason, String(i + 1), o.name);
    });
  }
  function pvRender() {
    var sec = $('iss-pv');
    if (!sec || !pv) return;
    var st = pv.state, cur = pvCurrent(), stale = st === 'ready' && !cur;
    var busy = st === 'requesting' || st === 'waiting' || st === 'loading';
    var specNow = mode === 'template' && tpl ? pvKey(issueSpec()) : null;
    var busyOld = busy && specNow !== pv.key;      // 요청한 뒤 내용이 바뀜 -> 새로 요청할 수 있게
    sec.setAttribute('data-state', stale ? 'stale' : st);
    var why = pvBlockedReason();
    var b = $('pv-start'), wait = pvWaitLeft();
    b.disabled = !!why || (busy && !busyOld) || wait > 0;
    b.textContent = busy && !busyOld ? '미리보기 만드는 중…' : st === 'none' || st === 'unsupported' || st === 'notallowed' ? '인쇄 결과 미리보기' : '미리보기 다시 만들기';
    if (st === 'notallowed' || st === 'unsupported') b.disabled = true;
    b.classList.toggle('primary', st === 'none' || stale || busyOld || st === 'failed' || st === 'timeout');
    $('pv-prog').hidden = !busy;
    var msg = $('pv-status'), text = '', cls = '';
    if (st === 'none') text = why || '인쇄 파일을 만들기 전에 미리보기를 만들어 확인해야 합니다.';
    else if (st === 'requesting') text = '미리보기를 요청하는 중…';
    else if (st === 'waiting') {
      var secs = pvElapsed(), slow = secs >= Math.max(1, Number(CFG.previewSlowSec) || 20);
      text = (pv.phase === 'queued' ? '미리보기 차례를 기다리는 중' : '서버가 미리보기를 만드는 중') + ' · ' + secs + '초 지남' +
        (slow ? ' — 평소보다 오래 걸리고 있습니다. 계속 기다리거나 다시 요청할 수 있습니다.' : '') + (pv.note ? ' ' + pv.note : '');
      if (slow) cls = 'warn';
    } else if (st === 'loading') text = '미리보기 그림을 불러오는 중…';
    else if (stale) {
      text = pvExpired() ? '미리보기를 볼 수 있는 기간이 지났습니다. 다시 만들어 주세요.' :
        '편집 내용이나 크기·도련·재단선 선택이 바뀌어 이 미리보기는 지금 내용과 다릅니다. 다시 만들어 주세요.';
      cls = 'warn';
    } else if (st === 'ready') {
      var n = pv.data.overlaps.length;
      text = n ? '자동 검사에서 확인할 곳 ' + n + '곳을 찾아 그림에 표시했습니다. 그림을 보고 아래 두 가지를 확인해 주세요.' :
        (pv.data.blocking ? '자동 검사에서 확인할 항목이 있습니다. 아래 내용을 보고 확인해 주세요.' :
          '자동 검사에서 표시할 겹침·넘침은 찾지 못했습니다. 자동 검사는 모든 문제를 찾지 못하므로 그림을 직접 보고 확인해 주세요.');
      if (n || pv.data.blocking) cls = 'warn';
    } else if (st === 'unsupported') {
      text = '이 서버는 아직 인쇄 결과 미리보기를 지원하지 않습니다. 미리보기 없이 만들 수 있으며, 서버 자동 검사에서 글자 겹침·넘침이 보이면 보류됩니다.';
      cls = 'warn';
    } else if (st === 'notallowed') {
      text = '지금 회원 등급으로는 인쇄 결과 미리보기를 쓸 수 없습니다. 서버 자동 검사에서 글자 겹침·넘침이 보이면 보류됩니다.';
      cls = 'warn';
    } else { text = pv.err; cls = 'err'; }
    if (st === 'limited' && pv.retryAt) {
      text += wait > 0 ? (wait < 120 ? ' ' + wait + '초 뒤에 다시 시도할 수 있습니다.' : ' 다시 시도할 수 있는 때: ' + fmtTime(pv.retryAt) + ' 무렵.') :
        ' 이제 다시 시도할 수 있습니다.';
    }
    if (why && pvDayOut() && (st === 'limited' || stale || st === 'failed' || st === 'timeout')) text += ' ' + why;
    var dayTxt = pvDayText();
    if (dayTxt && (st === 'none' || st === 'ready' || stale || st === 'failed' || st === 'limited' || st === 'timeout')) text += ' (' + dayTxt + ')';
    if (busyOld && !why) { text += ' (요청한 뒤 내용이 바뀌었습니다. 다시 만들어야 합니다.)'; cls = 'warn'; }
    msg.className = 'msg' + (cls ? ' ' + cls : '');
    msg.textContent = text;
    var acts = $('pv-actions'); acts.textContent = '';
    if ((st === 'waiting' && pvElapsed() >= (Number(CFG.previewSlowSec) || 20)) || st === 'failed' || st === 'timeout' || st === 'limited') {
      if (!why) {
        var rb = btn(st === 'waiting' ? '새로 요청하기' : wait > 0 ? wait + '초 뒤 다시 시도' : '다시 시도', pvStart);
        rb.disabled = wait > 0;
        acts.appendChild(rb);
      }
    }
    var show = (st === 'ready') && pv.data;
    $('pv-fig').hidden = !show;
    $('pv-wrap').classList.toggle('stale', stale);
    $('pv-stale').hidden = !stale;
    $('pv-stale').textContent = stale ? '지금 내용과 다른 미리보기' : '';
    var ol = $('pv-overlaps'), wl = $('pv-warnings');
    ol.textContent = ''; wl.textContent = '';
    if (show) {
      var img = $('pv-img');
      $('pv-cap').textContent = '서버가 만든 저해상도 그림(' + img.naturalWidth + '×' + img.naturalHeight + 'px, 워터마크 포함)입니다. 실제 인쇄 파일은 해상도가 다르고, 색은 모니터에 따라 다르게 보입니다.' +
        (pv.expiresAt ? ' 볼 수 있는 기한: ' + fmtTime(pv.expiresAt) + '.' : '');
      pvDrawBoxes();
      pv.data.overlaps.forEach(function (o, i) {
        var li = document.createElement('li'); li.className = 'warn'; li.setAttribute('data-name', o.name);
        var no = document.createElement('span'); no.className = 'pvno'; no.textContent = String(i + 1);
        var t = document.createElement('span');
        t.textContent = '"' + o.name + '": ' + (PV_REASON[o.reason] || '확인이 필요함') + (o.other ? ' (상대: "' + o.other + '")' : '') + (o.detail ? ' — ' + o.detail : '') +
          (o.box ? '' : ' (위치 정보 없음)');
        li.appendChild(no); li.appendChild(t); ol.appendChild(li);
      });
      if (pv.data.blocking) ol.appendChild(mkLi('이 상태로 만들기를 요청하면 자동 검사에서 보류(운영자 확인 대기)될 수 있습니다. 글자를 고쳐 미리보기를 다시 만드는 것을 권합니다.', 'err'));
      pv.data.warnings.forEach(function (w) { wl.appendChild(mkLi(w, 'warn')); });
    }
    var need = show && pvNeedOverlapAck();
    $('pv-ack-overlap-row').hidden = !need;
    var ao = $('pv-ack-overlap'), ac = $('pv-ack-color');
    ao.disabled = !(cur && need);
    ac.disabled = !(cur || st === 'unsupported' || st === 'notallowed');
    if (ao.disabled) ao.checked = false;
    if (ac.disabled) ac.checked = false;
  }
  $('pv-start').addEventListener('click', function () { pvStart(); });
  $('pv-img').addEventListener('load', function () { if (pv && pv.state === 'ready') pvDrawBoxes(); });

  function buildForm() {
    var sel = $('iss-size'); sel.textContent = '';
    var opts = sizeOptions(), cur = outWmm();
    opts.forEach(function (o) { var e = document.createElement('option'); e.value = String(o.w); e.textContent = o.label; sel.appendChild(e); });
    if (opts.length) {
      var c = document.createElement('option'); c.value = 'custom'; c.textContent = '직접 입력 (가로 mm)'; sel.appendChild(c);
      var hit = opts.filter(function (o) { return cur && Math.abs(o.w - cur) < 1e-6; })[0];
      sel.value = hit ? String(hit.w) : 'custom';
      $('iss-w').value = cur ? fmtMm(cur) : '';
      $('iss-custom').hidden = !!hit;
    } else {
      var e = document.createElement('option'); e.value = ''; e.textContent = '원본 크기'; sel.appendChild(e);
      $('iss-custom').hidden = true;
    }
    sel.disabled = !opts.length;
    var bs = $('iss-bleed'), prev = bs.value; bs.textContent = '';
    var choices = (Array.isArray(CFG.bleedChoices) ? CFG.bleedChoices : [0]).filter(function (v) { return typeof v === 'number' && v >= 0 && v <= CFG.bleedMaxMm; });
    var def = bleedDefault();
    if (choices.indexOf(def) < 0) choices.push(def);
    choices.sort(function (a, b) { return a - b; }).forEach(function (v) {
      var o = document.createElement('option'); o.value = String(v); o.textContent = v + 'mm' + (v === def ? ' (상품 기본값)' : ''); bs.appendChild(o);
    });
    bs.value = iss.keepOpts && prev !== '' ? prev : String(def);
    if (!iss.keepOpts) $('iss-marks').checked = false;
    var tt = $('iss-terms'); tt.textContent = '';
    tt.appendChild(document.createTextNode(typeof CFG.termsText === 'string' && CFG.termsText ? CFG.termsText :
      '[약관 본문 자리 표시 — 사용 범위(등급·라이선스별 범위, 재배포·재판매 금지, 구독 종료 후 처리), 결제·환불, 회원이 올린 그림의 책임 등 ' +
      '실제 문구는 사용자와 법률 검토로 확정해야 합니다(B05, D18). 확정 전에는 이 자리 표시를 실제 서비스에 게시하지 마세요.]'));
    var tu = safeLink(CFG.termsUrl);
    if (tu) { tt.appendChild(document.createElement('br')); tt.appendChild(linkBtn('약관 전문 보기', tu, false)); }
    $('iss-terms-ver').textContent = termsWait() ? '(준비 중)' : termsVer() || '(정해지지 않음)';
    $('iss-agree').checked = false;
    $('iss-agree').disabled = termsWait();
    var tm = $('iss-terms-msg'), changed = iss.termsChanged;
    tm.className = 'msg' + (changed ? ' warn' : ''); tm.textContent = changed ?
      '약관이 바뀌었습니다' + (termsVer() ? '(지금 판 ' + termsVer() + ')' : '') + '. 바뀐 약관을 다시 읽고 동의해 주세요.' : '';
    $('iss-terms-sec').classList.toggle('changed', !!changed);
    $('pv-ack-overlap').checked = false; $('pv-ack-color').checked = false;
    var ns = pvNoService();
    if (ns && (pv.state === 'none' || pv.fromMe)) { pvStop(); pv.state = ns; pv.fromMe = true; }
    else if (!ns && pv.fromMe) { pv.state = 'none'; pv.fromMe = false; }
    $('pv-ack-overlap-text').textContent = typeof CFG.ackOverlapText === 'string' && CFG.ackOverlapText ? CFG.ackOverlapText :
      '① 미리보기에 표시된 곳의 글자가 겹치거나 넘친 채로 인쇄될 수 있음을 확인했습니다.';
    $('pv-ack-color-text').textContent = typeof CFG.ackColorText === 'string' && CFG.ackColorText ? CFG.ackColorText :
      '② 화면과 미리보기의 색·모양은 실제 인쇄 결과와 다를 수 있음을 확인했습니다.';
    renderSummary(); renderNotes();
    formState = renderQuota();
    refreshSubmit();
    $('iss-form').setAttribute('data-ready', '1');
  }
  function openIssue(opt) {
    if (mode !== 'template' || !tpl) return;
    opt = opt || {};
    var d = $('dlg-issue');
    if (tpl.closed) { stopScreen('이 상품은 준비 중입니다', CLOSED_MSG); return; }
    if (!srv.on) {
      var lu = safeLink(CFG.loginUrl);
      stopScreen('로그인한 회원만 인쇄 파일을 만들 수 있습니다', '로그인한 뒤 이 템플릿을 다시 열어 주세요. 지금 편집한 내용은 이 브라우저에 보관됩니다.',
        [lu ? linkBtn('로그인', lu, true) : null]);
      return;
    }
    iss.keepOpts = !!opt.keep;
    $('iss-form').removeAttribute('data-ready');
    pane('iss-form');
    $('iss-msg').className = 'iss-msg'; $('iss-msg').textContent = '확인 중…';
    $('iss-submit').disabled = true;
    if (!d.open) d.showModal();
    /* 발급 전에 저장되지 않은 변경을 먼저 저장 (PLAN A28) */
    var pre = srv.dirty ? flushSave() : Promise.resolve();
    pre.then(function () {
      return api('GET', '/api/me').then(function (r) {
        if (r.status === 200 && r.data && typeof r.data.sub === 'string') {
          srv.me = r.data; if (typeof r.data.csrf === 'string') srv.csrf = r.data.csrf;
          applyLimits(r.data.limits, 'server'); syncSlotLocks(); syncTermsUi();
          return true;
        }
        if (r.status === 401) { loggedOut(); stopScreen('로그인이 만료되었습니다', '다시 로그인한 뒤 인쇄 파일을 만들 수 있습니다. 편집 내용은 이 브라우저에 보관됩니다.'); return false; }
        return true;   // 회원 정보를 못 받아도 요청은 서버가 다시 판단
      }, function () { return true; });
    }).then(function (go) {
      if (!go || !d.open) return;
      iss.termsChanged = !!opt.termsChanged;
      buildForm();
      var m = $('iss-msg');
      if (opt.termsChanged && !termsWait()) {
        m.className = 'iss-msg warn';
        m.textContent = '약관이 바뀌어 접수하지 않았습니다. 아래 약관(판 ' + (termsVer() || '?') + ')을 다시 읽고 동의한 뒤 만들기를 다시 눌러 주세요.';
        try { $('iss-terms-sec').scrollIntoView({ block: 'center' }); } catch (e) { /* 무시 */ }
      } else if (srv.dirty || srv.conflict) {
        m.className = 'iss-msg warn';
        m.textContent = '디자인을 서버에 저장하지 못했습니다(' + (STATUS[$('save-status').dataset.state] || '') + '). 인쇄 파일은 지금 화면의 내용으로 만들어집니다.';
      } else if (termsWait()) {
        m.className = 'iss-msg warn';
        m.textContent = '약관 준비 중이라 인쇄 파일은 아직 만들 수 없습니다. 인쇄 결과 미리보기는 볼 수 있습니다.';
      } else { m.className = 'iss-msg'; m.textContent = srv.designId ? '디자인이 저장되었습니다. 미리보기를 확인하고 만들기를 누르세요.' : ''; }
      /* 창을 닫는 동안 멈춘 미리보기 조회를 잇고, 미리보기 단추로 열었으면 바로 요청 */
      if (pv.state === 'waiting') pvPoll();
      if (opt.preview) {
        var busy = pv.state === 'requesting' || pv.state === 'waiting' || pv.state === 'loading';
        if (!pvCurrent() && !(busy && pvKey(issueSpec()) === pv.key)) pvStart();
        try { $('iss-pv').scrollIntoView({ block: 'start' }); } catch (e) { /* 무시 */ }
      }
    });
  }
  $('issue').addEventListener('click', function () { openIssue(); });
  $('preview-print').addEventListener('click', function () { openIssue({ preview: true }); });
  $('iss-submit').addEventListener('click', function () {
    if ($('iss-submit').disabled) return;
    var spec = issueSpec();
    if (pvCurrent()) {
      spec.preview_id = pv.id;
      spec.ack_preview = true;          // ② "인쇄될 모습(색·결과 차이)을 확인" (서버 DS_PREVIEW_REQUIRED일 때 필요)
      if (pvNeedOverlapAck() && $('pv-ack-overlap').checked) spec.ack_overlaps = true;
    }
    submitJob(spec);
  });
  function retryAt(r) {
    var s = parseInt(r.retryAfter || (r.data && r.data.retry_after) || '', 10);
    if (!(s > 0)) return '';
    if (s < 120) return ' ' + s + '초 뒤에 다시 시도할 수 있습니다.';
    return ' 다시 만들 수 있는 때: ' + fmtTime(Date.now() + s * 1000) + ' 무렵.';
  }
  function submitJob(spec) {
    if (!spec || iss.busy) return;
    iss.busy = true; iss.spec = spec;
    refreshSubmit();
    $('iss-msg').className = 'iss-msg'; $('iss-msg').textContent = '요청을 보내는 중…';
    api('POST', '/api/jobs', spec).then(function (r) {
      var d = r.data || {}, code = d.code, msg = serverMsg(r, '');
      if ((r.status === 201 || r.status === 200) && typeof d.id === 'string' && JOB_RE.test(d.id)) {
        rememberJob(d.id, spec.product_id);
        showJob(d.id, d.duplicate === true ?
          '같은 내용으로 10분 안에 이미 요청한 작업이 있어 새로 접수하지 않고 그 작업을 보여 드립니다. 발급 건수는 줄지 않았습니다.' :
          '접수되었습니다.' + (typeof d.month_left === 'number' ? ' 이번 달 남은 발급 ' + d.month_left + '건.' : ''));
        return;
      }
      if (r.status === 401 && code === 'tier_recheck') {
        var ru = safeLink(d.recheck_url || (srv.me && srv.me.recheck_url));
        stopScreen('회원 등급을 다시 확인해야 합니다', msg + ' 확인을 마치고 돌아오면 저장된 디자인에서 다시 만들 수 있습니다.',
          [ru ? linkBtn('등급 다시 확인하기', ru, true) : null]);
        return;
      }
      if (r.status === 401) { loggedOut(); stopScreen('로그인이 필요합니다', '로그인이 만료되었습니다. 다시 로그인한 뒤 만들어 주세요.'); return; }
      if (r.status === 403 && code === 'tier_forbidden') {
        stopScreen('이 회원 등급으로는 인쇄 파일을 만들 수 없습니다', msg + ' 편집과 저장은 계속할 수 있습니다.'); return;
      }
      if (r.status === 403) { stopScreen('보안 확인에 실패했습니다', '페이지를 새로 고친 뒤 다시 시도해 주세요. ' + msg); return; }
      if (r.status === 429 && (code === 'month_limit' || code === 'day_limit')) {
        stopScreen(code === 'month_limit' ? '이번 달 발급 한도를 모두 썼습니다' : '오늘 발급 한도를 모두 썼습니다', msg + '.' + retryAt(r)); return;
      }
      if (r.status === 429 && code === 'active_limit') {
        stopScreen('처리 중인 작업이 많습니다', msg + '. 앞의 작업이 끝난 뒤 다시 시도해 주세요.', [btn('내 작업함 보기', function () { closeIssue(); openJobs(); })]); return;
      }
      if (r.status === 429) {
        stopScreen('요청이 너무 잦습니다', msg + '.' + retryAt(r), [btn('다시 시도', function () { openIssue(); })]); return;
      }
      if (r.status === 409 && code === 'terms_changed') {
        /* D40: 서버가 받는 약관 판이 바뀜 -> 새 판을 다시 보이고 동의를 다시 받은 뒤 회원이 다시 누른다(자동으로 다시 보내지 않음) */
        var nv = typeof d.terms_version === 'string' && TERMS_RE.test(d.terms_version) ? d.terms_version : null;
        if (nv) {
          termsBump = nv;
          var t = srvTerms();
          if (t) t.version = nv;
        }
        openIssue({ keep: true, termsChanged: true });
        return;
      }
      if (r.status === 400 && code === 'image_edits_closed') {
        imageEditsClosed = true; if (srv.me && srv.me.image_edits !== undefined) srv.me.image_edits = false; updateAllSlots();
        stopScreen('그림을 바꾼 인쇄 파일은 아직 만들 수 없습니다',
          '지금 서버 설정에서는 회원이 올린 그림을 넣은 인쇄 파일을 받지 않습니다. 그림 칸을 원래대로 돌리면 글자만 바꾼 인쇄 파일을 만들 수 있습니다. 올린 그림은 디자인에 그대로 남습니다.',
          [btn('그림 칸을 원래대로 돌리고 다시 보기', function () { resetImageSlots().then(openIssue); }, 'primary')]);
        return;
      }
      if (r.status === 400 && code === 'overlap_unconfirmed') {
        stopScreen('표시된 곳을 확인해야 만들 수 있습니다', msg + '. 미리보기에서 표시된 곳을 보고 ① 확인란에 체크한 뒤 다시 만들어 주세요.',
          [btn('미리보기로 돌아가기', function () { openIssue({ keep: true }); }, 'primary')]);
        return;
      }
      if (r.status >= 400 && r.status < 500 && typeof code === 'string' && /^preview/.test(code)) {
        pvReset();
        stopScreen('미리보기를 다시 만들어 주세요', msg + '. 미리보기가 지금 편집 내용과 다르거나 볼 수 있는 기간이 지났습니다.',
          [btn('미리보기로 돌아가기', function () { openIssue({ keep: true, preview: true }); }, 'primary')]);
        return;
      }
      if (r.status === 404 && code === 'asset_not_found') {
        stopScreen('올린 그림을 서버에서 찾을 수 없습니다', '그림 칸의 그림을 다시 올린 뒤 만들어 주세요. ' + msg); return;
      }
      if (r.status >= 400 && r.status < 500) { stopScreen('요청을 받지 않았습니다', msg || ('(' + r.status + ')')); return; }
      stopScreen('접수하지 못했습니다', '서버에 문제가 있어 접수하지 못했습니다. ' + msg, [btn('다시 시도', function () { iss.busy = false; submitJob(spec); }, 'primary')]);
    }, function () {
      stopScreen('접수하지 못했습니다', '서버에 연결하지 못했습니다. 연결을 확인하고 다시 시도하세요. 같은 내용을 다시 보내도 10분 안이면 한 건으로 처리됩니다.',
        [btn('다시 시도', function () { iss.busy = false; submitJob(spec); }, 'primary')]);
    }).then(function () { iss.busy = false; });
  }
  function resetImageSlots() {
    if (!tpl) return Promise.resolve();
    return Promise.all(tpl.images.map(function (n) { return setSlotImage(n, null, null); })).then(function () {
      snap(); tpl.images.forEach(function (n) { slotMsg(n, '', slotHelp()); updateSlotPpi(n); }); syncSlotLocks();
    });
  }

  /* 작업 상태: 5초 간격 조회 (창을 닫으면 멈추고, 내 작업함에서 다시 열면 이어서) */
  function stopPolling() { clearTimeout(iss.timer); iss.timer = null; $('job-poll').textContent = ''; }
  function showJob(id, note) {
    stopPolling();
    iss.job = id;
    $('job-id').textContent = id;
    $('job-pid').textContent = '';
    $('job-state').textContent = '상태 확인 중…'; $('job-detail').textContent = ''; $('job-note').textContent = note || '';
    $('job-actions').textContent = '';
    $('job-steps').removeAttribute('data-at');
    pane('iss-job');
    var d = $('dlg-issue'); if (!d.open) d.showModal();
    pollJob(id);
  }
  function pollJob(id) {
    if (iss.job !== id || !$('dlg-issue').open) return;
    api('GET', '/api/jobs/' + encodeURIComponent(id)).then(function (r) {
      if (iss.job !== id) return;
      if (r.status === 200 && r.data && typeof r.data.status === 'string') { renderJob(r.data, r); return; }
      if (r.status === 401) { loggedOut(); jobScreen('로그인이 만료되었습니다', '다시 로그인하면 "내 작업함"에서 이어 볼 수 있습니다.', []); return; }
      if (r.status === 404) { forgetJob(id); jobScreen('작업을 찾을 수 없습니다', '지워졌거나 다른 회원의 작업입니다.', []); return; }
      jobScreen(null, (r.status === 429 ? '상태 확인 요청이 너무 잦습니다. ' : '상태를 확인하지 못했습니다. ') + '잠시 뒤 다시 확인합니다. ' + serverMsg(r, ''), null);
      schedulePoll(id, waitMs(null, r));
    }, function () {
      if (iss.job !== id) return;
      jobScreen(null, '연결이 끊겨 상태를 확인하지 못했습니다. 잠시 뒤 다시 확인합니다.', null);
      schedulePoll(id, waitMs(null, null));
    });
  }
  /* 다음 조회까지(ms). 서버의 poll_after_sec를 따르고(null이면 그만 = null), 없으면 Retry-After, 둘 다 없으면 config.js pollMs */
  function waitMs(d, r) {
    var clamp = function (ms) { return Math.min(600000, Math.max(200, ms)); };
    if (d && Object.prototype.hasOwnProperty.call(d, 'poll_after_sec')) {
      var v = d.poll_after_sec;
      if (v === null) return null;
      if (typeof v === 'number' && isFinite(v) && v > 0) return clamp(v * 1000);
    }
    var ra = r ? parseFloat(r.retryAfter) : NaN;
    if (ra > 0 && isFinite(ra)) return clamp(ra * 1000);
    return clamp(Number(CFG.pollMs) || 5000);
  }
  function schedulePoll(id, ms) {
    clearTimeout(iss.timer);
    iss.timer = setTimeout(function () { pollJob(id); }, ms == null ? waitMs(null, null) : ms);
    $('job-poll').textContent = '약 ' + Math.max(1, Math.round((ms == null ? waitMs(null, null) : ms) / 1000)) + '초 뒤 상태를 다시 확인합니다.';
  }
  function jobScreen(state, detail, actions) {
    if (state != null) $('job-state').textContent = state;
    $('job-detail').textContent = detail || '';
    if (actions) { var box = $('job-actions'); box.textContent = ''; actions.forEach(function (a) { if (a) box.appendChild(a); }); }
  }
  function renderJob(d, r) {
    var st = d.status, id = iss.job;
    if (typeof d.issue_id === 'string' && /^[A-Za-z0-9_-]{1,80}$/.test(d.issue_id)) $('job-id').textContent = d.issue_id;
    var steps = $('job-steps');
    steps.setAttribute('data-at', st === 'queued' || st === 'reissue_queued' ? 'queued' : st === 'rendering' ? 'rendering' : 'done');
    steps.setAttribute('data-status', STATE_KO[st] ? st : 'unknown');
    var err = typeof d.error === 'string' && d.error ? d.error.slice(0, 300) : '';
    var ca = contactAction();
    var help = '문의할 때 발급번호 ' + $('job-id').textContent + '를 알려 주세요.';
    if (st === 'queued') {
      jobScreen('대기 중' + (typeof d.ahead === 'number' && d.ahead >= 0 ? ' (앞에 ' + d.ahead + '건)' : ''),
        '차례가 되면 자동으로 만들기 시작합니다. 이 창을 닫아도 "내 작업함"에서 이어 볼 수 있습니다.', []);
    } else if (st === 'rendering') {
      jobScreen('만드는 중', '인쇄 파일을 만들고 자동 검사를 하는 중입니다. 이 창을 닫아도 "내 작업함"에서 이어 볼 수 있습니다.', []);
    } else if (st === 'reissue_queued') {
      jobScreen('재발급 준비 중', '받을 수 있는 새 링크를 준비하고 있습니다.', []);
    } else if (st === 'ready' || st === 'downloaded') {
      var used = typeof d.downloads === 'number' && typeof d.max_downloads === 'number';
      var spent = used && d.downloads >= d.max_downloads;
      var url = typeof d.download_url === 'string' && DL_RE.test(d.download_url) ? API + d.download_url : null;
      var detail = (typeof d.expires === 'string' ? '받을 수 있는 기한: ' + d.expires.slice(0, 40) + ' · ' : '') +
        (used ? '받은 횟수 ' + d.downloads + '/' + d.max_downloads + '회' : '');
      if (spent) {
        var ra = reissueActions(d);
        jobScreen('받기 횟수를 모두 썼습니다', detail + '. ' + ra.text, ra.actions);
      } else {
        jobScreen('완료', detail + (url ? '. 아래 단추로 다운로드 확인 화면을 열고, 그 화면의 단추를 눌러야 파일을 받습니다(그때 받은 횟수가 늘어납니다).' : ''),
          [url ? linkBtn('다운로드 화면 열기', url, true) : null]);
        if (!url) $('job-detail').textContent = detail + ' 다운로드 주소를 받지 못했습니다. 잠시 뒤 다시 열어 보세요.';
      }
    } else if (st === 'expired') {
      var rb = reissueActions(d);
      jobScreen('받을 수 있는 기간이 지났습니다', '발급한 파일의 받기 기간이 끝났습니다. ' + rb.text, rb.actions);
    } else if (st === 'failed') {
      jobScreen('만들지 못했습니다', (err ? '사유: ' + err + '. ' : '사유가 기록되지 않았습니다. ') + '실패한 요청은 발급 건수에 세지 않습니다. ' + help,
        [btn('다시 만들기', function () { openIssue(); }, 'primary'), ca]);
    } else if (st === 'hold') {
      jobScreen('보류되었습니다', (err ? '사유: ' + err + '. ' : '') + '자동 검사에서 확인이 필요한 항목이 있어 멈췄습니다. 내용을 고쳐 다시 만들거나 문의해 주세요. ' + help,
        [btn('편집으로 돌아가기', closeIssue), ca]);
    } else {
      jobScreen('알 수 없는 상태', '', []);
    }
    var wait = TERMINAL[st] ? null : waitMs(d, r);
    if (wait == null) stopPolling(); else schedulePoll(id, wait);
  }
  function reissueActions(d) {
    var left = typeof d.reissue_left === 'number' ? d.reissue_left : 0;
    if (left > 0) {
      return { text: '무료 재발급이 ' + left + '회 남았습니다(같은 파일로 새 받기 기간을 받습니다).',
        actions: [btn('재발급 요청', function () { requestReissue(iss.job); }, 'primary')] };
    }
    return { text: '무료 재발급 기간이나 횟수가 지났습니다. 새로 만들면 발급 1건으로 셉니다.',
      actions: [btn('새로 만들기', function () { openIssue(); }, 'primary')] };
  }
  function requestReissue(id) {
    api('POST', '/api/jobs/' + encodeURIComponent(id) + '/reissue', {}).then(function (r) {
      if (iss.job !== id) return;
      if (r.status === 202 || r.status === 200) { $('job-note').textContent = '재발급을 요청했습니다.'; renderJob({ status: 'reissue_queued', issue_id: r.data && r.data.issue_id }); return; }
      if (r.status === 401) { loggedOut(); jobScreen(null, '로그인이 만료되었습니다. 다시 로그인한 뒤 시도하세요.', []); return; }
      var code = r.data && r.data.code;
      jobScreen(null, serverMsg(r, '재발급하지 못했습니다') + (r.status === 429 ? '.' + retryAt(r) : ''),
        code === 'new_issue' ? [btn('새로 만들기', function () { openIssue(); }, 'primary')] : [btn('상태 다시 보기', function () { pollJob(id); })]);
    }, function () { jobScreen(null, '서버에 연결하지 못했습니다. 다시 시도하세요.', null); });
  }

  /* 내 작업함: 이 브라우저에서 요청한 작업(회원별) + 사이트 알림에 나온 작업 */
  var JOBS_KEY = 'ds-jobs-v1';
  function localJobs() {
    var all = {};
    try { all = JSON.parse(localStorage.getItem(JOBS_KEY) || '{}') || {}; } catch (e) { all = {}; }
    var me = srv.me && srv.me.sub, list = me && Array.isArray(all[me]) ? all[me] : [];
    return list.filter(function (j) { return j && JOB_RE.test(j.id || ''); });
  }
  function saveJobs(list) {
    var me = srv.me && srv.me.sub;
    if (!me) return;
    try {
      var all = JSON.parse(localStorage.getItem(JOBS_KEY) || '{}') || {};
      all[me] = list.slice(0, 30);
      localStorage.setItem(JOBS_KEY, JSON.stringify(all));
    } catch (e) { /* 저장 못 하면 이번 창에서만 */ }
  }
  function rememberJob(id, pid) {
    var list = localJobs().filter(function (j) { return j.id !== id; });
    list.unshift({ id: id, product_id: validPid(pid) ? pid : null, t: Date.now() });
    saveJobs(list);
  }
  function forgetJob(id) { saveJobs(localJobs().filter(function (j) { return j.id !== id; })); }
  /* 내 작업함 (wave5-Q): 서버의 내 작업 목록(GET /api/jobs, 다른 기기에서 요청한 것도 보임).
     목록 API가 없는 옛 서버거나 실패하면 이 브라우저 기록 + 알림에 나온 작업으로 대신한다. */
  function jobHead(j) {
    return (j.product_id ? '상품 ' + j.product_id + ' · ' : '') + (j.t ? fmtTime(j.t) + ' · ' : '');
  }
  function jobRow(j) {
    var row = document.createElement('li'); row.setAttribute('data-id', j.id);
    var info = document.createElement('div'); info.className = 'info';
    var b = document.createElement('b'); b.textContent = j.issue_id || j.id;
    var sp = document.createElement('span'); sp.textContent = jobHead(j) + (j.state || '상태 확인 중…');
    info.appendChild(b); info.appendChild(sp);
    var acts = document.createElement('div'); acts.className = 'acts';
    acts.appendChild(btn('보기', function () { $('dlg-jobs').close(); showJob(j.id, ''); }));
    row.appendChild(info); row.appendChild(acts);
    if (j.status) row.setAttribute('data-status', j.status);
    $('jobs-list').appendChild(row);
    return { row: row, b: b, sp: sp };
  }
  function itemState(it) {
    var st = STATE_KO[it.status] || '알 수 없는 상태';
    if ((it.status === 'ready' || it.status === 'downloaded') && typeof it.expires_at === 'string') st += ' · 받을 수 있는 기한 ' + it.expires_at.slice(0, 19);
    if ((it.status === 'ready' || it.status === 'downloaded') && typeof it.downloads === 'number' && typeof it.max_downloads === 'number')
      st += ' · 받은 횟수 ' + it.downloads + '/' + it.max_downloads + '회';
    return st;
  }
  function loadJobPage(before) {
    var msg = $('jobs-msg'), more = $('jobs-more');
    more.hidden = true;
    return api('GET', '/api/jobs?limit=30' + (before ? '&before=' + encodeURIComponent(before) : '')).then(function (r) {
      if (r.status === 401) { loggedOut(); $('dlg-jobs').close(); return true; }
      if (r.status !== 200 || !r.data || !Array.isArray(r.data.items)) return false;
      var shown = {};
      r.data.items.forEach(function (it) {
        if (!it || typeof it.id !== 'string' || !JOB_RE.test(it.id) || typeof it.status !== 'string') return;
        shown[it.id] = 1;
        jobRow({ id: it.id, issue_id: typeof it.issue_id === 'string' && /^[A-Za-z0-9_-]{1,80}$/.test(it.issue_id) ? it.issue_id : null,
          product_id: validPid(it.product_id) ? it.product_id : null, t: typeof it.created === 'number' ? it.created * 1000 : 0,
          status: STATE_KO[it.status] ? it.status : 'unknown', state: itemState(it) });
      });
      var n = $('jobs-list').children.length;
      var next = typeof r.data.next === 'string' && JOB_RE.test(r.data.next) ? r.data.next : null;
      msg.textContent = n ? '내 인쇄 파일 작업입니다(다른 기기에서 요청한 것 포함, 최근 ' + n + '건' + (next ? ', 더 있음' : '') + ').' :
        '요청한 인쇄 파일 작업이 없습니다.';
      if (next) { more.hidden = false; more.onclick = function () { more.hidden = true; msg.textContent = '불러오는 중…'; loadJobPage(next); }; }
      /* 전체 목록을 받았으면 서버에 없는 브라우저 기록(지워진 작업)은 정리한다 */
      if (!before && !next) saveJobs(localJobs().filter(function (j) { return shown[j.id]; }));
      return true;
    }, function () { return false; });
  }
  function openJobs() {
    if (!srv.on) return;
    var dlg = $('dlg-jobs'), ul = $('jobs-list'), msg = $('jobs-msg');
    ul.textContent = ''; msg.textContent = '불러오는 중…'; $('jobs-more').hidden = true;
    if (!dlg.open) dlg.showModal();
    loadJobPage(null).then(function (ok) { if (!ok) openJobsLegacy(); });
  }
  function openJobsLegacy() {
    var ul = $('jobs-list'), msg = $('jobs-msg');
    ul.textContent = '';
    var list = localJobs();
    api('GET', '/api/notifications').then(function (r) {
      if (r.status === 200 && r.data && Array.isArray(r.data.items)) {
        r.data.items.forEach(function (it) {
          if (it && typeof it.job_id === 'string' && JOB_RE.test(it.job_id) && !list.some(function (j) { return j.id === it.job_id; }))
            list.push({ id: it.job_id, product_id: null, t: typeof it.created === 'number' ? it.created * 1000 : 0 });
        });
      }
    }, function () {}).then(function () {
      list = list.slice(0, 20);
      msg.textContent = list.length ? '서버의 작업 목록을 받지 못해 이 브라우저에서 요청한 작업과 알림에 나온 작업만 보입니다 (최근 ' + list.length + '건).' :
        '요청한 인쇄 파일 작업이 없습니다.';
      list.forEach(function (j) {
        var el = jobRow(j), row = el.row, b = el.b, sp = el.sp;
        api('GET', '/api/jobs/' + encodeURIComponent(j.id)).then(function (r) {
          var head = jobHead(j);
          if (r.status === 200 && r.data) {
            if (typeof r.data.issue_id === 'string' && /^[A-Za-z0-9_-]{1,80}$/.test(r.data.issue_id)) b.textContent = r.data.issue_id;
            sp.textContent = head + (STATE_KO[r.data.status] || '알 수 없는 상태') + (r.data.status === 'queued' && typeof r.data.ahead === 'number' ? ' (앞에 ' + r.data.ahead + '건)' : '');
            row.setAttribute('data-status', String(r.data.status).slice(0, 20));
          } else if (r.status === 404) { sp.textContent = head + '찾을 수 없음'; forgetJob(j.id); }
          else sp.textContent = head + '상태를 확인하지 못함';
        }, function () { sp.textContent = '상태를 확인하지 못함'; });
      });
    });
  }
  $('my-jobs').addEventListener('click', openJobs);
  $('jobs-close').addEventListener('click', function () { $('dlg-jobs').close(); });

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
      toast('템플릿 ' + pid + '을(를) 열었습니다. ' + (tpl && tpl.closed ? '편집 칸은 준비 중입니다' : '표시된 칸만 바꿀 수 있습니다'));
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
    mapFont: function (n, p) { return mapFont(n, p); },
    histInfo: function () { return { n: hist.length, chars: histChars, pool: poolById.size, hi: hi }; },
    server: function () { return { on: srv.on, designId: srv.designId, rev: srv.rev, dirty: srv.dirty, conflict: !!srv.conflict }; },
    issueSpec: function () { return issueSpec(); },
    preview: function () { return pv ? { state: pv.state, id: pv.id, current: pvCurrent(), ok: pvOk(), data: pv.data } : null; },
    slotPpi: function (n) { return tpl && tpl.objs[n] ? slotPpi(n) : null; },
    localJobs: function () { return localJobs(); }
  };
})();
