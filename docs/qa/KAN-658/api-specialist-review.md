# API Specialist Review - KAN-658

- **Ticket:** `KAN-658` - `[SEC-AUTH-004][CRITICAL] OAuth 2.1 Refresh Token Grant Allows Scope-Tier Escalation via resource Parameter and Skips Client Active Check`
- **Commit:** Merged on `main` (`9dea14da`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

This change closes `SEC-AUTH-004` (`CWE-269`) across both `kanban/api/v1/oauth.py` and `kanban/security/mcp_keys.py` with defense in depth. The `refresh_token` grant branch of `POST /oauth/token` now requires an active `OAuthClient`, enforces strict non-escalating resource/scope-tier containment before rotating the refresh token, and `introspect_subject_token` independently validates JWT `scope_tier`, `aud`, and database `oauth_grants` scope invariants.

## Technical Audit

### 1. Refresh Token Client Status & Non-Escalating Resource Validation
- **File:** `kanban/api/v1/oauth.py` (`_SCOPE_TIER_RANK`, `_resolve_refresh_workspace`, `_resolve_refresh_target`, `oauth_token_endpoint`)
- **Verified Implementation:**
  - `oauth_token_endpoint` rejects `client_record is None or client_record.status != "active"` with `401 invalid_client` before any grant lookup or token rotation, closing refresh abuse by disabled, suspended, or revoked clients.
  - `_resolve_refresh_target` ranks scope tiers (`project=1 < workspace=2 < server=3`) and enforces:
    - Exact surface equality (`req_surface == grant.surface`).
    - Zero upward scope-tier escalation (`_SCOPE_TIER_RANK[req_tier] <= _SCOPE_TIER_RANK[grant_scope_tier]`), rejecting `resource=https:///mcp/agent` on a workspace-scoped grant with `400 invalid_target`.
    - No broadening of project-scoped grants (`grant_scope_tier == "project" and req_proj_key is None` rejected when `grant_resource` targets a project; requested project must be inside `grant.allowed_projects`).
    - Workspace containment via `_resolve_refresh_workspace` (strict `grant.workspace_id` match for non-server grants, and `kb_auth_switch_workspace` membership check for server-tier narrowing).
  - Refresh token rotation (`existing_rt.revoked_at = now`) executes strictly AFTER client, parent grant, and target resource validation succeed.

### 2. Defense-in-Depth Introspection Trust Boundary
- **File:** `kanban/security/mcp_keys.py` (`introspect_subject_token`)
- **Verified Implementation:**
  - Rejects unknown `scope_tier` values and rejects `aud` paths that contradict `scope_tier` (e.g., `scope_tier="server"` with workspace-scoped `aud`, or `scope_tier="workspace"` with project-scoped `aud`).
  - When backed by an `AsyncSession`, queries `oauth_grants` (`scope_tier`, `workspace_id`, `surface`, `allowed_projects`) and returns `active=False` if the JWT attempts surface mismatch, scope-tier elevation, workspace mismatch, or project broadening beyond its authoritative grant row.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-658/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_auth_004.py` (`-W error -q`): **4 passed in 6.71s**.
  - Auth/MCP Keys/Boundary/Workload Batch 1: **73 passed in 56.32s**.
  - OAuth 2.1/Session/MFA/CSRF Batch 2: **123 passed in 65.93s**.
  - Storage Contracts Suite: **10 passed, 1 deselected in 3.88s**.
- **Code Coverage (`docs/qa/KAN-658/unit-test-results.txt`):**
  - `kanban/api/v1/oauth.py`: `1078` stmts (`38` miss), `358` branches (`27` partial) -> **95%**.
  - `kanban/security/mcp_keys.py`: `612` stmts (`6` miss), `358` branches (`31` partial) -> **96%**.
  - Combined total: `1690` stmts, `716` branches -> **96%**.
- **Static & Quality Gates (`docs/qa/KAN-658/build-check.txt`, `EXIT_CODE=0`):**
  - `ruff check .`, `ruff format --check .` (`3792` files), `mypy` (`1584` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`: all clean.

## Final Verdict

**APPROVED** - `SEC-AUTH-004` (`KAN-658`) is closed fail-closed at both token issuance and introspection layers with `95%-96%` coverage and clean static gates.
