"""A13 큰 파일 처리와 잠금: 스트리밍 업로드·다운로드, 메모리, 느린 연결, Content-Length 방어.

메모리 측정 방법: 서버 프로세스의 /proc/<pid>/status 의 VmHWM(최대 상주 메모리, kB)을
업로드 전(시작·로그인·작은 요청을 마친 뒤)과 300MB 업로드·다운로드 뒤에 읽어 차이를 본다.
VmHWM은 프로세스가 지금까지 쓴 최대값이므로 전송 중 순간 최대치까지 잡힌다. 페이지 캐시는 포함되지 않는다.
"""
import hashlib, importlib.util, json, os, socket, threading, time
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

BIG_MB = int(os.environ.get('DS_TEST_BIG_MB', '300'))
MEM_LIMIT_KB = 50 * 1024


def make_big(path, mb):
    h = hashlib.sha256()
    block = os.urandom(1 << 20)
    with open(path, 'wb') as f:
        head = b'%PDF-1.4\n'
        f.write(head); h.update(head)
        for i in range(mb):
            b = i.to_bytes(4, 'big') + block[4:]
            f.write(b); h.update(b)
    return h.hexdigest(), os.path.getsize(path)


def stream_put(srv, path, fp, size, headers, stop_after=None):
    c = srv.conn(timeout=120)
    c.putrequest('PUT', path)
    for k, v in headers.items():
        c.putheader(k, v)
    c.putheader('Content-Length', str(size))
    c.endheaders()
    sent = 0
    with open(fp, 'rb') as f:
        while True:
            b = f.read(1 << 20)
            if not b:
                break
            c.send(b)
            sent += len(b)
            if stop_after and sent >= stop_after:
                c.sock.close()        # 중간에 끊기
                return None, None
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, body


class Poller(threading.Thread):
    """다른 요청이 막히지 않는지: 상태 조회를 계속 보내며 가장 긴 응답 시간을 잰다."""

    def __init__(self, member, jid):
        super().__init__(daemon=True)
        self.m, self.jid, self.stop, self.max, self.n, self.errors = member, jid, threading.Event(), 0.0, 0, []

    def run(self):
        while not self.stop.is_set():
            t = time.monotonic()
            try:
                r = self.m.status(self.jid)
                if r.status != 200:
                    self.errors.append(r.status)
            except Exception as e:
                self.errors.append(repr(e))
            self.max = max(self.max, time.monotonic() - t)
            self.n += 1
            time.sleep(0.05)


def raw(srv, data, timeout=5, wait_close=True):
    """원시 소켓으로 보내고 응답(또는 닫힘)까지 걸린 시간과 상태 줄."""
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
            if not wait_close and b'\r\n\r\n' in buf:
                break
    except (socket.timeout, ConnectionResetError):
        pass
    s.close()
    return time.monotonic() - t, buf.split(b'\r\n', 1)[0].decode('latin1')


@pytest.fixture
def srv(tmp_path):
    s = L.QServer(tmp_path)
    yield s
    s.stop()


def test_big_upload_download_memory_and_lock(tmp_path):
    srv = L.QServer(tmp_path, DS_IO_TIMEOUT=30)
    try:
        big = tmp_path / 'big.pdf'
        sha, size = make_big(big, BIG_MB)
        m = srv.login('1001')
        jid = m.submit().json()['id']
        assert srv.claim()['id'] == jid
        for _ in range(5):
            m.status(jid)
        time.sleep(0.3)
        base = srv.proc_status('VmHWM')

        poll = Poller(m, jid); poll.start()
        t0 = time.monotonic()
        st, body = stream_put(srv, '/api/worker/%s/result' % jid, big, size,
                              srv.worker(**{'Content-Type': 'application/pdf', 'X-Content-SHA256': sha}))
        up_s = time.monotonic() - t0
        poll.stop.set(); poll.join()
        assert st == 200, body
        assert json.loads(body)['sha256'] == sha
        up_peak = srv.proc_status('VmHWM')
        print('\n[A13] 업로드 %dMB %.1f초, 그동안 상태 조회 %d회 최대 %.3f초, 메모리 최대 증가 %.1fMB'
              % (BIG_MB, up_s, poll.n, poll.max, (up_peak - base) / 1024))
        assert poll.errors == [] and poll.n >= 3
        assert poll.max < 1.0
        assert srv.part_files() == []
        stored = [p for p in (srv.data / 'files').glob('*.pdf')]
        assert len(stored) == 1 and stored[0].stat().st_size == size

        url = m.status(jid).json()['download_url']
        # 끊긴 다운로드: 횟수 불변
        sk = socket.create_connection(('127.0.0.1', srv.port), timeout=30)
        form = 'csrf=' + m.csrf
        sk.sendall(('POST %s HTTP/1.1\r\nHost: x\r\nCookie: %s\r\nContent-Type: application/x-www-form-urlencoded\r\nContent-Length: %d\r\n\r\n%s'
                    % (url, m.cookie, len(form), form)).encode())
        got = b''
        while len(got) < 5 << 20:
            got += sk.recv(1 << 20)
        assert got.startswith(b'HTTP/1.0 200')
        sk.close()
        time.sleep(1.5)
        assert m.status(jid).json()['downloads'] == 0

        # 끝까지 받은 다운로드: 1MB씩 읽으며 해시, 그동안 다른 요청도 빠르게
        poll = Poller(m, jid); poll.start()
        t0 = time.monotonic()
        c = srv.conn(timeout=60)
        c.request('POST', url, body=('csrf=' + m.csrf).encode(), headers=m.h(**{'Content-Type': 'application/x-www-form-urlencoded'}))
        r = c.getresponse()
        assert r.status == 200 and int(r.getheader('Content-Length')) == size
        h, got = hashlib.sha256(), 0
        while True:
            b = r.read(1 << 20)
            if not b:
                break
            h.update(b); got += len(b)
        c.close()
        dn_s = time.monotonic() - t0
        poll.stop.set(); poll.join()
        assert got == size and h.hexdigest() == sha
        time.sleep(0.3)
        st = m.status(jid).json()
        assert st['downloads'] == 1 and st['status'] == 'downloaded'
        peak = srv.proc_status('VmHWM')
        print('[A13] 다운로드 %.1f초, 상태 조회 최대 %.3f초, 메모리 최대 증가(업로드·다운로드 전체) %.1fMB (기준 %.1fMB)'
              % (dn_s, poll.max, (peak - base) / 1024, base / 1024))
        assert poll.max < 1.0
        assert peak - base <= MEM_LIMIT_KB
    finally:
        srv.stop()


def test_interrupted_upload_cleans_temp(srv, tmp_path):
    m = srv.login('1001')
    jid = m.submit().json()['id']
    srv.claim()
    f = tmp_path / 'mid.pdf'
    sha, size = make_big(f, 8)
    st, _ = stream_put(srv, '/api/worker/%s/result' % jid, f, size, srv.worker(), stop_after=3 << 20)
    assert st is None
    # 서버가 끊긴 업로드의 처리(임시 파일 삭제 포함)를 끝냈다는 로그 줄을 기다린 뒤 확인한다.
    # 예전에는 ".part가 없으면 끝" + 5초 제한으로 봤는데, ① 서버가 .part를 만들기 전에 확인하면 곧바로 통과해 버리고
    # ② 디스크가 바쁠 때(직전 300MB 시험의 쓰기) 서버의 쓰기가 5초보다 늦어지면 실패했다(가끔 실패의 원인).
    line = '"PUT /api/worker/%s/result" 끊김' % jid
    deadline = time.time() + 60
    while line not in srv.log() and time.time() < deadline:
        time.sleep(0.05)
    assert line in srv.log()
    assert srv.part_files() == []
    assert m.status(jid).json()['status'] == 'rendering'
    assert not list((srv.data / 'files').glob('*.pdf'))
    st, body = stream_put(srv, '/api/worker/%s/result' % jid, f, size, srv.worker(**{'X-Content-SHA256': sha}))
    assert st == 200, body


def test_slow_connections_do_not_block(tmp_path):
    srv = L.QServer(tmp_path, DS_IO_TIMEOUT=3, DS_MIN_RATE=1000)
    try:
        m = srv.login('1001')
        jid = m.submit().json()['id']
        srv.claim()
        tok = srv.keys['DS_WORKER_TOKEN']
        # 1) 느린 업로드: 0.5초에 1바이트
        s1 = socket.create_connection(('127.0.0.1', srv.port), timeout=15)
        s1.sendall(('PUT /api/worker/%s/result HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer %s\r\nContent-Length: 1000000\r\n\r\n%%PDF'
                    % (jid, tok)).encode())
        closed = {}

        def drip():
            t = time.monotonic()
            try:
                for _ in range(40):
                    s1.sendall(b'x')
                    time.sleep(0.5)
            except OSError:
                pass
            closed['t'] = time.monotonic() - t
        th = threading.Thread(target=drip, daemon=True); th.start()
        # 2) 머리말을 끝내지 않는 연결
        s2 = socket.create_connection(('127.0.0.1', srv.port), timeout=15)
        s2.sendall(b'GET /api/me HTTP/1.1\r\nHost: x\r\n')
        # 3) 연결만 하고 아무것도 안 보냄
        s3 = socket.create_connection(('127.0.0.1', srv.port), timeout=15)
        time.sleep(0.3)
        worst = 0.0
        for i in range(15):
            t = time.monotonic()
            assert m.status(jid).status == 200
            assert m.submit().status in (201, 429)
            assert srv.req('POST', '/api/worker/claim', b'', srv.worker()).status in (200, 204)
            worst = max(worst, time.monotonic() - t)
        print('\n[A13] 느린 연결 3개가 있는 동안 요청 묶음 최대 %.3f초' % worst)
        assert worst < 1.0
        # 시간 제한으로 서버가 끊는다
        t = time.monotonic()
        assert s2.recv(100) == b''          # 응답 없이 닫힘
        s2_t = time.monotonic() - t
        t = time.monotonic()
        assert s3.recv(100) == b''
        s3_t = time.monotonic() - t
        th.join(25)
        print('[A13] 끊긴 시점: 느린 업로드 %.1f초, 머리말 미완 %.1f초 추가, 무응답 %.1f초 추가' % (closed.get('t', -1), s2_t, s3_t))
        assert closed.get('t', 99) < 12      # 40바이트(20초)를 다 보내기 전에 서버가 끊음
        assert srv.part_files() == []
        assert m.status(jid).json()['status'] == 'rendering'
        for s in (s1, s2, s3):
            s.close()
    finally:
        srv.stop()


def test_content_length_defense(srv):
    m = srv.login('1001')
    jid = m.submit().json()['id']
    srv.claim()
    w = 'Authorization: Bearer %s\r\n' % srv.keys['DS_WORKER_TOKEN']
    mem = 'Cookie: %s\r\nX-CSRF-Token: %s\r\nContent-Type: application/json\r\n' % (m.cookie, m.csrf)
    put = 'PUT /api/worker/%s/result HTTP/1.1\r\nHost: x\r\n%s' % (jid, w)
    post = 'POST /api/jobs HTTP/1.1\r\nHost: x\r\n%s' % mem
    cases = [
        (put + 'Content-Length: -1\r\n\r\n%PDF', '400'),
        (put + 'Content-Length: -99999999\r\n\r\n', '400'),
        (put + 'Content-Length: +5\r\n\r\n%PDF-', '400'),
        (put + 'Content-Length: 1e3\r\n\r\n', '400'),
        (put + 'Content-Length: 5\r\nContent-Length: 6\r\n\r\n%PDF-', '400'),
        (put + 'Content-Length: 999999999999\r\n\r\n%PDF', '413'),
        (put + 'Content-Length: 9999999999999999999999\r\n\r\n', '400'),
        (put + 'Transfer-Encoding: chunked\r\n\r\n5\r\n%PDF-\r\n0\r\n\r\n', '411'),
        (put + '\r\n', '411'),
        (post + 'Content-Length: -1\r\n\r\n{}', '400'),
        (post + 'Content-Length: 10000000\r\n\r\n{', '413'),
    ]
    for req, code in cases:
        dt, line = raw(srv, req.encode(), timeout=5)
        assert code in line, (req.splitlines()[-2:], line)
        assert dt < 2.0, (req, dt)
    assert m.status(jid).json()['status'] == 'rendering'
    assert srv.part_files() == []


def test_connection_cap(tmp_path):
    srv = L.QServer(tmp_path, DS_MAX_CONN=3, DS_IO_TIMEOUT=5)
    try:
        idle = [socket.create_connection(('127.0.0.1', srv.port), timeout=5) for _ in range(3)]
        time.sleep(0.3)
        dt, line = raw(srv, b'GET /api/me HTTP/1.1\r\nHost: x\r\n\r\n', timeout=3)
        assert '503' in line and dt < 1.0
        for s in idle:
            s.close()
        time.sleep(0.3)
        assert srv.req('GET', '/api/me').status == 401          # 자리가 나면 정상 처리
    finally:
        srv.stop()


def test_config_defaults(monkeypatch, tmp_path):
    for k, v in L.rand_keys().items():
        monkeypatch.setenv(k, v)
    for k in ('DS_SWEEP_SEC', 'DS_IO_TIMEOUT', 'DS_DEV_AUTH', 'DS_MAX_PDF'):
        monkeypatch.delenv(k, raising=False)
    L.DQ.load_config(str(tmp_path))
    assert L.DQ.CFG['sweep'] == 60 and L.DQ.CFG['io_timeout'] == 30 and L.DQ.CFG['dev_auth'] is False
    assert L.DQ.CFG['max_pdf'] == 500_000_000 and L.DQ.CHUNK == 1 << 20


def test_rejected_body_drain_is_bounded(srv):
    """거절한 요청의 남은 본문 읽기(drain)가 연결을 오래 붙잡지 않는다: 본문이 오지 않으면 DS_DRAIN_IDLE_SEC(1초) 뒤,
    아주 느리게 흘려 보내면 평균 속도 규칙(처음 5초 + DS_MIN_RATE)으로 닫는다. 한도(8MB)보다 큰 본문은 읽지 않고 바로 닫는다."""
    m = srv.login('1001')
    head = ('POST /api/jobs HTTP/1.1\r\nHost: x\r\nCookie: %s\r\nX-CSRF-Token: %s\r\nContent-Type: application/json\r\n'
            % (m.cookie, m.csrf))
    dt, line = raw(srv, (head + 'Content-Length: 200000\r\n\r\n{').encode(), timeout=10)
    assert '413' in line and 0.5 < dt < 3.0, (line, dt)
    dt, line = raw(srv, (head + 'Content-Length: 9000000\r\n\r\n{').encode(), timeout=10)
    assert '413' in line and dt < 1.0, (line, dt)
    s = socket.create_connection(('127.0.0.1', srv.port), timeout=15)
    s.sendall((head + 'Content-Length: 200000\r\n\r\n{').encode())
    t = time.monotonic()
    closed = None
    try:
        for _ in range(40):                       # 0.5초마다 1바이트(서버의 1초 무응답 기준에는 안 걸림)
            time.sleep(0.5)
            s.sendall(b' ')
    except OSError:
        closed = time.monotonic() - t
    s.close()
    assert closed is not None and closed < 10, closed
