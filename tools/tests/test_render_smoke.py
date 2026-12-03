"""A01: 저장소 정리와 시험 틀 — 합성 파일 생성, AI·PSD 렌더 종료 코드 0과 status == ready"""
import os, shutil, subprocess

import pytest

from conftest import REPO, ai_job, needs_render, psd_job, require_chromium, run_render


def test_git_has_no_pycache():
    if not shutil.which('git') or not os.path.isdir(os.path.join(REPO, '.git')):
        pytest.skip('git 저장소가 아님')
    out = subprocess.run(['git', 'ls-files'], cwd=REPO, stdout=subprocess.PIPE).stdout.decode('utf8', 'replace')
    assert [l for l in out.splitlines() if '__pycache__' in l] == []


def test_fixtures_made(fx):
    with open(fx['ai'], 'rb') as f:
        assert f.read(5) == b'%PDF-'                 # PDF 호환 AI 대용
    assert fx['ai'].endswith('.ai')
    import ai_to_ds
    data, info = ai_to_ds.convert(fx['ai'], 4.0)
    texts = [l for l in data['layers'] if l['kind'] == 'text']
    assert [t['text'] for t in texts] == ['차 한잔의 여유', 'TEA HOUSE']   # 글자 2줄(한글 포함)
    assert all(len(t['cmyk']) == 4 for t in texts)                         # CMYK
    assert info['segs'] == 2
    from psd_tools import PSDImage
    kinds = sorted(l.kind for l in PSDImage.open(fx['psd']).descendants())
    assert 'pixel' in kinds
    assert fx['psd_has_text'] and 'type' in kinds          # 글자 레이어 1개 + 그림 레이어


@needs_render
def test_render_ai_ready(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path)
    assert rc == 0, out
    assert meta['status'] == 'ready'
    assert os.path.exists(os.path.join(folder, 'print.pdf'))


@needs_render
def test_render_psd_ready(fx, tmp_path):
    require_chromium()
    rc, out, meta, folder = run_render(psd_job(fx), tmp_path)
    assert rc == 0, out
    assert meta['status'] == 'ready'
    assert os.path.exists(os.path.join(folder, 'print.pdf'))


@needs_render
def test_old_example_job_format_still_works(fx, tmp_path):
    """tools/examples/job_ai.json 형식(J… 번호, print에 max_tac 등)이 그대로 돌아간다"""
    job = {'job_id': 'J20261203-000001', 'source': {'type': 'ai', 'path': fx['ai']},
           'edits': {'texts': [{'name': '텍스트 2', 'text': 'TEA TIME'}]},
           'print': {'bleed_mm': 0, 'max_tac': 300, 'min_ppi': 250, 'icc': None}}
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 0, out
    assert meta['job_id'] == 'J20261203-000001' and meta['status'] == 'ready'
    assert folder.endswith('J20261203-000001')
