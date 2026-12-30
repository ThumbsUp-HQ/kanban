# KAN-962 Forensic QA Evidence Packet

**Ticket:** KAN-962 (`[SEC-AUTH-002] Enforce Proxy-Aware Client IP and Fail-Closed Atomic Rate Limits Across LDAP and OAuth`)
**Branch:** `feat/KAN-962`
**Environment & Safety:** All tests executed locally against hermetic `FakeValkey` doubles and isolated PostgreSQL worker DB (`KB_TEST_DB_PREFIX=kanban_test_kan962` with `FORCE ROW LEVEL SECURITY`). Zero destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`.

## Turn-1 Primary Source Files

Summed targeted line count: **388 lines** (strictly `<= 400` lines; zero `git-diff.patch` in Turn-1).

- `docs/qa/KAN-962/unit-test-results.txt` (`L1-L19`, 19 lines) - verbatim pytest `-W error` run (`183 + 123 = 306 passed`, 0 failures, 0 warnings, all 7 target modules `>= 95%`, `TOTAL 97%` coverage)
- `docs/qa/KAN-962/build-check.txt` (`L1-L27`, 27 lines) - verbatim `ruff check .`, `ruff format --check .`, `mypy` (1931 files), `lint-imports` (2 kept, 0 broken), `check_no_dashes --all`
- `kanban/security/client_ip.py` (`L63-L86`, 24 lines) - rejects wildcard `*` entries and `/0` CIDRs (`0.0.0.0/0`, `::/0`) in `_parse_trusted_networks` while keeping `resolve_client_ip` backward-compatible for `mcp/`
- `kanban/security/ratelimit/base.py` (`L145-L178`, 34 lines) - defines `OAUTH_REGISTER_IP`, `OAUTH_DEVICE_AUTHORIZE_IP`, `OAUTH_DEVICE_VERIFY_IP`, `OAUTH_TOKEN_IP`, and `OAUTH_REVOKE_IP` with `fail_mode="closed"`
- `kanban/security/ratelimit/valkey.py` (`L425-L465`, 41 lines) - validates `len(res) >= 3`, wraps backend errors in `ValkeyClientError` under `fail_mode="closed"`, and validates integer tuple decoding
- `kanban/auth/ldap/router.py` (`L142-L202`, 61 lines) - `_normalize_ldap_username` (single post-NFKC surrogate/control check + strip + casefold) and `_enforce_ldap_rate_limit` (`retry_s = max(1, ...)`)
- `kanban/auth/ldap/router.py` (`L218-L250`, 33 lines) - `_handle_ldap_login` fail-closed on missing `app.state.rate_limiter`, `resolve_client_ip`, and `CRYP-03` HMAC keying
- `kanban/oauth/device.py` (`L79-L120`, 42 lines) - `enforce_device_rate_limit` atomic fail-closed helper (replaces removed `_failed_attempts` unbounded dict)
- `kanban/oauth/device.py` (`L895-L905`, 11 lines) - removal of `clear_failed_attempts(rate_limit_key)` so valid device code lookup/submission never resets the IP bucket
- `kanban/oauth/server.py` (`L623-L668`, 46 lines) - `enforce_oauth_rate_limit` atomic fail-closed helper (replaces removed `RegistrationRateLimiter._history` dict)
- `kanban/api/v1/oauth.py` (`L570-L590`, 21 lines) - `_resolve_oauth_client_ip(request, *, bucket_ipv6=True)` supporting `/64` rate-limit bucketing and exact IPv6 host resolution
- `kanban/api/v1/oauth.py` (`L2100-L2128`, 29 lines) - workload identity CIDR enforcement using `bucket_ipv6=False` without `.split("/")[0]`

## Definition of Done Traceability

1. **Proxy-aware client IP & wildcard/`/0` rejection:**
   - `kanban/security/client_ip.py` rejects `*`, partial wildcards, `0.0.0.0/0`, `::/0`, and `/0` network objects; `resolve_client_ip(scope, trusted_proxies=..., bucket_ipv6=...)` signature remains backward-compatible for `mcp/` (`mcp/` untouched).
   - `kanban/oauth/server.py` (`_is_trusted_proxy_peer`, `L429-L458`) removes `if raw_proxies == "*": return True` and delegates to `_parse_trusted_networks` / `_is_trusted`.
   - `kanban/auth/ldap/router.py` and `kanban/api/v1/oauth.py` replace all raw `request.client.host` reads with `resolve_client_ip(request.scope, trusted_proxies=...)` across LDAP login, alias login, `/oauth/register`, `/oauth/device/authorize`, `/api/v1/oauth/device/info`, `/api/v1/oauth/device/activate`, `/oauth/token`, workload policy CIDR enforcement (`bucket_ipv6=False`), and `/oauth/revoke`.
2. **NFKC normalization & fail-closed rate limiting:**
   - `_normalize_ldap_username` runs `unicodedata.normalize("NFKC", raw_username)` and rejects UTF-16 lone surrogates (`400 INVALID_UTF8_SURROGATE`) and NUL/control chars (`400 VALIDATION_ERROR`) before `.strip().casefold()`.
   - `CRYP-03` HMAC keying (`ratelimit/key` subkey via `make_key(..., session_hmac_key=...)`) is preserved and verified across LDAP and all 5 OAuth policies.
   - Missing `app.state.rate_limiter`, backend error, or short/malformed Lua reply (`len(res) < 3`) fails closed with `503` under `fail_mode="closed"`, and `retry_after_seconds` clamps to `>= 1`.
3. **Atomic OAuth limiters & non-reset on valid device code:**
   - Removed `RegistrationRateLimiter._history` and device `_failed_attempts` unbounded dicts, plus `is_rate_limited`, `record_failed_attempt`, and `clear_failed_attempts` (keeping `reset_rate_limits()` as a no-op for `test_sec_auth_015.py` import compatibility).
   - Legacy sync `check_registration_rate_limit` fails closed with `503 OAuth2Error("temporarily_unavailable")`.
   - Removed `clear_failed_attempts(rate_limit_key)` in `activate_device_code` (`kanban/oauth/device.py:L900`).
4. **Tests & coverage (`-W error`, 0 failures, 0 warnings):**
   - Added `kanban/tests/auth/test_ldap_ratelimit.py` (incl. `Retry-After` clamp, `get_ldap_service`, `ldap_test_connection` error branches) and `kanban/tests/oauth/test_oauth_ratelimit.py` (incl. exact IPv6 `/128` allow and `/64` neighbor rejection for workload identity CIDR checks).
   - Updated 6 pre-KAN-962 test fixtures relying on removed in-memory dicts, missing `app.state.rate_limiter`, or implicit loopback trusted proxy fallback: `kanban/tests/auth/test_ldap_tls_and_bind.py`, `kanban/tests/oauth/test_oauth_unit.py`, `kanban/tests/oauth/test_oauth_coverage.py`, `kanban/tests/oauth/test_device_flow.py`, `kanban/tests/api/test_sec_auth_015.py` (incl. `sess_adm.info = {}`), and `kanban/tests/auth/test_workload_oidc_exchange.py` (`KB_TRUSTED_PROXIES="127.0.0.1/32"`).
   - Branch coverage across all 7 target modules: `client_ip.py` 100%, `ldap/router.py` 98%, `valkey.py` 98%, `api/v1/oauth.py` 97%, `oauth/device.py` 97%, `ratelimit/base.py` 96%, `oauth/server.py` 95%, `TOTAL` 97%.

## Additional Proof Artifacts

- `docs/qa/KAN-962/git-diff.patch` - full diff excluding `docs/qa`
- `docs/qa/KAN-962/ui-specialist-review.md` - `N/A - Non-UI Ticket`
- `kanban/tests/auth/test_ldap_ratelimit.py` - trusted proxy, spoofed XFF, `*`/`/0` rejection, NFKC equivalence, hostile Unicode, `CRYP-03` keying, missing/errored/short-Lua fail-closed, `Retry-After` clamp, router helper/error branches, concurrent async burst atomicity
- `kanban/tests/oauth/test_oauth_ratelimit.py` - all 6 OAuth routes fail-closed & `CRYP-03` keying, `_is_trusted_proxy_peer` wildcard rejection, no `_history`/`_failed_attempts`, valid device code non-reset, concurrent async burst atomicity, IPv6 `/128` workload CIDR check without `/64` stripping
