# API Specialist Gate Review: KAN-715 (`SEC-MCP-010` / `CWE-644`)

- **Ticket:** `KAN-715` - `[SEC-MCP-010] Reflected Host and X-Forwarded-Host Injection in RFC 9728 Protected Resource Metadata and WWW-Authenticate Bearer Challenges` (`CWE-644`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Merged `main` Commit:** `b1a47ba4353058dd306d928ba35fed1510ad6662`
- **Verdict:** **APPROVED**

---

## 1. Scope & Artifacts Audited Directly From Disk

1. `mcp/metadata.py` (`lines 1-634`)
2. `mcp/auth.py` (`lines 1-930`)
3. `mcp/app.py` (`lines 1-368`, mount & routing parity check)
4. `kanban/app.py` (`lines 699-717`, top-level `/.well-known/oauth-protected-resource` delegation check)
5. `mcp/tests/test_sec_mcp_010.py` (`lines 1-703`)
6. `mcp/tests/test_metadata.py` (`lines 1-156`)
7. `mcp/tests/test_auth.py` (`lines 1-759`)
8. `docs/qa/KAN-715/git-diff.patch` (`lines 1-1688`)
9. `docs/qa/KAN-715/unit-test-results.txt` (`lines 1-580`)
10. `docs/qa/KAN-715/build-check.txt` (`lines 1-38`)
11. `docs/qa/KAN-715/contract-sample.json` (`lines 1-150`)

---

## 2. Fail-Closed Security Verification (`SEC-MCP-010` / `CWE-644`)

### 2.1 Canonical Public Origin Precedence & Trusted Proxy Verification (`mcp/metadata.py`)
- **Static Public Origin Precedence (`mcp/metadata.py:33-38, 142-159, 457-459`):**
  - `get_configured_public_origin` resolves `KB_PUBLIC_ORIGIN`, `KANBAN_PUBLIC_ORIGIN`, `KB_PUBLIC_BASE_URL`, `KANBAN_PUBLIC_BASE_URL`, `settings.public_origin`, or explicit `settings.public_base_url` (filtering out the unconfigured placeholder `"https://kanban.example"` at `lines 82, 156`).
  - When a static public origin is configured, `resolve_public_base_url_with_source` (`lines 448-459`) returns `(configured_origin, True)` immediately without inspecting `Host`, `X-Forwarded-Host`, or `X-Forwarded-Proto`.
- **Removal of Implicit Loopback / Missing-Client Proxy Trust (`mcp/metadata.py:162-228`):**
  - `_resolve_raw_trusted_proxies` (`lines 162-179`) reads trusted proxy CIDRs strictly from explicit argument, `settings.trusted_proxies`, or `KB_TRUSTED_PROXIES` / `KANBAN_TRUSTED_PROXIES` / `KB_FORWARDED_ALLOW_IPS`, eliminating the previous hardcoded `"127.0.0.1/32,::1/128"` fallback.
  - `_extract_peer_ip` (`lines 182-200`) normalizes IPv4/IPv6 (including unwrapping IPv4-mapped IPv6 `peer_ip.ipv4_mapped`, `lines 198-199`) and returns `None` for missing `scope["client"]`, `"testclient"`, `"localhost"`, or malformed strings; `is_trusted_proxy_scope` (`lines 203-227`) returns `False` whenever `peer_ip is None` or no trusted proxy CIDRs are configured.
- **Rightmost Hop Extraction & Strict HTTP Authority Parsing (`mcp/metadata.py:253-334, 378-446`):**
  - When `trust_fwd=True`, `_extract_rightmost_forwarded_value` (`lines 378-400`) validates every header value and hop for printable ASCII (`0x20..0x7E`, zero CR/LF/NUL/DEL), length (`<= 512`), and hop count (`1 <= len(tokens) <= 16`), returning `tokens[-1]` (the rightmost trusted-proxy-appended hop, defeating client-prepended leftmost `X-Forwarded-Host` spoofing).
  - `extract_validated_request_origin` (`lines 403-445`) rejects multiple `Host` headers (`400 invalid_host`, `lines 411-413`), missing `Host` (`400 missing_host`, `lines 433-435`), and non-`http`/`https` schemes (`400 invalid_proto`, `lines 439-442`).
  - `parse_and_validate_authority` (`lines 316-333`), `_parse_ipv6_authority` (`lines 265-286`), `_parse_hostname_or_ipv4_authority` (`lines 289-313`), and `_parse_port` (`lines 253-262`) reject `@`, `/`, `\`, `?`, `#`, `;`, `,`, whitespace, control/non-ASCII bytes, IPv6 `%zone` identifiers, unbracketed IPv6, invalid DNS labels, hostnames `> 253` bytes, and ports outside `1..65535` with `UntrustedHostError(..., status_code=400, error_code="invalid_host")`.
- **Host Allowlist Enforcement & Cache-Poisoning Mitigation (`mcp/metadata.py:119-140, 336-376, 478-489, 580-634`):**
  - `parse_allowed_hosts` (`lines 336-362`) parses `KB_ALLOWED_HOSTS` / `KANBAN_ALLOWED_HOSTS` / `settings.allowed_hosts` into canonical `(host, port)` tuples and explicitly skips wildcard `"*"` (`lines 357-358`).
  - `is_authority_allowlisted` (`lines 365-375`) permits `(canonical_host, port)` or `(canonical_host, None)` in `allowed_hosts` (enforcing port pinning when a port is configured), and permits `DEV_LOOPBACK_HOSTS` (`localhost`, `127.0.0.1`, `[::1]`, `testserver`, `testclient`, `test`) strictly when `is_production_mode` (`lines 119-140`) is `False`.
  - Un-allowlisted authorities raise `UntrustedHostError("Untrusted Host header", status_code=421, error_code="untrusted_host")` (`lines 485-486`), which `protected_resource_metadata_endpoint` (`lines 594-601`) renders as HTTP `421` `{"error": "untrusted_host", "message": "Untrusted Host header"}` without reflecting the attacker's host and with `Cache-Control: no-store`.
  - `Cache-Control: public, max-age=3600` is emitted **only** when `is_static_origin` is `True` (`line 626`); all request-derived `200`, `400`/`421`, and `404` metadata responses stamp `Cache-Control: no-store` plus `Vary: Origin, Host, X-Forwarded-Host, X-Forwarded-Proto` (`lines 589, 600, 623, 626`).

### 2.2 `WWW-Authenticate` Bearer Challenge & JWT Expected Origin Hardening (`mcp/auth.py`)
- **`_is_trusted_proxy_peer` Unification (`mcp/auth.py:307-309`):** Delegates directly to `is_trusted_proxy_scope(scope, settings=self.settings)`, removing the legacy `scope is None` / `"testclient"` / `"localhost"` / `"127.0.0.1/32"` implicit trust branches.
- **Fail-Closed `401 WWW-Authenticate` Challenge Construction (`mcp/auth.py:433-502`):**
  - `_resolve_unauthorized_base_url` (`lines 433-467`) returns `get_configured_public_origin(self.settings)` when configured (`lines 439-441`); otherwise validates headers via `extract_validated_request_origin` (`lines 450-456`), permits only `allowed_hosts` (`lines 458-460`) or non-production `DEV_LOOPBACK_HOSTS` (`lines 461-466`), and returns `None` on any untrusted/malformed host or unconfigured production request (`lines 445, 456, 467`).
  - `_unauthorized_response` (`lines 469-502`) includes `resource_metadata="{metadata_url}"` only when `base_url is not None` (`lines 478-484`); when `base_url is None`, it omits `resource_metadata` cleanly and emits `WWW-Authenticate: Bearer realm="kanban-mcp"` (`lines 486-487`), preventing OAuth2 discovery redirection to attacker-controlled hosts.
- **JWT Expected Origin Hardening (`mcp/auth.py:311-354`):**
  - `_resolve_jwt_expected_origin` (`lines 311-354`) eliminates the former `if trust_fwd or ...` bypass (which accepted un-allowlisted `X-Forwarded-Host` values from trusted proxies) and now requires `is_authority_allowlisted(...)`, membership in `self.settings.allowed_origins`, or exact `authority.lower() == api_netloc`, falling back fail-closed to `self.settings.kanban_api_base_url` (`"https://127.0.0.1:8443"`).

---

## 3. RFC 9728 Surface Indicators & Wire Contract Compatibility

- **Surface-Specific Scopes & Resource Identifiers (`mcp/metadata.py:27-31, 506-577`, `mcp/auth.py:479-484`):**
  - `/mcp/agent` (and bare `/.well-known/oauth-protected-resource`): `"resource": "<base>/mcp/agent"`, `"scopes_supported": ["agent:read", "agent:write"]`.
  - `/mcp` (`/.well-known/oauth-protected-resource/mcp`): `"resource": "<base>/mcp"`, `"scopes_supported": ["agent:read", "agent:write"]`.
  - `/mcp/docs`: `"resource": "<base>/mcp/docs"`, `"scopes_supported": ["docs:read", "docs:write"]`.
  - `/mcp/admin`: `"resource": "<base>/mcp/admin"`, `"scopes_supported": ["admin:read", "admin:write", "admin:destructive"]`.
  - Scoped suffixes `/w/{workspace_slug}` and `/w/{workspace_slug}/p/{project_key}` are preserved identically across both `protected_resource_metadata_endpoint` (`resource`) and `401 WWW-Authenticate` (`resource_metadata`).
- **Standard MCP OAuth2 Client Compatibility:**
  - All RFC 9728 JSON keys (`resource`, `authorization_servers`, `scopes_supported`, `bearer_methods_supported: ["header"]`), CORS headers (`Access-Control-Allow-Origin: *`, `OPTIONS` `204`), `401` JSON body (`{"error": "unauthorized", "message": "Bearer authentication required"}`), and `WWW-Authenticate: Bearer realm="kanban-mcp", resource_metadata="..."` challenge formats remain 100% backwards-compatible for legitimate deployments configured via `KB_PUBLIC_ORIGIN`, `KB_TRUSTED_PROXIES` + `KB_ALLOWED_HOSTS`, or standalone local development (`localhost` / `127.0.0.1` / `[::1]`).
  - All 5 wire samples in `docs/qa/KAN-715/contract-sample.json` (`lines 1-150`) match live endpoint behavior 1:1.

---

## 4. Test Suite, Build Checks & Branch Coverage Verification

From `docs/qa/KAN-715/unit-test-results.txt` (`lines 1-580`) and `docs/qa/KAN-715/build-check.txt` (`lines 1-38`):
- **MCP Test Suite Execution:** **564 passed in 192.76s (`0` failures, `0` errors)** across all `mcp/tests/` suites.
  - `mcp/tests/test_sec_mcp_010.py` (**7 passed test functions**, `lines 132-703`):
    1. `test_case_1_configured_public_origin_and_local_dev_happy_path` (`lines 132-201`): Verifies `KB_PUBLIC_ORIGIN` ignores attacker `Host`/`X-Forwarded-Host` with `Cache-Control: public, max-age=3600`, `OPTIONS` `204` CORS preflight, `404` unknown surface (`no-store`), and local dev (`localhost:8000`, `127.0.0.1:8000`, `testserver`) `200` with `Cache-Control: no-store`.
    2. `test_case_2_host_and_xfh_reflection_blocked_across_untrusted_peers` (`lines 209-335`): Verifies `421 untrusted_host` on metadata and `resource_metadata` omission (`Bearer realm="kanban-mcp"`) on `401` challenges across `None`, `testclient`, unconfigured `127.0.0.1`, and external peers, plus rightmost `X-Forwarded-Host` selection and `_resolve_jwt_expected_origin` fallback.
    3. `test_case_3_environment_mode_and_allowlist_parity` (`lines 343-433`): Verifies `KB_TRUSTED_PROXIES` + `KB_ALLOWED_HOSTS` (including port-pinned `edge.corp.internal:8443` vs rejected `:9999` and ignored wildcard `*`) and fail-closed `KB_DEPLOYMENT_MODE=production` rejecting unconfigured `localhost:8000` with `421`.
    4. `test_case_3b_settings_and_deployment_mode_parity` (`lines 435-501`): Verifies `KanbanSettings(deployment_mode="standalone")` placeholder exclusion, custom `settings.public_origin` / `public_base_url`, and `is_production_mode` matrix.
    5. `test_case_4_boundary_limits_and_header_smuggling` (`lines 509-587`): Rejects 28 malformed authority vectors (CR/LF, NUL, DEL, `@` userinfo, `/`, `\`, `?`, `#`, `;`, `,`, port `0` / `65536`, IPv6 `%eth0` zone IDs, `>253`-byte DNS names) with `400`.
    6. `test_case_4b_multi_header_hop_limits_and_concurrency` (`lines 590-657`): Rejects multi-`Host` headers, missing `Host`, `>512`-byte `Host`, `X-Forwarded-Proto: javascript`, `>16` forwarded hops, empty `X-Forwarded-Host`, and CR/LF in `X-Forwarded-Host`.
    7. `test_case_4c_concurrent_host_isolation` (`lines 660-703`): Runs 20 concurrent mixed valid (`tenant.kanban.local` -> `200`) and hostile (`evil.attacker.com` -> `421`) requests proving zero cross-request state leakage.
  - Existing metadata & auth regressions: `mcp/tests/test_metadata.py` (`4 passed`), `mcp/tests/test_auth.py` (`13 passed`), `mcp/tests/agent/test_sec_mcp_003.py` (`5 passed`), `mcp/tests/agent/test_sec_mcp_008.py` (`4 passed`), and `mcp/tests/test_docs_kan18_coverage.py` (`4 passed`).
- **Static Analysis & Import Contracts (`docs/qa/KAN-715/build-check.txt`):**
  - `ruff check`: `All checks passed!`
  - `ruff format --check`: `4331 files already formatted`
  - `mypy`: `Success: no issues found in 1760 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken.`
- **Target Module Branch Coverage (`>=95%` Mandate Exceeded on Both Modules, `unit-test-results.txt:575-580`):**
  - `mcp/auth.py`: **98%** (`460` stmts, `4` miss, `150` branches, `6` partial)
  - `mcp/metadata.py`: **99%** (`339` stmts, `2` miss, `160` branches, `3` partial)
  - **TOTAL:** **99%** (`799` stmts, `6` miss, `310` branches, `9` partial)

---

## 5. Final Gate Decision

**APPROVED** - Commit `b1a47ba4353058dd306d928ba35fed1510ad6662` closes `SEC-MCP-010` (`CWE-644`) fail-closed across RFC 9728 Protected Resource Metadata, `401 WWW-Authenticate` Bearer challenges, and JWT expected-origin resolution, enforces `Cache-Control: no-store` on all non-static responses, preserves surface-scoped OAuth2 discovery compatibility across `/mcp/agent`, `/mcp/docs`, and `/mcp/admin`, and achieves `98%` (`mcp/auth.py`) and `99%` (`mcp/metadata.py`) branch coverage.
