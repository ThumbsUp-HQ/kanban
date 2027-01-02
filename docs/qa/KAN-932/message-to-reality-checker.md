# Verification Handoff - KAN-932 (r2)

Ticket: **KAN-932** (`[DESIGN-AUDIT-09] Fix Issue Drawer mobile +149px right clipping and desktop Properties Rail overflow`, r2 bounce fix)
Branch: `fix/kan932-r2` (branched from `519c54030`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-932/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-932/ui-specialist-review.md`): `APPROVED` (prior Pass 3 / r2 audit; this round edits only `PropertiesRail.css`, `PropertiesRail.test.tsx`, and `docs/qa/KAN-932/`)

`IssueSurface.tsx` is untouched (disjoint from KAN-985).

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/features/drawer/IssueSurface.css` | `L1-L19`, `L47-L54`, `L84-L90`, `L307-L341` | `.surface--drawer` (`L7`), `.surface__body` (`L50`), and `.surface__rail` (`L87`) all explicitly declare `min-width: 0;` and `overflow-x: hidden;`. Reconciled against `IssueSurface.test.tsx:3452-3469`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.css` | `L19-L28`, `L102-L121`, `L220-L222`, `L244-L256` | Base `.prop-row` keeps `grid-template-columns: minmax(96px, 0.8fr) minmax(0, 1.2fr);`. Added `.prop-row[data-prop="cycle"], .prop-row[data-prop="assignees"]` full-width stacking (`grid-template-columns: minmax(0, 1fr); row-gap: 4px;`) so desktop `1440x900` Cycle select and `vendor-contact@example.com` pill fit unclipped inside the `320px` rail. `.assignee-pill > :not(.assignee-pill__text)` (`L220-L222`) and `.assignee-pill__remove` (`L244-L256`) enforce `flex-shrink: 0;`. |
| `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` | `L1216-L1308` | Verifies `.prop-row` base grid, full-width stacking rule for `cycle` and `assignees`, `.assignee-pill__text` ellipsis, `flex-shrink: 0`, and mobile/container resets. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L27-L34`, `L206-L250` | Exact chip-rendering rules documented below. |
| `docs/qa/KAN-932/unit-test-results.txt` | full file | Untruncated Vitest + v8 coverage output (`4 passed (4)`, `126 passed (126)`, `All files: 99.12% Stmts / 95.71% Branch / 98.9% Funcs / 99.37% Lines`, `AssigneesRow.tsx: 100% / 98.26% / 100% / 100%`, `PropertiesRail.tsx: 98.61% / 94.05% / 98.27% / 98.97%`, `StatePriorityRows.tsx: 100% / 100% / 100% / 100%`, literal `EXIT=0`). |
| `docs/qa/KAN-932/build-check.txt` | full file | Untruncated build verification with literal `EXIT=0` per command: `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web build`, and `python3 -m scripts.check_no_dashes --all`. |
| `docs/qa/KAN-932/api-specialist-review.md` | `L1` | Literal `N/A - UI-Only Ticket`. |

## Verbatim `@media (max-width: 767px)` Block (`IssueSurface.css:307-341`)

```css
@media (max-width: 767px), (max-height: 540px) {
  .surface--drawer,
  .surface--full,
  .surface--split {
    position: fixed;
    top: var(--topbar-h, 52px);
    left: 0;
    right: 0;
    bottom: 0;
    width: 100vw;
    max-width: 100%;
    height: calc(100dvh - var(--topbar-h, 52px));
    min-height: calc(100dvh - var(--topbar-h, 52px));
    z-index: 100;
    border-left: none;
    border-top: none;
    box-shadow: 0 -4px 24px rgba(0, 0, 0, 0.2);
    padding-bottom: max(env(safe-area-inset-bottom, 0px), env(keyboard-inset-height, 0px), var(--keyboard-inset-height, 0px));
  }
  .surface__body,
  .surface--drawer .surface__body,
  .surface--full .surface__body,
  .surface--split .surface__body {
    grid-template-columns: minmax(0, 1fr);
    grid-auto-rows: max-content;
  }
  .surface__rail {
    width: 100%;
    min-width: 0;
    max-width: 100%;
    box-sizing: border-box;
    border-left: 0;
    border-top: 1px solid var(--border-subtle);
  }
}
```

## Exact `AssigneesRow.tsx` Chip-Rendering Rules

- `normalizeHandle(handle)` (`kanban/web/src/features/drawer-rail/AssigneesRow.tsx:27-29`): strips whitespace and leading `@` characters via `handle.trim().replace(/^@+/, '')`.
- `formatHandleLabel(cleanHandle)` (`AssigneesRow.tsx:31-34`): returns `''` if empty, otherwise returns `cleanHandle` unchanged when `cleanHandle.includes('@')` (no `@` prepended to email-as-handle values or handles that already contained `@`), and prepends `@` only for plain handles (`@${cleanHandle}`).
- String assignee normalization (`AssigneesRow.tsx:58-73`): when a raw string assignee starts with `@`, leading `@` is stripped via `normalizeHandle` and stored as a principal handle/display_name.
- Chip label selection (`AssigneesRow.tsx:206-215`):
  - For agents (`isAgent`): `displayName || formattedHandle || 'Agent'`.
  - For email-as-handle principals (`isEmailHandle = cleanHandle.includes('@')`): `displayName || formattedHandle` (prefers compact `display_name`, e.g. `Adam Outler`).
  - For plain handle principals: `formattedHandle || displayName || 'user'` (e.g. `@alex_rivera`).
- Tooltip and remove button (`AssigneesRow.tsx:216-220`, `L240-L248`): tooltip is `${displayName} (${formattedHandle})` when distinct for agent/email handles, and the remove button uses `aria-label="Remove ${removeTarget}"`.
- Non-shrinking icon and remove button (`kanban/web/src/features/drawer-rail/PropertiesRail.css:220-222`, `L244-L256`):
  - `.assignee-pill > :not(.assignee-pill__text) { flex-shrink: 0; }`
  - `.assignee-pill__remove { ... flex-shrink: 0; }`

## Turn-2 Visual Proof Screenshots & Measurements

All 10 PNGs were re-captured against built `kanban/web/dist` and visually inspected via `read_file`:

- `01-drawer-kan1-desktop-1440x900-light.png`: `1440x900` Light. `docScrollWidth=1440`, `drawerWidth=960`, `railWidth=320`, `cycleRectWidth=271` vs `cycleTextWidth=224` (`Phase 0 - Foundation [active] (5/12)` completely unclipped), `vendorTextClientWidth=185` === `vendorTextScrollWidth=185` (`vendor-contact@example.com` completely unclipped).
- `02-drawer-kan1-desktop-1440x900-dark.png`: `1440x900` Dark. Same verified bounds; Cycle select and `vendor-contact@example.com` pill are completely unclipped.
- `03-drawer-kan1-tablet-1024x768-light.png`: `1024x768` Light, scrolled to Properties Rail. `docScrollWidth=1024`, `drawerWidth=696`, `railWidth=695`, `cycleRectWidth=663` vs `cycleTextWidth=224`.
- `04-drawer-kan1-tablet-1024x768-dark.png`: `1024x768` Dark, scrolled to Properties Rail (consistent with `03`). Same verified bounds.
- `05-drawer-kan1-mobile-390x844-light.png`: `390x844` Light top of drawer. `docScrollWidth=390`, `drawerWidth=390`, `drawerScrollWidth=390`.
- `06-drawer-kan1-mobile-390x844-dark.png`: `390x844` Dark top of drawer. `docScrollWidth=390`, `drawerWidth=390`, `drawerScrollWidth=390`.
- `07-drawer-kan1-tablet-1024x768-rail-dark.png`: `1024x768` Dark Properties Rail.
- `08-drawer-kan1-mobile-390x844-rail-light.png`: `390x844` Light Properties Rail. `cycleRectWidth=358` vs `cycleTextWidth=264`, `vendorTextClientWidth=185` === `vendorTextScrollWidth=185`.
- `09-drawer-kan1-mobile-390x844-rail-dark.png`: `390x844` Dark Properties Rail. Same verified bounds.
- `10-drawer-kan1-mobile-390x844-comment-light.png`: `390x844` Light Comment card. Zero right clipping.

Note: In static-dist captures without a live WebSocket server, the bottom-left `Reconnecting...` pill appears solely because `/ws` is mocked/aborted offline.
