## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `mcp/scoping.py` | `L12-L18, L539-L669, L680-L702` | Primary Source |
| `mcp/surfaces/agent/complete_work.py` | `L24-L30, L212-L235, L285-L291` | Primary Source |
| `mcp/tests/agent/test_sec_mcp_006.py` | `L1-L425` | Test |

---

# KAN-682 Forensic Proof Packet (SEC-MCP-006 / CWE-863)

Ticket: KAN-682 (`[SEC-MCP-006][HIGH] Project-Pinned Connection Scope Bypasses on Batch identifiers, create_ticket Early Return, and Unchecked Parameters`)
Branch: `fix/KAN-682-mcp-project-pin-bypasses` (stacked on `fix/KAN-681-mcp-body-cap-session-dos`)

## Root Cause Closed

In Mode C project-pinned connections (`/mcp/{surface}/w/{ws}/p/{project}`), `enforce_connection_scope_on_tool_call()` in `mcp/scoping.py` previously:
1. Returned early when `arguments["project"]` matched `scope.project_key`, bypassing validation of `parent`, `identifier`, `identifiers[]`, `children[]`, and nested fields on `create_ticket`.
2. Checked only `identifier or parent or ticket or id` via short-circuit `or`, skipping `identifiers[]` (used by batch `complete_work`), `source`, `target`, `issue`, `issue_key`, `links[].target`, `children[]`, and `project:<KEY>` / `issue:<KEY>-<N>` prefixes.
3. Left `complete_work` / `_complete_single` without defense-in-depth enforcement when invoked directly under a pinned `McpRequestContext`.

## Implementation & Evidence Mapping

1. **Removed Early Return & Exhaustive Field/Batch/Nested Validation (`mcp/scoping.py` L539-699)**
   - Expanded `_MUTATING_SCOPED_TOOLS` (`L539-562`) and `_TARGET_SCALAR_FIELDS` (`L563-572`: `identifier`, `parent`, `ticket`, `id`, `source`, `target`, `issue`, `issue_key`).
   - Added `_raise_pinned_scope_violation()` (`L575-595`), `_validate_pinned_issue_ref()` (`L598-617`, checking `project:<KEY>`, `issue:<KEY>-<N>`, and `<KEY>-<N>`), `_enforce_children_targets()` (`L620-634`, checking nested `children[].project` and nested targets), and `_enforce_nested_targets()` (`L637-659`, iterating ALL scalar fields, `identifiers[]`, `links[].target`, and `children[]`, with `skip_fields=frozenset({"source"})` exclusively for `link_knowledge` where `source` is a doc slug/UUID rather than an issue key).
   - Updated `enforce_connection_scope_on_tool_call()` (`L662-699`) to never return early after validating/auto-filling `arguments["project"]`, and to enforce `target_kind == "project"` target project keys (normalizing optional `project:` prefix).

2. **Defense-in-Depth Before Any Batch Mutation (`mcp/surfaces/agent/complete_work.py` L211-228, L288)**
   - Added `_enforce_complete_work_scope(arguments)` (`L211-218`) calling `enforce_connection_scope_on_tool_call("complete_work", arguments, ctx.connection_scope)` when a pinned `McpRequestContext` is active.
   - Wired `_enforce_complete_work_scope(arguments)` before `_batch_identifiers(arguments)` in `complete_work()` (`L227`) and before any HTTP request in `_complete_single()` (`L288`), guaranteeing zero partial upstream mutations on poisoned batches such as `["ALLOWED-1", "FOREIGN-2"]`.

3. **Automated Security & Parity Tests (`mcp/tests/agent/test_sec_mcp_006.py`)**
   - `test_case_1_authorized_happy_path_non_regression`: Authorized Mode C project-pinned `create_ticket`, `update_ticket`, `link_objects`, `link_knowledge`, `complete_work(identifiers=[...])`, and `create_ticket(children=[...])` succeed cleanly.
   - `test_case_2_exploit_bypass_closure_sec_mcp_006`: Blocks early-return `create_ticket(project="ALLOWED", parent="FOREIGN-1")`, short-circuit `or` bypass, `complete_work(identifiers=["ALLOWED-1", "FOREIGN-2"])`, `source`/`target`/`issue`/`issue_key`/`links[]`/`children[]` bypasses, and `project:FOREIGN`/`issue:FOREIGN-1`/`target_kind="project"` vectors at both ASGI `McpProtocolHandler` and direct `complete_work()` / `_complete_single()` with zero upstream HTTP requests.
   - `test_case_3_environment_and_mode_compatibility_parity`: Verifies Mode A (Global), Mode B (Workspace), Mode C (Project-Pinned) parity, lowercase normalization, empty `"project:"` handling, and read-tool non-blocking behavior.
   - `test_case_4_resource_concurrency_and_boundary_limits`: Verifies exact 25-item batch tail rejection (`index 24`) and 10 concurrent mixed allowed/poisoned ASGI sessions (`5` valid complete-work requests succeed, `5` poisoned batches fail with zero `FOREIGN-*` requests leaked upstream).

## Verification Proof Index

- `docs/qa/KAN-682/git-diff.patch`: Unified diff scoped strictly against `fix/KAN-681-mcp-body-cap-session-dos`.
- `docs/qa/KAN-682/build-or-typecheck.txt` & `docs/qa/KAN-682/build-check.txt`: `ruff check .`, `ruff format --check .` (3590 files), `mypy` (1537 source files, 0 issues), `lint-imports` (2 kept, 0 broken), `python -m scripts.check_no_dashes --all` - all exited `0`.
- `docs/qa/KAN-682/unit-test-results.txt`:
  - `pytest mcp/tests/agent/test_sec_mcp_006.py mcp/tests/test_connection_scoping.py -v -W error`: `18 passed in 0.14s` (0 warnings).
  - `pytest kanban/tests/contracts/test_storage_and_url_contracts.py kanban/tests/mcp/ -q`: `20 passed in 7.78s`.
  - `pytest mcp/tests/ -n 8 -q --cov=mcp --cov-report=term-missing`: `522 passed in 47.51s`, total `mcp` coverage `96%`; touched files: `mcp/scoping.py` `98%`, `mcp/surfaces/agent/complete_work.py` `99%`, `mcp/tests/agent/test_sec_mcp_006.py` `97%`.
- `docs/qa/KAN-682/contract-sample.json`: Machine-readable `SEC-MCP-006` contract evidence sample.
- `docs/qa/KAN-682/changed-files-manifest.txt`: `sha256sum` over all changed files and proof artifacts, verified with `sha256sum -c`.
