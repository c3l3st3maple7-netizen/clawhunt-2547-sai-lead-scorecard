#!/bin/sh
# CI entry point: the PostgreSQL service container DSN is already in DATABASE_URL.
set -eu
cd "$(dirname "$0")/.."
export PIC_TEST_DSN="${PIC_TEST_DSN:-$DATABASE_URL}"
sh scripts/test.sh "$@"
