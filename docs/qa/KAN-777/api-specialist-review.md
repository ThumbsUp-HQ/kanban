# API Specialist Gate Review: KAN-777 (`SEC-AUTH-017` / `CWE-918`)

- **Ticket:** `KAN-777` - `[SEC-AUTH-017][MEDIUM] SSRF in OIDC/Workload Discovery and JWKS Fetching via Unvalidated Discovered Endpoints and Permissive URL Filter` (`CWE-918`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Merged `main` Commit:** `aa8f9f7ee997588f330391941c5b604ba0d82157` (builder commit `6fdf7d4824fe17dd4a051afa4b925329b8049504`)
- **Verdict:** **APPROVED**

---

## 1. Scope & Artifacts Audited Directly From Disk

1. `kanban/auth/oidc/config.py` (`lines 1-540`)
2. `kanban/auth/oidc/discovery.py` (`lines 1-700`)
3. `kanban/auth/oidc/flow.py` (`lines 1-986`)
4. `kanban/api/v1/admin/workload_identities.py` (`lines 1-554`)
5. `kanban/auth/oidc/workload.py` (`lines 1-260`, downstream consumer check)
6. `kanban/security/ssrf.py` (`lines 1-330`, shared SSRF primitive check)
7. `kanban/tests/api/test_sec_auth_017.py` (`lines 1-1038`)
8. `docs/qa/KAN-777/git-diff.patch` (`lines 1-2555`)
9. `docs/qa/KAN-777/unit-test-results.txt` (`lines 1-120`)
10. `docs/qa/KAN-777/contract-sample.json` (`lines 1-109`)

---

## 2. Fail-Closed Security Verification (`SEC-AUTH-017` / `CWE-918`)

### 2.1 Hardened OIDC URL, IP, DNS & Admin LAN CIDR Policy (`kanban/auth/oidc/config.py`)
- **Unconditional Hard-Denied Networks (`kanban/auth/oidc/config.py:46-60, 93-116, 180-219`):**
  - `_HARD_DENIED_METADATA_NETS` (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254/128`), `_HARD_DENIED_UNSPECIFIED_NETS` (`0.0.0.0/8`, `::/128`), and `_HARD_DENIED_NONROUTABLE_NETS` (`224.0.0.0/4`, `240.0.0.0/4`, `255.255.255.255/32`, `ff00::/8`) are checked on both raw and unwrapped (`_unwrap_ip`, stripping IPv4-mapped `::ffff:0:0/96` and NAT64 `64:ff9b::/96`) addresses inside `validate_oidc_ip` (`lines 190-219`) **before** any CIDR allowlist check.
  - `parse_allowed_oidc_cidrs` (`lines 93-116`) rejects zero-prefix CIDRs (`0.0.0.0/0`, `::/0`, `lines 108-110`) and any CIDR overlapping `_HARD_DENIED_METADATA_NETS` or `_HARD_DENIED_UNSPECIFIED_NETS` (`lines 111-114`), making cloud IMDS and unspecified ranges impossible to allowlist via either environment variables (`KB_OIDC_ALLOWED_PRIVATE_CIDRS` / `KB_OIDC_ALLOWED_CIDRS`, `lines 32-37, 119-126`) or per-card `OidcCardConfig.allowed_private_cidrs` (`lines 448, 492-497`).
- **Default-Deny Private, Loopback, CGNAT, ULA, IPv4-Mapped & NAT64 Ranges (`kanban/auth/oidc/config.py:220-239`):**
  - `validate_oidc_ip` blocks loopback (`127.0.0.0/8`, `::1/128`) unless `!is_mapped_or_nat64` and explicitly allowlisted via `KANBAN_AUTH_EGRESS_ALLOW_PRIVATE=true` or an explicit subnet of `_LOOPBACK_NETS` (`_is_loopback_allowlisted`, `lines 137-155, 226-230`).
  - Non-public addresses (RFC 1918 `10/8`, `172.16/12`, `192.168/16`, CGNAT `100.64/10`, IPv6 ULA `fc00::/7`, benchmarking/documentation ranges) fail `is_public_global_ip(raw_ip)` (`line 232`) and are rejected with `ValueError` (`lines 238-239`) unless `!is_mapped_or_nat64` and matching an explicit admin-configured CIDR of the same IP family (`_is_ip_in_cidrs`, `lines 129-134, 235-236`). Thus `[::ffff:192.168.50.10]` and `[64:ff9b::a9fe:a9fe]` remain blocked even when `192.168.50.10/32` is allowlisted.
- **Strict URL & Non-Canonical IP Parsing (`kanban/auth/oidc/config.py:251-336`):**
  - `_parse_https_split_url` (`lines 263-293`) enforces `https://` (`lines 280-282`), forbids ASCII control/whitespace/DEL characters (`lines 269-271`), forbids embedded `username`/`password` userinfo (`lines 284-286`), and bounds ports to `1..65535` (`lines 288-290`).
  - `_validate_safe_url` (`lines 295-336`) blocks `localhost` / `localhost.localdomain` (normalizing trailing dots at `line 313`) unless loopback is allowlisted (`lines 315-319`), validates canonical IP literals via `validate_oidc_ip` (`lines 321-324`), rejects decimal/octal/hex/shorthand `inet_aton` IPv4 hostnames (`2130706433`, `0x7f000001`, `0177.0.0.1`) via `_reject_non_canonical_ip_hostname` (`lines 251-260, 326`), and enforces RFC-compliant DNS label syntax and 253-char max hostname length (`lines 328-334`).
- **All-Record Async DNS Resolution & IP Selection (`kanban/auth/oidc/config.py:338-423`):**
  - `resolve_and_validate_oidc_url` resolves hostnames once with a `2.0s` timeout (`lines 376-401`), fails closed (`SSRFBlockedError`, `code="OIDC_SSRF_BLOCKED"`, `status=422`) on timeout, resolver failure, or zero DNS records (`lines 384-406`), validates **every** returned DNS record through `validate_oidc_ip` (`lines 408-420`, blocking mixed `[public, private/IMDS]` DNS rebinding responses), and returns `(cleaned, validated_records[0])` for socket pinning (`line 422`).

### 2.2 DNS-Pinned Transport & Discovered Endpoint Validation (`kanban/auth/oidc/discovery.py` & `flow.py`)
- **Direct IP-Pinned TLS Connection (`kanban/auth/oidc/discovery.py:110-434`):**
  - In production (`client is None`), `_perform_pinned_get` (`lines 365-434`) resolves and validates the target URL via `resolve_and_validate_oidc_url` (`lines 380-389`) and executes HTTP/1.1 `GET` directly over `PinnedConnectionTransport` / `DefaultPinnedConnectionTransport` (`_fetch_via_pinned_transport`, `lines 260-323, 409-420`).
  - `DefaultPinnedConnectionTransport.open_connection` (`kanban/security/ssrf.py:274-298`) opens the TCP socket strictly to `host=str(pinned_ip)` while enforcing `TLSv1_2+`, `CERT_REQUIRED`, `check_hostname=True`, and TLS SNI `server_hostname=orig_host` - eliminating any second OS DNS lookup (TOCTOU DNS rebinding closed).
  - Refuses all HTTP `300..399` redirects (`ERR_REDIRECT_REFUSED`, `lines 238-239, 345-348`), enforces header flood caps (`_MAX_HEADER_COUNT = 128`, `_MAX_HEADER_BYTES = 65536`, `lines 248-252`), and enforces streaming `MAX_DISCOVERY_BYTES = 262144` (256 KiB) caps across `Content-Length`, `Transfer-Encoding: chunked`, and EOF-delimited streams (`_read_pinned_http_body` & `_read_chunked_bounded`, `lines 139-212`).
  - When an `httpx.AsyncClient` is injected, `_build_pinned_request` (`lines 110-136, 393`) rewrites the URL netloc to the validated `pinned_ip` literal while preserving `Host: <orig_host>` and `extensions={"sni_hostname": orig_host}`.
- **Validation of All Discovered Endpoints (`kanban/auth/oidc/discovery.py:48-52, 436-560`):**
  - `fetch_discovery` enforces byte-for-byte `issuer` equality (`lines 503-508`), then validates every required discovered endpoint (`authorization_endpoint`, `token_endpoint`, `jwks_uri`, `lines 518-538`) and every optional discovered endpoint when present (`userinfo_endpoint`, `end_session_endpoint`, `revocation_endpoint`, `lines 48-52, 540-550`) through `_validate_discovered_endpoint` -> `resolve_and_validate_oidc_url` (`lines 436-459`), raising `OidcError(ERR_SSRF_BLOCKED, ...)` on any scheme, IP, CIDR, or DNS violation.
- **JWKS Fetch Pinning (`kanban/auth/oidc/discovery.py:588-700`):**
  - `JwksCache.get_keyset` validates `jwks_uri` upfront via `_validate_safe_url` (`lines 601-604`) before cache lookup and fetches via `_perform_pinned_get` (`lines 647-657`) with `allowed_cidrs`, `resolver`, and `pinned_transport`, automatically protecting both `OidcFlow` and Workload Identity JWT validation (`kanban/auth/oidc/workload.py:111-119`).
- **Token Exchange & Userinfo Pinning (`kanban/auth/oidc/flow.py:180-208, 345-351, 547-553, 605-643, 701-708, 756-798`):**
  - `OidcFlow` threads `allowed_cidrs=config.allowed_private_cidrs`, `resolver=self._dns_resolver`, and `pinned_transport=self._pinned_transport` through `fetch_discovery` (`lines 345-351, 547-553`) and `JwksCache.get_keyset` (`lines 701-708`).
  - Both `token_endpoint` (`POST`, `lines 605-643`) and OAuth2 `userinfo_endpoint` (`GET`, `lines 756-798`) run `resolve_and_validate_oidc_url`, rewrite the request to `token_pinned_ip` / `userinfo_pinned_ip` with `_build_pinned_request` (`Host` + `sni_hostname`), and instantiate default `httpx.AsyncClient(follow_redirects=False, trust_env=False)` (`lines 641, 794-796`) so proxy environment variables and HTTP redirects cannot hijack outbound token/userinfo traffic.

### 2.3 Workload Identity Admin API SSRF Guard (`kanban/api/v1/admin/workload_identities.py`)
- **AAL2 Protection Preserved:** Router-level `dependencies=[Depends(require_admin_aal2), Depends(require_workspace_or_server_admin_aal2)]` (`lines 36-43`) remains intact.
- **Synchronous Schema + Asynchronous DNS Validation (`lines 49-78, 215-219, 301-305, 441, 511-512`):**
  - `_validate_https_issuer` (`lines 49-55`) delegates to `_validate_safe_url(v, "issuer")` inside both `WorkloadPolicyCreateRequest` (`lines 215-219`) and `WorkloadPolicyUpdateRequest` (`lines 301-305`), rejecting non-HTTPS URLs, credentials, non-canonical IPs, `localhost`, and private/loopback/metadata/unspecified literal IPs at Pydantic validation time with HTTP `422`.
  - `_validate_issuer_dns` (`lines 58-77`) executes `resolve_and_validate_oidc_url(issuer, field_name="issuer", resolver=dns_resolver)` on both `create_workload_policy` (`POST /api/v1/admin/workload-identities`, `line 441`) and `update_workload_policy` (`PATCH /api/v1/admin/workload-identities/{policy_id}`, `lines 511-512`), translating any `ValueError`, `SSRFBlockedError`, or `ProblemException` (including DNS rebinding, private/IMDS A/AAAA records, empty DNS responses, or DNS timeouts) into deterministic RFC 7807 HTTP `422` `ProblemException(code="INVALID_OIDC_ISSUER", status=422, title="Invalid OIDC Issuer", detail=str(detail))` before any database mutation occurs.

---

## 3. Wire Contract Stability & Non-Regression Assessment

- **Admin Workload Identity Endpoints (`/api/v1/admin/workload-identities`):**
  - Request schemas (`WorkloadPolicyCreateRequest`, `WorkloadPolicyUpdateRequest`) and response schema (`WorkloadPolicyResponse`, `lines 332-355`) retain 100% field, status-code (`201 Created`, `200 OK`, `204 No Content`, `403`, `404`, `422`), and workspace/RLS isolation parity for valid public `https://` OIDC issuers.
  - SSRF-blocked or DNS-unresolvable issuers deterministically return RFC 7807 `application/problem+json` with `status: 422` and `code: "INVALID_OIDC_ISSUER"` (never leaking uncaught `500` errors or internal socket payloads).
- **OIDC / OAuth2 Auth Card Schema (`OidcCardConfig`):**
  - Adds optional `allowed_private_cidrs: list[str] = Field(default_factory=list)` (`kanban/auth/oidc/config.py:448`) without breaking any existing `OIDC` or `OAUTH2` card configuration, UI alias normalization (`issuer_url`, `token_auth_method`), or `SECRET_IN_PUBLIC_CONFIG` rejection (`lines 465-490`).
  - `fetch_discovery`, `JwksCache.get_keyset`, and `OidcFlow` add keyword-only optional `allowed_cidrs`, `resolver` / `dns_resolver`, and `pinned_transport` parameters with backwards-compatible defaults (`None`).
- **Non-Blocking QA Artifact Note:** `docs/qa/KAN-777/contract-sample.json` (`lines 22, 95-98`) summarizes illustrative limits (`1048576` / `524288`) and sample key `"enabled": true`, whereas the live runtime enforces the even stricter `MAX_DISCOVERY_BYTES = 262144` (256 KiB) cap across both discovery and JWKS (`kanban/auth/oidc/discovery.py:35`) and preserves the unchanged `"is_enabled"` wire field on `WorkloadPolicyResponse` (`kanban/api/v1/admin/workload_identities.py:351`). Live API wire contracts are 100% non-regressed.

---

## 4. Test Suite & Branch Coverage Verification

From `docs/qa/KAN-777/unit-test-results.txt` (`lines 1-120`):
- **Execution Result:** **98 passed in 50.94s (`PYTEST_EXIT=0`, 0 failures, `-W error` zero warnings)**.
  - `kanban/tests/api/test_sec_auth_017.py` (**23 passed test items across 11 test functions**, `lines 12-34`):
    1. `test_sec_auth_017_happy_path_discovery_jwks_and_workload_crud` (`lines 212-291`): Verifies chunked + `Content-Length` HTTP/1.1 responses over `PinnedConnectionTransport` (confirming `ip == "93.184.216.34"`, `port == 443`, `server_hostname == "idp.example.com"`) and Workload Identity `POST` (`201`) / `PATCH` (`200`) CRUD.
    2. `test_sec_auth_017_happy_path_oidc_flow_pins_endpoints` (`lines 294-326`): Verifies `OidcFlow` rewrites URLs to the pinned IP (`https://93.184.216.34/...`) while preserving `sni_hostname == "idp.example.com"`.
    3. `test_sec_auth_017_workload_policy_blocks_ssrf_literal_and_scheme_urls` (`lines 334-379`): Verifies `422` rejection across 24 malicious issuers (IMDSv4/v6, loopback, RFC 1918, CGNAT, IPv4-mapped, NAT64, ULA, `0.0.0.0`, `[::]`, multicast, `localhost`, `http://`, embedded credentials, decimal/hex/octal IPv4).
    4. `test_sec_auth_017_workload_policy_blocks_dns_ssrf_and_rebinding` (`lines 382-437`): Verifies `POST` and `PATCH` return `422 INVALID_OIDC_ISSUER` and persist zero rows across 13 blocked/mixed/empty DNS resolution sets.
    5. `test_sec_auth_017_workload_policy_dns_timeout_and_failure_return_422` (`lines 440-471`): Verifies DNS `TimeoutError` and `RuntimeError("NXDOMAIN")` return deterministic `422 INVALID_OIDC_ISSUER`.
    6. `test_sec_auth_017_discovery_rejects_malicious_discovered_endpoints[...]` (`lines 474-517`, 13 parametrized items): Verifies `ERR_SSRF_BLOCKED` across malicious `jwks_uri`, `token_endpoint`, `authorization_endpoint`, `userinfo_endpoint`, `end_session_endpoint`, and `revocation_endpoint` entries.
    7. `test_sec_auth_017_jwks_blocks_ssrf_and_dns_rebinding_toctou` (`lines 520-559`): Proves `JwksCache.get_keyset` blocks literal IMDS, blocks mixed `[public, loopback]` DNS, and connects strictly once to the pinned IP even if DNS flips to `169.254.169.254` immediately afterward.
    8. `test_sec_auth_017_admin_lan_cidr_allowlist_and_hard_blocks` (`lines 567-640`): Verifies `KB_OIDC_ALLOWED_CIDRS` and per-card `allowed_private_cidrs` permit only the configured LAN IdP IP while still blocking other RFC 1918 subnets, `[::ffff:192.168.50.10]`, `169.254.169.254`, `fe80::1`, `0.0.0.0`, `[::]`, `127.0.0.1`, and `0.0.0.0/0`.
    9. `test_sec_auth_017_streaming_size_bounds_and_redirect_rejection` (`lines 648-735`): Verifies `MAX_DISCOVERY_BYTES` streaming enforcement (both `Content-Length` and chunked), `302` `ERR_REDIRECT_REFUSED`, and malformed HTTP response handling.
    10. `test_sec_auth_017_savepoint_rollback_rls_isolation` (`lines 738-748`): Verifies `SET LOCAL ROLE kanban_app` SAVEPOINT isolation.
    11. `test_sec_auth_017_workload_boundaries_and_pinned_transport_edge_branches` (`lines 751-1038`): Exercises cross-workspace `403 CREDENTIAL_SCOPE_VIOLATION` / `403 INSUFFICIENT_CAPABILITY`, schema bounds, JSON CIDR parsing, and chunked/header parser edge cases.
  - **Regression Suites (`75 passed`):** `test_oidc_discovery.py` (`17 passed`), `test_oidc_flow.py` (`23 passed`), `test_workload_oidc_exchange.py` (`7 passed`), `test_sec_auth_006.py` (`4 passed`), `test_sec_auth_011.py` (`4 passed`), `test_auth_cards_admin_api.py` (`8 passed`), and `test_auth_cards_handshake_unit.py` (`12 passed`).
- **Target Module Branch Coverage (`>=95%` Mandate Met Across All 3 Modules, `lines 113-119`):**
  - `kanban/api/v1/admin/workload_identities.py`: **97%** (`280` stmts, `6` miss, `46` branches, `3` partial)
  - `kanban/auth/oidc/config.py`: **97%** (`279` stmts, `6` miss, `106` branches, `4` partial)
  - `kanban/auth/oidc/discovery.py`: **97%** (`330` stmts, `5` miss, `96` branches, `6` partial)
  - **TOTAL:** **97%** (`889` stmts, `17` miss, `248` branches, `13` partial)

---

## 5. Final Gate Decision

**APPROVED** - Commit `aa8f9f7ee997588f330391941c5b604ba0d82157` closes `SEC-AUTH-017` (`CWE-918`) fail-closed with DNS-pinned TLS connections (`PinnedConnectionTransport` and IP-pinned SNI requests), full validation of all discovered OIDC endpoints, default-deny private/loopback/CGNAT/ULA/mapped/NAT64 filtering with unconditional IMDS and unspecified IP hard-blocks, deterministic `422 INVALID_OIDC_ISSUER` enforcement on Workload Identity policy create/update, `97%` branch coverage across all three target modules, and 100% wire contract stability.
