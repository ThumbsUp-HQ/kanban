# KAN-925 UI & UX Architecture Audit

- **Ticket:** `KAN-925` (`[DESIGN-AUDIT-02b] Fail closed on VIEWER capabilities in PropertiesRail, IssueOverflowMenu, and LinkGraphAction`)
- **Commit Audited:** `44515ad535bcdd897a16f0482b817569825b0712`
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan925-97d158e7`
- **Specialist Reviewer:** `ux-architect` (`ArchitectUX` native read-only custom subagent)
- **Verdict:** **APPROVED**

---

## 1. Inspected Source, Test, Log, and Visual Proof Artifacts

1. `docs/qa/KAN-925/git-diff.patch` (680 lines)
2. `docs/qa/KAN-925/message-to-reality-checker.md` (44 lines)
3. `docs/qa/KAN-925/unit-test-results.txt` (1,204 lines: 8/8 files, 219/219 tests passing; `97.19%` Stmts / `95.33%` Branch / `98.83%` Funcs / `98.28%` Lines, `EXIT_CODE: 0`)
4. `docs/qa/KAN-925/build-check.txt` (40 lines: `tsc -b --noEmit`, `eslint . --max-warnings 0`, `vite build`, and `scripts.check_no_dashes --all` all `EXIT_CODE: 0`)
5. `kanban/web/src/features/drawer/permissions.ts` (80 lines)
6. `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` (442 lines)
7. `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx` (250 lines)
8. `kanban/web/src/features/drawer-actions/LinkGraphAction.tsx` (387 lines)
9. `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` (1,002 lines)
10. `kanban/web/src/features/drawer-actions/IssueOverflowMenu.test.tsx` (321 lines)
11. `kanban/web/src/features/drawer-actions/LinkGraphAction.test.tsx` (854 lines)
12. `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-light.png` (`1440x900`, Light)
13. `docs/qa/KAN-925/screenshots/viewer-readonly-desktop-dark.png` (`1440x900`, Dark)
14. `docs/qa/KAN-925/screenshots/viewer-link-graph-desktop-light.png` (`1440x900`, Light)
15. `docs/qa/KAN-925/screenshots/member-editable-desktop-light.png` (`1440x900`, Light)
16. `docs/qa/KAN-925/screenshots/viewer-readonly-tablet-light.png` (`1024x768`, Light)
17. `docs/qa/KAN-925/screenshots/viewer-readonly-mobile-dark.png` (`390x844`, Dark)

---

## 2. Fail-Closed RBAC, Defense-in-Depth, and ARIA Verification

### 2.1 `PropertiesRail.tsx` (`L36-L42, L78-L98, L215-L356`)
- **Fail-Closed Normalization:** Replaces the former `['EDIT', 'TRANSITION']` fallback with `const capabilities = Array.isArray(currentIssue.capabilities) ? currentIssue.capabilities : []` (`L78`), rejecting `undefined`, `[]`, `['VIEW']`, `['VIEW', 'COMMENT']`, and malformed non-array payloads.
- **Field-ACL Precedence Integrity:** Removes the `|| canEdit` escape hatch from `canEditDatesCycles` (`L87-L90`) and `canEditParentLabels` (`L91-L93`), ensuring an explicit `editable_fields` allowlist (such as `editable_fields: []`) is never bypassed by legacy `capabilities: ['EDIT']`. Also prevents `editable_fields: ['state']` from overriding explicit `issue_permissions` that omit `'issue:transition'` (`L80-L83`).
- **Handler Defense-in-Depth:** Every mutation handler enforces runtime permission checks (`if (!canTransition) return`, `if (!canEditPriority) return`, `if (!canEditDatesCycles) return`, and `runIfAllowed(...)` on assignee, creator-override, parent, and label mutations) so programmatic events on disabled controls fire zero network requests.

### 2.2 `IssueOverflowMenu.tsx` (`L42-L46, L120-L129, L155, L193, L236-L247`)
- **Fail-Closed Granular RBAC:** Replaces the former `['VIEW', 'EDIT', 'DELETE']` fallback with `[]` and evaluates `canCopy` (`issue:copy`), `canArchive` (`issue:archive`), and `canDelete` (`issue:delete`) through `hasIssuePermission` (`L42-L46`), matching the canonical backend permission keys while honoring `ADMIN`/`EDIT`/`DELETE` capability tokens.
- **Dialog & Handler Guards:** Gates `handleArchiveClick` (`L121`), `<MakeCopyDialog open={canCopy && copyDialogOpen}>` (`L238`), and `<DeleteBlastRadiusModal open={canDelete && deleteModalOpen}>` (`L245`).
- **ARIA Menu Integrity:** Keeps `overflow-toggle-fullscreen-btn` (`Open in full screen` / `Return to side panel`) available for read-only `VIEWER` users so `role="menu"` always contains at least 1 valid `role="menuitem"` and roving `ArrowDown`/`ArrowUp`/`Home`/`End` keyboard navigation remains deterministic (`items.length >= 1`).

### 2.3 `LinkGraphAction.tsx` (`L61-L62, L130-L185, L278, L335`)
- **Fail-Closed Link Mutation Gating:** Replaces the former `['EDIT', 'ADMIN']` fallback with `[]` and computes `canEdit = hasIssuePermission({ ...issue, capabilities }, 'issue:link')` (`L61-L62`).
- **Read-Only Copy & Graph Inspection Preserved:** Read-only `VIEWER` users retain full access to `Object Graph Guide ->`, `Copy URL`, `Copy [KEY](url) (Cmd+Shift+C)`, keyboard copy shortcuts, and Outbound/Inbound link inspection while `delete-link-*` buttons (`L278`), `.add-link-form` (`L335`), and mutation callbacks (`L132, L155, L183`) are strictly blocked.

---

## 3. `message-to-reality-checker.md` Line-Range Audit

Every `file:Lstart-Lend` citation in `docs/qa/KAN-925/message-to-reality-checker.md` was verified against actual file line counts in the worktree:

| Cited File | Actual Total Lines | Cited Ranges | Bounds & Precision Check |
| :--- | :---: | :--- | :--- |
| `kanban/web/src/features/drawer-rail/PropertiesRail.tsx` | 442 | `L36-L42`, `L78-L98`, `L210-L358` | **VALID** (all 3 ranges within `442` lines and match exact permission logic and handlers). |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.tsx` | 250 | `L42-L46`, `L120-L129`, `L236-L247` | **VALID** (all 3 ranges within `250` lines). |
| `kanban/web/src/features/drawer-actions/LinkGraphAction.tsx` | 387 | `L61-L62`, `L130-L185` | **VALID** (both ranges within `387` lines). |
| `kanban/web/src/features/drawer-rail/PropertiesRail.test.tsx` | 1,002 | `L828-L1002` | **VALID** (exact start through EOF `1,002`). |
| `kanban/web/src/features/drawer-actions/IssueOverflowMenu.test.tsx` | 321 | `L269-L321` | **VALID** (exact start through EOF `321`). |
| `kanban/web/src/features/drawer-actions/LinkGraphAction.test.tsx` | 854 | `L780-L854` | **VALID** (exact start through EOF `854`). |
| `docs/qa/KAN-925/unit-test-results.txt` | 1,204 | `L1-L1204` | **VALID** (exact EOF `1,204`). |
| `docs/qa/KAN-925/build-check.txt` | 40 | `L1-L40` | **VALID** (exact EOF `40`). |
| `docs/qa/KAN-925/git-diff.patch` | 680 | `L1-L680` | **VALID** (exact EOF `680`). |

---

## 4. Multi-Viewport Visual Inspection (6 Screenshots)

1. **Read-Only Viewer Desktop Light & Dark (`viewer-readonly-desktop-light.png`, `viewer-readonly-desktop-dark.png` at `1440x900`):**
   - `IssueOverflowMenu` (`[...]`) renders exclusively `Return to side panel` with zero `Make a copy`, `Archive`, or `Delete...` entries.
   - `PropertiesRail` renders all `<select>` and `<input type="date">` fields (`State`, `Priority`, `Start date`, `Due date`, `Modules`, `Cycle`) in disabled state, omits remove/add affordances on `Assignees` (`@maya`) and `Labels` (`security`), and renders static `None` for `Parent`.
2. **Read-Only Viewer Object Graph Popover (`viewer-link-graph-desktop-light.png` at `1440x900`, Light):**
   - Floating `OBJECT GRAPH` dialog displays `Object Graph Guide ->`, `Copy URL`, `Copy [KEY](url) (Cmd+Shift+C)`, `OUTBOUND LINKS` (`BLOCKS KAN-200`), and `INBOUND LINKS` (`RELATES_TO KAN-100`) with zero link-deletion `x` buttons and zero `Add Link` form.
3. **Authorized Member/Admin Control (`member-editable-desktop-light.png` at `1440x900`, Light):**
   - Positive control confirms enabled `PropertiesRail` inputs/date pickers, `+ Add Parent`, `security x`, `+ Label`, and full 4-item `IssueOverflowMenu` (`Make a copy`, `Return to side panel`, rule-explained disabled `Archive`, and danger-styled `Delete...`).
4. **Responsive Tablet & Mobile (`viewer-readonly-tablet-light.png` at `1024x768` Light; `viewer-readonly-mobile-dark.png` at `390x844` Dark):**
   - Tablet (`1024x768`) collapses the left navigation rail cleanly while preserving disabled `PropertiesRail` controls and the single-item overflow menu.
   - Mobile (`390x844` Dark) stacks header action pills cleanly without horizontal overflow and opens the single-item dark `Return to side panel` menu with crisp surface contrast.
   - Zero `"Reconnecting..."` or `"Offline"` toast overlays appear across all 6 screenshots.

---

**Final UI Specialist Determination:** **APPROVED**
