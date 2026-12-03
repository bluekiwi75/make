"""A20 회원 그림 업로드 (D20): 형식·크기 검증, Pillow로 다시 인코딩, 회원별 보관, asset_id, 경로·사칭 방어.

시험 그림은 모두 이 파일 안에서 합성한다(정상 PNG/JPEG, 위조 확장자, 머리 정보만 큰 그림, 깨진 파일, SVG, 움직이는 GIF·PNG 등).
"""
import hashlib, importlib.util, io, json, os, re, socket, struct, sys, time, zlib
from pathlib import Path

import pytest

PIL = pytest.importorskip('PIL')
from PIL import Image, ImageCms  # noqa: E402

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

AID_RE = re.compile(r'^A[0-9A-F]{24}$')


# ---------------------------------------------------------------- 합성 그림

def png(w=64, h=48, mode='RGB', color=(200, 30, 30), **kw):
    b = io.BytesIO()
    Image.new(mode, (w, h), color).save(b, 'PNG', **kw)
    return b.getvalue()


def noise_png(w=200, h=200):
    b = io.BytesIO()
    Image.frombytes('RGB', (w, h), os.urandom(w * h * 3)).save(b, 'PNG')
    return b.getvalue()


def jpeg(w=64, h=48, mode='RGB', color=(30, 30, 200), **kw):
    b = io.BytesIO()
    Image.new(mode, (w, h), color).save(b, 'JPEG', quality=90, **kw)
    return b.getvalue()


def chunk(t, data):
    return struct.pack('>I', len(data)) + t + data + struct.pack('>I', zlib.crc32(t + data) & 0xffffffff)


def png_header_only(w, h):
    """머리 정보(IHDR)에만 큰 크기가 적힌 작은 PNG (압축 폭탄 모양). 실제 화소 자료는 몇 바이트."""
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'\0' * 64)) + chunk(b'IEND', b''))


def icc_srgb():
    return ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()


def jpeg_with_gps_xmp_icc():
    im = Image.new('RGB', (80, 60), (10, 120, 10))
    ex = Image.Exif()
    ex[0x010F] = 'SecretCamMaker'
    gps = ex.get_ifd(0x8825)
    gps[1], gps[2], gps[3], gps[4] = 'N', (37.0, 33.0, 59.0), 'E', (126.0, 58.0, 41.0)
    b = io.BytesIO()
    im.save(b, 'JPEG', exif=ex, icc_profile=icc_srgb(), xmp=b'<x:xmpmeta>SecretLocationXMP</x:xmpmeta>')
    data = b.getvalue()
    src = Image.open(io.BytesIO(data))
    assert src.getexif().get_ifd(0x8825), '시험 준비: 원본에 위치 정보가 있어야 함'
    return data


# ---------------------------------------------------------------- 도우미

def up(srv, m, data, **extra):
    return srv.req('POST', '/api/assets', data, m.h(True, **dict({'Content-Type': 'application/octet-stream'}, **extra)))


def asset_files(srv):
    root = srv.data / 'assets'
    return [p for p in root.rglob('*') if p.is_file() and p.parent.name != 'tmp'] if root.exists() else []


def stored(srv, aid, kind='print'):
    fs = [p for p in asset_files(srv) if p.name.startswith(aid + '.' + kind + '.')]
    assert len(fs) == 1, fs
    return fs[0]


def raw_req(srv, data, timeout=5):
    s = socket.create_connection(('127.0.0.1', srv.port), timeout=timeout)
    t = time.monotonic()
    s.sendall(data)
    buf = b''
    try:
        while True:
            b = s.recv(65536)
            if not b:
                break
            buf += b
    except (socket.timeout, ConnectionResetError):
        pass
    s.close()
    return time.monotonic() - t, buf


@pytest.fixture(scope='module')
def srv(tmp_path_factory):
    s = L.QServer(tmp_path_factory.mktemp('assets'))
    yield s
    s.stop()


@pytest.fixture(scope='module')
def m(srv):
    return srv.login('a1', tier='standard')        # 그림 업로드는 등급과 무관(로그인 회원 전체, D17)


# ---------------------------------------------------------------- 받는 것

def test_png_accepted_and_reencoded(srv, m):
    data = png(64, 48) + b'<script>alert(1)</script>'          # 끝에 붙은 다른 내용
    r = up(srv, m, data)
    assert r.status == 201, r.body
    j = r.json()
    assert AID_RE.match(j['asset_id']) and (j['w'], j['h'], j['format']) == (64, 48, 'png')
    assert j['preview_url'] == '/api/assets/%s/preview' % j['asset_id']
    f = stored(srv, j['asset_id'])
    body = f.read_bytes()
    assert body != data and b'<script>' not in body                 # 서버가 다시 인코딩한 것만 보관
    assert Image.open(f).size == (64, 48)
    info = srv.req('GET', '/api/assets/' + j['asset_id'], headers=m.h()).json()
    assert info['w'] == 64 and info['format'] == 'png'


def test_jpeg_metadata_removed_icc_kept(srv, m):
    data = jpeg_with_gps_xmp_icc()
    r = up(srv, m, data)
    assert r.status == 201, r.body
    f = stored(srv, r.json()['asset_id'])
    body = f.read_bytes()
    out = Image.open(f)
    assert out.format == 'JPEG'
    assert not out.getexif().get_ifd(0x8825) and not dict(out.getexif())   # 위치 정보·EXIF 없음
    assert b'SecretCamMaker' not in body and b'SecretLocationXMP' not in body and b'Exif\x00\x00' not in body
    assert out.info.get('icc_profile') == Image.open(io.BytesIO(data)).info['icc_profile']   # 색 프로파일은 유지


def test_exif_orientation_applied(srv, m):
    im = Image.new('RGB', (40, 20), (255, 0, 0))
    ex = Image.Exif(); ex[0x0112] = 6                              # 90도 돌려 보여야 함
    b = io.BytesIO(); im.save(b, 'JPEG', exif=ex)
    r = up(srv, m, b.getvalue())
    assert r.status == 201 and (r.json()['w'], r.json()['h']) == (20, 40)


def test_cmyk_jpeg_kept_cmyk(srv, m):
    r = up(srv, m, jpeg(50, 50, 'CMYK', (10, 20, 30, 200)))
    assert r.status == 201 and r.json()['mode'] == 'CMYK'
    out = Image.open(stored(srv, r.json()['asset_id']))
    assert out.mode == 'CMYK'
    c = out.getpixel((25, 25))
    assert all(abs(a - b) <= 6 for a, b in zip(c, (10, 20, 30, 200))), c
    pv = srv.req('GET', r.json()['preview_url'], headers=m.h())
    assert pv.status == 200 and Image.open(io.BytesIO(pv.body)).mode == 'RGB'   # 화면용은 RGB


def test_preview_is_2000px_with_fixed_headers(srv, m):
    r = up(srv, m, png(3000, 200))
    aid = r.json()['asset_id']
    pv = srv.req('GET', '/api/assets/%s/preview' % aid, headers=m.h())
    assert pv.status == 200
    assert pv.header('Content-Type') == 'image/jpeg' and pv.header('X-Content-Type-Options') == 'nosniff'
    assert 'sandbox' in pv.header('Content-Security-Policy')
    assert Image.open(io.BytesIO(pv.body)).size == (2000, 133)
    assert Image.open(stored(srv, aid)).size == (3000, 200)       # 인쇄용은 원래 해상도
    r = up(srv, m, png(100, 100, 'RGBA', (0, 0, 0, 0)))
    pv = srv.req('GET', r.json()['preview_url'], headers=m.h())
    assert pv.header('Content-Type') == 'image/png' and Image.open(io.BytesIO(pv.body)).mode == 'RGBA'


def test_palette_and_grey_png(srv, m):
    assert up(srv, m, png(30, 30, 'P', 3)).status == 201
    assert up(srv, m, png(30, 30, 'L', 128)).status == 201
    assert up(srv, m, png(30, 30, '1', 1)).status == 201


# ---------------------------------------------------------------- 거부하는 것

def gif_animated():
    b = io.BytesIO()
    Image.new('P', (20, 20), 1).save(b, 'GIF', save_all=True, append_images=[Image.new('P', (20, 20), 2)], duration=100)
    return b.getvalue()


def apng():
    b = io.BytesIO()
    Image.new('RGB', (20, 20), (255, 0, 0)).save(b, 'PNG', save_all=True, append_images=[Image.new('RGB', (20, 20), (0, 0, 255))])
    data = b.getvalue()
    assert b'acTL' in data
    return data


def webp():
    try:
        b = io.BytesIO(); Image.new('RGB', (20, 20)).save(b, 'WEBP'); return b.getvalue()
    except Exception:
        return b'RIFF\x24\x00\x00\x00WEBPVP8 ' + b'\0' * 40


REJECT = {
    'svg': (b'<?xml version="1.0"?><svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', 415, 'format'),
    'gif_animated': (gif_animated(), 415, 'format'),
    'webp': (webp(), 415, 'format'),
    'pdf': (b'%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF', 415, 'format'),
    'html_named_png': (b'<html><script>alert(1)</script></html>', 415, 'format'),
    'tiff': (b'II*\x00' + b'\0' * 100, 415, 'format'),
    'png_magic_then_html': (b'\x89PNG\r\n\x1a\n<html><script>alert(1)</script></html>', 400, 'broken'),
    'truncated_png': (noise_png()[:5000], 400, 'broken'),
    'truncated_jpeg': (jpeg(400, 300)[:1500], 400, 'broken'),
    'apng': (apng(), 400, 'animated'),
    'side_10001': (png(10001, 1, 'L', 0), 400, 'too_many_pixels'),
    'pixels_56M_header_only': (png_header_only(8000, 7000), 400, 'too_many_pixels'),
    'bomb_100k_header_only': (png_header_only(100000, 100000), 400, 'too_many_pixels'),
    'empty_ihdr': (png_header_only(0, 0), 400, None),
    'too_short': (b'\xff\xd8\xff', 400, 'format'),
}


@pytest.mark.parametrize('case', list(REJECT))
def test_rejects(srv, m, case):
    data, code, why = REJECT[case]
    before = {p.name for p in asset_files(srv)}
    r = up(srv, m, data, **{'Content-Disposition': 'attachment; filename="x.png"'})    # 확장자는 보지 않음
    assert r.status == code, (case, r.status, r.body)
    if why:
        assert r.json()['code'] == why, (case, r.json())
    assert {p.name for p in asset_files(srv)} == before            # 아무것도 남지 않음
    assert not list((srv.data / 'assets' / 'tmp').glob('*'))


@pytest.fixture
def fresh(tmp_path):
    """메모리 최대치(VmHWM)를 재는 시험용 새 서버 (앞 시험의 최대치가 섞이지 않게)"""
    s = L.QServer(tmp_path)
    yield s, s.login('mem1')
    s.stop()


def test_real_bomb_rejected_before_decode(fresh):
    """5천만 화소를 넘는 실제 PNG(1비트, 파일은 작음). 디코딩 전에 거부하므로 빠르고 메모리가 늘지 않는다."""
    srv, m = fresh
    b = io.BytesIO(); Image.new('1', (7100, 7100), 0).save(b, 'PNG')
    data = b.getvalue()
    assert len(data) < 200_000
    up(srv, m, png(8, 8))                                           # Pillow를 미리 불러 둠(모듈 적재분 제외)
    base = srv.proc_status('VmHWM')
    t = time.monotonic()
    r = up(srv, m, data)
    assert r.status == 400 and r.json()['code'] == 'too_many_pixels'
    assert time.monotonic() - t < 2.0
    grow = srv.proc_status('VmHWM') - base
    print('\n[A20] 7100x7100 PNG 거부, 서버 메모리 최대 증가 %.1fMB' % (grow / 1024))
    assert grow < 20 * 1024                                         # 50M 화소를 펼쳤다면 50MB 이상


def test_over_20mb_rejected_before_body(srv, m):
    req = ('POST /api/assets HTTP/1.1\r\nHost: x\r\nCookie: %s\r\nX-CSRF-Token: %s\r\nContent-Length: 20000001\r\n\r\n' % (m.cookie, m.csrf)).encode()
    dt, buf = raw_req(srv, req + b'\x89PNG')
    assert b' 413 ' in buf.split(b'\r\n', 1)[0] and dt < 2.0
    req = ('POST /api/assets HTTP/1.1\r\nHost: x\r\nCookie: %s\r\nX-CSRF-Token: %s\r\n\r\n' % (m.cookie, m.csrf)).encode()
    dt, buf = raw_req(srv, req)                                     # 길이 없음
    assert b' 411 ' in buf.split(b'\r\n', 1)[0]


def test_upload_streams_to_disk(fresh):
    """19MB 본문을 메모리에 통째로 올리지 않는다(A13처럼 1MB씩 임시 파일로)."""
    srv, m = fresh
    up(srv, m, png(8, 8))
    data = b'\x89PNG\r\n\x1a\n' + os.urandom(19 * 1024 * 1024)
    base = srv.proc_status('VmHWM')
    r = up(srv, m, data)
    assert r.status == 400
    grow = srv.proc_status('VmHWM') - base
    print('\n[A20] 19MB 업로드 중 서버 메모리 최대 증가 %.1fMB' % (grow / 1024))
    assert grow < 10 * 1024


def test_needs_login_and_csrf(srv, m):
    assert srv.req('POST', '/api/assets', png(), {'Content-Type': 'image/png'}).status == 401
    assert srv.req('POST', '/api/assets', png(), m.h(**{'Content-Type': 'image/png'})).status == 403    # csrf 없음
    assert srv.req('GET', '/api/assets/A' + '0' * 24 + '/preview').status == 401


def test_quota_per_member(tmp_path):
    n = len(noise_png())
    s = L.QServer(tmp_path, DS_ASSET_QUOTA=int(n * 1.6))
    try:
        a = s.login('q1')
        assert up(s, a, noise_png()).status == 201
        r = up(s, a, noise_png())
        assert r.status == 413 and r.json()['code'] == 'quota'
        assert up(s, s.login('q2'), noise_png()).status == 201     # 다른 회원은 따로
    finally:
        s.stop()


# ---------------------------------------------------------------- 보관 위치·이름, 사칭, 경로 조작

def test_storage_names_random_and_per_member(srv, m):
    other = srv.login('..', tier='premium')                        # SUB_RE는 '..'도 허용한다 -> 경로로 쓰이면 안 됨
    r = up(srv, other, png(10, 10), **{'Content-Disposition': 'attachment; filename="../../evil_name.png"', 'X-Filename': 'evil_name.png'})
    assert r.status == 201
    aid = r.json()['asset_id']
    root = srv.data / 'assets'
    for p in root.rglob('*'):
        assert 'evil' not in p.name and p.name != '..'
        rel = p.relative_to(root).parts
        if p.is_file():
            assert re.match(r'^[0-9a-f]{32}$', rel[0]) and len(rel) == 2, rel
            assert re.match(r'^A[0-9A-F]{24}\.(print|preview)\.(png|jpg)$', rel[1]), rel
    assert stored(srv, aid).parent != stored(srv, up(srv, m, png(10, 10)).json()['asset_id']).parent   # 회원별 폴더
    log = srv.log()
    assert 'evil_name' not in log


def test_other_member_gets_404(srv, m):
    aid = up(srv, m, png(12, 12)).json()['asset_id']
    b = srv.login('a2')
    assert srv.req('GET', '/api/assets/%s/preview' % aid, headers=b.h()).status == 404
    assert srv.req('GET', '/api/assets/%s' % aid, headers=b.h()).status == 404
    assert srv.req('GET', '/api/assets/%s/preview' % ('A' + '1' * 24), headers=b.h()).status == 404   # 없는 것과 같은 응답
    spec = {'product_id': 'P1', 'edits': {'images': [{'name': 'Layer 1', 'asset_id': aid}]}}
    r = b.submit(spec)                                               # 남의 그림으로 발급 요청
    assert r.status == 404 and r.json()['code'] == 'asset_not_found'


@pytest.mark.parametrize('path', [
    '/api/assets/..%2F..%2Fqueue.sqlite/preview', '/api/assets/../queue.sqlite', '/api/assets/a0000000000000000000000000/preview',
    '/api/assets/A%2E%2E/preview', '/api/assets/A000000000000000000000000%00/preview', '/api/assets/A00000000000000000000000000/preview',
    '/api/assets/%41000000000000000000000000/preview/x',
])
def test_asset_path_manipulation(srv, m, path):
    r = srv.req('GET', path, headers=m.h())
    assert r.status == 404, (path, r.status)
    assert b'SQLite' not in r.body and b'root:' not in r.body


def test_worker_asset_fetch(tmp_path):
    cat = tmp_path / 'cat.json'
    cat.write_text(json.dumps({'P1': {'editable': {'texts': ['텍스트 2'], 'images': ['Layer 1']}}}), 'utf8')
    s = L.QServer(tmp_path, DS_IMAGE_EDITS=1, DS_CATALOG_PUBLIC=cat)
    try:
        assert '그림 바꾸기 발급 접수 켜짐' in s.out
        a = s.login('w1')
        aid = up(s, a, png(30, 20)).json()['asset_id']
        wpath = '/api/worker/assets/' + aid
        assert s.req('GET', wpath, headers=s.worker()).status == 404               # 아직 어떤 작업도 쓰지 않음
        assert a.submit({'product_id': 'P1', 'edits': {'images': [{'name': '숨은 칸', 'asset_id': aid}]}}).status == 400
        assert a.submit({'product_id': 'P1', 'edits': {'images': [{'name': 'Layer 1', 'asset_id': aid, 'file': '/etc/passwd'}]}}).status == 400
        r = a.submit({'product_id': 'P1', 'edits': {'images': [{'name': 'Layer 1', 'asset_id': aid}]}})
        assert r.status == 201
        jid = r.json()['id']
        assert s.req('GET', wpath, headers=s.worker()).status == 404               # 대기 중(rendering 아님)
        job = s.claim()
        assert job['edits']['images'] == [{'name': 'Layer 1', 'asset_id': aid}]
        w = s.req('GET', wpath, headers=s.worker())
        assert w.status == 200 and w.header('Content-Type') == 'image/png' and w.header('X-Content-Type-Options') == 'nosniff'
        assert w.header('X-Content-SHA256') == hashlib.sha256(w.body).hexdigest()
        assert w.body == stored(s, aid).read_bytes()
        assert s.req('GET', wpath).status == 401                                     # 작업기 토큰 필요
        assert s.req('GET', wpath, headers=a.h()).status == 401                      # 회원 쿠키로는 안 됨
        assert s.req('GET', wpath, headers={'Authorization': 'Bearer ' + s.keys['DS_SESSION_KEY']}).status == 401
        for bad in ('..%2Fqueue.sqlite', aid.lower(), aid + '%2F..', '..'):
            assert s.req('GET', '/api/worker/assets/' + bad, headers=s.worker()).status == 404
        assert s.upload(jid, L.fake_pdf()).status == 200
        assert s.req('GET', wpath, headers=s.worker()).status == 404               # 끝난 작업의 그림은 더 주지 않음
    finally:
        s.stop()


def test_image_edits_closed_by_default(srv, m):
    p = srv.login('a3')
    aid = up(srv, p, png(10, 10)).json()['asset_id']
    r = p.submit({'product_id': 'P1', 'edits': {'images': [{'name': 'Layer 1', 'asset_id': aid}]}})
    assert r.status == 400 and r.json()['code'] == 'image_edits_closed'          # A19·A21 전에는 접수하지 않음


def test_ids_match_ds_spec_format(srv, m):
    sys.path.insert(0, str(L.TOOLS))
    try:
        ds_spec = pytest.importorskip('ds_spec')
    finally:
        sys.path.remove(str(L.TOOLS))
    aid = up(srv, m, png(10, 10)).json()['asset_id']
    assert ds_spec.ASSET_ID_RE.fullmatch(aid)
