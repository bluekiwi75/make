"""A22 디자인 저장 API (D19): 자동 저장, rev 충돌 검사, 버전 개수 제한, 크기·개수 한도, data: 주소 거부, 사칭·경로 조작."""
import importlib.util, io, json, sqlite3, sys, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)


def doc(text='안녕', **over):
    d = {'app': 'ds-editor', 'version': 2, 'mode': 'template', 'product_id': '677252W', 'width': 1800, 'height': 300,
         'canvas': {'version': '5.3.0', 'objects': [{'type': 'textbox', 'text': text, 'name': '텍스트 2'}]},
         'edits': {'texts': [{'name': '텍스트 2', 'text': text}], 'images': []}}
    d.update(over)
    return d


def create(m, d=None, name=None):
    body = {'doc': d or doc()}
    if name is not None:
        body['name'] = name
    return m.jreq('POST', '/api/designs', body)


def put(m, did, rev, d=None, **extra):
    body = dict({'rev': rev, 'doc': d or doc('수정 %d' % time.time_ns())}, **extra)
    return m.jreq('PUT', '/api/designs/' + did, body)


def versions(m, did):
    return m.jreq('GET', '/api/designs/%s/versions' % did).json()['versions']


@pytest.fixture(scope='module')
def srv(tmp_path_factory):
    s = L.QServer(tmp_path_factory.mktemp('designs'))
    yield s
    s.stop()


def test_create_get_list(srv):
    m = srv.login('g1', tier='standard')                 # 서버 저장은 로그인 회원 전체(D17)
    r = create(m, name='내 현수막')
    assert r.status == 201, r.body
    j = r.json()
    assert j['rev'] == 1 and j['name'] == '내 현수막' and j['id'].startswith('D') and len(j['id']) == 25
    g = m.jreq('GET', '/api/designs/' + j['id']).json()
    assert g['doc'] == doc() and g['rev'] == 1
    lst = m.jreq('GET', '/api/designs').json()
    assert [x['id'] for x in lst['designs']] == [j['id']] and 'doc' not in lst['designs'][0] and lst['designs'][0]['mode'] == 'template'


def test_rev_conflict_and_force(srv):
    m = srv.login('g2')
    did = create(m).json()['id']
    a = put(m, did, 1)                                   # 창 A 저장
    assert a.status == 200 and a.json()['rev'] == 2
    b = put(m, did, 1, doc('창 B'))                      # 창 B는 옛 rev를 들고 있음
    assert b.status == 409
    jb = b.json()
    assert jb['code'] == 'conflict' and jb['rev'] == 2 and jb['updated'] == pytest.approx(a.json()['updated']) and jb['updated_at']
    assert m.jreq('GET', '/api/designs/' + did).json()['doc'] != doc('창 B')   # 덮어쓰지 않음
    f = put(m, did, 1, doc('창 B'), force=True)          # 덮어쓰기 선택
    assert f.status == 200 and f.json()['rev'] == 3
    assert m.jreq('GET', '/api/designs/' + did).json()['doc'] == doc('창 B')
    assert m.jreq('PUT', '/api/designs/' + did, {'doc': doc()}).json()['code'] == 'rev_required'
    assert m.jreq('PUT', '/api/designs/' + did, {'rev': '3', 'doc': doc()}).status == 400
    r = m.jreq('PUT', '/api/designs/' + did, {'rev': 3, 'name': '새 이름'})      # 이름만 바꾸기
    assert r.status == 200 and m.jreq('GET', '/api/designs/' + did).json()['name'] == '새 이름'


def test_auto_versions_thinned_per_10min(srv):
    m = srv.login('g3')
    did = create(m).json()['id']
    rev = 1
    for i in range(6):                                   # 같은 10분 구간 안에서 여러 번 자동 저장
        rev = put(m, did, rev).json()['rev']
    vs = versions(m, did)
    assert [v['kind'] for v in vs] == ['auto'] and vs[0]['rev'] == rev   # 구간당 마지막 1개만


def test_auto_versions_cap_20(tmp_path):
    s = L.QServer(tmp_path, DS_DESIGN_AUTO_BUCKET=0.001)                # 구간을 아주 짧게: 저장마다 다른 구간
    try:
        m = s.login('g4')
        did = create(m).json()['id']
        rev = 1
        for i in range(25):
            rev = put(m, did, rev).json()['rev']
        vs = versions(m, did)
        assert len(vs) == 20 and all(v['kind'] == 'auto' for v in vs)
        assert vs[0]['rev'] == 26 and vs[-1]['rev'] == 7                 # 최근 20개
    finally:
        s.stop()


def test_named_versions_limit_and_restore(srv):
    m = srv.login('g5')
    did = create(m, doc('처음')).json()['id']
    r = m.jreq('POST', '/api/designs/%s/versions' % did, {'name': '시안 1'})
    assert r.status == 201
    v1 = r.json()['v']
    rev = put(m, did, 1, doc('두 번째')).json()['rev']
    for i in range(9):
        assert m.jreq('POST', '/api/designs/%s/versions' % did, {}).status == 201
    r = m.jreq('POST', '/api/designs/%s/versions' % did, {'name': '열한 번째'})
    assert r.status == 400 and r.json()['code'] == 'version_limit'
    assert sum(v['kind'] == 'named' for v in versions(m, did)) == 10
    assert m.jreq('GET', '/api/designs/%s/versions/%d' % (did, v1)).json()['doc'] == doc('처음')
    r = m.jreq('POST', '/api/designs/%s/versions/%d/restore' % (did, v1))
    assert r.status == 200 and r.json()['rev'] == rev + 1
    g = m.jreq('GET', '/api/designs/' + did).json()
    assert g['doc'] == doc('처음') and g['rev'] == rev + 1
    assert m.jreq('DELETE', '/api/designs/%s/versions/%d' % (did, v1)).status == 200   # 이름 붙인 버전은 지울 수 있음
    assert m.jreq('POST', '/api/designs/%s/versions' % did, {'name': '다시'}).status == 201
    auto = [v for v in versions(m, did) if v['kind'] == 'auto'][0]['v']
    assert m.jreq('DELETE', '/api/designs/%s/versions/%d' % (did, auto)).status == 400


def test_body_over_2mb_rejected(srv):
    m = srv.login('g6')
    big = doc(canvas={'objects': [{'type': 'path', 'path': 'M0 0 ' + 'L1 1 ' * 420_000}]})
    assert len(json.dumps(big)) > 2_000_000
    r = create(m, big)
    assert r.status == 413 and r.json()['code'] == 'too_large'
    ok = doc(canvas={'objects': [{'type': 'path', 'path': 'M0 0 ' + 'L1 1 ' * 390_000}]})
    did = create(m, ok)
    assert did.status == 201
    assert put(m, did.json()['id'], 1, big).status == 413
    # 본문 길이만 큰 요청은 읽기 전에 거부
    r = srv.req('POST', '/api/designs', b'{', m.h(True, **{'Content-Type': 'application/json', 'Content-Length': '5000000'}))
    assert r.status in (413, 400)


def _late_body(srv, m, path, n, pause):
    """머리말만 먼저 보내고 pause초 쉰 뒤 본문 n바이트를 보낸다(느린 회선·바쁜 장비에서 413이 본문보다 먼저 나가는 상황을 그대로 만듦).
    -> (보내기 중 오류 이름 또는 None, 응답 상태 줄)"""
    import socket
    s = socket.create_connection(('127.0.0.1', srv.port), timeout=15)
    s.sendall(('POST %s HTTP/1.1\r\nHost: x\r\nCookie: %s\r\nX-CSRF-Token: %s\r\nContent-Type: application/json\r\n'
               'Content-Length: %d\r\n\r\n' % (path, m.cookie, m.csrf, n)).encode())
    time.sleep(pause)
    err = None
    try:
        s.sendall(b'{' + b' ' * (n - 1))
    except OSError as e:          # 서버가 본문을 읽지 않고 닫으면 BrokenPipe / ConnectionReset
        err = type(e).__name__
    buf = b''
    try:
        while True:
            b = s.recv(65536)
            if not b:
                break
            buf += b
    except OSError as e:
        err = err or type(e).__name__
    s.close()
    return err, buf.split(b'\r\n', 1)[0].decode('latin1')


def test_early_reject_drains_body_no_broken_pipe(srv):
    """test_body_over_2mb_rejected가 가끔 BrokenPipe로 실패하던 원인: 서버가 본문을 읽기 전에 413을 보내고 바로 닫으면
    받지 않은 본문이 남은 소켓은 RST로 닫혀, 아직 보내는 중인 상대는 응답을 읽지 못하고 BrokenPipe/ConnectionReset을 받는다.
    시험 장비가 빨라 본문을 다 밀어 넣은 뒤 서버가 닫으면 통과, 늦으면 실패(시간에 따라 갈림).
    여기서는 '본문을 늦게 보냄'을 일부러 만들어 결정적으로 재현한다: 서버가 응답 뒤 남은 본문을 읽어 버려야(drain) 통과."""
    m = srv.login('g6d')
    n = 2_100_000                                       # 디자인 한도(2MB) 초과 -> 읽기 전에 413
    err, line = _late_body(srv, m, '/api/designs', n, 0.3)
    assert err is None and ' 413 ' in line, (err, line)
    # 같은 원리로: 그림 업로드 권리 확인 없음(403)·JSON 한도 초과(413)도 본문을 읽고 닫는다
    err, line = _late_body(srv, m, '/api/jobs', 200_000, 0.3)
    assert err is None and (' 413 ' in line or ' 403 ' in line), (err, line)


def test_101st_design_rejected(srv):
    m = srv.login('g7')
    small = {'app': 'ds-editor', 'version': 2, 'mode': 'free', 'canvas': {}}
    for i in range(100):
        assert create(m, small).status == 201, i
    r = create(m, small)
    assert r.status == 409 and r.json()['code'] == 'design_limit'
    assert srv.login('g7b').jreq('POST', '/api/designs', {'doc': small}).status == 201    # 다른 회원은 따로


@pytest.mark.parametrize('bad', [
    {'canvas': {'objects': [{'type': 'image', 'src': 'data:image/png;base64,iVBORw0KGgo='}]}},
    {'canvas': {'objects': [{'type': 'image', 'src': 'DATA:image/svg+xml,<svg onload=alert(1)>'}]}},
    {'canvas': {'backgroundImage': {'src': ' data:,hello'}}},
    {'canvas': {'objects': [{'fill': 'url(data:image/png;base64,AAA)'}]}},
    {'canvas': {'deep': [[[[{'x': ['data:text/html;base64,PHNjcmlwdD4=']}]]]]}},
    {'canvas': {'data:image/png;base64,AAAA': 1}},
])
def test_data_uri_rejected(srv, bad):
    m = srv.login('g8')
    r = create(m, doc(**bad))
    assert r.status == 400 and 'data:' in r.json()['error'], r.body


def test_data_uri_escaped_json_rejected(srv):
    m = srv.login('g8')
    raw = json.dumps({'doc': doc()}).replace('"version": "5.3.0"', '"version": "5.3.0", "src": "\\u0064ata:image/png;base64,AAAA"')
    assert '\\u0064ata' in raw
    r = srv.req('POST', '/api/designs', raw.encode(), m.h(True, **{'Content-Type': 'application/json'}))
    assert r.status == 400


def test_ordinary_text_with_data_word_ok(srv):
    m = srv.login('g8')
    for t in ('metadata: 2024', 'data: 2024년 자료', 'Big data: 분석', 'update,data;'):
        assert create(m, doc(t)).status == 201, t


@pytest.mark.parametrize('bad', [
    {'app': 'other'}, {'version': 1}, {'version': True}, {'mode': 'edit'}, {'mode': 'template', 'product_id': None},
    {'product_id': '../../etc/passwd'}, {'width': -1}, {'width': float('inf')}, {'canvas': 'x'}, {'edits': []}, {'source': '/etc/passwd'},
])
def test_doc_format_rejected(srv, bad):
    m = srv.login('g9')
    d = doc(); d.update(bad)
    body = json.dumps({'doc': d}, allow_nan=True).encode()
    r = srv.req('POST', '/api/designs', body, m.h(True, **{'Content-Type': 'application/json'}))
    assert r.status == 400, (bad, r.body)


def test_nan_and_bad_envelope_rejected(srv):
    m = srv.login('g9')
    h = m.h(True, **{'Content-Type': 'application/json'})
    assert srv.req('POST', '/api/designs', b'{"doc": {"app":"ds-editor","version":2,"mode":"free","canvas":{},"width":NaN}}', h).status == 400
    assert srv.req('POST', '/api/designs', b'{"doc": ' + b'[' * 100000 + b']' * 100000 + b'}', h).status == 400
    assert srv.req('POST', '/api/designs', json.dumps({'doc': doc(), 'path': '/x'}).encode(), h).status == 400
    assert m.jreq('POST', '/api/designs', {'doc': doc(), 'name': 'a\x00b'}).status == 400


def test_other_members_design_is_404(srv):
    a = srv.login('h1')
    b = srv.login('h2')
    did = create(a).json()['id']
    v = versions(a, did)[0]['v']
    for method, path, body in [('GET', '/api/designs/' + did, None), ('PUT', '/api/designs/' + did, {'rev': 1, 'doc': doc(), 'force': True}),
                               ('DELETE', '/api/designs/' + did, None), ('GET', '/api/designs/%s/versions' % did, None),
                               ('POST', '/api/designs/%s/versions' % did, {}), ('GET', '/api/designs/%s/versions/%d' % (did, v), None),
                               ('POST', '/api/designs/%s/versions/%d/restore' % (did, v), None)]:
        r = b.jreq(method, path, body)
        assert r.status == 404, (method, path, r.status)
    assert a.jreq('GET', '/api/designs/' + did).json()['doc'] == doc()
    assert b.jreq('GET', '/api/designs').json()['designs'] == []
    # 남의 버전 번호를 내 디자인 경로로 요청
    mine = create(b).json()['id']
    assert b.jreq('GET', '/api/designs/%s/versions/%d' % (mine, v)).status == 404
    assert b.jreq('POST', '/api/designs/%s/versions/%d/restore' % (mine, v)).status == 404


def test_auth_and_csrf(srv):
    m = srv.login('h3')
    assert srv.req('GET', '/api/designs').status == 401
    r = srv.req('POST', '/api/designs', json.dumps({'doc': doc()}).encode(), m.h(**{'Content-Type': 'application/json'}))
    assert r.status == 403 and r.json()['code'] == 'csrf'
    did = create(m).json()['id']
    assert srv.req('DELETE', '/api/designs/' + did, None, m.h()).status == 403
    assert srv.req('PUT', '/api/designs/' + did, json.dumps({'rev': 1, 'doc': doc()}).encode(), m.h(X_User='h3')).status == 403


@pytest.mark.parametrize('path', [
    '/api/designs/..%2F..%2Fqueue.sqlite', '/api/designs/../queue.sqlite', '/api/designs/{low}', '/api/designs/D%2E%2E',
    '/api/designs/{did}%2F..', '/api/designs/{did}/versions/1%2F..', '/api/designs/{did}/versions/-1', '/api/designs/{did}/versions/{v}x',
    '/api/designs/{did}/versions/{v}/restore/x', '/api/designs/{did}/..%2F..%2Fqueue.sqlite', '/api/designs/{did}/versions/0{v}%00',
])
def test_design_path_manipulation(srv, path):
    m = srv.login('h4')
    did = create(m).json()['id']
    v = versions(m, did)[0]['v']
    path = path.format(did=did, v=v, low=did.lower())
    for method in ('GET', 'POST', 'DELETE'):
        r = srv.req(method, path, b'{}' if method == 'POST' else None, m.h(method != 'GET', **{'Content-Type': 'application/json'}))
        assert r.status == 404, (method, path, r.status)
        assert b'SQLite' not in r.body
    assert m.jreq('GET', '/api/designs/' + did).status == 200


def png_bytes():
    from PIL import Image
    b = io.BytesIO(); Image.new('RGB', (10, 10), (1, 2, 3)).save(b, 'PNG'); return b.getvalue()


def upload(srv, m):
    r = srv.req('POST', '/api/assets', png_bytes(), m.h(True, **{'Content-Type': 'image/png'}))
    assert r.status == 201, r.body
    return r.json()['asset_id']


def test_delete_marks_assets_used_only_by_it(srv):
    pytest.importorskip('PIL')
    m = srv.login('k1')
    only, shared = upload(srv, m), upload(srv, m)
    d1 = create(m, doc(canvas={'objects': [{'type': 'image', 'asset_id': only}, {'type': 'image', 'asset_id': shared}]})).json()['id']
    create(m, doc(edits={'texts': [], 'images': [{'name': 'Layer 1', 'asset_id': shared}]}))
    con = sqlite3.connect(srv.data / 'queue.sqlite')
    assert con.execute('SELECT delete_after FROM assets WHERE id=?', (only,)).fetchone()[0] is None   # 쓰이는 동안은 예약 없음
    t = time.time()
    r = m.jreq('DELETE', '/api/designs/' + d1)
    assert r.status == 200 and r.json()['assets_scheduled'] == 1
    da = con.execute('SELECT delete_after FROM assets WHERE id=?', (only,)).fetchone()[0]
    assert da == pytest.approx(t + 30 * 86400, abs=60)                                                # 30일 뒤
    assert con.execute('SELECT delete_after FROM assets WHERE id=?', (shared,)).fetchone()[0] is None
    con.close()
    assert m.jreq('GET', '/api/designs/' + d1).status == 404
    assert m.jreq('GET', '/api/designs/%s/versions' % d1).status == 404


def test_too_many_assets_in_one_design(srv):
    pytest.importorskip('PIL')
    m = srv.login('k2')
    ids = [upload(srv, m) for _ in range(21)]
    r = create(m, doc(canvas={'objects': [{'type': 'image', 'asset_id': a} for a in ids]}))
    assert r.status == 400 and r.json()['code'] == 'too_many_assets'
    assert create(m, doc(canvas={'objects': [{'type': 'image', 'asset_id': a} for a in ids[:20]]})).status == 201


def test_unused_assets_deleted_after_grace(tmp_path):
    pytest.importorskip('PIL')
    s = L.QServer(tmp_path, DS_ASSET_GRACE_DAYS=0.00002, DS_SWEEP_SEC=0.3)      # 약 1.7초
    try:
        m = s.login('k3')
        kept, dropped, never = upload(s, m), upload(s, m), upload(s, m)
        create(m, doc(canvas={'objects': [{'asset_id': kept}]}))
        d2 = create(m, doc(canvas={'objects': [{'asset_id': dropped}]})).json()['id']
        m.jreq('DELETE', '/api/designs/' + d2)
        time.sleep(3)
        files = {p.name.split('.')[0] for p in (s.data / 'assets').rglob('A*')}
        assert kept in files and dropped not in files and never not in files
        assert s.req('GET', '/api/assets/%s/preview' % dropped, headers=m.h()).status == 404
        assert s.req('GET', '/api/assets/%s/preview' % kept, headers=m.h()).status == 200
    finally:
        s.stop()


def test_design_ids_match_ds_spec(srv):
    sys.path.insert(0, str(L.TOOLS))
    try:
        ds_spec = pytest.importorskip('ds_spec')
    finally:
        sys.path.remove(str(L.TOOLS))
    m = srv.login('k4')
    assert ds_spec.DESIGN_ID_RE.fullmatch(create(m).json()['id'])
