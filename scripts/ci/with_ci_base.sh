#!/usr/bin/env bash
set -euo pipefail

# Build or reuse the content-addressed kanban-ci-base image on the runner's Docker daemon
# and execute the given command inside a hardened container sharing the runner's workspace volume.
# Cold image builds are serialized across concurrent CI jobs via flock using -v kanban-ci-locks:/locks
# on trusted push runs; untrusted pull_request and non-main runs fail closed to isolated ephemeral
# volumes and run-scoped PR image tags.

_SAFE_TOKEN_RE='^[A-Za-z0-9_.-]*$'
_SAFE_MODE_RE='^[A-Za-z0-9_-]*$'
_SAFE_PATH_RE='^[A-Za-z0-9_./@:+-]+$'
_SAFE_DB_PREFIX_RE='^[A-Za-z_][A-Za-z0-9_]*$'

for _check_var in "${GITHUB_SHA:-}" "${CI_JOB_NAME:-}" "${GITHUB_EVENT_NAME:-}" "${GITHUB_RUN_ID:-}" "${GITHUB_RUN_ATTEMPT:-}"; do
  if ! [[ "${_check_var}" =~ ${_SAFE_TOKEN_RE} ]]; then
    echo "with_ci_base.sh: rejected unsafe CI metadata value" >&2
    exit 2
  fi
done

_validate_safe_path() {
  local name="$1"
  local val="$2"
  [[ -z "${val}" ]] && return 0
  if [[ "${val}" == -* ]] || [[ "${val}" =~ (^|/)\.\.(/|$) ]] || ! [[ "${val}" =~ ${_SAFE_PATH_RE} ]]; then
    echo "with_ci_base.sh: rejected unsafe ${name}" >&2
    exit 2
  fi
}

_SANDBOX_MODE="${CI_RUNNER_SANDBOX_MODE:-}"
if ! [[ "${_SANDBOX_MODE}" =~ ${_SAFE_MODE_RE} ]]; then
  echo "with_ci_base.sh: rejected unsafe CI_RUNNER_SANDBOX_MODE" >&2
  exit 2
fi

_GH_ACTIONS="${GITHUB_ACTIONS:-}"
if [[ -n "${_GH_ACTIONS}" ]] && [[ "${_GH_ACTIONS}" != "true" ]] && [[ "${_GH_ACTIONS}" != "false" ]]; then
  echo "with_ci_base.sh: rejected unsafe GITHUB_ACTIONS" >&2
  exit 2
fi

if [[ -n "${KB_TEST_DB_PREFIX:-}" ]] && ! [[ "${KB_TEST_DB_PREFIX}" =~ ${_SAFE_DB_PREFIX_RE} ]]; then
  echo "with_ci_base.sh: rejected unsafe KB_TEST_DB_PREFIX" >&2
  exit 2
fi

_validate_safe_path "KB_TEST_PGHOST" "${KB_TEST_PGHOST:-}"
_validate_safe_path "KB_TEST_PGSOCKET_DIR" "${KB_TEST_PGSOCKET_DIR:-}"
_validate_safe_path "COVERAGE_FILE" "${COVERAGE_FILE:-}"
_validate_safe_path "CI_LOCK_DIR" "${CI_LOCK_DIR:-}"

if [[ "$#" -lt 1 ]]; then
  echo "usage: with_ci_base.sh <command>" >&2
  exit 64
fi

WORKDIR_PATH="$(pwd)"
if [[ "${WORKDIR_PATH}" == -* ]] || [[ "${WORKDIR_PATH}" =~ (^|/)\.\.(/|$) ]] || ! [[ "${WORKDIR_PATH}" =~ ${_SAFE_PATH_RE} ]]; then
  echo "with_ci_base.sh: rejected unsafe workspace path" >&2
  exit 2
fi

# Fail closed: default to untrusted ephemeral PR mode unless explicitly trusted-push
# (or a pure local developer invocation with no CI/sandbox markers set).
_IS_UNTRUSTED_PR=1
if [[ "${GITHUB_EVENT_NAME:-}" == "pull_request" ]]; then
  _IS_UNTRUSTED_PR=1
elif [[ "${_SANDBOX_MODE}" == "trusted-push" ]]; then
  _IS_UNTRUSTED_PR=0
elif [[ -z "${_SANDBOX_MODE}" ]] && [[ "${CI:-}" != "true" ]] && [[ "${_GH_ACTIONS}" != "true" ]] && [[ -z "${GITHUB_EVENT_NAME:-}" ]]; then
  _IS_UNTRUSTED_PR=0
fi

LOCK_HASH="$(sha256sum deploy/ci/Dockerfile.ci-base pyproject.toml uv.lock pnpm-lock.yaml | sha256sum | cut -c1-16)"
if [[ "${_IS_UNTRUSTED_PR}" -eq 1 ]]; then
  PR_SCOPE="$(printf '%s|%s|%s|%s' "${GITHUB_RUN_ID:-}" "${GITHUB_RUN_ATTEMPT:-}" "${GITHUB_SHA:-}" "${WORKDIR_PATH}" | sha256sum | cut -c1-16)"
  IMAGE_TAG="kanban-ci-base-pr:${LOCK_HASH}-${PR_SCOPE}"
else
  IMAGE_TAG="kanban-ci-base:${LOCK_HASH}"
fi
LOCK_NAME="ci-base-${LOCK_HASH}.lock"
LOCK_TIMEOUT="${CI_LOCK_TIMEOUT:-600}"
if ! [[ "${LOCK_TIMEOUT}" =~ ^[0-9]+$ ]] || [[ "${LOCK_TIMEOUT}" -lt 1 ]]; then
  echo "with_ci_base.sh: invalid CI_LOCK_TIMEOUT (must be positive integer)" >&2
  exit 2
fi
LOCK_IMAGE="python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"

_do_build() {
  if ! docker image inspect "${IMAGE_TAG}" >/dev/null 2>&1; then
    DOCKER_BUILDKIT=1 docker build \
      --quiet \
      -t "${IMAGE_TAG}" \
      -f deploy/ci/Dockerfile.ci-base \
      . >/dev/null
  fi
}

_build_ci_base_locked() {
  if [[ "${_IS_UNTRUSTED_PR}" -eq 1 ]]; then
    local pr_lock_dir="${CI_LOCK_DIR:-${WORKDIR_PATH}/.ci-tmp/locks}"
    mkdir -p -- "${pr_lock_dir}"
    (
      exec 9>"${pr_lock_dir}/${LOCK_NAME}"
      flock -w "${LOCK_TIMEOUT}" 9
      _do_build
    )
    return 0
  fi

  if [[ -n "${CI_LOCK_DIR:-}" ]] || [[ -d /locks ]]; then
    local lock_dir="${CI_LOCK_DIR:-/locks}"
    mkdir -p -- "${lock_dir}"
    (
      exec 9>"${lock_dir}/${LOCK_NAME}"
      flock -w "${LOCK_TIMEOUT}" 9
      _do_build
    )
    return 0
  fi

  local lock_img="${LOCK_IMAGE}"

  local tmp_fifo
  tmp_fifo="$(mktemp -d)"
  mkfifo "${tmp_fifo}/in" "${tmp_fifo}/out"
  docker run --rm -i \
    --read-only \
    --cap-drop=ALL \
    --security-opt=no-new-privileges:true \
    --pids-limit=64 \
    -v kanban-ci-locks:/locks "${lock_img}" \
    bash -c 'exec 9>"/locks/$1" && flock -w "$2" 9 && printf "READY\n" && read -r _' \
    _ "${LOCK_NAME}" "${LOCK_TIMEOUT}" \
    < "${tmp_fifo}/in" > "${tmp_fifo}/out" &
  local lock_pid=$!
  exec 8>"${tmp_fifo}/in"
  local ready_line=""
  IFS= read -r ready_line < "${tmp_fifo}/out" || true
  if [[ "${ready_line}" != "READY" ]]; then
    exec 8>&-
    wait "${lock_pid}" || true
    rm -rf -- "${tmp_fifo}"
    echo "with_ci_base.sh: failed to acquire docker volume lock" >&2
    exit 1
  fi
  local rc=0
  _do_build || rc=$?
  printf '\n' >&8 || true
  exec 8>&-
  wait "${lock_pid}" || true
  rm -rf -- "${tmp_fifo}"
  if [[ "${rc}" -ne 0 ]]; then
    exit "${rc}"
  fi
}

if ! docker image inspect "${IMAGE_TAG}" >/dev/null 2>&1; then
  _build_ci_base_locked
fi

CID="$(hostname)"

DOCKER_ARGS=(
  --rm
  --read-only
  --cap-drop=ALL
  --cap-add=DAC_OVERRIDE
  --cap-add=CHOWN
  --cap-add=FOWNER
  --security-opt=no-new-privileges:true
  --pids-limit=2048
  --tmpfs "/tmp:rw,exec,nosuid,size=2g"
  --tmpfs "/run:rw,nosuid,size=64m"
  --tmpfs "/root:rw,nosuid,size=1g"
  --tmpfs "/var/tmp:rw,nosuid,size=128m"
  --tmpfs "/var/lib/kanban:rw,nosuid,size=512m"
  -v /opt/ci-venv
  -v /opt/ci-cache/pnpm-store
  -w "${WORKDIR_PATH}"
  -e HOME=/root
  -e CI=true
  -e GITHUB_ACTIONS="${_GH_ACTIONS:-true}"
  -e GITHUB_SHA="${GITHUB_SHA:-}"
  -e CI_JOB_NAME="${CI_JOB_NAME:-}"
  -e KB_TEST_PGHOST="${KB_TEST_PGHOST:-${WORKDIR_PATH}/.kb-pgsock}"
  -e KB_TEST_PGSOCKET_DIR="${KB_TEST_PGSOCKET_DIR:-${WORKDIR_PATH}/.kb-pgsock}"
  -e UV_CACHE_DIR=/tmp/uv-cache
  -e UV_PROJECT_ENVIRONMENT=/opt/ci-venv
  -e UV_LINK_MODE=copy
)

if [[ "${_IS_UNTRUSTED_PR}" -eq 1 ]]; then
  mkdir -p -- "${WORKDIR_PATH}/.ci-tmp/cov" "${WORKDIR_PATH}/.ci-tmp/locks"
  DOCKER_ARGS+=(
    -v "${WORKDIR_PATH}/.ci-tmp/cov:/ci-cov"
    -v "${WORKDIR_PATH}/.ci-tmp/locks:/locks"
  )
else
  DOCKER_ARGS+=(
    -v "kanban-ci-cov:/ci-cov"
    -v "kanban-ci-locks:/locks"
  )
fi

for _env_var in GITHUB_RUN_ID GITHUB_RUN_ATTEMPT KB_TEST_SKIP_PG_CHECK KB_TEST_DB_PREFIX COVERAGE_FILE; do
  if [[ -n "${!_env_var:-}" ]]; then
    DOCKER_ARGS+=(-e "${_env_var}=${!_env_var}")
  fi
done

if [[ "${_IS_UNTRUSTED_PR}" -eq 0 ]] && [[ -n "${CI:-}" || -f /.dockerenv ]]; then
  DOCKER_ARGS+=(--volumes-from "${CID}")
else
  DOCKER_ARGS+=(-v "${WORKDIR_PATH}:${WORKDIR_PATH}")
fi

CMD_ARG="$*"
exec docker run "${DOCKER_ARGS[@]}" "${IMAGE_TAG}" bash -c '
  workdir="$1"
  cmd_str="$2"
  export PATH="${PATH}:${workdir}/scripts/ci/bin"
  git config --global --add safe.directory "$workdir"
  exec bash -c "$cmd_str"
' _ "${WORKDIR_PATH}" "${CMD_ARG}"
