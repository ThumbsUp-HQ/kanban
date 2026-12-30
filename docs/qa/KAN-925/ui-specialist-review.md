# UI Specialist Review: KAN-925

Verdict: APPROVED
Ticket: KAN-925 (`[DESIGN-AUDIT-02b] Fail closed on VIEWER capabilities in PropertiesRail, IssueOverflowMenu, and LinkGraphAction`)
Commit Audited: `3b50e5685d7872eb2f835352b66b4bcab49cae0a`
Reviewer: `ui-designer` (Native Read-Only Specialist Gate)

## Executive Summary

Round-2 audit confirms that all Round-1 UI Specialist findings have been completely resolved at commit `3b50e5685d7872eb2f835352b66b4bcab49cae0a`:

1. **Fail-Closed RBAC & Static Read-Only Affordance (`PropertiesRail`, `IssueOverflowMenu`, `LinkGraphAction`)**:
   - All three components normalize missing or malformed non-array `capabilities` to `[]` (`Array.isArray(...capabilities) ? ...capabilities : []`) and evaluate granular permissions via `hasIssuePermission` and `canModifyIssueField`.
   - For `VIEWER` (`['VIEW', 'COMMENT']`, `['VIEW']`, `[]`, `undefined`, or non-array payloads), `PropertiesRail` renders static read-only `<span>` values and flat non-editable chips (`prop-state-readonly`, `prop-priority-readonly`, `prop-assignees-readonly`, `prop-start-date-readonly`, `prop-due-date-readonly`, `prop-modules-readonly`, `prop-cycle-readonly`) with zero `<select>` chevrons, zero `<input>` borders, single Priority icon (zero duplicate `EmojiHint`), and `runIfAllowed(...)` guards across every mutation handler.
2. **Content-Hugging Overflow Menu & Unobstructed 11-Screenshot Visual Proof**:
   - `.overflow-menu` (`drawerActions.css` `L295-L310`) now uses `min-width: 180px; width: max-content; max-width: min(260px, calc(100vw - 24px)); z-index: 300;`, keeping single-action `VIEWER` menus (`Return to side panel` / `Open in full screen`) compact without encroaching on the `State` label at `1024x768` or `1440x900`, while allowing multi-item `MEMBER`/`PROJECT_ADMIN` menus with the `Archive` sub-label to wrap cleanly inside `260px`.
   - All 5 closed-menu desktop/tablet rail screenshots (`viewer-readonly-desktop-{light,dark}.png`, `viewer-readonly-tablet-{light,dark}.png`, `member-editable-desktop-light.png`) show 100% unobstructed `State` through `Advanced Properties` rows, paired with dedicated open-menu screenshots (`viewer-overflow-menu-desktop-light.png`, `viewer-overflow-menu-tablet-light.png`, `member-overflow-menu-desktop-light.png`), expanded mobile rail captures (`viewer-readonly-mobile-{light,dark}.png`), and `viewer-link-graph-desktop-light.png`.
3. **Exact Proof Packet Citations & Clean Test/Build Metrics**:
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-925/message-to-reality-checker.md` (`337` Turn-1 lines `<= 420` cap) matches exact `1`-indexed line bounds (`Lend <= wc -l`).
   - `3/3` test files, `77/77` tests pass with **zero `act(...)` stderr warnings** and `98.12%` Stmts / `95.19%` Branch / `99.06%` Funcs / `98.82%` Lines (`>= 95%` across all metrics), and `typecheck`, `lint` (`--max-warnings 0`), `build`, and `check_no_dashes --all` all exit `0`.

---

## 1. Component, CSS & Accessibility Verification

### 1.1 `PropertiesRail.tsx` (`763` lines) & `PropertiesRail.css` (`785` lines)
- **Fail-Closed Capability Derivation (`L137-L157`)**: Normalizes `capabilities` to `[]` when missing or non-array; computes `canTransition`, `isAdmin`, `canEditPriority`, `canEditAssignees`, `canEditDatesCycles`, `canEditParentLabels`, and `canEditCustomFields` via `hasIssuePermission` and `canModifyIssueField` (respecting `archived_at` and `pending_gate` edit locks).
- **Read-Only DOM Semantics & Accessibility (`L542-L712`)**:
  - `State` (`L542-L550`): Static `<span className="properties-rail__readonly-value properties-rail__readonly-value--chip" aria-labelledby="prop-state-label" data-testid="prop-state-readonly">` when `!canTransition` (preserving `GateStatusPill` badges for pending/rejected/approved verdicts).
  - `Priority` (`L589-L597`): Static `<span ... aria-labelledby="prop-priority-label" data-testid="prop-priority-readonly">` when `!canEditPriority` with a single icon from `formatPriorityLabel` (`L71-L79`).
  - `Assignees` (`L607-L617`): Static muted `Unassigned` (`data-testid="prop-assignees-readonly"`) when `!canEditAssignees && !hasAssignees`, or read-only `AssigneesRow` chips without `+ Assignee` combobox or `x` remove buttons when assignees exist.
  - `Start date`, `Due date`, `Modules`, `Cycle` (`L644-L712`): Borderless static `<span>` values (`aria-labelledby` linked to each row's `prop-*-label` span, preserving `overdue-badge` on past-due active issues and honoring `modulesEnabled` / `cyclesEnabled` feature flags).
- **Mutation Guards (`L318-L468`)**: All 10 mutation handlers are wrapped in `runIfAllowed(...)` (`L95-L101`) so programmatic calls cannot fire network requests without capability authorization.
- **Design System Token Usage (`PropertiesRail.css` `L158-L185`)**: `.properties-rail__readonly-value` (`background: transparent; border: none; cursor: default; overflow-wrap: break-word;`), `--chip` (`background-color: var(--bg-surface-raised); border: 1px solid var(--border-subtle);`), and `--muted` (`color: var(--fg-muted);`) use semantic tokens with zero inline `style={{}}`.

### 1.2 `IssueOverflowMenu.tsx` (`250` lines), `LinkGraphAction.tsx` (`387` lines), & `drawerActions.css` (`660` lines)
- **`IssueOverflowMenu.tsx` (`L42-L46`, `L120-L129`, `L236-L247`)**: Fails closed on `capabilities`; gates `canCopy`, `canArchive`, `canDelete`, `handleArchiveClick`, `MakeCopyDialog` (`open={canCopy && copyDialogOpen}`), and `DeleteBlastRadiusModal` (`open={canDelete && deleteModalOpen}`). Preserves keyboard navigation (`Escape`, `ArrowDown`, `ArrowUp`, `Home`, `End`) and `role="menu"` / `role="menuitem"`.
- **`LinkGraphAction.tsx` (`L61-L62`, `L130-L185`, `L283`, `L345`)**: Fails closed on `capabilities`; gates `canEdit` via `hasIssuePermission(..., 'issue:link')`; omits link delete `x` buttons and `.add-link-form` for `VIEWER` while retaining `Copy URL`, `Copy [KEY](url) (Cmd+Shift+C)`, `StudioDocLink`, and outbound/inbound link inspection (including masked restricted targets).
- **`drawerActions.css` (`L73-L84`, `L128-L141`, `L295-L310`)**: Elevates `.mute-popover`, `.link-graph-popover`, and `.overflow-menu` to `z-index: 300`, and sizes `.overflow-menu` with `min-width: 180px; width: max-content; max-width: min(260px, calc(100vw - 24px));`.
- **Zero Inline Styles**: Confirmed zero `style={{}}` occurrences across `PropertiesRail.tsx`, `IssueOverflowMenu.tsx`, and `LinkGraphAction.tsx`.

---

## 2. Visual Inspection of All 11 Screenshots (`docs/qa/KAN-925/screenshots/`)

| Screenshot | Viewport & Theme | Status | Visual Findings |
| --- | --- | --- | --- |
| `viewer-readonly-desktop-light.png` | `1440x900` Light | **PASS** | Unobstructed `VIEWER` rail: `State` (`In Progress` static chip, zero chevron), `Priority` (`High` static chip, single icon, zero chevron), `Assignees` (`@maya` chip, zero `+` or `x`), borderless static `Start date` (`2026-12-01`), `Due date` (`2026-12-31`), `Modules` (`Auth Core`), `Cycle` (`Sprint 14 [active] (4/10)`), `Parent` (`None`), and `Labels` (`security` chip, zero `+ Label`). Zero `"Reconnecting..."` banner. |
| `viewer-readonly-desktop-dark.png` | `1440x900` Dark | **PASS** | Unobstructed `VIEWER` rail in dark theme: crisp token contrast across `State` (`In Progress`), `Priority` (`High`), `Assignees` (`@maya`), dates, module, cycle, parent, and labels with zero editable affordances. |
| `viewer-readonly-tablet-light.png` | `1024x768` Light | **PASS** | Unobstructed `VIEWER` rail at `1024x768` light: all 9 rows + `Advanced Properties` cleanly aligned and static with zero horizontal overflow or clipping. |
| `viewer-readonly-tablet-dark.png` | `1024x768` Dark | **PASS** | Unobstructed `VIEWER` rail at `1024x768` dark: crisp dark-mode contrast and static read-only chips/text across every row. |
| `viewer-readonly-mobile-light.png` | `390x844` Light (Rail) | **PASS** | Expanded mobile `VIEWER` Properties Rail (`Priority` through `Advanced Properties`): static `High` chip, `@maya` chip, static dates/module/cycle/`None` parent, and static `security` label with zero `<select>`/`<input>`. |
| `viewer-readonly-mobile-dark.png` | `390x844` Dark (Rail) | **PASS** | Expanded mobile `VIEWER` Properties Rail in dark mode with crisp contrast and zero editable controls. |
| `member-editable-desktop-light.png` | `1440x900` Light | **PASS** | Unobstructed `MEMBER`/`PROJECT_ADMIN` editable rail: `#prop-state-select` (`In Progress` with chevron), `#prop-priority-select` (`High` with `EmojiHint` + chevron), `@maya x` + `+ Assignee` combobox, date inputs with calendar icons, `Modules` and `Cycle` `<select>` chevrons, `+ Add Parent`, `security x` + `+ Label`, and `Edit description` button. |
| `viewer-overflow-menu-desktop-light.png` | `1440x900` Light | **PASS** | Open `VIEWER` `IssueOverflowMenu` at `z-index: 300`: compact `180px` content-hugging popover showing only `Return to side panel` (zero `Make a copy`, `Archive`, or `Delete...`), leaving the `State` label completely unclipped on the left. |
| `viewer-overflow-menu-tablet-light.png` | `1024x768` Light | **PASS** | Open `VIEWER` `IssueOverflowMenu` at `1024x768`: compact `180px` popover cleanly elevated inside the viewport without touching the `State` label text. |
| `member-overflow-menu-desktop-light.png` | `1440x900` Light | **PASS** | Open `MEMBER`/`PROJECT_ADMIN` `IssueOverflowMenu` at `z-index: 300`: `260px` menu cleanly displaying `Make a copy`, `Return to side panel`, rule-explained disabled `Archive` (`Only completed or canceled work items can be archived`), and crimson `Delete...`. |
| `viewer-link-graph-desktop-light.png` | `1440x900` Light | **PASS** | Open `VIEWER` `LinkGraphAction` popover (`z-index: 300`): `Object Graph Guide ->`, `Copy URL`, `Copy [KEY](url) (Cmd+Shift+C)`, `BLOCKS KAN-200`, and `RELATES_TO KAN-100` with zero add-link form and zero delete buttons. |

---

## 3. Unit Tests, Coverage, Build & Proof Packet Line-Range Audit

- **Unit Tests & Coverage (`docs/qa/KAN-925/unit-test-results.txt`, `31` lines)**:
  - `3/3` test files, `77/77` tests passed, `0` `act(...)` stderr warnings, `EXIT_CODE: 0`.
  - Combined coverage: `98.12%` Stmts / `95.19%` Branch / `99.06%` Funcs / `98.82%` Lines (including `IssueOverflowMenu.test.tsx` `L290-L303` Test Case 3 for `capabilities: ['VIEW', 'EDIT']` without `'DELETE'`).
- **Build, Lint & ASCII Dash Check (`docs/qa/KAN-925/build-check.txt`, `43` lines)**:
  - `typecheck`, `lint` (`--max-warnings 0`), `build`, and `uv run python -m scripts.check_no_dashes --all` all exit `0`.
- **Proof Packet Line-Range Verification (`docs/qa/KAN-925/message-to-reality-checker.md`, `62` lines)**:
  - Summed Turn-1 line count: `337` lines (`<= 420` cap).
  - All cited ranges verified `<= wc -l`.
