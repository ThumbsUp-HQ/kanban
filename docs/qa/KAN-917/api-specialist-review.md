Status: APPROVED

# API & Service Architecture Specialist Review - KAN-917

- **Ticket:** `KAN-917` (`[KB-PERF-TREES-01] Batch assignee resolution & deque BFS in create_issue_tree`)
- **Commit / Worktree:** `e9a6a7b602ac478f5ebded467d0d62de86b7bf94` (code SHA `fcdc1e5650692a9bb9c9ae93c72c3ba5629696f0`, worktree `swarm-b-kan917-1100f310`)
- **Base Commit for Logs:** `7edd9a4a220b74261b32f5a01577d0f04fa6cdd2`
- **Scope Reviewed:**
  - `kanban/issues/tree_service.py` (cumulative patch lines, full `L244-L255`, `L280-L415`, `L635-L860`)
  - `kanban/tests/api/test_issue_trees.py` (`L1048-L1056`, `L1140-L1295`)
  - `docs/qa/KAN-917/git-diff.patch`, `unit-test-results.txt`, `build-check.txt`, `message-to-reality-checker.md`, `changed-files-manifest.txt`
- **REST / Wire Contract Impact:** None. No routes, status codes, or Pydantic request/response schemas were modified.

## Verification of RC R1 Fixes

### 1. `_validate_resolved_node_assignees` & Single-Pass Precedence Guard (`PASS`)
- `_validate_resolved_node_assignees` (`kanban/issues/tree_service.py:L356-L410`) cleanly extracts per-node validation in exact input order, preserving `ASSIGNEE_NOT_ELIGIBLE` (`422`, `extra={"hint": a_str}`), `FREE_TEXT_INVALID` (`422`), and `ASSIGNEE_LIMIT` (`422`, `> MAX_FREE_TEXT_ASSIGNEES`), and populates `item["principals"]` and `item["free_texts"]` (`L409-L410`).
- `create_issue_tree` wraps `resolve_single_workspace_principal` in `try/except ProblemException` (`kanban/issues/tree_service.py:L740-L766`): on resolution error (such as `409 AMBIGUOUS_IDENTIFIER`), it evaluates `eligible_so_far` using `_get_eligible_principal_ids_for_project` on `candidate_ids` (0 queries when empty), validates all completed `prev_item in resolved_nodes_data` in BFS order, validates `{"assignee_entries": node_assignee_entries}` for earlier assignees on the current node, and only then re-raises the original `ProblemException`.
- Local dict mutation on `prev_item` occurs only on the abort path right before raising, with zero persistent side effects and no stale cache pollution (`resolved_cache` is local to the call).
- Informational note (non-blocking): if a single node has 11 valid free-text assignees followed by an ambiguous identifier (`12` entries on that node), `_validate_resolved_node_assignees` checks `len(resolved_free_text) > MAX_FREE_TEXT_ASSIGNEES` (`11 > 10`) and raises `422 ASSIGNEE_LIMIT` ahead of `409 AMBIGUOUS_IDENTIFIER`, which is fail-closed and acceptable.

### 2. Empty `active_ids` Short-Circuit & `list(active_ids)` (`PASS`)
- `_get_eligible_principal_ids_for_project` (`kanban/issues/tree_service.py:L290-L335`) short-circuits on `if not candidate_ids: return set()` (`L297-L298`), runs a single batched `Principal.id` query scoped to `Principal.workspace_id == workspace_id`, `status == "ACTIVE"`, and `principal_type.in_(["USER", "AGENT"])` (`L299-L312`), short-circuits again on `if not active_ids: return set()` (`L313-L314`), and passes `"candidate_ids": list(active_ids)` (`L327`) to `filter_principals_with_object_view(:project_id, CAST(:candidate_ids AS uuid[]))`.
- Non-active, wrong-type, and cross-workspace principal IDs are no longer passed to the `SECURITY DEFINER` view-filter helper, and `active_ids & view_ids` (`L335`) continues to enforce explicit `DENY` precedence (direct or via `PrincipalGroupClosure`).
- `_is_principal_eligible_for_project` (`L338-L353`) retains full backward compatibility for both `uuid.UUID` and `PrincipalContext` callers.

### 3. Regression Tests in `kanban/tests/api/test_issue_trees.py` (`PASS`)
- `["@nonexistent", "sharedprefix"]` -> `422 ASSIGNEE_NOT_ELIGIBLE` with `hint == "@nonexistent"` (`L1175-L1182`).
- `["@par_denied", "sharedprefix"]` -> `422 ASSIGNEE_NOT_ELIGIBLE` with `hint == "@par_denied"` (`L1184-L1190`).
- Cross-node `422`/`409` (root `["@par_denied"]`, child `["sharedprefix"]`) -> `422 ASSIGNEE_NOT_ELIGIBLE` with `hint == "@par_denied"` (`L1192-L1202`).
- Earlier `409` before later child `501`-char summary (root `["sharedprefix"]`, child `summary="x" * 501`) -> `409 AMBIGUOUS_IDENTIFIER` (`L1204-L1214`).
- Repeated invalid free-text cache reuse query count (`ft_resolve_3 == ft_resolve_1`, both `422 FREE_TEXT_INVALID`, zero `filter_principals_with_object_view` calls) (`L1216-L1259`).
- Empty `active_ids` short-circuit direct check (`_get_eligible_principal_ids_for_project(..., [_uuid.uuid4()]) == set()`) (`L1261-L1267`).
  - Informational note (non-blocking): the direct check executes `L313-L314` (covered in `coverage report`) and verifies the `set()` return value, though it does not attach a SQL listener to assert zero `filter_principals_with_object_view` calls on that specific call; source inspection confirms the early return precedes the view-filter query.
- Original `KAN-917` tests (`1`-node vs `10`-node constant query counts, DB persistence, free-text-only zero view-filter calls, explicit `DENY` parity across `@handle`/`UUID`/`email`, `>10` free-text limit, `409` ambiguity, and ineligible `me`) remain intact.

### 4. Refreshed `docs/qa/KAN-917/` Verification Artifacts (`PASS`)
- **`unit-test-results.txt`:** Exact command with `-W error`, `27 passed in 28.14s`, `EXIT=0`. `kanban/issues/tree_service.py`: `372` stmts, `9` miss, `154` branches, `7` partial, `97%` combined stmt+branch coverage (`EXIT=0`). Missing lines (`168->exit, 495, 518, 570, 632, 669, 990-992, 995`) exclude all lines added or changed in `KAN-917` (shifted cleanly by `+28` lines from `962-964, 967`).
- **`build-check.txt`:** `ruff check`, `ruff format --check`, `mypy kanban/issues/tree_service.py kanban/tests/api/test_issue_trees.py`, `lint-imports` (`Contracts: 2 kept, 0 broken.`), `scripts/check_no_dashes.py --all`, and `scripts/ci/secret_scan_gate.py --full-history` all returned `EXIT=0`.
- **`git-diff.patch`:** Strictly 2-file cumulative diff (`kanban/issues/tree_service.py`, `kanban/tests/api/test_issue_trees.py`).
- **`message-to-reality-checker.md`:** All 10 Turn-1 Primary Source Files rows are accurate and strictly `<95` lines (`65, 55, 35, 27, 29, 36, 84, 82, 49, 80`), paired with 2 Additional Source Ranges (`tree_service.py:L245-L253` and `test_issue_trees.py:L1054-L1166`), covering all modified code and assertions.
- **`changed-files-manifest.txt`:** Covers all 8 files (6 files under `docs/qa/KAN-917/` plus both diffed files). After writing this review to `docs/qa/KAN-917/api-specialist-review.md` (and updating the status line in `message-to-reality-checker.md`, if edited), refresh those SHA-256 entries in `changed-files-manifest.txt` and keep `check_no_dashes.py` at `EXIT=0`.

## Summary

All RC R1 findings are cleanly resolved in `kanban/issues/tree_service.py` and verified by regression tests in `kanban/tests/api/test_issue_trees.py` and refreshed `docs/qa/KAN-917/` artifacts with zero blocking defects.

Verdict: **APPROVED**
