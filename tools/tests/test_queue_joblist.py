"""wave5: 서버 한도 내려 주기(GET /api/config, /api/me의 image_edits·limits·poll), 내 작업 목록(GET /api/jobs),
작업 상태 조회 간격 힌트(poll_after_sec, Retry-After)와 상태 조회 전용 속도 제한.
사칭·경로 조작·속도 제한·응답에 편집 내용이 없는지 시험. 비밀값은 test_queue_lib가 시험마다 무작위로 만든다."""
import importlib.util, json, sqlite3, time, urllib.parse
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

NO_RATE = {'DS_RATE_IP_PER_MIN': 0, 'DS_RATE_MEMBER_PER_MIN': 0, 'DS_RATE_ISSUE_PER_MIN': 0, 'DS_RATE_STATUS_PER_MIN': 0,
           'DS_RATE_STATUS_IP_PER_MIN': 0, 'DS_RATE_JOBS_LIST_PER_MIN': 0, 'DS_DEDUP_SEC': 0,
           'DS_LIMIT_PREMIUM_MONTH': 1000, 'DS_LIMIT_PREMIUM_DAY': 1000}


def spec(text='안녕', **over):
    d = {'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': text}]}}
    d.update(over)
    return d


def db(s):
    con = sqlite3.connect(s.data / 'queue.sqlite')
    con.row_factory = sqlite3.Row
    return con


@pytest.fixture(scope='module')
def srv(tmp_path_factory):
    s = L.QServer(tmp_path_factory.mktemp('joblist'), DS_MAX_ACTIVE=1000)
    yield s
    s.stop()


# ------------------------------------------------------------ 1. 서버 한도
def test_config_public_and_matches_server(tmp_path):
    s = L.QServer(tmp_path, DS_BLEED_MAX_MM=2, DS_PAGE_MAX_MM=4000, DS_SIZE_MAX_PCT=500, DS_IMAGE_EDITS=1,
                  DS_DESIGN_MAX_BYTES=1500000, DS_POLL_RENDERING_SEC=4)
    try:
        r = s.req('GET', '/api/config')                      # 로그인 없이
        assert r.status == 200 and r.header('Cache-Control') == 'no-store'
        c = r.json()
        lim = c['limits']
        assert c['image_edits'] is True
        assert lim['bleed_min_mm'] == 0 and lim['bleed_max_mm'] == 2 and lim['page_max_mm'] == 4000 and lim['size_max_pct'] == 500
        assert lim['size_min_pct'] == 10 and lim['size_max_long_mm'] == L.DQ._ds_config.DEFAULTS['size_max_long_mm'][0] and lim['marks_slug_mm'] == 5
        assert (lim['max_texts'], lim['max_text_len'], lim['max_images'], lim['max_name_len']) == (50, 200, 20, 100)
        assert lim['image_max_bytes'] == 20_000_000 and lim['image_max_pixels'] == 50_000_000 and lim['image_max_side'] == 10000
        assert lim['image_types'] == ['image/jpeg', 'image/png'] and lim['design_max_bytes'] == 1500000
        assert c['poll']['rendering_sec'] == 4
        # 내려 준 값이 실제 접수 판단과 같다: 도련 2 통과, 3 거부
        m = s.login('c1')
        assert m.submit(spec(print={'bleed_mm': 2})).status == 201
        r = m.submit(spec(print={'bleed_mm': 3}))
        assert r.status == 400 and r.json()['code'] == 'spec_range'
        # 비밀값·회원 정보 없음
        body = r = s.req('GET', '/api/config').body.decode()
        for v in s.keys.values():
            assert v not in body
        assert 'sub' not in json.loads(body)
        me = m.jreq('GET', '/api/me').json()
        assert me['image_edits'] is True and me['limits'] == c['limits'] and me['poll'] == c['poll']
    finally:
        s.stop()


def test_me_image_edits_default_closed(srv):
    m = srv.login('c2')
    me = m.jreq('GET', '/api/me').json()
    assert me['image_edits'] is False and srv.req('GET', '/api/config').json()['image_edits'] is False
    assert {'limits', 'poll', 'rights', 'terms_required', 'quota', 'can_issue'} <= set(me)
    assert srv.req('POST', '/api/config', b'{}', m.h(True)).status == 404
    assert srv.req('GET', '/api/config/../me').status in (401, 404)


def test_config_rate_limited_by_ip(tmp_path):
    s = L.QServer(tmp_path, relax=False, DS_RATE_IP_PER_MIN=3)
    try:
        codes = [s.req('GET', '/api/config').status for _ in range(5)]
        assert codes[:3] == [200, 200, 200] and 429 in codes[3:]
    finally:
        s.stop()


# ------------------------------------------------------------ 2. 내 작업 목록
def test_list_own_jobs_newest_first_without_edit_content(srv):
    a, b = srv.login('la'), srv.login('lb')
    secret_text = '비밀글자-%d' % time.time_ns()
    ids = []
    for i in range(3):
        r = a.submit(spec('%s-%d' % (secret_text, i), design_id='D' + '0' * 23 + str(i), terms_version='v1'))
        assert r.status == 201
        ids.append(r.json()['id'])
        time.sleep(0.01)
    bid = b.submit(spec('남의 글')).json()['id']
    # 하나는 실패(사유 문장에 회원 글자가 섞인 경우)
    con = db(srv)
    con.execute("UPDATE jobs SET status='failed', error=? WHERE id=?", ('글자 넘침: ' + secret_text, ids[0]))
    con.commit(); con.close()
    r = a.jreq('GET', '/api/jobs')
    assert r.status == 200
    j = r.json()
    got = [x['id'] for x in j['items']]
    assert got == ids[::-1] and bid not in got and j['next'] is None
    raw = r.body.decode()
    assert secret_text not in raw and '텍스트 2' not in raw and 'edits' not in raw and 'spec' not in raw and 'error' not in raw
    it = j['items'][0]
    assert it['status'] == 'queued' and it['product_id'] == 'P1' and it['design_id'] == 'D' + '0' * 23 + '2'
    assert j['items'][-1]['status'] == 'failed'
    assert set(it) >= {'id', 'issue_id', 'product_id', 'status', 'created', 'expires', 'downloads', 'max_downloads', 'reissue'}
    assert [x['id'] for x in b.jreq('GET', '/api/jobs').json()['items']] == [bid]


def test_list_ready_expired_and_pagination(srv):
    m = srv.login('lp')
    ids = []
    for i in range(5):
        ids.append(m.submit(spec('p%d' % i)).json()['id'])
        time.sleep(0.01)
    # 둘을 준비 완료로 만들고 하나는 기한을 지나게
    for jid in ids[:2]:
        while True:
            job = srv.claim()
            if job['id'] == jid:
                break
            srv.req('POST', '/api/worker/%s/fail' % job['id'], b'{"error":"skip"}', srv.worker())
        assert srv.upload(jid, L.fake_pdf()).status == 200
    con = db(srv)
    con.execute('UPDATE jobs SET expires=? WHERE id=?', (time.time() - 5, ids[0]))
    con.commit(); con.close()
    seen, cur, pages = [], None, 0
    while True:
        q = '/api/jobs?limit=2' + ('&before=' + cur if cur else '')
        j = m.jreq('GET', q).json()
        assert len(j['items']) <= 2 and j['limit'] == 2
        seen += j['items']
        pages += 1
        cur = j['next']
        if not cur:
            break
    assert [x['id'] for x in seen] == ids[::-1] and pages == 3
    by = {x['id']: x for x in seen}
    assert by[ids[1]]['status'] == 'ready' and by[ids[1]]['expires'] > time.time() and by[ids[1]]['reissue_left'] == 2
    assert by[ids[1]]['downloads'] == 0 and by[ids[1]]['max_downloads'] >= 1 and by[ids[1]]['expires_at']
    assert by[ids[0]]['status'] == 'expired'
    assert 'download_url' not in by[ids[1]]                  # 링크(서명값)는 상태 조회에서만


@pytest.mark.parametrize('qs', ['limit=0', 'limit=101', 'limit=-1', 'limit=abc', 'limit=1e2', 'limit=', 'limit=1&limit=2',
                                'before=../../etc', 'before=%2e%2e%2f', 'before=%27%20OR%201%3D1--', 'before=DS-20260101-AAAAAAAAAAAA',
                                'sub=lb', 'user=lb', 'x', 'before='])
def test_list_bad_query(srv, qs):
    m = srv.login('lq')
    m.submit(spec())
    r = m.jreq('GET', '/api/jobs?' + qs)
    assert r.status == 400 and r.json()['code'] in ('bad_query', 'bad_cursor'), (qs, r.status, r.body)


def test_list_cursor_of_other_member_rejected(srv):
    a, b = srv.login('lc1'), srv.login('lc2')
    bid = b.submit(spec('남의 것')).json()['id']
    a.submit(spec())
    r = a.jreq('GET', '/api/jobs?before=' + urllib.parse.quote(bid))
    assert r.status == 400 and r.json()['code'] == 'bad_cursor'          # 남의 작업 번호는 없는 것과 같은 응답
    assert bid not in r.body.decode()


def test_list_impersonation(srv):
    a, b = srv.login('li1'), srv.login('li2')
    aid = a.submit(spec()).json()['id']
    # 로그인 없음, X-User(개발용, 꺼져 있음), 위조 쿠키
    assert srv.req('GET', '/api/jobs').status == 401
    assert srv.req('GET', '/api/jobs', headers={'X-User': 'li1'}).status == 401
    forged = L.Member(srv, 'ds_session=' + 'e30' + '.' + 'A' * 43, a.csrf, 'li1')
    assert forged.jreq('GET', '/api/jobs').status == 401
    # B의 쿠키 + X-User: li1 -> B의 목록
    r = srv.req('GET', '/api/jobs', headers=b.h(**{'X-User': 'li1'}))
    assert r.status == 200 and aid not in r.body.decode()
    # 다른 세션 키로 서명한 쿠키는 통하지 않음
    other = L.QServer(srv.tmp / 'other')
    try:
        mo = other.login('li1')
    finally:
        other.stop()
    assert srv.req('GET', '/api/jobs', headers={'Cookie': mo.cookie}).status == 401


def test_list_paths(srv):
    m = srv.login('lx')
    for path in ('/api/jobs/', '/api/jobs//', '/api/jobs?', '/api//jobs'):
        r = srv.req('GET', path, headers=m.h())
        assert r.status == 200, path                         # 빈 칸은 무시(같은 목록)
    for path in ('/api/jobs/..', '/api/jobs/%2e%2e', '/api/jobs/..%2fme', '/api/jobs/../../etc/passwd', '/api/jobs/x%00'):
        r = srv.req('GET', path, headers=m.h())
        assert r.status in (404, 400), (path, r.status)
    assert srv.req('PUT', '/api/jobs', b'{}', m.h(True)).status == 404


def test_list_rate_limited(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(NO_RATE, DS_RATE_JOBS_LIST_PER_MIN=3))
    try:
        m = s.login('lr')
        codes = [m.jreq('GET', '/api/jobs').status for _ in range(5)]
        assert codes[:3] == [200, 200, 200] and codes[3] == 429
        r = m.jreq('GET', '/api/jobs')
        assert r.json()['code'] == 'rate_limited' and int(r.header('Retry-After')) >= 1
        assert m.jreq('GET', '/api/me').status == 200            # 목록 한도는 다른 요청을 막지 않음
        assert s.login('lr2').jreq('GET', '/api/jobs').status == 200
    finally:
        s.stop()


# ------------------------------------------------------------ 5. 조회 간격 힌트와 상태 조회 한도
def test_poll_hint_by_status(tmp_path):
    s = L.QServer(tmp_path, DS_POLL_QUEUED_SEC=7, DS_POLL_PER_AHEAD_SEC=3, DS_POLL_MAX_SEC=12, DS_POLL_RENDERING_SEC=4)
    try:
        ms = [s.login('p%d' % i) for i in range(4)]
        ids = []
        for m in ms:
            ids.append(m.submit(spec()).json()['id'])
            time.sleep(0.01)
        want = [7, 10, 12, 12]                                # 앞 0, 1, 2(상한), 3(상한)
        for m, jid, w in zip(ms, ids, want):
            r = m.status(jid)
            assert r.json()['poll_after_sec'] == w and r.header('Retry-After') == str(w), (jid, r.json())
        assert s.claim()['id'] == ids[0]
        r = ms[0].status(ids[0])
        assert r.json()['status'] == 'rendering' and r.json()['poll_after_sec'] == 4 and r.header('Retry-After') == '4'
        assert ms[1].status(ids[1]).json()['ahead'] == 0 and ms[1].status(ids[1]).json()['poll_after_sec'] == 7
        assert s.upload(ids[0], L.fake_pdf()).status == 200
        r = ms[0].status(ids[0])
        assert r.json()['status'] == 'ready' and r.json()['poll_after_sec'] is None and r.header('Retry-After') is None
        s.req('POST', '/api/worker/%s/fail' % s.claim()['id'], b'{"error":"x"}', s.worker())
        r = ms[1].status(ids[1])
        assert r.json()['status'] == 'failed' and r.json()['poll_after_sec'] is None and r.header('Retry-After') is None
        # 재발급 대기도 접수 순서로 센다
        con = db(s)
        con.execute('UPDATE jobs SET expires=? WHERE id=?', (time.time() - 1, ids[0]))
        con.commit(); con.close()
        assert ms[0].jreq('POST', '/api/jobs/%s/reissue' % ids[0]).status == 202
        r = ms[0].status(ids[0])
        assert r.json()['status'] == 'reissue_queued' and r.json()['ahead'] == 0 and r.json()['poll_after_sec'] == 7
        r = ms[2].status(ids[2])
        assert r.json()['ahead'] == 1 and r.json()['poll_after_sec'] == 10
    finally:
        s.stop()


def test_status_polls_do_not_use_general_limits(tmp_path):
    """한 사무실(같은 IP) 여러 창의 상태 조회가 IP·회원 분당 한도를 써 버리지 않는다. 상태 조회는 따로 센다."""
    s = L.QServer(tmp_path, relax=False, **dict(NO_RATE, DS_RATE_IP_PER_MIN=6, DS_RATE_MEMBER_PER_MIN=6,
                                                DS_RATE_STATUS_PER_MIN=30, DS_RATE_STATUS_IP_PER_MIN=1000))
    try:
        m = s.login('s1')                                    # 일반 IP 한도 1회 사용
        jid = m.submit(spec()).json()['id']                  # 2회
        for i in range(25):
            assert m.status(jid).status == 200, i
        assert m.jreq('GET', '/api/me').status == 200        # 일반 한도는 그대로 남아 있음
        codes = [m.status(jid).status for _ in range(10)]
        assert 429 in codes                                  # 회원별 상태 조회 30/분
        r = m.status(jid)
        assert r.status == 429 and r.json()['code'] == 'rate_limited' and int(r.header('Retry-After')) >= 1
        # 비로그인 조회는 일반 IP 한도에 든다
        codes = [s.req('GET', '/api/jobs/' + jid).status for _ in range(6)]
        assert 401 in codes and 429 in codes
    finally:
        s.stop()


def test_status_ip_limit(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(NO_RATE, DS_RATE_STATUS_IP_PER_MIN=5))
    try:
        a, b = s.login('si1'), s.login('si2')
        ja, jb = a.submit(spec()).json()['id'], b.submit(spec()).json()['id']
        codes = [a.status(ja).status for _ in range(3)] + [b.status(jb).status for _ in range(3)]
        assert codes[:5] == [200] * 5 and codes[5] == 429
    finally:
        s.stop()


def test_status_of_other_member_and_bad_ids(srv):
    a, b = srv.login('so1'), srv.login('so2')
    jid = a.submit(spec()).json()['id']
    r = b.status(jid)
    assert r.status == 404 and r.header('Retry-After') is None
    for bad in ('..', '%2e%2e', 'DS-20260101-ZZZZZZZZZZZZ', jid + '%00', jid.lower()):
        assert b.status(bad).status == 404
