"""편집기 <-> 실제 대기열 서버(tools/ds_queue.py, A22 디자인 API) 통합 시험.
편집기 정적 파일과 템플릿(가짜, A24 서버 API는 아직 없음)은 test_editor_stub이 주고, /api/me·/api/designs는 실제 ds_queue.py로 넘긴다."""
import hashlib, json, os, re, sys, time

import pytest

from test_editor_stub import Ctx, Stub, browser, fill_field, status, wait_state, png_bytes, shot, CSRF, preview_ready  # noqa: F401

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# 편집기 실서버 시험은 서버 기본값대로 그림 권리 확인을 켠다(test_queue_lib.QServer는 다른 시험을 위해 끔: wave5-Q).
# 상태 조회 간격 힌트는 시험 시간을 줄이려고 1초로.
# wave9: 약관 판이 비어 있으면 서버가 terms.ready=false를 알려 편집기가 "약관 준비 중"으로 발급을 막으므로(D40),
# 발급까지 가는 시험은 확정 형식의 판(시험용 이름)을 준다. 편집기는 config.js의 draft-0 대신 이 판을 보내야 한다.
TERMS_V, RIGHTS_V = 'T-2027-01', 'R-2027-01'
EDITOR_ENV = {'DS_REQUIRE_RIGHTS_ACK': 1, 'DS_POLL_RENDERING_SEC': 1, 'DS_POLL_QUEUED_SEC': 1, 'DS_POLL_PER_AHEAD_SEC': 0,
              'DS_TERMS_VERSION': TERMS_V, 'DS_RIGHTS_TERMS_VERSION': RIGHTS_V}


def start_queue(tmp_path, **env):
    """실제 ds_queue.py를 띄운다. 작업 사본이 시작되지 않으면(다른 담당이 고치는 중) 마지막 커밋 판으로 띄우고 그 사실을 출력한다."""
    env = dict(EDITOR_ENV, **env)
    try:
        import test_queue_lib as ql
    except Exception as e:  # pragma: no cover
        pytest.skip('대기열 시험 도우미를 불러오지 못함: %s' % e)
    try:
        return ql.QServer(tmp_path, **env)
    except RuntimeError as e:
        # 다른 담당이 ds_queue.py를 고치는 중이면 시작이 안 될 수 있다 -> 마지막 커밋 판으로 시험(사실을 출력에 남김)
        import subprocess
        src = tmp_path / 'head_tools'
        src.mkdir()
        repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        names = subprocess.run(['git', '-C', repo, 'ls-tree', '-r', '--name-only', 'HEAD', 'tools/'], capture_output=True, text=True).stdout.split()
        if not names:
            pytest.skip('ds_queue.py 시작 실패, git 판도 없음: %s' % str(e)[:200])
        for n in names:
            rel = n[len('tools/'):]
            if rel.endswith('.py') and '/' not in rel or rel.startswith('ds_web/'):
                (src / rel).parent.mkdir(parents=True, exist_ok=True)
                (src / rel).write_bytes(subprocess.run(['git', '-C', repo, 'show', 'HEAD:' + n], capture_output=True).stdout)
        print('작업 사본 ds_queue.py가 시작되지 않아 HEAD 판으로 시험:', str(e).splitlines()[-1][:120])
        ql.QUEUE = src / 'ds_queue.py'
        return ql.QServer(tmp_path, **env)


def fulfill_preview(q, overlaps=(), blocking=(), png=None):
    """작업기 대신 미리보기 1건 처리(wave5-R 계약: claim features preview -> preview_meta -> PUT preview)"""
    hd = q.worker(**{'Content-Type': 'application/json'})
    job = None
    for _ in range(50):
        r = q.req('POST', '/api/worker/claim', json.dumps({'worker': 'editor-test', 'features': ['preview']}).encode(), hd)
        if r.status == 200:
            job = r.json(); break
        assert r.status == 204, (r.status, r.body)
        time.sleep(0.1)
    assert job and job['kind'] == 'preview', job
    png = png or png_bytes(600, 100, (235, 235, 230))
    sha = hashlib.sha256(png).hexdigest()
    meta = {'sha256': sha, 'spec_sha256': job['spec_sha256'], 'png_w': 600, 'png_h': 100, 'overlaps': list(overlaps),
            'blocking': list(blocking), 'warnings': []}
    r = q.req('POST', '/api/worker/%s/preview_meta' % job['id'], json.dumps(meta, ensure_ascii=False).encode(), hd)
    assert r.status == 200, (r.status, r.body)
    r = q.req('PUT', '/api/worker/%s/preview' % job['id'], png, q.worker(**{'Content-Type': 'image/png', 'X-Content-SHA256': sha}))
    assert r.status == 200, (r.status, r.body)
    return job


@pytest.fixture
def real(tmp_path):
    q = start_queue(tmp_path)
    m = q.login('2002', 'premium')
    st = Stub(api=True, upstream=q.port)
    yield q, m, st
    st.close(); q.stop()


def member_ctx(browser, st, m, config=None):
    c = Ctx(browser, st, login=False, config=config)
    sess = m.cookie.split('=', 1)[1]
    c.ctx.add_cookies([{'name': 'ds_session', 'value': sess, 'url': st.url, 'httpOnly': True},
                       {'name': 'ds_csrf', 'value': m.csrf, 'url': st.url}])
    return c


def test_editor_with_real_design_api(browser, real):
    q, m, st = real
    c = member_ctx(browser, st, m)
    try:
        pa = c.page('?product=677252W')
        assert pa.evaluate('window.__ds.server().on') is True
        fill_field(pa, '텍스트 2', '실서버 저장')
        pa.evaluate('window.__ds.flushSave()')
        wait_state(pa, 'saved', 8000)
        did = pa.evaluate('window.__ds.server().designId')
        assert did and did.startswith('D') and len(did) == 25
        assert pa.evaluate('window.__ds.getSpec()')['design_id'] == did      # ds_spec 형식과 맞음
        r = m.jreq('GET', '/api/designs/' + did)
        assert r.status == 200
        doc = r.json()['doc']
        assert doc['edits']['texts'] == [{'name': '텍스트 2', 'text': '실서버 저장'}] and doc['mode'] == 'template'
        # 두 창 충돌 -> 실제 409 -> 선택 창 -> 덮어쓰기
        pb = c.page('?design=' + did)
        assert pb.evaluate('window.__ds.getEdits()')['texts'] == [{'name': '텍스트 2', 'text': '실서버 저장'}]
        fill_field(pa, '텍스트 3', 'A')
        pa.evaluate('window.__ds.flushSave()'); wait_state(pa, 'saved', 5000)
        fill_field(pb, '텍스트 3', 'B')
        pb.evaluate('window.__ds.flushSave()')
        pb.wait_for_selector('#dlg-conflict[open]', timeout=5000)
        assert '서버 저장 시각' in pb.inner_text('#dlg-conflict-text')
        pb.click('#conflict-overwrite'); wait_state(pb, 'saved', 5000)
        texts = {t['name']: t['text'] for t in m.jreq('GET', '/api/designs/' + did).json()['doc']['edits']['texts']}
        assert texts == {'텍스트 2': '실서버 저장', '텍스트 3': 'B'}
        # 내 디자인: 목록, 이름 바꾸기, 이름 붙인 버전, 되돌리기
        pb.click('#my-designs')
        li = pb.locator('#designs-list li[data-id="%s"]' % did)
        li.wait_for()
        assert '수정 ' in li.inner_text() and '1970' not in li.inner_text()
        li.locator('button', has_text='이름 바꾸기').click()
        li.locator('input').fill('실서버 시안')
        li.locator('button', has_text='저장').click()
        pb.wait_for_function("[...document.querySelectorAll('#designs-list li b')].some(b => b.textContent === '실서버 시안')")
        pb.fill('#designs-vname', '이름버전')
        pb.click('#designs-keep')
        pb.wait_for_selector('#versions-list li[data-v]')
        assert '이름버전' in pb.inner_text('#versions-list')
        pb.click('#designs-close')
        fill_field(pb, '텍스트 3', 'C')
        pb.evaluate('window.__ds.flushSave()'); wait_state(pb, 'saved', 5000)    # 이름 바꾼 뒤 rev 충돌 없음
        pb.click('#my-designs')
        pb.locator('#designs-list li[data-id="%s"] button' % did, has_text='버전').click()
        pb.wait_for_selector('#versions-list li[data-v]')
        pb.locator('#versions-list li', has_text='이름버전').locator('button').click()
        pb.click('#confirm-yes')
        pb.wait_for_function("!document.getElementById('dlg-designs').open", timeout=5000)
        texts = {t['name']: t['text'] for t in pb.evaluate('window.__ds.getEdits()')['texts']}
        assert texts == {'텍스트 2': '실서버 저장', '텍스트 3': 'B'}
        assert not pa.errors and not pb.errors
        # 자유 모드 디자인도 실제 서버가 받는다
        pa.close(); pb.close()
        pc = c.page()
        pc.evaluate('localStorage.clear()')
        pc.goto(st.url + 'index.html'); pc.wait_for_function("document.body.dataset.ready === '1'")
        assert pc.evaluate('window.__ds.getMode()') == 'free'
        pc.click('[data-add=rect]')
        pc.evaluate('window.__ds.flushSave()'); wait_state(pc, 'saved', 8000)
        assert len(m.jreq('GET', '/api/designs').json()['designs']) == 2
    finally:
        c.close()


# ------------------------------------------------------------------ A27·A28: 그림 업로드와 발급을 실제 대기열로
FAST = {'pollMs': 250}
PID = '30004063_2'


def pick_image(pg, name, data, rights):
    pg.locator('#tpl-fields li[data-name="Layer 4"] button.pick').click()
    if rights:
        pg.wait_for_selector('#dlg-rights[open]')
        pg.check('#rights-check'); pg.click('#rights-yes')
        pg.wait_for_function("!document.getElementById('dlg-rights').open", timeout=5000)
    pg.set_input_files('#tpl-img', files=[{'name': name, 'mimeType': 'image/png', 'buffer': data}])


def slot_msg(pg):
    return pg.locator('#tpl-fields li[data-name="Layer 4"] .msg:not(.ppi)').inner_text()


def open_issue(pg):
    pg.click('#issue')
    pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1' || !document.getElementById('iss-stop').hidden", timeout=8000)


def test_real_upload_issue_download(browser, tmp_path):
    """실제 ds_queue.py(DS_IMAGE_EDITS=1): 그림 업로드 -> 발급 요청 -> 작업기 처리 -> 완료 -> 다운로드 확인 화면"""
    import test_queue_lib as ql
    q = start_queue(tmp_path, DS_IMAGE_EDITS=1)
    m = q.login('2003', 'premium')
    st = Stub(api=True, upstream=q.port)
    c = member_ctx(browser, st, m, FAST)
    try:
        pg = c.page('?product=' + PID)
        assert pg.evaluate('window.__ds.server().on') is True
        # 깨진 PNG(머리는 정상): 실제 서버가 거부한 사유가 보인다
        good = png_bytes(300, 300)
        assert m.jreq('GET', '/api/rights').json()['acked'] is False
        pick_image(pg, 'broken.png', good[:60] + bytes(200), rights=True)
        pg.wait_for_function("document.querySelector('#tpl-fields li[data-name=\"Layer 4\"] .msg.err')", timeout=8000)
        assert '서버가 그림을 받지 않았습니다' in slot_msg(pg) and '(400)' in slot_msg(pg)
        rs = m.jreq('GET', '/api/rights').json()                                  # 권리 확인이 실제 서버에 기록됨(POST /api/rights)
        assert rs['required'] is True and rs['acked'] is True and rs['acked_version'] == RIGHTS_V
        # 정상 PNG
        pick_image(pg, 'ok.png', png_bytes(900, 1400, (20, 140, 90)), rights=False)
        pg.wait_for_function('window.__ds.getEdits().images.length === 1', timeout=10000)
        aid = pg.evaluate('window.__ds.getEdits()')['images'][0]['asset_id']
        assert re.fullmatch(r'A[0-9A-F]{24}', aid)
        assert m.jreq('GET', '/api/assets/' + aid).json()['w'] == 900               # 실제 서버에 있는 그림
        assert any(x[2] == '/api/assets/%s/preview' % aid for x in st.calls('GET'))   # 캔버스는 서버 미리보기로
        assert '900×1400px' in slot_msg(pg)
        fill_field(pg, 'summer', 'REAL')
        open_issue(pg)
        did = pg.evaluate('window.__ds.server().designId')
        doc = m.jreq('GET', '/api/designs/' + did).json()['doc']                   # 발급 전에 저장됨, data: 없음
        assert doc['edits']['images'] == [{'name': 'Layer 4', 'asset_id': aid}] and 'data:' not in json.dumps(doc)
        assert '이번 달 남은 발급' in pg.inner_text('#iss-quota')                    # 실제 /api/me의 quota
        pg.check('#iss-agree'); preview_ready(pg, serve=lambda: fulfill_preview(q)); pg.click('#iss-submit')
        pg.wait_for_function("document.getElementById('job-state').textContent.startsWith('대기 중')", timeout=8000)
        assert '앞에 0건' in pg.inner_text('#job-state')
        jid = pg.inner_text('#job-id')
        job = q.claim()
        assert job['id'] == jid
        assert job['edits']['images'] == [{'name': 'Layer 4', 'asset_id': aid}]
        assert job['edits']['texts'] == [{'name': 'summer', 'text': 'REAL'}]
        assert job['print'] == {'bleed_mm': 2, 'marks': False} and job['size'] == {'w_mm': 254} and job['terms_version'] == TERMS_V
        assert job.get('design_id') == did
        pg.wait_for_function("document.getElementById('job-state').textContent === '만드는 중'", timeout=8000)
        assert q.upload(jid, ql.fake_pdf()).status == 200
        pg.wait_for_function("document.getElementById('job-state').textContent === '완료'", timeout=8000)
        shot(pg, 'real-ready')
        href = pg.get_attribute('#job-actions a', 'href')
        assert re.fullmatch(r'/d/[A-Za-z0-9_.-]+', href)
        with c.ctx.expect_page() as newp:
            pg.click('#job-actions a')
        dp = newp.value
        dp.wait_for_load_state()
        body = dp.inner_text('body')
        assert jid in body and '단추를 눌러야 횟수가 줄어듭니다' in body                 # 실제 확인 화면(A16), 횟수 불변
        shot(dp, 'real-download-page')
        assert m.status(jid).json()['downloads'] == 0
        # 내 작업함: 실제 GET /api/jobs 목록(다른 기기 = 이 브라우저 기록을 지워도 보임)
        pg.click('#iss-close')
        pg.evaluate("localStorage.removeItem('ds-jobs-v1')")
        pg.click('#my-jobs')
        pg.wait_for_function("(id) => (document.querySelector('#jobs-list li[data-id=\"' + id + '\"]') || {}).dataset?.status === 'ready'", arg=jid, timeout=8000)
        assert '다른 기기' in pg.inner_text('#jobs-msg')
        assert any(x[2].startswith('/api/jobs?limit=') for x in st.calls('GET'))
        assert not pg.errors
        pg.click('#jobs-close')
        # A41: 자유 모드 그림을 실제 서버에 올리고 그림 주소로 저장(실제 서버는 data:를 거부하므로 저장 성공 = 변환됨)
        pf = c.page()
        pf.evaluate("localStorage.removeItem('ds-editor-v2')")
        pf.goto(st.url + 'index.html'); pf.wait_for_function("document.body.dataset.ready === '1'")
        assert pf.evaluate('window.__ds.getMode()') == 'free'
        pf.set_input_files('#img-file', files=[{'name': 'f.png', 'mimeType': 'image/png', 'buffer': png_bytes(500, 300, (240, 200, 0))}])
        pf.wait_for_function("window.__ds.canvas.getObjects().some(o => o.dsAssetId)", timeout=10000)
        assert not pf.evaluate("document.getElementById('dlg-rights').open")              # 서버 기록이 있어 다시 묻지 않음
        pf.evaluate('window.__ds.flushSave()'); wait_state(pf, 'saved', 8000)
        fid = pf.evaluate('window.__ds.server().designId')
        fdoc = m.jreq('GET', '/api/designs/' + fid).json()['doc']
        faid = pf.evaluate("window.__ds.canvas.getObjects().find(o => o.dsAssetId).dsAssetId")
        assert 'data:' not in json.dumps(fdoc) and '/api/assets/%s/preview' % faid in json.dumps(fdoc)
        assert m.jreq('GET', '/api/assets/' + faid).json()['w'] == 500
        shot(pf, 'real-free-asset')
        assert not pf.errors
    finally:
        c.close(); st.close(); q.stop()


def test_real_issue_rejections(browser, tmp_path):
    """실제 ds_queue.py 기본 설정(그림 발급 닫힘) + 한도·중복 켬: 400 image_edits_closed, 200 중복, 429 월 한도, 발급 불가 등급"""
    q = start_queue(tmp_path, relax=False, DS_RATE_IP_PER_MIN=0, DS_RATE_MEMBER_PER_MIN=0, DS_RATE_ISSUE_PER_MIN=0,
                    DS_LIMIT_PREMIUM_MONTH=2)
    st = Stub(api=True, upstream=q.port)
    try:
        m = q.login('2004', 'premium')
        c = member_ctx(browser, st, m, FAST)
        pg = c.page('?product=' + PID)
        # 실제 서버의 me.image_edits === false: 그림 칸을 처음부터 안내와 함께 잠금(접수 때 400을 받기 전에)
        btn = pg.locator('#tpl-fields li[data-name="Layer 4"] button.pick')
        assert btn.is_disabled() and '잠갔습니다' in slot_msg(pg)
        shot(pg, 'real-image-closed')
        fill_field(pg, 'dream', 'ONE')
        open_issue(pg)
        assert '남은 발급 2건' in pg.inner_text('#iss-quota')
        pg.check('#iss-agree'); preview_ready(pg, serve=lambda: fulfill_preview(q)); pg.click('#iss-submit')
        pg.wait_for_function("document.getElementById('job-state').textContent.startsWith('대기 중')", timeout=8000)
        first = pg.inner_text('#job-id')
        pg.click('#iss-close')
        # 같은 내용 다시 -> 실제 서버가 200 duplicate -> 기존 작업
        open_issue(pg)
        assert '남은 발급 1건' in pg.inner_text('#iss-quota')
        pg.check('#iss-agree'); preview_ready(pg, serve=lambda: fulfill_preview(q)); pg.click('#iss-submit')
        pg.wait_for_function("document.getElementById('job-note').textContent.includes('이미 요청한 작업')", timeout=8000)
        assert pg.inner_text('#job-id') == first
        pg.click('#iss-close')
        # 창을 연 뒤(남은 1건) 다른 곳에서 한 건을 더 접수 -> 편집기 요청은 실제 429 month_limit + Retry-After
        fill_field(pg, 'dream', 'TWO')
        open_issue(pg); pg.check('#iss-agree'); preview_ready(pg, serve=lambda: fulfill_preview(q))
        assert '남은 발급 1건' in pg.inner_text('#iss-quota') and pg.is_enabled('#iss-submit')
        other = {'spec_version': 1, 'product_id': PID, 'edits': {'texts': [{'name': 'dream', 'text': 'OTHER'}]}}
        assert m.jreq('POST', '/api/jobs', other).status == 201
        pg.click('#iss-submit')
        pg.wait_for_selector('#iss-stop:not([hidden])', timeout=8000)
        assert pg.inner_text('#stop-title') == '이번 달 발급 한도를 모두 썼습니다'
        assert '(429)' in pg.inner_text('#stop-text') and '다시 만들 수 있는 때' in pg.inner_text('#stop-text')   # Retry-After 반영
        shot(pg, 'real-month-limit')
        pg.click('#iss-close')
        # 다시 열면 편집기가 미리 막음(남은 0건)
        open_issue(pg); pg.check('#iss-agree')
        assert pg.is_disabled('#iss-submit') and '이번 달 발급 한도' in pg.inner_text('#iss-tier')
        pg.click('#iss-close')
        assert not pg.errors
        c.close()
        # 발급 불가 등급: 단추 대신 안내
        n = q.login('2005', 'none')
        c2 = member_ctx(browser, st, n, FAST)
        p2 = c2.page('?product=' + PID)
        open_issue(p2)
        assert p2.is_hidden('#iss-submit') and '만들 수 없습니다' in p2.inner_text('#iss-tier')
        shot(p2, 'real-tier-none')
        c2.close()
    finally:
        st.close(); q.stop()


def test_real_preview_overlaps_ack(browser, tmp_path):
    """A40 실서버: DS_PREVIEW_REQUIRED=1 -> 편집기 미리보기 요청(실제 POST /api/previews) -> 작업기 대신 겹침·보류 사유와 PNG를 올림
    -> 편집기가 실제 PNG와 상자를 보이고 ①② 확인 뒤 접수(실제 서버가 preview_id·ack_preview·ack_overlaps 검사) -> 201"""
    q = start_queue(tmp_path, DS_PREVIEW_REQUIRED=1)
    m = q.login('2006', 'premium')
    st = Stub(api=True, upstream=q.port)
    c = member_ctx(browser, st, m, FAST)
    try:
        cfg = m.jreq('GET', '/api/me').json().get('preview')
        if not isinstance(cfg, dict) or not cfg.get('enabled'):
            pytest.skip('실서버 미리보기가 꺼져 있음(렌더 설정 없음): %r' % (cfg,))
        pg = c.page('?product=' + PID)
        fill_field(pg, 'dream', 'DRAMA')
        open_issue(pg)
        pg.check('#iss-agree')
        assert pg.is_disabled('#iss-submit')
        ovs = [{'name': 'dream', 'reason': 'overlap', 'detail': '겹침 7%', 'box_px': [300, 20, 450, 80], 'box_mm': [0, 0, 1, 1],
                'other': 'summer', 'other_box_px': [200, 5, 330, 50], 'other_box_mm': [0, 0, 1, 1], 'pct': 7.0}]
        pg.click('#pv-start')
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'waiting'", timeout=8000)
        job = fulfill_preview(q, overlaps=ovs, blocking=['글자 겹침: dream'])
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'ready'", timeout=10000)
        assert job['edits']['texts'] == [{'name': 'dream', 'text': 'DRAMA'}] and job['size'] == {'w_mm': 254}
        assert pg.evaluate("document.getElementById('pv-img').naturalWidth") == 600          # 실제 서버의 PNG
        assert pg.locator('#pv-boxes .pvbox.r-overlap').count() == 1 and '"dream": 다른 글자와 겹칠 수 있음' in pg.inner_text('#pv-overlaps')
        assert '보류' in pg.inner_text('#pv-overlaps') and pg.is_visible('#pv-ack-overlap-row')
        pg.check('#pv-ack-color')
        assert pg.is_disabled('#iss-submit')
        # 화면을 건너뛴 요청은 실제 서버가 거절(겹침 확인 없음 400, 미리보기 없음 400)
        pvid = pg.evaluate('window.__ds.preview().id')
        spec = pg.evaluate('window.__ds.issueSpec()')
        r = m.jreq('POST', '/api/jobs', dict(spec, preview_id=pvid, ack_preview=True))
        assert r.status == 400 and r.json()['code'] == 'overlap_unconfirmed', (r.status, r.body)
        r = m.jreq('POST', '/api/jobs', spec)
        assert r.status == 400 and r.json()['code'] == 'preview_required', (r.status, r.body)
        pg.check('#pv-ack-overlap')
        shot(pg, 'real-preview-overlaps')
        pg.click('#iss-submit')
        pg.wait_for_function("document.getElementById('job-state').textContent.startsWith('대기 중')", timeout=8000)
        jid = pg.inner_text('#job-id')
        assert m.status(jid).status == 200
        # 접수 뒤 편집을 바꾸면 이전 미리보기는 '다름'(실제 서버도 preview_mismatch로 거절)
        pg.click('#iss-close')
        fill_field(pg, 'dream', 'DREAMS')
        open_issue(pg)
        assert pg.get_attribute('#iss-pv', 'data-state') == 'stale'
        r = m.jreq('POST', '/api/jobs', dict(pg.evaluate('window.__ds.issueSpec()'), preview_id=pvid, ack_preview=True, ack_overlaps=True))
        assert r.status == 409 and r.json()['code'] == 'preview_mismatch', (r.status, r.body)
        assert not pg.errors
    finally:
        c.close(); st.close(); q.stop()


def test_real_terms_not_ready_preview_left_and_429(browser, tmp_path):
    """wave9(D40·D43): 약관 판이 빈 실제 서버 -> terms.ready=false -> "약관 준비 중"(발급 단추 없음), 미리보기는 그대로.
    me.preview.day_left·day_limit 표시, 미리보기 IP 한도(분당 1) 429 -> Retry-After 초 표시, 자동 재시도 없음"""
    q = start_queue(tmp_path, DS_TERMS_VERSION='', DS_RIGHTS_TERMS_VERSION='', DS_PREVIEW_DAY_MAX=5, DS_RATE_PREVIEW_IP_PER_MIN=1)
    st = Stub(api=True, upstream=q.port)
    try:
        m = q.login('2006', 'premium')
        me = m.jreq('GET', '/api/me').json()
        assert me['terms']['ready'] is False and me['preview']['day_left'] == 5 and me['preview']['day_limit'] == 5
        c = member_ctx(browser, st, m, FAST)
        pg = c.page('?product=' + PID)
        assert pg.is_hidden('#issue') and pg.is_visible('#terms-wait')
        pg.click('#terms-wait')
        pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'", timeout=8000)
        assert pg.is_hidden('#iss-submit') and '약관 준비 중' in pg.inner_text('#iss-tier')
        assert '오늘 남은 미리보기 5회 / 하루 5회' in pg.inner_text('#pv-status')
        pg.click('#pv-start')
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state !== 'requesting'", timeout=8000)
        fulfill_preview(q)
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'ready'", timeout=10000)
        assert '오늘 남은 미리보기 4회 / 하루 5회' in pg.inner_text('#pv-status')
        pg.click('#iss-close')
        fill_field(pg, 'dream', 'RATE')
        pg.click('#terms-wait')
        pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'", timeout=8000)
        pg.click('#pv-start')
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'limited'", timeout=8000)
        t = pg.inner_text('#pv-status')
        assert '(429)' in t and ('초 뒤에 다시 시도할 수 있습니다' in t or '무렵' in t), t
        assert pg.is_disabled('#pv-start') and pg.locator('#pv-actions button').is_disabled()
        shot(pg, 'real-preview-429')
        pg.wait_for_timeout(1500)
        assert len([x for x in st.calls('POST') if x[2] == '/api/previews']) == 2      # 자동 재시도 없음
        assert not [x for x in st.calls('POST') if x[2] == '/api/jobs']
        assert not pg.errors
        c.close()
    finally:
        st.close(); q.stop()
