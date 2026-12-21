# API & Backend Specialist Review - KAN-863

- **Ticket:** `KAN-863` (`[KB-WEBAUTHN-MULTI-ORIGIN-POLICY] Whitelisted Dynamic Per-Host WebAuthn rpId Derivation, Per-Domain Passkey Binding & Admin Security Allow/Deny Policy Studio`)
- **Specialist Role:** `backend-architect`
- **Reviewed Commit:** `2fafd240d72ad5ff1dbc1ef8832a8b7504538d08`
- **Reviewed Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/5eddfc0e-d485-4923-8a7e-169a04a67736/swarm-b-863-7d02f49a`
- **Reviewed Files & Verification Artifacts:**
  - `database/migrations/versions/p6_59_webauthn_multi_origin_policy.py`
  - `database/migrations/sql/p6_59_webauthn_multi_origin_policy.up.sql` & `.down.sql`
  - `database/models/system_settings.py`, `database/models/auth.py`, `database/models/__init__.py`
  - `kanban/auth/origin_policy.py`, `kanban/auth/mfa/webauthn.py`, `kanban/auth/mfa/policy.py`
  - `kanban/api/v1/auth_webauthn.py`, `kanban/api/v1/auth_local.py`, `kanban/api/v1/auth_mfa.py`, `kanban/api/v1/auth_session.py`, `kanban/api/v1/auth_identities.py`
  - `kanban/api/v1/admin/system_settings.py`, `kanban/api/v1/admin/diagnostics.py`, `kanban/api/problems.py`
  - `kanban/auth/oidc/flow.py`, `kanban/auth/sessions/csrf.py`, `kanban/api/ws.py`, `kanban/security/headers.py`, `kanban/oauth/server.py`
  - `kanban/tests/auth/test_webauthn_multi_origin.py`, `kanban/tests/api/test_admin_system_settings_origins.py`
  - `docs/qa/KAN-863/build-check.txt`, `docs/qa/KAN-863/unit-test-results.txt`, `docs/qa/KAN-863/message-to-reality-checker.md`

---

## 1. Database Schema, `FORCE RLS`, `kb_auth_owner` Isolation & ORM Parity

1. **Linear Single-Head Migration (`p6_59_webauthn_multi_origin_policy`):**
   - Chains linearly onto `p6_58_outbox_diagnostics_stats_rpc` (`126` migrations valid, single head verified via `check-migrations --static-only` and live PostgreSQL up->down->up roundtrip in `test_p6_59_webauthn_multi_origin_policy_migration.py`).
2. **Singleton `public.system_settings` Isolation & Bootstrap Semantics (`p6_59.up.sql:9-179`):**
   - `public.system_settings` enforces `id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1)`, `webauthn_multi_origin_policy IN ('allow', 'deny')`, and `jsonb_typeof(extra_public_origins) = 'array'`.
   - Owned by `kb_auth_owner` with direct table access revoked from `PUBLIC`, `kanban_app`, and `app_rls_reader`, and both `ENABLE ROW LEVEL SECURITY` and `FORCE ROW LEVEL SECURITY` active (`test_p1_14_rls_catalog.py` passes).
   - No row is pre-inserted during migration so unconfigured deployments derive `'allow'` dynamically when `KB_EXTRA_PUBLIC_ORIGINS` is non-empty and `'deny'` otherwise until persisted by a Server Admin.
   - `kb_auth.system_settings_get()` and `kb_auth.system_settings_upsert(...)` enforce `SECURITY DEFINER SET search_path = pg_catalog, public`, `REVOKE ALL FROM PUBLIC`, active `SERVER_ADMIN` role verification (`public.app_principal_is_active_server_admin`), and anti-spoofing caller principal checks (`p_updated_by_principal_id IS NOT DISTINCT FROM v_caller_principal`).
3. **WebAuthn Columns, `URI-04` Compatibility & `kb_auth.*` RPC Hardening (`p6_59.up.sql:35-558`, `p6_59.down.sql`):**
   - `webauthn_credentials.rp_id` (`VARCHAR(255) NULL`) keeps existing rows `NULL`, resolving `NULL` strictly to `settings.effective_rp_id` (`URI-04` backward compatibility with zero passkey re-enrollment).
   - `webauthn_challenges` adds `rp_id` (`VARCHAR(255) NOT NULL DEFAULT ''`) and `expected_origin` (`VARCHAR(512) NOT NULL DEFAULT ''`).
   - All updated `kb_auth.*` RPCs (`webauthn_credential_create`, `webauthn_credential_get`, `webauthn_credentials_for_principal`, `webauthn_challenge_create`, `webauthn_challenge_consume`, `passkey_login_challenge_create`, `passkey_login_challenge_consume`, `mfa_status`) drop old overloads cleanly, pin `search_path = pg_catalog, public`, revoke `PUBLIC` execute, grant `EXECUTE` only to `kanban_app`, and restore exact prior signatures on downgrade.
   - `SystemSettings`, `WebauthnCredential`, and `WebauthnChallenge` pass `test_p1_17_models.py` column, nullability, and primary-key parity checks.

---

## 2. Whitelisted Per-Host `rpId` Derivation & Challenge/Credential Binding

1. **Trusted-Proxy Rightmost Extraction & Origin Validation (`kanban/auth/origin_policy.py:130-185, 471-600`):**
   - `_rightmost_header_token` iterates all header lines via `headers.getlist()` and extracts the rightmost comma-separated token, honoring `X-Forwarded-Proto` and `X-Forwarded-Host` strictly when `is_trusted_proxy_peer(request)` is `True` (defeating spoofed leftmost `X-Forwarded-*` headers).
   - `validate_webauthn_extra_origin` rejects raw IPv4 and IPv6 literals, wildcards (`*`), userinfo, paths/queries/fragments, oversized DNS names/labels (`> 253` / `> 63`), and non-localhost `http://` URLs.
   - `resolve_webauthn_origin_and_rp_id` verifies browser `Origin` header consistency (rejecting `Origin: null` and cross-origin mismatches), fails closed with `403 WEBAUTHN_ORIGIN_NOT_ALLOWED` using a static detail message (zero untrusted `Host` reflection), and records sanitized `ActivityEventType.WEBAUTHN_ORIGIN_REJECTED` audit events.
2. **Per-Request `WebauthnService` & Cryptographic Ceremony Binding (`kanban/api/v1/auth_webauthn.py:106-160`, `kanban/auth/mfa/webauthn.py:185-765`):**
   - `_resolve_request_webauthn_service` constructs per-request `WebauthnService` instances without caching request-derived `rp_id` or `expected_origin` on `app.state`.
   - `registration_options` (`excludeCredentials`) and `authentication_options` (`allowCredentials`) filter credentials strictly to `self._effective_cred_rp_id(row.get("rp_id")) == self.rp_id`.
   - `_assert_challenge_origin_binding` verifies consumed registration, step-up assertion, and discoverable login challenges match the active request `(rp_id, expected_origin)`, blocking cross-origin challenge replay with `403 WEBAUTHN_ORIGIN_NOT_ALLOWED`.
   - `_verify_credential_assertion` verifies `cred_effective_rp_id == resolved_rp_id` prior to `py_webauthn` signature verification, blocking cross-domain passkey assertions across both step-up and discoverable 1st-factor login flows.

---

## 3. Global vs Per-Domain MFA Security Invariants

1. **Global MFA Enforcement (`auth_webauthn.py:296-325`, `webauthn.py:905-925`, `policy.py:485-530`, `auth_local.py:125-155`, `auth_identities.py:70-105`):**
   - Global `webauthn_credential_count` gates AAL1 first-factor registration (`_assert_can_register`, preventing AAL1 cross-domain passkey self-enrollment hijack when MFA is already enrolled on another domain), `LAST_FACTOR` admin credential deletion, `mfa_enrollment_required`, and AAL2 step-up enforcement.
2. **Per-Domain Prompted Methods (`policy.py`, `auth_local.py`, `auth_mfa.py`, `auth_session.py`, `auth_identities.py`):**
   - Per-domain `domain_webauthn_credential_count` controls `methods` and `preferred_method` (plus `mfa_domain_unavailable` when a user has only a foreign-domain passkey and zero TOTP/recovery factors on the current domain), ensuring Domain B prompts TOTP/recovery cleanly without offering dead Domain-A passkey prompts.
   - `GET /api/v1/auth/webauthn/credentials` preserves its top-level JSON array contract while enriching each credential with `rp_id`, `current_rp_id`, and `matches_current_domain`, and keeping cross-domain `PATCH` rename and `AAL2`-protected `DELETE` functional.

---

## 4. Admin Governance, Interactive Session Guard & Live Allowlist Sync

1. **Hardened `/api/v1/admin/system-settings` (`kanban/api/v1/admin/system_settings.py:35-309`):**
   - Protected at the router layer with `Depends(require_admin_aal2)` and `Depends(require_server_admin)` (`assert_admin_routes_protected` compliant; `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, and `AAL1` callers are rejected with `403`).
   - `_assert_interactive_server_admin_session` blocks non-interactive MCP, OAuth, and workload tokens as well as `session_id=None` principals from mutating system security settings (`403 FORBIDDEN`).
   - Mutations persist through `kb_auth.system_settings_upsert`, emit an immutable `ActivityEventType.SYSTEM_SETTINGS_UPDATED` audit ledger record, and atomically refresh `OriginPolicySnapshot`.
2. **Live Multi-Surface Propagation & Read-Only Diagnostics (`flow.py`, `csrf.py`, `ws.py`, `headers.py`, `oauth/server.py`, `diagnostics.py`):**
   - `OriginPolicySnapshot.active_extra_origins` feeds dynamically into `OidcFlow`, `CsrfMiddleware`, WebSocket `is_origin_allowed`, `OAuthServer.resolve_public_base_url`, and `SecurityHeadersMiddleware` dynamic CSP `connect-src` (`_resolve_default_csp_bytes` cached by `snapshot.authorized_origins`) without container restarts.
   - `/api/v1/admin/diagnostics` exposes read-only `origin_policy` telemetry safely to both `SERVER_ADMIN` and `WORKSPACE_ADMIN`.

---

## 5. Test Coverage, Static Analysis & Verification Evidence

- **Static, Schema, Docs Taxonomy & License Gates (`docs/qa/KAN-863/build-check.txt`):**
  - `make check` (`ruff check .`, `ruff format --check .` across 4562 files, `mypy` across 1849 files, `lint-imports` 2 kept / 0 broken, `scripts.check_no_dashes --all`, `scripts.check_docs_taxonomy`, `check-migrations --static-only` 126 migrations valid), `make license` (`0` violations), `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint` (`--max-warnings 0`), `pnpm --dir kanban/web build`, and `pnpm --dir kanban/web check:api` all exit `0`.
- **Automated Test & Coverage Suites (`docs/qa/KAN-863/unit-test-results.txt`):**
  - Backend PostgreSQL regression suite (`-W error`): `179 passed` (`0` warnings, `0` failed, `0` skipped).
  - Backend statement & branch coverage: **`96% TOTAL`** (`database/models/system_settings.py` `95%`, `kanban/api/v1/admin/system_settings.py` `97%`, `kanban/auth/mfa/webauthn.py` `96%`, `kanban/auth/origin_policy.py` `96%` - every touched module `>=95%`).
  - Frontend Vitest + V8 coverage: `6 test files, 199 passed` (`98.37%` Stmts / `95.91%` Branch / `99.62%` Lines).
- **Verification Packet Hygiene (`docs/qa/KAN-863/message-to-reality-checker.md`):**
  - Top-of-file Fast-Verify Index matches actual line ranges and file contents, with zero placeholder text and zero Unicode em/en-dashes.

---

Verdict: APPROVED
