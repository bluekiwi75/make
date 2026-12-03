"""wave8: 편집 칸 지정 도구(ds_editable.py)의 글꼴 검사(A48, D39), 원래 글자 재입력 비교·시험 그림 일괄 비교(A46, D36),
승인 상품 목록·승인 자산만 복사(A44, D35).

- check: 편집으로 연 칸의 글꼴이 대응표에 없거나 서버에 없어 대체되면 언제나 오류(D39 5번). 라이선스 미확인(license_checked=false)
  글꼴이면 DS_FONT_LICENSE_STRICT=1(운영)에서 오류, 0(개발)에서 경고. 확인된 글꼴이라도 확인 날짜·출처 키가 없으면 경고.
  승인(approve)과 공개(make_catalog --editable)도 같은 판정을 따른다.
- preview --original: 원래 글자를 그대로 다시 넣은 렌더 = 원본 그대로 렌더(칸 상자·페이지의 다른 화소가 DS_COMPARE_MAX_PCT 이하).
- snapshot: 승인 템플릿의 시험 그림(긴 예시·원래 글자)을 만들고 --compare 이전 폴더와 달라진 것만 보고(종료 코드 1).
- approved-list / make_catalog의 catalog_approved.txt: 승인된 상품 번호만. deploy-assets: 승인 상품 자산만 로컬 폴더로(기본 dry-run).
"""
import json, os, subprocess, sys

import pytest

import ds_editable
import make_fixtures
from conftest import REPO, needs_render

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
FONTS = os.path.join(REPO, 'ds-editor', 'fonts.json')


def run(script, *args, ok=True, env=None):
    e = dict(os.environ)
    for k, v in (env or {}).items():
        if v is None: e.pop(k, None)
        else: e[k] = v
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, script)] + [str(a) for a in args],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=900, env=e)
    out = r.stdout.decode('utf8', 'replace')
    if ok is not None:
        assert (r.returncode == 0) == ok, out
    return r.returncode, out


def font_table(tmp, checked=(), with_keys=True):
    t = json.load(open(FONTS, encoding='utf8'))
    for f in t['fonts']:
        if f['id'] in checked:
            f['license_checked'] = True
            if with_keys:
                f.update(license_checked_at='2026-12-01', license_source='https://example.invalid/OFL.txt')
    p = os.path.join(str(tmp), 'fonts_%s_%d.json' % ('-'.join(checked) or 'none', with_keys))
    with open(p, 'w', encoding='utf8') as f: json.dump(t, f, ensure_ascii=False)
    return p


@pytest.fixture(scope='module')
def base(tmp_path_factory):
    b = tmp_path_factory.mktemp('ed8')
    src = b / 'src'; src.mkdir()
    make_fixtures.make_ai(str(src / 'ALIGNED.ai'), private=make_fixtures.ai_legacy_private([('차 한잔의 여유', 1, 0), ('TEA HOUSE', 0, 0)]))
    make_fixtures.make_ai(str(src / 'LEFT.ai'), private=make_fixtures.ai_legacy_private([('차 한잔의 여유', 0, 0), ('TEA HOUSE', 2, 0)]))
    make_fixtures.make_ai(str(src / 'SUBST.ai'), font_name='UnknownFontX',
                          private=make_fixtures.ai_legacy_private([('차 한잔의 여유', 0, 0), ('TEA HOUSE', 0, 0)]))
    out, db = b / 'out', b / 'ds.sqlite'
    run('ds_batch.py', 'scan', src, '--db', db)
    run('ds_batch.py', 'run', src, out, '--db', db, '--workers', 1, '--psd-workers', 1)
    run('make_catalog.py', out, '--db', db)
    ed = b / 'editable.json'
    run('ds_editable.py', 'init', ed, '--catalog', out / 'catalog.json', '--layers', out)
    return dict(b=b, src=src, out=out, db=db, catalog=out / 'catalog.json', ed=ed)


def fields(d, pid):
    return {f['name']: f for f in d['products'][pid]['fields']}


# ------------------------------------------------------------ A48 글꼴
def test_init_records_font_and_fingerprint_compat():
    lay = [{'kind': 'text', 'name': 'a', 'text': 'x', 'align': 'left', 'font': 'NanumGothic'}]
    f = ds_editable.fields_from_layers(lay, 'ai', cfg=ds_editable.ds_config.load({}))
    assert f[0]['font'] == 'NanumGothic'
    old = [dict(f[0])]; old[0].pop('font')
    # 글꼴 정보가 없던 옛 칸의 지문은 예전 계산과 같다(옛 승인은 그대로), 글꼴이 있으면 지문에 들어간다
    assert ds_editable.fingerprint('ai', old) != ds_editable.fingerprint('ai', f)
    legacy = __import__('hashlib').sha256(json.dumps(['ai', ['a', 'x', [], 'left', False]], ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    assert ds_editable.fingerprint('ai', old) == legacy


def test_check_font_errors_strict_and_dev(base, tmp_path):
    d = ds_editable.load(str(base['ed']))
    assert fields(d, 'ALIGNED')['텍스트 1']['font'] == 'NanumGothic' and fields(d, 'SUBST')['텍스트 1']['font'] == 'UnknownFontX'
    # 운영(1): 미확인 글꼴 칸 = 오류, 대체 글꼴 칸 = 오류
    rc, out = run('ds_editable.py', 'check', base['ed'], ok=False, env={'DS_FONT_LICENSE_STRICT': '1'})
    assert '오류: ALIGNED / 텍스트 1: 라이선스 미확인 글꼴(nanum-gothic' in out
    assert '오류: SUBST / 텍스트 1: 대체 글꼴로 그려집니다(대응표에 없는 글꼴 UnknownFontX → nanum-gothic)' in out
    # 개발(0): 라이선스는 경고, 대체는 그래도 오류
    rc, out = run('ds_editable.py', 'check', base['ed'], ok=False, env={'DS_FONT_LICENSE_STRICT': '0'})
    assert '경고: ALIGNED / 텍스트 1: 라이선스 미확인 글꼴' in out and '(DS_FONT_LICENSE_STRICT=0이라 경고)' in out
    assert '오류: SUBST / 텍스트 1: 대체 글꼴' in out and '오류: ALIGNED' not in out
    # 확인된 대응표: 오류 없음(대체 칸만 남음). 확인 날짜·출처 키가 없으면 경고
    ok_t = font_table(tmp_path, ('nanum-gothic',))
    rc, out = run('ds_editable.py', 'check', base['ed'], ok=False, env={'DS_FONT_LICENSE_STRICT': '1', 'DS_FONTS_JSON': ok_t})
    assert 'ALIGNED' not in out.replace('경고: ALIGNED / 텍스트 1: 글자 수 한도', '').replace('경고: ALIGNED / 텍스트 2: 글자 수 한도', '')
    nokeys = font_table(tmp_path, ('nanum-gothic',), with_keys=False)
    rc, out = run('ds_editable.py', 'check', base['ed'], ok=False, env={'DS_FONT_LICENSE_STRICT': '1', 'DS_FONTS_JSON': nokeys})
    assert '경고: ALIGNED / 텍스트 1: 글꼴 nanum-gothic의 확인 날짜·출처(license_checked_at, license_source)가 대응표에 없습니다' in out
    # 대응표를 읽지 못하면 오류
    rc, out = run('ds_editable.py', 'check', base['ed'], ok=False, env={'DS_FONTS_JSON': str(tmp_path / 'none.json')})
    assert '글꼴 대응표를 읽지 못해' in out


def test_font_info_missing_and_status():
    t = ds_editable.ds_config.load_font_table()
    st = ds_editable.font_status('NanumGothicBold', 'ai', t)
    assert st['font_id'] == 'nanum-gothic' and not st['substituted'] and st['license_checked'] is False
    st = ds_editable.font_status('NotoSansCJKkr-Regular', 'ai', t)      # 서버 TTF 없음 -> AI는 대체
    assert st['substituted'] and st['why'] == 'no_ttf' and st['font_id'] == t['fallback']['id']
    e, w = ds_editable.font_problems('P / a', {'name': 'a'}, 'ai', t, True)
    assert e and '원본 글꼴 정보가 없습니다' in e[0]
    e, w = ds_editable.font_problems('P / a', {'name': 'a'}, 'ai', t, False)
    assert not e and w


def test_approve_and_publish_follow_font_rule(base, tmp_path):
    ed = tmp_path / 'e.json'
    ed.write_bytes(base['ed'].read_bytes())
    rc, out = run('ds_editable.py', 'approve', ed, 'ALIGNED', '--by', 'op', ok=False, env={'DS_FONT_LICENSE_STRICT': '1'})
    assert '승인하지 않았습니다' in out
    rc, out = run('ds_editable.py', 'approve', ed, 'SUBST', '--by', 'op', ok=False, env={'DS_FONT_LICENSE_STRICT': '0'})
    assert '대체 글꼴' in out
    run('ds_editable.py', 'approve', ed, 'ALIGNED', '--by', 'op', env={'DS_FONT_LICENSE_STRICT': '0'})
    # 개발에서 승인했어도 운영 설정의 카탈로그 생성은 미확인 글꼴 칸을 공개하지 않는다
    dest = tmp_path / 'cat'
    rc, out = run('make_catalog.py', base['out'], '--db', base['db'], '--dest', dest, '--editable', ed, env={'DS_FONT_LICENSE_STRICT': '1'})
    assert json.load(open(dest / 'catalog_public.json', encoding='utf8'))['ALIGNED']['template'] == 'pending'
    rc, out = run('make_catalog.py', base['out'], '--db', base['db'], '--dest', dest, '--editable', ed,
                  env={'DS_FONT_LICENSE_STRICT': '1', 'DS_FONTS_JSON': font_table(tmp_path, ('nanum-gothic',))})
    assert json.load(open(dest / 'catalog_public.json', encoding='utf8'))['ALIGNED']['template'] == 'approved'


# ------------------------------------------------------------ A44 승인 목록·배포 보조
@pytest.fixture(scope='module')
def approved(base, tmp_path_factory):
    t = tmp_path_factory.mktemp('appr')
    ed = t / 'e.json'
    ed.write_bytes(base['ed'].read_bytes())
    run('ds_editable.py', 'approve', ed, 'ALIGNED', 'LEFT', '--by', 'op', env={'DS_FONT_LICENSE_STRICT': '0'})
    dest = t / 'cat'
    rc, out = run('make_catalog.py', base['out'], '--db', base['db'], '--dest', dest, '--editable', ed, env={'DS_FONT_LICENSE_STRICT': '0'})
    return dict(t=t, ed=ed, cat=dest, out=out)


def test_approved_list_exports(approved, base, tmp_path):
    assert (approved['cat'] / 'catalog_approved.txt').read_text(encoding='utf8') == 'ALIGNED\nLEFT\n'
    assert 'catalog_approved.txt' in approved['out']
    pub = approved['cat'] / 'catalog_public.json'
    rc, out = run('ds_editable.py', 'approved-list', pub)
    assert out == 'ALIGNED\nLEFT\n'
    run('ds_editable.py', 'approved-list', pub, '--out', tmp_path / 'a.json', '--format', 'json')
    assert json.load(open(tmp_path / 'a.json', encoding='utf8')) == {'approved': ['ALIGNED', 'LEFT'], 'count': 2}
    run('ds_editable.py', 'approved-list', pub, '--out', tmp_path / 'a.csv', '--format', 'csv')
    assert (tmp_path / 'a.csv').read_text(encoding='utf8') == 'product_id\nALIGNED\nLEFT\n'
    # 승인제가 아닌 공개본(template 없음)은 거부
    rc, out = run('ds_editable.py', 'approved-list', base['out'] / 'catalog_public.json', ok=False)
    assert '승인제' in out


def test_deploy_assets_copies_only_approved(approved, base, tmp_path):
    pub_p = approved['cat'] / 'catalog_public.json'
    pub = json.load(open(pub_p, encoding='utf8'))
    lid = {p: pub[p]['layers_id'] for p in pub}
    # 승인 전 상품(SUBST)에도 자산 폴더를 하나 만들어 둔다(복사되면 안 됨)
    adir = base['out'] / 'assets' / lid['SUBST']; adir.mkdir(parents=True, exist_ok=True); (adir / 'x.png').write_bytes(b'png')
    web = tmp_path / 'web'
    (web / 'layers').mkdir(parents=True)
    (web / 'layers' / 'OLDLID.json').write_text('{}')                 # 예전에 승인됐다가 취소된 상품
    (web / 'layers' / 'notes.txt').write_text('keep')                 # 규칙 밖 파일은 건드리지 않음
    rc, out = run('ds_editable.py', 'deploy-assets', pub_p, '--src', base['out'], '--dest', web)
    assert 'dry-run: 승인된 상품 2개' in out and '지울 후보 1개' in out
    assert sorted(os.listdir(web / 'layers')) == ['OLDLID.json', 'notes.txt']          # dry-run은 아무것도 안 바꿈
    rc, out = run('ds_editable.py', 'deploy-assets', pub_p, '--src', base['out'], '--dest', web, '--prune', ok=False)
    assert '--apply와 함께' in out
    rc, out = run('ds_editable.py', 'deploy-assets', pub_p, '--src', base['out'], '--dest', web, '--apply', '--prune')
    got = sorted(os.path.relpath(os.path.join(r, f), web) for r, _, fs in os.walk(web) for f in fs)
    want = sorted(['layers/notes.txt'] + ['layers/%s.json' % lid[p] for p in ('ALIGNED', 'LEFT')] +
                  ['preview/%s.png' % lid[p] for p in ('ALIGNED', 'LEFT') if (base['out'] / 'preview' / (lid[p] + '.png')).exists()])
    assert got == want, got
    assert not any(lid['SUBST'] in g for g in got)
    rc, out = run('ds_editable.py', 'deploy-assets', pub_p, '--src', base['out'], '--dest', web, '--apply')
    assert '복사 0개' in out                                        # 바뀐 것이 없으면 다시 쓰지 않음
    # 원격 주소·겹치는 폴더는 거부
    for bad in ('host:/srv/ds/templates', 'ssh://host/x', str(base['out'] / 'sub')):
        rc, out = run('ds_editable.py', 'deploy-assets', pub_p, '--src', base['out'], '--dest', bad, '--apply', ok=False)
        assert '로컬 폴더만' in out or '겹치지 않는' in out


# ------------------------------------------------------------ A46 원래 글자 재입력·시험 그림 일괄 비교
@needs_render
def test_preview_original_same_and_changed(base, tmp_path):
    rc, out = run('ds_editable.py', 'preview', base['ed'], 'ALIGNED', '--catalog', base['catalog'], '--out', tmp_path / 'o', '--original')
    assert '칸 텍스트 1: 다른 화소' in out and '결과: 원본과 같음' in out
    assert os.path.exists(tmp_path / 'o' / 'ALIGNED.original-diff.png')
    # 렌더가 원래 글자를 다르게 그리는 경우(여기서는 기록된 원래 글자를 바꿔 흉내): 다름, 종료 코드 1
    d = ds_editable.load(str(base['ed']))
    fields(d, 'ALIGNED')['텍스트 2']['text'] = 'TEA HOUZE'
    ed2 = tmp_path / 'e2.json'; ds_editable.save(str(ed2), d)
    rc, out = run('ds_editable.py', 'preview', ed2, 'ALIGNED', '--catalog', base['catalog'], '--out', tmp_path / 'o2', '--original', ok=False)
    assert '칸 텍스트 2: 다른 화소' in out and '기준 1% 넘음' in out and '원본과 다름' in out
    # 편집 칸이 없는 상품은 오류
    for f in d['products']['LEFT']['fields']: f['editable'] = False
    ds_editable.save(str(ed2), d)
    rc, out = run('ds_editable.py', 'preview', ed2, 'LEFT', '--catalog', base['catalog'], '--out', tmp_path / 'o3', '--original', ok=False)
    assert '편집으로 연 칸이 없습니다' in out


@needs_render
def test_snapshot_regenerate_and_compare(approved, base, tmp_path):
    s1, s2, s3 = tmp_path / 's1', tmp_path / 's2', tmp_path / 's3'
    rc, out = run('ds_editable.py', 'snapshot', approved['ed'], '--catalog', base['catalog'], '--out', s1)
    rec = json.load(open(s1 / 'snapshot.json', encoding='utf8'))
    assert sorted(rec['products']) == ['ALIGNED', 'LEFT'] and rec['render_version']          # 승인된 것만
    assert all(os.path.exists(s1 / p / (k + '.png')) for p in rec['products'] for k in ('sample', 'original'))
    rc, out = run('ds_editable.py', 'snapshot', approved['ed'], '--catalog', base['catalog'], '--out', s2, '--compare', s1)
    assert '같음 4, 달라짐 0' in out
    # 렌더 결과가 바뀐 것처럼(미리보기 해상도 설정을 바꿈): 달라진 것만 보고, 종료 코드 1
    rc, out = run('ds_editable.py', 'snapshot', approved['ed'], '--catalog', base['catalog'], '--out', s3, '--compare', s1, '--only', 'LEFT',
                  ok=False, env={'DS_PREVIEW_MAX_PX': '600'})
    assert '[달라짐] LEFT sample: 그림 크기' in out and '[없어짐] ALIGNED' in out
    # 이전 기록이 없으면 오류
    rc, out = run('ds_editable.py', 'snapshot', approved['ed'], '--catalog', base['catalog'], '--out', tmp_path / 's4', '--compare',
                  tmp_path / 'none', ok=False)
    assert '이전 시험 그림 기록을 읽지 못했습니다' in out
