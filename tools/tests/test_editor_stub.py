"""디스 편집기 시험용 가짜 서버와 공통 도구 (PLAN A24~A26 편집기 쪽 시험).

- 편집기 정적 파일(ds-editor/)과 가짜 API(/api/me, /api/templates/…, /api/designs/…, A27 /api/assets…, A28 /api/jobs…)를 같은 주소로 제공한다.
  /api/assets·/api/jobs는 docs/notes/wave2-C.md(실제 ds_queue.py)의 응답 모양을 흉내 낸다. 작업 상태는 시험이 정한 순서(job_script)대로 바뀐다.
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
                          'sizes_mm': [[254.0, 42.4], [1000.0, 167.0]], 'bleed_default_mm': 2,
                       'editable': {'texts': ['summer', 'dream'], 'images': ['Layer 4']},
                          'layers': layers, 'font_substituted': True}
    return tpls, assets


# 실제 ds_queue.public_limits()의 키와 같다(값은 ds_config 기본값 기준)
LIMITS = {'spec_version': 1, 'bleed_min_mm': 0, 'bleed_max_mm': 3, 'size_min_pct': 10, 'size_max_pct': 2000, 'size_max_long_mm': 5000,
          'page_max_mm': 5000, 'marks_slug_mm': 5, 'max_texts': 50, 'max_text_len': 200, 'max_name_len': 100, 'max_images': 20,
          'image_types': ['image/jpeg', 'image/png'], 'image_max_bytes': 20000000, 'image_max_pixels': 50000000, 'image_max_side': 10000,
          'preview_side': 2000, 'asset_quota_bytes': 500000000, 'design_max_bytes': 2000000, 'design_max': 100, 'design_max_assets': 20}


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
        self.me = {'sub': '1001', 'tier': 'premium', 'tier_exp': None, 'csrf': CSRF, 'can_issue': True, 'tier_fresh': True,
                   'quota': {'month_limit': 30, 'month_used': 1, 'month_left': 29, 'day_limit': 10, 'day_used': 1, 'day_left': 9}}
        self.asset_store = {}         # asset_id -> {'w','h','png'}
        self.upload_delay = 0.0       # 업로드 응답을 늦춤(진행 표시 확인용)
        self.jobs = {}                # id -> {'spec', 'script': [(status, extra)], 'i'}
        self.job_replies = []         # POST /api/jobs 응답을 차례로 덮어씀: (code, body, headers)
        self.job_script = None        # 새 작업의 상태 순서(없으면 기본)
        self.image_edits = True       # False면 그림 편집 발급을 400 image_edits_closed (me.image_edits에도 반영)
        # wave5-Q 서버 API 흉내: 한도(limits), 권리 확인(rights), 작업 목록, 조회 간격(poll_after_sec)
        self.limits = dict(LIMITS)
        self.rights_required = True   # 실제 서버 기본(DS_REQUIRE_RIGHTS_ACK=1)과 같게
        self.rights_version = None    # DS_RIGHTS_TERMS_VERSION
        self.rights_acked = {}        # 판 -> 처음 확인 시각
        self.legacy_me = False        # True면 /api/me에 rights·limits·image_edits가 없는 옛 서버
        self.poll_after = 0.25        # 진행 중 작업의 poll_after_sec (None이면 키를 넣지 않음)
        self.asset_fail = None        # (code, body): 다음 그림 업로드를 이 응답으로
        # wave6 A40 인쇄 결과 미리보기 흉내(계약: POST /api/previews, GET /api/previews/<id>[/png], POST /api/jobs의 preview_id·ack_overlaps)
        self.preview_api = True       # False면 /api/previews가 404(미리보기 없는 옛 서버)
        self.pvs = {}                 # id -> {'spec', 'script', 'i', 'result'}
        self.preview_script = None    # 새 미리보기의 상태 순서(없으면 PV_SCRIPT)
        self.preview_result = None    # ready일 때 덧붙일 {'overlaps','blocking','warnings'} (없으면 겹침 없음)
        self.preview_replies = []     # POST /api/previews 응답을 차례로 덮어씀: (code, body, headers)
        self.preview_png = png_bytes(600, 100, (240, 240, 235))
        self.preview_png_fail = False # True면 PNG 요청을 404로
        self.require_preview = False  # True면 preview_id 없는 발급을 400 preview_required
        # wave8-Q D40 약관: None이면 terms 키가 없는 옛 서버. dict면 /api/config·/api/me의 terms{version, rights_version, required, ready}
        # (실제 ds_queue.terms_info 모양). version이 있으면 다른 판의 발급은 409 terms_changed(실제 create_job과 같음)
        self.terms = None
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
                if raw and path == '/api/assets':
                    body = '<%d bytes>' % len(raw)
                elif raw:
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
                if path.startswith('/d/') and stub.upstream:
                    return stub.proxy(self, raw)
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
        if h.command in ('POST', 'PUT') and not raw:
            hd['Content-Length'] = '0'
        c.request(h.command, h.path, body=raw if raw else None, headers=hd)
        r = c.getresponse()
        data = r.read()
        c.close()
        keep = [(k, v) for k, v in r.getheaders() if k.lower() in ('retry-after', 'location', 'content-security-policy')]
        h.send(r.status, data, r.getheader('Content-Type') or 'application/json', keep)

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
        if m == 'GET' and p == ['api', 'config']:
            return h.send(200, self.public_config())
        if not (h.member() or (self.upstream and 'ds_session=' in h.headers.get('Cookie', ''))):
            return h.send(401, {'error': '로그인이 필요합니다', 'code': 'login_required'})
        if m in ('POST', 'PUT', 'DELETE') and h.headers.get('X-CSRF-Token') != CSRF:
            return h.send(403, {'error': '위조 방지 토큰', 'code': 'csrf'})
        if m == 'GET' and p == ['api', 'me']:
            return h.send(200, self.me_view())
        if p == ['api', 'rights']:
            return self.rights_api(h, m, body)
        if p[:2] == ['api', 'assets']:
            return self.assets_api(h, m, p[2:], raw)
        if p[:2] == ['api', 'jobs']:
            return self.jobs_api(h, m, p[2:], body)
        if p[:2] == ['api', 'previews'] and self.preview_api:
            return self.previews_api(h, m, p[2:], body)
        if p == ['api', 'notifications'] and m == 'GET':
            return h.send(200, {'items': [], 'unseen': 0})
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


    # ---- wave5-Q: 공개 설정, 회원 정보, 권리 확인
    def public_config(self):
        return {'image_edits': self.image_edits, 'limits': self.limits,
                'poll': {'rendering_sec': 5, 'queued_sec': 10, 'per_ahead_sec': 2, 'max_sec': 60},
                'rights': {'required': self.rights_required, 'terms_version': self.rights_version}, 'terms_required': False} | (
                    {'terms': dict(self.terms)} if self.terms is not None else {})

    def rights_state(self):
        want = self.rights_version
        if want:
            return (want in self.rights_acked, want if want in self.rights_acked else None, self.rights_acked.get(want))
        if not self.rights_acked:
            return (False, None, None)
        v = max(self.rights_acked, key=lambda k: self.rights_acked[k])
        return (True, v, self.rights_acked[v])

    def me_view(self):
        out = dict(self.me)
        if self.legacy_me:
            return out
        cfg = self.public_config()
        acked, ver, ts = self.rights_state()
        out.setdefault('image_edits', cfg['image_edits'])
        out.setdefault('limits', cfg['limits'])
        out.setdefault('poll', cfg['poll'])
        out.setdefault('terms_required', False)
        out.setdefault('rights', dict(cfg['rights'], acked=acked, acked_version=ver, acked_at=ts))
        if 'terms' in cfg:
            out.setdefault('terms', cfg['terms'])
        return out

    def rights_api(self, h, m, body):
        if m == 'GET':
            acked, ver, ts = self.rights_state()
            return h.send(200, {'required': self.rights_required, 'terms_version': self.rights_version, 'acked': acked,
                                'acked_version': ver, 'acked_at': ts})
        if m != 'POST':
            return h.send(404, {'error': '없는 주소'})
        tv = body.get('terms_version') if isinstance(body, dict) else None
        if not isinstance(body, dict) or set(body) - {'terms_version'} or not isinstance(tv, str) or not re.fullmatch(r'[0-9A-Za-z._-]{1,20}', tv):
            return h.send(400, {'error': '형식 오류 (terms_version)', 'code': 'terms_version'})
        if self.rights_version and tv != self.rights_version:
            return h.send(409, {'error': '권리 확인 문구가 바뀌었습니다. 새 문구를 읽고 다시 확인해 주세요', 'code': 'rights_version',
                                'terms_version': self.rights_version})
        first = tv not in self.rights_acked
        self.rights_acked.setdefault(tv, self.now())
        return h.send(201 if first else 200, {'ok': True, 'terms_version': tv, 'acked_at': self.rights_acked[tv]})

    # ---- A20 그림 (실제 ds_queue.upload_asset의 응답 모양)
    def assets_api(self, h, m, p, raw):
        if m == 'POST' and not p:
            if self.rights_required and not self.rights_state()[0]:
                return h.send(403, {'error': '그림을 올리기 전에 "이 그림을 쓸 권리가 있습니다" 확인이 필요합니다', 'code': 'rights_required',
                                    'terms_version': self.rights_version})
            if self.asset_fail:
                code, b = self.asset_fail
                self.asset_fail = None
                return h.send(code, b)
            if self.upload_delay:
                time.sleep(self.upload_delay)
            if len(raw) > 20_000_000:
                return h.send(413, {'error': '그림 파일은 20MB 이하만 올릴 수 있습니다', 'code': 'too_large'})
            if not (raw.startswith(b'\x89PNG\r\n\x1a\n') or raw.startswith(b'\xff\xd8\xff')):
                return h.send(415, {'error': 'JPEG, PNG 그림만 올릴 수 있습니다', 'code': 'format'})
            from PIL import Image
            try:
                im = Image.open(io.BytesIO(raw)); im.load()
            except Exception:
                return h.send(400, {'error': '그림 파일이 손상되었거나 끝까지 읽을 수 없습니다 <b>확인</b>', 'code': 'decode'})
            w, hh = im.size
            pv = im.convert('RGB'); pv.thumbnail((2000, 2000))
            b = io.BytesIO(); pv.save(b, 'PNG')
            with self.lock:
                self.seq += 1
                aid = 'A%024X' % (0xABC000 + self.seq)
                self.asset_store[aid] = {'w': w, 'h': hh, 'png': b.getvalue()}
            return h.send(201, {'asset_id': aid, 'w': w, 'h': hh, 'format': 'PNG', 'mode': 'RGB', 'bytes': len(raw),
                                'preview_url': '/api/assets/%s/preview' % aid})
        a = self.asset_store.get(p[0]) if p else None
        if not a:
            return h.send(404, {'error': '그림을 찾을 수 없습니다'})
        if m == 'GET' and len(p) == 1:
            return h.send(200, {'asset_id': p[0], 'w': a['w'], 'h': a['h'], 'format': 'PNG', 'mode': 'RGB', 'bytes': 1,
                                'preview_url': '/api/assets/%s/preview' % p[0]})
        if m == 'GET' and len(p) == 2 and p[1] == 'preview':
            return h.send(200, a['png'], 'image/png')
        return h.send(404, {'error': '없는 주소'})

    # ---- A28 작업 (실제 ds_queue.create_job / job_status의 응답 모양)
    DEFAULT_SCRIPT = [('queued', {'ahead': 2}), ('queued', {'ahead': 1}), ('rendering', {}), ('ready', {})]

    def job_view(self, jid, j):
        st, extra = j['script'][min(j['i'], len(j['script']) - 1)]
        j['i'] += 1
        out = {'id': jid, 'issue_id': jid + ('-R%d' % j['reissue'] if j['reissue'] else ''), 'status': st, 'downloads': 0,
               'max_downloads': 5, 'error': None, 'reissue': j['reissue'], 'reissue_pending': st == 'reissue_queued'}
        if st in ('ready', 'downloaded'):
            out['expires'] = '2026-12-10 12:00:00'
            out['download_url'] = '/d/' + base64.urlsafe_b64encode(jid.encode()).decode().rstrip('=') + '.0123456789abcdef'
        if st in ('ready', 'downloaded', 'expired'):
            out['reissue_left'] = 2 - j['reissue']
        if st in ('queued', 'reissue_queued'):
            out['ahead'] = 0
        if self.poll_after is not None or st in self.TERMINAL:
            out['poll_after_sec'] = None if st in self.TERMINAL else self.poll_after
        out.update(extra)
        return out

    TERMINAL = ('ready', 'downloaded', 'expired', 'failed', 'hold')

    def job_list(self, h):
        """GET /api/jobs?limit&before (실제 ds_queue.list_jobs 모양: 최근 순, 편집 내용 없음, 상태는 조회해도 진행하지 않음)"""
        qs = urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query)
        limit = int(qs.get('limit', ['30'])[0])
        ids = sorted(self.jobs, key=lambda k: (self.jobs[k].get('created', 0), k), reverse=True)
        if 'before' in qs:
            if qs['before'][0] not in ids:
                return h.send(400, {'error': '목록 위치(before)가 틀립니다', 'code': 'bad_cursor'})
            ids = ids[ids.index(qs['before'][0]) + 1:]
        items = []
        for jid in ids[:limit]:
            j = self.jobs[jid]
            st, extra = j['script'][min(max(j['i'] - 1, 0), len(j['script']) - 1)]
            it = {'id': jid, 'issue_id': jid + ('-R%d' % j['reissue'] if j['reissue'] else ''), 'product_id': (j.get('spec') or {}).get('product_id'),
                  'status': st, 'created': j.get('created', 0), 'finished': None, 'reissue': j['reissue'], 'reissue_pending': st == 'reissue_queued',
                  'downloads': extra.get('downloads', 0), 'max_downloads': 5, 'design_id': (j.get('spec') or {}).get('design_id'),
                  'expires': None, 'expires_at': None}
            if st in ('ready', 'downloaded'):
                it['expires'] = 1796900000; it['expires_at'] = '2026-12-10 12:00:00'
            items.append(it)
        nxt = items[-1]['id'] if len(ids) > limit else None
        return h.send(200, {'items': items, 'next': nxt, 'limit': limit})

    def add_job(self, jid, spec, script=None, created=None, i=0):
        """다른 기기에서 접수된 작업처럼 스텁에 바로 넣는다"""
        with self.lock:
            self.jobs[jid] = {'spec': spec, 'script': list(script or self.DEFAULT_SCRIPT), 'i': i, 'reissue': 0,
                              'created': created if created is not None else self.now()}

    # ---- A40 미리보기 (작업 지시의 계약. 실제 ds_queue.py 구현 전)
    PV_SCRIPT = [('queued', {}), ('rendering', {}), ('ready', {})]

    @staticmethod
    def pv_key(spec):
        spec = spec if isinstance(spec, dict) else {}
        return json.dumps([spec.get(k) for k in ('product_id', 'size', 'edits', 'print')], sort_keys=True, ensure_ascii=False)

    def previews_api(self, h, m, p, body):
        if m == 'POST' and not p:
            if self.preview_replies:
                code, b, hdrs = self.preview_replies.pop(0)
                if code in (200, 201, 202) and isinstance(b, dict) and b.get('id') and b['id'] not in self.pvs:
                    self.pvs[b['id']] = {'spec': body, 'script': list(self.preview_script or self.PV_SCRIPT), 'i': 0, 'result': self.preview_result}
                return h.send(code, b, headers=hdrs)
            if not isinstance(body, dict) or not body.get('product_id') or set(body) - {'spec_version', 'product_id', 'design_id', 'size', 'edits', 'print', 'terms_version'}:
                return h.send(400, {'error': '형식 오류', 'code': 'spec_invalid'})
            with self.lock:
                self.seq += 1
                pid = 'PV-20261203-%012X' % (0xB0000 + self.seq)
                self.pvs[pid] = {'spec': body, 'script': list(self.preview_script or self.PV_SCRIPT), 'i': 0, 'result': self.preview_result}
            return h.send(202, {'id': pid, 'status': 'queued'})
        v = self.pvs.get(p[0]) if p else None
        if not v:
            return h.send(404, {'error': '미리보기를 찾을 수 없습니다', 'code': 'not_found'})
        if m == 'GET' and len(p) == 1:
            st, extra = v['script'][min(v['i'], len(v['script']) - 1)]
            v['i'] += 1
            out = {'id': p[0], 'status': st, 'overlaps': [], 'blocking': False, 'warnings': [], 'png_url': None,
                   'poll_after_sec': 0.2, 'expires': None}
            if st == 'ready':
                out.update(v['result'] or {})
                out.update(png_url='/api/previews/%s/png' % p[0], poll_after_sec=None, expires='2099-12-31 23:59:59')
            if st == 'failed':
                out['poll_after_sec'] = None
            out.update(extra)
            return h.send(200, out)
        if m == 'GET' and len(p) == 2 and p[1] == 'png':
            st = v['script'][min(max(v['i'] - 1, 0), len(v['script']) - 1)][0]
            if st != 'ready' or self.preview_png_fail:
                return h.send(404, {'error': '그림이 없습니다'})
            return h.send(200, self.preview_png, 'image/png')
        return h.send(404, {'error': '없는 주소'})

    def check_preview(self, body):
        """발급 접수의 미리보기 확인(계약): preview_id가 있으면 같은 내용이어야 하고, blocking 겹침은 ack_overlaps:true 필요"""
        pid = body.get('preview_id')
        if pid is None:
            return (400, {'error': '미리보기를 먼저 확인해 주세요', 'code': 'preview_required'}) if self.require_preview else None
        v = self.pvs.get(pid)
        if not v:
            return (404, {'error': '미리보기를 찾을 수 없습니다', 'code': 'preview_not_found'})
        if self.pv_key(v['spec']) != self.pv_key(body):
            return (400, {'error': '미리보기와 편집 내용이 다릅니다', 'code': 'preview_mismatch'})
        if (v['result'] or {}).get('blocking') and body.get('ack_overlaps') is not True:
            return (400, {'error': '겹침 확인이 필요합니다', 'code': 'overlap_unconfirmed'})
        return None

    def jobs_api(self, h, m, p, body):
        if m == 'POST' and not p:
            if isinstance(body, dict) and not self.job_replies:
                bad = self.check_preview(body)
                if bad:
                    return h.send(*bad)
            if self.job_replies:
                code, b, hdrs = self.job_replies.pop(0)
                if code in (200, 201) and isinstance(b, dict) and b.get('id') and b['id'] not in self.jobs:
                    self.jobs[b['id']] = {'spec': body, 'script': list(self.job_script or self.DEFAULT_SCRIPT), 'i': 0, 'reissue': 0, 'created': self.now()}
                return h.send(code, b, headers=hdrs)
            if not isinstance(body, dict) or not body.get('product_id'):
                return h.send(400, {'error': '형식 오류'})
            want = (self.terms or {}).get('version')
            if want and body.get('terms_version') is not None and body.get('terms_version') != want:
                return h.send(409, {'error': '약관이 바뀌었습니다. 새 약관을 읽고 다시 동의해 주세요', 'code': 'terms_changed', 'terms_version': want})
            if (body.get('edits') or {}).get('images'):
                if any(im.get('asset_id') not in self.asset_store for im in body['edits']['images']):
                    return h.send(404, {'error': '그림을 찾을 수 없습니다', 'code': 'asset_not_found'})
                if not self.image_edits:
                    return h.send(400, {'error': '그림 바꾸기 발급은 아직 열리지 않았습니다', 'code': 'image_edits_closed'})
            with self.lock:
                self.seq += 1
                jid = 'DS-20261203-%012X' % (0xA0000 + self.seq)
                self.jobs[jid] = {'spec': body, 'script': list(self.job_script or self.DEFAULT_SCRIPT), 'i': 0, 'reissue': 0, 'created': self.now()}
            q = self.me.get('quota') or {}
            return h.send(201, {'id': jid, 'status': 'queued', 'month_left': max(0, q.get('month_left', 30) - 1), 'day_left': max(0, q.get('day_left', 10) - 1)})
        if m == 'GET' and not p:
            return self.job_list(h)
        j = self.jobs.get(p[0]) if p else None
        if not j:
            return h.send(404, {'error': '작업을 찾을 수 없습니다'})
        if m == 'GET' and len(p) == 1:
            return h.send(200, self.job_view(p[0], j))
        if m == 'POST' and len(p) == 2 and p[1] == 'reissue':
            if j['reissue'] >= 2:
                return h.send(409, {'error': '무료 재발급 기간(30일) 또는 횟수(2회)가 지났습니다. 새 발급으로 진행해 주세요', 'code': 'new_issue'})
            j['reissue'] += 1
            j['script'] = [('reissue_queued', {}), ('ready', {})]
            j['i'] = 0
            return h.send(202, {'id': p[0], 'status': 'reissue_queued', 'reissue': j['reissue'], 'issue_id': '%s-R%d' % (p[0], j['reissue'])})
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


def preview_ready(pg, ack_overlap=None, timeout=10000, serve=None):
    """발급 창에서 "인쇄 결과 미리보기" -> 완료(또는 서버 미지원)까지 기다린 뒤 확인란 체크(②, 겹침이 있으면 ①).
    serve: 실서버 시험에서 미리보기를 대신 처리할 함수(요청이 대기 중이 되면 한 번 부름)"""
    if pg.get_attribute('#iss-pv', 'data-state') not in ('unsupported', 'notallowed'):
        pg.click('#pv-start')
    if serve:
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state !== 'requesting'", timeout=timeout)
        if pg.get_attribute('#iss-pv', 'data-state') == 'waiting':
            serve()
    pg.wait_for_function("['ready', 'unsupported', 'notallowed', 'failed', 'timeout', 'limited'].includes(document.getElementById('iss-pv').dataset.state)",
                         timeout=timeout)
    st = pg.get_attribute('#iss-pv', 'data-state')
    assert st in ('ready', 'unsupported', 'notallowed'), (st, pg.inner_text('#pv-status'))
    if pg.is_visible('#pv-ack-overlap-row') and ack_overlap is not False:
        pg.check('#pv-ack-overlap')
    pg.check('#pv-ack-color')
    return st


def wait_state(pg, st, timeout=15000):
    pg.wait_for_function("document.getElementById('save-status').dataset.state === %s" % json.dumps(st), timeout=timeout)
