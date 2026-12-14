## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `mcp/admin/tools/manage_ai_and_agent_runners.py` | `L416-L424` | Primary Source |
| `mcp/protocol.py` | `L49-L55, L65-L212, L1864-L1883` | Primary Source |
| `mcp/scoping.py` | `L732-L755, L773-L778, L838-L843` | Primary Source |
| `mcp/tests/admin/test_bind_project_repo.py` | `L205-L212, L221-L228` | Test |
| `mcp/tests/admin/test_configure_workspace.py` | `L179-L202` | Test |
| `mcp/tests/admin/test_manage_access_policies.py` | `L165-L180, L314-L320` | Test |
| `mcp/tests/agent/test_sec_mcp_009.py` | `L1-L1061` | Test |
| `mcp/tests/test_protocol.py` | `L754-L760, L786-L812` | Test |
| `kanban/web/src/features/settings/ConnectOAuthAppModal.css` | `L166-L182` | Primary Source |
| `kanban/web/src/features/settings/ConnectOAuthAppModal.tsx` | `L35-L46, L53-L61, L128-L134, L366-L402` | Primary Source |
| `kanban/web/src/features/settings/McpAccessStudio.css` | `L960-L990` | Primary Source |
| `kanban/web/src/features/settings/McpAccessStudio.tsx` | `L66-L1927` | Primary Source |
| `kanban/web/src/features/settings/__tests__/ConnectOAuthAppModal.test.tsx` | `L1064-L1159` | Test |
| `kanban/web/src/features/settings/__tests__/McpAccessStudio.test.tsx` | `L10-L17, L2853-L3152` | Test |

---
# Reality-Checker Audit Note: KAN-714 (SEC-MCP-009)

## Scope & Remediation Summary
Ticket `KAN-714` (`[SEC-MCP-009][MEDIUM] Legacy capability_mask==7 Admin Bypass and Protocol-Level Admin Action-Scope Gaps (CWE-863)`) eliminates the legacy `capability_mask == 7` admin bypass, replaces fragile prefix heuristics on `/mcp/admin` with an exhaustive deny-by-default `(tool_name, action) -> required_scope` policy table, aligns tool-layer destructive scope enforcement in `manage_ai_and_agent_runners`, and remediates Round-2 `ux-architect` MCP Access Studio UX alignment findings.

### Round-1 Backend & Protocol Hardening (API Specialist Review: `APPROVED`)
1. **Remove Legacy `capability_mask == 7` Admin Exemption (`mcp/scoping.py`)**:
   - Removed the `legacy_full_mask = int(Capability.VIEW | Capability.COMMENT | Capability.EDIT)` (`7`) exemption for `surface == "admin"` inside `_check_boundary_capability_mask`. Every `/mcp/admin` credential is strictly checked against `get_required_tool_capability(tool_name, action)` (`Capability.ADMIN` or `Capability.DELETE`).
   - Expanded `_ADMIN_DESTRUCTIVE_ACTIONS` (and cleaned `_ADMIN_WRITE_ACTIONS`) so single-word and non-prefixed destructive admin actions map uniformly to `Capability.DELETE`.
2. **Exhaustive Deny-by-Default `/mcp/admin` Action Scope Enforcement (`mcp/protocol.py`)**:
   - Replaced prefix heuristics in `McpProtocolHandler._handle_tools_call` with `ADMIN_ACTION_REQUIRED_SCOPES` and `_check_admin_action_scope` covering all 12 `/mcp/admin` tools (91 action entries).
   - Unmapped or missing `(tool_name, action)` pairs on `/mcp/admin` fail closed with `McpErrorCode.INSUFFICIENT_SCOPE` before schema validation, JIT help, or handler dispatch.
3. **Tool-Layer `admin:destructive` Enforcement (`mcp/admin/tools/manage_ai_and_agent_runners.py`)**:
   - Removed `"admin:write"` from allowed scopes for `delete_agent_definition` and `revoke_remote_runner`, enforcing `"admin:destructive" in ctx.caller_scopes`.

### Round-2 Frontend MCP Access Studio UX Alignment (`fix/KAN-714-r2-sec`)
1. **Explicit `/mcp/admin` Scope Checkboxes in Mint Key Modal (`kanban/web/src/features/settings/McpAccessStudio.tsx:1532-1589`, `618-649`, `669-681`)**:
   - Added explicit `/mcp/admin` scope checkboxes (`mint-admin-scope-admin:read`, `mint-admin-scope-admin:write`, `mint-admin-scope-admin:destructive`) defaulting to `['admin:read', 'admin:write']` (requiring `admin:read` and keeping `admin:destructive` opt-in).
   - Disabled `mint-admin-scope-admin:destructive` with inline `Requires SERVER_ADMIN + AAL2` hint when `!isServerAdmin`.
   - Submits the explicitly selected `adminScopes` when `newKeySurface === 'admin'`.
2. **`capabilityMask` Synchronization for `/mcp/admin` (`McpAccessStudio.tsx:182-209`, `578-649`, `1674-1820`)**:
   - Preserves `capabilityMask = 31` untouched as the default for `'agent'` and `'docs'` surfaces.
   - Switching `newKeySurface` to `'admin'` sets `capabilityMask = 127` (`Capability.ADMIN (64)` set, `Capability.DELETE (128)` cleared); `admin:read`-only uses `65` (`VIEW | ADMIN`); checking `admin:destructive` sets `Capability.ADMIN | Capability.DELETE` (`255` / `prev | 192`) and ensures `['admin:read', 'admin:write', 'admin:destructive']`; unchecking `admin:destructive` clears `Capability.DELETE` (`(prev | 64) & ~128`).
   - Updated `/mcp/admin` capability presets (`65`, `127`, and `255` for `isServerAdmin`) and synchronized `cap-bit-128` toggles; switching back to `'agent'`/`'docs'` resets `capabilityMask` to `31`; `handleOpenMintModal` resets `newKeySurface = 'agent'`, `capabilityMask = 31`, and `adminScopes = ['admin:read', 'admin:write']`.
3. **Canonical 12-Tool `SURFACE_TOOLS.admin` Catalog & Least-Privilege OAuth Defaults (`McpAccessStudio.tsx:42-119`, `ConnectOAuthAppModal.tsx:32-60`, `129-132`, `369-398`)**:
   - Aligned `SURFACE_TOOLS.admin` and `WRITE_MCP_TOOLS` 1:1 with the 12 canonical `/mcp/admin` tools in `mcp/protocol.py` `ADMIN_ACTION_REQUIRED_SCOPES`, removing stale `'audit_links'`.
   - Updated `ConnectOAuthAppModal` `handleSurfaceChange` so `surface === 'admin'` defaults `selectedScopes` to `['admin:read', 'admin:write']` (`scope-check-admin:destructive` unchecked opt-in, disabled with `Requires SERVER_ADMIN` only when `user` explicitly indicates non-server-admin).
   - Zero inline JSX `style={{}}` attributes; styling lives in `McpAccessStudio.css` and `ConnectOAuthAppModal.css`.

## Verification Evidence
- **Python Backend & Protocol Tests**: `564 passed` (`0 failed`, `0 errors`, `-W error`) across `mcp/tests/agent/test_sec_mcp_009.py` and `mcp/tests/` (`96%` combined coverage: `mcp/scoping.py` `98%`, `mcp/protocol.py` `95%`, `mcp/admin/tools/manage_ai_and_agent_runners.py` `97%`).
- **Frontend Unit & Regression Tests (`kanban/web`)**: `91 passed` (`30` in `ConnectOAuthAppModal.test.tsx`, `61` in `McpAccessStudio.test.tsx`) via `pnpm --dir kanban/web test:unit --run --coverage` with `98.84%` statements, `95%` branches, `99.24%` functions, `99.63%` lines (`ConnectOAuthAppModal.tsx`: `100%` stmts/funcs/lines, `95.41%` branches; `McpAccessStudio.tsx`: `98.6%` stmts, `94.92%` branches, `99.02%` funcs, `99.56%` lines). See `docs/qa/KAN-714/unit-test-results.txt`.
- **Static & Build Gates**: `pnpm --dir kanban/web typecheck`, `pnpm --dir kanban/web lint`, `pnpm --dir kanban/web check:api`, `pnpm --dir kanban/web build`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`, `uv run lint-imports`, and `uv run python -m scripts.check_no_dashes --all` all exited `0` (see `docs/qa/KAN-714/build-check.txt`).
