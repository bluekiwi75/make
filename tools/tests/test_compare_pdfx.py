"""A51(D38 단계 1): compare_pdfx.py — 같은 작업을 x1a와 auto(x4)로 렌더해 나란히 비교하는 표.

- 표 열: 규격, 상태, 실제 모드, PDF 버전, 투명도, 벡터 유지, 크기, 시간, 다른 화소 %, 판정.
- 투명도가 없는 원본은 auto도 x1a(평탄화할 것 없음)라 화소가 같다 → 종료 코드 0.
- 투명도가 있는 작은 AI는 auto가 투명도를 유지(PDF 1.6, 벡터 유지)하고 x1a는 평탄화(1.3) → 열에 그대로 나온다.
- 카탈로그 상품 번호로도 고를 수 있고, 상품별 pdfx 덮어쓰기는 넘기지 않는다. 사용법 오류는 종료 코드 2.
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
    assert '작업 1개 x 규격 2개: 같음 2, 그 밖 0' in out
    rows = list(csv.DictReader(open(tmp_path / 't.csv', encoding='utf-8-sig')))
    assert [r['규격'] for r in rows] == ['x1a', 'auto'] and all(r['상태'] == 'ready' for r in rows)
    assert rows[1]['실제 모드'] == 'x1a' and rows[1]['다른 화소 %'] == '0.0'          # 투명도 없음: auto도 x1a
    js = json.load(open(tmp_path / 't.json', encoding='utf8'))
    assert js['modes'] == ['x1a', 'auto'] and js['max_pct'] == 1.0 and len(js['rows']) == 2


@needs_render
def test_transparent_job_columns(tmp_path):
    jp, _ = job_file(tmp_path, 'trans', True)
    out = run(jp, '--out', tmp_path / 'c', '--modes', 'x1a,auto,x4', '--json', tmp_path / 't.json', rc=1)
    rows = {r['규격']: r for r in json.load(open(tmp_path / 't.json', encoding='utf8'))['rows']}
    assert rows['x1a']['PDF 버전'] == '1.3' and rows['x1a']['투명도'] == 'flattened' and rows['x1a']['벡터 유지'] is False
    for m in ('auto', 'x4'):          # 상품별 pdfx(x1a) 덮어쓰기는 넘기지 않으므로 규격대로
        assert rows[m]['실제 모드'] == 'x4' and rows[m]['PDF 버전'] == '1.6' and rows[m]['투명도'] == 'kept' and rows[m]['벡터 유지'] is True
        assert rows[m]['다른 화소 %'] is not None and rows[m]['크기 MB'] > 0 and rows[m]['시간 초'] >= 0
    assert os.path.exists(tmp_path / 'c' / 'trans.x1a-vs-auto.diff.png')
    # 합성 파일의 반투명 사각형은 두 규격에서 겹친 색이 다르게 그려진다(wave8-R 노트 걱정 1) → '다름'으로 드러나야 한다
    assert rows['auto']['판정'] == '다름' and rows['auto']['다른 화소 %'] > 1.0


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
