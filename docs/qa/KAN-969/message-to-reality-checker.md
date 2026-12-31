# KAN-969 Verification Proof Packet: [SEC-MCP-001]

## Summary of Changes

1. **Workspace Override Validation (`kanban/api/v1/resolve.py`, `kanban/resolve/service.py`):**
   - Removed `caller_ws_id = None` clearing when `?workspace=` or `X-KB-Scope-Workspace` is supplied.
   - Reused `resolve_scoped_workspace_id` from `kanban/api/deps.py` to enforce control-character rejection, length bounds, `principal.credential_boundary.allows_workspace`, and `kb_auth_can_access_workspace`.
   - Rejected mismatched `?workspace=` query and `X-KB-Scope-Workspace` header pairs (`403 WORKSPACE_SCOPE_MISMATCH`), opened a scoped RLS session when an authorized multi-workspace principal switches via `?workspace=`, and added defense-in-depth validation of `workspace_ref`, `credential_boundary`, `caller_workspace_id`, and project-UUID workspace filtering inside `ResolutionService`.
2. **Stop `read_doc` to `search` Expansion While Preserving `search(id=...)` Read (`kanban/security/ephemeral_mcp_tokens.py`, `mcp/protocol.py`, `mcp/surfaces/docs/search.py`):**
   - Kept `SURFACE_ALLOWED_EPHEMERAL_TOOLS["docs"]` as `frozenset({"search_knowledge", "read_doc", "search"})` so authorized `read_doc`-only tokens can still execute direct single-doc reads (`tool_name="read_doc"`), while `_compute_surface_tools`, the pre-consumption `allowed_tools` gate before PG `consume_ephemeral_mcp_token`, and the 0-rows-updated fallback never expand `"read_doc"` into `"search"` (`0` budget burn on `tool_name="search"`).
   - Returned surface-scoped `scopes` (`["agent:read"]` or `["docs:read"]`) via `SURFACE_EPHEMERAL_SCOPES` on both non-consuming and consuming introspection paths instead of unconditional `["agent:read", "docs:read"]`.
   - In `mcp/protocol.py`, kept `{"search", "search_knowledge", "read_doc"}` able to list and route `search` on `Surface.DOCS`, and gated `read_doc`-only `tools/call("search", ...)` before `/internal/v1/mcp/introspect`: if `query is not None` or `id` is missing/blank, immediately return `EPHEMERAL_TOOL_FORBIDDEN` (`0` introspect calls, `0` budget burn); otherwise (`id` non-empty, `query is None`), consume via `introspect_tool = "read_doc"`.
   - Added `_enforce_ephemeral_read_doc_restriction` in `mcp/surfaces/docs/search.py` blocking `search(query=...)` and list modes for `read_doc`-only ephemeral contexts even when called in-process.
3. **Proxy Trust, Unconditional Header Stripping, Client-IP Parity & Production Auth Guard (`mcp/auth.py`, `mcp/metadata.py`, `mcp/settings.py`, `mcp/protocol.py`):**
   - Stripped `_UNTRUSTED_CLIENT_AUTH_HEADERS` (`x-kb-subject-token`, `x-kb-aal-level`, `x-kb-scopes`) unconditionally at entry of `McpAuthMiddleware.__call__`, before both `if not self.settings.auth_enabled:` and `if surface is None:`.
   - Added fail-closed production auth guards rejecting `auth_enabled=False` across all `_PROD_MODES` (`production`, `prod`, `production_multi_container`, `multi_container`) in `McpSettings`, `McpAuthMiddleware.__init__`, `McpProtocolHandler.__init__`, and header-trust fallback.
   - Reused `_parse_trusted_networks` and `_is_trusted` from `kanban/security/client_ip.py` inside `is_trusted_proxy_scope` (rejecting `"*"`, `"0.0.0.0/0"`, `"::/0"`), kept static `KB_PUBLIC_ORIGIN` precedence in production, and rejected conflicting multi-value `X-Forwarded-Host` and `X-Forwarded-Proto` headers with HTTP 400 `UntrustedHostError`.
   - Replaced raw `request.client.host` fallbacks in `McpProtocolHandler` (`tools/call` rate-limit key and `_resolve_initialize_principal_key`) with `_resolve_client_ip_for_request` delegating to `resolve_client_ip` (right-to-left XFF behind explicit `trusted_proxies`).

## Turn-1 Primary Source Files

- `kanban/api/v1/resolve.py:L51-L141`
- `kanban/resolve/service.py:L133-L182`
- `kanban/security/ephemeral_mcp_tokens.py:L65-L74`, `L637-L645`, `L976-L1002`
- `mcp/auth.py:L305-L310`, `L590-L600`
- `mcp/protocol.py:L965-L970`, `L1513-L1553`, `L2269-L2307`
- `mcp/metadata.py:L279-L290`, `L459-L465`
- `mcp/settings.py:L39-L49`
- `mcp/surfaces/docs/search.py:L402-L426`
- `docs/qa/KAN-969/unit-test-results.txt:L1-L23`
- `docs/qa/KAN-969/build-check.txt:L1-L28`

## Legacy Test Assertions Updated to Match Hardened Contracts

- `kanban/tests/security/test_ephemeral_mcp_tokens.py:L120`: updated expected `intro.scopes` on `surface="agent"` from `["agent:read", "docs:read"]` to `["agent:read"]`.
- `kanban/tests/workflows/test_sec_sndbx_012.py:L232`, `L262-L266`, `L747-L753`: kept `allowed_tools=["read_ticket", "read_doc"]`, updated `call2` to consume `tool_name="read_doc"`, and asserted `"read_doc" in allowed_tools` and `"search" not in allowed_tools` on both cases.
- `mcp/tests/test_ephemeral_auth.py:L1049-L1122`: asserted surface-scoped `["docs:read"]` scopes, `allowed_tools == ["read_doc"]`, `EPHEMERAL_TOOL_FORBIDDEN` for `tool_name="search"`, and success for `tool_name="read_doc"`.
- `mcp/tests/test_docs_kan18_coverage.py:L202-L326`: asserted `read_doc`-only list mode `{}` returns `EPHEMERAL_TOOL_FORBIDDEN` and kept 5 error-branch assertions using `search_knowledge`.
- `mcp/tests/test_metadata.py:L120-L152`: asserted conflicting `X-Forwarded-Proto` / `X-Forwarded-Host` raise `UntrustedHostError(400)` and consistent repeated values remain accepted.
- `mcp/tests/test_sec_mcp_010.py:L87-L90`, `L315-L348`, `L604-L606`: passed `eff_settings` directly in `_build_auth_app`, asserted conflicting multi-value XFH/XFP fail closed with 400, and asserted `"*"`, `"0.0.0.0/0"`, `"::/0"` are rejected.
- `mcp/tests/agent/test_sec_mcp_003.py:L634`: asserted wildcard `KB_TRUSTED_PROXIES="*"` returns `False`.

## New Regression Test Suites

- `kanban/tests/api/test_resolve_boundary.py`: enforces `current_user == 'kanban_app'` under `FORCE ROW LEVEL SECURITY`, tests `CredentialBoundary` and `kb_auth_can_access_workspace` denials, query/header mismatch, control chars, unknown slug 404, authorized cross-workspace resolution, `ResolutionService` defense-in-depth checks, and `session_factory is None` fallbacks.
- `mcp/tests/test_ephemeral_docs_scoping.py`: tests `SURFACE_ALLOWED_EPHEMERAL_TOOLS["docs"]`, `_compute_surface_tools`, real PostgreSQL `consume_ephemeral_mcp_token` parity (`search` fails with 0 budget burn, `read_doc` succeeds with `docs:read`), end-to-end `McpProtocolHandler` `search(id="docs/arch")` read via `introspect_tool="read_doc"`, blocked query/list modes with 0 introspect calls, and `search_handler` in-process guards.
- `mcp/tests/test_proxy_and_auth_guards.py`: tests unconditional header stripping on `auth_enabled=False` and `surface is None` paths, fail-closed prod guards across all 4 `_PROD_MODES`, strict CIDR parsing rejecting `"*"`/`0.0.0.0/0`/"::/0", `KB_PUBLIC_ORIGIN` precedence, conflicting XFH/XFP rejection, and positive/negative right-to-left `X-Forwarded-For` client-IP resolution behind explicit `trusted_proxies`.

## Coverage & Verification Summary

- `kanban` suite (pure unfiltered `-W error`, non-superuser `kanban_app` FORCE RLS): `49 passed in 33.96s`, 0 failures, 0 warnings.
- `mcp` suite (pure unfiltered `-W error`): `308 passed in 38.12s`, 0 failures, 0 warnings.
- Combined branch coverage across all 8 modified source files: `97%` total (`kanban/api/v1/resolve.py` `100%`, `kanban/resolve/service.py` `96%`, `kanban/security/ephemeral_mcp_tokens.py` `95%`, `mcp/auth.py` `98%`, `mcp/metadata.py` `98%`, `mcp/protocol.py` `96%`, `mcp/settings.py` `100%`, `mcp/surfaces/docs/search.py` `97%`).
- Full-repo static checks (`docs/qa/KAN-969/build-check.txt`, literal unedited command line): `ruff check .`, `ruff format --check .` (`4928 files already formatted`), `mypy` (`1942 source files`), `lint-imports` (`2 kept, 0 broken`, `mcp -/-> database`), and `scripts.check_no_dashes --all` all exited `0`.
- UI specialist review: `docs/qa/KAN-969/ui-specialist-review.md` (`Verdict: APPROVED`, `ux-architect` SPA & MCP Client Consumption Audit).

## Known Non-Blocking Out-of-Scope Note

- `database/migrations/sql/p6_45_harden_workspace_null_rls.up.sql` still contains the legacy `'read_doc' = ANY (t.allowed_tools)` clause inside SQL function `consume_ephemeral_mcp_token`. `kanban/security/ephemeral_mcp_tokens.py` pre-gates `allowed_tools` before calling the RPC so `read_doc`-only tokens never hit that branch or burn budget. Removing the SQL branch belongs in a follow-up migration ticket outside this task's file allowlist.

## Additional Proof Artifacts

- `docs/qa/KAN-969/git-diff.patch`
- `docs/qa/KAN-969/ui-specialist-review.md`
