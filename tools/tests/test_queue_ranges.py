"""접수 범위 = 렌더 범위 (wave2-R "다른 파일에 필요한 변경" 3번, A10).

대기열 접수(POST /api/jobs)가 valid_spec 뒤에 ds_spec.validate + ds_spec.check_page_limit를 같은 ds_config 값으로 불러,
렌더(render_job.py)·작업기에서 반드시 실패할 명세를 400으로 돌려보낸다.
  - 도련: 0 ~ bleed_max_mm(기본 3). 전에는 대기열이 0~10을 받아 4~10mm는 렌더에서 실패했다.
  - 크기: 원본(카탈로그 trim_mm)의 10%~2000%, 긴 변 10,000mm, PDF 한 페이지 5,000mm(도련·재단선 여백 포함).
  - 설정을 바꾸면(DS_BLEED_MAX_MM 등) 접수와 렌더가 함께 바뀐다(같은 ds_config).
"""
import importlib.util, json
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

import ds_config, ds_spec  # noqa: E402  (conftest가 tools를 경로에 넣음)


def spec(pid='P1', **kw):
    d = {'product_id': pid, 'edits': {'texts': [{'name': '텍스트 2', 'text': '안녕'}]}}
    d.update(kw)
    return d


@pytest.fixture
def plain(tmp_path):
    s = L.QServer(tmp_path, DS_MAX_ACTIVE=10000)
    yield s
    s.stop()


@pytest.fixture
def catsrv(tmp_path):
    cat = {'BAN': {'trim_mm': [180.0, 30.0], 'editable': {'texts': ['텍스트 2'], 'images': []}},
           'BIG': {'trim_mm': [1000.0, 200.0], 'editable': {'texts': ['텍스트 2'], 'images': []}},
           'WIDE': {'trim_mm': [4998.0, 100.0], 'editable': {'texts': ['텍스트 2'], 'images': []}},
           'DEF5': {'trim_mm': [100.0, 100.0], 'bleed_default_mm': 5, 'editable': {'texts': ['텍스트 2'], 'images': []}},
           'NOTRIM': {'editable': {'texts': ['텍스트 2'], 'images': []}}}
    p = tmp_path / 'public_catalog.json'
    p.write_text(json.dumps(cat), 'utf8')
    s = L.QServer(tmp_path, DS_CATALOG_PUBLIC=p, DS_MAX_ACTIVE=10000)
    s.cat = cat
    yield s
    s.stop()


def code(srv, d):
    r = srv.login('1001').submit(d)
    return r.status, (r.json() or {})


def test_bleed_range_matches_render_without_catalog(plain):
    mx = ds_config.load({})['bleed_max_mm']
    assert mx == 3
    assert code(plain, spec(print={'bleed_mm': mx}))[0] == 201
    for b in (3.01, 4, 10):              # 전에는 0~10 모두 접수 -> 렌더에서 실패
        st, j = code(plain, spec(print={'bleed_mm': b}))
        assert st == 400 and '도련' in j['error'], (b, j)
        assert j.get('code') == 'spec_range'
    # 렌더의 규칙과 같은지: ds_spec.print_options가 같은 값을 거부
    with pytest.raises(ds_spec.SpecError):
        ds_spec.print_options({'bleed_mm': 4}, ds_config.load({}))


def test_page_limit_without_catalog(plain):
    """원본 크기를 몰라도 가로 + 도련·여백이 한 페이지 한도(5000mm)를 넘으면 400"""
    assert code(plain, spec(size={'w_mm': 4994}, print={'bleed_mm': 3}))[0] == 201        # 4994+6 = 5000
    st, j = code(plain, spec(size={'w_mm': 4995}, print={'bleed_mm': 3}))
    assert st == 400 and '5000' in j['error']
    st, j = code(plain, spec(size={'w_mm': 4991}, print={'bleed_mm': 0, 'marks': True}))   # 재단선 여백 5mm x 2 -> 5001
    assert st == 400
    assert code(plain, spec(size={'w_mm': 10001}))[0] == 400                               # 긴 변 한도
    assert code(plain, spec(size={'w_mm': 60000}))[0] == 400


def test_size_range_with_catalog(catsrv):
    ok = lambda d: code(catsrv, d)[0] == 201
    assert ok(spec('BAN', size={'w_mm': 1800}, print={'bleed_mm': 3}))
    assert ok(spec('BAN', size={'w_mm': 18}))                    # 10%
    assert ok(spec('BAN', size={'w_mm': 3600}))                  # 2000%
    st, j = code(catsrv, spec('BAN', size={'w_mm': 17.9}))
    assert st == 400 and '범위' in j['error']
    assert code(catsrv, spec('BAN', size={'w_mm': 3601}))[0] == 400
    # 600%: 긴 변 6000mm는 D12 한도(10000) 안이지만 PDF 한 페이지(5000) 밖 -> check_page_limit로 400
    st, j = code(catsrv, spec('BIG', size={'w_mm': 6000}))
    assert st == 400 and 'PDF 한 페이지' in j['error']
    assert ok(spec('BIG', size={'w_mm': 4994}, print={'bleed_mm': 3}))
    assert code(catsrv, spec('BIG', size={'w_mm': 4994}, print={'bleed_mm': 3, 'marks': True}))[0] == 400
    # 크기를 고르지 않아도 원본 + 도련이 한 페이지를 넘으면 400
    assert ok(spec('WIDE', print={'bleed_mm': 1}))
    assert code(catsrv, spec('WIDE', print={'bleed_mm': 3}))[0] == 400
    # 원본 크기를 모르는 상품: 가로만으로 확인
    assert ok(spec('NOTRIM', size={'w_mm': 3000}))
    assert code(catsrv, spec('NOTRIM', size={'w_mm': 5001}))[0] == 400


def test_queue_matches_ds_spec_decisions(catsrv):
    """여러 값에서 대기열 판정 = ds_spec.validate + check_page_limit 판정 (같은 함수·같은 설정)"""
    cfg = ds_config.load({})
    cases = []
    for pid in ('BAN', 'BIG', 'WIDE'):
        for w in (None, 10, 17, 18, 500, 1800, 3600, 3700, 4994, 4999, 6000, 9000):
            for b in (0, 1, 3, 4):
                for marks in (False, True):
                    d = spec(pid, print={'bleed_mm': b, 'marks': marks})
                    if w is not None:
                        d['size'] = {'w_mm': w}
                    cases.append(d)
    m = catsrv.login('1001')
    mism = []
    for d in cases[::3]:
        try:
            n = ds_spec.validate(d, catsrv.cat, cfg)
            ds_spec.check_page_limit(n, catsrv.cat, cfg)
            want = 201
        except ds_spec.SpecError:
            want = 400
        got = m.submit(d).status
        if got != want:
            mism.append((d, got, want))
    assert not mism, mism[:3]


def test_catalog_default_bleed_over_max_is_clamped_like_render(catsrv):
    """카탈로그의 bleed_default_mm가 한도 밖이면 ds_spec처럼 0으로 본다(접수 거부가 아니라)"""
    assert code(catsrv, spec('DEF5'))[0] == 201


def test_config_change_moves_both(tmp_path):
    """DS_BLEED_MAX_MM·DS_PAGE_MAX_MM을 바꾸면 접수 범위도 같이 바뀐다(렌더와 같은 ds_config)"""
    s = L.QServer(tmp_path, DS_BLEED_MAX_MM=5, DS_PAGE_MAX_MM=3000, DS_MAX_ACTIVE=10000)
    try:
        assert code(s, spec(print={'bleed_mm': 5}))[0] == 201
        assert code(s, spec(print={'bleed_mm': 5.5}))[0] == 400
        assert code(s, spec(size={'w_mm': 2990}, print={'bleed_mm': 5}))[0] == 201
        assert code(s, spec(size={'w_mm': 2991}, print={'bleed_mm': 5}))[0] == 400
    finally:
        s.stop()


def test_design_and_terms_format_like_worker(plain):
    """작업기가 다시 검증할 때(ds_spec.validate) 거부될 형식은 접수에서 400 (실패 작업을 만들지 않음)"""
    assert code(plain, spec(design_id='D' + 'AB' * 12, terms_version='draft-0'))[0] == 201
    assert code(plain, spec(design_id='D1'))[0] == 400
    assert code(plain, spec(terms_version='약관'))[0] == 400
