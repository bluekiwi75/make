# 스튜디오메이트 MVP (모바일 웹 + Node.js + PostgreSQL)

예약, 취소, 대기, 수강권 횟수 차감. 설계는 `../design/`.

## 실행
```bash
createdb studiomate && psql studiomate -f ../design/schema.sql
npm install
export DATABASE_URL=postgres://localhost/studiomate
node src/seed.js "서교점" "관리자 이름" 010-1234-5678     # 스튜디오와 관리자 만들기, studioId 출력
SECRET=$(openssl rand -hex 32) OTP_MODE=dev npm start    # http://localhost:3000
```
- 회원: `http://localhost:3000/?studio=<studioId>` 링크로 들어와 가입. 관리자: `/admin.html`.
- `OTP_MODE=dev`이면 인증번호 `000000`을 받는다. **운영에 쓰면 안 된다.** 문자 발송 업체를 연동하기 전에는
  `OTP_MODE`를 비워 두면 가입과 로그인이 `501`로 막힌다(`src/server.js`의 `checkCode`에 연동).
- 운영에서는 `NODE_ENV=production`과 `SECRET`이 필요하다. HTTPS 뒤에서 실행할 것.

## 테스트
```bash
npm test     # 임시 PostgreSQL 16을 띄워 API 11개 시나리오(동시 예약 포함) 실행. root 권한 필요(postgres 계정 사용)
```

## 구조
- `src/server.js` 라우트와 검증, `src/errors.js` 오류 코드, `src/auth.js` 서명 토큰
- 예약, 취소, 승급, 차감 로직은 DB 함수(`../design/schema.sql`)에 있다. 서버는 호출만 한다.
- `public/index.html` 회원 화면, `public/admin.html` 관리자 화면

## 아직 없는 것
문자 인증 업체 연동, 푸시·문자 알림, 결제, 수강권 기록 화면, 캘린더 연동, 출석 체크.
