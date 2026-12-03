"""A29 알림 발송 틀 (D21): 보낼 편지함(outbox)에 사건이 정확히 한 번 생기는지, 어댑터(log·smtp·webhook)와 재시도·dead,
회원 이메일·편집 글자가 편지함·로그에 남지 않는지, 사이트 안 알림 API.

실제 외부 전송은 하지 않는다: smtp는 이 파일의 가짜 메일 서버(127.0.0.1), webhook·회원 주소 조회도 127.0.0.1의 가짜 서버.
"""
import base64, hashlib, hmac, http.server, importlib.util, json, os, re, secrets, socketserver, sqlite3, subprocess, sys, threading, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)
_nspec = importlib.util.spec_from_file_location('ds_notify_under_test', L.TOOLS / 'ds_notify.py')
N = importlib.util.module_from_spec(_nspec); _nspec.loader.exec_module(N)

QUIET = {'DS_BACKLOG_ALERT': 0, 'DS_DISK_FREE_ALERT': 0}
SECRET_TEXT = '홍길동 010-1234-5678 <b>'


def db(s):
    con = sqlite3.connect(s.data / 'queue.sqlite')
    con.row_factory = sqlite3.Row
    return con


def outbox(s, **where):
    sql = 'SELECT * FROM outbox' + (' WHERE ' + ' AND '.join('%s=?' % k for k in where) if where else '') + ' ORDER BY id'
    with db(s) as con:
        return [dict(r) for r in con.execute(sql, tuple(where.values()))]


def wait_for(fn, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        v = fn()
        if v:
            return v
        time.sleep(0.2)
    return fn()


def spec(pid='P1', text=SECRET_TEXT):
    return {'product_id': pid, 'edits': {'texts': [{'name': '텍스트 2', 'text': text}]}}


def fail(srv, jid, hold=False, error='오류'):
    return srv.req('POST', '/api/worker/%s/fail' % jid, json.dumps({'error': error, 'hold': hold}).encode(), srv.worker())


@pytest.fixture
def srv(tmp_path):
    s = L.QServer(tmp_path, **QUIET)
    yield s
    s.stop()


# ---------------------------------------------------------------- 사건이 정확히 한 번

def test_ready_failed_hold_events_exactly_once(srv):
    m = srv.login('1001')
    jid, url = srv.ready_job(m)
    rows = outbox(srv, kind='ready')
    assert len(rows) == 1
    r = rows[0]
    assert r['audience'] == 'member' and r['sub'] == '1001' and r['job_id'] == jid and r['status'] == 'pending'
    p = json.loads(r['payload'])
    assert p['link'] == url and p['link'].startswith('/d/')         # 확인 화면 주소(파일 주소 아님)
    assert p['issue_id'] == jid and isinstance(p['expires'], float)
    # 같은 작업으로 다시 업로드·실패 보고가 와도(상태가 rendering이 아니므로) 새 줄이 생기지 않음
    srv.upload(jid, L.fake_pdf())
    fail(srv, jid)
    assert len(outbox(srv, job_id=jid)) == 1

    j2 = m.submit(spec('P2')).json()['id']
    assert srv.claim()['id'] == j2
    assert fail(srv, j2, error='명세 오류: ' + SECRET_TEXT).status == 200
    assert fail(srv, j2).status == 200                                # 두 번째 보고는 무시
    j3 = m.submit(spec('P3')).json()['id']
    assert srv.claim()['id'] == j3
    fail(srv, j3, hold=True)
    kinds = sorted((r['kind'], r['job_id']) for r in outbox(srv) if r['job_id'] in (j2, j3))
    assert kinds == sorted([('failed', j2), ('ops_failed', j2), ('hold', j3), ('ops_failed', j3)])
    ops = [r for r in outbox(srv, kind='ops_failed')]
    assert all(r['sub'] is None and r['audience'] == 'ops' for r in ops)
    # 회원이 입력한 글자·실패 사유 문장은 편지함 어디에도 없음
    with db(srv) as con:
        dump = json.dumps([dict(r) for r in con.execute('SELECT * FROM outbox')], ensure_ascii=False)
    assert '홍길동' not in dump and '010-1234' not in dump and '명세 오류' not in dump


def test_reissue_events(srv):
    m = srv.login('1001')
    jid, _ = srv.ready_job(m)
    with db(srv) as con:
        con.execute("UPDATE jobs SET status='expired', file=NULL WHERE id=?", (jid,))
    assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
    assert srv.claim()['id'] == jid
    fail(srv, jid)                          # 재발급 실패 -> reissue_failed (failed 아님)
    assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
    assert srv.claim()['id'] == jid
    fail(srv, jid)                          # 같은 차수의 두 번째 요청이 또 실패해도 새 사건(요청 번호가 다름)
    rf = outbox(srv, kind='reissue_failed')
    assert len(rf) == 2 and len({r['event_key'] for r in rf}) == 2
    assert json.loads(rf[0]['payload'])['issue_id'] == jid + '-R1'
    assert not outbox(srv, kind='failed') and not outbox(srv, kind='ops_failed')
    assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
    assert srv.claim()['id'] == jid
    assert srv.upload(jid, L.fake_pdf()).status == 200
    ready = outbox(srv, kind='ready')
    assert [json.loads(r['payload'])['issue_id'] for r in ready] == [jid, jid + '-R1']


def test_expiring_notice_once_only_if_not_downloaded(tmp_path):
    srv = L.QServer(tmp_path, DS_TTL_SEC=8, DS_EXPIRY_NOTICE_SEC=5, **QUIET)
    try:
        m = srv.login('1001')
        j1, _ = srv.ready_job(m)
        j2, url2 = srv.ready_job(m, L.fake_pdf(3000))
        assert m.download(url2).status == 200                 # 받은 것은 안내하지 않음
        rows = wait_for(lambda: outbox(srv, kind='expiring'))
        time.sleep(2.5)                                       # 정리 스레드가 몇 번 더 돌아도
        rows = outbox(srv, kind='expiring')
        assert [r['job_id'] for r in rows] == [j1]
        assert json.loads(rows[0]['payload'])['link'].startswith('/d/')
    finally:
        srv.stop()


def test_ops_alerts_once_per_incident(tmp_path):
    srv = L.QServer(tmp_path, DS_WORKER_DOWN_SEC=1, DS_BACKLOG_ALERT=2, DS_DISK_FREE_ALERT=0.9999)
    try:
        hb = lambda: srv.req('POST', '/api/worker/heartbeat', b'{"worker":"render-1","jobs":[]}', srv.worker(**{'Content-Type': 'application/json'}))
        assert hb().status == 200
        m = srv.login('1001')
        for i in range(3):
            assert m.submit(spec('P%d' % i)).status == 201
        assert wait_for(lambda: outbox(srv, kind='ops_worker_down'))
        assert wait_for(lambda: outbox(srv, kind='ops_backlog'))
        time.sleep(3)                                          # 상태가 계속돼도 다시 넣지 않음
        assert len(outbox(srv, kind='ops_worker_down')) == 1
        assert len(outbox(srv, kind='ops_backlog')) == 1
        assert len(outbox(srv, kind='ops_disk_low')) == 1
        p = json.loads(outbox(srv, kind='ops_backlog')[0]['payload'])
        assert p['count'] == 3 and p['limit'] == 2
        # 작업기가 돌아오면 해제, 다시 끊기면 새 사건 1건
        assert hb().status == 200
        assert wait_for(lambda: [r for r in outbox(srv, kind='ops_worker_down')] and len(outbox(srv, kind='ops_worker_down')) == 2, 10)
        with db(srv) as con:
            assert con.execute("SELECT active FROM ops_state WHERE key='backlog'").fetchone()[0] == 1
    finally:
        srv.stop()


def test_notify_off(tmp_path):
    srv = L.QServer(tmp_path, DS_NOTIFY=0, **QUIET)
    try:
        m = srv.login()
        srv.ready_job(m)
        assert outbox(srv) == []
    finally:
        srv.stop()


# ---------------------------------------------------------------- 사이트 안 알림

def test_site_notifications_api(srv):
    a, b = srv.login('1001'), srv.login('2002')
    j1, _ = srv.ready_job(a)
    j2 = a.submit(spec('P2')).json()['id']
    assert srv.claim()['id'] == j2
    fail(srv, j2, hold=True)
    r = a.jreq('GET', '/api/notifications')
    assert r.status == 200
    d = r.json()
    assert [i['kind'] for i in d['items']] == ['hold', 'ready'] and d['unseen'] == 2
    assert d['items'][1]['issue_id'] == j1 and d['items'][1]['title']
    assert 'payload' not in d['items'][0] and 'sub' not in d['items'][0]
    assert b.jreq('GET', '/api/notifications').json() == {'items': [], 'unseen': 0}      # 남의 알림은 안 보임
    assert all(i['kind'] not in N.OPS_KINDS for i in d['items'])                            # 운영 알림은 회원에게 안 보임
    assert b.jreq('POST', '/api/notifications/seen', {'upto': 10 ** 6}).json()['marked'] == 0
    assert a.jreq('POST', '/api/notifications/seen', {'upto': d['items'][1]['id']}).json()['marked'] == 1
    assert a.jreq('GET', '/api/notifications').json()['unseen'] == 1
    assert a.srv.req('POST', '/api/notifications/seen', b'{"upto":1}', a.h(**{'Content-Type': 'application/json'})).status == 403   # CSRF 없음
    assert a.jreq('POST', '/api/notifications/seen', {'upto': 'x'}).status == 400
    assert srv.req('GET', '/api/notifications').status == 401


# ---------------------------------------------------------------- 발송기와 어댑터

def compose_all_kinds():
    out = {}
    for k in N.KINDS:
        row = {'kind': k, 'payload': json.dumps({'issue_id': 'DS-20261203-ABCDEF012345', 'product_id': 'P1', 'expires': 1.8e9,
                                                 'link': '/d/abc.def', 'status': 'failed', 'worker': 'w1', 'last_seen': 1.8e9,
                                                 'down_min': 5, 'count': 21, 'limit': 20, 'since': 1.8e9, 'free_pct': '8.0', 'limit_pct': '10'})}
        out[k] = N.compose(row, 'https://ds.example')
    return out


def test_templates_render_and_have_no_ads():
    for k, (subj, text) in compose_all_kinds().items():
        assert subj and '\n' not in subj
        assert '{' not in subj + text and '}' not in subj + text, k
        for ad in ('할인', '이벤트', '쿠폰', '혜택', '광고', '추천', '구독하세요', '무료 체험'):
            assert ad not in subj + text, (k, ad)
        if k in ('ready', 'expiring'):
            assert 'https://ds.example/d/abc.def' in text
        if k in N.MEMBER_KINDS:
            assert '자동' in text                                 # 자동 발송 안내임을 밝힘


def test_compose_rejects_odd_links_and_control_chars():
    row = {'kind': 'ready', 'payload': json.dumps({'issue_id': 'X\r\nBcc: a@b.c', 'link': 'https://evil.example/x', 'expires': 1.8e9})}
    subj, text = N.compose(row, 'https://ds.example')
    assert '\r' not in subj and '\n' not in subj and 'evil' not in text


class FakeSMTP(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, refuse=(), mail_code=None):
        self.msgs, self.refuse, self.mail_code, self.auth = [], set(refuse), mail_code, []
        super().__init__(('127.0.0.1', 0), SMTPHandler)


class SMTPHandler(socketserver.StreamRequestHandler):
    def handle(self):
        w = lambda s: (self.wfile.write((s + '\r\n').encode()), self.wfile.flush())
        w('220 fake ESMTP')
        rcpts, frm = [], None
        while True:
            line = self.rfile.readline()
            if not line:
                return
            cmd = line.decode('utf8', 'replace').strip()
            up = cmd.upper()
            if up.startswith('EHLO'):
                w('250-fake'); w('250-AUTH PLAIN'); w('250 8BITMIME')
            elif up.startswith('HELO'):
                w('250 fake')
            elif up.startswith('AUTH PLAIN'):
                self.server.auth.append(cmd[11:]); w('235 ok')
            elif up.startswith('MAIL FROM'):
                if self.server.mail_code:
                    w('%d busy' % self.server.mail_code)
                else:
                    frm = cmd; rcpts = []; w('250 ok')
            elif up.startswith('RCPT TO'):
                addr = re.search(r'<([^>]*)>', cmd).group(1)
                if addr in self.server.refuse:
                    w('550 5.1.1 <%s> no such user' % addr)
                else:
                    rcpts.append(addr); w('250 ok')
            elif up == 'DATA':
                w('354 go')
                data = b''
                while True:
                    l = self.rfile.readline()
                    if l in (b'.\r\n', b'.\n', b''):
                        break
                    data += l
                self.server.msgs.append((frm, list(rcpts), data)); w('250 queued')
            elif up == 'QUIT':
                w('221 bye'); return
            elif up in ('RSET', 'NOOP'):
                w('250 ok')
            else:
                w('502 no')


def serve(srv):
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class LookupHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        s = self.server
        s.calls.append(self.path)
        if self.headers.get('Authorization') != 'Bearer ' + s.key:
            self.send_response(401); self.end_headers(); return
        sub = self.path.split('sub=', 1)[-1]
        if sub in s.book:
            body = json.dumps({'email': s.book[sub]}).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json'); self.send_header('Content-Length', str(len(body)))
            self.end_headers(); self.wfile.write(body)
        else:
            self.send_response(404); self.send_header('Content-Length', '0'); self.end_headers()


def lookup_server(book):
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), LookupHandler)
    s.book, s.key, s.calls = book, secrets.token_urlsafe(32), []
    return serve(s)


def make_events(srv):
    m1, m2 = srv.login('1001'), srv.login('3003')
    j1, _ = srv.ready_job(m1)
    j2, _ = srv.ready_job(m2)
    j3 = m1.submit(spec('P7')).json()['id']
    assert srv.claim()['id'] == j3
    fail(srv, j3, hold=True)        # hold(회원 1001) + ops_failed
    return j1, j2, j3


def test_smtp_adapter_sends_via_lookup_and_never_stores_address(srv, tmp_path):
    make_events(srv)
    fake = serve(FakeSMTP(refuse={'nobody3003@example.com'}))
    book = {'1001': 'member1001@example.com', '3003': 'nobody3003@example.com'}
    look = lookup_server(book)
    logs = []
    try:
        ad = N.SmtpAdapter('127.0.0.1', fake.server_address[1], 'none', 'dsbot', secrets.token_urlsafe(20), 'noreply@ds.example',
                           ['ops@ds.example'], N.UrlLookup('http://127.0.0.1:%d/lookup' % look.server_address[1], look.key))
        st = N.run_once(str(srv.data / 'queue.sqlite'), ad, base_url='https://ds.example', log=logs.append)
    finally:
        fake.shutdown(); look.shutdown()
    # 회원 1001: ready + hold, 3003: ready(수신 거부 -> 바로 dead), 운영자: ops_failed
    assert st == {'sent': 3, 'retry': 0, 'dead': 1}
    rc = sorted(tuple(r) for _, r, _ in fake.msgs)
    assert rc == [('member1001@example.com',), ('member1001@example.com',), ('ops@ds.example',)]
    assert all(b'Auto-Submitted: auto-generated' in d for _, _, d in fake.msgs)
    assert fake.auth, 'AUTH 사용'
    import email
    msgs = [email.message_from_bytes(d) for _, _, d in fake.msgs]
    texts = [mm.get_payload(decode=True).decode('utf8') for mm in msgs]
    assert any('https://ds.example/d/' in t for t in texts)
    assert all(SECRET_TEXT not in t and '홍길동' not in t for t in texts)
    dead = outbox(srv, status='dead')
    assert len(dead) == 1 and dead[0]['last_error'] == 'SMTPRecipientsRefused' and dead[0]['sub'] == '3003'
    # 이메일 주소가 DB(WAL 포함)·서버 로그·발송기 로그 어디에도 없음
    blob = b''.join(p.read_bytes() for p in srv.data.rglob('*') if p.is_file())
    for addr in book.values():
        assert addr.encode() not in blob
        assert addr not in srv.log() and addr not in '\n'.join(logs)


def test_retry_three_times_then_dead(srv):
    make_events(srv)
    fake = serve(FakeSMTP(mail_code=451))         # 일시 오류
    db_path = str(srv.data / 'queue.sqlite')
    try:
        ad = N.SmtpAdapter('127.0.0.1', fake.server_address[1], 'none', sender='noreply@ds.example', ops_to=['ops@ds.example'])
        now = time.time()
        results = []
        for i in range(6):          # 재시도 간격(1·5·15분)을 시계를 앞당겨 흉내
            results.append(N.run_once(db_path, ad, now=now + i * 2000))
    finally:
        fake.shutdown()
    ops = outbox(srv, kind='ops_failed')[0]
    assert ops['status'] == 'dead' and ops['attempts'] == 4 and ops['last_error'] == 'SMTPSenderRefused_451'
    # 회원 알림은 주소 조회 수단이 없으므로 첫 시도에 dead(재시도해도 소용없음)
    assert {r['status'] for r in outbox(srv, audience='member')} == {'dead'}
    assert {r['last_error'] for r in outbox(srv, audience='member')} == {'no_lookup'}
    assert results[0]['retry'] == 1 and results[3]['dead'] == 1 and results[4] == {'sent': 0, 'retry': 0, 'dead': 0}


def test_retry_respects_delay(srv):
    make_events(srv)
    db_path = str(srv.data / 'queue.sqlite')

    class Flaky:
        name = 'flaky'
        calls = 0

        def send(self, msg):
            Flaky.calls += 1
            raise N.TempSendError('boom')
    now = time.time()
    N.run_once(db_path, Flaky(), now=now, delays=(60, 300, 900))
    n1 = Flaky.calls
    N.run_once(db_path, Flaky(), now=now + 30, delays=(60, 300, 900))    # 아직 1분 안 됨
    assert Flaky.calls == n1
    N.run_once(db_path, Flaky(), now=now + 61, delays=(60, 300, 900))
    assert Flaky.calls == 2 * n1


def test_log_adapter_is_dry_run_and_masks_links(srv, tmp_path):
    make_events(srv)
    out = tmp_path / 'notify.log'
    st = N.run_once(str(srv.data / 'queue.sqlite'), N.LogAdapter(str(out)), base_url='https://ds.example')
    assert st['sent'] == 4 and st['dead'] == 0
    lines = [json.loads(l) for l in out.read_text('utf8').splitlines()]
    assert len(lines) == 4 and all(l['sent'] is False and l['note'] == 'dry-run' for l in lines)
    text = out.read_text('utf8')
    assert '/d/…' in text and not re.search(r'/d/[A-Za-z0-9]', text)       # 링크(서명값) 가림
    assert SECRET_TEXT not in text
    assert oct(out.stat().st_mode & 0o777) == '0o600'
    # 두 번 돌려도 다시 보내지 않음
    assert N.run_once(str(srv.data / 'queue.sqlite'), N.LogAdapter(str(out)))['sent'] == 0


def test_two_senders_do_not_double_send(srv):
    make_events(srv)
    db_path = str(srv.data / 'queue.sqlite')
    got = []
    lock = threading.Lock()

    class Slow:
        name = 'slow'

        def send(self, msg):
            time.sleep(0.05)
            with lock:
                got.append(msg['id'])
    ts = [threading.Thread(target=N.run_once, args=(db_path, Slow())) for _ in range(3)]
    for t in ts: t.start()
    for t in ts: t.join()
    assert sorted(got) == sorted(set(got)) and len(got) == 4


class HookHandler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers['Content-Length'])
        body = self.rfile.read(n)
        self.server.got.append((self.headers, body))   # 머리말 이름은 대소문자 구분 없이
        code = self.server.codes.pop(0) if self.server.codes else 200
        self.send_response(code); self.send_header('Content-Length', '0'); self.end_headers()


def test_webhook_adapter_signs_and_sends_sub_only(srv):
    make_events(srv)
    hook = http.server.ThreadingHTTPServer(('127.0.0.1', 0), HookHandler)
    hook.got, hook.codes = [], [503]
    serve(hook)
    key = secrets.token_urlsafe(32)
    try:
        ad = N.WebhookAdapter('http://127.0.0.1:%d/hook' % hook.server_address[1], key)
        st = N.run_once(str(srv.data / 'queue.sqlite'), ad)
        assert st == {'sent': 3, 'retry': 1, 'dead': 0}
    finally:
        hook.shutdown()
    for h, body in hook.got[1:]:
        ts = h.get('X-DS-Timestamp')
        assert h.get('X-DS-Signature') == 'sha256=' + hmac.new(key.encode(), ts.encode() + b'.' + body, hashlib.sha256).hexdigest()
        d = json.loads(body)
        assert set(d) == {'id', 'kind', 'audience', 'sub', 'subject', 'text'}
        assert '@' not in json.dumps(d)


def test_adapter_config_guards(tmp_path):
    with pytest.raises(SystemExit):
        N.SmtpAdapter('smtp.example.com', 25, 'none', sender='a@b.c')            # 암호화 없는 외부 메일 서버 거부
    with pytest.raises(SystemExit):
        N.SmtpAdapter('127.0.0.1', 25, 'none', sender='')
    with pytest.raises(SystemExit):
        N.WebhookAdapter('http://example.com/hook', 'k' * 40)                     # https만(시험용 127.0.0.1 제외)
    with pytest.raises(SystemExit):
        N.WebhookAdapter('https://example.com/hook', 'short')
    assert isinstance(N.adapter_from_env(str(tmp_path), {}), N.LogAdapter)       # 기본 = 드라이런
    with pytest.raises(SystemExit):
        N.adapter_from_env(str(tmp_path), {'DS_NOTIFY_ADAPTER': 'sms'})


def test_cli_once_and_status(srv, tmp_path):
    make_events(srv)
    env = {k: v for k, v in os.environ.items() if not k.startswith('DS_')}
    env['DS_NOTIFY_LOG'] = str(tmp_path / 'cli.log')
    p = subprocess.run([sys.executable, '-I', '-B', str(L.TOOLS / 'ds_notify.py'), '--data', str(srv.data), '--once'],
                       env=env, capture_output=True, timeout=60)
    assert p.returncode == 0, p.stderr
    assert '드라이런' in p.stderr.decode()
    assert len((tmp_path / 'cli.log').read_text('utf8').splitlines()) == 4
    p = subprocess.run([sys.executable, '-I', '-B', str(L.TOOLS / 'ds_notify.py'), '--data', str(srv.data), '--status'],
                       env=env, capture_output=True, timeout=60)
    assert json.loads(p.stdout) == {'sent': 4}
