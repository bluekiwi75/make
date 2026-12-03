"""A07: 도련 채우기(D03) — 거울 확장(네 귀퉁이 포함) 또는 원본의 바깥 그림, 흰 띠 없음, 재단 영역 벡터 유지"""
import os

import numpy as np
import pytest

import make_fixtures
from conftest import ai_job, n_images, needs_render, pdf_fonts_of, pdf_page, psd_job, raster_cmyk, require_chromium, run_render

DPI = 254            # 1mm = 10화소: 도련 3mm = 30화소로 딱 떨어진다
B = 30
MM = 72.0 / 25.4


def mirror_diff(a):
    """도련 띠(바깥 B화소)와 재단선 바로 안쪽 B화소를 뒤집은 것의 평균 차이(0~1). 네 변 + 네 귀퉁이."""
    H, W, _ = a.shape
    pairs = [
        (a[B:H - B, :B], a[B:H - B, B:2 * B][:, ::-1]),                       # 왼쪽
        (a[B:H - B, W - B:], a[B:H - B, W - 2 * B:W - B][:, ::-1]),           # 오른쪽
        (a[:B, B:W - B], a[B:2 * B, B:W - B][::-1]),                          # 위
        (a[H - B:, B:W - B], a[H - 2 * B:H - B, B:W - B][::-1]),              # 아래
        (a[:B, :B], a[B:2 * B, B:2 * B][::-1, ::-1]),                         # 귀퉁이 4개
        (a[:B, W - B:], a[B:2 * B, W - 2 * B:W - B][::-1, ::-1]),
        (a[H - B:, :B], a[H - 2 * B:H - B, B:2 * B][::-1, ::-1]),
        (a[H - B:, W - B:], a[H - 2 * B:H - B, W - 2 * B:W - B][::-1, ::-1]),
    ]
    return [float(np.abs(x - y).mean()) / 255.0 for x, y in pairs]


def band_white_ratio(a):
    m = np.ones(a.shape[:2], bool); m[B:-B, B:-B] = False
    return float((a[m].max(axis=1) == 0).mean())


def check_mirror(pdf, tmp_path):
    a = raster_cmyk(pdf, tmp_path, DPI)
    d = mirror_diff(a)
    w = band_white_ratio(a)
    print('도련 거울 차이(변·귀퉁이) %s, 순백 %.3f%%' % (['%.4f' % v for v in d], w * 100))
    assert max(d) <= 0.02 and w <= 0.01


@needs_render
def test_ai_mirror_bleed(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx, print={'bleed_mm': 3}), tmp_path)
    assert rc == 0, out
    pdf = os.path.join(folder, 'print.pdf')
    assert meta['bleed_fill'] == 'mirror'
    assert not any('흰색' in w for w in meta['warnings'])                # 옛 경고 문구 없음
    check_mirror(pdf, tmp_path)
    p = pdf_page(pdf)
    assert abs(float(p.mediabox.width) - 186 * MM) < 0.6 and abs(float(p.mediabox.height) - 36 * MM) < 0.6
    t = [float(v) for v in p.trimbox]
    assert abs(t[0] - 3 * MM) < 0.3 and abs(t[2] - t[0] - 180 * MM) < 0.6 and abs(t[3] - t[1] - 30 * MM) < 0.6


@needs_render
def test_ai_bleed_keeps_vectors(fx, tmp_path):
    """재단선 안쪽 벡터·글자가 래스터로 바뀌지 않는다: 그림 개수가 도련 0일 때와 같고(0), 글꼴 0"""
    (tmp_path / 'b0').mkdir(); (tmp_path / 'b3').mkdir()
    r0 = run_render(ai_job(fx), tmp_path / 'b0')
    r3 = run_render(ai_job(fx, print={'bleed_mm': 3}), tmp_path / 'b3')
    assert r0[0] == 0 and r3[0] == 0
    p0, p3 = os.path.join(r0[3], 'print.pdf'), os.path.join(r3[3], 'print.pdf')
    assert n_images(p0) == n_images(p3) == 0
    assert pdf_fonts_of(p3) == []
    # 재단 영역 안 그림은 도련 0일 때와 같다
    a0 = raster_cmyk(p0, tmp_path, DPI, 'b0')
    a3 = raster_cmyk(p3, tmp_path, DPI, 'b3')
    inner = a3[B:-B, B:-B]
    assert inner.shape == a0.shape and float(np.abs(inner - a0).mean()) / 255 < 0.002


@needs_render
def test_ai_source_bleed_uses_outside_art(fx, tmp_path):
    """아트보드 밖에 그림이 있는 AI: 뒤집지 않고 원본의 바깥 그림을 쓴다"""
    src = make_fixtures.make_ai(str(tmp_path / 'margin.ai'), margin_mm=5)
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': src}, print={'bleed_mm': 3}), tmp_path)
    assert rc == 0, out
    assert meta['bleed_fill'] == 'source'
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI)
    m = np.ones(a.shape[:2], bool); m[B:-B, B:-B] = False
    band = a[m] / 255.0
    assert np.abs(np.median(band, axis=0) - np.array(make_fixtures.AI_BG_CMYK)).max() < 0.01   # 바깥 배경색 그대로
    assert band_white_ratio(a) <= 0.01


@needs_render
def test_psd_mirror_bleed(fx, tmp_path):
    require_chromium()
    rc, out, meta, folder = run_render(psd_job(fx, print={'bleed_mm': 3}), tmp_path)
    assert rc == 0, out
    assert meta['bleed_fill'] == 'mirror'
    pdf = os.path.join(folder, 'print.pdf')
    check_mirror(pdf, tmp_path)
    p = pdf_page(pdf)
    assert abs(float(p.mediabox.width) / MM - (50.8 + 6)) < 0.6 and abs(float(p.mediabox.height) / MM - (25.4 + 6)) < 0.6


@needs_render
def test_bleed_zero_has_no_fill(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path)
    assert rc == 0 and meta['bleed_fill'] == 'none'
