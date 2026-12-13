## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/oauth.py` | `L77-L92, L1207-L1224, L1839-L1846` | Primary Source |
| `kanban/security/mcp_keys.py` | `L87-L114, L898-L906, L939-L951, L1041-L1049, L1103-L1113` | Primary Source |
| `kanban/tests/api/test_sec_auth_012.py` | `L1-L660` | Test |

---

# Reality-Checker Forensic Proof Packet: KAN-705 (SEC-AUTH-012)

- **Ticket:** `KAN-705` (`[SEC-AUTH-012][HIGH] Silent ValueError Suppression Widens Project-Scoped OAuth/Workload Tokens to Workspace-Wide Access`, CWE-755)
- **Branch:** `fix/KAN-705-oauth-uuid-failclosed` (branched directly from `fix/KAN-658-oauth-refresh-scope-escalation` / `947f5a2b`)
- **Diff Scoping:** `docs/qa/KAN-705/git-diff.patch` (`833` lines) is generated strictly against `fix/KAN-658-oauth-refresh-scope-escalation` and contains only `KAN-705` hunks (`kanban/api/v1/oauth.py`, `kanban/security/mcp_keys.py`, `kanban/tests/api/test_sec_auth_012.py`).

## Requirement-to-Proof Mapping

1. **Fail-closed UUID parsing on `POST /oauth/authorize/decision` (`allowed_project_id`):**
   - Implementation: `kanban/api/v1/oauth.py` lines 80-87 (`_parse_uuid_param`) and lines 1211-1221 (`oauth_authorize_decision`).
   - Behavior: Removed `contextlib.suppress(ValueError)`. Any non-empty `allowed_project_id` other than `"__ALL__"` MUST parse cleanly via `uuid.UUID(...)` or raise HTTP `400 OAuth2Error("invalid_request", "Invalid allowed_project_id UUID", 400)` without creating an authorization code or widening `allowed_projects` to `None`.
   - Verification: `kanban/tests/api/test_sec_auth_012.py::test_authorized_happy_path_non_regression`, `test_exploit_and_bypass_closure`, `test_environment_and_mode_compatibility`, `test_resource_and_boundary_limits`.

2. **Fail-closed UUID parsing on RFC 8693 `POST /oauth/token` (`policy_id`):**
   - Implementation: `kanban/api/v1/oauth.py` lines 1840-1843 (`oauth_token_endpoint`).
   - Behavior: Removed `contextlib.suppress(ValueError)`. A malformed `policy_id` form parameter raises HTTP `400 OAuth2Error("invalid_request", "Invalid policy_id UUID", 400)` rather than silently omitting the `WorkloadIdentityPolicy.id` SQL `WHERE` clause.
   - Verification: `kanban/tests/api/test_sec_auth_012.py::test_authorized_happy_path_non_regression`, `test_exploit_and_bypass_closure`, `test_resource_and_boundary_limits`.

3. **Fail-closed UUID parsing in `introspect_subject_token` (`allowed_projects`, `allowed_project_ids`, `jti`, `grant_id`):**
   - Implementation: `kanban/security/mcp_keys.py` lines 90-108 (`_parse_optional_uuid_claim`, `_parse_uuid_list_claim`) wired into `introspect_subject_token` at lines 897-899 (`jti`), 939-941 (workload `allowed_project_ids`/`allowed_projects`), 1007-1009 (`grant_id`), and 1072-1074 (OAuth `allowed_projects`/`allowed_project_ids`).
   - Behavior: Removed `contextlib.suppress(ValueError)` on all 4 paths and removed the silent non-UUID key fallback in the workload claim loop. Any malformed, non-list, or empty `allowed_projects`/`allowed_project_ids` entry or malformed `jti`/`grant_id` claim deterministically returns `McpIntrospectionResult(active=False)` rather than leaving `allowed_projects=None` or bypassing grant/revocation lookups.
   - Verification: `kanban/tests/api/test_sec_auth_012.py::test_exploit_and_bypass_closure`, `test_environment_and_mode_compatibility`, `test_resource_and_boundary_limits`.

## Test & Static Gate Verification

- **Isolated `SEC-AUTH-012` Zero-Warning Gate (`-q -W error`):** `4 passed in 3.63s`, 0 warnings (`kanban/tests/api/test_sec_auth_012.py`).
- **Storage & URL Contracts Suite (`-q`):** `11 passed` (`kanban/tests/contracts/test_storage_and_url_contracts.py`).
- **Full OAuth + MCP Keys + Security + Auth Regression Suite (`-q`):** `515 passed` across `test_sec_auth_012.py`, `test_storage_and_url_contracts.py`, `kanban/tests/oauth/`, `test_admin_mcp_keys_api.py`, `test_unified_mcp_keys_api.py`, `test_ephemeral_mcp_tokens.py`, `test_mcp_keys.py`, `test_mcp_scopable_keys.py`, `test_credential_boundary_rest.py`, `test_sec_auth_002.py`, `test_sec_auth_003.py`, `test_sec_auth_004.py`, and `kanban/tests/auth/`.
- **Branch + Statement Coverage:**
  - `kanban/api/v1/oauth.py`: `96%` (1084 statements, 35 missed, 358 branches, 24 partial)
  - `kanban/security/mcp_keys.py`: `95%` (615 statements, 12 missed, 360 branches, 33 partial)
  - `kanban/tests/api/test_sec_auth_012.py`: `99%` (219 statements, 0 missed, 10 branches, 1 partial)
  - Combined: `96%` (minimum required: `95%`)
- **Static Gates (`docs/qa/KAN-705/build-or-typecheck.txt` / `build-check.txt`):**
  - `ruff check .`: passed (0 errors)
  - `ruff format --check .`: `3794 files already formatted`
  - `mypy`: `Success: no issues found in 1585 source files`
  - `lint-imports`: `Contracts: 2 kept, 0 broken`
  - `python -m scripts.check_no_dashes --all`: `EXIT_CODE=0`
- **Visual / UI:** `N/A - Non-UI Ticket (zero frontend component/style changes)`.
