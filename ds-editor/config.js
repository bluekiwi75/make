/* 디스 편집기 설정 (운영자가 배포할 때 고치는 파일). 비밀값을 넣지 마세요.
   apiBase   : 대기열 서버 주소. ''이면 편집기와 같은 주소(권장: ds_queue.py가 편집기를 함께 제공하거나 앞단 프록시로 묶기).
               다른 주소를 쓰면 그 서버가 CORS(자격 증명 포함)를 허용해야 합니다.
   useServer : false면 서버를 전혀 부르지 않습니다(묶인 샘플만, 브라우저 저장만). 파일(file://)로 열면 자동으로 false.
   loginUrl  : 비로그인 회원에게 보여 줄 로그인(위즈홈) 주소. 없으면 안내 문구만.
   fontCss   : 웹 글꼴 CSS 주소. null이면 fonts.json의 google 항목으로 구글 글꼴 주소를 만듭니다.
               구글 글꼴이 막힌 환경에서는 글꼴 파일을 직접 두고 그 CSS 주소(예: 'fonts/fonts.css')를 적으세요.
   숫자(밀리초·바이트)는 DECISIONS D19, D20의 값입니다. */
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
  historyMaxChars: 30000000
}, window.DS_CONFIG || {});
