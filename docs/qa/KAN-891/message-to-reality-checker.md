# Reality Checker Forensic Verification Packet - KAN-891

**Scope:** `N/A - Non-UI Schema/DB Ticket` (Raise DB, ORM, API & MCP workflow gate timeout ceiling to 60m / 3,600,000 ms, default `agency-reality-checker-done-gate` to 30m / 1,800,000 ms, and fix `PendingGateSummary.deadline_at` in both batch and single-issue serialization).

## 1. Core Non-QA Source, Migration & Test Files (`repo_read_file(path, start_line, end_line)`)

| File Path | Start Line | End Line | What to Verify |
| :--- | :---: | :---: | :--- |
| `database/migrations/versions/p6_65_raise_gate_timeout_ceiling_60m.py` | 1 | 28 | Linear head `down_revision = "p6_64_harden_manifest_role_bindings_rpc"` calling paired up/down SQL |
| `database/migrations/sql/p6_65_raise_gate_timeout_ceiling_60m.up.sql` | 1 | 44 | Raises 4 `CHECK` constraints (`projects`, `workflow_transition_hooks`, `default_workflow_hooks`, `agent_definitions`) to `3600000`; sets `agency-reality-checker-done-gate` `timeout_ms = 1800000` where unset/legacy without altering `system_instructions_md` |
| `database/migrations/sql/p6_65_raise_gate_timeout_ceiling_60m.down.sql` | 1 | 38 | Clamps rows `> 600000` back to `600000` before restoring `1000..600000` constraints |
| `database/models/projects.py` | 43 | 47 | `chk_projects_default_gate_timeout_ms` updated to `3600000` |
| `database/models/workflow.py` | 59 | 268 | `chk_workflow_transition_hooks_timeout_ms` and `chk_default_workflow_hooks_timeout_ms` updated to `3600000` |
| `database/models/agent_definition.py` | 26 | 30 | `chk_agent_definitions_timeout_ms` updated to `3600000` |
| `kanban/workflows/gate_types.py` | 14 | 81 | Exports `MAX_GATE_TIMEOUT_MS = 3_600_000` and `DEFAULT_RC_DONE_GATE_TIMEOUT_MS = 1_800_000`; `resolve_effective_gate_timeout_ms` rejects `bool` and clamps to `[1000, 3_600_000]` |
| `kanban/workflows/default_hooks.py` | 29 | 270 | `resolve_default_hook_timeout_ms` defaults `agency-reality-checker-done-gate` to `1_800_000` when `None`/`60000`/`600000` during materialization without altering Reality Checker prompt |
| `kanban/workflows/hooks_service.py` | 73 | 99 | `WorkflowHookCreateRequest` and `WorkflowHookUpdateRequest` `timeout_ms` raised to `le=3_600_000`; `update_hook` persists `timeout_ms` with `require_admin` + `require_aal2` |
| `kanban/api/v1/schemas/projects.py` | 56 | 110 | `ProjectCreate` and `ProjectPatch` `default_gate_timeout_ms` raised to `le=3_600_000` |
| `kanban/api/v1/admin/default_workflow_hooks.py` | 72 | 136 | `DefaultWorkflowHookCreateRequest` and `DefaultWorkflowHookUpdateRequest` `timeout_ms` raised to `le=3_600_000` behind `Depends(require_admin_aal2)` |
| `kanban/api/v1/admin/ai_schemas.py` | 13 | 40 | `_MAX_TIMEOUT_MS = 3_600_000` |
| `kanban/agents/schemas.py` | 43 | 220 | `AgentDefinitionCreate` (retaining `default=60000`) and `AgentDefinitionPatch` `timeout_ms` raised to `le=3_600_000` |
| `mcp/admin/tools/manage_ai_and_agent_runners.py` | 222 | 229 | `MANAGE_AI_AND_AGENT_RUNNERS_SCHEMA` `timeout_ms` `"maximum": 3600000` |
| `kanban/issues/serializers.py` | 78 | 150 | `resolve_pending_gate_deadline_at` + `resolve_pending_gate` outer-joins `Project` and applies `invocation.deadline_at` -> `resolve_effective_gate_timeout_ms(...)` fallback |
| `kanban/services/issues.py` | 1210 | 1255 | `_hydrate_batch_issue_context` uses `resolve_pending_gate_deadline_at` with `projects_by_id` for batch/single parity |
| `kanban/tests/workflows/test_gate_timeout_ceiling_60m.py` | 1 | 661 | 60m/30m schema/API/materialization/RC-prompt tests, `999`/`3600001` 422 rejections, and `PendingGateSummary` batch vs single-issue deadline parity |
| `database/tests/migrations/test_p6_65_raise_gate_timeout_ceiling_60m_migration.py` | 1 | 180 | Live PostgreSQL upgrade -> 30m backfill -> 60m update -> downgrade clamp -> re-upgrade test |

## 2. Summary of Proof & Specialist Reviews

- **Sacred Prompt Invariant:** `kanban/agents/reality_checker_persona.py` and `.agents/agents/reality-checker.md` are unmodified (`0` diff lines).
- **Specialist Reviews:** Approved in `api-specialist-review.md` and `ui-specialist-review.md`.
- **Tests & Coverage (`docs/qa/KAN-891/unit-test-results.txt`):** `73 passed in 59.89s` across live PostgreSQL (`test_gate_timeout_ceiling_60m.py`, `test_per_project_gate_timeout.py`, `test_default_workflow_hooks.py`, `test_agent_definitions_api.py`, `test_p1_17_models.py`, `test_agent_definitions_ddl.py`, `test_p6_65_raise_gate_timeout_ceiling_60m_migration.py`, `test_manage_ai_and_agent_runners_full.py`) under `-W error -W "ignore:invalid escape sequence:SyntaxWarning"` (for third-party `google.genai.types` docstring). `100%` line/branch coverage on `gate_types.py`, `workflows/__init__.py`, `database/models/workflow.py`, `database/models/agent_definition.py`, `98%` on `database/models/projects.py`, `95%` on `kanban/agents/schemas.py`.
- **Static Checks (`docs/qa/KAN-891/build-check.txt`):** `ruff check`, `ruff format --check` (`1459` files), `mypy` (`1869` files), `lint-imports` (`2 kept, 0 broken`), `scripts.check_no_dashes --all`, and `kanban-ctl db check-migrations --static-only` (`132` migrations, single head `p6_65_raise_gate_timeout_ceiling_60m`) all exited `0`.
- **Screenshots:** `N/A - Non-UI Schema/DB Ticket`.
