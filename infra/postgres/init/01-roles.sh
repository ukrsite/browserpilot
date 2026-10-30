#!/bin/sh
# BrowserPilot role bootstrap (DB schema 1.1, 8.1). Runs once, at data-volume creation, by the
# postgres image entrypoint as the bootstrap superuser. Init .sql files cannot read the environment,
# so this is a shell script: passwords arrive as environment variables of the `postgres` service and
# are handed to psql with -v (quoted by psql's :'var' interpolation, never spliced into the shell).
#   POSTGRES_BP_OWNER_PASSWORD, POSTGRES_BP_API_PASSWORD,
#   POSTGRES_BP_ORCH_PASSWORD, POSTGRES_BP_VERIFIER_PASSWORD   (all required)
# bp_verify_definer is NOLOGIN and owns only verifier_complete (set by migration 0002).
set -eu

for v in POSTGRES_BP_OWNER_PASSWORD POSTGRES_BP_API_PASSWORD POSTGRES_BP_ORCH_PASSWORD POSTGRES_BP_VERIFIER_PASSWORD; do
  eval "val=\${$v:-}"
  if [ -z "$val" ]; then
    echo "01-roles.sh: required environment variable $v is not set" >&2
    exit 1
  fi
done

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v owner_pw="$POSTGRES_BP_OWNER_PASSWORD" \
  -v api_pw="$POSTGRES_BP_API_PASSWORD" \
  -v orch_pw="$POSTGRES_BP_ORCH_PASSWORD" \
  -v verifier_pw="$POSTGRES_BP_VERIFIER_PASSWORD" <<'SQL'
-- Superuser-free roles: no SUPERUSER, CREATEDB, CREATEROLE, REPLICATION, BYPASSRLS.
CREATE ROLE bp_owner LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'owner_pw';
CREATE ROLE bp_verify_definer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE ROLE bp_api      LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'api_pw';
CREATE ROLE bp_orch     LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'orch_pw';
CREATE ROLE bp_verifier LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'verifier_pw';

-- bp_owner owns the database (and may therefore create objects in schema public, which in PG16 is
-- owned by pg_database_owner) and every table/function the migrations create.
SELECT format('ALTER DATABASE %I OWNER TO bp_owner', current_database()) \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database()) \gexec
SELECT format('GRANT CONNECT ON DATABASE %I TO bp_api, bp_orch, bp_verifier', current_database()) \gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO bp_api, bp_orch, bp_verifier, bp_verify_definer;

-- Lets migration 0002 hand verifier_complete to bp_verify_definer. ALTER FUNCTION ... OWNER TO needs SET
-- rights on the new owner, so 0002 grants itself SET for the duration of that statement and revokes it
-- again. Here bp_owner gets ADMIN OPTION only (INHERIT FALSE, SET FALSE): it cannot act as the definer
-- role and does not inherit its privileges. (tasks_guard keys on current_user = 'bp_verify_definer'.)
GRANT bp_verify_definer TO bp_owner WITH ADMIN OPTION, INHERIT FALSE, SET FALSE;
SQL
