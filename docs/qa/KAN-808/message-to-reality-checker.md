## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/internal/mcp_ephemeral.py` | `L75-L88` | Primary Source |
| `kanban/api/v1/admin/acl.py` | `L118-L124` | Primary Source |
| `kanban/tests/security/test_ephemeral_mcp_tokens.py` | `L898-L923, L946-L994` | Test |
| `kanban/tests/security/test_internal_route_isolation.py` | `L296-L323` | Test |
| `mcp/admin/tools/manage_ai_and_agent_runners.py` | `L9-L808` | Primary Source |
| `mcp/admin/tools/manage_custom_fields_and_scripts.py` | `L9-L456` | Primary Source |
| `mcp/admin/tools/manage_workflow_interceptors.py` | `L11-L590` | Primary Source |
| `mcp/auth.py` | `L14-L870` | Primary Source |
| `mcp/cli/schema_cli.py` | `L839-L854` | Primary Source |
| `mcp/help.py` | `L6-L13, L107-L113, L121-L148, L175-L187` | Primary Source |
| `mcp/internal_client.py` | `L7-L557` | Primary Source |
| `mcp/protocol.py` | `L22-L1916` | Primary Source |
| `mcp/surfaces/admin/architect_project.py` | `L9-L15, L140-L152` | Primary Source |
| `mcp/surfaces/admin/manage_access_policies.py` | `L7-L16, L165-L184, L220-L228` | Primary Source |
| `mcp/surfaces/admin/manage_auth_cards.py` | `L10-L16, L247-L271, L328-L352, L357-L363, L381-L387` | Primary Source |
| `mcp/surfaces/admin/manage_cycles_and_modules.py` | `L10-L883` | Primary Source |
| `mcp/surfaces/admin/manage_principals_and_groups.py` | `L10-L384` | Primary Source |
| `mcp/surfaces/admin/override_ticket_provenance.py` | `L9-L289` | Primary Source |
| `mcp/surfaces/agent/add_comment.py` | `L10-L16, L132-L138` | Primary Source |
| `mcp/surfaces/agent/begin_work.py` | `L9-L15, L155-L164` | Primary Source |
| `mcp/surfaces/agent/complete_work.py` | `L12-L18, L24-L30, L212-L235, L285-L291, L312-L321` | Primary Source |
| `mcp/surfaces/agent/create_ticket.py` | `L10-L16, L365-L377` | Primary Source |
| `mcp/surfaces/agent/link_objects.py` | `L9-L15, L154-L160, L167-L173, L190-L196, L248-L257` | Primary Source |
| `mcp/surfaces/agent/read_ticket.py` | `L10-L415` | Primary Source |
| `mcp/surfaces/agent/transition_ticket.py` | `L11-L17, L184-L194` | Primary Source |
| `mcp/surfaces/agent/update_ticket.py` | `L12-L611` | Primary Source |
| `mcp/surfaces/agent/workpad.py` | `L9-L15, L112-L121` | Primary Source |
| `mcp/surfaces/docs/create.py` | `L10-L345` | Primary Source |
| `mcp/surfaces/docs/link_knowledge.py` | `L5-L239` | Primary Source |
| `mcp/surfaces/docs/manage_stickies.py` | `L9-L213` | Primary Source |
| `mcp/surfaces/docs/promote_sticky_to_doc.py` | `L11-L17, L64-L94, L119-L130, L154-L160` | Primary Source |
| `mcp/surfaces/docs/read_doc.py` | `L10-L16, L87-L149, L275-L296` | Primary Source |
| `mcp/surfaces/docs/search.py` | `L10-L757` | Primary Source |
| `mcp/surfaces/docs/update.py` | `L11-L854` | Primary Source |
| `mcp/surfaces/docs/upsert_doc.py` | `L9-L15, L80-L110, L182-L191, L274-L285` | Primary Source |
| `mcp/tests/agent/test_sec_mcp_001.py` | `L1-L1435` | Test |
| `mcp/tests/test_auth.py` | `L629-L635, L647-L653` | Test |
| `mcp/tests/test_ephemeral_auth.py` | `L1217-L1338` | Test |
| `mcp/tests/test_internal_client.py` | `L62-L265` | Test |
| `mcp/tests/test_kan808_coverage.py` | `L1-L1050` | Test |
| `mcp/tests/test_protocol.py` | `L326-L332, L856-L862, L879-L908, L1046-L1052` | Test |
| `tests/mcp/test_gate_sync_delivery.py` | `L122-L127` | Test |

---

# KAN-808 (SEC-MCP-001) Verification Orientation for Reality-Checker

## Summary of Fix & Remediation
Closed `SEC-MCP-001` (`CWE-22`, `A01:2021 - Broken Access Control`) additively across the MCP gateway, all MCP tool surfaces and admin handlers, the `/api/v1/internal/*` isolation boundary, and real-ASGI ACL manifest routing while preserving 100% of existing tool schemas, wire DTOs, LOD projections, and `InlineSafeDumper` YAML output.

Follow-up surgical remediation applied:
- `mcp/internal_client.py`: Changed `encode_path_segment()` default from `allow_slash: bool = True` to `allow_slash: bool = False`, so all single-segment callers (`read_ticket.py`, `create_ticket.py`, `help.py`, `add_comment.py`, `transition_ticket.py`, `complete_work.py`, etc.) reject `/`, `\`, `%2f`, and `%5c` fail-closed by default. Enforced `path.startswith("/api/v1/")` in `_validate_request_path()` and `rel_path.startswith("/api/v1/")` in `_verify_built_request()` when `allow_internal=False` (preserving `_is_internal_service_path()` rejection for `/api/v1/internal/*`), so non-`/api/v1/` paths such as `/oauth/token` and `/mcp/admin` fail closed with `McpErrorCode.VALIDATION_FAILED` and 0 dispatched requests.
- `mcp/protocol.py`, `mcp/cli/schema_cli.py`, and `mcp/help.py`: Wrapped `_handle_jit_help()` (`mcp/protocol.py`) and `build_help()` in `execute_tool_action()` (`mcp/cli/schema_cli.py`) in `try ... except KbMcpError as err:` so hostile `project` values on JSON-RPC `tools/call` JIT-help requests return HTTP `200` `isError: true` YAML (`code: VALIDATION_FAILED`) instead of HTTP `500`, and CLI invocations print `err.to_yaml()` to `stderr` and exit `2` instead of crashing with a traceback. Updated `build_help()` (`mcp/help.py`) to validate non-empty `project` via `encode_path_segment(project, field_name="project", allow_slash=False)` even when `client is None` or `project_metadata` is supplied.
- `mcp/surfaces/admin/manage_access_policies.py`: Added `_encode_inspect_object_ref()` for `action == "inspect"` (`GET /api/v1/admin/acl-entries/{object_id:path}/manifest`), routing slash-delimited hierarchical paths through `encode_hierarchical_path(obj_str.removeprefix("/"), field_name="object")` (rejecting `/`, `//`, `//...`, `?`, `#`, `\`, `..`, and control characters) and single-segment refs through `encode_path_segment(obj_str, field_name="object", allow_slash=False)`.
- `mcp/surfaces/docs/link_knowledge.py`: Preserved explicit `allow_slash=True` at line 186 after `_resolve_source_id()` already validated slash-delimited doc/page keys via `encode_hierarchical_path`, so unresolved doc/page fallbacks encode `/` as `%2F` within a single `{object_ref}` segment.
- `mcp/help.py` and `mcp/surfaces/agent/read_ticket.py`: Validated `encode_path_segment(project, field_name="project", allow_slash=False)` before `/api/v1/resolve` in `_resolve_live_metadata()`, and re-raised `KbMcpError` whenever `exc.code == McpErrorCode.VALIDATION_FAILED` across `mcp/help.py` and `mcp/surfaces/agent/read_ticket.py` sub-loaders (`_load_links`, `_load_comments`, `_load_activity`, `_load_workpad`).

## Requirement-to-Proof Mapping

1. **Dynamic Path Segment & Hierarchical Path Encoding (`mcp/internal_client.py`)**
   - `encode_path_segment(value, *, field_name="identifier", allow_slash=False)`: Validates non-empty segments, rejects control characters (`< 0x20`, `0x7F`), `.`, and `..`, rejects `/`, `\`, `%2f`, and `%5c` by default (`allow_slash=False`), and percent-encodes with `urllib.parse.quote(raw, safe="")`.
   - `encode_hierarchical_path(value, *, field_name="identifier")`: Validates and encodes slash-delimited doc/page paths segment-by-segment with `quote(seg, safe="")` for FastAPI `{...:path}` routes (`kanban/api/v1/docs.py`, `kanban/api/v1/admin/acl.py`), rejecting empty segments, `.`, `..`, `//`, `?`, `#`, `\`, and control chars.

2. **`/api/v1/internal/*` & `/internal/*` Isolation (`mcp/internal_client.py`)**
   - `_is_internal_service_path()` checks `^/(?:api/v[0-9]+/)?internal(?:/|$)` case-insensitively across raw and iteratively percent-decoded paths.
   - `_validate_request_path()` and `_verify_built_request()` reject `/internal`, `/internal/*`, `/api/v1/internal`, `/api/v1/internal/*` (and `/api/v[0-9]+/internal`, percent-decoded, and case-insensitive equivalents) with `KbMcpError(McpErrorCode.VALIDATION_FAILED, ...)` when `allow_internal=False`, preventing `KanbanApiClient.request()` from ever signing `X-KB-Internal-Auth` (`principal="mcp-gateway"`) over `/api/v1/internal/gate-worker/*` or `/internal/*`.

3. **Docs Search Fail-Closed Encoding & No Swallowed `VALIDATION_FAILED` (`mcp/surfaces/docs/search.py`)**
   - Encodes `clean_project` / `clean_proj` (`allow_slash=False`) and `sticky_id` (`allow_slash=False`) with `encode_path_segment(...)` and hierarchical doc/page references (`page_path`, `clean_id`, `doc_slug`, `doc_path`, `clean_doc_ref`) with `encode_hierarchical_path(...)` BEFORE `try:` / `except KbMcpError:` blocks.
   - All `except KbMcpError as exc:` fallback blocks re-raise `if exc.code == McpErrorCode.VALIDATION_FAILED: raise` so hostile inputs (`project="KAN/issues"`, `project="../../internal/v1/mcp/introspect"`, `id="../../internal/..."`) fail closed with `VALIDATION_FAILED` and zero sibling upstream calls.

4. **Remaining MCP Surface & Admin Tool Handlers Hardened**
   - Agent surface: `mcp/surfaces/agent/{create_ticket.py,read_ticket.py,add_comment.py,complete_work.py,transition_ticket.py,update_ticket.py,begin_work.py,workpad.py,link_objects.py}` and `mcp/help.py`.
   - Docs surface: `mcp/surfaces/docs/{read_doc.py,create.py,upsert_doc.py,manage_stickies.py,promote_sticky_to_doc.py,update.py,link_knowledge.py}` (`encode_hierarchical_path` for `{...:path}` doc/page endpoints; `encode_path_segment` for single-segment project/sticky/object/link IDs; `VALIDATION_FAILED` re-raised in all `except KbMcpError` blocks).
   - Admin surface & tools: `mcp/surfaces/admin/{manage_access_policies.py,manage_auth_cards.py,manage_principals_and_groups.py,architect_project.py,manage_cycles_and_modules.py,override_ticket_provenance.py}` and `mcp/admin/tools/{manage_workflow_interceptors.py,manage_custom_fields_and_scripts.py,manage_ai_and_agent_runners.py}` (`destructive_lifecycle.py` uses static endpoints only).
   - Zero `database/` imports inside `mcp/` (`lint-imports --no-cache` passes with 0 broken contracts).

5. **Real-ASGI Route Parity & Negative Tests (`kanban/api/v1/admin/acl.py` & `mcp/tests/agent/test_sec_mcp_001.py`)**
   - `kanban/api/v1/admin/acl.py`: Changed `@router.get("/{object_id}/manifest", ...)` to `@router.get("/{object_id:path}/manifest", ...)` so `manage_access_policies({"action": "inspect", "object": "docs/arch/auth"})` matches on real ASGI (`httpx.ASGITransport`) after ASGI `%2F` decoding.
   - `mcp/tests/agent/test_sec_mcp_001.py`: Updated `test_case_2b` (`read_ticket({"identifier": "KAN-1/comments"})`, `build_help("create_ticket", project="../../internal/v1/mcp/introspect")`, `manage_access_policies_tool` with `/`, `//`, `//docs/arch`, and `docs/arch/auth?x=1#y`) to assert fail-closed `McpErrorCode.VALIDATION_FAILED` with 0 upstream requests, and added Cases 8a, 8b, and 8c proving via real `httpx.ASGITransport` that `read_ticket({"identifier": "KAN-1/workpad"})`, `create_ticket({"project": "KAN/members", "summary": "help"})`, and `build_help("create_ticket", project="KAN/members")` fail closed with `VALIDATION_FAILED` before reaching sibling FastAPI endpoints, while `read_ticket` sub-loaders, `help._resolve_live_metadata()`, and `search` propagate `VALIDATION_FAILED`.

6. **Test & Static Gate Proof**
   - Feature & Security tests (`mcp/tests/agent/test_sec_mcp_001.py`, `mcp/tests/test_kan808_coverage.py`, `mcp/tests/test_internal_client.py`, `mcp/tests/test_ephemeral_auth.py`, `kanban/tests/api/test_admin_acl.py`, `kanban/tests/security/test_internal_route_isolation.py`, `kanban/tests/security/test_ephemeral_mcp_tokens.py`, `-n 4 -q -W error`): 72 passed in 7.06s, 0 warnings.
   - Full MCP + ACL + Internal Route Isolation + Ephemeral MCP Tokens suite (`mcp/tests`, `kanban/tests/api/test_admin_acl.py`, `kanban/tests/security/test_internal_route_isolation.py`, `kanban/tests/security/test_ephemeral_mcp_tokens.py`, `-n 4 -q -W error`): 560 passed in 64.54s, 0 warnings, `TOTAL 97%` and `>=95%` branch+statement coverage across all 36 touched production modules (`mcp/internal_client.py` 97%, `mcp/protocol.py` 95%, `mcp/cli/schema_cli.py` 96%, `mcp/help.py` 100%, `mcp/surfaces/agent/create_ticket.py` 98%, `mcp/surfaces/agent/read_ticket.py` 95%, `mcp/surfaces/agent/begin_work.py` 100%, `mcp/surfaces/agent/update_ticket.py` 98%, `mcp/surfaces/agent/link_objects.py` 99%, `mcp/surfaces/admin/manage_access_policies.py` 99%, `mcp/surfaces/admin/manage_auth_cards.py` 98%, `mcp/surfaces/admin/architect_project.py` 100%, `mcp/surfaces/admin/manage_principals_and_groups.py` 99%, `mcp/admin/tools/manage_ai_and_agent_runners.py` 97%, `mcp/surfaces/docs/search.py` 97%, `mcp/surfaces/docs/upsert_doc.py` 99%, `mcp/surfaces/docs/link_knowledge.py` 99%, `mcp/surfaces/docs/promote_sticky_to_doc.py` 99%, `mcp/surfaces/docs/read_doc.py` 99%, `mcp/surfaces/docs/update.py` 97%, `kanban/api/internal/mcp_ephemeral.py` 96%, `kanban/api/v1/admin/acl.py` 100%).
   - Static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports --no-cache`, `python -m scripts.check_no_dashes --all`): all exit 0.
   - Visual browser screenshots: N/A - Non-UI Ticket (zero frontend component/style changes).
