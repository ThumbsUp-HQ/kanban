# Backend, Supply-Chain & CI Architecture Specialist Review - KAN-839

- **Ticket:** `KAN-839` (`[KB-TRUST-TRIVY-VEX-08] Forgejo Trivy Container & Lockfile Zero-Critical/High Gate with OpenVEX (security/openvex.json) & PR-Isolated Cache`)
- **Scope:** Supply-chain vulnerability gating (`security/openvex.json`, `scripts/ci/run_trivy_gate.py`), Forgejo `docker-build` integration (`.forgejo/workflows/ci.yml`), operator documentation (`docs/CI.md`), and automated test coverage (`scripts/tests/test_trivy_gate.py`)
- **Status:** APPROVED

---

## 1. Security & Supply-Chain Contract Audit

| Artifact | Verified Contract | Verdict |
| :--- | :--- | :--- |
| `.gitignore` (`L41-L43`) | Scopes temporary local evidence exclusion to `/security/*` with `!/security/openvex.json` so `security/openvex.json` is tracked in Git while preserving local evidence isolation. | PASS |
| `security/openvex.json` (`L1-L8`) | Valid OpenVEX v0.2.0 JSON-LD document (`"@context": "https://openvex.dev/ns/v0.2.0"`, `"author"`, `"timestamp"`, `"version": 1`, `"statements": []`) with zero unreviewed CVE suppressions. | PASS |
| `scripts/ci/run_trivy_gate.py` (`L24-L66, L131-L273`) | Pure Python 3.12 stdlib runner; pins `ghcr.io/aquasecurity/trivy@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36` (`Apache-2.0`) via `_SHA256_PINNED_IMAGE_RE` and fails closed on unpinned images or invalid OpenVEX documents (`OpenVexValidationError`). | PASS |
| `scripts/ci/run_trivy_gate.py` (`L192-L217`) | Enforces that every `not_affected` statement declares one of the 5 OpenVEX `justification` enum values (`component_not_present`, `vulnerable_code_not_present`, `vulnerable_code_not_in_execute_path`, `vulnerable_code_cannot_be_controlled_by_adversary`, `inline_mitigations_already_exist`), non-empty `impact_statement`, and timezone-aware ISO-8601 `timestamp`. | PASS |
| `scripts/ci/run_trivy_gate.py` (`L313-L592`) | Enforces PR vs. trusted-push cache isolation: `trusted-push` mounts `kanban-ci-trivy-cache:/root/.cache/trivy` and serializes DB refresh under `flock` on `/locks/trivy-db.lock` (`_trusted_db_lock`); `ephemeral-pr` (and unset local runs) isolates cache to a temporary workspace directory (`.ci-tmp/trivy-cache-*`) cleaned up on exit, never mounting `kanban-ci-trivy-cache` or `/locks`. Refuses `trusted-push` when `GITHUB_EVENT_NAME=pull_request`. | PASS |
| `scripts/ci/run_trivy_gate.py` (`L357-L413`) | Invokes Trivy `fs` on `uv.lock` and `pnpm-lock.yaml` (never enabling `--scanners secret` over `tests/` fixtures) and `image` on `kanban:runtime-slim-${GITHUB_SHA}` and `kanban:standalone-${GITHUB_SHA}` with `--scanners vuln --severity CRITICAL,HIGH --ignore-unfixed --exit-code 1 --vex /workspace/security/openvex.json` and `--security-opt=no-new-privileges:true`. Propagates non-zero exit codes immediately. | PASS |
| `.forgejo/workflows/ci.yml` (`L435-L458`) | Runs `scripts/ci/run_and_log.sh trivy-vuln-gate -- python3 scripts/ci/run_trivy_gate.py --runtime-image "kanban:runtime-slim-${GITHUB_SHA}" --standalone-image "kanban:standalone-${GITHUB_SHA}"` immediately after `SEC-INFRA-006` zero-secrets checks and before `Upload logs to Dash` (`if: always()` final step). Passes `actionlint`. | PASS |
| `docs/CI.md` (`L29, L36-L46, L91-L99`) | Documents `trivy-vuln-gate`, `security/openvex.json`, `kanban-ci-trivy-cache`, `/locks/trivy-db.lock`, `ephemeral-pr` isolation, and `--validate-openvex`. Contains zero Unicode em/en-dashes. | PASS |

---

## 2. Fail-Closed Guarantees Verified

1. **No Untrusted Cache Poisoning (`CWE-829` / PR Isolation):** `resolve_sandbox_mode` rejects `CI_RUNNER_SANDBOX_MODE=trusted-push` whenever `GITHUB_EVENT_NAME=pull_request`, and `ephemeral-pr` never mounts `kanban-ci-trivy-cache` or `kanban-ci-locks` / `/locks`.
2. **No Secret-Scanner False Positives on Test Fixtures:** `fs` scans target `uv.lock` and `pnpm-lock.yaml` explicitly with `--scanners vuln` only, never running `--scanners secret` over `tests/`.
3. **No Unpinned Scanner Execution or Path Traversal:** `validate_pinned_trivy_image`, `validate_target_image_ref`, `validate_lockfile_rel`, and `_container_openvex_flag` enforce strict regex and `is_relative_to(repo_root)` checks fail-closed.
4. **Immediate Non-Zero Exit Propagation:** Any failure during DB refresh, lockfile `fs` scan, or container `image` scan returns the failing exit code immediately without running remaining targets.

**Verdict:** `Status: APPROVED`
