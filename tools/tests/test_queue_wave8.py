"""wave8 대기열: A42 발급 등급이 아닌 회원의 하루 미리보기 한도(D32), A44 승인 전 상품의 공개 미리보기·자산(D35),
A45 "준비 중" 조회 수(회원 번호 없이, D35), A47 발급 기록에 미리보기 해시·경고 요약·렌더 판(D37),
A49 DS_TERMS_VERSION과 운영 모드의 draft 판 시작 거부, /api/config·/api/me의 terms(D40).
비밀값은 시험마다 무작위(test_queue_lib.rand_keys).
"""
import hashlib, importlib.util, json, re, secrets, sqlite3, subprocess, sys, time, urllib.parse
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)
_pspec = importlib.util.spec_from_file_location('ds_test_queue_previews_helpers8', Path(__file__).with_name('test_queue_previews.py'))
P = importlib.util.module_from_spec(_pspec); _pspec.loader.exec_module(P)

PID, PEND = P.PID, P.PEND


def start(tmp_path, **env):
    return P.start(tmp_path, **env)


def with_pending_preview(tmp_path):
    """승인 전 상품의 미리보기 그림 파일도 웹서버 폴더에 있는 경우(배포 실수)를 만든다"""
    (tmp_path / 'tpl' / 'preview').mkdir(parents=True, exist_ok=True)
    (tmp_path / 'tpl' / 'preview' / 'L2.png').write_bytes(P.make_png())
    (tmp_path / 'tpl' / 'preview' / 'L1.png').write_bytes(P.make_png())


def db(srv):
    return P.db(srv)


def admin_login(srv, akey):
    r = srv.req('POST', '/admin/login', urllib.parse.urlencode({'key': akey}).encode(), {'Content-Type': 'application/x-www-form-urlencoded'})
    assert r.status == 303
    return 'ds_admin=' + [c.split(';', 1)[0].split('=', 1)[1] for c in r.all('Set-Cookie') if c.startswith('ds_admin=')][0]


# ------------------------------------------------------------------ A42 (D32)

def test_free_tier_preview_day_limit(tmp_path):
    s = start(tmp_path, DS_PREVIEW_TIERS='all', DS_PREVIEW_DAY_MAX=50, DS_PREVIEW_DAY_MAX_FREE=2)
    try:
        st, pr = s.login('f-std', 'standard'), s.login('f-pre', 'premium')
        cfg = s.req('GET', '/api/config').json()['preview']
        assert cfg['day_max'] == 50 and cfg['day_max_free'] == 2
        d = st.jreq('GET', '/api/me').json()['preview']
        assert d['allowed'] is True and d['day_limit'] == 2 and d['day_left'] == 2
        assert pr.jreq('GET', '/api/me').json()['preview']['day_limit'] == 50
        for i in range(2):
            r = P.preview(st, P.spec('스탠 %d' % i))
            assert r.status == 202 and r.json()['day_left'] == 1 - i, r.body
        r = P.preview(st, P.spec('스탠 2'))
        assert r.status == 429 and r.json()['code'] == 'preview_day_limit' and r.json()['limit'] == 2 and int(r.header('Retry-After')) > 0
        assert st.jreq('GET', '/api/me').json()['preview']['day_left'] == 0
        assert P.preview(st, P.spec('스탠 1')).json().get('reused') is True       # 같은 명세 재사용은 세지 않음
        for i in range(3):
            assert P.preview(pr, P.spec('프리 %d' % i)).status == 202            # 발급 등급은 DS_PREVIEW_DAY_MAX
        assert P.preview(st, P.spec('스탠 3'), ).status == 429
    finally:
        s.stop()


def test_free_tier_limit_zero_means_same_as_day_max(tmp_path):
    s = start(tmp_path, DS_PREVIEW_TIERS='all', DS_PREVIEW_DAY_MAX=3, DS_PREVIEW_DAY_MAX_FREE=0)
    try:
        st = s.login('f-std2', 'standard')
        assert st.jreq('GET', '/api/me').json()['preview']['day_limit'] == 3
        assert [P.preview(st, P.spec('z %d' % i)).status for i in range(4)] == [202, 202, 202, 429]
    finally:
        s.stop()


def test_free_tier_limit_not_used_when_tier_cannot_preview(tmp_path):
    s = start(tmp_path, DS_PREVIEW_DAY_MAX_FREE=1)              # DS_PREVIEW_TIERS 빈 값 = 발급 등급만
    try:
        st = s.login('f-std3', 'standard')
        d = st.jreq('GET', '/api/me').json()['preview']
        assert d['allowed'] is False
        assert P.preview(st, P.spec('x')).json()['code'] == 'tier_forbidden'
        pr = s.login('f-pre3', 'gold')
        assert [P.preview(pr, P.spec('g %d' % i)).status for i in range(2)] == [202, 202]
    finally:
        s.stop()


# ------------------------------------------------------------------ A44, A45 (D35)

def test_pending_public_preview_and_assets_closed(tmp_path):
    with_pending_preview(tmp_path)
    s = start(tmp_path)
    try:
        assert s.req('GET', '/api/templates/%s/preview' % PID).status == 200         # 승인된 상품은 공개 미리보기
        r = s.req('GET', '/api/templates/%s/preview' % PEND)
        assert r.status == 404 and r.json()['code'] == 'not_found'                 # 승인 전: 파일이 있어도 없는 것과 같은 응답
        assert r.body == s.req('GET', '/api/templates/NOPE.9/preview').body
        m = s.login('pd-1')
        # 승인되어 있던 날 연 기록이 있어도 승인 전이 된 상품의 그림은 주지 않음
        con = db(s)
        con.execute('INSERT INTO template_views(sub,day,pid) VALUES(?,?,?)', ('pd-1', time.time() - 3600, PEND)); con.commit(); con.close()
        assert m.jreq('GET', '/api/templates/%s/assets/0.png' % PEND).status == 404
        assert m.jreq('GET', '/api/templates/%s/assets/L2/0.png' % PEND).status == 404
        # 경로 조작
        for path in ('/api/templates/..%2FPEND.1/preview', '/api/templates/PEND.1%00/preview', '/api/templates/PEND.1/preview/x',
                     '/api/templates/%2e%2e/preview', '/api/templates/PEND.1/../AIP.001/preview'):
            assert s.req('GET', path).status == 404, path
    finally:
        s.stop()


def test_pending_view_counts_without_member_ids(tmp_path):
    akey = secrets.token_urlsafe(32)
    s = start(tmp_path, DS_ADMIN_KEY=akey)
    try:
        a, b = s.login('pv-a1'), s.login('pv-b2')
        for m in (a, a, b):
            assert m.jreq('GET', '/api/templates/' + PEND).json()['status'] == 'pending'
        assert a.jreq('GET', '/api/templates/' + PID).status == 200                  # 승인된 상품은 세지 않음
        assert s.req('GET', '/api/templates/' + PEND).status == 401                  # 비로그인은 세지 않음(401)
        assert s.req('GET', '/api/templates/' + PEND, headers={'Cookie': 'ds_session=x.y'}).status == 401
        con = db(s)
        cols = [r[1] for r in con.execute('PRAGMA table_info(pending_views)')]
        rows = [dict(r) for r in con.execute('SELECT * FROM pending_views')]
        con.close()
        assert 'sub' not in cols and 'user' not in cols
        assert len(rows) == 1 and rows[0]['pid'] == PEND and rows[0]['views'] == 3 and rows[0]['members'] == 2
        assert 'pv-a1' not in json.dumps(rows) and 'pv-b2' not in json.dumps(rows)
        adm = admin_login(s, akey)
        page = s.req('GET', '/admin', headers={'Cookie': adm}).body.decode()
        assert '준비 중' in page and PEND in page
        m = re.search(r'<td class="mono">PEND\.1</td><td>(\d+)</td><td>(\d+)</td>', page)
        assert m and m.groups() == ('3', '2'), page[page.find('준비 중'):][:600]
    finally:
        s.stop()


# ------------------------------------------------------------------ A47 (D37)

def test_issue_copies_preview_record(tmp_path):
    akey = secrets.token_urlsafe(32)
    s = start(tmp_path, DS_ADMIN_KEY=akey)
    try:
        m = s.login('pr-1')
        secret_text = '홍길동 010-12'
        d = P.spec(secret_text)
        vid = P.preview(m, d).json()['id']
        other = dict(P.OVERFLOW, reason='overlap', other='텍스트 2', detail='%s 겹침' % secret_text)
        job, png = P.finish(s, overlaps=[P.OVERFLOW, other], blocking=['잉크 총량(TAC): 320%%', '%s: 이상' % secret_text])
        r = m.jreq('POST', '/api/jobs', dict(d, preview_id=vid, ack_preview=True, ack_overlaps=True))
        assert r.status == 201, r.body
        jid = r.json()['id']
        con = db(s)
        row = con.execute('SELECT preview_record, spec FROM jobs WHERE id=?', (jid,)).fetchone()
        con.close()
        rec = json.loads(row['preview_record'])
        assert rec['png_sha256'] == hashlib.sha256(png).hexdigest()
        assert rec['render_version'] == '2026.12.4' and rec['retention'] == 'record'
        assert rec['issues'] == [{'kind': 'overflow', 'field': '텍스트 1'}, {'kind': 'overlap', 'field': '텍스트 1', 'other': '텍스트 2'}]
        assert rec['blocking'] == ['잉크 총량(TAC)', 'other'] and rec['warnings'] == 1
        assert '홍길동' not in row['preview_record'] and '010-' not in row['preview_record'] and '안내' not in row['preview_record']
        assert '/srv' not in row['preview_record']
        # 미리보기 행이 지워져도(24시간 뒤) 남고, 편집 내용 축약(90일)에도 남는다
        con = db(s)
        con.execute('DELETE FROM previews'); con.commit(); con.close()
        L.DQ.CFG.clear()
        L.DQ.CFG.update(data=str(s.data), spec_keep_days=0, record_keep_days=1826, failed_keep_days=90, lease=600, notify=0,
                        outbox_keep_days=90, preview_queue_sec=300, preview_keep_sec=86400, tz_hours=9, expiry_notice_sec=0,
                        worker_down_sec=300, backlog_alert=0, disk_free_alert=0, pending_views_keep_days=90)
        con = db(s)
        con.execute("UPDATE jobs SET status='failed', created=? WHERE id=?", (time.time() - 10, jid)); con.commit(); con.close()
        L.DQ.expire_sweep()
        con = db(s)
        row2 = con.execute('SELECT preview_record, spec, compacted FROM jobs WHERE id=?', (jid,)).fetchone()
        con.close()
        assert row2['compacted'] == 1 and secret_text not in row2['spec'] and row2['preview_record'] == row['preview_record']
        # 관리자 작업 화면에 보임(가리기 전에도: 회원 글자가 없으므로)
        adm = admin_login(s, akey)
        page = s.req('GET', '/admin/jobs/' + jid, headers={'Cookie': adm}).body.decode()
        assert hashlib.sha256(png).hexdigest()[:16] in page and 'overflow' in page and '홍길동' not in page
    finally:
        s.stop()


def test_issue_without_preview_has_no_record(tmp_path):
    s = start(tmp_path)
    try:
        m = s.login('pr-2')
        r = m.submit(P.spec('그냥'))
        assert r.status == 201
        con = db(s)
        assert con.execute('SELECT preview_record FROM jobs WHERE id=?', (r.json()['id'],)).fetchone()[0] is None
        con.close()
    finally:
        s.stop()


def test_record_summary_unit():
    meta = {'overlaps': [{'name': 'a', 'reason': 'overflow', 'detail': '비밀', 'other': None}, {'name': 'b', 'reason': 'zzz', 'other': 'c'}] * 40,
            'blocking': ['이미지 해상도: 120ppi', '아무 말', 7], 'warnings': ['x', 'y'], 'render_version': 'r1'}
    rec = L.DQ.preview_record(meta, 'ab' * 32)
    assert rec['issues'][0] == {'kind': 'overflow', 'field': 'a'} and rec['issues'][1] == {'kind': 'zzz', 'field': 'b', 'other': 'c'}
    assert len(rec['issues']) == 50 and rec['blocking'] == ['이미지 해상도', 'other', 'other'] and rec['warnings'] == 2
    assert '비밀' not in json.dumps(rec, ensure_ascii=False)
    assert L.DQ.preview_record('not a dict', None)['issues'] == []


# ------------------------------------------------------------------ A49 (D40)

def run_start(tmp_path, **env):
    e = L.clean_env(); e.update(L.rand_keys()); e.update({k: str(v) for k, v in env.items()})
    p = subprocess.Popen([sys.executable, '-I', '-B', str(L.QUEUE), '--port', '0', '--data', str(tmp_path / ('d' + secrets.token_hex(3)))],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=e)
    try:
        out, err = p.communicate(timeout=4)
        return p.returncode, (out + err).decode('utf8', 'replace')
    except subprocess.TimeoutExpired:
        p.kill(); out, err = p.communicate()
        return None, (out + err).decode('utf8', 'replace')       # 시작해서 계속 돎


@pytest.mark.parametrize('env', [
    {'DS_TERMS_REQUIRED': 1},
    {'DS_TERMS_REQUIRED': 1, 'DS_TERMS_VERSION': 'draft-0', 'DS_RIGHTS_TERMS_VERSION': '2027-01-v1'},
    {'DS_TERMS_REQUIRED': 1, 'DS_TERMS_VERSION': 'Draft-2', 'DS_RIGHTS_TERMS_VERSION': '2027-01-v1'},
    {'DS_TERMS_REQUIRED': 1, 'DS_TERMS_VERSION': '2027-01-v1'},
    {'DS_TERMS_REQUIRED': 1, 'DS_TERMS_VERSION': '2027-01-v1', 'DS_RIGHTS_TERMS_VERSION': 'draft-0'},
    {'DS_TERMS_REQUIRED': 1, 'DS_TERMS_VERSION': '2027-01-v1', 'DS_RIGHTS_TERMS_VERSION': ' '},
])
def test_production_refuses_draft_terms(tmp_path, env):
    rc, out = run_start(tmp_path, **env)
    assert rc not in (None, 0), out
    assert 'DS_TERMS_VERSION' in out or 'DS_RIGHTS_TERMS_VERSION' in out, out
    assert '대기열 서버' not in out


@pytest.mark.parametrize('env', [{'DS_TERMS_VERSION': '../etc'}, {'DS_TERMS_VERSION': 'a b'}, {'DS_TERMS_VERSION': 'x' * 21}])
def test_terms_version_format(tmp_path, env):
    rc, out = run_start(tmp_path, **env)
    assert rc not in (None, 0) and 'DS_TERMS_VERSION' in out, out


def test_production_with_final_terms_starts_and_pins_version(tmp_path):
    s = start(tmp_path, DS_TERMS_REQUIRED=1, DS_TERMS_VERSION='2027-01-v1', DS_RIGHTS_TERMS_VERSION='2027-01-v1')
    try:
        t = s.req('GET', '/api/config').json()['terms']
        assert t == {'version': '2027-01-v1', 'rights_version': '2027-01-v1', 'required': True, 'ready': True}
        m = s.login('tv-1')
        assert m.jreq('GET', '/api/me').json()['terms'] == t
        r = m.submit(dict(P.spec('판'), terms_version='2026-12'))
        assert r.status == 409 and r.json()['code'] == 'terms_changed' and r.json()['terms_version'] == '2027-01-v1'
        r = m.submit(dict(P.spec('판'), terms_version='draft-0'))
        assert r.status == 409 and r.json()['code'] == 'terms_changed'
        assert m.submit(P.spec('판')).json()['code'] == 'terms_required'
        assert m.submit(dict(P.spec('판'), terms_version='2027-01-v1')).status == 201
    finally:
        s.stop()


def test_dev_and_test_modes_allow_draft(tmp_path):
    # 개발 인증(DS_DEV_AUTH=1)이 켜진 서버는 개발 모드: draft 판으로도 뜨지만 terms.ready는 false
    s = start(tmp_path / 'a', DS_TERMS_REQUIRED=1, DS_TERMS_VERSION='draft-0', DS_DEV_AUTH=1)
    try:
        assert '약관' in s.out and 'draft' in s.out
        t = s.req('GET', '/api/config').json()['terms']
        assert t['ready'] is False and t['version'] == 'draft-0' and t['required'] is True
        r = s.req('GET', '/api/me', headers={'X-User': 'dev-1'}).json()['terms']
        assert r['ready'] is False
    finally:
        s.stop()
    # 약관 필수가 꺼진 서버(개발·시험 기본)는 판이 비어도 뜬다. ready는 false
    s = start(tmp_path / 'b')
    try:
        t = s.req('GET', '/api/config').json()['terms']
        assert t == {'version': None, 'rights_version': None, 'required': False, 'ready': False}
        m = s.login('tv-2')
        assert m.submit(dict(P.spec('판'), terms_version='아무거나') ).status == 400   # 형식은 계속 검사
        assert m.submit(dict(P.spec('판'), terms_version='2026-12')).status == 201      # 고정 판이 없으면 판을 따지지 않음(지금 동작)
    finally:
        s.stop()


def test_terms_not_secret_and_no_member_info(tmp_path):
    s = start(tmp_path, DS_TERMS_VERSION='2027-01-v1')
    try:
        body = s.req('GET', '/api/config').body.decode()
        for k in s.keys.values():
            assert k not in body
        t = json.loads(body)['terms']
        assert t['ready'] is False                    # 권리 확인 판이 비어 있으면 준비 안 됨
    finally:
        s.stop()
