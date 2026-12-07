# UI Specialist Review - KAN-730 (`SEC-DOMAIN-001`)

- **Ticket:** KAN-730 (`[SEC-DOMAIN-001][CRITICAL] Read-Only, Ephemeral Script, and OBO Agent Confinement Bypass via Manual RLSContext in User Settings`)
- **Commit Reviewed:** `f9f5ec1e` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/api/v1/user_settings.py` and `kanban/tests/api/test_sec_domain_001.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## Personal Settings & User Preferences UI Compatibility Verification
1. **Interactive Human Browser Sessions (`kanban/web/src/features/settings/PersonalSettingsPage.tsx` & `personalSettingsApi.ts`):**
   - `PersonalSettingsPage.tsx` invokes `fetchMyProfile` (`GET /auth/me`), `updateMyProfile` (`PATCH /auth/me`), `uploadAvatar` (`PUT /auth/me/avatar`), `deleteAvatar` (`DELETE /auth/me/avatar`), and `changePassword` (`POST /auth/me/password`), alongside user preference endpoints (`GET`/`PATCH /auth/me/preferences`), using interactive browser session cookies (`"session"` scope with `session_id` present).
   - `_require_unconfined_human_session` (`kanban/api/v1/user_settings.py`) permits all standard interactive human browser sessions (`"session" in principal.token_scopes` or `principal.session_id is not None and "user" in principal.token_scopes`) with zero changes to request/response DTOs, HTTP status codes, profile completion evaluation, or `URI-03` authenticated `<img src="/api/v1/users/{id}/avatar">` rendering.
   - Moving `blob_store.store(...)` inside `_resolve_account_rls_session` in `_process_and_store_avatar` also prevents orphaned avatar blobs on rejected uploads while preserving the exact `AvatarCropModal` -> `PUT /auth/me/avatar` flow.
2. **Clean RFC 7807 Error Codes for Confined Credentials:**
   - Read-only credentials fail closed with `403 READ_ONLY_CREDENTIAL` (`Read-only credentials cannot modify account settings.`).
   - Ephemeral project script tokens, delegated OBO agent tokens, non-session API/MCP credentials, non-human principals, and callers missing interactive session scope fail closed with canonical `403 FORBIDDEN` RFC 7807 `ProblemException` responses (`kanban/web/src/api/problem.ts` compatible) with clear, actionable detail strings and zero unhandled 500s.
   - `GET /auth/me`, `GET /auth/me/preferences`, and `PATCH /auth/me/preferences` preserve confinement attributes in `RLSContext` via `_build_rls_context_from_principal`, keeping legitimate read and preference flows intact for human users.

## Verdict
**APPROVED** - Commit `f9f5ec1e` introduces zero frontend regressions and preserves full UX and wire compatibility with `PersonalSettingsPage.tsx` and user preferences while closing all confinement bypasses cleanly.
