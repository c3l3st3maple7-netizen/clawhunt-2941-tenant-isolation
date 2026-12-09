#!/bin/sh
# QA gate for S2-IAM-002: real PostgreSQL 16 (TCP + SCRAM) + ruff + mypy + pytest,
# then an Alembic up/check/down/up round trip.
#
#   sh scripts/test.sh              # starts a local cluster, runs every gate
#   PG_SKIP_START=1 sh scripts/test.sh   # use the PostgreSQL already in DATABASE_URL
set -eu
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}

if [ "${PG_SKIP_START:-0}" != "1" ]; then
  export PG_PORT=${PG_PORT:-55433}
  export PG_DB=${PG_DB:-qa_2941}
  export PG_BASE=${PG_BASE:-$PWD/.pgdata}
  sh scripts/pg_start.sh
  trap 'sh scripts/pg_stop.sh >/dev/null 2>&1 || true' EXIT INT TERM
  URL_HOST=${PG_PORT}
else
  URL_HOST=${PG_URL_HOST:-5432}
fi

export ADMIN_DATABASE_URL=${ADMIN_DATABASE_URL:-postgresql+psycopg://postgres:poc_local_pw@127.0.0.1:${URL_HOST}/${PG_DB:-qa_2941}}
export DATABASE_URL=${DATABASE_URL:-postgresql+psycopg://app_tenant:app_tenant_pw@127.0.0.1:${URL_HOST}/${PG_DB:-qa_2941}}
export APP_DB_ROLE=${APP_DB_ROLE:-app_tenant}
export APP_DB_ROLE_PASSWORD=${APP_DB_ROLE_PASSWORD:-app_tenant_pw}
export TENANT_JWT_ISSUER=${TENANT_JWT_ISSUER:-memberspace-test}

"$PY" -m ruff check --force-exclude app tests
"$PY" -m mypy app tests
"$PY" -m pytest "$@"

"$PY" -m alembic upgrade head
"$PY" -m alembic check
"$PY" -m alembic downgrade base
"$PY" -m alembic upgrade head
echo "alembic: up/check/down/up CLEAN"
