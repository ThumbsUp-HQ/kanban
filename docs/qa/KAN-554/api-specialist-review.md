# KAN-554 API Specialist Review

Status: APPROVED

## Scope Reviewed
- `agent/gates/runner.py` (`_load_issue_comments`)
- `agent/harnesses/in_app_sdk.py` (`MAX_TOOL_OUTPUT_BYTES`, `MAX_TOTAL_TOOL_OUTPUT_BYTES`, `MAX_TURNS_LIMIT`, `MAX_TOOL_CALLS_LIMIT`, `HARDENED_GATE_PREAMBLE`)
- `agent/tools/repo_tools.py` (`MAX_TREE_ENTRIES`, `_filter_tree_lines`, `BareGitRepoToolkit.repo_tree`)
- `agent/GEMINI.md`
- `agent/tests/gates/test_gate_runner_context_loading.py`
- `agent/tests/harnesses/test_in_app_sdk_clean_room_budgets.py`
- `docs/qa/KAN-554/unit-test-results.txt`, `docs/qa/KAN-554/build-check.txt`, `docs/qa/KAN-554/git-diff.patch`

## Technical Findings
1. **Clean-Room Comment Filtering (`agent/gates/runner.py`):**
   - `_load_issue_comments()` filters out comments authored by `AgentDefinition.principal_id` using a SQL `NOT IN` subquery scoped to `AgentDefinition.workspace_id == IssueComment.workspace_id` with `AgentDefinition.principal_id.is_not(None)` before `.order_by(IssueComment.created_at.asc()).limit(MAX_GATE_COMMENTS)` (200).
   - Because filtering happens by principal identity in SQL rather than comment body prefixes, untrusted users cannot spoof gate markers to hide comments, and prior automated gate comments cannot displace human comments from the 200-row cap.
   - `test_load_issue_comments_sql_excludes_agent_authors_before_limit` compiles the SQLAlchemy statement with the PostgreSQL dialect and verifies `NOT IN`, `agent_definitions.principal_id IS NOT NULL`, and `NOT IN` ordering before `LIMIT`.
2. **Directory & Budget Scaling (`agent/tools/repo_tools.py`, `agent/harnesses/in_app_sdk.py`):**
   - `MAX_TREE_ENTRIES` is raised from 500 to 1000, and `_filter_tree_lines()` collapses paths deeper than `max_depth` into deduplicated `040000 tree -` directory entries (`seen_dirs`), emitting `[TRUNCATED after 1000 entries - pass a narrower path]` when the cap is reached.
   - `InAppSdkHarness` budgets are raised to `MAX_TOOL_OUTPUT_BYTES = 32_768` (32 KiB), `MAX_TOTAL_TOOL_OUTPUT_BYTES = 81_920` (80 KiB), `MAX_TURNS_LIMIT = 7`, and `MAX_TOOL_CALLS_LIMIT = 28` (aligned with the 8-turn ceiling including the final verdict turn).
   - `HARDENED_GATE_PREAMBLE` preserves `{delimiter}` and `{nonce}` placeholders and adds `CLEAN-ROOM RULES` instructing `<TICKET_ID>` / `<ISSUE_KEY>` / `<KEY>` substitution via `transition.issue` and verification against `repo_context.head_commit`.
3. **Verification Proof:**
   - `docs/qa/KAN-554/unit-test-results.txt` reports `251 passed in 11.44s` with `95%` combined coverage (`agent/gates/runner.py`: `93%`, `agent/harnesses/in_app_sdk.py`: `98%`, `agent/tools/repo_tools.py`: `95%`).
   - `docs/qa/KAN-554/build-check.txt` reports `ruff check`, `ruff format --check`, `mypy` (168 source files), `lint-imports` (2 contracts kept, 0 broken), and `check_no_dashes` passing with `EXIT_CODE: 0`.
