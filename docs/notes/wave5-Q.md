# wave5-Q: 서버 한도 내려 주기, 내 작업 목록, 권리 확인 기록, 약관 판 빈 값, 조회 간격 힌트, BrokenPipe 불안정 원인 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

바꾼 파일: `tools/ds_queue.py`, `tools/tests/test_queue_lib.py`(QServer가 없는 폴더를 만들고, 권리 확인을 시험 서버에서 끔 — 아래 "가정"),
`tools/tests/test_queue_designs.py`(+1, 결정적 재현 시험), `tools/tests/test_queue_stream.py`(+1),
새 `tools/tests/test_queue_rights.py`(26), `tools/tests/test_queue_joblist.py`(28).

## 시험
- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_queue_*.py tools/tests/test_worker_*.py tools/tests/test_cleanup_*.py tools/tests/test_integration_*.py`
  → **454 통과, 2 건너뜀**(Chromium headless shell 없음 1, root 권한 1), 약 3분. 같은 묶음을 한 번 더 돌렸을 때는 453 통과 1 실패 —
  실패는 `test_worker_assets.py::test_lost_during_upload_aborts_stream`의 `fq.partial == []`(아래 6번에서 원인 설명, 제 파일 아님).
- `DS_CHROMIUM=/opt/pw-browsers/chromium ... pytest tools/tests/test_editor_*.py` → **31 통과**(실서버 시험 `test_editor_real.py` 포함).
- 새 시험 56개(권리 26, 목록·한도·조회 28, drain 2).

## 완료한 것

### 1. 서버 한도 내려 주기 — 완료
- 새 `GET /api/config`(로그인 없이, 일반 IP 한도 적용)와 `GET /api/me`에 같은 값: `image_edits`(= `DS_IMAGE_EDITS`), `limits`, `poll`, `rights`, `terms_required`.
- `limits`는 접수·업로드·저장이 실제로 쓰는 값: 도련 `bleed_min_mm`(0)·`bleed_max_mm`, `size_min_pct`, `size_max_pct`, `size_max_long_mm`, `page_max_mm`,
  `marks_slug_mm`(ds_config 값, ds_config·ds_spec이 없으면 None이고 도련은 10), 글자 `max_texts`·`max_text_len`·`max_name_len`, 그림 `max_images`
  (대기열 상수와 ds_config `spec_max_*` 중 작은 값), `image_types`, `image_max_bytes`, `image_max_pixels`, `image_max_side`, `preview_side`,
  `asset_quota_bytes`, `design_max_bytes`, `design_max`, `design_max_assets`. 비밀값·회원 정보 없음(시험).
- 시험: `DS_BLEED_MAX_MM=2` 등으로 띄우면 내려 준 값이 바뀌고, 도련 2는 201·3은 400 `spec_range`(내려 준 값 = 접수 판단).

### 2. 내 작업 목록 `GET /api/jobs` — 완료
- `?limit=1~100`(기본 30), `?before=<앞 쪽의 next>` (작업 번호 커서, created·id 순). 본인 것만, 최근 순.
- 항목: `id, issue_id, product_id, status(기한 지난 ready는 expired), created, finished, expires, expires_at, downloads, max_downloads,
  reissue, reissue_pending, reissue_left(발급된 것), design_id`. **편집 글자·그림 번호·실패 사유 문장·다운로드 링크는 넣지 않음**(사유·링크는 `GET /api/jobs/<id>`).
- 거부: 모르는 인자·중복 인자·형식 틀린 limit 400 `bad_query`, 남의 작업 번호나 없는 번호를 커서로 400 `bad_cursor`(같은 응답).
- 속도: 일반 IP·회원 한도 + 회원별 `DS_RATE_JOBS_LIST_PER_MIN`(30).
- 시험: 남의 것 안 보임, 위조 쿠키·다른 서버 키 쿠키·`X-User` 401, B 쿠키+`X-User: A`는 B 목록, 경로 조작(`..`, `%2e%2e`, `%00`), SQL 문자열 커서, 쪽 넘기기, 속도.

### 3. 권리 확인 기록 — 완료
- `GET /api/rights` → `{required, terms_version, acked, acked_version, acked_at}`. `POST /api/rights {"terms_version"}` → 처음 201, 다시 200(처음 시각 유지).
- 저장: 새 표 `rights_ack(sub, terms_version, ts)`만. 그림 내용·파일 이름 저장 안 함(업로드 머리말에 파일 이름을 넣어도 DB 파일에 없음을 시험).
  발급 기록과 같이 `DS_RECORD_KEEP_DAYS`(5년) 뒤 삭제.
- `POST /api/assets`: `DS_REQUIRE_RIGHTS_ACK=1`(기본)이면 확인이 없을 때 본문을 읽기 전에 403 `rights_required`(+ `terms_version`).
  `DS_RIGHTS_TERMS_VERSION`을 정하면 그 판의 확인만 인정하고 다른 판 POST는 409 `rights_version`(문구가 바뀌면 다시 묻게).
- 판 형식은 ds_spec과 같은 `[0-9A-Za-z._-]{1,20}`, 아니면 400 `terms_version`. CSRF·로그인·회원 한도 적용(시험).

### 4. 약관 판 빈 값 — 완료
- 접수에서 `terms_version`이 `""`, 공백뿐, `null`이면 **키가 없는 것으로 처리**(201, 작업기 명세에도 키 없음).
- 형식이 틀리면 400 `terms_version`(전에는 `spec_range`의 ds_spec 문장). 새 설정 `DS_TERMS_REQUIRED=1`이면 없거나 빈 값을 400 `terms_required`.
- 그 밖 명세 형식 오류 400에 `code: "spec_invalid"`를 붙임(문장은 그대로).

### 5. 조회 폭주 완화 — 완료
- `GET /api/jobs/<id>` 응답에 `poll_after_sec`와 같은 값의 `Retry-After` 머리말: 만드는 중 `DS_POLL_RENDERING_SEC`(5),
  대기·재발급 대기 `DS_POLL_QUEUED_SEC`(10) + 앞 건수 × `DS_POLL_PER_AHEAD_SEC`(2), 상한 `DS_POLL_MAX_SEC`(60).
  끝난 상태(ready, downloaded, expired, failed, hold)는 `null`이고 머리말 없음 = 그만 조회.
- `ahead`는 이제 `reissue_queued`도 접수 순서로 셈(작업기가 두 상태를 created 순으로 가져가므로), `reissue_queued`에도 `ahead`를 줌.
- 로그인 회원의 상태 조회는 일반 IP 60·회원 60 한도에서 빼고 따로 셈: 회원별 `DS_RATE_STATUS_PER_MIN`(120), IP별 `DS_RATE_STATUS_IP_PER_MIN`(600).
  비로그인 조회는 일반 IP 한도. 시험: IP·회원 한도 6에서 상태 조회 25번 뒤에도 `/api/me` 200, 상태 한도 넘으면 429 + Retry-After.

### 6. BrokenPipe 불안정 — 하나는 서버 원인을 찾아 고침, 하나는 시험 쪽 시간 가정(제 파일 아님)
- **`test_queue_designs.py::test_body_over_2mb_rejected` — 진짜 원인은 서버.** 서버가 본문을 읽기 전에 413을 보내고 바로 닫으면,
  읽지 않은 본문이 남은 소켓을 운영체제가 RST로 닫아, 아직 본문을 보내던 상대(http.client, 브라우저)는 응답 대신 BrokenPipe/연결 재설정을 받음.
  장비가 빨라 본문을 먼저 다 밀어 넣으면 통과, 늦으면 실패. 운영에서도 413·403·429가 "연결 끊김"으로 보일 수 있던 문제.
  - 재현: 머리말 뒤 0.3초 쉬고 본문을 보내는 시험(`test_early_reject_drains_body_no_broken_pipe`) — 고치기 전 `BrokenPipeError`로 실패, 고친 뒤 통과.
    `DS_DRAIN_MAX_BYTES=0`(끔)으로 띄우면 다시 `BrokenPipeError`(직접 확인).
  - 고침: `drain_unread()` — 응답을 보낸 뒤 남은 본문을 `DS_DRAIN_MAX_BYTES`(8MB)까지 읽어 버리고 닫음. 1초(`DS_DRAIN_IDLE_SEC`) 동안 오지 않거나
    평균 속도가 `DS_MIN_RATE`보다 느리면(처음 5초 여유) 그만둠, 8MB보다 크면 읽지 않고 바로 닫음(기존 "본문 전에 413, 2초 안에 닫힘" 시험 유지).
    시험: `test_rejected_body_drain_is_bounded`(무응답 1초, 9MB 즉시, 0.5초마다 1바이트는 10초 안에 닫힘). 원래 시험은 약하게 만들지 않음.
- **`test_worker_assets.py::test_lost_during_upload_aborts_stream` — BrokenPipe가 아니라 시험의 시간 가정.** 실패 모양은 `assert fq.partial`(빈 목록).
  작업기는 lost를 받은 뒤 0.05초 안에 멈추지만(정상), 그때 이미 소켓 버퍼에 들어간 약 3MB를 가짜 대기열이 64KB/10ms 속도로 마저 읽고 EOF를
  본 뒤에야 `fq.partial`에 기록함. 측정(저장소 밖 조사용 시험): 멈춘 뒤 기록까지 0.44~0.50초, CPU 부하 6개를 걸면 0.57초.
  시험은 고정 `time.sleep(0.5)` 뒤 확인하므로 경계에서 갈림. 이번 전체 실행에서도 1번 그대로 실패함. 작업기·대기열 코드 결함 아님.

## API·환경변수 변경

| 무엇 | 전 | 후 |
|---|---|---|
| `GET /api/config` | 없음(404) | 공개: `{image_edits, limits{…}, poll{rendering_sec,queued_sec,per_ahead_sec,max_sec}, rights{required,terms_version}, terms_required}` |
| `GET /api/me` | `sub,tier,tier_exp,csrf,can_issue,tier_fresh,quota,recheck_url` | + `image_edits, limits, poll, terms_required, rights{required,terms_version,acked,acked_version,acked_at}` |
| `GET /api/jobs` | 없음(404) | `?limit&before` → `{items:[…], next, limit}` / 400 `bad_query`·`bad_cursor` / 429 |
| `GET\|POST /api/rights` | 없음 | 상태 / `{"terms_version"}` → 201·200 `{ok,terms_version,acked_at}`, 400 `terms_version`, 409 `rights_version` |
| `POST /api/assets` | 로그인만 | + 권리 확인 없으면 403 `rights_required`(기본) |
| `POST /api/jobs` | 빈 `terms_version` → 400 `spec_range` | 빈 값·null = 키 없음. 형식 오류 400 `terms_version`, (설정 시) 400 `terms_required`, 그 밖 형식 400에 `spec_invalid` |
| `GET /api/jobs/<id>` | — | + `poll_after_sec`, `Retry-After`(진행 중만), `reissue_queued`에도 `ahead`. 상태 조회 한도 따로 |
| 거절 응답 뒤 | 바로 닫음(RST 가능) | 8MB까지 남은 본문을 읽고 닫음 |

새 환경변수(대기열, `python3 -I tools/ds_queue.py settings`에 나옴): `DS_REQUIRE_RIGHTS_ACK`(1), `DS_RIGHTS_TERMS_VERSION`(''), `DS_TERMS_REQUIRED`(0),
`DS_JOBS_LIST_DEFAULT`(30), `DS_JOBS_LIST_MAX`(100), `DS_RATE_JOBS_LIST_PER_MIN`(30), `DS_RATE_STATUS_PER_MIN`(120), `DS_RATE_STATUS_IP_PER_MIN`(600),
`DS_POLL_RENDERING_SEC`(5), `DS_POLL_QUEUED_SEC`(10), `DS_POLL_PER_AHEAD_SEC`(2), `DS_POLL_MAX_SEC`(60), `DS_DRAIN_MAX_BYTES`(8000000), `DS_DRAIN_IDLE_SEC`(1.0).
새 DB 표 `rights_ack`(시작 때 자동 생성).

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `ds-editor/app.js`(편집기 담당):
   - 권리 확인 창에서 "예"를 누르면 `POST /api/rights {"terms_version": <권리 문구 판>}`(CSRF 머리말)을 보내고 성공한 뒤 업로드. 판단은 `localStorage` 대신
     `me.rights.acked`로(다른 기기에서도 한 번). 업로드가 403 `rights_required`면 확인 창을 다시 띄움, 409 `rights_version`이면 새 문구로 다시 확인.
     **이 전환이 끝나면 `tools/tests/test_queue_lib.py`의 `e['DS_REQUIRE_RIGHTS_ACK'] = '0'` 한 줄을 지워 주세요**(지금은 편집기·작업기 실서버 시험을 위해 끔).
   - `config.js`의 `bleedMaxMm`, `sizeMinPct`, `sizeMaxPct`, `sizeMaxLongMm`, `pageMaxMm`, `marksSlugMm`과 그림 한도는 `me.limits`(비로그인은 `GET /api/config`)를 우선 쓰고,
     없을 때만 config.js 값. 도련 선택지는 `0..bleed_max_mm` 정수.
   - 내 작업함: `GET /api/jobs?limit=30`(+`next`로 더 보기)를 브라우저 기록 대신(또는 함께) 사용.
   - 조회: 응답의 `poll_after_sec`(없으면 `Retry-After`, 둘 다 없으면 `pollMs`)만큼 기다렸다 다시 조회, `null`이면 멈춤. 429면 `Retry-After`를 따름.
   - `termsVersion`이 비어도 이제 서버가 받음(운영에서 약관 필수로 하려면 `DS_TERMS_REQUIRED=1`).
2. `tools/tests/test_worker_assets.py`(작업기 담당): `test_lost_during_upload_aborts_stream`의 `time.sleep(0.5)`를
   `deadline = time.time() + 30; while not fq.partial and time.time() < deadline: time.sleep(0.05)`로 바꾸기(단언은 그대로 — 약해지지 않음).
3. `tools/ds_config.py`(A03 담당): 위 새 설정을 기본값 표로 옮길 때 같은 이름으로. `image_max_side`는 ds_config에 있으나 대기열은 아직 자기 `DS_IMAGE_MAX_SIDE` 설정을 씀(같은 환경변수 이름이라 값은 같음).
4. `tools/README.md`, `docs/TODO.md`(진행자): 위 표, wave3-E "다른 파일에 필요한 변경" 1·2·3·5번과 wave4-Q 3번 해결, 가끔 실패하던 시험 2개의 원인.
5. 약관(B05)·권리 확인 문구 판: `DS_RIGHTS_TERMS_VERSION` 값과 문구는 사용자·법률 검토로 확정.

## 남은 것
- 목록에 상태 거르기(`status=`)는 넣지 않음. 커서는 작업 번호(시각 순)라, 같은 시각(소수 초까지 같음)의 작업은 번호 순으로 이어짐.
- 상태 조회 힌트는 `ahead`만 보고 렌더 시간 추정(PSD 수십 초)은 하지 않음.
- 권리 확인 기록은 판마다 처음 시각 한 줄. 철회(취소) API는 없음.

## 가정
- 권리 확인은 "회원·판마다 한 번"(D20 "올릴 때"를 이렇게 해석). `DS_RIGHTS_TERMS_VERSION`이 비어 있으면 어느 판이든 한 번 확인이면 됨.
- `GET /api/config`는 비로그인에게도 공개(값이 모두 편집기 화면에 이미 보이는 한도라 비밀이 아니라고 봄).
- 시험 서버(`QServer`)는 권리 확인을 기본으로 끔(편집기 전환 전까지). 서버 자체의 기본값은 켜짐(시험 `test_server_default_requires_ack`).
- 숫자(상태 조회 120/600, 목록 30, 조회 간격 5·10·2·60, drain 8MB·1초)는 추측.

## 걱정되는 것
- 권리 확인을 켠 채로(기본) 운영에 올리면 편집기 전환(위 1번) 전에는 **회원 그림 업로드가 모두 403**. 편집기 반영 전에 배포한다면 `DS_REQUIRE_RIGHTS_ACK=0`.
- drain은 거절한 요청도 8MB까지 받음(대역폭). 속도 규칙으로 붙잡아 두기는 막지만, 큰 본문으로 반복 요청하면 그만큼 받음(이미 일반 속도 제한이 앞에 있음).
- 상태 조회를 일반 한도에서 뺐으므로 한 IP가 분당 600번까지 상태 조회 가능(로그인 회원·본인 작업만, DB 조회 1~2번).

## 확인하지 못한 것
- 실제 브라우저가 413·403을 본문 전송 중에 받는 경우(이번 수정은 http.client·원시 소켓으로만 확인). 실제 nginx 뒤에서는 nginx가 먼저 본문을 받으므로 영향이 다를 수 있음.
- 편집기가 새 API를 쓰는 화면 시험(편집기 담당 몫).
