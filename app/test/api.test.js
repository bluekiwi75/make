import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import pg from 'pg';
import { createServer } from '../src/server.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 30 });
const server = createServer(pool, { secret: 'test-secret', otpMode: 'dev' });
let base, studioId, admin;

const hours = (h) => new Date(Date.now() + h * 3600e3).toISOString();
async function call(method, path, { token, body, idem } = {}) {
  const res = await fetch(base + path, {
    method,
    headers: { 'content-type': 'application/json',
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...(idem ? { 'idempotency-key': idem } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  return { status: res.status, body: await res.json() };
}
async function signup(name, phone) {
  const r = await call('POST', '/auth/signup', { body: { studioId, name, phone, code: '000000' } });
  assert.equal(r.status, 201);
  return r.body.token;
}
async function memberId(token) { return JSON.parse(Buffer.from(token.split('.')[0], 'base64url')).sub; }
async function grant(memberToken, count = 10) {
  const id = await memberId(memberToken);
  const r = await call('POST', `/admin/members/${id}/passes`, { token: admin,
    body: { name: `${count}회권`, count, expiresOn: '2099-12-31' } });
  assert.equal(r.status, 201);
}
async function newClass(capacity, startsInHours = 5) {
  const r = await call('POST', '/admin/classes', { token: admin, body: {
    name: '매트', instructor: '지윤', startsAt: hours(startsInHours), endsAt: hours(startsInHours + 1), capacity } });
  assert.equal(r.status, 201);
  return r.body.id;
}
const reserve = (token, classId, idem = randomUUID()) => call('POST', '/reservations', { token, body: { classId }, idem });
const left = async (token) => (await call('GET', '/me/pass', { token })).body.totalRemaining;

before(async () => {
  await new Promise((r) => server.listen(0, r));
  base = `http://localhost:${server.address().port}`;
  const { rows: [s] } = await pool.query(`insert into studios (name) values ('서교점') returning id`);
  studioId = s.id;
  await pool.query(`insert into members (studio_id, name, phone, role) values ($1, '관리자', '01099990000', 'admin')`, [studioId]);
  const r = await call('POST', '/auth/login', { body: { phone: '010-9999-0000', code: '000000' } });
  assert.equal(r.status, 200); admin = r.body.token;
});
after(async () => { server.close(); await pool.end(); });

test('로그인: 틀린 인증번호와 인증 없는 요청을 거부한다', async () => {
  assert.equal((await call('POST', '/auth/login', { body: { phone: '01099990000', code: '111111' } })).status, 401);
  assert.equal((await call('GET', '/classes')).status, 401);
  assert.equal((await call('GET', '/classes', { token: 'x.y' })).status, 401);
});

test('회원은 관리자 기능을 쓸 수 없다', async () => {
  const t = await signup('회원1', '01011110001');
  assert.equal((await call('GET', '/admin/members', { token: t })).status, 403);
  assert.equal((await call('POST', '/admin/classes', { token: t, body: {} })).status, 403);
});

test('예약 → 차감 → 같은 키 재전송 → 중복 예약 → 취소 환급', async () => {
  const t = await signup('회원2', '01011110002'); await grant(t, 5);
  const cls = await newClass(3);
  const key = randomUUID();
  const a = await reserve(t, cls, key);
  assert.equal(a.status, 201); assert.equal(a.body.status, 'CONFIRMED');
  assert.equal(await left(t), 4);
  const again = await reserve(t, cls, key);
  assert.equal(again.status, 200); assert.equal(again.body.reservationId, a.body.reservationId);
  assert.equal(await left(t), 4, '같은 요청이라 다시 차감되면 안 됨');
  const dup = await reserve(t, cls);
  assert.equal(dup.status, 409); assert.equal(dup.body.code, 'ALREADY_RESERVED');
  const list = await call('GET', '/classes', { token: t });
  const mine = list.body.classes.find((c) => c.id === cls);
  assert.equal(mine.myStatus, 'CONFIRMED'); assert.equal(mine.confirmedCount, 1);
  const c = await call('DELETE', `/reservations/${a.body.reservationId}`, { token: t });
  assert.equal(c.body.refunded, true);
  assert.equal(await left(t), 5);
  const again2 = await call('DELETE', `/reservations/${a.body.reservationId}`, { token: t });
  assert.equal(again2.status, 200); assert.equal(await left(t), 5, '이중 환급 금지');
});

test('요청 검증: 키 없음, 잘못된 id, 수강권 없음', async () => {
  const t = await signup('회원3', '01011110003');
  const cls = await newClass(2);
  assert.equal((await call('POST', '/reservations', { token: t, body: { classId: cls } })).status, 400);
  assert.equal((await reserve(t, 'not-a-uuid')).status, 400);
  const r = await reserve(t, cls);
  assert.equal(r.status, 402); assert.equal(r.body.code, 'NO_PASS');
});

test('정원 초과는 대기, 취소하면 대기 1번이 승급하고 차감된다', async () => {
  const [a, b, c] = [await signup('가', '01022220001'), await signup('나', '01022220002'), await signup('다', '01022220003')];
  for (const t of [a, b, c]) await grant(t, 3);
  const cls = await newClass(1);
  const ra = await reserve(a, cls); assert.equal(ra.body.status, 'CONFIRMED');
  const rb = await reserve(b, cls); assert.equal(rb.body.status, 'WAITLISTED'); assert.equal(rb.body.waitlistPosition, 1);
  const rc = await reserve(c, cls); assert.equal(rc.body.waitlistPosition, 2);
  assert.equal(await left(b), 3, '대기 중에는 차감하지 않음');
  const x = await call('DELETE', `/reservations/${ra.body.reservationId}`, { token: a });
  assert.equal(x.body.promotedReservationId, rb.body.reservationId);
  assert.equal(await left(b), 2);
  assert.equal(await left(a), 3);
  const up = await call('GET', '/me/reservations?tab=upcoming', { token: b });
  assert.equal(up.body.reservations[0].status, 'CONFIRMED');
  const cu = await call('GET', '/me/reservations?tab=upcoming', { token: c });
  assert.equal(cu.body.reservations[0].waitlistPosition, 1);
  const ca = await call('GET', '/me/reservations?tab=canceled', { token: a });
  assert.equal(ca.body.reservations.length, 1);
});

test('다른 회원의 예약은 취소할 수 없다', async () => {
  const [a, b] = [await signup('라', '01033330001'), await signup('마', '01033330002')];
  await grant(a);
  const r = await reserve(a, await newClass(2));
  const x = await call('DELETE', `/reservations/${r.body.reservationId}`, { token: b });
  assert.equal(x.status, 403); assert.equal(x.body.code, 'NOT_OWNER');
});

test('마감 시간이 지난 취소는 환급하지 않는다', async () => {
  const t = await signup('바', '01044440001'); await grant(t, 3);
  const r = await reserve(t, await newClass(2, 1));    // 1시간 뒤 시작, 마감 120분
  const x = await call('DELETE', `/reservations/${r.body.reservationId}`, { token: t });
  assert.equal(x.body.refunded, false); assert.equal(await left(t), 2);
});

test('관리자 취소는 항상 환급하고, 정원을 늘리면 대기자가 승급한다', async () => {
  const [a, b] = [await signup('사', '01055550001'), await signup('아', '01055550002')];
  await grant(a); await grant(b);
  const cls = await newClass(1, 1);
  const ra = await reserve(a, cls); const rb = await reserve(b, cls);
  assert.equal(rb.body.status, 'WAITLISTED');
  const low = await call('PATCH', `/admin/classes/${cls}`, { token: admin, body: { capacity: 2 } });
  assert.equal(low.status, 200); assert.equal(low.body.promoted, 1);
  assert.equal(await left(b), 9);
  const below = await call('PATCH', `/admin/classes/${cls}`, { token: admin, body: { capacity: 1 } });
  assert.equal(below.status, 409); assert.equal(below.body.code, 'CAPACITY_BELOW_CONFIRMED');
  const x = await call('DELETE', `/admin/reservations/${ra.body.reservationId}`, { token: admin });
  assert.equal(x.body.refunded, true); assert.equal(await left(a), 10);
  const roster = await call('GET', `/admin/classes/${cls}/reservations`, { token: admin });
  assert.equal(roster.body.reservations.length, 1);
});

test('오늘 수업 현황에 확정·대기 인원이 나온다', async () => {
  const cls = await call('POST', '/admin/classes', { token: admin, body: {
    name: '오늘수업', instructor: '하나', startsAt: new Date().toISOString(), endsAt: hours(1), capacity: 4 } });
  const today = await call('GET', '/admin/classes/today', { token: admin });
  const found = today.body.classes.find((c) => c.id === cls.body.id);
  assert.ok(found); assert.equal(found.capacity, 4); assert.equal(found.waitlistCount, 0);
});

test('동시에 30명이 예약해도 정원(3)을 넘지 않는다', async () => {
  const cls = await newClass(3);
  const tokens = [];
  for (let i = 0; i < 30; i++) { const t = await signup(`동시${i}`, `0106000${String(i).padStart(4, '0')}`); await grant(t, 2); tokens.push(t); }
  const rs = await Promise.all(tokens.map((t) => reserve(t, cls)));
  assert.ok(rs.every((r) => r.status === 201));
  assert.equal(rs.filter((r) => r.body.status === 'CONFIRMED').length, 3);
  assert.equal(rs.filter((r) => r.body.status === 'WAITLISTED').length, 27);
  const pos = rs.filter((r) => r.body.status === 'WAITLISTED').map((r) => r.body.waitlistPosition).sort((x, y) => x - y);
  assert.deepEqual(pos, Array.from({ length: 27 }, (_, i) => i + 1), '대기 번호가 겹치거나 빠지면 안 됨');
  const { rows } = await pool.query('select confirmed_count from classes where id = $1', [cls]);
  assert.equal(rows[0].confirmed_count, 3);
});

test('같은 회원이 마지막 1회로 다른 두 수업을 동시에 예약하면 하나만 된다', async () => {
  const t = await signup('한장', '01070000001'); await grant(t, 1);
  const [c1, c2] = [await newClass(5), await newClass(5)];
  const rs = await Promise.all([reserve(t, c1), reserve(t, c2)]);
  assert.deepEqual(rs.map((r) => r.status).sort(), [201, 402]);
  assert.equal(await left(t), 0);
});
