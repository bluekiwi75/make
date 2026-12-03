# 2차 구현 묶음 R (렌더 품질·격리) 작업 메모

담당 항목: A05, A06, A07, A08, A10, A19 + REVIEW R1·R2·R3·R5·R9·R10(겹치는 범위). 작성: 2026-12-03.
진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. **인쇄소 사양은 아직 모릅니다. 아래 값은 DECISIONS의
잠정 결정을 설정으로 옮긴 것이며, 결과가 실제 인쇄소에서 받아들여지는지는 확인하지 못했습니다.**

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| A05 검정 K100 | 완료 | `test_render_black.py` |
| A06 ICC·출력 의도·X-1a 조건 | 완료(선언 없이 조건만, 아래 확인 사실) | `test_render_pdfx.py` |
| A07 도련 채우기 | 완료(AI 원본 바깥 그림 / 거울 확장, 네 귀퉁이 포함) | `test_render_bleed.py` |
| A08 재단선 포함본 | 완료 | `test_render_marks.py` |
| A10 크기 선택(배율) | render 쪽 완료. 접수 400은 대기열이 `ds_spec.check_page_limit` 호출 필요(아래) | `test_render_size.py` |
| A19 렌더 격리 | render 쪽 완료. systemd·작업기 쪽은 다른 파일(아래) | `test_render_isolation.py` |
| `--result-json` (작업기 약속) | 완료 | `test_render_isolation.py`의 `test_result_json_*` |
| R1 넘침·빈 글자·줄바꿈 | 완료(넘침·글꼴에 없는 글자 -> hold, 줄바꿈 -> 아래 줄로) | `test_render_text.py` |
| R2 표 밖 글꼴 | 완료(정해진 대체 글꼴 NanumGothic + 경고, 파일이 없으면 명확한 실패) | `test_render_text.py` |
| R3 항상 굵게 | 완료(AI: 원본 글꼴 이름의 굵기를 따름) | `test_render_text.py` |
| R5 회색 1값 색 | 완료(회색 1값·RGB 3값·CMYK 4값) | `test_render_text.py` |
| R9 Form 안 RGB | 완료(페이지 + 몇 겹의 Form XObject·Pattern까지) | `test_render_pdfx.py` |
| R10 job_id 경로 | 1차에서 막혀 있었음. 이번에 결과 폴더를 만들기 전 종료 + result-json 확인 시험 추가 | `test_render_isolation.py` |

시험 결과(2026-12-03, 이 환경): 렌더·명세·설정 시험 162개 통과(1차 96개 포함, 그중 1개는 아래처럼 고침).
전체 `python3 -m pytest`는 다른 담당의 시험까지 마지막 실행 기준 아래 "실행 기록" 참조.

### 측정 결과 (A05: 먼저 잰 현재 상태)
- 합성 PSD의 순검정(#000000) 글자: 보정 전 화소 중앙값 **C72 M68 Y67 K88(4색 검정)**, 잉크 총량 최대 295%.
  보정 후 **C0 M0 Y0 K100**, 잉크 총량 최대 131%.
- AI 대용 파일의 K100 글자: 보정 전에도 C0 M0 Y0 K100(원본 CMYK 보존).
- 보정 방법: Chromium이 쓴 PDF에서 `r=g=b<=DS_BLACK_RGB_MAX`(기본 0=순검정만)인 `rg/RG`·RGB 색공간 `sc/scn`을
  DeviceGray 검정으로 바꾸면 Ghostscript가 K 단독으로 냅니다. 그림 속 검정(사진)은 대상이 아닙니다(시험 있음).
- 주의: 디자이너가 K100을 RGB로 옮긴 값(#231F20 등)은 순검정이 아니라서 보정되지 않습니다. 필요하면
  `DS_BLACK_RGB_MAX`를 올리되 r=g=b인 무채색만 해당합니다.

### 확인한 사실 (A06, README에 옮길 것)
- **Ghostscript 10.02.1 pdfwrite는 `-sOutputICCProfile`·`-sDefaultCMYKProfile`을 RGB->CMYK 변환에 쓰지 않았습니다**
  (시안을 0으로 만든 시험 프로파일을 줘도 결과 값이 같음). 그래서 RGB->CMYK는 `render_job.ColorPrep`가 Pillow(LittleCMS)로
  설정 ICC를 써서 Ghostscript **전에** 합니다(벡터 색, 8비트 RGB 그림, Indexed RGB). 이미 CMYK·회색인 값은 손대지 않습니다
  (C60 M40 Y0 K0 배경, M100 Y100 글자 변환 전후 오차 1% 이내 시험). 처리하지 못한 RGB(음영, 인라인 그림, 16비트)는
  Ghostscript 기본 변환으로 넘어가고 개수를 `meta.colors.rgb_left`와 경고로 남깁니다.
- **`GTS_PDFXVersion`: Ghostscript의 `-dPDFX`는 "PDF/X-3:2002"만 선언합니다(`PDFX_def.ps`). X-1a 선언은 넣지 않고**
  조건만 맞춘 뒤 `meta.json`에 `"pdfx": "x1a-조건충족(선언 없음)"`(검사 항목이 하나라도 안 맞으면 `"x1a-조건미충족"`).
- 출력 의도: `/OutputIntents [<< /S /GTS_PDFX /OutputConditionIdentifier 이름 /DestOutputProfile ICC >>]`를 pypdf로 넣습니다.
  이름은 `DS_ICC_NAME`, 없으면 ICC 파일 안의 설명. 문서 정보에 `/Trapped /False` 추가, ArtBox는 넣지 않음.
- 투명도: `DS_PDF_COMPAT=1.3`(기본)이면 Ghostscript가 투명도를 평탄화하는데, **투명한 부분이 있는 페이지 전체를 그림 한 장으로**
  만듭니다(벡터·글자도 그림이 됨). 해상도는 `DS_FLATTEN_PPI`(600) 이하, 긴 변 `DS_FLATTEN_MAX_PX`(20000화소) 이하.
  실제 샘플 두 개 모두 투명도가 있어 평탄화됨: 677252W.ai를 1800mm로 키우면 281ppi 그림 한 장, 30004063_2.psd는 600ppi.
  쓰이지 않는 투명도 자원만 있는 경우 Ghostscript는 평탄화하지 않으며 그때는 경고를 남기지 않습니다.
- 자체 검사 통과가 "PDF/X-1a 규격 적합"을 뜻하지 않습니다. 최종 확인은 Acrobat 프리플라이트·인쇄소 접수로 해야 하며 이 환경에서는 하지 못했습니다(C03).
- ICC 파일은 저장소에 넣지 않았습니다. 시험은 `/usr/share/color/icc/ghostscript/default_cmyk.icc`(Artifex CMYK SWOP)로 합니다.
  **Japan Color 2001 Coated로 실제 변환해 보지 못했습니다**(파일이 없음).

### 확인한 사실 (A07, A08, A10)
- 도련: 합성 페이지를 Form XObject로 감싸 새 페이지에 놓고, 거울 모드는 재단선 안쪽 가장자리를 가로·세로·양쪽으로 뒤집어
  8개 띠(네 변 + 네 귀퉁이)에 붙입니다. 벡터·글자는 벡터 그대로(그림 개수 불변 시험). 합성 AI·PSD 모두 띠와 뒤집은 안쪽의
  평균 차이 0.0000, 순백 0%. 이음매가 화면에서 흰 선으로 보이지 않게 띠를 0.3pt 겹쳐 그리고 재단 영역을 마지막에 덮습니다.
- AI에서 `ai_to_ds`의 `outside_mm`(아트보드 밖 그림 폭)이 네 변 모두 도련 이상이면 `bleed_fill: "source"`, 아니면 `"mirror"`.
  한 변만 모자라도 전체를 거울로 합니다(변별 혼합은 하지 않음). PSD는 항상 거울.
- Chromium은 페이지 크기를 CSS 화소 단위로 잘라 재단 크기보다 최대 1화소 작게 냅니다(236.22pt -> 235.92pt). 그대로 두면
  거울 도련에 흰 줄이 생겨서, 실제 페이지 상자를 원래 재단 크기로 맞추는(0.1% 이내 늘림) 방식으로 고쳤습니다.
- 재단선 포함본: 여백은 0.1pt(=1/720인치) 격자에 맞춰 5mm -> 14.2pt(5.009mm). Ghostscript 윤곽선 좌표가 이 격자로
  반올림되어, 격자에 맞추지 않으면 글자 가장자리 화소가 재단선 없는 본과 달라집니다. 맞춘 뒤 재단·도련 영역 차이 0화소.
- reportlab은 글꼴 부분집합 이름을 늘 `AAAAAA+이름`으로 짓습니다. 덧그림 두 개(바꾼 글자, 재단선 글자)가 같은 이름의
  다른 부분집합을 가지면 Ghostscript가 글자를 잘못 그려서, 부분집합 이름 앞 6글자를 무작위로 바꿉니다(`retag_subset_fonts`).
- 크기: **5,000mm 초과는 거부합니다**(UserUnit은 PDF 1.6 기능이라 X-1a(PDF 1.3/1.4)와 맞지 않음). D12의 긴 변 10,000mm와
  어긋나므로 Fable 결정이 필요합니다(아래 "결정 필요"). 도련·여백까지 더한 값으로 계산합니다.
- PSD 유효 해상도 = 원본 화소 / 출력 크기. 긴 변 1,000mm 미만 250ppi, 이상 100ppi. 미만이면 warn, 절반 미만이면 hold이고
  `meta.hold_reasons`에 "유효 해상도: 유효 120ppi (기준 250, …)"처럼 남습니다.

## 사용법·설정 변경 (README에 반영할 것)

### render_job.py
```
python3 -I tools/render_job.py job.json --out endprintfile [--work 임시폴더] [--result-json 결과.json]
```
- `--result-json`: 성공·보류·실패·초기 오류(명세 못 읽음, 번호 형식 오류) 모두 이 파일을 씁니다(임시 파일 후 이름 바꾸기).
  `{"job_id", "status": "ready"|"hold"|"fail", "folder": 절대경로|null, "pdf": print.pdf 절대경로|null(ready일 때만),
  "meta": meta.json 절대경로|null, "error": 문자열|null, "retryable": 참/거짓}`. 종료 코드 ready=0, 그 밖 2.
  **`retryable`은 약속에 없던 추가 키**입니다(시간·메모리 한도로 멈춘 경우 참). 표준출력 "작업 … -> 폴더"는 그대로이며 폴더는 이제 절대경로입니다.
- 작업 명세 `size: {"w_mm": …}`를 받습니다(전에는 실패). 렌더가 10%~2000%, 긴 변, 페이지 한도를 다시 확인합니다.
- `print.marks: true`면 재단선 포함본을 만듭니다(전에는 경고만).
- 자동 검사 추가: `글자 넘침`, `글꼴에 없는 글자`(fail -> hold), `유효 해상도`(PSD), `RGB·Lab·ICC 기반 색 없음`, `투명도 없음`,
  `PDF 버전`, `출력 의도`, `검정 글자/선`(warn), `별색`(warn). `벡터 색상`은 Form 안까지 셉니다. x4/none이면 `투명도`(정보).
- `meta.json` 추가 키: `bleed_fill`, `size`, `out_trim_mm`, `page_mm`, `pdfx`, `output_intent`, `flattened_ppi`, `colors`,
  `outside_mm`, `psd_eff_ppi`, `isolation`, `isolation_blocked`(PSD), `retryable`, `render_profile`, `hold_reasons`(hold일 때).
  `profile`은 시험 호환을 위해 `print_profile()` 그대로입니다.
- 옛 경고 "도련 부분은 흰색입니다"는 없어졌고, 거울 확장 시 "도련 …mm를 재단선 안쪽 가장자리를 뒤집어 채웠습니다…" 경고가 남습니다.
- 결과 PDF 머리의 판 번호가 Ghostscript 출력과 같아졌습니다(전에는 pypdf가 내용과 무관하게 1.3으로 씀).

### 설정 추가 (`tools/ds_config.py`, `python3 -I tools/ds_config.py --table`로 전체 표)
| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `DS_ICC` | `null` | **이제 필수.** 없으면 렌더가 "인쇄 설정에 ICC 프로파일(DS_ICC)이 없습니다"로 실패(경로가 틀리거나 CMYK가 아니어도 실패) |
| `DS_ALLOW_NO_ICC` | `false` | 시험용: ICC 없이 Ghostscript 기본 변환, 출력 의도 없음(검사 warn) |
| `DS_ICC_NAME` | `null` | 출력 의도 이름(없으면 ICC 설명) |
| `DS_ICC_INTENT` / `DS_ICC_BPC` | `relative` / `true` | RGB->CMYK 렌더링 의도, 검정점 보정 |
| `DS_PDFX` | `x1a` | x1a / x4 / none (D01) |
| `DS_PDF_COMPAT` | `1.3` (전 1.6) | x1a면 1.3·1.4만 |
| `DS_FLATTEN_PPI` / `DS_FLATTEN_MAX_PX` | `600` / `20000` | 평탄화 해상도 |
| `DS_BLACK_RGB_MAX` / `DS_BLACK_4C_WARN_PCT` | `0` / `1.0` | 검정 보정 범위(-1=끔), 4색 검정 경고 기준 |
| `DS_MIN_PPI_LARGE` / `DS_LARGE_LONG_MM` | `100` / `1000` | 실사 출력 해상도 기준(D12) |
| `DS_PAGE_MAX_MM` | `5000` | PDF 한 페이지 한도 |
| `DS_MARKS_SLUG_MM` / `_GAP_MM` / `_LINE_PT` / `_TEXT_PT` | `5` / `1` / `0.25` / `6` | 재단선 포함본(D04) |
| `DS_TEXT_MIN_SCALE_PCT` | `60` | 글자 가로 줄임 최소 % |
| `DS_RENDER_TIMEOUT` | `1800` | 렌더 1건 전체 시간 상한(초), 넘으면 fail + retryable |
| `DS_RENDER_MAX_MEM_MB` | `16384` | RLIMIT_DATA(자식 gs·Chromium이 물려받음). RLIMIT_AS는 Chromium이 뜨지 못해 쓰지 않음 |
| `DS_MAX_OUTPUT_MB` | `500` | 결과 PDF 크기 상한(대기열 업로드 한도와 같게) |
| `DS_CHROMIUM_SANDBOX` | `auto` | root가 아니면 Chromium 샌드박스 켬 |
| `DS_WORK_STALE_HOURS` | `24` | `--work` 안의 오래된 `ds_*` 폴더 정리 |

### ds_spec.py
- `size_scale(w_mm, trim_mm, cfg, extra_mm)`: 배율 계산 + 범위·긴 변·페이지 한도 확인.
- `check_page_limit(norm, catalog, cfg)`: 접수 단계용. `validate()`는 D12의 10,000mm만 보므로(1차 시험 유지) 대기열이 `validate` 뒤에 따로 불러야 합니다.
- `check_render_job`이 `size`도 확인. `check_image_file`이 화소 폭탄을 "그림 화소 수가 너무 많습니다"로 거부(머리만 읽음).

### 시험
- `conftest.py`가 `DS_ICC`를 Ghostscript 기본 CMYK 프로파일로 기본 설정합니다(없으면 `DS_ALLOW_NO_ICC=1`). 작업기 시험의 실제 렌더도 이 값을 물려받습니다.
- 1차 시험 하나를 고쳤습니다: `test_render_issue.py`의 문서 정보 키 집합에 `/Trapped`(=`/False`, PDF/X 조건) 추가.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. **운영 설정**: 작업기 서비스 환경에 `DS_ICC=/srv/icc/JapanColor2001Coated.icc`(실제 경로)를 넣어야 합니다. 없으면 모든 렌더가 실패합니다(의도된 동작, A06).
2. `tools/ds_worker.py`: `--result-json`을 쓰고 `retryable`이 참이면 재시도 대상으로. 하위 과정 시간 제한은 `DS_RENDER_TIMEOUT`보다 길게. 렌더를 `--work 전용폴더`로 실행.
3. `tools/ds_queue.py`(또는 접수 모듈): `ds_spec.validate` 뒤에 `ds_spec.check_page_limit(norm, catalog_public, cfg)`를 불러 400. 공개 카탈로그에 `trim_mm`이 있어야 합니다.
4. `tools/deploy/ds-worker.service`(A19, 새로): 아래 내용을 제안합니다. **이 환경에 systemd가 없어 실제로 걸어 보지 못했습니다.**
   ```ini
   [Service]
   User=ds-worker
   Group=ds-worker
   NoNewPrivileges=yes
   PrivateTmp=yes
   ProtectSystem=strict
   ProtectHome=yes
   ReadOnlyPaths=/원본폴더
   ReadWritePaths=/srv/ds/endprintfile /srv/ds/work
   MemoryMax=16G
   TasksMax=512
   RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
   Environment=DS_ICC=/srv/icc/JapanColor2001Coated.icc DS_CHROMIUM_SANDBOX=auto
   ```
   (작업기는 대기열 서버에 접속해야 하므로 네트워크를 통째로 막지 못합니다. 렌더 단계만 막으려면 render_job을
   `systemd-run --scope -p IPAddressDeny=any …` 또는 별도 네트워크 네임스페이스로 실행하는 방법이 있으나 시험하지 못했습니다.)
5. `tools/ai_to_ds.py`(읽기만): 글자 색으로 `rg`(RGB)를 읽지 않아, RGB 글자를 바꾸면 원래 색 대신 K100으로 그려집니다(`k`, `g`만 읽음).
   글자의 회전·정렬(R4)을 알려면 글자 행렬과 문단 정렬 정보를 넘겨 주어야 합니다.
6. `tools/README.md`, `docs/TODO.md`: 위 내용 반영. TODO의 "Type 3 대신 아웃라인"·"도련 흰색" 등 정리.

## 남은 것
- **R4(가운데·오른쪽 정렬, 회전)**: 하지 않았습니다. `ai_to_ds`가 정렬·회전 정보를 주지 않아 render_job만으로는 고칠 수 없습니다(위 5번).
- R1 일부: 실제 샘플 677252W.ai에서 "텍스트 2"를 바꾸면 새 글자가 옆의 "COFFEE CAFE"와 겹치는데 "글자 넘침"은 ok입니다
  (원래 글자 폭 안에는 들어감). 1차 코드도 똑같이 겹쳤습니다. 원인은 확인하지 못했습니다(원본 글자 위치·폭을 읽는 방식 문제로 추정, R4와 같은 뿌리일 수 있음). 이웃 글자와의 겹침 검사는 없습니다.
- R11(pypdf 비공개 함수), R12(job.json에 회원 글자 저장)는 범위 밖이라 그대로입니다. `_add_object`, `_data`, `_info`를 더 씁니다.
- D07-1(300MB 넘으면 JPEG로 다시 만들기)은 하지 않았고, 대신 500MB 넘으면 fail입니다.
- 별색(D07 ②): Ghostscript가 별색을 4원색으로 바꾸는지 시험 파일로 확인하지 못했습니다. 결과에 남으면 `별색` warn만 냅니다.
- 도련 소스 판정은 그림 외곽(`outside_mm`)만 봅니다. 바깥에 작은 그림 하나만 삐져나와도 "source"로 판단할 수 있습니다.
- PSD 글자의 "글꼴에 없는 글자" 검사는 Pillow로 .notdef 모양과 비교하는 방식(fontTools가 없음)입니다. Chromium이 다른 글꼴로 대신 그리는 글자는 경고만 합니다.

## 가정 (잠정 결정을 설정으로 옮긴 것)
- D01 x1a, PDF 1.3, 투명도는 페이지 전체 평탄화(600ppi). **평탄화 때문에 투명도가 있는 AI는 벡터·글자가 전부 그림이 됩니다** — x4로 바꿀지 Fable 결정 필요.
- D02 RGB->CMYK: 상대 색도 + 검정점 보정(어도비 기본과 같다고 알고 있으나 확인하지 못함).
- D04 여백 5mm, 재단선 0.25pt K100, 도련 바깥 1mm부터 시작, 발급번호 6pt(나눔고딕, 없으면 Helvetica + "TRIM").
- D07 순검정만 K 단독(#000000). D12 해상도 250/100ppi, 1m 기준.
- A19 메모리 16GB, 시간 30분, 결과 500MB.

## 결정 필요 (Fable)
1. 5,000mm 초과(D12는 10,000mm까지 허용): 거부(현재) / UserUnit(X-1a 포기) / 여러 쪽으로 나누기.
2. x1a 평탄화로 벡터가 그림이 되는 문제: x1a 유지 / x4 기본 / 투명도 있는 원본만 x4.

## 실행 기록
- `PYTHONDONTWRITEBYTECODE=1 DS_CHROMIUM=/opt/pw-browsers/chromium python3 -m pytest tools/tests/test_render_*.py tools/tests/test_spec_*.py tools/tests/test_config_*.py`
  → 167 통과, 건너뜀 0, 실패 0 (87초). 새 시험 71개(black 3, pdfx 11, bleed 5, marks 3, size 11, isolation 18, text 7, config_render 13).
- 전체 `python3 -m pytest` → 603 통과, 3 실패. 실패 3개는 `test_editor_issue.py`(다른 담당이 고치는 중인 편집기 시험, render_job·DS_ICC를 쓰지 않음).
  다른 담당 파일이 바뀌는 중이라 실행마다 queue·worker 쪽 결과가 흔들렸습니다(한 번은 32 실패/172 오류, 다시 돌리면 통과). 작업기 시험(`test_worker_*.py`, 실제 render_job 끝까지 포함)은 116개 모두 통과.
- 실제 샘플(로컬 확인만): 677252W.ai 1800mm·도련 3 → ready, 281ppi 평탄화, 거울 도련. 30004063_2.psd 도련 3 → ready, 600ppi 평탄화, 유효 305ppi.
