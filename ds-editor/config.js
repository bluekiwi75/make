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
                  ''(빈 값)이면 요청에서 terms_version을 뺍니다(서버가 DS_TERMS_REQUIRED=1이면 만들기가 막힘).
                  서버(/api/me·/api/config의 terms.version, D40)가 판을 알려 주면 이 값 대신 서버 값을 씁니다. 이 값은 옛 서버용 기본값.
                  서버가 terms.ready=false(판이 비었거나 draft로 시작)를 알리면 발급 단추 대신 "약관 준비 중"이 보입니다.
   rightsVersion: 그림 권리 확인 문구 판(POST /api/rights). 서버가 DS_RIGHTS_TERMS_VERSION(me.rights.terms_version 또는 terms.rights_version)으로
                  판을 정하면 서버 값을 씁니다.
   termsText    : 발급 화면에 보일 약관 본문(글자 그대로 표시). null이면 "자리 표시" 문구가 보입니다. 사용자·법률 검토 전 문구를 넣지 마세요.
   termsUrl     : 약관 전문 주소(https 또는 같은 사이트 경로). contactUrl: 문의 주소(같은 조건). 없으면 링크를 만들지 않습니다.
   pollMs       : 작업 상태 조회 간격(PLAN A28: 5초). 서버가 poll_after_sec(또는 Retry-After)를 주면 그 값을 따릅니다.
   minUploadPpi : 그림 칸의 유효 해상도 경고 기준(D20: 150ppi).
   bleedChoices, bleedMaxMm, sizeMinPct, sizeMaxPct, sizeMaxLongMm, pageMaxMm, marksSlugMm :
                  로그인 회원은 서버(/api/me의 limits), 비로그인 템플릿 모드는 /api/config 값이 이 값을 덮어씁니다.
                  여기 값은 서버가 한도를 주지 않을 때(옛 서버·서버 없음)의 기본값입니다. 최종 판단은 서버가 합니다.
   designMaxBytes, designMaxAssets : 디자인 1개 크기와 그림 수(D19, D20). 서버 limits가 있으면 그 값.
   freeUpload   : false면 자유 모드 그림을 서버에 올리지 않습니다(D28 되돌리기: 그림이 든 자유 디자인은 브라우저에만).
   인쇄 결과 미리보기(A40, D30):
   previewPollMs     : 서버가 poll_after_sec을 주지 않을 때 미리보기 상태 조회 간격.
   previewSlowSec    : 이 초를 넘기면 "평소보다 오래 걸립니다"와 "새로 요청하기"를 보임 [추측].
   previewTimeoutSec : 이 초를 넘기면 기다리기를 멈추고 실패 화면 [추측: 작업기 미리보기 제한 120초 + 대기 여유].
   ackOverlapText, ackColorText : 발급 창의 확인 문구 ①(겹침·넘침) ②(색·인쇄 결과 차이). null이면 자리 표시 문구 — 사용자·법률 검토로 확정하세요. */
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
  sizeMaxLongMm: 5000,
  pageMaxMm: 5000,
  marksSlugMm: 5,
  rightsVersion: 'draft-0',
  designMaxBytes: 2000000,
  designMaxAssets: 20,
  freeUpload: true,
  previewPollMs: 1000,
  previewSlowSec: 20,
  previewTimeoutSec: 180,
  ackOverlapText: null,
  ackColorText: null
}, window.DS_CONFIG || {});
