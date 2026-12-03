# 스튜디오메이트 MVP (모바일 웹 + Node.js + PostgreSQL)

예약, 취소, 대기, 수강권 횟수 차감. 설계는 `../design/`.

배포: Render(`../render.yaml`, 안내 `../ops/deploy-render.md`). 대비 경로는 `../ops/deploy-dipa.md`. 새 스튜디오 추가는 `../ops/onboarding.md`, 문의 대응은 `../ops/support.md`. 이용약관 초안 `public/terms.html`(아직 화면에 연결하지 않음).

## 실행
```bash
createdb studiomate                                       # 빈 DB면 서버가 처음 켜질 때 스키마를 만든다
npm install
export DATABASE_URL=postgres://localhost/studiomate
export SECRET=$(openssl rand -hex 32)                     # 서버와 CLI가 같은 값을 써야 한다. 바꾸면 발급한 인증번호가 무효
node src/seed.js "서교점" "관리자 이름" 010-1234-5678     # 스튜디오, 관리자, 관리자 첫 인증번호 출력
AUTH_MODE=admin_code npm start                            # http://localhost:3000
```
- 관리자: 출력된 관리자 링크를 열면 로그인 → "회원" 탭에서 회원 등록 → "카톡용 링크 복사"로 회원 전용 링크 전달(30일, 여러 번 사용). 앞에 있는 회원에게는 6자리 번호(7일, 1회).
- 회원: 링크를 누르면 로그인. 안 되면 관리자가 "로그인 링크 재발급"(예전 링크와 기존 기기 로그아웃).
- 관리자 인증번호를 잃어버리면 서버에서 `node src/issue-code.js 010-1234-5678` (기존 로그인은 끊김).
- `AUTH_MODE`: `off`(기본, 로그인 막힘) · `admin_code`(파일럿) · `sms`(업체 연동 후) · `dev`(개발용 `000000`, 운영에서는 시작 거부).
- 운영에서는 `NODE_ENV=production`, `SECRET`, HTTPS가 필요하다. 프록시 뒤라면 `TRUST_PROXY=<프록시 개수>`.
- `ALERT_WEBHOOK_URL`을 주면 500 오류 때 그 주소로 한 줄 알림을 보낸다(5분에 1번, 개인정보 없음).
- `OPS_TOKEN`(24자 이상)을 주면 `/ops/*` 운영 경로가 열린다: 상태 점검, 지표, 스튜디오 생성, 관리자 링크 재발급. 서버 접속 없이 운영할 수 있다.
- 개인정보 안내(`/privacy.html`)에 나오는 값: `OPERATOR_NAME`, `OPERATOR_CONTACT`, `DATA_REGION`.

## 테스트
```bash
npm test     # 임시 PostgreSQL 16을 띄워 테스트 89개(예약, 부하·보안, 인증번호·링크 로그인, 수업 수정·폐강, 수강권 내역, 운영 경로, 지표, 일괄 등록, 캘린더, 문자 발송, 스튜디오 설정, 알림, 마이그레이션) 실행. root 권한 필요(postgres 계정 사용)
```

## 구조
- `src/server.js` 라우트와 검증, `src/errors.js` 오류 코드, `src/auth.js` 서명 토큰
- 예약, 취소, 승급, 차감 로직은 DB 함수(`../design/schema.sql`)에 있다. 서버는 호출만 한다.
- `public/index.html` 회원 화면, `public/admin.html` 관리자 화면

## 아직 없는 것
문자 업체 구현 파일만 남음: `src/sender.js` 주석대로 `src/senders/<업체>.js` 하나를 추가하고 `SMS_PROVIDER=<업체>`, `AUTH_MODE=sms`로 바꾸면
문자 인증번호 로그인(`POST /auth/code/request`)과 알림 문자(발송함, 30초 간격)가 같이 켜진다. 시험은 `SMS_PROVIDER=console`(서버 로그에 가려서 출력).
같은 번호가 여러 스튜디오에 있으면 문자 인증은 가장 먼저 등록된 회원으로 간다(개인 링크는 스튜디오별로 동작).
그 밖에: 푸시, 결제, 캘린더 자동 동기화(지금은 일회성 .ics).
