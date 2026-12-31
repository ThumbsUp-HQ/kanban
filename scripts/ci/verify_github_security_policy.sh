#!/usr/bin/env bash
# Audit (default) or enforce (--apply) the GitHub security & CI-isolation policy
# for ThumbsUp-HQ/kanban.
#
# Usage:
#   scripts/ci/verify_github_security_policy.sh [--apply] [--repo OWNER/REPO]
#
# Policy enforced:
#   - GitHub Actions enabled ONLY for GitHub-owned managed security scanners:
#     * allowed_actions = selected
#     * github_owned_allowed = true, verified_allowed = false
#     * sha_pinning_required = true
#     * default_workflow_permissions = read, can_approve_pull_request_reviews = false
#     * fork PR approval_policy = all_external_contributors
#     * 0 Actions secrets, 0 Dependabot secrets, 0 Environments, 0 self-hosted runners
#     * 0 custom .github/workflows/* workflows active on GitHub
#   - All available public-repo security alerts & protections enabled:
#     * Dependabot vulnerability alerts
#     * Dependabot automated security updates
#     * Secret scanning + Push protection
#     * Private vulnerability reporting
#     * Immutable releases
#     * CodeQL Default Setup (state=configured, query_suite=extended)

set -euo pipefail

REPO="ThumbsUp-HQ/kanban"
APPLY=false

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply)
      APPLY=true
      shift
      ;;
    --repo)
      REPO="${2:?--repo requires OWNER/REPO}"
      shift 2
      ;;
    -h|--help)
      sed -n '2,23p' "$0"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if ! command -v gh >/dev/null 2>&1; then
  echo "ERROR: gh CLI is required." >&2
  exit 1
fi

if ! command -v jq >/dev/null 2>&1; then
  echo "ERROR: jq is required." >&2
  exit 1
fi

if [[ "$APPLY" == "true" ]]; then
  echo "Applying GitHub security & CI-isolation policy to ${REPO}..."
  gh api --method PUT "repos/${REPO}/actions/permissions" \
    -F enabled=true \
    -f allowed_actions=selected \
    -F sha_pinning_required=true >/dev/null

  gh api --method PUT "repos/${REPO}/actions/permissions/selected-actions" \
    -F github_owned_allowed=true \
    -F verified_allowed=false >/dev/null

  gh api --method PUT "repos/${REPO}/actions/permissions/workflow" \
    -f default_workflow_permissions=read \
    -F can_approve_pull_request_reviews=false >/dev/null

  gh api --method PUT "repos/${REPO}/actions/permissions/fork-pr-contributor-approval" \
    -f approval_policy=all_external_contributors >/dev/null

  gh api --method PUT "repos/${REPO}/vulnerability-alerts" >/dev/null
  gh api --method PUT "repos/${REPO}/automated-security-fixes" >/dev/null
  gh api --method PUT "repos/${REPO}/private-vulnerability-reporting" >/dev/null
  gh api --method PUT "repos/${REPO}/immutable-releases" >/dev/null

  gh api --method PATCH "repos/${REPO}" --input - >/dev/null <<'JSON'
{
  "security_and_analysis": {
    "dependabot_security_updates": { "status": "enabled" },
    "secret_scanning": { "status": "enabled" },
    "secret_scanning_push_protection": { "status": "enabled" }
  }
}
JSON

  current_cs_state="$(gh api "repos/${REPO}/code-scanning/default-setup" --jq '.state')"
  current_cs_suite="$(gh api "repos/${REPO}/code-scanning/default-setup" --jq '.query_suite')"
  if [[ "$current_cs_state" != "configured" || "$current_cs_suite" != "extended" ]]; then
    gh api --method PATCH "repos/${REPO}/code-scanning/default-setup" --input - >/dev/null <<'JSON'
{
  "state": "configured",
  "query_suite": "extended",
  "languages": ["javascript-typescript", "python"]
}
JSON
  fi
fi

failures=0
check_eq() {
  local label="$1"
  local actual="$2"
  local expected="$3"
  if [[ "$actual" == "$expected" ]]; then
    printf '  [PASS] %s = %s\n' "$label" "$actual"
  else
    printf '  [FAIL] %s: expected=%s actual=%s\n' "$label" "$expected" "$actual" >&2
    failures=$((failures + 1))
  fi
}

echo "Auditing GitHub security & CI-isolation policy on ${REPO}..."

actions_perm="$(gh api "repos/${REPO}/actions/permissions")"
check_eq "actions.enabled" "$(jq -r '.enabled' <<<"$actions_perm")" "true"
check_eq "actions.allowed_actions" "$(jq -r '.allowed_actions' <<<"$actions_perm")" "selected"
check_eq "actions.sha_pinning_required" "$(jq -r '.sha_pinning_required' <<<"$actions_perm")" "true"

selected_actions="$(gh api "repos/${REPO}/actions/permissions/selected-actions")"
check_eq "selected_actions.github_owned_allowed" "$(jq -r '.github_owned_allowed' <<<"$selected_actions")" "true"
check_eq "selected_actions.verified_allowed" "$(jq -r '.verified_allowed' <<<"$selected_actions")" "false"

wf_perm="$(gh api "repos/${REPO}/actions/permissions/workflow")"
check_eq "workflow.default_workflow_permissions" "$(jq -r '.default_workflow_permissions' <<<"$wf_perm")" "read"
check_eq "workflow.can_approve_pull_request_reviews" "$(jq -r '.can_approve_pull_request_reviews' <<<"$wf_perm")" "false"

fork_perm="$(gh api "repos/${REPO}/actions/permissions/fork-pr-contributor-approval")"
check_eq "fork_pr.approval_policy" "$(jq -r '.approval_policy' <<<"$fork_perm")" "all_external_contributors"

check_eq "actions.secrets_count" "$(gh api "repos/${REPO}/actions/secrets" --jq '.total_count')" "0"
check_eq "dependabot.secrets_count" "$(gh api "repos/${REPO}/dependabot/secrets" --jq '.total_count')" "0"
check_eq "repo.environments_count" "$(gh api "repos/${REPO}/environments" --jq '.total_count')" "0"
check_eq "actions.runners_count" "$(gh api "repos/${REPO}/actions/runners" --jq '.total_count')" "0"

custom_wf_count="$(gh api "repos/${REPO}/actions/workflows" --jq '[.workflows[] | select(.path | startswith(".github/workflows/"))] | length')"
check_eq "actions.custom_github_workflows_count" "$custom_wf_count" "0"

if gh api "repos/${REPO}/vulnerability-alerts" >/dev/null 2>&1; then
  check_eq "dependabot.vulnerability_alerts" "enabled" "enabled"
else
  check_eq "dependabot.vulnerability_alerts" "disabled" "enabled"
fi

repo_sec="$(gh api "repos/${REPO}" --jq '.security_and_analysis')"
check_eq "security.dependabot_security_updates" "$(jq -r '.dependabot_security_updates.status' <<<"$repo_sec")" "enabled"
check_eq "security.secret_scanning" "$(jq -r '.secret_scanning.status' <<<"$repo_sec")" "enabled"
check_eq "security.secret_scanning_push_protection" "$(jq -r '.secret_scanning_push_protection.status' <<<"$repo_sec")" "enabled"

check_eq "security.private_vulnerability_reporting" "$(gh api "repos/${REPO}/private-vulnerability-reporting" --jq '.enabled')" "true"
check_eq "security.immutable_releases" "$(gh api "repos/${REPO}/immutable-releases" --jq '.enabled')" "true"

cs_setup="$(gh api "repos/${REPO}/code-scanning/default-setup")"
check_eq "code_scanning.state" "$(jq -r '.state' <<<"$cs_setup")" "configured"
check_eq "code_scanning.query_suite" "$(jq -r '.query_suite' <<<"$cs_setup")" "extended"

if [[ "$failures" -gt 0 ]]; then
  echo "Policy audit FAILED with ${failures} violation(s)." >&2
  exit 1
fi

echo "All GitHub security & CI-isolation checks PASSED."
