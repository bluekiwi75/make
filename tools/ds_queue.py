#!/usr/bin/env python3
"""디스(DS) 작업 대기열 + 만료 다운로드 서버 (웹서버 쪽, 파이썬 표준 라이브러리만 사용)

역할: 회원의 인쇄 작업 접수 -> 로컬 작업기가 가져감(pull) -> 결과 PDF 임시 보관 -> 만료 링크로 다운로드 -> 기간/횟수 지나면 삭제.
앞단에 HTTPS 프록시(Caddy/nginx)를 두고 이 서버는 127.0.0.1에만 붙입니다(D22).

실행:
  export DS_WORKER_TOKEN=... DS_WIZHOME_KEY=... DS_SESSION_KEY=... DS_LINK_KEY=...   (각 32자 이상, 서로 달라야 함)
  python3 -I tools/ds_queue.py --port 8800 --data ./queue_data
  python3 -I tools/ds_queue.py devtoken --sub 1001 --tier premium     (시험용 회원 토큰 발급, DS_WIZHOME_KEY 사용)

환경변수 (자세한 것은 docs/WIZHOME_TOKEN.md)
  비밀값  DS_WORKER_TOKEN 작업기 Bearer / DS_WIZHOME_KEY 위즈홈 토큰(HS256) / DS_SESSION_KEY 세션 쿠키 / DS_LINK_KEY 다운로드 링크
          교체 중에는 각각 *_OLD 에 이전 값을 두면 둘 다 받습니다. 모든 값은 서로 달라야 하며 같으면 시작을 거부합니다.
  인증    DS_TOKEN_ISS(기본 wizhome) DS_TOKEN_MAX_LIFE(기본 600초) DS_SESSION_TTL(기본 43200초)
          DS_DEV_AUTH=1 이면 X-User 헤더 인증을 켭니다(개발·시험 전용, 기본 꺼짐)
  작업    DS_TTL_SEC(다운로드 기간, 기본 7일) DS_MAX_DL(횟수, 기본 5) DS_LEASE_SEC(점유 제한, 기본 600) DS_MAX_ACTIVE(회원당 진행 중, 기본 5)
          DS_MAX_PDF(업로드 한도, 기본 500MB) DS_MAX_JSON(JSON 본문 한도, 기본 64KB) DS_CATALOG_PUBLIC(공개용 카탈로그 JSON, 있으면 상품번호·편집 이름 확인)
  연결    DS_IO_TIMEOUT(소켓 시간 제한, 기본 30초) DS_MIN_RATE(최소 전송 속도 B/s, 기본 16384) DS_MAX_CONN(동시 연결, 기본 128) DS_SWEEP_SEC(만료 정리 주기, 기본 60)

API
  GET|POST /auth/handoff          위즈홈 토큰(token, next) -> 세션 쿠키(ds_session, ds_csrf) + 302 이동
  POST /auth/logout               세션 쿠키 삭제
  GET  /api/me                    회원: {"sub","tier","tier_exp","csrf"}
  POST /api/jobs                  회원: 편집 명세 -> {"id","status"}           (쿠키 + X-CSRF-Token 헤더)
  GET  /api/jobs/<id>             회원: 상태, 만료일, 다운로드 링크(준비되면)
  GET|HEAD /d/<링크토큰>           회원: PDF 다운로드 (쿠키로 본인 확인, 기간·횟수 확인. HEAD는 횟수 불변)
  POST /api/worker/claim          작업기: 대기 작업 1건 점유 (Authorization: Bearer 토큰)
  POST /api/worker/<id>/meta      작업기: 결과 메타(JSON). 업로드 앞뒤 어느 쪽이든 가능
  PUT  /api/worker/<id>/result    작업기: 결과 PDF 업로드 (Content-Length 필수, X-Content-SHA256 권장, 옛 X-Meta도 받음)
  POST /api/worker/<id>/fail      작업기: 실패 보고 {"error","hold"}
상태: queued -> rendering -> ready -> (downloaded) -> expired / failed / hold
"""
import argparse, base64, hashlib, hmac, json, os, re, secrets, socket, sqlite3, sys, tempfile, threading, time
import urllib.parse
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CFG = {}
DBLOCK = threading.Lock()   # DB 접근 구간에서만 잡는다 (본문 수신·파일 전송 중에는 잡지 않음)
INFLIGHT = {}               # 작업번호 -> 진행 중인 다운로드 수 (DBLOCK 안에서만 바꿈)
CHUNK = 1 << 20             # 업로드·다운로드 단위 1MB
MAX_TEXT = 200
MAX_EDITS = 50
MAX_NAME = 100
TIERS = ('none', 'standard', 'premium', 'gold')
ID_RE = re.compile(r'^(?:DS-\d{8}-[0-9A-F]{12}|J\d{8}-[0-9A-F]{8})$', re.A)   # 새 형식 + 옛 형식
SUB_RE = re.compile(r'^[A-Za-z0-9_.-]{1,64}$', re.A)
PRODUCT_RE = re.compile(r'^[A-Za-z0-9_-]{1,40}$', re.A)
DESIGN_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$', re.A)
JTI_RE = re.compile(r'^[\x21-\x7e]{1,128}$', re.A)
B64URL_RE = re.compile(r'^[A-Za-z0-9_-]*$', re.A)
SHA_RE = re.compile(r'^[0-9a-f]{64}$', re.A)
DIGITS_RE = re.compile(r'^[0-9]{1,15}$', re.A)
SECRET_ENVS = ('DS_WORKER_TOKEN', 'DS_WIZHOME_KEY', 'DS_SESSION_KEY', 'DS_LINK_KEY')


class HTTPErr(Exception):
    def __init__(self, status, msg, **extra):
        super().__init__(msg)
        self.code, self.msg, self.extra = status, msg, extra


class ClientGone(Exception):
    """상대가 연결을 끊었거나 너무 느림."""


# ---------------------------------------------------------------- 공통 부호화

def b64u_enc(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def b64u_dec(s):
    if not isinstance(s, str) or not B64URL_RE.match(s) or len(s) % 4 == 1:
        raise ValueError('base64url')
    return base64.urlsafe_b64decode(s + '=' * (-len(s) % 4))


def hs256(key, msg):
    return hmac.new(key.encode(), msg if isinstance(msg, bytes) else msg.encode(), hashlib.sha256).digest()


def is_num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# ---------------------------------------------------------------- 인증 (나중에 ds_auth.py로 옮길 수 있게 한곳에 모음)

class AuthError(Exception):
    """회원 토큰 거부. code는 거부 사유(응답의 code)."""


def jwt_encode(claims, key):
    """HS256 JWT 만들기. 시험·개발용(devtoken) — 실제 발급은 위즈홈이 한다."""
    h = b64u_enc(json.dumps({'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':')).encode())
    p = b64u_enc(json.dumps(claims, separators=(',', ':'), ensure_ascii=False).encode())
    return h + '.' + p + '.' + b64u_enc(hs256(key, h + '.' + p))


def verify_member_token(tok, keys, now=None, iss='wizhome', aud='ds', max_life=600, skew=300):
    """위즈홈 토큰을 검증하고 내용(dict)을 돌려준다. jti 중복 확인은 호출한 쪽(DB)에서 한다."""
    now = time.time() if now is None else now
    if not isinstance(tok, str) or not 10 < len(tok) <= 4096:
        raise AuthError('format')
    parts = tok.split('.')
    if len(parts) != 3:
        raise AuthError('format')
    try:
        hdr = json.loads(b64u_dec(parts[0]))
        sig = b64u_dec(parts[2])
    except Exception:
        raise AuthError('format')
    if not isinstance(hdr, dict) or hdr.get('alg') != 'HS256' or 'crit' in hdr:
        raise AuthError('alg')            # none, HS512, RS256 등 모두 거부
    signing = (parts[0] + '.' + parts[1]).encode()
    if not any(hmac.compare_digest(hs256(k, signing), sig) for k in keys):
        raise AuthError('signature')
    try:
        c = json.loads(b64u_dec(parts[1]))
    except Exception:
        raise AuthError('format')
    if not isinstance(c, dict):
        raise AuthError('format')
    if c.get('iss') != iss:
        raise AuthError('iss')
    a = c.get('aud')
    if not (a == aud or (isinstance(a, list) and aud in a)):
        raise AuthError('aud')
    exp, iat = c.get('exp'), c.get('iat')
    if not is_num(exp) or not is_num(iat):
        raise AuthError('claims')
    if exp <= now:
        raise AuthError('expired')
    if iat > now + skew:
        raise AuthError('iat_future')
    if exp - iat > max_life:
        raise AuthError('lifetime')
    if not isinstance(c.get('sub'), str) or not SUB_RE.match(c['sub']):
        raise AuthError('sub')
    if c.get('tier') not in TIERS:
        raise AuthError('tier')
    if 'tier_exp' in c and c['tier_exp'] is not None and not is_num(c['tier_exp']):
        raise AuthError('claims')
    if not isinstance(c.get('jti'), str) or not JTI_RE.match(c['jti']):
        raise AuthError('jti')
    return c


def session_make(claims, now):
    s = {'sub': claims['sub'], 'tier': claims['tier'], 'tier_exp': claims.get('tier_exp'),
         'tchk': int(now), 'iat': int(now), 'exp': int(now + CFG['session_ttl']), 'n': secrets.token_urlsafe(16)}
    body = b64u_enc(json.dumps(s, separators=(',', ':')).encode())
    return body + '.' + b64u_enc(hs256(CFG['session_keys'][0], 'sess.' + body)), s


def session_read(val, now=None):
    now = time.time() if now is None else now
    try:
        body, sig = val.split('.')
        sigb = b64u_dec(sig)
        if not any(hmac.compare_digest(hs256(k, 'sess.' + body), sigb) for k in CFG['session_keys']):
            return None
        s = json.loads(b64u_dec(body))
        if not isinstance(s, dict) or not is_num(s.get('exp')) or s['exp'] <= now:
            return None
        if not isinstance(s.get('sub'), str) or not SUB_RE.match(s['sub']) or s.get('tier') not in TIERS:
            return None
        return s
    except Exception:
        return None


def csrf_for(s, key=None):
    return b64u_enc(hs256(key or CFG['session_keys'][0], 'csrf.' + s['n'])[:24])


def csrf_ok(s, given):
    return bool(given) and any(hmac.compare_digest(csrf_for(s, k), given) for k in CFG['session_keys'])


def make_link(job_id, exp):
    body = '%s.%d' % (job_id, int(exp))
    return b64u_enc(body.encode()) + '.' + hmac.new(CFG['link_keys'][0].encode(), body.encode(), hashlib.sha256).hexdigest()[:32]


def parse_link(tok):
    try:
        b, sig = tok.rsplit('.', 1)
        body = b64u_dec(b).decode()
        if not any(hmac.compare_digest(sig, hmac.new(k.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]) for k in CFG['link_keys']):
            return None
        jid, exp = body.rsplit('.', 1)
        if not ID_RE.match(jid) or not DIGITS_RE.match(exp):
            return None
        return jid, int(exp)
    except Exception:
        return None


def safe_next(n):
    """이동할 주소는 이 사이트 안의 경로만 허용 (열린 이동 방지)."""
    if not isinstance(n, str) or not n or len(n) > 512 or not n.startswith('/') or n.startswith('//') or '\\' in n:
        return '/'
    if any(ord(ch) < 0x21 or ord(ch) == 0x7f for ch in n):
        return '/'
    u = urllib.parse.urlsplit(n)
    if u.scheme or u.netloc:
        return '/'
    return urllib.parse.quote(n, safe=''.join(chr(c) for c in range(0x21, 0x7f)))   # 한글 등은 %로 (헤더는 ASCII만)


# ---------------------------------------------------------------- DB

def connect():
    con = sqlite3.connect(os.path.join(CFG['data'], 'queue.sqlite'), timeout=30)
    con.row_factory = sqlite3.Row
    return con


def q(fn):
    """DB 작업 하나를 짧은 잠금 안에서 실행한다."""
    with DBLOCK:
        con = connect()
        try:
            r = fn(con)
            con.commit()
            return r
        finally:
            con.close()


def init_db():
    con = connect()
    con.execute('PRAGMA journal_mode=WAL')
    con.execute("""CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, user TEXT, product_id TEXT, spec TEXT, status TEXT, created REAL, claimed REAL,
        finished REAL, expires REAL, downloads INTEGER DEFAULT 0, max_dl INTEGER, file TEXT, sha256 TEXT, meta TEXT, error TEXT)""")
    con.execute('CREATE TABLE IF NOT EXISTS used_jti(jti TEXT PRIMARY KEY, exp REAL)')
    con.execute('CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created)')
    con.execute('CREATE INDEX IF NOT EXISTS jobs_user ON jobs(user, status)')
    con.commit(); con.close()


def files_dir():
    return os.path.join(CFG['data'], 'files')


def remove_file(fp):
    """files 폴더 안의 파일만 지운다."""
    if not fp:
        return
    base = os.path.realpath(files_dir()) + os.sep
    rp = os.path.realpath(fp)
    if rp.startswith(base) and os.path.isfile(rp):
        try: os.remove(rp)
        except OSError: pass


def expire_sweep(now=None):
    """만료 파일 삭제, 점유 시간 지난 작업 되돌리기, 오래된 jti 정리. 배경 스레드가 DS_SWEEP_SEC마다 실행."""
    now = time.time() if now is None else now

    def run(con):
        rows = con.execute("SELECT id,file FROM jobs WHERE status IN ('ready','downloaded') AND expires<?", (now,)).fetchall()
        for r in rows:
            con.execute("UPDATE jobs SET status='expired', file=NULL WHERE id=?", (r['id'],))
        con.execute("UPDATE jobs SET status='queued', claimed=NULL WHERE status='rendering' AND claimed<?", (now - CFG['lease'],))
        con.execute('DELETE FROM used_jti WHERE exp<?', (now - 3600,))
        return [r['file'] for r in rows]
    for fp in q(run):   # 파일 삭제는 잠금 밖에서
        remove_file(fp)


def sweeper():
    while True:
        time.sleep(CFG['sweep'])
        try: expire_sweep()
        except Exception as e: sys.stderr.write('sweep 오류 %s\n' % type(e).__name__)


# ---------------------------------------------------------------- 입력 검증 (Q7)

TOP_KEYS = {'spec_version', 'product_id', 'design_id', 'size', 'edits', 'print', 'terms_version'}


def bad_chars(s, allow_nl):
    for ch in s:
        o = ord(ch)
        if (o < 32 and not (allow_nl and ch == '\n')) or 0x7f <= o <= 0x9f:
            return True
    return False


def valid_spec(d):
    if not isinstance(d, dict):
        return '형식 오류'
    extra = set(d) - TOP_KEYS
    if extra:
        return '알 수 없는 항목이 있습니다'
    if d.get('spec_version', 1) != 1:
        return '지원하지 않는 명세 버전'
    pid = d.get('product_id')
    if not isinstance(pid, str) or not PRODUCT_RE.match(pid):
        return '상품 번호가 없거나 형식이 틀립니다'
    if 'design_id' in d and not (isinstance(d['design_id'], str) and DESIGN_RE.match(d['design_id'])):
        return '디자인 번호 형식 오류'
    if 'terms_version' in d and not (isinstance(d['terms_version'], str) and len(d['terms_version']) <= 20 and not bad_chars(d['terms_version'], False)):
        return '약관 버전 형식 오류'
    if 'size' in d:
        sz = d['size']
        if not isinstance(sz, dict) or set(sz) - {'w_mm'} or ('w_mm' in sz and not (is_num(sz['w_mm']) and 1 <= sz['w_mm'] <= 100000)):
            return '크기 형식 오류'
    ed = d.get('edits', {})
    if not isinstance(ed, dict) or set(ed) - {'texts', 'images'}:
        return '편집 내용 형식 오류'
    texts = ed.get('texts', [])
    if not isinstance(texts, list) or len(texts) > MAX_EDITS:
        return '글자 편집이 너무 많습니다 (%d개 이하)' % MAX_EDITS
    for t in texts:
        if (not isinstance(t, dict) or set(t) != {'name', 'text'} or not isinstance(t['name'], str) or not isinstance(t['text'], str)
                or not 1 <= len(t['name']) <= MAX_NAME or len(t['text']) > MAX_TEXT or bad_chars(t['name'], False) or bad_chars(t['text'], True)):
            return '글자 편집 형식 오류 (이름 %d자, 글자 %d자 이하, 제어 문자는 줄바꿈만)' % (MAX_NAME, MAX_TEXT)
    imgs = ed.get('images', [])
    if not isinstance(imgs, list):
        return '편집 내용 형식 오류'
    if imgs:
        return '그림 업로드는 아직 지원하지 않습니다'
    pr = d.get('print', {})
    if not isinstance(pr, dict) or set(pr) - {'bleed_mm', 'marks'}:
        return '인쇄 옵션 형식 오류'
    if 'bleed_mm' in pr and not (is_num(pr['bleed_mm']) and 0 <= pr['bleed_mm'] <= 10):
        return '도련은 0~10mm'
    if 'marks' in pr and not isinstance(pr['marks'], bool):
        return '재단선 옵션 형식 오류'
    cat = CFG.get('catalog')
    if cat is not None:
        item = cat.get(pid)
        if not isinstance(item, dict):
            return '없는 상품입니다'
        allowed = (item.get('editable') or {}).get('texts')
        if isinstance(allowed, list) and any(t['name'] not in allowed for t in texts):
            return '편집할 수 없는 글자 레이어가 있습니다'
    return None


# ---------------------------------------------------------------- HTTP

class H(BaseHTTPRequestHandler):
    server_version = 'DSQueue/0.2'
    sys_version = ''
    protocol_version = 'HTTP/1.0'   # 응답 뒤 연결을 닫는다 (읽지 않은 본문이 다음 요청으로 섞이지 않게)
    timeout = 30                    # main()에서 DS_IO_TIMEOUT으로 덮어씀. 소켓 읽기·쓰기 시간 제한

    # 로그에 토큰(주소의 ?token=, /d/<링크>)이 남지 않게 경로만 적는다
    def log_request(self, code='-', size='-'):
        path = (self.path or '').split('?', 1)[0]
        if path.startswith('/d/'):
            path = '/d/…'
        self.log_message('"%s %s" %s', self.command, path[:200], code)

    def log_error(self, fmt, *a):
        self.log_message('HTTP 오류 %s', a[0] if a and isinstance(a[0], int) else '')

    def log_message(self, fmt, *a):
        sys.stderr.write('%s %s\n' % (self.log_date_time_string(), fmt % a))

    def send(self, code, obj=None, headers=()):
        body = b'' if code in (204, 304) else json.dumps(obj if obj is not None else {}, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self._sent = True
        if self.command != 'HEAD' and body:
            self.wfile.write(body)

    # ---- 본문 읽기 (Q3, Q4)
    def content_length(self, required=False):
        if self.headers.get('Transfer-Encoding'):
            raise HTTPErr(411, 'Transfer-Encoding은 받지 않습니다. Content-Length를 보내세요')
        vals = self.headers.get_all('Content-Length') or []
        if not vals:
            if required:
                raise HTTPErr(411, 'Content-Length가 필요합니다')
            return 0
        if len(vals) > 1 or not DIGITS_RE.match(vals[0].strip()):
            raise HTTPErr(400, 'Content-Length 형식 오류')   # 음수, 문자, 지나치게 긴 값 거부
        return int(vals[0].strip())

    def read_chunks(self, n):
        """본문 n바이트를 최대 1MB씩 내준다. 최소 속도보다 느리면 끊는다(느린 연결 방어)."""
        start, done = time.monotonic(), 0
        while done < n:
            try:
                b = self.rfile.read1(min(CHUNK, n - done))
            except (socket.timeout, OSError):
                raise ClientGone('read timeout')
            if not b:
                raise ClientGone('eof')
            done += len(b)
            if time.monotonic() - start > CFG['io_timeout'] + done / CFG['min_rate']:
                raise ClientGone('too slow')
            yield b

    def body(self, limit):
        n = self.content_length()
        if n > limit:
            raise HTTPErr(413, '요청이 너무 큽니다')
        return b''.join(self.read_chunks(n))

    def json_body(self, limit=None):
        raw = self.body(limit or CFG['max_json'])
        try:
            d = json.loads(raw or b'{}')
        except Exception:
            raise HTTPErr(400, 'JSON 형식 오류')
        if not isinstance(d, dict):
            raise HTTPErr(400, 'JSON 형식 오류')
        return d

    # ---- 인증
    def cookies(self):
        c = SimpleCookie()
        try:
            c.load(self.headers.get('Cookie', ''))
        except CookieError:
            return {}
        return {k: v.value for k, v in c.items()}

    def member(self):
        v = self.cookies().get('ds_session')
        if v:
            s = session_read(v)
            if s:
                s['via'] = 'cookie'
                return s
        if CFG['dev_auth']:
            u = (self.headers.get('X-User') or '').strip()
            if SUB_RE.match(u):
                tier = self.headers.get('X-Tier', 'premium')
                return {'sub': u, 'tier': tier if tier in TIERS else 'premium', 'tier_exp': None, 'via': 'dev'}
        return None

    def need_member(self):
        s = self.member()
        if not s:
            raise HTTPErr(401, '로그인이 필요합니다', code='login_required')
        if self.command in ('POST', 'PUT', 'DELETE', 'PATCH') and s['via'] == 'cookie' and not csrf_ok(s, self.headers.get('X-CSRF-Token', '')):
            raise HTTPErr(403, '위조 방지 토큰이 없거나 틀립니다', code='csrf')
        return s

    def worker_ok(self):
        h = self.headers.get('Authorization', '')
        return h.startswith('Bearer ') and any(hmac.compare_digest(h[7:].encode(), t.encode()) for t in CFG['worker_tokens'])

    # ---- 진입
    def do_GET(self): self.route()
    def do_HEAD(self): self.route()
    def do_POST(self): self.route()
    def do_PUT(self): self.route()
    def do_DELETE(self): self.route()

    def route(self):
        self._sent = False
        try:
            self.dispatch()
        except HTTPErr as e:
            if not self._sent:
                self.send(e.code, dict({'error': e.msg}, **e.extra))
            self.close_connection = True
        except (ClientGone, ConnectionError, socket.timeout, BrokenPipeError):
            self.close_connection = True
        except Exception as e:
            self.log_message('ERROR %s', type(e).__name__)
            if not self._sent:
                try: self.send(500, {'error': '서버 오류'})
                except OSError: pass
            self.close_connection = True

    def dispatch(self):
        m = 'GET' if self.command == 'HEAD' else self.command
        url = urllib.parse.urlsplit(self.path)
        p = [x for x in url.path.split('/') if x]
        if p[:1] == ['auth']:
            return self.auth_routes(m, p, url)
        if p[:2] == ['api', 'worker']:
            return self.worker_routes(m, p)
        if m == 'GET' and p == ['api', 'me']:
            s = self.need_member()
            return self.send(200, {'sub': s['sub'], 'tier': s['tier'], 'tier_exp': s.get('tier_exp'),
                                   'csrf': csrf_for(s) if s['via'] == 'cookie' else None})
        if m == 'POST' and p == ['api', 'jobs']:
            return self.create_job()
        if m == 'GET' and len(p) == 3 and p[:2] == ['api', 'jobs']:
            return self.job_status(p[2])
        if m == 'GET' and len(p) == 2 and p[0] == 'd':
            return self.download(p[1])
        raise HTTPErr(404, '없는 주소')

    # ---- 로그인 넘겨받기
    def auth_routes(self, m, p, url):
        if p == ['auth', 'handoff'] and m in ('GET', 'POST'):
            if m == 'GET':
                form = urllib.parse.parse_qs(url.query, max_num_fields=10)
            else:
                ct = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
                if ct != 'application/x-www-form-urlencoded':
                    raise HTTPErr(415, 'form 형식으로 보내세요')
                try:
                    form = urllib.parse.parse_qs(self.body(8192).decode('ascii'), max_num_fields=10)
                except (UnicodeDecodeError, ValueError):
                    raise HTTPErr(400, '형식 오류')
            tok = (form.get('token') or [''])[0]
            nxt = safe_next((form.get('next') or ['/'])[0])
            now = time.time()
            try:
                c = verify_member_token(tok, CFG['wizhome_keys'], now, CFG['iss'], 'ds', CFG['max_life'])
            except AuthError as e:
                raise HTTPErr(401, '로그인 토큰이 유효하지 않습니다', code=str(e))

            def use_jti(con):
                try:
                    con.execute('INSERT INTO used_jti(jti,exp) VALUES(?,?)', (c['jti'], float(c['exp'])))
                    return True
                except sqlite3.IntegrityError:
                    return False
            if not q(use_jti):
                raise HTTPErr(401, '이미 사용한 로그인 토큰입니다', code='replay')
            val, s = session_make(c, now)
            ttl = CFG['session_ttl']
            return self.send(302, {'location': nxt}, headers=[
                ('Location', nxt), ('Referrer-Policy', 'no-referrer'),
                ('Set-Cookie', 'ds_session=%s; Path=/; Max-Age=%d; HttpOnly; Secure; SameSite=Lax' % (val, ttl)),
                ('Set-Cookie', 'ds_csrf=%s; Path=/; Max-Age=%d; Secure; SameSite=Lax' % (csrf_for(s), ttl))])
        if p == ['auth', 'logout'] and m == 'POST':
            self.need_member()
            return self.send(200, {'ok': True}, headers=[
                ('Set-Cookie', 'ds_session=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax'),
                ('Set-Cookie', 'ds_csrf=; Path=/; Max-Age=0; Secure; SameSite=Lax')])
        raise HTTPErr(404, '없는 주소')

    # ---- 회원
    def create_job(self):
        s = self.need_member()
        d = self.json_body()
        err = valid_spec(d)
        if err:
            raise HTTPErr(400, err)
        spec = json.dumps({k: d[k] for k in ('spec_version', 'design_id', 'size', 'edits', 'print', 'terms_version') if k in d}, ensure_ascii=False)

        def ins(con):
            n = con.execute("SELECT COUNT(*) FROM jobs WHERE user=? AND status IN ('queued','rendering')", (s['sub'],)).fetchone()[0]
            if n >= CFG['max_active']:
                return None
            for _ in range(5):
                jid = 'DS-%s-%s' % (time.strftime('%Y%m%d'), secrets.token_hex(6).upper())
                try:
                    con.execute('INSERT INTO jobs(id,user,product_id,spec,status,created,max_dl) VALUES(?,?,?,?,?,?,?)',
                                (jid, s['sub'], d['product_id'], spec, 'queued', time.time(), CFG['max_dl']))
                    return jid
                except sqlite3.IntegrityError:
                    continue
            raise RuntimeError('job id collision')
        jid = q(ins)
        if not jid:
            raise HTTPErr(429, '처리 중인 작업이 너무 많습니다 (%d건)' % CFG['max_active'])
        return self.send(201, {'id': jid, 'status': 'queued'})

    def own_job(self, jid, s):
        if not ID_RE.match(jid):
            return None
        r = q(lambda con: con.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone())
        return r if r and r['user'] == s['sub'] else None

    def job_status(self, jid):
        s = self.need_member()
        r = self.own_job(jid, s)
        if not r:
            raise HTTPErr(404, '작업을 찾을 수 없습니다')
        st = r['status']
        if st in ('ready', 'downloaded') and r['expires'] and r['expires'] < time.time():
            st = 'expired'
        out = {'id': r['id'], 'status': st, 'downloads': r['downloads'], 'max_downloads': r['max_dl'], 'error': r['error']}
        if st in ('ready', 'downloaded'):
            out['expires'] = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['expires']))
            out['download_url'] = '/d/' + make_link(r['id'], r['expires'])
        if st == 'queued':
            out['ahead'] = q(lambda con: con.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND created<?", (r['created'],)).fetchone()[0])
        return self.send(200, out)

    def download(self, tok):
        t = parse_link(tok)
        if not t:
            raise HTTPErr(403, '유효하지 않은 링크입니다')
        s = self.member()   # 브라우저는 쿠키로 본인 확인 (헤더 불필요)
        if not s:
            raise HTTPErr(401, '로그인이 필요합니다', code='login_required')
        r = self.own_job(t[0], s)
        if not r:
            raise HTTPErr(403, '본인의 파일만 내려받을 수 있습니다')
        now = time.time()
        if r['status'] == 'expired' or now > t[1] or (r['expires'] and now > r['expires']):
            raise HTTPErr(410, '다운로드 기간이 지났습니다. 재발급을 요청하세요')
        if r['status'] not in ('ready', 'downloaded') or not r['file']:
            raise HTTPErr(404, '파일이 없습니다')
        if r['downloads'] >= r['max_dl']:
            raise HTTPErr(429, '다운로드 횟수(%d회)를 모두 사용했습니다' % r['max_dl'])
        try:
            f = open(r['file'], 'rb')
        except OSError:
            raise HTTPErr(404, '파일이 없습니다')
        with f:
            size = os.fstat(f.fileno()).st_size
            head = [('Content-Type', 'application/pdf'), ('Content-Length', str(size)),
                    ('Content-Disposition', 'attachment; filename="%s.pdf"' % r['id']), ('X-Content-SHA256', r['sha256'] or ''),
                    ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer')]
            if self.command == 'HEAD':   # 횟수 불변
                self.send_response(200)
                for k, v in head: self.send_header(k, v)
                self.end_headers(); self._sent = True
                return
            # 진행 중인 전송도 한도에 넣어(동시 요청으로 넘지 않게) 자리를 잡고, 횟수는 전송이 끝까지 간 경우에만 1 늘린다 (D08)
            jid = r['id']

            def reserve(con):
                x = con.execute('SELECT downloads,max_dl,status FROM jobs WHERE id=?', (jid,)).fetchone()
                if not x or x['status'] not in ('ready', 'downloaded') or x['downloads'] + INFLIGHT.get(jid, 0) >= x['max_dl']:
                    return False
                INFLIGHT[jid] = INFLIGHT.get(jid, 0) + 1
                return True
            if not q(reserve):
                raise HTTPErr(429, '다운로드 횟수(%d회)를 모두 사용했습니다' % r['max_dl'])
            done = False
            try:
                self.send_response(200)
                for k, v in head: self.send_header(k, v)
                self.end_headers(); self._sent = True
                start, sent = time.monotonic(), 0
                while True:
                    b = f.read(CHUNK)
                    if not b:
                        break
                    self.wfile.write(b)
                    sent += len(b)
                    if time.monotonic() - start > CFG['io_timeout'] + sent / CFG['min_rate']:
                        raise ClientGone('too slow')
                self.wfile.flush()
                done = sent == size
            finally:
                def release(con):
                    INFLIGHT[jid] -= 1
                    if not INFLIGHT[jid]:
                        del INFLIGHT[jid]
                    if done:
                        con.execute("UPDATE jobs SET downloads=downloads+1, status=CASE WHEN status='ready' THEN 'downloaded' ELSE status END WHERE id=?", (jid,))
                q(release)
                if not done:
                    self.close_connection = True

    # ---- 작업기
    def worker_routes(self, m, p):
        if not self.worker_ok():
            raise HTTPErr(401, '작업기 인증 실패')
        if m == 'POST' and p == ['api', 'worker', 'claim']:
            def claim(con):
                r = con.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
                if r:
                    con.execute("UPDATE jobs SET status='rendering', claimed=? WHERE id=?", (time.time(), r['id']))
                return r
            r = q(claim)
            if not r:
                return self.send(204)
            return self.send(200, {'id': r['id'], 'product_id': r['product_id'], **json.loads(r['spec'])})
        if len(p) != 4 or not ID_RE.match(p[2]):
            raise HTTPErr(404, '없는 주소')
        jid = p[2]
        if m == 'PUT' and p[3] == 'result':
            return self.upload_result(jid)
        if m == 'POST' and p[3] == 'meta':
            meta = self.json_body(1_000_000)
            r = q(lambda con: con.execute('SELECT status,sha256 FROM jobs WHERE id=?', (jid,)).fetchone())
            if not r or r['status'] not in ('rendering', 'ready', 'downloaded'):
                raise HTTPErr(409, '메타를 받을 수 없는 상태입니다')
            if r['sha256'] and isinstance(meta.get('sha256'), str) and meta['sha256'] != r['sha256']:
                raise HTTPErr(400, '파일 해시 불일치')
            q(lambda con: con.execute('UPDATE jobs SET meta=? WHERE id=?', (json.dumps(meta, ensure_ascii=False), jid)))
            return self.send(200, {'ok': True})
        if m == 'POST' and p[3] == 'fail':
            d = self.json_body()
            q(lambda con: con.execute("UPDATE jobs SET status=?, error=?, finished=? WHERE id=? AND status='rendering'",
                                      ('hold' if d.get('hold') is True else 'failed', str(d.get('error', ''))[:300], time.time(), jid)))
            return self.send(200, {'ok': True})
        raise HTTPErr(404, '없는 주소')

    def upload_result(self, jid):
        n = self.content_length(required=True)
        if n > CFG['max_pdf']:
            raise HTTPErr(413, '파일이 너무 큽니다 (%d바이트 이하)' % CFG['max_pdf'])
        if n < 5:
            raise HTTPErr(400, 'PDF가 아닙니다')
        r = q(lambda con: con.execute('SELECT status,meta FROM jobs WHERE id=?', (jid,)).fetchone())
        if not r or r['status'] != 'rendering':
            raise HTTPErr(409, '처리 중인 작업이 아닙니다')
        meta = None
        if self.headers.get('X-Meta'):   # 옛 방식 (헤더 크기 한도 문제로 /meta 권장)
            try:
                meta = json.loads(base64.b64decode(self.headers['X-Meta'], validate=True) or b'{}')
                if not isinstance(meta, dict): raise ValueError
            except Exception:
                raise HTTPErr(400, 'X-Meta 형식 오류')
        expected = (self.headers.get('X-Content-SHA256') or '').strip().lower()
        if expected and not SHA_RE.match(expected):
            raise HTTPErr(400, 'X-Content-SHA256 형식 오류')
        if not expected:
            src = meta if meta is not None else (json.loads(r['meta']) if r['meta'] else {})
            expected = src.get('sha256') if isinstance(src.get('sha256'), str) else ''
        os.makedirs(files_dir(), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=files_dir(), prefix=jid + '.', suffix='.part')
        final = None
        try:
            h, head = hashlib.sha256(), b''
            with os.fdopen(fd, 'wb') as f:
                for b in self.read_chunks(n):
                    if len(head) < 4:
                        head += b[:4]
                        if len(head) >= 4 and not head.startswith(b'%PDF'):
                            raise HTTPErr(400, 'PDF가 아닙니다')
                    h.update(b)
                    f.write(b)
                f.flush(); os.fsync(f.fileno())
            sha = h.hexdigest()
            if expected and expected != sha:
                raise HTTPErr(400, '파일 해시 불일치')
            final = os.path.join(files_dir(), '%s.%s.pdf' % (jid, secrets.token_hex(4)))
            os.replace(tmp, final)   # 원자적 이름 바꾸기
            tmp = None
            meta_json = json.dumps(meta, ensure_ascii=False) if meta is not None else r['meta']
            now = time.time()
            ok = q(lambda con: con.execute("UPDATE jobs SET status='ready', finished=?, expires=?, file=?, sha256=?, meta=? WHERE id=? AND status='rendering'",
                                           (now, now + CFG['ttl'], final, sha, meta_json, jid)).rowcount)
            if not ok:
                raise HTTPErr(409, '처리 중인 작업이 아닙니다')
            final = None
            return self.send(200, {'status': 'ready', 'sha256': sha})
        finally:
            if tmp:
                try: os.remove(tmp)
                except OSError: pass
            if final:
                remove_file(final)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, addr, handler, max_conn):
        self.slots = threading.BoundedSemaphore(max_conn)
        super().__init__(addr, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):   # 동시 연결 한도 초과
            try:
                request.settimeout(1)
                request.sendall(b'HTTP/1.0 503 Service Unavailable\r\nContent-Length: 0\r\nRetry-After: 5\r\n\r\n')
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


# ---------------------------------------------------------------- 시작

def _env_num(name, default, cast=float, lo=None):
    v = os.environ.get(name)
    if v is None or v == '':
        return default
    try:
        x = cast(v)
    except ValueError:
        sys.exit('%s 값이 숫자가 아닙니다' % name)
    if lo is not None and x < lo:
        sys.exit('%s 값은 %s 이상이어야 합니다' % (name, lo))
    return x


def load_config(data):
    vals = {}
    for n in SECRET_ENVS:
        v = os.environ.get(n, '')
        if len(v) < 32:
            sys.exit('%s 환경변수(32자 이상)를 설정하세요. 필요한 값: %s (서로 다른 값)' % (n, ', '.join(SECRET_ENVS)))
        vals[n] = v
        old = os.environ.get(n + '_OLD', '')
        if old:
            if len(old) < 32:
                sys.exit('%s_OLD 는 32자 이상이어야 합니다' % n)
            vals[n + '_OLD'] = old
    if len(set(vals.values())) != len(vals):
        dup = sorted(n for n in vals if list(vals.values()).count(vals[n]) > 1)
        sys.exit('비밀값이 서로 같습니다: %s — 용도마다 다른 값을 쓰세요' % ', '.join(dup))
    keys = lambda n: [vals[n]] + ([vals[n + '_OLD']] if n + '_OLD' in vals else [])
    cat = None
    cp = os.environ.get('DS_CATALOG_PUBLIC')
    if cp:
        with open(cp, encoding='utf8') as fh:
            cat = json.load(fh)
        if not isinstance(cat, dict):
            sys.exit('DS_CATALOG_PUBLIC 형식 오류')
    CFG.update(data=data, worker_tokens=keys('DS_WORKER_TOKEN'), wizhome_keys=keys('DS_WIZHOME_KEY'),
               session_keys=keys('DS_SESSION_KEY'), link_keys=keys('DS_LINK_KEY'),
               iss=os.environ.get('DS_TOKEN_ISS', 'wizhome'), max_life=_env_num('DS_TOKEN_MAX_LIFE', 600.0, float, 1),
               session_ttl=_env_num('DS_SESSION_TTL', 43200, int, 60), dev_auth=os.environ.get('DS_DEV_AUTH') == '1',
               ttl=_env_num('DS_TTL_SEC', 7 * 86400.0, float, 1), max_dl=_env_num('DS_MAX_DL', 5, int, 1),
               lease=_env_num('DS_LEASE_SEC', 600.0, float, 1), max_active=_env_num('DS_MAX_ACTIVE', 5, int, 1),
               max_pdf=_env_num('DS_MAX_PDF', 500_000_000, int, 5), max_json=_env_num('DS_MAX_JSON', 65536, int, 1024),
               io_timeout=_env_num('DS_IO_TIMEOUT', 30.0, float, 0.5), min_rate=_env_num('DS_MIN_RATE', 16384.0, float, 1),
               max_conn=_env_num('DS_MAX_CONN', 128, int, 2), sweep=_env_num('DS_SWEEP_SEC', 60.0, float, 0.1), catalog=cat)


def devtoken(argv):
    ap = argparse.ArgumentParser(prog='ds_queue.py devtoken', description='시험용 회원 토큰 발급 (DS_WIZHOME_KEY 사용)')
    ap.add_argument('--sub', required=True); ap.add_argument('--tier', default='premium', choices=TIERS)
    ap.add_argument('--ttl', type=int, default=300); ap.add_argument('--iss', default=os.environ.get('DS_TOKEN_ISS', 'wizhome'))
    a = ap.parse_args(argv)
    key = os.environ.get('DS_WIZHOME_KEY', '')
    if len(key) < 32:
        sys.exit('DS_WIZHOME_KEY 환경변수(32자 이상)를 설정하세요')
    now = int(time.time())
    print(jwt_encode({'iss': a.iss, 'aud': 'ds', 'sub': a.sub, 'tier': a.tier, 'tier_exp': now + 30 * 86400,
                      'iat': now, 'exp': now + a.ttl, 'jti': secrets.token_hex(16)}, key))


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'devtoken':
        return devtoken(sys.argv[2:])
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8800); ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--data', default='./queue_data')
    a = ap.parse_args()
    load_config(a.data)
    H.timeout = CFG['io_timeout']
    os.makedirs(files_dir(), exist_ok=True)
    for fn in os.listdir(files_dir()):   # 지난번에 끊긴 업로드 임시 파일 정리
        if fn.endswith('.part'):
            remove_file(os.path.join(files_dir(), fn))
    init_db()
    expire_sweep()
    threading.Thread(target=sweeper, daemon=True).start()
    srv = Server((a.host, a.port), H, CFG['max_conn'])
    if CFG['dev_auth']:
        print('경고: 개발용 인증 켜짐 (DS_DEV_AUTH=1) — X-User 헤더를 그대로 믿습니다. 실서비스에서 쓰지 마세요', flush=True)
    print('디스 대기열 서버 %s:%d (기간 %ds, 횟수 %d)' % (a.host, srv.server_address[1], CFG['ttl'], CFG['max_dl']), flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
