# API, Security & Backend Architecture Specialist Gate Review: KAN-880

- **Ticket:** `KAN-880` (`[KB-MCP-AX-04] Collapse search_tickets to 3-Param Query DSL with Cross-Project Priority/State/Label Filters & Stripped YAML Rows`)
- **Reviewed Commit:** `1692ca8385315fa0819bb3242124d47b88e51dce` (remediated from `547752886470d7cae86777021af6322fb5991ea5`)
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-880-d0150c17`
- **Reviewer:** `backend-architect` (Native Custom Subagent)

---

## 1. Executive Summary

Both Round-1 QA packet and coverage items have been remediated cleanly in `1692ca8385315fa0819bb3242124d47b88e51dce`:

1. **Turn-1 Line Ranges & QA Manifest (`docs/qa/KAN-880/message-to-reality-checker.md` & `changed-files-manifest.txt`):**
   - `mcp/tests/cli/test_kanban_cli_parity.py` is bounded accurately to `L702-L756` (actual file length `756`), every Turn-1 slice across all 19 rows is `< 100` lines and within actual file bounds, and `changed-files-manifest.txt` contains 18 canonical `<64-hex>  <path>` entries.
2. **Unified `96%` Target-Module Coverage & `LabelMatch.ALL` Verification (`docs/qa/KAN-880/unit-test-results.txt` & `kanban/tests/api/test_search.py:1397-1413`):**
   - `test_kan880_cross_project_filter_spec_and_cursor_binding` now exercises both `label_match="all"` and `label_match="any"` across `label_names`, lifting `kanban/services/view_dsl.py` to `96%` and combined target-module coverage to **`96%` (`2,187` statements, `652` + `20` + `56` passing tests under `-W error`)**.
   - Every line added or modified by `KAN-880` in `agent/tools/schemas.py` (`L152-L162`, module `94%` due only to pre-existing `L56-58`) and `kanban/api/v1/schemas/views.py` (`L142-L170`, module `86%` due only to pre-existing unrelated view validators) is `100%` covered.
   - `mcp/tests/agent/test_search_tickets.py:1329-1406` (`test_kan880_50_item_wire_bytes_under_8500`) deterministically proves 50-item wire YAML output stays `< 8,500` bytes with stripped rows.

---

## 2. Detailed Security & Architecture Verification

### 2.1 Bounded O(N) Query DSL Parser & Legacy Normalizer (`mcp/query_dsl.py`) (PASS)
- **O(N) Single-Pass Tokenizer (`L114-L274`):** Enforces `MAX_QUERY_LEN = 500`, `MAX_TOKENS = 32`, `MAX_ARRAY_ITEMS = 20`, `MAX_LIMIT = 50`, and `MAX_CURSOR_LEN = 200` without backtracking regular expressions (`98%` module coverage).
- **Fail-Closed Surrogate & Mid-Token Quote Handling:** `assert_no_surrogates()` rejects UTF-16 lone surrogates (`0xD800..0xDFFF`) with `VALIDATION_FAILED` (`INVALID_UTF8_SURROGATE`) prior to any UTF-8 encoding. `_scan_quoted_segment` and `_scan_qualifier_values` parse mid-token quotes (`state:"In Progress",Todo`, `-state:"Won't Fix",Cancelled`) and fail closed on unclosed quotes or trailing characters.
- **Strict Enum & Conflict Validation (`L300-L535`):** Validates `stage:`, `priority:`/`pri:`, `gate:`/`gate_status:`, `is:` (`closed|open|blocked|unblocked|fixture|fixtures`), and `mode:` (`lexical|hybrid`) with `valid_options` populated on `KbMcpError`, and rejects conflicting `is:closed`/`is:open`, `is:blocked`/`is:unblocked`, or conflicting `project:`/`workspace:` qualifiers.
- **Strict Legacy Translation (`L546-L821`):** `normalize_search_tickets_args` (registered on `ToolSpec.pre_validate` in `mcp/surfaces/agent/__init__.py:66`) validates all 17 legacy fields, rejects unknown keys with `valid_options=["cursor", "limit", "query"]`, and emits strictly `{"query", "limit", "cursor"}`.

### 2.2 Cross-Project `FilterSpec`, Cursor HMAC Binding & `KAN-843` Preservation (PASS)
- **`kanban/api/v1/schemas/views.py:140-185`:** Adds `state_names`, `exclude_state_names`, `priority_slugs`, and `label_names` (`max_length=MAX_ARRAY_ITEMS`) directly to `FilterSpec` without adding new Pydantic schema classes, keeping OpenAPI counts frozen at `332` paths, `439` operations, and `469` schemas (`test_codebase_metrics_parity` PASS).
- **`kanban/services/view_dsl.py:100-176, 227-268`:** Correlates aliased `WorkflowState`, `ProjectPriority`, `ProjectLabel`, and `Cycle` subqueries to `project.id` when project-scoped or `Issue.project_id` when cross-project (`96%` module coverage).
- **`kanban/services/search.py:180-207, 384-406, 1515-1555`:**
  - `_serialize_filters_for_hash(filters)` binds canonical `FilterSpec` JSON into `_compute_query_hash()`, rejecting tampered filter cursors with `422 INVALID_CURSOR`.
  - `_resolve_issue_state_group_policy()` honors explicit `filters.state_names` while preserving board-triage ordering on empty free-text queries.
  - Preserves `KAN-843` 3-layer anti-enumeration (`FORCE RLS` + `ERA` explicit `DENY` + `CredentialBoundary`), `include_fixtures` (`is:fixture` / `is:fixtures`), and post-RLS `projects_matched` + `scope_hint` on unscoped searches (`0` extra tokens when project-scoped).

### 2.3 `mcp/scoping.py` DSL Bypass Guard, Stripped YAML & CLI Parity (PASS)
- **`mcp/scoping.py:555-639, 707-799`:**
  - `_validate_search_tickets_pinned_scope()` blocks foreign `project:`/`p:`, `workspace:`/`ws:`, and `parent:` qualifiers inside `arguments["query"]` with `CONNECTION_SCOPE_VIOLATION` under `ScopeMode.PROJECT`.
  - `_extract_project_targets()` and `_check_boundary_allowlists()` inspect `arguments["query"]` **strictly when `tool_name == "search_tickets"`** (`KEY_SCOPE_VIOLATION` on unauthorized projects/parents, zero misparsing of `docs.search(query=...)`; `97%` module coverage).
- **`mcp/surfaces/agent/search_tickets.py:33-100, 270-434` & `docs/qa/KAN-880/search-dsl-benchmark.yaml`:**
  - `SEARCH_TICKETS_SCHEMA` JSON shrinks `59.95%` (`1,111B -> 445B`), 50-ticket YAML shrinks `55.20%` (`12,961B -> 5,806B`), `NOT_FOUND` on project/assignee/cycle/module/parent returns `{total: 0, items: []}`, and `ws/KEY-N` prefixing activates strictly on multi-workspace key collisions (`98%` module coverage).
- **`mcp/cli/schema_cli.py:553-579, 880-920`:** Preserves `search-tickets --project help` exit code `2` and forwards `--project`, `--workspace`, `--lod`, and `--filter` before `spec.pre_validate` (`96%` module coverage).

Verdict: APPROVED
