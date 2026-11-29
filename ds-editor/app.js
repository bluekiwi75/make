/* 디스(DS) 편집기 - Fabric.js v6 기반 경량 웹 편집기 (서버 없음) */
(function () {
  'use strict';

  var PRESETS = [
    { id: 'insta', name: '인스타 정사각형 1080×1080', w: 1080, h: 1080 },
    { id: 'story', name: '스토리 1080×1920', w: 1080, h: 1920 },
    { id: 'yt', name: '유튜브 썸네일 1280×720', w: 1280, h: 720 },
    { id: 'a4', name: 'A4 세로 (300DPI) 2480×3508', w: 2480, h: 3508 },
    { id: 'card', name: '명함 90×50mm (300DPI) 1063×591', w: 1063, h: 591 },
    { id: 'banner', name: '현수막 3:1 (미리보기) 3000×1000', w: 3000, h: 1000 },
    { id: 'custom', name: '직접 입력', w: 0, h: 0 }
  ];
  var STORE_KEY = 'ds-editor-v1';
  var DEFAULT_FONT = 'Noto Sans KR';

  var $ = function (id) { return document.getElementById(id); };
  var W = 1080, H = 1080, zoom = 1;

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
    toastTimer = setTimeout(function () { t.classList.remove('show'); }, 2200);
  }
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
    var w = parseInt($('cw').value, 10), h = parseInt($('ch').value, 10);
    if (!(w >= 100 && h >= 100 && w <= 20000 && h <= 20000)) { toast('가로·세로는 100~20000px 사이로 입력하세요'); return; }
    applySize(w, h); syncPresetSelect();
  });

  /* ---------- 글꼴 ---------- */
  function loadFont(family) {
    if (!document.fonts || !document.fonts.load) return Promise.resolve();
    return document.fonts.load('700 20px "' + family + '"').then(function () {
      return document.fonts.load('400 20px "' + family + '"');
    }).catch(function () {});
  }
  function refreshTextLayout() {
    canvas.getObjects().forEach(function (o) {
      if (isText(o)) { o.dirty = true; if (o.initDimensions) o.initDimensions(); }
    });
    canvas.requestRenderAll();
  }
  if (document.fonts && document.fonts.ready) document.fonts.ready.then(refreshTextLayout);

  /* ---------- 기록(실행 취소) / 자동 저장 ---------- */
  var hist = [], hi = -1, lock = false;
  function save() {
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify({ w: W, h: H, json: canvas.toJSON() }));
    } catch (e) { /* 저장 공간이 없거나 차단된 경우 무시 */ }
  }
  function updateUndo() {
    $('undo').disabled = hi <= 0;
    $('redo').disabled = hi >= hist.length - 1;
  }
  var snapNow = function () {
    if (lock) return;
    var s = JSON.stringify({ w: W, h: H, json: canvas.toJSON() });
    if (hist[hi] === s) return;
    hist = hist.slice(0, hi + 1);
    hist.push(s);
    if (hist.length > 60) hist.shift();
    hi = hist.length - 1;
    save(); updateUndo();
  };
  var snap = debounce(snapNow, 160);

  function usedFonts(json) {
    var out = {};
    (json.objects || []).forEach(function (o) { if (o.fontFamily) out[o.fontFamily] = 1; });
    return Object.keys(out);
  }
  function restoreState(state) {
    lock = true;
    return Promise.all(usedFonts(state.json).map(loadFont)).then(function () {
      return canvas.loadFromJSON(state.json);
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
    restoreState(JSON.parse(hist[i])).then(function () { hi = i; updateUndo(); save(); });
  }
  $('undo').addEventListener('click', function () { snapNow(); goto(hi - 1); });
  $('redo').addEventListener('click', function () { goto(hi + 1); });

  ['object:added', 'object:removed', 'object:modified', 'text:changed'].forEach(function (ev) {
    canvas.on(ev, function () { snap(); refreshLayersSoon(); });
  });

  /* ---------- 요소 추가 ---------- */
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
    if (isText(t) && !String(t.text || '').trim()) { canvas.remove(t); canvas.requestRenderAll(); refreshLayers(); }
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
      var k = btn.getAttribute('data-add');
      if (k === 'text') addText(); else if (k === 'blank') addBlankText(); else addShape(k);
    });
  });

  /* 그림: 긴 변 2000px로 줄여 가볍게 넣는다 (원본은 로컬 서버가 처리) */
  function isImg(f) { return f && /^image\//.test(f.type); }
  function readImage(file) {
    return new Promise(function (res, rej) {
      var url = URL.createObjectURL(file), img = new Image();
      img.onload = function () {
        var max = 2000, s = Math.min(1, max / Math.max(img.naturalWidth, img.naturalHeight));
        var c = document.createElement('canvas');
        c.width = Math.round(img.naturalWidth * s); c.height = Math.round(img.naturalHeight * s);
        c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
        URL.revokeObjectURL(url);
        res(c.toDataURL(file.type === 'image/png' ? 'image/png' : 'image/jpeg', 0.92));
      };
      img.onerror = function () { URL.revokeObjectURL(url); rej(new Error('read')); };
      img.src = url;
    });
  }
  function addImageFile(file) {
    if (!isImg(file)) { toast('그림 파일(JPG, PNG, GIF, WEBP)만 첨부할 수 있습니다'); return Promise.resolve(); }
    return readImage(file).then(function (data) { return fabric.FabricImage.fromURL(data); }).then(function (fi) {
      fi.set('dsName', file.name.slice(0, 30));
      fi.scale(Math.min(W * 0.7 / fi.width, H * 0.7 / fi.height, 1));
      place(fi);
    }).catch(function () { toast('그림을 읽지 못했습니다'); });
  }
  function addImageFiles(files) {
    var list = Array.prototype.slice.call(files || []).filter(isImg);
    if (!list.length) { toast('그림 파일(JPG, PNG, GIF, WEBP)만 첨부할 수 있습니다'); return; }
    list.reduce(function (p, f) { return p.then(function () { return addImageFile(f); }); }, Promise.resolve())
      .then(function () { toast('그림 ' + list.length + '장을 첨부했습니다'); });
  }
  function replaceImage(file) {
    var old = canvas.getActiveObject();
    if (!old || old.type !== 'image' || !isImg(file)) return;
    readImage(file).then(function (data) { return fabric.FabricImage.fromURL(data); }).then(function (fi) {
      var idx = canvas.getObjects().indexOf(old);
      fi.set({ left: old.left, top: old.top, angle: old.angle, opacity: old.opacity, dsName: old.dsName || file.name.slice(0, 30) });
      fi.scaleToWidth(old.getScaledWidth());
      canvas.remove(old);
      canvas.insertAt(idx, fi);
      canvas.setActiveObject(fi);
      canvas.requestRenderAll(); snap(); refreshLayers(); syncPanel();
      toast('그림을 교체했습니다 (위치와 크기 유지)');
    }).catch(function () { toast('그림을 읽지 못했습니다'); });
  }
  $('add-image').addEventListener('click', function () { $('img-file').click(); });
  $('img-file').addEventListener('change', function (e) { addImageFiles(e.target.files); e.target.value = ''; });
  $('replace-img').addEventListener('click', function () { $('img-replace').click(); });
  $('img-replace').addEventListener('change', function (e) { replaceImage(e.target.files[0]); e.target.value = ''; });
  var stage = $('stage');
  stage.addEventListener('dragover', function (e) { e.preventDefault(); stage.classList.add('drag'); });
  stage.addEventListener('dragleave', function () { stage.classList.remove('drag'); });
  stage.addEventListener('drop', function (e) {
    e.preventDefault(); stage.classList.remove('drag');
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) addImageFiles(e.dataTransfer.files);
  });
  document.addEventListener('paste', function (e) {
    var fs = e.clipboardData && e.clipboardData.files;
    if (fs && fs.length) { e.preventDefault(); addImageFiles(fs); }
  });

  $('bg').addEventListener('input', function (e) {
    canvas.set('backgroundColor', e.target.value);
    canvas.requestRenderAll(); snap();
  });

  /* ---------- 속성 패널 ---------- */
  function setProp(prop, val) {
    targets().forEach(function (o) { o.set(prop, val); o.dirty = true; });
    canvas.requestRenderAll(); snap();
  }
  function syncPanel() {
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
    canvas.on(ev, function () { syncPanel(); refreshLayers(); });
  });
  canvas.on('object:scaling', function () { /* 크기 조절 중에는 패널 갱신 생략 */ });

  $('txt').addEventListener('input', function (e) {
    var o = canvas.getActiveObject();
    if (!isText(o)) return;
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
    if (a) { fn(a); canvas.requestRenderAll(); snap(); refreshLayers(); }
  }
  $('front').addEventListener('click', function () { withActive(function (a) { canvas.bringObjectToFront(a); }); });
  $('back').addEventListener('click', function () { withActive(function (a) { canvas.sendObjectToBack(a); }); });
  $('fwd').addEventListener('click', function () { withActive(function (a) { canvas.bringObjectForward(a); }); });
  $('bwd').addEventListener('click', function () { withActive(function (a) { canvas.sendObjectBackwards(a); }); });

  function removeSelected() {
    var list = targets();
    if (!list.length) return;
    canvas.discardActiveObject();
    list.forEach(function (o) { canvas.remove(o); });
    canvas.requestRenderAll();
  }
  function duplicateSelected() {
    var a = canvas.getActiveObject();
    if (!a) return;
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
    ol.innerHTML = '';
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
    canvas.discardActiveObject(); canvas.requestRenderAll();
    var blob = dataUrlToBlob(canvas.toDataURL({ format: 'png', multiplier: 1 / zoom }));
    saveFile('ds-design-' + W + 'x' + H + '.png', blob).then(function (ok) {
      if (ok) toast('PNG를 저장했습니다 (' + W + '×' + H + ')');
    }, saveFailed);
  });
  $('save-json').addEventListener('click', function () {
    var payload = { app: 'ds-editor', version: 1, width: W, height: H, canvas: canvas.toJSON() };
    saveFile('ds-edit.json', new Blob([JSON.stringify(payload)], { type: 'application/json' })).then(function (ok) {
      if (ok) toast('편집 JSON을 저장했습니다');
    }, saveFailed);
  });
  $('load-json').addEventListener('click', function () { $('json-file').click(); });
  $('json-file').addEventListener('change', function (e) {
    var f = e.target.files[0]; e.target.value = '';
    if (!f) return;
    var r = new FileReader();
    r.onload = function () {
      try {
        var p = JSON.parse(r.result);
        if (p.app !== 'ds-editor' || !p.canvas) throw new Error('형식 오류');
        restoreState({ w: p.width, h: p.height, json: p.canvas }).then(function () { snapNow(); toast('불러왔습니다'); });
      } catch (err) { toast('디스 편집 JSON 파일이 아닙니다'); }
    };
    r.readAsText(f);
  });

  /* ---------- 샘플 가져오기 (배경 / 좌우 객체 / 텍스트를 레이어로 분리) ---------- */
  /* PSD 글꼴 이름 -> 편집기 글꼴/굵기 (없는 글꼴은 노토 산스로 대체) */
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
  function buildLayer(l) {
    if (l.kind === 'rect') {
      return new fabric.Rect({ left: l.x, top: l.y, width: l.w, height: l.h, fill: l.fill || 'transparent',
        stroke: l.stroke || null, strokeWidth: l.sw || 0, dsName: l.name });
    }
    if (l.kind === 'group') {
      var items = l.paths.map(function (p) {
        return new fabric.Path(p.d, { fill: p.fill || 'transparent', stroke: p.stroke || null, strokeWidth: p.sw || 0,
          opacity: p.op == null ? 1 : p.op, fillRule: p.eo ? 'evenodd' : 'nonzero', strokeLineJoin: 'round' });
      });
      return new fabric.Group(items, { dsName: l.name });
    }
    if (l.kind === 'text') {
      var f = l.font ? mapFont(l.font) : { family: DEFAULT_FONT, weight: '700' };
      var o = { width: Math.round(l.w * 1.3) + 10, fontSize: l.size, fontFamily: f.family, fontWeight: f.weight, fill: l.fill,
        lineHeight: 1, dsName: l.name, opacity: l.op == null ? 1 : l.op, charSpacing: l.spacing || 0 };
      if (l.cx != null) {   /* PSD: 중심 기준으로 놓고 회전 적용 */
        o.originX = 'center'; o.originY = 'center'; o.left = l.cx; o.top = l.cy; o.textAlign = 'center'; o.angle = l.angle || 0;
        o.width = Math.round(l.w * 1.15) + 12;
      } else { o.left = l.x; o.top = l.y; o.textAlign = 'left'; }
      if (l.stroke && l.sw) { o.stroke = l.stroke; o.strokeWidth = l.sw * 2; o.paintFirst = 'stroke'; o.strokeLineJoin = 'round'; }
      var t = new fabric.Textbox(l.text, o);
      if (l.glow && l.glow_size) t.set('shadow', new fabric.Shadow({ color: l.glow, blur: l.glow_size * 1.5, offsetX: 0, offsetY: 0 }));
      if (l.cx != null && l.size) {   /* 글꼴이 달라 폭이 어긋나면 원본 글자 폭에 맞춰 크기를 보정 */
        var rad = (l.angle || 0) * Math.PI / 180;
        var target = Math.max(10, (l.w - Math.abs(Math.sin(rad)) * l.size) / Math.max(0.5, Math.cos(rad)));
        t.initDimensions();
        var cur = t.calcTextWidth();
        if (cur > 0) { var k = Math.min(1.25, Math.max(0.6, target / cur)); if (Math.abs(k - 1) > 0.03) { t.set('fontSize', l.size * k); t.initDimensions(); } }
      }
      return t;
    }
    return null;
  }
  /* 이미지 레이어는 비동기로 불러온다 */
  function buildLayerAsync(l) {
    if (l.kind === 'image') {
      return fabric.FabricImage.fromURL(l.src).then(function (fi) {
        fi.set({ left: l.x, top: l.y, dsName: l.name, opacity: l.op == null ? 1 : l.op });
        if (l.w && fi.width) fi.scaleToWidth(l.w);
        return fi;
      });
    }
    return Promise.resolve(buildLayer(l));
  }
  function loadSample(s) {
    var fams = {}; s.layers.forEach(function (l) { if (l.kind === 'text') fams[(l.font ? mapFont(l.font).family : DEFAULT_FONT)] = 1; });
    return Promise.all(Object.keys(fams).concat([DEFAULT_FONT]).map(loadFont)).then(function () {
      canvas.discardActiveObject();
      canvas.clear();
      canvas.set('backgroundColor', '#ffffff');
      applySize(s.w, s.h, true);
      return Promise.all(s.layers.map(buildLayerAsync)).then(function (objs) {
        objs.forEach(function (o) { if (o) canvas.add(o); });
      });
    }).then(function () {
      canvas.requestRenderAll();
      $('bg').value = '#ffffff';
      syncPresetSelect(); syncPanel(); refreshLayers(); refreshTextLayout();
      snapNow();
      toast('샘플을 레이어로 가져왔습니다 (' + s.layers.length + '개) · 취소로 되돌릴 수 있습니다');
    });
  }
  (function () {
    var sel = $('load-sample'), list = window.DS_SAMPLES || [];
    list.forEach(function (s, i) { var o = document.createElement('option'); o.value = i; o.textContent = s.name; sel.appendChild(o); });
    sel.addEventListener('change', function () {
      var s = list[parseInt(sel.value, 10)];
      sel.value = '';
      if (!s) return;
      loadSample(s).catch(function (e) { console.error(e); toast('샘플을 불러오지 못했습니다'); });
    });
  })();
  $('ungroup').addEventListener('click', function () {
    var g = canvas.getActiveObject();
    if (!g || g.type !== 'group') return;
    var kids = g.removeAll();
    canvas.discardActiveObject();
    canvas.remove(g);
    kids.forEach(function (k, i) { k.set('dsName', (g.dsName || '개체') + ' ' + (i + 1)); canvas.add(k); k.setCoords(); });
    canvas.requestRenderAll(); snap(); refreshLayers(); syncPanel();
    toast('그룹을 풀었습니다. 조각을 개별로 선택해 편집하세요');
  });

  /* ---------- 단축키 ---------- */
  document.addEventListener('keydown', function (e) {
    var tag = (e.target && e.target.tagName) || '';
    if (/INPUT|SELECT|TEXTAREA/.test(tag)) return;
    var a = canvas.getActiveObject();
    if (a && a.isEditing) return;
    var mod = e.ctrlKey || e.metaKey, k = e.key.toLowerCase();
    if (mod && k === 'z') { e.preventDefault(); if (e.shiftKey) goto(hi + 1); else { snapNow(); goto(hi - 1); } }
    else if (mod && k === 'y') { e.preventDefault(); goto(hi + 1); }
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
  function start() {
    var saved = null;
    try { saved = JSON.parse(localStorage.getItem(STORE_KEY) || 'null'); } catch (e) { saved = null; }
    if (saved && saved.json) {
      restoreState(saved).then(function () { snapNow(); });
    } else {
      applySize(1080, 1080, true);
      syncPresetSelect();
      loadFont(DEFAULT_FONT).then(function () {
        var t = new fabric.Textbox('디스 편집기', {
          width: 880, fontSize: 110, fontFamily: DEFAULT_FONT, fontWeight: '900',
          fill: '#17181c', textAlign: 'center', lineHeight: 1.2
        });
        var s = new fabric.Textbox('텍스트·도형·이미지를 추가해 보세요', {
          width: 880, fontSize: 44, fontFamily: DEFAULT_FONT, fontWeight: '400',
          fill: '#6a707c', textAlign: 'center'
        });
        var bar = new fabric.Rect({ width: 160, height: 12, fill: '#2f5bff' });
        canvas.add(t, s, bar);
        t.set({ left: 100, top: 400 }); s.set({ left: 100, top: 590 }); bar.set({ left: 460, top: 540 });
        canvas.discardActiveObject();
        canvas.requestRenderAll();
        refreshLayers(); snapNow();
      });
    }
    syncPanel(); refreshLayers(); updateUndo();
  }
  syncPresetSelect();
  start();

  window.__ds = { canvas: canvas, getSize: function () { return { w: W, h: H, zoom: zoom }; } };
})();
