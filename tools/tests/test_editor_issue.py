"""편집기 그림 칸 업로드(PLAN A27)와 발급 화면(PLAN A28) — 가짜 서버(test_editor_stub)로 시험.
실제 ds_queue.py에 붙인 시험은 test_editor_real.py에 있다."""
import io, json, os, re, sys

import pytest

from test_editor_stub import Ctx, browser, stub, shot, png_bytes, fill_field, wait_state, preview_ready  # noqa: F401

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import ds_spec  # noqa: E402

PID = '30004063_2'
SLOT = 'Layer 4'
FAST = {'pollMs': 250}


@pytest.fixture
def member(browser, stub):
    c = Ctx(browser, stub, login=True, config=FAST)
    yield c
    c.close()


def jpeg_bytes(w, h, color=(30, 120, 200)):
    from PIL import Image
    b = io.BytesIO()
    Image.new('RGB', (w, h), color).save(b, 'JPEG', quality=80)
    return b.getvalue()


def broken_png():
    """머리(IHDR)는 정상이라 편집기 사전 검사는 통과하고, 서버 디코딩에서 실패하는 PNG"""
    good = png_bytes(300, 300, (10, 200, 10))
    return good[:60] + b'\x00' * 200


def slot_li(pg):
    return pg.locator('#tpl-fields li[data-name="%s"]' % SLOT)


def slot_msg(pg):
    return slot_li(pg).locator('.msg:not(.ppi)').inner_text()


def pick(pg, name, mime, data, rights=True):
    """그림 바꾸기 단추 -> (처음이면 권리 확인) -> 파일 고르기"""
    slot_li(pg).locator('button.pick').click()
    if rights:
        pg.wait_for_selector('#dlg-rights[open]', timeout=3000)
        assert pg.is_disabled('#rights-yes')
        pg.check('#rights-check')
        pg.click('#rights-yes')
        pg.wait_for_function("!document.getElementById('dlg-rights').open", timeout=5000)   # 서버 기록(POST /api/rights) 뒤에 파일 고르기
    pg.set_input_files('#tpl-img', files=[{'name': name, 'mimeType': mime, 'buffer': data}])


def wait_uploaded(pg, n_before=0):
    pg.wait_for_function('(n) => window.__ds.getEdits().images.length > n', arg=n_before, timeout=8000)
    pg.wait_for_timeout(200)


def asset_posts(st):
    return [c for c in st.calls('POST') if c[2] == '/api/assets']


# ------------------------------------------------------------------ A27
def test_upload_image_slot(member, stub):
    pg = member.page('?product=' + PID)
    assert pg.evaluate('window.__ds.getMode()') == 'template'
    # 처음: 권리 확인 창. 취소하면 파일 고르기 없음, 업로드 없음
    slot_li(pg).locator('button.pick').click()
    pg.wait_for_selector('#dlg-rights[open]')
    shot(pg, 'up-rights')
    pg.click('#rights-no')
    assert not pg.evaluate("document.getElementById('dlg-rights').open")
    # 위조 확장자(.png 이름에 GIF 내용) -> 브라우저에서 거부, 서버로 안 보냄
    gif = b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;'
    pick(pg, 'photo.png', 'image/png', gif)
    pg.wait_for_timeout(500)
    assert 'PNG' in slot_msg(pg) and 'err' in slot_li(pg).locator('.msg:not(.ppi)').get_attribute('class')
    assert asset_posts(stub) == []
    # HTML을 그림인 척 -> 거부
    pick(pg, 'x.jpg', 'image/jpeg', b'<html><script>alert(1)</script></html>', rights=False)
    pg.wait_for_timeout(400)
    assert 'JPG' in slot_msg(pg) and asset_posts(stub) == []
    # 20MB 넘는 파일 -> 읽기 전에 거부
    big = png_bytes(10, 10)[:33] + b'\x00' * 20_000_100
    pick(pg, 'big.png', 'image/png', big, rights=False)
    pg.wait_for_timeout(400)
    assert '20MB' in slot_msg(pg) and asset_posts(stub) == []
    # 화소 수 초과(머리 정보만 큼) -> 거부
    huge = bytearray(png_bytes(10, 10)); huge[16:20] = (12000).to_bytes(4, 'big'); huge[20:24] = (12000).to_bytes(4, 'big')
    pick(pg, 'huge.png', 'image/png', bytes(huge), rights=False)
    pg.wait_for_timeout(400)
    assert '너무 큽니다' in slot_msg(pg) and asset_posts(stub) == []
    # 깨진 파일(머리는 정상) -> 서버가 거부, 사유가 한국어로 글자 그대로(HTML 해석 안 함)
    pick(pg, 'broken.png', 'image/png', broken_png(), rights=False)
    pg.wait_for_function("document.querySelector('#tpl-fields li[data-name=\"Layer 4\"] .msg.err')", timeout=5000)
    m = slot_msg(pg)
    assert '서버가 그림을 받지 않았습니다' in m and '손상' in m and '<b>확인</b>' in m and '(400)' in m
    assert slot_li(pg).locator('.msg b').count() == 0
    assert len(asset_posts(stub)) == 1
    assert pg.evaluate('window.__ds.getEdits()')['images'] == []
    shot(pg, 'up-rejected')

    # 정상 JPEG(작음): 업로드 진행 표시 -> asset_id 연결, 미리보기 주소로 표시, 해상도 경고
    stub.upload_delay = 1.2
    pick(pg, 'small.jpg', 'image/jpeg', jpeg_bytes(300, 200), rights=False)
    pg.wait_for_function("!document.querySelector('#tpl-fields li[data-name=\"Layer 4\"] progress.up').hidden", timeout=3000)
    assert '확인하는 중' in slot_msg(pg) or '올리는 중' in slot_msg(pg)
    shot(pg, 'up-progress')
    wait_uploaded(pg)
    stub.upload_delay = 0
    assert slot_li(pg).locator('progress.up').is_hidden()
    imgs = pg.evaluate('window.__ds.getEdits()')['images']
    aid = imgs[0]['asset_id']
    assert imgs == [{'name': SLOT, 'asset_id': aid}] and re.fullmatch(r'A[0-9A-F]{24}', aid)
    src = pg.evaluate("window.__ds.canvas.getObjects().find(o => o.dsName === 'Layer 4').getSrc()")
    assert src.endswith('/api/assets/%s/preview' % aid)
    assert '300×200px' in slot_msg(pg)
    ppi = slot_li(pg).locator('.ppi')
    assert '해상도가 낮습니다' in ppi.inner_text() and '150' in ppi.inner_text() and 'warn' in ppi.get_attribute('class')
    assert [i['code'] for i in pg.evaluate('window.__ds.getEditIssues()')] == ['low_ppi']
    shot(pg, 'up-low-ppi')
    # 명세·저장 문서·브라우저 사본·서버 저장 본문 어디에도 data: 주소 없음
    spec = pg.evaluate('window.__ds.getSpec()')
    assert spec['edits']['images'] == imgs
    ds_spec.validate(spec, {PID: {'trim_mm': [254.0, 42.4], 'editable': {'texts': ['summer', 'dream'], 'images': [SLOT]}}})
    doc = pg.evaluate('window.__ds.getDoc()')
    assert 'data:' not in json.dumps(doc) and doc['edits']['images'] == imgs
    assert 'data:' not in pg.evaluate("localStorage.getItem('ds-editor-v2')")
    pg.evaluate('window.__ds.flushSave()'); wait_state(pg, 'saved', 8000)
    body = stub.saves()[-1][3]
    assert body['doc']['edits']['images'] == imgs and 'data:' not in json.dumps(body)

    # 큰 PNG로 바꾸면 경고가 사라짐. 권리 확인은 다시 묻지 않음
    pick(pg, 'big.png', 'image/png', png_bytes(2400, 3600, (200, 120, 40)), rights=False)
    pg.wait_for_function("window.__ds.getEdits().images[0] && window.__ds.getEdits().images[0].asset_id !== %s" % json.dumps(aid), timeout=8000)
    pg.wait_for_timeout(200)
    aid2 = pg.evaluate('window.__ds.getEdits()')['images'][0]['asset_id']
    assert 'warn' not in slot_li(pg).locator('.ppi').get_attribute('class') and 'ppi' in slot_li(pg).locator('.ppi').inner_text()
    assert pg.evaluate('window.__ds.getEditIssues()') == []
    # 실행 취소 -> 앞 그림, 다시 -> 큰 그림
    pg.click('#undo'); pg.wait_for_timeout(600)
    assert pg.evaluate('window.__ds.getEdits()')['images'][0]['asset_id'] == aid
    assert '해상도가 낮습니다' in slot_li(pg).locator('.ppi').inner_text()
    pg.click('#redo'); pg.wait_for_timeout(600)
    assert pg.evaluate('window.__ds.getEdits()')['images'][0]['asset_id'] == aid2
    # 원래대로
    slot_li(pg).locator('button', has_text='원래대로').click(); pg.wait_for_timeout(300)
    assert pg.evaluate('window.__ds.getEdits()')['images'] == [] and slot_li(pg).locator('.ppi').is_hidden()
    pg.click('#undo'); pg.wait_for_timeout(600)
    pg.evaluate('window.__ds.flushSave()'); wait_state(pg, 'saved', 8000)
    did = pg.evaluate('window.__ds.server().designId')
    assert not pg.errors

    # 다시 열기: 저장된 디자인의 그림을 미리보기 주소로 다시 그리고, 그림 정보를 받아 해상도를 다시 계산. 권리 확인 기억
    pg2 = member.page('?design=' + did)
    assert pg2.evaluate('window.__ds.getEdits()')['images'] == [{'name': SLOT, 'asset_id': aid2}]
    pg2.wait_for_function("document.querySelector('#tpl-fields li[data-name=\"Layer 4\"] .ppi').textContent.includes('ppi')", timeout=5000)
    assert any(c[2] == '/api/assets/' + aid2 for c in stub.calls('GET'))
    slot_li(pg2).locator('button.pick').click(); pg2.wait_for_timeout(300)
    assert not pg2.evaluate("document.getElementById('dlg-rights').open")
    assert not pg2.errors


def test_free_mode_image_stays_local(browser, stub):
    """자유 모드의 그림 넣기: 비로그인은 브라우저 안에서만(업로드 없음). 로그인 회원은 A41(test_editor_wave5.py)"""
    c = Ctx(browser, stub, login=False, config=FAST)
    try:
        pg = c.page()
        assert pg.evaluate('window.__ds.getMode()') == 'free'
        pg.set_input_files('#img-file', files=[{'name': 'a.png', 'mimeType': 'image/png', 'buffer': png_bytes(120, 80)}])
        pg.wait_for_timeout(1200)
        assert pg.evaluate("window.__ds.canvas.getObjects().some(o => o.type === 'image' && o.getSrc().startsWith('data:'))")
        assert asset_posts(stub) == [] and stub.calls() == []
        assert not pg.is_visible('#issue')
    finally:
        c.close()


# ------------------------------------------------------------------ A28
def open_issue(pg):
    pg.click('#issue')
    pg.wait_for_selector('#dlg-issue[open]')
    pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1' || !document.getElementById('iss-stop').hidden", timeout=8000)


def test_issue_flow(member, stub):
    pg = member.page('?product=' + PID)
    fill_field(pg, 'summer', '<i>')
    pick(pg, 'p.png', 'image/png', png_bytes(300, 200))
    wait_uploaded(pg)
    aid = pg.evaluate('window.__ds.getEdits()')['images'][0]['asset_id']
    n_saves = len(stub.saves())
    assert pg.evaluate('window.__ds.server().dirty') is True
    # 저장 전 변경이 있으면 먼저 저장하고 창을 연다
    open_issue(pg)
    assert len(stub.saves()) > n_saves and pg.evaluate('window.__ds.server().dirty') is False
    t_save = stub.saves()[-1][0]
    did = pg.evaluate('window.__ds.server().designId')
    # 요약: 바꾼 글자·그림, 낮은 해상도 경고 / 남은 건수 / 약관 자리 표시
    summ = pg.inner_text('#iss-summary')
    assert 'summer' in summ and '<i>' in summ and SLOT in summ and '300×200px' in summ and 'ppi' in summ
    assert pg.locator('#iss-summary img').count() == 0
    assert '이번 달 남은 발급 29건' in pg.inner_text('#iss-quota') and '오늘 남은 발급 9건' in pg.inner_text('#iss-quota')
    terms = pg.inner_text('#iss-terms')
    assert '자리 표시' in terms and '사용자 확정 필요' in pg.inner_text('#dlg-issue')
    assert pg.inner_text('#iss-terms-ver') == 'draft-0'
    notes = pg.inner_text('#iss-notes')
    assert '다르게 보일 수' in notes and '인쇄소' in notes and '대체 글꼴' in notes
    assert '인쇄 적합' not in pg.inner_text('#dlg-issue')
    # 크기: 규격 목록 + 직접 입력(세로 자동), 도련 상품 기본값(2mm) 선택, 재단선
    opts = pg.eval_on_selector_all('#iss-size option', 'els => els.map(e => e.value)')
    assert opts == ['254', '1000', 'custom']
    assert pg.input_value('#iss-size') == '254'
    assert pg.eval_on_selector_all('#iss-bleed option', 'els => els.map(e => e.value)') == ['0', '1', '2', '3']
    assert pg.input_value('#iss-bleed') == '2'
    assert pg.is_disabled('#iss-submit')          # 약관 동의 전
    shot(pg, 'iss-form')
    pg.check('#iss-agree')
    assert pg.is_disabled('#iss-submit')          # 미리보기 확인 전 (A40)
    preview_ready(pg)
    assert pg.is_enabled('#iss-submit')
    # 큰 규격을 고르면 그림 해상도를 다시 계산(더 낮아짐)
    p1 = pg.evaluate("window.__ds.slotPpi('Layer 4')")
    pg.select_option('#iss-size', '1000')
    p2 = pg.evaluate("window.__ds.slotPpi('Layer 4')")
    assert abs(p2 - p1 * 254 / 1000) < 0.01
    assert '1000mm 기준' in slot_li(pg).locator('.ppi').inner_text()
    # 직접 입력: 범위 밖이면 단추 꺼짐, 세로 자동
    pg.select_option('#iss-size', 'custom')
    pg.fill('#iss-w', '10')
    assert '25.4~5080' in pg.inner_text('#iss-size-msg') and pg.is_disabled('#iss-submit')
    pg.fill('#iss-w', '5000')                    # 도련 2mm 양쪽까지 넣으면 5004mm > PDF 한 장 한도
    assert '한 장의 PDF' in pg.inner_text('#iss-size-msg') and pg.is_disabled('#iss-submit')
    pg.fill('#iss-w', '4990')
    assert pg.is_disabled('#iss-submit')          # 크기가 바뀌어 미리보기가 지금 내용과 다름
    assert pg.get_attribute('#iss-pv', 'data-state') == 'stale' and '다시 만들어' in pg.inner_text('#pv-status')
    preview_ready(pg)
    assert pg.is_enabled('#iss-submit')
    pg.check('#iss-marks')                       # 재단선 여백까지 넣으면 PDF 한 장 한도(5000mm) 넘음
    assert '한 장의 PDF' in pg.inner_text('#iss-size-msg') and pg.is_disabled('#iss-submit')
    pg.uncheck('#iss-marks')
    pg.select_option('#iss-bleed', '0')
    pg.fill('#iss-w', '508')
    assert pg.inner_text('#iss-hout') == '84.8' and pg.is_disabled('#iss-submit')
    pg.select_option('#iss-bleed', '3'); pg.check('#iss-marks')
    preview_ready(pg)
    assert pg.is_enabled('#iss-submit')
    shot(pg, 'iss-form-custom')
    pg.click('#iss-submit')
    # 진행: 대기(앞에 2건) -> 대기(앞에 1건) -> 만드는 중 -> 완료
    pg.wait_for_selector('#iss-job:not([hidden])')
    seen = set()
    for _ in range(60):
        seen.add(pg.inner_text('#job-state'))
        if pg.inner_text('#job-state') == '완료':
            break
        pg.wait_for_timeout(100)
    assert {'대기 중 (앞에 2건)', '대기 중 (앞에 1건)', '만드는 중', '완료'} <= seen, seen
    posts = [c for c in stub.calls('POST') if c[2] == '/api/jobs']
    assert len(posts) == 1 and posts[0][0] > t_save
    spec = dict(posts[0][3])
    pv_id = spec.pop('preview_id')
    assert spec.pop('ack_preview') is True and 'ack_overlaps' not in spec      # 겹침 없는 미리보기: ②만
    assert pv_id in stub.pvs and stub.pv_key(stub.pvs[pv_id]['spec']) == stub.pv_key(spec)    # 마지막 미리보기와 같은 내용
    assert spec == {'spec_version': 1, 'product_id': PID, 'design_id': did, 'size': {'w_mm': 508},
                    'edits': {'texts': [{'name': 'summer', 'text': '<i>'}], 'images': [{'name': SLOT, 'asset_id': aid}]},
                    'print': {'bleed_mm': 3, 'marks': True}, 'terms_version': 'draft-0'}
    norm = ds_spec.validate(spec, {PID: {'trim_mm': [254.0, 42.4], 'editable': {'texts': ['summer', 'dream'], 'images': [SLOT]}}})
    assert norm['size'] == {'w_mm': 508} and norm['print'] == {'bleed_mm': 3, 'marks': True}
    jid = pg.inner_text('#job-id')
    assert re.fullmatch(r'DS-20261203-[0-9A-F]{12}', jid)
    link = pg.locator('#job-actions a', has_text='다운로드 화면 열기')
    href = link.get_attribute('href')
    assert re.fullmatch(r'/d/[A-Za-z0-9_.-]+', href) and link.get_attribute('target') == '_blank' and 'noopener' in link.get_attribute('rel')
    assert '2026-12-10' in pg.inner_text('#job-detail') and '0/5' in pg.inner_text('#job-detail') and '단추를 눌러야' in pg.inner_text('#job-detail')
    shot(pg, 'iss-ready')
    # 완료 뒤 조회 멈춤
    n = len([c for c in stub.calls('GET') if c[2].startswith('/api/jobs/')])
    pg.wait_for_timeout(800)
    assert len([c for c in stub.calls('GET') if c[2].startswith('/api/jobs/')]) == n
    # 창을 닫았다가 내 작업함에서 이어 보기 (새 창에서도)
    pg.click('#iss-close')
    pg2 = member.page('?design=' + did)
    pg2.click('#my-jobs')
    row = pg2.locator('#jobs-list li[data-id="%s"]' % jid)
    row.wait_for()
    pg2.wait_for_function("(id) => document.querySelector('#jobs-list li[data-id=\"' + id + '\"]').dataset.status", arg=jid)
    assert '완료' in row.inner_text()
    shot(pg2, 'iss-jobs')
    row.locator('button', has_text='보기').click()
    pg2.wait_for_function("document.getElementById('job-state').textContent === '완료'")
    assert not pg.errors and not pg2.errors


def test_issue_progress_resumes_after_close(member, stub):
    """처리 중에 창을 닫으면 조회를 멈추고, 내 작업함에서 다시 열면 이어서 갱신"""
    stub.job_script = [('queued', {'ahead': 3})] * 6 + [('rendering', {})] * 4 + [('ready', {})]
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'NIGHT')
    open_issue(pg)
    pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
    pg.wait_for_function("document.getElementById('job-state').textContent.startsWith('대기 중 (앞에 3건)')")
    pg.click('#iss-close')
    n = len(stub.calls('GET', '/api/jobs/'))
    pg.wait_for_timeout(1000)
    assert len(stub.calls('GET', '/api/jobs/')) == n              # 닫으면 조회 안 함
    pg.click('#my-jobs')
    pg.locator('#jobs-list li button', has_text='보기').first.click()
    pg.wait_for_function("document.getElementById('job-state').textContent === '완료'", timeout=10000)
    assert not pg.errors


def test_issue_states_failed_hold_expired(member, stub):
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'X1')

    def run(script, wait_text):
        stub.job_script = script
        open_issue(pg)
        pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
        pg.wait_for_function('(t) => document.getElementById("job-state").textContent === t', arg=wait_text, timeout=8000)

    run([('rendering', {}), ('failed', {'error': '원본 파일을 열지 못했습니다 <script>x</script>'})], '만들지 못했습니다')
    d = pg.inner_text('#job-detail')
    assert '<script>x</script>' in d and '세지 않습니다' in d and '발급번호' in d
    assert pg.locator('#job-actions button', has_text='다시 만들기').count() == 1
    assert pg.get_attribute('#job-steps', 'data-status') == 'failed'
    shot(pg, 'iss-failed')
    pg.click('#iss-close')
    fill_field(pg, 'dream', 'X2')
    run([('hold', {'error': '검사 결과 확인 필요: 잉크 총량'})], '보류되었습니다')
    assert '잉크 총량' in pg.inner_text('#job-detail') and '문의' in pg.inner_text('#job-detail')
    shot(pg, 'iss-hold')
    pg.click('#iss-close')
    # 기간 지남 -> 재발급 요청 -> 재발급 준비 중 -> 완료(-R1)
    fill_field(pg, 'dream', 'X3')
    run([('expired', {'reissue_left': 2})], '받을 수 있는 기간이 지났습니다')
    assert '무료 재발급이 2회' in pg.inner_text('#job-detail')
    shot(pg, 'iss-expired')
    pg.locator('#job-actions button', has_text='재발급 요청').click()
    pg.wait_for_function("document.getElementById('job-state').textContent === '완료'", timeout=8000)
    assert pg.inner_text('#job-id').endswith('-R1')
    assert [c for c in stub.calls('POST') if c[2].endswith('/reissue')]
    pg.click('#iss-close')
    # 받기 횟수를 다 씀 + 무료 재발급 없음 -> 새로 만들기 안내
    fill_field(pg, 'dream', 'X4')
    run([('downloaded', {'downloads': 5, 'reissue_left': 0})], '받기 횟수를 모두 썼습니다')
    assert '새로 만들면 발급 1건' in pg.inner_text('#job-detail')
    pg.locator('#job-actions button', has_text='새로 만들기').click()
    pg.wait_for_selector('#iss-form:not([hidden])')
    assert not pg.errors


def test_issue_error_screens(member, stub):
    """한도(429)·등급(403)·재확인(401 tier_recheck)·중복(200)·그림 발급 닫힘·서버 오류 화면"""
    pg = member.page('?product=' + PID)
    fill_field(pg, 'dream', 'ERR')
    pick(pg, 'p.png', 'image/png', png_bytes(900, 1400))
    wait_uploaded(pg)
    cases = [
        ((429, {'error': '이번 달 발급 한도(30건)를 모두 썼습니다', 'code': 'month_limit', 'limit': 30, 'used': 30}, [('Retry-After', '86400')]),
         '이번 달 발급 한도를 모두 썼습니다', '다시 만들 수 있는 때'),
        ((429, {'error': '오늘 발급 한도(10건)를 모두 썼습니다', 'code': 'day_limit'}, [('Retry-After', '3600')]), '오늘 발급 한도를 모두 썼습니다', '무렵'),
        ((429, {'error': '처리 중인 작업이 너무 많습니다 (5건)', 'code': 'active_limit'}, []), '처리 중인 작업이 많습니다', '앞의 작업'),
        ((429, {'error': '발급 요청이 너무 잦습니다. 30초 뒤에 다시 시도하세요', 'code': 'rate_limited'}, [('Retry-After', '30')]), '요청이 너무 잦습니다', '30초 뒤'),
        ((403, {'error': '인쇄용 PDF 발급은 프리미엄·골드 회원 전용입니다', 'code': 'tier_forbidden'}, []), '이 회원 등급으로는 인쇄 파일을 만들 수 없습니다', '프리미엄·골드'),
        ((401, {'error': '회원 등급을 다시 확인해야 합니다. 위즈홈을 거쳐 다시 들어와 주세요', 'code': 'tier_recheck',
                'recheck_url': 'https://wizhome.example/ds/recheck?next=/editor'}, []), '회원 등급을 다시 확인해야 합니다', '위즈홈'),
        ((400, {'error': '그림 바꾸기 발급은 아직 열리지 않았습니다', 'code': 'image_edits_closed'}, []), '그림을 바꾼 인쇄 파일은 아직 만들 수 없습니다', '원래대로'),
        ((404, {'error': '그림을 찾을 수 없습니다', 'code': 'asset_not_found'}, []), '올린 그림을 서버에서 찾을 수 없습니다', '다시 올린'),
        ((400, {'error': '편집할 수 없는 그림 칸이 있습니다'}, []), '요청을 받지 않았습니다', '편집할 수 없는'),
        ((503, {'error': '잠시 후'}, []), '접수하지 못했습니다', '서버에 문제'),
    ]
    for reply, title, text in cases:
        stub.job_replies = [reply]
        open_issue(pg)
        pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
        pg.wait_for_selector('#iss-stop:not([hidden])', timeout=5000)
        assert pg.inner_text('#stop-title') == title, (reply, pg.inner_text('#stop-title'))
        assert text in pg.inner_text('#stop-text'), (reply, pg.inner_text('#stop-text'))
        code = reply[1].get('code') or str(reply[0])
        shot(pg, 'iss-err-' + code)
        if code == 'tier_recheck':
            a = pg.locator('#stop-actions a', has_text='등급 다시 확인하기')
            assert a.get_attribute('href') == 'https://wizhome.example/ds/recheck?next=/editor'
            assert pg.evaluate('window.__ds.server().on') is True          # 로그인 자체는 유지
        if code == 'image_edits_closed':
            assert '서버 설정상' in slot_msg(pg)
            pg.locator('#stop-actions button', has_text='원래대로').click()
            pg.wait_for_selector('#iss-form:not([hidden])')
            pg.wait_for_function("document.getElementById('iss-form').dataset.ready === '1'")
            assert pg.evaluate('window.__ds.getEdits()')['images'] == []
            assert pg.evaluate('window.__ds.getEdits()')['texts'] == [{'name': 'dream', 'text': 'ERR'}]
            pg.click('#iss-close')
            pick(pg, 'p.png', 'image/png', png_bytes(900, 1400), rights=False)
            wait_uploaded(pg)
            continue
        if code == '503':
            stub.job_replies = []
            pg.locator('#stop-actions button', has_text='다시 시도').click()
            pg.wait_for_selector('#iss-job:not([hidden])')
            pg.click('#iss-close')
            continue
        pg.click('#iss-close')
    # 위험한 recheck_url(자바스크립트·다른 형식)은 링크로 만들지 않음
    stub.job_replies = [(401, {'error': '재확인', 'code': 'tier_recheck', 'recheck_url': 'javascript:alert(1)'}, [])]
    open_issue(pg); pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
    pg.wait_for_selector('#iss-stop:not([hidden])')
    assert pg.locator('#stop-actions a').count() == 0
    pg.click('#iss-close')
    # 중복 접수(200 duplicate) -> 기존 작업을 보여 줌
    stub.jobs['DS-20261203-00000000BEEF'] = {'spec': {}, 'script': [('rendering', {})], 'i': 0, 'reissue': 0}
    stub.job_replies = [(200, {'id': 'DS-20261203-00000000BEEF', 'status': 'rendering', 'duplicate': True}, [])]
    open_issue(pg); pg.check('#iss-agree'); preview_ready(pg); pg.click('#iss-submit')
    pg.wait_for_function("document.getElementById('job-state').textContent === '만드는 중'")
    assert '이미 요청한 작업' in pg.inner_text('#job-note') and pg.inner_text('#job-id') == 'DS-20261203-00000000BEEF'
    shot(pg, 'iss-duplicate')
    pg.click('#iss-close')
    assert not pg.errors


def test_issue_gate_tier_quota_login(browser, stub):
    """등급이 안 되면 단추 대신 안내, 한도 0이면 단추 꺼짐, 비로그인은 로그인 안내"""
    stub.me = dict(stub.me, tier='standard', can_issue=False, quota=None)
    c = Ctx(browser, stub, login=True, config=FAST)
    try:
        pg = c.page('?product=' + PID)
        open_issue(pg)
        assert pg.is_hidden('#iss-submit') and '만들 수 없습니다' in pg.inner_text('#iss-tier') and 'standard' in pg.inner_text('#iss-tier')
        shot(pg, 'iss-tier-none')
        pg.click('#iss-close')
        stub.me = dict(stub.me, tier='premium', can_issue=True,
                       quota={'month_limit': 30, 'month_used': 30, 'month_left': 0, 'day_limit': 10, 'day_used': 0, 'day_left': 10})
        open_issue(pg)
        pg.check('#iss-agree')
        assert pg.is_disabled('#iss-submit') and '이번 달 발급 한도' in pg.inner_text('#iss-tier')
        assert '남은 발급 0건' in pg.inner_text('#iss-quota')
        pg.click('#iss-close')
        # 넘치는 글자가 있으면 만들 수 없음
        stub.me = dict(stub.me, quota=None)
        fill_field(pg, 'dream', 'DREAM DREAM DREAM DREAM DREAM DREAM')
        open_issue(pg)
        pg.check('#iss-agree')
        assert pg.is_disabled('#iss-submit') and '넘칩니다' in pg.inner_text('#iss-summary')
        assert not pg.errors
    finally:
        c.close()
    g = Ctx(browser, stub, login=False, config=dict(FAST, loginUrl='https://wizhome.example/login'))
    try:
        stub.templates  # 비로그인은 묶인 샘플(677252W)로 템플릿 모드
        pg = g.page('?product=677252W')
        pg.wait_for_function("!document.getElementById('guest-img').hidden", timeout=5000)
        pg.click('#guest-close')
        g2 = g.page()
        g2.select_option('#load-sample', 't:0'); g2.wait_for_timeout(1200)
        g2.click('#issue')
        g2.wait_for_selector('#iss-stop:not([hidden])')
        assert '로그인한 회원만' in g2.inner_text('#stop-title')
        assert g2.locator('#stop-actions a').get_attribute('href') == 'https://wizhome.example/login'
        assert not [x for x in stub.calls() if x[2].startswith('/api/jobs')]
    finally:
        g.close()


def test_poll_interval_default_is_5s():
    cfg = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'ds-editor', 'config.js'), encoding='utf8').read()
    assert re.search(r'\bpollMs:\s*5000\b', cfg) and re.search(r'\bminUploadPpi:\s*150\b', cfg)
