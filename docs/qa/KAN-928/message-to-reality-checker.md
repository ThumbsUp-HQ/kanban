# Verification Handoff - KAN-928

Ticket: **KAN-928** (`[DESIGN-AUDIT-05] Fix Board + Workflow contrast, WCAG AA priority tokens, and Soft WIP lane clarity`)
Branch: `feat/KAN-928`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-928/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-928/ui-specialist-review.md`): **APPROVED** (screenshots ready in `docs/qa/KAN-928/screenshots/`)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/styles/theme.css` | `L151-L170`, `L326-L345` | Declares all 12 `--priority-{urgent,high,medium,low}-{fg,bg,border}` tokens across `:root`, `[data-theme="dark"]`, and `@media (prefers-color-scheme: dark)` (`L502-L526`), every fg/bg pair `>= 6.16:1` Light and `>= 8.15:1` Dark/System Dark. |
| `kanban/web/src/features/board/board.css` | `L281-L306`, `L696-L725` | `.board-column-add-workflow-btn` sets `background-color: var(--surface-card); color: var(--fg-primary); border: 1px dashed var(--border-strong);` (`17.74:1` Light, `16.98:1` Dark); `.board-card-priority-pill--*` consumes `--priority-*` tokens; `.board-column--wip-soft` softens warning tint. |
| `kanban/web/src/features/board/BoardColumn.tsx` | `L127-L156`, `L211-L217` | Renders dual Soft + Hard WIP label `(WIP 3 / max 5)` when both limits are set while keeping single-limit `(WIP 3)` / `(WIP 5)` format; applies `board-column--wip-soft` vs `board-column--wip-hard`; zero inline `style={{}}`. |
| `kanban/web/src/features/board/BoardCard.tsx` | `L82-L115` | Replaces OS-colored priority emojis with monochrome `currentColor` inline SVG `PriorityIcon` preserving `data-testid="priority-${issue.key}"` and `title` tooltip; preserves KAN-926 handle normalization logic untouched. |
| `kanban/web/src/styles/theme.test.ts` | `L195-L235` | Extracts System Dark media query block and verifies priority tokens, `>= 6.1:1` priority contrast, and `>= 7.0:1` `+ Workflow` rest/hover contrast across all 3 theme blocks. |
| `kanban/web/src/features/board/BoardColumn.test.tsx` | `L341-L370` | Soft/hard/under-limit transition coverage for `(WIP 3 / max 5)`. |
| `kanban/web/src/features/board/BoardCard.test.tsx` | `L966-L999` | Verifies monochrome `currentColor` SVG icons, empty textContent (no OS emoji bleed), modifier classes, and `title` tooltip for all 4 priorities. |
| `docs/qa/KAN-928/unit-test-results.txt` | `L1-L49` | Verbatim Vitest output (`93/93` passed; `BoardColumn.tsx` 100% Stmts/Branch/Funcs/Lines, `BoardCard.tsx` 100% Stmts / 95.01% Branch / 100% Funcs / 100% Lines) plus Light/Dark/System-Dark WCAG contrast verification. |
| `docs/qa/KAN-928/build-check.txt` | `L1-L28` | Verbatim `tsc -b --noEmit`, `eslint` on touched files (`--max-warnings 0`), `vite build`, and `scripts.check_no_dashes --all` (`exit=0` each). |

## Additional Proof Artifacts

- `docs/qa/KAN-928/git-diff.patch` (`L1-L545`): Commit-scoped diff strictly against the 7 target files (`git diff main..HEAD -- . ':!docs/qa'`).

- `docs/qa/KAN-928/screenshots/01-board-1440x900-light.png` (Desktop `1440x900` Light: `+ Workflow` `17.74:1`, all 4 priority pills `>= 6.16:1`, Soft WIP `(WIP 3 / max 5)` calm tint vs Hard WIP edge)
- `docs/qa/KAN-928/screenshots/02-board-1440x900-dark.png` (Desktop `1440x900` Dark: `+ Workflow` `16.98:1`, all 4 priority pills `>= 8.15:1`, Soft WIP calm tint vs Hard WIP edge)
- `docs/qa/KAN-928/screenshots/03-board-1024x768-tablet.png` (Tablet `1024x768` Light)
- `docs/qa/KAN-928/screenshots/04-board-390x844-mobile.png` (Mobile `390x844` Light)
- Chromium `getComputedStyle` verification confirmed `inlineStyle: null` on `+ Workflow` button and all 4 priority pills, `hasSvg: true` and `svgStroke: "currentColor"` on all 4 priority pills, and matching pixel-rendered ratios (`17.74:1` / `16.98:1` on `+ Workflow`; `7.60`/`6.88`/`6.16`/`9.45` Light and `8.51`/`9.28`/`8.15`/`9.85` Dark on `urgent`/`high`/`medium`/`low`).

## Out-of-Scope Notes

- `vite preview` has no live WebSocket server, so the `Reconnecting...` toast and `/ws` handshake console error appear only under static fixture preview.
