"""A40(D30) 인쇄 결과 미리보기 — 대기열 쪽 (docs/notes/wave5-R.md "미리보기 서버 API 계약").

회원: POST /api/previews, GET /api/previews/<id>, GET /api/previews/<id>/png (본인만, 발급 한도와 따로, 분당·동시·하루 한도).
작업기: features에 "preview"를 알린 작업기에게만 kind "preview"를 발급보다 먼저, preview_meta → preview(PNG), 409·404·400 의미, heartbeat.
발급: preview_id·ack_overlaps(겹침·넘침이 있으면 체크 필요), 미리보기와 같은 명세 해시일 때만.
공개 카탈로그 승인제: template approved/pending, text_fields 전달, pending은 편집 칸 없음.
실제 작업기·렌더는 test_integration_preview.py. 여기서는 작업기를 HTTP로 흉내 낸다.
"""
import hashlib, importlib.util, io, json, os, socket, sqlite3, sys, time
from pathlib import Path

import pytest
from PIL import Image

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)
sys.path.insert(0, str(L.TOOLS))
import ds_spec  # noqa: E402  (읽기만: 작업기와 같은 해시 함수인지 확인)

PID, PID2, PEND = 'AIP.001', 'AIP.002', 'PEND.1'
CAT = {
    PID: {'trim_mm': [180.0, 30.0], 'category': 'banner', 'bleed_default_mm': 0, 'layers_id': 'L1',
          'editable': {'texts': ['텍스트 1', '텍스트 2'], 'images': []}, 'template': 'approved',
          'text_fields': {'텍스트 1': {'align': 'center', 'max_chars': 12}, '텍스트 2': {'align': 'bogus', 'max_chars': True}}},
    PID2: {'trim_mm': [90.0, 50.0], 'bleed_default_mm': 3, 'editable': {'texts': ['이름'], 'images': []}},
    'NOAPP': {'layers_id': 'L1', 'editable': {'texts': ['텍스트 1'], 'images': []}},
    PEND: {'trim_mm': [90.0, 50.0], 'layers_id': 'L2', 'editable': {'texts': [], 'images': []}, 'text_fields': {}, 'template': 'pending'},
}


def spec(text='여름 메뉴', pid=PID, **kw):
    d = {'spec_version': 1, 'product_id': pid, 'edits': {'texts': [{'name': '텍스트 1' if pid == PID else '이름', 'text': text}]},
         'print': {'bleed_mm': 3}}
    d.update(kw)
    return d


def make_png(w=60, h=10):
    b = io.BytesIO()
    Image.new('RGB', (w, h), (250, 250, 250)).save(b, 'PNG')
    return b.getvalue()


def start(tmp_path, **env):
    tpl = tmp_path / 'tpl'
    for d in ('layers', 'assets/L1', 'assets/L2', 'preview'):
        (tpl / d).mkdir(parents=True, exist_ok=True)
    (tpl / 'layers/L1.json').write_text(json.dumps({'w': 100, 'h': 20, 'layers': [{'kind': 'text', 'name': '텍스트 1'}]}), 'utf8')
    (tpl / 'layers/L2.json').write_text(json.dumps({'w': 100, 'h': 50, 'layers': [{'kind': 'text', 'name': 'secret-layer'}]}), 'utf8')
    (tpl / 'assets/L2/0.png').write_bytes(make_png())
    cp = tmp_path / 'catalog_public.json'
    cp.write_text(json.dumps(CAT, ensure_ascii=False), 'utf8')
    return L.QServer(tmp_path, DS_CATALOG_PUBLIC=str(cp), DS_TEMPLATE_DIR=str(tpl), **env)


@pytest.fixture
def srv(tmp_path):
    s = start(tmp_path)
    yield s
    s.stop()


def norm_hash(d):
    import ds_config
    return ds_spec.spec_hash(ds_spec.validate({k: d[k] for k in ds_spec.TOP_KEYS if k in d}, CAT, ds_config.load()))


def preview(m, d):
    return m.jreq('POST', '/api/previews', d)


def claim(srv, worker='w1', features=('reissue_req', 'preview')):
    body = json.dumps({'worker': worker, 'features': list(features)}).encode() if worker else b''
    return srv.req('POST', '/api/worker/claim', body, srv.worker(**{'Content-Type': 'application/json'}))


def meta_for(job, png, overlaps=(), blocking=()):
    return {'sha256': hashlib.sha256(png).hexdigest(), 'spec_sha256': job['spec_sha256'], 'png_w': 60, 'png_h': 10, 'dpi': 8.47,
            'page_mm': [186.0, 36.0], 'out_trim_mm': [180.0, 30.0], 'trim_px': [1.0, 1.0, 59.0, 9.0],
            'fields': {'텍스트 1': {'box_px': [5, 2, 30, 8], 'box_mm': [10.0, 5.0, 90.0, 25.0]}},
            'overlaps': list(overlaps), 'blocking': list(blocking), 'warnings': ['안내 하나'], 'render_version': '2026.12.4', 'seconds': 0.7,
            'local_path': '/srv/원본/비밀.ai'}


def wpost(srv, jid, what, obj):
    return srv.req('POST', '/api/worker/%s/%s' % (jid, what), json.dumps(obj).encode(), srv.worker(**{'Content-Type': 'application/json'}))


def wput(srv, jid, data, sha=None, ctype='image/png', **extra):
    h = srv.worker(**{'Content-Type': ctype, 'X-Content-SHA256': sha or hashlib.sha256(data).hexdigest()})
    h.update(extra)
    return srv.req('PUT', '/api/worker/%s/preview' % jid, data, h)


def finish(srv, overlaps=(), blocking=(), worker='w1'):
    """작업기 흉내: 미리보기 1건을 가져가 정보·PNG를 올린다 -> (claim 응답, png)"""
    r = claim(srv, worker)
    assert r.status == 200, r.body
    job = r.json()
    assert job['kind'] == 'preview'
    png = make_png()
    assert wpost(srv, job['id'], 'preview_meta', meta_for(job, png, overlaps, blocking)).status == 200
    r = wput(srv, job['id'], png)
    assert r.status == 200, r.body
    return job, png


OVERFLOW = {'name': '텍스트 1', 'reason': 'overflow', 'detail': '원래 폭을 넘음\x07', 'box_px': [1, 1, 50, 9], 'box_mm': [0, 0, 170, 28]}


def db(srv):
    con = sqlite3.connect(str(srv.data / 'queue.sqlite'))
    con.row_factory = sqlite3.Row
    return con


# ------------------------------------------------------------------ 기본 흐름

def test_flow_request_claim_upload_view(srv):
    m = srv.login('p-1001')
    d = spec()
    r = preview(m, d)
    assert r.status == 202, r.body
    j = r.json()
    vid = j['id']
    assert vid.startswith('PV-') and j['status'] == 'queued' and j['reused'] is False and j['poll_after_sec'] == 2
    assert j['spec_sha256'] == norm_hash(d) and j['day_left'] == 49
    st = m.jreq('GET', '/api/previews/' + vid)
    assert st.status == 200 and st.json()['status'] == 'queued' and st.json()['ahead'] == 0 and st.header('Retry-After') == '2'
    # 미리보기를 알리지 않은 작업기(옛 작업기)는 미리보기를 받지 않는다
    assert claim(srv, 'old', features=('reissue_req',)).status == 204
    assert claim(srv, None).status == 204
    job, png = finish(srv, overlaps=[OVERFLOW], blocking=['글자 넘침: 텍스트 1'])
    assert job['id'] == vid and job['product_id'] == PID and job['spec_sha256'] == norm_hash(d)
    assert set(job) == {'id', 'kind', 'product_id', 'spec_sha256', 'spec_version', 'edits', 'print'}
    # 작업기와 같은 함수(ds_spec.spec_hash(validate(...))) — 받은 명세로 다시 계산해도 같다
    assert norm_hash({k: job[k] for k in ds_spec.TOP_KEYS if k in job}) == job['spec_sha256']
    st = m.jreq('GET', '/api/previews/' + vid)
    o = st.json()
    assert st.status == 200 and o['status'] == 'ready' and o['poll_after_sec'] is None and st.header('Retry-After') is None
    assert o['png_url'] == '/api/previews/%s/png' % vid and o['png_w'] == 60 and o['trim_px'] == [1.0, 1.0, 59.0, 9.0]
    assert o['overlaps'][0]['reason'] == 'overflow' and o['overlaps'][0]['detail'] == '원래 폭을 넘음'      # 제어 문자 지움
    assert o['blocking'] == ['글자 넘침: 텍스트 1'] and o['warnings'] == ['안내 하나'] and o['needs_ack_overlaps'] is True
    assert o['fields']['텍스트 1']['box_mm'] == [10.0, 5.0, 90.0, 25.0] and o['expires'] > time.time() + 500
    assert '비밀' not in st.body.decode('utf8') and 'local_path' not in o                                  # 모르는 항목은 저장 안 함
    g = m.jreq('GET', o['png_url'])
    assert g.status == 200 and g.body == png and g.header('Content-Type') == 'image/png'
    assert g.header('X-Content-Type-Options') == 'nosniff' and 'sandbox' in g.header('Content-Security-Policy')
    assert g.header('Cache-Control').startswith('private') and g.header('X-Content-SHA256') == hashlib.sha256(png).hexdigest()


def test_preview_claimed_before_issue_jobs(srv):
    m = srv.login('p-1002')
    r = m.submit(spec('발급 먼저'))
    assert r.status == 201, r.body
    jid = r.json()['id']
    vid = preview(m, spec('미리보기 나중')).json()['id']
    a = claim(srv).json()
    assert a['id'] == vid and a['kind'] == 'preview'                     # 나중에 왔어도 미리보기가 먼저
    b = claim(srv).json()
    assert b['id'] == jid and b['kind'] == 'new'


def test_not_counted_in_issue_quota(tmp_path):
    s = start(tmp_path, DS_LIMIT_PREMIUM_DAY=1, DS_LIMIT_PREMIUM_MONTH=1, DS_PREVIEW_MAX_ACTIVE=10)
    try:
        m = s.login('p-1003')
        for i in range(4):
            assert preview(m, spec('글자 %d' % i)).status == 202
        q0 = m.jreq('GET', '/api/me').json()
        assert q0['quota']['day_used'] == 0 and q0['preview']['day_used'] == 4 and q0['preview']['day_left'] == 46
        assert m.submit(spec('발급')).status == 201                         # 미리보기 4건 뒤에도 하루 1건 발급 가능
        assert m.submit(spec('두 번째')).status == 429
    finally:
        s.stop()


def test_reuse_same_spec_and_supersede_on_edit(srv):
    m = srv.login('p-1004')
    a = preview(m, spec('같은 글자')).json()
    b = preview(m, dict(spec('같은 글자'), terms_version='t-1', design_id='D' + '0' * 24))   # 결과에 영향 없는 항목만 다름
    assert b.status == 200 and b.json()['reused'] is True and b.json()['id'] == a['id']
    job = claim(srv).json()
    assert job['id'] == a['id']
    beat = lambda: srv.req('POST', '/api/worker/heartbeat', json.dumps({'worker': 'w1', 'jobs': [a['id']]}).encode(), srv.worker()).json()
    assert beat()['lost'] == []
    c = preview(m, spec('고친 글자'))                                     # 편집을 고쳐 다시 요청 -> 앞의 것은 버려짐
    assert c.status == 202 and c.json()['id'] != a['id']
    assert beat()['lost'] == [a['id']]
    png = make_png()
    assert wpost(srv, a['id'], 'preview_meta', meta_for(job, png)).status == 409
    assert wput(srv, a['id'], png).status == 409
    st = m.jreq('GET', '/api/previews/' + a['id']).json()
    assert st['status'] == 'superseded' and st['poll_after_sec'] is None
    with db(srv) as con:
        assert con.execute('SELECT COUNT(*) FROM previews').fetchone()[0] == 2   # 재사용은 새 행·하루 건수 없음


def test_other_heartbeat_worker_cannot_extend(srv):
    m = srv.login('p-1005')
    vid = preview(m, spec()).json()['id']
    assert claim(srv, 'w1').json()['id'] == vid
    r = srv.req('POST', '/api/worker/heartbeat', json.dumps({'worker': 'w2', 'jobs': [vid]}).encode(), srv.worker()).json()
    assert r['lost'] == [vid]


# ------------------------------------------------------------------ 발급 접수와 겹침 확인 (D30)

def test_issue_requires_overlap_ack_when_preview_has_problems(srv):
    m = srv.login('p-1006')
    d = spec('넘치는 글자')
    vid = preview(m, d).json()['id']
    issue = lambda **kw: m.submit(dict(d, **kw))
    assert issue(preview_id=vid).status == 409 and issue(preview_id=vid).json()['code'] == 'preview_not_ready'
    finish(srv, overlaps=[OVERFLOW])
    r = issue(preview_id=vid, ack_preview=True)
    assert r.status == 400 and r.json()['code'] == 'overlap_unconfirmed' and r.json()['overlaps'] == 1
    r = issue(preview_id=vid, ack_preview=True, ack_overlaps=False)
    assert r.status == 400 and r.json()['code'] == 'overlap_unconfirmed'
    r = issue(preview_id=vid, ack_preview=True, ack_overlaps=True)
    assert r.status == 201, r.body
    with db(srv) as con:
        row = con.execute('SELECT preview_id,ack_preview,ack_overlaps,spec_sha256,spec FROM jobs WHERE id=?', (r.json()['id'],)).fetchone()
    assert (row['preview_id'], row['ack_preview'], row['ack_overlaps']) == (vid, 1, 1) and row['spec_sha256'] == norm_hash(d)
    assert 'preview_id' not in row['spec'] and 'ack_' not in row['spec']             # 작업기 명세에는 들어가지 않음
    job = claim(srv).json()
    assert job['kind'] == 'new' and not ({'preview_id', 'ack_preview', 'ack_overlaps'} & set(job))


def test_issue_with_clean_preview_needs_no_overlap_ack(srv):
    m = srv.login('p-1007')
    d = spec('짧게')
    vid = preview(m, d).json()['id']
    finish(srv)
    assert m.jreq('GET', '/api/previews/' + vid).json()['needs_ack_overlaps'] is False
    r = m.submit(dict(d, preview_id=vid, ack_preview=True))
    assert r.status == 201, r.body


def test_issue_preview_must_match_spec_and_owner(srv):
    m, other = srv.login('p-1008'), srv.login('p-2008')
    d = spec('원래 글자')
    vid = preview(m, d).json()['id']
    finish(srv)
    r = m.submit(dict(spec('바꾼 글자'), preview_id=vid, ack_preview=True))
    assert r.status == 409 and r.json()['code'] == 'preview_mismatch'
    r = m.submit(dict(d, print={'bleed_mm': 0}, preview_id=vid))           # 도련만 바뀌어도 다른 결과
    assert r.status == 409 and r.json()['code'] == 'preview_mismatch'
    r = other.submit(dict(d, preview_id=vid))                               # 남의 미리보기 = 없는 것
    assert r.status == 404 and r.json()['code'] == 'preview_not_found'
    for bad in ('../x', 'pv-20261203-000000000000', 'PV-20261203-ZZZZZZZZZZZZ', 5, ['x']):
        r = m.submit(dict(d, preview_id=bad))
        assert r.status == 400 and r.json()['code'] == 'preview_invalid', bad
    assert m.submit(dict(d, preview_id=vid, ack_overlaps='yes')).json()['code'] == 'preview_invalid'
    assert m.submit(dict(d, preview_id='PV-20261203-000000000000')).status == 404


def test_preview_required_setting(tmp_path):
    s = start(tmp_path, DS_PREVIEW_REQUIRED=1)
    try:
        m = s.login('p-1009')
        d = spec()
        r = m.submit(d)
        assert r.status == 400 and r.json()['code'] == 'preview_required'
        vid = preview(m, d).json()['id']
        finish(s)
        assert m.submit(dict(d, preview_id=vid)).json()['code'] == 'preview_required'      # 인쇄될 모습 확인 체크 없음
        assert m.submit(dict(d, preview_id=vid, ack_preview=True)).status == 201
        assert s.req('GET', '/api/config').json()['preview']['required'] is True
    finally:
        s.stop()


# ------------------------------------------------------------------ 작업기 계약의 거절 응답

def test_worker_contract_rejections(srv):
    m = srv.login('p-1010')
    vid = preview(m, spec()).json()['id']
    job = claim(srv).json()
    png = make_png()
    assert wput(srv, vid, png).status == 400                                          # 정보 먼저
    bad = meta_for(job, png)
    bad['spec_sha256'] = '0' * 64
    r = wpost(srv, vid, 'preview_meta', bad)
    assert r.status == 400 and r.json()['code'] == 'spec_mismatch'
    assert wpost(srv, vid, 'preview_meta', dict(meta_for(job, png), sha256='zz')).status == 400
    assert wpost(srv, vid, 'preview_meta', meta_for(job, png)).status == 200
    assert wput(srv, vid, png, sha='1' * 64).status == 400                            # 정보의 해시와 다름
    other = make_png(61, 10)
    assert wput(srv, vid, other).status == 400                                        # 내용이 정보와 다름
    fake = b'GIF89a' + png[6:]
    assert wpost(srv, vid, 'preview_meta', meta_for(job, fake)).status == 200
    assert wput(srv, vid, fake).status == 400                                         # PNG 머리 아님
    assert wpost(srv, vid, 'preview_meta', meta_for(job, png)).status == 200
    assert wput(srv, vid, png, ctype='text/html').status == 400
    # Content-Length 없음 -> 411, 너무 큼 -> 413 (본문을 보내기 전에)
    c = srv.conn()
    c.putrequest('PUT', '/api/worker/%s/preview' % vid)
    for k, v in srv.worker(**{'Content-Type': 'image/png', 'X-Content-SHA256': hashlib.sha256(png).hexdigest(), 'Transfer-Encoding': 'chunked'}).items():
        c.putheader(k, v)
    c.endheaders()
    assert c.getresponse().status == 411
    c.close()
    c = srv.conn()
    c.putrequest('PUT', '/api/worker/%s/preview' % vid)
    for k, v in srv.worker(**{'Content-Type': 'image/png', 'X-Content-SHA256': hashlib.sha256(png).hexdigest(), 'Content-Length': '20000001'}).items():
        c.putheader(k, v)
    c.endheaders()
    assert c.getresponse().status == 413
    c.close()
    assert wput(srv, vid, png).status == 200
    assert wput(srv, vid, png).status == 409                                          # 이미 끝남
    assert wpost(srv, vid, 'preview_meta', meta_for(job, png)).status == 409
    assert wpost(srv, 'PV-20261203-000000000000', 'preview_meta', meta_for(job, png)).status == 409   # 모르는 번호 = 점유 없음
    assert wpost(srv, vid, 'meta', {}).status == 404 and wput(srv, vid, png).status == 409
    assert srv.req('PUT', '/api/worker/%s/result' % vid, b'%PDF-1.4', srv.worker()).status == 404     # 미리보기에 PDF 없음
    assert srv.req('GET', '/api/worker/%s/preview' % vid, headers=srv.worker()).status == 404
    assert [f.name for f in (srv.data / 'previews').iterdir() if f.name.endswith('.part')] == []


def test_worker_fail_report(srv):
    m = srv.login('p-1011')
    vid = preview(m, spec()).json()['id']
    claim(srv)
    r = wpost(srv, vid, 'fail', {'error': '미리보기 실패: 렌더 오류\n두 줄', 'hold': True})
    assert r.status == 200
    st = m.jreq('GET', '/api/previews/' + vid).json()
    assert st['status'] == 'failed' and st['error'] == '미리보기 실패: 렌더 오류두 줄' and st['poll_after_sec'] is None
    assert m.jreq('GET', '/api/previews/%s/png' % vid).status == 404
    with db(srv) as con:
        assert con.execute('SELECT COUNT(*) FROM jobs').fetchone()[0] == 0              # 발급 기록·보류 없음


# ------------------------------------------------------------------ 사칭·경로 조작

def test_impersonation_and_auth(srv):
    a, b = srv.login('p-A'), srv.login('p-B')
    vid = preview(a, spec()).json()['id']
    finish(srv)
    for path in ('/api/previews/' + vid, '/api/previews/%s/png' % vid):
        assert a.jreq('GET', path).status == 200
        r = b.jreq('GET', path)
        assert r.status == 404 and vid not in r.body.decode('utf8')                     # 남의 것 = 없는 것
        assert srv.req('GET', path).status == 401                                       # 비로그인
        assert srv.req('GET', path, headers={'X-User': 'p-A'}).status == 401             # 개발용 머리말은 꺼져 있음
        assert srv.req('GET', path, headers={'Cookie': a.cookie[:-4] + 'AAAA'}).status == 401   # 위조 쿠키
        assert b.jreq('GET', path, **{'X-User': 'p-A'}).status == 404                    # 쿠키가 우선(B)
    # 회원 요청: CSRF 없으면 403, 로그인 없으면 401
    assert srv.req('POST', '/api/previews', json.dumps(spec()).encode(), {'Cookie': a.cookie, 'Content-Type': 'application/json'}).status == 403
    assert srv.req('POST', '/api/previews', json.dumps(spec()).encode(), {'Content-Type': 'application/json'}).status == 401
    # 작업기 주소: 토큰 없음·회원 쿠키·틀린 토큰은 401
    png = make_png()
    for h in ({}, a.h(True), {'Authorization': 'Bearer ' + srv.keys['DS_WIZHOME_KEY']}):
        assert srv.req('POST', '/api/worker/%s/preview_meta' % vid, b'{}', h).status == 401
        assert srv.req('PUT', '/api/worker/%s/preview' % vid, png, dict(h, **{'Content-Type': 'image/png'})).status == 401
    assert srv.req('POST', '/api/worker/claim', b'{"worker":"x","features":["preview"]}', a.h(True)).status == 401


def raw(srv, method, path, headers):
    s = socket.create_connection(('127.0.0.1', srv.port), timeout=10)
    h = ''.join('%s: %s\r\n' % kv for kv in headers.items())
    s.sendall(('%s %s HTTP/1.0\r\n%sContent-Length: 0\r\n\r\n' % (method, path, h)).encode('latin1'))
    buf = b''
    while True:
        x = s.recv(65536)
        if not x:
            break
        buf += x
    s.close()
    return int(buf.split(b' ', 2)[1]), buf


@pytest.mark.parametrize('rest', ['..', '%2e%2e', '..%2f..%2fqueue.sqlite', '{id}/../../queue.sqlite', '{id}%2f..%2fpng', '{id}/png/x',
                                  '{id}/PNG', '{id}.png', '{id}%00', '{lower}', '{id}/meta', 'PV-20261203-000000000000/png',
                                  '{id}/png%00.png', '..\\{id}', '{id}/../{id}2/png'])
def test_member_path_tricks(srv, rest):
    m = srv.login('p-1012')
    vid = preview(m, spec()).json()['id']
    finish(srv)
    path = '/api/previews/' + rest.format(id=vid, lower=vid.lower())
    st, body = raw(srv, 'GET', path, {'Cookie': m.cookie})
    assert st == 404, (path, body[:200])
    assert b'SQLite' not in body and b'\x89PNG' not in body


@pytest.mark.parametrize('path', ['/api/worker/PV-../preview', '/api/worker/{id}/../result', '/api/worker/{id}%2f..%2fx/preview',
                                  '/api/worker/{id}/preview/x', '/api/worker/{lower}/preview_meta', '/api/worker/../{id}/preview_meta'])
def test_worker_path_tricks(srv, path):
    m = srv.login('p-1013')
    vid = preview(m, spec()).json()['id']
    claim(srv)
    st, _ = raw(srv, 'POST', path.format(id=vid, lower=vid.lower()), srv.worker())
    assert st == 404, path


# ------------------------------------------------------------------ 속도·동시·하루 한도, 등급

def test_member_and_ip_rate_limits(tmp_path):
    # IP 한도를 먼저 세므로 a의 거절된 세 번째 요청도 IP 몫 1개를 쓴다: a 3 + b 1 = 4까지, b의 두 번째가 IP 5번째
    s = start(tmp_path, DS_RATE_PREVIEW_PER_MIN=2, DS_RATE_PREVIEW_IP_PER_MIN=4, DS_PREVIEW_MAX_ACTIVE=10)
    try:
        a, b = s.login('p-r1'), s.login('p-r2')
        assert [preview(a, spec('a%d' % i)).status for i in range(2)] == [202, 202]
        r = preview(a, spec('a3'))
        assert r.status == 429 and r.json()['code'] == 'rate_limited' and int(r.header('Retry-After')) >= 1
        assert preview(b, spec('b1')).status == 202                                      # 회원 한도는 따로, IP는 3번째
        r = preview(b, spec('b2'))
        assert r.status == 429 and r.json()['code'] == 'rate_limited'                     # 같은 IP 5번째
        assert a.jreq('GET', '/api/me').status == 200                                     # 다른 요청은 막히지 않음
        assert b.submit(spec('발급')).status == 201                                       # 발급은 미리보기 한도와 무관
    finally:
        s.stop()


def test_active_and_day_limits(tmp_path):
    s = start(tmp_path, DS_PREVIEW_MAX_ACTIVE=1, DS_PREVIEW_DAY_MAX=3)
    try:
        m = s.login('p-l1')
        assert preview(m, spec('하나')).status == 202
        r = preview(m, spec(pid=PID2, text='다른 상품'))
        assert r.status == 429 and r.json()['code'] == 'preview_active_limit'               # 다른 상품 동시 진행 1건
        assert preview(m, spec('같은 상품 고침')).status == 202                              # 같은 상품은 앞의 것을 대신함
        finish(s)
        assert preview(m, spec(pid=PID2, text='이제 됨')).status == 202
        assert preview(m, spec(pid=PID2, text='이제 됨')).json()['reused'] is True           # 재사용은 세지 않음
        r = preview(m, spec(pid=PID2, text='네 번째'))
        assert r.status == 429 and r.json()['code'] == 'preview_day_limit' and int(r.header('Retry-After')) > 0
        assert s.login('p-l2').jreq('POST', '/api/previews', spec()).status == 202          # 다른 회원은 따로
    finally:
        s.stop()


def test_tiers(tmp_path):
    s = start(tmp_path)
    try:
        r = preview(s.login('p-t1', 'standard'), spec())
        assert r.status == 403 and r.json()['code'] == 'tier_forbidden'                     # 기본: 발급 등급과 같음
        assert preview(s.login('p-t2', 'gold'), spec()).status == 202
        r = preview(s.login('p-t3', 'premium', tier_exp=int(time.time()) - 5), spec())
        assert r.status == 401 and r.json()['code'] == 'tier_recheck'                       # 등급 기간 지남
    finally:
        s.stop()
    s = start(tmp_path / 'all', DS_PREVIEW_TIERS='all')
    try:
        m = s.login('p-t4', 'none')
        assert preview(m, spec()).status == 202                                              # D17: 로그인 회원 전체로 열 수 있음
        assert m.jreq('GET', '/api/me').json()['preview']['allowed'] is True
        assert m.submit(spec()).status == 403                                                # 발급은 여전히 등급 제한
    finally:
        s.stop()


def test_spec_checks_same_as_issue(srv):
    m = srv.login('p-1014')
    for bad, code in ((spec(print={'bleed_mm': 5}), 'spec_range'), (spec(size={'w_mm': 99999}), 'spec_range'),
                      (dict(spec(), extra=1), 'spec_invalid'), (spec(pid='NOPE'), 'spec_invalid'),
                      (spec('열세 글자가 넘는 긴 글자입니다'), 'spec_range'),                 # 칸별 max_chars(12)
                      (spec(terms_version='a b'), 'terms_version')):
        r = preview(m, bad)
        assert r.status == 400 and r.json()['code'] == code, (bad, r.body)
    r = preview(m, dict(spec(), edits={'texts': [], 'images': [{'name': 'Layer 1', 'asset_id': 'A' + '0' * 24}]}))
    assert r.status == 400
    assert preview(m, dict(spec(), terms_version='')).status == 202                         # 빈 약관 판 = 없음


# ------------------------------------------------------------------ 보관·만료·대기 시간

def test_png_expires_and_record_still_usable_for_issue(tmp_path):
    s = start(tmp_path, DS_PREVIEW_TTL_SEC=1, DS_SWEEP_SEC=0.3)
    try:
        m = s.login('p-1015')
        d = spec()
        vid = preview(m, d).json()['id']
        finish(s)
        assert m.jreq('GET', '/api/previews/%s/png' % vid).status in (200, 410)
        deadline = time.time() + 15
        while time.time() < deadline and list((s.data / 'previews').glob('*.png')):
            time.sleep(0.2)
        assert list((s.data / 'previews').glob('*.png')) == []                                # 파일 삭제
        st = m.jreq('GET', '/api/previews/' + vid).json()
        assert st['status'] == 'expired' and st['png_url'] is None and st['overlaps'] == []
        r = m.jreq('GET', '/api/previews/%s/png' % vid)
        assert r.status == 410 and r.json()['code'] == 'expired'
        assert m.submit(dict(d, preview_id=vid, ack_preview=True)).status == 201              # 본 기록은 남아 발급에 쓸 수 있음
        assert preview(m, d).json()['reused'] is False                                        # 만료된 것은 재사용하지 않음
    finally:
        s.stop()


def test_queue_timeout_fails_waiting_preview(tmp_path):
    s = start(tmp_path, DS_PREVIEW_QUEUE_SEC=1, DS_SWEEP_SEC=0.3)
    try:
        m = s.login('p-1016')
        vid = preview(m, spec()).json()['id']
        deadline = time.time() + 15
        st = None
        while time.time() < deadline:
            st = m.jreq('GET', '/api/previews/' + vid).json()
            if st['status'] == 'failed':
                break
            time.sleep(0.2)
        assert st['status'] == 'failed' and '시간' in st['error']
        assert claim(s).status == 204
    finally:
        s.stop()


# ------------------------------------------------------------------ 공개 카탈로그 승인제(D31) 전달

def test_template_approved_passes_text_fields(srv):
    m = srv.login('p-1017')
    r = m.jreq('GET', '/api/templates/' + PID)
    assert r.status == 200, r.body
    d = r.json()
    assert d['template'] == 'approved' and d['status'] == 'ready'
    assert d['text_fields'] == {'텍스트 1': {'align': 'center', 'max_chars': 12}, '텍스트 2': {'align': None, 'max_chars': None}}
    assert d['editable']['texts'] == ['텍스트 1', '텍스트 2']


def test_template_pending_is_closed(srv):
    m = srv.login('p-1018')
    r = m.jreq('GET', '/api/templates/' + PEND)
    d = r.json()
    assert r.status == 200 and d['template'] == 'pending' and d['status'] == 'pending' and '준비 중' in d['message']
    assert d['editable'] == {'texts': [], 'images': []} and d['text_fields'] == {} and d['layers'] == []
    assert 'secret-layer' not in r.body.decode('utf8')
    assert m.jreq('GET', '/api/templates/%s/assets/0.png' % PEND).status == 404                # 그림 칸도 닫힘(템플릿을 연 것으로 치지 않음)
    for send in (m.submit, lambda x: preview(m, x)):
        r = send({'product_id': PEND, 'edits': {'texts': [{'name': '이름', 'text': 'x'}]}})
        assert r.status == 400 and r.json()['code'] == 'spec_invalid'


def test_catalog_without_approval_keys_unchanged(srv):
    """make_catalog --editable 없이 만든 공개본(승인제 아님): 지금처럼 열리고 template은 None, text_fields는 빈 값"""
    m = srv.login('p-1019')
    d = m.jreq('GET', '/api/templates/NOAPP').json()
    assert d['template'] is None and d['status'] == 'ready' and d['text_fields'] == {} and d['editable']['texts'] == ['텍스트 1']
    assert m.jreq('GET', '/api/templates/' + PID2).status == 404                               # layers_id 없음(기존 동작)
