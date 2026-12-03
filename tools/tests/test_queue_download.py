"""A16 다운로드 확인 화면, 만료 화면, 재발급 요청 (D08, D09)."""
import hashlib, importlib.util, json, re, sqlite3, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

META = {'warnings': ['원본 글꼴 "SD산돌" 대신 대체 글꼴을 썼습니다'],
        'preflight': [{'item': '잉크 총량(TAC)', 'result': 'warn', 'detail': '최대 320% (한도 300%)'},
                      {'item': '이미지 해상도', 'result': 'warn', 'detail': '최저 180ppi (기준 250)'},
                      {'item': '페이지 크기', 'result': 'ok', 'detail': '정상'}],
        'bleed_fill': 'mirror', 'font_substituted': True}


def ready(srv, m, meta=None, pdf=None):
    """접수 -> 점유 -> 메타 -> 업로드."""
    jid = m.submit({'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': '글 %d' % time.time_ns()}]}}).json()['id']
    while True:
        j = srv.claim()
        if j['id'] == jid:
            break
        srv.req('POST', '/api/worker/%s/fail' % j['id'], b'{"error":"skip"}', srv.worker())
    pdf = pdf or L.fake_pdf()
    if meta is not None:
        assert srv.req('POST', '/api/worker/%s/meta' % jid, json.dumps(meta).encode(), srv.worker(**{'Content-Type': 'application/json'})).status == 200
    assert srv.upload(jid, pdf).status == 200
    return jid, m.status(jid).json()['download_url'], pdf


def text(r):
    return r.body.decode('utf8')


@pytest.fixture
def srv(tmp_path):
    s = L.QServer(tmp_path)          # 다운로드 5회, 7일 (기본값)
    yield s
    s.stop()


def test_get_page_does_not_count_and_shows_info(srv):
    m = srv.login('d1')
    jid, url, pdf = ready(srv, m, META)
    for _ in range(3):
        r = srv.req('GET', url, headers=m.h())
        assert r.status == 200
    assert srv.req('HEAD', url, headers=m.h()).status == 200
    assert m.status(jid).json()['downloads'] == 0                  # 화면은 몇 번 열어도 횟수 불변
    h = text(r)
    assert r.header('Content-Type') == 'text/html; charset=utf-8'
    assert r.header('Cache-Control') == 'no-store' and r.header('X-Content-Type-Options') == 'nosniff'
    assert "default-src 'none'" in r.header('Content-Security-Policy') and r.header('Referrer-Policy') == 'no-referrer'
    assert r.header('X-Frame-Options') == 'DENY'
    assert jid in h and '남은 횟수' in h and '5회 (전체 5회)' in h and '받을 수 있는 기한' in h
    for word in ('잉크 총량', '최대 320%', '해상도', '180ppi', '도련 자동 확장', '글꼴 대체', '대체 글꼴'):
        assert word in h, word
    assert '정상' not in h                                          # ok 항목은 경고로 보이지 않음
    assert '인쇄 적합' not in h and '참고용' in h
    assert 'method="post"' in h and ('value="%s"' % m.csrf) in h   # 단추는 POST + 위조 방지 값
    assert '<script' not in h.lower()


def test_post_sends_file_and_counts_only_then(srv):
    m = srv.login('d2')
    jid, url, pdf = ready(srv, m)
    for i in range(5):
        r = m.download(url)
        assert r.status == 200 and r.body == pdf, i
        assert r.header('Content-Type') == 'application/pdf'
        assert r.header('Cache-Control') == 'no-store' and r.header('X-Content-Type-Options') == 'nosniff'
        assert r.header('X-Content-SHA256') == hashlib.sha256(pdf).hexdigest()
        assert m.status(jid).json()['downloads'] == i + 1
        page = srv.req('GET', url, headers=m.h())
        if i < 4:
            assert ('%d회 (전체 5회)' % (4 - i)) in text(page)
    r = m.download(url)                                              # 6번째
    assert r.status == 429 and r.header('Content-Type').startswith('text/html') and not r.body.startswith(b'%PDF')
    assert '횟수' in text(r) and '재발급' in text(r)
    assert srv.req('GET', url, headers=m.h()).status == 429          # 화면도 횟수 끝 안내
    assert m.status(jid).json()['downloads'] == 5


def test_post_needs_csrf_and_owner(srv):
    a = srv.login('d3')
    b = srv.login('d4')
    jid, url, pdf = ready(srv, a)
    assert a.download(url, csrf='').status == 403
    assert a.download(url, csrf='x' * 32).status == 403
    assert a.download(url, csrf=b.csrf).status == 403                # 남의 위조 방지 값
    r = b.download(url)                                              # 남의 쿠키
    assert r.status == 403 and not r.body.startswith(b'%PDF')
    assert srv.req('GET', url, headers=b.h()).status == 403
    r = srv.req('POST', url, b'csrf=' + a.csrf.encode(), {'Content-Type': 'application/x-www-form-urlencoded'})   # 쿠키 없음
    assert r.status == 401
    r = srv.req('POST', url, json.dumps({'csrf': a.csrf}).encode(), a.h(**{'Content-Type': 'application/json'}))
    assert r.status == 415
    assert a.status(jid).json()['downloads'] == 0
    assert a.download(url).status == 200


def test_not_logged_in_page(tmp_path):
    s = L.QServer(tmp_path, DS_LOGIN_URL='https://wizhome.example/login?x=1&y="2"')
    try:
        m = s.login('d5')
        jid, url, _ = ready(s, m)
        r = s.req('GET', url)                                        # 링크 미리보기 로봇 등
        assert r.status == 401 and '로그인' in text(r)
        assert 'href="https://wizhome.example/login?x=1&amp;y=&quot;2&quot;"' in text(r)
        assert m.status(jid).json()['downloads'] == 0
    finally:
        s.stop()


def test_expired_page_offers_reissue(tmp_path):
    s = L.QServer(tmp_path, DS_TTL_SEC=1, DS_SWEEP_SEC=0.3)
    try:
        m = s.login('d6')
        jid, url, pdf = ready(s, m)
        time.sleep(1.5)
        r = s.req('GET', url, headers=m.h())
        assert r.status == 410 and '기간이 지났습니다' in text(r)
        assert 'action="/d/%s/reissue"' % url[3:] in text(r) and m.csrf in text(r)
        assert m.download(url).status == 410
        # 단추(폼)로 재발급 요청
        r = s.req('POST', url + '/reissue', ('csrf=' + m.csrf).encode(), m.h(**{'Content-Type': 'application/x-www-form-urlencoded'}))
        assert r.status == 202 and (jid + '-R1') in text(r)
        assert m.status(jid).json()['status'] == 'reissue_queued'
    finally:
        s.stop()


def test_reissue_flow_and_limits(tmp_path):
    s = L.QServer(tmp_path, DS_MAX_DL=1)
    try:
        m = s.login('d7')
        jid, url, pdf = ready(s, m)
        r = m.jreq('POST', '/api/jobs/%s/reissue' % jid)
        assert r.status == 409 and r.json()['code'] == 'still_valid'     # 아직 받을 수 있음
        assert m.download(url).status == 200                              # 1회 다 씀
        assert s.req('GET', url, headers=m.h()).status == 429
        assert m.status(jid).json()['reissue_left'] == 2
        r = m.jreq('POST', '/api/jobs/%s/reissue' % jid)
        assert r.status == 202 and r.json() == {'id': jid, 'status': 'reissue_queued', 'reissue': 1, 'issue_id': jid + '-R1'}
        assert not list((s.data / 'files').glob('*.pdf'))                 # 옛 파일은 지움
        assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).json()['code'] == 'reissuing'
        page = s.req('GET', url, headers=m.h())
        assert page.status == 409 and '재발급' in text(page)
        # 작업기가 재발급 작업을 받음 (같은 파일을 다시 올림, A18)
        j = s.claim()
        assert j['id'] == jid and j['kind'] == 'reissue' and j['reissue'] == 1 and j['issue_id'] == jid + '-R1'
        assert j['sha256'] == hashlib.sha256(pdf).hexdigest() and j['edits']['texts']
        assert s.upload(jid, pdf).status == 200
        st = m.status(jid).json()
        assert st['status'] == 'ready' and st['downloads'] == 0 and st['reissue'] == 1 and st['issue_id'] == jid + '-R1'
        assert st['reissue_left'] == 1
        new_url = st['download_url']
        assert new_url != url
        r = s.req('GET', url, headers=m.h())                              # 지난 링크 -> 새 링크로
        assert r.status == 302 and r.header('Location') == new_url
        assert m.download(url).status == 410
        page = s.req('GET', new_url, headers=m.h())
        assert page.status == 200 and (jid + '-R1') in text(page)
        r = m.download(new_url)
        assert r.status == 200 and r.body == pdf and (jid + '-R1.pdf') in r.header('Content-Disposition')
        # 두 번째 재발급(다시 렌더해 해시가 바뀐 경우)
        assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
        assert s.claim()['reissue'] == 2
        pdf2 = L.fake_pdf(3000)
        assert s.upload(jid, pdf2).status == 200
        st = m.status(jid).json()
        assert st['issue_id'] == jid + '-R2' and st['reissue_left'] == 0
        assert m.download(st['download_url']).body == pdf2
        r = m.jreq('POST', '/api/jobs/%s/reissue' % jid)                  # 무료 2회를 다 씀
        assert r.status == 409 and r.json()['code'] == 'new_issue' and '새 발급' in r.json()['error']
        # 재발급은 발급 건수로 세지 않는다
        assert s.req('GET', '/api/me', headers=m.h()).json()['quota']['month_used'] == 1
    finally:
        s.stop()


def test_reissue_after_window_needs_new_issue(tmp_path):
    s = L.QServer(tmp_path, DS_REISSUE_DAYS=0.00001, DS_TTL_SEC=1)        # 약 0.9초
    try:
        m = s.login('d8')
        jid, url, _ = ready(s, m)
        time.sleep(1.5)
        r = m.jreq('POST', '/api/jobs/%s/reissue' % jid)
        assert r.status == 409 and r.json()['code'] == 'new_issue'
        r = s.req('POST', url + '/reissue', ('csrf=' + m.csrf).encode(), m.h(**{'Content-Type': 'application/x-www-form-urlencoded'}))
        assert r.status == 409 and '새 발급' in text(r)
    finally:
        s.stop()


def test_reissue_impersonation_and_states(srv):
    a = srv.login('d9')
    b = srv.login('d10')
    jid, url, _ = ready(srv, a)
    assert b.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 404        # 남의 작업
    assert srv.req('POST', '/api/jobs/%s/reissue' % jid, b'', a.h()).status == 403   # csrf 없음
    r = srv.req('POST', url + '/reissue', ('csrf=' + b.csrf).encode(), b.h(**{'Content-Type': 'application/x-www-form-urlencoded'}))
    assert r.status == 403
    q = a.submit({'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': '대기'}]}}).json()['id']
    assert a.jreq('POST', '/api/jobs/%s/reissue' % q).json()['code'] == 'not_issued'
    for bad in ('..%2F..%2Fqueue.sqlite', 'DS-20261203-ABC', 'j20261203-abcd1234'):
        assert a.jreq('POST', '/api/jobs/%s/reissue' % bad).status == 404


def test_reissue_failure_returns_to_expired_and_escapes_error(tmp_path):
    s = L.QServer(tmp_path, DS_TTL_SEC=1)
    try:
        m = s.login('d11')
        jid, url, _ = ready(s, m)
        time.sleep(1.3)
        assert m.jreq('POST', '/api/jobs/%s/reissue' % jid).status == 202
        j = s.claim()
        evil = '<script>alert("x")</script><img src=x onerror=alert(1)>'
        assert s.req('POST', '/api/worker/%s/fail' % jid, json.dumps({'error': evil}).encode(), s.worker()).status == 200
        st = m.status(jid).json()
        assert st['status'] == 'expired'                                      # 실패(failed)로 바뀌지 않음 -> 한도 계산 불변
        r = s.req('GET', url, headers=m.h())
        h = text(r)
        assert r.status == 410 and '<script>' not in h and '<img' not in h
        assert '&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;' in h
        assert s.req('GET', '/api/me', headers=m.h()).json()['quota']['month_used'] == 1
    finally:
        s.stop()


def test_html_escapes_meta_values(srv):
    m = srv.login('d12')
    evil = {'warnings': ['<script>alert(1)</script>'], 'preflight': [{'item': '<b onmouseover=x>', 'result': 'warn', 'detail': '"><svg onload=alert(2)>'}]}
    jid, url, _ = ready(srv, m, evil)
    h = text(srv.req('GET', url, headers=m.h()))
    assert '<script>' not in h and '<svg' not in h and '<b onmouseover' not in h
    assert '&lt;script&gt;' in h and '&lt;svg onload=alert(2)&gt;' in h


@pytest.mark.parametrize('path', ['/d/..%2F..%2Fqueue.sqlite/reissue', '/d/%2e%2e/reissue', '/d/x/y/z', '/d/', '/d/abc.def/reissue'])
def test_download_path_manipulation(srv, path):
    m = srv.login('d13')
    r = srv.req('POST', path, ('csrf=' + m.csrf).encode(), m.h(**{'Content-Type': 'application/x-www-form-urlencoded'}))
    assert r.status in (403, 404), (path, r.status)
    assert b'root:' not in r.body and b'SQLite' not in r.body


def test_pages_have_no_unescaped_template_markers():
    """화면 틀에 이스케이프하지 않는 자리({{{…}}})는 서버가 만든 조각(body, checks, action)에만 쓴다."""
    raw = set()
    for p in (L.TOOLS / 'ds_web').glob('*.html'):
        raw |= set(re.findall(r'\{\{\{(\w+)\}\}\}', p.read_text('utf8')))
        assert '인쇄 적합' not in p.read_text('utf8')
    assert raw == {'body', 'checks', 'action'}
