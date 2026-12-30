# Verification Handoff - KAN-928

Ticket: **KAN-928** (`[DESIGN-AUDIT-05] Fix Board + Workflow contrast, WCAG AA priority tokens, and Soft WIP lane clarity`)
Branch: `feat/KAN-928`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-928/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-928/ui-specialist-review.md`): **APPROVED** (screenshots ready in `docs/qa/KAN-928/screenshots/`)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/styles/theme.css` | `L151-L170`, `L323-L342`, `L506-L525` | Declares all 12 `--priority-{urgent,high,medium,low}-{fg,bg,border}` tokens across `:root`, `[data-theme="dark"]`, and `@media (prefers-color-scheme: dark)` (`:root:not([data-theme="light"])`), every fg/bg pair `>= 6.16:1` Light and `>= 8.15:1` Dark/System Dark. |
| `kanban/web/src/features/board/board.css` | `L194-L216`, `L281-L306`, `L462-L486`, `L696-L743` | `.board-column-add-workflow-btn` sets `background-color: var(--surface-card); color: var(--fg-primary); border: 1px dashed var(--border-strong);` (`17.74:1` Light, `16.98:1` Dark; hover `15.95:1` / `13.58:1`); `.board-card-priority-pill--*` and `.board-card[data-priority='...']` consume `--priority-*` tokens with zero hardcoded Tailwind-500 priority hexes; `.board-column.board-column--wip-soft` softens warning tint to `color-mix(in srgb, var(--callout-warning-accent) 6%, var(--surface-card))` with `var(--callout-warning-border)`. |
| `kanban/web/src/features/board/BoardColumn.tsx` | `L127-L156`, `L211-L217` | Renders dual Soft + Hard WIP label `(WIP 3 / max 5)` when both limits are set while keeping single-limit `(WIP 3)` / `(WIP 5)` format; applies `board-column--wip-soft` vs `board-column--wip-hard` alongside `board-column--warn`; updates soft WIP tooltip to include hard max when present; zero inline `style={{}}`. |
| `kanban/web/src/features/board/BoardCard.tsx` | `L82-L132`, `L424`, `L601-L614` | Replaces OS-colored priority emojis (`🔽` orange Noto glyph on `Low`) with monochrome `currentColor` inline SVG `PriorityIcon` preserving `data-testid="priority-${issue.key}"` and `title` tooltip; preserves KAN-926 handle normalization logic untouched. |
| `kanban/web/src/styles/theme.test.ts` | `L73-L86`, `L185-L247` | Extracts System Dark media query block and verifies all 12 priority tokens, `>= 6.1:1` priority fg/bg contrast, `>= 7.0:1` `+ Workflow` rest/hover contrast in all 3 theme blocks, and `board.css` token usage without hardcoded priority hexes. |
| `kanban/web/src/features/board/BoardColumn.test.tsx` | `L277-L290`, `L341-L376` | Updates `Purple Review` dual-limit test (`wip_soft_limit: 2, wip_hard_limit: 5`, count 3) to assert `(WIP 2 / max 5)` and adds soft/hard/under-limit transition coverage for `(WIP 3 / max 5)`. |
| `kanban/web/src/features/board/BoardCard.test.tsx` | `L966-L999` | Verifies monochrome `currentColor` SVG icons, empty textContent (no OS emoji bleed), modifier classes, and `title` tooltip for all 4 priorities. |
| `docs/qa/KAN-928/unit-test-results.txt` | `L1-L49` | Verbatim Vitest output (`93/93` passed; `BoardColumn.tsx` 100% Stmts/Branch/Funcs/Lines, `BoardCard.tsx` 100% Stmts / 95.01% Branch / 100% Funcs / 100% Lines) plus Light/Dark/System-Dark WCAG contrast verification. |
| `docs/qa/KAN-928/build-check.txt` | `L1-L28` | Verbatim `tsc -b --noEmit`, `eslint` on touched files (`--max-warnings 0`), `vite build`, and `scripts.check_no_dashes --all` (`exit=0` each). |
| `docs/qa/KAN-928/git-diff.patch` | `L1-L545` | Commit-scoped diff strictly against the 7 target files (`git diff main..HEAD -- . ':!docs/qa'`). |

## Additional Proof Artifacts

- `docs/qa/KAN-928/screenshots/01-board-1440x900-light.png` (Desktop `1440x900` Light: `+ Workflow` `17.74:1`, all 4 priority pills `>= 6.16:1`, Soft WIP `(WIP 3 / max 5)` calm tint vs Hard WIP edge)
- `docs/qa/KAN-928/screenshots/02-board-1440x900-dark.png` (Desktop `1440x900` Dark: `+ Workflow` `16.98:1`, all 4 priority pills `>= 8.15:1`, Soft WIP calm tint vs Hard WIP edge)
- `docs/qa/KAN-928/screenshots/03-board-1024x768-tablet.png` (Tablet `1024x768` Light)
- `docs/qa/KAN-928/screenshots/04-board-390x844-mobile.png` (Mobile `390x844` Light)
- Chromium `getComputedStyle` verification confirmed `inlineStyle: null` on `+ Workflow` button and all 4 priority pills, `hasSvg: true` and `svgStroke: "currentColor"` on all 4 priority pills, and matching pixel-rendered ratios (`17.74:1` / `16.98:1` on `+ Workflow`; `7.60`/`6.88`/`6.16`/`9.45` Light and `8.51`/`9.28`/`8.15`/`9.85` Dark on `urgent`/`high`/`medium`/`low`).

## Out-of-Scope Notes

- `vite preview` has no live WebSocket server, so the `Reconnecting...` toast and `/ws` handshake console error appear only under static fixture preview.
