## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `kanban/api/v1/user_settings.py` | `L14-L1589` | Primary Source |
| `kanban/tests/achievements/test_achievements_api.py` | `L1004-L1010` | Test |
| `kanban/tests/api/test_agent_onboarding_preferences.py` | `L388-L394, L588-L594` | Test |
| `kanban/tests/api/test_sec_domain_001.py` | `L1-L617` | Test |

---

# Forensic Verification Proof Packet - KAN-730 (SEC-DOMAIN-001)

**Ticket:** KAN-730 (`[SEC-DOMAIN-001][CRITICAL] Read-Only, Ephemeral Script, and OBO Agent Confinement Bypass via Manual RLSContext in User Settings`)
**Branch:** `subagent-KAN-730-Branch-Remediator-self-97e964f6` (branched from `050b5936`, with full KAN-730 diff captured against pre-KAN-730 parent commit `b239bc4d`)

## Gate Veto Remediation Summary

1. **Unified `_require_unconfined_human_session` Across All Mutating Routes in `kanban/api/v1/user_settings.py`:**
   - Removed the weaker manual confinement check (`read_only`, `ephemeral_project_id`, `agent_principal_id` only) from `update_user_preferences` (`PATCH /api/v1/users/me/preferences`) and replaced it with unconditional `_require_unconfined_human_session(principal)` enforcement at handler entry.
   - Wired `session: Annotated[AsyncSession | None, Depends(get_rls_session)] = None` into `update_user_preferences` (and `get_user_preferences`) with shared `_load_user_preferences_state` and `_persist_user_preferences_state` helpers, eliminating manual `RLSContext` construction on HTTP request paths while keeping direct `session_factory` fallback parity for unit tests.
   - Audited all remaining mutating endpoints in `kanban/api/v1/user_settings.py` (`PATCH /auth/me`, `PUT /auth/me/avatar`, `DELETE /auth/me/avatar`, `POST /auth/me/password`, `PATCH /users/me/preferences`, `PUT /users/me/project-order`) and added `_require_unconfined_human_session(principal)` to `put_user_project_order` (`PUT /users/me/project-order`) as well so zero weaker or unguarded mutating routes remain.
2. **Expanded Negative Exploit & Positive Regression Tests (`kanban/tests/api/test_sec_domain_001.py`):**
   - `test_case_1_authorized_human_session_happy_path_non_regression`: verifies authorized interactive human sessions succeed across `PATCH /auth/me`, `PUT /auth/me/avatar`, `DELETE /auth/me/avatar`, `POST /auth/me/password`, `PATCH /users/me/preferences` (both `"session"` scope and `session_id + "user"` scope), and `PUT /users/me/project-order`.
   - `test_case_2_confined_tokens_rejected_fail_closed_zero_mutations`: exercises all 9 hostile/confined credential vectors (`read_only=True`, `ephemeral_project_id`, `agent_principal_id` OBO, `is_mcp_credential=True`, confined `credential_boundary`, `principal_type="AGENT"`, `principal_type="SERVICE_PRINCIPAL"`, non-session `token_scopes=("write",)` with `session_id=None`, and non-session `token_scopes=("user",)` with `session_id=None`) against ALL 6 mutating endpoints (`PATCH /auth/me`, `PUT/DELETE /auth/me/avatar`, `POST /auth/me/password`, `PATCH /users/me/preferences`, `PUT /users/me/project-order`) and asserts HTTP `403` plus zero DB mutations across `principals`, `local_admin_credentials`, and `user_preferences`.
   - `test_case_4_boundary_limits_and_transaction_rollback_safety`: additionally verifies direct Python invocation of `update_user_preferences` with `is_mcp_credential=True`, `credential_boundary`, and non-session `token_scopes=("write",)` fails closed with `403` before opening any DB session.

## Verification Metrics

- **Targeted `test_sec_domain_001.py` (`-W error -q`):** `4 passed in 2.99s` (0 warnings)
- **Full `kanban/tests/api/` Suite (`-n 2 --dist=loadscope -q`):** `942 passed in 231.76s` (0 failures)
- **Combined 8-Module Regression + Coverage Suite (`-W error -q`):** `61 passed in 58.06s` (0 warnings) across `test_sec_domain_001.py`, `test_user_personal_settings.py`, `test_agent_onboarding_preferences.py`, `test_user_avatar_fallback.py`, `test_user_project_order.py`, `test_workspaces_api.py`, `test_workspace_admin_project_rbac.py`, and `test_achievements_api.py` (recorded in `docs/qa/KAN-730/unit-test-results.txt`)
- **Statement + Branch Coverage (`--show-missing`):**
  - `kanban/api/v1/user_settings.py`: `97%` (`640 stmts, 17 miss, 186 branches, 11 partial`)
  - `kanban/tests/api/test_sec_domain_001.py`: `98%` (`194 stmts, 3 miss, 6 branches, 0 partial`)
  - Total: `97%` (`834 stmts, 20 miss, 192 branches, 11 partial`)
- **All 5 Static Gates (exit 0, recorded in `docs/qa/KAN-730/build-check.txt`):**
  - `ruff check .`
  - `ruff format --check .` (4169 files already formatted)
  - `mypy` (1694 source files, 0 issues)
  - `lint-imports --no-cache` (2 contracts kept, 0 broken)
  - `python -m scripts.check_no_dashes --all` (0 violations)

*Visual UI screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`.*
