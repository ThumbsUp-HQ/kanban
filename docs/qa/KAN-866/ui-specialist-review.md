# UI, UX & Accessibility Specialist Gate Review - KAN-866

- **Ticket:** `KAN-866` (`[SEC-DECOY-01]`)
- **Reviewed Commit:** `2b0ed8172464f04b744bce35b3218ad7efae699a`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Reviewed Artifacts:**
  - `kanban/web/src/features/admin/AdminDiagnosticsStudio.tsx`
  - `kanban/web/src/features/admin/AdminDiagnosticsStudio.css`
  - `kanban/web/src/features/admin/AdminDiagnosticsStudio.test.tsx`
  - `kanban/web/src/features/admin/OriginSecurityPolicyPanel.tsx`
  - `docs/qa/KAN-866/unit-test-results.txt`
  - `docs/qa/KAN-866/build-check.txt`
  - `docs/qa/KAN-866/screenshots/fake-env-decoy-default-1440x900.png`
  - `docs/qa/KAN-866/screenshots/fake-env-decoy-default-390x844.png`
  - `docs/qa/KAN-866/screenshots/fake-env-decoy-enabled-persisted-1440x900.png`
  - `docs/qa/KAN-866/screenshots/fake-env-decoy-focus-ring-1440x900.png`

---

## 1. Information Architecture, Tab Naming & Copy Clarity

- **Unified `Security & Hardening` Tab (`AdminDiagnosticsStudio.tsx:680-688, 924-1010`):**
  - `data-testid="tab-security"` is cleanly titled `Security & Hardening`, and `<section className="admin-diag-panel" data-testid="panel-security" aria-label="Security and Hardening">` pairs `<OriginSecurityPolicyPanel />` with the new `<div className="admin-diag-decoy-section" data-testid="scanner-probe-defenses-section">` card.
- **Plain-Language Security Posture & Zero Unicode Dashes:**
  - Heading `Scanner & Probe Defenses`, checkbox label `Serve fake /.env to scanners`, and helper paragraph `id="fake-env-decoy-help"` (`"When enabled, unauthenticated requests to /.env return a synthetic decoy payload to waste automated scanner time. Disabled by default. No real secrets or environment variables are ever exposed."`) clearly communicate the default-disabled (`404`) posture and synthetic-only guarantee using plain ASCII punctuation with zero em-dashes or en-dashes.

---

## 2. Accessibility, Touch Targets, CSP & AAL2 Step-Up Ergonomics

- **Programmatic ARIA Binding (`AdminDiagnosticsStudio.tsx:978-1007`):**
  - `<label htmlFor="fake-env-decoy-toggle" className="admin-diag-decoy-label">` wraps `<input id="fake-env-decoy-toggle" type="checkbox" className="admin-diag-decoy-checkbox" data-testid="fake-env-decoy-toggle" aria-describedby="fake-env-decoy-help" ... />`, linking both the accessible label and descriptive helper text for assistive technologies.
- **Coarse-Pointer / Mobile `>= 44x44px` Hit Target & `:focus-visible` Ring (`AdminDiagnosticsStudio.css:484-511`):**
  - `.admin-diag-decoy-label` enforces `min-height: 44px; min-width: 44px;` around the `20x20px` checkbox (`accent-color: var(--accent-primary, #1d4ed8)`), satisfying WCAG 2.5.5 touch ergonomics on narrow viewports.
  - `.admin-diag-decoy-checkbox:focus-visible` applies `outline: 2px solid var(--focus-ring, #2563eb); outline-offset: 2px;`, providing a crisp keyboard focus indicator.
- **Saving State, Read-Only RBAC & AAL2 Step-Up Cancellation (`AdminDiagnosticsStudio.tsx:332-366, 944-1002`):**
  - Disables `#fake-env-decoy-toggle` while saving (`disabled={!isServerAdmin || fakeEnvDecoySaving}`), announces `Saving...` via `role="status"` (`data-testid="fake-env-decoy-saving"`), renders post-save `role="status"` confirmation (`data-testid="fake-env-decoy-status"`), and displays `Read-Only (Server Admin required)` (`data-testid="fake-env-decoy-readonly-badge"`) for workspace-only administrators.
  - Calling `isAal2StepUpCancelled(err)` on both `GET` and `PATCH /api/v1/admin/system-settings` ensures dismissing the WebSudo step-up prompt leaves the checkbox in its prior persisted state without flashing a false error banner.
- **Strict CSP Compliance:** Zero inline `style={{...}}` or `[style]` attributes appear anywhere in `AdminDiagnosticsStudio.tsx` or `OriginSecurityPolicyPanel.tsx`; all rules use semantic CSS custom properties in `AdminDiagnosticsStudio.css`.

---

## 3. Visual Inspection of Playwright Screenshots (`docs/qa/KAN-866/screenshots/`)

1. **`fake-env-decoy-default-1440x900.png` (Desktop `1440x900`, Default Unchecked State):**
   - Verified `Scanner & Probe Defenses` card rendered cleanly beneath `WebAuthn Multi-Origin & Passkey rpId Policy` with balanced card borders, recessed `--bg-canvas` control container, unchecked `Serve fake /.env to scanners` checkbox (`false` default), and high-contrast helper copy.
2. **`fake-env-decoy-default-390x844.png` (Mobile `390x844`, Responsive Layout):**
   - Verified narrow mobile viewport (`390x844`). `Scanner & Probe Defenses` stacks cleanly within the viewport with zero horizontal overflow (`scrollWidth <= innerWidth`), generous `>= 44px` tap target height on the checkbox/label row, and clean multi-line wrapping on the helper text.
3. **`fake-env-decoy-enabled-persisted-1440x900.png` (Desktop `1440x900`, Enabled & Persisted After Reload):**
   - Verified post-reload persistence: `#fake-env-decoy-toggle` renders checked (`true`) with crisp primary-blue fill and white checkmark after a full page reload.
4. **`fake-env-decoy-focus-ring-1440x900.png` (Desktop `1440x900`, Keyboard `Tab` Focus State):**
   - Verified keyboard navigation state: `#fake-env-decoy-toggle` displays a distinct `2px solid #2563eb` `:focus-visible` ring separated by a `2px` offset around the checkbox control.

---

## 4. Automated Test, Migration & Build Verification

- **Backend & Migration Tests (`unit-test-results.txt`):** `10 passed` in migration/ORM parity tests (`p6_68_fake_env_decoy_settings` single head), `50 passed` in backend security/API/static suites (`96%` coverage on `kanban/ops/fake_env_decoy.py`, `97%` coverage on `kanban/api/v1/admin/system_settings.py`).
- **Frontend Unit & E2E Tests (`unit-test-results.txt`):** Vitest `33 passed` (`AdminDiagnosticsStudio.test.tsx` `25/25`, `OriginSecurityPolicyPanel.test.tsx` `8/8`); Playwright `e2e/kan866-fake-env-decoy.spec.ts` `1 passed`.
- **Static & Build Gates (`build-check.txt`):** `check-migrations --static-only` (`135` migrations valid), `ruff check`, `ruff format --check`, `mypy`, `lint-imports` (`2 kept, 0 broken`), `check_no_dashes`, `check_docs_taxonomy`, `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` all exited `0`.

Verdict: APPROVED
