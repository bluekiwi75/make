"""A14 인증 계층: 위즈홈 서명 토큰 -> 세션 쿠키, X-User 사칭 제거, 위조 방지 토큰, 비밀값 분리."""
import base64, hashlib, hmac, importlib.util, json, secrets, subprocess, sys, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)
DQ = L.DQ


@pytest.fixture(scope='module')
def srv(tmp_path_factory):
    s = L.QServer(tmp_path_factory.mktemp('auth'))
    yield s
    s.stop()


def b64(d):
    return base64.urlsafe_b64encode(json.dumps(d, separators=(',', ':')).encode()).rstrip(b'=').decode()


def raw_jwt(header, claims, key, digest=hashlib.sha256):
    hp = b64(header) + '.' + b64(claims)
    sig = base64.urlsafe_b64encode(hmac.new(key.encode(), hp.encode(), digest).digest()).rstrip(b'=').decode() if key else ''
    return hp + '.' + sig


def claims(**over):
    now = int(time.time())
    c = {'iss': 'wizhome', 'aud': 'ds', 'sub': '1001', 'tier': 'premium', 'tier_exp': now + 86400,
         'iat': now, 'exp': now + 300, 'jti': secrets.token_hex(16)}
    for k, v in over.items():
        if v is None: c.pop(k, None)
        else: c[k] = v
    return c


def handoff(srv, tok):
    return srv.req('GET', '/auth/handoff?token=' + tok)


def bad_tokens(srv):
    k = srv.keys['DS_WIZHOME_KEY']
    now = int(time.time())
    H = {'alg': 'HS256', 'typ': 'JWT'}
    return {
        'signature_other_key': (raw_jwt(H, claims(), secrets.token_urlsafe(32)), 'signature'),
        'signature_worker_token': (raw_jwt(H, claims(), srv.keys['DS_WORKER_TOKEN']), 'signature'),
        'signature_session_key': (raw_jwt(H, claims(), srv.keys['DS_SESSION_KEY']), 'signature'),
        'alg_none': (raw_jwt({'alg': 'none', 'typ': 'JWT'}, claims(), None), 'alg'),
        'alg_None_case': (raw_jwt({'alg': 'None'}, claims(), None), 'alg'),
        'alg_hs512': (raw_jwt({'alg': 'HS512'}, claims(), k, hashlib.sha512), 'alg'),
        'alg_rs256': (raw_jwt({'alg': 'RS256'}, claims(), k), 'alg'),
        'alg_missing': (raw_jwt({'typ': 'JWT'}, claims(), k), 'alg'),
        'expired': (raw_jwt(H, claims(iat=now - 400, exp=now - 100), k), 'expired'),
        'aud_wrong': (raw_jwt(H, claims(aud='wizhome'), k), 'aud'),
        'aud_missing': (raw_jwt(H, claims(aud=None), k), 'aud'),
        'iss_wrong': (raw_jwt(H, claims(iss='evil'), k), 'iss'),
        'iat_future': (raw_jwt(H, claims(iat=now + 600, exp=now + 800), k), 'iat_future'),
        'lifetime_too_long': (raw_jwt(H, claims(exp=now + 86400), k), 'lifetime'),
        'sub_missing': (raw_jwt(H, claims(sub=None), k), 'sub'),
        'sub_email': (raw_jwt(H, claims(sub='kim@example.com'), k), 'sub'),
        'sub_not_string': (raw_jwt(H, claims(sub=1001), k), 'sub'),
        'tier_unknown': (raw_jwt(H, claims(tier='vip'), k), 'tier'),
        'tier_missing': (raw_jwt(H, claims(tier=None), k), 'tier'),
        'jti_missing': (raw_jwt(H, claims(jti=None), k), 'jti'),
        'exp_string': (raw_jwt(H, claims(exp=str(now + 300)), k), 'claims'),
        'garbage': ('abc.def.ghi', 'format'),
        'two_parts': ('abc.def', 'format'),
    }


@pytest.mark.parametrize('case', list(bad_tokens(type('S', (), {'keys': L.rand_keys()})()).keys()))
def test_handoff_rejects(srv, case):
    tok, why = bad_tokens(srv)[case]
    r = handoff(srv, tok)
    assert r.status == 401, (case, r.body)
    assert r.json()['code'] == why
    assert r.all('Set-Cookie') == []


def test_tampered_payload_rejected(srv):
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], '1001')
    h, p, s = tok.split('.')
    c = json.loads(base64.urlsafe_b64decode(p + '=='))
    c['sub'] = '9999'                                    # 다른 회원으로 바꿔치기
    r = handoff(srv, h + '.' + b64(c) + '.' + s)
    assert r.status == 401 and r.json()['code'] == 'signature'


def test_replay_jti_rejected(srv):
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], '1001')
    assert handoff(srv, tok).status == 302
    r = handoff(srv, tok)
    assert r.status == 401 and r.json()['code'] == 'replay'


def test_success_sets_cookie_and_redirects(srv):
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], '1001')
    r = srv.req('GET', '/auth/handoff?token=%s&next=/editor?p=677252W' % tok)
    assert r.status == 302 and r.header('Location') == '/editor?p=677252W'
    assert tok not in r.header('Location')
    sc = r.all('Set-Cookie')
    sess = [c for c in sc if c.startswith('ds_session=')][0]
    attrs = [a.strip() for a in sess.split(';')]
    assert 'HttpOnly' in attrs and 'Secure' in attrs and 'SameSite=Lax' in attrs and 'Path=/' in attrs
    csrf = [c for c in sc if c.startswith('ds_csrf=')][0]
    assert 'HttpOnly' not in csrf and 'Secure' in csrf           # 화면 스크립트가 읽어 헤더로 보냄
    assert r.header('Cache-Control') == 'no-store' and r.header('Referrer-Policy') == 'no-referrer'


def test_handoff_post_form(srv):
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], '1001')
    r = srv.req('POST', '/auth/handoff', ('token=%s&next=%%2Fmine' % tok).encode(),
                {'Content-Type': 'application/x-www-form-urlencoded'})
    assert r.status == 302 and r.header('Location') == '/mine'


@pytest.mark.parametrize('nxt', ['//evil.example/x', 'https://evil.example/', '/\\evil.example', 'javascript:alert(1)', '/a\r\nSet-Cookie:x=1', '/a\x00b'])
def test_open_redirect_blocked(srv, nxt):
    import urllib.parse
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], '1001')
    r = srv.req('GET', '/auth/handoff?token=%s&next=%s' % (tok, urllib.parse.quote(nxt, safe='')))
    assert r.status == 302 and r.header('Location') == '/'


def test_next_non_ascii(srv):
    import urllib.parse
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], '1001')
    r = srv.req('GET', '/auth/handoff?token=%s&next=%s' % (tok, urllib.parse.quote('/편집?p=가')))
    assert r.status == 302 and r.header('Location') == '/%ED%8E%B8%EC%A7%91?p=%EA%B0%80'


def test_tokens_not_in_log(srv):
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], '1001')
    handoff(srv, tok)
    m = srv.login('1001')
    jid, url = srv.ready_job(m)
    srv.req('GET', url, headers=m.h())
    log = srv.log()
    assert '/auth/handoff' in log                       # 로그는 남되
    assert tok not in log and tok.split('.')[2] not in log
    assert url[3:] not in log and m.cookie.split('=', 1)[1] not in log
    for v in srv.keys.values():
        assert v not in log


def test_x_user_ignored_by_default(srv):
    """기본(개발 모드 꺼짐)에서는 X-User만 보낸 요청은 401."""
    assert 'X-User' not in srv.out and '개발용 인증' not in srv.out
    h = {'X-User': '1001', 'Content-Type': 'application/json'}
    assert srv.req('POST', '/api/jobs', b'{"product_id":"P1"}', h).status == 401
    m = srv.login('1001')
    jid, url = srv.ready_job(m)
    assert srv.req('GET', '/api/jobs/' + jid, headers={'X-User': '1001'}).status == 401
    assert srv.req('GET', url, headers={'X-User': '1001'}).status == 401
    assert srv.req('GET', '/api/me', headers={'X-User': '1001'}).status == 401


def test_dev_auth_mode(tmp_path):
    s = L.QServer(tmp_path, DS_DEV_AUTH=1)
    try:
        assert '개발용 인증 켜짐' in s.out
        h = {'X-User': 'dev1', 'Content-Type': 'application/json'}
        r = s.req('POST', '/api/jobs', b'{"product_id":"P1"}', h)
        assert r.status == 201
        assert s.req('GET', '/api/jobs/' + r.json()['id'], headers={'X-User': 'dev1'}).status == 200
        assert s.req('GET', '/api/jobs/' + r.json()['id'], headers={'X-User': 'dev2'}).status == 404
        assert s.req('POST', '/api/jobs', b'{"product_id":"P1"}', {'X-User': 'a' * 65}).status == 401   # 형식 밖
    finally:
        s.stop()


def test_csrf_required_for_writes(srv):
    m = srv.login('1001')
    body = json.dumps({'product_id': 'P1'}).encode()
    ct = {'Content-Type': 'application/json'}
    r = srv.req('POST', '/api/jobs', body, dict(m.h(), **ct))
    assert r.status == 403 and r.json()['code'] == 'csrf'
    r = srv.req('POST', '/api/jobs', body, dict(m.h(), **ct, **{'X-CSRF-Token': 'x' * 32}))
    assert r.status == 403
    other = srv.login('1002')
    r = srv.req('POST', '/api/jobs', body, dict(m.h(), **ct, **{'X-CSRF-Token': other.csrf}))   # 남의 csrf
    assert r.status == 403
    r = srv.req('POST', '/api/jobs', body, dict(m.h(True), **ct))
    assert r.status == 201
    me = srv.req('GET', '/api/me', headers=m.h()).json()
    assert me['sub'] == '1001' and me['tier'] == 'premium' and me['csrf'] == m.csrf


def test_other_member_cannot_see_or_download(srv):
    a = srv.login('2001')
    b = srv.login('2002')
    jid, url = srv.ready_job(a)
    assert srv.req('GET', '/api/jobs/' + jid, headers=b.h()).status == 404
    r = srv.req('GET', url, headers=b.h())
    assert r.status == 403 and not r.body.startswith(b'%PDF')
    assert srv.req('HEAD', url, headers=b.h()).status == 403
    assert a.status(jid).json()['downloads'] == 0
    assert srv.req('GET', url, headers=a.h()).status == 200


def test_forged_session_cookie(srv):
    a = srv.login('3001')
    jid, url = srv.ready_job(a)
    val = a.cookie.split('=', 1)[1]
    body, sig = val.split('.')
    s = json.loads(base64.urlsafe_b64decode(body + '=='))
    s['sub'] = '3001'
    s2 = dict(s, sub='3001', exp=s['exp'] + 10)
    forged = b64(dict(s, sub='3002'))
    for bad in [forged + '.' + sig, b64(s2) + '.' + sig, val[:-2] + 'AA', 'garbage', body]:
        assert srv.req('GET', url, headers={'Cookie': 'ds_session=' + bad}).status == 401
    # 다른 키(링크 키·위즈홈 키)로 서명한 세션 쿠키
    for k in ('DS_LINK_KEY', 'DS_WIZHOME_KEY'):
        sg = base64.urlsafe_b64encode(hmac.new(srv.keys[k].encode(), ('sess.' + body).encode(), hashlib.sha256).digest()).rstrip(b'=').decode()
        assert srv.req('GET', url, headers={'Cookie': 'ds_session=%s.%s' % (body, sg)}).status == 401


def test_forged_download_link(srv):
    a = srv.login('4001')
    jid, url = srv.ready_job(a)
    tok = url[3:]
    b, sig = tok.rsplit('.', 1)
    body = base64.urlsafe_b64decode(b + '==').decode()
    jid2, exp = body.rsplit('.', 1)
    longer = base64.urlsafe_b64encode(('%s.%d' % (jid2, int(exp) + 86400 * 365)).encode()).rstrip(b'=').decode()
    assert srv.req('GET', '/d/%s.%s' % (longer, sig), headers=a.h()).status == 403      # 만료 늘리기
    assert srv.req('GET', '/d/%s.%s' % (b, '0' * 32), headers=a.h()).status == 403


def test_worker_routes_need_bearer(srv):
    m = srv.login('5001')
    assert srv.req('POST', '/api/worker/claim', b'', m.h(True)).status == 401
    assert srv.req('POST', '/api/worker/claim', b'', {'Authorization': 'Bearer ' + srv.keys['DS_WIZHOME_KEY']}).status == 401
    assert srv.req('POST', '/api/worker/claim', b'', {'X-User': 'x'}).status == 401


def test_logout(srv):
    m = srv.login('6001')
    assert srv.req('POST', '/auth/logout', b'', m.h()).status == 403          # csrf 필요
    r = srv.req('POST', '/auth/logout', b'', m.h(True))
    assert r.status == 200 and any('Max-Age=0' in c for c in r.all('Set-Cookie'))


def _start_fail(tmp_path, keys):
    e = L.clean_env(); e.update(keys)
    p = subprocess.run([sys.executable, '-I', '-B', str(L.QUEUE), '--port', '0', '--data', str(tmp_path / 'd')],
                       env=e, capture_output=True, timeout=20)
    return p.returncode, (p.stdout + p.stderr).decode('utf8', 'replace')


def test_startup_refuses_shared_or_missing_keys(tmp_path):
    k = L.rand_keys()
    rc, out = _start_fail(tmp_path, dict(k, DS_LINK_KEY=k['DS_SESSION_KEY']))
    assert rc != 0 and '서로 같습니다' in out and 'DS_LINK_KEY' in out
    rc, out = _start_fail(tmp_path, dict(k, DS_WORKER_TOKEN=k['DS_WIZHOME_KEY']))
    assert rc != 0 and '서로 같습니다' in out
    rc, out = _start_fail(tmp_path, dict(k, DS_SESSION_KEY_OLD=k['DS_WIZHOME_KEY']))
    assert rc != 0 and '서로 같습니다' in out
    kk = dict(k); kk.pop('DS_WIZHOME_KEY')
    rc, out = _start_fail(tmp_path, kk)
    assert rc != 0 and 'DS_WIZHOME_KEY' in out
    rc, out = _start_fail(tmp_path, dict(k, DS_LINK_KEY='short'))
    assert rc != 0


def test_key_rotation(tmp_path):
    """교체 기간: *_OLD 에 이전 값을 두면 이전 키로 만든 토큰·작업기 토큰도 받는다."""
    old = L.rand_keys()
    new = L.rand_keys()
    keys = dict(new, DS_WIZHOME_KEY_OLD=old['DS_WIZHOME_KEY'], DS_WORKER_TOKEN_OLD=old['DS_WORKER_TOKEN'])
    s = L.QServer(tmp_path, keys=keys)
    try:
        assert handoff(s, L.mint(old['DS_WIZHOME_KEY'])).status == 302
        assert handoff(s, L.mint(new['DS_WIZHOME_KEY'])).status == 302
        assert s.req('POST', '/api/worker/claim', b'', {'Authorization': 'Bearer ' + old['DS_WORKER_TOKEN']}).status == 204
        assert handoff(s, L.mint(L.rand_keys()['DS_WIZHOME_KEY'])).status == 401
    finally:
        s.stop()


def test_session_expiry_unit():
    """세션 쿠키 만료와 위조 방지 토큰 (모듈 함수 직접 시험)."""
    DQ.CFG.update(session_keys=[secrets.token_urlsafe(32)], session_ttl=3600)
    now = time.time()
    val, s = DQ.session_make({'sub': '1', 'tier': 'gold'}, now)
    assert DQ.session_read(val, now + 10)['sub'] == '1'
    assert DQ.session_read(val, now + 3601) is None
    assert DQ.csrf_ok(s, DQ.csrf_for(s)) and not DQ.csrf_ok(s, '') and not DQ.csrf_ok(dict(s, n='x'), DQ.csrf_for(s))


def test_devtoken_cli(tmp_path):
    k = L.rand_keys()
    e = L.clean_env(); e['DS_WIZHOME_KEY'] = k['DS_WIZHOME_KEY']
    p = subprocess.run([sys.executable, '-I', '-B', str(L.QUEUE), 'devtoken', '--sub', '77', '--tier', 'gold'], env=e, capture_output=True, timeout=20)
    tok = p.stdout.decode().strip()
    c = DQ.verify_member_token(tok, [k['DS_WIZHOME_KEY']])
    assert c['sub'] == '77' and c['tier'] == 'gold'
