// 관리자 등 화면에서 발급할 수 없는 계정의 인증번호를 운영자가 서버에서 직접 발급한다.
//   DATABASE_URL=... SECRET=... node src/issue-code.js 01012345678 [studioId]
// 기존 로그인은 끊긴다(폰 분실 대비).
import pg from 'pg';
import { normalizePhone } from './auth.js';
import { issueCode } from './codes.js';

const [phone, studioId] = process.argv.slice(2);
const { DATABASE_URL, SECRET } = process.env;
if (!phone || !DATABASE_URL || !SECRET) {
  console.error('사용법: DATABASE_URL=... SECRET=(서버와 같은 값) node src/issue-code.js 휴대폰번호 [studioId]'); process.exit(1);
}
const pool = new pg.Pool({ connectionString: DATABASE_URL });
const { rows } = await pool.query(
  `select m.id, m.name, s.name as studio from members m join studios s on s.id = m.studio_id
   where m.phone = $1 and ($2::uuid is null or m.studio_id = $2::uuid)`, [normalizePhone(phone), studioId ?? null]);
if (rows.length !== 1) {
  console.error(rows.length ? `이 번호가 여러 스튜디오에 있습니다. studioId 를 붙여 주세요: ${rows.map((r) => r.studio).join(', ')}` : '그 번호의 회원이 없습니다.');
  await pool.end(); process.exit(1);
}
const c = await pool.connect();
try {
  await c.query('begin');
  const { code, expiresAt, link } = await issueCode(c, SECRET, { memberId: rows[0].id, revokeSessions: true });
  await c.query('commit');
  console.log(`${rows[0].studio} ${rows[0].name}: ${code}  (${new Date(expiresAt).toLocaleString('ko-KR')}까지, 한 번만 사용)`);
  console.log(`개인 링크: ${process.env.PUBLIC_URL ?? ''}${link}  (30일, 여러 번 사용 가능)`);
} catch (e) { await c.query('rollback'); throw e; }
finally { c.release(); await pool.end(); }
