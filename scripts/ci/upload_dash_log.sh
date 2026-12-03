#!/usr/bin/env bash
# Upload this job's CI step logs to Dash (POST /api/logs), best effort (KB-P0-06).
#
# Usage: upload_dash_log.sh <job-name>
#
# Environment:
#   DASH_TOKEN      API bearer token (never echoed). Missing token => skip, exit 0.
#   DASH_ENDPOINT   Base URL (default: https://dash.hackedyour.info, or DASH_URL).
#   DASH_URL        Legacy alias for DASH_ENDPOINT.
#   GITHUB_SHA      Commit SHA used to pin the log to this build (Dash `sha` parameter).
#   CI_LOG_DIR      Log dir to read (default ci-logs/<job-name>).
#   CI_LOCK_DIR     Optional lock directory override (defaults to /locks if present,
#                   else docker volume `-v kanban-ci-locks:/locks` in CI, else TMPDIR).
#   CI_LOCK_TIMEOUT Lock wait timeout in seconds (default: 120).
#
# Contract:
#   - Always exits 0: a Dash outage must never turn a green job red.
#   - Jobs run in parallel and Dash keeps one log per (repo, sha), so the read-append-POST
#     sequence is serialized via flock (using -v kanban-ci-locks:/locks in CI).
#   - Certificate verification stays ON (no curl -k).
set -uo pipefail

job="${1:-}"
if ! [[ "$job" =~ ^[a-z0-9-]+$ ]]; then
  echo "upload_dash_log.sh: invalid job name (must match ^[a-z0-9-]+\$)" >&2
  exit 64
fi

DASH_ENDPOINT="${DASH_ENDPOINT:-${DASH_URL:-https://dash.hackedyour.info}}"

if [ -z "${DASH_TOKEN:-}" ] || [ -z "${DASH_ENDPOINT:-}" ]; then
  echo "Notice: DASH_TOKEN missing - Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"
  exit 0
fi

log_dir="${CI_LOG_DIR:-ci-logs/$job}"
shopt -s nullglob
logs=("$log_dir"/*.log)
if [ "${#logs[@]}" -eq 0 ]; then
  echo "Notice: no $log_dir/*.log files to upload"
  exit 0
fi

dash_url="$DASH_ENDPOINT"
query="provider=forgejo&owner=ThumbsUp-HQ&repo=kanban"
if [ -n "${GITHUB_SHA:-}" ]; then
  query="$query&sha=${GITHUB_SHA}"
fi

safe_sha="${GITHUB_SHA:-default}"
safe_sha="${safe_sha//[^a-zA-Z0-9._-]/_}"
lock_name="dash-upload-${safe_sha}.lock"
lock_timeout="${CI_LOCK_TIMEOUT:-120}"
LOCK_IMAGE="python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"

_read_append_post() {
  local body
  body="$(mktemp)"

  local existing
  existing="$(curl -s --max-time 20 -H "Authorization: Bearer ${DASH_TOKEN}" \
    "${dash_url}/api/logs?${query}" 2>/dev/null \
    | python3 -c 'import json,sys
try:
    log = json.load(sys.stdin).get("log", "")
    if "Forgejo/Gitea logs are not natively available" not in log:
        print(log, end="")
except Exception:
    pass' 2>/dev/null || true)"
  if [ -n "$existing" ]; then
    printf '%s\n' "$existing" > "$body"
  fi

  {
    printf '##### job: %s #####\n' "$job"
    for f in "${logs[@]}"; do
      printf '=== %s (exit %s) ===\n' "$f" "$(cat "${f%.log}.exit" 2>/dev/null || echo '?')"
      cat -- "$f"
    done
  } >> "$body"

  echo "Uploading $job logs to Dash..."
  curl -s --max-time 60 -X POST "${dash_url}/api/logs?${query}" \
    -H "Authorization: Bearer ${DASH_TOKEN}" \
    -H "Content-Type: text/plain" \
    --data-binary @"$body" >/dev/null || echo "Notice: Dash upload failed"
  rm -f -- "$body"
}

_run_with_local_flock() {
  local lock_dir="$1"
  mkdir -p -- "$lock_dir" 2>/dev/null || true
  if command -v flock >/dev/null 2>&1; then
    (
      exec 9>"${lock_dir}/${lock_name}"
      if ! flock -w "$lock_timeout" 9; then
        echo "Notice: Dash upload lock timed out; proceeding best-effort"
      fi
      _read_append_post
    )
  else
    _read_append_post
  fi
}

_run_with_docker_flock() {
  local lock_img="kanban-ci-base:latest"
  if ! docker image inspect "$lock_img" >/dev/null 2>&1; then
    lock_img="$LOCK_IMAGE"
  fi
  local tmp_fifo
  tmp_fifo="$(mktemp -d)"
  mkfifo "${tmp_fifo}/in" "${tmp_fifo}/out"
  docker run --rm -i -v kanban-ci-locks:/locks "$lock_img" \
    bash -c 'exec 9>"/locks/'"${lock_name}"'" && flock -w '"${lock_timeout}"' 9 && printf "READY\n" && read -r _' \
    < "${tmp_fifo}/in" > "${tmp_fifo}/out" 2>/dev/null &
  local lock_pid=$!
  exec 8>"${tmp_fifo}/in"
  local ready_line=""
  IFS= read -r ready_line < "${tmp_fifo}/out" || true
  if [ "$ready_line" != "READY" ]; then
    exec 8>&-
    wait "$lock_pid" 2>/dev/null || true
    rm -rf -- "$tmp_fifo"
    echo "Notice: docker volume lock unavailable; uploading best-effort"
    _read_append_post
    return 0
  fi
  _read_append_post
  printf '\n' >&8 || true
  exec 8>&-
  wait "$lock_pid" 2>/dev/null || true
  rm -rf -- "$tmp_fifo"
}

if [ -n "${CI_LOCK_DIR:-}" ]; then
  _run_with_local_flock "${CI_LOCK_DIR}"
elif [ -d /locks ]; then
  _run_with_local_flock "/locks"
elif { [ "${CI:-}" = "true" ] || [ "${CI_USE_DOCKER_LOCK:-}" = "1" ]; } && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  _run_with_docker_flock
else
  _run_with_local_flock "${TMPDIR:-/tmp}/kanban-ci-locks"
fi

exit 0
