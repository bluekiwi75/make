"""A30 관리자 화면: 기본 꺼짐, 관리자 아니면 404, 현황 항목, 재처리, 편집 글자 가림·보기 기록, 감사 기록, 이스케이프, CSRF."""
import base64, importlib.util, json, re, secrets, sqlite3, subprocess, sys, time, urllib.parse
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

XSS = '<script>alert(1)</script>'
QUIET = {'DS_BACKLOG_ALERT': 0, 'DS_DISK_FREE_ALERT': 0}


def db(s):
    con = sqlite3.connect(s.data / 'queue.sqlite')
    con.row_factory = sqlite3.Row
    return con


def audit(s):
    with db(s) as con:
        return [dict(r) for r in con.execute('SELECT * FROM admin_audit ORDER BY id')]


class Admin:
    def __init__(self, srv, cookie, extra_cookie=''):
        self.srv, self.cookie, self.extra = srv, cookie, extra_cookie
        self.csrf = None

    def h(self, **x):
        c = 'ds_admin=' + self.cookie + ('; ' + self.extra if self.extra else '')
        return dict({'Cookie': c}, **x)

    def get(self, path):
        r = self.srv.req('GET', path, headers=self.h())
        m = re.search(rb'name="csrf" value="([^"]+)"', r.body)
        if m:
            self.csrf = m.group(1).decode()
        return r

    def post(self, path, csrf=True, **form):
        if csrf is True:
            form.setdefault('csrf', self.csrf)
        elif csrf:
            form['csrf'] = csrf
        return self.srv.req('POST', path, urllib.parse.urlencode(form).encode(), self.h(**{'Content-Type': 'application/x-www-form-urlencoded'}))


def login(srv, key, cookie=''):
    h = {'Content-Type': 'application/x-www-form-urlencoded'}
    if cookie:
        h['Cookie'] = cookie
    return srv.req('POST', '/admin/login', urllib.parse.urlencode({'key': key}).encode(), h)


def admin_login(srv, member_cookie=''):
    r = login(srv, srv.admin_key, member_cookie)
    assert r.status == 303, r.body
    sc = r.header('Set-Cookie')
    assert 'HttpOnly' in sc and 'Secure' in sc and 'SameSite=Strict' in sc and 'Path=/admin' in sc
    a = Admin(srv, sc.split(';', 1)[0].split('=', 1)[1], member_cookie)
    assert a.get('/admin').status == 200
    return a


def start(tmp_path, **env):
    key = secrets.token_urlsafe(32)
    s = L.QServer(tmp_path, DS_ADMIN_KEY=key, **dict(QUIET, **env))
    s.admin_key = key
    return s


@pytest.fixture
def srv(tmp_path):
    s = start(tmp_path)
    yield s
    s.stop()


NOT_FOUND = {'error': '없는 주소'}


def test_off_by_default(tmp_path):
    s = L.QServer(tmp_path)
    try:
        for path in ('/admin', '/admin/login', '/admin/audit', '/admin/jobs/DS-20261203-000000000000'):
            r = s.req('GET', path)
            assert r.status == 404 and r.json() == NOT_FOUND
        r = login(s, 'x' * 40)
        assert r.status == 404 and r.json() == NOT_FOUND
        assert '관리자 화면' not in s.out
    finally:
        s.stop()


def test_non_admin_gets_same_404(srv):
    m = srv.login('1001', 'gold')
    forged_body = base64.urlsafe_b64encode(json.dumps({'n': 'x', 'exp': time.time() + 999}).encode()).rstrip(b'=').decode()
    for cookie in (None, m.cookie, 'ds_admin=' + forged_body + '.AAAA', 'ds_admin=garbage'):
        for path in ('/admin', '/admin/audit', '/admin/jobs/DS-20261203-000000000000'):
            r = srv.req('GET', path, headers={'Cookie': cookie} if cookie else {})
            assert r.status == 404 and r.json() == NOT_FOUND, (cookie, path)
        r = srv.req('POST', '/admin/jobs/DS-20261203-000000000000/requeue', b'csrf=x',
                    {'Content-Type': 'application/x-www-form-urlencoded', **({'Cookie': cookie} if cookie else {})})
        assert r.status == 404
    # 로그인 화면만 있고, 틀린 키는 403 + 기록
    assert srv.req('GET', '/admin/login').status == 200
    assert login(srv, 'wrong-' + 'x' * 40).status == 403
    assert [a['action'] for a in audit(srv)] == ['login_fail']


def test_expired_admin_cookie(tmp_path):
    s = start(tmp_path, DS_ADMIN_TTL=60)
    try:
        a = admin_login(s)
        body, sig = a.cookie.split('.')
        d = json.loads(base64.urlsafe_b64decode(body + '=' * (-len(body) % 4)))
        d['exp'] = time.time() - 1
        nb = base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b'=').decode()
        assert s.req('GET', '/admin', headers={'Cookie': 'ds_admin=%s.%s' % (nb, sig)}).status == 404    # 서명이 안 맞음
    finally:
        s.stop()


def test_dashboard_shows_required_items(srv):
    m = srv.login('1001')
    jid, _ = srv.ready_job(m, L.fake_pdf(5000))
    srv.req('POST', '/api/worker/%s/meta' % jid, json.dumps({'warnings': ['해상도 낮음'], 'preflight': [{'item': '잉크 총량(TAC)', 'result': 'warn', 'detail': '320%'}]}).encode(),
            srv.worker(**{'Content-Type': 'application/json'}))
    j2 = m.submit({'product_id': 'P2'}).json()['id']
    assert srv.claim()['id'] == j2
    srv.req('POST', '/api/worker/%s/fail' % j2, json.dumps({'error': XSS, 'hold': True}).encode(), srv.worker())
    srv.req('POST', '/api/worker/heartbeat', json.dumps({'worker': 'w' + XSS, 'jobs': []}).encode(), srv.worker(**{'Content-Type': 'application/json'}))
    with db(srv) as con:
        con.execute("UPDATE outbox SET status='dead', last_error=? WHERE kind='ops_failed'", (XSS,))
    a = admin_login(srv)
    r = a.get('/admin')
    html = r.body.decode()
    assert r.status == 200
    assert "default-src 'none'" in r.header('Content-Security-Policy') and r.header('X-Frame-Options') == 'DENY'
    assert r.header('Cache-Control') == 'no-store'
    assert '상태별 작업 수' in html and '<td>hold</td><td>1</td>' in html and '<td>ready</td><td>1</td>' in html
    assert '작업기' in html and 'w&lt;script&gt;' in html                       # 작업기 마지막 응답 시각
    assert '디스크' in html and '여유' in html and '보관 중인 결과 PDF' in html
    assert '알림 편지함' in html and 'dead 1건' in html and '다시 보내기' in html
    assert '최근 작업 100건' in html and jid in html and j2 in html
    assert re.search(r'%s</a></td><td class="mono">P1</td><td>ready</td><td>\d+초</td><td>2</td>' % jid, html)   # 걸린 시간, 경고 수
    assert '다시 대기열에 넣기' in html
    assert '<script>' not in html and XSS not in html
    assert '1001' not in html                                                    # 회원 번호를 목록에 내지 않음


def test_job_detail_hides_edits_until_reveal_and_logs(srv):
    m = srv.login('1001')
    secret = '홍길동 010-9999-0000 ' + XSS
    jid = m.submit({'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': secret}]}}).json()['id']
    assert srv.claim()['id'] == jid
    srv.req('POST', '/api/worker/%s/fail' % jid, json.dumps({'error': '검사 보류 ' + XSS, 'hold': True}).encode(), srv.worker())
    a = admin_login(srv)
    r = a.get('/admin/jobs/' + jid)
    html = r.body.decode()
    assert r.status == 200
    assert '홍길동' not in html and '010-9999' not in html and '1001' not in html   # 기본은 가림
    assert '글자 1칸' in html and '보기 (접근 기록에 남음)' in html
    assert '검사 보류 &lt;script&gt;' in html and XSS not in html                   # 보류 사유(검사 결과 보기)
    # CSRF 없거나 틀리면 403, 보이지 않음
    assert a.post('/admin/jobs/%s/reveal' % jid, csrf=False).status == 403
    assert a.post('/admin/jobs/%s/reveal' % jid, csrf='x' * 32).status == 403
    r = a.post('/admin/jobs/%s/reveal' % jid)
    html = r.body.decode()
    assert r.status == 200 and '홍길동 010-9999-0000 &lt;script&gt;' in html and XSS not in html and '1001' in html
    acts = [(x['action'], x['target']) for x in audit(srv)]
    assert ('view_job', jid) in acts and ('reveal_edits', jid) in acts
    assert acts.count(('reveal_edits', jid)) == 1                                   # CSRF 실패는 보기로 기록되지 않음
    r = a.get('/admin/audit')
    assert r.status == 200 and 'reveal_edits' in r.body.decode() and jid in r.body.decode()


def test_requeue_failed_and_hold_only(srv):
    m = srv.login('1001')
    j_ok, _ = srv.ready_job(m)
    jf = m.submit({'product_id': 'P2'}).json()['id']
    assert srv.claim()['id'] == jf
    srv.req('POST', '/api/worker/%s/fail' % jf, b'{"error":"x"}', srv.worker())
    a = admin_login(srv)
    assert a.post('/admin/jobs/%s/requeue' % jf, csrf=False).status == 403
    assert m.status(jf).json()['status'] == 'failed'
    r = a.post('/admin/jobs/%s/requeue' % jf)
    assert r.status == 200
    st = m.status(jf).json()
    assert st['status'] == 'queued' and st['error'] is None
    assert a.post('/admin/jobs/%s/requeue' % j_ok).status == 409                 # ready는 안 됨
    assert m.status(j_ok).json()['status'] == 'ready'
    # 다시 실패하면 회원 알림이 새로 한 번 더(재처리 회차가 다름)
    assert srv.claim()['id'] == jf
    srv.req('POST', '/api/worker/%s/fail' % jf, b'{"error":"y"}', srv.worker())
    with db(srv) as con:
        assert con.execute("SELECT COUNT(*) FROM outbox WHERE kind='failed' AND job_id=?", (jf,)).fetchone()[0] == 2
        assert con.execute('SELECT requeues FROM jobs WHERE id=?', (jf,)).fetchone()[0] == 1
    acts = [(x['action'], x['target']) for x in audit(srv)]
    assert ('requeue', jf) in acts and ('requeue_refused', j_ok) in acts


def test_outbox_retry_and_logout(srv):
    m = srv.login('1001')
    srv.ready_job(m)
    with db(srv) as con:
        con.execute("UPDATE outbox SET status='dead', attempts=4")
        oid = con.execute('SELECT id FROM outbox').fetchone()[0]
    a = admin_login(srv)
    assert a.post('/admin/outbox/%d/retry' % oid).status == 200
    with db(srv) as con:
        assert con.execute('SELECT status, attempts FROM outbox WHERE id=?', (oid,)).fetchone()[:] == ('pending', 0)
    r = a.post('/admin/logout')
    assert r.status == 200 and 'Max-Age=0' in r.header('Set-Cookie')
    assert [x['action'] for x in audit(srv)] == ['login', 'outbox_retry', 'logout']


def test_admin_subs_requires_member_session(tmp_path):
    s = start(tmp_path, DS_ADMIN_SUBS='9001')
    try:
        assert s.req('GET', '/admin/login').status == 404                         # 관리자 회원으로 로그인하지 않았으면 로그인 화면도 없음
        other = s.login('1001')
        assert s.req('GET', '/admin/login', headers={'Cookie': other.cookie}).status == 404
        assert login(s, s.admin_key, other.cookie).status == 404
        boss = s.login('9001', 'none')
        a = admin_login(s, boss.cookie)
        # 같은 관리자 쿠키라도 회원 세션이 없으면 404
        assert s.req('GET', '/admin', headers={'Cookie': 'ds_admin=' + a.cookie}).status == 404
        assert s.req('GET', '/admin', headers={'Cookie': 'ds_admin=%s; %s' % (a.cookie, other.cookie)}).status == 404
        assert audit(s)[0]['who'] == 'key:9001'
    finally:
        s.stop()


def test_login_rate_limited(tmp_path):
    s = start(tmp_path, DS_ADMIN_LOGIN_PER_MIN=3)
    try:
        codes = [login(s, 'bad' * 12).status for _ in range(5)]
        assert codes[:3] == [403, 403, 403] and codes[3] == 429
        assert login(s, s.admin_key).status == 429                               # 맞는 키여도 잠시 막힘
    finally:
        s.stop()


@pytest.mark.parametrize('bad', ['short', 'SAME'])
def test_bad_admin_key_refuses_start(tmp_path, bad):
    keys = L.rand_keys()
    env = L.clean_env()
    env.update(keys)
    env['DS_ADMIN_KEY'] = keys['DS_SESSION_KEY'] if bad == 'SAME' else 'x' * 10
    p = subprocess.run([sys.executable, '-I', '-B', str(L.QUEUE), '--port', '0', '--data', str(tmp_path / 'd')],
                       env=env, capture_output=True, timeout=30)
    assert p.returncode != 0
    assert keys['DS_SESSION_KEY'].encode() not in p.stderr + p.stdout
