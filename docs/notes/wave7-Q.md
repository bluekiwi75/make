# wave7-Q: 다운로드·조회를 일반 IP 한도에서 분리 (wave6-R 4번, 구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. 숫자 기본값은 모두 추측이며 설정으로 뺐습니다.

바꾼 파일: `tools/ds_queue.py`, `tools/loadtest.py`(`--editor-calls`, 새 한도 이름), `docs/WIZHOME_TOKEN.md`(8절 새로),
`tools/tests/test_queue_lib.py`(RELAX에 새 한도 4개 = 0), `tools/tests/test_load_queue.py`(기본 한도 시험 바꿈 + 1개), **새** `tools/tests/test_queue_dlrate.py`(11).

## 문제 (wave6-R 측정)
서버 기본 한도에서 회원 20명이 한 IP(사무실)로 쓰면 IP당 분당 60건(`DS_RATE_IP_PER_MIN`)을 나눠 써서, 완료된 파일의 확인 화면·다운로드(`/d/…`)가 429.

## 고친 것

| 요청 | 전 | 후 |
|---|---|---|
| `/d/…`(확인 화면 GET/HEAD, 다운로드 POST, 화면의 재발급 단추), 로그인 회원 | 일반 IP 60 + 회원 60 | 회원별 `DS_RATE_DOWNLOAD_PER_MIN`(30) + IP 상한 `DS_RATE_DOWNLOAD_IP_PER_MIN`(600). 일반 한도에 세지 않음 |
| `/d/…`, 비로그인 | 일반 IP 60 | 그대로(어차피 401) |
| 틀린 `/d/` 링크(서명 틀림, 남의 작업 링크) | 일반 IP 60 안에서 403 | **실패 통**: IP별 `DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN`(10), 회원별 `DS_RATE_DOWNLOAD_FAIL_PER_MIN`(5). 통이 비면 그 IP·회원의 `/d/` 요청을 **링크를 보기 전에** 429(+Retry-After, HTML). 맞는 링크·만료·지난 링크(재발급 전)는 실패로 세지 않음 |
| 내 작업 목록 `GET /api/jobs`, 로그인 회원 | 일반 IP 60 + 회원 60 + 목록 30 | 조회 IP 상한 `DS_RATE_STATUS_IP_PER_MIN`(600, 상태 조회와 같은 통) + 회원별 목록 `DS_RATE_JOBS_LIST_PER_MIN`(30) |
| 작업 상태 `GET /api/jobs/<id>`, 미리보기 상태·PNG `GET /api/previews/<id>[/png]` | wave5·6에서 이미 분리(조회 IP 600 + 회원 120) | 그대로(부하 시험으로 429 없음 확인) |

- 서명 링크·로그인·본인 확인·위조 방지(csrf)·다운로드 횟수·만료는 바꾸지 않음(시험 `test_office_members_download_while_general_ip_limit_is_used_up` 끝부분 + 기존 `test_queue_download.py` 전부 통과).
- 대입 방어는 전보다 엄격: 틀린 링크는 전에는 IP당 분당 60번까지 시도 가능 → 이제 10번(회원은 5번), 넘으면 맞는 링크도 잠시 막힘.
  링크 서명은 HMAC-SHA256 128비트라 원래 대입이 현실적이지 않지만, 지시대로 더 엄격히 셈.
- 새 `RateLimiter.peek()`(토큰을 쓰지 않고 통이 비었는지만 봄).
- `DS_TRUST_PROXY` 사용 조건: `docs/WIZHOME_TOKEN.md` 8절(프록시 없으면 0, nginx 하나 + 127.0.0.1에만 붙을 때만 1, 프록시가 있는데 0이면 사이트 전체가 한 IP로 보임, 다단 프록시 주의).

## 측정 (`tools/loadtest.py`, 서버 기본 한도, 회원 20명 같은 IP, 2건씩, 작업기 3, 가짜 렌더 0.3초)

| 사례 | 요청 | 접수 성공률 | 429 비율 | 다운로드 성공(완료 중) | 첫 429 전 요청 | 429가 난 곳 |
|---|---|---|---|---|---|---|
| 기본 흐름(로그인→접수→조회→확인 화면→다운로드) **전** | 157 | **57.5%**(23/40) | **26.8%**(42) | 5/23 | 91 | 접수 17, 확인 화면 7, 다운로드 18 |
| 같은 흐름 **후** | 230 | **100%**(40/40) | **0%** | 40/40 | 없음 | 없음 |
| + 미리보기 + `--editor-calls`(`/api/me` 처음·발급 직전, 내 작업 목록 처음·작업 끝) **전** | 192 | **0%**(0/40) | **61.5%**(118) | 0/0 | 41 | `/api/me` 38, 미리보기 요청 36, 접수 40, **작업 목록 4** |
| 같은 흐름 **후** | 261 | **5%**(2/40) | **36.0%**(94) | 2/2 | 110 | `/api/me` 37, 미리보기 요청 19, 접수 38 (조회·목록·다운로드 0) |
| (참고) 후 + `DS_RATE_IP_PER_MIN=300` | 502 | 100% | 1.2%(6) | 40/40 | 300 | 미리보기 요청 6(미리보기 IP 한도 30) |

- 상태 조회·미리보기 조회·PNG는 전에도 429 없음(이미 분리). 내 작업 목록은 전에 429(4건)가 있었고 일반 통을 써서 접수를 막는 데 보탬 → 분리함.
- **남은 문제(결정 필요, 고치지 않음)**: 편집기 흐름 그대로면 로그인(`/auth/handoff`)·`/api/me`·미리보기 요청·발급 접수가 일반 IP 60을 나눠 써서
  20명 사무실에서 접수 성공 5%. 이 넷은 조회가 아니라(로그인·쓰기·등급 재확인) 지시 범위 밖으로 봄.
  선택지: (가) `DS_RATE_IP_PER_MIN`을 300 정도로(위 참고 줄: 접수 100%), (나) 로그인 회원 요청은 회원 한도 + 넓은 IP 상한으로(다운로드와 같은 방식, 비로그인만 60),
  (다) `/api/me`만 조회 통으로. 대입 방어 관점에서는 (나)가 비로그인 한도를 그대로 두므로 가장 덜 약해짐. → Fable 결정.
- 실행: `python3 -I tools/loadtest.py --members 20 --jobs 2 --workers 3 --delay 0.3 --limits default [--preview --editor-calls]`.

## 시험
- 새 `tools/tests/test_queue_dlrate.py` 11개: 사무실 IP의 일반 통을 다 쓴 뒤에도 회원 6명 확인 화면·다운로드·목록·상태 200(일반 요청은 계속 429, 본인·csrf·로그인 유지),
  회원 다운로드 한도(IP를 바꿔도 회원 기준), IP 상한, 틀린 링크 IP 실패 통(비로그인 포함, 다른 IP는 영향 없음, 맞는 링크는 세지 않음),
  남의 링크 회원 실패 통, 비로그인은 일반 한도, `DS_TRUST_PROXY=0`이면 XFF로 실패 통을 못 피함, 목록 회원 한도·IP 상한, `peek` 단위, `settings` 출력.
  고치기 전 코드로 돌리면 10개 실패(확인함).
- `test_load_queue.py::test_load_default_limits_same_ip`: 전에는 "접수 429가 나야 함"을 단언 → 이제 "완료된 작업은 모두 내려받음, 조회 종류 429 0".
  새 `test_load_default_limits_same_ip_editor_calls`: 조회 종류 429 0, 남는 429는 로그인·/api/me·미리보기 요청·접수뿐.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tools/tests/test_queue_*.py tools/tests/test_worker_*.py tools/tests/test_cleanup_*.py tools/tests/test_integration_*.py`
  → **520 통과, 2 건너뜀**(Chromium headless shell 없음, root), 3분 26초 (wave6-Q 509 + 새 11).
- `python3 -m pytest -m slow tools/tests/test_load_queue.py -s` → **4 통과**(61초).

## 환경변수 (대기열, `python3 -I tools/ds_queue.py settings`에 나옴) — `ds_config.py`로 옮길 것(같은 이름)
| 이름 | 기본값 | 설명 |
|---|---|---|
| `DS_RATE_DOWNLOAD_PER_MIN` | 30 | 로그인 회원별 분당 `/d/` 요청 |
| `DS_RATE_DOWNLOAD_IP_PER_MIN` | 600 | IP별 분당 `/d/` 요청(로그인 회원, 사무실 상한) |
| `DS_RATE_DOWNLOAD_FAIL_PER_MIN` | 5 | 회원별 분당 틀린 `/d/` 링크 |
| `DS_RATE_DOWNLOAD_FAIL_IP_PER_MIN` | 10 | IP별 분당 틀린 `/d/` 링크 |
- 뜻이 바뀐 것: `DS_RATE_STATUS_IP_PER_MIN`(600)이 이제 내 작업 목록도 셈(설명 문구 바꿈).

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `tools/ds_config.py`(A03 담당): 위 4개 설정.
2. `tools/README.md`, `docs/TODO.md`(진행자): 위 표, wave6-R "다른 파일" 4번 해결, loadtest `--editor-calls`.
3. 편집기(`ds-editor/app.js`): 없음. 다만 `/d/` 429 화면이 HTML이므로 그대로 보이면 됨.
4. DECISIONS(Fable): 위 "남은 문제"의 일반 IP 한도 선택지.

## 가정
- 숫자(회원 30/분, IP 600/분, 틀린 링크 IP 10·회원 5)는 추측. 회원 한 명이 확인 화면 + 다운로드를 5번 받아도 10건이라 30이면 충분하다고 봄.
- "틀린 링크"는 서명 틀림·형식 틀림·남의 작업. 로그인 안 한 상태로 맞는 링크를 연 것(메일 링크)은 실패로 세지 않음(일반 IP 한도로 셈).
- 틀린 링크가 넘치면 그 IP의 맞는 링크도 잠시(최대 약 6초/건 회복) 막힘 — 같은 사무실 누군가가 틀린 링크를 10번 열면 그 사무실의 다운로드가 잠깐 멈춤. 대입 방어를 우선함.
- 한도는 프로세스 메모리(서버 1개 전제, 전과 같음).

## 확인하지 못한 것
- 실제 nginx 뒤(`DS_TRUST_PROXY=1`)에서의 동작(시험은 X-Forwarded-For를 직접 넣음). 실제 사무실 NAT·인터넷 지연.
- 실제 브라우저가 429 HTML 화면의 Retry-After를 어떻게 보여 주는지.
