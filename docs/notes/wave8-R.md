# wave8-R: A43 작업기 짝 점검, A48 글꼴 라이선스 강제, A46 원래 글자 재입력·시험 그림 일괄 비교, A44 승인 목록·배포 보조, A50 `run --list`, A51 규격 비교 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다. 기준 숫자(다른 화소 1%, 채널 차이 24 등)는
D38의 추측 값이거나 제 추측이며 설정으로 뺐습니다. 자체 검사·화소 비교 통과는 인쇄소가 받는다는 뜻이 아닙니다.

바꾼 파일: `tools/ds_worker.py`, `tools/render_job.py`, `tools/ds_editable.py`, `tools/make_catalog.py`, `tools/ds_batch.py`,
`tools/ds_config.py`(설정 3개 추가·검사 2줄·함수 1개, 해당 줄만), `tools/compare_pdfx.py`(새), `tools/deploy/ds-worker.env.example`,
`tools/tests/test_render_icc_pin.py`(운영 설정 시험에 STRICT=0 한 줄).
새 시험: `tools/tests/test_worker_overlap.py`, `test_render_font_strict.py`, `test_editable_wave8.py`, `test_batch_list.py`, `test_compare_pdfx.py`.
RENDER_VERSION은 올리지 않았습니다(그림이 바뀌는 수정 없음. 글꼴 검사는 상태만 바꿈).

## 완료한 것

### 1. A43 작업기 짝 점검 (D34 4번) — `ds_worker.py`
- `DS_OVERLAP_ACTION`이 `warn`(또는 `off`)인 작업기는 `run` 시작 때 `GET /api/config`의 `preview.required`를 읽습니다.
  참이면 시작, **거짓이면 시작 거부**(SystemExit, 작업을 하나도 가져오지 않음).
- **옛 서버 호환(안전한 쪽)**: 404·405, JSON이 아님, `preview` 키 없음, `required`가 참/거짓이 아님 → 모두 "필수 아님"으로 보고 거부.
- 시작 때 서버에 닿지 못하면 3번 묻고(2초·4초 간격) 거부. systemd `Restart=always`가 10초마다 다시 띄우므로 서버가 살아나면 저절로 풀립니다.
- 쉬는 동안 한 시간마다 다시 확인해, 서버가 필수를 끄면 작업기가 끝납니다(다시 뜰 때 시작 점검에서 멈춤). 도중 재확인의 연결 오류는 넘깁니다.
- `hold`(기본)면 서버에 묻지 않습니다. `off`도 짝 규칙에 넣은 것은 제 판단입니다(겹침 검사를 아예 끄는 것은 warn보다 약하므로).
- `/api/me`는 로그인이 필요해 `/api/config`(공개)만 씁니다.

### 2. A48 글꼴 (D39 6번)
- ① `ds_editable.py check`: 편집으로 연 칸마다 원본 글꼴을 대응표로 판정(렌더와 같은 규칙: AI는 서버 TTF 파일, PSD는 fc-list 이름).
  - 대체 글꼴로 그려지는 칸(대응표에 없음 / 서버 TTF 없음(노토 CJK) / 서버에 미설치) → **언제나 오류**(D39 5번).
  - 라이선스 미확인(`license_checked:false`) → `DS_FONT_LICENSE_STRICT=1`이면 오류, 0이면 경고(문구에 "0이라 경고").
  - 확인된 글꼴인데 대응표에 `license_checked_at`·`license_source`가 없으면 경고.
  - 칸에 글꼴 정보가 없으면(이번 판 이전에 init한 파일) 라이선스와 같은 규칙(운영 오류). → `init` 다시 실행.
  - `approve`와 `make_catalog --editable`(공개 판정 `published`)이 같은 `check`를 쓰므로 **운영 설정에서는 미확인 글꼴 칸이 있는 상품이 공개되지 않습니다.**
  - 칸에 `font` 키(원본 글꼴 이름)를 새로 둡니다(변환기가 채움. AI는 layers JSON, PSD `add`는 `ds_batch._psd_text_extra`).
- ② `render_job.py`: 새 설정 `DS_FONT_LICENSE_STRICT`. 참이면 검사 항목 `글꼴 라이선스`(바꾼 칸이 있을 때만) — 미확인이면 fail → **hold**,
  모두 확인이면 ok. 미리보기에서는 `blocking`에 나옵니다. 거짓이면 검사 항목을 늘리지 않고 지금처럼 meta 기록만. meta 새 키 `font_license_strict`.
- ③ 작업기 시작 때 한 줄: `알림|경고: 글꼴 라이선스 미확인 9개/전체 9개(인쇄 경로 서버 글꼴 4개 중 4개 미확인: …), DS_FONT_LICENSE_STRICT=1(…)`.
  대응표를 읽지 못하면 경고 한 줄(시작은 막지 않음 — 렌더가 분명한 오류로 실패함).

### 3. A46 (D36 ④, 재승인 수동 2) — `ds_editable.py`
- `preview 파일 상품 --catalog c --out 폴더 --original`: 원래 글자를 그대로 다시 넣은 렌더와 편집 없는 렌더(원본 그대로)를 같은 경로·해상도의
  미리보기 PNG(워터마크 끔)로 만들어 비교. 칸마다(칸 상자+2px)와 페이지 전체의 다른 화소 %, 비교 그림(`<상품>.original-diff.png`, 다른 화소 빨강).
  기준 이하 + 원래 글자 렌더에 보류 사유 없음 → 종료 코드 0, 아니면 1("승인하지 마세요").
- `snapshot 파일 --catalog c --out 새폴더 [--compare 이전폴더] [--only …] [--all]`: 승인이 유효한 상품마다 `sample.png`(긴 예시)·`original.png`
  (원래 글자)와 `snapshot.json`(해시·보류 사유·렌더 판). `--compare`면 해시가 같으면 같음, 다르면 화소 비교 → 달라진 것·새로 생김·없어짐을 보고,
  달라진 것이 있으면 종료 코드 1. 렌더 수정 전후로 한 번씩 돌려 달라진 상품만 다시 보면 됩니다.
- 합성 AI에서는 원래 글자 재입력 결과가 원본과 화소까지 같았습니다(0.0%). 원래 글자 한 글자를 바꾸면 그 칸 3.2%로 잡힘.

### 4. A44 배포·내보내기 쪽 (D35 1·3번)
- `make_catalog.py --editable`이 `catalog_approved.txt`(승인 상품 번호 한 줄에 하나)를 함께 씁니다.
- `ds_editable.py approved-list catalog_public.json [--out 파일 --format txt|csv|json]`. 승인제가 아닌 공개본(template 없음)은 거부.
- `ds_editable.py deploy-assets catalog_public.json --src ds_batch결과 --dest 로컬폴더 [--apply [--prune]]`:
  승인 상품의 `layers/<id>.json`, `preview/<id>.png`, `assets/<id>/…`만 복사. **기본 dry-run**(계획만 출력), `--apply`일 때만 복사
  (바뀐 파일만, 임시 이름 → 바꿔치기, 권한 644). `--prune`(`--apply`와 함께만)은 dest에 남은 **승인되지 않은** 상품 자산(이름 규칙에 맞는 것만)을 지움.
  원격 주소(`host:/…`, `ssh://…`, `//…`), `--src`와 겹치는 폴더, 심볼릭 링크 dest는 거부. 심볼릭 링크 원본 파일은 복사하지 않음. **원격 전송 없음**.
  웹서버로 보내는 일(rsync 등)은 운영자가 합니다.

### 5. A50 `ds_batch.py run --list 파일` (D41 3단계)
- 한 줄에 상품 번호(파일 이름 줄기 → 같은 번호의 AI·PSD 모두, 다른 폴더 사본도) 또는 원본 경로(절대, scan에 준 형태, 원본 폴더 기준 상대).
  빈 줄·`#` 줄 무시, CSV면 첫 칸, 첫 줄이 `상품번호`/`product_id`/`path`/`경로`면 머리줄로 무시.
- 목록 밖 파일은 건드리지 않음. 목록에 있으나 scan 결과에 없는 항목과 이미 처리된 항목(재변환 안 함, `--retry-failed`로 실패만)을 보고.
  `--ext`, `--limit`, `--pilot`과 함께 쓸 수 있음(목록이 먼저). 목록 파일을 못 읽으면 종료 코드 1(이를 위해 `main`이 명령의 반환값을 종료 코드로 씀).

### 6. A51 `tools/compare_pdfx.py` (D38 단계 1)
- `compare_pdfx.py 작업.json… --out 폴더` 또는 `--catalog c --products …` 또는 `--catalog c --editable e --approved --limit 20`.
  `--modes x1a,auto`(기본, x4도 가능), `--dpi 100`, `--csv`, `--json`.
- 같은 작업을 `DS_PDFX`만 바꿔 렌더(결과 PDF는 `--out/<규격>/…`에 남김) → 표: 규격, 상태, 실제 모드, PDF 버전, 투명도, 벡터 유지, 크기 MB, 시간 초,
  다른 화소 %(첫 규격 기준, Ghostscript png16m 같은 dpi), 판정, 비고(pdfx_why·보류 사유). 비교 그림 `<작업>.x1a-vs-auto.diff.png`.
- 카탈로그·작업의 상품별 `pdfx` 덮어쓰기는 지웁니다(두 규격이 같아지지 않게). 종료 코드: 전부 같음 0, 아니면 1, 사용법 오류 2.

## 설정·사용법 변경
| 환경변수 | 기본값 | 설명 |
|---|---|---|
| `DS_FONT_LICENSE_STRICT` | `auto` | D39: 1 = 미확인 글꼴로 바꾼 칸 보류 + check 오류, 0 = 기록·경고만. auto = `DS_ICC_DEV=1`이면 0, 아니면 1(운영 1, 개발 0) |
| `DS_COMPARE_TOL` | `24` | 그림 비교에서 "다른 화소"로 보는 채널 차이 |
| `DS_COMPARE_MAX_PCT` | `1.0` | 다른 화소 % 기준(preview --original은 칸 상자, snapshot·compare_pdfx는 페이지) |

- 작업기 환경 파일 예시에 `DS_OVERLAP_ACTION`, `DS_FONT_LICENSE_STRICT` 설명 추가.
- 새 명령: `ds_editable.py preview --original`, `snapshot`, `approved-list`, `deploy-assets`; `ds_batch.py run --list`; `compare_pdfx.py`.
- 새 출력 파일: `catalog_approved.txt`(make_catalog --editable).
- editable.json 칸 새 키 `font`. 지문(fingerprint)에 글꼴 이름이 들어갑니다(글꼴 정보가 없는 옛 칸은 예전 지문 그대로).
  **이번 판으로 `init`을 다시 돌리면 이미 승인된 상품도 "목록 바뀜"으로 승인이 한 번 풀립니다**(글꼴 확인이 새로 필요하므로 의도함).

### 대응표(`ds-editor/fonts.json`, 편집기 담당 소유)에 필요한 키 형식 — 제가 고치지 않았습니다
```json
{"id": "nanum-gothic", …, "license": "SIL OFL 1.1", "license_checked": true,
 "license_checked_at": "2026-12-10", "license_source": "https://…(배포처 공식 라이선스 문서 주소)"}
```
- `license_checked_at`: 사용자가 확인한 날짜(YYYY-MM-DD 문자열), `license_source`: 읽은 공식 문서 주소 또는 출처 설명(문자열).
- 읽는 쪽(`ds_editable.font_status`)은 키가 있으면 쓰고 없어도 동작합니다(확인된 글꼴인데 없으면 check 경고만). `ds_config._check_font_table`은 모르는 키를 거부하지 않습니다.
- 첫 공개(D39 4번) 전에는 나눔고딕·나눔명조를 사용자가 확인해 `true`로 바꿔야 운영 설정에서 승인·공개가 됩니다.

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `ds_queue.py`(대기열 담당): `/api/templates/<상품>/preview`가 공개 카탈로그의 `template == 'pending'` 상품에도 파일만 있으면 200을 줍니다
   (`template_routes`의 preview 분기는 `template_entry`만 확인). D35 2·3번대로 승인 전이면 404를 주세요. `deploy-assets --prune`으로 파일이 없으면
   지금도 404이지만, 웹서버 폴더를 손으로 채운 경우를 막으려면 코드에서도 막는 편이 안전합니다.
2. `ds_queue.py`: 작업기 짝 점검은 `GET /api/config`의 `preview.required`(지금 있음)를 읽습니다. 이 키의 이름·형식(참/거짓)을 바꾸지 마세요.
3. `tools/README.md`·`docs/TODO.md`: 위 명령·설정 표 반영(진행자).
4. `ds-editor/fonts.json`: 위 키 형식(사용자 확인 뒤).

## 남은 것
- D38 단계 1을 실제 승인 AI 템플릿 20개로 돌리는 일(실제 원본이 없어 못 함). 사람이 5개를 나란히 보는 것도 남음.
- 대응표의 글꼴 항목이 바뀌면 승인을 자동으로 무효로 하는 것(D36 재승인 수동 1)은 하지 않았습니다(승인 지문 공식을 바꾸면 기존 승인이 모두 풀려서). 지금은 수동.
- `preview --original`은 편집으로 연 칸만 다시 넣습니다. 200자에서 잘린 원래 글자는 정확히 재현하지 못한다고 알리기만 합니다.
- PSD 상품의 `preview --original`·`snapshot`은 합성 시험이 없습니다(코드 경로는 같음, Chromium 필요).

## 가정
- 옛 서버(값을 주지 않음)·응답 형식 이상은 "미리보기 필수 아님"으로 봅니다(작업기가 멈추는 쪽이 안전).
- `DS_FONT_LICENSE_STRICT`의 auto를 `DS_ICC_DEV`에 묶었습니다(운영 장비는 ICC 고정이 필수라 DS_ICC_DEV가 없음 = 운영).
- 화소 비교 기준 1%·채널 차이 24는 추측(D38 단계 1의 "1% 미만"을 그대로 씀). 칸 상자 기준은 상자 + 2px.
- 배포 자산 구조는 `ds_queue.py` 주석의 `layers/<id>.json, assets/<id>/<파일>, preview/<id>.png`를 따랐습니다.

## 걱정되는 것
1. **합성 투명 AI에서 x1a(평탄화)와 auto/x4(투명도 유지)의 결과 색이 다릅니다.** 반투명 사각형이 겹친 부분이 x4에서 더 어둡게 그려져
   다른 화소 약 20%(100dpi, Ghostscript와 poppler 둘 다 같은 방향: 겹친 곳 RGB 약 (103,112,135) 대 (71,85,115)). 혼합 색 공간(평탄화는 RGB→CMYK 전,
   유지본은 CMYK 페이지에서 혼합) 차이로 보이며 원인은 확인하지 않았습니다. D38 단계 1에서 바로 걸릴 문제라 auto 전환 전에 렌더 담당이 봐야 합니다
   (`test_compare_pdfx.py`가 이 차이를 "다름"으로 드러나는지 확인합니다 — 원인을 고치면 그 시험의 마지막 줄을 바꾸세요).
2. 운영 설정에서는 지금 대응표가 전부 미확인이라 **글자를 바꾼 모든 발급이 hold**되고, `make_catalog --editable`이 공개하는 상품이 0개가 됩니다(의도된 D39 동작).
   첫 공개 전에 사용자의 글꼴 확인(Q13)이 꼭 필요합니다.
3. 작업기 짝 점검의 한 시간 재확인으로 서버 설정이 바뀌면 작업기가 끝나고 systemd가 10초마다 다시 띄우며 같은 오류를 남깁니다(ICC 점검과 같은 방식).

## 확인하지 못한 것
- 실제 원본·실제 웹서버·실제 인쇄소 결과. 미리보기 비교가 실제 글꼴(나눔 외)에서 얼마나 다른지는 모릅니다(합성 파일은 렌더와 같은 TTF라 0%).
- systemd에서 시작 거부가 실제로 반복되는 모습(로컬에서 SystemExit까지만 시험).

## 실행 기록
- 새 시험 32개 통과: test_worker_overlap 11, test_render_font_strict 4, test_editable_wave8 8, test_batch_list 4, test_compare_pdfx 5.
- 전체(tools/tests, 13분): 978 통과, 1 실패, 2 건너뜀. 실패 1건은 test_render_icc_pin(운영 설정에서 auto→STRICT=1로 미확인 글꼴 편집이 보류됨)이라
  그 시험에 `DS_FONT_LICENSE_STRICT=0`을 넣어 고침(다시 8개 통과). 다른 에이전트 파일의 시험도 모두 통과.
