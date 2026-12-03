#!/usr/bin/env python3
"""디스(DS) 로컬 작업기: 웹 대기열에서 작업을 가져와(pull) render_job.py로 인쇄 PDF를 만들고 결과를 올린다.

로컬 PC/서버에서 실행합니다. 밖으로만 통신하므로 공유기 포트를 열 필요가 없습니다.

  DS_WORKER_TOKEN=토큰 python3 -I tools/ds_worker.py --server https://웹서버 --catalog catalog.json --out endprintfile

catalog.json: 상품 번호 -> 원본 파일 (웹에서 온 요청은 파일 경로를 직접 지정할 수 없고, 반드시 이 목록으로만 원본을 찾는다)
  {"P1": {"type": "ai", "path": "/원본/677252W.ai"}, "P2": {"type": "psd", "path": "/원본/30004063_2.psd"}}
"""
import argparse, base64, hashlib, json, os, subprocess, sys, tempfile, time, urllib.error, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


def call(url, method='GET', data=None, headers=None, timeout=300):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def process(job, a, catalog, auth):
    jid = job['id']
    src = catalog.get(job['product_id'])
    if not src:
        return report_fail(a, auth, jid, '카탈로그에 없는 상품: %s' % job['product_id'])
    spec = {'job_id': jid, 'source': src, 'edits': job.get('edits', {}), 'print': job.get('print', {})}
    work = tempfile.mkdtemp(prefix='dsw_')
    jp = os.path.join(work, 'job.json')
    json.dump(spec, open(jp, 'w', encoding='utf8'), ensure_ascii=False)
    r = subprocess.run([sys.executable, '-I', os.path.join(HERE, 'render_job.py'), jp, '--out', a.out],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=a.timeout)
    out = r.stdout.decode('utf8', 'replace')
    folder = None
    for line in out.splitlines():
        if line.startswith('작업 ') and '->' in line: folder = line.split('->', 1)[1].strip()
    if not folder or not os.path.isdir(folder):
        return report_fail(a, auth, jid, '작업 폴더를 찾지 못했습니다: ' + out[-200:])
    meta = json.load(open(os.path.join(folder, 'meta.json'), encoding='utf8'))
    pdf = os.path.join(folder, 'print.pdf')
    if meta['status'] != 'ready' or not os.path.exists(pdf):
        return report_fail(a, auth, jid, meta.get('error') or '검사 불합격: ' + '; '.join('%s %s' % (x['item'], x['detail']) for x in meta['preflight'] if x['result'] == 'fail'), hold=meta['status'] == 'hold')
    data = open(pdf, 'rb').read()
    m = base64.b64encode(json.dumps({'sha256': hashlib.sha256(data).hexdigest(), 'trim_mm': meta['trim_mm'], 'warnings': meta['warnings'],
                                     'preflight': meta['preflight']}, ensure_ascii=False).encode()).decode()
    st, body = call('%s/api/worker/%s/result' % (a.server, jid), 'PUT', data, dict(auth, **{'X-Meta': m, 'Content-Type': 'application/pdf'}))
    print('  업로드 %s: %s' % (jid, st), body[:100])
    return st == 200


def report_fail(a, auth, jid, msg, hold=False):
    print('  실패 %s: %s' % (jid, msg[:150]))
    call('%s/api/worker/%s/fail' % (a.server, jid), 'POST', json.dumps({'error': msg, 'hold': hold}).encode(), dict(auth, **{'Content-Type': 'application/json'}))
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--server', required=True); ap.add_argument('--catalog', required=True); ap.add_argument('--out', default='endprintfile')
    ap.add_argument('--interval', type=float, default=5); ap.add_argument('--timeout', type=int, default=900)
    ap.add_argument('--once', action='store_true', help='대기 작업이 없을 때까지 처리하고 종료')
    a = ap.parse_args()
    tok = os.environ.get('DS_WORKER_TOKEN')
    if not tok: sys.exit('DS_WORKER_TOKEN 환경변수를 설정하세요')
    auth = {'Authorization': 'Bearer ' + tok}
    catalog = json.load(open(a.catalog, encoding='utf8'))
    print('작업기 시작: %s' % a.server)
    while True:
        try:
            st, body = call(a.server + '/api/worker/claim', 'POST', b'', auth, 30)
            if st == 200:
                job = json.loads(body); print('작업 받음:', job['id'], job['product_id'])
                process(job, a, catalog, auth)
                continue
            if st not in (204,): print('claim 응답', st, body[:100])
        except Exception as e:
            print('연결 오류:', e)
        if a.once and st == 204: break
        time.sleep(a.interval)


if __name__ == '__main__':
    main()
