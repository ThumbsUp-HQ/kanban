# API Specialist Gate Review: KAN-638 (SEC-DOMAIN-013 / CWE-863)

- **Ticket:** `KAN-638` (`[SEC-DOMAIN-013][MEDIUM] Explicit-Deny Bypass in Issue Tree Assignee Eligibility via role_bindings Fallback`)
- **Vulnerability Class:** `CWE-863` (Incorrect Authorization / Explicit-Deny Precedence Bypass)
- **Evaluated Commit:** `ca9d1f02c059287c2e24a6402de5467a14b7af61` (merged on `main`)
- **Endpoint Under Review:** `POST /api/v1/projects/{project_ref}/issue-trees`
- **Specialist Role:** `backend-architect` (API & Authorization Architecture Gate)
- **Verdict:** `APPROVED`

---

## 1. Executive Summary

Commit `ca9d1f02c059287c2e24a6402de5467a14b7af61` completely and fail-closed remediates `SEC-DOMAIN-013` (`CWE-863`) in hierarchical issue tree creation (`kanban/issues/tree_service.py`). Prior to this fix, `create_issue_tree` fell back to querying `role_bindings` whenever `filter_principals_with_object_view` returned empty, allowing principals with workspace-scoped (`WORKSPACE_ADMIN`, `WORKSPACE_MEMBER`) or project-scoped `role_bindings` to bypass explicit `DENY` entries on `Capability.VIEW` (`deny_mask & 1 == 1`) stored in `effective_resource_access` (both direct ACL denies and group-inherited denies materialized through `PrincipalGroupClosure`). In addition, bare UUID assignee inputs that failed principal lookup previously fell through to the free-text assignee branch rather than failing closed.

Both defects are eliminated cleanly. Assignee eligibility in `create_issue_tree` now delegates exclusively to `_is_principal_eligible_for_project` (`kanban/issues/tree_service.py:286-322`), achieving 100% authorization parity with `POST /api/v1/issues/{issue_ref}/assignees` (`kanban/services/assignees.py:126-154`), 100% wire contract stability on HTTP `201` and HTTP `422` responses, and `97%` test coverage on `kanban/issues/tree_service.py` across `29` passing regression and security tests.

---

## 2. Forensic Code & Security Invariant Audit

### 2.1 Fail-Closed Closure of `SEC-DOMAIN-013` (`CWE-863`)

1. **Removal of `role_bindings` Fallback (`docs/qa/KAN-638/git-diff.patch:92-151`, `kanban/issues/tree_service.py:286-322, 700-716`):**
   - The secondary `SELECT count(*) FROM role_bindings ...` query has been completely removed from `kanban/issues/tree_service.py`.
   - New helper `_is_principal_eligible_for_project(session, caller, project_id, principal_id)` (`kanban/issues/tree_service.py:286-322`) enforces a strict two-stage fail-closed check:
     1. Confirms `Principal.id == principal_id`, `Principal.workspace_id == caller.workspace_id`, `Principal.status == "ACTIVE"`, and `Principal.principal_type.in_(["USER", "AGENT"])` (`kanban/issues/tree_service.py:293-304`).
     2. Evaluates `SELECT 1 FROM filter_principals_with_object_view(:project_id, ARRAY[:principal_id]::uuid[])` with parameterized bindings (`kanban/issues/tree_service.py:309-322`).
   - Because `filter_principals_with_object_view` evaluates `effective_resource_access` where `allow_mask & 1 == 1` AND `deny_mask & 1 == 0` (incorporating both direct principal ACL rows and transitive group-inherited `DENY` masks via `PrincipalGroupClosure`), an explicit `DENY` on project `VIEW` unconditionally overrides any workspace or project `role_bindings` grant.

2. **Closure of Bare-UUID Fall-Through and Principal-Type Filtering (`kanban/issues/tree_service.py:645-716`):**
   - `is_uuid_input` is tracked explicitly when parsing `uuid.UUID(a_str)` (`kanban/issues/tree_service.py:645-650`).
   - Both Step 1 (UUID lookup, `kanban/issues/tree_service.py:653-659`) and Step 2 (handle/display-name/email lookup guarded by `if found_user_id is None and not is_uuid_input:`, `kanban/issues/tree_service.py:667-698`) restrict matches to `Principal.principal_type.in_(["USER", "AGENT"])` and `Principal.status == "ACTIVE"` within `caller.workspace_id`.
   - Step 3 (`if found_user_id is not None or is_uuid_input or a_str.startswith("@"):`, `kanban/issues/tree_service.py:701-716`) ensures that nonexistent UUIDs, foreign-workspace UUIDs, `DISABLED` principal UUIDs, and `GROUP` principal UUIDs never degrade silently into free-text labels and instead raise `422 ASSIGNEE_NOT_ELIGIBLE`.

3. **Authorization Parity with `kanban/services/assignees.py`:**
   - Verified side-by-side against `_add_principal_assignee` (`kanban/services/assignees.py:126-154`): both endpoints enforce identical workspace confinement, `ACTIVE` status, `USER`/`AGENT` principal type filtering, and `filter_principals_with_object_view` capability gating.
   - Anti-enumeration discipline is preserved: normalized RFC 7807 `422 ASSIGNEE_NOT_ELIGIBLE` responses carry identical structure across nonexistent handles/UUIDs, cross-tenant UUIDs, `GROUP` UUIDs, disabled principals, workspace-only agents, direct project `DENY`, and transitive `PrincipalGroupClosure` `DENY` (`kanban/tests/api/test_sec_domain_013.py:355-456`).

### 2.2 Transaction Atomicity, Sequence Conservation & `FORCE RLS` Boundaries

- **Pre-Write Validation Pass (`kanban/issues/tree_service.py:618-755`):** All nodes collected by `_traverse_all_nodes(tree)` (`kanban/issues/tree_service.py:369`) validate assignees before entering `async with session.begin_nested():` (`kanban/issues/tree_service.py:765`) and before invoking `allocate_issue_sequences` (`kanban/issues/tree_service.py:778-785`) or `register_object` (`kanban/issues/tree_service.py:815-830`).
- **Zero Partial Persistence:** A denied assignee at any depth (root, child, or grandchild) aborts the entire tree request prior to sequence allocation and object spine registration, leaving zero `issues`, zero `objects`, zero `issue_assignees`, zero `object_links`, and zero `activity_records` rows (`kanban/tests/api/test_sec_domain_013.py:181-232, 617-652`).
- **Timing Floor & RLS Enforcement (`kanban/api/v1/issue_trees.py:37-41`):** Route execution remains wrapped in `async with timing_floor(floor_ms=25.0):` over the caller-bound `get_rls_session` (`kanban_app` role with `FORCE ROW LEVEL SECURITY` active), committing only after full tree assembly succeeds.

---

## 3. Wire Contract Stability & Non-Regression Audit

Verified against `kanban/api/v1/issue_trees.py:23-41`, `kanban/api/v1/schemas/issue_trees.py:13-63`, `docs/qa/KAN-638/contract-sample.json:1-93`, and `kanban/tests/api/test_issue_trees.py:33-250`:

1. **Request DTO (`IssueTreeNode`):** Unchanged (`extra="forbid"`, recursive `children` up to 50 total nodes and hierarchy depth 6, `assignees: list[str]` up to 20 total / 10 free-text of 1..120 chars).
2. **Success Response (`HTTP 201 Created`, `IssueTreeResponse`):**
   - Preserves `Location: /api/v1/issues/{root.key}` response header (`kanban/api/v1/issue_trees.py:39`, `kanban/tests/api/test_sec_domain_013.py:158`).
   - Preserves exact JSON keys: `{"created": int, "root": {"id", "key", "summary", "state", "priority", "parent"}, "children": [{"id", "key", "summary", "parent"}]}` (`kanban/tests/api/test_sec_domain_013.py:160-164`).
3. **Authorized Non-Regression Flows Preserved (`kanban/tests/api/test_sec_domain_013.py:91-179`):**
   - `WORKSPACE_MEMBER` and `WORKSPACE_ADMIN` principals without project `VIEW` deny.
   - Direct project `PROJECT_ADMIN` and `MEMBER` principals (`@handle`, email, UUID).
   - Group-inherited project `MEMBER` principals via `PrincipalGroupClosure`.
   - Active `AGENT` principals granted project `MEMBER` role.
   - Principals with explicit `DENY` on `Capability.EDIT` (`capability_mask=4`) whose `Capability.VIEW` bit (`bit 1`) is not denied remain eligible for assignment.
   - Free-text external/vendor assignees (`"External Vendor"`) continue to normalize and persist cleanly.
4. **Error Contract (`HTTP 422`, `ProblemException`):**
   - Preserves `code: "ASSIGNEE_NOT_ELIGIBLE"`, `status: 422`, `title: "Assignee Not Eligible"`, `detail`, and `hint: <raw_input>` (`kanban/issues/tree_service.py:709-715`, `docs/qa/KAN-638/contract-sample.json:83-89`), maintaining backward compatibility with existing API consumers and `kanban/tests/api/test_issue_trees.py:204-207`.

---

## 4. Test Evidence & Coverage Verification

Verified directly from `kanban/tests/api/test_sec_domain_013.py` (`717` lines) and `docs/qa/KAN-638/unit-test-results.txt` (`47` lines):

- **Execution Result:** `29 passed in 31.22s` (`0` failures, `0` errors, `0` skipped):
  - `kanban/tests/api/test_sec_domain_013.py`: `4 passed`
    - `test_sec_domain_013_case1_authorized_happy_path_non_regression`: Verifies `201 Created` wire schema, `Location` header, and `issue_assignees` persistence across workspace members, `PrincipalGroupClosure` group members, active project `AGENT`s, `EDIT`-denied viewers (`deny_mask=4`), and free-text assignees.
    - `test_sec_domain_013_case2_explicit_deny_and_group_closure_bypass_closed`: Exercises `14` distinct bypass payloads plus nonexistent-handle baseline across `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, and `MEMBER` callers, covering direct `DENY` vs `WORKSPACE_MEMBER`/`WORKSPACE_ADMIN`/`MEMBER` (`@handle`, email, UUID), 1-hop group `DENY`, 2-hop transitive `PrincipalGroupClosure` `DENY` on a child node (confirming `era.deny_mask & 1 == 1` and zero persisted rows), `DISABLED` user UUID, `GROUP` UUID, foreign-workspace user UUID, random UUID, workspace-only `AGENT`, and explicitly denied `AGENT`.
    - `test_sec_domain_013_case3_mode_parity_and_assignees_consistency`: Verifies identical behavior across `standalone` and `production` ASGI `Settings` modes over real `kanban_app` `RLSSessionFactory` with CSRF enforcement and confirms parity with `POST /api/v1/issues/{root_key}/assignees`.
    - `test_sec_domain_013_case4_savepoint_force_rls_and_concurrency_boundaries`: Verifies `SELECT CURRENT_USER == "kanban_app"` (`KANBA-162` non-superuser RLS invariant), `SAVEPOINT` rollback cleanliness, concurrent `asyncio.gather` isolation between a valid 2-node tree commit and a 3-level deep-child denied tree rollback, and the `>10` free-text `ASSIGNEE_LIMIT` cap.
  - `kanban/tests/api/test_issue_trees.py`: `9 passed` (full issue tree API non-regression).
  - `kanban/tests/services/test_agent_safe_sequences.py`: `5 passed` (batch sequence allocation & `SEQUENCE_SKIPPED` activity audit non-regression).
  - `kanban/tests/api/test_assignees.py`: `7 passed` (canonical hybrid assignees & autocomplete suggestions non-regression).
  - `kanban/tests/api/test_sec_domain_009.py`: `4 passed` (adjacent security domain non-regression).
- **Coverage:** `kanban/issues/tree_service.py` achieved **`97%` coverage** (`347` statements, `9` missed, `148` branches, `7` partial), exceeding the mandatory `>=95%` platform coverage threshold.

---

## 5. Gate Decision

- **Status:** `APPROVED`
- **Blocking Findings:** None (`0` open issues).
- **Sign-Off:** Commit `ca9d1f02c059287c2e24a6402de5467a14b7af61` satisfies all security, authorization precedence, transactional atomicity, `FORCE RLS`, wire-contract, and `>=95%` unit test coverage invariants required by the API Specialist Gate for `KAN-638`.
