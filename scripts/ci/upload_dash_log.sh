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
#   CI_IGNORE_DEFAULT_LOCKS
#                   When set to 1, skip the default /locks check and fall back to TMPDIR
#                   (used by tests inside CI containers where /locks exists).
#   CI_LOCK_TIMEOUT Lock wait timeout in seconds (default: 120).
#
# Contract:
#   - Always exits 0 on Dash outages/lock failures: never turns a green job red.
#   - Exits 64 on invalid job name, token format, endpoint, workflow ID, timeout, or log dir.
#   - Jobs run in parallel and Dash keeps one log per (repo, sha), so the read-append-POST
#     sequence is serialized via flock (using -v kanban-ci-locks:/locks in CI).
#   - Fails closed without overwriting prior logs on lock failure or non-404 GET errors.
#   - Rejects/skips symlinks on log dirs, *.log, *.exit, and lock dirs/files.
#   - Certificate verification stays ON (no curl -k).
set -uo pipefail

_DASH_BODY_FILE=""
_DASH_GET_FILE=""
_DASH_CURL_CFG=""
_DASH_HTTP_CODE_FILE=""
_DASH_TMP_FIFO=""
_DASH_CURL_PID=""
_DASH_LOCK_PID=""
_DASH_LOCK_FD_OPEN=0
_DASH_LOCK_FD9_OPEN=0
_DASH_MAX_EXISTING_BYTES=16777216

_cleanup_dash_temp() {
  if [[ -n "${_DASH_CURL_PID}" ]]; then
    kill -TERM "${_DASH_CURL_PID}" 2>/dev/null || true
    wait "${_DASH_CURL_PID}" 2>/dev/null || true
    _DASH_CURL_PID=""
  fi
  if [[ -n "${_DASH_LOCK_PID}" ]]; then
    kill -TERM "${_DASH_LOCK_PID}" 2>/dev/null || true
    wait "${_DASH_LOCK_PID}" 2>/dev/null || true
    _DASH_LOCK_PID=""
  fi
  if [[ "${_DASH_LOCK_FD_OPEN}" -eq 1 ]]; then
    exec 8>&- 2>/dev/null || true
    _DASH_LOCK_FD_OPEN=0
  fi
  if [[ "${_DASH_LOCK_FD9_OPEN}" -eq 1 ]]; then
    exec 9>&- 2>/dev/null || true
    _DASH_LOCK_FD9_OPEN=0
  fi
  if [[ -n "${_DASH_BODY_FILE}" ]]; then
    rm -f -- "${_DASH_BODY_FILE}"
    _DASH_BODY_FILE=""
  fi
  if [[ -n "${_DASH_GET_FILE}" ]]; then
    rm -f -- "${_DASH_GET_FILE}"
    _DASH_GET_FILE=""
  fi
  if [[ -n "${_DASH_CURL_CFG}" ]]; then
    rm -f -- "${_DASH_CURL_CFG}"
    _DASH_CURL_CFG=""
  fi
  if [[ -n "${_DASH_HTTP_CODE_FILE}" ]]; then
    rm -f -- "${_DASH_HTTP_CODE_FILE}"
    _DASH_HTTP_CODE_FILE=""
  fi
  if [[ -n "${_DASH_TMP_FIFO}" ]]; then
    rm -rf -- "${_DASH_TMP_FIFO}"
    _DASH_TMP_FIFO=""
  fi
}

trap '_cleanup_dash_temp' EXIT
trap '_cleanup_dash_temp; exit 130' INT
trap '_cleanup_dash_temp; exit 143' TERM

_validate_log_dir() {
  local dir="$1"
  if [[ -z "$dir" ]] || [[ "$dir" =~ [[:cntrl:]] ]]; then
    echo "upload_dash_log.sh: invalid CI_LOG_DIR" >&2
    exit 64
  fi
  local trimmed="$dir"
  while [[ "$trimmed" == */ ]] && [[ "$trimmed" != "/" ]]; do
    trimmed="${trimmed%/}"
  done
  if [[ "$trimmed" == "/" ]]; then
    echo "upload_dash_log.sh: invalid CI_LOG_DIR (cannot be root directory)" >&2
    exit 64
  fi
  local rest="$trimmed"
  local cur=""
  if [[ "$rest" == /* ]]; then
    cur="/"
    rest="${rest#/}"
  fi
  local seg=""
  local -a parts=()
  IFS='/' read -r -a parts <<< "$rest"
  for seg in "${parts[@]}"; do
    if [[ -z "$seg" ]] || [[ "$seg" == "." ]]; then
      continue
    fi
    if [[ "$seg" == ".." ]]; then
      echo "upload_dash_log.sh: invalid CI_LOG_DIR (traversal '..' rejected)" >&2
      exit 64
    fi
    if [[ -z "$cur" ]]; then
      cur="$seg"
    elif [[ "$cur" == "/" ]]; then
      cur="/$seg"
    else
      cur="$cur/$seg"
    fi
    if [[ -L "$cur" ]]; then
      echo "upload_dash_log.sh: refusing symlinked log directory component: $cur" >&2
      exit 64
    fi
  done
  if [[ -e "$trimmed" ]] && [[ ! -d "$trimmed" ]]; then
    echo "upload_dash_log.sh: CI_LOG_DIR exists and is not a directory: $trimmed" >&2
    exit 64
  fi
}

job="${1:-}"
if ! [[ "$job" =~ ^[a-z0-9-]+$ ]]; then
  echo "upload_dash_log.sh: invalid job name (must match ^[a-z0-9-]+\$)" >&2
  exit 64
fi

DASH_ENDPOINT="${DASH_ENDPOINT:-${DASH_URL:-https://dash.hackedyour.info}}"

if [[ -z "${DASH_TOKEN:-}" ]] || [[ -z "${DASH_ENDPOINT:-}" ]]; then
  echo "Notice: DASH_TOKEN or DASH_ENDPOINT missing; skipping Dash upload"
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
_validate_log_dir "$log_dir"
while [[ "$log_dir" == */ ]] && [[ "$log_dir" != "/" ]]; do
  log_dir="${log_dir%/}"
done

shopt -s nullglob
raw_logs=("$log_dir"/*.log)
logs=()
for candidate in "${raw_logs[@]}"; do
  if [[ -L "$candidate" ]] || [[ ! -f "$candidate" ]]; then
    echo "Notice: skipping symlink or non-regular log entry: $candidate" >&2
    continue
  fi
  logs+=("$candidate")
done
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
if ! [[ "$lock_timeout" =~ ^[0-9]+$ ]] || (( 10#$lock_timeout < 1 )); then
  echo "upload_dash_log.sh: invalid CI_LOCK_TIMEOUT (must be positive integer)" >&2
  exit 64
fi
LOCK_IMAGE="python:3.12-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df"

_scrub_and_append_one_log() {
  local log_path="$1"
  local exit_path="$2"
  python3 -c '
import base64, errno, json, os, re, stat, sys, urllib.parse

log_path, exit_path = sys.argv[1], sys.argv[2]
max_log_bytes = 32 * 1024 * 1024

def _open_regular_nofollow(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            return None
        return fd
    except Exception:
        os.close(fd)
        raise

try:
    lfd = _open_regular_nofollow(log_path)
except OSError as exc:
    if exc.errno == errno.ELOOP:
        sys.stderr.write(f"Notice: skipping symlinked log file: {log_path}\n")
    else:
        sys.stderr.write(f"Notice: unable to open log file: {log_path}\n")
    sys.exit(0)
if lfd is None:
    sys.stderr.write(f"Notice: skipping non-regular log file: {log_path}\n")
    sys.exit(0)

truncated = False
chunks = []
remaining = max_log_bytes + 1
try:
    while remaining > 0:
        chunk = os.read(lfd, min(65536, remaining))
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
finally:
    os.close(lfd)
raw_log = b"".join(chunks)
if len(raw_log) > max_log_bytes:
    raw_log = raw_log[:max_log_bytes]
    truncated = True

exit_code = "?"
try:
    efd = _open_regular_nofollow(exit_path)
except OSError:
    efd = None
if efd is not None:
    try:
        raw_exit = os.read(efd, 16)
    except OSError:
        raw_exit = b""
    finally:
        os.close(efd)
    try:
        candidate = raw_exit.decode("ascii").strip(" \t\r\n")
    except UnicodeDecodeError:
        candidate = ""
    if re.fullmatch(r"(?:[0-9]{1,3}|\?)", candidate):
        exit_code = candidate

text = raw_log.decode("utf-8", errors="replace")
pem_begin = "-----BEGIN "
pem_end = "-----END "
pem_suffix = "PRIVATE KEY" + "-----"
pem_re = re.compile(
    pem_begin + r"[A-Z0-9 ]*" + pem_suffix + r"[\s\S]*?" + pem_end + r"[A-Z0-9 ]*" + pem_suffix
)
text = pem_re.sub("[REDACTED]", text)
# DOCKERHUB_USERNAME is intentionally excluded so public repo slugs are not mangled.
secret_vars = (
    "COSIGN_PRIVATE_KEY",
    "COSIGN_PASSWORD",
    "DOCKERHUB_README_TOKEN",
    "DOCKERHUB_TOKEN",
    "SONAR_TOKEN",
    "GITHUB_RELEASE_TOKEN",
    "GITHUB_TOKEN",
    "DASH_TOKEN",
    "MASTER_KEK",
    "KB_AUTH_PEPPER",
    "KB_OPS_TOKEN",
    "KANBAN_DB_PASSWORD",
)
secrets = set()

def _add_encoded_variants(val):
    raw_bytes = val.encode("utf-8")
    q_up = urllib.parse.quote(val, safe="")
    if q_up != val:
        secrets.add(q_up)
        secrets.add(re.sub(r"%[0-9A-Fa-f]{2}", lambda m: m.group(0).lower(), q_up))
    qp = urllib.parse.quote_plus(val)
    if qp != val:
        secrets.add(qp)
        secrets.add(re.sub(r"%[0-9A-Fa-f]{2}", lambda m: m.group(0).lower(), qp))
    b64_std = base64.b64encode(raw_bytes).decode("ascii")
    b64_url = base64.urlsafe_b64encode(raw_bytes).decode("ascii")
    for b64_val in (b64_std, b64_std.rstrip("="), b64_url, b64_url.rstrip("=")):
        if b64_val:
            secrets.add(b64_val)
            b64_q = urllib.parse.quote(b64_val, safe="")
            if b64_q != b64_val:
                secrets.add(b64_q)
                secrets.add(re.sub(r"%[0-9A-Fa-f]{2}", lambda m: m.group(0).lower(), b64_q))
    json_esc = json.dumps(val)[1:-1]
    if json_esc != val:
        secrets.add(json_esc)

for var in secret_vars:
    val = os.environ.get(var, "")
    if not val:
        continue
    bases = [val]
    stripped = val.strip()
    if stripped and stripped != val:
        bases.append(stripped)
    lf_norm = val.replace("\r\n", "\n")
    if lf_norm != val:
        bases.append(lf_norm)
    escaped = lf_norm.replace("\n", "\\n")
    if escaped != lf_norm:
        bases.append(escaped)
    for base in bases:
        secrets.add(base)
        if len(base) >= 4:
            _add_encoded_variants(base)

for secret in sorted(secrets, key=len, reverse=True):
    text = text.replace(secret, "[REDACTED]")
text = re.sub(r"(?i)((?:authorization:\s*)?bearer(?:\s+|%20))[^\s\"\x27]+", r"\1[REDACTED]", text)
text = re.sub(r"(?i)(authorization:\s*basic(?:\s+|%20))[A-Za-z0-9+/=_-]+", r"\1[REDACTED]", text)
text = re.sub(
    r"\b(?:ghp|gho|ghu|ghs|ghr|glpat|xoxb|xoxp|AKIA)[A-Za-z0-9_=-]{8,}\b"
    r"|\bgithub_pat_[A-Za-z0-9_]{8,}\b"
    r"|\bdckr_pat_[A-Za-z0-9_-]{8,}\b"
    r"|\bsqu_[A-Za-z0-9_-]{8,}\b"
    r"|\bkb_(?:pat|eat|agt|runner|adm|doc|setup|del|rnr_enroll)_[A-Za-z0-9_-]{8,}\b",
    "[REDACTED]",
    text,
)
sys.stdout.write(f"=== {log_path} (exit {exit_code}) ===\n")
sys.stdout.write(text)
if text and not text.endswith("\n"):
    sys.stdout.write("\n")
if truncated:
    sys.stdout.write("[truncated: log exceeded 32 MiB]\n")
' "$log_path" "$exit_path"
}

_read_append_post() {
  _DASH_BODY_FILE="$(umask 077 && mktemp)"
  _DASH_GET_FILE="$(umask 077 && mktemp)"
  _DASH_CURL_CFG="$(umask 077 && mktemp)"
  _DASH_HTTP_CODE_FILE="$(umask 077 && mktemp)"
  chmod 0600 -- "${_DASH_BODY_FILE}" "${_DASH_GET_FILE}" "${_DASH_CURL_CFG}" "${_DASH_HTTP_CODE_FILE}"
  local escaped_token="${DASH_TOKEN//\\/\\\\}"
  escaped_token="${escaped_token//\"/\\\"}"
  printf 'header = "Authorization: Bearer %s"\n' "$escaped_token" > "${_DASH_CURL_CFG}"

  local http_code="" curl_rc=0
  curl -sS --max-time 20 --max-redirs 0 \
    --max-filesize "${_DASH_MAX_EXISTING_BYTES}" \
    -K "${_DASH_CURL_CFG}" \
    -o "${_DASH_GET_FILE}" \
    -w '%{http_code}' \
    "${dash_url}/api/logs?${query}" \
    > "${_DASH_HTTP_CODE_FILE}" 2>/dev/null &
  _DASH_CURL_PID=$!
  wait "${_DASH_CURL_PID}" || curl_rc=$?
  _DASH_CURL_PID=""
  http_code="$(cat "${_DASH_HTTP_CODE_FILE}" 2>/dev/null || true)"

  if [[ "$curl_rc" -ne 0 ]]; then
    echo "Notice: failed to fetch existing Dash log (curl exit ${curl_rc}); aborting upload to avoid overwriting" >&2
    _cleanup_dash_temp
    return 0
  fi

  case "$http_code" in
    404)
      : > "${_DASH_BODY_FILE}"
      ;;
    200)
      if ! python3 -c '
import json, sys

max_bytes = int(sys.argv[1])
get_path = sys.argv[2]
body_path = sys.argv[3]
with open(get_path, "rb") as fh:
    raw = fh.read(max_bytes + 1)
if len(raw) > max_bytes:
    sys.stderr.write("Notice: existing Dash log exceeded size cap; aborting upload\n")
    sys.exit(1)
try:
    payload = json.loads(raw.decode("utf-8"))
except (UnicodeDecodeError, json.JSONDecodeError):
    sys.stderr.write("Notice: invalid JSON from Dash GET /api/logs; aborting upload\n")
    sys.exit(1)
if not isinstance(payload, dict) or not isinstance(payload.get("log"), str):
    sys.stderr.write("Notice: unexpected Dash GET /api/logs schema; aborting upload\n")
    sys.exit(1)
existing = payload["log"]
with open(body_path, "wb") as out:
    if existing:
        encoded = existing.encode("utf-8")
        out.write(encoded)
        if not existing.endswith("\n"):
            out.write(b"\n")
' "${_DASH_MAX_EXISTING_BYTES}" "${_DASH_GET_FILE}" "${_DASH_BODY_FILE}"; then
        echo "Notice: aborting Dash upload to avoid overwriting existing log" >&2
        _cleanup_dash_temp
        return 0
      fi
      ;;
    *)
      echo "Notice: unexpected HTTP ${http_code} fetching existing Dash log; aborting upload to avoid overwriting" >&2
      _cleanup_dash_temp
      return 0
      ;;
  esac

  {
    printf '##### job: %s #####\n' "$job"
    for f in "${logs[@]}"; do
      _scrub_and_append_one_log "$f" "${f%.log}.exit"
    done
  } >> "${_DASH_BODY_FILE}"

  echo "Uploading $job logs to Dash..."
  local post_rc=0
  curl -s --max-time 60 --max-redirs 0 -X POST "${dash_url}/api/logs?${query}" \
    -K "${_DASH_CURL_CFG}" \
    -H "Content-Type: text/plain" \
    --data-binary @"${_DASH_BODY_FILE}" >/dev/null &
  _DASH_CURL_PID=$!
  wait "${_DASH_CURL_PID}" || post_rc=$?
  _DASH_CURL_PID=""
  if [[ "$post_rc" -ne 0 ]]; then
    echo "Notice: Dash upload failed"
  fi
  _cleanup_dash_temp
}

_verify_lock_dir() {
  local lock_dir="$1"
  local strict_mode="$2"
  if [[ -z "$lock_dir" ]] || [[ "$lock_dir" =~ [[:cntrl:]] ]]; then
    echo "Notice: invalid lock directory; aborting Dash upload" >&2
    return 1
  fi
  local rest="$lock_dir"
  local cur=""
  if [[ "$rest" == /* ]]; then
    cur="/"
    rest="${rest#/}"
  fi
  local seg=""
  local -a parts=()
  IFS='/' read -r -a parts <<< "$rest"
  for seg in "${parts[@]}"; do
    if [[ -z "$seg" ]] || [[ "$seg" == "." ]]; then
      continue
    fi
    if [[ "$seg" == ".." ]]; then
      echo "Notice: traversal in lock directory; aborting Dash upload" >&2
      return 1
    fi
    if [[ -z "$cur" ]]; then
      cur="$seg"
    elif [[ "$cur" == "/" ]]; then
      cur="/$seg"
    else
      cur="$cur/$seg"
    fi
    if [[ -L "$cur" ]]; then
      echo "Notice: refusing symlinked lock directory component: $cur" >&2
      return 1
    fi
  done
  if [[ ! -d "$lock_dir" ]]; then
    if ! (umask 077 && mkdir -p -- "$lock_dir" 2>/dev/null); then
      echo "Notice: unable to create lock directory $lock_dir; aborting Dash upload" >&2
      return 1
    fi
  fi
  if ! python3 -c '
import os, stat, sys

lock_dir = sys.argv[1]
strict_mode = sys.argv[2] == "1"
st = os.lstat(lock_dir)
if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
    sys.exit(1)
if strict_mode:
    if st.st_uid != os.getuid():
        sys.exit(2)
    if (st.st_mode & 0o022) != 0:
        sys.exit(3)
' "$lock_dir" "$strict_mode"; then
    echo "Notice: unsafe lock directory $lock_dir (owner/mode/symlink check failed); aborting Dash upload" >&2
    return 1
  fi
  return 0
}

_run_with_local_flock() {
  local lock_dir="$1"
  local strict_mode="$2"
  if ! _verify_lock_dir "$lock_dir" "$strict_mode"; then
    return 0
  fi
  if ! command -v flock >/dev/null 2>&1; then
    echo "Notice: flock unavailable; aborting Dash upload to avoid overwriting" >&2
    return 0
  fi
  local lock_file="${lock_dir}/${lock_name}"
  if [[ -L "$lock_file" ]] || { [[ -e "$lock_file" ]] && [[ ! -f "$lock_file" ]]; }; then
    echo "Notice: refusing symlink or non-regular lock file: $lock_file" >&2
    return 0
  fi
  umask 077
  exec 9>"$lock_file"
  _DASH_LOCK_FD9_OPEN=1
  if ! flock -w "$lock_timeout" 9; then
    echo "Notice: Dash upload lock timed out; aborting upload to avoid overwriting" >&2
    exec 9>&- 2>/dev/null || true
    _DASH_LOCK_FD9_OPEN=0
    return 0
  fi
  _read_append_post
  exec 9>&- 2>/dev/null || true
  _DASH_LOCK_FD9_OPEN=0
}

_run_with_docker_flock() {
  local lock_img="$LOCK_IMAGE"
  _DASH_TMP_FIFO="$(umask 077 && mktemp -d)"
  mkfifo "${_DASH_TMP_FIFO}/in" "${_DASH_TMP_FIFO}/out"
  docker run --rm -i \
    --security-opt=no-new-privileges:true \
    --cap-drop=ALL \
    -v kanban-ci-locks:/locks \
    "$lock_img" \
    bash -c '[[ ! -L "/locks/$1" ]] && exec 9>"/locks/$1" && flock -w "$2" 9 && printf "READY\n" && read -r _' \
    _ "${lock_name}" "${lock_timeout}" \
    < "${_DASH_TMP_FIFO}/in" > "${_DASH_TMP_FIFO}/out" 2>/dev/null &
  _DASH_LOCK_PID=$!
  exec 8>"${_DASH_TMP_FIFO}/in"
  _DASH_LOCK_FD_OPEN=1
  local ready_line=""
  IFS= read -r ready_line < "${_DASH_TMP_FIFO}/out" || true
  if [[ "$ready_line" != "READY" ]]; then
    exec 8>&- 2>/dev/null || true
    _DASH_LOCK_FD_OPEN=0
    wait "${_DASH_LOCK_PID}" 2>/dev/null || true
    _DASH_LOCK_PID=""
    _cleanup_dash_temp
    echo "Notice: docker volume lock unavailable or timed out; aborting upload to avoid overwriting" >&2
    return 0
  fi
  _read_append_post
  printf '\n' >&8 || true
  exec 8>&- 2>/dev/null || true
  _DASH_LOCK_FD_OPEN=0
  wait "${_DASH_LOCK_PID}" 2>/dev/null || true
  _DASH_LOCK_PID=""
  _cleanup_dash_temp
}

if [[ -n "${CI_LOCK_DIR:-}" ]]; then
  _run_with_local_flock "${CI_LOCK_DIR}" "0"
elif [[ "${CI_USE_DOCKER_LOCK:-}" == "1" ]] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  _run_with_docker_flock
elif [[ "${CI_IGNORE_DEFAULT_LOCKS:-}" != "1" ]] && [[ -d /locks ]]; then
  _run_with_local_flock "/locks" "0"
elif [[ "${CI:-}" == "true" ]] && command -v docker >/dev/null 2>&1 && docker info >/dev/null 2>&1; then
  _run_with_docker_flock
else
  _run_with_local_flock "${TMPDIR:-/tmp}/kanban-ci-locks" "1"
fi

exit 0
