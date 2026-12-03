# wave2-C: A15 등급·한도·속도, A16 다운로드 화면·재발급, A20 그림 업로드, A22 디자인 저장 (구현 담당 Opus)

작성 2026-12-03. 바꾼 파일: `tools/ds_queue.py`, `tools/ds_web/`(새로: `layout.html`, `download.html`, `message.html`), `docs/WIZHOME_TOKEN.md`(6절 추가),
`tools/tests/test_queue_lib.py`(도우미), `test_queue_flow.py`·`test_queue_stream.py`(다운로드를 POST로), `test_queue_auth.py`(`-B`만),
새 시험 `test_queue_limits.py`(20), `test_queue_download.py`(16), `test_queue_assets.py`(38), `test_queue_designs.py`(44).

시험: `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_queue_flow.py tools/tests/test_queue_auth.py tools/tests/test_queue_stream.py tools/tests/test_queue_limits.py tools/tests/test_queue_download.py tools/tests/test_queue_assets.py tools/tests/test_queue_designs.py -q`
→ **210개 통과**(기존 92 + 새 118), 약 39초, 2회 반복 모두 통과.

## 완료한 것

### A15 (완료)
- 등급(D17): 발급은 `premium`·`gold`만(`DS_ISSUE_TIERS`). 그 밖은 403 `tier_forbidden` "인쇄용 PDF 발급은 프리미엄·골드 회원 전용입니다". 편집·디자인·그림은 로그인 회원 전체.
- 등급 재확인(D16): `tier_exp`가 지났거나 세션의 등급 확인 시각(`tchk`, 토큰을 받은 시각)이 1시간보다 오래되면 401 `tier_recheck`(+ `recheck_url`). 시험은 서버 키로 "61분 전" 세션 쿠키를 만들어 기본값 그대로 확인.
- 한도(D23): 프리미엄 월 30·하루 10, 골드 월 100·하루 30(설정). 31건째 429 `month_limit`, 하루 넘으면 429 `day_limit`, 둘 다 `Retry-After`(다음 날·다음 달까지 초). `failed`는 세지 않음(`hold`는 셈). 재발급은 새로 세지 않음. 날·달 경계는 `DS_TZ_HOURS`(기본 9, 한국 시간).
- 중복(D23): 같은 회원·상품·명세(키 순서 무관, sha256)를 10분 안에 다시 보내면 200 `{"id","status","duplicate":true}`. `failed`·`hold`는 중복으로 보지 않음.
- 속도 제한: IP별 분당 60, 회원별 분당 60, 발급·재발급 분당 5(토큰 통 방식, 메모리). 넘으면 429 `rate_limited` + `Retry-After`. 작업기는 토큰이 맞으면 제외, 틀리면 IP 제한. 앞단 프록시 뒤에서는 `DS_TRUST_PROXY=1`로 `X-Forwarded-For` **마지막 값**을 씀(꺼져 있으면 무시 — 사칭 시험 있음).
- `GET /api/me`: `can_issue`, `tier_fresh`, `quota{month_limit,month_used,month_left,day_limit,day_used,day_left}`(발급 불가 등급은 null).
- DB 정리(Q5·D10): 정리 스레드가 ① 90일 지난 작업의 편집 내용(글자·그림 번호)을 축약본으로 바꾸고(`compacted=1`, 발급 기록은 유지) ② 실패 행은 90일 뒤 삭제 ③ 발급 기록은 5년(1826일) 뒤 삭제 ④ 속도 제한 표에서 60초 안 쓴 항목 삭제. 옛 DB는 시작 때 열 추가(시험).
- 모든 숫자는 `SETTINGS` 표(`python3 -I tools/ds_queue.py settings`로 마크다운 표 출력).

### A16 (완료)
- `GET /d/<링크>` = 확인 화면(HTML, 횟수 불변). 로그인 안 함 401(로그인 안내, `DS_LOGIN_URL` 있으면 링크), 남의 것 403, 만료 410 + 재발급 단추, 횟수 끝 429 + 재발급 단추, 준비·재발급 중 409.
- `POST /d/<링크>`(폼 `csrf` 또는 `X-CSRF-Token`)로만 파일 전송, 끝까지 보낸 경우만 +1. 6번째 429 화면. 파일 응답 `Cache-Control: no-store`, `nosniff`, 파일 이름 `발급번호(-Rn).pdf`.
- 화면: 발급번호(재발급이면 `-R1`), 남은 횟수, 기한(UTC+9 표기), 검사 경고(메타 `preflight`의 warn·fail, `warnings`, `bleed_fill:"mirror"` → 도련 자동 확장, `font_substituted:true` → 글꼴 대체). "인쇄 적합" 문구 없음, "자동 검사는 참고용이며 인쇄소의 파일 확인을 대신하지 않습니다" 표기. 스크립트 없음, CSP `default-src 'none'`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`. 모든 값 이스케이프(`<script>` 든 오류·경고 시험).
- 재발급(D09): `POST /api/jobs/<id>/reissue` 또는 화면 단추. 처음 발급 후 30일 안·무료 2회 남음 → 202 `reissue_queued`(옛 파일 삭제). 아니면 409 `new_issue`("새 발급으로 진행"). 아직 받을 수 있으면 409 `still_valid`. 작업기가 올리면 `ready`, 횟수 0·기간 새로, 차수 +1. 재발급 중 렌더 실패는 `failed`가 아니라 `expired`로 되돌림(한도 계산 불변).
- 링크 서명에 재발급 차수를 넣어(`…r1`) 재발급 뒤 옛 링크는 "지난 링크" → GET은 새 링크로 302, POST는 410. (같은 초 안에 재발급이 끝나면 링크가 같아지는 문제를 시험에서 찾아 고침)

### A20 (완료)
- `POST /api/assets`: 본문 = 파일 그대로. `Content-Length` 필수(411), 20MB 초과 413(본문을 읽기 전), 1MB 단위로 임시 파일에 흘려 받음(19MB 업로드 중 서버 메모리 최대 증가 2.8MB). 앞 8바이트가 PNG·JPEG가 아니면 바로 415.
- 검증(Pillow): `Image.open(formats=[머리 바이트로 정한 형식])` → 머리 정보의 크기로 긴 변 10,000·5천만 화소 검사(디코딩 전, 100000×100000 머리 정보·실제 7100×7100 1비트 PNG 모두 0.5MB 증가로 거부) → `verify()` → 다시 열어 끝까지 디코딩(잘린 파일 400). APNG 400, GIF·WebP·SVG·PDF·TIFF·HTML 415.
- 다시 인코딩: 보관하는 것은 서버가 만든 인쇄용 사본(PNG 또는 JPEG q95 4:4:4)과 축소본(긴 변 2000)뿐. EXIF·GPS·XMP·글 조각 제거, ICC 유지, EXIF 방향은 적용한 뒤 버림, CMYK JPEG는 CMYK 유지(축소본만 RGB).
- 보관: `data/assets/<sha256("ds-member:"+회원번호) 앞 32자>/<asset_id>.print|preview.png|jpg`. 회원 번호를 경로에 쓰지 않음(`SUB_RE`가 `..`를 허용하므로). 회원이 보낸 파일 이름은 받지도 쓰지도 않음(시험). `asset_id` = `A` + 16진 대문자 24자(`ds_spec.ASSET_ID_RE` 안에 듦, 시험).
- 회원 합계 500MB(413 `quota`), 디자인당 그림 20장(A22에서 검사), 동시에 디코딩 2개(`DS_DECODE_CONC`).
- `GET /api/assets/<id>`, `GET /api/assets/<id>/preview`(형식 고정 `Content-Type`, `nosniff`, CSP `sandbox`). 남의 것·없는 것 모두 404. 남의 `asset_id`로 발급 요청 404 `asset_not_found`.
- 작업기 `GET /api/worker/assets/<id>`: 작업기 토큰 필요, **지금 rendering인 작업이 쓰는 그림만**(그 밖은 404), `X-Content-SHA256` 헤더.
- 접수 명세에서 `images[{name, asset_id}]`를 받도록 `valid_spec`을 고침(경로 키는 계속 400, 공개 카탈로그가 있으면 `editable.images`에 있는 이름만). 단 **`DS_IMAGE_EDITS=1`일 때만 접수**하고 기본은 400 `image_edits_closed`(PLAN 6절 보안 2: A19·A21 전에는 열지 않음). 켜면 시작 문구에 경고.
- 쓰이지 않는 그림 정리(D20): 올릴 때 30일 뒤 삭제 예약 → 디자인 본문에 번호가 나오면 예약 해제 → 그 디자인을 지우면 다른 디자인이 안 쓰는 그림은 30일 뒤로 다시 예약 → 정리 스레드가 삭제. 작업이 쓰는 그림은 90일(편집 내용 보관 기간) 동안 지우지 않음.

### A22 (완료)
- `GET|POST /api/designs`, `GET|PUT|DELETE /api/designs/<id>`, `GET|POST /api/designs/<id>/versions`, `GET|DELETE …/versions/<v>`(이름 붙인 것만 삭제), `POST …/versions/<v>/restore`.
- `PUT {"rev","doc","name","force"}`: rev가 다르면 409 `{"code":"conflict","rev","updated","updated_at"}`, `force:true`면 덮어씀. 이름만 바꾸기 가능.
- 자동 저장 사본: 저장마다 남기되 10분 구간마다 마지막 1개만, 디자인당 20개. 이름 붙인 버전 10개, 11번째 400 `version_limit`.
- 한도: 본문 2MB(413, 길이만 큰 요청은 읽기 전에), 회원당 101번째 409 `design_limit`, `data:` 주소(대소문자·JSON 이스케이프·키 안 포함) 400. "metadata:"·"data: 2024" 같은 글은 통과.
- 문서 형식 `{"app":"ds-editor","version":2,"mode":"template|free","product_id","width","height","canvas","edits"}`만, 템플릿 모드는 `product_id` 필수. `canvas` 안은 해석하지 않음(문자열 검사만, 재귀 없이 200단계까지). NaN·무한대 거부. 본문은 zlib로 압축 보관.
- 남의 디자인·버전은 모든 방법(GET/PUT/DELETE/versions/restore)에서 404. 디자인 번호 `D` + 16진 대문자 24자(`ds_spec.DESIGN_ID_RE` 안에 듦).

## API 변경 (요청/응답)

| 무엇 | 전 | 후 |
|---|---|---|
| `GET /d/<링크>` | 바로 PDF | **확인 화면(HTML)**. 파일은 `POST /d/<링크>`(폼 `csrf=<ds_csrf>` 또는 `X-CSRF-Token`) |
| `HEAD /d/<링크>` | PDF 머리말 | 화면 머리말 |
| 다운로드 링크 | `작업번호.만료` 서명 | 재발급 후에는 `작업번호.만료.rN` 서명(옛 형식도 그대로 읽음) |
| `POST /api/jobs` | 로그인만 되면 | 등급 403/재확인 401, 한도 429(`month_limit`/`day_limit`/`active_limit`/`rate_limited`), 중복 200 `duplicate`, 201에 `month_left`,`day_left` 추가. 그림 편집 `images[{name,asset_id}]` 형식 허용(기본은 400 `image_edits_closed`) |
| `GET /api/jobs/<id>` | — | `issue_id`(`-Rn`), `reissue`, `reissue_pending`, `reissue_left` 추가. 상태 `reissue_queued` 추가 |
| `GET /api/me` | `sub,tier,tier_exp,csrf` | + `can_issue,tier_fresh,quota,recheck_url` |
| 새 주소 | — | `POST /api/jobs/<id>/reissue`, `POST /d/<링크>`, `POST /d/<링크>/reissue`, `/api/assets…`, `/api/designs…`, `GET /api/worker/assets/<id>` |
| `POST /api/worker/claim` | `{id,product_id,…명세}` | + `kind:"new"|"reissue"`; 재발급이면 `reissue`(차수), `sha256`(이전 파일), `issue_id`(`-Rn`) |
| `PUT /api/worker/<id>/result` | — | 재발급 작업이면 차수 +1, 횟수 0, 기간 새로. 새 해시 허용 |
| `POST /api/worker/<id>/fail` | 항상 failed/hold | 재발급 중이면 `expired`로 되돌림 |
| `POST /api/worker/<id>/meta` | 해시가 기존과 다르면 400 | rendering 중에는 새 해시 허용(재렌더 재발급) |
| JSON 본문 | NaN 허용 | NaN·Infinity 400 |
| 오류 | — | 429에 `Retry-After`. `/d/` 아래 오류는 HTML 화면 |

## 환경변수 (새로 생긴 것. 전체 표는 `python3 -I tools/ds_queue.py settings`)

| 이름 | 기본 | 설명 |
|---|---|---|
| `DS_ISSUE_TIERS` | `premium,gold` | 발급 가능 등급 |
| `DS_LIMIT_PREMIUM_MONTH/DAY`, `DS_LIMIT_GOLD_MONTH/DAY` | 30/10, 100/30 | 발급 한도(D23) |
| `DS_TIER_FRESH_SEC` | 3600 | 발급 직전 등급 정보 최대 나이 |
| `DS_DEDUP_SEC` | 600 | 중복 요청 창(0=끔) |
| `DS_RATE_IP_PER_MIN`, `DS_RATE_MEMBER_PER_MIN`, `DS_RATE_ISSUE_PER_MIN` | 60, 60, 5 | 0=끔 |
| `DS_TRUST_PROXY` | 0 | 1이면 `X-Forwarded-For` 마지막 값 |
| `DS_TZ_HOURS` | 9 | 날·달 경계, 화면 시각 |
| `DS_RECHECK_URL`, `DS_LOGIN_URL` | 없음 | https 주소만 |
| `DS_REISSUE_DAYS`, `DS_REISSUE_FREE` | 30, 2 | D09 |
| `DS_SPEC_KEEP_DAYS`, `DS_RECORD_KEEP_DAYS`, `DS_FAILED_KEEP_DAYS` | 90, 1826, 90 | D10 |
| `DS_IMAGE_MAX_SIDE`, `DS_PREVIEW_SIDE`, `DS_ASSET_QUOTA`, `DS_ASSET_GRACE_DAYS`, `DS_DECODE_CONC` | 10000, 2000, 500MB, 30, 2 | D20 |
| `DS_IMAGE_MAX_BYTES`, `DS_IMAGE_MAX_PIXELS` | 20MB, 5천만 | **`ds_config.py`의 값을 읽음**(같은 이름의 환경변수로 덮어씀) |
| `DS_IMAGE_EDITS` | 0 | 그림 바꾸기 발급 접수(A19·A21 뒤에만 1) |
| `DS_DESIGN_MAX_BYTES`, `DS_DESIGN_MAX`, `DS_DESIGN_MAX_ASSETS`, `DS_DESIGN_AUTO_KEEP`, `DS_DESIGN_AUTO_BUCKET`, `DS_DESIGN_NAMED_MAX` | 2MB, 100, 20, 20, 600초, 10 | D19 |

## 다른 파일에 필요한 변경 (다른 에이전트·진행자)

- **`tools/ds_worker.py`** (A17·A18·A21): ① claim 응답의 `kind == "reissue"`이면 로컬 `endprintfile`에서 PDF를 찾아 `meta.json`의 해시가 `sha256`과 같으면 그대로 `PUT …/result`, 없으면 저장된 명세로 다시 렌더(새 해시 OK). 결과 파일 이름·표시는 `issue_id`(`-Rn`). ② 그림 편집: `edits.images[].asset_id`마다 `GET /api/worker/assets/<id>`(Bearer)로 받아 `X-Content-SHA256` 확인 후 `<asset_dir>/<asset_id>.png|jpg`로 저장(확장자는 `Content-Type`) → `ds_spec.resolve_asset`. 작업이 rendering일 때만 받을 수 있으므로 claim 직후에 받을 것.
- **`tools/render_job.py`** (A07·A23 담당): 화면에 "도련 자동 확장"·"글꼴 대체"를 띄우려면 `meta.json`에 `bleed_fill: "mirror"|"source"`, `font_substituted: true|false`를 넣어 주세요(지금은 `warnings` 문장만 그대로 보여 줌).
- **`tools/ds_config.py`** (A03 담당): PLAN 0절대로 설정을 한곳에 모으려면 `ds_queue.SETTINGS` 표의 항목(특히 D17·D23·D19·D20 숫자)을 `DEFAULTS`로 옮기고, `ds_queue.load_config`가 `ds_config.load()`를 읽게 바꾸면 됩니다. 지금은 그림 크기 두 값(`image_max_bytes`, `image_max_pixels`)만 `ds_config`에서 읽습니다.
- **`tools/ds_spec.py`** (A12 담당): `ASSET_ID_RE`(`A[0-9A-Za-z]{8,40}`)·`DESIGN_ID_RE`는 실제 발급 형식(`A`/`D` + 16진 대문자 24자)을 받아 주므로 그대로 둬도 됩니다. 좁히려면 `^A[0-9A-F]{24}$`.
- **`ds-editor/app.js`** (A26·A27): 디자인 API 요청 모양은 위 표. 저장 실패 409면 `rev`·`updated_at`으로 선택 창. 그림은 `POST /api/assets`에 파일 바이트를 그대로(`Content-Type` 아무거나), 응답 `preview_url`을 캔버스 `src`로, 저장 JSON에는 `asset_id`만. 발급 401 `tier_recheck`면 `recheck_url`로 이동, 403 `tier_forbidden`이면 등급 안내.
- **`tools/README.md`, `docs/TODO.md`** (진행자): 위 환경변수 표, Pillow가 웹서버에도 필요해짐(그림 업로드만. 없으면 업로드가 503), `GET /d/`가 화면이 됨, `tools/ds_web/`를 서버와 함께 배포.
- **위즈홈(B01)**: `DS_RECHECK_URL`이 가리킬 "등급 다시 확인 → 새 토큰 넘기기" 주소가 필요(`docs/WIZHOME_TOKEN.md` 6절).

## 남은 것

- PLAN이 말한 파일 분리(`ds_pages.py`, `ds_assets.py`, `ds_designs.py`, `test_limits.py`·`test_download.py`·`test_assets.py`·`test_designs.py`)는 소유 규칙상 못 하고 `ds_queue.py` 안 구획(등급·한도·속도 / 회원 그림 / 디자인 / 화면)과 `test_queue_*` 이름으로 둠. 옮기는 일은 기계적.
- D19의 "마지막 수정 후 1년 지나면 삭제 예고 메일 뒤 삭제", "등급 끝난 회원 디자인 90일 유지"는 안 함(메일 수단 없음, D21).
- 그림 직접 삭제 API(`DELETE /api/assets/<id>`)·내 그림 목록은 PLAN에 없어 안 만듦.
- 속도 제한 표는 프로세스 메모리라 서버를 다시 시작하면 초기화되고, 서버를 여러 개 띄우면 각자 셈(지금은 1개 전제).
- 재발급 화면에서 "준비되면 알림"은 없음(작업 상태 화면을 다시 봐야 함). 알림은 D21.
- 기존 `ds_queue.valid_spec`과 `ds_spec.validate`의 이중 구현은 여전함(A12에서 교체 예정).

## 가정 (잠정, 확인 필요)

- `none` 등급 = 로그인은 되는 일반(포인트) 회원으로 보고 편집·저장·그림 업로드를 허용(D17 "로그인 회원 전체").
- 재발급은 등급·1시간 재확인을 요구하지 않음(이미 발급한 파일의 재전송이므로). 등급이 끝난 회원도 30일·2회 안에서는 재발급 가능.
- `tier_exp`가 없는(`null`) 토큰은 등급 만료 없음으로 봄.
- 한 달·하루 = 한국 시간 달력 기준, 접수 시각(`created`)으로 셈. `hold`(검사 보류)는 한도에 셈.
- 아직 받을 수 있는 링크가 있으면 재발급을 거절(409 `still_valid`). 재발급을 요청하면 그 순간 기존 파일·링크는 무효.
- 디자인의 그림 참조는 본문에서 `A`+24자 모양 문자열을 찾아 본인 것만 셈(`canvas`를 해석하지 않는다는 원칙과 맞춤). 한 번 참조된 그림은 디자인을 지울 때까지 참조로 남음(버전 복원 대비, 조금 더 오래 보관).
- 101번째 디자인은 409, 이름 붙인 버전 11번째는 PLAN대로 400.

## 걱정되는 것

- **5천만 화소 그림 디코딩은 웹서버 메모리를 많이 씀**(RGBA면 약 200MB, 변환 사본 포함 최대 2~3배). `DS_DECODE_CONC=2`로 동시 개수만 막음. 웹서버 메모리가 작으면 1로 낮추거나 화소 한도를 줄일 것.
- IP당 분당 60회는 편집기가 미리보기 그림·자동 저장을 많이 부르거나 사무실처럼 여러 회원이 한 IP를 쓰면 금방 찰 수 있음. 실제 편집기(A26·A27)를 붙인 뒤 숫자를 봐야 함.
- 앞단 프록시가 `X-Forwarded-For`를 덮어쓰지 않고 덧붙이는 구성이어야 `DS_TRUST_PROXY=1`이 안전함(마지막 값 = 프록시가 본 주소). 프록시 설정(B06)에서 확인.
- 그림 업로드에 Pillow의 PNG·JPEG 해석기가 그대로 노출됨(Pillow 취약점이 곧 웹서버 취약점). Pillow 갱신을 운영 절차에 넣어야 함.

- 전체 묶음을 5번 돌린 중 1번, 기존 A13 시험 `test_queue_stream.py::test_interrupted_upload_cleans_temp`가 "끊긴 업로드의 임시 파일이 5초 안에 지워짐" 단언(188줄)에서 실패함. 그 파일만 3번·전체 4번은 통과. 이번에 고치지 않은 경로(결과 PDF 업로드)라 원인은 확인하지 못함 — 바로 앞 300MB 시험 뒤 디스크가 바쁠 때 늦어지는 것으로 추측.

## 확인하지 못한 것

- 실제 `ds_worker.py`로 재발급·그림 받기를 끝까지 돌린 시험(작업기 쪽 코드가 아직 없음). 서버 쪽 요청·응답 모양만 시험함.
- 실제 브라우저(쿠키 `Secure` 등)로 확인 화면을 누른 시험. http.client로 같은 요청 모양만 시험함.
- MPO(여러 장 JPEG, 일부 휴대폰 사진) 업로드는 코드로는 첫 장만 쓰게 했으나 시험 파일을 만들지 못해 확인 못 함.
