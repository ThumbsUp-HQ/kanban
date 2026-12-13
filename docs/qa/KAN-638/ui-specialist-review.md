# UI/UX Specialist Gate Review - KAN-638 (SEC-DOMAIN-013 / CWE-863)

- **Ticket:** `KAN-638` (`[SEC-DOMAIN-013][MEDIUM] Explicit-Deny Bypass in Issue Tree Assignee Eligibility via role_bindings Fallback`, CWE-863)
- **Evaluated Commit:** `ca9d1f02c059287c2e24a6402de5467a14b7af61` (`main`)
- **Specialist Role:** `ux-architect` (Native Read-Only Custom Subagent - API + UI Dual Specialist Gate)
- **UI Asset / Layout Mutation Scope:** None (Backend API authorization parity hardening only; zero `kanban/web/` files modified)
- **Verdict:** **APPROVED**

---

## 1. Artifacts Inspected Directly From Disk

1. `kanban/issues/tree_service.py` (lines 1-966; specifically `_is_principal_eligible_for_project` at lines 286-323 and `create_issue_tree` assignee validation + nested transaction execution at lines 618-966)
2. `kanban/services/assignees.py` (lines 1-498; specifically `_assignee_not_eligible` at lines 54-61, `_add_principal_assignee` at lines 64-218, `_add_free_text_assignee` at lines 220-298, `add_assignee` at lines 301-344, and `get_assignee_suggestions` at lines 400-450)
3. `kanban/api/v1/issue_trees.py` (lines 1-41) and `kanban/api/v1/schemas/issue_trees.py` (lines 1-63)
4. `kanban/api/v1/assignees.py` (lines 1-86), `kanban/api/v1/schemas/assignees.py` (lines 1-96), and `kanban/api/problems.py` (lines 164-430)
5. `kanban/tests/api/test_sec_domain_013.py` (lines 1-717)
6. `docs/qa/KAN-638/git-diff.patch` (lines 1-877)
7. `docs/qa/KAN-638/contract-sample.json` (lines 1-93)

---

## 2. Frontend/UX Consumption & Cross-Surface Assignee State Alignment

### 2.1 Elimination of Picker-vs-Submission State Drift
Frontend clients interact with project assignee eligibility across three API surfaces:
1. **Autocomplete Picker (`GET /api/v1/projects/{project_ref}/assignee-suggestions`):** `kanban/services/assignees.py` lines 400-450 queries `list_project_assignee_suggestions(:project_id, :pattern, :limit)`, surfacing only active `USER`/`AGENT` principals holding effective project `VIEW` (`allow_mask & 1 == 1` and `deny_mask & 1 == 0`). Explicitly denied principals are omitted from picker suggestions.
2. **Single-Issue Assignment (`POST /api/v1/issues/{issue_ref}/assignees`):** `kanban/services/assignees.py` lines 126-155 verifies `Principal.status == "ACTIVE"` and `Principal.principal_type.in_(["USER", "AGENT"])`, then evaluates `filter_principals_with_object_view(:project_id, ARRAY[:principal_id]::uuid[])`, rejecting denied principals with HTTP 422 `ASSIGNEE_NOT_ELIGIBLE`.
3. **Batch / Hierarchical Issue-Tree Submission (`POST /api/v1/projects/{project_ref}/issue-trees`):** Prior to commit `ca9d1f02c059287c2e24a6402de5467a14b7af61` (`docs/qa/KAN-638/git-diff.patch` lines 108-146), `kanban/issues/tree_service.py` fell back to raw `role_bindings` counts whenever `filter_principals_with_object_view` returned empty. That fallback allowed principals with an explicit `DENY` on project `VIEW` (direct ACL or inherited via `PrincipalGroupClosure`) to be persisted as issue assignees during tree creation even though the UI picker hid them, single-issue assignment rejected them, and the assigned principal could not view the resulting issue.

With commit `ca9d1f02c059287c2e24a6402de5467a14b7af61`:
- `_is_principal_eligible_for_project` (`kanban/issues/tree_service.py` lines 286-323) enforces active workspace `USER`/`AGENT` membership (lines 293-304) and delegates strictly to `filter_principals_with_object_view(:project_id, ARRAY[:principal_id]::uuid[])` (lines 309-322) with zero `role_bindings` fallback.
- Picker suggestions, single-issue assignee mutations, and hierarchical issue-tree submissions now share 100% identical ERA capability semantics in both `standalone` and `production` ASGI modes (`kanban/tests/api/test_sec_domain_013.py` lines 459-539).

### 2.2 Prevention of Raw UUID Free-Text Chip Pollution
- Previously, when a client submitted a raw UUID string (e.g., a `GROUP` UUID, `DISABLED` user UUID, foreign-workspace UUID, or stale/deleted principal UUID) in `IssueTreeNode.assignees`, Step 1 left `found_user_id = None` and Step 3 (`if found_user_id is not None or a_str.startswith("@"):`) skipped access verification, causing the raw UUID string to fall into the `else:` branch and render in the UI as an unintended free-text external assignee chip (`IssueAssignee.free_text_assignee`).
- `kanban/issues/tree_service.py` lines 645-716 now tracks `is_uuid_input = True` on valid UUID syntax (line 650), filters Step 1 and Step 2 lookups to `Principal.principal_type.in_(["USER", "AGENT"])` (lines 657, 677), skips redundant handle/email queries when `is_uuid_input` is true (line 667), and gates Step 3 on `if found_user_id is not None or is_uuid_input or a_str.startswith("@"):` (line 701).
- Every invalid, disabled, group, foreign, or denied UUID now fails closed with HTTP 422 `ASSIGNEE_NOT_ELIGIBLE` (`kanban/tests/api/test_sec_domain_013.py` lines 418-456), while genuine human-readable external free-text labels (e.g., `"External Vendor"`, 1..120 chars, up to `MAX_FREE_TEXT_ASSIGNEES = 10`) continue to succeed without regression (`kanban/issues/tree_service.py` lines 717-739; `kanban/tests/api/test_sec_domain_013.py` lines 144, 178, 654-667).

### 2.3 Viewer-Only Assignee UX & Atomic Batch Rollback
- **Read-Only Viewer Eligibility Preserved:** Principals who hold project `VIEW` (`bit 1`) alongside an explicit `DENY` on `EDIT` (`capability_mask = 4`) remain eligible to be assigned issues (`kanban/tests/api/test_sec_domain_013.py` lines 118-126, 150-153, 177), matching read-only stakeholder/reviewer assignment workflows.
- **Pre-Transaction Validation & Zero Orphaned State:** All node assignees across the entire breadth-first traversal (`_traverse_all_nodes`, `kanban/issues/tree_service.py` lines 369, 618-755) are validated before `async with session.begin_nested():` (line 765) and sequence allocation (`allocate_issue_sequences`, lines 777-788). If a deeply nested child node contains an ineligible assignee, the request fails atomically with zero persisted `issues`, `objects`, or `issue_assignees` rows and zero sequence consumption, preventing partial-tree retry conflicts in client UIs (`docs/qa/KAN-638/contract-sample.json` lines 65-91; `kanban/tests/api/test_sec_domain_013.py` lines 181-232, 405-417, 617-652).

---

## 3. Wire DTO & RFC 7807 Problem Details Compatibility

1. **Request Schema (`IssueTreeNode`):** Unchanged in `kanban/api/v1/schemas/issue_trees.py` lines 13-30 (`extra="forbid"`, identical field names, types, defaults, and bounds).
2. **201 Created Response Schema (`IssueTreeResponse`):** Unchanged in `kanban/api/v1/schemas/issue_trees.py` lines 32-63 and `kanban/api/v1/issue_trees.py` lines 23-41. Verified in `kanban/tests/api/test_sec_domain_013.py` lines 156-165 and `docs/qa/KAN-638/contract-sample.json` lines 32-62:
   - `Location: /api/v1/issues/{root.key}` header preserved.
   - Exact top-level keys `{"created", "root", "children"}`, `root` keys `{"id", "key", "summary", "state", "priority", "parent"}`, and `children[]` keys `{"id", "key", "summary", "parent"}` preserved.
3. **422 RFC 7807 Error Contract (`application/problem+json`):**
   - `kanban/issues/tree_service.py` lines 709-715 raises `ProblemException(code="ASSIGNEE_NOT_ELIGIBLE", status=422, title="Assignee Not Eligible", detail=..., extra={"hint": a_str})`, serialized via `problem_exception_handler` (`kanban/api/problems.py` lines 362-429) with standard `type` (`urn:kanban:problem:ASSIGNEE_NOT_ELIGIBLE`), `title`, `status`, `code`, `detail`, `hint`, `request_id`, `doc_href`, `help_summary`, and `x-request-id` header.
   - Retaining `hint` with the exact caller-supplied token (`@handle`, email, or UUID) enables multi-node tree builders and agent clients to highlight the exact rejected assignee entry while maintaining strict anti-enumeration parity across nonexistent, foreign-workspace, disabled, group, and explicitly denied principals (`kanban/tests/api/test_sec_domain_013.py` lines 82-89, 355-364, 451-457).
   - Endpoint 25.0ms timing floor (`timing_floor(floor_ms=25.0)` in `kanban/api/v1/issue_trees.py` line 37) remains intact.

---

## 4. UI Component, Styling & Accessibility Non-Regression Check

- Inspection of `docs/qa/KAN-638/git-diff.patch` (lines 1-877) confirms that commit `ca9d1f02c059287c2e24a6402de5467a14b7af61` touches only `kanban/issues/tree_service.py` and `kanban/tests/api/test_sec_domain_013.py`.
- Zero frontend components, CSS stylesheets, design tokens, theme variables, ARIA attributes, or static SPA bundles under `kanban/web/` were altered.
- Zero UI component, layout, theme, or CSP regressions exist. Visual browser/Playwright screenshots are N/A for this backend-only authorization fix.

---

## 5. Gate Verdict

**APPROVED** - Commit `ca9d1f02c059287c2e24a6402de5467a14b7af61` closes `SEC-DOMAIN-013` (`CWE-863`) cleanly, aligns issue-tree assignee eligibility 100% with the UI assignee suggestion picker and single-issue assignee endpoint, prevents raw invalid UUIDs from leaking into free-text assignee UI chips, preserves all wire DTO and RFC 7807 Problem Details contracts, and introduces zero UI regressions.
