# 1차 구현 묶음 A (렌더 기반) 작업 메모

담당 항목: A01, A03, A04, A12, A09. 작성: 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| A01 저장소 정리와 시험 틀 | 완료 | `test_render_smoke.py` (pycache 없음, 합성 AI·PSD 생성, AI·PSD 렌더 종료 코드 0 + `status == ready`, 옛 예시 형식 호환) |
| A03 설정과 인쇄 프로파일 분리 | `render_job.py` 쪽 완료. `ds_queue.py`의 print 키 400 검사는 다른 담당(아래) | `test_config_profile.py` |
| A04 글자 윤곽선화(D06) | 완료 | `test_render_outline.py` |
| A12 편집 명세 검증 모듈 | 모듈과 render_job 재검증 완료. 대기열·작업기에 연결은 다른 담당(아래) | `test_spec_validate.py` |
| A09 발급번호와 문서 정보 | `render_job.py` 쪽 완료(대기열 번호 생성은 이미 `DS-…`로 바뀌어 있음) | `test_render_issue.py` |

- `.gitignore` 추가, `git rm -r --cached tools/__pycache__ tools/tests/__pycache__`(커밋 안 함). `git ls-files | grep __pycache__` → 0줄.
- `pytest.ini`(저장소 최상위): `testpaths = tools/tests`, `addopts = -rs`(건너뛴 시험과 이유를 항상 표시).
- `requirements.txt`(저장소 최상위): 시험한 판 기록.
- 시험 결과(2026-12-03, 이 환경): 내 시험 96개 통과 / 건너뜀 0 / 실패 0. 전체 `python3 -m pytest` 220개 통과.
  gs·poppler를 PATH에서 빼면 73 통과 / 23 건너뜀(이유 표시), `DS_CHROMIUM`이 틀리면 PSD 시험 3개가 "PSD 렌더 건너뜀: …"으로 건너뜀.
  (한 번은 다른 담당이 고치는 중인 `test_batch_scan.py`가 "cannot write mode CMYK as PNG"로 실패했다가 다시 돌리니 통과했습니다. 제 파일과 무관.)

## 사용법 변경 (README에 반영할 것)

### 시험
```bash
python3 -m pytest                         # 전체 (pytest.ini가 tools/tests를 찾음)
DS_CHROMIUM=/opt/pw-browsers/chromium python3 -m pytest tools/tests -q
python3 -I tools/tests/make_fixtures.py 임시폴더   # 합성 시험 파일만 만들기
```
- `make_fixtures.py`가 만드는 것: `fixture.ai`(PDF 호환 AI 대용, CMYK, 배경 사각형 C60 M40 + 글자 2줄 "차 한잔의 여유" K100 / "TEA HOUSE" M100 Y100, CID 글꼴 + 16진수 글자로 실제 AI와 같은 구조, 문서 정보·XMP·PieceInfo에 가짜 제작자 이름·경로), `fixture.psd`(600×300px, 글자 레이어 `title` + 그림 레이어 `photo` + 배경), `type3.pdf`, `asset.png`.
- PSD 글자 레이어: psd-tools에 만드는 기능이 없어 TySh 블록(EngineData)을 직접 붙였습니다. 이 방식으로 `_psd_text_extra`가 글꼴·크기·색을 읽는 것까지 확인. 레이어 이름은 영문(psd-tools 저장 시 한글 이름은 별도 유니코드 블록이 필요해서). 글자 내용은 한글.

### 설정 (`tools/ds_config.py`, 환경변수로 덮어쓰기)
`python3 -I tools/ds_config.py`로 현재 값, `--table`로 아래 표를 출력합니다.

| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `DS_PRINT_PROFILE` | `"default"` | 인쇄 프로파일 이름(meta.json 기록용) |
| `DS_MAX_TAC` | `300` | 잉크 총량 한도 %(D05, 넘으면 warn) |
| `DS_MIN_PPI` | `250` | 이미지 최소 해상도 ppi(미만이면 warn) |
| `DS_ICC` | `null` | CMYK 변환 출력 ICC 파일 경로(D02). 없으면 Ghostscript 기본 변환 |
| `DS_OUTLINE_TEXT` | `true` | 글자 윤곽선화(D06). 끄면 글꼴 임베드 검사로 돌아감 |
| `DS_PDF_COMPAT` | `"1.6"` | Ghostscript 출력 PDF 버전 |
| `DS_GS_TIMEOUT` | `300` | Ghostscript 한 번 실행 제한 시간(초) |
| `DS_BLEED_MAX_MM` | `3.0` | 도련 최대 mm(D03, 0~이 값) |
| `DS_SPEC_MAX_TEXTS` | `50` | 글자 편집 최대 개수 |
| `DS_SPEC_MAX_TEXT_LEN` | `200` | 글자 하나의 최대 글자 수 |
| `DS_SPEC_MAX_IMAGES` | `20` | 그림 편집 최대 개수 |
| `DS_SPEC_MAX_NAME_LEN` | `100` | 레이어 이름 최대 길이 |
| `DS_SIZE_MIN_PCT` | `10.0` | 크기 선택 최소 배율 %(D12) |
| `DS_SIZE_MAX_PCT` | `2000.0` | 크기 선택 최대 배율 %(D12) |
| `DS_SIZE_MAX_LONG_MM` | `10000.0` | 크기 선택 긴 변 최대 mm(D12) |
| `DS_IMAGE_MAX_BYTES` | `20000000` | 회원 그림 파일 최대 바이트 |
| `DS_IMAGE_MAX_PIXELS` | `50000000` | 회원 그림 최대 화소 수 |

- 잘못된 값(`DS_MAX_TAC=abc` 등)은 조용히 기본값으로 넘어가지 않고 렌더가 `ConfigError`로 실패합니다.

### render_job.py
- `job.print`에서 `bleed_mm`(0~3), `marks`(참/거짓)만 읽습니다. `max_tac`, `min_ppi`, `icc` 등은 무시하고 `meta.json`의 `print_ignored`에 이름을 남깁니다. 옛 예시(`tools/examples/job_ai.json`)는 그대로 돌아갑니다(시험 있음).
- 범위 밖 `bleed_mm`(예: 5, 이전 대기열은 0~10 허용), 문자열·참거짓 값은 렌더하지 않고 `fail`.
- `marks: true`는 아직 재단선을 그리지 않고 경고만 남깁니다(A08). `size`가 있으면 아직 미지원으로 `fail`(A10) — 조용히 원본 크기로 내보내지 않기 위해서.
- 작업 번호가 없으면 `DS-YYYYMMDD-XXXXXXXXXXXX`를 만듭니다. 번호에 경로 문자(`/`, `..`)가 있으면 결과 폴더를 만들기 전에 종료 코드 2로 끝냅니다(`[A-Za-z0-9][A-Za-z0-9_-]{0,63}`만 허용, 옛 `J…` 번호 포함).
- 출력 문장 "작업 … -> 폴더"는 바꾸지 않았습니다(작업기가 읽음).
- 결과 PDF: 글꼴 0개(윤곽선), 문서 정보는 제목 = 발급번호, Creator = `DS`, Producer = `DS <렌더 버전>`, 만든·고친 시각만. 문서 XMP, 페이지 `/PieceInfo`·`/Metadata`·`/Thumb`·`/LastModified`는 지웁니다.
- 프리플라이트 "글꼴 임베드" → "글꼴 없음(윤곽선)"(글꼴 1개라도 있으면 `fail`). `DS_OUTLINE_TEXT=0`이면 예전 검사.
- `meta.json` 추가 키: `issue_id`, `render_version`(`ds_config.RENDER_VERSION`), `profile`(적용된 인쇄 프로파일 값), `print_ignored`, `marks`. `sha256`은 최종 저장 파일 기준(시험으로 확인).
- 회원 그림(PSD 그림 교체)은 열기 전에 `ds_spec.check_image_file`(일반 파일, 20MB, PNG/JPEG 머리 바이트, 5천만 화소)을 거칩니다.

### ds_spec.py (새 모듈)
- `validate(spec, catalog)` → 정규화된 명세 또는 `SpecError`(회원에게 보여도 되는 문장, 경로 없음). 2.1 형식과 현재 대기열 형식(`{product_id, edits, print}`, `spec_version` 없음) 모두 받음. 카탈로그는 옛 형식(`{"type","path"}`)과 2.2 형식 모두.
- `parse_json(bytes)`: NaN/Infinity, 중복 키, UTF-8 아닌 입력 거부(파이썬 `json.loads`는 NaN을 그냥 받습니다).
- `resolve_asset(asset_id, 그림폴더, 작업폴더)`: 번호 형식 → 그림폴더 안의 일반 파일(심볼릭 링크 거부) → 작업폴더/assets로 복사 → 작업폴더 밖이면 거부 → 그림 파일 검사.
- `to_render_job(정규화명세, catalog, job_id, assets=함수)`: render_job 작업 명세로 변환(원본 경로는 카탈로그에서만).
- `check_render_job(job)`: render_job이 시작할 때 다시 확인(3번째 검증).
- `new_issue_id()`, `is_issue_id()`, `is_known_job_id()`(옛 `J…` 포함).
- 명령줄: `python3 -I tools/ds_spec.py 명세.json 카탈로그.json`.

## 확인한 사실 (README의 A04 기록 요구)
- Ghostscript **10.02.1**의 `-dNoOutputFonts`로: 합성 AI(한글 CID TrueType), PSD 경로(Chromium이 넣은 CID TrueType), **Type 3 글꼴만 있는 PDF** 모두 `pdffonts` 글꼴 줄 0. 실제 샘플(677252W.ai, 30004063_2.psd)도 0줄, `ready`.
- 윤곽선 전후 150ppi 비교: 합성 AI 0.14%, 합성 PSD 0.07%, Type 3 0.00%, 실제 AI 0.02% (기준 0.5%).
  - **측정 방법(가정)**: 화소가 상대 그림의 3×3 이웃 중 하나와 CMYK 각 채널 차이 32/255 이하로 맞으면 같은 화소로 봅니다. 글꼴 래스터와 경로 채우기의 가장자리 반올림 차이 때문에 이웃 허용 없이 정확히 비교하면 합성 AI가 1.1%(글자 가장자리 1화소)로 기준을 넘습니다. 글자를 지운 그림과 비교하면 이 방법으로 2% 넘게 나오는 것(글자 손실을 잡아냄)도 시험에 넣었습니다.
- 실제 AI의 XMP 문서 ID(uuid)가 결과 PDF에 남지 않음을 따로 확인(로컬 확인, 자동 시험은 합성 파일로).

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `tools/ds_queue.py`: `valid_spec`를 `ds_spec.validate(spec, catalog_public)`로 교체하고 본문은 `ds_spec.parse_json`으로 읽기. 그러면 A03의 "print에 bleed_mm·marks 외 키가 있으면 400"과 도련 0~3 범위가 같이 해결됩니다. 지금 대기열의 도련 허용 범위(0~10)와 렌더(0~3)가 다르면 접수는 되고 렌더에서 실패합니다. 저장 시 `edits`, `print`에 더해 `size`, `design_id`, `terms_version`도 보관 필요.
2. `tools/ds_worker.py`: 받은 작업을 `ds_spec.validate({'product_id', 'edits', 'print', …}, catalog)`로 다시 검증하고 실패하면 `report_fail`(렌더하지 않음). `spec = ds_spec.to_render_job(norm, catalog, jid, assets=lambda a: ds_spec.resolve_asset(a, 그림폴더, work))`로 명세를 만들기(새 카탈로그 형식의 `primary/sources`도 `entry_source`가 처리). 지금은 카탈로그 항목을 `source`로 그대로 넘겨 2.2 형식 카탈로그에서는 깨집니다.
3. `tools/examples/job_ai.json`, `job_psd.json`: `print`에서 `max_tac`, `min_ppi`, `icc` 빼기(넣어도 무시되지만 오해 방지). `job_id`를 `DS-…` 형식으로.
4. `tools/README.md`: 위 "사용법 변경"과 설정 표, 자동 검사 항목 이름 변경("글꼴 임베드" → "글꼴 없음(윤곽선)").
5. `docs/TODO.md`: "`tools/__pycache__` 제거", "Type 3 대신 아웃라인 옵션" 항목 완료 처리.
6. PLAN이 이름 붙인 `test_smoke.py`, `test_config.py`, `test_outline.py`, `test_spec.py`, `test_issue_id.py`는 파일 소유 규칙에 맞춰 `test_render_smoke.py`, `test_config_profile.py`, `test_render_outline.py`, `test_spec_validate.py`, `test_render_issue.py`로 만들었습니다.

## 남은 것
- A03: 대기열의 400 응답(위 1번). 인쇄 프로파일을 이름으로 여러 개 두는 기능은 만들지 않음(한 벌 + 환경변수).
- A12: 대기열·작업기 연결(위 1, 2번). 그림 저장소에서 파일을 받아오는 부분(A21)은 없음 — `resolve_asset`은 로컬 폴더에 이미 있는 그림만 다룸.
- A09: 재발급 표시(`-R1`)는 번호 형식 검사만 있고 만드는 코드는 없음(A18). 재단선 포함본에 보이는 발급번호는 A08.
- `DS_GS_TIMEOUT`은 CMYK 변환에만 적용(프리플라이트의 TAC 렌더는 기존 300초 그대로).

## 가정
- `asset_id` 형식 `A` + 영숫자 8~40자, `design_id` `D` + 영숫자 8~40자, 상품 번호 영숫자·`_.-` 40자 이하(예: `677252W`, `30004063_2`). A20/A22에서 실제 형식이 정해지면 `ds_spec.py` 상단 정규식만 고치면 됩니다.
- 글자는 NFC로 정규화하고 `\r\n`/`\r`은 `\n`으로 바꿉니다. 허용하지 않는 문자: 줄바꿈 외 제어 문자(Cc), 서로게이트, 글자 방향 제어 문자(U+202A~202E, U+2066~2069, U+200E/200F).
- 옛 형식 카탈로그(편집 가능 목록 없음)는 글자 이름 검사를 건너뛰고(렌더가 없는 이름이면 실패), 그림 편집은 거부합니다.
- 상품의 `bleed_default_mm`이 있으면 회원이 도련을 안 정했을 때 그 값을 씁니다.
- `terms_version`은 명세 검증에서 선택 항목입니다(필수로 할지는 대기열·발급 화면 쪽 결정).
