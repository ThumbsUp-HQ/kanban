# UI Specialist Review: KAN-926

Ticket: KAN-926 (`[DESIGN-AUDIT-03] Fix @@handle double-@ prefix leak in BoardCard, AssigneesRow, and CreatedByRow`)
Branch Commit Audited: 9167ead8b053cdfede6eaf5b14d7da16122e2730 (fix/KAN-926-r2 pre-merge head; target-file SHA-256 digests anchored in docs/qa/KAN-926/changed-files-manifest.txt)
Verdict: APPROVED
Reviewer: `ui-designer` (Native Read-Only Specialist Gate)

## Executive Summary

Round-3 audit of `KAN-926` at commit `9167ead8b053cdfede6eaf5b14d7da16122e2730` confirms that every Round-2 QA proof-packet finding has been completely resolved alongside all handle normalization, unified `AGENT` display, accessibility, right-rail containment, unit test coverage, and build/lint gates:

1. **Zero `"Reconnecting..."` Toasts & Clean Post-`KAN-932` Visual Proof (4 Screenshots)**:
   - Re-captured `1440x900` Light/Dark board (`01-board-light.png`, `01-board-dark.png`) and full-screen issue (`02-drawer-kan1-light.png`, `02-drawer-kan1-dark.png`) screenshots with stubbed WebSocket/EventSource show **zero** `"Reconnecting..."` or `"Offline"` toasts (`reconnecting_toast_count: 0`, `+ New work item` and `WORKPAD` completely unobstructed).
   - All 4 assignee chips (`@alex_rivera`, `@double_at`, `@plain_user`, and `QA Sentinel Bot`), `+ Assignee` combobox, and `Created by: @alex_rivera` wrap cleanly inside the right `PropertiesRail` (`rail_horizontal_overflow_px: 0`, `assignees_row_overflow_px: 0`) with zero `@@` anywhere (`double_at_occurrences: 0`).
2. **Exported `normalizeHandle` & Unified `AGENT` Identity (`BoardCard.tsx`, `AssigneesRow.tsx`, `CreatedByRow.tsx`)**:
   - `export function normalizeHandle(handle: string): string { return handle.trim().replace(/^@+/, ''); }` is exported verbatim in all three components, alongside `export function isAgentPrincipal` in `AssigneesRow.tsx` and `CreatedByRow.tsx`.
   - Leading `@+` prefixes are stripped across visible chip labels, `<UserAvatar>` `handle` props, `data-testid="assignee-principal-*"` attributes (`double_at_testid_count: 0`), `aria-label="Remove @*"` buttons (`Remove @alex_rivera`, `Remove @qasentinelbot`; `double_at_aria_count: 0`), combobox queries/suggestions, and admin creator-override submissions.
3. **Verbatim Transcripts, `>= 95%` Coverage & Exact Line-Range Citations**:
   - `docs/qa/KAN-926/unit-test-results.txt` (`31` lines): Verbatim `$ NO_COLOR=1 pnpm --dir kanban/web exec vitest run ... --coverage` output ending with `EXIT_CODE: 0`; `3/3` files, `51/51` tests passed, `0` `act(...)` warnings, **`100%` Stmts / `95.48%` Branch / `100%` Funcs / `100%` Lines**.
   - `docs/qa/KAN-926/build-check.txt` (`31` lines): Verbatim `typecheck`, `lint` (`eslint . --max-warnings 0`), `build`, and `scripts.check_no_dashes --all` output with zero synthetic headers, ending with `EXIT_CODE: 0`.
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-926/message-to-reality-checker.md` (`299` summed Turn-1 lines `<= 300` cap) matches exact `1`-indexed line bounds (`Lend <= wc -l`).

---

## 1. Source, Accessibility & Handle Normalization Verification

### 1.1 `BoardCard.tsx` (`754` lines)
- **Exported Helper (`L133-L135`)**: `export function normalizeHandle(handle: string): string { return handle.trim().replace(/^@+/, ''); }`.
- **User & Agent Chip Rendering (`L137-L154`, `L618-L661`)**:
  - `getAssigneeLabel` (`L137-L144`) prefers trimmed `display_name`, then `name`, then normalized `@handle`, falling back to `'Agent'` when empty-after-strip (`'   @@   '`).
  - `getUserHandle` (`L146-L154`) iterates `[a.handle, a.display_name, a.name]` through `normalizeHandle(...)`, skipping empty-after-strip strings and falling back to `'user'`.
  - Agent chip (`L620-L636`) detects `a.is_agent === true || type === 'AGENT'`, renders `<EmojiHint kind="agent" />` + `display_name` (`QA Sentinel Bot`), and sets `title="QA Sentinel Bot (@qasentinelbot)"` with zero `@@`.
  - User chip (`L649-L660`) renders `@{userHandle}` and passes `normalizeHandle(a.handle) || undefined` to `<UserAvatar />`.

### 1.2 `AssigneesRow.tsx` (`368` lines)
- **Exported Helpers (`L27-L38`)**: Exports `normalizeHandle(handle: string): string` (`L27-L29`) and `isAgentPrincipal(p: { type?: string; is_agent?: boolean }): boolean` (`L36-L38`), plus `formatHandleLabel` (`L31-L34`, preserving email-as-handle formatting from `KAN-932` without leading `@`).
- **Pill, `data-testid`, `aria-label`, & Combobox Normalization (`L59-L83`, `L135-L138`, `169-L173`, `L206-L250`, `L280-L343`)**:
  - String `@` assignees strip all leading `@+` (`L61-L73`).
  - `data-testid="assignee-principal-${cleanHandle || asg.principal.id}"` (`L226`) never leaks `@` or `@@`, falling back to `asg.principal.id` when `handle` is `'@@'`.
  - Remove button `aria-label` (`L245`) resolves cleanly to `Remove @alex_rivera`, `Remove @double_at`, `Remove @plain_user`, and `Remove @qasentinelbot`.
  - Combobox suggestion selection (`L136-L137`) submits `{ principal: normalized || item.id }`, and `hasExactMatch` (`L170-L172`) normalizes both query and suggestion handles.

### 1.3 `CreatedByRow.tsx` (`242` lines)
- **Exported Helpers & Provenance Formatting (`L13-L50`)**: Exports `normalizeHandle(handle: string): string` (`L13-L15`) and `isAgentPrincipal` (`L17-L21`). `formatPrincipal` (`L36-L50`) handles `redacted`, `AGENT` `display_name` (`QA Sentinel Bot` with `QA Sentinel Bot (@qasentinelbot)` tooltip), normalized `@handle`, and `'Unknown'` on empty-after-strip `'   @@   '`.
- **Admin Creator Override (`L81-L88`)**: `const trimmedUser = normalizeHandle(newCreator);` strips leading `@+` before validation and `onOverrideCreator` submission.

---

## 2. Visual Inspection of All 4 Screenshots (`docs/qa/KAN-926/screenshots/`)

| Screenshot | Viewport & Theme | Status | Visual Findings |
| --- | --- | --- | --- |
| `01-board-light.png` | `1440x900` Light | **PASS** | `KAN-2` (`High`, `AR @alex_rivera`, `QA Sentinel Bot`) and `KAN-1` (`Urgent`, `AR @alex_rivera`, `DA @double_at`, `PU @plain_user`, `QA Sentinel Bot`) render with crisp contrast, single `@` user handles, unified agent `display_name`, zero `@@`, and zero `"Reconnecting..."` toast (`+ New work item` unobstructed). |
| `01-board-dark.png` | `1440x900` Dark | **PASS** | Dark-mode board parity across `KAN-2` and `KAN-1` chips with crisp WCAG AA priority and assignee pills, zero `@@`, and zero `"Reconnecting..."` toast. |
| `02-drawer-kan1-light.png` | `1440x900` Light | **PASS** | Post-`KAN-932` right `PropertiesRail` wraps `AR @alex_rivera x`, `DA @double_at x`, `PU @plain_user x`, `QA Sentinel Bot x`, and `+ Assignee` combobox cleanly within the rail (`rail_horizontal_overflow_px: 0`); `Advanced Properties` shows `Created by: AR @alex_rivera` (`Change...`); `WORKPAD` is completely unobstructed (`reconnecting_toast_count: 0`). |
| `02-drawer-kan1-dark.png` | `1440x900` Dark | **PASS** | Dark-mode issue view and right `PropertiesRail` with clean chip wrapping, `Created by: AR @alex_rivera`, zero clipping, zero `@@`, and zero `"Reconnecting..."` toast. |

---

## 3. Unit Tests, Coverage, Build & Proof Packet Line-Range Audit

- **Unit Tests & Coverage (`docs/qa/KAN-926/unit-test-results.txt`, `31` lines)**:
  - Verbatim `$ NO_COLOR=1 pnpm --dir kanban/web exec vitest run ... --coverage` command on line 1, ending with `EXIT_CODE: 0` on line 31.
  - `3/3` test files, `51/51` tests passed, `0` `act(...)` stderr warnings.
  - Combined coverage: **`100%` Stmts / `95.48%` Branch / `100%` Funcs / `100%` Lines** (`BoardCard.tsx`: `100%` / `93.76%` / `100%` / `100%`; `AssigneesRow.tsx`: `100%` / `98.26%` / `100%` / `100%`; `CreatedByRow.tsx`: `100%` / `97.89%` / `100%` / `100%`).
- **Build, Lint & ASCII Dash Check (`docs/qa/KAN-926/build-check.txt`, `31` lines)**:
  - Verbatim `$ pnpm --dir kanban/web run typecheck && pnpm --dir kanban/web run lint && pnpm --dir kanban/web run build && uv run python -m scripts.check_no_dashes --all` output ending with `EXIT_CODE: 0` (zero synthetic headers, `0` ESLint warnings).
- **Proof Packet Line-Range Verification (`docs/qa/KAN-926/message-to-reality-checker.md`, `46` lines)**:
  - Summed Turn-1 Primary Source Lines: `299` (`<= 300` cap).
  - Verified every cited range against actual `wc -l`:
    - `BoardCard.tsx` (`754` lines): `L133-L154`, `L620-L636`, `L651-L659` (`<= 754`).
    - `AssigneesRow.tsx` (`368` lines): `L27-L38`, `L206-L227`, `L238-L248` (`<= 368`).
    - `CreatedByRow.tsx` (`242` lines): `L13-L35`, `L36-L50`, `L81-L85`, `L128-L149` (`<= 242`).
    - `BoardCard.test.tsx` (`1000` lines): `L802-L824` (`<= 1000`).
    - `AssigneesRow.test.tsx` (`741` lines): `L519-L541` (`<= 741`).
    - `CreatedByRow.test.tsx` (`347` lines): `L238-L259` (`<= 347`).
    - `dom-a11y-verification.txt` (`25` lines): `L1-L25` (`<= 25`).
    - `unit-test-results.txt` (`31` lines): `L15-L31` (`<= 31`).
    - `build-check.txt` (`31` lines): `L1-L31` (`<= 31`).

## Wave 3 UI/UX Specialist Re-Audit (81385cb6d)

APPROVED - AssigneesRow.tsx (L175-199) normalizes free-text assignee remove aria-label via formatHandleLabel(normalizeHandle(asg.free_text)) || 'external assignee'; AssigneesRow.test.tsx verifies @@foo -> Remove @foo and @@ -> Remove external assignee (zero @@).
