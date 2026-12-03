# wave9-E: 편집기 약관 연동(D40), 미리보기 남은 수(D32), 미리보기 429 재시도 화면(D43) (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. 약관 문구는 지금처럼 자리 표시로 두었고 새로 짓지 않았습니다.

바꾼 파일: `ds-editor/app.js`, `ds-editor/index.html`, `ds-editor/style.css`, `ds-editor/config.js`(설명만), `ds-editor/README.md`(한 줄),
`tools/tests/test_editor_stub.py`(약관 흉내), `tools/tests/test_editor_real.py`(시험 서버에 약관 판 + 새 시험 1), **새** `tools/tests/test_editor_wave9.py`(11).

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| ① `terms.ready === false`면 툴바의 "인쇄 파일 만들기" 대신 "약관 준비 중"(누르면 창이 열려 미리보기는 볼 수 있음). 창에서는 만들기 단추를 숨기고 "약관 준비 중" 안내, 동의란 끔. 편집·저장·미리보기는 그대로. 창을 열 때 `/api/me`를 다시 받아 확정판이 되면 단추가 돌아옴 | 완료 | `test_terms_not_ready_shows_wait_but_edit_and_preview_work`, 실서버 `test_real_terms_not_ready_preview_left_and_429` |
| ② 발급 본문 `terms_version` = 서버 `terms.version`, 권리 확인 판 = `me.rights.terms_version` → `terms.rights_version` → config.js 순. `terms`가 없는 옛 서버는 config.js(`draft-0`) 그대로 | 완료 | `test_terms_and_rights_version_from_server`, `test_old_server_keeps_config_terms`, 실서버 `test_real_upload_issue_download`(판 단언을 서버 값으로) |
| ③ 409 `terms_changed`: 응답의 `terms_version`으로 판을 바꾸고 `/api/me`를 다시 받아 창을 다시 그림. 약관 칸에 "약관이 바뀌었습니다(지금 판 …)" + 테두리, 동의·② 확인 다시 받음. **자동으로 다시 보내지 않음**(회원이 다시 누름). 같은 내용의 미리보기는 그대로 씀. `terms`를 주지 않는 서버에서도 409의 판으로 다시 보냄 | 완료 | `test_terms_changed_409_reasks_then_resubmits`, `test_terms_changed_409_on_old_server_uses_new_version` |
| 미리보기 남은 수: "오늘 남은 미리보기 N회 / 하루 M회"(`me.preview.day_left`·`day_limit`, 요청 응답의 `day_left`로 갱신). 0이면 미리보기 단추를 끄고 "오늘 만들 수 있는 미리보기 수를 모두 썼습니다(하루 M회). 내일 다시…" 안내(요청 안 함). 이미 만든 같은 내용 미리보기로는 발급 가능 | 완료 | `test_preview_day_left_shown_and_zero_disables`, 실서버 시험(5회→4회) |
| 429 `preview_day_limit`: 회원 정보에 남은 수가 있으면 0으로 두고 단추 끔(다시 시도 단추 없음, "다시 만들 수 있는 때 … 무렵"). 회원 정보에 남은 수가 없는 옛 서버는 예전처럼 "다시 시도" 단추 | 완료 | `test_preview_day_limit_429_disables_like_zero`, 기존 `test_preview_failure_slow_limit_unsupported` |
| 429 요청 속도(`rate_limited`, `preview_active_limit`): `Retry-After`(없으면 본문 `retry_after`) 초를 1초마다 세어 "N초 뒤에 다시 시도할 수 있습니다", 단추 "N초 뒤 다시 시도"(꺼짐) → 지나면 "다시 시도"(켜짐). **자동 재시도 없음**. 통 종류가 본문에 있으면(`bucket` 또는 문자열 `limit`) `pvip`·`pv`·`ipm`·`m` 문구를 나눔 | 완료 | `test_preview_rate_429_countdown_no_auto_retry`[pvip·pv·없음], `test_preview_active_limit_429`, 실서버(분당 1 → 58초 표시) |

## 시험
- `PYTHONDONTWRITEBYTECODE=1 DS_CHROMIUM=/opt/pw-browsers/chromium python3 -m pytest tools/tests/test_editor_*.py` → **77 통과**(기존 65 + wave9 11 + 실서버 1), 실패 0.
- 화면 사진(`DS_SHOTS`): `w9-terms-wait-toolbar`, `w9-terms-wait-dialog`, `w9-terms-changed`, `w9-preview-day-zero`, `w9-preview-429-pvip`, `w9-preview-429-after`, `real-preview-429`. 직접 보고 확인함.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. **`tools/ds_queue.py`**: 요청 속도 429 본문에 통 종류가 없습니다(`self._limit`는 요청 기록에만). 편집기가 `pvip`(사무실 IP 몰림)와 `pv`(회원 자신)를 나눠 보이려면
   `rate()`의 `HTTPErr`에 `bucket=key.split(':',1)[0]`을 넣어 주세요. **이름은 `limit`가 아닌 `bucket`을 권함**: `preview_day_limit` 429는 이미 `limit`에 숫자(하루 한도)를 씁니다. IP·회원 번호는 넣지 않음.
   지금 실서버에서는 일반 문구 "미리보기 요청이 너무 많습니다"가 보입니다.
2. 개발·시험 서버도 `DS_TERMS_VERSION`·`DS_RIGHTS_TERMS_VERSION`이 비면 `terms.ready=false`라서 편집기에서 발급이 막힙니다(의도: D40). 발급까지 시험하려면 `draft`로 시작하지 않는 판(예 `dev-1`)을 주세요.
   `tools/tests/test_editor_real.py`는 `T-2027-01`/`R-2027-01`을 줍니다. `tools/deploy/` 예시와 `tools/README.md`에 한 줄 필요(진행자).
3. `docs/TODO.md`(진행자): wave8-Q "편집기에 필요한 변경" ①~⑤ 중 ①~④ 완료, ⑤는 화면 사진으로 확인(사람 확인은 아래).

## 가정
1. `terms.ready === false`만 막는 조건으로 씀(`required` 값과 무관). `terms`가 없거나 `ready`가 없으면 막지 않음(옛 서버).
2. 409 `terms_changed` 뒤 ①② 미리보기 확인과 약관 동의를 다시 받음(동의를 새로 받는 화면이므로). 미리보기 자체는 다시 만들지 않음(약관 판은 미리보기 내용 비교에 들어가지 않음).
3. 하루 한도 429의 `Retry-After`(자정까지)는 세지 않고 시각으로만 보임. 요청 속도 429는 120초 미만이면 초, 그 이상이면 시각.
4. 비로그인 템플릿 모드도 `/api/config`의 `terms`로 툴바를 바꾸게 했으나, 비로그인은 원래 발급 창에서 로그인 안내만 보이므로 영향 작음(시험 없음).

## 확인하지 못한 것
- 실제 nginx 뒤·실제 사무실 NAT에서 `pvip` 429가 나는 상황을 사람이 화면으로 본 것(자동 시험과 화면 사진만).
- 통 종류 문구(`pvip`·`pv`)는 서버가 `bucket`을 주기 전에는 실서버에서 보이지 않음(가짜 서버로만 시험).
- 실제 확정 약관 문구·판 이름(B05·Q9~Q12, 사용자 확정 필요).
