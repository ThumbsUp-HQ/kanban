# Verification Handoff - KAN-926

Ticket: **KAN-926** (`[DESIGN-AUDIT-03] Fix @@handle double-@ prefix leak in BoardCard, AssigneesRow, and CreatedByRow`)
Branch: `feat/KAN-926`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-926/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-926/ui-specialist-review.md`): **APPROVED** (`ui-rev-926`, Round 2 post-fix)

## Turn-1 Verification Table

| DoD Clause | File & Exact Lines | Evidence / Verification |
| :--- | :--- | :--- |
| Strip leading `@+` before prepending `@` on BoardCard | `kanban/web/src/features/board/BoardCard.tsx:92-113` | `normalizeHandle` strips `/^@+/`; `getUserHandle` skips empty-after-strip candidates so `'   @@   '` with `display_name` recovers name instead of `'@user'`. |
| BoardCard single `@handle` chips and `UserAvatar` | `kanban/web/src/features/board/BoardCard.tsx:607-618` | Renders `@{userHandle}` with normalized handle and passes `normalizeHandle(a.handle) \|\| undefined` to `UserAvatar`. |
| Unified `AGENT` display on BoardCard | `kanban/web/src/features/board/BoardCard.tsx:578-592` | Checks `a.is_agent === true \|\| type === 'AGENT'`; renders `display_name` (via `getAssigneeLabel`) with normalized `(@handle)` tooltip guarded against `displayName === normalizedHandle`. |
| Strip leading `@+` in AssigneesRow string normalization, pills, `data-testid`, `aria-label`, and combobox | `kanban/web/src/features/drawer-rail/AssigneesRow.tsx:27-33`, `56-68`, `131-132`, `162-165`, `199-236`, `274-328` | Trims string assignees before `startsWith('@')`; `data-testid` falls back to `asg.principal.id` (zero `assignee-principal-@@` leak); `aria-label="Remove @alex_rivera"`; `UserAvatar` receives `cleanHandle \|\| undefined`; `handleSelectSuggestion` sends `normalized \|\| item.id`; `hasExactMatch` strips `@+`. |
| Unified `AGENT` display in AssigneesRow pills and dropdown suggestions | `kanban/web/src/features/drawer-rail/AssigneesRow.tsx:31-33`, `199-229`, `274-328` | `isAgentPrincipal` checks `type === 'AGENT' \|\| is_agent === true`; renders `display_name` with normalized `(@handle)` tooltip and `<EmojiHint kind="agent" />`; avoids duplicate `display_name` when non-agent suggestion handle is empty after strip. |
| Strip leading `@+` and unify `AGENT` display in CreatedByRow | `kanban/web/src/features/drawer-rail/CreatedByRow.tsx:13-50`, `66-73`, `83`, `130-150` | `formatPrincipalHandle` and `formatPrincipal` normalize leading `@+`; empty-after-strip returns `'Unknown'`; `redacted` checked before `isAgentPrincipal`; override submit strips `/^@+/`; `AGENT` renders `display_name` + `<EmojiHint kind="agent" />` + `(@handle)` tooltip; `UserAvatar` receives `normalizeHandle(...) \|\| undefined`. |
| Positive, negative/boundary, and edge unit tests (>=95% coverage) | `kanban/web/src/features/board/BoardCard.test.tsx:802-966`, `kanban/web/src/features/drawer-rail/AssigneesRow.test.tsx:452-638`, `kanban/web/src/features/drawer-rail/CreatedByRow.test.tsx:238-346` | Tests `'@alex_rivera'`, `'@@double_at'`, `'plain_user'`, `'   @@   '`, `AGENT` `display_name: 'QA Sentinel Bot'` + `handle: '@qasentinelbot'`, `is_agent: true` without `type`, `data-testid` without `@@`, and override modal stripping `'@@sarah'`. Saved output in `docs/qa/KAN-926/unit-test-results.txt` (49/49 passed; All files 100% Stmts / 95.33% Branch / 100% Funcs / 100% Lines). |
| Typecheck, lint, build, and dash checks | `docs/qa/KAN-926/build-check.txt` | Full exit-0 output for `typecheck`, `lint`, `build`, and `scripts.check_no_dashes --all`. |
| Commit-scoped diff | `docs/qa/KAN-926/git-diff.patch` | Generated strictly against the 6 target files (`kanban/web/src/features/board/` and `kanban/web/src/features/drawer-rail/`). |
| Desktop 1440x900 Light & Dark screenshots | `docs/qa/KAN-926/screenshots/01-board-light.png`, `01-board-dark.png`, `02-drawer-kan1-light.png`, `02-drawer-kan1-dark.png` | Captured via local hermetic Playwright against built `kanban/web/dist` (never touching `192.168.1.101` or `k.hackedyour.info`); DOM assertions confirm `@alex_rivera`, `@double_at`, `@plain_user`, `QA Sentinel Bot`, `aria-label="Remove @alex_rivera"`, and zero `@@`. |

## Out-of-Scope Pre-Existing Observations

- In `docs/qa/KAN-926/screenshots/02-drawer-kan1-light.png` and `02-drawer-kan1-dark.png`, the right rail `Assignees` row clips pills past the right edge of the viewport (pre-existing CSS layout in `PropertiesRail.css`, outside the 6-file KAN-926 scope; `Created by` displays `[AR] @alex_rivera` cleanly, and Board cards display all 4 chips unclipped).
- Pre-existing `AssigneesRow.tsx:284-294` `<div role="button">` Space handler does not call `e.preventDefault()`.
