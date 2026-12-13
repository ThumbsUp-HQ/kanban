## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `read_file` on Turn 1:

| File | Exact Line Range | Role |
| :--- | :--- | :--- |
| `kanban/issues/tree_service.py` | `L286-L323, L641-L717` | Primary Source |
| `kanban/services/assignees.py` | `L125-L155` | Canonical Reference Evaluator |
| `kanban/tests/api/test_sec_domain_013.py` | `L1-L717` | Security Regression & Parity Tests |
| `kanban/tests/api/test_issue_trees.py` | `L1-L882` | Existing Issue Tree Tests |

---

# Verification Packet for KAN-638 (SEC-DOMAIN-013)

- **Branch:** `fix/KAN-638-sec`
- **Finding:** `SEC-DOMAIN-013` (`CWE-863`, MEDIUM) - Explicit-Deny Bypass in Issue Tree Assignee Eligibility via `role_bindings` Fallback.

## Implemented Fix

1. **Canonical Explicit-Deny Precedence in `kanban/issues/tree_service.py` (`L286-L323, L641-L717`):**
   - Added `_is_principal_eligible_for_project(session, caller, project_id, principal_id)` mirroring the canonical capability check in `kanban/services/assignees.py`:
     - Verifies the target principal exists in `caller.workspace_id`, has `status == "ACTIVE"`, and `principal_type IN ('USER', 'AGENT')`.
     - Calls the `SECURITY DEFINER` PostgreSQL RPC `filter_principals_with_object_view(:project_id, ARRAY[:principal_id]::uuid[])`, which evaluates `effective_resource_access` (`(allow_mask & 1) = 1 AND (deny_mask & 1) = 0`) across direct grants and transitive `PrincipalGroupClosure` memberships.
   - Removed the vulnerable `role_bindings` fallback query from `create_issue_tree` so workspace or project `role_bindings` can never override an explicit `DENY` on project `VIEW`, regardless of whether the caller is `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, or `MEMBER`.
   - Treated parsed UUID inputs (`is_uuid_input = True`) strictly as principal candidates rather than falling back to free-text assignees if inactive, foreign, `GROUP`, or nonexistent, returning the preserved `422 ASSIGNEE_NOT_ELIGIBLE` ProblemDetail shape (`extra={"hint": a_str}`).
   - Preserved 100% of authorized `POST /api/v1/projects/{project_ref}/issue-trees` flows and wire DTO schemas (`IssueTreeResponse`, `IssueTreeRootSummary`, `IssueTreeChildSummary`, `Location` header).

2. **Security Regression Suite (`kanban/tests/api/test_sec_domain_013.py`):**
   - **Case 1 (`L92-L178`):** Authorized happy-path non-regression across `WORKSPACE_MEMBER`, group-inherited `MEMBER`, active `AGENT`, free-text assignees, and `EDIT`-only `DENY` (`capability_mask=4`, `VIEW` bit clear).
   - **Case 2 (`L228-L450`):** Exploit/bypass closure verifying principals with `WORKSPACE_MEMBER`, `WORKSPACE_ADMIN`, or project `MEMBER` `role_bindings` AND direct or `PrincipalGroupClosure`-inherited (1-hop and 2-hop nested) `DENY` (`(deny_mask & 1) == 1`) fail closed with `422 ASSIGNEE_NOT_ELIGIBLE` and zero DB mutations across `@handle`, email, and UUID inputs on root and child nodes and across `WORKSPACE_ADMIN`, `PROJECT_ADMIN`, and `MEMBER` callers. Also verifies `DISABLED` users, `GROUP` UUIDs, foreign workspace UUIDs, random UUIDs, workspace-only agents, and denied agents fail closed with byte-identical non-leaking error shapes.
   - **Case 3 (`L453-L539`):** Standalone and production ASGI app parity (`create_app` with `RLSSessionFactory` over `kanban_app`) and parity with `POST /api/v1/issues/{key}/assignees`.
   - **Case 4 (`L542-L717`):** `SAVEPOINT`-isolated `kanban_app` session with `FORCE ROW LEVEL SECURITY`, concurrent tree submission atomicity, and free-text assignee cap boundary (`>10` free-text assignees -> `422 ASSIGNEE_LIMIT`).

## Verification Summary

- **Combined 5-suite test run (`unit-test-results.txt`):**
  - Suites: `kanban/tests/api/test_sec_domain_013.py`, `kanban/tests/api/test_issue_trees.py`, `kanban/tests/services/test_agent_safe_sequences.py`, `kanban/tests/api/test_assignees.py`, `kanban/tests/api/test_sec_domain_009.py`
  - Result: `29 passed in 31.22s` (`-W error`, zero warnings)
  - Coverage (`--cov=kanban.issues.tree_service --cov-report=term-missing`): `97%` (`347` statements, `9` missed, `148` branches, `7` partial; `100%` of lines and branches touched by KAN-638 covered)
- **Static Gates (`build-check.txt`):**
  - `uv run --no-sync ruff check .` -> `All checks passed!`
  - `uv run --no-sync ruff format --check .` -> `4176 files already formatted`
  - `uv run --no-sync mypy` -> `Success: no issues found in 1700 source files`
  - `uv run --no-sync lint-imports` -> `Contracts: 2 kept, 0 broken.`
  - `uv run --no-sync python -m scripts.check_no_dashes --all` -> exit `0`
