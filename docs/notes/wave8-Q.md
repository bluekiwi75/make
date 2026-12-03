# wave8-Q: D43 요청 속도 제한 분리, A42·A44·A45·A47·A49(대기열 쪽) (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. 숫자 기본값은 결정(D32·D43)의 추측값이며 모두 설정으로 뺐습니다.

바꾼 파일: `tools/ds_queue.py`, `tools/ds_config.py`(설정 7줄 + 0 이상 검사 목록, Edit로 그 줄만), `tools/loadtest.py`, `docs/WIZHOME_TOKEN.md`(8절),
`tools/tests/test_queue_lib.py`(RELAX에 새 한도 = 0), `tools/tests/test_queue_dlrate.py`(첫 시험이 회원용 통을 작게 쓰도록),
`tools/tests/test_queue_rights.py`(약관 필수 서버에 확정 판을 줌), `tools/tests/test_load_queue.py`(편집기 호출 사례 단언),
**새** `tools/tests/test_queue_iprate.py`(11), **새** `tools/tests/test_queue_wave8.py`(19).

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| D43 일반 IP 통을 비로그인 `ip:`(60) / 로그인 회원 `ipm:`(600) + 회원 `m:`(60)으로 분리 | 완료 | `test_queue_iprate.py` ①~⑦: `test_guest_bucket_used_up_members_still_work`, `test_member_requests_do_not_drain_guest_bucket`, `test_bad_or_expired_cookie_counts_as_guest`, `test_member_limit_follows_member_not_ip`, `test_member_ip_cap`, `test_untrusted_xff_cannot_dodge`, `test_login_token_guessing_blocked_at_default` |
| `member()`가 틀린·만료 쿠키를 비로그인으로 돌려줌 | 확인(코드: `session_read`가 서명·만료·형식이 틀리면 None) + 시험으로 고정 | ③(만료, 끝 바꿈, 다른 키, 형식 틀림 → 401 후 비로그인 통에서 429. `session_read` 단위 확인) |
| 관리자 화면 통 | 확인 후 고침: 관리자 화면은 회원 세션이 아니라 비로그인 통(60)을 같은 IP의 비로그인 요청과 나눠 썼음 → 유효한 관리자 세션의 `/admin`은 `admip:`(120) | `test_admin_session_has_own_bucket`(틀린 관리자 쿠키는 비로그인 통) |
| 429 난 통 종류를 요청 기록에 | 완료: 줄 끝 `limit=ip|ipm|m|admip|pvip|pv|i|tpl|stip|st|jl|dip|dm|dfail…`. IP·회원 번호는 새로 남기지 않음 | ⑤(`"GET /api/me" 429 limit=ipm`, 회원 번호 없음), ①(`limit=ip`) |
| 새 설정·`settings` 출력·맨 위 사용법 | 완료 | `test_settings_and_config_defaults`(ds_config 기본값과 같음), `test_bad_setting_values_refuse_start` |
| loadtest 한도 이름, `--limits default` 출력, 서버 기록의 통별 429 집계 `server_429_by_limit` | 완료 | `test_load_queue.py` |
| A42 발급 등급이 아닌 회원의 하루 미리보기 한도 | 완료 | `test_free_tier_preview_day_limit`, `test_free_tier_limit_zero_means_same_as_day_max`, `test_free_tier_limit_not_used_when_tier_cannot_preview` |
| A44(대기열 쪽) 승인 전 상품의 공개 미리보기 그림 | **확인 결과 승인 전이어도 파일이 있으면 200을 주고 있었음** → 404(없는 상품과 같은 본문). 승인을 취소한 상품은 전에 연 회원에게도 템플릿 그림 404 | `test_pending_public_preview_and_assets_closed`(경로 조작 5가지 포함) |
| A45 "준비 중" 조회 수 | 완료: 새 표 `pending_views(pid, day, views, members)` — 회원 번호 열 없음. 서로 다른 회원 수는 메모리의 하루치 HMAC 표로만 셈(DB·로그에 안 남음). 관리자 현황에 최근 30일 많은 순 50개 | `test_pending_view_counts_without_member_ids`(비로그인·틀린 쿠키·승인된 상품은 세지 않음) |
| A47 발급 기록에 미리보기 요약 | 완료: 새 열 `jobs.preview_record`(JSON) `{v, png_sha256, render_version, issues:[{kind, field, other?}], blocking:[검사 항목 이름|other], warnings:개수, retention:"record"}`. 편집 내용 축약(90일)에서 지우지 않고 발급 기록과 같이 5년. PNG 그림·회원 글자·자유 문장(detail, 안내 내용, 보류 사유 뒷부분)은 넣지 않음. 관리자 작업 화면에 표시 | `test_issue_copies_preview_record`(미리보기 행 삭제·축약 뒤에도 남음, 회원 글자 없음), `test_issue_without_preview_has_no_record`, `test_record_summary_unit` |
| A49(대기열 쪽) | 완료: `DS_TERMS_VERSION`. 운영 모드에서 이 값이나 `DS_RIGHTS_TERMS_VERSION`이 비었거나 `draft`(대소문자 무관)로 시작하면 시작 거부. 판이 있으면 발급 요청의 `terms_version`이 같아야 함(409 `terms_changed`). `/api/config`·`/api/me`에 `terms{version, rights_version, required, ready}` | `test_production_refuses_draft_terms`(6), `test_terms_version_format`(3), `test_production_with_final_terms_starts_and_pins_version`, `test_dev_and_test_modes_allow_draft`, `test_terms_not_secret_and_no_member_info` |

## 측정 (D43 완료 기준, 가짜 렌더 0.3초, 같은 IP, 작업기 3, `--limits default --preview --editor-calls`)

`python3 -I tools/loadtest.py --members N --jobs 2 --workers 3 --delay 0.3 --limits default --preview --editor-calls`

| 회원 | 요청 | 접수 성공 | 429 | 429가 난 통(서버 기록) | 다운로드 | 5xx·손실 |
|---|---|---|---|---|---|---|
| 20 (wave7 전: 접수 5%, 429 36%) | 501 | **100%**(40/40) | 6(1.2%) | `pvip` 미리보기 요청 6건뿐 | 40/40 | 0 |
| 50 (참고, 통과 기준 아님) | 1,304 | **100%**(100/100) | 64(4.9%) | `pvip` 미리보기 요청 64건뿐(미리보기 요청 100건 중 64건) | 100/100 | 0 |

- 50명에서는 회원용 상한 600에 닿지 않았고(`ipm` 429 0), 미리보기 IP 한도 30이 미리보기 요청의 64%를 막음. D43 5번의 "미리보기 429가 2%를 넘음" 조건을 사무실 50명이면 넘김(첫 공개 범위에서는 해당 없을 것으로 봄).
- `-m slow` 4개 통과(63초): stub-50x2 접수 100% 429 0, default-limits-20x2 접수 100% 429 0, default-limits-20x2-editor 접수 100% 429 6(전부 미리보기), real-5x4 20/20.

## 시험
- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tools/tests/test_queue_*.py tools/tests/test_integration_*.py tools/tests/test_config_profile.py` → **아래 "실행 기록"**.
- 작업 전 기준: queue + integration 411 통과.
- 다른 담당 시험 중 대기열을 띄우는 것(`test_worker_*`, `test_cleanup_*`, `test_editor_*`): 123 통과, 64 건너뜀(Chromium headless shell 없음), 고치지 않음.

## 설정 변경 (대기열, `python3 -I tools/ds_queue.py settings`에 나옴)
| 이름 | 기본값 = 첫 공개 운영 값 | 설명 |
|---|---|---|
| `DS_RATE_IP_MEMBER_PER_MIN` | 600 | 새로. IP별 분당 로그인 회원 일반 요청(사무실 상한) |
| `DS_RATE_IP_PER_MIN` | 60(그대로) | **뜻이 바뀜**: 이제 비로그인 요청만 |
| `DS_RATE_ADMIN_IP_PER_MIN` | 120 `[추측]` | 새로. 관리자 세션의 `/admin` |
| `DS_PREVIEW_DAY_MAX_FREE` | 10 `[추측, D32]` | 새로. 발급 등급이 아닌 회원의 하루 미리보기(0 = `DS_PREVIEW_DAY_MAX`와 같음). `DS_PREVIEW_TIERS`가 빈 값이면 쓰이지 않음 |
| `DS_TERMS_VERSION` | 빈 값 | 새로. 받아들이는 약관 판(운영 모드는 필수, draft 거부) |
| `DS_TERMS_REQUIRED` | 0 | **뜻이 더해짐**: 1이고 `DS_DEV_AUTH=1`이 아니면 "운영 모드" → 판 검사 |
| `DS_PENDING_VIEWS_KEEP_DAYS` | 90 | 새로. "준비 중" 조회 수 보관 일 |
- `ds_config.py`에 같은 이름으로 7개(`rate_ip_member_per_min`, wave7의 `rate_download*` 4개, `terms_version`, `preview_day_max_free`). 대기열은 지금처럼 자기 표에서 읽고, 기본값이 같은지 시험으로 확인.
- 새 DB: 표 `pending_views`, `jobs` 열 `preview_record`(시작 때 자동 추가).
- API: `/api/config`·`/api/me`에 `terms`, `preview.day_max_free`; `/api/me`의 `preview.day_limit`(이 회원의 하루 한도), `preview.day_left`가 그 한도 기준. `POST /api/jobs` 409 `terms_changed {terms_version}`.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. **편집기(`ds-editor/`)**: ① `/api/config`(또는 `/api/me`)의 `terms.ready`가 false면 발급 단추 대신 "약관 준비 중". ② 발급 본문의 `terms_version`은 `config.js` 값이 아니라 서버의 `terms.version`을 쓰거나 둘이 같은지 확인(운영에서 `config.js`가 `draft-0`인 채면 모든 발급이 409 `terms_changed`). ③ 409 `terms_changed`면 새 약관을 다시 보이고 동의받기. ④ 미리보기 남은 수는 `preview.day_left`(이제 등급별 한도 `day_limit` 기준). ⑤ 미리보기 429(`pvip`) 때 `Retry-After` 재시도 화면을 사람이 한 번 확인(D43 7번, 저는 못 봄).
2. `tools/deploy/`(진행자): 대기열 환경 파일 예시에 `DS_RATE_IP_MEMBER_PER_MIN=600`, `DS_TERMS_REQUIRED=1`, `DS_TERMS_VERSION=<확정판>`, `DS_RIGHTS_TERMS_VERSION=<확정판>`, `DS_PREVIEW_DAY_MAX_FREE=10`을 적어 둘 것(대기열 쪽 예시 파일이 지금 없음).
3. A44의 나머지(승인된 상품 자산만 웹서버로 복사하는 배포 절차, 승인 상품 번호 목록 내보내기)는 `make_catalog`·배포 담당.
4. `tools/README.md`, `docs/TODO.md`(진행자): 위 표들.

## 남은 것
- 관리자 화면의 "준비 중" 회원 수는 날마다 센 서로 다른 회원 수의 합(여러 날 온 같은 회원은 여러 번). 서버를 다시 띄우면 그날 수가 조금 늘 수 있음(메모리 표).
- 운영 기록에서 `limit=ipm`을 세는 도구는 없음(`grep 'limit=ipm'`로 셀 수 있음).
- 승인 전 상품의 공개 미리보기는 이제 404지만, 파일 자체를 웹서버에 올리지 않는 것(D35 3번)은 배포 절차 몫.

## 가정
1. **"운영 모드" = `DS_TERMS_REQUIRED=1`이고 `DS_DEV_AUTH=1`이 아님.** 대기열에 따로 운영/개발 표시가 없어서, D42 표의 운영 값(`DS_TERMS_REQUIRED=1`)을 운영 표시로 썼습니다. 운영에서 `DS_TERMS_REQUIRED=0`으로 띄우면 draft 검사도 꺼집니다(그 자체가 운영 값 위반). 더 강하게 하려면 따로 `DS_ENV=prod` 같은 설정이 필요합니다 → Fable 확인.
2. `terms.ready`는 약관 판과 권리 확인 판이 **둘 다** 확정판일 때만 true.
3. `DS_TERMS_VERSION`이 비어 있으면 지금처럼 판을 따지지 않음(개발·시험 호환).
4. 경고 요약의 "칸 이름"은 작업기가 보낸 레이어 이름(카탈로그 값)이라 회원 입력이 아니라고 봄. 보류 사유는 검사 항목 이름이 `CHECK_LABELS`에 있을 때만 그 이름, 나머지는 `other`(자유 문장에 회원 글자가 섞일 수 있어서).
5. 관리자 통 120, 무료 회원 미리보기 10은 추측.

## 확인하지 못한 것
- 실제 nginx 뒤(`DS_TRUST_PROXY=1`)와 실제 사무실 NAT. 편집기 화면에서 "약관 준비 중"·429 재시도가 보이는지(편집기 쪽 변경 전).
- 실제 편집기 한 창이 분당 일반 요청을 몇 건 쓰는지(저장·템플릿·그림 업로드는 loadtest에 없음).

## 실행 기록
- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tools/tests/test_queue_*.py tools/tests/test_integration_*.py tools/tests/test_config_profile.py`
  → **456 통과**, 2분 23초 (작업 전 queue+integration 411 + 새 30 + config_profile 15).
- `python3 -m pytest -m slow tools/tests/test_load_queue.py -s` → **4 통과**(63초).
- `tools/tests/test_worker_*.py test_cleanup_*.py test_editor_*.py` → 123 통과, 64 건너뜀(Chromium 없음).
