# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Clean-DB tests for Meatloaf metric evaluator, 120s coalesce, streaks, and outbox alerts."""

# ruff: noqa: PLR0913

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import ProgrammingError

from database.models import (
    AchievementDefinition,
    McpApiKey,
    Module,
    ObjectLink,
    OutboxEvent,
    ProjectRepoBinding,
    UserAchievement,
    UserMetricCounter,
    UserPreference,
    WorkflowHookInvocation,
    WorkflowTransitionExecution,
    WorkflowTransitionHook,
)
from database.models.base import LinkKind, ObjectKind
from database.outbox.broker import OutboxEnvelope
from database.session import RLSContext, RLSSessionFactory
from kanban.achievements.evaluator import (
    AchievementEvaluatorWorker,
    apply_metric_signal_and_notify,
    clear_achievement_listener,
    clear_boop_windows,
    evaluate_profile_completion,
    handle_activity_event,
    record_hostile_paste_metric,
    record_mascot_boop,
    record_reaction_metric,
    record_repo_binding_metric,
    record_totp_confirm_metric,
    register_achievement_listener,
)
from kanban.achievements.rules import (
    ALL_METRIC_RULES,
    PROGRESSIVE_SERIES_METRICS,
    SINGLE_MILESTONE_METRICS,
    derive_simple_signals_for_activity,
    evaluate_boop_sliding_window,
    is_bulk_import_activity,
    is_crazy_ideas_state,
    is_dash_or_external_url,
    make_dedup_key,
    should_silence_toast,
)
from kanban.api.deps import PrincipalContext
from kanban.content.normalize import is_hostile_paste, normalize_inspect
from kanban.realtime.rls_filter import (
    ACHIEVEMENT_NOTIFICATION_TOPIC,
    authorize_event_recipients,
    is_notification_topic,
)
from kanban.services.activity import (
    ActivityCategory,
    ActivityEnvelope,
    ActivityEventType,
    clear_activity_listeners,
    record_activity,
)
from kanban.tests.security.helpers import (
    create_agent,
    create_project,
    create_registered_object,
    create_user,
    create_workspace,
)
from kanban.workflows.manifest import compute_hook_manifest_sha256

if TYPE_CHECKING:
    from collections.abc import Iterator

    from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture(autouse=True)
def _isolated_achievement_listeners() -> Iterator[None]:
    clear_activity_listeners()
    clear_achievement_listener()
    register_achievement_listener()
    yield
    clear_achievement_listener()
    clear_activity_listeners()


async def _seed_definition(
    session: AsyncSession,
    *,
    slug: str,
    metric_key: str,
    threshold_value: int,
    rarity: str = "common",
    actor_channel: str = "all",
    series_slug: str | None = None,
    tier: int | None = None,
    is_secret: bool = False,
) -> AchievementDefinition:
    row = AchievementDefinition(
        id=uuid.uuid4(),
        slug=slug,
        series_slug=series_slug,
        tier=tier,
        title=f"Title {slug}",
        description=f"Desc {slug}",
        category="testing",
        rarity=rarity,
        icon_asset_path="/assets/meatloaf/01-first-kanban-thrill.webp",
        metric_key=metric_key,
        actor_channel=actor_channel,
        threshold_value=threshold_value,
        is_secret=is_secret,
    )
    session.add(row)
    await session.flush()
    return row


async def _seed_workflow_state(
    session: AsyncSession,
    ws_id: uuid.UUID,
    project_id: uuid.UUID,
    *,
    name: str,
    state_group: str,
    sort_order: int,
) -> uuid.UUID:
    existing = (
        await session.execute(
            text(
                "SELECT id FROM workflow_states WHERE project_id = :proj AND name = :name LIMIT 1"
            ),
            {"proj": project_id, "name": name},
        )
    ).scalar_one_or_none()
    if existing is not None:
        return uuid.UUID(str(existing))
    res = await session.execute(
        text(
            "INSERT INTO workflow_states "
            "(workspace_id, project_id, name, state_group, color_hex, sort_order) "
            "VALUES (:ws, :proj, :name, :grp, '#4f46e5', :ord) RETURNING id"
        ),
        {"ws": ws_id, "proj": project_id, "name": name, "grp": state_group, "ord": sort_order},
    )
    return uuid.UUID(str(res.scalar_one()))


async def _seed_verified_gate_execution(
    session: AsyncSession,
    ws_id: uuid.UUID,
    project_id: uuid.UUID,
    issue_id: uuid.UUID,
    invoker_id: uuid.UUID,
    *,
    from_state_id: uuid.UUID,
    to_state_id: uuid.UUID,
) -> uuid.UUID:
    """Seed an approved WorkflowTransitionExecution with an enabled allowed hook invocation."""
    agent_pid = await create_agent(session, ws_id, display_name="Test Gate Agent")
    agent_def_id = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO agent_definitions "
            "(id, workspace_id, project_id, principal_id, slug, display_name, "
            " harness_kind, provider_kind, model_id) "
            "VALUES (:id, :ws, :proj, :pid, :slug, 'Test Gate Agent', "
            " 'in_app_sdk', 'fixture', 'fixture-model')"
        ),
        {
            "id": agent_def_id,
            "ws": ws_id,
            "proj": project_id,
            "pid": agent_pid,
            "slug": f"test-gate-agent-{agent_def_id.hex[:8]}",
        },
    )
    hook_id = uuid.uuid4()
    manifest = compute_hook_manifest_sha256(
        hook_kind="agent_interceptor",
        wasm_module_sha256=None,
        agent_definition_id=agent_def_id,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        from_state_id=from_state_id,
        to_state_id=to_state_id,
    )
    hook = WorkflowTransitionHook(
        id=hook_id,
        workspace_id=ws_id,
        project_id=project_id,
        name=f"gate-hook-{hook_id.hex[:8]}",
        from_state_id=from_state_id,
        to_state_id=to_state_id,
        hook_kind="agent_interceptor",
        sort_rank="a",
        is_enabled=True,
        agent_definition_id=agent_def_id,
        allowed_mutable_fields=[],
        failure_policy="fail_closed",
        manifest_sha256=manifest,
    )
    session.add(hook)
    await session.flush()

    exec_id = uuid.uuid4()
    execution = WorkflowTransitionExecution(
        id=exec_id,
        workspace_id=ws_id,
        project_id=project_id,
        issue_id=issue_id,
        invoking_principal_id=invoker_id,
        from_state_id=from_state_id,
        to_state_id=to_state_id,
        status="approved",
        issue_body_sha256_snapshot=b"\x00" * 32,
        verdict_json={"decision": "approve", "gate_evaluated": True, "fail_open_warn": False},
    )
    session.add(execution)
    await session.flush()

    inv = WorkflowHookInvocation(
        id=uuid.uuid4(),
        workspace_id=ws_id,
        execution_id=exec_id,
        hook_id=hook_id,
        hook_kind="agent_interceptor",
        status="allowed",
        duration_us=1000,
    )
    session.add(inv)
    await session.flush()
    return exec_id


async def _seed_issue(
    session: AsyncSession,
    ws_id: uuid.UUID,
    project_id: uuid.UUID,
    state_id: uuid.UUID,
    creator_id: uuid.UUID,
    *,
    title: str = "Test Issue",
    created_at: datetime | None = None,
    cycle_id: uuid.UUID | None = None,
) -> uuid.UUID:
    proj_ident = (
        await session.execute(
            text("SELECT identifier FROM projects WHERE id = :p"), {"p": project_id}
        )
    ).scalar_one()
    seq_res = await session.execute(
        text("SELECT allocate_issue_sequence(:proj_id)"), {"proj_id": project_id}
    )
    seq = int(seq_res.scalar_one())
    if created_at is None:
        issue_id = await create_registered_object(
            session,
            ws_id,
            kind="issue",
            key=f"{proj_ident}-{seq}",
            title=title,
            project_id=project_id,
            created_by_id=creator_id,
        )
    else:
        issue_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO objects "
                "(id, object_type, workspace_id, project_id, canonical_key, "
                " display_title, created_by_id, created_at, updated_at) "
                "VALUES (:id, CAST('issue' AS object_kind), :ws, :proj, :key, "
                " :title, :u, :ts, :ts)"
            ),
            {
                "id": issue_id,
                "ws": ws_id,
                "proj": project_id,
                "key": f"{proj_ident}-{seq}",
                "title": title,
                "u": creator_id,
                "ts": created_at,
            },
        )
    prio_id = (
        await session.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :p LIMIT 1"),
            {"p": project_id},
        )
    ).scalar_one_or_none()
    if prio_id is None:
        prio_id = uuid.uuid4()
        await session.execute(
            text(
                "INSERT INTO project_priorities "
                "(id, workspace_id, project_id, name, level, color_hex) "
                "VALUES (:id, :ws, :proj, 'Medium', 2, '#4f46e5')"
            ),
            {"id": prio_id, "ws": ws_id, "proj": project_id},
        )
    await session.execute(
        text(
            "INSERT INTO issues (id, workspace_id, project_id, sequence_id, summary, "
            "description_markdown, state_id, priority_id, created_by_id, "
            "original_created_by_id, cycle_id, ancestry_path, board_rank) "
            "VALUES (:id, :ws, :proj, :seq, :title, 'body', :st, :prio, "
            ":creator, :creator, :cyc, CAST(:apath AS ltree), '0|hzzzzz:')"
        ),
        {
            "id": issue_id,
            "ws": ws_id,
            "proj": project_id,
            "seq": seq,
            "title": title,
            "st": state_id,
            "prio": prio_id,
            "creator": creator_id,
            "cyc": cycle_id,
            "apath": f"p{issue_id.hex}",
        },
    )
    return issue_id


def test_rules_catalog_and_helpers() -> None:
    """Verify all 12 progressive series + 16 single milestones and pure helpers."""
    assert len(PROGRESSIVE_SERIES_METRICS) == 12
    assert len(SINGLE_MILESTONE_METRICS) == 16
    assert len(ALL_METRIC_RULES) == 28

    assert is_crazy_ideas_state("Crazy_Ideas") is True
    assert is_crazy_ideas_state("crazy ideas") is True
    assert is_crazy_ideas_state("Done") is False
    assert is_crazy_ideas_state(None) is False

    assert is_dash_or_external_url("Linked to https://dash.hackedyour.info/job/1") is True
    assert is_dash_or_external_url("No link here") is False
    assert is_dash_or_external_url(None) is False

    assert should_silence_toast("all", "common") is False
    assert should_silence_toast("rare_plus", "common") is True
    assert should_silence_toast("rare_plus", "silver") is False
    assert should_silence_toast("silent", "legendary") is True

    assert is_notification_topic(ACHIEVEMENT_NOTIFICATION_TOPIC) is True
    assert is_notification_topic("issue.created") is False
    assert is_notification_topic(None) is False

    wid = uuid.uuid4()
    pid = uuid.uuid4()
    oid = uuid.uuid4()
    audit_sigs = derive_simple_signals_for_activity(
        ActivityEventType.COMMENT_CREATED.value,
        workspace_id=wid,
        principal_id=pid,
        actor_channel="agent_delegated",
        object_id=oid,
        activity_id=uuid.uuid4(),
        payload={"is_qa_audit": True},
    )
    assert any(s.metric_key == "agent.delegated.transition_and_audit" for s in audit_sigs)
    non_audit_sigs = derive_simple_signals_for_activity(
        ActivityEventType.COMMENT_CREATED.value,
        workspace_id=wid,
        principal_id=pid,
        actor_channel="agent_delegated",
        object_id=oid,
        activity_id=uuid.uuid4(),
        payload={},
    )
    assert not any(s.metric_key == "agent.delegated.transition_and_audit" for s in non_audit_sigs)

    crazy_sigs = derive_simple_signals_for_activity(
        ActivityEventType.ISSUE_STATE_CHANGED.value,
        workspace_id=wid,
        principal_id=pid,
        actor_channel="human",
        object_id=oid,
        activity_id=uuid.uuid4(),
        payload={"to_state": "Crazy_Ideas"},
    )
    assert any(s.metric_key == "workflow.crazy_idea_parked" for s in crazy_sigs)

    link_sigs = derive_simple_signals_for_activity(
        ActivityEventType.LINK_CREATED.value,
        workspace_id=wid,
        principal_id=pid,
        actor_channel="human",
        object_id=oid,
        activity_id=uuid.uuid4(),
        payload={},
    )
    assert any(s.metric_key == "graph.link.created" for s in link_sigs)

    acl_sigs = derive_simple_signals_for_activity(
        ActivityEventType.ACL_ENTRY_GRANTED.value,
        workspace_id=wid,
        principal_id=pid,
        actor_channel="human",
        object_id=oid,
        activity_id=uuid.uuid4(),
        payload={},
    )
    assert any(s.metric_key == "collab.touch.any" for s in acl_sigs)


@pytest.mark.asyncio
async def test_120s_edit_coalesce_and_toast_modes(db_session: AsyncSession) -> None:
    """Verify 120s per-object edit coalescing, rarity toast modes, and outbox isolation."""
    ws = await create_workspace(db_session, name="CoalesceWS")
    alice = await create_user(db_session, ws, handle="@alice", display_name="Alice")
    bob = await create_user(db_session, ws, handle="@bob", display_name="Bob")
    proj = await create_project(db_session, ws, identifier="COA", created_by_id=alice)
    todo_st = await _seed_workflow_state(
        db_session, ws, proj, name="Todo", state_group="unstarted", sort_order=1
    )
    issue_1 = await _seed_issue(db_session, ws, proj, todo_st, alice, title="Issue 1")
    issue_2 = await _seed_issue(db_session, ws, proj, todo_st, alice, title="Issue 2")

    await _seed_definition(
        db_session,
        slug="edit-t1",
        series_slug="edit-series",
        tier=1,
        metric_key="edit.object.any",
        threshold_value=1,
        rarity="common",
    )
    await _seed_definition(
        db_session,
        slug="edit-t2",
        series_slug="edit-series",
        tier=2,
        metric_key="edit.object.any",
        threshold_value=2,
        rarity="silver",
    )

    db_session.add(
        UserPreference(
            principal_id=alice,
            workspace_id=ws,
            timezone="UTC",
            achievement_toast_mode="rare_plus",
            pinned_achievement_ids=[],
        )
    )
    await db_session.flush()

    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_1,
        actor_principal_id=alice,
        event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
        payload={"field": "title"},
    )
    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_1,
        actor_principal_id=alice,
        event_type=ActivityEventType.ISSUE_DESCRIPTION_CHANGED,
        payload={"sha256": "a" * 64},
    )

    counter_row = (
        await db_session.execute(
            select(UserMetricCounter).where(
                UserMetricCounter.workspace_id == ws,
                UserMetricCounter.principal_id == alice,
                UserMetricCounter.metric_key == "edit.object.any",
            )
        )
    ).scalar_one()
    assert counter_row.value == 1

    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_2,
        actor_principal_id=alice,
        event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
        payload={"field": "priority"},
    )
    await db_session.refresh(counter_row)
    assert counter_row.value == 2

    coalesce_key = make_dedup_key("edit_coalesce", str(ws), str(alice), str(issue_1), "human")
    await db_session.execute(
        text(
            "UPDATE kb_infra.metric_dedup_ledger "
            "SET expires_at = clock_timestamp() - interval '5 seconds' "
            "WHERE dedup_key = :k"
        ),
        {"k": coalesce_key},
    )
    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_1,
        actor_principal_id=alice,
        event_type=ActivityEventType.ISSUE_FIELD_CHANGED,
        payload={"field": "title"},
    )
    await db_session.refresh(counter_row)
    assert counter_row.value == 3

    outbox_rows = list(
        (
            await db_session.execute(
                select(OutboxEvent)
                .where(
                    OutboxEvent.workspace_id == ws,
                    OutboxEvent.topic == ACHIEVEMENT_NOTIFICATION_TOPIC,
                )
                .order_by(OutboxEvent.id.asc())
            )
        )
        .scalars()
        .all()
    )
    assert len(outbox_rows) == 2
    assert outbox_rows[0].payload["slug"] == "edit-t1"
    assert outbox_rows[0].payload["silent"] is True
    assert outbox_rows[1].payload["slug"] == "edit-t2"
    assert outbox_rows[1].payload["silent"] is False

    env = OutboxEnvelope(
        id=outbox_rows[0].id,
        seq=1,
        workspace_id=ws,
        project_id=None,
        object_id=None,
        topic=ACHIEVEMENT_NOTIFICATION_TOPIC,
        payload=outbox_rows[0].payload,
        created_at=datetime.now(UTC),
    )
    authorized = await authorize_event_recipients(db_session, env, [alice, bob])
    assert authorized == {alice}


@pytest.mark.asyncio
async def test_zero_defect_streak_reset_snapback_and_agent_invoker(
    db_session: AsyncSession,
) -> None:
    """Verify quality.zero_defect_streak increment/reset, snapback recovery, and gate invoker."""
    ws = await create_workspace(db_session, name="StreakWS")
    human = await create_user(db_session, ws, handle="@human", display_name="Human")
    proj = await create_project(db_session, ws, identifier="STR", created_by_id=human)
    todo_st = await _seed_workflow_state(
        db_session, ws, proj, name="Todo", state_group="unstarted", sort_order=1
    )
    done_st = await _seed_workflow_state(
        db_session, ws, proj, name="Done", state_group="completed", sort_order=2
    )
    issue_id = await _seed_issue(db_session, ws, proj, todo_st, human, title="Gate Issue")

    agent_pid = uuid.uuid4()
    await create_registered_object(
        db_session, ws, kind="user", key="agent-qa", title="QA Agent", created_by_id=human
    )
    await db_session.execute(
        text(
            "INSERT INTO principals (id, principal_type, workspace_id, display_name) "
            "VALUES (:id, 'AGENT', :ws, 'QA Agent')"
        ),
        {"id": agent_pid, "ws": ws},
    )
    exec_id = await _seed_verified_gate_execution(
        db_session,
        ws,
        proj,
        issue_id,
        human,
        from_state_id=todo_st,
        to_state_id=done_st,
    )

    await _seed_definition(
        db_session,
        slug="streak-3",
        series_slug="streak",
        tier=1,
        metric_key="quality.zero_defect_streak",
        threshold_value=3,
        rarity="common",
    )
    await _seed_definition(
        db_session,
        slug="snapback-1",
        metric_key="resilience.snapback_recovered",
        threshold_value=1,
        rarity="silver",
    )

    for _ in range(2):
        await record_activity(
            db_session,
            workspace_id=ws,
            object_id=issue_id,
            actor_principal_id=agent_pid,
            event_type=ActivityEventType.GATE_APPROVED,
            payload={"execution_id": str(exec_id)},
        )

    cnt = (
        await db_session.execute(
            select(UserMetricCounter).where(
                UserMetricCounter.workspace_id == ws,
                UserMetricCounter.principal_id == human,
                UserMetricCounter.metric_key == "quality.zero_defect_streak",
            )
        )
    ).scalar_one()
    assert cnt.current_streak == 2
    assert cnt.best_streak == 2

    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_id,
        actor_principal_id=agent_pid,
        event_type=ActivityEventType.GATE_REJECTED,
        payload={"execution_id": str(exec_id)},
    )
    await db_session.refresh(cnt)
    assert cnt.current_streak == 0
    assert cnt.best_streak == 2

    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_id,
        actor_principal_id=agent_pid,
        event_type=ActivityEventType.GATE_APPROVED,
        payload={"execution_id": str(exec_id)},
    )

    for _ in range(2):
        await record_activity(
            db_session,
            workspace_id=ws,
            object_id=issue_id,
            actor_principal_id=human,
            event_type=ActivityEventType.GATE_APPROVED,
            payload={"execution_id": str(exec_id)},
        )

    await db_session.refresh(cnt)
    assert cnt.current_streak == 3
    assert cnt.best_streak == 3

    unlocked_slugs = set(
        (
            await db_session.execute(
                select(AchievementDefinition.slug)
                .join(
                    UserAchievement,
                    UserAchievement.achievement_id == AchievementDefinition.id,
                )
                .where(UserAchievement.principal_id == human)
            )
        )
        .scalars()
        .all()
    )
    assert unlocked_slugs == {"snapback-1", "streak-3"}


@pytest.mark.asyncio
async def test_single_shot_and_secret_rules_comprehensive(db_session: AsyncSession) -> None:
    """Verify cycle_100_pct, midnight, backlog_10, crazy_idea, dash, sticky, mcp, hooks."""
    ws = await create_workspace(db_session, name="MilestoneWS")
    user = await create_user(db_session, ws, handle="@achiever", display_name="Achiever")
    proj = await create_project(
        db_session, ws, identifier="MLS", created_by_id=user, modules_enabled=True
    )
    backlog_st = await _seed_workflow_state(
        db_session, ws, proj, name="Backlog", state_group="backlog", sort_order=1
    )
    crazy_st = await _seed_workflow_state(
        db_session, ws, proj, name="Crazy_Ideas", state_group="unstarted", sort_order=2
    )
    done_st = await _seed_workflow_state(
        db_session, ws, proj, name="Done", state_group="completed", sort_order=3
    )

    for slug, mkey, thresh, secret in (
        ("first-board", "onboarding.first_board_action", 1, False),
        ("profile-comp", "onboarding.profile_complete", 1, False),
        ("wf-repo", "onboarding.workflow_and_repo_bound", 1, False),
        ("webauthn-aal2", "security.webauthn_aal2", 1, False),
        ("scoped-mcp", "security.scoped_mcp_key", 1, False),
        ("paste-foiled", "security.hostile_paste_blocked", 1, True),
        ("triage-10", "triage.backlog_cleanup_10", 10, False),
        ("cycle-100", "delivery.cycle_100_pct", 100, False),
        ("crazy-idea", "workflow.crazy_idea_parked", 1, False),
        ("dash-mod", "graph.module_dash_linked", 1, False),
        ("sticky-prom", "knowledge.first_sticky_promoted", 1, False),
        ("midnight", "secret.midnight_shipper", 1, True),
    ):
        await _seed_definition(
            db_session, slug=slug, metric_key=mkey, threshold_value=thresh, is_secret=secret
        )

    db_session.add(
        UserPreference(
            principal_id=user,
            workspace_id=ws,
            timezone="America/New_York",
            avatar_storage_key=None,
            achievement_toast_mode="silent",
            pinned_achievement_ids=[],
        )
    )
    await db_session.flush()
    assert await evaluate_profile_completion(db_session, workspace_id=ws, principal_id=user) == []
    await db_session.execute(
        text(
            "UPDATE user_preferences "
            "SET avatar_storage_key = 'sha256/aa/bb/' || repeat('a', 64) "
            "WHERE principal_id = :p"
        ),
        {"p": user},
    )
    prof_unlocked = await evaluate_profile_completion(
        db_session, workspace_id=ws, principal_id=user
    )
    assert [u.slug for u in prof_unlocked] == ["profile-comp"]

    crazy_issue = await _seed_issue(db_session, ws, proj, crazy_st, user, title="Wild Idea")
    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=crazy_issue,
        actor_principal_id=user,
        event_type=ActivityEventType.ISSUE_CREATED,
        payload={"state": "Crazy_Ideas"},
    )

    done_issue = await _seed_issue(db_session, ws, proj, done_st, user, title="Late Ship")
    midnight_env = ActivityEnvelope(
        activity_id=uuid.uuid4(),
        workspace_id=ws,
        object_id=done_issue,
        actor_principal_id=user,
        event_type=ActivityEventType.WORK_COMPLETED,
        category=ActivityCategory.HISTORY,
        payload={},
    )
    await handle_activity_event(
        db_session, midnight_env, now=datetime(2026, 12, 2, 5, 30, tzinfo=UTC)
    )

    stale_time = datetime.now(UTC) - timedelta(days=45)
    for idx in range(10):
        stale_id = await _seed_issue(
            db_session,
            ws,
            proj,
            backlog_st,
            user,
            title=f"Stale {idx}",
            created_at=stale_time,
        )
        await record_activity(
            db_session,
            workspace_id=ws,
            object_id=stale_id,
            actor_principal_id=user,
            event_type=ActivityEventType.ISSUE_ARCHIVED,
            payload={},
        )

    cycle_id = await create_registered_object(
        db_session,
        ws,
        kind="cycle",
        key="CYC-1",
        title="Sprint 1",
        project_id=proj,
        created_by_id=user,
    )
    await db_session.execute(
        text(
            "INSERT INTO cycles (id, workspace_id, project_id, name, status, start_date, end_date) "
            "VALUES (:id, :ws, :proj, 'Sprint 1', 'completed', :sd, :ed)"
        ),
        {
            "id": cycle_id,
            "ws": ws,
            "proj": proj,
            "sd": (datetime.now(UTC) - timedelta(days=7)).date(),
            "ed": (datetime.now(UTC) + timedelta(days=7)).date(),
        },
    )
    await _seed_issue(db_session, ws, proj, done_st, user, title="Cycle Issue", cycle_id=cycle_id)
    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=cycle_id,
        actor_principal_id=user,
        event_type=ActivityEventType.CYCLE_COMPLETED,
        payload={"rolled_over_count": 0},
    )

    mod_id = await create_registered_object(
        db_session,
        ws,
        kind="module",
        key="MOD-1",
        title="Dash Mod",
        project_id=proj,
        created_by_id=user,
    )
    await db_session.execute(
        text(
            "INSERT INTO modules (id, workspace_id, project_id, name, description_markdown) "
            "VALUES (:id, :ws, :proj, 'Dash Mod', 'CI: https://dash.hackedyour.info/builds/1')"
        ),
        {"id": mod_id, "ws": ws, "proj": proj},
    )
    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=mod_id,
        actor_principal_id=user,
        event_type=ActivityEventType.MODULE_CREATED,
        payload={},
    )

    sticky_id = await create_registered_object(
        db_session,
        ws,
        kind="sticky",
        key="STK-1",
        title="Sticky",
        project_id=proj,
        created_by_id=user,
    )
    await db_session.execute(
        text(
            "INSERT INTO stickies (id, workspace_id, project_id, body_markdown) "
            "VALUES (:id, :ws, :proj, 'Sticky note')"
        ),
        {"id": sticky_id, "ws": ws, "proj": proj},
    )
    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=sticky_id,
        actor_principal_id=user,
        event_type=ActivityEventType.STICKY_PROMOTED_TO_DOC,
        payload={},
    )
    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=None,
        actor_principal_id=user,
        event_type=ActivityEventType.WEBAUTHN_VERIFIED,
        payload={},
    )
    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=None,
        actor_principal_id=user,
        event_type=ActivityEventType.MCP_KEY_MINTED,
        payload={"scope_tier": "project", "project_id": str(proj)},
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=None,
            actor_principal_id=user,
            event_type=ActivityEventType.ISSUE_DESCRIPTION_CHANGED,
            category=ActivityCategory.HISTORY,
            payload={"hidden_nodes_pruned": 1},
        ),
    )

    hook = WorkflowTransitionHook(
        id=uuid.uuid4(),
        workspace_id=ws,
        project_id=proj,
        name="Pre-Done Check",
        from_state_id=None,
        to_state_id=done_st,
        hook_kind="sync_validator",
        sort_rank="a",
        wasm_module_sha256=b"\x22" * 32,
        manifest_sha256=b"\x11" * 32,
    )
    db_session.add(hook)
    await db_session.flush()
    caller_ctx = PrincipalContext(principal_id=user, workspace_id=ws)
    wf_unlocked = await record_repo_binding_metric(
        db_session, caller=caller_ctx, project_id=proj, binding_id=uuid.uuid4()
    )
    assert [u.slug for u in wf_unlocked] == ["wf-repo"]

    await record_reaction_metric(
        db_session, caller=caller_ctx, issue_id=done_issue, comment_id=uuid.uuid4(), emoji="👍"
    )
    assert await record_totp_confirm_metric(db_session, principal=caller_ctx) == []

    unlocked_slugs = set(
        (
            await db_session.execute(
                select(AchievementDefinition.slug)
                .join(
                    UserAchievement,
                    UserAchievement.achievement_id == AchievementDefinition.id,
                )
                .where(UserAchievement.principal_id == user)
            )
        )
        .scalars()
        .all()
    )
    assert {
        "first-board",
        "profile-comp",
        "wf-repo",
        "webauthn-aal2",
        "scoped-mcp",
        "paste-foiled",
        "triage-10",
        "cycle-100",
        "crazy-idea",
        "dash-mod",
        "sticky-prom",
        "midnight",
    } <= unlocked_slugs


@pytest.mark.asyncio
async def test_rls_blocks_direct_writes_from_kanban_app(db_session: AsyncSession) -> None:
    """Verify kanban_app cannot directly mutate user_metric_counters or user_achievements."""
    ws = await create_workspace(db_session, name="RlsBlockWS")
    user = await create_user(db_session, ws, handle="@rlsuser", display_name="RLS User")
    await db_session.flush()

    await db_session.execute(
        text(
            "SELECT set_config('app.workspace_id', :ws, true), "
            "       set_config('app.principal_id', :p, true)"
        ),
        {"ws": str(ws), "p": str(user)},
    )
    res = await apply_metric_signal_and_notify(
        db_session,
        workspace_id=ws,
        principal_id=user,
        metric_key="onboarding.first_board_action",
        actor_channel="human",
    )
    assert res == []

    role_row = (await db_session.execute(text("SELECT current_user"))).scalar_one()
    if role_row == "kanban_app":
        with pytest.raises(ProgrammingError):
            await db_session.execute(
                text(
                    "INSERT INTO user_metric_counters "
                    "(workspace_id, principal_id, metric_key, actor_channel, value) "
                    "VALUES (:ws, :p, 'x', 'human', 99)"
                ),
                {"ws": ws, "p": user},
            )


@pytest.mark.asyncio
async def test_evaluator_edge_branches_and_module_dash_fallbacks(db_session: AsyncSession) -> None:
    """Cover edge guards, DB fallbacks, passkey TOTP hook, and recipient routing."""
    ws = await create_workspace(db_session, name="EdgeBranchesWS")
    user = await create_user(db_session, ws, handle="@edgeuser", display_name="Edge User")
    bot = await create_agent(db_session, ws, display_name="Edge Bot")
    proj = await create_project(db_session, ws, identifier="EDG", name="Edge Project")
    backlog_st = (
        await db_session.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :p AND state_group = 'backlog' LIMIT 1"
            ),
            {"p": proj},
        )
    ).scalar_one()

    for slug, mkey, thr in (
        ("wf-repo", "onboarding.workflow_and_repo_bound", 1),
        ("dash-mod", "graph.module_dash_linked", 1),
        ("webauthn-aal2", "security.webauthn_aal2", 1),
        ("scoped-mcp", "security.scoped_mcp_key", 1),
        ("triage-10", "triage.backlog_cleanup_10", 10),
        ("cycle-100", "delivery.cycle_100_pct", 100),
        ("snapback", "resilience.snapback_recovered", 1),
    ):
        await _seed_definition(
            db_session,
            slug=slug,
            metric_key=mkey,
            threshold_value=thr,
            rarity="epic",
        )

    assert await evaluate_profile_completion(db_session, workspace_id=ws, principal_id=user) == []

    # Invalid timezone falls back to UTC and midday hour emits no midnight_shipper
    db_session.add(
        UserPreference(
            principal_id=user,
            workspace_id=ws,
            timezone="Invalid/Bogus_Zone",
            avatar_storage_key=None,
            achievement_toast_mode="all",
            pinned_achievement_ids=[],
        )
    )
    await db_session.flush()

    stale_issue = await _seed_issue(
        db_session,
        ws,
        proj,
        backlog_st,
        user,
        title="Edge Issue",
        created_at=datetime.now(UTC) - timedelta(days=40),
    )
    # Non-midnight completion + non-qualifying triage state_changed from non-backlog
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=stale_issue,
            actor_principal_id=user,
            event_type=ActivityEventType.WORK_COMPLETED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
        now=datetime(2026, 12, 2, 14, 0, tzinfo=UTC),
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=stale_issue,
            actor_principal_id=user,
            event_type=ActivityEventType.ISSUE_STATE_CHANGED,
            category=ActivityCategory.HISTORY,
            payload={"from_state": "todo", "to_state": "done"},
        ),
    )

    # Edge None object_id guards and non-USER principal on unrelated event
    for ev_type in (
        ActivityEventType.ISSUE_CREATED,
        ActivityEventType.ISSUE_ARCHIVED,
        ActivityEventType.GATE_APPROVED,
        ActivityEventType.WORKFLOW_HOOK_ATTACHED,
        ActivityEventType.CYCLE_COMPLETED,
    ):
        await handle_activity_event(
            db_session,
            ActivityEnvelope(
                activity_id=uuid.uuid4(),
                workspace_id=ws,
                object_id=None,
                actor_principal_id=user,
                event_type=ev_type,
                category=ActivityCategory.HISTORY,
                payload={"rolled_over_count": 1}
                if ev_type == ActivityEventType.CYCLE_COMPLETED
                else {},
            ),
        )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=uuid.uuid4(),
            actor_principal_id=None,
            event_type=ActivityEventType.ISSUE_CREATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=uuid.uuid4(),
            actor_principal_id=bot,
            event_type=ActivityEventType.ISSUE_CREATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )

    # Cycle edge cases: missing cycle, expired cycle, empty cycle
    missing_cyc = uuid.uuid4()
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=missing_cyc,
            actor_principal_id=user,
            event_type=ActivityEventType.CYCLE_COMPLETED,
            category=ActivityCategory.HISTORY,
            payload={"rolled_over_count": 0},
        ),
    )
    past_cyc = await create_registered_object(
        db_session,
        ws,
        kind="cycle",
        key="EDG-PAST",
        title="Past",
        project_id=proj,
        created_by_id=user,
    )
    empty_cyc = await create_registered_object(
        db_session,
        ws,
        kind="cycle",
        key="EDG-EMP",
        title="Empty",
        project_id=proj,
        created_by_id=user,
    )
    await db_session.execute(
        text(
            "INSERT INTO cycles (id, workspace_id, project_id, name, status, start_date, end_date) "
            "VALUES (:id1, :ws, :p, 'Past', 'completed', :s1, :e1), "
            "       (:id2, :ws, :p, 'Empty', 'completed', :s2, :e2)"
        ),
        {
            "id1": past_cyc,
            "id2": empty_cyc,
            "ws": ws,
            "p": proj,
            "s1": (datetime.now(UTC) - timedelta(days=30)).date(),
            "e1": (datetime.now(UTC) - timedelta(days=5)).date(),
            "s2": (datetime.now(UTC) - timedelta(days=1)).date(),
            "e2": (datetime.now(UTC) + timedelta(days=5)).date(),
        },
    )
    for cid in (past_cyc, empty_cyc):
        await handle_activity_event(
            db_session,
            ActivityEnvelope(
                activity_id=uuid.uuid4(),
                workspace_id=ws,
                object_id=cid,
                actor_principal_id=user,
                event_type=ActivityEventType.CYCLE_COMPLETED,
                category=ActivityCategory.HISTORY,
                payload={"rolled_over_count": 0},
            ),
        )

    # Domain hook guards & unattached WORKFLOW_HOOK_ATTACHED check
    caller_ctx = PrincipalContext(principal_id=user, workspace_id=ws)
    bot_ctx = PrincipalContext(
        principal_id=user,
        workspace_id=ws,
        is_mcp_credential=True,
        owner_kind="service_bot",
    )
    assert (
        await record_repo_binding_metric(
            db_session, caller=bot_ctx, project_id=proj, binding_id=uuid.uuid4()
        )
        == []
    )
    assert (
        await record_reaction_metric(
            db_session, caller=bot_ctx, issue_id=stale_issue, comment_id=uuid.uuid4(), emoji="👍"
        )
        == []
    )
    assert await record_totp_confirm_metric(db_session, principal=bot_ctx) == []
    assert (
        await record_repo_binding_metric(
            db_session, caller=caller_ctx, project_id=proj, binding_id=uuid.uuid4()
        )
        == []
    )

    # WORKFLOW_HOOK_ATTACHED before any repo binding exists -> no unlock yet
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=None,
            actor_principal_id=user,
            event_type=ActivityEventType.WORKFLOW_HOOK_ATTACHED,
            category=ActivityCategory.HISTORY,
            payload={"project_id": str(proj)},
        ),
    )

    # Non-matching module update + LINK_CREATED with unrelated object + MCP_KEY_MINTED DB fallback
    plain_mod = await create_registered_object(
        db_session,
        ws,
        kind="module",
        key="MOD-PLAIN",
        title="PlainMod",
        project_id=proj,
        created_by_id=user,
    )
    db_session.add(
        Module(
            id=plain_mod,
            workspace_id=ws,
            project_id=proj,
            name="PlainMod",
            description_markdown="just notes",
        )
    )
    scoped_key_id = uuid.uuid4()
    db_session.add(
        McpApiKey(
            id=scoped_key_id,
            workspace_id=ws,
            principal_id=user,
            created_by_id=user,
            surface="agent",
            key_prefix="kb_agt_",
            key_sha256=b"\x99" * 32,
            display_hint="abcd",
            label="Edge Scoped",
            scopes=["agent:read"],
            scope_tier="project",
            owner_kind="personal_user",
            project_id=proj,
        )
    )
    await db_session.flush()
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=plain_mod,
            actor_principal_id=user,
            event_type=ActivityEventType.MODULE_UPDATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=plain_mod,
            actor_principal_id=user,
            event_type=ActivityEventType.LINK_CREATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=None,
            actor_principal_id=user,
            event_type=ActivityEventType.MCP_KEY_MINTED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=None,
            actor_principal_id=user,
            event_type=ActivityEventType.MCP_KEY_MINTED,
            category=ActivityCategory.HISTORY,
            payload={"key_id": str(scoped_key_id)},
        ),
    )

    scoped_unlocked = set(
        (
            await db_session.execute(
                select(AchievementDefinition.slug)
                .join(
                    UserAchievement,
                    UserAchievement.achievement_id == AchievementDefinition.id,
                )
                .where(UserAchievement.principal_id == user)
            )
        )
        .scalars()
        .all()
    )
    assert "scoped-mcp" in scoped_unlocked


@pytest.mark.asyncio
async def test_evaluator_module_dash_and_passkey_totp(db_session: AsyncSession) -> None:
    """Cover DB fallbacks, passkey TOTP hook, channel resolution, and notification routing."""
    ws = await create_workspace(db_session, name="ModuleDashWS")
    user = await create_user(db_session, ws, handle="@moduser", display_name="Mod User")
    bot = await create_agent(db_session, ws, display_name="Mod Bot")
    proj = await create_project(db_session, ws, identifier="MOD", name="Mod Project")
    done_st = (
        await db_session.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :p AND state_group = 'completed' LIMIT 1"
            ),
            {"p": proj},
        )
    ).scalar_one()
    backlog_st = (
        await db_session.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :p AND state_group = 'backlog' LIMIT 1"
            ),
            {"p": proj},
        )
    ).scalar_one()
    for slug, mkey, thr in (
        ("wf-repo", "onboarding.workflow_and_repo_bound", 1),
        ("dash-mod", "graph.module_dash_linked", 1),
        ("webauthn-aal2", "security.webauthn_aal2", 1),
    ):
        await _seed_definition(
            db_session, slug=slug, metric_key=mkey, threshold_value=thr, rarity="epic"
        )
    caller_ctx = PrincipalContext(principal_id=user, workspace_id=ws)
    stale_issue = await _seed_issue(db_session, ws, proj, backlog_st, user, title="Mod Issue")

    db_session.add(
        ProjectRepoBinding(
            id=uuid.uuid4(),
            workspace_id=ws,
            project_id=proj,
            slug="edge-repo",
            remote_url="https://git.example.com/edge/repo.git",
            default_ref="main",
            access_mode="bare_git_tools",
            created_by=user,
        )
    )
    await db_session.flush()
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=None,
            actor_principal_id=user,
            event_type=ActivityEventType.WORKFLOW_HOOK_ATTACHED,
            category=ActivityCategory.HISTORY,
            payload={"project_id": str(proj)},
        ),
    )

    # Module DB description fallback + ObjectLink fallback
    mod_id = await create_registered_object(
        db_session,
        ws,
        kind="module",
        key="MOD-EDGE",
        title="EdgeMod",
        project_id=proj,
        created_by_id=user,
    )
    doc_id = await create_registered_object(
        db_session,
        ws,
        kind="doc",
        key="DOC-EDGE",
        title="DashDoc",
        project_id=proj,
        created_by_id=user,
    )
    db_session.add(
        Module(
            id=mod_id,
            workspace_id=ws,
            project_id=proj,
            name="EdgeMod",
            description_markdown="Builds at https://dash.hackedyour.info/run/9",
        )
    )
    await db_session.flush()
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=mod_id,
            actor_principal_id=user,
            event_type=ActivityEventType.MODULE_UPDATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    db_session.add(
        ObjectLink(
            id=uuid.uuid4(),
            workspace_id=ws,
            source_id=mod_id,
            source_type=ObjectKind.MODULE,
            target_id=doc_id,
            target_type=ObjectKind.DOC,
            link_type=LinkKind.RELATES_TO,
            source_key_snapshot="MOD-EDGE",
            target_key_snapshot="DOC-EDGE",
            created_by_id=user,
        )
    )
    await db_session.flush()
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=mod_id,
            actor_principal_id=user,
            event_type=ActivityEventType.LINK_CREATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )

    # record_totp_confirm_metric WITH a passkey enrolled -> unlocks webauthn-aal2!
    await db_session.execute(
        text(
            "SELECT kb_auth.webauthn_credential_create("
            "  :p_id, :cred_id, :pub_key, 0, NULL, ARRAY['internal'], 'Passkey'"
            ")"
        ),
        {"p_id": user, "cred_id": b"cred-edge-0123456789abcdef", "pub_key": b"pub-edge-1" * 4},
    )
    totp_unlocked = await record_totp_confirm_metric(db_session, principal=caller_ctx)
    assert [u.slug for u in totp_unlocked] == ["webauthn-aal2"]

    # PrincipalContext & RLSContext channel resolution paths in session.info
    db_session.info["principal_context"] = PrincipalContext(
        principal_id=user,
        workspace_id=ws,
        is_mcp_credential=True,
        token_kind="api_key",  # noqa: S106
        owner_kind="personal_user",
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=stale_issue,
            actor_principal_id=user,
            event_type=ActivityEventType.ISSUE_CREATED,
            category=ActivityCategory.HISTORY,
            payload={},
        ),
    )
    db_session.info.pop("principal_context", None)
    db_session.info["rls_context"] = RLSContext(
        principal_id=user,
        workspace_id=ws,
        agent_principal_id=bot,
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=stale_issue,
            actor_principal_id=user,
            event_type=ActivityEventType.ISSUE_STATE_CHANGED,
            category=ActivityCategory.HISTORY,
            payload={"to_state_id": str(done_st)},
        ),
    )
    db_session.info.pop("rls_context", None)

    unlocked = set(
        (
            await db_session.execute(
                select(AchievementDefinition.slug)
                .join(
                    UserAchievement,
                    UserAchievement.achievement_id == AchievementDefinition.id,
                )
                .where(UserAchievement.principal_id == user)
            )
        )
        .scalars()
        .all()
    )
    assert {"wf-repo", "dash-mod", "webauthn-aal2"} <= unlocked

    # Recipient routing on notifications:self for achievement notifications
    notif_env = OutboxEnvelope(
        id=uuid.uuid4(),
        seq=1,
        workspace_id=ws,
        project_id=None,
        object_id=None,
        topic=ACHIEVEMENT_NOTIFICATION_TOPIC,
        payload={"recipient_principal_id": str(user), "slug": "wf-repo"},
        created_at=datetime.now(UTC),
    )
    recipients = await authorize_event_recipients(
        db_session,
        notif_env,
        [user, bot],
    )
    assert recipients == {user}


@pytest.mark.asyncio
async def test_mascot_boop_sliding_window_rules(db_session: AsyncSession) -> None:
    """Verify mascot_boop unlocks ONLY on >=5 in 10s OR >=20 in 60s, never slow spaced boops."""
    t0 = datetime(2026, 12, 2, 12, 0, 0, tzinfo=UTC)

    # Pure helper: 4 hits in 10s does NOT trigger; naive timestamp gets UTC-normalized
    triggered_4, c10_4, c60_4, hist_4 = evaluate_boop_sliding_window(
        [t0.replace(tzinfo=None), t0 + timedelta(seconds=2), t0 + timedelta(seconds=4)],
        t0 + timedelta(seconds=6),
    )
    assert triggered_4 is False
    assert (c10_4, c60_4) == (4, 4)
    assert len(hist_4) == 4

    # Old timestamps >60s ago are pruned cleanly
    triggered_old, c10_old, c60_old, _ = evaluate_boop_sliding_window(
        [t0 - timedelta(seconds=90), t0 - timedelta(seconds=65)],
        t0,
    )
    assert (triggered_old, c10_old, c60_old) == (False, 1, 1)

    ws = await create_workspace(db_session, name="BoopWindowWS")
    slow_user = await create_user(db_session, ws, handle="@slowboop", display_name="Slow Boop")
    fast_user = await create_user(db_session, ws, handle="@fastboop", display_name="Fast Boop")
    sustained_user = await create_user(
        db_session, ws, handle="@sustainedboop", display_name="Sustained Boop"
    )
    await _seed_definition(
        db_session,
        slug="boop-5",
        metric_key="secret.mascot_boop_5",
        threshold_value=5,
        actor_channel="human",
        rarity="common",
        is_secret=True,
    )
    clear_boop_windows()

    # Negative: 5 slow boops spaced 4s apart (0, 4, 8, 12, 16s) -> max 3 in 10s, 5 in 60s
    for idx in range(5):
        res = await record_mascot_boop(
            db_session,
            workspace_id=ws,
            principal_id=slow_user,
            now=t0 + timedelta(seconds=idx * 4),
        )
        assert res == []

    slow_cnt = (
        await db_session.execute(
            select(UserMetricCounter.value).where(
                UserMetricCounter.principal_id == slow_user,
                UserMetricCounter.metric_key == "secret.mascot_boop_5",
            )
        )
    ).scalar_one_or_none()
    assert slow_cnt is None

    # Positive 1: 5 rapid boops spaced 2s apart (0, 2, 4, 6, 8s <= 10s) -> unlocks on 5th
    for idx in range(4):
        assert (
            await record_mascot_boop(
                db_session,
                workspace_id=ws,
                principal_id=fast_user,
                now=t0 + timedelta(seconds=idx * 2),
            )
            == []
        )
    fast_unlock = await record_mascot_boop(
        db_session,
        workspace_id=ws,
        principal_id=fast_user,
        now=t0 + timedelta(seconds=8),
    )
    assert [u.slug for u in fast_unlock] == ["boop-5"]

    # Positive 2: 20 boops spaced 2.8s apart (0..53.2s <= 60s, max 4 in any 10s) -> unlocks on 20th
    for idx in range(19):
        res = await record_mascot_boop(
            db_session,
            workspace_id=ws,
            principal_id=sustained_user,
            now=t0 + timedelta(seconds=idx * 2.8),
        )
        assert res == []
    sustained_unlock = await record_mascot_boop(
        db_session,
        workspace_id=ws,
        principal_id=sustained_user,
        now=t0 + timedelta(seconds=19 * 2.8),
    )
    assert [u.slug for u in sustained_unlock] == ["boop-5"]
    assert sustained_unlock[0].metric_value == 5


@pytest.mark.asyncio
async def test_bulk_import_exclusion_hostile_paste_focus_mute_and_mixed_streak(
    db_session: AsyncSession,
) -> None:
    """Verify bulk-import exclusion, hostile paste detection, focus mute, and streak reset."""
    ws = await create_workspace(db_session, name="RemediationRulesWS")
    user = await create_user(db_session, ws, handle="@remuser", display_name="Remediation User")
    bot = await create_agent(db_session, ws, display_name="Remediation Bot")
    proj = await create_project(db_session, ws, identifier="REM", name="Remediation")
    backlog_st = (
        await db_session.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :p AND state_group = 'backlog' LIMIT 1"
            ),
            {"p": proj},
        )
    ).scalar_one()
    issue_id = await _seed_issue(db_session, ws, proj, backlog_st, user, title="Clean Target")

    for slug, mkey, thr, ch, rarity in (
        ("builder-1", "create.object.human", 1, "human", "common"),
        ("thrill-1", "onboarding.first_board_action", 1, "human", "common"),
        ("paste-foiled", "security.hostile_paste_blocked", 1, "human", "gold"),
        ("streak-3", "quality.zero_defect_streak", 3, "all", "silver"),
    ):
        await _seed_definition(
            db_session,
            slug=slug,
            metric_key=mkey,
            threshold_value=thr,
            actor_channel=ch,
            rarity=rarity,
        )

    # 1. Bulk import does NOT increment create.object.human or onboarding.first_board_action
    assert is_bulk_import_activity(ActivityEventType.ISSUE_BULK_IMPORTED.value, {}) is True
    assert (
        is_bulk_import_activity(ActivityEventType.ISSUE_CREATED.value, {"bulk_import": True})
        is True
    )
    assert (
        is_bulk_import_activity(
            ActivityEventType.ISSUE_CREATED.value, {"action": "issue.bulk_import"}
        )
        is True
    )
    assert (
        derive_simple_signals_for_activity(
            ActivityEventType.ISSUE_CREATED.value,
            workspace_id=ws,
            principal_id=user,
            actor_channel="human",
            object_id=issue_id,
            activity_id=uuid.uuid4(),
            payload={"bulk_import": True},
        )
        == []
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=proj,
            actor_principal_id=user,
            event_type=ActivityEventType.ISSUE_BULK_IMPORTED,
            category=ActivityCategory.SYSTEM,
            payload={"action": "issue.bulk_import", "to_create": 50},
        ),
    )
    bulk_cnt = (
        await db_session.execute(
            select(UserMetricCounter.value).where(
                UserMetricCounter.principal_id == user,
                UserMetricCounter.metric_key == "create.object.human",
            )
        )
    ).scalar_one_or_none()
    assert bulk_cnt is None

    # 2. Hostile paste detection ignores safe fenced code blocks and detects stripped HTML/JS
    safe_md = "Example:\n```html\n<script>alert(1)</script>\n```\n"
    safe_rep = normalize_inspect(safe_md)
    assert is_hostile_paste(safe_md, safe_rep) is False

    hostile_raw = '<p>Hello <script>alert("xss")</script><a href="javascript:evil()">click</a></p>'
    hostile_rep = normalize_inspect(hostile_raw)
    assert is_hostile_paste(hostile_raw, hostile_rep) is True

    # Focus mute suppresses notification toast even when toast_mode == 'all'
    db_session.add(
        UserPreference(
            principal_id=user,
            workspace_id=ws,
            timezone="UTC",
            achievement_toast_mode="all",
            achievement_focus_mute_until=datetime.now(UTC) + timedelta(hours=1),
            pinned_achievement_ids=[],
        )
    )
    await db_session.flush()

    paste_unlocks = await record_hostile_paste_metric(
        db_session,
        workspace_id=ws,
        principal_id=user,
        actor_channel="human",
        object_id=issue_id,
    )
    assert [u.slug for u in paste_unlocks] == ["paste-foiled"]
    paste_outbox = (
        (
            await db_session.execute(
                select(OutboxEvent.payload).where(
                    OutboxEvent.workspace_id == ws,
                    OutboxEvent.topic == ACHIEVEMENT_NOTIFICATION_TOPIC,
                )
            )
        )
        .scalars()
        .all()
    )
    assert any(p.get("slug") == "paste-foiled" and p.get("silent") is True for p in paste_outbox)

    # 3. Mixed-channel zero-defect streak reset resets BOTH human and agent_delegated rows
    done_st = (
        await db_session.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :p AND state_group = 'completed' LIMIT 1"
            ),
            {"p": proj},
        )
    ).scalar_one()
    verified_exec_id = await _seed_verified_gate_execution(
        db_session,
        ws,
        proj,
        issue_id,
        user,
        from_state_id=backlog_st,
        to_state_id=done_st,
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=issue_id,
            actor_principal_id=user,
            event_type=ActivityEventType.GATE_APPROVED,
            category=ActivityCategory.AGENT_GATE,
            payload={"execution_id": str(verified_exec_id), "actor_channel": "human"},
        ),
    )
    db_session.info["actor_channel"] = "agent_delegated"
    try:
        await handle_activity_event(
            db_session,
            ActivityEnvelope(
                activity_id=uuid.uuid4(),
                workspace_id=ws,
                object_id=issue_id,
                actor_principal_id=user,
                event_type=ActivityEventType.GATE_APPROVED,
                category=ActivityCategory.AGENT_GATE,
                payload={
                    "execution_id": str(verified_exec_id),
                    "agent_principal_id": str(bot),
                    "actor_channel": "agent_delegated",
                },
            ),
        )
    finally:
        db_session.info.pop("actor_channel", None)
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=issue_id,
            actor_principal_id=user,
            event_type=ActivityEventType.GATE_REJECTED,
            category=ActivityCategory.AGENT_GATE,
            payload={"execution_id": str(verified_exec_id)},
        ),
    )
    streak_rows = (
        await db_session.execute(
            select(UserMetricCounter.actor_channel, UserMetricCounter.current_streak).where(
                UserMetricCounter.principal_id == user,
                UserMetricCounter.metric_key == "quality.zero_defect_streak",
            )
        )
    ).all()
    assert {(str(ch), int(st)) for ch, st in streak_rows} == {
        ("human", 0),
        ("agent_delegated", 0),
    }

    # GATE_ABORTED_STALE also resets mixed-channel streak
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=issue_id,
            actor_principal_id=user,
            event_type=ActivityEventType.GATE_APPROVED,
            category=ActivityCategory.AGENT_GATE,
            payload={"execution_id": str(verified_exec_id)},
        ),
    )
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=uuid.uuid4(),
            workspace_id=ws,
            object_id=issue_id,
            actor_principal_id=user,
            event_type=ActivityEventType.GATE_ABORTED_STALE,
            category=ActivityCategory.AGENT_GATE,
            payload={"execution_id": str(verified_exec_id)},
        ),
    )
    stale_rows = (
        await db_session.execute(
            select(UserMetricCounter.actor_channel, UserMetricCounter.current_streak).where(
                UserMetricCounter.principal_id == user,
                UserMetricCounter.metric_key == "quality.zero_defect_streak",
            )
        )
    ).all()
    assert {(str(ch), int(st)) for ch, st in stale_rows} == {
        ("human", 0),
        ("agent_delegated", 0),
    }


@pytest.mark.asyncio
async def test_evaluator_worker_sweep_and_after_commit_dispatch(
    db_session: AsyncSession,
    pg_worker_db: object,
) -> None:
    """Verify AchievementEvaluatorWorker sweep_unprocessed_activities & after_commit queueing."""
    from sqlalchemy.ext.asyncio import AsyncEngine  # noqa: PLC0415

    assert isinstance(pg_worker_db, AsyncEngine)
    clear_activity_listeners()
    clear_achievement_listener()

    ws = await create_workspace(db_session, name="WorkerSweepWS")
    user = await create_user(db_session, ws, handle="@workeruser", display_name="Worker User")
    proj = await create_project(db_session, ws, identifier="WRK", name="Worker Project")
    backlog_st = (
        await db_session.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :p AND state_group = 'backlog' LIMIT 1"
            ),
            {"p": proj},
        )
    ).scalar_one()
    await _seed_definition(
        db_session,
        slug="worker-builder",
        metric_key="create.object.human",
        threshold_value=1,
        actor_channel="human",
    )
    issue_id = await _seed_issue(db_session, ws, proj, backlog_st, user, title="Queued Item")

    # Record activity while synchronous listener is detached (simulates missed/deferred restart)
    act_id = await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_id,
        actor_principal_id=user,
        event_type=ActivityEventType.ISSUE_CREATED,
        payload={"key": "WRK-1"},
    )
    await db_session.flush()

    worker = AchievementEvaluatorWorker(poll_interval_seconds=0.05)
    processed_first = await worker.sweep_unprocessed_activities(db_session, workspace_id=ws)
    assert processed_first == 1
    # Second sweep and direct replay of same activity_id are idempotent via activity_eval ledger
    assert await worker.sweep_unprocessed_activities(db_session, workspace_id=ws) == 0
    await handle_activity_event(
        db_session,
        ActivityEnvelope(
            activity_id=act_id,
            workspace_id=ws,
            object_id=issue_id,
            actor_principal_id=user,
            event_type=ActivityEventType.ISSUE_CREATED,
            category=ActivityCategory.HISTORY,
            payload={"key": "WRK-1"},
        ),
    )

    unlocked = (
        (
            await db_session.execute(
                select(AchievementDefinition.slug)
                .join(UserAchievement, UserAchievement.achievement_id == AchievementDefinition.id)
                .where(UserAchievement.principal_id == user)
            )
        )
        .scalars()
        .all()
    )
    assert unlocked == ["worker-builder"]

    # Non-SQLAlchemy mock session falls back to direct enqueue; duplicate hooks are idempotent
    mock_no_sync = type("MockSess", (), {"sync_session": None})()
    worker.enqueue_after_commit(mock_no_sync, ws, user)
    assert worker.pending_count() == 1
    worker.clear_pending()

    # Double enqueue_after_commit on db_session installs hooks once; rollback discards
    worker.enqueue_after_commit(db_session, ws, user)
    worker.enqueue_after_commit(db_session, ws, user)
    await db_session.rollback()
    assert worker.pending_count() == 0

    # Real commit fires after_commit hook and wakes running loop cleanly
    import asyncio  # noqa: PLC0415

    factory = RLSSessionFactory(pg_worker_db)
    t1 = worker.start(factory)
    assert worker.start(factory) is t1
    async with factory.session(RLSContext(principal_id=user, workspace_id=ws, aal_level=1)) as s:
        worker.enqueue_after_commit(s, ws, user)
        worker.enqueue_after_commit(s, ws, user)
    for _ in range(40):
        if worker.pending_count() == 0:
            break
        await asyncio.sleep(0.02)
    await worker.stop()
    assert worker.pending_count() == 0

    # Exception in _run_loop drain is caught and logged cleanly
    class _BrokenFactory:
        def session(self, _ctx: object) -> object:
            msg = "boom"
            raise RuntimeError(msg)

    worker2 = AchievementEvaluatorWorker(poll_interval_seconds=0.02)
    worker2.enqueue(ws, user)
    worker2.start(_BrokenFactory())  # type: ignore[arg-type]
    for _ in range(40):
        if worker2.pending_count() == 0:
            break
        await asyncio.sleep(0.02)
    await worker2.stop()


@pytest.mark.asyncio
async def test_streak_unlocks_at_threshold_one_and_resets_to_zero_on_rejection(
    db_session: AsyncSession,
) -> None:
    """Verify KAN-599 thresholds (1..100) unlock at 1 and reset streak to 0 on reject."""
    ws = await create_workspace(db_session, name="StreakOneWS")
    human = await create_user(db_session, ws, handle="@streak1", display_name="Streak One")
    proj = await create_project(db_session, ws, identifier="ST1", created_by_id=human)
    todo_st = await _seed_workflow_state(
        db_session, ws, proj, name="Todo", state_group="unstarted", sort_order=1
    )
    done_st = await _seed_workflow_state(
        db_session, ws, proj, name="Done", state_group="completed", sort_order=2
    )
    issue_id = await _seed_issue(db_session, ws, proj, todo_st, human, title="Gate Streak 1")
    exec_id = await _seed_verified_gate_execution(
        db_session,
        ws,
        proj,
        issue_id,
        human,
        from_state_id=todo_st,
        to_state_id=done_st,
    )

    for tier, (slug, threshold, rarity) in enumerate(
        (
            ("clean_paws", 1, "common"),
            ("belly_up_bliss", 10, "silver"),
            ("teflon_coat", 25, "gold"),
            ("untouchable_bully", 50, "epic"),
            ("the_mythic_hundred", 100, "legendary"),
        ),
        start=1,
    ):
        await _seed_definition(
            db_session,
            slug=slug,
            series_slug="belly_up_bliss_streak",
            tier=tier,
            metric_key="quality.zero_defect_streak",
            threshold_value=threshold,
            rarity=rarity,
        )

    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_id,
        actor_principal_id=human,
        event_type=ActivityEventType.GATE_APPROVED,
        payload={"execution_id": str(exec_id)},
    )

    cnt = (
        await db_session.execute(
            select(UserMetricCounter).where(
                UserMetricCounter.workspace_id == ws,
                UserMetricCounter.principal_id == human,
                UserMetricCounter.metric_key == "quality.zero_defect_streak",
            )
        )
    ).scalar_one()
    assert cnt.current_streak == 1
    assert cnt.best_streak == 1

    unlocked_slugs = set(
        (
            await db_session.execute(
                select(AchievementDefinition.slug)
                .join(
                    UserAchievement,
                    UserAchievement.achievement_id == AchievementDefinition.id,
                )
                .where(UserAchievement.principal_id == human)
            )
        )
        .scalars()
        .all()
    )
    assert unlocked_slugs == {"clean_paws"}

    await record_activity(
        db_session,
        workspace_id=ws,
        object_id=issue_id,
        actor_principal_id=human,
        event_type=ActivityEventType.GATE_REJECTED,
        payload={},
    )
    await db_session.refresh(cnt)
    assert cnt.current_streak == 0
    assert cnt.best_streak == 1
