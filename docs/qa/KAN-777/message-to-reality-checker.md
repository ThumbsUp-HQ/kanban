## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/admin/workload_identities.py` | `L11-L17, L23-L31, L47-L83, L435-L453, L496-L502, L511-L518` | Primary Source |
| `kanban/auth/oidc/config.py` | `L5-L427, L445-L451, L489-L501, L508-L516` | Primary Source |
| `kanban/auth/oidc/discovery.py` | `L4-L76, L98-L559, L585-L608, L617-L676` | Primary Source |
| `kanban/auth/oidc/flow.py` | `L30-L799` | Primary Source |
| `kanban/tests/api/test_sec_auth_017.py` | `L1-L1038` | Test |
| `kanban/tests/auth/test_oidc_discovery.py` | `L4-L13, L339-L348` | Test |
| `kanban/tests/auth/test_workload_oidc_exchange.py` | `L485-L492` | Test |

---
# KAN-777 (SEC-AUTH-017) - Reality-Checker Verification Packet

- **Ticket:** KAN-777 (`[SEC-AUTH-017][MEDIUM] SSRF in OIDC/Workload Discovery and JWKS Fetching via Unvalidated Discovered Endpoints and Permissive URL Filter`, `CWE-918`)
- **Branch:** `fix/KAN-777-sec`
- **Target Modules:**
  - `kanban/auth/oidc/config.py` (`97%` branch+statement coverage)
  - `kanban/auth/oidc/discovery.py` (`97%` branch+statement coverage)
  - `kanban/auth/oidc/flow.py` (threaded pinned transport, DNS resolver, and `allowed_private_cidrs`)
  - `kanban/api/v1/admin/workload_identities.py` (`97%` branch+statement coverage)

## Turn-1 Verification Map

1. **Hardened OIDC Egress Validator & Admin LAN IdP CIDR Allowlist** - [config.py](kanban/auth/oidc/config.py):
   - `parse_allowed_oidc_cidrs` (`L93-118`) and `get_env_allowed_oidc_cidrs` (`L119-128`): parse comma/whitespace-separated or JSON array CIDRs from `KB_OIDC_ALLOWED_CIDRS` / `KB_OIDC_ALLOWED_PRIVATE_CIDRS` and `OidcCardConfig.allowed_private_cidrs`.
   - `validate_oidc_ip` (`L180-241`): enforces `kanban.security.ssrf.is_public_global_ip`, unwraps IPv4-mapped IPv6 (`::ffff:...`) and NAT64 (`64:ff9b::/96`), permits private/CGNAT/ULA IPs strictly when matching explicit admin CIDRs, and unconditionally hard-blocks cloud metadata (`169.254.0.0/16`, `fe80::/10`, `fd00:ec2::254/128`), unspecified (`0.0.0.0/8`, `::/128`), and multicast/reserved ranges (`224.0.0.0/4`, `240.0.0.0/4`, `255.255.255.255/32`, `ff00::/8`).
   - `_validate_safe_url` (`L295-336`) and `resolve_and_validate_oidc_url` (`L338-426`): reject non-`https://`, embedded credentials, out-of-range ports, non-canonical decimal/octal/hex IPv4 literals, invalid DNS labels, loopback/private/metadata IPs, and DNS failures/timeouts (`SSRFBlockedError` `OIDC_SSRF_BLOCKED` 422), returning the single pinned IP.
   - `OidcCardConfig` (`L442-540`): adds `allowed_private_cidrs: list[str]` and validates `issuer`, `authorization_endpoint`, `token_endpoint`, `userinfo_endpoint`, and `jwks_uri` against it.

2. **Discovery & JWKS Endpoint Validation + IP Pinning** - [discovery.py](kanban/auth/oidc/discovery.py):
   - `_perform_pinned_get` (`L365-434`), `_fetch_via_pinned_transport` (`L260-324`), and `_stream_get_via_client` (`L325-364`): resolve DNS once, pin connecting IP via `PinnedConnectionTransport` (preserving TLS `sni_hostname` and `Host` header), enforce `MAX_DISCOVERY_BYTES` / `MAX_JWKS_BYTES` streaming size caps, and reject redirects (`ERR_REDIRECT_REFUSED`). Preserves injected mock `httpx.AsyncClient` in unit tests while still running URL + DNS/IP validation.
   - `_validate_discovered_endpoint` (`L436-460`) and `fetch_discovery` (`L462-562`): validate every discovered endpoint (`authorization_endpoint`, `token_endpoint`, `jwks_uri`, and optional `userinfo_endpoint`, `end_session_endpoint`, `revocation_endpoint`) for `https://` scheme and safe resolved IP before returning `OidcDiscoveryDoc`.
   - `JwksCache` (`L571-700`): threads `allowed_cidrs`, `resolver`, and `pinned_transport` through `get_keyset` -> `_fetch_jwks`, pinning the validated IP on outbound JWKS fetch.

3. **OIDC Flow Pinning & Admin Workload Identity DNS Gate** - [flow.py](kanban/auth/oidc/flow.py) & [workload_identities.py](kanban/api/v1/admin/workload_identities.py):
   - `OidcFlow` (`L176-986`): threads `dns_resolver`, `pinned_transport`, and `config.allowed_private_cidrs` to `fetch_discovery`, `JwksCache.get_keyset`, token exchange, and userinfo fetches.
   - `_validate_https_issuer` (`L49-56`) and `_validate_issuer_dns` (`L58-78`) in `workload_identities.py`: validate literal URLs in `WorkloadPolicyCreateRequest` / `WorkloadPolicyUpdateRequest` and resolve DNS asynchronously in `create_workload_policy` (`L433-469`) and `update_workload_policy` (`L493-535`) before DB persistence, returning deterministic RFC 7807 `422 INVALID_OIDC_ISSUER` on SSRF, timeout, or DNS error.

4. **Test Coverage & Static Gates**:
   - New 4-category suite: [test_sec_auth_017.py](kanban/tests/api/test_sec_auth_017.py) (23 test cases, including positive non-regression, literal/DNS/rebinding SSRF, discovered endpoint tampering, admin LAN CIDR allowlist + hard blocks, streaming byte caps, redirect rejection, and `SAVEPOINT` `kanban_app` RLS isolation).
   - Full run in `unit-test-results.txt`: **98/98 passed** (`-W error`, `PYTEST_EXIT=0`), with **97%** branch+statement coverage across all 3 target modules (`workload_identities.py` 97%, `config.py` 97%, `discovery.py` 97%).
   - Static gates in `build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `scripts.check_no_dashes --all` all passed (`BUILD_CHECK_EXIT=0`).
   - API/contract evidence in `contract-sample.json` and patch/manifest integrity via `git-diff.patch` and `changed-files-manifest.txt`.
