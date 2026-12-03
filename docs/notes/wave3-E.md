# wave3-E: 편집기 A27 그림 업로드 연결, A28 발급 화면 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.
바꾼 파일: `ds-editor/app.js`, `ds-editor/index.html`, `ds-editor/style.css`, `ds-editor/config.js`, `ds-editor/README.md`,
시험 `tools/tests/test_editor_stub.py`(가짜 `/api/assets`·`/api/jobs`·`/api/notifications`, 실서버 중계에 `/d/`·`Retry-After` 추가),
새 `tools/tests/test_editor_issue.py`(8개), `tools/tests/test_editor_real.py`(실서버 시험 2개 추가). `tools/*.py`, `samples.js`는 고치지 않았습니다.

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| A27 그림 업로드 연결 | 완료 | `test_editor_issue.py::test_upload_image_slot`, `::test_free_mode_image_stays_local`, `test_editor_real.py::test_real_upload_issue_download` |
| A28 발급 화면 | 완료(내 작업함은 이 브라우저 기록 + 알림 기준, 아래 "남은 것") | `test_editor_issue.py` 나머지 6개, `test_editor_real.py::test_real_upload_issue_download`, `::test_real_issue_rejections` |

PLAN 완료 기준 대조:
- A27: 템플릿 모드 그림 → `POST /api/assets` → 캔버스 `src`는 `/api/assets/<id>/preview`, 명세·저장 문서·브라우저 사본·서버 저장 본문에 `data:` 없음(시험). 형식(JPEG/PNG 머리 바이트)·20MB·화소 수를 올리기 전에 확인(위조 확장자, HTML, 21MB, 12000×12000 머리 → 요청 0건). 서버 거부 사유(깨진 PNG → 400)를 글자 그대로 표시(HTML 해석 안 함). 150ppi 미만 경고, 발급 창에서 출력 크기를 바꾸면 다시 계산(254→1000mm에서 값이 254/1000배). 처음 올릴 때 권리 확인(취소하면 파일 고르기 없음, 이후 같은 회원·브라우저는 묻지 않음). 자유 모드 그림은 계속 브라우저 안 `data:`(업로드 0건).
- A28: 규격 목록(`sizes_mm`) + 직접 입력(세로 자동), 도련 0/1/2/3(상품 `bleed_default_mm` 선택), 재단선. 약관 체크 전 단추 꺼짐, 요청에 `terms_version`. 등급 불가면 단추 대신 안내, 남은 건수 표시(0이면 꺼짐). 대기(앞에 N건) → 만드는 중 → 완료를 조회로 갱신, 창을 닫으면 조회 멈춤, 내 작업함(다른 창 포함)에서 이어 봄. 실패·보류 사유와 다음 행동. 발급 전 미저장 변경을 먼저 저장(저장 요청 시각 < 접수 시각 시험). 약관 본문은 자리 표시 + "사용자 확정 필요".

시험: `DS_CHROMIUM=/opt/pw-browsers/chromium PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_editor_*.py` → **31개 통과**(기존 21 + 새 10), 약 190초, 2회 연속 통과.
`DS_CHROMIUM`을 틀린 경로로 주면 브라우저 시험은 "건너뜀" 사유가 출력되고, 설정값 시험 1개만 돕니다.
실서버 시험은 작업 사본 `ds_queue.py`로 돌았습니다(시작 실패 시 HEAD 판으로 도는 장치는 그대로).

## 화면 사용법

- **그림 칸**(템플릿 모드, 로그인 회원): "그림 바꾸기" → (처음이면) "이 그림을 쓸 권리가 있습니다" 체크 → 파일 고르기 → "올리는 중 N% / 서버에서 확인 중" 막대 →
  칸 채우기로 표시, "올린 그림 W×Hpx · 저장과 인쇄 명세에 들어갑니다", 아래 줄에 "유효 해상도 약 N ppi (출력 가로 Xmm 기준)", 150 미만이면 주황 경고.
  실패는 칸 아래 빨간 글(브라우저 검사: "PNG, JPG 그림만…", "20MB 이하만…", "그림이 너무 큽니다 (…px)" / 서버: "서버가 그림을 받지 않았습니다: <서버 문장> (코드)").
  "원래대로"는 원본 그림으로. 실행 취소·다시도 그림 번호를 따라감. 저장된 디자인을 다시 열면 미리보기를 다시 받고 `GET /api/assets/<id>`로 크기를 받아 해상도를 다시 계산.
- **인쇄 파일 만들기**(템플릿 모드 위 막대): 저장 → `/api/me` 다시 읽기 → 확인 창.
  - 바꾼 글자·그림 요약(낮은 해상도·넘침·올리는 중 표시), 출력 크기·도련·재단선, 남은 건수(이번 달/오늘), 중립 안내(모니터 색 차이, 자동 검사는 참고용·인쇄소 확인 필요, 대체 글꼴), 약관 자리 표시 + 동의 체크.
  - 단추가 꺼지는 경우: 동의 안 함, 넘치는 글자, 그림 올리는 중, 크기 범위 밖(원본 가로 10%~2000%, 긴 변 10,000mm, 도련·재단선 여백 포함 5,000mm), 남은 건수 0. 등급 불가(`can_issue:false`)는 단추를 숨기고 안내.
  - 응답별 화면: 201 → 진행 / 200 `duplicate` → "10분 안에 이미 요청한 작업" + 그 작업 진행 / 401 `tier_recheck` → "등급 다시 확인하기"(https 또는 같은 사이트 경로인 `recheck_url`만 링크) /
    401 그 밖 → 로그인 만료 / 403 `tier_forbidden` → 등급 안내 / 403 그 밖 → 보안 확인 실패 / 429 `month_limit`·`day_limit` → "다시 만들 수 있는 때"(Retry-After) /
    429 `active_limit` → 내 작업함 / 429 `rate_limited` → 다시 시도 / 400 `image_edits_closed` → "그림 칸을 원래대로 돌리고 다시 보기" / 404 `asset_not_found` → 다시 올리기 / 그 밖 4xx → 서버 문장 / 5xx·끊김 → 다시 시도.
  - 진행: 단계 막대(대기·만드는 중·완료) + "대기 중 (앞에 N건)", "만드는 중", "재발급 준비 중", "완료"(기한, 받은 횟수, "다운로드 화면 열기" = 서버의 `/d/…` 확인 화면을 새 탭으로; 그 화면 단추를 눌러야 횟수 차감),
    "받기 횟수를 모두 썼습니다", "받을 수 있는 기간이 지났습니다"(무료 재발급 남으면 "재발급 요청" → `POST /api/jobs/<id>/reissue`, 없으면 "새로 만들기"),
    "만들지 못했습니다"(사유, "발급 건수에 세지 않습니다", 다시 만들기, 문의), "보류되었습니다"(사유, 편집으로 돌아가기, 문의). 조회 간격 `pollMs`(5초), 완료·실패·보류·만료면 멈춤.
- **내 작업함**(로그인 시 위 막대): 이 브라우저에서 이 회원이 요청한 작업(최대 30건, `localStorage` `ds-jobs-v1`) + `GET /api/notifications`에 나온 작업 번호. 각 줄 상태를 조회, "보기"로 진행 화면.
- 설정(`config.js`): `termsVersion`(기본 `draft-0` = 자리 표시), `termsText`, `termsUrl`, `contactUrl`, `pollMs`, `uploadTimeoutMs`, `minUploadPpi`, `bleedChoices`, `bleedMaxMm`, `sizeMinPct`, `sizeMaxPct`, `sizeMaxLongMm`, `pageMaxMm`, `marksSlugMm`.
- 시험용 창 함수 추가: `window.__ds.issueSpec()`, `slotPpi(name)`, `localJobs()`.

## 다른 파일에 필요한 변경

- `tools/ds_queue.py`(대기열 담당):
  1. `GET /api/me`에 `image_edits: true|false`(= `DS_IMAGE_EDITS`)를 넣어 주세요. 편집기는 이 값이 `false`면 그림 칸에 미리 "그림 바꾼 발급은 지금 닫힘"을 표시합니다(지금은 접수 때 400을 받아야 알게 됨).
  2. **내 작업 목록 API** `GET /api/jobs`(본인 것, 최근 순, `id, issue_id, product_id, status, created`)가 있으면 다른 기기·브라우저에서도 내 작업함이 채워집니다. 지금은 브라우저 기록 + 알림 목록뿐.
  3. 권리 확인(D20) 기록: 서버에 남기려면 `POST /api/assets`에 `X-DS-Rights: 1` 같은 헤더나 별도 기록 주소를 정해 주세요. 지금 편집기는 브라우저에만 기억합니다.
  4. 약관 동의 시각은 접수 시각(`created`)과 `terms_version`으로 대신합니다(D18 "동의 시각" — 별도 열이 필요하면 추가).
  5. 발급 창의 크기 한도(10%~2000%, 긴 변 10,000mm, 페이지 5,000mm, 도련 0~3mm, 재단선 여백 5mm)를 편집기 `config.js`에 같은 값으로 적었습니다. 작업 사본 `ds_queue.py`는 접수 때 `ds_spec.validate`+`check_page_limit`을 부르도록 바뀌는 중이라 최종 판단은 서버가 합니다. 한도를 `/api/me`나 템플릿 응답으로 내려 주면 복사가 필요 없어집니다.
  6. 작업 사본의 `GET /api/templates/<id>`가 이미 `bleed_default_mm`를 줍니다 — 편집기는 이 값을 도련 기본값으로 씁니다(없으면 0).
- `tools/README.md`, `docs/TODO.md`(진행자): A27·A28 완료 표시와 위 사용법·설정.
- 약관(B05): `config.js`의 `termsVersion`, `termsText`(또는 `termsUrl`) — 사용자·법률 검토로 확정할 것. 권리 확인 문구("이 그림을 쓸 권리가 있습니다.")도 같은 때 확정.

## 남은 것

- 실서버 시험의 템플릿은 여전히 가짜(stub)입니다. 실제 `ds_queue.py`에 템플릿 API가 생겼으나(진행 중인 다른 담당 작업) 시험 자료 준비가 달라 이번에는 붙이지 않았습니다.
- 실서버에서 `tier_recheck`(401), `tier_forbidden`(403), 재발급, 실패·보류 화면은 시험하지 않았고 가짜 서버로만 시험했습니다(응답 모양은 `ds_queue.py` 코드와 wave2-C 메모 기준).
- 업로드 취소 단추 없음(시간 제한 180초). 여러 칸 동시 업로드는 칸마다 따로 가능.
- 내 작업함은 이 브라우저 기록 + 알림뿐(위 2번 API 필요).
- 발급 창에서 도련·재단선의 의미를 그림으로 보여 주는 미리보기는 없음.

## 가정

- 도련 기본값: 템플릿 JSON의 `bleed_default_mm`가 없으면 0(ds_spec 기본과 같음). 선택지는 0/1/2/3mm(`bleed_max_mm` 3 이하).
- 크기: 템플릿에 `trim_mm`가 있으면 항상 `size.w_mm`를 보냄(원본 크기여도). 없으면 크기 선택 없이 원본 크기.
- 권리 확인은 "이 브라우저 + 이 회원 번호" 기준으로 한 번(`localStorage` `ds-rights-v1:<sub>`). PLAN의 "처음 올릴 때"를 이렇게 해석.
- 해상도 경고는 서버가 돌려준 인쇄용 사본 크기(`w`,`h`)와 칸 크기·출력 가로로 계산(칸 채우기이므로 짧은 쪽 배율 기준). 막지는 않음(D20).
- 약관 판 기본값 `draft-0`은 자리 표시입니다. 이 값으로 접수된 기록은 "확정 전 약관"으로 보면 됩니다.

## 걱정되는 것

- 편집기의 크기·도련 한도는 서버 설정을 복사한 값이라, 운영자가 `ds_config.py`만 바꾸면 화면과 서버 판단이 어긋납니다(서버가 최종 판단하므로 위험은 400 문장이 뜨는 정도). `/api/me`나 템플릿 응답으로 한도를 내려 주면 해결됩니다.
- 조회 간격 5초 × 열린 창 수만큼 `/api/jobs/<id>` 요청이 생깁니다. IP당 분당 60(A15) 한도에서 한 사무실에 창이 많으면 걸릴 수 있습니다(완료·실패·창 닫힘이면 멈춤).
- 다운로드 화면은 새 탭으로 엽니다. 팝업 차단과는 무관(사용자 클릭)하지만, 모바일에서는 탭 전환이 헷갈릴 수 있습니다.

## 확인하지 못한 것

- 실제 업로드 진행률 표시는 같은 컴퓨터(127.0.0.1)라 순식간에 끝나 0%→"서버에서 확인 중"만 보였습니다. 느린 회선에서의 중간 퍼센트는 보지 못했습니다.
- 실제 글꼴(구글 글꼴이 막힌 환경)로 본 화면, 모바일 폭 화면.
- 화면 사진(`DS_SHOTS`): `up-rights`, `up-rejected`, `up-progress`, `up-low-ppi`, `iss-form`, `iss-form-custom`, `iss-ready`, `iss-jobs`, `iss-failed`, `iss-hold`, `iss-expired`, `iss-duplicate`, `iss-err-*`, `iss-tier-none`, `real-ready`, `real-download-page`, `real-image-closed`, `real-month-limit`, `real-tier-none`.
