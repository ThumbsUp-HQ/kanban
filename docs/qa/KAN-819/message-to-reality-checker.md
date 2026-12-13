## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/user_settings.py` | `L28-L34, L739-L838` | Primary Source |
| `kanban/tests/api/test_agent_onboarding_preferences.py` | `L588-L594` | Test |
| `kanban/tests/api/test_sec_domain_005.py` | `L1-L272` | Test |

---

# Forensic Verification Orientation: KAN-819 (`SEC-DOMAIN-005`)

## Summary of Hardening
`SEC-DOMAIN-005` (`CWE-284`, High) allowed unauthenticated callers to enumerate principal UUIDs across tenants and harvest personal avatar images via `GET /api/v1/users/{principal_id}/avatar` (which ran `SECURITY DEFINER kb_auth.user_get_avatar` under a zero-UUID anonymous context and returned `Cache-Control: public, max-age=3600`).

## Requirements Mapping
1. **Authenticated + Workspace-Scoped RLS Enforcement (`kanban/api/v1/user_settings.py`)**:
   - Added `principal: Annotated[PrincipalContext, Depends(get_principal)]` and `session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None` plus `_resolve_read_rls_session(...)` on `get_user_avatar` (`GET /api/v1/users/{principal_id}/avatar`), returning `401 AUTHENTICATION_REQUIRED` to unauthenticated callers while keeping cookie-based `<img src>` browser compatibility (`URI-03`) and read-only scoped token access.
   - Replaced the `SECURITY DEFINER kb_auth.user_get_avatar(:p_id)` anonymous bypass with an RLS-enforced query over `public.principals` (`principals_select_rls`: `workspace_id = app_current_workspace_id() AND cardinality(app_effective_principal_set()) > 0`) joined with `public.user_preferences` (`user_preferences_select_policy`) enforcing `p.workspace_id = app_current_workspace_id()` and `p.status = 'ACTIVE'`, returning indistinguishable `404 AVATAR_NOT_FOUND` for cross-tenant principals, `x-kb-scope-workspace` spoofing attempts, disabled principals, or non-existent UUIDs.
   - Wrapped the entire handler execution in `async with timing_floor():` (`25.0ms`) to defeat cross-tenant existence timing side-channels.
   - Changed response `"Cache-Control"` from `"public, max-age=3600"` to `"private, max-age=3600"` on both `200` and `304` responses while retaining `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, `Cross-Origin-Resource-Policy: same-origin`, and `ETag`.
2. **Existing Direct-Call Test Alignment (`kanban/tests/api/test_agent_onboarding_preferences.py`)**:
   - Updated `test_user_settings_session_factory_none_runtime_errors` line 589 to pass `principal=p` into `get_user_avatar(...)` matching sibling `delete_avatar`, `change_password`, and `upload_avatar` calls.
3. **Mandatory 4-Case Security Test Suite (`kanban/tests/api/test_sec_domain_005.py`)**:
   - Case 1: Same-workspace authenticated avatar retrieval (`200`/`304`), `private` `Cache-Control`, CSP/nosniff/CORP headers, and `NULL` `avatar_content_type` PNG fallback.
   - Case 2: Uniform `401` on unauthenticated probes (`2a`), uniform `404` on cross-tenant + `x-kb-scope-workspace` spoofing (`2b`), and uniform `404` for disabled targets/callers and avatar-less principals (`2c`).
   - Case 3: Read-only scoped token parity and direct `get_user_avatar(..., session=None)` `RLSSessionFactory` confinement.
   - Case 4: `timing_floor` runtime verification (`>= 20ms`) across cross-tenant and missing UUID probes, plus `422` malformed UUID rejection.

## Verification Results
- **Test Execution (`docs/qa/KAN-819/unit-test-results.txt`)**: `76 passed in 91.63s` (`0` warnings, `TESTS_EXIT=0`) across `test_sec_domain_005.py`, `test_sec_domain_001.py`, `test_user_personal_settings.py`, `test_agent_onboarding_preferences.py`, `test_user_avatar_fallback.py`, `test_user_project_order.py`, `test_workspaces_api.py`, `test_achievements_api.py`, `test_workspace_admin_project_rbac.py`, and `test_storage_and_url_contracts.py`. Branch+statement coverage: `kanban/api/v1/user_settings.py` **97%**, `kanban/tests/api/test_sec_domain_005.py` **100%**, combined **97%**.
- **Static Gates (`docs/qa/KAN-819/build-check.txt`)**: `ruff check .`, `ruff format --check .` (3928 files), `mypy` (1630 files, 0 errors), `lint-imports` (2 kept, 0 broken), and `python -m scripts.check_no_dashes --all` all exited `0` (`STATIC_GATES_EXIT=0`).
- **Visual Screenshots**: `N/A - Non-UI Ticket (zero frontend component/style changes)`.
