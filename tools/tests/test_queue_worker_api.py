"""작업기가 대기열에 요구한 변경 (docs/notes/wave2-W.md "다른 파일에 필요한 변경" 1·2번).

- POST /api/worker/heartbeat: 점유 연장, 작업기별 마지막 응답 시각, {"ok","lost"}
- claim 본문 {"worker","features":["reissue_req"]}: 재발급 요청마다 달라지는 reissue_req (요청한 작업기에만)
- 한 작업의 점유 횟수 상한(DS_MAX_CLAIMS): 끝나지 않는 점유가 반복되면 실패 처리
"""
import importlib.util, json, sqlite3, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)


def db(s):
    con = sqlite3.connect(s.data / 'queue.sqlite')
    con.row_factory = sqlite3.Row
    return con


def hb(srv, worker='w1', jobs=(), **h):
    return srv.req('POST', '/api/worker/heartbeat', json.dumps({'worker': worker, 'jobs': list(jobs)}).encode(),
                   srv.worker(**dict({'Content-Type': 'application/json'}, **h)))


def claim(srv, body=None):
    r = srv.req('POST', '/api/worker/claim', b'' if body is None else json.dumps(body).encode(), srv.worker())
    return r


@pytest.fixture
def srv(tmp_path):
    s = L.QServer(tmp_path)
    yield s
    s.stop()


def test_heartbeat_keeps_lease_beyond_limit(tmp_path):
    """점유 제한 2초, 정리 1초마다. 0.5초마다 연장하면 5초 뒤에도 rendering이고 업로드가 된다. 연장을 멈추면 되돌아간다."""
    srv = L.QServer(tmp_path, DS_LEASE_SEC=2)
    try:
        m = srv.login()
        jid = m.submit().json()['id']
        assert srv.claim('render-1')['id'] == jid
        t0 = time.time()
        while time.time() - t0 < 5:
            r = hb(srv, 'render-1', [jid])
            assert r.status == 200 and r.json()['ok'] is True and r.json()['lost'] == []
            time.sleep(0.5)
        assert m.status(jid).json()['status'] == 'rendering'
        assert srv.upload(jid, L.fake_pdf()).status == 200
        assert m.status(jid).json()['status'] == 'ready'
        # 연장하지 않으면 점유 제한 뒤 대기열로 돌아가고, 늦은 연장은 lost
        jid2 = m.submit({'product_id': 'P2'}).json()['id']
        assert srv.claim('render-1')['id'] == jid2
        time.sleep(3.5)
        assert m.status(jid2).json()['status'] == 'queued'
        assert hb(srv, 'render-1', [jid2]).json()['lost'] == [jid2]
    finally:
        srv.stop()


def test_heartbeat_lost_cases_and_worker_record(srv):
    m = srv.login()
    j_run = m.submit({'product_id': 'P1'}).json()['id']
    j_wait = m.submit({'product_id': 'P2'}).json()['id']
    assert srv.claim('host-a')['id'] == j_run
    t = time.time()
    r = hb(srv, 'host-a', [j_run, j_wait, 'DS-20991231-000000000000', '../../etc', 5])
    assert r.status == 200
    lost = r.json()['lost']
    assert j_run not in lost
    assert j_wait in lost and 'DS-20991231-000000000000' in lost and '../../etc' in lost and '5' in lost
    # 다른 작업기가 점유한 작업은 lost
    assert hb(srv, 'host-b', [j_run]).json()['lost'] == [j_run]
    # 작업이 없어도(쉬는 중) 마지막 응답 시각은 기록
    assert hb(srv, 'host-idle', []).json() == {'ok': True, 'lost': [], 'lease': 600.0}
    with db(srv) as con:
        rows = {r['name']: r for r in con.execute('SELECT * FROM workers')}
        job = con.execute('SELECT worker, claimed FROM jobs WHERE id=?', (j_run,)).fetchone()
    assert set(rows) == {'host-a', 'host-b', 'host-idle'}
    assert abs(rows['host-a']['last_seen'] - t) < 5
    assert job['worker'] == 'host-a' and job['claimed'] >= t - 1


def test_heartbeat_cannot_take_over_nameless_claim(tmp_path):
    """이름 없이(옛 작업기) 점유한 작업은 어느 작업기의 연장도 받지 않는다: 처음 연장한 쪽이 점유를 가로채지 못한다.
    연장되지 않으므로 점유 제한 뒤 대기열로 돌아가고, 이름을 대고 다시 점유한 작업기만 연장할 수 있다."""
    srv = L.QServer(tmp_path, DS_LEASE_SEC=2)
    try:
        m = srv.login()
        jid = m.submit().json()['id']
        assert srv.claim()['id'] == jid                       # 이름 없음
        with db(srv) as con:
            before = con.execute('SELECT worker, claimed FROM jobs WHERE id=?', (jid,)).fetchone()
        assert before['worker'] is None
        time.sleep(0.3)
        for name in ('intruder', 'render-1'):
            assert hb(srv, name, [jid]).json()['lost'] == [jid]
        with db(srv) as con:
            after = con.execute('SELECT worker, claimed FROM jobs WHERE id=?', (jid,)).fetchone()
        assert after['worker'] is None and after['claimed'] == before['claimed']   # 점유자·시각 그대로
        time.sleep(3.5)                                        # 연장 없음 -> 점유 제한 뒤 대기열로
        assert m.status(jid).json()['status'] == 'queued'
        assert srv.claim('render-1')['id'] == jid
        assert hb(srv, 'render-1', [jid]).json()['lost'] == []
        assert hb(srv, 'intruder', [jid]).json()['lost'] == [jid]
        with db(srv) as con:
            assert con.execute('SELECT worker FROM jobs WHERE id=?', (jid,)).fetchone()[0] == 'render-1'
    finally:
        srv.stop()


@pytest.mark.parametrize('body', [{'jobs': []}, {'worker': '', 'jobs': []}, {'worker': 'a b', 'jobs': []}, {'worker': 'x' * 65, 'jobs': []},
                                  {'worker': '이름', 'jobs': []}, {'worker': 'ok', 'jobs': 'DS-1'}, {'worker': 'ok', 'jobs': ['x'] * 101},
                                  {'worker': 5, 'jobs': []}])
def test_heartbeat_bad_input(srv, body):
    r = srv.req('POST', '/api/worker/heartbeat', json.dumps(body).encode(), srv.worker(**{'Content-Type': 'application/json'}))
    assert r.status == 400


def test_heartbeat_needs_worker_token(srv):
    r = srv.req('POST', '/api/worker/heartbeat', b'{"worker":"w","jobs":[]}', {'Authorization': 'Bearer ' + 'x' * 40})
    assert r.status == 401
    m = srv.login()
    r = srv.req('POST', '/api/worker/heartbeat', b'{"worker":"w","jobs":[]}', m.h(True))
    assert r.status == 401


def ready_and_expire(srv, m):
    jid, url = srv.ready_job(m)
    with db(srv) as con:
        con.execute("UPDATE jobs SET status='expired', file=NULL WHERE id=?", (jid,))
    return jid


def test_reissue_req_changes_per_request_only_when_asked(srv):
    m = srv.login()
    jid = ready_and_expire(srv, m)
    assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
    # 옛 작업기(빈 본문): 명세 밖 항목을 늘리지 않는다(작업기의 CLAIM_KEYS 검사와 호환)
    j = claim(srv).json()
    assert j['kind'] == 'reissue' and j['reissue'] == 1 and 'reissue_req' not in j
    srv.req('POST', '/api/worker/%s/fail' % jid, b'{"error":"x"}', srv.worker())
    assert m.status(jid).json()['status'] == 'expired'
    # 회원이 다시 요청 -> 같은 차수(1)지만 reissue_req가 달라짐
    assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
    j2 = claim(srv, {'worker': 'w1', 'features': ['reissue_req', 'unknown']}).json()
    assert j2['reissue'] == 1 and 'reissue_req' in j2
    srv.req('POST', '/api/worker/%s/fail' % jid, b'{"error":"x"}', srv.worker())
    assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
    j3 = claim(srv, {'worker': 'w1', 'features': ['reissue_req']}).json()
    assert j3['reissue'] == 1 and j3['reissue_req'] != j2['reissue_req']
    # 새 발급에는 넣지 않음
    jid_new = m.submit({'product_id': 'P9'}).json()['id']
    srv.req('POST', '/api/worker/%s/fail' % jid, b'{"error":"x"}', srv.worker())
    jn = claim(srv, {'worker': 'w1', 'features': ['reissue_req']}).json()
    assert jn['id'] == jid_new and jn['kind'] == 'new' and 'reissue_req' not in jn


@pytest.mark.parametrize('body', [{'worker': 'a b'}, {'features': 'reissue_req'}, {'worker': 'w', 'features': ['x'] * 21}])
def test_claim_body_validation(srv, body):
    assert claim(srv, body).status == 400


def test_claim_cap_fails_job_that_never_finishes(tmp_path):
    """점유 2번까지(DS_MAX_CLAIMS=2), 점유 제한 1초. 작업기가 매번 사라지면 세 번째 claim 때 실패로 바뀌고 다시 나가지 않는다."""
    srv = L.QServer(tmp_path, DS_LEASE_SEC=1, DS_MAX_CLAIMS=2)
    try:
        m = srv.login()
        jid = m.submit().json()['id']
        for _ in range(2):
            assert claim(srv, {'worker': 'w'}).json()['id'] == jid
            deadline = time.time() + 10
            while m.status(jid).json()['status'] != 'queued' and time.time() < deadline:
                time.sleep(0.2)
            assert m.status(jid).json()['status'] == 'queued'
        assert claim(srv, {'worker': 'w'}).status == 204
        st = m.status(jid).json()
        assert st['status'] == 'failed' and '2번' in st['error']
        with db(srv) as con:
            assert con.execute('SELECT claims FROM jobs WHERE id=?', (jid,)).fetchone()[0] == 2
            assert con.execute("SELECT COUNT(*) FROM outbox WHERE job_id=? AND kind='failed'", (jid,)).fetchone()[0] == 1
    finally:
        srv.stop()


def test_reissue_request_resets_claim_count(srv):
    m = srv.login()
    jid = ready_and_expire(srv, m)
    with db(srv) as con:
        con.execute('UPDATE jobs SET claims=9 WHERE id=?', (jid,))
    assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
    assert claim(srv).json()['id'] == jid


def test_disconnect_is_logged_without_secrets(srv, tmp_path):
    m = srv.login()
    jid = m.submit().json()['id']
    srv.claim()
    c = srv.conn()
    c.putrequest('PUT', '/api/worker/%s/result' % jid)
    c.putheader('Authorization', 'Bearer ' + srv.keys['DS_WORKER_TOKEN'])
    c.putheader('Content-Length', '100000')
    c.endheaders()
    c.send(b'%PDF-1.4\n' + b'x' * 1000)
    c.sock.close()
    line = '"PUT /api/worker/%s/result" 끊김' % jid
    deadline = time.time() + 30
    while line not in srv.log() and time.time() < deadline:
        time.sleep(0.05)
    log = srv.log()
    assert line in log
    assert srv.keys['DS_WORKER_TOKEN'] not in log
