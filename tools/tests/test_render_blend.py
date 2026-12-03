"""wave10: 투명도를 유지한 결과(x4)의 혼합 색공간 — 평탄화본(x1a)과 같은 색으로 보이는지.

원인(wave10-R): 합성 AI의 불투명도 50% 검정(K100) 사각형이 배경(C60 M40)과 겹친 곳은 CMYK에서 혼합하면
C30 M20 Y0 K50이다. Ghostscript는 x1a 평탄화와 CMYK 장치 렌더에서 모두 이 값을 낸다. 그런데 pdfwrite가 투명 그룹의
혼합 색공간(/CS)을 지우고 페이지 그룹을 쓰지 않아, RGB 장치(화면) 렌더러가 x4 결과의 겹침을 RGB에서 계산해 더 어둡게
그렸다(100dpi 다른 화소 약 20%). 수정: 투명도를 유지한 결과의 페이지 그룹에 /CS /DeviceCMYK를 적는다(render_job.set_page_blend_cmyk).
CMYK 잉크 값(판)은 수정 전후 모두 x1a와 같다. poppler·pdfium은 페이지 그룹의 /CS를 따르지 않아 여전히 RGB에서 혼합한다(고칠 수 없음).
"""
import os
import subprocess

import pytest

import compare_pdfx
import make_fixtures
import render_job
from conftest import needs_render, run_render

TOL, MAX_PCT = 24, 1.0


def _job(src):
    return {'source': {'type': 'ai', 'path': src}, 'edits': {'texts': [], 'images': []}, 'print': {'bleed_mm': 0}}


@pytest.fixture(scope='module')
def outs(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('blend')
    src = make_fixtures.make_ai(str(tmp / 'trans.ai'), transparent=True)
    res = {'src': src, 'tmp': tmp}
    for mode in ('x1a', 'x4'):
        os.makedirs(tmp / mode)
        rc, out, meta, folder = run_render(_job(src), tmp / mode, env={'DS_PDFX': mode})
        assert rc == 0 and meta['status'] == 'ready', out
        res[mode] = (os.path.join(folder, 'print.pdf'), meta)
    return res


def _px(pdf, tmp, dev, dpi=100):
    ext = 'tif' if dev == 'tiff32nc' else 'png'
    return compare_pdfx.load_px(compare_pdfx.raster(pdf, str(tmp / ('%s.%s.%s' % (os.path.basename(os.path.dirname(pdf)), dev, ext))), dpi, device=dev))


def _page_group(pdf):
    from pypdf import PdfReader
    g = PdfReader(pdf).pages[0].get('/Group')
    return g.get_object() if g is not None else None


@needs_render
def test_x4_page_group_cmyk(outs):
    pdf, meta = outs['x4']
    g = _page_group(pdf)
    assert g is not None and g['/S'] == '/Transparency' and g['/CS'] == '/DeviceCMYK'
    assert meta['transparency'] == 'kept' and meta['blend_cs'] == 'DeviceCMYK(추가)'
    with open(pdf, 'rb') as f:
        assert f.read(8) == b'%PDF-1.6'                      # 판(버전)은 Ghostscript가 쓴 그대로
    # 평탄화본에는 투명 그룹을 붙이지 않는다(X-1a 투명도 없음 검사)
    pdf1, meta1 = outs['x1a']
    assert _page_group(pdf1) is None and 'blend_cs' not in meta1
    assert all(c['result'] != 'fail' for c in meta['preflight'])


@needs_render
def test_overlap_cmyk_value_same(outs, tmp_path):
    """판(CMYK 장치)에서는 x1a와 x4의 겹친 곳이 C30 M20 Y0 K50(±2/255)으로 같다(CMYK 혼합: 0.5*배경 + 0.5*K100)"""
    a = _px(outs['x1a'][0], tmp_path, 'tiff32nc')
    b = _px(outs['x4'][0], tmp_path, 'tiff32nc')
    h, w = a.shape[:2]
    y, x = h // 2, int(w * 0.75)                            # 사각형 가운데(make_ai: 가로 60~90%, 세로 20~80%)
    want = [round(v * 255) for v in (0.3, 0.2, 0.0, 0.5)]
    for arr in (a, b):
        assert all(abs(int(v) - t) <= 2 for v, t in zip(arr[y, x], want)), list(arr[y, x])
    assert compare_pdfx.pct(compare_pdfx.diff_mask_near(a, b, TOL)) <= MAX_PCT


@needs_render
def test_screen_rgb_same_after_fix(outs, tmp_path):
    """화면(RGB 장치) 렌더도 x1a와 같아야 한다(수정 전 약 20%). 페이지 그룹을 지운 사본은 다시 달라진다(원인 확인)"""
    from pypdf import PdfReader, PdfWriter
    a = _px(outs['x1a'][0], tmp_path, 'png16m')
    b = _px(outs['x4'][0], tmp_path, 'png16m')
    assert compare_pdfx.pct(compare_pdfx.diff_mask_near(a, b, TOL)) <= MAX_PCT
    w = PdfWriter(clone_from=PdfReader(outs['x4'][0]))
    del w.pages[0]['/Group']
    nog = tmp_path / 'nogroup' / 'print.pdf'
    os.makedirs(nog.parent)
    with open(nog, 'wb') as f: w.write(f)
    c = _px(str(nog), tmp_path, 'png16m')
    assert compare_pdfx.pct(compare_pdfx.diff_mask_near(a, c, TOL)) > 10      # RGB에서 혼합하면 겹친 곳이 어두워진다
    d = _px(str(nog), tmp_path, 'tiff32nc')                                    # 판은 그룹과 무관하게 같다
    assert compare_pdfx.pct(compare_pdfx.diff_mask_near(_px(outs['x1a'][0], tmp_path, 'tiff32nc'), d, TOL)) <= MAX_PCT


def test_set_page_blend_keeps_existing(tmp_path):
    """이미 /CS가 있는 페이지 그룹은 바꾸지 않고, /CS 없는 그룹은 다른 키를 지키며 /CS만 더한다"""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import BooleanObject, DictionaryObject, NameObject
    def mk(group):
        w = PdfWriter(); p = w.add_blank_page(100, 100)
        if group is not None: p[NameObject('/Group')] = DictionaryObject(group)
        path = str(tmp_path / ('g%d.pdf' % len(os.listdir(tmp_path))))
        with open(path, 'wb') as f: w.write(f)
        return path
    S = NameObject
    p1 = mk({S('/S'): S('/Transparency'), S('/CS'): S('/DeviceGray')})
    assert render_job.set_page_blend_cmyk(p1).startswith('그대로') and _page_group(p1)['/CS'] == '/DeviceGray'
    p2 = mk({S('/S'): S('/Transparency'), S('/I'): BooleanObject(True)})
    assert render_job.set_page_blend_cmyk(p2) == 'DeviceCMYK(추가)'
    g = _page_group(p2)
    assert g['/CS'] == '/DeviceCMYK' and bool(g['/I'])
    p3 = mk(None)
    render_job.set_page_blend_cmyk(p3)
    assert _page_group(p3)['/CS'] == '/DeviceCMYK' and len(PdfReader(p3).pages) == 1
