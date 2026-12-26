# Reality Checker Forensic Verification Packet - KAN-844

**Scope:** `N/A - Non-UI Ticket` (`[KB-MCP-SESSION-LRU] Evict Caller Oldest Idle MCP Session (>=10s, 0 In-Flight) at 32-Session Cap Before Returning 429 SESSION_QUOTA_EXCEEDED`).

## Turn-1 Primary Source Files

| File Path | Line Range | What to Verify |
| :--- | :---: | :--- |
| `mcp/protocol.py` | `L54-L69`, `L216-L252`, `L428-L495`, `L557-L608`, `L662-L915`, `L1173-L1275`, `L1390-L1471`, `L1605-L1665` | Exported `DEFAULT_SESSION_IDLE_EVICT_GRACE_S`, `SessionQuotaExceededError` diagnostics, `_in_flight` map + `acquire_in_flight`/`release_in_flight`/`get_in_flight_count`, `_verify_stateless_session` `token:<hex>` key, `_record_local_evicted` + `_ensure_principal_capacity` + `_move_principal_to_end` + `_recover_stateless_session`, `_resolve_and_verify_session`, `_dispatch_with_in_flight` (`StreamingResponse` & custom store safety), and `MCP_INITIALIZE_RATE_LIMIT` / `429 SESSION_QUOTA_EXCEEDED` |
| `mcp/tests/test_session_quota_idle_lru.py` | `L1-L887` | Suites 1-3 covering positive #33 eviction after touch #1 & #2 -> 404 non-resurrection, `<10s` grace & `in_flight == 1` `429` diagnostics, `StreamingResponse` lease hold & `aclose()`, `MCP_INITIALIZE_RATE_LIMIT` ordering, cross-principal isolation & zero cutoff advancement, exception/`CancelledError` cleanup, custom `SessionStore` safety, and stateless `mcss1.` recovery quota enforcement |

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
