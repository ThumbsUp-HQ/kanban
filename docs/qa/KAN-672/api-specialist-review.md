# API Specialist Gate Review - KAN-672 (SEC-CNTWEB-016)

- **Ticket:** `KAN-672` (`[SEC-CNTWEB-016][MEDIUM] Unvalidated Cross-Workspace project_id in Admin Webhooks and X-KB-Scope-Workspace RLS Desync`, `CWE-284` / `CWE-639` / `CWE-863`)
- **Evaluated Commit (`main`):** `b444bf4d58dbf048333e8026cb904106cefd09b3` (builder commit `7b061fb9f3d018fcdca5c5787347ec46229ccd37`)
- **Reviewer Role:** `backend-architect` (Native Custom Subagent - API Specialist Gate)
- **Verdict:** `APPROVED`

---

## 1. Scope & Artifacts Inspected Directly from Disk

- `kanban/api/deps.py` (`L1-L493`, specifically `resolve_active_workspace_id` at `L420-L434` and `get_rls_session` at `L436-L482`)
- `kanban/api/v1/admin/webhooks.py` (`L1-L449`, specifically `_verify_project_in_workspace` at `L109-L126` and all 6 CRUD/delivery endpoints at `L184-L449`)
- `kanban/api/v1/repo_bindings.py` (`L1-L478`, specifically `L179-L478`)
- `kanban/api/v1/attachments.py` (`L1-L573`, specifically `L212-L379` and `L381-L573`)
- `kanban/tests/api/test_sec_cntweb_016.py` (`L1-L1169`)
- `docs/qa/KAN-672/git-diff.patch` (`L1-L1629`)
- `docs/qa/KAN-672/unit-test-results.txt` (`L1-L621`)
- `docs/qa/KAN-672/contract-sample.json` (`L1-L132`)
- `docs/qa/KAN-672/build-check.txt` (`L1-L31`) and `docs/qa/KAN-672/message-to-reality-checker.md` (`L1-L43`)

---

## 2. Security Closure & Architectural Audit (`SEC-CNTWEB-016`)

### 2.1 Fail-Closed Cross-Workspace `project_id` Validation & Zero FK Oracle (`PASS`)
- In `kanban/api/v1/admin/webhooks.py:109-126`, `_verify_project_in_workspace(session, project_id, workspace_id)` executes `select(Project.id).where(Project.id == project_id, Project.workspace_id == workspace_id)` inside the caller's `kanban_app` `FORCE ROW LEVEL SECURITY` transaction.
- Enforced in both `create_subscription` (`kanban/api/v1/admin/webhooks.py:234-235`) and `update_subscription` (`kanban/api/v1/admin/webhooks.py:332-334`) whenever `body.project_id is not None`, prior to target URL validation, secret sealing, or `session.flush()`.
- Both foreign-workspace `project_id` UUIDs and nonexistent UUIDs deterministically raise an identical RFC 7807 `404 ProblemException` (`code="PROJECT_NOT_FOUND"`) inside the `25.0ms` `timing_floor`, eliminating PostgreSQL foreign-key vs. RLS error differentials (`IntegrityError`) and preventing cross-tenant project bindings for both `WORKSPACE_ADMIN` and `SERVER_ADMIN`.
- Workspace-wide subscriptions (`project_id=None`) continue to succeed without regression.

### 2.2 Active RLS `workspace_id` Synchronization Under `X-KB-Scope-Workspace` (`PASS`)
- **Session Context Exposure & Cleanup (`kanban/api/deps.py:420-482`):**
  - `get_rls_session` resolves and authorizes `target_ws_id` via `resolve_scoped_workspace_id`, binds `RLSContext(workspace_id=target_ws_id)`, exposes `session.info["workspace_id"] = target_ws_id` alongside `session.info["scoped_workspace_id"] = target_ws_id`, and pops all keys in `finally:`.
  - `resolve_active_workspace_id(session, caller)` returns `session.info.get("workspace_id")` (or `scoped_workspace_id` when typed as `uuid.UUID`), falling back safely to `caller.workspace_id`.
- **Router-Level Synchronization:**
  - `kanban/api/v1/admin/webhooks.py`: All 6 endpoints bind queries, `WorkspaceSettings.air_gap_mode` checks, and `WebhookSubscription.workspace_id` stamping to `active_ws_id`.
  - `kanban/api/v1/repo_bindings.py`: All 4 endpoints resolve `active_ws_id` and pass `scoped_caller = replace(caller, workspace_id=active_ws_id)` into `get_project_or_404` and `record_repo_binding_metric`.
  - `kanban/api/v1/attachments.py`: `_verify_project_upload_precheck`, `_verify_upload_permissions`, and `upload_attachment` use `active_ws_id` and `scoped_caller`, synchronizing `get_project_or_404`, `evaluate_granular_permissions`, `require_permissions`, `Issue.workspace_id` lookup, `Attachment.workspace_id` stamping, and `ActivityRecord.workspace_id`.

### 2.3 Cascading Storage & Cryptographic Contracts (`CRYP-04`, `STOR-02`, `URI-02`) and `KAN-671` KEK Parity (`PASS`)
- **`CRYP-04` AAD Symmetry:** Both `create_subscription` and `update_subscription` seal outbound webhook secrets with `aad = f"kanban/webhook-sub/v1|{sub_id}|{active_ws_id}".encode()`, matching `sub.workspace_id = active_ws_id` and `OutboundWebhookDispatcher._unseal_secret`.
- **`KAN-671` (`SEC-CNTWEB-015`) Preservation:** Both `kanban/api/v1/admin/webhooks.py` and `kanban/api/v1/repo_bindings.py` preserve `_get_kek = get_kek_provider` from `kanban/api/v1/kek_deps.py`.
- **Admin Route AAL2 Integrity:** Router-level and parameter-level `Depends(require_admin_aal2)` remain intact on `/api/v1/admin/webhooks`.

---

## 3. Wire Contract, Test Execution & Coverage Verification

- **Primary Security & Content Regression Run:** `268 passed in 47.23s` (`-W error`, `0` failures).
- **Extended Multi-Module API & Coverage Run:** `314 passed in 85.40s` (`-W error`, `0` failures):
  - `kanban/api/deps.py`: **`99%`** (`234` stmts, `0` miss, `92` branch, `2` brpart)
  - `kanban/api/v1/admin/webhooks.py`: **`99%`** (`179` stmts, `1` miss, `32` branch, `1` brpart)
  - `kanban/api/v1/attachments.py`: **`95%`** (`240` stmts, `5` miss, `84` branch, `11` brpart)
  - `kanban/api/v1/repo_bindings.py`: **`99%`** (`191` stmts, `1` miss, `36` branch, `1` brpart)
  - **`TOTAL`: `98%` (`844` stmts, `7` miss, `244` branch, `15` brpart)**
- **Static & Architecture Gates:** `ruff check .`, `ruff format --check .`, `mypy` (`0` issues), `lint-imports` (`2 kept, 0 broken`), and `python -m scripts.check_no_dashes --all` all exited `0`.

---

## 4. Final Gate Sign-Off

**Verdict: `APPROVED`**

Commit `b444bf4d58dbf048333e8026cb904106cefd09b3` closes `SEC-CNTWEB-016` fail-closed across all 4 modules with `95%-99%` module coverage and 100% REST wire contract stability.
