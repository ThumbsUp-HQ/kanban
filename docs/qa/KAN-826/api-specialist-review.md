# API Specialist Review - KAN-826 (SEC-DOMAIN-007)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-826` (`[SEC-DOMAIN-007][HIGH] Agent Lease Fencing Bypassed Across REST Issue Mutations and Missing Capability.EDIT in Lease Service`)
- **Commit Reviewed:** `7158286e` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/issues/lease_service.py](file:///home/adamoutler/kanban/kanban/issues/lease_service.py)
- [kanban/issues/workpad_service.py](file:///home/adamoutler/kanban/kanban/issues/workpad_service.py)
- [kanban/api/v1/issues.py](file:///home/adamoutler/kanban/kanban/api/v1/issues.py)
- [kanban/api/v1/issue_archive.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_archive.py)
- [kanban/api/v1/issue_delete.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_delete.py)
- [kanban/api/v1/issue_move.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_move.py)
- [kanban/api/v1/issue_workpad.py](file:///home/adamoutler/kanban/kanban/api/v1/issue_workpad.py)
- [kanban/api/v1/schemas/issues.py](file:///home/adamoutler/kanban/kanban/api/v1/schemas/issues.py)
- [kanban/api/v1/schemas/issue_move.py](file:///home/adamoutler/kanban/kanban/api/v1/schemas/issue_move.py)
- [kanban/services/issue_archive.py](file:///home/adamoutler/kanban/kanban/services/issue_archive.py)
- [kanban/services/issue_delete.py](file:///home/adamoutler/kanban/kanban/services/issue_delete.py)
- [kanban/services/issue_move.py](file:///home/adamoutler/kanban/kanban/services/issue_move.py)
- [docs/qa/KAN-826/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-826/git-diff.patch)
- [docs/qa/KAN-826/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-826/unit-test-results.txt)
- [docs/qa/KAN-826/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-826/build-check.txt)

## Architecture & Security Evaluation

1. **Lease Service Authorization, Row Locking & Admin Release Parity (`kanban/issues/lease_service.py`):**
   - Enforces `await require_capability(session, caller, issue.id, Capability.EDIT)` inside `acquire_or_renew_issue_lease()`, `heartbeat_issue_lease()`, and `release_issue_lease()`, blocking read-only viewers from locking or manipulating issue leases.
   - Locks the parent `Issue` row with `SELECT ... FOR UPDATE` (`populate_existing=True`) prior to reading and incrementing `issue.fencing_token`, eliminating concurrent fencing-token races.
   - Replaces the broken `caller.roles` attribute check in `release_issue_lease()` with `SELECT app_principal_has_role(:project_id, ARRAY['SERVER_ADMIN', 'WORKSPACE_ADMIN', 'PROJECT_ADMIN'])`, restoring administrative lease release.
   - Adds `resolve_fencing_token(*tokens)` returning HTTP `422 VALIDATION_FAILED` when conflicting `fencing_token` values are supplied across request body, `X-Kanban-Fencing-Token` header, and query parameter.

2. **Consistent Lease & Fencing Enforcement Across All Issue Mutation Endpoints:**
   - Accepts optional `fencing_token` (remaining optional when no foreign lease is active, preserving existing UI and REST client compatibility) and forwards it to `validate_caller_lease_and_fencing()` across `PATCH /issues/{issue_key}`, `POST /issues/{issue_ref}/archive`, `POST /issues/{issue_ref}/unarchive`, `DELETE /issues/{issue_ref}`, `POST /issues/{issue_ref}/restore`, `POST /issues/{issue_ref}/move`, and `PUT /issues/{issue_key}/workpad`.

## Verification & Quality Gates
- **Targeted Security Suite (`test_sec_domain_007.py -W error`):** `4 passed in 4.78s`
- **Storage & URL Contracts (`test_storage_and_url_contracts.py`):** `11 passed in 4.79s`
- **Combined Module Regression + Branch Coverage:** `103 passed in 142.97s`
- **Coverage:** Every touched file meets `>=95%` (`issue_archive.py` API 100%, `issue_delete.py` API 100%, `issue_move.py` API 100%, `issue_workpad.py` API 98%, `issues.py` API 96%, `lease_service.py` 97%, `workpad_service.py` 97%, `issue_archive.py` svc 97%, `issue_delete.py` svc 95%, `issue_move.py` svc 95%, `test_sec_domain_007.py` 100%; combined **97%**).
- **Static Gates (`build-check.txt`):** `ruff check`, `ruff format --check` (`3983` files), `mypy` (`1642` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes` - all clean with exit code `0`.
