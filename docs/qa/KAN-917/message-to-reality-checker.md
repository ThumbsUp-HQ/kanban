## Turn-1 Primary Source Files

| File | Range | Purpose |
| :--- | :--- | :--- |
| `kanban/issues/tree_service.py` | `L290-L354` | `_get_eligible_principal_ids_for_project` batched active `Principal` query, `if not active_ids: return set()` short-circuit passing `list(active_ids)` to `filter_principals_with_object_view`, and `_is_principal_eligible_for_project` delegation |
| `kanban/issues/tree_service.py` | `L356-L410` | `_validate_resolved_node_assignees` helper preserving exact input-order `ASSIGNEE_NOT_ELIGIBLE` (`hint`), `FREE_TEXT_INVALID`, and `ASSIGNEE_LIMIT` validation |
| `kanban/issues/tree_service.py` | `L705-L739` | Per-call `resolved_cache`, deduplicated `candidate_ids`, and node assignee loop setup |
| `kanban/issues/tree_service.py` | `L740-L766` | Single-pass error precedence `try/except ProblemException` guard validating earlier nodes and earlier assignees via `_validate_resolved_node_assignees` before propagating resolution errors (e.g. `409 AMBIGUOUS_IDENTIFIER`) |
| `kanban/issues/tree_service.py` | `L767-L795` | Candidate deduplication, batched `_get_eligible_principal_ids_for_project` call, and per-node `_validate_resolved_node_assignees` pass |
| `kanban/issues/tree_service.py` | `L812-L847` | `collections.deque` BFS issue-creation queue with `popleft()` |
| `kanban/tests/api/test_issue_trees.py` | `L885-L968` | `_post_tree_and_capture_sql` and `_count_resolve_queries` pre-write SQL capture helpers and test setup |
| `kanban/tests/api/test_issue_trees.py` | `L969-L1050` | 1-node vs 10-node constant query-count assertions, DB assignee persistence check, and free-text-only zero view-filter assertion |
| `kanban/tests/api/test_issue_trees.py` | `L1167-L1215` | `409` ambiguity, mixed `422`/`409` (`["@nonexistent", "sharedprefix"]`, `["@par_denied", "sharedprefix"]`, cross-node), and earlier `409` beating later node `501`-char summary |
| `kanban/tests/api/test_issue_trees.py` | `L1216-L1295` | Repeated invalid free-text cache reuse SQL count parity, empty `active_ids` short-circuit direct check, `_is_principal_eligible_for_project` direct parity, and ineligible `me` assertion |

## Additional Source Ranges

- `kanban/issues/tree_service.py` `L245-L253`: `_traverse_all_nodes` BFS using `collections.deque.popleft()`
- `kanban/tests/api/test_issue_trees.py` `L1054-L1166`: Explicit `DENY` setup, `@par_denied` traversal-order assertion beating `@nonexistent`, `DENY` parity for UUID and email, repeated invalid free-text, and `> 10` free-text limit

# Verification Packet - KAN-917 (`[KB-PERF-TREES-01]`)

- **Code Commit:** `fcdc1e5650692a9bb9c9ae93c72c3ba5629696f0` (cumulative 2-file patch `674dfd75f~1..fcdc1e5650692a9bb9c9ae93c72c3ba5629696f0`)
- **Base Commit for Test & Build Logs:** `7edd9a4a220b74261b32f5a01577d0f04fa6cdd2` (working tree equal to `fcdc1e5650692a9bb9c9ae93c72c3ba5629696f0` at execution time)
- **Optimization & R2 Remediation:**
  - Eliminated nested N+1 assignee resolution in `create_issue_tree` using per-call `resolved_cache: dict[str, ResolvedPrincipal | None]`, deduplicated `candidate_ids`, 1 batched active `Principal` query, 1 batched `filter_principals_with_object_view(:project_id, CAST(:candidate_ids AS uuid[]))` query, and `collections.deque.popleft()` at both BFS queues.
  - Short-circuited `if not active_ids: return set()` in `_get_eligible_principal_ids_for_project` and passed `list(active_ids)` instead of `list(candidate_ids)`.
  - Extracted `_validate_resolved_node_assignees` and wrapped `resolve_single_workspace_principal` in `try/except ProblemException` (`L740-L766`) to validate earlier nodes and earlier assignees in exact input order before propagating resolution errors such as `409 AMBIGUOUS_IDENTIFIER`.
- **Query Count & Regression Proof:**
  - `27 passed in 28.14s` (`-W error`, `EXIT=0`) across `test_issue_trees.py`, `test_sec_domain_013.py`, `test_sec_domain_009.py`, `test_principal_resolution.py`, and `test_agent_safe_sequences.py`.
  - `kanban/issues/tree_service.py`: `372` stmts, `9` miss, `154` branches, `7` partial, **`97%` combined coverage** (`EXIT=0`).
  - Missing lines (`168->exit, 495, 518, 570, 632, 669, 990-992, 995`) exclude all lines added or changed in `KAN-917`.
  - Mixed `422`/`409` regressions verified: `["@nonexistent", "sharedprefix"]` -> `422 ASSIGNEE_NOT_ELIGIBLE` (`hint="@nonexistent"`), `["@par_denied", "sharedprefix"]` -> `422 ASSIGNEE_NOT_ELIGIBLE` (`hint="@par_denied"`), cross-node `["@par_denied"]` + `["sharedprefix"]` -> `422 ASSIGNEE_NOT_ELIGIBLE`, root `["sharedprefix"]` + child `501`-char summary -> `409 AMBIGUOUS_IDENTIFIER`.
  - Repeated invalid free-text cache reuse verified: 3-node tree with repeated 121-char free-text yields `422 FREE_TEXT_INVALID` with identical `from principals` query count as 1-node tree and `0` `filter_principals_with_object_view` calls.
- **Static Checks (`docs/qa/KAN-917/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy kanban/issues/tree_service.py kanban/tests/api/test_issue_trees.py`, `lint-imports`, `scripts/check_no_dashes.py --all`, and `scripts/ci/secret_scan_gate.py --full-history` all returned `EXIT=0`.
- **QA Artifacts:** `unit-test-results.txt`, `build-check.txt`, `git-diff.patch` (strictly 2 files), `changed-files-manifest.txt`, `ui-specialist-review.md` (`N/A - Non-UI`), `api-specialist-review.md` (`Status: APPROVED`, refreshed on code SHA `fcdc1e5650692a9bb9c9ae93c72c3ba5629696f0`).
