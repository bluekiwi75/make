"""대기열 기본 흐름(새 인증 방식): 접수 -> 작업기 가져감 -> 업로드 -> 다운로드 -> 만료, 입력 검증, 경로 조작, 오류 처리."""
import hashlib, importlib.util, json, re, sqlite3, sys, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)


@pytest.fixture
def srv(tmp_path):
    s = L.QServer(tmp_path, DS_MAX_DL=2)
    yield s
    s.stop()


def test_full_flow_with_cookie(srv):
    a = srv.login('1001')
    r = a.submit()
    assert r.status == 201
    jid = r.json()['id']
    assert re.match(r'^DS-\d{8}-[0-9A-F]{12}$', jid)          # Q11: 작업번호 48비트
    st = a.status(jid).json()
    assert st['status'] == 'queued' and st['ahead'] == 0
    job = srv.claim()
    assert job['id'] == jid and job['product_id'] == 'P1' and job['edits']['texts'][0]['text'] == '안녕'
    assert srv.req('POST', '/api/worker/claim', b'', srv.worker()).status == 204
    assert a.status(jid).json()['status'] == 'rendering'
    pdf = L.fake_pdf(50_000)
    meta = {'sha256': hashlib.sha256(pdf).hexdigest(), 'warnings': ['x'], 'trim_mm': [90, 50]}
    r = srv.req('POST', '/api/worker/%s/meta' % jid, json.dumps(meta).encode(), srv.worker(**{'Content-Type': 'application/json'}))
    assert r.status == 200
    r = srv.upload(jid, pdf)
    assert r.status == 200 and r.json()['sha256'] == meta['sha256']
    st = a.status(jid).json()
    assert st['status'] == 'ready' and st['download_url'].startswith('/d/')
    url = st['download_url']
    # 브라우저처럼: 쿠키만, X-User 없음. GET·HEAD는 확인 화면이라 횟수 불변 (A16: 파일은 POST로만)
    h = srv.req('HEAD', url, headers=a.h())
    assert h.status == 200 and h.body == b'' and h.header('Content-Type').startswith('text/html')
    g = srv.req('GET', url, headers=a.h())
    assert g.status == 200 and not g.body.startswith(b'%PDF')
    assert a.status(jid).json()['downloads'] == 0
    r = a.download(url)
    assert r.status == 200 and r.body == pdf
    assert r.header('Content-Type') == 'application/pdf'
    assert r.header('Cache-Control') == 'no-store' and r.header('X-Content-Type-Options') == 'nosniff'
    assert r.header('X-Content-SHA256') == meta['sha256']
    st = a.status(jid).json()
    assert st['status'] == 'downloaded' and st['downloads'] == 1
    assert a.download(url).status == 200
    r = a.download(url)
    assert r.status == 429                                       # DS_MAX_DL=2
    # 로그인 없이(쿠키 없음) 링크만으로는 받지 못함
    assert srv.req('GET', url).status == 401


def test_expiry_removes_file(tmp_path):
    s = L.QServer(tmp_path, DS_TTL_SEC=1, DS_SWEEP_SEC=0.3)
    try:
        a = s.login('1001')
        jid, url = s.ready_job(a)
        files = list((s.data / 'files').glob('*.pdf'))
        assert len(files) == 1
        time.sleep(2.0)
        assert a.status(jid).json()['status'] == 'expired'
        assert s.req('GET', url, headers=a.h()).status == 410
        assert not files[0].exists()
    finally:
        s.stop()


def test_sweep_not_per_request(tmp_path):
    """만료 정리는 요청마다가 아니라 주기적으로. 그 사이에도 만료 판단은 정확해야 한다."""
    s = L.QServer(tmp_path, DS_TTL_SEC=1, DS_SWEEP_SEC=3600)
    try:
        a = s.login('1001')
        jid, url = s.ready_job(a)
        time.sleep(1.5)
        assert a.status(jid).json()['status'] == 'expired'       # 응답은 만료로 보임
        assert s.req('GET', url, headers=a.h()).status == 410
        con = sqlite3.connect(s.data / 'queue.sqlite')
        assert con.execute('SELECT status FROM jobs WHERE id=?', (jid,)).fetchone()[0] == 'ready'   # 정리는 아직 안 돔
        assert con.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
        con.close()
    finally:
        s.stop()


def test_old_xmeta_upload_still_accepted(srv):
    import base64
    a = srv.login('1001')
    jid = a.submit().json()['id']
    srv.claim()
    pdf = L.fake_pdf()
    m = base64.b64encode(json.dumps({'sha256': hashlib.sha256(pdf).hexdigest(), 'warnings': []}).encode()).decode()
    r = srv.req('PUT', '/api/worker/%s/result' % jid, pdf, srv.worker(**{'X-Meta': m}))
    assert r.status == 200
    bad = base64.b64encode(json.dumps({'sha256': '0' * 64}).encode()).decode()
    jid2 = a.submit().json()['id']
    srv.claim()
    assert srv.req('PUT', '/api/worker/%s/result' % jid2, pdf, srv.worker(**{'X-Meta': bad})).status == 400


def test_upload_rejects_non_pdf_and_bad_hash(srv):
    a = srv.login('1001')
    jid = a.submit().json()['id']
    srv.claim()
    assert srv.req('PUT', '/api/worker/%s/result' % jid, b'<html>' * 100, srv.worker()).status == 400
    pdf = L.fake_pdf()
    assert srv.req('PUT', '/api/worker/%s/result' % jid, pdf, srv.worker(**{'X-Content-SHA256': 'ab' * 32})).status == 400
    assert a.status(jid).json()['status'] == 'rendering'
    assert srv.part_files() == []
    assert srv.upload(jid, pdf).status == 200
    assert srv.upload(jid, pdf).status == 409                     # 이미 ready


BAD_SPECS = [
    {},
    {'product_id': '../../etc/passwd'},
    {'product_id': 'P1/../x'},
    {'product_id': 'P' * 41},
    {'product_id': 'P1', 'source': {'path': '/etc/passwd'}},          # 모르는 최상위 키
    {'product_id': 'P1', 'edits': {'texts': [], 'path': '/x'}},        # edits 안 모르는 키
    {'product_id': 'P1', 'edits': {'texts': [{'name': 'a', 'text': 'b', 'file': '/etc/passwd'}]}},
    {'product_id': 'P1', 'edits': {'texts': [{'name': 'n' * 101, 'text': 'b'}]}},
    {'product_id': 'P1', 'edits': {'texts': [{'name': '', 'text': 'b'}]}},
    {'product_id': 'P1', 'edits': {'texts': [{'name': 'a', 'text': 'x' * 201}]}},
    {'product_id': 'P1', 'edits': {'texts': [{'name': 'a', 'text': 'bad\x00null'}]}},
    {'product_id': 'P1', 'edits': {'texts': [{'name': 'a\nb', 'text': 'ok'}]}},
    {'product_id': 'P1', 'edits': {'texts': [{'name': 'a', 'text': 'b'}] * 51}},
    {'product_id': 'P1', 'edits': {'images': [{'name': 'L', 'file': '/etc/passwd'}]}},
    {'product_id': 'P1', 'print': {'bleed_mm': True}},
    {'product_id': 'P1', 'print': {'bleed_mm': 11}},
    {'product_id': 'P1', 'print': {'icc': '/etc/x.icc'}},
    {'product_id': 'P1', 'size': {'w_mm': -5}},
    {'product_id': 'P1', 'spec_version': 9},
]


@pytest.mark.parametrize('spec', BAD_SPECS)
def test_spec_validation_rejects(srv, spec):
    a = srv.login('1001')
    r = a.submit(spec)
    assert r.status == 400, (spec, r.body)
    assert 'error' in r.json()


def test_spec_validation_accepts_v1(srv):
    a = srv.login('1001')
    r = a.submit({'spec_version': 1, 'product_id': '677252W', 'design_id': 'D' + '0A' * 12, 'size': {'w_mm': 1800},
                  'edits': {'texts': [{'name': '텍스트 2', 'text': '두 줄\n글자'}], 'images': []},
                  'print': {'bleed_mm': 3, 'marks': False}, 'terms_version': '2026-12'})
    assert r.status == 201, r.body
    job = srv.claim()
    assert job['size'] == {'w_mm': 1800} and job['print'] == {'bleed_mm': 3, 'marks': False}


def test_catalog_check(tmp_path):
    cat = tmp_path / 'public_catalog.json'
    cat.write_text(json.dumps({'P1': {'editable': {'texts': ['텍스트 2'], 'images': []}}}), 'utf8')
    s = L.QServer(tmp_path, DS_CATALOG_PUBLIC=cat)
    try:
        a = s.login('1001')
        assert a.submit().status == 201
        assert a.submit({'product_id': 'NOPE'}).status == 400
        assert a.submit({'product_id': 'P1', 'edits': {'texts': [{'name': '숨은 레이어', 'text': 'x'}]}}).status == 400
    finally:
        s.stop()


@pytest.mark.parametrize('path', [
    '/api/jobs/..%2F..%2Fqueue.sqlite', '/api/jobs/../../etc/passwd', '/api/jobs/DS-20261203-..%2F..%2Fx',
    '/d/..%2F..%2Fqueue.sqlite', '/d/Li4vLi4vZXRjL3Bhc3N3ZC45OTk5OTk5OTk5.deadbeef', '/d/%00',
])
def test_path_traversal_member(srv, path):
    a = srv.login('1001')
    r = srv.req('GET', path, headers=a.h())
    assert r.status in (403, 404), (path, r.status)
    assert b'root:' not in r.body and b'SQLite' not in r.body


@pytest.mark.parametrize('jid', ['..%2Fqueue', '..', 'DS-20261203-ABCDEF..%2F', 'J20261203-ABCD1234%2F..'])
def test_path_traversal_worker(srv, jid):
    r = srv.req('PUT', '/api/worker/%s/result' % jid, L.fake_pdf(), srv.worker())
    assert r.status in (404, 409)
    pdfs = list((srv.data / 'files').glob('*')) if (srv.data / 'files').exists() else []
    assert pdfs == []
    assert sorted(p.name for p in srv.data.iterdir()) <= ['files', 'queue.sqlite', 'queue.sqlite-shm', 'queue.sqlite-wal']


def test_fail_report_bad_json_is_400(srv):
    """Q10: 잘못된 JSON에 내부 오류 문구가 아니라 400."""
    a = srv.login('1001')
    jid = a.submit().json()['id']
    srv.claim()
    r = srv.req('POST', '/api/worker/%s/fail' % jid, b'{not json', srv.worker())
    assert r.status == 400 and r.json()['error'] == 'JSON 형식 오류'
    r = srv.req('POST', '/api/worker/%s/fail' % jid, json.dumps({'error': '<b>렌더 실패</b>' * 100, 'hold': 'yes'}).encode(), srv.worker())
    assert r.status == 200
    st = a.status(jid).json()
    assert st['status'] == 'failed' and len(st['error']) == 300      # hold는 true일 때만


def test_head_supported(srv):
    a = srv.login('1001')
    jid = a.submit().json()['id']
    r = srv.req('HEAD', '/api/jobs/' + jid, headers=a.h())
    assert r.status == 200 and r.body == b'' and int(r.header('Content-Length')) > 0


def test_active_limit_per_member(tmp_path):
    s = L.QServer(tmp_path, DS_MAX_ACTIVE=2)
    try:
        a = s.login('1001')
        assert a.submit().status == 201 and a.submit().status == 201
        assert a.submit().status == 429
        b = s.login('1002')
        assert b.submit().status == 201            # 다른 회원은 영향 없음
    finally:
        s.stop()
