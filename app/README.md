# 스튜디오메이트 MVP (모바일 웹 + Node.js + PostgreSQL)

예약, 취소, 대기, 수강권 횟수 차감. 설계는 `../design/`.

## 실행
```bash
createdb studiomate && psql studiomate -f ../design/schema.sql
npm install
export DATABASE_URL=postgres://localhost/studiomate
export SECRET=$(openssl rand -hex 32)                     # 서버와 CLI가 같은 값을 써야 한다. 바꾸면 발급한 인증번호가 무효
node src/seed.js "서교점" "관리자 이름" 010-1234-5678     # 스튜디오, 관리자, 관리자 첫 인증번호 출력
AUTH_MODE=admin_code npm start                            # http://localhost:3000
```
- 관리자: `/admin.html`에서 전화번호와 출력된 인증번호로 로그인 → "회원" 탭에서 회원 등록 → 화면에 뜬 6자리를 회원에게 전달.
- 회원: `/`에서 전화번호와 받은 인증번호로 로그인. 번호를 잃어버리면 관리자가 "인증번호 재발급"(기존 기기는 로그아웃).
- 관리자 인증번호를 잃어버리면 서버에서 `node src/issue-code.js 010-1234-5678` (기존 로그인은 끊김).
- `AUTH_MODE`: `off`(기본, 로그인 막힘) · `admin_code`(파일럿) · `sms`(업체 연동 후) · `dev`(개발용 `000000`, 운영에서는 시작 거부).
- 운영에서는 `NODE_ENV=production`, `SECRET`, HTTPS가 필요하다. 프록시 뒤라면 `TRUST_PROXY=1`.

## 테스트
```bash
npm test     # 임시 PostgreSQL 16을 띄워 테스트 51개(예약, 부하·보안, 인증번호 로그인, 수업 수정·폐강, 수강권 내역) 실행. root 권한 필요(postgres 계정 사용)
```

## 구조
- `src/server.js` 라우트와 검증, `src/errors.js` 오류 코드, `src/auth.js` 서명 토큰
- 예약, 취소, 승급, 차감 로직은 DB 함수(`../design/schema.sql`)에 있다. 서버는 호출만 한다.
- `public/index.html` 회원 화면, `public/admin.html` 관리자 화면

## 아직 없는 것
문자 인증 업체 연동(`src/codes.js`의 발급 경로를 그대로 쓰고 `POST /auth/code/request`만 추가), 푸시·문자 알림, 결제, 횟수 수동 조정(보상은 1회권 지급으로), 캘린더 연동, 출석 체크.
