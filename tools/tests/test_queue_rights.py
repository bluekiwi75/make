"""wave5: 그림 권리 확인 기록(D20, POST /api/rights)과 업로드 거부(DS_REQUIRE_RIGHTS_ACK), 약관 판 빈 값 처리(DS_TERMS_REQUIRED).
사칭·경로 조작·속도 제한·저장 내용(회원 번호·판·시각만) 시험. 비밀값은 test_queue_lib가 시험마다 무작위로 만든다."""
import http.client, importlib.util, io, json, sqlite3, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

ON = {'DS_REQUIRE_RIGHTS_ACK': 1}


def png(w=16, h=12):
    from PIL import Image
    b = io.BytesIO()
    Image.new('RGB', (w, h), (200, 30, 30)).save(b, 'PNG')
    return b.getvalue()


def up(srv, m, data, **extra):
    return srv.req('POST', '/api/assets', data, m.h(True, **dict({'Content-Type': 'application/octet-stream'}, **extra)))


def ack(m, ver='r1', **extra):
    return m.jreq('POST', '/api/rights', {'terms_version': ver}, **extra)


def stored_assets(srv):
    root = srv.data / 'assets'
    return [p for p in root.rglob('*') if p.is_file() and p.parent.name != 'tmp'] if root.exists() else []


@pytest.fixture(scope='module')
def srv(tmp_path_factory):
    s = L.QServer(tmp_path_factory.mktemp('rights'), **ON)
    yield s
    s.stop()


def test_upload_refused_without_ack_then_allowed(srv):
    m = srv.login('r1', tier='standard')
    st = m.jreq('GET', '/api/rights').json()
    assert st == {'required': True, 'terms_version': None, 'acked': False, 'acked_version': None, 'acked_at': None}
    me = m.jreq('GET', '/api/me').json()
    assert me['rights']['required'] is True and me['rights']['acked'] is False
    # 본문 1MB를 보내는 중에 거절돼도 http.client가 BrokenPipe 없이 403을 읽는다(서버가 남은 본문을 읽고 닫음)
    data = png() + b'\0' * 1_000_000
    r = up(srv, m, data)
    assert r.status == 403 and r.json()['code'] == 'rights_required'
    assert stored_assets(srv) == []
    t0 = time.time()
    r = ack(m)
    assert r.status == 201 and r.json()['terms_version'] == 'r1'
    at = r.json()['acked_at']
    assert t0 - 1 <= at <= time.time() + 1
    r2 = ack(m)                                    # 두 번째는 처음 시각 그대로
    assert r2.status == 200 and r2.json()['acked_at'] == at
    assert m.jreq('GET', '/api/rights').json()['acked'] is True
    me = m.jreq('GET', '/api/me').json()
    assert me['rights'] == {'required': True, 'terms_version': None, 'acked': True, 'acked_version': 'r1', 'acked_at': at}
    r = up(srv, m, png())
    assert r.status == 201, r.body


def test_ack_stores_only_member_version_time(srv):
    m = srv.login('r2')
    assert ack(m, 'r-2026.12_a').status == 201
    marker = 'secret-file-name-%d.png' % time.time_ns()
    r = up(srv, m, png(), **{'Content-Disposition': 'attachment; filename="%s"' % marker, 'X-File-Name': marker})
    assert r.status == 201
    con = sqlite3.connect(srv.data / 'queue.sqlite')
    cols = [c[1] for c in con.execute('PRAGMA table_info(rights_ack)')]
    assert cols == ['sub', 'terms_version', 'ts']
    rows = con.execute("SELECT * FROM rights_ack WHERE sub='r2'").fetchall()
    con.close()
    assert len(rows) == 1 and rows[0][:2] == ('r2', 'r-2026.12_a')
    # 그림 내용·파일 이름은 DB 어디에도 없음
    blob = b''.join(p.read_bytes() for p in srv.data.glob('queue.sqlite*'))
    assert marker.encode() not in blob


def test_ack_is_per_member_no_impersonation(srv):
    a, b = srv.login('r3a'), srv.login('r3b')
    assert ack(a).status == 201
    assert up(srv, b, png()).json()['code'] == 'rights_required'
    # 개발용 X-User 헤더는 DS_DEV_AUTH 없이는 무시(B의 쿠키로 A를 사칭할 수 없음)
    r = srv.req('POST', '/api/assets', png(), b.h(True, **{'X-User': 'r3a'}))
    assert r.status == 403 and r.json()['code'] == 'rights_required'
    # 로그인 없음 401, CSRF 없음 403 (기록도 남지 않음)
    assert srv.req('POST', '/api/rights', b'{"terms_version":"r1"}', {'Content-Type': 'application/json', 'X-User': 'r3b'}).status == 401
    r = srv.req('POST', '/api/rights', b'{"terms_version":"r1"}', b.h(False, **{'Content-Type': 'application/json'}))
    assert r.status == 403 and r.json()['code'] == 'csrf'
    assert b.jreq('GET', '/api/rights').json()['acked'] is False
    # 다른 사람의 세션 키로 만든 쿠키(위조)도 401
    forged = L.Member(srv, 'ds_session=' + 'x' * 40 + '.' + 'y' * 43, b.csrf, 'r3a')
    assert ack(forged).status == 401


@pytest.mark.parametrize('bad', ['', ' ', '../../etc/passwd', '..\\x', 'a' * 21, 'r1\n', 'r1;drop', '판1', 123, None, ['r1'], True])
def test_bad_terms_version_rejected(srv, bad):
    m = srv.login('r4')
    r = m.jreq('POST', '/api/rights', {'terms_version': bad})
    assert r.status == 400 and r.json()['code'] == 'terms_version'


def test_rights_body_shape_and_paths(srv):
    m = srv.login('r5')
    assert m.jreq('POST', '/api/rights', {'terms_version': 'r1', 'file': 'x.png'}).status == 400
    assert m.jreq('POST', '/api/rights', {}).status == 400
    for path in ('/api/rights/..', '/api/rights/x', '/api/rights%2f..', '/api/assets/rights', '/api/rights/../assets'):
        r = srv.req('POST', path, b'{"terms_version":"r1"}', m.h(True, **{'Content-Type': 'application/json'}))
        assert r.status in (404, 400), (path, r.status)
    assert m.jreq('GET', '/api/rights').json()['acked'] is False
    assert m.jreq('DELETE', '/api/rights').status == 404


def test_required_version_and_switch_off(tmp_path):
    s = L.QServer(tmp_path / 'a', DS_REQUIRE_RIGHTS_ACK=1, DS_RIGHTS_TERMS_VERSION='r2')
    try:
        m = s.login('v1')
        r = ack(m, 'r1')
        assert r.status == 409 and r.json()['code'] == 'rights_version' and r.json()['terms_version'] == 'r2'
        r = up(s, m, png())
        assert r.status == 403 and r.json()['terms_version'] == 'r2'
        assert s.req('GET', '/api/config').json()['rights'] == {'required': True, 'terms_version': 'r2'}
        assert ack(m, 'r2').status == 201
        assert up(s, m, png()).status == 201
    finally:
        s.stop()
    s = L.QServer(tmp_path / 'b', DS_REQUIRE_RIGHTS_ACK=0)
    try:
        m = s.login('v2')
        assert up(s, m, png()).status == 201
        assert m.jreq('GET', '/api/me').json()['rights']['required'] is False
    finally:
        s.stop()


def test_bad_rights_setting_refuses_start(tmp_path):
    with pytest.raises(RuntimeError) as e:
        L.QServer(tmp_path, DS_RIGHTS_TERMS_VERSION='../x')
    assert 'DS_RIGHTS_TERMS_VERSION' in str(e.value)


def test_rights_rate_limited(tmp_path):
    s = L.QServer(tmp_path, relax=False, DS_RATE_IP_PER_MIN=0, DS_RATE_MEMBER_PER_MIN=3, DS_RATE_ISSUE_PER_MIN=0)
    try:
        m = s.login('rl')      # 로그인 요청은 회원 쿠키가 없어 회원 한도에 들지 않음
        codes = [ack(m).status for _ in range(5)]
        assert codes[:3] == [201, 200, 200] and codes[3] == 429, codes
        r = ack(m)
        assert r.status == 429 and r.json()['code'] == 'rate_limited' and int(r.header('Retry-After')) >= 1
    finally:
        s.stop()


def test_ack_record_removed_after_keep_days(tmp_path):
    s = L.QServer(tmp_path, DS_REQUIRE_RIGHTS_ACK=1, DS_RECORD_KEEP_DAYS='0.00002')    # 약 1.7초
    try:
        m = s.login('k1')
        assert ack(m).status == 201
        deadline = time.time() + 20
        while m.jreq('GET', '/api/rights').json()['acked'] and time.time() < deadline:
            time.sleep(0.3)
        assert m.jreq('GET', '/api/rights').json()['acked'] is False
    finally:
        s.stop()


# ------------------------------------------------------------ 약관 판(terms_version) 빈 값
@pytest.mark.parametrize('empty', ['', '   ', None])
def test_empty_terms_version_is_absent(tmp_path_factory, empty):
    s = L.QServer(tmp_path_factory.mktemp('terms'))
    try:
        m = s.login('t1')
        r = m.submit({'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': '안녕'}]}, 'terms_version': empty})
        assert r.status == 201, r.body
        job = s.claim()
        assert job['id'] == r.json()['id'] and 'terms_version' not in job
    finally:
        s.stop()


def test_terms_version_codes(tmp_path):
    s = L.QServer(tmp_path / 'a')
    try:
        m = s.login('t2')
        base = {'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': '안녕'}]}}
        for bad in ('약관1', 'v 1', 'x' * 21, 5, ['v1'], '../v'):
            r = m.submit(dict(base, terms_version=bad))
            assert r.status == 400 and r.json()['code'] == 'terms_version', (bad, r.body)
        r = m.submit(dict(base, terms_version='2026-12'))
        assert r.status == 201
        assert s.claim()['terms_version'] == '2026-12'
        r = m.submit(dict(base, edits={'texts': 'x'}))
        assert r.status == 400 and r.json()['code'] == 'spec_invalid'
    finally:
        s.stop()
    # D40(wave8): 약관 필수(운영 모드)는 확정된 약관·권리 확인 판이 있어야 뜬다(draft·빈 값 거부는 test_queue_wave8.py)
    s = L.QServer(tmp_path / 'b', DS_TERMS_REQUIRED=1, DS_TERMS_VERSION='v1', DS_RIGHTS_TERMS_VERSION='r1')
    try:
        m = s.login('t3')
        base = {'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': '안녕'}]}}
        for v in ('', None):
            r = m.submit(dict(base, terms_version=v))
            assert r.status == 400 and r.json()['code'] == 'terms_required'
        assert m.submit(base).json()['code'] == 'terms_required'
        assert m.submit(dict(base, terms_version='v1')).status == 201
        assert s.req('GET', '/api/config').json()['terms_required'] is True
    finally:
        s.stop()


def test_early_reject_upload_no_broken_pipe(srv):
    """권리 확인 없는 4MB 업로드: 서버는 본문을 읽기 전에 403을 정하지만, 남은 본문을 읽고 닫아 http.client가 응답을 읽는다."""
    m = srv.login('bp')
    c = http.client.HTTPConnection('127.0.0.1', srv.port, timeout=30)
    try:
        c.request('POST', '/api/assets', png() + b'\0' * 4_000_000, m.h(True, **{'Content-Type': 'application/octet-stream'}))
        r = c.getresponse()
        assert r.status == 403 and json.loads(r.read())['code'] == 'rights_required'
    finally:
        c.close()


def test_server_default_requires_ack():
    """시험 서버(QServer)는 편집기 전환 전까지 권리 확인을 끄지만, 서버 자체의 기본값은 켜짐이다."""
    d = {env: default for env, _, default, _, _, _ in L.DQ.SETTINGS}
    assert d['DS_REQUIRE_RIGHTS_ACK'] == 1 and d['DS_TERMS_REQUIRED'] == 0
