# wave3-Q: 작업기 요청 서버 변경, A29 알림 틀, A30 관리자 화면, A24 템플릿 API(서버 쪽) (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.
바꾼 파일: `tools/ds_queue.py`, `tools/ds_notify.py`(새), `tools/ds_web/admin.html`·`mail_*.txt` 9개(새), `docs/WIZHOME_TOKEN.md`(7절 추가),
`tools/tests/test_queue_stream.py`(가끔 실패하던 시험 고침), 새 시험 `test_queue_worker_api.py`(18), `test_queue_notify.py`(16), `test_queue_admin.py`(11), `test_queue_templates.py`(37).

## 시험

- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_queue_*.py` → **292 통과**(기존 210 + 새 82), 약 80초, 2회 연속 통과.
- 전체 `tools/tests` → 551 통과, 40 건너뜀(이 환경에 Chromium headless shell이 없어 PSD 렌더·편집기 브라우저 시험이 건너뜀).
  `DS_CHROMIUM=/opt/pw-browsers/chromium`으로 `test_editor_real.py`(실제 ds_queue와 편집기)·`test_worker_queue.py` → 5 통과.

## 완료한 것

### 1. 작업기가 요구한 변경 (wave2-W "다른 파일에 필요한 변경" 1·2번) — 완료
- `POST /api/worker/heartbeat` `{"worker","jobs"}` → `200 {"ok":true,"lost":[…],"lease":초}`. 작업기별 마지막 응답 시각(`workers` 표), 처리 중이고 다른 작업기가 쥐지 않은 작업만 `claimed=now`로 연장. 아니면(대기열로 되돌아감, 끝남, 형식 오류, 다른 작업기) `lost`. 이름은 출력 가능한 ASCII 64자(아니면 400).
- claim 본문(선택) `{"worker","features":["reissue_req"]}`: `reissue_req`를 요청한 작업기에만 재발급 claim에 `reissue_req`(회원의 재발급 요청마다 +1)를 넣음. 빈 본문(옛 작업기)이면 응답 모양 그대로 — 작업기의 "명세 밖 항목 거부"와 호환. 지금 `ds_worker.py`는 이미 이 본문을 보냄.
- 추가(wave2-W 제안): 한 작업의 점유 횟수(`claims`)가 `DS_MAX_CLAIMS`(10)에 닿으면 다음 claim 때 내주지 않고 `failed`(재발급 중이면 `expired`). 재발급 요청·관리자 재처리 때 0으로.
- **가끔 실패하던 `test_interrupted_upload_cleans_temp`**: 서버 결함이 아니라 시험의 시간 가정이 원인. 시험이 ".part가 없으면 끝"으로 보고 5초만 기다렸는데 ① 서버가 .part를 만들기 전에 확인하면 바로 통과해 버리고(이때는 결함도 못 잡음) ② 디스크가 바쁠 때 서버 쓰기가 5초보다 늦으면 실패. 고침: 서버가 끊긴 요청의 정리를 마친 뒤 `"PUT /api/worker/<id>/result" 끊김` 한 줄을 로그에 남기고(운영에도 유용), 시험은 그 줄을 최대 60초 기다린 뒤 .part가 없는지 단언. 확인: 서버 쓰기에 MB당 2초 지연을 넣은 사본에서 옛 시험은 실패·새 시험은 통과, 정리 코드를 일부러 뺀 사본에서는 새 시험이 실패. 직전 300MB 시험의 쓰기 지연이 실제 원인이라는 것은 **추정**(재현은 인위적 지연으로만).

### 2. A29 알림 발송 틀 — 완료
- 사건 → `outbox` 표(`event_key` UNIQUE로 정확히 한 번): 회원 `ready`(재발급 차수별), `failed`·`hold`(관리자 재처리 회차별), `reissue_failed`(재발급 요청별), `expiring`(만료 `DS_EXPIRY_NOTICE_SEC`=24시간 전, 한 번도 받지 않은 것만, 기간이 그보다 긴 경우만), 운영자 `ops_failed`, `ops_worker_down`(5분), `ops_backlog`(20건 초과, 절반 이하로 줄면 해제), `ops_disk_low`(여유 10% 미만, +2%p 회복 시 해제). 운영 경보는 `ops_state`로 "켜질 때 한 번".
- 편지함에는 `sub`·작업번호·서버가 만든 값(발급번호, 상품 번호, 만료 시각, 확인 화면 경로 `/d/…`)만. 이메일·편집 글자·실패 사유 문장 없음(시험).
- `tools/ds_notify.py`(별도 프로세스): 어댑터 `log`(기본, 드라이런 — 파일에 JSON 한 줄, 링크 가림, 권한 600), `smtp`(회원 주소는 보낼 때 `DS_MEMBER_LOOKUP_URL`로만 조회, 저장 안 함, 암호화 없는 연결은 127.0.0.1만), `webhook`(위즈홈이 대신 보냄, HMAC 서명). 실패: 일시 오류는 1·5·15분 뒤 재시도, 4번째 실패에 `dead`; 주소 없음·수신 거부는 바로 `dead`. 오류 기록은 예외 종류+응답 번호만. 발송기 둘이 동시에 돌아도 같은 줄을 두 번 보내지 않음(시험).
- 메일 틀 `tools/ds_web/mail_<종류>.txt`(PLAN의 `tools/templates/`는 소유 밖이라 여기에). 광고 문구 없음, "자동 발송 안내" 명시, `Auto-Submitted: auto-generated`.
- 사이트 안 알림: `GET /api/notifications`(본인 회원 알림 50건, 운영 알림 제외), `POST /api/notifications/seen {"upto"}`.
- 시험: 가짜 SMTP 서버(이 파일 안, 127.0.0.1)·가짜 주소 조회·가짜 웹훅. **실제 외부 전송은 하지 않음.**

### 3. A30 관리자 화면 — 완료 (`ds_admin.py`·`ds_pages.py` 분리는 소유 밖이라 `ds_queue.py` 안 구획)
- 기본 꺼짐: `DS_ADMIN_KEY`(32자 이상, 다른 비밀값과 달라야 시작) 없으면 `/admin` 전체가 없는 주소와 같은 404. 켜져도 관리자 쿠키가 없으면 같은 404(로그인 화면만 보임). 선택 `DS_ADMIN_SUBS`: 관리자 키 + 그 회원 번호로 로그인한 회원 세션 둘 다 필요(그때는 로그인 화면도 404).
- 로그인 `POST /admin/login`(키) → `ds_admin` 쿠키(HttpOnly, Secure, SameSite=Strict, Path=/admin, 2시간), IP별 분당 5회.
- `/admin`: 상태별 건수, 켜진 운영 경보, 작업기 마지막 응답 시각(5분 넘으면 강조), 디스크 전체·여유·결과 PDF 용량, 편지함 상태별 건수와 dead 목록(다시 보내기), 최근 100건(발급번호, 상품, 상태, 걸린 시간, 경고 수, 점유 횟수, failed·hold에 "다시 대기열에 넣기"). 회원 번호는 목록에 내지 않음.
- `/admin/jobs/<id>`: 상세·검사 결과(보류 사유 포함). 회원 번호·편집 글자는 가려 두고 "보기"(POST+CSRF)를 눌러야 보이며 `reveal_edits`로 기록. 90일 축약된 작업은 "지웠습니다".
- 감사 기록 `admin_audit`(login, login_fail, view_job, reveal_edits, requeue, requeue_refused, outbox_retry, logout) + `/admin/audit` 화면. 5년(`DS_RECORD_KEEP_DAYS`) 뒤 삭제.
- 모든 값 `html.escape`, 스크립트 없음, CSP `default-src 'none'`, `X-Frame-Options: DENY`, 상태 변경은 모두 POST + 관리자 CSRF(시험: `<script>`를 작업기 이름·실패 사유·편지함 오류·편집 글자에 넣어 확인).

### 4. A24 템플릿 API (wave2-E 계약) — 완료(서버 쪽)
- `GET /api/templates/<상품>`(회원), `…/assets/<파일>`(회원, 그날·전날 그 템플릿을 연 회원만), `…/preview`(공개). 켜는 조건: `DS_TEMPLATE_DIR`(ds_batch 출력 폴더) + `DS_CATALOG_PUBLIC`.
- 경로: 상품 번호 → 카탈로그 `layers_id`(형식 검사) → `layers/<id>.json`, `assets/<id>/<파일>`, `preview/<id>.png`. 파일 이름은 `[A-Za-z0-9_-]{1,64}.png|jpg|jpeg`만, 템플릿 폴더 아래 심볼릭 링크를 거치면 404. 레이어의 `src`는 `assets/<파일>`로 줄이고 그 밖(data:, 외부, 다른 폴더)은 지움. 응답에 카탈로그의 `sources` 등 다른 키는 넣지 않음.
- 속도: 회원별 분당 20(JSON), 하루 서로 다른 템플릿 300개(`template_views` 표), 그림은 일반 요청 수와 따로 분당 600.
- 시험: 경로 조작 24종(`..`, `%2e`, `%2f`, `%5c`, `%00`, 절대 경로, 다른 상품 폴더, 링크) 404, 비로그인 401·미리보기 200, 한도·속도, 꺼짐.
- 접수 명세의 상품 번호 규칙을 `ds_spec.PRODUCT_ID_RE`와 같게 바꿈(점 허용, 첫 글자 영숫자, `..` 거부). 모듈 정규식의 끝 `$`를 `\Z`로(끝 줄바꿈 허용 방지).

## API·환경변수 변경

| 무엇 | 전 | 후 |
|---|---|---|
| `POST /api/worker/heartbeat` | 없음(404) | 위 1번 |
| `POST /api/worker/claim` | 빈 본문 | 선택 본문 `{"worker","features"}`, 재발급 `reissue_req`(요청 시). 점유 상한 넘으면 실패 처리 |
| 새 주소 | — | `/api/notifications`, `/api/notifications/seen`, `/api/templates/…`, `/admin…` |
| 접수 `product_id` | `[A-Za-z0-9_-]{1,40}` | `ds_spec`과 같음(점 허용, `_`·`-`로 시작 불가) |
| 서버 로그 | 끊긴 요청은 기록 없음 | `"메서드 경로" 끊김` 한 줄(경로만, `/d/…` 가림) |

새 환경변수(대기열, `python3 -I tools/ds_queue.py settings`에 표): `DS_MAX_CLAIMS`(10), `DS_NOTIFY`(1), `DS_EXPIRY_NOTICE_SEC`(86400), `DS_WORKER_DOWN_SEC`(300), `DS_BACKLOG_ALERT`(20), `DS_DISK_FREE_ALERT`(0.10), `DS_OUTBOX_KEEP_DAYS`(90), `DS_ADMIN_KEY`(비밀값, 선택), `DS_ADMIN_SUBS`, `DS_ADMIN_TTL`(7200), `DS_ADMIN_LOGIN_PER_MIN`(5), `DS_TEMPLATE_DIR`, `DS_RATE_TEMPLATE_PER_MIN`(20), `DS_RATE_TEMPLATE_ASSET_PER_MIN`(600), `DS_TEMPLATE_DAY_MAX`(300), `DS_TEMPLATE_MAX_BYTES`(30MB).
발송기(`ds_notify.py`): `DS_NOTIFY_ADAPTER`(log|smtp|webhook, 기본 log), `DS_NOTIFY_LOG`, `DS_NOTIFY_INTERVAL`(30), `DS_NOTIFY_RETRY_DELAYS`(60,300,900), `DS_PUBLIC_URL`(https, 메일 링크 앞부분), `DS_TZ_HOURS`, `DS_SMTP_HOST/PORT/TLS/USER/PASSWORD/FROM`, `DS_OPS_EMAIL`, `DS_MEMBER_LOOKUP_URL/KEY`, `DS_NOTIFY_WEBHOOK_URL/KEY`.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
- `tools/README.md`, `docs/TODO.md`(진행자): 위 표, 발송기를 별도 프로세스로 실행(`python3 -I tools/ds_notify.py --data <대기열 data>`), 관리자 화면 켜는 법, 템플릿 폴더 배포.
- `tools/deploy/`(새, 담당 미정): `ds-notify.service`(대기열과 같은 계정, 같은 data 폴더 읽기·쓰기). 앞단 프록시에서 `/admin`은 사내 IP만 허용 권장.
- `tools/ds_config.py`(A03 담당): 위 숫자들을 기본값 표로 옮길 것(지금은 `ds_queue.SETTINGS`).
- 파일 분리(PLAN의 `ds_admin.py`, `ds_pages.py`, `test_notify.py`, `test_admin.py`, `test_templates.py`, `tools/templates/`)는 소유 밖이라 `ds_queue.py` 구획과 `test_queue_*` 이름, `ds_web/mail_*.txt`로 둠.
- 위즈홈(B01·B04): `docs/WIZHOME_TOKEN.md` 7절의 웹훅 또는 주소 조회 중 하나.

## 남은 것
- 실제 메일 발송(계정 B04), 위즈홈 연동 방식 결정(D21 질문). 지금은 log 어댑터만 실사용 가능.
- 관리자 화면: 검색·쪽 넘기기 없음(최근 100건만), 작업기 기록 삭제 없음(은퇴한 작업기는 경보 1번 뒤 목록에 남음), 관리자 키 `_OLD` 교체 없음(바꾸면 관리자 재로그인만 필요).
- D19의 "1년 지난 디자인 삭제 예고 메일"은 아직 사건으로 넣지 않음.
- 편집기 `thumb_url` 업로드 주소는 계약에 "선택"이라 만들지 않음.

## 가정
- "3회 재시도 뒤 dead" = 첫 시도 + 재시도 3회(작업기와 같은 해석). 주소 없음·수신 거부(5xx)는 재시도 없이 dead.
- 재발급 실패는 회원에게 `reissue_failed`만(운영 경보 없음). 실패·보류는 회원과 운영자 둘 다.
- 회원 알림 메일 본문에 실패 사유 문장을 넣지 않음(작업기 사유에 회원 입력이 섞일 수 있어서). 사유는 작업 상태 화면에서.
- 관리자 화면에서 회원 번호도 "보기" 전에는 가림(해시 10자만). 관리자 감사 기록에는 관리자 IP를 남김.
- 템플릿 그림은 "그날·전날 그 템플릿 JSON을 연 회원"에게만 줌(그림만 긁어 가는 것 방지).

## 걱정되는 것
- 편지함(DB)에 확인 화면 링크(서명값)가 들어 있음. 링크만으로는 받을 수 없고(본인 로그인 필요) log 어댑터는 가리지만, DB 백업도 비밀로 다뤄야 함.
- 발송기를 돌리지 않으면 `pending`이 계속 쌓임(보낸 것만 90일 뒤 지움). 사이트 안 알림은 발송기와 상관없이 보임.
- 디스크 여유 경보는 대기열 `data` 폴더가 있는 디스크만 봄(작업기 장비의 `endprintfile` 디스크는 보지 않음 — 작업기 쪽 경보 필요).
- 템플릿 하루 300개·그림 분당 600은 추측. 대량 수집을 완전히 막지는 못함(PLAN 6절 보안 4). 사업 판단 필요.

## 확인하지 못한 것
- 실제 SMTP 서버·STARTTLS·실제 위즈홈 웹훅. 가짜 서버(암호화 없음, 127.0.0.1)로만.
- 실제 브라우저로 관리자 화면을 누른 시험(http.client로 같은 요청만). 화면 모양은 보지 않음.
- 편집기가 실제 `/api/templates`에 붙은 브라우저 시험(편집기 시험은 아직 가짜 템플릿 서버를 씀).
