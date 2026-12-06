# UI Specialist Review: KAN-623 (`[KB-WORKSPACE-HOME-PROJECT-REORDER]`)

- **Verdict:** `APPROVED`
- **Reviewer:** `ui-designer` (UI Specialist Gate)
- **Commit Reviewed:** `c8af9bda`
- **Artifacts Inspected:**
  - `docs/qa/KAN-623/git-diff.patch`
  - `docs/qa/KAN-623/changed-files-manifest.txt`
  - `docs/qa/KAN-623/message-to-reality-checker.md`
  - `kanban/web/src/app/WorkspaceProjectCard.tsx`
  - `kanban/web/src/app/workspaceProjectOrder.ts`
  - `kanban/web/src/app/AppShell.css`
  - All 8 screenshots in `docs/qa/KAN-623/screenshots/`:
    - `01-desktop-light-before-reorder.png`
    - `02-desktop-light-active-drag-drop-indicator.png`
    - `03-desktop-light-after-reorder-reloaded.png`
    - `01-desktop-dark-before-reorder.png`
    - `02-desktop-dark-active-drag-drop-indicator.png`
    - `03-desktop-dark-after-reorder-reloaded.png`
    - `04-mobile-390x844-before-reorder.png`
    - `05-mobile-390x844-after-reorder-reloaded.png`

---

## 1. Component, Accessibility & Design System Audit

- **Accessible 6-Dot Grip Handle (`WorkspaceProjectCard.tsx` & `AppShell.css`):**
  - Renders a semantic `<button type="button" className="kb-project-card-drag-handle" data-testid="project-card-drag-handle-<KEY>">` with an `aria-hidden="true"` 6-dot SVG (`fill="currentColor"`), descriptive `aria-label` (`Reorder <name>, position <N> of <Total>. Use Arrow keys or Home to move.`), and `position: relative; z-index: 2` stacked cleanly above `.kb-project-card-stretched-link::after` (`z-index: 1`).
  - Explicitly calls `preventDefault()` / `stopPropagation()` on `onClick`, `onMouseDown`, and `onPointerDown` so clicking or dragging the grip handle never triggers card link navigation.
  - Zero JSX `style={{}}` usage; all styling uses canonical design tokens (`--fg-muted`, `--fg-primary`, `--bg-hover`, `--accent-primary`, `--border-subtle`, `--focus-ring`, `--shadow-md`) with `44x44px` coarse-pointer hit targets and `min-height: 44px` touch buttons under `@media (max-width: 767px), (pointer: coarse)`.
- **Drag-and-Drop, Keyboard & Touch Ergonomics:**
  - Uses existing `@atlaskit/pragmatic-drag-and-drop/element/adapter` (`draggable` with `dragHandle`, `dropTargetForElements`, `monitorForElements`) with axis-aware `computeProjectCardDropEdge()` (horizontal in multi-column desktop grid, vertical in single-column mobile).
  - Clean visual state classes `.kb-project-card--dragging` (`opacity: 0.55`, accent border, `cursor: grabbing`), `.kb-project-card--drop-before` (`inset 3px 0 0 0 var(--accent-primary)`), and `.kb-project-card--drop-after` (`inset -3px 0 0 0 var(--accent-primary)`).
  - Full keyboard support (`ArrowLeft`/`ArrowUp` earlier, `ArrowRight`/`ArrowDown` later, `Home` to #1, `End` to last) with live region `announce(...)` feedback and focus preservation on the moved grip handle.
  - Coarse-pointer / mobile 1-tap controls (`Move to top`, `Move earlier`, `Move later`) enforce proper boundary disabled states (`index === 0` and `index === total - 1`).
- **Cross-Surface Sync & Card Cleanup:**
  - Optimistically updates Workspace Home grid, dispatches `kb:projects-reordered` to synchronize the left Sidebar `PROJECTS` tree, `Shift+P` switcher, and `+ New Work Item` default project, persists via `PUT /api/v1/users/me/project-order`, and rolls back cleanly on failure.
  - Leftover `Custom Fields` link is removed from `.kb-project-card-links`, leaving a clean, consistent link bar (`Work Items ->`, `Board`, `Stickies`, `Docs`, `Settings`).

## 2. Visual Inspection of All 8 Zero-Mock Playwright Screenshots

1. **`docs/qa/KAN-623/screenshots/01-desktop-light-before-reorder.png` (`1440x900`, Light):**
   - Clean 3-column grid: `Gate Lab` (`GATELAB`) #1, `Kanban Platform` (`KAN`) #2, `Platform Operations` (`OPS`) #3; left Sidebar `PROJECTS` tree matches with `Gate Lab` expanded at #1. Crisp 6-dot grip handles, balanced whitespace, and zero `Custom Fields` link.
2. **`docs/qa/KAN-623/screenshots/02-desktop-light-active-drag-drop-indicator.png` (`1440x900`, Light):**
   - Clearly shows active drag feedback on `Kanban Platform` (dimmed card opacity, elevated shadow, highlighted bordered 6-dot grip handle) with zero card overlap or layout shift.
3. **`docs/qa/KAN-623/screenshots/03-desktop-light-after-reorder-reloaded.png` (`1440x900`, Light):**
   - After full reload, `Kanban Platform` (`KAN`) is persisted at #1 followed by `Gate Lab` (#2) and `Platform Operations` (#3), and the left Sidebar `PROJECTS` tree is synchronized with `Kanban Platform` expanded at #1. Page remains on Workspace Home (no unintended navigation).
4. **`docs/qa/KAN-623/screenshots/01-desktop-dark-before-reorder.png` (`1440x900`, Dark):**
   - High-contrast dark theme parity showing `Gate Lab` #1, `Kanban Platform` #2, `Platform Operations` #3 in both grid and Sidebar, with legible muted 6-dot grip handles and key badges.
5. **`docs/qa/KAN-623/screenshots/02-desktop-dark-active-drag-drop-indicator.png` (`1440x900`, Dark):**
   - Clear dark-theme active drag state on `Kanban Platform` (dimmed card + highlighted 6-dot grip handle) with crisp contrast against the dark surface.
6. **`docs/qa/KAN-623/screenshots/03-desktop-dark-after-reorder-reloaded.png` (`1440x900`, Dark):**
   - Confirms `Kanban Platform` persisted at #1 in both Workspace Home grid and left Sidebar `PROJECTS` tree after full reload in dark mode.
7. **`docs/qa/KAN-623/screenshots/04-mobile-390x844-before-reorder.png` (`390x844`, Mobile):**
   - Unclipped single-column layout with zero horizontal overflow. `Gate Lab` is #1 (`Move to top` / `Move earlier` disabled, `Move later` enabled) and `Kanban Platform` is #2 (all three 44px-tall 1-tap reorder buttons enabled), alongside spacious 44x44px grip handles.
8. **`docs/qa/KAN-623/screenshots/05-mobile-390x844-after-reorder-reloaded.png` (`390x844`, Mobile):**
   - After 1-tap `Move to top` and reload, `Kanban Platform` is #1 (`Move to top` / `Move earlier` disabled, `Move later` enabled) and `Gate Lab` is #2 (all three buttons enabled), confirming persistent mobile reorder with clean touch targets and typography.

---

## Final Gate Decision

**`APPROVED`** - Commit `c8af9bda` delivers an accessible, token-compliant, zero-regression Workspace Home project reordering experience across pointer drag-and-drop, keyboard navigation, and mobile 1-tap controls, with verified cross-surface persistence across all 8 light/dark desktop and mobile Playwright screenshots.
