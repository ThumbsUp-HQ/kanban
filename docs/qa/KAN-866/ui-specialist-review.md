# UI, UX & Accessibility Specialist Gate Review - KAN-866

- **Ticket:** KAN-866 (`[SEC-DECOY-01] Serve Synthetic Fake /.env to Waste Automated Scanners' Time (Default Disabled)`)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-866-f28e4873`
- **Branch:** `swarm-b-866-f28e4873`
- **Reviewed Artifacts:**
  - `kanban/web/src/features/admin/AdminDiagnosticsStudio.tsx`
  - `kanban/web/src/features/admin/AdminDiagnosticsStudio.css`
  - `kanban/web/src/features/admin/OriginSecurityPolicyPanel.tsx`
  - `kanban/web/src/features/admin/AdminDiagnosticsStudio.test.tsx`
  - `kanban/web/e2e/kan866-fake-env-decoy.spec.ts`
  - `docs/qa/KAN-866/screenshots/fake-env-decoy-default-1440x900.png`
  - `docs/qa/KAN-866/screenshots/fake-env-decoy-default-390x844.png`
  - `docs/qa/KAN-866/screenshots/fake-env-decoy-enabled-persisted-1440x900.png`
  - `docs/qa/KAN-866/screenshots/fake-env-decoy-focus-ring-1440x900.png`

---

## 1. Admin Diagnostics Security & Hardening UI Audit

- **Tab & Section Hierarchy (`AdminDiagnosticsStudio.tsx:660-668,899-978`):**
  - Renamed `tab-security` label to `Security & Hardening` (`aria-label="Security and Hardening"` on `panel-security`).
  - Added the `Scanner & Probe Defenses` subsection inside `panel-security` below `OriginSecurityPolicyPanel`, separating WebAuthn origin governance from scanner deception controls with balanced card spacing.
- **WCAG 2.1 AA Accessibility & Controls:**
  - Checkbox `id="fake-env-decoy-toggle"` (`data-testid="fake-env-decoy-toggle"`) is wrapped in `<label htmlFor="fake-env-decoy-toggle">` with visible label `Serve fake /.env to scanners` and `aria-describedby="fake-env-decoy-help"` pointing to the plain-ASCII explanation: `When enabled, unauthenticated requests to /.env return a synthetic decoy payload to waste automated scanner time. Disabled by default. No real secrets or environment variables are ever exposed.`
  - `.admin-diag-decoy-label` (`AdminDiagnosticsStudio.css:490-500`) enforces `min-height: 44px; min-width: 44px;` across desktop and mobile viewports.
  - `.admin-diag-decoy-checkbox:focus-visible` (`AdminDiagnosticsStudio.css:517-520`) applies a `2px solid var(--focus-ring, #2563eb)` outline with `2px` offset.
  - Zero inline `style` attributes and zero Unicode em/en-dashes.
- **Interactive State & Error Handling:**
  - Defaults unchecked (`false`) until fetched from `GET /api/v1/admin/system-settings` (or read-only diagnostics fallback for non-Server-Admin `WORKSPACE_ADMIN` viewers with disabled control + read-only badge).
  - Shows `Saving...` status while `PATCH /api/v1/admin/system-settings` is in flight, clears error banners when `isAal2StepUpCancelled(err)` is true, and surfaces errors with `<ErrorHelpHint>` on genuine failures.

---

## 2. Visual Screenshot Verification

1. `fake-env-decoy-default-1440x900.png`: Verified desktop layout with `Scanner & Probe Defenses` card rendered cleanly below `OriginSecurityPolicyPanel` and `#fake-env-decoy-toggle` unchecked by default.
2. `fake-env-decoy-default-390x844.png`: Verified mobile portrait layout (`390x844`) with zero horizontal overflow, legible text wrapping, and `>= 44x44px` hit target verified in Playwright.
3. `fake-env-decoy-enabled-persisted-1440x900.png`: Verified checked state persists cleanly after toggling ON and executing a full `page.reload()`.
4. `fake-env-decoy-focus-ring-1440x900.png`: Verified visible blue focus-visible ring around `#fake-env-decoy-toggle` after keyboard `Tab` navigation.

Verdict: APPROVED
