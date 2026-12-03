# wave4-Q: 대기열 접수 범위·heartbeat 점유, 작업기 렌더 연동(DS_ICC 점검·retryable·--work), 배포 틀(발송기·프록시), 통합 흐름 시험 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

바꾼 파일: `tools/ds_queue.py`, `tools/ds_worker.py`, `tools/deploy/ds-worker.service`, `tools/deploy/ds-worker.env.example`, `tools/deploy/README.md`,
새 `tools/deploy/ds-notify.service`, `tools/deploy/ds-notify.env.example`, `tools/deploy/nginx-ds.conf.example`.
시험: 새 `tools/tests/test_queue_ranges.py`(7), `test_worker_env.py`(13), `test_integration_flow.py`(1). 고친 시험: `test_queue_lib.py`(claim에 작업기 이름 선택),
`test_queue_worker_api.py`(이름 없는 점유 시험 +1, 기존 2개는 이름을 대고 claim), `test_queue_flow.py`(design_id를 서버 형식으로),
`test_worker_flow.py`(준비물이 DS_ICC를 지우지 않게, 기본 렌더 제한 값), `test_worker_assets.py`(기본 렌더 제한 값), `test_worker_queue.py`(이름을 대고 claim, DS_ALLOW_NO_ICC 전달),
`test_worker_lib.py`(스텁에 STUB_ERR·STUB_RETRY·STUB_ARGV).

## 시험
- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_queue_*.py tools/tests/test_worker_*.py tools/tests/test_cleanup_*.py tools/tests/test_integration_*.py`
  → **398 통과, 2 건너뜀**(Chromium 없음 1, root라 권한 시험 1), 약 3분. 새 시험 21개.
- 전체 `tools/tests` 한 번: 567 통과, 13 실패, 50 건너뜀. 실패 12개는 `test_render_*`(그 시각 다른 담당이 `render_job.py`·`ai_to_ds.py`를 고치는 중 — `TypeError: float - tuple`),
  다시 돌리니 `test_render_smoke.py` 통과. 1개는 `test_queue_designs.py::test_body_over_2mb_rejected`(서버가 큰 본문을 먼저 끊어 BrokenPipe, 따로 3번 돌려 모두 통과 — 시간에 기대는 시험).

## 완료한 것

### 1. 대기열 (`ds_queue.py`)
- **접수 범위 = 렌더 범위**: `POST /api/jobs`에서 `valid_spec` 뒤에 `render_range_error`가 `ds_spec.validate(명세, 공개 카탈로그, ds_config 값)` +
  `ds_spec.check_page_limit`를 부름 → 400 `code: "spec_range"`. 도련 0~`bleed_max_mm`(기본 3, 전에는 0~10을 받아 4~10mm는 렌더에서 실패),
  크기 10%~2000%·긴 변 10,000mm·PDF 한 페이지 5,000mm(도련·재단선 여백 포함), 디자인 번호·약관 판 형식이 작업기의 2차 검증과 같아짐.
  공개 카탈로그가 없으면 이름 목록만 명세의 이름으로 두고 나머지 규칙을 봄. 원본 크기(trim_mm)를 모르면 "가로 + 도련·여백 ≤ 한 페이지"만 확인.
  값은 대기열이 시작할 때 읽은 `ds_config.load()`(렌더와 같은 환경변수)라 `DS_BLEED_MAX_MM` 등을 바꾸면 접수·렌더가 함께 바뀜(시험).
- **heartbeat 점유 가로채기 수정**: 전에는 `worker IS NULL`이면 처음 연장한 작업기에게 점유를 넘김. 이제 claim 때 이름을 댄 작업기만 연장(`worker=?`).
  이름 없이(옛 작업기) 점유한 작업은 누구의 연장도 받지 않고 `lost`, 점유자·시각이 바뀌지 않으며 점유 제한 뒤 대기열로 돌아감(시험).

### 2. 작업기 (`ds_worker.py`)
- **시작 점검**: `check_render_env()`가 `ds_config`로 렌더와 같은 설정을 읽어 `DS_ICC` 없음 / 파일 없음 / 읽기 권한 없음 / ICC가 아님 / CMYK가 아님 /
  ds_config 오류면 작업을 하나도 가져오지 않고 한 줄 이유로 종료(Traceback 없음, 시험). `DS_ALLOW_NO_ICC=1`(시험용)은 경고만, `DS_PDFX=none`이면 ICC 불필요(렌더와 같은 조건).
- **retryable**: `--result-json`의 `retryable`을 따름(이미 있던 코드). 오류 문장과 무관함을 스텁(문장은 영구처럼 보여도 retryable=참 → 4회, 반대 → 1회)과
  **실제 render_job**(투명도 AI 3600mm, `DS_RENDER_TIMEOUT=1` → 렌더 스스로 retryable=참 → 4회 후 실패 / 깨진 원본 → retryable=거짓 → 1회)으로 시험.
- **강제 종료 시간 > 렌더 상한**: 기본 `DS_WORKER_RENDER_TIMEOUT` = `DS_RENDER_TIMEOUT` + 120초(전에는 둘 다 1800 → 작업기가 먼저 죽이면 결과 파일이 없음). 더 짧게 주면 시작 때 경고.
- **`--work` 전용 폴더**: `--work` / `DS_WORKER_WORK`(옛 `DS_WORKER_TMP`도 읽음), 기본 `<state>/work`(전에는 시스템 임시 폴더). 700으로 만들고 심볼릭 링크·결과 폴더와 같은 곳은 거부.
  작업마다 그 안 `dsw_…`, render_job은 `--work dsw_…/render`. 시작할 때와 한 시간마다 `DS_WORK_STALE_HOURS`(24)보다 오래된 `dsw_…`만 지움(작업기가 강제 종료돼 남은 회원 글자 정리).
- 추가: 렌더가 정상 종료한 뒤 그 프로세스 그룹에 남은 자식(고아 Ghostscript 등)을 SIGKILL로 정리(`kill_group`). 이 코드를 빼면 시험이 실패하는 것을 확인.

### 3. 배포 틀 (`tools/deploy/`) — 설치·실행·켜기는 하지 않음
- `ds-notify.service`(웹서버 장비, 대기열과 같은 계정 `ds-queue`·data 폴더 읽기·쓰기, 상시 실행 30초 주기라 timer 없음, 사설망 차단) + `ds-notify.env.example`(어댑터 기본 log, 비밀값 칸 비움).
- `nginx-ds.conf.example`: HTTPS 종료 → `127.0.0.1:8800`, 편집기 정적 파일과 `/api/`·`/auth/`·`/d/`·`/admin`을 같은 출처로, `/admin`은 사내 IP만(그 밖 404),
  `X-Forwarded-For`를 `$remote_addr`로 덮어씀(`DS_TRUST_PROXY=1`과 짝), 작업기 업로드 510MB 흘려 올리기, `/d/` 흘려 내리기, 로그에서 `/d/…` 가림.
- `ds-worker.service`: `--work /srv/ds/work` + `ReadWritePaths`, ICC 위치 설명. `ds-worker.env.example`: `DS_ICC` 필수 줄(자리 표시 경로), `DS_RENDER_TIMEOUT`·`DS_WORK_STALE_HOURS`.
- `README.md`: 표, 위치 표(`/srv/ds/work`, ICC), 설치 단계에 ICC·작업 폴더·시작 점검, 5절 발송기, 6절 프록시.
- 문법: `systemd-analyze verify`(systemd 255)로 네 유닛(worker, cleanup service·timer, notify) 통과(파이썬 경로만 이 환경 것으로 바꿔서). `security --offline` 노출 점수 notify 3.0, worker 3.8.
  **nginx는 이 환경에 없어 `nginx -t`를 하지 못함.**

### 4. 통합 점검 (`test_integration_flow.py`)
- 실제 `ds_queue.py`(공개 카탈로그, `DS_TTL_SEC=25`) + 실제 `ds_worker.py` 명령줄(`--once --work`) + 실제 `render_job.py`(합성 AI, Chromium 불필요).
  접수(범위 밖 400 두 건 + 정상 201) → 렌더·업로드(로그에 회원 글자 없음, 작업 폴더 비워짐) → 확인 화면 GET(횟수 불변) → POST 다운로드(해시 = 헤더 = meta = 작업기 보관본)
  → PDF 검사(pypdf로 열림·1쪽·TrimBox 360×60mm, `pdffonts` 0개, `pdfimages` cmyk·gray만, RGB 색 공간·`rg/RG` 연산자 없음, 출력 의도 N=4, Ghostscript inkcov 끝까지 읽음)
  → 실제 정리 스레드로 만료(상태 expired, 화면·다운로드 410, 서버 파일 삭제). 렌더+업로드 약 1.1초, 시험 전체 약 27초.
  RGB 검사가 실제로 잡는지 reportlab RGB PDF로 따로 확인함.

## 환경변수 변경
| 이름 | 어디 | 변경 |
|---|---|---|
| `DS_ICC` | 작업기 | **작업기 시작 조건**(없으면 시작하지 않음). 값은 렌더와 같은 것 |
| `DS_WORKER_RENDER_TIMEOUT` | 작업기 | 기본 1800 → `DS_RENDER_TIMEOUT`+120(1920) |
| `DS_WORKER_WORK` / `--work` | 작업기 | 새로. 기본 `<state>/work`. `DS_WORKER_TMP`는 같은 뜻의 옛 이름 |
| `DS_RENDER_TIMEOUT`, `DS_WORK_STALE_HOURS` | 작업기 | ds_config 값을 작업기도 읽음(강제 종료 시간, 남은 dsw_ 정리) |
| `DS_BLEED_MAX_MM`, `DS_SIZE_*`, `DS_PAGE_MAX_MM`, `DS_MARKS_SLUG_MM`, `DS_SPEC_*` | 대기열 | ds_config 값을 대기열 접수도 씀(렌더와 같은 값이어야 함 — 웹서버와 작업기 환경에 같게) |
| (heartbeat) | 대기열 API | 이름 없이 claim한 작업은 연장 불가(`lost`) |

ds_config로 옮겨야 할 새 설정(제가 고칠 수 없음): `DS_WORKER_WORK`, `DS_WORKER_RENDER_TIMEOUT`(기본식 포함), 작업기의 그 밖 `DS_WORKER_*`(wave2-W·wave3-W와 같음), 대기열 `SETTINGS` 전체(wave3-Q와 같음).

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `tools/render_job.py`: `DS_RENDER_MAX_MEM_MB`를 아주 작게(80~150MB) 주면 numpy/OpenBLAS가 "Memory allocation still failed … giving up"으로 프로세스를 끝내 **`--result-json`을 쓰지 못함**(직접 확인). 작업기는 "결과 파일 없음 = 일시적 실패"로 다루어 문제는 없으나, 메모리 한도 실패가 `retryable`로 보고되지 않음. 기본 16GB에서는 해당 없음.
2. `tools/ds_config.py`: 위 "옮겨야 할 설정". `render_timeout` 최솟값이 1초(정수)라 시험에서 렌더 시간 초과를 일으키려면 무거운 원본이 필요했음(참고).
3. `ds-editor/app.js`: `termsVersion`이 빈 문자열이면 `terms_version: ''`을 보내는데, 이제 접수에서 400(전에는 접수되고 작업기에서 실패). 기본값 'draft-0'이라 지금은 문제없음. 빈 값이면 키를 빼는 편이 안전.
4. `tools/README.md`, `docs/TODO.md`(진행자): 위 표, deploy README 5·6절 안내, REVIEW/wave3-W 걱정 "heartbeat 가로채기" 해결, wave2-R 2·3번 해결, A32 첫 기준(전체 흐름 시험) 해결.
5. 대기열 서버 자체의 systemd 파일(`ds-queue.service`)은 아직 없음(B06). 발송기·프록시 예시는 계정 `ds-queue`, data `/srv/ds-queue/data`, 포트 8800을 가정.

## 남은 것
- A32 나머지(업로드 50% 끊김, 작업기 2개 동시, 회원 20명 동시, 처리량 측정)는 하지 않음.
- 실제 nginx·systemd 아래 실행 확인(이 환경 불가). nginx 문법 미확인.

## 가정
- 사내 IP 대역(10/8, 192.168/16), 웹서버 경로(`/opt/ds/ds-editor`, `/srv/ds-queue/data`), 인증서 경로, ICC 자리 표시 경로 `/opt/ds/icc/printer_CMYK.icc`는 예시 값.
- 강제 종료 여유 120초는 추측(렌더가 SIGALRM 뒤 결과를 쓰는 데 충분하다고 봄).
- 공개 카탈로그의 `bleed_default_mm`가 한도 밖이면 ds_spec처럼 0으로 봄(거부하지 않음).

## 걱정되는 것
- 웹서버와 작업기가 서로 다른 `DS_BLEED_MAX_MM` 등을 가지면 다시 어긋남(두 장비 환경 파일을 같게 관리해야 함). 편집기 `config.js`의 같은 값도 손으로 맞춰야 함.
- 이름 없이 claim하는 옛 작업기는 이제 점유 연장이 전혀 안 됨(렌더가 점유 제한보다 길면 두 번 처리될 수 있음). 지금 작업기는 이름을 보내므로 해당 없음.
- `kill_group`은 렌더의 프로세스 그룹 전체를 SIGKILL — 렌더가 일부러 남겨 두는 백그라운드 자식이 있다면 같이 끝남(지금은 없음).
- 기존 `test_worker_assets.py::test_lost_during_upload_aborts_stream`가 제 변경 전 기준 실행에서 1번 실패(이후 3번 통과). 시간에 기대는 시험으로 보이며 원인은 확인하지 못함.

## 확인하지 못한 것
- 실제 systemd에서 `--work /srv/ds/work`·ICC 읽기 권한, 실제 nginx에서 같은 출처·`/admin` 차단·대용량 흘려 올리기.
- 실제 인쇄소 ICC(JapanColor 등)로 시작 점검(Ghostscript 기본 CMYK 프로파일로만 확인).
