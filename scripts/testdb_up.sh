#!/usr/bin/env bash
set -euo pipefail

# Hardened hermetic test PostgreSQL launcher (KAN-982).
# - Strictly validates CI_JOB_NAME, run suffix, and socket directory paths.
# - Uses mode 0700 socket directory owned by invoking UID:GID (never 0777).
# - Runs PG16 non-root with --cap-drop=ALL, no-new-privileges, resource limits.
# - Replaces POSTGRES_HOST_AUTH_METHOD=trust with scram-sha-256 + ephemeral
#   CSPRNG password file (0600) and kernel-verified SO_PEERCRED peer usermap
#   for Unix-socket test roles.
# - Mounts only the dedicated socket/config directories (never --volumes-from).

readonly PG_IMAGE="pgvector/pgvector:pg16@sha256:0dd3149a06e4579a0d70d8fef9945636cd514005e7237deb27f9b67886f8dc4f"
readonly SOCK_MOUNT_TARGET="/run/kb-pgsock"
readonly CFG_MOUNT_TARGET="/run/kb-pg-cfg"
readonly PEER_USER="kanban_peer"

die() {
  echo "ERROR: $*" >&2
  exit 1
}

validate_slug() {
  local value="$1"
  local label="$2"
  if [[ ! "${value}" =~ ^[a-z0-9-]+$ ]]; then
    die "Invalid ${label} '${value}': must match ^[a-z0-9-]+$"
  fi
}

validate_abs_path() {
  local path="$1"
  local label="$2"
  if [[ -z "${path}" ]]; then
    die "Invalid ${label}: path must not be empty"
  fi
  if [[ ! "${path}" =~ ^/[a-zA-Z0-9._/-]+$ ]]; then
    die "Invalid ${label} '${path}': disallowed characters"
  fi
  if [[ "${path}" == *"/../"* ]] || [[ "${path}" == */.. ]] || [[ "${path}" == *"/./"* ]] || [[ "${path}" == *"//"* ]]; then
    die "Invalid ${label} '${path}': traversal or redundant slash segments forbidden"
  fi
  if [[ -L "${path}" ]]; then
    die "Invalid ${label} '${path}': symlink forbidden"
  fi
}

ensure_private_dir() {
  local dir="$1"
  local expected_uid="$2"
  if [[ -L "${dir}" ]]; then
    die "Directory '${dir}' must not be a symlink"
  fi
  if [[ ! -e "${dir}" ]]; then
    install -d -m 0700 "${dir}" || die "Failed to create directory '${dir}'"
  fi
  if [[ ! -d "${dir}" ]]; then
    die "Path '${dir}' exists and is not a directory"
  fi
  local owner_mode
  owner_mode="$(stat -c '%u:%a' "${dir}")" || die "Failed to stat '${dir}'"
  local owner="${owner_mode%%:*}"
  local mode="${owner_mode#*:}"
  if [[ "${owner}" != "${expected_uid}" ]]; then
    die "Directory '${dir}' is owned by UID ${owner}, expected ${expected_uid}"
  fi
  if [[ "${mode}" != "700" ]]; then
    die "Directory '${dir}' has mode ${mode}, expected 0700"
  fi
}

write_private_config_dir() {
  local cfg_dir="$1"
  local uid="$2"
  local gid="$3"

  chmod 0700 "${cfg_dir}"

  cat > "${cfg_dir}/passwd" <<EOF
root:x:0:0:root:/root:/bin/bash
postgres:x:999:999:PostgreSQL administrator,,,:/var/lib/postgresql:/bin/bash
${PEER_USER}:x:${uid}:${gid}:Kanban Test Peer:/tmp:/bin/sh
EOF

  cat > "${cfg_dir}/group" <<EOF
root:x:0:
postgres:x:999:
${PEER_USER}:x:${gid}:
EOF

  cat > "${cfg_dir}/pg_hba.conf" <<EOF
local   all   all                 peer map=kb_test_map
host    all   all   127.0.0.1/32  scram-sha-256
host    all   all   ::1/128       scram-sha-256
EOF

  cat > "${cfg_dir}/pg_ident.conf" <<EOF
kb_test_map  ${PEER_USER}  kanban_test
kb_test_map  ${PEER_USER}  kanban_migrator
kb_test_map  ${PEER_USER}  kanban_app
kb_test_map  ${PEER_USER}  app_rls_reader
kb_test_map  ${PEER_USER}  kanban_relay
kb_test_map  ${PEER_USER}  kanban_agent_runtime
EOF

  chmod 0644 "${cfg_dir}/passwd" "${cfg_dir}/group" "${cfg_dir}/pg_hba.conf" "${cfg_dir}/pg_ident.conf"

  (
    umask 077
    head -c 32 /dev/urandom | base64 | tr -d '\n' > "${cfg_dir}/pg_pw"
  )
  chmod 0600 "${cfg_dir}/pg_pw"
}

resolve_mount_arg() {
  local cid="$1"
  local container_path="$2"
  local target_path="$3"
  local mode="$4"

  local mtype mname msrc mdst
  local best_dst="" best_type="" best_name="" best_src=""
  while IFS=$'\t' read -r mtype mname msrc mdst; do
    if [[ "${container_path}" == "${mdst}" || "${container_path}" == "${mdst}/"* ]]; then
      if [[ "${#mdst}" -gt "${#best_dst}" ]]; then
        best_dst="${mdst}"
        best_type="${mtype}"
        best_name="${mname}"
        best_src="${msrc}"
      fi
    fi
  done < <(docker inspect "${cid}" --format '{{range .Mounts}}{{printf "%s\t%s\t%s\t%s\n" .Type .Name .Source .Destination}}{{end}}' 2>/dev/null || true)

  if [[ -z "${best_dst}" ]]; then
    return 1
  fi

  local rel=""
  if [[ "${container_path}" != "${best_dst}" ]]; then
    rel="${container_path#"${best_dst}/"}"
  fi

  if [[ "${best_type}" == "bind" ]]; then
    local host_path="${best_src}"
    if [[ -n "${rel}" ]]; then
      host_path="${best_src%/}/${rel}"
    fi
    printf '%s\n' "--mount" "type=bind,src=${host_path},dst=${target_path}${mode}"
    return 0
  elif [[ "${best_type}" == "volume" && -n "${best_name}" ]]; then
    local subpath_opt=""
    if [[ -n "${rel}" ]]; then
      subpath_opt=",volume-subpath=${rel}"
    fi
    printf '%s\n' "--mount" "type=volume,src=${best_name},dst=${target_path}${subpath_opt}${mode}"
    return 0
  fi

  return 1
}

UID_NOW="$(id -u)"
GID_NOW="$(id -g)"

JOB_NAME="${CI_JOB_NAME:-1}"
validate_slug "${JOB_NAME}" "CI_JOB_NAME"

RUN_SUFFIX=""
if [[ -n "${KB_TEST_RUN_ID:-}" ]]; then
  validate_slug "${KB_TEST_RUN_ID}" "KB_TEST_RUN_ID"
  RUN_SUFFIX="-${KB_TEST_RUN_ID}"
elif [[ -n "${GITHUB_RUN_ID:-}" ]]; then
  RAW_SUFFIX="${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT:-1}"
  validate_slug "${RAW_SUFFIX}" "GITHUB_RUN_ID-GITHUB_RUN_ATTEMPT"
  RUN_SUFFIX="-${RAW_SUFFIX}"
fi

SOCKET_DIR="${KB_TEST_PGSOCKET_DIR:-${KB_TEST_PGHOST:-/tmp/kb-pgsock}}"

if [[ -n "${CI:-}" ]] || [[ -f /.dockerenv ]]; then
  WS_SOCK_DIR="${KB_TEST_PGSOCKET_DIR:-$(pwd)/.kb-pgsock}"
  validate_abs_path "${WS_SOCK_DIR}" "WS_SOCK_DIR"
  ensure_private_dir "${WS_SOCK_DIR}" "${UID_NOW}"

  PG_NAME="kanban-pg-test-${JOB_NAME}${RUN_SUFFIX}"
  CFG_DIR="$(mktemp -d "$(pwd)/.kb-pgcfg-${PG_NAME}.XXXXXX")"
  validate_abs_path "${CFG_DIR}" "CFG_DIR"
  write_private_config_dir "${CFG_DIR}" "${UID_NOW}" "${GID_NOW}"

  (
    umask 077
    printf '%s\n' "${PG_NAME}" > "${WS_SOCK_DIR}/.pg_container_name"
    printf '%s\n' "${CFG_DIR}" > "${WS_SOCK_DIR}/.pg_cfg_dir"
  )

  if [[ -n "${GITHUB_ENV:-}" ]]; then
    echo "KB_TEST_PGHOST=${WS_SOCK_DIR}" >> "${GITHUB_ENV}"
    echo "KB_TEST_PGSOCKET_DIR=${WS_SOCK_DIR}" >> "${GITHUB_ENV}"
  fi

  CID="$(hostname)"
  mapfile -t SOCK_MOUNT_ARGS < <(resolve_mount_arg "${CID}" "${WS_SOCK_DIR}" "${SOCK_MOUNT_TARGET}" "") || \
    die "Cannot resolve dedicated Docker mount for socket directory '${WS_SOCK_DIR}'"
  mapfile -t CFG_MOUNT_ARGS < <(resolve_mount_arg "${CID}" "${CFG_DIR}" "${CFG_MOUNT_TARGET}" ",readonly") || \
    die "Cannot resolve dedicated Docker mount for config directory '${CFG_DIR}'"
  mapfile -t PASSWD_MOUNT_ARGS < <(resolve_mount_arg "${CID}" "${CFG_DIR}/passwd" "/etc/passwd" ",readonly") || \
    die "Cannot resolve dedicated Docker mount for passwd file '${CFG_DIR}/passwd'"
  mapfile -t GROUP_MOUNT_ARGS < <(resolve_mount_arg "${CID}" "${CFG_DIR}/group" "/etc/group" ",readonly") || \
    die "Cannot resolve dedicated Docker mount for group file '${CFG_DIR}/group'"

  docker rm -f "${PG_NAME}" 2>/dev/null || true
  docker run -d --rm --name "${PG_NAME}" \
    --user "${UID_NOW}:${GID_NOW}" \
    --cap-drop=ALL \
    --security-opt=no-new-privileges:true \
    --memory=2g \
    --pids-limit=256 \
    --cpus=2 \
    "${SOCK_MOUNT_ARGS[@]}" \
    "${CFG_MOUNT_ARGS[@]}" \
    "${PASSWD_MOUNT_ARGS[@]}" \
    "${GROUP_MOUNT_ARGS[@]}" \
    --label com.docker.compose.service=pg-test \
    -e "PGHOST=${SOCK_MOUNT_TARGET}" \
    -e POSTGRES_USER=kanban_test \
    -e POSTGRES_DB=postgres \
    -e "POSTGRES_PASSWORD_FILE=${CFG_MOUNT_TARGET}/pg_pw" \
    -e POSTGRES_HOST_AUTH_METHOD=scram-sha-256 \
    -e "POSTGRES_INITDB_ARGS=--auth-local=peer --auth-host=scram-sha-256" \
    --tmpfs "/var/lib/postgresql/data:rw,size=1g,uid=${UID_NOW},gid=${GID_NOW},mode=0700" \
    "${PG_IMAGE}" \
    postgres -c fsync=off -c synchronous_commit=off -c full_page_writes=off -c max_connections=200 \
    -c listen_addresses= -c "unix_socket_directories=/var/run/postgresql,${SOCK_MOUNT_TARGET}" -c unix_socket_permissions=0700 \
    -c "hba_file=${CFG_MOUNT_TARGET}/pg_hba.conf" -c "ident_file=${CFG_MOUNT_TARGET}/pg_ident.conf"

  # Wait for readiness
  for _ in $(seq 1 45); do
    if docker exec "${PG_NAME}" pg_isready -h "${SOCK_MOUNT_TARGET}" -U kanban_test >/dev/null 2>&1 && [[ -S "${WS_SOCK_DIR}/.s.PGSQL.5432" ]]; then
      echo "PostgreSQL test container is healthy at ${WS_SOCK_DIR}"
      exit 0
    fi
    sleep 1
  done
  echo "PostgreSQL failed to become ready in time. Container logs:" >&2
  docker logs "${PG_NAME}" >&2 || true
  rm -rf "${CFG_DIR}" 2>/dev/null || true
  exit 1
else
  # Local host environment
  validate_abs_path "${SOCKET_DIR}" "SOCKET_DIR"
  ensure_private_dir "${SOCKET_DIR}" "${UID_NOW}"

  CFG_DIR=""
  if [[ -f "${SOCKET_DIR}/.pg_cfg_dir" && ! -L "${SOCKET_DIR}/.pg_cfg_dir" ]]; then
    EXISTING_CFG="$(cat "${SOCKET_DIR}/.pg_cfg_dir" 2>/dev/null || true)"
    if [[ -n "${EXISTING_CFG}" && -d "${EXISTING_CFG}" && ! -L "${EXISTING_CFG}" ]]; then
      CFG_DIR="${EXISTING_CFG}"
    fi
  fi
  if [[ -z "${CFG_DIR}" ]]; then
    CFG_DIR="$(mktemp -d "${TMPDIR:-/tmp}/kb-pgcfg-local-${JOB_NAME}${RUN_SUFFIX}.XXXXXX")"
  fi
  validate_abs_path "${CFG_DIR}" "CFG_DIR"
  ensure_private_dir "${CFG_DIR}" "${UID_NOW}"
  write_private_config_dir "${CFG_DIR}" "${UID_NOW}" "${GID_NOW}"
  (
    umask 077
    printf '%s\n' "${CFG_DIR}" > "${SOCKET_DIR}/.pg_cfg_dir"
    printf '%s\n' "local" > "${SOCKET_DIR}/.pg_mode"
  )

  export KB_TEST_PG_UID="${UID_NOW}"
  export KB_TEST_PG_GID="${GID_NOW}"
  export KB_TEST_PGSOCKET_DIR="${SOCKET_DIR}"
  export KB_TEST_PG_CFG_DIR="${CFG_DIR}"
  docker compose -f docker-compose.test.yml up -d --wait
fi
