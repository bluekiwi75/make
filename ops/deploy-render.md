# Render에 올리기 (주 경로)

대비 경로는 `deploy-dipa.md`(디파 서버).

## 대표님이 하실 것 (10분)
1. https://render.com → **GitHub로 가입**. GitHub 접근을 물으면 `bluekiwi75/make` 저장소를 허용.
2. 결제 수단(카드) 등록. 웹 서비스와 DB 유료 요금제를 쓴다(월 2만원 안팎, 화면 금액 확인).
3. 대시보드 **New → Blueprint** → 저장소 `bluekiwi75/make`, 브랜치 `claude/exciting-dirac-8znbls` → 화면이 `render.yaml`을 읽어 웹 서비스 `studiomate`와 DB `studiomate-db`를 보여 준다.
4. 입력하라는 값 두 개:
   - `OPERATOR_NAME`: 개인정보 안내에 나올 운영 주체(예: 상호명 또는 대표자 이름)
   - `OPERATOR_CONTACT`: 문의 연락처(전화 또는 이메일)
5. **Apply**. 몇 분 뒤 `https://studiomate-xxxx.onrender.com` 같은 주소가 생긴다.
6. 웹 서비스 `studiomate` → Environment → `OPS_TOKEN` 값 확인. 이 세션이 띄우는 보안 입력창에 붙여 넣는다(채팅에 붙여 넣지 않는다).
7. 주소를 이 세션에 알려 준다.

## 이 세션이 할 것
1. 세션 네트워크에 앱 주소 허용 요청(승인 팝업), `x-ops-token` 헤더로 OPS_TOKEN 등록(보안 입력창).
2. `GET /ops/health`: `ok: true`, `db_tz = Asia/Seoul`, `seenIp`가 이 세션의 실제 IP인지 확인. 프록시 IP로 보이면 `TRUST_PROXY` 값을 바꾸도록 안내.
3. 시험 스튜디오 생성(`POST /ops/studios`, 가짜 번호) → 브라우저 E2E(로그인 링크, 예약, 대기 확정, 취소 환급, 폐강, 내역).
4. 통과하면 실제 스튜디오 생성 → 관리자 링크를 대표님께 전달.
5. 매일 점검 예약 작업 설정(`/ops/health`, 문제 있을 때만 알림).

## 운영용 경로 (헤더 `x-ops-token: <OPS_TOKEN>`)
| 경로 | 내용 |
|---|---|
| `GET /ops/health` | `{ok, problems[], counts, seenIp, forwardedFor}` 데이터 점검 0행이면 ok |
| `POST /ops/studios` | `{name, adminName, adminPhone}` → `{studio, code, link, ...}` 스튜디오와 관리자 생성 |
| `POST /ops/admin-link` | `{phone, studioId?}` → 관리자 링크·번호 재발급(기존 로그인 끊김) |

## 처음 기동
빈 DB면 `design/schema.sql`을 자동 적용한다(`app/src/index.js` ensureSchema). 이후 스키마 변경은 `ops/runbook.md`의 "DB 함수 갱신"대로 한다.

## 확인하지 못한 것
요금제 이름(`starter`, `basic-256mb`), 백업 보존 기간, 프록시 개수는 기억 기준이다. 가입 화면과 첫 점검 결과로 확정한다.
