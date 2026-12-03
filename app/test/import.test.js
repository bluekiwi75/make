// 회원 일괄 등록: POST /admin/members/import
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import pg from 'pg';
import { createServer } from '../src/server.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 5 });
const dev = createServer(pool, { secret: 'imp', otpMode: 'dev' });
const real = createServer(pool, { secret: 'imp', authMode: 'admin_code' });   // 링크 로그인 확인용(같은 비밀키)
let devBase, realBase, admin, studioId;
async function call(base, method, path, { token, body } = {}) {
  const r = await fetch(base + path, { method, headers: { 'content-type': 'application/json', ...(token ? { authorization: `Bearer ${token}` } : {}) },
    body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, body: await r.json() };
}
before(async () => {
  await new Promise((r) => dev.listen(0, r)); devBase = `http://localhost:${dev.address().port}`;
  await new Promise((r) => real.listen(0, r)); realBase = `http://localhost:${real.address().port}`;
  const { rows: [s] } = await pool.query(`insert into studios (name) values ('일괄점') returning id`); studioId = s.id;
  await pool.query(`insert into members (studio_id, name, phone, role) values ($1, '관리자', '01055550000', 'admin')`, [s.id]);
  await pool.query(`insert into members (studio_id, name, phone) values ($1, '기존', '01055550001')`, [s.id]);
  admin = (await call(devBase, 'POST', '/auth/login', { body: { phone: '01055550000', code: '000000' } })).body.token;
});
after(async () => { dev.close(); real.close(); await pool.end(); });

const rows = [
  { name: '김하나', phone: '010-5555-1001', count: 10, expiresOn: '2027-03-31' },
  { name: '이둘', phone: '01055551002' },
  { name: '기존회원', phone: '010-5555-0001', count: 5, expiresOn: '2027-03-31' },   // 이미 있음
  { name: '박셋', phone: '12-34' },                                                  // 전화 오류
  { name: '최넷', phone: '01055551004', count: 8 },                                  // 만료일 없음
  { name: '김하나 또', phone: '01055551001' },                                       // 같은 목록 안의 중복
  { name: '정다섯', phone: '01055551005', count: 4, expiresOn: '2027-02-30' },        // 없는 날짜
];

test('일괄 등록: 행마다 상태, 생성 회원은 링크로 로그인, 수강권 지급', async () => {
  const r = await call(devBase, 'POST', '/admin/members/import', { token: admin, body: { rows } });
  assert.equal(r.status, 201);
  assert.deepEqual(r.body.results.map((x) => x.status), ['created', 'created', 'duplicate', 'invalid', 'invalid', 'duplicate', 'invalid']);
  assert.equal(r.body.created, 2); assert.equal(r.body.skipped, 5);
  const first = r.body.results[0];
  assert.match(first.link, /^\/#p=01055551001&t=/); assert.match(first.code, /^\d{6}$/);
  const t = new URLSearchParams(first.link.split('#')[1]).get('t');
  const login = await call(realBase, 'POST', '/auth/login', { body: { phone: '01055551001', code: t } });
  assert.equal(login.status, 200);
  const pass = await call(realBase, 'GET', '/me/pass', { token: login.body.token });
  assert.equal(pass.body.totalRemaining, 10);
  assert.equal(pass.body.passes[0].name, '10회권');
});

test('같은 목록을 다시 보내면 전부 건너뛰고 수강권이 늘지 않음', async () => {
  const r = await call(devBase, 'POST', '/admin/members/import', { token: admin, body: { rows: rows.slice(0, 2) } });
  assert.deepEqual(r.body.results.map((x) => x.status), ['duplicate', 'duplicate']);
  const { rows: [b] } = await pool.query(`select sum(b.remaining)::int n from pass_balance b join members m on m.id = b.member_id
                                          where m.studio_id = $1 and m.phone = '01055551001'`, [studioId]);
  assert.equal(b.n, 10);
});

test('201행은 400, 회원 토큰은 403, 빈 목록 400', async () => {
  const many = Array.from({ length: 201 }, (_, i) => ({ name: `n${i}`, phone: `0105556${String(i).padStart(4, '0')}` }));
  assert.equal((await call(devBase, 'POST', '/admin/members/import', { token: admin, body: { rows: many } })).status, 400);
  assert.equal((await call(devBase, 'POST', '/admin/members/import', { token: admin, body: { rows: [] } })).status, 400);
  const m = await call(devBase, 'POST', '/auth/signup', { body: { studioId, name: '회원', phone: '01055559999', code: '000000' } });
  assert.equal((await call(devBase, 'POST', '/admin/members/import', { token: m.body.token, body: { rows: rows.slice(0, 1) } })).status, 403);
});
