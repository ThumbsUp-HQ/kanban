# UI Specialist Review - KAN-646 (`SEC-RLTIME-008`)

- **Ticket:** KAN-646 (`[SEC-RLTIME-008][HIGH] Intra-Workspace User, Email-Prefix, UUID, and Issue-Access Enumeration via 409 MENTION_ACCESS_WARNING`)
- **Commit Reviewed:** `eca28a77` (merged on `main`)
- **Reviewer:** UI Designer (`ui-designer` subagent, Mandatory API + UI Dual Specialist Gate)
- **Verdict:** **APPROVED**

## Scope & Frontend Diff Audit
- **Frontend files modified:** None (`0` files under `kanban/web/`).
- **Backend files modified:** `kanban/services/mentions.py` and `kanban/tests/realtime/test_sec_rltime_008.py`.
- Zero visual, component, CSS, responsive layout, or WCAG AA accessibility regressions.

## `@mention` Resolution & Warning Modal UX Compatibility Verification
1. **In-Boundary `@mention` & `409 MENTION_ACCESS_WARNING` Continuity (`kanban/services/mentions.py`):**
   - For `SERVER_ADMIN`, `WORKSPACE_ADMIN`, `WORKSPACE_MEMBER`, and project collaborators, `_compute_caller_visibility` preserves full in-boundary `@mention` resolution (by `canonical_key` handle and `display_name`, deterministically ordered by `Principal.id.asc()`) and continues to raise `409 MENTION_ACCESS_WARNING` with the existing `acknowledge_mentions` confirmation payload when mentioning an in-boundary colleague who lacks issue `VIEW`.
   - For restricted external collaborators (`WORKSPACE_GUEST` or single-issue direct-ACL users), `allow_unauthorized_warning=False` ensures out-of-boundary handles are left as plain text with zero `409` enumeration modal and zero `principal_id` UUID leakage.
2. **Distinct Mention Cap (`422 TOO_MANY_MENTIONS`) & Sanitization:**
   - `_normalize_distinct_handles` deduplicates handles, ignores lone-surrogate strings, and enforces `MAX_DISTINCT_MENTIONS = 50`, returning canonical RFC 7807 `422 TOO_MANY_MENTIONS` (`A comment may not mention more than 50 distinct handles.`) compatible with `kanban/web/src/api/problem.ts` and comment editor inline error banners.
   - Removing private `u.email` local-part indexing aligns mention resolution with public `@handle` and display names shown in the UI autocomplete and avatar tooltips.

## Verdict
**APPROVED** - Commit `eca28a77` introduces zero frontend regressions and preserves full `@mention` and `409 MENTION_ACCESS_WARNING` / `422 TOO_MANY_MENTIONS` UX compatibility.
