"""ai_to_ds 변환기: 작업 영역 판정(REVIEW C2), 샘플 전용 규칙 제거(C1), 실태 조사용 info 키(A02). 합성 PDF만 사용."""
import os, sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.dirname(HERE)
for p in (TOOLS, HERE):
    if p not in sys.path: sys.path.insert(0, p)

import ai_to_ds  # noqa: E402
import test_batch_synth as synth  # noqa: E402

RENDER_KEYS = ('segs', 'paths', 'texts', 'rasters', 'page_pt', 'area_pt', 'fonts', 'pages')


def conv(tmp_path, name, **kw):
    return ai_to_ds.convert(synth.make_ai(str(tmp_path / (name + '.ai')), **kw))


def test_render_keys_kept(tmp_path):
    """렌더러(render_job.render_ai)가 쓰는 키와 텍스트 레이어 키는 그대로 있다(추가만 함)."""
    data, info = conv(tmp_path, 'k')
    assert all(k in info for k in RENDER_KEYS)
    t = [l for l in data['layers'] if l['kind'] == 'text']
    assert [l['name'] for l in t] == ['텍스트 1', '텍스트 2']
    for k in ('segs', 'font', 'ox', 'oy', 'size_pt', 'w_pt', 'cmyk', 'text'):
        assert k in t[0]
    assert t[0]['text'] == '디스 명함' and t[0]['cmyk'] == [0.0, 0.0, 0.0, 1.0]


def test_area_page_when_no_background(tmp_path):
    """C2: 바탕 사각형이 없는 흰 바탕 디자인은 아트보드(페이지) 전체가 작업 영역(그림 외곽으로 잘라 먹지 않음)."""
    _, info = conv(tmp_path, 'nobg', w_mm=90, h_mm=50, bg=False)
    assert info['area_src'] == 'page' and info['area_mm'] == [90.0, 50.0]


def test_area_page_even_if_first_rect_is_small(tmp_path):
    """C2: 첫 사각형이 작은 장식이어도 작업 영역은 아트보드다."""
    _, info = conv(tmp_path, 'spot', w_mm=90, h_mm=50, bg=False, spot=True)   # 첫 사각형 = 작은 별색 사각형
    assert info['area_mm'] == [90.0, 50.0]


def test_area_rect_on_big_artboard(tmp_path):
    """A4 같은 큰 아트보드 가운데의 180×30mm 디자인은 그 바탕 사각형이 작업 영역(기존 샘플과 같은 동작)."""
    _, info = conv(tmp_path, 'board', w_mm=180, h_mm=30, board_mm=(297, 420))
    assert info['area_src'] == 'rect' and info['area_mm'] == [180.0, 30.0]


def test_bleed_art_measured(tmp_path):
    _, info = conv(tmp_path, 'bleed', bleed_art_mm=3)
    assert info['area_mm'] == [90.0, 50.0]
    assert all(abs(v - 3.0) < 0.05 for v in info['outside_mm'])
    _, info = conv(tmp_path, 'nobleed')
    assert info['outside_mm'] == [0.0, 0.0, 0.0, 0.0]


def test_no_sample_specific_names(tmp_path):
    """C1: 위치(27%/78%)·색으로 정한 '좌측 객체/중앙 리본/우측 커피콩' 같은 이름을 쓰지 않는다."""
    data, _ = conv(tmp_path, 'n', alpha=True, raster=True)
    names = [l['name'] for l in data['layers']]
    assert not any(n in names for n in ('좌측 객체', '중앙 리본', '우측 커피콩 (앞)', '우측 장식 (뒤)'))
    assert names[0] == '배경'
    assert any(n.startswith('도형 ') for n in names)


def test_real_alpha_read(tmp_path):
    """C1: 투명도는 특정 색 값이 아니라 원본 ExtGState(/ca)에서 읽는다."""
    data, info = conv(tmp_path, 'a', alpha=True)
    ops = [p['op'] for l in data['layers'] if l['kind'] == 'group' for p in l['paths']]
    assert info['alpha_probe'] is True and 0.5 in ops and 1.0 in ops and info['transparency'] is True
    data, info = conv(tmp_path, 'b')
    assert {p['op'] for l in data['layers'] if l['kind'] == 'group' for p in l['paths']} == {1.0}
    assert info['transparency'] is False


def test_facts(tmp_path):
    _, i = conv(tmp_path, 'o', outlined=True)
    assert i['chars'] == 0 and i['texts'] == 0 and i['paths'] > 0
    _, i = conv(tmp_path, 'r', raster=True)
    assert i['rasters'] == 1 and i['raster_ppi_min'] is not None and i['raster_ppi_min'] < 250
    _, i = conv(tmp_path, 's', spot=True)
    assert i['spots'] == ['DS_Orange']
    _, i = conv(tmp_path, 'p')
    assert i['spots'] == [] and i['rasters'] == 0 and i['chars'] > 0 and i['rgb'] is False and i['pdf_version']
