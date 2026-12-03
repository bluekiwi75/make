"""통합 점검 (PLAN A32 첫 기준): 실제 대기열 + 실제 작업기 + 실제 render_job.py(합성 AI, Chromium 불필요)로
접수 → 렌더 → 업로드 → 확인 화면 → 다운로드 → 만료까지 한 번에 돈다.

받은 PDF가 열리고(pypdf), 글꼴이 0개이며(pdffonts), CMYK인지(RGB 색 공간·연산자 없음, 그림은 CMYK·회색, 출력 의도 N=4)까지 본다.
만료는 DS_TTL_SEC를 줄여 실제 정리 스레드(DS_SWEEP_SEC=1)가 처리하는 것을 기다린다(시간을 조작하지 않음).
"""
import hashlib, importlib.util, json, os, re, subprocess, sys, time
from pathlib import Path

import pytest

from conftest import needs_render

_spec = importlib.util.spec_from_file_location('ds_test_queue_lib', Path(__file__).with_name('test_queue_lib.py'))
L = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(L)

TOOLS = Path(__file__).resolve().parent.parent
TTL = 25          # 만료까지 초(렌더·다운로드가 끝난 뒤 기다림)
PID = 'AIP.001'
EDITABLE = {'texts': ['텍스트 1', '텍스트 2'], 'images': []}


def worker_env(srv):
    e = {k: v for k, v in os.environ.items() if not k.startswith('DS_')}
    e.update({k: v for k, v in os.environ.items() if k in ('DS_ICC', 'DS_ICC_DEV', 'DS_ALLOW_NO_ICC')})   # 렌더 필수 설정(conftest)
    e.update({'DS_WORKER_TOKEN': srv.keys['DS_WORKER_TOKEN'], 'DS_WORKER_NAME': 'itest-worker', 'PYTHONDONTWRITEBYTECODE': '1'})
    return e


def pdf_color_facts(path):
    """-> (RGB 흔적 목록, 출력 의도 프로파일 성분 수, reader). 페이지에서 닿는 모든 객체를 훑는다:
    색 공간 이름(DeviceRGB·CalRGB·Lab), ICCBased N=3, 페이지·Form 내용 스트림의 rg/RG 연산자."""
    from pypdf import PdfReader
    from pypdf.generic import ArrayObject, DictionaryObject, IndirectObject, NameObject, StreamObject
    r = PdfReader(str(path))
    bad, seen = [], set()
    rgb_op = re.compile(rb'(?<![A-Za-z])(rg|RG)(?![A-Za-z])')

    def walk(o):
        if isinstance(o, IndirectObject):
            key = (o.idnum, o.generation)
            if key in seen:
                return
            seen.add(key)
            o = o.get_object()
        if isinstance(o, NameObject):
            if o in ('/DeviceRGB', '/CalRGB', '/Lab'):
                bad.append(str(o))
        elif isinstance(o, ArrayObject):
            if len(o) >= 2 and o[0] == '/ICCBased' and int(o[1].get_object().get('/N', 0)) == 3:
                bad.append('ICCBased N=3')
            for x in o:
                walk(x)
        elif isinstance(o, DictionaryObject):
            for k, v in o.items():
                if k != '/Parent':
                    walk(v)
            if isinstance(o, StreamObject) and o.get('/Subtype') == '/Form' and rgb_op.search(o.get_data()):
                bad.append('rg/RG 연산자(Form)')

    pg = r.pages[0]
    walk(pg)
    c = pg.get_contents()
    if c is not None and rgb_op.search(c.get_data()):
        bad.append('rg/RG 연산자(페이지)')
    n_intent = None
    for oi in r.trailer['/Root'].get('/OutputIntents', []) or []:
        prof = oi.get_object().get('/DestOutputProfile')
        if prof is not None:
            n_intent = int(prof.get_object().get('/N', 0))
    return bad, n_intent, r


@needs_render
def test_full_flow_submit_render_upload_confirm_download_expire(tmp_path, fx):
    pub = tmp_path / 'catalog_public.json'
    pub.write_text(json.dumps({PID: {'trim_mm': [180.0, 30.0], 'category': 'banner', 'bleed_default_mm': 0,
                                     'editable': EDITABLE}}, ensure_ascii=False), 'utf8')
    local = tmp_path / 'catalog_local.json'
    local.write_text(json.dumps({PID: {'primary': 'ai', 'sources': {'ai': {'path': fx['ai']}}, 'trim_mm': [180.0, 30.0],
                                       'editable': EDITABLE}}, ensure_ascii=False), 'utf8')
    srv = L.QServer(tmp_path, DS_CATALOG_PUBLIC=pub, DS_TTL_SEC=TTL, DS_MAX_DL=3)
    try:
        m = srv.login('it-1001', tier='premium')
        # 1) 접수: 범위 밖은 400(렌더와 같은 규칙), 정상 명세는 201
        assert m.submit({'product_id': PID, 'print': {'bleed_mm': 5}}).status == 400
        assert m.submit({'product_id': PID, 'size': {'w_mm': 6000}}).status == 400
        spec = {'spec_version': 1, 'product_id': PID, 'size': {'w_mm': 360},
                'edits': {'texts': [{'name': '텍스트 1', 'text': '여름 한정 메뉴'}], 'images': []},
                'print': {'bleed_mm': 3, 'marks': False}, 'terms_version': 'draft-0'}
        r = m.submit(spec)
        assert r.status == 201, r.body
        jid = r.json()['id']
        assert m.status(jid).json()['status'] == 'queued'

        # 2) 렌더 + 업로드: 실제 작업기(명령줄) + 실제 render_job.py
        work, out = tmp_path / 'work', tmp_path / 'endprintfile'
        t0 = time.time()
        p = subprocess.run([sys.executable, '-I', str(TOOLS / 'ds_worker.py'), '--server', 'http://127.0.0.1:%d' % srv.port,
                            '--catalog', str(local), '--out', str(out), '--work', str(work), '--once', '--interval', '0.2'],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=worker_env(srv), timeout=600)
        log = p.stdout.decode('utf8', 'replace')
        render_sec = time.time() - t0
        assert p.returncode == 0, log
        assert '업로드 %s: 200' % jid in log and '여름 한정 메뉴' not in log           # 로그에 회원 글자 없음
        assert list(work.iterdir()) == []                                               # 작업 전용 폴더 비워짐
        st = m.status(jid).json()
        assert st['status'] == 'ready', st
        meta = json.loads(next(out.glob('*/*/%s/meta.json' % jid)).read_text(encoding='utf8'))
        assert meta['status'] == 'ready' and meta['size']['w_mm'] == 360 and meta['bleed_mm'] == 3

        # 3) 확인 화면(GET): 횟수를 세지 않고 정보만
        url = st['download_url']
        page = srv.req('GET', url, headers=m.h())
        h = page.body.decode('utf8')
        assert page.status == 200 and page.header('Content-Type').startswith('text/html')
        assert jid in h and '남은 횟수' in h and 'method="post"' in h
        assert m.status(jid).json()['downloads'] == 0

        # 4) 다운로드(POST + 위조 방지 값)
        dl = m.download(url)
        assert dl.status == 200 and dl.header('Content-Type') == 'application/pdf'
        body = dl.body
        sha = hashlib.sha256(body).hexdigest()
        assert dl.header('X-Content-SHA256') == sha == meta['sha256']
        assert (next(out.glob('*/*/%s/print.pdf' % jid))).read_bytes() == body           # 작업기 보관본과 같은 파일
        assert m.status(jid).json()['downloads'] == 1
        f = tmp_path / 'got.pdf'
        f.write_bytes(body)

        # 5) 받은 PDF: 열림, 글꼴 0개, CMYK
        bad, n_intent, rd = pdf_color_facts(f)
        assert len(rd.pages) == 1
        tb = [float(v) for v in rd.pages[0].trimbox]
        mm = lambda pt: pt * 25.4 / 72
        assert abs(mm(tb[2] - tb[0]) - 360) < 0.6 and abs(mm(tb[3] - tb[1]) - 60) < 0.6
        fonts = subprocess.run(['pdffonts', str(f)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
        rows = fonts.stdout.decode('utf8', 'replace').splitlines()[2:]
        assert fonts.returncode == 0 and rows == [], rows                                # 글꼴 0개(윤곽선)
        imgs = subprocess.run(['pdfimages', '-list', str(f)], stdout=subprocess.PIPE, timeout=60).stdout.decode().splitlines()[2:]
        colors = {ln.split()[5] for ln in imgs if len(ln.split()) > 5}
        assert colors <= {'cmyk', 'gray'}, colors
        assert bad == [], bad                                                            # RGB 색 공간·연산자 없음
        if os.environ.get('DS_ICC'):
            assert n_intent == 4                                                         # 출력 의도: CMYK 프로파일
        gs = subprocess.run(['gs', '-q', '-dNOPAUSE', '-dBATCH', '-sDEVICE=inkcov', '-o', '-', str(f)],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        assert gs.returncode == 0 and re.search(rb'CMYK OK', gs.stdout), gs.stdout[-300:]   # Ghostscript가 끝까지 읽음

        # 6) 만료: 기한이 지나면 정리 스레드가 파일을 지우고 화면은 410
        deadline = time.time() + TTL + 20
        while time.time() < deadline and m.status(jid).json()['status'] != 'expired':
            time.sleep(1)
        assert m.status(jid).json()['status'] == 'expired'
        r = srv.req('GET', url, headers=m.h())
        assert r.status == 410 and '기간이 지났습니다' in r.body.decode('utf8')
        r = m.download(url)
        assert r.status == 410 and not r.body.startswith(b'%PDF')
        # 상태 조회는 기한만 보고 expired를 보여 주므로, 정리 스레드(1초마다)가 파일을 지울 때까지 조금 더 기다린다
        files_dir = srv.data / 'files'
        deadline = time.time() + 10
        while time.time() < deadline and list(files_dir.iterdir()):
            time.sleep(0.5)
        assert list(files_dir.iterdir()) == []                                           # 서버 보관본 삭제
        print('통합 흐름: 렌더+업로드 %.1f초' % render_sec)
    finally:
        srv.stop()
