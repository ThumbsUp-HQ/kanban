## Turn-1 Primary Source Files

| File Path | Line Range | What to Verify |
| :--- | :---: | :--- |
| `mcp/yaml_out.py` | `L114-L187` | `_represent_str()` preserves literal block `\|` for multiline strings and single-quotes single-line strings containing `": "`; `dump_yaml()` widens line wrap to `width=1000` |
| `mcp/errors.py` | `L78-L81`, `L121-L204` | `McpErrorCode.CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED`, `build_cross_scope_taint_error()` recommending `/mcp/agent/w/<workspace>/p/<project>` reconnect (never web UI human confirmation), `_is_redundant_hint()`, and `KbMcpError.to_yaml()` omitting `fix_hint` and `cli_example` from wire YAML |
| `mcp/registry.py` | `L30-L39` | `ToolSpec.pre_validate: Callable[[dict[str, Any]], dict[str, Any]] \| None = None` |
| `mcp/protocol.py` | `L280-L315`, `L1558-L1616`, `L2035-L2120`, `L2509-L2575` | `READ_ONLY_TAINT_EXEMPT_TOOLS` (`read_ticket`, `search_tickets`, `search`), `is_exempt_from_cross_scope_taint()`, `SEMANTIC_ALIASES`, compact 3-surface `initialize.instructions` (`AGENT <= 600B`, `DOCS <= 280B`, `ADMIN <= 280B`), pre-scope `pre_validate` + `_normalize_semantic_aliases()` (strictly `AGENT`/`DOCS`, never `ADMIN`), and `_resolve_cross_scope_taint_error()` in `_handle_tools_call` |
| `mcp/surfaces/agent/complete_work.py` | `L74-L83` | `pre_validate_complete_work()` maps `resolution -> summary_markdown` only when neither `summary` nor `summary_markdown` is in `arguments` |
| `mcp/surfaces/agent/__init__.py` | `L10-L15`, `L110-L121` | Attaches `pre_validate=pre_validate_complete_work` onto `complete_work` `ToolSpec` |
| `mcp/tests/test_yaml_out.py` | `L183-L199` | Tests for `width=1000`, `": "` single-quoting with embedded `'`, and multiline `\|` preservation |
| `mcp/tests/test_progressive_disclosure_errors.py` | `L88-L96`, `L408-L416`, `L805-L883` | Updated wire YAML assertions (`fix_hint`/`cli_example` omitted on wire, Python attributes preserved) and redundant `hint` omission tests |
| `mcp/tests/test_protocol.py` | `L110-L129`, `L1261-L1640`, `L1641-L1785` | 3-surface `initialize.instructions` byte-cap assertions, 1:1 `SEMANTIC_ALIASES` & `complete_work.pre_validate` tests, pre-scope/pre-boundary security ordering, `test_cross_scope_taint_exemption_and_reconnect_hint` (`is_exempt_from_cross_scope_taint`, read-only bypass, and `/mcp/agent/w/<workspace>/p/<project>` reconnect hint), and `Surface.ADMIN` exclusion |
| `mcp/tests/agent/test_read_ticket.py` | `L187-L193` | Updated wire YAML assertions confirming `fix_hint` and `cli_example` are omitted on wire while `hint` remains |
| `mcp/tests/agent/test_create_ticket.py` | `L610-L638` | Updated child inheritance error wire assertions confirming `fix_hint` and `cli_example` are omitted on wire |

# Reality Checker Forensic Verification Packet - KAN-877

**Scope:** `N/A - Non-UI Ticket` (`[KB-MCP-AX-01] Add Protocol Pre-Validation Alias Normalizer, Deduplicate KbMcpError Envelopes, Widen YAML Line Wrap & Ship <600B Surface Instructions`).

## Summary of Proof & Security Notes

- **Cross-Scope Taint Exemption & Reconnect Hint:** `mcp/errors.py` defines `McpErrorCode.CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED` and `build_cross_scope_taint_error(workspace, project)` recommending `/mcp/agent/w/<workspace>/p/<project>` reconnect (never web UI human confirmation). `mcp/protocol.py` defines `READ_ONLY_TAINT_EXEMPT_TOOLS = frozenset({"read_ticket", "search_tickets", "search"})` and `is_exempt_from_cross_scope_taint(tool_name)` wired into `_handle_tools_call` via `_resolve_cross_scope_taint_error()` so read-only tools are never blocked by `CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED` and mutating tools receive the project-pinned reconnect hint.
- **Tests (`docs/qa/KAN-877/unit-test-results.txt`):**
  - Full `mcp/tests/` suite under `pytest -W error`: `608 passed in 98.38s (0:01:38)` (`0` failures, `0` warnings).
- **Static Checks (`docs/qa/KAN-877/build-check.txt`):**
  - `uv run ruff check mcp/`: `All checks passed!`
  - `uv run ruff format --check mcp/`: `149 files already formatted`
  - `uv run mypy mcp/`: `Success: no issues found in 147 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken.`
  - `uv run python -m scripts.check_no_dashes --all`: exited `0`.
- **Wire Samples (`docs/qa/KAN-877/wire-samples.yaml`):** Real serializer and protocol `initialize.instructions` output (`agent` 573 bytes, `docs` 239 bytes, `admin` 221 bytes).
- **Screenshots:** `N/A - Non-UI Ticket`.
