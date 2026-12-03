"""통합 점검 A40(D30): 실제 대기열 + 실제 작업기(명령줄) + 실제 render_job.py --preview(합성 AI, Chromium 불필요).

회원이 미리보기를 요청 → 작업기가 발급 작업보다 먼저 가져가 PNG·칸 문제를 올림 → 회원이 정보(overlaps·blocking)와 PNG를 받음
→ 넘침이 있는 미리보기로 발급하려면 겹침 확인 체크(ack_overlaps)가 있어야 접수된다. 명세 해시는 대기열·작업기가 같은 함수(ds_spec.spec_hash).
"""
import hashlib, importlib.util, io, json, os, subprocess, sys, time
from pathlib import Path

import pytest

from conftest import needs_render

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

TOOLS = Path(__file__).resolve().parent.parent
PID = 'AIP.001'
EDITABLE = {'texts': ['텍스트 1', '텍스트 2'], 'images': []}
LONG = '아주 긴 커피 한잔의 여유 그리고 케이크'


def worker_env(srv):
    e = {k: v for k, v in os.environ.items() if not k.startswith('DS_')}
    e.update({k: v for k, v in os.environ.items() if k in ('DS_ICC', 'DS_ICC_DEV', 'DS_ALLOW_NO_ICC')})   # 렌더 필수 설정(conftest)
    e.update({'DS_WORKER_TOKEN': srv.keys['DS_WORKER_TOKEN'], 'DS_WORKER_NAME': 'itest-pv', 'PYTHONDONTWRITEBYTECODE': '1'})
    return e


@needs_render
def test_preview_real_worker_png_and_overlaps_then_issue(tmp_path, fx):
    from PIL import Image
    pub = tmp_path / 'catalog_public.json'
    pub.write_text(json.dumps({PID: {'trim_mm': [180.0, 30.0], 'category': 'banner', 'bleed_default_mm': 0,
                                     'editable': EDITABLE, 'template': 'approved',
                                     'text_fields': {'텍스트 1': {'align': 'left', 'max_chars': 40}}}}, ensure_ascii=False), 'utf8')
    local = tmp_path / 'catalog_local.json'
    local.write_text(json.dumps({PID: {'primary': 'ai', 'sources': {'ai': {'path': fx['ai']}}, 'trim_mm': [180.0, 30.0],
                                       'editable': EDITABLE, 'text_fields': {'텍스트 1': {'align': 'left', 'max_chars': 40}}}},
                                ensure_ascii=False), 'utf8')
    srv = L.QServer(tmp_path, DS_CATALOG_PUBLIC=pub)
    try:
        m = srv.login('itp-1001', tier='premium')
        # 발급 작업 하나가 먼저 대기 중이어도 미리보기가 먼저 처리된다
        r = m.submit({'product_id': PID, 'edits': {'texts': [{'name': '텍스트 1', 'text': '여름 메뉴'}]}, 'print': {'bleed_mm': 3}})
        assert r.status == 201, r.body
        jid = r.json()['id']
        spec = {'spec_version': 1, 'product_id': PID, 'edits': {'texts': [{'name': '텍스트 1', 'text': LONG}], 'images': []},
                'print': {'bleed_mm': 3, 'marks': False}}
        r = m.jreq('POST', '/api/previews', spec)
        assert r.status == 202, r.body
        vid = r.json()['id']

        work, out = tmp_path / 'work', tmp_path / 'endprintfile'
        t0 = time.time()
        p = subprocess.run([sys.executable, '-I', str(TOOLS / 'ds_worker.py'), '--server', 'http://127.0.0.1:%d' % srv.port,
                            '--catalog', str(local), '--out', str(out), '--work', str(work), '--once', '--interval', '0.2'],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=worker_env(srv), timeout=600)
        log = p.stdout.decode('utf8', 'replace')
        took = time.time() - t0
        assert p.returncode == 0, log
        i_pv, i_job = log.find('미리보기 %s:' % vid), log.find('업로드 %s: 200' % jid)
        assert 0 <= i_pv < i_job, log                                                     # 미리보기 먼저, 그다음 발급
        assert LONG not in log and list(work.iterdir()) == []                             # 로그에 회원 글자 없음, 작업 폴더 비움
        assert not list(out.glob('*/*/%s' % vid))                                         # 미리보기는 결과 폴더·PDF를 남기지 않음

        st = m.jreq('GET', '/api/previews/' + vid)
        o = st.json()
        assert st.status == 200 and o['status'] == 'ready', o
        ov = [x for x in o['overlaps'] if x['reason'] == 'overflow']
        assert ov and ov[0]['name'] == '텍스트 1'
        x0, y0, x1, y1 = ov[0]['box_px']
        assert 0 <= x0 < x1 <= o['png_w'] and 0 <= y0 < y1 <= o['png_h']
        assert any(b.startswith('글자 넘침') for b in o['blocking']) and o['needs_ack_overlaps'] is True
        assert o['fields']['텍스트 1']['box_px'] and o['trim_px'] and o['page_mm'] == [186.0, 36.0]
        body = st.body.decode('utf8')
        assert str(tmp_path) not in body and fx['ai'] not in body                          # 로컬 경로 없음

        g = m.jreq('GET', o['png_url'])
        assert g.status == 200 and g.header('Content-Type') == 'image/png'
        im = Image.open(io.BytesIO(g.body))
        assert im.format == 'PNG' and im.size == (o['png_w'], o['png_h']) and max(im.size) <= 1200
        assert g.header('X-Content-SHA256') == hashlib.sha256(g.body).hexdigest()
        assert srv.login('itp-2002').jreq('GET', o['png_url']).status == 404              # 남의 미리보기

        # 발급: 넘침이 있는 미리보기는 겹침 확인 체크가 있어야, 편집이 같아야 접수
        r = m.submit(dict(spec, preview_id=vid, ack_preview=True))
        assert r.status == 400 and r.json()['code'] == 'overlap_unconfirmed'
        r = m.submit(dict(spec, edits={'texts': [{'name': '텍스트 1', 'text': '다른 글자'}], 'images': []}, preview_id=vid,
                          ack_preview=True, ack_overlaps=True))
        assert r.status == 409 and r.json()['code'] == 'preview_mismatch'
        r = m.submit(dict(spec, preview_id=vid, ack_preview=True, ack_overlaps=True))
        assert r.status == 201, r.body
        print('미리보기 + 발급 1건 작업기 처리 %.1f초' % took)
    finally:
        srv.stop()
