#!/bin/bash
# EXPLAIN ANALYZE MERGE must not count a row that a BEFORE trigger suppressed.
bin=$1/bin work=$2 port=$3
"$bin/initdb" -D "$work/d" -A trust -N >/dev/null || exit 2
"$bin/pg_ctl" -D "$work/d" -w -l "$work/log" -o "-p $port -c listen_addresses='' -c unix_socket_directories=$work" start >/dev/null || exit 2
out=$("$bin/psql" -X -At -v ON_ERROR_STOP=1 -h "$work" -p "$port" postgres 2>&1 <<'SQL'
CREATE TABLE t (a int);
CREATE FUNCTION f() RETURNS trigger LANGUAGE plpgsql AS 'BEGIN RETURN NULL; END';
CREATE TRIGGER tr BEFORE INSERT ON t FOR EACH ROW EXECUTE FUNCTION f();
EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF, SUMMARY OFF, BUFFERS OFF)
MERGE INTO t USING (VALUES (1), (2)) s(a) ON t.a = s.a WHEN NOT MATCHED THEN INSERT VALUES (s.a);
SQL
); rc=$?
"$bin/pg_ctl" -D "$work/d" -m immediate stop >/dev/null
echo "$out"
[ $rc = 0 ] || exit 2
echo "$out" | grep -q 'Merge on t' || exit 2
echo "$out" | grep -q 'inserted=' && { echo "saw inserted=, expected skipped only"; exit 1; }
exit 0
