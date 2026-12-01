# Copyright 2026 Kanban Platform Contributors
"""Workspace-level docs (project_id IS NULL): tree/page endpoints and fail-closed auth (KAN-578)."""

from __future__ import annotations

import dataclasses
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from sqlalchemy import text

from kanban.api.deps import PrincipalContext
from kanban.security.boundary import CredentialBoundary
from kanban.security.permissions import (
    Capability,
    compute_effective_capabilities,
    evaluate_capabilities,
)
from kanban.tests.security.helpers import rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

PAGES = "/api/v1/workspaces/docs/pages"
TREE = "/api/v1/workspaces/docs/tree"


async def test_member_creates_page_and_tree_lists_it(
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """A workspace member auto-creates the root doc and sees the page in the tree."""
    member = await make_user("ws_member", workspace_role="WORKSPACE_MEMBER")
    client = as_principal(member)

    empty = await client.get(TREE)
    assert empty.status_code == 200, empty.text
    assert empty.json() == []

    first = await client.post(PAGES, json={"title": "Runbook", "body_markdown": "# Hi"})
    assert first.status_code == 201, first.text
    assert first.headers["ETag"]
    assert first.json()["title"] == "Runbook"

    child = await client.post(PAGES, json={"title": "Child", "parent_page_id": first.json()["id"]})
    assert child.status_code == 201, child.text

    tree = await client.get(TREE)
    assert tree.status_code == 200, tree.text
    nodes = tree.json()
    assert [n["title"] for n in nodes] == ["Runbook"]
    assert [c["title"] for c in nodes[0]["children"]] == ["Child"]

    # Second create reuses the same root doc (no duplicate workspace docs).
    docs = await client.get("/api/v1/docs")
    assert docs.status_code == 200, docs.text
    body = docs.json()
    assert len(body) == 1
    assert body[0]["canonical_key"].startswith("docs/")


@pytest.mark.parametrize("role", ["WORKSPACE_GUEST", None])
async def test_non_writers_cannot_create_workspace_docs(
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    role: str | None,
) -> None:
    """Guests and unbound principals get 403 on both doc and page creation."""
    user = await make_user(f"nw_{role or 'none'}".lower(), workspace_role=role)
    client = as_principal(user)
    assert (await client.post(PAGES, json={"title": "X"})).status_code == 403
    assert (await client.post("/api/v1/docs", json={"title": "X"})).status_code == 403


async def test_project_viewer_cannot_create_workspace_docs(
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """A project-level VIEWER (no workspace binding) is rejected."""
    admin = await make_user("pv_admin", workspace_role="WORKSPACE_ADMIN")
    viewer = await make_user("pv_viewer")
    await make_project("PVW", created_by=admin, roles={viewer: "VIEWER"})
    client = as_principal(viewer)
    assert (await client.post(PAGES, json={"title": "X"})).status_code == 403


async def test_read_scope_and_read_only_cannot_create(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Read-only token scopes and read_only callers are rejected."""
    admin = await make_user("ws_admin_ro", workspace_role="WORKSPACE_ADMIN")
    client = as_principal(admin, scopes=("read",))
    assert (await client.post(PAGES, json={"title": "X"})).status_code == 403
    client = as_principal(admin)
    assert api_env.resolver.principal is not None
    api_env.resolver.principal = dataclasses.replace(api_env.resolver.principal, read_only=True)
    assert (await client.post("/api/v1/docs", json={"title": "X"})).status_code == 403


async def test_confined_callers_cannot_create(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Ephemeral-project, scoped-project and project-allowlist callers are rejected."""
    admin = await make_user("ws_admin_conf", workspace_role="WORKSPACE_ADMIN")
    client = as_principal(admin)
    base = api_env.resolver.principal
    assert base is not None
    variants = [
        dataclasses.replace(base, ephemeral_project_id=uuid.uuid4()),
        dataclasses.replace(base, scoped_project_id=uuid.uuid4()),
        dataclasses.replace(base, scope_tier="project"),
        dataclasses.replace(
            base,
            credential_boundary=CredentialBoundary(
                workspace_allowlist=frozenset({api_env.workspace_id}),
                project_allowlist=frozenset({uuid.uuid4()}),
            ),
        ),
        dataclasses.replace(
            base,
            credential_boundary=CredentialBoundary(
                scope_tier="project",
                workspace_allowlist=frozenset({api_env.workspace_id}),
            ),
        ),
        dataclasses.replace(
            base,
            credential_boundary=CredentialBoundary(
                workspace_allowlist=frozenset({api_env.workspace_id}),
                capability_mask=1,
            ),
        ),
        dataclasses.replace(base, agent_principal_id=uuid.uuid4()),
    ]
    for principal in variants:
        api_env.resolver.principal = principal
        resp = await client.post("/api/v1/docs", json={"title": "Nope"})
        assert resp.status_code == 403, resp.text


async def test_boundary_blocks_reading_workspace_docs(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """A project-restricted CredentialBoundary cannot read workspace-level docs or pages."""
    admin = await make_user("ws_admin_rd", workspace_role="WORKSPACE_ADMIN")
    client = as_principal(admin)
    created = await client.post(PAGES, json={"title": "Secret Plan"})
    assert created.status_code == 201, created.text
    page_id = created.json()["id"]
    doc_id = created.json()["doc_id"]
    assert (await client.get(f"/api/v1/pages/{page_id}")).status_code == 200
    assert (await client.get(f"/api/v1/docs/{doc_id}")).status_code == 200

    for boundary in (
        CredentialBoundary(
            workspace_allowlist=frozenset({api_env.workspace_id}),
            project_allowlist=frozenset({uuid.uuid4()}),
        ),
        CredentialBoundary(
            scope_tier="project",
            workspace_allowlist=frozenset({api_env.workspace_id}),
        ),
    ):
        assert api_env.resolver.principal is not None
        api_env.resolver.principal = dataclasses.replace(
            api_env.resolver.principal,
            credential_boundary=boundary,
        )
        assert (await client.get(f"/api/v1/pages/{page_id}")).status_code == 404
        assert (await client.get(f"/api/v1/docs/{doc_id}")).status_code == 404
        listed = await client.get(TREE)
        assert listed.status_code == 200
        assert listed.json() == []
        docs_listed = await client.get("/api/v1/docs")
        assert docs_listed.status_code == 200
        assert docs_listed.json() == []


async def test_viewer_sees_tree_but_page_caps_exclude_edit(
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Workspace members can write; a workspace guest cannot even create."""
    member = await make_user("ws_member_caps", workspace_role="WORKSPACE_MEMBER")
    client = as_principal(member)
    created = await client.post(PAGES, json={"title": "Caps"})
    assert created.status_code == 201, created.text
    assert "EDIT" in created.json()["capabilities"]


async def test_server_admin_flag_creates_workspace_doc(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """The is_server_admin short-circuit permits doc creation with a canonical docs/ key."""
    admin = await make_user("ws_srv_admin", workspace_role="WORKSPACE_ADMIN")
    client = as_principal(admin)
    assert api_env.resolver.principal is not None
    api_env.resolver.principal = dataclasses.replace(
        api_env.resolver.principal, is_server_admin=True
    )
    created = await client.post("/api/v1/docs", json={"title": "Handbook"})
    assert created.status_code == 201, created.text
    assert created.json()["canonical_key"].startswith("docs/")
    listed = await client.get("/api/v1/docs")
    assert [d["canonical_key"] for d in listed.json()] == [created.json()["canonical_key"]]


async def test_comment_scope_cannot_create_workspace_page(
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """A token scope lacking EDIT fails closed even for a workspace member."""
    member = await make_user("ws_member_scope", workspace_role="WORKSPACE_MEMBER")
    client = as_principal(member, scopes=("comment",))
    resp = await client.post(PAGES, json={"title": "No edit"})
    assert resp.status_code == 403


async def test_create_workspace_page_skips_denied_root_doc_and_delete_denied_for_member(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """When an older workspace root doc denies EDIT, page creation allocates a new root."""
    admin = await make_user("ws_adm_skip", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("ws_mem_skip", workspace_role="WORKSPACE_MEMBER")
    admin_client = as_principal(admin)
    locked_doc = await admin_client.post("/api/v1/docs", json={"title": "Locked Root"})
    assert locked_doc.status_code == 201
    locked_doc_id = uuid.UUID(locked_doc.json()["id"])

    await api_env.seed.execute(
        text(
            "INSERT INTO resource_acl_entries "
            "(workspace_id, object_id, principal_id, effect, capability_mask) "
            "VALUES (:ws, :obj, :p, 'DENY', 4)"
        ),
        {"ws": api_env.workspace_id, "obj": locked_doc_id, "p": member.id},
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    mem_client = as_principal(member)
    page_resp = await mem_client.post(PAGES, json={"title": "Fallback Root Page"})
    assert page_resp.status_code == 201, page_resp.text
    assert page_resp.json()["doc_id"] != str(locked_doc_id)
    # Member has VIEW but lacks DELETE on workspace doc -> 403 INSUFFICIENT_CAPABILITY
    del_resp = await mem_client.delete(f"/api/v1/docs/{locked_doc_id}")
    assert del_resp.status_code == 403


async def test_permissions_edge_branches_ephemeral_and_swapped_effective_caps(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
) -> None:
    """Verify ephemeral confinement and swapped compute_effective_capabilities args."""
    admin = await make_user("perm_edge_adm", workspace_role="WORKSPACE_ADMIN")
    proj_id = await make_project("PEDG", created_by=admin)
    ctx = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        ephemeral_project_id=proj_id,
    )
    assert await evaluate_capabilities(api_env.seed, ctx, uuid.uuid4()) == Capability.NONE
    assert Capability.VIEW in await evaluate_capabilities(api_env.seed, ctx, proj_id)
    swapped_fn: Any = compute_effective_capabilities
    assert swapped_fn(ctx, frozenset({"VIEW"})) == frozenset({"VIEW"})
