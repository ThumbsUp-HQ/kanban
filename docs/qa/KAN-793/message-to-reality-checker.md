## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/ws.py` | `L5-L11, L129-L275` | Primary Source |
| `kanban/tests/realtime/test_hub_unit.py` | `L600-L1277` | Test |
| `kanban/tests/realtime/test_sec_rltime_003.py` | `L1-L310` | Test |
| `kanban/tests/realtime/test_ws_hub.py` | `L80-L86` | Test |

---

# Reality-Checker Forensic Orientation: KAN-793 (SEC-RLTIME-003)

## Summary of Additive Security Hardening (`CWE-346`)
- **Strict Production Origin & Normalized Port Verification (`kanban/api/ws.py`):**
  - Added `_normalize_host`, `_parse_host_header`, `_normalized_port`, `_parse_origin_parts`, and `_is_standalone_origin_allowed` supporting `is_origin_allowed`.
  - In `deployment_mode == "production"`: rejects missing/empty/whitespace/non-string `Origin` headers; rejects `standalone_cleartext_hosts` (`localhost`, `127.0.0.1`, `::1`) and `testserver` even if configured in `standalone_cleartext_hosts`; requires exact scheme, normalized host, and normalized port equality (e.g. `https` -> `443`) against `settings.public_origin` / `settings.public_base_url` (closing same-host different-port CSWSH like `https://kanban.example:8443`).
  - Rejects Origin userinfo (`user@`), non-empty paths/queries/fragments, non-HTTP schemes, invalid ports, and lone surrogates fail-closed (`4403 ORIGIN_MISMATCH` before `websocket.accept()` and session auth).
- **Standalone Mode & Explicit Host Allowlist Binding (`kanban/api/ws.py`):**
  - Normalizes IPv6 brackets (`'[::1]'` -> `'::1'`) across `standalone_cleartext_hosts` and preserves loopback/testserver origins in `standalone`/non-production mode while rejecting spoofed `Host`-matched origins outside the explicit allowlist of configured hosts (`standalone_cleartext_hosts | {public_origin, public_base_url} | {"testserver"}`), and enforces port & `block_cleartext_http` checks.
- **Test Alignment (`test_hub_unit.py`, `test_ws_hub.py`, `test_sec_rltime_003.py`):**
  - Updated stale production missing-Origin/localhost assertions in `test_hub_unit.py` and missing Origin in `test_ws_hub.py:test_handshake_unauthenticated_rejects_with_4401`, and added `kanban/tests/realtime/test_sec_rltime_003.py` covering all 4 mandatory test cases.

## Proof Artifacts in `docs/qa/KAN-793/`
- `git-diff.patch`: Unified diff scoped strictly to `KAN-793` against `22393015`.
- `unit-test-results.txt`: Raw `-W error` pytest output (94 passed, 0 failed, 0 warnings across `test_sec_rltime_003.py` and `kanban/tests/realtime/`; `ws.py` 97%, `test_sec_rltime_003.py` 100%, total 97% statement+branch coverage).
- `build-check.txt` / `build-or-typecheck.txt`: Raw outputs of `ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, and `python -m scripts.check_no_dashes --all` (all exit 0).
- `contract-sample.json`: Canonical authorized vs. rejected CSWSH contract examples. Screenshots: N/A - Non-UI Ticket.
- `changed-files-manifest.txt`: SHA-256 integrity manifest verified via `sha256sum -c`.
