#!/bin/sh
# One-command gate: real PostgreSQL 16 -> alembic upgrade + check -> ruff -> mypy -> pytest.
# With PIC_TEST_DSN already set (CI service container) the local cluster is not started.
set -eu
cd "$(dirname "$0")/.."
PY=${PYTHON:-python3}

cleanup() {
  [ "${STARTED:-0}" = "1" ] && sh scripts/pg_stop.sh >/dev/null 2>&1 || true
}
trap cleanup EXIT INT TERM

if [ -z "${PIC_TEST_DSN:-}" ] && [ "${PIC_USE_LOCAL_PG:-1}" = "1" ] && [ -x scripts/pg_start.sh ]; then
  sh scripts/pg_start.sh
  STARTED=1
fi

if [ -f scripts/env.sh ]; then
  . ./scripts/env.sh
fi
export DATABASE_URL="${DATABASE_URL:-${PIC_TEST_DSN:-}}"
if [ -z "$DATABASE_URL" ]; then
  echo "DATABASE_URL / PIC_TEST_DSN is not set" >&2
  exit 2
fi
export PIC_TEST_DSN="$DATABASE_URL"

echo "== alembic upgrade head"
"$PY" -m alembic upgrade head
echo "== alembic check"
"$PY" -m alembic check
echo "== ruff"
"$PY" -m ruff check app tests scripts
echo "== mypy"
"$PY" -m mypy app tests
echo "== pytest"
"$PY" -m pytest "$@"
