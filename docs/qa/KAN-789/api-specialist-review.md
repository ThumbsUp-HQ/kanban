# API Specialist Review - KAN-789 (SEC-DBRLS-009)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-789` (`[SEC-DBRLS-009][HIGH] Workspace-Only RLS Policies & Unchecked project_id IS NULL Webhooks Allow Cross-Tenant Read/Write via X-KB-Scope-Workspace`)
- **Commit Reviewed:** `e0efb1f0` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [database/migrations/sql/p6_46_harden_tenant_rls_membership.up.sql](file:///home/adamoutler/kanban/database/migrations/sql/p6_46_harden_tenant_rls_membership.up.sql)
- [database/migrations/sql/p6_46_harden_tenant_rls_membership.down.sql](file:///home/adamoutler/kanban/database/migrations/sql/p6_46_harden_tenant_rls_membership.down.sql)
- [database/migrations/scaffold.py](file:///home/adamoutler/kanban/database/migrations/scaffold.py)
- [kanban/api/deps.py](file:///home/adamoutler/kanban/kanban/api/deps.py)
- [kanban/api/v1/agent_definitions.py](file:///home/adamoutler/kanban/kanban/api/v1/agent_definitions.py)
- [kanban/auth/sessions/resolver.py](file:///home/adamoutler/kanban/kanban/auth/sessions/resolver.py)
- [kanban/webhooks/outbound_dispatcher.py](file:///home/adamoutler/kanban/kanban/webhooks/outbound_dispatcher.py)
- [docs/qa/KAN-789/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-789/git-diff.patch)
- [docs/qa/KAN-789/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-789/unit-test-results.txt)
- [docs/qa/KAN-789/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-789/build-check.txt)

## Architecture & Security Evaluation

1. **Workspace Membership Enforcement on `X-KB-Scope-Workspace`:**
   - Adds `kb_auth_can_access_workspace(UUID, UUID)` (`SECURITY DEFINER`, `OWNER TO kanban_migrator`, `SET search_path = pg_catalog, public`, `REVOKE ALL FROM PUBLIC`) returning `TRUE` only for `'ACTIVE'` principals with direct workspace membership, an active `role_bindings` entry in the target workspace, or server-scoped `'SERVER_ADMIN'`.
   - `resolve_scoped_workspace_id()` in `kanban/api/deps.py` (shared by `get_rls_session()` and `kanban/api/v1/agent_definitions.py`) enforces both `credential_boundary.allows_workspace(target_ws_id)` (`403 CREDENTIAL_SCOPE_VIOLATION`) and `kb_auth_can_access_workspace(:pid, :target_ws)` (`403 INSUFFICIENT_CAPABILITY`) whenever `target_ws_id != principal.workspace_id`. Unknown slugs safely fall back to `principal.workspace_id`.
   - `_resolve_subject_workspace()` in `kanban/auth/sessions/resolver.py` prevents untrusted `X-KB-Scope-Workspace` headers from overriding workspace-bound subject tokens and validates `kb_auth_can_access_workspace()` for global-tier subject tokens.

2. **Tenant RLS Membership & `project_id IS NULL` Hardening (`p6_46_harden_tenant_rls_membership`):**
   - Replaces workspace-only RLS policies across `webhook_subscriptions` (`SELECT` protecting `secret_ciphertext`, plus `INSERT`/`UPDATE` `USING`+`WITH CHECK`/`DELETE` requiring `WORKSPACE_ADMIN`/`SERVER_ADMIN` when `project_id IS NULL`), `webhook_deliveries`, `scm_webhook_deliveries`, `destructive_confirmation_tokens`, `import_entity_mappings`, `default_workflow_hooks`, and `workflow_hook_invocations`.
   - Updates `database/migrations/scaffold.py` (`TENANT_UP_TEMPLATE`) so all future scaffolded tenant tables pair `workspace_id = app_current_workspace_id()` with `(cardinality(app_effective_principal_set()) > 0 OR app_principal_has_role(NULL, ARRAY['SERVER_ADMIN']))`.
   - `OutboundWebhookDispatcher.dispatch_envelope()` in `kanban/webhooks/outbound_dispatcher.py` resolves active subscription creators via `list_webhook_dispatch_actors(:ws_id)` (`SECURITY DEFINER`) and executes delivery queries under creator RLS rather than `uuid.UUID(int=0)`.

## Verification & Quality Gates
- **New KAN-789 Security, API & Migration Lifecycle Tests (`-q -W error`):** `7 passed in 4.73s`
- **Database & Kanban Regression Suites:** `196 passed in 91.93s`
- **Coverage:** Combined **97%** (`database/tests/test_sec_dbrls_009.py` **100%**, `kanban/tests/api/test_sec_dbrls_009_api.py` **100%**, `kanban/api/deps.py` **98%**, `kanban/webhooks/outbound_dispatcher.py` **95%**, `kanban/auth/sessions/resolver.py` **92%** with 100% coverage on new `_resolve_subject_workspace`).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3817` files), `mypy` (`10` touched files, `0` issues), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes --all`, `check-migrations --static-only` (`111` migrations valid, single head `p6_46_harden_tenant_rls_membership`).
- **Non-Blocking QA Packet Advisory:** `kanban/auth/sessions/resolver.py` reports `92%` in `docs/qa/KAN-789/unit-test-results.txt` (all missed lines are untouched pre-existing branches while new `_resolve_subject_workspace` is 100% covered); consider including the full `kanban/tests/auth/` resolver slice if `reality-checker` enforces `>=95%` per-file on all touched files.
