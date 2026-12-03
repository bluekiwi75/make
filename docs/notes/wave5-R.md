# wave5-R: A37 투명도 규격, A38 ICC 고정, A39 편집 칸 지정 도구, A40 미리보기(렌더·작업기 쪽), 작업기 후속 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. **인쇄소 사양은 모릅니다.** 아래 기준 숫자는
DECISIONS D26·D29·D30·D31의 잠정 값이거나 제 추측이며 모두 설정(`tools/ds_config.py`, 작업기 환경변수)으로 뺐습니다.
자체 검사 통과는 규격 적합 판정이 아닙니다.

바꾼 파일: `tools/render_job.py`, `tools/ds_config.py`(RENDER_VERSION 2026.12.3 → 2026.12.4), `tools/ds_spec.py`, `tools/ds_worker.py`,
`tools/make_catalog.py`, **새** `tools/ds_editable.py`, `tools/deploy/ds-worker.env.example`, `tools/deploy/README.md`(설치 단계 두 줄),
**새** `tools/examples/editable.json`, `tools/tests/conftest.py`(DS_ICC_DEV=1), `tools/tests/make_fixtures.py`(`make_psd_transparent`),
`tools/tests/test_worker_lib.py`(스텁·가짜 대기열에 미리보기), 기존 시험 단언 수정: `test_render_pdfx.py`(1개), `test_worker_flow.py`(3개),
`test_worker_env.py`(1개), `test_worker_queue.py`(환경변수 목록). 새 시험: `test_render_pdfx_modes.py`(13), `test_render_icc_pin.py`(8),
`test_render_preview.py`(7), `test_worker_preview.py`(8), `test_editable_tool.py`(7), `test_worker_env.py`(+2), `test_worker_flow.py`(+2).

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| A37 `DS_PDFX=x1a\|x4\|auto`, 기본 x1a | 완료 | `test_render_pdfx_modes.py` (표, AI·PSD 방식별 측정, 실사 출력, 함정 3가지, 상품별 덮어쓰기) |
| A37 소형 평탄화 1200ppi(D26 3번) | 완료(측정 아래) | `test_flatten_ppi_by_size`, `test_ai_modes[x1a]`(180mm → 1200ppi) |
| A38 `DS_ICC_SHA256` 고정 + `DS_ICC_DEV` | 완료 | `test_render_icc_pin.py`, `test_worker_env.py::test_icc_pin_start_check`, `test_worker_with_wrong_icc_hash_claims_nothing` |
| A39 편집 칸 지정 도구 + make_catalog 승인제 + 칸별 글자 수 한도 | 완료(CLI, 화면 없음) | `test_editable_tool.py` 7개 |
| A40 렌더 미리보기 `render_job.py --preview` | 완료 | `test_render_preview.py` 7개(같은 경로 증명, 넘침·겹침 좌표, PSD, 시간) |
| A40 작업기 `kind: "preview"` | 완료(가짜 서버로) | `test_worker_preview.py` 8개(실제 render_job 끝까지 1개 포함) |
| 작업기: 카탈로그 render·text_align·pdfx → source | 완료 | `test_worker_preview.py::test_catalog_render_info_passed_to_source` |
| 작업기: 결과 없이 죽은 렌더 = "비정상 종료(메모리 부족 가능)" + 재시도 정책 | 완료 | `test_worker_flow.py::test_crash_and_transient_fail_are_bounded`, `test_crash_max_setting_and_exit_without_result`, `test_crash_count_survives_restart` |
| PSD 글자의 운영자 정렬(source.text_align) | 완료(회전 없는 글자만) | `test_render_preview.py::test_psd_text_align_from_operator` |

### 1. A37 투명도 규격 (D26)
- `render_job.pdfx_plan(cfg, 종류, 출력 mm, 투명도 있음, 상품별 덮어쓰기)`가 D26 표대로 정합니다.
  - `x1a`: 지금과 같음(투명도가 있으면 `DS_PDF_COMPAT`(1.3)로 평탄화). `x4`: 늘 투명도 유지, **PDF 1.6을 코드가 정함**.
  - `auto`: 쓰이는 투명도 없음 → x1a(1.3) / AI + 출력 긴 변 `DS_LARGE_LONG_MM`(1000) 미만 → x4(1.6, 유지) / AI 실사 출력 → 평탄화(1.3) / PSD → 늘 평탄화(1.3).
  - **설정 함정 막음**: x4·auto는 `DS_PDF_COMPAT`을 쓰지 않습니다. `x4 + DS_PDF_COMPAT=1.3`(예전엔 그대로 평탄화)은 이제 1.6 유지, `auto + 1.6`이어도 PSD는 1.3 평탄화.
    `x1a + 1.6`은 여전히 설정 오류. 세 경우 모두 시험.
- 평탄화 해상도: 출력 긴 변 `DS_FLATTEN_SMALL_MM`(300) 이하는 `DS_FLATTEN_PPI_SMALL`(1200), 그 밖 600, 긴 변 2만 화소 상한(그대로).
  평탄화했으면 새 검사 **`평탄화 해상도`**: 출력 크기 기준(250, 실사 100ppi) 미만이면 fail → hold(D26 "모자라면 hold").
- x4 수준 자체 검사(preflight `pdfx == 'x4'`): `RGB·Lab·ICC 기반 색 없음`, `투명도`(정보, "투명도 유지"), `PDF 버전`(1.6 이하), `출력 의도`. meta `pdfx`가 `x4-조건충족(선언 없음)`/`x4-조건미충족`(예전엔 x4면 None).
- 상품별 덮어쓰기: 로컬 카탈로그 항목 `pdfx`(x1a/x4/auto) → 작업기가 `source.pdfx`로 넘김 → 렌더가 서버 설정보다 우선. 모르는 값은 실패. 회원 입력에는 없음.
- meta 새 키: `pdfx_setting`, `pdfx_mode`, `pdfx_why`, `pdf_version`, `transparency`(none/kept/flattened), `vector_kept`.

측정(이 장비, Ghostscript 10.02.1, ICC는 시험용 기본 CMYK):

| 입력 | 방식 | PDF | 투명도 | 그림 수 | 글꼴 | 시간 | 크기 |
|---|---|---|---|---|---|---|---|
| 합성 AI(불투명도 50% 사각형) | x1a | 1.3 | 평탄화 1200ppi | 1 | 0 | – | – |
| 〃 | auto / x4 | 1.6 | 유지 | 0(벡터 그대로) | 0 | – | – |
| 〃 1800mm | auto | 1.3 | 평탄화 281ppi | 1 | 0 | – | – |
| 합성 PSD(불투명도 50% 글자) | auto(DS_PDF_COMPAT 1.3·1.6 모두) | 1.3 | 평탄화 1200ppi | 1 | 0 | 1.6초 | – |
| 〃 | x4(+DS_PDF_COMPAT 1.3) | 1.6 | 유지 | 1(합성 그림) | 0 | 1.5초 | – |
| **실제 677252W.ai**(180×30mm, 도련 3) | x1a | 1.3 | 평탄화 1200ppi | 1 | 0 | 1.5초 | 0.49MB |
| 〃 | x1a, 평탄화 600ppi(예전) | 1.3 | 평탄화 600ppi | 1 | 0 | 0.95초 | 0.27MB |
| 〃 | auto / x4 | 1.6 | 유지 | **0** | 0 | 0.7~0.8초 | 0.2MB |
| 〃 1800mm | auto | 1.3 | 평탄화 281ppi | 1 | 0 | 4.5초 | 1.06MB |
| **실제 30004063_2.psd**(83×14mm, 도련 3, 편집 없음) | x1a / auto / x4 | 1.3 / 1.3 / 1.6 | **없음**(합성 그림 그대로, wave4 flat) | 9(같은 그림을 거울 도련으로 9번 배치) | 0 | 1.1~1.2초 | 0.6MB |

- D26 3번 "명함 크기 1건의 시간·파일 크기": 명함 원본이 없어 같은 소형(긴 변 180mm) 실제 AI로 쟀습니다 — 1200ppi는 600ppi 대비 시간 1.5배(0.95→1.42초), 크기 1.8배(0.27→0.49MB).
- 투명도 유지 경로의 **화면 비교(C03 전 1번 조건)는 하지 않았습니다**. auto로 바꾸기 전에 할 일로 남깁니다.

### 2. A38 ICC 고정 (D29)
- 설정: `DS_ICC_SHA256`(소문자 16진 64자, 대문자도 받아 소문자로), `DS_ICC_DEV`(기본 꺼짐).
- 판정 `ds_config.icc_pin_problem(cfg, 경로, 바이트)` 하나를 렌더와 작업기가 같이 씁니다.
  1. Ghostscript 기본(시험용) 프로파일(`/usr/share/color/icc/ghostscript/` 안이거나 설명이 Artifex로 시작) + `DS_ICC_DEV` 없음 → 거부(**해시를 맞춰 둬도** 운영에는 못 씀).
  2. `DS_ICC_SHA256`이 있고 파일과 다름 → 거부(`DS_ICC_DEV`여도).
  3. `DS_ICC_SHA256`이 없고 `DS_ICC_DEV` 없음 → 거부(운영 필수). 오류 문장에 파일의 실제 해시를 보여 줘 설정을 돕습니다.
- 렌더: 위 거부는 재시도 없는 실패(PDF 없음). meta에 `icc_sha256`, `icc_pinned`, `icc_profile`(프로파일 설명), `render_profile.icc_sha256`.
  개발 표시는 회원에게 보이는 `warnings`에 넣지 않습니다.
- 작업기 시작 점검(`check_render_env`): 위 세 경우 시작 거부(작업을 가져가지 않음). `DS_ICC_DEV=1`로 고정 없이 시작하면 경고 한 줄.
- `DS_ALLOW_NO_ICC=1`은 이제 `DS_ICC_DEV=1`과 함께만 됩니다(아니면 설정 오류 → 렌더 실패·작업기 시작 거부, D29 5번).
- 시험: `conftest.py`가 `DS_ICC_DEV=1`을 기본으로 둡니다.

### 3. A39 편집 칸 지정 도구 (D31) — `tools/ds_editable.py`
- 데이터: `editable.json` 하나(형식은 파일 머리 설명, 예시 `tools/examples/editable.json`). 칸마다 변환기 사실(`text`, `excluded`, `detected_align`,
  `needs_align`)과 운영자 선택(`editable`, `align` left/center/right, `max_chars`, `note`).
- 명령: `init`(카탈로그 + ds_batch 결과의 layers JSON으로 만들기·갱신, 운영자 설정 보존), `add`(원본 하나 직접 변환), `export-csv`/`import-csv`(표 프로그램에서 고침),
  `check`(오류면 종료 코드 1), `preview`(칸마다 글자 수 한도만큼의 긴 예시 글자로 `render_job --preview` → PNG + 칸 문제), `approve --by`, `unapprove`.
- 자동 제외(편집으로 열 수 없음, check 오류): AI 글자색 못 읽음·경로 위 글자·RGB·회전(D31 설정, `ds_spec.text_edit_block`과 같은 판정), 같은 이름 여러 개, flat PSD.
  정렬 미확인 AI 글자는 기본 꺼짐 + "정렬 지정 필요": 운영자가 `align`을 정하면 열 수 있음.
- 승인: 오류가 없을 때만. 변환기 목록 해시(`fingerprint`)와 운영자 설정을 묶은 `approved_fp`로, 승인 뒤 설정이나 원본 목록이 바뀌면 승인 무효(공개 안 됨).
- `make_catalog.py --editable editable.json`(승인제): 승인이 유효한 상품만 `editable.texts` 공개 + 공개본에 `template`("approved"|"pending"),
  `text_fields`({칸: {align, max_chars}}) 추가, 로컬 catalog.json에 `text_align`. 승인 전·무효 상품은 편집 칸(글자·그림) 비움 + issues "템플릿 미승인".
  `--editable` 없으면 지금과 같음(공개 키 6개, 알림 한 줄).
- `ds_spec.validate`가 카탈로그 `text_fields.<칸>.max_chars`를 지킵니다(줄바꿈 제외 글자 수). 대기열·작업기가 같은 함수를 쓰므로 둘 다 막힘.
- 렌더 연결: 작업기가 로컬 카탈로그 `text_align`을 `source.text_align`으로 → AI(이미 받음)·**PSD(새로, 회전 없는 글자만 왼쪽·오른쪽 고정점)**.

### 4. A40 인쇄 결과 미리보기 (D30) — 렌더 쪽
- `python3 -I tools/render_job.py job.json --preview --out 폴더 --result-json r.json`
  - 발급과 **같은 경로**(합성 → 색 준비 → 배치 → Ghostscript 변환)까지 하고, 결과를 tiff32nc로 그려 설정 ICC → sRGB로 바꾼 PNG(긴 변 `DS_PREVIEW_MAX_PX` 1200,
    워터마크 `DS_PREVIEW_WATERMARK`)를 `폴더/<번호>.preview.png`로. **최종 PDF, 결과 폴더, meta.json은 만들지 않습니다.** 평탄화가 필요하면 해상도만 300ppi로 낮춥니다.
  - 증거: 워터마크를 끈 미리보기와 같은 명세의 실제 print.pdf를 같은 dpi로 그린 그림의 다른 화소 < 0.5%(`test_preview_is_same_path_as_print`).
  - 결과 JSON: `status`("preview"|"fail"), `kind`, `preview_png`, `png_w/h`, `dpi`, `page_mm`, `out_trim_mm`, `trim_px`, `fields`({칸: box_px, box_mm}),
    `overlaps`([{name, reason, detail, box_px, box_mm, other?, other_box_px?, other_box_mm?, pct?}]), `checks`, `blocking`(실제 발급이면 hold될 사유),
    `warnings`, `pdfx_mode`, `transparency`, `timings`, `seconds`, `error`, `retryable`.
    reason: `overflow`(넘침), `overlap`(다른 글자와 겹침), `safe_margin`(안전 여백 밖), `missing_glyph`, `unsupported`(지원 안 하는 글자 속성).
    좌표: `box_px`는 PNG 화소(왼쪽 위 원점), `box_mm`은 재단선 왼쪽 위 원점 mm(도련 쪽은 음수).
  - 겹침은 `DS_OVERLAP_ACTION=off`여도 미리보기에는 계산해 보여 줍니다(검사 항목은 설정대로).
  - 시간(이 장비): **합성 AI 렌더 0.6~0.7초**(과정 시작 포함 0.9초, 목표 3초), 합성 PSD 1.5초, 실제 677252W.ai 0.7초(과정 포함 0.94초),
    실제 30004063_2.psd 1.15초(편집 있으면 PSD 비교 때문에 2.05초, 결과는 blocking "PSD 지원 요소").
- PSD 칸 상자는 레이어 사각형입니다(실제 글자 잉크가 아님). PSD 바꾼 글자끼리의 겹침 검사는 여전히 없습니다(넘침·글자 없음만).

### 5. 작업기 (`ds_worker.py`)
- 카탈로그 → 렌더 명세 `source`: `render`(PSD만, layers/flat/disabled), `text_align`(left/center/right만), `pdfx`(x1a/x4/auto만). 형식이 틀린 값은 넘기지 않음.
- **비정상 종료**: render_job이 결과 JSON 없이 끝나면(신호로 죽음 또는 종료 코드와 무관하게 결과 없음) `Crash`("렌더 과정 비정상 종료(메모리 부족 가능): 신호 9, 결과 파일 없음 …").
  재시도 정책: 일시적 실패로 세되, 비정상 종료 횟수가 `DS_WORKER_CRASH_MAX`(기본 2)에 닿으면 **남은 재시도를 쓰지 않고 보류(hold)로 보고**
  ("…2회 비정상 종료(메모리 부족 가능) — 운영자 확인 필요"). 횟수는 시도 기록(`attempts.json`의 `crashes`)에 남아 재시작에도 이어집니다.
  보류로 둔 이유: 메모리 부족은 다시 해도 같을 가능성이 크고, 회원 한도에서 빠지고 운영자가 메모리를 늘려 재처리할 수 있게.
- 미리보기 작업 처리(아래 계약). claim 본문의 `features`에 `"preview"`를 더했습니다.

## 미리보기 서버 API 계약 (ds_queue.py 담당이 구현할 것)

작업기 쪽은 이 계약대로 구현·시험했습니다(`test_worker_preview.py`의 가짜 대기열 `test_worker_lib.FakeQueue`).

1. **claim**: `POST /api/worker/claim` 본문 `{"worker", "features": ["reissue_req", "preview"]}`. `features`에 `"preview"`가 있는 작업기에만 미리보기를 줍니다.
   응답 200 본문 = 발급 작업과 같은 명세 항목(`spec_version, product_id, design_id?, size?, edits, print, terms_version?`) +
   `"id"`(작업 번호 규칙 `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`, 제안 `PV-YYYYMMDD-XXXXXXXXXXXX`), `"kind": "preview"`, 선택 `"spec_sha256"`.
   - `spec_sha256`을 주면 작업기가 `ds_spec.spec_hash(ds_spec.validate(명세, 카탈로그))`와 비교해 다르면 올리지 않고 실패 보고. 대기열도 **같은 함수**로 계산하세요
     (결과에 영향을 주는 `spec_version, product_id, size, edits, print`만, 키 정렬 JSON의 SHA-256).
   - 순서 제안: 미리보기는 회원이 화면에서 기다리므로 발급 작업보다 먼저 줍니다. 점유 제한은 발급과 같아도 됩니다(작업기는 120초 안에 끝내거나 포기).
2. **점유 연장**: 지금의 `POST /api/worker/heartbeat {"worker","jobs":[id]}`에 미리보기 번호도 옵니다. 미리보기가 버려졌으면(회원이 편집을 고쳐 새 미리보기를 요청) `lost`에 넣어 주세요.
3. **정보**: `POST /api/worker/<id>/preview_meta` (JSON, Bearer 작업기 토큰)
   ```json
   {"sha256": "<PNG SHA-256>", "spec_sha256": "…", "png_w": 1200, "png_h": 232, "dpi": 163.87,
    "page_mm": [186.0, 36.0], "out_trim_mm": [180.0, 30.0], "trim_px": [19.4, 19.3, 1180.6, 212.7],
    "fields": {"텍스트 1": {"box_px": [x0,y0,x1,y1], "box_mm": [x0,y0,x1,y1]}},
    "overlaps": [{"name": "텍스트 1", "reason": "overflow|overlap|safe_margin|missing_glyph|unsupported", "detail": "…",
                  "box_px": […], "box_mm": […], "other": "텍스트 2", "other_box_px": […], "other_box_mm": […], "pct": 12.3}],
    "blocking": ["글자 넘침: …"], "warnings": ["…"], "render_version": "2026.12.4", "seconds": 0.7}
   ```
   로컬 경로는 들어 있지 않습니다(작업기가 `public_error`로 지움). 응답: 200 성공 / 409 점유를 잃었거나 버려진 미리보기(작업기는 멈추고 아무것도 더 올리지 않음) /
   404·405·501 지원 안 함(작업기가 영구 실패 보고) / 400·411·413 거절(영구 실패) / 5xx 일시적(작업기가 즉시 1번 다시).
4. **그림**: `PUT /api/worker/<id>/preview` 본문 PNG, `Content-Type: image/png`, `Content-Length`, `X-Content-SHA256`(3번의 sha256과 같음).
   서버는 흘려 받으며 해시·PNG 머리(`\x89PNG\r\n\x1a\n`)·크기(작업기 상한 20MB, 보통 1MB 미만)를 확인한 뒤 미리보기를 "ready"로. 응답 코드는 3번과 같음.
5. **실패**: 지금의 `POST /api/worker/<id>/fail {"error": "미리보기 실패: …", "hold": false}`. 미리보기 실패에는 hold를 쓰지 않습니다.
6. 서버가 할 일(작업기와 무관, D30): 발급 한도(D23)에 세지 않고 하루 50회 별도 제한, PNG는 짧게 보관(PDF는 없음), 회원 조회 API(정보 + PNG),
   발급 요청에 미리보기 번호와 두 체크(D30 2번)를 받고 **발급 명세의 spec_hash가 그 미리보기의 spec_sha256과 같을 때만** 접수,
   미리보기가 생긴 뒤 `DS_OVERLAP_ACTION=warn`으로 전환(작업기 쪽 환경 파일).

## 설정 변경
| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `DS_PDFX` | `x1a` | 값 추가: `auto`. x1a / x4 / auto / none |
| `DS_PDF_COMPAT` | `1.3` | 이제 x1a에서만 씀(x4·auto는 코드가 1.6/1.3) |
| `DS_FLATTEN_PPI_SMALL` / `DS_FLATTEN_SMALL_MM` | `1200` / `300` | D26 3번 소형 평탄화 해상도(0mm면 끔) |
| `DS_ICC_SHA256` | 없음 | D29 ICC 해시(운영 필수) |
| `DS_ICC_DEV` | `0` | D29 개발·시험 전용(고정 없음·Ghostscript 프로파일·DS_ALLOW_NO_ICC 허용) |
| `DS_PREVIEW_MAX_PX` / `DS_PREVIEW_WATERMARK` | `1200` / `DS 미리보기` | A40 미리보기 PNG |
| `DS_WORKER_CRASH_MAX` | `2` | 작업기: 결과 없이 죽은 렌더가 이만큼이면 보류 |
| `DS_WORKER_PREVIEW_TIMEOUT` / `DS_WORKER_PREVIEW_RETRIES` | `120` / `1` | 작업기: 미리보기 제한 시간, 즉시 재시도 횟수 |

- 카탈로그(로컬) 새 키: `text_align`, `text_fields`, `template`, (선택) `pdfx`. 공개본(승인제일 때만) 새 키: `template`, `text_fields`.
- meta 새 키: `pdfx_setting`, `pdfx_mode`, `pdfx_why`, `pdf_version`, `transparency`, `vector_kept`, `icc_sha256`, `icc_pinned`, `icc_profile`. 검사 항목 새로: `평탄화 해상도`.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. **`tools/tests/test_integration_flow.py`의 `worker_env()`**: 복사하는 환경변수 목록에 `'DS_ICC_DEV'`를 더해야 합니다
   (`k in ('DS_ICC', 'DS_ICC_DEV', 'DS_ALLOW_NO_ICC')`). 지금은 작업기가 "Ghostscript 기본(시험용) 프로파일" 이유로 시작을 거부해 이 시험이 실패합니다. 한 줄 수정.
2. `tools/ds_queue.py`: 위 미리보기 계약, `ds_spec.spec_hash` 사용, 공개 카탈로그의 `template`(pending이면 편집기 "준비 중")·`text_fields`를 템플릿 API로 전달.
   접수 검증은 이미 `ds_spec.validate`를 쓰므로 칸별 글자 수 한도는 저절로 걸립니다. heartbeat가 미리보기 번호를 받도록.
3. `ds-editor/`: 발급 창의 미리보기 표시(박스 좌표 `box_px`/`trim_px`), 체크 두 개(D30), `text_fields.max_chars`로 입력 제한, `template == "pending"`이면 준비 중.
4. `tools/README.md`, `docs/TODO.md`(진행자): 위 설정 표, `ds_editable.py` 사용법, `render_job.py --preview`, A37~A40 상태.
5. DECISIONS(Fable): D29의 "운영 필수"를 "DS_ICC_DEV가 없으면 필수"로 구현했습니다. 시험 프로파일 판별을 경로·설명(Artifex)으로 한 것도 결정 대상.

## 남은 것
- D26 2번 auto 전환 조건(투명도 유지 경로를 실제 샘플로 화면 비교 + Acrobat 프리플라이트 + 인쇄소 확인)은 하지 않았습니다. 기본은 x1a 그대로.
- X-4의 투명 그룹 색공간(/Group /CS) 검사는 넣지 않았습니다(검사기가 그룹 색공간을 보지 않음).
- D27 구현 지시(`validate()`의 10,000mm → `page_max_mm`)는 이번 담당 목록에 없어 하지 않았습니다(`size_max_long_mm` 그대로 10000).
- D29 6번 `DS_ICC_EMBED`(프로파일 이름만 적기)는 하지 않았습니다.
- 편집 칸 지정은 CLI·JSON·CSV뿐이고 화면(편집기 안 운영자 모드)은 없습니다. 템플릿마다 시험 미리보기는 `preview` 명령으로 봅니다.
- 미리보기의 PSD 경로는 발급과 같이 원본 해상도로 합성합니다(저비용 축소 경로를 따로 만들지 않음 — 같은 경로 원칙). 큰 PSD는 미리보기도 수십 초 걸릴 수 있습니다(측정 안 함).

## 가정
- D26 표의 "실사 출력" 판정은 **출력 재단 크기 긴 변**(크기 선택 배율 반영) ≥ `DS_LARGE_LONG_MM`. x4 설정은 PSD도 유지(표의 auto 규칙은 auto에만).
- 평탄화 해상도 부족을 실사·일반 모두 hold로 둠(D26은 실사 행에만 적음. 1200/600ppi에서는 사실상 실사에서만 걸림).
- 시험 프로파일 판별: Ghostscript ICC 폴더 안이거나 설명이 "Artifex"로 시작(작업기는 파일 안 "Artifex" 글자).
- 승인되지 않은 상품은 그림 칸도 닫음(D31 "템플릿 모드로 열리지 않음").
- 비정상 종료 2회에 보류, 미리보기 즉시 재시도 1회, 미리보기 제한 120초는 추측.
- PSD 원본 정렬(EngineData Justification 0 왼쪽/1 오른쪽/2 가운데)은 `add` 명령에서만 읽고 실제 파일로 확인하지 않았습니다. PSD는 지정이 없으면 지금처럼 가운데 고정점.

## 확인하지 못한 것
- 실제 운영 ICC(Japan Color 2001 Coated)로의 해시 고정·변환(파일 없음). systemd 아래에서 커널 OOM으로 죽는 실제 경우(스텁의 SIGKILL로만 시험).
- 실제 대기열 서버와의 미리보기 연동(서버 API 없음 — 가짜 서버로만).
- 투명도 유지(1.6) PDF를 인쇄소·Acrobat이 받는지.

## 실행 기록
(아래 "전체 시험" 줄은 마지막 실행 결과)
- 전체 `PYTHONDONTWRITEBYTECODE=1 DS_CHROMIUM=/opt/pw-browsers/chromium python3 -m pytest -q -p no:cacheprovider tools/tests`
  → **777 통과, 6 실패, 2 건너뜀**(10분 15초).
  - 실패 1: `test_integration_flow.py`(제 변경 때문: 작업기 환경에 `DS_ICC_DEV`가 복사되지 않음). 위 "다른 파일" 1번의 한 줄을 넣은 사본으로 돌리면 **통과**(28초, 사본은 지움).
  - 실패 5: `test_editor_*`(편집기 담당이 동시에 `ds-editor/`를 고치던 중). 편집기 시험만 다시 돌리면 **48개 모두 통과**.
- 제 담당 시험만: render·spec·config·catalog·worker·batch·editable 시험 전부 통과(새 시험 47개 포함). 작업 전 기준선은 317 통과.
- 실제 샘플 측정은 위 A37·A40 표(로컬 확인만, 샘플은 저장소에 넣지 않음).
