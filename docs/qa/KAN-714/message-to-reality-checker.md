# Reality-Checker Audit Note: KAN-714 (SEC-MCP-009)

## Scope & Remediation Summary
Ticket `KAN-714` (`[SEC-MCP-009][MEDIUM] Legacy capability_mask==7 Admin Bypass and Protocol-Level Admin Action-Scope Gaps (CWE-863)`) eliminates the legacy `capability_mask == 7` admin bypass, replaces fragile prefix heuristics on `/mcp/admin` with an exhaustive deny-by-default `(tool_name, action) -> required_scope` policy table, and aligns tool-layer destructive scope enforcement in `manage_ai_and_agent_runners`.

1. **Remove Legacy `capability_mask == 7` Admin Exemption (`mcp/scoping.py`)**:
   - Removed the `legacy_full_mask = int(Capability.VIEW | Capability.COMMENT | Capability.EDIT)` (`7`) exemption for `surface == "admin"` inside `_check_boundary_capability_mask`. Every `/mcp/admin` credential is now strictly checked against `get_required_tool_capability(tool_name, action)` (`Capability.ADMIN` or `Capability.DELETE`).
   - Expanded `_ADMIN_DESTRUCTIVE_ACTIONS` (and cleaned `_ADMIN_WRITE_ACTIONS`) so single-word and non-prefixed destructive admin actions (`delete`, `revoke`, `purge`, `reset`, `wipe`, `restore`, `request_delete`, `execute_delete`, `detach`, `unbind_project_repo`, `purge_audited`, `delete_field`, `delete_agent_definition`, `revoke_remote_runner`) map uniformly to `Capability.DELETE`.

2. **Exhaustive Deny-by-Default `/mcp/admin` Action Scope Enforcement (`mcp/protocol.py`)**:
   - Replaced the prefix-based `write_prefixes` / `write_actions` heuristic in `McpProtocolHandler._handle_tools_call` with `ADMIN_ACTION_REQUIRED_SCOPES` and `_check_admin_action_scope`.
   - Every valid `(tool_name, action)` pair across all 12 registered `/mcp/admin` tools (91 entries matching 100% of `action` enum values across `build_admin_registry()`) is explicitly mapped to `admin:read`, `admin:write`, or `admin:destructive`.
   - All destructive/privilege-revoking actions (`manage_auth_cards(delete)`, `manage_access_policies(revoke)`, `manage_cycles_and_modules(unbind_project_repo)`, `manage_ai_and_agent_runners(delete_agent_definition, revoke_remote_runner)`, `manage_custom_fields_and_scripts(delete_field)`, `manage_workflow_interceptors(detach)`, `audit_and_purge_object_links(purge_audited)`, and `destructive_lifecycle(request_delete, execute_delete, restore)`) require `admin:destructive`, while `manage_access_policies(grant)` matches tool-layer `admin:write`.
   - Unmapped or missing `(tool_name, action)` pairs on `/mcp/admin` fail closed with `McpErrorCode.INSUFFICIENT_SCOPE` before schema validation, JIT help, or handler dispatch. `KAN-678` AAL1 fail-closed hardening remains 100% intact.

3. **Tool-Layer `admin:destructive` Enforcement (`mcp/admin/tools/manage_ai_and_agent_runners.py`)**:
   - Removed `"admin:write"` from the allowed scopes for `delete_agent_definition` and `revoke_remote_runner`, enforcing `"admin:destructive" in ctx.caller_scopes`.

4. **Test Suite & Coordinator-Approved Test Updates**:
   - Added 4-category security/regression suite `mcp/tests/agent/test_sec_mcp_009.py`.
   - Updated coordinator-approved (`#184`) pre-hardening assertions in `mcp/tests/admin/test_manage_access_policies.py`, `mcp/tests/admin/test_bind_project_repo.py`, `mcp/tests/test_protocol.py`, and `mcp/tests/admin/test_configure_workspace.py`.

## Verification Evidence
- **Unit & Integration Tests**: `564 passed` (`0 failed`, `0 errors`, `-W error`) across `mcp/tests/agent/test_sec_mcp_009.py` and `mcp/tests/` under `KB_TEST_DB_PREFIX=kanban_test_kan714` (see `docs/qa/KAN-714/unit-test-results.txt`).
- **Branch & Statement Coverage**: `96%` combined across all 3 target modules (`mcp/scoping.py`: `98%`, `mcp/protocol.py`: `95%`, `mcp/admin/tools/manage_ai_and_agent_runners.py`: `97%`).
- **Static Gates**: `uv run ruff check .`, `uv run ruff format --check .` (`4282 files`), `uv run mypy mcp/` (`142 source files`), `uv run lint-imports` (`Contracts: 2 kept, 0 broken`, confirming zero `database/` imports inside `mcp/`), and `uv run python -m scripts.check_no_dashes --all` all passed with exit code `0` (see `docs/qa/KAN-714/build-check.txt`).
