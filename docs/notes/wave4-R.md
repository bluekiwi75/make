# wave4-R: render_psd 결함(A21 남은 것), AI 글자 겹침·색·정렬(R1 남은 것·R4·R5), A33·A34·A35 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. **인쇄소 사양은 모릅니다.** 아래 기준 숫자는
PLAN·DECISIONS의 잠정 값 또는 제 추측이며 모두 설정(`tools/ds_config.py`)으로 뺐습니다. "인쇄 적합" 판정이 아닙니다.

바꾼 파일: `tools/render_job.py`, `tools/ai_to_ds.py`, `tools/ds_spec.py`, `tools/ds_config.py`, `tools/ds_batch.py`, `tools/make_catalog.py`,
`tools/tests/make_fixtures.py`, `tools/tests/test_render_pdfx.py`(단언 1개), `tools/tests/test_render_text.py`(시험 1개),
새 시험 `test_render_psd_image.py`(6), `test_render_ai_layout.py`(9), `test_render_psd_cmyk.py`(4), `test_render_psd_effects.py`(6),
`test_render_big_psd.py`(1 + 선택 1), `test_catalog_render.py`(4).
PLAN은 시험 파일을 `test_psd_cmyk.py`·`test_big_psd.py`로 적었으나 파일 소유 규칙에 맞춰 `test_render_` 이름으로 만들었습니다.

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| render_psd ① 교체 그림 유효 해상도 | 완료 | `test_render_psd_image.py::test_low_res_member_image_holds` (20×15px → 30ppi, hold, "교체 그림 \"photo\"") |
| render_psd ② 칸 화소로 줄여 해상도 버림 | 완료 | `test_member_image_keeps_resolution`(800px 그대로), `_capped`, `_cover_crop_and_size_scale` |
| render_psd ③ CMYK JPEG를 RGB로 | 완료(아예 RGB를 거치지 않음) | `test_render_psd_cmyk.py::test_member_cmyk_jpeg_not_converted_to_rgb` (CMYK·RGB PSD 둘 다 C≥98%, M·Y·K≤2%) |
| ds_spec 화소 경고·긴 변 | 완료 | `test_bomb_warning_range_is_error_without_warning`, `test_long_side_limit` |
| AI 글자 겹침(원인 + 검사) | 완료 | `test_render_ai_layout.py::test_neighbor_text_does_not_move`, `test_overlap_policy`, `test_render_text.py::test_ai_newline_draws_two_lines` |
| AI RGB 글자 색(rg) | 완료(읽어서 ICC로 CMYK, 못 읽는 색은 hold) | `test_rgb_text_color_is_read`, `test_unreadable_text_color_refused` |
| R4 정렬·회전 | 부분(아래) | `test_alignment_from_private_data`(왼·가운데·오른), `test_alignment_unknown_warns`, `test_rotated_text_follows_matrix` |
| A33 CMYK PSD 값 보존 | 완료(글자 처리 포함) | `test_render_psd_cmyk.py` 4개 |
| A34 대형 PSD | 완료(측정·개선·명확한 실패) | `test_render_big_psd.py` (+ `DS_BIG_PSD_TEST=1`) |
| A35 효과·마스크·스마트 오브젝트 방침 | 완료(렌더 + ds_batch 판정 + 카탈로그) | `test_render_psd_effects.py` 6개, `test_catalog_render.py` 4개 |

### 1. render_psd 결함 (A21 남은 기준)
- 회원 그림은 칸(레이어 사각형)을 덮도록 **원본 화소에서** 가운데를 잘라, 그 해상도 그대로 별도 PDF 그림으로 넣습니다(예전: 칸의 화소 수로 `resize`).
  재단 크기 기준 `DS_PSD_IMAGE_MAX_PPI`(1200)를 넘을 때만 줄입니다.
- 교체 그림 유효 ppi = 자른 그림 화소 ÷ 칸 인치 ÷ 크기 배율. PSD 유효 ppi와 그림들 중 **최솟값**이 `유효 해상도` 항목(warn/hold 기준 그대로)과
  `meta.psd_eff_ppi`에 들어가고, 원인이 그림이면 설명에 `교체 그림 "이름"`이 붙습니다. 그림별 값은 `meta.image_eff_ppi`.
- CMYK 그림은 RGB를 거치지 않고 DeviceCMYK 그대로(그림에 든 ICC는 쓰지 않음 → 경고). RGB 그림은 그림에 ICC가 있으면 그것을 원본 프로파일로 써서 설정 ICC로 변환.
- `ds_spec.open_image_safely()`(새): Pillow 화소 폭탄 **경고 구간도 오류**, 화소 수·**긴 변(`DS_IMAGE_MAX_SIDE`, 10000)**·여러 장(APNG·MPO) 거부.
  `check_image_file`과 render_psd가 같이 씁니다. 시험 출력의 `DecompressionBombWarning` 한 줄은 이제 나오지 않습니다.

### 2. AI 글자 (wave2-R 남은 문제)
- **겹침의 원인(확인함)**: 바꿀 글자를 `3 Tr`(보이지 않게)로 숨겼는데, **Ghostscript 10.02.1이 보이지 않는 글자의 이동 거리를 빼먹습니다.**
  실제 샘플에서 "텍스트 2"(커피한잔의 여유) 바로 뒤의 "COFFEE CAFE"는 같은 BT 안에서 현재 위치로 이어 그려지므로(Td 없음), 그 거리만큼
  왼쪽으로 당겨져 새 글자와 겹쳤습니다. poppler로 그리면 제자리(그림으로 비교 확인). 합성 시험에서 옛 코드: 옆 글자 169.4pt → 50.6pt로 이동.
- 고침: `ai_to_ds`가 세그먼트마다 이동 거리(글자 폭×Tf×Tz + Tc×Tz − TJ 숫자)를 계산해 `info.seg_tj`로 주고, render_ai는 숨길 글자를
  **같은 거리만 옮기는 `[-n] TJ`**로 바꿉니다(모든 PDF 해석기에서 같음). 실제 샘플에서 같은 글자로 바꿨을 때 원본과 다른 화소 **3.2%(옛 4.8%) → 0.06%**.
- 겹침 검사 `글자 겹침`(Fable D30대로): 바꾼 글자의 새 상자(글자 행렬·정렬·줄 수 반영, 앞뒤 공백 제외)를 다른 글자 상자(바꾸지 않은 글자는 원래
  글자별 상자, 바꾼 글자는 새 상자)와 비교해 **편집 때문에 늘어난 겹침 면적**(원본에서 이미 겹친 만큼 뺌)과 **재단선 안쪽 안전 여백(`DS_SAFE_MARGIN_MM`, 2mm) 밖으로
  새로 나간 면적**이 새 상자 면적의 `DS_OVERLAP_MIN_PCT`(5%)를 넘으면 `DS_OVERLAP_ACTION`: **hold(기본, D30: 미리보기 화면 전)** / warn / off.
  상자는 `meta.text_boxes`에 남깁니다. 그림·도형과의 겹침은 보지 않습니다(D30).
  실제 샘플: 같은 글자·더 짧은 글자 → ok, 긴 글자("아주 맛있는 커피 한잔의 여유") → `글자 넘침` fail로 hold(겹침은 늘어난 면적 5% 미만이라 ok).
- 새 글자는 원래 글자 행렬(크기·가로 배율 95% 등·회전)과 자간(Tc)을 그대로 씁니다(예전: 세로 크기만, 가로 배율·자간·회전 무시). 폭 비교도 원래 **잉크 폭**(뒤 공백 제외)으로.
- 글자 색: pdfplumber 글자의 실제 채우기 색·색공간(BT 밖에서 정한 색, `rg`, `sc/scn` 포함)을 씁니다(`color_kind`: gray/rgb/cmyk). 회색·RGB·CMYK와 성분 수가 맞는
  ICC 기반·Cal만 읽습니다. 별색·DeviceN·패턴·Lab·인덱스, 한 덩어리 안에서 색이 바뀜, 경로 위 글자, 글자마다 크기·회전이 다른 경우는 레이어에 `edit_block`(사유)이 붙습니다.
- **D31(Fable) 1차 기본값을 따랐습니다**: RGB 글자(`DS_AI_RGB_TEXT=exclude`)와 회전·기울임 글자(`DS_AI_ROTATED_TEXT=exclude`)도 편집 불가로 봅니다.
  판정은 `ds_spec.text_edit_block()` 한 곳 → 카탈로그는 편집 가능 목록에서 빼고(issues "글자 편집 불가"), 렌더는 편집이 오면 `글자 편집 가능` fail(hold, "지원하지 않는 글자 속성").
  `convert`/`allow`로 바꾸면 RGB는 설정 ICC로 CMYK(순검정은 K 단독), 회전 글자는 글자 행렬대로 그립니다(둘 다 구현·시험함).
- R4 정렬: 일러스트레이터 자체 데이터(PieceInfo의 AIPrivateData)의 **옛 글자 형식(`To … TO`, 정렬 `Ta`)**을 읽어, 글자 내용(EUC-KR 등 글꼴 이름의 인코딩)을
  이어 붙여 PDF 글자 묶음과 맞춥니다. 실제 샘플 677252W.ai(CS5): 글자 5묶음 모두 정렬 읽음(왼쪽, 점 글자), 한글 내용 일치.
  가운데·오른쪽이면 원래 잉크 범위의 가운데·오른쪽 끝에 맞춰 그립니다. 회전은 글자 행렬로 따릅니다(allow일 때).
  D31의 "운영자가 칸마다 정렬 지정"을 받을 자리: 렌더 명세 `source.text_align: {"텍스트 2": "center"}`가 있으면 자체 데이터보다 우선(시험 있음). 지정 도구는 없습니다.
  **못 읽는 것**: AI CS 이후의 새 글자 형식(AI11 TextDocument), AI CC의 압축 자체 데이터(`%AI12_CompressedData`만 zlib으로 시도, 실제 파일로 확인 못 함),
  자체 데이터가 없는 PDF. 이때 `align: null`, `align_src`가 "없음"/"찾지 못함" → 렌더는 왼쪽 정렬 + 경고 "정렬 미확인", 카탈로그는 `align_unknown`
  목록과 issues "정렬 미확인", `DS_UNALIGNED_TEXT=exclude`면 편집 가능 목록에서 뺌(기본 keep).
- 실태 조사 보고서에 표 추가: "AI 글자 정렬·편집 가능", "PSD 렌더 판정", "PSD 반영 못 하는 요소". AI `meta`에 `text_align_known/unknown`, `text_blocked`, `text_rotated`.

### 3. A33 CMYK PSD
- PSD 그림 레이어는 이제 **Chromium 대신 numpy로 직접 합성**합니다(RGB·CMYK 공통, 일반 혼합 + 불투명도·칠 불투명도 + 래스터 마스크, 행 묶음 단위).
  CMYK PSD는 CMYK 값 그대로 DeviceCMYK 그림으로, RGB PSD는 설정 ICC로 CMYK로 바꿔 넣습니다(같은 ICC·같은 의도라 RGB 결과는 이전과 같은 변환).
- 글자: RGB PSD는 예전처럼 모든 글자 레이어를 Chromium으로. CMYK PSD는 **바꾸지 않은 글자 레이어는 저장된 화소 그대로**(원래 CMYK 값),
  바꾼 글자만 Chromium으로 그리고 색은 "저장된 글자 화소 중 가장 많은 색"(CMYK)을 임시 RGB 값에 묶어 ColorPrep가 그 CMYK로 바꿉니다.
  레이어 순서는 지킵니다(그림 묶음 → 글자 쪽 → 그림 묶음 … 순서로 겹침, 글자 쪽은 Chromium 한 번에 여러 쪽).
- 측정: C100 레이어 영역 **C 100%, M·Y·K 0%**(기준 C≥98, 나머지≤2), 바꾸지 않은 글자 M100 그대로, 바꾼 글자 M100. **옛 코드는 CMYK PSD를 아예 렌더하지 못했습니다**
  (`cannot write mode CMYK as PNG`로 fail, 같은 합성 파일로 확인).
- 한계: 바꾼 CMYK 글자의 색이 그라데이션·여러 색이면 가장 많은 한 색만 씁니다. CMYK PSD 글자의 EngineData 색 값 형식은 실제 파일로 확인하지 못해 쓰지 않습니다.

### 4. A34 대형 PSD (측정은 `tools/tests/memmeasure` 대신 스크래치 스크립트로 과정 나무 RSS 합을 0.1초마다)
| 파일 | 옛 코드 | 새 코드 |
|---|---|---|
| 235MB 합성 PSD(8000×6000, 레이어 3, 도련 3mm) | 81.4초, 최대 2,459MB, PDF 113MB, 그림 27조각, `logo` 마스크 무시 | **27.6초, 최대 1,482MB**, PDF 100MB, 그림 1장(9번 배치), 마스크 반영 |
| 15,000×10,000·레이어 30(2.4GB 무압축 합성, 도련 3mm) | 163.9초, 최대 4,997MB(옛 코드는 메모리 상한 12GB로 실행) | **34.1초, 최대 3,979MB** |
- 무엇을 했나: ① Chromium 대신 numpy 직접 합성(행 512줄 단위, `DS_PSD_STRIP_ROWS`), 그림은 PDF로 바로 쓰며 RGB→CMYK·압축을 행 단위로(전체 사본 없음).
  ② 이미 최종 형식(CMYK 8비트 Flate, SMask 없음)이고 `DS_GS_IMAGE_BYPASS_PX`(400만 화소) 이상인 그림은 **Ghostscript에 넣지 않고** 작은 대역 그림으로
  바꿔 변환한 뒤 원래 데이터를 되돌립니다(Ghostscript가 풀고 다시 압축하던 43초가 0.4초). 대역을 정확히 하나씩 찾지 못하면 원래 방식으로 다시 하고 경고.
  결과 그림은 Ghostscript 경로와 화소 단위로 같음(40dpi 전체 비교 차이 0). 투명도 평탄화가 필요한 쪽은 원래 방식.
  ③ 메모리 상한에 걸리면 `MemoryError: 메모리 부족(렌더 메모리 상한 …MB에 걸림): …`이 meta·결과 JSON에 남고 `retryable: true`. Ghostscript가 메모리로 죽어도
  (신호 9·6, VMerror 등) 같은 사유. **발견**: 상한 아래에서 numpy(OpenBLAS)를 처음 불러오면 오류 없이 과정이 끝나 결과 JSON도 남지 않았음 → 상한 전에 미리 불러오고
  `OPENBLAS_NUM_THREADS=1`.
- 남은 시간은 자동 검사(잉크 총량·검정 글자 측정용 Ghostscript 렌더 2번, 큰 그림을 매번 풂) 약 16초가 대부분입니다(아래 "남은 것").
- `meta.timings`(새): 단계별 누적 초(compose, pdf, colors, layout, ghostscript, finalize, preflight).
- PLAN의 "15,000×10,000 레이어 30" 합성 파일은 `make_fixtures.make_big_psd()`가 직접 PSD를 씁니다(psd-tools로 저장하면 합성 그림을 원래 크기 float로 다시 만들다
  이 16GB 장비에서 죽었습니다). `DS_BIG_PSD_TEST=1 python3 -m pytest tools/tests/test_render_big_psd.py -s` (기존 파일은 `DS_BIG_PSD_PATH`).

### 5. A35 효과·마스크·스마트 오브젝트
- 반영하는 것: 일반 혼합, 불투명도·칠 불투명도, **래스터 마스크(새로 반영, 예전엔 무시하고 ready)**, 스마트 오브젝트(저장된 화소), 글자의 바깥 선·바깥 광선(CSS 근사).
- 반영 못 하는 것(`render_job.psd_support`): 그 밖의 레이어 효과, 클리핑, 표준 외 혼합 모드, 벡터 마스크, 마스크 흐림·농도, 조정·채우기 레이어, 화소 없는 셰이프,
  그룹 불투명도·마스크·효과·혼합. 하나라도 있으면 `psd_diff`가 이 렌더러 방식의 화소 합성(글자는 저장된 화소)과 PSD에 저장된 합성 그림을 긴 변 1000화소로 줄여
  비교(채널 차이 24 초과 = 다른 화소). 다른 화소가 `DS_PSD_DIFF_MAX_PCT`(2%) 이하면 레이어대로 + `PSD 지원 요소` warn, 넘으면 **편집이 있으면 hold**(사유: 요소 목록 + 차이 %),
  **편집이 없으면 저장된 합성 그림을 그대로**(`psd_render: "flat"`, 경고). 합성 그림이 없으면(호환성 최대화 꺼짐) 편집 있으면 hold, 없으면 fail.
- `ds_batch run`이 PSD마다 같은 판정을 `meta.psd_render/psd_render_why/psd_issues/psd_diff_pct`로 남기고, `make_catalog`가
  flat → `render: "flat"`(로컬 catalog.json에만) + 편집 가능 목록 비움 + issues "합성 그림만 사용"(판정 근거), disabled(지원 안 하는 색 모드·합성 그림 없음·판정 실패)
  → 카탈로그에서 빼고 issues "자동 렌더 불가". 공개본 키는 그대로 6개.
- PLAN의 `flat+text`(합성 그림 위에 바꾼 글자만)는 **하지 않았습니다**: 저장된 합성 그림에 원래 글자가 이미 들어 있어 새 글자를 얹으면 두 글자가 겹칩니다.
  그래서 flat은 편집 없는 발급(크기·도련)만 받습니다.
- 실제 샘플 30004063_2.psd: 글자 2개에 BevelEmboss → 차이 8.49% → 편집 없으면 flat(ready, 1.3초), "summer"를 바꾸면 hold. 예전에는 효과를 빼고 ready였습니다.
  (비교 합성에는 CSS로 흉내 내는 바깥 선·광선도 빠져 있어 차이가 실제보다 크게 나올 수 있습니다 — 보수적.)

## 설정 변경 (`tools/ds_config.py`, RENDER_VERSION 2026.12.2 → 2026.12.3)
| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `DS_OVERLAP_ACTION` | `hold` | D30 글자 겹침: hold / warn / off |
| `DS_OVERLAP_MIN_PCT` / `DS_SAFE_MARGIN_MM` | `5.0` / `2.0` | D30 기준(늘어난 겹침 면적 %), 안전 여백 |
| `DS_AI_RGB_TEXT` / `DS_AI_ROTATED_TEXT` | `exclude` / `exclude` | D31 1차: RGB·회전 글자 편집 제외(convert / allow로 켬) |
| `DS_UNALIGNED_TEXT` | `keep` | 정렬 미확인 AI 글자: keep(왼쪽 정렬 + 경고) / exclude(카탈로그 편집 목록에서 뺌) |
| `DS_PSD_DIFF_MAX_PCT` / `DS_PSD_DIFF_TOL` / `DS_PSD_CHECK_PX` | `2.0` / `24` / `1000` | A35 비교 기준(PLAN의 2%), 화소 차이, 비교 크기 |
| `DS_PSD_STRIP_ROWS` | `512` | 직접 합성 행 묶음 |
| `DS_PSD_IMAGE_MAX_PPI` | `1200` | 회원 그림을 이 ppi(재단 크기 기준)까지만 줄임 |
| `DS_GS_IMAGE_BYPASS_PX` | `4000000` | 이 화소 이상 최종 형식 CMYK 그림은 Ghostscript 밖에서(0=끔) |
| `DS_IMAGE_MAX_SIDE` | `10000` | 회원 그림 긴 변(웹서버·작업기와 같은 이름·값, 이제 ds_config에도) |
- 렌더는 `OPENBLAS_NUM_THREADS=1`을 기본으로 둡니다(없을 때만). Ghostscript에 `-dMaxInlineImageSize=0` 추가.
- meta 새 키: `image_eff_ppi`, `psd_mode`, `psd_render`, `psd_issues`, `psd_diff_pct`, `timings`, `text_boxes`(AI 바꾼 글자 상자).
  검사 항목 새로: `PSD 지원 요소`(PSD 모두), `글자 겹침`, `글자 편집 가능`(AI 편집 시).
- 작업 명세 `source.render`(`layers`/`flat`/`disabled`)를 받습니다(카탈로그 판정 전달용, 선택).

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `tools/ds_worker.py`: 카탈로그 항목의 `render`(PSD)와, 생기면 칸별 정렬을 렌더 명세 `source`로 넘길 것
   (예: `{'type': t, 'path': p, 'render': entry.get('render', 'layers'), 'text_align': entry.get('text_align', {})}`).
   넘기지 않아도 render_job이 스스로 판정하지만 PSD를 한 번 더 비교합니다.
2. `tools/ds_worker.py`: render_job이 결과 JSON 없이 끝나면(커널 OOM·systemd MemoryMax로 SIGKILL) "렌더 과정 비정상 종료(메모리 부족 가능)"로 기록할 것.
   render_job 안에서 잡을 수 있는 메모리 부족은 이제 모두 "메모리 부족"으로 남지만, 바깥에서 죽이는 것은 잡을 수 없습니다.
3. 편집기(`ds-editor/`)·대기열: 카탈로그 편집 가능 목록이 줄 수 있습니다(색 미확인·경로 글자, flat PSD). 회원 화면 문구는 없음.
4. `docs/DECISIONS.md`·PLAN(Fable): D30·D31을 따랐습니다. 남은 결정: 정렬 미확인 기본값(keep), PSD flat(편집 없는 발급만)·flat+text 미채택,
   D31 "편집 칸 지정 도구"(PLAN 항목 없음)가 `source.text_align`과 카탈로그 `align_unknown`을 쓰도록. D30의 미리보기 화면은 하지 않았습니다.
5. `tools/README.md`, `docs/TODO.md`(진행자): 위 설정 표·meta 키·검사 항목, A33~A35 완료, "Ghostscript의 Tr 3 이동 거리 누락" 사실.

## 남은 것
- 자동 검사의 Ghostscript 렌더 2번(잉크 총량, 검정 글자)이 큰 그림을 매번 풀어 대형 PSD 시간의 절반 이상(235MB: 16초). 큰 그림의 잉크 총량을 합성 배열에서 직접 재고
  검정 글자는 대역 그림 판으로 재는 방법이 있으나 하지 않았습니다.
- AI 새 글자 형식(AI11 TextDocument)·압축 자체 데이터의 정렬 읽기: 실제 파일이 없어 만들지 않았습니다. 5만 개 중 몇 %가 옛 형식인지는 `ds_batch report`의
  "AI 글자 정렬·편집 가능" 표로 알 수 있습니다. 양쪽 정렬(justify)은 왼쪽으로 그립니다.
- 글자 상자는 글꼴 설명의 내림값 + 글자 크기로 만든 사각형이라 실제 글리프 모양보다 큽니다(바짝 붙은 두 줄에서 거짓 겹침 가능 → 허용 폭 설정).
- 줄바꿈한 둘째 줄이 아래 글자와 겹치면 이제 hold입니다(합성 AI에서 실제로 겹침). 줄 간격은 여전히 120% 고정.
- PSD 바꾼 글자에 대한 겹침 검사는 하지 않았습니다(요청 범위 밖).

## 가정
- 정렬 연산자 `Ta`의 값(0 왼쪽, 1 가운데, 2 오른쪽, 3·4 양쪽)과 글자 객체 종류 `To`(0 점, 1 영역, 2 경로), 글자 속성이 다음 글자 객체로 이어진다는 것은
  옛 AI 파일 형식에 대한 제 기억이며, 실제 샘플 1개(모두 왼쪽)로만 확인했습니다. 가운데·오른쪽은 합성 파일로만 시험했습니다.
- `글자 겹침` 기준(hold, 5%, 2mm)은 D30 값, A35 기준 2%는 PLAN 값, 채널 차이 24, 회원 그림 1200ppi 상한, 큰 그림 400만 화소 기준은 추측입니다.
- 글자 상자 = 글자 폭 × (글꼴 내림값부터 글자 크기만큼). 실제 글리프 모양보다 커서 겹침이 실제보다 크게 잡힐 수 있습니다.
- CMYK PSD의 바꾼 글자 색 = 저장된 글자 화소 중 가장 많은 색.

## 확인하지 못한 것
- 실제 CMYK PSD·실제 효과 많은 PSD로의 결과(합성 파일과 실제 샘플 RGB PSD 1개뿐), Japan Color ICC로의 변환.
- AI CS6 이후·CC 파일의 자체 데이터 형식(정렬 미확인으로 처리됨), 세로쓰기 글자.
- Ghostscript 다른 판에서 Tr 3 동작(새 방식은 Tr 3을 쓰지 않으므로 판과 무관하게 같아야 함).

## 실행 기록
- 전체 `PYTHONDONTWRITEBYTECODE=1 DS_CHROMIUM=/opt/pw-browsers/chromium-1243/chrome-linux64/chrome python3 -m pytest -q -p no:cacheprovider tools/tests`
  → **718 통과, 1 실패, 2 건너뜀**(8분 51초). 실패 1개는 `test_worker_assets.py::test_lost_during_upload_aborts_stream`(작업기 담당 파일, 다른 담당의 시험이 동시에 돌던
  부하에서 시간 의존 시험이 흔들림). 혼자 3번 돌리면 3번 통과. 건너뜀: 대형 PSD(선택), root 권한 시험(작업기).
- 제 담당 새 시험 30개(+선택 1) 모두 통과. 기존 시험 단언을 바꾼 것 3개: `test_render_pdfx.py`(RGB 그림 개수 단언 → 0, RGB 글자 시험에 `DS_AI_RGB_TEXT=convert`),
  `test_render_text.py`(줄바꿈 둘째 줄이 실제로 아래 글자와 겹쳐 hold, warn 설정이면 ready).
- 측정: 스크래치의 과정 나무 RSS 합 측정 스크립트(0.1초 간격). 옛 코드는 같은 커밋 직전의 `render_job.py` 사본으로 같은 장비에서 실행.
- 실제 샘플(로컬 확인만): 677252W.ai "텍스트 2" 같은 글자 → ready, 원본과 다른 화소 0.06%(옛 3.2~4.8%). 30004063_2.psd 편집 없음 → flat ready, 편집 → hold.
