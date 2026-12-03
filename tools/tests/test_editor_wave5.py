"""편집기 wave5: 새 서버 API 전환(권리 확인 기록·서버 한도·내 작업 목록·조회 간격·그림 칸 잠금·빈 약관 판),
A41 자유 모드 그림의 서버 보관(D28), E5 글꼴 대응표(fonts.json version 2) — 가짜 서버(test_editor_stub)로 시험.
실제 ds_queue.py에 붙인 시험은 test_editor_real.py."""
import json, os, re

import pytest

from test_editor_stub import Ctx, EDITOR, browser, stub, static, shot, png_bytes, fill_field, wait_state, preview_ready  # noqa: F401

PID = '30004063_2'
SLOT = 'Layer 4'
FAST = {'pollMs': 250}
GIF = (b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,'
       b'\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;')


@pytest.fixture
def member(browser, stub):
    c = Ctx(browser, stub, login=True, config=FAST)
    yield c
    c.close()


def asset_posts(st):
    return [c for c in st.calls('POST') if c[2] == '/api/assets']


def rights_posts(st):
    return [c for c in st.calls('POST') if c[2] == '/api/rights']


def slot_li(pg):
    return pg.locator('#tpl-fields li[data-name="%s"]' % SLOT)


def accept_rights(pg):
    pg.wait_for_selector('#dlg-rights[open]', timeout=5000)
    pg.check('#rights-check'); pg.click('#rights-yes')
    pg.wait_for_function("!document.getElementById('dlg-rights').open", timeout=5000)


def free_images(pg):
    return pg.evaluate("window.__ds.canvas.getObjects().filter(o => o.type === 'image').map(o => ({src: o.getSrc(), aid: o.dsAssetId || null}))")


# ------------------------------------------------------------------ 1-① 권리 확인: 서버 기록, 다른 기기, 판 바뀜, 403 다시 확인
def test_rights_recorded_on_server(browser, stub):
    stub.rights_version = 'r-2026-12'
    c = Ctx(browser, stub, login=True, config=FAST)
    try:
        pg = c.page('?product=' + PID)
        assert pg.evaluate('window.__ds.getMode()') == 'template'
        slot_li(pg).locator('button.pick').click()
        pg.wait_for_selector('#dlg-rights[open]')
        assert '판 r-2026-12' in pg.inner_text('#rights-ver')
        shot(pg, 'w5-rights')
        accept_rights(pg)
        pg.wait_for_function("!document.getElementById('dlg-rights').open", timeout=5000)
        assert [x[3] for x in rights_posts(stub)] == [{'terms_version': 'r-2026-12'}]
        assert 'r-2026-12' in stub.rights_acked
        pg.set_input_files('#tpl-img', files=[{'name': 'a.png', 'mimeType': 'image/png', 'buffer': png_bytes(600, 900)}])
        pg.wait_for_function('window.__ds.getEdits().images.length === 1', timeout=8000)
        # 다른 기기(새 브라우저 맥락, localStorage 없음): 서버 기록(me.rights.acked)으로 다시 묻지 않는다
        c2 = Ctx(browser, stub, login=True, config=FAST)
        try:
            p2 = c2.page('?product=' + PID)
            slot_li(p2).locator('button.pick').click(); p2.wait_for_timeout(400)
            assert not p2.evaluate("document.getElementById('dlg-rights').open")
            assert len(rights_posts(stub)) == 1
        finally:
            c2.close()
        # 운영자가 문구 판을 바꿈: 편집기가 아직 옛 판을 알고 있으면 업로드 403 rights_required -> 확인 창 다시 -> 새 판으로 기록 -> 다시 올림
        stub.rights_version = 'r-2027-01'
        n_up = len(asset_posts(stub))
        slot_li(pg).locator('button.pick').click()                     # 편집기는 아직 확인된 것으로 앎
        pg.set_input_files('#tpl-img', files=[{'name': 'b.png', 'mimeType': 'image/png', 'buffer': png_bytes(700, 900)}])
        pg.wait_for_selector('#dlg-rights[open]', timeout=5000)
        assert '다시 확인' in pg.inner_text('#rights-msg') and 'r-2027-01' in pg.inner_text('#rights-ver')
        pg.check('#rights-check'); pg.click('#rights-yes')
        pg.wait_for_function("window.__ds.getEdits().images.length === 1 && document.querySelector('#tpl-fields li[data-name=\"Layer 4\"] .msg').textContent.includes('700×900')", timeout=8000)
        assert rights_posts(stub)[-1][3] == {'terms_version': 'r-2027-01'}
        assert len(asset_posts(stub)) == n_up + 2                       # 403 한 번 + 성공 한 번
        assert not pg.errors
    finally:
        c.close()


def test_rights_version_conflict_409_reasks(browser, stub):
    """편집기가 아는 판과 서버 판이 다르면 POST /api/rights가 409 rights_version -> 창에 새 판과 안내, 다시 체크해야 함"""
    stub.legacy_me = False
    c = Ctx(browser, stub, login=True, config=FAST)
    try:
        pg = c.page('?product=' + PID)
        stub.rights_version = 'r-new'                                    # 창을 연 뒤 서버 판이 바뀜(me에는 아직 null)
        slot_li(pg).locator('button.pick').click()
        pg.wait_for_selector('#dlg-rights[open]')
        assert 'draft-0' in pg.inner_text('#rights-ver')                 # config.js rightsVersion
        pg.check('#rights-check'); pg.click('#rights-yes')
        pg.wait_for_function("document.getElementById('rights-msg').textContent.includes('바뀌었습니다')", timeout=5000)
        assert pg.evaluate("document.getElementById('dlg-rights').open") and pg.is_disabled('#rights-yes')
        assert 'r-new' in pg.inner_text('#rights-ver')
        shot(pg, 'w5-rights-409')
        pg.check('#rights-check'); pg.click('#rights-yes')
        pg.wait_for_function("!document.getElementById('dlg-rights').open", timeout=5000)
        assert [x[3]['terms_version'] for x in rights_posts(stub)] == ['draft-0', 'r-new']
        assert stub.rights_acked.keys() == {'r-new'}
        assert not pg.errors
    finally:
        c.close()


def test_rights_legacy_server_uses_browser_memory(browser, stub):
    """me에 rights가 없는 옛 서버: 예전처럼 브라우저에 기억하고 /api/rights를 부르지 않는다"""
    stub.legacy_me = True
    stub.rights_required = False
    c = Ctx(browser, stub, login=True, config=FAST)
    try:
        pg = c.page('?product=' + PID)
        slot_li(pg).locator('button.pick').click()
        accept_rights(pg)
        pg.set_input_files('#tpl-img', files=[{'name': 'a.png', 'mimeType': 'image/png', 'buffer': png_bytes(600, 900)}])
        pg.wait_for_function('window.__ds.getEdits().images.length === 1', timeout=8000)
        assert rights_posts(stub) == [] and pg.evaluate("localStorage.getItem('ds-rights-v1:1001')")
    finally:
        c.close()


# ------------------------------------------------------------------ 1-② 서버 한도
def test_limits_from_server(browser, stub):
    stub.limits = dict(stub.limits, bleed_max_mm=5, max_text_len=12, size_max_pct=300, image_max_bytes=3_000_000)
    c = Ctx(browser, stub, login=True, config=dict(FAST, bleedChoices=[0, 1], textMaxLen=200))
    try:
        pg = c.page('?product=' + PID)
        assert '0/12' in pg.inner_text('#tpl-fields li[data-name="summer"] .cnt') or '/12' in pg.inner_text('#tpl-fields li[data-name="summer"]')
        fill_field(pg, 'summer', 'ABCDEFGHIJKLMNOPQRST')
        assert pg.evaluate('window.__ds.getEdits()')['texts'][0]['text'] == 'ABCDEFGHIJKL'      # 서버 max_text_len 12
        assert '3MB' in slot_li(pg).locator('.msg:not(.ppi)').inner_text()
        pg.click('#issue')
        pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'", timeout=8000)
        assert pg.eval_on_selector_all('#iss-bleed option', 'els => els.map(e => e.value)') == ['0', '1', '2', '3', '4', '5']
        pg.select_option('#iss-size', 'custom'); pg.fill('#iss-w', '1000')
        assert '25.4~762' in pg.inner_text('#iss-size-msg')                                  # 254mm × 300%
        assert not pg.errors
    finally:
        c.close()


def test_guest_template_uses_public_config(browser, static):
    """비로그인(정적 서버, /api/config 없음)은 config.js 값으로, 공개 설정이 있으면 그 값으로"""
    c = Ctx(browser, static)
    try:
        pg = c.page('?product=677252W')
        assert pg.evaluate('window.__ds.getMode()') == 'template'
        assert '/200' in pg.inner_text('#tpl-fields')
    finally:
        c.close()


def test_guest_public_config_applied(browser, stub):
    stub.limits = dict(stub.limits, max_text_len=15)
    c = Ctx(browser, stub, login=False)
    try:
        pg = c.page()
        assert stub.calls() == []                                                             # 자유 모드 비로그인: 서버 호출 없음
        pg.select_option('#load-sample', 't:0'); pg.wait_for_timeout(1200)
        pg.wait_for_function("document.getElementById('tpl-fields').textContent.includes('/15')", timeout=5000)
        assert [x[2] for x in stub.calls()] == ['/api/config']
    finally:
        c.close()


# ------------------------------------------------------------------ 1-③ 내 작업함: 서버 목록
def test_job_list_from_server(member, stub):
    for i in range(35):                                   # 다른 기기에서 접수된 작업들(이 브라우저 기록 없음)
        stub.add_job('DS-20261203-%012X' % (0xB0000 + i), {'product_id': PID}, script=[('ready', {})] if i % 2 else [('queued', {})],
                     created=1000 + i)
    pg = member.page('?product=' + PID)
    assert pg.evaluate('window.__ds.localJobs()') == []
    pg.click('#my-jobs')
    pg.wait_for_function("document.querySelectorAll('#jobs-list li').length === 30", timeout=5000)
    assert '다른 기기' in pg.inner_text('#jobs-msg') and pg.is_visible('#jobs-more')
    first = pg.locator('#jobs-list li').first
    assert first.get_attribute('data-id') == 'DS-20261203-%012X' % (0xB0000 + 34)               # 최근 순
    assert '상품 ' + PID in first.inner_text() and '대기 중' in first.inner_text()
    second = pg.locator('#jobs-list li').nth(1)
    assert '완료' in second.inner_text() and '2026-12-10' in second.inner_text()
    assert not [x for x in stub.calls('GET') if re.match(r'^/api/jobs/DS-', x[2])]           # 줄마다 상태 조회 안 함
    assert not [x for x in stub.calls('GET') if x[2] == '/api/notifications']
    shot(pg, 'w5-jobs')
    pg.click('#jobs-more')
    pg.wait_for_function("document.querySelectorAll('#jobs-list li').length === 35", timeout=5000)
    assert pg.is_hidden('#jobs-more')
    assert any('before=DS-20261203-' in x[2] for x in stub.calls('GET'))
    pg.locator('#jobs-list li[data-id="DS-20261203-%012X"] button' % (0xB0000 + 33)).click()
    pg.wait_for_function("document.getElementById('job-state').textContent === '완료'", timeout=5000)
    assert not pg.errors


def test_job_list_fallback_when_api_missing(member, stub):
    """목록 API가 없는 옛 서버(404)면 브라우저 기록 + 알림으로 대신한다"""
    real = stub.job_list
    stub.job_list = lambda h: h.send(404, {'error': '없는 주소'})
    try:
        pg = member.page('?product=' + PID)
        fill_field(pg, 'dream', 'OLDER')   # wave7: PSD 칸은 렌더처럼 칸 폭과 비교(6자 이상은 넘침)
        pg.click('#issue'); pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'", timeout=8000)
        pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
        pg.wait_for_function("document.getElementById('job-state').textContent === '완료'", timeout=8000)
        jid = pg.inner_text('#job-id')
        pg.click('#iss-close'); pg.click('#my-jobs')
        pg.wait_for_function("(id) => (document.querySelector('#jobs-list li[data-id=\"' + id + '\"]') || {}).dataset?.status === 'ready'", arg=jid, timeout=5000)
        assert '이 브라우저' in pg.inner_text('#jobs-msg')
    finally:
        stub.job_list = real


# ------------------------------------------------------------------ 1-④ 조회 간격
def test_poll_follows_server_hint(member, stub):
    stub.poll_after = 2
    stub.job_script = [('queued', {})] * 50
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'POLL')
    pg.click('#issue'); pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'", timeout=8000)
    pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
    pg.wait_for_function("document.getElementById('job-state').textContent.startsWith('대기 중')", timeout=5000)
    n0 = len(stub.calls('GET', '/api/jobs/'))
    pg.wait_for_timeout(3000)                              # pollMs(250)가 아니라 2초 간격: 3초에 1~2번
    n = len(stub.calls('GET', '/api/jobs/')) - n0
    assert 1 <= n <= 2, n
    assert '2초 뒤' in pg.inner_text('#job-poll')
    # null이면 멈춤 (진행 중 상태라도 서버가 그만 보라고 하면)
    stub.job_script = None
    jid = pg.inner_text('#job-id')
    stub.jobs[jid]['script'] = [('rendering', {'poll_after_sec': None})]
    stub.jobs[jid]['i'] = 0
    pg.wait_for_function("document.getElementById('job-state').textContent === '만드는 중'", timeout=5000)
    k = len(stub.calls('GET', '/api/jobs/'))
    pg.wait_for_timeout(2600)
    assert len(stub.calls('GET', '/api/jobs/')) == k and pg.inner_text('#job-poll') == ''
    assert not pg.errors


# ------------------------------------------------------------------ 1-⑤ 그림 칸 잠금, 1-⑥ 빈 약관 판
def test_image_slot_locked_when_closed(browser, stub):
    stub.image_edits = False
    c = Ctx(browser, stub, login=True, config=dict(FAST, termsVersion=''))
    try:
        pg = c.page('?product=' + PID)
        btn = slot_li(pg).locator('button.pick')
        assert btn.is_disabled() and '잠갔습니다' in slot_li(pg).locator('.msg:not(.ppi)').inner_text()
        assert 'locked' in slot_li(pg).get_attribute('class')
        shot(pg, 'w5-slot-locked')
        btn.click(force=True); pg.wait_for_timeout(300)
        assert not pg.evaluate("document.getElementById('dlg-rights').open") and asset_posts(stub) == []
        fill_field(pg, 'dream', 'TEXT')   # wave7: 칸 폭 안에 드는 글자
        pg.click('#issue'); pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'", timeout=8000)
        assert pg.inner_text('#iss-terms-ver') == '(정해지지 않음)'
        pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
        pg.wait_for_selector('#iss-job:not([hidden])', timeout=5000)
        spec = [x for x in stub.calls('POST') if x[2] == '/api/jobs'][-1][3]
        assert 'terms_version' not in spec and spec['edits']['images'] == []
        assert not pg.errors
    finally:
        c.close()


# ------------------------------------------------------------------ 2. A41 자유 모드 그림
def test_free_image_uploaded_and_saved_as_asset(member, stub):
    pg = member.page()
    assert pg.evaluate('window.__ds.getMode()') == 'free'
    pg.set_input_files('#img-file', files=[{'name': 'a.png', 'mimeType': 'image/png', 'buffer': png_bytes(640, 480, (10, 90, 200))}])
    accept_rights(pg)
    pg.wait_for_function("window.__ds.canvas.getObjects().some(o => o.type === 'image')", timeout=8000)
    imgs = free_images(pg)
    aid = imgs[0]['aid']
    assert re.fullmatch(r'A[0-9A-F]{24}', aid) and imgs[0]['src'].endswith('/api/assets/%s/preview' % aid)
    assert len(asset_posts(stub)) == 1 and stub.asset_store[aid]['w'] == 640           # 원본 파일을 올림
    pg.evaluate('window.__ds.flushSave()'); wait_state(pg, 'saved', 9000)
    body = stub.saves()[-1][3]
    txt = json.dumps(body)
    assert 'data:' not in txt and body['doc']['mode'] == 'free'
    src = [o for o in body['doc']['canvas']['objects'] if o['type'].lower() == 'image'][0]
    assert src['src'] == '/api/assets/%s/preview' % aid and src['dsAssetId'] == aid
    assert pg.is_hidden('#notice') or 'freeimg' not in (pg.get_attribute('#notice', 'data-keys') or '')
    did = pg.evaluate('window.__ds.server().designId')
    # 다른 창에서 열기: 그림 주소로 복원
    pg2 = member.page('?design=' + did)
    assert free_images(pg2) == [{'src': pg2.evaluate('location.origin') + '/api/assets/%s/preview' % aid, 'aid': aid}]
    # 그림 교체(위치·크기 유지)도 같은 경로
    pg2.evaluate("(() => { const c = window.__ds.canvas; c.setActiveObject(c.getObjects().find(o => o.type === 'image')); c.fire('selection:created', {}); })()")
    pg2.set_input_files('#img-replace', files=[{'name': 'b.jpg', 'mimeType': 'image/png', 'buffer': png_bytes(300, 300, (200, 0, 0))}])
    pg2.wait_for_function("(a) => window.__ds.canvas.getObjects().some(o => o.type === 'image' && o.dsAssetId && o.dsAssetId !== a)", arg=aid, timeout=8000)
    assert len(asset_posts(stub)) == 2 and not pg2.evaluate("document.getElementById('dlg-rights').open")
    assert not pg.errors and not pg2.errors


def test_free_data_images_converted_before_save(member, stub):
    """브라우저 그림(data:)이 든 자유 디자인(JSON 불러오기 등): 저장 직전에 올려 그림 주소로 바꾼다. 같은 그림은 한 번만 올린다"""
    stub.rights_acked['draft-0'] = 1.0
    pg = member.page()
    pg.wait_for_timeout(300)
    import base64
    data = 'data:image/png;base64,' + base64.b64encode(png_bytes(50, 40, (0, 160, 60))).decode()
    doc = {'app': 'ds-editor', 'version': 2, 'mode': 'free', 'product_id': None, 'width': 800, 'height': 600, 'edits': {'texts': [], 'images': []},
           'canvas': {'version': '6.7.1', 'objects': [
               {'type': 'Image', 'left': 10, 'top': 10, 'width': 50, 'height': 40, 'src': data},
               {'type': 'Image', 'left': 200, 'top': 10, 'width': 50, 'height': 40, 'src': data},
               {'type': 'Rect', 'left': 0, 'top': 0, 'width': 30, 'height': 30, 'fill': '#ff0000'}]}}
    pg.set_input_files('#json-file', files=[{'name': 'd.json', 'mimeType': 'application/json', 'buffer': json.dumps(doc).encode()}])
    pg.wait_for_function("window.__ds.canvas.getObjects().length === 3", timeout=5000)
    wait_state(pg, 'saved', 12000)
    assert len(asset_posts(stub)) == 1
    body = stub.saves()[-1][3]
    assert 'data:' not in json.dumps(body)
    srcs = [o['src'] for o in body['doc']['canvas']['objects'] if o['type'].lower() == 'image']
    assert len(srcs) == 2 and srcs[0] == srcs[1] and re.fullmatch(r'/api/assets/A[0-9A-F]{24}/preview', srcs[0])
    # 브라우저 사본은 data: 그대로(로그아웃해도 열림), 다음 저장에서 다시 올리지 않음
    assert 'data:image/png' in pg.evaluate("localStorage.getItem('ds-editor-v2')")
    pg.click('[data-add=rect]')
    pg.evaluate('window.__ds.flushSave()'); wait_state(pg, 'saved', 9000)
    assert len(asset_posts(stub)) == 1
    assert not pg.errors


def test_free_image_fallbacks_stay_local(member, stub):
    """GIF, 업로드 실패(용량), 권리 확인 거절 -> 브라우저 보관 + 이유. 서버 디자인을 data:로 덮지 않음"""
    pg = member.page()
    pg.click('[data-add=rect]')
    wait_state(pg, 'saved', 9000)
    n = len(stub.saves())
    # 권리 확인 거절: 그림은 브라우저 안에(data:), 서버에 안 보냄
    pg.set_input_files('#img-file', files=[{'name': 'a.png', 'mimeType': 'image/png', 'buffer': png_bytes(50, 50)}])
    pg.wait_for_selector('#dlg-rights[open]'); pg.click('#rights-no')
    pg.wait_for_function("window.__ds.canvas.getObjects().some(o => o.type === 'image')", timeout=5000)
    assert free_images(pg)[0]['src'].startswith('data:') and asset_posts(stub) == []
    assert '권리 확인' in pg.inner_text('#notice') and '브라우저에만' in pg.inner_text('#notice')
    wait_state(pg, 'blocked', 9000)
    assert len(stub.saves()) == n and asset_posts(stub) == []          # 저장 직전 변환도 다시 묻지 않음(이번 창에서 이미 거절)
    shot(pg, 'w5-free-local')
    pg.evaluate("window.__ds.canvas.remove(window.__ds.canvas.getObjects().find(o => o.type === 'image'))")
    wait_state(pg, 'saved', 9000)                                        # 그림을 지우면 다시 서버 저장
    assert 'freeimg' not in (pg.get_attribute('#notice', 'data-keys') or '')
    # GIF: 서버에 못 올림 -> 브라우저 보관
    stub.rights_acked['draft-0'] = 1.0
    pg2 = member.page()
    pg2.click('[data-add=rect]'); wait_state(pg2, 'saved', 9000)
    n2 = len(stub.saves())
    pg2.set_input_files('#img-file', files=[{'name': 'x.gif', 'mimeType': 'image/gif', 'buffer': GIF}])
    pg2.wait_for_function("window.__ds.canvas.getObjects().some(o => o.type === 'image')", timeout=5000)
    assert 'GIF' in pg2.inner_text('#notice')
    wait_state(pg2, 'blocked', 9000)
    assert len(stub.saves()) == n2 and asset_posts(stub) == []
    assert 'GIF' in pg2.get_attribute('#save-status', 'title')
    # 업로드 실패(서버 413 용량): 브라우저 보관 + 서버 사유
    stub.asset_fail = (413, {'error': '그림 저장 공간(500MB)을 모두 썼습니다', 'code': 'quota'})
    pg3 = member.page()
    pg3.set_input_files('#img-file', files=[{'name': 'q.png', 'mimeType': 'image/png', 'buffer': png_bytes(60, 60)}])
    pg3.wait_for_function("document.getElementById('notice').textContent.includes('저장 공간')", timeout=8000)
    assert '(413)' in pg3.inner_text('#notice') and '브라우저에만' in pg3.inner_text('#notice')
    assert pg3.evaluate("window.__ds.canvas.getObjects().filter(o => o.type === 'image').every(o => o.getSrc().startsWith('data:'))")
    assert not pg.errors and not pg2.errors and not pg3.errors


def test_free_asset_design_logged_out_or_missing(member, stub, browser):
    """그림 주소가 든 자유 디자인을 비로그인으로 열면 그 그림을 빼고 안내, 로그인 상태에서 그림이 지워졌으면 서버 저장을 멈춤"""
    stub.rights_acked['draft-0'] = 1.0
    pg = member.page()
    pg.set_input_files('#img-file', files=[{'name': 'a.png', 'mimeType': 'image/png', 'buffer': png_bytes(80, 80)}])
    pg.wait_for_function("window.__ds.canvas.getObjects().some(o => o.dsAssetId)", timeout=8000)
    with pg.expect_download() as d:
        pg.click('#save-json')
    path = d.value.path()
    assert 'data:' not in open(path, encoding='utf8').read()
    pg.evaluate('window.__ds.flushSave()'); wait_state(pg, 'saved', 9000)
    did = pg.evaluate('window.__ds.server().designId')
    g = Ctx(browser, stub, login=False)
    try:
        gp = g.page()
        gp.set_input_files('#json-file', path)
        gp.wait_for_function("document.getElementById('notice').textContent.includes('로그인해야')", timeout=5000)
        assert free_images(gp) == [] and gp.evaluate('window.__ds.canvas.getObjects().length') >= 3
        assert not gp.errors
    finally:
        g.close()
    aid = free_images(pg)[0]['aid']
    del stub.asset_store[aid]                                            # 서버에서 그림이 지워짐
    n = len(stub.saves())
    pg2 = member.page('?design=' + did)
    assert free_images(pg2) == [] and '저장을 멈췄습니다' in pg2.inner_text('#notice')
    pg2.click('[data-add=rect]'); pg2.wait_for_timeout(5800)
    assert len(stub.saves()) == n and pg2.get_attribute('#save-status', 'data-state') == 'blocked'
    assert not pg2.errors


# ------------------------------------------------------------------ 3. E5 글꼴 대응표 (fonts.json version 2)
def load_fonts():
    return json.load(open(os.path.join(EDITOR, 'fonts.json'), encoding='utf8'))


def ref_map(t, name, print_only):
    """docs/notes/wave5-E.md의 규칙을 파이썬으로 (렌더 담당이 옮길 기준)"""
    w = t['default_weight']
    for r in t['weight_rules']:
        if re.search(r['pattern'], name, re.I):
            w = r['weight']; break
    hit = None
    for f in t['fonts']:
        if (not print_only or f['server']) and any(re.search(p, name, re.I) for p in f['match']):
            hit = f; break
    f = hit or next(x for x in t['fonts'] if x['id'] == t['fallback'])
    return {'id': f['id'], 'family': f['family'], 'weight': str(w), 'bold': w >= t['bold_min_weight'], 'substituted': hit is None}


NAMES = ['NanumBarunGothicBold', 'NanumBarunGothic', 'NanumGothicExtraBold', 'NanumGothic', 'NanumMyeongjoBold', 'NotoSansKR-Black',
         'NotoSansCJKkr-Light', 'Noto Sans KR Medium', 'Jua-Regular', 'BlackHanSans-Regular', 'YDMyeongjo-UltraLight', 'HYGothic-SemiBold',
         'Arial-B', 'Unknown', '', 'GowunBatang-Bold']


def test_fonts_json_schema():
    t = load_fonts()
    assert t['version'] == 2
    ids = [f['id'] for f in t['fonts']]
    assert len(ids) == len(set(ids)) and t['default'] in ids and t['fallback'] in ids
    fb = next(f for f in t['fonts'] if f['id'] == t['fallback'])
    assert fb['server'] and fb['server']['regular'] and fb['server']['bold']       # 대체 글꼴은 AI(reportlab)에서도 쓸 수 있어야 함
    for r in t['weight_rules']:
        re.compile(r['pattern']); assert 100 <= r['weight'] <= 900
    for f in t['fonts']:
        assert set(f) >= {'id', 'name', 'family', 'google', 'weights', 'pick', 'match', 'server', 'license', 'license_checked'}, f['id']
        assert re.fullmatch(r'[a-z0-9-]{1,40}', f['id']) and re.fullmatch(r'[A-Za-z0-9 ]{1,40}', f['family'])
        assert f['license'] and f['match']
        for p in f['match']:
            re.compile(p)
        if f['server'] is not None:
            assert set(f['server']) == {'family', 'regular', 'bold'} and f['server']['family']
            for k in ('regular', 'bold'):
                assert f['server'][k] is None or re.fullmatch(r'[A-Za-z0-9_.-]+\.ttf', f['server'][k])


def test_fonts_editor_matches_reference(browser, static):
    t = load_fonts()
    c = Ctx(browser, static)
    try:
        pg = c.page()
        for name in NAMES:
            for po in (True, False):
                got = pg.evaluate('([n, p]) => window.__ds.mapFont(n, p)', [name, po])
                assert got == ref_map(t, name, po), (name, po, got)
    finally:
        c.close()


def test_fonts_server_side_agrees_with_render_font_map():
    """지금 render_job.FONT_MAP과 대응표의 서버 글꼴이 같은 결과인지(렌더 담당이 FONT_MAP을 이 파일로 바꿀 때의 기준).
    render_job을 불러올 수 없으면 건너뜀(읽기만 함)."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(EDITOR), 'tools'))
    try:
        import render_job
    except Exception as e:  # pragma: no cover
        pytest.skip('render_job 불러오기 실패: %s' % e)
    t = load_fonts()
    for name in ['NanumBarunGothicBold', 'NanumBarunGothic', 'NanumGothic', 'NanumGothicBold', 'NanumMyeongjo', 'NotoSansKR-Bold',
                 'Noto Sans CJK KR', 'Unknown', 'Arial-Bold']:
        fam, _ttf, subst = render_job.resolve_font(name)
        r = ref_map(t, name, True)
        f = next(x for x in t['fonts'] if x['id'] == r['id'])
        assert f['server']['family'] == fam and r['substituted'] == subst, name
        assert r['bold'] == render_job.is_bold(name), name
        if _ttf:
            assert os.path.basename(_ttf) == (f['server']['bold'] if r['bold'] else f['server']['regular']), name
