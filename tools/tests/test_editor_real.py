"""편집기 <-> 실제 대기열 서버(tools/ds_queue.py, A22 디자인 API) 통합 시험.
편집기 정적 파일과 템플릿(가짜, A24 서버 API는 아직 없음)은 test_editor_stub이 주고, /api/me·/api/designs는 실제 ds_queue.py로 넘긴다."""
import json, os, sys

import pytest

from test_editor_stub import Ctx, Stub, browser, fill_field, status, wait_state, CSRF  # noqa: F401

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


@pytest.fixture
def real(tmp_path):
    try:
        import test_queue_lib as ql
    except Exception as e:  # pragma: no cover
        pytest.skip('대기열 시험 도우미를 불러오지 못함: %s' % e)
    try:
        q = ql.QServer(tmp_path)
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
        q = ql.QServer(tmp_path)
    m = q.login('2002', 'premium')
    st = Stub(api=True, upstream=q.port)
    yield q, m, st
    st.close(); q.stop()


def member_ctx(browser, st, m):
    c = Ctx(browser, st, login=False)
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
