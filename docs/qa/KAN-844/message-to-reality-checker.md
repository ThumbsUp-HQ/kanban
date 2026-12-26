# Reality Checker Forensic Verification Packet - KAN-844

**Scope:** `N/A - Non-UI Ticket` (`[KB-MCP-SESSION-LRU] Evict Caller Oldest Idle MCP Session (>=10s, 0 In-Flight) at 32-Session Cap Before Returning 429 SESSION_QUOTA_EXCEEDED`).

## 1. Core Non-QA Source & Test Files (`repo_read_file(path, start_line, end_line)`)

| File Path | Start Line | End Line | What to Verify |
| :--- | :---: | :---: | :--- |
| `mcp/protocol.py` | 54 | 69 | Exported `DEFAULT_SESSION_IDLE_EVICT_GRACE_S` in `__all__` |
| `mcp/protocol.py` | 216 | 252 | `DEFAULT_MAX_SESSIONS_PER_PRINCIPAL = 32`, `DEFAULT_SESSION_IDLE_EVICT_GRACE_S = 10.0`, and `SessionQuotaExceededError` structured diagnostics (`limit`, `in_flight_count`, `recent_grace_count`, `retry_after_seconds`) with backward-compatible defaults |
| `mcp/protocol.py` | 428 | 495 | `min_idle_evict_grace_s` parameter, `_in_flight` map, `acquire_in_flight`, `release_in_flight` (pops key at `<= 0`, never negative), and `get_in_flight_count` |
| `mcp/protocol.py` | 557 | 608 | `_verify_stateless_session` derives `principal_key = f"token:{tok_bytes.hex()}"` when `payload["t"]` is present unless `principal_key` is already provided from principal context |
| `mcp/protocol.py` | 662 | 915 | `_record_local_evicted` (prunes entries older than `_stateless_max_age_s` and caps capacity to `max(max_sessions * 4, 65_536)` without touching `_record_tombstone` or `_stateless_revocation_cutoff_iat`), `_ensure_principal_capacity` (oldest-first same-principal scan requiring `in_flight == 0` and `(now - last_seen_s) >= min_idle_evict_grace_s`), `_move_principal_to_end` in both `get_session` and `touch_session`, and `_recover_stateless_session` quota enforcement |
| `mcp/protocol.py` | 1173 | 1275 | `_resolve_and_verify_session` peeks `InMemorySessionStore` before surface/token/scope checks and activates via `get_session(session_id, principal_key=...)`, returning `404` if stateless recovery hits per-principal quota |
| `mcp/protocol.py` | 1390 | 1471 | `_dispatch_with_in_flight` guarded by `isinstance(self.session_store, InMemorySessionStore)` (preserving `_CustomStore` / `_MinimalStore` safety), wrapping non-streaming responses and `StreamingResponse.body_iterator` with `finally: release_in_flight(session_id)` |
| `mcp/protocol.py` | 1605 | 1665 | `MCP_INITIALIZE_RATE_LIMIT` enforced strictly before `_create_bounded_session()`, and RFC 7807 `429 SESSION_QUOTA_EXCEEDED` JSON diagnostics + `Retry-After` header with zero `Mcp-Session-Id` or token/session leakage |
| `mcp/tests/test_session_quota_idle_lru.py` | 1 | 910 | Suites 1-3 covering positive #33 eviction after touch #1 & #2 -> 404 non-resurrection, `<10s` grace & `in_flight == 1` `429` diagnostics, `StreamingResponse` lease hold & `aclose()`, `MCP_INITIALIZE_RATE_LIMIT` ordering, cross-principal isolation & zero cutoff advancement, exception/`CancelledError` cleanup, custom `SessionStore` safety, and stateless `mcss1.` recovery quota enforcement |

## 2. Summary of Proof & Specialist Reviews

- **Specialist Reviews:** Approved in `api-specialist-review.md` and `ui-specialist-review.md` (pre-approved backend-architect, security-engineer, and ux-architect specification; post-build specialist review artifacts attached alongside this packet).
- **Tests & Coverage (`docs/qa/KAN-844/unit-test-results.txt`):**
  - `31 passed in 3.63s` under `pytest -W error` across `test_session_quota_idle_lru.py`, `test_sec_mcp_005.py`, `test_sec_mcp_011.py`, and `test_protocol.py` (`0` warnings, `0` failures).
  - `mcp/protocol.py`: `90%` overall statement+branch coverage across all 1023 statements / 466 branches (100% of new session idle-LRU, `_record_local_evicted`, `_in_flight`, `StreamingResponse` wrapper, stateless recovery quota, and `429` diagnostic lines covered); `mcp/tests/test_session_quota_idle_lru.py`: `98%`.
  - Broader non-DB MCP security & protocol regression suite (`10` test files): `74 passed in 1.45s` under `pytest -W error`.
- **Static Checks & Layer Boundaries (`docs/qa/KAN-844/build-check.txt`):**
  - `uv run ruff check mcp`: `All checks passed!`
  - `uv run ruff format --check mcp`: `149 files already formatted`
  - `uv run mypy mcp`: `Success: no issues found in 147 source files`
  - `uv run lint-imports`: `Contracts: 2 kept, 0 broken.` (`mcp` forbidden from importing `database` kept)
  - `uv run python -m scripts.check_no_dashes --all`: exited `0` (zero forbidden em/en-dashes).
- **Real HTTP Contract Sample (`docs/qa/KAN-844/contract-sample.json`):** Captures live ASGI HTTP responses for (a) #33 `initialize` `200`, (b) `404` probe on evicted session #2, and (c) `429 SESSION_QUOTA_EXCEEDED` diagnostic JSON + `Retry-After: 4` with `has_mcp_session_id: false`.
- **Screenshots:** `N/A - Non-UI Ticket`.
