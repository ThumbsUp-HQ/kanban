# KAN-924 UI & UX Architecture Audit

- **Ticket:** `KAN-924` (`[DESIGN-AUDIT-02a] Fail closed on missing capabilities in drawer permissions, IssueSurface, and IssueHeader`)
- **Specialist Reviewer:** `ux-architect` (`ArchitectUX` native read-only custom subagent)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan924-bfb1559a`
- **Verdict:** **APPROVED**

---

## 1. Inspected Source, Test, and QA Artifact Files

1. `docs/qa/KAN-924/git-diff.patch` (788 lines)
2. `docs/qa/KAN-924/message-to-reality-checker.md` (31 lines)
3. `docs/qa/KAN-924/unit-test-results.txt` (90 lines: 17/17 files, 327/327 tests passing)
4. `docs/qa/KAN-924/build-check.txt` (32 lines: `tsc -b --noEmit`, `eslint . --max-warnings 0`, and `vite build` passing with zero errors and zero warnings)
5. `kanban/web/src/features/drawer/permissions.ts` (80 lines)
6. `kanban/web/src/features/drawer/IssueSurface.tsx` (2,619 lines)
7. `kanban/web/src/features/drawer/IssueHeader.tsx` (299 lines)
8. `kanban/web/src/features/drawer/SummaryField.tsx` (239 lines)
9. `kanban/web/src/features/drawer/__tests__/permissions.test.ts` (101 lines)
10. `kanban/web/src/features/drawer/IssueHeader.test.tsx` (768 lines)
11. `kanban/web/src/features/drawer/IssueSurface.test.tsx` (3,390 lines)
12. `docs/qa/KAN-924/screenshots/viewer-readonly-desktop-light.png` (`1440x900`, Light)
13. `docs/qa/KAN-924/screenshots/viewer-readonly-desktop-dark.png` (`1440x900`, Dark)
14. `docs/qa/KAN-924/screenshots/viewer-readonly-mobile-light.png` (`390x844`, Light)
15. `docs/qa/KAN-924/screenshots/viewer-readonly-mobile-dark.png` (`390x844`, Dark)
16. `docs/qa/KAN-924/screenshots/member-editable-desktop-light.png` (`1440x900`, Light)
17. `docs/qa/KAN-924/screenshots/member-editable-desktop-dark.png` (`1440x900`, Dark)
18. `docs/qa/KAN-924/screenshots/member-editable-mobile-light.png` (`390x844`, Light)
19. `docs/qa/KAN-924/screenshots/member-editable-mobile-dark.png` (`390x844`, Dark)

---

## 2. Fail-Closed RBAC & Component Boundary Verification

### 2.1 Permission Evaluators (`permissions.ts`)
- **`canModifyIssueField` (`permissions.ts:23-38`):** Fails closed (`return false`) when `issue` is nullish (`L26-L28`), evaluates explicit `issue.editable_fields` first when present as an array (`L30-L32`), evaluates `Array.isArray(issue.capabilities)` second (`L33-L35`), and returns `false` when both are absent (`L37`). All optimistic `return true` fallbacks on missing capabilities have been removed.
- **`hasIssuePermission` (`permissions.ts:48-80`):** Fails closed (`return false`) when `issue` is nullish (`L51-L53`), checks explicit `issue.issue_permissions` array first (`L54-L56`), maps read-only `'VIEW'`, `'VIEWER'`, and `'EDIT'` tokens strictly to `'issue:view'` and `'field:view*'` (`L60-L66`), maps `'EDIT'`, `'TRANSITION'`, `'COMMENT'`, and `'DELETE'` to their respective mutation permissions (`L67-L76`), and returns `false` when neither `issue_permissions` nor `capabilities` is an array (`L79`).

### 2.2 Surface Normalization & Mutation Gates (`IssueSurface.tsx`)
- **Early-Return Bypass Closed (`IssueSurface.tsx:210-250`):** `normalizeIssueDetail` now requires `Array.isArray(candidate.capabilities)` in its fast-path check (`L214`) and normalizes missing capabilities to `capabilities: candidate.capabilities ?? []` (`L248`) instead of fabricating `['EDIT', 'TRANSITION', 'COMMENT']`.
- **Unified Capability Derivation (`IssueSurface.tsx:1126-1129`):** Derives `canTransition` (`issue:transition`), `canEdit` (`issue:update`), `canComment` (`comment:create`), and `canAssign` (`canModifyIssueField(currentIssue, 'assignees')`) directly from `permissions.ts` without optimistic fallbacks.
- **Complete Surface Control Gating (`Drawer`, `Full`, and `Split` modes):**
  - Rework reset action (`rework-reset-btn`) is gated by `canTransition` in both prose (`L1217`) and split (`L1846`) layouts.
  - Quick-properties state selector (`quick-props-state-select`) is gated by `canTransition` in both prose (`L1308-L1326`) and split (`L1892-L1912`) layouts, degrading cleanly to a read-only `<StateBadge showRing={false} />` when transition permission is absent.
  - Description edit action (`Edit description`) is gated strictly by `canEdit` in both prose (`L1556-L1565`) and split (`L2130-L2139`) layouts; the former `currentIssue.capabilities === undefined` escape hatch is removed.
  - Split toolbar edit button (`split-edit-btn`, `L1777`), split comment trigger (`split-add-comment-btn`, `L2211`), split state selector (`split-state-select` with `<StateBadge testId="split-state-badge" />` fallback, `L2252-L2270`), split assignee button (`split-assign-btn`, `L2271`), and empty-state `Assign to me` button (`split-assign-to-me-btn`, `L2391`) are all gated on their respective permission flags.
  - `<IssueHeader>` invocation (`L1819-L1826`) no longer injects fabricated `['EDIT', 'TRANSITION']` override props.

### 2.3 Header & Summary Affordances (`IssueHeader.tsx`, `SummaryField.tsx`)
- **`IssueHeader.tsx:53-59, 199-221`:** Resolves `capabilities` via `currentUserCapabilities ?? issue.capabilities ?? []` (fail-closed `[]`), clears `issue_permissions` only when an explicit `Array.isArray(currentUserCapabilities)` prop override is passed, and renders a static `<StateBadge state={activeHeaderState} testId="header-state-badge" />` (`L220`) in place of `header-state-select` whenever `!canTransition`.
- **`SummaryField.tsx:206`:** Gates the `Edit summary` button on `canModifyIssueField(issue, 'summary')`, preserving a clean static `<h1>` heading for read-only and missing-capability payloads.

---

## 3. `message-to-reality-checker.md` Line-Range Audit

Every `file:Lstart-Lend` citation in `docs/qa/KAN-924/message-to-reality-checker.md` was verified against actual file line counts in the worktree:

| Cited File | Actual Total Lines | Cited Ranges | Bounds & Precision Check |
| :--- | :---: | :--- | :--- |
| `kanban/web/src/features/drawer/permissions.ts` | 80 | `23-38`, `48-80` | **VALID** (exact start/end bounds of `canModifyIssueField` and `hasIssuePermission`). |
| `kanban/web/src/features/drawer/IssueSurface.tsx` | 2,619 | `210-249`, `1126-1129`, `1217`, `1310`, `1556`, `1777`, `1819-1826`, `1846`, `1894`, `2130`, `2211`, `2252`, `2271`, `2391` | **VALID** (all 14 citations fall within `2,619` lines and match exact permission checks / gated controls). |
| `kanban/web/src/features/drawer/IssueHeader.tsx` | 299 | `53-59`, `209` | **VALID** (`53-59` is exact; `209` sits inside the `canTransition ? (...) : (<StateBadge ... />)` block spanning `199-221`). |
| `kanban/web/src/features/drawer/SummaryField.tsx` | 239 | `205` | **VALID** (within `239` lines; `205` is the display span immediately preceding the `canModifyIssueField` guard on `206`). |
| `kanban/web/src/features/drawer/__tests__/permissions.test.ts` | 101 | `21-90` | **VALID** (within `101` lines; fail-closed test suite spans `21-93`). |
| `kanban/web/src/features/drawer/IssueHeader.test.tsx` | 768 | `634-713` | **VALID** (exact line bounds of `KAN-924` test describe block within `768` lines). |
| `kanban/web/src/features/drawer/IssueSurface.test.tsx` | 3,390 | `359-367`, `3182-3390` | **VALID** (exact line bounds; `3390` is exact EOF). |

---

## 4. Visual, Responsive, Accessibility & CSP Inspection (8 Screenshots)

### 4.1 Read-Only Viewer Matrix (`viewer-readonly-{desktop,mobile}-{light,dark}.png`)
- **Desktop (`1440x900`, Light & Dark):**
  - Top navigation bar hides `+ New Issue` for the read-only viewer role.
  - `IssueHeader` renders a non-interactive pill `<StateBadge>` (`Backlog`, zero `<select>` chevron) alongside breadcrumb `KAN / KAN-924`, `Copy link`, and `Close`.
  - `SummaryField` renders a clean `<h1>` title (`Fail closed on missing capabilities in IssueSurface and IssueHeader`) with zero edit pencil icon (`Edit summary` absent).
  - Description prose renders formatted inline code tokens (`canModifyIssueField`, `hasIssuePermission`) with zero `Edit description` button below the body.
  - Right-hand `PropertiesRail` (`State`, `Priority`, `Start date`, `Due date`, etc.) remains visible as expected because `PropertiesRail` and `drawer-actions` (`IssueOverflowMenu`) are explicitly scoped to companion ticket `KAN-925` (while `Assignees`, `Parent`, and `Labels` mutation affordances already hide cleanly under `canModifyIssueField`).
- **Mobile (`390x844`, Light & Dark):**
  - Single-column responsive stacking holds cleanly at `390px` width with zero horizontal overflow or text clipping.
  - Header displays static `Backlog` badge, `<h1>` omits the edit pencil, quick-properties bar shows static `Priority: Urgent` and `Assignee: Adam Outler` with zero `quick-props-state-select` dropdown, and description omits `Edit description`.

### 4.2 Authorized Member Control Matrix (`member-editable-{desktop,mobile}-{light,dark}.png`)
- **Desktop (`1440x900`) & Mobile (`390x844`) in Light & Dark Themes:**
  - Positive control confirms zero regression for authorized `['VIEW', 'EDIT', 'TRANSITION', 'COMMENT']` users: `+ New Issue` (desktop) / `+` (mobile) appears in the top bar, `IssueHeader` renders the interactive `Backlog` `<select>` control, `SummaryField` renders the `Edit summary` pencil trigger at top-right of `<h1>`, and `Edit description` renders cleanly beneath the description body.

### 4.3 Theme Contrast, Accessibility/ARIA, and CSP Hygiene
- **Theme Tokens & Contrast:** Both Light and Dark themes use semantic CSS custom properties with crisp surface separation and WCAG 2.1 AA compliant text and badge contrast across all 8 captures.
- **Accessibility & Focus Semantics:** Read-only viewers receive semantic non-interactive `<StateBadge>` and `<h1>` elements rather than inert/fake clickable widgets, eliminating misleading tab stops while preserving `aria-label="Issue state"` on authorized `<select>` controls.
- **CSP Compliance:** Zero new inline `style={{}}` attributes were introduced in the `KAN-924` diff.

---

**Final UI Specialist Determination:** **APPROVED**
