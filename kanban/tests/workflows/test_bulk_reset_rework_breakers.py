# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for project-wide bulk rework breaker reset endpoint (KAN-986).

Tests POST /api/v1/projects/{project_ref}/reset-rework-breakers using hermetic
in-memory doubles (no live PostgreSQL daemon required):
  - Positive: unlocks 3 tripped issues, skips 1 with pending_transition_exec_id,
    verifies immutable activity records with scrubbed audit note and exact payload.
  - Empty body: succeeds without requiring a JSON payload.
  - Query contract: filters out deleted, archived, and other-project issues and
    uses SELECT ... FOR UPDATE.
  - Negative: rejects agent/MCP callers with 403 FORBIDDEN_AGENT.
  - Negative: rejects non-admin MEMBER callers with 403 INSUFFICIENT_CAPABILITY.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1 import issue_workflow
from kanban.api.v1.issue_workflow import ResetReworkBreakerRequest, api_bulk_reset_rework_breakers
from kanban.security.permissions import Capability
from kanban.services.activity import ActivityEventType


def _make_issue(
    project_id: uuid.UUID,
    sequence_id: int,
    *,
    streak: int = 3,
    tripped_at: dt.datetime | None = None,
    pending_exec_id: uuid.UUID | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project_id,
        sequence_id=sequence_id,
        rework_rejection_streak=streak,
        rework_tripped_at=tripped_at or dt.datetime.now(dt.UTC),
        pending_transition_exec_id=pending_exec_id,
    )


class _FakeScalarsResult:
    def __init__(self, rows: list[Any]) -> None:
        self._rows = rows

    def scalars(self) -> _FakeScalarsResult:
        return self

    def all(self) -> list[Any]:
        return self._rows


@pytest.mark.asyncio
async def test_bulk_reset_rework_breakers_unlocks_and_skips_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unlocks 3 tripped issues, skips 1 pending gate issue, records audit note."""
    ws_id = uuid.uuid4()
    admin_id = uuid.uuid4()
    project_id = uuid.uuid4()
    project = SimpleNamespace(id=project_id, identifier="KAN", workspace_id=ws_id)

    now = dt.datetime.now(dt.UTC)
    iss_1 = _make_issue(project_id, 1, streak=3, tripped_at=now)
    iss_2 = _make_issue(project_id, 2, streak=4, tripped_at=now)
    iss_3 = _make_issue(project_id, 3, streak=5, tripped_at=now)
    iss_pending = _make_issue(
        project_id,
        4,
        streak=3,
        tripped_at=now,
        pending_exec_id=uuid.uuid4(),
    )

    captured_stmt: list[Any] = []
    recorded_activities: list[dict[str, Any]] = []

    class _FakeSession:
        async def execute(self, stmt: object) -> _FakeScalarsResult:
            captured_stmt.append(stmt)
            return _FakeScalarsResult([iss_1, iss_2, iss_3, iss_pending])

        flush = AsyncMock()
        commit = AsyncMock()

    session = _FakeSession()
    caller = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        principal_type="user",
        token_scopes=("session",),
    )

    monkeypatch.setattr(issue_workflow, "get_project_or_404", AsyncMock(return_value=project))
    req_cap = AsyncMock()
    monkeypatch.setattr(issue_workflow, "require_capability", req_cap)

    async def _fake_record_activity(**kwargs: object) -> None:
        recorded_activities.append(kwargs)

    monkeypatch.setattr(issue_workflow, "record_activity", _fake_record_activity)

    resp = await api_bulk_reset_rework_breakers(
        project_ref="KAN",
        caller=caller,
        session=session,  # type: ignore[arg-type]
        body=ResetReworkBreakerRequest(note="  Cleared after CI fix  "),
    )

    assert resp.status_code == 200
    data = json.loads(bytes(resp.body).decode("utf-8"))
    assert data == {
        "status": "reset",
        "project_key": "KAN",
        "unlocked_count": 3,
        "unlocked_keys": ["KAN-1", "KAN-2", "KAN-3"],
        "skipped_pending_keys": ["KAN-4"],
    }

    req_cap.assert_awaited_once_with(
        session,
        caller,
        project_id,
        Capability.ADMIN | Capability.EDIT | Capability.TRANSITION,
    )
    assert session.commit.await_count == 1
    assert session.flush.await_count == 3

    # Verify query includes deleted/archived/project/tripped filters and FOR UPDATE.
    assert len(captured_stmt) == 1
    sql = str(captured_stmt[0])
    assert "FOR UPDATE" in sql.upper()
    assert "deleted_at IS NULL" in sql
    assert "archived_at IS NULL" in sql
    assert "rework_tripped_at IS NOT NULL" in sql
    assert "project_id =" in sql

    # Unlocked rows are reset; pending row stays locked.
    for unlocked in (iss_1, iss_2, iss_3):
        assert unlocked.rework_rejection_streak == 0
        assert unlocked.rework_tripped_at is None
    assert iss_pending.rework_rejection_streak == 3
    assert iss_pending.rework_tripped_at is not None

    # Activity events emitted strictly for the 3 unlocked issues.
    assert len(recorded_activities) == 3
    for idx, act in enumerate(recorded_activities, start=1):
        assert act["event_type"] == ActivityEventType.ISSUE_FIELD_CHANGED
        assert act["workspace_id"] == ws_id
        assert act["actor_principal_id"] == admin_id
        payload = act["payload"]
        assert payload["action"] == "rework_breaker_bulk_reset"
        assert payload["issue_key"] == f"KAN-{idx}"
        assert payload["previous_rework_tripped_at"] == now.isoformat()
        assert payload["note"] == "Cleared after CI fix"


@pytest.mark.asyncio
async def test_bulk_reset_rework_breakers_empty_body_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Allows empty POST body without a note field."""
    ws_id = uuid.uuid4()
    project_id = uuid.uuid4()
    project = SimpleNamespace(id=project_id, identifier="PRJ", workspace_id=ws_id)
    iss_1 = _make_issue(project_id, 7, streak=3)
    recorded_activities: list[dict[str, Any]] = []

    class _FakeSession:
        async def execute(self, _stmt: object) -> _FakeScalarsResult:
            return _FakeScalarsResult([iss_1])

        flush = AsyncMock()
        commit = AsyncMock()

    monkeypatch.setattr(issue_workflow, "get_project_or_404", AsyncMock(return_value=project))
    monkeypatch.setattr(issue_workflow, "require_capability", AsyncMock())

    async def _fake_record_activity(**kwargs: object) -> None:
        recorded_activities.append(kwargs)

    monkeypatch.setattr(issue_workflow, "record_activity", _fake_record_activity)

    caller = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_type="user",
        token_scopes=("session",),
    )

    resp = await api_bulk_reset_rework_breakers(
        project_ref="PRJ",
        caller=caller,
        session=_FakeSession(),  # type: ignore[arg-type]
        body=None,
    )
    assert resp.status_code == 200
    data = json.loads(bytes(resp.body).decode("utf-8"))
    assert data["unlocked_keys"] == ["PRJ-7"]
    assert data["skipped_pending_keys"] == []
    assert "note" not in recorded_activities[0]["payload"]


@pytest.mark.asyncio
async def test_bulk_reset_rework_breakers_rejects_agent_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Agent and MCP callers receive 403 FORBIDDEN_AGENT before DB access."""
    get_proj = AsyncMock()
    monkeypatch.setattr(issue_workflow, "get_project_or_404", get_proj)

    agent_caller = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        principal_type="agent",
        is_mcp_credential=True,
        token_scopes=("read", "write"),
    )

    with pytest.raises(ProblemException) as exc_info:
        await api_bulk_reset_rework_breakers(
            project_ref="KAN",
            caller=agent_caller,
            session=AsyncMock(),
            body=None,
        )

    assert exc_info.value.status == 403
    assert exc_info.value.code == "FORBIDDEN_AGENT"
    assert exc_info.value.detail == "Only human users can reset the rework loop circuit breaker"
    get_proj.assert_not_awaited()


@pytest.mark.asyncio
async def test_bulk_reset_rework_breakers_rejects_member_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Non-admin MEMBER callers receive 403 INSUFFICIENT_CAPABILITY."""
    ws_id = uuid.uuid4()
    project = SimpleNamespace(id=uuid.uuid4(), identifier="KAN", workspace_id=ws_id)

    monkeypatch.setattr(issue_workflow, "get_project_or_404", AsyncMock(return_value=project))
    monkeypatch.setattr(
        issue_workflow,
        "require_capability",
        AsyncMock(
            side_effect=ProblemException(
                code="INSUFFICIENT_CAPABILITY",
                status=403,
                title="Forbidden",
                detail="Insufficient capability",
            )
        ),
    )

    member_caller = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_type="user",
        token_scopes=("session",),
    )

    session = AsyncMock()
    with pytest.raises(ProblemException) as exc_info:
        await api_bulk_reset_rework_breakers(
            project_ref="KAN",
            caller=member_caller,
            session=session,
            body=None,
        )

    assert exc_info.value.status == 403
    assert exc_info.value.code == "INSUFFICIENT_CAPABILITY"
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_bulk_reset_rework_breakers_scrubs_secret_in_note(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Synthetic secret tokens in the audit note are redacted by scrub_text."""
    ws_id = uuid.uuid4()
    project_id = uuid.uuid4()
    project = SimpleNamespace(id=project_id, identifier="SEC", workspace_id=ws_id)
    iss_1 = _make_issue(project_id, 1, streak=3)
    recorded_activities: list[dict[str, Any]] = []

    class _FakeSession:
        async def execute(self, _stmt: object) -> _FakeScalarsResult:
            return _FakeScalarsResult([iss_1])

        flush = AsyncMock()
        commit = AsyncMock()

    monkeypatch.setattr(issue_workflow, "get_project_or_404", AsyncMock(return_value=project))
    monkeypatch.setattr(issue_workflow, "require_capability", AsyncMock())

    async def _fake_record_activity(**kwargs: object) -> None:
        recorded_activities.append(kwargs)

    monkeypatch.setattr(issue_workflow, "record_activity", _fake_record_activity)

    # Assemble synthetic token at runtime so static scanners do not flag fixtures.
    synthetic_secret = "ghp_" + ("Ab12" * 9)
    caller = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=ws_id,
        principal_type="user",
        token_scopes=("session",),
    )

    resp = await api_bulk_reset_rework_breakers(
        project_ref="SEC",
        caller=caller,
        session=_FakeSession(),  # type: ignore[arg-type]
        body=ResetReworkBreakerRequest(note=f"Reset after rotating {synthetic_secret}"),
    )

    assert resp.status_code == 200
    assert len(recorded_activities) == 1
    persisted_note = recorded_activities[0]["payload"]["note"]
    assert synthetic_secret not in persisted_note
    upper_note = persisted_note.upper()
    assert "REDACTED" in upper_note or "***" in upper_note
