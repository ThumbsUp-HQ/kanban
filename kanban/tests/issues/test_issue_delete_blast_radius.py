"""KAN-927: Issue delete blast radius comment parity and humanized summary_text tests."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

import pytest

from database.models import LinkKind, ObjectKind, ObjectLink
from kanban.tests.security.helpers import add_role_binding, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


async def _make_link(  # noqa: PLR0913, PLR0917
    seed: AsyncSession,
    ws_id: uuid.UUID,
    source_id: uuid.UUID,
    source_key: str,
    target_id: uuid.UUID,
    target_key: str,
    creator_id: uuid.UUID,
    link_type: LinkKind = LinkKind.RELATES_TO,
) -> uuid.UUID:
    """Create an ACTIVE link row directly in the seed session."""
    link_id = uuid.uuid4()
    seed.add(
        ObjectLink(
            id=link_id,
            workspace_id=ws_id,
            source_id=source_id,
            source_type=ObjectKind.ISSUE,
            target_id=target_id,
            target_type=ObjectKind.ISSUE,
            link_type=link_type,
            link_state="ACTIVE",
            source_key_snapshot=source_key,
            target_key_snapshot=target_key,
            created_by_id=creator_id,
        )
    )
    await seed.commit()
    return link_id


async def test_kan927_comment_count_parity_and_singular_humanized_copy(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Delete preview matches Activity comments count and avoids object_links jargon."""
    admin = await make_user("k927_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("K927A", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    parent_resp = await client.post(
        "/api/v1/projects/K927A/issues",
        json={"summary": "Parent work item", "description_markdown": "Desc"},
    )
    assert parent_resp.status_code == 201
    parent_key = parent_resp.json()["key"]
    parent_id = uuid.UUID(parent_resp.json()["id"])

    child_resp = await client.post(
        "/api/v1/projects/K927A/issues",
        json={"summary": "Single child item", "parent": parent_key},
    )
    assert child_resp.status_code == 201

    other_resp = await client.post(
        "/api/v1/projects/K927A/issues",
        json={"summary": "Inbound source item"},
    )
    assert other_resp.status_code == 201
    await _make_link(
        seed=api_env.seed,
        ws_id=api_env.workspace_id,
        source_id=uuid.UUID(other_resp.json()["id"]),
        source_key=other_resp.json()["key"],
        target_id=parent_id,
        target_key=parent_key,
        creator_id=admin.id,
    )

    comment_resp = await client.post(
        f"/api/v1/issues/{parent_key}/comments",
        json={"body_markdown": "First active comment"},
    )
    assert comment_resp.status_code == 201

    activity_resp = await client.get(f"/api/v1/issues/{parent_key}/activity?tab=comments")
    assert activity_resp.status_code == 200
    activity_comment_count = activity_resp.json()["counts"]["comments"]
    assert activity_comment_count == 1

    preview_resp = await client.get(f"/api/v1/issues/{parent_key}/delete-preview")
    assert preview_resp.status_code == 200
    preview = preview_resp.json()
    assert preview["comments"] == 1
    assert preview["comments"] == activity_comment_count
    assert preview["sub_issues_unparented"] == 1
    assert preview["inbound_links_flagged"] == 1
    assert preview["summary_text"] == "1 child work item unparented, 1 inbound link will be flagged"
    assert "object_link" not in preview["summary_text"]
    assert "sub-issue" not in preview["summary_text"]


async def test_kan927_edited_and_deleted_comments_do_not_double_count(
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Editing a comment keeps count at 1; deleting it drops count to 0 and rotates blast_hash."""
    admin = await make_user("k927_edit_admin", workspace_role="WORKSPACE_ADMIN")
    await make_project("K927B", created_by=admin, roles={admin: "PROJECT_ADMIN"})
    client = as_principal(admin)

    issue_resp = await client.post(
        "/api/v1/projects/K927B/issues",
        json={"summary": "Comment lifecycle item"},
    )
    assert issue_resp.status_code == 201
    issue_key = issue_resp.json()["key"]

    before_preview = (await client.get(f"/api/v1/issues/{issue_key}/delete-preview")).json()
    assert before_preview["comments"] == 0
    assert (
        before_preview["summary_text"]
        == "0 child work items unparented, 0 inbound links will be flagged"
    )

    c1_resp = await client.post(
        f"/api/v1/issues/{issue_key}/comments",
        json={"body_markdown": "Initial comment"},
    )
    assert c1_resp.status_code == 201
    c1_id = c1_resp.json()["id"]
    c1_etag = c1_resp.headers["ETag"]

    after_create = (await client.get(f"/api/v1/issues/{issue_key}/delete-preview")).json()
    assert after_create["comments"] == 1
    assert after_create["blast_hash"] != before_preview["blast_hash"]

    edit_resp = await client.patch(
        f"/api/v1/comments/{c1_id}",
        headers={"If-Match": c1_etag},
        json={"body_markdown": "Edited comment body"},
    )
    assert edit_resp.status_code == 200

    after_edit = (await client.get(f"/api/v1/issues/{issue_key}/delete-preview")).json()
    assert after_edit["comments"] == 1
    assert after_edit["blast_hash"] == after_create["blast_hash"]

    del_resp = await client.delete(f"/api/v1/comments/{c1_id}")
    assert del_resp.status_code in (200, 204)

    after_delete = (await client.get(f"/api/v1/issues/{issue_key}/delete-preview")).json()
    assert after_delete["comments"] == 0
    assert after_delete["blast_hash"] == before_preview["blast_hash"]


async def test_kan927_rls_non_superuser_comment_count_and_plural_summary(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Under non-superuser kanban_app RLS, delete preview counts active comments accurately."""
    admin = await make_user("k927_rls_admin", workspace_role="WORKSPACE_ADMIN")
    deleter = await make_user("k927_rls_deleter")
    proj_id = await make_project("K927C", created_by=admin, roles={admin: "PROJECT_ADMIN"})

    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        deleter.id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_id,
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    admin_client = as_principal(admin)
    parent_resp = await admin_client.post(
        "/api/v1/projects/K927C/issues",
        json={"summary": "RLS parent"},
    )
    assert parent_resp.status_code == 201
    parent_key = parent_resp.json()["key"]
    parent_id = uuid.UUID(parent_resp.json()["id"])

    for idx in range(2):
        r_child = await admin_client.post(
            "/api/v1/projects/K927C/issues",
            json={"summary": f"Child {idx + 1}", "parent": parent_key},
        )
        assert r_child.status_code == 201

    for idx in range(2):
        r_in = await admin_client.post(
            "/api/v1/projects/K927C/issues",
            json={"summary": f"Inbound {idx + 1}"},
        )
        assert r_in.status_code == 201
        await _make_link(
            seed=api_env.seed,
            ws_id=api_env.workspace_id,
            source_id=uuid.UUID(r_in.json()["id"]),
            source_key=r_in.json()["key"],
            target_id=parent_id,
            target_key=parent_key,
            creator_id=admin.id,
        )

    for idx in range(2):
        r_comment = await admin_client.post(
            f"/api/v1/issues/{parent_key}/comments",
            json={"body_markdown": f"Active comment {idx + 1}"},
        )
        assert r_comment.status_code == 201

    deleter_client = as_principal(deleter)
    preview_resp = await deleter_client.get(f"/api/v1/issues/{parent_key}/delete-preview")
    assert preview_resp.status_code == 200
    preview = preview_resp.json()
    assert preview["comments"] == 2
    assert preview["sub_issues_unparented"] == 2
    assert preview["inbound_links_flagged"] == 2
    assert (
        preview["summary_text"] == "2 child work items unparented, 2 inbound links will be flagged"
    )
    assert "object_link" not in preview["summary_text"]
    assert "sub-issue" not in preview["summary_text"]
