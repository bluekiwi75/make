# 스튜디오메이트 MVP API 설계

범위: 예약, 취소, 대기, 수강권 횟수 차감. 스키마와 예약 로직은 `schema.sql`, 검증은 `run_test.sh`.

## 원칙
- 예약 결과는 서버 응답이 진실이다. 화면은 응답을 받기 전에 "예약 완료"를 보여 주지 않는다.
- 예약 상태 5가지 중 DB에 저장하는 것은 `CONFIRMED`, `WAITLISTED`, `CANCELED` 3개다. `PENDING`(요청 중)과 `FAILED`(오류)는 화면에서만 쓴다.
- 예약과 취소는 `Idempotency-Key` 헤더를 받는다. 앱이 요청마다 새 UUID를 만들고, 재시도할 때 같은 값을 보낸다.
- 정원 판정은 수업 행 잠금(`SELECT ... FOR UPDATE`)으로 한 줄로 세운다. MVP 규모(스튜디오 1~10곳)에서는 Redis 캐시 없이 DB만으로 충분하다. 스튜디오가 늘어 오픈 시각 응답이 느려지면 그때 캐시를 붙인다.

## 인증
`AUTH_MODE`로 방식을 고른다.

| 모드 | 로그인 | 가입 | 용도 |
|---|---|---|---|
| `off` | 501 | 501 | 기본값. 점검 중 로그인 막기 |
| `admin_code` | 관리자가 발급한 개인 링크 또는 6자리 번호 | 막힘(관리자가 등록) | **파일럿.** 문자 업체 없이 운영 |
| `sms` | 문자로 받은 코드 | 다시 열 예정 | 업체 연동 후 |
| `dev` | `000000` | 열림 | 개발 전용. 운영(`NODE_ENV=production`)에서는 서버가 시작을 거부 |

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/auth/config` | `{mode, signup, operator, contact, dataRegion}` 로그인 화면과 개인정보 안내가 씀 |
| POST | `/auth/login` | `{phone, code}` → `{token, name, role}`. `code`는 6자리 번호 또는 링크 토큰(32자) |
| POST | `/auth/signup` | `dev`에서만. `admin_code`에서는 403 `SIGNUP_DISABLED` |

- 발급(`issueCode`) 한 번에 두 가지가 나온다. 이전 것은 둘 다 폐기.
  - **6자리 번호**(`kind='code'`): 7일, 1회용. 대면 등록용.
  - **개인 링크**(`kind='link'`): `/#p=전화&t=토큰`(관리자는 `/admin.html#…`), 30일, 기간 안에 여러 번 사용. 카톡 인앱 브라우저에서 써도 같은 메시지를 다시 누르면 다른 브라우저에서도 로그인된다. 토큰은 `#` 뒤라 서버 로그에 남지 않고, 화면이 읽은 뒤 주소에서 지운다.
  - 틀린 시도는 같은 종류에만 센다(번호를 5번 틀리면 번호만 폐기, 링크는 유지). DB에는 `HMAC(SECRET, member_id:값)`만 저장한다(`login_codes`).
- 없는 번호, 틀림, 만료, 사용됨은 모두 같은 응답(401 `BAD_CODE`)이다. 가입 여부를 알아낼 수 없게 하기 위해서다.
- IP별로 15분에 10번 실패하면 429 `TOO_MANY_ATTEMPTS`. 프록시 뒤에서는 `TRUST_PROXY=<앞단 프록시 개수>`(X-Forwarded-For 오른쪽에서 그 번째 값을 씀).
- 같은 번호가 여러 스튜디오에 있으면 코드가 맞는 쪽 회원으로 로그인된다.
- 토큰(180일)에는 `token_epoch`가 들어 있다. 요청마다 DB의 역할·스튜디오·epoch를 확인하므로, 재발급(epoch+1)하면 기존 기기는 바로 로그아웃되고 역할 변경도 즉시 반영된다.

이후 모든 요청은 `Authorization: Bearer <token>`. `role`이 `admin`인 회원만 `/admin/*` 사용.

### 운영 (`OPS_TOKEN` 설정 시에만, 헤더 `x-ops-token`)
| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/ops/health` | `{ok, problems, counts, seenIp, forwardedFor}`. `problems`는 `ops/consistency.sql` 결과 |
| POST | `/ops/studios` | `{name, adminName, adminPhone}` → 스튜디오·관리자 생성, 관리자 링크·번호 |
| GET | `/ops/metrics?studioId=&from=&to=` | 기간(수업 시작 기준, 기본 최근 14일)의 스튜디오별 지표 + `latency`(예약 처리 p50/p95, 최근 1000건) |
| POST | `/ops/admin-link` | `{phone, studioId?}` → 관리자 링크·번호 재발급(기존 로그인 끊김) |

`OPS_TOKEN`이 없으면 404, 틀리면 403.

## 회원
| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/classes?from=&to=` | 수업 목록. 각 수업에 `capacity`, `confirmedCount`, `myStatus`(없으면 null) 포함 |
| POST | `/reservations` | `{classId}` 예약. `reserve_class()` 호출 |
| DELETE | `/reservations/{id}` | 취소. `cancel_reservation()` 호출 |
| GET | `/me/reservations?tab=upcoming|past|canceled` | 내 예약 |
| GET | `/me/pass` | 사용 가능한 수강권과 남은 횟수 (`pass_balance`) |
| GET | `/me/notifications` | 최근 50건 `{unread, notifications:[{id,type,title,body,at,read,classId}]}`. type: PROMOTED·CLASS_CANCELED·CLASS_CHANGED·ADMIN_CANCELED |
| POST | `/me/notifications/read` | 내 미읽음 전부 읽음 |
| GET | `/me/pass/history` | 수강권 내역(아래 "수강권 내역") |

### POST /reservations
```
요청  POST /reservations
      Idempotency-Key: 3f1c...   {"classId": "..."}
응답  201 {"reservationId":"...","status":"CONFIRMED"}
      201 {"reservationId":"...","status":"WAITLISTED","waitlistPosition":2}
```
같은 `Idempotency-Key`로 다시 보내면 새로 만들지 않고 처음 결과를 `200`으로 돌려준다.

### DELETE /reservations/{id}
```
응답  200 {"status":"CANCELED","refunded":true,"promotedReservationId":"..."}
```
`refunded`가 false면 취소 마감 시간이 지나 횟수를 돌려주지 않은 것이다. 화면은 취소 전에 이를 미리 알려 준다(`cancelCutoffMinutes` 값으로 계산).

## 관리자
| 메서드 | 경로 | 설명 |
|---|---|---|
| POST | `/admin/classes` | 수업 등록 |
| PATCH | `/admin/classes/{id}` | 수업 수정 `{name?, instructor?, startsAt?, endsAt?, capacity?}` → 수업 + `promoted`(확정된 대기자 수). 폐강된 수업은 `CLASS_CANCELED` |
| GET | `/admin/classes?from&to` | 기간 안의 수업, 폐강 포함(`canceled: true`). 기본 오늘 0시부터 14일, 최대 500개 |
| POST | `/admin/classes/{id}/cancel` | 폐강 (`cancel_class`) → `{refunded, waitlistCanceled}`. 다시 눌러도 `{0, 0}`, 이중 환급 없음 |
| GET | `/admin/classes/today` | 오늘 수업 현황: 확정 인원, 대기 인원 |
| POST | `/admin/members/{id}/passes` | `{name, count, expiresOn}` 수강권 지급 (`grant_pass`) |
| PATCH | `/admin/reservations/{id}/attendance` | `{attendance: 'ATTENDED'|'NO_SHOW'|null}` 확정 예약만, 시작 30분 전부터(`ATTENDANCE_TOO_EARLY` 409). 명단·`/me/reservations?tab=past`에 `attendance`, `/admin/members`에 `noShows30d` |
| DELETE | `/admin/reservations/{id}` | 관리자 취소. 항상 환급 (`p_force = true`), REFUND에 `note='관리자 취소'` |
| GET | `/admin/members/{id}/pass/history` | 회원의 수강권 내역 → `{member:{id,name}, passes}`. 다른 스튜디오 회원은 404 |
| GET | `/admin/classes/{id}/reservations` | 수업 명단(확정, 대기) |
| GET | `/admin/members` | 회원 목록, 남은 횟수, `codeStatus`(none·pending·expired), `lastLoginAt` |
| POST | `/admin/members` | `{name, phone}` 회원 등록 → `{member, code, expiresAt}`. 코드는 이 응답에만 나간다 |
| POST | `/admin/members/{id}/login-code` | 인증번호 재발급 → `{code, expiresAt}`. 기본으로 기존 로그인을 끊는다(`revokeSessions:false`로 유지). 관리자 계정은 403, CLI로만 |

정원을 늘리면(`PATCH`) `fill_open_seats()`가 대기자를 순서대로 승급한다. 확정 인원보다 줄이면 `CAPACITY_BELOW_CONFIRMED`(409). 끝 시간이 시작보다 빠르거나 같으면 400.

수업은 지우지 않고 **폐강**한다. `cancel_class()`가 수업 행을 잠근 뒤 확정 예약마다 `REFUND`를 남기고 확정·대기 예약을 모두 `CANCELED`로 바꾼다. 취소 마감 시간과 상관없이 환급한다. 폐강된 수업은 회원 `GET /classes`에서 빠지고, 예약하면 `CLASS_CANCELED`(409), `GET /me/reservations`에서는 `classCanceled: true`로 표시된다.

수업에는 `opensAt`(null = 등록 즉시)과 서버 시계로 판정한 `open`이 붙는다. `POST`/`PATCH /admin/classes`는 `opensAt`을 받고, 시작 시각보다 늦으면 400. 오픈 전 예약은 `NOT_OPEN_YET`.

## 오류
HTTP 상태와 `code`를 함께 돌려준다. 앱은 `code`로 문구를 고른다.

| code | HTTP | 화면 문구 |
|---|---|---|
| `CLASS_NOT_FOUND` | 404 | 수업을 찾을 수 없어요 |
| `CLASS_STARTED` | 409 | 이미 시작한 수업이에요 |
| `CLASS_CANCELED` | 409 | 폐강된 수업이에요 |
| `NOT_OPEN_YET` | 409 | 아직 예약이 열리지 않았어요 |
| `ATTENDANCE_TOO_EARLY` | 409 | 수업 시작 30분 전부터 체크할 수 있어요 |
| `ALREADY_RESERVED` | 409 | 이미 예약한 수업이에요 |
| `NO_PASS` | 402 | 사용할 수 있는 수강권이 없어요 |
| `WRONG_STUDIO` | 403 | 다른 스튜디오의 수업이에요 |
| `NOT_OWNER` | 403 | 내 예약이 아니에요 |
| `RESERVATION_NOT_FOUND` | 404 | 예약을 찾을 수 없어요 |

### 수강권 내역
```json
{ "passes": [ { "id": "…", "name": "10회권", "startsOn": "2026-12-03", "expiresOn": "2027-03-03",
    "expired": false, "remaining": 9, "truncated": false,
    "entries": [
      { "id": 412, "at": "…", "kind": "REFUND_CLASS_CANCELED", "delta": 1, "balance": 9,
        "class": { "name": "매트 필라테스", "startsAt": "…" } },
      { "id": 398, "at": "…", "kind": "USE", "delta": -1, "balance": 8, "class": { … }, "forfeited": true },
      { "id": 390, "at": "…", "kind": "GRANT", "delta": 10, "balance": 10 } ] } ] }
```
| kind | 화면 문구 | 판별 |
|---|---|---|
| `GRANT` | 수강권 지급 | type GRANT |
| `USE` | 예약 차감 | USE, 원장 시각 = 예약 시각(같은 트랜잭션) |
| `USE_PROMOTED` | 대기 확정 차감 | USE, 원장 시각 ≠ 예약 시각(승급은 다른 트랜잭션) |
| `REFUND` | 취소 환급 | REFUND, note 없음 |
| `REFUND_ADMIN` | 관리자 취소 환급 | REFUND, note `관리자 취소` |
| `REFUND_CLASS_CANCELED` | 폐강 환급 | REFUND, note `폐강` |
| `ADJUST` | 횟수 조정 | ADJUST (`note` 함께 반환) |

- `forfeited: true`: 취소됐지만 환급이 없는 차감(마감 후 취소).
- `balance`는 수강권별 누적 잔액(원장 id 순). `entries[0].balance === remaining`.
- 순서: 쓸 수 있는 수강권(만료 빠른 순) → 만료된 수강권. 수강권 20장, 장당 최근 100건(`truncated`).

## MVP에서 일부러 단순하게 한 것
- 대기 승급은 자동 확정이다. 빈자리가 나면 대기 1번이 바로 확정되고 횟수가 차감된다. "10분 안에 응답" 방식은 이후에 붙인다.
- 대기에 들어가려면 사용할 수 있는 수강권이 있어야 하고, 대기 중에는 차감하지 않는다. 승급 시점에 수강권이 없으면 건너뛰고 다음 대기자를 승급한다.
- 알림(푸시, 문자)은 넣지 않았다. 승급된 회원은 앱의 "내 예약"에서 확인한다. `cancel_reservation`이 `promotedReservationId`를 돌려주므로 알림은 이 값에 붙이면 된다.
- 수강권은 만료가 가까운 것부터 차감한다.
- 횟수 조정(ADJUST)은 관리자 화면의 수강권 내역에서 사유와 함께 한다(아래 "수강권 조정·만료일").

## 아직 정하지 못한 것
- 서버 언어와 프레임워크, 앱 형태(웹 또는 네이티브). 스키마는 PostgreSQL 기준이라 어떤 스택에서도 쓸 수 있다.
- 휴대폰 인증 방식(문자 발송 업체).
- 기존 스튜디오메이트 회원과 수강권을 옮길지.

## 관리자 현황

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/admin/stats?days=7\|30` | 자기 스튜디오 지표(`/ops/metrics`와 같은 항목) + `byDay:[{date, reservations, confirmedSeats, capacity}]`, `fillRate` |

지표 정의: `canceledByMember`는 회원이 직접 취소(폐강·관리자 취소 제외), `canceledLate`는 그중 차감이 유지된 늦은 취소,
`promotions`는 대기→확정 알림 수, `unchecked`는 시작한 수업의 확정 예약 중 출석 미체크, `noShowRate`는 결석/(출석+결석),
`fillRate`는 확정 좌석/정원(폐강 제외), `overbooked`는 확정이 정원보다 많은 수업 수(0이어야 정상).

500 오류가 나면 `ALERT_WEBHOOK_URL`로 `{text:"[studiomate] 500 METHOD PATH: message"}`를 보냅니다(5분에 1번, 개인정보 없음).

## 회원 일괄 등록

| 메서드 | 경로 | 설명 |
|---|---|---|
| POST | `/admin/members/import` | `{rows:[{name, phone, passName?, count?, expiresOn?}]}` (1~200행) → 201 `{results:[{row, status:'created'\|'duplicate'\|'invalid', reason?, member?, link?, code?}], created, skipped}` |

행마다 savepoint를 둡니다. 이미 있는 번호(같은 목록 안의 중복 포함)는 `duplicate`로 건너뛰고 수강권도 주지 않습니다. `count`가 있으면 `expiresOn`이 필요하고 `passName` 기본값은 `${count}회권`입니다.

## 수강권 조정·만료일 (migration 004: `pass_ledger.created_by`)

| 메서드 | 경로 | 설명 |
|---|---|---|
| POST | `/admin/passes/:id/adjust` | `{delta: 정수≠0(±500), note: 1~100자}` → 201 `{remaining}`. 잔여가 음수가 되면 409 `BALANCE_BELOW_ZERO` |
| PATCH | `/admin/passes/:id` | `{expiresOn: YYYY-MM-DD}` (시작일 이후) → `{id, expiresOn}`. 서버 로그에 `[audit]` 한 줄 |

조정은 회원의 수강권 전부를 id 순으로 잠그므로(예약과 같은 순서) 동시 예약과 겹쳐도 잔여가 음수가 되지 않습니다. 관리자 지급·조정 행에는 `created_by`가 남습니다.

## 회원 수정·이용 중지 (migration 005: `members.deactivated_at`)

| 메서드 | 경로 | 설명 |
|---|---|---|
| PATCH | `/admin/members/:id` | `{name?, phone?}` → `{member, link?, code?…}`. 번호가 바뀌면 새 링크(예전 링크·번호 무효), 중복이면 409 `PHONE_TAKEN` |
| POST | `/admin/members/:id/deactivate` | 회원만(관리자 403). 로그인 끊기, 링크·번호 무효, 앞으로의 예약을 관리자 취소(환급·대기 승급) → `{canceled}` |
| POST | `/admin/members/:id/reactivate` | 다시 사용. 링크는 재발급해야 한다 |
| GET | `/admin/members?all=1` | 중지된 회원도 포함(`deactivated: true`). 기본은 활성 회원만. 각 회원에 `upcoming`(앞으로의 유효 예약 수) |

중지된 회원은 기존 토큰 401, 링크·번호 로그인 401, 링크 재발급 409 `MEMBER_DEACTIVATED`. 삭제는 없다(예약·원장 보존).

## 캘린더에 추가(.ics)

| 메서드 | 경로 | 설명 |
|---|---|---|
| POST | `/reservations/:id/ics` | 본인의 확정 예약만 → `{url:"/ics/<토큰>"}` (10분 유효, 토큰에는 예약 id와 만료만) |
| GET | `/ics/:token` | 인증 없음. `text/calendar`, `content-disposition: attachment; filename="class.ics"`. VEVENT + VALARM(1시간 전). 만료·위조는 404 |

일회성 추가라 이후 시간 변경·취소는 캘린더에 반영되지 않는다(알림 탭으로 전달).

## 문자 인증(sms 모드)과 발송함

| 메서드 | 경로 | 설명 |
|---|---|---|
| POST | `/auth/code/request` | `{phone}` → 항상 200 `{ok:true}`(가입 여부 비노출). 번호당 60초 1회, 하루 5회, IP 창 공유. sms 모드가 아니거나 발송기가 없으면 501 |

- 문자 번호는 5분 유효, 한 번만. 개인 링크는 건드리지 않는다(`issueCode(kinds:['code'])`).
- 발송기: `SMS_PROVIDER` = `none`(기본) | `console` | 업체. `AUTH_MODE=sms`인데 `none`이면 서버가 뜨지 않는다.
- 발송함(`src/outbox.js`): 발송기가 있으면 30초마다 `notifications.sent_at is null`이고 1시간 안의 알림을 20건씩 문자로 보낸다(`skip locked`, 실패는 다음 주기, 1시간 지나면 포기).


## 스튜디오 설정 (migration 006)

| 메서드 | 경로 | 설명 |
|---|---|---|
| GET | `/admin/studio` | `{name, defaultCapacity, defaultCancelCutoffMinutes, defaultOpenDaysBefore, defaultOpenTime}` (오픈 null = 등록하면 바로) |
| PATCH | `/admin/studio` | 같은 키 일부. 정원 1~200, 마감 0~10080분, 오픈 0~60일 또는 null, 시각 `HH:MM` 또는 null |

`POST /admin/classes`에서 `cancelCutoffMinutes`를 빼면 스튜디오 기본값을 쓴다. 정원·오픈 기본값은 관리자 화면의 수업 등록 폼 초기값으로만 쓴다.
