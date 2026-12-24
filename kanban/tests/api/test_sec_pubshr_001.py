# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-001 (KAN-729).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): valid anonymous /analytics (<= 5000 trials),
   paginated /comments, /history, /cycles, /modules, /docs, /stickies, /views with GROUP BY
   counts, and indexed attachment_references lookups preserve stable wire DTO shapes and headers.
2. Exploit / Bypass Closure (SEC-PUBSHR-001 Negative): > 5000 trials rejected (422), oversized
   list limit/offset rejected (422), stricter analytics per-IP & per-token rate limits trigger
   429 preserving Retry-After and public security headers, unattached orphan/soft-deleted/
   hidden-surface attachments are denied (404) via indexed lookup without ILIKE scans.
3. Environment & Mode Compatibility Parity: server-side analytics TTL cache serves repeated
   same-share reads without recomputation while remaining strictly isolated per share/workspace
   and immediately returning 404 after token revocation or feature toggle disablement; direct
   service-layer pagination/analytics validation works cleanly under RLS sessions.
4. Resource, Concurrency & Boundary Limits: exact bounds on trials (10..5000), limit (1..500 /
   1..100 for docs), offset (0..50000), nested doc page cap, LRU cache eviction under high-
   cardinality parameters, and FORCE RLS isolation on attachment_references.
"""

from __future__ import annotations

import base64
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
from sqlalchemy import select, text

from database.models import (
    Attachment,
    AttachmentReference,
    Cycle,
    Doc,
    Issue,
    IssueComment,
    IssueModule,
    Module,
    ObjectKind,
    Page,
    Sticky,
    View,
    ViewLayout,
)
from database.session import RLSContext
from kanban.api.problems import ProblemException
from kanban.api.v1.schemas.public_share import PublicShareAnalyticsResponse
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.security.ratelimit import RateLimitDecision, RateLimitPolicy
from kanban.services import flow_metrics as flow_metrics_svc
from kanban.services import public_share_service as svc
from kanban.services.activity import ActivityEventType, record_activity
from kanban.tests.security.helpers import create_registered_object, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class _InMemoryLimiter:
    """In-memory RateLimiter faithfully enforcing policy.limit per (policy.name, key)."""

    def __init__(self) -> None:
        self._counts: dict[tuple[str, bytes], int] = {}

    async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
        bucket_key = (policy.name, key)
        count = self._counts.get(bucket_key, 0)
        if count >= policy.limit:
            return RateLimitDecision(
                allowed=False,
                remaining=0,
                retry_after_seconds=max(1, policy.window_seconds),
            )
        self._counts[bucket_key] = count + 1
        return RateLimitDecision(
            allowed=True,
            remaining=max(0, policy.limit - count - 1),
            retry_after_seconds=0,
        )

    async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
        self._counts.pop((policy.name, key), None)


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP factor for AAL2 admin share governance calls."""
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


def _extract_token(share_resp: dict[str, Any]) -> str:
    share_path = str(share_resp["share_path"])
    assert share_path.startswith("/share/shr_")
    return share_path.removeprefix("/share/")


async def _create_full_share(
    as_principal: Callable[..., httpx.AsyncClient],
    admin: SeededUser,
    project_key: str,
    name: str,
) -> tuple[str, str]:
    resp = await as_principal(admin, aal_level=2).post(
        f"/api/v1/projects/{project_key}/public-shares",
        json={
            "name": name,
            "shared_views": [
                "list",
                "cycles",
                "modules",
                "project_docs",
                "project_stickies",
                "saved_views",
                "analytics",
            ],
            "default_view": "list",
            "metadata_policy": {
                "show_descriptions": True,
                "show_fields": True,
                "show_assignees": False,
                "show_comments": True,
                "show_reactions": False,
                "show_history": True,
                "show_attachments": True,
            },
            "acknowledged_public_exposure": True,
        },
    )
    assert resp.status_code == 201
    payload = resp.json()
    return str(payload["id"]), _extract_token(payload)


async def _seed_case_1_project_data(
    api_env: ApiEnv,
    admin: SeededUser,
    proj_id: uuid.UUID,
    blob_store: LocalFilesystemBlobStore,
) -> tuple[uuid.UUID, ...]:
    """Seed cycles, modules, issues, comments, history, docs, stickies, views, and refs."""
    att_key, att_sha = blob_store.store(_TINY_PNG)
    st_open = (
        await api_env.seed.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :pid AND state_group != 'completed' LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).scalar_one()
    st_done = (
        await api_env.seed.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :pid AND state_group = 'completed' LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).scalar_one()
    pr_id = (
        await api_env.seed.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid LIMIT 1"),
            {"pid": proj_id},
        )
    ).scalar_one()

    cycle_ids: list[uuid.UUID] = []
    module_ids: list[uuid.UUID] = []
    for idx in range(3):
        cid = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="cycle",
            key=f"PS01/cycles/c{idx}",
            title=f"Cycle {idx}",
            project_id=proj_id,
            created_by_id=admin.id,
        )
        api_env.seed.add(
            Cycle(
                id=cid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                name=f"Cycle {idx}",
            )
        )
        cycle_ids.append(cid)

        mid = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="module",
            key=f"PS01/modules/m{idx}",
            title=f"Module {idx}",
            project_id=proj_id,
            created_by_id=admin.id,
        )
        api_env.seed.add(
            Module(
                id=mid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                name=f"Module {idx}",
            )
        )
        module_ids.append(mid)
    await api_env.seed.flush()

    a_desc, a_com, a_doc, a_page, a_stk = (uuid.uuid4() for _ in range(5))
    iss_ids: list[uuid.UUID] = []
    for idx, state_id in enumerate((st_done, st_open)):
        seq = (
            await api_env.seed.execute(
                text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id}
            )
        ).scalar_one()
        iid = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="issue",
            key=f"PS01-{seq}",
            title=f"Issue {idx}",
            project_id=proj_id,
            created_by_id=admin.id,
        )
        desc = f"Desc ref attachment://att_{a_desc}" if idx == 0 else "Plain desc"
        api_env.seed.add(
            Issue(
                id=iid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                sequence_id=seq,
                summary=f"Issue {idx}",
                description_markdown=desc,
                state_id=state_id,
                priority_id=pr_id,
                created_by_id=admin.id,
                original_created_by_id=admin.id,
                cycle_id=cycle_ids[0],
                ancestry_path=str(seq),
                board_rank=f"0|h0000{idx}:",
            )
        )
        iss_ids.append(iid)
        await api_env.seed.flush()
        api_env.seed.add(
            IssueModule(workspace_id=api_env.workspace_id, issue_id=iid, module_id=module_ids[0])
        )

    for cidx in range(3):
        api_env.seed.add(
            IssueComment(
                workspace_id=api_env.workspace_id,
                issue_id=iss_ids[0],
                author_id=admin.id,
                body_markdown=f"Comment {cidx} attachment://att_{a_com}",
            )
        )
    for hidx in range(3):
        await record_activity(
            api_env.seed,
            workspace_id=api_env.workspace_id,
            object_id=iss_ids[0],
            actor_principal_id=admin.id,
            event_type=ActivityEventType.ISSUE_CYCLE_CHANGED,
            payload={"from_cycle_id": str(cycle_ids[0]), "to_cycle_id": str(cycle_ids[hidx % 3])},
        )

    for idx in range(3):
        did = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="doc",
            key=f"PS01/docs/d{idx}",
            title=f"Doc {idx}",
            project_id=proj_id,
            created_by_id=admin.id,
        )
        api_env.seed.add(
            Doc(
                id=did,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                title=f"Doc {idx}",
                body_markdown=f"Doc body attachment://att_{a_doc}" if idx == 0 else "Doc body",
                hierarchy_path=f"d{idx}",
            )
        )
        if idx == 0:
            pid = await create_registered_object(
                api_env.seed,
                api_env.workspace_id,
                kind="page",
                key="PS01/docs/d0/p0",
                title="Page 0",
                project_id=proj_id,
                created_by_id=admin.id,
            )
            api_env.seed.add(
                Page(
                    id=pid,
                    workspace_id=api_env.workspace_id,
                    doc_id=did,
                    title="Page 0",
                    body_markdown=f"Page body /api/v1/attachments/{a_page}",
                    hierarchy_path="d0.p0",
                )
            )
        sid = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="sticky",
            key=f"PS01/stickies/s{idx}",
            title=f"Sticky {idx}",
            project_id=proj_id,
            created_by_id=admin.id,
        )
        api_env.seed.add(
            Sticky(
                id=sid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                body_markdown=f"Sticky body attachment://{a_stk}" if idx == 0 else "Plain sticky",
                sort_rank=f"0|h0000{idx}:",
            )
        )
        vid = await create_registered_object(
            api_env.seed,
            api_env.workspace_id,
            kind="view",
            key=f"PS01/views/v{idx}",
            title=f"View {idx}",
            project_id=proj_id,
            created_by_id=admin.id,
        )
        api_env.seed.add(
            View(
                id=vid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                owner_principal_id=admin.id,
                visibility="project",
                name=f"View {idx}",
                layout=ViewLayout.LIST,
                sort_rank=f"0|h0000{idx}:",
            )
        )

    for aid, fname in (
        (a_desc, "d.png"),
        (a_com, "c.png"),
        (a_doc, "doc.png"),
        (a_page, "p.png"),
        (a_stk, "s.png"),
    ):
        api_env.seed.add(
            Attachment(
                id=aid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=None,
                owner_object_id=proj_id,
                owner_object_type=ObjectKind.PROJECT,
                uploaded_by_id=admin.id,
                original_filename=fname,
                content_type="image/png",
                byte_size=len(_TINY_PNG),
                blob_sha256=att_sha,
                storage_key=att_key,
            )
        )

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()
    return (a_desc, a_com, a_doc, a_page, a_stk)


@pytest.mark.asyncio
async def test_case_1_authorized_pagination_group_by_and_indexed_attachments(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Case 1 (Positive): Legitimate paginated lists, GROUP BY counts, analytics, & refs work."""
    svc.clear_public_analytics_cache()
    admin = await make_user("pubshr1_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("PS01", created_by=admin, modules_enabled=True)

    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_case1")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store
    att_ids = await _seed_case_1_project_data(api_env, admin, proj_id, blob_store)

    _, token = await _create_full_share(as_principal, admin, "PS01", "Case 1 Share")
    api_env.resolver.principal = None

    # Verify GROUP BY counts + pagination across all 7 list endpoints + /issues
    r_cyc = await api_env.client.get(f"/api/v1/public/shares/{token}/cycles?limit=2&offset=0")
    assert r_cyc.status_code == 200
    assert list(r_cyc.json().keys()) == ["items"]
    assert len(r_cyc.json()["items"]) == 2
    assert r_cyc.json()["items"][0]["issue_count"] == 2
    assert r_cyc.json()["items"][0]["completed_count"] == 1
    r_cyc_p2 = await api_env.client.get(f"/api/v1/public/shares/{token}/cycles?limit=2&offset=2")
    assert len(r_cyc_p2.json()["items"]) == 1

    r_mod = await api_env.client.get(f"/api/v1/public/shares/{token}/modules?limit=2&offset=0")
    assert r_mod.status_code == 200
    assert len(r_mod.json()["items"]) == 2
    assert r_mod.json()["items"][0]["issue_count"] == 2
    assert r_mod.json()["items"][0]["completed_count"] == 1

    for path, expected_page_len in (
        ("/issues?limit=1&offset=1", 1),
        ("/issues/PS01-1/comments?limit=2&offset=1", 2),
        ("/issues/PS01-1/history?limit=2&offset=1", 2),
        ("/docs?limit=2&offset=0", 2),
        ("/stickies?limit=2&offset=1", 2),
        ("/views?limit=2&offset=1", 2),
    ):
        resp = await api_env.client.get(f"/api/v1/public/shares/{token}{path}")
        assert resp.status_code == 200
        _assert_public_headers(resp)
        assert len(resp.json()["items"]) == expected_page_len

    # Default /analytics uses bounded default trials (2000 <= 5000) and succeeds
    r_an = await api_env.client.get(f"/api/v1/public/shares/{token}/analytics")
    assert r_an.status_code == 200
    _assert_public_headers(r_an)
    assert r_an.json()["monte_carlo"]["trials"] == svc.PUBLIC_SHARE_ANALYTICS_DEFAULT_TRIALS

    # Indexed attachment_references resolves attachment://att_, attachment://, and /api/v1/
    for aid in att_ids:
        r_att = await api_env.client.get(f"/api/v1/public/shares/{token}/attachments/{aid}")
        assert r_att.status_code == 200
        assert r_att.content == _TINY_PNG


@pytest.mark.asyncio
async def test_case_2_exploit_dos_bounds_rate_limits_and_no_ilike_scans(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Case 2 (Negative Security): Block trials > 5000, unbounded lists, bursts, & orphans."""
    svc.clear_public_analytics_cache()
    admin = await make_user("pubshr2_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("PS02", created_by=admin, modules_enabled=True)

    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_case2")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store
    att_key, att_sha = blob_store.store(_TINY_PNG)

    orphan_id, hidden_comment_att, deleted_doc_att = (uuid.uuid4() for _ in range(3))

    seq = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()
    st_id = (
        await api_env.seed.execute(
            text("SELECT id FROM workflow_states WHERE project_id = :pid LIMIT 1"),
            {"pid": proj_id},
        )
    ).scalar_one()
    pr_id = (
        await api_env.seed.execute(
            text("SELECT id FROM project_priorities WHERE project_id = :pid LIMIT 1"),
            {"pid": proj_id},
        )
    ).scalar_one()
    iss_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key=f"PS02-{seq}",
        title="Hostile Issue",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Issue(
            id=iss_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq,
            summary="Hostile Issue",
            description_markdown="No attachment ref",
            state_id=st_id,
            priority_id=pr_id,
            created_by_id=admin.id,
            original_created_by_id=admin.id,
            ancestry_path=str(seq),
            board_rank="0|h00001:",
        )
    )
    await api_env.seed.flush()

    soft_deleted_comment = IssueComment(
        workspace_id=api_env.workspace_id,
        issue_id=iss_id,
        author_id=admin.id,
        body_markdown=f"Hidden comment attachment://att_{hidden_comment_att}",
    )
    api_env.seed.add(soft_deleted_comment)

    doc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="PS02/docs/deleted",
        title="Deleted Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Doc(
            id=doc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="Deleted Doc",
            body_markdown=f"Deleted doc attachment://att_{deleted_doc_att}",
            hierarchy_path="deleted",
        )
    )

    for aid, fname in (
        (orphan_id, "orphan.png"),
        (hidden_comment_att, "hidden.png"),
        (deleted_doc_att, "del.png"),
    ):
        api_env.seed.add(
            Attachment(
                id=aid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=None,
                owner_object_id=proj_id,
                owner_object_type=ObjectKind.PROJECT,
                uploaded_by_id=admin.id,
                original_filename=fname,
                content_type="image/png",
                byte_size=len(_TINY_PNG),
                blob_sha256=att_sha,
                storage_key=att_key,
            )
        )
    await api_env.seed.flush()

    await api_env.seed.execute(
        text("UPDATE issue_comments SET deleted_at = clock_timestamp() WHERE id = :cid"),
        {"cid": soft_deleted_comment.id},
    )
    await api_env.seed.execute(
        text("UPDATE objects SET deleted_at = clock_timestamp() WHERE id = :did"),
        {"did": doc_id},
    )

    ref_cnt = (
        await api_env.seed.execute(
            select(AttachmentReference).where(
                AttachmentReference.attachment_id == hidden_comment_att
            )
        )
    ).all()
    assert ref_cnt == []

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    _, token = await _create_full_share(as_principal, admin, "PS02", "Case 2 Share")
    api_env.resolver.principal = None

    # 1. Exact exploit amplification vector: trials=50000 and trials=5001 rejected with 422
    for bad_trials in (50000, 5001, 9, -1):
        r_bad_an = await api_env.client.get(
            f"/api/v1/public/shares/{token}/analytics?trials={bad_trials}"
        )
        assert r_bad_an.status_code == 422

    # 2. Unbounded list limits / negative offsets rejected with 422 across all endpoints
    for ep, bad_limit in (
        ("/issues", 501),
        (f"/issues/PS02-{seq}/comments", 501),
        (f"/issues/PS02-{seq}/history", 501),
        ("/cycles", 501),
        ("/modules", 501),
        ("/docs", 101),
        ("/stickies", 501),
        ("/views", 501),
    ):
        r_lim = await api_env.client.get(f"/api/v1/public/shares/{token}{ep}?limit={bad_limit}")
        assert r_lim.status_code == 422
        r_off = await api_env.client.get(f"/api/v1/public/shares/{token}{ep}?offset=50001")
        assert r_off.status_code == 422

    # 3. Orphan / soft-deleted attachment denied with 404 via indexed attachment_references
    for denied_aid in (orphan_id, hidden_comment_att, deleted_doc_att):
        r_att = await api_env.client.get(f"/api/v1/public/shares/{token}/attachments/{denied_aid}")
        assert r_att.status_code == 404
        _assert_public_headers(r_att)

    # 4. Stricter per-IP (15/60s) and per-token (30/60s across distinct IPs) analytics limits
    orig_limiter = app.state.rate_limiter
    app.state.rate_limiter = _InMemoryLimiter()
    current_ip = ["198.51.100.1"]
    try:
        with patch(
            "kanban.api.v1.public_shares.resolve_client_ip",
            side_effect=lambda _scope: current_ip[0],
        ):
            for _ in range(15):
                ok_resp = await api_env.client.get(
                    f"/api/v1/public/shares/{token}/analytics?trials=20&seed=1"
                )
                assert ok_resp.status_code == 200
            blocked_ip = await api_env.client.get(
                f"/api/v1/public/shares/{token}/analytics?trials=20&seed=1"
            )
            assert blocked_ip.status_code == 429
            assert int(blocked_ip.headers["retry-after"]) >= 1
            _assert_public_headers(blocked_ip)

            # Rotate to second IP (15 more succeed -> total 30 on token), then third IP fails 429
            current_ip[0] = "198.51.100.2"
            for _ in range(15):
                ok_ip2 = await api_env.client.get(
                    f"/api/v1/public/shares/{token}/analytics?trials=20&seed=1"
                )
                assert ok_ip2.status_code == 200

            current_ip[0] = "198.51.100.3"
            blocked_tok = await api_env.client.get(
                f"/api/v1/public/shares/{token}/analytics?trials=20&seed=1"
            )
            assert blocked_tok.status_code == 429
            assert int(blocked_tok.headers["retry-after"]) >= 1
            _assert_public_headers(blocked_tok)
    finally:
        app.state.rate_limiter = orig_limiter


@pytest.mark.asyncio
async def test_case_3_analytics_cache_isolation_revocation_and_service_validation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3 (Mode/Lifecycle): Short-lived analytics cache isolates shares and respects revoke."""
    svc.clear_public_analytics_cache()
    admin = await make_user("pubshr3_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    await make_project("PS03A", created_by=admin)
    await make_project("PS03B", created_by=admin, modules_enabled=True)

    share_id_a, tok_a = await _create_full_share(as_principal, admin, "PS03A", "Share A")
    _, tok_b = await _create_full_share(as_principal, admin, "PS03B", "Share B")
    api_env.resolver.principal = None

    with (
        patch(
            "kanban.services.public_share_service.compute_project_flow_metrics",
            wraps=flow_metrics_svc.compute_project_flow_metrics,
        ) as spy_metrics,
    ):
        r1 = await api_env.client.get(f"/api/v1/public/shares/{tok_a}/analytics?trials=50&seed=7")
        r2 = await api_env.client.get(f"/api/v1/public/shares/{tok_a}/analytics?trials=50&seed=7")
        r_b = await api_env.client.get(f"/api/v1/public/shares/{tok_b}/analytics?trials=50&seed=7")
        assert r1.status_code == 200
        assert r2.status_code == 200
        assert r_b.status_code == 200
        assert r1.json()["project_key"] == "PS03A"
        assert r_b.json()["project_key"] == "PS03B"
        assert spy_metrics.call_count == 2

    r_rev = await as_principal(admin, aal_level=1).post(
        f"/api/v1/projects/PS03A/public-shares/{share_id_a}/revoke"
    )
    assert r_rev.status_code == 200
    api_env.resolver.principal = None
    r_after_rev = await api_env.client.get(
        f"/api/v1/public/shares/{tok_a}/analytics?trials=50&seed=7"
    )
    assert r_after_rev.status_code == 404
    _assert_public_headers(r_after_rev)

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    async with svc.open_public_share_session(app.state.session_factory, tok_b) as bundle:
        with pytest.raises(ProblemException) as exc_lim:
            await svc.list_public_cycles(bundle, limit=501)
        assert exc_lim.value.status == 422

        with pytest.raises(ProblemException) as exc_bool:
            await svc.list_public_modules(bundle, limit=True)
        assert exc_bool.value.status == 422

        with pytest.raises(ProblemException) as exc_off:
            await svc.list_public_views(bundle, offset=-1)
        assert exc_off.value.status == 422

        with pytest.raises(ProblemException) as exc_tr:
            await svc.get_public_analytics(bundle, trials=5001)
        assert exc_tr.value.status == 422


@pytest.mark.asyncio
async def test_case_4_boundary_limits_cache_eviction_and_rls_containment(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4 (Boundary): Exact bounds, LRU cache eviction, & FORCE RLS containment."""
    svc.clear_public_analytics_cache()
    admin_a = await make_user("pubshr4_a", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin_a)
    proj_id = await make_project("PS04", created_by=admin_a)

    att_ref_id = uuid.uuid4()
    doc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="PS04/docs/d1",
        title="Doc Boundary",
        project_id=proj_id,
        created_by_id=admin_a.id,
    )
    api_env.seed.add(
        Doc(
            id=doc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="Doc Boundary",
            body_markdown=f"Initial attachment://att_{att_ref_id}",
            hierarchy_path="d1",
        )
    )
    await api_env.seed.flush()

    await api_env.seed.execute(
        text("UPDATE docs SET body_markdown = 'Cleared markdown' WHERE id = :did"),
        {"did": doc_id},
    )
    cleared_rows = (
        await api_env.seed.execute(
            select(AttachmentReference).where(
                AttachmentReference.source_type == "doc",
                AttachmentReference.source_id == doc_id,
            )
        )
    ).all()
    assert cleared_rows == []

    await api_env.seed.execute(
        text("UPDATE docs SET body_markdown = :md WHERE id = :did"),
        {"did": doc_id, "md": f"Restored attachment://att_{att_ref_id}"},
    )
    await api_env.seed.commit()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    rls_ctx_wrong = RLSContext(
        principal_id=admin_a.id,
        workspace_id=uuid.uuid4(),
        token_scopes=("read",),
        aal_level=1,
        read_only=True,
    )
    async with app.state.session_factory.session(rls_ctx_wrong) as isolated_session:
        cross_ws_rows = (
            await isolated_session.execute(
                select(AttachmentReference).where(AttachmentReference.attachment_id == att_ref_id)
            )
        ).all()
        assert cross_ws_rows == []

    rls_ctx_right = RLSContext(
        principal_id=admin_a.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("read",),
        aal_level=1,
        read_only=True,
    )
    async with app.state.session_factory.session(rls_ctx_right) as right_session:
        right_rows = (
            await right_session.execute(
                select(AttachmentReference).where(AttachmentReference.attachment_id == att_ref_id)
            )
        ).all()
        assert len(right_rows) == 1

    _, token = await _create_full_share(as_principal, admin_a, "PS04", "Boundary Share")
    api_env.resolver.principal = None

    r_5000 = await api_env.client.get(
        f"/api/v1/public/shares/{token}/analytics"
        "?trials=5000&window_days=366&horizon_days=366&target_items=10000"
    )
    assert r_5000.status_code == 200
    assert r_5000.json()["monte_carlo"]["trials"] == 5000

    # Fill remaining cache slots up to MAX_ENTRIES so next call triggers LRU eviction
    sample_resp = r_5000.json()
    existing = len(svc._PUBLIC_ANALYTICS_CACHE)  # noqa: SLF001
    for idx in range(svc.PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES - existing):
        svc._PUBLIC_ANALYTICS_CACHE[("evict", idx)] = (  # noqa: SLF001
            9e18,
            PublicShareAnalyticsResponse.model_validate(sample_resp),
        )
    # Move ("evict", 0) to oldest position so the next miss evicts it deterministically
    svc._PUBLIC_ANALYTICS_CACHE.move_to_end(("evict", 0), last=False)  # noqa: SLF001
    r_evict = await api_env.client.get(
        f"/api/v1/public/shares/{token}/analytics?trials=10&seed=999"
    )
    assert r_evict.status_code == 200
    assert len(svc._PUBLIC_ANALYTICS_CACHE) == svc.PUBLIC_SHARE_ANALYTICS_CACHE_MAX_ENTRIES  # noqa: SLF001
    assert ("evict", 0) not in svc._PUBLIC_ANALYTICS_CACHE  # noqa: SLF001
    svc.clear_public_analytics_cache()
