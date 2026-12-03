/* 디스 편집기 설정 (운영자가 배포할 때 고치는 파일). 비밀값을 넣지 마세요.
   apiBase   : 대기열 서버 주소. ''이면 편집기와 같은 주소(권장: ds_queue.py가 편집기를 함께 제공하거나 앞단 프록시로 묶기).
               다른 주소를 쓰면 그 서버가 CORS(자격 증명 포함)를 허용해야 합니다.
   useServer : false면 서버를 전혀 부르지 않습니다(묶인 샘플만, 브라우저 저장만). 파일(file://)로 열면 자동으로 false.
   loginUrl  : 비로그인 회원에게 보여 줄 로그인(위즈홈) 주소. 없으면 안내 문구만.
   fontCss   : 웹 글꼴 CSS 주소. null이면 fonts.json의 google 항목으로 구글 글꼴 주소를 만듭니다.
               구글 글꼴이 막힌 환경에서는 글꼴 파일을 직접 두고 그 CSS 주소(예: 'fonts/fonts.css')를 적으세요.
   숫자(밀리초·바이트)는 DECISIONS D19, D20의 값입니다.
   발급 화면(A28):
   termsVersion : 발급 요청에 싣는 약관 판 번호(영문·숫자·._- 20자 이하). 'draft-0'은 자리 표시 — 약관 확정(B05) 때 바꾸세요.
   termsText    : 발급 화면에 보일 약관 본문(글자 그대로 표시). null이면 "자리 표시" 문구가 보입니다. 사용자·법률 검토 전 문구를 넣지 마세요.
   termsUrl     : 약관 전문 주소(https 또는 같은 사이트 경로). contactUrl: 문의 주소(같은 조건). 없으면 링크를 만들지 않습니다.
   pollMs       : 작업 상태 조회 간격(PLAN A28: 5초).
   minUploadPpi : 그림 칸의 유효 해상도 경고 기준(D20: 150ppi).
   bleedChoices, bleedMaxMm, sizeMinPct, sizeMaxPct, sizeMaxLongMm, pageMaxMm, marksSlugMm :
                  서버(tools/ds_config.py: bleed_max_mm, size_min_pct, size_max_pct, size_max_long_mm, page_max_mm, marks_slug_mm)와
                  같은 값이어야 합니다. 편집기는 이 범위 안의 크기·도련만 고르게 하고, 최종 판단은 서버가 합니다. */
window.DS_CONFIG = Object.assign({
  apiBase: '',
  useServer: true,
  loginUrl: null,
  fontCss: null,
  autosaveDelayMs: 5000,
  autosaveMaxMs: 30000,
  retryMs: 15000,
  imageMaxBytes: 20000000,
  imageMaxPixels: 50000000,
  imageMaxSide: 10000,
  textMaxLen: 200,
  historyMax: 60,
  historyMaxChars: 30000000,
  termsVersion: 'draft-0',
  termsText: null,
  termsUrl: null,
  contactUrl: null,
  pollMs: 5000,
  uploadTimeoutMs: 180000,
  minUploadPpi: 150,
  bleedChoices: [0, 1, 2, 3],
  bleedMaxMm: 3,
  sizeMinPct: 10,
  sizeMaxPct: 2000,
  sizeMaxLongMm: 10000,
  pageMaxMm: 5000,
  marksSlugMm: 5
}, window.DS_CONFIG || {});
