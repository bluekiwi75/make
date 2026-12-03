"""A05~A10·A19 설정 값: 기본값(DECISIONS 잠정 결정)과 잘못된 값 거부"""
import pytest

import ds_config


def test_new_defaults():
    c = ds_config.load({})
    assert c['pdfx'] == 'x1a' and c['pdf_compat'] == '1.3' and c['allow_no_icc'] is False      # D01
    assert c['icc_intent'] == 'relative' and c['icc_bpc'] is True                                 # D02
    assert c['black_rgb_max'] == 0                                                                # D07
    assert (c['min_ppi'], c['min_ppi_large'], c['large_long_mm']) == (250, 100, 1000.0)           # D12
    assert c['page_max_mm'] == 5000.0
    assert (c['marks_slug_mm'], c['marks_line_pt'], c['marks_text_pt']) == (5.0, 0.25, 6.0)       # D04
    assert c['render_max_mem_mb'] == 16384 and c['max_output_mb'] == 500.0 and c['chromium_sandbox'] == 'auto'
    p = ds_config.render_profile(c)
    assert set(ds_config.print_profile(c)) < set(p) and p['pdfx'] == 'x1a'


@pytest.mark.parametrize('env', [{'DS_PDFX': 'x3'}, {'DS_PDF_COMPAT': '1.6'}, {'DS_ICC_INTENT': 'best'},
                                 {'DS_CHROMIUM_SANDBOX': 'maybe'}, {'DS_BLACK_RGB_MAX': '300'}, {'DS_BLACK_RGB_MAX': '-2'},
                                 {'DS_FLATTEN_PPI': '0'}, {'DS_MARKS_GAP_MM': '6'}, {'DS_RENDER_TIMEOUT': '0'},
                                 {'DS_TEXT_MIN_SCALE_PCT': '5'}, {'DS_MAX_OUTPUT_MB': 'big'}])
def test_bad_values_rejected(env):
    with pytest.raises(ds_config.ConfigError):
        ds_config.load(env)


def test_x4_allows_newer_pdf():
    c = ds_config.load({'DS_PDFX': 'x4', 'DS_PDF_COMPAT': '1.6'})
    assert c['pdfx'] == 'x4' and c['pdf_compat'] == '1.6'
