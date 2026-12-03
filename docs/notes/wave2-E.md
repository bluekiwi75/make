# wave2-E: 편집기 A25 템플릿 모드·편집 명세, A24 서버 템플릿 불러오기(편집기 쪽), A26 자동 저장·내 디자인(편집기 쪽)

작성 2026-12-03, 구현 담당(Opus). 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.
바꾼 파일: `ds-editor/app.js`, `ds-editor/index.html`, `ds-editor/style.css`, `ds-editor/README.md`, 새로 `ds-editor/config.js`, `ds-editor/fonts.json`,
시험 `tools/tests/test_editor_stub.py`(가짜 서버·도우미, 시험 없음), `test_editor_free.py`, `test_editor_template.py`, `test_editor_server.py`, `test_editor_real.py`(실제 ds_queue.py와 통합).
`samples.js`, `tools/*.py`는 고치지 않았습니다.

## 완료한 것

| 항목 | 상태 | 증명하는 시험 |
|---|---|---|
| A25 템플릿 모드·편집 명세 | 완료(그림 칸은 화면 미리보기까지, 업로드는 A27) | `test_editor_template.py::test_template_mode_offline_sample`, `::test_template_image_slot_offline` |
| A24 서버 템플릿 불러오기 | **편집기 쪽 완료**, 서버 API는 아래 계약으로 대기열 담당에게 넘김 | `::test_server_template_member`, `::test_server_template_not_found_and_bad_ids`, `::test_guest_gets_preview_only` |
| A26 자동 저장·내 디자인 | **편집기 쪽 완료**(A22 실제 API 대신 계약대로 만든 스텁으로 시험) | `test_editor_server.py` 9개 |
| REVIEW E5 글꼴 | 일부: 글꼴 목록을 `fonts.json`으로 분리, 웹 글꼴 주소를 설정으로(`fontCss`), 불러오기 실패 시 안내. 글꼴 파일 자체 제공(구글 없이)과 서버 대응표 통일은 A23 | `test_editor_free.py::test_font_failure_notice_E5` |
| REVIEW E6 저장소 넘침 | 완료: 넘치면 알림, 비우면 사라짐 | `::test_storage_full_notice_E6` (실제로 localStorage를 가득 채워 확인) |
| REVIEW E7 실행 취소 메모리 | 완료: 기록에서 그림을 번호로 바꿔 한 벌만 보관, 기록 총량 상한(설정) | `::test_undo_memory_pool_E7` (2MB 넘는 그림 + 기록 16개 → 기록 총량 < 그림의 1/4) |
| REVIEW E8 외부 주소 | 완료: 불러온 JSON·서버 디자인·템플릿의 그림 주소는 데이터 주소(png/jpeg/gif/webp)와 같은 서버의 `/api/templates/`·`/api/assets/`만. 패턴 채우기·배경 그림 외부 주소·모르는 개체 종류 제거 | `::test_external_urls_blocked_E8`, `::test_server_template_not_found_and_bad_ids` |
| REVIEW E9 그림 화소 수 | 완료: 디코딩 전에 파일 머리에서 형식(PNG/JPEG/GIF/WEBP, 템플릿 칸은 PNG/JPEG만)과 크기(20MB, 긴 변 10,000px, 5천만 화소) 확인 | `::test_image_attach_limits_E9` |

시험 결과(이 환경): `DS_CHROMIUM=/opt/pw-browsers/chromium PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_editor_*.py` → 아래 "시험" 절.

## 화면 사용법

- **자유 모드**(기본): 지금까지와 같음. "샘플 가져오기 ▾"의 "자유 편집으로 가져오기"도 그대로.
- **템플릿 모드**: `index.html?product=677252W` 또는 "샘플 가져오기 ▾ → 템플릿 모드로 열기".
  - 위 막대에 "템플릿 모드 · 상품번호" 표시. 도구 막대(추가)·크기·레이어·속성 패널·그룹 해제·삭제는 숨김.
  - 오른쪽 "편집할 수 있는 칸"에 번호가 붙은 입력란. 캔버스에는 같은 번호의 점선 테두리. 캔버스 칸을 누르면 해당 입력란으로 갑니다.
  - 편집 가능 칸 외의 개체는 선택되지 않고, 편집 칸도 이동·크기·회전·삭제·글꼴·색 변경 불가(끌기·Delete·화살표 시험).
  - 글자 수: 200자(코드 포인트, NFC 기준 = 서버와 같은 셈). 넘으면 잘라 내고 안내. 제어 문자·방향 바꾸는 문자는 지움. 원래 한 줄인 칸은 줄바꿈 불가.
  - 넘침: 서버 규칙(`render_job.py`: 원래 폭보다 길면 최대 60%까지 줄이고, 그래도 2% 넘게 길면 넘침)과 같은 계산을 편집기 글꼴로 해서,
    줄어드는 경우 "N%로 줄여 넣습니다", 넘치는 경우 빨간 경고 + 칸 테두리 빨강. 화면도 그 비율로 그립니다(AI: 가로 비율, PSD: 글자 크기).
  - 그림 칸(PSD): "그림 바꾸기"(PNG/JPEG) → 칸을 채우도록 맞추고 칸 밖은 잘라 냄, "원래대로". **업로드(A27) 전이라 화면 미리보기용**이며 명세·저장에 들어가지 않는다고 칸에 표시.
  - "편집 명세" 단추: 편집 명세 v1 JSON(`{"spec_version":1,"product_id",["design_id"],"edits"}`)을 내려받음. 크기·인쇄 옵션은 A28 발급 화면에서 붙일 것.
  - "자유 모드로": 확인 뒤 모든 개체를 풀어 자유 편집(발급 불가).
- **저장 JSON**(`편집 JSON`): `{"app":"ds-editor","version":2,"mode","product_id","width","height","canvas","edits"}`.
  템플릿 모드는 원본 레이어를 싣지 않고 `canvas: {"ds_template": {"source":"server"}}`(묶인 샘플이면 `{"source":"sample","sample_id"}`)만 넣어, 열 때 템플릿을 다시 받아 편집분을 얹습니다.
  (A22 실제 서버가 문서 키를 8개로 제한하고 `canvas`를 객체로 요구해서 이렇게 맞췄습니다.)
  옛 `version: 1` 파일은 자유 모드로 열림(시험).
- **로그인 회원**(같은 주소에 `ds_csrf` 쿠키가 있을 때만 서버를 부름): 위 막대에 저장 상태
  ("저장 대기 / 저장 중… / 저장됨 / 저장 실패 — 브라우저에 임시 보관 / 다른 곳에서 수정됨 / 서버에 저장할 수 없음 — 브라우저에 임시 보관")와 "내 디자인" 단추.
  - 처음 변경 5초 뒤 `POST /api/designs`로 만들고 주소를 `?design=<id>`로 바꿈. 이후 `PUT`. 계속 편집해도 첫 변경 30초 안에 한 번은 보냄. 창을 닫을 때 한 번 더(keepalive).
  - 네트워크가 끊기면 "저장 실패 — 브라우저에 임시 보관", 브라우저 사본에 `dirty: true`로 남고, 다시 연결되면(`online` 사건) 또는 15초마다 다시 보냄.
    창을 닫았다가 같은 디자인을 다시 열면 브라우저 사본을 살려 올림(서버 rev가 같을 때). 서버 rev가 바뀌었으면 충돌 창.
  - 충돌(409): "서버 것 불러오기 / 내 것으로 덮어쓰기"(덮어쓰기는 `force: true`).
  - 내 디자인: 미리보기(템플릿 미리보기 또는 `thumb_url`), 이름, 수정일 / 열기, 이름 바꾸기, 복제, 버전(되돌리기), 삭제(확인 창). "현재 상태를 버전으로 남기기"(이름 입력).
  - 자유 모드에 브라우저에서 넣은 그림(data: 주소)이 있으면 서버로 보내지 않고 "서버에 저장할 수 없음"(서버가 data:를 거부하므로, A22). 브라우저 사본은 유지.
- **비로그인**: 서버 호출 없음(시험: 편집 후 6초 동안 /api 요청 0). `?product=`가 있으면 공개 미리보기 한 장(`/api/templates/<id>/preview`)만 받아 "로그인한 회원만 편집" 안내.
  미리보기가 없고(정적 서버) 묶인 샘플에 그 상품이 있으면 샘플 템플릿으로 열림(서버 없는 시험용). 파일(file://)로 열면 서버를 부르지 않고 샘플만.
- 설정 `ds-editor/config.js`: `apiBase`(기본 같은 주소), `useServer`, `loginUrl`, `fontCss`, 자동 저장 지연·최대 대기·재시도, 그림 한도, 기록 상한. 비밀값 없음.
- 시험용 창 함수 `window.__ds`: `getEdits()`, `getSpec()`, `getEditIssues()`, `getDoc()`, `getMode()`, `flushSave()`, `server()`, `histInfo()`, `setTemplateText(name, text)`.

## 필요한 서버 API 계약 (대기열 담당이 `tools/ds_queue.py`에 만들 것)

공통: 회원 인증은 지금처럼 `ds_session` 쿠키, 쓰기(POST/PUT/DELETE)는 `X-CSRF-Token` 헤더(편집기는 `/api/me`의 `csrf` 또는 `ds_csrf` 쿠키 값을 보냄).
오류 본문은 `{"error": "한국어 문장", "code": …}` — 편집기는 `error`를 160자까지 글자 그대로 보여 줌(HTML 해석 안 함). 응답은 모두 `Cache-Control: no-store`, 그림은 `X-Content-Type-Options: nosniff`.
**편집기 정적 파일과 API를 같은 주소(출처)로 제공**하는 것을 전제로 합니다(쿠키 `ds_csrf`를 스크립트가 읽어 로그인 여부를 판단, CORS 불필요). 다른 주소로 두려면 CORS(자격 증명) 설정이 필요하고, 그때는 편집기가 시작할 때 `/api/me`를 항상 부릅니다.

### A24 템플릿 (`catalog_public.json` + ds_batch 결과의 `layers/`, `assets/`, `preview/`)
| 요청 | 인증 | 응답 |
|---|---|---|
| `GET /api/templates/<product_id>` | 회원 | 200 JSON (아래). 없는 번호 404. 비로그인 401 |
| `GET /api/templates/<product_id>/assets/<file>` | 회원 | 200 `image/png`(또는 jpeg), `nosniff`, `Cache-Control: private` |
| `GET /api/templates/<product_id>/preview` | **공개** | 200 `image/png` 작은 미리보기(`preview/<layers_id>.png`, 긴 변 800px 이하). 없으면 404 |

템플릿 JSON:
```json
{"product_id": "30004063_2", "w": 1000, "h": 167,
 "trim_mm": [254.0, 42.4], "category": "large", "sizes_mm": [[254.0, 42.4]],
 "editable": {"texts": ["summer", "dream"], "images": ["Layer 4"]},
 "layers": [ … ds_batch layers/<layers_id>.json 의 layers 그대로 … ],
 "font_substituted": false}
```
- `layers[].src`(그림 레이어)는 **`assets/<파일>.png` 상대 주소만**(편집기 허용 형식: `^assets/(?:[A-Za-z0-9_-]{1,64}/)?[A-Za-z0-9_-]{1,64}\.(png|jpe?g)$`).
  ds_batch가 쓰는 `assets/<layers_id>/<n>.png`를 그대로 줘도 되고 `assets/<n>.png`로 줄여도 됩니다. 데이터 주소·절대 주소는 편집기가 버리고 "차단" 안내를 띄웁니다.
- 서버는 `<product_id>` → `catalog_public.json`의 `layers_id` → `layers/<layers_id>.json`으로만 찾고, 그림 요청도 `assets/<layers_id>/` 안의 파일만 줌.
  `<product_id>`는 `^[0-9A-Za-z][0-9A-Za-z_.-]{0,39}$`이고 `..`가 없어야 함(편집기는 이 밖이면 요청하지 않음). 경로 조작(`../`, 절대 경로, `%2e`, `%2f`, 역슬래시, 심볼릭 링크)은 404 — 서버 시험 필요(편집기 시험 범위 밖).
- `editable`은 공개 카탈로그의 값. 같은 이름 개체가 레이어에 둘 이상이면 편집기가 그 칸을 편집 불가로 둡니다.
- `font_substituted`(A23)가 참이면 편집기가 "원본 글꼴 일부가 대체 글꼴로 표시·인쇄됩니다"를 띄웁니다.
- 원본 경로(`sources`)는 절대 넣지 말 것. AI 레이어 JSON에 벡터 도형 전체가 들어가는 문제(REVIEW E4)는 그대로임 — 사업 판단 필요.

### A26 디자인 (A22: 이미 `ds_queue.py`에 있음 — 편집기를 실제 서버에 붙여 시험함, `test_editor_real.py`)
아래 표는 처음 쓴 계약 초안이고, 편집기는 **실제 A22 응답 모양**(`docs/notes/wave2-C.md`: 시각은 `updated`/`created` 유닉스 초, 409는 `code:"conflict"`,
`rev`, `updated`, `updated_at`, 101번째 디자인은 409 `design_limit`, 버전 번호 `v`는 정수)도 그대로 받습니다. 초안과 다른 점은 편집기가 양쪽을 다 받으므로 서버를 고칠 필요는 없습니다.
| 요청 | 본문 | 응답 |
|---|---|---|
| `GET /api/designs` | | `{"designs": [{"id","name","rev","updated_at","mode","product_id", "thumb_url"(선택)}]}` 최근 수정 순 |
| `POST /api/designs` | `{"name", "doc"}` | 201(또는 200) `{"id","rev","updated_at"}` |
| `GET /api/designs/<id>` | | `{"id","name","rev","updated_at","doc"}` |
| `PUT /api/designs/<id>` | `{"rev", "doc"?, "name"?, "force"?}` — `doc`·`name` 중 하나 이상 | 200 `{"id","rev","updated_at"}` / rev 다르고 `force` 아니면 **409 `{"error","code":"rev_conflict","rev","updated_at"}`** |
| `DELETE /api/designs/<id>` | | 200 `{"ok":true}`(204도 받음) |
| `GET /api/designs/<id>/versions` | | `{"versions": [{"v","kind":"auto"|"named","name","created_at"}]}` 최근 순 |
| `POST /api/designs/<id>/versions` | `{"name"}` | 201 `{"v"}` / 11번째 이름 붙인 버전 400(`error` 문장을 편집기가 보여 줌) |
| `POST /api/designs/<id>/versions/<v>/restore` | `{}` | 200 `{"id","rev","updated_at"}` (되돌리기 전 상태는 자동 저장 버전으로 남기는 것을 권장) |

- `id`: `^[A-Za-z0-9_-]{1,64}$`. **편집 명세의 `design_id`(ds_spec `D[0-9A-Za-z]{8,40}`)와 같게 `D` + 무작위 영숫자 16자 이상으로 발급해 주세요** — 형식이 다르면 편집기는 명세에 `design_id`를 넣지 않습니다.
- `rev`: 정수(편집기는 받은 값을 그대로 돌려보냄). `updated_at`: ISO 8601(UTC) 문자열 또는 유닉스 초.
- 이름 바꾸기는 `PUT {rev, name}`(doc 없음)으로 합니다. 이름도 rev를 올리면 열린 편집기는 응답의 rev로 갱신합니다.
- `doc`: `{"app":"ds-editor","version":2,"mode":"template"|"free","product_id"(자유 모드는 null),"width","height","canvas","edits"}` — PLAN A22 키 그대로.
  템플릿 모드의 `canvas`는 `{"ds_template":{…}}`뿐. 409 `design_limit`(101번째)은 충돌 창이 아니라 "서버에 저장할 수 없음"으로 보여 줍니다.
- 404(남의 디자인 포함): 편집기는 "서버에서 이 디자인이 지워졌습니다"를 띄우고 다음 변경 때 새 디자인으로 만듭니다.
- 401: 편집기는 로그인 만료로 보고 서버 저장을 멈추고 브라우저에만 보관.
- 400/413 등 그 밖의 4xx: "서버에 저장할 수 없음"으로 표시하고 다시 보내지 않음(다음 변경 때 다시 시도). 5xx·네트워크 오류: 15초마다·연결 회복 시 재시도.
- 선택(없어도 됨): `thumb_url` — 같은 서버의 `/api/…` 그림 주소만 표시합니다. 편집기는 아직 썸네일을 올리지 않습니다(필요하면 `PUT /api/designs/<id>/thumb` 같은 별도 주소를 정해 주세요).
- 그림 칸(A27): 편집기는 `edits.images[{name, asset_id}]`의 그림을 `GET /api/assets/<asset_id>/preview`로 그립니다(A20 계약 그대로).

## 다른 파일에 필요한 변경

- `tools/ds_queue.py`(대기열 담당): 위 템플릿 3개 주소 + 디자인 API(A22 진행 중). 편집기 정적 파일 제공(같은 출처) 또는 앞단 프록시에서 `/`→`ds-editor/`, `/api`·`/auth`·`/d`→대기열로 묶는 설정 예시.
  `catalog_public.json`, ds_batch 결과 폴더 위치를 설정(`DS_CATALOG_PUBLIC`, 새로 `DS_TEMPLATE_DIR` 등)으로.
- `tools/tests/test_templates.py`(대기열 담당): 경로 조작 404, 비로그인 401·미리보기 200, 남의 디자인 404.
- `docs/TODO.md`, `tools/README.md`(진행자): 이 메모의 사용법·설정 반영. `ds-editor/README.md`는 제가 고쳤습니다.
- A23(글꼴 대응표): `ds-editor/fonts.json`에 `server`, `license` 자리만 만들어 둠(비어 있음). `mapFont`의 이름 패턴은 아직 `app.js`에 있음 — A23에서 `fonts.json`으로 옮기고 `render_job.py`와 함께 읽게 할 것.

## 남은 것

- A27(그림 업로드 연결): 템플릿 칸의 그림은 화면 미리보기만. 업로드·`asset_id`·권리 확인·유효 해상도 경고 없음.
- A28(발급 화면): 명세의 `size`, `print`, `terms_version`은 편집기가 아직 넣지 않음.
- E5: 웹 글꼴 파일을 직접 두는 일(구글 글꼴이 막힌 환경 대비)은 안 함 — `config.js`의 `fontCss`로 바꿀 수 있게만 함. 실제 글꼴 폭 일치는 A23.
- 디자인 목록의 썸네일 업로드 없음(템플릿 디자인은 템플릿 미리보기로 대신).
- 디자인 API는 실제 `ds_queue.py`로 한 번 끝까지 시험(`test_editor_real.py`: 자동 저장 생성, 두 창 409 → 덮어쓰기, 목록·이름 바꾸기·이름 붙인 버전·되돌리기, 자유 모드 저장).
  템플릿 API(A24)는 실제 서버에 아직 없어 그 시험에서도 가짜를 씁니다. 그 밖의 세부(오프라인, 재시도, 삭제, 복제)는 스텁으로만 시험.
  `ds_queue.py`를 다른 담당이 고치는 중 시작이 안 되면 이 시험은 마지막 커밋 판으로 돌고 그 사실을 출력합니다(한 번 그랬음: `KeyError: 'expiry_notice_sec'`, 다음 실행에서는 작업 사본으로 통과).
- 브라우저 임시 사본은 디자인 하나만 보관(가장 최근). 여러 디자인을 번갈아 끊긴 채 고치면 앞의 것은 서버에 있는 것까지만 남음.
- 오프라인 샘플 템플릿(PSD)은 "이름이 하나뿐인 그림"을 모두 그림 칸으로 보므로 큰 배경 그림도 칸이 됨(시험용 표시일 뿐, 서버 템플릿은 카탈로그의 `editable`을 따름).

## 가정

- 편집기와 API는 같은 출처에 둔다(D22 앞단 프록시). `ds_csrf` 쿠키는 스크립트가 읽을 수 있다(wave1-C 그대로).
- 넘침 계산은 서버 규칙(60%, 2%)과 같은 공식을 쓰되 **글자 폭은 편집기 글꼴로 잰 비율**입니다. 서버 글꼴과 폭이 다르면 경고가 실제와 몇 % 어긋날 수 있음(A23의 2% 일치 기준이 맞춰지면 해소).
- 줄바꿈: 원래 글자에 줄바꿈이 있는 칸만 여러 줄 입력을 허용. 서버 AI 렌더(`textOut`)가 줄바꿈을 그리지 못하는 점은 확인하지 않음.
- 저장 상태 문구에 "저장 대기"(5초 기다리는 중)와 "서버에 저장할 수 없음"을 PLAN의 세 가지 외에 더했습니다.
- 디자인 이름 기본값: 템플릿은 "<상품번호> 디자인 YYYY-MM-DD", 자유 모드는 "새 디자인 YYYY-MM-DD".

## 시험
- `DS_CHROMIUM=/opt/pw-browsers/chromium PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_editor_*.py` → **21개 통과**, 약 150초, 2회 연속 통과.
  (free 6, template 5, server 9, real 1). `DS_CHROMIUM`을 틀린 경로로 주면 21개 모두 "편집기 브라우저 시험 건너뜀: DS_CHROMIUM 경로에 Chromium 없음"으로 건너뜀.
- `test_editor_real.py`는 `tools/tests/test_queue_lib.py`의 `QServer`(실제 `ds_queue.py`)를 띄우고 가짜 서버가 `/api/me`, `/api/designs…`를 넘깁니다.
- 화면 사진: `DS_SHOTS=폴더`를 주면 `free-sample`, `tpl-offline-*`, `tpl-server-psd`, `tpl-psd-image-slot`, `tpl-guest-preview`, `srv-*`를 남김. 사진으로 확인한 것: 편집 칸 번호 테두리 위치, 넘침 빨간 표시, 충돌 창, 내 디자인 목록, 끊김 상태 문구.
- 시험 환경은 외부 요청을 모두 막으므로 구글 글꼴이 안 들어와 "웹 글꼴을 불러오지 못해" 안내가 항상 뜹니다(그 자체가 E5 시험). 실제 글꼴로 본 모습은 확인하지 못했습니다.
