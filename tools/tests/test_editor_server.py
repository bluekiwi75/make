"""편집기 서버 자동 저장과 내 디자인 (PLAN A26, D19) - 가짜 서버(test_editor_stub.Stub)로 시험.
실제 디자인 API(A22)는 다른 담당이 만드는 중이라, docs/notes/wave2-E.md의 계약대로 만든 스텁을 쓴다."""
import json, time

import pytest

from test_editor_stub import (Ctx, browser, stub, shot, png_bytes, fill_field, status, wait_state)  # noqa: F401


@pytest.fixture
def member(browser, stub):
    c = Ctx(browser, stub, login=True)
    yield c
    c.close()


def doc_texts(d):
    return {t['name']: t['text'] for t in d['doc']['edits']['texts']}


def test_autosave_5s_debounce(member, stub):
    pg = member.page('?product=677252W')
    assert status(pg) == 'idle' and stub.saves() == []
    t0 = time.time()
    fill_field(pg, '텍스트 2', '첫 변경')
    assert status(pg) == 'pending'
    pg.wait_for_timeout(3800)
    assert stub.saves() == []                               # 5초 전에는 안 나감
    wait_state(pg, 'saved', 6000)
    s = stub.saves()
    assert len(s) == 1 and s[0][1] == 'POST' and s[0][2] == '/api/designs'
    assert 4.6 <= s[0][0] - t0 <= 6.5, s[0][0] - t0
    body = s[0][3]
    assert body['doc']['app'] == 'ds-editor' and body['doc']['version'] == 2 and body['doc']['mode'] == 'template'
    assert body['doc']['product_id'] == '677252W' and body['doc']['canvas'] == {'ds_template': {'source': 'server'}}
    assert set(body['doc']) == {'app', 'version', 'mode', 'product_id', 'width', 'height', 'canvas', 'edits'}
    assert body['doc']['edits'] == {'texts': [{'name': '텍스트 2', 'text': '첫 변경'}], 'images': []}
    did = pg.evaluate('window.__ds.server().designId')
    assert did in stub.designs and ('design=' + did) in pg.url and 'product=' not in pg.url
    # 편집 명세에 디자인 번호가 실림
    assert pg.evaluate('window.__ds.getSpec()')['design_id'] == did
    # 두 번째 변경은 PUT(rev 1)
    fill_field(pg, '텍스트 3', 'TEA')
    wait_state(pg, 'saved', 8000)
    s = stub.saves()
    assert len(s) == 2 and s[1][1] == 'PUT' and s[1][3]['rev'] == 1
    assert doc_texts(stub.designs[did]) == {'텍스트 2': '첫 변경', '텍스트 3': 'TEA'}
    assert '저장됨' in pg.inner_text('#save-status')
    shot(pg, 'srv-saved')
    # 새로 열기(?design=)로 같은 상태
    pg2 = member.page('?design=' + did)
    assert pg2.evaluate('window.__ds.getMode()') == 'template'
    assert {t['name']: t['text'] for t in pg2.evaluate('window.__ds.getEdits()')['texts']} == {'텍스트 2': '첫 변경', '텍스트 3': 'TEA'}
    assert status(pg2) == 'saved'
    pg2.wait_for_timeout(500)
    assert len(stub.saves()) == 2                          # 열기만 해서는 저장하지 않음
    assert not pg.errors and not pg2.errors


def test_autosave_max_wait_while_editing(browser, stub):
    """계속 편집해도 최대 대기 안에 한 번은 나간다 (설정으로 줄여서: 지연 1초, 최대 3초)"""
    c = Ctx(browser, stub, login=True, config={'autosaveDelayMs': 1000, 'autosaveMaxMs': 3000})
    try:
        pg = c.page('?product=677252W')
        t0 = time.time()
        i = 0
        while time.time() - t0 < 5.0:
            i += 1
            pg.evaluate("(v) => window.__ds.setTemplateText('텍스트 2', v)", '편집 %d' % i)
            pg.wait_for_timeout(300)
        s = stub.saves()
        assert s, '계속 편집하는 동안 저장이 한 번도 안 나감'
        assert s[0][0] - t0 <= 3.6, s[0][0] - t0
        assert len(s) <= 3
    finally:
        c.close()


def test_offline_then_online_saves(member, stub, browser):
    pg = member.page('?product=677252W')
    fill_field(pg, '텍스트 2', '온라인 저장')
    wait_state(pg, 'saved', 8000)
    did = pg.evaluate('window.__ds.server().designId')
    member.ctx.set_offline(True)
    fill_field(pg, '텍스트 2', '끊긴 동안 고침')
    wait_state(pg, 'failed', 9000)
    assert '저장 실패' in pg.inner_text('#save-status') and '임시 보관' in pg.inner_text('#save-status')
    loc = pg.evaluate("JSON.parse(localStorage.getItem('ds-editor-v2'))")
    assert loc['dirty'] is True and loc['design_id'] == did
    assert loc['doc']['edits']['texts'] == [{'name': '텍스트 2', 'text': '끊긴 동안 고침'}]
    shot(pg, 'srv-offline')
    n = len(stub.saves())
    member.ctx.set_offline(False)
    wait_state(pg, 'saved', 8000)                          # 'online' 사건으로 바로 다시 보냄
    assert len(stub.saves()) == n + 1
    assert doc_texts(stub.designs[did]) == {'텍스트 2': '끊긴 동안 고침'}
    assert pg.evaluate("JSON.parse(localStorage.getItem('ds-editor-v2')).dirty") is False


def test_server_error_keeps_local_and_retries(browser, stub):
    c = Ctx(browser, stub, login=True, config={'autosaveDelayMs': 500, 'retryMs': 1500})
    try:
        pg = c.page('?product=677252W')
        stub.fail_saves = 1
        fill_field(pg, '텍스트 2', '재시도')
        wait_state(pg, 'failed', 4000)
        wait_state(pg, 'saved', 6000)
        assert len(stub.saves()) == 2
    finally:
        c.close()


def test_closed_tab_unsaved_change_recovered(member, stub):
    """끊긴 채 창을 닫았다가 다시 열면 브라우저 임시 사본에서 살려 서버에 올린다"""
    pg = member.page('?product=677252W')
    fill_field(pg, '텍스트 2', 'A안')
    wait_state(pg, 'saved', 8000)
    did = pg.evaluate('window.__ds.server().designId')
    stub.fail_saves = 10                                  # 창을 닫을 때의 마지막 저장 시도(keepalive)도 실패시킴
    fill_field(pg, '텍스트 2', 'B안')
    pg.wait_for_timeout(300)
    pg.close()
    time.sleep(1.5)                                       # 닫힐 때 보낸 요청이 도착할 시간
    assert [x for x in stub.saves() if x[1] == 'PUT']        # 닫힐 때 저장을 시도했음 (실패시킴)
    stub.fail_saves = 0
    assert doc_texts(stub.designs[did]) == {'텍스트 2': 'A안'}
    pg2 = member.page('?design=' + did)
    assert pg2.evaluate('window.__ds.getEdits()')['texts'] == [{'name': '텍스트 2', 'text': 'B안'}]
    assert '되살렸' in pg2.inner_text('#toast')
    wait_state(pg2, 'saved', 8000)
    assert doc_texts(stub.designs[did]) == {'텍스트 2': 'B안'}


def test_conflict_two_windows(member, stub):
    pa = member.page('?product=677252W')
    fill_field(pa, '텍스트 2', '처음')
    wait_state(pa, 'saved', 8000)
    did = pa.evaluate('window.__ds.server().designId')
    pb = member.page('?design=' + did)
    # A가 먼저 고쳐 저장(rev 2 -> 3)
    fill_field(pa, '텍스트 2', 'A창')
    pa.evaluate('window.__ds.flushSave()'); wait_state(pa, 'saved', 5000)
    # B가 옛 rev로 저장 -> 409 -> 선택 창
    fill_field(pb, '텍스트 3', 'B창')
    pb.evaluate('window.__ds.flushSave()')
    pb.wait_for_selector('#dlg-conflict[open]', timeout=5000)
    assert status(pb) == 'conflict' and '다른' in pb.inner_text('#dlg-conflict')
    shot(pb, 'srv-conflict')
    put409 = [x for x in stub.calls('PUT') if x[3] and x[3].get('rev') == 1 and 'B창' in json.dumps(x[3], ensure_ascii=False)]
    assert put409
    # 덮어쓰기 -> B 내용이 서버에
    pb.click('#conflict-overwrite')
    wait_state(pb, 'saved', 5000)
    assert doc_texts(stub.designs[did]) == {'텍스트 2': '처음', '텍스트 3': 'B창'}
    assert stub.calls('PUT')[-1][3].get('force') is True
    # 이번에는 A가 옛 rev -> 선택 창에서 불러오기 -> 서버(B) 내용이 A 화면에
    fill_field(pa, '텍스트 4', 'A가 또')
    pa.evaluate('window.__ds.flushSave()')
    pa.wait_for_selector('#dlg-conflict[open]', timeout=5000)
    pa.click('#conflict-load')
    wait_state(pa, 'saved', 5000)
    assert {t['name']: t['text'] for t in pa.evaluate('window.__ds.getEdits()')['texts']} == {'텍스트 2': '처음', '텍스트 3': 'B창'}
    assert doc_texts(stub.designs[did]) == {'텍스트 2': '처음', '텍스트 3': 'B창'}
    assert not pa.errors and not pb.errors


def test_my_designs_list_rename_duplicate_delete_versions(member, stub):
    pg = member.page('?product=677252W')
    fill_field(pg, '텍스트 2', '버전1 글자')
    pg.evaluate('window.__ds.flushSave()'); wait_state(pg, 'saved', 8000)
    did = pg.evaluate('window.__ds.server().designId')
    pg.click('#my-designs')
    pg.wait_for_selector('#designs-list li')
    # 이름 붙인 버전 남기기
    pg.fill('#designs-vname', '시안 A')
    pg.click('#designs-keep')
    pg.wait_for_selector('#versions-list li[data-v]')
    assert '시안 A' in pg.inner_text('#versions-list')
    pg.click('#designs-close')
    fill_field(pg, '텍스트 2', '버전2 글자')
    pg.evaluate('window.__ds.flushSave()'); wait_state(pg, 'saved', 8000)
    assert doc_texts(stub.designs[did]) == {'텍스트 2': '버전2 글자'}
    pg.click('#my-designs')
    li = pg.locator('#designs-list li[data-id="%s"]' % did)
    li.wait_for()
    txt = li.inner_text()
    assert '677252W 디자인' in txt and '수정 ' in txt and '지금 편집 중' in txt
    assert li.locator('img.th').count() == 1                      # 템플릿 미리보기
    shot(pg, 'srv-designs')
    # 이름 바꾸기
    li.locator('button', has_text='이름 바꾸기').click()
    li.locator('input').fill('커피 현수막 <b>최종</b>')
    li.locator('button', has_text='저장').click()
    pg.wait_for_function("document.querySelector('#designs-list li b') && document.querySelector('#designs-list li b').textContent.includes('최종')")
    assert stub.designs[did]['name'] == '커피 현수막 <b>최종</b>'
    assert pg.locator('#designs-list li b').first.inner_text() == '커피 현수막 <b>최종</b>'   # 글자 그대로(태그로 해석 안 함)
    # 이름 바꾼 뒤에도 자동 저장이 충돌 없이 이어짐 (rev 갱신)
    pg.click('#designs-close')
    fill_field(pg, '텍스트 3', '이름 뒤 편집')
    pg.evaluate('window.__ds.flushSave()'); wait_state(pg, 'saved', 5000)
    pg.click('#my-designs')
    # 복제
    pg.locator('#designs-list li[data-id="%s"] button' % did, has_text='복제').click()
    pg.wait_for_function("document.querySelectorAll('#designs-list li').length === 2")
    assert len(stub.designs) == 2 and any(d['name'].endswith('사본') for d in stub.designs.values())
    # 버전 목록에서 '시안 A'로 되돌리기
    pg.locator('#designs-list li[data-id="%s"] button' % did, has_text='버전').click()
    pg.wait_for_selector('#versions-list li[data-v]')
    pg.locator('#versions-list li', has_text='시안 A').locator('button').click()
    pg.click('#confirm-yes')
    pg.wait_for_function("!document.getElementById('dlg-designs').open", timeout=5000)
    assert doc_texts(stub.designs[did]) == {'텍스트 2': '버전1 글자'}
    assert pg.evaluate('window.__ds.getEdits()')['texts'] == [{'name': '텍스트 2', 'text': '버전1 글자'}]
    # 다른 디자인(사본) 삭제: 확인 창에서 취소하면 안 지워짐, 확인하면 지워짐
    pg.click('#my-designs')
    pg.wait_for_function("document.querySelectorAll('#designs-list li').length === 2")
    other = [k for k in stub.designs if k != did][0]
    pg.locator('#designs-list li[data-id="%s"] button' % other, has_text='삭제').click()
    pg.click('#confirm-no')
    assert other in stub.designs
    pg.locator('#designs-list li[data-id="%s"] button' % other, has_text='삭제').click()
    pg.click('#confirm-yes')
    pg.wait_for_function("document.querySelectorAll('#designs-list li').length === 1")
    assert list(stub.designs) == [did]
    # 열기: 목록에서 연 디자인이 화면에
    pg.locator('#designs-list li[data-id="%s"] button' % did, has_text='열기').click()
    pg.wait_for_function("!document.getElementById('dlg-designs').open")
    assert pg.evaluate('window.__ds.server().designId') == did
    # 모든 쓰기 요청에 위조 방지 헤더가 있었다 (없으면 스텁이 403)
    assert not [x for x in stub.calls() if x[1] != 'GET' and 'csrf' in json.dumps(x[3] or {})]
    assert not pg.errors


def test_free_mode_design_with_image_not_sent(member, stub):
    """자유 모드에 서버에 올릴 수 없는 브라우저 그림(GIF, D28)이 있으면 서버로 보내지 않고 이유를 보인다 (서버는 data: 거부, A22).
    JPG·PNG는 A41로 올려서 저장한다(test_editor_wave5.py)."""
    stub.rights_acked['draft-0'] = 1.0
    pg = member.page()
    pg.click('[data-add=rect]')
    wait_state(pg, 'saved', 9000)
    assert stub.saves()[-1][3]['doc']['mode'] == 'free'
    n = len(stub.saves())
    gif = b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;'
    pg.set_input_files('#img-file', files=[{'name': 'a.gif', 'mimeType': 'image/gif', 'buffer': gif}])
    wait_state(pg, 'blocked', 9000)
    assert len(stub.saves()) == n
    assert '임시 보관' in pg.inner_text('#save-status')
    assert '브라우저에만' in pg.inner_text('#notice')


def test_logged_out_mid_session(member, stub):
    pg = member.page('?product=677252W')
    member.ctx.clear_cookies()
    fill_field(pg, '텍스트 2', '세션 만료 뒤')
    wait_state(pg, 'local', 9000)
    assert '로그인' in pg.inner_text('#notice')
    assert pg.is_hidden('#my-designs')
