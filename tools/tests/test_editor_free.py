"""편집기 자유 모드 회귀 + REVIEW E5~E9 (헤드리스 브라우저). 서버 API 없는 정적 서버로 연다."""
import base64, io, json, os

import pytest

from test_editor_stub import Ctx, browser, static, stub, shot, png_bytes  # noqa: F401  (픽스처)


@pytest.fixture
def ctx(browser, static):
    c = Ctx(browser, static)
    yield c
    c.close()


def n_objs(pg):
    return pg.evaluate('window.__ds.canvas.getObjects().length')


def test_free_mode_basics(ctx, static):
    pg = ctx.page()
    assert pg.evaluate('window.__ds.getMode()') == 'free'
    assert n_objs(pg) == 3                                   # 처음 화면
    assert pg.is_visible('nav.tools') and not pg.is_visible('#p-tpl')
    # 글꼴 목록은 fonts.json에서
    fonts = json.load(open(os.path.join(os.path.dirname(__file__), '..', '..', 'ds-editor', 'fonts.json'), encoding='utf8'))
    picks = []
    for f in fonts['fonts']:                                  # version 2: 선택 목록은 pick이 거짓이 아닌 항목(같은 글꼴은 한 번)
        if f.get('pick') is not False and f['family'] not in picks:
            picks.append(f['family'])
    assert pg.eval_on_selector_all('#font option', 'els => els.map(e => e.value)') == picks
    # 글자 추가 -> 실행 취소 -> 다시
    pg.click('[data-add=text]'); pg.wait_for_timeout(400)
    assert n_objs(pg) == 4
    pg.click('#undo'); pg.wait_for_timeout(400)
    assert n_objs(pg) == 3
    pg.click('#redo'); pg.wait_for_timeout(400)
    assert n_objs(pg) == 4
    # 선택한 글자 내용 수정
    pg.evaluate("(() => { const c = window.__ds.canvas; c.setActiveObject(c.getObjects()[3]); c.fire('selection:created', {}); })()")
    pg.fill('#txt', '바뀐 글자'); pg.wait_for_timeout(300)
    assert pg.evaluate('window.__ds.canvas.getObjects()[3].text') == '바뀐 글자'
    # 샘플 가져오기 (자유)
    pg.select_option('#load-sample', '0'); pg.wait_for_timeout(1200)
    assert n_objs(pg) == 11 and pg.evaluate('window.__ds.getMode()') == 'free'
    pg.click('#undo'); pg.wait_for_timeout(600)
    assert n_objs(pg) == 4
    pg.click('#redo'); pg.wait_for_timeout(800)
    # PNG 저장
    with pg.expect_download() as d:
        pg.click('#export')
    data = open(d.value.path(), 'rb').read()
    assert data[:8] == b'\x89PNG\r\n\x1a\n' and d.value.suggested_filename == 'ds-design-2041x340.png'
    # JSON 저장: version 2, 자유 모드
    with pg.expect_download() as d:
        pg.click('#save-json')
    doc = json.load(open(d.value.path(), encoding='utf8'))
    assert doc['app'] == 'ds-editor' and doc['version'] == 2 and doc['mode'] == 'free'
    assert doc['product_id'] is None and doc['edits'] == {'texts': [], 'images': []} and len(doc['canvas']['objects']) == 11
    # 새로 열고 그 JSON 불러오기
    pg2 = ctx.page()
    pg2.set_input_files('#json-file', d.value.path()); pg2.wait_for_timeout(1500)
    assert n_objs(pg2) == 11 and pg2.evaluate('window.__ds.getSize()')['w'] == 2041
    # 옛 version 1 파일도 자유 모드로
    v1 = {'app': 'ds-editor', 'version': 1, 'width': 500, 'height': 400, 'canvas': doc['canvas']}
    pg2.set_input_files('#json-file', files=[{'name': 'old.json', 'mimeType': 'application/json', 'buffer': json.dumps(v1).encode()}])
    pg2.wait_for_timeout(1500)
    assert pg2.evaluate('window.__ds.getMode()') == 'free' and pg2.evaluate('window.__ds.getSize()')['w'] == 500
    shot(pg2, 'free-sample')
    assert not pg.errors and not pg2.errors
    # 비로그인·서버 없음: /api 호출이 하나도 없다
    assert static.calls() == []


def _png_header_only(w, h):
    """IHDR만 있는 PNG (화소 데이터 없음) - 머리 정보로만 거부되는지 확인"""
    import struct, zlib
    ihdr = struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)
    chunk = b'IHDR' + ihdr
    return b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + chunk + struct.pack('>I', zlib.crc32(chunk))


def test_image_attach_limits_E9(ctx):
    pg = ctx.page()
    toast = lambda: pg.inner_text('#toast')
    pg.set_input_files('#img-file', files=[{'name': 'ok.png', 'mimeType': 'image/png', 'buffer': png_bytes(300, 200)}])
    pg.wait_for_timeout(800)
    assert n_objs(pg) == 4 and pg.evaluate('window.__ds.canvas.getObjects()[3].type') == 'image'
    # 머리에 2만×2만(4억 화소)으로 적힌 PNG: 디코딩 전에 거부
    pg.set_input_files('#img-file', files=[{'name': 'huge.png', 'mimeType': 'image/png', 'buffer': _png_header_only(20000, 20000)}])
    pg.wait_for_timeout(600)
    assert n_objs(pg) == 4 and '너무 큽니다' in toast()
    # 긴 변 10,001px
    pg.set_input_files('#img-file', files=[{'name': 'long.png', 'mimeType': 'image/png', 'buffer': _png_header_only(10001, 10)}])
    pg.wait_for_timeout(600)
    assert n_objs(pg) == 4 and '너무 큽니다' in toast()
    # 확장자만 png인 SVG
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><script>alert(1)</script></svg>'
    pg.set_input_files('#img-file', files=[{'name': 'x.png', 'mimeType': 'image/png', 'buffer': svg}])
    pg.wait_for_timeout(600)
    assert n_objs(pg) == 4 and 'PNG' in toast()
    # 20MB 초과
    big = png_bytes(4, 4) + b'\0' * 20_000_100
    pg.set_input_files('#img-file', files=[{'name': 'big.png', 'mimeType': 'image/png', 'buffer': big}])
    pg.wait_for_timeout(800)
    assert n_objs(pg) == 4 and '20MB' in toast()
    assert not pg.errors


def test_external_urls_blocked_E8(ctx):
    pg = ctx.page()
    ok_png = 'data:image/png;base64,' + base64.b64encode(png_bytes(20, 20)).decode()
    doc = {'app': 'ds-editor', 'version': 1, 'width': 600, 'height': 400, 'canvas': {
        'version': '6.7.1', 'background': '#ffffff',
        'backgroundImage': {'type': 'Image', 'src': 'https://evil.example/bg.png', 'left': 0, 'top': 0},
        'objects': [
            {'type': 'Rect', 'left': 10, 'top': 10, 'width': 50, 'height': 50, 'fill': '#ff0000'},
            {'type': 'Image', 'src': 'http://evil.example/track.png', 'left': 0, 'top': 0, 'width': 10, 'height': 10},
            {'type': 'Image', 'src': '//evil.example/x.png', 'left': 0, 'top': 0, 'width': 10, 'height': 10},
            {'type': 'Image', 'src': ok_png, 'left': 100, 'top': 100, 'width': 20, 'height': 20},
            {'type': 'Rect', 'left': 0, 'top': 0, 'width': 5, 'height': 5,
             'fill': {'type': 'pattern', 'source': 'https://evil.example/p.png', 'repeat': 'repeat'}},
            {'type': 'Group', 'left': 0, 'top': 0, 'objects': [{'type': 'Image', 'src': 'https://evil.example/g.png'}]},
            {'type': 'Unknownthing', 'href': 'https://evil.example/u'}]}}
    pg.set_input_files('#json-file', files=[{'name': 'evil.json', 'mimeType': 'application/json', 'buffer': json.dumps(doc).encode()}])
    pg.wait_for_timeout(1500)
    types = pg.evaluate('window.__ds.canvas.getObjects().map(o => o.type)')
    assert types == ['rect', 'image', 'rect', 'group']
    assert '외부 주소' in pg.inner_text('#notice')
    assert not any('evil.example' in u for u in ctx.external), ctx.external
    assert not pg.errors


def test_storage_full_notice_E6(ctx):
    pg = ctx.page()
    # 브라우저 저장소를 실제로 가득 채운다
    pg.evaluate("""() => { const s = 'x'.repeat(256 * 1024); let i = 0;
        try { for (;;) localStorage.setItem('fill' + (i++), s); } catch (e) {}
        const t = 'y'.repeat(1024); try { for (;;) localStorage.setItem('fill' + (i++), t); } catch (e) {} }""")
    assert pg.is_hidden('#notice') or 'store' not in (pg.get_attribute('#notice', 'data-keys') or '')
    pg.set_input_files('#img-file', files=[{'name': 'n.png', 'mimeType': 'image/png', 'buffer': png_bytes(600, 600, (10, 200, 90))}])
    pg.wait_for_timeout(1000)
    assert 'store' in pg.get_attribute('#notice', 'data-keys')
    assert '저장 공간' in pg.inner_text('#notice')
    shot(pg, 'free-storage-full')
    # 비우면 다음 변경에서 알림이 사라진다
    pg.evaluate("() => { for (const k of Object.keys(localStorage)) if (k.startsWith('fill')) localStorage.removeItem(k); }")
    pg.click('[data-add=rect]'); pg.wait_for_timeout(600)
    assert 'store' not in (pg.get_attribute('#notice', 'data-keys') or '')


def test_undo_memory_pool_E7(ctx):
    pg = ctx.page()
    # 잡음이 많은 큰 그림(데이터 주소 수 MB)
    from PIL import Image
    b = io.BytesIO(); Image.frombytes('RGB', (1500, 1500), os.urandom(1500 * 1500 * 3)).save(b, 'PNG')
    pg.set_input_files('#img-file', files=[{'name': 'noise.png', 'mimeType': 'image/png', 'buffer': b.getvalue()}])
    pg.wait_for_timeout(2500)
    img_len = pg.evaluate("window.__ds.canvas.getObjects().find(o => o.type === 'image').getSrc().length")
    assert img_len > 2_000_000
    for i in range(15):
        pg.evaluate("(i) => { const o = window.__ds.canvas.getObjects()[0]; o.set('left', 50 + i * 7); window.__ds.canvas.fire('object:modified', {target: o}); }", i)
        pg.wait_for_timeout(220)
    info = pg.evaluate('window.__ds.histInfo()')
    assert info['n'] >= 15
    assert info['chars'] < img_len / 4, info            # 기록 16개가 그림을 복사하지 않는다
    assert info['pool'] == 1
    # 실행 취소로 그림이 있는 상태와 없는 상태를 오가도 그림이 살아난다
    for _ in range(16):
        pg.click('#undo'); pg.wait_for_timeout(120)
    pg.wait_for_timeout(800)
    assert not any(t == 'image' for t in pg.evaluate('window.__ds.canvas.getObjects().map(o => o.type)'))
    for _ in range(16):
        pg.click('#redo'); pg.wait_for_timeout(150)
    pg.wait_for_timeout(1200)
    assert pg.evaluate("window.__ds.canvas.getObjects().filter(o => o.type === 'image').map(o => o.getSrc().length)") == [img_len]
    assert not pg.errors


def test_font_failure_notice_E5(ctx):
    pg = ctx.page()
    # 시험 환경은 외부(구글 글꼴) 요청을 막는다 -> 기본 글꼴로 보인다는 안내
    pg.wait_for_function("(document.getElementById('notice').dataset.keys || '').includes('font')", timeout=10000)
    assert '글꼴' in pg.inner_text('#notice')
    assert any('fonts.googleapis.com' in u for u in ctx.external)
    assert all('fonts.g' in u for u in ctx.external), ctx.external     # 글꼴 말고는 밖으로 안 나감
