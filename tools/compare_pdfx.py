#!/usr/bin/env python3
"""디스(DS) PDF 규격 나란히 비교 (PLAN A51, DECISIONS D38 단계 1): 같은 작업을 x1a와 auto(또는 x4)로 각각 렌더해
PDF 버전·투명도·벡터 유지·파일 크기·렌더 시간·화소 차이를 표로 보여 준다.

  python3 -I tools/compare_pdfx.py 작업.json [작업2.json …] --out 비교폴더
  python3 -I tools/compare_pdfx.py --catalog catalog.json --products 677252W 677253W --out 비교폴더
  python3 -I tools/compare_pdfx.py --catalog catalog.json --editable editable.json --approved --limit 20 --out 비교폴더
      [--modes x1a,auto] [--dpi 100] [--csv 표.csv] [--json 결과.json]

- 작업 명세(job.json)는 render_job.py와 같은 형식(로컬 경로 포함, 로컬 전용). 카탈로그로 고르면 편집 없는 원본 그대로를 렌더한다.
  상품별 규격 덮어쓰기(카탈로그 pdfx)는 넘기지 않는다(두 규격이 같아지지 않게).
- 규격은 DS_PDFX 환경변수로만 바꾼다(그 밖의 설정은 지금 환경 그대로). 결과 PDF는 --out/<규격>/… 에 남는다(사람이 열어 보기용).
- 화소 차이(wave10): 두 PDF를 Ghostscript로 같은 해상도(--dpi), 앤티에일리어싱 없이 두 번 그린다.
  · 판 차이 %: CMYK 장치(tiff32nc)로 그린 잉크 값 비교 — 겹침도 CMYK에서 계산된다(출력 장치와 같은 쪽). 판정 기준.
  · 화면 차이 %: RGB 장치(png16m)로 그린 비교 — 혼합 색공간(/CS)이 없는 투명 그룹은 RGB에서 겹침을 계산하므로
    평탄화본(이미 CMYK에서 계산된 그림)과 다르게 보일 수 있다. 참고용.
  둘 다 채널 차이가 DS_COMPARE_TOL(기본 24)을 넘는 화소의 %이며, 1화소 이웃 안에 같은 값이 있으면 같은 것으로 본다
  (평탄화 그림과 벡터의 가장자리·가는 선 위치가 반 화소씩 어긋나는 것을 빼기 위해). 첫 규격(기본 x1a)이 기준.
  판정: 판·화면 모두 DS_COMPARE_MAX_PCT(기본 1%, D38 단계 1의 추측 기준) 이하면 "같음", 판은 같고 화면만 넘으면
  "판 같음(화면만 다름)"(혼합 색공간·화면 계산 차이로 설명되는 범위, 종료 코드는 같음으로 셈), 판이 넘으면 "다름(판 차이)"(버그 의심).
  자체 검사 통과·화소 같음은 인쇄소가 받는다는 뜻이 아닙니다(D38 2·3단계는 사람이 함).
- 종료 코드: 모든 작업이 모든 규격에서 ready이고 화소 차이가 기준 이하면 0, 아니면 1, 사용법 오류 2.
원본 파일은 읽기만 한다.
"""
import argparse, csv, json, os, shutil, subprocess, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ds_config  # noqa: E402
import ds_spec    # noqa: E402

MODES = ('x1a', 'x4', 'auto')
COLS = ['작업', '규격', '상태', '실제 모드', 'PDF 버전', '투명도', '벡터 유지', '크기 MB', '시간 초', '판 차이 %', '화면 차이 %', '판정', '비고']
SAME = ('같음', '판 같음(화면만 다름)')


# ------------------------------------------------------------ 그림 비교(ds_editable preview --original·snapshot도 씀)
def load_rgb(path, max_side=None):
    from PIL import Image
    import numpy as np
    with Image.open(path) as im:
        im = im.convert('RGB')
        if max_side and max(im.size) > max_side:
            k = max_side / float(max(im.size))
            im = im.resize((max(1, round(im.size[0] * k)), max(1, round(im.size[1] * k))))
        return np.asarray(im, dtype=np.int16)


def diff_mask(a, b, tol):
    """같은 크기의 RGB 배열 두 개 -> 다른 화소 표시(채널 차이 최댓값 > tol). 크기가 다르면 None"""
    import numpy as np
    if a.shape != b.shape:
        return None
    return np.abs(a - b).max(axis=2) > tol


def pct(mask, box=None, pad=0):
    """다른 화소 %(box=[x0,y0,x1,y1] 화소면 그 안에서만, pad 화소만큼 넓혀서)"""
    if mask is None:
        return None
    if box is not None:
        h, w = mask.shape
        x0, y0 = max(0, int(box[0]) - pad), max(0, int(box[1]) - pad)
        x1, y1 = min(w, int(box[2] + 0.999) + pad), min(h, int(box[3] + 0.999) + pad)
        if x1 <= x0 or y1 <= y0:
            return 0.0
        mask = mask[y0:y1, x0:x1]
    return round(100.0 * float(mask.mean()), 3) if mask.size else 0.0


def save_diff(a, b, mask, path):
    """사람이 볼 비교 그림: 기준 그림을 흐리게 깔고 다른 화소를 빨강으로"""
    from PIL import Image
    import numpy as np
    g = (a.mean(axis=2) * 0.5 + 127).astype(np.uint8)
    out = np.stack([g, g, g], axis=2)
    if mask is not None:
        out[mask] = (230, 0, 0)
    Image.fromarray(out).save(path)


def compare_png(pa, pb, cfg=None, boxes=None, diff_png=None):
    """PNG 두 장 비교 -> {'size_a','size_b','page_pct','boxes':{이름: %}, 'same'(기준 이하)}"""
    cfg = cfg or ds_config.load()
    a, b = load_rgb(pa), load_rgb(pb)
    m = diff_mask(a, b, cfg['compare_tol'])
    r = {'size_a': [int(a.shape[1]), int(a.shape[0])], 'size_b': [int(b.shape[1]), int(b.shape[0])], 'page_pct': pct(m), 'boxes': {}}
    for n, bx in (boxes or {}).items():
        r['boxes'][n] = pct(m, bx, pad=2)
    lim = cfg['compare_max_pct']
    r['same'] = m is not None and r['page_pct'] <= lim and all(v <= lim for v in r['boxes'].values())
    if diff_png and m is not None:
        save_diff(a, b, m, diff_png)
    return r


# ------------------------------------------------------------ 렌더·그리기
def raster(pdf, png, dpi, timeout=600, device='png16m'):
    """앤티에일리어싱 없이 그린다(평탄화 그림에는 적용되지 않고 벡터에만 적용되어 가장자리·가는 선이 규격마다 달라지므로)"""
    r = subprocess.run(['gs', '-q', '-dSAFER', '-dBATCH', '-dNOPAUSE', '-sDEVICE=' + device, '-r%d' % dpi,
                        '-sOutputFile=' + png, pdf], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if r.returncode != 0 or not os.path.exists(png):
        raise RuntimeError('Ghostscript로 그리지 못했습니다: %s' % r.stderr.decode('utf8', 'replace')[-200:])
    return png


def load_px(path):
    """PNG(RGB) 또는 TIFF(CMYK) -> int16 배열(채널 3 또는 4)"""
    from PIL import Image
    import numpy as np
    with Image.open(path) as im:
        if im.mode not in ('RGB', 'CMYK'): im = im.convert('RGB')
        return np.asarray(im, dtype=np.int16)


def diff_mask_near(a, b, tol, r=1):
    """가장자리 허용 비교: a의 화소가 b의 (2r+1)^2 이웃 어디와도 tol 넘게 다르거나 그 반대면 다름. 크기가 다르면 None"""
    import numpy as np
    if a.shape != b.shape:
        return None
    h, w = a.shape[:2]

    def one(x, y):
        best = None
        pad = np.pad(y, ((r, r), (r, r), (0, 0)), mode='edge')
        for dy in range(2 * r + 1):
            for dx in range(2 * r + 1):
                d = np.abs(x - pad[dy:dy + h, dx:dx + w]).max(axis=2)
                best = d if best is None else np.minimum(best, d)
        return best > tol
    return one(a, b) | one(b, a)


def diff_detail(a, b, mask, dpi, n=3):
    """다른 화소의 위치(mm 상자)와 흔한 색 쌍 n개 -> dict(없으면 None)"""
    import numpy as np
    from collections import Counter
    if mask is None or not mask.any():
        return None
    ys, xs = np.nonzero(mask)
    mm = 25.4 / dpi
    pairs = Counter((tuple(int(v) for v in a[y, x]), tuple(int(v) for v in b[y, x])) for y, x in zip(ys[::7], xs[::7]))
    return {'box_mm': [round(float(xs.min()) * mm, 1), round(float(ys.min()) * mm, 1), round(float(xs.max() + 1) * mm, 1),
                       round(float(ys.max() + 1) * mm, 1)],
            'colors': [[list(k[0]), list(k[1]), v] for k, v in pairs.most_common(n)]}


def judge(status, plate, screen, lim):
    """-> 판정 문자열. 판(CMYK)이 기준이고, 판이 같은데 화면만 다르면 혼합 색공간 등 화면 계산 차이로 설명되는 범위"""
    if status != 'ready':
        return '렌더 %s' % status
    if plate is None or screen is None:
        return '다름'
    if plate > lim:
        return '다름(판 차이)'
    return '같음' if screen <= lim else '판 같음(화면만 다름)'


def render(job, mode, out, timeout=3600):
    """render_job.py를 DS_PDFX=mode로 실행 -> {'status','pdf','meta','seconds','error'}"""
    os.makedirs(out, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='dsc_') as td:
        jp, rp = os.path.join(td, 'job.json'), os.path.join(td, 'r.json')
        with open(jp, 'w', encoding='utf8') as f:
            json.dump(job, f, ensure_ascii=False)
        env = dict(os.environ, DS_PDFX=mode)
        t0 = time.time()
        p = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'render_job.py'), jp, '--out', out, '--work', td, '--result-json', rp],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, timeout=timeout)
        wall = time.time() - t0
        try:
            with open(rp, encoding='utf8') as f:
                res = json.load(f)
        except (OSError, ValueError):
            return {'status': 'fail', 'pdf': None, 'meta': None, 'seconds': round(wall, 2),
                    'error': '결과 없이 끝남: %s' % p.stdout.decode('utf8', 'replace')[-200:]}
    meta = None
    if res.get('meta'):
        with open(res['meta'], encoding='utf8') as f:
            meta = json.load(f)
    pdf = res.get('pdf')
    if not pdf and res.get('folder') and os.path.exists(os.path.join(res['folder'], 'print_HOLD.pdf')):
        pdf = os.path.join(res['folder'], 'print_HOLD.pdf')            # 보류본도 비교는 한다(판정은 보류)
    return {'status': res.get('status'), 'pdf': pdf, 'meta': meta, 'seconds': (meta or {}).get('seconds', round(wall, 2)),
            'error': res.get('error')}


def compare_job(name, job, modes, out, dpi, cfg):
    """작업 하나를 규격마다 렌더하고 첫 규격을 기준으로 판(CMYK)·화면(RGB) 비교 -> 표 행 목록(행의 'detail'은 json에만)"""
    rows, base = [], None
    safe = ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in name)[:60] or 'job'
    tol, lim = cfg['compare_tol'], cfg['compare_max_pct']
    for i, mode in enumerate(modes):
        r = render(job, mode, os.path.join(out, mode))
        m = r['meta'] or {}
        row = {'작업': name, '규격': mode, '상태': r['status'], '실제 모드': m.get('pdfx_mode'), 'PDF 버전': m.get('pdf_version'),
               '투명도': m.get('transparency'), '벡터 유지': m.get('vector_kept'),
               '크기 MB': round(os.path.getsize(r['pdf']) / 1048576.0, 3) if r['pdf'] and os.path.exists(r['pdf']) else None,
               '시간 초': r['seconds'], '판 차이 %': None, '화면 차이 %': None, '판정': None,
               '비고': '; '.join(filter(None, [m.get('pdfx_why'), r.get('error'), '; '.join((m.get('hold_reasons') or [])[:3])]))[:300],
               'detail': {'blend_cs': m.get('blend_cs')}}
        px = None
        if r['pdf']:
            png = raster(r['pdf'], os.path.join(out, '%s.%s.png' % (safe, mode)), dpi)
            tif = raster(r['pdf'], os.path.join(out, '%s.%s.cmyk.tif' % (safe, mode)), dpi, device='tiff32nc')
            px = (load_px(png), load_px(tif), png)
        if i == 0:
            base = px
            if px: row['판 차이 %'] = row['화면 차이 %'] = 0.0
        elif px and base:
            ms = diff_mask_near(base[0], px[0], tol)
            mp = diff_mask_near(base[1], px[1], tol)
            row['화면 차이 %'], row['판 차이 %'] = pct(ms), pct(mp)
            row['detail'].update({'screen': diff_detail(base[0], px[0], ms, dpi), 'plate': diff_detail(base[1], px[1], mp, dpi),
                                  'screen_raw_pct': pct(diff_mask(base[0], px[0], tol))})
            if ms is not None:
                save_diff(base[0], px[0], ms | mp, os.path.join(out, '%s.%s-vs-%s.diff.png' % (safe, modes[0], mode)))
            else:
                row['비고'] = ('그림 크기 다름 %s / %s; ' % (list(base[0].shape[1::-1]), list(px[0].shape[1::-1])) + row['비고'])[:300]
        row['판정'] = judge(r['status'], row['판 차이 %'], row['화면 차이 %'], lim)
        key = {'다름(판 차이)': 'plate', SAME[1]: 'screen'}.get(row['판정'])
        dt = row['detail'].get(key) if key else None
        if dt:
            row['비고'] = ('%s 차이 영역 %s mm, 흔한 색(기준→이 규격) %s; ' % (
                '판' if key == 'plate' else '화면', dt['box_mm'], ' '.join('%s→%s' % (c[0], c[1]) for c in dt['colors'][:2])) + row['비고'])[:300]
        rows.append(row)
    return rows


# ------------------------------------------------------------ 대상 고르기
def catalog_job(pid, entry):
    src = ds_spec.entry_source(entry)
    if src['type'] == 'psd' and entry.get('render') in ('layers', 'flat'):
        src['render'] = entry['render']
    jid = 'CMP-' + ''.join(ch if ch.isalnum() or ch in '-_' else '_' for ch in pid)[:40]
    return {'job_id': jid, 'source': src, 'edits': {'texts': [], 'images': []}, 'print': {'bleed_mm': 0}}


def targets(a):
    """-> [(이름, job)]"""
    out = []
    for p in a.jobs or []:
        with open(p, 'rb') as f:
            job = ds_spec.parse_json(f.read())
        if not isinstance(job, dict) or 'source' not in job:
            raise ValueError('작업 명세 형식 오류: %s' % p)
        job = dict(job, source={k: v for k, v in job['source'].items() if k != 'pdfx'})
        out.append((os.path.splitext(os.path.basename(p))[0], job))
    if a.catalog:
        with open(a.catalog, encoding='utf8') as f:
            cat = json.load(f)
        pids = list(a.products or [])
        if a.approved:
            if not a.editable:
                raise ValueError('--approved에는 --editable editable.json이 필요합니다')
            import ds_editable
            try:
                d = ds_editable.load(a.editable, must_exist=True)
            except ds_editable.EditableError as e:
                raise ValueError('편집 칸 파일: %s' % e)
            pids += [pid for pid, p in sorted(d['products'].items()) if ds_editable.published(p) is not None and pid not in pids]
        for pid in pids:
            if pid not in cat:
                print('경고: 카탈로그에 없는 상품 %s — 건너뜀' % pid)
                continue
            try:
                out.append((pid, catalog_job(pid, cat[pid])))
            except ds_spec.SpecError as e:
                print('경고: %s — %s' % (pid, e))
    if a.limit:
        out = out[:a.limit]
    return out


def table(rows):
    w = {c: max(len(c), *(len(str('' if r[c] is None else r[c])) for r in rows)) for c in COLS if c != '비고'}
    lines = ['  '.join(c.ljust(w[c]) for c in w)]
    for r in rows:
        lines.append('  '.join(str('' if r[c] is None else r[c]).ljust(w[c]) for c in w) + ('  ' + r['비고'] if r['비고'] else ''))
    return '\n'.join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description='디스 PDF 규격 나란히 비교(D38 단계 1)')
    ap.add_argument('jobs', nargs='*', help='render_job 작업 명세(job.json)')
    ap.add_argument('--catalog'); ap.add_argument('--products', nargs='*')
    ap.add_argument('--editable', help='ds_editable의 editable.json(--approved와 함께)')
    ap.add_argument('--approved', action='store_true', help='승인이 유효한 상품 전부(D38: 승인된 실제 AI 템플릿)')
    ap.add_argument('--limit', type=int, help='앞에서 N개만(D38: 20개)')
    ap.add_argument('--out', required=True); ap.add_argument('--modes', default='x1a,auto')
    ap.add_argument('--dpi', type=int, default=100); ap.add_argument('--csv'); ap.add_argument('--json')
    a = ap.parse_args(argv)
    modes = [m.strip() for m in a.modes.split(',') if m.strip()]
    if len(modes) < 2 or any(m not in MODES for m in modes) or len(set(modes)) != len(modes):
        print('--modes는 x1a/x4/auto 중 서로 다른 둘 이상(예: x1a,auto)'); return 2
    if not shutil.which('gs'):
        print('Ghostscript(gs)가 없습니다'); return 2
    try:
        cfg = ds_config.load()
        tg = targets(a)
    except (ds_config.ConfigError, ds_spec.SpecError, OSError, ValueError) as e:
        print('오류:', e); return 2
    if not tg:
        print('비교할 작업이 없습니다(작업 명세 또는 --catalog --products/--approved)'); return 2
    os.makedirs(a.out, exist_ok=True)
    rows = []
    for name, job in tg:
        print('렌더 중: %s (%s)' % (name, ', '.join(modes)), flush=True)
        rows += compare_job(name, job, modes, a.out, a.dpi, cfg)
    print(table(rows))
    n_bad = sum(1 for r in rows if r['판정'] not in SAME)
    n_scr = sum(1 for r in rows if r['판정'] == SAME[1])
    print('작업 %d개 x 규격 %d개: 같음 %d(그중 화면만 다름 %d), 그 밖 %d (화소 기준: 채널 차이 > %d인 화소 %g%% 이하, 1화소 이웃 허용, %ddpi)' % (
        len(tg), len(modes), len(rows) - n_bad, n_scr, n_bad, cfg['compare_tol'], cfg['compare_max_pct'], a.dpi))
    if n_scr:
        print('알림: "판 같음(화면만 다름)"은 CMYK 잉크 값은 같고 RGB 화면 계산(투명 겹침의 혼합 색공간 등)만 다른 경우입니다. '
              '렌더러마다 화면 색이 다를 수 있습니다(poppler·pdfium은 페이지 그룹의 CMYK 혼합 지정을 따르지 않음, wave10-R)')
    print('알림: 자체 비교 결과입니다. 사람이 5개를 나란히 보고(D38 단계 1), Acrobat·인쇄소 확인(2·3단계)을 따로 해야 합니다')
    if a.csv:
        with open(a.csv, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=COLS, extrasaction='ignore'); w.writeheader(); w.writerows(rows)
    if a.json:
        with open(a.json, 'w', encoding='utf8') as f:
            json.dump({'modes': modes, 'dpi': a.dpi, 'tol': cfg['compare_tol'], 'max_pct': cfg['compare_max_pct'],
                       'render_version': ds_config.RENDER_VERSION, 'rows': rows}, f, ensure_ascii=False, indent=1)
    return 0 if n_bad == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
