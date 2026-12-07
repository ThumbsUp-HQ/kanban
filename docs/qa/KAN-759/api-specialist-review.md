# API Specialist Review - KAN-759 (SEC-AGENT-010)

- **Reviewer:** Backend Architect (API Specialist Gate)
- **Ticket:** `KAN-759` (`[SEC-AGENT-010][HIGH] Missing AAL2 MFA Enforcement on Workspace AI Provider and Agent Definition Administrative Routers`)
- **Commit Reviewed:** `40e445b4` (`main`)
- **Verdict:** **APPROVED**

## Scope & Files Audited
- [kanban/api/v1/admin/ai_providers.py](file:///home/adamoutler/kanban/kanban/api/v1/admin/ai_providers.py)
- [kanban/api/v1/agent_definitions.py](file:///home/adamoutler/kanban/kanban/api/v1/agent_definitions.py)
- [docs/qa/KAN-759/git-diff.patch](file:///home/adamoutler/kanban/docs/qa/KAN-759/git-diff.patch)
- [docs/qa/KAN-759/unit-test-results.txt](file:///home/adamoutler/kanban/docs/qa/KAN-759/unit-test-results.txt)
- [docs/qa/KAN-759/build-check.txt](file:///home/adamoutler/kanban/docs/qa/KAN-759/build-check.txt)

## Architecture & Security Evaluation

1. **Router-Level & Defense-in-Depth AAL2 Enforcement (`kanban/api/v1/admin/ai_providers.py`):**
   - Attaches `dependencies=[Depends(require_admin_aal2)]` directly to `workspace_router` (`/workspaces/{workspace}/ai-providers/*`) and binds `WorkspaceCaller = Annotated[PrincipalContext, Depends(require_admin_aal2)]`.
   - Adds `_assert_caller_aal2(caller)` inside `_assert_admin_for_scope()` to verify both `caller.aal_level >= AAL2_LEVEL` and admin-surface provenance (`boundary.surface == "admin"` and `has_aal2_provenance`) for MCP or bounded credentials, returning HTTP `403 AAL2_REQUIRED` on any AAL1 or non-admin token.

2. **Router-Level & Validation-Path AAL2 Enforcement (`kanban/api/v1/agent_definitions.py`):**
   - Attaches `dependencies=[Depends(require_admin_aal2)]` directly to `router` (`/workspaces/{workspace}/agent-definitions`, `/agent-definitions/{agent}*`, and `:validate`) and binds `Caller = Annotated[PrincipalContext, Depends(require_admin_aal2)]`.
   - Adds an explicit `caller.aal_level < AAL2_LEVEL` guard in `_authorize_validation_caller()` as defense-in-depth prior to `AgentDefinitionService.require_admin_role()`.

3. **Wire Compatibility:**
   - All AAL2-authenticated `SERVER_ADMIN`, `WORKSPACE_ADMIN`, and `PROJECT_ADMIN` callers retain identical DTO schemas, status codes, and CLI validation workflows.

## Verification & Quality Gates
- **Standalone Security Suite (`test_sec_agent_010.py -W error`):** `5 passed in 4.07s`
- **Agent Runtime Non-Regression (`agent/tests`):** `1167 passed in 44.07s` (plus `kanban-agent validate-tool-call --help` CLI smoke check)
- **Combined API Suite + Branch Coverage (`-W error`):** `64 passed in 38.08s` (plus `31 passed` aligned agent definitions API suite)
- **Coverage:** `kanban/api/v1/admin/ai_providers.py` **97%**, `kanban/api/v1/agent_definitions.py` **98%**, `test_sec_agent_010.py` **99%** (combined **98%**).
- **Static Gates (`build-check.txt`):** `ruff check .`, `ruff format --check .` (`3970` files), `mypy` (`1636` files), `lint-imports` (`2 kept, 0 broken`), `check_no_dashes` - all clean with exit code `0`.
