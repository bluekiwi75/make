// 관리자: 수업 목록, 수정, 정원 변경, 폐강
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import pg from 'pg';
import { createServer } from '../src/server.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 10 });
const server = createServer(pool, { secret: 's', otpMode: 'dev' });
let base, admin, studioId, otherAdmin;
const hours = (h) => new Date(Date.now() + h * 3600e3).toISOString();
async function call(method, path, { token, body, idem } = {}) {
  const r = await fetch(base + path, { method, headers: { 'content-type': 'application/json',
    ...(token ? { authorization: `Bearer ${token}` } : {}), ...(idem ? { 'idempotency-key': idem } : {}) },
    body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, body: await r.json() };
}
async function adminOf(name, phone) {
  const { rows: [s] } = await pool.query('insert into studios (name) values ($1) returning id', [name]);
  await pool.query(`insert into members (studio_id, name, phone, role) values ($1, '관리자', $2, 'admin')`, [s.id, phone]);
  return { id: s.id, token: (await call('POST', '/auth/login', { body: { phone, code: '000000' } })).body.token };
}
let n = 0;
async function member(passes = 10) {
  const phone = `0105${String(++n).padStart(7, '0')}`;
  const t = (await call('POST', '/auth/signup', { body: { studioId, name: `회원${n}`, phone, code: '000000' } })).body.token;
  const id = JSON.parse(Buffer.from(t.split('.')[0], 'base64url')).sub;
  await pool.query('select grant_pass($1, $2, $3, $4)', [id, '10회권', passes, '2099-12-31']);
  return t;
}
const newClass = async (capacity, h = 30) => (await call('POST', '/admin/classes', { token: admin, body: {
  name: '매트', instructor: '지윤', startsAt: hours(h), endsAt: hours(h + 1), capacity } })).body.id;
const reserve = (t, id) => call('POST', '/reservations', { token: t, body: { classId: id }, idem: randomUUID() });
const left = async (t) => (await call('GET', '/me/pass', { token: t })).body.totalRemaining;

before(async () => {
  await new Promise((r) => server.listen(0, r)); base = `http://localhost:${server.address().port}`;
  const a = await adminOf('수업점', '01077770001'); admin = a.token; studioId = a.id;
  otherAdmin = (await adminOf('다른점', '01077770002')).token;
});
after(async () => { server.close(); await pool.end(); });

test('끝 시간이 시작보다 빠르거나 같으면 400 (예전에는 500)', async () => {
  const bad = await call('POST', '/admin/classes', { token: admin, body: { name: 'x', instructor: 'y', startsAt: hours(5), endsAt: hours(4), capacity: 3 } });
  assert.equal(bad.status, 400);
  const id = await newClass(3);
  assert.equal((await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { endsAt: hours(29) } })).status, 400);
  assert.equal((await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { name: '  ' } })).status, 400);
});

test('수업 수정: 이름, 강사, 시간이 바뀌고 회원 목록에 반영', async () => {
  const id = await newClass(3);
  const start = hours(31);
  const r = await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { name: '리포머', instructor: '하나', startsAt: start, endsAt: hours(32) } });
  assert.equal(r.status, 200); assert.equal(r.body.name, '리포머'); assert.equal(r.body.instructor, '하나');
  const t = await member();
  const c = (await call('GET', `/classes?from=${hours(0)}&to=${hours(48)}`, { token: t })).body.classes.find((x) => x.id === id);
  assert.equal(c.name, '리포머'); assert.equal(Date.parse(c.startsAt), Date.parse(start));
});

test('정원을 늘리면 대기자가 순서대로 확정, 줄일 때 확정 인원 아래는 거부', async () => {
  const id = await newClass(1);
  const [a, b, c] = [await member(), await member(), await member()];
  await reserve(a, id); await reserve(b, id); await reserve(c, id);
  const up = await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { capacity: 2 } });
  assert.equal(up.body.promoted, 1); assert.equal(await left(b), 9); assert.equal(await left(c), 10);
  const down = await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { capacity: 1 } });
  assert.equal(down.status, 409); assert.equal(down.body.code, 'CAPACITY_BELOW_CONFIRMED');
});

test('폐강: 확정자 전원 환급, 대기 취소, 목록에서 사라지고 다시 예약 불가', async () => {
  const id = await newClass(2, 1);   // 1시간 뒤 시작: 회원 취소였다면 환급 안 되는 시점
  const [a, b, c] = [await member(), await member(), await member()];
  await reserve(a, id); await reserve(b, id); await reserve(c, id);
  assert.equal(await left(a), 9);
  const r = await call('POST', `/admin/classes/${id}/cancel`, { token: admin });
  assert.equal(r.status, 200); assert.deepEqual(r.body, { refunded: 2, waitlistCanceled: 1 });
  assert.equal(await left(a), 10); assert.equal(await left(b), 10); assert.equal(await left(c), 10);
  const list = (await call('GET', `/classes?from=${hours(0)}&to=${hours(48)}`, { token: a })).body.classes;
  assert.ok(!list.some((x) => x.id === id), '회원 목록에서 빠져야 함');
  const again = await reserve(await member(), id);
  assert.equal(again.status, 409); assert.equal(again.body.code, 'CLASS_CANCELED');
  const canceledTab = (await call('GET', '/me/reservations?tab=canceled', { token: a })).body.reservations;
  assert.equal(canceledTab[0].classCanceled, true);
  const adminList = (await call('GET', `/admin/classes?from=${hours(0)}&to=${hours(48)}`, { token: admin })).body.classes;
  assert.equal(adminList.find((x) => x.id === id).canceled, true);
  assert.equal((await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { capacity: 5 } })).body.code, 'CLASS_CANCELED');
  const twice = await call('POST', `/admin/classes/${id}/cancel`, { token: admin });
  assert.deepEqual(twice.body, { refunded: 0, waitlistCanceled: 0 }, '두 번 눌러도 이중 환급 없음');
  assert.equal(await left(a), 10);
  const { rows } = await pool.query(`select count(*)::int n from pass_ledger where type = 'REFUND' and reservation_id in (select id from reservations where class_id = $1)`, [id]);
  assert.equal(rows[0].n, 2);
});

test('권한: 다른 스튜디오 관리자와 회원은 폐강·수정·목록 불가', async () => {
  const id = await newClass(3);
  assert.equal((await call('POST', `/admin/classes/${id}/cancel`, { token: otherAdmin })).status, 404);
  assert.equal((await call('PATCH', `/admin/classes/${id}`, { token: otherAdmin, body: { capacity: 9 } })).status, 404);
  assert.ok(!(await call('GET', '/admin/classes', { token: otherAdmin })).body.classes.some((x) => x.id === id));
  const t = await member();
  assert.equal((await call('POST', `/admin/classes/${id}/cancel`, { token: t })).status, 403);
});

test('폐강과 예약이 동시에 들어와도 폐강된 수업에 살아 있는 예약이 남지 않는다', async () => {
  const id = await newClass(5);
  const ms = []; for (let i = 0; i < 15; i++) ms.push(await member());
  await Promise.all([...ms.map((t) => reserve(t, id)), call('POST', `/admin/classes/${id}/cancel`, { token: admin })]);
  const { rows: [c] } = await pool.query(`select confirmed_count,
    (select count(*)::int from reservations where class_id = $1 and status in ('CONFIRMED','WAITLISTED')) as active from classes where id = $1`, [id]);
  assert.equal(c.confirmed_count, 0); assert.equal(c.active, 0);
  const { rows: bad } = await pool.query(`select 1 from members m join pass_balance b on b.member_id = m.id
    where m.studio_id = $1 and b.remaining <> 10 - (select count(*) from reservations r where r.member_id = m.id and r.status = 'CONFIRMED')`, [studioId]);
  assert.equal(bad.length, 0, '모든 회원의 횟수가 확정 예약 수와 맞아야 함');
});

/* ---------- 출석 체크 ---------- */
const roster = async (id) => (await call('GET', `/admin/classes/${id}/reservations`, { token: admin })).body.reservations;
const mark = (rid, attendance, token = admin) => call('PATCH', `/admin/reservations/${rid}/attendance`, { token, body: { attendance } });

test('출석: 시작 30분 전보다 이르면 409, 그 뒤 체크·변경·해제', async () => {
  const id = await newClass(3, 5); const a = await member(); await reserve(a, id);
  const [r] = await roster(id);
  const early = await mark(r.id, 'ATTENDED'); assert.equal(early.status, 409); assert.equal(early.body.code, 'ATTENDANCE_TOO_EARLY');
  await pool.query(`update classes set starts_at = now() - interval '10 minutes', ends_at = now() + interval '50 minutes' where id = $1`, [id]);
  assert.equal((await mark(r.id, 'ATTENDED')).body.attendance, 'ATTENDED');
  assert.equal((await mark(r.id, 'NO_SHOW')).body.attendance, 'NO_SHOW');
  assert.equal((await roster(id))[0].attendance, 'NO_SHOW');
  const past = (await call('GET', '/me/reservations?tab=past', { token: a })).body.reservations.find((x) => x.classId === id);
  assert.equal(past.attendance, 'NO_SHOW');
  const m = (await call('GET', '/admin/members', { token: admin })).body.members.find((x) => x.name === `회원${n}`);
  assert.equal(m.noShows30d, 1);
  assert.equal((await mark(r.id, null)).body.attendance, null);
  assert.equal(await left(a), 9, '출석 체크는 횟수를 건드리지 않음');
});

test('출석: 대기 예약·다른 스튜디오·회원 토큰·잘못된 값은 거부, 체크된 예약도 관리자 취소 가능', async () => {
  const id = await newClass(1, 0.25); const a = await member(), b = await member();
  await reserve(a, id); await reserve(b, id);
  const rs = await roster(id); const conf = rs.find((x) => x.status === 'CONFIRMED'), wait = rs.find((x) => x.status === 'WAITLISTED');
  assert.equal((await mark(wait.id, 'ATTENDED')).status, 404);
  assert.equal((await mark(conf.id, 'ATTENDED', otherAdmin)).status, 404);
  assert.equal((await mark(conf.id, 'ATTENDED', a)).status, 403);
  assert.equal((await mark(conf.id, 'LATE')).status, 400);
  assert.equal((await mark(conf.id, 'ATTENDED')).status, 200);
  const del = await call('DELETE', `/admin/reservations/${conf.id}`, { token: admin });
  assert.equal(del.status, 200);
  const { rows: [x] } = await pool.query('select status, attendance from reservations where id = $1', [conf.id]);
  assert.deepEqual(x, { status: 'CANCELED', attendance: null });
});

/* ---------- 예약 오픈 시각 ---------- */
test('오픈 시각: 오픈 전 409(예약 없음), 오픈 후 예약, null은 즉시, 시작 이후 오픈은 400', async () => {
  const mk = (opensAt) => call('POST', '/admin/classes', { token: admin, body: { name: '오픈', instructor: '지윤', startsAt: hours(30), endsAt: hours(31), capacity: 3, opensAt } });
  assert.equal((await mk(hours(31))).status, 400);
  const c = (await mk(hours(2))).body; assert.equal(c.open, false); assert.ok(c.opensAt);
  const a = await member();
  const listed = (await call('GET', `/classes?from=${hours(0)}&to=${hours(48)}`, { token: a })).body.classes.find((x) => x.id === c.id);
  assert.equal(listed.open, false);
  const r = await reserve(a, c.id); assert.equal(r.status, 409); assert.equal(r.body.code, 'NOT_OPEN_YET');
  const { rows: [z] } = await pool.query('select count(*)::int n from reservations where class_id = $1', [c.id]); assert.equal(z.n, 0);
  assert.equal(await left(a), 10);
  // 오픈을 앞당기기
  const p = await call('PATCH', `/admin/classes/${c.id}`, { token: admin, body: { opensAt: hours(-1) } });
  assert.equal(p.body.open, true);
  assert.equal((await reserve(a, c.id)).status, 201);
  // 없애기(null)와 시작 이후로 옮기기
  assert.equal((await call('PATCH', `/admin/classes/${c.id}`, { token: admin, body: { opensAt: null } })).body.opensAt, null);
  assert.equal((await call('PATCH', `/admin/classes/${c.id}`, { token: admin, body: { opensAt: hours(40) } })).status, 400);
  const d = (await mk(null)).body; assert.equal(d.open, true); assert.equal((await reserve(await member(), d.id)).status, 201);
});

test('오픈 시각: 같은 멱등 키 재요청은 오픈 여부와 상관없이 처음 결과', async () => {
  const c = (await call('POST', '/admin/classes', { token: admin, body: { name: '멱등', instructor: '지윤', startsAt: hours(30), endsAt: hours(31), capacity: 3 } })).body;
  const a = await member(); const key = randomUUID();
  const r1 = await call('POST', '/reservations', { token: a, body: { classId: c.id }, idem: key });
  await call('PATCH', `/admin/classes/${c.id}`, { token: admin, body: { opensAt: hours(5) } });
  const r2 = await call('POST', '/reservations', { token: a, body: { classId: c.id }, idem: key });
  assert.equal(r1.status, 201); assert.equal(r2.status, 200, "재응답"); assert.equal(r2.body.reservationId, r1.body.reservationId);
});

test('스튜디오 설정: 조회·수정, 검증 400, 다른 스튜디오에 영향 없음, 취소 마감 기본값이 새 수업에 반영', async () => {
  const g = await call('GET', '/admin/studio', { token: admin });
  assert.equal(g.status, 200);
  assert.deepEqual(g.body, { name: '수업점', defaultCapacity: 6, defaultCancelCutoffMinutes: 120, defaultOpenDaysBefore: null, defaultOpenTime: null });
  const p = await call('PATCH', '/admin/studio', { token: admin, body: { defaultCapacity: 8, defaultCancelCutoffMinutes: 240, defaultOpenDaysBefore: 7, defaultOpenTime: '21:00' } });
  assert.equal(p.status, 200);
  assert.deepEqual(p.body, { name: '수업점', defaultCapacity: 8, defaultCancelCutoffMinutes: 240, defaultOpenDaysBefore: 7, defaultOpenTime: '21:00' });
  for (const bad of [{}, { defaultCapacity: 0 }, { defaultCancelCutoffMinutes: -1 }, { defaultOpenTime: '25:00' }, { name: ' ' }, { defaultOpenDaysBefore: 1.5 }])
    assert.equal((await call('PATCH', '/admin/studio', { token: admin, body: bad })).status, 400, JSON.stringify(bad));
  assert.equal((await call('GET', '/admin/studio', { token: otherAdmin })).body.defaultCancelCutoffMinutes, 120);
  const id = await newClass(3);
  const c = (await call('GET', `/admin/classes?from=${hours(0)}&to=${hours(48)}`, { token: admin })).body.classes.find((x) => x.id === id);
  assert.equal(c.cancelCutoffMinutes, 240);
  assert.equal((await call('PATCH', '/admin/studio', { token: admin, body: { defaultOpenDaysBefore: null, defaultOpenTime: null, defaultCancelCutoffMinutes: 120 } })).status, 200);
  assert.equal((await call('GET', '/admin/studio', { token: await member() })).status, 403);
});
