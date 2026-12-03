# wave6-E: A40 인쇄 결과 미리보기(편집기 쪽), D31 편집 칸 제한 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

바꾼 파일: `ds-editor/app.js`, `ds-editor/index.html`, `ds-editor/style.css`, `ds-editor/config.js`,
시험 `tools/tests/test_editor_stub.py`(가짜 서버에 미리보기 API, 도우미 `preview_ready`), `test_editor_issue.py`, `test_editor_wave5.py`,
`test_editor_real.py`(실서버 미리보기 시험 1개 추가, 작업기 대신 처리하는 `fulfill_preview`), 새 `tools/tests/test_editor_wave6.py`(10개).
`tools/*.py`, `samples.js`, `ds-editor/README.md`는 고치지 않았습니다.

## 완료한 것

### 1. A40 인쇄 결과 미리보기 — 편집기 쪽 완료
- 발급 창(`#dlg-issue`)의 "출력 크기" 아래에 **인쇄 결과 미리보기** 칸(`#iss-pv`). 위 도구줄에도 "인쇄 결과 미리보기" 단추(`#preview-print`):
  발급 창을 열고, 지금 내용과 같은 미리보기가 없으면 바로 요청.
- 흐름: `POST /api/previews`(발급과 같은 명세 v1: 크기·도련·재단선·약관 판 포함) → `{id,status}` → `GET /api/previews/<id>`를
  `poll_after_sec`(없으면 `Retry-After`, 없으면 `previewPollMs` 1초) 간격으로 조회 → `ready`면 `png_url`(형식 검사, 아니면
  `/api/previews/<id>/png`) 그림을 받아 보임. 서버가 같은 명세의 준비된 미리보기를 다시 쓰면(200 `reused`, status ready) 정보만 한 번 읽음.
- 그림 위에 `overlaps[].box_px`를 PNG 화소 기준 % 위치로 그림(번호 = 아래 목록 번호, 상대 칸 `other_box_px`는 점선).
  목록: `"칸 이름": 사유 (상대: "…") — detail`. 칸 이름·사유·detail·warnings·서버 오류 문구는 모두 `textContent`.
  사유 문구: overflow 넘칠 수 있음 / overlap 다른 글자와 겹칠 수 있음 / safe_margin 안전 여백 밖 / missing_glyph 글꼴에 없는 글자 / unsupported / 그 밖 "확인이 필요함".
  `blocking`(참 또는 비지 않은 목록)이면 "보류될 수 있습니다" 빨간 줄.
- 확인란 ① "표시된 곳의 글자가 겹치거나 넘친 채로 인쇄될 수 있음을 확인" — 겹침 목록이 있거나 blocking이거나 `needs_ack_overlaps`일 때만 보임.
  ② "화면과 미리보기의 색·모양은 실제 인쇄 결과와 다를 수 있음을 확인" — 항상. 두 문구 모두 "사용자 확정 필요" 표시, `config.js`
  `ackOverlapText`/`ackColorText`로 바꿈. 창을 열 때마다 다시 체크해야 함.
- **만들기 단추 조건 추가**: 지금 내용과 같은 미리보기(ready) + ② + (필요하면) ①. 발급 본문에 `preview_id`, `ack_preview: true`, (①이면) `ack_overlaps: true`.
  ※ 받은 계약에는 `ack_preview`가 없었으나 실제 `ds_queue.py`(작업 중 판)가 `DS_PREVIEW_REQUIRED=1`일 때 요구하므로 넣었습니다. 미리보기 번호를 보낼 때만 같이 보냄.
- **무효 표시**: 미리보기 요청 때의 (상품·크기·편집·인쇄 옵션) 열쇠와 지금 열쇠가 다르면(창 밖 편집, 크기·도련·재단선 변경, `expires` 지남)
  그림을 흐리게 + "지금 내용과 다른 미리보기", 확인란 풀고 끔, 만들기 꺼짐, 단추는 "미리보기 다시 만들기". 되돌려 같아지면 다시 유효(확인은 다시).
  만드는 중에 내용이 바뀌면 "요청한 뒤 내용이 바뀌었습니다" + 새로 요청 가능.
- 상태 화면: 요청 중 / 차례 기다림·만드는 중(N초 지남, 진행 막대) / `previewSlowSec`(20초) 넘으면 "평소보다 오래" + "새로 요청하기" /
  `previewTimeoutSec`(180초) 넘으면 멈춤 + "다시 시도" / 실패(서버 사유) / 그림 못 받음 / 429(`preview_day_limit` 문구 + Retry-After 시각) /
  404·405·501·503 `preview_unavailable` = "이 서버는 미리보기를 지원하지 않음"(②만 확인하고 예전처럼 만듦 — 그때는 서버 자동 검사가 겹침을 보류).
  `me.preview.enabled === false`면 요청 없이 지원 안 함, `allowed === false`면 "회원 등급으로는 미리보기를 쓸 수 없음"(②만). `day_left`가 있으면 "오늘 남은 미리보기 N회".
  넘치는 글자·올리는 중인 그림·틀린 크기면 미리보기 단추를 끄고 이유 표시. 창을 닫으면 조회를 멈추고 다시 열면 이어서.
- 발급 접수 거절: 400 `overlap_unconfirmed` → "표시된 곳을 확인해야 만들 수 있습니다" + "미리보기로 돌아가기"(옵션 유지).
  4xx 중 `preview…` 코드(`preview_mismatch`·`preview_not_found`·`preview_not_ready`·`preview_required`…) → 미리보기 초기화 + "미리보기를 다시 만들어 주세요" + 돌아가면 바로 새 요청.

### 2. D31 편집 칸 제한 — 완료
- 템플릿 응답의 `template`("approved"|"pending")과 `text_fields`(`{칸: {align, max_chars}}`, 목록 `[{name,…}]`도 받음)를 읽음. 틀린 값은 무시.
- `template === "pending"`이거나 편집 칸이 하나도 없으면 **준비 중**: 칸 목록 자리와 화면 위 알림에 "이 상품은 편집 칸을 준비 중입니다…",
  "편집 명세"·"인쇄 결과 미리보기"·"인쇄 파일 만들기" 단추 꺼짐(억지로 눌러도 안내 화면). pending이면 서버가 칸 목록을 보내도 열지 않음.
- `max_chars`: 칸 한도 = min(전체 `textMaxLen`, max_chars), `ds_spec.validate`처럼 **줄바꿈 제외** 글자 수. 넘는 글자는 잘리고 "N자까지만 입력할 수 있습니다(이 칸의 글자 수 한도, 줄바꿈 제외)". 셈 표시 `n/한도`.
- `align`: 칸 머리에 "왼쪽/가운데/오른쪽" 표시. 편집기 배치를 렌더(`render_job.py`의 고정점: 원래 글자 상자의 왼쪽 끝/가운데/오른쪽 끝)와 같게
  — AI는 `left`를 고정점에 맞춰 옮기고, PSD(중심 원점)는 회전 방향으로 반만큼 옮김, 여러 줄은 `textAlign`도 같은 값. 지정이 없으면 예전대로(AI 왼쪽, PSD 가운데).
- 넘침 판정: 렌더가 정렬과 무관하게 (가장 긴 줄 폭 / 원래 폭)으로 넘침을 보므로 편집기도 같게 둠. 정렬은 **놓는 자리**에 반영되어
  겹침 위치가 서버 미리보기와 같아짐. (처음엔 "정렬 때문에 판 밖으로 나감" 경고를 넣었으나, 60% 축소 규칙 때문에 넘침 없이 원래 폭을 넘을 수 없어
  사실상 뜨지 않으므로 뺐습니다.)

### 3. 문구
- "인쇄 적합"·"보증" 같은 표현 없음(시험으로 확인). 겹침이 없을 때도 "자동 검사에서 표시할 겹침·넘침은 찾지 못했습니다. 자동 검사는 모든 문제를 찾지 못하므로 그림을 직접 보고 확인해 주세요."
- 확인 문구 ①②는 자리 표시(사용자 확정 필요 표시). 약관 본문은 예전처럼 자리 표시.

## 화면 변경
- 도구줄: "인쇄 결과 미리보기" 단추(템플릿 모드만, 준비 중이면 꺼짐). 꺼진 도구줄 단추는 흐리게.
- 발급 창: "인쇄 결과 미리보기" 칸(설명, 단추, 진행 막대, 상태 줄, 다시 시도 단추, 그림 + 빨간/주황 상자 + 번호, 목록, 경고, 확인란 ①②, "확인 문구 사용자 확정 필요").
  창 맨 위 안내 "미리보기를 확인하고 만들기를 누르세요".
- 칸 목록: 정렬 꼬리표, `n/칸 한도`, 준비 중 안내 상자.
- 화면 사진(`DS_SHOTS`): `w6-preview-overlaps`, `w6-preview-clean`, `w6-preview-stale`, `w6-preview-mismatch`, `w6-preview-429`, `w6-preview-failed`,
  `w6-preview-slow`, `w6-preview-unsupported`, `w6-fields-limits`, `w6-pending`, `real-preview-overlaps`.

## 시험
`DS_CHROMIUM=/opt/pw-browsers/chromium PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_editor_*.py` — → **59 passed, 건너뜀 0**(기존 48 + 새 wave6 10 + 실서버 미리보기 1, 5분 36초).
- 기존 시험의 발급 단계는 `preview_ready(pg)`(미리보기 → 확인란)를 거치게 바꿨고(단언은 유지), `test_issue_flow`는 크기 변경 → 무효 → 다시 미리보기를 확인하도록 늘림.
- 실서버(`test_editor_real.py`): 작업 중인 `ds_queue.py`의 실제 미리보기 API에 붙고, 작업기 대신 `fulfill_preview`가 claim(features preview) → `preview_meta` → PUT PNG.
  새 `test_real_preview_overlaps_ack`: `DS_PREVIEW_REQUIRED=1`, 겹침·보류 사유가 있는 미리보기 → 실제 PNG·상자 표시 → ① 없이 직접 보낸 요청은 실제 400 `overlap_unconfirmed`,
  미리보기 없는 요청은 400 `preview_required` → ①② 뒤 화면에서 접수 201 → 편집을 바꾸면 화면 "다름" + 실제 409 `preview_mismatch`.
  `me.preview.enabled`가 거짓이면(렌더 설정 없는 서버) 건너뜀.

## 남은 것
- 미리보기 칸(`fields`, `trim_px`)으로 재단선 위치를 그림에 긋는 것은 하지 않았습니다(겹침 상자만).
- 편집기 칸 목록 쪽에 "서버 미리보기에서 문제된 칸" 표시는 없습니다(그림 위 번호·목록만).
- `ds-editor/README.md`에 미리보기 설명을 더하지 않았습니다(소유 파일이지만 진행자 문서 정리와 겹칠까 봐). 필요하면 이 노트의 1번을 옮기면 됩니다.

## 가정
- 미리보기와 발급의 "같은 내용"을 편집기는 (상품, size, edits, print)로 비교합니다(서버 `spec_hash`와 같은 항목, 디자인 번호·약관 판 제외).
- `expires`는 초(epoch) 숫자 또는 날짜 문자열 둘 다 받음. 지나면 "기간이 지났습니다".
- 지연 20초·멈춤 180초·조회 1초는 추측(설정). 작업기 미리보기 제한 120초 + 대기 여유.
- 미리보기를 지원하지 않는 서버(404 등)에서는 미리보기 없이 발급을 허용합니다(D30: 그때 서버는 겹침을 hold). 서버가 `DS_PREVIEW_REQUIRED=1`이면 서버가 막습니다.
- 정렬 꼬리표·준비 중 문구는 제가 정한 문구입니다.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `tools/ds_queue.py` `template_routes`: 템플릿 응답(`out`)에 카탈로그 항목의 `template`과 `text_fields`를 넣어야 편집기의 준비 중·칸 한도·정렬이 실서버에서 작동합니다
   (지금 판은 `editable`만 보냄 — 승인 전 상품은 칸이 비어 "준비 중"으로는 보이지만 정렬·한도는 전달 안 됨).
2. `tools/ds_queue.py`: 작업 지시 계약과 실제 구현의 차이 — `ack_preview`(②) 필드, `preview_mismatch`가 409(계약 문서엔 코드 미정). 편집기는 둘 다 처리합니다. 계약 문서에 적어 주세요.
3. `docs/TODO.md`·`tools/README.md`(진행자): 위 1·2절, `config.js`의 `previewPollMs`·`previewSlowSec`·`previewTimeoutSec`·`ackOverlapText`·`ackColorText`.
4. 편집기 반영 뒤 서버 `DS_PREVIEW_REQUIRED=1`, 작업기 `DS_OVERLAP_ACTION=warn` 전환은 진행자 판단(D30).

## 걱정되는 것
- 실서버는 미리보기 열쇠에 `design_id`를 빼지만 발급 dedup 해시에는 넣습니다 — 편집기 문제는 아니나 같은 내용 판단이 두 곳에서 다릅니다.
- 그림 `crossOrigin`: 다른 주소(apiBase 다른 출처)에서 PNG를 받으려면 서버 CORS(자격 증명)가 필요합니다. 같은 주소에서만 시험했습니다.
- 미리보기 그림은 `max-height:46vh`로 줄여 보이므로 긴 현수막은 상자가 작게 보입니다(확대 기능 없음).

## 확인하지 못한 것
- 실제 작업기(`ds_worker.py`) + 실제 `render_job --preview`가 만든 PNG로 끝까지(시험은 작업기 대신 가짜 PNG를 올림).
- 휴대폰 폭에서의 미리보기 칸 배치.
