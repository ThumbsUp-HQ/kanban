## Turn-1 Primary Source Files

| File Path | Line Range | What to Verify |
| :--- | :---: | :--- |
| `mcp/query_dsl.py` | `L114-L195`, `L196-L274` | `SearchQueryAst`, `assert_no_surrogates()` (`INVALID_UTF8_SURROGATE` fail-closed before UTF-8 encode), O(N) `_scan_quoted_segment()`, `_scan_single_qualifier_atom()`, `_scan_qualifier_values()` (`state:"In Progress",Todo`), `_tokenize_dsl()` (`<=32` tokens, `<=20` items) |
| `mcp/query_dsl.py` | `L300-L390`, `L391-L470`, `L471-L535` | `_apply_project_qualifier()` (`ws/KEY`), `_apply_is_qualifier()`, `_apply_qualifier_token()`, `parse_search_query_dsl()` (`<=500` chars, `valid_options` on invalid enum, `help` vs `help project:KAN`) |
| `mcp/query_dsl.py` | `L546-L635`, `L636-L690` | `_validate_legacy_scalar_fields()`, `_validate_legacy_collections()` rejecting invalid legacy scalar/list fields |
| `mcp/query_dsl.py` | `L691-L760`, `L761-L821` | `_build_legacy_dsl_tokens()`, `normalize_search_tickets_args()` rejecting unknown keys and emitting strictly `{"query", "limit", "cursor"}` |
| `mcp/surfaces/agent/search_tickets.py` | `L33-L100`, `L102-L155`, `L156-L205` | 3-param `SEARCH_TICKETS_SCHEMA` (`additionalProperties: False`), `_resolve_project_key()`, `_resolve_assignees()`, `_resolve_cycles()`, `_resolve_modules()`, `_resolve_parent_ref()` (`NOT_FOUND` -> empty, never raising `NOT_FOUND`) |
| `mcp/surfaces/agent/search_tickets.py` | `L207-L300`, `L301-L365`, `L366-L434` | `_compose_search_filters()`, `_attach_scope_metadata()`, `_project_stripped_row()` / `_project_stripped_rows()` (`ws/KEY-N` only on collision; zero bloat fields), `_build_search_payload()`, `search_tickets()` (`ScopeMode.PROJECT` pinning & JIT `help`) |
| `mcp/surfaces/agent/__init__.py` | `L22-L27`, `L58-L69` | Registers `pre_validate=normalize_search_tickets_args` on `search_tickets` `ToolSpec` |
| `mcp/scoping.py` | `L555-L639`, `L707-L799` | `_extract_search_tickets_dsl_targets()`, `_validate_search_tickets_pinned_scope()`, `_extract_project_targets(tool_name=...)`, `_check_boundary_allowlists()` parsing `query` ONLY when `tool_name == "search_tickets"` |
| `mcp/cli/schema_cli.py` | `L553-L579`, `L895-L912` | Forwards `--project`, `--workspace`, `--lod`, `--filter` into `search_tickets` and runs `spec.pre_validate` after `--project help` exit-2 check |
| `kanban/api/v1/schemas/views.py` | `L140-L185` | Adds `priority_slugs`, `state_names`, `exclude_state_names`, `label_names` (`max_length=MAX_ARRAY_ITEMS`) to existing `FilterSpec` without adding any new Pydantic model class |
| `kanban/services/view_dsl.py` | `L100-L176`, `L227-L308`, `L406-L442` | Aliased subqueries (`ws_filter_sub`, `pp_filter_sub`, `pl_filter_sub`, `cyc_filter_sub`) correlated to `project.id` or `Issue.project_id`, plus cross-project `state_groups` |
| `kanban/services/search.py` | `L180-L207`, `L384-L406`, `L1515-L1531` | `_serialize_filters_for_hash()` bound into `_compute_query_hash()`, `state_names` in `_resolve_issue_state_group_policy()`, and `request.filters` bound into `search_issues()` cursor HMAC |
| `agent/tools/schemas.py` | `L152-L162` | Updates `search_tickets` description for DSL qualifiers while keeping strict `_SearchArgs` |
| `mcp/tests/agent/test_search_tickets.py` | `L110-L205`, `L215-L270` | Stripped YAML assertions and boundary validation / cursor pagination tests |
| `mcp/tests/agent/test_search_tickets.py` | `L990-L1080`, `L1081-L1170`, `L1171-L1260` | DSL parser bounds/surrogates/quotes, legacy normalization, `NOT_FOUND` -> empty, JIT `help`, `KAN-843` scope/fixture guards |
| `mcp/tests/agent/test_search_tickets.py` | `L1261-L1350`, `L1351-L1406` | Legacy scalar validation edge branches, resolver edges, and automated 50-item `< 8500`-byte wire YAML assertion |
| `mcp/tests/test_connection_scoping.py` | `L1146-L1212` | `search_tickets` DSL `project:` / `parent:` scope & boundary guards, `docs.search` exemption, and `ws/KEY` collision prefixing |
| `mcp/tests/cli/test_kanban_cli_parity.py` | `L702-L756` | CLI `--project help` exit 2 and `--project`/`--workspace`/`--lod`/`--filter` forwarding parity |
| `kanban/tests/api/test_search.py` | `L1256-L1330`, `L1331-L1390`, `L1391-L1449` | Cross-project `FilterSpec` (`priority_slugs`, `state_names`, `exclude_state_names`, `label_names`, `label_match="all"`, `state_groups`) and `422 INVALID_CURSOR` tampering test |

# Reality Checker Forensic Verification Packet - KAN-880

**Scope:** `N/A - Non-UI Ticket` (`[KB-MCP-AX-04] Collapse search_tickets to 3-Param Query DSL with Cross-Project Priority/State/Label Filters & Stripped YAML Rows`).

## Summary of Proof & Security Notes

- **Bounded O(N) DSL Parser & Surrogate Fail-Closed Guard:** `mcp/query_dsl.py` parses `search_tickets` `query` strings in single-pass O(N) time (`<=500` chars, `<=32` tokens, `<=20` items per qualifier, zero backtracking regexes) and rejects UTF-16 lone surrogates (`INVALID_UTF8_SURROGATE`) before `.encode("utf-8")`. Supports mid-token quotes (`state:"In Progress",Todo`, `-state:"Won't Fix",Cancelled`), `project:`/`p:` (including `ws/KEY`), `workspace:`/`ws:`, `stage:`, `priority:`/`pri:`, `assignee:` (`@me|me|@handle|@email|unassigned`), `label:`, `cycle:`, `module:`, `gate:`/`gate_status:`, `parent:`, `is:` (`closed|open|blocked|unblocked|fixture|fixtures`), `mode:`, and `help` (`help` / `help project:KAN`).
- **3-Param Schema & Stripped YAML Output:** `SEARCH_TICKETS_SCHEMA` exposes strictly `{"query", "limit", "cursor"}` with `additionalProperties: False`. `normalize_search_tickets_args()` is registered on `ToolSpec.pre_validate` and validates/translates all 17 legacy keys cleanly. `search_tickets()` emits `{total, projects_matched?, scope_hint?, items: [{key, summary, state, priority, assignees?}], next_cursor?}` (prefixing `ws/KEY-N` only on multi-workspace key collisions, and returning `{total: 0, items: []}` on `NOT_FOUND`).
- **Cross-Project `FilterSpec`, Cursor HMAC Binding & Scoping Bypass Guard:** `FilterSpec` adds `priority_slugs`, `state_names`, `exclude_state_names`, `label_names` with zero new Pydantic model classes (OpenAPI metrics `332/439/469` untouched). `view_dsl.py` uses aliased subqueries correlated to `project.id` or `Issue.project_id`, and `search.py` binds canonical `request.filters` into `_compute_query_hash()`. `mcp/scoping.py` enforces DSL `project:`/`parent:` guards ONLY when `tool_name == "search_tickets"` without misparsing `docs.search(query=...)`.
- **Tests & Coverage (`docs/qa/KAN-880/unit-test-results.txt`):**
  - Full `mcp/tests/` under `pytest -W error`: `652 passed` (`0` failures, `0` warnings).
  - API search, views, and query-engine (`kanban/tests/api/test_search.py`, `test_views.py`, `kanban/services/test_query_engine.py`): `20 passed`.
  - Agent tool/schema parity (`test_mcp_read_tools.py`, `test_repo_view_image.py`, `test_ollama_schema_and_retry.py`, `test_schema_utils.py`): `56 passed`.
  - Unified target-module coverage (`TOTAL: 96%`): `mcp/query_dsl.py` `98%`, `mcp/surfaces/agent/search_tickets.py` `98%`, `mcp/surfaces/agent/__init__.py` `100%`, `mcp/scoping.py` `97%`, `mcp/cli/schema_cli.py` `96%`, `kanban/services/view_dsl.py` `96%`, `agent/tools/schemas.py` `94%` (pre-existing L56-58), `kanban/api/v1/schemas/views.py` `86%` (pre-existing validators; all KAN-880 lines covered).
  - OpenAPI parity (`test_feature_comparison_parity.py` excluding unrelated host wiki date check `test_feature_comparison_markdown_parity`): `9 passed, 1 deselected`; `332` paths, `439` ops, `469` schemas untouched.
- **Static Checks & Secret Gate (`docs/qa/KAN-880/build-check.txt`):** `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `check_no_dashes --all`, and `secret_scan_gate.py --staged` all pass cleanly.
- **Byte Benchmark (`docs/qa/KAN-880/search-dsl-benchmark.yaml`):** `SEARCH_TICKETS_SCHEMA` JSON reduced `59.95%` (`1111B -> 445B`), 50-ticket YAML reduced `55.20%` (`12961B -> 5806B`), combined `55.58%` (`14072B -> 6251B`, `>=50%` threshold).
- **Screenshots:** `N/A - Non-UI Ticket`.
