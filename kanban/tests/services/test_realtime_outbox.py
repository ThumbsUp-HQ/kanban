# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for the realtime domain outbox activity listener (KAN-35).

Covers 100% of branch and statement coverage for kanban.services.realtime_outbox:
- All issue mutation activity events -> outbox topics
- All comment mutation activity events -> outbox topics
- All sticky mutation activity events -> outbox topics
- Identity map cache hit vs SQL lookup
- Payload fallback key extraction
- Idempotent registration and reset
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest

from database.models import Issue, Project, Sticky
from kanban.services.activity import (
    ActivityCategory,
    ActivityEnvelope,
    ActivityEventType,
)
from kanban.services.realtime_outbox import (
    _extract_string,
    _extract_uuid,
    _first_row,
    _resolve_project_id_by_key,
    _resolve_project_identifier,
    _resolve_purged_issue_context,
    clear_realtime_outbox_listener,
    handle_activity_event,
    register_realtime_outbox_listener,
)


def test_extract_string_helper() -> None:
    """Test _extract_string helper returns first non-empty string or None."""
    payload = {"empty": "", "number": 123, "valid": "found_me"}
    assert _extract_string(payload, "missing", "empty", "valid") == "found_me"
    assert _extract_string(payload, "number", "missing") is None
    assert _extract_string({}, "any") is None


@pytest.mark.asyncio
async def test_handle_activity_event_unknown_type_ignores() -> None:
    """Test unmapped activity event type returns None without enqueuing outbox events."""
    session = AsyncMock()
    envelope = ActivityEnvelope(
        activity_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        object_id=uuid.uuid4(),
        actor_principal_id=uuid.uuid4(),
        event_type="UNMAPPED_UNKNOWN_EVENT",  # type: ignore[arg-type]
        category=ActivityCategory.HISTORY,
        payload={},
    )
    await handle_activity_event(session, envelope)
    assert not session.execute.called


@pytest.mark.asyncio
async def test_handle_activity_event_stickies_variations() -> None:
    """Test all sticky event variations map to sticky.* topics."""
    ws_id = uuid.uuid4()
    sticky_id = uuid.uuid4()

    sticky_event_tests = [
        (ActivityEventType.STICKY_CREATED, "sticky.created"),
        (ActivityEventType.STICKY_UNARCHIVED_COPY, "sticky.created"),
        (ActivityEventType.STICKY_UPDATED, "sticky.updated"),
        (ActivityEventType.STICKY_RECOLORED, "sticky.updated"),
        (ActivityEventType.STICKY_PROMOTED_TO_DOC, "sticky.promoted"),
        (ActivityEventType.STICKY_TRASHED, "sticky.deleted"),
    ]

    for ev_type, expected_topic in sticky_event_tests:
        session = AsyncMock()
        envelope = ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws_id,
            object_id=sticky_id,
            actor_principal_id=uuid.uuid4(),
            event_type=ev_type,
            category=ActivityCategory.HISTORY,
            payload={"color": "yellow"},
        )
        await handle_activity_event(session, envelope)
        assert session.execute.called
        call_args = session.execute.call_args[0][0]
        # Verify compiled insert values
        assert call_args.compile().params.get("topic") == expected_topic


@pytest.mark.asyncio
async def test_handle_activity_event_identity_map_cache_hit() -> None:
    """Test issue resolution from session.identity_map without executing SQL query."""
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    issue_id = uuid.uuid4()

    mock_issue = MagicMock(spec=Issue)
    mock_issue.project_id = proj_id
    mock_issue.sequence_id = 42

    mock_proj = MagicMock(spec=Project)
    mock_proj.identifier = "DEMO"

    session = AsyncMock()
    session.identity_map = {
        (Issue, (issue_id,)): mock_issue,
        (Project, (proj_id,)): mock_proj,
    }

    envelope = ActivityEnvelope(
        activity_id=uuid.uuid4(),
        workspace_id=ws_id,
        object_id=issue_id,
        actor_principal_id=uuid.uuid4(),
        event_type=ActivityEventType.ISSUE_STATE_CHANGED,
        category=ActivityCategory.HISTORY,
        payload={"from_state": "TODO", "to_state": "DONE"},
    )
    await handle_activity_event(session, envelope)
    assert session.execute.called
    params = session.execute.call_args[0][0].compile().params
    assert params["topic"] == "issue.transitioned"
    assert params["project_id"] == proj_id
    assert params["payload"]["issue_key"] == "DEMO-42"
    assert params["payload"]["project_key"] == "DEMO"


@pytest.mark.asyncio
async def test_handle_activity_event_sql_lookup_and_payload_fallback() -> None:
    """Test SQL lookup and payload fallback for purged/trashed issues."""
    ws_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    issue_id = uuid.uuid4()

    # 1. SQL lookup when not in identity map
    session = AsyncMock()
    session.identity_map = {}
    mock_result = MagicMock()
    mock_result.first.return_value = (proj_id, 10, "PROJ")
    session.execute.return_value = mock_result

    envelope = ActivityEnvelope(
        activity_id=uuid.uuid4(),
        workspace_id=ws_id,
        object_id=issue_id,
        actor_principal_id=uuid.uuid4(),
        event_type=ActivityEventType.ISSUE_CREATED,
        category=ActivityCategory.HISTORY,
        payload={},
    )
    await handle_activity_event(session, envelope)
    insert_call = session.execute.call_args_list[-1][0][0]
    params = insert_call.compile().params
    assert params["topic"] == "issue.created"
    assert params["payload"]["issue_key"] == "PROJ-10"

    # 2. Payload fallback when SQL returns None (e.g. purged issue)
    session_fallback = AsyncMock()
    session_fallback.identity_map = {}
    mock_empty_res = MagicMock()
    mock_empty_res.first.return_value = None
    session_fallback.execute.return_value = mock_empty_res

    envelope_fallback = ActivityEnvelope(
        activity_id=uuid.uuid4(),
        workspace_id=ws_id,
        object_id=issue_id,
        actor_principal_id=uuid.uuid4(),
        event_type=ActivityEventType.ISSUE_PURGED,
        category=ActivityCategory.HISTORY,
        payload={"issue_key": "FALLBACK-99", "project_key": "FALLBACK"},
    )
    await handle_activity_event(session_fallback, envelope_fallback)
    insert_call_fb = session_fallback.execute.call_args_list[-1][0][0]
    params_fb = insert_call_fb.compile().params
    assert params_fb["topic"] == "issue.deleted"
    assert params_fb["payload"]["issue_key"] == "FALLBACK-99"
    assert params_fb["payload"]["project_key"] == "FALLBACK"


@pytest.mark.asyncio
async def test_handle_activity_event_comment_and_link_events() -> None:
    """Test comment events and issue link/field events."""
    ws_id = uuid.uuid4()
    issue_id = uuid.uuid4()

    events_to_test = [
        (ActivityEventType.COMMENT_CREATED, "comment.created"),
        (ActivityEventType.COMMENT_EDITED, "comment.updated"),
        (ActivityEventType.COMMENT_DELETED, "comment.deleted"),
        (ActivityEventType.ISSUE_FIELD_CHANGED, "issue.updated"),
        (ActivityEventType.ISSUE_DESCRIPTION_CHANGED, "issue.updated"),
        (ActivityEventType.ISSUE_LABELS_CHANGED, "issue.updated"),
        (ActivityEventType.ISSUE_MODULE_ADDED, "issue.updated"),
        (ActivityEventType.ASSIGNEE_ADDED, "issue.updated"),
        (ActivityEventType.LINK_CREATED, "issue.updated"),
        (ActivityEventType.WIP_HARD_LIMIT_OVERRIDDEN, "issue.updated"),
        (ActivityEventType.WORK_COMPLETED, "issue.transitioned"),
        (ActivityEventType.ISSUE_MOVED, "issue.moved"),
        (ActivityEventType.ISSUE_TRASHED, "issue.deleted"),
    ]

    for ev_type, expected_topic in events_to_test:
        session = AsyncMock()
        session.identity_map = {}
        mock_res = MagicMock()
        mock_res.first.return_value = None
        session.execute.return_value = mock_res

        envelope = ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws_id,
            object_id=issue_id,
            actor_principal_id=uuid.uuid4(),
            event_type=ev_type,
            category=ActivityCategory.HISTORY,
            payload={"key": "TST-1"},
        )
        await handle_activity_event(session, envelope)
        insert_call = session.execute.call_args_list[-1][0][0]
        assert insert_call.compile().params["topic"] == expected_topic


def test_listener_registration_and_reset() -> None:
    """Test idempotent registration and test clear functions."""
    clear_realtime_outbox_listener()
    register_realtime_outbox_listener()
    # Second call should be a no-op
    register_realtime_outbox_listener()
    clear_realtime_outbox_listener()


@pytest.mark.asyncio
async def test_realtime_outbox_context_helpers_and_sticky_edges() -> None:
    """Cover UUID parsing, _first_row safety, project lookups, sticky, and purged helpers."""
    uid = uuid.uuid4()
    assert _extract_uuid({"project_id": uid}, "project_id") == uid
    assert _extract_uuid({"project_id": "not-a-uuid", "pid": str(uid)}, "project_id", "pid") == uid
    assert _extract_uuid({"project_id": "bad"}, "project_id") is None

    async def _async_first() -> tuple[str, ...]:
        return ("ignored",)

    res_coro = MagicMock()
    res_coro.first = _async_first
    assert _first_row(res_coro) is None

    res_awaitable = MagicMock()
    coro_obj = _async_first()
    res_awaitable.first.return_value = coro_obj
    assert _first_row(res_awaitable) is None

    # _resolve_project_id_by_key empty and found
    sess = AsyncMock()
    sess.identity_map = {}
    assert await _resolve_project_id_by_key(sess, uuid.uuid4(), None) is None
    proj_id = uuid.uuid4()
    mock_res = MagicMock()
    mock_res.first.return_value = (proj_id,)
    sess.execute.return_value = mock_res
    assert await _resolve_project_id_by_key(sess, uuid.uuid4(), "KAN") == proj_id

    # _resolve_project_identifier cached vs DB lookup
    cached_proj = MagicMock(identifier="CACHED")
    sess.identity_map[(Project, (proj_id,))] = cached_proj
    assert await _resolve_project_identifier(sess, proj_id) == "CACHED"
    other_proj_id = uuid.uuid4()
    id_res = MagicMock()
    id_res.first.return_value = ("DBKEY",)
    sess.execute.return_value = id_res
    assert await _resolve_project_identifier(sess, other_proj_id) == "DBKEY"


@pytest.mark.asyncio
async def test_realtime_outbox_sticky_and_purged_edges() -> None:
    """Cover sticky context identity/DB lookups and purged issue context edges."""
    uid = uuid.uuid4()
    proj_id = uuid.uuid4()
    other_proj_id = uuid.uuid4()
    # Sticky context via identity_map + project identifier fallback
    sticky_id = uuid.uuid4()
    ws_id = uuid.uuid4()
    sess_sticky = AsyncMock()
    sess_sticky.identity_map = {
        (Sticky, (sticky_id,)): MagicMock(project_id=other_proj_id),
    }
    sticky_none_res = MagicMock()
    sticky_none_res.first.return_value = None
    sticky_id_res = MagicMock()
    sticky_id_res.first.return_value = ("STK",)
    sticky_insert_res = MagicMock()
    sess_sticky.execute.side_effect = [sticky_none_res, sticky_id_res, sticky_insert_res]
    await handle_activity_event(
        sess_sticky,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws_id,
            object_id=sticky_id,
            actor_principal_id=uuid.uuid4(),
            event_type=ActivityEventType.STICKY_CREATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    sticky_insert = sess_sticky.execute.call_args_list[-1][0][0].compile().params
    assert sticky_insert["project_id"] == other_proj_id
    assert sticky_insert["payload"]["project_key"] == "STK"

    # Sticky context via DB row lookup
    sess_sticky_db = AsyncMock()
    sess_sticky_db.identity_map = {}
    sticky_row_res = MagicMock()
    sticky_row_res.first.return_value = (other_proj_id, "STDB")
    sess_sticky_db.execute.side_effect = [sticky_row_res, MagicMock()]
    await handle_activity_event(
        sess_sticky_db,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws_id,
            object_id=sticky_id,
            actor_principal_id=uuid.uuid4(),
            event_type=ActivityEventType.STICKY_UPDATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    sticky_db_insert = sess_sticky_db.execute.call_args_list[-1][0][0].compile().params
    assert sticky_db_insert["project_id"] == other_proj_id
    assert sticky_db_insert["payload"]["project_key"] == "STDB"

    # Purged issue with payload issue_id and missing project_id
    purged_sess = AsyncMock()
    purged_sess.identity_map = {}
    purged_lookup = MagicMock()
    purged_lookup.first.return_value = (proj_id,)
    purged_sess.execute.return_value = purged_lookup
    resolved_pid, resolved_oid = await _resolve_purged_issue_context(
        purged_sess,
        ws_id,
        None,
        {"issue_id": str(uid), "project_key": "KAN"},
        (None, "KAN-5"),
    )
    assert resolved_pid == proj_id
    assert resolved_oid == uid
