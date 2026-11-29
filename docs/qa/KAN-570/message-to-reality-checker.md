# Message to Reality Checker - KAN-570

## Ticket
- `KAN-570`: `[KB-TOPBAR-REARRANGE-SEARCH-SHIELD-DOCS] Rearrange Topbar (Breadcrumb + Layout Tabs | Distinct OS-Hotkey System Search + Bell + Me-Menu), Move 🛡️ Shield to Workspace Tree & 📖 Docs Center to Me-Menu`

## Implemented Changes
1. **Topbar Left-to-Right DOM & Visual Reorganization (`Topbar.tsx`, `Topbar.css`)**:
   - Restructured `<header className="kb-topbar topbar">` in strict DOM = visual order (zero CSS `order` hacks):
     1. `.kb-topbar-left` (`flex: 0 1 auto; min-width: 0;`): mobile hamburger (`<= 1279px`) + `<Breadcrumb />`.
     2. `.kb-topbar-views` (`flex: 0 0 auto;`): `{isIssuesRoute && <LayoutSwitcher />}` immediately following the Project/Work Items heading.
     3. `.kb-topbar-spacer` (`flex: 1 1 0%; min-width: 8px;`, `aria-hidden="true"`).
     4. `.kb-topbar-right` (`flex: 0 0 auto;`): conditional runtime alert pills (`HeaderPills`) -> `.kb-topbar-search` (System Search pill) -> `<NotificationsBell />` -> `.kb-avatar-wrapper` (Me-Menu).
   - Verified zero horizontal overflow (`scrollWidth <= innerWidth`) across `1440x900`, `1024x768`, `768x1024`, and `390x844`, and `>= 44x44px` coarse/mobile hit target on `.kb-search-trigger` and `.kb-avatar-button`.
   - Zero inline `style` attributes; all tokens verified against `theme.css` / `tokens.css` via `cssTokensAudit.test.ts`.
2. **Host-OS Shortcut Detection & Distinct System Search Capsule (`shortcuts.ts`, `ShortcutsCheatSheetModal.tsx`, `Topbar.tsx`, `Topbar.css`)**:
   - Exported `isApplePlatform(nav?)` and `getModKeyLabel(nav?)` in `shortcuts.ts`, checking `userAgentData?.platform ?? platform ?? userAgent` (returning `Cmd+K` on macOS/iOS and `Ctrl+K` on Linux, Windows, ChromeOS, Android, and SSR).
   - Reused `isApplePlatform()` in `matchesCombo()` and `getModKeyLabel()` in `ShortcutsCheatSheetModal.tsx` and `Topbar.tsx`.
   - Restyled `.kb-search-trigger` as a recessed `32px`-tall capsule pill (`border-radius: 9999px`) with `var(--bg-secondary)` surface, `var(--border-strong)` border, `System Search` label, elevated `<kbd className="kb-search-kbd">` chip, `aria-label="System Search (<Ctrl+K|Cmd+K>)"`, and `aria-keyshortcuts="Control+K Meta+K"`.
3. **Move `🛡️` Shield from Topbar to Sidebar `Workspace` Tree (`HeaderPills.tsx`, `Sidebar.tsx`, `Sidebar.css`, `AppShell.tsx`)**:
   - Removed the `🛡️` Access pill and `/api/v1/objects/*/access` query from `HeaderPills.tsx`, returning `null` when neither standalone ephemeral warning nor air-gap alert is active.
   - Passed `projectId` into `Sidebar.tsx` from `AppShell.tsx` and added `🛡️ Access` (`data-testid="sidebar-workspace-access"`) as the 5th item in the Sidebar `Workspace` menu tree.
   - Clicking `🛡️ Access` invokes `shellPanels.openPanel('access', targetUuid)` for the active project UUID (or first listed project UUID fallback), or navigates to `/workspaces/settings` if no project UUID exists.
4. **Move `📖 Documentation Center` to Me-Menu (`Topbar.tsx`, `Topbar.css`)**:
   - Removed the standalone `topbar-docs-link` button from the Topbar bar and updated `topbar-avatar-docs-link` inside the Me-Menu to `📖 Documentation Center`.

## Verification Artifacts
- Unit, coverage (`98.66%` statements, `96.32%` branches, `97.87%` functions, `99.52%` lines across `Topbar.tsx`, `HeaderPills.tsx`, `shortcuts.ts`; 7 files / 127 tests + 7 additional unit/audit files / 133 tests), and Playwright E2E output (`e2e/access/access-inspector.spec.ts`, `e2e/workspace-project-nav-shell.spec.ts`, `e2e/topbar-rearrange-search-shield-docs.spec.ts` - 6/6 passed on unified `main` `bce40539`): `docs/qa/KAN-570/unit-test-results.txt`
- Static & production build output (`check_no_dashes`, `typecheck`, `lint`, `build`): `docs/qa/KAN-570/build-check.txt`
- Playwright Chromium DOM/viewport assertions: `docs/qa/KAN-570/test-results.json`
- 12 light/dark/macOS/Linux/shortcuts/search/sidebar/memenu/tablet/mobile screenshots: `docs/qa/KAN-570/screenshots/`
- API specialist gate: `docs/qa/KAN-570/api-specialist-review.md`
- 3-dot git diff and changed files manifest: `docs/qa/KAN-570/git-diff.patch`, `docs/qa/KAN-570/changed-files-manifest.txt`
