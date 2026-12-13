## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_43_harden_ai_provider_secret_rls.down.sql` | `L1-L62` | Migration |
| `database/migrations/sql/p6_43_harden_ai_provider_secret_rls.up.sql` | `L1-L148` | Migration |
| `database/migrations/versions/p6_43_harden_ai_provider_secret_rls.py` | `L1-L28` | Migration |
| `database/tests/migrations/test_p6_43_harden_ai_provider_secret_rls_migration.py` | `L1-L88` | Test |
| `database/tests/test_sec_dbrls_006.py` | `L1-L427` | Test |
| `kanban/ai_config/service.py` | `L1330-L1348` | Primary Source |
| `kanban/tests/security/test_ai_provider_kek_enforcement.py` | `L17-L26, L168-L218` | Test |

---

# Reality-Checker Forensic Proof Packet - KAN-786 (SEC-DBRLS-006, CWE-269)

## Summary of Changes
Additively closed `SEC-DBRLS-006` (`CWE-269`) via linear forward Alembic migration `p6_43_harden_ai_provider_secret_rls` (revising `p6_42_harden_outbox_rls_and_replay`) and a surgical probe guard in `kanban/ai_config/service.py`.

## Requirement-to-Proof Mapping

1. **Revoke `"agent-runtime"` From `kanban_app` & Provision Dedicated LOGIN Role**
   - Migration files:
     - `database/migrations/versions/p6_43_harden_ai_provider_secret_rls.py` (`down_revision = "p6_42_harden_outbox_rls_and_replay"`)
     - `database/migrations/sql/p6_43_harden_ai_provider_secret_rls.up.sql` lines 8-45
     - `database/migrations/sql/p6_43_harden_ai_provider_secret_rls.down.sql` lines 35-62
   - Implementation: Creates non-inherited dedicated `LOGIN` role `kanban_agent_runtime` (`NOINHERIT NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS`), grants `"agent-runtime"` to `kanban_agent_runtime` (`WITH SET TRUE`), dynamically revokes `"agent-runtime"` from `kanban_app` across all grantors in `pg_auth_members`, and restricts `EXECUTE` on `public.ai_provider_secret(UUID)` strictly to `"agent-runtime"` and `kanban_migrator` (revoking from `PUBLIC`, `kanban_app`, `app_rls_reader`, and `kanban_relay`).
   - Verification proof:
     - `database/tests/migrations/test_p6_43_harden_ai_provider_secret_rls_migration.py`: verifies `kanban_agent_runtime` role attributes, `pg_has_role('kanban_app', 'agent-runtime', 'MEMBER') is False`, `has_function_privilege('kanban_app', ..., 'EXECUTE') is False`, `downgrade("p6_42_harden_outbox_rls_and_replay")`, and re-upgrade parity.
     - `database/tests/test_sec_dbrls_006.py` `test_02a_kanban_app_cannot_invoke_or_assume_agent_runtime`: confirms `kanban_app` fails with `permission denied` on both direct `ai_provider_secret(:cid)` invocation and `SET LOCAL ROLE "agent-runtime"`.

2. **Harden `public.ai_provider_secret(UUID)` Workspace & Authorization Checks**
   - Implementation (`database/migrations/sql/p6_43_harden_ai_provider_secret_rls.up.sql` lines 47-140): Replaces raw `current_setting('app.workspace_id', true)` with `public.app_current_workspace_id()`, rejects NULL `p_config_id` and active `app.ephemeral_project_id`, enforces `app.credential_projects` and `app.credential_capability_mask`, and requires the caller to be either an active `svc-agent-runtime` `SERVICE_PRINCIPAL` bound to `v_caller_ws` in `public.principals` (ignoring spoofed `app.agent_runtime_principal_id` GUCs) OR an authorized admin holding `app_has_object_capability(..., 64)` / `app_principal_has_role(..., ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])`.
   - Verification proof (`database/tests/test_sec_dbrls_006.py`):
     - `test_01_authorized_agent_runtime_and_admin_access`: confirms `kanban_agent_runtime` assuming `"agent-runtime"` via `SET LOCAL ROLE "agent-runtime"` with active `svc-agent-runtime` or admin principal retrieves secrets cleanly.
     - `test_02b_ai_provider_secret_blocks_unbound_spoofed_and_low_priv_callers`: proves unbound sessions, forged `app.agent_runtime_principal_id` GUCs, `WORKSPACE_MEMBER` callers, cross-workspace principals, `DISABLED` service principals, and `app.credential_workspaces` exclusions all return 0 rows.
     - `test_03_credential_boundary_and_role_acl_parity` & `test_04_null_disabled_keyless_and_savepoint_boundaries`: prove `ephemeral_project_id`, `credential_projects`, zero `credential_capability_mask`, `app_rls_reader`/`kanban_relay` ACL exclusion, and NULL/disabled/keyless bounds.

3. **Preserve Authorized Keyless Provider Probe Behavior Under `kanban_app`**
   - Implementation (`kanban/ai_config/service.py` lines 1270-1282): `AIProviderConfigService.probe_provider()` checks `dek_kid` metadata from `ai_provider_configs` before invoking `unwrap_api_key(config_id)`, avoiding unnecessary `ai_provider_secret(:cid)` queries on keyless configs (`ollama`, etc.) when invoked from `kanban-api` as `kanban_app`.
   - Verification proof:
     - `kanban/tests/security/test_ai_provider_kek_enforcement.py` `test_case_5_probe_keyless_provider_under_kanban_app`: confirms keyless `ollama` probing succeeds under `SET LOCAL SESSION AUTHORIZATION kanban_app` while `unwrap_api_key` on a keyed config fails closed with `permission denied`.
     - `kanban/tests/api/admin/test_ai_providers_api.py` & `kanban/tests/ai_config/test_service.py`: all existing API and service tests pass without regression.

## Verification Results
- **Static Gates (`docs/qa/KAN-786/build-check.txt`, all exit 0):**
  - `uv run ruff check .`: All checks passed
  - `uv run ruff format --check .`: 3800 files already formatted
  - `uv run mypy database kanban/ai_config/service.py kanban/tests/security/test_ai_provider_kek_enforcement.py`: Success, no issues found in 315 source files
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken (1399 files, 5676 dependencies)
  - `uv run python -m scripts.check_no_dashes --all`: exit 0
  - `uv run kanban-ctl db check-migrations --static-only`: OK, All 108 migrations valid, Single head `p6_43_harden_ai_provider_secret_rls`
- **Automated Tests & Coverage (`docs/qa/KAN-786/unit-test-results.txt`):**
  - Targeted new/updated KAN-786 tests (`-q -W error`): 11/11 passed in 1.53s with zero warnings (`test_sec_dbrls_006.py`, `test_p6_43_harden_ai_provider_secret_rls_migration.py`, `test_ai_provider_kek_enforcement.py`).
  - Full verification + regression suite (`-q`): 86/86 passed in 23.22s (`test_sec_dbrls_006.py`, `test_p6_43_harden_ai_provider_secret_rls_migration.py`, `test_ai_tables.py`, `test_sec_dbrls_003.py`, `test_sec_dbrls_004.py`, `test_sec_dbrls_005.py`, `test_p1_14_rls_*`, `test_p1_17_models.py`, `test_ai_provider_kek_enforcement.py`, `test_service.py`, `test_ai_providers_api.py`).
  - Coverage: `database/tests/test_sec_dbrls_006.py` 100%, `kanban/tests/security/test_ai_provider_kek_enforcement.py` 99%, `kanban/ai_config/service.py` 96%, TOTAL 97%.
- **Specialist Reviews:** N/A (non-UI, non-API internal DBRLS migration; documented in `docs/qa/KAN-786/ui-specialist-review.md` and `docs/qa/KAN-786/api-specialist-review.md`).
