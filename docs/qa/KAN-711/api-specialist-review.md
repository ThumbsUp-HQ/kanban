# API Specialist Gate Review: KAN-711 (SEC-PERIM-009 / CWE-348)

- **Ticket:** `KAN-711` (`[SEC-PERIM-009][MEDIUM] Client IP Spoofing via Multi-Header X-Forwarded-For, Unstripped X-Real-IP Fallback, and Divergent Resolvers`)
- **Vulnerability Class:** `CWE-348` (Use of Less Trusted Source)
- **Evaluated Commit:** `74f8b3dc15fdddfab51184ef031ac7ac957545a4` on `main` (builder commit `585aa5c6d7a7a5235632a49a3ed5f94d7ad7564f`)
- **Modules Under Review:** `kanban/security/client_ip.py`, `kanban/security/headers.py`
- **Specialist Role:** `backend-architect` (API & Perimeter Security Architecture Gate)
- **Verdict:** `APPROVED`

---

## 1. Executive Summary

Commit `74f8b3dc15fdddfab51184ef031ac7ac957545a4` completely and fail-closed remediates `SEC-PERIM-009` (`CWE-348`) across the platform's ASGI perimeter, rate-limiting key derivation, and `CredentialBoundary` CIDR enforcement. Previously, `kanban/security/client_ip.py` and `kanban/security/headers.py` maintained two divergent `resolve_client_ip` implementations that: (1) inspected only the first `b"x-forwarded-for"` header tuple in `scope["headers"]` (allowing an attacker-prepended `X-Forwarded-For` header to override a proxy-appended second `X-Forwarded-For` header), (2) fell back to trusting unstripped `X-Real-IP` headers in `headers.py`, (3) defaulted missing or empty `scope["client"]` values to `127.0.0.1` (failing open into trusted loopback proxy traversal and loopback CIDR allowlists), and (4) evaluated `KB_TRUSTED_PROXIES` vs `KANBAN_TRUSTED_PROXIES` in conflicting precedence orders.

All four defects are eliminated cleanly. `kanban/security/client_ip.py` is now the single canonical `resolve_client_ip` implementation (`100%` statement and branch coverage across `110` statements and `52` branches), directly re-exported by `kanban/security/headers.py` (`95%` coverage, with 100% of `KAN-634` / `SEC-PUBSHR-008` public share header logic preserved intact), and verified across `84` passing security and contract tests (`20.32s`).

---

## 2. Forensic Security & Architecture Audit

### 2.1 Fail-Closed Closure of `SEC-PERIM-009` (`CWE-348`)

1. **Single Canonical `resolve_client_ip()` & Unified Env Precedence (`kanban/security/client_ip.py:25-40, 166-196`, `kanban/security/headers.py:21-45, 259-261`):**
   - Duplicate IP resolution helpers in `kanban/security/headers.py` were removed (`docs/qa/KAN-711/git-diff.patch:193-368`) and replaced with direct re-exports from `kanban.security.client_ip` (`headers.resolve_client_ip is client_ip.resolve_client_ip`, verified at `kanban/tests/security/test_sec_perim_009.py:239`).
   - `_get_raw_trusted_proxies` (`kanban/security/client_ip.py:25-40`) enforces canonical `KB_TRUSTED_PROXIES` > `KANBAN_TRUSTED_PROXIES` > `get_settings().trusted_proxies` precedence (treating whitespace-only `KB_TRUSTED_PROXIES` as unset and catching `(RuntimeError, ValueError)` fail-closed to `""`), while `kanban/security/headers.py:259-261` delegates directly via `_client_ip_get_raw_trusted_proxies(settings_loader=get_settings)`.

2. **RFC 9110 Multi-Header `X-Forwarded-For` Wire-Order Joining (`kanban/security/client_ip.py:115-164`):**
   - `_extract_xff_header` (`kanban/security/client_ip.py:115-137`) unwraps `Headers.raw` when present, iterates over **every** header tuple in `scope["headers"]` in wire order matching `key_bytes.lower() == b"x-forwarded-for"`, fails closed to `None` (direct peer fallback) if any `X-Forwarded-For` tuple contains invalid UTF-8 bytes (`lines 126-129`), and joins all non-empty header values with `","` (`line 136`) per RFC 9110 Section 5.3.
   - `_resolve_from_xff` (`kanban/security/client_ip.py:139-164`) walks the combined comma-separated list right-to-left (`reversed(entries)`), normalizing IPv4-mapped IPv6 addresses, falling back immediately to `direct_ip` on any malformed token encountered during traversal, and returning the first untrusted hop. An attacker-supplied early `X-Forwarded-For: 1.2.3.4` (or `X-Forwarded-For: not-an-ip`) header ahead of a proxy-appended `X-Forwarded-For: 198.51.100.77` can no longer spoof the resolved client IP (`kanban/tests/security/test_sec_perim_009.py:114-161`).

3. **Removal of Untrusted `X-Real-IP` Fallback (`kanban/security/client_ip.py:166-196`, `docs/qa/KAN-711/git-diff.patch:312-365`):**
   - `_resolve_from_real_ip` and all `b"x-real-ip"` fallback lookups were deleted. When `X-Forwarded-For` is absent, empty, non-UTF-8, or malformed, `resolve_client_ip` returns `_format_ip(peer)` directly and never trusts `X-Real-IP` (`kanban/tests/security/test_sec_perim_009.py:163-207`).

4. **Fail-Closed `"unknown"` on Missing or Empty `scope["client"]` (`kanban/security/client_ip.py:22, 91-113, 183-185`):**
   - `_extract_direct_peer` (`kanban/security/client_ip.py:91-113`) rejects missing `client`, `None`, empty tuples `()`, `(None, port)`, empty/whitespace hosts `("", port)` / `("   ", port)`, and bare `str`/`bytes` values (`not isinstance(client_info, (str, bytes))`), returning `_UNKNOWN_CLIENT_IP = "unknown"` instead of `127.0.0.1`.
   - `resolve_client_ip` (`kanban/security/client_ip.py:183-185`) immediately returns `"unknown"` when `isinstance(peer, str)`, never consulting `X-Forwarded-For` even if `KB_TRUSTED_PROXIES` includes `127.0.0.1/32` or `0.0.0.0/0`.
   - Downstream consumer verification: `CredentialBoundary.allows_ip("unknown")` (`kanban/security/boundary.py:169-181`) fails closed to `False` (`403 CIDR_NOT_ALLOWED`, verified at `kanban/tests/security/test_sec_perim_009.py:228-235`), while `rate_limited` (`kanban/security/ratelimit/decorator.py:204-205`) hashes `"unknown"` cleanly into an HMAC-derived rate-limit bucket.
   - `_format_ip` (`kanban/security/client_ip.py:84-85`) also strips IPv6 `%scope_id` zone identifiers (`IPv6Address(int(ip))`) before computing `/64` prefixes, preventing `AddressValueError` on link-local IPv6 peers (`fe80::1%eth0`).

5. **100% Preservation of `KAN-634` (`SEC-PUBSHR-008`) Public Share Security Headers (`kanban/security/headers.py:174-188, 273-324, 345-377, 385-433, 475-519`):**
   - Verified directly in `kanban/security/headers.py` that `_PUBLIC_SHARE_PREFIX`, `_PUBLIC_SHARE_CACHE_CONTROL` (`no-store, max-age=0`), `_PUBLIC_SHARE_ROBOTS_TAG` (`noindex, nofollow, noarchive`), `_is_public_share_path`, `_check_standalone_cleartext(..., is_public_share=...)`, `_inject_security_headers(..., is_public_share=...)`, and unhandled exception fallback `_send_internal_error_problem(..., is_public_share=True)` remain 100% intact and pass all `8` `test_sec_pubshr_008.py` regression tests.

---

## 3. Wire Contract Stability & Non-Regression Audit

Verified against `kanban/security/client_ip.py`, `kanban/security/headers.py`, `docs/qa/KAN-711/contract-sample.json:1-73`, and `kanban/tests/security/test_sec_perim_009.py`:

1. **Module Export Compatibility (`PASS`):** `kanban/security/headers.py:__all__` (`lines 34-45`) re-exports `resolve_client_ip` and all helper symbols (`_extract_direct_peer`, `_format_ip`, `_get_raw_trusted_proxies`, `_is_trusted`, `_parse_trusted_networks`, `_resolve_from_xff`), maintaining 100% import compatibility across all middleware, route, and test callers.
2. **Proxied & Direct Caller Non-Regression (`PASS`):** Direct IPv4 peers, direct IPv6 peers (`/64` prefix bucketing), IPv4-mapped IPv6 peers (`::ffff:x.x.x.x` -> IPv4), Unix domain socket identifiers (`unix:/run/app.sock`), Starlette `Request` wrappers, Starlette `Headers` containers, `httpx.ASGITransport` requests, single-hop trusted proxy XFF, and multi-hop trusted proxy XFF chains preserve exact output formatting.

---

## 4. Test Evidence & Coverage Verification

Verified directly from `kanban/tests/security/test_sec_perim_009.py` (`454` lines) and `docs/qa/KAN-711/unit-test-results.txt` (`104` lines):

- **Execution Result:** `84 passed in 20.32s` (`PYTEST_EXIT=0`, `0` failures, `0` errors, `0` skipped):
  - `kanban/tests/security/test_sec_perim_009.py`: `8 passed` (covering direct/single-hop/multi-hop/IPv6/Request-wrapper happy paths, multi-header `X-Forwarded-For` wire-order joining, malformed XFF right-to-left fallback, `X-Real-IP` rejection across absent/empty/malformed/non-UTF-8 XFF, missing/empty `scope["client"]` fail-closed `"unknown"` + `CredentialBoundary.allows_ip` denial, canonical resolver identity `headers.resolve_client_ip is client_ip.resolve_client_ip`, `KB_TRUSTED_PROXIES` > `KANBAN_TRUSTED_PROXIES` > `Settings` precedence, `ASGITransport` vs raw ASGI scope parity, link-local `%eth0` IPv6 formatting, 50-hop XFF chains, and a 60-task concurrent `asyncio.gather` burst)
  - `kanban/tests/contracts/test_storage_and_url_contracts.py`: `11 passed`
  - `kanban/tests/security/test_client_ip.py`: `10 passed`
  - `kanban/tests/security/test_headers.py`: `29 passed`
  - `kanban/tests/security/test_caddy_and_trusted_proxies.py`: `18 passed`
  - `kanban/tests/api/test_sec_pubshr_008.py`: `8 passed` (`KAN-634` public share header non-regression)
- **Module Coverage:**
  - `kanban/security/client_ip.py`: **`100%`** (`110` statements, `0` missed, `52` branches, `0` partial)
  - `kanban/security/headers.py`: **`95%`** (`228` statements, `9` missed, `86` branches, `4` partial)
  - **Total:** **`96%`** (`338` statements, `9` missed, `138` branches, `4` partial), exceeding the mandatory `>=95%` coverage threshold on every touched module.

---

## 5. Gate Decision

- **Status:** `APPROVED`
- **Blocking Findings:** None (`0` open issues).
- **Sign-Off:** Commit `74f8b3dc15fdddfab51184ef031ac7ac957545a4` closes `SEC-PERIM-009` (`CWE-348`) fail-closed with `100%` coverage on `kanban/security/client_ip.py`, `95%` coverage on `kanban/security/headers.py`, full `KAN-634` non-regression, and 100% wire-contract stability.
