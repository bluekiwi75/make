"""A32 통합·부하 시험 (기본 실행에서 제외: @pytest.mark.slow, `python3 -m pytest -m slow tools/tests/test_load_queue.py -s`).

실제 대기열 서버 + 실제 작업기 여러 개 + 가짜 렌더(지연 설정)로 회원 N명이 동시에 접수·미리보기·조회·다운로드하고
tools/loadtest.py가 낸 숫자(JSON)를 확인한다. 실제 렌더는 소규모(합성 AI 20건)만.
측정값은 -s로 보면 한 줄 요약이 나오고, DS_LOAD_OUT=폴더 를 주면 사례별 JSON이 남는다.
"""
import json, os, sys

import pytest

from conftest import TOOLS, needs_render

sys.path.insert(0, TOOLS)
import loadtest  # noqa: E402

pytestmark = pytest.mark.slow


def run(name, *args):
    res = loadtest.run(loadtest.parse(list(args)))
    d = os.environ.get('DS_LOAD_OUT')
    if d:
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, name + '.json'), 'w', encoding='utf8') as f: json.dump(res, f, ensure_ascii=False, indent=1)
    j, r = res['jobs'], res['requests']
    print('\n[%s] %.1f초 요청 %d건(초당 %s) 접수 성공 %s 429 %d(%.1f%%) 5xx %d 손실 %d 중복 렌더 %d 접수→완료 p50 %s p95 %s 처리량 %s건/분 서버 RSS 최대 %sMB'
          % (name, res['wall_sec'], r['total'], r['rate_per_sec'], res['submit']['success_rate'], r['http_429'], 100 * r['http_429_ratio'],
             r['http_5xx_or_conn_error'], j['lost'], j['duplicate_renders'], j['submit_to_ready_sec']['p50'], j['submit_to_ready_sec']['p95'],
             j['throughput_per_min'], res['server_rss_mb']['max']))
    if res['limits_hit']:
        print('  한도: %s, 첫 429 전 요청 %s건, 서버 기록의 통: %s' % (json.dumps(res['limits_hit'], ensure_ascii=False), res['requests_before_first_429'],
                                                         json.dumps(res.get('server_429_by_limit'), ensure_ascii=False)))
    return res


def assert_no_loss(res):
    j = res['jobs']
    assert res['requests']['http_5xx_or_conn_error'] == 0, res['requests']
    assert j['lost'] == 0, j['lost_ids']
    assert j['duplicate_renders'] == 0, j['duplicate_render_ids']
    assert j['done_without_render'] == 0
    assert j['download_sha_mismatch'] == 0
    assert res['alive'] == {'server': True, 'workers': res['options']['workers']}
    assert not res['client_errors'], res['client_errors']


def test_load_stub_many_members_relaxed():
    """회원 50명 × 2건, 작업기 4개, 가짜 렌더 0.5초, 미리보기 포함, 회원마다 다른 IP, 속도 제한 풀어 처리 자체를 잼"""
    res = run('stub-50x2', '--members', '50', '--jobs', '2', '--workers', '4', '--delay', '0.5', '--preview', '--distinct-ip', '--timeout', '300')
    assert_no_loss(res)
    assert res['submit']['success_rate'] == 1.0 and res['requests']['http_429'] == 0
    assert res['jobs']['done'] == 100 and res['jobs']['downloaded'] == 100
    assert res['previews']['ready'] == 100 and res['previews']['renders'] == 100      # 미리보기도 한 번씩만
    for k in ('submit', 'status', 'download'):
        assert res['requests']['by_kind'][k]['p95'] < 1.0, (k, res['requests']['by_kind'][k])   # 서버 응답 자체는 1초 안
    assert res['server_rss_mb']['max'] < 200, res['server_rss_mb']


LOOKUPS = ('status', 'preview_status', 'preview_png', 'job_list', 'download_page', 'download')


def lookup_429(res):
    return {k: v['status'].get('429', 0) for k, v in res['requests']['by_kind'].items() if k in LOOKUPS and v['status'].get('429')}


def test_load_default_limits_same_ip():
    """서버 기본 한도 그대로, 회원 20명이 한 IP(사무실 공유기 뒤)에서 2건씩: 5xx·손실·중복 없음.
    wave7: 다운로드 확인 화면·다운로드는 일반 IP 한도(분당 60)와 따로 세므로, 완료된 작업은 모두 내려받아야 함
    (wave6-R 측정: 고치기 전 확인 화면 13건·다운로드 15건 429)."""
    res = run('default-limits-20x2', '--members', '20', '--jobs', '2', '--workers', '3', '--delay', '0.3', '--limits', 'default', '--timeout', '200')
    assert_no_loss(res)
    assert res['submit']['accepted_201'] == res['jobs']['done']             # 받은 작업은 모두 끝남
    assert res['jobs']['downloaded'] == res['jobs']['done'], res['limits_hit']
    assert not lookup_429(res), res['limits_hit']
    assert res['server_limits'].get('DS_RATE_IP_PER_MIN') == '60'


def test_load_default_limits_same_ip_editor_calls():
    """같은 조건 + 미리보기 + 편집기처럼 /api/me·내 작업 목록도 부름. D43(wave8): 로그인 회원의 일반 요청은 회원용 IP 상한(600)을 쓰므로
    접수 성공 100%, 남는 429는 미리보기 요청의 IP 한도(DS_RATE_PREVIEW_IP_PER_MIN 30)뿐, 5xx·손실 0."""
    res = run('default-limits-20x2-editor', '--members', '20', '--jobs', '2', '--workers', '3', '--delay', '0.3', '--limits', 'default',
              '--preview', '--editor-calls', '--timeout', '200')
    assert_no_loss(res)
    assert res['submit']['success_rate'] == 1.0 and res['submit']['accepted_201'] == 40, res['limits_hit']
    assert not lookup_429(res), res['limits_hit']
    assert all(k.split(':')[0] == 'preview_submit' for k in res['limits_hit']), res['limits_hit']
    assert set(res['server_429_by_limit']) <= {'pvip'}, res['server_429_by_limit']        # 서버 기록의 통 종류도 미리보기 IP 한도뿐
    assert res['submit']['accepted_201'] == res['jobs']['done'] == res['jobs']['downloaded']
    assert res['server_limits'].get('DS_RATE_IP_PER_MIN') == '60' and res['server_limits'].get('DS_RATE_IP_MEMBER_PER_MIN') == '600'


@needs_render
def test_load_real_render_small():
    """실제 render_job.py(합성 AI) 20건: 회원 5명 × 4건, 작업기 2개"""
    res = run('real-5x4', '--members', '5', '--jobs', '4', '--workers', '2', '--real', '--timeout', '600')
    assert_no_loss(res)
    assert res['jobs']['done'] == 20 and res['jobs']['downloaded'] == 20 and res['jobs']['final_states'] == {'ready': 20}
