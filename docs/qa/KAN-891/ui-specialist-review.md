# UI, UX & AX Specialist Gate Review - KAN-891

- **Ticket:** `KAN-891` (`[KB-GATE-60M-01] Raise DB, ORM, API & MCP Gate Timeout Ceiling to 60m (3,600,000 ms), 30m Default & Fix PendingGateSummary Deadline`)
- **Commit Audited:** `789611954651f0b2f3c685ee400a93d8480d1205`
- **Reviewer:** `ux-architect` (Native Read-Only Custom Subagent)
- **Screenshots:** `N/A - Non-UI Schema/DB Ticket` (pure database `CHECK` constraint migration, ORM parity, Pydantic/MCP timeout validator bounds, and `PendingGateSummary` backend serializer alignment; zero frontend component or CSS modifications)

## 1. UI Countdown Accuracy & List/Detail State Alignment (`PendingGateSummary.deadline_at`)

- **Unified `resolve_pending_gate_deadline_at()` Across Detail & Batch Endpoints (`kanban/issues/serializers.py:78-92, 138-140` & `kanban/services/issues.py:1239-1240`):** Both single-issue detail reads (`GET /api/v1/issues/{issue_key}`) and batch board/list hydration (`GET /api/v1/projects/{project_key}/issues`) previously ignored `invocation.deadline_at`, `hook.timeout_ms`, and `project.default_gate_timeout_ms`, falling back to `agent_def.timeout_ms or 60000`. Centralizing both paths onto `resolve_pending_gate_deadline_at()` guarantees:
  1. Persisted `invocation.deadline_at` (`DateTime(timezone=True)`) is returned directly whenever non-null, so live UI gate countdown banners on board cards, list rows, and issue drawers remain byte-for-byte synchronized and never hit `00:00` prematurely at 60s or 10m during 30m-60m audits.
  2. Legacy/null `invocation.deadline_at` rows fall back cleanly through `resolve_effective_gate_timeout_ms(hook_timeout_ms, project_default_timeout_ms, agent_timeout_ms)` clamped to `[1000, 3_600_000]` ms (rejecting `bool` values in every precedence slot).
- **30-Minute `Reality Checker` Default Without Prompt Drift:** `DEFAULT_RC_DONE_GATE_TIMEOUT_MS = 1_800_000` (`gate_types.py:15`), `resolve_default_hook_timeout_ms()` (`default_hooks.py:29-43`), and linear migration `p6_65_raise_gate_timeout_ceiling_60m` upgrade unset or legacy (`60000` / `600000` ms) `agency-reality-checker-done-gate` hooks and agent definitions to `1,800,000` ms (`30m`) while leaving `system_instructions_md` (`CANONICAL_REALITY_CHECKER_SYSTEM_INSTRUCTIONS_MD`) 100% untouched.

## 2. Admin Studio, OpenAPI & MCP Schema Contract Clarity

- **Consistent `1,000..3,600,000` ms Bounds & Field Copy:** All 4 DB/ORM `CHECK` constraints (`projects`, `workflow_transition_hooks`, `default_workflow_hooks`, `agent_definitions`), all REST Pydantic schemas (`ProjectCreate`/`ProjectPatch`, `WorkflowHookCreateRequest`/`WorkflowHookUpdateRequest`, `DefaultWorkflowHookCreateRequest`/`DefaultWorkflowHookUpdateRequest`, `AgentDefinitionCreate`/`AgentDefinitionPatch`, `ProviderConfigCreate`/`ProviderConfigUpdate`), and `/mcp/admin` `MANAGE_AI_AND_AGENT_RUNNERS_SCHEMA` (`maximum: 3600000`) uniformly enforce `[1000, 3_600_000]` ms, advertise updated `1000..3600000` OpenAPI descriptions, and return clean `422` validation errors on `999` or `3_600_001` ms.

## 3. Test, Migration & Static Build Verification

- **Live PostgreSQL, Migration & API Tests (`unit-test-results.txt`):** `73/73` tests passed across `test_gate_timeout_ceiling_60m.py`, `test_per_project_gate_timeout.py`, `test_p6_65_raise_gate_timeout_ceiling_60m_migration.py`, `test_agent_definitions_ddl.py`, `test_agent_definitions_api.py`, and `test_manage_ai_and_agent_runners_full.py` (`100%` coverage on `gate_types.py`, `workflow.py`, `agent_definition.py`; `95%` on `agents/schemas.py`; `98%` on `projects.py`). Includes full single-issue vs batch-list `pending_gate.deadline_at` HTTP parity assertions and upgrade -> downgrade clamp -> re-upgrade migration verification.
- **Static & Architecture Gates (`build-check.txt`):** `ruff check`, `ruff format --check`, `mypy` (`1869` files), `lint-imports` (`2 kept, 0 broken`), `scripts.check_no_dashes --all`, and `kanban-ctl db check-migrations --static-only` (`132` migrations valid, single head `p6_65_raise_gate_timeout_ceiling_60m`) all exited `0`.

Verdict: APPROVED
