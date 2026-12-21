# KAN-863 API & Security Specialist Review

**Reviewer Role:** API & Security Specialist (`api-reviewer-863`)
**Status:** PASS (all findings remediated and verified)

## Scope Audited
- `database/migrations/sql/p6_59_webauthn_multi_origin_policy.{up,down}.sql`
- `database/models/system_settings.py`, `database/models/auth.py`
- `kanban/auth/origin_policy.py`, `kanban/auth/mfa/webauthn.py`, `kanban/auth/mfa/policy.py`
- `kanban/api/v1/auth_webauthn.py`, `kanban/api/v1/auth_local.py`, `kanban/api/v1/auth_mfa.py`, `kanban/api/v1/auth_session.py`, `kanban/api/v1/auth_identities.py`
- `kanban/api/v1/admin/system_settings.py`, `kanban/api/v1/admin/diagnostics.py`
- `kanban/auth/oidc/flow.py`, `kanban/auth/sessions/csrf.py`, `kanban/api/ws.py`, `kanban/security/headers.py`, `kanban/oauth/server.py`, `kanban/api/problems.py`

## Specialist Checklist Findings
1. **FORCE RLS & `kb_auth_owner` Isolation - PASS:**
   - `public.system_settings` is owned by `kb_auth_owner`, revokes direct `PUBLIC`/`kanban_app`/`app_rls_reader` privileges, enables and forces RLS (`system_settings_owner_all`), and exposes only `kb_auth.system_settings_get()` and `kb_auth.system_settings_upsert(...)` (`SECURITY DEFINER`, `SET search_path = pg_catalog, public`, `OWNER TO kb_auth_owner`).
   - `_upsert` enforces `app_principal_is_active_server_admin` and rejects `p_updated_by_principal_id` spoofing.
   - `webauthn_credentials` and `webauthn_challenges` keep `FORCE RLS` + `kb_auth_owner`; `kb_auth.*` RPCs drop old signatures first and restore exact prior signatures in `.down.sql`.
2. **No Per-Request `rpId` Caching on `app.state` - PASS:**
   - All 9 routes in `auth_webauthn.py` resolve a fresh per-request `WebauthnService` via `_resolve_request_webauthn_service()` without writing origin/rpId state to `app.state` (honoring pre-injected mocks only for unit tests).
3. **Global vs Per-Domain MFA Count Invariants - PASS:**
   - `kb_auth.mfa_status` returns both global `webauthn_credential_count` and per-domain `domain_webauthn_credential_count` (legacy `rp_id IS NULL` maps strictly to `primary_rp_id`; disallowed origins resolve to `__disallowed__` with count 0).
   - First-factor AAL1 enrollment gates (`_assert_can_register`), `require_admin_aal2`, `require_link_aal2`, `local_login`, `get_session_info`, and `TotpService.has_active_factor` all enforce global factor existence so AAL1 cross-domain self-enrollment hijack is impossible.
   - Prompted `methods` and `preferred_method` use per-domain passkey count so Domain B never prompts a broken Domain A passkey and flags `mfa_domain_unavailable`.
4. **Trusted-Proxy Headers, Input Validation & Replay Prevention - FIXED -> PASS:**
   - Raw IPv4/IPv6 literals, wildcards, userinfo, paths/queries/fragments, >253-char hostnames, and non-localhost cleartext `http://` are strictly rejected.
   - Challenges persist `(rp_id, expected_origin)` and `/verify` enforces challenge + credential `effective_rp_id` parity (`403 WEBAUTHN_ORIGIN_NOT_ALLOWED`).
   - `OidcFlow`, `CsrfMiddleware`, `is_origin_allowed`, `SecurityHeadersMiddleware`, and `oauth/server.py` all gate extra origins on `active_extra_origins`.
   - **Defect Found & Remediated:** `kanban/auth/origin_policy.py:_rightmost_header_token` previously returned on the first matching header instead of reading the last header line when an upstream proxy emits duplicate `X-Forwarded-Host` / `X-Forwarded-Proto` header lines. Updated `_rightmost_header_token` to use `headers.getlist(...)` (or scan all items) and select the rightmost token of the final header line, plus unit test in `test_origin_policy_unit.py`.
   - **UX Alignment Remediated:** Updated `_RequireAal2` (`kanban/auth/mfa/policy.py`) and `require_link_aal2` (`kanban/api/v1/auth_identities.py`) to compute `preferred = methods[0] if methods else "totp"` so recovery-only step-up prompts prefer `"recovery"`.
5. **Interactive Session + SERVER_ADMIN + AAL2 Governance - PASS:**
   - `PATCH /api/v1/admin/system-settings` enforces `require_admin_aal2`, `require_server_admin`, and `_assert_interactive_server_admin_session` (rejecting MCP, OAuth, workload, non-session scopes, and `session_id=None`), emits immutable `SYSTEM_SETTINGS_UPDATED` audit events, and updates the in-memory `OriginPolicySnapshot` immediately.
