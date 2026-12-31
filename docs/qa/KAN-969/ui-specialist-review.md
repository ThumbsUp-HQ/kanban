# UI, SPA & MCP Client Ergonomics Specialist Review - KAN-969

- **Ticket:** KAN-969 (`[SEC-MCP-001]` Enforce `CredentialBoundary` on `/resolve`, Fix `read_doc` Token Expansion, and Guard MCP Proxy/Auth)
- **Verdict:** APPROVED
- **Specialist:** `ux-architect` (API + UI Dual Specialist Gate - Frontend SPA & MCP Client Consumption Audit)
- **Audited Commit:** `699d2553d3b537ce8836b6b44d5289c30c172fb6`

## 1. Scope & Client Consumption Surfaces Audited

Audited `docs/qa/KAN-969/git-diff.patch`, `kanban/api/v1/resolve.py` (`182` lines), `kanban/resolve/service.py` (`677` lines), `kanban/security/ephemeral_mcp_tokens.py` (`1126` lines), `mcp/protocol.py` (`2864` lines), `mcp/surfaces/docs/search.py` (`805` lines), `mcp/auth.py` (`1007` lines), `mcp/metadata.py` (`709` lines), `mcp/settings.py` (`49` lines), and the QA verification packet (`docs/qa/KAN-969/message-to-reality-checker.md`, `unit-test-results.txt`, `build-check.txt`) to verify frontend React 19 SPA entity-resolution compatibility, MCP client ergonomics, and `<= 1,350`-token MCP schema preservation.

## 2. React 19 SPA `/api/v1/resolve` & `ApiProblem` Consumption

1. **Authorized Same-Workspace & Multi-Workspace Entity Resolution (`kanban/api/v1/resolve.py:L51-L182`):**
   - SPA deep-link, quick-switcher, and Markdown entity-chip calls to `GET /api/v1/resolve` continue resolving human keys, handles, aliases (`X-Kanban-Canonical-Key`), and UUIDs seamlessly across both implicit caller scope and explicit `?workspace=<slug>` or `X-KB-Scope-Workspace` workspace switches.
   - When an authorized multi-workspace user supplies `?workspace=` targeting a secondary workspace (`caller_ws_id != active_ws_id`), `resolve_entity` opens an explicitly scoped `RLSSessionFactory` session (`replace(rls_ctx, workspace_id=caller_ws_id)`) so cross-workspace links resolve accurately under `kanban_app` `FORCE ROW LEVEL SECURITY` instead of returning false 404s.
   - Whitespace-only `?workspace=` parameters fall back gracefully to a valid `X-KB-Scope-Workspace` header (`test_resolve_boundary.py:L341-L347`).
2. **Clean RFC 9457 `ApiProblem` Error Contract & Anti-Enumeration (`kanban/api/v1/resolve.py:L81-L86`, `L136`, `kanban/resolve/service.py:L109-L181`, `L360-L366`):**
   - Out-of-scope workspace overrides (`403 CREDENTIAL_SCOPE_VIOLATION` / `403 INSUFFICIENT_CAPABILITY`), conflicting query-vs-header scopes (`403 WORKSPACE_SCOPE_MISMATCH`), unknown workspace slugs or cross-workspace project UUID probes (`404 NOT_FOUND`), and control-character or oversized inputs (`400`/`422 VALIDATION_FAILED`) all return canonical RFC 9457 `application/problem+json` payloads inside `timing_floor(floor_ms=25.0)`.
   - Frontend `ApiProblem` handlers receive deterministic `code`, `title`, `status`, and `detail` fields with zero raw SQL errors, stack traces, or cross-tenant identifier disclosures.

## 3. MCP Client Ergonomics & Token-Budget Preservation

1. **Seamless Single-Doc `search(id=...)` with Zero-Burn Guardrails for `read_doc`-Only Ephemeral Tokens (`mcp/protocol.py:L2231-L2310`, `mcp/surfaces/docs/search.py:L402-L437`, `kanban/security/ephemeral_mcp_tokens.py:L69-L73`, `L637-L645`, `L976-L1002`):**
   - Ephemeral gate agents granted `allowed_tools=["read_doc"]` continue seeing `search` in `tools/list` on `/mcp/docs` and invoking `search(id="<doc_key_or_uuid>")` as well as `search(id="help")` end-to-end (consuming `tool_name="read_doc"` with narrowed `["docs:read"]` surface scope).
   - Accidental or unauthorized `search(query=...)` and list-mode `search({})` calls are rejected prior to `/internal/v1/mcp/introspect` with a clear, actionable `EPHEMERAL_TOOL_FORBIDDEN` YAML diagnostic (`"read_doc-only ephemeral tokens cannot invoke search query or list modes"`) and **zero** call-budget burn (`calls_used` remains `0`), allowing agents to recover immediately without exhausting ephemeral call quota.
2. **Untouched 24-Tool MCP Schema Budget (`<= 1,350` Tokens):**
   - Zero tool names, parameter definitions, or descriptions were added or expanded across `/mcp/agent` (`9`), `/mcp/docs` (`3`), or `/mcp/admin` (`12`), keeping the global MCP schema token footprint unchanged.
3. **OAuth Protected Resource Metadata & Reverse-Proxy Reliability (`mcp/metadata.py:L279-L290`, `L459-L465`, `mcp/auth.py:L305-L310`, `L590-L600`):**
   - `KB_PUBLIC_ORIGIN` remains authoritative in production for `/.well-known/oauth-protected-resource` discovery by browser and CLI MCP connectors, consistent duplicate forwarded headers (`https, https`) from legitimate proxy hops continue working behind explicit `KB_TRUSTED_PROXIES` CIDRs, and conflicting `X-Forwarded-Host` / `X-Forwarded-Proto` chains fail closed with HTTP `400`.

## 4. QA Evidence & Line-Range Verification

- Verified all 16 Turn-1 `file:Lstart-Lend` citations in `docs/qa/KAN-969/message-to-reality-checker.md` against actual file lengths (`396` total Turn-1 cited lines `<= 400`).
- Verified `docs/qa/KAN-969/unit-test-results.txt` (`49 passed` in `kanban`, `308 passed` in `mcp`, `0` warnings under `-W error`, `97%` combined branch coverage across all 8 modified files with every file `>= 95%`) and `docs/qa/KAN-969/build-check.txt` (`ruff check`, `ruff format --check`, `mypy`, `lint-imports`, and `check_no_dashes --all` all `EXIT=0`).

**Final UI/UX & MCP Client Gate Decision:** `APPROVED`
