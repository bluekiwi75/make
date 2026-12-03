"""PLAN A11: make_catalog.py 카탈로그 생성기 시험 (합성 파일만 사용)."""
import csv, json, os, sqlite3, subprocess, sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
for p in (TOOLS, HERE):
    if p not in sys.path: sys.path.insert(0, p)

import make_catalog  # noqa: E402
import test_batch_synth as synth  # noqa: E402


def run(script, *args):
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, script)] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
    out = r.stdout.decode('utf8', 'replace')
    assert r.returncode == 0, out
    return out


@pytest.fixture(scope='module')
def cat(tmp_path_factory):
    base = tmp_path_factory.mktemp('cat')
    src = base / '원본 폴더'; (src / 'x').mkdir(parents=True); (src / 'y').mkdir()
    synth.make_ai(str(src / 'PAIR1.ai'), 180, 60)                        # 짝: AI 우선
    synth.make_psd(str(src / 'PAIR1.psd'), size=(900, 300), ppi=150)
    synth.make_ai(str(src / 'RATIO.ai'), 180, 60)                        # 짝이지만 비율 다름
    synth.make_psd(str(src / 'RATIO.psd'), size=(600, 600), ppi=150)
    (src / 'AIFAIL.ai').write_bytes(b'%PDF-1.4\n garbage')               # AI 실패 → PSD
    synth.make_psd(str(src / 'AIFAIL.psd'), size=(600, 200), ppi=300)
    synth.make_psd(str(src / 'DUPNAME.psd'), n_layers=3, dup_names=True)  # 그림 레이어 'pic' 2개
    synth.make_ai(str(src / 'x' / 'TWICE.ai'))                           # 같은 상품 번호 AI 2개
    synth.make_ai(str(src / 'y' / 'TWICE.ai'))
    synth.make_ai(str(src / 'ONLYAI.ai'), 90, 50)
    synth.make_ai(str(src / 'old_name.ai'), 90, 50)                      # 대응 CSV로 번호 바꿈
    out, db = base / 'out', base / 'ds.sqlite'
    run('ds_batch.py', 'scan', src, '--db', db)
    run('ds_batch.py', 'run', src, out, '--db', db, '--workers', 1, '--psd-workers', 1)
    mp = base / 'map.csv'
    with open(mp, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f); w.writerow(['경로', '상품번호', '분류'])
        w.writerow([str(src / 'old_name.ai'), 'NEW-001', 'sheet'])
        w.writerow([str(src / 'ONLYAI.ai'), 'ONLYAI', 'small'])
    log = run('make_catalog.py', out, '--db', db, '--map', mp)
    return dict(src=src, out=out, db=db, log=log,
                cat=json.load(open(out / 'catalog.json', encoding='utf8')),
                pub=json.load(open(out / 'catalog_public.json', encoding='utf8')),
                issues=list(csv.reader(open(out / 'catalog_issues.csv', encoding='utf-8-sig')))[1:])


def test_primary_rules(cat):
    c = cat['cat']
    assert c['PAIR1']['primary'] == 'ai' and set(c['PAIR1']['sources']) == {'ai', 'psd'}
    assert c['AIFAIL']['primary'] == 'psd' and set(c['AIFAIL']['sources']) == {'psd'}
    assert c['DUPNAME']['primary'] == 'psd'


def test_trim_sizes_and_bleed(cat):
    c = cat['cat']
    assert c['PAIR1']['trim_mm'] == [180.0, 60.0] and c['PAIR1']['sizes_mm'] == [[180.0, 60.0]]
    assert c['AIFAIL']['trim_mm'] == [50.8, 16.9]                       # 600×200px @300ppi
    assert c['NEW-001']['category'] == 'sheet' and c['NEW-001']['bleed_default_mm'] == 3
    assert c['ONLYAI']['category'] == 'small' and c['ONLYAI']['bleed_default_mm'] == 1
    assert c['PAIR1']['category'] == 'unknown' and c['PAIR1']['bleed_default_mm'] == 0


def test_mapping_overrides_stem(cat):
    assert 'NEW-001' in cat['cat'] and 'old_name' not in cat['cat']


def test_editable_and_duplicates(cat):
    c = cat['cat']
    assert c['PAIR1']['editable'] == {'texts': ['텍스트 1', '텍스트 2'], 'images': []}
    assert 'pic' not in c['DUPNAME']['editable']['images'] and 'layer2' in c['DUPNAME']['editable']['images']
    assert any(i[0] == '레이어 이름 중복' and i[1] == 'DUPNAME' and '"pic" 2개' in i[3] for i in cat['issues'])
    lay = json.load(open(cat['out'] / 'layers' / (c['PAIR1']['layers_id'] + '.json'), encoding='utf8'))
    assert {l['name'] for l in lay['layers'] if l['kind'] == 'text'} >= set(c['PAIR1']['editable']['texts'])


def test_issues(cat):
    kinds = {(i[0], i[1]) for i in cat['issues']}
    assert ('상품번호 겹침', 'TWICE') in kinds and 'TWICE' not in cat['cat']
    assert ('AI·PSD 비율 다름', 'RATIO') in kinds and ('AI·PSD 비율 다름', 'PAIR1') not in kinds
    assert sum(1 for i in cat['issues'] if i[0] == '상품번호 겹침') == 2


def test_public_has_no_paths(cat):
    pub = cat['pub']
    assert set(pub) == set(cat['cat'])
    for pid, e in pub.items():
        assert set(e) == set(make_catalog.PUBLIC_KEYS)
    txt = json.dumps(pub, ensure_ascii=False)
    assert '"path"' not in txt and '"sources"' not in txt and '"primary"' not in txt
    assert str(cat['src']) not in txt and '원본 폴더' not in txt
    assert make_catalog.leak_check(pub, [str(cat['src'])]) == []


def test_leak_check_and_scrub():
    pub = {'P': {'trim_mm': [1, 1], 'category': 'unknown', 'bleed_default_mm': 0, 'sizes_mm': [[1, 1]],
                 'editable': {'texts': ['/data/원본/a.ai', 'ok'], 'images': []}, 'layers_id': 'x'}}
    assert make_catalog.leak_check(pub, ['/data/원본']) == ['/data/원본']
    issues = []
    make_catalog.scrub(pub, ['/data/원본'], issues)
    assert pub['P']['editable']['texts'] == ['ok'] and issues
    assert make_catalog.leak_check({'P': {'sources': {}}}, []) == ['키:sources']


def test_source_of_reads_both_formats(cat):
    assert make_catalog.source_of({'type': 'psd', 'path': '/a/b.psd'}) == ('psd', '/a/b.psd')
    t, p = make_catalog.source_of(cat['cat']['PAIR1'])
    assert t == 'ai' and p.endswith('PAIR1.ai')
    with open(os.path.join(TOOLS, 'examples', 'catalog.json'), encoding='utf8') as f:
        old = json.load(f)
    assert all(make_catalog.source_of(e)[0] in ('ai', 'psd') for e in old.values())


def test_product_id_rules():
    assert make_catalog.product_id(' 677252W ') == '677252W'
    assert make_catalog.product_id('명함_001') == '명함_001'
    assert make_catalog.product_id('a/b') is None and make_catalog.product_id('..x') is None
    assert make_catalog.product_id('a\x00') is None and make_catalog.product_id('') is None
    nfd = '한'                                   # 맥에서 온 NFD '한'
    assert make_catalog.product_id(nfd) == '한'


def test_pending_ai_not_decided(tmp_path):
    """AI를 아직 변환하지 않았으면 PSD로 정하지 않는다(D11: AI 우선)."""
    src = tmp_path / 's'; src.mkdir()
    synth.make_ai(str(src / 'Q.ai')); synth.make_psd(str(src / 'Q.psd'))
    db, out = tmp_path / 'd.sqlite', tmp_path / 'o'
    run('ds_batch.py', 'scan', src, '--db', db)
    run('ds_batch.py', 'run', src, out, '--db', db, '--ext', 'psd', '--psd-workers', 1)
    con = sqlite3.connect(db)
    c, pub, issues, st = make_catalog.build(con, str(out))
    assert 'Q' not in c and st['not_converted'] == 1
