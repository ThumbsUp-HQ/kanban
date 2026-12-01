# UI Specialist Review - KAN-579

## Verdict: APPROVED (Round 2)

## Scope & Verification Metadata
- **Ticket**: `KAN-579` (`[KB-MARKDOWN-GFM-UNIFY-AND-NORMALIZE] Fix Broken Markdown Rendering Across Issues, Comments, Docs & Previews (remark-gfm AST + normalize.py Fix)`)
- **Worktree**: `/home/adamoutler/.gemini/antigravity-cli/worktrees/9e0717fe-81d4-4260-b1a8-c35c5f951afb/swarm-b-kan579-a48201d9`
- **Branch / Commit SHA**: `feat/KAN-579-gfm-markdown` at `db969df8a5bbc6ba0dd294ed40623c25a0f5672c`
- **Review rounds**: Round 1 APPROVED at `cc2a12f4`; Clean-Room reality-checker returned NEEDS WORK; Round 2 HOLD at `a8928169` (custom-field pill clipping, `SafeMarkdownPreview.tsx` coverage 94.16%); Round 2 APPROVED at `db969df8`.
- **Automated Checks**:
  - `vitest run src/styles/tokens.test.ts src/styles/__tests__/cssTokensAudit.test.ts`: `2 passed (2)` test files, `11 passed (11)` tests (`tokens.css` untouched at 16 `:root` declarations; no raw hex in new sticky/docs/custom-field rules).
  - `docs/qa/KAN-579/unit-test-results.txt` (frontend): `7` test files, `176 passed`; `SafeMarkdownPreview.tsx` 95.62% stmts / 100% funcs / 96.94% lines, `CustomFieldValue.tsx` 98.86% / 100% lines, `OutlineAndVersionsRail.tsx` 95.59%, `DocMarkdownViewer.tsx` 98.79%, `ReportExportModal.tsx` 100%, `StickyPromotePreviewModal.tsx` 100% (aggregate 97.49% stmts / 98.34% lines).
  - Backend (verified by `@api-spec-2`, untouched since `a8928169`): `pytest` `168 passed`, `normalize.py` 95%, `html_to_gfm.py` 97%.
  - `docs/qa/KAN-579/build-or-typecheck.txt`: `ruff`, `mypy`, `eslint --max-warnings 0`, `npm --prefix kanban/web run build` (780 modules, exit 0); `check_no_dashes.py --all` (0).
  - `git diff 2fa33fa3..db969df8 -- kanban/web/src/`: zero new JSX `style={{...}}` attributes and zero `dangerouslySetInnerHTML` usages (only two doc-comment mentions).

## UI/UX & Visual Finish-Gate Audit
1. **AST-driven GFM renderer (`SafeMarkdownPreview.tsx`, `activity.css`, `IssueSurface.css`)**: `unified` + `remark-parse` + `remark-gfm`, table alignment via `data-align` CSS (CSP `style-src 'self'` safe), `.safe-md__table-wrap` horizontal scroll, task lists, blockquotes, nested lists, `<details>`, MDAST-level `disableMedia` / `suppressRawHtml` for snippet surfaces, and a single `useLayoutEffect` blob URL lifecycle with revoke. `.safe-md__inline-code` now uses `--bg-hover` / `--fg-primary` / `--border-subtle` so inline code pills are crisp in Light and Dark (`01`, `02`).
2. **Secondary surfaces**: Composer Write vs active Preview with rendered table and task list (`04`, `05`); custom-field `markdown_snippet` now renders in a clean rectangular full-width card with autolink, `< 5ms` / `> 10k` text, and table intact, no pill clipping (`06`); Sticky Promote `Rendered Preview` tab styled with tokens (`07`); Docs Center and project Docs GFM tables with escaped pipes, inline code cells, alignment, `h5`/`h6`, and version `Preview` (`08`, `09`).
3. **Mobile (`390x844`)**: `.safe-md__table-wrap` isolates wide-table scroll without page overflow (`03`).

## Verified Screenshots (`docs/qa/KAN-579/screenshots/`)
- `01-issue-gfm-desktop-light.png`
- `02-issue-gfm-desktop-dark.png`
- `03-issue-gfm-mobile-light.png`
- `04-comment-composer-write-desktop.png`
- `05-comment-composer-preview-desktop.png`
- `06-custom-field-markdown-snippet-desktop.png`
- `07-sticky-promote-preview-desktop.png`
- `08-docs-center-gfm-table-desktop.png`
- `09-docs-version-preview-gfm-desktop.png`
