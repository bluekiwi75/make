# 디스(DS) 편집기 (경량 웹 편집기)

서버 없이 브라우저에서 동작하는 Fabric.js 기반 편집기입니다.

실행: `cd ds-editor && python3 -m http.server 8000` 후 http://localhost:8000 접속

- 텍스트·도형·이미지, 한글 글꼴, 색/테두리/투명도, 레이어 순서, 복제/삭제
- 실행 취소/다시(Ctrl+Z / Ctrl+Y), 자동 저장(브라우저), 크기 프리셋과 직접 입력
- PNG 저장, 편집 JSON 저장/불러오기 (이후 로컬 서버가 원본에 적용할 "편집 명령" 형식의 기초)
- Fabric.js 6.7.1 (MIT)은 `vendor/`에 포함되어 있습니다. 글꼴은 Google Fonts에서 불러옵니다.

## 샘플 가져오기 (AI → 레이어)
`tools/ai_to_ds.py`가 PDF 호환 AI 파일을 배경, 좌측/우측/중앙 객체(벡터 묶음), 텍스트로 분리해 `ds-editor/samples.js`의 레이어 데이터로 만듭니다.
`python3 -I tools/ai_to_ds.py 입력.ai 출력.json` (pdfplumber, pypdf 필요). 편집기에서 "샘플 가져오기"를 누르면 레이어로 들어오고, 그룹은 "그룹 해제"로 조각 단위 편집이 됩니다.
