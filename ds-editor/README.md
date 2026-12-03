# 디스(DS) 편집기 (경량 웹 편집기)

Fabric.js 기반 편집기입니다. 서버 없이도 동작하고(자유 모드·묶인 샘플), 로그인 회원은 대기열 서버에서 템플릿을 받고 디자인을 자동 저장합니다.

실행: `cd ds-editor && python3 -m http.server 8000` 후 http://localhost:8000 접속 (서버 API 없이 자유 모드·샘플만)

## 두 가지 모드 (DECISIONS D13)
- **자유 모드**(기본): 텍스트·도형·이미지, 한글 글꼴, 색/테두리/투명도, 레이어 순서, 복제/삭제, 실행 취소/다시(Ctrl+Z / Ctrl+Y),
  크기 프리셋, PNG 저장, 편집 JSON 저장/불러오기. 인쇄 발급은 할 수 없습니다.
- **템플릿 모드**(`?product=상품번호` 또는 "샘플 가져오기 → 템플릿 모드로 열기"): 운영자가 정한 "편집 가능 칸"의 글자 내용만 오른쪽 폼에서 바꿉니다.
  위치·크기·글꼴·색은 잠기고, 글자 수(200자)와 넘침(서버가 60%까지 줄여도 넘치는지)을 입력할 때 알려 줍니다.
  "편집 명세" 단추로 편집 명세 v1(`docs/PLAN.md` 2.1) JSON을 만듭니다.
  그림 칸(A27): 로그인 회원은 처음 한 번 권리 확인 뒤 JPG·PNG(20MB)를 `/api/assets`로 올리고, 캔버스는 서버 미리보기 주소로 그리며 명세·저장에는 `asset_id`만 들어갑니다.
  넣은 칸 기준 유효 해상도가 150ppi 미만이면 경고합니다. 비로그인은 화면 미리보기만(명세에 안 들어감).
  "인쇄 파일 만들기"(A28): 확인 창(바꾼 내용, 크기·도련·재단선, 남은 건수, 약관 자리 표시 동의) → 접수 → 5초 간격 진행 상태 → 다운로드 확인 화면 링크. "내 작업함"에서 이어 보기.

## 저장
- 편집 JSON: `{"app":"ds-editor","version":2,"mode","product_id","width","height","canvas","edits"}`. 템플릿 모드는 `canvas: null`이고 편집분만 싣습니다. 옛 version 1 파일은 자유 모드로 열립니다.
- 브라우저 자동 보관(localStorage). 공간이 모자라면 화면 위에 알림이 뜹니다.
- 로그인 회원(같은 주소에 `ds_csrf` 쿠키가 있을 때): 변경 5초 뒤 서버 저장(계속 편집해도 30초 안에 한 번), 끊기면 브라우저에 임시 보관 후 다시 연결되면 저장,
  다른 창과 충돌하면 "불러오기 / 덮어쓰기" 선택. "내 디자인"에서 열기·이름 바꾸기·복제·삭제·버전 되돌리기. 비로그인은 서버를 부르지 않습니다.
- 필요한 서버 API는 `docs/notes/wave2-E.md`, `docs/notes/wave3-E.md`에 있습니다.

## 설정 (`config.js`, 비밀값 넣지 말 것)
`apiBase`(대기열 주소, 기본 같은 주소), `useServer`, `loginUrl`, `fontCss`(웹 글꼴 CSS 주소, 기본은 `fonts.json`으로 만든 구글 글꼴 주소),
자동 저장 지연·최대 대기·재시도, 그림 한도(20MB, 긴 변 10,000px, 5천만 화소), 실행 취소 기록 상한,
발급 화면의 `termsVersion`(자리 표시 `draft-0`), `termsText`, `termsUrl`, `contactUrl`, `pollMs`(5초), `minUploadPpi`(150), 크기·도련 범위(서버 `ds_config.py`와 같은 값).

## 글꼴
`fonts.json`에 편집기 글꼴 목록(이름, 글꼴 이름, 구글 글꼴 이름, 서버 글꼴 자리)이 있습니다. 웹 글꼴을 불러오지 못하면 화면 위에 알림이 뜹니다.
서버 렌더와 글꼴 대응표를 하나로 합치는 일은 PLAN A23.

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
