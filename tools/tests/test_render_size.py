"""A10: 크기 선택(배율, D12) — 같은 비율 확대, 벡터 유지, 도련·여백은 실제 mm, PSD 유효 해상도 warn/hold, 범위·페이지 한도"""
import os

import pytest

import ds_config
import ds_spec
from conftest import ai_job, n_images, needs_render, pdf_fonts_of, pdf_page, pf, psd_job, require_chromium, run_render

MM = 72.0 / 25.4
CFG = ds_config.load({})


@needs_render
def test_ai_scaled_to_1800mm_keeps_vectors(fx, tmp_path):
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    r1 = run_render(ai_job(fx), tmp_path / 'a')
    rc, out, meta, folder = run_render(ai_job(fx, size={'w_mm': 1800}), tmp_path / 'b')
    assert r1[0] == 0 and rc == 0, out
    pdf = os.path.join(folder, 'print.pdf')
    t = [float(v) for v in pdf_page(pdf).trimbox]
    assert abs((t[2] - t[0]) / MM - 1800) <= 0.6 and abs((t[3] - t[1]) / MM - 300) <= 0.6
    assert n_images(pdf) == n_images(os.path.join(r1[3], 'print.pdf')) == 0       # 그림 개수 불변(벡터 그대로)
    assert pdf_fonts_of(pdf) == []
    assert meta['size']['w_mm'] == 1800.0 and meta['size']['h_mm'] == 300.0 and meta['size']['scale'] == pytest.approx(10, abs=1e-3)
    assert meta['trim_mm'] == [180.0, 30.0]
    assert pf(meta, '페이지 크기')['result'] == 'ok'


@needs_render
def test_bleed_and_marks_are_real_mm_not_scaled(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx, size={'w_mm': 1800}, print={'bleed_mm': 3, 'marks': True}), tmp_path)
    assert rc == 0, out
    p = pdf_page(os.path.join(folder, 'print.pdf'))
    W, H = float(p.mediabox.width) / MM, float(p.mediabox.height) / MM
    assert abs(W - (1800 + 6 + 10)) <= 0.6 and abs(H - (300 + 6 + 10)) <= 0.6        # 도련 3mm, 여백 5mm (확대 안 됨)
    t, b = [float(v) / MM for v in p.trimbox], [float(v) / MM for v in p.bleedbox]
    assert abs(t[0] - 8) <= 0.1 and abs(b[0] - 5) <= 0.1


@needs_render
@pytest.mark.parametrize('w_mm,expect,item', [
    (101.6, 'ready', 'warn'),     # 200%: 150ppi (기준 250 미만, 절반 125 이상) -> warn
    (127.0, 'hold', 'fail'),      # 250%: 120ppi (절반 미만) -> hold
    (1016.0, 'hold', 'fail'),     # 2000%, 긴 변 1016mm -> 실사 기준 100ppi, 15ppi -> hold
    (50.8, 'ready', 'ok'),        # 원본 크기 300ppi
])
def test_psd_effective_resolution(fx, tmp_path, w_mm, expect, item):
    require_chromium()
    rc, out, meta, folder = run_render(psd_job(fx, size={'w_mm': w_mm}), tmp_path)
    assert meta['status'] == expect, out
    it = pf(meta, '유효 해상도')
    assert it['result'] == item
    ppi = 600 / (w_mm / 25.4)
    assert ('유효 %.0fppi' % ppi) in it['detail']
    if expect == 'hold':
        assert any('유효 해상도' in r and ('%.0fppi' % ppi) in r for r in meta['hold_reasons'])
        assert rc == 2 and os.path.exists(os.path.join(folder, 'print_HOLD.pdf'))
    if w_mm >= 1000:
        assert '기준 100' in it['detail']


@needs_render
@pytest.mark.parametrize('w_mm', [17.0, 3700, 0])
def test_render_rechecks_range(fx, tmp_path, w_mm):
    """작업기가 잘못 넘겨도 렌더가 다시 막는다(10%~2000%)"""
    rc, out, meta, folder = run_render(ai_job(fx, size={'w_mm': w_mm}), tmp_path)
    assert rc == 2 and meta['status'] == 'fail'
    assert not os.path.exists(os.path.join(folder, 'print.pdf'))


@needs_render
def test_page_limit_refused(fx, tmp_path):
    """PDF 한 페이지 한도(page_max_mm)를 넘으면 UserUnit을 쓰지 않고 거부한다(설정으로 한도를 낮춰 시험)"""
    rc, out, meta, folder = run_render(ai_job(fx, size={'w_mm': 1800}), tmp_path, env={'DS_PAGE_MAX_MM': '1000'})
    assert rc == 2 and 'PDF 한 페이지' in meta['error']


def test_size_scale_and_intake_limits():
    assert ds_spec.size_scale(1800, (180, 30), CFG) == pytest.approx(10)
    for w in (17.9, 3600.1):
        with pytest.raises(ds_spec.SpecError):
            ds_spec.size_scale(w, (180, 30), CFG)
    # 접수 단계 페이지 한도 검사(D27): 300x100 상품의 6000mm(2000%)는 PDF 한도 5000mm 초과 -> validate가 바로 거부
    cat = {'B1': {'type': 'ai', 'path': '/a.ai', 'trim_mm': [300.0, 100.0]}}
    with pytest.raises(ds_spec.SpecError, match='PDF 한 페이지'):
        ds_spec.validate({'product_id': 'B1', 'size': {'w_mm': 6000}}, cat, CFG)
    with pytest.raises(ds_spec.SpecError, match='PDF 한 페이지'):                       # 4990 + 6 + 10 > 5000
        ds_spec.validate({'product_id': 'B1', 'size': {'w_mm': 4990}, 'print': {'bleed_mm': 3, 'marks': True}}, cat, CFG)
    norm = ds_spec.validate({'product_id': 'B1', 'size': {'w_mm': 4984}, 'print': {'bleed_mm': 3, 'marks': True}}, cat, CFG)
    assert ds_spec.check_page_limit(norm, cat, CFG) == pytest.approx(4984 / 300)  # 4984 + 6 + 10 = 5000 (D27 구현 지시의 약 4,984mm)
    norm = ds_spec.validate({'product_id': 'B1', 'size': {'w_mm': 4900}}, cat, CFG)
    assert ds_spec.check_page_limit(norm, cat, CFG) == pytest.approx(4900 / 300)
