"""A24 편집기 템플릿 API (docs/notes/wave2-E.md 계약): 회원만, 미리보기만 공개, 경로 조작 404, 속도·하루 한도.

템플릿 폴더(ds_batch run 출력 모양)와 공개 카탈로그는 시험마다 임시 폴더에 합성한다.
"""
import importlib.util, io, json, os, socket
from pathlib import Path

import pytest
from PIL import Image

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)


def png(color=(200, 10, 10)):
    b = io.BytesIO()
    Image.new('RGB', (8, 4), color).save(b, 'PNG')
    return b.getvalue()


def make_tpl(root):
    t = root / 'tpl'
    for d in ('layers', 'assets/L1', 'assets/L2', 'preview'):
        (t / d).mkdir(parents=True, exist_ok=True)
    (t / 'assets/L1/0.png').write_bytes(png())
    (t / 'assets/L1/photo.jpg').write_bytes(b'\xff\xd8\xff\xe0fakejpeg')
    (t / 'assets/L2/0.png').write_bytes(png((0, 0, 255)))
    (t / 'preview/L1.png').write_bytes(png((1, 2, 3)))
    secret = root / 'outside.png'
    secret.write_bytes(b'SECRET-OUTSIDE')
    os.symlink(secret, t / 'assets/L1/link.png')
    os.symlink(secret, t / 'preview/L3.png')
    layers = {'w': 1000, 'h': 167, 'scale': 0.5, 'layers': [
        {'kind': 'image', 'name': 'Layer 4', 'x': 0, 'y': 0, 'w': 10, 'h': 10, 'src': 'assets/L1/0.png'},
        {'kind': 'image', 'name': 'short', 'src': 'assets/photo.jpg'},
        {'kind': 'image', 'name': 'data', 'src': 'data:image/png;base64,AAAA'},
        {'kind': 'image', 'name': 'ext', 'src': 'https://evil.example/x.png'},
        {'kind': 'image', 'name': 'up', 'src': 'assets/../layers/L1.json'},
        {'kind': 'image', 'name': 'other', 'src': 'assets/L2/0.png'},
        {'kind': 'text', 'name': 'summer', 'text': 'SUMMER', 'font': 'X', 'size': 12}]}
    (t / 'layers/L1.json').write_text(json.dumps(layers), 'utf8')
    (t / 'layers/L2.json').write_text(json.dumps({'w': 10, 'h': 10, 'layers': []}), 'utf8')
    (t / 'layers/L3.json').write_text(json.dumps({'w': 10, 'h': 10, 'layers': []}), 'utf8')
    cat = {'30004063_2': {'trim_mm': [254.0, 42.4], 'category': 'large', 'sizes_mm': [[254.0, 42.4]], 'bleed_default_mm': 3,
                          'editable': {'texts': ['summer'], 'images': ['Layer 4']}, 'layers_id': 'L1',
                          'sources': {'ai': {'path': '/원본/비밀.ai'}}},
           'P2': {'layers_id': 'L2', 'editable': {}}, 'P3': {'layers_id': 'L3'},
           'BAD': {'layers_id': '../layers'}, 'NOFILE': {'layers_id': 'L9'}, 'NOLID': {'trim_mm': [1, 1]}}
    cp = root / 'catalog_public.json'
    cp.write_text(json.dumps(cat, ensure_ascii=False), 'utf8')
    return t, cp


def start(tmp_path, relax=True, **env):
    t, cp = make_tpl(tmp_path)
    return L.QServer(tmp_path, relax=relax, DS_TEMPLATE_DIR=str(t), DS_CATALOG_PUBLIC=str(cp), **env)


@pytest.fixture
def srv(tmp_path):
    s = start(tmp_path)
    yield s
    s.stop()


PID = '30004063_2'


def raw_get(srv, path, headers=None):
    """http.client가 바꾸지 않도록 경로를 그대로 보낸다(%2e, 역슬래시 등)."""
    s = socket.create_connection(('127.0.0.1', srv.port), timeout=10)
    h = ''.join('%s: %s\r\n' % kv for kv in (headers or {}).items())
    s.sendall(('GET %s HTTP/1.0\r\n%s\r\n' % (path, h)).encode('latin1'))
    buf = b''
    while True:
        b = s.recv(65536)
        if not b:
            break
        buf += b
    s.close()
    return int(buf.split(b' ', 2)[1])


def test_guest_gets_only_preview(srv):
    assert srv.req('GET', '/api/templates/' + PID).status == 401
    assert srv.req('GET', '/api/templates/%s/assets/0.png' % PID).status == 401
    r = srv.req('GET', '/api/templates/%s/preview' % PID)
    assert r.status == 200 and r.header('Content-Type') == 'image/png' and r.header('X-Content-Type-Options') == 'nosniff'
    assert r.body == png((1, 2, 3))
    assert srv.req('GET', '/api/templates/P2/preview').status == 404          # 미리보기 파일 없음
    assert srv.req('GET', '/api/templates/P3/preview').status == 404          # 링크(밖을 가리킴)


def test_member_gets_template_json(srv):
    m = srv.login('1001', 'none')                       # D17: 로그인 회원 전체
    r = srv.req('GET', '/api/templates/' + PID, headers=m.h())
    assert r.status == 200, r.body
    assert r.header('Cache-Control') == 'no-store'
    d = r.json()
    assert d['product_id'] == PID and d['w'] == 1000 and d['h'] == 167
    assert d['editable'] == {'texts': ['summer'], 'images': ['Layer 4']} and d['trim_mm'] == [254.0, 42.4]
    assert d['font_substituted'] is False
    srcs = {l['name']: l.get('src') for l in d['layers']}
    assert srcs == {'Layer 4': 'assets/0.png', 'short': 'assets/photo.jpg', 'data': None, 'ext': None, 'up': None, 'other': None, 'summer': None}
    body = r.body.decode('utf8')
    assert 'sources' not in body and '원본' not in body and '비밀' not in body


@pytest.mark.parametrize('path', ['/api/templates/NOPE', '/api/templates/BAD', '/api/templates/NOFILE', '/api/templates/NOLID',
                                  '/api/templates/..', '/api/templates/%2e%2e', '/api/templates/.hidden', '/api/templates/P1%2f..',
                                  '/api/templates/' + PID + '/../P2', '/api/templates/a%5c..', '/api/templates/' + 'x' * 41,
                                  '/api/templates//etc/passwd'])
def test_bad_product_ids_404(srv, path):
    m = srv.login('1001')
    assert raw_get(srv, path, {'Cookie': m.cookie}) == 404


def test_assets_only_after_opening_template(srv):
    m = srv.login('1001')
    a = '/api/templates/%s/assets/0.png' % PID
    assert srv.req('GET', a, headers=m.h()).status == 404                     # 템플릿을 열지 않고 그림만 가져가기
    assert srv.req('GET', '/api/templates/' + PID, headers=m.h()).status == 200
    r = srv.req('GET', a, headers=m.h())
    assert r.status == 200 and r.body == png() and r.header('Content-Type') == 'image/png'
    assert r.header('X-Content-Type-Options') == 'nosniff' and 'private' in r.header('Cache-Control')
    assert srv.req('GET', '/api/templates/%s/assets/L1/0.png' % PID, headers=m.h()).status == 200      # ds_batch 원래 모양
    assert srv.req('GET', '/api/templates/%s/assets/photo.jpg' % PID, headers=m.h()).header('Content-Type') == 'image/jpeg'
    other = srv.login('2002')
    assert srv.req('GET', a, headers=other.h()).status == 404                 # 다른 회원은 따로 열어야 함


@pytest.mark.parametrize('rest', ['link.png', '0.PNG', '../../layers/L1.json', '%2e%2e/%2e%2e/layers/L1.json', 'L2/0.png', '0.png/x',
                                  '..%2f..%2foutside.png', 'L1/../L2/0.png', '0.gif', '0.png%00.png', 'a\\..\\0.png', '.png'])
def test_asset_path_tricks_404(srv, rest):
    m = srv.login('1001')
    assert srv.req('GET', '/api/templates/' + PID, headers=m.h()).status == 200
    assert raw_get(srv, '/api/templates/%s/assets/%s' % (PID, rest), {'Cookie': m.cookie}) == 404


def test_rate_and_day_limits(tmp_path):
    s = start(tmp_path, DS_RATE_TEMPLATE_PER_MIN=4, DS_TEMPLATE_DAY_MAX=2)
    try:
        m = s.login('1001')
        get = lambda pid: s.req('GET', '/api/templates/' + pid, headers=m.h())
        assert get(PID).status == 200 and get('P2').status == 200
        r = get('P3')
        assert r.status == 429 and r.json()['code'] == 'template_day_limit' and int(r.header('Retry-After')) > 0
        r = get(PID)                                                           # 같은 템플릿 다시 열기는 하루 한도에 안 셈(분당 4번째)
        assert r.status == 200
        r = get(PID)
        assert r.status == 429 and r.json()['code'] == 'rate_limited'
    finally:
        s.stop()


def test_assets_have_own_bucket(tmp_path):
    """일반 회원 요청 제한(분당 5)이 걸려 있어도 템플릿 그림 여러 장은 받을 수 있다(템플릿 하나에 그림이 많음)."""
    s = start(tmp_path, relax=False, DS_RATE_MEMBER_PER_MIN=5, DS_RATE_IP_PER_MIN=5)
    try:
        m = s.login('1001')
        assert s.req('GET', '/api/templates/' + PID, headers=m.h()).status == 200
        codes = [s.req('GET', '/api/templates/%s/assets/0.png' % PID, headers=m.h()).status for _ in range(20)]
        assert codes == [200] * 20
    finally:
        s.stop()


def test_off_without_template_dir(tmp_path):
    s = L.QServer(tmp_path)
    try:
        m = s.login('1001')
        assert s.req('GET', '/api/templates/' + PID, headers=m.h()).status == 404
        assert s.req('GET', '/api/templates/%s/preview' % PID).status == 404
    finally:
        s.stop()


@pytest.mark.parametrize('pid,ok', [('30004063.2', True), ('a_b-c', True), ('a..b', False), ('.x', False), ('_x', False),
                                    ('P1\n', False), ('x' * 41, False)])
def test_issue_product_id_matches_ds_spec(tmp_path, pid, ok):
    """접수 명세의 상품 번호 규칙 = ds_spec.PRODUCT_ID_RE = 템플릿 주소 규칙 (점 허용, '..'·끝 줄바꿈 거부)."""
    s = L.QServer(tmp_path)
    try:
        r = s.login('1001').submit({'product_id': pid})
        assert r.status == (201 if ok else 400), r.body
    finally:
        s.stop()
