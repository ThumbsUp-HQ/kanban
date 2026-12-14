## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/custom_fields/approvals.py` | `L23-L29, L123-L198, L353-L451, L459-L484, L519-L560` | Primary Source |
| `kanban/custom_fields/executor.py` | `L14-L20, L33-L40, L531-L621, L1110-L1120, L1130-L1142` | Primary Source |
| `kanban/tests/custom_fields/test_approvals_matrix.py` | `L379-L385` | Test |
| `kanban/tests/custom_fields/test_custom_field_approvals_api.py` | `L221-L232, L253-L279, L499-L510, L539-L553, L644-L655, L692-L716` | Test |
| `kanban/tests/custom_fields/test_executor_cache.py` | `L250-L256, L295-L301, L352-L358, L399-L405` | Test |
| `kanban/tests/custom_fields/test_executor_unit.py` | `L466-L477` | Test |
| `kanban/tests/custom_fields/test_manifest_and_formula_security.py` | `L480-L491, L525-L531` | Test |
| `kanban/tests/custom_fields/test_preset_formulas_e2e.py` | `L388-L395` | Test |
| `kanban/tests/custom_fields/test_safe_formula_unit.py` | `L8-L14, L96-L107, L141-L152` | Test |
| `kanban/tests/security/test_workspace_admin_project_rbac.py` | `L204-L217, L228-L247` | Test |
| `kanban/tests/workflows/test_sec_sndbx_010.py` | `L1-L1329` | Test |

---
# Verification Proof Packet - KAN-713 (SEC-SNDBX-010)

## Summary of Changes
- **Target Module 1 (`kanban/custom_fields/approvals.py`):**
  - `CustomFieldApprovalService.approve`:
    - Replaced unlocked `session.get()` calls with deterministic `FOR UPDATE` row locking (`select(...).where(...).with_for_update().execution_options(populate_existing=True)`), locking `CustomFieldDefinition` first and `CustomFieldApproval` second to match `custom_field_manifest_tamper_revoke` trigger lock ordering and prevent AB-BA deadlocks and TOCTOU races.
    - Verified live `compute_field_manifest_sha256(...)` against `definition.manifest_sha256` alongside `row.manifest_sha256` and `payload.manifest_sha256` (after `_check_approver_tier` so unauthorized callers receive 403 `INSUFFICIENT_APPROVER_TIER` without a manifest oracle).
    - Forbidden self-approval (`caller.principal_id == row.requested_by_id`) fail-closed across ALL tiers (`PROJECT_ADMIN`, `WORKSPACE_ADMIN`, `SERVER_ADMIN_DUAL`) with HTTP 409 `SELF_APPROVAL_FORBIDDEN`.
    - Normalized naive UTC `aal2_verified_at` timestamps cleanly in the AAL2 freshness check (`<= 900s`).
  - `assert_execution_authorized`:
    - Recomputes `compute_field_manifest_sha256(...)` live from `definition`'s current columns (`script_source`, `output_format`, `output_format_metadata`, `tier`, `target_scope`, `credential_mode`, `egress_allowlist`, `wasm_module_sha256`) and verifies constant-time equality (`hmac.compare_digest`) against both `definition.manifest_sha256` and `approval.manifest_sha256`, plus `target_scope`, `credential_mode`, and `required_tier`.
    - Rejects `approval.primary_approver_id == approval.requested_by_id` fail-closed.
    - Explicitly enforces `approval.secondary_approver_id is not None`, `approval.secondary_approver_id != approval.primary_approver_id`, and `approval.secondary_approver_id != approval.requested_by_id` whenever `SERVER_ADMIN_DUAL` applies.
- **Target Module 2 (`kanban/custom_fields/executor.py`):**
  - `CustomFieldExecutor.test_execute`:
    - Enforces service-layer AAL2 authentication, MCP admin-provenance check, `mfa_pending` rejection, `kb_auth.session_touch_aal2` sliding-window validation when `session_id` is present, and `aal2_verified_at` / `aal2_expires_at` freshness (`<= 900s`) via `_enforce_test_execute_aal2` / `_validate_aal2_timestamps`.
    - Enforces `enforce_secret_push_protection` on `body.script_source` (when not raw base64 Wasm `AGFzbQ...`) and `_scan_value_for_secrets` on `body.output_format_metadata` prior to execution.
    - Clamps `scope` to `"PROJECT"` and `credential_mode` to `"INVOKING_USER"` in the JSON payload passed to Wasm / nsjail runners so unapproved caller-supplied escalated scope/mode claims never reach sandboxed execution.
- **New Security Regression Suite (`kanban/tests/workflows/test_sec_sndbx_010.py`):**
  - Category 1 (`test_sec_sndbx_010_positive_distinct_approvals_execution_and_test_execute`): Verifies distinct-principal approvals across `PROJECT_ADMIN`, `WORKSPACE_ADMIN`, and `SERVER_ADMIN_DUAL` (both `SERVER_ADMIN_SP` and `INVOKING_USER`), `assert_execution_authorized`, and AAL2 `test-execute`.
  - Category 2:
    - `test_sec_sndbx_010_exploit_for_update_lock_order_verified`: Verifies SQL `FOR UPDATE` locks execute on `custom_field_definitions` then `custom_field_approvals`.
    - `test_sec_sndbx_010_exploit_concurrent_mutation_and_double_approve_race`: Real two-connection PostgreSQL concurrency test verifying concurrent manifest mutation revokes approval (`409 MANIFEST_MISMATCH`) and concurrent double-approve serializes cleanly (`APPROVED` + `APPROVAL_ALREADY_RESOLVED`).
    - `test_sec_sndbx_010_exploit_self_approval_rejected_all_tiers`: Verifies `409 SELF_APPROVAL_FORBIDDEN` across `PROJECT_ADMIN`, `WORKSPACE_ADMIN`, and `SERVER_ADMIN_DUAL` (both primary and secondary), plus `409 DUAL_CONTROL_DISTINCT_APPROVER_REQUIRED`.
    - `test_sec_sndbx_010_exploit_assert_execution_authorized_live_manifest_and_dual_control`: Verifies fail-closed `ApprovalRevokedError("APPROVAL_REVOKED")` on live column tampering without updating `manifest_sha256`, invalid `egress_allowlist`, missing/colliding dual approver IDs, and scope/tier mismatch.
    - `test_sec_sndbx_010_exploit_test_execute_aal2_secret_scan_and_scope_clamp`: Verifies 403 `AAL2_REQUIRED`, pre-execution 422 `SECRET_DETECTED_IN_PAYLOAD`, and `"PROJECT"`/`"INVOKING_USER"` clamping in Wasm and nsjail inputs.
  - Category 3 (`test_sec_sndbx_010_mode_parity_naive_aal2_admin_mcp_session_and_baseline`): Verifies naive UTC AAL2 timestamps, admin MCP boundary provenance, `kb_auth.session_touch_aal2`, and `(PROJECT, INVOKING_USER)` baseline passthrough.
  - Category 4 (`test_sec_sndbx_010_savepoint_force_rls_boundary_enforcement`): Verifies `SAVEPOINT`-isolated `kanban_app` with `FORCE ROW LEVEL SECURITY` end-to-end.
- **Updated Superseded Test Fixtures (Coordinator-approved in board #91):**
  - Distinct requester/approver fixtures in `kanban/tests/custom_fields/test_custom_field_approvals_api.py`, `kanban/tests/custom_fields/test_manifest_and_formula_security.py`, `kanban/tests/custom_fields/test_approvals_matrix.py`, `kanban/tests/custom_fields/test_executor_cache.py`, and `kanban/tests/security/test_workspace_admin_project_rbac.py`.
  - Complete `wasm_module_sha256` manifest seed in `kanban/tests/custom_fields/test_executor_cache.py`.
  - Valid AAL2 `PrincipalContext` in `kanban/tests/custom_fields/test_safe_formula_unit.py`, `kanban/tests/custom_fields/test_executor_unit.py`, and `kanban/tests/custom_fields/test_preset_formulas_e2e.py`.

## Verification Evidence
- `docs/qa/KAN-713/unit-test-results.txt`:
  - `uv run pytest kanban/tests/workflows/test_sec_sndbx_010.py kanban/tests/sandbox/ kanban/tests/custom_fields/ kanban/tests/security/test_workspace_admin_project_rbac.py kanban/tests/security/test_importer_push_protection.py kanban/tests/auth/test_websudo_sliding_aal2.py -n 1 --cov=kanban.custom_fields.approvals --cov=kanban.custom_fields.executor --cov-report=term-missing -v`:
  - **205 passed** in 79.16s.
  - Coverage: `kanban/custom_fields/approvals.py` = **96%** (236 stmts, 8 miss, 86 branches, 4 partial); `kanban/custom_fields/executor.py` = **95%** (600 stmts, 21 miss, 284 branches, 22 partial); Total = **95%**.
- `docs/qa/KAN-713/build-check.txt`:
  - `uv run ruff check .`: All checks passed!
  - `uv run ruff format --check .`: 4225 files already formatted.
  - `uv run mypy`: Success: no issues found in 1713 source files.
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken.
  - `uv run python -m scripts.check_no_dashes --all`: Exited 0.
- `docs/qa/KAN-713/ui-specialist-review.md`: N/A - Non-UI internal security hardening ticket.
- `docs/qa/KAN-713/api-specialist-review.md`: N/A - Non-API internal service-layer security hardening ticket.
- `docs/qa/KAN-713/git-diff.patch`: Generated via `git show --format="" HEAD -- kanban/ > docs/qa/KAN-713/git-diff.patch`.
- `docs/qa/KAN-713/changed-files-manifest.txt`: SHA-256 manifest of all modified/created files verified via `sha256sum -c`.
