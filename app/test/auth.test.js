// 관리자 발급 인증번호(admin_code) 로그인
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import pg from 'pg';
import { createServer } from '../src/server.js';
import { issueCode } from '../src/codes.js';

const SECRET = 'auth-test-secret';
const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 10 });
const servers = [];
async function start(opts) {
  const s = createServer(pool, { secret: SECRET, authMode: 'admin_code', ...opts });
  await new Promise((r) => s.listen(0, r)); servers.push(s);
  return `http://localhost:${s.address().port}`;
}
let base, A, B;   // A, B: 스튜디오 {id, admin(token)}

async function call(path, { method = 'GET', token, body, url = base } = {}) {
  const res = await fetch(url + path, { method, headers: { 'content-type': 'application/json',
    ...(token ? { authorization: `Bearer ${token}` } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return { status: res.status, body: await res.json() };
}
const login = (phone, code, url) => call('/auth/login', { method: 'POST', body: { phone, code }, url });

async function studio(name, adminPhone) {
  const c = await pool.connect();
  try {
    await c.query('begin');
    const { rows: [s] } = await c.query('insert into studios (name) values ($1) returning id', [name]);
    const { rows: [m] } = await c.query(`insert into members (studio_id, name, phone, role) values ($1, '관리자', $2, 'admin') returning id`, [s.id, adminPhone]);
    const { code } = await issueCode(c, SECRET, { memberId: m.id, revokeSessions: false });
    await c.query('commit');
    const r = await login(adminPhone, code);
    assert.equal(r.status, 200, '관리자 첫 로그인(시드 코드)');
    return { id: s.id, admin: r.body.token, adminId: m.id };
  } finally { c.release(); }
}
const register = (st, name, phone) => call('/admin/members', { method: 'POST', token: st.admin, body: { name, phone } });
const reissue = (st, id, body = {}) => call(`/admin/members/${id}/login-code`, { method: 'POST', token: st.admin, body });

before(async () => { base = await start({}); A = await studio('A점', '01090000001'); B = await studio('B점', '01090000002'); });
after(async () => { servers.forEach((s) => s.close()); await pool.end(); });

test('1. 등록 → 받은 코드로 로그인 → 수업 조회', async () => {
  const r = await register(A, '김회원', '010-1111-0001');
  assert.equal(r.status, 201); assert.match(r.body.code, /^\d{6}$/); assert.ok(r.body.expiresAt);
  const l = await login('01011110001', r.body.code);
  assert.equal(l.status, 200); assert.equal(l.body.role, 'member');
  assert.equal((await call('/classes', { token: l.body.token })).status, 200);
});

test('2. 같은 코드는 한 번만 쓴다', async () => {
  const r = await register(A, '재사용', '01011110002');
  assert.equal((await login('01011110002', r.body.code)).status, 200);
  const again = await login('01011110002', r.body.code);
  assert.equal(again.status, 401); assert.equal(again.body.code, 'BAD_CODE');
});

test('3. 같은 코드로 동시에 두 번 로그인하면 하나만 성공', async () => {
  const r = await register(A, '동시', '01011110003');
  const rs = await Promise.all([login('01011110003', r.body.code), login('01011110003', r.body.code)]);
  assert.deepEqual(rs.map((x) => x.status).sort(), [200, 401]);
});

test('4. 만료된 코드는 거부', async () => {
  const r = await register(A, '만료', '01011110004');
  await pool.query(`update login_codes set expires_at = now() - interval '1 minute' where member_id = $1`, [r.body.member.id]);
  assert.equal((await login('01011110004', r.body.code)).status, 401);
});

test('5. 5번 틀리면 코드가 폐기되고, 재발급 코드로는 된다', async () => {
  const url = await start({ loginLimit: { max: 100, windowMs: 60e3 } });
  const r = await register(A, '오답', '01011110005');
  const wrong = r.body.code === '000000' ? '111111' : '000000';
  for (let i = 0; i < 5; i++) assert.equal((await login('01011110005', wrong, url)).status, 401);
  assert.equal((await login('01011110005', r.body.code, url)).status, 401, '폐기된 코드');
  const n = await reissue(A, r.body.member.id);
  assert.equal((await login('01011110005', n.body.code, url)).status, 200);
});

test('6. 재발급하면 이전 코드와 이전 로그인이 끊긴다(revokeSessions:false 면 로그인 유지)', async () => {
  const r = await register(A, '분실', '01011110006');
  const t1 = (await login('01011110006', r.body.code)).body.token;
  const n1 = await reissue(A, r.body.member.id, { revokeSessions: false });
  assert.equal((await call('/classes', { token: t1 })).status, 200, '로그인 유지');
  const n2 = await reissue(A, r.body.member.id);
  assert.equal((await login('01011110006', n1.body.code)).status, 401, '이전 코드 폐기');
  assert.equal((await call('/classes', { token: t1 })).status, 401, '이전 로그인 끊김');
  assert.equal((await login('01011110006', n2.body.code)).status, 200);
});

test('7. 없는 번호와 틀린 코드는 같은 응답(가입 여부를 알 수 없음)', async () => {
  const url = await start({});
  await register(A, '존재', '01011110007');
  const x = await login('01099999999', '123456', url), y = await login('01011110007', '123456', url);
  assert.equal(x.status, y.status); assert.equal(x.body.code, y.body.code); assert.equal(x.body.message, y.body.message);
});

test('8. IP별 실패 한도를 넘으면 429', async () => {
  const url = await start({ loginLimit: { max: 3, windowMs: 60e3 } });
  for (let i = 0; i < 3; i++) assert.equal((await login('01099990000', '123456', url)).status, 401);
  const r = await login('01099990000', '123456', url);
  assert.equal(r.status, 429); assert.equal(r.body.code, 'TOO_MANY_ATTEMPTS');
});

test('9. 셀프 가입은 막히고 000000 도 안 된다', async () => {
  const s = await call('/auth/signup', { method: 'POST', body: { studioId: A.id, name: 'x', phone: '01011110009', code: '000000' } });
  assert.equal(s.status, 403); assert.equal(s.body.code, 'SIGNUP_DISABLED');
  await register(A, '개발코드', '01011110010');
  assert.equal((await login('01011110010', '000000')).status === 200, false);
  const cfg = await call('/auth/config');
  assert.deepEqual(cfg.body, { mode: 'admin_code', signup: false, operator: null, contact: null, dataRegion: null });
});

test('10. 권한: 회원은 발급 불가, 다른 스튜디오 회원 404, 관리자 대상은 CLI로만', async () => {
  const r = await register(A, '권한', '01011110011');
  const t = (await login('01011110011', r.body.code)).body.token;
  assert.equal((await call('/admin/members', { method: 'POST', token: t, body: { name: 'y', phone: '01011110012' } })).status, 403);
  assert.equal((await reissue(B, r.body.member.id)).status, 404);
  const a = await reissue(A, A.adminId);
  assert.equal(a.status, 403); assert.equal(a.body.code, 'ADMIN_CODE_VIA_CLI');
});

test('11. 같은 스튜디오에 같은 번호는 두 번 등록할 수 없다', async () => {
  await register(A, '중복', '01011110013');
  const d = await register(A, '중복2', '010-1111-0013');
  assert.equal(d.status, 409); assert.equal(d.body.code, 'PHONE_TAKEN');
});

test('12. 같은 번호가 두 스튜디오에 있으면 코드가 맞는 쪽으로 로그인', async () => {
  const ra = await register(A, 'A쪽', '01011110014');
  const rb = await register(B, 'B쪽', '01011110014');
  const lb = await login('01011110014', rb.body.code);
  const cl = await call('/me/pass', { token: lb.body.token });
  assert.equal(cl.status, 200);
  const { rows: [m] } = await pool.query('select studio_id from members where id = $1',
    [JSON.parse(Buffer.from(lb.body.token.split('.')[0], 'base64url')).sub]);
  assert.equal(m.studio_id, B.id);
  assert.equal((await login('01011110014', ra.body.code)).status, 200, 'A쪽 코드도 따로 유효');
});

test('13. DB에 평문 코드가 없고, 회원당 살아 있는 코드는 하나', async () => {
  const r = await register(A, '저장', '01011110015');
  await reissue(A, r.body.member.id); await reissue(A, r.body.member.id);
  const { rows } = await pool.query('select code_hash, kind, used_at, revoked_at from login_codes where member_id = $1', [r.body.member.id]);
  assert.equal(rows.length, 6, '발급마다 번호 1 + 링크 1');
  const tok = r.body.link.split('t=')[1];
  assert.ok(rows.every((x) => !x.code_hash.includes(r.body.code) && !x.code_hash.includes(tok) && x.code_hash.length === 64));
  assert.deepEqual(rows.filter((x) => !x.used_at && !x.revoked_at).map((x) => x.kind).sort(), ['code', 'link']);
});

test('14. 권한은 DB 기준: 관리자에서 내리면 기존 토큰으로 관리자 기능 불가', async () => {
  const c = await pool.connect();
  let token, id;
  try {
    await c.query('begin');
    const { rows: [m] } = await c.query(`insert into members (studio_id, name, phone, role) values ($1, '부관리자', '01011110016', 'admin') returning id`, [A.id]);
    id = m.id; const { code } = await issueCode(c, SECRET, { memberId: m.id, revokeSessions: false });
    await c.query('commit'); token = (await login('01011110016', code)).body.token;
  } finally { c.release(); }
  assert.equal((await call('/admin/members', { token })).status, 200);
  await pool.query(`update members set role = 'member' where id = $1`, [id]);
  assert.equal((await call('/admin/members', { token })).status, 403);
});

test('15. 회원 목록에 코드 상태가 보인다', async () => {
  const r = await register(A, '상태', '01011110017');
  let m = (await call('/admin/members', { token: A.admin })).body.members.find((x) => x.id === r.body.member.id);
  assert.equal(m.codeStatus, 'pending'); assert.equal(m.lastLoginAt, null);
  await login('01011110017', r.body.code);
  m = (await call('/admin/members', { token: A.admin })).body.members.find((x) => x.id === r.body.member.id);
  assert.equal(m.codeStatus, 'none'); assert.ok(m.lastLoginAt);
});

test('16. authMode off 이면 로그인 501', async () => {
  const url = await start({ authMode: 'off' });
  assert.equal((await login('01011110001', '123456', url)).status, 501);
});

/* ---------- 개인 링크 ---------- */
const tokenOf = (link) => new URLSearchParams(link.slice(link.indexOf('#') + 1)).get('t');

test('링크: 같은 링크로 여러 번 로그인, 번호는 7일·1회', async () => {
  const r = await register(A, '링크', '01011110101');
  assert.match(r.body.link, /^\/#p=01011110101&t=[A-Za-z0-9_-]{32}$/);
  const days = (Date.parse(r.body.expiresAt) - Date.now()) / 864e5;
  assert.ok(days > 6.9 && days < 7.1, `번호 유효 ${days}일`);
  const t = tokenOf(r.body.link);
  for (let i = 0; i < 3; i++) assert.equal((await login('010-1111-0101', t)).status, 200);
  assert.equal((await login('01011110101', r.body.code)).status, 200, '링크를 써도 번호는 따로 살아 있음');
  assert.equal((await login('01011110101', r.body.code)).status, 401);
  const m = (await call('/admin/members', { token: A.admin })).body.members.find((x) => x.phone === '01011110101');
  assert.equal(m.codeStatus, 'none');
});

test('링크: 재발급하면 예전 링크와 예전 로그인이 모두 무효', async () => {
  const r = await register(A, '재링크', '01011110102'); const old = tokenOf(r.body.link);
  const sess = (await login('01011110102', old)).body.token;
  const again = await reissue(A, r.body.member.id);
  assert.equal((await login('01011110102', old)).status, 401);
  assert.equal((await call('/me/pass', { token: sess })).status, 401);
  assert.equal((await login('01011110102', tokenOf(again.body.link))).status, 200);
});

test('링크: 번호를 5번 틀려도 링크는 살아 있고, 기간이 지나면 무효', async () => {
  const srv = await start({ loginLimit: { max: 100, windowMs: 60e3 } });
  const r = await register(A, '틀림', '01011110103'); const t = tokenOf(r.body.link);
  for (let i = 0; i < 5; i++) await login('01011110103', r.body.code === '000001' ? '000002' : '000001', srv);
  assert.equal((await login('01011110103', r.body.code, srv)).status, 401, '번호는 5번 틀려서 폐기');
  assert.equal((await login('01011110103', t, srv)).status, 200, '링크는 그대로');
  await pool.query(`update login_codes set expires_at = now() - interval '1 second' where member_id = $1 and kind = 'link'`, [r.body.member.id]);
  assert.equal((await login('01011110103', t, srv)).status, 401);
});

test('링크: 다른 번호에 내 토큰을 붙이면 실패', async () => {
  const a = await register(A, '갑', '01011110104'), b = await register(B, '을', '01011110105');
  assert.equal((await login('01011110105', tokenOf(a.body.link))).status, 401);
  assert.equal((await login('01011110104', tokenOf(b.body.link))).status, 401);
});

const hoursFromNow = (h) => new Date(Date.now() + h * 3600e3).toISOString();
const reserveAs = (token, classId) => fetch(base + '/reservations', { method: 'POST', headers: { 'content-type': 'application/json',
  authorization: `Bearer ${token}`, 'idempotency-key': crypto.randomUUID() }, body: JSON.stringify({ classId }) }).then(async (r) => ({ status: r.status, body: await r.json() }));

test('이용 중지: 토큰·링크·번호 로그인 막힘, 앞으로의 예약 취소+환급+대기 승급, 다시 사용 후 재발급 링크로 로그인', async () => {
  base = await start({});   // 앞 테스트의 IP별 실패 횟수와 분리
  const a = await register(A, '중지될', '010-1111-7001'); const b = await register(A, '대기자', '010-1111-7002');
  const ta = (await login('01011117001', tokenOf(a.body.link))).body.token;
  const tb = (await login('01011117002', tokenOf(b.body.link))).body.token;
  for (const id of [a.body.member.id, b.body.member.id]) await pool.query(`select grant_pass($1, '10회권', 5, '2099-12-31')`, [id]);
  const cls = await call('/admin/classes', { method: 'POST', token: A.admin, body: { name: '매트', instructor: '지윤',
    startsAt: hoursFromNow(30), endsAt: hoursFromNow(31), capacity: 1 } });
  assert.equal((await reserveAs(ta, cls.body.id)).body.status, 'CONFIRMED');
  assert.equal((await reserveAs(tb, cls.body.id)).body.status, 'WAITLISTED');
  // 관리자 대상, 다른 스튜디오는 막힘
  assert.equal((await call(`/admin/members/${A.adminId}/deactivate`, { method: 'POST', token: A.admin })).status, 403);
  assert.equal((await call(`/admin/members/${a.body.member.id}/deactivate`, { method: 'POST', token: B.admin })).status, 404);
  const d = await call(`/admin/members/${a.body.member.id}/deactivate`, { method: 'POST', token: A.admin });
  assert.equal(d.status, 200); assert.equal(d.body.canceled, 1);
  assert.equal((await call('/me/pass', { token: ta })).status, 401);
  assert.equal((await login('01011117001', tokenOf(a.body.link))).status, 401);
  assert.equal((await login('01011117001', a.body.code)).status, 401);
  const { rows: [bal] } = await pool.query('select sum(remaining)::int n from pass_balance where member_id = $1', [a.body.member.id]);
  assert.equal(bal.n, 5);
  const mine = (await call('/me/reservations', { token: tb })).body.reservations.find((r) => r.classId === cls.body.id);
  assert.equal(mine.status, 'CONFIRMED');
  // 목록: 기본은 숨김, all=1이면 deactivated 표시. 중지 상태에서는 링크 재발급 불가
  assert.ok(!(await call('/admin/members', { token: A.admin })).body.members.some((m) => m.id === a.body.member.id));
  assert.equal((await call('/admin/members?all=1', { token: A.admin })).body.members.find((m) => m.id === a.body.member.id).deactivated, true);
  assert.equal((await reissue(A, a.body.member.id)).status, 409);
  assert.equal((await call(`/admin/members/${a.body.member.id}/reactivate`, { method: 'POST', token: A.admin })).status, 200);
  const re = await reissue(A, a.body.member.id);
  assert.equal((await login('01011117001', tokenOf(re.body.link))).status, 200);
});

test('회원 정보 수정: 이름·번호 변경, 번호 중복 409, 번호가 바뀌면 새 링크가 오고 옛 링크는 무효', async () => {
  base = await start({});
  const a = await register(A, '바꿀', '010-1111-7101'); await register(A, '다른', '010-1111-7102');
  const id = a.body.member.id;
  const edit = (body, token = A.admin) => call(`/admin/members/${id}`, { method: 'PATCH', token, body });
  const n = await edit({ name: '바뀐이름' });
  assert.equal(n.status, 200); assert.equal(n.body.member.name, '바뀐이름'); assert.equal(n.body.link, undefined);
  assert.equal((await edit({ phone: '010-1111-7102' })).status, 409);
  assert.equal((await edit({ name: ' ' })).status, 400);
  assert.equal((await edit({ name: 'x' }, B.admin)).status, 404);
  const p = await edit({ phone: '010-1111-7103' });
  assert.equal(p.status, 200); assert.match(p.body.link, /^\/#p=01011117103&t=/);
  assert.equal((await login('01011117101', tokenOf(a.body.link))).status, 401);
  assert.equal((await login('01011117103', tokenOf(a.body.link))).status, 401);
  assert.equal((await login('01011117103', tokenOf(p.body.link))).status, 200);
});
