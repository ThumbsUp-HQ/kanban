## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `mcp/auth.py` | `L26-L41, L305-L355, L430-L491` | Primary Source |
| `mcp/metadata.py` | `L4-L24, L30-L506, L591-L614, L620-L634` | Primary Source |
| `mcp/tests/agent/test_sec_mcp_003.py` | `L563-L570, L577-L584, L626-L635` | Test |
| `mcp/tests/test_docs_kan18_coverage.py` | `L48-L74` | Test |
| `mcp/tests/test_metadata.py` | `L117-L144, L150-L156` | Test |
| `mcp/tests/test_sec_mcp_010.py` | `L1-L703` | Test |

---
# Reality-Checker Audit Note: KAN-715 (SEC-MCP-010)

## Scope & Remediation Summary
Ticket `KAN-715` (`[SEC-MCP-010][MEDIUM] Reflected Host and X-Forwarded-Host Injection in RFC 9728 Metadata and WWW-Authenticate Headers (CWE-644)`) eliminates untrusted `Host` and `X-Forwarded-Host` reflection across RFC 9728 metadata discovery and MCP 401 `WWW-Authenticate` challenges while keeping `KAN-678` AAL1 fail-closed hardening in `mcp/auth.py` intact.

1. **Fail-Closed Trusted Proxy Peer Verification (`mcp/metadata.py`, `mcp/auth.py`)**:
   - Replaced fail-open `is_trusted_proxy_scope` / `_is_trusted_proxy_peer` defaults: missing, `None`, or empty `scope["client"]`, non-IP harnesses (`"testclient"`, `"localhost"`), and empty `KB_TRUSTED_PROXIES` / `KANBAN_TRUSTED_PROXIES` / `KB_FORWARDED_ALLOW_IPS` / `settings.trusted_proxies` now return `False` immediately (never defaulting to `True` or `127.0.0.1/32`).
   - `X-Forwarded-Host` and `X-Forwarded-Proto` are inspected only when `is_trusted_proxy_scope` returns `True`, evaluating the **rightmost** trusted value across comma-separated/repeated headers and rejecting CR/LF, NUL, control/non-ASCII chars, `@`, `/`, `\`, whitespace, excessive hop lists, and invalid schemes.

2. **Strict Authority Parsing, Allowlisting & Public Origin Precedence (`mcp/metadata.py`, `mcp/auth.py`)**:
   - When `KB_PUBLIC_ORIGIN`, `KANBAN_PUBLIC_ORIGIN`, `KB_PUBLIC_BASE_URL`, `KANBAN_PUBLIC_BASE_URL`, `settings.public_origin`, or explicit `settings.public_base_url` is configured, it overrides `Host` and `X-Forwarded-Host` unconditionally.
   - When no `*_PUBLIC_*` origin is configured:
     - `parse_and_validate_authority` strictly validates IPv4, bracketed IPv6 (without zone IDs), and LDH DNS labels, enforces port bounds `1..65535`, rejects multi-`Host` headers, and blocks control/smuggling characters (`400 Bad Request` on metadata; `resource_metadata` omitted on `401`).
     - `is_authority_allowlisted` permits only hosts matching `KB_ALLOWED_HOSTS` / `KANBAN_ALLOWED_HOSTS` / `settings.allowed_hosts` (ignoring `"*"`), plus local loopback/test authorities (`localhost`, `127.0.0.1`, `[::1]`, `testserver`, `testclient`, `test`) exclusively in non-production mode (`is_production_mode`).
     - Unallowlisted hosts (e.g., `Host: evil.attacker.com`, or any unconfigured host in production mode) fail closed with `421 Misdirected Request` on `/.well-known/oauth-protected-resource*` and omit `resource_metadata` from `401 WWW-Authenticate`.
   - `McpAuthMiddleware._resolve_jwt_expected_origin` and `McpAuthMiddleware._unauthorized_response` reuse the canonical helpers from `mcp.metadata` so JWT validation and 401 challenges follow identical allowlist and proxy rules.

3. **Cache-Control Hardening (`mcp/metadata.py`)**:
   - `protected_resource_metadata_endpoint` returns `Cache-Control: public, max-age=3600` ONLY when the base URL came from a static configured `*_PUBLIC_*` origin, and stamps `Cache-Control: no-store` whenever the base URL is derived from request headers or on any error response (`400`, `404`, `421`).

4. **Test Updates & Coverage (`mcp/tests/test_sec_mcp_010.py` + coordinator-approved #167 updates)**:
   - Added 4-category security regression suite `mcp/tests/test_sec_mcp_010.py`.
   - Updated the 3 pre-hardening assertions approved in board message #167 (`mcp/tests/test_metadata.py`, `mcp/tests/test_docs_kan18_coverage.py`, `mcp/tests/agent/test_sec_mcp_003.py`).

## Verification Evidence
- **Unit & Integration Tests**: `564 passed` (`0 failed`, `0 errors`, `0 warnings` with `-W error`) across the full `mcp/tests/` suite (with isolated `KB_TEST_DB_PREFIX=kb_kan715`).
- **Branch Coverage**: `mcp/metadata.py` `99%` (339 Stmts, 2 Miss, 160 Branch, 3 BrPart); `mcp/auth.py` `98%` (460 Stmts, 4 Miss, 150 Branch, 6 BrPart); `99%` combined.
- **Static Gates**: `uv run --no-sync ruff check .` (0 issues), `uv run --no-sync ruff format --check .` (4282 files formatted), `uv run --no-sync mypy mcp/` (142 source files, 0 issues; repo-wide `uv run --no-sync mypy` reports 4 pre-existing errors solely in untouched `kanban/tests/ops/test_sec_opsio_007.py`), `uv run --no-sync lint-imports` (2 kept, 0 broken), `uv run --no-sync python -m scripts.check_no_dashes --all` (0 issues), `git-diff.patch` parity, and `sha256sum -c` verification.
