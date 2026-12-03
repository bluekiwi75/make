// 수강권 사용 내역: 회원 본인과 관리자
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
  const phone = `0106${String(++n).padStart(7, '0')}`;
  const token = (await call('POST', '/auth/signup', { body: { studioId, name: `내역${n}`, phone, code: '000000' } })).body.token;
  const id = JSON.parse(Buffer.from(token.split('.')[0], 'base64url')).sub;
  const { rows: [p] } = await pool.query('select grant_pass($1, $2, $3, $4) as id', [id, '10회권', passes, '2099-12-31']);
  return { token, id, passId: p.id };
}
const newClass = async (capacity, h = 30) => (await call('POST', '/admin/classes', { token: admin, body: {
  name: '매트', instructor: '지윤', startsAt: hours(h), endsAt: hours(h + 1), capacity } })).body.id;
const reserve = (t, id) => call('POST', '/reservations', { token: t, body: { classId: id }, idem: randomUUID() });
const hist = async (t) => (await call('GET', '/me/pass/history', { token: t })).body.passes;
const kinds = (p) => p.entries.map((e) => e.kind);
const resvId = async (classId, name) => (await call('GET', `/admin/classes/${classId}/reservations`, { token: admin })).body.reservations.find((r) => r.name === name).id;

before(async () => {
  await new Promise((r) => server.listen(0, r)); base = `http://localhost:${server.address().port}`;
  const a = await adminOf('내역점', '01077770011'); admin = a.token; studioId = a.id;
  otherAdmin = (await adminOf('남의점', '01077770012')).token;
});
after(async () => { server.close(); await pool.end(); });

test('지급만 있는 회원: GRANT 한 줄, 만료일은 날짜 문자열 그대로', async () => {
  const m = await member();
  const [p] = await hist(m.token);
  assert.equal(p.remaining, 10); assert.equal(p.expiresOn, '2099-12-31'); assert.equal(p.expired, false); assert.equal(p.truncated, false);
  assert.equal(p.entries.length, 1);
  assert.deepEqual({ ...p.entries[0], id: 0, at: 0 }, { id: 0, at: 0, kind: 'GRANT', delta: 10, balance: 10 });
});

test('예약 후 마감 전 취소: 환급, 차감, 지급 순서와 누적 잔액', async () => {
  const m = await member(); const id = await newClass(3);
  const rid = (await reserve(m.token, id)).body.reservationId ?? (await call('GET', '/me/reservations?tab=upcoming', { token: m.token })).body.reservations[0].id;
  await call('DELETE', `/reservations/${rid}`, { token: m.token });
  const [p] = await hist(m.token);
  assert.deepEqual(kinds(p), ['REFUND', 'USE', 'GRANT']);
  assert.deepEqual(p.entries.map((e) => e.balance), [10, 9, 10]);
  assert.equal(p.entries[0].class.name, '매트'); assert.ok(p.entries[1].class.startsAt);
  assert.equal(p.entries[0].balance, p.remaining);
  assert.equal((await call('GET', '/me/pass', { token: m.token })).body.totalRemaining, p.remaining);
});

test('마감 후 취소: 환급 줄 없이 차감 줄에 forfeited 표시', async () => {
  const m = await member(); const id = await newClass(3, 1);
  await reserve(m.token, id);
  const rid = (await call('GET', '/me/reservations?tab=upcoming', { token: m.token })).body.reservations[0].id;
  const r = await call('DELETE', `/reservations/${rid}`, { token: m.token });
  assert.equal(r.body.refunded, false);
  const [p] = await hist(m.token);
  assert.deepEqual(kinds(p), ['USE', 'GRANT']); assert.equal(p.entries[0].forfeited, true); assert.equal(p.remaining, 9);
});

test('관리자 대신 취소: REFUND_ADMIN', async () => {
  const m = await member(); const id = await newClass(3, 1);
  await reserve(m.token, id);
  await call('DELETE', `/admin/reservations/${await resvId(id, `내역${n}`)}`, { token: admin });
  const [p] = await hist(m.token);
  assert.deepEqual(kinds(p), ['REFUND_ADMIN', 'USE', 'GRANT']); assert.equal(p.entries[0].balance, 10);
  assert.equal(p.entries[1].forfeited, undefined);
});

test('폐강: 확정자는 폐강 환급, 대기자는 차감 기록 자체가 없음', async () => {
  const a = await member(), b = await member(); const id = await newClass(1);
  await reserve(a.token, id); await reserve(b.token, id);
  await call('POST', `/admin/classes/${id}/cancel`, { token: admin });
  const [pa] = await hist(a.token), [pb] = await hist(b.token);
  assert.deepEqual(kinds(pa), ['REFUND_CLASS_CANCELED', 'USE', 'GRANT']); assert.equal(pa.entries[0].class.name, '매트');
  assert.deepEqual(kinds(pb), ['GRANT']);
});

test('대기 승급: 취소로 승급, 정원 변경으로 승급 둘 다 USE_PROMOTED', async () => {
  const a = await member(), b = await member(); const id = await newClass(1);
  await reserve(a.token, id); await reserve(b.token, id);
  const rid = (await call('GET', '/me/reservations?tab=upcoming', { token: a.token })).body.reservations[0].id;
  await call('DELETE', `/reservations/${rid}`, { token: a.token });
  const [pb] = await hist(b.token);
  assert.equal(pb.entries[0].kind, 'USE_PROMOTED'); assert.equal(pb.entries[0].balance, 9);
  assert.equal((await hist(a.token))[0].entries[1].kind, 'USE');
  const c = await member(), d = await member(); const id2 = await newClass(1);
  await reserve(c.token, id2); await reserve(d.token, id2);
  await call('PATCH', `/admin/classes/${id2}`, { token: admin, body: { capacity: 2 } });
  assert.equal((await hist(d.token))[0].entries[0].kind, 'USE_PROMOTED');
  assert.equal((await hist(c.token))[0].entries[0].kind, 'USE');
});

test('조정 행과 100건 제한: 잔액은 잘린 앞부분까지 포함해 정확', async () => {
  const m = await member();
  await pool.query(`insert into pass_ledger (pass_id, type, delta, note) select $1, 'ADJUST', 1, '테스트' from generate_series(1, 105)`, [m.passId]);
  const [p] = await hist(m.token);
  assert.equal(p.entries.length, 100); assert.equal(p.truncated, true);
  assert.equal(p.entries[0].kind, 'ADJUST'); assert.equal(p.entries[0].note, '테스트');
  assert.equal(p.entries[0].balance, 115); assert.equal(p.remaining, 115);
});

test('수강권 여러 장: 쓸 수 있는 것 먼저, 만료된 것은 expired, 잔액은 장별로', async () => {
  const m = await member();
  const { rows: [old] } = await pool.query(`insert into passes (member_id, name, starts_on, expires_on)
    values ($1, '지난 5회권', current_date - 100, current_date - 10) returning id`, [m.id]);
  await pool.query(`insert into pass_ledger (pass_id, type, delta) values ($1, 'GRANT', 5)`, [old.id]);
  const ps = await hist(m.token);
  assert.equal(ps.length, 2);
  assert.equal(ps[0].id, m.passId); assert.equal(ps[0].expired, false); assert.equal(ps[0].remaining, 10);
  assert.equal(ps[1].id, old.id); assert.equal(ps[1].expired, true); assert.equal(ps[1].remaining, 5);
});

test('권한과 범위', async () => {
  const a = await member(), b = await member();
  assert.equal((await call('GET', '/me/pass/history')).status, 401);
  assert.equal((await call('GET', `/admin/members/${a.id}/pass/history`, { token: a.token })).status, 403);
  assert.equal((await call('GET', `/admin/members/${a.id}/pass/history`, { token: otherAdmin })).status, 404);
  assert.equal((await call('GET', '/admin/members/abc/pass/history', { token: admin })).status, 400);
  const r = await call('GET', `/admin/members/${a.id}/pass/history`, { token: admin });
  assert.equal(r.status, 200); assert.equal(r.body.member.name, `내역${n - 1}`);
  assert.deepEqual(r.body.passes, await hist(a.token));
  assert.ok(!(await hist(a.token)).some((p) => p.id === b.passId));
});

test('횟수 조정: +/− 가 사유와 함께 내역에 보이고, 0·사유 없음 400, 남은 것보다 많이 빼면 409, 남의 스튜디오 404', async () => {
  const m = await member(3);
  const adj = (body, token = admin, id = m.passId) => call('POST', `/admin/passes/${id}/adjust`, { token, body });
  const plus = await adj({ delta: 2, note: '보상 2회' });
  assert.equal(plus.status, 201); assert.equal(plus.body.remaining, 5);
  assert.equal((await adj({ delta: -1, note: '중복 지급 회수' })).body.remaining, 4);
  const p = (await hist(m.token))[0];
  assert.deepEqual(p.entries.slice(0, 2).map((e) => [e.kind, e.delta, e.note]), [['ADJUST', -1, '중복 지급 회수'], ['ADJUST', 2, '보상 2회']]);
  assert.equal((await adj({ delta: 0, note: 'x' })).status, 400);
  assert.equal((await adj({ delta: 1, note: '  ' })).status, 400);
  assert.equal((await adj({ delta: 1.5, note: 'x' })).status, 400);
  const over = await adj({ delta: -5, note: '회수' });
  assert.equal(over.status, 409); assert.equal(over.body.code, 'BALANCE_BELOW_ZERO');
  assert.equal((await adj({ delta: -4, note: '전부 회수' })).body.remaining, 0);
  assert.equal((await adj({ delta: 1, note: 'x' }, otherAdmin)).status, 404);
  assert.equal((await adj({ delta: 1, note: 'x' }, m.token)).status, 403);
  const { rows: [l] } = await pool.query(`select created_by from pass_ledger where pass_id = $1 and type = 'ADJUST' limit 1`, [m.passId]);
  assert.ok(l.created_by);
});

test('만료일 변경: 만료된 수강권을 연장하면 다시 예약 가능, 시작일보다 앞은 400', async () => {
  const m = await member(2);
  await pool.query(`update passes set starts_on = current_date - 30, expires_on = current_date - 1 where id = $1`, [m.passId]);
  const c = await newClass(3);
  assert.equal((await reserve(m.token, c)).body.code, 'NO_PASS');
  const ext = (expiresOn, token = admin) => call('PATCH', `/admin/passes/${m.passId}`, { token, body: { expiresOn } });
  const orig = console.log; console.log = () => {};
  try {
    assert.equal((await ext('2000-01-01')).status, 400);
    assert.equal((await ext('2099-02-30')).status, 400);
    assert.equal((await ext('2099-06-30', otherAdmin)).status, 404);
    const r = await ext('2099-06-30'); assert.equal(r.status, 200); assert.equal(r.body.expiresOn, '2099-06-30');
  } finally { console.log = orig; }
  assert.equal((await reserve(m.token, c)).status, 201);
});

test('조정과 예약이 동시에 와도 잔여가 음수가 되지 않음', async () => {
  const m = await member(1);
  const classes = await Promise.all([1, 2, 3].map((i) => newClass(5, 30 + i * 2)));
  const rs = await Promise.all([
    call('POST', `/admin/passes/${m.passId}/adjust`, { token: admin, body: { delta: -1, note: '회수' } }),
    ...classes.map((c) => reserve(m.token, c))]);
  const ok = rs.filter((r) => r.status === 201).length;
  assert.equal(ok, 1);
  const { rows: [b] } = await pool.query('select remaining from pass_balance where pass_id = $1', [m.passId]);
  assert.equal(b.remaining, 0);
  const { readFile } = await import('node:fs/promises');
  const sql = await readFile(new URL('../../ops/consistency.sql', import.meta.url), 'utf8');
  assert.deepEqual((await pool.query(sql)).rows, []);
});
