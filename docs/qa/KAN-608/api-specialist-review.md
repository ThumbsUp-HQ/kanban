# API & MCP Specialist Review: KAN-608 (`[KB-MCP-ZERO-INSTRUCTION-BOARD-TRIAGE]`)

- **Verdict:** `APPROVED`
- **Reviewer:** Backend Architect (API & MCP Specialist)
- **Reviewed Commit:** `6b4cf639`
- **Scope:** Zero-instruction 2-step MCP board triage (`search_tickets` -> `read_ticket`), `lod="low"` alias, generalized open-board stage ordering with HMAC keyset pagination, canonical `stage` projection, trailing `next` affordance, `/mcp/agent` `initialize` instructions, `/llms.txt` Section 1b, and skill updates.

---

## 1. Files & Artifacts Audited

- `kanban/api/v1/schemas/search.py` (`StateGroupName`, `IssueSearchItem.stage`, `IssueSearchRequest.state_groups` / `include_closed`)
- `kanban/services/search.py` (`_resolve_issue_state_group_policy`, deterministic board-triage ordering, `_encode_board_scan_cursor` / `_decode_board_scan_cursor`, `state_group` projection)
- `mcp/lod.py` (`parse_lod` `"low"` alias, `_SUMMARY_ISSUE_KEYS` `"stage"`, null-omitting `stage` projection)
- `mcp/surfaces/agent/search_tickets.py` (`SEARCH_TICKETS_SCHEMA`, `lod="low"` default, `state_groups` / `include_closed` validation, multi-item `standard` preview cap, trailing `next` hint)
- `mcp/surfaces/agent/read_ticket.py` (`READ_TICKET_SCHEMA` `"low"` alias, `parse_lod` tier dispatch, `stage` extraction)
- `mcp/protocol.py` (`/mcp/agent` `initialize` `instructions`)
- `kanban/ops/llms_txt.py` (`/llms.txt` Section 1b and model-tier text sync)
- `.agents/skills/kanban-agent-manager/SKILL.md` and `.agents/skills/kanban-ticket/SKILL.md`
- `mcp/tests/agent/test_search_tickets.py`, `mcp/tests/test_lod_help.py`, `mcp/tests/test_protocol.py`, `mcp/tests/test_schema_budget.py`, `kanban/tests/api/test_llms_txt.py`
- `docs/qa/KAN-608/git-diff.patch` (1,371 lines)
- `docs/qa/KAN-608/unit-test-results.txt` (72 passed)
- `docs/qa/KAN-608/build-check.txt` (`ruff check`, `ruff format --check`, `mypy`, `scripts.check_no_dashes` all exit 0)
- `docs/qa/KAN-608/sample-board-scan.yaml` (live YAML capture of custom-state board scan)

---

## 2. Verification Matrix

### 2.1 `lod="low"` Alias & MCP Schema Token Budget - PASS
- `mcp/lod.py` (`parse_lod`): maps `"low"` (trimmed, case-insensitive) to `Lod.SUMMARY` and updates validation errors/hints to document `low`, `summary`, `standard`, `full`.
- `mcp/surfaces/agent/search_tickets.py`:
  - `SEARCH_TICKETS_SCHEMA` sets `lod` enum to `["low", "summary", "standard"]` with `"default": "low"`, adds `state_groups` (`type: ["array", "string"]`, `maxItems: 5`) and `include_closed` (`type: "boolean"`), and trims redundant descriptions to keep schema size compact.
  - `_validate_enums` and `_validate_collections_and_flags` strictly validate `lod`, `state_groups` (`"open"` or up to 5 valid `StateGroupName` items), and `include_closed` (strict `bool`).
  - `_execute_search_request` caps `description_markdown` at 400 chars when `lod="standard"` returns multiple items, pointing callers to `read_ticket(identifier='<key>')`.
- `mcp/surfaces/agent/read_ticket.py`:
  - `READ_TICKET_SCHEMA` and `_validate_read_arguments` accept `lod="low"` alongside `summary`, `standard`, `full` (retaining `"default": "standard"`).
  - `read_ticket` resolves `tier = parse_lod(lod)` so `lod="low"` skips link/comment/activity/workpad fetches and returns summary projection including `stage`.
- Schema token budget: `mcp/tests/test_schema_budget.py::test_schema_budget_agent_tools` (`<= 2,450` tokens) and `test_schema_budget_docs_tools` (`<= 1,350` tokens) both pass.

### 2.2 Generalized Open-Board Default, Deterministic Ordering & Backward Compatibility - PASS
- `_resolve_issue_state_group_policy()` in `kanban/services/search.py`:
  - Defaults to `_OPEN_STATE_GROUPS = ("started", "unstarted", "backlog")` (excluding `completed` and `cancelled`) on generic board scans (`not clean_query`, no explicit `filters.state_ids` / `filters.state_groups`, and `include_closed is not True`), or when `state_groups="open"` or `include_closed=False`.
  - Preserves backward compatibility: keyword queries (`query="milestone"`), explicit state filters (`states=["Shipped"]`), explicit `state_groups=["completed"]`, and `include_closed=True` all surface closed tickets as expected (verified in `test_kan608_state_groups_filters_and_read_ticket_low`).
- Board-triage ordering (`use_board_triage_sort = not clean_query`) uses a deterministic 6-column SQL tuple order:
  1. `stage_rank` (`started=1 -> unstarted=2 -> backlog=3 -> completed=4 -> cancelled=5`)
  2. `-coalesce(WorkflowState.sort_order, -1)` (pushes low-`sort_order` idea-parking states like `Crazy_Ideas` after active `started` states like `Active Review` and `In Progress`)
  3. `priority_rank` (`urgent=0 -> high=1 -> medium=2 -> low=3 -> none=4`)
  4. `coalesce(Issue.board_rank, "")`
  5. `coalesce(Issue.sequence_id, 0)`
  6. `issue_query.c.id`
- Live proof in `docs/qa/KAN-608/sample-board-scan.yaml` confirms exact order across custom states: `CUSTOM-10 (Active Review)` -> `CUSTOM-9 (In Progress, urgent)` -> `CUSTOM-8 (In Progress, low)` -> `CUSTOM-7 (Crazy_Ideas, started, sort_order=0)` -> `CUSTOM-6 (Queued, high)` -> `CUSTOM-5 (Queued, medium, rank a00004)` -> `CUSTOM-4 (Queued, medium, rank a00005)` -> `CUSTOM-3 (Icebox, backlog)`, excluding `CUSTOM-1 (Shipped)` and `CUSTOM-2 (Dropped)`.
- Keyset pagination (`_encode_board_scan_cursor` / `_decode_board_scan_cursor`) uses HMAC-SHA256 signatures verified via `hmac.compare_digest` and bound to `q_hash` (incorporating triage mode and `state_groups`), rejecting tampered, malformed, or cross-query cursors with `422 INVALID_CURSOR`.

### 2.3 Canonical `stage` Field & Trailing `next` Affordance - PASS
- `kanban/api/v1/schemas/search.py` and `kanban/services/search.py` project `WorkflowState.state_group` into `IssueSearchItem.stage` across both lexical and hybrid search paths.
- `mcp/lod.py` includes `"stage"` in `_SUMMARY_ISSUE_KEYS` and omits it when `None` to avoid noisy null fields on legacy payloads.
- `mcp/surfaces/agent/search_tickets.py` appends the 1-line recency-biased trailing affordance `next: "Inspect one ticket at a time via read_ticket(identifier='<key>') in order: started -> unstarted -> backlog."` as the final key on `Lod.SUMMARY` (`lod="low"` / `lod="summary"`) responses, and omits it on `lod="standard"`.
- Verified in `docs/qa/KAN-608/sample-board-scan.yaml` (line 77 is the final line `next: ...`) and `test_kan608_custom_states_board_scan_ordering_and_next_hint`.

### 2.4 `/mcp/agent` `initialize` Instructions, `/llms.txt` Section 1b & Skills - PASS
- `mcp/protocol.py` appends concise 2-step board triage instructions to `/mcp/agent` `initialize` `result.instructions`, verified in `mcp/tests/test_protocol.py::test_case_1_positive_initialize_and_tools_list`.
- `kanban/ops/llms_txt.py` updates Section 1b (`### 1b. Low-Context Agent Workflow`) with `search_tickets(project, lod="low") [started -> unstarted -> backlog] -> read_ticket(KEY) -> begin_work -> transition_ticket(KEY, "Done") or complete_work(identifier | identifiers)` and the 2-step triage bullet, plus syncs model-tier references to `Gemini 4 Hydrogen` / `Gemini 4 Carbon`, verified by `kanban/tests/api/test_llms_txt.py`.
- `.agents/skills/kanban-agent-manager/SKILL.md` and `.agents/skills/kanban-ticket/SKILL.md` both document the 2-step progressive board triage workflow.

---

## 3. Quality Gate & Test Evidence Summary

- **Pytest (`docs/qa/KAN-608/unit-test-results.txt`):** `72 passed in 36.34s`
  - `mcp/tests/test_schema_budget.py`: 2 passed
  - `mcp/tests/test_protocol.py`: 13 passed
  - `mcp/tests/test_lod_help.py`: 18 passed
  - `mcp/tests/agent/test_search_tickets.py`: 11 passed (including 3 new `test_kan608_*` tests)
  - `mcp/tests/agent/test_read_ticket.py`: 15 passed
  - `kanban/tests/api/test_llms_txt.py`: 7 passed
  - `kanban/tests/api/test_search.py`: 6 passed
- **Coverage on touched files:**
  - `kanban/api/v1/schemas/search.py`: 100%
  - `kanban/ops/llms_txt.py`: 100%
  - `mcp/surfaces/agent/search_tickets.py`: 99% (213 stmts, 1 miss)
  - `mcp/lod.py`: 97%
  - `mcp/surfaces/agent/read_ticket.py`: 95%
  - `mcp/protocol.py`: 80% (all modified `initialize` lines covered)
  - `kanban/services/search.py`: 70% overall (all newly added board-triage sorting, state-group policy, and HMAC cursor branches covered; uncovered lines are pre-existing hybrid/vector search branches outside KAN-608 scope)
- **Static Checks (`docs/qa/KAN-608/build-check.txt`):**
  - `ruff check`: exit 0
  - `ruff format --check`: exit 0 (12 files formatted)
  - `mypy`: exit 0 (7 source files, 0 issues)
  - `scripts.check_no_dashes`: exit 0

---

## 4. Non-Blocking Advisory Note

- On the REST `IssueSearchRequest` schema, a direct REST caller could theoretically pass both top-level `state_groups` and `filters.state_groups`, which currently AND both predicates. MCP `search_tickets` only uses top-level `state_groups`, so this is non-blocking; documenting top-level precedence on `IssueSearchRequest` in a future schema pass would make REST behavior explicit.

---

## 5. Final Sign-Off

Commit `6b4cf639` meets all API, MCP protocol, token budget, deterministic board-triage ordering, HMAC pagination security, backward-compatibility, and documentation requirements for KAN-608.

**Status: `APPROVED`**
