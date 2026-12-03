"""A17 작업기 안정화 — 가짜 대기열과 가짜 렌더(스텁)로 작업기 논리를 시험한다.

무한 반복이 없다는 것(렌더 멈춤, 업로드 409, 비정상 종료 → 재시도 상한 후 실패 보고), 결과 파일 방식,
점유 연장, 임시 폴더 정리, 새 업로드 방식, 새 카탈로그 형식, 2차 명세 검증, 서버 무응답 시 대기 간격을 본다.
"""
import hashlib, json, os, sys, time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_worker_lib import FakeQueue, count, load_worker, write_stub  # noqa: E402

DW = load_worker()
TOKEN = 'w' * 40
JID = 'DS-20261203-0123456789AB'


def job(jid=JID, pid='P1', **kw):
    d = {'id': jid, 'product_id': pid, 'edits': {'texts': [{'name': '텍스트 2', 'text': '안녕'}]}, 'print': {'bleed_mm': 0}}
    d.update(kw)
    return d


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in list(os.environ):
        # 렌더 필수 설정(DS_ICC, conftest가 정함)은 남긴다: 작업기가 시작할 때 점검한다
        if k.startswith(('DS_', 'STUB_')) and k not in ('DS_ICC', 'DS_ICC_DEV', 'DS_ALLOW_NO_ICC'):
            monkeypatch.delenv(k)
    src = tmp_path / 'src'
    src.mkdir()
    (src / 'a.ai').write_bytes(b'%PDF-1.4 fake')
    (src / 'b.psd').write_bytes(b'8BPS fake')
    cat = {'P1': {'type': 'ai', 'path': str(src / 'a.ai')},
           'P2': {'primary': 'psd', 'sources': {'psd': {'path': str(src / 'b.psd')}}, 'trim_mm': [100, 50],
                  'editable': {'texts': ['title'], 'images': ['photo']}}}
    cp = tmp_path / 'catalog.json'
    cp.write_text(json.dumps(cat, ensure_ascii=False), encoding='utf8')
    e = {'DS_WORKER_TOKEN': TOKEN, 'DS_WORKER_RETRY_DELAYS': '0.01,0.02,0.03', 'DS_WORKER_HEARTBEAT_SEC': '0.2',
         'STUB_COUNT': str(tmp_path / 'count'), 'STUB_LAST': str(tmp_path / 'last.json'), 'STUB_RESULT': '1'}
    for k, v in e.items():
        monkeypatch.setenv(k, v)
    (tmp_path / 'wtmp').mkdir()
    fqs = []

    class E:
        path = tmp_path
        catalog = cp
        stub = write_stub(tmp_path)
        out = tmp_path / 'endprintfile'
        logs = []

        def fq(self, *a, **kw):
            q = FakeQueue(*a, **kw)
            fqs.append(q)
            return q

        def worker(self, fq, **kw):
            kw.setdefault('render', self.stub)
            kw.setdefault('tmp_dir', str(tmp_path / 'wtmp'))
            kw.setdefault('log', lambda *a: self.logs.append(' '.join(str(x) for x in a)))
            kw.setdefault('sleep', lambda s: None)
            return DW.Worker(fq.url if hasattr(fq, 'url') else fq, str(cp), str(self.out), **kw)

        def renders(self):
            return count(tmp_path / 'count')

        def last(self):
            return json.loads((tmp_path / 'last.json').read_text(encoding='utf8'))

        def leftovers(self):
            return sorted(os.listdir(tmp_path / 'wtmp'))
    yield E()
    for q in fqs:
        q.stop()


# ------------------------------------------------------------ 결과 파일, 업로드 방식, 임시 폴더
def test_ready_via_result_file_even_if_stdout_wording_changes(env, monkeypatch):
    monkeypatch.setenv('STUB_LINE', 'Job finished')          # 출력 문구가 바뀌어도
    fq = env.fq([job()])
    w = env.worker(fq)
    assert w.run(once=True) == 0
    assert env.renders() == 1 and fq.fails == []
    assert len(fq.uploads) == 1
    up = fq.uploads[0]
    assert up['sha'] == up['sha_hdr'] and up['head'] == b'%PDF-'   # SHA-256 헤더와 실제 내용 일치
    assert int(up['len']) > 0                                      # Content-Length 직접 지정
    # 메타 선전송: meta POST가 PUT보다 앞
    kinds = [c for c in fq.calls if c[1].endswith('/meta') or c[0] == 'PUT']
    assert kinds[0][1].endswith('/meta') and kinds[1][0] == 'PUT'
    assert fq.metas[0]['sha256'] == up['sha']
    assert env.leftovers() == []                                   # W3: dsw_ 임시 폴더가 지워짐
    assert (env.out / DW.MARKER).is_file()                         # 새 결과 폴더에는 표식이 생김


def test_compat_stdout_path_without_result_option(env, monkeypatch):
    monkeypatch.setenv('STUB_RESULT', '0')                         # --result-json을 모르는 옛 render_job
    fq = env.fq([job()])
    w = env.worker(fq)
    assert w.run(once=True) == 0
    assert w.render_caps()['result_json'] is False
    assert len(fq.uploads) == 1 and fq.fails == []
    assert env.leftovers() == []


def test_spec_revalidated_and_render_job_built_from_catalog(env):
    fq = env.fq([job(pid='P2', edits={'texts': [{'name': 'title', 'text': '여름'}]})])
    env.worker(fq).run(once=True)
    last = env.last()
    assert last['source'] == {'type': 'psd', 'path': str(env.path / 'src' / 'b.psd')}   # 새 카탈로그 형식(sources/primary)
    assert last['edits']['texts'] == [{'name': 'title', 'text': '여름'}]
    assert last['job_id'] == JID and len(fq.uploads) == 1


@pytest.mark.parametrize('bad, why', [
    (job(pid='NOPE'), '카탈로그'),
    (job(pid='P2', edits={'texts': [{'name': '없는레이어', 'text': 'x'}]}), '편집할 수 없는'),
    (job(print={'bleed_mm': 9}), '도련'),
    (job(source={'type': 'ai', 'path': '/etc/passwd'}), '명세'),          # 회원이 경로를 넣어 보내도
    (job(pid='P2', edits={'images': [{'name': 'photo', 'asset_id': 'A12345678'}]}), '그림 편집'),  # 대기열에 없는 그림(404)
])
def test_spec_errors_fail_without_retry_or_render(env, bad, why):
    fq = env.fq([bad])
    env.worker(fq).run(once=True)
    assert env.renders() == 0 and fq.uploads == []
    assert len(fq.fails) == 1 and why in fq.fails[0][1]['error'] and fq.fails[0][1]['hold'] is False


def test_hold_reported_once(env, monkeypatch):
    monkeypatch.setenv('STUB_MODE', 'hold')
    fq = env.fq([job()])
    env.worker(fq).run(once=True)
    assert env.renders() == 1 and fq.uploads == []
    assert len(fq.fails) == 1 and fq.fails[0][1]['hold'] is True and '120/250ppi' in fq.fails[0][1]['error']


def test_permanent_render_fail_no_retry_and_no_local_path_leak(env, monkeypatch):
    monkeypatch.setenv('STUB_MODE', 'fail')
    fq = env.fq([job()])
    env.worker(fq).run(once=True)
    assert env.renders() == 1 and len(fq.fails) == 1
    err = fq.fails[0][1]['error']
    assert '/원본' not in err and '비밀폴더' not in err and 'LayerError' in err


# ------------------------------------------------------------ 무한 반복 없음 (W1, W2)
def test_upload_409_retries_then_fails_without_rerender(env):
    fq = env.fq([job()], upload=(409,))
    w = env.worker(fq)
    assert w.run(once=True) == 0
    assert env.renders() == 1                    # 업로드 실패 뒤 다시 렌더하지 않음
    assert len(fq.uploads) == 4                  # 처음 1 + 재시도 3
    assert len(fq.fails) == 1 and '4회 시도 후 실패' in fq.fails[0][1]['error'] and '409' in fq.fails[0][1]['error']
    assert w.ledger.get(JID)['final']            # 실패로 끝난 기록은 남김(같은 작업이 다시 와도 렌더하지 않음)
    fq.jobs.append(job())
    w.run(once=True)
    assert env.renders() == 1 and len(fq.uploads) == 4 and len(fq.fails) == 2


def test_render_timeout_retries_then_fails_and_kills_children(env, monkeypatch):
    child = env.path / 'child.pid'
    monkeypatch.setenv('STUB_MODE', 'sleep:30:child')
    monkeypatch.setenv('STUB_CHILD', str(child))
    fq = env.fq([job()])
    w = env.worker(fq, timeout=1)
    t0 = time.time()
    w.run(once=True)
    assert time.time() - t0 < 25
    assert env.renders() == 4 and fq.uploads == []
    assert len(fq.fails) == 1 and '시간 초과' in fq.fails[0][1]['error']
    pid = int(child.read_text())
    time.sleep(0.2)
    assert not Path('/proc/%d' % pid).exists() or 'Z' in Path('/proc/%d/stat' % pid).read_text().split()[2]  # 자식도 끝남
    assert env.leftovers() == []


def test_crash_and_transient_fail_are_bounded(env, monkeypatch):
    # wave5: 결과 파일 없이 죽는 렌더(메모리 부족 가능)는 DS_WORKER_CRASH_MAX(기본 2)번째에 재시도를 멈추고 보류로 보고
    for mode, jid, n in (('crash', 'DS-20261203-00000000000C', 2), ('failtmp', 'DS-20261203-00000000000F', 4)):
        monkeypatch.setenv('STUB_MODE', mode)
        fq = env.fq([job(jid)])
        before = env.renders()
        env.worker(fq).run(once=True)
        assert env.renders() - before == n, mode
        assert len(fq.fails) == 1, mode
        if mode == 'crash':
            e = fq.fails[0][1]
            assert e['hold'] is True and '비정상 종료(메모리 부족 가능)' in e['error'] and '2회' in e['error'], e


def test_crash_max_setting_and_exit_without_result(env, monkeypatch, tmp_path):
    """렌더가 신호 없이 끝났어도 결과 파일이 없으면 같은 '비정상 종료(메모리 부족 가능)'로 센다"""
    monkeypatch.setenv('DS_WORKER_CRASH_MAX', '3')
    monkeypatch.setenv('STUB_MODE', 'crash')
    fq = env.fq([job()])
    env.worker(fq).run(once=True)
    assert env.renders() == 3 and fq.fails[0][1]['hold'] is True and '3회' in fq.fails[0][1]['error']
    # 종료 코드 0인데 결과 파일이 없음(상한 아래 라이브러리 초기화 실패처럼)
    stub = tmp_path / 'noresult.py'
    stub.write_text('import argparse\nap = argparse.ArgumentParser(); ap.add_argument("job"); ap.add_argument("--out");'
                    ' ap.add_argument("--work"); ap.add_argument("--result-json")\nap.parse_args()\n', encoding='utf8')
    monkeypatch.setenv('DS_WORKER_CRASH_MAX', '1')
    fq2 = env.fq([job('DS-20261203-0000000000CC')])
    env.worker(fq2, render=str(stub)).run(once=True)
    assert fq2.fails and '비정상 종료(메모리 부족 가능): 종료 코드 0, 결과 파일 없음' in fq2.fails[0][1]['error']


@pytest.mark.parametrize('result', ['1', '0'])
def test_fail_classification_with_and_without_result_file(env, monkeypatch, result):
    """결과 파일의 retryable을 따르고, 옛 판(출력 문장)에서는 오류 문장으로 추정"""
    monkeypatch.setenv('STUB_RESULT', result)
    monkeypatch.setenv('STUB_MODE', 'failtmp')
    fq = env.fq([job()])
    env.worker(fq).run(once=True)
    assert env.renders() == 4 and len(fq.fails) == 1
    monkeypatch.setenv('STUB_MODE', 'fail')
    fq2 = env.fq([job('DS-20261203-0000000000BB')])
    env.worker(fq2).run(once=True)
    assert env.renders() == 5 and len(fq2.fails) == 1


def test_retry_delays_default_and_used(env, monkeypatch):
    monkeypatch.delenv('DS_WORKER_RETRY_DELAYS')
    fq = env.fq([])
    assert env.worker(fq).delays == [60, 300, 900]


def test_upload_drop_reuploads_same_pdf(env):
    fq = env.fq([job()], upload=('drop', 200))
    env.worker(fq).run(once=True)
    assert env.renders() == 1 and len(fq.uploads) == 1 and fq.fails == []
    assert fq.calls.count(('PUT', '/api/worker/%s/result' % JID)) == 2


def test_attempt_count_survives_restart(env, monkeypatch):
    """서버가 점유 연장을 모를 때(404): 실패하면 횟수만 남기고 손을 뗀다 → 재점유·재시작에도 횟수가 이어져 상한에서 끝남"""
    monkeypatch.setenv('STUB_MODE', 'failtmp')
    fq = env.fq([job() for _ in range(10)], hb='none')
    results = []
    for i in range(6):                           # 작업기를 매번 새로 띄운 것처럼
        w = env.worker(fq)
        st, body = DW.call(fq.url + '/api/worker/claim', 'POST', b'', w.auth)
        if st != 200: break
        results.append(w.process(json.loads(body)))
    assert results == ['retry_later'] * 3 + ['failed', 'failed', 'failed'][:len(results) - 3]
    assert env.renders() == 4                    # 상한 뒤에는 렌더하지 않고 바로 실패 보고
    assert fq.fails and all('4회 시도 후 실패' in f[1]['error'] for f in fq.fails)


def test_crash_count_survives_restart(env, monkeypatch):
    """비정상 종료 횟수도 시도 기록에 남아 재시작·재점유에도 이어진다(2번째에 보류, 그 뒤로는 렌더하지 않음)"""
    monkeypatch.setenv('STUB_MODE', 'crash')
    fq = env.fq([job() for _ in range(5)], hb='none')
    results = []
    for i in range(4):
        w = env.worker(fq)
        st, body = DW.call(fq.url + '/api/worker/claim', 'POST', b'', w.auth)
        results.append(w.process(json.loads(body)))
    assert results == ['retry_later', 'hold', 'hold', 'hold'] and env.renders() == 2


# ------------------------------------------------------------ 점유 연장
def test_heartbeat_keeps_long_render_alive(env, monkeypatch):
    monkeypatch.setenv('DS_LEASE_SEC', '1')
    monkeypatch.setenv('STUB_MODE', 'sleep:2')   # 점유 제한(1초)보다 오래 걸리는 렌더
    fq = env.fq([job()])
    env.worker(fq).run(once=True)
    assert len(fq.uploads) == 1 and fq.fails == []
    beats = [b for b in fq.beats if b['jobs'] == [JID]]
    assert len(beats) >= 5                       # 렌더 중 주기적으로 연장
    assert fq.beats[0]['worker']


def test_without_heartbeat_render_limit_shrinks_below_lease(env, monkeypatch):
    monkeypatch.setenv('DS_LEASE_SEC', '600')
    fq = env.fq([], hb='none')
    w = env.worker(fq)
    w.heartbeat([])
    assert w.hb_supported is False and w.effective_timeout() == 480     # 600 - 120
    fq2 = env.fq([])
    w2 = env.worker(fq2)
    w2.heartbeat([])
    assert w2.hb_supported is True and w2.effective_timeout() == 1800 + DW.RENDER_GRACE_SEC


def test_lease_lost_stops_render(env, monkeypatch):
    monkeypatch.setenv('STUB_MODE', 'sleep:20')
    fq = env.fq([job()], hb='lost')
    w = env.worker(fq)
    t0 = time.time()
    assert w.process(job()) == 'lost'
    assert time.time() - t0 < 10 and fq.uploads == [] and fq.fails == []
    assert w.ledger.get(JID)['attempts'] == 1    # 잃은 것도 횟수에 넣어 끝없이 반복하지 않음


# ------------------------------------------------------------ 서버 무응답, --once
def test_server_down_backoff_up_to_60s_and_never_dies(env):
    slept = []
    w = env.worker('http://127.0.0.1:9', sleep=slept.append, interval=5)
    total = 0.0
    while total < 1800:                          # 30분 동안 응답 없음
        w.run(max_loops=1)
        total = sum(slept)
    assert slept[:5] == [5, 10, 20, 40, 60] and max(slept) == 60 and set(slept[4:]) == {60}


def test_once_with_server_down_exits_1(env):
    w = env.worker('http://127.0.0.1:9')
    assert w.run(once=True) == 1                 # W6: 정의되지 않은 변수로 죽지 않음


def test_bad_job_id_never_used_as_path(env):
    fq = env.fq([job(jid='../../etc')])
    env.worker(fq).run(once=True)
    assert env.renders() == 0 and not (env.path / 'etc').exists()


# ------------------------------------------------------------ 재발급 (A18의 작업기 쪽)
def test_reissue_reuploads_local_pdf_then_rerenders_when_missing(env):
    fq = env.fq([job(kind='new')])
    w = env.worker(fq)
    w.run(max_loops=1)
    folder = Path(w.find_folder(JID))
    sha1 = fq.uploads[0]['sha']
    fq.jobs.append(job(kind='reissue', reissue=1, sha256=sha1, issue_id=JID + '-R1'))
    w.run(max_loops=1)                           # 1차 재발급: PDF가 그대로(서버 해시와 같음) → 렌더 없이 다시 올림
    assert env.renders() == 1 and fq.uploads[1]['sha'] == sha1
    assert fq.metas[1]['reissue'] == 1 and fq.metas[1]['reissue_mode'] == 'reupload'
    fq.jobs.append(job(kind='reissue', reissue=2, sha256='0' * 64))
    w.run(max_loops=1)                           # 2차: 서버가 아는 해시와 다름 → 다시 렌더
    assert env.renders() == 2 and fq.uploads[2]['sha'] != sha1
    (folder / 'print.pdf').unlink()               # 3차: 로컬 PDF가 없음(정리됨) → 다시 렌더
    fq.jobs.append(job(kind='reissue', reissue=3))
    w.run(max_loops=1)
    assert env.renders() == 3
    meta = json.loads((folder / 'meta.json').read_text(encoding='utf8'))
    assert meta['sha256'] == fq.uploads[3]['sha']                  # 새 해시 기록
    hist = json.loads((folder / 'reissue.json').read_text(encoding='utf8'))
    assert [(h['n'], h['mode']) for h in hist] == [(1, 'reupload'), (2, 'rerender'), (3, 'rerender')]
    assert hist[2]['sha256'] == fq.uploads[3]['sha'] and fq.fails == []


def test_failed_reissue_does_not_block_next_reissue(env, monkeypatch):
    fq = env.fq([job(kind='new')], upload=(200, 409))
    w = env.worker(fq)
    w.run(once=True)                              # 발급 성공
    fq.jobs.append(job(kind='reissue', reissue=1))
    w.run(once=True)                              # 1차 재발급: 업로드 409 → 4회 뒤 실패 보고
    assert len(fq.fails) == 1 and env.renders() == 1   # 재발급 재시도에서도 다시 렌더하지 않음
    fq.jobs.append(job(kind='reissue', reissue=1))
    w.run(once=True)                              # 실패 보고가 닿지 않아 곧바로 다시 온 경우: 일하지 않고 다시 보고
    assert len(fq.fails) == 2 and len(fq.uploads) == 5
    fq.upload_codes = [200]
    w.ledger.d[JID + '-R1']['updated'] -= 3 * w.lease + 1
    fq.jobs.append(job(kind='reissue', reissue=1))
    w.run(once=True)                              # 회원이 나중에 다시 요청: 이전 실패 기록에 막히지 않음
    assert len(fq.fails) == 2 and fq.uploads[-1]['sha'] == fq.uploads[0]['sha'] and env.renders() == 1


def test_reissue_req_serial_separates_requests_and_claim_announces_features(env):
    fq = env.fq([job(kind='new')], upload=(200, 409))
    w = env.worker(fq)
    w.run(once=True)
    fq.jobs.append(job(kind='reissue', reissue=1, reissue_req=1))
    w.run(once=True)                              # 요청 1: 업로드 409 → 실패
    assert len(fq.fails) == 1
    fq.upload_codes = [200]
    fq.jobs.append(job(kind='reissue', reissue=1, reissue_req=2))
    w.run(once=True)                              # 요청 2(같은 차수, 다른 일련번호): 시간 추정 없이 새 요청으로 처리
    assert len(fq.fails) == 1 and fq.uploads[-1]['sha'] == fq.uploads[0]['sha'] and env.renders() == 1
    body = json.loads(fq.claim_bodies[0])          # claim 본문에 이름·기능을 알림(대기열이 reissue_req를 넣어 줌)
    assert body == {'worker': w.name, 'features': ['reissue_req', 'preview']}     # wave5: 미리보기 작업을 받을 수 있음도 알림


def test_worker_name_is_ascii_for_queue(env, monkeypatch):
    monkeypatch.setenv('DS_WORKER_NAME', '렌더 장비 1')
    fq = env.fq([])
    w = env.worker(fq)
    assert all(0x21 <= ord(c) <= 0x7e for c in w.name) and 1 <= len(w.name) <= 64
    assert w.heartbeat([]) == 'ok' and fq.beats[-1]['worker'] == w.name


def test_heartbeat_interval_capped_by_lease_and_server_lease_adopted(env, monkeypatch):
    monkeypatch.setenv('DS_LEASE_SEC', '600')
    monkeypatch.setenv('DS_WORKER_HEARTBEAT_SEC', '300')
    fq = env.fq([])
    w = env.worker(fq)
    assert w.hb_interval() == 200                  # 점유 제한의 1/3
    fq.lease = 30                                  # 대기열이 알려 준 점유 제한을 따른다(설정이 어긋나도 안전)
    assert w.heartbeat([]) == 'ok' and w.lease == 30 and w.hb_interval() == 10


def test_bad_claim_fields_rejected(env):
    fq = env.fq([job(kind='weird'), job('DS-20261203-0000000000AA', kind='reissue', reissue=True)])
    env.worker(fq).run(once=True)
    assert env.renders() == 0 and len(fq.fails) == 2


def test_public_error_strips_paths():
    s = DW.public_error("FileNotFoundError: '/원본/폴더/a.ai' 해상도 120/250ppi")
    assert '/원본' not in s and '120/250ppi' in s


def test_examples_have_no_server_print_keys():
    ex = Path(DW.HERE) / 'examples'
    for n in ('job_ai.json', 'job_psd.json'):
        d = json.loads((ex / n).read_text(encoding='utf8'))
        assert set(d['print']) <= {'bleed_mm', 'marks'}, n
        import ds_spec
        assert ds_spec.is_issue_id(d['job_id']), n
