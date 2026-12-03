// 이미 운영 중인 DB(기준선 + 데이터)에 마이그레이션을 적용해도 데이터가 그대로이고, 다시 돌려도 변화가 없다
import { test, after } from 'node:test';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import pg from 'pg';
import { ensureSchema } from '../src/migrate.js';

const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL_T0, max: 3 });
after(() => pool.end());

test('기준선 DB에 마이그레이션 적용: 기존 예약 유지, 두 번째는 무변경, 점검 0행', async () => {
  const { rows: [s] } = await pool.query(`insert into studios (name) values ('기존점') returning id`);
  const { rows: [m] } = await pool.query(`insert into members (studio_id, name, phone) values ($1, '기존회원', '01055550001') returning id`, [s.id]);
  const { rows: [c] } = await pool.query(`insert into classes (studio_id, name, instructor, starts_at, ends_at, capacity)
    values ($1, '기존수업', '강사', now() + interval '2 day', now() + interval '2 day 1 hour', 3) returning id`, [s.id]);
  await pool.query(`select grant_pass($1, '10회권', 10, current_date + 90)`, [m.id]);
  const { rows: [r] } = await pool.query(`select * from reserve_class($1, $2, 'mig-1')`, [m.id, c.id]);
  const files = (await readdir(new URL('../../design/migrations/', import.meta.url))).filter((f) => /^\d{3}_.*\.sql$/.test(f));
  const first = await ensureSchema(pool, () => {});
  assert.equal(first.length, files.length);
  assert.deepEqual(await ensureSchema(pool, () => {}), [], '두 번째 실행은 무변경');
  const { rows: [n] } = await pool.query('select count(*)::int n from schema_migrations');
  assert.equal(n.n, files.length);
  const { rows: [after1] } = await pool.query('select status from reservations where id = $1', [r.reservation_id]);
  assert.equal(after1.status, 'CONFIRMED');
  const problems = await pool.query(await readFile(new URL('../../ops/consistency.sql', import.meta.url), 'utf8'));
  assert.equal(problems.rows.length, 0);
});
