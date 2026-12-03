// 캘린더에 추가(.ics)
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import pg from 'pg';
import { createServer } from '../src/server.js';
import { sign } from '../src/auth.js';
import { reservationIcs } from '../src/ics.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL, max: 5 });
const server = createServer(pool, { secret: 'ics', otpMode: 'dev' });
let base, admin, studioId;
const hours = (h) => new Date(Date.now() + h * 3600e3).toISOString();
async function call(method, path, { token, body } = {}) {
  const r = await fetch(base + path, { method, headers: { 'content-type': 'application/json', ...(token ? { authorization: `Bearer ${token}` } : {}),
    ...(method === 'POST' && path === '/reservations' ? { 'idempotency-key': randomUUID() } : {}) }, body: body ? JSON.stringify(body) : undefined });
  return { status: r.status, type: r.headers.get('content-type'), disp: r.headers.get('content-disposition'), text: await r.text() };
}
const json = (r) => JSON.parse(r.text);
let n = 0;
async function member() {
  const phone = `0108${String(++n).padStart(7, '0')}`;
  const t = json(await call('POST', '/auth/signup', { body: { studioId, name: `캘${n}`, phone, code: '000000' } })).token;
  const id = JSON.parse(Buffer.from(t.split('.')[0], 'base64url')).sub;
  await pool.query(`select grant_pass($1, '10회권', 5, '2099-12-31')`, [id]);
  return t;
}
before(async () => {
  await new Promise((r) => server.listen(0, r)); base = `http://localhost:${server.address().port}`;
  const { rows: [s] } = await pool.query(`insert into studios (name) values ('캘린더, 스튜디오') returning id`); studioId = s.id;
  await pool.query(`insert into members (studio_id, name, phone, role) values ($1, '관리자', '01088880000', 'admin')`, [s.id]);
  admin = json(await call('POST', '/auth/login', { body: { phone: '01088880000', code: '000000' } })).token;
});
after(async () => { server.close(); await pool.end(); });

test('본인 확정 예약: 10분 주소 → text/calendar, 필수 필드, 토큰에 개인정보 없음', async () => {
  const t = await member(); const t2 = await member();
  const cls = json(await call('POST', '/admin/classes', { token: admin, body: { name: '리포머; 초급', instructor: '지윤', startsAt: '2099-01-02T01:00:00Z', endsAt: '2099-01-02T01:50:00Z', capacity: 1 } }));
  const r = json(await call('POST', '/reservations', { token: t, body: { classId: cls.id } }));
  const w = json(await call('POST', '/reservations', { token: t2, body: { classId: cls.id } }));
  assert.equal(w.status, 'WAITLISTED');
  const u = await call('POST', `/reservations/${r.reservationId}/ics`, { token: t });
  assert.equal(u.status, 200);
  const url = json(u).url; assert.match(url, /^\/ics\//);
  const payload = JSON.parse(Buffer.from(url.slice(5).split('.')[0], 'base64url').toString());
  assert.deepEqual(Object.keys(payload).sort(), ['exp', 'k', 'rid']);
  const ics = await call('GET', url);
  assert.equal(ics.status, 200); assert.match(ics.type, /^text\/calendar/); assert.match(ics.disp, /class\.ics/);
  for (const line of ['BEGIN:VCALENDAR', `UID:${r.reservationId}@studiomate`, 'DTSTART:20990102T010000Z', 'DTEND:20990102T015000Z',
    'SUMMARY:리포머\; 초급 (지윤)', 'LOCATION:캘린더\\, 스튜디오', 'TRIGGER:-PT1H', 'END:VCALENDAR']) assert.ok(ics.text.includes(line + '\r\n'), line);
  // 대기 예약, 남의 예약은 404
  assert.equal((await call('POST', `/reservations/${w.reservationId}/ics`, { token: t2 })).status, 404);
  assert.equal((await call('POST', `/reservations/${r.reservationId}/ics`, { token: t2 })).status, 404);
  assert.equal((await call('POST', `/reservations/${r.reservationId}/ics`)).status, 401);
});

test('만료·위조·로그인 토큰은 404', async () => {
  const rid = randomUUID();
  assert.equal((await call('GET', '/ics/' + sign({ k: 'ics', rid, exp: Math.floor(Date.now() / 1000) - 1 }, 'ics'))).status, 404);
  assert.equal((await call('GET', '/ics/' + sign({ k: 'ics', rid, exp: Math.floor(Date.now() / 1000) + 60 }, 'other'))).status, 404);
  assert.equal((await call('GET', '/ics/' + admin)).status, 404);
  assert.equal((await call('GET', '/ics/garbage')).status, 404);
});

test('긴 줄은 75바이트 이하로 접고 한글을 자르지 않음', () => {
  const ics = reservationIcs({ reservationId: randomUUID(), className: '아주 긴 수업 이름'.repeat(8), instructor: '강사', studioName: 's',
    startsAt: '2099-01-01T00:00:00Z', endsAt: '2099-01-01T01:00:00Z' });
  for (const l of ics.split('\r\n')) assert.ok(Buffer.byteLength(l) <= 75, l);
  const unfolded = ics.replace(/\r\n /g, '');
  assert.ok(unfolded.includes('SUMMARY:' + '아주 긴 수업 이름'.repeat(8) + ' (강사)'));
});
