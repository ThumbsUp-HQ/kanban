# UI Specialist Review (KAN-924)

Reviewer: ui-rev-924 (read-only ui-designer / ux-architect role, board seq #26)
Verdict: **APPROVED**

1. **Fail-closed helpers - PASS**
   - `kanban/web/src/features/drawer/permissions.ts:24-38` (`canModifyIssueField`) and `48-79` (`hasIssuePermission`) both return `false` when `!issue` or neither `editable_fields`/`issue_permissions` nor `capabilities` is an array (`lines 37, 78`).
   - `'VIEWER'` included alongside `'VIEW'` and `'EDIT'` for `issue:view` / `field:view*` (`permissions.ts:60-66`).

2. **Zero fabricated capability fallbacks - PASS**
   - `kanban/web/src/features/drawer/IssueSurface.tsx:210-249` (`normalizeIssueDetail`): early return requires `Array.isArray(candidate.capabilities)` (`line 214`); normalized path uses `candidate.capabilities ?? []` (`line 248`).
   - `IssueSurface.tsx:1126-1129`: `canTransition`, `canEdit`, `canComment`, `canAssign` derive strictly from `hasIssuePermission` / `canModifyIssueField`; `currentUserCapabilities` prop removed from `<IssueHeader>` (`IssueSurface.tsx:1819-1826`).
   - `kanban/web/src/features/drawer/IssueHeader.tsx:53-59`: uses `currentUserCapabilities ?? issue.capabilities ?? []` via `hasIssuePermission(..., 'issue:transition')`. Explicit `issue_permissions` override preserved when `currentUserCapabilities` is omitted (`IssueHeader.test.tsx:697-713`).
   - `git grep -n "EDIT.*TRANSITION" -- kanban/web/src/features/drawer/` matches only test files.

3. **Read-only rendering & mutation control gating - PASS (precision note)**
   - Summary: `SummaryField.tsx:206` gates `Edit summary` on `canModifyIssueField(issue, 'summary')`; renders static `<h1>` otherwise.
   - Description: `IssueSurface.tsx:1557` (`proseBody`), `1778` (`split-edit-btn`), `2131` (`split-section-description`) gated on `canEdit`.
   - State controls: `IssueHeader.tsx:199-221` (`header-state-select` / `header-state-badge`), `IssueSurface.tsx:1303-1320` (`proseBody` quick props), `1887-1906` (`split` quick props), and `2253-2270` (`split-state-select` / `split-state-badge`) all gated on `canTransition` with static `<StateBadge>` fallback.
   - Rework breaker reset: `IssueSurface.tsx:1217, 1847` gated on `canTransition`.
   - Assign buttons: `IssueSurface.tsx:2271` (`split-assign-btn`) and `2391` (`split-assign-to-me-btn`) gated on `canAssign`.
   - Add comment button: `IssueSurface.tsx:2212` (`split-add-comment-btn`) gated on `canComment`.
   - *Note (intended semantics, non-blocking):* For `['VIEW', 'COMMENT']`, `canComment` is `true` (`permissions.ts:67-69`), so `split-add-comment-btn` is hidden for `['VIEW']` and `capabilities: undefined`, and remains visible for `['VIEW', 'COMMENT']` in `split` mode (while all edit/transition/assign/reset controls remain hidden for all three).

4. **Positive path - PASS**
   - `['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']` verified in `IssueHeader.test.tsx:683-695` (`header-state-select`) and `IssueSurface.test.tsx:3183-3210` (`Edit summary`, `Edit description`, `header-state-select`, `quick-props-state-select`).

5. **Accessibility & unit test quality - PASS**
   - Zero inline `style=` additions in `git diff -- kanban/web/src/features/drawer/` (only pre-existing `IssueSurface.tsx:2292` remains).
   - ARIA labels clean across controls (`Workflow State`, `Quick State`, `State selector`, `Edit description`, `Edit summary`, `Add comment`, `Assign issue`).
   - Per `docs/qa/KAN-924/unit-test-results.txt`: 17/17 files, 327/327 tests passing; aggregate coverage `98.97% Stmts / 95.42% Branch / 99.41% Funcs / 99.59% Lines` (`permissions.ts`: 100%, `IssueHeader.tsx`: 100%/99.12%/100%/100%, `IssueSurface.tsx`: 98.83%/94.59%/99.34%/99.54%; uncovered branch lines `437-442, 487` are untouched).
   - *Minor note:* `IssueSurface.test.tsx:3212-3388` covers `drawer`, `split`, and `placeholderData` fail-closed paths thoroughly. Full `test:unit` re-run wasn't recorded post-fix (only the 17 affected files).
