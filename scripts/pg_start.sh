#!/bin/sh
# Start a local PostgreSQL 16 cluster on TCP 127.0.0.1 for the test suite.
#
#   PG_PORT   (default 55433)   port to listen on
#   PG_DB     (default qa_2941) database to create
#   PG_BASE   (default .pgdata) data/log directory inside the repository
#   PG_TEMPLATE                 optional pre-initialised cluster to copy when
#                               `initdb` cannot run in this container (no passwd entry)
#
# In CI the workflow provides a postgres service, so scripts/test.sh skips this
# script entirely (PG_SKIP_START=1).
set -eu
cd "$(dirname "$0")/.."

BASE=${PG_BASE:-$PWD/.pgdata}
PORT=${PG_PORT:-55433}
DB=${PG_DB:-qa_2941}
DB_USER=${PG_USER:-postgres}
PASS=${PG_PASSWORD:-poc_local_pw}

if [ -z "${PG_BIN:-}" ]; then
  if command -v pg_config >/dev/null 2>&1; then
    PG_BIN=$(pg_config --bindir)
    PG_LIB=$(pg_config --libdir)
  else
    PG_BIN=pg_ctl/bin-unknown
    PG_LIB=
  fi
fi

if ! "$PG_BIN/pg_ctl" -D "$BASE/data" status >/dev/null 2>&1; then
  mkdir -p "$BASE"
  if [ ! -s "$BASE/data/PG_VERSION" ]; then
    rm -rf "$BASE/data"
    if ! "$PG_BIN/initdb" -D "$BASE/data" -U "$DB_USER" --auth=trust >"$BASE/initdb.log" 2>&1; then
      if [ -n "${PG_TEMPLATE:-}" ] && [ -d "$PG_TEMPLATE" ]; then
        echo "postgres: initdb unavailable ($(tail -1 "$BASE/initdb.log")), copying $PG_TEMPLATE"
        cp -a "$PG_TEMPLATE" "$BASE/data"
      else
        cat "$BASE/initdb.log" >&2
        echo "postgres: initdb failed; set PG_TEMPLATE to a pre-initialised cluster" >&2
        exit 1
      fi
    fi
    chmod 700 "$BASE/data"
  fi
  rm -f "$BASE/data/postmaster.pid"
  mkdir -p "$BASE/sock"
  cat > "$BASE/data/pg_hba.conf" <<'HBA'
local   all             all                                     trust
host    all             all             127.0.0.1/32            scram-sha-256
host    all             all             ::1/128                 scram-sha-256
HBA
  "$PG_BIN/pg_ctl" -D "$BASE/data" -o "-p $PORT -k $BASE/sock -c listen_addresses=127.0.0.1 \
    -c fsync=off -c max_connections=100 -c password_encryption=scram-sha-256" \
    -l "$BASE/server.log" -w -t 60 start >/dev/null
fi

# Bootstrap over the local trust socket, then switch the role password to SCRAM.
python3 - "$BASE/sock" "$PORT" "$DB_USER" "$PASS" "$DB" <<'PY'
import sys

import psycopg

sock, port, user, password, db = sys.argv[1:6]
with psycopg.connect(host=sock, port=port, user=user, dbname="postgres", autocommit=True) as conn:
    conn.execute(f'ALTER ROLE "{user}" WITH PASSWORD %s', (password,))
    exists = conn.execute("select 1 from pg_database where datname = %s", (db,)).fetchone()
    if not exists:
        conn.execute(f'CREATE DATABASE "{db}" OWNER "{user}"')
PY

python3 - "$PORT" "$DB_USER" "$PASS" "$DB" <<'PY'
import sys

import psycopg

port, user, password, db = sys.argv[1:5]
with psycopg.connect(host="127.0.0.1", port=port, user=user, password=password, dbname=db) as conn:
    print("postgres:", conn.execute("select version()").fetchone()[0])
PY
