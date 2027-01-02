# KAN-962 Primary Source Excerpts (Verbatim)

Generated programmatically from disk at `2f4733a04178ca20e13b07054f8cfeb84b44a3ef` (1-indexed).

## `kanban/security/client_ip.py` (`L74-L83`) - Wildcard and /0 CIDR rejection
```python
74:         if "*" in token:
75:             _logger.warning("Ignoring wildcard trusted proxy entry %r", token)
76:             continue
77:         try:
78:             net = ipaddress.ip_network(token, strict=False)
79:         except ValueError:
80:             continue
81:         if _is_overbroad_network(net):
82:             _logger.warning("Ignoring overbroad trusted proxy CIDR %s", net)
83:             continue
```
## `kanban/security/ratelimit/base.py` (`L145-L178`) - All 5 `OAUTH_*` policies use `fail_mode="closed"`
```python
145: OAUTH_REGISTER_IP = RateLimitPolicy(
146:     name="oauth_register_ip",
147:     limit=100,
148:     window_seconds=3600,
149:     fail_mode="closed",
150: )
151: 
152: OAUTH_DEVICE_AUTHORIZE_IP = RateLimitPolicy(
153:     name="oauth_device_authorize_ip",
154:     limit=30,
155:     window_seconds=300,
156:     fail_mode="closed",
157: )
158: 
159: OAUTH_DEVICE_VERIFY_IP = RateLimitPolicy(
160:     name="oauth_device_verify_ip",
161:     limit=5,
162:     window_seconds=300,
163:     fail_mode="closed",
164: )
165: 
166: OAUTH_TOKEN_IP = RateLimitPolicy(
167:     name="oauth_token_ip",
168:     limit=120,
169:     window_seconds=60,
170:     fail_mode="closed",
171: )
172: 
173: OAUTH_REVOKE_IP = RateLimitPolicy(
174:     name="oauth_revoke_ip",
175:     limit=60,
176:     window_seconds=60,
177:     fail_mode="closed",
178: )
```
## `kanban/security/ratelimit/valkey.py` (`L433-L456`) - Fail-closed backend wrap and Lua reply validation
```python
433:         except Exception as exc:
434:             if policy.fail_mode == "closed":
435:                 msg = (
436:                     f"Valkey rate limit backend failure for policy {policy.name!r}: "
437:                     f"{type(exc).__name__}"
438:                 )
439:                 raise ValkeyClientError(msg) from exc
440:             raise
441: 
442:         if not isinstance(res, (list, tuple)) or len(res) < _EVAL_RESULT_MIN_LEN:
443:             actual = len(res) if isinstance(res, (list, tuple)) else type(res).__name__
444:             msg = (
445:                 f"Unexpected EVAL response from Valkey for policy {policy.name!r}: "
446:                 f"expected at least {_EVAL_RESULT_MIN_LEN} items, got {actual}"
447:             )
448:             raise ValkeyClientError(msg)
449: 
450:         try:
451:             allowed = bool(int(res[0]))
452:             remaining = max(0, int(res[1]))
453:             retry_after = max(0, int(res[2]))
454:         except (TypeError, ValueError) as exc:
455:             msg = f"Malformed integer values in Valkey EVAL response for policy {policy.name!r}"
456:             raise ValkeyClientError(msg) from exc
```
## `kanban/auth/ldap/router.py` (`L142-L170`, `L190-L204`, `L226-L234`) - NFKC + `.strip().casefold()`, hostile Unicode rejection, fail-closed LDAP limit, `resolve_client_ip`
```python
142: def _normalize_ldap_username(raw_username: str) -> str:
143:     """Normalize LDAP username via NFKC + strip + casefold, rejecting surrogates and controls."""
144:     normalized = unicodedata.normalize("NFKC", raw_username)
145:     for ch in normalized:
146:         code_pt = ord(ch)
147:         if _SURROGATE_MIN <= code_pt <= _SURROGATE_MAX:
148:             raise ProblemException(
149:                 code="INVALID_UTF8_SURROGATE",
150:                 status=400,
151:                 title="Invalid Username Encoding",
152:                 detail="Username contains forbidden UTF-16 lone surrogate character.",
153:             )
154:         if (
155:             code_pt == 0
156:             or code_pt < _ASCII_CTRL_MAX
157:             or code_pt == _ASCII_DEL_ORD
158:             or unicodedata.category(ch) == "Cc"
159:         ):
160:             raise ProblemException(
161:                 code="VALIDATION_ERROR",
162:                 status=400,
163:                 title="Invalid Username",
164:                 detail="Username contains forbidden control characters.",
165:             )
166: 
167:     folded = normalized.strip().casefold()
168:     if not folded:
169:         _raise_invalid_credentials()
170:     return folded
190:     try:
191:         bucket_key = make_key(policy, *parts, session_hmac_key=session_hmac_key)
192:         decision = await rate_limiter.hit(policy, bucket_key)
193:     except Exception as exc:
194:         logger.warning(
195:             "LDAP rate limit backend failure for %s; failing closed: %s",
196:             policy.name,
197:             type(exc).__name__,
198:         )
199:         raise ProblemException(
200:             code="RATE_LIMIT_UNAVAILABLE",
201:             status=503,
202:             title="Rate Limiter Unavailable",
203:             detail="Rate limiting backend is temporarily unavailable",
204:         ) from exc
226:     rate_limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
227:     if rate_limiter is None:
228:         logger.warning("Rate limiter is not configured on app.state; failing closed for LDAP login")
229:         _raise_rate_limit_unavailable()
230: 
231:     client_ip = resolve_client_ip(
232:         request.scope,
233:         trusted_proxies=_resolve_trusted_proxies_setting(request),
234:     )
```
## `kanban/oauth/server.py` (`L518-L547`) - `_is_trusted_proxy_peer` removes `*` shortcut
```python
518: def _is_trusted_proxy_peer(request: Request, trusted_proxies: str | None = None) -> bool:
519:     """Return True if request peer IP is in trusted_proxies (rejecting wildcards and /0)."""
520:     import ipaddress  # noqa: PLC0415
521: 
522:     scope = getattr(request, "scope", None)
523:     if not isinstance(scope, dict):
524:         return False
525:     client = scope.get("client")
526:     if not client:
527:         return True
528:     peer_ip_str = str(client[0]).strip().strip("[]")
529:     if peer_ip_str in ("testclient", "localhost"):
530:         return True
531:     raw_proxies = (
532:         trusted_proxies
533:         or os.environ.get("KB_TRUSTED_PROXIES")
534:         or os.environ.get("KANBAN_TRUSTED_PROXIES")
535:         or os.environ.get("KB_FORWARDED_ALLOW_IPS")
536:         or "127.0.0.1/32,::1/128"
537:     ).strip()
538:     trusted_nets = _parse_trusted_networks(raw_proxies)
539:     if not trusted_nets:
540:         return False
541:     try:
542:         peer_ip = ipaddress.ip_address(peer_ip_str)
543:     except ValueError:
544:         return False
545:     if isinstance(peer_ip, ipaddress.IPv6Address) and peer_ip.ipv4_mapped is not None:
546:         peer_ip = peer_ip.ipv4_mapped
547:     return _is_trusted(peer_ip, trusted_nets)
```
## `kanban/oauth/device.py` (`L81-L128`) - `enforce_device_rate_limit` fail-closed + `Retry-After` clamp
```python
81: async def enforce_device_rate_limit(
82:     rate_limiter: RateLimiter | None,
83:     rate_limit_key: str,
84:     *,
85:     policy: RateLimitPolicy = OAUTH_DEVICE_VERIFY_IP,
86:     session_hmac_key: bytes | None = None,
87: ) -> RateLimitDecision:
88:     """Atomically enforce device verification rate limit, failing closed on errors."""
89:     if rate_limiter is None:
90:         _logger.warning(
91:             "Rate limiter is not configured; failing closed for policy %s",
92:             policy.name,
93:         )
94:         raise ProblemException(
95:             code="RATE_LIMIT_UNAVAILABLE",
96:             status=503,
97:             title="Rate Limiter Unavailable",
98:             detail="Rate limiting backend is temporarily unavailable",
99:         )
100: 
101:     try:
102:         # CASCADING CONTRACT [CRYP-03]: Rate-limit keys derive via ratelimit/key HMAC subkey.
103:         bucket_key = make_key(policy, rate_limit_key, session_hmac_key=session_hmac_key)
104:         decision = await rate_limiter.hit(policy, bucket_key)
105:     except Exception as exc:
106:         _logger.warning(
107:             "Device rate limit backend failure for policy %s; failing closed: %s",
108:             policy.name,
109:             type(exc).__name__,
110:         )
111:         raise ProblemException(
112:             code="RATE_LIMIT_UNAVAILABLE",
113:             status=503,
114:             title="Rate Limiter Unavailable",
115:             detail="Rate limiting backend is temporarily unavailable",
116:         ) from exc
117: 
118:     if not decision.allowed:
119:         retry_s = max(1, decision.retry_after_seconds)
120:         raise ProblemException(
121:             code="RATE_LIMIT_EXCEEDED",
122:             status=429,
123:             title="Too Many Attempts",
124:             detail=(f"Too many device code verification attempts. Retry after {retry_s} seconds."),
125:             headers={"Retry-After": str(retry_s)},
126:             retry_after_seconds=retry_s,
127:         )
128:     return decision
```
## `kanban/api/v1/oauth.py` (`L571-L584`, `L2173-L2184`) - `_resolve_oauth_client_ip` + exact IPv6 workload CIDR check
```python
571: def _resolve_oauth_client_ip(request: Request, *, bucket_ipv6: bool = True) -> str:
572:     """Resolve spoof-resistant client IP for OAuth routes using trusted_proxies policy."""
573:     state = _get_request_app_state(request)
574:     settings = getattr(state, "settings", None) if state is not None else None
575:     trusted_proxies: str | None = None
576:     if settings is not None:
577:         raw = getattr(settings, "trusted_proxies", None)
578:         if isinstance(raw, str) and raw.strip():
579:             trusted_proxies = raw
580:     return resolve_client_ip(
581:         request.scope,
582:         trusted_proxies=trusted_proxies,
583:         bucket_ipv6=bucket_ipv6,
584:     )
2173:         if matched_policy.allowed_cidrs:
2174:             import ipaddress  # noqa: PLC0415
2175: 
2176:             workload_client_ip = _resolve_oauth_client_ip(request, bucket_ipv6=False)
2177:             if not workload_client_ip:
2178:                 err = "invalid_grant"
2179:                 desc = "Could not resolve client IP for policy CIDR enforcement"
2180:                 raise OAuth2Error(err, desc, 403)
2181: 
2182:             try:
2183:                 ip_obj = ipaddress.ip_address(workload_client_ip)
2184:                 cidr_allowed = any(
```
