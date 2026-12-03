#!/usr/bin/env python3
"""디스(DS) 일괄 변환기: 원본 AI·PSD 파일을 편집기용 레이어 JSON으로 미리 만들어 둔다.

내 노트북(로컬)에서 실행합니다. 원본(PSD 100MB 이상 포함)은 그대로 두고, 웹용 축소본은 프로그램이 자동으로 만듭니다. 중간에 멈춰도 이어서 실행되고(SQLite 기록), 실패한 파일은 사유와 함께 남습니다.

  1) 점검     python3 -I tools/ds_batch.py scan   원본폴더 --db ds.sqlite
  2) 시험     python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --pilot 200
     목록만    python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --list 상위300.txt   (상품 번호 또는 경로, D41 3단계)
  3) 전체     python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --workers 4
  4) 보고서   python3 -I tools/ds_batch.py report 결과폴더 --db ds.sqlite   (결과폴더/report.html, survey.json, failures.csv)
     report.html의 "결정 점검 요약"과 "실태 조사 표"가 DECISIONS의 가정(D02·D03·D05·D11·D12·D13-1·D15)을 숫자로 보여 줍니다.
     PSD 색 모드·ppi·화소 크기는 scan 단계에서 파일 머리만 읽어 전체를 셉니다(빠름). 나머지는 run으로 변환한 파일만 셉니다.

필요: Python 3.9+, pdfplumber, pypdf, psd-tools, poppler(pdftoppm). 선택: ghostscript(PDF 호환 없이 저장된 옛 AI)
원본 파일은 읽기만 하며 수정하지 않습니다.
"""
import argparse, csv, hashlib, html, json, os, random, shutil, signal, sqlite3, struct, subprocess, sys, tempfile, time, unicodedata
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
EXTS = ('ai', 'psd')   # 벡터는 AI, 래스터 레이어는 PSD만 대상 (EPS·CDR·PDF 제외)
SCHEMA = """CREATE TABLE IF NOT EXISTS files(
  path TEXT PRIMARY KEY, ext TEXT, kind TEXT, size INTEGER, status TEXT DEFAULT 'pending',
  note TEXT, secs REAL, paths INTEGER, texts INTEGER, rasters INTEGER, fonts TEXT, out_id TEXT, updated REAL)"""
# A02에서 추가한 열. 옛 DB(이 열이 없는 것)를 열면 자동으로 덧붙인다(기존 행은 NULL).
#   stem: 확장자를 뺀 파일 이름(NFC). hdr: scan이 머리 부분만 읽어 얻은 사실(JSON). meta: run이 변환하며 얻은 사실(JSON).
EXTRA_COLS = (('stem', 'TEXT'), ('hdr', 'TEXT'), ('meta', 'TEXT'))
PSD_MODES = {0: 'Bitmap', 1: 'Grayscale', 2: 'Indexed', 3: 'RGB', 4: 'CMYK', 7: 'Multichannel', 8: 'Duotone', 9: 'Lab'}


def db_open(p):
    con = sqlite3.connect(p)
    con.execute(SCHEMA)
    have = {r[1] for r in con.execute('PRAGMA table_info(files)')}
    for name, typ in EXTRA_COLS:
        if name not in have:
            con.execute('ALTER TABLE files ADD COLUMN %s %s' % (name, typ))
    con.commit()
    return con


def stem_of(path):
    nm = os.path.basename(path)
    return unicodedata.normalize('NFC', nm.rsplit('.', 1)[0] if '.' in nm else nm)


def psd_header(path):
    """PSD의 머리 부분만 읽는다(레이어 그림은 읽지 않음, 수백 MB 파일도 수 ms).
    반환: {mode, depth, ch, px:[w,h], ppi, layers_raw} 또는 None"""
    try:
        with open(path, 'rb') as f:
            h = f.read(26)
            if len(h) < 26 or h[:4] != b'8BPS': return None
            ver = struct.unpack('>H', h[4:6])[0]
            ch, H, W, depth, mode = struct.unpack('>HIIHH', h[12:26])
            r = {'mode': PSD_MODES.get(mode, str(mode)), 'depth': depth, 'ch': ch, 'px': [W, H], 'psb': ver == 2}
            f.seek(struct.unpack('>I', f.read(4))[0], 1)             # 색 모드 데이터
            ir_len = struct.unpack('>I', f.read(4))[0]
            end = f.tell() + ir_len
            while f.tell() + 12 <= end:
                if f.read(4) not in (b'8BIM', b'MeSa', b'AgHg', b'PHUT', b'DCSR'): break
                rid = struct.unpack('>H', f.read(2))[0]
                nl = f.read(1)[0]; f.seek(nl + ((1 + nl) % 2), 1)     # 짝수로 채운 파스칼 문자열
                sz = struct.unpack('>I', f.read(4))[0]
                if rid == 0x03ED and sz >= 16:                          # ResolutionInfo: 16.16 고정소수 ppi
                    d = f.read(16)
                    r['ppi'] = round(struct.unpack('>I', d[0:4])[0] / 65536.0, 2)
                    f.seek(sz - 16 + (sz % 2), 1)
                else:
                    f.seek(sz + (sz % 2), 1)
            f.seek(end)
            n = 8 if ver == 2 else 4
            lm = f.read(n)
            if len(lm) == n and int.from_bytes(lm, 'big') > 0:
                li = f.read(n)
                if len(li) == n and int.from_bytes(li, 'big') > 0:
                    r['layers_raw'] = abs(struct.unpack('>h', f.read(2))[0])   # 그룹 표시 레코드 포함 개수
                else:
                    r['layers_raw'] = 0
            return r
    except (OSError, struct.error, IndexError):
        return None


def ai_header(path, kind):
    """AI의 머리 부분: PDF 판 번호, 옛 PS형이면 만든 프로그램 판(%%Creator)."""
    try:
        with open(path, 'rb') as f:
            head = f.read(65536)
    except OSError:
        return None
    r = {}
    if kind == 'ai_pdf':
        r['pdf'] = head[5:8].decode('latin1', 'replace')
    for line in head.split(b'\n')[:400]:
        line = line.strip(b'\r')
        if line.startswith(b'%%Creator:'):
            r['creator'] = line[10:].decode('latin1', 'replace').strip()[:60]; break
    return r


def sniff(path, ext):
    """파일 종류를 헤더로 판별: ai_pdf(PDF 호환 AI), ai_ps(옛 PS형 AI), psd, other"""
    try:
        with open(path, 'rb') as f:
            head = f.read(16)
    except OSError:
        return 'unreadable'
    if ext == 'ai':
        if head.startswith(b'%PDF'): return 'ai_pdf'
        if head.startswith(b'%!PS'): return 'ai_ps'
        return 'other'
    if ext == 'psd': return 'psd' if head.startswith(b'8BPS') else 'other'
    return 'other'


def header_facts(path, ext, kind):
    if ext == 'psd' and kind == 'psd': return psd_header(path)
    if ext == 'ai' and kind in ('ai_pdf', 'ai_ps'): return ai_header(path, kind)
    return None


# ---------------------------------------------------------------- 점검
def cmd_scan(a):
    con = db_open(a.db)
    t0 = time.time(); n = 0
    have = {p: (sz, h is not None) for p, sz, h in con.execute('SELECT path,size,hdr FROM files')}
    for root, _, names in os.walk(a.src):
        for nm in names:
            ext = nm.rsplit('.', 1)[-1].lower() if '.' in nm else ''
            if ext not in EXTS: continue
            p = os.path.join(root, nm)
            try: size = os.path.getsize(p)
            except OSError: continue
            old = have.get(p)
            if old is None:
                kind = sniff(p, ext)
                con.execute('INSERT OR IGNORE INTO files(path,ext,kind,size,stem,hdr) VALUES(?,?,?,?,?,?)',
                            (p, ext, kind, size, stem_of(p), json.dumps(header_facts(p, ext, kind), ensure_ascii=False)))
            elif not old[1] or old[0] != size:      # 옛 DB의 행 또는 크기가 바뀐 파일: 머리 정보만 채운다(상태는 그대로)
                kind = sniff(p, ext)
                con.execute('UPDATE files SET kind=?,size=?,stem=?,hdr=? WHERE path=?',
                            (kind, size, stem_of(p), json.dumps(header_facts(p, ext, kind), ensure_ascii=False), p))
            n += 1
            if n % 5000 == 0: con.commit(); print('  ...', n)
    con.commit()
    print('점검 완료: %d개 (%.1f초)' % (n, time.time() - t0))
    rows = con.execute('SELECT ext,kind,COUNT(*),SUM(size) FROM files GROUP BY ext,kind ORDER BY 3 DESC').fetchall()
    print('%-5s %-8s %8s %10s' % ('확장자', '종류', '개수', '용량(GB)'))
    for ext, kind, c, sz in rows:
        print('%-5s %-8s %8d %10.1f' % (ext, kind, c, (sz or 0) / 1e9))
    total = con.execute('SELECT COUNT(*),SUM(size) FROM files').fetchone()
    print('합계 %d개, %.1f GB' % (total[0], (total[1] or 0) / 1e9))
    print('변환 대상: AI(PDF 호환), PSD. ai_ps는 PDF 호환 없이 저장된 옛 AI로 Ghostscript가 있어야 변환됩니다.')
    modes = Counter()
    for (h,) in con.execute("SELECT hdr FROM files WHERE ext='psd' AND hdr IS NOT NULL AND hdr!='null'"):
        modes[json.loads(h).get('mode')] += 1
    if modes:
        print('PSD 색 모드(머리 정보): ' + ', '.join('%s %d' % kv for kv in modes.most_common()))
    print('다음: run --pilot 200 으로 표본 변환 → report 로 report.html(실태 조사 표) 생성')


# ---------------------------------------------------------------- 변환(작업자)
class Timeout(Exception):
    pass


def _alarm(sig, frm):
    raise Timeout('시간 초과')


def sh(cmd, timeout):
    r = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or b'').decode('utf8', 'replace').strip().splitlines()[-1:][0][:200] if r.stderr else 'exit %d' % r.returncode)


def preview_png(pdf, info, dst, width=800):
    x0, t0, x1, b1 = info['area_pt']
    wpt = max(x1 - x0, 1)
    dpi = max(10, min(300, width / (wpt / 72)))
    k = dpi / 72
    sh(['pdftoppm', '-r', '%.2f' % dpi, '-x', str(int(x0 * k)), '-y', str(int(t0 * k)), '-W', str(int(wpt * k) + 1),
        '-H', str(int((b1 - t0) * k) + 1), '-png', '-singlefile', pdf, dst[:-4]], 60)


def work_pdf(pdf_path, out, oid, S):
    import ai_to_ds
    data, info = ai_to_ds.convert(pdf_path, S)
    mark_font_substituted(data)
    with open(os.path.join(out, 'layers', oid + '.json'), 'w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    try: preview_png(pdf_path, info, os.path.join(out, 'preview', oid + '.png'))
    except Exception as e: info['preview_err'] = str(e)[:80]
    note = ''
    if info['rasters']: note = '래스터 이미지 %d개 포함(레이어로 미분리)' % info['rasters']
    if info['paths'] + info['texts'] == 0: note = '추출된 객체 없음'
    info['meta'] = {k: info.get(k) for k in AI_META}
    info['meta']['layers_n'] = len(data['layers'])
    info['meta']['text_names'] = [l['name'] for l in data['layers'] if l['kind'] == 'text']
    return ('partial' if note else 'ok'), note, info


# ai_to_ds.convert()의 info에서 실태 조사용으로 남기는 키
AI_META = ('area_mm', 'area_src', 'page_pt', 'outside_mm', 'chars', 'texts', 'paths', 'rasters', 'raster_ppi_min',
           'spots', 'transparency', 'rgb', 'pages', 'creator', 'pdf_version', 'alpha_probe',
           'text_align_known', 'text_align_unknown', 'text_blocked', 'text_rotated')


def mark_font_substituted(data):
    """A23: 템플릿 JSON에 font_substituted(글자 레이어의 원본 글꼴 중 대응표(인쇄 경로)에 없어 대체 글꼴로 표시·인쇄되는 것이 있음)를 싣는다.
    편집기는 이 값으로 "대체 글꼴" 안내를 보이고, 대기열 템플릿 API가 그대로 넘긴다. 대응표를 읽지 못하면 키를 넣지 않는다."""
    import ds_config
    try:
        t = ds_config.load_font_table()
    except ds_config.ConfigError:
        return data
    subs = sorted({l.get('font') or '' for l in data.get('layers') or [] if l.get('kind') == 'text'
                   and ds_config.map_font(t, l.get('font') or '', True)['substituted']})
    data['font_substituted'] = bool(subs)
    if subs: data['fonts_substituted'] = [x for x in subs if x][:20]
    return data


def _psd_text_extra(l):
    """글자 레이어의 글꼴/크기/색/회전/자간을 가능한 만큼 읽는다 (실패해도 무시).
    크기는 글자 설정값에 변형(transform) 배율을 곱한 실제 크기이다."""
    import math
    r = {'size': None, 'fill': None, 'font': None, 'angle': 0.0, 'spacing': 0, 'caps': False,
         'stroke': None, 'sw': 0, 'glow': None, 'glow_size': 0}
    try:
        ss = l.engine_dict['StyleRun']['RunArray'][0]['StyleSheet']['StyleSheetData']
        fs = float(ss['FontSize'])
        try:
            t = l.transform                      # (xx, xy, yx, yy, tx, ty)
            k = math.hypot(t[0], t[1]) or 1.0
            r['angle'] = round(math.degrees(math.atan2(t[1], t[0])), 2)
        except Exception:
            k = 1.0
        r['size'] = fs * k
        try: r['spacing'] = int(ss.get('Tracking', 0) or 0)
        except Exception: pass
        r['caps'] = int(ss.get('FontCaps', 0) or 0) >= 1
        v = ss['FillColor']['Values']          # [A, R, G, B] (0~1)
        r['fill'] = '#%02x%02x%02x' % tuple(int(round(255 * float(c))) for c in v[1:4])
        r['font'] = str(l.resource_dict['FontSet'][int(ss['Font'])]['Name']).strip("'\" ")
    except Exception:
        pass
    try:   # 레이어 효과: 바깥쪽 선(Stroke), 바깥 광선(OuterGlow)
        def col(c):
            return '#%02x%02x%02x' % tuple(int(round(float(c[k]))) for k in (b'Rd  ', b'Grn ', b'Bl  '))
        for e in l.effects:
            nm = type(e).__name__
            if nm == 'Stroke' and e.enabled:
                r['stroke'] = col(e.color); r['sw'] = float(e.size)
            elif nm == 'OuterGlow' and e.enabled:
                r['glow'] = col(e.color); r['glow_size'] = float(e.size)
    except Exception:
        pass
    return r


def work_psd(path, out, oid, S, max_px=2000):
    """PSD(100MB 이상 포함): 레이어별로 웹용 크기(긴 변 max_px)로 줄여 저장한다. 원본은 수정하지 않는다."""
    from psd_tools import PSDImage
    psd = PSDImage.open(path)
    W, H = psd.width, psd.height
    s = min(1.0, float(max_px) / max(W, H))
    os.makedirs(os.path.join(out, 'assets', oid), exist_ok=True)
    layers, fonts, n_text, n_img = [], set(), 0, 0
    st = Counter()
    for l in psd.descendants():                 # 실태 조사용 집계(숨긴 레이어 포함)
        k = l.kind
        if l.is_group(): st['groups'] += 1; continue
        st['layers'] += 1
        if not l.is_visible(): st['hidden'] += 1
        if k == 'type': st['type_layers'] += 1
        elif k == 'smartobject': st['smart'] += 1
        elif k == 'shape': st['shape'] += 1
        elif k != 'pixel': st['adjust'] += 1    # 조정·채우기 레이어
        try:
            if l.has_effects() and any(getattr(e, 'enabled', True) for e in l.effects): st['effects'] += 1
        except Exception: pass
        try:
            if l.has_mask() or l.has_vector_mask(): st['masks'] += 1
        except Exception: pass
        try:
            if getattr(l, 'clipping', False): st['clipped'] += 1
        except Exception: pass
        try:
            if str(getattr(l.blend_mode, 'name', l.blend_mode)).upper() not in ('NORMAL', 'PASS_THROUGH'): st['blend'] += 1
        except Exception: pass
    for i, l in enumerate(psd.descendants()):
        # is_visible(): 부모 그룹이 숨겨져 있으면 거짓 (l.visible은 레이어 자신만 봄, REVIEW C5)
        if l.is_group() or not l.is_visible(): continue
        x, y = round(l.left * s, 1), round(l.top * s, 1)
        w, h = round(l.width * s, 1), round(l.height * s, 1)
        if l.kind == 'type':
            n_text += 1
            ex = _psd_text_extra(l)
            if ex['font']: fonts.add(ex['font'])
            layers.append({'kind': 'text', 'name': l.name, 'text': ((l.text or '').upper() if ex['caps'] else (l.text or '')).replace('\r', '\n'), 'x': x, 'y': y, 'w': w, 'h': h,
                           'stroke': ex['stroke'], 'sw': round(ex['sw'] * s, 2), 'glow': ex['glow'], 'glow_size': round(ex['glow_size'] * s, 2),
                           'cx': round((l.left + l.width / 2.0) * s, 1), 'cy': round((l.top + l.height / 2.0) * s, 1),
                           'angle': ex['angle'], 'spacing': ex['spacing'], 'font': ex['font'],
                           'size': round((ex['size'] * s) if ex['size'] else max(h * 0.8, 8), 1), 'fill': ex['fill'] or '#000000',
                           'op': round(l.opacity / 255.0, 2) if l.opacity is not None else 1})
        else:
            if l.width <= 0 or l.height <= 0: continue
            im = l.topil()
            if im is None: continue
            if im.mode not in ('RGB', 'RGBA', 'L', 'LA', 'P'):   # CMYK·Lab 등은 PNG로 못 쓴다: 웹용 RGB(+알파)로 바꾼다
                a_ = None
                try: a_ = l.topil(channel=-1)
                except Exception: pass
                im = im.convert('RGB')
                if a_ is not None and a_.size == im.size: im.putalpha(a_)
            if s < 1: im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))))
            fn = os.path.join('assets', oid, '%d.png' % i)
            im.save(os.path.join(out, fn), optimize=False); n_img += 1
            layers.append({'kind': 'image', 'name': l.name, 'x': x, 'y': y, 'w': w, 'h': h, 'src': fn.replace(os.sep, '/'),
                           'op': round(l.opacity / 255.0, 2) if l.opacity is not None else 1})
            del im
    if not layers:  # 레이어가 없는 PSD는 합성 이미지 한 장으로 가져온다
        im = psd.topil()
        if im is not None:
            if s < 1: im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))))
            if im.mode not in ('RGB', 'RGBA', 'L', 'LA', 'P'): im = im.convert('RGB')
            fn = os.path.join('assets', oid, 'flat.png'); im.save(os.path.join(out, fn)); n_img += 1
            layers.append({'kind': 'image', 'name': '합성 이미지', 'x': 0, 'y': 0, 'w': round(W * s), 'h': round(H * s), 'src': fn.replace(os.sep, '/')})
    data = {'w': round(W * s), 'h': round(H * s), 'scale': s, 'orig': [W, H], 'layers': layers}
    mark_font_substituted(data)
    with open(os.path.join(out, 'layers', oid + '.json'), 'w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    pv_note = ''; tac = None
    try:  # 미리보기: 파일에 저장된 합성 이미지(빠름). 아주 크면 내장 썸네일만 사용
        pv = psd.topil() if W * H <= 180e6 else None
        if pv is None: raise RuntimeError('크기가 커서 합성 미리보기 생략')
        if pv.mode == 'CMYK':   # 잉크 총량(D05): 긴 변 1200px로 줄인 합성 그림의 상위 1% 값(근사)
            try:
                import numpy as np
                t = pv.copy(); t.thumbnail((1200, 1200))
                tac = round(float(np.percentile(np.asarray(t, dtype=np.uint16).sum(axis=2), 99)) * 100 / 255, 1)
            except Exception:
                tac = None
        pv.thumbnail((800, 800)); pv.convert('RGB').save(os.path.join(out, 'preview', oid + '.png')); del pv
    except Exception as e:
        pv_note = ' / 미리보기 없음'
    info = {'paths': 0, 'texts': n_text, 'rasters': n_img, 'fonts': sorted(fonts), 'px': [W, H]}
    ppi = None
    try:
        from psd_tools.constants import Resource
        ri = psd.image_resources.get_data(Resource.RESOLUTION_INFO)
        if ri is not None: ppi = round(ri.horizontal / 65536.0, 2)
    except Exception:
        pass
    try: cm = PSD_MODES.get(int(psd.color_mode), str(psd.color_mode))
    except (TypeError, ValueError): cm = str(psd.color_mode)
    info['meta'] = dict(st, mode=cm,
                        depth=psd.depth, px=[W, H], ppi=ppi, tac_p99=tac, texts=n_text, images=n_img,
                        text_names=[l['name'] for l in layers if l['kind'] == 'text'],
                        image_names=[l['name'] for l in layers if l['kind'] == 'image'])
    info['meta'].update(psd_render_check(psd))
    rn = info['meta'].get('psd_render')
    note = '' if rn == 'layers' else ' / 렌더 판정 %s(%s)' % (rn, info['meta'].get('psd_render_why', ''))
    return 'ok', '글자 %d, 이미지 레이어 %d, 원본 %dx%d를 %dx%d로 축소%s%s' % (n_text, n_img, W, H, data['w'], data['h'], pv_note, note), info


def psd_render_check(psd, cfg=None):
    """A35: 렌더러(render_job)가 반영 못 하는 요소와, 레이어 합성 vs PSD에 저장된 합성 그림의 차이로 카탈로그 렌더 방식을 정한다.
    -> {'psd_render': 'layers'|'flat'|'disabled', 'psd_render_why', 'psd_issues': [...], 'psd_diff_pct'}
    layers: 반영 못 하는 요소가 없거나 차이가 기준(DS_PSD_DIFF_MAX_PCT, 2%) 이하 -> 편집 가능
    flat: 차이가 기준을 넘음 -> 저장된 합성 그림만 쓰고 편집 칸 없음(카탈로그가 editable을 비움)
    disabled: 지원하지 않는 색 모드이거나, 비교할 합성 그림이 없음 -> 카탈로그에서 뺌"""
    try:
        import ds_config, render_job
        cfg = cfg or ds_config.load()
        try: cm = int(psd.color_mode)
        except (TypeError, ValueError): cm = -1
        if cm not in render_job.PSD_MODES:
            return {'psd_render': 'disabled', 'psd_render_why': '지원하지 않는 색 모드(%s)' % PSD_MODES.get(cm, cm), 'psd_issues': [], 'psd_diff_pct': None}
        mode = 'cmyk' if cm == 4 else 'rgb'
        iss = ['%s: %s' % x for x in render_job.psd_support(psd, mode)]
        if not iss:
            return {'psd_render': 'layers', 'psd_render_why': '반영 못 하는 요소 없음', 'psd_issues': [], 'psd_diff_pct': None}
        pct, how = render_job.psd_diff(psd, mode, cfg)
        if pct is None: rn = 'disabled'
        elif pct <= cfg['psd_diff_max_pct']: rn = 'layers'
        else: rn = 'flat'
        return {'psd_render': rn, 'psd_render_why': how, 'psd_issues': iss[:20], 'psd_diff_pct': None if pct is None else round(pct, 3)}
    except Exception as e:      # 판정 실패는 조용히 넘기지 않는다: 카탈로그가 빼도록 disabled
        return {'psd_render': 'disabled', 'psd_render_why': '판정 실패: %s' % str(e)[:120], 'psd_issues': [], 'psd_diff_pct': None}


def convert_one(job):
    path, ext, kind, out, S, timeout, max_px = job
    oid = hashlib.sha1(path.encode('utf8', 'replace')).hexdigest()[:12]
    t0 = time.time()
    use_alarm = hasattr(signal, 'SIGALRM')     # 윈도우에는 없음: 그땐 외부 프로그램 제한 시간만 적용
    if use_alarm:
        signal.signal(signal.SIGALRM, _alarm); signal.setitimer(signal.ITIMER_REAL, timeout)
    tmp = None
    try:
        if kind == 'psd':
            st, note, info = work_psd(path, out, oid, S, max_px)
        elif kind == 'ai_pdf':
            st, note, info = work_pdf(path, out, oid, S)
        elif kind == 'ai_ps':
            if not shutil.which('gs'):
                return path, oid, 'skip', 'PDF 호환 없이 저장된 옛 AI (Ghostscript 필요)', {}, time.time() - t0
            fd, tmp = tempfile.mkstemp(suffix='.pdf'); os.close(fd)
            sh(['gs', '-q', '-dNOPAUSE', '-dBATCH', '-dSAFER', '-sDEVICE=pdfwrite', '-dEPSCrop', '-sOutputFile=' + tmp, path], timeout)
            st, note, info = work_pdf(tmp, out, oid, S)
        else:
            return path, oid, 'fail', '지원하지 않는 형식(헤더 불일치)', {}, time.time() - t0
        return path, oid, st, note, info, time.time() - t0
    except Timeout:
        return path, oid, 'fail', '시간 초과(%ds)' % timeout, {}, time.time() - t0
    except MemoryError:
        return path, oid, 'fail', '메모리 부족(PSD가 너무 큼: --psd-workers를 줄이세요)', {}, time.time() - t0
    except Exception as e:
        return path, oid, 'fail', ('%s: %s' % (type(e).__name__, e))[:200], {}, time.time() - t0
    finally:
        if use_alarm: signal.setitimer(signal.ITIMER_REAL, 0)
        if tmp and os.path.exists(tmp): os.remove(tmp)


# ---------------------------------------------------------------- 실행
def read_list(path):
    """--list 파일: 한 줄에 상품 번호 또는 원본 경로 하나. 빈 줄·#으로 시작하는 줄은 무시, CSV면 첫 칸만(머리줄 '상품번호'·'path' 등 무시).
    -> 고유 항목 목록(순서 유지)"""
    out, seen = [], set()
    with open(path, encoding='utf-8-sig') as f:
        first = True
        for line in f:
            v = line.strip()
            if not v or v.startswith('#'): continue
            if ',' in v and not os.path.exists(v): v = next(csv.reader([v]))[0].strip()
            head, first = first, False
            if head and v.lower() in ('상품번호', '상품 번호', 'product_id', 'path', '경로'): continue
            v = unicodedata.normalize('NFC', v)
            if v and v not in seen:
                seen.add(v); out.append(v)
    return out


def filter_by_list(con, rows, list_path, src):
    """변환 대상(rows)을 목록에 있는 것만으로 줄인다. 경로(/ 또는 확장자 .ai/.psd가 있음)는 그 파일, 그 밖은 상품 번호(파일 이름 줄기)로
    찾는다. 목록에 있으나 DB(scan)에 없는 항목, 이미 변환된 항목을 보고한다. 목록 파일을 못 읽으면 None"""
    try:
        items = read_list(list_path)
    except (OSError, UnicodeDecodeError) as e:
        print('목록 파일을 읽지 못했습니다: %s (%s)' % (list_path, type(e).__name__)); return None
    allp = {}
    for p, ext, st, stem in con.execute('SELECT path,ext,status,stem FROM files'):
        allp[p] = (ext, st, stem if stem is not None else stem_of(p))
    by_stem = {}
    for p, (ext, st, stem) in allp.items():
        by_stem.setdefault(stem, []).append(p)
    want, missing, done_already = set(), [], []
    for v in items:
        is_path = '/' in v or os.sep in v or v.lower().endswith(('.ai', '.psd'))
        if is_path:
            cands = [v, os.path.normpath(os.path.join(src, v)), os.path.abspath(v)]
            hit = next((c for c in cands if c in allp), None)
            hits = [hit] if hit else []
        else:
            hits = by_stem.get(v, [])
        if not hits:
            missing.append(v); continue
        want.update(hits)
        for h in hits:
            if allp[h][1] not in ('pending',): done_already.append('%s(%s)' % (h, allp[h][1]))
    kept = [r for r in rows if r[0] in want]
    print('목록 %s: 항목 %d개 → 파일 %d개 일치, 이번 변환 대상 %d개' % (list_path, len(items), len(want), len(kept)))
    if missing:
        print('  목록에 있으나 scan 결과에 없는 항목 %d개(오타·다른 폴더·scan 전): %s%s' % (
            len(missing), ', '.join(missing[:20]), ' …' if len(missing) > 20 else ''))
    if done_already:
        print('  이미 처리된 파일 %d개는 다시 변환하지 않음(실패 건은 --retry-failed): %s%s' % (
            len(done_already), ', '.join(os.path.basename(x) for x in done_already[:10]), ' …' if len(done_already) > 10 else ''))
    return kept


def cmd_run(a):
    con = db_open(a.db)
    if con.execute('SELECT COUNT(*) FROM files').fetchone()[0] == 0:
        print('먼저 scan을 실행합니다'); cmd_scan(a)
    for d in ('layers', 'preview', 'assets'): os.makedirs(os.path.join(a.out, d), exist_ok=True)
    states = ('pending', 'fail') if a.retry_failed else ('pending',)
    exts = tuple(x.strip() for x in a.ext.split(',')) if a.ext else EXTS
    q = 'SELECT path,ext,kind FROM files WHERE status IN (%s) AND ext IN (%s)' % (','.join('?' * len(states)), ','.join('?' * len(exts)))
    rows = con.execute(q, states + exts).fetchall()
    if getattr(a, 'resurvey', False):   # 옛 판으로 변환해 실태 정보(meta)가 없는 성공 건도 다시 변환
        rows += con.execute("SELECT path,ext,kind FROM files WHERE status IN ('ok','partial') AND meta IS NULL AND ext IN (%s)"
                            % ','.join('?' * len(exts)), exts).fetchall()
    if getattr(a, 'list', None):        # D41(A50): 목록 파일(상품 번호 또는 경로)에 있는 것만. 목록 밖은 건드리지 않는다
        rows = filter_by_list(con, rows, a.list, a.src)
        if rows is None:
            return 1
    if a.pilot:
        random.seed(7); by = {}
        for r in rows: by.setdefault(r[1], []).append(r)
        rows = []
        for k, v in by.items():  # 확장자 비율대로 표본 추출 (최소 확장자당 3개)
            n = max(3, round(a.pilot * len(v) / sum(len(x) for x in by.values())))
            rows += random.sample(v, min(n, len(v)))
    if a.limit: rows = rows[:a.limit]
    print('변환 대상 %d개, 작업자 %d개' % (len(rows), a.workers))
    jobs = [(p, e, k, a.out, a.scale, a.timeout, a.max_px) for p, e, k in rows]
    ai_jobs = [j for j in jobs if j[1] != 'psd']
    psd_jobs = [j for j in jobs if j[1] == 'psd']
    t0 = time.time(); done = 0; total = len(jobs)
    try:
        # AI는 가볍게 여러 개를, PSD(큰 파일)는 메모리를 아끼려 적은 수의 작업자로 따로 돌린다
        for batch, nw in ((ai_jobs, a.workers), (psd_jobs, a.psd_workers)):
            if not batch: continue
            with ProcessPoolExecutor(max_workers=max(1, nw)) as ex:
                futs = [ex.submit(convert_one, j) for j in batch]
                for f in as_completed(futs):
                    p, oid, st, note, info, secs = f.result()
                    meta = info.get('meta')
                    con.execute('UPDATE files SET status=?,note=?,secs=?,paths=?,texts=?,rasters=?,fonts=?,out_id=?,updated=?,meta=? WHERE path=?',
                                (st, note, round(secs, 3), info.get('paths'), info.get('texts'), info.get('rasters'),
                                 json.dumps(info.get('fonts', []), ensure_ascii=False), oid, time.time(),
                                 json.dumps(meta, ensure_ascii=False) if meta is not None else None, p))
                    done += 1
                    if done % 25 == 0 or batch is psd_jobs:
                        con.commit(); el = time.time() - t0
                        print('  %d/%d  경과 %.0f초  남은 시간 약 %.0f분' % (done, total, el, el / done * (total - done) / 60))
    except KeyboardInterrupt:
        print('\n중단됨. 같은 명령을 다시 실행하면 이어서 진행합니다.')
    con.commit()
    print('끝: %d개 처리, %.1f초' % (done, time.time() - t0))
    make_report(con, a.out)


# ---------------------------------------------------------------- 실태 조사 집계 (A02)
RATIO_TOL = 0.02     # AI·PSD 짝의 가로세로 비율이 "같다"고 보는 허용 차이(2%) — 잠정 기준
PSD_PX_BINS = ((1000, '1,000px 미만'), (3000, '1,000~2,999'), (5000, '3,000~4,999'), (10000, '5,000~9,999'),
               (15000, '10,000~14,999'), (None, '15,000px 이상'))
PPI_BINS = ((72, '72 미만'), (72.5, '72'), (150, '73~149'), (250, '150~249'), (300, '250~299'), (301, '300'),
            (350, '301~349'), (None, '350 이상'))
MM_BINS = ((100, '100mm 미만'), (300, '100~299'), (1000, '300~999'), (3000, '1,000~2,999'), (None, '3,000mm 이상'))
LAYER_BINS = ((1, '0'), (2, '1'), (6, '2~5'), (21, '6~20'), (51, '21~50'), (None, '51 이상'))
CHAR_BINS = ((1, '0 (윤곽선 저장 추정)'), (11, '1~10'), (51, '11~50'), (201, '51~200'), (None, '201 이상'))


def _bin(v, bins):
    for edge, label in bins:
        if edge is None or v < edge: return label
    return bins[-1][1]


def _dist(vals, bins):
    c = Counter(_bin(v, bins) for v in vals)
    return [[label, c.get(label, 0)] for _, label in bins]


def _pct(a, b):
    return '%.1f%%' % (100.0 * a / b) if b else '-'


def survey(con, ratio_tol=RATIO_TOL):
    """DB에서 실태 조사 표를 만든다. 반환: {'summary': [...], 'tables': [(제목, 모집단 설명, 머리, 행)], 'facts': {...}}"""
    rows = con.execute('SELECT path,ext,kind,status,note,fonts,stem,hdr,meta FROM files').fetchall()
    T, F = [], {}
    ld = lambda x: (json.loads(x) if x else None) or None
    files = [dict(path=r[0], ext=r[1], kind=r[2], status=r[3], note=r[4], fonts=r[5], stem=r[6] or stem_of(r[0]),
                  hdr=ld(r[7]), meta=ld(r[8])) for r in rows]
    psd_all = [f for f in files if f['ext'] == 'psd']
    ai_all = [f for f in files if f['ext'] == 'ai']
    psd_h = [f for f in psd_all if f['hdr']]
    psd_m = [f for f in psd_all if f['meta']]
    ai_m = [f for f in ai_all if f['meta']]
    done = [f for f in files if f['status'] in ('ok', 'partial', 'fail', 'skip')]

    # 상태
    st = Counter((f['ext'], f['status']) for f in files)
    T.append(('상태별 개수', '전체(scan)', ['확장자', 'ok', 'partial', 'fail', 'skip', 'pending'],
              [[e] + [st.get((e, k), 0) for k in ('ok', 'partial', 'fail', 'skip', 'pending')] for e in EXTS]))
    fails = Counter((f['note'] or '').split(':')[0][:60] for f in files if f['status'] == 'fail')
    T.append(('실패 사유 상위 10', '변환한 파일', ['사유', '개수'], [list(x) for x in fails.most_common(10)]))
    kinds = Counter((f['ext'], f['kind']) for f in files)
    T.append(('파일 종류(머리 바이트 판별)', '전체(scan)', ['확장자', '종류', '개수'], [[k[0], k[1], v] for k, v in kinds.most_common()]))
    aiver = Counter(' / '.join(x for x in (('PDF ' + (f['hdr'] or {}).get('pdf', '?')) if f['kind'] == 'ai_pdf' else f['kind'],
                                           (f['hdr'] or {}).get('creator')) if x) for f in ai_all)
    T.append(('AI 판(PDF 판 번호 / 옛 AI의 만든 프로그램)', '전체(scan)', ['판', '개수'], [list(x) for x in aiver.most_common(15)]))
    crt = Counter((f['meta'] or {}).get('creator') or '(없음)' for f in ai_m)
    T.append(('AI 만든 프로그램(Creator/Producer)', '변환한 AI', ['프로그램', '개수'], [list(x) for x in crt.most_common(10)]))

    # PSD (머리 정보: 전체)
    modes = Counter(f['hdr'].get('mode') for f in psd_h)
    T.append(('PSD 색 모드', '전체(scan, 머리 정보)', ['모드', '개수', '비율'],
              [[m, c, _pct(c, len(psd_h))] for m, c in modes.most_common()]))
    depth = Counter(f['hdr'].get('depth') for f in psd_h)
    T.append(('PSD 비트 수(채널당)', '전체(scan)', ['비트', '개수'], [[d, c] for d, c in depth.most_common()]))
    ppis = [f['hdr']['ppi'] for f in psd_h if f['hdr'].get('ppi')]
    T.append(('PSD 저장 ppi 분포', '전체(scan)', ['구간', '개수'], _dist(ppis, PPI_BINS) + [['(정보 없음)', len(psd_h) - len(ppis)]]))
    T.append(('PSD 저장 ppi 상위 값', '전체(scan)', ['ppi', '개수'], [list(x) for x in Counter(ppis).most_common(10)]))
    longpx = [max(f['hdr']['px']) for f in psd_h]
    T.append(('PSD 화소 크기(긴 변)', '전체(scan)', ['구간', '개수'], _dist(longpx, PSD_PX_BINS)))
    mm = [max(f['hdr']['px']) / f['hdr']['ppi'] * 25.4 for f in psd_h if f['hdr'].get('ppi')]
    T.append(('PSD 실제 크기(긴 변 mm = 화소 ÷ 저장 ppi)', '전체(scan, ppi 있는 것)', ['구간', '개수'], _dist(mm, MM_BINS)))
    lay = [f['hdr'].get('layers_raw', 0) for f in psd_h]
    T.append(('PSD 레이어 수(그룹 표시 포함, 머리 정보)', '전체(scan)', ['구간', '개수'], _dist(lay, LAYER_BINS)))
    lay_m = [f['meta'].get('layers', 0) for f in psd_m]
    T.append(('PSD 레이어 수(그룹 제외, 변환 결과)', '변환한 PSD', ['구간', '개수'], _dist(lay_m, LAYER_BINS)))
    feat = [('글자 레이어 있음', 'type_layers'), ('스마트 오브젝트 있음', 'smart'), ('레이어 효과 있음', 'effects'),
            ('마스크 있음', 'masks'), ('클리핑 레이어 있음', 'clipped'), ('조정·채우기 레이어 있음', 'adjust'),
            ('셰이프 레이어 있음', 'shape'), ('혼합 모드(표준 외) 있음', 'blend'), ('숨긴 레이어 있음', 'hidden')]
    T.append(('PSD 구성 요소가 있는 파일 수', '변환한 PSD', ['항목', '파일 수', '비율'],
              [[nm, sum(1 for f in psd_m if f['meta'].get(k)), _pct(sum(1 for f in psd_m if f['meta'].get(k)), len(psd_m))] for nm, k in feat]))
    rn = Counter(f['meta'].get('psd_render') or '(이전 판으로 변환: --resurvey)' for f in psd_m)
    T.append(('PSD 렌더 판정(A35: 반영 못 하는 요소 + 저장된 합성 그림과 비교)', '변환한 PSD', ['판정', '파일 수', '비율'],
              [[{'layers': 'layers(레이어대로, 편집 가능)', 'flat': 'flat(합성 그림만, 편집 불가)', 'disabled': 'disabled(카탈로그에서 뺌)'}.get(k, k), v,
                _pct(v, len(psd_m))] for k, v in rn.most_common()]))
    why = Counter(s.split(': ', 1)[-1].split(' ')[0] + (' ' + s.split(': ', 1)[-1].split(' ')[1] if len(s.split(': ', 1)[-1].split(' ')) > 1 else '')
                  for f in psd_m for s in (f['meta'].get('psd_issues') or []))
    T.append(('PSD 반영 못 하는 요소(레이어 수)', '변환한 PSD', ['요소', '레이어 수'], [list(x) for x in why.most_common(15)]))
    tacs = [f['meta']['tac_p99'] for f in psd_m if f['meta'].get('tac_p99') is not None]
    T.append(('CMYK PSD 잉크 총량(상위 1%, 근사)', '변환한 CMYK PSD', ['구간', '개수'],
              _dist(tacs, ((260, '260% 미만'), (300.01, '260~300%'), (340, '300% 초과~340%'), (None, '340% 이상')))))

    # AI (변환 결과)
    def mmkey(m):
        w, h = m.get('area_mm') or (0, 0)
        return '%d×%d' % (round(w), round(h))
    T.append(('AI 작업 영역(아트보드) 크기 상위 20 (mm)', '변환한 AI', ['크기', '개수'],
              [list(x) for x in Counter(mmkey(f['meta']) for f in ai_m).most_common(20)]))
    T.append(('AI 작업 영역 긴 변', '변환한 AI', ['구간', '개수'], _dist([max(f['meta'].get('area_mm') or [0]) for f in ai_m], MM_BINS)))
    src = Counter(f['meta'].get('area_src') for f in ai_m)
    T.append(('AI 작업 영역 판정 근거', '변환한 AI', ['근거', '개수'], [[{'page': '페이지(아트보드)', 'trimbox': 'TrimBox', 'rect': '가장 큰 바탕 사각형',
                                                                     'artbox': 'ArtBox', 'art': '그림 외곽'}.get(k, k), v] for k, v in src.most_common()]))
    out_any = sum(1 for f in ai_m if max(f['meta'].get('outside_mm') or [0]) >= 1)
    out_all3 = sum(1 for f in ai_m if min(f['meta'].get('outside_mm') or [0]) >= 3)
    out_all1 = sum(1 for f in ai_m if min(f['meta'].get('outside_mm') or [0]) >= 1)
    n0 = sum(1 for f in ai_m if f['meta'].get('chars') == 0 and f['meta'].get('paths'))   # 도형은 있는데 글자가 없음
    nr = sum(1 for f in ai_m if f['meta'].get('rasters'))
    ns = sum(1 for f in ai_m if f['meta'].get('spots'))
    nt = sum(1 for f in ai_m if f['meta'].get('transparency'))
    ng = sum(1 for f in ai_m if f['meta'].get('rgb'))
    npg = sum(1 for f in ai_m if (f['meta'].get('pages') or 1) > 1)
    lowppi = sum(1 for f in ai_m if f['meta'].get('raster_ppi_min') is not None and f['meta']['raster_ppi_min'] < 250)
    ak = sum(f['meta'].get('text_align_known') or 0 for f in ai_m); au = sum(f['meta'].get('text_align_unknown') or 0 for f in ai_m)
    ab = sum(f['meta'].get('text_blocked') or 0 for f in ai_m); ar = sum(f['meta'].get('text_rotated') or 0 for f in ai_m)
    T.append(('AI 글자 정렬·편집 가능(R4·R5, 글자 묶음 수)', '변환한 AI', ['항목', '글자 수', '비율'],
              [['정렬 읽음(자체 데이터)', ak, _pct(ak, ak + au)], ['정렬 미확인', au, _pct(au, ak + au)],
               ['편집 불가(색 미확인·경로 글자 등)', ab, _pct(ab, ak + au)], ['회전된 글자', ar, _pct(ar, ak + au)]]))
    T.append(('AI 특성', '변환한 AI', ['항목', '파일 수', '비율'], [
        ['작업 영역 밖에 그림 있음(어느 한 변 1mm 이상)', out_any, _pct(out_any, len(ai_m))],
        ['사방 1mm 이상 그림 있음(도련 1mm 가능)', out_all1, _pct(out_all1, len(ai_m))],
        ['사방 3mm 이상 그림 있음(도련 3mm 가능)', out_all3, _pct(out_all3, len(ai_m))],
        ['글자 0개이고 도형은 있음(윤곽선으로 저장 추정)', n0, _pct(n0, len(ai_m))],
        ['래스터 그림 포함', nr, _pct(nr, len(ai_m))],
        ['래스터 그림 유효 ppi 250 미만(원본 크기 기준)', lowppi, _pct(lowppi, len(ai_m))],
        ['별색(Separation/DeviceN) 사용', ns, _pct(ns, len(ai_m))],
        ['투명도 사용', nt, _pct(nt, len(ai_m))],
        ['RGB 색 객체 포함', ng, _pct(ng, len(ai_m))],
        ['여러 페이지(첫 페이지만 변환)', npg, _pct(npg, len(ai_m))]]))
    T.append(('AI 글자 수', '변환한 AI', ['구간', '개수'], _dist([f['meta'].get('chars') or 0 for f in ai_m], CHAR_BINS)))
    spots = Counter(n for f in ai_m for n in (f['meta'].get('spots') or []))
    T.append(('AI 별색 이름 상위 10', '변환한 AI', ['별색', '파일 수'], [list(x) for x in spots.most_common(10)]))

    # 글꼴
    fonts = Counter(); nf = 0
    for f in files:
        if f['fonts'] and f['fonts'] != '[]':
            nf += 1
            for n in set(json.loads(f['fonts'])): fonts[n] += 1
    T.append(('글꼴 이름별 사용 파일 수 (상위 50)', '변환한 파일 중 글꼴 정보가 있는 %d개' % nf, ['글꼴', '파일 수'], [list(x) for x in fonts.most_common(50)]))

    # AI·PSD 짝
    by = {}
    for f in files: by.setdefault(f['stem'].casefold(), []).append(f)
    pairs = dup = comp = same = 0; diff = []
    for k, fs in by.items():
        a_ = [f for f in fs if f['ext'] == 'ai']; p_ = [f for f in fs if f['ext'] == 'psd']
        if not (a_ and p_): continue
        pairs += 1
        if len(a_) > 1 or len(p_) > 1: dup += 1; continue
        am, ph = a_[0]['meta'], p_[0]['hdr'] or p_[0]['meta']
        if not (am and am.get('area_mm') and ph and ph.get('px')): continue
        ra = am['area_mm'][0] / max(am['area_mm'][1], 1e-6); rp = ph['px'][0] / max(ph['px'][1], 1)
        comp += 1
        if abs(ra / rp - 1) <= ratio_tol: same += 1
        else: diff.append([fs[0]['stem'], '%.3f' % ra, '%.3f' % rp])
    T.append(('같은 이름줄기의 AI·PSD 짝', '전체(비율 비교는 AI를 변환한 짝만)', ['항목', '값'], [
        ['짝이 있는 이름줄기', pairs], ['그중 같은 이름이 여럿(비교 제외)', dup], ['비율을 비교한 짝', comp],
        ['비율 일치(차이 %.0f%% 이내)' % (ratio_tol * 100), '%d (%s)' % (same, _pct(same, comp))]]))
    T.append(('비율이 다른 짝 (최대 20)', '비교한 짝', ['이름줄기', 'AI 가로/세로', 'PSD 가로/세로'], diff[:20]))

    # 결정 점검 요약
    n_done = sum(1 for f in done if f['status'] in ('ok', 'partial', 'fail'))
    n_bad = sum(1 for f in done if f['status'] in ('partial', 'fail'))
    cmyk = modes.get('CMYK', 0)
    low = sum(1 for v in ppis if v < 250)
    tac_over = sum(1 for v in tacs if v > 300)
    top5 = sum(c for _, c in fonts.most_common(5))
    S = [
        ['D15 어도비 미사용', '실패+부분 변환 비율 (20% 이상이면 재검토)', _pct(n_bad, n_done), '%d / %d' % (n_bad, n_done)],
        ['D02·A33 CMYK PSD', 'PSD 중 CMYK 모드 (5% 이상이면 A33 진행)', _pct(cmyk, len(psd_h)), '%d / %d' % (cmyk, len(psd_h))],
        ['D05 잉크 총량', 'CMYK PSD 중 상위1% TAC 300% 초과', _pct(tac_over, len(tacs)), '%d / %d (근사)' % (tac_over, len(tacs))],
        ['D12 해상도', 'PSD 중 저장 ppi 250 미만', _pct(low, len(ppis)), '%d / %d' % (low, len(ppis))],
        ['D03 도련', 'AI 중 사방 3mm 이상 그림이 있는 것(원본 그림으로 도련)', _pct(out_all3, len(ai_m)), '%d / %d' % (out_all3, len(ai_m))],
        ['D06·D13-1 글자', 'AI 중 글자 0개(윤곽선 저장, 글자 편집 불가)', _pct(n0, len(ai_m)), '%d / %d' % (n0, len(ai_m))],
        ['D13-1 글꼴', '상위 5개 글꼴이 차지하는 비율(글꼴 사용 건 기준)', _pct(top5, sum(fonts.values())), '%d종' % len(fonts)],
        ['D11 AI 우선', '같은 이름 AI·PSD 짝의 비율 일치', _pct(same, comp), '짝 %d, 비교 %d' % (pairs, comp)],
        ['D07 별색', 'AI 중 별색 사용', _pct(ns, len(ai_m)), '%d / %d' % (ns, len(ai_m))],
        ['D01 X-1a', 'AI 중 투명도 사용 / RGB 포함', '%s / %s' % (_pct(nt, len(ai_m)), _pct(ng, len(ai_m))), '%d, %d / %d' % (nt, ng, len(ai_m))],
        ['D11 래스터', 'AI 중 래스터 그림 포함', _pct(nr, len(ai_m)), '%d / %d' % (nr, len(ai_m))],
    ]
    F = {'files': len(files), 'psd': len(psd_all), 'ai': len(ai_all), 'psd_hdr': len(psd_h), 'psd_meta': len(psd_m), 'ai_meta': len(ai_m),
         'psd_modes': dict(modes), 'ai_outlined': n0, 'ai_raster': nr, 'ai_spot': ns, 'ai_transparency': nt, 'ai_rgb': ng,
         'ai_outside_any': out_any, 'ai_outside_all3': out_all3, 'pairs': pairs, 'pairs_compared': comp, 'pairs_same_ratio': same,
         'done': n_done, 'bad': n_bad, 'fonts_top': fonts.most_common(50), 'status': {'%s/%s' % k: v for k, v in st.items()},
         'old_rows_without_meta': sum(1 for f in files if f['status'] in ('ok', 'partial') and not f['meta'])}
    return {'summary': S, 'tables': T, 'facts': F}


# ---------------------------------------------------------------- 보고서
def make_report(con, out, ratio_tol=RATIO_TOL):
    tot = con.execute('SELECT COUNT(*) FROM files').fetchone()[0]
    by_status = dict(con.execute('SELECT status,COUNT(*) FROM files GROUP BY status').fetchall())
    rows = con.execute('SELECT ext,status,COUNT(*),AVG(secs),SUM(size) FROM files GROUP BY ext,status ORDER BY ext').fetchall()
    secs = [r[0] for r in con.execute("SELECT secs FROM files WHERE secs IS NOT NULL AND status!='skip'")]
    avg = sum(secs) / len(secs) if secs else 0
    pending = by_status.get('pending', 0)
    fails = Counter(); partials = Counter()
    for st, note in con.execute("SELECT status,note FROM files WHERE status IN ('fail','partial','skip')"):
        key = (note or '').split(':')[0][:60] if st == 'fail' else (note or '')[:60]
        (fails if st != 'partial' else partials)[(st, key)] += 1
    sv = survey(con, ratio_tol)
    e = html.escape
    def tbl(head, body): return '<table><tr>%s</tr>%s</table>' % (''.join('<th>%s</th>' % h for h in head), ''.join('<tr>%s</tr>' % ''.join('<td>%s</td>' % e(str(c)) for c in r) for r in body))
    doc = ['<!doctype html><meta charset="utf-8"><title>디스 일괄 변환 보고서</title><style>body{font:14px/1.6 system-ui,"Malgun Gothic",sans-serif;max-width:900px;margin:30px auto;padding:0 16px;color:#222}table{border-collapse:collapse;margin:8px 0 24px}td,th{border:1px solid #ccc;padding:5px 10px;text-align:left}th{background:#f2f2f2}h2{margin-top:28px}h3{margin:22px 0 2px}.who{color:#666;font-size:12px;margin:0}</style>',
           '<h1>디스 일괄 변환 보고서</h1><p>생성: %s</p>' % time.strftime('%Y-%m-%d %H:%M'),
           '<h2>요약</h2>' + tbl(['항목', '값'], [['전체 파일', tot], ['변환 성공', by_status.get('ok', 0)], ['일부만 변환(래스터 등)', by_status.get('partial', 0)],
                                         ['실패', by_status.get('fail', 0)], ['건너뜀(CDR 등)', by_status.get('skip', 0)], ['대기', pending],
                                         ['파일당 평균 시간(초)', round(avg, 2)],
                                         ['남은 파일 예상(작업자 1개 기준, 시간)', round(pending * avg / 3600, 1)]]),
           '<h2>결정 점검 요약 (DECISIONS의 가정을 숫자로)</h2><p class="who">PSD 색 모드·ppi는 scan으로 전체 파일을, 나머지는 run으로 변환한 파일(표본)을 셉니다. 표본이 작으면 비율이 흔들립니다.</p>'
           + tbl(['결정', '질문', '비율', '근거 수'], sv['summary'])]
    if sv['facts']['old_rows_without_meta']:
        doc.append('<p><b>주의</b>: 이전 판으로 변환해 실태 정보가 없는 성공 건 %d개는 AI·PSD 세부 표에서 빠졌습니다. '
                   '<code>run … --resurvey</code>로 다시 변환하면 채워집니다.</p>' % sv['facts']['old_rows_without_meta'])
    doc += ['<h2>확장자별</h2>' + tbl(['확장자', '상태', '개수', '평균 초', '용량(GB)'], [[r[0], r[1], r[2], round(r[3] or 0, 2), round((r[4] or 0) / 1e9, 2)] for r in rows]),
            '<h2>실패·부분 변환 사유</h2>' + tbl(['상태', '사유', '개수'], [[k[0], k[1], v] for k, v in (fails + partials).most_common(40)]),
            '<h2>실태 조사 표</h2>']
    for title, who, head, body in sv['tables']:
        doc.append('<h3>%s</h3><p class="who">대상: %s</p>%s' % (e(title), e(who), tbl(head, body) if body else '<p>(자료 없음)</p>'))
    with open(os.path.join(out, 'report.html'), 'w', encoding='utf8') as f: f.write('\n'.join(doc))
    with open(os.path.join(out, 'survey.json'), 'w', encoding='utf8') as f:
        json.dump({'summary': sv['summary'], 'facts': sv['facts'],
                   'tables': [{'title': t, 'who': w, 'head': h, 'rows': b} for t, w, h, b in sv['tables'] if not t.startswith('비율이 다른 짝')]},
                  f, ensure_ascii=False, indent=1)
    with open(os.path.join(out, 'failures.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f); w.writerow(['상태', '경로', '확장자', '종류', '용량', '사유'])
        for r in con.execute("SELECT status,path,ext,kind,size,note FROM files WHERE status IN ('fail','partial','skip') ORDER BY status,ext"): w.writerow(r)
    print('보고서:', os.path.join(out, 'report.html'), ' 실패 목록:', os.path.join(out, 'failures.csv'), ' 요약 숫자:', os.path.join(out, 'survey.json'))


def cmd_report(a):
    os.makedirs(a.out, exist_ok=True)
    make_report(db_open(a.db), a.out, getattr(a, 'ratio_tol', RATIO_TOL))


def main():
    ap = argparse.ArgumentParser(description='디스 일괄 변환기')
    sp = ap.add_subparsers(dest='cmd', required=True)
    p = sp.add_parser('scan'); p.add_argument('src'); p.add_argument('--db', default='ds.sqlite'); p.set_defaults(f=cmd_scan)
    p = sp.add_parser('run'); p.add_argument('src'); p.add_argument('out'); p.add_argument('--db', default='ds.sqlite')
    p.add_argument('--workers', type=int, default=max(1, (os.cpu_count() or 2) - 1), help='AI 작업자 수')
    p.add_argument('--psd-workers', type=int, default=2, help='PSD 작업자 수 (큰 PSD는 메모리를 많이 써서 적게)')
    p.add_argument('--max-px', type=int, default=2000, help='PSD 레이어를 웹용으로 줄일 긴 변 크기(px)'); p.add_argument('--limit', type=int)
    p.add_argument('--pilot', type=int, help='확장자 비율대로 N개만 시험 변환'); p.add_argument('--ext', help='예: ai 또는 psd')
    p.add_argument('--scale', type=float, default=4.0); p.add_argument('--timeout', type=int, default=120)
    p.add_argument('--retry-failed', action='store_true')
    p.add_argument('--list', help='대상 목록 파일(한 줄에 상품 번호 또는 원본 경로). 목록에 없는 파일은 건드리지 않음(D41)')
    p.add_argument('--resurvey', action='store_true', help='이전 판으로 변환해 실태 정보가 없는 성공 건도 다시 변환'); p.set_defaults(f=cmd_run)
    p = sp.add_parser('report'); p.add_argument('out'); p.add_argument('--db', default='ds.sqlite')
    p.add_argument('--ratio-tol', type=float, default=RATIO_TOL, help='AI·PSD 짝 비율 일치 허용 차이(기본 0.02 = 2%%)'); p.set_defaults(f=cmd_report)
    a = ap.parse_args(); sys.exit(a.f(a) or 0)


if __name__ == '__main__':
    main()
