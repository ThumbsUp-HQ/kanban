# API & Database Architecture Specialist Review - KAN-968

**Ticket:** KAN-968 (`[SEC-RBACRLS-001]` Harden RLS GUC Helpers, Drop Email Auto-Merge on Workspace Switch, and Fix ERA Triggers)
**Reviewer:** backend-architect (Native Custom Subagent)
**Commit Audited:** `81554b0efad2a15ea5cf432ff5207bae839409da`
**Verdict: APPROVED**

## Executive Summary

All `[SEC-RBACRLS-001]` database/RLS hardening requirements and all prior QA packet hygiene items are completely resolved at commit `81554b0efad2a15ea5cf432ff5207bae839409da`. Linear forward migration `p6_71_harden_rls_gucs_switch_and_era` cleanly hardens UUID/integer/token-scope GUC parsers (`IMMUTABLE` `app_try_parse_uuid` with zero `22P02` cast leaks and fail-closed `app_current_token_scopes()`), enforces `app.token_scopes`, OBO, ephemeral-project, and `CredentialBoundary` checks across `app_has_object_capability`, `app_principal_has_role`, `kb_auth.system_settings_{get,upsert}`, `kb_auth_switch_workspace`, and `kb_auth_create_workspace`, drops implicit email auto-merge on workspace switch, enforces `scope_type` dominance across direct and group-inherited role bindings/labels, converts all ERA refresh and RBAC sync triggers to hardened `SECURITY DEFINER` routines with exact `proacl` downgrade restoration, and passes all 39 security lemmas (`50/50` canaries killed) and `159` non-superuser `FORCE RLS` / lemma tests (`97%` branch coverage).

## Requirement-by-Requirement Verification

1. **Linear Forward Migration & Exact `proacl` Downgrade Parity (`database/migrations/versions/p6_71_harden_rls_gucs_switch_and_era.py:1-28`, `.up.sql:1-2084`, `.down.sql:1-1632`, `database/AGENTS.md:22`) - PASS**
   - `p6_71_harden_rls_gucs_switch_and_era` revises `p6_70_wire_agent_runtime_secret_role` with zero edits to historical migrations (`p6_38`..`p6_70`), updates `database/AGENTS.md:22`, and passes `kanban-ctl db check-migrations --static-only` (`138` migrations valid, single head).
   - `p6_71_harden_rls_gucs_switch_and_era.down.sql:1-1632` restores pre-`p6_71` function/trigger bodies AND exact pre-`p6_71` `EXECUTE` ACLs (`L1614-L1632`), dropping `app_try_parse_uuid` and `_rebuild_effective_access_for_workspace_internal`, verified via live `upgrade -> downgrade -> upgrade` lifecycle tests (`test_p6_71_harden_rls_gucs_switch_and_era_migration.py`).

2. **Safe UUID/GUC Parsing, Fail-Closed Token Scopes & `RLSSessionFactory` Guard (`p6_71...up.sql:26-978`, `database/session.py:185-198`) - PASS**
   - `IMMUTABLE PARALLEL SAFE` `public.app_try_parse_uuid(TEXT)` (`p6_71...up.sql:26-49`) maps `NULL`, `''`, whitespace, `'NONE'` (case-insensitive), and invalid UUID strings (`22P02`) to `NULL`, used across all UUID GUC helpers (`L51-L207`, `L311-L370`).
   - `app_current_token_scopes()` (`L213-L256`) and `app_parse_token_scope_mask(TEXT)` (`L263-L306`) fail closed to `ARRAY[]::text[]` / `0` on `NULL`, blank, malformed values, or `'NONE'` dominance, and enforce token-scope, OBO (`app.agent_principal_id`), `app.ephemeral_project_id`, and `CredentialBoundary` checks across `app_principal_has_role` (including `p_project_id IS NULL`), `app_has_object_capability`, and `kb_auth.system_settings_{get,upsert}` (`L375-L978`).
   - `RLSSessionFactory._FORBIDDEN_INHERITED_ROLES` (`database/session.py:185-194`) forbids `kanban_agent_runtime` alongside `kb_auth_owner`, `kb_infra_owner`, and `kanban_migrator`.

3. **Zero Email Auto-Merge & Active `USER` / Boundary Guards on Workspace Switch & Create (`p6_71...up.sql:1064-1220, 1590-1735`) - PASS**
   - `public.kb_auth_switch_workspace` (`L1064-L1220`) eliminates `lower(u.email) = lower(v_email)` matching completely (provisioning dedicated `SERVER_ADMIN` principals with synthetic non-colliding `server-admin+<id>@local.kanban` addresses), matches strictly on active `USER` direct membership/role-binding or verified `user_identities` `(auth_card_id, immutable_subject_id)`, and rejects `AGENT`/disabled callers, OBO/ephemeral contexts, `credential_projects`, disallowed `credential_workspaces`, `credential_capability_mask <= 0`, and zero/denied `app.token_scopes`.
   - `public.kb_auth_create_workspace` (`L1590-L1735`) enforces matching active `USER`, OBO/ephemeral, unscoped `CredentialBoundary` (bit `64`), and `app.token_scopes` checks.

4. **Role-Binding `scope_type` Dominance & Hardened `SECURITY DEFINER` ERA/RBAC Triggers (`p6_71...up.sql:405-527, 983-1052, 1225-1584, 1740-2084`, `kanban/security/lemmas/rls_prover.py:1815-1832`) - PASS**
   - Enforces `scope_type = 'server'` for `SERVER_ADMIN`, `scope_type IN ('server', 'workspace')` for `WORKSPACE_ADMIN`/`WORKSPACE_MEMBER`, and `project_id IS NULL` for workspace-level `principal_role_labels` across `app_principal_has_role`, `resolve_gate_worker_principal`, `_rebuild_effective_access_for_workspace_internal` (excluding project-scoped `SERVER_ADMIN`/`WORKSPACE_ADMIN` bindings and labels from `project_rbac` and `principal_flags`), and `principal_role_labels_after_sync_trg`.
   - Hardens all 6 ERA refresh triggers, `principal_role_labels_after_sync_trg`, and `rbac_role_permissions_after_sync_trg` (`L1740-L2055`) as `SECURITY DEFINER` owned by `kanban_migrator` with `SET search_path = pg_catalog, public, kb_auth` and `EXECUTE` revoked from `PUBLIC` and runtime roles (`kanban_app`, `app_rls_reader`, `kanban_relay`, `kanban_agent_runtime`), delegating to private `_rebuild_effective_access_for_workspace_internal(UUID)` (`L1225-L1541`) which purges stale cross-workspace `allow_mask` rows on `SERVER_ADMIN` revocation and eliminates the `PG_CONTEXT` bypass in `rebuild_effective_access_for_workspace` (`L1543-L1584`).

5. **Unit Tests, Lemma Prover, Full-Workspace Static Checks & QA Evidence Bounds - PASS**
   - `docs/qa/KAN-968/unit-test-results.txt` (`L1-L45`): `159 passed in 41.38s` under `pytest -W error` (`0` warnings), with `97%` branch coverage on `database/session.py` and `97%` on `kanban/security/lemmas/rls_prover.py` (`TOTAL 97%`).
   - `docs/qa/KAN-968/build-check.txt` (`L1-L39`): unedited full-workspace `uv run ruff check .`, `uv run ruff format --check .` (`4927` files), `uv run mypy` (`1941` files), `uv run lint-imports` (`2` kept, `0` broken), `uv run python -m scripts.check_no_dashes --all`, `uv run kanban-ctl db check-migrations --static-only`, and `uv run kanban-ctl lemmas verify --include-rls --require-equivalence-probes` (`39/39 PROVEN`, `50/50` canaries killed, `2048` DRT samples with `0` mismatches) all exited `0`.
   - `docs/qa/KAN-968/git-diff.patch` and `docs/qa/KAN-968/changed-files-manifest.txt` are present, and every `file:Lstart-Lend` citation in `docs/qa/KAN-968/message-to-reality-checker.md` (`L31-L41`, `395` Turn-1 lines `<= 400`) is verified within actual file line bounds (`<= wc -l`).
