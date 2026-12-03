"""작업기: 렌더 필수 설정 시작 점검(DS_ICC), result-json의 retryable, --work 전용 폴더 (wave2-R "다른 파일" 1·2번).

- DS_ICC가 없거나 틀리면 작업기는 작업을 하나도 가져오지 않고 이유를 알리며 끝난다(회원 작업을 실패시키지 않음).
- 재시도 여부는 render_job이 결과 파일에 적은 retryable을 따른다(오류 문장과 무관). 실제 render_job으로도 확인.
- 렌더는 작업 전용 폴더(--work / DS_WORKER_WORK, 기본 <state>/work) 안의 dsw_…/render 로 실행되고, 끝나면 비워진다.
  강제 종료로 남은 오래된 dsw_…는 시작 때 지운다.
- 작업기의 강제 종료 시간은 렌더 자체 상한(DS_RENDER_TIMEOUT)보다 길다.
"""
import json, os, stat, subprocess, sys, time
from pathlib import Path

import pytest

from conftest import GS_CMYK_ICC, needs_render
from test_worker_flow import DW, JID, env, job  # noqa: F401  (env는 pytest 준비물)
from test_worker_lib import FakeQueue

TOOLS = Path(__file__).resolve().parent.parent
needs_icc = pytest.mark.skipif(not os.path.exists(GS_CMYK_ICC), reason='Ghostscript 기본 CMYK ICC 없음')


def rgb_icc(path):
    from PIL import ImageCms
    p = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB'))
    path.write_bytes(p.tobytes())
    return path


# ------------------------------------------------------------ 시작 점검
@needs_icc
def test_check_render_env_cases(tmp_path):
    ok, w = DW.check_render_env({'DS_ICC': GS_CMYK_ICC, 'DS_ICC_DEV': '1'})
    assert ok['icc'] == GS_CMYK_ICC and len(w) == 1 and 'DS_ICC_DEV=1' in w[0]          # A38: 해시 고정 없음 경고
    cases = [({}, 'DS_ICC 가 설정되지 않았습니다'),
             ({'DS_ICC': str(tmp_path / 'none.icc')}, 'DS_ICC 파일이 없습니다'),
             ({'DS_ICC': str(rgb_icc(tmp_path / 'srgb.icc'))}, 'CMYK 프로파일이 아닙니다'),
             ({'DS_ICC': str(tmp_path / 'junk.icc')}, 'ICC 프로파일이 아닙니다'),
             ({'DS_ICC': GS_CMYK_ICC, 'DS_PDFX': 'zz'}, '렌더 설정 오류')]
    (tmp_path / 'junk.icc').write_bytes(os.urandom(300))
    for e, msg in cases:
        with pytest.raises(SystemExit) as ei:
            DW.check_render_env(e)
        assert msg in str(ei.value), (e, ei.value)
    # 시험용 허용: 경고만(D29: DS_ICC_DEV=1과 함께일 때만)
    cfg, w = DW.check_render_env({'DS_ALLOW_NO_ICC': '1', 'DS_ICC_DEV': '1'})
    assert cfg['icc'] is None and w and '시험용' in w[0]
    # pdfx none이면 ICC가 필요 없다(render_job과 같은 조건)
    assert DW.check_render_env({'DS_PDFX': 'none'})[1] == []


@pytest.mark.skipif(os.geteuid() == 0, reason='root는 권한 600 파일도 읽을 수 있음')
def test_check_render_env_unreadable(tmp_path):
    p = tmp_path / 'c.icc'
    p.write_bytes(Path(GS_CMYK_ICC).read_bytes())
    p.chmod(0)
    with pytest.raises(SystemExit) as ei:
        DW.check_render_env({'DS_ICC': str(p)})
    assert '읽을 수 없습니다' in str(ei.value)


def test_worker_refuses_to_start_without_icc_and_claims_nothing(env, monkeypatch):
    monkeypatch.delenv('DS_ICC', raising=False)
    monkeypatch.delenv('DS_ALLOW_NO_ICC', raising=False)
    fq = env.fq([job()])
    with pytest.raises(SystemExit) as ei:
        env.worker(fq)
    assert 'DS_ICC' in str(ei.value)
    assert fq.calls == [] and env.renders() == 0


def test_cli_exits_with_clear_message_without_icc(env, tmp_path):
    fq = env.fq([job()])
    e = {k: v for k, v in os.environ.items() if not k.startswith('DS_')}
    e.update(DS_WORKER_TOKEN='w' * 40, PYTHONDONTWRITEBYTECODE='1')
    r = subprocess.run([sys.executable, '-I', str(TOOLS / 'ds_worker.py'), '--server', fq.url, '--catalog', str(env.catalog),
                        '--out', str(tmp_path / 'o2'), '--once'], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e, timeout=60)
    out = r.stdout.decode('utf8', 'replace')
    assert r.returncode != 0 and 'DS_ICC 가 설정되지 않았습니다' in out and 'Traceback' not in out
    assert fq.calls == []


# ------------------------------------------------------------ 강제 종료 시간 > 렌더 자체 상한
def test_kill_timeout_longer_than_render_limit(env, monkeypatch):
    fq = env.fq([])
    w = env.worker(fq)
    assert w.render_limit == 1800 and w.render_timeout == 1800 + DW.RENDER_GRACE_SEC
    monkeypatch.setenv('DS_RENDER_TIMEOUT', '30')
    w = env.worker(fq)
    assert w.render_timeout == 30 + DW.RENDER_GRACE_SEC
    monkeypatch.setenv('DS_WORKER_RENDER_TIMEOUT', '20')
    env.logs.clear()
    w = env.worker(fq)
    assert w.render_timeout == 20 and any('렌더 자체 상한' in l for l in env.logs)


# ------------------------------------------------------------ retryable은 결과 파일을 따른다
def test_retryable_true_retries_even_if_message_looks_permanent(env, monkeypatch):
    monkeypatch.setenv('STUB_MODE', 'fail')
    monkeypatch.setenv('STUB_ERR', 'LayerError: 레이어 없음')
    monkeypatch.setenv('STUB_RETRY', '1')
    fq = env.fq([job()])
    env.worker(fq).run(once=True)
    assert env.renders() == 4 and len(fq.fails) == 1 and '4회 시도 후 실패' in fq.fails[0][1]['error']


def test_retryable_false_fails_once_even_if_message_looks_transient(env, monkeypatch):
    monkeypatch.setenv('STUB_MODE', 'fail')
    monkeypatch.setenv('STUB_ERR', 'TimeoutExpired: 메모리 부족처럼 보이는 문장')
    monkeypatch.setenv('STUB_RETRY', '0')
    fq = env.fq([job()])
    env.worker(fq).run(once=True)
    assert env.renders() == 1 and len(fq.fails) == 1 and '4회' not in fq.fails[0][1]['error']


# ------------------------------------------------------------ --work 전용 폴더
def test_default_work_dir_is_dedicated_and_render_runs_inside(env, monkeypatch, tmp_path):
    argv = tmp_path / 'argv.txt'
    monkeypatch.setenv('STUB_ARGV', str(argv))
    fq = env.fq([job()])
    w = DW.Worker(fq.url, str(env.catalog), str(env.out), render=env.stub, sleep=lambda s: None, log=lambda *a: None)
    wd = Path(w.tmp_dir)
    assert wd == env.out / '.ds_worker' / 'work' and stat.S_IMODE(wd.stat().st_mode) == 0o700
    assert w.run(once=True) == 0 and len(fq.uploads) == 1
    rec = [json.loads(l) for l in argv.read_text().splitlines()]
    assert rec and rec[0]['work_ok'] and Path(rec[0]['work']).parent.parent == wd     # <work>/dsw_…/render
    assert Path(rec[0]['work']).name == 'render' and Path(rec[0]['work']).parent.name.startswith('dsw_')
    assert list(wd.iterdir()) == []                                               # 끝나면 비워짐


def test_work_dir_option_env_and_cli(env, monkeypatch, tmp_path):
    monkeypatch.setenv('DS_WORKER_WORK', str(tmp_path / 'w_env'))
    fq = env.fq([])
    w = DW.Worker(fq.url, str(env.catalog), str(env.out), render=env.stub, log=lambda *a: None)
    assert w.tmp_dir == str(tmp_path / 'w_env')
    # 명령줄 --work
    argv = tmp_path / 'argv2.txt'
    fq2 = env.fq([job()])
    e = dict(os.environ, STUB_ARGV=str(argv), PYTHONDONTWRITEBYTECODE='1')
    e.pop('DS_WORKER_WORK')
    r = subprocess.run([sys.executable, '-I', str(TOOLS / 'ds_worker.py'), '--server', fq2.url, '--catalog', str(env.catalog),
                        '--out', str(tmp_path / 'o3'), '--work', str(tmp_path / 'w_cli'), '--render', env.stub, '--once'],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=e, timeout=60)
    assert r.returncode == 0, r.stdout.decode()
    assert json.loads(argv.read_text().splitlines()[0])['work'].startswith(str(tmp_path / 'w_cli') + os.sep)
    assert list((tmp_path / 'w_cli').iterdir()) == []


def test_work_dir_rejects_symlink_and_out(env, tmp_path):
    fq = env.fq([])
    real = tmp_path / 'real'; real.mkdir()
    link = tmp_path / 'link'; link.symlink_to(real)
    with pytest.raises(SystemExit, match='심볼릭'):
        DW.Worker(fq.url, str(env.catalog), str(env.out), render=env.stub, tmp_dir=str(link), log=lambda *a: None)
    with pytest.raises(SystemExit, match='결과 폴더'):
        DW.Worker(fq.url, str(env.catalog), str(env.out), render=env.stub, tmp_dir=str(env.out), log=lambda *a: None)


def test_stale_work_folders_removed_at_start(env, tmp_path):
    wd = tmp_path / 'wk'; wd.mkdir()
    old, new, other = wd / 'dsw_old', wd / 'dsw_new', wd / 'keep_me'
    for d in (old, new, other):
        d.mkdir()
        (d / 'job.json').write_text('{"edits": "회원 글자"}')
    t = time.time() - 25 * 3600
    os.utime(old, (t, t)); os.utime(other, (t, t))
    logs = []
    DW.Worker(env.fq([]).url, str(env.catalog), str(env.out), render=env.stub, tmp_dir=str(wd), log=lambda *a: logs.append(' '.join(map(str, a))))
    assert not old.exists() and new.exists() and other.exists()                 # dsw_만, 오래된 것만
    assert any('1개' in l for l in logs)


# ------------------------------------------------------------ 실제 render_job: retryable 참/거짓
@needs_render
@needs_icc
def test_real_render_timeout_is_retryable_and_bad_source_is_not(env, monkeypatch, tmp_path):
    """실제 render_job.py(합성 AI): DS_RENDER_TIMEOUT=1이면 결과 파일 retryable=참 → 재시도 상한까지,
    원본이 깨진 경우는 retryable=거짓 → 한 번에 실패. 작업기는 렌더를 강제로 끊지 않았다(렌더가 스스로 멈춤)."""
    import make_fixtures
    heavy = tmp_path / 'heavy.ai'          # 투명도 → 3600mm 평탄화: 1초 넘게 걸리는 실제 렌더
    make_fixtures.make_ai(str(heavy), transparent=True)
    cat = {'P1': {'type': 'ai', 'path': str(heavy)}, 'BAD': {'type': 'ai', 'path': str(env.path / 'src' / 'a.ai')}}
    cp = tmp_path / 'cat_real.json'
    cp.write_text(json.dumps(cat), 'utf8')
    monkeypatch.setenv('DS_RENDER_TIMEOUT', '1')
    monkeypatch.setenv('DS_WORKER_RETRY_DELAYS', '0,0,0')
    fq = FakeQueue([job(size={'w_mm': 3600})])
    logs = []
    try:
        w = DW.Worker(fq.url, str(cp), str(env.out), sleep=lambda s: None, token='w' * 40,
                      log=lambda *a: logs.append(' '.join(map(str, a))))
        assert w.render_timeout == 1 + DW.RENDER_GRACE_SEC
        assert w.run(once=True) == 0
        assert len(fq.fails) == 1 and '4회 시도 후 실패' in fq.fails[0][1]['error'] and '시간 초과' in fq.fails[0][1]['error'], (fq.fails, logs)
        assert sum('일시적 실패' in l for l in logs) == 4 and fq.uploads == []
        assert not any('렌더 시간 초과(%d초)' % w.render_timeout in l for l in logs)     # 작업기가 끊은 것이 아님
        metas = list(env.out.glob('*/*/%s/meta.json' % JID))
        assert metas and json.loads(metas[0].read_text())['retryable'] is True
        # 깨진 원본: 렌더가 retryable=거짓으로 실패 → 재시도 없이 실패 1번
        monkeypatch.setenv('DS_RENDER_TIMEOUT', '600')
        jb = 'DS-20261203-0000000000B2'
        fq.jobs.append(job(jb, pid='BAD'))
        logs.clear()
        w2 = DW.Worker(fq.url, str(cp), str(env.out), sleep=lambda s: None, token='w' * 40, log=lambda *a: logs.append(' '.join(map(str, a))))
        w2.run(once=True)
        f2 = [f for f in fq.fails if f[0] == jb]
        assert len(f2) == 1 and '회 시도 후 실패' not in f2[0][1]['error']
        assert not any('일시적 실패' in l for l in logs)
        m2 = list(env.out.glob('*/*/%s/meta.json' % jb))
        assert m2 and json.loads(m2[0].read_text())['retryable'] is False
        assert list(Path(w2.tmp_dir).iterdir()) == []
    finally:
        fq.stop()


def test_orphan_children_of_finished_render_are_killed(env, monkeypatch):
    """렌더가 정상 종료했는데 자식(예: Ghostscript)이 남았으면 작업기가 그 프로세스 그룹을 정리한다"""
    child = env.path / 'orphan.pid'
    monkeypatch.setenv('STUB_MODE', 'sleep:0:child')
    monkeypatch.setenv('STUB_CHILD', str(child))
    fq = env.fq([job()])
    assert env.worker(fq).run(once=True) == 0 and len(fq.uploads) == 1
    pid = int(child.read_text())
    deadline = time.time() + 5
    alive = True
    while time.time() < deadline:
        try:
            st = Path('/proc/%d/stat' % pid).read_text().split()[2]
            alive = st != 'Z'
        except OSError:
            alive = False
        if not alive:
            break
        time.sleep(0.1)
    assert not alive


# ------------------------------------------------------------ A38(D29): ICC 해시 고정과 시작 점검
def renamed_icc(path):
    """기본 CMYK 프로파일의 설명 글자 'Artifex'를 바꾼 사본(시험용 표식이 없는 '운영용 같은' 프로파일)"""
    d = Path(GS_CMYK_ICC).read_bytes().replace(b'Artifex', b'TestPrn')
    path.write_bytes(d)
    return path


@needs_icc
def test_icc_pin_start_check(tmp_path):
    import hashlib
    prod = str(renamed_icc(tmp_path / 'prod.icc'))
    good = hashlib.sha256(Path(prod).read_bytes()).hexdigest()
    # 고정 해시가 맞으면 경고 없이 시작
    cfg, w = DW.check_render_env({'DS_ICC': prod, 'DS_ICC_SHA256': good.upper()})
    assert cfg['icc_sha256'] == good and w == []
    cases = [({'DS_ICC': prod, 'DS_ICC_SHA256': '0' * 64}, 'DS_ICC_SHA256과 다릅니다'),                 # 다름
             ({'DS_ICC': prod}, 'DS_ICC_SHA256이 설정되지 않았습니다'),                               # 운영인데 고정 없음
             ({'DS_ICC': GS_CMYK_ICC}, 'Ghostscript 기본(시험용)'),                                   # 시험 프로파일, 개발 표시 없음
             ({'DS_ICC': GS_CMYK_ICC, 'DS_ICC_SHA256': hashlib.sha256(Path(GS_CMYK_ICC).read_bytes()).hexdigest()},
              'Ghostscript 기본(시험용)'),                                                            # 해시를 맞춰도 운영에는 못 씀
             ({'DS_ICC': prod, 'DS_ICC_SHA256': 'xyz'}, '렌더 설정 오류'),                             # 형식 오류
             ({'DS_ALLOW_NO_ICC': '1'}, '렌더 설정 오류')]                                            # 시험용 허용은 개발 표시와 함께만
    for e, msg in cases:
        with pytest.raises(SystemExit) as ei:
            DW.check_render_env(e)
        assert msg in str(ei.value), (e, ei.value)
    # 개발 표시가 있어도 고정 해시가 다르면 거부
    with pytest.raises(SystemExit) as ei:
        DW.check_render_env({'DS_ICC': prod, 'DS_ICC_DEV': '1', 'DS_ICC_SHA256': 'a' * 64})
    assert 'DS_ICC_SHA256과 다릅니다' in str(ei.value)


@needs_icc
def test_worker_with_wrong_icc_hash_claims_nothing(env, monkeypatch):
    monkeypatch.setenv('DS_ICC_SHA256', 'b' * 64)
    fq = env.fq([job()])
    with pytest.raises(SystemExit) as ei:
        env.worker(fq)
    assert 'DS_ICC_SHA256과 다릅니다' in str(ei.value)
    assert fq.calls == [] and env.renders() == 0
