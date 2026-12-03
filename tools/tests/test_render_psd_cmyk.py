"""A33: CMYK PSD의 CMYK 값 보존 — RGB(Chromium)를 거치지 않고 레이어를 CMYK 그대로 합성한다.
완료 기준: C100 단색 레이어 영역이 결과에서 C 98% 이상, M·Y·K 2% 이하. 글자는 바꾼 글자만 Chromium(벡터)으로 얹고
원래 CMYK 색(저장된 글자 화소의 색)으로 바꾼다. 회원 CMYK 그림도 RGB를 거치지 않는다."""
import os

import numpy as np
import pytest

import make_fixtures
from conftest import needs_render, pf, raster_cmyk, require_chromium, run_render

DPI = 150
PSD_PPI = 300.0


@pytest.fixture(scope='module')
def cmyk_psd(tmp_path_factory):
    p = str(tmp_path_factory.mktemp('cmyk') / 'cmyk.psd')
    return p, make_fixtures.make_cmyk_psd(p)


def region(a, box, inset=6):
    """PSD 화소 상자(left, top, right, bottom) -> 결과 래스터(DPI)의 안쪽 영역"""
    k = DPI / PSD_PPI
    l, t, r, b = (int(round(v * k)) for v in box)
    return a[t + inset:b - inset, l + inset:r - inset].reshape(-1, 4)


def pct(v):
    return v * 100.0 / 255.0


@needs_render
def test_cmyk_psd_c100_kept(cmyk_psd, tmp_path):
    src, _ = cmyk_psd
    rc, out, meta, folder = run_render({'source': {'type': 'psd', 'path': src}, 'print': {'bleed_mm': 0}}, tmp_path)
    assert rc == 0, out
    assert meta['psd_mode'] == 'cmyk' and meta['psd_render'] == 'layers'
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI)
    c = region(a, make_fixtures.CMYK_C100_BOX)
    assert pct(c[:, 0].min()) >= 98 and pct(c[:, 1:].max()) <= 2            # PLAN A33 완료 기준
    # 바꾸지 않은 글자 레이어는 저장된 화소(M100) 그대로
    t = region(a, (50, 240, 250, 280), inset=3)
    assert pct(t[:, 1].min()) >= 98 and pct(t[:, [0, 2, 3]].max()) <= 2
    # 회색 바탕은 잉크 없음(흰 종이)
    assert a[2:6, 2:6].max() == 0
    assert meta['colors']['rgb_images'] == 0                                 # RGB 그림을 거치지 않음
    assert pf(meta, '이미지 색상')['result'] == 'ok'


@needs_render
def test_cmyk_psd_edited_text_keeps_cmyk_color(cmyk_psd, tmp_path):
    require_chromium()
    src, has_text = cmyk_psd
    if not has_text: pytest.skip('글자 레이어를 만들지 못함')
    job = {'source': {'type': 'psd', 'path': src}, 'edits': {'texts': [{'name': 'title', 'text': '봄 세일'}]}, 'print': {'bleed_mm': 0}}
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 0, out
    assert meta['colors'].get('exact', 0) >= 1                                # 임시 RGB -> 원래 CMYK(M100)
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI).reshape(-1, 4)
    ink = a[a[:, 1] > 200]
    assert len(ink) > 100
    assert pct(np.median(ink[:, 1])) >= 98 and pct(np.median(ink[:, [0, 2, 3]], axis=0)).max() <= 2
    # 원래 막대(저장된 글자 화소)는 바꾼 글자에 가려져 더 이상 통째로 칠해지지 않는다
    full = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI, 'full')
    assert (region(full, (50, 240, 250, 280), inset=3)[:, 1] > 200).mean() < 0.9


def _cmyk_jpeg(path, size, ink):
    from PIL import Image
    Image.new('CMYK', size, ink).save(path, quality=100)
    return path


@needs_render
@pytest.mark.parametrize('doc', ['cmyk', 'rgb'])
def test_member_cmyk_jpeg_not_converted_to_rgb(cmyk_psd, fx, tmp_path, doc):
    """회원 CMYK JPEG(C100)를 RGB로 바꾸지 않고 넣는다(전에는 convert('RGBA')로 RGB를 거치고 경고도 없었음)"""
    require_chromium()
    src = cmyk_psd[0] if doc == 'cmyk' else fx['psd']
    jpg = _cmyk_jpeg(str(tmp_path / 'c100.jpg'), (400, 300), (255, 0, 0, 0))
    job = {'source': {'type': 'psd', 'path': src}, 'edits': {'images': [{'name': 'photo', 'file': jpg}]}, 'print': {'bleed_mm': 0}}
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 0, out
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI)
    c = region(a, (360, 120, 560, 270))                                      # photo 칸
    assert pct(c[:, 0].min()) >= 98 and pct(c[:, 1:].max()) <= 2
