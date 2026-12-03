"""ds_queue.py 시험용 도우미 (시험 없음). 각 test_queue_*.py가 경로로 불러 씁니다 (conftest에 의존하지 않음).

비밀값은 시험마다 secrets로 새로 만들고 파일에 남기지 않습니다.
"""
import hashlib, http.client, importlib.util, json, os, queue, re, secrets, subprocess, sys, threading, time, urllib.parse
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
QUEUE = TOOLS / 'ds_queue.py'
SECRET_ENVS = ('DS_WORKER_TOKEN', 'DS_WIZHOME_KEY', 'DS_SESSION_KEY', 'DS_LINK_KEY')


def load_queue_module(name='ds_queue_under_test'):
    sys.dont_write_bytecode = True   # 저장소의 __pycache__를 건드리지 않게
    spec = importlib.util.spec_from_file_location(name, QUEUE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


DQ = load_queue_module()


def rand_keys():
    return {n: secrets.token_urlsafe(32) for n in SECRET_ENVS}


def clean_env():
    return {k: v for k, v in os.environ.items() if not k.startswith('DS_')}


def mint(key, sub='1001', tier='premium', **over):
    now = int(time.time())
    c = {'iss': 'wizhome', 'aud': 'ds', 'sub': sub, 'tier': tier, 'tier_exp': now + 86400,
         'iat': now, 'exp': now + 300, 'jti': secrets.token_hex(16)}
    for k, v in over.items():
        if v is None:
            c.pop(k, None)
        else:
            c[k] = v
    return DQ.jwt_encode(c, key)


def fake_pdf(n=2000):
    return b'%PDF-1.4\n' + os.urandom(n)


class Resp:
    def __init__(self, status, headers, body):
        self.status, self.headers, self.body = status, headers, body

    def header(self, name):
        for k, v in self.headers:
            if k.lower() == name.lower():
                return v
        return None

    def all(self, name):
        return [v for k, v in self.headers if k.lower() == name.lower()]

    def json(self):
        return json.loads(self.body) if self.body else None


class Member:
    def __init__(self, srv, cookie, csrf, sub):
        self.srv, self.cookie, self.csrf, self.sub = srv, cookie, csrf, sub

    def h(self, write=False, **extra):
        h = {'Cookie': self.cookie}
        if write:
            h['X-CSRF-Token'] = self.csrf
        h.update(extra)
        return h

    def submit(self, spec=None):
        spec = spec if spec is not None else {'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 2', 'text': '안녕'}]}, 'print': {'bleed_mm': 3}}
        return self.srv.req('POST', '/api/jobs', json.dumps(spec).encode(), self.h(True, **{'Content-Type': 'application/json'}))

    def status(self, jid):
        return self.srv.req('GET', '/api/jobs/' + jid, headers=self.h())

    def download(self, url, csrf=None, **extra):
        """확인 화면의 단추처럼 POST(form csrf)로 파일 받기 (A16)."""
        body = urllib.parse.urlencode({'csrf': self.csrf if csrf is None else csrf}).encode()
        return self.srv.req('POST', url, body, self.h(**dict({'Content-Type': 'application/x-www-form-urlencoded'}, **extra)))

    def jreq(self, method, path, obj=None, **extra):
        body = None if obj is None else json.dumps(obj).encode()
        h = self.h(method in ('POST', 'PUT', 'DELETE'), **dict({'Content-Type': 'application/json'} if body is not None else {}, **extra))
        return self.srv.req(method, path, body, h)


# A15의 한도·속도 제한·중복 방지는 기존 흐름 시험(같은 명세를 여러 번 접수, 한 IP에서 많은 요청)과 부딪히므로
# 기본으로 풀어 둔다. 한도 자체를 시험할 때는 QServer(..., relax=False) 또는 해당 환경변수를 직접 준다.
RELAX = {'DS_RATE_IP_PER_MIN': 0, 'DS_RATE_IP_MEMBER_PER_MIN': 0, 'DS_RATE_MEMBER_PER_MIN': 0, 'DS_RATE_ISSUE_PER_MIN': 0, 'DS_DEDUP_SEC': 0,
         'DS_LIMIT_PREMIUM_MONTH': 100000, 'DS_LIMIT_PREMIUM_DAY': 100000, 'DS_LIMIT_GOLD_MONTH': 100000, 'DS_LIMIT_GOLD_DAY': 100000,
         'DS_RATE_STATUS_PER_MIN': 0, 'DS_RATE_STATUS_IP_PER_MIN': 0, 'DS_RATE_JOBS_LIST_PER_MIN': 0,
         'DS_RATE_DOWNLOAD_PER_MIN': 0, 'DS_RATE_DOWNLOAD_IP_PER_MIN': 0, 'DS_RATE_DOWNLOAD_FAIL_PER_MIN': 0, 'DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN': 0}


class QServer:
    def __init__(self, tmp, keys=None, relax=True, **env):
        self.tmp = Path(tmp)
        self.tmp.mkdir(parents=True, exist_ok=True)
        self.keys = keys or rand_keys()
        self.data = self.tmp / 'data'
        e = clean_env()
        e.update(self.keys)
        e.update({'DS_IO_TIMEOUT': '10', 'DS_SWEEP_SEC': '1'})
        # 권리 확인(DS_REQUIRE_RIGHTS_ACK, 서버 기본 켜짐)은 편집기가 POST /api/rights를 부르게 바뀔 때까지 시험 서버에서 끈다
        # (다른 담당의 실서버 시험 test_editor_real·test_worker_assets가 그림을 올림). 켠 상태는 test_queue_rights.py가 시험한다.
        e['DS_REQUIRE_RIGHTS_ACK'] = '0'
        if relax:
            e.update({k: str(v) for k, v in RELAX.items()})
        e.update({k: str(v) for k, v in env.items()})
        self.log_path = self.tmp / ('server-%s.log' % secrets.token_hex(3))
        self.logf = open(self.log_path, 'wb')
        self.p = subprocess.Popen([sys.executable, '-I', '-B', str(QUEUE), '--port', '0', '--data', str(self.data)],
                                  stdout=subprocess.PIPE, stderr=self.logf, env=e)
        self.out, self.port = '', None
        lines = queue.Queue()

        def reader():
            for line in self.p.stdout:
                lines.put(line.decode('utf8', 'replace'))
            lines.put(None)
        threading.Thread(target=reader, daemon=True).start()
        deadline = time.time() + 15
        while time.time() < deadline and self.port is None:
            try:
                line = lines.get(timeout=0.5)
            except queue.Empty:
                continue
            if line is None:
                break
            self.out += line
            m = re.search(r'대기열 서버 127\.0\.0\.1:(\d+)', line)
            if m:
                self.port = int(m.group(1))
        if self.port is None:
            self.stop()
            raise RuntimeError('서버 시작 실패: ' + self.out + self.log())

    def stop(self):
        if self.p.poll() is None:
            self.p.terminate()
            try: self.p.wait(5)
            except subprocess.TimeoutExpired: self.p.kill()
        self.logf.close()

    def log(self):
        if not self.logf.closed:
            self.logf.flush()
        return self.log_path.read_text('utf8', 'replace')

    def conn(self, timeout=30, blocksize=1 << 20):
        return http.client.HTTPConnection('127.0.0.1', self.port, timeout=timeout, blocksize=blocksize)

    def req(self, method, path, body=None, headers=None, timeout=30):
        c = self.conn(timeout)
        try:
            c.request(method, path, body=body, headers=headers or {})
            r = c.getresponse()
            return Resp(r.status, r.getheaders(), r.read())
        finally:
            c.close()

    def worker(self, **extra):
        h = {'Authorization': 'Bearer ' + self.keys['DS_WORKER_TOKEN']}
        h.update(extra)
        return h

    def login(self, sub='1001', tier='premium', key=None, **claims):
        tok = mint(key or self.keys['DS_WIZHOME_KEY'], sub, tier, **claims)
        r = self.req('GET', '/auth/handoff?token=' + tok + '&next=/editor')
        assert r.status == 302, (r.status, r.body)
        jar = {}
        for sc in r.all('Set-Cookie'):
            k, v = sc.split(';', 1)[0].split('=', 1)
            jar[k] = v
        return Member(self, 'ds_session=' + jar['ds_session'], jar['ds_csrf'], sub)

    def claim(self, worker=None):
        body = b'' if worker is None else json.dumps({'worker': worker}).encode()
        r = self.req('POST', '/api/worker/claim', body, self.worker())
        assert r.status == 200, (r.status, r.body)
        return r.json()

    def upload(self, jid, data, **extra):
        h = self.worker(**{'Content-Type': 'application/pdf', 'X-Content-SHA256': hashlib.sha256(data).hexdigest()})
        h.update(extra)
        return self.req('PUT', '/api/worker/%s/result' % jid, data, h)

    def ready_job(self, member, data=None):
        """접수 -> 점유 -> 업로드까지 진행한 작업 번호와 다운로드 주소."""
        r = member.submit()
        assert r.status == 201, r.body
        jid = r.json()['id']
        while True:   # 앞서 남은 대기 작업은 실패 처리하고 이 작업을 찾는다
            job = self.claim()
            if job['id'] == jid:
                break
            self.req('POST', '/api/worker/%s/fail' % job['id'], b'{"error":"skip"}', self.worker())
        r = self.upload(jid, data or fake_pdf())
        assert r.status == 200, r.body
        st = member.status(jid).json()
        return jid, st['download_url']

    def proc_status(self, field):
        for line in open('/proc/%d/status' % self.p.pid):
            if line.startswith(field + ':'):
                return int(line.split()[1])   # kB
        raise KeyError(field)

    def part_files(self):
        d = self.data / 'files'
        return sorted(p.name for p in d.iterdir() if p.name.endswith('.part')) if d.exists() else []
