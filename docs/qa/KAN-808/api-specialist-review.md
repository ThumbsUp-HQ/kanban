# API Specialist Review - KAN-808 (`SEC-MCP-001`)

- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Ticket:** `KAN-808` - `[SEC-MCP-001][CRITICAL] Internal API Path Traversal and Query/Fragment Injection via Unencoded Tool Parameters`
- **Commit Audited:** `fb041767` (merged on `main`)
- **Files Audited:**
  - `mcp/internal_client.py`
  - `kanban/api/internal/mcp_ephemeral.py`
  - `mcp/auth.py`, `mcp/protocol.py`, `mcp/help.py`
  - `mcp/surfaces/admin/manage_access_policies.py`
  - `mcp/surfaces/agent/create_ticket.py`, `read_ticket.py`, `add_comment.py`, `complete_work.py`, `transition_ticket.py`
  - `mcp/surfaces/docs/search.py`
  - `mcp/tests/agent/test_sec_mcp_001.py`
  - `docs/qa/KAN-808/git-diff.patch`, `unit-test-results.txt`, `build-or-typecheck.txt`, `contract-sample.json`
- **Verdict:** **APPROVED**

## 1. Three-Layer Defense-in-Depth (`CWE-22` Closure)
- **Layer 1 - Strict Dynamic Path Segment Encoding:**
  - `encode_path_segment` (`mcp/internal_client.py:L41-L50`) rejects empty values, ASCII control chars (`< 0x20`, `0x7F`), `.`, `..`, and any substring containing `..` fail-closed with `KbMcpError(McpErrorCode.VALIDATION_FAILED, ..., field=field_name)`, then encodes with `urllib.parse.quote(raw, safe="")` (neutralizing `/`, `?`, `#`, `%`, `@`).
  - `encode_hierarchical_path` (`mcp/internal_client.py:L53-L68`) enforces segment-by-segment encoding for slash-delimited paths while rejecting `//`, `?`, `#`, `\`, control chars, and empty/traversal segments.
  - Applied across all target handlers and sibling MCP surfaces: `mcp/surfaces/agent/create_ticket.py` (`L367-L375`), `mcp/surfaces/agent/read_ticket.py` (`L180`, `L253`, `L314`, `L338`, `L391`), `mcp/help.py` (`L126-L130`), `mcp/surfaces/admin/manage_access_policies.py` (`L208-L211`, replacing `quote(...)` with default `safe='/'`), `mcp/surfaces/agent/add_comment.py` (`L134`), `mcp/surfaces/agent/complete_work.py` (`L302-L306`), `mcp/surfaces/agent/transition_ticket.py` (`L187-L191`), and `mcp/surfaces/docs/search.py` (`L695-L699`, migrating `?limit={limit}` to `params={"limit": limit}`).
- **Layer 2 - Pre-Build & Post-Build Request Path Integrity + Internal Route Isolation (`mcp/internal_client.py`):**
  - `_validate_request_path` (`L296-L337`) rejects paths without leading `/`, or containing control chars, `..`, `//`, `?`, `#`, `\`, or percent-encoded traversal/control segments (`unquote(seg)`).
  - Public `KanbanApiClient.request()` (`L380-L403`, `allow_internal=False`) unconditionally blocks `/internal`, `/internal/*`, and percent-decoded `/internal*` paths (`L330-L337`).
  - Dedicated `KanbanApiClient.internal_request()` (`L405-L428`, `allow_internal=True`) restricts internal calls strictly to `_ALLOWED_INTERNAL_PATHS = frozenset({"/internal/v1/mcp/introspect"})` (`L31`, `L326-L329`). All legitimate introspection callers (`mcp/auth.py:L639`, `mcp/protocol.py:L1063`, `L1387`) are migrated cleanly to `internal_request()`.
  - `_verify_built_request` (`L339-L378`) executes immediately after `self._client.build_request(...)` (`L523`) and strictly BEFORE `X-KB-Internal-Auth` HMAC signing (`L524-L530`) or mTLS dispatch (`L531`), asserting exact `(scheme, host, port)` origin match, strict ASCII `raw_path`, `unquote(actual_raw_path) == req.url.path == f"{base_path}{unquote(intended_path)}"`, empty `req.url.fragment`, and non-`/internal*` target for `allow_internal=False`.
- **Layer 3 - Internal Service Trust Boundary (`kanban/api/internal/mcp_ephemeral.py`):**
  - `verify_revoke_auth` (`L75-L85`) removes `"mcp-gateway"` from `allowed_principals`, restricting `POST /internal/v1/mcp/ephemeral-tokens/by-execution/{execution_id}/revoke` strictly to `("agent-runtime", "kanban-api")` (matching `verify_mint_service_principal` at `L61-L72`). Any `mcp-gateway` revocation attempt is rejected with `403 FORBIDDEN`.

## 2. API Contract, Layered Architecture & Wire Compatibility
- **Zero Wire Contract Regression:** All MCP tool names, JSON input schemas, LOD projections, `InlineSafeDumper` YAML formatting, and upstream REST response DTOs remain unchanged. Legitimate identifiers (`KANBA`, `KAN-808`, `@adam`, slash-containing doc keys) are encoded cleanly and dispatched identically.
- **Canonical Fail-Closed Errors:** Hostile traversal/injection payloads fail fast at the MCP client/handler boundary with `KbMcpError(McpErrorCode.VALIDATION_FAILED)` and `0` upstream requests dispatched; unauthorized internal service revocation returns RFC 7807 `403 FORBIDDEN`.
- **Import Boundary Preserved:** `lint-imports` confirms `mcp/` remains strictly isolated from `database/` (`2 kept, 0 broken`).

## 3. Verification Evidence
- **Feature Tests (`mcp/tests/agent/test_sec_mcp_001.py`, `-W error`):** `6 passed in 0.07s` (`0` warnings, `0` failures).
- **Full MCP Regression Suite (`docs/qa/KAN-808/unit-test-results.txt`):** `500 passed` in `43.94s` (`96%` overall coverage; touched modules: `mcp/internal_client.py` `97%`, `mcp/help.py` `100%`, `mcp/surfaces/admin/manage_access_policies.py` `99%`, `mcp/surfaces/agent/create_ticket.py` `98%`, `mcp/surfaces/agent/read_ticket.py` `95%`, `mcp/surfaces/agent/add_comment.py` `100%`, `mcp/surfaces/agent/complete_work.py` `98%`, `mcp/surfaces/agent/transition_ticket.py` `98%`, `mcp/surfaces/docs/search.py` `95%`, `mcp/auth.py` `95%`, `mcp/protocol.py` `95%`).
- **Kanban Internal Route Isolation & Ephemeral Token Suite:** `11 passed in 8.87s` (`kanban/api/internal/mcp_ephemeral.py`: `50` stmts, `1` miss, `2` branches, `1` partial -> `96%`).
- **Static & Policy Gates (`docs/qa/KAN-808/build-or-typecheck.txt`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3580 files already formatted`
  - `mypy`: `Success: no issues found in 1532 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1343 files, 5349 dependencies`)
  - `python -m scripts.check_no_dashes --all`: passed.
- **Diff Hygiene (`docs/qa/KAN-808/git-diff.patch`):** Clean 1282-line unified diff scoped strictly to `KAN-808`.

## Final Verdict
**APPROVED** - Commit `fb041767` closes `SEC-MCP-001` (`CWE-22`) across all three defense layers with `95%-100%` coverage on touched modules, strict `mcp -> kanban` layer compliance, and zero wire contract regressions.
