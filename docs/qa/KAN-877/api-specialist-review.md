# API & Backend Architecture Specialist Gate Review - KAN-877

- **Ticket:** KAN-877 (`[KB-MCP-AX-01] Add Protocol Pre-Validation Alias Normalizer, Deduplicate KbMcpError Envelopes, Widen YAML Line Wrap & Ship <600B Surface Instructions`)
- **Reviewed Commit:** `2884127f813ec79238e121364b63e63a48a7d82f`
- **Worktree:** `/home/adamoutler/.gemini/antigravity-cli/worktrees/8767cbda-b2ab-45a7-9298-b4ebce8f3242/swarm-b-877-a544cb90`
- **Reviewer:** `backend-architect` (Native Read-Only Subagent)

---

## 1. Scope & Protocol Architecture Audit

### 1.1 `InlineSafeDumper` Wide Line Wrap & Safe Colon Quoting (`mcp/yaml_out.py`)
- **Line Wrap Widening (`line 185`):** `dump_yaml()` raises `width` from `120` to `1000`, preventing mid-line folding on single-line ticket summaries, flow-style scalar arrays, and small flow mappings while keeping `sort_keys=False` and `allow_unicode=True`.
- **Multiline-Safe `": "` Single-Quoting (`lines 115-121`):** `_represent_str()` checks `"\n" in data` first (`style="|"`), preserving literal block Markdown serialization, and applies `style="'"` strictly to single-line scalar strings containing `": "` so colon-bearing titles and tokens round-trip unambiguously under `yaml.safe_load`.

### 1.2 `KbMcpError.to_yaml()` Wire Deduplication (`mcp/errors.py`)
- **Backward-Compatible Python Attributes (`lines 82-121`):** `self.fix_hint` and `self.cli_example` remain populated on `KbMcpError` instances for internal callers and CLI diagnostics.
- **Deduplicated Wire Envelope (`lines 123-185`):**
  - `to_yaml()` omits `fix_hint` and `cli_example` from MCP wire YAML while retaining structured self-correction keys (`code`, `message`, `field`, `valid_options`, `did_you_mean`, `closest_match`, `allowed_tools`, `budget`, `candidates`, `blockers`, and `extra`).
  - `_is_redundant_hint()` omits `hint` whenever `self.hint.strip() == self.message.strip()` or when `self.valid_options` is already present and `self.hint` merely repeats the formatted options list.

### 1.3 `ToolSpec.pre_validate`, Pre-Scope 1:1 `SEMANTIC_ALIASES` Normalization & Surface Isolation (`mcp/registry.py`, `mcp/protocol.py`, `mcp/surfaces/agent/complete_work.py`)
- **`ToolSpec.pre_validate` Hook (`mcp/registry.py:37`, `mcp/surfaces/agent/complete_work.py:76-86`, `mcp/surfaces/agent/__init__.py:118`):**
  - Frozen `ToolSpec` adds optional `pre_validate: Callable[[dict[str, Any]], dict[str, Any]] | None = None`.
  - `complete_work` wires `pre_validate_complete_work` to map `resolution -> summary_markdown` only when neither `summary` nor `summary_markdown` is already present.
- **Non-Clobbering, Conflict-Fail-Closed `_normalize_semantic_aliases` (`mcp/protocol.py:293-314, 2474-2510`):**
  - `SEMANTIC_ALIASES` includes `ticket_key`, `key`, `project_slug`, `state_name`, `resolution`, and `comment` alongside existing aliases (`ticket_id`, `ticket`, `title`, `description`, `body`, `content`, `etag`, `ifMatch`, `originalText`, `replacementText`).
  - Rewrites an unknown key `k` to `canonical` only when `SEMANTIC_ALIASES[k]` matches **exactly one** property in `spec.input_schema["properties"]`, `canonical` is **not** already in `arguments`, and **no second alias** in `arguments` targets the same `canonical` property. Conflicting or ambiguous keys are left untouched so `_validate_tool_arguments_schema` fails closed with `VALIDATION_FAILED`.
- **Security Ordering & `Surface.ADMIN` Isolation (`mcp/protocol.py:2140-2197`):**
  - Executed strictly when `spec is not None and self.surface in (Surface.AGENT, Surface.DOCS)` - `Surface.ADMIN` never undergoes implicit alias rewriting, preserving strict 2-stage destructive governance.
  - Runs **before** `enforce_connection_scope_on_tool_call()`, `enforce_credential_boundary_on_tool_call()`, JIT `help` routing, and `_validate_tool_arguments_schema()`, ensuring foreign project or issue targets supplied via aliases (such as `project_slug` or `ticket_id`) cannot bypass project-pinned scope or `CredentialBoundary` checks.
- **Read-Only Taint Exemption & Reconnect Guidance:**
  - Read-only tools (`read_ticket`, `search_tickets`, `search`) remain exempt from cross-scope mutation blocks, and cross-project mutation hints direct agents to reconnect via `/mcp/agent/w/<workspace>/p/<project>`.

### 1.4 3-Surface `initialize.instructions` Byte Budgets (`mcp/protocol.py:1572-1600`, `docs/qa/KAN-877/wire-samples.yaml`)
- `Surface.AGENT`: **573 UTF-8 bytes** (`<= 600` B limit), covering human key conventions, `'help'` progressive discovery, `children[]` scoping, and all 10 registered agent tool signatures.
- `Surface.DOCS`: **239 UTF-8 bytes** (`<= 280` B limit), covering `id='help'` and `search`, `create`, `update` signatures.
- `Surface.ADMIN`: **221 UTF-8 bytes** (`<= 280` B limit), covering AAL2 enforcement, `action='help'`, and 2-stage `destructive_lifecycle`.
- Note that `/mcp/agent` and `/mcp/docs` `tools/list` schema token budgets (`mcp/tests/test_schema_budget.py`) remain untouched and green.

---

## 2. Test & Build Evidence Audit

- `docs/qa/KAN-877/unit-test-results.txt`:
  - **601 passed** across the full `mcp/tests/` suite under `-W error` (`0` failures), achieving **97% aggregate coverage** across touched modules (`100%` on `mcp/yaml_out.py`, `mcp/registry.py`, and `mcp/surfaces/agent/__init__.py`; `99%` on `mcp/surfaces/agent/complete_work.py`; `97%` on `mcp/errors.py` and `mcp/protocol.py`).
- `docs/qa/KAN-877/build-check.txt`:
  - `ruff check mcp/`, `ruff format --check mcp/`, `mypy mcp/` (147 source files), `lint-imports` (2/2 contracts kept, `mcp` forbidden from importing `database`), and `scripts.check_no_dashes --all` all exited `0`.

Verdict: APPROVED