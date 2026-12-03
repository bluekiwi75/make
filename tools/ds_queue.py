#!/usr/bin/env python3
"""디스(DS) 작업 대기열 + 만료 다운로드 + 회원 그림·디자인 저장 서버 (웹서버 쪽)

역할: 회원의 인쇄 작업 접수 -> 로컬 작업기가 가져감(pull) -> 결과 PDF 임시 보관 -> 확인 화면에서 내려받기 -> 기간/횟수 지나면 삭제.
      회원 그림 업로드(다시 인코딩해 보관, A20)와 편집기 디자인 저장(rev 충돌 검사·버전, A22)도 맡습니다.
파이썬 표준 라이브러리만 씁니다. 단 그림 업로드 검증에만 Pillow가 필요합니다(없으면 업로드만 503).
앞단에 HTTPS 프록시(Caddy/nginx)를 두고 이 서버는 127.0.0.1에만 붙입니다(D22).

실행:
  export DS_WORKER_TOKEN=... DS_WIZHOME_KEY=... DS_SESSION_KEY=... DS_LINK_KEY=...   (각 32자 이상, 서로 달라야 함)
  python3 -I tools/ds_queue.py --port 8800 --data ./queue_data
  python3 -I tools/ds_queue.py devtoken --sub 1001 --tier premium     (시험용 회원 토큰 발급, DS_WIZHOME_KEY 사용)
  python3 -I tools/ds_queue.py settings                               (설정 표 출력: 환경변수, 기본값, 설명)

환경변수: 비밀값 4개는 docs/WIZHOME_TOKEN.md, 나머지는 아래 SETTINGS 표(`settings` 부명령으로 출력).
속도 제한(D43): 비로그인 요청은 IP별 DS_RATE_IP_PER_MIN(60), 로그인 회원의 일반 요청은 IP별 DS_RATE_IP_MEMBER_PER_MIN(600) + 회원별
  DS_RATE_MEMBER_PER_MIN(60), 관리자 세션의 /admin은 DS_RATE_ADMIN_IP_PER_MIN(120). 429가 나면 요청 기록 줄 끝에 통 종류(limit=ip|ipm|m|…).
약관(D40): DS_TERMS_REQUIRED=1(운영 모드, DS_DEV_AUTH 아님)이면 DS_TERMS_VERSION·DS_RIGHTS_TERMS_VERSION이 확정판(비어 있지 않고 draft로 시작하지 않음)이어야 시작.

API (회원 쓰기 요청은 쿠키 + X-CSRF-Token 헤더. /d/ 화면의 폼은 csrf 필드)
  GET|POST /auth/handoff          위즈홈 토큰(token, next) -> 세션 쿠키(ds_session, ds_csrf) + 302 이동
  POST /auth/logout               세션 쿠키 삭제
  GET  /api/me                    회원: 등급, 발급 가능 여부, 이번 달·오늘 남은 건수, csrf, image_edits, limits, poll, rights, terms, preview
  GET  /api/config                공개: 편집기가 쓰는 서버 한도(크기·도련·글자·그림·디자인), image_edits, 조회 간격, 권리 확인 필요 여부,
                                  terms{version, rights_version, required, ready}(ready=false면 편집기가 "약관 준비 중", D40)
  GET|POST /api/rights            회원: 그림 권리 확인 상태 / 확인 기록 {"terms_version"} (회원 번호·판·시각만, D20)
  POST /api/jobs                  회원(프리미엄·골드): 편집 명세 -> 201 {"id","status"} / 같은 명세 10분 안 재요청은 200 {"duplicate":true}
                                  terms_version이 빈 문자열·null이면 없는 것으로 봄(DS_TERMS_REQUIRED=1이면 400 terms_required)
  GET  /api/jobs?limit=&before=   회원: 내 작업 목록 최근 순 {"items":[…],"next"} (편집 내용·사유 문장 없음)
  GET  /api/jobs/<id>             회원: 상태, 만료일, 다운로드 확인 화면 주소(준비되면), 재발급 차수, poll_after_sec(+Retry-After)
  POST /api/jobs/<id>/reissue     회원: 재발급 요청 (D09) -> 202 reissue_queued / 409 code=new_issue|still_valid|not_issued
  GET  /d/<링크>                  회원: 다운로드 확인 화면(HTML). 횟수 불변. 로그인 안내 401 / 남의 것 403 / 만료 410(재발급 단추) / 횟수 끝 429
  POST /d/<링크>                  회원: PDF 전송(끝까지 보냈을 때만 횟수 +1)
  POST /d/<링크>/reissue          회원: 화면의 재발급 단추
                                  /d/는 일반 IP 한도 대신 회원별·IP 상한·틀린 링크 한도(DS_RATE_DOWNLOAD_*, docs/WIZHOME_TOKEN.md 8절)
  POST /api/assets                회원(권리 확인 뒤, DS_REQUIRE_RIGHTS_ACK): 그림(JPEG/PNG) 본문 그대로 -> 201 {"asset_id","w","h","format","preview_url"}
  GET  /api/assets/<id>           회원: 그림 정보
  GET  /api/assets/<id>/preview   회원: 긴 변 2000px 축소본
  GET|POST /api/designs           회원: 디자인 목록 / 새로 저장 {"name","doc"}
  GET|PUT|DELETE /api/designs/<id>        PUT {"rev","doc","name","force"} -> rev 다르면 409 {"rev","updated"}
  GET|POST /api/designs/<id>/versions     자동 저장 사본·이름 붙인 버전 목록 / 이름 붙여 남기기 {"name"}
  GET|DELETE /api/designs/<id>/versions/<v>,  POST /api/designs/<id>/versions/<v>/restore
  POST /api/previews              회원(DS_PREVIEW_TIERS): 편집 명세 -> 202 {"id","status":"queued"} / 같은 명세 진행 중·준비됨 200 {"reused":true}
                                  발급 한도와 따로: 회원·IP 분당, 동시 DS_PREVIEW_MAX_ACTIVE, 하루 DS_PREVIEW_DAY_MAX (A40, D30)
  GET  /api/previews/<id>         회원(본인): 상태, 준비되면 png_url·overlaps·blocking·warnings·fields·trim_px·expires
  GET  /api/previews/<id>/png     회원(본인): 미리보기 PNG (DS_PREVIEW_TTL_SEC 동안만)
                                  POST /api/jobs에 preview_id·ack_preview·ack_overlaps(선택). 겹침·넘침이 있는 미리보기면 ack_overlaps:true 없이는 400
  GET  /api/notifications         회원: 사이트 안 알림(내 작업함) 최근 50건 {"items":[{id,kind,job_id,issue_id,title,created,seen}],"unseen"}
  POST /api/notifications/seen    회원: {"upto": 알림 번호} 까지 읽음 표시
  POST /api/worker/claim          작업기: 대기 작업 1건 점유 (Authorization: Bearer 토큰). 재발급이면 "kind":"reissue"
                                  본문(선택) {"worker": 이름, "features": ["reissue_req"]} -> 재발급이면 요청마다 다른 "reissue_req"도 넣음
                                  한 작업이 DS_MAX_CLAIMS(10)번 점유되고도 끝나지 않으면 실패 처리
  POST /api/worker/heartbeat      작업기: {"worker": 이름, "jobs": [작업번호…]} -> {"ok":true,"lost":[…]} 점유 연장 + 마지막 응답 시각
  POST /api/worker/<id>/meta      작업기: 결과 메타(JSON). 업로드 앞뒤 어느 쪽이든 가능
  PUT  /api/worker/<id>/result    작업기: 결과 PDF 업로드 (Content-Length 필수, X-Content-SHA256 권장, 옛 X-Meta도 받음)
  POST /api/worker/<id>/fail      작업기: 실패 보고 {"error","hold"}
  POST /api/worker/<PV-…>/preview_meta, PUT /api/worker/<PV-…>/preview   작업기: 미리보기 정보·PNG (features에 "preview"를 알린 작업기에게
                                  claim이 "kind":"preview"를 발급보다 먼저 줌. 계약 docs/notes/wave5-R.md)
  GET  /api/worker/assets/<id>    작업기: 처리 중인 작업이 쓰는 회원 그림(인쇄용 사본). X-Content-SHA256 헤더
  GET  /api/templates/<상품>       회원: 편집기 템플릿 JSON (A24, wave2-E 계약). 하루 서로 다른 템플릿 DS_TEMPLATE_DAY_MAX개
  GET  /api/templates/<상품>/assets/<파일>   회원(그 템플릿을 연 회원): 레이어 그림
  GET  /api/templates/<상품>/preview         공개: 작은 미리보기 (승인 전 상품은 404, D35). 승인 전 상품의 템플릿 JSON은 "준비 중"이고 조회 수만 셈
  /admin …                        관리자 화면(A30). DS_ADMIN_KEY(32자 이상)가 있을 때만. 관리자가 아니면 404
    GET|POST /admin/login, GET /admin, GET /admin/jobs/<id>, POST /admin/jobs/<id>/reveal|requeue,
    POST /admin/outbox/<n>/retry, GET /admin/audit, POST /admin/logout  (POST는 모두 csrf 필드)
알림(A29): 발급 완료·실패·보류·재발급 실패·만료 24시간 전·운영 경보를 outbox 표에 넣는다(같은 사건은 한 번). 발송은 tools/ds_notify.py.
상태: queued -> rendering -> ready -> (downloaded) -> expired / failed / hold
      ready·downloaded·expired -> reissue_queued -> rendering -> ready (차수 +1, 기간·횟수 새로)
"""
import argparse, base64, calendar, hashlib, hmac, html, ipaddress, json, math, os, re, secrets, shutil, socket, sqlite3, sys, tempfile, threading, time, zlib
import urllib.parse
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, 'ds_web')
if HERE not in sys.path:
    sys.path.insert(0, HERE)
try:                       # 공통 설정(A03). 없거나 깨져 있으면 이 파일의 기본값으로
    import ds_config as _ds_config
except Exception:          # pragma: no cover
    _ds_config = None
try:                       # 편집 명세 규칙(A12). 렌더·작업기와 같은 범위(도련, 크기, PDF 한 페이지 한도)로 접수에서 거른다
    import ds_spec as _ds_spec
except Exception:          # pragma: no cover
    _ds_spec = None
import ds_notify           # 보낼 편지함(outbox) 표와 사건 넣기 (A29, D21). 실제 발송은 ds_notify.py가 따로 돈다

CFG = {}
DBLOCK = threading.Lock()   # DB 접근 구간에서만 잡는다 (본문 수신·파일 전송 중에는 잡지 않음)
INFLIGHT = {}               # 작업번호 -> 진행 중인 다운로드 수 (DBLOCK 안에서만 바꿈)
CHUNK = 1 << 20             # 업로드·다운로드 단위 1MB
MAX_TEXT = 200
MAX_EDITS = 50
MAX_IMAGES = 20
MAX_NAME = 100
TIERS = ('none', 'standard', 'premium', 'gold')
TIER_KO = {'none': '일반', 'standard': '스탠다드', 'premium': '프리미엄', 'gold': '골드'}
ID_RE = re.compile(r'^(?:DS-\d{8}-[0-9A-F]{12}|J\d{8}-[0-9A-F]{8})\Z', re.A)   # 새 형식 + 옛 형식
SUB_RE = re.compile(r'^[A-Za-z0-9_.-]{1,64}\Z', re.A)
PRODUCT_RE = re.compile(r'^(?!.*\.\.)[0-9A-Za-z][0-9A-Za-z_.-]{0,39}\Z', re.A)   # ds_spec.PRODUCT_ID_RE와 같게, '..'는 거부
DESIGN_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}\Z', re.A)       # 접수 명세의 design_id (참고용 값)
ASSET_RE = re.compile(r'^A[0-9A-F]{24}\Z', re.A)              # 서버가 만든 그림 번호 (ds_spec.ASSET_ID_RE 안에 듦)
ASSET_SCAN_RE = re.compile(r'(?<![0-9A-Za-z])A[0-9A-F]{24}(?![0-9A-Za-z])', re.A)
DESIGN_ID_RE = re.compile(r'^D[0-9A-F]{24}\Z', re.A)          # 서버가 만든 디자인 번호 (ds_spec.DESIGN_ID_RE 안에 듦)
JTI_RE = re.compile(r'^[\x21-\x7e]{1,128}\Z', re.A)
B64URL_RE = re.compile(r'^[A-Za-z0-9_-]*\Z', re.A)
SHA_RE = re.compile(r'^[0-9a-f]{64}\Z', re.A)
DIGITS_RE = re.compile(r'^[0-9]{1,15}\Z', re.A)
# 디자인 본문에 그림을 직접 넣는 data: 주소 (D19: 그림은 asset_id로만). "metadata:" 같은 낱말 속이나 "data: 2024" 같은 글은 걸리지 않음
DATA_URI_RE = re.compile(r'(?<![A-Za-z0-9+.-])data\s*:\s*[A-Za-z0-9.+-]*(?:/[A-Za-z0-9.+-]+)?\s*[;,]', re.I)
SECRET_ENVS = ('DS_WORKER_TOKEN', 'DS_WIZHOME_KEY', 'DS_SESSION_KEY', 'DS_LINK_KEY')
WORKER_NAME_RE = re.compile(r'^[\x21-\x7e]{1,64}\Z', re.A)     # 작업기 이름(호스트 이름 등), 출력할 수 있는 ASCII
TPL_PID_RE = PRODUCT_RE                                       # 템플릿 상품 번호(편집기 계약과 같음)
LAYERS_ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}\Z', re.A)
TPL_FILE_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}\.(?:png|jpe?g)\Z', re.A)
TERMS_RE = re.compile(r'^[0-9A-Za-z._-]{1,20}\Z', re.A)        # 약관·권리 확인 문구 판 (ds_spec.TERMS_RE와 같음)
CLAIM_FEATURES = {'reissue_req', 'preview'}                  # 작업기가 claim 본문 features로 알리는 항목(재발급 요청 번호, 미리보기 작업)
PV_ID_RE = re.compile(r'^PV-\d{8}-[0-9A-F]{12}\Z', re.A)          # 미리보기 번호(A40). 작업 번호(ID_RE)와 겹치지 않는다
OVERLAP_REASONS = ('overflow', 'overlap', 'safe_margin', 'missing_glyph', 'unsupported')   # render_job --preview의 칸 문제 사유
PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
JPEG_MAGIC = b'\xff\xd8\xff'


class HTTPErr(Exception):
    def __init__(self, status, msg, headers=(), html_action='', **extra):
        super().__init__(msg)
        self.code, self.msg, self.extra, self.headers, self.html_action = status, msg, extra, list(headers), html_action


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
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def strict_json(raw):
    """NaN/Infinity를 받지 않는 JSON 읽기."""
    def bad(c):
        raise ValueError(c)
    return json.loads(raw, parse_constant=bad)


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
    """tchk = 등급을 위즈홈에서 마지막으로 확인한 시각(토큰을 받은 시각). 발급 직전 신선도 검사에 쓴다(D16)."""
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
    return isinstance(given, str) and bool(given) and any(hmac.compare_digest(csrf_for(s, k), given) for k in CFG['session_keys'])


def make_link(job_id, exp, reissue=0):
    """다운로드 링크 = 작업번호 + 만료 시각(+ 재발급 차수)에 대한 서명. 재발급하면 옛 링크는 '지난 링크'가 된다."""
    body = '%s.%d' % (job_id, int(exp)) + ('.r%d' % reissue if reissue else '')
    return b64u_enc(body.encode()) + '.' + hmac.new(CFG['link_keys'][0].encode(), body.encode(), hashlib.sha256).hexdigest()[:32]


def parse_link(tok):
    try:
        b, sig = tok.rsplit('.', 1)
        body = b64u_dec(b).decode()
        if not any(hmac.compare_digest(sig, hmac.new(k.encode(), body.encode(), hashlib.sha256).hexdigest()[:32]) for k in CFG['link_keys']):
            return None
        parts = body.split('.')
        n = 0
        if len(parts) == 3 and re.match(r'^r[1-9][0-9]{0,3}\Z', parts[2]):
            n = int(parts[2][1:])
            parts = parts[:2]
        if len(parts) != 2:
            return None
        jid, exp = parts
        if not ID_RE.match(jid) or not DIGITS_RE.match(exp):
            return None
        return jid, int(exp), n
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


# ---------------------------------------------------------------- 등급·한도·요청 속도 (A15, D17, D23)

def period_starts(now):
    """(오늘 0시, 이번 달 1일 0시, 내일 0시, 다음 달 1일 0시) — DS_TZ_HOURS(기본 9 = 한국 시간) 기준."""
    off = CFG['tz_hours'] * 3600
    t = time.gmtime(now + off)
    day0 = calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0)) - off
    month0 = calendar.timegm((t.tm_year, t.tm_mon, 1, 0, 0, 0)) - off
    ny, nm = (t.tm_year + 1, 1) if t.tm_mon == 12 else (t.tm_year, t.tm_mon + 1)
    return day0, month0, day0 + 86400, calendar.timegm((ny, nm, 1, 0, 0, 0)) - off


def fmt_time(ts):
    off = CFG['tz_hours'] * 3600
    return time.strftime('%Y-%m-%d %H:%M', time.gmtime(ts + off)) + (' (UTC%+g)' % CFG['tz_hours'])


def tier_limits(tier):
    """(한 달, 하루) 발급 한도. 발급 불가 등급이면 None."""
    if tier not in CFG['issue_tiers']:
        return None
    return CFG['limits'][tier]


def count_usage(con, sub, now):
    """이번 달·오늘 발급 건수. 실패(failed)는 세지 않는다(A15). 재발급은 같은 행이라 새로 세지 않는다."""
    day0, month0, _, _ = period_starts(now)
    m = con.execute("SELECT COUNT(*) FROM jobs WHERE user=? AND created>=? AND status!='failed'", (sub, month0)).fetchone()[0]
    d = con.execute("SELECT COUNT(*) FROM jobs WHERE user=? AND created>=? AND status!='failed'", (sub, day0)).fetchone()[0]
    return m, d


def quota_info(sub, tier, now=None):
    now = time.time() if now is None else now
    lim = tier_limits(tier)
    if not lim:
        return None
    m, d = q(lambda con: count_usage(con, sub, now))
    return {'month_limit': lim[0], 'month_used': m, 'month_left': max(0, lim[0] - m),
            'day_limit': lim[1], 'day_used': d, 'day_left': max(0, lim[1] - d)}


def public_limits():
    """편집기가 config.js 복사본 대신 쓰는 서버 한도(비밀 아님). 접수 검사(valid_spec·render_range_error)·업로드·저장과 같은 값.
    ds_config가 없어 렌더 범위 검사를 못 하는 서버면 그 항목은 None (도련은 valid_spec의 0~10)."""
    dc = CFG.get('render_cfg') if _ds_spec is not None else None   # render_range_error와 같은 조건일 때만 그 한도가 쓰인다

    def rc(k):
        v = dc.get(k) if isinstance(dc, dict) else None
        return v if is_num(v) else None

    def lim(const, k):     # 대기열 자체 한도와 ds_spec 한도 중 작은 값이 실제 한도
        v = rc(k)
        return int(min(const, v)) if v is not None else const
    bleed = rc('bleed_max_mm')
    return {
        'spec_version': 1,
        'bleed_min_mm': 0, 'bleed_max_mm': min(10, bleed) if bleed is not None else 10,
        'size_min_pct': rc('size_min_pct'), 'size_max_pct': rc('size_max_pct'), 'size_max_long_mm': rc('size_max_long_mm'),
        'page_max_mm': rc('page_max_mm'), 'marks_slug_mm': rc('marks_slug_mm'),
        'max_texts': lim(MAX_EDITS, 'spec_max_texts'), 'max_text_len': lim(MAX_TEXT, 'spec_max_text_len'),
        'max_name_len': lim(MAX_NAME, 'spec_max_name_len'), 'max_images': lim(MAX_IMAGES, 'spec_max_images'),
        'image_types': ['image/jpeg', 'image/png'], 'image_max_bytes': CFG['img_max_bytes'],
        'image_max_pixels': CFG['img_max_pixels'], 'image_max_side': CFG['img_max_side'], 'preview_side': CFG['preview_side'],
        'asset_quota_bytes': CFG['asset_quota'], 'design_max_bytes': CFG['design_max_bytes'], 'design_max': CFG['design_max'],
        'design_max_assets': CFG['design_max_assets'],
    }


def poll_info():
    return {'rendering_sec': CFG['poll_rendering'], 'queued_sec': CFG['poll_queued'],
            'per_ahead_sec': CFG['poll_per_ahead'], 'max_sec': CFG['poll_max']}


def public_config():
    """GET /api/config (로그인 없이). 비밀값·회원 정보 없음."""
    return {'image_edits': bool(CFG['image_edits']), 'limits': public_limits(), 'poll': poll_info(),
            'rights': {'required': bool(CFG['require_rights_ack']), 'terms_version': CFG['rights_terms_version'] or None},
            'terms_required': bool(CFG['terms_required']), 'preview': preview_info(), 'terms': terms_info()}


def terms_final(v):
    """D40: 확정된 약관·권리 확인 판인가(비어 있지 않고 draft로 시작하지 않음)"""
    return isinstance(v, str) and bool(v.strip()) and not v.strip().lower().startswith('draft')


def terms_info():
    """편집기가 "약관 준비 중"을 보일지 정하는 값(D40). ready가 false면 발급 단추 대신 안내(편집기 몫)"""
    tv, rv = CFG.get('terms_version') or None, CFG.get('rights_terms_version') or None
    return {'version': tv, 'rights_version': rv, 'required': bool(CFG.get('terms_required')), 'ready': terms_final(tv) and terms_final(rv)}


def preview_info():
    """미리보기(A40) 공개 설정: 쓸 수 있는 등급, 하루 한도, PNG 보관 초, 발급에 미리보기가 꼭 필요한지"""
    return {'enabled': _ds_spec is not None and CFG.get('render_cfg') is not None, 'tiers': list(CFG['preview_tiers']),
            'day_max': CFG['preview_day_max'], 'day_max_free': CFG['preview_day_max_free'] or CFG['preview_day_max'],
            'ttl_sec': CFG['preview_ttl'], 'max_active': CFG['preview_max_active'],
            'required': bool(CFG['preview_required'])}


def preview_day_limit(tier):
    """D32: 회원의 하루 미리보기 한도(0=없음). 발급 등급이 아니면 DS_PREVIEW_DAY_MAX_FREE(0이면 DS_PREVIEW_DAY_MAX와 같음)"""
    if tier not in CFG['issue_tiers'] and CFG.get('preview_day_max_free'):
        return CFG['preview_day_max_free']
    return CFG['preview_day_max']


def preview_day_used(con, sub, now):
    return con.execute('SELECT COUNT(*) FROM previews WHERE user=? AND created>=?', (sub, period_starts(now)[0])).fetchone()[0]


def poll_after(status, ahead=0):
    """작업 상태 조회 권장 간격(초). 끝난 상태(완료·실패·보류·만료)는 None = 더 조회할 필요 없음."""
    if status == 'rendering':
        return CFG['poll_rendering']
    if status in ('queued', 'reissue_queued'):
        return int(min(CFG['poll_max'], CFG['poll_queued'] + max(0, ahead) * CFG['poll_per_ahead']))
    return None


def rights_state(con, sub):
    """-> (확인했는가, 가장 최근에 확인한 판, 그 시각). DS_RIGHTS_TERMS_VERSION이 있으면 그 판의 확인만 인정."""
    want = CFG['rights_terms_version']
    if want:
        r = con.execute('SELECT terms_version,ts FROM rights_ack WHERE sub=? AND terms_version=?', (sub, want)).fetchone()
    else:
        r = con.execute('SELECT terms_version,ts FROM rights_ack WHERE sub=? ORDER BY ts DESC LIMIT 1', (sub,)).fetchone()
    return (True, r['terms_version'], r['ts']) if r else (False, None, None)


class RateLimiter:
    """토큰 통 방식. 분당 N회 = 통 크기 N, 초당 N/60개 채움. 프로세스 메모리에만 둔다(서버 1개 전제)."""

    def __init__(self):
        self.d = {}
        self.lock = threading.Lock()

    def hit(self, key, per_min, now=None):
        """허용이면 0, 아니면 기다릴 초(정수, 1 이상)."""
        if per_min <= 0:
            return 0
        now = time.monotonic() if now is None else now
        rate = per_min / 60.0
        with self.lock:
            tok, last = self.d.get(key, (float(per_min), now))
            tok = min(float(per_min), tok + (now - last) * rate)
            if tok >= 1.0:
                self.d[key] = (tok - 1.0, now)
                return 0
            self.d[key] = (tok, now)
            return max(1, int(math.ceil((1.0 - tok) / rate)))

    def peek(self, key, per_min, now=None):
        """hit과 같은 판단이지만 토큰을 쓰지 않는다(실패만 세는 통이 비었는지 미리 볼 때). 허용이면 0, 아니면 기다릴 초."""
        if per_min <= 0:
            return 0
        now = time.monotonic() if now is None else now
        rate = per_min / 60.0
        with self.lock:
            if key not in self.d:
                return 0
            tok, last = self.d[key]
            tok = min(float(per_min), tok + (now - last) * rate)
            return 0 if tok >= 1.0 else max(1, int(math.ceil((1.0 - tok) / rate)))

    def prune(self, now=None):
        """60초 넘게 쓰지 않은 통은 이미 가득 찼으므로 지운다(메모리 정리)."""
        now = time.monotonic() if now is None else now
        with self.lock:
            for k in [k for k, (_, last) in self.d.items() if now - last > 60]:
                del self.d[k]
            return len(self.d)


RATE = RateLimiter()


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


JOB_NEW_COLS = [('spec_hash', 'TEXT'), ('tier', 'TEXT'), ('issued', 'REAL'), ('reissue', 'INTEGER DEFAULT 0'),
                ('reissue_pending', 'INTEGER DEFAULT 0'), ('compacted', 'INTEGER DEFAULT 0'),
                # 작업기 쪽 변경(wave2-W): 점유 횟수(상한 넘으면 실패), 재발급 요청 일련번호, 관리자 재처리 횟수, 점유한 작업기 이름
                ('claims', 'INTEGER DEFAULT 0'), ('reissue_req', 'INTEGER DEFAULT 0'), ('requeues', 'INTEGER DEFAULT 0'), ('worker', 'TEXT'),
                # A40(D30): ds_spec.spec_hash(결과에 영향을 주는 항목만), 발급 전에 본 미리보기 번호, 회원 체크 두 개(인쇄될 모습·겹침 확인)
                ('spec_sha256', 'TEXT'), ('preview_id', 'TEXT'), ('ack_preview', 'INTEGER'), ('ack_overlaps', 'INTEGER'),
                # A47(D37 4번): 발급으로 이어진 미리보기의 PNG 해시·경고 요약(종류와 칸 이름)·렌더 판(JSON). 발급 기록과 같이 5년(DS_RECORD_KEEP_DAYS)
                ('preview_record', 'TEXT')]


def init_db():
    os.makedirs(CFG['data'], exist_ok=True)
    con = connect()
    con.execute('PRAGMA journal_mode=WAL')
    con.execute("""CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, user TEXT, product_id TEXT, spec TEXT, status TEXT, created REAL, claimed REAL,
        finished REAL, expires REAL, downloads INTEGER DEFAULT 0, max_dl INTEGER, file TEXT, sha256 TEXT, meta TEXT, error TEXT)""")
    have = {r[1] for r in con.execute('PRAGMA table_info(jobs)')}
    for name, typ in JOB_NEW_COLS:       # 옛 DB에 열 추가 (A15·A16)
        if name not in have:
            con.execute('ALTER TABLE jobs ADD COLUMN %s %s' % (name, typ))
    con.execute('CREATE TABLE IF NOT EXISTS used_jti(jti TEXT PRIMARY KEY, exp REAL)')
    con.execute('CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created)')
    con.execute('CREATE INDEX IF NOT EXISTS jobs_user ON jobs(user, status)')
    con.execute('CREATE INDEX IF NOT EXISTS jobs_user_created ON jobs(user, created)')
    con.execute('CREATE INDEX IF NOT EXISTS jobs_created ON jobs(created)')
    con.execute("""CREATE TABLE IF NOT EXISTS assets(
        id TEXT PRIMARY KEY, user TEXT, format TEXT, w INTEGER, h INTEGER, mode TEXT, bytes INTEGER, preview_bytes INTEGER,
        sha256 TEXT, print_path TEXT, preview_path TEXT, preview_type TEXT, created REAL, delete_after REAL)""")
    con.execute('CREATE INDEX IF NOT EXISTS assets_user ON assets(user)')
    con.execute('CREATE TABLE IF NOT EXISTS job_assets(job_id TEXT, asset_id TEXT, created REAL, PRIMARY KEY(job_id, asset_id))')
    con.execute('CREATE INDEX IF NOT EXISTS job_assets_asset ON job_assets(asset_id)')
    con.execute("""CREATE TABLE IF NOT EXISTS designs(
        id TEXT PRIMARY KEY, user TEXT, name TEXT, rev INTEGER, created REAL, updated REAL, body BLOB, size INTEGER,
        product_id TEXT, mode TEXT)""")
    con.execute('CREATE INDEX IF NOT EXISTS designs_user ON designs(user, updated)')
    con.execute("""CREATE TABLE IF NOT EXISTS design_versions(
        v INTEGER PRIMARY KEY AUTOINCREMENT, design_id TEXT, kind TEXT, name TEXT, rev INTEGER, created REAL, body BLOB, size INTEGER)""")
    con.execute('CREATE INDEX IF NOT EXISTS design_versions_d ON design_versions(design_id, kind, v)')
    con.execute('CREATE TABLE IF NOT EXISTS asset_refs(design_id TEXT, asset_id TEXT, PRIMARY KEY(design_id, asset_id))')
    con.execute('CREATE INDEX IF NOT EXISTS asset_refs_asset ON asset_refs(asset_id)')
    # 작업기별 마지막 응답 시각 (heartbeat·claim), 운영 경보 상태(같은 사건을 두 번 알리지 않게), 관리자 감사 기록
    con.execute('CREATE TABLE IF NOT EXISTS workers(name TEXT PRIMARY KEY, first_seen REAL, last_seen REAL, jobs INTEGER DEFAULT 0)')
    con.execute('CREATE TABLE IF NOT EXISTS ops_state(key TEXT PRIMARY KEY, active INTEGER, since REAL)')
    con.execute('CREATE TABLE IF NOT EXISTS template_views(sub TEXT, day REAL, pid TEXT, PRIMARY KEY(sub, day, pid))')
    # "준비 중" 상품 조회 수(A45, D35 5번): 상품·날짜별 건수와 서로 다른 회원 수(대략)만. 회원 번호 열은 두지 않는다
    con.execute('CREATE TABLE IF NOT EXISTS pending_views(pid TEXT, day REAL, views INTEGER DEFAULT 0, members INTEGER DEFAULT 0, PRIMARY KEY(pid, day))')
    con.execute('CREATE TABLE IF NOT EXISTS admin_audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, who TEXT, action TEXT, target TEXT, ip TEXT)')
    # 그림 권리 확인(D20): 회원 번호, 확인한 문구 판, 처음 확인한 시각만. 그림 내용·파일 이름은 남기지 않는다
    con.execute('CREATE TABLE IF NOT EXISTS rights_ack(sub TEXT, terms_version TEXT, ts REAL, PRIMARY KEY(sub, terms_version))')
    # 인쇄 결과 미리보기(A40, D30): 발급 한도와 따로. PNG는 짧게(DS_PREVIEW_TTL_SEC), 기록은 DS_PREVIEW_KEEP_SEC 뒤 삭제
    con.execute("""CREATE TABLE IF NOT EXISTS previews(
        id TEXT PRIMARY KEY, user TEXT, product_id TEXT, spec TEXT, spec_sha256 TEXT, status TEXT, created REAL, claimed REAL,
        claims INTEGER DEFAULT 0, worker TEXT, finished REAL, expires REAL, file TEXT, png_sha256 TEXT, meta TEXT, error TEXT)""")
    con.execute('CREATE INDEX IF NOT EXISTS previews_status ON previews(status, created)')
    con.execute('CREATE INDEX IF NOT EXISTS previews_user ON previews(user, created)')
    ds_notify.init_schema(con)
    con.commit(); con.close()


def files_dir():
    return os.path.join(CFG['data'], 'files')


def assets_root():
    return os.path.join(CFG['data'], 'assets')


def previews_dir():
    return os.path.join(CFG['data'], 'previews')


def member_dir(sub):
    """회원별 그림 폴더. 회원 번호를 경로에 그대로 쓰지 않는다(SUB_RE는 '..'도 허용하므로) — 해시 이름."""
    return os.path.join(assets_root(), hashlib.sha256(('ds-member:' + sub).encode()).hexdigest()[:32])


def remove_under(root, fp):
    """root 폴더 안의 일반 파일만 지운다 (DB 값이 망가져도 밖을 지우지 않게)."""
    if not fp:
        return
    base = os.path.realpath(root) + os.sep
    rp = os.path.realpath(fp)
    if rp.startswith(base) and os.path.isfile(rp):
        try: os.remove(rp)
        except OSError: pass


def remove_file(fp):
    """files 폴더 안의 파일만 지운다."""
    remove_under(files_dir(), fp)


def compact_spec(spec_json):
    """편집 내용(글자·그림 번호)을 지운 축약본 (D10: 편집 내용 90일, 발급 기록은 유지)."""
    try:
        s = json.loads(spec_json) if spec_json else {}
    except Exception:
        s = {}
    ed = s.get('edits') if isinstance(s.get('edits'), dict) else {}
    out = {k: s[k] for k in ('spec_version', 'design_id', 'size', 'print', 'terms_version') if k in s}
    out['edits_removed'] = {'texts': len(ed.get('texts') or []), 'images': len(ed.get('images') or [])}
    return json.dumps(out, ensure_ascii=False)


# ---------------------------------------------------------------- 알림 사건 (A29, D21). 편지함에 넣기만 하고 보내는 것은 ds_notify.py

def notify(con, key, kind, audience, sub=None, jid=None, payload=None, now=None):
    """같은 DB 거래 안에서 편지함에 한 줄. event_key가 같으면 두 번 넣지 않는다. DS_NOTIFY=0이면 넣지 않음."""
    if not CFG.get('notify', 1):
        return False
    return ds_notify.enqueue(con, key, kind, audience, sub, jid, payload, now)


def job_issue_id(jid, reissue):
    return jid + ('-R%d' % reissue if reissue else '')


def job_fail(con, jid, hold, error, now, only_rendering=True):
    """작업 실패·보류 처리(작업기 보고, 점유 횟수 초과 공통). 재발급 중 실패는 발급 자체를 실패로 바꾸지 않고
    만료 상태로 되돌린다(한도 계산이 바뀌지 않게). 바뀌었으면 True. 회원·운영자 알림을 편지함에 넣는다."""
    r = con.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()
    if not r or (only_rendering and r['status'] != 'rendering'):
        return False
    reissuing = bool(r['reissue_pending'])
    st = 'expired' if reissuing else ('hold' if hold else 'failed')
    con.execute("UPDATE jobs SET status=?, error=?, finished=CASE WHEN ?=1 THEN finished ELSE ? END, reissue_pending=0, claimed=NULL "
                'WHERE id=?', (st, str(error or '')[:300], 1 if reissuing else 0, now, jid))
    pl = {'issue_id': job_issue_id(jid, r['reissue'] or 0), 'product_id': r['product_id']}
    if reissuing:
        n = (r['reissue'] or 0) + 1
        notify(con, 'reissue_failed:%s:r%d:%d' % (jid, n, r['reissue_req'] or 0), 'reissue_failed', 'member', r['user'], jid,
               dict(pl, issue_id=job_issue_id(jid, n)), now)
    else:
        q_ = r['requeues'] or 0
        notify(con, '%s:%s:q%d' % (st, jid, q_), st, 'member', r['user'], jid, pl, now)
        notify(con, 'ops_failed:%s:q%d' % (jid, q_), 'ops_failed', 'ops', None, jid, dict(pl, status=st), now)
    return True


def ops_episode(con, key, active, now, make, clear=None):
    """운영 경보: 조건이 켜지는 순간 한 번만 편지함에 넣고, 꺼질 때까지 다시 넣지 않는다.
    clear가 있으면 그 조건일 때만 끈다(경계에서 켜졌다 꺼졌다 반복하며 메일이 쏟아지지 않게)."""
    st = con.execute('SELECT active,since FROM ops_state WHERE key=?', (key,)).fetchone()
    on = bool(st and st['active'])
    if active and not on:
        con.execute('INSERT OR REPLACE INTO ops_state(key,active,since) VALUES(?,1,?)', (key, now))
        kind, payload = make()
        notify(con, 'ops:%s:%d' % (key, int(now * 1000)), kind, 'ops', None, None, dict(payload, since=now), now)
    elif on and not active and (clear is None or clear):
        con.execute('UPDATE ops_state SET active=0 WHERE key=?', (key,))


def disk_state():
    """(전체, 여유) 바이트. 읽지 못하면 None."""
    try:
        du = shutil.disk_usage(CFG['data'])
        return du.total, du.free
    except OSError:
        return None


def notify_sweep(con, now):
    """만료 24시간 전 안내(한 번도 받지 않은 것만), 운영 경보(작업기 무응답, 대기 적체, 디스크 여유)."""
    win = CFG['expiry_notice_sec']
    if win > 0:
        for r in con.execute("SELECT id,user,product_id,expires,reissue FROM jobs WHERE status='ready' AND downloads=0 "
                             'AND expires>? AND expires<=? AND expires-finished>? LIMIT 500', (now, now + win, win)).fetchall():
            n = r['reissue'] or 0
            notify(con, 'expiring:%s:r%d' % (r['id'], n), 'expiring', 'member', r['user'], r['id'],
                   {'issue_id': job_issue_id(r['id'], n), 'product_id': r['product_id'], 'expires': r['expires'],
                    'link': '/d/' + make_link(r['id'], r['expires'], n)}, now)
    down = CFG['worker_down_sec']
    for w in con.execute('SELECT name,last_seen FROM workers').fetchall():
        ops_episode(con, 'worker_down:' + w['name'], w['last_seen'] < now - down, now,
                    lambda w=w: ('ops_worker_down', {'worker': w['name'], 'last_seen': w['last_seen'], 'down_min': int(down // 60)}))
    lim = CFG['backlog_alert']
    if lim > 0:
        n = con.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','reissue_queued')").fetchone()[0]
        ops_episode(con, 'backlog', n > lim, now, lambda: ('ops_backlog', {'count': n, 'limit': lim}), clear=n <= lim // 2)
    ds = disk_state()
    if ds and ds[0] > 0 and CFG['disk_free_alert'] > 0:
        frac = ds[1] / ds[0]
        a = CFG['disk_free_alert']
        ops_episode(con, 'disk_low', frac < a, now,
                    lambda: ('ops_disk_low', {'free_pct': '%.1f' % (frac * 100), 'limit_pct': '%g' % (a * 100)}), clear=frac >= a + 0.02)


def expire_sweep(now=None):
    """배경 스레드가 DS_SWEEP_SEC마다 실행.
    만료 파일 삭제, 점유 시간 지난 작업 되돌리기, 오래된 jti 정리, DB 정리(Q5·D10), 쓰지 않는 그림 삭제(D20), 속도 제한 표 정리."""
    now = time.time() if now is None else now

    def run(con):
        rows = con.execute("SELECT id,file FROM jobs WHERE status IN ('ready','downloaded') AND expires<?", (now,)).fetchall()
        for r in rows:
            con.execute("UPDATE jobs SET status='expired', file=NULL WHERE id=?", (r['id'],))
        files = [r['file'] for r in rows]
        con.execute("UPDATE jobs SET status=CASE WHEN reissue_pending=1 THEN 'reissue_queued' ELSE 'queued' END, claimed=NULL, worker=NULL "
                    "WHERE status='rendering' AND claimed<?", (now - CFG['lease'],))
        con.execute('DELETE FROM used_jti WHERE exp<?', (now - 3600,))
        # 편집 내용 축약 (기본 90일). 한 번에 500건씩
        cut = now - CFG['spec_keep_days'] * 86400
        for r in con.execute("SELECT id,spec FROM jobs WHERE compacted=0 AND created<? AND status NOT IN ('queued','rendering','reissue_queued') LIMIT 500",
                             (cut,)).fetchall():
            con.execute('UPDATE jobs SET spec=?, compacted=1 WHERE id=?', (compact_spec(r['spec']), r['id']))
        con.execute('DELETE FROM job_assets WHERE created<?', (cut,))
        # 실패한 작업 행, 보관 기간(기본 5년)이 지난 발급 기록
        for sql, days in (("SELECT id,file FROM jobs WHERE status='failed' AND created<? LIMIT 500", CFG['failed_keep_days']),
                          ("SELECT id,file FROM jobs WHERE created<? AND status NOT IN ('queued','rendering','reissue_queued') LIMIT 500", CFG['record_keep_days'])):
            for r in con.execute(sql, (now - days * 86400,)).fetchall():
                con.execute('DELETE FROM jobs WHERE id=?', (r['id'],))
                con.execute('DELETE FROM job_assets WHERE job_id=?', (r['id'],))
                files.append(r['file'])
        # 그림: 어느 디자인·최근 작업에도 쓰이지 않게 된 것은 삭제 예약, 예약 시각이 지난 것은 삭제
        con.execute('UPDATE assets SET delete_after=? WHERE delete_after IS NULL '
                    'AND NOT EXISTS(SELECT 1 FROM asset_refs r WHERE r.asset_id=assets.id) '
                    'AND NOT EXISTS(SELECT 1 FROM job_assets j WHERE j.asset_id=assets.id)', (now,))
        gone = con.execute('SELECT id,print_path,preview_path FROM assets WHERE delete_after IS NOT NULL AND delete_after<? '
                           'AND NOT EXISTS(SELECT 1 FROM asset_refs r WHERE r.asset_id=assets.id) '
                           'AND NOT EXISTS(SELECT 1 FROM job_assets j WHERE j.asset_id=assets.id) LIMIT 500', (now,)).fetchall()
        for a in gone:
            con.execute('DELETE FROM assets WHERE id=?', (a['id'],))
        # 알림 사건·운영 경보 (A29), 편지함·감사 기록 정리
        notify_sweep(con, now)
        con.execute("DELETE FROM outbox WHERE status IN ('sent','dead') AND created<?", (now - CFG['outbox_keep_days'] * 86400,))
        con.execute('DELETE FROM admin_audit WHERE ts<?', (now - CFG['record_keep_days'] * 86400,))
        con.execute('DELETE FROM rights_ack WHERE ts<?', (now - CFG['record_keep_days'] * 86400,))
        con.execute('DELETE FROM template_views WHERE day<?', (now - 3 * 86400,))
        con.execute('DELETE FROM pending_views WHERE day<?', (now - CFG.get('pending_views_keep_days', 90) * 86400,))
        return files, [p for a in gone for p in (a['print_path'], a['preview_path'])], preview_sweep(con, now)
    files, asset_files, pv_files = q(run)
    for fp in files:   # 파일 삭제는 잠금 밖에서
        remove_file(fp)
    for fp in asset_files:
        remove_under(assets_root(), fp)
    for fp in pv_files:
        remove_under(previews_dir(), fp)
    RATE.prune()


def preview_sweep(con, now):
    """미리보기(A40): 보관 시간이 지난 PNG 삭제(상태 expired, 기록은 남김), 점유가 풀린 것은 다시 대기,
    오래 기다린 것은 실패(회원이 화면에서 기다리므로 DS_PREVIEW_QUEUE_SEC까지만), 기록 보관 시간이 지난 행 삭제.
    하루 건수(DS_PREVIEW_DAY_MAX)를 세야 하므로 오늘 만든 행은 지우지 않는다. -> 지울 파일 목록"""
    files = []
    for r in con.execute("SELECT id,file FROM previews WHERE status='ready' AND expires<?", (now,)).fetchall():
        con.execute("UPDATE previews SET status='expired', file=NULL WHERE id=?", (r['id'],))
        files.append(r['file'])
    old = now - CFG['preview_queue_sec']
    con.execute("UPDATE previews SET status='queued', claimed=NULL, worker=NULL WHERE status='rendering' AND claimed<? AND created>=?",
                (now - CFG['lease'], old))
    con.execute("UPDATE previews SET status='failed', claimed=NULL, finished=?, error=? WHERE (status='queued' AND created<?) "
                "OR (status='rendering' AND claimed<?)", (now, PREVIEW_TIMEOUT_MSG, old, now - CFG['lease']))
    day0 = period_starts(now)[0]
    for r in con.execute('SELECT id,file FROM previews WHERE created<? AND created<? LIMIT 1000', (now - CFG['preview_keep_sec'], day0)).fetchall():
        con.execute('DELETE FROM previews WHERE id=?', (r['id'],))
        files.append(r['file'])
    return [f for f in files if f]


# "준비 중" 조회의 서로 다른 회원 수를 세는 데만 쓰는 메모리 표(하루치). 회원 번호 대신 프로세스마다 새로 만든 키의 HMAC 앞부분.
# DB·로그에는 남지 않고, 서버를 다시 띄우면 그날 수가 조금 늘 수 있다(대략값).
PENDING_SEEN = {'day': None, 'keys': set(), 'salt': secrets.token_bytes(32)}
PENDING_SEEN_MAX = 200000


def pending_view(pid, sub, now=None):
    now = time.time() if now is None else now
    day0 = period_starts(now)[0]
    tag = hmac.new(PENDING_SEEN['salt'], ('%s\n%s' % (pid, sub)).encode(), hashlib.sha256).digest()[:12]
    with DBLOCK:      # 메모리 표도 같은 잠금 안에서(짧음)
        if PENDING_SEEN['day'] != day0:
            PENDING_SEEN['day'], PENDING_SEEN['keys'] = day0, set()
        new = tag not in PENDING_SEEN['keys'] and len(PENDING_SEEN['keys']) < PENDING_SEEN_MAX
        if new:
            PENDING_SEEN['keys'].add(tag)
    q(lambda con: con.execute('INSERT INTO pending_views(pid,day,views,members) VALUES(?,?,1,?) ON CONFLICT(pid,day) '
                              'DO UPDATE SET views=views+1, members=members+?', (pid, day0, int(new), int(new))))


PREVIEW_TIMEOUT_MSG = '미리보기를 만드는 데 시간이 너무 걸려 멈췄습니다. 잠시 뒤 다시 요청해 주세요'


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
    if d.get('spec_version', 1) != 1 or isinstance(d.get('spec_version'), bool):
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
    if not isinstance(imgs, list) or len(imgs) > MAX_IMAGES:
        return '그림 편집 형식 오류 (%d개 이하)' % MAX_IMAGES
    names = set()
    for im in imgs:   # 경로는 받지 않는다. 그림은 서버가 만든 번호(asset_id)로만 (PLAN 1절 2번)
        if (not isinstance(im, dict) or set(im) != {'name', 'asset_id'} or not isinstance(im['name'], str)
                or not 1 <= len(im['name']) <= MAX_NAME or bad_chars(im['name'], False)
                or not isinstance(im['asset_id'], str) or not ASSET_RE.match(im['asset_id']) or im['name'] in names):
            return '그림 편집 형식 오류 (name, asset_id만. 그림 번호는 업로드 때 받은 값)'
        names.add(im['name'])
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
        if item.get('template') == 'pending' and (texts or imgs):
            return '편집을 준비 중인 상품입니다(편집 칸 없음)'     # D31: 승인 전 템플릿은 편집 칸이 닫혀 있다
        editable = item.get('editable') or {}
        allowed = editable.get('texts')
        if isinstance(allowed, list) and any(t['name'] not in allowed for t in texts):
            return '편집할 수 없는 글자 레이어가 있습니다'
        allowed_i = editable.get('images') if isinstance(editable.get('images'), list) else []
        if any(im['name'] not in allowed_i for im in imgs):
            return '편집할 수 없는 그림 칸이 있습니다'
    return None


def render_range_error(d):
    """valid_spec을 통과한 명세를 렌더·작업기가 쓰는 규칙(ds_spec.validate + check_page_limit)으로 다시 본다. -> 오류 문장 또는 None"""
    return range_check(d)[1]


def range_check(d):
    """valid_spec을 통과한 명세를 렌더·작업기가 쓰는 규칙(ds_spec.validate + check_page_limit)으로 다시 본다.
    대기열에서 받고 작업기·렌더에서 실패하는 일이 없도록 도련(0~bleed_max_mm), 크기(원본의 10%~2000%, 긴 변),
    PDF 한 페이지 한도(page_max_mm, 도련·재단선 여백 포함), 디자인 번호·약관 판 형식을 같은 값으로 확인한다.
    공개 카탈로그가 없으면 이름 목록은 이 명세의 이름으로 두고(검사 생략) 나머지 규칙만 본다.
    -> (정규화된 명세 또는 None, 오류 문장 또는 None). ds_spec·ds_config가 없는 서버면 (None, None)"""
    dc = CFG.get('render_cfg')
    if _ds_spec is None or dc is None:
        return None, None
    pid = d['product_id']
    cat = CFG.get('catalog')
    if cat is None:
        ed = d.get('edits') or {}
        cat = {pid: {'editable': {'texts': [t['name'] for t in ed.get('texts', [])],
                                  'images': [i['name'] for i in ed.get('images', [])]}}}
    try:
        norm = _ds_spec.validate(d, cat, dc)
        _ds_spec.check_page_limit(norm, cat, dc)      # 카탈로그에 trim_mm이 있을 때 (없으면 None)
        if norm.get('size'):
            # 원본 크기를 몰라도 가로 + 도련·여백이 한 페이지 한도를 넘으면 렌더가 반드시 실패한다
            pr = norm.get('print') or {}
            extra = 2 * float(pr.get('bleed_mm', 0)) + (2 * dc['marks_slug_mm'] if pr.get('marks') else 0)
            if norm['size']['w_mm'] + extra > dc['page_max_mm'] + 1e-6:
                raise _ds_spec.SpecError('PDF 한 페이지로 만들 수 있는 크기(%.0fmm)를 넘습니다' % dc['page_max_mm'])
    except _ds_spec.SpecError as e:
        return None, str(e)[:200]
    except Exception:
        return None, '명세 형식 오류'
    return norm, None


def spec_sha256(norm):
    """작업기와 같은 함수(ds_spec.spec_hash: 결과에 영향을 주는 항목만, 키 정렬 JSON의 SHA-256). 미리보기와 발급이 같은 편집인지 비교(D30)"""
    if norm is None or _ds_spec is None:
        return None
    return _ds_spec.spec_hash(norm)


# ---------------------------------------------------------------- 미리보기 정보 (A40, docs/notes/wave5-R.md 계약)

def _clean_str(v, n):
    """작업기가 보낸 문장을 회원 화면에 보낼 수 있게: 문자열만, 제어 문자 없앰, 길이 제한"""
    if v is None:
        return None
    return ''.join(ch for ch in str(v) if ord(ch) >= 32 and not 0x7f <= ord(ch) <= 0x9f)[:n]


def _clean_box(v):
    if isinstance(v, list) and len(v) == 4 and all(is_num(x) and abs(x) < 1e7 for x in v):
        return [round(float(x), 2) for x in v]
    return None


def _clean_pair(v):
    if isinstance(v, list) and len(v) == 2 and all(is_num(x) and 0 <= x < 1e6 for x in v):
        return [round(float(x), 3) for x in v]
    return None


def clean_preview_meta(d, want_spec):
    """작업기의 미리보기 정보 -> 저장할 dict(알려진 항목만, 형식 정리). 해시가 틀리면 HTTPErr 400.
    회원에게 그대로 보내므로 로컬 경로가 들어갈 수 있는 자유 항목은 받지 않는다(작업기도 public_error로 지움)."""
    sha = d.get('sha256')
    if not isinstance(sha, str) or not SHA_RE.match(sha):
        raise HTTPErr(400, 'sha256 형식 오류')
    if d.get('spec_sha256') != want_spec:
        raise HTTPErr(400, '명세 해시가 대기열과 다릅니다', code='spec_mismatch')
    out = {'sha256': sha, 'spec_sha256': want_spec}
    for k in ('png_w', 'png_h'):
        v = d.get(k)
        out[k] = int(v) if is_num(v) and 0 < v <= 100000 else None
    for k in ('dpi', 'seconds'):
        v = d.get(k)
        out[k] = round(float(v), 3) if is_num(v) and 0 <= v < 1e6 else None
    out['page_mm'], out['out_trim_mm'] = _clean_pair(d.get('page_mm')), _clean_pair(d.get('out_trim_mm'))
    out['trim_px'] = _clean_box(d.get('trim_px'))
    fields = {}
    if isinstance(d.get('fields'), dict):
        for name, f in list(d['fields'].items())[:200]:
            if isinstance(name, str) and isinstance(f, dict):
                fields[_clean_str(name, MAX_NAME)] = {'box_px': _clean_box(f.get('box_px')), 'box_mm': _clean_box(f.get('box_mm'))}
    out['fields'] = fields
    ovs = []
    for o in (d.get('overlaps') if isinstance(d.get('overlaps'), list) else [])[:50]:
        if not isinstance(o, dict):
            continue
        reason = o.get('reason') if o.get('reason') in OVERLAP_REASONS else 'other'
        x = {'name': _clean_str(o.get('name'), MAX_NAME), 'reason': reason, 'detail': _clean_str(o.get('detail') or '', 300),
             'box_px': _clean_box(o.get('box_px')), 'box_mm': _clean_box(o.get('box_mm'))}
        if o.get('other') is not None:
            x.update(other=_clean_str(o['other'], MAX_NAME), other_box_px=_clean_box(o.get('other_box_px')),
                     other_box_mm=_clean_box(o.get('other_box_mm')))
        if is_num(o.get('pct')):
            x['pct'] = round(float(o['pct']), 1)
        ovs.append(x)
    out['overlaps'] = ovs
    for k in ('blocking', 'warnings'):
        v = d.get(k)
        out[k] = [_clean_str(x, 300) for x in v[:20] if isinstance(x, str)] if isinstance(v, list) else []
    rv = d.get('render_version')
    out['render_version'] = _clean_str(rv, 40) if isinstance(rv, str) else None
    return out


def public_text_fields(item, names):
    """공개 카탈로그 text_fields({칸: {align, max_chars}})를 편집 가능한 칸만, 알려진 값만 전달(D31)"""
    tf = item.get('text_fields') if isinstance(item.get('text_fields'), dict) else {}
    out = {}
    for n in names:
        f = tf.get(n)
        if not isinstance(f, dict):
            continue
        al = f.get('align') if f.get('align') in ('left', 'center', 'right') else None
        mc = f.get('max_chars')
        mc = mc if isinstance(mc, int) and not isinstance(mc, bool) and 0 < mc <= MAX_TEXT else None
        out[n] = {'align': al, 'max_chars': mc}
    return out


def preview_record(meta, png_sha256):
    """A47(D37 4번): 발급 기록에 옮겨 적는 미리보기 요약. 회원이 넣은 글자·자유 문장(detail, warnings 내용, 보류 사유 뒷부분)은 넣지 않는다.
    issues = 칸 문제의 종류(reason)와 칸 이름(레이어 이름, 카탈로그 값)뿐, blocking = 검사 항목 이름(알려진 것만, 나머지 'other'),
    warnings = 안내 개수. retention 'record' = 발급 기록과 같은 보관 기간(DS_RECORD_KEEP_DAYS, 5년), 편집 내용 축약(90일)에서 지우지 않음.
    PNG 그림 자체는 남기지 않는다."""
    meta = meta if isinstance(meta, dict) else {}
    issues = []
    for o in (meta.get('overlaps') if isinstance(meta.get('overlaps'), list) else [])[:50]:
        if not isinstance(o, dict):
            continue
        x = {'kind': _clean_str(o.get('reason'), 20) or 'other', 'field': _clean_str(o.get('name'), MAX_NAME)}
        if o.get('other'):
            x['other'] = _clean_str(o['other'], MAX_NAME)
        issues.append(x)
    blocking = []
    for b in (meta.get('blocking') if isinstance(meta.get('blocking'), list) else [])[:20]:
        label = b.split(':', 1)[0].strip() if isinstance(b, str) else ''
        blocking.append(label if label in CHECK_LABELS else 'other')
    ws = meta.get('warnings')
    rv = meta.get('render_version')
    return {'v': 1, 'png_sha256': png_sha256 if isinstance(png_sha256, str) and SHA_RE.match(png_sha256) else None,
            'render_version': _clean_str(rv, 40) if isinstance(rv, str) else None, 'issues': issues, 'blocking': blocking,
            'warnings': len(ws) if isinstance(ws, list) else 0, 'retention': 'record'}


def needs_overlap_ack(meta):
    """D30 2번: 미리보기에 칸 문제(겹침·넘침·안전 여백·글자 없음·지원 안 함)나 보류 사유가 있으면 회원이 따로 확인해야 발급"""
    return bool(isinstance(meta, dict) and (meta.get('overlaps') or meta.get('blocking')))


# ---------------------------------------------------------------- 회원 그림 (A20, D20)

def reencode_image(src, out_dir, aid):
    """회원 그림을 검사하고 서버가 다시 인코딩한 인쇄용 사본·축소본만 만든다. 원본 바이트는 보관하지 않는다.
    머리 바이트로 형식 판별 -> 머리 정보의 화소 수 검사(디코딩 전) -> 화소 한도를 건 채 끝까지 디코딩 -> 다시 인코딩.
    위치 정보 등 메타데이터는 버리고 색 프로파일(ICC)만 남긴다. 회원 파일 이름은 어디에도 쓰지 않는다."""
    try:
        from PIL import Image, ImageFile, ImageOps
    except ImportError:
        raise HTTPErr(503, '그림 처리 모듈(Pillow)이 설치되어 있지 않습니다', code='no_pillow')
    maxpx, maxside = CFG['img_max_pixels'], CFG['img_max_side']
    Image.MAX_IMAGE_PIXELS = maxpx           # 넘으면 Pillow 경고, 두 배 넘으면 열 때 바로 오류
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    with open(src, 'rb') as fh:
        head = fh.read(8)
    want = 'PNG' if head.startswith(PNG_MAGIC) else 'JPEG' if head.startswith(JPEG_MAGIC) else None
    if not want:
        raise HTTPErr(415, 'JPEG, PNG 그림만 올릴 수 있습니다', code='format')
    too_big = HTTPErr(400, '그림이 너무 큽니다 (긴 변 %d화소, 전체 %d만 화소 이하)' % (maxside, maxpx // 10000), code='too_many_pixels')
    broken = HTTPErr(400, '그림 파일이 손상되었거나 읽을 수 없습니다', code='broken')

    def opened():
        im = Image.open(src, formats=[want])            # 다른 형식 해석기는 쓰지 않는다
        fmt = 'JPEG' if im.format == 'MPO' else im.format
        if fmt != want:
            im.close()
            raise HTTPErr(415, 'JPEG, PNG 그림만 올릴 수 있습니다', code='format')
        w, h = im.size
        if w < 1 or h < 1 or max(w, h) > maxside or w * h > maxpx:   # 머리 정보만 읽은 상태(디코딩 전)
            im.close()
            raise too_big
        return im
    try:
        im = opened()
        try:
            if want == 'PNG' and getattr(im, 'is_animated', False):
                raise HTTPErr(400, '움직이는 그림(APNG)은 받지 않습니다', code='animated')
            im.verify()                                  # PNG: 조각별 CRC, 끝(IEND)까지
        finally:
            im.close()
        im = opened()
        if want == 'JPEG' and getattr(im, 'n_frames', 1) > 1:
            im.seek(0)                                   # MPO(여러 장 JPEG)는 첫 장만
        im.load()
    except HTTPErr:
        raise
    except Image.DecompressionBombError:
        raise too_big
    except Exception:
        raise broken
    try:
        icc = im.info.get('icc_profile')
        if not isinstance(icc, bytes) or not 0 < len(icc) <= 4_000_000:
            icc = None
        try:
            orient = im.getexif().get(0x0112, 1)
        except Exception:
            orient = 1
        out = ImageOps.exif_transpose(im) if orient not in (1, None) else im   # 화면에서 보던 방향 그대로 (EXIF는 버리므로)
        if want == 'JPEG':
            if out.mode not in ('L', 'RGB', 'CMYK'):
                out = out.convert('RGB')                 # CMYK는 값을 그대로 유지(D20)
        else:
            if out.mode == 'P':
                out = out.convert('RGBA' if 'transparency' in out.info else 'RGB')
            elif out.mode == '1':
                out = out.convert('L')
            elif out.mode not in ('L', 'LA', 'RGB', 'RGBA'):
                out = out.convert('RGBA' if 'A' in out.mode else 'RGB')
        out.info = {}                                    # EXIF·XMP·글 조각 등 메타데이터 버림
        extra = {'icc_profile': icc} if icc else {}
        ext = 'png' if want == 'PNG' else 'jpg'
        pp = os.path.join(out_dir, '%s.print.%s' % (aid, ext))
        if want == 'PNG':
            out.save(pp, 'PNG', compress_level=6, **extra)
        else:
            out.save(pp, 'JPEG', quality=95, subsampling=0, **extra)
        # 편집기용 축소본 (긴 변 DS_PREVIEW_SIDE). CMYK는 화면용으로 RGB 변환(프로파일 없이 근사)
        w, h = out.size
        side = CFG['preview_side']
        sc = min(1.0, side / float(max(w, h)))
        pv = out.resize((max(1, round(w * sc)), max(1, round(h * sc))), Image.LANCZOS, reducing_gap=3.0) if sc < 1.0 else out.copy()
        pv_icc = extra
        if pv.mode == 'CMYK':
            pv, pv_icc = pv.convert('RGB'), {}
        pv.info = {}
        if pv.mode in ('RGBA', 'LA'):
            pvp, pvt = os.path.join(out_dir, '%s.preview.png' % aid), 'image/png'
            pv.save(pvp, 'PNG', **pv_icc)
        else:
            pvp, pvt = os.path.join(out_dir, '%s.preview.jpg' % aid), 'image/jpeg'
            pv.save(pvp, 'JPEG', quality=85, **pv_icc)
        h_ = hashlib.sha256()
        with open(pp, 'rb') as fh:
            for b in iter(lambda: fh.read(CHUNK), b''):
                h_.update(b)
        return {'format': want.lower(), 'w': w, 'h': h, 'mode': out.mode, 'print_path': pp, 'preview_path': pvp,
                'preview_type': pvt, 'print_bytes': os.path.getsize(pp), 'preview_bytes': os.path.getsize(pvp), 'sha256': h_.hexdigest()}
    except HTTPErr:
        raise
    except Exception:
        for ext in ('png', 'jpg'):
            for kind in ('print', 'preview'):
                remove_under(assets_root(), os.path.join(out_dir, '%s.%s.%s' % (aid, kind, ext)))
        raise broken
    finally:
        im.close()


def asset_usage(con, sub):
    return con.execute('SELECT COALESCE(SUM(bytes+preview_bytes),0) FROM assets WHERE user=?', (sub,)).fetchone()[0]


# ---------------------------------------------------------------- 디자인 (A22, D19)

DOC_KEYS = {'app', 'version', 'mode', 'product_id', 'width', 'height', 'canvas', 'edits'}


def valid_doc(doc):
    """{"app":"ds-editor","version":2,"mode":"template|free","product_id","width","height","canvas","edits"}.
    canvas 안은 해석하지 않는다. 크기·금지 문자열(data: 주소)만 본다."""
    if not isinstance(doc, dict):
        return '디자인 형식 오류'
    if set(doc) - DOC_KEYS:
        return '디자인에 알 수 없는 항목이 있습니다'
    if doc.get('app') != 'ds-editor' or doc.get('version') != 2 or isinstance(doc.get('version'), bool):
        return '디자인 형식 오류 (app, version)'
    if doc.get('mode') not in ('template', 'free'):
        return '디자인 형식 오류 (mode)'
    pid = doc.get('product_id')
    if pid is not None and not (isinstance(pid, str) and PRODUCT_RE.match(pid)):
        return '상품 번호 형식 오류'
    if doc['mode'] == 'template' and pid is None:
        return '템플릿 디자인에는 상품 번호가 필요합니다'
    for k in ('width', 'height'):
        if k in doc and not (is_num(doc[k]) and 0 < doc[k] <= 100000):
            return '디자인 크기 형식 오류'
    if not isinstance(doc.get('canvas'), (dict, list)):
        return '디자인 형식 오류 (canvas)'
    if 'edits' in doc and not isinstance(doc['edits'], dict):
        return '디자인 형식 오류 (edits)'
    stack = [(doc, 0)]
    while stack:                     # 재귀 없이 모든 문자열(키 포함)을 본다
        x, dep = stack.pop()
        if dep > 200:
            return '디자인 구조가 너무 깊습니다'
        if isinstance(x, str):
            if DATA_URI_RE.search(x):
                return '디자인에 그림 데이터(data: 주소)를 넣을 수 없습니다. 그림은 업로드한 번호로만 넣으세요'
        elif isinstance(x, dict):
            for k, v in x.items():
                if DATA_URI_RE.search(k):
                    return '디자인에 그림 데이터(data: 주소)를 넣을 수 없습니다. 그림은 업로드한 번호로만 넣으세요'
                stack.append((v, dep + 1))
        elif isinstance(x, list):
            stack.extend((v, dep + 1) for v in x)
    return None


def valid_name(n, default):
    if n is None:
        return default
    if not isinstance(n, str) or not 1 <= len(n) <= MAX_NAME or bad_chars(n, False):
        raise HTTPErr(400, '이름은 %d자 이하, 제어 문자 없이' % MAX_NAME, code='name')
    return n


def add_auto_version(con, did, rev, now, body, size):
    """자동 저장 사본: DS_DESIGN_AUTO_BUCKET(10분) 구간마다 마지막 1개만, 디자인당 DS_DESIGN_AUTO_KEEP(20)개까지."""
    cur = con.execute("INSERT INTO design_versions(design_id,kind,name,rev,created,body,size) VALUES(?,?,?,?,?,?,?)",
                      (did, 'auto', None, rev, now, body, size))
    v = cur.lastrowid
    b0 = math.floor(now / CFG['design_auto_bucket']) * CFG['design_auto_bucket']
    con.execute("DELETE FROM design_versions WHERE design_id=? AND kind='auto' AND v<>? AND created>=?", (did, v, b0))
    con.execute("DELETE FROM design_versions WHERE design_id=? AND kind='auto' AND v NOT IN "
                "(SELECT v FROM design_versions WHERE design_id=? AND kind='auto' ORDER BY v DESC LIMIT ?)",
                (did, did, CFG['design_auto_keep']))


def add_asset_refs(con, sub, did, text):
    """디자인 본문에 나온 본인 그림 번호를 기록(삭제 예약 해제). canvas를 해석하지 않고 번호 모양 문자열만 찾는다."""
    ids = sorted(set(ASSET_SCAN_RE.findall(text)))[:500]
    if not ids:
        return 0
    own = [r[0] for r in con.execute('SELECT id FROM assets WHERE user=? AND id IN (%s)' % ','.join('?' * len(ids)), [sub] + ids)]
    for a in own:
        con.execute('INSERT OR IGNORE INTO asset_refs(design_id,asset_id) VALUES(?,?)', (did, a))
        con.execute('UPDATE assets SET delete_after=NULL WHERE id=?', (a,))
    return len(own)


# ---------------------------------------------------------------- 화면 (A16, tools/ds_web/)

TPL = {}
CHECK_LABELS = {'잉크 총량(TAC)': '잉크 총량', '이미지 해상도': '해상도', '이미지 색상': '그림 색', '벡터 색상': '도형 색',
                '글꼴 없음(윤곽선)': '글꼴', '글꼴 임베드': '글꼴', '페이지 크기': '크기', '재단/도련 박스': '재단·도련 정보',
                '검정 글자/선': '검정 글자·선', '투명도 없음': '투명도'}


def load_templates():
    for n in ('layout', 'download', 'message', 'admin'):
        with open(os.path.join(WEB_DIR, n + '.html'), encoding='utf8') as f:
            TPL[n] = f.read()


def render(name, **kw):
    """{{키}}는 HTML 이스케이프, {{{키}}}는 서버가 이미 이스케이프해 만든 조각만."""
    if not TPL:
        load_templates()

    def sub(m):
        if m.group(1):
            return str(kw.get(m.group(1), ''))
        return html.escape(str(kw.get(m.group(2), '')), quote=True)
    return re.sub(r'\{\{\{(\w+)\}\}\}|\{\{(\w+)\}\}', sub, TPL[name])


def esc(s):
    return html.escape(str(s), quote=True)


def check_items(meta_json):
    """검사 경고(잉크 총량·해상도·도련 자동 확장·글꼴 대체 등) -> [(제목, 내용)] (이스케이프 전)."""
    try:
        meta = json.loads(meta_json) if meta_json else {}
        if not isinstance(meta, dict): meta = {}
    except Exception:
        meta = {}
    items = []
    pf = meta.get('preflight') if isinstance(meta.get('preflight'), list) else []
    for it in pf[:40]:
        if isinstance(it, dict) and it.get('result') in ('warn', 'fail'):
            name = str(it.get('item', ''))[:60]
            items.append((CHECK_LABELS.get(name, name), str(it.get('detail', ''))[:200]))
    if meta.get('bleed_fill') == 'mirror':
        items.append(('도련 자동 확장', '원본에 도련 여유가 없어 가장자리 그림을 뒤집어 채웠습니다'))
    if meta.get('font_substituted') is True:
        items.append(('글꼴 대체', '원본 글꼴이 없어 대체 글꼴로 바꾼 글자가 있습니다'))
    ws = meta.get('warnings') if isinstance(meta.get('warnings'), list) else []
    for w in ws[:20]:
        items.append(('안내', str(w)[:200]))
    return items


def checks_html(meta_json):
    """검사 경고를 한국어 목록으로. 모든 값은 이스케이프."""
    items = check_items(meta_json)
    note = '<p class="small">자동 검사는 참고용이며 인쇄소의 파일 확인을 대신하지 않습니다.</p>'
    if not items:
        return '<section class="checks"><h2>자동 검사</h2><p>경고 없음</p>%s</section>' % note
    lis = ''.join('<li><b>%s</b> %s</li>' % (esc(a), esc(b)) for a, b in items)
    return '<section class="checks"><h2>자동 검사에서 확인할 점</h2><ul>%s</ul>%s</section>' % (lis, note)


def display_id(r):
    n = r['reissue'] or 0
    return r['id'] + ('-R%d' % n if n else '')


def link_state(r, t, now):
    st = r['status']
    if st == 'reissue_queued' or (st == 'rendering' and r['reissue_pending']):
        return 'reissuing'
    if st in ('queued', 'rendering'):
        return 'pending'
    if st == 'expired' or (st in ('ready', 'downloaded') and r['expires'] and now > r['expires']):
        return 'expired'
    if st not in ('ready', 'downloaded'):
        return 'unavailable'
    if int(r['expires'] or 0) != t[1] or (r['reissue'] or 0) != t[2]:
        return 'stale'                 # 재발급 전에 받은 지난 링크
    if r['downloads'] >= r['max_dl']:
        return 'used_up'
    if not r['file']:
        return 'unavailable'
    return 'ok'


# ---------------------------------------------------------------- HTTP

class H(BaseHTTPRequestHandler):
    server_version = 'DSQueue/0.3'
    sys_version = ''
    protocol_version = 'HTTP/1.0'   # 응답 뒤 연결을 닫는다 (읽지 않은 본문이 다음 요청으로 섞이지 않게)
    timeout = 30                    # main()에서 DS_IO_TIMEOUT으로 덮어씀. 소켓 읽기·쓰기 시간 제한

    # 로그에 토큰(주소의 ?token=, /d/<링크>)이 남지 않게 경로만 적는다
    def log_request(self, code='-', size='-'):
        path = (self.path or '').split('?', 1)[0]
        if path.startswith('/d/'):
            path = '/d/…'
        lim = getattr(self, '_limit', None)
        self.log_message('"%s %s" %s%s', self.command, path[:200], code, (' limit=' + lim) if lim and str(code) == '429' else '')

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

    def send_page(self, code, title, body_html, headers=(), layout='layout'):
        body = render(layout, title=title, body=body_html).encode()
        self.send_response(code)
        for k, v in [('Content-Type', 'text/html; charset=utf-8'), ('Content-Length', str(len(body))), ('Cache-Control', 'no-store'),
                     ('X-Content-Type-Options', 'nosniff'), ('X-Frame-Options', 'DENY'), ('Referrer-Policy', 'no-referrer'),
                     ('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")] + list(headers):
            self.send_header(k, v)
        self.end_headers()
        self._sent = True
        if self.command != 'HEAD':
            self.wfile.write(body)

    def message_page(self, code, title, message, action_html='', headers=()):
        return self.send_page(code, title, render('message', message=message, action=action_html), headers)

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
            self._consumed += len(b)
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
            d = strict_json(raw or b'{}')
        except Exception:
            raise HTTPErr(400, 'JSON 형식 오류')
        if not isinstance(d, dict):
            raise HTTPErr(400, 'JSON 형식 오류')
        return d

    def form_body(self, limit=4096):
        if self.content_length() == 0:
            return {}
        ct = (self.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        if ct != 'application/x-www-form-urlencoded':
            raise HTTPErr(415, 'form 형식으로 보내세요')
        try:
            return {k: v[0] for k, v in urllib.parse.parse_qs(self.body(limit).decode('ascii'), max_num_fields=10).items()}
        except (UnicodeDecodeError, ValueError):
            raise HTTPErr(400, '형식 오류')

    # ---- 인증
    def cookies(self):
        c = SimpleCookie()
        try:
            c.load(self.headers.get('Cookie', ''))
        except CookieError:
            return {}
        return {k: v.value for k, v in c.items()}

    def member(self):
        if self._member is not False:
            return self._member
        s = None
        v = self.cookies().get('ds_session')
        if v:
            s = session_read(v)
            if s:
                s['via'] = 'cookie'
        if not s and CFG['dev_auth']:
            u = (self.headers.get('X-User') or '').strip()
            if SUB_RE.match(u):
                tier = self.headers.get('X-Tier', 'premium')
                s = {'sub': u, 'tier': tier if tier in TIERS else 'premium', 'tier_exp': None, 'tchk': time.time(), 'via': 'dev'}
        self._member = s
        return s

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

    def client_ip(self):
        ip = self.client_address[0] if self.client_address else '-'
        if CFG['trust_proxy']:     # 앞단 프록시가 붙인 X-Forwarded-For의 마지막 값(프록시가 본 상대 주소)
            xff = self.headers.get('X-Forwarded-For', '')
            if xff:
                try: ip = str(ipaddress.ip_address(xff.split(',')[-1].strip()))
                except ValueError: pass
        return ip

    def rate(self, key, per_min, what='요청'):
        wait = RATE.hit(key, per_min)
        if wait:
            self._limit = key.split(':', 1)[0]      # 요청 기록 한 줄에 통 종류만(ip·ipm·m·pvip…). IP·회원 번호는 남기지 않음(D43)
            raise HTTPErr(429, '%s이 너무 잦습니다. %d초 뒤에 다시 시도하세요' % (what, wait), headers=[('Retry-After', str(wait))],
                          code='rate_limited', retry_after=wait, bucket=self._limit)

    def recheck_extra(self):
        return {'recheck_url': CFG['recheck_url']} if CFG['recheck_url'] else {}

    def check_issue_tier(self, s, now, tiers=None, what='인쇄용 PDF 발급은'):
        """D17: 발급은 프리미엄·골드만. D16: 발급 직전 등급 정보가 1시간보다 오래됐거나 등급 기간이 지났으면 다시 확인.
        미리보기(A40)도 같은 검사를 DS_PREVIEW_TIERS 등급으로 한다."""
        tiers = CFG['issue_tiers'] if tiers is None else tiers
        if s['tier'] not in tiers:
            raise HTTPErr(403, '%s %s 회원 전용입니다' % (what, '·'.join(TIER_KO.get(t, t) for t in tiers)),
                          code='tier_forbidden', **self.recheck_extra())
        te = s.get('tier_exp')
        if (is_num(te) and te <= now) or not is_num(s.get('tchk')) or now - s['tchk'] > CFG['tier_fresh']:
            raise HTTPErr(401, '회원 등급을 다시 확인해야 합니다. 위즈홈을 거쳐 다시 들어와 주세요', code='tier_recheck', **self.recheck_extra())

    # ---- 진입
    def do_GET(self): self.route()
    def do_HEAD(self): self.route()
    def do_POST(self): self.route()
    def do_PUT(self): self.route()
    def do_DELETE(self): self.route()

    def drain_unread(self):
        """응답을 보낸 뒤, 읽지 않고 남은 요청 본문을 읽어 버린다(작은 것만).
        본문을 남긴 채 닫으면 운영체제가 RST로 끊어, 아직 본문을 보내는 중인 상대(브라우저, http.client)는
        413·403·429 응답을 읽지 못하고 BrokenPipe/연결 재설정만 받는다. DS_DRAIN_MAX_BYTES보다 크면 읽지 않고 닫고(느린 본문 방어),
        DS_DRAIN_IDLE_SEC 동안 아무것도 오지 않거나 전체 시간 제한을 넘으면 그만둔다."""
        if self.headers is None or self.headers.get('Transfer-Encoding'):
            return
        vals = self.headers.get_all('Content-Length') or []
        if len(vals) != 1 or not DIGITS_RE.match(vals[0].strip()):
            return
        left = int(vals[0].strip()) - self._consumed
        if left <= 0 or left > CFG['drain_max_bytes']:
            return
        start, got = time.monotonic(), 0
        try:
            self.connection.settimeout(CFG['drain_idle_sec'])
            while left > 0:
                b = self.rfile.read1(min(CHUNK, left))
                if not b:
                    break
                left -= len(b)
                got += len(b)
                # 거절한 요청이므로 조금씩 흘려 보내며 붙잡아 두지 못하게: 평균 속도가 DS_MIN_RATE보다 느리면(처음 5초 여유) 그만둔다
                if time.monotonic() - start > 5 + got / CFG['min_rate']:
                    break
        except (OSError, ValueError):
            pass

    def route(self):
        self._sent, self._html, self._member, self._admin, self._consumed, self._limit = False, False, False, None, 0, None
        try:
            self.dispatch()
            self.drain_unread()
        except HTTPErr as e:
            if not self._sent:
                if self._html:
                    self.message_page(e.code, {401: '로그인이 필요합니다', 403: '받을 수 없습니다', 404: '찾을 수 없습니다', 410: '기간이 지났습니다',
                                               429: '잠시 뒤 다시 시도하세요'}.get(e.code, '요청을 처리하지 못했습니다'),
                                      e.msg, e.html_action, e.headers)
                else:
                    self.send(e.code, dict({'error': e.msg}, **e.extra), e.headers)
            self.close_connection = True
            self.drain_unread()
        except (ClientGone, ConnectionError, socket.timeout, BrokenPipeError):
            # 끊긴 요청도 정리(임시 파일 삭제 등)를 마친 뒤 한 줄 남긴다. 운영 확인용이며 시험이 처리 완료를 기다리는 신호
            self.log_request('끊김')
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
        if p[:1] == ['d']:
            self._html = True
        if p[:2] == ['api', 'worker']:
            if not self.worker_ok():
                self.rate('ip:' + self.client_ip(), CFG['rate_ip'])
                raise HTTPErr(401, '작업기 인증 실패')
            return self.worker_routes(m, p)
        if p[:2] == ['api', 'templates'] and len(p) >= 4 and p[3] == 'assets':
            return self.template_routes(m, p)     # 템플릿 그림은 한 번에 여러 장이라 따로 센다(아래 template_routes)
        if m == 'GET' and len(p) == 3 and p[:2] == ['api', 'jobs'] and self.member():
            # 작업 상태 조회(편집기가 되풀이해 부름)는 일반 IP·회원 한도(분당 60)와 따로 센다.
            # 한 사무실(같은 IP)에서 여러 창이 조회해도 다른 요청(저장·발급)이 막히지 않게. 비로그인은 아래 일반 한도.
            self.rate('stip:' + self.client_ip(), CFG['rate_status_ip'], '상태 조회')
            self.rate('st:' + self.member()['sub'], CFG['rate_status'], '상태 조회')
            return self.job_status(p[2])
        if m == 'GET' and p[:2] == ['api', 'previews'] and len(p) in (3, 4) and self.member():
            # 미리보기 상태 조회(1~2초 간격)·PNG도 작업 상태 조회와 같은 한도로 센다
            self.rate('stip:' + self.client_ip(), CFG['rate_status_ip'], '상태 조회')
            self.rate('st:' + self.member()['sub'], CFG['rate_status'], '상태 조회')
            return self.preview_get(p)
        if m == 'GET' and p == ['api', 'jobs'] and self.member():
            # 내 작업 목록(wave7): 일반 IP 한도 대신 조회용 넓은 IP 상한 + 회원별 목록 한도(list_jobs의 jl:)로 센다.
            # 같은 사무실 회원들이 작업함을 열어도 서로의 접수를 막지 않게. 비로그인은 아래 일반 한도 -> 401
            self.rate('stip:' + self.client_ip(), CFG['rate_status_ip'], '상태 조회')
            return self.list_jobs(url)
        if p[:1] == ['d']:
            return self.d_entry(m, p)
        # 요청 속도 제한 (A15, D43): 로그인 회원은 IP별 회원용 상한(ipm:) + 회원별(m:), 비로그인(세션 없음·틀린·만료 쿠키)은 IP별 ip:.
        # 한 사무실(같은 IP)의 회원 여럿이 비로그인 한도(분당 60)를 나눠 쓰지 않게. 관리자 세션만 있는 /admin은 admip:
        s = self.member()
        if s:
            self.rate('ipm:' + self.client_ip(), CFG['rate_ip_member'])
            self.rate('m:' + s['sub'], CFG['rate_member'])
        elif p[:1] == ['admin'] and p != ['admin', 'login'] and self.admin():
            self.rate('admip:' + self.client_ip(), CFG['rate_admin_ip'], '관리자 화면 요청')
        else:
            self.rate('ip:' + self.client_ip(), CFG['rate_ip'])
        if p[:1] == ['auth']:
            return self.auth_routes(m, p, url)
        if p[:1] == ['admin']:
            return self.admin_routes(m, p)
        if p[:2] == ['api', 'notifications']:
            return self.notification_routes(m, p)
        if p[:2] == ['api', 'templates']:
            return self.template_routes(m, p)
        if m == 'GET' and p == ['api', 'me']:
            return self.api_me()
        if m == 'GET' and p == ['api', 'config']:
            return self.send(200, public_config())
        if p == ['api', 'rights']:
            return self.rights_routes(m)
        if p == ['api', 'jobs'] and m == 'POST':
            return self.create_job()
        if p == ['api', 'jobs'] and m == 'GET':
            return self.list_jobs(url)
        if len(p) == 3 and p[:2] == ['api', 'jobs'] and m == 'GET':
            return self.job_status(p[2])
        if len(p) == 4 and p[:2] == ['api', 'jobs'] and p[3] == 'reissue' and m == 'POST':
            return self.api_reissue(p[2])
        if p == ['api', 'previews'] and m == 'POST':
            return self.create_preview()
        if p[:2] == ['api', 'previews']:
            if m == 'GET' and len(p) in (3, 4):
                return self.preview_get(p)          # 비로그인 -> 401
            raise HTTPErr(404, '없는 주소')
        if p[:2] == ['api', 'assets']:
            return self.asset_routes(m, p)
        if p[:2] == ['api', 'designs']:
            return self.design_routes(m, p)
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
    def api_me(self):
        s = self.need_member()
        now = time.time()
        fresh = is_num(s.get('tchk')) and now - s['tchk'] <= CFG['tier_fresh'] and not (is_num(s.get('tier_exp')) and s['tier_exp'] <= now)
        out = {'sub': s['sub'], 'tier': s['tier'], 'tier_exp': s.get('tier_exp'), 'csrf': csrf_for(s) if s['via'] == 'cookie' else None,
               'can_issue': s['tier'] in CFG['issue_tiers'], 'tier_fresh': bool(fresh), 'quota': quota_info(s['sub'], s['tier'], now)}
        out.update(self.recheck_extra())
        # 편집기가 서버 값을 그대로 쓰게(config.js 복사본 불필요): 그림 발급 열림, 한도, 조회 간격, 권리 확인 상태
        acked, ver, ts = q(lambda con: rights_state(con, s['sub']))
        cfg = public_config()
        out.update(image_edits=cfg['image_edits'], limits=cfg['limits'], poll=cfg['poll'], terms_required=cfg['terms_required'], terms=cfg['terms'],
                   rights=dict(cfg['rights'], acked=acked, acked_version=ver, acked_at=ts))
        used = q(lambda con: preview_day_used(con, s['sub'], now))
        dmax = preview_day_limit(s['tier'])
        out['preview'] = dict(cfg['preview'], allowed=s['tier'] in CFG['preview_tiers'], day_used=used, day_limit=dmax or None,
                              day_left=max(0, dmax - used) if dmax else None)
        return self.send(200, out)

    def rights_routes(self, m):
        """그림 권리 확인(D20). GET -> 상태, POST {"terms_version"} -> 기록(회원 번호·판·처음 확인 시각만)."""
        s = self.need_member()
        if m == 'GET':
            acked, ver, ts = q(lambda con: rights_state(con, s['sub']))
            return self.send(200, {'required': bool(CFG['require_rights_ack']), 'terms_version': CFG['rights_terms_version'] or None,
                                   'acked': acked, 'acked_version': ver, 'acked_at': ts})
        if m != 'POST':
            raise HTTPErr(404, '없는 주소')
        d = self.json_body(4096)
        tv = d.get('terms_version')
        if set(d) - {'terms_version'} or not isinstance(tv, str) or not TERMS_RE.match(tv):
            raise HTTPErr(400, '형식 오류 (terms_version: 영숫자 . _ - 20자 이하)', code='terms_version')
        want = CFG['rights_terms_version']
        if want and tv != want:
            raise HTTPErr(409, '권리 확인 문구가 바뀌었습니다. 새 문구를 읽고 다시 확인해 주세요', code='rights_version', terms_version=want)
        now = time.time()

        def ins(con):
            con.execute('INSERT OR IGNORE INTO rights_ack(sub,terms_version,ts) VALUES(?,?,?)', (s['sub'], tv, now))
            return con.execute('SELECT ts FROM rights_ack WHERE sub=? AND terms_version=?', (s['sub'], tv)).fetchone()['ts']
        ts = q(ins)
        return self.send(201 if ts == now else 200, {'ok': True, 'terms_version': tv, 'acked_at': ts})

    def list_jobs(self, url):
        """GET /api/jobs?limit=N&before=<작업번호> -> 내 작업 최근 순. 편집 내용(글자·그림 번호)과 실패 사유 문장은 넣지 않는다
        (사유는 GET /api/jobs/<id>). before는 앞 쪽 응답의 next 값(내 작업 번호만)."""
        s = self.need_member()
        self.rate('jl:' + s['sub'], CFG['rate_jobs_list'], '작업 목록 요청')
        try:
            qs = urllib.parse.parse_qs(url.query, keep_blank_values=True, max_num_fields=5, strict_parsing=bool(url.query))
        except ValueError:
            raise HTTPErr(400, '형식 오류', code='bad_query')
        if set(qs) - {'limit', 'before'} or any(len(v) != 1 for v in qs.values()):
            raise HTTPErr(400, '형식 오류 (limit, before)', code='bad_query')
        limit = CFG['jobs_list_default']
        if 'limit' in qs:
            v = qs['limit'][0]
            if not DIGITS_RE.match(v) or not 1 <= int(v) <= CFG['jobs_list_max']:
                raise HTTPErr(400, 'limit은 1~%d' % CFG['jobs_list_max'], code='bad_query')
            limit = int(v)
        before = qs.get('before', [None])[0]
        now = time.time()

        def load(con):
            cur = None
            if before is not None:
                if not ID_RE.match(before):
                    return None
                cur = con.execute('SELECT created,id FROM jobs WHERE id=? AND user=?', (before, s['sub'])).fetchone()
                if not cur:
                    return None          # 남의 작업 번호도 없는 것과 같은 응답
            sql = ('SELECT id,product_id,spec,status,created,finished,expires,downloads,max_dl,reissue,reissue_pending,issued,compacted '
                   'FROM jobs WHERE user=?')
            args = [s['sub']]
            if cur:
                sql += ' AND (created<? OR (created=? AND id<?))'
                args += [cur['created'], cur['created'], cur['id']]
            sql += ' ORDER BY created DESC, id DESC LIMIT ?'
            return con.execute(sql, args + [limit + 1]).fetchall()
        rows = q(load)
        if rows is None:
            raise HTTPErr(400, '목록 위치(before)가 틀립니다', code='bad_cursor')
        items = []
        for r in rows[:limit]:
            st = r['status']
            if st in ('ready', 'downloaded') and r['expires'] and r['expires'] < now:
                st = 'expired'
            try:
                did = json.loads(r['spec'] or '{}').get('design_id')
            except (ValueError, AttributeError):
                did = None
            it = {'id': r['id'], 'issue_id': display_id(r), 'product_id': r['product_id'], 'status': st,
                  'created': r['created'], 'finished': r['finished'], 'reissue': r['reissue'] or 0,
                  'reissue_pending': bool(r['reissue_pending']), 'downloads': r['downloads'] or 0, 'max_downloads': r['max_dl'],
                  'design_id': did if isinstance(did, str) and DESIGN_RE.match(did) else None, 'expires': None, 'expires_at': None}
            if st in ('ready', 'downloaded', 'expired') and r['expires']:
                it['expires'] = r['expires']
                it['expires_at'] = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['expires']))
            if st in ('ready', 'downloaded', 'expired'):
                it['reissue_left'] = self.reissue_left(r, now)
            items.append(it)
        nxt = items[-1]['id'] if len(rows) > limit else None
        return self.send(200, {'items': items, 'next': nxt, 'limit': limit})

    def member_spec(self, s, d):
        """발급·미리보기 공통 명세 검사: 약관 판 빈 값, 형식(valid_spec), 렌더 범위(ds_spec), 본인 그림. -> 정규화된 명세(없으면 None)"""
        if isinstance(d.get('terms_version'), str) and not d['terms_version'].strip() or ('terms_version' in d and d['terms_version'] is None):
            del d['terms_version']        # 빈 약관 판(편집기 설정이 비었을 때) = 키 없음 (wave4-Q 3번)
        if 'terms_version' in d and not (isinstance(d['terms_version'], str) and TERMS_RE.match(d['terms_version'])):
            raise HTTPErr(400, '약관 판 형식 오류 (영숫자 . _ - 20자 이하)', code='terms_version')
        err = valid_spec(d)
        if err:
            raise HTTPErr(400, err, code='spec_invalid')
        norm, err = range_check(d)
        if err:
            raise HTTPErr(400, err, code='spec_range')
        imgs = (d.get('edits') or {}).get('images') or []
        aids = sorted({im['asset_id'] for im in imgs})
        if aids:   # 남의 그림 번호는 없는 것과 같다(404)
            own = q(lambda con: {r[0] for r in con.execute('SELECT id FROM assets WHERE user=? AND id IN (%s)' % ','.join('?' * len(aids)),
                                                             [s['sub']] + aids)})
            if own != set(aids):
                raise HTTPErr(404, '그림을 찾을 수 없습니다', code='asset_not_found')
            if not CFG['image_edits']:
                raise HTTPErr(400, '그림 바꾸기 발급은 아직 열리지 않았습니다', code='image_edits_closed')
        return norm, aids

    def create_job(self):
        s = self.need_member()
        self.rate('i:' + s['sub'], CFG['rate_issue'], '발급 요청')
        now = time.time()
        self.check_issue_tier(s, now)
        d = self.json_body()
        # A40(D30): 발급 전에 본 미리보기와 회원 체크 두 개. 명세 밖 항목이라 검사 전에 뺀다
        pv_id, ack_p, ack_o = d.pop('preview_id', None), d.pop('ack_preview', None), d.pop('ack_overlaps', None)
        if pv_id is not None and not (isinstance(pv_id, str) and PV_ID_RE.match(pv_id)):
            raise HTTPErr(400, '미리보기 번호 형식 오류', code='preview_invalid')
        if any(v is not None and not isinstance(v, bool) for v in (ack_p, ack_o)):
            raise HTTPErr(400, 'ack_preview, ack_overlaps는 참/거짓', code='preview_invalid')
        if CFG['preview_required'] and (pv_id is None or ack_p is not True):
            raise HTTPErr(400, '발급 전에 미리보기를 만들고 "인쇄될 모습을 확인했습니다"에 체크해 주세요', code='preview_required')
        tv = d.get('terms_version')
        if CFG['terms_required'] and (tv is None or (isinstance(tv, str) and not tv.strip())):
            raise HTTPErr(400, '약관 동의(약관 판)가 필요합니다', code='terms_required')
        norm, aids = self.member_spec(s, d)
        tv = d.get('terms_version')
        if CFG['terms_version'] and tv is not None and tv != CFG['terms_version']:
            # D40: 받아들이는 약관 판을 고정. 편집기가 옛 판을 보여 준 채 발급하면 새 판을 다시 보이고 동의받게
            raise HTTPErr(409, '약관이 바뀌었습니다. 새 약관을 읽고 다시 동의해 주세요', code='terms_changed', terms_version=CFG['terms_version'])
        sha = spec_sha256(norm)
        if pv_id is not None:
            pv = q(lambda con: con.execute('SELECT status,spec_sha256,meta,png_sha256 FROM previews WHERE id=? AND user=?', (pv_id, s['sub'])).fetchone())
            if not pv:
                raise HTTPErr(404, '미리보기를 찾을 수 없습니다. 미리보기를 다시 만들어 주세요', code='preview_not_found')
            if pv['status'] not in ('ready', 'expired'):
                raise HTTPErr(409, '미리보기가 아직 준비되지 않았습니다', code='preview_not_ready', preview_status=pv['status'])
            if not sha or pv['spec_sha256'] != sha:
                raise HTTPErr(409, '미리보기 뒤에 편집 내용이 바뀌었습니다. 미리보기를 다시 만들어 확인해 주세요', code='preview_mismatch')
            try:
                pmeta = json.loads(pv['meta'] or '{}')
            except ValueError:
                pmeta = {}
            if needs_overlap_ack(pmeta) and ack_o is not True:
                raise HTTPErr(400, '미리보기에 표시된 글자 겹침·넘침을 확인했다는 체크가 필요합니다', code='overlap_unconfirmed',
                              overlaps=len(pmeta.get('overlaps') or []), blocking=len(pmeta.get('blocking') or []))
            pv_rec = json.dumps(preview_record(pmeta, pv['png_sha256']), ensure_ascii=False, sort_keys=True)
        else:
            pv_rec = None
        spec_d = {k: d[k] for k in ('spec_version', 'design_id', 'size', 'edits', 'print', 'terms_version') if k in d}
        spec = json.dumps(spec_d, ensure_ascii=False)
        spec_hash = hashlib.sha256((d['product_id'] + '\n' + json.dumps(spec_d, ensure_ascii=False, sort_keys=True, separators=(',', ':'))).encode()).hexdigest()
        lim = tier_limits(s['tier'])

        def ins(con):
            if CFG['dedup'] > 0:   # 같은 회원·상품·명세를 10분 안에 다시 보내면 기존 작업 (D23)
                r = con.execute("SELECT id,status FROM jobs WHERE user=? AND spec_hash=? AND created>? AND status NOT IN ('failed','hold') "
                                "ORDER BY created DESC LIMIT 1", (s['sub'], spec_hash, now - CFG['dedup'])).fetchone()
                if r:
                    return ('dup', r['id'], r['status'])
            n = con.execute("SELECT COUNT(*) FROM jobs WHERE user=? AND status IN ('queued','rendering') AND COALESCE(reissue_pending,0)=0",
                            (s['sub'],)).fetchone()[0]
            if n >= CFG['max_active']:
                return ('active',)
            mu, du = count_usage(con, s['sub'], now)
            if mu >= lim[0]:
                return ('month', mu)
            if du >= lim[1]:
                return ('day', du)
            for _ in range(5):
                jid = 'DS-%s-%s' % (time.strftime('%Y%m%d', time.gmtime(now + CFG['tz_hours'] * 3600)), secrets.token_hex(6).upper())
                try:
                    con.execute('INSERT INTO jobs(id,user,product_id,spec,status,created,max_dl,spec_hash,tier,spec_sha256,preview_id,'
                                'ack_preview,ack_overlaps,preview_record) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                                (jid, s['sub'], d['product_id'], spec, 'queued', now, CFG['max_dl'], spec_hash, s['tier'], sha, pv_id,
                                 None if ack_p is None else int(ack_p), None if ack_o is None else int(ack_o), pv_rec))
                    break
                except sqlite3.IntegrityError:
                    continue
            else:
                raise RuntimeError('job id collision')
            for a in aids:
                con.execute('INSERT OR IGNORE INTO job_assets(job_id,asset_id,created) VALUES(?,?,?)', (jid, a, now))
                con.execute('UPDATE assets SET delete_after=NULL WHERE id=?', (a,))
            return ('ok', jid, mu + 1, du + 1)
        r = q(ins)
        if r[0] == 'dup':
            return self.send(200, {'id': r[1], 'status': r[2], 'duplicate': True})
        if r[0] == 'active':
            raise HTTPErr(429, '처리 중인 작업이 너무 많습니다 (%d건)' % CFG['max_active'], code='active_limit')
        _, _, nday, nmonth = period_starts(now)
        if r[0] == 'month':
            raise HTTPErr(429, '이번 달 발급 한도(%d건)를 모두 썼습니다' % lim[0], headers=[('Retry-After', str(int(nmonth - now) + 1))],
                          code='month_limit', limit=lim[0], used=r[1])
        if r[0] == 'day':
            raise HTTPErr(429, '오늘 발급 한도(%d건)를 모두 썼습니다' % lim[1], headers=[('Retry-After', str(int(nday - now) + 1))],
                          code='day_limit', limit=lim[1], used=r[1])
        return self.send(201, {'id': r[1], 'status': 'queued', 'month_left': max(0, lim[0] - r[2]), 'day_left': max(0, lim[1] - r[3])})

    # ---- 인쇄 결과 미리보기 (A40, D30). 발급 한도(D23)에 세지 않고 따로: 회원·IP 분당, 동시 진행, 하루 건수
    def create_preview(self):
        """POST /api/previews 명세 v1(발급과 같은 항목) -> 202 {"id","status":"queued"} / 같은 명세가 진행 중이거나 준비돼 있으면 200 {"reused":true}.
        로그인·등급·명세·그림 검사는 발급과 같다(등급은 DS_PREVIEW_TIERS). 같은 상품의 앞선 대기·처리 중 미리보기는 버린다(편집을 고쳐 다시 요청)."""
        s = self.need_member()
        self.rate('pvip:' + self.client_ip(), CFG['rate_preview_ip'], '미리보기 요청')
        self.rate('pv:' + s['sub'], CFG['rate_preview'], '미리보기 요청')
        now = time.time()
        self.check_issue_tier(s, now, CFG['preview_tiers'], '인쇄 결과 미리보기는')
        if _ds_spec is None or CFG.get('render_cfg') is None:
            raise HTTPErr(503, '미리보기를 쓸 수 없는 서버 설정입니다', code='preview_unavailable')
        d = self.json_body()
        for k in ('preview_id', 'ack_preview', 'ack_overlaps'):
            d.pop(k, None)                 # 편집기가 발급과 같은 본문을 보내도 되게
        norm, _ = self.member_spec(s, d)
        sha = spec_sha256(norm)
        spec_d = {k: d[k] for k in ('spec_version', 'design_id', 'size', 'edits', 'print') if k in d}
        spec = json.dumps(spec_d, ensure_ascii=False)
        pid, sub = d['product_id'], s['sub']
        dmax = preview_day_limit(s['tier'])

        def ins(con):
            r = con.execute("SELECT id,status FROM previews WHERE user=? AND spec_sha256=? AND (status IN ('queued','rendering') "
                            "OR (status='ready' AND expires>?)) ORDER BY created DESC LIMIT 1", (sub, sha, now)).fetchone()
            if r:
                return ('reuse', r['id'], r['status'])
            if dmax:
                n = preview_day_used(con, sub, now)
                if n >= dmax:
                    return ('day', n)
            # 같은 상품의 대기·처리 중 미리보기는 새 요청으로 바뀌므로 동시 진행 수에서 뺀다(아래에서 버림)
            n = con.execute("SELECT COUNT(*) FROM previews WHERE user=? AND status IN ('queued','rendering') AND product_id<>?",
                            (sub, pid)).fetchone()[0]
            if n >= CFG['preview_max_active']:
                return ('active', n)
            con.execute("UPDATE previews SET status='superseded', claimed=NULL, finished=? WHERE user=? AND product_id=? "
                        "AND status IN ('queued','rendering')", (now, sub, pid))
            day = time.strftime('%Y%m%d', time.gmtime(now + CFG['tz_hours'] * 3600))
            for _ in range(5):
                vid = 'PV-%s-%s' % (day, secrets.token_hex(6).upper())
                try:
                    con.execute("INSERT INTO previews(id,user,product_id,spec,spec_sha256,status,created) VALUES(?,?,?,?,?,'queued',?)",
                                (vid, sub, pid, spec, sha, now))
                    break
                except sqlite3.IntegrityError:
                    continue
            else:
                raise RuntimeError('preview id collision')
            return ('ok', vid, preview_day_used(con, sub, now))
        r = q(ins)
        if r[0] == 'reuse':
            return self.send(200, {'id': r[1], 'status': r[2], 'reused': True, 'spec_sha256': sha,
                                   'poll_after_sec': CFG['preview_poll'] if r[2] != 'ready' else None})
        if r[0] == 'day':
            nday = period_starts(now)[2]
            raise HTTPErr(429, '오늘 만들 수 있는 미리보기 수(%d건)를 모두 썼습니다' % dmax,
                          headers=[('Retry-After', str(int(nday - now) + 1))], code='preview_day_limit', limit=dmax)
        if r[0] == 'active':
            raise HTTPErr(429, '만들고 있는 미리보기가 너무 많습니다 (%d건). 끝난 뒤 다시 요청해 주세요' % CFG['preview_max_active'],
                          headers=[('Retry-After', str(CFG['preview_poll']))], code='preview_active_limit')
        out = {'id': r[1], 'status': 'queued', 'reused': False, 'spec_sha256': sha, 'poll_after_sec': CFG['preview_poll']}
        if dmax:
            out['day_left'] = max(0, dmax - r[2])
        return self.send(202, out, headers=[('Retry-After', str(CFG['preview_poll']))])

    def own_preview(self, vid, s):
        if not isinstance(vid, str) or not PV_ID_RE.match(vid):
            return None
        return q(lambda con: con.execute('SELECT * FROM previews WHERE id=? AND user=?', (vid, s['sub'])).fetchone())

    def preview_get(self, p):
        """GET /api/previews/<id> (상태·정보), GET /api/previews/<id>/png (그림). 본인 것만, 남의 번호·없는 번호는 같은 404"""
        s = self.need_member()
        if len(p) == 4 and p[3] != 'png':
            raise HTTPErr(404, '없는 주소')
        r = self.own_preview(p[2], s)
        if not r:
            raise HTTPErr(404, '미리보기를 찾을 수 없습니다', code='not_found')
        now = time.time()
        st = r['status']
        if st == 'ready' and (not r['expires'] or r['expires'] <= now):
            st = 'expired'
        if len(p) == 4:
            if st != 'ready' or not r['file']:
                raise HTTPErr(410 if st == 'expired' else 404, '미리보기 그림이 없습니다' + (' (보관 시간이 지났습니다)' if st == 'expired' else ''),
                              code='expired' if st == 'expired' else 'not_ready')
            left = max(1, int(r['expires'] - now))
            return self.send_file(r['file'], previews_dir(), [
                ('Content-Type', 'image/png'), ('Cache-Control', 'private, max-age=%d' % min(left, 600)),
                ('Content-Disposition', 'inline; filename="preview.png"'), ('Content-Security-Policy', "default-src 'none'; sandbox"),
                ('X-Content-SHA256', r['png_sha256'] or ''), ('Referrer-Policy', 'no-referrer')])
        out = {'id': r['id'], 'product_id': r['product_id'], 'status': st, 'created': r['created'], 'spec_sha256': r['spec_sha256']}
        wait = None
        if st in ('queued', 'rendering'):
            wait = CFG['preview_poll']
            if st == 'queued':
                out['ahead'] = q(lambda con: con.execute("SELECT COUNT(*) FROM previews WHERE status='queued' AND created<?",
                                                         (r['created'],)).fetchone()[0])
        if st == 'failed':
            out['error'] = r['error'] or '미리보기를 만들지 못했습니다'
        if st == 'superseded':
            out['error'] = '새 미리보기 요청으로 바뀌었습니다'
        if st in ('ready', 'expired'):
            try:
                meta = json.loads(r['meta'] or '{}')
            except ValueError:
                meta = {}
            for k in ('png_w', 'png_h', 'dpi', 'page_mm', 'out_trim_mm', 'trim_px', 'fields', 'overlaps', 'blocking', 'warnings', 'render_version'):
                out[k] = meta.get(k)
            out['needs_ack_overlaps'] = needs_overlap_ack(meta)
            out['expires'] = r['expires']
            out['expires_at'] = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['expires'])) if r['expires'] else None
            out['png_url'] = '/api/previews/%s/png' % r['id'] if st == 'ready' else None
        out['poll_after_sec'] = wait
        return self.send(200, out, headers=[('Retry-After', str(wait))] if wait else ())

    def own_job(self, jid, s):
        if not ID_RE.match(jid):
            return None
        r = q(lambda con: con.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone())
        return r if r and r['user'] == s['sub'] else None

    def reissue_left(self, r, now):
        issued = r['issued'] or r['finished']
        if r['compacted'] or not issued or now - issued > CFG['reissue_days'] * 86400:
            return 0
        return max(0, CFG['reissue_free'] - (r['reissue'] or 0))

    def job_status(self, jid):
        s = self.need_member()
        r = self.own_job(jid, s)
        if not r:
            raise HTTPErr(404, '작업을 찾을 수 없습니다')
        st = r['status']
        now = time.time()
        if st in ('ready', 'downloaded') and r['expires'] and r['expires'] < now:
            st = 'expired'
        out = {'id': r['id'], 'issue_id': display_id(r), 'status': st, 'downloads': r['downloads'], 'max_downloads': r['max_dl'],
               'error': r['error'], 'reissue': r['reissue'] or 0, 'reissue_pending': bool(r['reissue_pending'])}
        if st in ('ready', 'downloaded'):
            out['expires'] = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['expires']))
            out['download_url'] = '/d/' + make_link(r['id'], r['expires'], r['reissue'] or 0)
        if st in ('ready', 'downloaded', 'expired'):
            out['reissue_left'] = self.reissue_left(r, now)
        ahead = 0
        if st in ('queued', 'reissue_queued'):   # 작업기는 두 상태를 접수 순서(created)로 가져간다
            ahead = q(lambda con: con.execute("SELECT COUNT(*) FROM jobs WHERE status IN ('queued','reissue_queued') AND created<?",
                                              (r['created'],)).fetchone()[0])
            out['ahead'] = ahead
        # 조회 간격 힌트: 편집기는 고정 5초 대신 이 값(또는 Retry-After)을 따른다. 끝난 상태면 None(더 조회하지 않음)
        wait = poll_after(st, ahead)
        out['poll_after_sec'] = wait
        return self.send(200, out, headers=[('Retry-After', str(wait))] if wait else ())

    # ---- 편집기 템플릿 (A24, docs/notes/wave2-E.md 계약). 회원이 보낸 값은 경로가 되지 않는다:
    #      상품 번호 -> 공개 카탈로그의 layers_id(형식 검사) -> DS_TEMPLATE_DIR/layers/<id>.json, assets/<id>/<파일>, preview/<id>.png
    def template_entry(self, pid):
        """-> (상품 번호, layers_id). 기능이 꺼져 있거나 없는 상품이면 404."""
        cat, tdir = CFG.get('catalog'), CFG.get('template_dir')
        if not cat or not tdir or not isinstance(pid, str) or not TPL_PID_RE.match(pid) or '..' in pid:
            raise HTTPErr(404, '템플릿을 찾을 수 없습니다', code='not_found')
        item = cat.get(pid)
        lid = item.get('layers_id') if isinstance(item, dict) else None
        if not isinstance(lid, str) or not LAYERS_ID_RE.match(lid):
            raise HTTPErr(404, '템플릿을 찾을 수 없습니다', code='not_found')
        return item, lid

    def template_file(self, *parts):
        """DS_TEMPLATE_DIR 아래의 일반 파일 경로. 링크(심볼릭)를 거치거나 밖으로 나가면 None."""
        root = os.path.realpath(CFG['template_dir'])
        want = os.path.join(root, *parts)
        rp = os.path.realpath(want)
        if rp != os.path.normpath(want) or not rp.startswith(root + os.sep) or not os.path.isfile(rp):
            return None
        return rp

    def template_routes(self, m, p):
        if m != 'GET' or len(p) < 3:
            raise HTTPErr(404, '없는 주소')
        pid = p[2]
        if len(p) == 4 and p[3] == 'preview':       # 공개: 작은 미리보기 한 장 (비로그인 안내 화면용)
            item, lid = self.template_entry(pid)
            if item.get('template') == 'pending':     # D35: 승인 전 상품은 파일이 웹서버에 남아 있어도 주지 않음(없는 상품과 같은 응답)
                raise HTTPErr(404, '템플릿을 찾을 수 없습니다', code='not_found')
            fp = self.template_file('preview', lid + '.png')
            if not fp:
                raise HTTPErr(404, '미리보기가 없습니다', code='not_found')
            return self.send_file(fp, CFG['template_dir'], [('Content-Type', 'image/png'), ('Cache-Control', 'public, max-age=3600'),
                                                             ('Content-Security-Policy', "default-src 'none'; sandbox")])
        if len(p) >= 4 and p[3] == 'assets':
            return self.template_asset(pid, p[4:])
        if len(p) != 3:
            raise HTTPErr(404, '없는 주소')
        s = self.need_member()
        item, lid = self.template_entry(pid)
        self.rate('tpl:' + s['sub'], CFG['rate_template'], '템플릿 요청')
        if item.get('template') == 'pending':
            # D31: 운영자가 승인하지 않은 템플릿은 템플릿 모드로 열리지 않는다("준비 중"). 편집 칸(글자·그림)·레이어 없이 알리고,
            # 레이어를 주지 않으므로 하루 템플릿 수에도 세지 않는다(그 템플릿의 그림도 계속 404)
            # D35 5번(A45): 다음에 승인할 상품을 고르는 자료로 상품·날짜별 조회 수만 센다(회원 번호는 남기지 않음)
            pending_view(pid, s['sub'])
            return self.send(200, {'product_id': pid, 'template': 'pending', 'status': 'pending', 'message': '편집 준비 중인 상품입니다',
                                   'trim_mm': item.get('trim_mm'), 'category': item.get('category'),
                                   'editable': {'texts': [], 'images': []}, 'text_fields': {}, 'layers': []})
        now = time.time()
        day0 = period_starts(now)[0]

        def view(con):    # 하루에 열 수 있는 서로 다른 템플릿 수 (대량 수집 방지, PLAN 6절 보안 4)
            if con.execute('SELECT 1 FROM template_views WHERE sub=? AND day=? AND pid=?', (s['sub'], day0, pid)).fetchone():
                return True
            if CFG['template_day_max'] and con.execute('SELECT COUNT(*) FROM template_views WHERE sub=? AND day=?', (s['sub'], day0)).fetchone()[0] >= CFG['template_day_max']:
                return False
            con.execute('INSERT INTO template_views(sub,day,pid) VALUES(?,?,?)', (s['sub'], day0, pid))
            return True
        if not q(view):
            raise HTTPErr(429, '오늘 열 수 있는 템플릿 수(%d개)를 넘었습니다. 내일 다시 시도해 주세요' % CFG['template_day_max'],
                          headers=[('Retry-After', str(int(period_starts(now)[2] - now) + 1))], code='template_day_limit')
        fp = self.template_file('layers', lid + '.json')
        if not fp:
            raise HTTPErr(404, '템플릿을 찾을 수 없습니다', code='not_found')
        if os.path.getsize(fp) > CFG['template_max_bytes']:
            raise HTTPErr(404, '템플릿을 찾을 수 없습니다', code='not_found')
        try:
            with open(fp, encoding='utf8') as fh:
                data = strict_json(fh.read())
        except (OSError, ValueError):
            raise HTTPErr(404, '템플릿을 찾을 수 없습니다', code='not_found')
        if not isinstance(data, dict) or not isinstance(data.get('layers'), list):
            raise HTTPErr(404, '템플릿을 찾을 수 없습니다', code='not_found')
        layers = []
        for l in data['layers'][:2000]:
            if not isinstance(l, dict):
                continue
            l = dict(l)
            if 'src' in l:     # 그림은 이 서버의 assets/<파일> 상대 주소만. 그 밖(데이터·외부 주소, 다른 폴더)은 버림
                src = l['src'] if isinstance(l['src'], str) else ''
                parts = src.split('/')
                if len(parts) == 3 and parts[0] == 'assets' and parts[1] == lid and TPL_FILE_RE.match(parts[2]):
                    l['src'] = 'assets/' + parts[2]
                elif len(parts) == 2 and parts[0] == 'assets' and TPL_FILE_RE.match(parts[1]):
                    l['src'] = src
                else:
                    del l['src']
            layers.append(l)
        ed = item.get('editable') if isinstance(item.get('editable'), dict) else {}
        texts = [t for t in (ed.get('texts') or []) if isinstance(t, str)]
        out = {'product_id': pid, 'w': data.get('w'), 'h': data.get('h'), 'trim_mm': item.get('trim_mm'), 'category': item.get('category'),
               'sizes_mm': item.get('sizes_mm'), 'bleed_default_mm': item.get('bleed_default_mm'),
               'editable': {'texts': texts, 'images': ed.get('images') or []}, 'layers': layers,
               'font_substituted': (data.get('font_substituted') is True) or (item.get('font_substituted') is True),
               # make_catalog --editable(승인제)일 때: "approved", 칸별 정렬·글자 수 한도. 승인제가 아니면 None·빈 값
               'template': 'approved' if item.get('template') == 'approved' else None,
               'status': 'ready', 'text_fields': public_text_fields(item, texts)}
        return self.send(200, out)

    def template_asset(self, pid, rest):
        """GET /api/templates/<상품>/assets/<파일> (또는 assets/<layers_id>/<파일>). 회원만, 오늘(또는 어제) 그 템플릿을 연 회원만."""
        s = self.member()
        if not s:
            self.rate('ip:' + self.client_ip(), CFG['rate_ip'])
            raise HTTPErr(401, '로그인이 필요합니다', code='login_required')
        self.rate('tpa:' + s['sub'], CFG['rate_template_asset'], '템플릿 그림 요청')
        item, lid = self.template_entry(pid)
        if item.get('template') == 'pending':         # D35: 승인을 취소한 상품은 전에 연 회원에게도 그림을 주지 않음
            raise HTTPErr(404, '없습니다', code='not_found')
        if len(rest) == 2 and rest[0] == lid:
            rest = rest[1:]
        if len(rest) != 1 or not TPL_FILE_RE.match(rest[0]):
            raise HTTPErr(404, '없습니다', code='not_found')
        day0 = period_starts(time.time())[0]
        if not q(lambda con: con.execute('SELECT 1 FROM template_views WHERE sub=? AND pid=? AND day>=?', (s['sub'], pid, day0 - 86400)).fetchone()):
            raise HTTPErr(404, '없습니다', code='not_found')        # 템플릿을 열지 않고 그림만 긁어 가는 요청
        fp = self.template_file('assets', lid, rest[0])
        if not fp:
            raise HTTPErr(404, '없습니다', code='not_found')
        ct = 'image/png' if rest[0].endswith('.png') else 'image/jpeg'
        return self.send_file(fp, CFG['template_dir'], [('Content-Type', ct), ('Cache-Control', 'private, max-age=3600'),
                                                         ('Content-Security-Policy', "default-src 'none'; sandbox")])

    # ---- 사이트 안 알림 (A29, D21 ①: 내 작업함)
    def notification_routes(self, m, p):
        s = self.need_member()
        if m == 'GET' and p == ['api', 'notifications']:
            rows = q(lambda con: con.execute("SELECT id,kind,job_id,payload,created,seen FROM outbox WHERE audience='member' AND sub=? "
                                             'ORDER BY id DESC LIMIT 50', (s['sub'],)).fetchall())
            items = []
            for r in rows:
                try:
                    pl = json.loads(r['payload'] or '{}')
                except ValueError:
                    pl = {}
                items.append({'id': r['id'], 'kind': r['kind'], 'job_id': r['job_id'], 'issue_id': pl.get('issue_id'),
                              'title': ds_notify.SITE_TITLES.get(r['kind'], ''), 'created': r['created'], 'seen': bool(r['seen'])})
            return self.send(200, {'items': items, 'unseen': sum(1 for i in items if not i['seen'])})
        if m == 'POST' and p == ['api', 'notifications', 'seen']:
            d = self.json_body()
            upto = d.get('upto')
            if set(d) - {'upto'} or isinstance(upto, bool) or not isinstance(upto, int) or upto < 0:
                raise HTTPErr(400, '형식 오류 (upto: 알림 번호)')
            n = q(lambda con: con.execute("UPDATE outbox SET seen=1 WHERE audience='member' AND sub=? AND id<=? AND seen=0",
                                          (s['sub'], upto)).rowcount)
            return self.send(200, {'ok': True, 'marked': n})
        raise HTTPErr(404, '없는 주소')

    # ---- 재발급 (D09)
    def do_reissue(self, s, jid):
        """-> (상태코드, 응답 dict)"""
        self.rate('i:' + s['sub'], CFG['rate_issue'], '발급 요청')
        now = time.time()

        def run(con):
            r = con.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone()
            if not r or r['user'] != s['sub']:
                return (404, None)
            st = r['status']
            if st in ('ready', 'downloaded') and r['expires'] and now <= r['expires'] and r['downloads'] < r['max_dl']:
                return (409, 'still_valid')
            if st not in ('ready', 'downloaded', 'expired'):
                return (409, 'reissuing' if st == 'reissue_queued' or r['reissue_pending'] else 'not_issued')
            if self.reissue_left(r, now) <= 0:
                return (409, 'new_issue')
            con.execute("UPDATE jobs SET status='reissue_queued', file=NULL, reissue_pending=1, claimed=NULL, error=NULL, claims=0, "
                        "reissue_req=COALESCE(reissue_req,0)+1 WHERE id=?", (jid,))
            return (202, r['file'], (r['reissue'] or 0) + 1)
        res = q(run)
        if res[0] == 404:
            raise HTTPErr(404, '작업을 찾을 수 없습니다')
        if res[0] == 409:
            msg = {'still_valid': '지금 링크로 아직 받을 수 있습니다',
                   'reissuing': '이미 재발급을 준비하고 있습니다',
                   'not_issued': '발급이 끝난 작업만 재발급할 수 있습니다',
                   'new_issue': '무료 재발급 기간(%d일) 또는 횟수(%d회)가 지났습니다. 새 발급으로 진행해 주세요' % (CFG['reissue_days'], CFG['reissue_free'])}[res[1]]
            return 409, {'error': msg, 'code': res[1]}
        remove_file(res[1])
        return 202, {'id': jid, 'status': 'reissue_queued', 'reissue': res[2], 'issue_id': '%s-R%d' % (jid, res[2])}

    def api_reissue(self, jid):
        s = self.need_member()
        if not ID_RE.match(jid):
            raise HTTPErr(404, '작업을 찾을 수 없습니다')
        code, out = self.do_reissue(s, jid)
        return self.send(code, out)

    # ---- 다운로드 확인 화면 (A16, D08)
    def reissue_form(self, tok, s):
        if s.get('via') != 'cookie':
            return '<form method="post" action="/d/%s/reissue"><button type="submit">재발급 요청</button></form>' % esc(tok)
        return ('<form method="post" action="/d/%s/reissue"><input type="hidden" name="csrf" value="%s">'
                '<button type="submit">재발급 요청</button></form>' % (esc(tok), esc(csrf_for(s))))

    def d_context(self, tok):
        t = parse_link(tok)
        if not t:
            self.d_fail(self.member())
            raise HTTPErr(403, '유효하지 않은 링크입니다. 작업 상태 화면에서 링크를 다시 받아 주세요')
        s = self.member()
        if not s:
            act = '<p><a href="%s">위즈홈에서 로그인하기</a></p>' % esc(CFG['login_url']) if CFG['login_url'] else ''
            raise HTTPErr(401, '파일을 받으려면 로그인이 필요합니다. 위즈홈에 로그인한 뒤 "디스로 편집"으로 다시 들어와 이 링크를 열어 주세요',
                          html_action=act)
        r = self.own_job(t[0], s)
        if not r:
            self.d_fail(s)      # 서명은 맞지만 남의 링크(받은 링크를 다른 회원이 엶): 같은 실패로 센다
            raise HTTPErr(403, '본인이 발급한 파일만 받을 수 있습니다')
        return s, r, t

    def d_state_error(self, state, tok, s, r):
        if state == 'expired':
            act = self.reissue_form(tok, s)
            if r['error']:
                act = '<p class="note">마지막 재발급 오류: %s</p>' % esc(r['error'][:300]) + act
            raise HTTPErr(410, '다운로드 기간이 지났습니다. 발급 후 %d일 안이면 무료로 %d회까지 재발급할 수 있습니다' % (CFG['reissue_days'], CFG['reissue_free']),
                          html_action=act)
        if state == 'used_up':
            raise HTTPErr(429, '다운로드 횟수(%d회)를 모두 사용했습니다' % r['max_dl'], html_action=self.reissue_form(tok, s))
        if state == 'reissuing':
            raise HTTPErr(409, '재발급을 준비하고 있습니다. 준비되면 작업 상태 화면에 새 링크가 나옵니다')
        if state == 'pending':
            raise HTTPErr(409, '아직 파일을 만들고 있습니다. 잠시 뒤 다시 열어 주세요')
        raise HTTPErr(404, '받을 수 있는 파일이 없습니다')

    def d_entry(self, m, p):
        """다운로드 확인 화면·다운로드·화면의 재발급 단추(/d/…)의 속도 제한 (wave7).
        로그인 회원은 일반 IP 한도(분당 60, 같은 사무실 회원이 나눠 씀) 대신 회원별 DS_RATE_DOWNLOAD_PER_MIN
        + 넓은 IP 상한 DS_RATE_DOWNLOAD_IP_PER_MIN으로 센다. 비로그인은 전처럼 일반 IP 한도(어차피 401).
        링크 대입 방어: 서명이 틀린 링크·남의 작업 링크는 실패 통(IP별 DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN, 회원별
        DS_RATE_DOWNLOAD_FAIL_PER_MIN)에 세고, 실패 통이 비면 링크를 보기도 전에 429. 서명·로그인·본인·횟수 확인은 그대로."""
        ip, s = self.client_ip(), self.member()
        wait = max(RATE.peek('dfip:' + ip, CFG['rate_download_fail_ip']),
                   RATE.peek('dfm:' + s['sub'], CFG['rate_download_fail']) if s else 0)
        if wait:
            self._limit = 'dfail'
            raise HTTPErr(429, '잘못된 링크 요청이 너무 많습니다. %d초 뒤에 다시 시도하세요' % wait, headers=[('Retry-After', str(wait))],
                          code='rate_limited', retry_after=wait)
        if s:
            self.rate('dip:' + ip, CFG['rate_download_ip'], '다운로드 요청')
            self.rate('dm:' + s['sub'], CFG['rate_download'], '다운로드 요청')
        else:
            self.rate('ip:' + ip, CFG['rate_ip'])
        return self.d_routes(m, p)

    def d_fail(self, s):
        """틀린 링크 시도 1번을 실패 통에 센다(토큰을 쓰고, 다음 요청부터 d_entry가 미리 봄)."""
        RATE.hit('dfip:' + self.client_ip(), CFG['rate_download_fail_ip'])
        if s:
            RATE.hit('dfm:' + s['sub'], CFG['rate_download_fail'])

    def d_routes(self, m, p):
        tok = p[1] if len(p) > 1 else ''
        if len(p) == 2 and m == 'GET':
            return self.d_page(tok)
        if len(p) == 2 and m == 'POST':
            return self.d_download(tok)
        if len(p) == 3 and p[2] == 'reissue' and m == 'POST':
            return self.d_reissue(tok)
        raise HTTPErr(404, '없는 주소')

    def d_page(self, tok):
        """확인 화면: 횟수를 바꾸지 않는다 (링크 미리보기 로봇 대비, D08)."""
        s, r, t = self.d_context(tok)
        now = time.time()
        state = link_state(r, t, now)
        if state == 'stale':
            loc = '/d/' + make_link(r['id'], r['expires'], r['reissue'] or 0)
            return self.message_page(302, '새 링크로 이동합니다', '재발급된 새 링크로 이동합니다', '<p><a href="%s">새 링크 열기</a></p>' % esc(loc),
                                     headers=[('Location', loc)])
        if state != 'ok':
            return self.d_state_error(state, tok, s, r)
        body = render('download', issue_id=display_id(r), left=r['max_dl'] - r['downloads'], max=r['max_dl'],
                      expires=fmt_time(r['expires']), checks=checks_html(r['meta']), tok=tok,
                      csrf=csrf_for(s) if s['via'] == 'cookie' else '')
        return self.send_page(200, '인쇄용 PDF 내려받기', body)

    def d_csrf(self, s):
        form = self.form_body()
        if s['via'] == 'cookie' and not csrf_ok(s, form.get('csrf') or self.headers.get('X-CSRF-Token', '')):
            raise HTTPErr(403, '화면이 오래되었습니다. 링크를 다시 열어 주세요')

    def d_reissue(self, tok):
        s, r, t = self.d_context(tok)
        self.d_csrf(s)
        code, out = self.do_reissue(s, r['id'])
        if code == 202:
            return self.message_page(202, '재발급을 요청했습니다', '재발급번호 %s. 준비되면 작업 상태 화면에 새 링크가 나옵니다. 기간과 횟수는 새로 시작합니다' % out['issue_id'])
        return self.message_page(409, '재발급할 수 없습니다', out['error'])

    def d_download(self, tok):
        """POST로만 파일이 나간다. 횟수는 전송이 끝까지 간 경우에만 1 늘린다 (D08)."""
        s, r, t = self.d_context(tok)
        self.d_csrf(s)
        state = link_state(r, t, time.time())
        if state == 'stale':
            raise HTTPErr(410, '지난 링크입니다. 링크를 다시 열어 주세요')
        if state != 'ok':
            return self.d_state_error(state, tok, s, r)
        try:
            f = open(r['file'], 'rb')
        except OSError:
            raise HTTPErr(404, '받을 수 있는 파일이 없습니다')
        with f:
            size = os.fstat(f.fileno()).st_size
            head = [('Content-Type', 'application/pdf'), ('Content-Length', str(size)),
                    ('Content-Disposition', 'attachment; filename="%s.pdf"' % display_id(r)), ('X-Content-SHA256', r['sha256'] or ''),
                    ('Cache-Control', 'no-store'), ('X-Content-Type-Options', 'nosniff'), ('Referrer-Policy', 'no-referrer')]
            jid = r['id']

            def reserve(con):   # 진행 중인 전송도 한도에 넣어(동시 요청으로 넘지 않게) 자리를 잡는다
                x = con.execute('SELECT downloads,max_dl,status,file FROM jobs WHERE id=?', (jid,)).fetchone()
                if not x or x['status'] not in ('ready', 'downloaded') or x['file'] != r['file'] or x['downloads'] + INFLIGHT.get(jid, 0) >= x['max_dl']:
                    return False
                INFLIGHT[jid] = INFLIGHT.get(jid, 0) + 1
                return True
            if not q(reserve):
                raise HTTPErr(429, '다운로드 횟수(%d회)를 모두 사용했습니다' % r['max_dl'], html_action=self.reissue_form(tok, s))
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

    # ---- 파일 보내기 (그림)
    def send_file(self, path, root, headers):
        rp = os.path.realpath(path or '')
        if not rp.startswith(os.path.realpath(root) + os.sep):
            raise HTTPErr(404, '없습니다')
        try:
            f = open(rp, 'rb')
        except OSError:
            raise HTTPErr(404, '없습니다')
        with f:
            size = os.fstat(f.fileno()).st_size
            self.send_response(200)
            for k, v in list(headers) + [('Content-Length', str(size)), ('X-Content-Type-Options', 'nosniff')]:
                self.send_header(k, v)
            self.end_headers(); self._sent = True
            if self.command == 'HEAD':
                return
            for b in iter(lambda: f.read(CHUNK), b''):
                self.wfile.write(b)

    # ---- 회원 그림 (A20)
    def asset_routes(self, m, p):
        s = self.need_member()
        if m == 'POST' and p == ['api', 'assets']:
            return self.upload_asset(s)
        if len(p) < 3 or not ASSET_RE.match(p[2]):
            raise HTTPErr(404, '그림을 찾을 수 없습니다')
        a = q(lambda con: con.execute('SELECT * FROM assets WHERE id=? AND user=?', (p[2], s['sub'])).fetchone())
        if not a:
            raise HTTPErr(404, '그림을 찾을 수 없습니다')   # 남의 그림도 같은 응답
        if m == 'GET' and len(p) == 3:
            return self.send(200, {'asset_id': a['id'], 'w': a['w'], 'h': a['h'], 'format': a['format'], 'mode': a['mode'],
                                   'bytes': a['bytes'], 'preview_url': '/api/assets/%s/preview' % a['id']})
        if m == 'GET' and len(p) == 4 and p[3] == 'preview':
            ext = 'png' if a['preview_type'] == 'image/png' else 'jpg'
            return self.send_file(a['preview_path'], assets_root(), [
                ('Content-Type', a['preview_type']), ('Cache-Control', 'private, max-age=3600'),
                ('Content-Disposition', 'inline; filename="preview.%s"' % ext), ('Content-Security-Policy', "default-src 'none'; sandbox")])
        raise HTTPErr(404, '없는 주소')

    def upload_asset(self, s):
        if CFG['require_rights_ack'] and not q(lambda con: rights_state(con, s['sub']))[0]:
            raise HTTPErr(403, '그림을 올리기 전에 "이 그림을 쓸 권리가 있습니다" 확인이 필요합니다', code='rights_required',
                          terms_version=CFG['rights_terms_version'] or None)
        n = self.content_length(required=True)
        if n > CFG['img_max_bytes']:
            raise HTTPErr(413, '그림 파일은 %dMB 이하만 올릴 수 있습니다' % (CFG['img_max_bytes'] // 1_000_000), code='too_large')
        if n < 8:
            raise HTTPErr(400, '그림 파일이 아닙니다', code='format')
        if q(lambda con: asset_usage(con, s['sub'])) + n > CFG['asset_quota']:
            raise HTTPErr(413, '그림 저장 공간(%dMB)을 모두 썼습니다. 쓰지 않는 디자인을 지워 주세요' % (CFG['asset_quota'] // 1_000_000), code='quota')
        tmpd = os.path.join(assets_root(), 'tmp')
        os.makedirs(tmpd, exist_ok=True)
        mdir = member_dir(s['sub'])
        os.makedirs(mdir, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=tmpd, suffix='.up')   # 이름은 서버가 정한다. 회원 파일 이름은 받지도 쓰지도 않음
        aid = 'A' + secrets.token_hex(12).upper()
        outs = []
        try:
            with os.fdopen(fd, 'wb') as f:      # 흘려 받기(1MB 단위, 메모리에 통째로 올리지 않음)
                head = b''
                for b in self.read_chunks(n):
                    if len(head) < 8:
                        head += b[:8 - len(head)]
                        if len(head) >= 8 and not (head.startswith(PNG_MAGIC) or head.startswith(JPEG_MAGIC)):
                            raise HTTPErr(415, 'JPEG, PNG 그림만 올릴 수 있습니다', code='format')
                    f.write(b)
            if not DECODE_SEM.acquire(timeout=30):
                raise HTTPErr(503, '그림 처리가 밀려 있습니다. 잠시 뒤 다시 시도하세요', headers=[('Retry-After', '10')])
            try:
                info = reencode_image(tmp, mdir, aid)
            finally:
                DECODE_SEM.release()
            outs = [info['print_path'], info['preview_path']]
            total = info['print_bytes'] + info['preview_bytes']
            now = time.time()

            def ins(con):
                if asset_usage(con, s['sub']) + total > CFG['asset_quota']:
                    return False
                con.execute('INSERT INTO assets(id,user,format,w,h,mode,bytes,preview_bytes,sha256,print_path,preview_path,preview_type,created,delete_after) '
                            'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                            (aid, s['sub'], info['format'], info['w'], info['h'], info['mode'], info['print_bytes'], info['preview_bytes'],
                             info['sha256'], info['print_path'], info['preview_path'], info['preview_type'], now,
                             now + CFG['asset_grace_days'] * 86400))   # 어느 디자인에도 쓰이지 않으면 30일 뒤 삭제
                return True
            if not q(ins):
                raise HTTPErr(413, '그림 저장 공간(%dMB)을 모두 썼습니다' % (CFG['asset_quota'] // 1_000_000), code='quota')
            outs = []
            return self.send(201, {'asset_id': aid, 'w': info['w'], 'h': info['h'], 'format': info['format'], 'mode': info['mode'],
                                   'bytes': info['print_bytes'], 'preview_url': '/api/assets/%s/preview' % aid})
        finally:
            try: os.remove(tmp)
            except OSError: pass
            for o in outs:
                remove_under(assets_root(), o)

    # ---- 디자인 (A22)
    def design_body(self):
        n = self.content_length()
        if n > CFG['design_max_bytes'] + 8192:
            raise HTTPErr(413, '디자인이 너무 큽니다 (%dMB 이하)' % (CFG['design_max_bytes'] // 1_000_000), code='too_large')
        raw = b''.join(self.read_chunks(n))
        try:
            d = strict_json(raw or b'{}')
        except Exception:
            raise HTTPErr(400, 'JSON 형식 오류')
        if not isinstance(d, dict) or set(d) - {'name', 'doc', 'rev', 'force'}:
            raise HTTPErr(400, '형식 오류 (name, doc, rev, force)')
        return d

    def pack_doc(self, doc):
        err = valid_doc(doc)
        if err:
            raise HTTPErr(400, err, code='doc')
        text = json.dumps(doc, ensure_ascii=False, separators=(',', ':'))
        size = len(text.encode())
        if size > CFG['design_max_bytes']:
            raise HTTPErr(413, '디자인이 너무 큽니다 (%dMB 이하)' % (CFG['design_max_bytes'] // 1_000_000), code='too_large')
        n_assets = len(set(ASSET_SCAN_RE.findall(text)))
        if n_assets > CFG['design_max_assets']:
            raise HTTPErr(400, '디자인 하나에 그림은 %d장까지입니다' % CFG['design_max_assets'], code='too_many_assets')
        return text, zlib.compress(text.encode(), 6), size

    def design_routes(self, m, p):
        s = self.need_member()
        sub = s['sub']
        if p == ['api', 'designs']:
            if m == 'GET':
                rows = q(lambda con: con.execute('SELECT id,name,rev,created,updated,size,product_id,mode FROM designs WHERE user=? ORDER BY updated DESC',
                                                 (sub,)).fetchall())
                return self.send(200, {'designs': [dict(r) for r in rows], 'limit': CFG['design_max']})
            if m == 'POST':
                d = self.design_body()
                name = valid_name(d.get('name'), '제목 없음')
                text, body, size = self.pack_doc(d.get('doc'))
                now = time.time()
                did = 'D' + secrets.token_hex(12).upper()

                def ins(con):
                    if con.execute('SELECT COUNT(*) FROM designs WHERE user=?', (sub,)).fetchone()[0] >= CFG['design_max']:
                        return False
                    con.execute('INSERT INTO designs(id,user,name,rev,created,updated,body,size,product_id,mode) VALUES(?,?,?,?,?,?,?,?,?,?)',
                                (did, sub, name, 1, now, now, body, size, d['doc'].get('product_id'), d['doc']['mode']))
                    add_auto_version(con, did, 1, now, body, size)
                    add_asset_refs(con, sub, did, text)
                    return True
                if not q(ins):
                    raise HTTPErr(409, '디자인은 %d개까지 저장할 수 있습니다' % CFG['design_max'], code='design_limit')
                return self.send(201, {'id': did, 'rev': 1, 'updated': now, 'name': name})
            raise HTTPErr(404, '없는 주소')
        if len(p) < 3 or not DESIGN_ID_RE.match(p[2]):
            raise HTTPErr(404, '디자인을 찾을 수 없습니다')
        did = p[2]
        own = q(lambda con: con.execute('SELECT id,name,rev,updated,body FROM designs WHERE id=? AND user=?', (did, sub)).fetchone())
        if not own:
            raise HTTPErr(404, '디자인을 찾을 수 없습니다')   # 남의 디자인도 같은 응답
        rest = p[3:]
        if not rest:
            if m == 'GET':
                return self.send(200, {'id': did, 'name': own['name'], 'rev': own['rev'], 'updated': own['updated'],
                                       'doc': json.loads(zlib.decompress(own['body']))})
            if m == 'PUT':
                return self.design_put(s, did)
            if m == 'DELETE':
                return self.design_delete(s, did)
            raise HTTPErr(404, '없는 주소')
        if rest == ['versions']:
            if m == 'GET':
                rows = q(lambda con: con.execute('SELECT v,kind,name,rev,created,size FROM design_versions WHERE design_id=? ORDER BY v DESC', (did,)).fetchall())
                return self.send(200, {'versions': [dict(r) for r in rows], 'named_limit': CFG['design_named_max'], 'auto_limit': CFG['design_auto_keep']})
            if m == 'POST':
                d = self.json_body()
                if set(d) - {'name'}:
                    raise HTTPErr(400, '형식 오류 (name)')
                now = time.time()

                def snap(con):
                    n = con.execute("SELECT COUNT(*) FROM design_versions WHERE design_id=? AND kind='named'", (did,)).fetchone()[0]
                    if n >= CFG['design_named_max']:
                        return None
                    name = valid_name(d.get('name'), '버전 %d' % (n + 1))
                    cur = con.execute('SELECT rev,body,size FROM designs WHERE id=?', (did,)).fetchone()
                    c = con.execute('INSERT INTO design_versions(design_id,kind,name,rev,created,body,size) VALUES(?,?,?,?,?,?,?)',
                                    (did, 'named', name, cur['rev'], now, cur['body'], cur['size']))
                    return c.lastrowid, name, cur['rev']
                r = q(snap)
                if not r:
                    raise HTTPErr(400, '이름 붙인 버전은 %d개까지입니다. 지난 버전을 지워 주세요' % CFG['design_named_max'], code='version_limit')
                return self.send(201, {'v': r[0], 'name': r[1], 'rev': r[2], 'created': now})
            raise HTTPErr(404, '없는 주소')
        if len(rest) in (2, 3) and rest[0] == 'versions' and DIGITS_RE.match(rest[1]):
            v = int(rest[1])
            ver = q(lambda con: con.execute('SELECT * FROM design_versions WHERE v=? AND design_id=?', (v, did)).fetchone())
            if not ver:
                raise HTTPErr(404, '버전을 찾을 수 없습니다')
            if len(rest) == 2 and m == 'GET':
                return self.send(200, {'v': v, 'kind': ver['kind'], 'name': ver['name'], 'rev': ver['rev'], 'created': ver['created'],
                                       'doc': json.loads(zlib.decompress(ver['body']))})
            if len(rest) == 2 and m == 'DELETE':
                if ver['kind'] != 'named':
                    raise HTTPErr(400, '자동 저장 사본은 지울 수 없습니다')
                q(lambda con: con.execute('DELETE FROM design_versions WHERE v=? AND design_id=?', (v, did)))
                return self.send(200, {'ok': True})
            if len(rest) == 3 and rest[2] == 'restore' and m == 'POST':
                now = time.time()

                def restore(con):
                    cur = con.execute('SELECT rev FROM designs WHERE id=?', (did,)).fetchone()
                    rev = cur['rev'] + 1
                    con.execute('UPDATE designs SET body=?, size=?, rev=?, updated=? WHERE id=?', (ver['body'], ver['size'], rev, now, did))
                    add_auto_version(con, did, rev, now, ver['body'], ver['size'])
                    return rev
                rev = q(restore)
                return self.send(200, {'id': did, 'rev': rev, 'updated': now, 'restored_from': v})
        raise HTTPErr(404, '없는 주소')

    def design_put(self, s, did):
        d = self.design_body()
        if 'doc' not in d and 'name' not in d:
            raise HTTPErr(400, 'doc 또는 name이 필요합니다')
        force = d.get('force') is True
        if 'force' in d and not isinstance(d['force'], bool):
            raise HTTPErr(400, 'force는 참/거짓')
        rev = d.get('rev')
        if not force and (not isinstance(rev, int) or isinstance(rev, bool)):
            raise HTTPErr(400, 'rev(수정 번호)가 필요합니다', code='rev_required')
        name = valid_name(d['name'], None) if 'name' in d else None
        packed = self.pack_doc(d['doc']) if 'doc' in d else None
        now = time.time()

        def upd(con):
            cur = con.execute('SELECT rev,updated FROM designs WHERE id=? AND user=?', (did, s['sub'])).fetchone()
            if not cur:
                return ('gone',)
            if not force and cur['rev'] != rev:     # 다른 창에서 고침 (D19)
                return ('conflict', cur['rev'], cur['updated'])
            nrev = cur['rev'] + 1
            if packed:
                text, body, size = packed
                con.execute('UPDATE designs SET body=?, size=?, rev=?, updated=?, product_id=?, mode=? WHERE id=?',
                            (body, size, nrev, now, d['doc'].get('product_id'), d['doc']['mode'], did))
                add_auto_version(con, did, nrev, now, body, size)
                add_asset_refs(con, s['sub'], did, text)
            else:
                con.execute('UPDATE designs SET rev=?, updated=? WHERE id=?', (nrev, now, did))
            if name is not None:
                con.execute('UPDATE designs SET name=? WHERE id=?', (name, did))
            return ('ok', nrev)
        r = q(upd)
        if r[0] == 'gone':
            raise HTTPErr(404, '디자인을 찾을 수 없습니다')
        if r[0] == 'conflict':
            raise HTTPErr(409, '다른 곳에서 수정되었습니다. 불러오거나 덮어쓰기를 고르세요', code='conflict', rev=r[1], updated=r[2],
                          updated_at=fmt_time(r[2]))
        return self.send(200, {'id': did, 'rev': r[1], 'updated': now})

    def design_delete(self, s, did):
        now = time.time()

        def run(con):
            aids = [x[0] for x in con.execute('SELECT asset_id FROM asset_refs WHERE design_id=?', (did,))]
            con.execute('DELETE FROM designs WHERE id=? AND user=?', (did, s['sub']))
            con.execute('DELETE FROM design_versions WHERE design_id=?', (did,))
            con.execute('DELETE FROM asset_refs WHERE design_id=?', (did,))
            marked = 0
            for a in aids:      # 이 디자인만 쓰던 그림은 30일 뒤 삭제 예약 (D20)
                if not con.execute('SELECT 1 FROM asset_refs WHERE asset_id=? LIMIT 1', (a,)).fetchone():
                    marked += con.execute('UPDATE assets SET delete_after=? WHERE id=? AND delete_after IS NULL',
                                          (now + CFG['asset_grace_days'] * 86400, a)).rowcount
            return marked
        marked = q(run)
        return self.send(200, {'ok': True, 'assets_scheduled': marked})

    # ---- 관리자 화면 (A30). DS_ADMIN_KEY가 없으면 꺼짐(모든 /admin 주소 404)
    def admin_sign_key(self):
        return hs256(CFG['admin_key'], 'ds-admin-cookie').hex()

    def admin(self):
        """관리자 세션(ds_admin 쿠키)이면 dict, 아니면 None. DS_ADMIN_SUBS가 있으면 지금 회원 세션도 그 목록이어야 한다."""
        if not CFG['admin_key']:
            return None
        v = self.cookies().get('ds_admin')
        if not v:
            return None
        try:
            body, sig = v.split('.')
            if not hmac.compare_digest(hs256(self.admin_sign_key(), 'adm.' + body), b64u_dec(sig)):
                return None
            a = json.loads(b64u_dec(body))
            if not isinstance(a, dict) or not is_num(a.get('exp')) or a['exp'] <= time.time() or not isinstance(a.get('n'), str):
                return None
        except Exception:
            return None
        if CFG['admin_subs']:
            s = self.member()
            if not s or s['sub'] not in CFG['admin_subs'] or s['sub'] != a.get('sub'):
                return None
        return a

    def admin_csrf(self, a):
        return b64u_enc(hs256(self.admin_sign_key(), 'acsrf.' + a['n'])[:24])

    def admin_who(self, a):
        return 'key' + (':' + a['sub'] if a.get('sub') else '')

    def audit(self, who, action, target=''):
        ip = self.client_ip()
        q(lambda con: con.execute('INSERT INTO admin_audit(ts,who,action,target,ip) VALUES(?,?,?,?,?)', (time.time(), who, action, str(target)[:80], ip)))

    def admin_page(self, title, body, code=200, headers=()):
        a = getattr(self, '_admin', None)
        nav = ('<nav><a href="/admin">현황</a><a href="/admin/audit">접근 기록</a>'
               '<form method="post" action="/admin/logout"><input type="hidden" name="csrf" value="%s">'
               '<button class="small" type="submit">나가기</button></form></nav>' % esc(self.admin_csrf(a))) if a else ''
        return self.send_page(code, title, nav + body, headers, layout='admin')

    def admin_form(self):
        form = self.form_body()
        if not hmac.compare_digest(str(form.get('csrf', '')), self.admin_csrf(self._admin)):
            raise HTTPErr(403, '화면이 오래되었습니다. 다시 열어 주세요')
        return form

    def admin_routes(self, m, p):
        if not CFG['admin_key']:
            raise HTTPErr(404, '없는 주소')          # 꺼져 있으면 있는지도 알리지 않는다
        if p == ['admin', 'login']:
            return self.admin_login(m)
        a = self.admin()
        if not a:
            raise HTTPErr(404, '없는 주소')          # 관리자가 아니면 없는 주소와 같은 응답
        self._admin, self._html = a, True
        who = self.admin_who(a)
        if m == 'GET' and p == ['admin']:
            return self.admin_dashboard()
        if m == 'GET' and p == ['admin', 'audit']:
            return self.admin_audit_page()
        if m == 'POST' and p == ['admin', 'logout']:
            self.admin_form()
            self.audit(who, 'logout')
            return self.message_page(200, '나갔습니다', '관리자 화면에서 나갔습니다', headers=[
                ('Set-Cookie', 'ds_admin=; Path=/admin; Max-Age=0; HttpOnly; Secure; SameSite=Strict')])
        if len(p) >= 3 and p[1] == 'jobs' and ID_RE.match(p[2]):
            jid = p[2]
            if m == 'GET' and len(p) == 3:
                self.audit(who, 'view_job', jid)
                return self.admin_job(jid, reveal=False)
            if m == 'POST' and len(p) == 4 and p[3] == 'reveal':
                self.admin_form()
                self.audit(who, 'reveal_edits', jid)          # 회원 편집 글자·회원 번호 보기는 따로 기록
                return self.admin_job(jid, reveal=True)
            if m == 'POST' and len(p) == 4 and p[3] == 'requeue':
                self.admin_form()
                return self.admin_requeue(who, jid)
        if m == 'POST' and len(p) == 4 and p[1] == 'outbox' and DIGITS_RE.match(p[2]) and p[3] == 'retry':
            self.admin_form()
            n = q(lambda con: con.execute("UPDATE outbox SET status='pending', attempts=0, next_try=?, last_error=NULL WHERE id=? AND status='dead'",
                                          (time.time(), int(p[2]))).rowcount)
            self.audit(who, 'outbox_retry', p[2])
            return self.admin_page('알림 다시 보내기', '<p>%s</p><p><a href="/admin">현황으로</a></p>' %
                                   ('다시 보낼 차례에 넣었습니다' if n else '다시 보낼 수 있는 알림이 아닙니다'))
        raise HTTPErr(404, '없는 주소')

    def admin_login(self, m):
        s = self.member()
        if CFG['admin_subs'] and not (s and s['sub'] in CFG['admin_subs']):
            raise HTTPErr(404, '없는 주소')
        self._html = True
        form_html = ('<form method="post" action="/admin/login"><p><label>관리자 키<br>'
                     '<input type="password" name="key" autocomplete="off" required></label></p>'
                     '<button type="submit">들어가기</button></form>')
        if m == 'GET':
            return self.send_page(200, '관리자 로그인', form_html, layout='admin')
        if m != 'POST':
            raise HTTPErr(404, '없는 주소')
        self.rate('adm:' + self.client_ip(), CFG['admin_login_rate'], '관리자 로그인')
        key = self.form_body().get('key', '')
        if not hmac.compare_digest(hs256('cmp', key), hs256('cmp', CFG['admin_key'])):
            self.audit('-', 'login_fail')
            return self.send_page(403, '관리자 로그인', '<p class="bad">키가 맞지 않습니다</p>' + form_html, layout='admin')
        now = time.time()
        a = {'n': secrets.token_urlsafe(16), 'iat': int(now), 'exp': int(now + CFG['admin_ttl'])}
        if CFG['admin_subs']:
            a['sub'] = s['sub']
        body = b64u_enc(json.dumps(a, separators=(',', ':')).encode())
        val = body + '.' + b64u_enc(hs256(self.admin_sign_key(), 'adm.' + body))
        self.audit(self.admin_who(a), 'login')
        return self.send(303, {'location': '/admin'}, headers=[
            ('Location', '/admin'), ('Set-Cookie', 'ds_admin=%s; Path=/admin; Max-Age=%d; HttpOnly; Secure; SameSite=Strict' % (val, CFG['admin_ttl']))])

    def admin_dashboard(self):
        now = time.time()

        def load(con):
            return {
                'counts': con.execute('SELECT status, COUNT(*) n FROM jobs GROUP BY status ORDER BY status').fetchall(),
                'recent': con.execute('SELECT id,product_id,status,created,finished,meta,reissue,claims,error FROM jobs ORDER BY created DESC LIMIT 100').fetchall(),
                'workers': con.execute('SELECT name,last_seen,first_seen,jobs FROM workers ORDER BY last_seen DESC LIMIT 50').fetchall(),
                'outbox': con.execute('SELECT status, COUNT(*) n FROM outbox GROUP BY status ORDER BY status').fetchall(),
                'dead': con.execute("SELECT id,kind,audience,job_id,attempts,last_error,created FROM outbox WHERE status='dead' ORDER BY id DESC LIMIT 20").fetchall(),
                'alerts': con.execute('SELECT key,since FROM ops_state WHERE active=1 ORDER BY since').fetchall(),
                'pending': con.execute('SELECT pid, SUM(views) v, SUM(members) m, MAX(day) last FROM pending_views WHERE day>=? '
                                       'GROUP BY pid ORDER BY v DESC, pid LIMIT 50', (now - 30 * 86400,)).fetchall()}
        d = q(load)
        csrf = esc(self.admin_csrf(self._admin))
        out = ['<h2>상태별 작업 수</h2><div class="wrap"><table><tr><th>상태</th><th>건수</th></tr>']
        out += ['<tr><td>%s</td><td>%d</td></tr>' % (esc(r['status']), r['n']) for r in d['counts']]
        out.append('</table></div>')
        if d['alerts']:
            out.append('<h2>켜져 있는 운영 경보</h2><ul>%s</ul>' % ''.join(
                '<li class="bad">%s (%s부터)</li>' % (esc(r['key']), esc(fmt_time(r['since']))) for r in d['alerts']))
        out.append('<h2>작업기</h2><div class="wrap"><table><tr><th>이름</th><th>마지막 응답</th><th>지난 시간</th><th>가져간 작업</th></tr>')
        for w in d['workers']:
            ago = now - w['last_seen']
            out.append('<tr><td class="mono">%s</td><td>%s</td><td%s>%d초</td><td>%d</td></tr>' % (
                esc(w['name']), esc(fmt_time(w['last_seen'])), ' class="bad"' if ago > CFG['worker_down_sec'] else '', int(ago), w['jobs'] or 0))
        if not d['workers']:
            out.append('<tr><td colspan="4">아직 응답한 작업기가 없습니다</td></tr>')
        out.append('</table></div>')
        ds = disk_state()
        used = 0
        try:
            for fn in os.listdir(files_dir()):
                try: used += os.path.getsize(os.path.join(files_dir(), fn))
                except OSError: pass
        except OSError:
            pass
        out.append('<h2>디스크</h2><p>')
        if ds:
            out.append('데이터 폴더 디스크: 전체 %.1fGB, 여유 %.1fGB (<span%s>%.1f%%</span>). ' % (
                ds[0] / 1e9, ds[1] / 1e9, ' class="bad"' if ds[1] / ds[0] < CFG['disk_free_alert'] else '', 100.0 * ds[1] / ds[0]))
        out.append('보관 중인 결과 PDF %.1fMB</p>' % (used / 1e6))
        out.append('<h2>알림 편지함</h2><p>%s</p>' % (', '.join('%s %d건' % (esc(r['status']), r['n']) for r in d['outbox']) or '비어 있음'))
        if d['dead']:
            out.append('<div class="wrap"><table><tr><th>번호</th><th>종류</th><th>대상</th><th>작업</th><th>시도</th><th>오류</th><th></th></tr>')
            for r in d['dead']:
                out.append('<tr><td>%d</td><td>%s</td><td>%s</td><td class="mono">%s</td><td>%d</td><td>%s</td><td>'
                           '<form method="post" action="/admin/outbox/%d/retry"><input type="hidden" name="csrf" value="%s">'
                           '<button class="small" type="submit">다시 보내기</button></form></td></tr>' % (
                               r['id'], esc(r['kind']), '회원' if r['audience'] == 'member' else '운영자', esc(r['job_id'] or ''),
                               r['attempts'], esc(r['last_error'] or ''), r['id'], csrf))
            out.append('</table></div>')
        # A45(D35 5번): 다음에 승인할 상품을 고르는 자료. 회원 번호 없이 상품별 건수와 하루 단위로 센 서로 다른 회원 수의 합
        out.append('<h2>"준비 중" 상품 조회 (최근 30일, 많은 순 50개)</h2><div class="wrap"><table><tr><th>상품</th><th>조회</th>'
                   '<th>회원(하루마다 센 수의 합)</th><th>마지막 날</th></tr>')
        out += ['<tr><td class="mono">%s</td><td>%d</td><td>%d</td><td>%s</td></tr>' % (
            esc(r['pid']), r['v'] or 0, r['m'] or 0, esc(fmt_time(r['last'])[:10])) for r in d['pending']]
        if not d['pending']:
            out.append('<tr><td colspan="4">없음</td></tr>')
        out.append('</table></div>')
        out.append('<h2>최근 작업 100건</h2><div class="wrap"><table><tr><th>발급번호</th><th>상품</th><th>상태</th><th>걸린 시간</th>'
                   '<th>경고</th><th>점유</th><th></th></tr>')
        for r in d['recent']:
            took = '%d초' % (r['finished'] - r['created']) if r['finished'] and r['created'] else '-'
            act = ''
            if r['status'] in ('failed', 'hold'):
                act = ('<form method="post" action="/admin/jobs/%s/requeue"><input type="hidden" name="csrf" value="%s">'
                       '<button class="small" type="submit">다시 대기열에 넣기</button></form>' % (esc(r['id']), csrf))
            out.append('<tr><td class="mono"><a href="/admin/jobs/%s">%s</a></td><td class="mono">%s</td><td%s>%s</td><td>%s</td><td>%d</td><td>%d</td><td>%s</td></tr>' % (
                esc(r['id']), esc(job_issue_id(r['id'], r['reissue'] or 0)), esc(r['product_id']),
                ' class="bad"' if r['status'] in ('failed', 'hold') else '', esc(r['status']), took, len(check_items(r['meta'])), r['claims'] or 0, act))
        out.append('</table></div>')
        return self.admin_page('디스 운영 현황', ''.join(out))

    def admin_job(self, jid, reveal):
        r = q(lambda con: con.execute('SELECT * FROM jobs WHERE id=?', (jid,)).fetchone())
        if not r:
            raise HTTPErr(404, '작업을 찾을 수 없습니다')
        csrf = esc(self.admin_csrf(self._admin))
        try:
            spec = json.loads(r['spec'] or '{}')
        except ValueError:
            spec = {}
        ed = spec.get('edits') if isinstance(spec.get('edits'), dict) else {}
        texts = ed.get('texts') if isinstance(ed.get('texts'), list) else []
        imgs = ed.get('images') if isinstance(ed.get('images'), list) else []
        member_tag = hashlib.sha256(('ds-admin:' + (r['user'] or '')).encode()).hexdigest()[:10]
        rows = [('발급번호', job_issue_id(jid, r['reissue'] or 0)), ('상품', r['product_id']), ('상태', r['status']),
                ('회원', r['user'] if reveal else '회원 #' + member_tag + ' (가림)'), ('등급', r['tier'] or ''),
                ('접수', fmt_time(r['created']) if r['created'] else '-'), ('끝남', fmt_time(r['finished']) if r['finished'] else '-'),
                ('점유 횟수', r['claims'] or 0), ('재처리 횟수', r['requeues'] or 0), ('내려받기', '%s / %s' % (r['downloads'], r['max_dl'])),
                ('오류·보류 사유', r['error'] or ''), ('파일 해시', r['sha256'] or ''),
                ('인쇄 옵션', json.dumps(spec.get('print', {}), ensure_ascii=False)), ('크기', json.dumps(spec.get('size', {}), ensure_ascii=False))]
        if r['preview_id']:
            try:
                pr = json.loads(r['preview_record'] or 'null') or {}
            except ValueError:
                pr = {}
            rows += [('미리보기', '%s (인쇄될 모습 확인 %s, 겹침 확인 %s)' % (r['preview_id'], '예' if r['ack_preview'] else '아니오',
                                                                   '예' if r['ack_overlaps'] else '아니오')),
                     ('미리보기 PNG 해시', pr.get('png_sha256') or ''), ('미리보기 렌더 판', pr.get('render_version') or ''),
                     ('미리보기 경고', ', '.join('%s:%s%s' % (i.get('kind'), i.get('field'), ('/' + i['other']) if i.get('other') else '')
                                            for i in pr.get('issues') or []) + (' 보류 %s' % ','.join(pr['blocking']) if pr.get('blocking') else '')
                      + (' 안내 %d건' % pr['warnings'] if pr.get('warnings') else ''))]
        out = ['<dl class="info">%s</dl>' % ''.join('<dt>%s</dt><dd>%s</dd>' % (esc(k), esc(v)) for k, v in rows)]
        out.append('<h2>검사 결과</h2>')
        items = check_items(r['meta'])
        out.append('<ul>%s</ul>' % ''.join('<li><b>%s</b> %s</li>' % (esc(a), esc(b)) for a, b in items) if items else '<p>기록된 경고 없음</p>')
        out.append('<h2>회원 편집 내용</h2>')
        if r['compacted']:
            out.append('<p>보관 기간이 지나 편집 내용을 지웠습니다.</p>')
        elif reveal:
            out.append('<p class="note">이 보기는 접근 기록에 남았습니다.</p><div class="wrap"><table><tr><th>글자 칸</th><th>글자</th></tr>%s</table></div>' %
                       ''.join('<tr><td>%s</td><td>%s</td></tr>' % (esc(t.get('name', '')), esc(t.get('text', '')))
                               for t in texts if isinstance(t, dict)))
            if imgs:
                out.append('<p>그림 칸: %s</p>' % esc(', '.join('%s=%s' % (i.get('name', ''), i.get('asset_id', '')) for i in imgs if isinstance(i, dict))))
        else:
            out.append('<p>글자 %d칸, 그림 %d칸 (가려져 있음)</p><form method="post" action="/admin/jobs/%s/reveal">'
                       '<input type="hidden" name="csrf" value="%s"><button class="small" type="submit">보기 (접근 기록에 남음)</button></form>'
                       % (len(texts), len(imgs), esc(jid), csrf))
        if r['status'] in ('failed', 'hold'):
            out.append('<form method="post" action="/admin/jobs/%s/requeue"><input type="hidden" name="csrf" value="%s">'
                       '<button type="submit">다시 대기열에 넣기</button></form>' % (esc(jid), csrf))
        return self.admin_page('작업 %s' % jid, ''.join(out))

    def admin_requeue(self, who, jid):
        def run(con):
            return con.execute("UPDATE jobs SET status='queued', error=NULL, claims=0, claimed=NULL, finished=NULL, worker=NULL, "
                               "requeues=COALESCE(requeues,0)+1 WHERE id=? AND status IN ('failed','hold')", (jid,)).rowcount
        n = q(run)
        self.audit(who, 'requeue' if n else 'requeue_refused', jid)
        if not n:
            return self.admin_page('다시 넣을 수 없습니다', '<p>실패·보류 상태인 작업만 다시 대기열에 넣을 수 있습니다.</p><p><a href="/admin">현황으로</a></p>', 409)
        return self.admin_page('다시 대기열에 넣었습니다', '<p>작업 %s를 대기열에 넣었습니다.</p><p><a href="/admin">현황으로</a></p>' % esc(jid))

    def admin_audit_page(self):
        rows = q(lambda con: con.execute('SELECT ts,who,action,target,ip FROM admin_audit ORDER BY id DESC LIMIT 200').fetchall())
        out = ['<p class="note">관리자 동작 기록(최근 200건). 회원 편집 내용 보기(reveal_edits), 작업 보기(view_job), 재처리(requeue)가 남습니다.</p>',
               '<div class="wrap"><table><tr><th>시각</th><th>관리자</th><th>동작</th><th>대상</th><th>IP</th></tr>']
        out += ['<tr><td>%s</td><td>%s</td><td>%s</td><td class="mono">%s</td><td>%s</td></tr>' % (
            esc(fmt_time(r['ts'])), esc(r['who']), esc(r['action']), esc(r['target'] or ''), esc(r['ip'] or '')) for r in rows]
        out.append('</table></div>')
        return self.admin_page('관리자 접근 기록', ''.join(out))

    # ---- 작업기
    def worker_routes(self, m, p):
        if not self.worker_ok():
            raise HTTPErr(401, '작업기 인증 실패')
        if m == 'POST' and p == ['api', 'worker', 'claim']:
            return self.worker_claim()
        if m == 'POST' and p == ['api', 'worker', 'heartbeat']:
            return self.worker_heartbeat()
        if len(p) == 4 and p[2] == 'assets' and m == 'GET':
            return self.worker_asset(p[3])
        if len(p) == 4 and PV_ID_RE.match(p[2]):
            return self.worker_preview_routes(m, p[2], p[3])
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
            if r['status'] != 'rendering' and r['sha256'] and isinstance(meta.get('sha256'), str) and meta['sha256'] != r['sha256']:
                raise HTTPErr(400, '파일 해시 불일치')
            q(lambda con: con.execute('UPDATE jobs SET meta=? WHERE id=?', (json.dumps(meta, ensure_ascii=False), jid)))
            return self.send(200, {'ok': True})
        if m == 'POST' and p[3] == 'fail':
            d = self.json_body()
            now = time.time()
            q(lambda con: job_fail(con, jid, d.get('hold') is True, d.get('error', ''), now))
            return self.send(200, {'ok': True})
        raise HTTPErr(404, '없는 주소')

    def worker_preview_routes(self, m, vid, what):
        """작업기 미리보기 계약(docs/notes/wave5-R.md): POST preview_meta, PUT preview, POST fail.
        409 = 점유를 잃었거나 버려진 미리보기(작업기는 멈춤), 400·411·413 = 거절(영구 실패), 그 밖 주소는 404"""
        if m == 'POST' and what == 'preview_meta':
            d = self.json_body(CFG['preview_meta_max'])
            r = q(lambda con: con.execute('SELECT status,spec_sha256 FROM previews WHERE id=?', (vid,)).fetchone())
            if not r or r['status'] != 'rendering':
                raise HTTPErr(409, '처리 중인 미리보기가 아닙니다')
            meta = json.dumps(clean_preview_meta(d, r['spec_sha256']), ensure_ascii=False)
            if not q(lambda con: con.execute("UPDATE previews SET meta=? WHERE id=? AND status='rendering'", (meta, vid)).rowcount):
                raise HTTPErr(409, '처리 중인 미리보기가 아닙니다')
            return self.send(200, {'ok': True})
        if m == 'PUT' and what == 'preview':
            return self.upload_preview(vid)
        if m == 'POST' and what == 'fail':
            d = self.json_body()
            err = _clean_str(d.get('error') or '미리보기를 만들지 못했습니다', 300)
            now = time.time()
            q(lambda con: con.execute("UPDATE previews SET status='failed', finished=?, error=?, claimed=NULL WHERE id=? AND status='rendering'",
                                      (now, err, vid)))
            return self.send(200, {'ok': True})
        raise HTTPErr(404, '없는 주소')

    def upload_preview(self, vid):
        """PUT /api/worker/<id>/preview: PNG를 흘려 받으며 머리·크기·해시(X-Content-SHA256 = preview_meta의 sha256)를 확인 -> ready"""
        n = self.content_length(required=True)
        if n > CFG['preview_max_bytes']:
            raise HTTPErr(413, '미리보기 그림이 너무 큽니다 (%d바이트 이하)' % CFG['preview_max_bytes'])
        if n < 8:
            raise HTTPErr(400, 'PNG가 아닙니다')
        if (self.headers.get('Content-Type') or '').split(';')[0].strip().lower() != 'image/png':
            raise HTTPErr(400, 'Content-Type은 image/png')
        expected = (self.headers.get('X-Content-SHA256') or '').strip().lower()
        if not SHA_RE.match(expected):
            raise HTTPErr(400, 'X-Content-SHA256 형식 오류')
        r = q(lambda con: con.execute('SELECT status,meta FROM previews WHERE id=?', (vid,)).fetchone())
        if not r or r['status'] != 'rendering':
            raise HTTPErr(409, '처리 중인 미리보기가 아닙니다')
        try:
            meta = json.loads(r['meta'] or '{}')
        except ValueError:
            meta = {}
        if not meta.get('sha256'):
            raise HTTPErr(400, '미리보기 정보(preview_meta)를 먼저 보내세요')
        if meta['sha256'] != expected:
            raise HTTPErr(400, '파일 해시가 미리보기 정보와 다릅니다')
        os.makedirs(previews_dir(), exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=previews_dir(), prefix=vid + '.', suffix='.part')
        final = None
        try:
            h, head = hashlib.sha256(), b''
            with os.fdopen(fd, 'wb') as f:
                for b in self.read_chunks(n):
                    if len(head) < 8:
                        head += b[:8 - len(head)]
                        if len(head) >= 8 and head != PNG_MAGIC:
                            raise HTTPErr(400, 'PNG가 아닙니다')
                    h.update(b)
                    f.write(b)
            if h.hexdigest() != expected:
                raise HTTPErr(400, '파일 해시 불일치')
            final = os.path.join(previews_dir(), '%s.%s.png' % (vid, secrets.token_hex(4)))
            os.replace(tmp, final)
            tmp = None
            now = time.time()
            ok = q(lambda con: con.execute("UPDATE previews SET status='ready', finished=?, expires=?, file=?, png_sha256=?, claimed=NULL "
                                           "WHERE id=? AND status='rendering'", (now, now + CFG['preview_ttl'], final, expected, vid)).rowcount)
            if not ok:
                raise HTTPErr(409, '처리 중인 미리보기가 아닙니다')
            final = None
            return self.send(200, {'status': 'ready', 'sha256': expected})
        finally:
            if tmp:
                try: os.remove(tmp)
                except OSError: pass
            if final:
                remove_under(previews_dir(), final)

    def claim_options(self):
        """claim 본문(선택): {"worker": 이름, "features": ["reissue_req"]}. 옛 작업기는 빈 본문."""
        if not self.content_length():
            return None, set()
        d = self.json_body()
        name = d.get('worker')
        if name is not None and not (isinstance(name, str) and WORKER_NAME_RE.match(name)):
            raise HTTPErr(400, '작업기 이름 형식 오류 (출력할 수 있는 ASCII 64자 이하)')
        f = d.get('features', [])
        if not isinstance(f, list) or len(f) > 20:
            raise HTTPErr(400, 'features 형식 오류')
        return name, {x for x in f if isinstance(x, str)} & CLAIM_FEATURES

    def worker_claim(self):
        name, feats = self.claim_options()
        now = time.time()

        def claim_preview(con):
            """미리보기는 회원이 화면에서 기다리므로 발급 작업보다 먼저 준다(미리보기를 알린, 이름 있는 작업기에게만)"""
            for _ in range(20):
                r = con.execute("SELECT * FROM previews WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
                if not r:
                    return None
                if r['created'] < now - CFG['preview_queue_sec'] or (r['claims'] or 0) >= CFG['preview_max_claims']:
                    con.execute("UPDATE previews SET status='failed', finished=?, error=? WHERE id=?", (now, PREVIEW_TIMEOUT_MSG, r['id']))
                    continue
                con.execute("UPDATE previews SET status='rendering', claimed=?, claims=COALESCE(claims,0)+1, worker=? WHERE id=?",
                            (now, name, r['id']))
                return r
            return None

        def claim(con):
            if name:
                con.execute('INSERT INTO workers(name,first_seen,last_seen) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET last_seen=excluded.last_seen',
                            (name, now, now))
            if name and 'preview' in feats:
                r = claim_preview(con)
                if r:
                    return ('preview', r)
            for _ in range(50):
                r = con.execute("SELECT * FROM jobs WHERE status IN ('queued','reissue_queued') ORDER BY created LIMIT 1").fetchone()
                if not r:
                    return None
                if (r['claims'] or 0) >= CFG['max_claims']:
                    # 점유만 되고 끝나지 않는 일이 반복됨(작업기가 죽거나 기록이 지워진 경우까지): 무한 반복 대신 실패
                    job_fail(con, r['id'], False, '처리가 %d번 시작됐지만 끝나지 않아 중단했습니다' % (r['claims'] or 0), now, only_rendering=False)
                    continue
                con.execute("UPDATE jobs SET status='rendering', claimed=?, claims=COALESCE(claims,0)+1, worker=? WHERE id=?", (now, name, r['id']))
                if name:
                    con.execute('UPDATE workers SET jobs=jobs+1 WHERE name=?', (name,))
                return ('job', r)
            return None
        got = q(claim)
        if not got:
            return self.send(204)
        kind, r = got
        if kind == 'preview':      # 계약(wave5-R): 발급과 같은 명세 항목 + id, kind "preview", spec_sha256(작업기가 같은 함수로 비교)
            return self.send(200, dict(json.loads(r['spec']), id=r['id'], product_id=r['product_id'], kind='preview',
                                       spec_sha256=r['spec_sha256']))
        out = {'id': r['id'], 'product_id': r['product_id'], **json.loads(r['spec'])}
        if r['reissue_pending']:   # 재발급: 로컬 PDF가 있고 해시가 같으면 그대로, 없으면 다시 렌더 (A18)
            out.update(kind='reissue', reissue=(r['reissue'] or 0) + 1, sha256=r['sha256'], issue_id='%s-R%d' % (r['id'], (r['reissue'] or 0) + 1))
            if 'reissue_req' in feats:   # 회원의 재발급 요청마다 달라지는 일련번호 (같은 차수가 다시 와도 새 요청인지 알 수 있게)
                out['reissue_req'] = r['reissue_req'] or 0
        else:
            out['kind'] = 'new'
        return self.send(200, out)

    def worker_heartbeat(self):
        """POST {"worker": 이름, "jobs": [작업번호…]} -> {"ok":true,"lost":[…]}.
        작업기별 마지막 응답 시각을 남기고(A29·A30), jobs 중 아직 이 작업기가 처리 중인 것은 점유를 연장한다.
        처리 중이 아니거나(점유 만료로 되돌려짐·끝남) 다른 작업기가 가져간 것은 lost."""
        d = self.json_body()
        name, jobs = d.get('worker'), d.get('jobs', [])
        if not isinstance(name, str) or not WORKER_NAME_RE.match(name):
            raise HTTPErr(400, '작업기 이름 형식 오류 (출력할 수 있는 ASCII 64자 이하)')
        if not isinstance(jobs, list) or len(jobs) > 100:
            raise HTTPErr(400, 'jobs 형식 오류 (100개 이하)')
        now = time.time()

        def run(con):
            con.execute('INSERT INTO workers(name,first_seen,last_seen) VALUES(?,?,?) ON CONFLICT(name) DO UPDATE SET last_seen=excluded.last_seen',
                        (name, now, now))
            lost = []
            for j in jobs:
                if isinstance(j, str) and PV_ID_RE.match(j):
                    # 미리보기: 버려졌거나(회원이 새로 요청 → superseded) 점유가 풀렸으면 lost
                    if not con.execute("UPDATE previews SET claimed=? WHERE id=? AND status='rendering' AND worker=?", (now, j, name)).rowcount:
                        lost.append(j)
                    continue
                if not isinstance(j, str) or not ID_RE.match(j):
                    lost.append(str(j)[:80])
                    continue
                # 이름을 대고 점유한 작업기만 연장할 수 있다. 이름 없이(옛 작업기) 점유한 작업은 누구의 연장도 받지 않는다
                # (처음 연장한 작업기에게 넘기면 남의 작업을 가로챌 수 있음). 그런 작업은 점유 제한 뒤 대기열로 돌아간다.
                n = con.execute("UPDATE jobs SET claimed=? WHERE id=? AND status='rendering' AND worker=?",
                                (now, j, name)).rowcount
                if not n:
                    lost.append(j)
            return lost
        return self.send(200, {'ok': True, 'lost': q(run), 'lease': CFG['lease']})

    def worker_asset(self, aid):
        """작업기용 그림(인쇄용 사본). 지금 처리 중인(rendering) 작업이 쓰는 그림만 준다."""
        if not ASSET_RE.match(aid):
            raise HTTPErr(404, '없습니다')
        a = q(lambda con: con.execute("SELECT a.* FROM assets a WHERE a.id=? AND EXISTS(SELECT 1 FROM job_assets ja JOIN jobs j ON j.id=ja.job_id "
                                      "WHERE ja.asset_id=a.id AND j.status='rendering' AND j.user=a.user)", (aid,)).fetchone())
        if not a:
            raise HTTPErr(404, '없습니다')
        return self.send_file(a['print_path'], assets_root(), [
            ('Content-Type', 'image/png' if a['format'] == 'png' else 'image/jpeg'), ('X-Content-SHA256', a['sha256']),
            ('Cache-Control', 'no-store'), ('Content-Disposition', 'attachment; filename="%s.%s"' % (a['id'], 'png' if a['format'] == 'png' else 'jpg'))])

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

            def done(con):
                # 재발급이면 차수 +1, 기간·횟수 새로 (D09). 처음 발급 시각(issued)은 그대로
                ok = con.execute(
                    "UPDATE jobs SET status='ready', finished=?, expires=?, file=?, sha256=?, meta=?, downloads=0, claimed=NULL, "
                    "reissue=COALESCE(reissue,0)+COALESCE(reissue_pending,0), reissue_pending=0, issued=COALESCE(issued, ?) "
                    "WHERE id=? AND status='rendering'", (now, now + CFG['ttl'], final, sha, meta_json, now, jid)).rowcount
                if ok:     # 발급 완료 알림 (A29): 링크는 확인 화면(/d/…), 파일 주소가 아님
                    x = con.execute('SELECT user,product_id,reissue,expires FROM jobs WHERE id=?', (jid,)).fetchone()
                    n = x['reissue'] or 0
                    notify(con, 'ready:%s:r%d' % (jid, n), 'ready', 'member', x['user'], jid,
                           {'issue_id': job_issue_id(jid, n), 'product_id': x['product_id'], 'expires': x['expires'],
                            'link': '/d/' + make_link(jid, x['expires'], n)}, now)
                return ok
            ok = q(done)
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


# ---------------------------------------------------------------- 설정 (잠정 결정 값. 나중에 tools/ds_config.py로 옮길 수 있게 한 표로)

# (환경변수, CFG 키, 기본값, 형, 최솟값, 설명)
SETTINGS = [
    ('DS_TTL_SEC', 'ttl', 7 * 86400.0, float, 1, '다운로드 기간 초(D08)'),
    ('DS_MAX_DL', 'max_dl', 5, int, 1, '다운로드 횟수(D08)'),
    ('DS_LEASE_SEC', 'lease', 600.0, float, 1, '작업기 점유 제한 초'),
    ('DS_MAX_ACTIVE', 'max_active', 5, int, 1, '회원당 대기·처리 중 작업 수(D23)'),
    ('DS_MAX_PDF', 'max_pdf', 500_000_000, int, 5, '결과 PDF 업로드 한도 바이트'),
    ('DS_MAX_JSON', 'max_json', 65536, int, 1024, '회원 JSON 본문 한도 바이트'),
    ('DS_IO_TIMEOUT', 'io_timeout', 30.0, float, 0.5, '소켓 시간 제한 초'),
    ('DS_MIN_RATE', 'min_rate', 16384.0, float, 1, '최소 전송 속도 B/s'),
    ('DS_MAX_CONN', 'max_conn', 128, int, 2, '동시 연결 한도'),
    ('DS_SWEEP_SEC', 'sweep', 60.0, float, 0.1, '정리 주기 초'),
    ('DS_TOKEN_MAX_LIFE', 'max_life', 600.0, float, 1, '위즈홈 토큰 최대 수명 초'),
    ('DS_SESSION_TTL', 'session_ttl', 43200, int, 60, '세션 쿠키 수명 초'),
    # A15 등급·한도·속도 (D17, D23)
    ('DS_ISSUE_TIERS', 'issue_tiers', 'premium,gold', str, None, '인쇄 PDF 발급 가능 등급(쉼표, D17)'),
    ('DS_LIMIT_PREMIUM_MONTH', 'lim_premium_month', 30, int, 0, '프리미엄 월 발급 한도(D23)'),
    ('DS_LIMIT_PREMIUM_DAY', 'lim_premium_day', 10, int, 0, '프리미엄 하루 발급 한도(D23)'),
    ('DS_LIMIT_GOLD_MONTH', 'lim_gold_month', 100, int, 0, '골드 월 발급 한도(D23)'),
    ('DS_LIMIT_GOLD_DAY', 'lim_gold_day', 30, int, 0, '골드 하루 발급 한도(D23)'),
    ('DS_LIMIT_STANDARD_MONTH', 'lim_standard_month', 0, int, 0, '스탠다드 월 한도(DS_ISSUE_TIERS에 넣을 때만)'),
    ('DS_LIMIT_STANDARD_DAY', 'lim_standard_day', 0, int, 0, '스탠다드 하루 한도(DS_ISSUE_TIERS에 넣을 때만)'),
    ('DS_TIER_FRESH_SEC', 'tier_fresh', 3600.0, float, 1, '발급 직전 등급 정보 최대 나이 초(D16)'),
    ('DS_DEDUP_SEC', 'dedup', 600.0, float, 0, '같은 명세 재요청을 기존 작업으로 돌려주는 시간 초(0=끔)'),
    ('DS_RATE_IP_PER_MIN', 'rate_ip', 60, int, 0, 'IP별 분당 비로그인 요청 수(유효한 세션 없음: 로그인 넘겨받기, /api/config, 틀린·만료 쿠키 등, 0=끔). 로그인 회원은 DS_RATE_IP_MEMBER_PER_MIN(D43)'),
    ('DS_RATE_IP_MEMBER_PER_MIN', 'rate_ip_member', 600, int, 0, 'IP별 분당 로그인 회원 일반 요청 수(한 사무실 상한, 0=끔). 비로그인은 DS_RATE_IP_PER_MIN(D43)'),
    ('DS_RATE_MEMBER_PER_MIN', 'rate_member', 60, int, 0, '회원별 분당 요청 수(0=끔)'),
    ('DS_RATE_ISSUE_PER_MIN', 'rate_issue', 5, int, 0, '회원별 분당 발급·재발급 요청 수(0=끔)'),
    ('DS_TRUST_PROXY', 'trust_proxy', 0, int, 0, '1이면 X-Forwarded-For 마지막 값을 IP로(앞단 프록시가 있을 때만)'),
    ('DS_TZ_HOURS', 'tz_hours', 9.0, float, -12, '하루·한 달 경계와 화면 시각의 시간대(UTC+시간)'),
    ('DS_RECHECK_URL', 'recheck_url', '', str, None, '등급 재확인 때 보낼 위즈홈 주소(https)'),
    ('DS_LOGIN_URL', 'login_url', '', str, None, '다운로드 화면의 로그인 안내 링크(https)'),
    # A16 재발급 (D09)
    ('DS_REISSUE_DAYS', 'reissue_days', 30.0, float, 0, '무료 재발급 기간 일(D09)'),
    ('DS_REISSUE_FREE', 'reissue_free', 2, int, 0, '무료 재발급 횟수(D09)'),
    # DB 정리 (D10, Q5)
    ('DS_SPEC_KEEP_DAYS', 'spec_keep_days', 90.0, float, 0, '작업의 편집 내용(글자·그림 번호) 보관 일(D10)'),
    ('DS_RECORD_KEEP_DAYS', 'record_keep_days', 1826.0, float, 0, '발급 기록 보관 일(D10, 5년)'),
    ('DS_FAILED_KEEP_DAYS', 'failed_keep_days', 90.0, float, 0, '실패한 작업 행 보관 일'),
    # A20 그림 (D20). 파일 크기·화소 수는 ds_config(image_max_bytes, image_max_pixels)가 있으면 그 값
    ('DS_IMAGE_MAX_SIDE', 'img_max_side', 10000, int, 1, '그림 긴 변 최대 화소(D20)'),
    ('DS_PREVIEW_SIDE', 'preview_side', 2000, int, 16, '축소본 긴 변 화소(D20)'),
    ('DS_ASSET_QUOTA', 'asset_quota', 500_000_000, int, 1, '회원당 그림 합계 바이트(D20)'),
    ('DS_ASSET_GRACE_DAYS', 'asset_grace_days', 30.0, float, 0, '쓰이지 않는 그림 삭제까지 일(D20)'),
    ('DS_IMAGE_EDITS', 'image_edits', 0, int, 0, '1이면 그림 바꾸기 발급 접수(A19·A21 끝난 뒤에만 켤 것)'),
    ('DS_DECODE_CONC', 'decode_conc', 2, int, 1, '동시에 디코딩하는 그림 수(메모리 보호)'),
    # A22 디자인 (D19)
    ('DS_DESIGN_MAX_BYTES', 'design_max_bytes', 2_000_000, int, 1024, '디자인 1개 JSON 바이트(D19)'),
    ('DS_DESIGN_MAX', 'design_max', 100, int, 1, '회원당 디자인 수(D19)'),
    ('DS_DESIGN_MAX_ASSETS', 'design_max_assets', 20, int, 0, '디자인당 그림 수(D20)'),
    ('DS_DESIGN_AUTO_KEEP', 'design_auto_keep', 20, int, 1, '자동 저장 사본 수(D19)'),
    ('DS_DESIGN_AUTO_BUCKET', 'design_auto_bucket', 600.0, float, 0.001, '자동 저장 사본 솎는 구간 초(D19)'),
    ('DS_DESIGN_NAMED_MAX', 'design_named_max', 10, int, 0, '이름 붙인 버전 수(D19)'),
    # 작업기 점유 (wave2-W 요청)
    ('DS_MAX_CLAIMS', 'max_claims', 10, int, 1, '한 작업을 점유할 수 있는 최대 횟수(넘으면 실패 처리, 무한 반복 방지)'),
    # A29 알림 사건 (D21). 발송 어댑터 설정은 ds_notify.py
    ('DS_NOTIFY', 'notify', 1, int, 0, '1이면 알림 사건을 보낼 편지함(outbox)에 넣음(0=끔)'),
    ('DS_EXPIRY_NOTICE_SEC', 'expiry_notice_sec', 86400.0, float, 0, '만료 몇 초 전에 안내(한 번도 받지 않은 경우만, 0=끔)'),
    ('DS_WORKER_DOWN_SEC', 'worker_down_sec', 300.0, float, 1, '작업기 무응답 경보 기준 초'),
    ('DS_BACKLOG_ALERT', 'backlog_alert', 20, int, 0, '대기 건수가 이보다 많으면 경보(0=끔). 절반 이하로 줄면 해제'),
    ('DS_DISK_FREE_ALERT', 'disk_free_alert', 0.10, float, 0, '데이터 폴더 디스크 여유 비율이 이보다 작으면 경보(0=끔)'),
    ('DS_OUTBOX_KEEP_DAYS', 'outbox_keep_days', 90.0, float, 1, '보낸·포기한 알림 기록 보관 일'),
    # A30 관리자 화면. DS_ADMIN_KEY(비밀값, 32자 이상)가 없으면 꺼짐
    ('DS_ADMIN_SUBS', 'admin_subs', '', str, None, '(선택) 관리자 회원 번호(쉼표). 있으면 관리자 키 + 이 회원으로 로그인한 세션 둘 다 필요'),
    ('DS_ADMIN_TTL', 'admin_ttl', 7200, int, 60, '관리자 세션 수명 초'),
    ('DS_ADMIN_LOGIN_PER_MIN', 'admin_login_rate', 5, int, 1, 'IP별 분당 관리자 로그인 시도 수'),
    ('DS_RATE_ADMIN_IP_PER_MIN', 'rate_admin_ip', 120, int, 0, 'IP별 분당 관리자 화면 요청 수(유효한 관리자 세션만, 비로그인 통과 따로, 0=끔, D43)'),
    # A24 편집기 템플릿. DS_TEMPLATE_DIR(ds_batch 결과 폴더: layers/, assets/, preview/)와 DS_CATALOG_PUBLIC이 둘 다 있어야 켜짐
    ('DS_TEMPLATE_DIR', 'template_dir', '', str, None, '템플릿 폴더(ds_batch run의 출력, layers/·assets/·preview/)'),
    ('DS_RATE_TEMPLATE_PER_MIN', 'rate_template', 20, int, 0, '회원별 분당 템플릿 JSON 요청 수(0=끔)'),
    ('DS_RATE_TEMPLATE_ASSET_PER_MIN', 'rate_template_asset', 600, int, 0, '회원별 분당 템플릿 그림 요청 수(일반 요청 수와 따로, 0=끔)'),
    ('DS_TEMPLATE_DAY_MAX', 'template_day_max', 300, int, 0, '회원이 하루에 열 수 있는 서로 다른 템플릿 수(0=끔)'),
    ('DS_TEMPLATE_MAX_BYTES', 'template_max_bytes', 30_000_000, int, 1024, '템플릿 레이어 JSON 최대 바이트'),
    # wave5: 권리 확인(D20), 약관 판, 내 작업 목록, 상태 조회 간격·한도, 남은 본문 읽어 버리기
    ('DS_REQUIRE_RIGHTS_ACK', 'require_rights_ack', 1, int, 0, '1이면 그림 업로드 전에 권리 확인(POST /api/rights)이 있어야 함(D20)'),
    ('DS_RIGHTS_TERMS_VERSION', 'rights_terms_version', '', str, None, '지금 쓰는 권리 확인 문구 판(비우면 어느 판이든 확인 1번이면 됨)'),
    ('DS_TERMS_REQUIRED', 'terms_required', 0, int, 0, '1이면 발급 요청에 약관 판(terms_version)이 꼭 있어야 함(빈 값은 없는 것으로 봄). '
     '운영 모드 표시이기도 함: 1이고 DS_DEV_AUTH가 아니면 DS_TERMS_VERSION·DS_RIGHTS_TERMS_VERSION이 확정판이어야 시작(D40)'),
    ('DS_TERMS_VERSION', 'terms_version', '', str, None, '받아들이는 약관 판(D40). 있으면 발급 요청의 terms_version이 이 값과 같아야 함(다르면 409 terms_changed). '
     '운영 모드에서 비어 있거나 draft로 시작하면 시작 거부'),
    ('DS_JOBS_LIST_DEFAULT', 'jobs_list_default', 30, int, 1, 'GET /api/jobs 한 쪽 기본 건수'),
    ('DS_JOBS_LIST_MAX', 'jobs_list_max', 100, int, 1, 'GET /api/jobs 한 쪽 최대 건수'),
    ('DS_RATE_JOBS_LIST_PER_MIN', 'rate_jobs_list', 30, int, 0, '회원별 분당 작업 목록 요청 수(일반 한도와 함께, 0=끔)'),
    ('DS_RATE_STATUS_PER_MIN', 'rate_status', 120, int, 0, '회원별 분당 작업 상태 조회 수(일반 IP·회원 한도 대신, 0=끔)'),
    ('DS_RATE_STATUS_IP_PER_MIN', 'rate_status_ip', 600, int, 0, 'IP별 분당 조회 수: 작업 상태·미리보기 상태·내 작업 목록(로그인 회원, 한 사무실 여러 창, 0=끔)'),
    ('DS_POLL_RENDERING_SEC', 'poll_rendering', 5, int, 1, '만드는 중일 때 상태 조회 권장 간격 초(poll_after_sec)'),
    ('DS_POLL_QUEUED_SEC', 'poll_queued', 10, int, 1, '대기 중일 때 기본 조회 간격 초'),
    ('DS_POLL_PER_AHEAD_SEC', 'poll_per_ahead', 2, int, 0, '앞에 기다리는 작업 1건마다 더하는 조회 간격 초'),
    ('DS_POLL_MAX_SEC', 'poll_max', 60, int, 1, '조회 간격 상한 초'),
    ('DS_DRAIN_MAX_BYTES', 'drain_max_bytes', 8_000_000, int, 0, '본문을 읽기 전에 거절한 요청의 남은 본문을 이만큼까지는 읽고 닫음(0=끔)'),
    ('DS_DRAIN_IDLE_SEC', 'drain_idle_sec', 1.0, float, 0.05, '남은 본문을 읽을 때 이 시간 동안 아무것도 오지 않으면 닫음'),
    # wave6: 인쇄 결과 미리보기 (A40, D30). 발급 한도(D23)와 따로 센다
    ('DS_PREVIEW_TIERS', 'preview_tiers', '', str, None, '미리보기를 쓸 수 있는 등급(쉼표). 비우면 발급 등급(DS_ISSUE_TIERS)과 같음, all이면 로그인 회원 전체(D17)'),
    ('DS_PREVIEW_DAY_MAX', 'preview_day_max', 50, int, 0, '회원이 하루에 만들 수 있는 미리보기 수(D30, 같은 명세 재사용은 세지 않음, 0=끔)'),
    ('DS_PREVIEW_DAY_MAX_FREE', 'preview_day_max_free', 10, int, 0, '발급 등급(DS_ISSUE_TIERS)이 아닌 회원의 하루 미리보기 수(D32, DS_PREVIEW_TIERS를 넓혔을 때만 쓰임, '
     '0=따로 두지 않음(DS_PREVIEW_DAY_MAX와 같음))'),
    ('DS_RATE_PREVIEW_PER_MIN', 'rate_preview', 10, int, 0, '회원별 분당 미리보기 요청 수(일반 한도와 함께, 0=끔)'),
    ('DS_RATE_PREVIEW_IP_PER_MIN', 'rate_preview_ip', 30, int, 0, 'IP별 분당 미리보기 요청 수(0=끔)'),
    ('DS_PREVIEW_MAX_ACTIVE', 'preview_max_active', 2, int, 1, '회원당 동시에 대기·처리 중인 미리보기 수(같은 상품의 앞선 요청은 새 요청이 대신함)'),
    ('DS_PREVIEW_TTL_SEC', 'preview_ttl', 600.0, float, 1, '미리보기 PNG 보관 초(지나면 지움)'),
    ('DS_PREVIEW_KEEP_SEC', 'preview_keep_sec', 86400.0, float, 60, '미리보기 기록(정보·해시) 보관 초. 이 안에서 발급에 미리보기 번호를 쓸 수 있음(오늘 것은 하루 건수 때문에 자정까지 남김)'),
    ('DS_PREVIEW_QUEUE_SEC', 'preview_queue_sec', 300.0, float, 1, '미리보기가 만들어지기를 기다리는 최대 초(넘으면 실패)'),
    ('DS_PREVIEW_MAX_CLAIMS', 'preview_max_claims', 3, int, 1, '미리보기 한 건을 작업기가 가져갈 수 있는 최대 횟수'),
    ('DS_PREVIEW_MAX_BYTES', 'preview_max_bytes', 20_000_000, int, 8, '작업기가 올리는 미리보기 PNG 최대 바이트'),
    ('DS_PREVIEW_META_MAX', 'preview_meta_max', 262144, int, 1024, '작업기가 보내는 미리보기 정보 JSON 최대 바이트'),
    ('DS_PREVIEW_POLL_SEC', 'preview_poll', 2, int, 1, '미리보기 상태 조회 권장 간격 초(poll_after_sec)'),
    # wave7: 다운로드 확인 화면·다운로드(/d/…)는 일반 IP 한도와 따로 (같은 사무실 IP의 회원 여럿)
    ('DS_RATE_DOWNLOAD_PER_MIN', 'rate_download', 30, int, 0, '로그인 회원별 분당 /d/ 요청 수(확인 화면·다운로드·재발급 단추, 일반 IP·회원 한도 대신, 0=끔)'),
    ('DS_RATE_DOWNLOAD_IP_PER_MIN', 'rate_download_ip', 600, int, 0, 'IP별 분당 /d/ 요청 수(로그인 회원, 한 사무실 상한, 0=끔). 비로그인은 DS_RATE_IP_PER_MIN'),
    ('DS_RATE_DOWNLOAD_FAIL_PER_MIN', 'rate_download_fail', 5, int, 0, '회원별 분당 틀린 /d/ 링크(서명 틀림·남의 작업) 수. 넘으면 그 회원의 /d/ 요청을 잠시 429(0=끔)'),
    ('DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN', 'rate_download_fail_ip', 10, int, 0, 'IP별 분당 틀린 /d/ 링크 수. 넘으면 그 IP의 /d/ 요청을 잠시 429(0=끔)'),
    ('DS_PREVIEW_REQUIRED', 'preview_required', 0, int, 0, '1이면 발급 요청에 preview_id와 ack_preview:true가 꼭 있어야 함(D30, 편집기 반영 뒤 켤 것)'),
    # wave8: "준비 중"(승인 전) 상품 화면 조회 수(D35 5번, 회원 번호 없이 상품·날짜별)
    ('DS_PENDING_VIEWS_KEEP_DAYS', 'pending_views_keep_days', 90.0, float, 1, '"준비 중" 상품 조회 수(상품·날짜별 건수만) 보관 일'),
]


def _env_num(name, default, cast=float, lo=None):
    v = os.environ.get(name)
    if v is None or v == '':
        return default
    if cast is str:
        return v
    try:
        x = cast(v)
    except ValueError:
        sys.exit('%s 값이 숫자가 아닙니다' % name)
    if cast is float and not math.isfinite(x):
        sys.exit('%s 값이 숫자가 아닙니다' % name)
    if lo is not None and x < lo:
        sys.exit('%s 값은 %s 이상이어야 합니다' % (name, lo))
    return x


def settings_table():
    rows = ['| 환경변수 | 기본값 | 설명 |', '|---|---|---|']
    for env, _, d, _, _, desc in SETTINGS:
        rows.append('| `%s` | `%s` | %s |' % (env, d, desc))
    rows.append('| `DS_IMAGE_MAX_BYTES`, `DS_IMAGE_MAX_PIXELS` | `20000000`, `50000000` | 그림 파일 바이트·화소 수(ds_config.py 공통 설정) |')
    return '\n'.join(rows)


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
    admin_key = os.environ.get('DS_ADMIN_KEY', '')
    if admin_key:          # 선택. 없으면 관리자 화면 꺼짐
        if len(admin_key) < 32:
            sys.exit('DS_ADMIN_KEY 는 32자 이상이어야 합니다')
        vals['DS_ADMIN_KEY'] = admin_key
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
    st = {key: _env_num(env, d, cast, lo) for env, key, d, cast, lo, _ in SETTINGS}
    tiers = tuple(t.strip() for t in st['issue_tiers'].split(',') if t.strip())
    if not tiers or any(t not in TIERS for t in tiers):
        sys.exit('DS_ISSUE_TIERS 값은 %s 중에서 쉼표로' % ', '.join(TIERS))
    for k in ('recheck_url', 'login_url'):
        if st[k] and (not st[k].startswith('https://') or any(ord(c) < 0x21 or ord(c) > 0x7e for c in st[k])):
            sys.exit('DS_%s 는 https:// 로 시작하는 주소여야 합니다' % k.upper())
    st['issue_tiers'] = tiers
    pt = st['preview_tiers'].strip()
    if not pt:
        st['preview_tiers'] = tiers
    elif pt == 'all':
        st['preview_tiers'] = TIERS
    else:
        pts = tuple(t.strip() for t in pt.split(',') if t.strip())
        if not pts or any(t not in TIERS for t in pts):
            sys.exit('DS_PREVIEW_TIERS 값은 비우거나 all 또는 %s 중에서 쉼표로' % ', '.join(TIERS))
        st['preview_tiers'] = pts
    if st['template_dir'] and not os.path.isdir(st['template_dir']):
        sys.exit('DS_TEMPLATE_DIR 폴더가 없습니다')
    subs = tuple(x.strip() for x in st['admin_subs'].split(',') if x.strip())
    if any(not SUB_RE.match(x) for x in subs):
        sys.exit('DS_ADMIN_SUBS 형식 오류(회원 번호를 쉼표로)')
    st['admin_subs'] = subs
    if st['disk_free_alert'] >= 1:
        sys.exit('DS_DISK_FREE_ALERT 는 0~1 사이 비율(예: 0.1)')
    if st['rights_terms_version'] and not TERMS_RE.match(st['rights_terms_version']):
        sys.exit('DS_RIGHTS_TERMS_VERSION 형식 오류(영숫자 . _ - 20자 이하)')
    if st['terms_version'] and not TERMS_RE.match(st['terms_version']):
        sys.exit('DS_TERMS_VERSION 형식 오류(영숫자 . _ - 20자 이하)')
    dev_auth = os.environ.get('DS_DEV_AUTH') == '1'
    # D40: 운영 모드(약관 필수 DS_TERMS_REQUIRED=1, 개발 인증 아님)는 확정된 약관·권리 확인 판으로만 뜬다. 개발·시험(약관 필수 0 또는 DS_DEV_AUTH=1)은 허용
    if st['terms_required'] and not dev_auth:
        bad = [n for n, v in (('DS_TERMS_VERSION', st['terms_version']), ('DS_RIGHTS_TERMS_VERSION', st['rights_terms_version'])) if not terms_final(v)]
        if bad:
            sys.exit('운영 모드(DS_TERMS_REQUIRED=1)에서는 확정된 약관 판이 필요합니다: %s 값이 비어 있거나 draft로 시작합니다(D40). '
                     '사용자 확정판의 판 번호(예: 2027-01-v1)를 넣으세요. 개발·시험은 DS_TERMS_REQUIRED=0' % ', '.join(bad))
    if st['jobs_list_default'] > st['jobs_list_max']:
        sys.exit('DS_JOBS_LIST_DEFAULT 는 DS_JOBS_LIST_MAX 이하여야 합니다')
    st['limits'] = {t: (st.get('lim_%s_month' % t, 0), st.get('lim_%s_day' % t, 0)) for t in tiers}
    img_bytes, img_px = 20_000_000, 50_000_000
    render_cfg = None      # ds_config 값(도련·크기·페이지 한도) — 접수 범위를 렌더와 같게 (render_range_error)
    if _ds_config is not None:
        try:
            dc = _ds_config.load()
            img_bytes, img_px = int(dc['image_max_bytes']), int(dc['image_max_pixels'])
            render_cfg = dc
        except Exception as e:
            sys.exit('ds_config 설정 오류: %s' % e)
    else:
        img_bytes = _env_num('DS_IMAGE_MAX_BYTES', img_bytes, int, 1)
        img_px = _env_num('DS_IMAGE_MAX_PIXELS', img_px, int, 1)
    if img_bytes < 8 or img_px < 1:
        sys.exit('DS_IMAGE_MAX_BYTES, DS_IMAGE_MAX_PIXELS 값이 너무 작습니다')
    CFG.update(st)
    CFG.update(data=data, worker_tokens=keys('DS_WORKER_TOKEN'), wizhome_keys=keys('DS_WIZHOME_KEY'),
               session_keys=keys('DS_SESSION_KEY'), link_keys=keys('DS_LINK_KEY'),
               iss=os.environ.get('DS_TOKEN_ISS', 'wizhome'), dev_auth=dev_auth,
               trust_proxy=bool(st['trust_proxy']), image_edits=bool(st['image_edits']),
               img_max_bytes=img_bytes, img_max_pixels=img_px, catalog=cat, admin_key=admin_key, render_cfg=render_cfg)


DECODE_SEM = threading.BoundedSemaphore(2)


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
    global DECODE_SEM
    if len(sys.argv) > 1 and sys.argv[1] == 'devtoken':
        return devtoken(sys.argv[2:])
    if len(sys.argv) > 1 and sys.argv[1] == 'settings':
        return print(settings_table())
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8800); ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--data', default='./queue_data')
    a = ap.parse_args()
    load_config(a.data)
    try:
        load_templates()
    except OSError:
        sys.exit('화면 틀(tools/ds_web/*.html)을 찾을 수 없습니다')
    DECODE_SEM = threading.BoundedSemaphore(CFG['decode_conc'])
    H.timeout = CFG['io_timeout']
    os.makedirs(files_dir(), exist_ok=True)
    for fn in os.listdir(files_dir()):   # 지난번에 끊긴 업로드 임시 파일 정리
        if fn.endswith('.part'):
            remove_file(os.path.join(files_dir(), fn))
    if os.path.isdir(previews_dir()):     # 끊긴 미리보기 업로드 임시 파일
        for fn in os.listdir(previews_dir()):
            if fn.endswith('.part'):
                remove_under(previews_dir(), os.path.join(previews_dir(), fn))
    tmpd = os.path.join(assets_root(), 'tmp')
    if os.path.isdir(tmpd):
        for fn in os.listdir(tmpd):
            remove_under(tmpd, os.path.join(tmpd, fn))
    init_db()
    expire_sweep()
    threading.Thread(target=sweeper, daemon=True).start()
    srv = Server((a.host, a.port), H, CFG['max_conn'])
    if CFG['dev_auth']:
        print('경고: 개발용 인증 켜짐 (DS_DEV_AUTH=1) — X-User 헤더를 그대로 믿습니다. 실서비스에서 쓰지 마세요', flush=True)
    if CFG['admin_key']:
        print('관리자 화면 켜짐: /admin (DS_ADMIN_KEY%s)' % (', 관리자 회원 %d명' % len(CFG['admin_subs']) if CFG['admin_subs'] else ''), flush=True)
    if (CFG['terms_required'] or CFG['terms_version']) and not terms_info()['ready']:
        print('주의: 약관 판이 확정되지 않았습니다(빈 값 또는 draft) — 개발·시험 전용, 운영에 쓰지 마세요(D40)', flush=True)
    if CFG['image_edits']:
        print('주의: 그림 바꾸기 발급 접수 켜짐 (DS_IMAGE_EDITS=1) — 렌더 격리(A19)가 끝난 뒤에만 켜세요', flush=True)
    print('디스 대기열 서버 %s:%d (기간 %ds, 횟수 %d)' % (a.host, srv.server_address[1], CFG['ttl'], CFG['max_dl']), flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    main()
