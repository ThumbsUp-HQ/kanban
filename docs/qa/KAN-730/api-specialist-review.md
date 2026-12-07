# API Specialist Review - KAN-730

- **Ticket:** `KAN-730` - `[SEC-DOMAIN-001][CRITICAL] Read-Only, Ephemeral Script, and OBO Agent Confinement Bypass via Manual RLSContext in User Settings`
- **Commit:** `f9f5ec1e` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `f9f5ec1e` completely closes `SEC-DOMAIN-001` (`CWE-863`) in `kanban/api/v1/user_settings.py` without altering authorized wire contracts or breaking existing interactive user flows. All four mutating account-management endpoints (`PATCH /api/v1/auth/me`, `PUT /api/v1/auth/me/avatar`, `DELETE /api/v1/auth/me/avatar`, and `POST /api/v1/auth/me/password`) now inject `Depends(get_rls_session)` and fail closed with `403` against read-only, ephemeral project script, delegated OBO agent, MCP/boundary-scoped, non-human, and non-session API credentials. All remaining `RLSContext` constructions in `user_settings.py` (`GET /auth/me`, `GET/PATCH /users/me/preferences`, and direct-call fallback paths) now preserve full confinement attributes via `_build_rls_context_from_principal`.

## Technical Audit

### 1. Confinement-Preserving `RLSContext` Builder
- **File:** `kanban/api/v1/user_settings.py` (`L72-L86`)
- **Verified Implementation:**
  - `_build_rls_context_from_principal(principal)` forwards `agent_principal_id`, `ephemeral_project_id`, `read_only` (computed fail-closed as `bool(getattr(principal, "read_only", False)) or (ephemeral_project_id is not None)`), `user_access_hash`, and `credential_boundary` into `RLSContext`.
  - Applied across `build_me_response` (`L259`), `get_user_preferences` (`L1187`), `update_user_preferences` (`L1351`, `L1426`), and the direct-call fallback inside `_resolve_account_rls_session` (`L161`).
  - `get_user_avatar` (`L741-L813`) remains untouched in its anonymous read-only lookup via `kb_auth.user_get_avatar(:p_id)` (`L753-L767`), preserving browser `<img src>` cookie compatibility (`URI-03`) per the Category Continuity Rule.

### 2. Fail-Closed Unconfined Human Session Gate
- **File:** `kanban/api/v1/user_settings.py` (`L67-L69`, `L89-L139`)
- **Verified Implementation:**
  - `_require_unconfined_human_session(principal)` deterministically rejects hostile or confined credentials via RFC 7807/9457 `ProblemException` (`403`):
    - `read_only=True` -> `403 READ_ONLY_CREDENTIAL` (`L91-L97`).
    - `ephemeral_project_id is not None` -> `403 FORBIDDEN` (`L98-L104`).
    - `agent_principal_id is not None` -> `403 FORBIDDEN` (`L105-L111`).
    - `is_mcp_credential=True` or `credential_boundary is not None` -> `403 FORBIDDEN` (`L112-L121`).
    - `principal_type` in `{"AGENT", "SERVICE_PRINCIPAL", "SCRIPT_EPHEMERAL"}` -> `403 FORBIDDEN` (`L122-L129`).
    - Missing interactive browser session scope (`"session" not in principal.token_scopes` and not `(principal.session_id is not None and "user" in principal.token_scopes)`) -> `403 FORBIDDEN` (`L130-L139`).

### 3. `Depends(get_rls_session)` Wiring & Zero Side-Effect Mutation Safety
- **File:** `kanban/api/v1/user_settings.py` (`L142-L163`, `L509-L558`, `L586-L738`, `L816-L955`, `L1303-L1479`)
- **Verified Implementation:**
  - `_resolve_account_rls_session` (`L142-L163`) enforces `_require_unconfined_human_session(principal)` on both the FastAPI-injected `get_rls_session` path (`L149-L153`, committing only on clean exit) and the direct-invocation `session_factory` fallback path (`L155-L163`, using `_build_rls_context_from_principal`).
  - `update_profile` (`PATCH /auth/me`, `L509-L558`): injects `Depends(get_rls_session)` (`L514`), enforces `_require_unconfined_human_session` immediately at entry (`L517-L518`), and executes `kb_auth.user_update_own_profile` inside `_resolve_account_rls_session` (`L538-L546`).
  - `upload_avatar` (`PUT /auth/me/avatar`, `L586-L626`) and `_process_and_store_avatar` (`L629-L717`): injects `Depends(get_rls_session)` (`L590`), rejects confined credentials BEFORE streaming request chunks (`L593-L594`), and moves `blob_store.store(processed.clean_bytes)` (`L685`) inside `_resolve_account_rls_session` (`L683`), preventing rejected callers from writing orphaned blobs to disk (`STOR-02`).
  - `delete_avatar` (`DELETE /auth/me/avatar`, `L720-L738`): injects `Depends(get_rls_session)` (`L724`) and executes inside `_resolve_account_rls_session` (`L727`).
  - `change_password` (`POST /auth/me/password`, `L816-L955`): injects `Depends(get_rls_session)` (`L821`) and executes all role checks, credential verification, AAL2 checks, password updates, and session revocations inside `_resolve_account_rls_session` (`L824`).
  - `update_user_preferences` (`PATCH /users/me/preferences`, `L1303-L1479`): explicitly blocks `read_only`, `ephemeral_project_id`, and `agent_principal_id` with `403 FORBIDDEN` (`L1318-L1330`) and uses `_build_rls_context_from_principal` (`L1351`, `L1426`).

### 4. Wire Contract & Storage Compatibility
- **Response Schemas:** `UserProfileResponse`, `UserPreferencesResponse`, and `POST /auth/me/password` JSON payloads are 100% unchanged for authorized human sessions (verified in `docs/qa/KAN-730/contract-sample.json`).
- **Storage Contracts:** `STOR-02` (shared content-addressed avatar blob root) and `URI-03` (`/api/v1/users/{id}/avatar?v=...`) are preserved without regression.

## Verification Proof Audit

- **Targeted Security Suite (`docs/qa/KAN-730/unit-test-results.txt`):**
  - `kanban/tests/api/test_sec_domain_001.py` (`-W error -q`): **4 passed in 3.31s** (covering authorized human happy path, all 7 confined/hostile credential vectors with zero DB mutations asserted, `RLSContext` confinement forwarding & read parity, and boundary/error handling).
- **Regression Suite (`docs/qa/KAN-730/unit-test-results.txt`):**
  - 8 test modules (`test_sec_domain_001.py`, `test_user_personal_settings.py`, `test_agent_onboarding_preferences.py`, `test_user_avatar_fallback.py`, `test_user_project_order.py`, `test_workspaces_api.py`, `test_workspace_admin_project_rbac.py`, `test_achievements_api.py`): **61 passed in 79.17s**.
- **Code Coverage (`docs/qa/KAN-730/unit-test-results.txt`):**
  - `kanban/api/v1/user_settings.py`: `624` stmts (`16` miss), `182` branches (`10` partial) -> **97%** (exceeds `>=95%` mandate).
  - `kanban/tests/api/test_sec_domain_001.py`: `172` stmts (`3` miss), `6` branches (`0` partial) -> **98%**.
  - Combined total: `796` stmts, `188` branches -> **97%**.
- **Static & Quality Gates (`docs/qa/KAN-730/build-check.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3790 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5673 dependencies`)
  - `check_no_dashes --all`: passed with zero violations.

## Final Verdict

**APPROVED** - Commit `f9f5ec1e` cleanly and completely closes `SEC-DOMAIN-001` (`KAN-730`) with fail-closed confinement enforcement, `Depends(get_rls_session)` integration, zero wire regressions, `97%` coverage, and clean static analysis gates.
