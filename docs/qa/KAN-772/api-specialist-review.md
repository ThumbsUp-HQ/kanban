# API Specialist Review - KAN-772 (`[SEC-SNDBX-002][CRITICAL]`)

- **Ticket:** `KAN-772` - `ci_check_run` Gate DNS-Rebinding SSRF, Unbound Host Bypass, and Air-Gap Mode Bypass
- **Commit Reviewed:** `71fcea03` (merged locally on `main`)
- **Reviewer Role:** Backend Architect (`backend-architect` subagent)
- **Verdict:** **APPROVED**

---

## Executive Summary

Commit `71fcea03` closes all three `CWE-918` SSRF, host-binding, and air-gap bypasses in `kanban/workflows/attestation_gate.py` and `kanban/workflows/engine.py` while preserving GitHub, GitLab (including nested subgroups), Forgejo (including custom HTTPS ports and IPv6), offline `slsa_provenance` gates, and hookless transitions:

1. **Strict `ProjectRepoBinding` Host/Port/Repo Binding (`kanban/workflows/attestation_gate.py`, `kanban/workflows/engine.py`):**
   - `_validate_target_and_binding` enforces 7-to-64 hex `head_sha` format and validates `ci_run_url` against `allowed_repo_urls` via `_repo_binding_matches` (host, port, and `owner/repo`) **before** any DNS lookup or HTTP request, failing closed with `CI_REPO_BINDING_MISMATCH`.
   - `TransitionEngine._evaluate_deterministic_gates` queries `ProjectRepoBinding.remote_url` for `issue.project_id` and fails closed with `409 PROVENANCE_ATTESTATION_FAILED` (`error_code: "CI_REPO_BINDING_MISMATCH"`) when no binding exists.
2. **True DNS-Pinned TLS Transport with SNI (`kanban/workflows/attestation_gate.py`):**
   - `_resolve_and_build_pinned_request` resolves `target.api_host` via `resolve_and_select_pinned_ip`, verifies `is_public_global_ip(pinned_ip)`, and builds a literal IP URL (`https://{ip_host_repr}{port_suffix}{target.api_path}`) paired with `Host: {host_header}` and `extensions={"sni_hostname": target.api_host}`.
   - `_fetch_ci_json` enforces `timeout=10.0`, `follow_redirects=False`, `trust_env=False`, and `validate_not_redirect(resp.status_code, original_host=target.api_host)`.
3. **Mandatory Non-Empty `head_sha` Equality Across All Providers (`kanban/workflows/attestation_gate.py`):**
   - GitHub, GitLab, and Forgejo response evaluators all require a non-empty SHA matching `clean_sha`, returning `verified=False` (`status="sha_mismatch"`) when upstream omits or mismatches the commit SHA.
4. **Fail-Closed Air-Gap Mode Wiring (`kanban/workflows/engine.py`, `kanban/workflows/attestation_gate.py`):**
   - `TransitionEngine.__init__` initializes `self.air_gap_mode = bool(air_gap_mode) or resolve_air_gap_mode(get_settings())`.
   - `_evaluate_deterministic_gates` computes `effective_air_gap = self.air_gap_mode or resolve_air_gap_mode(get_settings()) or ws_air_gap` (querying `WorkspaceSettings.air_gap_mode`), raises `403 AIR_GAP_EGRESS_BLOCKED` with zero DNS/HTTP egress, and persists rejected `WorkflowHookInvocation` and `WorkflowTransitionExecution` audit records.

---

## API Contract, Error Codes & Verification Evidence

- **Error Codes:** Canonical `403 AIR_GAP_EGRESS_BLOCKED`, `409 PROVENANCE_ATTESTATION_FAILED` (`CI_REPO_BINDING_MISMATCH`), `SSRF_TARGET_BLOCKED`, and `CI_CHECK_RUN_FAILED`.
- **Tests & Coverage (`docs/qa/KAN-772/unit-test-results.txt`, `EXIT_CODE=0`):**
  - `kanban/tests/workflows/test_sec_sndbx_002.py` (`-W error`): **4 passed in 1.88s**.
  - DoD suite (`test_sec_sndbx_002.py` + `kanban/tests/sandbox/`): **96 passed in 6.75s**.
  - Full `kanban/tests/workflows/` suite: **142 passed in 117.08s** (`TOTAL: 1032 stmts, 244 branches -> 96%`; `attestation_gate.py` **96%**, `engine.py` **96%**, `test_sec_sndbx_002.py` **97%**).
- **Static Gates (`docs/qa/KAN-772/build-check.txt`, `EXIT_CODE=0`):** `ruff check`, `ruff format --check` (`3627 files`), `mypy` (`1542 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken`), and `scripts.check_no_dashes --all`.

## Final Verdict

**APPROVED** - Commit `71fcea03` completely closes `SEC-SNDBX-002` with repo-bound CI targets, literal-IP pinned TLS+SNI transport, mandatory SHA matching, air-gap wiring, and `96%` coverage on all touched modules.
