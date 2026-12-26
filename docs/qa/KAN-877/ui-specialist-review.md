# UI, UX & AX Specialist Gate Review - KAN-877

- **Ticket:** `KAN-877` (`[KB-MCP-AX-01]`)
- **Reviewed Commit:** `2884127f813ec79238e121364b63e63a48a7d82f`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Screenshots:** `N/A - Non-UI MCP Protocol Ticket`
- **Reviewed Artifacts:**
  - `docs/qa/KAN-877/wire-samples.yaml`
  - `docs/qa/KAN-877/git-diff.patch`
  - `docs/qa/KAN-877/unit-test-results.txt`
  - `docs/qa/KAN-877/build-check.txt`
  - `mcp/yaml_out.py`
  - `mcp/errors.py`
  - `mcp/registry.py`
  - `mcp/protocol.py`
  - `mcp/surfaces/agent/complete_work.py`

---

## 1. Turn-1 Surface `initialize.instructions` AX Audit (`mcp/protocol.py`, `wire-samples.yaml`)

- **All 3 MCP Surfaces Advertise Compact, Signature-Complete Instructions:**
  - **`/mcp/agent` (`573` UTF-8 bytes, budget `<= 600` B):** Lists all 10 registered `/mcp/agent` tools with compact parameter signatures (`search_tickets`, `read_ticket`, `create_ticket`, `update_ticket`, `begin_work`, `transition_ticket`, `complete_work`, `add_comment`, `link_objects`, `update_workpad`), human-key addressing (`KAN`, `KAN-1`, `@user`), `'help'` progressive discovery (`identifier='help'`, `project='help'`), and `Omit project/parent in children[]`. Lazy-loaded MCP clients can invoke tools accurately on turn 1 without fetching external JSON schemas.
  - **`/mcp/docs` (`239` UTF-8 bytes, budget `<= 280` B):** Advertises `search`, `create`, and `update` signatures plus `id='help'` discovery for Docs, Pages, and Stickies.
  - **`/mcp/admin` (`221` UTF-8 bytes, budget `<= 280` B):** Communicates AAL2 requirements, `action='help'` progressive schema discovery across all admin tools, and 2-stage confirmation via `destructive_lifecycle(action='request_delete'|'execute_delete'|'restore')`.
- **Dynamic Regression Guard (`mcp/tests/test_protocol.py:111-128`):** Asserts exact UTF-8 byte ceilings and verifies every registered tool name appears in `instructions`.

---

## 2. 1:1 `SEMANTIC_ALIASES` & `ToolSpec.pre_validate` Ergonomics (`mcp/protocol.py`, `mcp/registry.py`)

- **Turn-1 Natural Alias Acceptance Without Retry Loops:**
  - `_normalize_semantic_aliases()` (`mcp/protocol.py:2474-2511`) and `pre_validate_complete_work()` (`mcp/surfaces/agent/complete_work.py:74-84`) rewrite unambiguous 1:1 parameter aliases (`ticket_id`/`ticket_key`/`key` -> `identifier`, `title` -> `summary`, `description`/`body` -> `description_markdown`/`body_markdown`/`content`, `etag` -> `if_match`, `project_slug` -> `project`, `state_name` -> `to_state`, `comment` -> `comment_markdown`, `resolution` -> `summary_markdown`) on `Surface.AGENT` and `Surface.DOCS`.
- **Security-First Pre-Scope Execution Order & Fail-Closed Conflict Handling:**
  - Normalization executes at `mcp/protocol.py:2025-2040` **before** `enforce_connection_scope_on_tool_call`, `enforce_credential_boundary_on_tool_call`, JIT `'help'` dispatch, and `_validate_tool_arguments_schema`. Consequently:
    1. Passing `read_ticket(ticket_key='help')` triggers JIT help cleanly on turn 1.
    2. Project-pinned `ConnectionScope` and `CredentialBoundary` checks inspect normalized `identifier` and `project` targets, blocking foreign mutations (`ticket_id='FOREIGN-1'`, `project_slug='FOREIGN'`) with actionable `/mcp/agent/w/<workspace>/p/<project>` reconnect guidance while allowing read-only tools (`read_ticket`, `search_tickets`, `search`) without false taint blocks.
    3. Supplying both an alias and its canonical key (even `None` or `""`), supplying two conflicting aliases (`ticket_id` + `ticket_key`), or calling `Surface.ADMIN` tools leaves unknown keys untouched and fails closed with `VALIDATION_FAILED`.

---

## 3. Wire YAML Readability & Deduplicated Error Envelopes (`mcp/yaml_out.py`, `mcp/errors.py`)

- **Unwrapped Single-Line Summaries & Safe Colon Quoting (`mcp/yaml_out.py:114-121, 186`):**
  - `dump_yaml(..., width=1000)` prevents artificial 120-column line wrapping inside flow lists and 200+ character ticket summaries.
  - `_represent_str()` preserves literal block style (`|`) on multiline Markdown while single-quoting single-line strings containing `": "` (`colon_summary: 'feat: add pre-validation alias normalizer'`), eliminating YAML parser ambiguity.
- **Zero-Bloat `KbMcpError.to_yaml()` Envelopes (`mcp/errors.py:121-181`):**
  - Preserves `self.fix_hint` and `self.cli_example` Python attributes for internal/CLI callers while omitting both from MCP wire YAML.
  - `_is_redundant_hint()` omits `hint` whenever it duplicates `message` or merely repeats `valid_options` (e.g., `"Valid options: ..."` or `"Allowed target states: ..."`), while retaining `hint` whenever it carries distinct domain guidance alongside structured recovery fields (`code`, `message`, `field`, `valid_options`, `did_you_mean`, `closest_match`, `allowed_tools`, `budget`, `candidates`, `blockers`).

---

## 4. Test & Build Verification

- **Unit Tests & Coverage (`unit-test-results.txt`):** Full `mcp/tests/` suite passed (`601 passed, 0 failed`) with **`97%` combined coverage** across touched files (`100%` `mcp/yaml_out.py`, `100%` `mcp/registry.py`, `100%` `mcp/surfaces/agent/__init__.py`, `99%` `mcp/surfaces/agent/complete_work.py`, `97%` `mcp/errors.py`, `97%` `mcp/protocol.py`).
- **Static & Build Gates (`build-check.txt`):** `ruff check mcp/`, `ruff format --check mcp/`, `mypy mcp/` (`147` source files), `lint-imports` (`2 kept, 0 broken`), and `python -m scripts.check_no_dashes --all` all exited `0`.

Verdict: APPROVED
