# UI Specialist Review - KAN-561 (`[KB-DONE-COMMENT-AND-SVG-UPLOAD]`)

**Reviewer:** UI Designer (Project-Local UI Specialist Gate)
**Ticket:** `KAN-561` - Allow Comments and Sanitized `.svg` Uploads on `Done` Tickets (Re-audit after CSS & Screenshot Remediation)
**Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/subagent-Wave-A-Engineer-for-KAN-561-Done-Comment---SVG-Upload-self-29e510dc`
**Verdict:** `APPROVED`

---

## 1. Verification of Remediated Findings

1. **Peek Banner Button Contrast (`kanban/web/src/features/views/filterBulk.css:1105-1114`):**
   - Verified `.issues-hidden-peek-banner__btn` now uses `background: var(--bg-surface);` and `color: var(--badge-fg, #2563eb);`.
   - Light mode (`#2563eb` on `#ffffff`): 5.17:1 contrast ratio (passes WCAG AA >= 4.5:1).
   - Dark mode (`#93c5fd` from `--badge-fg` on `#16181d` from `--bg-surface`): 9.96:1 contrast ratio (exceeds WCAG AAA).
   - Visually confirmed in both `desktop-split-done-svg-light-1440x900.png` and `desktop-split-done-svg-dark-1440x900.png`: the `Show all states` action button in callout `[1]` is sharp and immediately readable against both light and dark banner surfaces.

2. **Mobile / Coarse-Pointer Error Dismiss Tap Target (`kanban/web/src/features/activity/activity.css:780-798`):**
   - Verified `.comment-composer__error-dismiss` inside `@media (max-width: 480px), (pointer: coarse)` explicitly enforces `min-width: 44px; min-height: 44px;` alongside `.composer-tool-btn`, `.composer-submit-btn`, and `.composer-cancel-btn`, meeting the 44px minimum touch target standard.

3. **Split-Pane Independent Scroll Constraints & Recaptured Desktop Screenshots (`kanban/web/src/features/views/listTable.css:864-887`):**
   - Verified `@media (min-width: 768px)` scopes `.kb-main-canvas:has(.kb-split-layout[data-split-open="true"])`, `.issues-workspace`, and `.issues-workspace-route` with `height: 100%; max-height: 100%; min-height: 0; overflow: hidden; display: flex; flex-direction: column;` so the split-pane columns establish bounded independent scroll contexts.
   - Visually confirmed in recaptured `desktop-split-done-svg-light-1440x900.png` and `desktop-split-done-svg-dark-1440x900.png` (`1440x900`):
     - `[1]` Done peek banner (`Showing Done item hidden by list filter` + `Show all states`) sits cleanly across the top of the split workspace.
     - Left list rail scrolls independently while showing the filter controls, split-width slider, and `KAN-560`.
     - Center detail pane displays `Activity`, `[2]` the submitted comment with `Alt: architecture.svg` badge and interactive `<MediaViewport>` (`- 100% +`, polarity toggle, download/expand controls) rendering the sanitized `.svg` inline, AND `[3]` the active `CommentComposer` (`Write a comment... (Markdown, HTML, Mermaid, SVG auto-clean)`) simultaneously inside the `1440x900` viewport.
     - Right properties column (`Done` pill, action buttons, `PEOPLE`, `DATES`, `DEVELOPMENT`) remains visible and aligned without clipping.

---

## 2. Responsive & Multi-Surface Visual Audit (`docs/qa/KAN-561/screenshots/`)

- **`desktop-split-done-svg-light-1440x900.png` (`1440x900` Light Split):** All three annotated elements (`[1]` Done peek banner, `[2]` `<MediaViewport>` `.svg` comment attachment, `[3]` active `CommentComposer`) are clearly visible with clean hierarchy, crisp borders, and zero horizontal overflow.
- **`desktop-split-done-svg-dark-1440x900.png` (`1440x900` Dark Split):** Dark theme surfaces (`#0f1115`, `#16181d`, `#1f232b`) maintain strong contrast across the peek banner (`Show all states` in `#93c5fd`), comment card, `<MediaViewport>` controls, `CommentComposer` toolbar, and `Done` state pill.
- **`desktop-drawer-done-svg-light-1440x900.png` (`1440x900` Light Drawer):** Board drawer displays `[1]` `Done` ticket header (`KAN-561`), `[2]` inline `.svg` preview inside submitted comment, and active `CommentComposer` below.
- **`tablet-768x1024.png` (`768x1024` Tablet Portrait):** Drawer header metadata and `Activity` tabs wrap cleanly without overlapping; `[2]` inline `.svg` `<MediaViewport>` scales cleanly within the comment container.
- **`mobile-390x844.png` (`390x844` Mobile):** `KAN-561` action bar, `Activity` tab bar (`All`, `Comments (1)`, `History`, `Gates (0)`), `[2]` inline `.svg` `<MediaViewport>`, and `[1]` active `CommentComposer` stack cleanly with zero horizontal clipping.

---

## 3. Code, Test, & Build Evidence (`docs/qa/KAN-561/`)

- **Zero Inline Styles & Lint Clean (`docs/qa/KAN-561/build-check.txt`):**
  - `ZERO_INLINE_STYLES_IN_DIFF` confirmed.
  - `check_no_dashes` exited clean.
  - `ruff format --check` (`695 files already formatted`), `ruff check` (`All checks passed!`), `mypy` (`Success: no issues found in 13 source files`), `lint-imports` (`Contracts: 2 kept, 0 broken.`).
  - `pnpm typecheck`, `pnpm lint` (`eslint . --max-warnings 0`), and `pnpm build` (`770 modules transformed`, `built in 1.48s`) all passed cleanly.
- **Automated Tests (`docs/qa/KAN-561/unit-test-results.txt`):**
  - Backend Pytest: `145 passed in 99.36s` (`attachments.py` 95%, `raster.py` 95%, `sniff.py` 97%, `svg_sanitizer.py` 96%, `headers.py` 98%, `comments.py` 95%).
  - Frontend Vitest: `8 test files / 259 tests passed` (`99.55%` Stmts, `95%` Branch, `100%` Funcs, `99.65%` Lines; `slots.tsx` 100%, `CommentComposer.tsx` 100% Stmts/Lines, `ActivitySection.tsx` 100% Stmts/Lines, `MediaViewport.tsx` 97% Stmts), plus post-rebase `viewRegistry` + CSS layout run (`3 test files / 78 tests passed`).
  - Playwright E2E (`done-ticket-comment-svg.spec.ts`): `4 passed (38.3s)`, `2 skipped` (desktop-only split-pane test skipped on tablet-portrait/mobile projects as expected; drawer + responsive suite passed across desktop, tablet-portrait, and mobile).

---

Verdict: APPROVED
