# UI Specialist Review - KAN-928

- **Ticket**: `KAN-928` (`[DESIGN-AUDIT-05] Fix Board + Workflow contrast, WCAG AA priority tokens, and Soft WIP lane clarity`)
- **Commit Audited**: `eafc979d2e3b0e475a2227c7f5c6f5bdb71b69dc`
- **Reviewer**: `ui-designer` (Native Read-Only Custom Subagent)
- **Worktree Audited**: `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan928-3b950806`
- **Verdict**: **APPROVED**

---

## 1. Executive Summary

Audited `docs/qa/KAN-928/git-diff.patch`, `kanban/web/src/styles/theme.css`, `kanban/web/src/features/board/board.css`, `kanban/web/src/features/board/BoardColumn.tsx`, `kanban/web/src/features/board/BoardCard.tsx`, `docs/qa/KAN-928/unit-test-results.txt`, `docs/qa/KAN-928/build-check.txt`, every `file:Lstart-Lend` citation in `docs/qa/KAN-928/message-to-reality-checker.md`, and all four responsive Playwright PNG screenshots in `docs/qa/KAN-928/screenshots/`.

The `+ Workflow` column action contrast, 12 semantic WCAG AA priority tokens across Light/Dark/System-Dark themes, monochrome `currentColor` SVG priority icons (eliminating OS emoji color bleed), dual Soft/Hard WIP header notation `(WIP 3 / max 5)`, and calm Soft WIP vs saturated Hard WIP lane differentiation are cleanly implemented with zero hardcoded priority hexes and zero inline styles.

---

## 2. Design System, Contrast & Component Audit

### 2.1 Semantic Priority Token Architecture (`kanban/web/src/styles/theme.css`, 593 lines total)
- **Complete Tri-Block Parity (`theme.css:155-169`, `theme.css:327-341`, `theme.css:510-524`)**:
  - Declares all 12 `--priority-{urgent,high,medium,low}-{fg,bg,border}` custom properties identically across `:root` (Light), `[data-theme="dark"]` (Explicit Dark), and `@media (prefers-color-scheme: dark)` `:root:not([data-theme="light"])` (System Dark).
- **Verified WCAG 2.2 AA Contrast Ratios (`>= 6.16:1` Light, `>= 8.15:1` Dark & System Dark)**:
  - `urgent`: `#991b1b` on `#fef2f2` (`7.60:1` Light) | `#fca5a5` on `#450a0a` (`8.51:1` Dark / System Dark)
  - `high`: `#9a3412` on `#fff7ed` (`6.88:1` Light) | `#fdba74` on `#431407` (`9.28:1` Dark / System Dark)
  - `medium`: `#1d4ed8` on `#eff6ff` (`6.16:1` Light) | `#93c5fd` on `#172554` (`8.15:1` Dark / System Dark)
  - `low`: `#334155` on `#f1f5f9` (`9.45:1` Light) | `#cbd5e1` on `#1e293b` (`9.85:1` Dark / System Dark)

### 2.2 `+ Workflow` Action Contrast & Board CSS Tokens (`kanban/web/src/features/board/board.css`, 1103 lines total)
- **`+ Workflow` Button (`board.css:281-304`)**:
  - Replaces muted `#94a3b8` text and dark fallback border with `background-color: var(--surface-card); color: var(--fg-primary); border: 1px dashed var(--border-strong);`, achieving `17.74:1` rest (`15.95:1` hover) in Light and `16.98:1` rest (`13.58:1` hover) in Dark/System Dark.
  - Adds explicit keyboard focus ring (`outline: 2px solid var(--focus-ring); outline-offset: 2px;`) on `:focus-visible`.
- **Priority Pills & Card Accents (`board.css:465-484`, `board.css:699-741`)**:
  - Replaces all hardcoded Tailwind-500 priority hex literals (`#ef4444`, `#f97316`, `#3b82f6`, `#64748b`) on `.board-card[data-priority='...']` and `.board-card-priority-pill--*` with `var(--priority-*-fg)`, `var(--priority-*-bg)`, and `var(--priority-*-border)`, upgraded to `font-weight: 600` for small-text legibility at `0.75rem`.
- **Soft WIP vs Hard WIP Lane Surfaces (`board.css:195-212`)**:
  - Keeps `.board-column--warn` (`--warn-bg`) for Hard WIP / drag-over states while introducing `.board-column.board-column--wip-soft` with a calm 6% amber mix (`color-mix(in srgb, var(--callout-warning-accent) 6%, var(--surface-card))`) and `border-color: var(--callout-warning-border)` while preserving custom top-border state accents (`--state-custom-fg`).

### 2.3 Dual WIP Limits & Monochrome Priority Icons (`BoardColumn.tsx` & `BoardCard.tsx`)
- **Dual Soft/Hard WIP Header & Classes (`BoardColumn.tsx:125-156`, `BoardColumn.tsx:211-218`)**:
  - Displays `(WIP 3 / max 5)` when both `wip_soft_limit` and `wip_hard_limit` are configured, preserving single-limit `(WIP N)` notation when only one limit exists.
  - Applies `board-column--warn board-column--wip-soft` when `count > wip_soft_limit` (below hard limit) and escalates to `board-column--warn board-column--wip-hard` when `count >= wip_hard_limit`, updating the warning `EmojiHint` tooltip to include `hard max N`.
- **Monochrome `currentColor` SVG `PriorityIcon` (`BoardCard.tsx:82-131`, `BoardCard.tsx:424`, `BoardCard.tsx:601-616`)**:
  - Replaces platform-dependent color emoji glyphs (which rendered an orange `🔽` glyph inside slate `Low` pills on Linux/Noto Color Emoji) with crisp `12x12` `stroke="currentColor"` inline SVGs: exclamation triangle (`urgent`), double chevron up (`high`), horizontal bar (`medium`), and single chevron down (`low`).
  - Preserves `role="img"`, `aria-label`, `data-testid="priority-${issue.key}"`, `data-priority-icon={level}`, and pill `title="Priority: ..."`, while keeping `KAN-926` handle normalization (`BoardCard.tsx:133-154`, `BoardCard.tsx:618-664`) intact.

---

## 3. Verification Handoff Line-Range Audit

Verified every `file:Lstart-Lend` citation in `docs/qa/KAN-928/message-to-reality-checker.md` against actual file line counts (`wc -l`):

| File | Actual Line Count | Cited Ranges in `message-to-reality-checker.md` | Status |
| :--- | :---: | :--- | :---: |
| `kanban/web/src/styles/theme.css` | 593 | `L151-L170`, `L323-L342`, `L506-L525` | PASS (all <= 593 and exact) |
| `kanban/web/src/features/board/board.css` | 1103 | `L194-L216`, `L281-L306`, `L462-L486`, `L696-L743` | PASS (all <= 1103 and exact) |
| `kanban/web/src/features/board/BoardColumn.tsx` | 334 | `L127-L156`, `L211-L217` | PASS (all <= 334 and exact) |
| `kanban/web/src/features/board/BoardCard.tsx` | 754 | `L82-L132`, `L424`, `L601-L614` | PASS (all <= 754 and exact) |
| `kanban/web/src/styles/theme.test.ts` | 247 | `L73-L86`, `L185-L247` | PASS (all <= 247 and exact) |
| `kanban/web/src/features/board/BoardColumn.test.tsx` | 376 | `L277-L290`, `L341-L376` | PASS (all <= 376 and exact) |
| `kanban/web/src/features/board/BoardCard.test.tsx` | 1000 | `L966-L999` | PASS (<= 1000 and exact) |
| `docs/qa/KAN-928/unit-test-results.txt` | 49 | `L1-L49` | PASS (exact 49 lines) |
| `docs/qa/KAN-928/build-check.txt` | 28 | `L1-L28` | PASS (exact 28 lines) |
| `docs/qa/KAN-928/git-diff.patch` | 545 | `L1-L545` | PASS (exact 545 lines) |

---

## 4. Visual & Responsive Screenshot Inspection

1. **`docs/qa/KAN-928/screenshots/01-board-1440x900-light.png` (Desktop 1440x900 Light)**:
   - `+ Workflow` buttons in `Backlog`, `Todo`, and `In Progress` render with crisp dark text (`#111827`) on white card surface (`#ffffff`, `17.74:1`) inside a clean dashed border.
   - All four priority pills render legible high-contrast semantic colors with monochrome `currentColor` SVG glyphs and zero emoji color bleed: `KAN-101` (`Low` slate chevron-down), `KAN-102` / `KAN-144` (`Medium` royal-blue bar), `KAN-142` (`Urgent` deep-red warning triangle), and `KAN-143` (`High` burnt-sienna double chevron-up).
   - `In Progress 4 (WIP 3 / max 5)` displays dual WIP limits and a calm warm 6% soft-WIP tint that visually contrasts against the deeper Hard WIP warning surface visible on the adjacent 4th lane (`In Review`).
2. **`docs/qa/KAN-928/screenshots/02-board-1440x900-dark.png` (Desktop 1440x900 Dark)**:
   - `+ Workflow` buttons maintain sharp `#f9fafb` foreground contrast on `#151820` (`16.98:1`).
   - Dark semantic priority pills (`Urgent`, `High`, `Medium`, `Low`) achieve `8.15:1` to `9.85:1` contrast with clean translucent borders and monochrome SVG strokes.
   - Soft WIP `In Progress 4 (WIP 3 / max 5)` shows a restrained warm-tinted dark surface and golden warning border, clearly distinct from the deep amber `#451a03` Hard WIP fill on the adjacent `In Review` column.
3. **`docs/qa/KAN-928/screenshots/03-board-1024x768-tablet.png` (Tablet 1024x768 Light)**:
   - Sidebar collapses cleanly into the topbar menu trigger while `324px` board columns preserve full `+ Workflow`, `(WIP 3 / max 5)`, and priority pill clarity without truncation or overlap.
4. **`docs/qa/KAN-928/screenshots/04-board-390x844-mobile.png` (Mobile 390x844 Light)**:
   - Mobile scroll-snap lane (`Backlog 2`) displays crisp `+ Workflow` contrast, `44px` coarse-pointer quick-move and state controls on `KAN-101` and `KAN-102`, and clean monochrome `Low` priority pill alignment.

---

## 5. Final Verdict

**Verdict**: **APPROVED**
