# UI Specialist Review - KAN-927

**Reviewer:** `ui-rev-927` (ui-designer / ux-architect read-only specialist)
**Ticket:** KAN-927 ([DESIGN-AUDIT-04] Reconcile DeleteBlastRadiusModal comment count and remove raw object_links DB jargon)
**Verdict:** APPROVED

Read-only audit of `DeleteBlastRadiusModal.tsx`, `DeleteBlastRadiusModal.test.tsx`, and `drawerActions.css` (zero files edited by reviewer):

1. **Loading and unavailable states (PASS):**
   - `DeleteBlastRadiusModal.tsx:192-195`: renders `'Counting...'` when `!blast && isPreviewLoading`, and `'Counts unavailable'` when `!blast && !isPreviewLoading` (never silently falls back to `'0 comments'`).
   - Confirm button disabled when `isPreviewLoading || !blastHash || deleteMutation.isPending` (`DeleteBlastRadiusModal.tsx:252`).
   - Minor nit (non-blocking): `data-testid="blast-radius-loading"` is reused for the `'Counts unavailable'` error state and lacks `role="status"` / `role="alert"`.

2. **Humanized copy and grammar (PASS):**
   - `DeleteBlastRadiusModal.tsx:199-218`: zero `object_link`, `object_links`, or `sub-issue` jargon. Correct singular/plural (`=== 1`) grammar for `child work item(s)`, `inbound link(s)`, `outbound link(s)`, `comment(s)`, and `attachment(s)`.

3. **Consistent `'Trash'` casing and button order (PASS):**
   - Title: `Move {issue.key} to Trash?` (`L162-164`).
   - Body: `Items stay in Trash for {retentionDays} days before permanent audited purge.` (`L226-228`).
   - Help hint: `title="Trash Retention & Purge Policy"`, `summary` uses `"Items moved to Trash..."`, `ariaLabel="Learn about Trash retention and permanent cryptographic purge"` (`L229-236`).
   - Announcement: `` `${issue.key} moved to Trash (restorable for ${String(retention)} days)` `` (`L79`).
   - Actions (`L239-257`): exact order `[Cancel]` (`btn-secondary`) then `[Move {issue.key} to Trash]` (`btn-danger`, pending `'Moving to Trash...'`).
   - E2E follow-up flagged by reviewer (`kanban/web/e2e/drawer/overflow-actions.spec.ts:376,381,386` and `kanban/web/e2e/fixtures/delete-preview-kan-142.json:8`) was subsequently updated per coordinator note #18.

4. **Accessibility and tokens (PASS):**
   - `role="dialog"`, `aria-modal="true"`, `aria-labelledby="delete-blast-dialog-title"` matching `<h2 id="delete-blast-dialog-title">` (`L156-162`). Close button uses `✕` with `aria-label="Close dialog"` (`L165-172`).
   - `focus-visible`: `.modal-close-btn:focus-visible` in `drawerActions.css:449-453`; `.btn-secondary` / `.btn-danger` inherit global `:focus-visible` from `kanban/web/src/styles/base.css:58-61`.
   - HTML 4.10.4: `FieldHelpHint` sits as a sibling of `<p className="soft-trash-notice">` inside `.soft-trash-notice-row` (`L225-237`), never inside `<label>` or `<button>`.
   - Zero inline `style={{}}` props in `DeleteBlastRadiusModal.tsx` (also enforced by static test at `DeleteBlastRadiusModal.test.tsx:605`).
   - WCAG AA danger button (`drawerActions.css:579-593`): `color: var(--accent-primary-fg)` (`#ffffff`), `background: var(--bg-danger)` (`#dc2626` -> **4.83:1**), hover `var(--bg-danger-hover)` (`#b91c1c` -> **6.47:1**), 44px mobile touch targets (`drawerActions.css:636-640`).
   - Pre-existing nits (non-blocking, outside KAN-927 diff): `.modal-alert--warning` / `--danger` use hardcoded `rgba(...)` backgrounds (`drawerActions.css:523-532`); `.blast-radius-summary` has dark hex fallbacks (`#0f172a`, `#334155`, `drawerActions.css:484-485`); no focus trap/restore on modal open/close.

5. **Test coverage quality (PASS):**
   - `DeleteBlastRadiusModal.test.tsx` thoroughly covers loading (`'Counting...'`), error (`'Counts unavailable'`), singular and plural grammar plus zero DB jargon, consistent `'Trash'` casing and button order, 412 `BLAST_RADIUS_CHANGED` refresh, error fallbacks, `FieldHelpHint` popover, HTML 4.10.4 nesting, and static AST/CSS token checks.
   - Minor nits (non-blocking): unavailable test (`L441-450`) does not assert `confirm-delete-btn` is disabled; test title at `L314` mentions string error fallback though that assertion is at `L654-673`.

Verification results (Vitest 20 passed, 100% Stmts/Branch/Funcs/Lines coverage on `DeleteBlastRadiusModal.tsx`) are recorded verbatim in `docs/qa/KAN-927/unit-test-results.txt`.
