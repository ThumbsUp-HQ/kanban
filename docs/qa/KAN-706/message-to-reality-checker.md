## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/auth/sessions/resolver.py` | `L130-L140, L195-L207, L239-L246` | Primary Source |
| `kanban/security/ephemeral_mcp_tokens.py` | `L358-L364, L420-L426, L454-L460` | Primary Source |
| `kanban/security/mcp_keys.py` | `L752-L759, L816-L823` | Primary Source |
| `kanban/tests/api/test_sec_auth_013.py` | `L1-L540` | Test |

---

# Reality-Checker Forensic Proof Packet: KAN-706 (SEC-AUTH-013)

- **Ticket:** `KAN-706` (`[SEC-AUTH-013][HIGH] REST Bearer Resolution Accepts Ephemeral and Canary Validation Tokens Without Consuming Call Budgets`, CWE-863)
- **Branch:** `fix/KAN-706-rest-ephemeral-canary-rejection` (branched from `fix/KAN-705-oauth-uuid-failclosed` / `21cd949b` merged with `c0d3c246` at base `5edf8f1a`)
- **Diff Scoping:** `docs/qa/KAN-706/git-diff.patch` (`659` lines) is generated strictly against `5edf8f1a` and contains only `KAN-706` hunks (`kanban/auth/sessions/resolver.py`, `kanban/security/mcp_keys.py`, `kanban/security/ephemeral_mcp_tokens.py`, `kanban/tests/api/test_sec_auth_013.py`).

## Requirement-to-Proof Mapping

1. **Reject ephemeral and canary validation tokens on REST endpoints (`SessionCookieResolver._resolve_subject_token`):**
   - Implementation: `kanban/auth/sessions/resolver.py` lines 149-154 (early prefix rejection for `kb_agt_eph_*`, `kb_eat_*`, and `VALIDATION_TOKEN_PREFIX` = `kb_agt_val_*` before opening DB or calling introspection) and lines 168-173 (`intro.token_kind in ("ephemeral", "validation")` fail-closed defense-in-depth).
   - Behavior: REST `Authorization: Bearer` and `X-KB-Subject-Token` requests carrying ephemeral or canary validation tokens return `None` from `SessionCookieResolver._resolve_subject_token`, triggering HTTP `401 AUTHENTICATION_REQUIRED` in `get_principal` without falling back to ambient session cookies and without touching `calls_used` budgets.
   - Verification: `kanban/tests/api/test_sec_auth_013.py::test_authorized_happy_path_non_regression`, `test_exploit_and_bypass_closure`, `test_environment_and_mode_compatibility`, `test_resource_and_boundary_limits`.

2. **Require explicit MCP surface during validation & ephemeral introspection (`introspect_subject_token`):**
   - Implementation: `kanban/security/mcp_keys.py` lines 752-754 (requires `surface == "agent"` for `VALIDATION_TOKEN_PREFIX`) and lines 818-820 (requires `surface in ("agent", "docs")` for `kb_agt_eph_*`/`kb_eat_*`).
   - Behavior: Calls with `surface=None` (such as non-MCP callers) or unsupported surfaces (`"admin"`, `"rest"`) deterministically return `McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")`.
   - Verification: `kanban/tests/api/test_sec_auth_013.py::test_exploit_and_bypass_closure`, `test_environment_and_mode_compatibility`.

3. **Fail closed on `surface=None` inside `introspect_and_consume_ephemeral_token`:**
   - Implementation: `kanban/security/ephemeral_mcp_tokens.py` lines 361-362 (`if surface not in ("agent", "docs"): return McpIntrospectionResult(active=False, reason="SURFACE_KEY_MISMATCH")`).
   - Behavior: Eliminates `surface=None` bypass directly inside `introspect_and_consume_ephemeral_token` while preserving MCP `"agent"` and `"docs"` consuming tool calls.
   - Verification: `kanban/tests/api/test_sec_auth_013.py::test_exploit_and_bypass_closure`, `kanban/tests/security/test_ephemeral_mcp_tokens.py`.

## Test & Static Gate Verification

- **Isolated `SEC-AUTH-013` Zero-Warning Gate (`-q -W error`):** `4 passed in 3.59s`, 0 warnings (`kanban/tests/api/test_sec_auth_013.py`).
- **Storage & URL Contracts Suite (`-q`):** `11 passed` (`kanban/tests/contracts/test_storage_and_url_contracts.py`).
- **Regression & Security Suite (`-q`):** `444 passed` across `test_sec_auth_013.py`, `test_storage_and_url_contracts.py`, `test_ephemeral_mcp_tokens.py`, `test_internal_route_isolation.py`, `test_mcp_keys.py`, `test_mcp_scopable_keys.py`, `test_credential_boundary_rest.py`, `test_admin_mcp_keys_api.py`, `test_unified_mcp_keys_api.py`, `test_sec_auth_002.py`, `test_sec_auth_004.py`, `test_sec_auth_012.py`, and `kanban/tests/auth/` (isolated from pre-existing `c0d3c246` `test_sec_auth_003.py` `activate_device` `p6_45` RLS regression fixed on `main` at `69d0178e`).
- **Branch + Statement Coverage:**
  - `kanban/auth/sessions/resolver.py`: `98%` (113 statements, 1 missed, 40 branches, 2 partial)
  - `kanban/security/ephemeral_mcp_tokens.py`: `96%` (136 statements, 4 missed, 58 branches, 4 partial)
  - `kanban/security/mcp_keys.py`: `95%` (619 statements, 13 missed, 364 branches, 31 partial)
  - `kanban/tests/api/test_sec_auth_013.py`: `99%` (189 statements, 0 missed, 14 branches, 1 partial)
  - Combined: `96%` (minimum required: `95%`)
- **Static Gates (`docs/qa/KAN-706/build-or-typecheck.txt` / `build-check.txt`):**
  - `ruff check .`: passed (0 errors)
  - `ruff format --check .`: `3985 files already formatted`
  - `mypy`: `Success: no issues found in 1643 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken`
  - `python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`
- **Visual / UI:** `N/A - Non-UI Ticket (zero frontend component/style changes)`.
