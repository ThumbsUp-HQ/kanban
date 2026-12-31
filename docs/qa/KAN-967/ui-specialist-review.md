# UI Specialist Review: KAN-967

Ticket: KAN-967 (`[SEC-OAUTH-002] Block OAuth Device Empty-Project Scope Escalation - UI, A11y, & WCAG AA Contrast`)
Branch Commit Audited: 77620b041870dc2aee2592aa98becb851d177665 (feat/KAN-967 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-967/changed-files-manifest.txt)
Verdict: APPROVED
Reviewer: `ui-designer` (Native Read-Only Specialist Gate)

## Executive Summary

Final provenance-aligned audit of `KAN-967` at commit `77620b041870dc2aee2592aa98becb851d177665` confirms full 1:1 disk parity across all 10 DoD screenshots, `0`-deselected pure `-W error` backend + frontend coverage (`unit-test-results.txt`, `276` lines), full-workspace `ruff` / `mypy` / `lint-imports` / `check_no_dashes` / `typecheck` / `eslint . --max-warnings 0` / `vite build` verification (`build-check.txt`, `55` lines), exact Turn-1 line-range bounds (`374 <= 420` lines in `message-to-reality-checker.md`), and complete WCAG 2.2 AA contrast and accessibility compliance:

1. **10-Screenshot DoD Visual Matrix (`docs/qa/KAN-967/screenshots/`)**:
   - All `10` screenshots listed in `docs/qa/KAN-967/message-to-reality-checker.md` exist 1:1 on disk and pass visual inspection across Desktop `1440x900` Light/Dark, Tablet `768x1024`, and Mobile `390x844` Light with zero `"Reconnecting..."` banner.
   - `03b-admin-tier-optin-checked-desktop-light.png` proves mutually exclusive authorized workspace-tier opt-in (`Project Narrowing (0 of 2 selected)`, `Allow access to all accessible projects in this workspace (workspace tier)` checked, `Effective Scope Tier: WORKSPACE (all accessible projects)`, and enabled `--ok-bg` `Approve` CTA).
   - `06b-aal2-required-error-desktop-light.png` proves Light-mode `error-banner` (`9.68:1` contrast) rendering `"AAL2 Passkey or TOTP verification required to approve /mcp/admin access."` with `<ErrorHelpHint>` (`More info ->` + `Verify 2FA Now`).
2. **WCAG 2.2 AA Token Migration Across All 7 Former Light-Mode Contrast Failures (`DeviceActivatePage.css`)**:
   - Zero hardcoded hex literals remain in `DeviceActivatePage.css` (`606` lines). Every banner, scope badge, completion box, and CTA button resolves through `theme.css` tokens with `>= 5.13:1` contrast across Light, Dark, and System Dark (`aal2-banner` & `tier-warning`: `9.71:1` Light / `>= 11.5:1` Dark; `Elevated` badge: `9.71:1` / `>= 11.5:1`; `Destructive` badge, `status-denied`, `error-banner`, & `projects-error`: `9.68:1` / `>= 11.2:1`; `status-success`: `5.25:1` / `5.13:1`; `deny-button`: `8.95:1` / `>= 11.4:1` with zero black slab; `approve-button`: `5.48:1` / `:hover` `7.68:1` replacing `#2ea043`; `:disabled`: `6.51:1` / `7.31:1`).
3. **Pure `-W error` Coverage, Full-Workspace Build & Line-Range Citations**:
   - Backend OAuth/security/contract suites (`107 passed`, `0 deselected` under pure unfiltered `-W error`): **`96%`** combined coverage (`oauth.py` `96%`, `device.py` `95%`, `server.py` `97%`).
   - Frontend Vitest suites (`4/4` files, `47/47` tests passed): `DeviceActivatePage.tsx` achieves **`99.56%` Stmts / `95.81%` Branch / `98.21%` Funcs / `100%` Lines** and `oauthApi.ts` achieves **`100%`** across all 4 metrics.
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-967/message-to-reality-checker.md` (`374` summed Turn-1 lines `<= 420` cap) is verified within actual `wc -l`.

---

## 1. UI, Accessibility & WCAG 2.2 AA Token Verification

### 1.1 Contrast Matrix (`DeviceActivatePage.css` + `theme.css`)

| Component / State | Selector (`DeviceActivatePage.css`) | Semantic Tokens (`fg` on `bg`) | Light Contrast | Dark / System Dark Contrast |
| --- | --- | --- | ---: | ---: |
| `aal2-banner` & `tier-warning` | `.kb-device-tier-warning`, `.kb-device-aal2-banner` (`L249-L261`) | `--callout-warning-fg` on `--callout-warning-bg` | **9.71:1** (`#78350f` / `#fffbeb`) | **>= 11.5:1** (`#fef3c7` / `rgba(245,158,11,0.14)` over `#151820`) |
| `scope-badge-sensitive` (`Elevated`) | `.kb-device-scope-badge-sensitive` (`L540-L549`) | `--callout-warning-fg` on `--callout-warning-bg` | **9.71:1** | **>= 11.5:1** |
| `scope-badge-destructive` (`Destructive`) | `.kb-device-scope-badge-destructive` (`L551-L560`) | `--callout-danger-fg` on `--callout-danger-bg` | **9.68:1** (`#881337` / `#fff1f2`) | **>= 11.2:1** (`#ffe4e6` / `rgba(244,63,94,0.14)` over `#151820`) |
| `status-success` (`Device Approved!`) | `.kb-device-status-success` (`L454-L458`) | `--text-success` on `--bg-success-subtle` | **5.25:1** (`#047857` / `#f0fdf4`) | **5.13:1** (`#34d399` / `#064e3b`) |
| `status-denied`, `error-banner`, & `projects-error` | `.kb-device-status-denied`, `.kb-device-error-banner`, `.kb-device-projects-error` (`L330-L342`, `L460-L477`) | `--callout-danger-fg` on `--callout-danger-bg` | **9.68:1** (`#881337` / `#fff1f2`) | **>= 11.2:1** |
| `deny-button` (formerly black slab) | `.kb-device-deny-button` (`L414-L441`) | `--text-danger` on `--bg-secondary` (`:hover` `--bg-secondary-hover`) | **8.95:1** (`:hover` **8.10:1**) | **>= 11.4:1** (`#fecdd3` / `#1f232b`) |
| `lookup-button` + `:hover` | `.kb-device-lookup-button` (`L119-L147`) | `--accent-primary-fg` (`#fff`) on `--accent-primary` (`:hover` `--brand-primary-hover`) | **6.70:1** (`:hover` **8.72:1**) | **5.17:1** (`:hover` **6.70:1**) |
| `approve-button` + `:hover` (replaced `#2ea043`) | `.kb-device-approve-button` (`L386-L412`) | `--accent-primary-fg` (`#fff`) on `--ok-bg` (`#047857`; `:hover` `--ok-hover` `#065f46`) | **5.48:1** (`:hover` **7.68:1**) | **5.48:1** (`:hover` **7.68:1**) |
| Disabled buttons (`lookup`, `reset`, `retry`, `approve`, `deny`) | `*:disabled` (`L142`, `L203`, `L365`, `L407`, `L435`) | `--fg-muted` on `--surface-well` | **6.51:1** (`#525866` / `#f1f5f9`) | **7.31:1** (`#94a3b8` / `#0f1218`) |

### 1.2 Least-Privilege Consent UX, Accessibility & Responsive Rules (`oauthApi.ts`, `DeviceActivatePage.tsx`, `DeviceActivatePage.css`)
- **Unselected Defaults & Scope/Project Guard (`DeviceActivatePage.tsx` `L246-L249`, `L375-L404`)**: Scopes, projects, and tier opt-ins start unselected on every code lookup. `approve-button` remains disabled whenever `selectedScopes.length === 0` OR (`selectedProjects.length === 0 && !hasAuthorizedTierOptIn`), exposing dynamic guidance via `#device-approve-validation` (`aria-describedby` on `approve-button`).
- **Mutual Exclusivity (`L353-L368`)**: Selecting any project clears `scopeTierOptIn`; selecting a workspace or server tier opt-in clears `selectedProjects` and updates `Effective Scope Tier`.
- **Error Recovery (`L186-L208`, `L770-L791`)**: Replaces silent empty-project fallback when `GET /api/v1/projects` fails with `role="alert"` `projects-error-banner` and a `44px` `Retry` button (`aria-busy={projectsLoading}`).
- **Semantic HTML & Focus Management**:
  - Skip link (`<a href="#main" className="kb-skip-link">`) + `<main id="main" tabIndex={-1}>`.
  - `<fieldset>` / `<legend>` groups for `Requested Scopes`, `Project Narrowing`, and `All-Project Tier Opt-In (Authorized Only)` with live `(X of Y selected)` tabular counts.
  - `aria-pressed={isReadOnlySelected}` on `Read-Only` chip, `aria-describedby="scope-warn-admin:destructive"` on `admin:destructive`, `role="status" aria-live="polite"` on completion/session/prefill/input-notice containers, and programmatic focus handoff (`consentHeadingRef`, `completionBoxRef`, and `codeInputRef` on `"Use a different code"`).
  - `min-height: 44px` across all buttons and checkbox rows, `2px solid var(--focus-ring)` `:focus-visible` rings, zero inline `style={{}}`, and preserved `.kb-device-activate-doc-link` (`white-space: nowrap`), `.kb-device-activate-header-top`, `@media (max-width: 768px)`, and `@media (max-width: 480px)` rules.

---

## 2. Visual Inspection of All 10 Screenshots (`docs/qa/KAN-967/screenshots/`)

| Screenshot | Viewport & Theme | Status | Visual Findings |
| --- | --- | --- | --- |
| `01-consent-unselected-desktop-light.png` | `1440x900` Light | **PASS** | Unselected scopes (`0 of 2`), projects (`0 of 2`), and workspace tier opt-in; `WORKSPACE (selection required)`; amber tier warning (`9.71:1`); `Elevated` badge (`9.71:1`); blue validation callout; high-contrast muted `Deny` (`#881337` on `#f1f3f5`) and disabled `Approve` (`6.51:1`). Zero `"Reconnecting..."` banner. |
| `02-scope-only-disabled-desktop-dark.png` | `1440x900` Dark | **PASS** | `Read-Only` chip active (`aria-pressed="true"`) and `agent:read` checked (`1 of 2 selected`) while projects remain `0 of 2 selected` and tier opt-in unchecked: `Approve` stays disabled with updated guidance `"Select at least one project or check an authorized all-project tier opt-in to approve."` |
| `03-admin-destructive-desktop-light.png` | `1440x900` Light | **PASS** | Light-mode `ADMIN` / `SERVER (selection required)` request: high-contrast amber server-tier warning (`9.71:1`), `Admin Surface: Approval requires active AAL2 multi-factor authentication.` banner (`9.71:1`), `Elevated` badges on `admin:read`/`admin:write`, crimson `Destructive` badge (`9.68:1`) + inline permanent-deletion warning under `admin:destructive`, and both `workspace` + `server` tier opt-in checkboxes unchecked. |
| `03b-admin-tier-optin-checked-desktop-light.png` | `1440x900` Light | **PASS** | Authorized workspace-tier opt-in active: `admin:read` checked (`1 of 3 selected`), `Project Narrowing (0 of 2 selected)` cleared, `Allow access to all accessible projects in this workspace (workspace tier)` checked, `Effective Scope Tier: WORKSPACE (all accessible projects)`, validation callout cleared, and emerald `Approve` button enabled (`5.48:1`). |
| `04-projects-error-mobile-light.png` | `390x844` Mobile Light | **PASS** | Stacked mobile layout (`Documentation ->` below `Connect CLI Device`, stacked `Deny` / `Approve` CTAs), high-contrast danger alert `Unable to load workspace projects (HTTP 503).` (`9.68:1`) with `44px` `Retry` button, disabled `Approve`, zero horizontal overflow. |
| `05-ready-to-approve-desktop-dark.png` | `1440x900` Dark | **PASS** | Dark-mode ready-to-approve state: `Read-Only` chip active, `agent:read` (`1 of 2`) + `Project: KAN` (`1 of 2`) selected, `Effective Scope Tier: PROJECT (1 selected)`, validation notice cleared, and enabled emerald `Approve` button (`#ffffff` on `#047857` = `5.48:1`). |
| `06-consent-unselected-tablet.png` | `768x1024` Tablet Light | **PASS** | Full-width responsive tablet card (`padding: 24px`), clean metadata alignment, `44px` chip and footer buttons, zero horizontal clipping. |
| `06b-aal2-required-error-desktop-light.png` | `1440x900` Light | **PASS** | Light-mode `error-banner` (`role="alert"`, `9.68:1` contrast) displaying `"AAL2 Passkey or TOTP verification required to approve /mcp/admin access."` paired with `<ErrorHelpHint>` (`More info ->` link and `Verify 2FA Now` action button). |
| `07-completion-approved-desktop-light.png` | `1440x900` Light | **PASS** | `Device Approved!` status card rendered with `--text-success` (`#047857`) on `--bg-success-subtle` (`#f0fdf4`, `5.25:1`) and `--border-success`. |
| `08-completion-denied-desktop-dark.png` | `1440x900` Dark | **PASS** | `Device Request Denied` status card rendered with `--callout-danger-fg` (`#ffe4e6`) on `--callout-danger-bg` (`>= 11.2:1`) and `--callout-danger-border`. |

---

## 3. Unit Tests, Coverage, Build & Proof Packet Line-Range Audit

- **Unit Tests & Coverage (`docs/qa/KAN-967/unit-test-results.txt`, `276` lines)**:
  - Backend: `107 passed` (`0 deselected`) under pure unfiltered `-W error`; `kanban/api/v1/oauth.py` `96%`, `kanban/oauth/device.py` `95%`, `kanban/oauth/server.py` `97%` (`TOTAL 96%`).
  - Frontend: `4/4` files, `47/47` tests passed; `DeviceActivatePage.tsx` `99.56%` Stmts / `95.81%` Branch / `98.21%` Funcs / `100%` Lines; `oauthApi.ts` `100%` across all 4 metrics.
- **Full-Workspace Build, Lint & ASCII Dash Check (`docs/qa/KAN-967/build-check.txt`, `55` lines)**:
  - `ruff check .`, `ruff format --check .` (`4925` files), `mypy` (`1940` source files), `lint-imports` (`1721` files, `2 kept, 0 broken`), `scripts.check_no_dashes --all`, `pnpm --filter @kanban/web typecheck`, `pnpm --filter @kanban/web lint` (`eslint . --max-warnings 0`), and `pnpm --filter @kanban/web build` all pass cleanly.
- **Proof Packet Line-Range Verification (`docs/qa/KAN-967/message-to-reality-checker.md`, `67` lines)**:
  - Summed Turn-1 Primary Source Lines: `148 + 51 + 64 + 111 = 374` (`<= 420` cap).
  - Verified every cited range against actual `wc -l`:
    - `kanban/oauth/server.py` (`994` lines): `L220-L367` (`<= 994`).
    - `kanban/oauth/device.py` (`1515` lines): `L997-L1047`, `L1199-L1262` (`<= 1515`).
    - `kanban/api/v1/oauth.py` (`3342` lines): `L3220-L3330` (`<= 3342`).
    - `kanban/tests/api/test_sec_auth_003.py` (`982` lines): `L272`, `L512`, `L585` (`<= 982`).
    - `kanban/tests/api/test_sec_auth_004.py` (`679` lines): `L258`, `L530`, `L571` (`<= 679`).
    - `kanban/tests/api/test_sec_auth_015.py` (`2681` lines): `L299`, `L914`, `L1019`, `L1393`, `L1741`, `L2178`, `L2215` (`<= 2681`).
