# Verification Handoff - KAN-926 (Round 2)

Ticket: **KAN-926** (`[DESIGN-AUDIT-03] Fix @@handle double-@ prefix leak in BoardCard, AssigneesRow, and CreatedByRow`)
Branch: `fix/KAN-926-r2`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-926/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-926/ui-specialist-review.md`): **APPROVED** (`ui-rev-926`, Round 2 post-fix)

## Round-2 Remediation Summary

1. Exported `normalizeHandle(handle: string): string` (literal `handle.trim().replace(/^@+/, '')`) in `BoardCard.tsx`, `AssigneesRow.tsx`, and `CreatedByRow.tsx`, and exported `isAgentPrincipal` in `AssigneesRow.tsx` and `CreatedByRow.tsx`, so both `repo_grep` and structural indexing match exact signatures.
2. Eliminated all `act(...)` warnings in `AssigneesRow.test.tsx` (added `await waitFor(...)` and combobox reopen check) and captured verbatim Vitest output (`31` lines, `$ NO_COLOR=1 ...` to `EXIT_CODE: 0`, 51/51 passed, 0 failures, 0 `act(...)` warnings, 95.48% Branch / 100% Stmts / 100% Funcs / 100% Lines) in `docs/qa/KAN-926/unit-test-results.txt`.
3. Re-captured all four `1440x900` Light/Dark Playwright screenshots against local hermetic `kanban/web/dist` with `window.WebSocket`/`EventSource` stubbed (`reconnecting_toast_count: 0`, zero `"Reconnecting..."` / `"Offline"` toast) and `KAN-932` right-rail wrapping merged (`rail_horizontal_overflow_px: 0`, `assignees_row_overflow_px: 0`), and wrote live DOM/accessibility proof (`25` lines) to `docs/qa/KAN-926/dom-a11y-verification.txt`.
4. Captured verbatim `pnpm --dir kanban/web run typecheck && pnpm --dir kanban/web run lint && pnpm --dir kanban/web run build && uv run python -m scripts.check_no_dashes --all` (`31` lines, zero synthetic headers, ending with `EXIT_CODE: 0`) in `docs/qa/KAN-926/build-check.txt`.
5. Regenerated complete `docs/qa/KAN-926/git-diff.patch` against pre-KAN-926 parent `5950ee3f3` across all 6 touched files (excluding `docs/qa/`; also reflects subsequent merged `KAN-928` priority-icon and `KAN-932` email-handle hunks on `BoardCard.tsx` and `AssigneesRow.tsx`).

## Turn-1 Primary Source Files (299 summed lines)

| File | Range | Lines | DoD Clause & Verified Evidence |
| :--- | :--- | :---: | :--- |
| `kanban/web/src/features/board/BoardCard.tsx` | `L133-L154` | 22 | `export function normalizeHandle(handle: string)` trims and strips `/^@+/`; `getAssigneeLabel` and `getUserHandle` skip empty-after-strip values. |
| `kanban/web/src/features/board/BoardCard.tsx` | `L620-L636` | 17 | Agent detection (`is_agent === true \|\| type === 'AGENT'`), `display_name` label, normalized `(@handle)` tooltip. |
| `kanban/web/src/features/board/BoardCard.tsx` | `L651-L659` | 9 | User chip renders `@{userHandle}` and passes `normalizeHandle(a.handle) \|\| undefined` to `UserAvatar`. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L27-L38` | 12 | `export function normalizeHandle(handle: string)` and `export function isAgentPrincipal`. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L206-L227` | 22 | Computes `cleanHandle`, `data-testid="assignee-principal-..."` fallback (zero `@@`), `pillLabel`, and `removeTarget`. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L238-L248` | 11 | Renders pill text and `aria-label="Remove ${removeTarget}"` (verified live as `Remove @alex_rivera`, `Remove @qasentinelbot`). |
| `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` | `L13-L35` | 23 | `export function normalizeHandle(handle: string)`, `export function isAgentPrincipal`, and `formatPrincipalHandle`. |
| `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` | `L36-L50` | 15 | `formatPrincipal` handles `redacted`, `AGENT` `display_name`, and normalized `@handle` / `'Unknown'`. |
| `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` | `L81-L85` | 5 | Override modal submit strips leading `@+` via `normalizeHandle(newCreator)`. |
| `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` | `L128-L149` | 22 | Renders agent `<EmojiHint>` or `<UserAvatar>` with normalized handle and `data-testid="creator-handle"`. |
| `kanban/web/src/features/board/BoardCard.test.tsx` | `L802-L824` | 23 | Unit tests for `@alex_rivera`, `@@double_at`, `plain_user`, and `'   @@   '` recovery. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.test.tsx` | `L519-L541` | 23 | Assertions for `assignee-principal-*`, `Remove @alex_rivera`, string `@@string_double`, zero `@@`. |
| `kanban/web/src/features/drawer-rail/CreatedByRow.test.tsx` | `L238-L259` | 22 | Assertions for `@alex_rivera` and `@@double_at` creator handle normalization. |
| `docs/qa/KAN-926/dom-a11y-verification.txt` | `L1-L25` | 25 | Live Playwright DOM & a11y proof: `double_at_occurrences: 0`, `reconnecting_toast_count: 0`, `rail_horizontal_overflow_px: 0`, `assignees_row_overflow_px: 0`, exact `aria-label` and `data-testid` values. |
| `docs/qa/KAN-926/unit-test-results.txt` | `L15-L31` | 17 | Verbatim Vitest summary, v8 coverage, and `EXIT_CODE: 0` (51/51 passed, 0 `act(...)` warnings; 100% Stmts / 95.48% Branch / 100% Funcs / 100% Lines). |
| `docs/qa/KAN-926/build-check.txt` | `L1-L31` | 31 | Verbatim stdout for `typecheck`, `lint`, `build`, and `scripts.check_no_dashes --all` ending with `EXIT_CODE: 0`. |

## Additional Proof Artifacts

- `docs/qa/KAN-926/git-diff.patch` (`1196` lines): Complete diff across the 6 target files against pre-KAN-926 commit `5950ee3f3` (excludes `docs/qa/`).
- `docs/qa/KAN-926/screenshots/`: Four `1440x900` Light/Dark screenshots (`01-board-light.png`, `01-board-dark.png`, `02-drawer-kan1-light.png`, `02-drawer-kan1-dark.png`) showing all 4 assignee chips unclipped with zero `@@` leaks.

## Out-of-Scope Pre-Existing Observations

- Pre-existing `AssigneesRow.tsx` `<div role="button">` Space handler does not call `e.preventDefault()`.
- Pre-existing `IssueSurface.tsx` `placeholderData` can crash `AssigneesRow` when opening `?peek=<key>` from a cached board list item whose `assignees` entries use flat `BoardAssignee` objects instead of `{ id, kind: 'principal', principal: {...} }`.
