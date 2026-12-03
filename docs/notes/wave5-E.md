# wave5-E: 편집기 새 서버 API 전환, A41 자유 모드 그림 서버 보관, E5 글꼴 대응표 (구현 담당 Opus)

작성 2026-12-03. 진행자가 `docs/TODO.md`, `tools/README.md`에 합칠 내용입니다.

바꾼 파일: `ds-editor/app.js`, `ds-editor/index.html`, `ds-editor/style.css`, `ds-editor/config.js`, `ds-editor/fonts.json`, `ds-editor/README.md`,
시험 `tools/tests/test_editor_stub.py`(가짜 서버에 wave5-Q API), `test_editor_real.py`, `test_editor_issue.py`, `test_editor_server.py`,
`test_editor_template.py`, `test_editor_free.py`, 새 `tools/tests/test_editor_wave5.py`(17개). `tools/*.py`, `samples.js`는 고치지 않았습니다.

## 시험
`DS_CHROMIUM=/opt/pw-browsers/chromium PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_editor_*.py` → 결과는 최종 보고 참고(기존 31 + 새 17).
실서버 시험(`test_editor_real.py`)은 **권리 확인 켠 상태(`DS_REQUIRE_RIGHTS_ACK=1`)** 로 돈다(아래 "다른 파일에 필요한 변경" 1).

## 완료한 것

### 1. 새 서버 API로 전환 — 완료
| 항목 | 동작 | 시험 |
|---|---|---|
| ① 권리 확인 | 확인 창에서 "확인"을 누르면 `POST /api/rights {"terms_version"}`(CSRF) → 성공해야 업로드. 판단은 `me.rights.acked`(또는 `required:false`). 판은 `me.rights.terms_version`, 없으면 `config.js` `rightsVersion`(`draft-0`). 409 `rights_version` → 창에 새 판과 "문구가 바뀌었습니다" 안내, 다시 체크해야 함. 업로드가 403 `rights_required` → 확인 창을 다시 띄우고 한 번 더 올림. `me`에 `rights`가 없는 옛 서버는 예전처럼 브라우저 기억. | `test_editor_wave5.py::test_rights_*`(3), 실서버 `test_real_upload_issue_download`(서버 기록 확인) |
| ② 한도 | `me.limits`(로그인) → `config.js` 값을 덮어씀: 도련(선택지 `0..bleed_max_mm` 정수), 크기 %·긴 변·페이지·재단선 여백, 글자 수, 그림 바이트·화소·긴 변, 디자인 바이트·그림 수. 비로그인은 **템플릿 모드를 열 때만** `GET /api/config` 한 번(D17: 그 밖에는 서버 호출 없음). 없거나 형식이 틀린 값은 config.js 값. | `test_limits_from_server`, `test_guest_*` |
| ③ 내 작업함 | `GET /api/jobs?limit=30`(+`next`로 "더 보기"). 줄마다 상태 조회를 하지 않음(목록의 상태·기한·받은 횟수). 다른 기기 작업도 보임. 목록 API가 실패(옛 서버 404 등)하면 예전 방식(브라우저 기록 + 알림 + 줄마다 조회). 전체 목록을 받으면 서버에 없는 브라우저 기록은 정리. | `test_job_list_from_server`, `test_job_list_fallback_when_api_missing`, 실서버(브라우저 기록 지운 뒤 목록) |
| ④ 조회 간격 | `poll_after_sec`(초) → 없으면 `Retry-After` → 없으면 `pollMs`. `null`이면 멈춤(진행 중 상태라도). 429도 `Retry-After`. 0.2초~10분으로 자름. 진행 화면에 "약 N초 뒤 상태를 다시 확인합니다". | `test_poll_follows_server_hint` |
| ⑤ 그림 칸 잠금 | `me.image_edits === false`면 템플릿 그림 칸의 "그림 바꾸기"를 처음부터 끄고 안내("…그림 바꾸기를 잠갔습니다. 글자 칸은 바꿔서 만들 수 있습니다"). 이미 올린 그림이 든 디자인은 그림과 "원래대로"는 그대로. 발급 창을 열 때 `me`를 다시 읽어 풀림/잠김을 맞춤. | `test_image_slot_locked_when_closed`, 실서버 `test_real_issue_rejections` |
| ⑥ 빈 약관 판 | `config.js termsVersion`이 빈 값이면 명세에서 `terms_version` 키를 뺌(화면엔 "(정해지지 않음)"). `me.terms_required`가 참이고 판이 비면 만들기 단추를 막고 안내. | `test_image_slot_locked_when_closed` |

### 2. A41 자유 모드 그림 저장(D28) — 완료
- 로그인 회원이 자유 모드에 JPG·PNG를 넣으면(첨부·끌어 놓기·붙여넣기·그림 교체): 권리 확인(템플릿과 같은 창·같은 기록) → `POST /api/assets`(원본 파일, 템플릿과 같은 함수 `uploadChecked`) → 캔버스는 `/api/assets/<id>/preview`로 표시, 개체에 `dsAssetId`.
- 저장 문서: 자유 모드 `canvas` 안 그림은 `src: "<apiBase>/api/assets/<id>/preview"` + `dsAssetId: "<id>"`(서버 `ASSET_SCAN_RE`가 이 번호로 참조 기록). `data:` 없음.
- **저장 직전 변환**: 캔버스에 `data:` 그림이 남아 있으면(비로그인 때 넣음, JSON 불러오기, 옛 디자인) 서버 저장 직전에 그 그림을 올려 그림 주소로 바꿔 보냄. 같은 그림은 한 번만 올림(창 안 기억). 브라우저 사본(localStorage)은 `data:` 그대로(로그아웃해도 열림).
- 안전하게 브라우저 보관으로 되돌아가는 경우(이유를 화면 위 알림 + 저장 상태 "서버에 저장할 수 없음 — 브라우저에 임시 보관"에 표시, D28 문구): 비로그인, GIF·WEBP, 권리 확인 거절(이번 창에서 다시 묻지 않음), 업로드 거절(4xx: 용량·형식 등, 같은 그림 다시 시도 안 함), 일시 실패(5xx·429·끊김: 재시도), 디자인당 그림 수 초과(`design_max_assets`), `config.js freeUpload:false`. 그림을 지우면 다시 서버 저장되고 알림이 사라짐. **반쪽 저장(그림만 빼고 서버 저장)은 하지 않음.**
- 불러오기: 그림 주소는 주소에서 번호를 다시 읽음(파일의 `dsAssetId`는 믿지 않음). 미리 불러 보고 못 불러온 그림은 빼고 엶 — 비로그인이면 "로그인해야 보입니다", 로그인인데 서버에서 없으면 **그 디자인의 서버 저장을 멈춤**(그림이 빠진 채로 서버 디자인을 덮지 않게). 
- 시험: `test_free_image_uploaded_and_saved_as_asset`, `test_free_data_images_converted_before_save`, `test_free_image_fallbacks_stay_local`, `test_free_asset_design_logged_out_or_missing`, 실서버 `test_real_upload_issue_download` 끝부분(실제 서버가 data:를 거부하므로 저장 성공 = 변환됨).

### 3. E5 글꼴 대응표 — 편집기 쪽 완료 (렌더 쪽 연결은 렌더 담당)
`ds-editor/fonts.json`을 version 2(단일 원천)로 바꾸고 편집기는 이 표만 읽습니다(`app.js`에 글꼴 이름 패턴 없음). 형식은 아래.

## 화면 변경
- 권리 확인 창: 최대 용량이 서버 값, "확인은 회원 계정에 한 번 기록되어 다른 기기에서도 다시 묻지 않습니다(문구가 바뀌면 다시 묻습니다)", 확인 문구 판, 오류·안내 줄(`#rights-msg`). 기록하는 동안 단추 꺼짐.
- 내 작업함: 안내 "내 인쇄 파일 작업입니다(다른 기기에서 요청한 것 포함, 최근 N건)", 줄에 상품·접수 시각·상태(완료면 기한·받은 횟수), "더 보기" 단추.
- 진행 화면: 다음 조회까지 초(`#job-poll`).
- 그림 칸 잠김: 단추 흐림 + 주황 안내, 칸 배경 연회색.
- 발급 창: 약관 판이 비면 "(정해지지 않음)".
- 자유 모드: 그림을 넣을 때 "그림을 올리는 중…", 못 올리면 화면 위 알림에 이유 + D28 보관 안내.
- 화면 사진: `DS_SHOTS`로 `w5-rights`, `w5-rights-409`, `w5-jobs`, `w5-slot-locked`, `w5-free-local`, `real-free-asset`, `real-image-closed`(이제 잠긴 칸).

## 글꼴 대응표 형식 (`ds-editor/fonts.json`, version 2) — 렌더 담당이 `FONT_MAP`을 이것으로 바꿀 때의 기준
```json
{
  "version": 2,
  "default": "noto-sans-kr",          // 편집기 자유 모드 새 글자의 글꼴(항목 id)
  "fallback": "nanum-gothic",         // 대응표에 없는 원본 글꼴을 양쪽 모두 이 글꼴로(서버 글꼴 필수, regular·bold 파일 필수)
  "bold_min_weight": 600,             // 굵기 >= 이 값이면 서버는 bold 파일
  "weight_rules": [{"pattern": "<정규식>", "weight": 100~900}, ...],   // 위에서부터 처음 맞는 것, 없으면 default_weight
  "default_weight": 400,
  "fonts": [
    {"id": "nanum-gothic",            // [a-z0-9-]{1,40}, 유일
     "name": "나눔고딕",               // 편집기 선택 목록에 보이는 이름
     "family": "Nanum Gothic",        // 편집기(브라우저) 글꼴 이름 [A-Za-z0-9 ]{1,40}
     "google": "Nanum+Gothic:wght@400;700;800" | null,   // 웹 글꼴 CSS용(config.js fontCss가 있으면 그것)
     "weights": [400, 700, 800],      // 편집기에서 쓰는 굵기(참고)
     "pick": true,                    // false면 자유 모드 선택 목록에 안 보임(서버 글꼴의 화면 대용 등)
     "match": ["NanumGothic", "Nanum Gothic"],           // 원본(PSD·AI) 글꼴 이름에 대소문자 무시 re.search
     "server": {"family": "NanumGothic",                 // fc-list 이름(PSD/Chromium 경로)
                "regular": "NanumGothic.ttf" | null,     // AI(reportlab) 경로용 TTF 파일 이름(FONT_DIRS에서 찾음)
                "bold": "NanumGothicBold.ttf" | null} | null,   // null = 서버에 없는 글꼴(편집기 전용)
     "license": "SIL OFL 1.1", "license_checked": false}
  ]
}
```
**고르는 규칙(양쪽 같게)** — 원본 글꼴 이름 `n`에 대해:
1. 굵기 = `weight_rules`에서 처음 맞는 `weight`, 없으면 `default_weight`. 굵게 = 굵기 >= `bold_min_weight`.
2. 글꼴 = `fonts`를 **배열 순서대로** 보며 `match` 중 하나라도 `re.search(p, n, re.I)`에 맞는 첫 항목. **인쇄 경로(템플릿 모드·렌더)는 `server`가 null이 아닌 항목만** 본다.
3. 맞는 항목이 없으면 `fallback` 항목, 대체(`font_substituted`) = 참.
4. 서버: 맞은 항목의 `server.family`(Chromium), TTF는 굵게면 `bold`, 아니면 `regular`(null이면 지금처럼 AI 경로는 대체 글꼴 TTF).

파이썬 기준 구현은 `tools/tests/test_editor_wave5.py`의 `ref_map()`이고, 편집기 `window.__ds.mapFont(n, printOnly)`가 같은 결과임을 시험합니다(`test_fonts_editor_matches_reference`).
`test_fonts_server_side_agrees_with_render_font_map`은 지금 `render_job.FONT_MAP`/`is_bold`와 대응표의 서버 쪽 결과가 같음을 확인합니다(읽기만).

지금 표의 항목: 노토 산스(서버 `Noto Sans CJK KR`, TTF 없음), 나눔바른고딕(편집기 화면은 Nanum Gothic, 선택 목록 없음), 나눔고딕(대체), 나눔명조 — 서버 글꼴 있음.
블랙한산스·도현·주아·고운바탕·나눔손글씨 펜 — `server: null`(편집기 자유 모드 전용. 서버에 설치하면 `server`를 채움).

## 다른 파일에 필요한 변경 (제가 고치지 않음)
1. `tools/tests/test_queue_lib.py`(대기열 담당): 편집기 전환이 끝났으므로 `e['DS_REQUIRE_RIGHTS_ACK'] = '0'` 줄과 주석을 지워도 **편집기 실서버 시험은 통과**합니다
   (`test_editor_real.py`가 이미 `DS_REQUIRE_RIGHTS_ACK=1`로 띄워 통과 확인). 다만 `test_worker_assets.py` 등 **작업기 실서버 시험이 `/api/assets`를 직접 부르면** 그 시험이 먼저
   `POST /api/rights`를 하도록 바뀌어야 합니다 — 그 확인은 하지 않았습니다(제 소유 밖).
2. `tools/render_job.py`(렌더 담당, A23): `FONT_MAP`·`FALLBACK`·`BOLD_RE`를 `ds-editor/fonts.json` 읽기로 바꾸기(위 규칙). 차이 두 가지를 알고 바꿔야 함:
   (a) 지금 `BOLD_RE`는 `UltraLight`를 굵게(Ultra) 보지만 대응표는 Light가 먼저라 보통 굵기, (b) `NanumBarunGothic`·`Nanum Gothic`처럼 띄어 쓴 이름도 맞춤.
   점검 명령(표의 서버 TTF·fc-list 존재 확인)과 `font_substituted`를 템플릿 JSON에 싣는 일도 렌더·카탈로그 쪽.
3. `tools/README.md`, `docs/TODO.md`(진행자): 위 내용, wave5-Q "다른 파일에 필요한 변경" 1번 해결, wave3-E 1·2·3·5번 해결.
4. 권리 확인 문구 판: `config.js rightsVersion`(`draft-0`)과 서버 `DS_RIGHTS_TERMS_VERSION`을 같은 값으로(서버 값이 있으면 편집기는 서버 값을 씀).

## 남은 것
- 자유 모드 그림을 올리는 동안 진행 막대는 없음(알림 글과 저장 상태만). 업로드 취소 단추 없음.
- 저장 직전 변환한 그림은 캔버스·브라우저 사본에서는 `data:`로 남음(서버 문서만 그림 주소). 다른 창에서 서버 디자인을 열면 그림 주소로 보임.
- 그림을 지운 자유 디자인의 그림 파일 정리는 서버 규칙(30일) 그대로.
- 렌더 쪽 대응표 연결, 글자 폭 2% 비교 시험(PLAN A23 완료 기준 중 일부)은 렌더 담당.

## 가정
- 비로그인의 `GET /api/config`는 템플릿 모드를 열 때만(D17 "비로그인은 서버를 부르지 않음"을 지키려고). 자유 모드 비로그인은 여전히 서버 호출 0.
- 권리 확인 판 기본값은 `draft-0`(약관 판과 같은 자리 표시). 서버가 판을 정하면 그 값.
- 템플릿 모드(인쇄 경로)에서 서버에 없는 글꼴(주아 등) 이름은 화면도 대체 글꼴(나눔고딕)로 보임 — 인쇄와 같게 하려는 것. 전에는 화면만 원래 글꼴, 인쇄는 대체였음.
- 대체 글꼴을 편집기 화면에서도 나눔고딕으로 바꿈(전에는 노토 산스). 서버 `FALLBACK`과 같게.
- 라이선스 칸은 구글 글꼴 목록 기준으로 적었고 확인하지 않았음(`license_checked: false`). 나눔바른고딕 라이선스는 특히 확인 필요.
- 서버 그림이 빠진 자유 디자인의 서버 저장을 멈추는 것은 "덮어써서 잃는 것"을 막는 쪽을 택한 것(새로 고치면 다시 시도).

## 걱정되는 것
- 저장 직전 변환은 그림 수만큼 업로드하므로 그림 많은 옛 디자인을 처음 열면 첫 저장이 느릴 수 있음(그동안 상태는 "저장 중").
- 권리 확인 창이 자동 저장 중에 뜰 수 있음(브라우저 그림이 있고 아직 확인 전인 로그인 회원, 창마다 한 번).
- 조회 간격은 서버 값을 따르므로 서버가 큰 값을 주면 화면 갱신이 늦게 보임(최대 10분으로 자름).

## 확인하지 못한 것
- 실제 구글 글꼴이 붙은 화면(시험 환경은 외부 차단)에서 나눔고딕 대체 표시.
- 다른 주소(apiBase가 다른 출처, CORS)에서 자유 모드 그림 주소 저장·복원.
- 작업기 실서버 시험을 권리 확인 켠 채로 돌리는 것(위 1번).
