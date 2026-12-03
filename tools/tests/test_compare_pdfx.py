"""A51(D38 단계 1): compare_pdfx.py — 같은 작업을 x1a와 auto(x4)로 렌더해 나란히 비교하는 표.

- 표 열: 규격, 상태, 실제 모드, PDF 버전, 투명도, 벡터 유지, 크기, 시간, 다른 화소 %, 판정.
- 투명도가 없는 원본은 auto도 x1a(평탄화할 것 없음)라 화소가 같다 → 종료 코드 0.
- 투명도가 있는 작은 AI는 auto가 투명도를 유지(PDF 1.6, 벡터 유지)하고 x1a는 평탄화(1.3) → 열에 그대로 나온다.
- 카탈로그 상품 번호로도 고를 수 있고, 상품별 pdfx 덮어쓰기는 넘기지 않는다. 사용법 오류는 종료 코드 2.
- wave10: 판(CMYK 장치) 차이와 화면(RGB 장치) 차이를 따로 잰다. 판은 같고 화면만 다르면 "판 같음(화면만 다름)"
  (혼합 색공간 차이로 설명되는 범위), 판이 다르면 "다름(판 차이)"(버그 의심).
"""
import csv, json, os, subprocess, sys

import pytest

import compare_pdfx
import make_fixtures
from conftest import needs_render

TOOLS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def run(*args, rc=0):
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'compare_pdfx.py')] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900)
    out = r.stdout.decode('utf8', 'replace')
    assert r.returncode == rc, out
    return out


def job_file(tmp_path, name, transparent):
    src = make_fixtures.make_ai(str(tmp_path / (name + '.ai')), transparent=transparent)
    p = tmp_path / (name + '.json')
    p.write_text(json.dumps({'job_id': 'CMP-' + name, 'source': {'type': 'ai', 'path': src, 'pdfx': 'x1a'},
                             'edits': {'texts': [], 'images': []}, 'print': {'bleed_mm': 0}}), encoding='utf8')
    return p, src


@needs_render
def test_opaque_job_same_and_table(tmp_path):
    jp, _ = job_file(tmp_path, 'opaque', False)
    out = run(jp, '--out', tmp_path / 'c', '--csv', tmp_path / 't.csv', '--json', tmp_path / 't.json')
    assert '작업 1개 x 규격 2개: 같음 2(그중 화면만 다름 0), 그 밖 0' in out
    rows = list(csv.DictReader(open(tmp_path / 't.csv', encoding='utf-8-sig')))
    assert [r['규격'] for r in rows] == ['x1a', 'auto'] and all(r['상태'] == 'ready' for r in rows)
    assert rows[1]['실제 모드'] == 'x1a' and rows[1]['판 차이 %'] == '0.0' and rows[1]['화면 차이 %'] == '0.0'  # 투명도 없음: auto도 x1a
    js = json.load(open(tmp_path / 't.json', encoding='utf8'))
    assert js['modes'] == ['x1a', 'auto'] and js['max_pct'] == 1.0 and len(js['rows']) == 2


@needs_render
def test_transparent_job_columns(tmp_path):
    jp, _ = job_file(tmp_path, 'trans', True)
    out = run(jp, '--out', tmp_path / 'c', '--modes', 'x1a,auto,x4', '--json', tmp_path / 't.json')
    rows = {r['규격']: r for r in json.load(open(tmp_path / 't.json', encoding='utf8'))['rows']}
    assert rows['x1a']['PDF 버전'] == '1.3' and rows['x1a']['투명도'] == 'flattened' and rows['x1a']['벡터 유지'] is False
    for m in ('auto', 'x4'):          # 상품별 pdfx(x1a) 덮어쓰기는 넘기지 않으므로 규격대로
        assert rows[m]['실제 모드'] == 'x4' and rows[m]['PDF 버전'] == '1.6' and rows[m]['투명도'] == 'kept' and rows[m]['벡터 유지'] is True
        assert rows[m]['크기 MB'] > 0 and rows[m]['시간 초'] >= 0
        assert rows[m]['detail']['blend_cs'] == 'DeviceCMYK(추가)'
    assert os.path.exists(tmp_path / 'c' / 'trans.x1a-vs-auto.diff.png')
    # wave8-R 걱정 1(겹친 곳 다른 화소 약 20%)은 x4 결과에 혼합 색공간이 빠진 탓이었다(wave10). 고친 뒤에는 판·화면 모두 같다
    for m in ('auto', 'x4'):
        assert rows[m]['판 차이 %'] <= 1.0 and rows[m]['화면 차이 %'] <= 1.0 and rows[m]['판정'] == '같음', rows[m]
    assert '같음 3' in out


@needs_render
def test_catalog_products(tmp_path):
    _, src = job_file(tmp_path, 'p1', False)
    cat = tmp_path / 'catalog.json'
    cat.write_text(json.dumps({'P1': {'type': 'ai', 'path': src, 'pdfx': 'x4'}}), encoding='utf8')
    out = run('--catalog', cat, '--products', 'P1', 'NOPE', '--out', tmp_path / 'c', '--modes', 'x1a,x4')
    assert '카탈로그에 없는 상품 NOPE' in out and '같음 2' in out
    job = compare_pdfx.catalog_job('P1', json.load(open(cat))['P1'])
    assert 'pdfx' not in job['source'] and job['edits'] == {'texts': [], 'images': []}


def test_usage_errors(tmp_path):
    assert '--modes' in run('--out', tmp_path, '--modes', 'x1a', rc=2)
    assert '비교할 작업이 없습니다' in run('--out', tmp_path, rc=2)
    (tmp_path / 'x.json').write_text('{}')
    assert '--editable' in run('--catalog', tmp_path / 'x.json', '--approved', '--out', tmp_path, rc=2)


def test_image_diff_helpers(tmp_path):
    import numpy as np
    from PIL import Image
    a = np.full((10, 20, 3), 200, np.uint8); b = a.copy(); b[0:2, 0:5] = 0
    Image.fromarray(a).save(tmp_path / 'a.png'); Image.fromarray(b).save(tmp_path / 'b.png')
    cfg = compare_pdfx.ds_config.load({})
    r = compare_pdfx.compare_png(str(tmp_path / 'a.png'), str(tmp_path / 'b.png'), cfg, boxes={'k': [0, 0, 5, 2], 'z': [15, 5, 20, 10]},
                                 diff_png=str(tmp_path / 'd.png'))
    assert r['page_pct'] == 5.0 and r['boxes']['z'] == 0.0 and r['boxes']['k'] > 30 and r['same'] is False
    Image.fromarray(a[:5]).save(tmp_path / 'c.png')
    r = compare_pdfx.compare_png(str(tmp_path / 'a.png'), str(tmp_path / 'c.png'), cfg)
    assert r['page_pct'] is None and r['same'] is False


def test_judge_and_near_mask():
    """판정 구분: 판이 기준이고, 판이 같은데 화면만 다르면 혼합 색공간 등 화면 계산 차이로 설명되는 범위"""
    J = compare_pdfx.judge
    assert J('ready', 0.0, 0.0, 1.0) == '같음'
    assert J('ready', 0.5, 20.0, 1.0) == '판 같음(화면만 다름)'
    assert J('ready', 5.0, 20.0, 1.0) == '다름(판 차이)' and J('ready', 5.0, 0.0, 1.0) == '다름(판 차이)'
    assert J('hold', 0.0, 0.0, 1.0) == '렌더 hold' and J('ready', None, None, 1.0) == '다름'
    import numpy as np
    a = np.zeros((20, 20, 4), np.int16); a[5:15, 5:15] = 200
    b = np.zeros_like(a); b[5:15, 6:16] = 200            # 가장자리 1화소 어긋남: 이웃 허용이면 같음
    assert compare_pdfx.pct(compare_pdfx.diff_mask(a, b, 24)) > 0
    assert compare_pdfx.pct(compare_pdfx.diff_mask_near(a, b, 24)) == 0.0
    c = a.copy(); c[5:15, 5:15, 3] = 120                  # 면 전체 색이 다르면 그대로 잡힌다
    assert compare_pdfx.pct(compare_pdfx.diff_mask_near(a, c, 24)) == 25.0
    d = compare_pdfx.diff_detail(a, c, compare_pdfx.diff_mask_near(a, c, 24), dpi=254)
    assert d['box_mm'] == [0.5, 0.5, 1.5, 1.5] and d['colors'][0][:2] == [[200, 200, 200, 200], [200, 200, 200, 120]]


@needs_render
def test_screen_only_difference_classified(tmp_path):
    """혼합 색공간이 없는(수정 전 x4와 같은) 투명 PDF를 평탄화본과 비교하면 판은 같고 화면만 다르다 -> '판 같음(화면만 다름)'"""
    from pypdf import PdfReader, PdfWriter
    jp, src = job_file(tmp_path, 'scr', True)
    job = json.load(open(jp)); job['source'].pop('pdfx')                    # 상품별 덮어쓰기 빼기(targets()와 같게)
    rows = compare_pdfx.compare_job('scr', job, ['x1a', 'x4'], str(tmp_path / 'c'), 100, compare_pdfx.ds_config.load())
    pdf1 = [os.path.join(r, f) for r, _, fs in os.walk(tmp_path / 'c' / 'x1a') for f in fs if f == 'print.pdf'][0]
    pdf4 = [os.path.join(r, f) for r, _, fs in os.walk(tmp_path / 'c' / 'x4') for f in fs if f == 'print.pdf'][0]
    assert rows[1]['판정'] == '같음'
    w = PdfWriter(clone_from=PdfReader(pdf4)); del w.pages[0]['/Group']      # 수정 전 상태 재현
    nog = str(tmp_path / 'nog.pdf'); w.write(nog)
    px = {}
    for k, p in (('a', pdf1), ('b', nog)):
        px[k] = (compare_pdfx.load_px(compare_pdfx.raster(p, str(tmp_path / (k + '.png')), 100)),
                 compare_pdfx.load_px(compare_pdfx.raster(p, str(tmp_path / (k + '.tif')), 100, device='tiff32nc')))
    scr = compare_pdfx.pct(compare_pdfx.diff_mask_near(px['a'][0], px['b'][0], 24))
    plate = compare_pdfx.pct(compare_pdfx.diff_mask_near(px['a'][1], px['b'][1], 24))
    assert scr > 10 and plate <= 1.0, (scr, plate)
    assert compare_pdfx.judge('ready', plate, scr, 1.0) == '판 같음(화면만 다름)'
