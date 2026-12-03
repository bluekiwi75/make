#!/usr/bin/env python3
"""디스(DS) 일괄 변환기: 원본 AI·PSD 파일을 편집기용 레이어 JSON으로 미리 만들어 둔다.

내 노트북(로컬)에서 실행합니다. 원본(PSD 100MB 이상 포함)은 그대로 두고, 웹용 축소본은 프로그램이 자동으로 만듭니다. 중간에 멈춰도 이어서 실행되고(SQLite 기록), 실패한 파일은 사유와 함께 남습니다.

  1) 점검     python3 -I tools/ds_batch.py scan   원본폴더 --db ds.sqlite
  2) 시험     python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --pilot 200
  3) 전체     python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --workers 4
  4) 보고서   python3 -I tools/ds_batch.py report 결과폴더 --db ds.sqlite   (결과폴더/report.html, failures.csv)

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
    with open(os.path.join(out, 'layers', oid + '.json'), 'w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    try: preview_png(pdf_path, info, os.path.join(out, 'preview', oid + '.png'))
    except Exception as e: info['preview_err'] = str(e)[:80]
    note = ''
    if info['rasters']: note = '래스터 이미지 %d개 포함(레이어로 미분리)' % info['rasters']
    if info['paths'] + info['texts'] == 0: note = '추출된 객체 없음'
    return ('partial' if note else 'ok'), note, info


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
    for i, l in enumerate(psd.descendants()):
        if l.is_group() or not l.visible: continue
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
            fn = os.path.join('assets', oid, 'flat.png'); im.save(os.path.join(out, fn)); n_img += 1
            layers.append({'kind': 'image', 'name': '합성 이미지', 'x': 0, 'y': 0, 'w': round(W * s), 'h': round(H * s), 'src': fn.replace(os.sep, '/')})
    data = {'w': round(W * s), 'h': round(H * s), 'scale': s, 'orig': [W, H], 'layers': layers}
    with open(os.path.join(out, 'layers', oid + '.json'), 'w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    pv_note = ''
    try:  # 미리보기: 파일에 저장된 합성 이미지(빠름). 아주 크면 내장 썸네일만 사용
        pv = psd.topil() if W * H <= 180e6 else None
        if pv is None: raise RuntimeError('크기가 커서 합성 미리보기 생략')
        pv.thumbnail((800, 800)); pv.convert('RGB').save(os.path.join(out, 'preview', oid + '.png')); del pv
    except Exception as e:
        pv_note = ' / 미리보기 없음'
    info = {'paths': 0, 'texts': n_text, 'rasters': n_img, 'fonts': sorted(fonts), 'px': [W, H]}
    return 'ok', '글자 %d, 이미지 레이어 %d, 원본 %dx%d를 %dx%d로 축소%s' % (n_text, n_img, W, H, data['w'], data['h'], pv_note), info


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
def cmd_run(a):
    con = db_open(a.db)
    if con.execute('SELECT COUNT(*) FROM files').fetchone()[0] == 0:
        print('먼저 scan을 실행합니다'); cmd_scan(a)
    for d in ('layers', 'preview', 'assets'): os.makedirs(os.path.join(a.out, d), exist_ok=True)
    states = ('pending', 'fail') if a.retry_failed else ('pending',)
    exts = tuple(x.strip() for x in a.ext.split(',')) if a.ext else EXTS
    q = 'SELECT path,ext,kind FROM files WHERE status IN (%s) AND ext IN (%s)' % (','.join('?' * len(states)), ','.join('?' * len(exts)))
    rows = con.execute(q, states + exts).fetchall()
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
                    con.execute('UPDATE files SET status=?,note=?,secs=?,paths=?,texts=?,rasters=?,fonts=?,out_id=?,updated=? WHERE path=?',
                                (st, note, round(secs, 3), info.get('paths'), info.get('texts'), info.get('rasters'),
                                 json.dumps(info.get('fonts', []), ensure_ascii=False), oid, time.time(), p))
                    done += 1
                    if done % 25 == 0 or batch is psd_jobs:
                        con.commit(); el = time.time() - t0
                        print('  %d/%d  경과 %.0f초  남은 시간 약 %.0f분' % (done, total, el, el / done * (total - done) / 60))
    except KeyboardInterrupt:
        print('\n중단됨. 같은 명령을 다시 실행하면 이어서 진행합니다.')
    con.commit()
    print('끝: %d개 처리, %.1f초' % (done, time.time() - t0))
    make_report(con, a.out)


# ---------------------------------------------------------------- 보고서
def make_report(con, out):
    tot = con.execute('SELECT COUNT(*) FROM files').fetchone()[0]
    by_status = dict(con.execute('SELECT status,COUNT(*) FROM files GROUP BY status').fetchall())
    done = sum(by_status.get(k, 0) for k in ('ok', 'partial', 'fail'))
    rows = con.execute('SELECT ext,status,COUNT(*),AVG(secs),SUM(size) FROM files GROUP BY ext,status ORDER BY ext').fetchall()
    secs = [r[0] for r in con.execute("SELECT secs FROM files WHERE secs IS NOT NULL AND status!='skip'")]
    avg = sum(secs) / len(secs) if secs else 0
    pending = by_status.get('pending', 0)
    fonts = Counter()
    for (f,) in con.execute("SELECT fonts FROM files WHERE fonts IS NOT NULL AND fonts!='[]'"):
        for n in json.loads(f): fonts[n] += 1
    fails = Counter(); partials = Counter()
    for st, note in con.execute("SELECT status,note FROM files WHERE status IN ('fail','partial','skip')"):
        key = (note or '').split(':')[0][:60] if st == 'fail' else (note or '')[:60]
        (fails if st != 'partial' else partials)[(st, key)] += 1
    e = html.escape
    def tbl(head, body): return '<table><tr>%s</tr>%s</table>' % (''.join('<th>%s</th>' % h for h in head), ''.join('<tr>%s</tr>' % ''.join('<td>%s</td>' % e(str(c)) for c in r) for r in body))
    doc = ['<!doctype html><meta charset="utf-8"><title>디스 일괄 변환 보고서</title><style>body{font:14px/1.6 system-ui,"Malgun Gothic",sans-serif;max-width:900px;margin:30px auto;padding:0 16px;color:#222}table{border-collapse:collapse;margin:8px 0 24px}td,th{border:1px solid #ccc;padding:5px 10px;text-align:left}th{background:#f2f2f2}h2{margin-top:28px}</style>',
           '<h1>디스 일괄 변환 보고서</h1><p>생성: %s</p>' % time.strftime('%Y-%m-%d %H:%M'),
           '<h2>요약</h2>' + tbl(['항목', '값'], [['전체 파일', tot], ['변환 성공', by_status.get('ok', 0)], ['일부만 변환(래스터 등)', by_status.get('partial', 0)],
                                         ['실패', by_status.get('fail', 0)], ['건너뜀(CDR 등)', by_status.get('skip', 0)], ['대기', pending],
                                         ['파일당 평균 시간(초)', round(avg, 2)],
                                         ['남은 파일 예상(작업자 1개 기준, 시간)', round(pending * avg / 3600, 1)]]),
           '<h2>확장자별</h2>' + tbl(['확장자', '상태', '개수', '평균 초', '용량(GB)'], [[r[0], r[1], r[2], round(r[3] or 0, 2), round((r[4] or 0) / 1e9, 2)] for r in rows]),
           '<h2>실패·부분 변환 사유</h2>' + tbl(['상태', '사유', '개수'], [[k[0], k[1], v] for k, v in (fails + partials).most_common(40)]),
           '<h2>사용된 글꼴 (한글 폰트 세트를 정하는 기준)</h2>' + tbl(['글꼴', '파일 수'], fonts.most_common(60))]
    with open(os.path.join(out, 'report.html'), 'w', encoding='utf8') as f: f.write('\n'.join(doc))
    with open(os.path.join(out, 'failures.csv'), 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f); w.writerow(['상태', '경로', '확장자', '종류', '용량', '사유'])
        for r in con.execute("SELECT status,path,ext,kind,size,note FROM files WHERE status IN ('fail','partial','skip') ORDER BY status,ext"): w.writerow(r)
    print('보고서:', os.path.join(out, 'report.html'), ' 실패 목록:', os.path.join(out, 'failures.csv'))


def cmd_report(a):
    make_report(db_open(a.db), a.out)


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
    p.add_argument('--retry-failed', action='store_true'); p.set_defaults(f=cmd_run)
    p = sp.add_parser('report'); p.add_argument('out'); p.add_argument('--db', default='ds.sqlite'); p.set_defaults(f=cmd_report)
    a = ap.parse_args(); a.f(a)


if __name__ == '__main__':
    main()
