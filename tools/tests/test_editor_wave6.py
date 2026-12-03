"""wave6 편집기: A40 인쇄 결과 미리보기와 겹침 확인(D30), D31 편집 칸 제한(text_fields·template pending).
가짜 서버(test_editor_stub)의 미리보기 API는 작업 지시의 계약(POST /api/previews, GET /api/previews/<id>[/png],
POST /api/jobs의 preview_id·ack_overlaps)을 흉내 낸다. 실제 ds_queue.py와의 연동은 test_editor_real.py."""
import copy, json

import pytest

from test_editor_stub import Ctx, browser, stub, shot, fill_field, field_msg, preview_ready  # noqa: F401

PID = '30004063_2'
FAST = {'pollMs': 250, 'previewPollMs': 200}

OVERLAPS = [
    {'name': 'summer', 'reason': 'overlap', 'detail': '<b>겹침</b> 12%', 'box_px': [200, 10, 330, 60], 'box_mm': [1, 1, 2, 2],
     'other': 'dream', 'other_box_px': [280, 40, 420, 90], 'pct': 12.3},
    {'name': '<img src=x onerror="window.__xss=1">', 'reason': 'safe_margin', 'detail': '', 'box_px': [580, 0, 600, 30]},
    {'name': 'dream', 'reason': 'weird', 'detail': 'x'},          # 상자 없음, 모르는 사유
]


@pytest.fixture
def member(browser, stub):
    c = Ctx(browser, stub, login=True, config=FAST)
    yield c
    c.close()


def open_issue(pg):
    pg.click('#issue')
    pg.wait_for_selector('#dlg-issue[open]')
    pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1' || !document.getElementById('iss-stop').hidden", timeout=8000)


def pv_state(pg):
    return pg.get_attribute('#iss-pv', 'data-state')


def job_posts(stub):
    return [c for c in stub.calls('POST') if c[2] == '/api/jobs']


def pv_posts(stub):
    return [c for c in stub.calls('POST') if c[2] == '/api/previews']


# ------------------------------------------------------------------ A40
def test_preview_overlaps_drawn_and_two_acks(member, stub):
    """미리보기 요청 -> 진행 표시 -> 서버 그림 + 겹침 상자(칸 이름·사유는 글자 그대로) -> ①② 확인해야 만들기 -> preview_id·ack 전송"""
    stub.preview_script = [('queued', {'ahead': 1}), ('rendering', {}), ('rendering', {}), ('ready', {})]
    stub.preview_result = {'overlaps': OVERLAPS, 'blocking': True, 'warnings': ['글꼴 <i>대체</i>: summer']}
    pg = member.page('?product=' + PID)
    fill_field(pg, 'summer', 'SUMMR')
    open_issue(pg)
    assert pv_state(pg) == 'none' and '미리보기를 만들어 확인해야' in pg.inner_text('#pv-status')
    pg.check('#iss-agree')
    assert pg.is_disabled('#iss-submit') and pg.is_disabled('#pv-ack-color')
    pg.click('#pv-start')
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'waiting'", timeout=5000)
    assert pg.is_visible('#pv-prog') and pg.is_disabled('#pv-start')
    seen = set()
    for _ in range(60):
        seen.add(pg.inner_text('#pv-status').split(' · ')[0])
        if pv_state(pg) == 'ready':
            break
        pg.wait_for_timeout(50)
    assert pv_state(pg) == 'ready', pg.inner_text('#pv-status')
    assert {'미리보기 차례를 기다리는 중', '서버가 미리보기를 만드는 중'} <= seen, seen
    # 미리보기 요청 본문 = 발급과 같은 명세(크기·도련 포함), 발급 건수와 별개
    body = pv_posts(stub)[0][3]
    assert body['product_id'] == PID and body['size'] == {'w_mm': 254} and body['print'] == {'bleed_mm': 2, 'marks': False}
    assert body['edits']['texts'] == [{'name': 'summer', 'text': 'SUMMR'}] and not job_posts(stub)
    # 그림과 상자
    assert pg.evaluate("document.getElementById('pv-img').naturalWidth") == 600
    assert pg.get_attribute('#pv-img', 'src').endswith('/api/previews/%s/png' % pg.evaluate('window.__ds.preview().id'))
    boxes = pg.locator('#pv-boxes .pvbox')
    assert boxes.count() == 3                                  # 칸 상자 2 + 상대 칸(dream) 점선 1, 상자 없는 항목은 그리지 않음
    b1 = pg.locator('#pv-boxes .pvbox.r-overlap')
    assert b1.inner_text() == '1' and b1.get_attribute('data-name') == 'summer'
    st = b1.get_attribute('style')
    assert 'left: 33.3' in st and 'width: 21.6' in st and 'top: 10%' in st, st   # 200/600, 130/600, 10/100
    assert pg.locator('#pv-boxes .pvbox.other').count() == 1
    assert pg.locator('#pv-boxes .pvbox.r-safe_margin b').inner_text() == '2'
    items = pg.locator('#pv-overlaps li[data-name]')
    assert items.count() == 3
    t = pg.inner_text('#pv-overlaps')
    assert '"summer": 다른 글자와 겹칠 수 있음 (상대: "dream") — <b>겹침</b> 12%' in t
    assert '<img src=x onerror="window.__xss=1">' in t and '재단선 안쪽 안전 여백 밖' in t
    assert '"dream": 확인이 필요함' in t and '위치 정보 없음' in t
    assert '보류' in t                                          # blocking
    assert '글꼴 <i>대체</i>: summer' in pg.inner_text('#pv-warnings')
    assert pg.locator('#iss-pv img').count() == 1 and pg.locator('#iss-pv b:not(.pvbox b), #iss-pv i').count() == 0
    assert pg.evaluate('window.__xss') is None
    assert '3곳' in pg.inner_text('#pv-status')
    shot(pg, 'w6-preview-overlaps')
    # ②만으로는 안 되고 ①도 체크해야 만들기
    assert pg.is_visible('#pv-ack-overlap-row')
    assert '겹치거나 넘친' in pg.inner_text('#pv-ack-overlap-row') and '실제 인쇄 결과와 다를 수' in pg.inner_text('#pv-acks')
    assert '사용자 확정 필요' in pg.inner_text('#pv-acks')
    pg.check('#pv-ack-color')
    assert pg.is_disabled('#iss-submit')
    pg.check('#pv-ack-overlap')
    assert pg.is_enabled('#iss-submit')
    pg.click('#iss-submit')
    pg.wait_for_selector('#iss-job:not([hidden])')
    spec = job_posts(stub)[0][3]
    assert spec['preview_id'] == pg.evaluate('window.__ds.preview().id')
    assert spec['ack_overlaps'] is True and spec['ack_preview'] is True
    assert stub.pv_key(spec) == stub.pv_key(body)
    txt = pg.inner_text('#dlg-issue') if pg.is_visible('#dlg-issue') else ''
    assert '인쇄 적합' not in txt and '보증' not in txt
    assert not pg.errors


def test_preview_without_overlaps_needs_color_ack(member, stub):
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'NIGHT')
    open_issue(pg)
    pg.check('#iss-agree')
    assert preview_ready(pg) == 'ready'
    assert pg.is_hidden('#pv-ack-overlap-row') and pg.locator('#pv-boxes .pvbox').count() == 0
    assert '찾지 못했습니다' in pg.inner_text('#pv-status') and '직접 보고' in pg.inner_text('#pv-status')
    assert pg.is_enabled('#iss-submit')
    pg.uncheck('#pv-ack-color')
    assert pg.is_disabled('#iss-submit')
    pg.check('#pv-ack-color')
    shot(pg, 'w6-preview-clean')
    pg.click('#iss-submit')
    pg.wait_for_selector('#iss-job:not([hidden])')
    spec = job_posts(stub)[0][3]
    assert spec['preview_id'] and spec['ack_preview'] is True and 'ack_overlaps' not in spec
    assert not pg.errors


def test_preview_invalidated_by_changes(member, stub):
    """편집·크기·도련을 바꾸면 이전 미리보기는 '지금 내용과 다름' 표시, 확인란 풀림, 만들기 꺼짐"""
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'ONE')
    open_issue(pg)
    pg.check('#iss-agree'); preview_ready(pg)
    assert pg.is_enabled('#iss-submit')
    pg.select_option('#iss-bleed', '0')
    assert pv_state(pg) == 'stale' and pg.is_disabled('#iss-submit')
    assert pg.is_disabled('#pv-ack-color') and not pg.is_checked('#pv-ack-color')
    assert pg.is_visible('#pv-stale') and '다른 미리보기' in pg.inner_text('#pv-stale')
    pg.select_option('#iss-bleed', '2')                         # 되돌리면 같은 내용 -> 다시 유효(확인은 다시)
    assert pv_state(pg) == 'ready' and pg.is_disabled('#iss-submit') and pg.is_enabled('#pv-ack-color')
    pg.check('#pv-ack-color')
    assert pg.is_enabled('#iss-submit')
    pg.click('#iss-close')
    fill_field(pg, 'dream', 'TWO')                              # 창 밖에서 편집
    open_issue(pg)
    pg.check('#iss-agree')
    assert pv_state(pg) == 'stale' and '바뀌어' in pg.inner_text('#pv-status') and pg.is_disabled('#iss-submit')
    assert pg.inner_text('#pv-start') == '미리보기 다시 만들기'
    shot(pg, 'w6-preview-stale')
    n = len(pv_posts(stub))
    preview_ready(pg)
    assert len(pv_posts(stub)) == n + 1 and pv_posts(stub)[-1][3]['edits']['texts'] == [{'name': 'dream', 'text': 'TWO'}]
    assert pg.is_enabled('#iss-submit')
    # 미리보기 중에 내용이 바뀌면: 끝나도 '다름' + 새로 요청 가능
    stub.preview_script = [('rendering', {})] * 6 + [('ready', {})]
    pg.click('#pv-start')
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'waiting'")
    pg.select_option('#iss-bleed', '1')
    assert pg.is_enabled('#pv-start') and '요청한 뒤 내용이 바뀌었습니다' in pg.inner_text('#pv-status')
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'stale'", timeout=8000)
    assert pg.is_disabled('#iss-submit')
    assert not pg.errors


def test_preview_server_rejections_on_issue(member, stub):
    """발급 접수가 미리보기 문제로 거절되면(400 overlap_unconfirmed, 409 preview_mismatch) 미리보기로 돌아가는 화면"""
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'REJ')
    open_issue(pg)
    pg.check('#iss-agree'); preview_ready(pg)
    stub.job_replies = [(400, {'error': '미리보기에 표시된 글자 겹침·넘침을 확인했다는 체크가 필요합니다', 'code': 'overlap_unconfirmed'}, [])]
    pg.click('#iss-submit')
    pg.wait_for_selector('#iss-stop:not([hidden])')
    assert pg.inner_text('#stop-title') == '표시된 곳을 확인해야 만들 수 있습니다' and '① 확인란' in pg.inner_text('#stop-text')
    pg.locator('#stop-actions button', has_text='미리보기로 돌아가기').click()
    pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'")
    assert pv_state(pg) == 'ready' and not pg.is_checked('#pv-ack-color')     # 같은 미리보기, 확인은 다시
    assert pg.input_value('#iss-bleed') == '2'
    pg.check('#iss-agree'); pg.check('#pv-ack-color')
    stub.job_replies = [(409, {'error': '미리보기 뒤에 편집 내용이 바뀌었습니다', 'code': 'preview_mismatch'}, [])]
    n = len(pv_posts(stub))
    pg.click('#iss-submit')
    pg.wait_for_selector('#iss-stop:not([hidden])')
    assert pg.inner_text('#stop-title') == '미리보기를 다시 만들어 주세요' and '(409)' in pg.inner_text('#stop-text')
    shot(pg, 'w6-preview-mismatch')
    pg.locator('#stop-actions button', has_text='미리보기로 돌아가기').click()
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'ready'", timeout=8000)
    assert len(pv_posts(stub)) == n + 1                          # 돌아가면 바로 새 미리보기
    assert not pg.errors


def test_preview_failure_slow_limit_unsupported(browser, stub):
    c = Ctx(browser, stub, login=True, config=dict(FAST, previewSlowSec=1, previewTimeoutSec=3))
    try:
        pg = c.page('?product=' + PID)
        fill_field(pg, 'dream', 'F1')
        open_issue(pg)
        pg.check('#iss-agree')
        # 한도 초과(429)
        stub.preview_replies = [(429, {'error': '오늘 만들 수 있는 미리보기 수(50건)를 모두 썼습니다', 'code': 'preview_day_limit'}, [('Retry-After', '3600')])]
        pg.click('#pv-start')
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'limited'")
        t = pg.inner_text('#pv-status')
        assert '오늘 만들 수 있는 미리보기 수를 모두 썼습니다' in t and '(429)' in t and '무렵' in t
        assert pg.is_disabled('#iss-submit') and pg.is_disabled('#pv-ack-color')
        shot(pg, 'w6-preview-429')
        # 렌더 실패
        stub.preview_script = [('rendering', {}), ('failed', {'error': '렌더 실패 <script>x</script>'})]
        pg.locator('#pv-actions button', has_text='다시 시도').click()
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'failed'", timeout=5000)
        assert '<script>x</script>' in pg.inner_text('#pv-status') and pg.locator('#pv-actions button', has_text='다시 시도').count() == 1
        shot(pg, 'w6-preview-failed')
        # 그림을 못 받음
        stub.preview_script = None; stub.preview_png_fail = True
        pg.click('#pv-start')
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'failed'", timeout=5000)
        assert '그림을 불러오지 못했습니다' in pg.inner_text('#pv-status')
        stub.preview_png_fail = False
        # 지연 -> "오래 걸림"+새로 요청 -> 제한 시간 넘으면 멈춤
        stub.preview_script = [('rendering', {})]
        pg.click('#pv-start')
        pg.wait_for_function("document.getElementById('pv-status').textContent.includes('오래 걸리고')", timeout=5000)
        assert pg.locator('#pv-actions button', has_text='새로 요청하기').count() == 1
        shot(pg, 'w6-preview-slow')
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'timeout'", timeout=8000)
        assert '기다리기를 멈췄습니다' in pg.inner_text('#pv-status')
        n = len(stub.calls('GET', '/api/previews/'))
        pg.wait_for_timeout(700)
        assert len(stub.calls('GET', '/api/previews/')) == n           # 멈춘 뒤 조회 안 함
        # 창을 닫으면 조회 멈추고, 다시 열면 이어서
        stub.preview_script = [('rendering', {})] * 8 + [('ready', {})]
        pg.click('#pv-start')
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'waiting'")
        pg.click('#iss-close')
        n = len(stub.calls('GET', '/api/previews/'))
        pg.wait_for_timeout(600)
        assert len(stub.calls('GET', '/api/previews/')) <= n + 1
        open_issue(pg)
        pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'ready'", timeout=8000)
        assert not pg.errors
    finally:
        c.close()
    # 미리보기가 없는 옛 서버(404): ②만 확인하고 미리보기 없이 만든다(서버 자동 검사가 보류로 처리)
    stub.preview_api = False
    c = Ctx(browser, stub, login=True, config=FAST)
    try:
        pg = c.page('?product=' + PID)
        fill_field(pg, 'dream', 'OLD')
        open_issue(pg)
        pg.check('#iss-agree')
        assert preview_ready(pg) == 'unsupported'
        assert '지원하지 않습니다' in pg.inner_text('#pv-status') and pg.is_hidden('#pv-fig')
        shot(pg, 'w6-preview-unsupported')
        pg.click('#iss-submit')
        pg.wait_for_selector('#iss-job:not([hidden])')
        spec = job_posts(stub)[-1][3]
        assert 'preview_id' not in spec and 'ack_preview' not in spec and 'ack_overlaps' not in spec
        assert not pg.errors
    finally:
        c.close()


def test_preview_service_state_from_me(browser, stub):
    """me.preview.enabled=false면 요청 없이 '지원 안 함', allowed=false면 '등급', day_left 표시"""
    stub.me = dict(stub.me, preview={'enabled': False, 'allowed': True, 'day_left': 50})
    c = Ctx(browser, stub, login=True, config=FAST)
    try:
        pg = c.page('?product=' + PID)
        open_issue(pg)
        assert pv_state(pg) == 'unsupported' and pg.is_disabled('#pv-start') and pg.is_enabled('#pv-ack-color')
        pg.click('#iss-close')
        stub.me = dict(stub.me, preview={'enabled': True, 'allowed': False})
        open_issue(pg)
        assert pv_state(pg) == 'notallowed' and '회원 등급' in pg.inner_text('#pv-status')
        pg.click('#iss-close')
        stub.me = dict(stub.me, preview={'enabled': True, 'allowed': True, 'day_left': 7})
        open_issue(pg)
        assert pv_state(pg) == 'none' and '오늘 남은 미리보기 7회' in pg.inner_text('#pv-status')
        assert not pv_posts(stub)
        assert not pg.errors
    finally:
        c.close()


def test_toolbar_preview_button_opens_and_starts(member, stub):
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'TB')
    assert pg.is_visible('#preview-print') and pg.inner_text('#preview-print') == '인쇄 결과 미리보기'
    pg.click('#preview-print')
    pg.wait_for_selector('#dlg-issue[open]')
    pg.wait_for_function("document.getElementById('iss-pv').dataset.state === 'ready'", timeout=8000)
    assert len(pv_posts(stub)) == 1
    pg.click('#iss-close')
    pg.click('#preview-print')                                   # 같은 내용이면 다시 요청하지 않음
    pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'")
    pg.wait_for_timeout(300)
    assert len(pv_posts(stub)) == 1 and pv_state(pg) == 'ready'
    assert not pg.errors


def test_preview_needs_valid_form(member, stub):
    """넘치는 글자가 있거나 크기가 틀리면 미리보기를 요청하지 않음"""
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'DREAM DREAM DREAM DREAM DREAM DREAM')
    open_issue(pg)
    assert pg.is_disabled('#pv-start') and '넘치는 글자' in pg.inner_text('#pv-status')
    pg.click('#iss-close')
    fill_field(pg, 'dream', 'OK')
    open_issue(pg)
    pg.select_option('#iss-size', 'custom'); pg.fill('#iss-w', '1')
    assert pg.is_disabled('#pv-start') and '출력 크기' in pg.inner_text('#pv-status')
    assert not pv_posts(stub)


# ------------------------------------------------------------------ D31
def tpl_variant(stub, pid, **extra):
    t = copy.deepcopy(stub.templates['677252W'])
    t.update(product_id=pid, **extra)
    stub.templates[pid] = t
    stub.previews[pid] = stub.previews['677252W']
    return t


def obj_box(pg, name):
    return pg.evaluate("""(n) => { const o = window.__ds.canvas.getObjects().find(o => o.dsName === n && o.type === 'textbox');
        o.setCoords(); const r = o.getBoundingRect(); return {l: r.left, r: r.left + r.width, align: o.textAlign}; }""", name)


def test_text_fields_max_chars_and_align(member, stub):
    tpl_variant(stub, 'T6A', template='approved',
                text_fields={'텍스트 2': {'align': 'center', 'max_chars': 5}, '텍스트 3': {'align': 'right', 'max_chars': None},
                             '텍스트 4': {'align': 'bogus', 'max_chars': -3}})
    pg = member.page('?product=T6A')
    assert pg.evaluate('window.__ds.getMode()') == 'template'
    li = pg.locator('#tpl-fields li[data-name="텍스트 2"]')
    assert li.locator('.cnt').inner_text() == '7/5' or li.locator('.cnt').inner_text().endswith('/5')
    assert li.locator('.al').inner_text() == '가운데'
    assert pg.locator('#tpl-fields li[data-name="텍스트 3"] .al').inner_text() == '오른쪽'
    assert pg.locator('#tpl-fields li[data-name="텍스트 4"] .al').count() == 0          # 틀린 값은 무시
    assert pg.locator('#tpl-fields li[data-name="텍스트 4"] .cnt').inner_text().endswith('/200')
    c0, r0 = obj_box(pg, '텍스트 2'), obj_box(pg, '텍스트 3')
    # 글자 수 한도: 5자(줄바꿈 제외)까지만
    fill_field(pg, '텍스트 2', '가나다라마바사')
    assert pg.input_value('#tpl-fields li[data-name="텍스트 2"] input') == '가나다라마'
    assert '5자까지만' in field_msg(pg, '텍스트 2') and '이 칸의 글자 수 한도' in field_msg(pg, '텍스트 2')
    assert li.locator('.cnt').inner_text() == '5/5'
    assert {'name': '텍스트 2', 'text': '가나다라마'} in pg.evaluate('window.__ds.getEdits()')['texts']
    # 정렬: 가운데 칸은 가운데가, 오른쪽 칸은 오른쪽 끝이 그대로(짧아져도)
    fill_field(pg, '텍스트 2', '가')
    c1 = obj_box(pg, '텍스트 2')
    assert abs((c1['l'] + c1['r']) / 2 - (c0['l'] + c0['r']) / 2) < 3 and c1['r'] - c1['l'] < (c0['r'] - c0['l']) / 2
    assert c1['align'] == 'center'
    fill_field(pg, '텍스트 3', 'CAFE')
    r1 = obj_box(pg, '텍스트 3')
    assert abs(r1['r'] - r0['r']) < 3 and r1['l'] > r0['l'] + 50
    # 길어져서 줄여 넣을 때도 오른쪽 끝 유지
    fill_field(pg, '텍스트 3', 'COFFEE CAFE 12')
    r2 = obj_box(pg, '텍스트 3')
    assert abs(r2['r'] - r0['r']) < 3 and '줄여 넣습니다' in field_msg(pg, '텍스트 3')
    shot(pg, 'w6-fields-limits')
    assert not pg.errors


def test_template_pending_or_no_fields_is_closed(member, stub):
    tpl_variant(stub, 'T6P', template='pending')                 # 편집 칸 목록이 와도 pending이면 열지 않음
    pg = member.page('?product=T6P')
    assert pg.evaluate('window.__ds.getMode()') == 'template'
    assert pg.locator('#tpl-fields input, #tpl-fields textarea, #tpl-fields button').count() == 0
    assert '준비 중' in pg.inner_text('#tpl-fields') and '준비 중' in pg.inner_text('#notice')
    for b in ('#issue', '#preview-print', '#save-spec'):
        assert pg.is_disabled(b), b
    assert pg.evaluate('window.__ds.getEdits()') == {'texts': [], 'images': []}
    pg.evaluate("document.getElementById('issue').disabled = false"); pg.click('#issue')   # 단추를 억지로 켜도 창은 안내만
    pg.wait_for_selector('#iss-stop:not([hidden])')
    assert '준비 중' in pg.inner_text('#stop-title')
    pg.click('#iss-close')
    shot(pg, 'w6-pending')
    assert not [c for c in stub.calls('POST') if c[2] in ('/api/jobs', '/api/previews')]
    # 승인됐지만 칸이 하나도 없음 -> 같은 안내
    tpl_variant(stub, 'T6N', template='approved', editable={'texts': [], 'images': []})
    p2 = member.page('?product=T6N')
    assert '준비 중' in p2.inner_text('#tpl-fields') and p2.is_disabled('#issue')
    # 다른(열린) 템플릿으로 바꾸면 단추가 다시 켜짐
    p2.goto(stub.url + 'index.html?product=' + PID)
    p2.wait_for_function("document.body.dataset.ready === '1'")
    p2.wait_for_timeout(300)
    assert p2.is_enabled('#issue') and p2.is_enabled('#preview-print') and '준비 중' not in (p2.inner_text('#notice') if p2.is_visible('#notice') else '')
    assert not pg.errors and not p2.errors
