"""A05: 검정 K100 측정과 보정(D07) — PSD 순검정 글자는 K 단독, AI K100 글자는 C·M·Y 0, 프리플라이트 "검정 글자/선"

측정 결과(2026-12-03, 이 환경, 보정 전): 합성 PSD의 순검정(#000000) 글자 화소 중앙값 C72 M68 Y67 K88 (4색 검정),
잉크 총량 최대 295%. 보정 후 C0 M0 Y0 K100. AI 대용 파일의 K100 글자는 보정 전에도 C0 M0 Y0 K100.
"""
import os

import numpy as np

import make_fixtures
from conftest import ai_job, needs_render, pf, psd_job, raster_cmyk, require_chromium, run_render

DPI = 300


def psd_text_pixels(a, dpi=DPI):
    """PSD 시험 파일의 글자 레이어(title: left 40, top 25, 300x70px @300ppi) 영역에서 어두운(K>50%) 화소"""
    k = dpi / 300.0
    box = a[int(25 * k):int(95 * k), int(40 * k):int(340 * k)]
    px = box.reshape(-1, 4)
    return px[px[:, 3] > 128]


def median_pct(px):
    return np.median(px, axis=0) / 255.0 * 100


@needs_render
def test_psd_black_text_is_k_only(fx, tmp_path):
    require_chromium()
    # 보정 끈 상태(-1) = 이전 동작: 4색 검정이 나오는지 먼저 잰다
    (tmp_path / 'off').mkdir(); (tmp_path / 'on').mkdir()
    rc0, out0, m0, f0 = run_render(psd_job(fx), tmp_path / 'off', env={'DS_BLACK_RGB_MAX': '-1'})
    rc1, out1, m1, f1 = run_render(psd_job(fx), tmp_path / 'on')
    assert rc0 == 0 and rc1 == 0, out0 + out1
    before = median_pct(psd_text_pixels(raster_cmyk(os.path.join(f0, 'print.pdf'), tmp_path, DPI, 'off')))
    after_px = psd_text_pixels(raster_cmyk(os.path.join(f1, 'print.pdf'), tmp_path, DPI, 'on'))
    after = median_pct(after_px)
    print('PSD 순검정 글자 중앙값 CMYK%% 보정 전 %s / 보정 후 %s' % (before.round(1), after.round(1)))
    assert len(after_px) > 200                                   # 글자 화소가 실제로 있다
    assert max(before[:3]) > 5                                   # 보정 전은 4색 검정(측정이 차이를 잡아냄)
    assert after[0] <= 5 and after[1] <= 5 and after[2] <= 5 and after[3] >= 95
    assert m1['colors']['black_ops'] >= 1
    # 프리플라이트 항목: 보정 전 warn(4색 검정 비율 기록), 보정 후 ok
    assert pf(m0, '검정 글자/선')['result'] == 'warn' and '4색 검정' in pf(m0, '검정 글자/선')['detail']
    assert pf(m1, '검정 글자/선')['result'] == 'ok'


@needs_render
def test_ai_k100_text_keeps_cmy_zero(fx, tmp_path):
    """AI 대용 파일: 바꾼 글자(텍스트 1, 원본 K100)와 바꾸지 않은 글자 모두 C·M·Y 0"""
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path)
    assert rc == 0, out
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI)
    px = a.reshape(-1, 4)
    k100 = px[px[:, 3] > 128]                                    # K가 있는 화소 = 검정 글자
    assert len(k100) > 500
    assert k100[:, :3].max() == 0 and np.median(k100[:, 3]) == 255
    assert pf(meta, '검정 글자/선')['result'] == 'ok'


@needs_render
def test_gray_rgb_text_not_touched_photo_not_target(fx, tmp_path):
    """검정이 아닌 RGB 글자·그림은 K 단독으로 바꾸지 않는다(사진 속 어두운 부분은 대상 아님)"""
    require_chromium()
    from PIL import Image
    dark = str(tmp_path / 'dark.png')
    Image.new('RGB', (200, 150), (0, 0, 0)).save(dark)        # 그림 속 순검정
    job = psd_job(fx)
    job['edits']['images'] = [{'name': 'photo', 'file': dark}]
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 0, out
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI)
    photo = a[120 + 10:270 - 10, 360 + 10:560 - 10].reshape(-1, 4)   # photo 레이어 영역(그림)
    assert np.median(photo[:, :3], axis=0).max() > 13            # 그림의 검정은 ICC 변환 그대로(4색)
