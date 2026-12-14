## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `mcp/protocol.py` | `L7-L1264` | Primary Source |
| `mcp/tests/test_sec_mcp_011.py` | `L1-L946` | Test |

---
# Reality-Checker Audit Note: KAN-716 (SEC-MCP-011)

## Scope & Remediation Summary
Ticket `KAN-716` (`[SEC-MCP-011][MEDIUM] Cross-Surface/Cross-Token DELETE Session Termination and Stateless mcss1. Session Resurrection`, `CWE-613`) closes cross-surface, cross-token, and cross-scope HTTP `DELETE` session termination vulnerabilities in `McpProtocolHandler` and eliminates stateless `mcss1.` idle-expiry and tombstone-eviction resurrection in `InMemorySessionStore`, while keeping `KAN-677`, `KAN-678`, `KAN-714`, and `KAN-715` 100% intact.

1. **Cross-Surface / Cross-Token / Cross-Scope `DELETE` Verification (`mcp/protocol.py:1018-1264`)**:
   - Extracted shared session resolution and binding verification helper `McpProtocolHandler._resolve_and_verify_session` (`mcp/protocol.py:1035-1137`) used by both `_process_valid_payload` (`mutate_store=True`) and `_handle_delete_session` (`mutate_store=False`, `mcp/protocol.py:1255-1264`).
   - Added non-mutating `InMemorySessionStore.peek_session` (`mcp/protocol.py:697-710`) so unauthorized `DELETE` probes against uncached `mcss1.` tokens never insert victim sessions into `_sessions` or trigger LRU eviction.
   - HTTP `DELETE` now succeeds (`204 No Content`) ONLY when `session.surface == self.surface`, `session.token_sha256` matches the caller's bearer/subject token SHA-256 (failing closed if a token-bound session is addressed without a token), and `session.scope_fingerprint` matches the caller's current `(token_sha256, workspace, project)` fingerprint.
   - Cross-surface (`/mcp/agent` or `/mcp/docs` -> `/mcp/admin`), cross-token, missing-token, and cross-scope `DELETE` requests fail closed with HTTP `404` (`Session bound to different surface` / `Session bound to different token` / `Session bound to different scope or expired`) or `400` on conflicting scope headers, WITHOUT deleting or tombstoning the victim's session.

2. **Stateless `mcss1.` Idle Expiry & Revocation Resurrection Closure (`mcp/protocol.py:400-792`)**:
   - Bounded `InMemorySessionStore._stateless_max_age_s` strictly to `idle_ttl_s` (`self._idle_ttl_s` by default, or `min(max(0.0, stateless_max_age_s), self._idle_ttl_s)` when provided) so idle-expired `mcss1.` tokens older than `idle_ttl_s` can never resurrect for up to 24h on fresh workers/stores. Added `math.isfinite(iat_val)` guard in `_verify_stateless_session` (`mcp/protocol.py:514-554`).
   - Replaced fixed-capacity FIFO tombstone eviction with an expiration-indexed min-heap + SHA-256 tombstone digest map (`_terminated`, `_terminated_heap`, `_prune_expired_tombstones`, `_is_terminated`, `_record_tombstone` at `mcp/protocol.py:557-609`), backed by `threading.RLock()` across all session store operations and `_max_tombstones = max(max_sessions * 10, 100_000)` by default.
   - Expired tombstones (`expires_at < now`) are garbage-collected before capacity checks, preventing 10,000+ unrelated `DELETE` floods from evicting live tombstones. If an explicit `max_tombstones` cap is ever saturated exclusively by unexpired tombstones, `_stateless_revocation_cutoff_iat` advances on stateless tombstone eviction so even capacity-evicted deleted `mcss1.` tokens remain permanently rejected.

3. **4-Category Security & Regression Suite (`mcp/tests/test_sec_mcp_011.py`)**:
   - Category 1: Owning `initialize` -> `tools/call` -> `DELETE` lifecycle across `/mcp/agent`, `/mcp/docs`, `/mcp/admin` plus multi-worker `mcss1.` failover within `idle_ttl_s` and ASGI restart failover.
   - Category 2: Cross-surface, cross-token, missing-token, cross-scope, and conflicting-scope `DELETE` exploit closure preserving victim sessions; 12,000-delete flood failing to resurrect a deleted `mcss1.` session; idle-expired `mcss1.` rejection on fresh workers after `idle_ttl_s`.
   - Category 3: Origin/stdio parity, `auth_enabled=False`/`True` parity, and custom `SessionStore` compatibility.
   - Category 4: Exact `idle_ttl_s` boundary (`60.0s` vs `60.001s`), expired tombstone GC, bounded `max_tombstones`, malformed/NaN `mcss1.` payloads, and 50-task concurrent `POST` + unauthorized `DELETE` stress.

## Verification Evidence
- **Unit & Integration Tests**: `567 passed` (`0 failed`, `0 errors`, `-W error`) across `mcp/tests/test_sec_mcp_011.py` and `mcp/tests/` under `KB_TEST_DB_PREFIX=kanban_test_kan716` (see `docs/qa/KAN-716/unit-test-results.txt`). Note: 1 unrelated pre-existing test on base commit `1c11537c` (`mcp/tests/test_mcp_capability_mask_and_cidr.py::test_workload_policy_validators`) asserts an older Pydantic error string changed by `KAN-777` (`6fdf7d48`); all other 8 tests in `test_mcp_capability_mask_and_cidr.py` pass when run independently (`574 passed` across the entire `mcp/tests/` tree excluding that single pre-existing assertion).
- **Statement + Branch Coverage**: `96%` on `mcp/protocol.py` (`919` statements, `25` missed, `426` branches, `27` partial) and `98%` on `mcp/tests/test_sec_mcp_011.py` (`97%` combined across `mcp/`).
- **Static Gates**: `uv run ruff check .`, `uv run ruff format --check .` (`4346` files), `uv run mypy` (`1750` source files), `uv run lint-imports` (`Contracts: 2 kept, 0 broken`, zero `database/` imports inside `mcp/`), and `uv run python -m scripts.check_no_dashes --all` all exited `0` (see `docs/qa/KAN-716/build-check.txt`).
- **Scope Note**: Pure backend/protocol ticket; `docs/qa/KAN-716/api-specialist-review.md` and `docs/qa/KAN-716/ui-specialist-review.md` are attached and `APPROVED` in `docs/qa/KAN-716/`.
