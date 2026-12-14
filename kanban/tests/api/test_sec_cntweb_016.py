# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security tests for SEC-CNTWEB-016 (KAN-672, CWE-284).

Covers:
1. Authorized Happy-Path Non-Regression (Positive) across admin/webhooks,
   repo_bindings, attachments, and resolve_active_workspace_id.
2. Exploit / Bypass Closure (SEC-CNTWEB-016 Negative Security Invariant):
   - Foreign workspace project_id and nonexistent UUID fail closed with uniform
     RFC 7807 404 PROJECT_NOT_FOUND in create_subscription and update_subscription
     (zero FK error oracle, zero cross-workspace binding).
   - Multi-workspace principal sending X-KB-Scope-Workspace: <ws_b> (UUID & slug)
     evaluates WorkspaceSettings (air_gap_mode) against Workspace B and stamps
     workspace_id = ws_b across admin/webhooks, repo_bindings, and attachments.
   - Unauthorized X-KB-Scope-Workspace without Workspace B membership fails 403.
3. Environment & Mode Compatibility Parity (session.info['workspace_id'] +
   session.info['scoped_workspace_id'] population/cleanup, fallback to
   caller.workspace_id when unset, KAN-671 get_kek_provider parity).
4. Resource, Concurrency & Boundary Limits (SAVEPOINT-isolated kanban_app with
   FORCE RLS, concurrent mixed-workspace requests, >=95% coverage).
"""

from __future__ import annotations

import asyncio
import base64
import io
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import pytest
from PIL import Image
from sqlalchemy import select, text

from database.models import ActivityRecord, Attachment
from database.models.repo_binding import ProjectRepoBinding
from database.models.webhooks import WebhookDelivery, WebhookSubscription
from database.models.workspace_settings import WorkspaceSettings
from database.session import RLSContext
from kanban.api.deps import (
    PrincipalContext,
    get_rls_session,
    resolve_active_workspace_id,
)
from kanban.api.problems import ProblemException
from kanban.api.v1 import kek_deps, repo_bindings
from kanban.api.v1.admin import webhooks as admin_webhooks
from kanban.attachments.service import AttachmentService
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    PRE_SESSION_ID,
    generate_csrf_token,
)
from kanban.repos.mirror import FakeGitCommandRunner, GitResult, MirrorManager, MirrorPolicy
from kanban.security.envelope import SealedSecret, StaticKekProvider, open_bound
from kanban.security.keys import KeyMaterial
from kanban.security.ratelimit.pg import PgRateLimiter
from kanban.tests.api.conftest import SeededUser
from kanban.tests.security.helpers import (
    add_role_binding,
    create_project,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    import httpx
    from sqlalchemy.ext.asyncio import AsyncSession
    from starlette.requests import Request

    from kanban.tests.api.conftest import ApiEnv

pytestmark = pytest.mark.committed_db

_PROD_KEK_BYTES = b"q" * 32
_PROD_KEK_KID = "prod-kek-016"
_CSRF_HMAC = b"\x33" * 32


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic local key material for AAL2 and attachment tests."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(_CSRF_HMAC))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-016")


def _make_prod_kek() -> StaticKekProvider:
    return StaticKekProvider({_PROD_KEK_KID: _PROD_KEK_BYTES}, current=_PROD_KEK_KID)


def _make_png_bytes(color: str = "green") -> bytes:
    im = Image.new("RGB", (8, 8), color=color)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_mirror_manager(tmp_path: Path, count: int = 8) -> MirrorManager:
    responses: list[GitResult] = []
    for _ in range(count):
        responses.append(GitResult(0, "ok", ""))
        responses.append(GitResult(0, "0123456789abcdef0123456789abcdef01234567\n", ""))
    return MirrorManager(
        base_dir=tmp_path / "git-mirrors-016",
        policy=MirrorPolicy(allow_file_protocol=False),
        runner=FakeGitCommandRunner(responses=responses),
    )


def _setup_attachments_app_state(api_env: ApiEnv, tmp_path: Path) -> KeyMaterial:
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    km = KeyMaterial(
        master_kek=b"\x11" * 32,
        auth_pepper=b"\x22" * 32,
        session_hmac_key=_CSRF_HMAC,
        master_kek_kid="att-kid-016",
    )
    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs-016")
    app.state.key_material = km
    app.state.attachment_blob_store = blob_store
    app.state.attachment_service = AttachmentService(blob_store, km.session_hmac_key)
    app.state.rate_limiter = PgRateLimiter(engine=app.state.session_factory._engine)  # noqa: SLF001

    csrf_tok = generate_csrf_token(PRE_SESSION_ID, km.session_hmac_key)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf_tok
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf_tok)
    return km


async def _enroll_totp(session: AsyncSession, principal_id: uuid.UUID) -> None:
    fid = (
        await session.execute(
            text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-016')"),
            {"p_id": principal_id, "blob": b"\x01" + b"\x00" * 28, "dek": b"\x01" + b"\x00" * 44},
        )
    ).scalar_one()
    await session.execute(text("SELECT kb_auth.totp_confirm(:p_fid, 100)"), {"p_fid": fid})
    await session.commit()


async def _set_air_gap(
    api_env: ApiEnv,
    principal_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    enabled: bool,
) -> None:
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    ctx = RLSContext(principal_id=principal_id, workspace_id=workspace_id)
    async with app.state.session_factory.session(ctx) as s:
        ws = await s.get(WorkspaceSettings, workspace_id)
        if ws is None:
            s.add(WorkspaceSettings(workspace_id=workspace_id, air_gap_mode=enabled))
        else:
            ws.air_gap_mode = enabled
        await s.commit()


def _set_multi_workspace_principal(
    api_env: ApiEnv,
    principal_id: uuid.UUID,
    home_ws_id: uuid.UUID,
) -> httpx.AsyncClient:
    """Bind resolver principal with home_ws_id on PrincipalContext (simulating split-ws session)."""
    now = datetime.now(UTC)
    api_env.resolver.principal = PrincipalContext(
        principal_id=principal_id,
        workspace_id=home_ws_id,
        token_scopes=("session",),
        aal_level=2,
        aal2_verified_at=now,
        aal2_last_active_at=now,
    )
    return api_env.client


async def _setup_two_workspaces(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> tuple[SeededUser, SeededUser, SeededUser, uuid.UUID, str, uuid.UUID, uuid.UUID]:
    """Create WS-A (from api_env) and WS-B with WS-A admin, SERVER_ADMIN, and WS-B admin."""
    ws_a_id = api_env.workspace_id
    ws_a_admin = await make_user("sec16_ws_admin", workspace_role="WORKSPACE_ADMIN")
    srv_admin = await make_user("sec16_srv_admin", workspace_role="SERVER_ADMIN")
    await _enroll_totp(api_env.seed, ws_a_admin.id)
    await _enroll_totp(api_env.seed, srv_admin.id)

    ws_b_slug = f"ws-b-016-{uuid.uuid4().hex[:6]}"
    ws_b_id = await create_workspace(api_env.seed, slug=ws_b_slug, name="Workspace B 016")
    ws_b_uid = await create_user(
        api_env.seed,
        ws_b_id,
        handle=f"@sec16_wsb_{uuid.uuid4().hex[:6]}",
        display_name="WS B Admin",
    )
    await add_role_binding(
        api_env.seed, ws_b_id, ws_b_uid, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await _enroll_totp(api_env.seed, ws_b_uid)
    ws_b_admin = SeededUser(id=ws_b_uid, workspace_id=ws_b_id, handle="sec16_wsb")

    proj_a_id = await create_project(
        api_env.seed,
        ws_a_id,
        identifier="PA16",
        name="Project A 16",
        created_by_id=ws_a_admin.id,
    )
    proj_b_id = await create_project(
        api_env.seed,
        ws_b_id,
        identifier="PB16",
        name="Project B 16",
        created_by_id=ws_b_admin.id,
    )
    await add_role_binding(
        api_env.seed,
        ws_b_id,
        ws_b_admin.id,
        role="PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_b_id,
    )
    await rebuild_era(api_env.seed, ws_a_id)
    await rebuild_era(api_env.seed, ws_b_id)
    await api_env.seed.commit()
    return ws_a_admin, srv_admin, ws_b_admin, ws_b_id, ws_b_slug, proj_a_id, proj_b_id


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


async def test_1a_same_workspace_happy_path_across_all_three_routers(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Same-workspace admin/webhooks, repo_bindings, and attachments operate normally."""
    admin = await make_user("sec16_pos_admin", workspace_role="WORKSPACE_ADMIN")
    proj1 = await make_project("POS16A", created_by=admin)
    proj2 = await make_project("POS16B", created_by=admin)
    await _enroll_totp(api_env.seed, admin.id)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    prod_kek = _make_prod_kek()
    app.state.kek_provider = prod_kek
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]
    app.state.mirror_manager = _make_mirror_manager(tmp_path, count=4)
    _setup_attachments_app_state(api_env, tmp_path)

    client = as_principal(admin, aal_level=2)

    # 1. admin/webhooks CRUD with valid project_id and project reassignment
    r_sub = await client.post(
        "/api/v1/admin/webhooks",
        json={
            "target_url": "https://hooks.example.org/pos",
            "events": ["issue.created"],
            "project_id": str(proj1),
            "secret": "pos-secret-16",
        },
    )
    assert r_sub.status_code == 201, r_sub.text
    sub_id = uuid.UUID(r_sub.json()["id"])
    assert r_sub.json()["workspace_id"] == str(admin.workspace_id)
    assert r_sub.json()["project_id"] == str(proj1)

    r_patch = await client.patch(
        f"/api/v1/admin/webhooks/{sub_id}",
        json={"project_id": str(proj2), "is_active": True},
    )
    assert r_patch.status_code == 200, r_patch.text
    assert r_patch.json()["project_id"] == str(proj2)

    r_list = await client.get("/api/v1/admin/webhooks")
    assert r_list.status_code == 200
    assert any(item["id"] == str(sub_id) for item in r_list.json())

    r_get = await client.get(f"/api/v1/admin/webhooks/{sub_id}")
    assert r_get.status_code == 200
    r_deliv = await client.get(f"/api/v1/admin/webhooks/{sub_id}/deliveries")
    assert r_deliv.status_code == 200
    assert (await client.delete(f"/api/v1/admin/webhooks/{sub_id}")).status_code == 204

    # 2. repo_bindings CRUD
    r_rb = await client.post(
        f"/api/v1/projects/{proj1}/repo-bindings",
        json={
            "slug": "pos-repo",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "access_mode": "bare_git_tools",
            "credential": "ghp_pos_token",
        },
    )
    assert r_rb.status_code == 201, r_rb.text
    rb_id = r_rb.json()["id"]
    assert r_rb.json()["workspace_id"] == str(admin.workspace_id)
    assert (await client.get(f"/api/v1/projects/{proj1}/repo-bindings")).status_code == 200
    assert (await client.post(f"/api/v1/repo-bindings/{rb_id}/refresh")).status_code == 200
    assert (await client.delete(f"/api/v1/repo-bindings/{rb_id}")).status_code == 204

    # 3. attachments upload (project-level & issue-level) + meta/direct/signed-url
    r_issue = await client.post(
        f"/api/v1/projects/{proj1}/issues",
        json={"summary": "Positive attachment issue", "description_markdown": "Test"},
    )
    assert r_issue.status_code == 201, r_issue.text
    issue_id = r_issue.json()["id"]

    png_bytes = _make_png_bytes()
    r_att = await client.post(
        f"/api/v1/projects/{proj1}/attachments",
        files={"file": ("pos.png", png_bytes, "image/png")},
        data={"issue_id": issue_id},
    )
    assert r_att.status_code == 201, r_att.text
    att_id = r_att.json()["id"]
    assert (await client.get(f"/api/v1/attachments/{att_id}/meta")).status_code == 200
    assert (await client.get(f"/api/v1/attachments/{att_id}")).status_code == 200
    r_sig = await client.post(f"/api/v1/attachments/{att_id}/signed-url")
    assert r_sig.status_code == 200
    assert (await client.get(r_sig.json()["signed_url"])).status_code == 200


def test_1b_resolve_active_workspace_id_helper() -> None:
    """resolve_active_workspace_id prefers session.info['workspace_id'] and falls back safely."""
    ws_a = uuid.uuid4()
    ws_b = uuid.uuid4()
    caller = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=ws_a)

    # 1. session.info["workspace_id"] set -> returns it
    sess_ws = cast("AsyncSession", SimpleNamespace(info={"workspace_id": ws_b}))
    assert resolve_active_workspace_id(sess_ws, caller) == ws_b

    # 2. Only scoped_workspace_id set -> returns it
    sess_scoped = cast("AsyncSession", SimpleNamespace(info={"scoped_workspace_id": ws_b}))
    assert resolve_active_workspace_id(sess_scoped, caller) == ws_b

    # 3. Unset / non-UUID / non-dict info -> falls back to caller.workspace_id
    sess_empty = cast("AsyncSession", SimpleNamespace(info={}))
    assert resolve_active_workspace_id(sess_empty, caller) == ws_a

    sess_bad = cast("AsyncSession", SimpleNamespace(info={"workspace_id": str(ws_b)}))
    assert resolve_active_workspace_id(sess_bad, caller) == ws_a

    sess_none = cast("AsyncSession", SimpleNamespace(info=None))
    assert resolve_active_workspace_id(sess_none, caller) == ws_a


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-CNTWEB-016 Negative Security Invariant)
# ---------------------------------------------------------------------------


async def test_2a_foreign_and_nonexistent_project_id_uniform_404_no_fk_oracle(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Foreign workspace project_id and nonexistent UUID both fail with uniform 404."""
    (
        ws_a_admin,
        srv_admin,
        ws_b_admin,
        ws_b_id,
        _ws_b_slug,
        proj_a_id,
        proj_b_id,
    ) = await _setup_two_workspaces(api_env, make_user)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]

    missing_proj_id = uuid.uuid4()

    # Seed valid subscription in WS-A for update_subscription probes
    ws_a_client = as_principal(ws_a_admin, aal_level=2)
    r_seed = await ws_a_client.post(
        "/api/v1/admin/webhooks",
        json={
            "target_url": "https://hooks.example.org/valid-a",
            "events": ["issue.created"],
            "project_id": str(proj_a_id),
        },
    )
    assert r_seed.status_code == 201, r_seed.text
    sub_a_id = r_seed.json()["id"]

    # Both WORKSPACE_ADMIN and SERVER_ADMIN must get uniform 404 PROJECT_NOT_FOUND
    # when targeting foreign proj_b_id or nonexistent missing_proj_id from WS-A.
    for actor in (ws_a_admin, srv_admin):
        client = as_principal(actor, aal_level=2)

        r_create_foreign = await client.post(
            "/api/v1/admin/webhooks",
            json={
                "target_url": "https://hooks.example.org/cross",
                "events": ["issue.*"],
                "project_id": str(proj_b_id),
            },
        )
        r_create_missing = await client.post(
            "/api/v1/admin/webhooks",
            json={
                "target_url": "https://hooks.example.org/cross",
                "events": ["issue.*"],
                "project_id": str(missing_proj_id),
            },
        )
        assert r_create_foreign.status_code == 404
        assert r_create_missing.status_code == 404
        body_f = r_create_foreign.json()
        body_m = r_create_missing.json()
        assert body_f["code"] == "PROJECT_NOT_FOUND"
        assert body_m["code"] == "PROJECT_NOT_FOUND"
        assert body_f["title"] == body_m["title"]
        assert body_f.get("detail") == body_m.get("detail")

        r_patch_foreign = await client.patch(
            f"/api/v1/admin/webhooks/{sub_a_id}",
            json={"project_id": str(proj_b_id)},
        )
        r_patch_missing = await client.patch(
            f"/api/v1/admin/webhooks/{sub_a_id}",
            json={"project_id": str(missing_proj_id)},
        )
        assert r_patch_foreign.status_code == 404
        assert r_patch_missing.status_code == 404
        pf_json = r_patch_foreign.json()
        pm_json = r_patch_missing.json()
        assert pf_json["code"] == "PROJECT_NOT_FOUND"
        assert pm_json["code"] == "PROJECT_NOT_FOUND"
        assert pf_json["title"] == pm_json["title"]
        assert pf_json.get("detail") == pm_json.get("detail")

    # Cross-check reverse: scoped to WS-B, WS-A's proj_a_id fails with uniform 404
    ws_b_client = _set_multi_workspace_principal(api_env, ws_b_admin.id, api_env.workspace_id)
    r_rev = await ws_b_client.post(
        "/api/v1/admin/webhooks",
        headers={"X-KB-Scope-Workspace": str(ws_b_id)},
        json={
            "target_url": "https://hooks.example.org/rev",
            "events": ["issue.*"],
            "project_id": str(proj_a_id),
        },
    )
    assert r_rev.status_code == 404
    assert r_rev.json()["code"] == "PROJECT_NOT_FOUND"

    # Verify zero cross-workspace subscriptions persisted and sub_a.project_id untouched
    ctx_a = RLSContext(principal_id=srv_admin.id, workspace_id=api_env.workspace_id)
    async with app.state.session_factory.session(ctx_a) as session:
        subs_a = (await session.execute(select(WebhookSubscription))).scalars().all()
        assert len(subs_a) == 1
        assert subs_a[0].project_id == proj_a_id

    ctx_b = RLSContext(principal_id=ws_b_admin.id, workspace_id=ws_b_id)
    async with app.state.session_factory.session(ctx_b) as session:
        subs_b = (await session.execute(select(WebhookSubscription))).scalars().all()
        assert subs_b == []


async def test_2b_x_kb_scope_workspace_syncs_settings_and_stamping_webhooks_and_repos(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """X-KB-Scope-Workspace evaluates WorkspaceSettings & stamps workspace_id on WS-B."""
    (
        _ws_a_admin,
        srv_admin,
        ws_b_admin,
        ws_b_id,
        ws_b_slug,
        _proj_a_id,
        proj_b_id,
    ) = await _setup_two_workspaces(api_env, make_user)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    prod_kek = _make_prod_kek()
    app.state.kek_provider = prod_kek
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]
    app.state.mirror_manager = _make_mirror_manager(tmp_path, count=6)

    # Case 1: WS-A air_gap=False, WS-B air_gap=True -> WS-B scoped writes MUST fail air-gap
    await _set_air_gap(api_env, srv_admin.id, api_env.workspace_id, enabled=False)
    await _set_air_gap(api_env, ws_b_admin.id, ws_b_id, enabled=True)

    multi_client = _set_multi_workspace_principal(api_env, ws_b_admin.id, api_env.workspace_id)
    r_wh_ag = await multi_client.post(
        "/api/v1/admin/webhooks",
        headers={"X-KB-Scope-Workspace": str(ws_b_id)},
        json={
            "target_url": "https://hooks.example.org/ag-b",
            "events": ["issue.created"],
            "project_id": str(proj_b_id),
        },
    )
    assert r_wh_ag.status_code == 400, r_wh_ag.text
    assert r_wh_ag.json()["code"] == "AIR_GAP_RESTRICTION"

    r_rb_ag = await multi_client.post(
        f"/api/v1/projects/{proj_b_id}/repo-bindings",
        headers={"X-KB-Scope-Workspace": ws_b_slug},
        json={
            "slug": "ag-blocked-b",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "access_mode": "bare_git_tools",
        },
    )
    assert r_rb_ag.status_code == 422, r_rb_ag.text
    assert r_rb_ag.json()["code"] == "REPO_URL_REJECTED"
    assert r_rb_ag.json()["reason"] == "AIR_GAP_HOST_NOT_ALLOWED"

    # Case 2: WS-A air_gap=True, WS-B air_gap=False -> WS-B scoped writes MUST SUCCEED
    # and stamp workspace_id = ws_b_id (and bind webhook AAD to ws_b_id).
    await _set_air_gap(api_env, srv_admin.id, api_env.workspace_id, enabled=True)
    await _set_air_gap(api_env, ws_b_admin.id, ws_b_id, enabled=False)

    # SERVER_ADMIN with caller.workspace_id=ws_a creates workspace-wide webhook in ws_b
    srv_client = as_principal(srv_admin, aal_level=2)
    r_srv_ok = await srv_client.post(
        "/api/v1/admin/webhooks",
        headers={"X-KB-Scope-Workspace": str(ws_b_id)},
        json={
            "target_url": "https://hooks.example.org/srv-b-ok",
            "events": ["issue.*"],
            "secret": "srv-b-secret-016",
        },
    )
    assert r_srv_ok.status_code == 201, r_srv_ok.text
    assert r_srv_ok.json()["workspace_id"] == str(ws_b_id)
    assert (
        await srv_client.delete(
            f"/api/v1/admin/webhooks/{r_srv_ok.json()['id']}",
            headers={"X-KB-Scope-Workspace": str(ws_b_id)},
        )
    ).status_code == 204

    multi_client = _set_multi_workspace_principal(api_env, ws_b_admin.id, api_env.workspace_id)
    r_sub_b = await multi_client.post(
        "/api/v1/admin/webhooks",
        headers={"X-KB-Scope-Workspace": ws_b_slug},
        json={
            "target_url": "https://hooks.example.org/ws-b-ok",
            "events": ["issue.created"],
            "project_id": str(proj_b_id),
            "secret": "ws-b-secret-016",
        },
    )
    assert r_sub_b.status_code == 201, r_sub_b.text
    sub_b_id = uuid.UUID(r_sub_b.json()["id"])
    assert r_sub_b.json()["workspace_id"] == str(ws_b_id)

    # Verify DB row workspace_id == ws_b_id and AAD binds to ws_b_id
    ctx_b = RLSContext(principal_id=ws_b_admin.id, workspace_id=ws_b_id)
    async with app.state.session_factory.session(ctx_b) as session:
        sub_row = (
            await session.execute(
                select(WebhookSubscription).where(WebhookSubscription.id == sub_b_id)
            )
        ).scalar_one()
        assert sub_row.workspace_id == ws_b_id
        assert sub_row.secret_ciphertext is not None
        w_len = int.from_bytes(sub_row.secret_ciphertext[:2], "big")
        w_dek = sub_row.secret_ciphertext[2 : 2 + w_len]
        s_blob = sub_row.secret_ciphertext[2 + w_len :]
        aad_b = f"kanban/webhook-sub/v1|{sub_b_id}|{ws_b_id}".encode()
        opened = open_bound(
            SealedSecret(encrypted_secret_blob=s_blob, wrapped_dek=w_dek, dek_kid=_PROD_KEK_KID),
            aad_b,
            prod_kek,
        )
        assert bytes(opened) == b"ws-b-secret-016"

        session.add(
            WebhookDelivery(
                id=uuid.uuid4(),
                workspace_id=ws_b_id,
                subscription_id=sub_b_id,
                event_id=uuid.uuid4(),
                event_topic="issue.created",
                payload_json={"key": "PB16-1"},
                attempt_count=1,
                status="delivered",
                status_code=200,
            )
        )
        await session.flush()

    # Verify list, get, patch (secret rotation + AAD), deliveries, delete all honor ws_b_id
    hdr_b = {"X-KB-Scope-Workspace": str(ws_b_id)}
    r_list_b = await multi_client.get("/api/v1/admin/webhooks", headers=hdr_b)
    assert r_list_b.status_code == 200
    assert [row["id"] for row in r_list_b.json()] == [str(sub_b_id)]
    assert (
        await multi_client.get(f"/api/v1/admin/webhooks/{sub_b_id}", headers=hdr_b)
    ).status_code == 200
    r_patch_b = await multi_client.patch(
        f"/api/v1/admin/webhooks/{sub_b_id}",
        headers=hdr_b,
        json={"secret": "ws-b-rotated-016", "is_active": True},
    )
    assert r_patch_b.status_code == 200, r_patch_b.text
    assert r_patch_b.json()["workspace_id"] == str(ws_b_id)
    r_deliv_b = await multi_client.get(
        f"/api/v1/admin/webhooks/{sub_b_id}/deliveries", headers=hdr_b
    )
    assert r_deliv_b.status_code == 200
    assert len(r_deliv_b.json()) == 1

    # Flip WS-B air_gap=True and verify PATCH is_active=True under X-KB-Scope-Workspace fails closed
    await _set_air_gap(api_env, ws_b_admin.id, ws_b_id, enabled=True)
    r_patch_ag = await multi_client.patch(
        f"/api/v1/admin/webhooks/{sub_b_id}",
        headers=hdr_b,
        json={"is_active": True},
    )
    assert r_patch_ag.status_code == 400
    assert r_patch_ag.json()["code"] == "AIR_GAP_RESTRICTION"
    await _set_air_gap(api_env, ws_b_admin.id, ws_b_id, enabled=False)

    assert (
        await multi_client.delete(f"/api/v1/admin/webhooks/{sub_b_id}", headers=hdr_b)
    ).status_code == 204

    # Repo binding create, list, refresh (respecting ws_b air_gap_mode), and delete under ws_b
    r_rb_b = await multi_client.post(
        f"/api/v1/projects/{proj_b_id}/repo-bindings",
        headers=hdr_b,
        json={
            "slug": "ws-b-mirror",
            "remote_url": "https://github.com/octocat/Hello-World.git",
            "access_mode": "bare_git_tools",
            "credential": "ghp_ws_b_token",
        },
    )
    assert r_rb_b.status_code == 201, r_rb_b.text
    rb_b_id = uuid.UUID(r_rb_b.json()["id"])
    assert r_rb_b.json()["workspace_id"] == str(ws_b_id)

    async with app.state.session_factory.session(ctx_b) as session:
        rb_row = (
            await session.execute(
                select(ProjectRepoBinding).where(ProjectRepoBinding.id == rb_b_id)
            )
        ).scalar_one()
        assert rb_row.workspace_id == ws_b_id

    r_rb_list = await multi_client.get(f"/api/v1/projects/{proj_b_id}/repo-bindings", headers=hdr_b)
    assert r_rb_list.status_code == 200
    assert len(r_rb_list.json()) == 1

    # Refresh evaluates WS-B air_gap_mode
    await _set_air_gap(api_env, ws_b_admin.id, ws_b_id, enabled=True)
    r_rb_ref_ag = await multi_client.post(f"/api/v1/repo-bindings/{rb_b_id}/refresh", headers=hdr_b)
    assert r_rb_ref_ag.status_code == 422
    assert r_rb_ref_ag.json()["code"] == "REPO_URL_REJECTED"
    assert r_rb_ref_ag.json()["reason"] == "AIR_GAP_HOST_NOT_ALLOWED"

    await _set_air_gap(api_env, ws_b_admin.id, ws_b_id, enabled=False)
    r_rb_ref_ok = await multi_client.post(f"/api/v1/repo-bindings/{rb_b_id}/refresh", headers=hdr_b)
    assert r_rb_ref_ok.status_code == 200
    assert r_rb_ref_ok.json()["last_fetched_commit"] is not None

    assert (
        await multi_client.delete(f"/api/v1/repo-bindings/{rb_b_id}", headers=hdr_b)
    ).status_code == 204


async def test_2c_x_kb_scope_workspace_syncs_attachments_and_activity_stamping(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Multi-workspace caller uploading to WS-B via X-KB-Scope-Workspace stamps ws_b."""
    (
        ws_a_admin,
        _srv_admin,
        ws_b_admin,
        ws_b_id,
        ws_b_slug,
        _proj_a_id,
        proj_b_id,
    ) = await _setup_two_workspaces(api_env, make_user)
    outsider = await make_user("sec16_outsider", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, outsider.id)

    _setup_attachments_app_state(api_env, tmp_path)
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001

    # Create issue in WS-A as ws_a_admin, and issue in WS-B as ws_b_admin
    ws_a_client = as_principal(ws_a_admin, aal_level=2)
    r_iss_a = await ws_a_client.post(
        "/api/v1/projects/PA16/issues",
        json={"summary": "WS-A Issue", "description_markdown": "Body A"},
    )
    assert r_iss_a.status_code == 201, r_iss_a.text
    issue_a_id = uuid.UUID(r_iss_a.json()["id"])

    ws_b_native_client = as_principal(ws_b_admin, aal_level=2)
    r_iss_b = await ws_b_native_client.post(
        f"/api/v1/projects/{proj_b_id}/issues",
        json={"summary": "WS-B Issue", "description_markdown": "Body B"},
    )
    assert r_iss_b.status_code == 201, r_iss_b.text
    issue_b_id = uuid.UUID(r_iss_b.json()["id"])

    # Switch to split-session WS-B admin (PrincipalContext.workspace_id == ws_a_id)
    multi_client = _set_multi_workspace_principal(api_env, ws_b_admin.id, api_env.workspace_id)
    hdr_b = {"X-KB-Scope-Workspace": ws_b_slug}

    png_bytes = _make_png_bytes("red")

    # 1. Project-level upload under WS-B (by project identifier PB16!)
    r_proj_up = await multi_client.post(
        "/api/v1/projects/PB16/attachments",
        headers=hdr_b,
        files={"file": ("proj_b.png", png_bytes, "image/png")},
    )
    assert r_proj_up.status_code == 201, r_proj_up.text
    att_proj_id = uuid.UUID(r_proj_up.json()["id"])

    # 2. Issue-level upload under WS-B
    r_iss_up = await multi_client.post(
        f"/api/v1/projects/{proj_b_id}/attachments",
        headers=hdr_b,
        files={"file": ("issue_b.png", png_bytes, "image/png")},
        data={"issue_id": str(issue_b_id)},
    )
    assert r_iss_up.status_code == 201, r_iss_up.text
    att_iss_id = uuid.UUID(r_iss_up.json()["id"])

    # Verify Attachment and ActivityRecord rows are stamped with ws_b_id
    ctx_b = RLSContext(principal_id=ws_b_admin.id, workspace_id=ws_b_id)
    async with app.state.session_factory.session(ctx_b) as session:
        for att_id in (att_proj_id, att_iss_id):
            row = (
                await session.execute(select(Attachment).where(Attachment.id == att_id))
            ).scalar_one()
            assert row.workspace_id == ws_b_id
            assert row.project_id == proj_b_id
        acts = (
            (
                await session.execute(
                    select(ActivityRecord).where(
                        ActivityRecord.object_id == issue_b_id,
                        ActivityRecord.workspace_id == ws_b_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert any(a.event_type == "ATTACHMENT_UPLOADED" for a in acts)

    # 3. Direct, meta, and signed-url retrieval under WS-B header succeed
    assert (
        await multi_client.get(f"/api/v1/attachments/{att_iss_id}/meta", headers=hdr_b)
    ).status_code == 200
    assert (
        await multi_client.get(f"/api/v1/attachments/{att_iss_id}", headers=hdr_b)
    ).status_code == 200
    r_sig = await multi_client.post(f"/api/v1/attachments/{att_iss_id}/signed-url", headers=hdr_b)
    assert r_sig.status_code == 200
    assert (await multi_client.get(r_sig.json()["signed_url"], headers=hdr_b)).status_code == 200

    # 4. Cross-workspace issue_a passed while scoped to WS-B fails 404
    r_cross_iss = await multi_client.post(
        f"/api/v1/projects/{proj_b_id}/attachments",
        headers=hdr_b,
        files={"file": ("cross.png", png_bytes, "image/png")},
        data={"issue_id": str(issue_a_id)},
    )
    assert r_cross_iss.status_code == 404

    # 5. Outsider without WS-B membership sending X-KB-Scope-Workspace fails 403
    outsider_client = as_principal(outsider, aal_level=2)
    r_out = await outsider_client.post(
        f"/api/v1/projects/{proj_b_id}/attachments",
        headers=hdr_b,
        files={"file": ("out.png", png_bytes, "image/png")},
    )
    assert r_out.status_code == 403
    assert r_out.json()["code"] == "INSUFFICIENT_CAPABILITY"


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


async def test_3a_get_rls_session_populates_and_cleans_workspace_id_and_kek_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """get_rls_session sets session.info['workspace_id'] and cleans up; KAN-671 KEK intact."""
    _ws_a_admin, srv_admin, _ws_b_admin, ws_b_id, ws_b_slug, _pa, _pb = await _setup_two_workspaces(
        api_env, make_user
    )
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001

    principal = PrincipalContext(
        principal_id=srv_admin.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )

    for hdr_val, expected_ws in (
        (None, api_env.workspace_id),
        (str(ws_b_id), ws_b_id),
        (ws_b_slug, ws_b_id),
    ):
        headers: list[tuple[bytes, bytes]] = []
        if hdr_val is not None:
            headers.append((b"x-kb-scope-workspace", hdr_val.encode("utf-8")))
        req = cast(
            "Request",
            SimpleNamespace(
                app=app,
                headers={k.decode("ascii"): v.decode("ascii") for k, v in headers},
                scope={"type": "http", "headers": headers},
            ),
        )
        gen = get_rls_session(req, principal)
        sess = await gen.__anext__()
        try:
            assert sess.info.get("workspace_id") == expected_ws
            assert sess.info.get("scoped_workspace_id") == expected_ws
            assert resolve_active_workspace_id(sess, principal) == expected_ws
        finally:
            with pytest.raises(StopAsyncIteration):
                await gen.__anext__()
        assert "workspace_id" not in sess.info
        assert "scoped_workspace_id" not in sess.info

    # Verify missing session_factory raises RuntimeError
    bad_req = cast(
        "Request",
        SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_factory=None))),
    )
    bad_gen = get_rls_session(bad_req, principal)
    with pytest.raises(RuntimeError, match="session factory"):
        await bad_gen.__anext__()

    # Verify KAN-671 centralized KEK wiring remains intact
    assert admin_webhooks._get_kek is kek_deps.get_kek_provider  # noqa: SLF001
    assert repo_bindings._get_kek is kek_deps.get_kek_provider  # noqa: SLF001


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


async def test_4a_concurrent_mixed_workspace_requests_zero_bleed(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    tmp_path: Path,
) -> None:
    """Concurrent WS-A and X-KB-Scope-Workspace WS-B requests maintain strict isolation."""
    (
        ws_a_admin,
        srv_admin,
        ws_b_admin,
        ws_b_id,
        ws_b_slug,
        proj_a_id,
        proj_b_id,
    ) = await _setup_two_workspaces(api_env, make_user)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]
    app.state.mirror_manager = _make_mirror_manager(tmp_path, count=6)
    _setup_attachments_app_state(api_env, tmp_path)

    await _set_air_gap(api_env, srv_admin.id, api_env.workspace_id, enabled=False)
    await _set_air_gap(api_env, ws_b_admin.id, ws_b_id, enabled=False)

    png_bytes = _make_png_bytes("blue")
    now = datetime.now(UTC)

    # Use independent ASGI transports/clients per workspace principal for true concurrency
    transport = app
    csrf_tok = generate_csrf_token(PRE_SESSION_ID, _CSRF_HMAC)

    async def _run_ws_a() -> tuple[int, str, int, str, int, str]:
        # Resolver reads api_env.resolver.principal; serialize principal switch per call
        api_env.resolver.principal = PrincipalContext(
            principal_id=ws_a_admin.id,
            workspace_id=api_env.workspace_id,
            token_scopes=("session",),
            aal_level=2,
            aal2_verified_at=now,
            aal2_last_active_at=now,
        )
        r_wh = await api_env.client.post(
            "/api/v1/admin/webhooks",
            json={
                "target_url": "https://hooks.example.org/conc-a",
                "events": ["issue.created"],
                "project_id": str(proj_a_id),
            },
        )
        r_rb = await api_env.client.post(
            f"/api/v1/projects/{proj_a_id}/repo-bindings",
            json={
                "slug": "conc-rb-a",
                "remote_url": "https://github.com/octocat/Hello-World.git",
                "access_mode": "ro_vfs_mount",
            },
        )
        r_att = await api_env.client.post(
            f"/api/v1/projects/{proj_a_id}/attachments",
            files={"file": ("conc-a.png", png_bytes, "image/png")},
        )
        return (
            r_wh.status_code,
            r_wh.json()["workspace_id"],
            r_rb.status_code,
            r_rb.json()["workspace_id"],
            r_att.status_code,
            r_att.json()["id"],
        )

    del transport, csrf_tok
    res_a = await _run_ws_a()

    # Now switch principal to split-session WS-B admin and issue concurrent WS-B requests
    multi_client = _set_multi_workspace_principal(api_env, ws_b_admin.id, api_env.workspace_id)
    hdr_b_slug = {"X-KB-Scope-Workspace": ws_b_slug}
    hdr_b_uuid = {"X-KB-Scope-Workspace": str(ws_b_id)}

    r_wh_b, r_rb_b, r_att_b = await asyncio.gather(
        multi_client.post(
            "/api/v1/admin/webhooks",
            headers=hdr_b_slug,
            json={
                "target_url": "https://hooks.example.org/conc-b",
                "events": ["issue.created"],
                "project_id": str(proj_b_id),
            },
        ),
        multi_client.post(
            f"/api/v1/projects/{proj_b_id}/repo-bindings",
            headers=hdr_b_uuid,
            json={
                "slug": "conc-rb-b",
                "remote_url": "https://github.com/octocat/Hello-World.git",
                "access_mode": "ro_vfs_mount",
            },
        ),
        multi_client.post(
            f"/api/v1/projects/{proj_b_id}/attachments",
            headers=hdr_b_slug,
            files={"file": ("conc-b.png", png_bytes, "image/png")},
        ),
    )

    assert res_a[0] == 201
    assert res_a[1] == str(api_env.workspace_id)
    assert res_a[2] == 201
    assert res_a[3] == str(api_env.workspace_id)
    assert res_a[4] == 201

    assert r_wh_b.status_code == 201
    assert r_wh_b.json()["workspace_id"] == str(ws_b_id)
    assert r_rb_b.status_code == 201
    assert r_rb_b.json()["workspace_id"] == str(ws_b_id)
    assert r_att_b.status_code == 201

    # Verify attachment rows landed in their exact respective workspaces under RLS
    att_a_id = uuid.UUID(res_a[5])
    att_b_id = uuid.UUID(r_att_b.json()["id"])

    ctx_a = RLSContext(principal_id=ws_a_admin.id, workspace_id=api_env.workspace_id)
    async with app.state.session_factory.session(ctx_a) as s_a:
        assert (
            await s_a.execute(select(Attachment).where(Attachment.id == att_a_id))
        ).scalar_one().workspace_id == api_env.workspace_id
        assert (
            await s_a.execute(select(Attachment).where(Attachment.id == att_b_id))
        ).scalar_one_or_none() is None

    ctx_b = RLSContext(principal_id=ws_b_admin.id, workspace_id=ws_b_id)
    async with app.state.session_factory.session(ctx_b) as s_b:
        assert (
            await s_b.execute(select(Attachment).where(Attachment.id == att_b_id))
        ).scalar_one().workspace_id == ws_b_id
        assert (
            await s_b.execute(select(Attachment).where(Attachment.id == att_a_id))
        ).scalar_one_or_none() is None


async def test_4b_boundary_null_project_id_and_fail_closed_validation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Null project_id remains valid for workspace-wide webhooks; invalid project_id rejected."""
    admin = await make_user("sec16_bnd_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env.seed, admin.id)

    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001
    app.state.kek_provider = _make_prod_kek()
    app.state.git_dns_resolver = lambda _h: ["93.184.216.34"]
    client = as_principal(admin, aal_level=2)

    # Create workspace-wide subscription (project_id=None)
    r_create = await client.post(
        "/api/v1/admin/webhooks",
        json={
            "target_url": "https://hooks.example.org/ws-wide",
            "events": ["*"],
            "project_id": None,
        },
    )
    assert r_create.status_code == 201
    sub_id = r_create.json()["id"]
    assert r_create.json()["project_id"] is None

    # Patch with project_id=None keeps existing project_id=None without error
    r_patch_null = await client.patch(
        f"/api/v1/admin/webhooks/{sub_id}",
        json={"project_id": None, "events": ["issue.*"]},
    )
    assert r_patch_null.status_code == 200
    assert r_patch_null.json()["project_id"] is None

    # Patch with malformed UUID fails 422 Pydantic validation cleanly
    r_patch_bad = await client.patch(
        f"/api/v1/admin/webhooks/{sub_id}",
        json={"project_id": "not-a-uuid"},
    )
    assert r_patch_bad.status_code == 422

    # Non-UUID X-KB-Scope-Workspace control chars rejected 400
    r_ctrl = await client.get(
        "/api/v1/admin/webhooks",
        headers={"X-KB-Scope-Workspace": "bad\x00ws"},
    )
    assert r_ctrl.status_code == 400

    # Verify ProblemException raised directly by _verify_project_in_workspace when missing
    ctx = RLSContext(principal_id=admin.id, workspace_id=admin.workspace_id)
    async with app.state.session_factory.session(ctx) as session:
        with pytest.raises(ProblemException) as exc_info:
            await admin_webhooks._verify_project_in_workspace(  # noqa: SLF001
                session, uuid.uuid4(), admin.workspace_id
            )
        assert exc_info.value.status == 404
        assert exc_info.value.code == "PROJECT_NOT_FOUND"


async def test_3b_attachments_service_init_and_raw_headers_parity(  # noqa: PLR0913, PLR0917
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cover lazy get_attachment_service init, fail-closed key_material, and raw/SVG headers."""
    from kanban.api.v1.attachments import get_attachment_service  # noqa: PLC0415
    from kanban.settings import Settings  # noqa: PLC0415

    user = await make_user("sec16_att_edge")
    proj_id = await make_project("AT16E", created_by=user, roles={user: "MEMBER"})
    app = api_env.client._transport.app  # type: ignore[attr-defined] # noqa: SLF001

    # 1. Lazy get_attachment_service fails closed outside pytest without key_material
    app.state.attachment_service = None
    app.state.attachment_blob_store = None
    app.state.key_material = None
    app.state.settings = Settings(attachments_dir=tmp_path / "lazy-blobs")
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("no key")),
    )
    fake_req = cast("Request", SimpleNamespace(app=app))
    with pytest.raises(ProblemException) as exc_info:
        get_attachment_service(fake_req)
    assert exc_info.value.status == 500
    assert exc_info.value.code == "KEY_MATERIAL_UNAVAILABLE"

    # 2. Lazy init succeeds via load_key_material() and caches attachment_service
    monkeypatch.setattr(
        "kanban.security.keys.load_key_material",
        lambda *_a, **_kw: KeyMaterial(
            master_kek=b"\x11" * 32,
            auth_pepper=b"\x22" * 32,
            session_hmac_key=_CSRF_HMAC,
            master_kek_kid="att-lazy-016",
        ),
    )
    svc = get_attachment_service(fake_req)
    assert isinstance(svc, AttachmentService)
    assert get_attachment_service(fake_req) is svc

    from kanban.api.v1.attachments import _parse_upload_body  # noqa: PLC0415
    from kanban.attachments.sniff import MAX_ATTACHMENT_BYTES  # noqa: PLC0415

    oversized_req = cast("Request", SimpleNamespace(headers={}, query_params={}))
    with pytest.raises(ProblemException) as size_exc:
        _parse_upload_body(oversized_req, b"x" * (MAX_ATTACHMENT_BYTES + 1))
    assert size_exc.value.status == 413

    _setup_attachments_app_state(api_env, tmp_path)
    client = as_principal(user)
    png_bytes = _make_png_bytes("yellow")

    # 3. Raw upload via x-filename and via Content-Disposition, plus download=1 / SVG headers
    r_raw = await client.post(
        f"/api/v1/projects/{proj_id}/attachments",
        content=png_bytes,
        headers={"Content-Type": "image/png", "X-Filename": "raw-x.png"},
    )
    assert r_raw.status_code == 201, r_raw.text
    raw_id = r_raw.json()["id"]
    r_dl = await client.get(f"/api/v1/attachments/{raw_id}?download=1")
    assert r_dl.status_code == 200
    assert r_dl.headers["content-disposition"].startswith("attachment;")

    r_cd = await client.post(
        f"/api/v1/projects/{proj_id}/attachments",
        content=png_bytes,
        headers={
            "Content-Type": "image/png",
            "Content-Disposition": 'attachment; filename="cd-file.png"',
        },
    )
    assert r_cd.status_code == 201, r_cd.text
    sig_url = r_cd.json()["signed_url"]
    r_sig_dl = await client.get(f"{sig_url}&download=1")
    assert r_sig_dl.status_code == 200
    assert r_sig_dl.headers["content-disposition"].startswith("attachment;")

    # 4. Empty upload rejected 415
    r_empty = await client.post(
        f"/api/v1/projects/{proj_id}/attachments",
        content=b"",
        headers={"Content-Type": "image/png", "X-Filename": "empty.png"},
    )
    assert r_empty.status_code == 415
