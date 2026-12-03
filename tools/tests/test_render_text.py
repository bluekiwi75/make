"""REVIEW R1·R2·R3·R5 (A05~A10과 겹치는 범위): 글꼴에 없는 글자·넘침은 보류, 줄바꿈, 표 밖 글꼴은 정해진 대체 글꼴,
원본 굵기 유지, 회색 1값 글자 색"""
import os

import pytest

import make_fixtures
import render_job
from conftest import ai_job, needs_render, pf, psd_job, raster_cmyk, require_chromium, run_render

NO_FONT_CHAR = '\U0010FFFD'          # 어떤 글꼴에도 없는 글자(이 환경 fc-list로 확인)


def test_resolve_font_weight_and_fallback():
    fam, ttf, subst = render_job.resolve_font('NanumGothic')
    assert fam == 'NanumGothic' and ttf.endswith('/NanumGothic.ttf') and not subst          # 보통 굵기 그대로(R3)
    assert render_job.resolve_font('NanumGothicBold')[1].endswith('NanumGothicBold.ttf')
    assert render_job.resolve_font('NanumBarunGothicOTFBold')[1].endswith('NanumBarunGothicBold.ttf')
    fam, ttf, subst = render_job.resolve_font('HYHeadLine-Medium')                           # 표 밖 글꼴(R2)
    assert subst and fam == render_job.FALLBACK_FAMILY and ttf and os.path.exists(ttf)


@needs_render
def test_unknown_font_uses_fallback_not_fail(fx, tmp_path):
    src = make_fixtures.make_ai(str(tmp_path / 'unk.ai'), font_name='HYHeadLine-Medium')
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': src}), tmp_path)
    assert rc == 0, out
    assert any('HYHeadLine-Medium -> NanumGothic' in w for w in meta['warnings'])


@needs_render
def test_ai_missing_glyph_holds(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx, edits={'texts': [{'name': '텍스트 1', 'text': '커피 ' + NO_FONT_CHAR + '😀'}]}), tmp_path)
    assert rc == 2 and meta['status'] == 'hold'
    it = pf(meta, '글꼴에 없는 글자')
    assert it['result'] == 'fail' and 'U+1F600' in it['detail'] and 'U+10FFFD' in it['detail']


@needs_render
def test_ai_overflow_holds(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx, edits={'texts': [{'name': '텍스트 2', 'text': 'TEA HOUSE AND COFFEE SHOP ' * 3}]}), tmp_path)
    assert rc == 2 and meta['status'] == 'hold'
    assert pf(meta, '글자 넘침')['result'] == 'fail'
    (tmp_path / 'ok').mkdir()
    rc, out, meta, folder = run_render(ai_job(fx, edits={'texts': [{'name': '텍스트 2', 'text': 'TEA TIME'}]}), tmp_path / 'ok')
    assert rc == 0 and pf(meta, '글자 넘침')['result'] == 'ok'


@needs_render
def test_ai_newline_draws_two_lines(fx, tmp_path):
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    r1 = run_render(ai_job(fx, edits={'texts': [{'name': '텍스트 1', 'text': '커피'}]}), tmp_path / 'a')
    r2 = run_render(ai_job(fx, edits={'texts': [{'name': '텍스트 1', 'text': '커피\n커피'}]}), tmp_path / 'b')
    # wave4: 아래로 이어 그린 둘째 줄이 합성 AI의 "TEA HOUSE"와 실제로 겹친다 -> 글자 겹침 검사가 hold로 잡는다.
    assert r1[0] == 0 and r2[0] == 2 and r2[2]['status'] == 'hold'
    assert pf(r2[2], '글자 겹침')['result'] == 'fail' and '텍스트 2' in pf(r2[2], '글자 겹침')['detail']
    assert any('2줄' in w for w in r2[2]['warnings'])
    r2 = run_render(ai_job(fx, edits={'texts': [{'name': '텍스트 1', 'text': '커피\n커피'}]}), tmp_path / 'b',
                    env={'DS_OVERLAP_ACTION': 'warn'})          # 설정으로 경고만 하게 바꿀 수 있다
    assert r2[0] == 0 and pf(r2[2], '글자 겹침')['result'] == 'warn'
    k1 = (raster_cmyk(os.path.join(r1[3], 'print.pdf'), tmp_path, 100, 'a')[..., 3] > 128).sum()
    k2 = (raster_cmyk(os.path.join(r2[3], 'print.pdf'), tmp_path, 100, 'b')[..., 3] > 128).sum()
    assert k2 > k1 * 1.6                                              # 두 번째 줄이 실제로 그려짐(사라지지 않음)


@needs_render
def test_gray_text_color_one_value(fx, tmp_path):
    """회색 1값(g) 글자를 바꿔도 실패하지 않는다(R5). 회색은 K 단독"""
    lines = [('차 한잔의 여유', 28.0, 30.0, 40.0, (0.0,)), ('TEA HOUSE', 14.0, 30.0, 14.0, (0, 1, 1, 0))]
    src = make_fixtures.make_ai(str(tmp_path / 'gray.ai'), lines=lines)
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': src}), tmp_path)
    assert rc == 0, out
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, 150).reshape(-1, 4)
    k = a[a[:, 3] > 128]
    assert len(k) > 300 and k[:, :3].max() == 0


@needs_render
def test_psd_missing_glyph_and_overflow_hold(fx, tmp_path):
    require_chromium()
    (tmp_path / 'g').mkdir(); (tmp_path / 'o').mkdir()
    rc, out, meta, folder = run_render(psd_job(fx, edits={'texts': [{'name': 'title', 'text': '봄 ' + NO_FONT_CHAR}], 'images': []}), tmp_path / 'g')
    assert meta['status'] == 'hold' and pf(meta, '글꼴에 없는 글자')['result'] == 'fail', out
    rc, out, meta, folder = run_render(psd_job(fx, edits={'texts': [{'name': 'title', 'text': '여름 맞이 대 할인 행사 진행 중입니다'}], 'images': []}), tmp_path / 'o')
    assert meta['status'] == 'hold' and pf(meta, '글자 넘침')['result'] == 'fail', out
