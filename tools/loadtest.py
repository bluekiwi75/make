#!/usr/bin/env python3
"""디스(DS) 통합·부하 시험 도구 (PLAN A32).

실제 대기열 서버(ds_queue.py) 하나 + 실제 작업기(ds_worker.py) 여러 개를 이 장비에 띄우고, 회원 N명이 동시에
접수 → (선택) 인쇄 미리보기 → 상태 조회 → 다운로드를 하게 한 뒤 숫자를 JSON으로 낸다.
렌더는 기본으로 가짜 렌더(스텁: 지연 설정, 작은 PDF)이고, --real이면 실제 render_job.py로 합성 AI(시험용 파일)를 그린다.

  python3 -I tools/loadtest.py --members 20 --jobs 2 --workers 3 --delay 0.5 --json out.json
  python3 -I tools/loadtest.py --members 20 --limits default            # 서버 기본 한도·속도 제한 그대로(같은 IP)
  python3 -I tools/loadtest.py --members 5 --jobs 4 --workers 2 --real  # 실제 렌더(합성 AI 20건)

재는 것: 접수 성공률(201/전체), 응답 코드별 수(429·5xx), 요청 종류별 지연 p50/p95/최대, 접수→완료 시간 분포, 처리량(건/분),
서버 메모리(RSS 시작·최대·끝), 작업 손실(접수됐는데 끝 상태에 닿지 못한 작업)·중복 렌더(한 작업이 두 번 이상 렌더됨),
한도·속도 제한이 걸린 지점(429 코드별 수, 처음 걸린 요청 순번, 서버 설정값).
회원 토큰·서명 키는 실행마다 무작위로 만들고 파일에 남기지 않는다. 회원은 번호로만(lt-0001…). 실제 원본은 쓰지 않는다.
"""
import argparse, base64, hashlib, hmac, http.client, json, os, queue, re, secrets, shutil, statistics, subprocess, sys, tempfile, threading, time
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
QUEUE = os.path.join(HERE, 'ds_queue.py')
WORKER = os.path.join(HERE, 'ds_worker.py')
RENDER = os.path.join(HERE, 'render_job.py')
SECRET_ENVS = ('DS_WORKER_TOKEN', 'DS_WIZHOME_KEY', 'DS_SESSION_KEY', 'DS_LINK_KEY')
PID = 'LT.AI'
TEXTS = ['텍스트 1', '텍스트 2']
GS_ICC = '/usr/share/color/icc/ghostscript/default_cmyk.icc'

# 시험용 넉넉한 한도(--limits relaxed): 속도 제한·발급 한도를 풀어 서버·작업기 처리 자체를 잰다
RELAXED = {'DS_RATE_IP_PER_MIN': 0, 'DS_RATE_IP_MEMBER_PER_MIN': 0, 'DS_RATE_MEMBER_PER_MIN': 0, 'DS_RATE_ISSUE_PER_MIN': 0, 'DS_DEDUP_SEC': 0,
           'DS_LIMIT_PREMIUM_MONTH': 100000, 'DS_LIMIT_PREMIUM_DAY': 100000, 'DS_RATE_STATUS_PER_MIN': 0, 'DS_RATE_STATUS_IP_PER_MIN': 0,
           'DS_RATE_JOBS_LIST_PER_MIN': 0, 'DS_RATE_PREVIEW_PER_MIN': 0, 'DS_RATE_PREVIEW_IP_PER_MIN': 0, 'DS_PREVIEW_DAY_MAX': 0,
           'DS_MAX_ACTIVE': 1000, 'DS_PREVIEW_MAX_ACTIVE': 1000, 'DS_RATE_DOWNLOAD_PER_MIN': 0, 'DS_RATE_DOWNLOAD_IP_PER_MIN': 0}
# 보고에 함께 적는 서버 한도 설정 이름(ds_queue.py 설정표의 기본값)
LIMIT_KEYS = ('DS_RATE_IP_PER_MIN', 'DS_RATE_IP_MEMBER_PER_MIN', 'DS_RATE_MEMBER_PER_MIN', 'DS_RATE_ISSUE_PER_MIN', 'DS_RATE_STATUS_PER_MIN', 'DS_RATE_STATUS_IP_PER_MIN',
              'DS_RATE_PREVIEW_PER_MIN', 'DS_RATE_PREVIEW_IP_PER_MIN', 'DS_MAX_ACTIVE', 'DS_PREVIEW_MAX_ACTIVE', 'DS_PREVIEW_DAY_MAX',
              'DS_LIMIT_PREMIUM_DAY', 'DS_LIMIT_PREMIUM_MONTH', 'DS_DEDUP_SEC', 'DS_MAX_CONN', 'DS_RATE_JOBS_LIST_PER_MIN',
              'DS_RATE_DOWNLOAD_PER_MIN', 'DS_RATE_DOWNLOAD_IP_PER_MIN', 'DS_RATE_DOWNLOAD_FAIL_PER_MIN', 'DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN', 'DS_TRUST_PROXY',
              'DS_PREVIEW_DAY_MAX_FREE')

# 가짜 렌더: render_job.py와 같은 인자. STUB_DELAY초 쉬고 작은 PDF(또는 미리보기 PNG). 호출마다 STUB_LOG에 "번호 종류" 한 줄
STUB = r'''
import argparse, datetime, hashlib, json, os, sys, time
ap = argparse.ArgumentParser(description='loadtest stub --result-json --work')
ap.add_argument('job'); ap.add_argument('--out', default='out'); ap.add_argument('--work')
ap.add_argument('--result-json'); ap.add_argument('--preview', action='store_true')
a = ap.parse_args()
job = json.load(open(a.job, encoding='utf8'))
jid = job['job_id']
with open(os.environ['STUB_LOG'], 'a') as f: f.write('%s %s\n' % (jid, 'preview' if a.preview else 'render'))
time.sleep(float(os.environ.get('STUB_DELAY', '0')))
if a.preview:
    os.makedirs(a.out, exist_ok=True)
    png = os.path.join(a.out, jid + '.preview.png')
    from PIL import Image
    Image.new('RGB', (1200, 200), (200, 210, 230)).save(png)
    json.dump({'job_id': jid, 'kind': 'preview', 'status': 'preview', 'preview_png': png, 'png_w': 1200, 'png_h': 200, 'dpi': 169.3,
               'page_mm': [180, 30], 'out_trim_mm': [180, 30], 'trim_px': [0, 0, 1200, 200], 'fields': {}, 'overlaps': [], 'blocking': [],
               'warnings': [], 'error': None, 'retryable': False, 'seconds': 0.1, 'render_version': 'stub'}, open(a.result_json, 'w'))
    sys.exit(0)
now = datetime.datetime.now().astimezone()
folder = os.path.join(a.out, now.strftime('%Y'), now.strftime('%m'), jid)
os.makedirs(folder, exist_ok=True)
data = b'%PDF-1.4\n' + os.urandom(int(os.environ.get('STUB_PDF_BYTES', '20000')))
pdf = os.path.join(folder, 'print.pdf')
open(pdf, 'wb').write(data)
json.dump(job, open(os.path.join(folder, 'job.json'), 'w'))
meta = {'job_id': jid, 'status': 'ready', 'error': None, 'warnings': [], 'sha256': hashlib.sha256(data).hexdigest(), 'trim_mm': [180.0, 30.0],
        'preflight': [], 'created': now.isoformat(timespec='seconds'), 'render_version': 'stub'}
json.dump(meta, open(os.path.join(folder, 'meta.json'), 'w'))
json.dump({'job_id': jid, 'status': 'ready', 'folder': folder, 'pdf': pdf, 'meta': os.path.join(folder, 'meta.json'), 'error': None,
           'retryable': False}, open(a.result_json, 'w'))
print('작업 %s: ready (0.0초) -> %s' % (jid, folder))
'''


# ------------------------------------------------------------ 회원 토큰 (위즈홈 대신, HS256)
def _b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b'=').decode()


def mint(key, sub, tier='premium'):
    now = int(time.time())
    c = {'iss': 'wizhome', 'aud': 'ds', 'sub': sub, 'tier': tier, 'tier_exp': now + 86400, 'iat': now, 'exp': now + 300,
         'jti': secrets.token_hex(16)}
    h = _b64u(json.dumps({'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':')).encode())
    p = _b64u(json.dumps(c, separators=(',', ':')).encode())
    return h + '.' + p + '.' + _b64u(hmac.new(key.encode(), (h + '.' + p).encode(), hashlib.sha256).digest())


def pct(vals, p):
    if not vals: return None
    v = sorted(vals)
    k = (len(v) - 1) * p / 100.0
    lo, hi = int(k), min(len(v) - 1, int(k) + 1)
    return round(v[lo] + (v[hi] - v[lo]) * (k - lo), 4)


def dist(vals):
    return {'n': len(vals), 'p50': pct(vals, 50), 'p95': pct(vals, 95), 'max': round(max(vals), 4) if vals else None,
            'mean': round(statistics.mean(vals), 4) if vals else None}


def rss_mb(pid):
    try:
        with open('/proc/%d/status' % pid) as f:
            for line in f:
                if line.startswith('VmRSS:'):
                    return int(line.split()[1]) / 1024.0
    except OSError:
        return None
    return None


# ------------------------------------------------------------ 기록
class Rec:
    def __init__(self):
        self.lock = threading.Lock()
        self.reqs = []          # (종류, 상태 코드, 지연 초, code, 회원 순번, 그 회원의 요청 순번, 시각)
        self.jobs = {}          # 작업 번호 -> {'member','submitted','ready','downloaded','final','sha'}
        self.previews = {}
        self.errors = []
        self.t0 = time.time()

    def add(self, *row):
        with self.lock:
            self.reqs.append(row + (time.time() - self.t0,))


class Client:
    """회원 한 명(쿠키·위조 방지 값). 요청마다 새 연결(브라우저 여러 탭과 비슷하게)"""
    def __init__(self, port, rec, idx, ip=None, timeout=30):
        self.port, self.rec, self.idx, self.ip, self.timeout = port, rec, idx, ip, timeout
        self.cookie, self.csrf, self.n = '', '', 0

    def req(self, kind, method, path, body=None, headers=None, raw=False):
        h = dict(headers or {})
        if self.cookie: h['Cookie'] = self.cookie
        if self.ip: h['X-Forwarded-For'] = self.ip
        self.n += 1
        t = time.time()
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=self.timeout)
        try:
            c.request(method, path, body=body, headers=h)
            r = c.getresponse()
            data = r.read()
            st, hdrs = r.status, r.getheaders()
        except Exception as e:
            st, hdrs, data = 0, [], str(e).encode()
        finally:
            c.close()
        dt = time.time() - t
        code = None
        if st >= 400 and data[:1] == b'{':
            try: code = json.loads(data).get('code')
            except ValueError: pass
        elif st >= 400:
            code = 'html'           # 다운로드 확인 화면 등 HTML 오류 화면
        self.rec.add(kind, st, dt, code, self.idx, self.n)
        return st, hdrs, data

    def jreq(self, kind, method, path, obj=None):
        h = {}
        body = None
        if obj is not None:
            body = json.dumps(obj, ensure_ascii=False).encode(); h['Content-Type'] = 'application/json'
        if method != 'GET': h['X-CSRF-Token'] = self.csrf
        st, hdrs, data = self.req(kind, method, path, body, h)
        try: j = json.loads(data) if data[:1] in (b'{', b'[') else None
        except ValueError: j = None
        return st, j, hdrs

    def login(self, key, sub):
        st, hdrs, _ = self.req('login', 'GET', '/auth/handoff?token=' + mint(key, sub) + '&next=/editor')
        if st != 302: return False
        jar = {}
        for k, v in hdrs:
            if k.lower() == 'set-cookie':
                a, b = v.split(';', 1)[0].split('=', 1); jar[a] = b
        self.cookie = 'ds_session=%s; ds_csrf=%s' % (jar.get('ds_session', ''), jar.get('ds_csrf', ''))
        self.csrf = jar.get('ds_csrf', '')
        return bool(jar.get('ds_session'))


def member_flow(cl, key, opt, rec, deadline):
    sub = 'lt-%04d' % cl.idx
    if not cl.login(key, sub):
        rec.errors.append('로그인 실패 %s' % sub); return
    if opt.editor_calls:
        cl.jreq('me', 'GET', '/api/me')                       # 편집기가 처음 열 때(한도·등급)
        cl.jreq('job_list', 'GET', '/api/jobs?limit=30')      # 내 작업함
    for j in range(opt.jobs):
        spec = {'spec_version': 1, 'product_id': PID, 'edits': {'texts': [{'name': TEXTS[0], 'text': '부하 %d-%d' % (cl.idx, j)}], 'images': []},
                'print': {'bleed_mm': 0, 'marks': False}}
        if opt.preview:
            st, d, _ = cl.jreq('preview_submit', 'POST', '/api/previews', spec)
            if st in (200, 202) and d and d.get('id'):
                pid, t0 = d['id'], time.time()
                rec.previews[pid] = {'member': sub, 'submitted': t0, 'ready': None}
                while time.time() < deadline:
                    st, d, _ = cl.jreq('preview_status', 'GET', '/api/previews/' + pid)
                    if st == 200 and d and d.get('status') in ('ready', 'failed', 'superseded', 'expired'):
                        rec.previews[pid]['final'] = d['status']
                        if d['status'] == 'ready':
                            rec.previews[pid]['ready'] = time.time() - t0
                            cl.req('preview_png', 'GET', d['png_url'])
                        break
                    time.sleep(max(opt.poll, min(2.0, (d or {}).get('poll_after_sec') or opt.poll)) if st == 200 else opt.poll)
        if opt.editor_calls:
            cl.jreq('me', 'GET', '/api/me')                   # 편집기는 발급 직전에 /api/me로 등급·한도를 다시 받음
        t0 = time.time()
        st, d, _ = cl.jreq('submit', 'POST', '/api/jobs', spec)
        if st not in (200, 201) or not d or not d.get('id'):
            continue
        jid = d['id']
        info = rec.jobs.setdefault(jid, {'member': sub, 'submitted': t0, 'ready': None, 'downloaded': None, 'final': None, 'dup': st == 200})
        while time.time() < deadline:
            st, d, _ = cl.jreq('status', 'GET', '/api/jobs/' + jid)
            if st == 200 and d and d.get('status') in ('ready', 'downloaded', 'failed', 'hold', 'expired'):
                info['final'] = d['status']
                if opt.editor_calls:
                    cl.jreq('job_list', 'GET', '/api/jobs?limit=30')   # 끝난 뒤 내 작업함을 다시 엶
                if d['status'] in ('ready', 'downloaded'):
                    info['ready'] = time.time() - t0
                    if opt.download and d.get('download_url'):
                        page_st, _, _ = cl.req('download_page', 'GET', d['download_url'])
                        body = urllib.parse.urlencode({'csrf': cl.csrf}).encode()
                        dst, hdrs, data = cl.req('download', 'POST', d['download_url'], body, {'Content-Type': 'application/x-www-form-urlencoded'})
                        if dst == 200 and data.startswith(b'%PDF'):
                            info['downloaded'] = time.time() - t0
                            info['bytes'] = len(data)
                            want = dict((k.lower(), v) for k, v in hdrs).get('x-content-sha256')
                            info['sha_ok'] = (hashlib.sha256(data).hexdigest() == want) if want else None
                break
            if st == 429:
                time.sleep(opt.poll * 2)
            else:
                time.sleep(max(opt.poll, min(2.0, (d or {}).get('poll_after_sec') or opt.poll)) if st == 200 else opt.poll)


# ------------------------------------------------------------ 실행
def start_server(tmp, keys, env_extra):
    e = {k: v for k, v in os.environ.items() if not k.startswith('DS_')}
    e.update(keys)
    e.update({'DS_IO_TIMEOUT': '30', 'DS_SWEEP_SEC': '1', 'DS_REQUIRE_RIGHTS_ACK': '0', 'PYTHONDONTWRITEBYTECODE': '1'})
    e.update({k: str(v) for k, v in env_extra.items()})
    log = open(os.path.join(tmp, 'server.log'), 'wb')
    p = subprocess.Popen([sys.executable, '-I', '-B', QUEUE, '--port', '0', '--data', os.path.join(tmp, 'qdata')],
                         stdout=subprocess.PIPE, stderr=log, env=e)
    lines, port = queue.Queue(), None

    def reader():
        for line in p.stdout: lines.put(line.decode('utf8', 'replace'))
        lines.put(None)
    threading.Thread(target=reader, daemon=True).start()
    end = time.time() + 20
    while time.time() < end and port is None:
        try: line = lines.get(timeout=0.5)
        except queue.Empty: continue
        if line is None: break
        m = re.search(r'대기열 서버 127\.0\.0\.1:(\d+)', line)
        if m: port = int(m.group(1))
    if port is None:
        p.kill(); log.close()
        raise RuntimeError('대기열 서버 시작 실패: ' + open(os.path.join(tmp, 'server.log'), encoding='utf8', errors='replace').read()[-500:])
    return p, port, log


def start_worker(i, tmp, port, keys, local_cat, opt, stub):
    e = {k: v for k, v in os.environ.items() if not k.startswith('DS_')}
    for k in ('DS_ICC', 'DS_ICC_DEV', 'DS_ALLOW_NO_ICC', 'DS_ICC_SHA256', 'DS_FONTS_JSON'):
        if k in os.environ: e[k] = os.environ[k]
    if 'DS_ICC' not in e:
        if os.path.exists(GS_ICC): e.update({'DS_ICC': GS_ICC, 'DS_ICC_DEV': '1'})     # 시험용 프로파일(D29: 개발·시험 표시와 함께만)
        else: e.update({'DS_ALLOW_NO_ICC': '1', 'DS_ICC_DEV': '1'})
    e.update({'DS_WORKER_TOKEN': keys['DS_WORKER_TOKEN'], 'DS_WORKER_NAME': 'lt-w%d' % i, 'PYTHONDONTWRITEBYTECODE': '1',
              'STUB_LOG': os.path.join(tmp, 'renders.log'), 'STUB_DELAY': str(opt.delay), 'STUB_PDF_BYTES': str(opt.pdf_kb * 1024)})
    wd = os.path.join(tmp, 'w%d' % i)
    os.makedirs(wd, exist_ok=True)
    cmd = [sys.executable, '-I', WORKER, '--server', 'http://127.0.0.1:%d' % port, '--catalog', local_cat,
           '--out', os.path.join(wd, 'out'), '--work', os.path.join(wd, 'work'), '--interval', str(opt.interval)]
    if stub: cmd += ['--render', stub]
    log = open(os.path.join(wd, 'worker.log'), 'wb')
    return subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=e), log


def make_source(tmp):
    """합성 AI(시험용 make_fixtures, 저장소 안)"""
    sys.path.insert(0, os.path.join(HERE, 'tests'))
    import make_fixtures
    return make_fixtures.make_ai(os.path.join(tmp, 'lt.ai'))


def run(opt):
    tmp = tempfile.mkdtemp(prefix='ds_loadtest_')
    keys = {n: secrets.token_urlsafe(32) for n in SECRET_ENVS}
    procs, logs = [], []
    rec = Rec()
    out = {'options': {k: getattr(opt, k) for k in ('members', 'jobs', 'workers', 'delay', 'real', 'limits', 'distinct_ip', 'preview', 'download',
                                                       'editor_calls',
                                                       'poll', 'timeout', 'pdf_kb')}}
    try:
        src = make_source(tmp)
        pub, local = os.path.join(tmp, 'catalog_public.json'), os.path.join(tmp, 'catalog_local.json')
        ed = {'texts': TEXTS, 'images': []}
        json.dump({PID: {'trim_mm': [180.0, 30.0], 'category': 'banner', 'bleed_default_mm': 0, 'editable': ed}}, open(pub, 'w', encoding='utf8'),
                  ensure_ascii=False)
        json.dump({PID: {'primary': 'ai', 'sources': {'ai': {'path': src}}, 'trim_mm': [180.0, 30.0], 'editable': ed}},
                  open(local, 'w', encoding='utf8'), ensure_ascii=False)
        env = {'DS_CATALOG_PUBLIC': pub, 'DS_TTL_SEC': 3600, 'DS_MAX_DL': 5}
        if opt.limits == 'relaxed': env.update(RELAXED)
        if opt.distinct_ip: env['DS_TRUST_PROXY'] = 1
        env.update(dict(kv.split('=', 1) for kv in (opt.server_env or [])))
        sp, port, slog = start_server(tmp, keys, env)
        procs.append(sp); logs.append(slog)
        out['server_limits'] = server_limits(sp, env)
        stub = None
        if not opt.real:
            stub = os.path.join(tmp, 'stub_render.py')
            with open(stub, 'w', encoding='utf8') as f: f.write(STUB)
        else:
            open(os.path.join(tmp, 'renders.log'), 'a').close()
        mem = {'start': rss_mb(sp.pid), 'max': 0.0, 'samples': 0}
        stop = threading.Event()

        def sampler():
            while not stop.is_set():
                v = rss_mb(sp.pid)
                if v: mem['max'] = max(mem['max'], v); mem['samples'] += 1
                stop.wait(0.1)
        threading.Thread(target=sampler, daemon=True).start()
        for i in range(opt.workers):
            p, lg = start_worker(i, tmp, port, keys, local, opt, stub)
            procs.append(p); logs.append(lg)
        t0 = time.time()
        deadline = t0 + opt.timeout
        ths = []
        for i in range(opt.members):
            cl = Client(port, rec, i + 1, ip=('10.%d.%d.%d' % (1 + i // 65025, (i // 255) % 255, 1 + i % 255)) if opt.distinct_ip else None)
            th = threading.Thread(target=member_flow, args=(cl, keys['DS_WIZHOME_KEY'], opt, rec, deadline), daemon=True)
            ths.append(th)
        for th in ths: th.start()
        for th in ths: th.join(max(0.1, deadline - time.time() + 5))
        wall = time.time() - t0
        mem['end'] = rss_mb(sp.pid)
        stop.set()
        # 작업기 쪽: 렌더 호출 기록(중복 렌더 확인). 실제 렌더는 작업기 로그의 업로드 줄로 센다
        calls = {}
        if not opt.real:
            for line in open(os.path.join(tmp, 'renders.log')):
                jid, kind = line.split()
                calls.setdefault((jid, kind), 0); calls[(jid, kind)] += 1
        else:
            for i in range(opt.workers):
                for line in open(os.path.join(tmp, 'w%d' % i, 'worker.log'), encoding='utf8', errors='replace'):
                    m = re.search(r'업로드 (\S+): 200', line)
                    if m: calls[(m.group(1), 'render')] = calls.get((m.group(1), 'render'), 0) + 1
        out.update(summarize(rec, calls, wall, mem, opt))
        out['alive'] = {'server': sp.poll() is None, 'workers': sum(1 for p in procs[1:] if p.poll() is None)}
        out['server_429_by_limit'] = server_429_by_limit(os.path.join(tmp, 'server.log'))
        out['server_log_errors'] = [l for l in open(os.path.join(tmp, 'server.log'), encoding='utf8', errors='replace').read().splitlines()
                                    if re.search(r'Traceback|Error|오류', l)][:10]
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
                try: p.wait(10)
                except subprocess.TimeoutExpired: p.kill()
        for lg in logs: lg.close()
        if opt.keep:
            out['tmp'] = tmp
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    return out


def server_limits(sp, env):
    """보고에 적을 한도 설정값: 이번 실행에서 준 값, 아니면 ds_queue.py 설정표의 기본값"""
    vals = {}
    try:
        t = subprocess.run([sys.executable, '-I', '-B', QUEUE, 'settings'], stdout=subprocess.PIPE, timeout=30).stdout.decode('utf8', 'replace')
        for line in t.splitlines():
            m = re.match(r'\|\s*`(DS_[A-Z_]+)`\s*\|\s*`?([^|`]*)`?\s*\|', line)
            if m and m.group(1) in LIMIT_KEYS: vals[m.group(1)] = m.group(2).strip()
    except Exception:
        pass
    for k in LIMIT_KEYS:
        if k in env: vals[k] = str(env[k])
    return vals


def server_429_by_limit(path):
    """서버 요청 기록의 429 줄 끝 "limit=통"(D43)을 통 종류·주소별로 센다. 예 {"pvip": {"POST /api/previews": 6}}"""
    out = {}
    try:
        for line in open(path, encoding='utf8', errors='replace'):
            m = re.search(r'"(\S+) (\S+)" 429 limit=(\w+)', line)
            if m:
                where = '%s %s' % (m.group(1), re.sub(r'/(?:DS|PV)-[0-9A-F-]+|/J\d{8}-[0-9A-F]+', '/<id>', m.group(2)))
                d = out.setdefault(m.group(3), {})
                d[where] = d.get(where, 0) + 1
    except OSError:
        pass
    return out


def summarize(rec, calls, wall, mem, opt):
    by_kind = {}
    for kind, st, dt, code, m, n, t in rec.reqs:
        k = by_kind.setdefault(kind, {'lat': [], 'codes': {}})
        k['lat'].append(dt); k['codes'][str(st)] = k['codes'].get(str(st), 0) + 1
    reqs = {k: dict(dist(v['lat']), status=v['codes']) for k, v in by_kind.items()}
    total = len(rec.reqs)
    n429 = [r for r in rec.reqs if r[1] == 429]
    n5xx = [r for r in rec.reqs if r[1] >= 500 or r[1] == 0]
    limits = {}
    for kind, st, dt, code, m, n, t in n429:
        key = '%s:%s' % (kind, code)
        x = limits.setdefault(key, {'count': 0, 'first_at_sec': round(t, 2), 'first_member_request_no': n, 'members': set()})
        x['count'] += 1; x['members'].add(m)
        x['first_member_request_no'] = min(x['first_member_request_no'], n)
    for x in limits.values(): x['members'] = len(x['members'])
    # 처음 429가 나기 전까지 서버 전체가 받은 요청 수(같은 IP 속도 제한이 걸리는 지점)
    first429 = min((r[6] for r in n429), default=None)
    before = sum(1 for r in rec.reqs if first429 is not None and r[6] < first429)
    submits = [r for r in rec.reqs if r[0] == 'submit']
    accepted = {j: v for j, v in rec.jobs.items() if not v.get('dup')}
    finals = {}
    for v in rec.jobs.values():
        finals[str(v['final'])] = finals.get(str(v['final']), 0) + 1
    lost = sorted(j for j, v in accepted.items() if v['final'] is None)
    renders = {j: c for (j, kind), c in calls.items() if kind == 'render'}
    dup_renders = sorted(j for j, c in renders.items() if c > 1)
    never = sorted(j for j, v in accepted.items() if v['final'] in ('ready', 'downloaded') and j not in renders)
    e2e = [v['ready'] for v in accepted.values() if v['ready'] is not None]
    dl = [v['downloaded'] for v in accepted.values() if v.get('downloaded') is not None]
    pv = [v['ready'] for v in rec.previews.values() if v.get('ready') is not None]
    done = sum(1 for v in accepted.values() if v['final'] in ('ready', 'downloaded'))
    return {
        'wall_sec': round(wall, 2),
        'requests': {'total': total, 'rate_per_sec': round(total / wall, 1) if wall else None, 'by_kind': reqs,
                     'http_429': len(n429), 'http_429_ratio': round(len(n429) / total, 4) if total else 0,
                     'http_5xx_or_conn_error': len(n5xx)},
        'submit': {'attempts': len(submits), 'accepted_201': len(accepted), 'duplicate_200': sum(1 for v in rec.jobs.values() if v.get('dup')),
                   'success_rate': round(len(accepted) / len(submits), 4) if submits else None},
        'jobs': {'final_states': finals, 'done': done, 'lost': len(lost), 'lost_ids': lost[:10], 'duplicate_renders': len(dup_renders),
                 'duplicate_render_ids': dup_renders[:10], 'done_without_render': len(never),
                 'downloaded': len(dl), 'download_sha_mismatch': sum(1 for v in accepted.values() if v.get('sha_ok') is False),
                 'submit_to_ready_sec': dist(e2e), 'submit_to_downloaded_sec': dist(dl),
                 'throughput_per_min': round(done / wall * 60, 1) if wall else None,
                 'render_calls_per_min': round(sum(calls.values()) / wall * 60, 1) if wall else None},
        'previews': {'requested': len(rec.previews), 'ready': len(pv), 'submit_to_ready_sec': dist(pv),
                     'renders': sum(c for (j, kind), c in calls.items() if kind == 'preview')} if opt.preview else None,
        'server_rss_mb': {'start': round(mem['start'] or 0, 1), 'max': round(mem['max'], 1), 'end': round(mem.get('end') or 0, 1),
                          'samples': mem['samples']},
        'limits_hit': limits, 'requests_before_first_429': before if first429 is not None else None,
        'client_errors': rec.errors[:10],
    }


def parse(argv=None):
    ap = argparse.ArgumentParser(description='디스 통합·부하 시험(PLAN A32)')
    ap.add_argument('--members', type=int, default=20, help='동시 회원 수')
    ap.add_argument('--jobs', type=int, default=1, help='회원마다 발급 요청 수')
    ap.add_argument('--workers', type=int, default=2, help='작업기 수')
    ap.add_argument('--delay', type=float, default=0.5, help='가짜 렌더 1건 지연(초)')
    ap.add_argument('--real', action='store_true', help='가짜 렌더 대신 실제 render_job.py(합성 AI). 소규모로만')
    ap.add_argument('--limits', choices=('relaxed', 'default'), default='relaxed', help='relaxed: 속도 제한·한도 풀기 / default: 서버 기본값')
    ap.add_argument('--distinct-ip', action='store_true', help='회원마다 다른 IP(X-Forwarded-For, DS_TRUST_PROXY=1). 없으면 모두 127.0.0.1')
    ap.add_argument('--preview', action='store_true', help='발급 전에 인쇄 미리보기(POST /api/previews)도 요청')
    ap.add_argument('--editor-calls', action='store_true',
                    help='편집기처럼 /api/me(처음·발급 직전)와 내 작업 목록 GET /api/jobs(처음·작업이 끝날 때)도 부름')
    ap.add_argument('--no-download', dest='download', action='store_false', help='다운로드를 하지 않음')
    ap.add_argument('--poll', type=float, default=0.3, help='상태 조회 최소 간격(초, 서버 poll_after_sec과 2초 중 작은 값 이상)')
    ap.add_argument('--interval', type=float, default=0.2, help='작업기 빈 대기열 확인 간격(초)')
    ap.add_argument('--timeout', type=float, default=180, help='전체 제한 시간(초). 이때까지 끝 상태가 아닌 작업은 손실로 셈')
    ap.add_argument('--pdf-kb', type=int, default=20, help='가짜 렌더 PDF 크기(KB)')
    ap.add_argument('--server-env', action='append', help='서버 설정 덮어쓰기 KEY=VALUE (여러 번)')
    ap.add_argument('--keep', action='store_true', help='임시 폴더(로그)를 지우지 않음')
    ap.add_argument('--json', help='결과 JSON 경로(없으면 표준출력)')
    return ap.parse_args(argv)


def main():
    opt = parse()
    res = run(opt)
    s = json.dumps(res, ensure_ascii=False, indent=1)
    if opt.json:
        with open(opt.json, 'w', encoding='utf8') as f: f.write(s)
    print(s)
    j = res['jobs']
    sys.exit(0 if j['lost'] == 0 and j['duplicate_renders'] == 0 and res['requests']['http_5xx_or_conn_error'] == 0 else 1)


if __name__ == '__main__':
    main()
