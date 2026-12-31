#!/usr/bin/env bash
# Drop-in Forgejo server-side Git pre-receive hook for ThumbsUp-HQ/kanban.
#
# Rejects any `git push` introducing un-allowlisted API keys, cloud tokens,
# PEM private keys, or internal platform tokens before Forgejo accepts the ref.
#
# Server installation (on Forgejo host, e.g. 192.168.1.100):
#   1. Copy scripts/ci/secret_scan_gate.py and .secret-scan-baseline.json to
#      /var/lib/forgejo/hooks/secret-gate/ (readable by the git/forgejo user).
#   2. Copy this script to:
#      <FORGEJO_REPO_ROOT>/thumbsup-hq/kanban.git/hooks/pre-receive.d/10-secret-gate
#      (or configure globally in Forgejo's global hooks directory).
#   3. chmod +x 10-secret-gate
#   4. Requires Python 3.10+ on the Forgejo host (zero pip dependencies).

set -euo pipefail

GATE_DIR="${FORGEJO_SECRET_GATE_DIR:-/var/lib/forgejo/hooks/secret-gate}"
SCANNER="${GATE_DIR}/secret_scan_gate.py"
BASELINE="${GATE_DIR}/.secret-scan-baseline.json"

if [[ ! -f "$SCANNER" || -L "$SCANNER" ]]; then
  echo "ERROR: Forgejo secret gate scanner missing or symlink at ${SCANNER}; failing closed." >&2
  exit 1
fi

if [[ ! -f "$BASELINE" || -L "$BASELINE" ]]; then
  echo "ERROR: Forgejo secret gate baseline missing or symlink at ${BASELINE}; failing closed." >&2
  exit 1
fi

exec python3 -I -B "$SCANNER" --pre-receive --repo "${GIT_DIR:-.}" --baseline "$BASELINE"
