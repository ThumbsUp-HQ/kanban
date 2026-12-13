## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/oauth.py` | `L1352-L1488, L1750-L1796, L1801-L1808` | Primary Source |
| `kanban/security/mcp_keys.py` | `L18-L28, L36-L41, L871-L880, L1066-L1105` | Primary Source |
| `kanban/tests/api/test_sec_auth_004.py` | `L1-L656` | Test |
| `kanban/tests/oauth/test_oauth_coverage.py` | `L1041-L1047, L1092-L1098, L1138-L1144` | Test |

---

# Verification Proof Packet: KAN-658 (SEC-AUTH-004)

## Summary of Fix
- **Ticket:** `KAN-658` (`[SEC-AUTH-004][CRITICAL] OAuth 2.1 Refresh Token Grant Allows Scope-Tier Escalation via resource Parameter and Skips Client Active Check`)
- **Branch:** `fix/KAN-658-oauth-refresh-scope-escalation` (branched directly from `fix/KAN-657-oauth-mcp-aal2-freshness`)
- **Root Causes Closed:**
  1. `POST /oauth/token` (`grant_type=refresh_token` in `kanban/api/v1/oauth.py`) previously failed to check `client_record is not None and client_record.status == "active"`, allowing disabled, suspended, or deleted OAuth clients to continue refreshing tokens.
  2. The `refresh_token` branch previously recomputed `scope_tier = "server"` whenever a client passed a path without a workspace segment (for example `resource=https:///mcp/agent`), escalating a workspace-scoped or project-scoped grant to global `server` tier and causing `introspect_subject_token` to clear `workspace_id=None`.
  3. `introspect_subject_token` (`kanban/security/mcp_keys.py`) previously trusted `scope_tier` from JWT claims without verifying `scope_tier` validity, audience path consistency, or the authoritative `oauth_grants` row.

## Requirement-to-Proof Traceability Matrix

| Requirement | Implementation Location | Automated Verification |
| :--- | :--- | :--- |
| Require `client_record is not None and client_record.status == "active"` in `refresh_token` grant before rotating tokens | [`kanban/api/v1/oauth.py`](../../kanban/api/v1/oauth.py#L1649-L1664) | `test_sec_auth_004_exploit_and_bypass_closure` (Vector C: `disabled`, `pending_admin_approval`, `revoked` -> `401 invalid_client`), `test_sec_auth_004_environment_and_mode_compatibility` (disabled confidential client -> `401`), `kanban/tests/oauth/test_oauth_coverage.py` |
| Enforce `resource` matching/strict narrowing within the same surface, workspace, and project scope without elevating `scope_tier` via `_resolve_refresh_target` and `_resolve_refresh_workspace` | [`kanban/api/v1/oauth.py`](../../kanban/api/v1/oauth.py#L1282-L1419), [`kanban/api/v1/oauth.py`](../../kanban/api/v1/oauth.py#L1675-L1697) | `test_sec_auth_004_authorized_happy_path_non_regression`, `test_sec_auth_004_exploit_and_bypass_closure` (Vectors A & B: `https:///mcp/agent`, `https:///mcp/`, `http://test/mcp/agent`, cross-surface, cross-workspace, cross-project -> `400 invalid_target`, zero token rotation), `test_sec_auth_004_resource_and_boundary_limits` |
| Trust-boundary enforcement in `introspect_subject_token`: validate `scope_tier`, cross-check `aud` path against `scope_tier`, and verify `oauth_grants` DB record (`surface`, `scope_tier`, `workspace_id`, `allowed_projects`) | [`kanban/security/mcp_keys.py`](../../kanban/security/mcp_keys.py#L1035-L1097) | `test_sec_auth_004_exploit_and_bypass_closure` (Vector D: spoofed `scope_tier='server'`, mismatched `aud`, unknown tier, cross-workspace, broadened `allowed_projects`, cross-surface -> `active=False`) |
| Strict non-regression, `>=95%` coverage on every touched source file, and 0 warnings on security suite | [`kanban/tests/api/test_sec_auth_004.py`](../../kanban/tests/api/test_sec_auth_004.py) | `docs/qa/KAN-658/unit-test-results.txt` (`4/4` in `test_sec_auth_004.py` `-W error`; `73/73` + `123/123` + `10/10`; `kanban/api/v1/oauth.py` `95%`, `kanban/security/mcp_keys.py` `96%`, combined `96%`) |

## Verification Evidence Index
- [`git-diff.patch`](git-diff.patch): Complete unified diff scoped strictly against `fix/KAN-657-oauth-mcp-aal2-freshness` (covers only `kanban/api/v1/oauth.py`, `kanban/security/mcp_keys.py`, `kanban/tests/oauth/test_oauth_coverage.py`, and `kanban/tests/api/test_sec_auth_004.py`).
- [`unit-test-results.txt`](unit-test-results.txt): Unedited stdout/stderr for `test_sec_auth_004.py` (`4 passed in 6.71s`, `-W error`), Batch 1 auth/MCP/boundary/workload suites (`73 passed in 56.32s`), Batch 2 OAuth/session/MFA/CSRF/validation suites (`123 passed in 65.93s`), storage contract checks (`10 passed, 1 deselected in 3.88s` against isolated socket `/tmp/kb-pgsock-bauth3`; `test_scheduled_backup_and_entrypoint_round_trip_attachments_icons_and_keyring` deselected because `_ensure_pg_client_bins` selects `docker ps` `candidates[0]` rather than isolated container `kanban-pg-test-bauth`), and combined branch+statement coverage (`kanban/api/v1/oauth.py` `95%`, `kanban/security/mcp_keys.py` `96%`, total `96%`).
- [`build-or-typecheck.txt`](build-or-typecheck.txt) and [`build-check.txt`](build-check.txt): Unedited static gate runs (`ruff check .`, `ruff format --check .` across 3792 files, `mypy` across 1584 files, `lint-imports` 2 kept / 0 broken, `check_no_dashes --all`, `EXIT_CODE=0`).
- [`contract-sample.json`](contract-sample.json): Sample authorized happy-path and rejected exploit payloads.
- [`changed-files-manifest.txt`](changed-files-manifest.txt): `sha256sum` integrity manifest verified with `sha256sum -c`.
