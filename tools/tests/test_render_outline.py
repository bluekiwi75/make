"""A04: 글자 윤곽선화(D06) — 결과 PDF 글꼴 0개, 화면 차이 0.5% 이하, Type 3 포함, 설정으로 끄기"""
import os, subprocess

import numpy as np
import pytest

import make_fixtures
import render_job
from conftest import ai_job, needs_gs, needs_poppler, needs_render, psd_job, require_chromium, run_render


def raster150(pdf, tif):
    subprocess.run(['gs', '-q', '-dBATCH', '-dNOPAUSE', '-sDEVICE=tiff32nc', '-r150', '-sOutputFile=' + tif, pdf], check=True)
    from PIL import Image
    return np.asarray(Image.open(tif)).astype(int)


def diff_ratio(a, b, tol=32):
    """다른 화소 비율. 글꼴 래스터와 경로 채우기의 가장자리 반올림 차이(1화소)는 같다고 본다:
    한 화소가 상대 그림의 3x3 이웃 중 하나와 CMYK 각 채널 차이 tol(0~255) 이하로 맞으면 같은 화소."""
    assert a.shape == b.shape
    H, W, _ = a.shape
    pa = np.pad(a, ((1, 1), (1, 1), (0, 0)), mode='edge'); pb = np.pad(b, ((1, 1), (1, 1), (0, 0)), mode='edge')
    ok_a = np.zeros((H, W), bool); ok_b = np.zeros((H, W), bool)
    for dy in range(3):
        for dx in range(3):
            ok_a |= np.abs(a - pb[dy:dy + H, dx:dx + W]).max(axis=2) <= tol
            ok_b |= np.abs(b - pa[dy:dy + H, dx:dx + W]).max(axis=2) <= tol
    return float((~(ok_a & ok_b)).mean())


def pf_item(meta, name):
    return [p for p in meta['preflight'] if p['item'] == name]


@needs_render
def test_ai_result_has_no_fonts(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path)
    assert rc == 0, out
    assert render_job.pdf_fonts(os.path.join(folder, 'print.pdf')) == []
    it = pf_item(meta, '글꼴 없음(윤곽선)')
    assert it and it[0]['result'] == 'ok'
    assert not pf_item(meta, '글꼴 임베드')
    assert meta['profile']['outline_text'] is True


@needs_render
def test_psd_result_has_no_fonts(fx, tmp_path):
    require_chromium()
    rc, out, meta, folder = run_render(psd_job(fx), tmp_path)
    assert rc == 0, out
    assert render_job.pdf_fonts(os.path.join(folder, 'print.pdf')) == []
    assert pf_item(meta, '글꼴 없음(윤곽선)')[0]['result'] == 'ok'


@needs_gs
@needs_poppler
def test_type3_input_outlined(fx, tmp_path):
    assert any('Type 3' in l for l in render_job.pdf_fonts(fx['type3']))      # 입력에는 Type 3가 있다
    out = str(tmp_path / 't3.pdf')
    render_job.to_cmyk(fx['type3'], out, outline=True)
    assert render_job.pdf_fonts(out) == []
    a = raster150(fx['type3'], str(tmp_path / 'a.tif'))
    b = raster150(out, str(tmp_path / 'b.tif'))
    assert diff_ratio(a, b) <= 0.005


@needs_gs
@needs_poppler
def test_preflight_fails_if_any_font(fx, tmp_path):
    """윤곽선화가 켜져 있는데 글꼴이 1개라도 있으면 fail"""
    pdf = str(tmp_path / 'with_font.pdf')
    render_job.to_cmyk(fx['ai'], pdf, outline=False)
    render_job.finalize_pdf(pdf, make_fixtures.AI_TRIM_MM, 0, 'DS-20261203-000000000000', __import__('datetime').datetime.now())
    pr = {'max_tac': 300, 'min_ppi': 250, 'outline_text': True}
    res = {k: (s, m) for k, s, m in render_job.preflight(pdf, make_fixtures.AI_TRIM_MM, 0, pr)}
    assert res['글꼴 없음(윤곽선)'][0] == 'fail'
    pr['outline_text'] = False
    res = {k: (s, m) for k, s, m in render_job.preflight(pdf, make_fixtures.AI_TRIM_MM, 0, pr)}
    assert '글꼴 없음(윤곽선)' not in res and res['글꼴 임베드'][0] == 'ok'


def _compare_outline_on_off(job, tmp_path):
    on_dir, off_dir = tmp_path / 'on', tmp_path / 'off'
    on_dir.mkdir(); off_dir.mkdir()
    rc1, out1, m1, f1 = run_render(job, on_dir, env={'DS_OUTLINE_TEXT': '1'})
    rc2, out2, m2, f2 = run_render(job, off_dir, env={'DS_OUTLINE_TEXT': '0'})
    assert rc1 == 0 and rc2 == 0, out1 + out2
    p_on, p_off = os.path.join(f1, 'print.pdf'), os.path.join(f2, 'print.pdf')
    assert render_job.pdf_fonts(p_on) == [] and len(render_job.pdf_fonts(p_off)) >= 1
    # 끄면 기존 "글꼴 임베드" 검사로 돌아간다
    assert pf_item(m2, '글꼴 임베드')[0]['result'] == 'ok' and not pf_item(m2, '글꼴 없음(윤곽선)')
    a = raster150(p_off, str(tmp_path / 'off.tif'))
    b = raster150(p_on, str(tmp_path / 'on.tif'))
    return a, b


@needs_render
def test_ai_outline_looks_same_korean(fx, tmp_path):
    """한글 글자(바꾼 글자 + 원본 글자)가 윤곽선화 뒤에도 사라지거나 깨지지 않는다"""
    a, b = _compare_outline_on_off(ai_job(fx), tmp_path)
    r = diff_ratio(a, b)
    print('AI 윤곽선 전후 다른 화소 비율: %.4f%%' % (r * 100))
    assert r <= 0.005
    # 대조군: 글자를 지운 그림과 비교하면 기준을 크게 넘어야 한다(측정 방법이 글자 손실을 잡아낸다는 확인)
    blank = str(tmp_path / 'blank.ai')
    old = make_fixtures.AI_LINES
    try:
        make_fixtures.AI_LINES = []
        make_fixtures.make_ai(blank)
    finally:
        make_fixtures.AI_LINES = old
    cpdf = str(tmp_path / 'blank_cmyk.pdf')
    render_job.to_cmyk(blank, cpdf, outline=True)
    c = raster150(cpdf, str(tmp_path / 'blank.tif'))
    assert diff_ratio(b, c) > 0.02


@needs_render
def test_psd_outline_looks_same_korean(fx, tmp_path):
    require_chromium()
    a, b = _compare_outline_on_off(psd_job(fx), tmp_path)
    r = diff_ratio(a, b)
    print('PSD 윤곽선 전후 다른 화소 비율: %.4f%%' % (r * 100))
    assert r <= 0.005
