// 내부 테스트: 부하, 권한·보안. 실서버와 같게 DB 연결은 10개로 제한한다.
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import pg from 'pg';
import { createServer } from '../src/server.js';
import { sign } from '../src/auth.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 10 });
const server = createServer(pool, { secret: 'test-secret', otpMode: 'dev' });
let base; const S = {};  // 스튜디오 두 곳

const hours = (h) => new Date(Date.now() + h * 3600e3).toISOString();
async function call(method, path, { token, body, idem } = {}) {
  const t0 = performance.now();
  const res = await fetch(base + path, { method,
    headers: { 'content-type': 'application/json', ...(token ? { authorization: `Bearer ${token}` } : {}), ...(idem ? { 'idempotency-key': idem } : {}) },
    body: body ? JSON.stringify(body) : undefined });
  return { status: res.status, body: await res.json(), ms: performance.now() - t0 };
}
async function studio(name, phoneBase) {
  const { rows: [s] } = await pool.query('insert into studios (name) values ($1) returning id', [name]);
  await pool.query(`insert into members (studio_id, name, phone, role) values ($1, '관리자', $2, 'admin')`, [s.id, phoneBase]);
  const admin = (await call('POST', '/auth/login', { body: { phone: phoneBase, code: '000000' } })).body.token;
  return { id: s.id, admin };
}
async function member(st, name, phone, passes = 10) {
  const r = await call('POST', '/auth/signup', { body: { studioId: st.id, name, phone, code: '000000' } });
  const id = JSON.parse(Buffer.from(r.body.token.split('.')[0], 'base64url')).sub;
  if (passes) await pool.query('select grant_pass($1, $2, $3, $4)', [id, '수강권', passes, '2099-12-31']);
  return { token: r.body.token, id };
}
async function newClass(st, capacity, h = 5) {
  return (await call('POST', '/admin/classes', { token: st.admin, body: { name: '매트', instructor: '지윤', startsAt: hours(h), endsAt: hours(h + 1), capacity } })).body.id;
}
const reserve = (m, classId, idem = randomUUID()) => call('POST', '/reservations', { token: m.token, body: { classId }, idem });
const pct = (xs, p) => [...xs].sort((a, b) => a - b)[Math.min(xs.length - 1, Math.ceil(xs.length * p) - 1)];

before(async () => {
  await new Promise((r) => server.listen(0, r)); base = `http://localhost:${server.address().port}`;
  S.a = await studio('A점', '01000000001'); S.b = await studio('B점', '01000000002');
});
after(async () => { server.close(); await pool.end(); });

test('부하: 정원 10명 수업에 100명이 동시에 예약, 초과 확정 0건, p95 1초 이하', async () => {
  const cls = await newClass(S.a, 10);
  const ms = []; for (let i = 0; i < 100; i++) ms.push(await member(S.a, `부하${i}`, `0107${String(i).padStart(7, '0')}`));
  const rs = await Promise.all(ms.map((m) => reserve(m, cls)));
  const times = rs.map((r) => r.ms);
  console.log(`  100명 동시: p50 ${pct(times, .5).toFixed(0)}ms, p95 ${pct(times, .95).toFixed(0)}ms, max ${Math.max(...times).toFixed(0)}ms`);
  assert.ok(rs.every((r) => r.status === 201), '모든 요청이 정상 응답이어야 함');
  assert.equal(rs.filter((r) => r.body.status === 'CONFIRMED').length, 10);
  const { rows: [c] } = await pool.query(`select confirmed_count, (select count(*)::int from reservations where class_id = $1 and status = 'CONFIRMED') as real from classes where id = $1`, [cls]);
  assert.equal(c.confirmed_count, 10); assert.equal(c.real, 10, '카운터와 실제 확정 수가 같아야 함');
  assert.ok(pct(times, .95) < 1000, `p95 ${pct(times, .95)}ms`);
  // 원장 점검: 확정자만 1회 차감, 대기자는 차감 없음
  const { rows: [l] } = await pool.query(`select count(*)::int n from pass_ledger where type = 'USE' and reservation_id in (select id from reservations where class_id = $1)`, [cls]);
  assert.equal(l.n, 10);
});

test('부하: 100명이 서로 다른 수업을 동시에 예약해도 모두 성공', async () => {
  const classes = []; for (let i = 0; i < 10; i++) classes.push(await newClass(S.a, 20, 6 + i));
  const ms = []; for (let i = 0; i < 100; i++) ms.push(await member(S.a, `분산${i}`, `0108${String(i).padStart(7, '0')}`));
  const rs = await Promise.all(ms.map((m, i) => reserve(m, classes[i % 10])));
  assert.ok(rs.every((r) => r.status === 201 && r.body.status === 'CONFIRMED'));
  console.log(`  분산 100건: p95 ${pct(rs.map((r) => r.ms), .95).toFixed(0)}ms`);
});

test('부하: 한 수업에 동시 예약과 취소가 섞여도 카운터가 어긋나지 않는다', async () => {
  const cls = await newClass(S.a, 5, 12);
  const ms = []; for (let i = 0; i < 40; i++) ms.push(await member(S.a, `혼합${i}`, `0109${String(i).padStart(7, '0')}`));
  const first = await Promise.all(ms.slice(0, 20).map((m) => reserve(m, cls)));
  const ops = [...ms.slice(20).map((m) => reserve(m, cls)),
    ...first.filter((r) => r.body.status === 'CONFIRMED').map((r, i) => call('DELETE', `/reservations/${r.body.reservationId}`, { token: ms[first.indexOf(r)].token }))];
  await Promise.all(ops);
  const { rows: [c] } = await pool.query(`select confirmed_count, capacity, (select count(*)::int from reservations where class_id = $1 and status = 'CONFIRMED') as real from classes where id = $1`, [cls]);
  assert.equal(c.confirmed_count, c.real); assert.ok(c.confirmed_count <= c.capacity);
  // 모든 회원의 잔액 = 10 - (확정 예약 수)
  const { rows: bad } = await pool.query(`select m.id from members m join pass_balance b on b.member_id = m.id
    where m.name like '혼합%' and b.remaining <> 10 - (select count(*) from reservations r where r.member_id = m.id and r.status = 'CONFIRMED')`);
  assert.equal(bad.length, 0, '확정 수와 차감 횟수가 어긋난 회원이 있음');
});

test('권한: 다른 스튜디오의 수업은 보이지도 예약되지도 않는다', async () => {
  const clsA = await newClass(S.a, 5, 20);
  const mb = await member(S.b, 'B회원', '01012340001');
  const list = await call('GET', '/classes?from=' + hours(0) + '&to=' + hours(48), { token: mb.token });
  assert.ok(!list.body.classes.some((c) => c.id === clsA), 'B점 회원에게 A점 수업이 보임');
  const r = await reserve(mb, clsA); assert.equal(r.status, 403); assert.equal(r.body.code, 'WRONG_STUDIO');
});

test('권한: 다른 스튜디오 관리자는 수업·예약·회원을 건드릴 수 없다', async () => {
  const clsA = await newClass(S.a, 5, 21);
  const ma = await member(S.a, 'A회원', '01012340002');
  const res = await reserve(ma, clsA);
  assert.equal((await call('PATCH', `/admin/classes/${clsA}`, { token: S.b.admin, body: { capacity: 99 } })).status, 404);
  assert.equal((await call('DELETE', `/admin/reservations/${res.body.reservationId}`, { token: S.b.admin })).status, 404);
  assert.equal((await call('GET', `/admin/classes/${clsA}/reservations`, { token: S.b.admin })).body.reservations.length, 0);
  assert.equal((await call('POST', `/admin/members/${ma.id}/passes`, { token: S.b.admin, body: { name: 'x', count: 5, expiresOn: '2099-01-01' } })).status, 404);
  const members = (await call('GET', '/admin/members', { token: S.b.admin })).body.members;
  assert.ok(!members.some((m) => m.id === ma.id), '다른 점 회원이 목록에 보임');
});

test('권한: 내 예약 목록에는 내 것만 나온다', async () => {
  const cls = await newClass(S.a, 5, 22);
  const [x, y] = [await member(S.a, 'X', '01012340003'), await member(S.a, 'Y', '01012340004')];
  await reserve(x, cls); await reserve(y, cls);
  const mine = (await call('GET', '/me/reservations?tab=upcoming', { token: x.token })).body.reservations;
  assert.equal(mine.length, 1);
  assert.ok(!JSON.stringify(mine).includes('01012340004'), '다른 회원 정보가 응답에 섞임');
});

test('보안: 위조·만료·변조 토큰과 잘못된 입력을 거부한다', async () => {
  const m = await member(S.a, '토큰', '01012340005');
  const p = JSON.parse(Buffer.from(m.token.split('.')[0], 'base64url'));
  const expired = sign({ ...p, exp: Math.floor(Date.now() / 1000) - 10 }, 'test-secret');
  const forgedAdmin = sign({ ...p, role: 'admin', exp: p.exp }, 'other-secret');
  const tampered = Buffer.from(JSON.stringify({ ...p, role: 'admin' })).toString('base64url') + '.' + m.token.split('.')[1];
  for (const t of [expired, forgedAdmin, tampered, 'garbage', '']) {
    assert.equal((await call('GET', '/admin/members', { token: t || undefined })).status, 401, `토큰 거부 실패: ${t.slice(0, 12)}`);
  }
  assert.equal((await call('POST', '/auth/login', { body: { phone: "' or 1=1 --", code: '000000' } })).status, 404);
  const bad = await fetch(base + '/reservations', { method: 'POST', headers: { authorization: 'Bearer ' + m.token, 'content-type': 'application/json', 'idempotency-key': 'k' }, body: '{not json' });
  assert.equal(bad.status, 400);
  const big = await fetch(base + '/reservations', { method: 'POST', headers: { authorization: 'Bearer ' + m.token, 'content-type': 'application/json' }, body: JSON.stringify({ x: 'a'.repeat(100000) }) });
  assert.equal(big.status, 400);
  assert.equal((await fetch(base + '/../../etc/passwd')).status, 404);
  assert.equal((await fetch(base + '/%2e%2e/src/server.js')).status, 404);
});

test('보안: 인증번호 설정이 없으면 가입·로그인이 막힌다', async () => {
  const s2 = createServer(pool, { secret: 'x', otpMode: 'off' }); await new Promise((r) => s2.listen(0, r));
  const res = await fetch(`http://localhost:${s2.address().port}/auth/login`, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify({ phone: '01000000001', code: '000000' }) });
  assert.equal(res.status, 501); s2.close();
});

test('네트워크 재시도: 같은 키로 동시에 5번 보내도 예약은 1건, 차감은 1회', async () => {
  const cls = await newClass(S.a, 5, 23); const m = await member(S.a, '재시도', '01012340006', 3);
  const key = randomUUID();
  const rs = await Promise.all(Array.from({ length: 5 }, () => reserve(m, cls, key)));
  assert.ok(rs.every((r) => r.status === 200 || r.status === 201), JSON.stringify(rs.map((r) => r.body)));
  assert.equal(new Set(rs.map((r) => r.body.reservationId)).size, 1);
  const { rows: [b] } = await pool.query('select sum(remaining)::int r from pass_balance where member_id = $1', [m.id]);
  assert.equal(b.r, 2);
});
