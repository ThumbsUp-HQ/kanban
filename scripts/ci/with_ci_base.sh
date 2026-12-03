#!/usr/bin/env bash
set -euo pipefail

# Build or reuse the content-addressed kanban-ci-base image on the runner's Docker daemon
# and execute the given command inside a container sharing the runner's workspace volume.
# Cold image builds are serialized across concurrent CI jobs via flock using -v kanban-ci-locks:/locks.

LOCK_HASH="$(sha256sum deploy/ci/Dockerfile.ci-base pyproject.toml uv.lock pnpm-lock.yaml | sha256sum | cut -c1-16)"
IMAGE_TAG="kanban-ci-base:${LOCK_HASH}"
LOCK_NAME="ci-base-${LOCK_HASH}.lock"
LOCK_TIMEOUT="${CI_LOCK_TIMEOUT:-600}"
LOCK_IMAGE="python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"

_do_build() {
  if ! docker image inspect "${IMAGE_TAG}" >/dev/null 2>&1; then
    DOCKER_BUILDKIT=1 docker build \
      --quiet \
      -t "${IMAGE_TAG}" \
      -t "kanban-ci-base:latest" \
      -f deploy/ci/Dockerfile.ci-base \
      . >/dev/null || docker image inspect "${IMAGE_TAG}" >/dev/null 2>&1
  fi
}

_build_ci_base_locked() {
  if [ -n "${CI_LOCK_DIR:-}" ] || [ -d /locks ]; then
    local lock_dir="${CI_LOCK_DIR:-/locks}"
    mkdir -p -- "${lock_dir}"
    (
      exec 9>"${lock_dir}/${LOCK_NAME}"
      flock -w "${LOCK_TIMEOUT}" 9
      _do_build
    )
    return 0
  fi

  local lock_img="kanban-ci-base:latest"
  if ! docker image inspect "${lock_img}" >/dev/null 2>&1; then
    lock_img="${LOCK_IMAGE}"
  fi

  local tmp_fifo
  tmp_fifo="$(mktemp -d)"
  mkfifo "${tmp_fifo}/in" "${tmp_fifo}/out"
  docker run --rm -i -v kanban-ci-locks:/locks "${lock_img}" \
    bash -c 'exec 9>"/locks/'"${LOCK_NAME}"'" && flock -w '"${LOCK_TIMEOUT}"' 9 && printf "READY\n" && read -r _' \
    < "${tmp_fifo}/in" > "${tmp_fifo}/out" &
  local lock_pid=$!
  exec 8>"${tmp_fifo}/in"
  local ready_line=""
  IFS= read -r ready_line < "${tmp_fifo}/out" || true
  if [ "${ready_line}" != "READY" ]; then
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
  if [ "${rc}" -ne 0 ]; then
    exit "${rc}"
  fi
}

if ! docker image inspect "${IMAGE_TAG}" >/dev/null 2>&1; then
  _build_ci_base_locked
fi

WORKDIR_PATH="$(pwd)"
CID="$(hostname)"

DOCKER_ARGS=(
  --rm
  -w "${WORKDIR_PATH}"
  -v "kanban-ci-cov:/ci-cov"
  -v "kanban-ci-locks:/locks"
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

for _env_var in KB_TEST_SKIP_PG_CHECK KB_TEST_DB_PREFIX COVERAGE_FILE; do
  if [ -n "${!_env_var:-}" ]; then
    DOCKER_ARGS+=(-e "${_env_var}=${!_env_var}")
  fi
done

if [ -n "${CI:-}" ] || [ -f /.dockerenv ]; then
  DOCKER_ARGS+=(--volumes-from "${CID}")
else
  DOCKER_ARGS+=(-v "${WORKDIR_PATH}:${WORKDIR_PATH}")
fi

exec docker run "${DOCKER_ARGS[@]}" "${IMAGE_TAG}" bash -c "if ! command -v ssh-keygen >/dev/null 2>&1; then printf '#!/bin/sh\nexec /opt/ci-venv/bin/python3 \"%s/scripts/ci/bin/ssh-keygen\" \"\$@\"\n' \"${WORKDIR_PATH}\" > /usr/bin/ssh-keygen && chmod +x /usr/bin/ssh-keygen && ln -sf /usr/bin/ssh-keygen /usr/local/bin/ssh-keygen; fi && export PATH=\"\${PATH}:${WORKDIR_PATH}/scripts/ci/bin\" && git config --global --add safe.directory '*' && $*"
