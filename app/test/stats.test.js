// 지표(/ops/metrics), 관리자 현황(/admin/stats), 예약 처리 시간, 500 오류 웹훅
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { randomUUID } from 'node:crypto';
import pg from 'pg';
import { createServer } from '../src/server.js';
import { alerter } from '../src/stats.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 10 });
const OPS = 'ops-token-for-stats-0123456789';
const server = createServer(pool, { secret: 's', otpMode: 'dev', opsToken: OPS });
let base, admin, studioId, otherStudio, otherAdmin;
const hours = (h) => new Date(Date.now() + h * 3600e3).toISOString();
async function call(method, path, { token, body, ops } = {}) {
  const r = await fetch(base + path, { method, headers: { 'content-type': 'application/json',
    ...(token ? { authorization: `Bearer ${token}` } : {}), ...(ops ? { 'x-ops-token': ops } : {}),
    ...(method === 'POST' && path === '/reservations' ? { 'idempotency-key': randomUUID() } : {}) },
    body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, body: await r.json() };
}
async function adminOf(name, phone) {
  const { rows: [s] } = await pool.query('insert into studios (name) values ($1) returning id', [name]);
  await pool.query(`insert into members (studio_id, name, phone, role) values ($1, '관리자', $2, 'admin')`, [s.id, phone]);
  return { id: s.id, token: (await call('POST', '/auth/login', { body: { phone, code: '000000' } })).body.token };
}
let n = 0;
async function member(sid = studioId) {
  const phone = `0106${String(++n).padStart(7, '0')}`;
  const t = (await call('POST', '/auth/signup', { body: { studioId: sid, name: `지표${n}`, phone, code: '000000' } })).body.token;
  const id = JSON.parse(Buffer.from(t.split('.')[0], 'base64url')).sub;
  await pool.query('select grant_pass($1, $2, $3, $4)', [id, '10회권', 10, '2099-12-31']);
  return t;
}
const newClass = async (capacity, h, token = admin) => (await call('POST', '/admin/classes', { token, body: {
  name: '매트', instructor: '지윤', startsAt: hours(h), endsAt: hours(h + 1), capacity } })).body.id;
const reserve = async (t, id) => { const b = (await call("POST", "/reservations", { token: t, body: { classId: id } })).body; return { ...b, id: b.reservationId }; };

before(async () => {
  await new Promise((r) => server.listen(0, r)); base = `http://localhost:${server.address().port}`;
  const a = await adminOf('지표점', '01066660001'); admin = a.token; studioId = a.id;
  const b = await adminOf('옆집', '01066660002'); otherAdmin = b.token; otherStudio = b.id;
});
after(async () => { server.close(); await pool.end(); });

test('지표: 토큰 없으면 403, 시나리오 뒤 숫자가 맞고 스튜디오끼리 섞이지 않음', async () => {
  assert.equal((await call('GET', '/ops/metrics')).status, 403);
  const [m1, m2, m3] = [await member(), await member(), await member()];
  await member();                                   // 예약 없는 회원
  // A: 정원 1, m1 확정 → m2 대기 → m1 미리 취소 → m2 승급
  const A = await newClass(1, 30);
  const r1 = await reserve(m1, A); await reserve(m2, A);
  assert.equal((await call('DELETE', `/reservations/${r1.id}`, { token: m1 })).status, 200);
  // B: m1, m3 확정 → 지난 수업으로 옮긴 뒤 출석 1, 결석 1
  const B = await newClass(2, 40);
  const b1 = await reserve(m1, B); const b3 = await reserve(m3, B);
  await pool.query(`update classes set starts_at = now() - interval '2 hours', ends_at = now() - interval '1 hour' where id = $1`, [B]);
  assert.equal((await call('PATCH', `/admin/reservations/${b1.id}/attendance`, { token: admin, body: { attendance: 'ATTENDED' } })).status, 200);
  assert.equal((await call('PATCH', `/admin/reservations/${b3.id}/attendance`, { token: admin, body: { attendance: 'NO_SHOW' } })).status, 200);
  // C: 폐강
  const C = await newClass(2, 50); await reserve(m3, C);
  assert.equal((await call('POST', `/admin/classes/${C}/cancel`, { token: admin })).status, 200);
  // D: 관리자가 예약 취소
  const D = await newClass(3, 60); const d2 = await reserve(m2, D);
  assert.equal((await call('DELETE', `/admin/reservations/${d2.id}`, { token: admin })).status, 200);
  // E: 1시간 뒤 수업(취소 마감 2시간) → 늦은 취소, 차감 유지
  const E = await newClass(3, 1); const e2 = await reserve(m2, E);
  assert.equal((await call('DELETE', `/reservations/${e2.id}`, { token: m2 })).status, 200);
  // 옆 스튜디오 예약은 섞이면 안 됨
  const X = await newClass(1, 30, otherAdmin); await reserve(await member(otherStudio), X);

  const r = await call('GET', `/ops/metrics?studioId=${studioId}&from=${hours(-24)}&to=${hours(72)}`, { ops: OPS });
  assert.equal(r.status, 200);
  assert.equal(r.body.studios.length, 1);
  const s = r.body.studios[0];
  assert.deepEqual({ members: s.members, membersLoggedIn: s.membersLoggedIn, membersBooked: s.membersBooked,
    reservations: s.reservations, confirmed: s.confirmed, waitlisted: s.waitlisted, canceledByMember: s.canceledByMember,
    canceledLate: s.canceledLate, adminCanceled: s.adminCanceled, promotions: s.promotions, classCanceled: s.classCanceled,
    attended: s.attended, noShow: s.noShow, unchecked: s.unchecked, noShowRate: s.noShowRate, overbooked: s.overbooked },
  { members: 4, membersLoggedIn: 0 /* 개발용 가입은 last_login_at을 남기지 않음 */, membersBooked: 3, reservations: 7, confirmed: 3, waitlisted: 0, canceledByMember: 2,
    canceledLate: 1, adminCanceled: 1, promotions: 1, classCanceled: 1, attended: 1, noShow: 1, unchecked: 0, noShowRate: 0.5, overbooked: 0 });
  assert.ok(r.body.latency.reservePostCount >= 8 && r.body.latency.p95Ms >= r.body.latency.p50Ms);
  const all = await call('GET', `/ops/metrics?from=${hours(-24)}&to=${hours(72)}`, { ops: OPS });
  assert.equal(all.body.studios.find((x) => x.id === otherStudio).reservations, 1);
  assert.equal((await call('GET', '/ops/metrics?from=x', { ops: OPS })).status, 400);
});

test('관리자 현황: 회원은 403, 관리자는 자기 스튜디오 숫자와 날짜별 표', async () => {
  assert.equal((await call('GET', '/admin/stats?days=7', { token: await member() })).status, 403);
  assert.equal((await call('GET', '/admin/stats?days=9', { token: admin })).status, 400);
  const r = await call('GET', '/admin/stats?days=7', { token: admin });
  assert.equal(r.status, 200);
  assert.equal(r.body.days, 7);
  assert.equal(r.body.attended, 1); assert.equal(r.body.noShow, 1);   // 지난 7일엔 B만
  assert.ok(Array.isArray(r.body.byDay) && r.body.byDay.length >= 1);
  assert.deepEqual(Object.keys(r.body.byDay[0]).sort(), ['capacity', 'confirmedSeats', 'date', 'reservations']);
  const o = await call('GET', '/admin/stats?days=30', { token: otherAdmin });
  assert.equal(o.body.attended, 0);
});

test('500 오류 웹훅: 한 번 보내고, 제한 시간 안의 다음 오류는 보내지 않음, 개인정보 없음', async () => {
  const got = [];
  const hook = http.createServer((req, res) => { let s = ''; req.on('data', (d) => (s += d)).on('end', () => { got.push(JSON.parse(s)); res.end('ok'); }); });
  await new Promise((r) => hook.listen(0, r));
  const broken = { query: async () => { throw new Error('db down'); } };
  const s = createServer(broken, { secret: 's', authMode: 'admin_code', opsToken: OPS, alertWebhook: `http://localhost:${hook.address().port}/x` });
  await new Promise((r) => s.listen(0, r));
  const u = `http://localhost:${s.address().port}/ops/health`;
  const orig = console.error; console.error = () => {};
  try {
    for (let i = 0; i < 3; i++) assert.equal((await fetch(u, { headers: { 'x-ops-token': OPS } })).status, 500);
    await new Promise((r) => setTimeout(r, 200));
  } finally { console.error = orig; s.close(); hook.close(); }
  assert.equal(got.length, 1);
  assert.equal(got[0].text, '[studiomate] 500 GET /ops/health: db down');
  // 메시지 안의 긴 숫자(전화번호 등)는 가린다. 주소가 없으면 보내지 않는다.
  const sent = []; const a = alerter('http://h', { fetchFn: async (_, o) => sent.push(o.body) });
  a('POST', '/x', new Error('phone 01012345678 bad')); assert.ok(!sent[0].includes('01012345678'));
  assert.equal(alerter('')('GET', '/', new Error('x')), false);
});
