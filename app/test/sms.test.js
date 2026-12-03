// 문자 인증번호 요청(sms 모드)과 발송함
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import pg from 'pg';
import { createServer } from '../src/server.js';
import { issueCode } from '../src/codes.js';
import { drainOutbox } from '../src/outbox.js';
import { createSender } from '../src/sender.js';

const SECRET = 'sms-secret';
const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 5 });
const inbox = [];
const fake = { name: 'fake', async send(m) { inbox.push(m); } };
const servers = [];
async function start(opts) {
  const s = createServer(pool, { secret: SECRET, authMode: 'sms', sender: fake, ...opts });
  await new Promise((r) => s.listen(0, r)); servers.push(s); return `http://localhost:${s.address().port}`;
}
async function call(base, path, body) {
  const r = await fetch(base + path, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) });
  return { status: r.status, body: await r.json() };
}
let base, memberId, link;
before(async () => {
  base = await start({});
  const { rows: [s] } = await pool.query(`insert into studios (name) values ('문자점') returning id`);
  const { rows: [m] } = await pool.query(`insert into members (studio_id, name, phone) values ($1, '문자회원', '01073730001') returning id`, [s.id]);
  memberId = m.id;
  const c = await pool.connect(); try { link = (await issueCode(c, SECRET, { memberId, revokeSessions: false })).link; } finally { c.release(); }
});
after(async () => { servers.forEach((s) => s.close()); await pool.end(); });

test('요청 → 받은 번호로 로그인, 기존 개인 링크는 그대로 살아 있음', async () => {
  const r = await call(base, '/auth/code/request', { phone: '010-7373-0001' });
  assert.equal(r.status, 200); assert.deepEqual(r.body, { ok: true });
  assert.equal(inbox.length, 1); assert.equal(inbox[0].to, '01073730001'); assert.equal(inbox[0].kind, 'code');
  const code = inbox[0].text.match(/\d{6}/)[0];
  assert.match(inbox[0].text, /5분 안에 입력/);
  const { rows: [lc] } = await pool.query(`select channel, expires_at - now() < interval '6 minutes' as short from login_codes
    where member_id = $1 and kind = 'code' and revoked_at is null and used_at is null`, [memberId]);
  assert.equal(lc.channel, 'sms'); assert.equal(lc.short, true);
  assert.equal((await call(base, '/auth/login', { phone: '01073730001', code })).status, 200);
  const t = new URLSearchParams(link.split('#')[1]).get('t');
  assert.equal((await call(base, '/auth/login', { phone: '01073730001', code: t })).status, 200);
});

test('없는 번호도 200이고 보내지 않음, 60초 안에 다시 요청하면 429(있든 없든)', async () => {
  const before = inbox.length;
  assert.equal((await call(base, '/auth/code/request', { phone: '01099998888' })).status, 200);
  assert.equal(inbox.length, before);
  assert.equal((await call(base, '/auth/code/request', { phone: '01099998888' })).status, 429);
  assert.equal((await call(base, '/auth/code/request', { phone: '01073730001' })).status, 429);
  assert.equal((await call(base, '/auth/code/request', { phone: '12' })).status, 400);
});

test('하루 5회 제한, admin_code 모드와 발송기 없음은 501', async () => {
  const b = await start({ smsCooldownMs: 0 });
  await pool.query(`update login_codes set created_at = now() - interval '2 days' where member_id = $1`, [memberId]);
  for (let i = 0; i < 5; i++) assert.equal((await call(b, '/auth/code/request', { phone: '01073730001' })).status, 200);
  assert.equal((await call(b, '/auth/code/request', { phone: '01073730001' })).status, 429);
  const ac = await start({ authMode: 'admin_code' });
  assert.equal((await call(ac, '/auth/code/request', { phone: '01073730001' })).status, 501);
  const none = await start({ sender: await createSender({}) });
  assert.equal((await call(none, '/auth/code/request', { phone: '01073730001' })).status, 501);
});

test('발송함: 알림을 한 번만 보내고, 두 번 돌려도 중복 없음, 1시간 지난 것은 포기, 실패는 다음에 재시도', async () => {
  await pool.query(`update notifications set sent_at = now() where sent_at is null`);
  const { rows: [cl] } = await pool.query(`insert into classes (studio_id, name, instructor, starts_at, ends_at, capacity)
    select studio_id, '매트', '지윤', now() + interval '1 day', now() + interval '1 day 1 hour', 3 from members where id = $1 returning id`, [memberId]);
  await pool.query(`insert into notifications (member_id, type, class_id, data) values ($1, 'PROMOTED', $2, '{}')`, [memberId, cl.id]);
  await pool.query(`insert into notifications (member_id, type, class_id, data, created_at) values ($1, 'PROMOTED', $2, '{}', now() - interval '2 hours')`, [memberId, cl.id]);
  const got = []; const ok = { name: 't', async send(m) { got.push(m); } };
  const bad = { name: 't', async send() { throw new Error('down'); } };
  assert.deepEqual(await drainOutbox(pool, bad), { sent: 0, failed: 1 });
  assert.deepEqual(await drainOutbox(pool, ok), { sent: 1, failed: 0 });
  assert.deepEqual(await drainOutbox(pool, ok), { sent: 0, failed: 0 });
  assert.equal(got.length, 1); assert.equal(got[0].to, '01073730001'); assert.match(got[0].text, /대기하던 수업이 확정됐어요/);
});

test('console 발송기는 번호 뒤 4자리와 가린 번호만 찍음', async () => {
  const s = await createSender({ SMS_PROVIDER: 'console' }); const lines = []; const orig = console.log; console.log = (x) => lines.push(x);
  try { await s.send({ to: '01012345678', text: '인증번호 123456', kind: 'code' }); } finally { console.log = orig; }
  assert.equal(lines[0], '[sms:code] *5678 인증번호 ******');
  await assert.rejects(createSender({ SMS_PROVIDER: 'nope' }));
});
