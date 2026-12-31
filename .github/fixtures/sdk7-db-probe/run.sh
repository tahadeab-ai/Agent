#!/usr/bin/env bash
set -euo pipefail
umask 077
test "$#" -eq 2
project="$(realpath "$1")"
test_file="$(realpath "$2")"
test "${project##*/}" = project
test -f "$project/drizzle/0000_wakeful_famine.sql"
test "$(id -u)" != 0
test "$(ip -o link show | wc -l)" = 1
ip -o link show | grep -q '^[0-9]\+: lo:'
test -z "${POSTGRES_URL:-}${DATABASE_URL:-}${AUTH_SECRET:-}${CRON_SECRET:-}${TELEGRAM_BOT_TOKEN:-}${TELEGRAM_WEBHOOK_SECRET:-}${OPENAI_API_KEY:-}${ANTHROPIC_API_KEY:-}${COMPOSIO_API_KEY:-}${AI_GATEWAY_API_KEY:-}"
pgbin=
for major in 16 17 18; do
  candidate="/usr/lib/postgresql/$major/bin"
  if test -x "$candidate/initdb" && test -x "$candidate/pg_ctl" && test -x "$candidate/psql" && test -x "$candidate/postgres"; then
    pgbin="$candidate"
    break
  fi
done
test -n "$pgbin" # Fail closed: never install or use an existing service/remote DB.
for b in initdb pg_ctl psql postgres; do
  test "$(stat -Lc %u "$pgbin/$b")" = 0
  test ! -w "$pgbin/$b"
done
"$pgbin/postgres" --version
work="$(mktemp -d "$HOME/agent-pg-fixture.XXXXXX")"
mkdir -m 700 "$work/socket"
cleanup() {
  rc=$?
  trap - EXIT
  if test -f "$work/data/postmaster.pid"; then
    "$pgbin/pg_ctl" -D "$work/data" -m immediate -w -t 10 stop >/dev/null 2>&1 || rc=1
  fi
  # Private disposable cluster; no logs or DB files are uploaded.
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
"$pgbin/initdb" --no-locale --encoding=UTF8 --auth-local=trust --auth-host=scram-sha-256   --username=fixture_owner --pgdata="$work/data" >/dev/null
cat > "$work/data/pg_hba.conf" <<'HBA'
local all fixture_owner trust
local all all reject
host agent_fixture fixture_app 127.0.0.1/32 scram-sha-256
host all all 127.0.0.1/32 reject
HBA
password="$(openssl rand -hex 16)"
[[ "$password" =~ ^[0-9a-f]{32}$ ]]
"$pgbin/pg_ctl" -D "$work/data" -l "$work/pg.log" -w -t 15 start -o "-h 127.0.0.1 -p 55432 -k $work/socket -c max_connections=24 -c statement_timeout=15000 -c idle_in_transaction_session_timeout=15000" >/dev/null
psql=("$pgbin/psql" -X -v ON_ERROR_STOP=1 -h "$work/socket" -p 55432 -U fixture_owner)
"${psql[@]}" -d postgres -v fixture_pwd="$password" <<'SQL'
CREATE DATABASE agent_fixture;
CREATE ROLE fixture_app LOGIN PASSWORD :'fixture_pwd' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE fixture_app SET statement_timeout='8s';
ALTER ROLE fixture_app SET idle_in_transaction_session_timeout='8s';
REVOKE ALL ON DATABASE agent_fixture FROM PUBLIC;
GRANT CONNECT ON DATABASE agent_fixture TO fixture_app;
SQL
# Exact historical schema from overlay-verified base, only in this fresh test cluster.
"${psql[@]}" -d agent_fixture -f "$project/drizzle/0000_wakeful_famine.sql" >/dev/null
"${psql[@]}" -d agent_fixture <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO fixture_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON users, telegram_turns, cron_jobs TO fixture_app;
SQL
export FIXTURE_PROJECT="$project" FIXTURE_DB_PASSWORD="$password" FIXTURE_PG_SOCKET="$work/socket"
unset password
# The only DB connection string introduced is synthetic loopback in the fresh isolated namespace.
# Tests check production queries.ts through a TypeScript transpile loader; no source rewrite.
node --test --test-force-exit --test-timeout=90000 "$test_file"
