# wave1-B: A02 실태 조사 확장, A11 카탈로그 생성기, REVIEW C1·C2·C5

작성: 2026-12-03, 구현 담당(Opus). 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

## 완료한 것

### A02 원본 실태 조사 확장 (`tools/ds_batch.py`)
- DB에 열 3개 추가: `stem`(파일 이름줄기, NFC), `hdr`(scan이 머리 부분만 읽은 사실, JSON), `meta`(run이 변환하며 얻은 사실, JSON).
  옛 DB를 열면 `ALTER TABLE`로 자동 추가(기존 행·상태 유지). 다시 `scan`하면 옛 행의 `hdr`도 채운다.
- `scan`: PSD는 파일 머리(헤더 + 이미지 자원 + 레이어 수)만 읽어 **색 모드·비트·화소 크기·저장 ppi·레이어 수**를 전체 파일에 대해 센다
  (235MB PSD도 즉시). AI는 PDF 판 번호와 `%%Creator`(만든 프로그램 판). 끝에 PSD 색 모드 개수를 바로 출력.
- `run`: PSD는 색 모드, ppi, 레이어·그룹·숨김·글자·스마트 오브젝트·효과·마스크·클리핑·조정·셰이프·혼합 모드 수,
  CMYK면 잉크 총량 상위 1%(긴 변 1200px로 줄인 근사). AI는 `ai_to_ds.convert()`의 추가 info(아래)를 `meta`에 저장.
- `report`: `report.html`에 "결정 점검 요약"(D01·D02/A33·D03·D05·D06/D13-1·D07·D11·D12·D15를 한 줄씩 비율로)과
  "실태 조사 표"(PLAN A02 완료 기준의 표 전부 + AI 판·작업 영역 판정 근거·별색 이름 등). 표마다 대상(전체 scan / 변환 표본)을 표시.
  같은 숫자를 `survey.json`으로도 낸다(경로 없음). 보고서 본문에는 원본 경로를 싣지 않는다(`failures.csv`에는 기존처럼 있음).
- 버그 수정: **CMYK PSD는 레이어 PNG 저장에서 항상 실패하던 문제**(`cannot write mode CMYK as PNG`). RGB(+알파)로 바꿔 저장.

### A11 카탈로그 생성기 (`tools/make_catalog.py`, 새 파일)
- PLAN에는 `tools/ds_catalog.py`로 적혀 있으나 진행자 지시대로 `make_catalog.py`로 만들었다.
- 출력: `catalog.json`(로컬 전용, `sources` 경로 포함), `catalog_public.json`(PLAN 2.2의 6개 키만), `catalog_issues.csv`.
- 규칙: 이름줄기 = 상품 번호(NFC, 제어·경로 문자와 `.`으로 시작하는 값은 거부), 대응 CSV(`경로,상품번호[,분류]`)가 우선.
  primary는 D11대로(AI ok/partial → AI, 단 AI가 래스터뿐이고 PSD ok면 PSD; AI가 아직 pending이면 정하지 않음).
  같은 이름이 둘 이상인 레이어는 `editable`에서 빼고 issues에 기록. 같은 상품 번호에 같은 형식 파일이 둘 이상이면 그 형식은 쓰지 않음.
  공개본은 쓰기 전에 `path`/`sources` 키와 원본 폴더 문자열이 없는지 검사하고, 있으면 쓰지 않고 멈춘다.
- `source_of(entry)`: 옛 형식 `{"type","path"}`과 새 형식을 모두 `(종류, 경로)`로 돌려준다(작업기용).

### REVIEW C1·C2·C5 (`tools/ai_to_ds.py`, `tools/ds_batch.py`)
- C2: 작업 영역 = 기본은 아트보드(페이지/TrimBox). 예외로 큰 아트보드 위에 작게 그린 디자인(그림이 페이지의 50% 미만)일 때만
  그 바탕 사각형(그림의 50% 이상을 덮고 페이지의 70% 이하)을 쓴다. 근거는 `info['area_src']`. 실제 샘플 677252W.ai는 전과 같은
  180×30mm(`area_pt` 동일)로 나오고 `render_job.py`로 렌더해 `ready`를 확인했다.
- C1: 27%/78% 위치 분류, "좌측 객체/중앙 리본/우측 커피콩" 이름, 색 값으로 투명도를 추정하던 규칙을 없앴다.
  도형은 그리기 순서대로 이어지고 맞닿은 것끼리 "도형 N"으로 묶고(작업 영역을 가로지르는 띠는 따로), 투명도는 원본 ExtGState(`/ca`)에서
  읽는다(pdfminer가 무시하는 `gs`를 변환 중에만 따라가는 방식, Form XObject·투명 그룹 상속 포함). 샘플에서는 예전 규칙이 놓친
  반투명 흰 도형 2개가 0.5로 바르게 나온다. 선(line) 객체도 이제 빠지지 않는다.
- C5: `work_psd`가 `l.visible` 대신 `l.is_visible()`을 써서 숨긴 그룹 안 레이어를 뺀다(합성 PSD로 시험).
- `convert()`의 반환 형식과 기존 키는 그대로, info에 키만 추가: `area_src, area_mm, art_pt, outside_mm, chars, spots,
  transparency, rgb, colorspaces, raster_ppi_min, alpha_probe, creator, pdf_version`.

## 사용법 변경
- `scan`/`run`/`report` 명령과 인자는 그대로. 추가 옵션: `run --resurvey`(이전 판으로 변환해 `meta`가 없는 성공 건도 다시 변환),
  `report --ratio-tol 0.02`(AI·PSD 짝 비율 일치 기준).
- 보고서 출력에 `survey.json`이 추가됨.
- 카탈로그: `python3 -I tools/make_catalog.py 결과폴더 --db ds.sqlite [--map 대응.csv] [--dest 폴더]`.
  분류 값: `small`(1mm) / `sheet`(3mm) / `large`(0mm) / `unknown`(0mm). `ds_config.BLEED_DEFAULT_MM`이 있으면 그 값 우선.
- 사용자(C01) 실행 순서: `scan 원본 --db ds.sqlite` → `run 원본 결과 --db ds.sqlite --pilot 200` → `report 결과 --db ds.sqlite`
  → `결과/report.html`(또는 `survey.json`) 공유.

## 시험
- `python3 -I -m pytest -q tools/tests/test_batch_*.py tools/tests/test_catalog_*.py` → 32개 통과, 건너뜀 0.
- 합성 원본 만들기: `python3 -I tools/tests/test_batch_synth.py 폴더 300` (AI 대용 PDF + psd-tools PSD, 짝·윤곽선·래스터·별색·투명·
  CMYK·깨진 파일 포함). 300개로 scan → run --pilot 200 → run → report → make_catalog 전 과정을 실행해 확인.
- 전체 `tools/tests`(다른 담당 시험 포함)도 이 변경 뒤 216 통과, 4 건너뜀(Chromium 없음)이었다.

## 남은 것
- 작업기(`tools/ds_worker.py`, 다른 담당)가 새 카탈로그 형식을 읽게 하는 변경: `process()`의 `src = catalog.get(...)` 뒤에
  `make_catalog.source_of(entry)`로 `(type, path)`를 얻어 `{'type': t, 'path': p}`를 `source`로 넘기면 옛·새 형식 모두 된다.
- `tools/README.md`, `docs/TODO.md` 반영(진행자).
- AI의 잉크 총량(D05)은 재지 않았다(래스터화가 필요해 느림). CMYK PSD만 근사값.
- REVIEW C3(그라데이션·패턴·클리핑), C4(16진 외 글자 표기), C6, C7(결과 번호가 경로 해시), C8(윈도우 시간 제한)은 손대지 않았다.
- A35(합성 그림 vs 레이어 합성 비교로 `render` 판정)는 하지 않았다.

## 가정
- PSD 이미지 자원 ResolutionInfo의 값은 단위 표시(ppi/ppcm)와 무관하게 ppi로 저장된다고 보았다(샘플 304.8 확인). ppi가 없는 PSD는
  보고서에서 "(정보 없음)", 카탈로그에서는 72ppi로 가정하고 issues에 남긴다.
- AI·PSD 짝 비율 일치 기준 2%, 결정 점검의 기준 숫자(실패+부분 20%, CMYK 5%)는 DECISIONS·PLAN에 적힌 `[추측한 기준]`을 그대로 씀.
- 같은 상품 번호의 같은 형식 파일이 여럿이면 자동으로 고르지 않는다(틀린 원본으로 인쇄하는 것보다 빠지는 편이 안전).
- 작업 영역 판정의 50%/70% 기준은 샘플 1개와 합성 파일로만 정했다. 실제 5만 개에서 `AI 작업 영역 판정 근거` 표를 보고 조정해야 한다.
