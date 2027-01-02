# KAN-983 Primary Source Excerpts

- Migration head: `p6_72_customizable_rework_breaker_bounds` (revises `p6_71_harden_rls_gucs_switch_and_era`)
  - `database/migrations/sql/p6_72_customizable_rework_breaker_bounds.up.sql`
    - `projects.default_max_rework_attempts SMALLINT NOT NULL DEFAULT 3 CHECK (BETWEEN 0 AND 20)`
    - `workflow_transition_hooks.max_rework_attempts` nullable (`NULL` = inherit project default), drops legacy auto-named `workflow_transition_hooks_max_rework_attempts_check` and adds `ck_workflow_transition_hooks_max_rework CHECK (max_rework_attempts IS NULL OR max_rework_attempts BETWEEN 0 AND 20)`
    - `default_workflow_hooks.max_rework_attempts` drops legacy auto-named `default_workflow_hooks_max_rework_attempts_check` and adds `chk_default_workflow_hooks_max_rework CHECK (max_rework_attempts BETWEEN 0 AND 20)`
- ORM models & tests: `database/models/projects.py` (`Project`), `database/models/workflow.py` (`WorkflowTransitionHook`, `DefaultWorkflowHook`), `database/tests/test_p1_17_models.py` (metadata + real PostgreSQL round-trip & CHECK enforcement tests), `database/tests/migrations/test_p6_72_customizable_rework_breaker_bounds_migration.py` (upgrade/downgrade/upgrade lifecycle test)
- Shared helpers: `kanban/workflows/gate_types.py`
  - `resolve_effective_max_rework_attempts(hook_max, project_default, fallback=3)` uses explicit `isinstance(..., int) and not isinstance(..., bool)` (never falsy `or`)
  - `compute_rework_remaining_attempts(streak, max_attempts, *, is_tripped=False)` returns `None` when disabled (`0`)
  - `format_rework_countdown_warning(streak, max_attempts, *, is_tripped)` emits singular/plural/locked warnings
- `IssueResponse` serialization: `kanban/api/v1/schemas/issues.py` & `kanban/services/issues.py`
  - Adds `rework_rejection_streak`, `rework_tripped_at`, `rework_max_attempts`, `rework_remaining_attempts` in both single and batch hydration paths and `compute_issue_etag`
- Bounds exposure: `kanban/api/v1/schemas/projects.py`, `kanban/services/projects.py`, `kanban/workflows/hooks_service.py` (`model_fields_set` PATCH null vs omitted + `effective_max_rework_attempts`), `kanban/api/v1/admin/default_workflow_hooks.py` (`ge=0, le=20`)
- Rejection & reset wiring: `kanban/workflows/async_gate.py`, `kanban/workflows/engine.py`, `kanban/api/v1/issue_workflow.py` (optional `ResetReworkBreakerRequest.note`)
- MCP error mapping & receipts: `mcp/errors.py`, `mcp/internal_client.py`, `mcp/surfaces/agent/complete_work.py`, `mcp/surfaces/agent/transition_ticket.py`, `mcp/tests/agent/test_rework_breaker_mcp_mapping.py`, `mcp/tests/agent/test_complete_work.py`
