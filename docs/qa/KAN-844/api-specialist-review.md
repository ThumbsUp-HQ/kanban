# API and Backend Specialist Gate Review - KAN-844 (`[KB-MCP-SESSION-LRU]`)

- **Ticket:** `KAN-844` (`[KB-MCP-SESSION-LRU] Per-Principal Idle-LRU MCP Session Eviction at 32-Session Cap`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Commit:** `ba4ea8d325fa69cf970a8b5be7e5ac3109504a84`
- **Worktree Inspected:** `swarm-b-844-ef547b7f`

---

## 1. Constants, Error Contract, and `MCP_INITIALIZE_RATE_LIMIT` Ordering (`mcp/protocol.py`)

- **Inspected Lines:** `mcp/protocol.py:54-58`, `217-245`, `435-445`, `1620-1665`, and `docs/qa/KAN-844/contract-sample.json`.
- **Findings:**
  - `DEFAULT_MAX_SESSIONS_PER_PRINCIPAL: Final[int] = 32` is preserved and `DEFAULT_SESSION_IDLE_EVICT_GRACE_S: Final[float] = 10.0` is exported in `__all__` and wired into `InMemorySessionStore.__init__(..., min_idle_evict_grace_s: float = DEFAULT_SESSION_IDLE_EVICT_GRACE_S)` (`clamped >= 0.0`).
  - `SessionQuotaExceededError` preserves backward-compatible construction while exposing `limit`, `in_flight_count`, `recent_grace_count`, and `retry_after_seconds` (`>= 1`).
  - In `_handle_initialize()` (`L1620-1663`), `MCP_INITIALIZE_RATE_LIMIT` (`30` requests per `60s` window) is enforced at `L1623-1629` strictly before `self._create_bounded_session(...)` (`L1639`), preventing high-frequency `initialize` floods from churning session slots.
  - When all `32` caller slots are protected (`in_flight > 0` or `age < 10.0s`), `_handle_initialize()` returns HTTP `429` (`code = "SESSION_QUOTA_EXCEEDED"`) with `Retry-After: <retry_after_seconds>` (`60` when all `32` are in-flight, or `max(1, ceil(min_idle_evict_grace_s - oldest_non_inflight_age_s))` when waiting on the grace window), structured numeric counters (`limit`, `in_flight_count`, `recent_grace_count`, `retry_after_seconds`), no `Mcp-Session-Id` response header, and zero session IDs or token digests in the error payload.

## 2. Thread-Safe In-Flight RPC Reference Counting and `StreamingResponse` Lease Safety (`mcp/protocol.py`)

- **Inspected Lines:** `mcp/protocol.py:461-488`, `1388-1472`.
- **Findings:**
  - `InMemorySessionStore` guards `self._in_flight: dict[str, int]` under `self._lock` (`threading.RLock`). `release_in_flight()` removes keys when count reaches `<= 1`, preventing negative counts or unbounded key retention across session churn.
  - `McpProtocolHandler._dispatch_with_in_flight()` (`L1404-1472`) checks `if not isinstance(self.session_store, InMemorySessionStore):` before acquiring leases, preserving compatibility with minimal custom `SessionStore` implementations (`_CustomStore`, `_MinimalStore`).
  - For `StreamingResponse` payloads (`L1449-1467`), `resp.body_iterator` is wrapped in `_tracked_body_iterator()`, keeping the `in_flight` lease active across async chunk iteration and guaranteeing both inner `orig_iterator.aclose()` cleanup and `store.release_in_flight(session_id)` inside `finally` upon normal completion, generator error, or early client disconnect. Non-streaming responses, raised exceptions, and `asyncio.CancelledError` release immediately in the outer `finally`.

## 3. True Per-Principal Idle-LRU Eviction, Non-Resurrection, and Tombstone Isolation (`mcp/protocol.py`)

- **Inspected Lines:** `mcp/protocol.py:662-805`, `845-910`, `1197-1285`.
- **Findings:**
  - **Per-Principal LRU Recency:** `_move_principal_to_end()` (`L776-782`) updates `self._principal_sessions[principal_key].move_to_end(session_id)` on both `get_session()` (`L876`) and `touch_session()` (`L888`). In `_resolve_and_verify_session()` (`L1197-1285`), `InMemorySessionStore` first performs side-effect-free `peek_session(session_id)` and only invokes `get_session(session_id, principal_key=principal_key)` after surface, `token_sha256`, and `scope_fingerprint` constant-time checks pass, preventing unauthenticated or cross-token probes from perturbing a victim's LRU order.
  - **Same-Principal Idle-LRU Eviction:** `_ensure_principal_capacity()` (`L703-761`) prunes idle-TTL-expired entries first, scans only `self._principal_sessions[principal_key]` (strict cross-principal isolation), skips any slot with `in_flight > 0` or `age_s < self._min_idle_evict_grace_s`, and evicts the deterministic oldest candidate sorted by `(sess.last_seen_s, order_idx, sid)`.
  - **`_local_evicted` Non-Resurrection and Zero Cutoff Pollution:** `_record_local_evicted()` (`L662-675`) prunes entries older than `self._stateless_max_age_s`, bounds capacity to `max(self._max_sessions * 4, 65_536)`, and never calls `_record_tombstone()`. As a result, evicted `mcss1.` tokens return `404` on subsequent `POST` and `DELETE` calls on that worker without advancing `_stateless_revocation_cutoff_iat` for other principals.

## 4. Stateless `mcss1.` Cross-Worker Recovery Quota Enforcement (`mcp/protocol.py`)

- **Inspected Lines:** `mcp/protocol.py:557-605`, `784-801`, `1274-1285`.
- **Findings:**
  - `_verify_stateless_session()` populates `principal_key` from the authenticated caller override (`principal:<principal_id>` via `_resolve_and_verify_session`) or falls back to `f"token:{tok_bytes.hex()}"` from `payload["t"]`.
  - `_recover_stateless_session()` enforces `_ensure_principal_capacity(recovered.principal_key, now)` prior to `_store_session(recovered, now)` (returning `None` -> HTTP `404` if all `32` slots on the target worker are in-flight or `< 10.0s` old, and evicting the oldest `>= 10.0s` idle slot otherwise), closing cross-worker stateless quota bypasses.

## 5. Test Coverage and Architecture Layer Verification

- **Unit and Security Suites (`docs/qa/KAN-844/unit-test-results.txt`):**
  - `31 passed` (`test_session_quota_idle_lru.py`, `test_sec_mcp_005.py`, `test_sec_mcp_011.py`, `test_protocol.py`) and `74 passed` across the full `mcp/tests/` protocol, rate-limit, stateless-catalog, and scoping suite, with `98%` statement coverage on `mcp/tests/test_session_quota_idle_lru.py` and `90%` overall coverage on `mcp/protocol.py`.
- **Static Checks (`docs/qa/KAN-844/build-check.txt`):** `ruff check mcp`, `ruff format --check mcp`, `mypy mcp` (`147` source files, `0` issues), `lint-imports` (`mcp forbidden from importing database KEPT`), and `scripts.check_no_dashes --all` all passed with exit code `0`.

Verdict: APPROVED
