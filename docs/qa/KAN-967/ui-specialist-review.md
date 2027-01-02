# UI/UX Specialist Review: KAN-967 (SEC-OAUTH-002)

Reviewed Code Commit: b81763362 (Note: the immediately following chore(qa) commit modifies ONLY docs/qa/* proof files and zero production/test files; verified via git diff --stat b81763362..HEAD -- ':!docs/qa/' being empty.)
Scope: `kanban/web/src/features/oauth/oauthApi.ts`, `kanban/web/src/features/oauth/DeviceActivatePage.tsx`, `kanban/web/src/features/oauth/DeviceActivatePage.css`, and frontend unit/accessibility tests.

## 1. Security-First Consent Ergonomics & State Machine (`DeviceActivatePage.tsx`, `oauthApi.ts`)
- Scopes, projects, and all-project tier opt-ins start **unselected by default** (fail-closed zero-trust posture).
- `approve-button` stays disabled until at least one scope AND either at least one project OR an authorized mutually exclusive tier opt-in (`workspace` / `server`) is selected.
- Inline validation message (`aria-describedby`) explicitly explains why `Approve` is disabled (`Select at least one scope and one project (or an authorized tier opt-in) to approve.` and `Select at least one project or check an authorized all-project tier opt-in to approve.`).
- Effective scope tier (`WORKSPACE (selection required)`, `SERVER (selection required)`, `WORKSPACE (all accessible projects)`, `PROJECT (1 selected)`) and formatted expiration timestamp (`Code Expires:`) are displayed cleanly with warning callouts for workspace/server tiers and AAL2 step-up requirements.
- Replaces silent `[]` fallback on `/api/v1/projects` failure with an inline HTTP error banner (`Unable to load workspace projects (HTTP 503).`) and functional `Retry` button.
- Provides a `"Use a different code"` reset action returning focus cleanly to `#user-code-input`.

## 2. Accessibility, Contrast & Responsive Layout (`DeviceActivatePage.css`)
- Uses `theme.css` WCAG AA design tokens across both Light and Dark themes (zero hardcoded dark-only hexes, zero inline `style={{}}`).
- `<fieldset>` / `<legend>` groups expose live selected counts (`Requested Scopes (0 of 2 selected)`, `Project Narrowing (0 of 2 selected)`).
- `Destructive` badge and explicit warning copy appear for `admin:destructive`; `Elevated` badge appears for sensitive scopes; `Read-Only` quick chip exposes `aria-pressed`.
- Primary action buttons (`Deny`, `Approve`, `Retry`) meet `>=44px` touch-target height with clear `:disabled` and `:focus-visible` (`var(--focus-ring)`) affordances.
- Preserves `.kb-device-activate-doc-link` (`white-space: nowrap`), `.kb-device-activate-header-top`, tablet (`768px`) layout, and mobile (`@media (max-width: 480px)`) stacked actions.

## 3. Visual Inspection of All 10 Screenshots (`docs/qa/KAN-967/screenshots/`)
All 10 PNGs visually inspected via `read_file`. Every capture shows **zero offline/reconnecting banners**, **zero horizontal overflow**, and crisp Light/Dark WCAG AA contrast:

| State # | File | Dimensions (px) | Viewport / Theme | Result |
| :--- | :--- | :--- | :--- | :--- |
| 1 (0/0 disabled, desktop) | `01-consent-unselected-desktop-light.png` | `1440 x 1443` | Desktop / Light | PASS |
| 1 (0/0 disabled, tablet) | `06-consent-unselected-tablet.png` | `768 x 1361` | Tablet / Light | PASS |
| 2 (scope-only, 0-project disabled) | `02-scope-only-disabled-desktop-dark.png` | `1440 x 1443` | Desktop / Dark | PASS |
| 3 (admin destructive warning) | `03-admin-destructive-desktop-light.png` | `1440 x 1678` | Desktop / Light | PASS |
| 3b / 4 (opt-in checked, enabled) | `03b-admin-tier-optin-checked-desktop-light.png` | `1440 x 1547` | Desktop / Light | PASS |
| 5 (projects fetch error + Retry) | `04-projects-error-mobile-light.png` | `390 x 1649` | Mobile / Light | PASS |
| 3 / valid enabled (project selected) | `05-ready-to-approve-desktop-dark.png` | `1440 x 1364` | Desktop / Dark | PASS |
| 6 (AAL2_REQUIRED error + Verify 2FA) | `06b-aal2-required-error-desktop-light.png` | `1440 x 1651` | Desktop / Light | PASS |
| 6 (completion approved) | `07-completion-approved-desktop-light.png` | `1440 x 900` | Desktop / Light | PASS |
| 6 (completion denied) | `08-completion-denied-desktop-dark.png` | `1440 x 900` | Desktop / Dark | PASS |

## 4. Test & Coverage Verification
- Vitest v8 unedited output saved in `docs/qa/KAN-967/unit-test-results.txt` (summary in `docs/qa/KAN-967/unit-test-summary.md`).
- `4` test files, `50 passed (50)`, `VITEST_EXIT=0`:
  - `All files`: `99.6%` Stmts | `96.13%` Branch | `98.41%` Funcs | `100%` Lines
  - `DeviceActivatePage.tsx`: `99.56%` Stmts | `95.81%` Branch | `98.21%` Funcs | `100%` Lines
  - `oauthApi.ts`: `100%` Stmts | `100%` Branch | `100%` Funcs | `100%` Lines
- Build checks (`tsc --noEmit`, `eslint --max-warnings 0`, `vite build`): all `EXIT=0` in `docs/qa/KAN-967/build-check.txt`.

Verdict: APPROVED
