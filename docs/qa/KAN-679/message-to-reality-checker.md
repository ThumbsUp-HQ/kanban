## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/oauth/jwt.py` | `L105-L158, L180-L190` | Primary Source |
| `kanban/security/mcp_keys.py` | `L12-L1013` | Primary Source |
| `mcp/auth.py` | `L14-L20, L289-L452, L624-L644, L711-L722` | Primary Source |
| `mcp/tests/agent/test_sec_mcp_002.py` | `L426-L444` | Test |
| `mcp/tests/agent/test_sec_mcp_003.py` | `L1-L739` | Test |
| `mcp/tests/test_workload_jwt_auth.py` | `L16-L31, L129-L170` | Test |

---

# KAN-679 (SEC-MCP-003) Forensic Verification Orientation

## Turn-1 Mandatory Primary Source Files (Read Directly via `repo_read_file`)

| Primary Repository File | Role in `KAN-679` (`SEC-MCP-003`) |
| :--- | :--- |
| `mcp/auth.py` | Removes unchecked workload JWT fast-path in `McpAuthMiddleware.__call__`, enforces `_resolve_jwt_expected_origin` + `_validate_bearer_jwt`, and routes all Bearer JWTs through `/internal/v1/mcp/introspect` |
| `kanban/oauth/jwt.py` | Enforces `require_issuer` and `require_audience` in `_validate_issuer_and_audience` and `verify_access_token` |
| `kanban/security/mcp_keys.py` | Enforces issuer/origin/surface checks, blocks workload tokens on `admin`, requires valid UUID `jti`, and checks `check_oauth_token_status` JTI revocation in `introspect_subject_token` |
| `mcp/tests/agent/test_sec_mcp_003.py` | Positive, exploit-closure (`jti_revoked`, `aud`, `iss`, `Host` spoofing, `admin` block), mode parity, and 20-way concurrency tests |
| `mcp/tests/test_workload_jwt_auth.py` | Workload JWT introspection regression tests (7/7 passing) |
| `mcp/tests/agent/test_sec_mcp_002.py` | Surface audience binding regression tests (5/5 passing) |

## Summary of Hardening Changes
- **Defect Closed (`SEC-MCP-003` / `CWE-613`):** Eliminated the local workload JWT fast-path dispatch bypass in `McpAuthMiddleware.__call__` and closed the issuer, audience, surface, and JTI revocation bypasses across `mcp/auth.py`, `kanban/security/mcp_keys.py`, and `kanban/oauth/jwt.py`.
- **Route All Workload & OAuth JWTs Through `/internal/v1/mcp/introspect`:**
  - `mcp/auth.py:L292-L460`, `L631-L725`: Replaced the unverified workload fast-path with `_validate_bearer_jwt` + full routing through `IntrospectionCache` (default 15s TTL clamped to remaining token `exp`) and `POST /internal/v1/mcp/introspect`.
  - `_resolve_jwt_expected_origin` (`mcp/auth.py:L317-L370`) always resolves a non-empty origin from `KB_PUBLIC_ORIGIN` / `KANBAN_PUBLIC_ORIGIN` / `KB_PUBLIC_BASE_URL` / `KANBAN_PUBLIC_BASE_URL`, or trusted proxy / local test host / configured `allowed_origins` / `kanban_api_base_url` (never `None` and ignoring spoofed untrusted `Host` headers).
  - Workload JWTs (`token_kind == "workload"`) MUST pass non-empty `expected_issuer`, exact `expected_surface_url` (`{expected_origin}/mcp/{surface}`), allowed surface (`agent` or `docs` only, never `admin`), and valid UUID `jti` BEFORE cache lookup or `/internal/v1/mcp/introspect`, and then MUST pass active DB introspection (`jti_revoked` lookup).
- **JWT Verifier Strictness (`kanban/oauth/jwt.py`):**
  - `_validate_issuer_and_audience` + `verify_access_token` (`kanban/oauth/jwt.py:L108-L190`): Added `require_issuer` and `require_audience` fail-closed guards and rejected empty/whitespace `expected_issuer` or `expected_surface_url` strings and non-`str` / empty `iss` and `aud` claims.
- **Database Introspection Defense-in-Depth (`kanban/security/mcp_keys.py`):**
  - `introspect_subject_token` (`kanban/security/mcp_keys.py:L713-L985`): Added optional `expected_issuer` and `expected_surface_url` parameters, enforced configured `*_PUBLIC_*` issuer and workload audience URL origin+surface checks, blocked workload tokens on non-(`agent`, `docs`) surfaces, rejected workload tokens lacking a valid UUID `jti` instead of skipping `check_oauth_token_status`, preserved non-UUID human project keys alongside UUID `allowed_project_ids`, and set `key_id=jti_uuid` for cache eviction.
- **Test Harness Alignment:**
  - Updated `_dummy_transport` in `mcp/tests/test_workload_jwt_auth.py` and the mock introspection response in `mcp/tests/agent/test_sec_mcp_002.py:L426-L438` so valid workload JWT fixtures simulate `/internal/v1/mcp/introspect` rather than relying on the deleted fast-path bypass.
- **Specialist Gate Sign-Off:** Both `docs/qa/KAN-679/api-specialist-review.md` (`backend-architect`, `APPROVED`) and `docs/qa/KAN-679/ui-specialist-review.md` (`ui-designer`, `APPROVED`) are completed and committed. Visual screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.

## Requirement-to-Proof Mapping
1. **Non-disruptive happy-path parity:** `mcp/tests/agent/test_sec_mcp_003.py::test_case_1_authorized_happy_path_non_regression`, `mcp/tests/test_workload_jwt_auth.py` (7/7), `mcp/tests/agent/test_sec_mcp_002.py` (5/5), and `kanban/tests/oauth/` + `test_workload_oidc_exchange.py` + `test_mcp_keys.py` + `test_mcp_scopable_keys.py` + `test_admin_mcp_keys_api.py` (141/141).
2. **Exploit / bypass closure (`SEC-MCP-003`):** `mcp/tests/agent/test_sec_mcp_003.py::test_case_2a_middleware_jwt_revocation_aud_iss_bypass_closure` and `test_case_2b_direct_verify_and_introspect_bypass_closure` prove fail-closed rejection of `jti_revoked=True`, mismatched `aud` origins/surfaces, wrong/missing `iss` with unset `*_PUBLIC_*` env vars, untrusted `Host` spoofing, missing/non-UUID `jti`, and `admin` workload tokens.
3. **Environment & mode compatibility parity:** `test_case_3_environment_and_mode_compatibility_parity` verifies `mtls` trusted proxy forwarding, `standalone_inprocess`, `allowed_origins`, and Origin-less CLI/stdio requests.
4. **Resource, concurrency & boundary limits:** `test_case_4_resource_concurrency_and_boundary_limits` verifies 15s `IntrospectionCache` reuse + revocation after expiry, `503 UPSTREAM_UNAVAILABLE` on missing client, and 20-way concurrent mixed valid/revoked workload JWT execution.
5. **Static & contract verification:**
   - `ruff check .`, `ruff format --check .`, `mypy` (1534 source files), `lint-imports` (2 kept, 0 broken), `python -m scripts.check_no_dashes --all` all exited `0` (logs in `build-check.txt` and `build-or-typecheck.txt`).
   - `mcp/tests/agent/test_sec_mcp_003.py`: 5/5 passed (`-W error`, 0 warnings); `kanban/tests/contracts/test_storage_and_url_contracts.py`: 11/11 passed; `mcp/tests/`: 510/510 passed (`mcp/auth.py` 97% cov, `test_sec_mcp_003.py` 98% cov, `test_workload_jwt_auth.py` 97% cov, `test_sec_mcp_002.py` 100% cov); Kanban security/OAuth/API suite: 141/141 passed (`kanban/oauth/jwt.py` 98% cov; all modified branches in `kanban/security/mcp_keys.py` exercised). Raw logs in `unit-test-results.txt`.
