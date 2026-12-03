"""wave2-R가 남긴 AI 글자 문제 (REVIEW R1 남은 것, R4, R5)
1) 바꾼 글자 옆 글자가 앞으로 당겨져 겹치던 문제: 원인은 Ghostscript 10.02.1이 보이지 않는 글자(Tr 3)의 이동 거리를
   빼먹는 것. 숨길 글자를 같은 거리만큼 옮기는 TJ로 바꿨다. 그리고 글자 겹침을 검사한다(D30: DS_OVERLAP_ACTION, 기본 hold,
   편집으로 늘어난 겹침이 새 상자 면적의 5% 초과, 재단선 안쪽 안전 여백 2mm).
2) RGB 글자 색(rg)을 읽는다. D31 1차 기본은 편집 제외(편집이 오면 hold), DS_AI_RGB_TEXT=convert면 ICC로 CMYK(전에는 K100).
   읽을 수 없는 색(별색 등)은 항상 편집 거부(hold).
3) 정렬(일러스트레이터 자체 데이터의 Ta, 또는 운영자 지정 source.text_align)·회전(글자 행렬, DS_AI_ROTATED_TEXT=allow)을 따른다.
   정렬을 못 읽으면 경고(정렬 미확인)."""
import os

import numpy as np
import pytest

import ai_to_ds
import ds_config
import ds_spec
import make_fixtures
from conftest import needs_render, pf, raster_cmyk, run_render

DPI = 300
PT = DPI / 72.0


def same_line_ai(path, private=None):
    """실제 샘플(677252W.ai)과 같은 구조: 한 BT 안에서 '차 한잔의 여유 '를 두 조각으로 쓰고, 색만 바꿔 'TEA HOUSE'가
    현재 위치에서 이어진다(Td 없음). 'TEA HOUSE'는 TJ 배열 안 자간 숫자를 가진다."""
    def cf(hx, m):
        return ['BT', '0 0 0 1 k', '/C0_0 1 Tf', '0 Tc 20 0 0 20 %.3f %.3f Tm' % (30 + m, 30 + m), '<%s>Tj' % hx('차'),
                '0.05 Tc 1.02 0 Td', '<%s>Tj' % hx(' 한잔의 여유 '), '0 1 1 0 k', '[<%s>40<%s>]TJ' % (hx('T'), hx('EA HOUSE')), 'ET']
    return make_fixtures.make_ai(path, content_fn=cf, private=private)


def ink_cols(a, chan, thr=128):
    """채널 chan(0 C, 1 M, 3 K)에 잉크가 있는 열 범위(pt)"""
    cols = np.nonzero((a[..., chan] > thr).any(axis=0))[0]
    return cols.min() / PT, cols.max() / PT


def ai_job(src, texts, **kw):
    j = {'source': {'type': 'ai', 'path': src}, 'edits': {'texts': texts}, 'print': {'bleed_mm': 0}}
    j.update(kw)
    return j


@needs_render
def test_neighbor_text_does_not_move(tmp_path):
    src = same_line_ai(str(tmp_path / 's.ai'))
    d, info = ai_to_ds.convert(src)
    t = [l for l in d['layers'] if l['kind'] == 'text']
    assert [l['text'] for l in t] == ['차 한잔의 여유', 'TEA HOUSE'] and len(info['seg_tj']) == info['segs'] == 3
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    r0 = run_render(ai_job(src, []), tmp_path / 'a')
    r1 = run_render(ai_job(src, [{'name': '텍스트 1', 'text': '차 한잔의 여유'}]), tmp_path / 'b')
    assert r0[0] == 0 and r1[0] == 0, r1[1]
    a = raster_cmyk(os.path.join(r0[3], 'print.pdf'), tmp_path, DPI, 'a')
    b = raster_cmyk(os.path.join(r1[3], 'print.pdf'), tmp_path, DPI, 'b')
    # 옆 글자(M100 Y100 'TEA HOUSE') 위치가 그대로(예전에는 바꾼 글자 폭만큼 왼쪽으로 당겨져 겹침)
    m0, m1 = ink_cols(a, 1), ink_cols(b, 1)
    assert abs(m0[0] - m1[0]) < 0.5 and abs(m0[1] - m1[1]) < 0.5
    k0, k1 = ink_cols(a, 3), ink_cols(b, 3)
    assert abs(k0[0] - k1[0]) < 0.7 and abs(k0[1] - k1[1]) < 1.5          # 바꾼 글자도 원래 자리(자간 포함)
    assert pf(r1[2], '글자 겹침')['result'] == 'ok'


@needs_render
def test_overlap_policy(tmp_path):
    src = same_line_ai(str(tmp_path / 's.ai'))
    long = [{'name': '텍스트 1', 'text': '차 한잔의 여유를 즐기세요'}]
    for pol, rc_, st in (('hold', 2, 'fail'), ('warn', None, 'warn'), ('off', None, None)):
        (tmp_path / pol).mkdir()
        rc, out, meta, folder = run_render(ai_job(src, long), tmp_path / pol, env={'DS_OVERLAP_ACTION': pol, 'DS_TEXT_MIN_SCALE_PCT': '95'})
        it = pf(meta, '글자 겹침')
        if st is None:
            assert it is None
        else:
            assert it['result'] == st and '텍스트 1 ↔ 텍스트 2' in it['detail'] and '늘어난 겹침' in it['detail'], out
        if rc_ == 2:
            assert rc == 2 and any(r.startswith('글자 겹침') for r in meta['hold_reasons'])


@needs_render
def test_rgb_text_color_is_read(fx, tmp_path):
    lines = [('차 한잔의 여유', 28.0, 30.0, 40.0, (1.0, 0.0, 0.0)), ('TEA HOUSE', 14.0, 30.0, 14.0, (0, 1, 1, 0))]
    src = make_fixtures.make_ai(str(tmp_path / 'rgb.ai'), lines=lines)
    d, _ = ai_to_ds.convert(src)
    t1 = [l for l in d['layers'] if l['kind'] == 'text'][0]
    assert t1['cmyk'] == [1.0, 0.0, 0.0] and t1['color_kind'] == 'rgb'
    (tmp_path / 'd').mkdir(); (tmp_path / 'c').mkdir()
    rc, out, meta, folder = run_render(ai_job(src, [{'name': '텍스트 1', 'text': '커피'}]), tmp_path / 'd')     # D31 1차 기본: hold
    assert rc == 2 and 'RGB' in pf(meta, '글자 편집 가능')['detail']
    rc, out, meta, folder = run_render(ai_job(src, [{'name': '텍스트 1', 'text': '커피'}]), tmp_path / 'c', env={'DS_AI_RGB_TEXT': 'convert'})
    assert rc == 0, out
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, 150).reshape(-1, 4)
    ink = a[(a[:, 1] > 128) & (a[:, 2] > 128)]
    red = ink[ink[:, 0] < 60]
    assert len(red) > 200                                      # 빨강(M·Y)으로 그려짐(전에는 K100 검정)
    assert np.median(red[:, 3]) < 30


@needs_render
def test_unreadable_text_color_refused(tmp_path):
    cs = '/CS0 [/Separation /Gold /DeviceCMYK << /FunctionType 2 /Domain [0 1] /C0 [0 0 0 0] /C1 [0 0.2 1 0] /N 1 >>]'

    def cf(hx, m):
        return ['BT', '/CS0 cs 1 scn', '/C0_0 1 Tf', '28 0 0 28 %.3f %.3f Tm' % (30 + m, 40 + m), '<%s>Tj' % hx('차 한잔'), 'ET',
                'BT', '0 1 1 0 k', '/C0_0 1 Tf', '14 0 0 14 %.3f %.3f Tm' % (30 + m, 10 + m), '<%s>Tj' % hx('TEA'), 'ET']
    src = make_fixtures.make_ai(str(tmp_path / 'spot.ai'), content_fn=cf, colorspaces=cs)
    d, _ = ai_to_ds.convert(src)
    t1 = [l for l in d['layers'] if l['kind'] == 'text'][0]
    assert t1['edit_block'] and 'Separation' in t1['edit_block'][0]
    rc, out, meta, folder = run_render(ai_job(src, [{'name': '텍스트 1', 'text': '커피'}]), tmp_path)
    assert rc == 2 and meta['status'] == 'hold'
    assert pf(meta, '글자 편집 가능')['result'] == 'fail'


@needs_render
@pytest.mark.parametrize('align,code', [('left', 0), ('center', 1), ('right', 2)])
def test_alignment_from_private_data(tmp_path, align, code):
    lines = [('차 한잔의 여유', 28.0, 60.0, 40.0, (0, 0, 0, 1)), ('TEA HOUSE', 14.0, 30.0, 10.0, (0, 1, 1, 0))]
    priv = make_fixtures.ai_legacy_private([('차 한잔의 여유', code, 0), ('TEA HOUSE', 0, 0)])
    src = make_fixtures.make_ai(str(tmp_path / 'al.ai'), lines=lines, private=priv)
    d, _ = ai_to_ds.convert(src)
    assert [l for l in d['layers'] if l['kind'] == 'text'][0]['align'] == align
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    r0 = run_render(ai_job(src, []), tmp_path / 'a')
    r1 = run_render(ai_job(src, [{'name': '텍스트 1', 'text': '차 한잔'}]), tmp_path / 'b')
    assert r1[0] == 0, r1[1]
    x0, x1 = ink_cols(raster_cmyk(os.path.join(r0[3], 'print.pdf'), tmp_path, DPI, 'a'), 3)
    y0, y1 = ink_cols(raster_cmyk(os.path.join(r1[3], 'print.pdf'), tmp_path, DPI, 'b'), 3)
    assert y1 - y0 < (x1 - x0) * 0.7                              # 짧아졌음
    if align == 'left': assert abs(y0 - x0) < 1.0
    if align == 'center': assert abs((y0 + y1) / 2 - (x0 + x1) / 2) < 1.0
    if align == 'right': assert abs(y1 - x1) < 1.0
    if align != 'left': assert any('정렬' in w for w in r1[2]['warnings'])


@needs_render
def test_alignment_unknown_warns(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx['ai'], [{'name': '텍스트 1', 'text': '커피'}]), tmp_path)
    assert rc == 0 and any('정렬 미확인' in w for w in meta['warnings'])


@needs_render
def test_rotated_text_follows_matrix(tmp_path):
    def cf(hx, m):
        return ['BT', '0 0 0 1 k', '/C0_0 1 Tf', '0 16 -16 0 %.3f %.3f Tm' % (200 + m, 4 + m), '<%s>Tj' % hx('여유'), 'ET',
                'BT', '0 1 1 0 k', '/C0_0 1 Tf', '14 0 0 14 %.3f %.3f Tm' % (30 + m, 10 + m), '<%s>Tj' % hx('TEA'), 'ET']
    src = make_fixtures.make_ai(str(tmp_path / 'rot.ai'), content_fn=cf)
    d, _ = ai_to_ds.convert(src)
    assert abs([l for l in d['layers'] if l['kind'] == 'text'][0]['angle'] - 90) < 0.01
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    r0 = run_render(ai_job(src, []), tmp_path / 'a')
    r1 = run_render(ai_job(src, [{'name': '텍스트 1', 'text': '여유'}]), tmp_path / 'b', env={'DS_AI_ROTATED_TEXT': 'allow'})
    assert r1[0] == 0, r1[1]
    a = raster_cmyk(os.path.join(r0[3], 'print.pdf'), tmp_path, DPI, 'a')[..., 3] > 128
    b = raster_cmyk(os.path.join(r1[3], 'print.pdf'), tmp_path, DPI, 'b')[..., 3] > 128
    assert a.sum() > 300 and (a ^ b).sum() < 0.1 * a.sum()        # 같은 글자를 같은 회전으로(예전에는 가로로 그려짐)
    assert any('회전' in w for w in r1[2]['warnings'])


@needs_render
def test_rotated_text_held_by_default(tmp_path):
    def cf(hx, m):
        return ['BT', '0 0 0 1 k', '/C0_0 1 Tf', '0 16 -16 0 %.3f %.3f Tm' % (200 + m, 4 + m), '<%s>Tj' % hx('여유'), 'ET']
    src = make_fixtures.make_ai(str(tmp_path / 'rot.ai'), content_fn=cf)
    rc, out, meta, folder = run_render(ai_job(src, [{'name': '텍스트 1', 'text': '여유'}]), tmp_path)
    assert rc == 2 and '회전' in pf(meta, '글자 편집 가능')['detail']


def test_text_edit_block_policy():
    cfg = ds_config.load({})
    assert ds_spec.text_edit_block({'color_kind': 'cmyk', 'angle': 0}, cfg) == []
    assert ds_spec.text_edit_block({'color_kind': 'rgb', 'angle': 0}, cfg)
    assert ds_spec.text_edit_block({'color_kind': 'rgb', 'angle': 0}, dict(cfg, ai_rgb_text='convert')) == []
    assert ds_spec.text_edit_block({'color_kind': 'gray', 'angle': 0, 'skew': True}, cfg)
    assert ds_spec.text_edit_block({'color_kind': 'cmyk', 'angle': 30}, dict(cfg, ai_rotated_text='allow')) == []
    assert ds_spec.text_edit_block({'edit_block': ['글자 색 미확인'], 'color_kind': None}, dict(cfg, ai_rgb_text='convert')) == ['글자 색 미확인']


@needs_render
def test_safe_margin(tmp_path):
    lines = [('차 한잔', 20.0, 420.0, 40.0, (0, 0, 0, 1)), ('TEA', 14.0, 30.0, 14.0, (0, 1, 1, 0))]
    src = make_fixtures.make_ai(str(tmp_path / 'edge.ai'), lines=lines, private=make_fixtures.ai_legacy_private([('차 한잔', 0, 0), ('TEA', 0, 0)]))
    rc, out, meta, folder = run_render(ai_job(src, [{'name': '텍스트 1', 'text': '차 한잔의 여유를 즐기세요'}]), tmp_path,
                                       env={'DS_TEXT_MIN_SCALE_PCT': '100'})
    it = pf(meta, '글자 겹침')
    assert rc == 2 and it['result'] == 'fail' and '안전 여백(2mm) 밖' in it['detail'], out


@needs_render
def test_operator_alignment_override(tmp_path):
    """D31: 운영자가 칸마다 정한 정렬(source.text_align)이 자체 데이터보다 우선"""
    lines = [('차 한잔의 여유', 28.0, 60.0, 40.0, (0, 0, 0, 1)), ('TEA HOUSE', 14.0, 30.0, 10.0, (0, 1, 1, 0))]
    src = make_fixtures.make_ai(str(tmp_path / 'o.ai'), lines=lines)
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    r0 = run_render(ai_job(src, []), tmp_path / 'a')
    j = ai_job(src, [{'name': '텍스트 1', 'text': '차 한잔'}]); j['source']['text_align'] = {'텍스트 1': 'right'}
    r1 = run_render(j, tmp_path / 'b')
    assert r1[0] == 0, r1[1]
    x0, x1 = ink_cols(raster_cmyk(os.path.join(r0[3], 'print.pdf'), tmp_path, DPI, 'a'), 3)
    y0, y1 = ink_cols(raster_cmyk(os.path.join(r1[3], 'print.pdf'), tmp_path, DPI, 'b'), 3)
    assert abs(y1 - x1) < 1.0 and y0 > x0 + 20
