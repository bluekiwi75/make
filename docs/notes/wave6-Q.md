# wave6-Q: A40 미리보기 서버 API, 공개 카탈로그 승인제 전달, 시험 고침 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. 숫자는 모두 추측이며 설정으로 뺐습니다.

바꾼 파일: `tools/ds_queue.py`, `tools/tests/test_integration_flow.py`(작업기 환경에 `DS_ICC_DEV` 한 줄),
`tools/tests/test_worker_assets.py`(`test_lost_during_upload_aborts_stream`의 고정 0.5초 → 최대 30초 기다림, 단언 그대로),
`tools/tests/test_queue_joblist.py`(긴 변 한도 단언을 ds_config 기본값으로 — 다른 담당이 D27로 10000→5000 바꿈),
새 `tools/tests/test_queue_previews.py`(42), 새 `tools/tests/test_integration_preview.py`(1).

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| 회원 미리보기 요청·조회·PNG | 완료 | `test_queue_previews.py::test_flow_request_claim_upload_view` |
| 발급 한도에 세지 않음, 별도 분당·동시·하루 한도 | 완료 | `test_not_counted_in_issue_quota`, `test_member_and_ip_rate_limits`, `test_active_and_day_limits` |
| 작업기 계약(wave5-R): features, kind preview, 우선순위, preview_meta, PUT preview, 409/404/400/411/413, heartbeat, fail | 완료 | `test_preview_claimed_before_issue_jobs`, `test_worker_contract_rejections`, `test_reuse_same_spec_and_supersede_on_edit`, `test_other_heartbeat_worker_cannot_extend`, `test_worker_fail_report` |
| 같은 명세 재사용(spec_sha256), 편집을 고치면 앞의 것 버림 | 완료 | `test_reuse_same_spec_and_supersede_on_edit` |
| PNG 짧게 보관 후 삭제, 대기 시간 넘으면 실패 | 완료 | `test_png_expires_and_record_still_usable_for_issue`, `test_queue_timeout_fails_waiting_preview` |
| 발급 접수 `preview_id`·`ack_preview`·`ack_overlaps`, `overlap_unconfirmed`, 해시 일치 | 완료 | `test_issue_requires_overlap_ack_when_preview_has_problems`, `test_issue_preview_must_match_spec_and_owner`, `test_preview_required_setting` |
| 사칭·경로 조작 | 완료 | `test_impersonation_and_auth`, `test_member_path_tricks`(15), `test_worker_path_tricks`(6) |
| 서버가 `ds_spec.spec_hash` 사용 | 완료 | 위 흐름 시험(받은 명세로 다시 계산), 통합 시험(실제 작업기가 같은 해시로 확인해야 올림) |
| 공개 카탈로그 `template`·`text_fields` 전달, pending은 닫힘 | 완료 | `test_template_approved_passes_text_fields`, `test_template_pending_is_closed`, `test_catalog_without_approval_keys_unchanged` |
| 실제 작업기 + 렌더 통합 | 완료 | `test_integration_preview.py`(합성 AI, 미리보기+발급 1건 작업기 처리 약 2.1초) |
| 통합 시험 `DS_ICC_DEV`, 불안정 시험 기다림 | 완료 | `test_integration_flow.py` 통과 |

## API

### 회원
| 요청 | 응답 |
|---|---|
| `POST /api/previews` 명세 v1(`spec_version, product_id, design_id?, size?, edits, print, terms_version?`; `preview_id`·`ack_*`가 섞여 와도 무시). 쿠키 + `X-CSRF-Token` | 202 `{id:"PV-YYYYMMDD-XXXXXXXXXXXX", status:"queued", reused:false, spec_sha256, poll_after_sec, day_left}` + `Retry-After` / 같은 회원·같은 `spec_sha256`이 대기·처리 중이거나 PNG가 남아 있으면 200 `{id, status, reused:true}` |
| 거절 | 401 `login_required`, 403 `csrf`·`tier_forbidden`, 401 `tier_recheck`, 400 `spec_invalid`·`spec_range`·`terms_version`, 404 `asset_not_found`, 400 `image_edits_closed`, 429 `rate_limited`(회원·IP 분당)·`preview_active_limit`·`preview_day_limit`(+Retry-After), 503 `preview_unavailable`(ds_spec·ds_config 없는 서버) |
| `GET /api/previews/<id>` (본인만, 남의 것·없는 것·형식 틀림은 같은 404) | `{id, product_id, status, created, spec_sha256, poll_after_sec}` + 대기 중 `ahead` / 실패 `error` / `ready`·`expired`: `png_w, png_h, dpi, page_mm, out_trim_mm, trim_px, fields, overlaps, blocking, warnings, render_version, needs_ack_overlaps, expires, expires_at, png_url`(expired면 null). 진행 중이면 `Retry-After` |
| `GET /api/previews/<id>/png` (본인만) | 200 PNG(`Cache-Control: private, max-age≤600`, CSP sandbox, nosniff, `X-Content-SHA256`) / 410 `expired` / 404 |
| 상태 `status` 값 | `queued`, `rendering`, `ready`, `expired`(PNG 지움, 정보는 남음), `failed`, `superseded`(같은 상품을 다시 요청해 버려짐) |
| `POST /api/jobs` 추가 항목(선택) | `preview_id`, `ack_preview`(bool), `ack_overlaps`(bool). 미리보기가 본인 것 아니거나 없음 404 `preview_not_found`, 아직 안 됨 409 `preview_not_ready`, 명세 해시 다름 409 `preview_mismatch`, 칸 문제(overlaps 또는 blocking)가 있는데 `ack_overlaps:true` 없음 400 `overlap_unconfirmed`, 형식 400 `preview_invalid`, `DS_PREVIEW_REQUIRED=1`인데 `preview_id`·`ack_preview:true` 없음 400 `preview_required`. 작업 행에 `spec_sha256, preview_id, ack_preview, ack_overlaps` 기록(작업기 명세에는 넣지 않음) |
| `GET /api/config` | + `preview{enabled, tiers, day_max, ttl_sec, max_active, required}` |
| `GET /api/me` | + `preview{…, allowed, day_used, day_left}` |
| `GET /api/templates/<상품>` | + `template`("approved" / null=승인제 아님), `status:"ready"`, `text_fields{칸:{align(left/center/right/null), max_chars(int/null)}}`(편집 가능한 칸만). **pending**: 200 `{product_id, template:"pending", status:"pending", message, trim_mm, category, editable:{texts:[],images:[]}, text_fields:{}, layers:[]}` — 레이어를 주지 않고 하루 템플릿 수에도 세지 않음(그 템플릿 그림은 404) |
| `POST /api/jobs`·`/api/previews`로 pending 상품 편집 | 400 `spec_invalid`("편집을 준비 중인 상품") |

### 작업기 (wave5-R 계약 그대로)
| 요청 | 응답 |
|---|---|
| `POST /api/worker/claim {"worker", "features":["preview",…]}` | 이름 + `preview`를 알린 작업기에게만 미리보기를 **발급보다 먼저**: 명세 항목 + `id, product_id, kind:"preview", spec_sha256` |
| `POST /api/worker/heartbeat` | 미리보기 번호도 연장. 버려짐(superseded)·끝남·점유 풀림·다른 작업기는 `lost` |
| `POST /api/worker/<PV>/preview_meta` | 200 / 409 처리 중 아님(버려짐·모르는 번호 포함) / 400 `sha256` 형식·`spec_mismatch`. 알려진 항목만 정리해 저장(제어 문자 제거, 길이 제한) |
| `PUT /api/worker/<PV>/preview` | 흘려 받음. 411 길이 없음, 413 `DS_PREVIEW_MAX_BYTES` 초과, 400 Content-Type·정보 먼저·`X-Content-SHA256`≠정보·PNG 머리·해시, 409 처리 중 아님, 200 → ready(`DS_PREVIEW_TTL_SEC` 뒤 PNG 삭제) |
| `POST /api/worker/<PV>/fail` | 200, 상태 failed(hold 무시, 발급 기록 없음) |
| `<PV>/meta`, `<PV>/result`, 그 밖 | 404 |

## 환경변수 (대기열, `python3 -I tools/ds_queue.py settings`에 나옴)
| 이름 | 기본값 | 설명 |
|---|---|---|
| `DS_PREVIEW_TIERS` | 빈 값 | 미리보기 등급. 빈 값 = 발급 등급과 같음, `all` = 로그인 회원 전체(D17·D30 원문) |
| `DS_PREVIEW_DAY_MAX` | 50 | 회원 하루 미리보기 수(D30, 재사용은 세지 않음) |
| `DS_RATE_PREVIEW_PER_MIN` / `DS_RATE_PREVIEW_IP_PER_MIN` | 10 / 30 | 회원·IP 분당(일반 한도와 함께) |
| `DS_PREVIEW_MAX_ACTIVE` | 2 | 회원당 동시 대기·처리 중 |
| `DS_PREVIEW_TTL_SEC` | 600 | PNG 보관 |
| `DS_PREVIEW_KEEP_SEC` | 86400 | 기록(정보·해시) 보관 = 발급에 미리보기 번호를 쓸 수 있는 기간. 오늘 행은 자정까지 남김(하루 건수) |
| `DS_PREVIEW_QUEUE_SEC` | 300 | 만들어지기까지 기다리는 최대 초 |
| `DS_PREVIEW_MAX_CLAIMS` | 3 | 한 건을 가져갈 수 있는 횟수 |
| `DS_PREVIEW_MAX_BYTES` / `DS_PREVIEW_META_MAX` | 20000000 / 262144 | PNG·정보 JSON 최대 바이트 |
| `DS_PREVIEW_POLL_SEC` | 2 | 조회 권장 간격 |
| `DS_PREVIEW_REQUIRED` | 0 | 1이면 발급에 미리보기 + "인쇄될 모습 확인" 체크 필수(편집기 반영 뒤 켤 것) |

새 DB 표 `previews`, `jobs` 새 열 `spec_sha256, preview_id, ack_preview, ack_overlaps`(시작 때 자동). 새 폴더 `<data>/previews/`(시작 때 `.part` 정리).
`ds_config.py`로 옮길 설정: 위 표 전체(제가 고칠 수 없음, 같은 이름으로).

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `ds-editor/`(편집기 담당): 발급 창에서 `POST /api/previews` → `poll_after_sec`마다 `GET /api/previews/<id>` → `png_url` 표시, `overlaps[].box_px`·`trim_px`로 붉은 표시,
   체크 두 개 → `POST /api/jobs`에 `preview_id, ack_preview:true, ack_overlaps`(needs_ack_overlaps일 때). 편집을 고치면 새 미리보기(서버가 앞의 것을 버림).
   409 `preview_mismatch`면 미리보기 다시. 템플릿 응답 `status:"pending"`이면 "준비 중", `text_fields.max_chars`로 입력 제한. 반영 뒤 운영에서 `DS_PREVIEW_REQUIRED=1`.
2. 작업기 환경(`tools/deploy/ds-worker.env.example`, 진행자): 미리보기를 켠 뒤 D30대로 `DS_OVERLAP_ACTION=warn`.
3. `tools/ds_config.py`(A03 담당): 위 새 설정.
4. DECISIONS(Fable): 아래 가정 1·2번 확인.

## 남은 것
- 미리보기 결과를 회원 간에 공유하지 않음(같은 명세라도 회원마다 따로 렌더).
- 작업기가 미리보기 렌더 중 죽으면 점유 제한(`DS_LEASE_SEC`, 600초)이 지나야 실패로 바뀜(회원은 그동안 rendering을 봄). 미리보기 전용 짧은 점유는 작업기 연장 간격(점유/3)과 맞물려 넣지 않음.
- 운영 경보(대기 적체)는 발급 작업만 셈.

## 가정
1. **등급**: 지시대로 기본은 발급과 같은 등급(프리미엄·골드)과 등급 신선도 검사. D17·D30 원문은 "로그인 회원 전체"라 `DS_PREVIEW_TIERS=all`로 바꿀 수 있게 함. 권리 확인(D20)은 그림 업로드 때 이미 걸리므로 미리보기에서 따로 묻지 않음(발급도 묻지 않음).
2. **겹침 확인이 필요한 경우**: 미리보기 정보의 `overlaps`(겹침·넘침·안전 여백·글자 없음·지원 안 함) 또는 `blocking`이 하나라도 있으면. 넘침 등 보류 사유는 체크해도 렌더에서 hold됨(D30 1번).
3. 만료된(PNG를 지운) 미리보기도 기록 보관 기간 안이면 발급에 쓸 수 있음(회원이 이미 봤음).
4. 재사용은 같은 회원 안에서만(다른 회원이 같은 글자를 미리 봤는지 알 수 있는 통로를 만들지 않으려고).
5. 미리보기는 발급 한도·중복 방지(`DS_DEDUP_SEC`)와 무관. 발급의 중복 방지 해시(`spec_hash` 열)는 바꾸지 않았고 `ds_spec.spec_hash`는 새 열 `spec_sha256`에 따로 둠.

## 확인하지 못한 것
- 실제 편집기 화면과의 연동(편집기 쪽 없음), 실제 nginx 뒤 PNG 전송, PSD 미리보기의 대기열 경유(통합 시험은 합성 AI만).

## 실행 기록
- `PYTHONDONTWRITEBYTECODE=1 python3 -m pytest -q -p no:cacheprovider tools/tests/test_queue_*.py tools/tests/test_worker_*.py tools/tests/test_cleanup_*.py tools/tests/test_integration_*.py`
  → **509 통과, 2 건너뜀**(Chromium headless shell 없음 1, root 권한 1), 3분 30초. 새 시험 43개(미리보기 42, 통합 1). 작업 전 queue 시험 기준 356 통과(긴 변 단언 1개 수정 뒤).
