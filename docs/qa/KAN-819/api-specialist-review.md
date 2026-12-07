# API Specialist Review - KAN-819 (SEC-DOMAIN-005)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-819` (`[SEC-DOMAIN-005][HIGH] Unauthenticated Cross-Tenant Principal Enumeration and Avatar Harvesting on GET /users/{principal_id}/avatar`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/api/v1/user_settings.py](file:///home/adamoutler/kanban/kanban/api/v1/user_settings.py)
- [docs/qa/KAN-819/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-819/git-diff.patch)
- [docs/qa/KAN-819/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-819/unit-test-results.txt)
- [docs/qa/KAN-819/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-819/build-check.txt)

## Architecture & Security Evaluation

1. **Authenticated & Workspace-Scoped RLS Lookup:**
   - `GET /api/v1/users/{principal_id}/avatar` in `kanban/api/v1/user_settings.py` now requires `Depends(get_principal)` and `Depends(get_rls_session)` (with a confined `_resolve_read_rls_session` helper using `_build_rls_context_from_principal(principal)` when invoked directly).
   - Replaces the unauthenticated zero-UUID `kb_auth.user_get_avatar(:p_id)` lookup with an RLS-enforced query joining `public.principals` and `public.user_preferences` filtered by `p.id = :p_id AND p.workspace_id = app_current_workspace_id() AND p.status = 'ACTIVE'`. Unauthenticated callers receive uniform `401`, while cross-tenant, disabled, or missing principals receive uniform `404 AVATAR_NOT_FOUND`.

2. **Anti-Enumeration Timing & Private Caching:**
   - Wraps the entire handler in `async with timing_floor():` to equalize response latency between missing and cross-tenant principal probes.
   - Changes `Cache-Control` from `public, max-age=3600` to `private, max-age=3600` to prevent shared CDN/proxy caching of user avatars across sessions.

3. **Contract & Browser `<img src>` Compatibility (`URI-03`):**
   - Preserves `URI-03` route path, session cookie authentication for `<img src>`, `ETag`/`If-None-Match` (`304`), `Content-Security-Policy: default-src 'none'; sandbox`, `X-Content-Type-Options: nosniff`, and `Cross-Origin-Resource-Policy: same-origin`.

## Verification & Quality Gates
- **Security & API Regression Suite (`pytest -q --cov=kanban --cov-branch`):** `76 passed in 91.63s`
- **Coverage:** `kanban/api/v1/user_settings.py` **97%** (`633` stmts, `184` branches), `test_sec_domain_005.py` **100%** (combined **97%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3928` files), `mypy` (`1630` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all` - all clean with exit code `0`.
