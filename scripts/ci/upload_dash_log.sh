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
#   CI_WORKFLOW_ID  Optional workflow ID override (default: ci.yml, ^[a-zA-Z0-9._-]+$).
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

if [[ -z "${DASH_TOKEN:-}" ]] || [[ -z "${DASH_ENDPOINT:-}" ]]; then
  echo "Notice: DASH_TOKEN missing - Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"
  exit 0
fi

if [[ "${DASH_TOKEN}" =~ [[:cntrl:]\"] ]]; then
  echo "upload_dash_log.sh: rejected malformed DASH_TOKEN" >&2
  exit 64
fi

dash_url="${DASH_ENDPOINT%/}"
if [[ "$dash_url" =~ [[:cntrl:][:space:]@] ]] || ! [[ "$dash_url" =~ ^(https://dash\.hackedyour\.info|http://(127\.0\.0\.1|localhost|\[::1\])(:[0-9]{1,5})?)$ ]]; then
  echo "upload_dash_log.sh: rejected invalid DASH_ENDPOINT (must be https://dash.hackedyour.info)" >&2
  exit 64
fi

workflow_id="${CI_WORKFLOW_ID:-ci.yml}"
if ! [[ "$workflow_id" =~ ^[a-zA-Z0-9._-]+$ ]]; then
  echo "upload_dash_log.sh: invalid CI_WORKFLOW_ID (must match ^[a-zA-Z0-9._-]+\$)" >&2
  exit 64
fi

log_dir="${CI_LOG_DIR:-ci-logs/$job}"
shopt -s nullglob
logs=("$log_dir"/*.log)
if [[ "${#logs[@]}" -eq 0 ]]; then
  echo "Notice: no $log_dir/*.log files to upload"
  exit 0
fi

safe_sha="${GITHUB_SHA:-default}"
safe_sha="${safe_sha//[^a-zA-Z0-9._-]/_}"
query="provider=forgejo&owner=ThumbsUp-HQ&repo=kanban&workflow_id=${workflow_id}"
if [[ -n "${GITHUB_SHA:-}" ]]; then
  query="$query&sha=${safe_sha}"
fi

lock_name="dash-upload-${safe_sha}.lock"
lock_timeout="${CI_LOCK_TIMEOUT:-120}"
if ! [[ "$lock_timeout" =~ ^[0-9]+$ ]] || [[ "$lock_timeout" -lt 1 ]]; then
  echo "upload_dash_log.sh: invalid CI_LOCK_TIMEOUT (must be positive integer)" >&2
  exit 64
fi
LOCK_IMAGE="python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"

_scrub_log_stream() {
  python3 -c '
import os, re, sys
text = sys.stdin.read()
pem_begin = "-----BEGIN "
pem_end = "-----END "
pem_suffix = "PRIVATE KEY" + "-----"
pem_re = re.compile(
    pem_begin + r"[A-Z0-9 ]*" + pem_suffix + r"[\s\S]*?" + pem_end + r"[A-Z0-9 ]*" + pem_suffix
)
text = pem_re.sub("[REDACTED]", text)
secret_vars = (
    "COSIGN_PRIVATE_KEY",
    "COSIGN_PASSWORD",
    "DOCKERHUB_README_TOKEN",
    "DOCKERHUB_TOKEN",
    "DOCKERHUB_USERNAME",
    "SONAR_TOKEN",
    "GITHUB_RELEASE_TOKEN",
    "GITHUB_TOKEN",
    "DASH_TOKEN",
    "MASTER_KEK",
    "KB_AUTH_PEPPER",
    "KB_OPS_TOKEN",
)
secrets = []
for var in secret_vars:
    val = os.environ.get(var, "")
    if val:
        secrets.append(val)
        stripped = val.strip()
        if stripped:
            secrets.append(stripped)
        lf_norm = val.replace("\r\n", "\n")
        if lf_norm != val:
            secrets.append(lf_norm)
        escaped = lf_norm.replace("\n", "\\n")
        if escaped != lf_norm:
            secrets.append(escaped)
for secret in sorted(set(secrets), key=len, reverse=True):
    text = text.replace(secret, "[REDACTED]")
text = re.sub(r"(?i)((?:authorization:\s*)?bearer\s+)[^\s\"]+", r"\1[REDACTED]", text)
text = re.sub(
    r"\b(?:ghp|gho|ghu|ghs|ghr|glpat|xoxb|xoxp|AKIA)[A-Za-z0-9_=-]{8,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{8,}\b"
    r"|\bdckr_pat_[A-Za-z0-9_-]{8,}\b"
    r"|\bsqu_[A-Za-z0-9_-]{8,}\b"
    r"|\bkb_(?:pat|eat|agt|runner)_[A-Za-z0-9_-]{8,}\b",
    "[REDACTED]",
    text,
)
sys.stdout.write(text)
'
}

_read_append_post() {
  local body curl_cfg
  body="$(umask 077 && mktemp)"
  curl_cfg="$(umask 077 && mktemp)"
  chmod 0600 -- "$body" "$curl_cfg"
  local escaped_token="${DASH_TOKEN//\\/\\\\}"
  printf 'header = "Authorization: Bearer %s"\n' "$escaped_token" > "$curl_cfg"

  local existing
  existing="$(curl -s --max-time 20 --max-redirs 0 -K "$curl_cfg" \
    "${dash_url}/api/logs?${query}" 2>/dev/null \
    | python3 -c 'import json,sys
try:
    log = json.load(sys.stdin).get("log", "")
    if "Forgejo/Gitea logs are not natively available" not in log:
        print(log, end="")
except Exception:
    pass' 2>/dev/null || true)"
  if [[ -n "$existing" ]]; then
    printf '%s\n' "$existing" > "$body"
  fi

  {
    printf '##### job: %s #####\n' "$job"
    for f in "${logs[@]}"; do
      printf '=== %s (exit %s) ===\n' "$f" "$(cat "${f%.log}.exit" 2>/dev/null || echo '?')"
      _scrub_log_stream < "$f"
    done
  } >> "$body"

  echo "Uploading $job logs to Dash..."
  curl -s --max-time 60 --max-redirs 0 -X POST "${dash_url}/api/logs?${query}" \
    -K "$curl_cfg" \
    -H "Content-Type: text/plain" \
    --data-binary @"$body" >/dev/null || echo "Notice: Dash upload failed"
  rm -f -- "$body" "$curl_cfg"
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
  local lock_img="$LOCK_IMAGE"
  local tmp_fifo
  tmp_fifo="$(mktemp -d)"
  mkfifo "${tmp_fifo}/in" "${tmp_fifo}/out"
  docker run --rm -i -v kanban-ci-locks:/locks "$lock_img" \
    bash -c 'exec 9>"/locks/$1" && flock -w "$2" 9 && printf "READY\n" && read -r _' \
    _ "${lock_name}" "${lock_timeout}" \
    < "${tmp_fifo}/in" > "${tmp_fifo}/out" 2>/dev/null &
  local lock_pid=$!
  exec 8>"${tmp_fifo}/in"
  local ready_line=""
  IFS= read -r ready_line < "${tmp_fifo}/out" || true
  if [[ "$ready_line" != "READY" ]]; then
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

if [[ -n "${CI_LOCK_DIR:-}" ]]; then
  _run_with_local_flock "${CI_LOCK_DIR}"
elif [[ -d /locks ]]; then
  _run_with_local_flock "/locks"
elif [[ "${CI:-}" == "true" || "${CI_USE_DOCKER_LOCK:-}" == "1" ]] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  _run_with_docker_flock
else
  _run_with_local_flock "${TMPDIR:-/tmp}/kanban-ci-locks"
fi

exit 0
