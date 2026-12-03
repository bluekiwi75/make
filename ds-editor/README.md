# 디스(DS) 편집기 (경량 웹 편집기)

Fabric.js 기반 편집기입니다. 서버 없이도 동작하고(자유 모드·묶인 샘플), 로그인 회원은 대기열 서버에서 템플릿을 받고 디자인을 자동 저장합니다.

실행: `cd ds-editor && python3 -m http.server 8000` 후 http://localhost:8000 접속 (서버 API 없이 자유 모드·샘플만)

## 두 가지 모드 (DECISIONS D13)
- **자유 모드**(기본): 텍스트·도형·이미지, 한글 글꼴, 색/테두리/투명도, 레이어 순서, 복제/삭제, 실행 취소/다시(Ctrl+Z / Ctrl+Y),
  크기 프리셋, PNG 저장, 편집 JSON 저장/불러오기. 인쇄 발급은 할 수 없습니다.
- **템플릿 모드**(`?product=상품번호` 또는 "샘플 가져오기 → 템플릿 모드로 열기"): 운영자가 정한 "편집 가능 칸"의 글자 내용만 오른쪽 폼에서 바꿉니다.
  위치·크기·글꼴·색은 잠기고, 글자 수(200자)와 넘침(서버가 60%까지 줄여도 넘치는지)을 입력할 때 알려 줍니다.
  "편집 명세" 단추로 편집 명세 v1(`docs/PLAN.md` 2.1) JSON을 만듭니다.
  그림 칸(A27): 로그인 회원은 처음 한 번 권리 확인(서버에 기록, `POST /api/rights`) 뒤 JPG·PNG(20MB)를 `/api/assets`로 올리고, 캔버스는 서버 미리보기 주소로 그리며 명세·저장에는 `asset_id`만 들어갑니다.
  서버가 그림 바꾸기 발급을 닫아 두었으면(`me.image_edits: false`) 그림 칸은 처음부터 잠기고 안내가 보입니다.
  넣은 칸 기준 유효 해상도가 150ppi 미만이면 경고합니다. 비로그인은 화면 미리보기만(명세에 안 들어감).
  "인쇄 파일 만들기"(A28): 확인 창(바꾼 내용, 크기·도련·재단선, 남은 건수, 약관 자리 표시 동의) → 접수 → 진행 상태(서버의 `poll_after_sec` 간격) → 다운로드 확인 화면 링크.
  "내 작업함"은 서버의 내 작업 목록(`GET /api/jobs`, 다른 기기에서 요청한 것 포함).

## 저장
- 편집 JSON: `{"app":"ds-editor","version":2,"mode","product_id","width","height","canvas","edits"}`. 템플릿 모드는 `canvas: null`이고 편집분만 싣습니다. 옛 version 1 파일은 자유 모드로 열립니다.
- 브라우저 자동 보관(localStorage). 공간이 모자라면 화면 위에 알림이 뜹니다.
- 자유 모드 그림(A41, D28): 로그인 회원의 JPG·PNG는 서버에 올리고 저장 문서에는 그림 주소(`/api/assets/<id>/preview`, `dsAssetId`)만 넣습니다.
  브라우저 그림(data:)이 남아 있으면 서버 저장 직전에 올려 바꿉니다. GIF·WEBP·업로드 실패·한도 초과·권리 확인 거절이면 그 디자인은 브라우저에만 보관하고 이유를 알립니다.
- 로그인 회원(같은 주소에 `ds_csrf` 쿠키가 있을 때): 변경 5초 뒤 서버 저장(계속 편집해도 30초 안에 한 번), 끊기면 브라우저에 임시 보관 후 다시 연결되면 저장,
  다른 창과 충돌하면 "불러오기 / 덮어쓰기" 선택. "내 디자인"에서 열기·이름 바꾸기·복제·삭제·버전 되돌리기. 비로그인은 서버를 부르지 않습니다.
- 필요한 서버 API는 `docs/notes/wave2-E.md`, `docs/notes/wave3-E.md`에 있습니다.

한도(크기·도련·글자 수·그림·디자인)는 서버가 주는 값(`/api/me`의 `limits`, 비로그인 템플릿 모드는 `/api/config`)을 쓰고, `config.js` 값은 그 대비용입니다.

## 설정 (`config.js`, 비밀값 넣지 말 것)
`apiBase`(대기열 주소, 기본 같은 주소), `useServer`, `loginUrl`, `fontCss`(웹 글꼴 CSS 주소, 기본은 `fonts.json`으로 만든 구글 글꼴 주소),
자동 저장 지연·최대 대기·재시도, 그림 한도(20MB, 긴 변 10,000px, 5천만 화소), 실행 취소 기록 상한,
발급 화면의 `termsVersion`(자리 표시 `draft-0`, 빈 값이면 요청에서 뺌. 서버가 `terms.version`을 주면 서버 값, `terms.ready=false`면 "약관 준비 중" — D40), `rightsVersion`(권리 확인 문구 판), `termsText`, `termsUrl`, `contactUrl`, `pollMs`(5초, 서버 힌트 우선), `minUploadPpi`(150),
크기·도련 범위와 `designMaxBytes`·`designMaxAssets`(서버 값 우선), `freeUpload`(자유 모드 그림 올리기).

## 글꼴
`fonts.json`(version 2)은 편집기와 서버 렌더가 함께 쓰는 글꼴 대응표(단일 원천)입니다: 원본 글꼴 이름 패턴 → 편집기 글꼴·서버 글꼴(fc-list 이름, 보통·굵은 TTF),
굵기 규칙, 대체 글꼴, 라이선스. 형식과 고르는 규칙은 `docs/notes/wave5-E.md`. 웹 글꼴을 불러오지 못하면 화면 위에 알림이 뜹니다.
렌더 쪽(`render_job.py`의 `FONT_MAP`)을 이 파일 읽기로 바꾸는 일은 PLAN A23의 렌더 담당 몫.

## 보안
- 화면에 넣는 글자는 모두 textContent로 넣습니다.
- 불러온 JSON·서버 디자인·템플릿의 그림 주소는 데이터 주소(PNG/JPEG/GIF/WEBP)와 같은 서버의 `/api/templates/`, `/api/assets/`만 받고, 나머지(외부 주소, 패턴 채우기, 모르는 개체)는 빼고 알립니다.
- 그림 파일은 디코딩 전에 파일 머리로 형식과 화소 수를 확인합니다.

## 시험
`DS_CHROMIUM=/opt/pw-browsers/chromium PYTHONDONTWRITEBYTECODE=1 python3 -m pytest tools/tests/test_editor_*.py`
(가짜 서버는 `tools/tests/test_editor_stub.py`. `DS_SHOTS=폴더`를 주면 화면 사진을 남깁니다.)

## 샘플 가져오기 (AI → 레이어)
`tools/ai_to_ds.py`가 PDF 호환 AI 파일을 배경, 도형 묶음, 텍스트로 분리해 `ds-editor/samples.js`의 레이어 데이터로 만듭니다.
`python3 -I tools/ai_to_ds.py 입력.ai 출력.json` (pdfplumber, pypdf 필요). 편집기에서 "샘플 가져오기"를 누르면 레이어로 들어오고, 그룹은 "그룹 해제"로 조각 단위 편집이 됩니다.
Fabric.js 6.7.1 (MIT)은 `vendor/`에 포함되어 있습니다.
