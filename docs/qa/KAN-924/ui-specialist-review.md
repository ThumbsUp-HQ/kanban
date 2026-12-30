# UI Specialist Review: KAN-924

Ticket: KAN-924 (`[DESIGN-AUDIT-02a] Fail closed on missing capabilities in drawer permissions, IssueSurface, and IssueHeader`)
Commit Audited: `06b40340e00bf87218ab57669c703f3515f41cf2`
Verdict: APPROVED
Reviewer: `ui-designer` (Native Read-Only Specialist Gate)

## Executive Summary

Round-2 audit of `KAN-924` at commit `06b40340e00bf87218ab57669c703f3515f41cf2` (rebased onto post-`KAN-925-fix` `main`) confirms that every fail-closed RBAC requirement, read-only UI affordance across header, prose, activity, and right `PropertiesRail`, unit test coverage metric, build/lint gate, and line-range proof citation passes without defect:

1. **Fail-Closed Permission Evaluators & Surface Normalization (`permissions.ts`, `IssueSurface.tsx`, `IssueHeader.tsx`)**:
   - `canModifyIssueField` (`permissions.ts` `L23-L38`) and `hasIssuePermission` (`L48-L80`) fail closed to `false` whenever `issue`, `editable_fields` / `issue_permissions`, and `capabilities` are absent or omit the required grant, while mapping `VIEWER` alongside `VIEW` and `EDIT` strictly to `issue:view` and `field:view*`.
   - `normalizeIssueDetail` (`IssueSurface.tsx` `L214-L216`, `L247-L249`) requires `Array.isArray(candidate.capabilities)` for its early-return shortcut and defaults missing `capabilities` to `[]` (eliminating the former fail-open `['EDIT', 'TRANSITION', 'COMMENT']` fallback, including on cached list/paged `placeholderData`).
   - `IssueSurfaceContent` (`L1126-L1129`, `L1819-L1826`) and `IssueHeader` (`L53-L59`, `L233-L235`) remove the former `['EDIT', 'TRANSITION']` fallback and `currentUserCapabilities` bypass, rendering a static `<StateBadge testId="header-state-badge" />` and hiding `Edit summary`, `Edit description`, `rework-reset-btn`, `quick-props-state-select`, and split-pane mutation buttons whenever unauthorized.
2. **Cohesive Read-Only Visual Proof Across Header, Prose, Activity & `PropertiesRail` (9 Screenshots)**:
   - Re-captured post-`KAN-925-fix` desktop (`1440x900` Light/Dark) and mobile (`390x844` Light/Dark) `VIEWER` (`['VIEW', 'COMMENT']`) screenshots confirm static header `Backlog` badge, static summary and prose (zero edit pencil, zero `Edit description`), and a 100% static read-only `PropertiesRail` (zero `<select>` chevrons, zero `<input>` date borders, zero assignee/label/parent mutation buttons).
   - `viewer-view-only-no-composer-desktop-light.png` (`['VIEW']`-only) confirms `<CommentComposer>` is completely omitted and replaced by the clean read-only status card (`"You have read-only access and cannot post comments on this work item."`) above `WORKPAD`.
   - All 9 screenshots exhibit zero `"Reconnecting..."` or `"Offline"` banners and clean Light/Dark contrast.
3. **Unit Tests, Coverage, Build & Exact Line-Range Citations**:
   - `5/5` drawer test files (`127/127` tests) pass with **zero `act(...)` stderr warnings** and **`99.35%` Stmts / `95.77%` Branch / `99.41%` Funcs / `99.86%` Lines** (`permissions.ts`: `100%` all 4 metrics; `IssueHeader.tsx`: `100%` / `99.12%` / `100%` / `100%`; `IssueSurface.tsx`: `99.27%` / `95.02%` / `99.34%` / `99.84%`).
   - `typecheck`, `lint` (`--max-warnings 0`), `build`, and `check_no_dashes --all` all exit `0`.
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-924/message-to-reality-checker.md` (`344` summed Turn-1 lines `<= 350` cap) is verified within actual `wc -l`.

---

## 1. Component, RBAC & UX Architecture Audit

### 1.1 `permissions.ts` (`80` lines)
- **`canModifyIssueField` (`L23-L38`)**: Evaluates `editable_fields` first (`Array.isArray(issue.editable_fields)`), falls back to `capabilities` (`EDIT` or `ADMIN`), and fails closed (`return false;`) when neither is provided.
- **`hasIssuePermission` (`L48-L80`)**: Evaluates `issue_permissions` first, maps legacy `capabilities` (`ADMIN`, `VIEW`/`VIEWER`/`EDIT` for `issue:view` and `field:view*`, `COMMENT`/`EDIT` for `issue:comment`, `TRANSITION`/`EDIT` for `issue:transition`, `DELETE`/`ADMIN` for `issue:delete`, and `EDIT` for remaining mutation keys), and fails closed (`return false;`) when absent.

### 1.2 `IssueSurface.tsx` (`2619` lines) & `IssueHeader.tsx` (`299` lines)
- **Normalization & Placeholder Safety (`IssueSurface.tsx` `L214-L216`, `L247-L249`)**: Partial list/board cache items lacking `capabilities` no longer bypass normalization or inherit synthetic edit/transition capabilities; they normalize `capabilities` to `[]` so `placeholderData` renders strictly read-only until the full `GET /api/v1/issues/{key}` response arrives.
- **Unified Capability Gates (`IssueSurface.tsx` `L1126-L1129`)**:
  - `canTransition = hasIssuePermission(currentIssue, 'issue:transition')` gates `IssueHeader` state `<select>`, mobile `quick-props-state-select`, `split-state-select`, and `rework-reset-btn` (`L1217`, `L1846`).
  - `canEdit = canModifyIssueField(currentIssue, 'description')` gates `Edit description` (`L1556`, `L2130`) and `split-edit-btn` (`L1778`), while `SummaryField.tsx` (`L205`) independently gates `Edit summary` on `canModifyIssueField(issue, 'summary')`.
  - `canComment = hasIssuePermission(currentIssue, 'issue:comment')` gates `split-add-comment-btn` (`L2211`) and `<CommentComposer>` in `ActivitySection.tsx` (`L667`), displaying `data-testid="activity-readonly-banner"` when comment permission is absent.
  - `canAssign = canModifyIssueField(currentIssue, 'assignees')` gates `split-assign-btn` (`L2271`) and `split-assign-to-me-btn` (`L2391`).
- **Header State Affordance (`IssueHeader.tsx` `L53-L59`, `L209-L235`)**: Renders interactive `<select data-testid="header-state-select">` only when `canTransition` is `true`, and renders static `<StateBadge state={activeHeaderState} testId="header-state-badge" />` with zero dropdown chevron when `canTransition` is `false`.

---

## 2. Visual Inspection of All 9 Screenshots (`docs/qa/KAN-924/screenshots/`)

| Screenshot | Viewport, Theme & Role | Status | Visual Findings |
| --- | --- | --- | --- |
| `viewer-readonly-desktop-light.png` | `1440x900` Light (`['VIEW', 'COMMENT']`) | **PASS** | Header shows static `Backlog` badge (zero chevron); heading has zero `Edit summary` pencil; prose has zero `Edit description` button; right `PropertiesRail` renders static `Backlog` and `Urgent` chips, static `@adam` / `Codex Agent` / `Ext: SecAudit` chips (zero `x`, zero `+ Assignee`), borderless static `2026-11-11` and `2026-11-18` (`Overdue`), static `Auth Core` and `Cycle 4: Sec [active]`, static `[KAN-100 Security Architecture Epic]` link (zero `Change`/`Clear`), and static `security` label chip. Zero `"Reconnecting..."` / `"Offline"` banners. |
| `viewer-readonly-desktop-dark.png` | `1440x900` Dark (`['VIEW', 'COMMENT']`) | **PASS** | Crisp dark-theme parity across static header badge, read-only prose, and 100% static read-only `PropertiesRail` with zero `<select>` chevrons or `<input>` borders. |
| `viewer-readonly-mobile-light.png` | `390x844` Light (`['VIEW', 'COMMENT']`) | **PASS** | Single-column mobile drawer: static `Backlog` header badge, static heading and prose, static `Priority: Urgent   Assignee: Adam Outler` quick-props row (zero state `<select>`), zero horizontal overflow. |
| `viewer-readonly-mobile-dark.png` | `390x844` Dark (`['VIEW', 'COMMENT']`) | **PASS** | Mobile dark-theme read-only drawer with crisp contrast, static `Backlog` badge, zero mutation buttons, and zero status banners. |
| `member-editable-desktop-light.png` | `1440x900` Light (`['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`) | **PASS** | Full editable comparison: interactive `Backlog` header `<select>`, `Edit summary` pencil icon, `Edit description` button, and interactive `PropertiesRail` (`State` / `Priority` / `Modules` / `Cycle` `<select>` dropdowns, `@adam x` + `+ Assignee` combobox, date inputs, `Change`/`Clear` parent buttons, `security x` + `+ Label`). |
| `member-editable-desktop-dark.png` | `1440x900` Dark (`['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`) | **PASS** | Full editable controls across Dark desktop header, prose, and `PropertiesRail` with clean dark token contrast. |
| `member-editable-mobile-light.png` | `390x844` Light (`['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`) | **PASS** | Mobile editable comparison: interactive `Backlog` header `<select>`, `Edit summary` pencil, and `Edit description` button cleanly fitted within `390px`. |
| `member-editable-mobile-dark.png` | `390x844` Dark (`['VIEW', 'COMMENT', 'EDIT', 'TRANSITION']`) | **PASS** | Mobile Dark editable comparison with interactive `Backlog` `<select>`, `Edit summary` pencil, and `Edit description` button. |
| `viewer-view-only-no-composer-desktop-light.png` | `1440x900` Light (`['VIEW']`-only) | **PASS** | Scrolled Activity timeline for `['VIEW']`-only principal: `<CommentComposer>` / `<textarea>` is completely absent and replaced by the clean bordered status banner `"You have read-only access and cannot post comments on this work item."` above `WORKPAD`, alongside static `Backlog` header badge and static read-only `PropertiesRail`. |

---

## 3. Unit Tests, Coverage, Build & Proof Packet Line-Range Audit

- **Unit Tests & Coverage (`docs/qa/KAN-924/unit-test-results.txt`, `44` lines)**:
  - `5/5` test files, `127/127` tests passed, `0` `act(...)` stderr warnings, `EXIT_CODE: 0`.
  - Combined coverage: **`99.35%` Stmts / `95.77%` Branch / `99.41%` Funcs / `99.86%` Lines** (`IssueHeader.tsx`: `100%` / `99.12%` / `100%` / `100%`; `IssueSurface.tsx`: `99.27%` / `95.02%` / `99.34%` / `99.84%`; `permissions.ts`: `100%` / `100%` / `100%` / `100%`).
- **Build, Lint & ASCII Dash Check (`docs/qa/KAN-924/build-check.txt`, `36` lines)**:
  - `typecheck`, `lint` (`eslint . --max-warnings 0`), `build`, and `uv run python -m scripts.check_no_dashes --all` all report `EXIT_CODE: 0`.
- **Proof Packet Line-Range Verification (`docs/qa/KAN-924/message-to-reality-checker.md`, `61` lines)**:
  - Summed Turn-1 Primary Source Lines: `344` (`<= 350` cap).
  - Verified every cited range against actual `wc -l`:
    - `permissions.ts` (`80` lines): `L23-L38`, `L48-L80` (`<= 80`).
    - `IssueSurface.tsx` (`2619` lines): `L214-L216`, `L247-L249`, `L1126-L1129`, `L1215-L1225`, `L1305-L1322`, `L1554-L1566`, `L1775-L1785`, `L1819-L1826`, `L1844-L1852`, `L1890-L1910`, `L2128-L2140`, `L2210-L2218`, `L2250-L2275`, `L2388-L2398` (all `<= 2619`).
    - `IssueHeader.tsx` (`299` lines): `L53-L59`, `L233-L235` (`<= 299`).
    - `IssueHeader.test.tsx` (`768` lines): `L653-L695` (`<= 768`).
    - `IssueSurface.test.tsx` (`3439` lines): `L3186-L3212`, `L3214-L3243`, `L3245-L3279`, `L3281-L3332`, `L3334-L3398` (all `<= 3439`).
    - `SummaryField.tsx` (`239` lines): `L205-L215` (`<= 239`).
    - `ActivitySection.tsx` (`692` lines): `L666-L685` (`<= 692`).
    - `permissions.test.ts` (`101` lines): `L21-L55` (`<= 101`).
    - `git-diff.patch` (`1036` lines): `L1-L1036` (`<= 1036`).
    - `unit-test-results.txt` (`44` lines): `L1-L44` (`<= 44`).
    - `build-check.txt` (`36` lines): `L1-L36` (`<= 36`).
