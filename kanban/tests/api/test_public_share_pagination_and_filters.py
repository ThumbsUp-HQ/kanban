# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""API and service tests for paginated, filtered public share issues (KAN-882)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import select, text

from database.models import (
    Issue,
    IssueAssignee,
    IssueComment,
    ProjectPriority,
    WorkflowState,
)
from database.session import RLSSessionFactory
from kanban.api.problems import ProblemException
from kanban.services import public_share_service as svc
from kanban.tests.security.helpers import create_registered_object, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'kek-v1')"),
        {
            "p_id": user.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": user.id},
    )
    row = res.mappings().first()
    if row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": row["id"]},
        )
    await api_env.seed.commit()


def _assert_public_headers(resp: httpx.Response) -> None:
    assert resp.headers.get("referrer-policy") == "no-referrer"
    assert resp.headers.get("cache-control") == "no-store, max-age=0"
    assert resp.headers.get("x-robots-tag") == "noindex, nofollow, noarchive"


async def _seed_issue(  # noqa: PLR0913
    api_env: ApiEnv,
    *,
    project_id: uuid.UUID,
    created_by: uuid.UUID,
    seq: int,
    key: str,
    summary: str,
    state_id: uuid.UUID,
    priority_id: uuid.UUID,
    board_rank: str,
    description_markdown: str | None = None,
    updated_at: datetime | None = None,
    deleted: bool = False,
    archived: bool = False,
) -> uuid.UUID:
    alloc_seq = (
        await api_env.seed.execute(
            text("SELECT allocate_issue_sequence(:pid)"),
            {"pid": project_id},
        )
    ).scalar_one()
    assert alloc_seq == seq
    iss_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key=key,
        title=summary,
        project_id=project_id,
        created_by_id=created_by,
    )
    api_env.seed.add(
        Issue(
            id=iss_id,
            object_type="issue",
            workspace_id=api_env.workspace_id,
            project_id=project_id,
            sequence_id=seq,
            summary=summary,
            description_markdown=description_markdown,
            state_id=state_id,
            priority_id=priority_id,
            board_rank=board_rank,
            created_by_id=created_by,
        )
    )
    await api_env.seed.flush()
    if updated_at is not None:
        await api_env.seed.execute(
            text("UPDATE objects SET updated_at = :ts WHERE id = :oid"),
            {"ts": updated_at, "oid": iss_id},
        )
    if deleted:
        await api_env.seed.execute(
            text("UPDATE objects SET deleted_at = NOW() WHERE id = :oid"),
            {"oid": iss_id},
        )
    if archived:
        await api_env.seed.execute(
            text("UPDATE objects SET archived_at = NOW() WHERE id = :oid"),
            {"oid": iss_id},
        )
    return iss_id


@pytest.mark.asyncio
async def test_public_share_pagination_state_counts_actionable_and_per_lane(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify state_counts, total, actionable custom states, per_lane_limit, and paging."""
    ws_admin = await make_user("pg_ws_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)
    proj_id = await make_project("PGBD", created_by=ws_admin)

    states = list(
        (
            await api_env.seed.execute(
                select(WorkflowState)
                .where(WorkflowState.project_id == proj_id)
                .order_by(WorkflowState.sort_order.asc())
            )
        )
        .scalars()
        .all()
    )
    by_group = {st.state_group: st for st in states}
    st_backlog = by_group["backlog"]
    st_unstarted = by_group["unstarted"]
    st_started = by_group["started"]
    st_completed = by_group["completed"]
    st_cancelled = by_group["cancelled"]

    # Add a custom non-terminal state (Crazy_Ideas) and a 0-count state (Blocked_Empty)
    st_crazy = WorkflowState(
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        name="Crazy_Ideas",
        state_group="unstarted",
        color_hex="#7c3aed",
        sort_order=25,
    )
    st_empty = WorkflowState(
        workspace_id=api_env.workspace_id,
        project_id=proj_id,
        name="Blocked_Empty",
        state_group="started",
        color_hex="#64748b",
        sort_order=26,
    )
    api_env.seed.add_all([st_crazy, st_empty])
    await api_env.seed.flush()

    priorities = list(
        (
            await api_env.seed.execute(
                select(ProjectPriority)
                .where(ProjectPriority.project_id == proj_id)
                .order_by(ProjectPriority.sort_order.asc())
            )
        )
        .scalars()
        .all()
    )
    pr_default = priorities[0]

    seq = 1
    # 5 Backlog, 3 Crazy_Ideas, 4 Started, 6 Completed, 2 Cancelled -> 20 visible (12 active)
    for idx in range(5):
        await _seed_issue(
            api_env,
            project_id=proj_id,
            created_by=ws_admin.id,
            seq=seq,
            key=f"PGBD-{seq}",
            summary=f"Backlog card {idx}",
            state_id=st_backlog.id,
            priority_id=pr_default.id,
            board_rank=f"a{seq:04d}",
        )
        seq += 1
    for idx in range(3):
        await _seed_issue(
            api_env,
            project_id=proj_id,
            created_by=ws_admin.id,
            seq=seq,
            key=f"PGBD-{seq}",
            summary=f"Crazy idea {idx}",
            state_id=st_crazy.id,
            priority_id=pr_default.id,
            board_rank=f"b{seq:04d}",
        )
        seq += 1
    for idx in range(4):
        await _seed_issue(
            api_env,
            project_id=proj_id,
            created_by=ws_admin.id,
            seq=seq,
            key=f"PGBD-{seq}",
            summary=f"Active work {idx}",
            state_id=st_started.id,
            priority_id=pr_default.id,
            board_rank=f"c{seq:04d}",
        )
        seq += 1
    for idx in range(6):
        await _seed_issue(
            api_env,
            project_id=proj_id,
            created_by=ws_admin.id,
            seq=seq,
            key=f"PGBD-{seq}",
            summary=f"Completed item {idx}",
            state_id=st_completed.id,
            priority_id=pr_default.id,
            board_rank=f"d{seq:04d}",
        )
        seq += 1
    for idx in range(2):
        await _seed_issue(
            api_env,
            project_id=proj_id,
            created_by=ws_admin.id,
            seq=seq,
            key=f"PGBD-{seq}",
            summary=f"Cancelled item {idx}",
            state_id=st_cancelled.id,
            priority_id=pr_default.id,
            board_rank=f"e{seq:04d}",
        )
        seq += 1

    # Soft-deleted & archived issues must NEVER appear in items, total, or state_counts
    await _seed_issue(
        api_env,
        project_id=proj_id,
        created_by=ws_admin.id,
        seq=seq,
        key=f"PGBD-{seq}",
        summary="Soft deleted ghost",
        state_id=st_unstarted.id,
        priority_id=pr_default.id,
        board_rank="z0001",
        deleted=True,
    )
    seq += 1
    await _seed_issue(
        api_env,
        project_id=proj_id,
        created_by=ws_admin.id,
        seq=seq,
        key=f"PGBD-{seq}",
        summary="Archived ghost",
        state_id=st_unstarted.id,
        priority_id=pr_default.id,
        board_rank="z0002",
        archived=True,
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    r_create = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PGBD/public-shares",
        json={
            "name": "Board Pagination Share",
            "shared_views": ["board", "list", "table"],
            "default_view": "board",
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": True,
                "show_assignees": False,
                "show_comments": False,
                "show_reactions": False,
                "show_history": False,
                "show_attachments": False,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert r_create.status_code == 201
    token = str(r_create.json()["share_path"]).removeprefix("/share/")
    api_env.resolver.principal = None

    # 1. state_groups=actionable + per_lane_limit=2 preserves Crazy_Ideas & hides closed
    r_act = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues?state_groups=actionable&per_lane_limit=2&limit=500"
    )
    assert r_act.status_code == 200
    _assert_public_headers(r_act)
    data_act: dict[str, Any] = r_act.json()
    assert data_act["total"] == 12
    assert data_act["total_project"] == 20
    assert data_act["has_more"] is True
    assert data_act["next_offset"] is None
    assert data_act["filtered_state_counts"] == data_act["state_counts"]
    # Every project workflow state is seeded in state_counts including 0-count states
    assert data_act["state_counts"][str(st_backlog.id)] == 5
    assert data_act["state_counts"][str(st_crazy.id)] == 3
    assert data_act["state_counts"][str(st_started.id)] == 4
    assert data_act["state_counts"][str(st_completed.id)] == 6
    assert data_act["state_counts"][str(st_cancelled.id)] == 2
    assert data_act["state_counts"][str(st_empty.id)] == 0
    assert data_act["state_counts"][str(st_unstarted.id)] == 0

    returned_keys = [it["key"] for it in data_act["items"]]
    assert returned_keys == [
        "PGBD-1",
        "PGBD-2",
        "PGBD-6",
        "PGBD-7",
        "PGBD-9",
        "PGBD-10",
    ]
    assert all(
        it["state"]["state_group"] not in ("completed", "cancelled") for it in data_act["items"]
    )

    # 2. Per-column pagination: state_ids=<st_backlog>&offset=2&limit=2
    r_col = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues?state_ids={st_backlog.id}&offset=2&limit=2"
    )
    assert r_col.status_code == 200
    col_data = r_col.json()
    assert [it["key"] for it in col_data["items"]] == ["PGBD-3", "PGBD-4"]
    assert col_data["total"] == 5
    assert col_data["total_project"] == 20
    assert col_data["has_more"] is True
    assert col_data["next_offset"] == 4

    r_col_tail = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues?state_ids={st_backlog.id}&offset=4&limit=2"
    )
    assert r_col_tail.status_code == 200
    assert [it["key"] for it in r_col_tail.json()["items"]] == ["PGBD-5"]
    assert r_col_tail.json()["has_more"] is False
    assert r_col_tail.json()["next_offset"] is None

    # 3. Comma-separated state_groups=completed,cancelled & actionable,completed
    r_closed = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues?state_groups=completed,cancelled"
    )
    assert r_closed.status_code == 200
    assert r_closed.json()["total"] == 8
    assert len(r_closed.json()["items"]) == 8

    r_mix = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues?state_groups=actionable,cancelled"
    )
    assert r_mix.status_code == 200
    assert r_mix.json()["total"] == 14

    r_all_groups = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues?state_groups=actionable,completed,cancelled"
    )
    assert r_all_groups.status_code == 200
    assert r_all_groups.json()["total"] == 20

    # per_lane_limit + sort=priority joins ProjectPriority inside lane_rn window cleanly
    r_prio_lane = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues"
        "?state_groups=actionable&per_lane_limit=2&sort=priority"
    )
    assert r_prio_lane.status_code == 200
    assert r_prio_lane.json()["next_offset"] is None


@pytest.mark.asyncio
async def test_public_share_search_sort_redaction_oracle_and_validation_boundaries(  # noqa: PLR0915
    api_env: ApiEnv,
    pg_worker_db: AsyncEngine,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify q ILIKE escaping, redaction protection, sort modes, and 422 boundary enforcement."""
    ws_admin = await make_user("sr_ws_admin", workspace_role="WORKSPACE_ADMIN")
    secret_user = await make_user("sr_secret_assignee")
    await _enroll_totp(api_env, ws_admin)
    proj_id = await make_project("SRCH", created_by=ws_admin)

    st_todo = (
        await api_env.seed.execute(
            select(WorkflowState).where(
                WorkflowState.project_id == proj_id,
                WorkflowState.state_group == "unstarted",
            )
        )
    ).scalar_one()
    priorities = list(
        (
            await api_env.seed.execute(
                select(ProjectPriority)
                .where(ProjectPriority.project_id == proj_id)
                .order_by(ProjectPriority.sort_order.asc())
            )
        )
        .scalars()
        .all()
    )
    pr_by_slug = {p.slug: p for p in priorities}
    pr_urgent = pr_by_slug["urgent"]
    pr_low = pr_by_slug["low"]

    now = datetime.now(UTC)
    iss1 = await _seed_issue(
        api_env,
        project_id=proj_id,
        created_by=ws_admin.id,
        seq=1,
        key="SRCH-1",
        summary="100% literal_match\\escape",
        state_id=st_todo.id,
        priority_id=pr_low.id,
        board_rank="b0",
        description_markdown="HIDDEN_SECRET_DESCRIPTION_TOKEN",
        updated_at=now - timedelta(hours=2),
    )
    iss2 = await _seed_issue(
        api_env,
        project_id=proj_id,
        created_by=ws_admin.id,
        seq=2,
        key="SRCH-2",
        summary="Urgent public milestone",
        state_id=st_todo.id,
        priority_id=pr_urgent.id,
        board_rank="a0",
        description_markdown="Normal description",
        updated_at=now - timedelta(minutes=5),
    )
    api_env.seed.add(
        IssueComment(
            issue_id=iss2,
            workspace_id=api_env.workspace_id,
            author_id=ws_admin.id,
            body_markdown="HIDDEN_SECRET_COMMENT_TOKEN",
        )
    )
    api_env.seed.add(
        IssueAssignee(
            issue_id=iss2,
            workspace_id=api_env.workspace_id,
            principal_id=secret_user.id,
        )
    )
    api_env.seed.add(
        IssueAssignee(
            issue_id=iss2,
            workspace_id=api_env.workspace_id,
            free_text_assignee="HIDDEN_SECRET_ASSIGNEE_NAME",
        )
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    r_create = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/SRCH/public-shares",
        json={
            "name": "Search & Sort Share",
            "shared_views": ["list"],
            "default_view": "list",
            "metadata_policy": {
                "show_descriptions": False,
                "show_fields": True,
                "show_assignees": False,
                "show_comments": False,
                "show_reactions": False,
                "show_history": False,
                "show_attachments": False,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert r_create.status_code == 201
    token = str(r_create.json()["share_path"]).removeprefix("/share/")
    api_env.resolver.principal = None

    # 1. Search by key & literal ILIKE wildcard characters (%, _, \)
    r_pct = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues", params={"q": "100% literal_match\\"}
    )
    assert r_pct.status_code == 200
    assert [it["key"] for it in r_pct.json()["items"]] == ["SRCH-1"]

    # Control characters stripped cleanly while matching key
    r_ctrl = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues", params={"q": "\x00srch-2\x07"}
    )
    assert r_ctrl.status_code == 200
    assert [it["key"] for it in r_ctrl.json()["items"]] == ["SRCH-2"]
    assert r_ctrl.json()["filtered_state_counts"][str(st_todo.id)] == 1

    # Whitespace-only q returns all items
    r_ws = await api_env.client.get(f"/api/v1/public/shares/{token}/issues", params={"q": "   "})
    assert r_ws.status_code == 200
    assert r_ws.json()["total"] == 2

    # 2. Redaction oracle protection: description, comment, and assignee NEVER leak via q
    for secret_term in (
        "HIDDEN_SECRET_DESCRIPTION_TOKEN",
        "HIDDEN_SECRET_COMMENT_TOKEN",
        "HIDDEN_SECRET_ASSIGNEE_NAME",
        "Sr_Secret_Assignee",
    ):
        r_oracle = await api_env.client.get(
            f"/api/v1/public/shares/{token}/issues", params={"q": secret_term}
        )
        assert r_oracle.status_code == 200
        assert r_oracle.json()["items"] == []
        assert r_oracle.json()["total"] == 0

    # 3. Sort modes: board_rank, updated_desc, sequence_desc, priority
    r_board = await api_env.client.get(f"/api/v1/public/shares/{token}/issues?sort=board_rank")
    assert [i["key"] for i in r_board.json()["items"]] == ["SRCH-2", "SRCH-1"]

    r_upd = await api_env.client.get(f"/api/v1/public/shares/{token}/issues?sort=updated_desc")
    assert [i["key"] for i in r_upd.json()["items"]] == ["SRCH-2", "SRCH-1"]

    r_seq = await api_env.client.get(f"/api/v1/public/shares/{token}/issues?sort=sequence_desc")
    assert [i["key"] for i in r_seq.json()["items"]] == ["SRCH-2", "SRCH-1"]

    r_prio = await api_env.client.get(f"/api/v1/public/shares/{token}/issues?sort=priority")
    assert [i["key"] for i in r_prio.json()["items"]] == ["SRCH-2", "SRCH-1"]

    # 4. Negative & boundary validation (all return 422 with PUBLIC_SHARE_HEADERS)
    # 129 whitespace characters rejected BEFORE .strip()
    r_long_ws = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues", params={"q": " " * 129}
    )
    assert r_long_ws.status_code == 422
    _assert_public_headers(r_long_ws)

    # >25 state_ids -> 422
    many_ids = ",".join(str(uuid.uuid4()) for _ in range(26))
    r_many = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues", params={"state_ids": many_ids}
    )
    assert r_many.status_code == 422
    _assert_public_headers(r_many)

    # Malformed UUID in state_ids -> 422
    r_bad_uuid = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues", params={"state_ids": "not-a-uuid"}
    )
    assert r_bad_uuid.status_code == 422
    _assert_public_headers(r_bad_uuid)

    # Invalid state_groups, sort, per_lane_limit, limit, offset -> 422
    for bad_qs in (
        "state_groups=bogus",
        "sort=invalid_sort",
        "per_lane_limit=0",
        "per_lane_limit=101",
        "limit=501",
        "offset=50001",
    ):
        r_bad = await api_env.client.get(f"/api/v1/public/shares/{token}/issues?{bad_qs}")
        assert r_bad.status_code == 422, bad_qs
        _assert_public_headers(r_bad)

    # Direct service-layer checks for lone UTF-16 surrogates, raw len > 128, and invalid params
    with pytest.raises(ProblemException) as exc_surr:
        svc._build_public_search_pattern("bad\ud800query")  # noqa: SLF001
    assert exc_surr.value.status == 422
    assert exc_surr.value.code == "INVALID_UTF8_SURROGATE"
    assert exc_surr.value.headers == svc.PUBLIC_SHARE_HEADERS

    with pytest.raises(ProblemException) as exc_len:
        svc._build_public_search_pattern("a" * 129)  # noqa: SLF001
    assert exc_len.value.status == 422
    assert exc_len.value.headers == svc.PUBLIC_SHARE_HEADERS

    with pytest.raises(ProblemException) as exc_lane:
        svc._validate_per_lane_limit(True)  # noqa: SLF001, FBT003
    assert exc_lane.value.status == 422
    assert exc_lane.value.headers == svc.PUBLIC_SHARE_HEADERS

    assert svc._parse_public_state_groups("  ") == (None, None)  # noqa: SLF001
    assert svc._parse_public_state_ids(" , ") is None  # noqa: SLF001
    assert iss1 != iss2

    async with svc.open_public_share_session(RLSSessionFactory(pg_worker_db), token) as bundle:
        with pytest.raises(ProblemException) as exc_sort:
            await svc.list_public_issues(bundle, sort="bogus")
        assert exc_sort.value.status == 422
        assert exc_sort.value.headers == svc.PUBLIC_SHARE_HEADERS


@pytest.mark.asyncio
async def test_public_share_over_250_issues_unstarved_and_beyond_offset_200(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify >250 issues (210 closed first, 55 actionable) stay unstarved & page past 200."""
    ws_admin = await make_user("scale250_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)
    proj_id = await make_project("SCAL", created_by=ws_admin)

    states = list(
        (
            await api_env.seed.execute(
                select(WorkflowState)
                .where(WorkflowState.project_id == proj_id)
                .order_by(WorkflowState.sort_order.asc())
            )
        )
        .scalars()
        .all()
    )
    by_group = {st.state_group: st for st in states}
    st_backlog = by_group["backlog"]
    st_todo = by_group["unstarted"]
    st_started = by_group["started"]
    st_done = by_group["completed"]
    pr_default = (
        (
            await api_env.seed.execute(
                select(ProjectPriority)
                .where(ProjectPriority.project_id == proj_id)
                .order_by(ProjectPriority.sort_order.asc())
            )
        )
        .scalars()
        .first()
    )
    assert pr_default is not None

    seq = 1
    # 210 Done issues at seq=1..210 (lowest board_rank 'a...' so default query would starve lanes)
    for idx in range(210):
        await _seed_issue(
            api_env,
            project_id=proj_id,
            created_by=ws_admin.id,
            seq=seq,
            key=f"SCAL-{seq}",
            summary=f"Closed history item #{idx}",
            state_id=st_done.id,
            priority_id=pr_default.id,
            board_rank=f"a{seq:04d}",
        )
        seq += 1

    # 55 actionable issues at seq=211..265 (30 Backlog, 15 Todo, 10 In Progress)
    for st, count in ((st_backlog, 30), (st_todo, 15), (st_started, 10)):
        for idx in range(count):
            summary = "Deep offset target 263" if seq == 263 else f"Active {st.name} #{idx}"
            await _seed_issue(
                api_env,
                project_id=proj_id,
                created_by=ws_admin.id,
                seq=seq,
                key=f"SCAL-{seq}",
                summary=summary,
                state_id=st.id,
                priority_id=pr_default.id,
                board_rank=f"b{seq:04d}",
            )
            seq += 1

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    r_share = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/SCAL/public-shares",
        json={
            "name": "Scale 265 Share",
            "shared_views": ["board", "list", "table"],
            "default_view": "board",
            "metadata_policy": {
                "show_descriptions": False,
                "show_fields": True,
                "show_assignees": False,
                "show_comments": False,
                "show_reactions": False,
                "show_history": False,
                "show_attachments": False,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert r_share.status_code == 201
    token = str(r_share.json()["share_path"]).removeprefix("/share/")
    api_env.resolver.principal = None

    # 1. actionable + per_lane_limit=25 returns all 3 active lanes unstarved (25+15+10=50)
    r_board = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues?state_groups=actionable&per_lane_limit=25&limit=500"
    )
    assert r_board.status_code == 200
    b_data = r_board.json()
    assert b_data["total"] == 55
    assert b_data["total_project"] == 265
    assert b_data["has_more"] is True
    assert b_data["next_offset"] is None
    by_state_ret: dict[str, int] = {}
    for item in b_data["items"]:
        sid = item["state"]["id"]
        by_state_ret[sid] = by_state_ret.get(sid, 0) + 1
    assert by_state_ret[str(st_backlog.id)] == 25
    assert by_state_ret[str(st_todo.id)] == 15
    assert by_state_ret[str(st_started.id)] == 10
    assert str(st_done.id) not in by_state_ret

    # 2. Walk offset pages cleanly across all 265 issues (past offset=200) with zero overlap
    seen_keys: list[str] = []
    offset = 0
    while True:
        r_page = await api_env.client.get(
            f"/api/v1/public/shares/{token}/issues?limit=50&offset={offset}"
        )
        assert r_page.status_code == 200
        page = r_page.json()
        seen_keys.extend(it["key"] for it in page["items"])
        if not page["has_more"]:
            assert page["next_offset"] is None
            break
        assert page["next_offset"] == offset + 50
        offset = page["next_offset"]
    assert len(seen_keys) == 265
    assert len(set(seen_keys)) == 265

    # 3. Search q finds issue at seq=263 (>250) and computes filtered_state_counts
    r_q = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues",
        params={"q": "Deep offset target 263"},
    )
    assert r_q.status_code == 200
    q_data = r_q.json()
    assert q_data["total"] == 1
    assert [it["key"] for it in q_data["items"]] == ["SCAL-263"]
    assert q_data["filtered_state_counts"][str(st_started.id)] == 1
    assert q_data["filtered_state_counts"][str(st_done.id)] == 0
