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
cp "$DIR/../design/schema.sql" /tmp/schema_app.sql && chmod a+r /tmp/schema_app.sql
psql -h /tmp -p 54330 -U postgres -d t -v ON_ERROR_STOP=1 -q -f /tmp/schema_app.sql
cd "$DIR" && DATABASE_URL="postgres://postgres@/t?host=/tmp&port=54330" node --test test/api.test.js test/extra.test.js test/auth.test.js test/classes.test.js test/history.test.js test/ops.test.js
