"""A34: 대형 PSD 메모리·시간 대책
- 기본 실행: 메모리 상한에 걸리면 과정이 조용히 죽지 않고 "메모리 부족"이 사유로 기록된다(결과 JSON 포함).
- DS_BIG_PSD_TEST=1일 때만: 15,000×10,000px·레이어 30개 합성 PSD를 만들어 렌더하고 최대 메모리(과정 나무 RSS 합)와
  시간을 출력한다(만드는 데 몇 분, 디스크 약 1GB). 16GB 안에서 끝나야 한다."""
import json
import os
import subprocess
import sys
import time

import pytest

import make_fixtures
from conftest import TOOLS, needs_render, run_render


@needs_render
def test_memory_limit_is_recorded_not_silent(tmp_path):
    src = make_fixtures.make_big_psd(str(tmp_path / 'mid.psd'), size=(3000, 2000), n_layers=3)
    res = str(tmp_path / 'r.json')
    rc, out, meta, folder = run_render({'source': {'type': 'psd', 'path': src}, 'print': {'bleed_mm': 0}}, tmp_path,
                                       env={'DS_RENDER_MAX_MEM_MB': '200'}, args=['--result-json', res])
    assert rc == 2 and meta['status'] == 'fail' and '메모리 부족' in meta['error'], out
    r = json.load(open(res))
    assert r['status'] == 'fail' and '메모리 부족' in r['error'] and r['retryable'] is True


def _tree_rss(pid):
    tot, todo, seen = 0, [pid], set()
    while todo:
        q = todo.pop()
        if q in seen: continue
        seen.add(q)
        try:
            for l in open('/proc/%d/status' % q):
                if l.startswith('VmRSS:'): tot += int(l.split()[1]) * 1024
            for t in os.listdir('/proc/%d/task' % q):
                todo += [int(x) for x in open('/proc/%d/task/%s/children' % (q, t)).read().split()]
        except OSError:
            pass
    return tot


@needs_render
@pytest.mark.skipif(os.environ.get('DS_BIG_PSD_TEST') != '1', reason='대형 PSD 시험은 DS_BIG_PSD_TEST=1일 때만(몇 분, 디스크 약 1GB)')
def test_big_psd_15000px_30_layers(tmp_path):
    src = os.environ.get('DS_BIG_PSD_PATH') or make_fixtures.make_big_psd(str(tmp_path / 'big.psd'))
    jp = str(tmp_path / 'job.json')
    json.dump({'job_id': 'DS-20261203-00000000B16P', 'source': {'type': 'psd', 'path': src}, 'print': {'bleed_mm': 3}}, open(jp, 'w'))
    t0 = time.time()
    p = subprocess.Popen([sys.executable, '-I', os.path.join(TOOLS, 'render_job.py'), jp, '--out', str(tmp_path / 'out'),
                          '--result-json', str(tmp_path / 'r.json')], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    peak = 0
    while p.poll() is None:
        peak = max(peak, _tree_rss(p.pid)); time.sleep(0.2)
    out = p.stdout.read().decode('utf8', 'replace')
    sec = time.time() - t0
    r = json.load(open(str(tmp_path / 'r.json')))
    meta = json.load(open(r['meta']))
    print('\n대형 PSD: %s, 최대 메모리 %.0fMB, %.1f초, 단계 %s' % (r['status'], peak / 2 ** 20, sec, meta.get('timings')))
    assert r['status'] == 'ready', out
    assert peak < 16 * 2 ** 30
