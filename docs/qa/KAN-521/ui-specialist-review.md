# UI Specialist Gate Review - KAN-521

**Ticket:** `KAN-521` - `[UX-SIMPLIFY][ADMIN-OPS-MCP] Low Contrast Text on Dark Theme "Copy Agent Skill Prompt" Button`
**Reviewer Role:** UI Designer (`.agents/agents/ui-designer.md`)
**Review Mode:** Read-Only CSS, Accessibility, and Visual Evidence Audit

## 1. Artifacts Inspected

- `kanban/web/src/features/settings/AgentOnboardingPromptCard.css` (lines 124-136, 190-233, 247-261)
- `kanban/web/src/features/settings/McpAccessStudio.css` (lines 753-797)
- `kanban/web/src/features/settings/__tests__/AgentOnboardingPromptCard.test.tsx` (lines 501-598)
- `kanban/web/src/styles/theme.css` (Light, `[data-theme="dark"]`, and `prefers-color-scheme: dark` token definitions)
- `docs/qa/KAN-521/git-diff.patch`
- `docs/qa/KAN-521/unit-test-results.txt`
- `docs/qa/KAN-521/build-check.txt`
- All 12 screenshots under `docs/qa/KAN-521/screenshots/`:
  - `desktop-light-1440x900.png`
  - `desktop-dark-1440x900.png`
  - `tablet-768x1024.png`
  - `tablet-dark-768x1024.png`
  - `mobile-390x844.png`
  - `mobile-dark-390x844.png`
  - `mcp-access-desktop-light-1440x900.png`
  - `mcp-access-desktop-dark-1440x900.png`
  - `mcp-access-tablet-768x1024.png`
  - `mcp-access-tablet-dark-768x1024.png`
  - `mcp-access-mobile-390x844.png`
  - `mcp-access-mobile-dark-390x844.png`

## 2. CSS & Design Token Audit

- **`kanban/web/src/features/settings/McpAccessStudio.css` (lines 753-797):**
  - `.kb-mcp-copy-prompt-btn` Light mode default: `color: var(--badge-fg, #2563eb)` on `background: var(--bg-surface-raised, #ffffff)` with `1px solid var(--border-subtle, #e5e7eb)` (**5.17:1** contrast ratio, exceeding WCAG AA 4.5:1).
  - `.kb-mcp-copy-prompt-btn:hover:not(:disabled)`: shifts to `background: var(--bg-hover, #f1f3f5)`, `border-color: var(--badge-fg, #2563eb)`, `color: var(--badge-fg, #2563eb)` (**4.66:1** Light contrast; in Dark mode `--badge-fg` resolves to `#93c5fd` on `--bg-hover` `#262b35`, providing **7.86:1** contrast).
  - `.kb-mcp-copy-prompt-btn:focus-visible`: renders `2px solid var(--focus-ring, #2563eb)` with `outline-offset: 2px`.
  - `[data-theme="dark"] .kb-mcp-copy-prompt-btn` (lines 777-781) and `@media (prefers-color-scheme: dark)` `:root:not([data-theme="light"]) .kb-mcp-copy-prompt-btn` (lines 783-789): explicitly set `color: var(--kb-color-primary-light, #60a5fa)`, `background: var(--bg-surface-raised, #1f232b)`, and `border-color: var(--border-subtle, #2d333f)` (**6.19:1** contrast ratio for `#60a5fa` on `#1f232b`, replacing the failing `2.75:1` `rgb(37, 99, 235)` on `rgb(38, 43, 53)`).
  - `@media (max-width: 640px)` (lines 791-797): stacks `.kb-mcp-llms-callout` vertically (`flex-direction: column; align-items: flex-start; gap: 12px;`).
- **`kanban/web/src/features/settings/AgentOnboardingPromptCard.css` (lines 124-136 & 206-233):**
  - Lines 124-136 implement matching `[data-theme="dark"] .kb-mcp-copy-prompt-btn` and `@media (prefers-color-scheme: dark)` rules using `var(--kb-color-primary-light, #60a5fa)`, `var(--bg-surface-raised, #1f232b)`, and `var(--border-subtle, #2d333f)`.
  - `.kb-agent-onboarding-btn-secondary` (lines 206-233) uses `var(--fg-primary, #374151)` on `var(--bg-surface-raised, #ffffff)` in Light mode (**17.74:1** against `#111827`) and `var(--badge-fg, #93c5fd)` on `var(--bg-surface-raised, #1f232b)` in Dark mode (**8.73:1**), with `:focus-visible` `2px solid var(--focus-ring, #2563eb)` and `outline-offset: 2px`.
  - `.kb-agent-onboarding-btn-primary` (lines 190-204) uses `var(--accent-primary, #1d4ed8)` with `var(--accent-primary-fg, #ffffff)` (**6.70:1** Light, **5.17:1** Dark) and hover `var(--brand-primary-hover, #1e40af)` without opacity reduction.

## 3. Visual & Responsive Evidence Inspection (12 Screenshots)

- **MCP Access Studio (`mcp-access-desktop-light-1440x900.png`, `mcp-access-desktop-dark-1440x900.png`, `mcp-access-tablet-768x1024.png`, `mcp-access-tablet-dark-768x1024.png`, `mcp-access-mobile-390x844.png`, `mcp-access-mobile-dark-390x844.png`):**
  - In all 3 Dark theme captures (`1440x900`, `768x1024`, `390x844`), the `Copy Agent Skill Prompt` button inside `.kb-mcp-llms-callout` renders bright, crisp blue text (`#60a5fa` / `#93c5fd`) against the dark `#1f232b` button fill with a clearly defined border and high visual contrast.
  - In all 3 Light theme captures, the button renders crisp `#2563eb` text on `#ffffff` with clean border separation.
  - Responsive layout scales cleanly across breakpoints: horizontal alignment on `1440x900` and `768x1024`, and clean vertical stacking inside `.kb-mcp-llms-callout` at `390x844` with zero horizontal overflow, text clipping, or toast/error overlay interference.
- **Agent Onboarding Prompt Card (`desktop-light-1440x900.png`, `desktop-dark-1440x900.png`, `tablet-768x1024.png`, `tablet-dark-768x1024.png`, `mobile-390x844.png`, `mobile-dark-390x844.png`):**
  - Both `Copy Agent Onboarding Prompt` (primary) and `Save Preferences` (secondary) render with high contrast, crisp typography, balanced padding, and clean vertical button wrapping on `390x844` mobile in both Light and Dark themes.

## 4. Test & Build Verification

- **`kanban/web/src/features/settings/__tests__/AgentOnboardingPromptCard.test.tsx`:**
  - Includes Light and Dark theme rendering/copy tests (`KAN-521`), CSS contrast token assertions verifying no `#2563eb` / `rgb(37, 99, 235)` regressions under `[data-theme="dark"]`, zero em/en-dashes, and explicit assertions verifying `[data-theme="dark"] .kb-mcp-copy-prompt-btn` and `@media (prefers-color-scheme: dark)` in both `AgentOnboardingPromptCard.css` and `McpAccessStudio.css`.
- **`docs/qa/KAN-521/unit-test-results.txt`:**
  - `AgentOnboardingPromptCard.test.tsx`: `22 passed` (Exit Code: `0`).
  - Combined `AgentOnboardingPromptCard.test.tsx` + `McpAccessStudio.test.tsx`: `79/79 passed` (Combined Exit Code: `0`).
- **`docs/qa/KAN-521/build-check.txt`:**
  - `pnpm tsc --noEmit`, `pnpm run lint` (`eslint . --max-warnings 0`), `pnpm run build` (`tsc -b && vite build`, 767 modules), and `uv run python -m scripts.check_no_dashes --all` all exited with code `0`.

Verdict: APPROVED
