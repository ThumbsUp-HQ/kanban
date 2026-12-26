# Reality Checker Forensic Verification Packet - KAN-877

**Scope:** `N/A - Non-UI Ticket` (`[KB-MCP-AX-01] Add Protocol Pre-Validation Alias Normalizer, Deduplicate KbMcpError Envelopes, Widen YAML Line Wrap & Ship <600B Surface Instructions`).

## Turn-1 Primary Source Files

| File Path | Line Range | What to Verify |
| :--- | :---: | :--- |
| `mcp/yaml_out.py` | `L114-L121`, `L155-L187` | `_represent_str()` preserves literal block `\|` for multiline strings and single-quotes single-line strings containing `": "`; `dump_yaml()` widens line wrap to `width=1000` |
| `mcp/errors.py` | `L121-L185` | `_is_redundant_hint()` and `KbMcpError.to_yaml()` omit `fix_hint` and `cli_example` from wire YAML while keeping Python attributes intact, and omit `hint` when `hint == message` or `valid_options` is non-empty and `hint` merely repeats the options list |
| `mcp/registry.py` | `L30-L39` | `ToolSpec.pre_validate: Callable[[dict[str, Any]], dict[str, Any]] \| None = None` |
| `mcp/surfaces/agent/complete_work.py` | `L74-L83` | `pre_validate_complete_work()` maps `resolution -> summary_markdown` only when neither `summary` nor `summary_markdown` is in `arguments` |
| `mcp/surfaces/agent/__init__.py` | `L10-L15`, `L110-L121` | Attaches `pre_validate=pre_validate_complete_work` onto `complete_work` `ToolSpec` |
| `mcp/protocol.py` | `L284-L309`, `L1546-L1606`, `L2020-L2045`, `L2474-L2515` | Expanded `SEMANTIC_ALIASES`, compact 3-surface `initialize.instructions` (`AGENT <= 600B`, `DOCS <= 280B`, `ADMIN <= 280B`), `_normalize_semantic_aliases()` non-clobbering & conflict fail-closed 1:1 rewriter, and pre-scope/pre-boundary/pre-JIT-help execution strictly on `Surface.AGENT` and `Surface.DOCS` (never `Surface.ADMIN`) |
| `mcp/tests/test_yaml_out.py` | `L183-L199` | Tests for `width=1000`, `": "` single-quoting with embedded `'`, and multiline `\|` preservation |
| `mcp/tests/test_progressive_disclosure_errors.py` | `L88-L96`, `L408-L416`, `L805-L883` | Updated wire YAML assertions (`fix_hint`/`cli_example` omitted on wire, Python attributes preserved) and redundant `hint` omission tests |
| `mcp/tests/test_protocol.py` | `L110-L129`, `L1257-L1635` | 3-surface `initialize.instructions` byte-cap assertions, 1:1 `SEMANTIC_ALIASES` & `complete_work.pre_validate` tests, pre-scope/pre-boundary security ordering, read-only `read_ticket`/`search_tickets`/`search` exemption, non-clobbering & multi-alias conflicts, and `Surface.ADMIN` exclusion |
| `mcp/tests/agent/test_read_ticket.py` | `L187-L193` | Updated wire YAML assertions confirming `fix_hint` and `cli_example` are omitted on wire while `hint` remains |
| `mcp/tests/agent/test_create_ticket.py` | `L610-L638` | Updated child inheritance error wire assertions confirming `fix_hint` and `cli_example` are omitted on wire |

## 2. Summary of Proof & Security Notes

- **KAN-535 Read-Taint Note:** Stateful `CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED` and `kanban/security/read_taint.py` were eradicated in `KAN-535` (commit `ab64d549`) in favor of `CredentialBoundary` + PostgreSQL `FORCE RLS`. `CROSS_SCOPE_TAINT_CONFIRMATION_REQUIRED` was not re-introduced; instead, `mcp/tests/test_protocol.py` explicitly verifies read-only tools (`read_ticket`, `search_tickets`, `search`) are never blocked by mutating-scope target guards, and `mcp/scoping.py` cross-project hints already direct callers to `/mcp/agent/w/<workspace>/p/<project>`.
- **Tests & Coverage (`docs/qa/KAN-877/unit-test-results.txt`):**
  - Full `mcp/tests/` suite under `pytest -W error`: `601 passed in 212.27s (0:03:32)` (`0` failures, `0` warnings).
  - Targeted unit suite (`test_yaml_out.py`, `test_progressive_disclosure_errors.py`, `test_protocol.py`): `40 passed in 0.31s`.
  - Scoping QA matrix (`tests/mcp/test_mcp_scoping_qa_matrix.py`): `6 passed in 2.48s`.
  - Statement+branch coverage on touched modules: `97%` aggregate (`mcp/yaml_out.py` `100%`, `mcp/registry.py` `100%`, `mcp/surfaces/agent/__init__.py` `100%`, `mcp/surfaces/agent/complete_work.py` `99%`, `mcp/errors.py` `97%`, `mcp/protocol.py` `97%`).
- **Static Checks (`docs/qa/KAN-877/build-check.txt`):**
  - `uv run ruff check mcp/`: `All checks passed!`
  - `uv run ruff format --check mcp/`: `149 files already formatted`
  - `uv run mypy mcp/`: `Success: no issues found in 147 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken.`
  - `uv run python -m scripts.check_no_dashes --all`: exited `0`.
- **Wire Samples (`docs/qa/KAN-877/wire-samples.yaml`):** Real serializer and protocol `initialize.instructions` output (`agent` 573 bytes, `docs` 239 bytes, `admin` 221 bytes).
- **Screenshots:** `N/A - Non-UI Ticket`.
