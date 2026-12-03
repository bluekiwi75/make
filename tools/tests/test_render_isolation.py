"""A19: 렌더 과정 격리 — Chromium 네트워크·스크립트 차단과 파일 범위, 자원 한도, 임시 폴더 정리, 결과 크기 상한,
회원 그림 화소 한도. 그리고 작업기와의 약속인 --result-json.

확인하지 못한 것(이 환경 한계): systemd 설정(원본 읽기 전용, 홈·시스템 쓰기 금지, NoNewPrivileges, 전용 임시 폴더)은
이 컨테이너에 systemd가 없어 실제로 걸어 보지 못했다. Chromium 샌드박스는 root로 돌면 꺼진다(auto).
"""
import json, os, struct, subprocess, sys, time, zlib

import pytest

import ds_config
import ds_spec
import render_job
from conftest import TOOLS, ai_job, chromium_reason, needs_render, psd_job, require_chromium, run_render

CFG = ds_config.load({})


def test_chromium_blocks_network_outside_files_and_scripts(tmp_path):
    require_chromium()
    jail = tmp_path / 'jail'; jail.mkdir()
    outside = tmp_path / 'outside.png'               # 작업 폴더 밖 그림(원본 폴더 흉내)
    from PIL import Image
    Image.new('RGB', (20, 20), (255, 0, 0)).save(outside)
    Image.new('RGB', (20, 20), (0, 255, 0)).save(jail / 'in.png')
    html = ('<!doctype html><title>T</title><img id=a src="in.png"><img id=b src="file://%s">'
            '<img id=c src="http://127.0.0.1:9/x.png"><img id=d src="https://example.com/x.png">'
            '<link rel=stylesheet href="http://127.0.0.1:9/s.css"><script>document.title="JS"</script>' % outside)
    (jail / 'p.html').write_text(html, encoding='utf8')
    r = render_job.chromium_pdf(str(jail / 'p.html'), str(jail / 'o.pdf'), 2, 2, str(jail), CFG,
                                evaluate='() => [document.title, ...[...document.images].map(i => i.id + ":" + i.naturalWidth)]')
    title, *imgs = r['eval']
    assert title == 'T'                                              # 페이지 스크립트는 실행되지 않음
    assert imgs == ['a:20', 'b:0', 'c:0', 'd:0']                    # 작업 폴더 안 그림만 읽힘
    bl = ' '.join(r['blocked'])
    assert str(outside) in bl and '127.0.0.1:9/x.png' in bl and 'example.com' in bl and 's.css' in bl
    assert os.path.exists(jail / 'o.pdf')


def test_chromium_args_and_sandbox_rule():
    a = ' '.join(render_job.chromium_args())
    assert '--host-resolver-rules=MAP * ~NOTFOUND' in a and '--proxy-server=127.0.0.1:9' in a
    assert render_job.chromium_sandbox(dict(CFG, chromium_sandbox='on')) is True
    assert render_job.chromium_sandbox(dict(CFG, chromium_sandbox='off')) is False
    assert render_job.chromium_sandbox(dict(CFG, chromium_sandbox='auto')) is (os.geteuid() != 0)


@needs_render
def test_member_text_html_is_escaped_and_no_request(fx, tmp_path):
    require_chromium()
    job = psd_job(fx)
    job['edits']['texts'] = [{'name': 'title', 'text': '<img src="http://127.0.0.1:9/x.png">'}]
    rc, out, meta, folder = run_render(job, tmp_path)
    assert meta['isolation_blocked'] == 0                        # 글자가 태그로 해석되지 않아 요청 자체가 없음
    assert meta['isolation']['chromium_js'] is False and meta['isolation']['chromium_network'] == 'blocked'


def _png_header_only(path, w, h):
    """IHDR만 있는(화소 데이터가 거의 없는) PNG: 크기를 10만x10만이라고 적은 파일"""
    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    data = b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) + \
        chunk(b'IDAT', zlib.compress(b'\0' * 100)) + chunk(b'IEND', b'')
    open(path, 'wb').write(data)
    return path


def test_pixel_bomb_png_refused_before_decoding(tmp_path):
    p = _png_header_only(str(tmp_path / 'bomb.png'), 100000, 100000)
    import resource
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    with pytest.raises(ds_spec.SpecError, match='화소'):
        ds_spec.check_image_file(p, CFG)
    assert resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before < 200 * 1024    # 200MB도 쓰지 않음(KB 단위)


@needs_render
def test_pixel_bomb_in_render_job(fx, tmp_path):
    require_chromium()
    job = psd_job(fx)
    job['edits']['images'] = [{'name': 'photo', 'file': _png_header_only(str(tmp_path / 'bomb.png'), 100000, 100000)}]
    rc, out, meta, folder = run_render(job, tmp_path)
    assert rc == 2 and meta['status'] == 'fail' and '화소' in meta['error']


def _limits_child(code, env):
    e = dict(os.environ, **env)
    return subprocess.run([sys.executable, '-I', '-c', 'import sys; sys.path.insert(0, %r)\nimport ds_config, render_job\n'
                           'render_job.apply_limits(ds_config.load())\n' % TOOLS + code],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e, timeout=60)


def test_memory_and_time_limits():
    r = _limits_child('x = bytearray(600 << 20)\nprint("allocated")', {'DS_RENDER_MAX_MEM_MB': '300'})
    assert b'MemoryError' in r.stdout and b'allocated' not in r.stdout
    t0 = time.time()
    r = _limits_child('import time\ntime.sleep(30)', {'DS_RENDER_TIMEOUT': '1'})
    assert b'RetryableError' in r.stdout and time.time() - t0 < 20


@needs_render
def test_chromium_runs_under_memory_limit(fx, tmp_path):
    """RLIMIT_DATA(자식이 물려받음) 아래에서도 Chromium이 뜬다(RLIMIT_AS면 Chromium이 뜨지 못함)"""
    require_chromium()
    rc, out, meta, folder = run_render(psd_job(fx), tmp_path, env={'DS_RENDER_MAX_MEM_MB': '2048'})
    assert rc == 0, out
    assert meta['isolation']['mem_limit_mb'] == 2048


@needs_render
def test_gs_timeout_is_retryable(fx, tmp_path):
    res = str(tmp_path / 'r.json')
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_GS_TIMEOUT': '0'}, args=['--result-json', res])
    assert rc == 2 and meta['status'] == 'fail' and meta['retryable'] is True and '시간 초과' in meta['error']
    assert json.load(open(res))['retryable'] is True


@needs_render
def test_output_size_cap(fx, tmp_path):
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, env={'DS_MAX_OUTPUT_MB': '0.001'})
    assert rc == 2 and '너무 큽니다' in meta['error'] and not os.path.exists(os.path.join(folder, 'print.pdf'))


@needs_render
def test_work_dir_cleaned_and_stale_removed(fx, tmp_path):
    work = tmp_path / 'work'; work.mkdir()
    old = work / 'ds_old'; old.mkdir(); (old / 'x').write_text('x')
    t = time.time() - 48 * 3600
    os.utime(old, (t, t))
    recent = work / 'ds_recent'; recent.mkdir()
    other = work / 'dsw_worker'; other.mkdir(); os.utime(other, (t, t))      # 작업기의 폴더(이름이 다름)는 건드리지 않음
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, args=['--work', str(work)])
    assert rc == 0, out
    assert sorted(os.listdir(work)) == ['ds_recent', 'dsw_worker']
    # 실패해도 임시 폴더는 지운다
    rc, out, meta, folder = run_render(ai_job(fx, edits={'texts': [{'name': '없는 이름', 'text': 'x'}]}), tmp_path, args=['--work', str(work)])
    assert rc == 2 and sorted(os.listdir(work)) == ['ds_recent', 'dsw_worker']


# ------------------------------------------------------------ --result-json (작업기와의 약속)
KEYS = {'job_id', 'status', 'folder', 'pdf', 'meta', 'error'}


def _res(tmp_path, job, env=None, raw=None):
    res = str(tmp_path / 'res.json')
    if raw is not None:
        jp = tmp_path / 'raw.json'; jp.write_bytes(raw)
        r = subprocess.run([sys.executable, '-I', os.path.join(TOOLS, 'render_job.py'), str(jp), '--out', str(tmp_path / 'out'),
                            '--result-json', res], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
        return r.returncode, json.load(open(res))
    rc, out, meta, folder = run_render(job, tmp_path, env=env, args=['--result-json', res])
    return rc, json.load(open(res))


@needs_render
def test_result_json_ready(fx, tmp_path):
    rc, d = _res(tmp_path, ai_job(fx, job_id='DS-20261203-AAAAAAAAAAAA'))
    assert rc == 0 and KEYS <= set(d)
    assert d['job_id'] == 'DS-20261203-AAAAAAAAAAAA' and d['status'] == 'ready' and d['error'] is None
    assert os.path.isabs(d['folder']) and d['pdf'] == os.path.join(d['folder'], 'print.pdf') and os.path.exists(d['pdf'])
    assert d['meta'] == os.path.join(d['folder'], 'meta.json') and json.load(open(d['meta']))['status'] == 'ready'


@needs_render
def test_result_json_hold(fx, tmp_path):
    require_chromium()
    rc, d = _res(tmp_path, psd_job(fx, size={'w_mm': 127.0}))
    assert rc == 2 and d['status'] == 'hold' and d['pdf'] is None and os.path.exists(d['meta'])
    assert os.path.exists(os.path.join(d['folder'], 'print_HOLD.pdf'))


@needs_render
def test_result_json_fail(fx, tmp_path):
    rc, d = _res(tmp_path, ai_job(fx), env={'DS_MAX_TAC': 'lots'})
    assert rc == 2 and d['status'] == 'fail' and 'ConfigError' in d['error'] and d['pdf'] is None and os.path.exists(d['meta'])


@pytest.mark.parametrize('raw', [b'{not json', b'{"job_id": "../../etc", "source": {}}', b'[1, 2]', b'{"job_id": "J1", "x": NaN}'])
def test_result_json_early_errors(tmp_path, raw):
    rc, d = _res(tmp_path, None, raw=raw)
    assert rc == 2 and d['status'] == 'fail' and d['folder'] is None and d['pdf'] is None and d['meta'] is None
    assert d['error'] and KEYS <= set(d)
    assert not os.path.exists(tmp_path / 'out')                     # 결과 폴더를 만들기 전에 끝남(R10)


@needs_render
def test_stdout_line_unchanged(fx, tmp_path):
    """옛 작업기가 읽는 출력 문장 '작업 … -> 폴더'는 그대로"""
    rc, out, meta, folder = run_render(ai_job(fx), tmp_path, args=['--result-json', str(tmp_path / 'r.json')])
    assert rc == 0 and folder and os.path.isdir(folder)
