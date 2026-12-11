#!/bin/sh
# Local QA cluster used by scripts/test.sh (PostgreSQL 16.4, TCP + SCRAM).
export PGHOST=127.0.0.1
export PGPORT=55706
export PGUSER=postgres
export PGPASSWORD=maplesecret
export PGDATABASE=qa_2547
export PIC_TEST_DSN=postgresql+psycopg://postgres:maplesecret@127.0.0.1:55706/qa_2547
