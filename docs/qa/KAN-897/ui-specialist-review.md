# KAN-897 UI, Accessibility, Security & Visual Specialist Gate Review

- **Reviewer:** `ui-designer` (Native Read-Only Specialist Subagent)
- **Ticket:** `KAN-897` - `[KB-ONBOARD-4L-03] Wire 4-Level Configurator into Setup Step 4, AgentQuickSetupCard & Workspace Home Active-Level Strip`
- **Commit Audited:** `3fa2f372aa164e9535b17a1fa059407cca0d8ad7` (Round 2 Post-Remediation; Round 1 audited `a8d33a1c4bbe417ef0d8bd56556070c972469896`)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-897-5183ad66`
- **Review Scope:**
  - Setup Step 4 onboarding integration: `kanban/web/src/features/auth/SetupClaimPage.tsx`, `kanban/web/src/features/auth/auth.css`, `kanban/web/src/features/settings/AgentOnboardingPromptCard.css`
  - Quick setup card reconfigure hint: `kanban/web/src/components/onboarding/AgentQuickSetupCard.tsx`, `kanban/web/src/components/onboarding/AgentQuickSetupCard.css`
  - Workspace Home active-level strip: `kanban/web/src/app/routes.tsx`, `kanban/web/src/app/AppShell.css`
  - Verification artifacts & visual proof: `docs/qa/KAN-897/unit-test-results.txt`, `docs/qa/KAN-897/build-check.txt`, `docs/qa/KAN-897/message-to-reality-checker.md`, `docs/qa/KAN-897/changed-files-manifest.txt`, `docs/qa/KAN-897/git-diff.patch`, and all 6 Playwright PNG captures under `docs/qa/KAN-897/screenshots/`

---

## 1. Round-1 Findings & Round-2 Remediation Verification

1. **Dark-Mode & Mobile Card Surface Contrast (`AgentOnboardingPromptCard.css:657-715`) - RESOLVED:**
   - Round 1 flagged light-gray button backgrounds on `.kb-level-card`, `.kb-advanced-summary`, and `.field-help-hint` in `setup-step4-desktop-dark.png` and `setup-step4-mobile.png`.
   - Round 2 syncs the `KAN-896` dark-mode parity rules and adds explicit `[data-theme="dark"] .kb-level-card` and `@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) .kb-level-card }` surface declarations (`background: var(--surface-overlay, #1e232e); color: var(--fg-primary, #f9fafb);`), `.kb-level-card--selected` (`background: rgba(37, 99, 235, 0.22);`), and `#60a5fa` `.kb-token-meter--1..4` active bars across both explicit and system dark themes.
   - Re-captured screenshots confirm `#1e232e` (`rgb(30, 35, 46)`) unselected cards with `#f9fafb` (`rgb(249, 250, 251)`) titles (`13.8:1` contrast) in dark mode and `#ffffff` cards with `#111827` titles (`17.7:1` contrast) on both desktop and mobile light mode.
2. **`.auth-panel` Cascade Collision Over `adminAuth.css` (`auth.css:17-31`) - RESOLVED:**
   - Round 1 flagged that `adminAuth.css`'s unscoped `.auth-panel { width: 90%; max-width: 480px; }` overrode `auth.css`'s `.auth-panel`, shrinking Setup Steps 1-3 below `560px` and squeezing Setup Step 4 to `width: 90%` on mobile.
   - Round 2 scopes `.auth-container > .auth-panel { width: 100%; max-width: 560px; }` (`auth.css:17-26`) and `.auth-container > .auth-panel.auth-panel--onboarding-levels { width: 100%; max-width: 960px; }` (`auth.css:28-31`) at higher specificity `(0,2,0)` / `(0,3,0)`, preserving `560px` on Steps 1-3, `960px` on desktop Step 4, and full `100%` (`358px` inside `16px` left/right container padding) on `390x844` mobile.
3. **Complete Light + Dark + Mobile Visual Proof Set (`docs/qa/KAN-897/screenshots/`) - RESOLVED:**
   - Re-captured `setup-step4-desktop-dark.png`, `setup-step4-desktop-light.png`, `setup-step4-mobile.png`, `workspace-home-strip-desktop.png`, `workspace-home-strip-mobile.png`, and added `workspace-home-strip-desktop-dark.png` (`1440x900` dark theme).

---

## 2. Visual & Accessibility Inspection of All 6 Playwright Screenshots

1. **`setup-step4-desktop-light.png` (`1440x900`, Light Theme) - PASS:**
   - Header displays `STEP 4 OF 4` pill (`#64748b` on `#ffffff`, `4.76:1`). `.auth-panel--onboarding-levels` widens cleanly to `960px` with a balanced 4-column card grid (`Level 1`..`Level 4`), selected `Level 3: Planned Multi-Agent Waves` (`#eff6ff` fill, `2px` `#1d4ed8` border, `#111827` title `15.9:1`), interactive `Compare Levels` table, collapsed `> Customize Level & Individual Switches` disclosure, emerald `<Callout variant="tip">` reconfigure hint (`#064e3b` on `#ecfdf5`, `9.2:1`), monospace prompt preview, and side-by-side `Save Level & Continue to Workspace` (`#1d4ed8` fill, `#ffffff` text `6.70:1`) + `Skip for now (Start in Level 1 Manual)` (`#ffffff` fill, `#0f172a` text `19.2:1`) CTAs.
2. **`setup-step4-desktop-dark.png` (`1440x900`, Dark Theme) - PASS:**
   - Unselected `.kb-level-card` buttons render in `#1e232e` (`var(--surface-overlay)`) with `#f9fafb` titles (`13.8:1`) and `#9ca3af` descriptions (`5.8:1`). Selected `Level 3` renders in `rgba(37, 99, 235, 0.22)` over `#151820` (`~12.6:1` title contrast) with `#2563eb` active badge (`#ffffff` text `5.17:1`) and `#60a5fa` `.kb-token-meter--3` bars (`~4.9:1` non-text contrast, exceeding WCAG 2.2 AA `3.0:1`).
   - `.field-help-hint` (`?`), `.kb-advanced-summary` (`> Customize Level & Individual Switches`), the comparison table (`Level 3` active column `#60a5fa` header `6.5:1`), the dark emerald tip callout (`#d1fae5` on `rgba(16, 185, 129, 0.14)`, `>= 9.5:1`), and both bottom CTAs render with crisp dark surfaces and WCAG 2.2 AA contrast throughout.
3. **`setup-step4-mobile.png` (`390x844`, Mobile Light Theme) - PASS:**
   - `.auth-panel--onboarding-levels` fills `100%` of the `358px` inner viewport width (`0` horizontal overflow), stacks all 4 `.kb-level-card` radio cards in `#ffffff` / `#eff6ff` single-column layout, collapses the matrix behind the `Compare Levels (1-4)` button (`>= 44px` height), and stacks full-width `Save Level & Continue to Workspace` and `Skip for now (Start in Level 1 Manual)` buttons (`min-height: 44px`).
4. **`workspace-home-strip-desktop.png` (`1440x900`, Light Theme) - PASS:**
   - Dismissible `.kb-workspace-onboarding-strip` (`role="region" aria-label="Agent Automation Level"`) sits cleanly between `.kb-workspace-home-header` and `.kb-workspace-projects-grid`, displaying the `Level 3: Planned Multi-Agent Waves` pill (`#1d4ed8` text `>= 5.8:1`), plain-ASCII `llms.txt` reconfigure hint (`#4b5563` on `#ffffff`, `7.5:1`), `Configure Automation Level ->` link (`#1d4ed8`, `6.70:1`), and `Dismiss` button.
5. **`workspace-home-strip-desktop-dark.png` (`1440x900`, Dark Theme) - PASS:**
   - `.kb-workspace-onboarding-strip` renders on `#151820` (`var(--surface-card)`) with `#2d333f` border, `Level 3: Planned Multi-Agent Waves` pill (`#60a5fa` text on `rgba(59, 130, 246, 0.16)`, `~5.7:1`), `#9ca3af` reconfigure hint (`~6.2:1`), `#60a5fa` `Configure Automation Level ->` link (`~6.5:1`), and `#1e232e` `Dismiss` button.
6. **`workspace-home-strip-mobile.png` (`390x844`, Mobile Light Theme) - PASS:**
   - Clean vertical stacking at `<= 640px` (`AppShell.css:302-312`) with full-width info row, `>= 44x44px` touch targets on `Configure Automation Level ->` and `Dismiss` (`AppShell.css:314-320`), and zero horizontal viewport overflow.

---

## 3. Component, Security, CSP & Test Suite Audit

1. **Setup Step 4 & Volatile State Sanitization (`SetupClaimPage.tsx:78-127`, `412-490`, `505-525`, `937-986`):**
   - `handleAdvanceToOnboardingStep()` (`L413-417`) clears `setRecoveryCodes([])` immediately on the Step 3 -> Step 4 transition so plaintext recovery codes are purged from React memory before onboarding configuration begins.
   - `AgentOnboardingPromptCard` mounts with `projectKey={projectKey.trim().toUpperCase()} hideSaveButton compact onConfigChange={handleOnboardingConfigChange}` (`L957-962`), and both `Save Level & Continue to Workspace` and `Skip for now (Start in Level 1 Manual)` wrap `updateUserPreferences(...)` in `try / catch / finally` so setup navigation to `/` can never deadlock.
2. **`AgentQuickSetupCard` Reconfigure Guidance (`AgentQuickSetupCard.tsx:232-238`, `AgentQuickSetupCard.css:131-141`, `178-210`):**
   - Renders `data-testid="agent-quick-setup-reconfigure-hint"` with plain-ASCII `llms.txt` Levels 1-4 reconfigure instructions, preserves `agent-quick-setup-copy-btn` / `agent-quick-setup-copied-status`, enforces `44px` coarse/mobile button tap targets, and mirrors `[data-theme="dark"]` + `@media (prefers-color-scheme: dark)` styles.
3. **`WorkspaceHomeView` Query Guard & Persistence (`routes.tsx:690-760`, `854-886`, `AppShell.css:225-320`):**
   - `WorkspaceHomeView` inspects `useContext(QueryClientContext)` before delegating to `WorkspaceHomeWithQuery`, preserving standalone unit test mounts without a `QueryClientProvider`.
   - `localStorage` access for `kb_workspace_onboarding_strip_dismissed` is wrapped in `try / catch`, `Configure Automation Level ->` links to `/projects/${encodeURIComponent(primaryKey)}/settings?tab=ai-agents` (or `/settings/profile` fallback), and `:focus-visible` rings + `44x44px` touch targets are enforced.
4. **CSP, Typography & Automated Checks:**
   - Zero inline `style={{...}}` attributes across all modified TSX components.
   - Zero Unicode em-dashes (`U+2014`) or en-dashes (`U+2013`) across source and QA proof files.
   - `docs/qa/KAN-897/unit-test-results.txt`: `6/6` test files, `151/151` Vitest assertions passing (`AgentQuickSetupCard.test.tsx`, `AgentOnboardingPromptCard.test.tsx`, `SetupClaimPage.test.tsx`, `routes.test.tsx`, `routesEdgeCoverage.test.tsx`, `routesDeepCoverage.test.tsx`).
   - `docs/qa/KAN-897/build-check.txt`: `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` all exit `0` with zero warnings.
   - `docs/qa/KAN-897/message-to-reality-checker.md`: concise 34-line Turn-1 forensic index (`< 100`-line slices) referencing all source files and 6 screenshots.

Verdict: APPROVED
