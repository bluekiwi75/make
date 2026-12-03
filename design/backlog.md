# 스튜디오메이트 남은 빌드 백로그 (결정본)

코드 수정 없이 읽기만 했습니다. 기준 파일: `/home/user/make/app/src/server.js`, `/home/user/make/app/src/index.js`, `/home/user/make/design/schema.sql`, `/home/user/make/app/public/{index,admin}.html`, 로드맵 p2~p6, launch-review 위험 5가지.

## 공통 결정

- **마이그레이션은 도입합니다(0번, 모든 항목의 선행).** `index.js`의 `ensureSchema()`는 `studios` 테이블이 없을 때만 `schema.sql`을 올리므로, 파일럿 DB가 생긴 뒤에는 `schema.sql`을 고쳐도 반영되지 않습니다.
- **`schema.sql`은 기준선으로 동결**하고 이후 변경은 `design/migrations/NNN_*.sql`로만 합니다. 새 DB와 기존 DB가 같은 경로를 타므로 두 벌 관리가 없습니다.
- **구현은 순차로 합니다.** 모든 항목이 `server.js`·`admin.html`·`index.html`을 같이 건드립니다. 마이그레이션 번호는 아래에 고정했습니다.
- **본문이 필요한 새 경로는 PATCH/POST만 씁니다.** 서버가 PUT/DELETE 본문을 읽지 않습니다(`server.js` 요청 처리부).
- **항목마다 커밋 1개**, `npm test` 통과, `design/api.md`·`app/README.md`("아직 없는 것", 테스트 개수)·앱 안 안내 2개·`pilot-kit.html` "알려진 제한"을 갱신합니다.

## 순서 요약

| # | 항목 | 크기 | 마이그레이션 |
|---|---|---|---|
| 0 | 마이그레이션 러너 | 1h | (러너) |
| 1 | 앱 안 알림 | 1.5h | 001 |
| 2 | 출석 체크와 노쇼 | 1.25h | 002 |
| 3 | 예약 오픈 시각 | 1.25h | 003 |
| 4 | 지표(`/ops/metrics`), 관리자 현황, 오류 웹훅 | 1.5h | 없음 |
| 5 | 회원 일괄 등록 | 1.25h | 없음 |
| 6 | 수강권 조정·기간 변경 | 1h | 004 |
| 7 | 회원 수정·이용 중지 | 1.25h | 005 |
| 8 | 캘린더에 추가(.ics) | 1h | 없음 |
| 9 | 문자 어댑터, 발송함, `/auth/code/request` | 1.5h | 없음 |
| 10 | 스튜디오 기본값 | 0.75h | 006 |
| 11 | 문서: 온보딩, 응대 기준, 약관 초안 | 1h | 없음 |

합계 약 14시간입니다.

---

## 0. 마이그레이션 러너

- **새 파일 `app/src/migrate.js`**: `export async function ensureSchema(pool)`. `index.js`의 기존 함수를 옮기고 확장합니다.
  1. `pg_advisory_lock(7310001)`은 그대로 씁니다.
  2. `studios`가 없으면 `schema.sql`을 적용합니다.
  3. `create table if not exists schema_migrations (name text primary key, applied_at timestamptz not null default now())`.
  4. `design/migrations/*.sql`을 이름순으로 읽어, 미적용 파일마다 `begin` → 파일 실행 → `insert into schema_migrations` → `commit`. 실패하면 rollback 후 throw해서 부팅을 중단합니다.
  5. 직접 실행(`node src/migrate.js`)도 되게 합니다.
- **규칙**(`design/migrations/README.md`에 5줄): 파일은 추가만 하고 수정하지 않습니다. 함수는 `create or replace function`으로 전체 본문을 다시 씁니다. 컬럼은 nullable이거나 default를 둡니다.
- **`app/test/run.sh`**: `psql -f schema.sql` 뒤에 `DATABASE_URL=… node src/migrate.js`를 추가합니다. 테스트가 "기준선 + 마이그레이션" 경로를 그대로 탑니다.
- **`design/run_test.sh`**: `schema.sql` 뒤에 `for f in migrations/*.sql; do $P -d t -f $f; done`.
- **테스트 `test/migrate.test.js`**: `run.sh`가 둘째 DB `t0`를 만들고 `schema.sql`과 데이터 1세트(스튜디오, 수업, 확정 예약)를 넣습니다. 테스트는 `ensureSchema`를 두 번 실행해 (a) 둘째 실행이 무변경인지, (b) `schema_migrations` 행 수가 파일 수와 같은지, (c) 기존 예약이 그대로인지, (d) `ops/consistency.sql`이 0행인지 봅니다.
- **문서**: `ops/runbook.md`에 "배포하면 부팅 때 자동 적용, 실패하면 서버가 뜨지 않고 이전 배포가 유지됨" 한 단락.

## 1. 앱 안 알림 (001)

launch-review 위험 4번(모르는 사이 대기 확정·차감)과 "알림은 파일럿 뒤 1순위"에 해당합니다. 알림 행은 DB 함수 안에서 만들어 예약 변경과 같은 트랜잭션에 묶습니다.

```sql
-- 001_notifications.sql
create table notifications (
  id bigserial primary key,
  member_id uuid not null references members(id),
  type text not null check (type in ('PROMOTED','CLASS_CANCELED','CLASS_CHANGED','ADMIN_CANCELED')),
  class_id uuid not null references classes(id),
  reservation_id uuid references reservations(id),
  data jsonb not null default '{}',
  created_at timestamptz not null default now(),
  read_at timestamptz,
  sent_at timestamptz            -- 9번 외부 발송용. 그 전에는 null
);
create index notifications_member on notifications (member_id, id desc);
create index notifications_unsent on notifications (id) where sent_at is null;
```

같은 파일에서 `schema.sql` 본문을 복사해 `create or replace`하고 아래 줄만 추가합니다.

- **`cancel_reservation`**
  - 승급 루프의 `v_promoted := w.id;` 앞: `insert into notifications (member_id,type,class_id,reservation_id) values (w.member_id,'PROMOTED',c.id,w.id);`
  - 상태를 CANCELED로 바꾼 뒤, `p_force and r.member_id <> p_member`이면 `'ADMIN_CANCELED'`를 넣습니다. `data = jsonb_build_object('refunded', r.status='CONFIRMED')`.
- **`fill_open_seats`**: 루프에서 승급할 때 `'PROMOTED'`.
- **`cancel_class`**: 예약을 취소하는 update 앞에 `insert … select r.member_id,'CLASS_CANCELED',c.id,r.id, jsonb_build_object('refunded', r.status='CONFIRMED') from reservations r where class_id=c.id and status in ('CONFIRMED','WAITLISTED')`.
- **시간 변경**: `PATCH /admin/classes/:id` 트랜잭션에서 `starts_at`이 달라졌으면 서버가 유효 예약자 전원에게 `'CLASS_CHANGED'`를 넣습니다. `data = {oldStartsAt}`.

**서버**

- 새 파일 `src/notify.js`: `renderNotification(row, tz)` → `{title, body}`. `Intl.DateTimeFormat('ko-KR', {timeZone: tz})`로 "12/8 월 19:00" 형태를 만듭니다. 9번 문자 발송도 이 함수를 씁니다.
- `GET /me/notifications` → `{unread, notifications:[{id,type,title,body,at,read,classId}]}`. 최근 50건, classes와 join.
- `POST /me/notifications/read` `{}` → `{ok:true}`. 내 미읽음 전부에 `read_at=now()`.

**문구**

| type | 제목 | 본문 |
|---|---|---|
| PROMOTED | 대기하던 수업이 확정됐어요 | `{일시} {수업명} · 수강권 1회가 차감됐어요. 못 오시면 '내 예약'에서 취소해 주세요.` |
| CLASS_CANCELED | 수업이 폐강됐어요 | `{일시} {수업명} · 차감된 1회는 돌려드렸어요.` 대기자는 `· 대기가 취소됐어요.` |
| CLASS_CHANGED | 수업 시간이 바뀌었어요 | `{수업명} · {전 일시} → {새 일시}. 어려우시면 '내 예약'에서 취소해 주세요.` |
| ADMIN_CANCELED | 스튜디오에서 예약을 취소했어요 | `{일시} {수업명}` + refunded면 `· 차감된 1회는 돌려드렸어요.` |

**화면**

- `index.html` 하단 내비에 4번째 탭 "알림". 미읽음이 있으면 숫자 배지를 붙입니다.
- 앱을 열 때와 탭을 바꿀 때 조회합니다. 미읽음이 있으면 수업 화면 맨 위에 `새 알림 n개 ›` 띠를 보여 줍니다.
- 알림 탭에 들어가면 목록을 그린 뒤 `read`를 호출합니다. 빈 상태 문구: `아직 알림이 없어요.`
- `admin.html`의 수정·폐강 안내 "회원에게 따로 알려 주세요"는 `예약한 회원의 앱 '알림'에 표시돼요. 급하면 직접 연락해 주세요.`로 바꿉니다.

**테스트 `test/notify.test.js`**

- 취소 → 대기자에게 PROMOTED 1건
- 정원 늘림 → PROMOTED
- 폐강 → 확정·대기 모두 CLASS_CANCELED, `refunded` 값이 다름
- 시간 변경 → CLASS_CHANGED (이름만 바꾸면 없음)
- 관리자 취소 → ADMIN_CANCELED (본인 취소는 없음)
- 다른 회원 알림은 보이지 않음, `read` 뒤 `unread`가 0

**문서**: `guide.html` "아직 알림이 오지 않아요" 문단, `admin-guide.html` 경고, `pilot-kit.html` 143·153·154행, `api.md` 133행.

## 2. 출석 체크와 노쇼 (002)

```sql
-- 002_attendance.sql
alter table reservations add column attendance text check (attendance in ('ATTENDED','NO_SHOW')),
  add column attendance_at timestamptz,
  add constraint attendance_only_confirmed check (attendance is null or status = 'CONFIRMED');
```

기존 `cancel_reservation`·`cancel_class`의 CANCELED update가 이 제약에 걸리지 않도록, 같은 파일에서 두 함수의 update에 `attendance = null`을 추가합니다. 001 뒤의 최신 본문을 복사해야 합니다.

- **`PATCH /admin/reservations/:id/attendance`** `{attendance: 'ATTENDED'|'NO_SHOW'|null}` → `{id, attendance}`
  - 내 스튜디오의 CONFIRMED 예약이 아니면 404.
  - 수업 시작 30분 전보다 이르면 새 오류 `ATTENDANCE_TOO_EARLY` `[409, '수업 시작 30분 전부터 체크할 수 있어요']`.
  - 수강권은 건드리지 않습니다(이미 차감됨). 노쇼 벌칙은 대표 결정 사항입니다.
- `GET /admin/classes/:id/reservations`에 `attendance`를 추가합니다.
- `GET /admin/members`에 `noShows30d`를 추가합니다.
- `GET /me/reservations?tab=past`에 `attendance`를 추가합니다.

**화면**

- 명단(`roster()`)의 확정 행에 `출석` / `결석` 토글 2개. 누른 쪽이 채워지고 다시 누르면 해제됩니다.
- 수업 시작 30분 전까지는 지금처럼 `취소`만 보입니다.
- 명단 머리: `출석 n · 결석 n · 미체크 n`.
- 회원 카드에 `최근 30일 결석 n회`(0이면 숨김).
- 회원 "지난" 탭 칩: `출석` / `결석` / 미체크는 `참석` 대신 `수강`.

**테스트(`classes.test.js`에 추가)**: 시작 전 409, 시작 후 체크·변경·해제, 대기 예약 404, 다른 스튜디오 404, 회원 토큰 403, 출석 체크된 예약을 관리자 취소해도 오류 없음, `noShows30d` 집계.

**문서**: `admin-guide.html` 35행, `pilot-kit.html` 155행, README.

## 3. 예약 오픈 시각 (003)

```sql
-- 003_opens_at.sql
alter table classes add column opens_at timestamptz,   -- null = 등록 즉시
  add constraint opens_before_start check (opens_at is null or opens_at < starts_at);
```

- **`reserve_class`**: 멱등 재응답 블록 뒤, `CLASS_STARTED` 검사 앞에 `if c.opens_at is not null and now() < c.opens_at then raise exception 'NOT_OPEN_YET'; end if;`
- **`errors.js`**: `NOT_OPEN_YET: [409, '아직 예약이 열리지 않았어요']`
- **`POST`/`PATCH /admin/classes`**: `opensAt`(ISO 또는 null)을 받습니다. PATCH는 키가 있을 때만 바꾸고, `opensAt >= startsAt`이면 400.
- **`classDto`**: `opensAt`과 `open`을 추가합니다. `open`은 서버 시계로 판정해 회원 폰 시계 오차를 피합니다. 목록 쿼리에 `(c.opens_at is null or c.opens_at <= now()) as open`.

**화면**

- 관리자 등록 폼에 `예약 오픈` 선택: `등록하면 바로` / `수업 N일 전 HH:MM`(숫자 + time 입력). 반복 등록은 수업마다 상대 계산해 절대 시각으로 보냅니다.
- 수정 폼에는 `datetime-local` 하나. 비우면 즉시 오픈입니다.
- 관리자 카드 부제에 `예약 오픈 12/1 09:00`(오픈 전일 때만).
- 회원 `classCard`: `open=false`이면 버튼 대신 회색 칩 `12/1 09:00 오픈`.
- 가장 가까운 `opensAt`에 `setTimeout`(최대 1시간 이내일 때만)으로 `refresh()`를 겁니다.
- `NOT_OPEN_YET` 응답이 오면 토스트를 띄우고 새로고침합니다.

**테스트**: 오픈 전 409(예약 행 0), 오픈 후 201, null은 즉시, 멱등 재요청은 그대로 재응답, PATCH로 당기기·없애기, `opensAt >= startsAt` 400. 기존 부하 테스트는 그대로 통과해야 합니다.

**문서**: `pilot-kit.html` 156행, `admin-guide.html`, `api.md`.

## 4. 지표, 관리자 현황, 오류 웹훅

마이그레이션은 없습니다. 1·2번 뒤에 구현해야 승급 수와 노쇼가 잡힙니다.

- **`GET /ops/metrics?studioId=&from=&to=`** (기본은 최근 14일, 스튜디오별 배열)

```json
{"from":"…","to":"…","studios":[{"id":"…","name":"…",
 "members":20,"membersLoggedIn":17,"membersBooked":14,
 "reservations":132,"confirmed":118,"waitlisted":14,"canceledByMember":21,"canceledLate":3,
 "promotions":9,"classCanceled":1,"attended":80,"noShow":6,"unchecked":12,"noShowRate":0.07,
 "overbooked":0}],
 "latency":{"reservePostCount":412,"p50Ms":18,"p95Ms":61,"since":"…"}}
```

  - `promotions`: `notifications`에서 type이 PROMOTED인 건수.
  - `canceledLate`: USE는 있고 REFUND가 없는 취소(`passHistory`의 `forfeited`와 같은 정의).
  - `overbooked`: `confirmed_count > capacity`인 수업 수.
  - `membersLoggedIn`: `last_login_at is not null`.
  - `latency`: `POST /reservations` 처리 시간을 메모리 링버퍼 1000개에 담아 계산합니다. 재시작하면 초기화됩니다. 로드맵의 p95 1초 게이트용입니다.
- **`GET /admin/stats?days=7|30`** (관리자, 자기 스튜디오): 같은 집계 + `byDay:[{date, reservations, confirmedSeats, capacity}]`. 집계 SQL은 함수 하나로 공유합니다.
- **관리자 화면**: 내비에 `현황` 탭. `7일 / 30일` 전환, 숫자 타일 6개(예약, 취소, 대기 확정, 출석률, 결석, 좌석 채움률), 날짜별 표. 차트는 넣지 않습니다.
- **오류 웹훅**: `ALERT_WEBHOOK_URL`이 있으면 500 응답 때 `{text:"[studiomate] 500 METHOD PATH: message"}`를 POST합니다. 5분에 1번으로 제한하고 실패는 무시하며, 개인정보는 넣지 않습니다. 없으면 아무것도 하지 않습니다. `render.yaml`에 `sync:false` 키로 추가합니다. 주소는 대표가 정합니다.

**테스트**: `ops.test.js`에 토큰 없으면 403, 시나리오 뒤 숫자 일치, 스튜디오 격리. `/admin/stats`는 회원 403. 웹훅은 로컬 가짜 서버로 1회 수신과 횟수 제한을 봅니다.

**문서**: `ops/runbook.md`에 12/21 판정용 호출 예시, `pilot-kit.html` 지표 절.

## 5. 회원 일괄 등록

스키마 변경은 없습니다.

- **`POST /admin/members/import`** `{rows:[{name, phone, passName?, count?, expiresOn?}]}`, 최대 200행.
  - 한 트랜잭션 안에서 행마다 savepoint를 둡니다.
  - 응답 `{results:[{row, status:'created'|'duplicate'|'invalid', reason?, member?, link?, code?}], created, skipped}`.
  - `count`가 있으면 `grant_pass`를 호출합니다. `passName` 기본값은 `${count}회권`, `expiresOn`은 필수입니다.
  - 중복(`PHONE_TAKEN`)은 건너뜁니다. 수강권도 주지 않아 다시 붙여 넣어도 안전합니다.
  - 링크는 기존 `issueCode(revokeSessions:false)`를 씁니다.
  - 본문 한도 64KB는 200행에 충분합니다.

**화면**(`admin.html` 회원 탭 상단 `여러 명 한 번에 등록` 접이식)

- textarea 안내: `한 줄에 한 명: 이름, 전화번호, 횟수, 만료일(2027-03-31). 횟수와 만료일은 비워도 돼요. 엑셀에서 복사해 붙여 넣어도 돼요.` 쉼표와 탭을 모두 읽습니다.
- `확인` 버튼으로 미리보기 표를 보여 줍니다. 클라이언트에서 형식 오류를 표시하고, `n명 등록` 버튼으로 보냅니다.
- 결과: `등록 n명, 이미 있음 n명, 오류 n명`. 생성된 회원별 `안내 문구 복사` + `전체 복사`(이름 — 링크 줄 목록).
- 링크는 이 화면을 벗어나면 다시 볼 수 없다는 문구를 넣습니다(기존 `codeCard`와 같음).

**테스트**: 혼합 입력(정상, 중복, 전화 오류, 횟수만 있고 만료 없음)별 상태, 생성 회원 링크로 로그인, 수강권 잔여, 재전송 시 전부 duplicate이고 수강권이 늘지 않음, 201행 400, 회원 토큰 403.

**문서**: `admin-guide.html`, `ops/onboarding.md`(11번).

## 6. 수강권 조정·기간 변경 (004)

```sql
-- 004_ledger_actor.sql
alter table pass_ledger add column created_by uuid references members(id);
```

- **`POST /admin/passes/:id/adjust`** `{delta:int≠0, note:string(필수, 1~100자)}`
  - 수강권을 `for update`로 잠그고 소유 회원의 스튜디오를 확인합니다.
  - 조정 뒤 잔여가 음수면 새 오류 `BALANCE_BELOW_ZERO` `[409, '남은 횟수보다 많이 뺄 수 없어요']`.
  - `pass_ledger`에 ADJUST 행을 넣고 `created_by`를 채웁니다. 응답 `{remaining}`.
  - 회수는 "남은 횟수만큼 빼기"로 합니다. 삭제는 없습니다.
- **`PATCH /admin/passes/:id`** `{expiresOn}`: `>= starts_on`. 변경 이력은 ADJUST가 `delta<>0`이라 원장에 못 남기므로 `console.log` 감사 한 줄로 남깁니다. 기간 변경용 감사 테이블은 만들지 않습니다.
- `grant_pass`의 GRANT에도 `created_by`를 채웁니다. 서버에서 지급 직후 update하면 함수 시그니처를 건드리지 않습니다.
- 기존 `passHistory`가 ADJUST의 note를 이미 내려 줍니다.

**화면**(관리자 회원 카드의 수강권 내역 각 수강권 머리)

- `횟수 조정`: 숫자(±), 사유(필수). 안내 문구 `회원의 수강권 내역에 사유와 함께 남아요.`
- `만료일 변경`: date 입력.

**테스트(`history.test.js`)**: +/− 조정이 내역에 사유와 함께 보임, 0·사유 없음 400, 음수 초과 409, 다른 스튜디오 404, 만료 연장 뒤 예약 가능, 동시 조정과 예약에서 잔여가 음수가 안 됨(consistency 0행).

**문서**: README "횟수 수동 조정" 문구 삭제, `admin-guide.html`.

## 7. 회원 수정·이용 중지 (005)

```sql
-- 005_member_deactivate.sql
alter table members add column deactivated_at timestamptz;
```

- **`PATCH /admin/members/:id`** `{name?, phone?}`: 번호 중복은 `PHONE_TAKEN`. 번호가 바뀌면 `issueCode`로 새 링크를 발급해 응답에 넣습니다(링크에 전화번호가 들어 있습니다).
- **`POST /admin/members/:id/deactivate`** (role이 member인 경우만), 한 트랜잭션에서:
  - `deactivated_at=now()`, `token_epoch+1`, 살아 있는 `login_codes` revoke.
  - 미래의 유효 예약을 `cancel_reservation(admin, id, true)`로 순회 취소합니다(환급, 대기 승급).
  - 응답 `{canceled:n}`.
- **`POST /admin/members/:id/reactivate`**.
- **차단**: 인증 미들웨어의 조회에 `deactivated_at is null`을 추가합니다. `verifyCode`의 select에도 `m.deactivated_at is null`.
- `/admin/members`는 기본으로 활성 회원만, `?all=1`이면 `deactivated:true`를 포함합니다.
- 삭제는 없습니다(예약·원장 FK 보존). 개인정보 삭제 요청 처리 방식은 대표 결정으로 넘깁니다.

**화면**

- 회원 카드에 `정보 수정`, `이용 중지`. 확인 문구: `로그인이 끊기고 예정된 예약 n건이 취소돼요(횟수 반환). 수강권과 기록은 남아요.`
- 목록 아래 `중지된 회원 보기` 토글과 `다시 사용`.

**테스트(`auth.test.js`)**: 중지 뒤 기존 토큰 401, 링크·코드 로그인 401, 미래 예약 취소 + 환급 + 대기 승급, 재활성 뒤 재발급 링크로 로그인, 관리자 대상 403, 번호 변경 뒤 옛 링크 무효.

## 8. 캘린더에 추가(.ics)

개선안 4번의 1단계이자 로드맵 p6 항목입니다. 스키마 변경은 없습니다.

- **`POST /reservations/:id/ics`** (본인의 CONFIRMED 예약만) → `{url:"/ics/<서명토큰>"}`. `auth.js`의 `sign({rid, exp: +10분})`을 재사용합니다.
- **`GET /ics/:token`** (auth:false): `text/calendar; charset=utf-8`, `content-disposition: attachment; filename="class.ics"`.
  - 현재 핸들러는 JSON만 반환하므로 `out.raw`(content-type + 문자열)를 `send`에 분기로 추가합니다.
  - 내용: `VEVENT` UID=`<reservationId>@studiomate`, DTSTART/DTEND(UTC), SUMMARY=`{수업명} ({강사})`, LOCATION=스튜디오 이름, `VALARM` 1시간 전. 줄바꿈은 CRLF, 텍스트는 이스케이프합니다.
- **화면**: 예약 완료 토스트 뒤 "내 예약 > 예정" 카드에 `캘린더에 추가` ghost 버튼(확정만). 누르면 `location.href = url`로 엽니다. 카톡 안 브라우저에서는 blob 다운로드보다 직접 이동이 안전합니다.
- **한계**: 일회성 추가라 시간 변경·취소가 캘린더에 반영되지 않습니다. `guide.html`에 한 줄 적습니다. 변경 사실은 1번 알림으로 전달됩니다.

**테스트**: 본인 확정 예약 200 + 필수 필드, 대기·남의 예약 404, 만료·위조 토큰 404, 토큰에 개인정보 없음.

## 9. 문자 어댑터, 발송함, `/auth/code/request`

업체 없이 끝까지 만들어 두고, 실제 업체는 파일 1개 추가로 붙입니다.

- **새 파일 `src/sender.js`**: `createSender(env)` → `{name, async send({to, text, kind})}`.
  - `SMS_PROVIDER=none`(기본): 발송함이 돌지 않고 sms 로그인도 불가합니다.
  - `SMS_PROVIDER=console`: `console.log`로 찍습니다. 번호는 뒤 4자리만, 인증번호 본문은 마스킹합니다.
  - 업체 추가 방법을 주석 10줄로 남깁니다.
  - `createServer` 옵션 `sender`로 주입합니다(테스트는 가짜 sender).
- **`POST /auth/code/request`** `{phone}` (auth:false)
  - mode가 sms가 아니면 `OTP_NOT_CONFIGURED`.
  - 회원이 있든 없든 항상 `200 {ok:true}`(번호 존재 여부 비노출).
  - 제한: 번호당 60초에 1회, 하루 5회(`login_codes`에서 `channel='sms'`를 셉니다). IP당 기존 `tooMany` 패턴. 초과하면 `TOO_MANY_ATTEMPTS`.
  - `codes.js`의 `issueCode`에 옵션 `kinds:['code']`를 추가합니다. 링크를 폐기·재발급하지 않고 `revokeSessions:false`, `channel:'sms'`, TTL 5분(`ttlHours` 인자화).
  - 본문: `[스튜디오메이트] 인증번호 123456 (5분 안에 입력)`.
  - sender가 none인데 mode가 sms면 `index.js`가 부팅을 거부합니다.
- **발송함**: `index.js`에서 `sender.name !== 'none'`일 때만 30초 간격으로 돕니다.
  - `notifications`에서 `sent_at is null and created_at > now() - interval '1 hour'`인 행을 `for update skip locked limit 20`으로 집습니다.
  - `renderNotification` → `send` → `sent_at=now()`. 실패하면 다음 주기에 재시도하고, 1시간이 지나면 포기합니다.
  - 로직은 `src/outbox.js`의 `drainOutbox(pool, sender, tz)`로 분리해 테스트합니다.
- **화면**: `index.html` 로그인에서 `/auth/config`의 mode가 sms일 때만 `인증번호 받기` 버튼과 60초 재전송 타이머를 보입니다. `admin_code` 모드 화면은 그대로입니다.

**테스트**: sms 모드에서 요청 → 가짜 sender가 받은 코드로 로그인 성공, 미가입 번호도 200이고 발송 0, 60초 내 재요청 429, 기존 개인 링크가 살아 있음, `admin_code` 모드 501, `drainOutbox`가 1번 알림을 1회만 발송(두 번 돌려도 중복 없음).

**문서**: README "아직 없는 것" → "업체 구현 파일만 남음", `render.yaml`에 `SMS_PROVIDER`(기본 none).

## 10. 스튜디오 기본값 (006)

```sql
-- 006_studio_defaults.sql
alter table studios add column default_capacity int not null default 6 check (default_capacity > 0),
  add column default_cancel_cutoff_minutes int not null default 120 check (default_cancel_cutoff_minutes >= 0),
  add column default_open_days_before int check (default_open_days_before >= 0),   -- null = 즉시
  add column default_open_time time;
```

- `GET /admin/studio` → `{name, defaultCapacity, defaultCancelCutoffMinutes, defaultOpenDaysBefore, defaultOpenTime}`
- `PATCH /admin/studio`: 같은 키(이름 포함).
- `POST /admin/classes`에서 `cancelCutoffMinutes`가 없으면 스튜디오 기본값을 씁니다(지금은 120 고정).
- **화면**: 관리자 내비에 `설정`을 따로 만들지 않고 `현황` 탭 아래 `스튜디오 설정` 접이식 폼을 둡니다. 수업 등록 폼의 정원·취소 마감·예약 오픈 초기값을 여기서 채웁니다.

**테스트**: 조회·수정, 검증 400, 다른 스튜디오에 영향 없음, 기본값이 새 수업에 반영됨.

## 11. 문서 (코드 없음, 로드맵 p5)

- `ops/onboarding.md`: 새 스튜디오 추가 체크리스트. `/ops/studios` → 관리자 링크 전달 → 설정(10) → 수업 반복 등록 → 일괄 등록(5) → 1주 뒤 `/ops/metrics`(4) 확인 기준.
- `ops/support.md`: 문의 분류표(`pilot-kit.html` 140행대 표를 확장), 응답 기준 초안, 장애 시 전화 예약 복귀. 연락처·응답 시간은 `[대표 확정]` 표시로 비워 둡니다.
- `app/public/terms.html`: 이용약관 초안. `privacy.html`과 같은 방식으로 `/auth/config` 값을 치환하고 상단에 "초안" 표시를 둡니다. 로그인 화면 링크는 대표 승인 뒤에 겁니다(지금은 파일만).
- `studiomate-roadmap.html`은 launch-review에서 "더 고치지 않음"으로 정했으므로 손대지 않습니다. 진행은 `pilot-kit.html`에만 반영합니다.

---

## 기각·보류

| 항목 | 판단 | 이유 |
|---|---|---|
| 리마인더(전날·1시간 전) | 보류 | 앱 안 알림으로는 의미가 없습니다. 9번 발송함에 예약 작업만 얹으면 되므로 업체 확정 뒤 30분 작업입니다. .ics의 VALARM이 임시 대체입니다. |
| 캘린더 구독(ICS feed) | 보류 | 장기 비밀 URL 관리가 필요하고 로드맵도 "다음 계획"입니다. |
| 잔여석 캐시·대기 토큰(Redis) | 기각 | `api.md` 9행대로 행 잠금으로 충분합니다. 4번의 p95 수치로 재판단합니다. |
| 승급 10분 응답제 | 보류 | 정책 변경이고 알림 채널이 전제입니다. 대표 결정 사항입니다. |
| 결제, 요금제, 정산 | 기각 | 업체와 대표 결정이 필요합니다. |
| 회원 자체 가입 | 보류 | 문자 인증(9번 + 업체)이 전제입니다. 코드상 `signupOpen`만 열면 됩니다. |
| 강사 계정·권한 분리 | 기각 | 요청 근거가 없습니다. |
| 수강권 EXPIRE 원장 행 | 기각 | 만료는 `expires_on`으로 이미 차단되고 내역에 "만료" 칩이 있습니다. |
| 다중 스튜디오 추가 작업 | 불필요 | `/ops/studios` + 5·10·11번으로 충분합니다. |
| 스켈레톤 로딩 | 기각 | 응답이 수십 ms 규모라 효과가 없습니다. |

## 대표 결정 모음 (빌드와 무관, 나중에 일괄)

1. 문자·알림톡 업체, 발신번호 등록, 비용. 확정되면 9번에 업체 파일 1개를 추가하고 `AUTH_MODE=sms` 전환 여부를 정합니다.
2. 대기 승급 정책: 지금의 자동 확정·즉시 차감을 유지할지, 10분 응답제로 갈지. 취소 마감 이후에 승급된 회원에게 무료 취소 유예를 줄지도 함께 정해야 합니다.
3. 노쇼 정책: 2번은 기록만 합니다. 벌칙과 회원 화면 노출 수위.
4. 스튜디오별 예약 오픈 기본 규칙(예: 수업 7일 전 09:00)과 취소 마감 기본값. 10번에 입력합니다.
5. 오류 알림 받을 곳(`ALERT_WEBHOOK_URL`)과 외부 가동 감시 서비스 가입.
6. 이용약관·개인정보처리방침 문구 승인, 운영 주체명과 문의 연락처, 보관 기간, 삭제 요청 처리 방식(7번은 중지만 지원).
7. 문의 창구와 응답 시간 기준(`ops/support.md`의 빈칸).
8. 요금제와 정산, 도메인, 웹 공개 대 앱스토어, 전화 병행 종료 시점.
9. 12/21 판정 기준 수치 확정(4번이 숫자를 제공).
10. 회원 자체 가입 개방 여부.
11. Render 배포, 파일럿 스튜디오 확정, 실제 폰 확인(기존 차단 항목).

## 구현 시 주의

- **001·002·003이 같은 DB 함수를 차례로 다시 씁니다.** 각 마이그레이션은 직전 마이그레이션의 최신 본문을 복사해야 합니다. 002는 001의 `cancel_reservation`·`cancel_class`가 기준이고, 003의 `reserve_class`는 `schema.sql`이 기준입니다. 반환 타입을 바꾸면 `create or replace`가 실패하므로 바꾸지 않습니다.
- **`design/test.sql`은 마이그레이션 적용 뒤에도 통과해야 합니다.** 0번에서 `design/run_test.sh`를 같이 고칩니다.
- **`ops/consistency.sql`에 2줄 추가**: 출석이 찍혔는데 CONFIRMED가 아닌 예약(002), `opens_at >= starts_at`(003). 둘 다 제약으로 막히지만 점검에도 넣습니다.
- **`login_codes_one_active` 유니크 인덱스**: 9번의 `kinds:['code']` 발급은 code 종류만 revoke한 뒤 insert해야 합니다.
- **7번의 인증 미들웨어 변경은 모든 요청 경로입니다.** 기존 59개 테스트 전체 통과를 확인합니다.

### Critical Files for Implementation
- /home/user/make/app/src/server.js
- /home/user/make/app/src/index.js (`ensureSchema` → 새 `/home/user/make/app/src/migrate.js`, 새 디렉터리 `/home/user/make/design/migrations/`)
- /home/user/make/design/schema.sql (기준선, 함수 본문 복사 원본)
- /home/user/make/app/public/admin.html
- /home/user/make/app/public/index.html
- /home/user/make/app/test/run.sh (그리고 `/home/user/make/app/src/codes.js`, `/home/user/make/app/src/errors.js`)