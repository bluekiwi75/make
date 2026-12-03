#!/usr/bin/env bash
# 임시 PostgreSQL을 띄워 schema.sql 과 예약 로직을 검증한다. 사용: ./run_test.sh
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"
BIN=/usr/lib/postgresql/16/bin
DATA="$(mktemp -d)"; chown postgres "$DATA"
run() { su postgres -c "$*"; }
run "$BIN/initdb -D $DATA -A trust >/dev/null"
run "$BIN/pg_ctl -D $DATA -o '-p 54329 -k /tmp' -l $DATA/log -w start >/dev/null"
trap 'run "$BIN/pg_ctl -D $DATA -m immediate stop >/dev/null" || true; rm -rf "$DATA"' EXIT
P="psql -h /tmp -p 54329 -U postgres -v ON_ERROR_STOP=1 -q"
$P -c "create database t" postgres
cp "$DIR/schema.sql" "$DIR/test.sql" /tmp/ && chmod a+r /tmp/schema.sql /tmp/test.sql
$P -d t -f /tmp/schema.sql
for f in "$DIR"/migrations/*.sql; do [ -e "$f" ] || continue; cp "$f" /tmp/mig.sql && chmod a+r /tmp/mig.sql && $P -d t -f /tmp/mig.sql; done
$P -d t -f /tmp/test.sql
# 동시성: 정원 3명 수업에 회원 30명이 동시에 예약
CLASS=$($P -d t -At -c "select id from classes where name='동시성'")
for m in $($P -d t -At -c "select id from members where name like 'c%'"); do
  psql -h /tmp -p 54329 -U postgres -d t -q -At -c "select status from reserve_class('$m','$CLASS')" >/dev/null 2>&1 &
done
wait
$P -d t -c "select count(*) filter (where status='CONFIRMED') as confirmed, count(*) filter (where status='WAITLISTED') as waitlisted, (select confirmed_count from classes where id='$CLASS') as counter, (select capacity from classes where id='$CLASS') as capacity from reservations where class_id='$CLASS'"
