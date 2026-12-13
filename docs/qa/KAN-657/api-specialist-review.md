# API Specialist Review - KAN-657

- **Ticket:** `KAN-657` - `[SEC-AUTH-003][CRITICAL] Missing AAL2 Freshness, Admin Role, and mfa_pending Checks on OAuth Admin Consent and MCP Key Governance Routes`
- **Commit:** `78edcdbf` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `78edcdbf` closes all three `SEC-AUTH-003` (`CWE-863`) access-control gaps across `kanban/api/v1/oauth.py` and `kanban/api/v1/mcp_keys.py` without altering authorized wire contracts or breaking existing non-admin OAuth/MCP workflows. Stale AAL2 browser sessions (`> 900s` idle or `> 14400s` absolute), non-interactive MCP/credential-boundary tokens, non-admin callers requesting `surface="admin"` OAuth grants or device activations, and `mfa_pending=True` sessions hitting `GET /oauth/authorize` are all deterministically rejected fail-closed.

## Technical Audit

### 1. Fresh AAL2 & Interactive Session Gate on MCP Key Governance Routes
- **File:** `kanban/api/v1/mcp_keys.py` (`L46-L92`, `L298-L302`, `L565-L569`)
- **Verified Implementation:**
  - `_require_governance_aal2(session, caller, action_label=...)` (`L46-L92`) enforces:
    - Rejection of `caller.is_mcp_credential or caller.credential_boundary is not None` with `403 FORBIDDEN` (`L53-L59`).
    - Rejection of `caller.aal_level < REQUIRED_AAL2_LEVEL` with `403 AAL2_REQUIRED` (`L61-L67`).
    - Live DB freshness check via `SELECT aal2_active FROM kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)` with `idle=AAL2_MAX_AGE_SECONDS` (`900s`) whenever `caller.session_id is not None`, rejecting stale sessions with `403 AAL2_STALE` (`L69-L81`).
    - Fallback timestamp freshness check against `caller.aal2_verified_at` (normalizing naive datetimes to UTC) when `session_id is None`, rejecting `> 900s` with `403 AAL2_STALE` (`L82-L92`).
  - Wired into `list_unified_mcp_keys` (`view="governance"`, `L298-L302`) and `revoke_unified_mcp_key` (non-owner governance branch, `L565-L569`), both followed by `SERVER_ADMIN`/`WORKSPACE_ADMIN` role checks.
  - Self-service `view="mine"` listing and owner key self-revocation remain unaffected.

### 2. OAuth Admin Consent, Decision, Device Activation, and `mfa_pending` Hardening
- **File:** `kanban/api/v1/oauth.py` (`L261-L327`, `L958-L1050`, `L1210-L1310`, `L2962-L3040`)
- **Verified Implementation:**
  - `_check_admin_oauth_access` (`L270-L327`) enforces interactive session requirement (blocking `is_mcp_credential` and `credential_boundary`), `aal_level >= 2`, live AAL2 freshness via `kb_auth.session_touch_aal2(:sid, :idle, 14400, FALSE)` (`ADMIN_AAL2_MAX_AGE_SECONDS=900`) or `aal2_verified_at` fallback, and optional role verification via `app_principal_has_role(:p_id, CAST(:roles AS text[]))` (`["SERVER_ADMIN", "WORKSPACE_ADMIN", "PROJECT_ADMIN"]` for project-scoped admin resources, `["SERVER_ADMIN", "WORKSPACE_ADMIN"]` for workspace/server admin resources).
  - `_oauth_admin_error_description` (`L261-L267`) maps denial codes to canonical OAuth 2.1 error descriptions (`aal2_stale`, `aal2_required`, `admin_role_required`).
  - `GET /oauth/authorize` (`L958-L980`): Rejects `caller is None or caller.mfa_pending` BEFORE any workspace or project query. JSON callers receive `403 MFA_VERIFICATION_REQUIRED` (or `401 AUTHENTICATION_REQUIRED`), while browser callers receive `302 /login/mfa?next=...` (or `/login?next=...`).
  - `GET /oauth/authorize` (`L983-L991`, `L1035-L1049`) and `POST /oauth/authorize/decision` (`L1210-L1218`, `L1296-L1310`): Pre-check interactive fresh AAL2 before scope resolution and enforce role-checked `_check_admin_oauth_access(..., check_role=True)` after binding effective RLS GUCs and BEFORE reading workspace project names or creating `OAuthGrant`.
  - `POST /api/v1/oauth/device/activate` (`L2962-L3040`): When `body.approved` is True on a pending, unexpired `surface="admin"` (or `"/mcp/admin"` resource) device code, resolves any project-scoped target via `resolve_project_id_by_key_or_id`, enforces `_check_admin_oauth_access(..., check_role=True)`, and verifies `eff_projs` matches the target resource project (`403 FORBIDDEN` on missing or mismatched project), while excluding MCP/boundary credentials from `is_aal2` (`L3036-L3040`).

### 3. Wire Contract & Compatibility Verification
- Non-admin AAL1 `surface="agent"` / `surface="docs"` OAuth flows, device denial (`approved=False`), `view=mine` MCP key listing, and owner key revocation retain identical status codes and response payloads.
- `PROJECT_ADMIN` with fresh AAL2 continues to authorize project-scoped `/mcp/admin/w/<ws>/p/<proj>` OAuth and device flows, while out-of-scope or non-admin callers fail closed.

## Verification Proof Audit

- **Targeted Security Suite (`docs/qa/KAN-657/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_auth_003.py` (`-W error -q`): **4 passed in 3.83s**.
- **Regression Suites (`docs/qa/KAN-657/unit-test-results.txt`):**
  - Auth, Governance & Workload Regression Batch 1: **73 passed in 54.23s**.
  - OAuth 2.1 & Device Flow Regression Batch 2: **76 passed in 50.96s**.
  - Storage Contracts Suite: **10 passed, 1 deselected in 6.20s**.
- **Code Coverage (`docs/qa/KAN-657/unit-test-results.txt`):**
  - `kanban/api/v1/mcp_keys.py`: `265` stmts (`3` miss), `102` branches (`6` partial) -> **97%**.
  - `kanban/api/v1/oauth.py`: `1019` stmts (`42` miss), `332` branches (`25` partial) -> **95%**.
  - Combined total: `1284` stmts, `434` branches -> **95%**.
- **Static & Quality Gates (`docs/qa/KAN-657/build-check.txt`, `EXIT_CODE=0`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3790 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5673 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - Commit `78edcdbf` completely closes `SEC-AUTH-003` (`KAN-657`) across OAuth admin consent/device activation and MCP key governance routes with zero regressions, `95%-97%` coverage, and clean static gates.
