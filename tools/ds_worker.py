#!/usr/bin/env python3
"""디스(DS) 로컬 작업기: 웹 대기열에서 작업을 가져와(pull) render_job.py로 인쇄 PDF를 만들고 결과를 올린다.

로컬 서버에서 실행합니다. 밖으로만 통신하므로 공유기 포트를 열 필요가 없습니다. 표준 라이브러리만 씁니다.

  DS_WORKER_TOKEN=토큰 python3 -I tools/ds_worker.py --server https://웹서버 --catalog catalog.json --out endprintfile

catalog.json: 상품 번호 -> 원본 파일. 웹에서 온 요청은 파일 경로를 직접 지정할 수 없고, 반드시 이 목록으로만 원본을 찾는다.
  옛 형식 {"P1": {"type": "ai", "path": "/원본/677252W.ai"}} 과 PLAN 2.2 형식({"primary", "sources", "editable", …}) 모두 읽는다.

처리 순서 (PLAN A17, A18)
  1. 점유(claim)  2. 받은 명세를 ds_spec.validate로 다시 검증(실패 = 재시도 없이 실패 보고)
  3. ds_spec.to_render_job으로 렌더 명세(원본 경로는 로컬 카탈로그에서만)  4. render_job.py 실행(시간 제한, 점유 연장)
  5. 결과는 --result-json 파일로 받는다(옛 render_job은 출력 문장으로 대체)  6. 메타 선전송 → PDF 흘려 올리기(SHA-256)
  일시적 실패(시간 초과, 비정상 종료, 업로드 끊김·거절)는 DS_WORKER_RETRY_DELAYS 간격으로 재시도하고, 상한을 넘으면 실패 보고.
  업로드 실패 뒤 재시도는 다시 렌더하지 않고 이미 만든 PDF를 올린다. 시도 횟수는 --state 폴더에 남아 재시작·재점유에도 이어진다.

환경변수
  DS_WORKER_TOKEN            작업기 토큰(필수)
  DS_LEASE_SEC               대기열의 점유 제한(초, 기본 600). 대기열 서버와 같은 값으로
  DS_WORKER_HEARTBEAT_SEC    점유 연장 간격(초, 기본 60)
  DS_WORKER_RENDER_TIMEOUT   렌더 1회를 강제로 끝내는 시간(초). 기본: 렌더 자체 상한(DS_RENDER_TIMEOUT, 기본 1800) + 120.
                             렌더가 먼저 스스로 멈춰 결과 파일(retryable)을 남기도록 렌더 상한보다 길게 둔다(짧으면 시작 때 경고).
                             서버가 점유 연장을 모르면 점유 제한보다 짧게 자동 축소
  DS_WORKER_RETRY_DELAYS     재시도 간격(초, 쉼표, 기본 "60,300,900" = 3회 재시도)
  DS_WORKER_MAX_BACKOFF      서버 무응답 시 최대 대기(초, 기본 60)
  DS_WORKER_NAME             생존 신호에 보낼 작업기 이름(기본: 호스트 이름)
  DS_WORKER_ASSET_DIR        (개발용) 회원 그림이 미리 놓인 로컬 폴더. 주면 대기열에서 받지 않고 이 폴더에서 가져온다
  DS_IMAGE_MAX_SIDE          회원 그림 긴 변 최대(px, 기본 10000). 파일 크기·화소 수는 ds_config(DS_IMAGE_MAX_BYTES/PIXELS)
  DS_WORKER_CRASH_MAX        렌더가 결과 파일 없이 죽은(메모리 부족 가능) 횟수가 이만큼이면 재시도를 멈추고 보류로 보고(기본 2)
  DS_WORKER_PREVIEW_TIMEOUT  미리보기(kind "preview") 렌더 1회 제한(초, 기본 120)
  DS_WORKER_PREVIEW_RETRIES  미리보기 일시적 실패의 즉시 재시도 횟수(기본 1, 기다리지 않음)

미리보기(A40, D30): 대기열이 claim 응답에 "kind":"preview"를 주면 같은 검증·렌더 명세로 render_job.py --preview를 돌려
  PNG(긴 변 1200px 이하)와 칸별 문제 좌표를 만든 뒤 POST /api/worker/<id>/preview_meta(JSON) → PUT /api/worker/<id>/preview(PNG)로
  올린다. PDF는 만들지도 보관하지도 않는다. 계약은 docs/notes/wave5-R.md.

회원 그림(A21): edits.images[{name, asset_id}]의 그림은 GET /api/worker/assets/<asset_id>(작업기 토큰)로 작업 임시 폴더
  안에 받는다 → 크기 한도·X-Content-SHA256·머리 바이트(PNG/JPEG)와 Content-Type 일치 확인 → ds_spec.resolve_asset으로
  작업폴더/assets/에 두고 렌더 명세에 연결 → Pillow로 화소 한도를 건 채 끝까지 디코딩해 확인(pypdf로는 열지 않음).
  렌더가 끝나면 임시 폴더째 지운다. 회원이 보낸 값은 번호 형식(ds_spec.ASSET_ID_RE)을 통과한 것만 파일 이름이 된다.

점유 연장: POST /api/worker/heartbeat {"worker","jobs"} → 200 {"ok":true,"lost":[…]}. 404·405면 서버가 모르는 것으로 보고
  렌더 제한을 점유 제한보다 짧게 줄인다(작업마다 다시 확인하므로 서버를 올리면 저절로 풀림). lost에 이 작업이 있으면
  렌더·그림 받기·업로드를 그 자리에서 멈추고 올리지 않는다.
  DS_WORKER_WORK             작업 전용 폴더(--work와 같음). 작업마다 그 안에 dsw_… 폴더를 만들고 render_job.py도
                             --work <dsw_…/render>로 실행한다(렌더 임시 파일이 시스템 /tmp에 흩어지지 않게).
                             기본: 시도 기록 폴더(--state) 안의 work/. 옛 이름 DS_WORKER_TMP도 읽는다.
                             시작할 때와 한 시간마다, 작업기가 강제 종료돼 남은 dsw_… 중 DS_WORK_STALE_HOURS(기본 24)보다
                             오래된 것을 지운다(회원 글자가 든 job.json이 남지 않게).

시작 점검(렌더 필수 설정): render_job.py는 DS_ICC(CMYK ICC 파일)가 없으면 모든 작업을 실패시킨다(A06).
  작업기는 시작할 때 ds_config로 같은 설정을 읽어 DS_ICC가 없거나, 파일이 없거나 읽을 수 없거나, CMYK 프로파일이
  아니면 작업을 하나도 가져오지 않고 그 이유를 알리며 끝난다(회원 작업을 실패로 만들지 않게).
  시험용 DS_ALLOW_NO_ICC=1이면 경고만 한다.
  D39(A48): 글꼴 대응표의 라이선스 미확인 글꼴 수와 DS_FONT_LICENSE_STRICT 값을 한 줄로 남긴다(시작을 막지는 않음).
  D34(A43): DS_OVERLAP_ACTION이 warn(또는 off)이면 run 시작 때 GET /api/config의 preview.required를 읽어, 참이 아니면
  (거짓, 404·키 없음 등 값을 알려 주지 않는 옛 서버 포함) 작업을 하나도 가져오지 않고 끝난다. 서버에 닿지 못하면 3번 묻고 끝낸다.
  쉬는 동안 한 시간마다 다시 확인해 서버가 필수를 끄면 끝난다(systemd가 다시 띄우면 시작 점검에서 다시 멈춤).
"""
import argparse, datetime, hashlib, http.client, json, os, re, shutil, signal, socket, subprocess, sys, tempfile, threading, time
import urllib.error, urllib.parse, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import ds_config      # noqa: E402  (회원 그림 한도: image_max_bytes, image_max_pixels — 읽기만)
import ds_spec        # noqa: E402  (편집 명세 검증, 렌더 명세 변환)
import make_catalog   # noqa: E402  (source_of: 옛·새 카탈로그 형식)

MARKER = '.ds_endprintfile'          # ds_cleanup.py가 확인하는 표식 파일
CLAIM_KEYS = {'id', 'kind', 'reissue', 'sha256', 'issue_id', 'reissue_req', 'spec_sha256'}   # 대기열 claim 응답에서 명세 밖에 허용하는 항목
CLAIM_FEATURES = ['reissue_req', 'preview']     # claim 때 알리는 기능: 재발급 요청 일련번호, 미리보기 작업(kind "preview")
PREVIEW_MAX_BYTES = 20 * 1024 * 1024             # 미리보기 PNG 상한(긴 변 1200px라 보통 1MB 안쪽)
SHA_RE = re.compile(r'[0-9a-f]{64}')
NET_ERRORS = (OSError, http.client.HTTPException)   # urllib.error.URLError, 시간 초과, 연결 끊김 포함
CHUNK = 1 << 20
IMAGE_TYPES = {'image/png': 'PNG', 'image/jpeg': 'JPEG'}   # 대기열이 주는 인쇄용 사본의 형식(D20)


class Permanent(Exception):
    """재시도해도 결과가 같은 실패(명세 오류, 카탈로그 없음, 검사 불합격 등). hold=True면 '보류'로 보고"""
    def __init__(self, msg, hold=False):
        super().__init__(msg)
        self.hold = hold


class Transient(Exception):
    """일시적 실패(시간 초과, 메모리 부족, 업로드 끊김·거절). keep_pdf=False면 다음 시도에서 다시 렌더"""
    def __init__(self, msg, keep_pdf=True):
        super().__init__(msg)
        self.keep_pdf = keep_pdf


class Crash(Transient):
    """렌더 과정이 결과 파일 없이 끝남(신호로 죽음 등). 커널 OOM·systemd MemoryMax의 SIGKILL이면 render_job이 스스로 기록할 수 없다.
    같은 작업은 다시 해도 같을 가능성이 커서 DS_WORKER_CRASH_MAX번째에는 재시도를 멈추고 보류(운영자 확인)로 보고한다."""
    def __init__(self, msg):
        super().__init__(msg, keep_pdf=False)


class LeaseLost(Exception):
    """대기열이 이 작업의 점유를 다른 쪽에 넘겼다고 알려 옴"""


RENDER_GRACE_SEC = 120.0     # 작업기의 강제 종료 시간 = 렌더 자체 상한 + 이 값
POLICY_TRIES = 3             # D34 짝 규칙: 시작 때 GET /api/config를 묻는 횟수(서버에 닿지 못할 때)
POLICY_RECHECK_SEC = 3600    # D34 짝 규칙: 쉬는 동안 다시 확인하는 간격(초)


def font_license_line(cfg=None):
    """D39 6번 ③(A48): 작업기 시작 때 남기는 한 줄. 대응표의 라이선스 미확인 글꼴 수와 DS_FONT_LICENSE_STRICT.
    대응표를 읽지 못하면 그 사실(렌더가 모두 실패하므로 경고)"""
    cfg = cfg if cfg is not None else ds_config.load()
    strict = ds_config.font_license_strict(cfg)
    try:
        t = ds_config.load_font_table(cfg)
    except ds_config.ConfigError as e:
        return '경고: 글꼴 대응표를 읽지 못했습니다(글자를 바꾸는 렌더가 실패함): %s' % e
    fonts = t['fonts']
    srv = [f for f in fonts if f['server']]
    bad_srv = [f['id'] for f in srv if not f['license_checked']]
    n_bad = sum(1 for f in fonts if not f['license_checked'])
    return ('%s: 글꼴 라이선스 미확인 %d개/전체 %d개(인쇄 경로 서버 글꼴 %d개 중 %d개 미확인%s), DS_FONT_LICENSE_STRICT=%s(%s)' % (
        '경고' if strict and bad_srv else '알림', n_bad, len(fonts), len(srv), len(bad_srv),
        (': ' + ', '.join(bad_srv[:6])) if bad_srv else '', '1' if strict else '0',
        '바꾼 칸에 미확인 글꼴이 쓰이면 보류' if strict else '기록만, 개발용'))


def check_render_env(env=None):
    """render_job.py가 반드시 필요로 하는 설정을 작업기 시작 때 확인한다. -> (ds_config 값, 경고 목록).
    고칠 때까지 모든 렌더가 실패하는 설정 문제는 SystemExit(이유)로 알린다(작업을 가져와 실패시키지 않게)."""
    try:
        cfg = ds_config.load(env)
    except ds_config.ConfigError as e:
        raise SystemExit('렌더 설정 오류(ds_config): %s — 고칠 때까지 작업기를 시작하지 않습니다' % e)
    warns = []
    icc = cfg.get('icc')
    if icc:
        if not os.path.isfile(icc):
            raise SystemExit('DS_ICC 파일이 없습니다: %s — 인쇄소 CMYK ICC 경로를 확인하세요(없으면 모든 렌더가 실패)' % icc)
        if not os.access(icc, os.R_OK):
            raise SystemExit('DS_ICC 파일을 읽을 수 없습니다(권한): %s — 작업기 계정이 읽을 수 있어야 합니다' % icc)
        try:
            with open(icc, 'rb') as f:
                head = f.read(128)
        except OSError as e:
            raise SystemExit('DS_ICC 파일을 읽지 못했습니다: %s (%s)' % (icc, type(e).__name__))
        if len(head) < 128 or head[36:40] != b'acsp':
            raise SystemExit('DS_ICC 가 ICC 프로파일이 아닙니다: %s' % icc)
        if head[16:20] != b'CMYK':
            raise SystemExit('DS_ICC 가 CMYK 프로파일이 아닙니다(색 공간 %r): %s — 인쇄소 CMYK 출력 프로파일을 주세요'
                             % (head[16:20].decode('latin1').strip(), icc))
        # D29(A38): 해시 고정. 다르거나, 운영인데 고정이 없거나, 시험용(Ghostscript) 프로파일이면 작업을 가져가지 않는다
        try:
            with open(icc, 'rb') as f:
                data = f.read()
        except OSError as e:
            raise SystemExit('DS_ICC 파일을 읽지 못했습니다: %s (%s)' % (icc, type(e).__name__))
        sha, prob = ds_config.icc_pin_problem(cfg, icc, data)
        if prob:
            raise SystemExit(prob + ' — 고칠 때까지 작업기를 시작하지 않습니다')
        if not cfg.get('icc_sha256'):
            warns.append('경고: DS_ICC_DEV=1(개발·시험)로 ICC 해시 고정 없이 렌더합니다(파일 해시 %s) — 운영에서는 DS_ICC_SHA256을 설정하세요' % sha)
    elif cfg.get('pdfx') != 'none':
        if cfg.get('allow_no_icc'):         # ds_config가 DS_ICC_DEV=1 없이는 거부한다(D29 5번)
            warns.append('경고: DS_ICC 없이 DS_ALLOW_NO_ICC=1(시험용)로 렌더합니다 — 출력 의도 없음, 운영에서는 쓰지 마세요')
        else:
            raise SystemExit('DS_ICC 가 설정되지 않았습니다. render_job.py는 CMYK ICC(D02) 없이는 모든 작업을 실패시킵니다. '
                             '작업기 환경 파일(/etc/ds/worker.env)에 DS_ICC=/경로/인쇄소_CMYK.icc 를 넣으세요')
    return cfg, warns


# ------------------------------------------------------------ 설정
def _env_num(name, default, cast=float, lo=None):
    v = os.environ.get(name)
    if v is None or v.strip() == '':
        return default
    try:
        x = cast(v)
    except ValueError:
        raise SystemExit('%s 값이 숫자가 아닙니다' % name)
    if lo is not None and x < lo:
        raise SystemExit('%s 값은 %s 이상이어야 합니다' % (name, lo))
    return x


def _env_delays(name, default):
    v = os.environ.get(name)
    if v is None or v.strip() == '':
        return list(default)
    try:
        out = [float(x) for x in v.split(',') if x.strip() != '']
    except ValueError:
        raise SystemExit('%s 형식 오류 (예: 60,300,900)' % name)
    if any(x < 0 for x in out):
        raise SystemExit('%s 값은 0 이상이어야 합니다' % name)
    return out


def public_error(msg, limit=300):
    """회원 화면에 보일 수 있는 실패 사유: 로컬 경로를 지우고 길이를 줄인다"""
    s = str(msg)
    s = re.sub(r"(?:[A-Za-z]:)?[\\/](?:[^\s'\"\\/]+[\\/])+[^\s'\",)]*", '<경로>', s)   # 두 단계 이상인 경로만
    s = ''.join(ch if ch >= ' ' or ch == '\n' else ' ' for ch in s)
    return s[:limit]


def call(url, method='GET', data=None, headers=None, timeout=60):
    """-> (상태 코드, 본문). 네트워크 오류는 NET_ERRORS로 올라간다"""
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b''
        return e.code, body


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(CHUNK), b''):
            h.update(b)
    return h.hexdigest()


def inside(path, base):
    rp, rb = os.path.realpath(path), os.path.realpath(base)
    return os.path.commonpath([rp, rb]) == rb


def atomic_json(path, obj):
    d = os.path.dirname(path)
    fd, tmp = tempfile.mkstemp(dir=d, prefix='.tmp_', suffix='.json')
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            json.dump(obj, f, ensure_ascii=False, indent=1)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try: os.remove(tmp)
        except OSError: pass
        raise


# ------------------------------------------------------------ 시도 기록 (재시작·재점유에도 횟수가 이어지게)
class Ledger:
    KEEP_SEC = 30 * 86400

    def __init__(self, state_dir):
        self.dir = state_dir
        os.makedirs(state_dir, exist_ok=True)
        self.path = os.path.join(state_dir, 'attempts.json')
        self.lock = threading.Lock()
        try:
            with open(self.path, encoding='utf8') as f:
                d = json.load(f)
            self.d = d if isinstance(d, dict) else {}
        except (OSError, ValueError):
            self.d = {}
        now = time.time()
        self.d = {k: v for k, v in self.d.items() if isinstance(v, dict) and now - v.get('updated', 0) < self.KEEP_SEC}

    def get(self, jid):
        with self.lock:
            return dict(self.d.get(jid) or {'attempts': 0, 'errors': []})

    def update(self, jid, **kw):
        with self.lock:
            e = self.d.setdefault(jid, {'attempts': 0, 'errors': []})
            e.update(kw)
            e['updated'] = time.time()
            atomic_json(self.path, self.d)
            return dict(e)

    def fail_once(self, jid, msg, keep_pdf=True, crash=False):
        with self.lock:
            e = self.d.setdefault(jid, {'attempts': 0, 'errors': []})
            e['attempts'] = int(e.get('attempts', 0)) + 1
            if crash:
                e['crashes'] = int(e.get('crashes', 0)) + 1
            e['errors'] = (list(e.get('errors') or []) + [public_error(msg, 200)])[-5:]
            if not keep_pdf:
                e.pop('folder', None); e.pop('sha256', None)
            e['updated'] = time.time()
            atomic_json(self.path, self.d)
            return e['attempts']

    def done(self, jid):
        with self.lock:
            if self.d.pop(jid, None) is not None:
                atomic_json(self.path, self.d)


# ------------------------------------------------------------ 점유 연장(생존 신호)
class Heartbeat(threading.Thread):
    """작업 하나를 처리하는 동안(렌더, 업로드, 재시도 대기) 주기적으로 점유를 연장한다"""
    def __init__(self, worker, jid):
        super().__init__(daemon=True)
        self.w, self.jid = worker, jid
        self.stop_ev = threading.Event()
        self.lost = threading.Event()

    def run(self):
        while not self.stop_ev.wait(self.w.hb_interval()):
            if self.w.heartbeat([self.jid]) == 'lost':
                self.lost.set()

    def stop(self):
        self.stop_ev.set()


class LeaseGuard:
    """업로드 본문 읽기 도우미: 보내는 도중 점유를 잃었다는 알림이 오면 그 자리에서 멈춘다(남의 점유에 올리지 않게)"""
    def __init__(self, f, hb):
        self.f, self.hb = f, hb

    def read(self, n=-1):
        if self.hb is not None and self.hb.lost.is_set():
            raise LeaseLost()
        return self.f.read(n)


# ------------------------------------------------------------ 작업기
class Worker:
    def __init__(self, server, catalog_path, out, *, render=None, state=None, timeout=None, interval=5.0,
                 sleep=time.sleep, log=None, token=None, asset_dir=None, tmp_dir=None, check_env=True):
        self.server = server.rstrip('/')
        tok = token if token is not None else os.environ.get('DS_WORKER_TOKEN', '')
        if not tok:
            raise SystemExit('DS_WORKER_TOKEN 환경변수를 설정하세요')
        self.auth = {'Authorization': 'Bearer ' + tok}
        self.catalog_path = catalog_path
        self._cat, self._cat_mtime = None, None
        self.out = os.path.abspath(out)
        self.render_prog = render or os.environ.get('DS_WORKER_RENDER') or os.path.join(HERE, 'render_job.py')
        self.log = log or (lambda *a: print(*a, flush=True))
        # 렌더 필수 설정(DS_ICC 등) 점검: 틀리면 작업을 가져오기 전에 이유를 알리고 끝낸다
        if check_env:
            rcfg, warns = check_render_env()
            for m in warns:
                self.log(m)
            self.log(font_license_line(rcfg))          # D39 6번 ③(A48): 미확인 글꼴 수를 한 줄로
        else:
            try:
                rcfg = ds_config.load()
            except ds_config.ConfigError:
                rcfg = {}
        # D34(A43): 겹침을 경고만(warn) 하거나 끈(off) 작업기는 서버가 미리보기를 필수로 요구할 때만 일한다(run 시작 때 확인)
        self.overlap_action = rcfg.get('overlap_action') or 'hold'
        self._last_policy = 0.0
        self.render_limit = float(rcfg.get('render_timeout') or 1800)      # render_job 자체 시간 상한
        self.work_stale_hours = float(rcfg.get('work_stale_hours') or 24)
        self.lease = _env_num('DS_LEASE_SEC', 600.0, float, 1)
        self.hb_sec = _env_num('DS_WORKER_HEARTBEAT_SEC', 60.0, float, 0.05)
        # 강제 종료 시간은 렌더 자체 상한보다 길게: 렌더가 먼저 멈춰 result-json(retryable)을 남기게 한다
        self.render_timeout = float(timeout) if timeout else _env_num('DS_WORKER_RENDER_TIMEOUT', self.render_limit + RENDER_GRACE_SEC, float, 1)
        if self.render_timeout <= self.render_limit:
            self.log('경고: 작업기 렌더 제한(%gs)이 렌더 자체 상한 DS_RENDER_TIMEOUT(%gs) 이하입니다. 렌더가 결과 파일을 남기기 전에 '
                     '강제 종료될 수 있습니다(%gs 이상 권장)' % (self.render_timeout, self.render_limit, self.render_limit + RENDER_GRACE_SEC))
        self.delays = _env_delays('DS_WORKER_RETRY_DELAYS', (60, 300, 900))
        self.crash_max = int(_env_num('DS_WORKER_CRASH_MAX', 2, int, 1))
        self.preview_timeout = _env_num('DS_WORKER_PREVIEW_TIMEOUT', 120.0, float, 1)
        self.preview_retries = int(_env_num('DS_WORKER_PREVIEW_RETRIES', 1, int, 0))
        self.max_backoff = _env_num('DS_WORKER_MAX_BACKOFF', 60.0, float, 0.01)
        # 대기열은 이름을 출력할 수 있는 ASCII 64자로만 받는다(그 밖의 글자는 _로)
        self.name = re.sub(r'[^\x21-\x7e]', '_', os.environ.get('DS_WORKER_NAME') or socket.gethostname() or 'ds-worker')[:64]
        self.asset_dir = asset_dir if asset_dir is not None else (os.environ.get('DS_WORKER_ASSET_DIR') or None)
        self._tmp_given = tmp_dir if tmp_dir is not None else (os.environ.get('DS_WORKER_WORK') or os.environ.get('DS_WORKER_TMP') or None)
        self.image_max_side = _env_num('DS_IMAGE_MAX_SIDE', 10000, int, 1)
        self.interval = float(interval)
        self.sleep = sleep
        self._last_stale = 0.0
        self.hb_supported = None       # None = 아직 모름, True/False
        self._last_idle_hb = 0.0
        self.backoff = 0.0              # 서버 무응답 시 대기(초), 응답이 오면 0
        self._caps = None
        self.prepare_out()
        self.ledger = Ledger(state or os.path.join(self.out, '.ds_worker'))
        self.tmp_dir = self.prepare_work(self._tmp_given or os.path.join(self.ledger.dir, 'work'))
        if self.asset_dir:
            self.log('경고: DS_WORKER_ASSET_DIR(개발용)이 설정되어 회원 그림을 대기열이 아니라 로컬 폴더에서 가져옵니다')

    # ---- 준비
    def prepare_out(self):
        """결과 폴더 준비. 새로 만든 빈 폴더에만 표식 파일을 둔다(이미 있는 다른 폴더를 정리 대상으로 만들지 않도록)"""
        if os.path.islink(self.out):
            raise SystemExit('--out 이 심볼릭 링크입니다. 실제 폴더를 주세요')
        new = not os.path.exists(self.out)
        os.makedirs(self.out, exist_ok=True)
        mk = os.path.join(self.out, MARKER)
        if new or (not os.listdir(self.out)):
            with open(mk, 'w', encoding='utf8') as f:
                f.write('디스 endprintfile 폴더 표식 (ds_cleanup.py가 확인). 이 파일을 다른 폴더로 옮기지 마세요.\n')
        elif not os.path.lexists(mk):
            self.log('경고: 결과 폴더에 표식 파일(%s)이 없습니다. 정리(ds_cleanup.py)를 쓰려면 '
                     '`python3 -I tools/ds_cleanup.py init --out 폴더`로 만드세요' % MARKER)

    def prepare_work(self, path):
        """작업 전용 폴더: 없으면 700으로 만들고, 심볼릭 링크·쓸 수 없는 폴더는 거부, 남은 오래된 dsw_… 정리"""
        path = os.path.abspath(path)
        if os.path.islink(path):
            raise SystemExit('작업 폴더(--work)가 심볼릭 링크입니다. 실제 폴더를 주세요: %s' % path)
        try:
            os.makedirs(path, mode=0o700, exist_ok=True)
        except OSError as e:
            raise SystemExit('작업 폴더(--work)를 만들 수 없습니다: %s (%s)' % (path, type(e).__name__))
        if not os.path.isdir(path) or not os.access(path, os.W_OK | os.X_OK):
            raise SystemExit('작업 폴더(--work)에 쓸 수 없습니다: %s' % path)
        if os.path.realpath(path) == os.path.realpath(self.out):
            raise SystemExit('작업 폴더(--work)는 결과 폴더(--out)와 달라야 합니다')
        self.clean_stale_work(path)
        return path

    def clean_stale_work(self, path=None):
        """작업기가 강제 종료돼 남은 dsw_… 폴더 중 오래된 것(DS_WORK_STALE_HOURS) 지우기. 지운 수"""
        path = path or self.tmp_dir
        self._last_stale = time.monotonic()
        if not path or not self.work_stale_hours:
            return 0
        cut, n = time.time() - self.work_stale_hours * 3600, 0
        try:
            names = os.listdir(path)
        except OSError:
            return 0
        for name in names:
            p = os.path.join(path, name)
            try:
                if name.startswith('dsw_') and not os.path.islink(p) and os.path.isdir(p) and os.lstat(p).st_mtime < cut:
                    shutil.rmtree(p, ignore_errors=True)
                    n += 1
            except OSError:
                pass
        if n:
            self.log('알림: 작업 폴더에 남은 오래된 임시 폴더 %d개를 지웠습니다' % n)
        return n

    def catalog(self):
        """카탈로그를 읽는다(파일이 바뀌면 다시 읽음 — 며칠씩 도는 작업기를 재시작하지 않아도 되게)"""
        try:
            m = os.stat(self.catalog_path).st_mtime_ns
        except OSError:
            m = None
        if self._cat is None or (m is not None and m != self._cat_mtime):
            with open(self.catalog_path, encoding='utf8') as f:
                cat = json.load(f)
            if not isinstance(cat, dict):
                raise SystemExit('카탈로그 형식 오류')
            self._cat, self._cat_mtime = cat, m
        return self._cat

    def render_caps(self):
        """render_job.py가 --result-json/--work를 아는지 도움말로 확인(한 번만)"""
        if self._caps is None:
            try:
                r = subprocess.run([sys.executable, '-I', self.render_prog, '--help'], stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=60)
                txt = r.stdout.decode('utf8', 'replace')
            except Exception:
                txt = ''
            self._caps = {'result_json': '--result-json' in txt, 'work': '--work' in txt}
            if not self._caps['result_json']:
                self.log('알림: render_job.py에 --result-json이 없어 출력 문장으로 결과 폴더를 찾습니다(호환 경로)')
            if not self._caps['work']:
                self.log('알림: render_job.py에 --work가 없어 렌더 임시 파일이 시스템 임시 폴더에 생깁니다(호환 경로)')
        return self._caps

    # ---- 서버 통신
    def url(self, *parts):
        return self.server + '/' + '/'.join(urllib.parse.quote(p, safe='') for p in parts)

    def post_json(self, path_parts, obj, timeout=60):
        return call(self.url(*path_parts), 'POST', json.dumps(obj, ensure_ascii=False).encode('utf8'),
                    dict(self.auth, **{'Content-Type': 'application/json'}), timeout)

    def heartbeat(self, jobs):
        """-> 'ok' | 'lost' | 'unsupported' | 'error'.
        약속: POST /api/worker/heartbeat {"worker","jobs":[id]} → 200 {"ok":true,"lost":[id…]} (lost에 든 작업은 점유를 잃음)
              404 = 서버가 아직 모름(점유 연장 없음), 409 = jobs의 점유를 잃음"""
        try:
            st, body = self.post_json(['api', 'worker', 'heartbeat'], {'worker': self.name, 'jobs': list(jobs)}, timeout=30)
        except NET_ERRORS:
            return 'error'
        if st == 404 or st == 405:
            if self.hb_supported is not False:
                self.log('알림: 대기열이 점유 연장(/api/worker/heartbeat)을 지원하지 않습니다. '
                         '렌더 제한을 점유 제한(%ds)보다 짧게 줄이고, 재시도는 재점유 때 이어서 합니다' % self.lease)
            self.hb_supported = False
            return 'unsupported'
        if st == 409:
            self.hb_supported = True
            return 'lost'
        if st != 200:
            return 'error'
        try:
            d = json.loads(body or b'{}')
        except ValueError:
            d = None
        if not isinstance(d, dict) or d.get('ok') is not True:
            return 'error'          # 약속과 다른 응답: 연장됐다고 믿지 않고 지원 여부도 바꾸지 않는다
        self.hb_supported = True
        lease = d.get('lease')
        if isinstance(lease, (int, float)) and not isinstance(lease, bool) and 1 <= lease <= 86400 and lease != self.lease:
            self.log('알림: 대기열의 점유 제한 %gs를 따릅니다(DS_LEASE_SEC=%gs와 다름)' % (lease, self.lease))
            self.lease = float(lease)
        lost = d.get('lost')
        if isinstance(lost, list) and any(j in lost for j in jobs):
            return 'lost'
        return 'ok'

    def report_fail(self, jid, msg, hold=False):
        msg = public_error(msg)
        self.log('  %s %s: %s' % ('보류' if hold else '실패', jid, msg[:150]))
        for i in range(3):
            try:
                st, _ = self.post_json(['api', 'worker', jid, 'fail'], {'error': msg, 'hold': bool(hold)})
                if st < 500:
                    return st
            except NET_ERRORS as e:
                self.log('  실패 보고 연결 오류:', e)
            self.sleep(min(self.max_backoff, 2 ** i))
        return None

    def final_fail(self, jid, msg, hold=False, key=None):
        """실패·보류 보고. 기록은 지우지 않고 '끝남'으로 남겨, 같은 작업이 다시 와도 렌더하지 않는다(30일 뒤 정리)"""
        msg = public_error(msg)
        self.ledger.update(key or jid, final={'error': msg, 'hold': bool(hold)})
        self.report_fail(jid, msg, hold=hold)
        return 'hold' if hold else 'failed'

    def hb_interval(self):
        """연장 간격: 설정값, 단 점유 제한의 1/3을 넘지 않게(연장 한 번이 늦거나 실패해도 점유가 풀리지 않도록)"""
        return max(0.05, min(self.hb_sec, self.lease / 3.0))

    def effective_timeout(self):
        if self.hb_supported is not True:
            margin = min(120.0, self.lease * 0.25)
            return max(1.0, min(self.render_timeout, self.lease - margin))
        return self.render_timeout

    # ---- 작업 처리
    def process(self, job):
        """작업 1건. 반환: 'ready' | 'failed' | 'hold' | 'retry_later' | 'lost'. 예외를 밖으로 내보내지 않는다"""
        jid = job.get('id') if isinstance(job, dict) else None
        if not isinstance(jid, str) or not ds_spec.SAFE_JOB_ID_RE.fullmatch(jid):
            self.log('  작업 번호 형식 오류로 처리하지 않음: %r' % (str(jid)[:40],))
            return 'failed'
        if job.get('kind') == 'preview':
            return self.process_preview(job, jid)
        max_fail = 1 + len(self.delays)
        # 시도 기록 열쇠: 재발급은 차수마다 따로 센다(앞선 재발급의 실패 기록이 다음 재발급을 막지 않게)
        key = jid if job.get('kind') != 'reissue' else '%s-R%s' % (jid, str(job.get('reissue'))[:8])
        rq = job.get('reissue_req')
        if key != jid and isinstance(rq, int) and not isinstance(rq, bool) and rq > 0:
            key += '-q%d' % rq            # 서버가 요청 일련번호를 주면 그것으로 구분(시간 추정 불필요)
        hb = Heartbeat(self, jid)
        first = self.heartbeat([jid])          # 지원 여부 확인 겸 첫 연장
        if first == 'lost':
            return 'lost'
        if self.hb_supported is not False:     # 모름(연결 오류)이어도 시도는 계속
            hb.start()
        try:
            while True:
                rec = self.ledger.get(key)
                if rec.get('final') and key != jid and rq is None and time.time() - rec.get('updated', 0) > 3 * self.lease:
                    # 재발급 실패 뒤 회원이 나중에 다시 요청한 것(대기열은 같은 차수를 다시 줌): 처음부터
                    self.ledger.done(key)
                    rec = self.ledger.get(key)
                if rec.get('final'):
                    # 이미 실패로 끝낸 작업이 다시 왔다(실패 보고가 닿지 않았거나 점유가 풀린 뒤였음): 일하지 않고 다시 보고
                    f = rec['final']
                    self.report_fail(jid, f.get('error', '실패'), hold=bool(f.get('hold')))
                    return 'hold' if f.get('hold') else 'failed'
                if rec.get('attempts', 0) >= max_fail:
                    last = (rec.get('errors') or ['알 수 없음'])[-1]
                    return self.final_fail(jid, '%d회 시도 후 실패: %s' % (rec['attempts'], last), key=key)
                try:
                    self.attempt(job, jid, hb, key)
                    self.ledger.done(key)
                    return 'ready'
                except Permanent as e:
                    return self.final_fail(jid, str(e), hold=e.hold, key=key)
                except LeaseLost:
                    n = self.ledger.fail_once(key, '점유를 잃음(다른 작업기로 넘어감)')
                    self.log('  점유를 잃었습니다 %s (시도 %d/%d)' % (jid, n, max_fail))
                    return 'lost'
                except Crash as e:
                    n = self.ledger.fail_once(key, str(e), keep_pdf=False, crash=True)
                    crashes = int(self.ledger.get(key).get('crashes', 0))
                    self.log('  렌더 비정상 종료 %s (시도 %d/%d, 비정상 종료 %d/%d): %s' % (jid, n, max_fail, crashes, self.crash_max,
                                                                         public_error(e, 150)))
                    if crashes >= self.crash_max:
                        # 메모리 부족으로 죽는 작업은 다시 해도 같을 가능성이 크다: 재시도 대기를 다 쓰지 않고 운영자 확인(보류)으로
                        return self.final_fail(jid, '렌더 과정이 결과 없이 %d회 비정상 종료(메모리 부족 가능) — 운영자 확인 필요: %s'
                                               % (crashes, public_error(e, 150)), hold=True, key=key)
                except Transient as e:
                    n = self.ledger.fail_once(key, str(e), keep_pdf=e.keep_pdf)
                    self.log('  일시적 실패 %s (시도 %d/%d): %s' % (jid, n, max_fail, public_error(e, 150)))
                except Exception as e:     # 작업기 자체의 예상 못 한 오류도 횟수에 넣어 무한 반복을 막는다
                    n = self.ledger.fail_once(key, '작업기 내부 오류: %s' % type(e).__name__)
                    self.log('  작업기 내부 오류 %s (시도 %d/%d): %r' % (jid, n, max_fail, e))
                if n >= max_fail:
                    continue                       # 위에서 실패 보고
                if not self.hb_supported:
                    # 점유를 연장할 수 없으면 기다리는 동안 점유가 풀린다. 횟수만 남기고 손을 떼면
                    # 대기열이 점유 제한 뒤 다시 내주고, 그때 이어서 시도한다(상한은 기록으로 지킴)
                    return 'retry_later'
                delay = self.delays[n - 1]
                self.log('  %d초 뒤 다시 시도' % delay)
                if hb.lost.wait(delay):
                    self.ledger.fail_once(key, '점유를 잃음(재시도 대기 중)')
                    return 'lost'
        finally:
            hb.stop()

    # ---- 미리보기(A40, D30): PNG만 만들어 올린다. PDF·결과 폴더·발급 기록 없음
    def process_preview(self, job, jid):
        """미리보기 1건. 반환: 'preview' | 'failed' | 'lost'. 일시적 실패는 기다리지 않고 DS_WORKER_PREVIEW_RETRIES번 다시 한다
        (회원이 화면에서 기다리므로 발급 작업의 1·5·15분 재시도는 쓰지 않는다). 재시도 없는 실패(명세 오류 등)는 바로 보고."""
        hb = Heartbeat(self, jid)
        if self.heartbeat([jid]) == 'lost':
            return 'lost'
        if self.hb_supported is not False:
            hb.start()
        last = None
        try:
            for i in range(1 + self.preview_retries):
                try:
                    self.preview_once(job, jid, hb)
                    return 'preview'
                except Permanent as e:
                    self.report_fail(jid, '미리보기 실패: %s' % e)
                    return 'failed'
                except LeaseLost:
                    return 'lost'
                except Transient as e:          # Crash 포함
                    last = e
                    self.log('  미리보기 일시적 실패 %s (%d/%d): %s' % (jid, i + 1, 1 + self.preview_retries, public_error(e, 150)))
                except Exception as e:
                    last = e
                    self.log('  미리보기 작업기 내부 오류 %s: %r' % (jid, e))
            self.report_fail(jid, '미리보기 실패: %s' % public_error(last if isinstance(last, Transient) else
                                                                  '작업기 내부 오류: %s' % type(last).__name__))
            return 'failed'
        finally:
            hb.stop()

    def preview_once(self, job, jid, hb):
        caps = self.render_caps()
        if not caps['result_json']:
            raise Permanent('이 render_job.py는 미리보기를 지원하지 않습니다')
        work = tempfile.mkdtemp(prefix='dsw_', dir=self.tmp_dir)
        try:
            pj = {k: v for k, v in job.items() if k != 'spec_sha256'}
            pj['kind'] = 'new'                              # 검증은 발급과 똑같이(build_render_job)
            rj = self.build_render_job(pj, jid, work, hb)
            spec_sha = ds_spec.spec_hash(ds_spec.validate({k: job[k] for k in ds_spec.TOP_KEYS if k in job}, self.catalog()))
            want = job.get('spec_sha256')
            if want is not None and want != spec_sha:
                # 대기열이 계산한 명세 해시와 다르면(정규화 차이) 올리지 않는다: 미리보기와 발급이 같은 내용이어야 함(D30)
                raise Permanent('명세 해시가 대기열과 다릅니다')
            jp = os.path.join(work, 'job.json')
            with open(jp, 'w', encoding='utf8') as f:
                json.dump(rj, f, ensure_ascii=False)
            pv, res_path = os.path.join(work, 'pv'), os.path.join(work, 'result.json')
            cmd = [sys.executable, '-I', self.render_prog, jp, '--preview', '--out', pv, '--result-json', res_path]
            if caps['work']:
                rw = os.path.join(work, 'render')
                os.makedirs(rw)
                cmd += ['--work', rw]
            rc, text = self.run_render(cmd, os.path.join(work, 'render.log'), hb, min(self.preview_timeout, self.effective_timeout()))
            res = self.read_result_file(res_path, text, rc)
            if res.get('status') != 'preview':
                err = str(res.get('error') or '미리보기 렌더 실패')
                if res.get('retryable') is True:
                    raise Transient(err, keep_pdf=False)
                raise Permanent(err)
            png = res.get('preview_png')
            if not isinstance(png, str) or not inside(png, pv) or os.path.islink(png) or not os.path.isfile(png):
                raise Permanent('미리보기 그림 경로가 올바르지 않습니다')
            size = os.path.getsize(png)
            with open(png, 'rb') as f:
                head = f.read(8)
            if head != ds_spec.PNG_MAGIC or not (0 < size <= PREVIEW_MAX_BYTES):
                raise Permanent('미리보기 그림 형식 오류')
            sha = sha256_file(png)
            meta = preview_meta(res, sha, spec_sha)
            if hb.lost.is_set():
                raise LeaseLost()
            try:
                st, body = self.post_json(['api', 'worker', jid, 'preview_meta'], meta)
            except NET_ERRORS as e:
                raise Transient('미리보기 정보 전송 끊김: %s' % type(e).__name__)
            self.preview_status(st, body, '미리보기 정보')
            headers = dict(self.auth, **{'Content-Type': 'image/png', 'Content-Length': str(size), 'X-Content-SHA256': sha})
            try:
                with open(png, 'rb') as f:
                    st, body = call(self.url('api', 'worker', jid, 'preview'), 'PUT', LeaseGuard(f, hb), headers, timeout=60)
            except NET_ERRORS as e:
                raise Transient('미리보기 올리기 끊김: %s' % type(e).__name__)
            self.preview_status(st, body, '미리보기 그림')
            self.log('  미리보기 %s: %dx%d, 칸 문제 %d개, %.1f초' % (jid, res.get('png_w') or 0, res.get('png_h') or 0,
                                                            len(meta['overlaps']), float(res.get('seconds') or 0)))
        finally:
            shutil.rmtree(work, ignore_errors=True)

    def preview_status(self, st, body, what):
        if st == 200:
            return
        if st == 409:
            raise LeaseLost()                 # 점유가 풀림(회원이 새 미리보기를 요청해 이 건이 버려진 경우 포함)
        if st in (404, 405, 501):
            raise Permanent('대기열이 %s 받기를 지원하지 않습니다(%d)' % (what, st))
        if st in (400, 411, 413):
            raise Permanent('대기열이 %s을 거절함(%d): %s' % (what, st, public_error(body[:100].decode('utf8', 'replace'))))
        raise Transient('%s 응답 %d' % (what, st))

    def attempt(self, job, jid, hb, key=None):
        key = key or jid
        kind = job.get('kind', 'new')
        if kind not in ('new', 'reissue'):
            raise Permanent('작업 종류 형식 오류')
        reissue = job.get('reissue') if kind == 'reissue' else None
        if kind == 'reissue' and (isinstance(reissue, bool) or not isinstance(reissue, int) or reissue < 1):
            raise Permanent('재발급 차수 형식 오류')
        expect = job.get('sha256') if kind == 'reissue' else None
        if expect is not None and (not isinstance(expect, str) or not SHA_RE.fullmatch(expect)):
            expect = None                              # 서버가 해시를 모르면 meta.json 해시로만 확인
        rec = self.ledger.get(key)
        folder, mode = None, ('rerender' if reissue else 'render')
        if rec.get('folder') and self.pdf_intact(rec['folder'], rec.get('sha256')):
            # 이번 작업(차수)에서 이미 만든 PDF가 있다 = 업로드만 실패했던 것: 다시 렌더하지 않는다
            folder, mode = rec['folder'], rec.get('mode') or mode
        elif reissue:
            folder = self.local_pdf(jid, expect)       # A18: 로컬 PDF가 그대로(서버가 아는 해시와 같음)면 다시 올리기만
            mode = 'reupload' if folder else 'rerender'
        if not folder:
            folder = self.render(job, jid, hb)
            self.ledger.update(key, folder=folder, sha256=self.read_meta(folder).get('sha256'), mode=mode)
        if hb.lost.is_set():
            raise LeaseLost()
        self.upload(jid, folder, hb, reissue=reissue, mode=mode)
        if reissue:
            self.record_reissue(folder, reissue, mode)

    # ---- 명세 → 렌더
    def build_render_job(self, job, jid, work, hb=None):
        cat = self.catalog()
        extra = set(job) - ds_spec.TOP_KEYS - CLAIM_KEYS
        if extra:      # 서버가 보낸 모르는 항목(예: source 경로)은 무시하지 않고 거부
            raise Permanent('명세 오류: 모르는 항목 %s' % ', '.join(sorted(str(k)[:20] for k in extra)[:3]))
        spec = {k: job[k] for k in ds_spec.TOP_KEYS if k in job}
        try:
            norm = ds_spec.validate(spec, cat)       # 2차 검증(대기열이 뚫려도 여기서 막음)
        except ds_spec.SpecError as e:
            raise Permanent('명세 오류: %s' % e)
        entry = cat[norm['product_id']]
        try:
            typ, path = make_catalog.source_of(entry)
        except (KeyError, TypeError, AttributeError):
            raise Permanent('카탈로그 항목에 원본 정보가 없습니다')
        if typ not in ('ai', 'psd') or not isinstance(path, str) or not path:
            raise Permanent('카탈로그 항목에 원본 정보가 없습니다')
        if not os.path.isfile(path):
            # 원본 디스크가 잠시 빠진 경우일 수 있어 일시적 실패로 본다(상한 있음)
            raise Transient('원본 파일을 열 수 없습니다(카탈로그·원본 디스크 확인 필요)')
        try:
            rj = ds_spec.to_render_job(norm, cat, jid, assets=lambda a: self.asset_path(a, work, hb))
        except ds_spec.SpecError as e:
            raise Permanent('명세 오류: %s' % e)
        rj['source'] = source_extras(entry, {'type': typ, 'path': path})
        return rj

    # ---- 회원 그림 (A21)
    def asset_path(self, asset_id, work, hb=None):
        """asset_id -> 작업폴더/assets/ 안의 검증된 그림 경로. 같은 작업에서 같은 그림은 한 번만 받는다"""
        if not isinstance(asset_id, str) or not ds_spec.ASSET_ID_RE.fullmatch(asset_id):
            raise Permanent('그림 편집 실패: 그림 번호 형식 오류')
        for ext in ('.png', '.jpg'):
            p = os.path.join(work, 'assets', asset_id + ext)
            if os.path.isfile(p) and not os.path.islink(p):
                return p
        if self.asset_dir:          # 개발용: 로컬 폴더(그래도 디코딩 확인은 한다)
            try:
                p = ds_spec.resolve_asset(asset_id, self.asset_dir, work)
            except ds_spec.SpecError as e:
                raise Permanent('그림 편집 실패: %s' % e)
            self.verify_image(p)
            return p
        return self.fetch_asset(asset_id, work, hb)

    def fetch_asset(self, asset_id, work, hb=None):
        """대기열에서 회원 그림(서버가 다시 인코딩한 인쇄용 사본)을 받아 작업 폴더 안에 두고 그 경로를 돌려준다.
        재시도 없는 실패(Permanent): 없음(404), 해시 불일치, 형식 위조, 한도 초과, 깨진 파일.
        일시적 실패(Transient): 연결 끊김, 5xx·429, 토큰 거절(설정 문제일 수 있음). 점유를 잃으면 LeaseLost."""
        if not isinstance(asset_id, str) or not ds_spec.ASSET_ID_RE.fullmatch(asset_id):
            raise Permanent('그림 편집 실패: 그림 번호 형식 오류')
        cfg = ds_config.load()
        max_bytes = int(cfg['image_max_bytes'])
        wd = os.path.realpath(work)
        inbox = os.path.join(wd, 'inbox')
        os.makedirs(inbox, mode=0o700, exist_ok=True)
        if os.path.islink(inbox) or not inside(inbox, wd):
            raise Permanent('그림 편집 실패: 작업 폴더 오류')
        part = os.path.join(inbox, asset_id + '.part')
        if not inside(part, wd):
            raise Permanent('그림 편집 실패: 작업 폴더 오류')
        req = urllib.request.Request(self.url('api', 'worker', 'assets', asset_id), headers=self.auth, method='GET')
        try:
            r = urllib.request.urlopen(req, timeout=60)
        except urllib.error.HTTPError as e:
            st = e.code
            e.close()
            if st in (404, 410):
                raise Permanent('그림 편집 실패: 그림을 찾을 수 없습니다(삭제되었거나 이 작업의 그림이 아님)')
            if st in (405, 501):
                raise Permanent('그림 편집 실패: 대기열이 그림 받기를 지원하지 않습니다')
            if st == 413:
                raise Permanent('그림 편집 실패: 그림 파일이 너무 큽니다')
            raise Transient('그림 받기 응답 %d' % st)
        except NET_ERRORS as e:
            raise Transient('그림 받기 연결 오류: %s' % type(e).__name__)
        h, n = hashlib.sha256(), 0
        try:
            with r:
                ctype = (r.headers.get('Content-Type') or '').split(';')[0].strip().lower()
                if ctype not in IMAGE_TYPES:
                    raise Permanent('그림 편집 실패: 대기열이 PNG·JPEG가 아닌 형식을 보냄')
                expect = (r.headers.get('X-Content-SHA256') or '').strip().lower()
                if not SHA_RE.fullmatch(expect):
                    raise Permanent('그림 편집 실패: 그림 해시 정보가 없습니다')
                clen = r.headers.get('Content-Length')
                try:
                    clen = int(clen) if clen is not None else None
                except ValueError:
                    clen = None
                if clen is not None and clen > max_bytes:
                    raise Permanent('그림 편집 실패: 그림 파일이 너무 큽니다')
                flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_CLOEXEC', 0)
                fd = os.open(part, flags, 0o600)
                with os.fdopen(fd, 'wb') as f:
                    while True:
                        if hb is not None and hb.lost.is_set():
                            raise LeaseLost()
                        b = r.read(CHUNK)
                        if not b:
                            break
                        n += len(b)
                        if n > max_bytes:
                            raise Permanent('그림 편집 실패: 그림 파일이 너무 큽니다')
                        h.update(b)
                        f.write(b)
                if clen is not None and n != clen:
                    raise Transient('그림 받기 끊김(%d/%d바이트)' % (n, clen))
        except NET_ERRORS as e:
            self._rm(part)
            raise Transient('그림 받기 끊김: %s' % type(e).__name__)
        except BaseException:
            self._rm(part)
            raise
        try:
            if h.hexdigest() != expect:
                raise Permanent('그림 편집 실패: 받은 그림의 해시가 맞지 않습니다')
            with open(part, 'rb') as f:
                head = f.read(8)
            fmt = 'PNG' if head.startswith(ds_spec.PNG_MAGIC) else 'JPEG' if head.startswith(ds_spec.JPEG_MAGIC) else None
            if fmt is None:
                raise Permanent('그림 편집 실패: 그림은 PNG, JPEG만 받습니다')
            if fmt != IMAGE_TYPES[ctype]:
                raise Permanent('그림 편집 실패: 그림 형식이 알린 형식과 다릅니다')
            final = os.path.join(inbox, asset_id + ('.png' if fmt == 'PNG' else '.jpg'))
            os.replace(part, final)
            try:
                path = ds_spec.resolve_asset(asset_id, inbox, wd)      # 작업폴더/assets/로 복사 + 머리 정보 검사
            except ds_spec.SpecError as e:
                raise Permanent('그림 편집 실패: %s' % e)
            finally:
                self._rm(final)
            if not inside(path, wd):
                raise Permanent('그림 편집 실패: 그림 경로가 작업 폴더 밖입니다')
            self.verify_image(path, fmt)
            self.log('  그림 받음 %s (%d바이트, %s)' % (asset_id, n, fmt))
            return path
        finally:
            self._rm(part)

    @staticmethod
    def _rm(p):
        try:
            os.remove(p)
        except OSError:
            pass

    def verify_image(self, path, fmt=None):
        """Pillow로만 연다(pypdf 금지, PLAN 1절 9). 머리 정보로 화소·긴 변 한도를 먼저 보고, 통과하면 끝까지 디코딩한다"""
        cfg = ds_config.load()
        max_px = int(cfg['image_max_pixels'])
        try:
            from PIL import Image
        except ImportError:
            raise Transient('작업기에 Pillow가 없어 그림 편집을 처리할 수 없습니다')
        import warnings
        old = Image.MAX_IMAGE_PIXELS
        Image.MAX_IMAGE_PIXELS = max_px
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error', Image.DecompressionBombWarning)
                with Image.open(path, formats=[fmt] if fmt else ['PNG', 'JPEG']) as im:
                    w, h = im.size
                    if w * h > max_px or max(w, h) > self.image_max_side:
                        raise Permanent('그림 편집 실패: 그림 화소 수가 너무 많습니다(%dx%d)' % (w, h))
                    if getattr(im, 'n_frames', 1) != 1:
                        raise Permanent('그림 편집 실패: 여러 장짜리 그림은 받지 않습니다')
                    im.load()
        except Permanent:
            raise
        except (Image.DecompressionBombError, Image.DecompressionBombWarning):
            raise Permanent('그림 편집 실패: 그림 화소 수가 너무 많습니다')
        except MemoryError:
            raise Transient('그림 디코딩 중 메모리 부족')
        except Exception:
            raise Permanent('그림 편집 실패: 그림 파일이 깨졌거나 열 수 없습니다')
        finally:
            Image.MAX_IMAGE_PIXELS = old

    def render(self, job, jid, hb):
        caps = self.render_caps()
        work = tempfile.mkdtemp(prefix='dsw_', dir=self.tmp_dir)
        try:
            rj = self.build_render_job(job, jid, work, hb)
            if hb.lost.is_set():
                raise LeaseLost()
            jp = os.path.join(work, 'job.json')
            with open(jp, 'w', encoding='utf8') as f:
                json.dump(rj, f, ensure_ascii=False)
            res_path = os.path.join(work, 'result.json')
            cmd = [sys.executable, '-I', self.render_prog, jp, '--out', self.out]
            if caps['work']:
                rw = os.path.join(work, 'render')       # render_job의 임시 폴더도 우리 폴더 안에(강제 종료돼도 함께 지움)
                os.makedirs(rw)
                cmd += ['--work', rw]
            if caps['result_json']:
                cmd += ['--result-json', res_path]
            log_path = os.path.join(work, 'render.log')
            rc, text = self.run_render(cmd, log_path, hb, self.effective_timeout())
            if caps['result_json']:
                res = self.read_result_file(res_path, text, rc)
            else:
                if rc < 0:
                    raise Crash('렌더 과정 비정상 종료(메모리 부족 가능): 신호 %d' % -rc)
                res = self.read_result_stdout(text)
            return self.check_result(res, jid)
        finally:
            shutil.rmtree(work, ignore_errors=True)      # W3: 회원 글자가 든 job.json 포함

    def run_render(self, cmd, log_path, hb, timeout):
        """render_job.py 실행(자기 프로세스 그룹). 점유를 잃으면·시간을 넘으면 자식까지 끝낸다. -> (종료 코드, 출력)"""
        with open(log_path, 'wb') as logf:
            p = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, start_new_session=True)
            t0, why = time.monotonic(), None
            while True:
                try:
                    p.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    pass
                if hb is not None and hb.lost.is_set():
                    why = 'lost'
                elif time.monotonic() - t0 > timeout:
                    why = 'timeout'
                if why:
                    kill_tree(p)
                    break
        if not why:
            kill_group(p.pid)       # 렌더가 끝났는데 남은 자식(Ghostscript 등)이 있으면 정리
        if why == 'lost':
            raise LeaseLost()
        if why == 'timeout':
            raise Transient('렌더 시간 초과(%d초)' % timeout, keep_pdf=False)
        with open(log_path, 'rb') as f:
            text = f.read().decode('utf8', 'replace')
        return p.returncode, text

    def read_result_file(self, path, text, rc=None):
        """render_job은 실패해도 결과 파일을 남긴다. 결과 파일 없이 끝났다면 바깥에서 죽은 것(커널 OOM·systemd MemoryMax의
        SIGKILL, 상한 아래 라이브러리 초기화 실패 등): '비정상 종료(메모리 부족 가능)'로 기록한다(Crash)."""
        try:
            with open(path, encoding='utf8') as f:
                res = json.load(f)
            if not isinstance(res, dict):
                raise ValueError
            return res
        except (OSError, ValueError):
            how = ('신호 %d' % -rc) if isinstance(rc, int) and rc < 0 else ('종료 코드 %s' % rc)
            raise Crash('렌더 과정 비정상 종료(메모리 부족 가능): %s, 결과 파일 없음 %s' % (how, public_error(text[-150:])))

    def read_result_stdout(self, text):
        """호환 경로: 옛 render_job의 '작업 … -> 폴더' 문장"""
        folder = None
        for line in text.splitlines():
            if line.startswith('작업 ') and '->' in line:
                folder = line.split('->', 1)[1].strip()
        if not folder:
            if '작업 번호 형식 오류' in text:
                raise Permanent('작업 번호 형식 오류')
            raise Transient('렌더 결과 폴더를 찾지 못했습니다: ' + public_error(text[-200:]), keep_pdf=False)
        meta = self.read_meta(folder)
        return {'status': meta.get('status'), 'folder': folder, 'error': meta.get('error'), 'meta': os.path.join(folder, 'meta.json')}

    def read_meta(self, folder):
        if not inside(folder, self.out):
            raise Permanent('렌더 결과 폴더가 결과 폴더 밖입니다')
        try:
            with open(os.path.join(folder, 'meta.json'), encoding='utf8') as f:
                m = json.load(f)
            if not isinstance(m, dict):
                raise ValueError
            return m
        except (OSError, ValueError):
            raise Transient('meta.json을 읽지 못했습니다', keep_pdf=False)

    def check_result(self, res, jid):
        folder = res.get('folder')
        if (not isinstance(folder, str) or not folder) and res.get('status') == 'fail' and res.get('retryable') is False:
            raise Permanent(str(res.get('error') or '렌더 실패'))      # 렌더가 시작 전에 거부(명세 오류 등)
        if not isinstance(folder, str) or not folder:
            raise Transient('렌더 결과에 폴더가 없습니다: ' + public_error(res.get('error') or ''), keep_pdf=False)
        folder = os.path.realpath(folder if os.path.isabs(folder) else os.path.join(self.out, folder))
        if not inside(folder, self.out) or os.path.basename(folder) != jid:
            raise Permanent('렌더 결과 폴더가 올바르지 않습니다')
        meta = self.read_meta(folder)
        status = res.get('status') or meta.get('status')
        if status == 'ready':
            pdf = os.path.join(folder, 'print.pdf')
            if not os.path.isfile(pdf) or os.path.islink(pdf):
                raise Transient('결과 PDF가 없습니다', keep_pdf=False)
            if meta.get('sha256') and sha256_file(pdf) != meta['sha256']:
                raise Transient('결과 PDF 해시가 meta.json과 다릅니다', keep_pdf=False)
            return folder
        if status == 'hold':
            fails = '; '.join('%s %s' % (x.get('item'), x.get('detail')) for x in meta.get('preflight') or []
                              if isinstance(x, dict) and x.get('result') == 'fail')
            raise Permanent('검사 불합격: ' + (fails or '사유 없음'), hold=True)
        err = str(res.get('error') or meta.get('error') or '렌더 실패')
        retry = res.get('retryable', meta.get('retryable'))
        if isinstance(retry, bool):                     # render_job이 판정해 주면 그대로(--result-json 판)
            if retry:
                raise Transient(err, keep_pdf=False)
            raise Permanent(err)
        if is_transient_error(err):                     # 옛 render_job: 오류 문장으로 추정
            raise Transient(err, keep_pdf=False)
        raise Permanent(err)

    # ---- 업로드 (메타 선전송 → 파일 흘려 보내기)
    def upload(self, jid, folder, hb, reissue=None, mode='render'):
        meta = self.read_meta(folder)
        pdf = os.path.join(folder, 'print.pdf')
        sha = sha256_file(pdf)
        if meta.get('sha256') and meta['sha256'] != sha:
            raise Transient('결과 PDF 해시가 meta.json과 다릅니다', keep_pdf=False)
        m = {'sha256': sha, 'trim_mm': meta.get('trim_mm'), 'warnings': meta.get('warnings') or [],
             'preflight': meta.get('preflight') or []}
        if reissue:
            m.update(reissue=reissue, reissue_mode=mode)
        try:
            st, body = self.post_json(['api', 'worker', jid, 'meta'], m)
        except NET_ERRORS as e:
            raise Transient('메타 전송 끊김: %s' % type(e).__name__)
        if st == 409:
            raise Transient('대기열이 메타를 거절함(409, 점유 만료)')
        if st == 400:
            raise Transient('대기열이 메타를 거절함(400): ' + public_error(body[:100].decode('utf8', 'replace')))
        if st != 200:
            raise Transient('메타 전송 응답 %d' % st)
        if hb.lost.is_set():
            raise LeaseLost()
        size = os.path.getsize(pdf)
        headers = dict(self.auth, **{'Content-Type': 'application/pdf', 'Content-Length': str(size),
                                     'X-Content-SHA256': sha})
        try:
            with open(pdf, 'rb') as f:
                st, body = call(self.url('api', 'worker', jid, 'result'), 'PUT', LeaseGuard(f, hb), headers,
                                timeout=max(60.0, self.lease))
        except NET_ERRORS as e:
            raise Transient('업로드 끊김: %s' % type(e).__name__)
        self.log('  업로드 %s: %s %s' % (jid, st, body[:80].decode('utf8', 'replace')))
        if st == 200:
            return
        if st == 409:
            raise Transient('대기열이 업로드를 거절함(409, 점유 만료)')
        if st == 400:      # 해시·PDF 형식 오류: 다음 시도는 다시 렌더
            raise Transient('대기열이 업로드를 거절함(400): ' + public_error(body[:100].decode('utf8', 'replace')), keep_pdf=False)
        if st in (411, 413):
            raise Permanent('대기열이 결과 파일을 받을 수 없습니다(%d)' % st)
        raise Transient('업로드 응답 %d' % st)

    # ---- 재발급(A18 작업기 쪽)
    def find_folder(self, jid):
        """결과폴더/YYYY/MM/<jid> 를 찾는다(심볼릭 링크는 따라가지 않음). 여러 개면 가장 최근 것"""
        found = []
        try:
            years = [e for e in os.scandir(self.out) if re.fullmatch(r'\d{4}', e.name) and e.is_dir(follow_symlinks=False)]
        except OSError:
            return None
        for y in years:
            try:
                months = [e for e in os.scandir(y.path) if re.fullmatch(r'\d{2}', e.name) and e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            for mo in months:
                p = os.path.join(mo.path, jid)
                if os.path.isdir(p) and not os.path.islink(p):
                    found.append(p)
        return sorted(found)[-1] if found else None

    def pdf_intact(self, folder, expect_sha=None):
        try:
            if not folder or not inside(folder, self.out) or os.path.islink(folder):
                return False
            pdf = os.path.join(folder, 'print.pdf')
            if not os.path.isfile(pdf) or os.path.islink(pdf):
                return False
            meta = self.read_meta(folder)
            sha = sha256_file(pdf)
            return meta.get('status') == 'ready' and meta.get('sha256') == sha and (expect_sha in (None, sha))
        except (Permanent, Transient, OSError):
            return False

    def local_pdf(self, jid, expect_sha=None):
        f = self.find_folder(jid)
        return f if f and self.pdf_intact(f, expect_sha) else None

    def record_reissue(self, folder, n, mode):
        """재발급 이력: 차수, 방식(reupload/rerender), 해시. 다시 렌더한 경우 새 해시가 meta.json과 여기에 남는다"""
        p = os.path.join(folder, 'reissue.json')
        try:
            with open(p, encoding='utf8') as f:
                hist = json.load(f)
            if not isinstance(hist, list):
                hist = []
        except (OSError, ValueError):
            hist = []
        hist.append({'n': n, 'mode': mode, 'sha256': self.read_meta(folder).get('sha256'),
                     'at': datetime.datetime.now().astimezone().isoformat(timespec='seconds')})
        atomic_json(p, hist)

    # ---- 반복
    def run(self, once=False, max_loops=None):
        """대기열을 계속 확인한다. once: 대기 작업이 없으면 0, 서버에 닿지 못하면 1을 돌려주고 끝"""
        self.check_overlap_pairing()
        self.log('작업기 시작: %s (점유 제한 %ds, 렌더 제한 %ds, 재시도 %s, 작업 폴더 %s)' % (
            self.server, self.lease, self.render_timeout, ','.join('%g' % d for d in self.delays), self.tmp_dir))
        loops = 0
        while max_loops is None or loops < max_loops:
            loops += 1
            st, body, err = None, b'', None
            try:
                st, body = call(self.server + '/api/worker/claim', 'POST',
                                json.dumps({'worker': self.name, 'features': CLAIM_FEATURES}).encode('utf8'),
                                dict(self.auth, **{'Content-Type': 'application/json'}), 30)
            except NET_ERRORS as e:
                err = e
            if st == 200:
                self.backoff = 0.0
                try:
                    job = json.loads(body)
                    self.log('작업 받음:', job.get('id'), job.get('product_id'),
                             '(재발급 %s차)' % job.get('reissue') if job.get('kind') == 'reissue' else '')
                except (ValueError, AttributeError) as e:
                    self.log('작업 응답 형식 오류:', e)
                    self.sleep(self.interval)
                    continue
                try:
                    r = self.process(job)
                except Exception as e:      # process는 예외를 내지 않지만, 혹시라도 작업기가 죽지 않게
                    self.log('작업 처리 중 오류:', repr(e))
                    r = 'error'
                if r in ('retry_later', 'lost'):
                    self.sleep(self.interval)
                continue
            if st == 204:
                self.backoff = 0.0
                if once:
                    return 0
                self.idle_heartbeat()
                self.sleep(self.interval)
                continue
            if err is not None:
                self.log('연결 오류:', err)
            else:
                self.log('claim 응답', st, body[:100])
            if once:
                return 1
            self.backoff = min(self.max_backoff, max(self.interval, self.backoff * 2))
            self.sleep(self.backoff)
        return 0

    def idle_heartbeat(self):
        if self.hb_supported is False:
            return
        now = time.monotonic()
        if now - self._last_idle_hb >= self.hb_interval():
            self._last_idle_hb = now
            self.heartbeat([])
        if now - self._last_stale >= 3600:
            self.clean_stale_work()
        if self.overlap_action != 'hold' and now - self._last_policy >= POLICY_RECHECK_SEC:
            self.check_overlap_pairing(start=False)     # 서버 설정이 도중에 바뀌어도(미리보기 필수를 끔) 짝 규칙을 지킨다

    # ---- D34(A43) 짝 규칙: 겹침 warn/off 작업기 ↔ 미리보기 필수 서버
    def server_preview_required(self):
        """GET /api/config의 preview.required. -> True/False, 또는 None(옛 서버·형식이 다름: 값을 알려 주지 않음).
        서버에 닿지 못하면 NET_ERRORS를 그대로 올린다."""
        st, body = call(self.server + '/api/config', 'GET', None, {'Accept': 'application/json'}, 30)
        if st != 200:
            if st in (404, 405):
                return None
            raise OSError('GET /api/config 응답 %s' % st)
        try:
            d = json.loads(body)
        except ValueError:
            return None
        pv = d.get('preview') if isinstance(d, dict) else None
        req = pv.get('required') if isinstance(pv, dict) else None
        return req if isinstance(req, bool) else None

    def check_overlap_pairing(self, start=True):
        """작업기 DS_OVERLAP_ACTION이 warn/off이면 서버가 미리보기를 필수로 요구하는지 확인한다(D34 4번).
        필수가 아니거나 값을 알려 주지 않는 옛 서버면 작업을 하나도 가져오지 않고 끝낸다(SystemExit, 안전한 쪽).
        시작 때 서버에 닿지 못하면 몇 번 다시 묻고, 그래도 안 되면 끝낸다(서비스 관리자가 다시 띄움). 도중 재확인의 연결 오류는 넘긴다."""
        if self.overlap_action == 'hold':
            return True
        self._last_policy = time.monotonic()
        tries = POLICY_TRIES if start else 1
        last = None
        for i in range(tries):
            try:
                req = self.server_preview_required()
                break
            except NET_ERRORS as e:
                last = e
                if i + 1 < tries:
                    self.sleep(min(self.max_backoff, 2.0 * (i + 1)))
        else:
            if not start:
                self.log('알림: 미리보기 필수 여부를 다시 확인하지 못했습니다(%s) — 다음에 다시 확인' % type(last).__name__)
                return True
            raise SystemExit('DS_OVERLAP_ACTION=%s 작업기는 서버가 미리보기를 필수로 요구해야 합니다(D34). 서버 설정(GET /api/config)을 '
                             '확인하지 못해 시작하지 않습니다: %s' % (self.overlap_action, public_error(last, 120)))
        if req is True:
            if start:
                self.log('알림: DS_OVERLAP_ACTION=%s — 서버가 미리보기를 필수로 요구함(preview.required=true)을 확인했습니다' % self.overlap_action)
            return True
        why = ('서버가 미리보기 필수 여부를 알려 주지 않습니다(옛 서버: /api/config에 preview.required 없음)' if req is None
               else '서버의 DS_PREVIEW_REQUIRED가 꺼져 있습니다(preview.required=false)')
        raise SystemExit('DS_OVERLAP_ACTION=%s 작업기는 미리보기 필수(DS_PREVIEW_REQUIRED=1) 서버에만 붙습니다(D34): %s — '
                         '작업기를 DS_OVERLAP_ACTION=hold로 바꾸거나 서버에서 미리보기를 필수로 켜세요. 작업을 가져오지 않고 끝냅니다'
                         % (self.overlap_action, why))


def preview_meta(res, sha, spec_sha):
    """render_job --preview 결과 -> 대기열에 보낼 정보(로컬 경로 없음). 계약: docs/notes/wave5-R.md"""
    def box(v):
        return [round(float(x), 1) for x in v][:4] if isinstance(v, list) and len(v) == 4 else None
    ov = []
    for o in (res.get('overlaps') or [])[:50]:
        if not isinstance(o, dict):
            continue
        d = {'name': str(o.get('name'))[:100], 'reason': str(o.get('reason'))[:20], 'detail': public_error(o.get('detail') or '', 200),
             'box_px': box(o.get('box_px')), 'box_mm': box(o.get('box_mm'))}
        if o.get('other'):
            d.update(other=str(o['other'])[:100], other_box_px=box(o.get('other_box_px')), other_box_mm=box(o.get('other_box_mm')))
        if isinstance(o.get('pct'), (int, float)):
            d['pct'] = round(float(o['pct']), 1)
        ov.append(d)
    fields = {str(n)[:100]: {'box_px': box(f.get('box_px')), 'box_mm': box(f.get('box_mm'))}
              for n, f in list((res.get('fields') or {}).items())[:100] if isinstance(f, dict)}
    return {'sha256': sha, 'spec_sha256': spec_sha, 'png_w': res.get('png_w'), 'png_h': res.get('png_h'), 'dpi': res.get('dpi'),
            'page_mm': res.get('page_mm'), 'out_trim_mm': res.get('out_trim_mm'), 'trim_px': box(res.get('trim_px')),
            'fields': fields, 'overlaps': ov,
            'blocking': [public_error(b, 200) for b in (res.get('blocking') or [])[:20]],
            'warnings': [public_error(w, 200) for w in (res.get('warnings') or [])[:20]],
            'render_version': res.get('render_version'), 'seconds': res.get('seconds')}


def source_extras(entry, src):
    """카탈로그(로컬)의 상품별 렌더 정보를 렌더 명세 source로 넘긴다: render(PSD 판정, A35), text_align(편집 칸 지정 도구의
    칸별 정렬, D31), pdfx(상품별 규격 덮어쓰기, D26). 형식이 틀린 값은 넘기지 않는다(render_job이 기본값을 쓴다)."""
    src = dict(src)
    if src.get('type') == 'psd' and entry.get('render') in ('layers', 'flat', 'disabled'):
        src['render'] = entry['render']
    ta = entry.get('text_align')
    if isinstance(ta, dict):
        ta = {n: a for n, a in ta.items() if isinstance(n, str) and a in ('left', 'center', 'right')}
        if ta:
            src['text_align'] = ta
    if entry.get('pdfx') in ('x1a', 'x4', 'auto'):
        src['pdfx'] = entry['pdfx']
    return src


def is_transient_error(err):
    """render_job의 'fail' 사유 중 다시 해 볼 만한 것(시간 초과, 메모리, 설정, 디스크)"""
    return bool(re.search(r'TimeoutExpired|timed out|시간 초과|MemoryError|메모리|Killed|ConfigError|'
                          r'No space left|BrokenPipe|ResourceWarning|Resource temporarily', err, re.I))


def kill_group(pgid):
    """끝난 렌더의 프로세스 그룹에 남은 것(고아가 된 자식)을 끝낸다. 남은 것이 없으면 아무 일도 하지 않음"""
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def kill_tree(p):
    """렌더와 그 자식(Ghostscript, Chromium)을 함께 끝낸다"""
    try:
        os.killpg(p.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        p.wait()


def main():
    ap = argparse.ArgumentParser(description='디스 로컬 작업기')
    ap.add_argument('--server', required=True); ap.add_argument('--catalog', required=True)
    ap.add_argument('--out', default='endprintfile')
    ap.add_argument('--interval', type=float, default=5, help='대기 작업이 없을 때 확인 간격(초)')
    ap.add_argument('--timeout', type=float, default=None, help='렌더 1회 제한(초). 기본 DS_WORKER_RENDER_TIMEOUT 또는 1800')
    ap.add_argument('--state', default=None, help='시도 기록 폴더(기본: 결과폴더/.ds_worker)')
    ap.add_argument('--work', default=None, help='작업 전용 폴더(기본: DS_WORKER_WORK 또는 시도 기록 폴더/work). 렌더 임시 파일도 이 안에')
    ap.add_argument('--render', default=None, help=argparse.SUPPRESS)
    ap.add_argument('--once', action='store_true', help='대기 작업이 없을 때까지 처리하고 종료(서버에 닿지 못하면 종료 코드 1)')
    a = ap.parse_args()
    w = Worker(a.server, a.catalog, a.out, render=a.render, state=a.state, timeout=a.timeout, interval=a.interval, tmp_dir=a.work)
    try:
        sys.exit(w.run(once=a.once))
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == '__main__':
    main()
