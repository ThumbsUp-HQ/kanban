# KAN-808 (SEC-MCP-001) Verification Orientation for Reality-Checker

## Summary of Fix
Closed `SEC-MCP-001` (`CWE-22`, `A01:2021 - Broken Access Control`) additively across the MCP gateway and internal ephemeral revocation boundary while preserving 100% of existing tool schemas, wire DTOs, LOD projections, and `InlineSafeDumper` YAML output.

## Requirement-to-Proof Mapping

1. **Dynamic Path Segment Percent-Encoding (`urllib.parse.quote(segment, safe="")`)**
   - `mcp/internal_client.py` (`encode_path_segment`, `encode_hierarchical_path`, L39-L70): Validates non-empty segments, rejects control characters (`< 0x20`, `0x7F`), `.` and `..`, and percent-encodes with `urllib.parse.quote(raw, safe="")` so `/`, `?`, `#`, and `%` cannot escape path segments or inject query/fragment components.
   - `mcp/surfaces/agent/create_ticket.py` (`create_ticket`, L367-L377): Encodes `project` via `encode_path_segment(..., field_name="project")` before formatting `/api/v1/projects/{encoded_project}/issue-trees`.
   - `mcp/surfaces/agent/read_ticket.py` (`_load_links`, `_load_comments`, `_load_activity`, `_load_workpad`, `_fetch_issue_data`, L180-L395): Encodes `issue_key` / `identifier` via `encode_path_segment(..., field_name="identifier")` on all 5 upstream endpoints.
   - `mcp/help.py` (`_resolve_live_metadata`, L125-L133): Encodes resolved `proj_key` via `encode_path_segment(..., field_name="project")` before calling `/api/v1/projects/{encoded_proj_key}`.
   - `mcp/surfaces/admin/manage_access_policies.py` (`manage_access_policies_tool`, L207-L212): Replaced `quote(..., safe='/')` with `encode_path_segment(object_ref, field_name="object")` so `/` and `..` cannot traverse out of `/api/v1/admin/acl-entries/{object_id}/manifest`.
   - Additional sibling MCP surfaces hardened with zero coverage regression: `mcp/surfaces/agent/add_comment.py` (L134), `mcp/surfaces/agent/complete_work.py` (L302-L305), `mcp/surfaces/agent/transition_ticket.py` (L187-L190), and `mcp/surfaces/docs/search.py` (L695-L699, moved `?limit={limit}` into `params={"limit": limit}`).

2. **Fail-Closed Path Validation, Post-Build Verification & `/internal/v1/*` Isolation**
   - `mcp/internal_client.py` (`KanbanApiClient._validate_request_path`, L295-L335): Rejects paths not starting with `/`, or containing `..`, `//`, `?`, `#`, `\`, control characters, or percent-encoded dot-segments/control characters; blocks `/internal` and `/internal/*` on public `request()`.
   - `mcp/internal_client.py` (`KanbanApiClient._verify_built_request`, L337-L378): Verifies `req.url` origin matches `base_url`, `req.url.raw_path` decodes cleanly to `req.url.path`, `req.url.path` matches the intended decoded path, `req.url.fragment` is empty, and `/internal/*` is forbidden when `allow_internal=False` - all BEFORE signing `X-KB-Internal-Auth` or calling `self._client.send()`.
   - `mcp/internal_client.py` (`KanbanApiClient.internal_request`, L404-L427): Dedicated internal-only helper strictly restricted to `_ALLOWED_INTERNAL_PATHS = frozenset({"/internal/v1/mcp/introspect"})`.
   - `mcp/auth.py` (L639) and `mcp/protocol.py` (L1063, L1387): Migrated all MCP token introspection calls to `internal_request(...)`.

3. **Internal Service Principal Hardening (`verify_revoke_auth`)**
   - `kanban/api/internal/mcp_ephemeral.py` (`verify_revoke_auth`, L75-L85): Restricted `allowed_principals` to `("agent-runtime", "kanban-api")`, rejecting `mcp-gateway` with HTTP `403 FORBIDDEN` (matching `verify_mint_service_principal`).
   - Updated legacy expectations in `kanban/tests/security/test_internal_route_isolation.py` (L299-L326) and `kanban/tests/security/test_ephemeral_mcp_tokens.py` (L900-L924) to verify `mcp-gateway` gets `403` and `agent-runtime` gets `200`.

4. **Test & Static Gate Proof**
   - Feature suite (`mcp/tests/agent/test_sec_mcp_001.py`, `-W error`): 6/6 passed, 0 warnings, 100% coverage.
   - Full MCP suite (`mcp/tests/`): 500/500 passed.
   - Kanban internal route & ephemeral token suite: 11/11 passed.
   - Per-module coverage on every touched file >=95%: `mcp/help.py` (100%), `mcp/surfaces/agent/add_comment.py` (100%), `mcp/surfaces/admin/manage_access_policies.py` (99%), `mcp/surfaces/agent/create_ticket.py` (98%), `mcp/surfaces/agent/complete_work.py` (98%), `mcp/surfaces/agent/transition_ticket.py` (98%), `mcp/internal_client.py` (97%), `kanban/api/internal/mcp_ephemeral.py` (96%), `mcp/auth.py` (95%), `mcp/protocol.py` (95%), `mcp/surfaces/agent/read_ticket.py` (95%), `mcp/surfaces/docs/search.py` (95%).
   - Static gates (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`): all exit 0 (`docs/qa/KAN-808/build-or-typecheck.txt`).
   - Visual browser screenshots: N/A - Non-UI Ticket (zero frontend component/style changes).
   - Note: `docs/qa/KAN-808/api-specialist-review.md` and `docs/qa/KAN-808/ui-specialist-review.md` require coordinator-level `invoke_subagent`.
