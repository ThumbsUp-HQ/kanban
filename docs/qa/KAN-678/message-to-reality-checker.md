## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/internal/mcp_introspect.py` | `L8-L14, L66-L77, L149-L170, L191-L195` | Primary Source |
| `mcp/auth.py` | `L64-L74, L154-L160, L768-L779, L808-L826` | Primary Source |
| `mcp/protocol.py` | `L864-L898, L1118-L1124, L1421-L1427, L1813-L1819` | Primary Source |
| `mcp/surfaces/admin/destructive_lifecycle.py` | `L133-L145` | Primary Source |
| `mcp/tests/admin/test_destructive_lifecycle.py` | `L39-L45` | Test |
| `mcp/tests/agent/test_sec_mcp_008.py` | `L1-L903` | Test |

---
# Reality-Checker Audit Note: KAN-678 (SEC-MCP-008)

## Scope & Remediation Summary
Ticket `KAN-678` (`[SEC-MCP-008][MEDIUM] Untrusted X-KB-AAL-Level Header Overwrites Authenticated aal_level and Introspection Defaults to AAL2 (CWE-287)`) closes AAL escalation via untrusted client headers and fail-open `aal_level=2` defaults across the MCP gateway and internal introspection API.

1. **Verified Introspection AAL (`kanban/api/internal/mcp_introspect.py`)**:
   - Added `aal_level: int = Field(default=1, ge=1, le=3)` to `McpIntrospectResponse`.
   - `introspect_token` populates `aal_level=2` only when `result.active` is true and the credential carries verified AAL2 provenance (`credential_boundary.has_aal2_provenance` or `surface == "admin"` with `token_kind == "api_key"`), failing closed to `1` for all AAL1, OAuth, validation, ephemeral, and inactive credentials.

2. **Middleware Header Stripping & Fail-Closed Default (`mcp/auth.py`)**:
   - Changed `McpAuthContext.aal_level` default from `2` to `1`.
   - In `McpAuthMiddleware.__call__`, stripped `x-kb-aal-level`, `x-kb-scopes`, and `x-kb-subject-token` from incoming ASGI `scope["headers"]` before injecting only the authenticated `x-kb-subject-token`.
   - Replaced `int(intro_result.get("aal_level", 2))` with strict integer validation (`isinstance(raw_aal, int) and not isinstance(raw_aal, bool) and 1 <= raw_aal <= 3`), defaulting fail-closed to `1` whenever `aal_level` is absent or invalid.

3. **Protocol Handler Defense-in-Depth (`mcp/protocol.py`)**:
   - Defaulted fallback `aal_level` to `1` in `_process_valid_payload`, `_dispatch_method`, and `_handle_tools_call`.
   - Removed the `elif "x-kb-aal-level" in request.headers:` overwrite of an authenticated `auth_context`.
   - Restricted `x-kb-aal-level` and `x-kb-scopes` header fallbacks strictly to `not self.settings.auth_enabled` when `mcp_auth is None` (isolated auth-disabled unit test harnesses), clamping `x-kb-aal-level` to integers in `[1, 3]`.
   - Updated `mcp/tests/admin/test_destructive_lifecycle.py` (`_call_destructive_lifecycle` default `aal_level: int | None = 2`, matching `test_bind_project_repo.py:30` as approved by coordinator) so hermetic `auth_enabled=False` tests declare explicit AAL2 while `test_destructive_lifecycle_validation_and_scope_failures` still verifies `aal_level=1` rejection.

4. **Admin Destructive Guard (`mcp/surfaces/admin/destructive_lifecycle.py`)**:
   - Hardened `destructive_lifecycle_handler` to reject `isinstance(raw_aal, bool) or not isinstance(raw_aal, int) or raw_aal < 2` with `McpErrorCode.AAL2_REQUIRED`.

## Verification Evidence
- **Unit & Integration Tests**: `557 passed` (`0 failed`, `0 errors`) across `mcp/tests/` (including `mcp/tests/agent/test_sec_mcp_008.py` and `mcp/tests/admin/test_destructive_lifecycle.py`), `kanban/tests/api/test_admin_mcp_keys_api.py`, and `kanban/tests/security/test_internal_route_isolation.py`.
- **Coverage**: `96%` combined across all 4 touched modules (`kanban/api/internal/mcp_introspect.py`: `97%`, `mcp/auth.py`: `97%`, `mcp/protocol.py`: `95%`, `mcp/surfaces/admin/destructive_lifecycle.py`: `100%`).
- **Static Gates**: `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy` (`1714` source files), `uv run lint-imports` (`Contracts: 2 kept, 0 broken`), and `uv run python -m scripts.check_no_dashes --all` all passed with exit code `0`.
