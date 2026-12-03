"""A21 작업기: 회원 그림 받기(GET /api/worker/assets/<id>) → 검증 → ds_spec.resolve_asset → 렌더 명세 연결,
그리고 점유 연장(heartbeat) 계약 {"worker","jobs"} → {"ok","lost"} 의 작업기 쪽.

합성 그림만 씁니다: 정상 PNG/JPEG(CMYK 포함), 확장자·형식 위조, 아주 큰 화소 수(머리 정보만), 긴 변 초과, 잘린 파일,
해시 불일치, 경로 조작 번호. 가짜 대기열(FakeQueue)과 실제 대기열(ds_queue.py, 127.0.0.1) 둘 다로 시험합니다.
실제 PSD 그림 교체(빨강 → 파랑)는 Chromium·Ghostscript가 있을 때만(DS_CHROMIUM) 돌고, 없으면 건너뛴 이유가 보입니다.
"""
import hashlib, io, json, os, re, shutil, struct, subprocess, sys, time, zlib
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_worker_flow import DW, JID, env, job  # noqa: E402,F401  (env는 pytest 준비물, DW는 env가 쓰는 같은 모듈)
from test_worker_lib import TOOLS  # noqa: E402
AID = 'A' + '0123456789ABCDEF01234567'
AID2 = 'A' + 'FEDCBA987654321076543210'


# ------------------------------------------------------------ 합성 그림
def png_bytes(w=40, h=30, color=(20, 40, 220), mode='RGB'):
    from PIL import Image
    b = io.BytesIO()
    Image.new(mode, (w, h), color).save(b, 'PNG')
    return b.getvalue()


def jpeg_bytes(w=40, h=30, color=(20, 40, 220), mode='RGB'):
    from PIL import Image
    b = io.BytesIO()
    Image.new(mode, (w, h), color).save(b, 'JPEG', quality=95)
    return b.getvalue()


def noise(fmt, w=300, h=200):
    from PIL import Image
    b = io.BytesIO()
    Image.frombytes('RGB', (w, h), os.urandom(w * h * 3)).save(b, fmt)
    return b.getvalue()


def png_header_only(w, h):
    """머리 정보에만 큰 크기를 적은 PNG(실제 화소 데이터 없음)"""
    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(b'')) + chunk(b'IEND', b''))


def img_job(aid=AID, jid=JID, name='photo'):
    return job(jid=jid, pid='P2', edits={'texts': [], 'images': [{'name': name, 'asset_id': aid}]})


def imgs_seen(env):
    p = env.path / 'imgs.jsonl'
    return [json.loads(x) for x in p.read_text(encoding='utf8').splitlines()] if p.exists() else []


@pytest.fixture
def aenv(env, monkeypatch):
    monkeypatch.setenv('STUB_IMGS', str(env.path / 'imgs.jsonl'))
    return env


# ------------------------------------------------------------ 정상 경로
@pytest.mark.parametrize('data, ext', [(png_bytes(), '.png'), (jpeg_bytes(), '.jpg'),
                                       (jpeg_bytes(mode='CMYK', color=(200, 120, 0, 0)), '.jpg')],
                         ids=['png', 'jpeg', 'cmyk-jpeg'])
def test_asset_fetched_verified_linked_and_removed(aenv, data, ext):
    ctype = 'image/png' if ext == '.png' else 'image/jpeg'
    fq = aenv.fq([img_job()], assets={AID: dict(data=data, ctype=ctype)})
    assert aenv.worker(fq).run(once=True) == 0
    assert fq.fails == [] and len(fq.uploads) == 1 and aenv.renders() == 1
    seen = imgs_seen(aenv)
    assert len(seen) == 1 and seen[0]['name'] == 'photo'
    assert seen[0]['sha'] == hashlib.sha256(data).hexdigest()          # 받은 그대로(작업기는 다시 인코딩·변환하지 않음)
    f = Path(seen[0]['file'])
    assert f.name == AID + ext                                          # 확장자는 머리 바이트로 정함
    assert f.parent.name == 'assets' and f.parent.parent.parent == aenv.path / 'wtmp'   # 작업 임시 폴더 안
    assert not f.exists() and aenv.leftovers() == []                    # 끝나면 지워짐
    assert fq.asset_gets == [AID]
    get = [c for c in fq.calls if c[0] == 'GET']
    assert get == [('GET', '/api/worker/assets/' + AID)]


def test_dropped_download_is_transient_and_retried(aenv):
    data = png_bytes(300, 200)
    fq = aenv.fq([img_job()], assets={AID: dict(data=data, drop=1)})   # 첫 번째는 중간에 끊김
    aenv.worker(fq).run(once=True)
    assert fq.asset_gets == [AID, AID] and fq.fails == [] and len(fq.uploads) == 1
    assert aenv.renders() == 1 and aenv.leftovers() == []


def test_server_error_retried_then_failed(aenv):
    fq = aenv.fq([img_job()], assets={AID: dict(data=png_bytes(), code=503)})
    aenv.worker(fq).run(once=True)
    assert len(fq.asset_gets) == 4 and aenv.renders() == 0 and fq.uploads == []
    assert len(fq.fails) == 1 and '4회 시도 후 실패' in fq.fails[0][1]['error']
    assert aenv.leftovers() == []


# ------------------------------------------------------------ 거부(재시도 없음, 렌더 없음)
BIG = png_header_only(100000, 100000)
CASES = {
    'not-found': (None, '그림을 찾을 수 없습니다'),
    'hash-mismatch': (dict(data=png_bytes(), sha='0' * 64), '해시가 맞지 않습니다'),
    'no-hash-header': (dict(data=png_bytes(), sha=None), '해시 정보가 없습니다'),
    'html-as-png': (dict(data=b'<html><script>alert(1)</script></html>', ctype='image/png'), 'PNG, JPEG만'),
    'jpeg-claimed-png': (dict(data=jpeg_bytes(), ctype='image/png'), '알린 형식과 다릅니다'),
    'wrong-content-type': (dict(data=png_bytes(), ctype='text/html'), 'PNG·JPEG가 아닌'),
    'svg': (dict(data=b'<svg xmlns="http://www.w3.org/2000/svg"/>', ctype='image/png'), 'PNG, JPEG만'),
    'pdf-as-jpeg': (dict(data=b'%PDF-1.4\n1 0 obj<<>>endobj', ctype='image/jpeg'), 'PNG, JPEG만'),
    'huge-pixels-header': (dict(data=BIG), '화소'),
    'long-side-10001': (dict(data=png_bytes(10001, 2)), '화소'),
    'truncated-png': (dict(data=noise('PNG')[:20000]), '깨졌거나'),        # 머리 정보는 멀쩡, 데이터가 잘림
    'truncated-jpeg': (dict(data=noise('JPEG')[:8000], ctype='image/jpeg'), '깨졌거나'),
}


@pytest.mark.parametrize('case', sorted(CASES))
def test_bad_assets_rejected_without_retry(aenv, case):
    a, why = CASES[case]
    fq = aenv.fq([img_job()], assets={} if a is None else {AID: a})
    aenv.worker(fq).run(once=True)
    assert aenv.renders() == 0 and fq.uploads == []
    assert len(fq.fails) == 1 and why in fq.fails[0][1]['error'], fq.fails
    assert '그림 편집 실패' in fq.fails[0][1]['error'] and fq.fails[0][1]['hold'] is False
    assert len(fq.asset_gets) <= 1                                     # 재시도 없음
    assert aenv.leftovers() == []                                      # 받은 조각도 지워짐


def test_size_limit_from_config_checked_before_body(aenv, monkeypatch):
    monkeypatch.setenv('DS_IMAGE_MAX_BYTES', '1000')
    fq = aenv.fq([img_job()], assets={AID: dict(data=png_bytes(300, 300, (1, 2, 3)) + b'\0' * 2000)})
    aenv.worker(fq).run(once=True)
    assert len(fq.fails) == 1 and '너무 큽니다' in fq.fails[0][1]['error'] and aenv.renders() == 0
    assert aenv.leftovers() == []


def test_pixel_limit_from_config(aenv, monkeypatch):
    monkeypatch.setenv('DS_IMAGE_MAX_PIXELS', '1000')
    fq = aenv.fq([img_job()], assets={AID: dict(data=png_bytes(40, 30))})   # 1200화소
    aenv.worker(fq).run(once=True)
    assert len(fq.fails) == 1 and '화소' in fq.fails[0][1]['error'] and aenv.renders() == 0


def test_huge_header_rejected_before_decoding_memory(tmp_path):
    """10만×10만이라고 적힌 PNG: 디코딩 전에 거부(별도 프로세스에서 최대 메모리 증가를 잰다)"""
    p = tmp_path / ('%s.png' % AID)
    p.write_bytes(BIG)
    code = r'''
import resource, sys, importlib.util
spec = importlib.util.spec_from_file_location('w', sys.argv[1]); w = importlib.util.module_from_spec(spec); spec.loader.exec_module(w)
from PIL import Image
r0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
W = w.Worker.__new__(w.Worker); W.image_max_side = 10000
try:
    W.verify_image(sys.argv[2], 'PNG'); print('ACCEPTED')
except w.Permanent as e:
    print('REJECTED', e)
print('DELTA_KB', resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - r0)
'''
    r = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(TOOLS / 'ds_worker.py'), str(p)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    out = r.stdout.decode('utf8', 'replace')
    assert 'REJECTED' in out and '화소' in out, out
    assert int(re.search(r'DELTA_KB (\d+)', out).group(1)) < 50 * 1024, out   # 50MB 미만(디코딩했다면 수십 GB)


@pytest.mark.parametrize('bad', ['../../etc/passwd', 'A12345678/../../x', 'A1234567%2F..', '..', 'a' + '0' * 24,
                                 AID + '.png', AID + '/'])
def test_path_manipulating_asset_ids_never_fetched(aenv, bad):
    fq = aenv.fq([img_job(aid=bad)], assets={AID: dict(data=png_bytes())})
    aenv.worker(fq).run(once=True)
    assert fq.asset_gets == [] and not [c for c in fq.calls if c[0] == 'GET']
    assert len(fq.fails) == 1 and '명세 오류' in fq.fails[0][1]['error'] and aenv.renders() == 0
    # 명세 검증을 건너뛰고 직접 불러도 같은 결과(2중 방어)
    w = aenv.worker(fq)
    work = aenv.path / 'wtmp' / 'direct'
    work.mkdir()
    with pytest.raises(DW.Permanent):
        w.fetch_asset(bad, str(work))
    assert fq.asset_gets == [] and not (aenv.path / 'etc').exists()
    shutil.rmtree(work)


def test_ai_products_reject_image_edits_before_fetch(aenv):
    cat = json.loads(aenv.catalog.read_text(encoding='utf8'))
    cat['P3'] = {'primary': 'ai', 'sources': {'ai': {'path': cat['P1']['path']}}, 'trim_mm': [180, 30],
                 'editable': {'texts': ['텍스트 2'], 'images': []}}
    aenv.catalog.write_text(json.dumps(cat, ensure_ascii=False), encoding='utf8')
    os.utime(aenv.catalog, ns=(time.time_ns() + 10 ** 9, time.time_ns() + 10 ** 9))
    jobs = [job(pid='P1', edits={'images': [{'name': 'Layer 1', 'asset_id': AID}]}),
            job(jid=JID[:-1] + 'C', pid='P3', edits={'images': [{'name': 'Layer 1', 'asset_id': AID}]})]
    fq = aenv.fq(jobs, assets={AID: dict(data=png_bytes())})
    aenv.worker(fq).run(once=True)
    assert fq.asset_gets == [] and aenv.renders() == 0 and len(fq.fails) == 2
    assert all('명세 오류' in f[1]['error'] for f in fq.fails)
    assert '편집할 수 없는 그림' in fq.fails[1][1]['error']


def test_lease_lost_during_fetch_stops_and_cleans(aenv):
    fq = aenv.fq([], assets={AID: dict(data=png_bytes(800, 800, (9, 9, 9)))})
    w = aenv.worker(fq)
    work = aenv.path / 'wtmp' / 'dsw_x'
    work.mkdir()

    class HB:
        class lost:
            @staticmethod
            def is_set():
                return True
    with pytest.raises(DW.LeaseLost):
        w.fetch_asset(AID, str(work), HB())
    assert list((work / 'inbox').iterdir()) == [] and not (work / 'assets').exists()
    shutil.rmtree(work)


# ------------------------------------------------------------ 점유 연장(heartbeat) 계약
def test_heartbeat_contract_and_bad_reply(aenv, monkeypatch):
    monkeypatch.setenv('DS_LEASE_SEC', '600')
    fq = aenv.fq([])
    w = aenv.worker(fq)
    assert w.heartbeat([JID]) == 'ok' and w.hb_supported is True
    assert fq.beats[-1] == {'worker': w.name, 'jobs': [JID]}
    fq_bad = aenv.fq([], hb='bad')                       # 200이지만 {"ok":true}가 아님: 연장됐다고 믿지 않는다
    w2 = aenv.worker(fq_bad)
    assert w2.heartbeat([JID]) == 'error' and w2.hb_supported is None and w2.effective_timeout() == 480


def test_heartbeat_autodetect_upgrade(aenv, monkeypatch):
    """서버가 처음엔 404(옛 판) → 렌더 제한 축소. 서버를 올리면 다음 작업에서 저절로 연장 방식으로"""
    monkeypatch.setenv('DS_LEASE_SEC', '600')
    fq = aenv.fq([job()], hb='none')
    w = aenv.worker(fq)
    w.run(once=True)
    assert w.hb_supported is False and w.effective_timeout() == 480 and len(fq.uploads) == 1
    n = len(fq.beats)
    w.run(once=True)                                     # 대기 작업 없음: 옛 서버에는 생존 신호를 보내지 않음
    assert len(fq.beats) == n
    fq.hb = 'ok'
    jid2 = JID[:-1] + 'C'
    fq.jobs.append(job(jid=jid2))
    w.run(once=True)
    assert w.hb_supported is True and w.effective_timeout() == 1800 + DW.RENDER_GRACE_SEC and len(fq.uploads) == 2
    assert {'worker': w.name, 'jobs': [jid2]} in fq.beats


def test_lost_during_upload_aborts_stream(aenv, monkeypatch):
    """업로드 도중 lost가 오면 그 자리에서 멈춘다(남은 바이트를 보내지 않음)"""
    monkeypatch.setenv('DS_WORKER_HEARTBEAT_SEC', '0.05')
    fq = aenv.fq([], hb='lost_on_upload')
    fq.slow_put = True
    w = aenv.worker(fq)
    folder = aenv.out / '2026' / '12' / JID
    folder.mkdir(parents=True)
    data = b'%PDF-1.4\n' + os.urandom(24 << 20)
    (folder / 'print.pdf').write_bytes(data)
    (folder / 'meta.json').write_text(json.dumps({'status': 'ready', 'sha256': hashlib.sha256(data).hexdigest()}))
    assert w.heartbeat([JID]) == 'ok'
    hb = DW.Heartbeat(w, JID)
    hb.start()
    try:
        t0 = time.time()
        with pytest.raises(DW.LeaseLost):
            w.upload(JID, str(folder), hb)
        assert time.time() - t0 < 20
    finally:
        hb.stop()
    # 가짜 대기열은 소켓 버퍼에 남은 본문을 마저 읽고 EOF를 본 뒤에야 partial에 기록한다(0.4~0.6초, 부하에 따라 더) — 고정 대기 대신 기다림
    deadline = time.time() + 30
    while not fq.partial and time.time() < deadline:
        time.sleep(0.05)
    assert fq.uploads == [] and fq.partial and fq.partial[0][0] < fq.partial[0][1]


def test_lost_before_upload_never_puts(aenv, monkeypatch):
    monkeypatch.setenv('STUB_MODE', 'sleep:1')
    fq = aenv.fq([img_job()], hb='lost', assets={AID: dict(data=png_bytes())})
    w = aenv.worker(fq)
    assert w.process(img_job()) == 'lost'
    assert not [c for c in fq.calls if c[0] == 'PUT'] and fq.fails == [] and aenv.leftovers() == []


# ------------------------------------------------------------ 실제 대기열(ds_queue.py)과 함께
def _queue_with_images(tmp_path, editable_images=('photo',), **env):
    from test_queue_lib import QServer
    tmp_path.mkdir(parents=True, exist_ok=True)
    cat = tmp_path / 'cat_public.json'
    cat.write_text(json.dumps({'P2': {'editable': {'texts': ['title'], 'images': list(editable_images)}}}), 'utf8')
    return QServer(tmp_path, DS_IMAGE_EDITS=1, DS_CATALOG_PUBLIC=cat, **env)


def _upload_asset(srv, m, data):
    r = srv.req('POST', '/api/assets', data, m.h(True, **{'Content-Type': 'application/octet-stream'}))
    assert r.status in (200, 201), (r.status, r.body)
    return r.json()['asset_id']


def _stored_print(srv, aid):
    fs = [p for p in (srv.data / 'assets').rglob(aid + '.print.*') if p.is_file()]
    assert len(fs) == 1, fs
    return fs[0]


def test_real_queue_asset_flows_to_render_job(aenv, tmp_path):
    srv = _queue_with_images(tmp_path / 'q')
    try:
        m = srv.login('m1')
        aid = _upload_asset(srv, m, jpeg_bytes(120, 80, (10, 30, 200)))      # 서버가 다시 인코딩해 보관
        r = m.submit({'product_id': 'P2', 'edits': {'images': [{'name': 'photo', 'asset_id': aid}]}, 'print': {'bleed_mm': 0}})
        assert r.status == 201, r.body
        jid = r.json()['id']
        w = DW.Worker('http://127.0.0.1:%d' % srv.port, str(aenv.catalog), str(aenv.out), render=aenv.stub,
                      tmp_dir=str(aenv.path / 'wtmp'), sleep=lambda s: None, token=srv.keys['DS_WORKER_TOKEN'],
                      log=lambda *a: aenv.logs.append(' '.join(map(str, a))))
        assert w.run(once=True) == 0, aenv.logs[-5:]
        st = m.status(jid).json()
        assert st['status'] == 'ready', (st, aenv.logs[-5:])
        seen = imgs_seen(aenv)
        assert len(seen) == 1 and seen[0]['sha'] == hashlib.sha256(_stored_print(srv, aid).read_bytes()).hexdigest()
        assert aenv.leftovers() == [] and not Path(seen[0]['file']).exists()
        # 끝난 작업의 그림은 대기열이 더 주지 않는다(작업기가 다시 받으려 해도 404 → 재시도 없는 실패)
        work = aenv.path / 'wtmp' / 'after'
        work.mkdir()
        with pytest.raises(DW.Permanent):
            w.fetch_asset(aid, str(work))
        shutil.rmtree(work)
    finally:
        srv.stop()


def test_real_queue_other_members_asset_is_not_reachable(aenv, tmp_path):
    srv = _queue_with_images(tmp_path / 'q')
    try:
        a, b = srv.login('m1'), srv.login('m2')
        aid_b = _upload_asset(srv, b, png_bytes())
        r = a.submit({'product_id': 'P2', 'edits': {'images': [{'name': 'photo', 'asset_id': aid_b}]}})
        assert r.status == 404                                                # 남의 그림으로는 접수 자체가 안 됨
        w = DW.Worker('http://127.0.0.1:%d' % srv.port, str(aenv.catalog), str(aenv.out), render=aenv.stub,
                      tmp_dir=str(aenv.path / 'wtmp'), sleep=lambda s: None, token=srv.keys['DS_WORKER_TOKEN'], log=lambda *a: None)
        work = aenv.path / 'wtmp' / 'x'
        work.mkdir()
        with pytest.raises(DW.Permanent):                                     # rendering 작업이 쓰지 않는 그림 = 404
            w.fetch_asset(aid_b, str(work))
        shutil.rmtree(work)
    finally:
        srv.stop()


# ------------------------------------------------------------ 실제 렌더: PSD 그림 레이어 빨강 → 파랑
def _make_psd(path):
    from PIL import Image
    from psd_tools import PSDImage
    psd = PSDImage.new('RGB', (600, 300), color=(255, 255, 255))
    psd.create_pixel_layer(Image.new('RGB', (600, 300), (255, 255, 255)), name='background', top=0, left=0)
    psd.create_pixel_layer(Image.new('RGB', (200, 150), (230, 20, 20)), name='photo', top=120, left=360)
    psd.save(str(path))


def _cmyk_at(pdf, fx, fy, tmp):
    tif = Path(tmp) / 'r.tif'
    subprocess.run(['gs', '-q', '-dNOPAUSE', '-dBATCH', '-dSAFER', '-sDEVICE=tiff32nc', '-r72',
                    '-sOutputFile=%s' % tif, str(pdf)], check=True, timeout=120)
    from PIL import Image
    with Image.open(tif) as im:
        assert im.mode == 'CMYK'
        return im.getpixel((int(im.width * fx), int(im.height * fy)))


def test_real_psd_image_swap_red_to_blue(tmp_path, monkeypatch):
    import conftest
    if not conftest.have('gs', 'pdffonts', 'pdfimages'):
        pytest.skip('렌더에 필요한 gs 또는 poppler-utils 없음')
    conftest.require_chromium()
    pytest.importorskip('psd_tools')
    src = tmp_path / 'red.psd'
    _make_psd(src)
    cat = tmp_path / 'catalog.json'
    cat.write_text(json.dumps({'P2': {'primary': 'psd', 'sources': {'psd': {'path': str(src)}}, 'trim_mm': [50.8, 25.4],
                                      'editable': {'texts': [], 'images': ['photo']}}}), 'utf8')
    srv = _queue_with_images(tmp_path / 'q', editable_images=('photo',))
    for k in ('DS_WORKER_RETRY_DELAYS', 'DS_LEASE_SEC', 'DS_WORKER_ASSET_DIR'):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv('DS_WORKER_RETRY_DELAYS', '0')
    (tmp_path / 'wtmp').mkdir()
    try:
        m = srv.login('m1')
        aid = _upload_asset(srv, m, png_bytes(400, 300, (20, 40, 220)))
        r = m.submit({'product_id': 'P2', 'edits': {'images': [{'name': 'photo', 'asset_id': aid}]}, 'print': {'bleed_mm': 0}})
        assert r.status == 201, r.body
        jid = r.json()['id']
        logs = []
        w = DW.Worker('http://127.0.0.1:%d' % srv.port, str(cat), str(tmp_path / 'out'), tmp_dir=str(tmp_path / 'wtmp'),
                      token=srv.keys['DS_WORKER_TOKEN'], sleep=lambda s: None, log=lambda *a: logs.append(' '.join(map(str, a))))
        assert w.run(once=True) == 0
        st = m.status(jid).json()
        assert st['status'] == 'ready', (st, logs[-8:])
        pdf = next((tmp_path / 'out').glob('*/*/%s/print.pdf' % jid))
        meta = json.loads((pdf.parent / 'meta.json').read_text(encoding='utf8'))
        c, mg, y, k = _cmyk_at(pdf, 460 / 600, 195 / 300, tmp_path)          # 그림 레이어 가운데
        assert c > 150 and y < 60, ('파랑이 아님', (c, mg, y, k), meta.get('warnings'))
        bc, bm, by, bk = _cmyk_at(pdf, 100 / 600, 60 / 300, tmp_path)       # 배경은 흰색 그대로
        assert max(bc, bm, by, bk) < 30
        assert os.listdir(tmp_path / 'wtmp') == []
        print('그림 영역 CMYK', (c, mg, y, k), 'psd_eff_ppi', meta.get('psd_eff_ppi'),
              [p for p in meta.get('preflight', []) if '해상도' in str(p.get('item'))])
    finally:
        srv.stop()
