# API & MCP Security Architecture Specialist Review - KAN-969

**Ticket:** KAN-969 (`[SEC-MCP-001]` Enforce `CredentialBoundary` on `/resolve`, Fix `read_doc` Token Expansion, and Guard MCP Proxy/Auth)
**Reviewer:** backend-architect (Native Custom Subagent)
**Branch Commit Audited:** `699d2553d3b537ce8836b6b44d5289c30c172fb6` (`feat/KAN-969` pre-merge head; target-file SHA-256 digests anchored in `docs/qa/KAN-969/changed-files-manifest.txt`)
**Verdict: APPROVED**

## Executive Summary

All Round-1 audit findings and `[SEC-MCP-001]` requirements are completely resolved at commit `699d2553d3b537ce8836b6b44d5289c30c172fb6`. Workspace overrides on `/api/v1/resolve` and `ResolutionService` strictly enforce `CredentialBoundary` and caller workspace authorization under non-superuser `kanban_app` (`FORCE ROW LEVEL SECURITY`); `read_doc`-only ephemeral tokens never expand to unified `search` (`0` call-budget burn on `query` and list modes) while preserving end-to-end single-doc retrieval (`search(id=...)` via `introspect_tool="read_doc"`) and surface-scoped `scopes`; and MCP middleware/protocol/metadata layers strip `_UNTRUSTED_CLIENT_AUTH_HEADERS` unconditionally, fail closed when `auth_enabled=False` in any production mode, enforce strict right-to-left `trusted_proxies` CIDR parsing, and reject conflicting multi-value forwarded headers.

## Requirement-by-Requirement Verification

1. **Workspace Override Validation on `/resolve` (`kanban/api/v1/resolve.py:51-173`, `kanban/resolve/service.py:109-201, 360-366`) - PASS**
   - Stops clearing `caller_ws_id = None` when `?workspace=` or `X-KB-Scope-Workspace` is supplied, reuses `resolve_scoped_workspace_id` from `kanban/api/deps.py`, rejects mismatched query/header pairs (`403 WORKSPACE_SCOPE_MISMATCH`), opens a workspace-scoped `RLSSessionFactory` session on authorized cross-workspace switches, and enforces defense-in-depth `credential_boundary.allows_workspace`, `caller_workspace_id`, control-char/length checks, and `Project.workspace_id` filtering inside `ResolutionService`.
   - Verified under non-superuser `kanban_app` with `FORCE ROW LEVEL SECURITY` in `kanban/tests/api/test_resolve_boundary.py`.

2. **Stop `read_doc` -> `search` Ephemeral Expansion While Preserving Single-Doc Read (`kanban/security/ephemeral_mcp_tokens.py:64-73, 637-645, 958, 976-1002, 1078, 1107`, `mcp/protocol.py:1839, 2239-2315`, `mcp/surfaces/docs/search.py:402-438`) - PASS**
   - Retains `"read_doc"` in `SURFACE_ALLOWED_EPHEMERAL_TOOLS["docs"]` while removing `"read_doc"` -> `"search"` expansion from `_compute_surface_tools` (`_compute_surface_tools("docs", ["read_doc"]) == ["read_doc"]`), pre-gating `allowed_tools` before PostgreSQL `consume_ephemeral_mcp_token` (`tool_name="search"` fails closed with `EPHEMERAL_TOOL_FORBIDDEN` and `0` call-budget burn), and returning surface-scoped `scopes` (`["agent:read"]` or `["docs:read"]`) via `SURFACE_EPHEMERAL_SCOPES`.
   - `McpProtocolHandler` (`mcp/protocol.py:2269-2315`) validates `read_doc`-only `tools/call("search", ...)` arguments before `/internal/v1/mcp/introspect`, rejecting `query` and list modes with `EPHEMERAL_TOOL_FORBIDDEN` (`0` introspect calls) and routing authorized single-doc reads (`id` non-empty, `query is None`) via `introspect_tool = "read_doc"`, backed by in-process `_enforce_ephemeral_read_doc_restriction` in `mcp/surfaces/docs/search.py:402-426` and keeping `kanban/tests/workflows/test_sec_sndbx_012.py:232` on `allowed_tools=["read_ticket", "read_doc"]`.

3. **Unconditional Header Stripping, `_PROD_MODES` Auth Guard & Right-to-Left Proxy Trust (`mcp/auth.py:305-310, 590-601, 780-795`, `mcp/settings.py:38-49`, `mcp/metadata.py:279-290, 459-465`, `mcp/protocol.py:965-970, 1381, 1405-1411, 1513-1553`) - PASS**
   - Strips `x-kb-subject-token`, `x-kb-aal-level`, and `x-kb-scopes` unconditionally at `McpAuthMiddleware.__call__` entry before `if not self.settings.auth_enabled:` and `if surface is None:`.
   - Fails closed (`ValueError`) when `auth_enabled=False` in `production`, `prod`, `production_multi_container`, or `multi_container` across `McpSettings`, `McpAuthMiddleware`, and `McpProtocolHandler`.
   - Delegates `is_trusted_proxy_scope` and `McpProtocolHandler._resolve_client_ip_for_request` to `kanban/security/client_ip.py` (`_parse_trusted_networks`, `_is_trusted`, `resolve_client_ip(..., bucket_ipv6=False)`), rejecting `"*"`, `"0.0.0.0/0"`, and `"::/0"`, walking `X-Forwarded-For` right-to-left only from explicit trusted proxy CIDRs, preserving static `KB_PUBLIC_ORIGIN` precedence in production, and rejecting conflicting multi-value `X-Forwarded-Host` / `X-Forwarded-Proto` headers with HTTP `400`.
   - Preserves `mcp -/-> database` (`lint-imports`: `2` kept, `0` broken) and leaves all 24 MCP tool schemas untouched (`<= 1,350` tokens).

4. **Unit Test Coverage, Full-Workspace Static Checks & QA Evidence Bounds - PASS**
   - `docs/qa/KAN-969/unit-test-results.txt` (`L1-L23`): `49 + 308 = 357 passed` under pure unfiltered `pytest -W error` (`0` warnings), with `100%` on `kanban/api/v1/resolve.py`, `96%` on `kanban/resolve/service.py`, `95%` on `kanban/security/ephemeral_mcp_tokens.py`, `98%` on `mcp/auth.py`, `98%` on `mcp/metadata.py`, `96%` on `mcp/protocol.py`, `100%` on `mcp/settings.py`, and `97%` on `mcp/surfaces/docs/search.py` (`TOTAL 97%`).
   - `docs/qa/KAN-969/build-check.txt` (`L1-L28`): unedited full-workspace `uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run lint-imports && uv run python -m scripts.check_no_dashes --all` (`4928` files formatted, `1942` files mypy clean, `2` contracts kept / `0` broken, `EXIT=0`).
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-969/message-to-reality-checker.md` (`L24-L33`, `396` Turn-1 lines `<= 400`) is verified within actual file line bounds (`<= wc -l`).
