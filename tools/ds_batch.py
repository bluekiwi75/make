#!/usr/bin/env python3
"""디스(DS) 일괄 변환기: 원본 디자인 파일(AI/EPS/PDF/PSD/CDR)을 편집기용 레이어 JSON으로 미리 만들어 둔다.

로컬 서버에서 실행합니다. 중간에 멈춰도 이어서 실행되고(SQLite 기록), 실패한 파일은 사유와 함께 남습니다.

  1) 점검     python3 -I tools/ds_batch.py scan   원본폴더 --db ds.sqlite
  2) 시험     python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --pilot 200
  3) 전체     python3 -I tools/ds_batch.py run    원본폴더 결과폴더 --db ds.sqlite --workers 4
  4) 보고서   python3 -I tools/ds_batch.py report 결과폴더 --db ds.sqlite   (결과폴더/report.html, failures.csv)

필요: Python 3.9+, pdfplumber, pypdf, poppler-utils(pdftoppm), ghostscript(EPS·PS형 AI), psd-tools(PSD, 선택)
원본 파일은 읽기만 하며 수정하지 않습니다.
"""
import argparse, csv, hashlib, html, json, os, random, signal, sqlite3, subprocess, sys, tempfile, time
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
EXTS = ('ai', 'eps', 'pdf', 'psd', 'cdr')
SCHEMA = """CREATE TABLE IF NOT EXISTS files(
  path TEXT PRIMARY KEY, ext TEXT, kind TEXT, size INTEGER, status TEXT DEFAULT 'pending',
  note TEXT, secs REAL, paths INTEGER, texts INTEGER, rasters INTEGER, fonts TEXT, out_id TEXT, updated REAL)"""


def db_open(p):
    con = sqlite3.connect(p)
    con.execute(SCHEMA)
    return con


def sniff(path, ext):
    """파일 종류를 헤더로 판별: ai_pdf(PDF 호환 AI), ai_ps(PS형 AI), eps, psd, cdr, pdf, other"""
    try:
        with open(path, 'rb') as f:
            head = f.read(16)
    except OSError:
        return 'unreadable'
    if ext in ('ai', 'pdf'):
        if head.startswith(b'%PDF'): return 'ai_pdf' if ext == 'ai' else 'pdf'
        if head.startswith(b'%!PS'): return 'ai_ps'
        return 'other'
    if ext == 'eps':
        return 'eps' if (head.startswith(b'%!PS') or head[:4] == b'\xc5\xd0\xd3\xc6') else 'other'
    if ext == 'psd': return 'psd' if head.startswith(b'8BPS') else 'other'
    if ext == 'cdr': return 'cdr'
    return 'other'


# ---------------------------------------------------------------- 점검
def cmd_scan(a):
    con = db_open(a.db)
    t0 = time.time(); n = 0
    for root, _, names in os.walk(a.src):
        for nm in names:
            ext = nm.rsplit('.', 1)[-1].lower() if '.' in nm else ''
            if ext not in EXTS: continue
            p = os.path.join(root, nm)
            try: size = os.path.getsize(p)
            except OSError: continue
            con.execute('INSERT OR IGNORE INTO files(path,ext,kind,size) VALUES(?,?,?,?)', (p, ext, sniff(p, ext), size))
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
    print('자동 변환 가능(예상): AI(PDF호환)/PDF/EPS/PS형AI/PSD(시험적). CDR은 AI·PDF로 내보낸 뒤 변환하세요.')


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


def work_psd(path, out, oid, S):
    from psd_tools import PSDImage
    psd = PSDImage.open(path)
    W, H = psd.width, psd.height
    s = min(1.0, 2000.0 / max(W, H))
    os.makedirs(os.path.join(out, 'assets', oid), exist_ok=True)
    layers, n_text, n_img = [], 0, 0
    for i, l in enumerate(psd.descendants()):
        if l.is_group() or not l.visible: continue
        x, y = round(l.left * s, 1), round(l.top * s, 1)
        w, h = round(l.width * s, 1), round(l.height * s, 1)
        if l.kind == 'type':
            n_text += 1
            size = round(max(h * 0.8, 8), 1)
            try:
                size = round(float(l.engine_dict['StyleRun']['RunArray'][0]['StyleSheet']['StyleSheetData']['FontSize']) * s, 1)
            except Exception: pass
            layers.append({'kind': 'text', 'name': l.name, 'text': l.text.replace('\r', '\n'), 'x': x, 'y': y, 'w': w, 'size': size, 'fill': '#000000'})
        else:
            im = l.topil()
            if im is None: continue
            if s < 1: im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))))
            fn = os.path.join('assets', oid, '%d.png' % i)
            im.save(os.path.join(out, fn)); n_img += 1
            layers.append({'kind': 'image', 'name': l.name, 'x': x, 'y': y, 'w': w, 'h': h, 'src': fn})
    if not layers:  # 레이어가 없는 PSD는 합성 이미지 한 장으로 가져온다
        im = psd.topil()
        if im is not None:
            if s < 1: im = im.resize((max(1, round(im.width * s)), max(1, round(im.height * s))))
            fn = os.path.join('assets', oid, 'flat.png'); im.save(os.path.join(out, fn)); n_img += 1
            layers.append({'kind': 'image', 'name': '합성 이미지', 'x': 0, 'y': 0, 'w': round(W * s), 'h': round(H * s), 'src': fn})
    data = {'w': round(W * s), 'h': round(H * s), 'scale': s, 'layers': layers}
    with open(os.path.join(out, 'layers', oid + '.json'), 'w', encoding='utf8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))
    try:
        pv = psd.topil() if W * H < 100e6 else None
        if pv is None: raise RuntimeError('큰 파일: 합성 생략')
        pv.thumbnail((800, 800)); pv.convert('RGB').save(os.path.join(out, 'preview', oid + '.png'))
    except Exception: pass
    info = {'paths': 0, 'texts': n_text, 'rasters': n_img, 'fonts': []}
    return 'ok', 'PSD(시험적): 글자 %d, 이미지 레이어 %d' % (n_text, n_img), info


def convert_one(job):
    path, ext, kind, out, S, timeout = job
    oid = hashlib.sha1(path.encode('utf8', 'replace')).hexdigest()[:12]
    t0 = time.time()
    signal.signal(signal.SIGALRM, _alarm); signal.setitimer(signal.ITIMER_REAL, timeout)
    tmp = None
    try:
        if kind == 'cdr':
            return path, oid, 'skip', 'CDR은 AI/PDF로 내보낸 뒤 변환 필요', {}, time.time() - t0
        if kind == 'psd':
            st, note, info = work_psd(path, out, oid, S)
        elif kind in ('ai_pdf', 'pdf'):
            st, note, info = work_pdf(path, out, oid, S)
        elif kind in ('eps', 'ai_ps'):
            tmp = tempfile.mkstemp(suffix='.pdf')[1]
            sh(['gs', '-q', '-dNOPAUSE', '-dBATCH', '-dSAFER', '-sDEVICE=pdfwrite', '-dEPSCrop', '-sOutputFile=' + tmp, path], timeout)
            st, note, info = work_pdf(tmp, out, oid, S)
        else:
            return path, oid, 'fail', '지원하지 않는 형식(헤더 불일치)', {}, time.time() - t0
        return path, oid, st, note, info, time.time() - t0
    except Timeout:
        return path, oid, 'fail', '시간 초과(%ds)' % timeout, {}, time.time() - t0
    except Exception as e:
        return path, oid, 'fail', ('%s: %s' % (type(e).__name__, e))[:200], {}, time.time() - t0
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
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
    jobs = [(p, e, k, a.out, a.scale, a.timeout) for p, e, k in rows]
    t0 = time.time(); done = 0
    try:
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            futs = [ex.submit(convert_one, j) for j in jobs]
            for f in as_completed(futs):
                p, oid, st, note, info, secs = f.result()
                con.execute('UPDATE files SET status=?,note=?,secs=?,paths=?,texts=?,rasters=?,fonts=?,out_id=?,updated=? WHERE path=?',
                            (st, note, round(secs, 3), info.get('paths'), info.get('texts'), info.get('rasters'),
                             json.dumps(info.get('fonts', []), ensure_ascii=False), oid, time.time(), p))
                done += 1
                if done % 25 == 0:
                    con.commit(); el = time.time() - t0
                    print('  %d/%d  경과 %.0f초  남은 시간 약 %.0f분' % (done, len(jobs), el, el / done * (len(jobs) - done) / 60))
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
    p.add_argument('--workers', type=int, default=max(1, (os.cpu_count() or 2) - 1)); p.add_argument('--limit', type=int)
    p.add_argument('--pilot', type=int, help='확장자 비율대로 N개만 시험 변환'); p.add_argument('--ext', help='예: ai,eps')
    p.add_argument('--scale', type=float, default=4.0); p.add_argument('--timeout', type=int, default=120)
    p.add_argument('--retry-failed', action='store_true'); p.set_defaults(f=cmd_run)
    p = sp.add_parser('report'); p.add_argument('out'); p.add_argument('--db', default='ds.sqlite'); p.set_defaults(f=cmd_report)
    a = ap.parse_args(); a.f(a)


if __name__ == '__main__':
    main()
