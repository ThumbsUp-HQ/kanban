# Forensic Verification Proof Packet - KAN-730 (SEC-DOMAIN-001)

**Ticket:** KAN-730 (`[SEC-DOMAIN-001][CRITICAL] Read-Only, Ephemeral Script, and OBO Agent Confinement Bypass via Manual RLSContext in User Settings`)
**Branch:** `fix/KAN-730-user-settings-rls-boundary` (branched cleanly from `main` at `22393015`)

## Requirement-to-Proof Traceability Matrix

| Requirement | Implementation Location | Verified Test Proof |
| :--- | :--- | :--- |
| Use `Depends(get_rls_session)` on mutating account endpoints (`PATCH /auth/me`, `PUT/DELETE /auth/me/avatar`, `POST /auth/me/password`) with confined fallback helper | `kanban/api/v1/user_settings.py` L142-L163 (`_resolve_account_rls_session`), `update_profile`, `upload_avatar`, `_process_and_store_avatar`, `delete_avatar`, `change_password` | `kanban/tests/api/test_sec_domain_001.py` (`test_case_1_authorized_human_session_happy_path_non_regression`, `test_case_2_confined_tokens_rejected_fail_closed_zero_mutations`, `test_case_4_boundary_limits_and_transaction_rollback_safety`) |
| Reject `read_only`, `ephemeral_project_id`, OBO agent (`agent_principal_id`), MCP/boundary (`is_mcp_credential`, `credential_boundary`), non-human principals, and non-session API tokens fail-closed (`403`) | `kanban/api/v1/user_settings.py` L89-L139 (`_require_unconfined_human_session`), invoked immediately when `session` is injected (including before streaming/storing avatar bytes) and inside `_resolve_account_rls_session` | `kanban/tests/api/test_sec_domain_001.py::test_case_2_confined_tokens_rejected_fail_closed_zero_mutations` (verifies HTTP 403 across all 4 account endpoints + zero DB/credential mutations) |
| Preserve full confinement attributes (`agent_principal_id`, `ephemeral_project_id`, `read_only`, `user_access_hash`, `credential_boundary`) on read/preferences `RLSContext` construction and block confined `PATCH /users/me/preferences` | `kanban/api/v1/user_settings.py` L72-L86 (`_build_rls_context_from_principal`) used by `build_me_response`, `get_user_preferences`, `update_user_preferences`, and `_resolve_account_rls_session` | `kanban/tests/api/test_sec_domain_001.py::test_case_3_rls_context_preservation_and_read_parity`, `test_case_2_*` |

## Verification Metrics

- **Targeted SEC-DOMAIN-001 Suite (`-W error`):** `4 passed in 3.31s` (0 warnings) in `kanban/tests/api/test_sec_domain_001.py`
- **Combined User Settings + Workspaces + Achievements + RBAC Regression Suite:** `61 passed in 79.17s` across `test_sec_domain_001.py`, `test_user_personal_settings.py`, `test_agent_onboarding_preferences.py`, `test_user_avatar_fallback.py`, `test_user_project_order.py`, `test_workspaces_api.py`, `test_workspace_admin_project_rbac.py`, and `test_achievements_api.py` (recorded in `docs/qa/KAN-730/unit-test-results.txt`)
- **Statement + Branch Coverage (`--show-missing`):**
  - `kanban/api/v1/user_settings.py`: `97%` (`624 stmts, 16 miss, 182 branches, 10 partial`)
  - `kanban/tests/api/test_sec_domain_001.py`: `98%` (`172 stmts, 3 miss, 6 branches, 0 partial`)
- **All 5 Static Gates (exit 0, recorded in `docs/qa/KAN-730/build-check.txt` and `docs/qa/KAN-730/build-or-typecheck.txt`):**
  - `uv run ruff check .`
  - `uv run ruff format --check .` (3790 files already formatted)
  - `uv run mypy` (1583 source files, 0 issues)
  - `uv run lint-imports` (2 contracts kept, 0 broken)
  - `uv run python -m scripts.check_no_dashes --all`

## Proof Packet Artifacts

- `docs/qa/KAN-730/git-diff.patch` (clean unified `git diff` against `main` `22393015`)
- `docs/qa/KAN-730/unit-test-results.txt`
- `docs/qa/KAN-730/build-check.txt`
- `docs/qa/KAN-730/build-or-typecheck.txt`
- `docs/qa/KAN-730/contract-sample.json`
- `docs/qa/KAN-730/message-to-reality-checker.md`
- `docs/qa/KAN-730/changed-files-manifest.txt` (`sha256sum -c` verified)

*Visual UI screenshots: `N/A - Non-UI Ticket (zero frontend component/style changes)`. Note: `api-specialist-review.md` and `ui-specialist-review.md` require coordinator-level `invoke_subagent` invocation outside swarm-worker tool scope.*
