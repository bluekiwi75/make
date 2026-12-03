"""디스 편집기 시험용 가짜 서버와 공통 도구 (PLAN A24~A26 편집기 쪽 시험).

- 편집기 정적 파일(ds-editor/)과 가짜 API(/api/me, /api/templates/…, /api/designs/…)를 같은 주소로 제공한다.
  실제 대기열(ds_queue.py)의 템플릿·디자인 API는 아직 없으므로, docs/notes/wave2-E.md에 적은 계약대로 흉내 낸다.
- api=False면 /api/ 아래는 모두 404(정적 서버만 있는 경우와 같음).
- 회원 인증: 쿠키 ds_session=SESSION, 쓰기 요청은 X-CSRF-Token=CSRF 이어야 한다(아니면 403).
- 브라우저는 127.0.0.1 밖으로 나가는 요청을 모두 막고 기록한다(외부 주소로 새는 요청이 없음을 확인하는 데 씀).
이 파일 자체에는 시험이 없다(도우미).
"""
import base64, io, json, os, re, threading, time, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
EDITOR = os.path.join(REPO, 'ds-editor')
SESSION = 'stub-session-value'
CSRF = 'stub-csrf-value'
SHOTS = os.environ.get('DS_SHOTS') or ''

TYPES = {'.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
         '.json': 'application/json', '.png': 'image/png'}


def load_samples():
    s = open(os.path.join(EDITOR, 'samples.js'), encoding='utf8').read()
    return json.loads(s[s.index('=') + 1:].strip().rstrip(';'))


def png_bytes(w=8, h=8, color=(200, 30, 30)):
    from PIL import Image
    b = io.BytesIO()
    Image.new('RGB', (w, h), color).save(b, 'PNG')
    return b.getvalue()


def build_templates():
    """samples.js의 두 샘플을 서버 템플릿 형식(계약)으로 바꾼다. 그림은 assets/<n>.png 상대 주소."""
    smp = {s['id']: s for s in load_samples()}
    tpls, assets = {}, {}
    a = smp['s1']
    tpls['677252W'] = {'product_id': '677252W', 'w': a['w'], 'h': a['h'], 'trim_mm': [180.0, 30.0], 'category': 'large',
                       'sizes_mm': [[180.0, 30.0]], 'editable': {'texts': ['텍스트 2', '텍스트 3', '텍스트 4'], 'images': []},
                       'layers': a['layers'], 'font_substituted': False}
    b = smp['s2']
    layers = []
    for i, l in enumerate(b['layers']):
        l = dict(l)
        if l['kind'] == 'image':
            data = base64.b64decode(l['src'].split(',', 1)[1])
            fn = 'assets/%d.png' % i
            assets[('30004063_2', fn)] = data
            l['src'] = fn
        layers.append(l)
    tpls['30004063_2'] = {'product_id': '30004063_2', 'w': b['w'], 'h': b['h'], 'trim_mm': [254.0, 42.4], 'category': 'large',
                          'sizes_mm': [[254.0, 42.4]], 'editable': {'texts': ['summer', 'dream'], 'images': ['Layer 4']},
                          'layers': layers, 'font_substituted': True}
    return tpls, assets


class Stub:
    def __init__(self, api=True, upstream=None):
        self.api = api
        self.upstream = upstream      # 실제 ds_queue.py 포트: /api/me, /api/designs… 는 그쪽으로 넘긴다
        self.log = []                  # (시각, 메서드, 경로, 본문 dict 또는 None)
        self.templates, self.assets = build_templates()
        self.previews = {pid: png_bytes(80, 14, (90, 60, 40)) for pid in self.templates}
        self.designs = {}
        self.seq = 0
        self.lock = threading.Lock()
        self.fail_saves = 0           # 다음 N번의 저장(PUT/POST designs)을 503으로
        stub = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def send(self, code, body=b'', ctype='application/json', headers=()):
                if isinstance(body, (dict, list)):
                    body = json.dumps(body, ensure_ascii=False).encode()
                self.send_response(code)
                self.send_header('Content-Type', ctype)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Cache-Control', 'no-store')
                for k, v in headers: self.send_header(k, v)
                self.end_headers()
                if self.command != 'HEAD': self.wfile.write(body)

            def member(self):
                c = self.headers.get('Cookie', '')
                return ('ds_session=' + SESSION) in c

            def handle_any(self):
                url = urllib.parse.urlsplit(self.path)
                path = url.path
                n = int(self.headers.get('Content-Length') or 0)
                raw = self.rfile.read(n) if n else b''
                body = None
                if raw:
                    try: body = json.loads(raw)
                    except ValueError: body = '<bad json>'
                with stub.lock:
                    stub.log.append((time.time(), self.command, self.path, body, len(raw)))
                if path.startswith('/api/'):
                    if not stub.api:
                        return self.send(404, b'<html>404</html>', 'text/html')
                    if stub.upstream and not path.startswith('/api/templates/'):
                        return stub.proxy(self, raw)
                    return stub.route(self, self.command, path, body, raw)
                # 정적 파일
                rel = urllib.parse.unquote(path).lstrip('/') or 'index.html'
                full = os.path.realpath(os.path.join(EDITOR, rel))
                if not full.startswith(EDITOR + os.sep) or not os.path.isfile(full):
                    return self.send(404, b'not found', 'text/plain')
                ext = os.path.splitext(full)[1]
                self.send(200, open(full, 'rb').read(), TYPES.get(ext, 'application/octet-stream'))

            do_GET = do_POST = do_PUT = do_DELETE = do_HEAD = handle_any

        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        self.url = 'http://127.0.0.1:%d/' % self.port
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown(); self.httpd.server_close()

    # ---- 기록 조회
    def calls(self, method=None, prefix='/api/'):
        with self.lock:
            return [x for x in self.log if x[2].startswith(prefix) and (method is None or x[1] == method)]

    def saves(self):
        return [x for x in self.calls() if x[1] in ('PUT', 'POST') and re.match(r'^/api/designs(/[^/]+)?$', x[2].split('?')[0])]

    def proxy(self, h, raw):
        import http.client
        c = http.client.HTTPConnection('127.0.0.1', self.upstream, timeout=30)
        hd = {k: h.headers[k] for k in ('Cookie', 'X-CSRF-Token', 'Content-Type', 'Accept') if h.headers.get(k)}
        c.request(h.command, h.path, body=raw if raw else None, headers=hd)
        r = c.getresponse()
        data = r.read()
        c.close()
        h.send(r.status, data, r.getheader('Content-Type') or 'application/json')

    # ---- 가짜 API (docs/notes/wave2-E.md 계약)
    def now(self):
        return time.time()

    DOC_KEYS = {'app', 'version', 'mode', 'product_id', 'width', 'height', 'canvas', 'edits'}

    def bad_doc(self, doc):
        """ds_queue.valid_doc(A22)와 같은 큰 규칙: 정해진 키만, canvas는 객체/배열, 템플릿은 product_id 필수"""
        if not isinstance(doc, dict) or set(doc) - self.DOC_KEYS: return True
        if doc.get('app') != 'ds-editor' or doc.get('version') != 2 or doc.get('mode') not in ('template', 'free'): return True
        if doc['mode'] == 'template' and not doc.get('product_id'): return True
        return not isinstance(doc.get('canvas'), (dict, list))

    def route(self, h, m, path, body, raw):
        p = [urllib.parse.unquote(x) for x in path.split('/') if x]
        # 템플릿 미리보기는 공개
        if m == 'GET' and len(p) == 4 and p[:2] == ['api', 'templates'] and p[3] == 'preview':
            if p[2] in self.previews: return h.send(200, self.previews[p[2]], 'image/png')
            return h.send(404, {'error': '없음'})
        if not (h.member() or (self.upstream and 'ds_session=' in h.headers.get('Cookie', ''))):
            return h.send(401, {'error': '로그인이 필요합니다', 'code': 'login_required'})
        if m in ('POST', 'PUT', 'DELETE') and h.headers.get('X-CSRF-Token') != CSRF:
            return h.send(403, {'error': '위조 방지 토큰', 'code': 'csrf'})
        if m == 'GET' and p == ['api', 'me']:
            return h.send(200, {'sub': '1001', 'tier': 'premium', 'tier_exp': None, 'csrf': CSRF})
        if p[:2] == ['api', 'templates'] and m == 'GET':
            pid = p[2] if len(p) > 2 else ''
            if pid not in self.templates or '..' in path or '%2e' in path.lower():
                return h.send(404, {'error': '없는 상품'})
            if len(p) == 3:
                return h.send(200, self.templates[pid])
            key = (pid, '/'.join(p[3:]))
            if key in self.assets:
                return h.send(200, self.assets[key], 'image/png')
            return h.send(404, {'error': '없음'})
        if p[:2] == ['api', 'designs']:
            return self.designs_api(h, m, p[2:], body, raw)
        return h.send(404, {'error': '없는 주소'})

    def designs_api(self, h, m, p, body, raw):
        if m in ('POST', 'PUT') and len(p) <= 1 and self.fail_saves > 0:
            self.fail_saves -= 1
            return h.send(503, {'error': '잠시 후 다시'})
        if len(raw) > 2_000_000:
            return h.send(413, {'error': '2MB 초과'})
        if b'data:' in raw:
            return h.send(400, {'error': '본문에 data: 주소가 있습니다'})
        with self.lock:
            if m == 'GET' and not p:
                lst = [{k: d[k] for k in ('id', 'name', 'rev', 'updated')} | {'mode': d['doc'].get('mode'), 'product_id': d['doc'].get('product_id')}
                       for d in sorted(self.designs.values(), key=lambda d: d['updated'], reverse=True)]
                return h.send(200, {'designs': lst})
            if m == 'POST' and not p:
                if not isinstance(body, dict) or self.bad_doc(body.get('doc')):
                    return h.send(400, {'error': '디자인 형식 오류', 'code': 'doc'})
                self.seq += 1
                did = 'D%016d' % self.seq
                d = {'id': did, 'name': str(body.get('name') or '새 디자인')[:100], 'rev': 1, 'updated': self.now(), 'doc': body['doc'], 'versions': []}
                self.designs[did] = d
                return h.send(201, {'id': did, 'rev': 1, 'updated': d['updated'], 'name': d['name']})
            d = self.designs.get(p[0]) if p else None
            if not d:
                return h.send(404, {'error': '없는 디자인'})
            if len(p) == 1 and m == 'GET':
                return h.send(200, {k: d[k] for k in ('id', 'name', 'rev', 'updated', 'doc')})
            if len(p) == 1 and m == 'PUT':
                if not isinstance(body, dict) or ('doc' not in body and 'name' not in body) or ('doc' in body and self.bad_doc(body['doc'])):
                    return h.send(400, {'error': '형식 오류', 'code': 'doc'})
                if body.get('rev') != d['rev'] and body.get('force') is not True:
                    return h.send(409, {'error': '다른 곳에서 수정됨', 'code': 'conflict', 'rev': d['rev'], 'updated': d['updated']})
                if 'doc' in body:
                    d['versions'].append({'v': len(d['versions']) + 1, 'kind': 'auto', 'name': None, 'created': d['updated'], 'doc': d['doc']})
                    d['doc'] = body['doc']
                if 'name' in body:
                    d['name'] = str(body['name'])[:100]
                d['rev'] += 1
                d['updated'] = self.now()
                return h.send(200, {'id': d['id'], 'rev': d['rev'], 'updated': d['updated']})
            if len(p) == 1 and m == 'DELETE':
                del self.designs[d['id']]
                return h.send(200, {'ok': True})
            if len(p) == 2 and p[1] == 'versions' and m == 'GET':
                return h.send(200, {'versions': [{k: v[k] for k in ('v', 'kind', 'name', 'created')} for v in reversed(d['versions'])]})
            if len(p) == 2 and p[1] == 'versions' and m == 'POST':
                if sum(1 for v in d['versions'] if v['kind'] == 'named') >= 10:
                    return h.send(400, {'error': '이름 붙인 버전은 10개까지입니다'})
                v = {'v': len(d['versions']) + 1, 'kind': 'named', 'name': str((body or {}).get('name') or '')[:60],
                     'created': self.now(), 'doc': d['doc']}
                d['versions'].append(v)
                return h.send(201, {'v': v['v']})
            if len(p) == 4 and p[1] == 'versions' and p[3] == 'restore' and m == 'POST':
                v = next((x for x in d['versions'] if str(x['v']) == p[2]), None)
                if not v: return h.send(404, {'error': '없는 버전'})
                d['versions'].append({'v': len(d['versions']) + 1, 'kind': 'auto', 'name': None, 'created': d['updated'], 'doc': d['doc']})
                d['doc'] = v['doc']; d['rev'] += 1; d['updated'] = self.now()
                return h.send(200, {'id': d['id'], 'rev': d['rev'], 'updated': d['updated']})
        return h.send(404, {'error': '없는 주소'})


# ------------------------------------------------------------------ 브라우저
def _chromium_reason():
    try:
        from playwright.sync_api import sync_playwright  # noqa: F401
    except Exception:
        return 'playwright 파이썬 패키지 없음'
    exe = os.environ.get('DS_CHROMIUM') or None
    if exe and not os.path.exists(exe):
        return 'DS_CHROMIUM 경로에 Chromium 없음: %s' % exe
    return None


@pytest.fixture(scope='module')
def browser():
    why = _chromium_reason()
    if why: pytest.skip('편집기 브라우저 시험 건너뜀: ' + why)
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    try:
        b = pw.chromium.launch(executable_path=os.environ.get('DS_CHROMIUM') or None)
    except Exception as e:
        pw.stop()
        pytest.skip('편집기 브라우저 시험 건너뜀: Chromium 실행 실패: %s' % str(e).splitlines()[0][:120])
    yield b
    b.close(); pw.stop()


@pytest.fixture
def stub():
    s = Stub(api=True)
    yield s
    s.close()


@pytest.fixture
def static():
    s = Stub(api=False)
    yield s
    s.close()


class Ctx:
    """브라우저 맥락 + 외부 요청 차단 기록"""
    def __init__(self, browser, server, login=False, config=None):
        self.server = server
        self.external = []
        self.ctx = browser.new_context(viewport={'width': 1400, 'height': 860}, accept_downloads=True)
        if login:
            self.login()
        if config:
            self.ctx.add_init_script('window.DS_CONFIG = %s;' % json.dumps(config))

        def route(r):
            u = urllib.parse.urlsplit(r.request.url)
            if u.hostname in ('127.0.0.1',) or u.scheme in ('data', 'blob'):
                return r.continue_()
            self.external.append(r.request.url)
            return r.abort()
        self.ctx.route('**/*', route)

    def login(self):
        self.ctx.add_cookies([
            {'name': 'ds_session', 'value': SESSION, 'url': self.server.url, 'httpOnly': True},
            {'name': 'ds_csrf', 'value': CSRF, 'url': self.server.url}])

    def page(self, query=''):
        pg = self.ctx.new_page()
        pg.errors = []
        pg.on('pageerror', lambda e: pg.errors.append(str(e)))
        pg.goto(self.server.url + 'index.html' + query)
        pg.wait_for_function("document.body.dataset.ready === '1'", timeout=20000)
        pg.wait_for_timeout(250)
        return pg

    def close(self):
        self.ctx.close()


def shot(pg, name):
    if SHOTS:
        os.makedirs(SHOTS, exist_ok=True)
        pg.screenshot(path=os.path.join(SHOTS, name + '.png'))


def fill_field(pg, name, text):
    loc = pg.locator('#tpl-fields li[data-name="%s"] input, #tpl-fields li[data-name="%s"] textarea' % (name, name))
    loc.fill(text)
    pg.wait_for_timeout(250)   # 기록 묶음(160ms) 지나기


def field_msg(pg, name):
    return pg.locator('#tpl-fields li[data-name="%s"] .msg' % name).inner_text()


def status(pg):
    return pg.get_attribute('#save-status', 'data-state')


def wait_state(pg, st, timeout=15000):
    pg.wait_for_function("document.getElementById('save-status').dataset.state === %s" % json.dumps(st), timeout=timeout)
