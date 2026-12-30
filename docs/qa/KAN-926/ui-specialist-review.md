# UI Specialist Review - KAN-926

- **Ticket**: `KAN-926` (`[DESIGN-AUDIT-03] Fix @@handle double-@ prefix leak in BoardCard, AssigneesRow, and CreatedByRow`)
- **Reviewer**: `ui-designer` (Native Read-Only Custom Subagent)
- **Worktree Audited**: `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan926-d1080f08`
- **Verdict**: **APPROVED**

---

## 1. Executive Summary

Audited the commit-scoped diff (`docs/qa/KAN-926/git-diff.patch`), component implementations (`BoardCard.tsx`, `AssigneesRow.tsx`, `CreatedByRow.tsx`), unit test suites and coverage (`docs/qa/KAN-926/unit-test-results.txt`, `docs/qa/KAN-926/build-check.txt`), forensic handoff line references (`docs/qa/KAN-926/message-to-reality-checker.md`), and all four 1440x900 Light/Dark Playwright screenshots (`docs/qa/KAN-926/screenshots/`).

All leading `@+` handle normalization paths, `aria-label` remove button strings (`Remove @alex_rivera`), `data-testid` attributes, combobox suggestion and exact-match behaviors, and unified `AGENT` `display_name` rendering with normalized `(@handle)` tooltips operate consistently with zero `@@` prefix leaks in DOM text, attributes, or visual surfaces.

---

## 2. Component & Accessibility Audit

### 2.1 `kanban/web/src/features/board/BoardCard.tsx` (712 lines total)
- **Leading `@+` Normalization (`BoardCard.tsx:92-113`, `BoardCard.tsx:607-618`)**:
  - `normalizeHandle(raw)` trims whitespace and strips `/^@+/`.
  - `getUserHandle(a)` iterates `[a.handle, a.display_name, a.name]` and skips candidates that become empty after stripping `@+` (so `'   @@   '` with `display_name: 'Recovered Name'` resolves to `'Recovered Name'` rather than falling prematurely to `'user'` or rendering `'@@'`).
  - User chips render `<span>@{userHandle}</span>` (guaranteed single `@`) and pass `handle={a.handle ? normalizeHandle(a.handle) || undefined : undefined}` to `UserAvatar`.
- **Unified `AGENT` Display (`BoardCard.tsx:96-103`, `BoardCard.tsx:578-593`)**:
  - Detects both `a.is_agent === true` and `type === 'AGENT'`.
  - `getAssigneeLabel(a)` prioritizes trimmed `display_name`, then `name`, then normalized `@handle`, then `'Agent'`.
  - Renders `<EmojiHint kind="agent" label={agentTooltip} />` paired with `<span>{agentName}</span>` and `title={agentTooltip}` formatted as `QA Sentinel Bot (@qasentinelbot)` when `normalizedHandle` is present and distinct from `agentName`.

### 2.2 `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` (355 lines total)
- **String & Principal Normalization (`AssigneesRow.tsx:27-33`, `AssigneesRow.tsx:55-68`, `AssigneesRow.tsx:199-240`)**:
  - Legacy string assignees starting with `@` (including `'@@string_double'`) are trimmed and passed through `normalizeHandle`, storing a clean `handle` without leading `@`.
  - Principal pills compute `cleanHandle = normalizeHandle(asg.principal.handle)` and `formattedHandle = cleanHandle ? '@' + cleanHandle : ''`.
  - `UserAvatar` receives `handle={cleanHandle || undefined}` so initials generation never ingests `@`.
- **Accessible `aria-label` & Clean `data-testid` (`AssigneesRow.tsx:210-238`)**:
  - `data-testid` uses `assignee-principal-${cleanHandle || asg.principal.id}`, eliminating `assignee-principal-@handle` and `assignee-principal-@@` attribute leaks and falling back cleanly to `asg.principal.id` when a handle consists solely of `@` characters.
  - Remove button `aria-label` uses `Remove ${removeTarget}` where `removeTarget = formattedHandle || pillLabel`, producing `Remove @alex_rivera` for standard principals and falling back to `pillLabel` (`Remove Name Only` / `Remove Agent`) when `formattedHandle` is empty.
- **Combobox & Unified `AGENT` Suggestions (`AssigneesRow.tsx:130-132`, `AssigneesRow.tsx:162-165`, `AssigneesRow.tsx:273-329`)**:
  - `handleSelectSuggestion` normalizes `item.handle` before invoking `onAddAssignee({ principal: normalized || item.id })`.
  - `hasExactMatch` compares `normalizeHandle(s.handle).toLowerCase()` against `normalizeHandle(trimmedQuery).toLowerCase()`, suppressing redundant free-text prompts whether the user types `alex_rivera` or `@alex_rivera`.
  - `isAgentPrincipal` unifies `type === 'AGENT'` and `is_agent === true` across both assigned pills and dropdown suggestion rows, rendering `display_name` as primary label, normalized `@handle` as secondary label/tooltip (`QA Sentinel Bot (@qasentinelbot)`), and `<EmojiHint kind="agent" />`. Non-agent suggestions with an empty-after-strip handle render `itemDisplayName` once without duplicating it or emitting a bare `@`.

### 2.3 `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` (242 lines total)
- **Provenance & Override Handle Normalization (`CreatedByRow.tsx:13-50`, `CreatedByRow.tsx:66-73`, `CreatedByRow.tsx:83`)**:
  - `formatPrincipal` and `formatPrincipalHandle` strip `/^@+/` across both string and object `CreatorSummary` inputs, check `p.redacted` prior to agent formatting, and return `'Unknown'` when a handle reduces to empty string (`'   @@   '`).
  - Admin creator-override submission (`CreatedByRow.tsx:83`) uses `normalizeHandle(newCreator)` so multi-`@` inputs (`'@@sarah'`) submit `'sarah'` cleanly.
- **Unified `AGENT` Creator Rendering (`CreatedByRow.tsx:45-47`, `CreatedByRow.tsx:67-71`, `CreatedByRow.tsx:130-153`)**:
  - `AGENT` creators render `<EmojiHint kind="agent" label={currentCreatorTooltip ?? 'Autonomous agent'} />` alongside `display_name` (`QA Sentinel Bot`) and `title="QA Sentinel Bot (@qasentinelbot)"`, while human creators render `<UserAvatar>` with normalized `handle`.

---

## 3. Verification Handoff Line-Range Audit

Verified every `file:Lstart-Lend` citation in `docs/qa/KAN-926/message-to-reality-checker.md` against actual file line counts in the worktree:

| File | Actual Line Count | Cited Ranges in `message-to-reality-checker.md` | Status |
| :--- | :---: | :--- | :---: |
| `kanban/web/src/features/board/BoardCard.tsx` | 712 | `92-113`, `578-592`, `607-618` | PASS (all within 1-712 and exact) |
| `kanban/web/src/features/drawer-rail/AssigneesRow.tsx` | 355 | `27-33`, `31-33`, `56-68`, `131-132`, `162-165`, `199-229`, `199-236`, `274-328`, `284-294` | PASS (all within 1-355 and exact) |
| `kanban/web/src/features/drawer-rail/CreatedByRow.tsx` | 242 | `13-50`, `66-73`, `83`, `130-150` | PASS (all within 1-242 and exact) |
| `kanban/web/src/features/board/BoardCard.test.tsx` | 967 | `802-966` | PASS (within 1-967 and exact) |
| `kanban/web/src/features/drawer-rail/AssigneesRow.test.tsx` | 639 | `452-638` | PASS (within 1-639 and exact) |
| `kanban/web/src/features/drawer-rail/CreatedByRow.test.tsx` | 347 | `238-346` | PASS (within 1-347 and exact) |

Test and build artifacts (`unit-test-results.txt`: 49/49 tests passing, 100% Stmts / 95.33% Branch / 100% Funcs / 100% Lines; `build-check.txt`: exit-0 across `typecheck`, `lint`, `build`, and `check_no_dashes`) are consistent and clean.

---

## 4. Visual & Theme Inspection (1440x900 Light & Dark Screenshots)

1. **`docs/qa/KAN-926/screenshots/01-board-light.png` (Light Board)**:
   - `KAN-2` (`Todo`) displays `[High]`, `[AR] @alex_rivera`, and `[robot] QA Sentinel Bot` with balanced chip padding, crisp avatar initials (`AR`), and clear visual hierarchy.
   - `KAN-1` (`In Progress`) displays `[Urgent]`, `[AR] @alex_rivera`, `[DA] @double_at`, `[PU] @plain_user`, and `[robot] QA Sentinel Bot` wrapped cleanly across rows inside the card container with zero `@@` prefixes.
2. **`docs/qa/KAN-926/screenshots/01-board-dark.png` (Dark Board)**:
   - Dark surface elevation and chip contrast meet WCAG AA legibility standards across priority pills, avatar circles, `@handle` labels, and `QA Sentinel Bot` agent chips. Zero `@@` prefixes.
3. **`docs/qa/KAN-926/screenshots/02-drawer-kan1-light.png` (Light Issue Drawer - `KAN-1`)**:
   - Properties Rail `Assignees` row renders `[AR] @alex_rivera x` and normalized `[DA] @do...` with single `@` prefix. (Note: horizontal overflow clipping on multi-pill rows in the desktop Properties Rail is pre-existing CSS outside KAN-926 scope and tracked separately in `KAN-932`.)
   - `Advanced Properties -> Created by` renders `[AR] @alex_rivera` + `Change...` action cleanly aligned with single `@`.
4. **`docs/qa/KAN-926/screenshots/02-drawer-kan1-dark.png` (Dark Issue Drawer - `KAN-1`)**:
   - Dark mode Properties Rail and `Advanced Properties` card preserve clear border contrast and readable typography for `[AR] @alex_rivera x` and `Created by: [AR] @alex_rivera`. Zero `@@` prefixes.

---

## 5. Final Verdict

**Verdict**: **APPROVED**
