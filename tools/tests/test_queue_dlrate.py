"""wave7: 다운로드 확인 화면·다운로드(/d/…)와 내 작업 목록의 속도 제한을 일반 IP 한도와 따로 센다.

같은 사무실(같은 공인 IP)의 회원 여럿이 일반 IP 한도(DS_RATE_IP_PER_MIN, 분당 60)를 나눠 써서 완료된 파일을 받지 못하던 문제(wave6-R 4번).
로그인 회원의 /d/는 회원별 DS_RATE_DOWNLOAD_PER_MIN + IP 상한 DS_RATE_DOWNLOAD_IP_PER_MIN, 비로그인은 전처럼 일반 IP 한도.
틀린 링크(서명 틀림·남의 작업)는 실패 통(DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN, DS_RATE_DOWNLOAD_FAIL_PER_MIN)에 세고, 통이 비면 링크를 보기 전에 429.
"""
import importlib.util, json, subprocess, sys, time
from pathlib import Path

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

OFFICE = '203.0.113.7'
# 일반 IP 한도만 아주 작게(5), 나머지 접수 한도는 풀어 둔다. 준비 요청은 회원마다 다른 IP에서 보내 사무실 IP의 일반 통을 쓰지 않음
BASE = {'DS_TRUST_PROXY': 1, 'DS_RATE_IP_PER_MIN': 5, 'DS_RATE_MEMBER_PER_MIN': 0, 'DS_RATE_ISSUE_PER_MIN': 0, 'DS_DEDUP_SEC': 0,
        'DS_MAX_ACTIVE': 1000, 'DS_RATE_JOBS_LIST_PER_MIN': 0, 'DS_RATE_STATUS_PER_MIN': 0, 'DS_RATE_IP_MEMBER_PER_MIN': 0}


def xff(ip):
    return {'X-Forwarded-For': ip}


def login(srv, sub, ip):
    tok = L.mint(srv.keys['DS_WIZHOME_KEY'], sub, 'premium')
    r = srv.req('GET', '/auth/handoff?token=' + tok + '&next=/editor', headers=xff(ip))
    assert r.status == 302, (r.status, r.body)
    jar = dict(sc.split(';', 1)[0].split('=', 1) for sc in r.all('Set-Cookie'))
    return L.Member(srv, 'ds_session=' + jar['ds_session'], jar['ds_csrf'], sub)


def ready(srv, m, ip):
    """회원 m의 완료된 작업 하나(준비 요청은 ip에서). -> (작업 번호, /d/ 주소, PDF)"""
    spec = {'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': '글 %d' % time.time_ns()}]}}
    r = m.jreq('POST', '/api/jobs', spec, **xff(ip))
    assert r.status == 201, r.body
    jid = r.json()['id']
    while True:
        j = srv.claim()
        if j['id'] == jid:
            break
        srv.req('POST', '/api/worker/%s/fail' % j['id'], b'{"error":"skip"}', srv.worker())
    pdf = L.fake_pdf()
    assert srv.upload(jid, pdf).status == 200
    st = srv.req('GET', '/api/jobs/' + jid, headers=m.h(**xff(ip))).json()
    return jid, st['download_url'], pdf


def page(srv, m, url, ip):
    return srv.req('GET', url, headers=m.h(**xff(ip)) if m else xff(ip))


def bad_link(url):
    tok = url.split('/d/', 1)[1]
    return '/d/' + tok[:-4] + ('0000' if not tok.endswith('0000') else '1111')   # 서명 끝을 바꿈


def test_office_members_download_while_general_ip_limit_is_used_up(tmp_path):
    # D43(wave8) 뒤로는 로그인 회원의 일반 요청이 회원용 IP 통(DS_RATE_IP_MEMBER_PER_MIN)을 쓰므로 그 통을 작게(5) 두고 같은 상황을 만든다
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_RATE_IP_MEMBER_PER_MIN=5))
    try:
        ms = [login(s, 'of%d' % i, '198.51.100.%d' % (10 + i)) for i in range(6)]
        jobs = [ready(s, m, '198.51.100.%d' % (10 + i)) for i, m in enumerate(ms)]
        # 사무실 IP의 회원 일반 통(분당 5)을 다 씀
        assert [s.req('GET', '/api/me', headers=ms[0].h(**xff(OFFICE))).status for _ in range(5)] == [200] * 5
        assert s.req('GET', '/api/me', headers=ms[0].h(**xff(OFFICE))).status == 429
        # 그래도 같은 IP의 회원 6명 모두 확인 화면·다운로드·작업 목록·상태 조회가 됨
        for m, (jid, url, pdf) in zip(ms, jobs):
            assert page(s, m, url, OFFICE).status == 200
            r = m.download(url, **xff(OFFICE))
            assert r.status == 200 and r.body == pdf
            r = s.req('GET', '/api/jobs?limit=5', headers=m.h(**xff(OFFICE)))
            assert r.status == 200 and [x['id'] for x in r.json()['items']] == [jid]
            assert s.req('GET', '/api/jobs/' + jid, headers=m.h(**xff(OFFICE))).status == 200
        # 일반 요청은 여전히 막힘(일반 한도는 그대로)
        assert s.req('GET', '/api/me', headers=ms[1].h(**xff(OFFICE))).status == 429
        # 본인 확인·위조 방지·로그인은 그대로
        assert page(s, ms[1], jobs[0][1], OFFICE).status == 403
        assert ms[1].download(jobs[0][1], **xff(OFFICE)).status == 403
        assert ms[0].download(jobs[0][1], csrf='', **xff(OFFICE)).status == 403
        assert page(s, None, jobs[0][1], '198.51.100.99').status == 401
    finally:
        s.stop()


def test_member_download_limit(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_RATE_IP_PER_MIN=0, DS_RATE_DOWNLOAD_PER_MIN=4))
    try:
        a, b = login(s, 'dla', '198.51.100.1'), login(s, 'dlb', '198.51.100.2')
        _, ua, _ = ready(s, a, '198.51.100.1')
        _, ub, pb = ready(s, b, '198.51.100.2')
        assert [page(s, a, ua, OFFICE).status for _ in range(4)] == [200] * 4
        r = page(s, a, ua, OFFICE)
        assert r.status == 429 and r.header('Content-Type').startswith('text/html') and int(r.header('Retry-After')) >= 1
        assert a.download(ua, **xff('198.51.100.50')).status == 429          # 회원 기준이라 IP를 바꿔도 같음
        assert page(s, b, ub, OFFICE).status == 200                          # 같은 IP의 다른 회원은 됨
        assert b.download(ub, **xff(OFFICE)).body == pb
    finally:
        s.stop()


def test_download_ip_cap(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_RATE_IP_PER_MIN=0, DS_RATE_DOWNLOAD_IP_PER_MIN=5))
    try:
        a, b = login(s, 'cpa', '198.51.100.1'), login(s, 'cpb', '198.51.100.2')
        _, ua, _ = ready(s, a, '198.51.100.1')
        _, ub, _ = ready(s, b, '198.51.100.2')
        codes = [page(s, m, u, OFFICE).status for m, u in [(a, ua), (b, ub)] * 3]
        assert codes == [200] * 5 + [429]
        assert page(s, a, ua, '198.51.100.60').status == 200                 # 다른 IP는 됨
    finally:
        s.stop()


def test_failed_links_counted_strictly_per_ip(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_RATE_IP_PER_MIN=0, DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN=3,
                                               DS_RATE_DOWNLOAD_FAIL_PER_MIN=100))
    try:
        a = login(s, 'fia', '198.51.100.1')
        _, ua, pa = ready(s, a, '198.51.100.1')
        assert [page(s, a, bad_link(ua), OFFICE).status for _ in range(2)] == [403, 403]
        assert page(s, None, '/d/xyz.0123', OFFICE).status == 403            # 비로그인의 틀린 링크도 셈
        # 실패 3번 뒤: 같은 IP에서는 맞는 링크도 보기 전에 429(대입 중인 IP를 막음)
        r = page(s, a, ua, OFFICE)
        assert r.status == 429 and int(r.header('Retry-After')) >= 1 and r.header('Content-Type').startswith('text/html')
        assert a.download(ua, **xff(OFFICE)).status == 429
        assert page(s, None, bad_link(ua), OFFICE).status == 429
        # 다른 IP는 영향 없음
        assert page(s, a, ua, '198.51.100.70').status == 200
        assert a.download(ua, **xff('198.51.100.70')).body == pa
        # 맞는 링크는 실패로 세지 않음
        for _ in range(5):
            assert page(s, a, ua, '198.51.100.71').status == 200
    finally:
        s.stop()


def test_other_members_link_counted_per_member(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_RATE_IP_PER_MIN=0, DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN=100,
                                               DS_RATE_DOWNLOAD_FAIL_PER_MIN=2))
    try:
        a, b = login(s, 'fma', '198.51.100.1'), login(s, 'fmb', '198.51.100.2')
        _, ua, _ = ready(s, a, '198.51.100.1')
        _, ub, _ = ready(s, b, '198.51.100.2')
        assert [page(s, b, ua, OFFICE).status for _ in range(2)] == [403, 403]   # 남의 링크
        assert page(s, b, ub, OFFICE).status == 429                             # 자기 링크도 잠시 막힘
        assert page(s, b, ub, '198.51.100.80').status == 429                    # IP를 바꿔도(회원 기준)
        assert page(s, a, ua, OFFICE).status == 200                             # 같은 IP의 다른 회원은 됨
    finally:
        s.stop()


def test_not_logged_in_uses_general_ip_limit(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_RATE_IP_PER_MIN=3))
    try:
        a = login(s, 'nla', '198.51.100.1')
        _, ua, _ = ready(s, a, '198.51.100.1')
        assert [page(s, None, ua, OFFICE).status for _ in range(3)] == [401] * 3
        assert page(s, None, ua, OFFICE).status == 429
        assert page(s, a, ua, OFFICE).status == 200                         # 로그인 회원은 별도 한도
        # 비로그인 목록 조회도 일반 한도 -> 429
        assert s.req('GET', '/api/jobs', headers=xff(OFFICE)).status == 429
    finally:
        s.stop()


def test_xff_ignored_without_trust_proxy(tmp_path):
    """DS_TRUST_PROXY=0이면 X-Forwarded-For를 바꿔도 실패 통을 피하지 못함(실제 접속 주소로 셈)."""
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_TRUST_PROXY=0, DS_RATE_IP_PER_MIN=0, DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN=2,
                                               DS_RATE_DOWNLOAD_FAIL_PER_MIN=100))
    try:
        codes = [s.req('GET', '/d/abc.%04d' % i, headers=xff('192.0.2.%d' % i)).status for i in range(3)]
        assert codes == [403, 403, 429]
    finally:
        s.stop()


def test_job_list_member_limit_still_applies(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_RATE_IP_PER_MIN=0, DS_RATE_JOBS_LIST_PER_MIN=3, DS_RATE_STATUS_IP_PER_MIN=1000))
    try:
        a, b = login(s, 'jla', '198.51.100.1'), login(s, 'jlb', '198.51.100.2')
        assert [s.req('GET', '/api/jobs', headers=a.h(**xff(OFFICE))).status for _ in range(4)] == [200, 200, 200, 429]
        assert s.req('GET', '/api/jobs', headers=b.h(**xff(OFFICE))).status == 200
    finally:
        s.stop()


def test_job_list_ip_cap_shared_with_status(tmp_path):
    s = L.QServer(tmp_path, relax=False, **dict(BASE, DS_RATE_IP_PER_MIN=0, DS_RATE_STATUS_IP_PER_MIN=4))
    try:
        a = login(s, 'jca', '198.51.100.1')
        codes = [s.req('GET', '/api/jobs', headers=a.h(**xff(OFFICE))).status for _ in range(5)]
        assert codes == [200] * 4 + [429]
        assert s.req('GET', '/api/jobs', headers=a.h(**xff('198.51.100.90'))).status == 200
    finally:
        s.stop()


def test_rate_limiter_peek_does_not_consume():
    Q = L.load_queue_module('ds_queue_dlrate_unit')
    r = Q.RateLimiter()
    assert r.peek('k', 2, now=0) == 0                 # 처음 보는 열쇠는 가득 찬 통
    assert r.hit('k', 2, now=0) == 0 and r.hit('k', 2, now=0) == 0
    assert r.peek('k', 2, now=0) >= 1 and r.peek('k', 2, now=0) >= 1   # 보기만 해서는 바뀌지 않음
    assert r.peek('k', 2, now=30) == 0                # 30초면 1개 참
    assert r.peek('k', 0, now=0) == 0                 # 0 = 끔


def test_settings_list_new_keys():
    out = subprocess.run([sys.executable, '-I', '-B', str(L.QUEUE), 'settings'], stdout=subprocess.PIPE, timeout=30).stdout.decode('utf8')
    for k, v in (('DS_RATE_DOWNLOAD_PER_MIN', 30), ('DS_RATE_DOWNLOAD_IP_PER_MIN', 600), ('DS_RATE_DOWNLOAD_FAIL_PER_MIN', 5),
                 ('DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN', 10)):
        assert '`%s` | `%s`' % (k, v) in out, k
