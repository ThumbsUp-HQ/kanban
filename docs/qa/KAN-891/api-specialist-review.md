# API and Backend Specialist Gate Review - KAN-891 (`[KB-GATE-60M-01]`)

- **Ticket:** `KAN-891` (`[KB-GATE-60M-01] Raise DB, ORM, API & MCP Gate Timeout Ceiling to 60m (3,600,000 ms), 30m Default & Fix PendingGateSummary Deadline`)
- **Reviewer:** `backend-architect` (Native Read-Only Custom Subagent)
- **Reviewed Commit:** `789611954651f0b2f3c685ee400a93d8480d1205`
- **Worktree Inspected:** `swarm-b-891-abd2779e`

---

## 1. Database Migration Chain, `CHECK` Constraints, Downgrade Clamping, and ORM Parity

- **Inspected Files:** `database/migrations/versions/p6_65_raise_gate_timeout_ceiling_60m.py`, `database/migrations/sql/p6_65_raise_gate_timeout_ceiling_60m.{up,down}.sql`, `database/models/projects.py:44-47`, `database/models/workflow.py:60-63`, `265-268`, and `database/models/agent_definition.py:27-30`.
- **Findings:**
  - `p6_65_raise_gate_timeout_ceiling_60m` cleanly revises `p6_64_harden_manifest_role_bindings_rpc` with zero explicit transaction-control statements (`BEGIN`/`COMMIT`/`ROLLBACK`) and passes `kanban-ctl db check-migrations --static-only` (`132` migrations valid, single head).
  - All 4 PostgreSQL `CHECK` constraints (`chk_projects_default_gate_timeout_ms`, `chk_workflow_transition_hooks_timeout_ms`, `chk_default_workflow_hooks_timeout_ms`, and `chk_agent_definitions_timeout_ms`) and their 4 SQLAlchemy ORM `CheckConstraint` definitions match verbatim at `BETWEEN 1000 AND 3600000` (`1s..60m`), dropping legacy auto-named constraints (`default_workflow_hooks_timeout_ms_check`, `agent_definitions_timeout_ms_check`) with `IF EXISTS`.
  - `.up.sql` updates `default_workflow_hooks`, `workflow_transition_hooks`, and `agent_definitions` for `agency-reality-checker-done-gate` / `reality-checker` / `agency-reality-checker` to `1800000` ms (`30m`) only where unset or still at legacy `60000`/`600000` defaults, preserving custom overrides and leaving `manifest_sha256` valid (`compute_hook_manifest_sha256` does not hash `timeout_ms`).
  - `.down.sql` clamps rows with `timeout_ms > 600000` (and `default_gate_timeout_ms > 600000`) back to `600000` across all 4 tables prior to restoring `BETWEEN 1000 AND 600000` constraints, verified across `upgrade -> downgrade -> upgrade` in `MigrationHarness`.

## 2. Timeout Resolution, `30m` RC Done Gate Default, and Sacred Prompt Invariant

- **Inspected Files:** `kanban/workflows/gate_types.py:14-15`, `57-81`, `kanban/workflows/default_hooks.py:29-43`, `260-264`, and `docs/qa/KAN-891/git-diff.patch`.
- **Findings:**
  - `kanban/workflows/gate_types.py` (re-exported via `kanban/workflows/__init__.py`) defines `MAX_GATE_TIMEOUT_MS: Final[int] = 3_600_000` and `DEFAULT_RC_DONE_GATE_TIMEOUT_MS: Final[int] = 1_800_000`. `resolve_effective_gate_timeout_ms()` preserves its signature and `hook -> project -> agent -> fallback (60000)` precedence, guards against Python `bool` inputs across all parameters, and clamps to `[1000, 3_600_000]`.
  - `resolve_default_hook_timeout_ms()` in `kanban/workflows/default_hooks.py` defaults `agency-reality-checker-done-gate` templates (matched case-insensitively by hook `name` or `@`-stripped `agent_slug`) to `1_800_000` ms when `timeout_ms in (None, 60_000, 600_000)`, while preserving explicit non-legacy values (such as `3_600_000`) and leaving generic `AgentDefinitionCreate.timeout_ms` default at `60000`.
  - **Sacred `Reality Checker` Prompt Invariant Verified:** `git-diff.patch`, `changed-files-manifest.txt`, and migration/API assertions against `CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD` confirm zero edits to `.agents/agents/reality-checker.md`, `kanban/agents/reality_checker_persona.py`, `HARDENED_RC_GATE_PREAMBLE`, `auditor.py`, `llms_txt.py`, or `agent_definitions.system_instructions_md`.

## 3. REST API Schemas, MCP Admin Schema, and Admin AAL2 Protection

- **Inspected Files:** `kanban/api/v1/schemas/projects.py:57-62`, `101-108`, `kanban/workflows/hooks_service.py:74-98`, `kanban/api/v1/admin/default_workflow_hooks.py:1-30`, `74-76`, `127-131`, `kanban/api/v1/admin/ai_schemas.py:13-17`, `kanban/agents/schemas.py:45`, `216`, and `mcp/admin/tools/manage_ai_and_agent_runners.py:223-228`.
- **Findings:**
  - Every Pydantic and MCP JSON Schema upper bound (`ProjectCreate`, `ProjectPatch`, `WorkflowHookCreateRequest`, `WorkflowHookUpdateRequest`, `DefaultWorkflowHookCreateRequest`, `DefaultWorkflowHookUpdateRequest`, `_MAX_TIMEOUT_MS` for AI provider settings, `AgentDefinitionCreate`, `AgentDefinitionPatch`, and `MANAGE_AI_AND_AGENT_RUNNERS_SCHEMA["properties"]["timeout_ms"]["maximum"]`) is raised consistently to `3_600_000` (`ge=1000, le=3_600_000`), returning HTTP `422` on `999` and `3_600_001`.
  - All `/api/v1/admin/*` router/route AAL2 dependencies (`Depends(require_admin_aal2)`) remain intact.

## 4. `PendingGateSummary.deadline_at` Parity Across Single-Issue and Batch Endpoints

- **Inspected Files:** `kanban/issues/serializers.py:78-145` and `kanban/services/issues.py:102-106`, `1237-1249`.
- **Findings:**
  - `resolve_pending_gate_deadline_at(invocation, hook, project, agent_def)` (`kanban/issues/serializers.py:78-93`) returns `invocation.deadline_at` directly when persisted and falls back to `invocation.started_at + dt.timedelta(milliseconds=resolve_effective_gate_timeout_ms(hook_timeout_ms=hook.timeout_ms, project_default_timeout_ms=project.default_gate_timeout_ms if project else None, agent_timeout_ms=agent_def.timeout_ms if agent_def else None))` for legacy `NULL` rows.
  - Wired identically into both single-issue `resolve_pending_gate()` (`outerjoin(Project, Project.id == WorkflowTransitionExecution.project_id)`) and batch `_hydrate_batch_issue_context()` (reusing pre-fetched `projects_by_id.get(execution.project_id)` with zero N+1 SQL queries), eliminating the `60000` ms `agent_def` fallback discrepancy between `GET /api/v1/issues/{key}` and `GET /api/v1/projects/{key}/issues`.

## 5. Test Coverage and Static Analysis Verification

- **Unit, API, MCP, and Migration Suites (`docs/qa/KAN-891/unit-test-results.txt`):** `73 passed` against live PostgreSQL including `MigrationHarness` upgrade/downgrade clamping, DDL boundary tests, REST API roundtrips (`1_800_000` and `3_600_000` accepted; `999` and `3_600_001` rejected with `422`), MCP `upsert_agent_definition` `30m`/`60m` roundtrips, and single-issue vs batch `PendingGateSummary.deadline_at` parity.
- **Static Analysis (`docs/qa/KAN-891/build-check.txt`):** `ruff check`, `ruff format --check` (`1459` files), `mypy` (`1869` source files, `0` issues), `lint-imports` (`2 kept, 0 broken`), `check-migrations --static-only`, and `scripts.check_no_dashes --all` all passed with exit code `0`.

Verdict: APPROVED
