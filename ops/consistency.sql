-- 데이터 점검: 결과가 0행이면 정상. 매일 한 번 돌리고, 1행이라도 나오면 알림을 보낸다.
-- 사용: psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -At -f consistency.sql
select 'COUNTER_MISMATCH' as problem, c.id::text as ref,
       format('카운터 %s, 실제 확정 %s, 정원 %s', c.confirmed_count, a.n, c.capacity) as detail
from classes c
join lateral (select count(*)::int n from reservations r where r.class_id = c.id and r.status = 'CONFIRMED') a on true
where c.confirmed_count <> a.n or a.n > c.capacity

union all
select 'CANCELED_CLASS_ACTIVE', c.id::text, '폐강된 수업에 살아 있는 예약이 있음'
from classes c
where c.canceled_at is not null
  and exists (select 1 from reservations r where r.class_id = c.id and r.status in ('CONFIRMED', 'WAITLISTED'))

union all
select 'NEGATIVE_BALANCE', pass_id::text, format('남은 횟수 %s', remaining)
from pass_balance where remaining < 0

union all
select 'USE_LEDGER_MISSING', r.id::text, '확정 예약인데 차감 기록이 없음'
from reservations r
where r.status = 'CONFIRMED' and not exists (select 1 from pass_ledger l where l.reservation_id = r.id and l.type = 'USE')

union all
select 'WAITLIST_CHARGED', r.id::text, '대기 중인데 차감 기록이 있음'
from reservations r
where r.status = 'WAITLISTED' and exists (select 1 from pass_ledger l where l.reservation_id = r.id and l.type = 'USE')

union all
select 'REFUND_WITHOUT_USE', l.reservation_id::text, '차감 없이 환급 기록만 있음'
from pass_ledger l
where l.type = 'REFUND' and not exists (select 1 from pass_ledger u where u.reservation_id = l.reservation_id and u.type = 'USE')

union all
select 'OPEN_SEAT_WITH_WAITLIST', c.id::text,
       '빈자리가 있는데 수강권이 있는 대기자가 남아 있음(승급 누락)'
from classes c
where c.confirmed_count < c.capacity and c.canceled_at is null
  and exists (select 1 from reservations w
              where w.class_id = c.id and w.status = 'WAITLISTED'
                and exists (select 1 from pass_balance b where b.member_id = w.member_id
                            and b.remaining > 0 and b.starts_on <= current_date and b.expires_on >= current_date))

union all
select 'ATTENDANCE_NOT_CONFIRMED', r.id::text, '확정이 아닌 예약에 출석 기록'
from reservations r where r.attendance is not null and r.status <> 'CONFIRMED'

union all
select 'OPENS_AFTER_START', c.id::text, '예약 오픈이 수업 시작보다 늦음'
from classes c where c.opens_at is not null and c.opens_at >= c.starts_at;
