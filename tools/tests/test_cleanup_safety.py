"""A18 로컬 보관 정리(ds_cleanup.py) — 모든 시험은 임시 폴더 안에서만. 실제 원본·endprintfile은 쓰지 않는다.

기본 dry-run, 2단계 삭제(휴지통 → 24시간 뒤 삭제), 90일 뒤 편집 내용 축약, 표식 파일 확인,
심볼릭 링크 따라가지 않음, 상위 폴더 경로 거부, 만료 전 파일 보존.
"""
import datetime, hashlib, json, os, subprocess, sys
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_worker_lib import TOOLS, load_worker  # noqa: E402
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location('ds_cleanup_under_test', TOOLS / 'ds_cleanup.py')
DC = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(DC)

DAY = 86400
NOW = datetime.datetime(2026, 12, 3, 12, 0, tzinfo=datetime.timezone.utc).timestamp()
CFG = {'pdf_days': 30, 'trash_hours': 24, 'edits_days': 90}


def mkjob(out, jid, age_days, pdf_name='print.pdf', created=True):
    t = datetime.datetime.fromtimestamp(NOW - age_days * DAY, datetime.timezone.utc)
    d = Path(out) / t.strftime('%Y') / t.strftime('%m') / jid
    d.mkdir(parents=True)
    (d / pdf_name).write_bytes(b'%PDF-1.4 ' + jid.encode() * 100)
    meta = {'job_id': jid, 'status': 'ready', 'sha256': 'x'}
    if created:
        meta['created'] = t.isoformat()
    (d / 'meta.json').write_text(json.dumps(meta), encoding='utf8')
    (d / 'job.json').write_text(json.dumps({'job_id': jid, 'source': {'type': 'ai', 'path': '/원본/a.ai'},
                                            'edits': {'texts': [{'name': '이름', 'text': '홍길동 010-1234-5678'}],
                                                      'images': [{'name': 'photo', 'file': '/tmp/A123.png'}]},
                                            'print': {'bleed_mm': 0}}, ensure_ascii=False), encoding='utf8')
    return d


def snapshot(root):
    """폴더 전체(링크는 링크 자체)의 이름·내용 해시"""
    out = {}
    for dp, dns, fns in os.walk(root, followlinks=False):
        for n in dns + fns:
            p = os.path.join(dp, n)
            rel = os.path.relpath(p, root)
            if os.path.islink(p):
                out[rel] = 'link->' + os.readlink(p)
            elif os.path.isfile(p):
                out[rel] = hashlib.sha256(open(p, 'rb').read()).hexdigest()
            else:
                out[rel] = 'dir'
    return out


@pytest.fixture
def out(tmp_path, monkeypatch):
    for k in ('DS_KEEP_PDF_DAYS', 'DS_TRASH_HOURS', 'DS_KEEP_EDITS_DAYS'):
        monkeypatch.delenv(k, raising=False)
    o = tmp_path / 'endprintfile'
    o.mkdir()
    (o / DC.MARKER).write_text('marker')
    return o


def quiet(*a):
    pass


# ------------------------------------------------------------ 기본 dry-run과 2단계 삭제
def test_default_cli_is_dry_run_and_changes_nothing(out, tmp_path):
    old = mkjob(out, 'DS-20261001-000000000001', 40)
    mkjob(out, 'DS-20260801-000000000002', 120)
    before = snapshot(tmp_path)
    r = subprocess.run([sys.executable, '-I', str(TOOLS / 'ds_cleanup.py'), '--out', str(out)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    text = r.stdout.decode('utf8')
    assert r.returncode == 0, text
    assert '휴지통으로: 2건' in text and 'KB' in text and '시험 실행' in text
    assert 'print.pdf' in text and str(old.name) in text
    assert snapshot(tmp_path) == before
    r = subprocess.run([sys.executable, '-I', str(TOOLS / 'ds_cleanup.py'), '--out', str(out), '--dry-run'],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    assert r.returncode == 0 and snapshot(tmp_path) == before


def test_two_stage_delete(out):
    old = mkjob(out, 'DS-20261001-000000000001', 31)
    hold = mkjob(out, 'DS-20261001-000000000003', 31, pdf_name='print_HOLD.pdf')
    young = mkjob(out, 'DS-20261110-000000000002', 28)          # 아직 만료 전(25시간 뒤에도)
    assert DC.run(str(out), True, now=NOW, cfg=CFG, log=quiet) == 2
    assert not (old / 'print.pdf').exists() and (old / '.trash' / 'print.pdf').exists()
    assert (hold / '.trash' / 'print_HOLD.pdf').exists()
    assert (old / 'meta.json').exists() and (young / 'print.pdf').exists()
    # 1시간 뒤: 아직 지우지 않음
    assert DC.run(str(out), True, now=NOW + 3600, cfg=CFG, log=quiet) == 0
    assert (old / '.trash' / 'print.pdf').exists()
    # 25시간 뒤 dry-run: 목록만
    assert DC.run(str(out), False, now=NOW + 25 * 3600, cfg=CFG, log=quiet) == 2
    assert (old / '.trash' / 'print.pdf').exists()
    # 25시간 뒤 실제: 삭제, meta.json은 남음, 빈 휴지통 정리
    assert DC.run(str(out), True, now=NOW + 25 * 3600, cfg=CFG, log=quiet) == 2
    assert not (old / '.trash').exists() and (old / 'meta.json').exists() and (old / 'job.json').exists()
    assert (young / 'print.pdf').exists()


def test_job_json_redacted_after_90_days(out):
    d = mkjob(out, 'DS-20260801-000000000002', 91)
    keep = mkjob(out, 'DS-20261001-000000000001', 89)
    DC.run(str(out), True, now=NOW, cfg=CFG, log=quiet)
    j = json.loads((d / 'job.json').read_text(encoding='utf8'))
    s = json.dumps(j, ensure_ascii=False)
    assert '홍길동' not in s and 'A123' not in s and '/원본' not in s
    assert j['edits']['texts'] == [{'name': '이름'}] and j['redacted'] and j['source'] == {'type': 'ai'}
    assert (d / 'meta.json').exists()
    assert '홍길동' in (keep / 'job.json').read_text(encoding='utf8')
    # 두 번째 실행은 다시 하지 않음
    assert all(a[0] != 'redact' for a in DC.plan(os.path.realpath(out), CFG, NOW)[0])


def test_not_yet_expired_untouched(out):
    d = mkjob(out, 'DS-20261104-000000000001', 29.9)
    before = snapshot(out)
    assert DC.run(str(out), True, now=NOW, cfg=CFG, log=quiet) == 0
    assert snapshot(out) == before


def test_unknown_created_is_skipped(out):
    d = mkjob(out, 'DS-20260101-000000000001', 300, created=False)
    DC.run(str(out), True, now=NOW, cfg=CFG, log=quiet)
    assert (d / 'print.pdf').exists() and '홍길동' in (d / 'job.json').read_text(encoding='utf8')


def test_env_settings(out, monkeypatch):
    monkeypatch.setenv('DS_KEEP_PDF_DAYS', '10')
    d = mkjob(out, 'DS-20261120-000000000001', 11)
    DC.run(str(out), True, now=NOW, log=quiet)
    assert (d / '.trash' / 'print.pdf').exists()
    monkeypatch.setenv('DS_TRASH_HOURS', 'abc')
    with pytest.raises(DC.Refuse):
        DC.run(str(out), True, now=NOW, log=quiet)


# ------------------------------------------------------------ 잘못된 폴더를 지우지 않음
def test_refuse_without_marker(tmp_path):
    orig = tmp_path / '원본'
    orig.mkdir()
    mkjob(orig, 'DS-20260101-000000000001', 300)
    before = snapshot(tmp_path)
    with pytest.raises(DC.Refuse, match='표식'):
        DC.run(str(orig), True, now=NOW, cfg=CFG, log=quiet)
    r = subprocess.run([sys.executable, '-I', str(TOOLS / 'ds_cleanup.py'), '--out', str(orig), '--apply'],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    assert r.returncode == 2 and '거부' in r.stdout.decode('utf8')
    assert snapshot(tmp_path) == before


def test_refuse_parent_folder_path(out, tmp_path):
    mkjob(out, 'DS-20260101-000000000001', 300)
    before = snapshot(tmp_path)
    for p in (str(tmp_path), str(out / '..'), str(out / '2025' / '..' / '..')):
        with pytest.raises(DC.Refuse):
            DC.run(p, True, now=NOW, cfg=CFG, log=quiet)
    assert snapshot(tmp_path) == before


def test_refuse_marker_symlink_and_out_symlink(tmp_path):
    real = tmp_path / 'real'
    real.mkdir()
    (real / DC.MARKER).write_text('m')
    mkjob(real, 'DS-20260101-000000000001', 300)
    link = tmp_path / 'link'
    link.symlink_to(real)
    other = tmp_path / 'other'
    other.mkdir()
    (other / DC.MARKER).symlink_to(real / DC.MARKER)            # 표식이 링크
    mkjob(other, 'DS-20260101-000000000002', 300)
    before = snapshot(tmp_path)
    with pytest.raises(DC.Refuse, match='심볼릭'):
        DC.run(str(link), True, now=NOW, cfg=CFG, log=quiet)
    with pytest.raises(DC.Refuse, match='표식'):
        DC.run(str(other), True, now=NOW, cfg=CFG, log=quiet)
    assert snapshot(tmp_path) == before


def test_symlinks_inside_are_not_followed(out, tmp_path):
    outside = tmp_path / 'outside'
    outside.mkdir()
    victim = mkjob(outside, 'DS-20260101-000000000009', 300)     # 밖에 있는 오래된 작업 폴더
    secret = outside / 'secret.pdf'
    secret.write_bytes(b'%PDF keep me')
    # 1) 작업 폴더가 밖을 가리키는 링크
    t = datetime.datetime.fromtimestamp(NOW - 300 * DAY, datetime.timezone.utc)
    md = out / t.strftime('%Y') / t.strftime('%m')
    md.mkdir(parents=True)
    (md / 'DS-20260101-000000000009').symlink_to(victim)
    # 2) 연도 폴더가 링크
    (out / '2019').symlink_to(outside)
    # 3) print.pdf가 밖의 파일을 가리키는 링크
    d = mkjob(out, 'DS-20260101-000000000001', 300)
    (d / 'print.pdf').unlink()
    (d / 'print.pdf').symlink_to(secret)
    (d / 'job.json').unlink()
    (d / 'job.json').symlink_to(victim / 'job.json')
    # 4) .trash가 밖을 가리키는 링크 (안에 오래된 print.pdf와 기록이 있어도)
    d2 = mkjob(out, 'DS-20260101-000000000002', 300)
    (d2 / 'print.pdf').unlink()
    fake_trash = outside / 'trash'
    fake_trash.mkdir()
    (fake_trash / 'print.pdf').write_bytes(b'%PDF keep')
    (fake_trash / DC.TRASH_STAMP).write_text(json.dumps({'print.pdf': 0}))
    (d2 / '.trash').symlink_to(fake_trash)
    before_out = snapshot(outside)
    DC.run(str(out), True, now=NOW + 10 * DAY, cfg=CFG, log=quiet)
    DC.run(str(out), True, now=NOW + 20 * DAY, cfg=CFG, log=quiet)
    assert snapshot(outside) == before_out                         # 밖은 그대로
    assert os.path.islink(d / 'print.pdf') and os.path.islink(d / 'job.json') and os.path.islink(d2 / '.trash')
    assert secret.read_bytes() == b'%PDF keep me'


def test_files_outside_job_structure_untouched(out):
    (out / 'stray.pdf').write_bytes(b'x')
    (out / '2026').mkdir()
    (out / '2026' / 'print.pdf').write_bytes(b'x')
    (out / '2026' / '01').mkdir()
    (out / '2026' / '01' / 'bad name').mkdir()
    (out / '2026' / '01' / 'bad name' / 'print.pdf').write_bytes(b'x')
    before = snapshot(out)
    DC.run(str(out), True, now=NOW + 1000 * DAY, cfg=CFG, log=quiet)
    assert snapshot(out) == before


def test_trash_without_stamp_not_deleted(out):
    d = mkjob(out, 'DS-20260101-000000000001', 300)
    (d / '.trash').mkdir()
    os.rename(d / 'print.pdf', d / '.trash' / 'print.pdf')      # 기록 없이 휴지통에 들어간 파일
    DC.run(str(out), True, now=NOW + 100 * DAY, cfg=CFG, log=quiet)
    assert (d / '.trash' / 'print.pdf').exists()


# ------------------------------------------------------------ 표식 만들기
def test_init_refuses_folder_that_looks_like_originals(tmp_path):
    orig = tmp_path / 'orig'
    orig.mkdir()
    (orig / '677252W.ai').write_bytes(b'x')
    with pytest.raises(DC.Refuse):
        DC.init(str(orig), log=quiet)
    assert not (orig / DC.MARKER).exists()
    r = subprocess.run([sys.executable, '-I', str(TOOLS / 'ds_cleanup.py'), 'init', '--out', str(orig)],
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=60)
    assert r.returncode == 2 and not (orig / DC.MARKER).exists()
    ok = tmp_path / 'ep'
    (ok / '2026' / '12').mkdir(parents=True)
    DC.init(str(ok), log=quiet)
    assert (ok / DC.MARKER).is_file()


def test_worker_marks_only_new_out_folder(tmp_path, monkeypatch):
    DW = load_worker()
    cat = tmp_path / 'c.json'
    cat.write_text('{}')
    orig = tmp_path / 'orig'
    orig.mkdir()
    (orig / 'a.ai').write_bytes(b'x')
    DW.Worker('http://127.0.0.1:9', str(cat), str(orig), token='t' * 40, log=quiet)
    assert not (orig / DW.MARKER).exists()                       # 이미 내용이 있는 폴더에는 표식을 만들지 않음
    new = tmp_path / 'new_out'
    DW.Worker('http://127.0.0.1:9', str(cat), str(new), token='t' * 40, log=quiet)
    assert (new / DW.MARKER).is_file() and DW.MARKER == DC.MARKER
