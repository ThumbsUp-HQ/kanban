#!/usr/bin/env bash
set -euo pipefail

# Build or reuse the content-addressed kanban-ci-base image on the runner's Docker daemon
# and execute the given command inside a container sharing the runner's workspace volume.
# Cold image builds are serialized across concurrent CI jobs via flock using -v kanban-ci-locks:/locks
# on trusted push runs; untrusted pull_request runs are isolated to ephemeral volumes and PR image tags.

_SAFE_TOKEN_RE='^[A-Za-z0-9_.-]*$'
for _check_var in "${GITHUB_SHA:-}" "${CI_JOB_NAME:-}" "${GITHUB_EVENT_NAME:-}"; do
  if ! [[ "${_check_var}" =~ ${_SAFE_TOKEN_RE} ]]; then
    echo "with_ci_base.sh: rejected unsafe CI metadata value" >&2
    exit 2
  fi
done

if [[ "$#" -lt 1 ]]; then
  echo "usage: with_ci_base.sh <command>" >&2
  exit 64
fi

_IS_UNTRUSTED_PR=0
if [[ "${GITHUB_EVENT_NAME:-}" == "pull_request" ]] || [[ "${CI_RUNNER_SANDBOX_MODE:-}" == "ephemeral-pr" ]]; then
  _IS_UNTRUSTED_PR=1
fi

LOCK_HASH="$(sha256sum deploy/ci/Dockerfile.ci-base pyproject.toml uv.lock pnpm-lock.yaml | sha256sum | cut -c1-16)"
if [[ "${_IS_UNTRUSTED_PR}" -eq 1 ]]; then
  IMAGE_TAG="kanban-ci-base-pr:${LOCK_HASH}"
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
      . >/dev/null || docker image inspect "${IMAGE_TAG}" >/dev/null 2>&1
  fi
}

_build_ci_base_locked() {
  if [[ "${_IS_UNTRUSTED_PR}" -eq 1 ]]; then
    local pr_lock_dir="${CI_LOCK_DIR:-$(pwd)/.ci-tmp/locks}"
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
  docker run --rm -i -v kanban-ci-locks:/locks "${lock_img}" \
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

WORKDIR_PATH="$(pwd)"
if ! [[ "${WORKDIR_PATH}" =~ ^[A-Za-z0-9_./@:+-]+$ ]]; then
  echo "with_ci_base.sh: rejected unsafe workspace path" >&2
  exit 2
fi
CID="$(hostname)"

DOCKER_ARGS=(
  --rm
  --security-opt=no-new-privileges:true
  -w "${WORKDIR_PATH}"
  -e CI=true
  -e GITHUB_ACTIONS="${GITHUB_ACTIONS:-true}"
  -e GITHUB_SHA="${GITHUB_SHA:-}"
  -e CI_JOB_NAME="${CI_JOB_NAME:-}"
  -e KB_TEST_PGHOST="${KB_TEST_PGHOST:-${WORKDIR_PATH}/.kb-pgsock}"
  -e KB_TEST_PGSOCKET_DIR="${KB_TEST_PGSOCKET_DIR:-${WORKDIR_PATH}/.kb-pgsock}"
  -e UV_CACHE_DIR=/opt/ci-cache/uv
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

for _env_var in KB_TEST_SKIP_PG_CHECK KB_TEST_DB_PREFIX COVERAGE_FILE; do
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
  if ! command -v ssh-keygen >/dev/null 2>&1; then
    printf "#!/bin/sh\nexec /opt/ci-venv/bin/python3 \"%s/scripts/ci/bin/ssh-keygen\" \"\$@\"\n" "$workdir" > /usr/bin/ssh-keygen
    chmod +x /usr/bin/ssh-keygen
    ln -sf /usr/bin/ssh-keygen /usr/local/bin/ssh-keygen
  fi
  export PATH="${PATH}:${workdir}/scripts/ci/bin"
  git config --global --add safe.directory "$workdir"
  exec bash -c "$cmd_str"
' _ "${WORKDIR_PATH}" "${CMD_ARG}"
