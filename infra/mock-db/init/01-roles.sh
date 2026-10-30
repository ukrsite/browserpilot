#!/bin/sh
# Mock-db role bootstrap. Runs once at volume creation (docker-entrypoint-initdb.d), as the
# bootstrap superuser, against POSTGRES_DB (mockapp). Creates ONLY mock_owner, mock_rw, mock_ro.
# mock_test is deliberately NOT created here: it exists only where alembic 0003_test_mode ran (plan D-6, TC-24.4).
# Passwords come from the environment (never literals in the repo).
set -eu
: "${MOCK_OWNER_PASSWORD:?MOCK_OWNER_PASSWORD is required}"
: "${MOCK_RW_PASSWORD:?MOCK_RW_PASSWORD is required}"
: "${MOCK_RO_PASSWORD:?MOCK_RO_PASSWORD is required}"
DB="${POSTGRES_DB:-mockapp}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$DB" \
  -v owner_pw="$MOCK_OWNER_PASSWORD" -v rw_pw="$MOCK_RW_PASSWORD" -v ro_pw="$MOCK_RO_PASSWORD" -v db="$DB" <<'SQL'
-- CREATEROLE lets the owner create mock_test in the test-mode migration only.
CREATE ROLE mock_owner LOGIN CREATEROLE PASSWORD :'owner_pw';
CREATE ROLE mock_rw    LOGIN PASSWORD :'rw_pw';
CREATE ROLE mock_ro    LOGIN PASSWORD :'ro_pw';

ALTER DATABASE :"db" OWNER TO mock_owner;
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT ON DATABASE :"db" TO mock_owner, mock_rw, mock_ro;
-- REVOKE TEMPORARY (schema doc 7): owner keeps it implicitly as database owner; rw/ro never get it.
ALTER SCHEMA public OWNER TO mock_owner;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO mock_rw;
SQL
