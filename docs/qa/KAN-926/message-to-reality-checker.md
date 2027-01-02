# Verification Handoff - KAN-926 (Round 3)

Ticket: **KAN-926** (`[DESIGN-AUDIT-03] Fix @@handle double-@ prefix leak in BoardCard, AssigneesRow, and CreatedByRow`)
Branch: `fix/kan926-r2` (branched from local `main` at `efc5fe1cd`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-926/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-926/ui-specialist-review.md`): **APPROVED** (`ui-designer`, Round 3 audit)

## Round-3 Remediation Summary

1. Fixed unnormalized `aria-label` on `asg.free_text` in `kanban/web/src/features/drawer-rail/AssigneesRow.tsx:177-205` (previously `:196`). When `asg.free_text.trim().startsWith('@')`, `removeTarget` now uses `formatHandleLabel(normalizeHandle(asg.free_text)) || 'external assignee'` (matching the principal branch at `AssigneesRow.tsx:223` and `:247`), so `free_text: "@@foo"` renders `aria-label="Remove @foo"` and `free_text: "@@"` renders `aria-label="Remove external assignee"`. Non-`@`-prefixed free-text labels (such as `vendor-contact@example.com`) stay unchanged.
2. Added unit tests in `kanban/web/src/features/drawer-rail/AssigneesRow.test.tsx:543-567` covering `free_text: "@@foo"` (asserts `aria-label="Remove @foo"`, no `@@`, click invokes `onRemoveAssignee('asg-ft-double')`) and `free_text: "@@"` (asserts `aria-label="Remove external assignee"` and no `@@`).
3. Honest `BoardCard.tsx` DOM contract documentation for `aria-label="Remove @alex_rivera"`: `BoardCard.tsx` has **no remove-assignee button**. Its only `aria-label` attributes are on the priority icon (`L103`), card container (`L533`), quick move button (`L576`), state move button (`L591`), and aging WIP warning (`L748`). Assignee removal lives exclusively in the drawer right rail (`AssigneesRow.tsx`), where `aria-label="Remove @alex_rivera"` is tested at `AssigneesRow.test.tsx:520` and recorded live in `docs/qa/KAN-926/dom-a11y-verification.txt`.
4. Visually inspected all four Desktop `1440x900` Light/Dark screenshots in `docs/qa/KAN-926/screenshots/` (`01-board-light.png`, `01-board-dark.png`, `02-drawer-kan1-light.png`, `02-drawer-kan1-dark.png`): zero `@@` strings in `BoardCard`, `AssigneesRow`, and `CreatedByRow`, zero `"Reconnecting..."` / `"Offline"` toasts, and zero right-rail clipping.
5. Re-ran `BoardCard.test.tsx`, `AssigneesRow.test.tsx`, and `CreatedByRow.test.tsx` in this worktree at HEAD with v8 coverage. Captured verbatim output (`33` lines, ending with `EXIT_CODE: 0`) in `docs/qa/KAN-926/unit-test-results.txt`: 3/3 files, 54/54 passed, 0 failures, **98.06% Stmts / 95.34% Branch / 95.12% Funcs / 97.99% Lines** (`AssigneesRow.tsx`: 100% Stmts / 98.31% Branch / 100% Funcs / 100% Lines; `CreatedByRow.tsx`: 100% Stmts / 97.89% Branch / 100% Funcs / 100% Lines; `BoardCard.tsx`: 96.59% Stmts / 93.62% Branch / 91.11% Funcs / 96.46% Lines).
6. Re-ran `typecheck`, `lint` (`eslint . --max-warnings 0`), `build`, and `uv run python -m scripts.check_no_dashes --all`. Captured verbatim output (`34` lines, ending with `EXIT_CODE: 0`) in `docs/qa/KAN-926/build-check.txt`.
7. Regenerated `docs/qa/KAN-926/git-diff.patch` (`1593` lines) against pre-KAN-926 parent `5950ee3f3` across all 6 touched files (excluding `docs/qa/`).

## Primary Source & Proof References

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/features/board/BoardCard.tsx` | `L139-L160` | `export function normalizeHandle(handle: string)` trims and strips `/^@+/`; `getAssigneeLabel` and `getUserHandle` skip empty-after-strip values. |
| `kanban/web/src/features/board/BoardCard.tsx` | `L683-L700` | Agent detection (`is_agent === true \|\| type === 'AGENT'`), `display_name` label, normalized `(@handle)` tooltip. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L27-L38` | `export function normalizeHandle(handle: string)` and `export function isAgentPrincipal`. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L177-L205` | `free_text` `removeTarget` normalizes leading `@+` (`@@foo` -> `Remove @foo`; `@@` -> `Remove external assignee`). |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L206-L250` | Principal branch computes `cleanHandle`, `data-testid="assignee-principal-..."`, `pillLabel`, and `aria-label="Remove ${removeTarget}"`. |
| `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` | `L13-L50` | `export function normalizeHandle(handle: string)`, `export function isAgentPrincipal`, `formatPrincipalHandle`, and `formatPrincipal`. |
| `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` | `L81-L85` | Override modal submit strips leading `@+` via `normalizeHandle(newCreator)`. |
| `kanban/web/src/features/board/BoardCard.test.tsx` | `L802-L824` | Unit tests for `@alex_rivera`, `@@double_at`, `plain_user`, and `'   @@   '` recovery. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.test.tsx` | `L462-L567` | Assertions for `assignee-principal-*`, `Remove @alex_rivera`, string `@@string_double`, `free_text` `@@foo` (`Remove @foo`), and `free_text` `@@` (`Remove external assignee`). |
| `kanban/web/src/features/drawer-rail/CreatedByRow.test.tsx` | `L238-L304` | Assertions for `@alex_rivera`, `@@double_at`, override modal stripping, and `AGENT` creator display. |
| `docs/qa/KAN-926/dom-a11y-verification.txt` | `L1-L25` | Live Playwright DOM & a11y proof: `double_at_occurrences: 0`, `reconnecting_toast_count: 0`, `rail_horizontal_overflow_px: 0`, `assignees_row_overflow_px: 0`. |
| `docs/qa/KAN-926/unit-test-results.txt` | `L1-L33` | Verbatim Vitest summary, v8 coverage, and `EXIT_CODE: 0` (54/54 passed, 98.06% Stmts / 95.34% Branch / 95.12% Funcs / 97.99% Lines). |
| `docs/qa/KAN-926/build-check.txt` | `L1-L34` | Verbatim stdout for `typecheck`, `lint`, `build`, and `scripts.check_no_dashes --all` ending with `EXIT_CODE: 0`. |

## Disjoint Scope Confirmation

- Zero edits to `IssueOverflowMenu.tsx` or `PropertiesRail.tsx` (disjoint from `b-fix-kan925`).
- Zero calls to `complete_work`; zero pushes to `main`.
- Pre-existing note: The 4 inspected screenshots were captured prior to the Round-3 `aria-label`-only edit on `free_text` remove buttons (which makes zero visual layout or pixel change to `BoardCard`, `AssigneesRow`, or `CreatedByRow`).
