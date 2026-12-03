"""A17 작업기 + 실제 대기열 서버(ds_queue.py, 127.0.0.1) 시험.

- 작업기 프로세스(--once)가 새 업로드 방식(메타 선전송, 파일 스트림, SHA-256, Content-Length)으로 결과를 올려 회원이 받는다.
- 무한 반복 W1: 렌더가 점유 제한보다 오래 걸려도(서버가 점유 연장을 모르는 지금 판) 상한 뒤 'failed'로 끝난다.
- (gs·poppler가 있으면) 실제 render_job.py + 합성 AI로 끝까지.
"""
import hashlib, json, os, subprocess, sys, time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_queue_lib import QServer, clean_env  # noqa: E402
from test_worker_lib import TOOLS, count, load_worker, write_stub  # noqa: E402

DW = load_worker()
SPEC = {'product_id': 'P1', 'edits': {'texts': [{'name': '텍스트 1', 'text': '안녕'}]}, 'print': {'bleed_mm': 0}}


def catalog(tmp, path):
    p = tmp / 'catalog.json'
    p.write_text(json.dumps({'P1': {'type': 'ai', 'path': str(path)}}), encoding='utf8')
    return p


def run_worker(srv, tmp, cat, render=None, extra_env=None, timeout=300):
    e = clean_env()
    e.update({k: v for k, v in os.environ.items() if k in ('DS_ICC', 'DS_ICC_DEV', 'DS_ALLOW_NO_ICC', 'DS_CHROMIUM')})   # 렌더 설정(conftest가 정함)
    e.update({'DS_WORKER_TOKEN': srv.keys['DS_WORKER_TOKEN'], 'DS_WORKER_TMP': str(tmp / 'wtmp'),
              'PYTHONDONTWRITEBYTECODE': '1'})
    e.update(extra_env or {})
    (tmp / 'wtmp').mkdir(exist_ok=True)
    cmd = [sys.executable, '-I', str(TOOLS / 'ds_worker.py'), '--server', 'http://127.0.0.1:%d' % srv.port,
           '--catalog', str(cat), '--out', str(tmp / 'endprintfile'), '--once', '--interval', '0.2']
    if render:
        cmd += ['--render', render]
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e, timeout=timeout)


def download(srv, m, jid):
    st = m.status(jid).json()
    assert st['status'] == 'ready', (st.get('error'), st)
    r = srv.req('GET', st['download_url'], headers=m.h())
    if r.status == 200 and r.body[:4] == b'%PDF':
        return r.body
    r = srv.req('POST', st['download_url'], b'', m.h(True))   # 확인 화면 방식(A16)이면 POST로
    assert r.status == 200, r.status
    return r.body


def test_worker_process_uploads_and_member_downloads(tmp_path):
    src = tmp_path / 'a.ai'; src.write_bytes(b'%PDF fake')
    cat = catalog(tmp_path, src)
    stub = write_stub(tmp_path)
    srv = QServer(tmp_path)
    try:
        m = srv.login()
        r = m.submit(SPEC)
        assert r.status == 201, r.body
        jid = r.json()['id']
        p = run_worker(srv, tmp_path, cat, stub, {'STUB_RESULT': '1', 'STUB_COUNT': str(tmp_path / 'n')})
        out = p.stdout.decode('utf8', 'replace')
        assert p.returncode == 0, out
        body = download(srv, m, jid)
        local = list((tmp_path / 'endprintfile').glob('*/*/%s/print.pdf' % jid))
        assert len(local) == 1 and hashlib.sha256(body).hexdigest() == hashlib.sha256(local[0].read_bytes()).hexdigest()
        assert os.listdir(tmp_path / 'wtmp') == []                          # 임시 폴더 정리
        assert 'X-Meta' not in srv.log()
    finally:
        srv.stop()


def _env_for(monkeypatch, srv, tmp_path, **kw):
    for k in list(os.environ):
        if k.startswith(('DS_', 'STUB_')) and k not in ('DS_ICC', 'DS_ICC_DEV', 'DS_CHROMIUM', 'DS_ALLOW_NO_ICC'):
            monkeypatch.delenv(k)
    monkeypatch.setenv('DS_WORKER_TOKEN', srv.keys['DS_WORKER_TOKEN'])
    monkeypatch.setenv('STUB_RESULT', '1')
    monkeypatch.setenv('STUB_COUNT', str(tmp_path / 'n'))
    for k, v in kw.items():
        monkeypatch.setenv(k, str(v))


def test_long_render_kept_alive_by_heartbeat_and_not_duplicated(tmp_path, monkeypatch):
    """A17: 렌더(4초) > 점유 제한(2초). 대기열의 점유 연장(/api/worker/heartbeat)으로 점유를 지켜
    다른 작업기에 넘어가지 않고 한 번 렌더로 끝난다. (DS_WORKER_HEARTBEAT_SEC 기본 60초여도 작업기가 점유 제한의 1/3로 줄임)"""
    src = tmp_path / 'a.ai'; src.write_bytes(b'%PDF fake')
    cat = catalog(tmp_path, src)
    stub = write_stub(tmp_path)
    srv = QServer(tmp_path, DS_LEASE_SEC=2)
    _env_for(monkeypatch, srv, tmp_path, DS_LEASE_SEC=2, STUB_MODE='sleep:4')
    try:
        m = srv.login()
        jid = m.submit(SPEC).json()['id']
        logs = []
        w = DW.Worker('http://127.0.0.1:%d' % srv.port, str(cat), str(tmp_path / 'out'), render=stub,
                      interval=0.2, log=lambda *a: logs.append(' '.join(map(str, a))))
        import threading
        t = threading.Thread(target=w.run, kwargs={'once': True})
        t.start()
        time.sleep(3)                                                      # 점유 제한(2초)이 지난 렌더 중
        assert srv.req('POST', '/api/worker/claim', b'', srv.worker()).status == 204   # 다른 작업기가 가져갈 수 없음
        t.join(60)
        st = m.status(jid).json()
        assert st['status'] == 'ready', (st, logs[-5:])
        assert w.hb_supported is True and count(tmp_path / 'n') == 1          # 렌더는 한 번
    finally:
        srv.stop()


def test_lost_lease_on_real_queue_stops_without_upload(tmp_path, monkeypatch):
    """대기열이 lost를 돌려주면(관리자가 작업을 되돌림 등) 렌더를 멈추고 올리지 않는다"""
    src = tmp_path / 'a.ai'; src.write_bytes(b'%PDF fake')
    cat = catalog(tmp_path, src)
    stub = write_stub(tmp_path)
    srv = QServer(tmp_path)
    _env_for(monkeypatch, srv, tmp_path, STUB_MODE='sleep:30', DS_WORKER_HEARTBEAT_SEC='0.2')
    try:
        m = srv.login()
        jid = m.submit(SPEC).json()['id']
        w = DW.Worker('http://127.0.0.1:%d' % srv.port, str(cat), str(tmp_path / 'out'), render=stub,
                      interval=0.2, log=lambda *a: None)
        job = json.loads(DW.call('http://127.0.0.1:%d/api/worker/claim' % srv.port, 'POST', json.dumps({'worker': w.name}).encode(),
                                 srv.worker(**{'Content-Type': 'application/json'}))[1])
        assert job['id'] == jid
        import threading
        res = []
        t = threading.Thread(target=lambda: res.append(w.process(job)))
        t.start()
        time.sleep(1.5)
        # 다른 이름의 작업기가 같은 작업을 연장하려 하면 lost (점유는 claim 때 이름을 댄 작업기 것)
        r = srv.req('POST', '/api/worker/heartbeat', json.dumps({'worker': 'other', 'jobs': [jid]}).encode(),
                    srv.worker(**{'Content-Type': 'application/json'}))
        assert r.status == 200 and r.json()['lost'] == [jid]
        srv.req('POST', '/api/worker/%s/fail' % jid, b'{"error":"admin"}', srv.worker(**{'Content-Type': 'application/json'}))
        t0 = time.time()
        t.join(20)
        assert res == ['lost'] and time.time() - t0 < 10                    # 30초 렌더를 기다리지 않고 멈춤
        assert count(tmp_path / 'n') == 1 and not list((tmp_path / 'out').glob('*/*/%s/print.pdf' % jid))
        assert m.status(jid).json()['status'] == 'failed'
    finally:
        srv.stop()


def test_real_render_job_end_to_end(tmp_path, fx):
    """실제 render_job.py(옵션이 있으면 --result-json, 없으면 출력 문장 호환 경로) + 합성 AI"""
    from conftest import needs_render  # noqa: F401
    import shutil
    if not all(shutil.which(c) for c in ('gs', 'pdffonts', 'pdfimages')):
        pytest.skip('렌더에 필요한 gs 또는 poppler-utils 없음')
    cat = catalog(tmp_path, fx['ai'])
    srv = QServer(tmp_path)
    try:
        m = srv.login()
        jid = m.submit(SPEC).json()['id']
        p = run_worker(srv, tmp_path, cat, None, timeout=600)
        out = p.stdout.decode('utf8', 'replace')
        assert p.returncode == 0, out
        body = download(srv, m, jid)
        assert body[:5] == b'%PDF-'
        meta = json.loads(next((tmp_path / 'endprintfile').glob('*/*/%s/meta.json' % jid)).read_text(encoding='utf8'))
        assert meta['status'] == 'ready' and meta['sha256'] == hashlib.sha256(body).hexdigest()
        assert os.listdir(tmp_path / 'wtmp') == []
    finally:
        srv.stop()
