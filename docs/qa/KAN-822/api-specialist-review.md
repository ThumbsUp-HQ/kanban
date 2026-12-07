# API Specialist Review - KAN-822 (SEC-AUTH-007)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-822` (`[SEC-AUTH-007][HIGH] Unvalidated X-KB-Scope-Workspace Header on Cookie Sessions Creates Cross-Workspace Admin Split-Brain with require_admin_aal2`)
- **Commit Reviewed:** `bc4c7bf5` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- `kanban/api/deps.py`
- `kanban/auth/mfa/policy.py`
- `docs/qa/KAN-822/git-diff.patch`
- `docs/qa/KAN-822/message-to-reality-checker.md`

## Evaluation
1. **Cross-Workspace Admin Split-Brain Closure (`kanban/auth/mfa/policy.py`):**
   - `require_admin_aal2()` now resolves `target_ws_id = await resolve_scoped_workspace_id(request, principal, session_factory)` up front, binds `rls_ctx.workspace_id = target_ws_id` (plus `agent_principal_id`, `ephemeral_project_id`, and `credential_boundary`) and `touch_ctx.workspace_id = target_ws_id`, and evaluates `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']) OR EXISTS (SELECT 1 FROM role_bindings ...)` strictly inside `target_ws_id` RLS.
   - `_resolve_admin_target_workspace()` delegates directly to `resolve_scoped_workspace_id()`, removing duplicated header resolution logic and enforcing `kb_auth_can_access_workspace` and `CredentialBoundary` uniformly.
2. **Strict Header Bounds (`kanban/api/deps.py`):**
   - `_extract_scope_workspace_header()` rejects ASCII control bytes (`< 0x20` or `0x7F`), raw length `> 256`, or stripped length `> 128` with canonical RFC 7807 `400 VALIDATION_FAILED`, while gracefully falling back on bare ASGI/mock requests.
3. **Verification & Quality Gates:**
   - `4 passed` (`test_sec_auth_007.py -q -W error`), `47 passed` regression (`-q -W error`), `56 passed` coverage (`deps.py` 99%, `policy.py` 97%, `test_sec_auth_007.py` 100%, combined 99%); all static gates clean.
