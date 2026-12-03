import http from 'node:http';
import { readFile } from 'node:fs/promises';
import { createHash, timingSafeEqual } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { sign, verify, normalizePhone } from './auth.js';
import { ApiError, toResponse } from './errors.js';
import { issueCode, verifyCode } from './codes.js';
import { renderNotification } from './notify.js';
import { studioStats, latencyRing, alerter } from './stats.js';
import { reservationIcs } from './ics.js';

const PUBLIC = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', 'public');
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript', '.css': 'text/css' };
const TOKEN_DAYS = 180;

// authMode: 'off'(로그인 막음) | 'dev'(000000, 개발용) | 'admin_code'(관리자가 발급한 코드) | 'sms'(업체 연동 후)
// otpMode 는 예전 이름. otpMode:'dev' 는 authMode:'dev' 와 같다.
export function createServer(pool, { secret, otpMode = 'off', authMode, tz = 'Asia/Seoul',
  loginLimit = { max: 10, windowMs: 15 * 60e3 }, trustProxy = false, opsToken = '', info = {}, alertWebhook = '', alertIntervalMs, sender = null, smsCooldownMs = 60e3 } = {}) {
  const latency = latencyRing(1000);
  const alert = alerter(alertWebhook, alertIntervalMs ? { intervalMs: alertIntervalMs } : {});
  // trustProxy: 앞단 프록시 개수. X-Forwarded-For 오른쪽에서 이 번째 값을 회원 IP로 본다(nginx 하나면 1).
  const hops = trustProxy === true ? 1 : Number(trustProxy) || 0;
  if (!secret) throw new Error('secret is required');
  const mode = authMode ?? (otpMode === 'dev' ? 'dev' : 'off');
  if (!['off', 'dev', 'admin_code', 'sms'].includes(mode)) throw new Error(`unknown authMode ${mode}`);
  const signupOpen = mode === 'dev';   // sms 연동 때 다시 연다
  const routes = [];
  const route = (method, pattern, handler, { auth = true, admin = false } = {}) =>
    routes.push({ method, re: new RegExp(`^${pattern.replace(/:(\w+)/g, '(?<$1>[^/]+)')}$`), handler, auth, admin });

  const q = (sql, params) => pool.query(sql, params).then((r) => r.rows);
  const tx = async (fn) => {
    const c = await pool.connect();
    try { await c.query('begin'); const r = await fn(c); await c.query('commit'); return r; }
    catch (e) { await c.query('rollback').catch(() => {}); throw e; }
    finally { c.release(); }
  };
  const need = (cond) => { if (!cond) throw new ApiError('BAD_REQUEST'); };
  const isUuid = (s) => /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(s ?? '');

  const issue = (m) => sign({ sub: m.id, v: m.token_epoch ?? 0,
    exp: Math.floor(Date.now() / 1000) + TOKEN_DAYS * 86400 }, secret);

  // IP별 로그인 실패 제한(프로세스 메모리). 서버 1대 기준.
  const fails = new Map();
  const tooMany = (ip) => {
    const f = fails.get(ip); if (!f) return false;
    if (Date.now() - f.since > loginLimit.windowMs) { fails.delete(ip); return false; }
    return f.n >= loginLimit.max;
  };
  const failed = (ip) => {
    const f = fails.get(ip);
    if (!f || Date.now() - f.since > loginLimit.windowMs) fails.set(ip, { n: 1, since: Date.now() }); else f.n++;
    if (fails.size > 10000) fails.clear();
  };

  /* ---------- 인증 ---------- */
  route('GET', '/auth/config', async () => ({ body: { mode, signup: signupOpen,
    operator: info.operator || null, contact: info.contact || null, dataRegion: info.dataRegion || null } }), { auth: false });

  /* ---------- 운영(OPS_TOKEN, 헤더 x-ops-token) ---------- */
  const opsOk = (headers) => {
    if (!opsToken) throw new ApiError('NOT_FOUND');
    const h = (v) => createHash('sha256').update(String(v ?? '')).digest();
    if (!timingSafeEqual(h(headers['x-ops-token']), h(opsToken))) throw new ApiError('FORBIDDEN');
  };
  const OPS = { auth: false };
  // 상태 점검: DB 연결, 데이터 점검(ops/consistency.sql) 결과, 규모, 서버가 본 접속 IP
  route('GET', '/ops/health', async ({ headers, ip }) => {
    opsOk(headers);
    const sql = await readFile(path.join(PUBLIC, '..', '..', 'ops', 'consistency.sql'), 'utf8');
    const problems = await q(sql);
    const [n] = await q(`select (select count(*) from studios)::int studios, (select count(*) from members where role = 'member')::int members,
      (select count(*) from classes where starts_at > now() and canceled_at is null)::int upcoming_classes,
      (select count(*) from reservations where requested_at > now() - interval '1 day')::int reservations_24h,
      now() as db_now, current_setting('TimeZone') as db_tz`);
    return { body: { ok: problems.length === 0, problems, counts: n, seenIp: ip, forwardedFor: headers['x-forwarded-for'] ?? null } };
  }, OPS);
  // 스튜디오와 관리자 만들기 → 관리자 로그인 링크
  route('POST', '/ops/studios', async ({ headers, body }) => {
    opsOk(headers);
    need(body.name?.trim() && body.adminName?.trim() && body.adminPhone);
    const phone = normalizePhone(body.adminPhone); need(phone.length >= 9 && phone.length <= 15);
    return tx(async (c) => {
      const { rows: [s] } = await c.query('insert into studios (name) values ($1) returning id, name', [body.name.trim()]);
      const { rows: [m] } = await c.query(`insert into members (studio_id, name, phone, role) values ($1, $2, $3, 'admin') returning id`,
        [s.id, body.adminName.trim(), phone]);
      return { status: 201, body: { studio: s, ...(await issueCode(c, secret, { memberId: m.id, revokeSessions: false })) } };
    });
  }, OPS);
  // 관리자 로그인 링크 재발급(관리자가 잠겼을 때). 기존 로그인은 끊긴다.
  route('POST', '/ops/admin-link', async ({ headers, body }) => {
    opsOk(headers);
    need(body.phone);
    const rows = await q(`select id from members where phone = $1 and role = 'admin' and ($2::uuid is null or studio_id = $2::uuid)`,
      [normalizePhone(body.phone), isUuid(body.studioId ?? '') ? body.studioId : null]);
    if (rows.length !== 1) throw new ApiError(rows.length ? 'BAD_REQUEST' : 'NOT_FOUND');
    return tx(async (c) => ({ status: 201, body: await issueCode(c, secret, { memberId: rows[0].id }) }));
  }, OPS);

  // 지표: 기간(수업 시작 시각 기준, 기본 최근 14일)의 스튜디오별 숫자 + 예약 처리 시간
  const range = (query, defDays) => {
    const to = query.get('to') ? new Date(query.get('to')) : new Date();
    const from = query.get('from') ? new Date(query.get('from')) : new Date(to.getTime() - defDays * 86400e3);
    need(!isNaN(from) && !isNaN(to) && from < to && to - from <= 400 * 86400e3);
    return { from, to };
  };
  route('GET', '/ops/metrics', async ({ headers, query }) => {
    opsOk(headers);
    const { from, to } = range(query, 14);
    const sid = query.get('studioId');
    need(!sid || isUuid(sid));
    const studios = await q('select id, name from studios where ($1::uuid is null or id = $1::uuid) order by created_at', [sid || null]);
    const out = [];
    for (const s of studios) out.push({ id: s.id, name: s.name, ...(await studioStats(q, s.id, from, to)) });
    return { body: { from, to, studios: out, latency: latency.summary() } };
  }, OPS);

  route('POST', '/auth/signup', async ({ body }) => {
    if (mode === 'off') throw new ApiError('OTP_NOT_CONFIGURED');
    if (!signupOpen) throw new ApiError('SIGNUP_DISABLED');
    need(isUuid(body.studioId) && body.name?.trim() && body.phone);
    if (body.code !== '000000') throw new ApiError('BAD_CODE');
    const phone = normalizePhone(body.phone);
    need(phone.length >= 9);
    const studio = await q('select id from studios where id = $1', [body.studioId]);
    if (!studio.length) throw new ApiError('NOT_FOUND');
    const dup = await q('select 1 from members where studio_id = $1 and phone = $2', [body.studioId, phone]);
    if (dup.length) throw new ApiError('PHONE_TAKEN');
    const [m] = await q(`insert into members (studio_id, name, phone) values ($1, $2, $3)
                         returning id, studio_id, role, name, token_epoch`, [body.studioId, body.name.trim(), phone]);
    return { status: 201, body: { token: issue(m), name: m.name, role: m.role } };
  }, { auth: false });

  // 문자 인증번호 요청(sms 모드). 번호가 있든 없든 같은 응답이라 가입 여부가 드러나지 않는다.
  // 제한: 번호당 60초 1회(메모리, 없는 번호도 동일), 하루 5회(DB), IP당 로그인 실패와 같은 창.
  const lastReq = new Map();
  route('POST', '/auth/code/request', async ({ body, ip }) => {
    if (mode !== 'sms' || !sender || sender.name === 'none') throw new ApiError('OTP_NOT_CONFIGURED');
    const phone = normalizePhone(body.phone); need(phone.length >= 9 && phone.length <= 15);
    if (tooMany(ip)) throw new ApiError('TOO_MANY_ATTEMPTS');
    const prev = lastReq.get(phone);
    if (prev && Date.now() - prev < smsCooldownMs) throw new ApiError('TOO_MANY_ATTEMPTS');
    lastReq.set(phone, Date.now()); if (lastReq.size > 10000) lastReq.clear();
    failed(ip);   // 요청도 IP 창에 센다(번호 훑기 방지)
    const [m] = await q(`select id from members where phone = $1 and deactivated_at is null order by created_at limit 1`, [phone]);
    if (!m) return { body: { ok: true } };
    const [{ n }] = await q(`select count(*)::int n from login_codes where member_id = $1 and channel = 'sms' and created_at > now() - interval '1 day'`, [m.id]);
    if (n >= 5) throw new ApiError('TOO_MANY_ATTEMPTS');
    const issued = await tx((c) => issueCode(c, secret, { memberId: m.id, channel: 'sms', kinds: ['code'], ttlHours: 5 / 60, revokeSessions: false }));
    try { await sender.send({ to: phone, text: `[스튜디오메이트] 인증번호 ${issued.code} (5분 안에 입력)`, kind: 'code' }); }
    catch (e) { console.error('sms send failed', e.message); }
    return { body: { ok: true } };
  }, { auth: false });

  route('POST', '/auth/login', async ({ body, ip }) => {
    if (mode === 'off') throw new ApiError('OTP_NOT_CONFIGURED');
    need(body.phone);
    const phone = normalizePhone(body.phone);
    if (mode === 'dev') {
      if (body.code !== '000000') throw new ApiError('BAD_CODE');
      const rows = await q('select id, studio_id, role, name, token_epoch from members where phone = $1 and deactivated_at is null order by created_at limit 1', [phone]);
      if (!rows.length) throw new ApiError('NO_MEMBER');
      return { body: { token: issue(rows[0]), name: rows[0].name, role: rows[0].role } };
    }
    // admin_code, sms: 없는 번호, 틀림, 만료, 사용됨을 모두 같은 응답으로
    if (tooMany(ip)) throw new ApiError('TOO_MANY_ATTEMPTS');
    const m = await verifyCode(pool, secret, { phone, code: String(body.code ?? '') });
    if (!m) {
      failed(ip);
      console.warn(`login failed phone=*${phone.slice(-4)} ip=${ip}`);
      throw new ApiError('BAD_CODE');
    }
    return { body: { token: issue(m), name: m.name, role: m.role } };
  }, { auth: false });

  /* ---------- 회원 ---------- */
  route('GET', '/classes', async ({ user, query }) => {
    const from = query.get('from') || new Date().toISOString();
    const to = query.get('to') || new Date(Date.now() + 7 * 864e5).toISOString();
    need(!isNaN(Date.parse(from)) && !isNaN(Date.parse(to)));
    const rows = await q(`
      select c.id, c.name, c.instructor, c.starts_at, c.ends_at, c.capacity, c.confirmed_count,
             c.cancel_cutoff_minutes, c.opens_at,
             (select count(*)::int from reservations w where w.class_id = c.id and w.status = 'WAITLISTED') as waitlist_count,
             r.id as my_reservation_id, r.status as my_status
      from classes c
      left join reservations r on r.class_id = c.id and r.member_id = $1 and r.status in ('CONFIRMED','WAITLISTED')
      where c.studio_id = $2 and c.starts_at >= $3 and c.starts_at < $4 and c.canceled_at is null
      order by c.starts_at`, [user.sub, user.studio, from, to]);
    return { body: { classes: rows.map(classDto) } };
  });

  route('POST', '/reservations', async ({ user, body, headers }) => {
    const idem = headers['idempotency-key'];
    need(idem && idem.length <= 100 && isUuid(body.classId));
    const prior = await q('select 1 from reservations where member_id = $1 and idem_key = $2', [user.sub, idem]);
    const [r] = await q('select * from reserve_class($1, $2, $3)', [user.sub, body.classId, idem]);
    return { status: prior.length ? 200 : 201, body: {
      reservationId: r.reservation_id, status: r.status,
      ...(r.status === 'WAITLISTED' ? { waitlistPosition: r.waitlist_position } : {}) } };
  });

  // 캘린더에 추가: 10분짜리 서명 주소를 주고, 그 주소가 .ics를 내려 준다(카톡 안 브라우저에서도 이동만으로 열리게).
  // 토큰에는 예약 id와 만료만 들어간다(개인정보 없음). 로그인 토큰과 섞이지 않게 k:'ics'.
  route('POST', '/reservations/:id/ics', async ({ user, params }) => {
    need(isUuid(params.id));
    const rows = await q(`select 1 from reservations where id = $1 and member_id = $2 and status = 'CONFIRMED'`, [params.id, user.sub]);
    if (!rows.length) throw new ApiError('NOT_FOUND');
    return { body: { url: '/ics/' + sign({ k: 'ics', rid: params.id, exp: Math.floor(Date.now() / 1000) + 600 }, secret) } };
  });
  route('GET', '/ics/:token', async ({ params }) => {
    const t = verify(params.token, secret);
    if (!t || t.k !== 'ics' || !isUuid(t.rid)) throw new ApiError('NOT_FOUND');
    const [r] = await q(`select r.id, c.name, c.instructor, c.starts_at, c.ends_at, s.name as studio
      from reservations r join classes c on c.id = r.class_id join studios s on s.id = c.studio_id
      where r.id = $1 and r.status = 'CONFIRMED'`, [t.rid]);
    if (!r) throw new ApiError('NOT_FOUND');
    return { raw: { type: 'text/calendar; charset=utf-8', headers: { 'content-disposition': 'attachment; filename="class.ics"' },
      body: reservationIcs({ reservationId: r.id, className: r.name, instructor: r.instructor, studioName: r.studio, startsAt: r.starts_at, endsAt: r.ends_at }) } };
  }, { auth: false });

  route('DELETE', '/reservations/:id', async ({ user, params }) => {
    need(isUuid(params.id));
    const [r] = await q('select * from cancel_reservation($1, $2, false)', [user.sub, params.id]);
    return { body: { status: r.status, refunded: r.refunded, promotedReservationId: r.promoted_reservation } };
  });

  route('GET', '/me/reservations', async ({ user, query }) => {
    const tab = query.get('tab') || 'upcoming';
    const where = {
      upcoming: `r.status in ('CONFIRMED','WAITLISTED') and c.starts_at > now()`,
      past: `r.status = 'CONFIRMED' and c.starts_at <= now()`,
      canceled: `r.status = 'CANCELED'`,
    }[tab];
    need(where);
    const rows = await q(`
      select r.id, r.status, r.canceled_at, r.attendance, c.id as class_id, c.name, c.instructor, c.starts_at, c.cancel_cutoff_minutes,
        c.canceled_at is not null as class_canceled,
        case when r.status = 'WAITLISTED' then
          (select count(*)::int from reservations w where w.class_id = r.class_id
             and w.status = 'WAITLISTED' and w.waitlist_seq <= r.waitlist_seq) end as waitlist_position
      from reservations r join classes c on c.id = r.class_id
      where r.member_id = $1 and ${where}
      order by c.starts_at ${tab === 'upcoming' ? 'asc' : 'desc'} limit 100`, [user.sub]);
    return { body: { reservations: rows.map((r) => ({
      id: r.id, status: r.status, classId: r.class_id, name: r.name, instructor: r.instructor,
      startsAt: r.starts_at, cancelCutoffMinutes: r.cancel_cutoff_minutes,
      ...(r.waitlist_position ? { waitlistPosition: r.waitlist_position } : {}),
      ...(r.canceled_at ? { canceledAt: r.canceled_at } : {}),
      ...(r.attendance ? { attendance: r.attendance } : {}),
      ...(r.class_canceled ? { classCanceled: true } : {}) })) } };
  });

  route('GET', '/me/pass', async ({ user }) => {
    const rows = await q(`select pass_id, name, expires_on, remaining from pass_balance
                          where member_id = $1 and expires_on >= current_date and starts_on <= current_date
                          order by expires_on`, [user.sub]);
    return { body: { totalRemaining: rows.reduce((a, r) => a + r.remaining, 0),
      passes: rows.map((r) => ({ id: r.pass_id, name: r.name, expiresOn: r.expires_on, remaining: r.remaining })) } };
  });

  route('GET', '/me/notifications', async ({ user }) => {
    const rows = await q(`select n.id, n.type, n.data, n.created_at, n.read_at, n.class_id, c.name as class_name, c.starts_at
      from notifications n join classes c on c.id = n.class_id where n.member_id = $1 order by n.id desc limit 50`, [user.sub]);
    const [u] = await q('select count(*)::int n from notifications where member_id = $1 and read_at is null', [user.sub]);
    return { body: { unread: u.n, notifications: rows.map((r) => ({ id: Number(r.id), type: r.type, ...renderNotification(r, tz),
      at: r.created_at, read: !!r.read_at, classId: r.class_id })) } };
  });
  route('POST', '/me/notifications/read', async ({ user }) => {
    await q('update notifications set read_at = now() where member_id = $1 and read_at is null', [user.sub]);
    return { body: { ok: true } };
  });

  route('GET', '/me/pass/history', async ({ user }) => ({ body: { passes: await passHistory(user.sub) } }));

  // 수강권별 원장 내역(최신순)과 누적 잔액. 수강권 20장, 장당 최근 100건까지.
  async function passHistory(memberId) {
    const passes = await q(`
      select p.id, p.name, to_char(p.starts_on, 'YYYY-MM-DD') as starts_on, to_char(p.expires_on, 'YYYY-MM-DD') as expires_on,
             (p.expires_on < current_date) as expired,
             coalesce((select sum(l.delta) from pass_ledger l where l.pass_id = p.id), 0)::int as remaining
      from passes p where p.member_id = $1
      order by (p.expires_on < current_date),
               (case when p.expires_on < current_date then -1 else 1 end) * (p.expires_on - current_date), p.created_at
      limit 20`, [memberId]);
    if (!passes.length) return [];
    const rows = await q(`
      with led as (
        select l.*, sum(l.delta) over (partition by l.pass_id order by l.id)::int as balance,
               row_number() over (partition by l.pass_id order by l.id desc) as rn,
               count(*) over (partition by l.pass_id)::int as total
        from pass_ledger l where l.pass_id = any($1::uuid[]))
      select led.id, led.pass_id, led.delta, led.balance, led.created_at, led.total,
             case when led.type = 'USE' and led.created_at <> r.requested_at then 'USE_PROMOTED'
                  when led.type = 'REFUND' and led.note = '폐강' then 'REFUND_CLASS_CANCELED'
                  when led.type = 'REFUND' and led.note = '관리자 취소' then 'REFUND_ADMIN'
                  else led.type end as kind,
             (led.type = 'USE' and r.status = 'CANCELED' and not exists (
                select 1 from pass_ledger x where x.reservation_id = led.reservation_id and x.type = 'REFUND')) as forfeited,
             case when led.type = 'ADJUST' then led.note end as note,
             c.name as class_name, c.starts_at as class_starts_at
      from led left join reservations r on r.id = led.reservation_id left join classes c on c.id = r.class_id
      where led.rn <= 100 order by led.pass_id, led.id desc`, [passes.map((p) => p.id)]);
    return passes.map((p) => {
      const mine = rows.filter((r) => r.pass_id === p.id);
      return { id: p.id, name: p.name, startsOn: p.starts_on, expiresOn: p.expires_on, expired: p.expired, remaining: p.remaining,
        truncated: (mine[0]?.total ?? 0) > 100,
        entries: mine.map((r) => ({ id: Number(r.id), at: r.created_at, kind: r.kind, delta: r.delta, balance: r.balance,
          ...(r.class_name ? { class: { name: r.class_name, startsAt: r.class_starts_at } } : {}),
          ...(r.forfeited ? { forfeited: true } : {}), ...(r.note ? { note: r.note } : {}) })) };
    });
  }

  /* ---------- 관리자 ---------- */
  const A = { admin: true };

  // 스튜디오 설정(이름과 수업 등록 기본값)
  const studioDto = (r) => ({ name: r.name, defaultCapacity: r.default_capacity, defaultCancelCutoffMinutes: r.default_cancel_cutoff_minutes,
    defaultOpenDaysBefore: r.default_open_days_before, defaultOpenTime: r.default_open_time ? r.default_open_time.slice(0, 5) : null });
  route('GET', '/admin/studio', async ({ user }) => {
    const [r] = await q('select * from studios where id = $1', [user.studio]);
    return { body: studioDto(r) };
  }, A);
  route('PATCH', '/admin/studio', async ({ user, body }) => {
    const sets = []; const vals = [user.studio];
    const put = (col, v) => { vals.push(v); sets.push(`${col} = $${vals.length}`); };
    const int = (v, min, max) => Number.isInteger(v) && v >= min && v <= max;
    if ('name' in body) { const n = String(body.name ?? '').trim(); need(n.length >= 1 && n.length <= 50); put('name', n); }
    if ('defaultCapacity' in body) { need(int(body.defaultCapacity, 1, 200)); put('default_capacity', body.defaultCapacity); }
    if ('defaultCancelCutoffMinutes' in body) { need(int(body.defaultCancelCutoffMinutes, 0, 10080)); put('default_cancel_cutoff_minutes', body.defaultCancelCutoffMinutes); }
    if ('defaultOpenDaysBefore' in body) { need(body.defaultOpenDaysBefore === null || int(body.defaultOpenDaysBefore, 0, 60)); put('default_open_days_before', body.defaultOpenDaysBefore); }
    if ('defaultOpenTime' in body) { need(body.defaultOpenTime === null || /^([01]\d|2[0-3]):[0-5]\d$/.test(body.defaultOpenTime)); put('default_open_time', body.defaultOpenTime); }
    need(sets.length);
    const [r] = await q(`update studios set ${sets.join(', ')} where id = $1 returning *`, vals);
    return { body: studioDto(r) };
  }, A);

  route('POST', '/admin/classes', async ({ user, body }) => {
    need(body.name?.trim() && body.instructor?.trim() && Number.isInteger(body.capacity) && body.capacity > 0);
    need(Date.parse(body.endsAt) > Date.parse(body.startsAt));   // 둘 다 날짜이고 끝이 시작보다 뒤
    const cutoff = body.cancelCutoffMinutes ?? (await q('select default_cancel_cutoff_minutes n from studios where id = $1', [user.studio]))[0].n;
    need(Number.isInteger(cutoff) && cutoff >= 0);
    const opensAt = body.opensAt ?? null;
    need(opensAt === null || Date.parse(opensAt) < Date.parse(body.startsAt));   // 오픈은 시작보다 앞
    const [c] = await q(`insert into classes (studio_id, name, instructor, starts_at, ends_at, capacity, cancel_cutoff_minutes, opens_at)
                         values ($1,$2,$3,$4,$5,$6,$7,$8) returning *`,
      [user.studio, body.name.trim(), body.instructor.trim(), body.startsAt, body.endsAt, body.capacity, cutoff, opensAt]);
    return { status: 201, body: classDto(c) };
  }, A);

  route('PATCH', '/admin/classes/:id', async ({ user, params, body }) => {
    need(isUuid(params.id));
    const client = await pool.connect();
    try {
      await client.query('begin');
      const { rows: [c] } = await client.query('select * from classes where id = $1 and studio_id = $2 for update',
        [params.id, user.studio]);
      if (!c) throw new ApiError('NOT_FOUND');
      if (c.canceled_at) throw new ApiError('CLASS_CANCELED');
      const next = {
        name: body.name ?? c.name, instructor: body.instructor ?? c.instructor,
        starts_at: body.startsAt ?? c.starts_at, ends_at: body.endsAt ?? c.ends_at,
        capacity: body.capacity ?? c.capacity,
        opens_at: 'opensAt' in body ? body.opensAt : c.opens_at,
      };
      need(Number.isInteger(next.capacity) && next.capacity > 0);
      need(typeof next.name === 'string' && next.name.trim() && typeof next.instructor === 'string' && next.instructor.trim());
      need(new Date(next.ends_at) > new Date(next.starts_at));
      need(next.opens_at === null || new Date(next.opens_at) < new Date(next.starts_at));
      next.name = next.name.trim(); next.instructor = next.instructor.trim();
      if (next.capacity < c.confirmed_count) throw new ApiError('CAPACITY_BELOW_CONFIRMED');
      await client.query(`update classes set name=$2, instructor=$3, starts_at=$4, ends_at=$5, capacity=$6, opens_at=$7 where id=$1`,
        [c.id, next.name, next.instructor, next.starts_at, next.ends_at, next.capacity, next.opens_at]);
      if (new Date(next.starts_at).getTime() !== new Date(c.starts_at).getTime()) {
        await client.query(`insert into notifications (member_id, type, class_id, reservation_id, data)
          select r.member_id, 'CLASS_CHANGED', r.class_id, r.id, jsonb_build_object('oldStartsAt', $2::timestamptz)
          from reservations r where r.class_id = $1 and r.status in ('CONFIRMED', 'WAITLISTED')`, [c.id, c.starts_at]);
      }
      const { rows: [f] } = await client.query('select fill_open_seats($1) as n', [c.id]);
      const { rows: [out] } = await client.query('select * from classes where id = $1', [c.id]);
      await client.query('commit');
      return { body: { ...classDto(out), promoted: f.n } };
    } catch (e) { await client.query('rollback').catch(() => {}); throw e; }
    finally { client.release(); }
  }, A);

  // 기간 안의 수업(폐강 포함). 기본: 오늘 0시부터 14일
  route('GET', '/admin/classes', async ({ user, query }) => {
    const d0 = new Date(); d0.setHours(0, 0, 0, 0);
    const from = query.get('from') || d0.toISOString();
    const to = query.get('to') || new Date(+d0 + 14 * 864e5).toISOString();
    need(!isNaN(Date.parse(from)) && !isNaN(Date.parse(to)));
    const rows = await q(`
      select c.*, (select count(*)::int from reservations w where w.class_id = c.id and w.status = 'WAITLISTED') as waitlist_count
      from classes c where c.studio_id = $1 and c.starts_at >= $2 and c.starts_at < $3
      order by c.starts_at limit 500`, [user.studio, from, to]);
    return { body: { classes: rows.map(classDto) } };
  }, A);

  // 폐강: 예약을 모두 취소하고 확정자에게 횟수를 돌려준다.
  route('POST', '/admin/classes/:id/cancel', async ({ user, params }) => {
    need(isUuid(params.id));
    const own = await q('select 1 from classes where id = $1 and studio_id = $2', [params.id, user.studio]);
    if (!own.length) throw new ApiError('NOT_FOUND');
    const [r] = await q('select * from cancel_class($1)', [params.id]);
    return { body: { refunded: r.refunded, waitlistCanceled: r.waitlist_canceled } };
  }, A);

  route('GET', '/admin/classes/today', async ({ user }) => {
    const rows = await q(`
      select c.*, (select count(*)::int from reservations w where w.class_id = c.id and w.status = 'WAITLISTED') as waitlist_count
      from classes c
      where c.studio_id = $1
        and (c.starts_at at time zone $2)::date = (now() at time zone $2)::date
      order by c.starts_at`, [user.studio, tz]);
    return { body: { classes: rows.map(classDto) } };
  }, A);

  route('GET', '/admin/classes/:id/reservations', async ({ user, params }) => {
    need(isUuid(params.id));
    const rows = await q(`
      select r.id, r.status, r.waitlist_seq, r.attendance, m.name, m.phone
      from reservations r join members m on m.id = r.member_id join classes c on c.id = r.class_id
      where r.class_id = $1 and c.studio_id = $2 and r.status in ('CONFIRMED','WAITLISTED')
      order by r.status, r.waitlist_seq, r.requested_at`, [params.id, user.studio]);
    return { body: { reservations: rows.map((r) => ({ id: r.id, status: r.status, name: r.name, phone: r.phone, attendance: r.attendance })) } };
  }, A);

  // 출석 체크: 확정 예약에만, 수업 시작 30분 전부터. null이면 해제. 수강권은 건드리지 않는다.
  route('PATCH', '/admin/reservations/:id/attendance', async ({ user, params, body }) => {
    need(isUuid(params.id) && [null, 'ATTENDED', 'NO_SHOW'].includes(body.attendance ?? null) && 'attendance' in body);
    const [r] = await q(`select r.id, c.starts_at from reservations r join classes c on c.id = r.class_id
                         where r.id = $1 and c.studio_id = $2 and r.status = 'CONFIRMED'`, [params.id, user.studio]);
    if (!r) throw new ApiError('NOT_FOUND');
    if (Date.now() < new Date(r.starts_at).getTime() - 30 * 60e3) throw new ApiError('ATTENDANCE_TOO_EARLY');
    const [u] = await q(`update reservations set attendance = $2, attendance_at = case when $2::text is null then null else now() end
                         where id = $1 and status = 'CONFIRMED' returning id, attendance`, [r.id, body.attendance]);
    if (!u) throw new ApiError('NOT_FOUND');
    return { body: { id: u.id, attendance: u.attendance } };
  }, A);

  route('GET', '/admin/members/:id/pass/history', async ({ user, params }) => {
    need(isUuid(params.id));
    const [member] = await q('select id, name from members where id = $1 and studio_id = $2', [params.id, user.studio]);
    if (!member) throw new ApiError('NOT_FOUND');
    return { body: { member, passes: await passHistory(member.id) } };
  }, A);

  route('GET', '/admin/stats', async ({ user, query }) => {
    const days = Number(query.get('days') || 7);
    need([7, 30].includes(days));
    const to = new Date(); const from = new Date(to.getTime() - days * 86400e3);
    return { body: { days, from, to, ...(await studioStats(q, user.studio, from, to, { byDay: true })) } };
  }, A);

  route('GET', '/admin/members', async ({ user, query }) => {
    const all = query.get('all') === '1';
    const rows = await q(`
      select m.id, m.name, m.phone, m.role, m.last_login_at, m.deactivated_at,
             (select count(*)::int from reservations x join classes xc on xc.id = x.class_id
               where x.member_id = m.id and x.status in ('CONFIRMED', 'WAITLISTED') and xc.starts_at > now() and xc.canceled_at is null) as upcoming,
             coalesce((select sum(b.remaining) from pass_balance b where b.member_id = m.id and b.expires_on >= current_date), 0)::int as remaining,
             (select count(*)::int from reservations x join classes xc on xc.id = x.class_id
               where x.member_id = m.id and x.attendance = 'NO_SHOW' and xc.starts_at > now() - interval '30 days') as no_shows,
             (select case when max(lc.created_at) is null or m.last_login_at >= max(lc.created_at) then 'none'
                          when bool_or(lc.used_at is null and lc.revoked_at is null and lc.expires_at > now()) then 'pending'
                          else 'expired' end
              from login_codes lc where lc.member_id = m.id) as code_status
      from members m where m.studio_id = $1 and ($2 or m.deactivated_at is null) order by m.name`, [user.studio, all]);
    return { body: { members: rows.map((r) => ({ id: r.id, name: r.name, phone: r.phone, role: r.role,
      remaining: r.remaining, codeStatus: r.code_status ?? 'none', lastLoginAt: r.last_login_at, noShows30d: r.no_shows,
      upcoming: r.upcoming, ...(r.deactivated_at ? { deactivated: true, deactivatedAt: r.deactivated_at } : {}) })) } };
  }, A);

  // 회원 등록과 첫 인증번호 발급. 코드는 이 응답에만 나간다.
  route('POST', '/admin/members', async ({ user, body }) => {
    need(body.name?.trim() && body.phone);
    const phone = normalizePhone(body.phone);
    need(phone.length >= 9 && phone.length <= 15);
    return tx(async (c) => {
      const dup = await c.query('select 1 from members where studio_id = $1 and phone = $2', [user.studio, phone]);
      if (dup.rowCount) throw new ApiError('PHONE_TAKEN');
      const { rows: [m] } = await c.query(`insert into members (studio_id, name, phone) values ($1, $2, $3)
                                           returning id, name, phone`, [user.studio, body.name.trim(), phone]);
      const issued = await issueCode(c, secret, { memberId: m.id, issuedBy: user.sub, revokeSessions: false });
      return { status: 201, body: { member: m, ...issued } };
    });
  }, A);

  // 인증번호 재발급. 기본으로 이 회원의 기존 로그인도 끊는다(폰 분실 대비).
  // 회원 정보 수정. 번호가 바뀌면 링크에 번호가 들어 있으므로 새 링크를 발급한다(예전 링크·번호는 무효).
  route('PATCH', '/admin/members/:id', async ({ user, params, body }) => {
    need(isUuid(params.id) && (body.name !== undefined || body.phone !== undefined));
    const name = body.name === undefined ? null : String(body.name).trim();
    need(name === null || (name.length >= 1 && name.length <= 50));
    const phone = body.phone === undefined ? null : normalizePhone(String(body.phone));
    need(phone === null || (phone.length >= 9 && phone.length <= 15));
    return tx(async (c) => {
      const { rows: [m] } = await c.query('select id, role, phone, deactivated_at from members where id = $1 and studio_id = $2 for update',
        [params.id, user.studio]);
      if (!m) throw new ApiError('NOT_FOUND');
      const phoneChanged = phone !== null && phone !== m.phone;
      if (phoneChanged) {
        const dup = await c.query('select 1 from members where studio_id = $1 and phone = $2 and id <> $3', [user.studio, phone, m.id]);
        if (dup.rowCount) throw new ApiError('PHONE_TAKEN');
      }
      const { rows: [u] } = await c.query(`update members set name = coalesce($2, name), phone = coalesce($3, phone) where id = $1
                                           returning id, name, phone, role`, [m.id, name, phone]);
      const issued = phoneChanged && m.role === 'member' && !m.deactivated_at
        ? await issueCode(c, secret, { memberId: m.id, issuedBy: user.sub, revokeSessions: false }) : null;
      if (phoneChanged && !issued) await c.query(`update login_codes set revoked_at = now()
        where member_id = $1 and used_at is null and revoked_at is null`, [m.id]);
      return { body: { member: u, ...(issued ?? {}) } };
    });
  }, A);
  // 이용 중지: 로그인 끊기, 링크·번호 무효, 앞으로의 예약 취소(횟수 반환, 대기자 승급). 기록은 남는다.
  route('POST', '/admin/members/:id/deactivate', async ({ user, params }) => {
    need(isUuid(params.id));
    return tx(async (c) => {
      const { rows: [m] } = await c.query('select id, role, deactivated_at from members where id = $1 and studio_id = $2 for update',
        [params.id, user.studio]);
      if (!m) throw new ApiError('NOT_FOUND');
      if (m.role !== 'member') throw new ApiError('FORBIDDEN');
      if (m.deactivated_at) return { body: { canceled: 0 } };
      await c.query('update members set deactivated_at = now(), token_epoch = token_epoch + 1 where id = $1', [m.id]);
      await c.query(`update login_codes set revoked_at = now() where member_id = $1 and used_at is null and revoked_at is null`, [m.id]);
      const { rows } = await c.query(`select r.id from reservations r join classes cl on cl.id = r.class_id
        where r.member_id = $1 and r.status in ('CONFIRMED', 'WAITLISTED') and cl.starts_at > now() and cl.canceled_at is null
        order by cl.starts_at`, [m.id]);
      for (const r of rows) await c.query('select * from cancel_reservation($1, $2, true)', [m.id, r.id]);
      return { body: { canceled: rows.length } };
    });
  }, A);
  route('POST', '/admin/members/:id/reactivate', async ({ user, params }) => {
    need(isUuid(params.id));
    const rows = await q(`update members set deactivated_at = null where id = $1 and studio_id = $2 returning id`, [params.id, user.studio]);
    if (!rows.length) throw new ApiError('NOT_FOUND');
    return { body: { id: rows[0].id } };
  }, A);

  route('POST', '/admin/members/:id/login-code', async ({ user, params, body }) => {
    need(isUuid(params.id));
    return tx(async (c) => {
      const { rows: [m] } = await c.query('select id, role, deactivated_at from members where id = $1 and studio_id = $2 for update',
        [params.id, user.studio]);
      if (!m) throw new ApiError('NOT_FOUND');
      if (m.role !== 'member') throw new ApiError('ADMIN_CODE_VIA_CLI');
      if (m.deactivated_at) throw new ApiError('MEMBER_DEACTIVATED');
      const issued = await issueCode(c, secret, { memberId: m.id, issuedBy: user.sub,
        revokeSessions: body.revokeSessions !== false });
      return { status: 201, body: issued };
    });
  }, A);

  // 여러 명 한 번에 등록. 행마다 savepoint: 한 행이 실패해도 나머지는 들어간다.
  // 이미 있는 전화번호는 건너뛰고 수강권도 주지 않는다(같은 목록을 다시 보내도 안전).
  const validDate = (d) => /^\d{4}-\d{2}-\d{2}$/.test(d ?? '') && !isNaN(Date.parse(d + 'T00:00:00Z'))
    && new Date(d + 'T00:00:00Z').toISOString().slice(0, 10) === d;
  route('POST', '/admin/members/import', async ({ user, body }) => {
    need(Array.isArray(body.rows) && body.rows.length >= 1 && body.rows.length <= 200);
    return tx(async (c) => {
      const results = [];
      for (const [i, raw] of body.rows.entries()) {
        const row = i + 1; const x = raw && typeof raw === 'object' ? raw : {};
        const name = String(x.name ?? '').trim(); const phone = normalizePhone(String(x.phone ?? ''));
        const count = x.count === undefined || x.count === null || x.count === '' ? null : Number(x.count);
        const bad = !name || name.length > 50 ? '이름이 비었어요'
          : phone.length < 9 || phone.length > 15 ? '전화번호 형식이 아니에요'
          : count !== null && !(Number.isInteger(count) && count > 0 && count <= 500) ? '횟수는 1~500 숫자예요'
          : count !== null && !validDate(x.expiresOn) ? '횟수가 있으면 만료일(2027-03-31)이 필요해요'
          : count === null && x.expiresOn ? '만료일만 있고 횟수가 없어요' : null;
        if (bad) { results.push({ row, status: 'invalid', reason: bad }); continue; }
        const dup = await c.query('select 1 from members where studio_id = $1 and phone = $2', [user.studio, phone]);
        if (dup.rowCount) { results.push({ row, status: 'duplicate', reason: '이미 등록된 번호예요' }); continue; }
        await c.query('savepoint imp');
        try {
          const { rows: [m] } = await c.query(`insert into members (studio_id, name, phone) values ($1, $2, $3)
                                               returning id, name, phone`, [user.studio, name, phone]);
          if (count !== null) {
            const { rows: [g] } = await c.query('select grant_pass($1, $2, $3, $4) as id',
              [m.id, String(x.passName ?? '').trim() || `${count}회권`, count, x.expiresOn]);
            await c.query(`update pass_ledger set created_by = $2 where pass_id = $1 and type = 'GRANT'`, [g.id, user.sub]);
          }
          const issued = await issueCode(c, secret, { memberId: m.id, issuedBy: user.sub, revokeSessions: false });
          await c.query('release savepoint imp');
          results.push({ row, status: 'created', member: m, link: issued.link, code: issued.code });
        } catch (e) {
          await c.query('rollback to savepoint imp');
          results.push({ row, status: 'invalid', reason: '저장하지 못했어요' });
        }
      }
      const created = results.filter((r) => r.status === 'created').length;
      return { status: 201, body: { results, created, skipped: results.length - created } };
    });
  }, A);

  route('POST', '/admin/members/:id/passes', async ({ user, params, body }) => {
    need(isUuid(params.id) && body.name?.trim() && Number.isInteger(body.count) && body.count > 0);
    need(/^\d{4}-\d{2}-\d{2}$/.test(body.expiresOn ?? ''));
    const m = await q('select 1 from members where id = $1 and studio_id = $2', [params.id, user.studio]);
    if (!m.length) throw new ApiError('NOT_FOUND');
    const [r] = await q('select grant_pass($1, $2, $3, $4) as id', [params.id, body.name.trim(), body.count, body.expiresOn]);
    await q(`update pass_ledger set created_by = $2 where pass_id = $1 and type = 'GRANT'`, [r.id, user.sub]);
    return { status: 201, body: { passId: r.id } };
  }, A);

  // 수강권이 이 관리자의 스튜디오 것인지 확인하고, 회원의 수강권 전부를 id 순으로 잠근다(예약과 같은 순서 → 교착 없음).
  const lockPass = async (c, passId, studio) => {
    const { rows: [p] } = await c.query(`select p.id, p.member_id, to_char(p.starts_on, 'YYYY-MM-DD') starts_on, to_char(p.expires_on, 'YYYY-MM-DD') expires_on
      from passes p join members m on m.id = p.member_id where p.id = $1 and m.studio_id = $2`, [passId, studio]);
    if (!p) throw new ApiError('NOT_FOUND');
    await c.query('select 1 from passes where member_id = $1 order by id for update', [p.member_id]);
    return p;
  };
  // 횟수 조정(+ 보상, − 회수). 사유는 회원의 수강권 내역에 그대로 보인다.
  route('POST', '/admin/passes/:id/adjust', async ({ user, params, body }) => {
    need(isUuid(params.id) && Number.isInteger(body.delta) && body.delta !== 0 && Math.abs(body.delta) <= 500);
    const note = String(body.note ?? '').trim(); need(note.length >= 1 && note.length <= 100);
    return tx(async (c) => {
      await lockPass(c, params.id, user.studio);
      const { rows: [b] } = await c.query('select coalesce(sum(delta), 0)::int n from pass_ledger where pass_id = $1', [params.id]);
      if (b.n + body.delta < 0) throw new ApiError('BALANCE_BELOW_ZERO');
      await c.query(`insert into pass_ledger (pass_id, type, delta, note, created_by) values ($1, 'ADJUST', $2, $3, $4)`,
        [params.id, body.delta, note, user.sub]);
      return { status: 201, body: { remaining: b.n + body.delta } };
    });
  }, A);
  // 만료일 변경. 원장에는 남지 않으므로 서버 로그에 한 줄 남긴다.
  route('PATCH', '/admin/passes/:id', async ({ user, params, body }) => {
    need(isUuid(params.id) && validDate(body.expiresOn));
    return tx(async (c) => {
      const p = await lockPass(c, params.id, user.studio);
      need(body.expiresOn >= p.starts_on);
      await c.query('update passes set expires_on = $2 where id = $1', [params.id, body.expiresOn]);
      console.log(`[audit] pass ${params.id} expires_on ${p.expires_on} -> ${body.expiresOn} by ${user.sub}`);
      return { body: { id: params.id, expiresOn: body.expiresOn } };
    });
  }, A);

  route('DELETE', '/admin/reservations/:id', async ({ user, params }) => {
    need(isUuid(params.id));
    const own = await q(`select r.member_id from reservations r join classes c on c.id = r.class_id
                         where r.id = $1 and c.studio_id = $2`, [params.id, user.studio]);
    if (!own.length) throw new ApiError('RESERVATION_NOT_FOUND');
    const [r] = await q('select * from cancel_reservation($1, $2, true)', [own[0].member_id, params.id]);
    return { body: { status: r.status, refunded: r.refunded, promotedReservationId: r.promoted_reservation } };
  }, A);

  /* ---------- 서버 ---------- */
  const server = http.createServer(async (req, res) => {
    const url = new URL(req.url, 'http://x');
    const send = (status, body) => {
      res.writeHead(status, { 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store' });
      res.end(JSON.stringify(body));
    };
    const sendRaw = (status, { type, body, headers = {} }) => {
      res.writeHead(status, { 'content-type': type, 'cache-control': 'no-store', ...headers }); res.end(body);
    };
    const t0 = performance.now();
    if (req.method === 'POST' && url.pathname === '/reservations') res.on('finish', () => latency.add(performance.now() - t0));
    try {
      const rt = routes.find((r) => r.method === req.method && r.re.test(url.pathname));
      if (!rt) {
        if (req.method === 'GET') {
          const name = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
          const file = path.normalize(path.join(PUBLIC, name));
          if (file.startsWith(PUBLIC + path.sep) && TYPES[path.extname(file)]) {
            try {
              const data = await readFile(file);
              res.writeHead(200, { 'content-type': TYPES[path.extname(file)] }); return res.end(data);
            } catch { /* 없으면 404 */ }
          }
        }
        return send(404, { code: 'NOT_FOUND', message: '찾을 수 없어요' });
      }
      let user = null;
      if (rt.auth) {
        const t = verify((req.headers.authorization || '').replace(/^Bearer /, ''), secret);
        if (!t || !isUuid(t.sub)) throw new ApiError('UNAUTHORIZED');
        const [m] = await q('select studio_id, role, token_epoch from members where id = $1 and deactivated_at is null', [t.sub]);
        if (!m || m.token_epoch !== (t.v ?? 0)) throw new ApiError('UNAUTHORIZED');
        user = { sub: t.sub, studio: m.studio_id, role: m.role };
        if (rt.admin && user.role !== 'admin') throw new ApiError('FORBIDDEN');
      }
      let body = {};
      if (req.method === 'POST' || req.method === 'PATCH') {
        let raw = ''; for await (const ch of req) { raw += ch; if (raw.length > 64e3) throw new ApiError('BAD_REQUEST'); }
        try { body = raw ? JSON.parse(raw) : {}; } catch { throw new ApiError('BAD_REQUEST'); }
        if (body === null || typeof body !== 'object') throw new ApiError('BAD_REQUEST');
      }
      const xff = String(req.headers['x-forwarded-for'] || '').split(',').map((x) => x.trim()).filter(Boolean);
      const ip = (hops && xff.length >= hops && xff[xff.length - hops])
        || req.socket.remoteAddress || '';
      const out = await rt.handler({ user, body, params: rt.re.exec(url.pathname).groups ?? {},
        query: url.searchParams, headers: req.headers, ip });
      if (out.raw) sendRaw(out.status ?? 200, out.raw); else send(out.status ?? 200, out.body);
    } catch (e) {
      const r = toResponse(e);
      if (r.status === 500) { console.error(e); alert(req.method, url.pathname, e); }
      send(r.status, r.body);
    }
  });
  return server;
}

function classDto(c) {
  return {
    id: c.id, name: c.name, instructor: c.instructor,
    startsAt: c.starts_at, endsAt: c.ends_at, capacity: c.capacity,
    confirmedCount: c.confirmed_count, cancelCutoffMinutes: c.cancel_cutoff_minutes,
    opensAt: c.opens_at ?? null, open: !c.opens_at || new Date(c.opens_at).getTime() <= Date.now(),
    ...(c.canceled_at ? { canceled: true } : {}),
    ...(c.waitlist_count != null ? { waitlistCount: c.waitlist_count } : {}),
    ...('my_status' in c ? { myStatus: c.my_status ?? null, myReservationId: c.my_reservation_id ?? null } : {}),
  };
}
