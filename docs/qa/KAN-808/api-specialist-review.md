# API Specialist Review - KAN-808 (SEC-MCP-001)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Commit Reviewed:** `22120a88ab1690425f592b322c81ddbafa8b9287`
- **Ticket:** `KAN-808` (`SEC-MCP-001` - Internal API Path Traversal, Sibling-Route Smuggling, `/api/v1/` Public Prefix Enforcement, and Fail-Closed JIT Help Error Handling)
- **Files Audited:**
  - `mcp/internal_client.py`
  - `mcp/protocol.py`
  - `mcp/cli/schema_cli.py`
  - `mcp/help.py`
  - `mcp/surfaces/agent/read_ticket.py`
  - `mcp/surfaces/admin/manage_access_policies.py`
  - `mcp/surfaces/docs/link_knowledge.py`
  - `kanban/api/v1/admin/acl.py`
  - `kanban/api/internal/mcp_ephemeral.py`
  - `docs/qa/KAN-808/contract-sample.json` & `docs/qa/KAN-808/git-diff.patch`
- **Verdict:** **APPROVED**

## Scope & Contract Verification

1. **JIT Help Error Handling Across MCP Protocol & CLI (`mcp/protocol.py`, `mcp/cli/schema_cli.py`, `mcp/help.py`):**
   - `mcp/protocol.py:_handle_jit_help` (`L1903-L1913`) catches `KbMcpError` raised by `build_help(...)` and returns a structured JSON-RPC 2.0 HTTP `200` response with `isError: True` and `err.to_yaml()` (`VALIDATION_FAILED`), preventing unhandled HTTP `500` responses when callers invoke JIT help with a hostile `project` parameter.
   - `mcp/help.py:build_help` (`L178-L179`) validates any non-empty `project` argument via `encode_path_segment(project, field_name="project", allow_slash=False)` unconditionally before branching on `project_metadata` or `client is None`, closing offline/no-client validation bypasses.
   - `mcp/cli/schema_cli.py:execute_tool_action` (`L841-L850`) wraps `build_help(...)` in `try ... except KbMcpError as err:`, emitting `err.to_yaml()` to `sys.stderr` and exiting with status code `2` cleanly.

2. **Strict `/api/v1/` Public Prefix & Internal Path Isolation (`mcp/internal_client.py`, `kanban/api/internal/mcp_ephemeral.py`):**
   - Both `_validate_request_path(..., allow_internal=False)` (`L357-L362`) and `_verify_built_request(..., allow_internal=False)` (`L403-L409`) enforce that every public API `request()` path starts with `"/api/v1/"` (rejecting `/oauth/token`, `/mcp/admin`, etc. with `McpErrorCode.VALIDATION_FAILED` and zero dispatched requests), while `_is_internal_service_path()` blocks `/internal/*`, `/api/v[0-9]+/internal/*`, and iteratively percent-decoded forms.
   - `internal_request()` (`allow_internal=True`) restricts paths strictly to `_ALLOWED_INTERNAL_PATHS = frozenset({"/internal/v1/mcp/introspect"})`.
   - Server-side defense-in-depth in `kanban/api/internal/mcp_ephemeral.py` (`verify_mint_service_principal`, `verify_revoke_auth`) limits `allowed_principals=("agent-runtime", "kanban-api")`, rejecting `mcp-gateway` with HTTP `403`.

3. **Default-Deny Segment Encoding & Hierarchical Path Routing (`mcp/internal_client.py`, `mcp/surfaces/*`, `kanban/api/v1/admin/acl.py`):**
   - `encode_path_segment()` defaults to `allow_slash=False`, closing ASGI `%2F` sibling-route smuggling across all single-segment callers (`read_ticket`, `create_ticket`, `help`, `update_ticket`, `begin_work`, `update_workpad`, and admin/docs single-segment tools).
   - `mcp/surfaces/admin/manage_access_policies.py:_encode_inspect_object_ref` rejects leading `//`, uses `encode_hierarchical_path` for slash-delimited canonical paths (`docs/arch/auth`), and uses `encode_path_segment(..., allow_slash=False)` otherwise, matching `kanban/api/v1/admin/acl.py` `/{object_id:path}/manifest` cleanly on real ASGI.
   - All `except KbMcpError as exc:` fallback blocks across `mcp/help.py`, `mcp/surfaces/agent/read_ticket.py`, and sibling handlers explicitly re-raise `McpErrorCode.VALIDATION_FAILED` without swallowing validation errors.

4. **QA Artifacts (`docs/qa/KAN-808/contract-sample.json`, `docs/qa/KAN-808/git-diff.patch`):**
   - `contract-sample.json` accurately captures all positive and negative contracts, including `rejected_jit_help_hostile_project_jsonrpc`, `rejected_non_v1_public_request`, `rejected_api_v1_internal_request`, and `real_asgi_hierarchical_acl_manifest`.
   - `git-diff.patch` matches the audited worktree implementation cleanly.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-808/api-specialist-review.md`.
