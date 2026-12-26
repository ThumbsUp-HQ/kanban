# API Review: KAN-877

- **Ticket:** `KAN-877` (`[KB-MCP-AX-01] Add Protocol Pre-Validation Alias Normalizer, Deduplicate KbMcpError Envelopes, Widen YAML Line Wrap & Ship <600B Surface Instructions`)
- **Reviewed Commit:** `2d025795429c15316ad2e6d9a6f180fa117c9e8f`
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-877-fix-8d2dfbc7`
- **Reviewer:** `backend-architect` (Native Custom Subagent)

## 1. Architectural & Security Audit

### 1.1 Cross-Scope Taint Read-Only Exemption & Project-Pinned Reconnect Hint (PASS)
- **`mcp/errors.py:79, 189-204`:**
  - `McpErrorCode.CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED` is explicitly registered in `McpErrorCode`.
  - `build_cross_scope_taint_error(workspace, project)` emits `code="CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED"` with `hint="Reconnect using a project-pinned MCP endpoint on /mcp/agent/w/<ws>/p/<proj> to isolate scope and retry."` and contains zero references to web UI human confirmation.
- **`mcp/protocol.py:286-294, 2066-2104, 2349-2366, 2507-2532`:**
  - `READ_ONLY_TAINT_EXEMPT_TOOLS = frozenset({"read_ticket", "search_tickets", "search"})` and `is_exempt_from_cross_scope_taint(tool_name)` restrict the exemption strictly to the 3 read-only discovery tools across `/mcp/agent` and `/mcp/docs`.
  - `_resolve_cross_scope_taint_error()` triggers ONLY when `err.code == McpErrorCode.CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED`; all genuine scope/boundary errors (`CONNECTION_SCOPE_VIOLATION`, `KEY_SCOPE_VIOLATION`, `INSUFFICIENT_SCOPE`, `EPHEMERAL_TOOL_FORBIDDEN`) pass through untouched and fail closed.
  - Mutating tools hitting `CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED` fail closed with the project-pinned `/mcp/agent/w/<ws>/p/<proj>` reconnect hint.

### 1.2 Pre-Validation Semantic Alias Normalization & Security Ordering (PASS)
- **`mcp/registry.py:30-39`, `mcp/protocol.py:296-314, 2035-2053, 2534-2575`, `mcp/surfaces/agent/complete_work.py:74-83`:**
  - `ToolSpec.pre_validate` and `_normalize_semantic_aliases()` run strictly on `Surface.AGENT` and `Surface.DOCS` (never `Surface.ADMIN`) and execute BEFORE `enforce_connection_scope_on_tool_call` and `enforce_credential_boundary_on_tool_call`, ensuring aliased `project_slug` / `ticket_id` / `identifier` values cannot bypass connection or key scope checks.
  - `_normalize_semantic_aliases()` is non-clobbering and fails closed when two aliases map to the same canonical field or when the canonical field is already present.

### 1.3 Wire YAML Line Wrap, `KbMcpError` Deduplication & Surface Instructions (PASS)
- **`mcp/yaml_out.py:114-187`:** `dump_yaml()` widens line wrap to `width=1000`, preserves literal block `|` for multiline prose, and single-quotes single-line scalars containing `": "`.
- **`mcp/errors.py:123-187`:** `KbMcpError.to_yaml()` omits `fix_hint` and `cli_example` from wire YAML and suppresses redundant `hint` strings while preserving `.fix_hint` and `.cli_example` Python attributes.
- **`mcp/protocol.py:1588-1614`:** `initialize.instructions` stays well within byte caps (`AGENT` `573B <= 600B`, `DOCS` `239B <= 280B`, `ADMIN` `221B <= 280B`).

### 1.4 Verification Evidence & QA Packet Hygiene (PASS)
- `docs/qa/KAN-877/message-to-reality-checker.md` lists tight, accurate Turn-1 line ranges across all 11 touched source and test files, and `docs/qa/KAN-877/changed-files-manifest.txt` has 18 valid 64-hex SHA-256 entries.
- Full `mcp/tests/` suite passed under `-W error` (`608 passed in 98.38s`), with clean `ruff`, `mypy`, `lint-imports` (`2 kept, 0 broken`), and `check_no_dashes`.

Verdict: APPROVED
