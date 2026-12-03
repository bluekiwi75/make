"""A35 + R4/R5(wave4): 카탈로그가 PSD 렌더 판정(layers/flat/disabled)과 AI 글자 편집 가능 여부를 반영한다.
- 반영 못 하는 PSD 요소로 저장된 합성 그림과 2% 넘게 다르면 render=flat, 편집 가능 목록 비움, 판정 근거가 issues에
- AI 글자 색을 못 읽은 글자(별색 등)는 편집 가능 목록에서 뺌
- 정렬을 못 읽은 AI 글자는 align_unknown으로 표시, DS_UNALIGNED_TEXT=exclude면 뺌"""
import csv, json, os, sqlite3, subprocess, sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
for p in (TOOLS, HERE):
    if p not in sys.path: sys.path.insert(0, p)

import make_catalog  # noqa: E402
import make_fixtures  # noqa: E402

SPOT = '/CS0 [/Separation /Gold /DeviceCMYK << /FunctionType 2 /Domain [0 1] /C0 [0 0 0 0] /C1 [0 0.2 1 0] /N 1 >>]'


def run(script, *args, env=None):
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, script)] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600, env=dict(os.environ, **(env or {})))
    out = r.stdout.decode('utf8', 'replace')
    assert r.returncode == 0, out
    return out


@pytest.fixture(scope='module')
def cat(tmp_path_factory):
    base = tmp_path_factory.mktemp('catr')
    src = base / 'src'; src.mkdir()
    make_fixtures.make_psd_feature(str(src / 'FLAT.psd'), 'multiply')
    make_fixtures.make_psd_feature(str(src / 'MASK.psd'), 'mask')
    make_fixtures.make_psd_feature(str(src / 'TINY.psd'), 'tiny_multiply')

    def spot(hx, m):
        return ['BT', '/CS0 cs 1 scn', '/C0_0 1 Tf', '28 0 0 28 %.3f %.3f Tm' % (30 + m, 40 + m), '<%s>Tj' % hx('차 한잔'), 'ET',
                'BT', '0 1 1 0 k', '/C0_0 1 Tf', '14 0 0 14 %.3f %.3f Tm' % (30 + m, 10 + m), '<%s>Tj' % hx('TEA'), 'ET']
    make_fixtures.make_ai(str(src / 'SPOT.ai'), content_fn=spot, colorspaces=SPOT,
                          private=make_fixtures.ai_legacy_private([('차 한잔', 0, 0), ('TEA', 0, 0)]))
    make_fixtures.make_ai(str(src / 'UNAL.ai'))                                  # 자체 데이터 없음 = 정렬 미확인
    make_fixtures.make_ai(str(src / 'ALIGNED.ai'), private=make_fixtures.ai_legacy_private(
        [('차 한잔의 여유', 1, 0), ('TEA HOUSE', 0, 0)]))
    out, db = base / 'out', base / 'ds.sqlite'
    run('ds_batch.py', 'scan', src, '--db', db)
    run('ds_batch.py', 'run', src, out, '--db', db, '--workers', 1, '--psd-workers', 1)
    log = run('make_catalog.py', out, '--db', db)
    con = sqlite3.connect(str(db))
    meta = {os.path.basename(p): json.loads(m or '{}') for p, m in con.execute('SELECT path, meta FROM files')}
    return dict(out=out, db=db, log=log, meta=meta, con=con,
                cat=json.load(open(out / 'catalog.json', encoding='utf8')),
                pub=json.load(open(out / 'catalog_public.json', encoding='utf8')),
                issues=list(csv.reader(open(out / 'catalog_issues.csv', encoding='utf-8-sig')))[1:])


def test_batch_records_psd_render(cat):
    m = cat['meta']
    assert m['FLAT.psd']['psd_render'] == 'flat' and m['FLAT.psd']['psd_diff_pct'] > 2
    assert any('MULTIPLY' in s for s in m['FLAT.psd']['psd_issues'])
    assert m['MASK.psd']['psd_render'] == 'layers' and m['MASK.psd']['psd_issues'] == []
    assert m['TINY.psd']['psd_render'] == 'layers' and m['TINY.psd']['psd_diff_pct'] < 2


def test_catalog_flat_and_layers(cat):
    c, pub = cat['cat'], cat['pub']
    assert c['FLAT']['render'] == 'flat' and c['FLAT']['editable'] == {'texts': [], 'images': []}
    assert 'render' not in pub['FLAT'] and pub['FLAT']['editable'] == {'texts': [], 'images': []}   # 공개본 키는 그대로 6개
    assert c['MASK']['render'] == 'layers' and 'photo' in c['MASK']['editable']['images']
    flat = [i for i in cat['issues'] if i[0] == '합성 그림만 사용']
    assert flat and flat[0][1] == 'FLAT' and 'MULTIPLY' in flat[0][3] and '다른 화소' in flat[0][3]    # 판정 근거


def test_ai_text_edit_block_and_alignment(cat):
    c = cat['cat']
    assert c['SPOT']['editable']['texts'] == ['텍스트 2']                       # 별색 글자는 뺌
    assert any(i[0] == '글자 편집 불가' and i[1] == 'SPOT' and 'Separation' in i[3] for i in cat['issues'])
    assert c['UNAL']['align_unknown'] == ['텍스트 1', '텍스트 2'] and c['UNAL']['editable']['texts'] == ['텍스트 1', '텍스트 2']
    assert any(i[0] == '정렬 미확인' and i[1] == 'UNAL' for i in cat['issues'])
    assert 'align_unknown' not in c['ALIGNED']


def test_unaligned_exclude_option(cat):
    cat_out, pub, issues, st = make_catalog.build(cat['con'], str(cat['out']), unaligned='exclude')
    assert cat_out['UNAL']['editable']['texts'] == [] and cat_out['ALIGNED']['editable']['texts'] == ['텍스트 1', '텍스트 2']
