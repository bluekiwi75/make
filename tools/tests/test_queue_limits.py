"""A15 등급 권한, 발급 한도, 요청 속도 제한, DB 정리 (D17, D23, D16, D10)."""
import importlib.util, json, secrets, sqlite3, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)
DQ = L.DQ

NO_RATE = {'DS_RATE_IP_PER_MIN': 0, 'DS_RATE_MEMBER_PER_MIN': 0, 'DS_RATE_ISSUE_PER_MIN': 0}


def spec(i):
    return {'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': '글 %d' % i}]}}


def db(s):
    con = sqlite3.connect(s.data / 'queue.sqlite')
    con.row_factory = sqlite3.Row
    return con


@pytest.fixture
def srv(tmp_path):
    s = L.QServer(tmp_path, relax=False, **NO_RATE, DS_MAX_ACTIVE=1000)
    yield s
    s.stop()


# ---------------------------------------------------------------- 등급 권한 (D17)

@pytest.mark.parametrize('tier', ['standard', 'none'])
def test_non_premium_cannot_issue(srv, tier):
    m = srv.login('s-' + tier, tier=tier)
    r = m.submit()
    assert r.status == 403
    assert r.json()['code'] == 'tier_forbidden' and '프리미엄·골드' in r.json()['error']
    me = srv.req('GET', '/api/me', headers=m.h()).json()
    assert me['can_issue'] is False and me['quota'] is None
    # X-Tier 헤더로 등급을 바꿔 보려 해도(개발 모드 꺼짐) 무시된다
    r = srv.req('POST', '/api/jobs', json.dumps(spec(1)).encode(), m.h(True, **{'X-Tier': 'gold', 'X-User': 'g1', 'Content-Type': 'application/json'}))
    assert r.status == 403


def test_forged_tier_in_cookie_rejected(srv):
    """세션 쿠키 안의 등급을 바꿔치기하면 서명이 맞지 않아 로그인 안 된 것으로 본다."""
    import base64
    m = srv.login('s1', tier='standard')
    val = m.cookie.split('=', 1)[1]
    body, sig = val.split('.')
    sd = json.loads(base64.urlsafe_b64decode(body + '=='))
    sd['tier'] = 'gold'
    forged = base64.urlsafe_b64encode(json.dumps(sd, separators=(',', ':')).encode()).rstrip(b'=').decode() + '.' + sig
    r = srv.req('POST', '/api/jobs', json.dumps(spec(1)).encode(),
                {'Cookie': 'ds_session=' + forged, 'X-CSRF-Token': m.csrf, 'Content-Type': 'application/json'})
    assert r.status == 401


def test_premium_month_limit_and_failed_not_counted(tmp_path):
    s = L.QServer(tmp_path, relax=False, **NO_RATE, DS_MAX_ACTIVE=1000, DS_LIMIT_PREMIUM_DAY=1000)   # 월 30건은 기본값
    try:
        m = s.login('p1', tier='premium')
        ids = []
        for i in range(30):
            r = m.submit(spec(i))
            assert r.status == 201, (i, r.body)
            ids.append(r.json()['id'])
        assert r.json()['month_left'] == 0
        r = m.submit(spec(30))
        assert r.status == 429 and r.json()['code'] == 'month_limit' and r.json()['limit'] == 30
        assert int(r.header('Retry-After')) > 0
        me = s.req('GET', '/api/me', headers=m.h()).json()
        assert me['quota']['month_used'] == 30 and me['quota']['month_left'] == 0 and me['can_issue'] is True
        # 실패한 작업은 세지 않는다
        job = s.claim()
        assert s.req('POST', '/api/worker/%s/fail' % job['id'], b'{"error":"x"}', s.worker()).status == 200
        assert m.submit(spec(31)).status == 201
        assert m.submit(spec(32)).status == 429
        # hold(검사 보류)는 센다: 위에서 이미 한도 -> 그대로 429
        # 다른 회원은 영향 없음
        assert s.login('p2', tier='premium').submit(spec(0)).status == 201
    finally:
        s.stop()


def test_day_limit_and_gold_limits(tmp_path):
    s = L.QServer(tmp_path, relax=False, **NO_RATE, DS_MAX_ACTIVE=1000, DS_LIMIT_PREMIUM_DAY=3, DS_LIMIT_GOLD_DAY=5)
    try:
        p = s.login('p1', tier='premium')
        for i in range(3):
            assert p.submit(spec(i)).status == 201
        r = p.submit(spec(9))
        assert r.status == 429 and r.json()['code'] == 'day_limit'
        assert 0 < int(r.header('Retry-After')) <= 86401
        g = s.login('g1', tier='gold')
        for i in range(5):
            assert g.submit(spec(i)).status == 201
        assert g.submit(spec(9)).json()['code'] == 'day_limit'
        me = s.req('GET', '/api/me', headers=g.h()).json()
        assert me['quota'] == {'month_limit': 100, 'month_used': 5, 'month_left': 95, 'day_limit': 5, 'day_used': 5, 'day_left': 0}
    finally:
        s.stop()


def test_default_limits_table():
    """기본 숫자(D23): 프리미엄 월 30·하루 10, 골드 월 100·하루 30, 분당 60/60/5, 중복 10분, 등급 정보 1시간."""
    d = {key: dflt for _, key, dflt, *_ in DQ.SETTINGS}
    assert (d['lim_premium_month'], d['lim_premium_day'], d['lim_gold_month'], d['lim_gold_day']) == (30, 10, 100, 30)
    assert (d['rate_ip'], d['rate_member'], d['rate_issue'], d['dedup'], d['tier_fresh']) == (60, 60, 5, 600.0, 3600.0)
    assert d['issue_tiers'] == 'premium,gold'


# ---------------------------------------------------------------- 등급 재확인 (D16)

def test_tier_exp_passed_needs_recheck(tmp_path):
    s = L.QServer(tmp_path, relax=False, **NO_RATE, DS_RECHECK_URL='https://wizhome.example/ds-recheck')
    try:
        m = s.login('p1', tier='premium', tier_exp=int(time.time()) - 10)
        r = m.submit()
        assert r.status == 401 and r.json()['code'] == 'tier_recheck'
        assert r.json()['recheck_url'] == 'https://wizhome.example/ds-recheck'
        assert s.req('GET', '/api/me', headers=m.h()).json()['tier_fresh'] is False
        # 위즈홈을 다녀오면(새 토큰) 다시 된다
        assert s.login('p1', tier='premium').submit().status == 201
    finally:
        s.stop()


def test_stale_tier_info_over_one_hour(srv):
    """세션의 등급 정보가 1시간(기본값)보다 오래되면 401. 쿠키를 서버 키로 직접 만들어 '1시간 1분 전' 세션을 흉내 낸다."""
    DQ.CFG.update(session_keys=[srv.keys['DS_SESSION_KEY']], session_ttl=43200)
    now = time.time()
    old_val, old_s = DQ.session_make({'sub': 'p9', 'tier': 'premium', 'tier_exp': now + 86400}, now - 3660)
    h = {'Cookie': 'ds_session=' + old_val, 'X-CSRF-Token': DQ.csrf_for(old_s), 'Content-Type': 'application/json'}
    r = srv.req('POST', '/api/jobs', json.dumps(spec(1)).encode(), h)
    assert r.status == 401 and r.json()['code'] == 'tier_recheck'
    new_val, new_s = DQ.session_make({'sub': 'p9', 'tier': 'premium', 'tier_exp': now + 86400}, now - 3500)
    h = {'Cookie': 'ds_session=' + new_val, 'X-CSRF-Token': DQ.csrf_for(new_s), 'Content-Type': 'application/json'}
    assert srv.req('POST', '/api/jobs', json.dumps(spec(1)).encode(), h).status == 201
    # 등급 정보가 오래돼도 편집·조회는 된다(발급만 막음)
    assert srv.req('GET', '/api/me', headers={'Cookie': 'ds_session=' + old_val}).status == 200


# ---------------------------------------------------------------- 중복 방지 (D23)

def test_duplicate_within_window_returns_existing(srv):
    m = srv.login('p1')
    a = m.submit(spec(1))
    assert a.status == 201
    b = m.submit(spec(1))
    assert b.status == 200 and b.json()['duplicate'] is True and b.json()['id'] == a.json()['id']
    # 키 순서만 다른 같은 명세도 같다
    same = {'edits': {'texts': [{'text': '글 1', 'name': '텍스트 2'}]}, 'product_id': 'P1'}
    assert m.submit(same).json()['id'] == a.json()['id']
    c = m.submit(spec(2))
    assert c.status == 201 and c.json()['id'] != a.json()['id']
    other = srv.login('p2').submit(spec(1))                       # 다른 회원은 따로
    assert other.status == 201 and other.json()['id'] != a.json()['id']
    assert srv.req('GET', '/api/me', headers=m.h()).json()['quota']['month_used'] == 2
    # 실패한 작업은 중복으로 보지 않는다(다시 시도 가능)
    while True:
        j = srv.claim()
        srv.req('POST', '/api/worker/%s/fail' % j['id'], b'{"error":"x"}', srv.worker())
        if j['id'] == a.json()['id']:
            break
    assert m.submit(spec(1)).status == 201


def test_duplicate_window_expires(tmp_path):
    s = L.QServer(tmp_path, relax=False, **NO_RATE, DS_DEDUP_SEC=1)
    try:
        m = s.login('p1')
        a = m.submit(spec(1)).json()['id']
        time.sleep(1.3)
        r = m.submit(spec(1))
        assert r.status == 201 and r.json()['id'] != a
    finally:
        s.stop()


# ---------------------------------------------------------------- 요청 속도 제한

def test_member_rate_limit(tmp_path):
    s = L.QServer(tmp_path, relax=False, DS_RATE_IP_PER_MIN=0, DS_RATE_ISSUE_PER_MIN=0)   # 회원 분당 60 (기본)
    try:
        m = s.login('p1')
        codes = [s.req('GET', '/api/me', headers=m.h()).status for _ in range(60)]
        assert codes == [200] * 60
        r = s.req('GET', '/api/me', headers=m.h())
        assert r.status == 429 and r.json()['code'] == 'rate_limited'
        assert 1 <= int(r.header('Retry-After')) <= 2
        assert s.login('p2').status(  # 다른 회원은 영향 없음
            'DS-20260101-000000000000').status == 404
        time.sleep(1.1)                                            # 초당 1회씩 다시 채워짐
        assert s.req('GET', '/api/me', headers=m.h()).status == 200
    finally:
        s.stop()


def test_issue_rate_limit(tmp_path):
    s = L.QServer(tmp_path, relax=False, DS_RATE_IP_PER_MIN=0, DS_RATE_MEMBER_PER_MIN=0, DS_MAX_ACTIVE=1000)   # 발급 분당 5 (기본)
    try:
        m = s.login('p1')
        assert [m.submit(spec(i)).status for i in range(5)] == [201] * 5
        r = m.submit(spec(5))
        assert r.status == 429 and r.json()['code'] == 'rate_limited' and int(r.header('Retry-After')) >= 1
        assert s.req('GET', '/api/me', headers=m.h()).status == 200   # 다른 요청은 계속 된다
    finally:
        s.stop()


def test_ip_rate_limit_behind_proxy(tmp_path):
    s = L.QServer(tmp_path, relax=False, DS_RATE_IP_PER_MIN=10, DS_RATE_MEMBER_PER_MIN=0, DS_TRUST_PROXY=1)
    try:
        h = {'X-Forwarded-For': '198.51.100.1, 203.0.113.5'}      # 마지막 값 = 프록시가 본 주소
        assert [s.req('GET', '/api/me', headers=h).status for _ in range(10)] == [401] * 10
        r = s.req('GET', '/api/me', headers=h)
        assert r.status == 429 and r.header('Retry-After')
        assert s.req('GET', '/api/me', headers={'X-Forwarded-For': '203.0.113.6'}).status == 401
        # 앞쪽 값을 바꿔 사칭해도 마지막 값 기준이라 그대로 막힌다
        assert s.req('GET', '/api/me', headers={'X-Forwarded-For': '1.2.3.4, 203.0.113.5'}).status == 429
        # 작업기는 IP 제한을 받지 않는다(토큰이 맞을 때)
        assert s.req('POST', '/api/worker/claim', b'', s.worker(**h)).status == 204
    finally:
        s.stop()


def test_ip_rate_limit_ignores_xff_without_proxy(tmp_path):
    """DS_TRUST_PROXY가 꺼져 있으면 X-Forwarded-For를 바꿔 가며 보내도 실제 접속 주소로 센다."""
    s = L.QServer(tmp_path, relax=False, DS_RATE_IP_PER_MIN=5, DS_RATE_MEMBER_PER_MIN=0)
    try:
        codes = [s.req('GET', '/api/me', headers={'X-Forwarded-For': '203.0.113.%d' % i}).status for i in range(6)]
        assert codes == [401] * 5 + [429]
        # 작업기 토큰이 틀린 요청은 IP 제한을 받는다(토큰 맞히기 방지)
        assert s.req('POST', '/api/worker/claim', b'', {'Authorization': 'Bearer ' + 'x' * 40}).status == 429
    finally:
        s.stop()


def test_rate_limiter_unit_and_prune():
    rl = DQ.RateLimiter()
    assert [rl.hit('k', 3, now=0) for _ in range(3)] == [0, 0, 0]
    assert rl.hit('k', 3, now=0) == 20                     # 분당 3회 -> 20초마다 1개
    assert rl.hit('k', 3, now=20) == 0
    assert rl.hit('x', 0, now=0) == 0                      # 0 = 끔
    for i in range(1000):
        rl.hit('ip:%d' % i, 60, now=100)
    assert rl.prune(now=161) == 0                          # 60초 넘게 안 쓴 것은 지워 메모리가 늘지 않음


# ---------------------------------------------------------------- DB 정리 (Q5, D10)

def test_db_cleanup_compacts_and_deletes(tmp_path):
    s = L.QServer(tmp_path, relax=False, **NO_RATE, DS_SWEEP_SEC=0.3, DS_SPEC_KEEP_DAYS=0.00002, DS_FAILED_KEEP_DAYS=0.00002)
    try:
        m = s.login('p1')
        jid, _ = s.ready_job(m)
        fid = m.submit(spec(7)).json()['id']
        s.claim()
        s.req('POST', '/api/worker/%s/fail' % fid, b'{"error":"x"}', s.worker())
        time.sleep(2.5)
        con = db(s)
        r = con.execute('SELECT spec,compacted,user,product_id,sha256 FROM jobs WHERE id=?', (jid,)).fetchone()
        assert r['compacted'] == 1 and '안녕' not in r['spec'] and json.loads(r['spec'])['edits_removed'] == {'texts': 1, 'images': 0}
        assert r['user'] == 'p1' and r['product_id'] == 'P1' and r['sha256']          # 발급 기록은 남음
        assert con.execute('SELECT COUNT(*) FROM jobs WHERE id=?', (fid,)).fetchone()[0] == 0   # 실패 행은 지움
        con.close()
    finally:
        s.stop()


def test_db_cleanup_record_keep(tmp_path):
    s = L.QServer(tmp_path, relax=False, **NO_RATE, DS_SWEEP_SEC=0.3, DS_RECORD_KEEP_DAYS=0.00002)
    try:
        m = s.login('p1')
        jid, _ = s.ready_job(m)
        qid = m.submit(spec(5)).json()['id']        # 대기 중인 작업은 지우지 않음
        time.sleep(2.5)
        con = db(s)
        assert con.execute('SELECT COUNT(*) FROM jobs WHERE id=?', (jid,)).fetchone()[0] == 0
        assert con.execute('SELECT COUNT(*) FROM jobs WHERE id=?', (qid,)).fetchone()[0] == 1
        con.close()
        assert not list((s.data / 'files').glob('*.pdf'))
    finally:
        s.stop()


def test_old_db_gets_new_columns(tmp_path):
    """A14 때의 DB(새 열 없음)로 시작해도 열이 추가되고 옛 작업을 조회할 수 있다."""
    d = tmp_path / 'data'
    d.mkdir()
    con = sqlite3.connect(d / 'queue.sqlite')
    con.execute("""CREATE TABLE jobs(id TEXT PRIMARY KEY, user TEXT, product_id TEXT, spec TEXT, status TEXT, created REAL, claimed REAL,
        finished REAL, expires REAL, downloads INTEGER DEFAULT 0, max_dl INTEGER, file TEXT, sha256 TEXT, meta TEXT, error TEXT)""")
    con.execute("INSERT INTO jobs(id,user,product_id,spec,status,created,max_dl) VALUES('J20261201-ABCD1234','p1','P1','{}','queued',?,5)", (time.time(),))
    con.commit(); con.close()
    s = L.QServer(tmp_path)
    try:
        m = s.login('p1')
        r = m.status('J20261201-ABCD1234')
        assert r.status == 200 and r.json()['reissue'] == 0
        cols = {x[1] for x in sqlite3.connect(s.data / 'queue.sqlite').execute('PRAGMA table_info(jobs)')}
        assert {'spec_hash', 'tier', 'issued', 'reissue', 'reissue_pending', 'compacted'} <= cols
    finally:
        s.stop()


def test_bad_settings_refuse_start(tmp_path):
    import subprocess, sys
    for bad in ({'DS_ISSUE_TIERS': 'premium,vip'}, {'DS_RECHECK_URL': 'javascript:alert(1)'}, {'DS_RATE_IP_PER_MIN': 'many'},
                {'DS_DEDUP_SEC': 'nan'}):
        e = L.clean_env(); e.update(L.rand_keys()); e.update(bad)
        p = subprocess.run([sys.executable, '-I', '-B', str(L.QUEUE), '--port', '0', '--data', str(tmp_path / 'd')], env=e, capture_output=True, timeout=20)
        assert p.returncode != 0, bad


def test_settings_table_cli():
    import subprocess, sys
    p = subprocess.run([sys.executable, '-I', '-B', str(L.QUEUE), 'settings'], env=L.clean_env(), capture_output=True, timeout=20)
    out = p.stdout.decode()
    assert p.returncode == 0 and '`DS_LIMIT_PREMIUM_MONTH` | `30`' in out and 'DS_RATE_ISSUE_PER_MIN' in out
