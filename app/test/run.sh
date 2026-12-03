#!/usr/bin/env bash
# 임시 PostgreSQL 에 ../design/schema.sql 을 올리고 API 통합 테스트를 돌린다.
set -euo pipefail
DIR="$(cd "$(dirname "$0")/.." && pwd)"
BIN=/usr/lib/postgresql/16/bin
DATA="$(mktemp -d)"; chown postgres "$DATA"
run() { su postgres -c "$*"; }
run "$BIN/initdb -D $DATA -A trust >/dev/null"
run "$BIN/pg_ctl -D $DATA -o '-p 54330 -k /tmp' -l $DATA/log -w start >/dev/null"
trap 'run "$BIN/pg_ctl -D $DATA -m immediate stop >/dev/null" || true; rm -rf "$DATA"' EXIT
psql -h /tmp -p 54330 -U postgres -q -c "create database t" postgres
# t: 빈 DB에서 서버와 같은 경로(기준선 + 마이그레이션)로 준비
cd "$DIR" && DATABASE_URL="postgres://postgres@/t?host=/tmp&port=54330" node src/migrate.js >/dev/null
# t0: 기준선만 올리고 데이터를 넣은 "이미 운영 중인 DB" (migrate.test.js가 마이그레이션을 적용해 본다)
psql -h /tmp -p 54330 -U postgres -q -c "create database t0" postgres
cp "$DIR/../design/schema.sql" /tmp/schema_app.sql && chmod a+r /tmp/schema_app.sql
psql -h /tmp -p 54330 -U postgres -d t0 -v ON_ERROR_STOP=1 -q -f /tmp/schema_app.sql
export DATABASE_URL_T0="postgres://postgres@/t0?host=/tmp&port=54330"
DATABASE_URL="postgres://postgres@/t?host=/tmp&port=54330" node --test test/api.test.js test/extra.test.js test/auth.test.js test/classes.test.js test/history.test.js test/ops.test.js test/stats.test.js test/import.test.js test/ics.test.js test/sms.test.js test/notify.test.js test/migrate.test.js
