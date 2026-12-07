# API Specialist Review - KAN-793

- **Ticket:** `KAN-793` - `[SEC-RLTIME-003][HIGH] WebSocket Origin Allowlist Bypass Enabling Same-Site and Localhost CSWSH in Production`
- **Commit:** `37b532f2` (merged on `main`)
- **Reviewer:** `backend-architect` (API Specialist Gate)
- **Verdict:** **APPROVED**

## Executive Summary

Commit `37b532f2` cleanly closes `SEC-RLTIME-003` (`CWE-346`) in `kanban/api/ws.py`, eliminating Cross-Site WebSocket Hijacking (CSWSH) via missing `Origin` headers, `localhost`/`127.0.0.1`/`[::1]`/`testserver` origins in production, same-host different-port origins, and spoofed `Host`-header matching in standalone mode, while preserving full standalone/development and ASGI test parity.

## Technical Audit

### 1. Strict Origin & Host Normalization
- **File:** `kanban/api/ws.py` (`L132-L194`)
- **Verified Implementation:**
  - `_normalize_host` (`L132-L139`) normalizes casing, whitespace, and IPv6 brackets (e.g., `"[::1]"` -> `"::1"`).
  - `_parse_host_header` (`L142-L157`) parses HTTP `Host` headers into `(normalized_host, explicit_port_or_none)` and rejects whitespace, `/`, `@`, userinfo, and invalid ports fail-closed.
  - `_normalized_port` (`L160-L168`) resolves explicit ports or canonical defaults (`https -> 443`, `http -> 80`).
  - `_parse_origin_parts` (`L171-L193`) rejects UTF-16 lone surrogates (`contains_lone_surrogates`), whitespace, non-`http`/`https` schemes, userinfo, path, query, fragment, and invalid ports, returning `(scheme, normalized_host, normalized_port)`.

### 2. Fail-Closed Production Origin Enforcement & Standalone Allowlist Parity
- **File:** `kanban/api/ws.py` (`L196-L272`, `L318-L320`)
- **Verified Implementation:**
  - `is_origin_allowed` (`L237-L272`):
    - Rejects missing, empty, or whitespace-only `Origin` headers in `production` (`L244-L251`) and rejects non-string values (`L246-L247`).
    - Parses `settings.public_origin or settings.public_base_url` into `(target_scheme, target_host, target_port)` (`L257-L267`), failing closed to `None` on malformed configuration.
    - In `production`, enforces exact tuple equality `target_parts is not None and origin_parts == target_parts` (`L269-L270`), blocking `localhost`, `127.0.0.1`, `[::1]`, `testserver`, scheme mismatches, and same-host different-port origins (e.g., `:8443` vs `:443`).
  - `_is_standalone_origin_allowed` (`L196-L234`):
    - Permits normalized `standalone_cleartext_hosts` (including `::1`) and `testserver` strictly in non-production modes (`L204-L208`).
    - Permits configured `target_parts` matches respecting `block_cleartext_http` (`L210-L217`).
    - Restricts `request_host` matching to hosts explicitly present in `standalone_allowed_hosts` (`cleartext_hosts | {"testserver"} | configured public_origin/public_base_url hosts`), matching host and port while honoring `block_cleartext_http` (`L219-L234`), closing arbitrary spoofed `Host` bypasses.
  - `handle_ws_connection` (`L318-L320`) executes `is_origin_allowed` prior to `websocket.accept()` and session cookie authentication, closing rejected handshakes with `WS_CLOSE_ORIGIN_MISMATCH` (`4403`).

### 3. Wire Contract & Regression Compatibility
- WebSocket frame schemas (`PingFrame`, `PongFrame`, `SubscribeFrame`, `UnsubscribeFrame`), close codes (`4403` / `4401`), and standalone/development loopback workflows remain unchanged.
- Existing production-mode ASGI tests (`test_hub_unit.py`, `test_ws_hub.py`) were minimally updated to send the valid `Origin: https://kanban.example` header matching their production `Settings`.

## Verification Proof Audit

- **Targeted & Regression Suites (`docs/qa/KAN-793/unit-test-results.txt`, `EXIT_CODE=0`):**
  - `kanban/tests/realtime/test_sec_rltime_003.py` + full `kanban/tests/realtime/` suite: **94 passed in 82.08s**.
- **Code Coverage (`docs/qa/KAN-793/unit-test-results.txt`):**
  - `kanban/api/ws.py`: `284` stmts (`6` miss), `106` branches (`7` partial) -> **97%** (exceeds `>=95%` mandate).
  - `kanban/tests/realtime/test_sec_rltime_003.py`: `104` stmts, `6` branches -> **100%**.
  - Combined total: `388` stmts, `112` branches -> **97%**.
- **Static & Quality Gates (`docs/qa/KAN-793/build-check.txt`, `EXIT_CODE=0`):**
  - `ruff check .`: `All checks passed!`
  - `ruff format --check .`: `3790 files already formatted`
  - `mypy`: `Success: no issues found in 1583 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken` (`1394 files, 5670 dependencies`)
  - `check_no_dashes --all`: passed.

## Final Verdict

**APPROVED** - Commit `37b532f2` cleanly closes `SEC-RLTIME-003` (`KAN-793`) with strict production scheme/host/port Origin validation, explicit standalone Host allowlisting, `97%` coverage, and clean static gates.
