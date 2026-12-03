"""A37: 투명도 규격 DS_PDFX=x1a|x4|auto (D26) — 합성 AI(불투명도 50% 사각형)·합성 PSD(불투명도 50% 글자)로
각 방식의 결과 PDF 버전, 투명도(유지/평탄화), 벡터 유지 여부(그림 개수)를 잰다.

측정값(2026-12-03, Ghostscript 10.02.1, 이 장비):
  AI(180x30mm) x1a  -> PDF 1.3, 평탄화 1200ppi(소형 D26 3번), 그림 1장(글자·벡터가 그림이 됨)
  AI           auto -> PDF 1.6, 투명도 유지, 그림 0장(벡터 그대로)
  AI           x4   -> PDF 1.6, 투명도 유지, 그림 0장
  AI 1800mm    auto -> PDF 1.3, 평탄화(실사 출력), 그림 1장
  PSD(투명 글자) auto -> PDF 1.3, 평탄화 / x4 -> PDF 1.6, 투명도 유지
"""
import os

import pytest

import make_fixtures
import render_job
from conftest import ai_job, n_images, needs_render, pdf_fonts_of, pf, psd_job, require_chromium, run_render


def _pdf(folder, meta):
    return os.path.join(folder, 'print.pdf' if meta['status'] == 'ready' else 'print_HOLD.pdf')


def _head(pdf):
    with open(pdf, 'rb') as f:
        return f.read(8)


@pytest.fixture(scope='module')
def trans_ai(tmp_path_factory):
    return make_fixtures.make_ai(str(tmp_path_factory.mktemp('tai') / 'trans.ai'), transparent=True)


@pytest.fixture(scope='module')
def trans_psd(tmp_path_factory):
    return make_fixtures.make_psd_transparent(str(tmp_path_factory.mktemp('tpsd') / 'trans.psd'))


# ------------------------------------------------------------ 표(D26) 자체
def test_plan_table():
    cfg = dict(render_job.ds_config.load({}), large_long_mm=1000.0, pdf_compat='1.3')
    P = lambda setting, typ, mm, tr, over=None: render_job.pdfx_plan(dict(cfg, pdfx=setting), typ, mm, tr, over)
    assert P('x1a', 'ai', (180, 30), True)['mode'] == 'x1a' and P('x1a', 'ai', (180, 30), True)['compat'] == '1.3'
    for typ in ('ai', 'psd'):                                 # x4: 늘 유지, 버전은 DS_PDF_COMPAT과 무관하게 1.6
        p = P('x4', typ, (5000, 30), True)
        assert (p['mode'], p['compat'], p['flatten']) == ('x4', '1.6', False)
    assert (P('auto', 'ai', (180, 30), True)['mode'], P('auto', 'ai', (180, 30), True)['compat']) == ('x4', '1.6')
    assert (P('auto', 'ai', (999, 30), True)['mode']) == 'x4'
    assert (P('auto', 'ai', (1000, 30), True)['mode'], P('auto', 'ai', (1000, 30), True)['compat']) == ('x1a', '1.3')
    assert (P('auto', 'psd', (100, 30), True)['mode'], P('auto', 'psd', (100, 30), True)['flatten']) == ('x1a', True)
    assert (P('auto', 'ai', (180, 30), False)['mode'], P('auto', 'ai', (180, 30), False)['compat']) == ('x1a', '1.3')
    # auto의 평탄화 쪽은 DS_PDF_COMPAT이 1.6이어도 1.3(평탄화가 실제로 일어나게)
    p = render_job.pdfx_plan(dict(cfg, pdfx='auto', pdf_compat='1.6'), 'psd', (100, 30), True)
    assert p['compat'] == '1.3' and p['flatten']
    # 상품별 덮어쓰기
    assert P('x1a', 'ai', (180, 30), True, 'x4')['mode'] == 'x4'
    with pytest.raises(render_job.JobError):
        P('x1a', 'ai', (180, 30), True, 'zz')


def test_flatten_ppi_by_size():
    cfg = dict(render_job.ds_config.load({}), flatten_ppi=600, flatten_ppi_small=1200, flatten_small_mm=300.0, flatten_max_px=20000)
    mm = 72 / 25.4
    assert render_job.flatten_ppi_for(cfg, (90, 50), (96 * mm, 56 * mm)) == 1200          # 명함
    assert render_job.flatten_ppi_for(cfg, (420, 297), (426 * mm, 303 * mm)) == 600       # A3
    assert render_job.flatten_ppi_for(cfg, (1800, 300), (1806 * mm, 306 * mm)) == 281     # 긴 변 2만 화소 상한
    assert render_job.flatten_ppi_for(dict(cfg, flatten_small_mm=0.0), (90, 50), (96 * mm, 56 * mm)) == 600   # 끔


def test_config_accepts_auto_and_compat_trap():
    cfg = render_job.ds_config
    assert cfg.load({'DS_PDFX': 'auto'})['pdfx'] == 'auto'
    # x4·auto는 DS_PDF_COMPAT을 쓰지 않으므로 1.3이어도 설정 오류가 아니다(코드가 1.6을 정함). x1a + 1.6은 여전히 오류
    assert cfg.load({'DS_PDFX': 'x4', 'DS_PDF_COMPAT': '1.3'})['pdfx'] == 'x4'
    with pytest.raises(cfg.ConfigError):
        cfg.load({'DS_PDFX': 'x1a', 'DS_PDF_COMPAT': '1.6'})


# ------------------------------------------------------------ 합성 AI: 방식별 측정
@needs_render
@pytest.mark.parametrize('setting,ver,transp,imgs,label', [
    ('x1a', b'%PDF-1.3', 'flattened', 1, 'x1a-조건충족(선언 없음)'),
    ('auto', b'%PDF-1.6', 'kept', 0, 'x4-조건충족(선언 없음)'),
    ('x4', b'%PDF-1.6', 'kept', 0, 'x4-조건충족(선언 없음)'),
])
def test_ai_modes(trans_ai, fx, tmp_path, setting, ver, transp, imgs, label):
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': trans_ai}), tmp_path, env={'DS_PDFX': setting})
    assert rc == 0, out
    pdf = _pdf(folder, meta)
    assert _head(pdf) == ver and meta['pdf_version'] == ver[5:].decode()
    assert meta['transparency'] == transp and meta['pdfx'] == label and meta['pdfx_setting'] == setting
    assert n_images(pdf) == imgs and meta['vector_kept'] is (transp != 'flattened')
    assert pdf_fonts_of(pdf) == []                                   # 어느 방식이든 글자는 윤곽선
    assert pf(meta, 'PDF 버전')['result'] == 'ok' and pf(meta, '출력 의도')['result'] == 'ok'
    if transp == 'kept':
        assert pf(meta, '투명도 없음') is None and '불투명도' in pf(meta, '투명도')['detail'] and meta['flattened_ppi'] is None
        assert pf(meta, 'RGB·Lab·ICC 기반 색 없음')['result'] == 'ok'          # X-4 수준 검사도 CMYK·회색만
    else:
        assert pf(meta, '투명도 없음')['result'] == 'ok' and meta['flattened_ppi'] == 1200      # 180mm: 소형 해상도
        assert pf(meta, '평탄화 해상도')['result'] == 'ok'


@needs_render
def test_ai_without_transparency_auto_is_x1a(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_PDFX': 'auto'})
    assert rc == 0, out
    assert meta['pdfx'] == 'x1a-조건충족(선언 없음)' and meta['transparency'] == 'none' and _head(_pdf(folder, meta)) == b'%PDF-1.3'
    assert n_images(_pdf(folder, meta)) == 0


@needs_render
def test_ai_large_output_auto_flattens_and_checks_ppi(trans_ai, fx, tmp_path):
    """실사 출력(긴 변 1800mm): auto여도 평탄화(1.3). 평탄화 해상도가 실사 기준(100ppi) 미만이면 보류"""
    job = ai_job(fx, source={'type': 'ai', 'path': trans_ai}, size={'w_mm': 1800})
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    rc, out, meta, folder = run_render(job, tmp_path / 'a', env={'DS_PDFX': 'auto'})
    assert rc == 0, out
    assert meta['pdfx_mode'] == 'x1a' and meta['transparency'] == 'flattened' and _head(_pdf(folder, meta)) == b'%PDF-1.3'
    assert 250 < meta['flattened_ppi'] < 300 and pf(meta, '평탄화 해상도')['result'] == 'ok'
    rc, out, meta, folder = run_render(job, tmp_path / 'b', env={'DS_PDFX': 'auto', 'DS_FLATTEN_MAX_PX': '2000'})
    assert rc == 2 and meta['status'] == 'hold' and pf(meta, '평탄화 해상도')['result'] == 'fail', out


@needs_render
def test_compat_trap_x4_with_13_still_keeps_transparency(trans_ai, fx, tmp_path):
    """D26 5번 함정: 예전에는 x4인데 DS_PDF_COMPAT=1.3이면 Ghostscript가 그대로 평탄화했다. 이제 x4는 1.6을 코드가 정한다."""
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': trans_ai}), tmp_path,
                                       env={'DS_PDFX': 'x4', 'DS_PDF_COMPAT': '1.3'})
    assert rc == 0, out
    assert _head(_pdf(folder, meta)) == b'%PDF-1.6' and meta['transparency'] == 'kept' and n_images(_pdf(folder, meta)) == 0


@needs_render
def test_catalog_override_per_product(trans_ai, fx, tmp_path):
    """카탈로그 상품별 pdfx(작업기가 source.pdfx로 넘김)가 서버 설정보다 우선. 모르는 값은 실패"""
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir()
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': trans_ai, 'pdfx': 'x4'}), tmp_path / 'a',
                                       env={'DS_PDFX': 'x1a'})
    assert rc == 0 and meta['transparency'] == 'kept' and meta['pdfx_setting'] == 'x4', out
    rc, out, meta, folder = run_render(ai_job(fx, source={'type': 'ai', 'path': trans_ai, 'pdfx': 'x9'}), tmp_path / 'b')
    assert rc == 2 and meta['status'] == 'fail' and '상품별 PDF 규격' in meta['error']


# ------------------------------------------------------------ 합성 PSD(투명 글자): auto는 늘 평탄화
@needs_render
@pytest.mark.parametrize('setting,compat,ver,transp', [
    ('auto', None, b'%PDF-1.3', 'flattened'),
    ('auto', '1.6', b'%PDF-1.3', 'flattened'),        # 함정: 1.6으로 설정돼 있어도 PSD는 평탄화
    ('x4', '1.3', b'%PDF-1.6', 'kept'),
])
def test_psd_modes(trans_psd, fx, tmp_path, setting, compat, ver, transp):
    require_chromium()
    job = psd_job(fx, source={'type': 'psd', 'path': trans_psd})
    job['edits']['images'] = []
    rc, out, meta, folder = run_render(job, tmp_path, env={'DS_PDFX': setting, 'DS_PDF_COMPAT': compat})
    assert rc == 0, out
    pdf = _pdf(folder, meta)
    assert _head(pdf) == ver and meta['transparency'] == transp and pdf_fonts_of(pdf) == []
    assert meta['pdfx'].startswith('x1a-조건충족' if transp == 'flattened' else 'x4-조건충족')
