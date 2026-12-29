#!/usr/bin/env bash
set -euo pipefail

# Provision least-privilege PostgreSQL roles for multi-container Compose stacks
# (SEC-INFRA-008): kanban_app and kanban_relay are strictly NOSUPERUSER NOBYPASSRLS
# so FORCE RLS holds unconditionally across all application and outbox-relay queries.

APP_PW_FILE="${KANBAN_DB_PASSWORD_FILE:-/run/secrets/kanban_app_password}"
MIGRATOR_PW_FILE="${KANBAN_MIGRATOR_PASSWORD_FILE:-/run/secrets/kanban_migrator_password}"
RELAY_PW_FILE="${KANBAN_RELAY_PASSWORD_FILE:-/run/secrets/kanban_relay_password}"
AGENT_RT_PW_FILE="${KANBAN_AGENT_RUNTIME_PASSWORD_FILE:-/run/secrets/kanban_agent_runtime_password}"

if [ ! -r "${APP_PW_FILE}" ]; then
  echo "init-db-roles.sh: missing readable secret file ${APP_PW_FILE}" >&2
  exit 1
fi
if [ ! -r "${MIGRATOR_PW_FILE}" ]; then
  echo "init-db-roles.sh: missing readable secret file ${MIGRATOR_PW_FILE}" >&2
  exit 1
fi
if [ ! -r "${RELAY_PW_FILE}" ]; then
  echo "init-db-roles.sh: missing readable secret file ${RELAY_PW_FILE}" >&2
  exit 1
fi
if [ ! -r "${AGENT_RT_PW_FILE}" ]; then
  echo "init-db-roles.sh: missing readable secret file ${AGENT_RT_PW_FILE}" >&2
  exit 1
fi

APP_PW="$(tr -d '\r\n' < "${APP_PW_FILE}")"
MIGRATOR_PW="$(tr -d '\r\n' < "${MIGRATOR_PW_FILE}")"
RELAY_PW="$(tr -d '\r\n' < "${RELAY_PW_FILE}")"
AGENT_RT_PW="$(tr -d '\r\n' < "${AGENT_RT_PW_FILE}")"
if [ -z "${APP_PW}" ] || [ -z "${MIGRATOR_PW}" ] || [ -z "${RELAY_PW}" ] || [ -z "${AGENT_RT_PW}" ]; then
  echo "init-db-roles.sh: role password secret files must not be empty" >&2
  exit 1
fi

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB}" \
  -v app_pw="${APP_PW}" \
  -v migrator_pw="${MIGRATOR_PW}" \
  -v relay_pw="${RELAY_PW}" \
  -v agent_rt_pw="${AGENT_RT_PW}" <<'EOSQL'
-- Keep role passwords out of the server log and force SCRAM verifiers.
SET log_statement = 'none';
SET password_encryption = 'scram-sha-256';

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS ltree;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS vector;

DO $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_migrator') THEN
    CREATE ROLE kanban_migrator LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_app') THEN
    CREATE ROLE kanban_app LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_relay') THEN
    CREATE ROLE kanban_relay LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime') THEN
    CREATE ROLE kanban_agent_runtime LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_rls_reader') THEN
    CREATE ROLE app_rls_reader LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kb_infra_owner') THEN
    CREATE ROLE kb_infra_owner NOLOGIN NOINHERIT NOBYPASSRLS;
  END IF;
END $$;

ALTER ROLE kanban_migrator NOSUPERUSER NOCREATEDB CREATEROLE NOREPLICATION BYPASSRLS PASSWORD :'migrator_pw';
ALTER ROLE kanban_app      NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'app_pw';
ALTER ROLE kanban_relay    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'relay_pw';
ALTER ROLE kanban_agent_runtime NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT PASSWORD :'agent_rt_pw';
ALTER ROLE kanban_agent_runtime SET default_transaction_read_only = on;
ALTER ROLE app_rls_reader  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE app_rls_reader  SET default_transaction_read_only = on;
ALTER ROLE kb_infra_owner  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

GRANT kb_infra_owner TO kanban_migrator;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO kanban_migrator WITH GRANT OPTION;
GRANT USAGE, CREATE ON SCHEMA public TO kb_infra_owner;
GRANT USAGE ON SCHEMA public TO kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

DO $$
BEGIN
  EXECUTE format('GRANT CREATE, TEMPORARY ON DATABASE %I TO kanban_migrator', current_database());
  EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO kanban_app', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO kanban_relay, app_rls_reader, kanban_agent_runtime', current_database());
END $$;
EOSQL
