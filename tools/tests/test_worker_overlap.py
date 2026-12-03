"""A43(D34): 작업기 시작 점검 — DS_OVERLAP_ACTION=warn(또는 off)인 작업기는 서버가 미리보기를 필수로 요구할 때만 일한다.
A48(D39 6번 ③): 작업기 시작 때 글꼴 대응표의 라이선스 미확인 글꼴 수를 한 줄로 남긴다.

- 서버 값은 GET /api/config의 preview.required(로그인 없이). 거짓이면 시작 거부.
- 옛 서버(404, preview 키 없음, required가 참/거짓이 아님)도 "필수 아님"으로 보고 거부(안전한 쪽).
- 서버에 닿지 못하면 몇 번 다시 묻고 거부. hold(기본)이면 서버에 묻지도 않는다.
- 도중 재확인(쉬는 동안 한 시간마다)에서 필수가 꺼진 것을 보면 작업을 더 가져오지 않고 끝낸다.
"""
import http.server, json, os, threading

import pytest

from test_worker_flow import DW, env  # noqa: F401  (env는 pytest 준비물)


class ConfigServer:
    """GET /api/config만 흉내 내는 서버. mode: 'req'(required true) | 'noreq' | 'old404' | 'nokey' | 'str' | 'bad'"""

    def __init__(self, mode):
        self.mode, self.gets = mode, 0
        srv = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass

            def do_GET(self):
                srv.gets += 1
                if self.path != '/api/config' or srv.mode == 'old404':
                    return self.reply(404, b'{"error":"not found"}')
                body = {'req': {'preview': {'required': True}}, 'noreq': {'preview': {'required': False}},
                        'nokey': {'limits': {}}, 'str': {'preview': {'required': '1'}}}.get(srv.mode)
                self.reply(200, json.dumps(body).encode() if body is not None else b'<html>')

            def do_POST(self):                     # claim: 작업 없음
                self.reply(204, b'')

            def reply(self, code, b):
                self.send_response(code)
                self.send_header('Content-Length', str(len(b)))
                self.end_headers()
                self.wfile.write(b)
        self.httpd = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)
        self.url = 'http://127.0.0.1:%d' % self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def stop(self):
        self.httpd.shutdown(); self.httpd.server_close()


@pytest.fixture
def cs():
    made = []

    def make(mode):
        s = ConfigServer(mode); made.append(s); return s
    yield make
    for s in made: s.stop()


@pytest.mark.parametrize('action', ['warn', 'off'])
def test_warn_worker_runs_only_with_required_preview(env, cs, monkeypatch, action):
    monkeypatch.setenv('DS_OVERLAP_ACTION', action)
    s = cs('req')
    w = env.worker(s.url)
    assert w.run(once=True) == 0 and s.gets == 1
    assert any('preview.required=true' in m for m in env.logs)


@pytest.mark.parametrize('mode, why', [('noreq', 'preview.required=false'), ('old404', '옛 서버'), ('nokey', '옛 서버'),
                                       ('str', '옛 서버'), ('bad', '옛 서버')])
def test_warn_worker_refuses_when_not_required_or_unknown(env, cs, monkeypatch, mode, why):
    monkeypatch.setenv('DS_OVERLAP_ACTION', 'warn')
    s = cs(mode)
    w = env.worker(s.url)
    with pytest.raises(SystemExit) as ei:
        w.run(once=True)
    assert 'D34' in str(ei.value) and why in str(ei.value)


def test_warn_worker_unreachable_server_retries_then_refuses(env, monkeypatch):
    monkeypatch.setenv('DS_OVERLAP_ACTION', 'warn')
    slept = []
    w = env.worker('http://127.0.0.1:9', sleep=slept.append)
    with pytest.raises(SystemExit) as ei:
        w.run(once=True)
    assert '확인하지 못해 시작하지 않습니다' in str(ei.value) and len(slept) == DW.POLICY_TRIES - 1


def test_hold_worker_never_asks(env, cs):
    s = cs('noreq')
    w = env.worker(s.url)                                     # 기본 hold
    assert w.overlap_action == 'hold' and w.run(once=True) == 0 and s.gets == 0


def test_recheck_while_idle_stops_when_server_turns_required_off(env, cs, monkeypatch):
    monkeypatch.setenv('DS_OVERLAP_ACTION', 'warn')
    s = cs('req')
    w = env.worker(s.url)
    w.check_overlap_pairing()
    w._last_policy -= DW.POLICY_RECHECK_SEC + 1
    w.idle_heartbeat()                                        # 그대로 필수: 계속
    assert s.gets == 2
    s.mode = 'noreq'
    w._last_policy -= DW.POLICY_RECHECK_SEC + 1
    with pytest.raises(SystemExit):
        w.idle_heartbeat()
    # 도중 재확인의 연결 오류는 넘긴다(claim이 어차피 실패하고 다시 시도)
    w.server = 'http://127.0.0.1:9'
    w._last_policy -= DW.POLICY_RECHECK_SEC + 1
    w.idle_heartbeat()
    assert any('다시 확인하지 못했습니다' in m for m in env.logs)


def test_font_license_line_logged_at_start(env, cs, monkeypatch, tmp_path):
    s = cs('req')
    env.worker(s.url, check_env=True)
    line = [m for m in env.logs if '글꼴 라이선스 미확인' in m]
    assert len(line) == 1 and 'DS_FONT_LICENSE_STRICT=0' in line[0]           # 시험 환경(DS_ICC_DEV=1) auto -> 0
    # 운영 값(1)과 확인된 글꼴 수
    t = json.load(open(os.path.join(DW.ds_config.REPO_DIR, 'ds-editor', 'fonts.json'), encoding='utf8'))
    for f in t['fonts']:
        if f['id'] in ('nanum-gothic', 'nanum-myeongjo'): f['license_checked'] = True
    p = tmp_path / 'fonts.json'
    p.write_text(json.dumps(t, ensure_ascii=False), encoding='utf8')
    cfg = DW.ds_config.load({'DS_FONTS_JSON': str(p), 'DS_FONT_LICENSE_STRICT': '1'})
    ln = DW.font_license_line(cfg)
    assert ln.startswith('경고') and '미확인 7개/전체 9개' in ln and '서버 글꼴 4개 중 2개 미확인' in ln and 'STRICT=1' in ln
    assert '읽지 못했습니다' in DW.font_license_line(DW.ds_config.load({'DS_FONTS_JSON': str(tmp_path / 'none.json')}))
