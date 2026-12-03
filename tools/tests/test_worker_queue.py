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
    e.update({k: v for k, v in os.environ.items() if k in ('DS_ICC', 'DS_CHROMIUM')})   # 렌더 설정(conftest가 정함)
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


def test_long_render_does_not_loop_forever(tmp_path, monkeypatch):
    """W1: 렌더(4초) > 점유 제한(2초). 지금 대기열은 점유 연장을 모르므로 작업기가 렌더 제한을 줄이고,
    재점유될 때마다 시도 횟수를 이어 세어 4번째 시도 뒤 'failed'로 끝낸다(무한 반복 없음)."""
    src = tmp_path / 'a.ai'; src.write_bytes(b'%PDF fake')
    cat = catalog(tmp_path, src)
    stub = write_stub(tmp_path)
    srv = QServer(tmp_path, DS_LEASE_SEC=2)
    for k in list(os.environ):
        if k.startswith(('DS_', 'STUB_')):
            monkeypatch.delenv(k)
    monkeypatch.setenv('DS_WORKER_TOKEN', srv.keys['DS_WORKER_TOKEN'])
    monkeypatch.setenv('DS_LEASE_SEC', '2')
    monkeypatch.setenv('DS_WORKER_RETRY_DELAYS', '0.1,0.1,0.1')
    monkeypatch.setenv('STUB_MODE', 'sleep:4')
    monkeypatch.setenv('STUB_RESULT', '1')
    monkeypatch.setenv('STUB_COUNT', str(tmp_path / 'n'))
    try:
        m = srv.login()
        jid = m.submit(SPEC).json()['id']
        logs = []
        w = DW.Worker('http://127.0.0.1:%d' % srv.port, str(cat), str(tmp_path / 'out'), render=stub,
                      interval=0.2, log=lambda *a: logs.append(' '.join(map(str, a))))
        deadline = time.time() + 90
        while time.time() < deadline:
            w.run(max_loops=1)
            st = m.status(jid).json()
            if st['status'] in ('failed', 'ready', 'hold'):
                break
        assert st['status'] == 'failed', (st, logs[-5:])
        assert '시간 초과' in st.get('error', '') and '4회' in st.get('error', '')
        assert w.hb_supported is False
        assert count(tmp_path / 'n') == 4                                   # 렌더는 정확히 4번
        for _ in range(10):                                                 # 그 뒤로는 아무 일도 없음
            w.run(max_loops=1)
        assert count(tmp_path / 'n') == 4 and m.status(jid).json()['status'] == 'failed'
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
