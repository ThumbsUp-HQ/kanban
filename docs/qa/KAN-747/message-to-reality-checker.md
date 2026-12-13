## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/migrations/sql/p6_41_harden_email_automerge_and_switch.down.sql` | `L1-L241` | Migration |
| `database/migrations/sql/p6_41_harden_email_automerge_and_switch.up.sql` | `L1-L230` | Migration |
| `database/migrations/versions/p6_41_harden_email_automerge_and_switch.py` | `L1-L28` | Migration |
| `database/tests/migrations/test_p6_41_harden_email_automerge_and_switch_migration.py` | `L1-L84` | Test |
| `database/tests/test_sec_dbrls_004.py` | `L1-L573` | Test |

---

# Reality-Checker Forensic Proof Packet - KAN-747 (SEC-DBRLS-004, CWE-287)

## Summary of Changes
Forwarded an append-only linear Alembic migration `p6_41_harden_email_automerge_and_switch` (revising `p6_40_harden_security_definer_rpcs`) eliminating implicit email-based authentication and privilege-escalation vectors across both `kb_auth.identity_provision_new_user` and `public.kb_auth_switch_workspace` (`CWE-287`).

## Requirement-to-Proof Mapping

1. **Append-Only Linear Alembic Migration (Zero-Guesswork Standard)**
   - Migration files:
     - `database/migrations/versions/p6_41_harden_email_automerge_and_switch.py` (`down_revision = "p6_40_harden_security_definer_rpcs"`)
     - `database/migrations/sql/p6_41_harden_email_automerge_and_switch.up.sql`
     - `database/migrations/sql/p6_41_harden_email_automerge_and_switch.down.sql`
   - Lifecycle test: `database/tests/migrations/test_p6_41_harden_email_automerge_and_switch_migration.py` verifies `upgrade("p6_41_harden_email_automerge_and_switch")`, function ownership (`kb_auth_owner` / `kanban_migrator`), `EXECUTE` ACL isolation (`kanban_app` only, revoked from `PUBLIC`, `app_rls_reader`, `kanban_relay`), `downgrade("p6_40_harden_security_definer_rpcs")`, and re-upgrade parity.
   - Static check proof (`docs/qa/KAN-747/build-check.txt`): `uv run kanban-ctl db check-migrations --static-only` -> `OK: All 104 migrations valid. Single head: p6_41_harden_email_automerge_and_switch`.

2. **Eliminate `local_admin_credentials` Implicit Email Auto-Merge (`kb_auth.identity_provision_new_user`)**
   - Implementation: `database/migrations/sql/p6_41_harden_email_automerge_and_switch.up.sql` lines 8-97 removes the `local_admin_credentials` email-binding shortcut (`p4_18:L481-L503`), trims/normalizes email (`lower(btrim(p_email))`), rejects NULL or blank `p_subject`/`p_email` (`P0001 NULL_ARGUMENT`), and unconditionally raises `23505 IDENTITY_LINK_REQUIRED` whenever ANY existing `public.users` row in `p_workspace_id` matches `lower(email)`.
   - Exploit closure proof (`database/tests/test_sec_dbrls_004.py`):
     - `test_02a_local_admin_email_automerge_blocked`: confirms external login asserting a colliding email against an existing `SERVER_ADMIN` with `local_admin_credentials` raises `IDENTITY_LINK_REQUIRED` and leaves zero `user_identities` rows bound.
     - `test_04_input_boundaries_and_server_admin_roundtrip`: verifies NULL/whitespace `p_subject`/`p_email` rejection (`NULL_ARGUMENT`), duplicate `(auth_card_id, immutable_subject_id)` rejection (`IDENTITY_ALREADY_LINKED`), and `SAVEPOINT` isolation.
     - Existing consumer parity (`kanban/auth/identity_service.py` + `kanban/tests/auth/test_identity_resolution.py` + `kanban/tests/auth/test_identity_linking.py`): 100% passing.

3. **Eliminate Unverified Email Match & `SERVER_ADMIN` Promotion in `public.kb_auth_switch_workspace`**
   - Implementation: `database/migrations/sql/p6_41_harden_email_automerge_and_switch.up.sql` lines 102-238 removes the email-matching lookup (`SELECT p.id INTO v_target_pid ... WHERE lower(u.email) = lower(v_email)`) from Step 3 while preserving all `p6_40` guards (`CALLER_PRINCIPAL_MISMATCH`, `app.ephemeral_project_id`, `app_principal_has_role(NULL, ARRAY['SERVER_ADMIN'])`, direct `principals`/`role_bindings` lookup, and verified `user_identities` lookup on `auth_card_id + immutable_subject_id`). Genuine `SERVER_ADMIN` switches without a direct or verified-identity target principal always provision a fresh dedicated `SERVER_ADMIN` principal, falling back to `server-admin+<uuid12>@local.kanban` if `lower(v_email)` already exists in `p_target_workspace_id` so `users_ws_email_uq` never collides on roundtrips and existing users are never touched or promoted.
   - Exploit & regression proof (`database/tests/test_sec_dbrls_004.py`):
     - `test_01_authorized_provision_and_verified_switch_non_regression`: verifies fresh provisioning, cross-workspace switch via verified `user_identities`, and genuine `SERVER_ADMIN` dedicated provisioning.
     - `test_02b_switch_workspace_never_matches_or_promotes_colliding_email_user`: proves `SERVER_ADMIN` switching to a target workspace containing a colliding-email `WORKSPACE_MEMBER` never selects or promotes the member (`role_bindings` remains `{WORKSPACE_MEMBER}`) and provisions a separate `SERVER_ADMIN` principal.
     - `test_02c_non_admin_colliding_email_without_identity_link_is_forbidden`: proves non-admin callers with colliding email and no `user_identities` link receive `42501 FORBIDDEN_WORKSPACE_SWITCH`.
     - `test_03_credential_boundary_and_role_acl_parity`: verifies `app.ephemeral_project_id`, `app.credential_capability_mask`, `CALLER_PRINCIPAL_MISMATCH`, and `app_rls_reader` / `kanban_relay` `EXECUTE` denial.
     - `test_04_input_boundaries_and_server_admin_roundtrip`: verifies `SERVER_ADMIN` roundtrip `ws_a -> ws_b -> ws_a` succeeds cleanly.

## Verification Results
- **Static Gates (`docs/qa/KAN-747/build-check.txt`, all exit 0):**
  - `uv run ruff check .`: All checks passed
  - `uv run ruff format --check .`: 3602 files already formatted
  - `uv run mypy database kanban/auth/identity_service.py kanban/api/v1/workspaces.py`: Success, no issues found in 304 source files
  - `uv run lint-imports`: Contracts: 2 kept, 0 broken (1354 files, 5352 dependencies)
  - `uv run python -m scripts.check_no_dashes --all`: exit 0
  - `uv run kanban-ctl db check-migrations --static-only`: OK, All 104 migrations valid, Single head `p6_41_harden_email_automerge_and_switch`
- **Automated Tests & Coverage (`docs/qa/KAN-747/unit-test-results.txt`):**
  - Targeted new tests (`-W error`): 7/7 passed with zero warnings (`test_sec_dbrls_004.py` + `test_p6_41_harden_email_automerge_and_switch_migration.py`).
  - Full verification + regression suite: 168/168 passed in 65.85s (`test_sec_dbrls_004.py`, `test_p6_41_harden_email_automerge_and_switch_migration.py`, `test_sec_dbrls_003.py`, `test_p1_14_rls_catalog.py`, `test_p1_14_rls_policies.py`, `test_p1_17_models.py`, `test_p2_08_migration.py`, `test_workspaces_api.py`, `test_workspace_switch_isolation.py`, `test_workspace_switch_session_persistence.py`, `test_identity_linking.py`, `test_identity_resolution.py`, `test_kan27_targeted_coverage.py`, `kanban/tests/oauth`).
  - Coverage: `database/tests/test_sec_dbrls_004.py` 100% (151 stmts, 0 miss, 4 br, 0 partial), `kanban/auth/identity_service.py` 98% (339 stmts, 0 miss), combined 99%.
- **Specialist Reviews:** N/A (non-UI, non-API internal DBRLS migration; documented in `docs/qa/KAN-747/ui-specialist-review.md` and `docs/qa/KAN-747/api-specialist-review.md`).
