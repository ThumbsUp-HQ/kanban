# KAN-962 Forensic QA Evidence Packet

**Ticket:** KAN-962 (`[SEC-AUTH-002] Enforce Proxy-Aware Client IP and Fail-Closed Atomic Rate Limits Across LDAP and OAuth`)
**Branch:** `fix/KAN-962-r2` (proof-packet remediation on top of `main` `192a7b78f`)
**Environment & Safety:** All tests executed locally against hermetic `FakeValkey` doubles and isolated PostgreSQL worker DB (`FORCE ROW LEVEL SECURITY`). Zero destructive or administrative probes were executed against `k.hackedyour.info` or `192.168.1.101`.

> **Auditor Bounded-Read Note:** Read `docs/qa/KAN-962/primary-source-excerpts.md` (`L1-L83`) first for verbatim line-numbered excerpts of the key security changes across `client_ip.py`, `ratelimit/base.py`, `ratelimit/valkey.py`, and `auth/ldap/router.py` without loading full source files.
> Pair with the compact verbatim logs `docs/qa/KAN-962/unit-test-results.txt` (`L1-L4`, exit 0, `-W error`) and `docs/qa/KAN-962/build-check.txt` (`L1-L39`, `make check` exit 0); zero `git-diff.patch` read is needed in Turn 1.

## Turn-1 Primary Source Files

Summed targeted line count: **200 lines** (strictly `<= 220` lines; zero `git-diff.patch` in Turn-1).

- `docs/qa/KAN-962/primary-source-excerpts.md` (`L1-L83`, 83 lines) - verbatim line-numbered excerpts of proxy-aware client IP wildcard/`/0` rejection (`client_ip.py`), `fail_mode="closed"` OAuth policies (`ratelimit/base.py`), atomic Lua reply validation and backend fail-closed handling (`ratelimit/valkey.py`), and LDAP fail-closed rate limiting + `resolve_client_ip` (`auth/ldap/router.py`)
- `docs/qa/KAN-962/unit-test-results.txt` (`L1-L4`, 4 lines) - verbatim pytest `-W error` run across KAN-962 rate-limit/LDAP/auth suites (`68 passed in 7.79s`, exit 0, zero `-W ignore`/`-k` deselections)
- `docs/qa/KAN-962/build-check.txt` (`L1-L39`, 39 lines) - verbatim `make check` exit 0 (`ruff check .`, `ruff format --check .`, `mypy` 1940 files, `lint-imports` 2 kept / 0 broken, `check_no_dashes --all`, `check_docs_taxonomy`, `check-migrations --static-only`)
- `kanban/oauth/device.py` (`L79-L120`, 42 lines) - `enforce_device_rate_limit` atomic fail-closed helper (replaces removed `_failed_attempts` unbounded dict)
- `kanban/oauth/device.py` (`L895-L905`, 11 lines) - removal of `clear_failed_attempts(rate_limit_key)` so valid device code lookup/submission never resets the IP bucket
- `kanban/api/v1/oauth.py` (`L570-L590`, 21 lines) - `_resolve_oauth_client_ip(request, *, bucket_ipv6=True)` supporting `/64` rate-limit bucketing and exact IPv6 host resolution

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
