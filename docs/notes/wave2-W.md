# wave2-W: A17 작업기 안정화, A18 로컬 보관 정리·재발급(작업기 쪽), A21 자리 (구현 담당 Opus)

작성 2026-12-03. 바꾼 파일: `tools/ds_worker.py`(다시 씀), `tools/ds_cleanup.py`(새), `tools/examples/job_ai.json`·`job_psd.json`,
`tools/tests/test_worker_lib.py`(도우미: 가짜 렌더 스텁·가짜 대기열), `test_worker_flow.py`, `test_worker_queue.py`, `test_cleanup_safety.py`.
진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

## 시험

`PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_worker_flow.py tools/tests/test_worker_queue.py tools/tests/test_cleanup_safety.py -q`
→ 46개 통과, 건너뜀 0(약 37초). 전체 `tools/tests` → 380 통과, 10 건너뜀(Chromium 없음, 제 시험 아님).
`test_worker_queue.py`는 실제 `ds_queue.py`를 127.0.0.1에 띄우고, 그중 하나는 실제 `render_job.py`(이제 `--result-json` 있음) + 합성 AI로 끝까지 갑니다.

## 완료한 것

### A17 (완료, systemd 파일만 못 함)
| PLAN 완료 기준 | 상태 | 증명 시험 |
|---|---|---|
| 출력 문장을 읽지 않고 결과 파일로 받음 | 완료. `render_job.py --help`에 `--result-json`이 있으면 그것을, 없으면 옛 "작업 … -> 폴더" 문장(호환) | `test_ready_via_result_file_even_if_stdout_wording_changes`(문구를 바꿔도 통과), `test_compat_stdout_path_without_result_option` |
| 렌더 중 점유 연장(60초) | 작업기 쪽 완료. **대기열에 `/api/worker/heartbeat`가 아직 없음**(아래 "다른 파일") | `test_heartbeat_keeps_long_render_alive`(점유 1초, 렌더 2초 → 연장 5회 이상, 업로드 성공) |
| 일시적 실패 3회 재시도(1·5·15분), 명세 오류·카탈로그 없음은 재시도 없음, 상한 후 `failed`+사유 | 완료 | `test_upload_409_retries_then_fails_without_rerender`, `test_render_timeout_retries_then_fails_and_kills_children`, `test_crash_and_transient_fail_are_bounded`, `test_spec_errors_fail_without_retry_or_render`(5종), `test_fail_classification_*` |
| 업로드 실패 시 다시 렌더하지 않고 같은 PDF를 다시 올림 | 완료 | 위 409 시험(렌더 1회, 업로드 4회), `test_upload_drop_reuploads_same_pdf`(연결 끊김) |
| 서버 30분 무응답에도 죽지 않고, 대기 간격 최대 60초 | 완료 | `test_server_down_backoff_up_to_60s_and_never_dies`(5,10,20,40,60,60…초), `test_once_with_server_down_exits_1`(W6) |
| 임시 폴더(`dsw_…`) 정리 | 완료. render_job의 임시 폴더도 `--work`로 그 안에 두어 강제 종료돼도 함께 지움 | 각 시험의 `leftovers() == []`, 실제 대기열 시험 |
| **무한 반복 W1(지금 대기열 그대로)** | 완료 | `test_long_render_does_not_loop_forever`: 실제 대기열, 점유 2초, 렌더 4초 → 렌더 정확히 4회 뒤 `failed`("4회 시도 후 실패: 렌더 시간 초과"), 그 뒤 10번 더 돌려도 렌더 0회 |
| systemd 파일, README 설치 방법 | **못 함** — `tools/deploy/`는 제 소유 파일이 아님 | — |
| heartbeat 기록으로 "마지막 응답 시각" 조회 | 대기열 쪽 일(아래) | — |

그 밖에:
- 새 업로드 방식: `POST /api/worker/<id>/meta`(JSON) 먼저 → `PUT …/result`에 파일 객체를 그대로(1MB씩 흘려 보냄), `Content-Length` 직접, `X-Content-SHA256`(파일을 1MB씩 읽어 계산). `X-Meta` 안 씀.
- 받은 작업을 `ds_spec.validate`로 다시 검증하고 `ds_spec.to_render_job`(+그림은 `resolve_asset`)으로 렌더 명세를 만듦. 원본은 `make_catalog.source_of`로(옛·새 카탈로그 모두). claim 응답에 명세 밖 항목(예: `source`)이 있으면 무시하지 않고 거부.
- 회원에게 보일 실패 사유에서 로컬 경로(두 단계 이상인 `/…/…`)를 `<경로>`로 지움(`public_error`).
- 작업 번호가 `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`가 아니면 아무것도 하지 않음(W5 일부). 렌더 결과 폴더가 `--out` 밖이거나 이름이 작업 번호와 다르면 거부.
- 렌더 시간 초과·점유 잃음 때 프로세스 그룹 전체(SIGTERM→5초→SIGKILL)를 끝냄(자식까지 끝나는 것 시험).
- 카탈로그 파일이 바뀌면 재시작 없이 다시 읽음.
- 시도 기록 `결과폴더/.ds_worker/attempts.json`: 작업기가 재시작하거나 같은 작업을 다시 점유해도 횟수가 이어짐. 실패로 끝난 작업이 다시 와도(실패 보고가 점유 만료 뒤에 도착해 무시된 경우) 렌더하지 않고 다시 보고. 30일 지난 기록은 버림.

### A18 (완료, systemd timer만 못 함)
- `tools/ds_cleanup.py`(새): 기본 시험 실행, `--apply`로만 실제 실행. 1단계 `print.pdf`·`print_HOLD.pdf` → 같은 폴더 `.trash/`(옮긴 시각을 `.trash/.trashed_at`에 먼저 기록), 2단계 24시간 뒤 삭제(기록이 없는 휴지통 파일은 지우지 않음), 90일 뒤 `job.json` → 레이어 이름만 남긴 축약본(`redacted` 시각), `meta.json`·`reissue.json`은 남김.
- 안전장치: 표식 `.ds_endprintfile`(일반 파일)이 없으면 거부, `--out`이 링크면 거부, `/`·홈 거부, `YYYY/MM/<작업번호>/` 안의 정해진 이름만, 모든 단계에서 링크를 따라가지 않음(실행 직전에 다시 확인), 발급 시각(`meta.json`의 `created`)을 모르면 건너뜀.
- `ds_cleanup.py init --out 폴더`: 빈 폴더이거나 `YYYY` 폴더·점 파일만 있을 때만 표식을 만듦(원본 폴더처럼 보이면 거부). 작업기는 **새로 만든 빈** `--out`에만 표식을 자동으로 둠(이미 내용이 있는 폴더는 경고만).
- 시험 14개: 기본 dry-run이 아무것도 안 바꿈(폴더 전체 해시 비교), 2단계 시간 경계, 만료 전(29.9일) 보존, 90일 축약, 표식 없음 / 표식이 링크 / `--out`이 링크 / 상위 폴더·`..` 경로 거부, 안쪽 링크 4종(작업 폴더·연도 폴더·`print.pdf`·`.trash`가 밖을 가리킴) 따라가지 않음, 구조 밖 파일 불변, `init` 거부.
- 재발급(작업기 쪽): 대기열 claim의 `"kind":"reissue","reissue":n,"sha256"`(다른 담당이 이미 넣음)을 읽어, 로컬 `print.pdf`의 해시가 `meta.json`·서버 해시와 같으면 렌더 없이 다시 올리고, 없거나 다르면 같은 명세로 다시 렌더(새 해시가 `meta.json`에 기록). 결과 폴더의 `reissue.json`에 차수·방식(`reupload`/`rerender`)·해시를 남기고, 메타에 `reissue`, `reissue_mode`를 보냄. 시험 `test_reissue_reuploads_local_pdf_then_rerenders_when_missing`, `test_failed_reissue_does_not_block_next_reissue`.

### A21 (하지 않음 — 자리만)
`Worker.fetch_asset()`에 할 일을 TODO로 적어 둠(`GET /api/worker/assets/<id>` → 작업 폴더로 흘려 받기 → `X-Content-SHA256` 확인 → `ds_spec.check_image_file`). 지금은 그림 편집이 오면 재시도 없는 실패("그림 편집은 아직 지원하지 않습니다"). 개발용으로 `DS_WORKER_ASSET_DIR`이 있으면 그 폴더에서 `ds_spec.resolve_asset`으로 가져옴.

## 사용법 변경

```bash
DS_WORKER_TOKEN=… python3 -I tools/ds_worker.py --server https://웹서버 --catalog catalog.json --out endprintfile
  [--interval 5] [--timeout 1800] [--state 폴더] [--once]
python3 -I tools/ds_cleanup.py init --out endprintfile        # 처음 한 번(작업기가 새 폴더를 만들었으면 이미 있음)
python3 -I tools/ds_cleanup.py --out endprintfile             # 시험 실행(기본)
python3 -I tools/ds_cleanup.py --out endprintfile --apply     # 실제(하루 1회 권장)
```
- `--once`: 대기 작업이 없으면 종료 코드 0, 서버에 닿지 못하면 1(전에는 오류로 죽음).
- `--timeout` 기본이 900 → 1800초. 대기열이 점유 연장을 모르면(지금) 자동으로 `점유 제한 − min(120, 점유 제한/4)`초(기본 480초)로 줄임. 즉 **지금 대기열에서는 8분 넘는 렌더는 실패 처리**됩니다(heartbeat가 들어가면 풀림).
- 예시 `tools/examples/job_*.json`: `print`는 `bleed_mm`, `marks`만, `job_id`는 `DS-…` 형식.

## 환경변수

| 이름 | 기본 | 설명 |
|---|---|---|
| `DS_WORKER_TOKEN` | (필수) | 작업기 토큰 |
| `DS_LEASE_SEC` | 600 | 대기열의 점유 제한. **대기열 서버와 같은 값** |
| `DS_WORKER_HEARTBEAT_SEC` | 60 | 점유 연장 간격 |
| `DS_WORKER_RENDER_TIMEOUT` | 1800 | 렌더 1회 제한(`--timeout`이 우선) |
| `DS_WORKER_RETRY_DELAYS` | `60,300,900` | 재시도 간격(개수 = 재시도 횟수) |
| `DS_WORKER_MAX_BACKOFF` | 60 | 서버 무응답 때 최대 대기 |
| `DS_WORKER_NAME` | 호스트 이름 | heartbeat에 보내는 이름 |
| `DS_WORKER_TMP` | 시스템 임시 폴더 | `dsw_…`를 만들 곳 |
| `DS_WORKER_ASSET_DIR` | 없음 | (개발용, A21 전) 회원 그림이 놓인 로컬 폴더 |
| `DS_WORKER_RENDER` | `tools/render_job.py` | (시험용) 렌더 프로그램 경로 |
| `DS_KEEP_PDF_DAYS` / `DS_TRASH_HOURS` / `DS_KEEP_EDITS_DAYS` | 30 / 24 / 90 | `ds_cleanup.py` 기간 |

## 다른 파일에 필요한 변경 (제가 고치지 않음)

1. **`tools/ds_queue.py` — 점유 연장(가장 중요)**: `POST /api/worker/heartbeat`, Bearer, 본문 `{"worker": "이름(64자 이하)", "jobs": ["DS-…", …]}`.
   처리: 작업기 이름별 마지막 응답 시각 기록(A29·A30용), `jobs` 중 `status='rendering'`인 것은 `claimed=now`로 연장, 아니면 `lost`에 넣음.
   응답 `200 {"ok":true,"lost":[…]}`. (작업기는 404·405를 "지원 안 함", 409를 "점유 잃음"으로도 이해함.) 이게 들어오면 작업기는 자동으로 렌더 제한을 줄이지 않고 재시도도 점유를 쥔 채 1·5·15분 간격으로 합니다.
   추가로 PLAN의 "시도 횟수 열"은 작업기 쪽 기록으로 대신했지만, 대기열에서도 `claim` 횟수를 세어 예를 들어 10회 넘으면 `failed`로 돌리면 작업기 기록이 지워진 경우까지 막힙니다.
2. `tools/ds_queue.py` — 재발급 실패 뒤 회원이 다시 요청하면 같은 차수(`reissue` 값)가 다시 옵니다. 작업기는 "실패 기록 뒤 점유 제한 ×3 넘게 지나 다시 온 재발급"을 새 요청으로 봅니다. claim에 요청마다 다른 값(예: `reissue_req` 일련번호)을 넣어 주면 이 시간 추정이 필요 없습니다.
3. `tools/deploy/ds-worker.service`, `ds-cleanup.service`·`.timer`(새로) + README 설치 방법: 전용 계정, `Restart=always`, `MemoryMax=`, `EnvironmentFile=/etc/ds/worker.env`, `KillMode=control-group`(작업기를 멈추면 렌더 자식도 함께), timer는 하루 1회 `ds_cleanup.py --out … --apply`. 소유 규칙상 만들지 않았습니다.
4. `tools/ds_config.py`: 위 `DS_WORKER_*`, `DS_KEEP_*`, `DS_TRASH_HOURS`를 기본값 표에 옮길 것(지금은 두 파일이 직접 읽음, 잘못된 값은 시작 거부).
5. `tools/README.md`, `docs/TODO.md`(진행자): 위 사용법·환경변수, `X-Meta` 대신 메타 선전송, REVIEW W1·W2·W3·W4·W6 해결, W7 중 "자동 재시작"은 3번 이후.

## 남은 것
- A17: systemd 파일(위 3). 한 번에 1건만 처리(D14의 "PSD 1 + AI 2 동시"는 안 함). 점유를 쥔 채 재시도를 기다리는 동안(최대 15분) 그 작업기는 다른 일을 하지 않음.
- A18: 작업기가 쓰던 옛 `dsw_…` 임시 폴더(이번 수정 전에 남은 것)는 정리하지 않음 — 운영 전에 한 번 손으로 지우세요. 실패·보류 건(`print_HOLD.pdf`)도 30일 규칙으로 함께 정리합니다(가정).
- A21: 위 자리만.
- 실제 Ghostscript/Chromium이 메모리 부족으로 죽는 상황, systemd 아래 동작은 확인하지 못함(스텁의 SIGKILL로만 시험).

## 가정
- "3회까지 재시도 … 3회 실패하면 failed"를 **첫 시도 + 재시도 3회 = 최대 4번 시도**로 읽었습니다(간격 1·5·15분이 3개라서). `DS_WORKER_RETRY_DELAYS`로 바꿀 수 있습니다.
- 일시적 실패로 보는 것: 렌더 시간 초과, 신호로 죽음(메모리 부족 등), 결과 파일 없음, render_job의 `retryable: true`(옛 판은 오류 문장에 TimeoutExpired·MemoryError·ConfigError 등), 원본 파일을 열 수 없음(원본 디스크가 잠시 빠졌을 수 있어서), 업로드·메타의 끊김·409·400(400이면 다음엔 다시 렌더). 재시도 없음: 명세 오류, 카탈로그에 없음, 검사 불합격(보류), render_job `retryable: false`, 411·413.
- 정리 기준 시각은 `meta.json`의 `created`(발급 시각). 재발급으로 다시 올려도 30일은 처음 발급부터(D09 "발급 후 30일 안").
- 표식 파일 이름 `.ds_endprintfile`, 축약본에 레이어 이름은 남김(개인정보가 아니라고 봄), 원본 경로는 축약본에서 지움.
