"""A40 작업기 쪽: 대기열이 "kind":"preview"를 주면 render_job --preview로 PNG를 만들어 미리보기 API로 올린다(가짜 대기열).
그리고 카탈로그의 render·text_align·pdfx를 렌더 명세 source로 넘기는 것(wave4-R 남은 것 1번).

계약(docs/notes/wave5-R.md): POST /api/worker/<id>/preview_meta (JSON) → PUT /api/worker/<id>/preview (image/png, X-Content-SHA256).
실패는 지금처럼 POST /api/worker/<id>/fail {"error","hold":false}. PDF·결과 폴더는 만들지 않는다.
"""
import json, os
from pathlib import Path

import pytest

import ds_spec
from conftest import needs_render
from test_worker_flow import DW, env, job  # noqa: F401  (env는 pytest 준비물)

PV = 'PV-20261203-0123456789AB'


def pjob(**kw):
    d = job(PV, kind='preview')
    d.update(kw)
    return d


def year_dirs(out):
    return [n for n in os.listdir(out) if n.isdigit()] if os.path.isdir(out) else []


# ------------------------------------------------------------ 스텁 렌더로 흐름
def test_preview_flow_uploads_meta_then_png(env):
    fq = env.fq([pjob()])
    assert env.worker(fq).run(once=True) == 0
    assert env.renders() == 1 and fq.fails == [] and fq.uploads == [] and fq.metas == []     # 발급 경로는 쓰지 않음
    (pid, m), = fq.preview_metas
    pv, = fq.previews
    assert pid == PV and pv['id'] == PV and pv['ctype'] == 'image/png' and pv['head'] == ds_spec.PNG_MAGIC
    assert m['sha256'] == pv['sha'] == pv['sha_hdr']
    # 명세 해시: 대기열이 같은 함수(ds_spec.spec_hash)로 발급 요청과 비교한다
    cat = json.loads(Path(env.catalog).read_text(encoding='utf8'))
    spec = {k: pjob()[k] for k in ds_spec.TOP_KEYS if k in pjob()}
    assert m['spec_sha256'] == ds_spec.spec_hash(ds_spec.validate(spec, cat))
    assert m['overlaps'][0]['name'] == '텍스트 2' and m['overlaps'][0]['box_px'] == [1.0, 2.0, 30.0, 10.0]
    assert '/원본/비밀' not in json.dumps(m, ensure_ascii=False)                       # 로컬 경로는 보내지 않음
    assert 'preview_png' not in m and m['png_w'] == 120
    # 순서: 정보 먼저, 그림 다음
    posts = [c for c in fq.calls if 'preview' in c[1]]
    assert posts == [('POST', '/api/worker/%s/preview_meta' % PV), ('PUT', '/api/worker/%s/preview' % PV)]
    assert year_dirs(env.out) == [] and env.leftovers() == []                           # 결과 폴더·임시 폴더 없음


def test_preview_spec_error_fails_without_render(env):
    fq = env.fq([pjob(edits={'texts': [{'name': '없는 칸', 'text': 'x'}]}, product_id='P2')])
    env.worker(fq).run(once=True)
    assert env.renders() == 0 and fq.previews == []
    assert len(fq.fails) == 1 and fq.fails[0][0] == PV and fq.fails[0][1]['hold'] is False
    assert fq.fails[0][1]['error'].startswith('미리보기 실패: 명세 오류')


def test_preview_spec_hash_mismatch_refused(env):
    fq = env.fq([pjob(spec_sha256='0' * 64)])
    env.worker(fq).run(once=True)
    assert env.renders() == 0 and fq.previews == [] and '명세 해시' in fq.fails[0][1]['error']


def test_preview_transient_retries_quickly_then_fails(env, monkeypatch):
    monkeypatch.setenv('STUB_MODE', 'crash')
    fq = env.fq([pjob()])
    w = env.worker(fq)
    w.run(once=True)
    assert env.renders() == 2 and fq.previews == []                  # 1회 + 즉시 재시도 1회(기다리지 않음)
    assert '비정상 종료(메모리 부족 가능)' in fq.fails[0][1]['error'] and fq.fails[0][1]['hold'] is False
    monkeypatch.setenv('STUB_MODE', 'fail')                          # 재시도 없는 실패
    fq2 = env.fq([pjob(id='PV-20261203-00000000000B')])
    env.worker(fq2).run(once=True)
    assert env.renders() == 3 and len(fq2.fails) == 1


def test_preview_server_without_api_fails_permanently(env):
    fq = env.fq([pjob()])
    fq.preview_codes['meta'] = 404
    env.worker(fq).run(once=True)
    assert env.renders() == 1 and fq.previews == [] and '지원하지 않습니다' in fq.fails[0][1]['error']


def test_preview_lease_lost_on_409_uploads_nothing(env):
    fq = env.fq([pjob()])
    fq.preview_codes['meta'] = 409
    assert env.worker(fq).process(pjob()) == 'lost'
    assert fq.previews == [] and fq.fails == []


# ------------------------------------------------------------ 카탈로그 → 렌더 명세 source
def test_catalog_render_info_passed_to_source(env):
    cat = json.loads(Path(env.catalog).read_text(encoding='utf8'))
    cat['P2'].update(render='flat', text_align={'title': 'center', 'x': 'middle', 'y': 'right'}, pdfx='auto')
    cat['P3'] = dict(cat['P2'], pdfx='zz', text_align='left')
    Path(env.catalog).write_text(json.dumps(cat, ensure_ascii=False), encoding='utf8')
    fq = env.fq([job(pid='P2', edits={'texts': [{'name': 'title', 'text': '여름'}]})])
    env.worker(fq).run(once=True)
    src = env.last()['source']
    assert src['render'] == 'flat' and src['text_align'] == {'title': 'center', 'y': 'right'} and src['pdfx'] == 'auto'
    fq = env.fq([job('DS-20261203-0000000000D3', pid='P3', edits={'texts': [{'name': 'title', 'text': '여름'}]})])
    env.worker(fq).run(once=True)
    src = env.last()['source']
    assert 'pdfx' not in src and 'text_align' not in src             # 형식이 틀린 값은 넘기지 않음


# ------------------------------------------------------------ 실제 render_job으로 끝까지
@needs_render
def test_preview_with_real_render(env, fx, monkeypatch):
    cat = {'P1': {'primary': 'ai', 'sources': {'ai': {'path': fx['ai']}}, 'trim_mm': [180, 30],
                  'editable': {'texts': ['텍스트 1', '텍스트 2'], 'images': []},
                  'text_fields': {'텍스트 1': {'align': 'left', 'max_chars': 30}}, 'text_align': {'텍스트 1': 'left'}}}
    Path(env.catalog).write_text(json.dumps(cat, ensure_ascii=False), encoding='utf8')
    fq = env.fq([pjob(edits={'texts': [{'name': '텍스트 1', 'text': '아주 긴 커피 한잔의 여유 그리고 케이크'}]})])
    w = env.worker(fq, render=None)
    w.run(once=True)
    assert fq.fails == [], fq.fails
    (pid, m), = fq.preview_metas
    assert max(m['png_w'], m['png_h']) <= 1200 and m['sha256'] == fq.previews[0]['sha']
    assert [o['reason'] for o in m['overlaps']] == ['overflow'] and m['overlaps'][0]['name'] == '텍스트 1'
    assert any(b.startswith('글자 넘침') for b in m['blocking'])
    assert year_dirs(env.out) == [] and env.leftovers() == []
    # 글자 수 한도(text_fields.max_chars)는 접수 검증에서 막힌다
    fq2 = env.fq([pjob(id='PV-20261203-0000000000AA', edits={'texts': [{'name': '텍스트 1', 'text': '가' * 31}]})])
    env.worker(fq2, render=None).run(once=True)
    assert fq2.previews == [] and '30자까지' in fq2.fails[0][1]['error']
