#!/usr/bin/env python3
"""디스(DS) 작업 대기열 + 만료 다운로드 서버 (웹서버 쪽 시제품, 파이썬 표준 라이브러리만 사용)

역할: 회원의 인쇄 작업 접수 -> 로컬 작업기가 가져감(pull) -> 결과 PDF 임시 보관 -> 만료 링크로 다운로드 -> 기간/횟수 지나면 삭제.
실제 서비스에서는 위즈홈 로그인(JWT)과 연동해야 하며, 여기서는 X-User 헤더로 대신합니다 (시제품).

실행:  DS_WORKER_TOKEN=비밀값 DS_SECRET=서명키 python3 -I tools/ds_queue.py --port 8800 --data ./queue_data
환경변수: DS_TTL_SEC(다운로드 기간, 기본 7일), DS_MAX_DL(다운로드 횟수, 기본 5), DS_LEASE_SEC(작업 점유 제한, 기본 600)

API
  POST /api/jobs                  회원: {"product_id","edits","print"} -> {"id","status"}      (헤더 X-User)
  GET  /api/jobs/<id>             회원: 상태, 만료일, 다운로드 링크(준비되면)               (헤더 X-User)
  POST /api/worker/claim          작업기: 대기 작업 1건 점유 (Authorization: Bearer 토큰)
  PUT  /api/worker/<id>/result    작업기: 결과 PDF 업로드 (헤더 X-Meta: base64 JSON)
  POST /api/worker/<id>/fail      작업기: 실패 보고 {"error"}
  GET  /d/<토큰>                  회원: PDF 다운로드 (헤더 X-User, 기간·횟수 확인)
상태: queued -> rendering -> ready -> (downloaded) -> expired / failed / hold
"""
import argparse, base64, hashlib, hmac, json, os, secrets, sqlite3, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CFG = {}
LOCK = threading.Lock()
MAX_TEXT = 200
MAX_EDITS = 50


def db():
    con = sqlite3.connect(os.path.join(CFG['data'], 'queue.sqlite'), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("""CREATE TABLE IF NOT EXISTS jobs(
        id TEXT PRIMARY KEY, user TEXT, product_id TEXT, spec TEXT, status TEXT, created REAL, claimed REAL,
        finished REAL, expires REAL, downloads INTEGER DEFAULT 0, max_dl INTEGER, file TEXT, sha256 TEXT, meta TEXT, error TEXT)""")
    return con


def sign(msg):
    return hmac.new(CFG['secret'].encode(), msg.encode(), hashlib.sha256).hexdigest()[:32]


def make_token(job_id, exp):
    body = '%s.%d' % (job_id, int(exp))
    return base64.urlsafe_b64encode(body.encode()).decode().rstrip('=') + '.' + sign(body)


def parse_token(tok):
    try:
        b, sig = tok.rsplit('.', 1)
        body = base64.urlsafe_b64decode(b + '=' * (-len(b) % 4)).decode()
        if not hmac.compare_digest(sig, sign(body)): return None
        jid, exp = body.rsplit('.', 1)
        return jid, int(exp)
    except Exception:
        return None


def expire_sweep(con):
    """만료된 작업의 파일을 삭제하고 상태를 만료로 바꾼다 (모든 요청 앞에서 실행)."""
    now = time.time()
    rows = con.execute("SELECT id,file FROM jobs WHERE status IN ('ready','downloaded') AND expires<?", (now,)).fetchall()
    for r in rows:
        if r['file'] and os.path.exists(r['file']): os.remove(r['file'])
        con.execute("UPDATE jobs SET status='expired', file=NULL WHERE id=?", (r['id'],))
    # 점유 시간이 지난 작업은 다시 대기로
    con.execute("UPDATE jobs SET status='queued', claimed=NULL WHERE status='rendering' AND claimed<?", (now - CFG['lease'],))
    con.commit()


def valid_spec(d):
    if not isinstance(d, dict) or not d.get('product_id') or not isinstance(d['product_id'], str) or len(d['product_id']) > 40:
        return '상품 번호가 없습니다'
    ed = d.get('edits', {})
    if not isinstance(ed, dict): return '편집 내용 형식 오류'
    texts = ed.get('texts', [])
    if not isinstance(texts, list) or len(texts) > MAX_EDITS: return '글자 편집이 너무 많습니다'
    for t in texts:
        if not isinstance(t, dict) or not isinstance(t.get('name'), str) or not isinstance(t.get('text'), str) or len(t['text']) > MAX_TEXT:
            return '글자 편집 형식 오류 (글자는 %d자 이하)' % MAX_TEXT
    if ed.get('images'): return '그림 업로드는 아직 지원하지 않습니다'
    pr = d.get('print', {})
    if not isinstance(pr, dict) or any(k not in ('bleed_mm',) for k in pr): return '인쇄 옵션 형식 오류'
    if 'bleed_mm' in pr and not (isinstance(pr['bleed_mm'], (int, float)) and 0 <= pr['bleed_mm'] <= 10): return '도련은 0~10mm'
    return None


class H(BaseHTTPRequestHandler):
    server_version = 'DSQueue/0.1'

    def log_message(self, fmt, *a):
        sys.stderr.write('%s %s\n' % (self.log_date_time_string(), fmt % a))

    def send(self, code, obj=None, raw=None, ctype='application/json', headers=None):
        body = b'' if code == 204 else (raw if raw is not None else json.dumps(obj if obj is not None else {}, ensure_ascii=False).encode())
        self.send_response(code)
        self.send_header('Content-Type', ctype + ('; charset=utf-8' if ctype == 'application/json' else ''))
        self.send_header('Content-Length', str(len(body)))
        for k, v in (headers or {}).items(): self.send_header(k, v)
        self.end_headers()
        if self.command != 'HEAD': self.wfile.write(body)

    def user(self):
        return (self.headers.get('X-User') or '').strip()

    def worker_ok(self):
        h = self.headers.get('Authorization', '')
        return h.startswith('Bearer ') and hmac.compare_digest(h[7:], CFG['worker_token'])

    def body(self, limit=1_000_000):
        n = int(self.headers.get('Content-Length') or 0)
        if n > limit: raise ValueError('too large')
        return self.rfile.read(n)

    def do_GET(self): self.route('GET')
    def do_POST(self): self.route('POST')
    def do_PUT(self): self.route('PUT')

    def route(self, m):
        try:
            with LOCK:
                con = db(); expire_sweep(con)
                self.dispatch(m, con)
                con.close()
        except ValueError as e:
            self.send(413, {'error': str(e)})
        except Exception as e:
            self.log_message('ERROR %s', repr(e))
            self.send(500, {'error': '서버 오류'})

    def dispatch(self, m, con):
        p = self.path.split('?')[0].strip('/').split('/')
        # ---- 회원
        if m == 'POST' and p == ['api', 'jobs']:
            u = self.user()
            if not u: return self.send(401, {'error': '로그인이 필요합니다'})
            try: d = json.loads(self.body() or b'{}')
            except Exception: return self.send(400, {'error': 'JSON 형식 오류'})
            err = valid_spec(d)
            if err: return self.send(400, {'error': err})
            n = con.execute("SELECT COUNT(*) FROM jobs WHERE user=? AND status IN ('queued','rendering')", (u,)).fetchone()[0]
            if n >= CFG['max_active']: return self.send(429, {'error': '처리 중인 작업이 너무 많습니다 (%d건)' % CFG['max_active']})
            jid = 'J%s-%s' % (time.strftime('%Y%m%d'), secrets.token_hex(4).upper())
            con.execute("INSERT INTO jobs(id,user,product_id,spec,status,created,max_dl) VALUES(?,?,?,?,?,?,?)",
                        (jid, u, d['product_id'], json.dumps({'edits': d.get('edits', {}), 'print': d.get('print', {})}, ensure_ascii=False), 'queued', time.time(), CFG['max_dl']))
            con.commit()
            return self.send(201, {'id': jid, 'status': 'queued'})
        if m == 'GET' and len(p) == 3 and p[:2] == ['api', 'jobs']:
            r = con.execute('SELECT * FROM jobs WHERE id=?', (p[2],)).fetchone()
            if not r or r['user'] != self.user(): return self.send(404, {'error': '작업을 찾을 수 없습니다'})
            out = {'id': r['id'], 'status': r['status'], 'downloads': r['downloads'], 'max_downloads': r['max_dl'], 'error': r['error']}
            if r['status'] in ('ready', 'downloaded'):
                out['expires'] = time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(r['expires']))
                out['download_url'] = '/d/' + make_token(r['id'], r['expires'])
            ahead = con.execute("SELECT COUNT(*) FROM jobs WHERE status='queued' AND created<?", (r['created'],)).fetchone()[0]
            if r['status'] == 'queued': out['ahead'] = ahead
            return self.send(200, out)
        # ---- 다운로드
        if m == 'GET' and len(p) == 2 and p[0] == 'd':
            t = parse_token(p[1])
            if not t: return self.send(403, {'error': '유효하지 않은 링크입니다'})
            r = con.execute('SELECT * FROM jobs WHERE id=?', (t[0],)).fetchone()
            if not r or r['user'] != self.user(): return self.send(403, {'error': '본인의 파일만 내려받을 수 있습니다'})
            if r['status'] == 'expired' or time.time() > t[1]:
                return self.send(410, {'error': '다운로드 기간이 지났습니다. 재발급을 요청하세요'})
            if r['status'] not in ('ready', 'downloaded') or not r['file'] or not os.path.exists(r['file']):
                return self.send(404, {'error': '파일이 없습니다'})
            if r['downloads'] >= r['max_dl']: return self.send(429, {'error': '다운로드 횟수(%d회)를 모두 사용했습니다' % r['max_dl']})
            data = open(r['file'], 'rb').read()
            con.execute("UPDATE jobs SET downloads=downloads+1, status='downloaded' WHERE id=?", (r['id'],)); con.commit()
            return self.send(200, raw=data, ctype='application/pdf', headers={'Content-Disposition': 'attachment; filename="%s.pdf"' % r['id'], 'X-Content-SHA256': r['sha256'] or ''})
        # ---- 작업기
        if p[:2] == ['api', 'worker']:
            if not self.worker_ok(): return self.send(401, {'error': '작업기 인증 실패'})
            if m == 'POST' and p == ['api', 'worker', 'claim']:
                r = con.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
                if not r: return self.send(204)
                con.execute("UPDATE jobs SET status='rendering', claimed=? WHERE id=?", (time.time(), r['id'])); con.commit()
                return self.send(200, {'id': r['id'], 'product_id': r['product_id'], **json.loads(r['spec'])})
            if len(p) == 4 and p[3] == 'result' and m == 'PUT':
                r = con.execute('SELECT * FROM jobs WHERE id=?', (p[2],)).fetchone()
                if not r or r['status'] != 'rendering': return self.send(409, {'error': '처리 중인 작업이 아닙니다'})
                meta = json.loads(base64.b64decode(self.headers.get('X-Meta', '')) or b'{}')
                data = self.body(limit=CFG['max_pdf'])
                if not data.startswith(b'%PDF'): return self.send(400, {'error': 'PDF가 아닙니다'})
                sha = hashlib.sha256(data).hexdigest()
                if meta.get('sha256') and meta['sha256'] != sha: return self.send(400, {'error': '파일 해시 불일치'})
                os.makedirs(os.path.join(CFG['data'], 'files'), exist_ok=True)
                fp = os.path.join(CFG['data'], 'files', r['id'] + '.pdf')
                open(fp, 'wb').write(data)
                con.execute("UPDATE jobs SET status='ready', finished=?, expires=?, file=?, sha256=?, meta=? WHERE id=?",
                            (time.time(), time.time() + CFG['ttl'], fp, sha, json.dumps(meta, ensure_ascii=False), r['id'])); con.commit()
                return self.send(200, {'status': 'ready'})
            if len(p) == 4 and p[3] == 'fail' and m == 'POST':
                d = json.loads(self.body() or b'{}')
                con.execute("UPDATE jobs SET status=?, error=?, finished=? WHERE id=? AND status='rendering'",
                            ('hold' if d.get('hold') else 'failed', str(d.get('error', ''))[:300], time.time(), p[2])); con.commit()
                return self.send(200, {'ok': True})
        self.send(404, {'error': '없는 주소'})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8800); ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--data', default='./queue_data')
    a = ap.parse_args()
    tok, sec = os.environ.get('DS_WORKER_TOKEN'), os.environ.get('DS_SECRET')
    if not tok or not sec or len(tok) < 16 or len(sec) < 16:
        sys.exit('DS_WORKER_TOKEN, DS_SECRET 환경변수(각 16자 이상)를 설정하세요')
    CFG.update(data=a.data, worker_token=tok, secret=sec, ttl=float(os.environ.get('DS_TTL_SEC', 7 * 86400)),
               max_dl=int(os.environ.get('DS_MAX_DL', 5)), lease=float(os.environ.get('DS_LEASE_SEC', 600)),
               max_active=int(os.environ.get('DS_MAX_ACTIVE', 5)), max_pdf=int(os.environ.get('DS_MAX_PDF', 500_000_000)))
    os.makedirs(a.data, exist_ok=True)
    print('디스 대기열 서버 %s:%d (기간 %ds, 횟수 %d)' % (a.host, a.port, CFG['ttl'], CFG['max_dl']))
    ThreadingHTTPServer((a.host, a.port), H).serve_forever()


if __name__ == '__main__':
    main()
