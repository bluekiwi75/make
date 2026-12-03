// DB 준비: 빈 DB면 기준선(design/schema.sql)을 올리고, design/migrations/*.sql 중 아직 안 한 것을 이름순으로 적용한다.
// 서버가 켜질 때 자동 실행(index.js). 직접 실행: DATABASE_URL=... node src/migrate.js
// 실패하면 그 파일은 되돌리고 예외를 던진다(서버가 뜨지 않고 이전 배포가 유지된다).
import pg from 'pg';
import { readFile, readdir } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const DESIGN = path.join(path.dirname(fileURLToPath(import.meta.url)), '..', '..', 'design');

export async function ensureSchema(pool, log = console.log) {
  const c = await pool.connect();
  try {
    await c.query('select pg_advisory_lock(7310001)');
    const { rows: [r] } = await c.query(`select to_regclass('public.studios') is not null as ok`);
    if (!r.ok) { await c.query(await readFile(path.join(DESIGN, 'schema.sql'), 'utf8')); log('빈 DB여서 기준 스키마를 만들었습니다.'); }
    await c.query(`create table if not exists schema_migrations (name text primary key, applied_at timestamptz not null default now())`);
    const done = new Set((await c.query('select name from schema_migrations')).rows.map((x) => x.name));
    const files = (await readdir(path.join(DESIGN, 'migrations'))).filter((f) => /^\d{3}_.*\.sql$/.test(f)).sort();
    const applied = [];
    for (const f of files) {
      if (done.has(f)) continue;
      try {
        await c.query('begin');
        await c.query(await readFile(path.join(DESIGN, 'migrations', f), 'utf8'));
        await c.query('insert into schema_migrations (name) values ($1)', [f]);
        await c.query('commit');
      } catch (e) { await c.query('rollback').catch(() => {}); e.message = `마이그레이션 ${f} 실패: ${e.message}`; throw e; }
      applied.push(f); log(`마이그레이션 적용: ${f}`);
    }
    return applied;
  } finally { await c.query('select pg_advisory_unlock(7310001)').catch(() => {}); c.release(); }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const pool = new pg.Pool({ connectionString: process.env.DATABASE_URL });
  try { await ensureSchema(pool); } finally { await pool.end(); }
}
