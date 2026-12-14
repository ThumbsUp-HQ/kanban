# API Specialist Gate Review - KAN-716 (`SEC-MCP-011`)

- **Ticket:** `KAN-716` (`[SEC-MCP-011][MEDIUM] Cross-Surface/Cross-Token DELETE Session Termination and Stateless mcss1. Session Resurrection`, `CWE-613`, `A07:2021 - Identification and Authentication Failures`)
- **Reviewer Role:** `backend-architect` (Native Custom Sub-Agent, Read-Only Sandbox)
- **Merged `main` Commits Reviewed:** `fe79410bd9fdd65ca796fc666fd8371856da0cce` (`KAN-716` merge commit; `main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`)
- **Verdict:** **APPROVED**

---

## 1. Executive Summary

I performed a direct-from-disk forensic security, session-lifecycle, and wire-contract audit of `mcp/protocol.py`, `mcp/tests/test_sec_mcp_011.py`, and the proof bundle in `docs/qa/KAN-716/`.

`SEC-MCP-011` (`CWE-613`) is closed fail-closed across all three MCP surfaces (`/mcp/agent`, `/mcp/docs`, `/mcp/admin`) with zero regression to existing Streamable HTTP (`2025-06-18`) MCP protocol behavior, multi-worker stateless session failover, or layered `mcp/` import boundaries:

1. **Strict `surface`, `token_sha256`, and `scope_fingerprint` Enforcement on HTTP `DELETE` (`mcp/protocol.py:1035-1137`, `1255-1264`):** `_handle_delete_session()` now validates all three session bindings via `_resolve_and_verify_session(request, mutate_store=False)` and non-mutating `InMemorySessionStore.peek_session()` (`mcp/protocol.py:697-710`) prior to calling `delete_session()`. Cross-surface, cross-token, missing-token, and cross-scope `DELETE` requests fail closed with HTTP `404` (or `400` on conflicting scope headers) without deleting, tombstoning, caching, or LRU-evicting victim sessions.
2. **Stateless `mcss1.` Lifetime Bounded Strictly to `idle_ttl_s` (`mcp/protocol.py:421-426`, `514-554`):** `_stateless_max_age_s` now defaults to `self._idle_ttl_s` and clamps explicit values via `min(max(0.0, stateless_max_age_s), self._idle_ttl_s)`, eliminating the 24-hour resurrection window for idle-expired `mcss1.` tokens across worker failover, restarts, or LRU eviction.
3. **Expiration-Indexed Tombstone Retention & `_stateless_revocation_cutoff_iat` Flood Defense (`mcp/protocol.py:427-444`, `557-609`, `752-790`):** Replaced fixed 10,000-entry FIFO tombstone eviction with an expiration-indexed min-heap (`_terminated_heap`) + SHA-256 digest map (`_terminated`) protected by `threading.RLock()`. Expired tombstones are garbage-collected before capacity checks, and if `max_tombstones` (`max(max_sessions * 10, 100_000)`) is ever saturated exclusively by unexpired tombstones, `_stateless_revocation_cutoff_iat` monotonically advances on stateless tombstone eviction so deleted `mcss1.` tokens can never resurrect under `DELETE` floods.
4. **100% MCP Wire Contract & Layered Architecture Preservation:** All MCP tool catalogs, input schemas, JSON-RPC 2.0 responses, `CRYP-03` (`mcp/session-v1` HKDF subkey derivation at `mcp/protocol.py:347-370`), stdio/CLI `Origin`-less compatibility, and unidirectional module layer boundaries (`0` `database/` imports inside `mcp/`) remain 100% intact.

---

## 2. Direct-From-Disk Security & Protocol Audit

### 2.1 Fail-Closed HTTP `DELETE` Session Ownership & Non-Mutating Inspection
- **`McpProtocolHandler._resolve_and_verify_session` (`mcp/protocol.py:1035-1137`) & `_handle_delete_session` (`L1255-L1264`):**
  - Unifies session binding enforcement across `POST` (`mutate_store=True`, `L1168`) and `DELETE` (`mutate_store=False`, `L1258`), running after `_check_request_preconditions()` (`L846-L874`, `L998-L1003`) so disallowed `Origin` headers on `DELETE` still fail closed with `403 Forbidden Origin` prior to session lookup while `Origin`-less stdio/CLI requests remain permitted.
  - When `mutate_store=False` on `InMemorySessionStore`, calls `peek_session(session_id)` (`L697-L710`, `L1059-L1063`), inspecting `_is_terminated`, `_local_evicted`, `_sessions` (with `(now - session.last_seen_s) > self._idle_ttl_s` check), or `_verify_stateless_session` **without** inserting uncached `mcss1.` tokens into `_sessions` or perturbing LRU order.
  - Enforces in strict order:
    1. **Surface Binding (`L1072-L1079`):** `session.surface != self.surface` -> `404` (`Session bound to different surface`).
    2. **Connection Scope Parsing (`L1083-L1104`):** `parse_connection_scope(request.url.path, request.headers)` -> `400` JSON-RPC `-32602` on conflicting scope headers (`X-Workspace-Slug` / `X-Project-Key` mismatching `/w/<ws>/p/<proj>`).
    3. **Constant-Time Token Binding (`L1114-L1124`):** When `session.token_sha256 is not None`, requires `current_token_sha256 is not None and hmac.compare_digest(session.token_sha256, current_token_sha256)` -> `404` (`Session bound to different token`), also closing the missing-token edge case when a token-bound session is addressed without `Authorization` / `X-KB-Subject-Token`.
    4. **Constant-Time Scope Fingerprint Binding (`L1126-L1135`):** When `session.scope_fingerprint is not None`, requires `hmac.compare_digest(session.scope_fingerprint, current_fingerprint)` -> `404` (`Session bound to different scope or expired`).
  - Only after all checks succeed does `_handle_delete_session` invoke `self.session_store.delete_session(session_id)` and return `204 No Content` (`L1262-L1264`). Custom `SessionStore` implementations without `peek_session` continue to fall back cleanly to `get_session()` (`L1060-L1062`).

### 2.2 Stateless `mcss1.` Lifetime Clamping & Payload Hardening
- **`InMemorySessionStore.__init__` (`mcp/protocol.py:421-426`):**
  - Enforces `self._idle_ttl_s = max(0.0, ttl_s if ttl_s is not None else idle_ttl_s)` and `self._stateless_max_age_s = self._idle_ttl_s if stateless_max_age_s is None else min(max(0.0, stateless_max_age_s), self._idle_ttl_s)`.
  - Guarantees an uncached `mcss1.` token cannot outlive `idle_ttl_s` even if a caller passes a larger `stateless_max_age_s` (verified in `mcp/tests/test_sec_mcp_011.py:478-500`).
- **`_decode_stateless_b64_bytes`, `_decode_stateless_payload`, and `_verify_stateless_session` (`mcp/protocol.py:484-554`):**
  - Verifies HMAC-SHA256 signature via `hmac.compare_digest` (`L505`), requires `v == 1`, valid `Surface(surf_raw)`, non-boolean numeric `iat_raw` passing `math.isfinite(iat_val)` (`L525-L533` - rejecting `NaN`/`Inf`), enforces `iat_val > self._stateless_revocation_cutoff_iat` when set (`L534-L538`), enforces `(now - iat_val) <= self._stateless_max_age_s` and clock-skew ceiling `iat_val <= (now + 60.0)` (`L539`), and strictly validates string type on `t`/`f` Base64 fields (`L484-L491`, `L541-L545`).

### 2.3 Tombstone Heap GC, Flood Resistance & Concurrency Safety
- **`_tombstone_key`, `_prune_expired_tombstones`, `_is_terminated`, `_record_tombstone`, and `delete_session` (`mcp/protocol.py:557-609`, `752-790`):**
  - Stores compact 32-byte SHA-256 digests (`_tombstone_key`) rather than raw `mcss1.` strings in `_terminated: dict[bytes, float]` paired with min-heap `_terminated_heap: list[tuple[float, bool, bytes]]`.
  - Sets stateless tombstone expiry to `created_at_s + self._stateless_max_age_s` (`L765-L769`, `L785`), covering the full remaining window during which `_verify_stateless_session` could otherwise accept the token (`created_at_s >= int(created_at_s) == iat`), after which `_prune_expired_tombstones(now)` (`L560-L566`) reclaims memory automatically.
  - If `len(self._terminated) >= self._max_tombstones` after pruning expired entries (`L591-L605`), evicts the soonest-expiring tombstone and, when `evicted_stateless` is `True`, advances `self._stateless_revocation_cutoff_iat = max(cutoff, evicted_exp - self._stateless_max_age_s)` so capacity-evicted revoked `mcss1.` tokens (`iat_val <= evicted_iat`) remain permanently rejected (`L534-L538`). Note that normal client traffic cannot trip global cutoff prematurely because `MCP_INITIALIZE_RATE_LIMIT` (`30/min`, `L214-L219`) is orders of magnitude below the default `_max_tombstones = 100,000` ceiling.
  - All `InMemorySessionStore` methods serialize state mutations under `self._lock = threading.RLock()` (`L438`, `653`, `699`, `714`, `744`, `754`).

---

## 3. Wire Contract, Layered Architecture, Test & Coverage Verification

- **Wire Contracts (`docs/qa/KAN-716/contract-sample.json:1-103`):**
  - Owning `DELETE` returns `204 No Content` with empty body; subsequent `POST` with terminated `Mcp-Session-Id` returns `404` (`Session not found or expired; please re-initialize`).
  - Unauthorized `DELETE` attempts return `404` (`Session bound to different surface` / `Session bound to different token` / `Session bound to different scope or expired`) or `400` JSON-RPC `-32602` on conflicting scope headers, leaving the owning session active for subsequent `POST` `tools/call` and `ping` requests.
- **Test Suite & Coverage (`docs/qa/KAN-716/unit-test-results.txt:1-728`):**
  - **`567 passed in 220.39s`**, `0` failures, `0` warnings across `mcp/tests/test_sec_mcp_011.py` (`4 passed` comprehensive test suites covering multi-surface happy-path + multi-worker/ASGI-restart failover, cross-surface/token/scope/missing-token `DELETE` closure, 12,000-`DELETE` flood resistance, idle-expired `mcss1.` non-resurrection, `Origin`/stdio parity, custom `SessionStore` fallback, exact `60.0s` vs `60.001s` TTL boundary, `NaN`/malformed `mcss1.` payloads, tombstone GC, and 50-way `asyncio.gather` concurrent `POST` + hostile `DELETE` stress) and the `mcp/tests/` regression suite.
  - **Module Coverage:** `mcp/protocol.py` achieved **`96%`** statement+branch coverage (`919` statements, `25` missed, `426` branches, `27` partial), and `mcp/tests/test_sec_mcp_011.py` achieved **`98%`** (`97%` total across `mcp/`), exceeding the mandatory **`>=95%`** threshold.
- **Layered Architecture & Static Gates (`docs/qa/KAN-716/build-check.txt:1-35`):**
  - `ruff check .` -> `All checks passed!` (`EXIT=0`)
  - `ruff format --check .` -> `4347 files already formatted` (`EXIT=0`)
  - `mypy` -> `Success: no issues found in 1750 source files` (`EXIT=0`)
  - `lint-imports` -> `Unidirectional module layers agent -> mcp -> kanban -> database KEPT`, `mcp forbidden from importing database KEPT`, `Contracts: 2 kept, 0 broken.` (`EXIT=0`)
  - `check_no_dashes --all` -> `EXIT=0`

---

## 4. Final Specialist Gate Decision

**Status:** **APPROVED**

`KAN-716` (`SEC-MCP-011`, `CWE-613`) at merged `main` commit `fe79410bd9fdd65ca796fc666fd8371856da0cce` (`main` HEAD `39b14e00d9e79e95b01b618d845d64b9629b740e`) closes cross-surface/cross-token/cross-scope `DELETE` session termination and stateless `mcss1.` session resurrection fail-closed while preserving 100% of Streamable HTTP MCP wire contracts, `mcp/` layered architecture isolation, `96%` module coverage, and 0-error repo-wide static checks.
