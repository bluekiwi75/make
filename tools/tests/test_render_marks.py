"""A08: 재단선 포함본(D04) — 사방 5mm 여백, 재단선 8개(0.25pt, K100, 도련 바깥에서 시작), 발급번호·재단 크기 6pt"""
import os, re, subprocess

import numpy as np
import pytest

import ds_config
import render_job
from conftest import ai_job, needs_poppler, needs_render, pdf_fonts_of, pdf_page, raster_cmyk, run_render

DPI = 360            # 여백 14.2pt(0.1pt 격자에 맞춘 5mm) = 71화소로 딱 떨어진다
S = 71
MM = 72.0 / 25.4
ISSUE = 'DS-20261203-ABCDEF012345'


@needs_render
def test_marks_page_boxes_and_untouched_trim_bleed(fx, tmp_path):
    (tmp_path / 'm').mkdir(); (tmp_path / 'n').mkdir()
    rm = run_render(ai_job(fx, job_id=ISSUE, print={'bleed_mm': 3, 'marks': True}), tmp_path / 'm')
    rn = run_render(ai_job(fx, job_id=ISSUE, print={'bleed_mm': 3, 'marks': False}), tmp_path / 'n')
    assert rm[0] == 0 and rn[0] == 0, rm[1] + rn[1]
    meta = rm[2]
    assert meta['marks'] is True and meta['page_mm'] == pytest.approx([196.0, 46.0], abs=0.1)   # 여백은 0.1pt 격자에 맞춤
    pm, pn = os.path.join(rm[3], 'print.pdf'), os.path.join(rn[3], 'print.pdf')
    p = pdf_page(pm)
    assert abs(float(p.mediabox.width) - 196 * MM) < 0.6 and abs(float(p.mediabox.height) - 46 * MM) < 0.6
    t, b = [float(v) for v in p.trimbox], [float(v) for v in p.bleedbox]
    assert abs(t[0] - 8 * MM) < 0.3 and abs(t[1] - 8 * MM) < 0.3 and abs(t[2] - t[0] - 180 * MM) < 0.6
    assert abs(b[0] - 5 * MM) < 0.3 and abs(b[2] - b[0] - 186 * MM) < 0.6
    assert pdf_fonts_of(pm) == []                                    # 발급번호 글자도 윤곽선
    a, n = raster_cmyk(pm, tmp_path, DPI, 'm'), raster_cmyk(pn, tmp_path, DPI, 'n')
    inner = a[S:-S, S:-S]                                            # 재단 + 도련 영역
    assert inner.shape == n.shape
    diff = np.abs(inner - n).max(axis=2)
    print('재단·도련 영역 차이 화소 %d개, 최대 %d' % ((diff > 0).sum(), diff.max()))
    assert (diff > 2).sum() == 0                                     # 새로 그린 것이 없다(화소 단위 같음)
    # 네 귀퉁이 여백에 재단선(K)이 있다: 귀퉁이마다 가로·세로 선
    k = a[..., 3] > 128
    t = S + round(3 * DPI / 25.4)                                    # 재단선 위치(여백 + 도련) 화소
    H, W = k.shape
    for ys, xs in ((slice(t - 3, t + 3), slice(0, S)), (slice(H - t - 3, H - t + 3), slice(0, S)),        # 왼쪽 여백의 가로선 2개
                   (slice(t - 3, t + 3), slice(W - S, W)), (slice(H - t - 3, H - t + 3), slice(W - S, W)),  # 오른쪽
                   (slice(0, S), slice(t - 3, t + 3)), (slice(0, S), slice(W - t - 3, W - t + 3)),        # 위 여백의 세로선 2개
                   (slice(H - S, H), slice(t - 3, t + 3)), (slice(H - S, H), slice(W - t - 3, W - t + 3))):  # 아래
        blk = k[ys, xs]
        assert blk.sum() >= 20, (ys, xs)                              # 재단선 8개
    # 재단선은 도련 바깥에서 시작: 도련 띠 바로 바깥 1mm 간격 안에는 K가 없다
    g = round(1 * DPI / 25.4)
    assert not k[t - 3:t + 3, S - g + 2:S].any()
    assert (a[..., :3][np.broadcast_to(k[..., None], a[..., :3].shape)] == 0).all()   # 여백의 검정은 K100만(CMY 0)
    # 아래 여백 가운데 쪽에 발급번호 글자
    assert k[-S:, 140:1100].sum() > 200


@needs_poppler
def test_marks_overlay_spec(tmp_path):
    """재단선 굵기 0.25pt, 색 K100, 글자 6pt, 재단선은 도련 바깥(도련+간격)에서 시작"""
    cfg = ds_config.load({})
    bleed, slug = 3 * MM, 5 * MM
    T = (slug + bleed, slug + bleed, slug + bleed + 100 * MM, slug + bleed + 50 * MM)
    p = render_job.marks_overlay(str(tmp_path), (T[2] + slug + bleed, T[3] + slug + bleed), T, bleed, slug, ISSUE + '   재단 100.0 x 50.0 mm', cfg)
    from pypdf import PdfReader
    c = PdfReader(p).pages[0].get_contents().get_data().decode('latin1')
    assert re.search(r'(^|\s)\.25 w', c) and '0 0 0 1 K' in c and '0 0 0 1 k' in c
    assert re.search(r'/F[\w+]+ 6 Tf', c)
    xs = [float(m.group(1)) for m in re.finditer(r'([\d.]+) [\d.]+ m', c)]
    gap = cfg['marks_gap_mm'] * MM
    # 왼쪽 재단선(가로)의 시작점 x = 재단선 - 도련 - 간격 이하
    assert min(abs(x - (T[0] - bleed - gap)) for x in xs) < 0.01
    txt = subprocess.run(['pdftotext', p, '-'], stdout=subprocess.PIPE).stdout.decode('utf8')
    assert ISSUE in txt and '재단 100.0 x 50.0 mm' in txt


@needs_render
def test_marks_with_zero_bleed_warns(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx, print={'bleed_mm': 0, 'marks': True}), tmp_path)
    assert rc == 0, out
    assert meta['page_mm'] == pytest.approx([190.0, 40.0], abs=0.1) and meta['bleed_mm'] == 0
    assert any('도련 0mm로 재단선' in w for w in meta['warnings'])
