"""편집기 템플릿 모드와 편집 명세 내보내기 (PLAN A25) + 서버에서 템플릿 불러오기 (PLAN A24, 가짜 서버)."""
import json, os, sys

import pytest

from test_editor_stub import (Ctx, browser, static, stub, shot, png_bytes, fill_field, field_msg)  # noqa: F401

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
import ds_spec  # noqa: E402


@pytest.fixture
def offline(browser, static):
    c = Ctx(browser, static)
    yield c
    c.close()


@pytest.fixture
def member(browser, stub):
    c = Ctx(browser, stub, login=True)
    yield c
    c.close()


@pytest.fixture
def guest(browser, stub):
    c = Ctx(browser, stub, login=False)
    yield c
    c.close()


def obj_state(pg, name):
    return pg.evaluate("""(n) => { const o = window.__ds.canvas.getObjects().find(o => o.dsName === n);
        return {left: o.left, top: o.top, sx: o.scaleX, fs: o.fontSize, text: o.text, sel: o.selectable, ev: o.evented,
                lockX: o.lockMovementX, ctrl: o.hasControls, editable: o.editable, fill: o.fill, font: o.fontFamily, angle: o.angle}; }""", name)


def test_template_mode_offline_sample(offline, static):
    """서버 없이 묶인 샘플(677252W)로 템플릿 모드: 잠금, 폼 편집, 달라진 것만, 글자 수, 넘침, 명세, 저장 JSON"""
    pg = offline.page('?product=677252W')
    assert pg.evaluate('window.__ds.getMode()') == 'template'
    # 개체 추가·삭제·그룹 해제·크기 변경 단추 숨김, 템플릿 폼 보임
    for sel in ('nav.tools', '#preset', '#apply-size', '#p-obj', '#layers', '#ungroup', '#del'):
        assert not pg.is_visible(sel), sel
    assert pg.is_visible('#p-tpl') and pg.is_visible('#save-spec')
    names = pg.eval_on_selector_all('#tpl-fields li', 'els => els.map(e => e.dataset.name)')
    assert sorted(names) == ['텍스트 1', '텍스트 2', '텍스트 3', '텍스트 4', '텍스트 5']
    assert pg.locator('#tpl-boxes .box').count() == 5                       # 편집 칸 표시
    # 편집 불가 개체는 선택되지 않음, 편집 칸은 잠긴 채 선택만
    assert pg.evaluate("window.__ds.canvas.getObjects().filter(o => o.type !== 'textbox').every(o => !o.selectable && !o.evented)")
    st = obj_state(pg, '텍스트 2')
    assert st['sel'] and st['lockX'] and not st['ctrl'] and st['editable'] is False
    assert pg.evaluate('window.__ds.getEdits()') == {'texts': [], 'images': []}
    shot(pg, 'tpl-offline-start')

    # 캔버스에서 끌어도 움직이지 않고, Delete로 지워지지 않는다
    before = obj_state(pg, '텍스트 2')
    box = pg.locator('#tpl-boxes .box[data-name="텍스트 2"]').bounding_box()
    pg.mouse.move(box['x'] + 20, box['y'] + box['height'] / 2)
    pg.mouse.down(); pg.mouse.move(box['x'] + 200, box['y'] + 60, steps=5); pg.mouse.up()
    pg.wait_for_timeout(300)
    pg.keyboard.press('Delete'); pg.keyboard.press('ArrowLeft')
    after = obj_state(pg, '텍스트 2')
    assert (after['left'], after['top']) == (before['left'], before['top'])
    assert pg.evaluate('window.__ds.canvas.getObjects().length') == 11
    # 캔버스 칸을 누르면 그 칸의 입력란으로
    assert pg.evaluate('document.activeElement.closest("li") && document.activeElement.closest("li").dataset.name') == '텍스트 2'

    # 글자 바꾸기: 달라진 것만
    fill_field(pg, '텍스트 2', '차 한잔의 여유')
    assert pg.evaluate('window.__ds.getEdits()') == {'texts': [{'name': '텍스트 2', 'text': '차 한잔의 여유'}], 'images': []}
    st = obj_state(pg, '텍스트 2')
    assert st['text'] == '차 한잔의 여유' and (st['fill'], st['font'], st['angle']) == (before['fill'], before['font'], before['angle'])
    fill_field(pg, '텍스트 2', '커피한잔의 여유')                         # 원래대로 -> 빈 목록
    assert pg.evaluate('window.__ds.getEdits()') == {'texts': [], 'images': []}

    # 글자 수 200자 한도 (입력 단계에서 막음)
    fill_field(pg, '텍스트 1', '가' * 250)
    assert len(pg.input_value('#tpl-fields li[data-name="텍스트 1"] input')) == 200
    assert '200자' in field_msg(pg, '텍스트 1')
    assert pg.inner_text('#tpl-fields li[data-name="텍스트 1"] .cnt') == '200/200'
    fill_field(pg, '텍스트 1', '짧게')
    # 제어 문자·방향 문자 제거, 줄바꿈 없는 칸은 한 줄
    fill_field(pg, '텍스트 4', 'A‮B\u0007C')
    assert obj_state(pg, '텍스트 4')['text'] == 'ABC'

    # 넘침: 조금 길면 줄여 넣는다는 안내, 아주 길면 경고 (서버 규칙: 60%까지, 2% 허용)
    fill_field(pg, '텍스트 3', 'COFFEE CAFE COF')                      # 약 1.35배
    msg = field_msg(pg, '텍스트 3')
    assert '%로 줄여' in msg and pg.evaluate('window.__ds.getEditIssues()') == []
    k = obj_state(pg, '텍스트 3')['sx']
    assert 0.6 < k < 0.9
    fill_field(pg, '텍스트 3', 'COFFEE CAFE COFFEE CAFE')              # 약 2배 -> 60%로도 넘침
    assert '넘칩니다' in field_msg(pg, '텍스트 3')
    assert abs(obj_state(pg, '텍스트 3')['sx'] - 0.6) < 1e-6
    assert 'over' in pg.get_attribute('#tpl-boxes .box[data-name="텍스트 3"]', 'class')
    assert [i['code'] for i in pg.evaluate('window.__ds.getEditIssues()')] == ['overflow']
    shot(pg, 'tpl-offline-overflow')
    fill_field(pg, '텍스트 3', 'TEA HOUSE')
    fill_field(pg, '텍스트 2', '차 한잔의 여유')

    # 실행 취소 / 다시 (폼 입력란도 따라감)
    pg.click('#undo'); pg.wait_for_timeout(400)
    assert obj_state(pg, '텍스트 2')['text'] == '커피한잔의 여유'
    assert pg.input_value('#tpl-fields li[data-name="텍스트 2"] input') == '커피한잔의 여유'
    pg.click('#redo'); pg.wait_for_timeout(400)
    assert obj_state(pg, '텍스트 2')['text'] == '차 한잔의 여유'

    # 편집 명세 v1 내보내기 -> ds_spec.validate 통과 (카탈로그 편집 목록 = 템플릿 편집 칸)
    with pg.expect_download() as d:
        pg.click('#save-spec')
    spec = json.load(open(d.value.path(), encoding='utf8'))
    edits = {t['name']: t['text'] for t in spec['edits']['texts']}
    assert spec['spec_version'] == 1 and spec['product_id'] == '677252W'
    assert edits == {'텍스트 1': '짧게', '텍스트 2': '차 한잔의 여유', '텍스트 3': 'TEA HOUSE', '텍스트 4': 'ABC'}
    cat = {'677252W': {'trim_mm': [180.0, 30.0], 'editable': {'texts': names, 'images': []}}}
    norm = ds_spec.validate(spec, cat)
    assert {t['name']: t['text'] for t in norm['edits']['texts']} == edits
    assert spec == {'spec_version': 1, 'product_id': '677252W', 'edits': pg.evaluate('window.__ds.getEdits()')}

    # 저장 JSON: version 2, mode, product_id, edits (원본 레이어는 싣지 않음)
    with pg.expect_download() as d:
        pg.click('#save-json')
    doc = json.load(open(d.value.path(), encoding='utf8'))
    assert (doc['version'], doc['mode'], doc['product_id']) == (2, 'template', '677252W')
    assert doc['canvas'] == {'ds_template': {'source': 'sample', 'sample_id': 's1'}}          # 원본 레이어는 싣지 않음
    assert doc['edits'] == spec['edits']
    shot(pg, 'tpl-offline-edited')

    # 다른 창에서 그 JSON을 열면 템플릿 + 편집분이 돌아온다
    pg2 = offline.page()
    assert pg2.evaluate('window.__ds.getMode()') in ('template', 'free')
    pg2.set_input_files('#json-file', d.value.path()); pg2.wait_for_timeout(1500)
    assert pg2.evaluate('window.__ds.getMode()') == 'template'
    assert pg2.evaluate('window.__ds.getEdits()') == spec['edits']
    # 자유 모드로 바꾸면 다시 모든 단추가 보이고 개체를 움직일 수 있다
    pg2.click('#to-free'); pg2.click('#confirm-yes'); pg2.wait_for_timeout(500)
    assert pg2.evaluate('window.__ds.getMode()') == 'free' and pg2.is_visible('nav.tools')
    assert pg2.evaluate('window.__ds.canvas.getObjects().every(o => o.selectable && !o.lockMovementX)')
    assert not pg.errors and not pg2.errors
    # 정적 서버(API 없음): 비로그인이라 공개 미리보기를 한 번 물어보고(404) 묶인 샘플로 연다.
    # 템플릿 모드에서는 공개 한도(GET /api/config, wave5)를 한 번 묻고(404 -> config.js 값). 그 밖의 API 호출 없음
    calls = [c[2] for c in static.calls()]
    assert [c for c in calls if c != '/api/config'] == ['/api/templates/677252W/preview'] and '/api/config' in calls


def test_template_image_slot_offline(offline):
    """PSD 샘플: 그림 칸은 '그림 바꾸기'만 (칸 채우기). 업로드 전 그림은 명세에 들어가지 않음을 표시"""
    pg = offline.page()
    pg.select_option('#load-sample', 't:1'); pg.wait_for_timeout(1500)
    assert pg.evaluate('window.__ds.getMode()') == 'template'
    kinds = pg.eval_on_selector_all('#tpl-fields li', 'els => els.map(e => e.dataset.kind + ":" + e.dataset.name)')
    assert 'image:Layer 4' in kinds and 'image:Layer 1' not in kinds          # 이름이 겹치는 칸은 편집 불가
    pg.locator('#tpl-fields li[data-name="Layer 4"] button', has_text='그림 바꾸기').click()
    pg.set_input_files('#tpl-img', files=[{'name': 'b.png', 'mimeType': 'image/png', 'buffer': png_bytes(400, 100, (20, 60, 220))}])
    pg.wait_for_timeout(1200)
    r = pg.evaluate("""() => { const o = window.__ds.canvas.getObjects().find(o => o.dsName === 'Layer 4');
        return {type: o.type, clip: !!o.clipPath, w: o.getScaledWidth(), h: o.getScaledHeight(), sel: o.selectable, lock: o.lockMovementX}; }""")
    assert r['type'] == 'image' and r['clip'] and r['h'] >= 318 - 1 and r['lock']   # 칸(196×318)을 덮도록 맞춤
    assert pg.evaluate('window.__ds.getEdits()')['images'] == []
    assert [i['code'] for i in pg.evaluate('window.__ds.getEditIssues()')] == ['not_uploaded']
    # GIF는 템플릿 칸에 넣을 수 없음 (D20: JPEG, PNG만)
    gif = b'GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;'
    pg.locator('#tpl-fields li[data-name="Layer 4"] button', has_text='그림 바꾸기').click()
    pg.set_input_files('#tpl-img', files=[{'name': 'x.gif', 'mimeType': 'image/gif', 'buffer': gif}])
    pg.wait_for_timeout(500)
    assert 'PNG' in pg.inner_text('#toast')
    shot(pg, 'tpl-psd-image-slot')
    pg.click('#undo'); pg.wait_for_timeout(800)
    assert pg.evaluate("window.__ds.canvas.getObjects().find(o => o.dsName === 'Layer 4').clipPath") is None
    assert not pg.errors


# ------------------------------------------------------------------ A24: 서버에서 템플릿 (가짜 서버)
def test_server_template_member(member, stub):
    pg = member.page('?product=30004063_2')
    assert pg.evaluate('window.__ds.getMode()') == 'template'
    assert pg.inner_text('#mode-label') == '템플릿 모드 · 30004063_2'
    gets = [c[2] for c in stub.calls('GET')]
    assert gets[0] == '/api/me' and '/api/templates/30004063_2' in gets
    tpl = stub.templates['30004063_2']
    assert 'data:' not in json.dumps(tpl)                                     # 템플릿 JSON에 데이터 주소 없음
    img_layers = {l['src'] for l in tpl['layers'] if l['kind'] == 'image'}
    asset_gets = {g.split('/api/templates/30004063_2/')[1] for g in gets if '/assets/' in g}
    assert asset_gets == img_layers                                          # 필요한 그림만, 한 번씩
    assert sum(1 for g in gets if '/assets/' in g) == len(img_layers)
    assert pg.evaluate('window.__ds.canvas.getObjects().length') == len(tpl['layers'])
    assert sorted(pg.eval_on_selector_all('#tpl-fields li', 'els => els.map(e => e.dataset.name)')) == ['Layer 4', 'dream', 'summer']
    assert '대체 글꼴' in pg.inner_text('#notice')                            # font_substituted 표시
    fill_field(pg, 'summer', 'WINTER')
    assert pg.evaluate('window.__ds.getEdits()') == {'texts': [{'name': 'summer', 'text': 'WINTER'}], 'images': []}
    shot(pg, 'tpl-server-psd')
    assert not [u for u in member.external if 'fonts.g' not in u]
    assert not pg.errors


def test_server_template_not_found_and_bad_ids(member, stub):
    pg = member.page('?product=NOPE123')
    assert '찾을 수 없습니다' in pg.inner_text('#notice')
    assert pg.evaluate('window.__ds.getMode()') == 'free'
    n = len(stub.calls())
    for bad in ('../etc', '%2e%2e', '/abs', 'a/b', '..'):
        pg2 = member.page('?product=' + bad)
        assert '형식' in pg2.inner_text('#notice'), bad
        assert not [c for c in stub.calls()[n:] if c[2].startswith('/api/templates')], bad
        pg2.close()
    # 레이어 그림 주소가 계약 밖(외부·경로 조작·데이터 주소)이면 받지 않는다
    t = stub.templates['30004063_2']
    t['layers'][0] = dict(t['layers'][0], src='https://evil.example/a.png')
    t['layers'][1] = dict(t['layers'][1], src='assets/../../secret.png')
    t['layers'][2] = dict(t['layers'][2], src='data:image/png;base64,AAAA')
    pg3 = member.page('?product=30004063_2')
    assert pg3.evaluate('window.__ds.getMode()') == 'template'
    assert '차단' in pg3.inner_text('#notice')
    assert not any('evil' in c[2] or 'secret' in c[2] for c in stub.calls())
    assert not any('evil' in u for u in member.external)


def test_guest_gets_preview_only(guest, stub):
    pg = guest.page('?product=677252W')
    pg.wait_for_function("!document.getElementById('guest-img').hidden", timeout=5000)
    assert '로그인' in pg.inner_text('#guest')
    paths = [c[2] for c in stub.calls()]
    assert paths == ['/api/templates/677252W/preview']                      # /api/me·템플릿 JSON·그림 요청 없음
    assert pg.evaluate('window.__ds.getMode()') == 'free'
    shot(pg, 'tpl-guest-preview')
    pg.click('#guest-close')
    assert pg.is_hidden('#guest')
    pg2 = guest.page('?product=NOPE123')
    pg2.wait_for_function("document.getElementById('guest-text').textContent.includes('찾을 수 없습니다')", timeout=5000)
    # 비로그인 + 상품 번호 없음: 서버 호출 0
    n = len(stub.calls())
    pg3 = guest.page()
    pg3.click('[data-add=text]'); pg3.wait_for_timeout(6000)
    assert stub.calls()[n:] == []
    assert pg3.get_attribute('#save-status', 'data-state') == 'local'
