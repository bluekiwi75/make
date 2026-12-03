// 로그인 인증번호와 개인 링크의 발급·확인. 서버와 CLI(issue-code.js, seed.js)가 같이 쓴다.
//  - 6자리 번호: 대면 등록용. 7일, 한 번만.
//  - 개인 링크: 카톡으로 보내는 링크(/#p=전화&t=토큰). 30일, 기간 안에 여러 번. 재발급하면 무효.
import { createHmac, randomBytes, randomInt, timingSafeEqual } from 'node:crypto';

export const CODE_TTL_HOURS = 24 * 7;
export const LINK_TTL_DAYS = 30;
export const MAX_FAILED = 5;

export const hashCode = (secret, memberId, code) =>
  createHmac('sha256', secret).update(`${memberId}:${code}`).digest('hex');

export const linkPath = (phone, token, role = 'member') => `${role === 'admin' ? '/admin.html' : '/'}#p=${encodeURIComponent(phone)}&t=${token}`;

// client: 트랜잭션 안의 pg 클라이언트. 이전 번호·링크를 폐기하고 새로 만든다. 평문은 반환값으로만 나간다.
// kinds: 발급할 종류. 기본은 번호+링크(관리자 발급). 문자 로그인은 ['code']만(링크는 그대로 둔다).
// ttlHours: 번호 유효 시간(기본 CODE_TTL_HOURS).
export async function issueCode(client, secret, { memberId, issuedBy = null, channel = 'admin', revokeSessions = true,
  kinds = ['code', 'link'], ttlHours = CODE_TTL_HOURS }) {
  await client.query(`update login_codes set revoked_at = now()
                      where member_id = $1 and used_at is null and revoked_at is null and kind = any($2)`, [memberId, kinds]);
  if (revokeSessions) await client.query('update members set token_epoch = token_epoch + 1 where id = $1', [memberId]);
  const out = {};
  if (kinds.includes('code')) {
    const code = String(randomInt(0, 1_000_000)).padStart(6, '0');
    const { rows: [r] } = await client.query(
      `insert into login_codes (member_id, code_hash, channel, issued_by, kind, expires_at)
       values ($1, $2, $3, $4, 'code', now() + make_interval(mins => $5)) returning expires_at`,
      [memberId, hashCode(secret, memberId, code), channel, issuedBy, Math.round(ttlHours * 60)]);
    Object.assign(out, { code, expiresAt: r.expires_at });
  }
  if (kinds.includes('link')) {
    const token = randomBytes(24).toString('base64url');   // 32자
    const { rows: [l] } = await client.query(
      `insert into login_codes (member_id, code_hash, channel, issued_by, kind, expires_at)
       values ($1, $2, $3, $4, 'link', now() + make_interval(days => $5)) returning expires_at`,
      [memberId, hashCode(secret, memberId, token), channel, issuedBy, LINK_TTL_DAYS]);
    const { rows: [m] } = await client.query('select phone, role from members where id = $1', [memberId]);
    Object.assign(out, { link: linkPath(m.phone, token, m.role), linkExpiresAt: l.expires_at });
  }
  return out;
}

// 전화번호와 번호(또는 링크 토큰)로 회원을 찾는다. 맞으면 회원 행, 틀리면 null.
// 번호는 맞으면 소진, 링크는 소진하지 않는다. 틀린 시도는 같은 종류에만 센다(번호를 틀려도 링크는 살아 있음).
// 같은 번호가 여러 스튜디오에 있으면 맞는 쪽 회원으로 로그인된다.
export async function verifyCode(pool, secret, { phone, code }) {
  const kind = /^\d{6}$/.test(code ?? '') ? 'code' : /^[A-Za-z0-9_-]{32}$/.test(code ?? '') ? 'link' : null;
  if (!kind) return null;
  const client = await pool.connect();
  try {
    await client.query('begin');
    const { rows } = await client.query(
      `select lc.id, lc.member_id, lc.code_hash, lc.failed_attempts
       from login_codes lc join members m on m.id = lc.member_id
       where m.phone = $1 and m.deactivated_at is null and lc.kind = $2 and lc.used_at is null and lc.revoked_at is null and lc.expires_at > now()
       order by lc.id for update of lc`, [phone, kind]);
    let hit = null;
    for (const r of rows) {
      const want = Buffer.from(r.code_hash, 'hex');
      const got = Buffer.from(hashCode(secret, r.member_id, code), 'hex');
      if (want.length === got.length && timingSafeEqual(want, got)) { hit = r; break; }
    }
    if (hit) {
      if (kind === 'code') {
        const used = await client.query('update login_codes set used_at = now() where id = $1 and used_at is null returning id', [hit.id]);
        if (!used.rowCount) { await client.query('rollback'); return null; }
      }
      const { rows: [m] } = await client.query(
        `update members set last_login_at = now() where id = $1
         returning id, studio_id, role, name, token_epoch`, [hit.member_id]);
      await client.query('commit');
      return m;
    }
    for (const r of rows) {
      await client.query(`update login_codes set failed_attempts = failed_attempts + 1,
                            revoked_at = case when failed_attempts + 1 >= $2 then now() end
                          where id = $1`, [r.id, MAX_FAILED]);
    }
    await client.query('commit');
    return null;
  } catch (e) { await client.query('rollback').catch(() => {}); throw e; }
  finally { client.release(); }
}
