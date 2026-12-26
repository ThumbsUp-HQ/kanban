# AX Review: KAN-877

- **Ticket:** `KAN-877` (`[KB-MCP-AX-01] Add Protocol Pre-Validation Alias Normalizer, Deduplicate KbMcpError Envelopes, Widen YAML Line Wrap & Ship <600B Surface Instructions`)
- **Reviewer:** `ux-architect` (Native Read-Only Specialist Subagent)
- **Worktree Audited:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-877-fix-8d2dfbc7`
- **Commit Audited:** `2d025795429c15316ad2e6d9a6f180fa117c9e8f`
- **Screenshots:** `N/A - Non-UI MCP Protocol Ticket`

## 1. Cross-Scope Taint Exemption & Project-Pinned Reconnect UX

- **`mcp/errors.py:78-81, 189-204` (`McpErrorCode.CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED` & `build_cross_scope_taint_error`):**
  - Emits a concise, agent-actionable reconnect hint (`Reconnect using a project-pinned MCP endpoint on /mcp/agent/w/<workspace>/p/<project> to isolate scope and retry.`) with dynamic `<workspace>` and `<project>` interpolation and zero web-UI confirmation instructions that headless agents cannot complete.
- **`mcp/protocol.py:283-290, 2064-2119, 2509-2534` (`READ_ONLY_TAINT_EXEMPT_TOOLS` & `_resolve_cross_scope_taint_error`):**
  - `READ_ONLY_TAINT_EXEMPT_TOOLS = frozenset({"read_ticket", "search_tickets", "search"})` and `is_exempt_from_cross_scope_taint(tool_name)` ensure read-only discovery/inspection tools across `/mcp/agent` and `/mcp/docs` are never blocked by cross-scope session taint.
  - Mutating tools blocked by connection-scope or credential-boundary taint receive the canonical `/mcp/agent/w/{ws}/p/{proj}` reconnect hint inferred from `connection_scope` or call arguments.

## 2. Turn-1 Agent Ergonomics, Wire Serialization & Proof Packet Hygiene

- **Compact 3-Surface `initialize.instructions` (`mcp/protocol.py:1588-1614`, `docs/qa/KAN-877/wire-samples.yaml`):**
  - `Surface.AGENT` (`573 B <= 600 B`), `Surface.DOCS` (`239 B <= 280 B`), and `Surface.ADMIN` (`221 B <= 280 B`) give turn-1 parameter signatures and `'help'` discovery cues without wasting context budget.
- **Pre-Scope 1:1 `SEMANTIC_ALIASES` & `ToolSpec.pre_validate` (`mcp/protocol.py:293-315, 2035-2055, 2536-2575`):**
  - Runs strictly on `Surface.AGENT` and `Surface.DOCS` (never `Surface.ADMIN`) prior to connection-scope and credential-boundary checks, failing closed on multi-alias ambiguity and never clobbering canonical arguments.
- **Wire YAML & Deduplicated `KbMcpError.to_yaml()` (`mcp/yaml_out.py:114-187`, `mcp/errors.py:121-187`):**
  - `dump_yaml(width=1000)` eliminates mid-line wrapping, quotes single-line strings containing `": "`, preserves multiline literal `|` blocks, omits duplicate `fix_hint` and `cli_example` keys on wire YAML, and suppresses redundant `valid_options` hints.
- **Orientation Table & Test Verification (`docs/qa/KAN-877/message-to-reality-checker.md`, `unit-test-results.txt`):**
  - Turn-1 line ranges match source files accurately, and full `mcp/tests/` passed (`608 passed in 98.38s`, `0` failures, `0` warnings).

Verdict: APPROVED
