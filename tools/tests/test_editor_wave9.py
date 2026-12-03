"""wave9 편집기: D40 약관 연동(서버 terms{version, rights_version, required, ready}, 409 terms_changed),
D32·wave8-Q 미리보기 남은 수(me.preview.day_left·day_limit), D43 미리보기 429 재시도 화면(Retry-After, 통 종류별 문구, 자동 재시도 없음).
가짜 서버(test_editor_stub)의 terms·429 응답은 실제 ds_queue.py(wave8-Q)의 모양을 흉내 낸다. 실서버 연동은 test_editor_real.py."""
import pytest

from test_editor_stub import Ctx, browser, stub, shot, fill_field, png_bytes, preview_ready  # noqa: F401

PID = '30004063_2'
SLOT = 'Layer 4'
FAST = {'pollMs': 250, 'previewPollMs': 200}
READY = {'version': 'T-2027-01', 'rights_version': 'R-2027-01', 'required': True, 'ready': True}


@pytest.fixture
def member(browser, stub):
    c = Ctx(browser, stub, login=True, config=FAST)
    yield c
    c.close()


def open_issue(pg, sel='#issue'):
    pg.click(sel)
    pg.wait_for_selector('#dlg-issue[open]')
    pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1' || !document.getElementById('iss-stop').hidden", timeout=8000)


def pv_state(pg):
    return pg.get_attribute('#iss-pv', 'data-state')


def job_posts(st):
    return [c for c in st.calls('POST') if c[2] == '/api/jobs']


def pv_posts(st):
    return [c for c in st.calls('POST') if c[2] == '/api/previews']


def rights_posts(st):
    return [c for c in st.calls('POST') if c[2] == '/api/rights']


# ------------------------------------------------------------------ D40 약관
def test_terms_not_ready_shows_wait_but_edit_and_preview_work(member, stub):
    """terms.ready=false: 발급 단추 대신 "약관 준비 중"(툴바·창), 편집·저장·미리보기는 그대로, 발급 요청 없음"""
    stub.terms = {'version': 'draft-1', 'rights_version': 'draft-1', 'required': False, 'ready': False}
    pg = member.page('?product=' + PID)
    assert pg.is_hidden('#issue') and pg.is_visible('#terms-wait') and pg.inner_text('#terms-wait') == '약관 준비 중'
    assert pg.is_visible('#preview-print')
    fill_field(pg, 'dream', 'WAIT')                                          # 편집 가능
    shot(pg, 'w9-terms-wait-toolbar')
    open_issue(pg, '#terms-wait')                                            # 안내 단추로 창을 열어 미리보기는 볼 수 있음
    assert pg.is_hidden('#iss-submit') and pg.is_visible('#iss-terms-wait')
    assert '약관 준비 중' in pg.inner_text('#iss-tier') and '미리보기는 계속' in pg.inner_text('#iss-tier')
    assert pg.inner_text('#iss-terms-ver') == '(준비 중)' and pg.is_disabled('#iss-agree')
    assert preview_ready(pg) == 'ready'
    shot(pg, 'w9-terms-wait-dialog')
    pg.wait_for_timeout(300)
    assert not job_posts(stub) and len(pv_posts(stub)) == 1
    # 서버가 확정판으로 바뀌면(창을 다시 열 때 /api/me) 단추가 돌아온다
    pg.click('#iss-close')
    stub.terms = dict(READY)
    open_issue(pg, '#terms-wait')
    assert pg.is_visible('#iss-submit') and pg.is_hidden('#iss-terms-wait') and pg.inner_text('#iss-terms-ver') == 'T-2027-01'
    pg.click('#iss-close')
    assert pg.is_visible('#issue') and pg.is_hidden('#terms-wait')
    assert not pg.errors


def test_terms_and_rights_version_from_server(member, stub):
    """서버 terms.version/rights_version을 config.js draft-0 대신 보낸다(발급 본문, POST /api/rights)"""
    stub.terms = dict(READY)
    pg = member.page('?product=' + PID)
    assert pg.is_visible('#issue') and pg.is_hidden('#terms-wait')
    pg.locator('#tpl-fields li[data-name="%s"] button.pick' % SLOT).click()
    pg.wait_for_selector('#dlg-rights[open]')
    assert 'R-2027-01' in pg.inner_text('#rights-ver')
    pg.check('#rights-check'); pg.click('#rights-yes')
    pg.wait_for_function("!document.getElementById('dlg-rights').open", timeout=5000)
    assert [x[3] for x in rights_posts(stub)] == [{'terms_version': 'R-2027-01'}]
    pg.set_input_files('#tpl-img', files=[{'name': 'a.png', 'mimeType': 'image/png', 'buffer': png_bytes(600, 900)}])
    pg.wait_for_function('window.__ds.getEdits().images.length === 1', timeout=8000)
    open_issue(pg)
    assert pg.inner_text('#iss-terms-ver') == 'T-2027-01'
    pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
    pg.wait_for_selector('#iss-job:not([hidden])')
    assert job_posts(stub)[-1][3]['terms_version'] == 'T-2027-01'
    assert not pg.errors


def test_old_server_keeps_config_terms(member, stub):
    """terms가 없는 옛 서버: 예전처럼 config.js의 판(draft-0)을 보내고 발급 단추도 그대로"""
    pg = member.page('?product=' + PID)
    assert pg.is_visible('#issue') and pg.is_hidden('#terms-wait')
    open_issue(pg)
    assert pg.inner_text('#iss-terms-ver') == 'draft-0'
    pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
    pg.wait_for_selector('#iss-job:not([hidden])')
    assert job_posts(stub)[-1][3]['terms_version'] == 'draft-0'
    assert not pg.errors


def test_terms_changed_409_reasks_then_resubmits(member, stub):
    """창을 연 뒤 서버 약관 판이 바뀜 -> 409 terms_changed -> 새 판을 보이고 동의를 다시 받음(자동 재전송 없음) -> 새 판으로 접수"""
    stub.terms = dict(READY)
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'T409')
    open_issue(pg)
    pg.check('#iss-agree'); preview_ready(pg)
    stub.terms = dict(READY, version='T-2027-02')
    pg.click('#iss-submit')
    pg.wait_for_function("document.getElementById('iss-terms-msg').textContent.includes('바뀌었습니다')", timeout=8000)
    assert [x[3]['terms_version'] for x in job_posts(stub)] == ['T-2027-01']
    assert pg.inner_text('#iss-terms-ver') == 'T-2027-02' and 'T-2027-02' in pg.inner_text('#iss-msg')
    assert not pg.is_checked('#iss-agree') and pg.is_disabled('#iss-submit')
    assert pg.get_attribute('#iss-terms-sec', 'class').split().count('changed') == 1
    shot(pg, 'w9-terms-changed')
    pg.wait_for_timeout(400)
    assert len(job_posts(stub)) == 1                                          # 회원이 다시 누르기 전에는 보내지 않음
    assert pv_state(pg) == 'ready'                                            # 미리보기는 같은 내용이라 그대로 씀
    pg.check('#iss-agree'); pg.check('#pv-ack-color')
    pg.click('#iss-submit')
    pg.wait_for_selector('#iss-job:not([hidden])')
    assert [x[3]['terms_version'] for x in job_posts(stub)] == ['T-2027-01', 'T-2027-02']
    assert len(pv_posts(stub)) == 1
    assert not pg.errors


def test_terms_changed_409_on_old_server_uses_new_version(member, stub):
    """terms를 주지 않는 서버가 409 terms_changed{terms_version}을 주면 그 판으로 다시 동의받아 보낸다"""
    stub.job_replies = [(409, {'error': '약관이 바뀌었습니다. 새 약관을 읽고 다시 동의해 주세요', 'code': 'terms_changed', 'terms_version': 'T-9'}, [])]
    pg = member.page('?product=' + PID)
    open_issue(pg)
    pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
    pg.wait_for_function("document.getElementById('iss-terms-msg').textContent.includes('바뀌었습니다')", timeout=8000)
    assert pg.inner_text('#iss-terms-ver') == 'T-9'
    pg.check('#iss-agree'); pg.check('#pv-ack-color'); pg.click('#iss-submit')
    pg.wait_for_selector('#iss-job:not([hidden])')
    assert [x[3]['terms_version'] for x in job_posts(stub)] == ['draft-0', 'T-9']
    assert not pg.errors


# ------------------------------------------------------------------ 미리보기 남은 수
def test_preview_day_left_shown_and_zero_disables(member, stub):
    stub.me = dict(stub.me, preview={'enabled': True, 'allowed': True, 'day_left': 3, 'day_limit': 10, 'day_used': 7})
    pg = member.page('?product=' + PID)
    open_issue(pg)
    assert '오늘 남은 미리보기 3회 / 하루 10회' in pg.inner_text('#pv-status') and pg.is_enabled('#pv-start')
    stub.preview_replies = [(202, {'id': 'PV-20261203-AAAAAAAAAAAA', 'status': 'queued', 'day_left': 2}, [])]
    preview_ready(pg)
    assert '오늘 남은 미리보기 2회 / 하루 10회' in pg.inner_text('#pv-status')
    pg.click('#iss-close')
    # 남은 수 0: 미리보기 단추를 끄고 안내(요청하지 않음). 이미 만든 같은 내용의 미리보기로는 만들 수 있음
    stub.me = dict(stub.me, preview={'enabled': True, 'allowed': True, 'day_left': 0, 'day_limit': 10, 'day_used': 10})
    n = len(pv_posts(stub))
    open_issue(pg, '#preview-print')
    pg.wait_for_timeout(300)
    t = pg.inner_text('#pv-status')
    assert pg.is_disabled('#pv-start') and len(pv_posts(stub)) == n
    assert '오늘 남은 미리보기 0회 / 하루 10회' in t
    pg.check('#pv-ack-color'); pg.check('#iss-agree')
    assert pg.is_enabled('#iss-submit')
    pg.click('#iss-close')
    fill_field(pg, 'dream', 'ZERO')                                          # 내용이 바뀌면 새 미리보기가 필요 -> 안내
    open_issue(pg)
    assert pv_state(pg) == 'stale' and pg.is_disabled('#pv-start') and pg.is_disabled('#iss-submit')
    pv0 = pg.inner_text('#pv-status')
    assert pg.is_disabled('#pv-start') and '모두 썼습니다' in pv0 and '내일 다시' in pv0
    shot(pg, 'w9-preview-day-zero')
    assert len(pv_posts(stub)) == n and not pg.errors


def test_preview_day_limit_429_disables_like_zero(member, stub):
    """429 preview_day_limit(회원 정보에 남은 수가 있을 때): 남은 수 0으로 보고 단추를 끔, 다시 시도 단추 없음"""
    stub.me = dict(stub.me, preview={'enabled': True, 'allowed': True, 'day_left': 1, 'day_limit': 10})
    pg = member.page('?product=' + PID)
    open_issue(pg)
    stub.preview_replies = [(429, {'error': '오늘 만들 수 있는 미리보기 수(10건)를 모두 썼습니다', 'code': 'preview_day_limit', 'limit': 10},
                             [('Retry-After', '40000')])]
    pg.click('#pv-start')
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'limited'", timeout=5000)
    t = pg.inner_text('#pv-status')
    assert '오늘 만들 수 있는 미리보기 수를 모두 썼습니다' in t and '무렵' in t and '오늘 남은 미리보기 0회 / 하루 10회' in t
    assert pg.is_disabled('#pv-start') and pg.locator('#pv-actions button').count() == 0
    assert not pg.errors


# ------------------------------------------------------------------ 429 재시도 화면
@pytest.mark.parametrize('bucket,expect', [
    ('pvip', '같은 인터넷 연결(사무실 등)에서 미리보기 요청이 몰려'),
    ('pv', '짧은 시간에 너무 자주 요청'),
    (None, '미리보기 요청이 너무 많습니다'),
])
def test_preview_rate_429_countdown_no_auto_retry(member, stub, bucket, expect):
    body = {'error': '미리보기 요청이 너무 잦습니다. 2초 뒤에 다시 시도하세요', 'code': 'rate_limited', 'retry_after': 2}
    if bucket:
        body['bucket'] = bucket
    pg = member.page('?product=' + PID)
    open_issue(pg)
    stub.preview_replies = [(429, body, [('Retry-After', '2')])]
    pg.click('#pv-start')
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'limited'", timeout=5000)
    t = pg.inner_text('#pv-status')
    assert expect in t and '초 뒤에 다시 시도할 수 있습니다' in t and '(429)' in t, t
    rb = pg.locator('#pv-actions button')
    assert rb.count() == 1 and rb.is_disabled() and '초 뒤 다시 시도' in rb.inner_text()
    assert pg.is_disabled('#pv-start')
    if bucket == 'pvip':
        shot(pg, 'w9-preview-429-pvip')
    pg.wait_for_function("(() => { const b = document.querySelector('#pv-actions button'); return b && !b.disabled; })()", timeout=5000)
    pg.wait_for_timeout(700)
    assert len(pv_posts(stub)) == 1                                           # 기다린 뒤에도 자동으로 보내지 않음
    assert pg.inner_text('#pv-actions button') == '다시 시도' and '이제 다시 시도할 수 있습니다' in pg.inner_text('#pv-status')
    assert pg.is_enabled('#pv-start')
    if bucket == 'pvip':
        shot(pg, 'w9-preview-429-after')
    pg.click('#pv-actions button')
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'ready'", timeout=8000)
    assert len(pv_posts(stub)) == 2 and not pg.errors


def test_preview_active_limit_429(member, stub):
    pg = member.page('?product=' + PID)
    open_issue(pg)
    stub.preview_replies = [(429, {'error': '만들고 있는 미리보기가 너무 많습니다 (2건). 끝난 뒤 다시 요청해 주세요', 'code': 'preview_active_limit'},
                             [('Retry-After', '1')])]
    pg.click('#pv-start')
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'limited'", timeout=5000)
    assert '만들고 있는 미리보기가 많습니다' in pg.inner_text('#pv-status')
    pg.wait_for_function("(() => { const b = document.querySelector('#pv-actions button'); return b && !b.disabled; })()", timeout=4000)
    assert len(pv_posts(stub)) == 1 and not pg.errors
