"""A03: 설정과 인쇄 프로파일 분리 — 인쇄 사양은 서버 설정에서만, 회원 입력은 bleed_mm·marks만"""
import os

import pytest

import ds_config
from conftest import ai_job, needs_render, run_render

GS_CMYK_ICC = '/usr/share/color/icc/ghostscript/default_cmyk.icc'


def test_defaults():
    cfg = ds_config.load({})
    assert cfg['max_tac'] == 300 and cfg['min_ppi'] == 250 and cfg['icc'] is None
    assert cfg['outline_text'] is True and cfg['bleed_max_mm'] == 3.0
    assert set(ds_config.print_profile(cfg)) == {'print_profile', 'max_tac', 'min_ppi', 'icc', 'outline_text', 'pdf_compat'}


def test_env_override_and_types():
    cfg = ds_config.load({'DS_MAX_TAC': '320', 'DS_ICC': '/srv/icc/x.icc', 'DS_OUTLINE_TEXT': 'off', 'DS_BLEED_MAX_MM': '2.5'})
    assert cfg['max_tac'] == 320 and cfg['icc'] == '/srv/icc/x.icc'
    assert cfg['outline_text'] is False and cfg['bleed_max_mm'] == 2.5


@pytest.mark.parametrize('env', [{'DS_MAX_TAC': 'abc'}, {'DS_OUTLINE_TEXT': 'maybe'}, {'DS_BLEED_MAX_MM': 'nan'},
                                 {'DS_MAX_TAC': '0'}, {'DS_BLEED_MAX_MM': '50'}])
def test_bad_env_is_error_not_silent(env):
    with pytest.raises(ds_config.ConfigError):
        ds_config.load(env)


def test_readme_table_lists_every_key():
    t = ds_config.markdown_table()
    for k in ds_config.DEFAULTS:
        assert 'DS_' + k.upper() in t


@needs_render
def test_member_print_spec_is_ignored(fx, tmp_path):
    """명세에 max_tac 999, icc /etc/passwd, min_ppi 1을 넣어도 무시되고 meta에 설정값이 기록된다"""
    if not os.path.exists(GS_CMYK_ICC):
        pytest.skip('Ghostscript 기본 CMYK ICC 없음: %s' % GS_CMYK_ICC)
    job = ai_job(fx, print={'bleed_mm': 0, 'max_tac': 999, 'icc': '/etc/passwd', 'min_ppi': 1})
    rc, out, meta, folder = run_render(job, tmp_path, env={'DS_ICC': GS_CMYK_ICC})
    assert rc == 0, out
    pr = meta['profile']
    assert (pr['max_tac'], pr['icc'], pr['min_ppi']) == (300, GS_CMYK_ICC, 250)
    assert meta['print_ignored'] == ['icc', 'max_tac', 'min_ppi']
    tac = [p for p in meta['preflight'] if p['item'] == '잉크 총량(TAC)'][0]
    assert '한도 300%' in tac['detail']
    assert '/etc/passwd' not in open(os.path.join(folder, 'job.json'), encoding='utf8').read()


@needs_render
@pytest.mark.parametrize('pr', [{'bleed_mm': 5}, {'bleed_mm': -1}, {'bleed_mm': '3'}, {'bleed_mm': True}, {'marks': 'yes'}])
def test_member_print_values_checked(fx, tmp_path, pr):
    rc, out, meta, folder = run_render(ai_job(fx, print=pr), tmp_path)
    assert rc == 2 and meta['status'] == 'fail' and 'SpecError' in meta['error']
    assert not os.path.exists(os.path.join(folder, 'print.pdf'))


@needs_render
def test_bad_config_fails_clearly(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_MAX_TAC': 'lots'})
    assert rc == 2 and meta['status'] == 'fail' and 'ConfigError' in meta['error']
