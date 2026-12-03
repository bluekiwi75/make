# 운영 절차 (MVP)

## 매일
- **Render**: 이 세션의 예약 작업이 `GET /ops/health`(헤더 `x-ops-token`)를 하루 한 번 부른다. `ok: true`면 정상, `problems`에 한 줄이라도 있으면 대표님께 알리고 그 수업·수강권을 원장(`pass_ledger`)으로 바로잡는다. 백업은 Render DB의 자동 백업(보존 기간은 요금제 화면에서 확인).
- **직접 운영 서버**: `psql "$DATABASE_URL" -At -f ops/consistency.sql` 출력이 없으면 정상. 백업은 `pg_dump -Fc "$DATABASE_URL" -f backup-$(date +%F).dump` (매일, 14일 보관, 서버 밖에도 한 부).
- 관리자가 잠기면 `POST /ops/admin-link {phone}`으로 새 관리자 링크를 만든다.

## 복구
```bash
createdb studiomate_restored
pg_restore -d studiomate_restored --no-owner backup-YYYY-MM-DD.dump
psql studiomate_restored -At -f ops/consistency.sql      # 문제 없는지 확인한 뒤 앱의 DATABASE_URL 교체
```
`ops/backup_drill.sh` 로 연습할 수 있다(임시 DB에서 백업→복구→점검까지 약 1초).

## 문제가 커졌을 때 기존 방식으로 되돌리기 (파일럿 기간)
1. 스튜디오에 알린다: 지금부터 전화·메신저로 예약을 받는다(파일럿 중에는 병행하고 있으므로 이미 가능).
2. 앱을 점검 상태로 둔다: 서버를 멈추거나 `AUTH_MODE=off`로 재시작해 로그인을 막는다(Render: Environment에서 값 변경 → 자동 재시작).
3. 현재 예약표를 내보낸다: 관리자 화면 "수업 → 명단", 또는
   `select c.starts_at, c.name, m.name, m.phone, r.status from reservations r join classes c on c.id=r.class_id join members m on m.id=r.member_id where r.status in ('CONFIRMED','WAITLISTED') and c.starts_at > now() order by 1;`
4. 앱 사용 중 차감된 횟수는 `pass_balance` 에서 회원별로 확인해 스튜디오 장부에 옮긴다.
5. 원인을 고친 뒤 다시 열고, 회원에게 공지한다.

## 배포 전 필수 확인
- `NODE_ENV=production`, `SECRET`(길고 무작위, 서버와 CLI 같은 값), `AUTH_MODE=admin_code`, HTTPS 뒤에서 실행.
- `AUTH_MODE=dev`는 운영에서 서버가 시작을 거부한다.

## DB 함수 갱신 (이미 만든 DB)
`schema.sql`은 처음 한 번만 적용한다. 이후 함수가 바뀌면 그 함수만 `create or replace function`으로 다시 실행한다.
- 2026-12 `cancel_reservation`: 관리자 취소 환급에 `note='관리자 취소'`를 남긴다(수강권 내역의 "관리자 취소 환급" 표시). 안 해도 동작은 같고, 내역에 "취소 환급"으로만 보인다.

## 인증번호
- 회원 등록·재발급: 관리자 화면 "회원" 탭. 코드는 화면에 한 번만 나오고 DB에는 해시만 남는다.
- 관리자 코드 분실: `node src/issue-code.js <휴대폰번호> [studioId]`
- 폰 분실·도난: 재발급하면 그 회원의 기존 로그인이 바로 끊긴다.
- 로그인 실패는 서버 로그에 `login failed phone=*뒤4자리 ip=...`로 남는다. 같은 IP에서 몰리면 차단(429) 상태인지 본다.

## 지표 보기 (12/21 판정용)

```bash
curl -s "$BASE/ops/metrics?from=2026-12-07T00:00:00%2B09:00&to=2026-12-21T00:00:00%2B09:00" -H "x-ops-token: $OPS_TOKEN"
```

| 판정에 쓰는 숫자 | 보는 법 |
|---|---|
| 회원 참여 | `membersLoggedIn / members`, `membersBooked / members` |
| 대기 자동 확정 | `promotions`(0보다 크면 대기 기능이 실제로 쓰였다) |
| 노쇼 | `noShowRate`, `unchecked`(크면 출석 체크가 안 되고 있다) |
| 안정성 | `overbooked`는 반드시 0, `latency.p95Ms`는 1000 미만 |

관리자는 화면의 `현황` 탭에서 7일/30일 숫자를 직접 봅니다. `latency`는 서버를 재시작하면 0부터 다시 쌓입니다.

