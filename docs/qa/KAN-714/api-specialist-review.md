# API Specialist Gate Review: KAN-714 (`SEC-MCP-009`, `CWE-863`)

- **Ticket:** `KAN-714` (`[SEC-MCP-009][MEDIUM] Legacy capability_mask==7 Admin Bypass and Protocol-Level Admin Action-Scope Gaps`)
- **Reviewed Commit (Merged on `main`):** `cee4b5833e9fbc2621dc309f146706a8e84dd0eb` (`HEAD` `1c11537cfabc4e3aa9087816c7ee2334158fd090`)
- **Specialist Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Verdict:** **`APPROVED`**

---

## 1. Scope & Artifacts Audited Directly from Disk

1. `mcp/scoping.py` (`lines 1-939`, specifically `TOOL_REQUIRED_CAPABILITIES`, `_ADMIN_DESTRUCTIVE_ACTIONS`, `_ADMIN_WRITE_ACTIONS`, `get_required_tool_capability` at `lines 701-795`, and `_check_boundary_capability_mask` at `lines 835-862`)
2. `mcp/protocol.py` (`lines 1-2236`, specifically `ADMIN_ACTION_REQUIRED_SCOPES`, `_ADMIN_SCOPE_SATISFIERS`, `_check_admin_action_scope` at `lines 68-208`, `_process_valid_payload` at `lines 900-1064`, `_handle_tools_list` at `lines 1304-1389`, and `_handle_tools_call` at `lines 1557-1969`)
3. `mcp/admin/tools/manage_ai_and_agent_runners.py` (`lines 1-830`, specifically `manage_ai_and_agent_runners` scope checks at `lines 394-425`, re-exported via `mcp/surfaces/admin/manage_ai_and_agent_runners.py`)
4. `mcp/auth.py` (`lines 1-930`) and `mcp/surfaces/admin/__init__.py` (`lines 1-168`)
5. `mcp/tests/agent/test_sec_mcp_009.py` (`lines 1-1061`, `7` test functions covering all 4 mandatory security test categories)
6. `docs/qa/KAN-714/git-diff.patch`, `docs/qa/KAN-714/unit-test-results.txt`, `docs/qa/KAN-714/build-check.txt`, `docs/qa/KAN-714/contract-sample.json`, and `docs/qa/KAN-714/message-to-reality-checker.md`

---

## 2. Security Closure Verification (`SEC-MCP-009`, Fail-Closed)

1. **Elimination of `legacy_full_mask == 7` Admin Capability Bypass (`mcp/scoping.py:835-862`):**
   - Removed the `legacy_full_mask = int(Capability.VIEW | Capability.COMMENT | Capability.EDIT)` (`7`) early-return exemption for `surface == "admin"` in `_check_boundary_capability_mask`.
   - Every `/mcp/admin` call bound to a `CredentialBoundary` now enforces `(int(cap_mask) & int(req_cap)) == int(req_cap)` fail-closed (`McpErrorCode.INSUFFICIENT_SCOPE` with `reason: INSUFFICIENT_CAPABILITY`), and `_handle_tools_list` (`mcp/protocol.py:1363-1373`) filters out all `12` `/mcp/admin` tools when `capability_mask == 7`.
   - Expanded `_ADMIN_DESTRUCTIVE_ACTIONS` (`mcp/scoping.py:735-752`) and pruned `request_delete` / `restore` from `_ADMIN_WRITE_ACTIONS` (`mcp/scoping.py:769-779`) so all destructive admin actions (`delete`, `revoke`, `purge`, `reset`, `wipe`, `restore`, `execute_delete`, `request_delete`, `detach`, `unbind_project_repo`, `purge_audited`, `delete_field`, `delete_agent_definition`, `revoke_remote_runner`) require `Capability.DELETE` (`128`), while non-destructive admin operations require `Capability.ADMIN` (`64`).
2. **Exhaustive Deny-by-Default `ADMIN_ACTION_REQUIRED_SCOPES` Policy (`mcp/protocol.py:69-208, 1867-1880`):**
   - Replaced fragile prefix/set heuristics in `McpProtocolHandler._handle_tools_call` with `_check_admin_action_scope(tool_name, arguments, caller_scopes)` backed by `ADMIN_ACTION_REQUIRED_SCOPES`.
   - All `12` registered `/mcp/admin` tools and all `91` schema `action` enum values (`3 + 10 + 12 + 4 + 4 + 17 + 8 + 9 + 12 + 4 + 4 + 4 = 91`) have an exact 1:1 bijective mapping to `"admin:read"`, `"admin:write"`, or `"admin:destructive"` (verified programmatically against `build_admin_registry().list_specs()` in `test_sec_mcp_009.py:282-307`).
   - All previously bypassed single-word and misclassified destructive actions - including `("manage_auth_cards", "delete")`, `("manage_access_policies", "revoke")`, `("manage_cycles_and_modules", "unbind_project_repo")`, `("manage_custom_fields_and_scripts", "delete_field")`, `("manage_workflow_interceptors", "detach")`, `("manage_ai_and_agent_runners", "delete_agent_definition")`, `("manage_ai_and_agent_runners", "revoke_remote_runner")`, `("audit_and_purge_object_links", "purge_audited")`, and `("destructive_lifecycle", "request_delete" | "execute_delete" | "restore")` - strictly require `"admin:destructive"`, while `("manage_access_policies", "grant")` requires `"admin:write"`.
   - Missing, non-string, case-mismatched (`"DELETE"`), unknown, or unmapped `(tool_name, action)` pairs on `Surface.ADMIN` fail closed with `McpErrorCode.INSUFFICIENT_SCOPE` before JIT help (`line 1883`), schema validation (`line 1911`), or handler execution (`line 1914`).
3. **Tool-Layer `admin:destructive` Enforcement (`mcp/admin/tools/manage_ai_and_agent_runners.py:419-424`):**
   - Removed `"admin:write"` from the allowed scope check on `delete_agent_definition` and `revoke_remote_runner`; direct tool invocations without `"admin:destructive"` in `ctx.caller_scopes` deterministically raise `KbMcpError(McpErrorCode.INSUFFICIENT_SCOPE, ...)` (`test_sec_mcp_009.py:680-726`).
4. **`KAN-678` (`SEC-MCP-008`) AAL1 Fail-Closed Hardening Preserved (`mcp/auth.py:79-81, 727-734, 767-780`, `mcp/protocol.py:1010-1029`):**
   - Untrusted client `X-KB-AAL-Level`, `X-KB-Scopes`, and `X-KB-Subject-Token` header stripping at ASGI ingress, default `aal_level = 1` fallback, and `AAL2_REQUIRED` enforcement on `destructive_lifecycle` remain 100% intact (`mcp/tests/agent/test_sec_mcp_008.py` `4/4` passing).

---

## 3. Wire Contract Stability, Architecture Isolation & Test Verification

1. **100% MCP Wire Contract & Multi-Surface Non-Regression:**
   - Zero changes to any MCP tool names, JSON Schema `inputSchema` definitions, LOD projections (`summary`, `standard`, `full`), or `InlineSafeDumper` YAML output formats across `/mcp/agent`, `/mcp/docs`, and `/mcp/admin`.
   - `/mcp/agent` and `/mcp/docs` credentials with `capability_mask=7` (`VIEW | COMMENT | EDIT`) and local test harnesses with `auth_enabled=False` retain 100% backward-compatible behavior (`test_sec_mcp_009.py:815-917`).
2. **Test Results & Coverage (`docs/qa/KAN-714/unit-test-results.txt`):**
   - Full `mcp/tests/` suite: **`564 passed in 245.32s`** (`0` failed, `0` errors), including all `7` tests in `mcp/tests/agent/test_sec_mcp_009.py`.
   - Statement + branch coverage across all 3 touched modules (`>=95%` requirement exceeded on every module, `96%` combined):
     - `mcp/scoping.py`: **`98%`** (`383` stmts, `6` miss, `192` branches, `6` partial)
     - `mcp/admin/tools/manage_ai_and_agent_runners.py`: **`97%`** (`249` stmts, `7` miss, `148` branches, `5` partial)
     - `mcp/protocol.py`: **`95%`** (`829` stmts, `32` miss, `386` branches, `26` partial)
3. **Static & Architecture Boundary Gates (`docs/qa/KAN-714/build-check.txt`):**
   - `ruff check .` (`All checks passed!`), `ruff format --check .` (`4345 files already formatted`), `mypy` (`0` issues in `1763` source files), `lint-imports` (`2 kept, 0 broken` across `1557` files, confirming `mcp/` never imports `database/`), and `scripts.check_no_dashes --all` all exited with code `0`.

**Final API Specialist Gate Decision for `KAN-714` at commit `cee4b5833e9fbc2621dc309f146706a8e84dd0eb`: `APPROVED`.**
