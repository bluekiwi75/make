"""A39(D31): 편집 칸 지정 도구 ds_editable.py와 make_catalog 승인제.

흐름: ds_batch run → make_catalog(로컬 catalog.json) → ds_editable init → (export-csv → 표에서 고침 → import-csv) → check →
preview(긴 예시 글자) → approve → make_catalog --editable → 공개본에는 승인한 상품의 칸만, 칸별 정렬·글자 수 한도(text_fields).
"""
import csv, json, os, subprocess, sys

import pytest

import ds_editable
import ds_spec
import make_catalog
import make_fixtures
from conftest import needs_render
from test_catalog_render import SPOT

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)


def run(script, *args, ok=True):
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, script)] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    out = r.stdout.decode('utf8', 'replace')
    if ok is not None:
        assert (r.returncode == 0) == ok, out
    return r.returncode, out


@pytest.fixture(scope='module')
def base(tmp_path_factory):
    b = tmp_path_factory.mktemp('edt')
    src = b / 'src'; src.mkdir()

    def spot(hx, m):
        return ['BT', '/CS0 cs 1 scn', '/C0_0 1 Tf', '28 0 0 28 %.3f %.3f Tm' % (30 + m, 40 + m), '<%s>Tj' % hx('차 한잔'), 'ET',
                'BT', '0 1 1 0 k', '/C0_0 1 Tf', '14 0 0 14 %.3f %.3f Tm' % (30 + m, 10 + m), '<%s>Tj' % hx('TEA'), 'ET']
    make_fixtures.make_ai(str(src / 'SPOT.ai'), content_fn=spot, colorspaces=SPOT,
                          private=make_fixtures.ai_legacy_private([('차 한잔', 0, 0), ('TEA', 0, 0)]))
    make_fixtures.make_ai(str(src / 'UNAL.ai'))                                     # 정렬 미확인(자체 데이터 없음)
    make_fixtures.make_ai(str(src / 'ALIGNED.ai'), private=make_fixtures.ai_legacy_private([('차 한잔의 여유', 1, 0), ('TEA HOUSE', 0, 0)]))
    out, db = b / 'out', b / 'ds.sqlite'
    run('ds_batch.py', 'scan', src, '--db', db)
    run('ds_batch.py', 'run', src, out, '--db', db, '--workers', 1, '--psd-workers', 1)
    run('make_catalog.py', out, '--db', db)
    return dict(src=src, out=out, db=db, catalog=out / 'catalog.json')


def fields(d, pid):
    return {f['name']: f for f in d['products'][pid]['fields']}


def test_init_marks_exclusions(base, tmp_path):
    ed = tmp_path / 'editable.json'
    rc, out = run('ds_editable.py', 'init', ed, '--catalog', base['catalog'], '--layers', base['out'])
    d = json.load(open(ed, encoding='utf8'))
    assert set(d['products']) == {'SPOT', 'UNAL', 'ALIGNED'} and not any(p['approved'] for p in d['products'].values())
    sp = fields(d, 'SPOT')
    assert sp['텍스트 1']['excluded'] and 'Separation' in sp['텍스트 1']['excluded'][0] and sp['텍스트 1']['editable'] is False
    assert sp['텍스트 2']['excluded'] == [] and sp['텍스트 2']['editable'] is True and sp['텍스트 2']['align'] == 'left'
    un = fields(d, 'UNAL')                                       # 정렬 미확인: 기본은 편집 끔, 정렬 지정 필요
    assert all(f['needs_align'] and f['editable'] is False and f['align'] is None for f in un.values())
    al = fields(d, 'ALIGNED')
    assert al['텍스트 1']['detected_align'] == 'center' and al['텍스트 1']['align'] == 'center'
    # 다시 init해도 운영자 설정은 그대로(목록이 같으면 바꾸지 않음)
    d['products']['ALIGNED']['fields'][0]['max_chars'] = 12
    ds_editable.save(str(ed), d)
    run('ds_editable.py', 'init', ed, '--catalog', base['catalog'], '--layers', base['out'])
    assert fields(json.load(open(ed, encoding='utf8')), 'ALIGNED')['텍스트 1']['max_chars'] == 12


def test_rgb_and_rotated_are_excluded():
    lay = [{'kind': 'text', 'name': 'a', 'text': 'x', 'color_kind': 'rgb', 'align': 'left'},
           {'kind': 'text', 'name': 'b', 'text': 'y', 'angle': 30.0, 'align': 'left'},
           {'kind': 'text', 'name': 'c', 'text': 'z', 'align': 'justify'},
           {'kind': 'text', 'name': 'd', 'text': 'w', 'align': 'right'},
           {'kind': 'text', 'name': 'd', 'text': 'w2', 'align': 'right'}]
    f = {x['name']: x for x in ds_editable.fields_from_layers(lay, 'ai', cfg=ds_editable.ds_config.load({}))}
    assert 'RGB' in f['a']['excluded'][0] and '회전' in f['b']['excluded'][0]
    assert f['c']['needs_align'] and f['c']['detected_align'] is None
    assert f['d']['excluded'] == ['같은 이름 2개']


def test_csv_roundtrip_check_and_approve(base, tmp_path):
    ed, cv = tmp_path / 'editable.json', tmp_path / 'fields.csv'
    run('ds_editable.py', 'init', ed, '--catalog', base['catalog'], '--layers', base['out'])
    run('ds_editable.py', 'export-csv', ed, cv)
    rows = list(csv.reader(open(cv, encoding='utf-8-sig')))
    assert rows[0] == ds_editable.CSV_HEAD
    # 운영자가 표에서 고침: SPOT 텍스트 1(별색, 자동 제외)을 켜고, UNAL 텍스트 1은 켰지만 정렬을 안 정함, UNAL 텍스트 2는 오른쪽·10자
    for r in rows[1:]:
        if r[0] == 'SPOT' and r[1] == '텍스트 1': r[6] = 'Y'
        if r[0] == 'UNAL' and r[1] == '텍스트 1': r[6] = 'Y'
        if r[0] == 'UNAL' and r[1] == '텍스트 2': r[6], r[7], r[8] = 'Y', 'right', '10'
        if r[0] == 'ALIGNED' and r[1] == '텍스트 2': r[8] = '0'
    with open(cv, 'w', encoding='utf-8-sig', newline='') as f: csv.writer(f).writerows(rows)
    run('ds_editable.py', 'import-csv', ed, cv)
    rc, out = run('ds_editable.py', 'check', ed, '--catalog', base['catalog'], '--layers', base['out'], ok=False)
    assert 'SPOT / 텍스트 1: 자동 제외된 칸은' in out and 'UNAL / 텍스트 1: 원본 정렬을 읽지 못했습니다' in out
    assert 'ALIGNED / 텍스트 2: max_chars는 1~200' in out and 'UNAL / 텍스트 2' not in out.split('경고')[0]
    rc, out = run('ds_editable.py', 'approve', ed, 'UNAL', '--by', '운영자', ok=False)        # 오류가 있으면 승인 안 됨
    assert '승인하지 않았습니다' in out and json.load(open(ed, encoding='utf8'))['products']['UNAL']['approved'] is False
    # 고친 뒤 승인
    d = ds_editable.load(str(ed))
    fields(d, 'SPOT')['텍스트 1']['editable'] = False
    fields(d, 'UNAL')['텍스트 1'].update(editable=True, align='center', max_chars=20)
    fields(d, 'ALIGNED')['텍스트 2']['max_chars'] = 15
    ds_editable.save(str(ed), d)
    run('ds_editable.py', 'check', ed, '--catalog', base['catalog'], '--layers', base['out'])
    run('ds_editable.py', 'approve', ed, 'UNAL', 'ALIGNED', '--by', '운영자', '--catalog', base['catalog'], '--layers', base['out'])
    d = ds_editable.load(str(ed))
    assert d['products']['UNAL']['approved'] and d['products']['UNAL']['approved_by'] == '운영자'

    # make_catalog 승인제: 승인한 UNAL·ALIGNED만 편집 칸 공개, SPOT은 준비 중
    dest = tmp_path / 'cat'
    rc, out = run('make_catalog.py', base['out'], '--db', base['db'], '--dest', dest, '--editable', ed)
    assert '편집 칸 공개 2개, 준비 중 1개' in out
    pub = json.load(open(dest / 'catalog_public.json', encoding='utf8'))
    loc = json.load(open(dest / 'catalog.json', encoding='utf8'))
    assert pub['UNAL']['template'] == 'approved' and pub['UNAL']['editable']['texts'] == ['텍스트 1', '텍스트 2']
    assert pub['UNAL']['text_fields'] == {'텍스트 1': {'align': 'center', 'max_chars': 20}, '텍스트 2': {'align': 'right', 'max_chars': 10}}
    assert loc['UNAL']['text_align'] == {'텍스트 1': 'center', '텍스트 2': 'right'} and 'text_align' not in pub['UNAL']
    assert pub['SPOT']['template'] == 'pending' and pub['SPOT']['editable'] == {'texts': [], 'images': []}
    assert set(pub['ALIGNED']) == set(make_catalog.PUBLIC_KEYS + make_catalog.APPROVAL_KEYS)
    assert make_catalog.leak_check(pub, [str(base['src'])]) == []
    issues = list(csv.reader(open(dest / 'catalog_issues.csv', encoding='utf-8-sig')))
    assert any(i[0] == '템플릿 미승인' and i[1] == 'SPOT' for i in issues)
    # 접수 검증이 칸별 글자 수 한도를 지킨다(대기열·작업기 모두 ds_spec.validate)
    ok = {'product_id': 'UNAL', 'edits': {'texts': [{'name': '텍스트 2', 'text': '가나다라마바사아자차'}]}}
    assert ds_spec.validate(ok, pub)['edits']['texts'][0]['text'] == '가나다라마바사아자차'
    with pytest.raises(ds_spec.SpecError, match='10자까지'):
        ds_spec.validate({'product_id': 'UNAL', 'edits': {'texts': [{'name': '텍스트 2', 'text': '가' * 11}]}}, pub)
    with pytest.raises(ds_spec.SpecError, match='편집할 수 없는 글자'):
        ds_spec.validate({'product_id': 'SPOT', 'edits': {'texts': [{'name': '텍스트 2', 'text': 'x'}]}}, pub)

    # 승인 뒤 칸 설정을 바꾸면 승인 무효 → 공개하지 않음
    d = ds_editable.load(str(ed))
    fields(d, 'UNAL')['텍스트 2']['max_chars'] = 99
    ds_editable.save(str(ed), d)
    rc, out = run('ds_editable.py', 'check', ed, ok=False)
    assert 'UNAL: 승인 뒤 칸 설정이나 원본 목록이 바뀌었습니다' in out
    rc, out = run('make_catalog.py', base['out'], '--db', base['db'], '--dest', dest, '--editable', ed)
    pub = json.load(open(dest / 'catalog_public.json', encoding='utf8'))
    assert pub['UNAL']['template'] == 'pending' and pub['UNAL']['editable']['texts'] == []
    assert pub['ALIGNED']['template'] == 'approved'


def test_stale_source_list_unapproves(base, tmp_path):
    ed = tmp_path / 'editable.json'
    run('ds_editable.py', 'init', ed, '--catalog', base['catalog'], '--layers', base['out'])
    run('ds_editable.py', 'approve', ed, 'ALIGNED', '--by', 'op')
    d = ds_editable.load(str(ed))
    p = d['products']['ALIGNED']
    p['fingerprint'] = 'x' * 64                                    # 원본이 바뀐 것처럼(변환기 목록 해시가 다름)
    p['approved_fp'] = ds_editable.approval_fp(p)
    ds_editable.save(str(ed), d)
    rc, out = run('ds_editable.py', 'check', ed, '--catalog', base['catalog'], '--layers', base['out'], ok=False)
    assert 'ALIGNED: 변환기 글자 목록이 바뀌었습니다' in out
    con = __import__('sqlite3').connect(str(base['db']))
    cat, pub, issues, st = make_catalog.build(con, str(base['out']), editable=d)
    assert pub['ALIGNED']['template'] == 'pending'
    # init으로 갱신하면 승인이 풀리고 운영자 설정은 남는다
    run('ds_editable.py', 'init', ed, '--catalog', base['catalog'], '--layers', base['out'])
    p = ds_editable.load(str(ed))['products']['ALIGNED']
    assert p['approved'] is False and '[원본 목록 바뀜' in p['fields'][0]['note']


def test_no_editable_flag_keeps_old_behavior(base):
    con = __import__('sqlite3').connect(str(base['db']))
    cat, pub, issues, st = make_catalog.build(con, str(base['out']))
    assert set(pub['ALIGNED']) == set(make_catalog.PUBLIC_KEYS) and 'template' not in cat['ALIGNED']


def test_add_from_source_file(tmp_path):
    ed = tmp_path / 'e.json'
    src = make_fixtures.make_ai(str(tmp_path / 'one.ai'), private=make_fixtures.ai_legacy_private([('차 한잔의 여유', 2, 0), ('TEA HOUSE', 0, 0)]))
    rc, out = run('ds_editable.py', 'add', ed, 'ONE', src)
    f = fields(ds_editable.load(str(ed)), 'ONE')
    assert f['텍스트 1']['detected_align'] == 'right' and f['텍스트 1']['editable'] is True
    rc, out = run('ds_editable.py', 'add', ed, '../bad', src, ok=False)
    assert '상품 번호 형식 오류' in out


@needs_render
def test_preview_with_long_samples(base, tmp_path):
    ed = tmp_path / 'editable.json'
    run('ds_editable.py', 'init', ed, '--catalog', base['catalog'], '--layers', base['out'])
    d = ds_editable.load(str(ed))
    fields(d, 'ALIGNED')['텍스트 2']['max_chars'] = 40               # 'TEA HOUSE'를 40자로 → 넘침
    ds_editable.save(str(ed), d)
    rc, out = run('ds_editable.py', 'preview', ed, 'ALIGNED', '--catalog', base['catalog'], '--out', tmp_path / 'pv')
    assert '미리보기:' in out and '[칸 문제] 텍스트 2 overflow' in out
    assert '예시 텍스트 2: TEA HOUSE TEA HOUSE' in out
    pngs = [n for n in os.listdir(tmp_path / 'pv') if n.endswith('.preview.png')]
    assert len(pngs) == 1
    job = ds_editable.preview_job('ALIGNED', d['products']['ALIGNED'], json.load(open(base['catalog'], encoding='utf8')))
    assert job['source']['text_align'] == {'텍스트 1': 'center', '텍스트 2': 'left'} and len(job['edits']['texts'][1]['text']) == 40
