# API Specialist Review: KAN-962 ([SEC-AUTH-002] Enforce Proxy-Aware Client IP and Fail-Closed Atomic Rate Limits Across LDAP and OAuth)

Verdict: APPROVED
**Reviewer:** backend-architect (Native Custom Subagent)
**Ticket:** KAN-962
**Audited Commit:** `a033f22e40c73e758f777ec948e5946b513a2421`

## Architectural & Security Verification

1. **Proxy-Aware Client IP Resolution, Wildcard/`/0` Rejection, & Exact IPv6 Workload CIDR Enforcement (`kanban/security/client_ip.py:26-86, 183-219`; `kanban/oauth/server.py:429-458`; `kanban/auth/ldap/router.py:232-235`; `kanban/api/v1/oauth.py:570-583, 608, 1280, 1344, 1378, 1791, 2104, 2324`):**
   - `_parse_trusted_networks` rejects wildcard entries (`*`, partial wildcards) and `/0` CIDRs (`0.0.0.0/0`, `::/0` via `_is_overbroad_network`) while keeping `resolve_client_ip(scope, trusted_proxies=..., bucket_ipv6=...)` backward-compatible for `mcp/`.
   - `_is_trusted_proxy_peer` removes the `raw_proxies == "*"` shortcut and delegates strictly to `_parse_trusted_networks` / `_is_trusted`.
   - All raw `request.client.host` reads are replaced by `resolve_client_ip` across LDAP login (`/auth/ldap/{slug}/login` and `/auth/cards/{slug}/ldap-login`), `/oauth/register`, `/oauth/device/authorize`, `/api/v1/oauth/device/info`, `/api/v1/oauth/device/activate`, `/oauth/token`, and `/oauth/revoke`.
   - Workload identity `matched_policy.allowed_cidrs` calls `_resolve_oauth_client_ip(request, bucket_ipv6=False)`, preserving exact IPv6 host addresses for `/128` and `/120` CIDR rules while keeping `/64` prefix bucketing on rate-limit keys.

2. **LDAP NFKC Normalization, Hostile Unicode Rejection, & `CRYP-03` HMAC Keying (`kanban/auth/ldap/router.py:142-254`; `kanban/security/ratelimit/base.py:139-178`):**
   - `_normalize_ldap_username` applies `unicodedata.normalize("NFKC", raw_username)`, rejects UTF-16 lone surrogates (`400 INVALID_UTF8_SURROGATE`) and NUL/ASCII/Unicode `Cc` control characters (`400 VALIDATION_ERROR`), and folds via `.strip().casefold()` prior to `AUTH_LOGIN_ACCOUNT` rate-limit key derivation.
   - `make_key` preserves the frozen `CRYP-03` HKDF `ratelimit/key` subkey contract across LDAP and all five OAuth policies (`fail_mode="closed"`).

3. **Fail-Closed Atomic Rate Limiters & Removal of In-Memory Dicts / Device-Bucket Resets (`kanban/security/ratelimit/valkey.py:425-465`; `kanban/oauth/device.py:75-128, 895-905`; `kanban/oauth/server.py:623-715`):**
   - `ValkeyRateLimiter.hit` wraps backend exceptions in `ValkeyClientError` when `policy.fail_mode == "closed"`, validates `isinstance(res, (list, tuple))` and `len(res) >= 3`, and validates integer tuple decoding fail-closed.
   - `_handle_ldap_login`, `enforce_device_rate_limit`, and `enforce_oauth_rate_limit` all fail closed with HTTP `503` when `rate_limiter is None` or backend evaluation fails, and clamp `Retry-After` to `max(1, decision.retry_after_seconds)` on `429`.
   - Unbounded in-memory rate-limit dictionaries (`RegistrationRateLimiter._history` and `device._failed_attempts`) and `clear_failed_attempts` on valid device-code lookup/activation are completely removed.

4. **Test Coverage (`>= 95%` Across All 7 Modules) & QA Packet Line-Range Audit:**
   - `docs/qa/KAN-962/unit-test-results.txt`: `306 passed`, `0` failures, `0` warnings under `-W error`, with branch coverage `>= 95%` on every modified module (`client_ip.py` `100%`, `ldap/router.py` `98%`, `valkey.py` `98%`, `api/v1/oauth.py` `97%`, `oauth/device.py` `97%`, `ratelimit/base.py` `96%`, `oauth/server.py` `95%`, `TOTAL` `97%`).
   - `docs/qa/KAN-962/build-check.txt`: `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `check_no_dashes --all` all exit `0`.
   - Every `file:Lstart-Lend` citation in `docs/qa/KAN-962/message-to-reality-checker.md` is verified `<= wc -l`.
