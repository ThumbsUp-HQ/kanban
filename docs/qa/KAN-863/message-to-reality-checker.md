# KAN-863 Verification Proof Packet for Reality Checker

## 1. Exact Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

Note: `thumbs-up-kanban.wiki/` is `.gitignore`d in the main repository (`.gitignore` line 39); its 1:1 synchronized git-tracked mirror in this repository is `kanban/web/src/features/docs-center/wikiManifest.ts`, verified by `scripts/check_docs_taxonomy.py`.

| Component / Requirement | File Path | Start Line | End Line | What to Verify |
| :--- | :--- | ---: | ---: | :--- |
| Migration revision chain | `database/migrations/versions/p6_59_webauthn_multi_origin_policy.py` | 1 | 28 | Single head chained to `p6_58_outbox_diagnostics_stats_rpc` |
| Schema, RLS & `kb_auth_owner` RPCs (Up) | `database/migrations/sql/p6_59_webauthn_multi_origin_policy.up.sql` | 1 | 200 | `public.system_settings` FORCE RLS + `system_settings_{get,upsert}` RPCs + `rp_id` / `expected_origin` columns |
| `kb_auth` MFA & WebAuthn RPCs (Up) | `database/migrations/sql/p6_59_webauthn_multi_origin_policy.up.sql` | 201 | 562 | `mfa_status` global vs domain counts, `webauthn_challenge_*` & `passkey_login_challenge_*` `(rp_id, expected_origin)` |
| SQLAlchemy `SystemSettings` model | `database/models/system_settings.py` | 1 | 76 | `SystemSettings` column/constraint parity with migration |
| WebAuthn credential & challenge ORM columns | `database/models/auth.py` | 140 | 250 | `WebauthnCredential.rp_id`, `WebauthnChallenge.rp_id`, `expected_origin` |
| Origin validation & `rpId` resolver core | `kanban/auth/origin_policy.py` | 104 | 334 | `validate_webauthn_extra_origin` (rejects IP/wildcard/non-localhost HTTP), `derive_rp_id_for_origin`, cache updater |
| Origin policy cache & request extraction | `kanban/auth/origin_policy.py` | 335 | 654 | TTL snapshot loader, trusted-proxy `_rightmost_header_token` (`getlist()`), `resolve_request_candidate_origin`, audit helper |
| Origin policy enforcement & telemetry | `kanban/auth/origin_policy.py` | 655 | 989 | `build_derived_origins_list`, `inspect_request_origin_telemetry`, `resolve_webauthn_origin_and_rp_id`, `403 WEBAUTHN_ORIGIN_NOT_ALLOWED` |
| WebAuthn ceremony origin/challenge binding | `kanban/auth/mfa/webauthn.py` | 185 | 451 | `WebauthnService` per-request isolation, `_assert_challenge_origin_binding`, `excludeCredentials` domain filtering |
| WebAuthn assertion & credential filtering | `kanban/auth/mfa/webauthn.py` | 452 | 946 | `allowCredentials` domain filtering, `expected_rp_id` / `expected_origin` scalar verification, login & list enrichment |
| MFA AAL2 gating (global vs domain) | `kanban/auth/mfa/policy.py` | 41 | 652 | Global factor gating (`_RequireAal2`, `require_admin_aal2`) vs per-domain `methods`/`preferred` |
| WebAuthn REST routes | `kanban/api/v1/auth_webauthn.py` | 93 | 415 | Per-request `_resolve_request_webauthn_service`, AAL1 cross-domain first-factor hijack guard (`_assert_can_register`) |
| Local login MFA domain gating | `kanban/api/v1/auth_local.py` | 105 | 175 | Global `mfa_required` + domain `domain_webauthn_credential_count` + `mfa_domain_unavailable` |
| Session & Identity Link MFA domain gating | `kanban/api/v1/auth_session.py` | 105 | 160 | `GET /auth/session` `current_rp_id` + domain passkey method filtering |
| Identity link AAL2 guard | `kanban/api/v1/auth_identities.py` | 55 | 105 | `require_link_aal2` global factor check + domain `methods` |
| Admin system-settings API & cache sync | `kanban/api/v1/admin/system_settings.py` | 44 | 309 | `require_admin_aal2` + `require_server_admin`, non-interactive MCP/API token block, audit event, `update_origin_policy_cache` |
| Admin diagnostics origin telemetry | `kanban/api/v1/admin/diagnostics.py` | 197 | 220 | `OriginPolicyDiagnosticsInfo` schema + `origin_policy` diagnostics output (`L1125-1165`) |
| Dynamic allowlist consumers | `kanban/auth/sessions/csrf.py` | 195 | 235 | CSRF, `OidcFlow`, `ws.py`, `headers.py`, `oauth/server.py` reading `active_extra_origins` |
| Problem catalog entry | `kanban/api/problems.py` | 70 | 95 | `WEBAUTHN_ORIGIN_NOT_ALLOWED` static detail + docs anchor |
| Origin Security Policy React panel | `kanban/web/src/features/admin/OriginSecurityPolicyPanel.tsx` | 1 | 538 | Roving `tabIndex` Allow/Deny radiogroup, `tabbable={true}` help hint, env-pinned origins, admin extra HTTPS whitelist |
| Origin Security Policy stylesheet | `kanban/web/src/features/admin/OriginSecurityPolicyPanel.css` | 1 | 355 | Theme-adaptive `--badge-bg`/`--badge-fg`, `--focus-ring`, responsive grid, `>=44px` mobile tap targets |
| Diagnostics Studio mounting & `?tab` fix | `kanban/web/src/features/admin/AdminDiagnosticsStudio.tsx` | 200 | 860 | Query tab precedence fix (`queryTab ?? defaultTab ?? routeTab`) + `OriginSecurityPolicyPanel` mount |
| Auth Studio `?tab=passkey-policy` & mobile tabs | `kanban/web/src/features/admin-auth/AuthStudioPage.tsx` | 805 | 1090 | Passkey Policy tab & interactive `OriginSecurityPolicyPanel`; `adminAuth.css` `L703-736` wrapped `>=44px` tabs |
| Personal Settings Passkeys UX | `kanban/web/src/features/settings/PersonalSettingsPage.tsx` | 1115 | 1335 | `Current domain` pill + `tabbable={true}` help, `(this domain)`/`(other domain)` badges, cross-domain disabled `Test Key` hint |
| Personal Settings Passkeys styles | `kanban/web/src/features/settings/PersonalSettingsPage.css` | 570 | 630 | Single-line desktop `.kb-passkey-actions`, `>=44px` mobile/coarse-pointer button tap targets |
| SecondFactorStep domain guidance & CSS | `kanban/web/src/features/auth/SecondFactorStep.tsx` | 140 | 428 | `mfaDomainUnavailable` recovery/TOTP/Passkey fallback notice; `auth.css` `L434-445, L624-639` `--fg-primary` + `>=44px` |
| Docs help catalog & wiki anchor | `kanban/web/src/components/help/errorHelpCatalog.ts` | 100 | 120 | `WEBAUTHN_ORIGIN_NOT_ALLOWED` mapping to `/docs/multi-card-authentication-studio#webauthn-multi-origin-rp-id` |
| Docs wiki mirror chapter | `kanban/web/src/features/docs-center/wikiManifest.ts` | 1534 | 1652 | Synchronized `multi-card-authentication-studio` chapter with `#webauthn-multi-origin-rp-id` |
| Multi-origin & migration test suites | `kanban/tests/auth/test_webauthn_multi_origin.py` | 1 | 120 | End-to-end dual-domain registration, login, AAL1 hijack prevention, replay block, CSRF/WS/OIDC sync |

## 2. Exact Visual Proof Paths (`repo_view_image(path)`)

All 10 screenshots were captured zero-mock against the real Vite production build (`dist/`), FastAPI backend, and live PostgreSQL database:

| # | Viewport & Theme | Repo-Relative Screenshot Path | Verified Surface |
| :-: | :--- | :--- | :--- |
| 1 | `1440x900` Light | `docs/qa/KAN-863/screenshots/auth-studio-passkey-policy-desktop-light.png` | Auth Studio `?tab=passkey-policy`: telemetry tiles, Allow/Deny radiogroup, env-pinned & admin-authorized HTTPS origins |
| 2 | `1440x900` Dark | `docs/qa/KAN-863/screenshots/auth-studio-passkey-policy-desktop-dark.png` | Auth Studio `?tab=passkey-policy` Dark mode: high-contrast `--badge-bg`/`--badge-fg` `Primary` pill & semantic Allow/Active pills |
| 3 | `390x844` Mobile Light | `docs/qa/KAN-863/screenshots/auth-studio-passkey-policy-mobile-light.png` | Mobile Light Auth Studio Passkey Policy: wrapped tab bar, stacked telemetry cards, `>=44px` Allow/Deny tap targets |
| 4 | `390x844` Mobile Dark | `docs/qa/KAN-863/screenshots/auth-studio-passkey-policy-mobile-dark.png` | Mobile Dark Auth Studio Passkey Policy: wrapped tab bar, stacked telemetry cards, `>=44px` Allow/Deny tap targets |
| 5 | `1440x900` Light | `docs/qa/KAN-863/screenshots/admin-diagnostics-security-desktop-light.png` | Admin Diagnostics `/admin/diagnostics?tab=security` Light mode mounting live origin policy & telemetry |
| 6 | `1440x900` Dark | `docs/qa/KAN-863/screenshots/admin-diagnostics-security-desktop-dark.png` | Admin Diagnostics `/admin/diagnostics?tab=security` Dark mode mounting live origin policy & telemetry |
| 7 | `1440x900` Light | `docs/qa/KAN-863/screenshots/personal-settings-passkeys-desktop-light.png` | Personal Settings Passkeys Light: `Current domain: localhost` pill, `(other domain)` badge, single-line `Test Key` / `Rename` / `Remove`, `Test on kanban.adamoutler.com` hint |
| 8 | `1440x900` Dark | `docs/qa/KAN-863/screenshots/personal-settings-passkeys-desktop-dark.png` | Personal Settings Passkeys Dark: `Current domain: localhost` pill, `(other domain)` badge, single-line actions, clear domain hint |
| 9 | `390x844` Mobile Light | `docs/qa/KAN-863/screenshots/personal-settings-passkeys-mobile-light.png` | Mobile Light Passkeys: responsive card layout, `>=44px` `Test Key` / `Rename` / `Remove` tap targets |
| 10 | `390x844` Mobile Dark | `docs/qa/KAN-863/screenshots/personal-settings-passkeys-mobile-dark.png` | Mobile Dark Passkeys: responsive card layout, `>=44px` `Test Key` / `Rename` / `Remove` tap targets |

## Summary of Implemented Behavior

1. **Migration (`p6_59_webauthn_multi_origin_policy`) & Database RLS / Models:**
   - Adds `public.system_settings` singleton (`id=1`, `enable_issue_export`, `enable_issue_import`, `webauthn_multi_origin_policy` IN `('allow', 'deny')`, `extra_public_origins` JSONB array, `updated_at`, `updated_by_principal_id`) owned by `kb_auth_owner`, `FORCE ROW LEVEL SECURITY`, and hardened `kb_auth.system_settings_get()` / `kb_auth.system_settings_upsert(...)` `SECURITY DEFINER` RPCs enforcing active `SERVER_ADMIN` membership and blocking principal spoofing.
   - Adds `webauthn_credentials.rp_id` (nullable for backward compatibility with primary `rpId`) and `webauthn_challenges.(rp_id, expected_origin)` with updated `kb_auth.*` RPCs (`mfa_status`, `webauthn_credential_register`, `webauthn_credentials_for_principal`, `webauthn_challenge_{create,consume}`, `passkey_login_challenge_{create,consume}`).
   - Verified `p6_58 -> p6_59 -> p6_58 -> p6_59` roundtrip, `test_p1_14_rls_catalog.py`, `test_p1_17_models.py`, `test_rls_equivalence_prover.py`, and static `check-migrations` (126 migrations, single head).

2. **Origin Policy Engine, Per-Host `rpId` Derivation & Global/Domain MFA Invariants:**
   - `kanban/auth/origin_policy.py` enforces strict HTTPS origin validation (rejects raw IPv4/IPv6 literals, wildcards, userinfo, paths/queries/fragments, >253-char FQDNs, and non-localhost `http://`), trusts `X-Forwarded-Proto`/`X-Forwarded-Host` (taking rightmost token via `headers.getlist()`) strictly for `is_trusted_proxy_peer(request)`, verifies browser `Origin` header consistency, and blocks unauthorized/deny-policy origins with `403 WEBAUTHN_ORIGIN_NOT_ALLOWED` (static error detail, zero `Host` header reflection, immutable `WEBAUTHN_ORIGIN_REJECTED` audit event).
   - `WebauthnService` is resolved per-request (never cached on `app.state` except pre-injected test mocks), filters `allowCredentials`/`excludeCredentials` to the active domain `rpId`, binds challenges to `(rp_id, expected_origin)`, and rejects cross-origin challenge replay or mismatched credential `rp_id`.
   - Global `webauthn_credential_count` gates AAL1 first-factor enrollment (`_assert_can_register`), `LAST_FACTOR` deletion, and login/admin/link AAL2 requirements (blocking AAL1 cross-domain self-enrollment hijack), while per-domain `domain_webauthn_credential_count` populates `methods`/`preferred_method` so users with only a Domain-A passkey + TOTP/recovery prompt cleanly on Domain B without broken WebAuthn prompts (`mfa_domain_unavailable` fallback notice when no domain factor is enrolled).
   - Live `OriginPolicySnapshot` propagates admin policy changes immediately to WebAuthn, `OidcFlow`, `CsrfMiddleware`, WebSocket origin validation, `OAuthServer`, and dynamic `SecurityHeadersMiddleware` CSP `connect-src`.

3. **Admin Policy Studio, Personal Passkeys UX & Accessibility Polish:**
   - `GET/PATCH /api/v1/admin/system-settings` enforces `require_admin_aal2`, `require_server_admin`, and interactive browser session checks (blocking non-interactive MCP/API credentials from modifying origin policy), records `SYSTEM_SETTINGS_UPDATED`, and syncs runtime caches.
   - `OriginSecurityPolicyPanel` (`Allow`/`Deny` roving-tabindex `radiogroup` toggle, `tabbable={true}` policy help hint, theme-adaptive `.osp-badge--primary`, `--focus-ring` outlines, env-pinned read-only list, admin extra HTTPS origin editor, live telemetry) is mounted in both `AuthStudioPage` (`/admin/auth?tab=passkey-policy` with responsive wrapped `>=44px` tabs) and `AdminDiagnosticsStudio` (`/admin/diagnostics?tab=security` with read-only mode for Workspace Admins).
   - `PersonalSettingsPage` renders `Current domain: <rpId>` + `tabbable={true}` help hint, `(this domain)` / `(other domain)` passkey badges, single-line desktop passkey actions (`white-space: nowrap`), disabled `Test Key` with `"Test on <rpId>"` guidance for foreign-domain passkeys, and `>=44px` mobile/coarse tap targets.
   - `SecondFactorStep` `mfaDomainUnavailable` recovery/TOTP/Passkey fallback uses semantic `.auth-copy-btn` `--fg-primary` contrast and `>=44px` mobile tap targets.

4. **Verification Evidence Files in `docs/qa/KAN-863/`:**
   - `unit-test-results.txt` (179/179 backend `-W error`, 96% backend coverage, 200/200 frontend Vitest, 98.4% / 96.02% / 99.63% frontend V8 coverage, 10 zero-mock Playwright PNG captures)
   - `build-check.txt` (`make check`, `make license`, `tsc -b --noEmit`, `eslint --max-warnings 0`, `vite build`, `check:api`, `secret_scan_gate.py`)
   - `api-specialist-review.md` and `ui-specialist-review.md`
   - `changed-files-manifest.txt` (`git diff --name-status` + `sha256sum` verifiable manifest) and `git-diff.patch`
   - `screenshots/*.png` (10 light/dark desktop & mobile captures)
