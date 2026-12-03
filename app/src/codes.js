// 로그인 인증번호 발급과 확인. 서버와 CLI(issue-code.js, seed.js)가 같이 쓴다.
import { createHmac, randomInt, timingSafeEqual } from 'node:crypto';

export const CODE_TTL_HOURS = 24;
export const MAX_FAILED = 5;

export const hashCode = (secret, memberId, code) =>
  createHmac('sha256', secret).update(`${memberId}:${code}`).digest('hex');

// client: 트랜잭션 안의 pg 클라이언트. 이전 코드를 폐기하고 새 코드를 만든다. 평문 코드는 반환값으로만 나간다.
export async function issueCode(client, secret, { memberId, issuedBy = null, channel = 'admin', revokeSessions = true }) {
  const code = String(randomInt(0, 1_000_000)).padStart(6, '0');
  await client.query(`update login_codes set revoked_at = now()
                      where member_id = $1 and used_at is null and revoked_at is null`, [memberId]);
  if (revokeSessions) await client.query('update members set token_epoch = token_epoch + 1 where id = $1', [memberId]);
  const { rows: [r] } = await client.query(
    `insert into login_codes (member_id, code_hash, channel, issued_by, expires_at)
     values ($1, $2, $3, $4, now() + make_interval(hours => $5)) returning expires_at`,
    [memberId, hashCode(secret, memberId, code), channel, issuedBy, CODE_TTL_HOURS]);
  return { code, expiresAt: r.expires_at };
}

// 전화번호와 코드로 회원을 찾는다. 맞으면 코드를 소진하고 회원 행을 돌려준다. 틀리면 null.
// 같은 번호가 여러 스튜디오에 있으면 코드가 맞는 쪽 회원으로 로그인된다.
export async function verifyCode(pool, secret, { phone, code }) {
  if (!/^\d{6}$/.test(code ?? '')) return null;
  const client = await pool.connect();
  try {
    await client.query('begin');
    const { rows } = await client.query(
      `select lc.id, lc.member_id, lc.code_hash, lc.failed_attempts
       from login_codes lc join members m on m.id = lc.member_id
       where m.phone = $1 and lc.used_at is null and lc.revoked_at is null and lc.expires_at > now()
       order by lc.id for update of lc`, [phone]);
    let hit = null;
    for (const r of rows) {
      const want = Buffer.from(r.code_hash, 'hex');
      const got = Buffer.from(hashCode(secret, r.member_id, code), 'hex');
      if (want.length === got.length && timingSafeEqual(want, got)) { hit = r; break; }
    }
    if (hit) {
      const used = await client.query('update login_codes set used_at = now() where id = $1 and used_at is null returning id', [hit.id]);
      if (!used.rowCount) { await client.query('rollback'); return null; }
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
