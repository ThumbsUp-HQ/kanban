# KAN-936 Verification Proof Packet (Turn 1)

Ticket: **KAN-936** (`[DESIGN-AUDIT-13a]`)
Branch: `feat/KAN-936` (from `main` `bc6f3c725`)
Scope: UI-only standardization across `QuickCreateIssueModal`, `McpAccessStudio`, and `AttachHookDialog` + unit tests + scoped CSS.

## Summary of Changes
1. **Unified Footer Order `[Cancel] [Primary]`:**
   - `QuickCreateIssueModal.tsx`: `[Cancel] [Create Work Item]` (and heading `"New Work Item in {projectKey}"`).
   - `McpAccessStudio.tsx`: `[Cancel] [Mint Key]`.
   - `AttachHookDialog.tsx`: `[Cancel] [Attach Hook]` (or `Update Hook` when editing).
2. **Unified `16x16` Inline SVG `X` Close Button (`aria-label="Close dialog"`):**
   - Replaced `.filter-chip-remove` in `QuickCreateIssueModal.tsx` (main and post-create headers) with `.quick-create-close-btn`.
   - Replaced literal `"x"` in `McpAccessStudio.tsx` Mint Key modal header with `.kb-mcp-modal-close-btn`.
   - Added missing close button `.workflow-dialog-close-btn` inside `.workflow-dialog-header` in `AttachHookDialog.tsx`.
3. **McpAccessStudio Copy Cleanup:**
   - Removed `(meatloaf-bot)` -> `'Global Cross-Workspace Bot Keys'`.
   - Simplified overprivileged key warning to plain permissions copy; moved `bits 64/128` and `mask 31` into collapsed `<AdvancedSection title="Technical details">`.
4. **Tests Updated and Extended:**
   - Updated selectors in `QuickCreateIssueModal.test.tsx`, `McpAccessStudio.test.tsx`, `McpUnifiedStudio.test.tsx`, `AttachHookDialog.test.tsx`, `kanba226A11y.test.tsx`, `wave4BranchBooster.test.tsx`, `hubsCoverageBooster.test.tsx`, and `viewRegistry.test.tsx`.
   - Added KAN-936 assertions for heading, CTA label, `[Cancel] [Primary]` button order, `16x16` inline SVG `X` close button, removed `(meatloaf-bot)`, and progressive-disclosure warning copy.

## Proof Artifacts in `docs/qa/KAN-936/`
- `git-diff.patch`: Full diff of `kanban/web/src/`.
- `primary-source-excerpts.md`: `<85`-line key code excerpts.
- `unit-test-results.txt`: 12 test files, 396 passed, coverage `98.41%` stmts / `95.11%` branch / `99.07%` funcs / `98.75%` lines, `EXIT=0`.
- `build-check.txt`: `typecheck`, `lint`, `build`, `check_no_dashes --all`, all `EXIT=0`.
- `api-specialist-review.md`: `N/A - UI-Only Ticket`.
- `screenshots/`: 6 desktop `1440x900` Light/Dark PNGs (WebSocket/SSE stubbed to OPEN; 0 `"Reconnecting..."` toasts):
  - `quick-create-light.png`, `quick-create-dark.png`
  - `mcp-mint-light.png`, `mcp-mint-dark.png`
  - `attach-hook-light.png`, `attach-hook-dark.png`
- `ui-specialist-review.md`: Recorded separately during UI specialist gate review.

## Turn-1 Primary Source Files
- `kanban/web/src/features/views/QuickCreateIssueModal.tsx`
- `kanban/web/src/features/views/filterBulk.css`
- `kanban/web/src/features/settings/McpAccessStudio.tsx`
- `kanban/web/src/features/settings/McpAccessStudio.css`
- `kanban/web/src/features/workflows/AttachHookDialog.tsx`
- `kanban/web/src/features/workflows/AttachHookDialog.css`
- `kanban/web/src/features/views/QuickCreateIssueModal.test.tsx`
- `kanban/web/src/features/settings/__tests__/McpUnifiedStudio.test.tsx`
- `kanban/web/src/features/settings/__tests__/McpAccessStudio.test.tsx`
- `kanban/web/src/features/workflows/__tests__/AttachHookDialog.test.tsx`
- `kanban/web/src/features/a11y/kanba226A11y.test.tsx`
- `kanban/web/src/features/views/wave4BranchBooster.test.tsx`
- `kanban/web/src/features/views/hubsCoverageBooster.test.tsx`
- `kanban/web/src/features/views/viewRegistry.test.tsx`

## Honest Disclosure / Minor Pre-Existing Observation
- In `mcp-mint-light.png` / `mcp-mint-dark.png` at `1440x900`, the pre-existing sticky `.kb-mcp-form-actions` footer overlaps the collapsed `<AdvancedSection>` summary line when scrolled to the top because the Mint Key modal body exceeds viewport height. No functional or KAN-936 requirement is broken; noted transparently for future layout polish.
