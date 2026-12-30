# UI Specialist Review - KAN-927

- **Ticket**: `KAN-927` (`[DESIGN-AUDIT-04] Reconcile DeleteBlastRadiusModal comment count and remove raw object_links DB jargon`)
- **Commit Audited**: `8ca17dcf5b5268a89d925f369b4aa29ed9e94cf0`
- **Reviewer**: `ui-designer` (Native Read-Only Custom Subagent)
- **Worktree Audited**: `/home/adamoutler/.gemini/antigravity-cli/worktrees/e30c0015-350b-457d-871f-bf850d93a6d9/swarm-b-kan927-6e91fc89`
- **Verdict**: **APPROVED**

---

## 1. Executive Summary

Audited `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx`, `kanban/web/src/features/drawer-actions/drawerActions.css`, `docs/qa/KAN-927/git-diff.patch`, `docs/qa/KAN-927/unit-test-results.txt`, `docs/qa/KAN-927/build-check.txt`, every file and line-range citation in `docs/qa/KAN-927/message-to-reality-checker.md`, and both 1440x900 Light/Dark desktop screenshots (`docs/qa/KAN-927/screenshots/delete-modal-light-1440x900.png` and `docs/qa/KAN-927/screenshots/delete-modal-dark-1440x900.png`).

All design system, accessibility, copy humanization, state-synchronization, and modal layering requirements are satisfied with zero defects.

---

## 2. UI Architecture, Copy & Interaction Audit

1. **Full-Bleed Portal Backdrop & Topbar Layering (`DeleteBlastRadiusModal.tsx:9,160,272`, `drawerActions.css:360-370`)**:
   - `DeleteBlastRadiusModal` mounts via `createPortal(modalContent, document.body)` and `.modal-backdrop` sets `position: fixed; inset: 0; z-index: 1200; background: rgba(0, 0, 0, 0.7); backdrop-filter: blur(2px);`, cleanly stacking above `.kb-topbar` (`z-index: 300`) and dimming the entire application shell uniformly.
2. **Reconciled Comment Count Parity (`kanban/services/issue_delete.py:144-155`, `DeleteBlastRadiusModal.tsx:220-222`)**:
   - Backend preview reconciles `comments` against active non-deleted `IssueComment` rows (`deleted_at.is_(None)` scoped to `issue_id` and `workspace_id`) without double-counting edit/delete activity events, matching the `Activity` `Comments (1)` tab count (`1 comment`).
3. **Humanized Domain Copy & Singular/Plural Grammar (`DeleteBlastRadiusModal.tsx:206-229`, `issue_delete.py:183-187`)**:
   - Eliminates all raw database and legacy jargon (`object_links`, `object_link`, `sub-issues`, `sub-issue`), rendering `1 child work item unparented, 1 inbound link will be flagged` (pluralizing cleanly to `child work items` and `inbound links`) alongside singular/plural secondary counts (`1 outbound link`, `1 comment`, `0 attachments`) and updated `FieldHelpHint` summary (`all associated links`).
4. **Non-Flashing `Counting...` Loading State & Cache Eviction (`DeleteBlastRadiusModal.tsx:47-65,153,199-204,260-263`)**:
   - Configures `staleTime: 0` and `gcTime: 0` on `qk.deletePreview(issue.key)`, removes the query cache entry on `handleClose`, and gates count rendering on `isCounting = !blast || (isPreviewFetching && !currentBlast)`.
   - Displays `Counting...` while loading or refetching on reopen and `Counts unavailable` if the preview query fails without data (never flashing `0 comments` or stale counts).
   - Disables `[data-testid="confirm-delete-btn"]` while `isPreviewLoading || isPreviewFetching || !blastHash || deleteMutation.isPending`.
5. **Consistent Capitalized `Trash` Terminology (`DeleteBlastRadiusModal.tsx:86,172,235,238-243,266`)**:
   - Uses capitalized `Trash` uniformly across dialog title (`Move KAN-142 to Trash?`), retention copy (`Items stay in Trash for 30 days before permanent audited purge.`), `FieldHelpHint` title/summary/aria-label (`Trash Retention & Purge Policy`), live-region screen reader announcement (`KAN-142 moved to Trash (restorable for 30 days)`), pending label (`Moving to Trash...`), and confirm CTA (`Move KAN-142 to Trash`).
6. **Footer Action Hierarchy & Enabled Destructive CTA (`DeleteBlastRadiusModal.tsx:247-268`, `drawerActions.css:541-600`)**:
   - Renders `[Cancel] [Move KAN-142 to Trash]` in right-aligned `[secondary, destructive-primary]` order with 8px gap (`var(--space-2, 8px)`), 36px desktop min-height, and 44px mobile touch targets (`@media (max-width: 767px)`).
   - Once preview data resolves, `.btn-danger` renders enabled (`opacity: 1`) in solid crimson (`rgb(220, 38, 38)`) with crisp white foreground text meeting WCAG AA contrast.
7. **Zero Inline Styles**:
   - Confirmed across all 273 lines of `DeleteBlastRadiusModal.tsx` (and enforced by unit test AST/source invariant check): zero inline `style={{...}}` props exist; all layout and theme styling lives in `drawerActions.css`.

---

## 3. Verification Proof Line-Range Audit

Verified every `file:Lstart-Lend` citation and stated file length in `docs/qa/KAN-927/message-to-reality-checker.md` against actual worktree files:

| File | Actual Line Count | Cited Ranges in `message-to-reality-checker.md` | Status |
| :--- | :---: | :--- | :---: |
| `kanban/services/issue_delete.py` | 513 | `L144-L188`, `L144-L155`, `L167-L177`, `L183-L187`, `449` | PASS (exact 513 lines; all ranges accurate) |
| `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.tsx` | 273 | `L47-L65`, `L150-L273`, `L153`, `L160-L272`, `L170-L172`, `L199-L204`, `L206-L266`, `L260-L262` | PASS (exact 273 lines; all ranges accurate) |
| `kanban/web/src/features/drawer-actions/drawerActions.css` | 658 | `L360-L370` | PASS (exact 658 lines; range accurate) |
| `kanban/tests/issues/test_issue_delete_blast_radius.py` | 245 | `L1-L245`, `L148-L169` | PASS (exact 245 lines; all ranges accurate) |
| `kanban/tests/api/test_issue_delete.py` | 715 | `L138-L143`, `488` | PASS (exact 715 lines; all ranges accurate) |
| `kanban/web/src/features/drawer-actions/DeleteBlastRadiusModal.test.tsx` | 751 | `L1-L751` | PASS (exact 751 lines) |
| `kanban/web/e2e/fixtures/delete-preview-kan-142.json` | 11 | `L1-L11`, `L8` | PASS (exact 11 lines) |
| `kanban/web/e2e/drawer/overflow-actions.spec.ts` | 416 | `L374-L390` | PASS (exact 416 lines; range accurate) |

Test and build outputs (`unit-test-results.txt`: 21/21 Vitest passing with 100% Stmts / 98.73% Branch / 100% Funcs / 100% Lines, 11/11 Pytest passing under `-W error` non-superuser `kanban_app` RLS with 95% coverage; `build-check.txt`: exit-0 across `ruff`, `mypy`, `typecheck`, `eslint`, `vite build`, and `check_no_dashes --all`) are clean and verified.

---

## 4. Visual & Theme Inspection (1440x900 Light & Dark Screenshots)

1. **`docs/qa/KAN-927/screenshots/delete-modal-light-1440x900.png` (1440x900 Light Theme)**:
   - Full-bleed portal backdrop (`z-index: 1200`) dims the entire viewport including `.kb-topbar`, sidebar, issue detail canvas, and properties rail.
   - Zero `"Reconnecting..."` or offline connection toast appears anywhere in the frame.
   - Centered white modal card (`Move KAN-142 to Trash?`) displays warm amber-brown warning headline `1 child work item unparented, 1 inbound link will be flagged` inside a subtle bordered summary box, with secondary row `1 outbound link` / `1 comment` / `0 attachments` matching the underlying `Comments (1)` activity state.
   - Retention row `Items stay in Trash for 30 days before permanent audited purge.` pairs cleanly with the circular `?` `FieldHelpHint` trigger.
   - Action row renders `[Cancel]` on the left and an enabled, fully opaque solid crimson `[Move KAN-142 to Trash]` CTA (`rgb(220, 38, 38)`, `opacity: 1`) on the right.
2. **`docs/qa/KAN-927/screenshots/delete-modal-dark-1440x900.png` (1440x900 Dark Theme)**:
   - Full-bleed portal backdrop dims `.kb-topbar` and the dark workspace shell uniformly with zero `"Reconnecting..."` toast.
   - Dark raised modal card (`#1e293b` surface with crisp border elevation) renders legible amber warning text (`1 child work item unparented, 1 inbound link will be flagged`), secondary counts (`1 outbound link`, `1 comment`, `0 attachments`), retention copy with `?` help trigger, and `[Cancel] [Move KAN-142 to Trash]` featuring the enabled solid crimson destructive CTA meeting WCAG AA contrast.

---

## 5. Final Verdict

**Verdict**: **APPROVED**
