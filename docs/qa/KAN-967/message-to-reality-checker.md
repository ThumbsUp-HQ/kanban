# Verification Packet: KAN-967 (SEC-OAUTH-002) - Revision 4

Block OAuth device empty-project scope escalation, enforce explicit authorized tier opt-in and fresh AAL2 checks, upgrade consent CSRF HMAC to canonical `v2|` JSON encoding binding `resource`, `code_challenge_method`, and `requested_scopes`, and harden `DeviceActivatePage` accessibility and WCAG AA contrast.

Branch: `fix/kan967-r4` (based on `b66b6162bee01e99b5f022894e784aa23fd963d6`). Existing `KAN-962` proxy-aware `resolve_client_ip` and atomic `RateLimiter.hit` behavior are preserved unchanged.
Specialist Reviews: `docs/qa/KAN-967/api-specialist-review.md` and `docs/qa/KAN-967/ui-specialist-review.md` (substantive line-cited `APPROVED` reviews ready for `@merge-ci` to stamp final merged HEAD SHA while preserving full audit bodies).

## First-Step Direct Read List (Exact Disk Line Counts)

1. **Verbatim Primary Source Excerpts (`EXCERPT_MISMATCHES=0`):**
   - `docs/qa/KAN-967/primary-source-excerpts.md` (`278` lines; `224` lines programmatically re-verified against disk, `0` mismatches, plus source index table for surrounding context):
     - `kanban/oauth/server.py` `L220-L249` (`_build_consent_csrf_message`), `L316-L367` (`verify_consent_csrf_token`)
     - `kanban/oauth/device.py` `L868-L908` (`_enforce_fresh_aal2`), `L927-L966` (`_validate_and_narrow_device_scopes`), `L1072-L1089` (empty `allowed_projects` & conflicting tier guard), `L1316-L1342` (advisory lock & cross-workspace guard), `L1376-L1391` (pending row `FOR UPDATE` lock)
     - Source index pointers to `kanban/oauth/device.py:968-1515`, `kanban/api/v1/oauth.py:1310-1460`, and `kanban/api/v1/oauth.py:3184-3342`
2. **100% Unedited Test Logs & Summary (ZERO lines stripped):**
   - `docs/qa/KAN-967/unit-test-summary.md` (`23` lines - compact table with exact line anchors)
   - `docs/qa/KAN-967/unit-test-results.txt` (`299` lines - 100% unedited raw stdout/stderr: Python `108 passed in 110.16s (0:01:50)` at `L262`, `-v -W error`, `PYTEST_EXIT=0`, branch coverage at `L264-L274` (`oauth.py 96%`, `device.py 95%`, `server.py 97%`, `TOTAL 96%`, `COVERAGE_EXIT=0`), Vitest `50 passed (50)` v8 coverage `99.6% Stmts / 96.13% Branch` `VITEST_EXIT=0` at `L275-L299`)
3. **Tablet, Mobile & Desktop Screenshots (All 10 PNGs Visually Inspected via `read_file`):**
   - Read Tablet (`06-consent-unselected-tablet.png`, `768 x 1361`) and Mobile (`04-projects-error-mobile-light.png`, `390 x 1649`) FIRST, then all Desktop Light/Dark captures below.
4. **Build Checks & Manifest Integrity Proof:**
   - `docs/qa/KAN-967/build-check.txt` (`make check 7/7`, `tsc --noEmit`, `eslint --max-warnings 0`, `vite build`, all `EXIT=0`)
   - `docs/qa/KAN-967/manifest-verify.txt` (raw `sha256sum -c docs/qa/KAN-967/changed-files-manifest.txt` output, `0 FAILED`, `SHA256SUM_EXIT=0`)
   - `kanban/tests/oauth/test_device_activation_scoping.py` (`1525` lines)

## Screenshots - All 6 Required States & Viewport Metadata (All 10 PNGs)

Every screenshot below has **zero offline/reconnecting banners**, **zero horizontal overflow**, **`>=44px` touch targets** on action buttons, and WCAG AA contrast across Light and Dark themes.
Note: `07-completion-approved-desktop-light.png` (`"Device Approved!"`) is the app's legitimate `data-testid="completion-approved"` UI screen, NOT a QA approval banner.

| Priority / Required State | File | Dimensions (px) | Viewport / Theme | Banners / Overflow |
| :--- | :--- | :--- | :--- | :--- |
| FIRST / State 1 (0/0 disabled, tablet) | `docs/qa/KAN-967/screenshots/06-consent-unselected-tablet.png` | `768 x 1361` | Tablet (`768px`) / Light | Zero banners; zero overflow; `>=44px` buttons |
| FIRST / State 5 (projects error + Retry, mobile) | `docs/qa/KAN-967/screenshots/04-projects-error-mobile-light.png` | `390 x 1649` | Mobile (`390px`) / Light | Zero banners; zero overflow; stacked `>=44px` buttons |
| State 1 (0/0 disabled, desktop) | `docs/qa/KAN-967/screenshots/01-consent-unselected-desktop-light.png` | `1440 x 1443` | Desktop (`1440px`) / Light | Zero banners; zero overflow |
| State 2 (scope-only / 0-project disabled) | `docs/qa/KAN-967/screenshots/02-scope-only-disabled-desktop-dark.png` | `1440 x 1443` | Desktop (`1440px`) / Dark | Zero banners; zero overflow |
| State 3 (admin destructive warning) | `docs/qa/KAN-967/screenshots/03-admin-destructive-desktop-light.png` | `1440 x 1678` | Desktop (`1440px`) / Light | Zero banners; zero overflow |
| State 4 (opt-in checked, enabled) | `docs/qa/KAN-967/screenshots/03b-admin-tier-optin-checked-desktop-light.png` | `1440 x 1547` | Desktop (`1440px`) / Light | Zero banners; zero overflow |
| State 3 (valid enabled, project selected) | `docs/qa/KAN-967/screenshots/05-ready-to-approve-desktop-dark.png` | `1440 x 1364` | Desktop (`1440px`) / Dark | Zero banners; zero overflow |
| State 6 (AAL2_REQUIRED error + Verify 2FA) | `docs/qa/KAN-967/screenshots/06b-aal2-required-error-desktop-light.png` | `1440 x 1651` | Desktop (`1440px`) / Light | Zero banners; zero overflow |
| State 6 (completion: Device Approved) | `docs/qa/KAN-967/screenshots/07-completion-approved-desktop-light.png` | `1440 x 900` | Desktop (`1440px`) / Light | Zero banners; zero overflow |
| State 6 (completion: Device Request Denied) | `docs/qa/KAN-967/screenshots/08-completion-denied-desktop-dark.png` | `1440 x 900` | Desktop (`1440px`) / Dark | Zero banners; zero overflow |

## Summary of Changes

1. **Backend Scope, Tier, AAL2 & Race Hardening (`kanban/oauth/device.py`, `kanban/api/v1/oauth.py`):**
   - Rejects empty `allowed_scopes: []` (`422 INVALID_SCOPE`) and empty `allowed_projects: []` (`422 INVALID_PROJECT_SCOPE`) with zero falsy fallback.
   - Strictly intersects approved scopes with `SURFACE_SCOPES[surface]` and `code_record.requested_scopes`.
   - Requires explicit `scope_tier_opt_in="workspace"|"server"` for all-project grants, verified against caller role dominance (`SERVER_ADMIN` for `server`; `WORKSPACE_ADMIN`/`SERVER_ADMIN` for workspace-tier `/mcp/admin` and `admin:destructive`; `WORKSPACE_MEMBER`/`WORKSPACE_ADMIN`/`SERVER_ADMIN` for non-admin workspace-tier grants).
   - Enforces `_enforce_admin_project_roles` on project-tier approvals (blocks `PROJECT_ADMIN` on `admin:destructive`, requires `ADMIN` dominance per project UUID for `/mcp/admin`).
   - Enforces fresh AAL2 via `kb_auth.session_touch_aal2` inside `activate_device_code` (plus stateless timestamp fallback) for `/mcp/admin` and `admin:destructive`.
   - Serializes concurrent activations via `pg_advisory_xact_lock`, re-fetch, `SELECT ... FOR UPDATE`, conditional `UPDATE ... WHERE status = 'pending'`, and checked RPC boolean return.
   - Applies matching `requested_scopes` strict intersection, `allowed_project_id` ownership verification, project swap blocking, `admin:destructive` AAL2 enforcement, and non-`SERVER_ADMIN` `server -> workspace` downgrade in `oauth_authorize_decision`.

2. **Canonical `v2|` Consent CSRF HMAC (`kanban/oauth/server.py`):**
   - Preserves `CRYP-03` (`OAUTH_CONSENT_CSRF_PURPOSE = "oauth/consent-csrf"`).
   - Replaces delimiter-ambiguous `v1|...|...` concatenation with `v2|` canonical JSON encoding binding `session_id`, `client_id`, `redirect_uri`, `code_challenge`, `code_challenge_method`, `state`, `surface`, `resource`, sorted deduplicated `requested_scopes`, and `exp`.
   - Embeds canonical base64url `requested_scopes` in `{exp}.{b64_scopes}.{sig}` and emits hidden `requested_scopes` input in `render_consent_screen`.

3. **Frontend Consent UX, Accessibility & Contrast (`oauthApi.ts`, `DeviceActivatePage.tsx`, `DeviceActivatePage.css`):**
   - Unselected defaults, explicit mutually exclusive tier opt-in, inline HTTP 503 error banner + `Retry`, `"Use a different code"` focus return, `Destructive`/`Elevated` badges, `<fieldset>`/`<legend>` live counts, `>=44px` touch targets, `var(--focus-ring)`, WCAG AA `theme.css` tokens, zero inline `style={{}}`, preserved `.kb-device-activate-doc-link`, `.kb-device-activate-header-top`, and `@media (max-width: 480px)`.

## Known Out-of-Scope Follow-Ups

- `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql`: `update_oauth_device_code_state` SQL RPC lacks `AND dc.status = 'pending'` in SQL (migrations are outside `KAN-967` file scope); application layer enforces atomicity via advisory lock, re-read, `FOR UPDATE`, conditional `UPDATE`, and checked boolean return.
- Note: `changed-files-manifest.txt` and `manifest-verify.txt` are excluded from the manifest hash list itself to avoid circular self-hashing.
