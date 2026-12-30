# KAN-968 Reality Checker Verification Packet

Ticket: `KAN-968` (`[SEC-RBACRLS-001] Harden RLS GUC Helpers, Drop Email Auto-Merge on Workspace Switch, and Fix ERA Triggers`)
Branch: `feat/KAN-968`
Migration Head: `p6_71_harden_rls_gucs_switch_and_era` (revises `p6_70_wire_agent_runtime_secret_role`)
UI Review: `docs/qa/KAN-968/ui-specialist-review.md` (`N/A - Non-UI Database/RLS Security Ticket`)

## Summary of Scoped Security Hardening

1. Fail-closed GUC and token-scope helpers (`p6_71_harden_rls_gucs_switch_and_era.up.sql`, `p6_71_harden_rls_gucs_switch_and_era.down.sql`, `database/session.py`):
   - Added `IMMUTABLE PARALLEL SAFE` `public.app_try_parse_uuid(TEXT)` mapping `NULL`, `''`, whitespace, `'NONE'` (case-insensitive), and malformed UUID strings (`invalid_text_representation` / `22P02`) to `NULL`.
   - Hardened `app_current_principal_id`, `app_credential_workspaces`, `app_credential_projects`, `app_current_workspace_id`, `app_current_aal_level`, and `app_credential_capability_mask` to fail closed with zero `22P02` cast errors.
   - Normalized `app_current_token_scopes()` fail-closed to `ARRAY[]::text[]` (trimming elements, dropping blanks, and treating `'NONE'` anywhere in the CSV as deny-all) and updated `app_parse_token_scope_mask` so `'NONE'` dominates.
   - Enforced `app.token_scopes`, OBO (`app.agent_principal_id`), ephemeral project, and credential-boundary checks (including NULL-project `app_principal_has_role`, malformed `app.workspace_id`, and `AGENT` principal rejection) in `app_has_object_capability`, `app_principal_has_role`, and `kb_auth.system_settings_{get,upsert}`.
   - Added `"kanban_agent_runtime"` to `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` in `database/session.py` and revoked `EXECUTE` from `kanban_agent_runtime` on `system_settings_{get,upsert}` and `kb_auth_switch_workspace`.
2. Removed implicit email auto-merge in `public.kb_auth_switch_workspace`:
   - Removed the `lower(u.email) = lower(v_email)` query from `public.kb_auth_switch_workspace`; provisioning a dedicated `SERVER_ADMIN` principal now always uses a synthetic non-colliding `server-admin+<id>@local.kanban` email.
   - Matched strictly on explicit active `USER` principal, direct active `USER` `role_bindings`, verified `(auth_card_id, immutable_subject_id)` `user_identities` provenance, or dedicated provisioned `SERVER_ADMIN` principal; enforced active `USER` caller status, `app.credential_workspaces`, `app.credential_projects` rejection, `app.credential_capability_mask <= 0` rejection, non-empty `app.token_scopes` fail-closed mask check (`'NONE'` rejected across all branches), and OBO agent / ephemeral project rejection.
   - Enforced the same active `USER` caller, credential-boundary (`credential_workspaces`, `credential_projects`, `credential_capability_mask` requiring bit 64), and non-empty `app.token_scopes` checks in `public.kb_auth_create_workspace`.
3. Role-binding scope dominance and `SECURITY DEFINER` ERA triggers:
   - Enforced `scope_type = 'server'` for `SERVER_ADMIN` and `scope_type IN ('server', 'workspace')` for `WORKSPACE_ADMIN` and `WORKSPACE_MEMBER` across `app_principal_has_role`, `public._rebuild_effective_access_for_workspace_internal`, `principal_role_labels_after_sync_trg` (`project_id IS NULL`), and `kb_auth.resolve_gate_worker_principal`.
   - Excluded project-scoped `SERVER_ADMIN` / `WORKSPACE_ADMIN` labels and bindings from `project_rbac` and `principal_flags` (both direct and group-inherited).
   - Hardened all 6 ERA refresh triggers (`role_bindings_era_refresh_aiud`, `principals_era_refresh_au`, `principal_group_edges_era_refresh_aiud`, `resource_acl_era_refresh_aiud`, `objects_era_refresh_aiud`, `views_era_refresh_au`), `principal_role_labels_after_sync_trg`, and `rbac_role_permissions_after_sync_trg` as `SECURITY DEFINER` owned by `kanban_migrator` with pinned `SET search_path = pg_catalog, public, kb_auth` and revoked `EXECUTE` from `PUBLIC`, `kanban_app`, `app_rls_reader`, `kanban_relay`, and `kanban_agent_runtime`.
   - Restored exact pre-`p6_71` effective `EXECUTE` ACLs on all reverted GUC helpers, `app_parse_token_scope_mask`, `app_principal_has_role`, and the 6 ERA triggers in `p6_71_harden_rls_gucs_switch_and_era.down.sql`.
   - Replaced the fragile `PG_CONTEXT` line-count bypass in `rebuild_effective_access_for_workspace` with private helper `public._rebuild_effective_access_for_workspace_internal(UUID)` so cross-workspace caller abuse fails closed even from a PL/pgSQL `DO` block, while triggers purge stale cross-workspace `allow_mask` entries upon `SERVER_ADMIN` revocation.
   - Revoked redundant `EXECUTE` grants from `PUBLIC` and runtime roles on 7 pre-existing `SECURITY DEFINER` triggers flagged by the new `is_trigger` check in `kanban/security/lemmas/rls_prover.py`.
   - Updated `database/AGENTS.md` migration head pointer to `p6_71_harden_rls_gucs_switch_and_era`.

## Turn-1 Primary Source Files

- `docs/qa/KAN-968/unit-test-results.txt` (`L1-L45`)
- `docs/qa/KAN-968/build-check.txt` (`L1-L39`)
- `database/migrations/versions/p6_71_harden_rls_gucs_switch_and_era.py` (`L1-L28`)
- `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L26-L65`)
- `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L213-L256`)
- `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L375-L420`)
- `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L1064-L1107`)
- `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L1543-L1580`)
- `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L1740-L1778`)
- `database/session.py` (`L185-L198`)
- `kanban/security/lemmas/rls_prover.py` (`L1815-L1832`)

## Additional Proof Artifacts

- `docs/qa/KAN-968/ui-specialist-review.md` (`N/A - Non-UI Database/RLS Security Ticket`)
- `docs/qa/KAN-968/git-diff.patch` (`L1-L4827`)
- `docs/qa/KAN-968/changed-files-manifest.txt`
- `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.up.sql` (`L1-L2084`)
- `database/migrations/sql/p6_71_harden_rls_gucs_switch_and_era.down.sql` (`L1-L1632`)
- `database/tests/migrations/test_p6_71_harden_rls_gucs_switch_and_era_migration.py` (`L1-L874`)
- `kanban/tests/security/lemmas/test_rls_equivalence_prover.py` (`L330-L360`)
- `database/tests/test_sec_dbrls_001.py` (`L137-L175`, `L365-L374`)
- `database/AGENTS.md` (`L22`)

## Verification Summary

- `pytest -W error`: `159 passed in 41.38s`, `0` failures, `0` warnings; coverage `database/session.py` `97%`, `kanban/security/lemmas/rls_prover.py` `97%`, `TOTAL` `97%`.
- `ruff check`, `ruff format --check`, `mypy` (1941 files), `lint-imports` (2 kept, 0 broken), `scripts.check_no_dashes --all`, `kanban-ctl db check-migrations --static-only` (138 migrations, single head `p6_71_harden_rls_gucs_switch_and_era`): all exit `0`.
- `kanban-ctl lemmas verify --include-rls --require-equivalence-probes`: `Lemmas: 39/39 PROVEN | Canaries killed: 50/50 | DRT samples: 2048 (mismatches: 0) | RLS (catalog_and_equivalence_probes): PROVEN (all_proven=True) | Overall: PASS (exit_code=0)`.
- `test_p6_71_harden_rls_gucs_switch_and_era_migration.py`: verified `upgrade -> downgrade -> upgrade` lifecycle from `p6_70`, dropping to non-superuser `kanban_app` with `FORCE RLS` active, zero `22P02` cast errors, zero email matching in `kb_auth_switch_workspace`, scope dominance on direct and group-inherited labels, `SECURITY DEFINER` trigger hardening, `DO`-block cross-workspace rebuild denial, and cross-workspace `allow_mask` purge on `SERVER_ADMIN` revocation.
