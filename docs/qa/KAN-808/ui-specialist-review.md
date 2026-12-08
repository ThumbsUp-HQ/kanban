# UI Specialist Review (Refreshed): KAN-808 (SEC-MCP-001)

- **Scope:** Backend MCP path-encoding (`mcp/internal_client.py` `allow_slash=False` default), JIT help metadata resolution (`mcp/help.py`), and real-ASGI ACL manifest route (`kanban/api/v1/admin/acl.py` `/{object_id:path}/manifest`)
- **Verdict:** **APPROVED**

## Frontend, DTO & UX Compatibility Audit
- **Zero Frontend / CSS Regressions:** Confirmed `kanban/web/` is completely untouched (zero React component, CSS stylesheet, theme token, or TypeScript client changes).
- **`mcp/internal_client.py` (`allow_slash=False` Default, `L59-L78`):** Switching `encode_path_segment` to default `allow_slash=False` fails closed on path separators (`/`, `\`, `%2f`, `%5c`) for all single-segment identifiers while preserving `encode_hierarchical_path` for slash-delimited doc/page routes. Zero changes to MCP tool schemas, LOD tiers (`summary`, `standard`, `full`), or `InlineSafeDumper` YAML output.
- **`mcp/help.py` (`_resolve_live_metadata`, `L103-L147`):** Pre-validating `project` via `encode_path_segment(..., allow_slash=False)` and re-raising `McpErrorCode.VALIDATION_FAILED` prevents traversal/slash injection during JIT help lookup while preserving exact `_TOOL_PARAM_DEFAULTS` and live project metadata keys (`states`, `priorities`, `labels`, `cycles`, `modules`, `custom_fields`, `agents`).
- **`kanban/api/v1/admin/acl.py` (`/{object_id:path}/manifest`, `L118-L133`):** Preserves the exact `AccessManifest` response schema (`users`, `groups`, `deny_overrides`, `agents`) for both single-segment IDs and hierarchical doc/page paths on real ASGI with zero regressions for admin or access-inspection UIs.
