# KAN-968 Reality Checker Verification Packet (Round 2)

Ticket: `KAN-968` (`[SEC-RBACRLS-001] Harden RLS GUC Helpers, Drop Email Auto-Merge on Workspace Switch, and Fix ERA Triggers`)
Branch: `fix/kan968-r2` (based on `main` `f1a72b80c18203154e604fb7ac6e5ad353c8574b`)
Migration introduced by KAN-968: `p6_71_harden_rls_gucs_switch_and_era` (revises `p6_70_wire_agent_runtime_secret_role`)
Current single migration head on `main`: `p6_72_customizable_rework_breaker_bounds` (chaining from `p6_71_harden_rls_gucs_switch_and_era`)
UI Review: `docs/qa/KAN-968/ui-specialist-review.md` (`N/A - Non-UI Database/RLS Security Ticket`)
API/Security Review: `docs/qa/KAN-968/api-specialist-review.md` (left intact for fresh replacement by `Wave Security Engineer` against merged HEAD)

## Primary Source Excerpts (Read First)

- `docs/qa/KAN-968/primary-source-excerpts.md`:
  - Section 1: `git diff --stat 047e3fcd91da437fafca33d56774a394000d7dde..HEAD` across `p6_38`, `p6_40`, `p6_45`, `p6_57`, `p6_69`, `p6_70` (`versions/` and `sql/`) confirming `0` modifications (`EXIT=0`).
  - Section 2: Verbatim `public.app_try_parse_uuid(TEXT)` (`IMMUTABLE PARALLEL SAFE`) in `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L24-L65`).
  - Section 3: Verbatim rollback path in `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.down.sql` (`L1-L55`, `L1610-L1632`) dropping `_rebuild_effective_access_for_workspace_internal` and `app_try_parse_uuid` and restoring pre-`p6_71` ACLs.
  - Section 4: Verbatim `rls_prover.py` trigger audit and probe #13 changes (`L1815-L1832`, `L2426-L2468`).
  - Section 5: Verbatim `database/session.py` `_FORBIDDEN_INHERITED_ROLES` (`L187-L196`).

## Round 2 Forensic Gap Closure

1. **Historical migrations untouched + `FORCE RLS` PG16 catalog proof:**
   - Verified `0` modifications to `p6_38`, `p6_40`, `p6_45`, `p6_57`, `p6_69`, and `p6_70` (both `versions/` and `sql/`) against pre-`p6_71` base `047e3fcd91da437fafca33d56774a394000d7dde`.
   - Executed isolated `pgvector/pgvector:pg16` catalog queries against migrated head `p6_72_customizable_rework_breaker_bounds` (cloned from `kanban_template`, container torn down after run):
     - `public.app_try_parse_uuid`: `provolatile = 'i'` (`IMMUTABLE`), `proparallel = 's'` (`PARALLEL SAFE`).
     - Total tables in `public` and `kb_auth` (`relkind='r'`): `109`.
     - Tables with `relrowsecurity = true AND relforcerowsecurity = true`: `107`.
     - Tables without `FORCE RLS`: `2` (`alembic_version`, `link_type_matrix` - expected migration/read-only metadata tables).
   - Verbatim outputs captured in `docs/qa/KAN-968/unit-test-results.txt`.
2. **Verbatim `primary-source-excerpts.md`:** Created and linked above.
3. **Re-run `-W error` tests + static checks cleanly:**
   - `docs/qa/KAN-968/unit-test-results.txt`:
     - `pytest -W error -v database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py database/tests/test_p1_14_rls_catalog.py database/tests/test_p1_17_models.py`: `14 passed in 14.67s`, `PYTEST_EXIT=0`.
     - `uv run kanban-ctl lemmas verify --include-rls --require-equivalence-probes`: `Lemmas: 39/39 PROVEN | Canaries killed: 50/50 | DRT samples: 2048 (mismatches: 0) | RLS (catalog_and_equivalence_probes): PROVEN (all_proven=True) | Overall: PASS (exit_code=0)`, `EXIT=0`.
   - `docs/qa/KAN-968/build-check.txt`:
     - `uv run ruff check .` (`EXIT=0`)
     - `uv run ruff format --check .` (`EXIT=0`)
     - `uv run mypy` (`EXIT=0`)
     - `uv run lint-imports` (`EXIT=0`)
     - `uv run python -m scripts.check_no_dashes --all` (`EXIT=0`)
     - `uv run kanban-ctl db check-migrations --static-only` (`EXIT=0`, single head `p6_72_customizable_rework_breaker_bounds` chaining from `p6_71_harden_rls_gucs_switch_and_era`)
4. **Complete `changed-files-manifest.txt`:** Recomputed last with SHA-256 digests covering `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py`, `down.sql`, `up.sql`, migration `.py`, `database/AGENTS.md`, `database/session.py`, `database/rls/catalog_inspector.py`, `kanban/security/lemmas/rls_prover.py`, and all `docs/qa/KAN-968/` files. Verified with `sha256sum -c` (`0 FAILED`).

## Summary of Scoped Security Hardening (Unchanged from Round 1)

- Fail-closed GUC and token-scope helpers (`app_try_parse_uuid`, `app_current_principal_id`, `app_credential_workspaces`, `app_credential_projects`, `app_current_workspace_id`, `app_current_aal_level`, `app_credential_capability_mask`, `app_current_token_scopes`, `app_parse_token_scope_mask`).
- `"kanban_agent_runtime"` added to `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` in `database/session.py`.
- Removed implicit email auto-merge in `public.kb_auth_switch_workspace` and enforced active `USER` caller and credential/token-scope guards in both `kb_auth_switch_workspace` and `kb_auth_create_workspace`.
- Enforced role-binding scope dominance and hardened all 6 ERA triggers plus sync triggers as `SECURITY DEFINER` owned by `kanban_migrator` with pinned `search_path` and revoked runtime `EXECUTE`.
- Added `is_trigger` check and probe #13 (`p6_71_try_parse_uuid_scopes_and_sa_redaction`) in `kanban/security/lemmas/rls_prover.py`.
