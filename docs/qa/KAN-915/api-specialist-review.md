Pending Round 2 backend-architect review.

Previous Round 1/prior commit review (`3372d811`) was superseded by KAN-915 Round 2 remediation addressing Clean-Room Reality Checker findings:
1. Strict fail-closed OSV-Scanner JSON parsing across `results[]`, `packages[]`, `package.{name,version,ecosystem}`, `vulnerabilities[]`, `aliases[]`, `affected[].package`, and `groups[].ids`, plus fail-closed exit `0` empty/malformed stdout handling.
2. Exact ecosystem check (`finding.ecosystem.lower() == "pypi"`) in `filter_findings_with_openvex`.
3. `optional-dependencies` traversal in `_collect_required_non_dev` and strict validation of `pkg["dependencies"]`, `extra`, and `optional-dependencies`.
4. `resolve_sandbox_mode` enforcement and repo-root path/symlink containment guards inside `run_python_dep_audit`, removing the unreachable duplicate guard.
5. Real `ghcr.io/google/osv-scanner@sha256:d643fe87a1690564aad3675d994a2b602b03ac8284f54ee832b2222d0c0c2612` (`v2.8.1`) execution log and digest verification captured in `build-check.txt`.
