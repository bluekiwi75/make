"""A35: PSD 레이어 효과·마스크·스마트 오브젝트 처리 방침 — 반영 못 하는 요소가 있는 PSD를 조용히 틀리게 만들지 않는다.
- 래스터 마스크는 반영한다(전에는 무시하고 ready).
- 반영 못 하는 요소(혼합 모드, 클리핑, 효과 등)가 있으면 PSD에 저장된 합성 그림과 비교해 다른 화소가 기준(2%)을 넘을 때
  편집이 있으면 hold(사유 기록), 편집이 없으면 저장된 합성 그림을 그대로 쓴다(render 'flat').
- 카탈로그 판정(source.render = flat / disabled)을 작업기가 넘겨주면 따른다."""
import os

import numpy as np
import pytest

import make_fixtures
import render_job
from conftest import needs_render, pf, raster_cmyk, require_chromium, run_render

DPI = 150


@pytest.fixture(scope='module')
def feat(tmp_path_factory):
    d = tmp_path_factory.mktemp('feat')
    return {f: make_fixtures.make_psd_feature(str(d / (f + '.psd')), f) for f in ('mask', 'multiply', 'tiny_multiply', 'clip')}


def job(src, edits=True, **kw):
    j = {'source': {'type': 'psd', 'path': src}, 'print': {'bleed_mm': 0},
         'edits': {'texts': [{'name': 'title', 'text': '여름 세일'}]} if edits else {}}
    j['source'].update(kw)
    return j


def test_support_list_names_unsupported(feat):
    from psd_tools import PSDImage
    assert render_job.psd_support(PSDImage.open(feat['mask'])) == []                 # 래스터 마스크는 반영
    assert any('MULTIPLY' in r for _, r in render_job.psd_support(PSDImage.open(feat['multiply'])))
    assert any('클리핑' in r for _, r in render_job.psd_support(PSDImage.open(feat['clip'])))


@needs_render
def test_raster_mask_is_applied(feat, tmp_path):
    require_chromium()
    rc, out, meta, folder = run_render(job(feat['mask'], edits=False), tmp_path)
    assert rc == 0, out
    assert pf(meta, 'PSD 지원 요소')['result'] == 'ok' and meta['psd_render'] == 'layers'
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI)
    k = DPI / 300.0
    left = a[int(150 * k):int(250 * k), int(370 * k):int(450 * k)].reshape(-1, 4)    # 가려진 왼쪽 절반 = 바탕색
    right = a[int(150 * k):int(250 * k), int(470 * k):int(550 * k)].reshape(-1, 4)   # 보이는 오른쪽 = 그림(파랑·노랑)
    bg = a[int(10 * k):int(20 * k), int(10 * k):int(300 * k)].reshape(-1, 4)
    assert np.abs(np.median(left, axis=0) - np.median(bg, axis=0)).max() <= 3
    assert np.abs(np.median(right, axis=0) - np.median(bg, axis=0)).max() > 40


@needs_render
def test_big_difference_with_edits_holds(feat, tmp_path):
    require_chromium()
    rc, out, meta, folder = run_render(job(feat['multiply']), tmp_path)
    assert rc == 2 and meta['status'] == 'hold', out
    it = pf(meta, 'PSD 지원 요소')
    assert it['result'] == 'fail' and 'MULTIPLY' in it['detail'] and '다른 화소' in it['detail']
    assert any(r.startswith('PSD 지원 요소') for r in meta['hold_reasons'])
    assert meta['psd_diff_pct'] > 2 and meta['psd_issues']
    assert os.path.exists(os.path.join(folder, 'print_HOLD.pdf'))


@needs_render
def test_big_difference_without_edits_uses_stored_composite(feat, fx, tmp_path):
    require_chromium()
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    rc, out, meta, folder = run_render(job(feat['multiply'], edits=False), tmp_path / 'a')
    assert rc == 0, out
    assert meta['psd_render'] == 'flat' and any('합성 그림을 그대로' in w for w in meta['warnings'])
    rc, out, m2, f2 = run_render(job(fx['psd'], edits=False), tmp_path / 'b')      # 같은 그림, 곱하기 레이어 없음
    a = raster_cmyk(os.path.join(folder, 'print.pdf'), tmp_path, DPI, 'flat')
    b = raster_cmyk(os.path.join(f2, 'print.pdf'), tmp_path, DPI, 'plain')
    # 저장된 합성 그림(50% 회색 곱하기)이 쓰였으면 바탕 잉크가 훨씬 많다(레이어대로 그렸다면 같았을 것)
    assert a[3:8, 3:8].sum(axis=2).mean() > b[3:8, 3:8].sum(axis=2).mean() + 80


@needs_render
def test_small_difference_is_warn_only(feat, tmp_path):
    require_chromium()
    rc, out, meta, folder = run_render(job(feat['tiny_multiply']), tmp_path)
    assert rc == 0, out
    it = pf(meta, 'PSD 지원 요소')
    assert it['result'] == 'warn' and '레이어대로' in it['detail'] and meta['psd_diff_pct'] < 2


@needs_render
def test_catalog_render_flag(feat, fx, tmp_path):
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    rc, out, meta, folder = run_render(job(fx['psd'], render='flat'), tmp_path / 'a')
    assert rc == 2 and meta['status'] == 'hold' and 'render=flat' in pf(meta, 'PSD 지원 요소')['detail']
    rc, out, meta, folder = run_render(job(fx['psd'], render='disabled'), tmp_path / 'b')
    assert rc == 2 and meta['status'] == 'fail' and 'disabled' in meta['error']
