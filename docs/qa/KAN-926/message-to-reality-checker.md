# Verification Handoff - KAN-926 (Round 3 Bounce Polish)

Ticket: **KAN-926** (`[DESIGN-AUDIT-03] Fix @@handle double-@ prefix leak in BoardCard, AssigneesRow, and CreatedByRow`)
Branch: `fix/kan926-r2` (rebased cleanly onto `main` at `17739c133`)
Specialist Reviews:
- API Specialist (`docs/qa/KAN-926/api-specialist-review.md`): `N/A - UI-Only Ticket`
- UI Specialist (`docs/qa/KAN-926/ui-specialist-review.md`): Left ready for fresh replacement by coordinator / `Wave UI Designer` against merged HEAD.

## Exact Target File Line Counts

- `kanban/web/src/features/board/BoardCard.tsx`: **834** lines
- `kanban/web/src/features/drawer-rail/AssigneesRow.tsx`: **371** lines
- `kanban/web/src/features/drawer-rail/CreatedByRow.tsx`: **242** lines

## Handoff Summary

1. **Handle Normalization & `free_text` `aria-label` Fix:**
   - `export function normalizeHandle(handle: string): string` trims and strips leading `/^@+/` in `BoardCard.tsx:139-160`, `AssigneesRow.tsx:27-38`, and `CreatedByRow.tsx:13-50`.
   - `AssigneesRow.tsx:177-205` normalizes `asg.free_text` with leading `@+` via `removeTarget` (`@@foo` -> `aria-label="Remove @foo"`, `@@` -> `aria-label="Remove external assignee"`), matching the principal branch (`AssigneesRow.tsx:223` / `:247`). Non-`@`-prefixed free-text labels remain unchanged.
   - `AssigneesRow.test.tsx:543-567` asserts `free_text: "@@foo"` (`Remove @foo` + click callback) and `free_text: "@@"` (`Remove external assignee`, zero `@@`).
   - `BoardCard.tsx` has **no remove-assignee button** (`aria-label` appears only on `L103`, `L533`, `L576`, `L591`, `L748`). Assignee removal lives solely in `AssigneesRow.tsx`, where `aria-label="Remove @alex_rivera"` is tested at `AssigneesRow.test.tsx:520` and verified live in `docs/qa/KAN-926/dom-a11y-verification.txt`.
2. **Unit Tests & Coverage (`docs/qa/KAN-926/unit-test-results.txt`, ends with `EXIT_CODE: 0`):**
   - `BoardCard.test.tsx` (27 tests), `AssigneesRow.test.tsx` (18 tests), `CreatedByRow.test.tsx` (9 tests): **3/3 files, 54/54 passed, 0 failures**.
   - Coverage (v8): **98.06% Stmts / 95.34% Branch / 95.12% Funcs / 97.99% Lines** (`AssigneesRow.tsx`: 100% / 98.31% / 100% / 100%; `CreatedByRow.tsx`: 100% / 97.89% / 100% / 100%; `BoardCard.tsx`: 96.59% / 93.62% / 91.11% / 96.46%).
3. **Build, Lint, Typecheck & Dash Hygiene (`docs/qa/KAN-926/build-check.txt`, explicit `EXIT_CODE: 0` after every command):**
   - `pnpm --dir kanban/web run typecheck` -> `EXIT_CODE: 0`
   - `pnpm --dir kanban/web run lint` (`eslint . --max-warnings 0`) -> `EXIT_CODE: 0`
   - `pnpm --dir kanban/web run build` -> `EXIT_CODE: 0`
   - `uv run python -m scripts.check_no_dashes --all` -> `EXIT_CODE: 0`
4. **Cross-Device Screenshots (8 PNGs, Desktop + Tablet + Mobile, Light + Dark):**
   - Desktop `1440x900`:
     - `docs/qa/KAN-926/screenshots/01-board-light.png`
     - `docs/qa/KAN-926/screenshots/01-board-dark.png`
     - `docs/qa/KAN-926/screenshots/02-drawer-kan1-light.png`
     - `docs/qa/KAN-926/screenshots/02-drawer-kan1-dark.png`
   - Tablet `768x1024` (captured against rebased HEAD `17739c133`, visually inspected):
     - `docs/qa/KAN-926/screenshots/03-drawer-kan1-tablet-768x1024-light.png`
     - `docs/qa/KAN-926/screenshots/03-drawer-kan1-tablet-768x1024-dark.png`
   - Mobile `390x844` (captured against rebased HEAD `17739c133`, visually inspected):
     - `docs/qa/KAN-926/screenshots/04-drawer-kan1-mobile-390x844-light.png`
     - `docs/qa/KAN-926/screenshots/04-drawer-kan1-mobile-390x844-dark.png`
   - All 4 new cross-device captures confirm: `double_at=0`, `testid_double_at=0`, `aria_double_at=0`, `reconnecting=0`, `rail_horizontal_overflow_px=0`, `assignees_row_overflow_px=0`, `doc_overflow_px=0`, `console_errors=0`, `page_errors=0`.
