# Message to Reality-Checker: KAN-608

## Scope Classification
- **Ticket Type:** Non-UI Backend / MCP Protocol / Agent Instructions Ticket (`N/A - Non-UI Ticket`).
- **UI Screenshots:** Not applicable. No React components, CSS files, or browser layouts were modified. `kanban/web/src/features/settings/agentOnboardingPrompt.ts` was verified to already use `Gemini 4 Hydrogen` and reference `/llms.txt`.
- **Conflict Boundary Respected:** Line 287 `/mcp/docs` tool list and `/llms-skills` routes in `kanban/ops/llms_txt.py` were intentionally left untouched (owned by `KAN-612`).

## Definition of Done to Forensic Proof Mapping

1. **First-Class `lod="low"` Alias (`mcp/lod.py`, `mcp/surfaces/agent/search_tickets.py`, `mcp/surfaces/agent/read_ticket.py`)**
   - `parse_lod()` in `mcp/lod.py` maps `"low"` (case-insensitive) to `Lod.SUMMARY`.
   - `SEARCH_TICKETS_SCHEMA` defaults `lod` to `"low"` (`enum: ["low", "summary", "standard"]`) while capping multi-item `standard` `description_markdown` previews at 400 chars with a `read_ticket(identifier='<key>')` hint.
   - `READ_TICKET_SCHEMA` and `_validate_read_arguments` accept `"low"` alongside `"summary"`, `"standard"`, and `"full"`.
   - Verified in `docs/qa/KAN-608/git-diff.patch` and `docs/qa/KAN-608/unit-test-results.txt` (`test_parse_lod_valid_and_invalid`, `test_kan608_state_groups_filters_and_read_ticket_low`, `test_kan608_search_tickets_validation_and_standard_preview_cap`).
   - Schema token budget verified passing (`test_schema_budget_agent_tools <= 2450` tokens).

2. **Canonical `stage`, `state_groups`, `include_closed`, Open-Board Default & Deterministic Triage Sort (`kanban/api/v1/schemas/search.py`, `kanban/services/search.py`, `mcp/lod.py`, `mcp/surfaces/agent/search_tickets.py`)**
   - `stage` (`WorkflowState.state_group`) is included in `IssueSearchItem` and `_SUMMARY_ISSUE_KEYS`.
   - Optional `state_groups` (`["started", "unstarted", "backlog", "completed", "cancelled"]` or `"open"`) and `include_closed: bool` added to `IssueSearchRequest` and `SEARCH_TICKETS_SCHEMA`.
   - Generic board scans (empty/omitted `query` and omitted `states` / `state_groups` / `include_closed`) default to open actionable stages (`started`, `unstarted`, `backlog`, excluding `completed` and `cancelled`) and sort deterministically by:
     1. canonical stage rank (`started` 1 -> `unstarted` 2 -> `backlog` 3 -> `completed` 4 -> `cancelled` 5),
     2. descending `WorkflowState.sort_order` (pushing `Crazy_Ideas` at `sort_order=0` after active `started` states like `Active Review` and `In Progress`),
     3. priority rank (`urgent` -> `high` -> `medium` -> `low` -> `none`),
     4. `board_rank` ASC, `sequence_id` ASC, `id` ASC, with HMAC-signed keyset cursor pagination.
   - Backward compatibility preserved for keyword queries and explicit `states` filters.
   - Trailing `next` affordance appended at the bottom of compact (`low`/`summary`) `search_tickets` YAML output.
   - Raw output verified in `docs/qa/KAN-608/sample-board-scan.yaml`.

3. **Concise Alignment Across MCP Handshake, `/llms.txt`, and Skills**
   - `mcp/protocol.py` (`InitializeResult["instructions"]` for `/mcp/agent`) updated with the exact concise triage sentence; verified in `mcp/tests/test_protocol.py`.
   - `kanban/ops/llms_txt.py` Section `1b. Low-Context Agent Workflow` updated to lead with `search_tickets(project, lod="low") [started -> unstarted -> backlog] -> read_ticket(KEY) -> begin_work -> ...`, and retired `Gemini 3.8 Flash` / `Flash 3.8` references updated to `Gemini 4 Hydrogen`; verified in `kanban/tests/api/test_llms_txt.py`.
   - `.agents/skills/kanban-agent-manager/SKILL.md` and `.agents/skills/kanban-ticket/SKILL.md` updated with the generalized 2-step progressive triage rule.

4. **Tests, Coverage & Static Gates**
   - `docs/qa/KAN-608/unit-test-results.txt`: 72/72 pytest tests passed (exit code 0). Touched file coverage: `kanban/api/v1/schemas/search.py` 100%, `kanban/ops/llms_txt.py` 100%, `mcp/surfaces/agent/search_tickets.py` 99%, `mcp/lod.py` 97%, `mcp/surfaces/agent/read_ticket.py` 95%, and 100% coverage on all added/modified lines in `kanban/services/search.py` and `mcp/protocol.py`.
   - `docs/qa/KAN-608/build-check.txt`: `ruff check`, `ruff format --check`, `mypy`, and `scripts.check_no_dashes` all exited with code 0.
   - `docs/qa/KAN-608/changed-files-manifest.txt`: SHA-256 manifest verified with `sha256sum -c`.
