"""A21 남은 기준(wave3-W가 찾은 render_psd 결함): 회원 그림 교체의 해상도·색
1) 교체 그림의 유효 해상도가 검사에 들어간다(20×15px 그림을 200×150px 칸에 넣으면 보류)
2) 칸의 화소 크기로 줄이지 않는다(큰 그림은 그 해상도대로, 지나치게 크면 DS_PSD_IMAGE_MAX_PPI까지만)
3) CMYK JPEG는 RGB를 거치지 않는다(test_render_psd_cmyk.py)
4) ds_spec.check_image_file: 화소 폭탄 "경고" 구간도 오류, 긴 변 한도"""
import os
import subprocess
import warnings

import pytest
from PIL import Image

import ds_config
import ds_spec
from conftest import needs_render, pf, psd_job, require_chromium, run_render

CFG = ds_config.load({})


def png(path, size, color=(20, 160, 80)):
    Image.new('RGB', size, color).save(path)
    return path


def image_widths(pdf):
    out = subprocess.run(['pdfimages', '-list', pdf], stdout=subprocess.PIPE).stdout.decode()
    return sorted(int(l.split()[3]) for l in out.splitlines()[2:] if l.split()[2:3] == ['image'])


def photo_job(fx, path, **kw):
    j = psd_job(fx, **kw)
    j['edits'] = {'texts': [], 'images': [{'name': 'photo', 'file': path}]}
    return j


@needs_render
def test_low_res_member_image_holds(fx, tmp_path):
    require_chromium()
    rc, out, meta, folder = run_render(photo_job(fx, png(str(tmp_path / 's.png'), (20, 15))), tmp_path)
    assert rc == 2 and meta['status'] == 'hold', out
    it = pf(meta, '유효 해상도')
    assert it['result'] == 'fail' and '유효 30ppi' in it['detail'] and '교체 그림 "photo"' in it['detail']
    assert abs(meta['image_eff_ppi']['photo'] - 30.0) < 0.5 and abs(meta['psd_eff_ppi'] - 30.0) < 0.5


@needs_render
def test_member_image_keeps_resolution(fx, tmp_path):
    """800×600 그림을 200×150px(300ppi) 칸에: 예전에는 200×150으로 줄였다. 이제 800px 그대로(1200ppi)"""
    require_chromium()
    rc, out, meta, folder = run_render(photo_job(fx, png(str(tmp_path / 'b.png'), (800, 600))), tmp_path)
    assert rc == 0, out
    assert 800 in image_widths(os.path.join(folder, 'print.pdf'))
    assert abs(meta['image_eff_ppi']['photo'] - 1200) < 1
    assert pf(meta, '유효 해상도')['result'] == 'ok'          # 원본 PSD 300ppi가 더 낮으므로 그 값
    assert abs(meta['psd_eff_ppi'] - 300) < 1


@needs_render
def test_member_image_capped(fx, tmp_path):
    require_chromium()
    rc, out, meta, folder = run_render(photo_job(fx, png(str(tmp_path / 'c.png'), (800, 600))), tmp_path,
                                       env={'DS_PSD_IMAGE_MAX_PPI': '600'})
    assert rc == 0, out
    assert 400 in image_widths(os.path.join(folder, 'print.pdf')) and 800 not in image_widths(os.path.join(folder, 'print.pdf'))
    assert abs(meta['image_eff_ppi']['photo'] - 600) < 1


@needs_render
def test_member_image_cover_crop_and_size_scale(fx, tmp_path):
    """가로로 긴 그림(1000×300)은 칸 비율(4:3)로 가운데를 잘라 넣고, 크기 선택 배율로 유효 해상도가 줄어든다"""
    require_chromium()
    rc, out, meta, folder = run_render(photo_job(fx, png(str(tmp_path / 'w.png'), (1000, 300)), size={'w_mm': 101.6}), tmp_path)
    assert rc == 0, out
    # 자른 그림 400×300 -> 칸 2/3인치 -> 600ppi(재단 크기) -> 200% 크기 -> 300ppi
    assert abs(meta['image_eff_ppi']['photo'] - 300) < 1
    assert 400 in image_widths(os.path.join(folder, 'print.pdf'))


def test_bomb_warning_range_is_error_without_warning(tmp_path):
    cfg = dict(CFG, image_max_pixels=1000)
    p = png(str(tmp_path / 'p.png'), (40, 40))                  # 1600화소: Pillow는 경고만 내는 구간(한도의 1~2배)
    with warnings.catch_warnings():
        warnings.simplefilter('error')                         # 경고가 하나라도 나오면 시험 실패
        with pytest.raises(ds_spec.SpecError, match='화소'):
            ds_spec.check_image_file(p, cfg)


def test_long_side_limit(tmp_path):
    p = png(str(tmp_path / 'long.png'), (12000, 10))
    with pytest.raises(ds_spec.SpecError, match='긴 변'):
        ds_spec.check_image_file(p, CFG)
    assert ds_spec.check_image_file(p, dict(CFG, image_max_side=12000))[1:] == (12000, 10)
    assert ds_config.load({'DS_IMAGE_MAX_SIDE': '5000'})['image_max_side'] == 5000
