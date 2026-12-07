"""Security tests for KAN-826 / SEC-DOMAIN-007: Agent Lease Fencing & Capability.EDIT."""

from __future__ import annotations

import asyncio
import datetime as dt
import uuid
from typing import TYPE_CHECKING, Any, cast

import pytest
from sqlalchemy import select, text

from database.models import Issue, IssueLease, WorkflowState
from database.rls import RLSContext
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.issues.lease_service import (
    acquire_or_renew_issue_lease,
    heartbeat_issue_lease,
    release_issue_lease,
    resolve_fencing_token,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _state_id(api_env: ApiEnv, project_id: uuid.UUID, group: str) -> uuid.UUID:
    """Resolve the first workflow state UUID in a given state_group for a project."""
    await api_env.seed.rollback()
    row = (
        await api_env.seed.execute(
            select(WorkflowState.id)
            .where(
                WorkflowState.project_id == project_id,
                WorkflowState.state_group == group,
            )
            .limit(1)
        )
    ).first()
    assert row is not None
    return uuid.UUID(str(row[0]))


async def test_sec_domain_007_case1_authorized_happy_path(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Authorized lease holder mutations and DB-role admin lease release succeed."""
    ws_admin = await make_user("dom7_ws_admin", workspace_role="WORKSPACE_ADMIN")
    proj_admin = await make_user("dom7_proj_admin")
    holder = await make_user("dom7_holder")
    proj_id = await make_project(
        "DOM7A",
        created_by=ws_admin,
        roles={
            ws_admin: "PROJECT_ADMIN",
            proj_admin: "PROJECT_ADMIN",
            holder: "PROJECT_ADMIN",
        },
    )

    done_state_id = await _state_id(api_env, proj_id, "completed")
    client_admin = as_principal(ws_admin)
    create_resp = await client_admin.post(
        "/api/v1/projects/DOM7A/issues",
        json={"summary": "Authorized lease path", "description_markdown": "Initial"},
    )
    assert create_resp.status_code == 201, create_resp.text
    issue_key = create_resp.json()["key"]

    # Holder acquires lease via begin-work -> fencing_token == 1
    client_holder = as_principal(holder)
    bw_resp = await client_holder.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Step 1", "ttl_seconds": 300},
    )
    assert bw_resp.status_code == 200, bw_resp.text
    token = bw_resp.json()["fencing_token"]
    assert token == 1

    # PATCH via body fencing_token, X-Kanban-Fencing-Token header, and query parameter
    p1 = await client_holder.patch(
        f"/api/v1/issues/{issue_key}",
        json={"summary": "Updated via body token", "fencing_token": token},
    )
    assert p1.status_code == 200, p1.text
    assert p1.json()["summary"] == "Updated via body token"

    p2 = await client_holder.patch(
        f"/api/v1/issues/{issue_key}",
        headers={"X-Kanban-Fencing-Token": str(token)},
        json={"summary": "Updated via header token"},
    )
    assert p2.status_code == 200, p2.text

    p3 = await client_holder.patch(
        f"/api/v1/issues/{issue_key}",
        params={"fencing_token": token},
        json={"summary": "Updated via query token"},
    )
    assert p3.status_code == 200, p3.text

    # Workpad PUT with fencing_token + GET by principal_id
    wp_resp = await client_holder.put(
        f"/api/v1/issues/{issue_key}/workpad",
        json={"body_markdown": "Updated plan", "fencing_token": token},
    )
    assert wp_resp.status_code == 200, wp_resp.text
    wp_get = await client_holder.get(
        f"/api/v1/issues/{issue_key}/workpad",
        params={"principal_id": str(holder.id)},
    )
    assert wp_get.status_code == 200, wp_get.text
    assert wp_get.json()["body_markdown"] == "Updated plan"

    # Move issue to terminal completed state with matching fencing_token
    mv_resp = await client_holder.post(
        f"/api/v1/issues/{issue_key}/move",
        json={"target_state_id": str(done_state_id), "fencing_token": token},
    )
    assert mv_resp.status_code == 200, mv_resp.text

    # Archive & unarchive by holder with matching fencing_token
    arc_resp = await client_holder.post(
        f"/api/v1/issues/{issue_key}/archive",
        headers={"X-Kanban-Fencing-Token": str(token)},
    )
    assert arc_resp.status_code == 200, arc_resp.text
    assert arc_resp.json()["archived_at"] is not None

    unarc_resp = await client_holder.post(
        f"/api/v1/issues/{issue_key}/unarchive",
        json={"reason": "Reopened by holder", "fencing_token": token},
    )
    assert unarc_resp.status_code == 200, unarc_resp.text
    assert unarc_resp.json()["archived_at"] is None

    # Non-holder project admin (relying on app_principal_has_role) releases lease
    client_proj_admin = as_principal(proj_admin)
    rel_resp = await client_proj_admin.delete(
        f"/api/v1/issues/{issue_key}/lease",
    )
    assert rel_resp.status_code == 200, rel_resp.text
    assert rel_resp.json()["released"] is True

    # Delete & restore by admin using valid blast hash when unleased
    as_principal(ws_admin)
    prev_resp = await api_env.client.get(f"/api/v1/issues/{issue_key}/delete-preview")
    assert prev_resp.status_code == 200, prev_resp.text
    blast_hash = prev_resp.json()["blast_hash"]

    del_resp = await client_admin.delete(
        f"/api/v1/issues/{issue_key}",
        headers={"Kb-Blast-Hash": blast_hash},
    )
    assert del_resp.status_code == 200, del_resp.text

    rest_resp = await client_admin.post(f"/api/v1/issues/{issue_key}/restore")
    assert rest_resp.status_code == 200, rest_resp.text


async def _assert_viewer_and_outsider_denied(  # noqa: PLR0913, PLR0917
    factory: Any,  # noqa: ANN401
    workspace_id: uuid.UUID,
    key_open: str,
    issue_open_id: uuid.UUID,
    issue_done_obj: Issue,
    viewer: SeededUser,
    outsider: SeededUser,
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify VIEWER lacks EDIT (403) and non-member outsider gets 404."""
    ctx_viewer = RLSContext(
        principal_id=viewer.id,
        workspace_id=workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )
    caller_viewer = PrincipalContext(
        principal_id=viewer.id,
        workspace_id=workspace_id,
        token_scopes=("session",),
    )
    async with factory.session(ctx_viewer) as session:
        issue_open_row = (
            await session.execute(select(Issue).where(Issue.id == issue_open_id))
        ).scalar_one()
        with pytest.raises(ProblemException) as exc_acq:
            await acquire_or_renew_issue_lease(session, caller_viewer, issue_open_row)
        assert exc_acq.value.status == 403
        assert exc_acq.value.code == "INSUFFICIENT_CAPABILITY"

        with pytest.raises(ProblemException) as exc_hb:
            await heartbeat_issue_lease(session, caller_viewer, key_open)
        assert exc_hb.value.status == 403

        with pytest.raises(ProblemException) as exc_rel:
            await release_issue_lease(session, caller_viewer, key_open)
        assert exc_rel.value.status == 403

    client_viewer = as_principal(viewer)
    assert (
        await client_viewer.post(
            f"/api/v1/issues/{key_open}/lease/heartbeat",
            json={"ttl_seconds": 300},
        )
    ).status_code == 403
    assert (await client_viewer.delete(f"/api/v1/issues/{key_open}/lease")).status_code == 403

    # Non-member outsider gets 404 NOT_FOUND on direct lease acquire (anti-enumeration)
    ctx_outsider = RLSContext(
        principal_id=outsider.id,
        workspace_id=workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )
    caller_outsider = PrincipalContext(
        principal_id=outsider.id,
        workspace_id=workspace_id,
        token_scopes=("session",),
    )
    async with factory.session(ctx_outsider) as session:
        with pytest.raises(ProblemException) as exc_out:
            await acquire_or_renew_issue_lease(session, caller_outsider, issue_done_obj)
        assert exc_out.value.status == 404


async def _assert_stale_tokens_rejected(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    key_open: str,
    key_done: str,
    started_state_id: uuid.UUID,
    blast_hash: str,
    holder: SeededUser,
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify stale fencing_token == 0 fails closed with 409 FENCING_TOKEN_STALE."""
    as_principal(holder)
    for method, url, kwargs in (
        ("PATCH", f"/api/v1/issues/{key_open}", {"json": {"summary": "Stale", "fencing_token": 0}}),
        (
            "PATCH",
            f"/api/v1/issues/{key_open}",
            {"headers": {"X-Kanban-Fencing-Token": "0"}, "json": {"summary": "Stale header"}},
        ),
        (
            "POST",
            f"/api/v1/issues/{key_open}/move",
            {"json": {"target_state_id": str(started_state_id), "fencing_token": 0}},
        ),
        (
            "PUT",
            f"/api/v1/issues/{key_open}/workpad",
            {"json": {"body_markdown": "Stale wp", "fencing_token": 0}},
        ),
        (
            "DELETE",
            f"/api/v1/issues/{key_open}",
            {"headers": {"Kb-Blast-Hash": blast_hash, "X-Kanban-Fencing-Token": "0"}},
        ),
        (
            "POST",
            f"/api/v1/issues/{key_done}/unarchive",
            {"json": {"fencing_token": 0}},
        ),
    ):
        resp = await api_env.client.request(method, url, **kwargs)
        assert resp.status_code == 409, f"{method} {url}: {resp.text}"
        assert resp.json()["code"] == "FENCING_TOKEN_STALE"


async def _assert_attacker_blocked(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    key_open: str,
    key_done: str,
    done_state_id: uuid.UUID,
    blast_hash: str,
    holder: SeededUser,
    attacker: SeededUser,
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify non-holder attacker fails closed with 409 LEASE_HELD across REST routes."""
    as_principal(attacker)
    for method, url, kwargs in (
        (
            "PATCH",
            f"/api/v1/issues/{key_open}",
            {"json": {"summary": "Hijacked title", "fencing_token": 1}},
        ),
        (
            "POST",
            f"/api/v1/issues/{key_open}/move",
            {"json": {"target_state_id": str(done_state_id)}},
        ),
        ("POST", f"/api/v1/issues/{key_done}/archive", {}),
        ("DELETE", f"/api/v1/issues/{key_open}", {"headers": {"Kb-Blast-Hash": blast_hash}}),
        ("PUT", f"/api/v1/issues/{key_open}/workpad", {"json": {"body_markdown": "Attacker"}}),
    ):
        resp = await api_env.client.request(method, url, **kwargs)
        assert resp.status_code == 409, f"{method} {url}: {resp.text}"
        assert resp.json()["code"] == "LEASE_HELD"

    as_principal(holder)
    assert (
        await api_env.client.post(
            f"/api/v1/issues/{key_done}/archive",
            params={"fencing_token": 1},
        )
    ).status_code == 200
    as_principal(attacker)
    unarc_atk = await api_env.client.post(
        f"/api/v1/issues/{key_done}/unarchive",
        json={"reason": "Attempt bypass", "admin_override": True},
    )
    assert unarc_atk.status_code == 409
    assert unarc_atk.json()["code"] == "LEASE_HELD"


async def test_sec_domain_007_case2_bypass_closure_and_capability_guards(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Close REST lease bypasses, stale fencing tokens, and VIEWER lease abuse."""
    admin = await make_user("dom7_c2_admin", workspace_role="WORKSPACE_ADMIN")
    holder = await make_user("dom7_c2_holder")
    attacker = await make_user("dom7_c2_attacker")
    viewer = await make_user("dom7_c2_viewer")
    outsider = await make_user("dom7_c2_outsider")
    proj_id = await make_project(
        "DOM7B",
        created_by=admin,
        roles={
            admin: "PROJECT_ADMIN",
            holder: "PROJECT_ADMIN",
            attacker: "PROJECT_ADMIN",
            viewer: "VIEWER",
        },
    )

    done_state_id = await _state_id(api_env, proj_id, "completed")
    started_state_id = await _state_id(api_env, proj_id, "started")

    client_admin = as_principal(admin)
    issue_done = (
        await client_admin.post(
            "/api/v1/projects/DOM7B/issues",
            json={
                "summary": "Leased terminal issue",
                "description_markdown": "Body",
                "state_id": str(done_state_id),
            },
        )
    ).json()
    key_done = issue_done["key"]
    issue_done_id = uuid.UUID(issue_done["id"])

    issue_open = (
        await client_admin.post(
            "/api/v1/projects/DOM7B/issues",
            json={"summary": "Leased open issue", "description_markdown": "Body"},
        )
    ).json()
    key_open = issue_open["key"]
    issue_open_id = uuid.UUID(issue_open["id"])

    # Lease issue_open via holder begin-work (fencing_token == 1)
    client_holder = as_principal(holder)
    bw = await client_holder.post(
        f"/api/v1/issues/{key_open}/begin-work",
        json={"plan_markdown": "Holder active plan", "ttl_seconds": 300},
    )
    assert bw.status_code == 200, bw.text
    assert bw.json()["fencing_token"] == 1

    # Obtain delete blast_hash while leased
    blast_hash = (await client_admin.get(f"/api/v1/issues/{key_open}/delete-preview")).json()[
        "blast_hash"
    ]

    # Also acquire direct lease on issue_done as holder via service
    factory = cast("Any", api_env.client._transport).app.state.session_factory  # noqa: SLF001
    ctx_holder = RLSContext(
        principal_id=holder.id,
        workspace_id=admin.workspace_id,
        token_scopes=("read", "write"),
        aal_level=1,
    )
    caller_holder = PrincipalContext(
        principal_id=holder.id,
        workspace_id=admin.workspace_id,
        token_scopes=("read", "write"),
    )
    async with factory.session(ctx_holder) as session:
        issue_obj = (
            await session.execute(select(Issue).where(Issue.id == issue_done_id))
        ).scalar_one()
        lease_done = await acquire_or_renew_issue_lease(session, caller_holder, issue_obj)
        await session.commit()
        assert lease_done.fencing_token == 1

    await _assert_attacker_blocked(
        api_env, key_open, key_done, done_state_id, blast_hash, holder, attacker, as_principal
    )
    await _assert_stale_tokens_rejected(
        api_env, key_open, key_done, started_state_id, blast_hash, holder, as_principal
    )

    # Unarchive & delete issue_done cleanly to check restore LEASE_HELD & stale checks
    as_principal(holder)
    assert (
        await api_env.client.post(
            f"/api/v1/issues/{key_done}/unarchive",
            json={"fencing_token": 1},
        )
    ).status_code == 200
    as_principal(admin)
    done_hash = (await api_env.client.get(f"/api/v1/issues/{key_done}/delete-preview")).json()[
        "blast_hash"
    ]
    as_principal(holder)
    assert (
        await api_env.client.delete(
            f"/api/v1/issues/{key_done}",
            headers={"Kb-Blast-Hash": done_hash, "X-Kanban-Fencing-Token": "1"},
        )
    ).status_code == 200
    as_principal(attacker)
    rest_atk = await api_env.client.post(f"/api/v1/issues/{key_done}/restore")
    assert rest_atk.status_code == 409
    assert rest_atk.json()["code"] == "LEASE_HELD"

    as_principal(holder)
    rest_stale = await api_env.client.post(
        f"/api/v1/issues/{key_done}/restore",
        headers={"X-Kanban-Fencing-Token": "0"},
    )
    assert rest_stale.status_code == 409
    assert rest_stale.json()["code"] == "FENCING_TOKEN_STALE"

    # Verify original summary on issue_open remained untouched
    fetched = await api_env.client.get(f"/api/v1/issues/{key_open}")
    assert fetched.status_code == 200
    assert fetched.json()["summary"] == "Leased open issue"

    await _assert_viewer_and_outsider_denied(
        factory,
        admin.workspace_id,
        key_open,
        issue_open_id,
        issue_obj,
        viewer,
        outsider,
        as_principal,
    )


async def test_sec_domain_007_case3_mode_and_token_input_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Unleased omitted-token parity, conflicting input rejection, and expiry recovery."""
    admin = await make_user("dom7_c3_admin", workspace_role="WORKSPACE_ADMIN")
    dev_a = await make_user("dom7_c3_deva")
    dev_b = await make_user("dom7_c3_devb")
    proj_id = await make_project(
        "DOM7C",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", dev_a: "PROJECT_ADMIN", dev_b: "MEMBER"},
    )
    done_state_id = await _state_id(api_env, proj_id, "completed")

    client_admin = as_principal(admin)
    issue_key = (
        await client_admin.post(
            "/api/v1/projects/DOM7C/issues",
            json={"summary": "Parity issue", "description_markdown": "Init"},
        )
    ).json()["key"]

    # 1. Unleased omitted-token mode works seamlessly across all mutating endpoints
    client_a = as_principal(dev_a)
    assert (
        await client_a.patch(
            f"/api/v1/issues/{issue_key}",
            json={"summary": "Unleased patch ok"},
        )
    ).status_code == 200
    assert (
        await client_a.put(
            f"/api/v1/issues/{issue_key}/workpad",
            json={"body_markdown": "Wrong initial rev", "revision": 1},
        )
    ).status_code == 412
    assert (
        await client_a.put(
            f"/api/v1/issues/{issue_key}/workpad",
            json={"body_markdown": "Unleased workpad ok"},
        )
    ).status_code == 200
    assert (
        await client_a.post(
            f"/api/v1/issues/{issue_key}/move",
            json={"target_state_id": str(done_state_id)},
        )
    ).status_code == 200
    assert (await client_a.post(f"/api/v1/issues/{issue_key}/archive")).status_code == 200
    assert (await client_a.post(f"/api/v1/issues/{issue_key}/unarchive")).status_code == 200

    # 2. Conflicting fencing_token inputs fail closed with 422 VALIDATION_FAILED
    with pytest.raises(ProblemException) as exc_conf:
        resolve_fencing_token(1, 2)
    assert exc_conf.value.status == 422

    conf_resp = await client_a.patch(
        f"/api/v1/issues/{issue_key}",
        headers={"X-Kanban-Fencing-Token": "2"},
        json={"summary": "Conflicting", "fencing_token": 1},
    )
    assert conf_resp.status_code == 422
    assert conf_resp.json()["code"] == "VALIDATION_FAILED"

    # 3. Expiry handover: dev_a token 1 -> expired -> dev_b token 2 -> stale 1 rejected
    bw_a = await client_a.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Plan A", "ttl_seconds": 300},
    )
    assert bw_a.status_code == 200
    assert bw_a.json()["fencing_token"] == 1

    # Force lease expiration in DB via seed session
    await api_env.seed.rollback()
    past = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=30)
    issue_uuid = uuid.UUID(bw_a.json()["id"])
    await api_env.seed.execute(
        text("UPDATE issue_leases SET expires_at = :past WHERE issue_id = :iid"),
        {"past": past, "iid": issue_uuid},
    )
    await api_env.seed.commit()

    client_b = as_principal(dev_b)
    bw_b = await client_b.post(
        f"/api/v1/issues/{issue_key}/begin-work",
        json={"plan_markdown": "Plan B", "ttl_seconds": 300},
    )
    assert bw_b.status_code == 200, bw_b.text
    assert bw_b.json()["fencing_token"] == 2

    # Release dev_b's lease so only fencing_token monotonicity matters; dev_a's stale token 1 fails
    assert (await client_b.delete(f"/api/v1/issues/{issue_key}/lease")).status_code == 200
    stale_a = await client_a.patch(
        f"/api/v1/issues/{issue_key}",
        json={"summary": "Zombie dev_a write", "fencing_token": 1},
    )
    assert stale_a.status_code == 409
    assert stale_a.json()["code"] == "FENCING_TOKEN_STALE"

    # 4. Ingestion channel/provenance parity on POST /issues without fencing_token
    for hdrs in (
        {"X-KB-Channel": "import"},
        {"X-KB-Channel": "intake"},
        {"X-KB-Provenance-Tier": "public_reporter"},
    ):
        resp_ch = await client_a.post(
            "/api/v1/projects/DOM7C/issues",
            headers=hdrs,
            json={"summary": "Channel parity issue", "description_markdown": "Init"},
        )
        assert resp_ch.status_code == 201, resp_ch.text


async def test_sec_domain_007_case4_row_lock_concurrency_and_rls_isolation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: Parent Issue FOR UPDATE lock refreshes stale fencing_token and serializes races."""
    admin = await make_user("dom7_c4_admin", workspace_role="WORKSPACE_ADMIN")
    dev_a = await make_user("dom7_c4_deva")
    dev_b = await make_user("dom7_c4_devb")
    await make_project(
        "DOM7D",
        created_by=admin,
        roles={admin: "PROJECT_ADMIN", dev_a: "MEMBER", dev_b: "MEMBER"},
    )

    client_admin = as_principal(admin)
    created = (
        await client_admin.post(
            "/api/v1/projects/DOM7D/issues",
            json={"summary": "Concurrency lock test", "description_markdown": "Init"},
        )
    ).json()
    issue_id = uuid.UUID(created["id"])

    factory = cast("Any", api_env.client._transport).app.state.session_factory  # noqa: SLF001
    ctx_a = RLSContext(
        principal_id=dev_a.id,
        workspace_id=admin.workspace_id,
        token_scopes=("read", "write"),
        aal_level=1,
    )
    ctx_b = RLSContext(
        principal_id=dev_b.id,
        workspace_id=admin.workspace_id,
        token_scopes=("read", "write"),
        aal_level=1,
    )
    caller_a = PrincipalContext(
        principal_id=dev_a.id,
        workspace_id=admin.workspace_id,
        token_scopes=("read", "write"),
    )
    caller_b = PrincipalContext(
        principal_id=dev_b.id,
        workspace_id=admin.workspace_id,
        token_scopes=("read", "write"),
    )

    # 1. Stale ORM Issue instance must refresh fencing_token via FOR UPDATE + populate_existing
    async with factory.session(ctx_a) as sess_a:
        stale_issue = (await sess_a.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
        assert stale_issue.fencing_token == 0

        # Concurrent committed update bumps DB fencing_token to 5 while sess_a holds stale_issue=0
        async with factory.session(ctx_b) as sess_b:
            await sess_b.execute(
                text("UPDATE issues SET fencing_token = 5 WHERE id = :iid"),
                {"iid": issue_id},
            )
            await sess_b.commit()

        lease_a = await acquire_or_renew_issue_lease(sess_a, caller_a, stale_issue, ttl_seconds=300)
        await sess_a.commit()
        assert lease_a.fencing_token == 6

    # Release lease_a so two concurrent acquirers race from clean state
    async with factory.session(ctx_a) as sess_rel:
        assert await release_issue_lease(sess_rel, caller_a, str(issue_id)) is True
        await sess_rel.commit()

    # 2. Concurrent asyncio.gather race across two kanban_app FORCE RLS sessions:
    #    Parent Issue FOR UPDATE guarantees exactly 1 winner and 1 deterministic 409 LEASE_HELD.
    async def _try_acquire(ctx: RLSContext, caller: PrincipalContext) -> str:
        async with factory.session(ctx) as sess:
            row = (await sess.execute(select(Issue).where(Issue.id == issue_id))).scalar_one()
            try:
                lease = await acquire_or_renew_issue_lease(sess, caller, row, ttl_seconds=300)
                await sess.commit()
            except ProblemException as exc:
                await sess.rollback()
                return f"ERR:{exc.status}:{exc.code}"
            else:
                return f"WON:{lease.fencing_token}"

    outcomes = await asyncio.gather(
        _try_acquire(ctx_a, caller_a),
        _try_acquire(ctx_b, caller_b),
    )
    assert sorted(outcomes) == ["ERR:409:LEASE_HELD", "WON:7"], outcomes

    # Verify exactly 1 active lease row in DB under RLS
    async with factory.session(ctx_a) as sess_check:
        leases = (
            (await sess_check.execute(select(IssueLease).where(IssueLease.issue_id == issue_id)))
            .scalars()
            .all()
        )
        assert len(leases) == 1
        assert leases[0].fencing_token == 7
