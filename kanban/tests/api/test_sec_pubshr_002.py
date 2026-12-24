# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-002 (KAN-783).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): active project, issues (with active parent,
   cycle, module), comments, history, docs, stickies, views, analytics, and attachments remain
   fully accessible with unchanged response DTO shapes and security headers.
2. Exploit / Bypass Closure (SEC-PUBSHR-002 Negative Security Invariant): archived entities
   (issues, parent issues, cycles, modules, docs, pages, stickies, saved views, analytics points,
   attached & unattached attachments including pages under an archived doc) and archived projects
   are fail-closed rejected/filtered across every public share endpoint and
   kb_auth.resolve_public_share_token.
3. Environment & Mode Compatibility Parity: restoring archived_at = NULL restores access; direct
   calls to kb_auth.resolve_public_share_token as kanban_app and open_public_share_session reject
   archived projects even when analytics cache was previously populated.
4. Resource, Concurrency & Boundary Limits: mixed active/archived cycle & module GROUP BY counts,
   history cycle name scrubbing when target cycle is archived, and FORCE RLS isolation under
   non-superuser kanban_app.
"""

from __future__ import annotations

import base64
import hashlib
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from database.models import (
    Attachment,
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
from kanban.attachments.storage import LocalFilesystemBlobStore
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


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP factor for AAL2 admin share creation."""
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
) -> str:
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
    return _extract_token(resp.json())


async def _seed_mixed_prose_surfaces(
    api_env: ApiEnv,
    admin: SeededUser,
    proj_id: uuid.UUID,
    att_ids: dict[str, uuid.UUID],
) -> list[uuid.UUID]:
    """Seed active & archived docs, pages, stickies, and saved views; return archived IDs."""
    doc_live = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="ARC1/docs/live",
        title="Live Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    doc_arch = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="ARC1/docs/arch",
        title="Archived Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Doc(
            id=doc_live,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="Live Doc",
            body_markdown=f"Live doc attachment://att_{att_ids['live_doc']}",
            hierarchy_path="live",
        )
    )
    api_env.seed.add(
        Doc(
            id=doc_arch,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="Archived Doc",
            body_markdown=f"Archived doc attachment://att_{att_ids['arch_doc']}",
            hierarchy_path="arch",
        )
    )
    page_live = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="ARC1/docs/live/p1",
        title="Live Page",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    page_arch = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="ARC1/docs/live/p2",
        title="Archived Page",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    page_under_arch_doc = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="ARC1/docs/arch/p1",
        title="Child Of Archived Doc",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Page(
            id=page_live,
            workspace_id=api_env.workspace_id,
            doc_id=doc_live,
            title="Live Page",
            body_markdown="Live page body",
            hierarchy_path="live.p1",
        )
    )
    api_env.seed.add(
        Page(
            id=page_arch,
            workspace_id=api_env.workspace_id,
            doc_id=doc_live,
            title="Archived Page",
            body_markdown=f"Archived page attachment://att_{att_ids['arch_page']}",
            hierarchy_path="live.p2",
        )
    )
    api_env.seed.add(
        Page(
            id=page_under_arch_doc,
            workspace_id=api_env.workspace_id,
            doc_id=doc_arch,
            title="Child Of Archived Doc",
            body_markdown=f"Hidden parent attachment://att_{att_ids['arch_parent_doc_page']}",
            hierarchy_path="arch.p1",
        )
    )
    stk_live = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="sticky",
        key="ARC1/stickies/live",
        title="Live Sticky",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    stk_arch = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="sticky",
        key="ARC1/stickies/arch",
        title="Archived Sticky",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Sticky(
            id=stk_live,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            body_markdown=f"Live sticky attachment://att_{att_ids['live_sticky']}",
            sort_rank="0|h00001:",
        )
    )
    api_env.seed.add(
        Sticky(
            id=stk_arch,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            body_markdown=f"Archived sticky attachment://att_{att_ids['arch_sticky']}",
            sort_rank="0|h00002:",
        )
    )
    vw_live = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="ARC1/views/live",
        title="Live View",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    vw_arch = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="ARC1/views/arch",
        title="Archived View",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        View(
            id=vw_live,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=admin.id,
            visibility="project",
            name="Live View",
            layout=ViewLayout.LIST,
            sort_rank="0|h00001:",
        )
    )
    api_env.seed.add(
        View(
            id=vw_arch,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=admin.id,
            visibility="project",
            name="Archived View",
            layout=ViewLayout.LIST,
            sort_rank="0|h00002:",
        )
    )
    return [doc_arch, page_arch, stk_arch, vw_arch]


async def _seed_mixed_archive_project(
    api_env: ApiEnv,
    admin: SeededUser,
    proj_id: uuid.UUID,
    blob_store: LocalFilesystemBlobStore,
) -> dict[str, Any]:
    """Seed paired active and archived entities across every public share surface."""
    att_key, att_sha = blob_store.store(_TINY_PNG)
    st_open = (
        await api_env.seed.execute(
            text(
                "SELECT id FROM workflow_states "
                "WHERE project_id = :pid AND state_group = 'started' LIMIT 1"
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

    cyc_live = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="cycle",
        key="ARC1/cycles/live",
        title="Live Cycle",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    cyc_arch = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="cycle",
        key="ARC1/cycles/arch",
        title="Archived Cycle",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Cycle(id=cyc_live, workspace_id=api_env.workspace_id, project_id=proj_id, name="Live Cycle")
    )
    api_env.seed.add(
        Cycle(
            id=cyc_arch,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Archived Cycle",
        )
    )

    mod_live = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="module",
        key="ARC1/modules/live",
        title="Live Module",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    mod_arch = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="module",
        key="ARC1/modules/arch",
        title="Archived Module",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    api_env.seed.add(
        Module(
            id=mod_live,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Live Module",
        )
    )
    api_env.seed.add(
        Module(
            id=mod_arch,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Archived Module",
        )
    )
    await api_env.seed.flush()

    # Attachment UUIDs: active vs archived across surfaces
    att_ids = {
        "live_attached": uuid.uuid4(),
        "arch_attached": uuid.uuid4(),
        "live_desc": uuid.uuid4(),
        "arch_desc": uuid.uuid4(),
        "arch_comment": uuid.uuid4(),
        "live_doc": uuid.uuid4(),
        "arch_doc": uuid.uuid4(),
        "arch_page": uuid.uuid4(),
        "arch_parent_doc_page": uuid.uuid4(),
        "live_sticky": uuid.uuid4(),
        "arch_sticky": uuid.uuid4(),
    }

    # Issues:
    # - seq1 (ARC1-1): archived parent issue (attached + desc attachment)
    # - seq2 (ARC1-2): live child of ARC1-1, in cyc_live & [mod_live, mod_arch] (open WIP)
    # - seq3 (ARC1-3): live child of ARC1-4 (archived cycle link? wait: linked to cyc_arch)
    # - seq4 (ARC1-4): archived issue (in cyc_live & mod_live, completed)
    seq1 = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()
    seq2 = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()
    seq3 = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()

    iss_arch_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key=f"ARC1-{seq1}",
        title="Archived Secret Issue",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    iss_live_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key=f"ARC1-{seq2}",
        title="Live Public Issue",
        project_id=proj_id,
        created_by_id=admin.id,
    )
    iss_live_archcyc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key=f"ARC1-{seq3}",
        title="Live Issue On Archived Cycle",
        project_id=proj_id,
        created_by_id=admin.id,
    )

    api_env.seed.add(
        Issue(
            id=iss_arch_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq1,
            summary="Archived Secret Issue",
            description_markdown=f"Archived secret ref attachment://att_{att_ids['arch_desc']}",
            state_id=st_done,
            priority_id=pr_id,
            created_by_id=admin.id,
            original_created_by_id=admin.id,
            cycle_id=cyc_live,
            ancestry_path=str(seq1),
            board_rank="0|h00001:",
        )
    )
    api_env.seed.add(
        Issue(
            id=iss_live_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq2,
            summary="Live Public Issue",
            description_markdown=(
                f"Live desc attachment://att_{att_ids['live_desc']} "
                f"![att](attachment://att_{att_ids['live_attached']})"
            ),
            state_id=st_open,
            priority_id=pr_id,
            created_by_id=admin.id,
            original_created_by_id=admin.id,
            parent_issue_id=iss_arch_id,
            cycle_id=cyc_live,
            ancestry_path=f"{seq1}.{seq2}",
            board_rank="0|h00002:",
        )
    )
    api_env.seed.add(
        Issue(
            id=iss_live_archcyc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq3,
            summary="Live Issue On Archived Cycle",
            description_markdown="Live body",
            state_id=st_done,
            priority_id=pr_id,
            created_by_id=admin.id,
            original_created_by_id=admin.id,
            cycle_id=cyc_arch,
            ancestry_path=str(seq3),
            board_rank="0|h00003:",
        )
    )
    await api_env.seed.flush()

    api_env.seed.add(
        IssueModule(workspace_id=api_env.workspace_id, issue_id=iss_live_id, module_id=mod_live)
    )
    api_env.seed.add(
        IssueModule(workspace_id=api_env.workspace_id, issue_id=iss_live_id, module_id=mod_arch)
    )
    api_env.seed.add(
        IssueModule(workspace_id=api_env.workspace_id, issue_id=iss_arch_id, module_id=mod_live)
    )

    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=iss_live_id,
            author_id=admin.id,
            body_markdown="Live public comment",
        )
    )
    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=iss_arch_id,
            author_id=admin.id,
            body_markdown=f"Archived issue comment attachment://att_{att_ids['arch_comment']}",
        )
    )

    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=iss_live_id,
        actor_principal_id=admin.id,
        event_type=ActivityEventType.ISSUE_CYCLE_CHANGED,
        payload={"from_cycle_id": str(cyc_live), "to_cycle_id": str(cyc_arch)},
    )

    archived_objs = [iss_arch_id, cyc_arch, mod_arch]
    archived_objs.extend(await _seed_mixed_prose_surfaces(api_env, admin, proj_id, att_ids))

    for label, aid in att_ids.items():
        fk = None
        if label == "live_attached":
            fk = iss_live_id
        elif label == "arch_attached":
            fk = iss_arch_id
        api_env.seed.add(
            Attachment(
                id=aid,
                workspace_id=api_env.workspace_id,
                project_id=proj_id,
                issue_id=fk,
                owner_object_id=fk if fk is not None else proj_id,
                owner_object_type=ObjectKind.ISSUE if fk is not None else ObjectKind.PROJECT,
                uploaded_by_id=admin.id,
                original_filename=f"{label}.png",
                content_type="image/png",
                byte_size=len(_TINY_PNG),
                blob_sha256=att_sha,
                storage_key=att_key,
            )
        )
    await api_env.seed.flush()

    # Mark one entity of every type archived
    await api_env.seed.execute(
        text("UPDATE objects SET archived_at = clock_timestamp() WHERE id = ANY(:ids)"),
        {"ids": archived_objs},
    )

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()
    return {
        "att_ids": att_ids,
        "live_key": f"ARC1-{seq2}",
        "arch_key": f"ARC1-{seq1}",
        "live_archcyc_key": f"ARC1-{seq3}",
    }


@pytest.mark.asyncio
async def _assert_archived_lists_and_attachments(
    client: httpx.AsyncClient,
    token: str,
    seeded: dict[str, Any],
    att_ids: dict[str, uuid.UUID],
) -> None:
    """Assert list endpoints, analytics, and attachments exclude archived entities."""
    r_cyc = await client.get(f"/api/v1/public/shares/{token}/cycles")
    assert r_cyc.status_code == 200
    assert [c["name"] for c in r_cyc.json()["items"]] == ["Live Cycle"]
    assert r_cyc.json()["items"][0]["issue_count"] == 1
    assert r_cyc.json()["items"][0]["completed_count"] == 0

    r_mod = await client.get(f"/api/v1/public/shares/{token}/modules")
    assert r_mod.status_code == 200
    assert [m["name"] for m in r_mod.json()["items"]] == ["Live Module"]
    assert r_mod.json()["items"][0]["issue_count"] == 1
    assert r_mod.json()["items"][0]["completed_count"] == 0

    r_doc = await client.get(f"/api/v1/public/shares/{token}/docs")
    assert r_doc.status_code == 200
    assert [d["title"] for d in r_doc.json()["items"]] == ["Live Doc"]
    assert [p["title"] for p in r_doc.json()["items"][0]["pages"]] == ["Live Page"]

    r_stk = await client.get(f"/api/v1/public/shares/{token}/stickies")
    assert r_stk.status_code == 200
    assert len(r_stk.json()["items"]) == 1

    r_vw = await client.get(f"/api/v1/public/shares/{token}/views")
    assert r_vw.status_code == 200
    assert [v["name"] for v in r_vw.json()["items"]] == ["Live View"]

    r_an = await client.get(f"/api/v1/public/shares/{token}/analytics?trials=20&seed=11")
    assert r_an.status_code == 200
    assert seeded["arch_key"] not in r_an.text
    wip_keys = {i["issue_key"] for i in r_an.json()["aging_wip"]["active_issues"]}
    assert seeded["live_key"] in wip_keys
    assert [p["issue_key"] for p in r_an.json()["cycle_lead_time"]["points"]] == [
        seeded["live_archcyc_key"]
    ]

    for live_label in ("live_attached", "live_desc", "live_doc", "live_sticky"):
        assert (
            await client.get(f"/api/v1/public/shares/{token}/attachments/{att_ids[live_label]}")
        ).status_code == 200

    for arch_label in (
        "arch_attached",
        "arch_desc",
        "arch_comment",
        "arch_doc",
        "arch_page",
        "arch_parent_doc_page",
        "arch_sticky",
    ):
        r_denied = await client.get(
            f"/api/v1/public/shares/{token}/attachments/{att_ids[arch_label]}"
        )
        assert r_denied.status_code == 404
        _assert_public_headers(r_denied)


@pytest.mark.asyncio
async def test_case_1_and_2_active_non_regression_and_archived_entity_containment(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Cases 1 & 2: Active public data works; archived entities & projects return 404."""
    svc.clear_public_analytics_cache()
    admin = await make_user("pubshr2_sec_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("ARC1", created_by=admin, modules_enabled=True)

    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_sec002")
    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    app.state.attachment_blob_store = blob_store
    seeded = await _seed_mixed_archive_project(api_env, admin, proj_id, blob_store)
    att_ids: dict[str, uuid.UUID] = seeded["att_ids"]

    token = await _create_full_share(as_principal, admin, "ARC1", "Archive Test Share")
    api_env.resolver.principal = None

    # 1. Active happy-path assertions + archived redaction checks
    r_issues = await api_env.client.get(f"/api/v1/public/shares/{token}/issues")
    assert r_issues.status_code == 200
    _assert_public_headers(r_issues)
    issue_map = {item["key"]: item for item in r_issues.json()["items"]}
    assert set(issue_map.keys()) == {seeded["live_key"], seeded["live_archcyc_key"]}
    live_item = issue_map[seeded["live_key"]]
    assert live_item["parent_issue_key"] is None  # archived parent redacted
    assert live_item["cycle_name"] == "Live Cycle"
    assert live_item["module_names"] == ["Live Module"]
    assert issue_map[seeded["live_archcyc_key"]]["cycle_name"] is None

    # Direct lookup of archived issue key -> 404 across issue, comments, history
    for suffix in ("", "/comments", "/history"):
        r_arch = await api_env.client.get(
            f"/api/v1/public/shares/{token}/issues/{seeded['arch_key']}{suffix}"
        )
        assert r_arch.status_code == 404
        _assert_public_headers(r_arch)

    # Live issue comments + history work; archived cycle name omitted from history summary
    r_com = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues/{seeded['live_key']}/comments"
    )
    assert r_com.status_code == 200
    assert [c["body_markdown"] for c in r_com.json()["items"]] == ["Live public comment"]

    r_hist = await api_env.client.get(
        f"/api/v1/public/shares/{token}/issues/{seeded['live_key']}/history"
    )
    assert r_hist.status_code == 200
    cyc_events = [h for h in r_hist.json()["items"] if h["event_type"] == "ISSUE_CYCLE_CHANGED"]
    assert cyc_events[0]["summary_fields"]["from_cycle"] == "Live Cycle"
    assert cyc_events[0]["summary_fields"]["to_cycle"] is None

    await _assert_archived_lists_and_attachments(api_env.client, token, seeded, att_ids)

    # 2. Archiving the ENTIRE project immediately closes every public endpoint + analytics cache
    await api_env.seed.execute(
        text("UPDATE objects SET archived_at = clock_timestamp() WHERE id = :pid"),
        {"pid": proj_id},
    )
    await api_env.seed.commit()

    for ep in (
        "",
        "/issues",
        f"/issues/{seeded['live_key']}",
        f"/issues/{seeded['live_key']}/comments",
        f"/issues/{seeded['live_key']}/history",
        "/cycles",
        "/modules",
        "/docs",
        "/stickies",
        "/views",
        "/analytics?trials=20&seed=11",
        f"/attachments/{att_ids['live_attached']}",
    ):
        resp = await api_env.client.get(f"/api/v1/public/shares/{token}{ep}")
        assert resp.status_code == 404
        _assert_public_headers(resp)


@pytest.mark.asyncio
async def test_case_3_and_4_rpc_rls_enforcement_unarchive_parity_and_boundaries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cases 3 & 4: Direct kb_auth RPC + open_public_share_session under kanban_app & unarchive."""
    svc.clear_public_analytics_cache()
    admin = await make_user("pubshr2_rpc_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    proj_id = await make_project("ARC2", created_by=admin, modules_enabled=True)
    token = await _create_full_share(as_principal, admin, "ARC2", "Project Archive Share")
    token_digest = hashlib.sha256(token.encode("utf-8")).digest()

    app = api_env.client._transport.app  # type: ignore[attr-defined]  # noqa: SLF001
    lookup_ctx = RLSContext(
        principal_id=uuid.UUID(int=0),
        workspace_id=uuid.UUID(int=0),
        token_scopes=("auth",),
        aal_level=1,
        read_only=True,
    )

    # Active project resolves via SECURITY DEFINER RPC as non-superuser kanban_app
    async with app.state.session_factory.session(lookup_ctx) as s_active:
        row_live = (
            await s_active.execute(
                text("SELECT id, project_id FROM kb_auth.resolve_public_share_token(:d)"),
                {"d": token_digest},
            )
        ).first()
        assert row_live is not None
        assert row_live[1] == proj_id

    # Archive project -> RPC returns None and open_public_share_session raises 404
    await api_env.seed.execute(
        text("UPDATE objects SET archived_at = clock_timestamp() WHERE id = :pid"),
        {"pid": proj_id},
    )
    await api_env.seed.commit()

    async with app.state.session_factory.session(lookup_ctx) as s_arch:
        row_arch = (
            await s_arch.execute(
                text("SELECT id FROM kb_auth.resolve_public_share_token(:d)"),
                {"d": token_digest},
            )
        ).first()
        assert row_arch is None

    with pytest.raises(ProblemException) as exc_info:
        async with svc.open_public_share_session(app.state.session_factory, token):
            pass
    assert exc_info.value.status == 404

    # Restore archived_at = NULL -> public share access cleanly resumes
    await api_env.seed.execute(
        text("UPDATE objects SET archived_at = NULL WHERE id = :pid"),
        {"pid": proj_id},
    )
    await api_env.seed.commit()

    api_env.resolver.principal = None
    r_restored = await api_env.client.get(f"/api/v1/public/shares/{token}")
    assert r_restored.status_code == 200
    assert r_restored.json()["project"]["identifier"] == "ARC2"
