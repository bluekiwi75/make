#!/usr/bin/env python3
"""디스(DS) 알림 발송 틀 (PLAN A29, D21)

구조: 대기열 서버(ds_queue.py)가 사건(발급 완료, 실패·보류, 만료 24시간 전, 운영 경보)마다
      "보낼 편지함"(outbox 표)에 한 줄을 넣고(같은 사건은 event_key로 한 번만),
      이 프로그램이 따로 돌며 편지함을 읽어 어댑터로 보낸다. 실패하면 재시도 3회 뒤 dead.

어댑터 (DS_NOTIFY_ADAPTER)
  log      (기본) 실제로 보내지 않고 파일(DS_NOTIFY_LOG, 기본 <data>/notify_outbox.log)에 JSON 한 줄씩 적는다. 드라이런.
  smtp     메일 서버로 보냄. DS_SMTP_HOST, DS_SMTP_PORT(587), DS_SMTP_TLS(starttls|ssl|none — none은 127.0.0.1/localhost만),
           DS_SMTP_USER, DS_SMTP_PASSWORD(비밀값, 환경변수로만), DS_SMTP_FROM, DS_OPS_EMAIL(운영자 주소, 쉼표).
           회원 주소는 편지함에 없다. 보낼 때 DS_MEMBER_LOOKUP_URL(+ DS_MEMBER_LOOKUP_KEY)로 회원 번호 -> 주소를 묻고 버린다.
  webhook  위즈홈이 대신 보내는 경우. DS_NOTIFY_WEBHOOK_URL로 JSON POST, 본문 HMAC-SHA256 서명(X-DS-Signature, DS_NOTIFY_WEBHOOK_KEY).
           회원은 번호(sub)로만 넘긴다(주소는 위즈홈이 안다).

지키는 것
  - 편지함·로그·오류 기록에 회원 이메일을 남기지 않는다(sub만). 오류는 예외 종류와 응답 번호만 적는다.
  - 메일의 링크는 다운로드 "확인 화면"(/d/…, 로그인 필요)이며 파일 주소가 아니다. log 어댑터는 링크도 /d/…로 가린다.
  - 회원이 입력한 글자(편집 글자, 실패 사유 문장)를 본문에 넣지 않는다. 광고성 문구를 넣지 않는다(거래 안내만).

실행
  python3 -I tools/ds_notify.py --data ./queue_data            # 계속 돌기(DS_NOTIFY_INTERVAL초마다)
  python3 -I tools/ds_notify.py --data ./queue_data --once     # 한 번만
  python3 -I tools/ds_notify.py --data ./queue_data --status   # 편지함 상태 건수
표준 라이브러리만 씁니다.
"""
import argparse, base64, hashlib, hmac, json, os, re, smtplib, sqlite3, ssl, sys, time, urllib.error, urllib.parse, urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, 'ds_web')

MEMBER_KINDS = ('ready', 'expiring', 'failed', 'hold', 'reissue_failed')
OPS_KINDS = ('ops_failed', 'ops_worker_down', 'ops_backlog', 'ops_disk_low')
KINDS = MEMBER_KINDS + OPS_KINDS
# 사이트 안 알림(내 작업함)에 보일 짧은 제목. 회원 입력 글자는 넣지 않는다
SITE_TITLES = {'ready': '인쇄용 PDF가 준비되었습니다', 'expiring': '내려받기 기간이 하루 남았습니다',
               'failed': '인쇄용 PDF를 만들지 못했습니다', 'hold': '자동 검사에서 보류되었습니다',
               'reissue_failed': '재발급 파일을 만들지 못했습니다'}
LINK_RE = re.compile(r'/d/[A-Za-z0-9_.\-]+')
EMAIL_RE = re.compile(r'^[^@\s<>"\x00-\x1f]{1,64}@[A-Za-z0-9.-]{1,255}$')
SAFE_VAL_RE = re.compile(r'[\x00-\x1f\x7f]')

SCHEMA = [
    """CREATE TABLE IF NOT EXISTS outbox(
        id INTEGER PRIMARY KEY AUTOINCREMENT, event_key TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, audience TEXT NOT NULL,
        sub TEXT, job_id TEXT, payload TEXT, status TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
        next_try REAL, lease_until REAL, created REAL, sent_at REAL, last_error TEXT, seen INTEGER NOT NULL DEFAULT 0)""",
    'CREATE INDEX IF NOT EXISTS outbox_status ON outbox(status, next_try)',
    'CREATE INDEX IF NOT EXISTS outbox_sub ON outbox(sub, id)',
]


class TempSendError(Exception):
    """다시 해 볼 만한 실패(연결, 4xx 메일 응답, 5xx 웹훅)."""


class PermSendError(Exception):
    """다시 해도 안 되는 실패(주소 없음, 수신 거부). 바로 dead."""


# ---------------------------------------------------------------- 편지함 (ds_queue.py가 같은 DB 연결로 부른다)

def init_schema(con):
    for sql in SCHEMA:
        con.execute(sql)


def enqueue(con, event_key, kind, audience, sub=None, job_id=None, payload=None, now=None):
    """사건 하나를 편지함에 넣는다. 같은 event_key가 이미 있으면 넣지 않고 False (정확히 한 번).
    payload에는 우리가 만든 값만(발급번호, 만료 시각, 확인 화면 경로, 건수). 회원 입력 글자·이메일은 넣지 않는다."""
    if kind not in KINDS or audience not in ('member', 'ops'):
        raise ValueError('kind/audience')
    now = time.time() if now is None else now
    cur = con.execute('INSERT OR IGNORE INTO outbox(event_key,kind,audience,sub,job_id,payload,status,attempts,next_try,created) '
                      "VALUES(?,?,?,?,?,?,'pending',0,?,?)",
                      (event_key, kind, audience, sub, job_id, json.dumps(payload or {}, ensure_ascii=False), now, now))
    return cur.rowcount == 1


# ---------------------------------------------------------------- 본문 만들기

def load_mail_template(kind):
    """tools/ds_web/mail_<kind>.txt: 첫 줄 '제목: …', 빈 줄, 본문. {이름} 자리에 값."""
    with open(os.path.join(WEB_DIR, 'mail_%s.txt' % kind), encoding='utf8') as f:
        raw = f.read()
    head, _, body = raw.partition('\n\n')
    if not head.startswith('제목:'):
        raise ValueError('mail template %s: 첫 줄은 제목:' % kind)
    return head[len('제목:'):].strip(), body.strip() + '\n'


class _Vals(dict):
    def __missing__(self, k):
        return ''


def clean_val(v, limit=200):
    return SAFE_VAL_RE.sub(' ', str(v))[:limit]


def compose(row, base_url='', tz_hours=9.0):
    """편지함 한 줄 -> (제목, 본문). 값은 편지함 payload(서버가 만든 값)에서만 가져온다."""
    try:
        p = json.loads(row['payload'] or '{}')
        if not isinstance(p, dict):
            p = {}
    except ValueError:
        p = {}
    vals = _Vals()
    for k, v in p.items():
        if isinstance(v, (str, int, float)) and not isinstance(v, bool):
            vals[k] = clean_val(v)
    link = p.get('link') if isinstance(p.get('link'), str) and LINK_RE.fullmatch(p['link']) else ''
    vals['link'] = (base_url.rstrip('/') + link) if link else '(작업 상태 화면에서 확인)'
    for k in ('expires', 'since', 'last_seen'):
        if isinstance(p.get(k), (int, float)) and not isinstance(p.get(k), bool):
            vals[k] = time.strftime('%Y-%m-%d %H:%M', time.gmtime(p[k] + tz_hours * 3600)) + ' (UTC%+g)' % tz_hours
    subj, body = load_mail_template(row['kind'])
    return clean_val(subj.format_map(vals), 150), body.format_map(vals)


def mask_links(text):
    return LINK_RE.sub('/d/…', text)


# ---------------------------------------------------------------- 어댑터

class LogAdapter:
    """실제로 보내지 않는다(드라이런). 무엇을 보냈을지 JSON 한 줄씩 파일에 적는다. 링크는 가린다."""
    name = 'log'

    def __init__(self, path):
        self.path = path

    def send(self, msg):
        rec = {'ts': int(time.time()), 'id': msg['id'], 'kind': msg['kind'], 'audience': msg['audience'], 'sub': msg['sub'],
               'subject': msg['subject'], 'text': mask_links(msg['text']), 'sent': False, 'note': 'dry-run'}
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        with os.fdopen(fd, 'a', encoding='utf8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')


def _local_host(host):
    return host in ('127.0.0.1', 'localhost', '::1')


def _check_url(url, what):
    u = urllib.parse.urlsplit(url)
    if u.scheme == 'https' or (u.scheme == 'http' and _local_host(u.hostname or '')):
        return url
    raise SystemExit('%s 는 https:// 주소여야 합니다(시험용 http는 127.0.0.1만)' % what)


class UrlLookup:
    """회원 번호 -> 이메일. 위즈홈의 조회 주소에 GET ?sub=…, Bearer 키. 결과는 보내는 순간에만 쓰고 저장하지 않는다."""

    def __init__(self, url, key, timeout=10):
        self.url, self.key, self.timeout = _check_url(url, 'DS_MEMBER_LOOKUP_URL'), key, timeout

    def __call__(self, sub):
        sep = '&' if '?' in self.url else '?'
        req = urllib.request.Request(self.url + sep + urllib.parse.urlencode({'sub': sub}),
                                     headers={'Authorization': 'Bearer ' + self.key, 'Accept': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                d = json.loads(r.read(65536) or b'{}')
        except urllib.error.HTTPError as e:
            if e.code in (404, 410):
                raise PermSendError('no_address')
            raise TempSendError('lookup_http_%d' % e.code)
        except (OSError, ValueError) as e:
            raise TempSendError('lookup_%s' % type(e).__name__)
        em = d.get('email') if isinstance(d, dict) else None
        if not isinstance(em, str) or not EMAIL_RE.match(em):
            raise PermSendError('no_address')          # 수신 거부·주소 없음
        return em


class SmtpAdapter:
    name = 'smtp'

    def __init__(self, host, port=587, tls='starttls', user='', password='', sender='', ops_to=(), lookup=None, timeout=30):
        if tls not in ('starttls', 'ssl', 'none'):
            raise SystemExit('DS_SMTP_TLS 는 starttls, ssl, none 중 하나')
        if tls == 'none' and not _local_host(host):
            raise SystemExit('DS_SMTP_TLS=none 은 127.0.0.1/localhost(시험용 메일 서버)에만 쓸 수 있습니다')
        if not sender or not EMAIL_RE.match(sender):
            raise SystemExit('DS_SMTP_FROM(보내는 주소)을 설정하세요')
        self.host, self.port, self.tls, self.user, self.password = host, int(port), tls, user, password
        self.sender, self.ops_to, self.lookup, self.timeout = sender, [a for a in ops_to if EMAIL_RE.match(a)], lookup, timeout

    def recipients(self, msg):
        if msg['audience'] == 'ops':
            if not self.ops_to:
                raise PermSendError('no_ops_address')
            return list(self.ops_to)
        if not self.lookup:
            raise PermSendError('no_lookup')
        return [self.lookup(msg['sub'])]

    def send(self, msg):
        to = self.recipients(msg)
        m = EmailMessage()
        m['From'] = self.sender
        m['To'] = ', '.join(to)
        m['Subject'] = msg['subject']
        m['Date'] = formatdate(localtime=False)
        m['Message-ID'] = make_msgid(domain=self.sender.split('@', 1)[1])
        m['Auto-Submitted'] = 'auto-generated'        # 자동 발송 거래 안내(광고 아님)
        m.set_content(msg['text'])
        try:
            if self.tls == 'ssl':
                s = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=ssl.create_default_context())
            else:
                s = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
            try:
                if self.tls == 'starttls':
                    s.starttls(context=ssl.create_default_context())
                if self.user:
                    s.login(self.user, self.password)
                s.send_message(m, self.sender, to)
            finally:
                try: s.quit()
                except Exception: pass
        # 오류 문장에는 주소가 들어 있을 수 있으므로 종류와 응답 번호만 남긴다
        except smtplib.SMTPRecipientsRefused:
            raise PermSendError('SMTPRecipientsRefused')
        except smtplib.SMTPResponseException as e:
            err = '%s_%d' % (type(e).__name__, e.smtp_code)
            if 500 <= e.smtp_code < 600 and not isinstance(e, smtplib.SMTPAuthenticationError):
                raise PermSendError(err)
            raise TempSendError(err)
        except (smtplib.SMTPException, OSError) as e:
            raise TempSendError(type(e).__name__)


class WebhookAdapter:
    """위즈홈이 대신 보내는 경우: {"id","kind","audience","sub","subject","text"} POST, 본문 서명."""
    name = 'webhook'

    def __init__(self, url, key, timeout=15):
        if len(key or '') < 32:
            raise SystemExit('DS_NOTIFY_WEBHOOK_KEY(32자 이상)를 설정하세요')
        self.url, self.key, self.timeout = _check_url(url, 'DS_NOTIFY_WEBHOOK_URL'), key, timeout

    def send(self, msg):
        body = json.dumps({k: msg[k] for k in ('id', 'kind', 'audience', 'sub', 'subject', 'text')}, ensure_ascii=False).encode()
        ts = str(int(time.time()))
        sig = hmac.new(self.key.encode(), ts.encode() + b'.' + body, hashlib.sha256).hexdigest()
        req = urllib.request.Request(self.url, data=body, method='POST', headers={
            'Content-Type': 'application/json; charset=utf-8', 'X-DS-Timestamp': ts, 'X-DS-Signature': 'sha256=' + sig,
            'Idempotency-Key': 'ds-outbox-%d' % msg['id']})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                r.read(65536)
        except urllib.error.HTTPError as e:
            if e.code in (400, 404, 410, 422):
                raise PermSendError('webhook_http_%d' % e.code)
            raise TempSendError('webhook_http_%d' % e.code)
        except OSError as e:
            raise TempSendError(type(e).__name__)


def adapter_from_env(data, env=None):
    env = os.environ if env is None else env
    kind = env.get('DS_NOTIFY_ADAPTER', 'log') or 'log'
    if kind == 'log':
        return LogAdapter(env.get('DS_NOTIFY_LOG') or os.path.join(data, 'notify_outbox.log'))
    if kind == 'smtp':
        lookup = None
        if env.get('DS_MEMBER_LOOKUP_URL'):
            if len(env.get('DS_MEMBER_LOOKUP_KEY', '')) < 32:
                raise SystemExit('DS_MEMBER_LOOKUP_KEY(32자 이상)를 설정하세요')
            lookup = UrlLookup(env['DS_MEMBER_LOOKUP_URL'], env['DS_MEMBER_LOOKUP_KEY'])
        if not env.get('DS_SMTP_HOST'):
            raise SystemExit('DS_SMTP_HOST를 설정하세요')
        return SmtpAdapter(env['DS_SMTP_HOST'], int(env.get('DS_SMTP_PORT') or 587), env.get('DS_SMTP_TLS') or 'starttls',
                           env.get('DS_SMTP_USER', ''), env.get('DS_SMTP_PASSWORD', ''), env.get('DS_SMTP_FROM', ''),
                           [a.strip() for a in env.get('DS_OPS_EMAIL', '').split(',') if a.strip()], lookup)
    if kind == 'webhook':
        if not env.get('DS_NOTIFY_WEBHOOK_URL'):
            raise SystemExit('DS_NOTIFY_WEBHOOK_URL을 설정하세요')
        return WebhookAdapter(env['DS_NOTIFY_WEBHOOK_URL'], env.get('DS_NOTIFY_WEBHOOK_KEY', ''))
    raise SystemExit('DS_NOTIFY_ADAPTER 는 log, smtp, webhook 중 하나')


# ---------------------------------------------------------------- 발송기

def parse_delays(s):
    try:
        d = [float(x) for x in str(s).split(',') if x.strip()]
    except ValueError:
        raise SystemExit('DS_NOTIFY_RETRY_DELAYS 형식: 초,초,초')
    if any(x < 0 for x in d):
        raise SystemExit('DS_NOTIFY_RETRY_DELAYS 는 0 이상')
    return d


def connect(db_path):
    con = sqlite3.connect(db_path, timeout=30, isolation_level=None)
    con.row_factory = sqlite3.Row
    return con


def claim_batch(con, now, limit=20, lease=300):
    """보낼 줄을 'sending'으로 바꾸며 가져온다(발송기가 둘이어도 같은 줄을 두 번 보내지 않게). 죽은 발송기가 쥔 줄은 lease 뒤 다시."""
    con.execute('BEGIN IMMEDIATE')
    try:
        rows = con.execute("SELECT * FROM outbox WHERE (status='pending' AND next_try<=?) OR (status='sending' AND lease_until<?) "
                           'ORDER BY id LIMIT ?', (now, now, limit)).fetchall()
        for r in rows:
            con.execute("UPDATE outbox SET status='sending', lease_until=?, attempts=attempts+1 WHERE id=?", (now + lease, r['id']))
        con.execute('COMMIT')
    except Exception:
        con.execute('ROLLBACK')
        raise
    return [dict(r, attempts=r['attempts'] + 1) for r in rows]


def run_once(db_path, adapter, now=None, delays=(60, 300, 900), base_url='', tz_hours=9.0, log=None):
    """편지함을 한 번 훑어 보낸다. 반환 {'sent','retry','dead'}. 최대 시도 = 1 + 재시도 수(기본 3)."""
    now = time.time() if now is None else now
    log = log or (lambda *a: None)
    max_attempts = 1 + len(delays)
    stats = {'sent': 0, 'retry': 0, 'dead': 0}
    con = connect(db_path)
    try:
        for row in claim_batch(con, now):
            try:
                subj, text = compose(row, base_url, tz_hours)
                adapter.send({'id': row['id'], 'kind': row['kind'], 'audience': row['audience'], 'sub': row['sub'],
                              'subject': subj, 'text': text})
            except PermSendError as e:
                con.execute("UPDATE outbox SET status='dead', last_error=?, lease_until=NULL WHERE id=?", (str(e)[:80], row['id']))
                stats['dead'] += 1
                log('알림 %d %s: 보낼 수 없음(%s)' % (row['id'], row['kind'], str(e)[:80]))
                continue
            except Exception as e:      # TempSendError 및 예상 못 한 오류(본문 틀 오류 등)
                err = str(e)[:80] if isinstance(e, TempSendError) else type(e).__name__
                if row['attempts'] >= max_attempts:
                    con.execute("UPDATE outbox SET status='dead', last_error=?, lease_until=NULL WHERE id=?", (err, row['id']))
                    stats['dead'] += 1
                    log('알림 %d %s: %d회 실패 -> dead (%s)' % (row['id'], row['kind'], row['attempts'], err))
                else:
                    con.execute("UPDATE outbox SET status='pending', next_try=?, last_error=?, lease_until=NULL WHERE id=?",
                                (now + delays[row['attempts'] - 1], err, row['id']))
                    stats['retry'] += 1
                    log('알림 %d %s: 실패 %d회, 다시 시도 예정 (%s)' % (row['id'], row['kind'], row['attempts'], err))
                continue
            con.execute("UPDATE outbox SET status='sent', sent_at=?, last_error=NULL, lease_until=NULL WHERE id=?", (now, row['id']))
            stats['sent'] += 1
            log('알림 %d %s 보냄(%s)' % (row['id'], row['kind'], adapter.name))
    finally:
        con.close()
    return stats


def status_counts(db_path):
    con = connect(db_path)
    try:
        return {r[0]: r[1] for r in con.execute('SELECT status, COUNT(*) FROM outbox GROUP BY status')}
    finally:
        con.close()


def main(argv=None):
    ap = argparse.ArgumentParser(description='디스 알림 발송기 (보낼 편지함 -> 어댑터)')
    ap.add_argument('--data', default='./queue_data', help='대기열 서버의 --data 폴더')
    ap.add_argument('--once', action='store_true')
    ap.add_argument('--status', action='store_true', help='편지함 상태별 건수만 출력')
    a = ap.parse_args(argv)
    db = os.path.join(a.data, 'queue.sqlite')
    if not os.path.exists(db):
        sys.exit('대기열 DB가 없습니다: 대기열 서버를 먼저 한 번 실행하세요')
    if a.status:
        print(json.dumps(status_counts(db), ensure_ascii=False))
        return 0
    adapter = adapter_from_env(a.data)
    delays = parse_delays(os.environ.get('DS_NOTIFY_RETRY_DELAYS', '60,300,900'))
    base = os.environ.get('DS_PUBLIC_URL', '')
    if base and not base.startswith('https://'):
        sys.exit('DS_PUBLIC_URL 은 https:// 로 시작해야 합니다')
    tz = float(os.environ.get('DS_TZ_HOURS', '9'))
    interval = float(os.environ.get('DS_NOTIFY_INTERVAL', '30'))
    say = lambda m: sys.stderr.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), m))
    if adapter.name == 'log':
        say('알림 어댑터: log (드라이런 — 실제로 보내지 않음) -> %s' % adapter.path)
    while True:
        try:
            run_once(db, adapter, delays=delays, base_url=base, tz_hours=tz, log=say)
        except sqlite3.Error as e:
            say('편지함 읽기 오류 %s' % type(e).__name__)
        if a.once:
            return 0
        time.sleep(interval)


if __name__ == '__main__':
    sys.exit(main())
