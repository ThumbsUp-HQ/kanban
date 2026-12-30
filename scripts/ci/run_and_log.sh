#!/usr/bin/env bash
# Run a command, tee combined stdout/stderr to ci-logs/<job>/<logname>.log and
# record its exit code in ci-logs/<job>/<logname>.exit (KB-P0-06).
#
# Usage: run_and_log.sh <logname> -- <command> [args...]
#
# Contract:
#   - <logname> must match ^[a-z0-9-]+$ (else exit 64, nothing written).
#   - Log directory is $CI_LOG_DIR (default: ci-logs/${CI_JOB_NAME:-default}).
#   - Rejects traversal ('..'), control chars, root '/', and symlinked segments.
#   - Refuses symlinks/non-regular targets for .log and .exit; creates both 0600.
#   - Exit status is the wrapped command's exit status (pipefail semantics).
#   - No eval, no shell re-parsing: the command is executed as an argv vector.
set -euo pipefail

if [[ "$#" -lt 3 ]] || [[ "$2" != "--" ]]; then
  echo "usage: run_and_log.sh <logname> -- <command> [args...]" >&2
  exit 64
fi

logname="$1"
shift 2

if ! [[ "$logname" =~ ^[a-z0-9-]+$ ]]; then
  echo "run_and_log.sh: invalid log name (must match ^[a-z0-9-]+\$)" >&2
  exit 64
fi

_validate_log_dir() {
  local dir="$1"
  if [[ -z "$dir" ]] || [[ "$dir" =~ [[:cntrl:]] ]]; then
    echo "run_and_log.sh: invalid CI_LOG_DIR" >&2
    exit 64
  fi
  local trimmed="$dir"
  while [[ "$trimmed" == */ ]] && [[ "$trimmed" != "/" ]]; do
    trimmed="${trimmed%/}"
  done
  if [[ "$trimmed" == "/" ]]; then
    echo "run_and_log.sh: invalid CI_LOG_DIR (cannot be root directory)" >&2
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
      echo "run_and_log.sh: invalid CI_LOG_DIR (traversal '..' rejected)" >&2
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
      echo "run_and_log.sh: refusing symlinked log directory component: $cur" >&2
      exit 64
    fi
  done
  if [[ -e "$trimmed" ]] && [[ ! -d "$trimmed" ]]; then
    echo "run_and_log.sh: CI_LOG_DIR exists and is not a directory: $trimmed" >&2
    exit 64
  fi
}

log_dir="${CI_LOG_DIR:-ci-logs/${CI_JOB_NAME:-default}}"
_validate_log_dir "$log_dir"
while [[ "$log_dir" == */ ]] && [[ "$log_dir" != "/" ]]; do
  log_dir="${log_dir%/}"
done

log_file="$log_dir/$logname.log"
exit_file="$log_dir/$logname.exit"

if [[ -L "$log_file" ]] || [[ -L "$exit_file" ]]; then
  echo "run_and_log.sh: refusing symlink target for log or exit file" >&2
  exit 64
fi
if { [[ -e "$log_file" ]] && [[ ! -f "$log_file" ]]; } || { [[ -e "$exit_file" ]] && [[ ! -f "$exit_file" ]]; }; then
  echo "run_and_log.sh: refusing non-regular target for log or exit file" >&2
  exit 64
fi

mkdir -p -- "$log_dir"
if [[ -L "$log_dir" ]] || [[ ! -d "$log_dir" ]]; then
  echo "run_and_log.sh: log directory is invalid or symlinked: $log_dir" >&2
  exit 64
fi

# Atomic O_NOFOLLOW + 0600 (umask 077) tee without altering the wrapped command's umask.
rc=0
"$@" 2>&1 | (
  umask 077
  exec python3 -c '
import errno, os, stat, sys

log_dir, file_name = sys.argv[1], sys.argv[2]
dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
file_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
try:
    dfd = os.open(log_dir, dir_flags)
except OSError as exc:
    sys.stderr.write(f"run_and_log.sh: refusing log dir ({exc})\n")
    sys.exit(64)
try:
    try:
        lfd = os.open(file_name, file_flags, 0o600, dir_fd=dfd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            sys.stderr.write(f"run_and_log.sh: refusing symlink {file_name}\n")
        else:
            sys.stderr.write(f"run_and_log.sh: failed to open {file_name} ({exc})\n")
        sys.exit(64)
    try:
        if not stat.S_ISREG(os.fstat(lfd).st_mode):
            sys.stderr.write(f"run_and_log.sh: refusing non-regular file {file_name}\n")
            sys.exit(64)
        os.fchmod(lfd, 0o600)
        while True:
            chunk = os.read(0, 65536)
            if not chunk:
                break
            view = memoryview(chunk)
            sent = 0
            while sent < len(chunk):
                sent += os.write(1, view[sent:])
            sent = 0
            while sent < len(chunk):
                sent += os.write(lfd, view[sent:])
    finally:
        os.close(lfd)
finally:
    os.close(dfd)
' "$log_dir" "$logname.log"
) || rc=$?

# Write exit code atomically without following symlinks and enforcing mode 0600.
if ! (
  umask 077
  exec python3 -c '
import errno, os, stat, sys

log_dir, file_name, rc_val = sys.argv[1], sys.argv[2], sys.argv[3]
dir_flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | os.O_NOFOLLOW
file_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
try:
    dfd = os.open(log_dir, dir_flags)
except OSError as exc:
    sys.stderr.write(f"run_and_log.sh: refusing log dir ({exc})\n")
    sys.exit(64)
try:
    try:
        efd = os.open(file_name, file_flags, 0o600, dir_fd=dfd)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            sys.stderr.write(f"run_and_log.sh: refusing symlink {file_name}\n")
        else:
            sys.stderr.write(f"run_and_log.sh: failed to open {file_name} ({exc})\n")
        sys.exit(64)
    try:
        if not stat.S_ISREG(os.fstat(efd).st_mode):
            sys.stderr.write(f"run_and_log.sh: refusing non-regular file {file_name}\n")
            sys.exit(64)
        os.fchmod(efd, 0o600)
        data = f"{rc_val}\n".encode("ascii")
        view = memoryview(data)
        sent = 0
        while sent < len(data):
            sent += os.write(efd, view[sent:])
    finally:
        os.close(efd)
finally:
    os.close(dfd)
' "$log_dir" "$logname.exit" "$rc"
); then
  exit 64
fi
exit "$rc"
