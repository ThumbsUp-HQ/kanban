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
  - Integration (committed_db / PG16): exercises real POST endpoint, FOR UPDATE,
    RLS session scoping, skipped_pending_keys, cross-project exclusion, scrubbed
    note persistence in activity_records, and MEMBER 403 rejection.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, update

from database.models.activity import ActivityRecord
from database.models.issues import Issue
from database.session import RLSContext
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1 import issue_workflow
from kanban.api.v1.issue_workflow import ResetReworkBreakerRequest, api_bulk_reset_rework_breakers
from kanban.security.permissions import Capability
from kanban.services.activity import ActivityEventType

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser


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


async def _trip_bulk_test_issues(
    factory: Any,  # noqa: ANN401
    ctx_admin: RLSContext,
    ctx_other: RLSContext,
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID],
) -> None:
    """Trip 3 issues in BLK1 (one with pending gate) and 1 in BLK2."""
    id_1, id_2, id_pending, id_other = ids
    now = dt.datetime.now(dt.UTC)
    async with factory.session(ctx_admin) as session:
        for iss_id in (id_1, id_2):
            await session.execute(
                update(Issue)
                .where(Issue.id == iss_id)
                .values(rework_rejection_streak=3, rework_tripped_at=now)
            )
        await session.execute(
            update(Issue)
            .where(Issue.id == id_pending)
            .values(
                rework_rejection_streak=4,
                rework_tripped_at=now,
                pending_transition_exec_id=uuid.uuid4(),
            )
        )
        await session.commit()
    async with factory.session(ctx_other) as session:
        await session.execute(
            update(Issue)
            .where(Issue.id == id_other)
            .values(rework_rejection_streak=3, rework_tripped_at=now)
        )
        await session.commit()


async def _assert_bulk_reset_db_and_audit(
    factory: Any,  # noqa: ANN401
    ctx_admin: RLSContext,
    ctx_other: RLSContext,
    ids: tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID],
    synthetic_secret: str,
) -> None:
    """Assert unlocked rows, skipped pending row, untouched BLK2 row, and scrubbed audit rows."""
    id_1, id_2, id_pending, id_other = ids
    async with factory.session(ctx_admin) as session:
        for unlocked_id in (id_1, id_2):
            row = await session.get(Issue, unlocked_id)
            assert row is not None
            assert row.rework_rejection_streak == 0
            assert row.rework_tripped_at is None
        pending_row = await session.get(Issue, id_pending)
        assert pending_row is not None
        assert pending_row.rework_rejection_streak == 4
        assert pending_row.rework_tripped_at is not None
        acts = (
            (
                await session.execute(
                    select(ActivityRecord).where(
                        ActivityRecord.object_id.in_([id_1, id_2, id_pending]),
                        ActivityRecord.event_type == "ISSUE_FIELD_CHANGED",
                    )
                )
            )
            .scalars()
            .all()
        )
        bulk_acts = [a for a in acts if a.payload.get("action") == "rework_breaker_bulk_reset"]
        assert len(bulk_acts) == 2
        assert {a.object_id for a in bulk_acts} == {id_1, id_2}
        for act in bulk_acts:
            note_val = str(act.payload.get("note", ""))
            assert synthetic_secret not in note_val
            assert "REDACTED" in note_val.upper() or "***" in note_val
    async with factory.session(ctx_other) as session:
        other_row = await session.get(Issue, id_other)
        assert other_row is not None
        assert other_row.rework_rejection_streak == 3
        assert other_row.rework_tripped_at is not None


@pytest.mark.committed_db
async def test_bulk_reset_rework_breakers_real_pg16_rls_and_audit(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Real PG16 + FORCE RLS integration test for bulk rework breaker reset."""
    admin = await make_user("admin_bulk_pg", workspace_role="WORKSPACE_ADMIN")
    other_admin = await make_user("admin_bulk_other", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("member_bulk_pg")
    await make_project("BLK1", created_by=admin, roles={admin: "PROJECT_ADMIN", member: "MEMBER"})
    await make_project("BLK2", created_by=other_admin, roles={other_admin: "PROJECT_ADMIN"})

    async def _create(user: SeededUser, proj: str, summary: str) -> tuple[str, uuid.UUID]:
        resp = await as_principal(user).post(
            f"/api/v1/projects/{proj}/issues",
            json={"summary": summary, "description_markdown": "KAN-986 PG16 test"},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        return str(body["key"]), uuid.UUID(str(body["id"]))

    key_1, id_1 = await _create(admin, "BLK1", "Tripped unlockable 1")
    key_2, id_2 = await _create(admin, "BLK1", "Tripped unlockable 2")
    key_pending, id_pending = await _create(admin, "BLK1", "Tripped pending gate")
    key_other, id_other = await _create(other_admin, "BLK2", "Other project tripped")

    factory = cast("Any", api_env.client._transport).app.state.session_factory  # noqa: SLF001
    ctx_admin = RLSContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    ctx_other = RLSContext(
        principal_id=other_admin.id,
        workspace_id=other_admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    ids = (id_1, id_2, id_pending, id_other)
    await _trip_bulk_test_issues(factory, ctx_admin, ctx_other, ids)

    member_resp = await as_principal(member).post("/api/v1/projects/BLK1/reset-rework-breakers")
    assert member_resp.status_code == 403, member_resp.text

    synthetic_secret = "ghp_" + ("Cd34" * 9)
    reset_resp = await as_principal(admin).post(
        "/api/v1/projects/BLK1/reset-rework-breakers",
        json={"note": f"Bulk unlock after rotating {synthetic_secret}"},
    )
    assert reset_resp.status_code == 200, reset_resp.text
    payload = reset_resp.json()
    assert payload == {
        "status": "reset",
        "project_key": "BLK1",
        "unlocked_count": 2,
        "unlocked_keys": [key_1, key_2],
        "skipped_pending_keys": [key_pending],
    }
    assert key_other not in payload["unlocked_keys"]
    await _assert_bulk_reset_db_and_audit(factory, ctx_admin, ctx_other, ids, synthetic_secret)
