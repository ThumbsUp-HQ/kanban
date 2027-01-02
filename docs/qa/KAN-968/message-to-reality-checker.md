# KAN-968 Reality Checker Verification Packet (Round 3)

Ticket: `KAN-968` (`[SEC-RBACRLS-001] Harden RLS GUC Helpers, Drop Email Auto-Merge on Workspace Switch, and Fix ERA Triggers`)
Branch: `fix/kan968-r2` (rebased onto `main` `458811a16b1b07657126d91d6a87a3e24840cdae`)
Migration introduced by KAN-968: `p6_71_harden_rls_gucs_switch_and_era` (revises `p6_70_wire_agent_runtime_secret_role`)
Current single migration head on `main`: `p6_72_customizable_rework_breaker_bounds` (chaining from `p6_71_harden_rls_gucs_switch_and_era`)
UI Review: `docs/qa/KAN-968/ui-specialist-review.md` (`N/A - Non-UI Database/RLS Security Ticket`)
API/Security Review: `docs/qa/KAN-968/api-specialist-review.md` (left intact for fresh replacement by `Wave Security Engineer` against merged HEAD)

## Turn-1 Primary Source Slices (Pass `start_line` / `end_line` to `repo_read_file`)

1. `docs/qa/KAN-968/primary-source-excerpts.md` (`start_line=1, end_line=110`): Verbatim ERA trigger hardening (`SECURITY DEFINER`, `OWNER TO kanban_migrator`, `SET search_path = pg_catalog, public, kb_auth`, revoked `PUBLIC`/runtime `EXECUTE`) and stale `allow_mask` purge (`DELETE FROM public.effective_resource_access WHERE workspace_id = p_workspace_id` via `role_bindings_era_refresh_aiud` iterating all workspaces on `SERVER_ADMIN` changes).
   - Underlying `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` ranges: `L1234-L1250`, `L1726-L1763`, `L1808-L1810`, `L1842-L1844`, `L1860-L1862`, `L1878-L1880`, `L1896-L1898`, `L2024-L2026`, `L2053-L2072`.
2. `docs/qa/KAN-968/force-rls-catalog.txt` (`start_line=1, end_line=47`): Standalone raw PG16 `psql` catalog proof:
   - `alembic_version`: `p6_72_customizable_rework_breaker_bounds`
   - `109` total tables in `public` and `kb_auth` (`relkind='r'`), `107` with `FORCE RLS`, only `2` non-RLS metadata tables (`alembic_version`, `link_type_matrix`).
   - All `16` hardened `SECURITY DEFINER` trigger/helper functions show `prosecdef=t`, `proowner=kanban_migrator`, pinned `proconfig`, and `pub_exec=f app_exec=f rdr_exec=f relay_exec=f agent_exec=f`.
3. `docs/qa/KAN-968/primary-source-excerpts.md` (`start_line=111, end_line=266`):
   - `L111-L130`: `git diff --stat 047e3fcd91da437fafca33d56774a394000d7dde..HEAD` across `p6_38/p6_40/p6_45/p6_57/p6_69/p6_70` (`versions/` and `sql/`) confirming `0` modifications (`EXIT=0`).
   - `L131-L178`: `public.app_try_parse_uuid(TEXT)` (`IMMUTABLE PARALLEL SAFE`, `up.sql:L24-L65`).
   - `L179-L221`: Rollback path (`down.sql:L1-L54`, `L1610-L1630`).
   - `L222-L266`: `kanban/security/lemmas/rls_prover.py` (`L1815-L1831`, `L2426-L2468`) and `database/session.py` (`L187-L196`).
4. `docs/qa/KAN-968/unit-test-results.txt` (`start_line=1, end_line=98`):
   - `pytest -W error -v database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py database/tests/test_p1_14_rls_catalog.py database/tests/test_p1_17_models.py`: `14 passed in 14.67s`, `PYTEST_EXIT=0`.
   - `kanban-ctl lemmas verify --include-rls --require-equivalence-probes`: `Lemmas: 39/39 PROVEN | Canaries killed: 50/50 | DRT samples: 2048 (mismatches: 0) | RLS (catalog_and_equivalence_probes): PROVEN (all_proven=True) | Overall: PASS (exit_code=0)`.
   - `pytest -W error -v kanban/tests/contracts/test_storage_and_url_contracts.py` (isolated `pgvector/pgvector:pg16`, torn down after): `11 passed in 50.03s`, `CONTRACTS_EXIT=0`.
5. `docs/qa/KAN-968/build-check.txt` (`start_line=1, end_line=45`): `ruff check`, `ruff format --check`, `mypy`, `lint-imports`, `scripts.check_no_dashes --all`, `kanban-ctl db check-migrations --static-only` (139 migrations, single head `p6_72_customizable_rework_breaker_bounds` chaining from `p6_71`) all literal `EXIT=0`.
6. `docs/qa/KAN-968/changed-files-manifest.txt` (`start_line=1, end_line=19`): Reconciled with `git-diff.patch` and all QA artifacts (`19` files total, incl. `database/tests/test_sec_dbrls_001.py`, `kanban/tests/security/lemmas/test_rls_equivalence_prover.py`, `kanban/tests/contracts/test_storage_and_url_contracts.py`, `database/rls/catalog_inspector.py`, and `docs/qa/KAN-968/force-rls-catalog.txt`); `sha256sum -c` OK (`0 FAILED`).

## Summary of Scoped Security Hardening

- Fail-closed GUC and token-scope helpers (`app_try_parse_uuid`, `app_current_principal_id`, `app_credential_workspaces`, `app_credential_projects`, `app_current_workspace_id`, `app_current_aal_level`, `app_credential_capability_mask`, `app_current_token_scopes`, `app_parse_token_scope_mask`).
- `"kanban_agent_runtime"` added to `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` in `database/session.py`.
- Removed implicit email auto-merge in `public.kb_auth_switch_workspace` and enforced active `USER` caller and credential/token-scope guards in both `kb_auth_switch_workspace` and `kb_auth_create_workspace`.
- Enforced role-binding scope dominance and hardened all 6 ERA triggers plus 2 sync triggers as `SECURITY DEFINER` owned by `kanban_migrator` with pinned `search_path` and revoked runtime `EXECUTE`; revoked redundant runtime `EXECUTE` on 7 pre-existing `SECURITY DEFINER` triggers.
- Added `is_trigger` check and probe #13 (`p6_71_try_parse_uuid_scopes_and_sa_redaction`) in `kanban/security/lemmas/rls_prover.py`.
