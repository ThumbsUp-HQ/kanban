## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/web/e2e/qa/kan-633-mobile-project-reorder.spec.ts` | `L1-L491` | Test |
| `kanban/web/src/app/AppShell.css` | `L270-L494` | Primary Source |
| `kanban/web/src/app/WorkspaceProjectCard.tsx` | `L1-L513` | Primary Source |
| `kanban/web/src/app/__tests__/WorkspaceProjectReorder_KAN623.test.tsx` | `L268-L279, L295-L310, L369-L375, L541-L547, L561-L932` | Test |
| `kanban/web/src/app/routes.tsx` | `L495-L529, L548-L557, L706-L713` | Primary Source |

---

# Verification Packet for KAN-633 (Mobile & Top-Right Workspace Home Project Reorder)

## Summary of Changes
- **Top-Right Reorder Utility Cluster (`WorkspaceProjectCard.tsx`, `AppShell.css`):**
  - Moved `.kb-project-card-drag-handle` out of `.kb-project-card-identity` so `EntityAvatar` and `.kb-project-card-title` align cleanly on the left vertical axis across `1440px`, `768px`, `390px`, and `360px` viewports, and restored `.kb-project-card-stretched-link` as the first keyboard tab stop inside `<article>`.
  - Grouped the compact reorder controls inside `.kb-project-card-reorder-controls` (`position: relative; z-index: 3`, pill container using `var(--bg-surface-raised)` and `1px solid var(--border-subtle)`, zero JSX `style={{}}`).
  - Replaced the mid-card `.kb-project-card-touch-reorder` bar with compact `44x44px` icon-only Up/Down buttons (`aria-label="Move <Project> up"` / `"Move <Project> down"`, boundary `disabled` when `index === 0` / `index === total - 1`) revealed under `@media (max-width: 1024px), (pointer: coarse), (any-pointer: coarse)`.
  - Stack `.kb-project-card-header-actions` (`flex-direction: column-reverse; align-items: flex-end`) under `<= 1024px` / coarse pointers and set `overflow-wrap: break-word` on `.kb-project-card-title` so project names wrap cleanly without breaking mid-word on `768x1024` tablets or `360x800` phones.
  - Attached `onClick` (`preventDefault` + `stopPropagation`) and `onPointerDown` (`stopPropagation`) on `.kb-project-card-reorder-controls` so tapping pill padding or disabled boundary buttons never bubbles to `.kb-project-card-stretched-link`.
- **Native Pointer-Event Touch Drag & Auto-Scroll (`WorkspaceProjectCard.tsx`, `routes.tsx`):**
  - Scoped `touch-action: none; user-select: none; -webkit-user-select: none; -webkit-touch-callout: none;` strictly to `.kb-project-card-drag-handle` while leaving the rest of `.kb-project-card` scrollable.
  - Implemented Pointer Events touch/pen drag lifecycle (`pointerType === 'touch' || pointerType === 'pen'`) with safe `setPointerCapture` / `releasePointerCapture`, `6px` movement threshold (`TOUCH_DRAG_THRESHOLD_PX`), `elementFromPoint` + live bounding-rect target hit-testing, `computeProjectCardDropEdge` (`before`/`after`), edge auto-scroll on `.kb-main-canvas`, `pointercancel` and unmount cleanup, and `onDragStateChange` / `onReorderDrop` integration with `WorkspaceHomeInner` (`routes.tsx`) persisting `PUT /api/v1/users/me/project-order`.
  - Preserved `@atlaskit/pragmatic-drag-and-drop` desktop mouse DnD and keyboard (`ArrowLeft`/`ArrowUp`/`ArrowRight`/`ArrowDown`/`Home`/`End`) reordering.

## Verification Proof Index
- `docs/qa/KAN-633/unit-test-results.txt`: Full Vitest coverage run (`323 passed (323)` test files, `5054 passed (5054)` tests; `WorkspaceProjectCard.tsx`: `98.06%` stmts / `92.85%` branch / `100%` funcs / `98.06%` lines; `routes.tsx`: `96.2%` stmts / `91.72%` branch / `97.34%` funcs / `96.57%` lines; `workspaceProjectOrder.ts`: `100%` stmts / `97.77%` branch / `100%` funcs / `100%` lines).
- `docs/qa/KAN-633/e2e-test-results.txt`: Playwright E2E run (`3 passed`, `desktop` `1440x900` light/dark + stretched-link body click vs handle click isolation, `tablet-portrait` `768x1024` 44px controls, `mobile` `390x844` `hasTouch: true` light/dark + real CDP `Input.dispatchTouchEvent` touch-drag + reload persistence + `360x800` narrow overflow check; `0` CSP/console/unmatched-API errors).
- `docs/qa/KAN-633/build-check.txt`: `tsc -b --noEmit`, `eslint . --max-warnings 0`, `vite build`, and `.venv/bin/python -m scripts.check_no_dashes --all` exit `0`.
- `docs/qa/KAN-633/screenshots/`:
  - `home-reorder-desktop-light-1440x900.png`
  - `home-reorder-desktop-dark-1440x900.png`
  - `home-reorder-tablet-768x1024.png`
  - `home-reorder-mobile-before-light-390x844.png`
  - `home-reorder-mobile-active-drag-390x844.png`
  - `home-reorder-mobile-after-reload-light-390x844.png`
  - `home-reorder-mobile-dark-390x844.png`
- `docs/qa/KAN-633/git-diff.patch`: Scoped strictly to `KAN-633` code/test changes against `40e445b4`.
- `docs/qa/KAN-633/api-specialist-review.md`: `N/A - Pure Frontend UI & Client Interaction`.
