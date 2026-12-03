"""A12: 편집 명세 검증 모듈(ds_spec) — 거부 표, 정규화, 그림 번호 -> 경로, render_job 재검증"""
import copy, json, os, shutil

import pytest

import ds_config
import ds_spec
from ds_spec import SpecError
from conftest import ai_job, needs_render, run_render

CFG = ds_config.load({})
CAT = {
    '677252W': {'primary': 'ai', 'sources': {'ai': {'path': '/원본/677252W.ai'}, 'psd': {'path': '/원본/677252W.psd'}},
                'trim_mm': [180.0, 30.0], 'category': 'banner', 'bleed_default_mm': 0, 'sizes_mm': [[1800, 300]],
                'editable': {'texts': ['텍스트 2', '텍스트 3'], 'images': ['Layer 1']}, 'layers_id': 'ab12cd34ef56'},
    'P1': {'type': 'ai', 'path': '/원본폴더/677252W.ai'},           # 옛 형식
}
GOOD = {'spec_version': 1, 'product_id': '677252W', 'design_id': 'D12345678ab', 'size': {'w_mm': 1800},
        'edits': {'texts': [{'name': '텍스트 2', 'text': '차 한잔의 여유'}], 'images': [{'name': 'Layer 1', 'asset_id': 'A1234abcd5678'}]},
        'print': {'bleed_mm': 3, 'marks': False}, 'terms_version': '2026-12'}


def mod(fn):
    s = copy.deepcopy(GOOD); fn(s); return s


def test_good_spec_normalized():
    n = ds_spec.validate(GOOD, CAT, CFG)
    assert n['product_id'] == '677252W' and n['size'] == {'w_mm': 1800}
    assert n['print'] == {'bleed_mm': 3, 'marks': False}
    assert n['edits']['images'] == [{'name': 'Layer 1', 'asset_id': 'A1234abcd5678'}]


def test_minimal_and_old_queue_format():
    """현재 대기열이 보내는 형식({product_id, edits, print})과 옛 카탈로그도 받는다"""
    n = ds_spec.validate({'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': 'A'}]}, 'print': {'bleed_mm': 0}}, CAT, CFG)
    assert n['spec_version'] == 1 and n['print'] == {'bleed_mm': 0, 'marks': False} and 'size' not in n


def test_text_normalization():
    n = ds_spec.validate(mod(lambda s: s['edits']['texts'][0].update(text='한\r\n줄')), CAT, CFG)
    assert n['edits']['texts'][0]['text'] == '한\n줄'
    nfd = '한'      # '한'의 풀어쓴 형태(맥 입력)
    n = ds_spec.validate(mod(lambda s: s['edits']['texts'][0].update(text=nfd)), CAT, CFG)
    assert n['edits']['texts'][0]['text'] == '한'


def _set_w(v):
    return lambda s: s['size'].update(w_mm=v)


REJECT = [
    ('모르는 최상위 키', mod(lambda s: s.update(source={'type': 'ai', 'path': '/etc/passwd'}))),
    ('모르는 최상위 키2', mod(lambda s: s.update(job_id='x'))),
    ('카탈로그에 없는 상품', mod(lambda s: s.update(product_id='NOPE1'))),
    ('상품 번호 형식', mod(lambda s: s.update(product_id='../etc'))),
    ('상품 번호 숫자', mod(lambda s: s.update(product_id=677252))),
    ('editable에 없는 글자', mod(lambda s: s['edits']['texts'][0].update(name='텍스트 9'))),
    ('editable에 없는 그림', mod(lambda s: s['edits']['images'][0].update(name='Layer 9'))),
    ('201자', mod(lambda s: s['edits']['texts'][0].update(text='가' * 201))),
    ('제어 문자', mod(lambda s: s['edits']['texts'][0].update(text='a\x00b'))),
    ('제어 문자 ESC', mod(lambda s: s['edits']['texts'][0].update(text='a\x1b[31m'))),
    ('제어 문자 탭', mod(lambda s: s['edits']['texts'][0].update(text='a\tb'))),
    ('방향 뒤집기 문자', mod(lambda s: s['edits']['texts'][0].update(text='abc‮exe'))),
    ('이름 제어 문자', mod(lambda s: s['edits']['texts'][0].update(name='텍스트\n2'))),
    ('51개 글자 편집', mod(lambda s: s['edits'].update(texts=[{'name': '텍스트 2', 'text': 'a'}] * 51))),
    ('21개 그림 편집', mod(lambda s: s['edits'].update(images=[{'name': 'Layer 1', 'asset_id': 'A1234abcd5678'}] * 21))),
    ('같은 글자 두 번', mod(lambda s: s['edits'].update(texts=[{'name': '텍스트 2', 'text': 'a'}] * 2))),
    ('asset_id 형식', mod(lambda s: s['edits']['images'][0].update(asset_id='../../etc/passwd'))),
    ('asset_id 짧음', mod(lambda s: s['edits']['images'][0].update(asset_id='A12'))),
    ('asset_id 숫자', mod(lambda s: s['edits']['images'][0].update(asset_id=12345678))),
    ('images[].file', mod(lambda s: s['edits']['images'][0].update(file='/etc/passwd'))),
    ('images[].path', mod(lambda s: s['edits']['images'].__setitem__(0, {'name': 'Layer 1', 'path': '/x.png'}))),
    ('images file만', mod(lambda s: s['edits']['images'].__setitem__(0, {'name': 'Layer 1', 'file': '/x.png'}))),
    ('texts 추가 키', mod(lambda s: s['edits']['texts'][0].update(fill='#ff0000'))),
    ('edits 추가 키', mod(lambda s: s['edits'].update(shapes=[]))),
    ('bleed 범위 밖', mod(lambda s: s['print'].update(bleed_mm=4))),
    ('bleed 음수', mod(lambda s: s['print'].update(bleed_mm=-0.5))),
    ('bleed 문자열', mod(lambda s: s['print'].update(bleed_mm='3'))),
    ('bleed NaN', mod(lambda s: s['print'].update(bleed_mm=float('nan')))),
    ('bleed 무한대', mod(lambda s: s['print'].update(bleed_mm=float('inf')))),
    ('bleed 참거짓', mod(lambda s: s['print'].update(bleed_mm=True))),
    ('print 서버 키', mod(lambda s: s['print'].update(max_tac=999))),
    ('print icc', mod(lambda s: s['print'].update(icc='/etc/passwd'))),
    ('marks 문자열', mod(lambda s: s['print'].update(marks='true'))),
    ('w_mm 너무 작음', mod(_set_w(17))),
    ('w_mm 너무 큼', mod(_set_w(3601))),
    ('w_mm 0', mod(_set_w(0))),
    ('w_mm 문자열', mod(_set_w('1800'))),
    ('w_mm NaN', mod(_set_w(float('nan')))),
    ('w_mm 무한대', mod(_set_w(float('inf')))),
    ('size 추가 키', mod(lambda s: s['size'].update(h_mm=10))),
    ('spec_version 2', mod(lambda s: s.update(spec_version=2))),
    ('design_id 형식', mod(lambda s: s.update(design_id='../x'))),
    ('terms 형식', mod(lambda s: s.update(terms_version='<script>'))),
    ('명세가 목록', []),
    ('edits가 목록', mod(lambda s: s.update(edits=[]))),
    ('글자가 숫자', mod(lambda s: s['edits']['texts'][0].update(text=12))),
]


@pytest.mark.parametrize('label,spec', REJECT, ids=[r[0] for r in REJECT])
def test_reject(label, spec):
    with pytest.raises(SpecError):
        ds_spec.validate(spec, CAT, CFG)


def test_old_catalog_has_no_image_slots():
    s = {'product_id': 'P1', 'edits': {'images': [{'name': 'Layer 1', 'asset_id': 'A1234abcd5678'}]}}
    with pytest.raises(SpecError):
        ds_spec.validate(s, CAT, CFG)


def test_long_side_limit():
    cat = {'X1': {'type': 'ai', 'path': '/a.ai', 'trim_mm': [100.0, 1000.0]}}    # 세로가 긴 상품
    with pytest.raises(SpecError):
        ds_spec.validate({'product_id': 'X1', 'size': {'w_mm': 1001}}, cat, CFG)   # 세로 10010mm
    # D27: 긴 변 한도는 한 페이지 5,000mm(도련·재단선 여백 포함)
    with pytest.raises(SpecError, match='PDF 한 페이지'):
        ds_spec.validate({'product_id': 'X1', 'size': {'w_mm': 501}}, cat, CFG)    # 세로 5010mm
    ds_spec.validate({'product_id': 'X1', 'size': {'w_mm': 500}}, cat, CFG)
    with pytest.raises(SpecError, match='PDF 한 페이지'):                           # 5000 + 도련 2x1mm
        ds_spec.validate({'product_id': 'X1', 'size': {'w_mm': 500}, 'print': {'bleed_mm': 1}}, cat, CFG)


@pytest.mark.parametrize('raw', [b'{"product_id": "P1", "print": {"bleed_mm": NaN}}', b'{"print": {"bleed_mm": Infinity}}',
                                 b'{"product_id": "P1", "product_id": "677252W"}', b'\xff\xfe', b'{bad'])
def test_parse_json_rejects(raw):
    with pytest.raises(SpecError):
        ds_spec.parse_json(raw)


def test_errors_do_not_leak_paths():
    try:
        ds_spec.validate(mod(lambda s: s.update(product_id='P1', edits={'images': [{'name': 'x', 'asset_id': 'A1234abcd5678'}]})), CAT, CFG)
    except SpecError as e:
        assert '/원본' not in str(e)


# ------------------------------------------------------------ 작업기: 그림 번호 -> 경로
def test_resolve_asset_inside_work(fx, tmp_path):
    assets, work = tmp_path / 'assets', tmp_path / 'work'
    assets.mkdir(); work.mkdir()
    shutil.copy(fx['asset'], assets / 'A1234abcd5678.png')
    p = ds_spec.resolve_asset('A1234abcd5678', str(assets), str(work), CFG)
    assert os.path.commonpath([p, os.path.realpath(str(work))]) == os.path.realpath(str(work))
    job = ds_spec.to_render_job(ds_spec.validate(GOOD, CAT, CFG), CAT, 'DS-20261203-0123456789AB',
                                assets=lambda a: ds_spec.resolve_asset(a, str(assets), str(work), CFG))
    assert job['source'] == {'type': 'ai', 'path': '/원본/677252W.ai'}
    assert job['edits']['images'] == [{'name': 'Layer 1', 'file': p}]
    assert job['size'] == {'w_mm': 1800} and job['print'] == {'bleed_mm': 3, 'marks': False}


def test_resolve_asset_rejects(fx, tmp_path):
    assets, work = tmp_path / 'assets', tmp_path / 'work'
    assets.mkdir(); work.mkdir()
    with pytest.raises(SpecError):          # 형식
        ds_spec.resolve_asset('../A1234abcd5678', str(assets), str(work), CFG)
    with pytest.raises(SpecError):          # 없음
        ds_spec.resolve_asset('A1234abcd5678', str(assets), str(work), CFG)
    os.symlink('/etc/passwd', str(assets / 'A1234abcd5678.png'))
    with pytest.raises(SpecError):          # 심볼릭 링크
        ds_spec.resolve_asset('A1234abcd5678', str(assets), str(work), CFG)
    (assets / 'Abbbbbbbbbb.png').write_bytes(b'<svg onload=alert(1)>')
    with pytest.raises(SpecError):          # 머리 바이트가 PNG가 아님
        ds_spec.resolve_asset('Abbbbbbbbbb', str(assets), str(work), CFG)


def test_check_image_file_limits(fx, tmp_path):
    assert ds_spec.check_image_file(fx['asset'], CFG)[0] == 'PNG'
    small = dict(CFG, image_max_pixels=1000)
    with pytest.raises(SpecError):
        ds_spec.check_image_file(fx['asset'], small)
    with pytest.raises(SpecError):          # 작업 폴더 밖
        ds_spec.check_image_file(fx['asset'], CFG, inside=str(tmp_path))


def test_to_render_job_old_catalog_and_no_assets():
    job = ds_spec.to_render_job(ds_spec.validate({'product_id': 'P1'}, CAT, CFG), CAT, 'J20261203-ABCD1234')
    assert job['source'] == {'type': 'ai', 'path': '/원본폴더/677252W.ai'}
    with pytest.raises(SpecError):
        ds_spec.to_render_job(ds_spec.validate(GOOD, CAT, CFG), CAT, 'DS-20261203-0123456789AB')


# ------------------------------------------------------------ render_job 쪽 재검증
def test_check_render_job():
    base = {'job_id': 'DS-20261203-0123456789AB', 'source': {'type': 'ai', 'path': '/a.ai'},
            'edits': {'texts': [{'name': '텍스트 1', 'text': 'x', 'fit': False}]}}
    assert ds_spec.check_render_job(base, CFG)['texts'][0] == {'name': '텍스트 1', 'text': 'x', 'fit': False}
    for bad in [dict(base, job_id='../../etc'), dict(base, job_id='a/b'), dict(base, source={'type': 'eps', 'path': '/a'}),
                dict(base, edits={'texts': [{'name': 'a', 'text': 'x\x07'}]}),
                dict(base, edits={'images': [{'name': 'a', 'file': '/etc/passwd'}]}),
                dict(base, edits={'images': [{'name': 'a', 'asset_id': 'A1234abcd5678'}]})]:
        with pytest.raises(SpecError):
            ds_spec.check_render_job(bad, CFG)


@needs_render
def test_render_job_rejects_bad_job_id_without_writing(fx, tmp_path):
    job = ai_job(fx, job_id='../../escape')
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 2 and folder is None
    assert not os.path.exists(str(tmp_path / 'escape')) and not os.path.exists(str(tmp_path / 'out'))


@needs_render
def test_render_job_rejects_control_chars(fx, tmp_path):
    job = ai_job(fx, edits={'texts': [{'name': '텍스트 1', 'text': 'a\x1b[2J'}]})
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 2 and meta['status'] == 'fail' and 'SpecError' in meta['error']


@needs_render
def test_render_job_rejects_non_image_file(fx, tmp_path):
    job = {'source': {'type': 'psd', 'path': fx['psd']}, 'edits': {'images': [{'name': 'photo', 'file': fx['ai']}]}}
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 2 and 'PNG, JPEG' in meta['error']


def test_cli(tmp_path):
    import subprocess, sys
    from conftest import TOOLS
    sp, cp = tmp_path / 's.json', tmp_path / 'c.json'
    sp.write_text(json.dumps(GOOD, ensure_ascii=False), encoding='utf8'); cp.write_text(json.dumps(CAT, ensure_ascii=False), encoding='utf8')
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'ds_spec.py'), str(sp), str(cp)], stdout=subprocess.PIPE)
    assert r.returncode == 0 and json.loads(r.stdout)['product_id'] == '677252W'
    sp.write_text('{"product_id": "677252W", "print": {"bleed_mm": NaN}}', encoding='utf8')
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'ds_spec.py'), str(sp), str(cp)], stdout=subprocess.PIPE)
    assert r.returncode == 2
