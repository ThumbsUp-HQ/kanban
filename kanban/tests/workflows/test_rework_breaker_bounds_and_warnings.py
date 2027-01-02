# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: D102, FBT003
"""Unit tests for KAN-983 rework breaker bounds, countdown warnings, and MCP mapping."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock, MagicMock, patch

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

import pytest
from pydantic import ValidationError
from sqlalchemy import Table

from database.models.projects import Project
from database.models.workflow import DefaultWorkflowHook, WorkflowTransitionHook
from kanban.api.problems import ProblemException
from kanban.api.v1.admin.default_workflow_hooks import (
    DefaultWorkflowHookCreateRequest,
    DefaultWorkflowHookUpdateRequest,
)
from kanban.api.v1.issue_workflow import ResetReworkBreakerRequest
from kanban.api.v1.schemas.issue_provenance import CreatorPrincipalSummary, IssueProvenance
from kanban.api.v1.schemas.issues import (
    ArchiveEligibility,
    IssueResponse,
    PrioritySummary,
    StateSummary,
)
from kanban.api.v1.schemas.projects import ProjectCreate, ProjectPatch
from kanban.api.v1.workflow_hooks import update_workflow_hook
from kanban.services.issues import compute_issue_etag, serialize_issue, serialize_issues_batch
from kanban.workflows.async_gate import GateCoordinator, _gate_result_from_row, format_veto_comment
from kanban.workflows.engine import TransitionEngine
from kanban.workflows.gate_types import (
    compute_rework_remaining_attempts,
    format_rework_countdown_warning,
    resolve_effective_max_rework_attempts,
)
from kanban.workflows.hooks_service import (
    WorkflowHookCreateRequest,
    WorkflowHookResponse,
    WorkflowHookService,
    WorkflowHookUpdateRequest,
)


def _make_issue_response(**overrides: object) -> IssueResponse:
    now = datetime.now(UTC)
    uid = uuid.uuid4()
    defaults: dict[str, object] = {
        "id": uid,
        "object_id": uid,
        "key": "KAN-1",
        "summary": "Test issue",
        "description_markdown": "Body",
        "description_sha256": "a" * 64,
        "state": StateSummary(id=uuid.uuid4(), name="In Progress", group="started"),
        "priority": PrioritySummary(slug="medium", label="Medium"),
        "board_rank": "a0",
        "created_by_id": uid,
        "provenance": IssueProvenance(
            created_by=CreatorPrincipalSummary(id=str(uid), handle="alice"),
            original_created_by=CreatorPrincipalSummary(id=str(uid), handle="alice"),
            overridden=False,
        ),
        "capabilities": ["VIEW", "EDIT"],
        "created_at": now,
        "updated_at": now,
        "archive_eligibility": ArchiveEligibility(allowed=False, reason="active"),
    }
    defaults.update(overrides)
    return IssueResponse(**defaults)  # type: ignore[arg-type]


class TestReworkBreakerHelpers:
    """Tests for resolve_effective_max_rework_attempts and warning formatters."""

    def test_precedence_and_zero_not_falsy(self) -> None:
        assert resolve_effective_max_rework_attempts(0, 5) == 0
        assert resolve_effective_max_rework_attempts(None, 0) == 0
        assert resolve_effective_max_rework_attempts(None, None) == 3
        assert resolve_effective_max_rework_attempts(7, 2) == 7
        assert resolve_effective_max_rework_attempts(None, 12) == 12
        assert resolve_effective_max_rework_attempts(None, None, fallback=5) == 5

    def test_clamping_and_bool_guard(self) -> None:
        assert resolve_effective_max_rework_attempts(-5, 3) == 0
        assert resolve_effective_max_rework_attempts(99, 3) == 20
        assert resolve_effective_max_rework_attempts(True, 4) == 4
        assert resolve_effective_max_rework_attempts(False, 6) == 6

    def test_remaining_attempts(self) -> None:
        assert compute_rework_remaining_attempts(0, 0) is None
        assert compute_rework_remaining_attempts(5, 0, is_tripped=True) is None
        assert compute_rework_remaining_attempts(1, 3) == 2
        assert compute_rework_remaining_attempts(2, 3) == 1
        assert compute_rework_remaining_attempts(3, 3) == 0
        assert compute_rework_remaining_attempts(1, 3, is_tripped=True) == 0
        assert compute_rework_remaining_attempts(10, 3) == 0

    def test_countdown_warning_messages(self) -> None:
        assert format_rework_countdown_warning(1, 0, is_tripped=False) is None
        assert format_rework_countdown_warning(1, 0, is_tripped=True) is None
        assert format_rework_countdown_warning(1, 3, is_tripped=False) == (
            "This ticket will become locked, requiring human intervention, "
            "in 2 more failed attempts"
        )
        assert format_rework_countdown_warning(2, 3, is_tripped=False) == (
            "This ticket will become locked, requiring human intervention, in 1 more failed attempt"
        )
        assert (
            format_rework_countdown_warning(3, 3, is_tripped=False)
            == "This ticket is now locked and requires human intervention to clear"
        )
        assert (
            format_rework_countdown_warning(1, 3, is_tripped=True)
            == "This ticket is now locked and requires human intervention to clear"
        )

    def test_format_veto_comment_with_and_without_warning(self) -> None:
        without = format_veto_comment(
            "rc-gate", "in_app_sdk", "In Progress", "Done", "Missing proof"
        )
        assert "> Warning:" not in without

        warning = format_rework_countdown_warning(2, 3, is_tripped=False)
        with_warn = format_veto_comment(
            "rc-gate",
            "in_app_sdk",
            "In Progress",
            "Done",
            "Missing proof",
            grade="F",
            rework_warning=warning,
        )
        assert "> Warning: This ticket will become locked" in with_warn
        assert "1 more failed attempt" in with_warn


class TestSchemasAndOrmMetadata:
    """Tests for 0..20 schema bounds, explicit null PATCH semantics, and ORM metadata."""

    def test_project_schemas_bounds(self) -> None:
        p0 = ProjectCreate(identifier="KAN", name="Alpha", default_max_rework_attempts=0)
        assert p0.default_max_rework_attempts == 0
        p20 = ProjectCreate(identifier="KAN", name="Alpha", default_max_rework_attempts=20)
        assert p20.default_max_rework_attempts == 20
        assert ProjectCreate(identifier="KAN", name="Alpha").default_max_rework_attempts == 3

        with pytest.raises(ValidationError):
            ProjectCreate(identifier="KAN", name="Alpha", default_max_rework_attempts=-1)
        with pytest.raises(ValidationError):
            ProjectCreate(identifier="KAN", name="Alpha", default_max_rework_attempts=21)

        assert ProjectPatch(default_max_rework_attempts=0).default_max_rework_attempts == 0
        with pytest.raises(ValidationError):
            ProjectPatch(default_max_rework_attempts=21)

    def test_workflow_hook_schemas_bounds_and_null_distinction(self) -> None:
        h_default = WorkflowHookCreateRequest(
            name="Gate",
            to_state="Done",
            hook_kind="agent_interceptor",
            agent="reality-checker",
        )
        assert h_default.max_rework_attempts is None

        h_zero = WorkflowHookCreateRequest(
            name="Gate",
            to_state="Done",
            hook_kind="agent_interceptor",
            agent="reality-checker",
            max_rework_attempts=0,
        )
        assert h_zero.max_rework_attempts == 0

        with pytest.raises(ValidationError):
            WorkflowHookCreateRequest(
                name="Gate",
                to_state="Done",
                hook_kind="agent_interceptor",
                agent="reality-checker",
                max_rework_attempts=-1,
            )
        with pytest.raises(ValidationError):
            WorkflowHookCreateRequest(
                name="Gate",
                to_state="Done",
                hook_kind="agent_interceptor",
                agent="reality-checker",
                max_rework_attempts=21,
            )

        patch_omitted = WorkflowHookUpdateRequest(name="Renamed")
        assert "max_rework_attempts" not in patch_omitted.model_fields_set

        patch_null = WorkflowHookUpdateRequest(max_rework_attempts=None)
        assert "max_rework_attempts" in patch_null.model_fields_set
        assert patch_null.max_rework_attempts is None

        resp = WorkflowHookResponse(
            id=str(uuid.uuid4()),
            name="Gate",
            from_state=None,
            to_state="Done",
            hook_kind="agent_interceptor",
            sort_rank="a0",
            failure_policy="fail_closed",
            manifest_sha256="a" * 64,
            is_enabled=True,
            allowed_mutable_fields=[],
            max_rework_attempts=0,
            effective_max_rework_attempts=0,
        )
        assert resp.max_rework_attempts == 0
        assert resp.effective_max_rework_attempts == 0

    def test_default_workflow_hook_schemas_allow_zero(self) -> None:
        create = DefaultWorkflowHookCreateRequest(
            name="Sys Gate",
            scope_kind="system",
            to_state_name="Done",
            agent_slug="reality-checker",
            max_rework_attempts=0,
        )
        assert create.max_rework_attempts == 0
        upd = DefaultWorkflowHookUpdateRequest(max_rework_attempts=0)
        assert upd.max_rework_attempts == 0

        with pytest.raises(ValidationError):
            DefaultWorkflowHookCreateRequest(
                name="Sys Gate",
                scope_kind="system",
                to_state_name="Done",
                agent_slug="reality-checker",
                max_rework_attempts=-1,
            )
        with pytest.raises(ValidationError):
            DefaultWorkflowHookUpdateRequest(max_rework_attempts=21)

    def test_reset_rework_breaker_request_note_bounds(self) -> None:
        assert ResetReworkBreakerRequest().note is None
        assert ResetReworkBreakerRequest(note="Cleared after manual fix").note == (
            "Cleared after manual fix"
        )
        with pytest.raises(ValidationError):
            ResetReworkBreakerRequest(note="x" * 501)

    def test_issue_response_fields_and_etag(self) -> None:
        base = _make_issue_response()
        assert base.rework_rejection_streak == 0
        assert base.rework_tripped_at is None
        assert base.rework_max_attempts == 3
        assert base.rework_remaining_attempts is None

        updated = _make_issue_response(
            id=base.id,
            object_id=base.object_id,
            created_by_id=base.created_by_id,
            state=base.state,
            priority=base.priority,
            provenance=base.provenance,
            created_at=base.created_at,
            updated_at=base.updated_at,
            rework_rejection_streak=2,
            rework_max_attempts=3,
            rework_remaining_attempts=1,
        )
        assert compute_issue_etag(base, base.updated_at) != compute_issue_etag(
            updated, updated.updated_at
        )

    def test_orm_column_and_constraint_parity(self) -> None:
        proj_table = Project.__table__
        assert isinstance(proj_table, Table)
        proj_col = proj_table.c.default_max_rework_attempts
        assert proj_col.nullable is False
        proj_checks = {c.name for c in proj_table.constraints if c.name}
        assert "chk_projects_default_max_rework_attempts" in proj_checks

        hook_table = WorkflowTransitionHook.__table__
        assert isinstance(hook_table, Table)
        hook_col = hook_table.c.max_rework_attempts
        assert hook_col.nullable is True
        hook_checks = {c.name for c in hook_table.constraints if c.name}
        assert "ck_workflow_transition_hooks_max_rework" in hook_checks

        tpl_table = DefaultWorkflowHook.__table__
        assert isinstance(tpl_table, Table)
        tpl_checks = {c.name for c in tpl_table.constraints if c.name}
        assert "chk_default_workflow_hooks_max_rework" in tpl_checks

    def test_gate_result_from_row_forwards_rework_fields(self) -> None:
        exec_id = uuid.uuid4()
        res = _gate_result_from_row(
            exec_id,
            "rejected",
            {
                "decision": "reject",
                "reason": "Fix tests",
                "rework_rejection_streak": 2,
                "rework_max_attempts": 3,
                "rework_remaining_attempts": 1,
                "rework_warning": "1 more failed attempt",
            },
        )
        assert res["rework_rejection_streak"] == 2
        assert res["rework_max_attempts"] == 3
        assert res["rework_remaining_attempts"] == 1
        assert res["rework_warning"] == "1 more failed attempt"


def _scalar_result(value: object) -> MagicMock:
    res = MagicMock()
    res.scalar_one_or_none.return_value = value
    res.scalar_one.return_value = value
    return res


class TestTimeoutAndSystemErrorNeverIncrementBreaker:
    """Blocking #1 proof: timeouts and system errors never increment streak or emit warnings."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("code", "expected_status", "expected_kind", "expected_sys_err"),
        [
            ("GATE_TIMEOUT", "timed_out", "timeout", False),
            ("AGENT_RUNTIME_ERROR", "rejected", "system_error", True),
        ],
    )
    async def test_record_failure_timeout_and_system_error_do_not_increment_or_warn(
        self,
        code: str,
        expected_status: str,
        expected_kind: str,
        expected_sys_err: bool,  # noqa: FBT001
    ) -> None:
        ws_id = uuid.uuid4()
        proj_id = uuid.uuid4()
        issue_id = uuid.uuid4()
        hook_id = uuid.uuid4()
        exec_id = uuid.uuid4()
        from_state_id = uuid.uuid4()
        to_state_id = uuid.uuid4()
        principal_id = uuid.uuid4()
        now = datetime.now(UTC)

        execution = SimpleNamespace(
            id=exec_id,
            workspace_id=ws_id,
            project_id=proj_id,
            issue_id=issue_id,
            invoking_principal_id=principal_id,
            from_state_id=from_state_id,
            to_state_id=to_state_id,
            status="pending_async",
            verdict_json=None,
            completed_at=None,
            created_at=now,
        )
        invocation = SimpleNamespace(
            id=uuid.uuid4(),
            execution_id=exec_id,
            hook_id=hook_id,
            status="running",
            error_code=None,
            output_json={"actor_channel": "agent_delegated"},
            completed_at=None,
        )
        issue = SimpleNamespace(
            id=issue_id,
            workspace_id=ws_id,
            project_id=proj_id,
            sequence_id=7,
            pending_transition_exec_id=exec_id,
            rework_rejection_streak=1,
            rework_tripped_at=None,
        )
        hook = SimpleNamespace(
            id=hook_id,
            name="rc-gate",
            failure_policy="fail_closed",
            agent_definition_id=None,
            timeout_ms=60_000,
            max_rework_attempts=3,
        )
        from_state = SimpleNamespace(id=from_state_id, name="In Progress", state_group="started")
        to_state = SimpleNamespace(id=to_state_id, name="Done", state_group="completed")
        project = SimpleNamespace(
            id=proj_id,
            identifier="KAN",
            default_gate_timeout_ms=60_000,
            default_max_rework_attempts=3,
        )

        session = AsyncMock()
        session.add = MagicMock()
        session.execute.side_effect = [
            _scalar_result(execution),
            _scalar_result(invocation),
            _scalar_result(issue),
        ]

        async def _fake_get(model: object, obj_id: object) -> object:
            name = getattr(model, "__name__", "")
            if name == "WorkflowTransitionHook":
                return hook
            if name == "WorkflowState":
                return from_state if obj_id == from_state_id else to_state
            if name == "Project":
                return project
            return None

        session.get.side_effect = _fake_get

        from contextlib import asynccontextmanager  # noqa: PLC0415

        @asynccontextmanager
        async def _noop_scope(*_args: object, **_kwargs: object) -> AsyncIterator[None]:
            yield

        with (
            patch("kanban.workflows.async_gate._is_valid_hook_manifest", return_value=True),
            patch(
                "kanban.workflows.async_gate.revoke_ephemeral_tokens_by_execution",
                new=AsyncMock(),
            ),
            patch(
                "kanban.workflows.async_gate._resolve_transcript_activity_stats",
                new=AsyncMock(return_value=(0, False)),
            ),
            patch("kanban.workflows.async_gate._ephemeral_agent_write_scope", _noop_scope),
            patch("kanban.workflows.async_gate.record_activity", new=AsyncMock()),
            patch(
                "kanban.workflows.async_gate._enqueue_gate_outbox_event",
                new=AsyncMock(),
            ),
        ):
            result = await GateCoordinator.record_failure(
                session=session,
                execution_id=exec_id,
                hook_id=hook_id,
                code=code,
            )

        assert result.status == expected_status
        assert issue.rework_rejection_streak == 1
        assert issue.rework_tripped_at is None
        assert result.verdict_json is not None
        assert result.verdict_json["outcome_kind"] == expected_kind
        assert result.verdict_json["system_error"] is expected_sys_err
        assert result.verdict_json.get("rework_warning") is None
        assert "rework_warning" not in result.verdict_json

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "error_code",
        ["SYNC_HOOK_BUDGET_EXCEEDED", "SYNC_HOOK_OUTPUT_INVALID"],
    )
    async def test_engine_handle_hook_failure_never_increments_or_warns(
        self, error_code: str
    ) -> None:
        ws_id = uuid.uuid4()
        to_state_id = uuid.uuid4()
        issue = SimpleNamespace(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            rework_rejection_streak=1,
            rework_tripped_at=None,
        )
        execution = SimpleNamespace(
            id=uuid.uuid4(),
            issue_id=issue.id,
            to_state_id=to_state_id,
            invoking_principal_id=uuid.uuid4(),
            status="running_sync",
            verdict_json=None,
            completed_at=None,
        )
        hook = SimpleNamespace(
            id=uuid.uuid4(),
            name="sync-gate",
            hook_kind="sync_validator",
            failure_policy="fail_closed",
        )
        target_state = SimpleNamespace(id=to_state_id, name="Done", state_group="completed")
        session = AsyncMock()
        session.add = MagicMock()
        engine = TransitionEngine(session, async_dispatcher=AsyncMock())

        with (
            patch("kanban.workflows.transcripts.persist_gate_transcript", new=AsyncMock()),
            patch("kanban.workflows.engine.record_activity", new=AsyncMock()),
            pytest.raises(ProblemException) as exc_info,
        ):
            await engine._handle_hook_failure(  # noqa: SLF001
                session=session,
                issue=issue,  # type: ignore[arg-type]
                execution=execution,  # type: ignore[arg-type]
                hook=hook,  # type: ignore[arg-type]
                error_code=error_code,
                detail="simulated failure",
                duration_us=1000,
                target_state=target_state,  # type: ignore[arg-type]
            )

        assert exc_info.value.code == error_code
        assert issue.rework_rejection_streak == 1
        assert issue.rework_tripped_at is None
        assert execution.status == "rejected"
        assert execution.verdict_json is None


class TestWorkflowHookPatchNullVsOmitted:
    """Blocking #2 proof: PATCH update_hook distinguishes 0, omitted, and explicit JSON null."""

    @pytest.mark.asyncio
    async def test_patch_hook_zero_vs_omitted_vs_explicit_null(self) -> None:
        ws_id = uuid.uuid4()
        proj_id = uuid.uuid4()
        hook_id = uuid.uuid4()
        from_state_id = uuid.uuid4()
        to_state_id = uuid.uuid4()

        hook = SimpleNamespace(
            id=hook_id,
            workspace_id=ws_id,
            project_id=proj_id,
            name="rc-gate",
            from_state_id=from_state_id,
            to_state_id=to_state_id,
            hook_kind="agent_interceptor",
            sort_rank="0000000000000001",
            failure_policy="fail_closed",
            manifest_sha256=b"\xaa" * 32,
            is_enabled=True,
            allowed_mutable_fields=[],
            wasm_module_sha256=None,
            agent_definition_id=None,
            timeout_ms=60_000,
            max_rework_attempts=None,
            inherited_from_template_id=None,
        )
        caller = SimpleNamespace(
            workspace_id=ws_id,
            principal_id=uuid.uuid4(),
            aal_level=2,
            aal2_verified_at=datetime.now(UTC),
        )
        session = AsyncMock()
        session.execute.return_value = _scalar_result(hook)

        async def _fake_serialize(
            _session: object, h: SimpleNamespace, **_kwargs: object
        ) -> WorkflowHookResponse:
            return WorkflowHookResponse(
                id=str(h.id),
                name=h.name,
                from_state="In Progress",
                to_state="Done",
                hook_kind=h.hook_kind,
                sort_rank=h.sort_rank,
                failure_policy=h.failure_policy,
                manifest_sha256=h.manifest_sha256.hex(),
                is_enabled=h.is_enabled,
                allowed_mutable_fields=h.allowed_mutable_fields,
                max_rework_attempts=h.max_rework_attempts,
                effective_max_rework_attempts=resolve_effective_max_rework_attempts(
                    hook_max=h.max_rework_attempts,
                    project_default=5,
                ),
            )

        with (
            patch.object(WorkflowHookService, "require_admin", new=AsyncMock()),
            patch.object(WorkflowHookService, "require_aal2", return_value=None),
            patch("kanban.workflows.hooks_service.record_activity", new=AsyncMock()),
            patch.object(
                WorkflowHookService,
                "serialize_hook",
                side_effect=_fake_serialize,
            ),
        ):
            # 1. Explicit 0 disables rework breaker (not overridden by project default 5)
            r_zero = await update_workflow_hook(
                hook_id=str(hook_id),
                body=WorkflowHookUpdateRequest.model_validate({"max_rework_attempts": 0}),
                caller=caller,  # type: ignore[arg-type]
                session=session,
            )
            assert hook.max_rework_attempts == 0
            assert r_zero.max_rework_attempts == 0
            assert r_zero.effective_max_rework_attempts == 0

            # 2. Omitted field leaves max_rework_attempts unchanged at 0
            r_omitted = await update_workflow_hook(
                hook_id=str(hook_id),
                body=WorkflowHookUpdateRequest.model_validate({"name": "rc-gate-renamed"}),
                caller=caller,  # type: ignore[arg-type]
                session=session,
            )
            assert hook.name == "rc-gate-renamed"
            assert hook.max_rework_attempts == 0
            assert r_omitted.max_rework_attempts == 0
            assert r_omitted.effective_max_rework_attempts == 0

            # 3. Explicit JSON null clears override to inherit project default (5)
            r_null = await update_workflow_hook(
                hook_id=str(hook_id),
                body=WorkflowHookUpdateRequest.model_validate({"max_rework_attempts": None}),
                caller=caller,  # type: ignore[arg-type]
                session=session,
            )
            assert hook.max_rework_attempts is None
            assert r_null.max_rework_attempts is None
            assert r_null.effective_max_rework_attempts == 5


class TestIssueListAndDetailReworkFields:
    """Blocking #3 proof: all 4 rework_* fields populated identically on detail & list + ETag."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("project_default", "streak", "tripped_at", "expected_max", "expected_remaining"),
        [
            (3, 2, None, 3, 1),
            (0, 2, None, 0, None),
            (3, 3, datetime(2027, 1, 1, tzinfo=UTC), 3, 0),
        ],
    )
    async def test_detail_and_list_serialization_match_rework_fields_and_etag(
        self,
        project_default: int,
        streak: int,
        tripped_at: datetime | None,
        expected_max: int,
        expected_remaining: int | None,
    ) -> None:
        ws_id = uuid.uuid4()
        proj_id = uuid.uuid4()
        state_id = uuid.uuid4()
        prio_id = uuid.uuid4()
        issue_id = uuid.uuid4()
        creator_id = uuid.uuid4()
        now = datetime(2027, 1, 1, 12, 0, tzinfo=UTC)

        project = SimpleNamespace(
            id=proj_id,
            identifier="KAN",
            default_max_rework_attempts=project_default,
            modules_enabled=False,
        )
        state = SimpleNamespace(
            id=state_id,
            name="In Progress",
            state_group="started",
            emoji=None,
            color_hex="#336699",
        )
        priority = SimpleNamespace(id=prio_id, slug="medium", label="Medium", emoji=None)
        obj = SimpleNamespace(id=issue_id, created_at=now, updated_at=now, archived_at=None)
        issue = SimpleNamespace(
            id=issue_id,
            workspace_id=ws_id,
            project_id=proj_id,
            sequence_id=42,
            summary="Sample issue",
            description_markdown="Desc",
            description_sha256=b"\xab" * 32,
            state_id=state_id,
            priority_id=prio_id,
            start_date=None,
            due_date=None,
            cycle_id=None,
            parent_issue_id=None,
            board_rank="a0",
            created_by_id=creator_id,
            original_created_by_id=creator_id,
            pending_transition_exec_id=None,
            rework_rejection_streak=streak,
            rework_tripped_at=tripped_at,
        )
        caller = SimpleNamespace(
            workspace_id=ws_id,
            principal_id=creator_id,
            agent_principal_id=None,
            is_agent_or_mcp_caller=False,
        )
        provenance = IssueProvenance(
            created_by=CreatorPrincipalSummary(id=str(creator_id), handle="alice"),
            original_created_by=CreatorPrincipalSummary(id=str(creator_id), handle="alice"),
            overridden=False,
        )
        archive_elig = ArchiveEligibility(allowed=False, reason="active")

        session = AsyncMock()

        async def _fake_get(model: object, _obj_id: object, **_kwargs: object) -> object:
            name = getattr(model, "__name__", "")
            if name == "Project":
                return project
            if name == "WorkflowState":
                return state
            if name == "ProjectPriority":
                return priority
            if name == "ObjectRecord":
                return obj
            return None

        session.get.side_effect = _fake_get
        empty_exec = MagicMock()
        empty_exec.scalars.return_value.all.return_value = []
        session.execute.return_value = empty_exec

        batch_ctx = SimpleNamespace(
            projects_by_id={proj_id: project},
            states_by_id={state_id: state},
            priorities_by_id={prio_id: priority},
            cycles_by_id={},
            parents_by_id={},
            labels_by_issue={},
            modules_by_issue={},
            assignees_by_issue={},
            era_by_issue={},
            principals_by_id={},
            human_all_pids=set(),
            agent_all_pids=set(),
            effective_token_mask=0,
            objects_by_id={issue_id: obj},
            parents_with_open_subs=set(),
            pending_gates_by_exec_id={},
            latest_verdicts_by_issue={},
            override_reasons_by_issue={},
            custom_fields_by_issue={},
            manifest_batch=None,
        )

        with (
            patch(
                "kanban.services.issues._resolve_parent_summary", new=AsyncMock(return_value=None)
            ),
            patch(
                "kanban.services.issues._resolve_issue_modules",
                new=AsyncMock(return_value=([], [])),
            ),
            patch("kanban.services.issues.build_access_manifest", new=AsyncMock(return_value=None)),
            patch("kanban.services.issues.evaluate_capabilities", new=AsyncMock(return_value=0)),
            patch("kanban.services.issues.capabilities_to_names", return_value=["VIEW"]),
            patch(
                "kanban.services.issues.IssueCustomFieldValueService.hydrate_custom_fields_map_for_issues",
                new=AsyncMock(return_value={}),
            ),
            patch("kanban.services.issues.get_issue_assignees", new=AsyncMock(return_value=[])),
            patch(
                "kanban.services.issues.build_issue_provenance",
                new=AsyncMock(return_value=provenance),
            ),
            patch(
                "kanban.services.issues._resolve_archive_eligibility",
                new=AsyncMock(return_value=archive_elig),
            ),
            patch("kanban.services.issues.resolve_pending_gate", new=AsyncMock(return_value=None)),
            patch(
                "kanban.services.issues.resolve_latest_gate_verdict",
                new=AsyncMock(return_value=None),
            ),
            patch(
                "kanban.services.issues.evaluate_granular_permissions",
                new=AsyncMock(return_value=set()),
            ),
            patch(
                "kanban.services.issues._hydrate_batch_issue_context",
                new=AsyncMock(return_value=batch_ctx),
            ),
            patch(
                "kanban.services.issues._batch_build_provenance",
                return_value=provenance,
            ),
            patch("kanban.services.issues._batch_evaluate_capabilities", return_value=0),
            patch(
                "kanban.services.issues._batch_build_access_manifest",
                new=AsyncMock(return_value=None),
            ),
        ):
            detail = await serialize_issue(session, caller, issue)  # type: ignore[arg-type]
            listed = await serialize_issues_batch(session, caller, [issue])  # type: ignore[list-item,arg-type]

        assert len(listed) == 1
        item = listed[0]
        for resp in (detail, item):
            assert resp.rework_rejection_streak == streak
            assert resp.rework_tripped_at == tripped_at
            assert resp.rework_max_attempts == expected_max
            assert resp.rework_remaining_attempts == expected_remaining
        assert detail.etag == item.etag
