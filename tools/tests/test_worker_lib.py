"""ds_worker.py 시험용 도우미 (시험 없음): 가짜 렌더 프로그램(스텁)과 가짜 대기열 서버.

스텁은 render_job.py와 같은 인자(job.json --out 폴더 --work 폴더 [--result-json 파일])를 받고
결과 폴더(out/YYYY/MM/<번호>/print.pdf, meta.json, job.json)를 만든다. 동작은 환경변수로 정한다.
  STUB_MODE    ok | hold | fail | failtmp | crash | sleep:<초>[:child]
  STUB_RESULT  1이면 --result-json을 안다(도움말에 나옴)
  STUB_COUNT   호출마다 한 줄씩 붙일 파일
  STUB_LAST    받은 작업 명세를 복사해 둘 파일
  STUB_ARGV    받은 --work 경로를 한 줄씩 적을 파일
  STUB_ERR     실패 사유 문장(기본: 모드별), STUB_RETRY 1/0이면 결과 파일의 retryable을 그 값으로
  STUB_LINE    출력 문장 앞부분(기본 '작업') — 결과 파일 방식이 출력 문구에 기대지 않음을 보이는 데 씀
"""
import hashlib, http.server, importlib.util, json, os, sys, threading, time
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
sys.dont_write_bytecode = True
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

STUB = r'''
import argparse, datetime, hashlib, json, os, subprocess, sys, time
RES = os.environ.get('STUB_RESULT') == '1'
ap = argparse.ArgumentParser()
ap.add_argument('job'); ap.add_argument('--out', default='endprintfile'); ap.add_argument('--work')
if RES: ap.add_argument('--result-json'); ap.add_argument('--preview', action='store_true')
a = ap.parse_args()
if os.environ.get('STUB_COUNT'):
    with open(os.environ['STUB_COUNT'], 'a') as f: f.write('x\n')
if os.environ.get('STUB_ARGV'):     # 받은 --work 폴더와 그 안에 쓸 수 있는지 기록
    w_ok = bool(a.work) and os.path.isdir(a.work) and os.access(a.work, os.W_OK)
    with open(os.environ['STUB_ARGV'], 'a', encoding='utf8') as f:
        f.write(json.dumps({'work': os.path.abspath(a.work) if a.work else None, 'work_ok': w_ok}) + '\n')
job = json.load(open(a.job, encoding='utf8'))
if os.environ.get('STUB_LAST'):
    json.dump(job, open(os.environ['STUB_LAST'], 'w', encoding='utf8'), ensure_ascii=False)
if os.environ.get('STUB_IMGS'):     # 받은 그림 파일의 해시(작업기가 렌더 전에 놓아 둔 회원 그림 확인용)
    with open(os.environ['STUB_IMGS'], 'a', encoding='utf8') as f:
        for im in (job.get('edits') or {}).get('images') or []:
            f.write(json.dumps({'name': im['name'], 'file': im['file'],
                                'sha': hashlib.sha256(open(im['file'], 'rb').read()).hexdigest()}) + '\n')
mode = os.environ.get('STUB_MODE', 'ok')
if mode.startswith('sleep:'):
    parts = mode.split(':')
    if len(parts) > 2 and parts[2] == 'child':
        c = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
        open(os.environ['STUB_CHILD'], 'w').write(str(c.pid))
    time.sleep(float(parts[1])); mode = 'ok'
if mode == 'crash':
    os.kill(os.getpid(), 9)
jid = job['job_id']
if RES and a.preview:               # 미리보기: PNG + 결과 JSON만(결과 폴더 없음)
    os.makedirs(a.out, exist_ok=True)
    png = os.path.join(a.out, jid + '.preview.png')
    if mode == 'ok':
        from PIL import Image
        Image.new('RGB', (120, 20), (200, 30, 30)).save(png)
    ok = mode == 'ok'
    json.dump({'job_id': jid, 'kind': 'preview', 'status': 'preview' if ok else 'fail', 'preview_png': png if ok else None,
               'png_w': 120, 'png_h': 20, 'dpi': 16.9, 'trim_px': [0, 0, 120, 20], 'fields': {'텍스트 2': {'box_px': [1, 2, 30, 10], 'box_mm': [1, 2, 3, 4]}},
               'overlaps': [{'name': '텍스트 2', 'reason': 'overflow', 'detail': "넘침 '/원본/비밀/a.ai'", 'box_px': [1, 2, 30, 10]}] if ok else [],
               'blocking': [], 'warnings': ['경고 하나'], 'error': None if ok else (os.environ.get('STUB_ERR') or 'JobError: 미리보기 실패'),
               'retryable': mode == 'failtmp', 'seconds': 0.1, 'render_version': 'stub'}, open(a.result_json, 'w', encoding='utf8'))
    sys.exit(0 if ok else 2)
now = datetime.datetime.now().astimezone()
folder = os.path.join(a.out, now.strftime('%Y'), now.strftime('%m'), jid)
os.makedirs(folder, exist_ok=True)
status = {'ok': 'ready', 'hold': 'hold', 'fail': 'fail', 'failtmp': 'fail'}[mode]
err = {'fail': "LayerError: 레이어 없음 '/원본/비밀폴더/a.ai'", 'failtmp': 'TimeoutExpired: gs 300초'}.get(mode)
err = os.environ.get('STUB_ERR') or err         # 오류 문장만 바꿔 retryable 판정이 문장에 기대지 않음을 보일 때
sha = None
if status in ('ready', 'hold'):
    data = b'%PDF-1.4\n' + json.dumps(job, ensure_ascii=False).encode('utf8') + os.urandom(64)
    p = os.path.join(folder, 'print.pdf' if status == 'ready' else 'print_HOLD.pdf')
    open(p, 'wb').write(data); sha = hashlib.sha256(data).hexdigest()
json.dump(job, open(os.path.join(folder, 'job.json'), 'w', encoding='utf8'), ensure_ascii=False)
pf = [{'item': '이미지 해상도', 'result': 'fail' if status == 'hold' else 'ok', 'detail': '120/250ppi'}]
meta = {'job_id': jid, 'status': status, 'error': err, 'warnings': [], 'sha256': sha, 'trim_mm': [180.0, 30.0],
        'preflight': pf, 'created': now.isoformat(timespec='seconds')}
json.dump(meta, open(os.path.join(folder, 'meta.json'), 'w', encoding='utf8'), ensure_ascii=False)
if RES:
    json.dump({'job_id': jid, 'status': status, 'folder': folder, 'pdf': os.path.join(folder, 'print.pdf') if sha else None,
               'meta': os.path.join(folder, 'meta.json'), 'error': err,
               'retryable': mode == 'failtmp' if not os.environ.get('STUB_RETRY') else os.environ['STUB_RETRY'] == '1'},
              open(a.result_json, 'w', encoding='utf8'))
print('%s %s: %s (0.0초) -> %s' % (os.environ.get('STUB_LINE', '작업'), jid, status, folder))
sys.exit(0 if status == 'ready' else 2)
'''


def write_stub(tmp):
    p = Path(tmp) / 'stub_render.py'
    p.write_text(STUB, encoding='utf8')
    return str(p)


def load_worker():
    spec = importlib.util.spec_from_file_location('ds_worker_under_test', TOOLS / 'ds_worker.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def count(path):
    try:
        return len(Path(path).read_text().splitlines())
    except OSError:
        return 0


class FakeQueue:
    """작업기 쪽 API만 흉내 내는 대기열. 응답을 시험마다 바꿀 수 있다.
    hb: 'ok' | 'none'(404, 옛 서버) | 'lost'(첫 연장 뒤부터 lost) | 'bad'(200이지만 약속과 다른 본문)
        | 'lost_on_upload'(업로드가 시작되면 lost) ; upload: 응답 코드 목록(마지막 값 반복) 또는 'drop'
    assets: {asset_id: dict(data=바이트, ctype='image/png', sha=헤더 값(기본: 실제 해시), code=200, drop=False, clen=None)}
            없는 번호는 404 (A21 그림 받기)"""

    def __init__(self, jobs=(), hb='ok', upload=(200,), meta=(200,), assets=None):
        self.jobs = list(jobs)
        self.hb, self.upload_codes, self.meta_codes = hb, list(upload), list(meta)
        self.calls, self.uploads, self.fails, self.metas, self.beats = [], [], [], [], []
        self.assets, self.asset_gets = dict(assets or {}), []
        self.uploading = threading.Event()
        self.slow_put, self.partial = False, []
        self.claim_bodies, self.lease = [], None
        self.preview_metas, self.previews, self.preview_codes = [], [], {'meta': 200, 'png': 200}
        fq = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def reply(self, code, obj=None):
                b = json.dumps(obj).encode() if obj is not None else b''
                self.send_response(code)
                self.send_header('Content-Length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)

            def body(self):
                n = int(self.headers.get('Content-Length') or 0)
                return self.rfile.read(n)

            def do_POST(self):
                p = self.path.strip('/').split('/')
                fq.calls.append(('POST', self.path))
                if self.headers.get('Authorization') != 'Bearer ' + 'w' * 40:
                    return self.reply(401, {'error': 'auth'})
                if p == ['api', 'worker', 'claim']:
                    fq.claim_bodies.append(self.body())
                    if fq.jobs:
                        return self.reply(200, fq.jobs.pop(0))
                    return self.reply(204)
                if p == ['api', 'worker', 'heartbeat']:
                    d = json.loads(self.body())
                    fq.beats.append(d)
                    if fq.hb == 'none':
                        return self.reply(404, {'error': '없는 주소'})
                    if fq.hb == 'bad':
                        return self.reply(200, {'status': 'whatever'})
                    lost = d['jobs'] if ((fq.hb == 'lost' and len(fq.beats) > 1)
                                         or (fq.hb == 'lost_on_upload' and fq.uploading.is_set())) else []
                    return self.reply(200, dict({'ok': True, 'lost': lost}, **({'lease': fq.lease} if fq.lease else {})))
                if len(p) == 4 and p[3] == 'meta':
                    fq.metas.append(json.loads(self.body()))
                    code = fq.meta_codes.pop(0) if len(fq.meta_codes) > 1 else fq.meta_codes[0]
                    return self.reply(code, {'ok': code == 200})
                if len(p) == 4 and p[3] == 'preview_meta':          # 미리보기 정보(A40 계약)
                    fq.preview_metas.append((p[2], json.loads(self.body())))
                    code = fq.preview_codes['meta']
                    return self.reply(code, {'ok': code == 200})
                if len(p) == 4 and p[3] == 'fail':
                    fq.fails.append((p[2], json.loads(self.body())))
                    return self.reply(200, {'ok': True})
                self.reply(404)

            def do_GET(self):
                p = self.path.strip('/').split('/')
                fq.calls.append(('GET', self.path))
                if self.headers.get('Authorization') != 'Bearer ' + 'w' * 40:
                    return self.reply(401, {'error': 'auth'})
                if len(p) != 4 or p[:3] != ['api', 'worker', 'assets'] or p[3] not in fq.assets:
                    return self.reply(404, {'error': '없습니다'})
                fq.asset_gets.append(p[3])
                a = fq.assets[p[3]]
                if a.get('code', 200) != 200:
                    return self.reply(a['code'], {'error': 'x'})
                data = a['data']
                self.send_response(200)
                self.send_header('Content-Type', a.get('ctype', 'image/png'))
                sha = a.get('sha', hashlib.sha256(data).hexdigest())
                if sha is not None:
                    self.send_header('X-Content-SHA256', sha)
                self.send_header('Content-Length', str(a.get('clen') or len(data)))
                self.end_headers()
                if a.get('drop'):                      # 정수면 그 횟수만큼 중간에 끊는다
                    a['drop'] = int(a['drop']) - 1
                    self.wfile.write(data[:len(data) // 2]); self.wfile.flush()
                    self.close_connection = True
                    self.connection.shutdown(2)
                    return
                self.wfile.write(data)

            def do_PUT(self):
                p = self.path.strip('/').split('/')
                fq.calls.append(('PUT', self.path))
                if len(p) == 4 and p[3] == 'preview':               # 미리보기 PNG(A40 계약)
                    data = self.body()
                    fq.previews.append({'id': p[2], 'ctype': self.headers.get('Content-Type'), 'sha_hdr': self.headers.get('X-Content-SHA256'),
                                        'sha': hashlib.sha256(data).hexdigest(), 'head': data[:8], 'len': len(data)})
                    code = fq.preview_codes['png']
                    return self.reply(code, {'ok': code == 200})
                fq.uploading.set()
                if fq.slow_put:                         # 천천히 받기(보내는 도중 점유를 잃는 시험)
                    n, got = int(self.headers.get('Content-Length') or 0), 0
                    try:
                        while got < n:
                            b = self.rfile.read(min(65536, n - got))
                            if not b:
                                break
                            got += len(b)
                            time.sleep(0.01)
                    except OSError:
                        pass
                    fq.partial.append((got, n))
                    if got < n:
                        self.close_connection = True
                        return
                    return self.reply(200, {'status': 'ready'})
                code = fq.upload_codes.pop(0) if len(fq.upload_codes) > 1 else fq.upload_codes[0]
                if code == 'drop':
                    self.rfile.read(5)
                    self.close_connection = True
                    self.connection.shutdown(2)
                    return
                n = self.headers.get('Content-Length')
                data = self.body()
                fq.uploads.append({'id': p[2], 'len': n, 'sha_hdr': self.headers.get('X-Content-SHA256'),
                                   'sha': hashlib.sha256(data).hexdigest(), 'head': data[:5]})
                self.reply(code, {'status': 'ready'} if code == 200 else {'error': 'x'})

        self.srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.srv.daemon_threads = True
        self.url = 'http://127.0.0.1:%d' % self.srv.server_address[1]
        self.t = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self.t.start()

    def stop(self):
        self.srv.shutdown()
        self.srv.server_close()
