# Verification Packet: KAN-967 (SEC-OAUTH-002) - Revision 2

Block OAuth device empty-project scope escalation, enforce explicit authorized tier opt-in and fresh AAL2 checks, upgrade consent CSRF HMAC to canonical `v2|` JSON encoding binding `resource`, `code_challenge_method`, and `requested_scopes`, and harden `DeviceActivatePage` accessibility and WCAG AA contrast.

Branch: `fix/kan967-r2` (based on `main` `d20c888318a3493b02ca4ad8314f427ec03caa23`). Existing `KAN-962` proxy-aware `resolve_client_ip` and atomic `RateLimiter.hit` behavior are preserved unchanged.
Specialist Reviews: `docs/qa/KAN-967/api-specialist-review.md` and `docs/qa/KAN-967/ui-specialist-review.md` (retained and ready for fresh replacement against merged HEAD by `Wave Security Engineer` and `Wave UI Designer`).

## Quick-Start Forensic Index (Open First)

1. **Verbatim Parity Proof (`oauth_authorize_decision` vs `activate_device_code`):**
   - [`docs/qa/KAN-967/primary-source-excerpts.md`](./primary-source-excerpts.md) - verbatim line-numbered excerpts extracted directly from `kanban/api/v1/oauth.py` (`oauth_authorize_decision`, L1194-L1456) alongside `kanban/oauth/device.py` (`_validate_and_narrow_device_scopes` L926-L968, `_validate_projects_belong_to_workspace` L971-L995, `_enforce_admin_project_roles` L998-L1047, `_validate_device_projects_and_tier` L1050-L1256, `activate_device_code` L1410-L1450) proving identical `requested_scopes` intersection, `allowed_project_id` / `allowed_projects` workspace ownership checks, and tier-dominance rules.
2. **Full Storage & URL Contract Test Suite (`11/11 PASSED`, `EXIT=0`):**
   - Appended verbatim to [`docs/qa/KAN-967/unit-test-results.txt`](./unit-test-results.txt). Host `which pg_dump` was not installed; ran against an isolated `pgvector/pgvector:pg16` container (`COMPOSE_PROJECT_NAME=kan967r2`, `KB_TEST_PGSOCKET_DIR=/tmp/kb-pgsock-kan967r2`) with `KB_PG_DUMP_BIN`/`KB_PG_RESTORE_BIN` pointing to `docker exec kan967r2-pg-test-1` wrappers, torn down via trap on exit.
3. **Manifest & Raw `sha256sum -c` Proof (`0 FAILED`):**
   - [`docs/qa/KAN-967/changed-files-manifest.txt`](./changed-files-manifest.txt) (covers all modified source, test, and QA files in `docs/qa/KAN-967/`).
   - [`docs/qa/KAN-967/manifest-verify.txt`](./manifest-verify.txt) (raw `sha256sum -c docs/qa/KAN-967/changed-files-manifest.txt` output, `0 FAILED`).
4. **Screenshots - 6 Required States & Viewport Metadata (All 10 PNGs Visually Inspected):**
   - Every screenshot below has **zero offline/reconnecting banners** and **zero horizontal overflow**.

| State # | Required State | File | Dimensions (px) | Viewport / Theme | Banners / Overflow |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | Unselected consent default | `docs/qa/KAN-967/screenshots/01-consent-unselected-desktop-light.png` | `1440 x 1443` | Desktop (`1440px` wide) / Light | Zero offline/reconnecting banners; zero overflow |
| 1 (resp.) | Unselected consent default (tablet) | `docs/qa/KAN-967/screenshots/06-consent-unselected-tablet.png` | `768 x 1361` | Tablet (`768px` wide) / Light | Zero offline/reconnecting banners; zero overflow |
| 2 | Scope-only Approve disabled | `docs/qa/KAN-967/screenshots/02-scope-only-disabled-desktop-dark.png` | `1440 x 1443` | Desktop (`1440px` wide) / Dark | Zero offline/reconnecting banners; zero overflow |
| 3 | Admin destructive scope warning | `docs/qa/KAN-967/screenshots/03-admin-destructive-desktop-light.png` | `1440 x 1678` | Desktop (`1440px` wide) / Light | Zero offline/reconnecting banners; zero overflow |
| 3b | Admin workspace tier opt-in checked | `docs/qa/KAN-967/screenshots/03b-admin-tier-optin-checked-desktop-light.png` | `1440 x 1547` | Desktop (`1440px` wide) / Light | Zero offline/reconnecting banners; zero overflow |
| 4 | Projects fetch error + Retry (mobile) | `docs/qa/KAN-967/screenshots/04-projects-error-mobile-light.png` | `390 x 1649` | Mobile (`390px` wide) / Light | Zero offline/reconnecting banners; zero overflow |
| 5 | Ready-to-approve (project selected) | `docs/qa/KAN-967/screenshots/05-ready-to-approve-desktop-dark.png` | `1440 x 1364` | Desktop (`1440px` wide) / Dark | Zero offline/reconnecting banners; zero overflow |
| 5b | AAL2 step-up required error | `docs/qa/KAN-967/screenshots/06b-aal2-required-error-desktop-light.png` | `1440 x 1651` | Desktop (`1440px` wide) / Light | Zero offline/reconnecting banners; zero overflow |
| 6 | Completion: Device Approved | `docs/qa/KAN-967/screenshots/07-completion-approved-desktop-light.png` | `1440 x 900` | Desktop (`1440px` wide) / Light | Zero offline/reconnecting banners; zero overflow |
| 6 | Completion: Device Request Denied | `docs/qa/KAN-967/screenshots/08-completion-denied-desktop-dark.png` | `1440 x 900` | Desktop (`1440px` wide) / Dark | Zero offline/reconnecting banners; zero overflow |

## Turn-1 Primary Source Files

- `docs/qa/KAN-967/primary-source-excerpts.md` - verbatim side-by-side parity excerpts (`oauth_authorize_decision` vs `activate_device_code`).
- `kanban/oauth/server.py` (L220-L367) - 148 lines: `CRYP-03`-preserving `v2|` canonical JSON consent CSRF HMAC (`_build_consent_csrf_message`, `parse_consent_csrf_scopes`, `generate_consent_csrf_token`, `verify_consent_csrf_token`).
- `kanban/oauth/device.py` (L997-L1047) - 51 lines: `_enforce_admin_project_roles` blocking `PROJECT_ADMIN` on `admin:destructive` and verifying per-project `ADMIN` dominance across every requested project.
- `kanban/oauth/device.py` (L1199-L1262) - 64 lines: workspace and server tier opt-in dominance (`SERVER_ADMIN` for `server`, `WORKSPACE_ADMIN`/`SERVER_ADMIN` for workspace-tier `/mcp/admin` and `admin:destructive`, and `WORKSPACE_MEMBER`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` for non-admin workspace-tier grants).
- `kanban/api/v1/oauth.py` (L1194-L1456) - `oauth_authorize_decision` parity implementation (`requested_scopes` intersection, `allowed_project_id` ownership check, admin/destructive tier dominance, `server -> workspace` downgrade).
- `kanban/api/v1/oauth.py` (L3220-L3330) - 111 lines: `activate_device` `has_destructive_scope` check (including omitted `scopes=None`), `per_project_admin_check` deferral for non-destructive project-scoped `/mcp/admin`, and per-project `ADMIN` verification across `eff_projs`.

## Turn-2 Supporting Evidence Files

- `docs/qa/KAN-967/unit-test-results.txt` (verbatim backend pytest + coverage + frontend Vitest + coverage + full 11/11 `test_storage_and_url_contracts.py` on isolated PG16)
- `docs/qa/KAN-967/build-check.txt` (verbatim `ruff`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, `typecheck`, `eslint . --max-warnings 0`, `vite build`)
- `docs/qa/KAN-967/git-diff.patch` (full diff against `047e3fcd9`)
- `docs/qa/KAN-967/changed-files-manifest.txt` (SHA-256 manifest of all source, test, and QA files)
- `docs/qa/KAN-967/manifest-verify.txt` (raw `sha256sum -c` output, `0 FAILED`)

## Summary of Changes

1. **Backend Scope, Tier, AAL2 & Race Hardening (`kanban/oauth/device.py`, `kanban/api/v1/oauth.py`):**
   - Rejects empty `allowed_scopes: []` (`422 INVALID_SCOPE`) and empty `allowed_projects: []` (`422 INVALID_PROJECT_SCOPE`) with zero falsy fallback to `requested_scopes` or all-project grants.
   - Strictly intersects approved scopes with `SURFACE_SCOPES[surface]` and `code_record.requested_scopes`.
   - Requires explicit `scope_tier_opt_in="workspace"|"server"` for all-project grants, verified against caller role dominance (`SERVER_ADMIN` for `server`; `WORKSPACE_ADMIN`/`SERVER_ADMIN` and never `PROJECT_ADMIN` for workspace-tier `/mcp/admin` and `admin:destructive`; `WORKSPACE_MEMBER`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` for non-admin workspace-tier grants).
   - Enforces `_enforce_admin_project_roles` on all project-tier approvals: blocks `PROJECT_ADMIN` on `admin:destructive` (including omitted `scopes=None` falling back to `code_row.requested_scopes`) and requires `ADMIN` dominance on every requested project UUID for `/mcp/admin`.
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
