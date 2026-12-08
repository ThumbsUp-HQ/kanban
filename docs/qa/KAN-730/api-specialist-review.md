# API Specialist Review - KAN-730 (SEC-DOMAIN-001)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Commit Reviewed:** `217a36b26b9d171b62e2c26bbca56db81f22cdf7`
- **Ticket:** `KAN-730` (`SEC-DOMAIN-001` - Enforce `get_rls_session` and Unconfined Human Session Across All User Settings & Account Mutations)
- **Files Audited:**
  - `kanban/api/v1/user_settings.py`
  - `kanban/tests/api/test_sec_domain_001.py`
  - `docs/qa/KAN-730/contract-sample.json`
  - `docs/qa/KAN-730/git-diff.patch`
- **Verdict:** **APPROVED**

## Scope & Contract Verification

1. **Unified Human-Session Guard (`_require_unconfined_human_session` in `kanban/api/v1/user_settings.py`):**
   - Deterministically rejects all 6 confined/non-interactive credential classes with RFC 7807 `403` responses prior to any database or blob mutation:
     - `read_only=True` -> `403 READ_ONLY_CREDENTIAL`
     - `ephemeral_project_id is not None` -> `403 FORBIDDEN`
     - `agent_principal_id is not None` -> `403 FORBIDDEN`
     - `is_mcp_credential=True` or `credential_boundary is not None` -> `403 FORBIDDEN`
     - `principal_type in {"AGENT", "SERVICE_PRINCIPAL", "SCRIPT_EPHEMERAL"}` -> `403 FORBIDDEN`
     - Missing interactive browser session scope (`"session" in token_scopes` or `session_id is not None and "user" in token_scopes`) -> `403 FORBIDDEN`.

2. **Consistent `Depends(get_rls_session)` & Guard Coverage Across All 6 Mutating Routes:**
   - `PATCH /api/v1/auth/me` (`update_profile`), `PUT /api/v1/auth/me/avatar` (`upload_avatar`), `DELETE /api/v1/auth/me/avatar` (`delete_avatar`), `POST /api/v1/auth/me/password` (`change_password`), `PATCH /api/v1/users/me/preferences` (`update_user_preferences`), and `PUT /api/v1/users/me/project-order` (`put_user_project_order`) all inject `Depends(get_rls_session)` and enforce `_require_unconfined_human_session(principal)`.
   - `upload_avatar` enforces `_require_unconfined_human_session` before streaming request chunks and moves `blob_store.store(...)` inside `_resolve_account_rls_session`, preventing orphan filesystem blob writes on unauthorized requests.
   - Any direct-call fallback session construction uses `_build_rls_context_from_principal(principal)`, preserving `read_only`, `ephemeral_project_id`, `agent_principal_id`, `user_access_hash`, and `credential_boundary` instead of stripping confinement fields.

3. **Read-Path Confinement & Avatar Tenant Isolation:**
   - `build_me_response` and `get_user_preferences` propagate full confinement via `_build_rls_context_from_principal` / `Depends(get_rls_session)`.
   - `GET /api/v1/users/{principal_id}/avatar` (`get_user_avatar`) requires `Depends(get_principal)` and `Depends(get_rls_session)`, enforces `p.workspace_id = app_current_workspace_id()` and `p.status = 'ACTIVE'` under `timing_floor()`, and returns `Cache-Control: private, max-age=3600` (closing cross-tenant avatar disclosure and shared-cache leakage).

4. **Test Coverage & QA Artifacts (`test_sec_domain_001.py`, `docs/qa/KAN-730/`):**
   - `test_sec_domain_001.py` validates authorized interactive sessions (`session` scope and `session_id + user` scope) across all 6 mutating endpoints and verifies all hostile/confined contexts fail closed (`403`) with zero DB or blob mutations.
   - `docs/qa/KAN-730/contract-sample.json` and `docs/qa/KAN-730/git-diff.patch` accurately match commit `217a36b26b9d171b62e2c26bbca56db81f22cdf7`.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-730/api-specialist-review.md`.
