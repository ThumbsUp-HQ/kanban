# Verification Packet: KAN-967 (SEC-OAUTH-002)

Block OAuth device empty-project scope escalation, enforce explicit authorized tier opt-in and fresh AAL2 checks, upgrade consent CSRF HMAC to canonical `v2|` JSON encoding binding `resource`, `code_challenge_method`, and `requested_scopes`, and harden `DeviceActivatePage` accessibility and WCAG AA contrast.

Branch: `feat/KAN-967` (forked from `047e3fcd9`). Existing `KAN-962` proxy-aware `resolve_client_ip` and atomic `RateLimiter.hit` behavior are preserved unchanged.
Specialist Reviews: `docs/qa/KAN-967/api-specialist-review.md` (`Verdict: APPROVED`), `docs/qa/KAN-967/ui-specialist-review.md` (`Verdict: APPROVED`).

## Turn-1 Primary Source Files

- `kanban/oauth/server.py` (L220-L367) - 148 lines: `CRYP-03`-preserving `v2|` canonical JSON consent CSRF HMAC (`_build_consent_csrf_message`, `parse_consent_csrf_scopes`, `generate_consent_csrf_token`, `verify_consent_csrf_token`).
- `kanban/oauth/device.py` (L997-L1047) - 51 lines: `_enforce_admin_project_roles` blocking `PROJECT_ADMIN` on `admin:destructive` and verifying per-project `ADMIN` dominance across every requested project.
- `kanban/oauth/device.py` (L1199-L1262) - 64 lines: workspace and server tier opt-in dominance (`SERVER_ADMIN` for `server`, `WORKSPACE_ADMIN`/`SERVER_ADMIN` for workspace-tier `/mcp/admin` and `admin:destructive`, and `WORKSPACE_MEMBER`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` for non-admin workspace-tier grants).
- `kanban/api/v1/oauth.py` (L3220-L3330) - 111 lines: `activate_device` `has_destructive_scope` check (including omitted `scopes=None`), `per_project_admin_check` deferral for non-destructive project-scoped `/mcp/admin`, and per-project `ADMIN` verification across `eff_projs`.

Total Turn-1 primary source lines: 374 (`<= 420`, all `Lend <= wc -l`).

## Turn-2 Supporting Evidence Files

- `docs/qa/KAN-967/unit-test-results.txt` (verbatim backend pytest + coverage + frontend Vitest + coverage)
- `docs/qa/KAN-967/build-check.txt` (verbatim `ruff`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `typecheck`, `eslint . --max-warnings 0`, `vite build`)
- `docs/qa/KAN-967/git-diff.patch` (full diff against `047e3fcd9`)
- `docs/qa/KAN-967/screenshots/` (10 Playwright PNGs across `1440x900` Light/Dark, `768x1024` Tablet, and `390x844` Mobile Light, zero `Reconnecting...` banner):
  - `01-consent-unselected-desktop-light.png`
  - `02-scope-only-disabled-desktop-dark.png`
  - `03-admin-destructive-desktop-light.png`
  - `03b-admin-tier-optin-checked-desktop-light.png`
  - `04-projects-error-mobile-light.png`
  - `05-ready-to-approve-desktop-dark.png`
  - `06-consent-unselected-tablet.png`
  - `06b-aal2-required-error-desktop-light.png`
  - `07-completion-approved-desktop-light.png`
  - `08-completion-denied-desktop-dark.png`

## Summary of Changes

1. **Backend Scope, Tier, AAL2 & Race Hardening (`kanban/oauth/device.py`, `kanban/api/v1/oauth.py`):**
   - Rejects empty `allowed_scopes: []` (`422 INVALID_SCOPE`) and empty `allowed_projects: []` (`422 INVALID_PROJECT_SCOPE`) with zero falsy fallback to `requested_scopes` or all-project grants.
   - Strictly intersects approved scopes with `SURFACE_SCOPES[surface]` and `code_record.requested_scopes`.
   - Requires explicit `scope_tier_opt_in="workspace"|"server"` for all-project grants, verified against caller role dominance (`SERVER_ADMIN` for `server`; `WORKSPACE_ADMIN`/`SERVER_ADMIN` and never `PROJECT_ADMIN` for workspace-tier `/mcp/admin` and `admin:destructive`; `WORKSPACE_MEMBER`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` for non-admin workspace-tier grants).
   - Enforces `_enforce_admin_project_roles` on all project-tier approvals: blocks `PROJECT_ADMIN` on `admin:destructive` (including omitted `scopes=None` falling back to `code_row.requested_scopes`) and requires `ADMIN` dominance on every requested project UUID for `/mcp/admin`. In `activate_device`, `per_project_admin_check` defers role verification from workspace-level to the per-project loop when `not has_destructive_scope`, `target_proj_id is None`, `body.scope_tier_opt_in is None`, and `eff_projs` is non-empty, allowing a `PROJECT_ADMIN` to approve non-destructive `admin:read` strictly on their own project.
   - Enforces fresh AAL2 via `kb_auth.session_touch_aal2` inside `activate_device_code` (plus stateless timestamp fallback) for `/mcp/admin` and `admin:destructive`.
   - Serializes concurrent activations using transaction-scoped `pg_advisory_xact_lock` + re-read + `SELECT ... FOR UPDATE` + conditional `UPDATE ... WHERE status = 'pending'` + checked boolean return from `update_oauth_device_code_state`.
   - Rejects cross-workspace device code activation (`403 FORBIDDEN`) and verifies every UUID in `allowed_projects` belongs to `workspace_id`.
   - Adds explicit `verify_same_origin_request` check inside `activate_device` (`403 CSRF_INVALID`) alongside `CsrfMiddleware`.
   - Applies matching `requested_scopes` strict intersection, `allowed_project_id` ownership verification, project swap blocking, `admin:destructive` AAL2 enforcement, and non-`SERVER_ADMIN` `server -> workspace` downgrade in `oauth_authorize_decision`.

2. **Canonical `v2|` Consent CSRF HMAC (`kanban/oauth/server.py`):**
   - Preserves `CRYP-03` (`OAUTH_CONSENT_CSRF_PURPOSE = "oauth/consent-csrf"`).
   - Replaces delimiter-ambiguous `v1|...|...` concatenation with `v2|` canonical JSON encoding binding `session_id`, `client_id`, `redirect_uri`, `code_challenge`, `code_challenge_method`, `state`, `surface`, `resource`, sorted deduplicated `requested_scopes`, and `exp`.
   - Embeds canonical base64url `requested_scopes` inside the signed 3-part `{exp}.{b64_scopes}.{sig}` token and emits `<input type="hidden" name="requested_scopes" ... />` in `render_consent_screen`. Any tampering, stripping, or legacy `v1` token fails HMAC verification (`403 CSRF_INVALID`).

3. **Frontend Consent UX, Accessibility & Contrast (`oauthApi.ts`, `DeviceActivatePage.tsx`, `DeviceActivatePage.css`):**
   - Adds `scope_tier`, `can_opt_in_workspace_tier`, `can_opt_in_server_tier`, `requires_aal2` to `DeviceCodeInfoResponse`, and `scope_tier_opt_in` to `DeviceActivateRequest`.
   - Keeps scopes, projects, and tier opt-ins unselected by default; disables `approve-button` until at least one scope and either one project or an authorized mutually exclusive tier opt-in is selected.
   - Displays effective `scope_tier` and formatted `expires_at` with warning callout for workspace/server tiers and a `"Use a different code"` reset action returning focus to `#user-code-input`.
   - Replaces silent `[]` fallback on `/api/v1/projects` failure with inline error banner and `Retry` button.
   - Adds `aria-describedby` inline validation copy, `Destructive` badge and warning text for `admin:destructive`, `Elevated` badge for sensitive scopes, `aria-pressed` on `Read-Only` chip, `<fieldset>`/`<legend>` groups with live selected counts, `aria-live="polite"` status boxes, focus management, `aria-busy`, `min-height: 44px` buttons, `:disabled` and `:focus-visible` `var(--focus-ring)` styles, `theme.css` WCAG AA tokens (zero hardcoded dark-only hexes), tablet (`768px`) responsive layout, zero inline `style={{}}`, and preserves `.kb-device-activate-doc-link` (`white-space: nowrap`), `.kb-device-activate-header-top`, and `@media (max-width: 480px)`.

## Legacy Test Fixture Updates (Authorized)

- `kanban/tests/api/test_sec_auth_003.py` (`L272`, `L512`, `L585`): added explicit `scope_tier_opt_in: "workspace"` and `v2|` `resource`/`code_challenge_method`/`requested_scopes` args to crafted CSRF helper calls.
- `kanban/tests/api/test_sec_auth_004.py` (`L258`, `L530`, `L571`): used `SERVER_ADMIN` for server-tier refresh narrowing, simulated a legacy `scope_tier='server'` DB grant for non-`SERVER_ADMIN` outsider denial, and added `scope_tier_opt_in: "workspace"` to device activation.
- `kanban/tests/api/test_sec_auth_015.py` (`L299`, `L914`, `L1019`, `L1393`, `L1741`, `L2178`, `L2215`): added explicit `scope_tier_opt_in` and `v2|` `resource`/`requested_scopes` arguments, and aligned the cross-workspace confidential client device fixture with active-workspace ownership enforcement.

## Known Out-of-Scope Follow-Ups

- `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql`: `update_oauth_device_code_state` SQL RPC itself lacks `AND dc.status = 'pending'` in SQL (migrations are outside `KAN-967` file scope); application layer enforces atomicity via `pg_advisory_xact_lock`, re-read, `FOR UPDATE`, conditional `UPDATE ... WHERE status = 'pending'`, and checked RPC boolean return.
- `kanban/tests/contracts/test_storage_and_url_contracts.py::test_scheduled_backup_and_entrypoint_round_trip_attachments_icons_and_keyring` requires host `pg_dump` pointed at the test PostgreSQL socket (`/tmp/kb-pgsock`); the other 10 storage/URL/`CRYP-03` contract tests pass with pure unfiltered `-W error`.
