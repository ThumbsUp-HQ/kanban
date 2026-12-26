## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `kanban/issues/tree_service.py` | `L289-L353` | `_get_eligible_principal_ids_for_project` batched active `Principal` + `filter_principals_with_object_view` and `_is_principal_eligible_for_project` delegation |
| `kanban/issues/tree_service.py` | `L646-L739` | Per-call `resolved_cache`, deduplicated `candidate_ids`, batched eligibility call, and traversal-ordered `ASSIGNEE_NOT_ELIGIBLE` + `hint` validation |
| `kanban/issues/tree_service.py` | `L775-L820` | `collections.deque` BFS issue-creation queue with `popleft()` |
| `kanban/tests/api/test_issue_trees.py` | `L885-L968` | `_post_tree_and_capture_sql` and `_count_resolve_queries` pre-write SQL capture helpers and test setup |
| `kanban/tests/api/test_issue_trees.py` | `L969-L1050` | 1-node vs 10-node constant query-count assertions, DB assignee persistence check, and free-text-only zero view-filter assertion |
| `kanban/tests/api/test_issue_trees.py` | `L1143-L1203` | Repeated invalid free-text, `> 10` free-text limit, `409` ambiguity, `_is_principal_eligible_for_project` direct parity, and ineligible `me` assertion |

## Additional Source Ranges

- `kanban/issues/tree_service.py` `L244-L253`: `_traverse_all_nodes` BFS using `collections.deque.popleft()`
- `kanban/tests/api/test_issue_trees.py` `L1054-L1142`: Explicit `DENY` setup, `@par_denied` traversal-order assertion beating `@nonexistent`, and `DENY` parity for UUID and email

# Verification Packet - KAN-917 (`[KB-PERF-TREES-01]`)

- **Optimization:** Eliminated nested N+1 assignee resolution in `create_issue_tree` using per-call `resolved_cache: dict[str, ResolvedPrincipal | None]`, deduplicated `candidate_ids` across all nodes, 1 batched active `Principal` query + 1 batched `filter_principals_with_object_view(:project_id, CAST(:candidate_ids AS uuid[]))` query, traversal-ordered `ASSIGNEE_NOT_ELIGIBLE` (`extra={"hint": a_str}`) validation, and `collections.deque.popleft()` at both BFS queues.
- **Query Count Proof:** `queries_resolve(10 nodes, same 5 assignees) == queries_resolve(1 node, same 5 assignees)`, pre-write SQL count identical across 10-node and 1-node trees, `filter_principals_with_object_view` calls `== 1` (`<= 1`), and active `Principal` batch calls `== 1`.
- **QA Artifacts:** `unit-test-results.txt`, `build-check.txt`, `git-diff.patch`, `changed-files-manifest.txt`, `ui-specialist-review.md` (`N/A - Non-UI`), `api-specialist-review.md` (`Attached and APPROVED`).
