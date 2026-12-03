"""A38(D29): ICC 프로파일 해시 고정. 렌더는 DS_ICC_SHA256과 파일이 다르거나, 운영(DS_ICC_DEV 없음)인데 고정이 없거나,
Ghostscript 기본(시험용) 프로파일이면 PDF를 만들지 않고 재시도 없는 실패로 끝낸다. meta.json에 프로파일 이름·해시를 남긴다."""
import hashlib, os
from pathlib import Path

import pytest

from conftest import GS_CMYK_ICC, ai_job, needs_render, run_render

needs_icc = pytest.mark.skipif(not os.path.exists(GS_CMYK_ICC), reason='Ghostscript 기본 CMYK ICC 없음')


def prod_icc(tmp_path):
    """설명의 'Artifex'를 바꾼 사본: 시험용 표식이 없는 '운영용 같은' CMYK 프로파일"""
    p = tmp_path / 'printer_CMYK.icc'
    p.write_bytes(Path(GS_CMYK_ICC).read_bytes().replace(b'Artifex', b'TestPrn'))
    return str(p), hashlib.sha256(p.read_bytes()).hexdigest()


@needs_render
@needs_icc
def test_pinned_icc_renders_and_records_hash(fx, tmp_path):
    icc, sha = prod_icc(tmp_path)
    # 운영 설정(DS_ICC_DEV 없음)이면 DS_FONT_LICENSE_STRICT=auto가 1이 되어 미확인 글꼴 편집이 보류된다(D39, A48) — 여기서는 ICC만 본다
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_ICC': icc, 'DS_ICC_SHA256': sha, 'DS_ICC_DEV': None,
                                                                 'DS_FONT_LICENSE_STRICT': '0'})
    assert rc == 0, out
    assert meta['icc_sha256'] == sha and meta['icc_pinned'] is True and meta['icc_profile'].startswith('TestPrn')
    assert meta['render_profile']['icc_sha256'] == sha


@needs_render
@needs_icc
@pytest.mark.parametrize('case', ['wrong_hash', 'unpinned_prod', 'gs_profile_no_dev', 'gs_profile_pinned_no_dev', 'wrong_hash_dev'])
def test_icc_pin_refusals(fx, tmp_path, case):
    icc, sha = prod_icc(tmp_path)
    gs_sha = hashlib.sha256(Path(GS_CMYK_ICC).read_bytes()).hexdigest()
    env, msg = {
        'wrong_hash': ({'DS_ICC': icc, 'DS_ICC_SHA256': 'f' * 64, 'DS_ICC_DEV': None}, 'DS_ICC_SHA256과 다릅니다'),
        'unpinned_prod': ({'DS_ICC': icc, 'DS_ICC_SHA256': None, 'DS_ICC_DEV': None}, 'DS_ICC_SHA256이 설정되지 않았습니다'),
        'gs_profile_no_dev': ({'DS_ICC': GS_CMYK_ICC, 'DS_ICC_SHA256': None, 'DS_ICC_DEV': None}, 'Ghostscript 기본(시험용)'),
        'gs_profile_pinned_no_dev': ({'DS_ICC': GS_CMYK_ICC, 'DS_ICC_SHA256': gs_sha, 'DS_ICC_DEV': '0'}, 'Ghostscript 기본(시험용)'),
        'wrong_hash_dev': ({'DS_ICC': GS_CMYK_ICC, 'DS_ICC_SHA256': '0' * 64, 'DS_ICC_DEV': '1'}, 'DS_ICC_SHA256과 다릅니다'),
    }[case]
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env=env, args=('--result-json', str(tmp_path / 'r.json')))
    assert rc == 2 and meta['status'] == 'fail' and msg in meta['error'], out
    assert meta['retryable'] is False
    assert not os.path.exists(os.path.join(folder, 'print.pdf')) and not os.path.exists(os.path.join(folder, 'print_HOLD.pdf'))


@needs_render
@needs_icc
def test_dev_mode_allows_unpinned_test_profile(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_ICC': GS_CMYK_ICC, 'DS_ICC_SHA256': None, 'DS_ICC_DEV': '1'})
    assert rc == 0, out
    assert meta['icc_pinned'] is False and len(meta['icc_sha256']) == 64
    assert not any('ICC' in w for w in meta['warnings'])          # 회원에게 보이는 경고에는 넣지 않는다(개발 표시는 meta에만)


@needs_render
def test_allow_no_icc_needs_dev_flag(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_ICC': None, 'DS_ALLOW_NO_ICC': '1', 'DS_ICC_DEV': None})
    assert rc == 2 and 'DS_ICC_DEV' in meta['error'], out
