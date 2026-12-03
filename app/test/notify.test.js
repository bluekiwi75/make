// 앱 안 알림: 대기 확정, 폐강, 시간 변경, 관리자 취소
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import pg from 'pg';
import { createServer } from '../src/server.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 10 });
const server = createServer(pool, { secret: 's', otpMode: 'dev' });
let base, admin, studioId;
const hours = (h) => new Date(Date.now() + h * 3600e3).toISOString();
async function call(method, path, { token, body, idem } = {}) {
  const r = await fetch(base + path, { method, headers: { 'content-type': 'application/json',
    ...(token ? { authorization: `Bearer ${token}` } : {}), ...(idem ? { 'idempotency-key': idem } : {}) },
    body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, body: await r.json() };
}
let n = 0;
async function member() {
  const phone = `0107${String(++n).padStart(7, '0')}`;
  const t = (await call('POST', '/auth/signup', { body: { studioId, name: `알림${n}`, phone, code: '000000' } })).body.token;
  const id = JSON.parse(Buffer.from(t.split('.')[0], 'base64url')).sub;
  await pool.query('select grant_pass($1, $2, $3, $4)', [id, '10회권', 10, '2099-12-31']);
  return t;
}
const newClass = async (capacity, h = 30) => (await call('POST', '/admin/classes', { token: admin, body: {
  name: '매트', instructor: '지윤', startsAt: hours(h), endsAt: hours(h + 1), capacity } })).body.id;
const reserve = (t, id) => call('POST', '/reservations', { token: t, body: { classId: id }, idem: randomUUID() });
const notes = async (t) => (await call('GET', '/me/notifications', { token: t })).body;
const types = async (t) => (await notes(t)).notifications.map((x) => x.type);
const myResv = async (t) => (await call('GET', '/me/reservations?tab=upcoming', { token: t })).body.reservations[0].id;

before(async () => {
  await new Promise((r) => server.listen(0, r)); base = `http://localhost:${server.address().port}`;
  const { rows: [s] } = await pool.query(`insert into studios (name) values ('알림점') returning id`); studioId = s.id;
  await pool.query(`insert into members (studio_id, name, phone, role) values ($1, '관리자', '01077770021', 'admin')`, [s.id]);
  admin = (await call('POST', '/auth/login', { body: { phone: '01077770021', code: '000000' } })).body.token;
});
after(async () => { server.close(); await pool.end(); });

test('취소로 대기 확정되면 PROMOTED, 문구에 차감 안내', async () => {
  const a = await member(), b = await member(); const id = await newClass(1);
  await reserve(a, id); await reserve(b, id);
  await call('DELETE', `/reservations/${await myResv(a)}`, { token: a });
  const nb = await notes(b);
  assert.equal(nb.unread, 1); assert.equal(nb.notifications[0].type, 'PROMOTED');
  assert.match(nb.notifications[0].body, /매트 · 수강권 1회가 차감됐어요/);
  assert.deepEqual(await types(a), [], '본인 취소는 알림 없음');
});

test('정원을 늘려 확정돼도 PROMOTED', async () => {
  const a = await member(), b = await member(); const id = await newClass(1);
  await reserve(a, id); await reserve(b, id);
  await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { capacity: 2 } });
  assert.deepEqual(await types(b), ['PROMOTED']);
});

test('폐강: 확정자와 대기자 모두 알림, 문구가 다름', async () => {
  const a = await member(), b = await member(); const id = await newClass(1);
  await reserve(a, id); await reserve(b, id);
  await call('POST', `/admin/classes/${id}/cancel`, { token: admin });
  const [na] = (await notes(a)).notifications, [nb] = (await notes(b)).notifications;
  assert.equal(na.type, 'CLASS_CANCELED'); assert.match(na.body, /돌려드렸어요/);
  assert.equal(nb.type, 'CLASS_CANCELED'); assert.match(nb.body, /대기가 취소됐어요/);
});

test('시간을 바꾸면 CLASS_CHANGED(이름만 바꾸면 없음)', async () => {
  const a = await member(); const id = await newClass(3);
  await reserve(a, id);
  await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { name: '리포머' } });
  assert.deepEqual(await types(a), []);
  await call('PATCH', `/admin/classes/${id}`, { token: admin, body: { startsAt: hours(50), endsAt: hours(51) } });
  const [x] = (await notes(a)).notifications;
  assert.equal(x.type, 'CLASS_CHANGED'); assert.match(x.body, /리포머 · .+ → /);
});

test('관리자 취소는 ADMIN_CANCELED, 읽음 처리와 남의 알림 격리', async () => {
  const a = await member(), b = await member(); const id = await newClass(3);
  await reserve(a, id);
  const rid = (await call('GET', `/admin/classes/${id}/reservations`, { token: admin })).body.reservations[0].id;
  await call('DELETE', `/admin/reservations/${rid}`, { token: admin });
  const na = await notes(a);
  assert.equal(na.notifications[0].type, 'ADMIN_CANCELED'); assert.match(na.notifications[0].body, /돌려드렸어요/);
  assert.deepEqual(await types(b), []);
  await call('POST', '/me/notifications/read', { token: a, body: {} });
  const after1 = await notes(a); assert.equal(after1.unread, 0); assert.equal(after1.notifications[0].read, true);
});
