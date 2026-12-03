"""wave6 렌더 남은 것: D27 크기 한도 정리, D29 6번 DS_ICC_EMBED, D26 x4 경로의 투명 그룹 색공간 검사.

- D27: 접수 검증(ds_spec.validate)이 10,000mm가 아니라 한 페이지 5,000mm(도련·재단선 여백 포함)를 직접 본다.
  size_max_long_mm 기본 5000. 렌더(size_scale)·대기열(같은 validate)·편집기(서버 한도 page_max_mm)가 같은 값.
- D29 6번: DS_ICC_EMBED=0이면 출력 의도에 프로파일을 넣지 않고 이름만(DestOutputProfile 없음). 기본은 지금처럼 넣음.
- D26: x4(투명도 유지) 검사에 '투명 그룹 색공간' — 투명 그룹의 혼합 색공간이 CMYK(또는 지정 없음)가 아니면 warn.
"""
import os

import pytest

import ds_config
import ds_spec
import render_job
from conftest import ai_job, needs_render, pf, run_render

CFG = ds_config.load({})


# ------------------------------------------------------------ D27
def test_size_limit_is_one_page():
    assert CFG['size_max_long_mm'] == 5000.0 == CFG['page_max_mm']
    assert ds_config.size_long_limit_mm(CFG) == 5000.0 and ds_config.size_long_limit_mm(CFG, 16) == 4984.0
    cat = {'B': {'trim_mm': [1000.0, 200.0], 'editable': {'texts': [], 'images': []}}}
    ds_spec.validate({'product_id': 'B', 'size': {'w_mm': 5000}}, cat, CFG)
    for w, pr in ((5001, {}), (4995, {'bleed_mm': 3}), (4985, {'bleed_mm': 3, 'marks': True}), (9000, {})):
        with pytest.raises(ds_spec.SpecError, match='PDF 한 페이지') as e:
            ds_spec.validate({'product_id': 'B', 'size': {'w_mm': w}, 'print': pr}, cat, CFG)
        assert '5000mm' in str(e.value) and '확대 출력' in str(e.value)            # D27 2번 안내 문구
    ds_spec.validate({'product_id': 'B', 'size': {'w_mm': 4984}, 'print': {'bleed_mm': 3, 'marks': True}}, cat, CFG)
    # 크기를 고르지 않아도 원본 + 도련이 한 페이지를 넘으면 접수 단계에서 거부
    big = {'G': {'trim_mm': [4998.0, 100.0], 'editable': {'texts': [], 'images': []}}}
    ds_spec.validate({'product_id': 'G'}, big, CFG)
    with pytest.raises(ds_spec.SpecError, match='PDF 한 페이지'):
        ds_spec.validate({'product_id': 'G', 'print': {'bleed_mm': 2}}, big, CFG)
    # 원본 크기를 모르는 옛 카탈로그: 가로 + 도련으로
    old = {'O': {'type': 'ai', 'path': '/a.ai'}}
    with pytest.raises(ds_spec.SpecError, match='PDF 한 페이지'):
        ds_spec.validate({'product_id': 'O', 'size': {'w_mm': 4999}, 'print': {'bleed_mm': 1}}, old, CFG)


def test_validate_agrees_with_render_size_scale():
    """접수(validate)를 통과한 크기는 렌더의 size_scale도 통과하고, 거부한 크기는 렌더도 거부한다"""
    cat = {'W': {'trim_mm': [300.0, 100.0], 'editable': {'texts': [], 'images': []}}}
    for w in (30, 29.9, 1000, 4900, 4984, 4985, 4994, 5000, 5001, 6000):
        for pr in ({}, {'bleed_mm': 3}, {'bleed_mm': 3, 'marks': True}):
            try:
                ds_spec.validate({'product_id': 'W', 'size': {'w_mm': w}, 'print': pr}, cat, CFG); a = True
            except ds_spec.SpecError:
                a = False
            try:
                ds_spec.size_scale(w, (300, 100), CFG, ds_spec.page_extra_mm(pr, CFG)); b = True
            except ds_spec.SpecError:
                b = False
            assert a == b, (w, pr)


def test_size_max_long_smaller_than_page_still_applies():
    c = ds_config.load({'DS_SIZE_MAX_LONG_MM': '3000'})
    cat = {'B': {'trim_mm': [1000.0, 200.0], 'editable': {'texts': [], 'images': []}}}
    with pytest.raises(ds_spec.SpecError, match='3000mm'):
        ds_spec.validate({'product_id': 'B', 'size': {'w_mm': 3001}}, cat, c)
    with pytest.raises(ds_config.ConfigError):
        ds_config.load({'DS_SIZE_MAX_LONG_MM': '0'})


# ------------------------------------------------------------ D29 6번
def _intent(pdf):
    from pypdf import PdfReader
    oi = PdfReader(pdf).trailer['/Root']['/OutputIntents'][0].get_object()
    return oi


@needs_render
def test_icc_embed_default_and_off(fx, tmp_path):
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path / 'a')
    assert rc == 0, out
    oi = _intent(os.path.join(folder, 'print.pdf'))
    assert '/DestOutputProfile' in oi and meta['icc_embedded'] is True and meta['render_profile']['icc_embed'] is True
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path / 'b', env={'DS_ICC_EMBED': '0', 'DS_ICC_NAME': 'JC200103'})
    assert rc == 0 and meta['status'] == 'ready', out
    oi = _intent(os.path.join(folder, 'print.pdf'))
    assert '/DestOutputProfile' not in oi and str(oi['/OutputConditionIdentifier']) == 'JC200103'
    assert str(oi['/RegistryName']) == 'http://www.color.org'
    it = pf(meta, '출력 의도')
    assert it['result'] == 'ok' and '프로파일 미내장' in it['detail']
    assert meta['icc_embedded'] is False and meta['output_intent'] == 'JC200103' and meta['pdfx'] == 'x1a-조건충족(선언 없음)'
    # 변환(RGB->CMYK)에는 여전히 설정 ICC를 쓰고 해시를 남긴다
    assert len(meta['icc_sha256']) == 64


@needs_render
def test_icc_embed_preflight_mismatch(tmp_path):
    """내장하기로 했는데 프로파일이 없거나, 이름만 적기로 했는데 프로파일이 들어 있으면 출력 의도 fail"""
    src = _blank_pdf(tmp_path / 'a.pdf', None)
    render_job.finalize_pdf(src, (10, 10), 0, 'DS-T', __import__('datetime').datetime.now().astimezone(),
                            intent=('NAME', open(os.environ['DS_ICC'], 'rb').read()), embed_icc=False)
    pr = {'max_tac': 300, 'min_ppi': 250, 'outline_text': True}
    res = {k: (s, m) for k, s, m in render_job.preflight(src, (10, 10), 0, pr, {'pdfx': 'x1a', 'intent_name': 'NAME', 'intent_embed': True})}
    assert res['출력 의도'][0] == 'fail'
    res = {k: (s, m) for k, s, m in render_job.preflight(src, (10, 10), 0, pr, {'pdfx': 'x1a', 'intent_name': 'NAME', 'intent_embed': False})}
    assert res['출력 의도'][0] == 'ok'


# ------------------------------------------------------------ D26 투명 그룹 색공간
def _blank_pdf(path, group_cs, form_cs=None):
    """1쪽짜리 PDF(10mm). group_cs가 있으면 페이지 투명 그룹(/CS), form_cs가 있으면 투명 그룹을 가진 Form 하나"""
    from pypdf import PdfWriter
    from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NumberObject
    w = PdfWriter()
    p = w.add_blank_page(width=28.35, height=28.35)

    def grp(cs):
        d = DictionaryObject({NameObject('/S'): NameObject('/Transparency')})
        if cs == 'ICC3':
            prof = DecodedStreamObject(); prof.set_data(b'x'); prof[NameObject('/N')] = NumberObject(3)
            d[NameObject('/CS')] = ArrayObject([NameObject('/ICCBased'), w._add_object(prof)])
        elif cs:
            d[NameObject('/CS')] = NameObject('/' + cs)
        return d
    body = b'0 0 0 1 k 0 0 10 10 re f'
    if group_cs is not None:
        p[NameObject('/Group')] = grp(group_cs)
    if form_cs is not None:
        fm = DecodedStreamObject(); fm.set_data(b'0 0 0 1 k 0 0 5 5 re f')
        fm.update({NameObject('/Type'): NameObject('/XObject'), NameObject('/Subtype'): NameObject('/Form'),
                   NameObject('/BBox'): ArrayObject([NumberObject(0), NumberObject(0), NumberObject(10), NumberObject(10)]),
                   NameObject('/Group'): grp(form_cs)})
        p[NameObject('/Resources')] = DictionaryObject({NameObject('/XObject'): DictionaryObject({NameObject('/Fm0'): w._add_object(fm)})})
        body += b' /Fm0 Do'
    st = DecodedStreamObject(); st.set_data(body)
    p[NameObject('/Contents')] = w._add_object(st)
    with open(str(path), 'wb') as f: w.write(f)
    return str(path)


@needs_render
@pytest.mark.parametrize('page_cs, form_cs, want', [
    ('DeviceCMYK', None, 'ok'), ('', None, 'ok'), (None, 'DeviceCMYK', 'ok'), (None, None, 'ok'),
    ('DeviceRGB', None, 'warn'), (None, 'DeviceRGB', 'warn'), ('DeviceCMYK', 'ICC3', 'warn'), (None, 'DeviceGray', 'warn'),
])
def test_x4_transparency_group_colorspace(tmp_path, page_cs, form_cs, want):
    pdf = _blank_pdf(tmp_path / 'g.pdf', page_cs, form_cs)
    pr = {'max_tac': 300, 'min_ppi': 250, 'outline_text': True}
    res = {k: (s, m) for k, s, m in render_job.preflight(pdf, (10, 10), 0, pr, {'pdfx': 'x4', 'intent_name': None})}
    s, m = res['투명 그룹 색공간']
    assert s == want, m
    if want == 'warn':
        assert 'CMYK가 아닌 투명 그룹' in m
    # x1a 검사에는 이 항목이 없다(투명도 자체가 fail)
    res = {k for k, s, m in render_job.preflight(pdf, (10, 10), 0, pr, {'pdfx': 'x1a', 'intent_name': None})}
    assert '투명 그룹 색공간' not in res


@needs_render
def test_x4_render_reports_group_check(fx, tmp_path):
    """실제 x4 렌더(합성 AI, 불투명도 50%)에 검사 항목이 실리고 이 경로의 결과는 warn이 아니다(투명 그룹 없음)"""
    import make_fixtures
    src = make_fixtures.make_ai(str(tmp_path / 't.ai'), transparent=True)
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': src}), tmp_path, env={'DS_PDFX': 'x4'})
    assert rc == 0, out
    it = pf(meta, '투명 그룹 색공간')
    assert it and it['result'] == 'ok', meta['preflight']
