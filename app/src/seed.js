// 첫 스튜디오와 관리자 만들기. 관리자 첫 로그인용 인증번호도 출력한다.
//   DATABASE_URL=... SECRET=... node src/seed.js "서교점" "관리자이름" 01012345678
import pg from 'pg';
import { normalizePhone } from './auth.js';
import { issueCode } from './codes.js';

const [name, adminName, phone] = process.argv.slice(2);
const { DATABASE_URL, SECRET } = process.env;
if (!name || !adminName || !phone || !DATABASE_URL || !SECRET) {
  console.error('사용법: DATABASE_URL=... SECRET=(서버와 같은 값) node src/seed.js "스튜디오 이름" "관리자 이름" 휴대폰번호'); process.exit(1);
}
const pool = new pg.Pool({ connectionString: DATABASE_URL });
const c = await pool.connect();
try {
  await c.query('begin');
  const { rows: [s] } = await c.query('insert into studios (name) values ($1) returning id', [name]);
  const { rows: [m] } = await c.query(`insert into members (studio_id, name, phone, role) values ($1, $2, $3, 'admin') returning id`,
    [s.id, adminName, normalizePhone(phone)]);
  const { code, expiresAt, link } = await issueCode(c, SECRET, { memberId: m.id, revokeSessions: false });
  await c.query('commit');
  console.log(`스튜디오 만듦. studioId = ${s.id}`);
  console.log(`관리자 첫 로그인 인증번호: ${code}  (${new Date(expiresAt).toLocaleString('ko-KR')}까지, 한 번만 사용)`);
  console.log(`개인 링크: ${process.env.PUBLIC_URL ?? ''}${link}  (30일, 여러 번 사용 가능)`);
} catch (e) { await c.query('rollback'); throw e; }
finally { c.release(); await pool.end(); }
