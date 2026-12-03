// 운영용 경로(OPS_TOKEN)와 프록시 IP 처리
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import pg from 'pg';
import { createServer } from '../src/server.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 5 });
const OPS = 'ops-token-for-tests-0123456789';
const servers = [];
async function start(opts) {
  const s = createServer(pool, { secret: 'ops-secret', authMode: 'admin_code', opsToken: OPS, ...opts });
  await new Promise((r) => s.listen(0, r)); servers.push(s); return `http://localhost:${s.address().port}`;
}
let base;
async function call(path, { method = 'GET', ops, body, url = base, headers = {} } = {}) {
  const r = await fetch(url + path, { method, headers: { 'content-type': 'application/json', ...(ops ? { 'x-ops-token': ops } : {}), ...headers },
    body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, body: await r.json() };
}
before(async () => { base = await start({}); });
after(async () => { servers.forEach((s) => s.close()); await pool.end(); });

test('운영 경로: 토큰 없거나 틀리면 거부, OPS_TOKEN 미설정이면 경로 자체가 없음', async () => {
  assert.equal((await call('/ops/health')).status, 403);
  assert.equal((await call('/ops/health', { ops: OPS + 'x' })).status, 403);
  const off = await start({ opsToken: '' });
  assert.equal((await call('/ops/health', { ops: OPS, url: off })).status, 404);
});

test('상태 점검: 데이터 점검 0행이면 ok', async () => {
  const r = await call('/ops/health', { ops: OPS });
  assert.equal(r.status, 200); assert.equal(r.body.ok, true); assert.deepEqual(r.body.problems, []);
  assert.ok(r.body.counts.studios >= 0);
});

test('스튜디오 생성 → 관리자 링크로 로그인 → 관리자 링크 재발급하면 예전 링크 무효', async () => {
  const r = await call('/ops/studios', { method: 'POST', ops: OPS, body: { name: '운영점', adminName: '원장', adminPhone: '010-7000-0001' } });
  assert.equal(r.status, 201); assert.match(r.body.link, /^\/admin\.html#p=01070000001&t=/);
  const t = new URLSearchParams(r.body.link.split('#')[1]).get('t');
  const login = await call('/auth/login', { method: 'POST', body: { phone: '01070000001', code: t } });
  assert.equal(login.status, 200); assert.equal(login.body.role, 'admin');
  const again = await call('/ops/admin-link', { method: 'POST', ops: OPS, body: { phone: '01070000001' } });
  assert.equal(again.status, 201);
  assert.equal((await call('/auth/login', { method: 'POST', body: { phone: '01070000001', code: t } })).status, 401);
  assert.equal((await call('/ops/admin-link', { method: 'POST', ops: OPS, body: { phone: '01079999999' } })).status, 404);
});

test('프록시 IP: 앞단 개수만큼 오른쪽에서 읽고, 위조한 왼쪽 값은 무시', async () => {
  const one = await start({ trustProxy: 1 }), two = await start({ trustProxy: 2 }), none = await start({});
  const h = { 'x-forwarded-for': '6.6.6.6, 1.2.3.4, 10.0.0.9' };
  assert.equal((await call('/ops/health', { ops: OPS, url: one, headers: h })).body.seenIp, '10.0.0.9');
  assert.equal((await call('/ops/health', { ops: OPS, url: two, headers: h })).body.seenIp, '1.2.3.4');
  assert.notEqual((await call('/ops/health', { ops: OPS, url: none, headers: h })).body.seenIp, '10.0.0.9');
});
