## Turn-1 Primary Source Files

Inspect these primary non-`docs/qa/` files directly via `repo_read_file` on Turn 1:

| File | Exact HEAD Line Range | Role |
| :--- | :--- | :--- |
| `database/bootstrap/roles.sql` | `L6-L26` | Primary Source |
| `database/migrations/sql/p6_40_harden_security_definer_rpcs.down.sql` | `L1-L646` | Migration |
| `database/migrations/sql/p6_40_harden_security_definer_rpcs.up.sql` | `L1-L1017` | Migration |
| `database/migrations/versions/p6_40_harden_security_definer_rpcs.py` | `L1-L28` | Migration |
| `database/outbox/relay.py` | `L73-L95, L248-L254` | Primary Source |
| `database/tests/migrations/test_p6_40_harden_security_definer_rpcs_migration.py` | `L1-L77` | Test |
| `database/tests/test_sec_dbrls_003.py` | `L1-L745` | Test |
| `kanban/api/v1/oauth.py` | `L36-L3017` | Primary Source |
| `kanban/api/v1/remote_runners.py` | `L7-L1019` | Primary Source |
| `kanban/api/v1/user_settings.py` | `L14-L1462` | Primary Source |
| `kanban/api/v1/workspaces.py` | `L19-L1326` | Primary Source |
| `kanban/auth/local/service.py` | `L120-L153, L199-L205` | Primary Source |
| `kanban/auth/mfa/policy.py` | `L5-L24, L143-L160, L276-L303, L363-L379, L410-L417` | Primary Source |
| `kanban/issues/lease_sweeper.py` | `L69-L95` | Primary Source |
| `kanban/tests/api/test_entity_icons.py` | `L718-L745` | Test |
| `kanban/tests/api/test_workspaces_api.py` | `L384-L1291` | Test |
| `kanban/tests/auth/test_local_login.py` | `L784-L800` | Test |
| `kanban/tests/issues/test_issue_leases_and_fencing.py` | `L37-L43, L124-L139, L218-L238, L505-L606` | Test |
| `kanban/tests/runners/test_pki_and_enrollment.py` | `L26-L32, L543-L601` | Test |
| `kanban/tests/webhooks/test_outbound_webhook_dispatcher.py` | `L7-L691` | Test |

---

# Verification Proof Packet - KAN-746 (SEC-DBRLS-003)

Ticket: KAN-746 ([SEC-DBRLS-003][HIGH] Unchecked SECURITY DEFINER RPCs Owned by kanban_migrator (BYPASSRLS) & kb_auth_owner Enable Privilege Escalation and Secret Theft)
Branch: fix/KAN-746-rls-security-definer-rpcs (branched from fix/KAN-745-rls-mcp-keys-scope at 1255ae02)
Migration Head: p6_40_harden_security_definer_rpcs (linear revision on p6_39_mcp_api_keys_personal_rls)

## Requirement-to-Implementation & Forensic Test Mapping

1. Linear Append-Only Database Migration (database/AGENTS.md Standard)
   - Artifacts:
     - database/migrations/versions/p6_40_harden_security_definer_rpcs.py
     - database/migrations/sql/p6_40_harden_security_definer_rpcs.up.sql
     - database/migrations/sql/p6_40_harden_security_definer_rpcs.down.sql
     - database/bootstrap/roles.sql
     - database/tests/migrations/test_p6_40_harden_security_definer_rpcs_migration.py
   - Proof:
     - check-migrations --static-only exits 0: 103 migrations valid, single head p6_40_harden_security_definer_rpcs.
     - test_p6_40_harden_security_definer_rpcs_migration_lifecycle verifies full upgrade -> downgrade -> re-upgrade cycle cleanly in docs/qa/KAN-746/unit-test-results.txt.

2. Revoke Direct kanban_app EXECUTE on Internal Admin/Registration RPCs
   - kb_auth_ensure_server_admin_role(uuid, uuid) and register_remote_runner(...) revoked from PUBLIC, kanban_app, app_rls_reader in p6_40_harden_security_definer_rpcs.up.sql.
   - Added non-consuming peek_runner_enrollment_token(bytea) and atomic enroll_remote_runner_with_id(...) calling register_remote_runner(...) internally as kanban_migrator.
   - Updated kanban/api/v1/remote_runners.py (lines 284-348) to use peek_runner_enrollment_token + enroll_remote_runner_with_id.
   - Proof:
     - database/tests/test_sec_dbrls_003.py::test_02a_exploit_closure_revokes_and_workspace_spoofing verifies InsufficientPrivilegeError for direct kanban_app execution of both RPCs.
     - database/tests/test_sec_dbrls_003.py::test_01b_authorized_webhook_runner_and_outbox & test_04_boundaries_and_savepoint_isolation + kanban/tests/runners/{test_remote_runners.py,test_pki_and_enrollment.py,test_wss_hub.py} verify happy-path and concurrent token race handling.

3. Bind Caller Principal == app_current_principal_id() in Workspace RPCs
   - Enforced non-NULL, non-zero-UUID, app_current_principal_id() = caller parameter and KAN-654 credential boundary parity across kb_auth_switch_workspace, kb_auth_create_workspace, kb_auth.workspace_get_icon, kb_auth.workspace_is_admin, and kb_auth.workspace_set_icon in p6_40_harden_security_definer_rpcs.up.sql.
   - Updated kanban/api/v1/oauth.py (lines 838-856 and 1072-1094) to bind caller principal GUC before _resolve_target_scope.
   - Updated kanban/auth/mfa/policy.py (lines 140-149 and 345-355) to bind caller's authenticated RLSContext instead of zero-UUID anon_ctx during AAL2 sliding window touch.
   - Aligned kanban/tests/api/test_workspaces_api.py (lines 719-731) direct call fixture to bind agent principal_id + SERVER_ADMIN binding cleanly.
   - Proof:
     - test_sec_dbrls_003.py::test_01a, test_02a, test_03 + kanban/tests/api/test_workspaces_api.py (14/14) + kanban/tests/security/test_workspace_switch_isolation.py + kanban/tests/oauth/.

4. Restrict kb_auth.local_set_password_hash(p_principal, p_hash, p_expected_current_hash DEFAULT NULL)
   - Enforced via session_user check (non-superuser/non-bypassrls callers must satisfy SERVER_ADMIN + AAL2, bounded WORKSPACE_ADMIN + AAL2 on non-SERVER_ADMIN principal in current workspace, or active self-principal with matching p_expected_current_hash and zero credential boundary overrides).
   - Updated kanban/auth/local/service.py (_rehash_password), kanban/api/v1/user_settings.py (line 848), and kanban/tests/auth/test_local_login.py (line 784) to pass verified current password hash.
   - Proof:
     - test_sec_dbrls_003.py::test_01a, test_02b, test_03, test_04 + kanban/tests/auth/test_local_login.py + kanban/tests/api/test_admin_principals.py + kanban/tests/api/test_user_personal_settings.py.

5. Restore Workspace & Actor Invariants in append_activity(...)
   - Enforced p_workspace_id = app_current_workspace_id() and (p_actor_id IS NULL OR p_actor_id = app_current_principal_id()) for all non-superuser/non-bypassrls session_user callers.
   - Added internal append_activity_internal(...) revoked from PUBLIC/kanban_app/app_rls_reader/kanban_relay and granted solely to kb_auth_owner and kanban_migrator, updating kb_auth.setup_consume_and_create_admin to delegate bootstrap activity inserts cleanly.
   - Updated kanban/api/v1/oauth.py (lines 1676-1699), kanban/issues/lease_sweeper.py (lines 76-94), and kanban/api/v1/workspaces.py (_record_workspace_icon_activity lines 1070-1180) to bind target workspace context and use savepoint-guarded system actor where appropriate.
   - Proof:
     - test_sec_dbrls_003.py::test_01a, test_02b, test_04 + database/tests/test_p1_12_activity_ledger.py + database/tests/test_crypto_shred_activity_chain.py + kanban/tests/api/test_entity_icons.py + kanban/tests/issues/test_issue_leases_and_fencing.py + kanban/tests/auth/test_workload_oidc_exchange.py + kanban/tests/auth/{test_setup.py,test_setup_claim.py}.

6. Remove ILIKE Substring Matching in find_repo_binding_by_url_for_webhook(text)
   - Added immutable normalize_scm_repo_url(text) rejecting NULL, empty, wildcard %, \, and non-scheme/non-SSH strings while normalizing case, trailing /, trailing .git, and SSH SCP/HTTP URLs for strict = equality.
   - Proof:
     - test_sec_dbrls_003.py::test_01b (exact normalized match variants) & test_02a (wildcards %, empty strings, host-only, org/repo, and partial substrings rejected) + kanban/tests/webhooks/test_inbound_scm_webhooks.py.

7. Isolate Outbox Relay RPCs to Dedicated kanban_relay Role
   - Created kanban_relay (LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS) in database/bootstrap/roles.sql and idempotently verified/created in p6_40_harden_security_definer_rpcs.up.sql.
   - Revoked EXECUTE on claim_outbox_batch, mark_outbox_published, and mark_outbox_failed from PUBLIC, kanban_app, app_rls_reader and granted strictly to kanban_relay and kanban_migrator.
   - Updated database/outbox/relay.py (line 245) to prefer KANBAN_RELAY_DATABASE_URL and kanban/tests/webhooks/test_outbound_webhook_dispatcher.py (lines 633-690) to execute OutboxRelay under dedicated kanban_relay role.
   - Proof:
     - test_sec_dbrls_003.py::test_01b, test_02b, test_03 + database/tests/test_p1_18_relay_concurrency.py + database/tests/test_p1_18_outbox_broker.py + kanban/tests/webhooks/test_outbound_webhook_dispatcher.py.

## Verification Results

- Static Checks (docs/qa/KAN-746/build-check.txt): ruff check ., ruff format --check ., mypy (1540 files), lint-imports (2 kept / 0 broken), scripts.check_no_dashes --all, and check-migrations --static-only (103 migrations, single head p6_40_harden_security_definer_rpcs) ALL exited 0.
- Automated Test & Coverage Run (docs/qa/KAN-746/unit-test-results.txt): 385/385 passed across targeted security tests, migration lifecycle tests, RLS catalog/model parity tests, auth/MFA/setup/OAuth tests, workspace/icon/settings tests, inbound/outbound webhook tests, runner PKI/WSS tests, and issue lease sweeper tests (test_sec_dbrls_003.py 100%, local/service.py 100%, mfa/policy.py 98%, lease_sweeper.py 98%, user_settings.py 96%, oauth.py 94%, workspaces.py 90%, remote_runners.py 86%, relay.py 81%). Note: ui-specialist-review.md and api-specialist-review.md are N/A (internal non-UI, non-API DB hardening ticket).
