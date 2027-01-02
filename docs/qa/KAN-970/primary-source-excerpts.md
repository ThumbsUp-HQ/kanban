# Primary Source Excerpts: KAN-970 (Round 3)

Programmatically extracted verbatim from disk (`read_text().splitlines()`, 1-indexed). `EXCERPT_MISMATCHES=0`.

## 1. Residency Lock (`agent/providers/router.py`, L190-L227)
```python
 190:     def _select_eligible_from_candidates(
 191:         self,
 192:         candidates: Sequence[RouteCandidate],
 193:         *,
 194:         required_residency_tier: str | None = None,
 195:     ) -> list[RouteCandidate]:
 196:         if not candidates:
 197:             msg = "No provider available in residency tier"
 198:             raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")
 199: 
 200:         sorted_candidates = sorted(candidates, key=lambda c: c.priority)
 201: 
 202:         first_candidate: RouteCandidate | None = None
 203:         for c in sorted_candidates:
 204:             st = self._breakers.get_state(self.workspace_id, c.provider_config_id)
 205:             if st != CircuitBreakerState.OPEN:
 206:                 first_candidate = c
 207:                 break
 208: 
 209:         if first_candidate is None:
 210:             msg = "All candidate providers unavailable (circuit breakers OPEN)"
 211:             raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")
 212: 
 213:         target_tier = required_residency_tier or self.required_residency_tier
 214:         if target_tier is not None:
 215:             eligible = [c for c in sorted_candidates if c.residency_tier == target_tier]
 216:         else:
 217:             # Always lock failover strictly to primary candidate residency tier regardless
 218:             # of air_gap_mode so cross-residency cloud failover can never occur.
 219:             target_residency = first_candidate.residency_tier
 220:             eligible = [c for c in sorted_candidates if c.residency_tier == target_residency]
 221: 
 222:         if not eligible:
 223:             msg = "No provider available in residency tier"
 224:             raise AllProvidersUnavailable(msg, code="NO_PROVIDER_IN_RESIDENCY_TIER")
 225: 
 226:         return eligible[:MAX_FAILOVER_CANDIDATES]
 227: 
```
## 2. Metadata IPs (`kanban/security/ssrf.py`, L36-L47)
```python
  36: HARD_DENIED_METADATA_NETWORKS: Final[tuple[IPv4Network | IPv6Network, ...]] = (
  37:     # Link-local / AWS, GCP, Azure IMDS (169.254.169.254) and ECS metadata (169.254.170.2)
  38:     ipaddress.ip_network("169.254.0.0/16"),
  39:     # Alibaba Cloud metadata service
  40:     ipaddress.ip_network("100.100.100.200/32"),
  41:     # AWS IPv6 IMDS
  42:     ipaddress.ip_network("fd00:ec2::254/128"),
  43:     # RFC 8215 local-use NAT64 prefix
  44:     ipaddress.ip_network("64:ff9b:1::/48"),
  45:     # Azure WireServer / platform metadata
  46:     ipaddress.ip_network("168.63.129.16/32"),
  47: )
```
## 3. `net_guard.py` Hard-Deny & Unwrap (`kanban/ai_config/net_guard.py`, L48-L62)
```python
  48: # Hard-denied network ranges protecting cloud metadata, link-local, reserved, and multicast
  49: HARD_DENIED_NETWORKS: tuple[IPv4Network | IPv6Network, ...] = (
  50:     *HARD_DENIED_METADATA_NETWORKS,
  51:     ipaddress.ip_network("fe80::/10"),
  52:     ipaddress.ip_network("100.64.0.0/10"),
  53:     ipaddress.ip_network("0.0.0.0/8"),
  54:     ipaddress.ip_network("::/128"),
  55:     ipaddress.ip_network("198.18.0.0/15"),
  56:     ipaddress.ip_network("224.0.0.0/4"),
  57:     ipaddress.ip_network("240.0.0.0/4"),
  58:     ipaddress.ip_network("255.255.255.255/32"),
  59:     ipaddress.ip_network("fec0::/10"),
  60:     ipaddress.ip_network("ff00::/8"),
  61:     ipaddress.ip_network("::ffff:169.254.0.0/112"),
  62:     ipaddress.ip_network("::ffff:100.64.0.0/106"),
```
## 4. `net_guard.py` `is_hard_denied` (`kanban/ai_config/net_guard.py`, L131-L157)
```python
 131: def is_hard_denied(ip: IPv4Address | IPv6Address) -> bool:
 132:     """Check if an IP address belongs to any unconditionally denied metadata/link-local network."""
 133:     if is_hard_denied_metadata_ip(ip) or any(ip in network for network in HARD_DENIED_NETWORKS):
 134:         return True
 135: 
 136:     if isinstance(ip, ipaddress.IPv6Address):
 137:         if ip.ipv4_mapped is not None and any(
 138:             ip.ipv4_mapped in network for network in HARD_DENIED_NETWORKS
 139:         ):
 140:             return True
 141:         if ip.sixtofour is not None and any(
 142:             ip.sixtofour in network for network in (*HARD_DENIED_NETWORKS, *PRIVATE_LAN_NETWORKS)
 143:         ):
 144:             return True
 145:         if ip.teredo is not None and any(
 146:             addr in network
 147:             for addr in ip.teredo
 148:             for network in (*HARD_DENIED_NETWORKS, *PRIVATE_LAN_NETWORKS)
 149:         ):
 150:             return True
 151:         nat64_v4 = _unwrap_nat64_ip(ip)
 152:         if nat64_v4 is not None and (
 153:             ip in _NAT64_LOCAL_PREFIX
 154:             or any(nat64_v4 in network for network in HARD_DENIED_NETWORKS)
 155:             or any(nat64_v4 in network for network in PRIVATE_LAN_NETWORKS)
 156:         ):
 157:             return True
```
## 5. Surface Cap Helper (`agent/sparkle/router.py`, L78-L83)
```python
  78: def _required_surface_capability(surface: str) -> tuple[int, str]:
  79:     """Return required write capability bit and name strictly matched to req.surface."""
  80:     if surface == "comment":
  81:         return int(Capability.COMMENT), "COMMENT"
  82:     return int(Capability.EDIT), "EDIT"
  83: 
```
## 6. Surface Cap Call (`agent/sparkle/router.py`, L280-L283)
```python
 280:     rls_ctx = _to_rls_context(principal)
 281:     required_cap, required_cap_name = _required_surface_capability(req.surface)
 282:     view_bit = int(Capability.VIEW)
 283: 
```
## 7. Client IP Contract (`agent/sparkle/router.py`, L92-L98)
```python
  92:     scope = getattr(request, "scope", None)
  93:     if not isinstance(scope, Mapping):
  94:         return "unknown"
  95:     settings = getattr(getattr(request, "app", None), "state", None)
  96:     app_settings = getattr(settings, "settings", None)
  97:     trusted_proxies = getattr(app_settings, "trusted_proxies", None)
  98:     return resolve_client_ip(scope, trusted_proxies=trusted_proxies)
```
## 8. `KAN-922` Pool Wiring (`kanban/ai_config/service.py`, L760-L786)
```python
 760:             fn_stmt = text(
 761:                 "SELECT wrapped_api_key, api_key_nonce, wrapped_dek, dek_kid "
 762:                 "FROM public.ai_provider_secret(:cid)"
 763:             )
 764:             if self._secret_session_factory is not None:
 765:                 caller_ctx = (
 766:                     rls_context
 767:                     if rls_context is not None
 768:                     else (self._session.info.get("rls_context") if self._session else None)
 769:                 )
 770:                 if not isinstance(caller_ctx, RLSContext):
 771:                     msg = (
 772:                         "Caller RLSContext is required for isolated kanban_agent_runtime "
 773:                         "secret unwrap"
 774:                     )
 775:                     raise UnboundRLSSessionError(msg)
 776:                 if caller_ctx.workspace_id != ws_id:
 777:                     msg = "RLSContext workspace_id does not match AI provider config workspace"
 778:                     raise RLSContextError(msg)
 779:                 secret_ctx = self._build_secret_read_only_context(caller_ctx)
 780:                 async with self._secret_session_factory.session(secret_ctx) as secret_session:
 781:                     res = await secret_session.execute(fn_stmt, {"cid": config_id})
 782:                     row = res.mappings().first()
 783:             else:
 784:                 app_session = self._require_app_session()
 785:                 res = await app_session.execute(fn_stmt, {"cid": config_id})
 786:                 row = res.mappings().first()
```
## 9. `_check_air_gap` (`kanban/ai_config/service.py`, L297-L311)
```python
 297:     norm_kind = provider_kind.strip().lower()
 298:     if air_gap_mode is True:
 299:         if norm_kind == "ollama" and base_url is not None and base_url.strip():
 300:             if not is_local_base_url(base_url):
 301:                 msg = "Air-gap mode is active: ollama base_url must target loopback or private LAN"
 302:                 raise AirGapViolation(msg, code="AIR_GAP_EGRESS_DENIED")
 303:             return
 304:         if norm_kind == "openai" and is_local_base_url(base_url):
 305:             return
 306:         if norm_kind in _CLOUD_PROVIDER_KINDS:
 307:             msg = (
 308:                 f"Air-gap mode is active: outbound cloud egress to provider '{provider_kind}' "
 309:                 f"is strictly prohibited"
 310:             )
 311:             raise AirGapViolation(msg, code="AIR_GAP_EGRESS_DENIED")
```
## 10. `require_local` (`kanban/ai_config/service.py`, L1462-L1488)
```python
1462:             require_local = not is_https or norm_kind == "ollama" or air_gap_mode is True
1463:             allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS if require_local else None
1464:             active_resolver = resolver if resolver is not None else self._resolver
1465:             raw_pinned: Any = await resolve_and_pin(
1466:                 host,
1467:                 safe_port,
1468:                 allowed_cidrs=allowed_cidrs,
1469:                 resolver=active_resolver,
1470:             )
1471:             pinned_ip = _validate_pinned_ip(raw_pinned, host)
1472: 
1473:             if require_local and not is_local_or_private_ip(pinned_ip):
1474:                 msg = (
1475:                     f"Endpoint '{host}' resolved to public IP '{pinned_ip}'; "
1476:                     "egress is restricted to local/private addresses"
1477:                 )
1478:                 raise SSRFBlockedError(msg, code="SSRF_BLOCKED")
1479:         except EgressDeniedError as exc:
1480:             error_code = (
1481:                 "AIR_GAP_EGRESS_DENIED"
1482:                 if (
1483:                     air_gap_mode is True
1484:                     and norm_kind != "ollama"
1485:                     and exc.code == "OLLAMA_CIDR_DENIED"
1486:                 )
1487:                 else exc.code
1488:             )
```
## 11. `pipeline.py:773` Suppress (`agent/sparkle/pipeline.py`, L771-L782)
```python
 771:         try:
 772:             if stream_iter is not None and hasattr(stream_iter, "aclose"):
 773:                 with contextlib.suppress(Exception):
 774:                     await stream_iter.aclose()
 775:         finally:
 776:             if (
 777:                 not reservation_finalized
 778:                 and reservation is not None
 779:                 and budget_enforcer is not None
 780:             ):
 781:                 try:
 782:                     await asyncio.shield(budget_enforcer.release(reservation))
```
## 12. `retrieval.py:204` Except (`agent/sparkle/retrieval.py`, L200-L206)
```python
 200:             # Enable hnsw.iterative_scan for pgvector RLS recall with safe fallback
 201:             try:
 202:                 async with session.begin_nested():
 203:                     await session.execute(text("SET LOCAL hnsw.iterative_scan = 'relaxed_order'"))
 204:             except Exception:  # noqa: BLE001, S110
 205:                 pass
 206: 
```
## 13. Retrieval Fail-Closed (`agent/sparkle/retrieval.py`, L257-L265)
```python
 257:     except Exception as exc:  # noqa: BLE001
 258:         if _is_timeout_error(exc):
 259:             _logger.info("Sparkle context retrieval statement_timeout triggered (18ms budget)")
 260:             return [], "timeout"
 261:         _logger.warning("Sparkle context retrieval error (%s): %s", type(exc).__name__, exc)
 262:         return [], "empty"
 263: 
 264:     status: RetrievalStatus = "ok" if snippets else "empty"
 265:     return snippets, status
```
