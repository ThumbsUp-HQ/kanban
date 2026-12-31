# KAN-962 Primary Source Excerpts (Verbatim)
## `kanban/security/client_ip.py` (`L74-L83`)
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
## `kanban/security/ratelimit/base.py` (`L145-L150`, `L159-L164`; all 5 `OAUTH_*` policies use `fail_mode="closed"`)
```python
145: OAUTH_REGISTER_IP = RateLimitPolicy(
146:     name="oauth_register_ip",
147:     limit=100,
148:     window_seconds=3600,
149:     fail_mode="closed",
150: )
159: OAUTH_DEVICE_VERIFY_IP = RateLimitPolicy(
160:     name="oauth_device_verify_ip",
161:     limit=5,
162:     window_seconds=300,
163:     fail_mode="closed",
164: )
```
## `kanban/security/ratelimit/valkey.py` (`L433-L456`)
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
## `kanban/auth/ldap/router.py` (`L190-L204`, `L226-L234`)
```python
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
