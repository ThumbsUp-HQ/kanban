# Verification Handoff - KAN-926

Ticket: **KAN-926** (`[DESIGN-AUDIT-03] Fix @@handle double-@ prefix leak in BoardCard, AssigneesRow, and CreatedByRow`)
Branch: `feat/KAN-926`
Specialist Reviews:
- API Specialist (`docs/qa/KAN-926/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-926/ui-specialist-review.md`): **APPROVED** (`ui-rev-926`, Round 2 post-fix)

## Turn-1 Primary Source Files

| File | Range | DoD Clause & Verified Evidence |
| :--- | :--- | :--- |
| `kanban/web/src/features/board/BoardCard.tsx` | `L132-L154` | `normalizeHandle` strips `/^@+/`; `getUserHandle` skips empty-after-strip candidates so `'   @@   '` with `display_name` recovers name instead of `'@user'`. |
| `kanban/web/src/features/board/BoardCard.tsx` | `L618-L662` | Checks `a.is_agent === true \|\| type === 'AGENT'`; renders `display_name` with normalized `(@handle)` tooltip guarded against duplicates; renders `@{userHandle}` and passes `normalizeHandle(a.handle) \|\| undefined` to `UserAvatar`. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | `L27-L38`, `L56-L70`, `L129-L138`, `L167-L173`, `L205-L246` | Trims string assignees before `startsWith('@')`; `isAgentPrincipal` checks `type === 'AGENT' \|\| is_agent === true`; `data-testid` falls back to `asg.principal.id` (zero `assignee-principal-@@` leak); `aria-label="Remove @alex_rivera"`; `UserAvatar` receives `cleanHandle \|\| undefined`; `handleSelectSuggestion` sends `normalized \|\| item.id`; `hasExactMatch` strips `@+`. |
| `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` | `L13-L50`, `L66-L73`, `L83-L90`, `L130-L150` | `formatPrincipalHandle` and `formatPrincipal` normalize leading `@+`; empty-after-strip returns `'Unknown'`; `redacted` checked before `isAgentPrincipal`; override submit strips `/^@+/`; `AGENT` renders `display_name` + `<EmojiHint kind="agent" />` + `(@handle)` tooltip; `UserAvatar` receives `normalizeHandle(...) \|\| undefined`. |
| `kanban/web/src/features/board/BoardCard.test.tsx` | `L802-L835` | Unit tests covering `'@alex_rivera'`, `'@@double_at'`, `'plain_user'`, and `'   @@   '` recovery. |
| `kanban/web/src/features/drawer-rail/AssigneesRow.test.tsx` | `L580-L625` | Unit tests covering `data-testid` without `@@`, `is_agent: true` without `type`, combobox exact-match dedup, and suggestion fallback. |
| `kanban/web/src/features/drawer-rail/CreatedByRow.test.tsx` | `L238-L275` | Unit tests covering leading `@+` normalization, `'   @@   '` fallback, and override modal stripping `'@@sarah'`. |
| `docs/qa/KAN-926/unit-test-results.txt` | `L1-L2`, `L108-L123` | Raw Vitest summary and v8 coverage table (49/49 passed; All files 100% Stmts / 95.33% Branch / 100% Funcs / 100% Lines; full 123-line log on disk). |
| `docs/qa/KAN-926/build-check.txt` | `L1-L36` | Full exit-0 output for `typecheck`, `lint`, `build`, and `scripts.check_no_dashes --all`. |

## Additional Proof Artifacts

- `docs/qa/KAN-926/git-diff.patch` (`L1-L911`): Commit-scoped diff strictly against the 6 target files (`kanban/web/src/features/board/` and `kanban/web/src/features/drawer-rail/`).
- `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` (`L282-L348`): Dropdown suggestion normalization and `AGENT` rendering.
- `kanban/web/src/features/board/BoardCard.test.tsx` (`L836-L966`), `kanban/web/src/features/drawer-rail/AssigneesRow.test.tsx` (`L452-L579`, `L626-L638`), `kanban/web/src/features/drawer-rail/CreatedByRow.test.tsx` (`L276-L346`): Full remaining KAN-926 test coverage.

## Out-of-Scope Pre-Existing Observations

- In `docs/qa/KAN-926/screenshots/02-drawer-kan1-light.png` and `02-drawer-kan1-dark.png`, the right rail `Assignees` row clips pills past the right edge of the viewport (pre-existing CSS layout in `PropertiesRail.css`, outside the 6-file KAN-926 scope; `Created by` displays `[AR] @alex_rivera` cleanly, and Board cards display all 4 chips unclipped).
- Pre-existing `AssigneesRow.tsx:284-294` `<div role="button">` Space handler does not call `e.preventDefault()`.
