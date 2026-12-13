## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/mcp_keys.py` | `L11-L17, L43-L97, L240-L246, L297-L307, L562-L572` | Primary Source |
| `kanban/api/v1/oauth.py` | `L36-L2694` | Primary Source |
| `kanban/tests/api/test_sec_auth_003.py` | `L1-L971` | Test |
| `kanban/tests/api/test_unified_mcp_keys_api.py` | `L848-L854, L875-L885, L889-L899, L909-L919` | Test |

---

# Verification Proof Packet: KAN-657 (SEC-AUTH-003)

## Summary of Fix
- **Ticket:** `KAN-657` (`[SEC-AUTH-003][CRITICAL] Missing AAL2 Freshness, Admin Role, and mfa_pending Checks on OAuth Admin Consent and MCP Key Governance Routes`)
- **Branch:** `fix/KAN-657-oauth-mcp-aal2-freshness` (branched from `22393015`)
- **Root Causes Closed:**
  1. `GET /oauth/authorize` (`kanban/api/v1/oauth.py`) previously resolved principals via `resolver.resolve(request)` without rejecting `caller.mfa_pending`, allowing MFA-pending sessions to query and enumerate workspace project names on the consent screen.
  2. `GET /oauth/authorize`, `POST /oauth/authorize/decision`, and `POST /api/v1/oauth/device/activate` previously checked only `caller.aal_level < 2` for `surface == "admin"`, omitting `kb_auth.session_touch_aal2` / `aal2_verified_at` freshness, interactive browser session enforcement (`not is_mcp_credential and credential_boundary is None`), and administrative `role_bindings` authorization (`app_principal_has_role`).
  3. `GET /api/v1/mcp-keys?view=governance` and non-owner `DELETE /api/v1/mcp-keys/{key_id}` (`kanban/api/v1/mcp_keys.py`) previously checked only `caller.aal_level < 2` without enforcing `kb_auth.session_touch_aal2` / `aal2_verified_at` freshness or rejecting non-interactive MCP credentials.

## Requirement-to-Proof Traceability Matrix

| Requirement | Implementation Location | Automated Verification |
| :--- | :--- | :--- |
| Reject `mfa_pending` sessions on `GET /oauth/authorize` before workspace/project queries | [`kanban/api/v1/oauth.py`](../../kanban/api/v1/oauth.py#L958-L980) | `test_sec_auth_003_exploit_and_bypass_closure` (Vector A: `302 /login/mfa?next=` for HTML, `403 MFA_VERIFICATION_REQUIRED` for JSON, zero leaked project names) and `test_sec_auth_003_environment_and_mode_compatibility` (real cookie `mfa_pending=True`) |
| Enforce interactive session, AAL2 freshness (`kb_auth.session_touch_aal2` 900s idle / 14400s max + `aal2_verified_at` fallback), and admin `app_principal_has_role` check on `surface == "admin"` across `GET /oauth/authorize`, `POST /oauth/authorize/decision`, and `POST /api/v1/oauth/device/activate` (including strict `t_proj_key` vs `body.allowed_projects` parity check) | [`kanban/api/v1/oauth.py`](../../kanban/api/v1/oauth.py#L261-L327), [`kanban/api/v1/oauth.py`](../../kanban/api/v1/oauth.py#L983-L1050), [`kanban/api/v1/oauth.py`](../../kanban/api/v1/oauth.py#L1210-L1310), [`kanban/api/v1/oauth.py`](../../kanban/api/v1/oauth.py#L2962-L3040) | `test_sec_auth_003_authorized_happy_path_non_regression`, `test_sec_auth_003_exploit_and_bypass_closure` (Vectors B, C, D), `test_sec_auth_003_resource_and_boundary_limits` (`890s` pass, `905s` stale, project-scoped `S3A` vs `S3B` device approval and `allowed_projects` swap blocked) |
| Enforce interactive session and fresh AAL2 (`kb_auth.session_touch_aal2` / `aal2_verified_at` <= 900s) on MCP key governance (`GET /api/v1/mcp-keys?view=governance` and non-owner `DELETE /api/v1/mcp-keys/{key_id}`) | [`kanban/api/v1/mcp_keys.py`](../../kanban/api/v1/mcp_keys.py#L46-L92), [`kanban/api/v1/mcp_keys.py`](../../kanban/api/v1/mcp_keys.py#L298-L304), [`kanban/api/v1/mcp_keys.py`](../../kanban/api/v1/mcp_keys.py#L564-L574) | `test_sec_auth_003_exploit_and_bypass_closure` (Vectors C, D), `test_sec_auth_003_environment_and_mode_compatibility` (owner AAL1 self-revoke & `view=mine` preserved), `kanban/tests/api/test_unified_mcp_keys_api.py` (9/9 passed) |
| Strict non-regression, `>=95%` coverage on every touched source file, and 0 warnings on security suite | [`kanban/tests/api/test_sec_auth_003.py`](../../kanban/tests/api/test_sec_auth_003.py) | `docs/qa/KAN-657/unit-test-results.txt` (`4/4` in `test_sec_auth_003.py` `-W error`, 0 warnings; `kanban/api/v1/mcp_keys.py` `97%`, `kanban/api/v1/oauth.py` `95%`) |

## Verification Evidence Index
- [`git-diff.patch`](git-diff.patch): Complete unified diff scoped strictly against branch base `22393015` (covers `kanban/api/v1/oauth.py`, `kanban/api/v1/mcp_keys.py`, `kanban/tests/api/test_unified_mcp_keys_api.py`, and `kanban/tests/api/test_sec_auth_003.py`).
- [`unit-test-results.txt`](unit-test-results.txt): Unedited stdout/stderr for `test_sec_auth_003.py` and OAuth/MCP regression suites (`-W error`, 0 warnings) plus branch+statement coverage.
- [`build-or-typecheck.txt`](build-or-typecheck.txt) and [`build-check.txt`](build-check.txt): Unedited static gate runs (`ruff check .`, `ruff format --check .`, `mypy`, `lint-imports`, `check_no_dashes --all`, `check-migrations --static-only`, `EXIT_CODE=0`).
- [`contract-sample.json`](contract-sample.json): Sample authorized happy-path and rejected exploit payloads.
- [`api-specialist-review.md`](api-specialist-review.md) and [`ui-specialist-review.md`](ui-specialist-review.md): Dual Specialist Gate approvals (`APPROVED`).
- [`changed-files-manifest.txt`](changed-files-manifest.txt): `sha256sum` integrity manifest verified with `sha256sum -c`.
