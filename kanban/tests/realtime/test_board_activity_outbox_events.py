# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
# ruff: noqa: E501, PLR0915
"""Tests for normalized realtime outbox enrichment, proof compaction, and gate parity (KAN-919)."""

from __future__ import annotations

import hashlib
import json
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select, text

from database.models import (
    AgentDefinition,
    Issue,
    ObjectRecord,
    OutboxEvent,
    Principal,
    Project,
    Sticky,
    WorkflowState,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from database.outbox.broker import MAX_PAYLOAD_BYTES
from database.session import RLSContext, RLSSessionFactory
from kanban.api.deps import PrincipalContext
from kanban.services.activity import (
    ActivityCategory,
    ActivityEnvelope,
    ActivityEventType,
    record_activity,
)
from kanban.services.realtime_outbox import (
    _extract_string,
    _extract_uuid,
    _first_row,
    _is_project_id,
    _resolve_project_id_by_key,
    _resolve_project_identifier,
    _resolve_purged_issue_context,
    bound_json_ascii_str,
    clear_realtime_outbox_listener,
    compact_outbox_payload,
    handle_activity_event,
    register_realtime_outbox_listener,
    resolve_actor_label,
    sanitize_actor_label,
)
from kanban.tests.realtime.conftest import create_realtime_test_fixtures
from kanban.workflows.async_gate import AgentGateDispatcher, GateCoordinator
from kanban.workflows.engine import TransitionEngine, compute_issue_toctou_snapshot_digest
from kanban.workflows.gate_types import GateDecision
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncEngine


def _serialized_ascii_len(payload: dict[str, Any]) -> int:
    return len(
        json.dumps(payload, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode(
            "utf-8"
        )
    )


@pytest.mark.asyncio
async def test_activity_events_emit_enriched_outbox_payloads_and_compact_large_proof(
    pg_worker_db: AsyncEngine,
) -> None:
    """Verify 9+ activity categories and >7168B WORK_COMPLETED proof compaction in Postgres."""
    factory = RLSSessionFactory(pg_worker_db)
    fx = await create_realtime_test_fixtures(factory)
    ws_id = fx["ws_id"]
    maya_id = fx["maya_id"]
    proj_id = fx["proj_id"]
    issue_id = fx["issue_id"]

    ctx = RLSContext(principal_id=maya_id, workspace_id=ws_id, aal_level=1)

    async with factory.session(ctx) as session:
        states = list(
            (
                await session.execute(
                    select(WorkflowState).where(WorkflowState.project_id == proj_id)
                )
            )
            .scalars()
            .all()
        )
        done_state = next(s for s in states if s.state_group == "completed")
        done_state_id = done_state.id
        done_state_name = done_state.name
        caller = PrincipalContext(
            principal_id=maya_id,
            workspace_id=ws_id,
            token_scopes=("session",),
            aal_level=1,
        )

        categories: list[tuple[ActivityEventType, dict[str, Any], str]] = [
            (ActivityEventType.ISSUE_CREATED, {"summary": "Init"}, "issue.created"),
            (
                ActivityEventType.LINK_CREATED,
                {"link_id": str(uuid.uuid4()), "link_type": "BLOCKS"},
                "issue.updated",
            ),
            (
                ActivityEventType.ISSUE_FIELD_CHANGED,
                {"field": "priority", "old": "medium", "new": "high"},
                "issue.updated",
            ),
            (
                ActivityEventType.ISSUE_DESCRIPTION_CHANGED,
                {"old_sha256": "a" * 64, "new_sha256": "b" * 64},
                "issue.updated",
            ),
            (
                ActivityEventType.ASSIGNEE_ADDED,
                {"kind": "principal", "principal_id": str(maya_id)},
                "issue.updated",
            ),
            (
                ActivityEventType.COMMENT_CREATED,
                {"comment_id": str(uuid.uuid4()), "body_sha256": "c" * 64},
                "comment.created",
            ),
        ]

        for ev_type, payload, _ in categories:
            await record_activity(
                session,
                workspace_id=ws_id,
                object_id=issue_id,
                actor_principal_id=maya_id,
                event_type=ev_type,
                payload=payload,
            )

        # Real workflow transition -> ISSUE_STATE_CHANGED outbox event + moves issue to Done
        await TransitionEngine.request_transition(session, "KAN-1", done_state.id, caller)

        # Also exercise ISSUE_PURGED outbox resolution on a separate real DB session lookup
        await record_activity(
            session,
            workspace_id=ws_id,
            object_id=issue_id,
            actor_principal_id=maya_id,
            event_type=ActivityEventType.ISSUE_PURGED,
            payload={"issue_key": "KAN-1", "project_key": "KAN"},
        )

        # Expire ORM cache so WORK_COMPLETED hits DB fallback for Issue + WorkflowState
        session.expire_all()

        # Also exercise _lookup_state_name DB path via ISSUE_STATE_CHANGED with to_state_id only
        await record_activity(
            session,
            workspace_id=ws_id,
            object_id=issue_id,
            actor_principal_id=maya_id,
            event_type=ActivityEventType.ISSUE_STATE_CHANGED,
            payload={"to_state_id": str(done_state_id)},
        )

        # Oversized WORK_COMPLETED verification_proof (<= 16384B ensure_ascii=False in activity,
        # > 7168B ensure_ascii=True in outbox)
        huge_proof: dict[str, Any] = {
            "ticket_key": "KAN-1",
            "test_results": [f"PASS ✅ case-{i} {'日本語テスト' * 8}" for i in range(10)],
            "logs": ("🔥" * 600) + "detail-end",
            "reality_checker": {
                "ticket_key": "KAN-1",
                "verdict": "READY",
                "grade": "A",
                "summary": "Verified " + ("🚀" * 300),
                "qa_dir": "docs/qa/KAN-1",
            },
            "nested": {"deep": {"a": {"b": {"extra": "z" * 800, "list": list(range(10))}}}},
        }
        assert _serialized_ascii_len(huge_proof) > MAX_PAYLOAD_BYTES

        await record_activity(
            session,
            workspace_id=ws_id,
            object_id=issue_id,
            actor_principal_id=maya_id,
            event_type=ActivityEventType.WORK_COMPLETED,
            payload=huge_proof,
        )

        # Sticky event enrichment
        sticky_id = uuid.uuid4()
        await session.execute(
            text(
                "SELECT register_object("
                "'sticky'::object_kind, :ws_id, :pid, :ckey, 'Note', :aid, :sid"
                ")"
            ),
            {
                "aid": maya_id,
                "ckey": f"STK-{sticky_id.hex[:6]}",
                "pid": proj_id,
                "sid": sticky_id,
                "ws_id": ws_id,
            },
        )
        await session.execute(
            text(
                "INSERT INTO stickies (id, object_type, workspace_id, project_id, body_markdown, color_token) "
                "VALUES (:sid, 'sticky', :ws_id, :pid, 'Sticky body', 'amber')"
            ),
            {"pid": proj_id, "sid": sticky_id, "ws_id": ws_id},
        )
        await record_activity(
            session,
            workspace_id=ws_id,
            object_id=sticky_id,
            actor_principal_id=maya_id,
            event_type=ActivityEventType.STICKY_CREATED,
            payload={"color": "yellow"},
        )
        await session.commit()

    async with factory.session(ctx) as session:
        all_rows = list(
            (
                await session.execute(
                    select(OutboxEvent)
                    .where(OutboxEvent.workspace_id == ws_id)
                    .order_by(OutboxEvent.seq)
                )
            )
            .scalars()
            .all()
        )
    # Earlier tests on the same xdist worker may register notification outbox listeners
    rows = [r for r in all_rows if r.topic != "notification.created"]

    expected_topics = [exp for _, _, exp in categories] + [
        "issue.transitioned",  # TransitionEngine ISSUE_STATE_CHANGED
        "issue.deleted",  # ISSUE_PURGED
        "issue.transitioned",  # ISSUE_STATE_CHANGED DB lookup
        "issue.transitioned",  # WORK_COMPLETED
        "sticky.created",
    ]
    assert [r.topic for r in rows] == expected_topics

    for row, (ev_type, _, _) in zip(rows[: len(categories)], categories, strict=True):
        assert row.payload["activity_event_type"] == ev_type.value
        assert row.payload["issue_key"] == "KAN-1"
        assert row.payload["project_key"] == "KAN"
        assert row.payload["project_id"] == str(proj_id)
        assert row.payload["actor_label"] == f"@usr-{maya_id.hex}"
        assert "@" not in row.payload["actor_label"][1:]  # never leaks email

    state_row = rows[len(categories)]
    assert state_row.payload["activity_event_type"] == ActivityEventType.ISSUE_STATE_CHANGED.value
    assert state_row.payload["to_state_id"] == str(done_state_id)
    assert state_row.payload["to_state_name"] == done_state_name

    purged_row = rows[len(categories) + 1]
    assert purged_row.payload["activity_event_type"] == ActivityEventType.ISSUE_PURGED.value
    assert purged_row.payload["issue_key"] == "KAN-1"

    state_db_row = rows[len(categories) + 2]
    assert state_db_row.payload["to_state_id"] == str(done_state_id)
    assert state_db_row.payload["to_state_name"] == done_state_name

    work_row = rows[len(categories) + 3]
    assert work_row.topic == "issue.transitioned"
    assert work_row.payload["activity_event_type"] == ActivityEventType.WORK_COMPLETED.value
    assert work_row.payload["issue_key"] == "KAN-1"
    assert work_row.payload["project_key"] == "KAN"
    assert work_row.payload["project_id"] == str(proj_id)
    assert work_row.payload["to_state_id"] == str(done_state_id)
    assert work_row.payload["to_state_name"] == done_state_name
    assert work_row.payload["actor_label"] == f"@usr-{maya_id.hex}"
    assert work_row.payload.get("truncated") is True
    assert _serialized_ascii_len(work_row.payload) <= MAX_PAYLOAD_BYTES

    sticky_row = rows[-1]
    assert sticky_row.payload["activity_event_type"] == ActivityEventType.STICKY_CREATED.value
    assert sticky_row.payload["project_key"] == "KAN"
    assert sticky_row.payload["project_id"] == str(proj_id)
    assert sticky_row.payload["actor_label"] == f"@usr-{maya_id.hex}"


@pytest.mark.asyncio
async def test_async_gate_outbox_payload_enrichment_and_parity(
    pg_worker_db: AsyncEngine,
) -> None:
    """Verify GateEventType.* outbox payloads across dispatch, pending, approved, rejected, timed_out, cancelled."""
    factory = RLSSessionFactory(pg_worker_db)
    fx = await create_realtime_test_fixtures(factory)
    ws_id = fx["ws_id"]
    admin_id = fx["admin_id"]
    proj_id = fx["proj_id"]
    issue_id = fx["issue_id"]

    ctx = RLSContext(principal_id=admin_id, workspace_id=ws_id, aal_level=1)
    caller = PrincipalContext(
        principal_id=admin_id,
        workspace_id=ws_id,
        token_scopes=("session",),
        aal_level=1,
    )

    async with factory.session(ctx) as session:
        states = list(
            (
                await session.execute(
                    select(WorkflowState).where(WorkflowState.project_id == proj_id)
                )
            )
            .scalars()
            .all()
        )
        todo_state = next(s for s in states if s.state_group == "unstarted")
        done_state = next(s for s in states if s.state_group == "completed")

        agent_p = Principal(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            principal_type="AGENT",
            display_name="QA Gate Agent",
        )
        session.add(agent_p)
        await session.flush()

        agent_def = AgentDefinition(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj_id,
            principal_id=agent_p.id,
            slug="qa-checker",
            display_name="QA Gate Agent",
            harness_kind="in_app_sdk",
            provider_kind="openai",
            model_id="gpt-4o",
            timeout_ms=60000,
        )
        session.add(agent_def)
        await session.flush()

        manifest_sha = compute_hook_manifest_sha256(
            hook_kind="agent_interceptor",
            wasm_module_sha256=None,
            agent_definition_id=agent_def.id,
            allowed_mutable_fields=[],
            failure_policy="fail_closed",
            from_state_id=None,
            to_state_id=done_state.id,
        )
        hook = WorkflowTransitionHook(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj_id,
            from_state_id=None,
            to_state_id=done_state.id,
            sort_rank="10",
            name="reality_check_hook",
            hook_kind="agent_interceptor",
            is_enabled=True,
            wasm_module_sha256=None,
            agent_definition_id=agent_def.id,
            allowed_mutable_fields=[],
            failure_policy="fail_closed",
            manifest_sha256=manifest_sha,
        )
        session.add(hook)
        await session.flush()

        issue = (await session.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
        await TransitionEngine.request_transition(session, "KAN-1", todo_state.id, caller)
        await session.refresh(issue)
        snap = await compute_issue_toctou_snapshot_digest(session, issue)

        dispatcher = AgentGateDispatcher()

        # 1. Dispatch + Pending + Approve
        exec_approve = WorkflowTransitionExecution(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj_id,
            issue_id=issue.id,
            invoking_principal_id=admin_id,
            from_state_id=todo_state.id,
            to_state_id=done_state.id,
            status="running_sync",
            hop_depth=0,
            issue_body_sha256_snapshot=snap,
        )
        session.add(exec_approve)
        await session.flush()
        await dispatcher.dispatch(session, exec_approve, [hook], caller)
        await GateCoordinator.record_decision(
            session,
            exec_approve.id,
            hook.id,
            GateDecision(
                decision="approve",
                reason_markdown="All checks green " + ("✅" * 300),
                verdict_sha256=hashlib.sha256(b"ok").digest(),
                latency_ms=42,
            ),
        )

        # 2. Transition issue back to Todo via TransitionEngine, then dispatch + Reject
        await TransitionEngine.request_transition(session, "KAN-1", todo_state.id, caller)
        await session.refresh(issue)
        snap2 = await compute_issue_toctou_snapshot_digest(session, issue)
        exec_reject = WorkflowTransitionExecution(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj_id,
            issue_id=issue.id,
            invoking_principal_id=admin_id,
            from_state_id=todo_state.id,
            to_state_id=done_state.id,
            status="running_sync",
            hop_depth=0,
            issue_body_sha256_snapshot=snap2,
        )
        session.add(exec_reject)
        await session.flush()
        await dispatcher.dispatch(session, exec_reject, [hook], caller)
        await GateCoordinator.record_decision(
            session,
            exec_reject.id,
            hook.id,
            GateDecision(
                decision="reject",
                reason_markdown="Missing proof " + ("🛑" * 300),
                verdict_sha256=hashlib.sha256(b"no").digest(),
                latency_ms=17,
            ),
        )

        # 3. Dispatch + record_failure (TIMED_OUT)
        exec_timeout = WorkflowTransitionExecution(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj_id,
            issue_id=issue.id,
            invoking_principal_id=admin_id,
            from_state_id=todo_state.id,
            to_state_id=done_state.id,
            status="running_sync",
            hop_depth=0,
            issue_body_sha256_snapshot=snap2,
        )
        session.add(exec_timeout)
        await session.flush()
        await dispatcher.dispatch(session, exec_timeout, [hook], caller)
        await GateCoordinator.record_failure(
            session,
            exec_timeout.id,
            hook.id,
            "GATE_TIMEOUT",
            detail="Timed out " + ("⏱️" * 300),
        )

        # 4. Dispatch + operator cancel()
        exec_cancel = WorkflowTransitionExecution(
            id=uuid.uuid4(),
            workspace_id=ws_id,
            project_id=proj_id,
            issue_id=issue.id,
            invoking_principal_id=admin_id,
            from_state_id=todo_state.id,
            to_state_id=done_state.id,
            status="running_sync",
            hop_depth=0,
            issue_body_sha256_snapshot=snap2,
        )
        session.add(exec_cancel)
        await session.flush()
        await dispatcher.dispatch(session, exec_cancel, [hook], caller)
        await GateCoordinator.cancel(session, exec_cancel.id, caller)
        await session.commit()

    async with factory.session(ctx) as session:
        gate_rows = list(
            (
                await session.execute(
                    select(OutboxEvent)
                    .where(
                        OutboxEvent.workspace_id == ws_id,
                        OutboxEvent.topic.like("workflow.gate.%"),
                    )
                    .order_by(OutboxEvent.seq)
                )
            )
            .scalars()
            .all()
        )

    by_topic: dict[str, list[OutboxEvent]] = {}
    for gr in gate_rows:
        by_topic.setdefault(gr.topic, []).append(gr)

    for topic in (
        "workflow.gate.dispatch",
        "workflow.gate.pending",
        "workflow.gate.approved",
        "workflow.gate.rejected",
        "workflow.gate.timed_out",
        "workflow.gate.cancelled",
    ):
        assert topic in by_topic
        for ev in by_topic[topic]:
            assert ev.payload["project_key"] == "KAN"
            assert ev.payload["project_id"] == str(proj_id)
            assert ev.payload["issue_key"] == "KAN-1"
            assert ev.payload["to_state_id"] == str(done_state.id)
            assert ev.payload["to_state_name"] == done_state.name
            assert ev.payload["from_state_id"] == str(todo_state.id)
            assert ev.payload["actor_label"]
            assert _serialized_ascii_len(ev.payload) <= MAX_PAYLOAD_BYTES

    assert by_topic["workflow.gate.pending"][0].payload["activity_event_type"] == "GATE_PENDING"
    assert by_topic["workflow.gate.approved"][0].payload["activity_event_type"] == "GATE_APPROVED"
    assert "reason_preview" in by_topic["workflow.gate.approved"][0].payload
    assert by_topic["workflow.gate.rejected"][0].payload["activity_event_type"] == "GATE_REJECTED"
    assert by_topic["workflow.gate.timed_out"][0].payload["activity_event_type"] == "GATE_TIMED_OUT"

    cancel_ev = by_topic["workflow.gate.cancelled"][0]
    assert cancel_ev.payload["activity_event_type"] == "GATE_CANCELLED"
    assert cancel_ev.payload["hook_name"] == "reality_check_hook"
    assert cancel_ev.payload["agent_slug"] == "qa-checker"
    assert cancel_ev.payload["harness_kind"] == "in_app_sdk"
    assert cancel_ev.payload["actor_label"] == f"@usr-{admin_id.hex}"


@pytest.mark.asyncio
async def test_realtime_outbox_unit_helpers_and_compaction_edges() -> None:
    """Cover sanitization, actor resolution, ASCII byte bounding, compaction, and context helpers."""
    assert _extract_string({"a": "", "b": 1, "c": "ok"}, "a", "b", "c") == "ok"
    assert _extract_string({}, "missing") is None
    uid = uuid.uuid4()
    assert _extract_uuid({"id": "bad", "id2": str(uid)}, "id", "id2") == uid
    assert _extract_uuid({"id": uid}, "id") == uid
    assert _extract_uuid({"id": "bad"}, "id") is None

    # Sanitization: removes control chars, surrogates, email domain PII, secrets
    assert sanitize_actor_label(None) is None
    assert sanitize_actor_label("   \n\t ") is None
    assert sanitize_actor_label("Bearer secret-token") is None
    assert sanitize_actor_label("alice@example.com") == "@alice"
    assert sanitize_actor_label("Maya\nLin\x00\ud800") == "MayaLin"

    # bound_json_ascii_str handles emoji expansion and tiny limits
    assert bound_json_ascii_str("hello", 2) == ""
    assert bound_json_ascii_str("hello", 4) == "he"
    bounded_emoji = bound_json_ascii_str("🔥" * 50, 40)
    assert len(json.dumps(bounded_emoji, ensure_ascii=True).encode("utf-8")) <= 40

    # resolve_actor_label from payload dict, redacted actor ignored, identity_map, fallback, system
    sess_mock = AsyncMock()
    sess_mock.identity_map = {}
    assert await resolve_actor_label(sess_mock, None) == "system"
    assert await resolve_actor_label(sess_mock, uid, {"actor_label": "@custom"}) == "@custom"
    assert await resolve_actor_label(sess_mock, uid, {"actor": {"handle": "bob"}}) == "bob"
    assert (
        await resolve_actor_label(
            sess_mock, uid, {"actor": {"redacted": True, "label": "Redacted"}}
        )
        == f"@{uid.hex[:8]}"
    )

    p_mock = MagicMock(spec=Principal, display_name="Agent Alpha", principal_type="AGENT")
    o_mock = MagicMock(spec=ObjectRecord, canonical_key="alpha-bot")
    sess_mock.identity_map = {(Principal, (uid,)): p_mock, (ObjectRecord, (uid,)): o_mock}
    assert await resolve_actor_label(sess_mock, uid) == "alpha-bot"

    p_user = MagicMock(spec=Principal, display_name="Alice", principal_type="USER")
    o_user = MagicMock(spec=ObjectRecord, canonical_key="alice")
    sess_mock.identity_map = {(Principal, (uid,)): p_user, (ObjectRecord, (uid,)): o_user}
    assert await resolve_actor_label(sess_mock, uid) == "@alice"

    sess_mock.identity_map = {(Principal, (uid,)): p_mock}
    assert await resolve_actor_label(sess_mock, uid) == "Agent Alpha"

    sess_mock.identity_map = {
        (Principal, (uid,)): MagicMock(spec=Principal, display_name="", principal_type="USER")
    }
    assert await resolve_actor_label(sess_mock, uid) == f"@{uid.hex[:8]}"

    # compact_outbox_payload: under limit returns untouched; oversized shrinks & drops & minimal fallback
    small = {"issue_key": "KAN-1", "project_key": "KAN", "activity_event_type": "ISSUE_CREATED"}
    assert compact_outbox_payload(small) == small

    deep_oversized = {
        "issue_key": "KAN-1",
        "project_key": "KAN",
        "project_id": str(uid),
        "activity_event_type": "WORK_COMPLETED",
        "actor_label": "@maya",
        "to_state_id": str(uid),
        "to_state_name": "Done",
        "verification_proof": {
            "reality_checker": {
                "verdict": "READY",
                "grade": "A",
                "extra": {"d1": {"d2": {"d3": {f"k{i}": f"v{i}" for i in range(12)}}}},
            },
            "bulk_items": [f"item-{i}-" + ("x" * 200) for i in range(15)],
        },
        **{f"extra_{i}": "y" * 500 for i in range(25)},
    }
    compacted = compact_outbox_payload(deep_oversized, max_bytes=MAX_PAYLOAD_BYTES)
    assert compacted["truncated"] is True
    assert compacted["issue_key"] == "KAN-1"
    assert _serialized_ascii_len(compacted) <= MAX_PAYLOAD_BYTES

    tiny_compacted = compact_outbox_payload(
        {"issue_key": "KAN-1", "project_key": "KAN", "key": "KAN-1", "extra": "a" * 500},
        max_bytes=90,
    )
    assert tiny_compacted["truncated"] is True
    assert _serialized_ascii_len(tiny_compacted) <= 90

    # Minimal fallback when core fields alone exceed tiny max_bytes
    minimal_fallback = compact_outbox_payload(
        {
            "issue_key": "KAN-1",
            "project_key": "KAN",
            "key": "KAN-1",
            "to_state_name": "X" * 200,
            "extra": "a" * 200,
        },
        max_bytes=120,
    )
    assert minimal_fallback["truncated"] is True
    assert minimal_fallback["issue_key"] == "KAN-1"

    # Non-UUID issue_id transition state + DB lookup fallback in _resolve_transition_state
    tr_state_id = uuid.uuid4()
    sess_tr_db = AsyncMock()
    wf_state_cached = MagicMock(spec=WorkflowState)
    wf_state_cached.name = "In Review"
    sess_tr_db.identity_map = {(WorkflowState, (tr_state_id,)): wf_state_cached}
    r_empty_tr = MagicMock()
    r_empty_tr.first.return_value = None
    sess_tr_db.execute.return_value = r_empty_tr
    await handle_activity_event(
        sess_tr_db,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=None,
            actor_principal_id=None,
            event_type=ActivityEventType.ISSUE_STATE_CHANGED,
            category=ActivityCategory.HISTORY,
            payload={"issue_key": "OPS-9", "to_state_id": str(tr_state_id)},
        ),
    )
    tr_params = sess_tr_db.execute.call_args_list[-1][0][0].compile().params
    assert tr_params["payload"]["to_state_name"] == "In Review"

    # Mock session WORK_COMPLETED without identity_map covers non-real-session guards
    await handle_activity_event(
        sess_tr_db,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=uuid.uuid4(),
            actor_principal_id=None,
            event_type=ActivityEventType.WORK_COMPLETED,
            category=ActivityCategory.HISTORY,
            payload={"to_state_id": str(uuid.uuid4()), "extra_num": 42},
        ),
    )

    # _first_row awaitable/coro safety
    async def _async_first() -> tuple[str]:
        return ("x",)

    res_coro = MagicMock()
    res_coro.first = _async_first
    assert _first_row(res_coro) is None
    res_await = MagicMock()
    res_await.first.return_value = _async_first()
    assert _first_row(res_await) is None

    # identity_map issue + workflow_state transition resolution
    proj_id = uuid.uuid4()
    state_id = uuid.uuid4()
    issue_id = uuid.uuid4()
    wf_state_mock = MagicMock(spec=WorkflowState)
    wf_state_mock.name = "Done"
    sess_im = AsyncMock()
    sess_im.identity_map = {
        (Issue, (issue_id,)): MagicMock(
            spec=Issue, project_id=proj_id, sequence_id=7, state_id=state_id
        ),
        (Project, (proj_id,)): MagicMock(spec=Project, identifier="OPS"),
        (WorkflowState, (state_id,)): wf_state_mock,
    }
    await handle_activity_event(
        sess_im,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=issue_id,
            actor_principal_id=uid,
            event_type=ActivityEventType.WORK_COMPLETED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    params = sess_im.execute.call_args_list[-1][0][0].compile().params
    assert params["payload"]["issue_key"] == "OPS-7"
    assert params["payload"]["to_state_id"] == str(state_id)
    assert params["payload"]["to_state_name"] == "Done"

    # Explicit WORK_COMPLETED verification_proof compaction branch
    await handle_activity_event(
        sess_im,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=issue_id,
            actor_principal_id=uid,
            event_type=ActivityEventType.WORK_COMPLETED,
            category=ActivityCategory.HISTORY,
            payload={"verification_proof": {"summary": "x" * 9000, "items": list(range(10))}},
        ),
    )
    vp_params = sess_im.execute.call_args_list[-1][0][0].compile().params
    assert vp_params["payload"]["truncated"] is True
    assert _serialized_ascii_len(vp_params["payload"]) <= MAX_PAYLOAD_BYTES

    # Sticky, purged, and project lookup helpers
    sess_helpers = AsyncMock()
    sess_helpers.identity_map = {}
    assert await _resolve_project_id_by_key(sess_helpers, uuid.uuid4(), None) is None
    r_pid = MagicMock()
    r_pid.first.return_value = (proj_id,)
    sess_helpers.execute.return_value = r_pid
    assert await _is_project_id(sess_helpers, proj_id) is True
    assert await _resolve_project_id_by_key(sess_helpers, uuid.uuid4(), "KAN") == proj_id
    r_ident = MagicMock()
    r_ident.first.return_value = ("KAN",)
    sess_helpers.execute.return_value = r_ident
    assert await _resolve_project_identifier(sess_helpers, proj_id) == "KAN"

    sess_sticky = AsyncMock()
    sess_sticky.identity_map = {(Sticky, (issue_id,)): MagicMock(project_id=proj_id)}
    r_none = MagicMock()
    r_none.first.return_value = None
    r_stk = MagicMock()
    r_stk.first.return_value = ("STK",)
    sess_sticky.execute.side_effect = [r_none, r_stk, MagicMock()]
    await handle_activity_event(
        sess_sticky,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=issue_id,
            actor_principal_id=None,
            event_type=ActivityEventType.STICKY_CREATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    assert (
        sess_sticky.execute.call_args_list[-1][0][0].compile().params["payload"]["project_key"]
        == "STK"
    )

    sess_purged = AsyncMock()
    sess_purged.identity_map = {}
    r_p_lookup = MagicMock()
    r_p_lookup.first.return_value = (proj_id,)
    sess_purged.execute.return_value = r_p_lookup
    rp, ro = await _resolve_purged_issue_context(
        sess_purged, uuid.uuid4(), None, {"issue_id": str(issue_id)}, (None, "KAN-5")
    )
    assert (rp, ro) == (proj_id, issue_id)

    # Additional branch coverage: email with no dot, bad identity_map, cached project, purged with project object_id, sticky DB row
    assert sanitize_actor_label("not-email@localhost") == "not-email@localhost"
    assert sanitize_actor_label("Agent Name") == "Agent Name"
    assert (
        await resolve_actor_label(AsyncMock(identity_map=None), uid, {"actor": {"handle": ""}})
        == f"@{uid.hex[:8]}"
    )

    mid_compacted = compact_outbox_payload(
        {
            "issue_key": "KAN-1",
            "project_key": "KAN",
            "verification_proof": {
                "ticket_key": "KAN-1",
                "verdict": "READY",
                "nested": {"d1": {"d2": {"d3": {"a": "x", "b": 1}}}},
            },
            "a_long": "z" * 4000,
            "b_long": "y" * 4000,
        },
        max_bytes=500,
    )
    assert mid_compacted["truncated"] is True
    assert _serialized_ascii_len(mid_compacted) <= 500

    sess_proj_edge = AsyncMock()
    sess_proj_edge.identity_map = {(Project, (proj_id,)): MagicMock(identifier="CACHED")}
    assert await _is_project_id(sess_proj_edge, proj_id) is True
    assert await _resolve_project_identifier(sess_proj_edge, proj_id) == "CACHED"
    r_empty = MagicMock()
    r_empty.first.return_value = None
    sess_proj_edge.execute.return_value = r_empty
    assert await _resolve_project_id_by_key(sess_proj_edge, uuid.uuid4(), "NONE") is None
    assert await _resolve_project_identifier(sess_proj_edge, uuid.uuid4()) is None

    sess_purged_proj = AsyncMock()
    sess_purged_proj.identity_map = {(Project, (proj_id,)): MagicMock(identifier="P1")}
    rp2, ro2 = await _resolve_purged_issue_context(
        sess_purged_proj, uuid.uuid4(), proj_id, {"issue_id": str(issue_id)}, (None, "P1-9")
    )
    assert (rp2, ro2) == (proj_id, issue_id)

    sess_sticky_db = AsyncMock()
    sess_sticky_db.identity_map = {}
    r_stk_row = MagicMock()
    r_stk_row.first.return_value = (proj_id, "STKDB")
    sess_sticky_db.execute.side_effect = [r_stk_row, MagicMock()]
    await handle_activity_event(
        sess_sticky_db,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=issue_id,
            actor_principal_id=None,
            event_type=ActivityEventType.STICKY_UPDATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    assert (
        sess_sticky_db.execute.call_args_list[-1][0][0].compile().params["payload"]["project_key"]
        == "STKDB"
    )

    sess_proj_only = AsyncMock()
    sess_proj_only.identity_map = {(Project, (proj_id,)): MagicMock(identifier="DERIVED")}
    r_no_issue = MagicMock()
    r_no_issue.first.return_value = None
    sess_proj_only.execute.return_value = r_no_issue
    await handle_activity_event(
        sess_proj_only,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=issue_id,
            actor_principal_id=None,
            event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
            category=ActivityCategory.HISTORY,
            payload={"project_id": str(proj_id)},
        ),
    )
    assert (
        sess_proj_only.execute.call_args_list[-1][0][0].compile().params["payload"]["project_key"]
        == "DERIVED"
    )

    # Unmapped event ignored + listener registration idempotency
    sess_unmapped = AsyncMock()
    await handle_activity_event(
        sess_unmapped,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=issue_id,
            actor_principal_id=None,
            event_type="UNKNOWN_NOOP",  # type: ignore[arg-type]
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    assert not sess_unmapped.execute.called

    clear_realtime_outbox_listener()
    register_realtime_outbox_listener()
    register_realtime_outbox_listener()


@pytest.mark.asyncio
async def test_sticky_outbox_payload_cannot_be_spoofed_by_raw_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Caller-supplied routing metadata keys in raw_payload must not override sticky event fields."""
    sticky_id = uuid.uuid4()
    proj_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    sess = AsyncMock()
    sess.identity_map = {
        (Sticky, (sticky_id,)): MagicMock(project_id=proj_id),
        (Project, (proj_id,)): MagicMock(identifier="REALSTK"),
    }
    sess.execute.return_value = MagicMock()

    # Return a trusted label distinct from raw_payload['actor_label'] to prove
    # sticky_payload excludes caller-supplied routing keys instead of overwriting.
    monkeypatch.setattr(
        "kanban.services.realtime_outbox.resolve_actor_label",
        AsyncMock(return_value="@trusted-actor"),
    )

    await handle_activity_event(
        sess,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            object_id=sticky_id,
            actor_principal_id=actor_id,
            event_type=ActivityEventType.STICKY_UPDATED,
            category=ActivityCategory.HISTORY,
            payload={
                "id": "spoofed-id",
                "key": "SPOOF-1",
                "issue_key": "SPOOF-1",
                "project_key": "SPOOF",
                "project_id": str(uuid.uuid4()),
                "activity_event_type": "ISSUE_DELETED",
                "actor_label": "@spoofed-admin",
                "color": "blue",
            },
        ),
    )

    outbox_payload = sess.execute.call_args_list[-1][0][0].compile().params["payload"]
    assert outbox_payload["id"] == str(sticky_id)
    assert outbox_payload["activity_event_type"] == ActivityEventType.STICKY_UPDATED.value
    assert outbox_payload["actor_label"] == "@trusted-actor"
    assert outbox_payload["project_id"] == str(proj_id)
    assert outbox_payload["project_key"] == "REALSTK"
    assert "key" not in outbox_payload
    assert "issue_key" not in outbox_payload
    assert outbox_payload["color"] == "blue"
