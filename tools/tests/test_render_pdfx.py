"""A06: ICC 적용, 출력 의도, PDF/X-1a 조건(D01, D02) — 시험은 Ghostscript 기본 CMYK 프로파일로(ICC는 저장소에 넣지 않음)

확인한 사실(2026-12-03, Ghostscript 10.02.1):
- pdfwrite의 -sOutputICCProfile, -sDefaultCMYKProfile은 RGB->CMYK 결과를 바꾸지 않았다(시안을 0으로 만든 프로파일로도 같은 값).
  그래서 RGB->CMYK는 render_job.ColorPrep가 Pillow(LittleCMS)로 설정 ICC를 써서 Ghostscript 전에 한다.
- -dPDFX는 GTS_PDFXVersion을 "PDF/X-3:2002"로만 넣는다(PDFX_def.ps). X-1a 선언은 넣지 않고 조건만 맞춘다.
"""
import os, subprocess, sys

import numpy as np
import pytest

import make_fixtures
import render_job
from conftest import GS_CMYK_ICC, ai_job, have, needs_gs, needs_poppler, needs_render, pf, pdf_page, psd_job, raster_cmyk, require_chromium, run_render

needs_icc = pytest.mark.skipif(not os.path.exists(GS_CMYK_ICC), reason='Ghostscript 기본 CMYK ICC 없음')


def icc_name(path):
    from PIL import ImageCms
    return ImageCms.getProfileDescription(ImageCms.getOpenProfile(path)).strip()


def output_intents(pdf):
    from pypdf import PdfReader
    r = PdfReader(pdf)
    return [o.get_object() for o in r.trailer['/Root'].get('/OutputIntents') or []]


def no_cyan_icc(dst):
    """기본 CMYK 프로파일의 B2A0(lut8) 출력 곡선 중 시안을 0으로 만든 시험용 프로파일(ICC가 실제로 쓰이는지 확인용)"""
    import struct
    d = bytearray(open(GS_CMYK_ICC, 'rb').read())
    n = struct.unpack('>I', d[128:132])[0]
    for i in range(n):
        sig, off, size = struct.unpack('>4sII', d[132 + 12 * i:144 + 12 * i])
        if sig in (b'B2A0', b'B2A1', b'B2A2'):
            assert d[off:off + 4] == b'mft1'
            end = off + size
            d[end - 4 * 256:end - 3 * 256] = bytes(256)
    open(dst, 'wb').write(d)
    return dst


@needs_render
@needs_icc
def test_output_intent_matches_config(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_ICC': GS_CMYK_ICC, 'DS_ICC_NAME': None})
    assert rc == 0, out
    pdf = os.path.join(folder, 'print.pdf')
    ois = output_intents(pdf)
    assert len(ois) == 1 and ois[0]['/S'] == '/GTS_PDFX'
    assert ois[0]['/OutputConditionIdentifier'] == icc_name(GS_CMYK_ICC) == meta['output_intent']
    assert ois[0]['/DestOutputProfile'].get_object().get_data() == open(GS_CMYK_ICC, 'rb').read()
    assert pf(meta, '출력 의도')['result'] == 'ok'
    assert meta['pdfx'] == 'x1a-조건충족(선언 없음)'
    from pypdf import PdfReader
    info = PdfReader(pdf).metadata
    assert '/GTS_PDFXVersion' not in info and info['/Trapped'] == '/False'
    # 설정한 이름이 있으면 그 이름
    (tmp_path / 'n').mkdir()
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path / 'n', env={'DS_ICC': GS_CMYK_ICC, 'DS_ICC_NAME': 'Japan Color 2001 Coated'})
    assert output_intents(os.path.join(folder, 'print.pdf'))[0]['/OutputConditionIdentifier'] == 'Japan Color 2001 Coated'


@needs_render
@pytest.mark.parametrize('env,msg', [
    ({'DS_ICC': None, 'DS_ALLOW_NO_ICC': None}, 'DS_ICC'),
    ({'DS_ICC': '/nonexistent/x.icc', 'DS_ALLOW_NO_ICC': None}, 'ICC 파일이 없습니다'),
    ({'DS_ICC': '/nonexistent/x.icc', 'DS_ALLOW_NO_ICC': '1'}, 'ICC 파일이 없습니다'),   # 경로가 틀리면 허용 설정과 무관
    ({'DS_ICC': '/usr/share/color/icc/ghostscript/srgb.icc', 'DS_ALLOW_NO_ICC': None}, 'CMYK 프로파일이 아닙니다'),
])
def test_missing_icc_fails_clearly(fx, tmp_path, env, msg):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env=env)
    assert rc == 2 and meta['status'] == 'fail' and msg in meta['error'], out
    assert not os.path.exists(os.path.join(folder, 'print.pdf'))


@needs_render
def test_allow_no_icc_for_tests(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_ICC': None, 'DS_ALLOW_NO_ICC': '1'})
    assert rc == 0, out
    assert output_intents(os.path.join(folder, 'print.pdf')) == []
    assert pf(meta, '출력 의도')['result'] == 'warn'


@needs_render
@needs_icc
def test_cmyk_vector_values_unchanged(fx, tmp_path):
    """AI 대용 파일의 C60 M40 Y0 K0 배경, M100 Y100 글자는 변환 전후 값이 같다(오차 1% 이내)"""
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path)
    assert rc == 0, out
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, 100)
    bg = np.median(a[5:15, -60:-10].reshape(-1, 4), axis=0) / 255.0
    assert np.abs(bg - np.array(make_fixtures.AI_BG_CMYK)).max() <= 0.01, bg
    red = a.reshape(-1, 4)
    red = red[(red[:, 1] > 200) & (red[:, 2] > 200)]           # TEA HOUSE(M100 Y100)
    assert len(red) > 50 and np.abs(np.median(red, axis=0) / 255.0 - np.array([0, 1, 1, 0])).max() <= 0.01


@needs_render
@needs_icc
def test_rgb_conversion_uses_configured_icc(fx, tmp_path):
    """시안을 0으로 만든 프로파일을 설정하면 PSD(RGB) 결과의 시안이 0이 된다 = 설정 ICC가 실제로 변환에 쓰인다"""
    require_chromium()
    bad = no_cyan_icc(str(tmp_path / 'nocyan.icc'))
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    rc1, o1, m1, f1 = run_render(psd_job(fx), tmp_path / 'a')
    rc2, o2, m2, f2 = run_render(psd_job(fx), tmp_path / 'b', env={'DS_ICC': bad})
    assert rc1 == 0 and rc2 == 0, o1 + o2
    a = raster_cmyk(os.path.join(f1, 'print.pdf'), tmp_path, 100, 'a')
    b = raster_cmyk(os.path.join(f2, 'print.pdf'), tmp_path, 100, 'b')
    assert a[2:8, 2:8, 0].mean() > 5                           # 배경(240,200,120)은 기본 프로파일에서 시안이 조금 있음
    assert b[..., 0].max() == 0                                 # 시안 0 프로파일: 그림·벡터 모두 시안 없음
    # A34(2026-12 wave4): PSD 그림 레이어는 render_psd가 직접 합성하며 같은 설정 ICC로 CMYK를 만들어 넣으므로
    # ColorPrep가 바꿀 RGB 그림이 남지 않는다(전에는 Chromium이 넣은 RGB 그림을 ColorPrep가 바꿈: rgb_images >= 2).
    assert m2['colors']['rgb_images'] == 0 and m2['colors']['rgb_left'] == 0


@needs_render
@needs_icc
def test_x1a_items_and_flatten(fx, tmp_path):
    """투명도가 있는 원본: x1a면 평탄화되어 투명도 없음 ok, PDF 1.3. x4면 투명도를 남기고 검사도 x1a 항목을 쓰지 않는다."""
    src = make_fixtures.make_ai(str(tmp_path / 'trans.ai'), transparent=True)
    job = ai_job(fx, source={'type': 'ai', 'path': src})
    (tmp_path / 'x1a').mkdir(); (tmp_path / 'x4').mkdir()
    rc, out, meta, folder = run_render(job, tmp_path / 'x1a')
    assert rc == 0, out
    for item in ('투명도 없음', 'RGB·Lab·ICC 기반 색 없음', 'PDF 버전', '출력 의도', '벡터 색상'):
        assert pf(meta, item)['result'] == 'ok', (item, meta['preflight'])
    assert pf(meta, 'PDF 버전')['detail'].startswith('1.3')
    assert meta['flattened_ppi'] and any('평탄화' in w for w in meta['warnings'])
    assert open(os.path.join(folder, 'print.pdf'), 'rb').read(8) == b'%PDF-1.3'
    rc, out, meta, folder = run_render(job, tmp_path / 'x4', env={'DS_PDFX': 'x4', 'DS_PDF_COMPAT': '1.6'})
    assert rc == 0, out
    assert pf(meta, '투명도 없음') is None and '불투명도' in pf(meta, '투명도')['detail']
    # wave5(A37): x4도 조건 자체 검사를 하고 이름을 남긴다(전에는 None)
    assert meta['flattened_ppi'] is None and meta['pdfx'] == 'x4-조건충족(선언 없음)'


@needs_gs
@needs_poppler
def test_preflight_catches_transparency_and_rgb_in_forms(fx, tmp_path):
    """검사기 자체: 투명도·안쪽 묶음(Form XObject) 속 RGB를 잡는다(R9). 1.6으로 변환해 평탄화되지 않게 둔다."""
    pdf = str(tmp_path / 't.pdf')
    src = make_fixtures.make_ai(str(tmp_path / 'trans.ai'), transparent=True)
    render_job.to_cmyk(src, pdf, compat='1.6')
    render_job.finalize_pdf(pdf, make_fixtures.AI_TRIM_MM, 0, 'DS-20261203-000000000000', __import__('datetime').datetime.now())
    pr = {'max_tac': 300, 'min_ppi': 250, 'outline_text': True}
    res = {k: (s, m) for k, s, m in render_job.preflight(pdf, make_fixtures.AI_TRIM_MM, 0, pr, {'pdfx': 'x1a', 'intent_name': 'X'})}
    assert res['투명도 없음'][0] == 'fail'
    assert res['PDF 버전'][0] == 'fail'                       # 1.6
    assert res['출력 의도'][0] == 'fail'                       # 없음
    # Form 안의 RGB (Ghostscript를 거치지 않은 원본 그대로 검사)
    rf = fx['rgb_form']
    f = render_job.pdf_facts(rf)
    assert f['rgb_ops'] == 1 and f['rgb_ops_in_forms'] == 1 and f['forms'] == 1
    res = {k: (s, m) for k, s, m in render_job.preflight(rf, (60.0, 30.0), 0, pr, {'pdfx': 'x1a'})}
    assert res['벡터 색상'][0] == 'fail' and '안쪽 묶음 1개' in res['벡터 색상'][1]
    assert res['RGB·Lab·ICC 기반 색 없음'][0] == 'fail'


@needs_render
@needs_icc
def test_rgb_text_color_converted_by_icc(fx, tmp_path):
    """RGB 글자 색(AI 안의 rg)도 ICC로 CMYK가 되고 결과에 RGB가 남지 않는다"""
    lines = [('차 한잔의 여유', 28.0, 30.0, 40.0, (0.2, 0.4, 0.8)), ('TEA HOUSE', 14.0, 30.0, 14.0, (0, 1, 1, 0))]
    src = make_fixtures.make_ai(str(tmp_path / 'rgb.ai'), lines=lines)
    # wave4: D31 1차 기본은 RGB 글자 편집 제외(hold). 변환을 켜면 바꾼 글자도 원래 RGB 색을 ICC로 바꿔 그린다(전에는 K100).
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': src}), tmp_path, env={'DS_AI_RGB_TEXT': 'convert'})
    assert rc == 0, out
    assert meta['colors']['rgb_vector'] >= 1
    assert pf(meta, '벡터 색상')['result'] == 'ok' and pf(meta, 'RGB·Lab·ICC 기반 색 없음')['result'] == 'ok'
