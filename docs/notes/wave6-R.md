# wave6-R: A23 글꼴 대응표(렌더 쪽), D27·D29·D26 남은 것, A31 화면-인쇄 일치 시험, A32 통합·부하 시험 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. 인쇄소 사양은 모릅니다. 아래 기준 숫자(허용 오차 등)는
PLAN의 값이거나 제 추측이며 설정·상수로 뺐습니다. 자체 검사 통과는 규격 적합 판정이 아닙니다.

바꾼 파일: `tools/render_job.py`, `tools/ds_config.py`(RENDER_VERSION 2026.12.4 → 2026.12.5), `tools/ds_spec.py`, `tools/ds_batch.py`,
**새** `tools/loadtest.py`, `pytest.ini`(slow 표식), 시험 수정 `tools/tests/test_spec_validate.py`(1개), `test_render_size.py`(1개),
**새 시험** `tools/tests/test_render_fonts.py`(42), `test_render_wave6.py`(14), `test_consistency_screen_print.py`(9: 통과 6, 알려진 불일치 3),
`test_load_queue.py`(3, 기본 실행 제외).

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| A23 렌더가 `ds-editor/fonts.json`(v2)만 읽음(`FONT_MAP`·`FALLBACK`·`BOLD_RE` 없앰) | 완료 | `test_render_fonts.py::test_render_code_has_no_font_patterns`, `test_render_matches_editor_reference`(26개 이름, `ref_map()`과 항목·굵기·대체 여부·TTF 같음) |
| 예전 표와의 차이 2가지(UltraLight 굵게 아님, 띄어 쓴 이름) | 완료 | `test_known_differences_from_old_table` |
| 대응표 없음·형식 오류 → 분명한 오류 | 완료 | `test_bad_table_is_clear_error`(7가지), `test_missing_or_broken_table`, `test_render_fails_clearly_without_table` |
| fc-list에 없는 서버 글꼴 → 대체 + 경고 + meta | 완료 | `test_psd_font_not_installed_uses_fallback`, `test_ai_unknown_and_no_ttf_font_substituted_in_meta` |
| 라이선스 미확인 글꼴 표시(meta) | 완료 | `test_render_uses_configured_table_and_meta` |
| 점검 명령 `ds_config.py --check-fonts` | 완료 | `test_check_fonts_command` |
| 템플릿 JSON `font_substituted` | 완료 | `test_template_json_gets_font_substituted` |
| A23 글자 폭 2% 기준(편집기 화면 vs 렌더) | 부분(나눔바른고딕 실패, 아래) | `test_consistency_screen_print.py::test_text_width_per_font` |
| D27 크기 한도 5,000mm 정리 | 완료 | `test_render_wave6.py::test_size_limit_is_one_page`, `test_validate_agrees_with_render_size_scale` |
| D29 6번 `DS_ICC_EMBED` | 완료 | `test_icc_embed_default_and_off`, `test_icc_embed_preflight_mismatch` |
| D26 x4 투명 그룹 색공간 검사 | 완료 | `test_x4_transparency_group_colorspace`(8가지), `test_x4_render_reports_group_check` |
| A31 화면-인쇄 일치 회귀 시험(수치 기준) | 완료(PSD 2사례는 알려진 불일치로 표시) | `test_consistency_screen_print.py` |
| A32 부하 도구 + 시험 | 완료(혼란 프록시·끊김 시험은 안 함) | `tools/loadtest.py`, `test_load_queue.py`(`-m slow`) |

### 1. A23 글꼴 대응표 (렌더 쪽)
- 규칙은 wave5-E의 v2 형식 그대로(`ds_config.map_font` = 편집기 `mapFont` = `ref_map`). 인쇄 경로는 `server`가 있는 항목만 봄.
- 대응표 경로: 설정 `DS_FONTS_JSON`, 기본 저장소의 `ds-editor/fonts.json`. 검사: version 2, id 형식·중복, 정규식, `server.regular/bold`는
  경로 문자 없는 `.ttf` 이름만(경로 넘어가기 막음), `license`·`license_checked` 필수, 대체 글꼴은 서버 글꼴 + regular·bold TTF 필수.
- AI 경로: 맞은 항목의 TTF(굵게면 bold). TTF가 없으면(노토 CJK = OTF) 대체 글꼴 TTF(`why: no_ttf`), 파일이 없으면 경고 + 대체(`not_installed`).
- PSD 경로: 맞은 항목의 `server.family`를 **fc-list에 같은 이름이 있을 때만** 씀. 없으면 대체 글꼴 + 경고(전에는 경고만 하고 Chromium이 아무 글꼴로 그림).
  굵기는 대응표의 `weight_rules`(편집기와 같음, 전에는 Black/Heavy 900·Bold 700·나머지 400). → PSD 결과가 SemiBold(600)·Light(300)·ExtraBold(900) 이름에서 바뀔 수 있어 RENDER_VERSION을 올림.
- meta 새 키: `fonts_used`([{name, source_font, font_id, family, weight, substituted, why, license, license_checked}] — 바꾼 칸만),
  `font_substituted`(대기열 다운로드 화면이 이미 읽는 키), `font_license_unchecked`(미확인 글꼴 id 목록, 회원 안내 문구에는 넣지 않음),
  `font_table_sha256`. 미리보기 결과 JSON에도 `fonts_used`·`font_substituted`·`font_license_unchecked`.
- 점검: `python3 -I tools/ds_config.py --check-fonts` → 항목마다 O/X, 없는 fc-list 이름·TTF 파일을 적고 문제가 있으면 종료 코드 1. 이 장비: 문제 0개.
- `ds_batch`(카탈로그 변환)가 layers JSON에 `font_substituted`(+ `fonts_substituted` 이름 20개까지)를 넣음. 대기열 템플릿 API가 이미 넘김.

### 2. D27 / D29 6번 / D26
- **D27**: `DS_SIZE_MAX_LONG_MM` 기본 10000 → **5000**. `ds_spec.validate`가 한 페이지 한도(`page_max_mm`, 도련·재단선 여백 포함)를 **직접** 봄
  (크기를 안 골라도 원본 + 도련이 넘으면 거부, 원본 크기를 모르는 옛 카탈로그는 가로 + 도련). 안내 문구는 D27 2번 문장("…확대 출력을 요청하세요").
  `size_scale`(렌더)도 같은 순서·문구. 접수 판정 = 렌더 판정을 30가지 조합으로 시험. `check_page_limit`은 옛 호출 호환으로 남김.
  새 함수 `ds_config.size_long_limit_mm(cfg, 여백)`, `ds_spec.page_extra_mm`.
- **D29 6번**: `DS_ICC_EMBED`(기본 1 = 지금처럼 출력 의도에 프로파일을 넣음). 0이면 `DestOutputProfile` 없이 이름만(`DS_ICC_NAME`, 등록 이름 예 `JC200103`).
  RGB→CMYK 변환·해시 고정은 그대로 설정 ICC로. 검사 '출력 의도'가 설정과 맞는지(넣기로 했는데 없음/이름만인데 들어 있음 → fail). meta `icc_embedded`, `render_profile.icc_embed`.
- **D26**: x4 검사에 **'투명 그룹 색공간'**: 페이지·Form의 투명 그룹 `/CS`가 DeviceCMYK·ICCBased(N=4)·지정 없음이 아니면 warn(DeviceRGB, ICC N=3, DeviceGray 등).
  지금 경로(합성 AI x4, 합성 PSD x4)의 결과는 ok(AI: 투명 그룹 없음, PSD: 그룹 1개 CMYK/지정 없음).
- 덤: `ds_spec.open_image_safely`가 Pillow 전체 한도(`Image.MAX_IMAGE_PIXELS`)를 바꿔 둔 채 두던 것을 되돌림(같은 과정에서 뒤에 여는 그림·시험 순서에 따라 실패하던 원인).

### 3. A31 화면-인쇄 일치 (`tools/tests/test_consistency_screen_print.py`)
- 같은 합성 템플릿(AI: `ai_to_ds.convert`, PSD: `ds_batch.work_psd` = 카탈로그 변환과 같음)을 가짜 서버(test_editor_stub)에 올리고 편집기(Playwright)로 열어
  칸에 글자를 넣은 뒤 캔버스를 미리보기와 같은 화소 크기로 그림 ↔ 같은 편집으로 `render_job.py --preview`(워터마크 끔).
- 수치 기준(기준 그림 없음): 칸 상자 차이(mm), 글자 잉크 상자 차이(mm), 글자 높이 비, 넘침 판정 일치, 겹침 판정 일치(편집기 상자에 렌더와 같은 D30 규칙), 참고로 윤곽 F1.
  허용: 위치 재단 긴 변의 1%(PLAN), 높이 비 0.9~1.1(제 추측). PSD는 렌더 상자가 레이어 사각형이라 가운데 점으로 비교.
- 측정(이 장비, Chromium + 나눔 글꼴):

| 사례 | 상자차 mm | 잉크차 mm | 높이 비 | 허용 mm | 넘침(편집기/인쇄) | 겹침(편집기/인쇄) | 윤곽 F1 | 결과 |
|---|---|---|---|---|---|---|---|---|
| AI 짧은 글자 | 1.39 | 0.90 | 1.016 | 1.8 | -/- | -/- | 0.73 | 통과 |
| AI 긴 글자(넘침) | 1.39 | 0.90 | 1.016 | 1.8 | 넘침/넘침 | -/- | 0.83 | 통과 |
| AI 겹침(옆 글자로 넘어감) | 1.20 | 0.90 | 1.019 | 1.8 | 넘침/넘침 | 겹침/겹침 | 0.88 | 통과 |
| PSD 짧은 글자 | 0.00(가운데) | 1.02 | **1.24** | 0.51 | -/- | (렌더에 PSD 겹침 검사 없음) | 0.74 | **실패(알려진 불일치)** |
| PSD 긴 글자(넘침) | 0.00(가운데) | **4.95** | **1.28** | 0.51 | 넘침/넘침 | (없음) | 0.62 | **실패(알려진 불일치)** |

  AI 상자차 1.39mm는 아래 끝 차이(편집기 글자 상자 높이 = 글자 크기 × 1.16, 렌더 상자 = 아래 내림~글자 크기)라 잉크는 0.9mm 안.
- A23 글자 폭(같은 글자 '한잔 ABC 123', 편집기 vs 렌더, 기준 2%): 나눔고딕 **0.42%**, 나눔명조 **0.43%**, 나눔바른고딕 **5.71%(실패)**.
- **통과하지 못하는 사례(고치지 않음, 목록)**:
  1. PSD 글자 크기: 편집기 `buildLayer`가 PSD 글자를 처음 열 때 원본 글자 칸(레이어 폭)에 맞춰 **최대 125%까지 키움**("글꼴이 달라 폭이 어긋나면 보정"),
     렌더(FIT_JS)는 넘칠 때 줄이기만 함 → 화면 글자가 약 24~28% 크고, 긴 글자는 잉크 위치가 4.95mm 어긋남. 시험에서 `xfail`로 표시.
  2. 나눔바른고딕: fonts.json에서 편집기 화면 글꼴이 `Nanum Gothic`(다른 글꼴)이라 폭 5.7% 차이. `xfail`.
  3. (측정 안 함) 노토 산스: 대응표 항목에 서버 TTF가 없어 AI 경로는 나눔고딕으로 인쇄되는데 편집기 템플릿 모드는 `Noto Sans KR`로 보임 — 같은 종류의 불일치.
- 편집기 화면 글꼴: 시험 환경은 외부(구글 글꼴)를 막으므로 대응표의 서버 글꼴을 **같은 이름이 같은 글꼴일 때만**(Nanum Gothic = NanumGothic) `FontFace(local(...))`로 넣음.
  TTF 파일 URL로 넣으면 Chromium 글꼴 검사기(OTS)가 fonts-nanum 파일을 거부했음(이 환경에서 확인) → local()로.
- 실행: `DS_CHROMIUM=… python3 -m pytest tools/tests/test_consistency_screen_print.py -s -rxX` (표 출력). `DS_CONSISTENCY_OUT=파일`이면 JSON, `DS_SHOTS=폴더`면 위아래 비교 그림.
  크로미움이 없으면 test_editor_stub의 `browser`가 이유와 함께 건너뜀. 시간 약 16초.

### 4. A32 통합·부하 (`tools/loadtest.py`, `tools/tests/test_load_queue.py`)
- 실제 `ds_queue.py` 하나 + 실제 `ds_worker.py` N개(가짜 렌더: 지연 `--delay`, PDF 크기 `--pdf-kb`, 미리보기 PNG) + 회원 N명 스레드
  (로그인 → [미리보기 요청·조회·PNG] → 발급 접수 → 상태 조회(poll_after_sec 따름) → 확인 화면 → 다운로드(SHA-256 대조)). 결과 JSON.
  `--real`이면 실제 `render_job.py`로 합성 AI. `--limits default`는 서버 기본 한도, `--distinct-ip`는 회원마다 다른 IP(X-Forwarded-For + DS_TRUST_PROXY=1).
- 재는 것: 접수 성공률, 요청 종류별 지연 p50/p95/최대·응답 코드, 429 비율·코드별 위치(처음 걸린 시각·회원별 요청 순번), 5xx·연결 오류, 접수→완료·다운로드 분포,
  처리량(건/분)·렌더 호출/분, 서버 RSS(0.1초 표본 시작·최대·끝), 작업 손실(접수됐는데 끝 상태 없음), 중복 렌더, 렌더 없이 완료.
- 측정(이 장비, 가짜 렌더 0.5초, 작업기 4개, 미리보기 포함, 회원마다 다른 IP, 한도 풂):

| 회원 × 건 | 시간 | 요청 | 접수 성공 | 5xx | 손실 | 중복 렌더 | 접수→완료 p50 / p95 | 미리보기 p50 / p95 | 처리량 | 서버 RSS 최대 | 응답 p95(접수/조회/다운로드) |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 20 × 2 | 12.4초 | 412 | 100% | 0 | 0 | 0 | 3.0 / 4.1초 | 2.1 / 4.1초 | 194건/분 | 42MB | 14 / 18 / 20ms |
| 50 × 2 | 30.8초 | 1414 | 100% | 0 | 0 | 0 | 10.1 / 12.2초 | 2.2 / 8.2초 | 195건/분 | 46MB | 35 / 32 / 29ms |
| 100 × 2 | 59.5초 | 4112(초당 69) | 100% | 0 | 0 | 0 | 21.3 / 28.0초 | 2.2 / 14.6초 | 202건/분 | 49MB | 48 / 55 / 15ms |

  → 서버 응답은 100명에서도 p95 55ms 안, 메모리 33→49MB. **가장 느린 구간은 렌더 대기열**(작업기 수 × 렌더 시간): 미리보기를 발급보다 먼저 주므로 발급 대기가 길어짐.
  가짜 렌더 0.5초·작업기 4개의 렌더 호출은 약 390회/분(이론 480).
- 실제 렌더(합성 AI 20건, 회원 5 × 4, 작업기 2): 10.1초, 성공 100%, 손실 0, 중복 0, 다운로드 20건 해시 일치, 접수→완료 p50 2.0초 / p95 4.0초, 118건/분, 서버 RSS 최대 37MB.
- **한도가 걸리는 지점(서버 기본값, 회원 20명이 한 IP)**: 시작 2.6초, 서버가 받은 요청 **91건 뒤 첫 429**(IP당 분당 60건 `DS_RATE_IP_PER_MIN`; 로그인·상태 조회는 따로 셈).
  전체 요청 163건 중 429가 44건(27%): 발급 접수 16건(`rate_limited`, 회원의 7번째 요청), **다운로드 확인 화면 13건·다운로드 15건**(HTML 429).
  접수 성공률 60%(24/40), 받은 24건은 모두 완료·손실 0. 즉 **사무실 하나(같은 공인 IP)에서 회원 여럿이 쓰면 분당 60건을 나눠 써서, 완료된 파일도 내려받지 못하는 회원이 생김.**
- 실행: `python3 -m pytest -m slow tools/tests/test_load_queue.py -s`(약 50초, `DS_LOAD_OUT=폴더`면 사례별 JSON). 기본 `pytest`에서는 `pytest.ini`의 `-m "not slow"`로 빠짐.

## 설정·사용법 변경
| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `DS_FONTS_JSON` | 없음(저장소 `ds-editor/fonts.json`) | A23 글꼴 대응표 경로(편집기와 같은 파일). 없거나 형식이 틀리면 렌더 실패 |
| `DS_ICC_EMBED` | `1` | D29 6번. 0이면 출력 의도에 프로파일 없이 이름만(이때 `DS_ICC_NAME`에 등록 이름) |
| `DS_SIZE_MAX_LONG_MM` | **`5000`**(전 10000) | D27. 접수·렌더는 이 값과 `DS_PAGE_MAX_MM`(도련·여백 포함) 중 작은 쪽 |

- 명령: `python3 -I tools/ds_config.py --check-fonts`(A23 점검), `python3 -I tools/loadtest.py …`(A32), `python3 -m pytest -m slow …`.
- meta 새 키: `fonts_used`, `font_substituted`, `font_license_unchecked`, `font_table_sha256`, `icc_embedded`. 검사 항목 새로: `투명 그룹 색공간`(x4만).
- 템플릿 layers JSON 새 키: `font_substituted`, `fonts_substituted`. RENDER_VERSION 2026.12.5.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. **편집기(`ds-editor/app.js`)**: PSD 글자 처음 맞춤의 키우기 상한(`Math.min(1.25, …)`)을 렌더와 같게 1.0으로(줄이기만) — A31 PSD 2사례가 이것 때문에 실패.
   고친 뒤 `test_consistency_screen_print.py`의 `PSD_KNOWN` 표시를 지우면 됩니다(지금 `strict=False`라 통과해도 깨지지 않음). 결정이 필요하면 Fable.
2. **글꼴 대응표(`ds-editor/fonts.json`, 편집기 담당)**: 나눔바른고딕 화면 글꼴을 실제 나눔바른고딕(자체 호스팅 웹 글꼴)으로, 노토 산스는 서버 TTF를 넣거나
   템플릿 모드(AI)에서 대체 글꼴로 보이게 — 지금은 화면과 인쇄가 다른 글꼴(폭 5.7% 등).
3. **편집기 기본값**: `ds-editor/config.js`·`app.js`의 `sizeMaxLongMm: 10000` → 5000(서버 값이 오면 그 값을 쓰므로 서버가 없을 때만 영향),
   `tools/tests/test_editor_stub.py`의 `LIMITS['size_max_long_mm']` 10000 → 5000(실서버 `public_limits`와 같게).
4. **대기열(`tools/ds_queue.py`)**: 같은 IP 분당 60건(`DS_RATE_IP_PER_MIN`)이 다운로드 확인 화면·다운로드에도 걸려 완료된 파일을 못 받는 회원이 생김(위 측정).
   다운로드(`/d/…`)는 회원별 한도만 보거나 IP 한도를 따로 두는 것을 제안. 앞단 프록시가 있으면 `DS_TRUST_PROXY=1` 필수(배포 문서).
5. `tools/README.md`, `docs/TODO.md`(진행자): 위 설정 표, 점검 명령, loadtest 사용법, A23·A31·A32 상태, D27·D29 6번·D26 투명 그룹 완료.

## 남은 것
- A31: PLAN의 "그림 교체" 사례(PSD 그림 칸)는 넣지 않음(편집기 업로드 흐름을 가짜 서버로 돌려야 함). PSD 겹침 판정은 렌더에 검사가 없어 비교 못 함.
- A32: PLAN의 혼란 프록시(업로드 50% 지점 끊김)·만료 삭제까지의 흐름은 이번 도구에 없음(만료는 `test_integration_flow.py`가 이미 봄). 회원 그림 업로드 부하도 없음.
- D26 auto 전환 조건(실제 샘플 화면 비교, 프리플라이트, 인쇄소 확인)은 여전히 안 함.
- 렌더가 템플릿 변환 때 쓴 대응표와 다른 대응표로 렌더될 수 있음(대응표가 바뀌면 `font_table_sha256`으로만 추적). 카탈로그 다시 만들기 기준은 정하지 않음.

## 가정
- A31 편집기 화면의 웹 글꼴(구글 Nanum Gothic 등)이 서버의 같은 이름 TTF와 같은 글꼴이라고 봄(시험은 서버 TTF를 local()로 넣어 잼). 실제 구글 글꼴 판과 fonts-nanum 판이 다르면 폭이 다를 수 있음.
- A31 허용: 위치는 PLAN의 1%, 글자 높이 비 0.9~1.1·잉크 판정 색 차이 60은 제 추측.
- D29: `DS_ICC_EMBED=0`일 때 출력 의도 이름은 `DS_ICC_NAME`(없으면 프로파일 설명). 등록 이름(JC200103 등)이 맞는지는 사용자·인쇄소 확인.
- D26: DeviceGray 투명 그룹도 경고로 둠("CMYK가 아닌" 문구 그대로).
- PSD 글꼴 굵기를 대응표 규칙으로 바꾼 것(편집기와 같게)은 A23 "같은 표"의 범위로 봄.

## 확인하지 못한 것
- 실제 구글 웹 글꼴이 붙은 편집기 화면과의 비교(외부 차단). 웹 글꼴이 템플릿을 연 뒤 늦게 도착할 때 Fabric 글자 폭 캐시가 남아 줄바꿈이 생길 수 있는지
  (시험 중 글꼴 둘이 한 이름에 섞였을 때 "여유 한잔"이 두 줄로 나뉜 것을 봄 — 원인은 제 글꼴 주입이었고 운영에서 같은 일이 나는지는 모름).
- `DS_ICC_EMBED=0` PDF를 Acrobat·인쇄소가 받는지. 실제 Japan Color 2001 Coated로는 시험하지 않음(파일 없음).
- 부하 시험은 한 장비(대기열·작업기·회원이 같은 곳)라 실제 인터넷 지연·웹서버 앞단(nginx) 영향은 없음.

## 실행 기록
- 제 담당 시험(render·spec·config·batch·catalog·editable·consistency) + 영향받는 queue_ranges·queue_joblist·queue_templates·worker·editor_wave5: 아래 전체 실행 참조.
- `-m slow` 부하 시험 3개: 통과(46.5초).
