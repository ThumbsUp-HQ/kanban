# UI Specialist Review: KAN-808 (SEC-MCP-001)

- **Scope:** Backend MCP path-encoding & internal isolation hardening (`mcp/internal_client.py`, `mcp/surfaces/{agent,docs,admin}/*`, `mcp/admin/tools/*`) and real-ASGI ACL manifest route (`kanban/api/v1/admin/acl.py` `/{object_id:path}/manifest`)
- **Verdict:** **APPROVED**

## Frontend, DTO & UX Compatibility Audit
- **Zero Frontend / CSS Regressions:** Confirmed `kanban/web/` is completely untouched (zero React component, stylesheet, theme token, or TypeScript client changes).
- **`AccessManifest` DTO & Admin ACL Route Parity (`kanban/api/v1/admin/acl.py#L118-L133`):**
  - Widening `GET /api/v1/admin/acl-entries/{object_id:path}/manifest` from `{object_id}` to `{object_id:path}` preserves full backward compatibility for UUID and single-segment canonical keys while enabling slash-delimited hierarchical doc/page paths (such as `docs/arch/auth`) on real ASGI.
  - The response model remains the exact unchanged `AccessManifest` schema (`users`, `groups`, `deny_overrides`, `agents`), ensuring zero regressions for any frontend or admin inspection surface.
- **MCP Tool Schemas & LOD YAML Stability:**
  - `encode_path_segment`, `encode_hierarchical_path`, and `/api/v1/internal/*` isolation harden outbound request construction and fail closed with `VALIDATION_FAILED` on hostile traversal inputs without altering MCP tool input schemas, LOD tiers (`summary`, `standard`, `full`), or compact `InlineSafeDumper` YAML output formats.
