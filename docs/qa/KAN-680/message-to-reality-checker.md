## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `mcp/app.py` | `L4-L18, L27-L104, L148-L154, L344-L357` | Primary Source |
| `mcp/protocol.py` | `L207-L216, L546-L588, L749-L755` | Primary Source |
| `mcp/settings.py` | `L32-L35` | Primary Source |
| `mcp/tests/test_lod_help.py` | `L504-L510, L587-L593` | Test |
| `mcp/tests/test_protocol.py` | `L326-L332` | Test |
| `mcp/tests/test_sec_mcp_004.py` | `L1-L421` | Test |

---

# KAN-680 (SEC-MCP-004) Forensic Verification Orientation

## Summary of Hardening Changes
- **Defect Closed (`SEC-MCP-004` / `CWE-1188`):** Hardened default `McpSettings`, `create_mcp_app()`, Origin DNS-rebinding enforcement, default rate-limiter wiring, and rate-limit HMAC key derivation across `mcp/settings.py`, `mcp/app.py`, and `mcp/protocol.py`:
  - **Fail-Closed Default Auth (`mcp/settings.py:L35`):** Changed `McpSettings.auth_enabled` default from `False` to `True`, ensuring default `create_mcp_app()` mounts `McpAuthMiddleware` and rejects unauthenticated callers (even with spoofed `X-KB-Subject-Token`, `X-KB-Scopes`, `X-KB-AAL-Level` headers). Callers opting into unauthenticated test harnesses must pass `auth_enabled=False` explicitly.
  - **DNS-Rebinding Origin Guard (`mcp/protocol.py:L510-L516`):** Updated `McpProtocolHandler._check_request_preconditions` so any request containing an `Origin` header (including empty `Origin`) fails closed with `403 Forbidden Origin` whenever `allowed_origins` is empty (`[]`) or does not contain the stripped `Origin`, while preserving authenticated non-browser CLI/stdio requests that omit `Origin`.
  - **Default Sliding-Window Rate Limiter Wiring (`mcp/app.py:L35-L105`, `L347-L355`):** Added `InMemorySlidingWindowRateLimiter` (bounded LRU key map with sliding-window enforcement) and `_resolve_default_rate_limiter` in `mcp/app.py`, wiring `app.state.rate_limiter` (and surface sub-apps `agent_app`, `docs_app`, `admin_app`) in `create_mcp_app()`. Reuses `kanban_app.state.rate_limiter` or builds PG/Valkey limiters via `build_rate_limiter` when backends are configured, falling back to `InMemorySlidingWindowRateLimiter`.
  - **No Static `0x01 * 32` Rate-Limit HMAC Key (`mcp/protocol.py:L183-L206`, `L482-L508`, `L752-L753`):** Replaced static `b"\x01" * 32` in `_process_valid_payload` with `_resolve_rate_limit_hmac_key`, deriving from `app.state.key_material.session_hmac_key`, `load_key_material().session_hmac_key`, or `KANBAN_SESSION_HMAC_KEY` / `KB_SESSION_HMAC_KEY` / `KB_SESSION_HMAC_KEY_B64` via `_resolve_mcp_session_hmac_key()` (`CRYP-03`), or a per-handler CSPRNG `secrets.token_bytes(32)` key cached on `_fallback_rate_limit_hmac_key`.
  - **Unauthenticated Unit Fixture Alignment:** Updated 3 explicitly unauthenticated test fixtures (`mcp/tests/test_lod_help.py:L504,L587` and `mcp/tests/test_protocol.py:L326`) to pass `auth_enabled=False`.
- Visual screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.

## Requirement-to-Proof Mapping
1. **Authorized Happy-Path Non-Regression:** `mcp/tests/test_sec_mcp_004.py::test_case_1_authorized_happy_path_non_regression` verifies default `McpSettings` (`auth_enabled=True`) + `create_mcp_app()` permits authenticated CLI/stdio requests (without `Origin`) and allowlisted browser `Origin` requests through `tools/call`.
2. **Exploit / Bypass Closure (`SEC-MCP-004`):** `mcp/tests/test_sec_mcp_004.py::test_case_2_exploit_bypass_closure_sec_mcp_004` proves: (a) spoofed `X-KB-*` headers return `401` on default `create_mcp_app()`, (b) empty `allowed_origins=[]` rejects any `Origin` header (`403 Forbidden Origin`), (c) default `app.state.rate_limiter` enforces `429 RATE_LIMITED` + `Retry-After` on bursts without manual wiring, and (d) `_resolve_rate_limit_hmac_key` never returns `b"\x01" * 32` and isolates per-handler CSPRNG keys.
3. **Environment & Mode Compatibility Parity:** `test_case_3_environment_and_mode_compatibility_parity` verifies `KB_MCP_AUTH_ENABLED=false` opt-out, `kanban_app.state.rate_limiter` reuse, `valkey_client` wiring via `build_rate_limiter`, `rate_limiter=` override, and `CRYP-03` HKDF derivation across `KB_SESSION_HMAC_KEY` and `load_key_material`.
4. **Resource, Concurrency & Boundary Limits:** `test_case_4_resource_concurrency_and_boundary_limits` verifies `InMemorySlidingWindowRateLimiter` LRU capacity eviction at `max_keys`, `reset()`, and concurrent burst enforcement via `asyncio.gather`.
5. **Static & Test Verification:**
   - All 5 static gates (`ruff check .`, `ruff format --check .`, `mypy` 1535 source files, `lint-imports` 2 kept/0 broken, `python -m scripts.check_no_dashes --all`) exited `0` (logs in `build-check.txt` and `build-or-typecheck.txt`).
   - `mcp/tests/test_sec_mcp_004.py`: 4/4 passed (`-W error`, 0 warnings, 97% cov); `kanban/tests/mcp/` + `kanban/tests/contracts/test_storage_and_url_contracts.py`: 20/20 passed; `mcp/tests/`: 514/514 passed (`mcp/settings.py` 100%, `mcp/app.py` 98%, `mcp/protocol.py` 95%, total `mcp` 96% cov). Raw logs in `unit-test-results.txt`.
