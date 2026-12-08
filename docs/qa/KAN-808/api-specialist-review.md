# API Specialist Review - KAN-808 (SEC-MCP-001)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-808` (`SEC-MCP-001` - MCP Path Traversal, Sibling Route Smuggling, Internal Service Path Blocking, and Hierarchical ACL Manifest Routing)
- **Files Audited:**
  - `mcp/internal_client.py`
  - `mcp/surfaces/docs/search.py` & `mcp/surfaces/docs/update.py` (plus sibling handlers across `mcp/surfaces/{agent,docs,admin}/` and `mcp/admin/tools/`)
  - `kanban/api/v1/admin/acl.py`
  - `kanban/api/internal/mcp_ephemeral.py`
  - `mcp/tests/agent/test_sec_mcp_001.py`
- **Verdict:** **APPROVED**

## Scope & Contract Verification

1. **Internal Service Path Blocking (`mcp/internal_client.py`, `kanban/api/internal/mcp_ephemeral.py`):**
   - `_is_internal_service_path()` uses `_INTERNAL_SERVICE_PATH_RE` (`^/(?:api/v[0-9]+/)?internal(?:/|$)`, `re.IGNORECASE`) across up to 3 iterative `urllib.parse.unquote()` passes, blocking `/internal`, `/internal/*`, `/api/v1/internal/*`, `/api/v2/internal/*`, uppercase variants, and single/double percent-encoded forms (`%69nternal`, `%2F`, `%252F`).
   - Enforced symmetrically in both `_validate_request_path(..., allow_internal=False)` prior to request construction and `_verify_built_request(..., allow_internal=False)` against both `rel_path` and `req.url.path` after `httpx` URL assembly, failing closed with `McpErrorCode.VALIDATION_FAILED` and zero dispatched requests.
   - `internal_request()` (`allow_internal=True`) restricts paths strictly to `_ALLOWED_INTERNAL_PATHS = frozenset({"/internal/v1/mcp/introspect"})`.
   - Server-side defense-in-depth in `kanban/api/internal/mcp_ephemeral.py` (`verify_mint_service_principal` and `verify_revoke_auth`) limits `allowed_principals=("agent-runtime", "kanban-api")`, rejecting `mcp-gateway` with HTTP `403`.

2. **Segment & Hierarchical Encoding + Non-Swallowing `VALIDATION_FAILED` Across MCP Surfaces:**
   - `encode_path_segment(..., allow_slash=False)` rejects empty inputs, ASCII control/DEL characters, `.`, `..`, embedded `..`, and path separators (`/`, `\`, `%2f`, `%5c`) before quoting with `safe=""`, eliminating sibling route smuggling (`KAN/issues`, `KAN-1/workpad`, `@a/b`, `bad/slug`) across `agent`, `docs`, and `admin` tool handlers.
   - `encode_hierarchical_path()` validates slash-delimited resource paths segment by segment (rejecting control chars, `//`, `?`, `#`, `\`, empty segments, and `.`/`..` traversal) while preserving legitimate nested doc/page lookups (`docs/arch`, `docs/arch/auth`, `pages/sub`).
   - All `except KbMcpError as exc:` fallback blocks in `mcp/surfaces/docs/search.py`, `mcp/surfaces/docs/update.py`, and sibling handlers explicitly re-raise `McpErrorCode.VALIDATION_FAILED` instead of swallowing validation rejections as `NOT_FOUND` or empty results.

3. **Slash-Delimited ACL Manifest Route (`kanban/api/v1/admin/acl.py`):**
   - `@router.get("/{object_id:path}/manifest", response_model=AccessManifest)` matches slash-delimited canonical object keys (such as `docs/arch/auth`) while preserving router-level `Depends(require_admin_aal2)`.
   - Verified end-to-end on real FastAPI + `httpx.ASGITransport` in `mcp/tests/agent/test_sec_mcp_001.py` (`manage_access_policies_tool({"action": "inspect", "object": "docs/arch/auth"})` resolves `captured_object_ids == ["docs/arch/auth"]`).

4. **Test Coverage (`mcp/tests/agent/test_sec_mcp_001.py`):**
   - Exercises authorized happy-path parity, `/internal/*` and `/api/v[0-9]+/internal/*` (and encoded) blocking, `mcp-gateway` `403` rejection on mint/revoke, real ASGI `/{object_id:path}/manifest` routing, sibling route smuggling rejection across all `agent`/`docs`/`admin` tools with `0` dispatched requests, and `VALIDATION_FAILED` propagation across all fallback branches.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-808/api-specialist-review.md`.
