#!/usr/bin/env bash
# 백업 → 새 DB로 복구 → 데이터가 같은지 확인하는 연습. 사용: ./backup_drill.sh  (root 권한, 임시 PostgreSQL 사용)
set -euo pipefail
DIR="$(cd "$(dirname "$0")" && pwd)"; BIN=/usr/lib/postgresql/16/bin
DATA="$(mktemp -d)"; chown postgres "$DATA"; run() { su postgres -c "$*"; }
run "$BIN/initdb -D $DATA -A trust >/dev/null"
run "$BIN/pg_ctl -D $DATA -o '-p 54332 -k /tmp' -l $DATA/log -w start >/dev/null"
trap 'run "$BIN/pg_ctl -D $DATA -m immediate stop >/dev/null" || true; rm -rf "$DATA" /tmp/drill.dump' EXIT
P="psql -h /tmp -p 54332 -U postgres -v ON_ERROR_STOP=1 -q"
$P -c "create database prod" postgres
cp "$DIR/../design/schema.sql" "$DIR/../design/test.sql" "$DIR/consistency.sql" /tmp/ && chmod a+r /tmp/schema.sql /tmp/test.sql /tmp/consistency.sql
$P -d prod -f /tmp/schema.sql
for f in "$DIR"/../design/migrations/*.sql; do cp "$f" /tmp/mig.sql && chmod a+r /tmp/mig.sql && $P -d prod -f /tmp/mig.sql; done
$P -d prod -f /tmp/test.sql 2>&1 | grep -v NOTICE || true

echo "== 1. 백업 전 점검"; B=$($P -d prod -At -f /tmp/consistency.sql); echo "문제 ${B:-없음}"
SUM_BEFORE=$($P -d prod -At -c "select (select count(*) from reservations)||','||(select count(*) from pass_ledger)||','||(select coalesce(sum(delta),0) from pass_ledger)||','||(select count(*) from members)")
echo "== 2. 백업"; pg_dump -h /tmp -p 54332 -U postgres -Fc prod -f /tmp/drill.dump; ls -l /tmp/drill.dump | awk '{print "백업 크기", $5, "bytes"}'
echo "== 3. 새 DB로 복구"; $P -c "create database restored" postgres
START=$(date +%s.%N); pg_restore -h /tmp -p 54332 -U postgres -d restored --no-owner /tmp/drill.dump; END=$(date +%s.%N)
printf '복구 시간 %.1f초\n' "$(echo "$END - $START" | bc)"
SUM_AFTER=$($P -d restored -At -c "select (select count(*) from reservations)||','||(select count(*) from pass_ledger)||','||(select coalesce(sum(delta),0) from pass_ledger)||','||(select count(*) from members)")
echo "복구 전 $SUM_BEFORE / 복구 후 $SUM_AFTER"; [ "$SUM_BEFORE" = "$SUM_AFTER" ] || { echo "불일치!"; exit 1; }
echo "== 4. 복구한 DB에서 점검과 예약 동작 확인"
A=$($P -d restored -At -f /tmp/consistency.sql); echo "문제 ${A:-없음}"; [ -z "$A" ]
$P -d restored -At -c "select status from reserve_class((select id from members where name='A'), (select id from classes where name='다른수업'), 'drill-1')"
echo "== 5. 점검 쿼리가 문제를 실제로 잡는지(일부러 망가뜨려 확인)"
$P -d restored -c "update classes set confirmed_count = confirmed_count + 1 where name='매트'"
N=$($P -d restored -At -f /tmp/consistency.sql | wc -l); echo "탐지된 문제 ${N}건"; [ "$N" -ge 1 ]
echo "연습 완료"
