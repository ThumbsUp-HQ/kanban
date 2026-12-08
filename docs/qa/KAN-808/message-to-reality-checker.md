# KAN-808 (SEC-MCP-001) Verification Orientation for Reality-Checker

## Summary of Fix & Remediation
Closed `SEC-MCP-001` (`CWE-22`, `A01:2021 - Broken Access Control`) additively across the MCP gateway, all remaining MCP tool surfaces/admin handlers, the `/api/v1/internal/*` isolation boundary, and real-ASGI ACL manifest routing while preserving 100% of existing tool schemas, wire DTOs, LOD projections, and `InlineSafeDumper` YAML output.

## Requirement-to-Proof Mapping

1. **Dynamic Path Segment & Hierarchical Path Encoding (`mcp/internal_client.py`)**
   - `encode_path_segment(value, *, field_name="identifier", allow_slash=True)`: Validates non-empty segments, rejects control characters (`< 0x20`, `0x7F`), `.`, and `..`, rejects `/` / `\` / `%2f` / `%5c` when `allow_slash=False`, and percent-encodes with `urllib.parse.quote(raw, safe="")`.
   - `encode_hierarchical_path(value, *, field_name="identifier")`: Validates and encodes slash-delimited doc/page paths segment-by-segment with `quote(seg, safe="")` for FastAPI `{...:path}` routes (`kanban/api/v1/docs.py`), rejecting empty segments, `.`, `..`, `//`, `?`, `#`, `\`, and control chars.

2. **`/api/v1/internal/*` & `/internal/*` Isolation (`mcp/internal_client.py`)**
   - `_is_internal_service_path()` checks `^/(?:api/v[0-9]+/)?internal(?:/|$)` case-insensitively across raw and iteratively percent-decoded paths.
   - `_validate_request_path()` and `_verify_built_request()` reject `/internal`, `/internal/*`, `/api/v1/internal`, `/api/v1/internal/*` (and `/api/v[0-9]+/internal`, percent-decoded, and case-insensitive equivalents) with `KbMcpError(McpErrorCode.VALIDATION_FAILED, ...)` when `allow_internal=False`, preventing `KanbanApiClient.request()` from ever signing `X-KB-Internal-Auth` (`principal="mcp-gateway"`) over `/api/v1/internal/gate-worker/*` or `/internal/*`.

3. **Docs Search Fail-Closed Encoding & No Swallowed `VALIDATION_FAILED` (`mcp/surfaces/docs/search.py`)**
   - Encodes `clean_project` / `clean_proj` (`allow_slash=False`) and `sticky_id` (`allow_slash=False`) with `encode_path_segment(...)` and hierarchical doc/page references (`page_path`, `clean_id`, `doc_slug`, `doc_path`, `clean_doc_ref`) with `encode_hierarchical_path(...)` BEFORE `try:` / `except KbMcpError:` blocks.
   - All `except KbMcpError as exc:` fallback blocks re-raise `if exc.code == McpErrorCode.VALIDATION_FAILED: raise` so hostile inputs (`project="KAN/issues"`, `project="../../internal/v1/mcp/introspect"`, `id="../../internal/..."`) fail closed with `VALIDATION_FAILED` and zero sibling upstream calls.

4. **Remaining MCP Surface & Admin Tool Handlers Hardened**
   - Agent surface: `mcp/surfaces/agent/{update_ticket.py,begin_work.py,workpad.py,link_objects.py}` (plus already-hardened `create_ticket.py`, `read_ticket.py`, `add_comment.py`, `complete_work.py`, `transition_ticket.py`).
   - Docs surface: `mcp/surfaces/docs/{read_doc.py,create.py,upsert_doc.py,manage_stickies.py,promote_sticky_to_doc.py,update.py,link_knowledge.py}` (`encode_hierarchical_path` for `{...:path}` doc/page endpoints; `encode_path_segment` for single-segment project/sticky/object/link IDs; `VALIDATION_FAILED` re-raised in all `except KbMcpError` blocks).
   - Admin surface & tools: `mcp/surfaces/admin/{manage_auth_cards.py,manage_principals_and_groups.py,architect_project.py,manage_cycles_and_modules.py,override_ticket_provenance.py}` and `mcp/admin/tools/{manage_workflow_interceptors.py,manage_custom_fields_and_scripts.py,manage_ai_and_agent_runners.py}` (`destructive_lifecycle.py` uses static endpoints only).
   - Zero `database/` imports inside `mcp/` (`lint-imports --no-cache` passes with 0 broken contracts).

5. **Real-ASGI Route Parity (`kanban/api/v1/admin/acl.py` & `mcp/tests/agent/test_sec_mcp_001.py`)**
   - `kanban/api/v1/admin/acl.py`: Changed `@router.get("/{object_id}/manifest", ...)` to `@router.get("/{object_id:path}/manifest", ...)` so `manage_access_policies({"action": "inspect", "object": "docs/arch/auth"})` matches on real ASGI (`httpx.ASGITransport`) after ASGI `%2F` decoding.
   - `mcp/tests/agent/test_sec_mcp_001.py`: Added Cases 5, 6a, 6b, 6c, 7a, 7b verifying real `httpx.ASGITransport` matching on `/{object_id:path}/manifest`, `/api/v1/internal/gate-worker/claim` rejection with 0 dispatches, `search` fail-closed behavior for `project="KAN/issues"` and `project="../../internal/v1/mcp/introspect"` (`include_tree=True`), `update_ticket(identifier="KAN-1/workpad")` rejection, `encode_hierarchical_path` production execution, and `VALIDATION_FAILED` propagation across fallback handlers.

6. **Test & Static Gate Proof**
   - Feature & ACL tests (`mcp/tests/agent/test_sec_mcp_001.py` + `kanban/tests/api/test_admin_acl.py`, `-q -W error`): 15 passed in 3.21s, 0 warnings, 100% coverage on `test_sec_mcp_001.py`.
   - Full MCP + ACL suite (`mcp/tests` + `kanban/tests/api/test_admin_acl.py`, `-n auto -q -W error`): 533 passed in 46.74s, 0 warnings (including fixed `AsyncMock` warning in `mcp/tests/test_app.py` and `runpy` warning in `mcp/tests/cli/test_kanban_cli_auth_and_io.py`), 96% total MCP coverage (`mcp/internal_client.py` 97%, `mcp/surfaces/agent/workpad.py` 97%, `mcp/surfaces/docs/create.py` 97%, `mcp/surfaces/docs/manage_stickies.py` 99%, `mcp/surfaces/admin/manage_cycles_and_modules.py` 97%, `mcp/surfaces/admin/override_ticket_provenance.py` 98%, `mcp/admin/tools/manage_custom_fields_and_scripts.py` 99%, `mcp/admin/tools/manage_workflow_interceptors.py` 95%).
   - Static gates (`ruff check`, `ruff format --check`, `mypy`, `lint-imports --no-cache`, `python -m scripts.check_no_dashes --all`): all exit 0.
   - Visual browser screenshots: N/A - Non-UI Ticket (zero frontend component/style changes).
