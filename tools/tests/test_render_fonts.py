"""A23 글꼴 대응표 통일(렌더 쪽, D13-1): render_job.py가 FONT_MAP·FALLBACK·BOLD_RE 대신 편집기와 같은 ds-editor/fonts.json(v2)을 읽는다.

- 결과가 편집기 기준 구현 test_editor_wave5.ref_map()과 같다(예전 표와의 차이 두 가지: UltraLight는 굵게가 아님, 띄어 쓴 이름도 맞춤).
- 경로는 설정 DS_FONTS_JSON(기본 저장소 ds-editor/fonts.json). 없거나 형식이 틀리면 렌더가 분명한 오류로 실패.
- 서버에 설치되지 않은 글꼴(fc-list)은 대체 글꼴로 그리고 경고·meta(fonts_used.why)에 남긴다.
- 라이선스 미확인(license_checked=false) 글꼴로 그린 렌더는 meta font_license_unchecked에 표시(회원 안내 문구에는 넣지 않음).
- 점검 명령 `python3 -I tools/ds_config.py --check-fonts`(없는 서버 글꼴을 이름으로 출력, 종료 코드 1).
"""
import copy, json, os, subprocess, sys

import pytest

import ds_config
import make_fixtures
import render_job
from conftest import REPO, TOOLS, ai_job, needs_render, psd_job, require_chromium, run_render
from test_editor_wave5 import NAMES, ref_map

FONTS = os.path.join(REPO, 'ds-editor', 'fonts.json')
EXTRA = ['YDMyeongjo-UltraLight', 'Nanum Barun Gothic', 'Nanum Gothic Bold', 'NanumGothicExtraBold', 'NanumMyeongjo-Heavy',
         'NotoSansCJKkr-DemiLight', 'Noto Sans CJK KR Medium', 'SomeFont_B', 'HYHeadLine-Medium', 'Arial-Black']


def table_raw():
    return json.load(open(FONTS, encoding='utf8'))


def test_render_code_has_no_font_patterns():
    """render_job.py에 글꼴 이름 패턴 표가 남아 있지 않다(편집기 app.js와 같이 fonts.json만 읽음)"""
    src = open(os.path.join(TOOLS, 'render_job.py'), encoding='utf8').read()
    for gone in ('FONT_MAP = [', 'BOLD_RE = ', "FALLBACK = ('", "r'NanumBarunGothic'"):
        assert gone not in src, gone


@pytest.mark.parametrize('name', NAMES + EXTRA)
def test_render_matches_editor_reference(name):
    """서버 결과 = ref_map(인쇄 경로)의 항목·굵기·대체 여부"""
    t = table_raw()
    r = ref_map(t, name, True)
    f = next(x for x in t['fonts'] if x['id'] == r['id'])
    m = render_job.map_font(name)
    assert (m['id'], str(m['weight']), m['bold'], m['substituted']) == (r['id'], r['weight'], r['bold'], r['substituted'])
    fam, ttf, subst = render_job.resolve_font(name)
    assert fam == f['server']['family'] and subst == r['substituted']
    assert render_job.is_bold(name) == r['bold']
    want = f['server']['bold'] if r['bold'] else f['server']['regular']
    if want:
        assert ttf and os.path.basename(ttf) == want
    else:
        assert ttf is None                    # TTF 없는 글꼴(노토 CJK OTF): AI 경로는 대체 글꼴로


def test_known_differences_from_old_table():
    """예전 BOLD_RE·FONT_MAP과 달라진 두 가지(wave5-E 2번)"""
    assert render_job.is_bold('YDMyeongjo-UltraLight') is False                 # 예전: 'Ultra'로 굵게
    assert render_job.resolve_font('Nanum Barun Gothic')[0] == 'NanumBarunGothic'   # 예전: 띄어 쓴 이름은 대체 글꼴
    assert render_job.resolve_font('Nanum Barun Gothic')[2] is False
    assert render_job.FALLBACK_FAMILY == next(f for f in table_raw()['fonts'] if f['id'] == table_raw()['fallback'])['server']['family']


def _write(tmp_path, data, name='fonts.json'):
    p = tmp_path / name
    p.write_text(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False), encoding='utf8')
    return str(p)


@pytest.mark.parametrize('mutate, msg', [
    (lambda t: t.update(version=1), 'version'),
    (lambda t: t.update(fallback='nope'), 'fallback'),
    (lambda t: t['fonts'][0].update(match=['(']), '정규식'),
    (lambda t: t['fonts'][2]['server'].update(regular='../../etc/passwd.ttf'), '.ttf'),
    (lambda t: t['fonts'][0].pop('license_checked'), 'license_checked'),
    (lambda t: t['fonts'][1].update(id=t['fonts'][0]['id']), '두 번'),
    (lambda t: next(f for f in t['fonts'] if f['id'] == t['fallback'])['server'].update(bold=None), 'fallback'),
])
def test_bad_table_is_clear_error(tmp_path, mutate, msg):
    t = table_raw(); mutate(t)
    with pytest.raises(ds_config.FontTableError, match=msg):
        ds_config.load_font_table(path=_write(tmp_path, t))


def test_missing_or_broken_table(tmp_path):
    with pytest.raises(ds_config.FontTableError, match='없습니다'):
        ds_config.load_font_table(path=str(tmp_path / 'none.json'))
    with pytest.raises(ds_config.FontTableError, match='읽지 못했습니다'):
        ds_config.load_font_table(path=_write(tmp_path, '{bad'))
    # 설정 DS_FONTS_JSON이 경로를 정한다
    p = _write(tmp_path, table_raw(), 'other.json')
    assert ds_config.load_font_table(ds_config.load({'DS_FONTS_JSON': p}))['path'] == p
    assert ds_config.fonts_json_path(ds_config.load({})) == FONTS


@needs_render
def test_render_fails_clearly_without_table(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_FONTS_JSON': str(tmp_path / 'none.json')})
    assert rc == 2 and meta['status'] == 'fail' and '글꼴 대응표가 없습니다' in meta['error'], out
    assert not os.path.exists(os.path.join(folder, 'print.pdf'))


@needs_render
def test_render_uses_configured_table_and_meta(fx, tmp_path):
    """다른 대응표(DS_FONTS_JSON)를 주면 그 표대로: 나눔고딕을 나눔명조로 대응시키면 렌더도 나눔명조 TTF. meta에 글꼴·라이선스 표시"""
    t = table_raw()
    for f in t['fonts']:
        if f['id'] == 'nanum-myeongjo':
            f['match'] = ['NanumGothic'] + f['match']; f['license_checked'] = True
    t['fonts'].sort(key=lambda f: f['id'] != 'nanum-myeongjo')
    p = _write(tmp_path, t)
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path / 'a', env={'DS_FONTS_JSON': p})
    assert rc == 0, out
    fu = meta['fonts_used']
    assert [x['font_id'] for x in fu] == ['nanum-myeongjo'] and fu[0]['family'] == 'NanumMyeongjo' and fu[0]['license_checked'] is True
    assert meta['font_substituted'] is False and meta['font_license_unchecked'] == []
    assert len(meta['font_table_sha256']) == 64
    # 기본 표: 나눔고딕, 라이선스 미확인 표시
    rc, out, meta2, _ = run_render(ai_job(fx), tmp_path / 'b')
    assert rc == 0, out
    assert [x['font_id'] for x in meta2['fonts_used']] == ['nanum-gothic'] and meta2['font_license_unchecked'] == ['nanum-gothic']
    assert not any('라이선스' in w for w in meta2['warnings'])            # 회원에게 보이는 안내에는 넣지 않음
    assert meta['font_table_sha256'] != meta2['font_table_sha256']


@needs_render
def test_ai_unknown_and_no_ttf_font_substituted_in_meta(fx, tmp_path):
    src = make_fixtures.make_ai(str(tmp_path / 'unk.ai'), font_name='HYHeadLine-Medium')
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    rc, out, meta, _ = run_render(ai_job(fx, source={'type': 'ai', 'path': src}), tmp_path / 'a')
    assert rc == 0, out
    assert meta['font_substituted'] is True and meta['fonts_used'][0]['why'] == 'not_in_table'
    assert meta['fonts_used'][0]['font_id'] == 'nanum-gothic' and meta['fonts_used'][0]['source_font'] == 'HYHeadLine-Medium'
    # 표에는 있으나 TTF가 없는 글꼴(노토 CJK): AI 경로는 대체 글꼴 TTF
    src = make_fixtures.make_ai(str(tmp_path / 'noto.ai'), font_name='NotoSansCJKkr-Bold')
    rc, out, meta, _ = run_render(ai_job(fx, source={'type': 'ai', 'path': src}), tmp_path / 'b')
    assert rc == 0, out
    assert meta['fonts_used'][0]['why'] == 'no_ttf' and meta['fonts_used'][0]['family'] == 'NanumGothic'
    assert meta['fonts_used'][0]['weight'] == 700 and meta['font_substituted'] is True


def test_check_fonts_command(tmp_path):
    """점검 명령: 표의 서버 글꼴(fc-list 이름, TTF 파일)이 없으면 어느 것이 없는지 출력하고 종료 코드 1"""
    t = table_raw()
    t['fonts'].insert(0, {'id': 'ghost-font', 'name': '없는 글꼴', 'family': 'Ghost Font', 'google': None, 'weights': [400], 'pick': False,
                          'match': ['GhostFont'], 'server': {'family': 'GhostFontDS', 'regular': 'GhostFontDS.ttf', 'bold': None},
                          'license': 'test', 'license_checked': False})
    p = _write(tmp_path, t)
    ls, bad = ds_config.check_fonts(path=p)
    line = next(l for l in ls if 'ghost-font' in l)
    assert line.strip().startswith('X') and 'fc-list에 "GhostFontDS" 없음' in line and 'GhostFontDS.ttf 없음' in line and bad == 2
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'ds_config.py'), '--check-fonts'], env=dict(os.environ, DS_FONTS_JSON=p),
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    assert r.returncode == 1 and 'GhostFontDS' in r.stdout.decode('utf8')
    r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'ds_config.py'), '--check-fonts'], stdout=subprocess.PIPE, timeout=60)
    assert r.returncode == 0, r.stdout.decode('utf8')         # 이 장비: 표의 서버 글꼴이 모두 있음


@needs_render
def test_psd_font_not_installed_uses_fallback(fx, tmp_path):
    """PSD(Chromium): 대응표가 가리키는 서버 글꼴이 설치되어 있지 않으면 Chromium이 아무 글꼴로 바꾸지 않게 대체 글꼴 + 경고 + meta"""
    require_chromium()
    if not fx['psd_has_text']: pytest.skip('합성 PSD에 글자 레이어를 만들지 못함')
    t = table_raw()
    for f in t['fonts']:
        if f['id'] == 'nanum-gothic':
            g = copy.deepcopy(f); g.update(id='nanum-gothic-ghost', match=['NanumGothic'])
            g['server'] = dict(g['server'], family='NanumGothicGhostDS')
    t['fonts'].insert(0, g)
    p = _write(tmp_path, t)
    rc, out, meta, folder = run_render(psd_job(fx), tmp_path, env={'DS_FONTS_JSON': p})
    assert rc == 0, out
    fu = {x['name']: x for x in meta['fonts_used']}['title']
    assert fu['why'] == 'not_installed' and fu['family'] == 'NanumGothic' and fu['substituted'] is True
    assert any('설치되어 있지 않아 대체 글꼴' in w for w in meta['warnings']) and meta['font_substituted'] is True


def test_template_json_gets_font_substituted(tmp_path):
    """A23: 변환한 템플릿 JSON(layers)에 font_substituted — 편집기 "대체 글꼴" 안내와 대기열 템플릿 API가 쓰는 값"""
    import ds_batch
    d = {'layers': [{'kind': 'text', 'font': 'NanumGothicBold'}, {'kind': 'image'}]}
    assert ds_batch.mark_font_substituted(d)['font_substituted'] is False
    d['layers'].append({'kind': 'text', 'font': 'HYHeadLine-Medium'})
    d['layers'].append({'kind': 'text', 'font': 'Jua-Regular'})                      # 서버 글꼴 없음(편집기 전용) -> 인쇄는 대체
    r = ds_batch.mark_font_substituted(d)
    assert r['font_substituted'] is True and r['fonts_substituted'] == ['HYHeadLine-Medium', 'Jua-Regular']
