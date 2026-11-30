// 첫 스튜디오와 관리자 만들기:  DATABASE_URL=... node src/seed.js "서교점" "관리자이름" 01012345678
import pg from 'pg';
import { normalizePhone } from './auth.js';

const [name, adminName, phone] = process.argv.slice(2);
if (!name || !adminName || !phone || !process.env.DATABASE_URL) {
  console.error('사용법: DATABASE_URL=... node src/seed.js "스튜디오 이름" "관리자 이름" 휴대폰번호'); process.exit(1);
}
const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL });
const { rows: [s] } = await pool.query('insert into studios (name) values ($1) returning id', [name]);
await pool.query(`insert into members (studio_id, name, phone, role) values ($1, $2, $3, 'admin')`,
  [s.id, adminName, normalizePhone(phone)]);
console.log(`스튜디오 만듦. studioId = ${s.id}  (회원은 가입할 때 이 값이 필요합니다)`);
await pool.end();
