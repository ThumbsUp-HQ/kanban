# Primary Source Excerpts: KAN-970 (Round 2)

Read-only verbatim line-numbered excerpts for Reality Checker verification. Use `read_file` with `StartLine` / `EndLine` to confirm directly against HEAD.

## 1. `kanban/ai_config/service.py` (Lines 290-313): `_check_air_gap`
```python
   290	def _check_air_gap(
   291	    provider_kind: str,
   292	    base_url: str | None = None,
   293	    *,
   294	    air_gap_mode: bool | None,
   295	) -> None:
   296	    """Enforce air-gap policy: cloud providers are forbidden unless targeting local endpoints."""
   297	    norm_kind = provider_kind.strip().lower()
   298	    if air_gap_mode is True:
   299	        if norm_kind == "ollama" and base_url is not None and base_url.strip():
   300	            if not is_local_base_url(base_url):
   301	                msg = "Air-gap mode is active: ollama base_url must target loopback or private LAN"
   302	                raise AirGapViolation(msg, code="AIR_GAP_EGRESS_DENIED")
   303	            return
   304	        if norm_kind == "openai" and is_local_base_url(base_url):
   305	            return
   306	        if norm_kind in _CLOUD_PROVIDER_KINDS:
   307	            msg = (
   308	                f"Air-gap mode is active: outbound cloud egress to provider '{provider_kind}' "
   309	                f"is strictly prohibited"
   310	            )
   311	            raise AirGapViolation(msg, code="AIR_GAP_EGRESS_DENIED")
```

## 2. `kanban/ai_config/service.py` (Lines 760-788): KAN-922 `secret_session_factory` Pool Wiring Intact
```python
   760	            fn_stmt = text(
   761	                "SELECT wrapped_api_key, api_key_nonce, wrapped_dek, dek_kid "
   762	                "FROM public.ai_provider_secret(:cid)"
   763	            )
   764	            if self._secret_session_factory is not None:
   765	                caller_ctx = (
   766	                    rls_context
   767	                    if rls_context is not None
   768	                    else (self._session.info.get("rls_context") if self._session else None)
   769	                )
   770	                if not isinstance(caller_ctx, RLSContext):
   771	                    msg = (
   772	                        "Caller RLSContext is required for isolated kanban_agent_runtime "
   773	                        "secret unwrap"
   774	                    )
   775	                    raise UnboundRLSSessionError(msg)
   776	                if caller_ctx.workspace_id != ws_id:
   777	                    msg = "RLSContext workspace_id does not match AI provider config workspace"
   778	                    raise RLSContextError(msg)
   779	                secret_ctx = self._build_secret_read_only_context(caller_ctx)
   780	                async with self._secret_session_factory.session(secret_ctx) as secret_session:
   781	                    res = await secret_session.execute(fn_stmt, {"cid": config_id})
   782	                    row = res.mappings().first()
   783	            else:
   784	                app_session = self._require_app_session()
   785	                res = await app_session.execute(fn_stmt, {"cid": config_id})
   786	                row = res.mappings().first()
   787	
   788	            if row is None or row["wrapped_api_key"] is None:
```

## 3. `kanban/ai_config/service.py` (Lines 1461-1491): `require_local` & `AIR_GAP_EGRESS_DENIED` Mapping
```python
  1461	        try:
  1462	            require_local = not is_https or norm_kind == "ollama" or air_gap_mode is True
  1463	            allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS if require_local else None
  1464	            active_resolver = resolver if resolver is not None else self._resolver
  1465	            raw_pinned: Any = await resolve_and_pin(
  1466	                host,
  1467	                safe_port,
  1468	                allowed_cidrs=allowed_cidrs,
  1469	                resolver=active_resolver,
  1470	            )
  1471	            pinned_ip = _validate_pinned_ip(raw_pinned, host)
  1472	
  1473	            if require_local and not is_local_or_private_ip(pinned_ip):
  1474	                msg = (
  1475	                    f"Endpoint '{host}' resolved to public IP '{pinned_ip}'; "
  1476	                    "egress is restricted to local/private addresses"
  1477	                )
  1478	                raise SSRFBlockedError(msg, code="SSRF_BLOCKED")
  1479	        except EgressDeniedError as exc:
  1480	            error_code = (
  1481	                "AIR_GAP_EGRESS_DENIED"
  1482	                if (
  1483	                    air_gap_mode is True
  1484	                    and norm_kind != "ollama"
  1485	                    and exc.code == "OLLAMA_CIDR_DENIED"
  1486	                )
  1487	                else exc.code
  1488	            )
  1489	            return {
  1490	                "ok": False,
  1491	                "latency_ms": 0.0,
```

## 4. `kanban/ai_config/net_guard.py` (Lines 131-157): 6to4 / Teredo / NAT64 Unwrap Denial
```python
   131	def is_hard_denied(ip: IPv4Address | IPv6Address) -> bool:
   132	    """Check if an IP address belongs to any unconditionally denied metadata/link-local network."""
   133	    if is_hard_denied_metadata_ip(ip) or any(ip in network for network in HARD_DENIED_NETWORKS):
   134	        return True
   135	
   136	    if isinstance(ip, ipaddress.IPv6Address):
   137	        if ip.ipv4_mapped is not None and any(
   138	            ip.ipv4_mapped in network for network in HARD_DENIED_NETWORKS
   139	        ):
   140	            return True
   141	        if ip.sixtofour is not None and any(
   142	            ip.sixtofour in network for network in (*HARD_DENIED_NETWORKS, *PRIVATE_LAN_NETWORKS)
   143	        ):
   144	            return True
   145	        if ip.teredo is not None and any(
   146	            addr in network
   147	            for addr in ip.teredo
   148	            for network in (*HARD_DENIED_NETWORKS, *PRIVATE_LAN_NETWORKS)
   149	        ):
   150	            return True
   151	        nat64_v4 = _unwrap_nat64_ip(ip)
   152	        if nat64_v4 is not None and (
   153	            ip in _NAT64_LOCAL_PREFIX
   154	            or any(nat64_v4 in network for network in HARD_DENIED_NETWORKS)
   155	            or any(nat64_v4 in network for network in PRIVATE_LAN_NETWORKS)
   156	        ):
   157	            return True
```

## 5. `agent/providers/router.py` (Lines 213-220, 247-276): Residency Lock & Air-Gap Eligible Callers
```python
   213	        target_tier = required_residency_tier or self.required_residency_tier
   214	        if target_tier is not None:
   215	            eligible = [c for c in sorted_candidates if c.residency_tier == target_tier]
   216	        else:
   217	            # Always lock failover strictly to primary candidate residency tier regardless
   218	            # of air_gap_mode so cross-residency cloud failover can never occur.
   219	            target_residency = first_candidate.residency_tier
   220	            eligible = [c for c in sorted_candidates if c.residency_tier == target_residency]
```
```python
   247	        return self._select_eligible_from_candidates(
   248	            candidates,
   249	            required_residency_tier=required_residency_tier,
   250	        )
   251	
   252	    async def _get_air_gap_eligible_candidates(
   253	        self,
   254	        *,
   255	        required_residency_tier: str | None = None,
   256	    ) -> list[RouteCandidate]:
   257	        candidates = self._candidates
   258	
   259	        if self.air_gap_mode is not False:
   260	            allowed: list[RouteCandidate] = []
   261	            for c in candidates:
   262	                try:
   263	                    await self._enforce_air_gap_egress(c)
   264	                    allowed.append(c)
   265	                except EgressDenied as err:
   266	                    _logger.warning(
   267	                        "Air-gap egress guard blocked candidate %s: %s",
   268	                        c.provider_config_id,
   269	                        err,
   270	                    )
   271	            candidates = allowed
   272	
   273	        return self._select_eligible_from_candidates(
   274	            candidates,
   275	            required_residency_tier=required_residency_tier,
   276	        )
```

## 6. Adversarial Finding Verification Excerpts

### `agent/sparkle/router.py` (Lines 85-98): `_resolve_sparkle_client_ip`
```python
    85	def _resolve_sparkle_client_ip(request: Request) -> str:
    86	    """Resolve spoof-resistant client IP from ASGI scope for Sparkle rate limiting.
    87	
    88	    Matches kanban/security/client_ip.py fail-closed contract: non-mapping or
    89	    peerless scopes return "unknown" so callers share a single capped bucket
    90	    instead of bypassing per-IP limits via unique keys or forwarding headers.
    91	    """
    92	    scope = getattr(request, "scope", None)
    93	    if not isinstance(scope, Mapping):
    94	        return "unknown"
    95	    settings = getattr(getattr(request, "app", None), "state", None)
    96	    app_settings = getattr(settings, "settings", None)
    97	    trusted_proxies = getattr(app_settings, "trusted_proxies", None)
    98	    return resolve_client_ip(scope, trusted_proxies=trusted_proxies)
```
Rationale: Matches `kanban/security/client_ip.py:193-195` (`Missing or empty scope['client'] fails closed by returning 'unknown' without consulting forwarding headers`). Returning a random/unique key would allow malformed-scope callers to bypass the per-IP rate limit; returning `"unknown"` caps all peerless callers collectively under `SPARKLE_COMPLETE_IP_POLICY` (60/60s) while per-principal limiting still runs first (30/60s). Verified by `test_sparkle_security.py` asserting both `"unknown"` return and shared-bucket `429 RATE_LIMITED`.

### `agent/sparkle/retrieval.py` (Lines 254-265): Fail-Closed Retrieval Degradation
```python
   254	    # Fail closed with zero snippets on timeouts, driver cancellations, or RLS
   255	    # binding errors so Sparkle never queries without bound RLS context while
   256	    # preserving graceful empty degradation required by callers/tests.
   257	    except Exception as exc:  # noqa: BLE001
   258	        if _is_timeout_error(exc):
   259	            _logger.info("Sparkle context retrieval statement_timeout triggered (18ms budget)")
   260	            return [], "timeout"
   261	        _logger.warning("Sparkle context retrieval error (%s): %s", type(exc).__name__, exc)
   262	        return [], "empty"
   263	
   264	    status: RetrievalStatus = "ok" if snippets else "empty"
   265	    return snippets, status
```
Rationale: Both `agent/tests/sparkle/test_retrieval.py` (`test_retrieve_context_statement_timeout_and_db_error`) and `agent/tests/sparkle/test_sparkle_security.py` explicitly require `RuntimeError` during retrieval to return `([], "empty")`. The `try` block wraps `SET LOCAL ROLE app_rls_reader`, `bind_rls_context`, and all queries, so any failure returns zero snippets (never bypassing RLS). Redundant `DBAPIError` tuple entry was removed and structured `type(exc).__name__` logging was added, verified by `test_retrieve_context_rls_bind_error_fails_closed_and_logs_type`.
