# API Specialist Review - KAN-808 (SEC-MCP-001)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-808` (`SEC-MCP-001` - Default-Deny Slash Encoding, MCP Path Traversal & Sibling-Route Smuggling Closure, and Non-Swallowing Validation)
- **Files Audited:**
  - `mcp/internal_client.py`
  - `mcp/help.py`
  - `mcp/surfaces/agent/read_ticket.py`
  - `mcp/surfaces/admin/manage_access_policies.py`
  - `mcp/surfaces/docs/link_knowledge.py`
  - `mcp/tests/agent/test_sec_mcp_001.py`
- **Verdict:** **APPROVED**

## Scope & Contract Verification

1. **Default-Deny `allow_slash=False` on `encode_path_segment()` (`mcp/internal_client.py:L59-L78`):**
   - `encode_path_segment()` now defaults to `allow_slash: bool = False`, rejecting `/`, `\`, `%2f`, and `%5c` (case-insensitively) in addition to empty inputs, ASCII control/DEL characters, and `.`/`..` traversal across all single-segment callers (`read_ticket`, `create_ticket`, `help`, `add_comment`, `transition_ticket`, `complete_work`, and admin/docs single-segment tools).
   - Closes ASGI `%2F` sibling-route smuggling fail-closed with `McpErrorCode.VALIDATION_FAILED` and zero dispatched upstream requests.
   - `mcp/surfaces/docs/link_knowledge.py:L187` explicitly opts into `allow_slash=True` only after `_resolve_source_id` has validated slash-delimited keys via `encode_hierarchical_path`, preserving safe fallback behavior for unresolved doc/page references.
   - `_is_internal_service_path()` continues to block `/internal/*`, `/api/v[0-9]+/internal/*`, and iteratively percent-decoded forms across both `_validate_request_path` and `_verify_built_request` when `allow_internal=False`.

2. **Pre-Validation & Non-Swallowing `VALIDATION_FAILED` (`mcp/help.py`, `mcp/surfaces/agent/read_ticket.py`):**
   - `mcp/help.py:_resolve_live_metadata` validates `project` via `encode_path_segment(project, field_name="project", allow_slash=False)` before invoking `/api/v1/resolve`, re-validates the resolved `proj_key` before `/api/v1/projects/{encoded_proj_key}`, and explicitly re-raises `McpErrorCode.VALIDATION_FAILED` in both `except KbMcpError` blocks.
   - `mcp/surfaces/agent/read_ticket.py` sub-loaders (`_load_links`, `_load_comments`, etc.) call `encode_path_segment(issue_key, field_name="identifier")` (default `allow_slash=False`) and explicitly re-raise `McpErrorCode.VALIDATION_FAILED` instead of swallowing validation rejections.

3. **Hierarchical vs Single-Segment Dispatch (`mcp/surfaces/admin/manage_access_policies.py:L165-L176`):**
   - `_encode_inspect_object_ref` rejects leading `//` with `McpErrorCode.VALIDATION_FAILED`, delegates slash-delimited canonical paths (`docs/arch/auth`) to `encode_hierarchical_path(obj_str.removeprefix("/"), field_name="object")` (matching `/{object_id:path}/manifest` cleanly on real ASGI), and delegates non-slash identifiers to `encode_path_segment(obj_str, field_name="object", allow_slash=False)`.

4. **Test Coverage (`mcp/tests/agent/test_sec_mcp_001.py`):**
   - Verifies fail-closed `McpErrorCode.VALIDATION_FAILED` with zero dispatched requests for `KAN/members`, `KAN-1/comments`, `KAN-1%2fcomments`, `KAN-1\comments`, `docs/arch/auth?x=1#y`, `/`, `//`, and `//docs/arch` across `create_ticket`, `read_ticket`, `build_help`, and `manage_access_policies_tool`, alongside real ASGI `/{object_id:path}/manifest` routing and `/api/v1/internal/*` blocking.

## Security & Architecture Findings
- **Critical / High / Medium / Low:** None.
- **Decision:** **APPROVED** for `docs/qa/KAN-808/api-specialist-review.md`.
