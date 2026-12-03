// 스튜디오 지표 집계. /ops/metrics 와 /admin/stats 가 같이 쓴다.
// 기간은 "수업 시작 시각"이 [from, to) 안에 드는 수업 기준.
// 날짜는 연결 시간대(STUDIO_TZ) 기준으로 나뉜다.
const SUMMARY = `
with cls as (
  select c.* from classes c where c.studio_id = $1 and c.starts_at >= $2 and c.starts_at < $3
), res as (
  select r.*, c.canceled_at as class_canceled_at, c.starts_at,
         exists (select 1 from notifications n where n.reservation_id = r.id and n.type = 'ADMIN_CANCELED') as admin_canceled,
         (exists (select 1 from pass_ledger l where l.reservation_id = r.id and l.type = 'USE')
          and not exists (select 1 from pass_ledger l where l.reservation_id = r.id and l.type = 'REFUND')) as forfeited
  from reservations r join cls c on c.id = r.class_id
)
select
  (select count(*) from members m where m.studio_id = $1 and m.role = 'member')::int as members,
  (select count(*) from members m where m.studio_id = $1 and m.role = 'member' and m.last_login_at is not null)::int as members_logged_in,
  (select count(distinct member_id) from res)::int as members_booked,
  (select count(*) from res)::int as reservations,
  (select count(*) from res where status = 'CONFIRMED')::int as confirmed,
  (select count(*) from res where status = 'WAITLISTED')::int as waitlisted,
  (select count(*) from res where status = 'CANCELED' and class_canceled_at is null and not admin_canceled)::int as canceled_by_member,
  (select count(*) from res where status = 'CANCELED' and class_canceled_at is null and not admin_canceled and forfeited)::int as canceled_late,
  (select count(*) from res where status = 'CANCELED' and admin_canceled)::int as admin_canceled,
  (select count(*) from notifications n join cls c on c.id = n.class_id where n.type = 'PROMOTED')::int as promotions,
  (select count(*) from cls where canceled_at is not null)::int as class_canceled,
  (select count(*) from res where attendance = 'ATTENDED')::int as attended,
  (select count(*) from res where attendance = 'NO_SHOW')::int as no_show,
  (select count(*) from res where status = 'CONFIRMED' and attendance is null and class_canceled_at is null and starts_at < now())::int as unchecked,
  (select count(*) from cls where canceled_at is null)::int as classes,
  (select coalesce(sum(capacity), 0) from cls where canceled_at is null)::int as capacity,
  (select coalesce(sum(confirmed_count), 0) from cls where canceled_at is null)::int as confirmed_seats,
  (select count(*) from cls where confirmed_count > capacity)::int as overbooked`;

const BY_DAY = `
select to_char(c.starts_at::date, 'YYYY-MM-DD') as date,
       (select count(*) from reservations r where r.class_id = any(array_agg(c.id)))::int as reservations,
       coalesce(sum(c.confirmed_count) filter (where c.canceled_at is null), 0)::int as confirmed_seats,
       coalesce(sum(c.capacity) filter (where c.canceled_at is null), 0)::int as capacity
from classes c where c.studio_id = $1 and c.starts_at >= $2 and c.starts_at < $3
group by c.starts_at::date order by 1`;

const camel = (s) => s.replace(/_(\w)/g, (_, c) => c.toUpperCase());

export async function studioStats(q, studioId, from, to, { byDay = false } = {}) {
  const [row] = await q(SUMMARY, [studioId, from, to]);
  const out = Object.fromEntries(Object.entries(row).map(([k, v]) => [camel(k), v]));
  const checked = out.attended + out.noShow;
  out.noShowRate = checked ? Math.round((out.noShow / checked) * 100) / 100 : null;
  out.fillRate = out.capacity ? Math.round((out.confirmedSeats / out.capacity) * 100) / 100 : null;
  if (byDay) out.byDay = await q(BY_DAY, [studioId, from, to]).then((rows) => rows.map((r) => ({
    date: r.date, reservations: r.reservations, confirmedSeats: r.confirmed_seats, capacity: r.capacity })));
  return out;
}

// 처리 시간 링버퍼(최근 n개). 재시작하면 초기화된다.
export function latencyRing(n = 1000) {
  const buf = []; let i = 0; const since = new Date();
  return {
    add(ms) { if (buf.length < n) buf.push(ms); else { buf[i] = ms; i = (i + 1) % n; } },
    summary() {
      const s = [...buf].sort((a, b) => a - b);
      const p = (x) => (s.length ? Math.round(s[Math.min(s.length - 1, Math.floor(x * s.length))]) : null);
      return { reservePostCount: s.length, p50Ms: p(0.5), p95Ms: p(0.95), since: since.toISOString() };
    },
  };
}

// 500 오류 알림 웹훅. 5분에 1번, 실패는 무시. 개인정보(본문, 헤더, 쿼리)는 넣지 않는다.
export function alerter(url, { intervalMs = 5 * 60e3, fetchFn = globalThis.fetch } = {}) {
  let last = 0;
  return (method, pathname, err) => {
    if (!url || Date.now() - last < intervalMs) return false;
    last = Date.now();
    const msg = String(err?.code || err?.message || 'error').slice(0, 200).replace(/\d{9,}/g, '…');
    fetchFn(url, { method: 'POST', headers: { 'content-type': 'application/json' },
      body: JSON.stringify({ text: `[studiomate] 500 ${method} ${pathname}: ${msg}` }) }).catch(() => {});
    return true;
  };
}
