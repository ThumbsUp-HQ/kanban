#!/usr/bin/env bash
set -euo pipefail

# Hardened hermetic test PostgreSQL teardown (KAN-982).
# Removes the exact run-specific container/compose stack and private config dir
# after validating paths and walking all ancestor components for symlinks.

validate_abs_no_symlinks() {
  local path="$1"
  [[ -n "${path}" ]] || return 1
  [[ "${path}" =~ ^/[a-zA-Z0-9._/-]+$ ]] || return 1
  [[ "${path}" != *"/../"* && "${path}" != */.. && "${path}" != *"/./"* && "${path}" != *"//"* ]] || return 1
  local trimmed="${path#/}"
  local prefix=""
  local seg
  local IFS='/'
  for seg in ${trimmed}; do
    prefix="${prefix}/${seg}"
    [[ ! -L "${prefix}" ]] || return 1
  done
  return 0
}

JOB_NAME="${CI_JOB_NAME:-1}"
if [[ ! "${JOB_NAME}" =~ ^[a-z0-9-]+$ ]]; then
  echo "ERROR: Invalid CI_JOB_NAME '${JOB_NAME}': must match ^[a-z0-9-]+$" >&2
  exit 1
fi

RUN_SUFFIX=""
if [[ -n "${KB_TEST_RUN_ID:-}" ]]; then
  if [[ ! "${KB_TEST_RUN_ID}" =~ ^[a-z0-9-]+$ ]]; then
    echo "ERROR: Invalid KB_TEST_RUN_ID '${KB_TEST_RUN_ID}': must match ^[a-z0-9-]+$" >&2
    exit 1
  fi
  RUN_SUFFIX="-${KB_TEST_RUN_ID}"
elif [[ -n "${GITHUB_RUN_ID:-}" ]]; then
  RAW_SUFFIX="${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT:-1}"
  if [[ ! "${RAW_SUFFIX}" =~ ^[a-z0-9-]+$ ]]; then
    echo "ERROR: Invalid GITHUB_RUN_ID-GITHUB_RUN_ATTEMPT '${RAW_SUFFIX}'" >&2
    exit 1
  fi
  RUN_SUFFIX="-${RAW_SUFFIX}"
fi

SOCKET_DIR="${KB_TEST_PGSOCKET_DIR:-${KB_TEST_PGHOST:-}}"
if [[ -z "${SOCKET_DIR}" ]]; then
  if [[ -d "$(pwd)/.kb-pgsock" ]]; then
    SOCKET_DIR="$(pwd)/.kb-pgsock"
  else
    SOCKET_DIR="/tmp/kb-pgsock"
  fi
fi

UID_NOW="$(id -u)"
CFG_DIR=""
PG_NAME="kanban-pg-test-${JOB_NAME}${RUN_SUFFIX}"
PG_MODE=""

if validate_abs_no_symlinks "${SOCKET_DIR}" && [[ -d "${SOCKET_DIR}" ]]; then
  if [[ -f "${SOCKET_DIR}/.pg_mode" && ! -L "${SOCKET_DIR}/.pg_mode" ]]; then
    PG_MODE="$(cat "${SOCKET_DIR}/.pg_mode" 2>/dev/null || true)"
  fi
  if [[ -f "${SOCKET_DIR}/.pg_container_name" && ! -L "${SOCKET_DIR}/.pg_container_name" ]]; then
    SAVED_NAME="$(cat "${SOCKET_DIR}/.pg_container_name" 2>/dev/null || true)"
    if [[ "${SAVED_NAME}" =~ ^kanban-pg-test-[a-z0-9-]+$ ]]; then
      PG_NAME="${SAVED_NAME}"
    fi
  fi
  if [[ -f "${SOCKET_DIR}/.pg_cfg_dir" && ! -L "${SOCKET_DIR}/.pg_cfg_dir" ]]; then
    SAVED_CFG="$(cat "${SOCKET_DIR}/.pg_cfg_dir" 2>/dev/null || true)"
    if validate_abs_no_symlinks "${SAVED_CFG}" && [[ -d "${SAVED_CFG}" ]]; then
      CFG_OWNER="$(stat -c '%u' "${SAVED_CFG}" 2>/dev/null || echo -1)"
      if [[ "${CFG_OWNER}" == "${UID_NOW}" ]] || [[ "${UID_NOW}" == "0" && "${CFG_OWNER}" == "999" ]]; then
        CFG_DIR="${SAVED_CFG}"
      fi
    fi
  fi
fi

docker rm -f "${PG_NAME}" 2>/dev/null || true

if [[ -z "${CI_JOB_NAME:-}" && -z "${KB_TEST_RUN_ID:-}" ]] || [[ -n "${COMPOSE_PROJECT_NAME:-}" ]] || [[ "${PG_MODE}" == "local" ]]; then
  if [[ -n "${CFG_DIR}" ]]; then
    export KB_TEST_PG_CFG_DIR="${CFG_DIR}"
  fi
  export KB_TEST_PGSOCKET_DIR="${SOCKET_DIR}"
  docker compose -f docker-compose.test.yml down 2>/dev/null || true
fi

if [[ -n "${CFG_DIR}" ]] && validate_abs_no_symlinks "${CFG_DIR}"; then
  rm -rf "${CFG_DIR}" 2>/dev/null || true
fi
if validate_abs_no_symlinks "${SOCKET_DIR}"; then
  rm -f "${SOCKET_DIR}/.pg_cfg_dir" "${SOCKET_DIR}/.pg_container_name" "${SOCKET_DIR}/.pg_mode" 2>/dev/null || true
fi
LOCAL_SOCK_DIR="$(pwd)/.kb-pgsock"
if [[ "${SOCKET_DIR}" == "${LOCAL_SOCK_DIR}" ]] && validate_abs_no_symlinks "${LOCAL_SOCK_DIR}"; then
  rm -rf "${LOCAL_SOCK_DIR}" 2>/dev/null || true
fi
LOCAL_CFG_DIR="$(pwd)/.kb-pgcfg-${PG_NAME}"
if [[ "${PG_NAME}" =~ ^kanban-pg-test-[a-z0-9-]+$ ]] && validate_abs_no_symlinks "${LOCAL_CFG_DIR}"; then
  rm -rf "${LOCAL_CFG_DIR}" 2>/dev/null || true
fi
