# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: D102, FBT003, SLF001
"""Unit tests for KAN-983 rework breaker bounds, countdown warnings, and MCP mapping."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from database.models.projects import Project
from database.models.workflow import DefaultWorkflowHook, WorkflowTransitionHook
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
from kanban.services.issues import compute_issue_etag
from kanban.workflows.async_gate import _gate_result_from_row, format_veto_comment
from kanban.workflows.gate_types import (
    compute_rework_remaining_attempts,
    format_rework_countdown_warning,
    resolve_effective_max_rework_attempts,
)
from kanban.workflows.hooks_service import (
    WorkflowHookCreateRequest,
    WorkflowHookResponse,
    WorkflowHookUpdateRequest,
)
from mcp.errors import McpErrorCode
from mcp.internal_client import KanbanApiClient
from mcp.surfaces.agent.complete_work import _format_complete_response
from mcp.surfaces.agent.transition_ticket import _format_transition_response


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
        assert resolve_effective_max_rework_attempts(True, 4) == 4  # type: ignore[arg-type]
        assert resolve_effective_max_rework_attempts(False, 6) == 6  # type: ignore[arg-type]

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
            "This ticket will become locked, requiring human intervention, "
            "in 1 more failed attempt"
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
        proj_col = Project.__table__.c.default_max_rework_attempts
        assert proj_col.nullable is False
        proj_checks = {c.name for c in Project.__table__.constraints if c.name}
        assert "chk_projects_default_max_rework_attempts" in proj_checks

        hook_col = WorkflowTransitionHook.__table__.c.max_rework_attempts
        assert hook_col.nullable is True
        hook_checks = {c.name for c in WorkflowTransitionHook.__table__.constraints if c.name}
        assert "ck_workflow_transition_hooks_max_rework" in hook_checks

        tpl_checks = {c.name for c in DefaultWorkflowHook.__table__.constraints if c.name}
        assert "chk_default_workflow_hooks_max_rework" in tpl_checks


class TestMcpReworkMappingAndFormatting:
    """Tests for MCP error code mapping and rework warning propagation."""

    def test_resolve_error_code_rework_loop_limit(self) -> None:
        assert (
            KanbanApiClient._resolve_error_code(409, "", "REWORK_LOOP_LIMIT_EXCEEDED")
            == McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED
        )
        assert (
            KanbanApiClient._resolve_error_code(
                409, "https://kanban.local/errors/rework-loop-limit-exceeded", ""
            )
            == McpErrorCode.REWORK_LOOP_LIMIT_EXCEEDED
        )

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

    def test_mcp_rejected_responses_include_rework_fields(self) -> None:
        warning = (
            "This ticket will become locked, requiring human intervention, "
            "in 1 more failed attempt"
        )
        gate = {
            "passed": False,
            "verdict": "reject",
            "grade": "F",
            "comment": "Fix tests",
            "findings": ["a.py"],
            "rework_warning": warning,
            "rework_rejection_streak": 2,
            "rework_max_attempts": 3,
            "rework_remaining_attempts": 1,
        }
        cw = _format_complete_response(
            {"key": "KAN-1", "state": "In Progress", "gate": gate}, "KAN-1"
        )
        assert cw["rework_warning"] == warning
        assert cw["rework_remaining_attempts"] == 1
        assert cw["rework_rejection_streak"] == 2
        assert cw["rework_max_attempts"] == 3

        tr = _format_transition_response(
            {"key": "KAN-1", "state": "In Progress", "gate": gate}, "KAN-1", "Done"
        )
        assert tr["rework_warning"] == warning
        assert tr["rework_remaining_attempts"] == 1
