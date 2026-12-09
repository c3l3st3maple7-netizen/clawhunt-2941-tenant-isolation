#!/bin/sh
# Stop the local test cluster started by scripts/pg_start.sh.
set -eu
cd "$(dirname "$0")/.."

BASE=${PG_BASE:-$PWD/.pgdata}
if [ -z "${PG_BIN:-}" ]; then
  if command -v pg_config >/dev/null 2>&1; then
    PG_BIN=$(pg_config --bindir)
  else
    PG_BIN=pg_ctl/bin-unknown
  fi
fi
"$PG_BIN/pg_ctl" -D "$BASE/data" -m fast -w stop >/dev/null 2>&1 || true
