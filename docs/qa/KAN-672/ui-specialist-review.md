# UI/UX Specialist Gate Review - KAN-672 (SEC-CNTWEB-016)

- **Ticket:** `KAN-672` (`[SEC-CNTWEB-016][MEDIUM] Unvalidated Outbound Webhook project_id and X-KB-Scope-Workspace caller.workspace_id Desynchronization`, CWE-639 / CWE-863 / CWE-284)
- **Merged `main` Commit Audited:** `b444bf4d58dbf048333e8026cb904106cefd09b3` (builder commit `7b061fb9f3d018fcdca5c5787347ec46229ccd37`)
- **Specialist Gate:** `ux-architect` (ArchitectUX - Read-Only Sandboxed Custom Subagent)
- **Verdict:** **APPROVED**

---

## 1. Scope & Artifacts Audited

Read and verified directly from disk at merged `main` commit `b444bf4d58dbf048333e8026cb904106cefd09b3`:

1. [deps.py](file:///home/adamoutler/kanban/kanban/api/deps.py#L258-L482) (`resolve_scoped_workspace_id`, `resolve_active_workspace_id`, and `get_rls_session`)
2. [webhooks.py](file:///home/adamoutler/kanban/kanban/api/v1/admin/webhooks.py#L46-L449) (`_verify_project_in_workspace` and all 6 `/api/v1/admin/webhooks` endpoints)
3. [repo_bindings.py](file:///home/adamoutler/kanban/kanban/api/v1/repo_bindings.py#L64-L478) (`list_repo_bindings`, `create_repo_binding`, `refresh_repo_binding`, `delete_repo_binding`) and project resolver [projects.py](file:///home/adamoutler/kanban/kanban/services/projects.py#L281-L296)
4. [attachments.py](file:///home/adamoutler/kanban/kanban/api/v1/attachments.py#L212-L379) (`_verify_project_upload_precheck`, `_verify_upload_permissions`, `upload_attachment`)
5. [test_sec_cntweb_016.py](file:///home/adamoutler/kanban/kanban/tests/api/test_sec_cntweb_016.py#L1-L1169)
6. [git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-672/git-diff.patch#L1-L1629)
7. [contract-sample.json](file:///home/adamoutler/kanban/docs/qa/KAN-672/contract-sample.json#L1-L132)

---

## 2. Frontend / UX & API Contract Compatibility Audit

### 2.1 Admin Studio Outbound Webhooks & RFC 7807 `404 PROJECT_NOT_FOUND` Handling
- **Project Ownership Guard:** [webhooks.py](file:///home/adamoutler/kanban/kanban/api/v1/admin/webhooks.py#L109-L126) introduces `_verify_project_in_workspace(session, project_id, workspace_id)` and invokes it whenever `body.project_id is not None` in `create_subscription` and `update_subscription`. Workspace-wide subscriptions (`project_id: null` or omitted) continue to succeed without friction.
- **Anti-Enumeration & Frontend Error Presentation:** Both foreign-workspace project UUIDs and nonexistent UUIDs return an identical HTTP `404` RFC 7807 document (`code: "PROJECT_NOT_FOUND"`), eliminating foreign-key constraint error oracles and matching `ApiProblem` `isNotFound(err)` UX handling.

### 2.2 Multi-Workspace `X-KB-Scope-Workspace` Synchronization Across Webhooks, Repo Bindings, and Attachments
- **Session-Bound Active Workspace Resolution:** `get_rls_session` validates `X-KB-Scope-Workspace`, binds `session.info["scoped_workspace_id"] = target_ws_id` and `session.info["workspace_id"] = target_ws_id`, and guarantees cleanup in `finally:`. `resolve_active_workspace_id(session, caller)` returns the active RLS workspace UUID with a safe fallback to `caller.workspace_id`.
- **Outbound Webhooks (`/api/v1/admin/webhooks`):** All 6 handlers filter, stamp `workspace_id`, evaluate `WorkspaceSettings.air_gap_mode`, and bind `[CRYP-04]` AES-256-GCM AAD against `active_ws_id`.
- **Git Repository Bindings UI (`WorkflowStudioPage` -> `GitRepoBindingsSection`):** `list_repo_bindings`, `create_repo_binding`, `refresh_repo_binding`, and `delete_repo_binding` synchronize `scoped_caller = replace(caller, workspace_id=active_ws_id)` and query `WorkspaceSettings.air_gap_mode` + `ProjectRepoBinding.workspace_id` against `active_ws_id`.
- **Editor & Media Attachment Uploads (`MarkdownEditor` -> `defaultUploadAttachment`):** `upload_attachment`, `_verify_project_upload_precheck`, and `_verify_upload_permissions` resolve `active_ws_id` and pass `scoped_caller` into `get_project_or_404` and `service.upload_attachment(..., workspace_id=active_ws_id)`.

### 2.3 Unchanged Request / Response DTOs & Security Headers
- All webhook, repository binding, and attachment request/response DTOs, status codes (`200`, `201`, `204`), timing floors, and `.svg`/`.pdf` sandbox CSP headers are completely unchanged.

---

## 3. UI Component, Style & Visual Regression Audit

- **Zero Frontend Asset Diff:** Confirmed from `docs/qa/KAN-672/git-diff.patch` that strictly 5 Python backend and test files were modified; zero `.tsx`, `.ts`, `.css`, or design token changes were introduced. Screenshots are N/A.

---

## 4. Final Verdict

**Verdict: `APPROVED`**

Merged `main` commit `b444bf4d58dbf048333e8026cb904106cefd09b3` closes CWE-639 / CWE-863 / CWE-284 cross-workspace `project_id` binding and `X-KB-Scope-Workspace` desynchronization while maintaining 100% frontend UX and wire compatibility.
