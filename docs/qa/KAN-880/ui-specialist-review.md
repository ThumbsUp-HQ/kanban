# UI, UX & AX Specialist Gate Review: KAN-880 (`[KB-MCP-AX-04]`)

- **Ticket:** `KAN-880` (`[KB-MCP-AX-04] Collapse search_tickets to 3-Param Query DSL with Cross-Project Priority/State/Label Filters & Stripped YAML Rows`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-880-d0150c17`
- **Commit Audited:** `1692ca8385315fa0819bb3242124d47b88e51dce`
- **Screenshots:** `N/A - Non-UI Backend/MCP Ticket`

---

## 1. Round-2 Re-Verification of Prior `CHANGES_REQUESTED` Items (All Resolved)

1. **Automated 50-Item `< 8,500`-Byte Wire YAML & Zero-Match Assertions (`mcp/tests/agent/test_search_tickets.py:1329-1406`):**
   - `test_kan880_50_item_wire_bytes_under_8500` seeds 50 assigned tickets in project `W50`, calls `search_tickets(query="project:W50", limit=50)` over JSON-RPC `/mcp/agent`, and asserts `len(raw_yaml.encode("utf-8")) < 8500`, `parsed_50["total"] == 50`, `len(parsed_50["items"]) == 50`, and `_assert_stripped_response(parsed_50)`.
   - Also verifies `search_tickets(query="project:W50 unmatchable_kan880_token", limit=50)` returns `isError: False` with `{"total": 0, "items": []}`.
2. **Unified Target-Module Coverage (`TOTAL: 96%`) & Full Diff Coverage (`docs/qa/KAN-880/unit-test-results.txt`, `kanban/tests/api/test_search.py:1395-1409`):**
   - Cross-project `label_match="all"` and `label_match="any"` on `label_names` are now exercised in `test_search.py:1395-1409`, raising `kanban/services/view_dsl.py` coverage to `96%`.
   - `docs/qa/KAN-880/unit-test-results.txt` reports `652 passed` (`mcp/tests/`), `20 passed` (`test_search.py`, `test_views.py`, `test_query_engine.py`), `9 passed` (`test_feature_comparison_parity.py`), and `56 passed` (`agent/tests/`), with `TOTAL: 96%` across all 8 target modules (`mcp/surfaces/agent/__init__.py` `100%`, `mcp/query_dsl.py` `98%`, `mcp/surfaces/agent/search_tickets.py` `98%`, `mcp/scoping.py` `97%`, `mcp/cli/schema_cli.py` `96%`, `kanban/services/view_dsl.py` `96%`, `agent/tools/schemas.py` `94%` where lines `56-58` are pre-existing `_RepoReadFileArgs`, and `kanban/api/v1/schemas/views.py` `86%` where 100% of `KAN-880` diff lines `142-149` and `167-173` are covered and missed lines are pre-existing view validators).
   - `docs/qa/KAN-880/message-to-reality-checker.md` uses `< 100`-line Turn-1 file slices, and `git-diff.patch` (`3,868` lines) plus `changed-files-manifest.txt` (`18` entries) match the remediated commit cleanly.

---

## 2. Query DSL, Schema & Wire Ergonomics Audit

1. **3-Parameter `SEARCH_TICKETS_SCHEMA` & Gate Harness Description (`mcp/surfaces/agent/search_tickets.py:33-50`, `agent/tools/schemas.py:152-160`):**
   - Publishes strictly `query` (`maxLength: 500`, 1-line DSL summary), `limit` (`1..50`, default `20`), and `cursor` (`maxLength: 200`) with `additionalProperties: False`, cutting schema JSON size by `59.95%` (`1111 B -> 445 B` in `docs/qa/KAN-880/search-dsl-benchmark.yaml`) and advertising full DSL syntax to transition-gate agents.
2. **Bounded O(N) DSL Parser & Legacy Pre-Validation Translator (`mcp/query_dsl.py:24-821`):**
   - Single-pass O(N) parser (`<= 500` chars, `<= 32` tokens, `<= 20` comma items, zero backtracking regexes) rejects UTF-16 lone surrogates (`INVALID_UTF8_SURROGATE`) before UTF-8 encoding, parses mid-token quotes (`state:"In Progress",Todo`, `-state:"Won't Fix",Cancelled`), emits `valid_options` on invalid enum values, supports `query="help"` / `query="help project:KAN"`, and translates all 17 legacy top-level parameters via `ToolSpec.pre_validate`.
3. **Stripped Named YAML Rows, Collision Prefixing & `KAN-843` Scope Hints (`mcp/surfaces/agent/search_tickets.py:234-348`):**
   - Projects each hit strictly to `{key, summary, state, priority, assignees?}` with zero `mode`, `executed_mode`, `next`, `match_reason`, `stage`, `workspace`, `issue_key`, `sequence_number`, or `description_markdown` bloat (`55.20%` 50-ticket YAML byte reduction: `12961 B -> 5806 B`).
   - Prefixes `ws/KEY-N` strictly on multi-workspace key collisions, degrades missing filter references to `{total: 0, items: []}`, and places `projects_matched` + single-line `scope_hint` immediately between `total` and `items` when unscoped (omitting both when scoped).
4. **CLI Parity & DSL Scope Confinement (`mcp/cli/schema_cli.py:553-579, 881-912`, `mcp/scoping.py:555-639, 707-799`):**
   - Preserves `search-tickets --project help` exit code `2` with JIT YAML help, forwards `--project`, `--workspace`, `--lod`, array filter flags, and `--filter` before `pre_validate`, and enforces `ScopeMode.PROJECT` and `CredentialBoundary` checks on DSL `project:`, `workspace:`, and `parent:` tokens exclusively when `tool_name == "search_tickets"`.

---

Verdict: APPROVED
