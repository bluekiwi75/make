"""D43(wave8): 일반 IP 한도를 비로그인용(DS_RATE_IP_PER_MIN, ip:)과 로그인 회원용(DS_RATE_IP_MEMBER_PER_MIN, ipm:)으로 나눔.

- 로그인 회원의 일반 요청: IP별 회원용 상한(ipm:) + 회원별(m:). 비로그인 통(ip:)을 쓰지 않음.
- 비로그인 요청(세션 없음, 틀린·만료 쿠키, 로그인 넘겨받기): IP별 ip:. 회원용 통을 쓰지 않음.
- 관리자 세션(ds_admin)만 있는 /admin 요청: 따로 통(admip:, DS_RATE_ADMIN_IP_PER_MIN).
- 429가 난 통의 종류를 요청 기록 한 줄에 남김("limit=ipm").
비밀값은 시험마다 무작위(test_queue_lib.rand_keys).
"""
import base64, hashlib, hmac, importlib.util, json, re, secrets, subprocess, sys, time, urllib.parse
from pathlib import Path

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)
_pspec = importlib.util.spec_from_file_location('ds_test_queue_previews_helpers', Path(__file__).with_name('test_queue_previews.py'))
P = importlib.util.module_from_spec(_pspec); _pspec.loader.exec_module(P)

OFFICE = '203.0.113.7'
# 한도 시험에 필요한 것만 남기고 나머지 접수 한도는 풀어 둔다
BASE = {'DS_TRUST_PROXY': 1, 'DS_RATE_IP_PER_MIN': 5, 'DS_RATE_IP_MEMBER_PER_MIN': 0, 'DS_RATE_MEMBER_PER_MIN': 0,
        'DS_RATE_ISSUE_PER_MIN': 0, 'DS_DEDUP_SEC': 0, 'DS_MAX_ACTIVE': 1000, 'DS_RATE_PREVIEW_PER_MIN': 0, 'DS_RATE_PREVIEW_IP_PER_MIN': 0,
        'DS_RATE_TEMPLATE_PER_MIN': 0, 'DS_RATE_STATUS_PER_MIN': 0, 'DS_RATE_STATUS_IP_PER_MIN': 0, 'DS_RATE_JOBS_LIST_PER_MIN': 0}


def xff(ip):
    return {'X-Forwarded-For': ip}


def login(srv, sub, ip, tier='premium'):
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], sub, tier)
    r = srv.req('GET', '/auth/handoff?token=' + tok + '&next=/editor', headers=xff(ip))
    assert r.status == 302, (r.status, r.body)
    jar = dict(sc.split(';', 1)[0].split('=', 1) for sc in r.all('Set-Cookie'))
    return L.Member(srv, 'ds_session=' + jar['ds_session'], jar['ds_csrf'], sub)


def guest(srv, ip, path='/api/config', **h):
    return srv.req('GET', path, headers=dict(xff(ip), **h))


def me(srv, m, ip):
    return srv.req('GET', '/api/me', headers=m.h(**xff(ip)))


def start(tmp_path, **env):
    return P.start(tmp_path, relax=False, **dict(BASE, **{k: v for k, v in env.items()}))


def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def forged_session(key, sub='1001', exp_delta=3600):
    """서버와 같은 형식의 세션 쿠키 값(시험이 서명 키를 알고 만듦). exp_delta<0이면 만료된 세션"""
    now = int(time.time())
    s = {'sub': sub, 'tier': 'premium', 'tier_exp': None, 'tchk': now, 'iat': now - 10, 'exp': now + exp_delta, 'n': secrets.token_urlsafe(16)}
    body = b64u(json.dumps(s, separators=(',', ':')).encode())
    return body + '.' + b64u(hmac.new(key.encode(), ('sess.' + body).encode(), hashlib.sha256).digest())


# ① 비로그인 요청으로 ip: 통을 다 써도 같은 IP 회원의 /api/me·미리보기 요청·접수는 된다
def test_guest_bucket_used_up_members_still_work(tmp_path):
    s = start(tmp_path)
    try:
        a = login(s, 'ip-a', '198.51.100.1')
        assert [guest(s, OFFICE).status for _ in range(5)] == [200] * 5
        r = guest(s, OFFICE)
        assert r.status == 429 and int(r.header('Retry-After')) >= 1 and r.json()['code'] == 'rate_limited'
        assert me(s, a, OFFICE).status == 200
        assert s.req('GET', '/api/config', headers=a.h(**xff(OFFICE))).status == 200      # 회원이 부르면 회원 통
        r = a.jreq('POST', '/api/previews', P.spec('사무실'), **xff(OFFICE))
        assert r.status == 202, r.body
        P.finish(s)
        r = a.jreq('POST', '/api/jobs', dict(P.spec('사무실'), preview_id=r.json()['id'], ack_preview=True), **xff(OFFICE))
        assert r.status == 201, r.body
        # 같은 사무실의 다른 회원도 지금 로그인한 세션이면 됨. 로그인 넘겨받기 자체는 비로그인 요청이라 막힘(60에서 정상)
        b = login(s, 'ip-b', '198.51.100.2')
        assert me(s, b, OFFICE).status == 200
        tok = L.mint(s.keys['DS_WIZHOME_KEY'], 'ip-c')
        assert s.req('GET', '/auth/handoff?token=' + tok, headers=xff(OFFICE)).status == 429
        time.sleep(0.3)
        assert re.search(r'"GET /api/config" 429 limit=ip$', s.log(), re.M) and re.search(r'"GET /auth/handoff" 429 limit=ip$', s.log(), re.M)
    finally:
        s.stop()


# ② 회원 요청을 아무리 보내도 비로그인 통은 줄지 않는다
def test_member_requests_do_not_drain_guest_bucket(tmp_path):
    s = start(tmp_path, DS_RATE_IP_PER_MIN=3)
    try:
        a = login(s, 'ip-d', '198.51.100.3')
        assert all(me(s, a, OFFICE).status == 200 for _ in range(25))
        assert [guest(s, OFFICE).status for _ in range(4)] == [200, 200, 200, 429]
    finally:
        s.stop()


# ③ 서명이 틀리거나 만료된 쿠키는 비로그인으로 센다(회원용 넓은 통을 쓰지 못함)
def test_bad_or_expired_cookie_counts_as_guest(tmp_path):
    s = start(tmp_path, DS_RATE_IP_PER_MIN=4)
    try:
        key = s.keys['DS_SESSION_KEY']
        good = forged_session(key, 'ip-e')
        expired = forged_session(key, 'ip-e', exp_delta=-5)
        tampered = good[:-3] + ('AAA' if not good.endswith('AAA') else 'BBB')
        other_key = forged_session(secrets.token_urlsafe(32), 'ip-e')
        codes = [s.req('GET', '/api/me', headers=dict(xff(OFFICE), Cookie='ds_session=' + c)).status
                 for c in (expired, tampered, other_key, 'x.y')]
        assert codes == [401] * 4                                  # 로그인 아님
        assert s.req('GET', '/api/me', headers=dict(xff(OFFICE), Cookie='ds_session=' + expired)).status == 429   # 비로그인 통(4) 다 씀
        assert s.req('GET', '/api/me', headers=dict(xff(OFFICE), Cookie='ds_session=' + good)).status == 200      # 맞는 세션은 회원 통
        # 단위: session_read가 None을 돌려줌
        L.DQ.CFG['session_keys'] = [key]
        assert L.DQ.session_read(good)['sub'] == 'ip-e'
        assert all(L.DQ.session_read(v) is None for v in (expired, tampered, other_key, 'x.y', '', '..'))
    finally:
        s.stop()


# ④ 회원 한도는 IP를 바꿔도 회원 기준
def test_member_limit_follows_member_not_ip(tmp_path):
    s = start(tmp_path, DS_RATE_IP_PER_MIN=0, DS_RATE_MEMBER_PER_MIN=4)
    try:
        a, b = login(s, 'ip-f', '198.51.100.4'), login(s, 'ip-g', '198.51.100.5')
        assert [me(s, a, '198.51.100.%d' % (20 + i)).status for i in range(4)] == [200] * 4
        r = me(s, a, '198.51.100.99')
        assert r.status == 429 and int(r.header('Retry-After')) >= 1
        assert me(s, b, '198.51.100.20').status == 200
    finally:
        s.stop()


# ⑤ 회원용 IP 상한을 넘으면 429 + Retry-After, 다른 IP와 비로그인 통은 영향 없음, 기록에 통 종류
def test_member_ip_cap(tmp_path):
    s = start(tmp_path, DS_RATE_IP_PER_MIN=3, DS_RATE_IP_MEMBER_PER_MIN=4)
    try:
        a, b = login(s, 'ip-h', '198.51.100.6'), login(s, 'ip-i', '198.51.100.7')
        codes = [me(s, m, OFFICE).status for m in (a, b, a, b, a)]
        assert codes == [200] * 4 + [429]
        r = me(s, b, OFFICE)
        assert r.status == 429 and int(r.header('Retry-After')) >= 1 and r.json()['code'] == 'rate_limited'
        assert me(s, a, '198.51.100.60').status == 200             # 다른 IP는 됨
        assert guest(s, OFFICE).status == 200                      # 비로그인 통은 따로
        time.sleep(0.3)
        log = s.log()
        assert '"GET /api/me" 429 limit=ipm' in log, log[-800:]
        assert 'ip-h' not in log and 'ip-i' not in log            # 회원 번호를 새로 남기지 않음
    finally:
        s.stop()


# ⑥ DS_TRUST_PROXY=0이면 X-Forwarded-For를 바꿔도 상한을 피하지 못함
def test_untrusted_xff_cannot_dodge(tmp_path):
    s = start(tmp_path, DS_TRUST_PROXY=0, DS_RATE_IP_PER_MIN=3, DS_RATE_IP_MEMBER_PER_MIN=3)
    try:
        a = login(s, 'ip-j', '198.51.100.8')
        assert [me(s, a, '198.51.100.%d' % (30 + i)).status for i in range(4)] == [200, 200, 200, 429]
        assert [guest(s, '198.51.100.%d' % (40 + i)).status for i in range(3)][-1] == 429   # 로그인 1번이 이미 1개 씀
    finally:
        s.stop()


# ⑦ 로그인 토큰 대입(틀린 토큰 반복)은 비로그인 통(기본 60)에서 막힘. 같은 IP의 로그인 회원은 계속 됨
def test_login_token_guessing_blocked_at_default(tmp_path):
    env = dict(BASE)
    env.pop('DS_RATE_IP_PER_MIN')
    env.pop('DS_RATE_IP_MEMBER_PER_MIN')
    s = P.start(tmp_path, relax=False, **env)
    try:
        a = login(s, 'ip-k', '198.51.100.9')
        t0, codes = time.time(), []
        for _ in range(90):
            r = s.req('GET', '/auth/handoff?token=' + secrets.token_urlsafe(40), headers=xff(OFFICE))
            codes.append(r.status)
            if r.status == 429:
                break
        took = time.time() - t0
        assert codes[-1] == 429 and set(codes[:-1]) == {401}, codes
        assert len(codes) - 1 <= 60 + int(took) + 1                # 분당 60(+ 그동안 채워진 몫)
        assert me(s, a, OFFICE).status == 200
        r = s.req('POST', '/auth/handoff', urllib.parse.urlencode({'token': 'x'}).encode(),
                  dict(xff(OFFICE), **{'Content-Type': 'application/x-www-form-urlencoded'}))
        assert r.status == 429
    finally:
        s.stop()


def test_admin_session_has_own_bucket(tmp_path):
    akey = secrets.token_urlsafe(32)
    s = start(tmp_path, DS_RATE_IP_PER_MIN=2, DS_RATE_ADMIN_IP_PER_MIN=3, DS_ADMIN_KEY=akey)
    try:
        r = s.req('POST', '/admin/login', urllib.parse.urlencode({'key': akey}).encode(),
                  dict(xff(OFFICE), **{'Content-Type': 'application/x-www-form-urlencoded'}))
        assert r.status == 303
        adm = 'ds_admin=' + [c.split(';', 1)[0].split('=', 1)[1] for c in r.all('Set-Cookie') if c.startswith('ds_admin=')][0]
        assert guest(s, OFFICE).status == 200
        assert guest(s, OFFICE).status == 429                       # 비로그인 통(2) 다 씀(로그인 POST 1 + 1)
        assert [guest(s, OFFICE, '/admin', Cookie=adm).status for _ in range(4)] == [200, 200, 200, 429]
        assert guest(s, OFFICE, '/admin', Cookie='ds_admin=x.y').status == 429          # 틀린 관리자 쿠키는 비로그인 통
        r = guest(s, '198.51.100.77', '/admin', Cookie='ds_admin=x.y')
        assert r.status == 404
    finally:
        s.stop()


def test_settings_and_config_defaults(tmp_path):
    out = subprocess.run([sys.executable, '-I', '-B', str(L.QUEUE), 'settings'], stdout=subprocess.PIPE, env=L.clean_env(), timeout=30).stdout.decode()
    row = [l for l in out.splitlines() if '`DS_RATE_IP_MEMBER_PER_MIN`' in l]
    assert row and '`600`' in row[0]
    assert '비로그인' in [l for l in out.splitlines() if '`DS_RATE_IP_PER_MIN`' in l][0] and '`60`' in out
    assert '`DS_RATE_ADMIN_IP_PER_MIN`' in out and '`DS_TERMS_VERSION`' in out and '`DS_PREVIEW_DAY_MAX_FREE`' in out
    # ds_config(A03)의 같은 이름 설정과 기본값이 같다
    sys.path.insert(0, str(L.TOOLS))
    import ds_config
    defaults = {env: d for env, _, d, _, _, _ in L.DQ.SETTINGS}
    for k, (d, _) in ds_config.DEFAULTS.items():
        env = 'DS_' + k.upper()
        if env in defaults and env.startswith(('DS_RATE_', 'DS_TERMS', 'DS_PREVIEW_DAY')):
            assert (d or '') == defaults[env], env
    for env in ('DS_RATE_IP_MEMBER_PER_MIN', 'DS_RATE_DOWNLOAD_PER_MIN', 'DS_RATE_DOWNLOAD_IP_PER_MIN', 'DS_RATE_DOWNLOAD_FAIL_PER_MIN',
                'DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN', 'DS_TERMS_VERSION'):
        assert env[3:].lower() in ds_config.DEFAULTS, env


def test_bad_setting_values_refuse_start(tmp_path):
    for bad in ({'DS_RATE_IP_MEMBER_PER_MIN': 'many'}, {'DS_RATE_IP_MEMBER_PER_MIN': '-1'}, {'DS_RATE_ADMIN_IP_PER_MIN': '-5'}):
        e = L.clean_env(); e.update(L.rand_keys()); e.update(bad)
        r = subprocess.run([sys.executable, '-I', '-B', str(L.QUEUE), '--port', '0', '--data', str(tmp_path / 'd')],
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e, timeout=30)
        assert r.returncode != 0 and list(bad)[0] in (r.stderr + r.stdout).decode(), bad
