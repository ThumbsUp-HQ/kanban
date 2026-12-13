## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `mcp/auth.py` | `L237-L258, L561-L567, L856-L870` | Primary Source |
| `mcp/scoping.py` | `L63-L914` | Primary Source |
| `mcp/tests/agent/test_sec_mcp_002.py` | `L1-L608` | Test |

---

# KAN-809 (SEC-MCP-002) Verification Orientation for Reality-Checker

## Summary of Fix
Closed `SEC-MCP-002` (`CWE-863`, `A01:2021 - Broken Access Control`) additively in `mcp/scoping.py` (with `project_key_allowlist` propagation in `mcp/auth.py`) while preserving 100% of existing single-project global inheritance, workspace/global keys, ephemeral single-project RLS behavior, and wire DTOs.

## Requirement-to-Proof Mapping

1. **Prevent Global Widening of Multi-Project Keys (`intersect_key_and_connection_scope`)**
   - `mcp/scoping.py` (`_intersect_global_connection_scope`, `intersect_key_and_connection_scope`, L320-L390):
     - Multi-project keys (`len(allowed_projects) > 1` or `len(allowed_project_keys) > 1`) connecting to global `/mcp/{surface}` (including when `token_ws` is `None`) are rejected fail-closed with `KbMcpError(McpErrorCode.KEY_SCOPE_VIOLATION)` instead of falling through to `ScopeMode.WORKSPACE`.
     - Single-project keys continue inheriting `ScopeMode.PROJECT` (preferring canonical `allowed_project_keys[0]` when present), and multi-project keys connecting via explicit `/w/{workspace}/p/{project}` continue succeeding on allowed projects (both UUIDs and canonical keys) while failing closed out-of-scope.
     - Workspace-mode connections (`/w/{workspace}`) also reject `allowed_project_keys` in addition to `allowed_projects`.

2. **Enforce Both UUIDs and Human Project Keys in `CredentialBoundary` & `_check_boundary_allowlists()`**
   - `mcp/scoping.py` (`CredentialBoundary.project_key_allowlist`, `allows_project`, `allows_project_key`, L66-L115):
     - Added `project_key_allowlist: frozenset[str] = frozenset()` and `allows_project_key()` (case-insensitive canonical matching).
     - `allows_project()` safely handles both UUIDs and human project keys via `allows_project_key()`, failing closed when unverified against UUID-only or empty `scope_tier="project"` boundaries (preserving single-project `scope_tier="ephemeral"` passthrough to downstream `FORCE RLS` anti-enumeration 404).
   - `mcp/scoping.py` (`_validate_boundary_project`, L256-L318): Validates both `project_allowlist` and `project_key_allowlist` on `ScopeMode.PROJECT` connections, failing closed on unverified or mismatched targets.
   - `mcp/scoping.py` (`_extract_project_targets`, `_check_boundary_allowlists`, L775-L855): Extracts ALL explicit `project`/`project_id` targets and case-insensitive issue-key prefixes (`identifier`, `parent`, `ticket`, `id`) so auto-filled `project` never masks a forbidden `identifier`/`parent`/`ticket`/`id`, validating both UUIDs and human project keys and failing closed (`KEY_SCOPE_VIOLATION`) on unverified targets.
   - `mcp/auth.py` (`_non_uuid_upper_keys`, L238-L250, L561, L842-L850): Propagates canonical uppercase `project_key_allowlist` onto `CredentialBoundary` in both Workload Identity JWT and token introspection paths.

3. **Test & Static Gate Proof**
   - Feature suite (`mcp/tests/agent/test_sec_mcp_002.py`, `-W error`): 5/5 passed in 0.05s, 0 warnings, 100% coverage.
   - Full MCP suite (`mcp/tests/`): 505/505 passed (`mcp/scoping.py` 98%, `mcp/auth.py` 96%).
   - Static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`): all exit 0 (`docs/qa/KAN-809/build-or-typecheck.txt`).
   - Visual browser screenshots: N/A - Non-UI Ticket (zero frontend component/style changes).
