# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-PUBSHR-008 (KAN-634).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): all unauthenticated /api/v1/public/shares/*
   endpoints preserve existing DTO wire shapes and mandatory PUBLIC_SHARE_HEADERS.
2. Exploit / Bypass Closure (SEC-PUBSHR-008 Negative Security Invariant): invalid UUID/query
   parameter 422 RequestValidationError goes through timing_floor(25.0) and emits
   PUBLIC_SHARE_HEADERS; unexpected 500 errors (route, dependency, or middleware) and fallback
   404/405 responses on /api/v1/public/shares/* carry Cache-Control: no-store, max-age=0 and
   X-Robots-Tag: noindex, nofollow, noarchive without leaking internal details.
3. Environment & Mode Compatibility Parity: production vs standalone mode HSTS parity,
   standalone cleartext block (400/403) on /api/v1/public/shares/*, header replacement without
   duplication, non-public route non-interference, and HEAD 500 handling.
4. Resource, Concurrency & Boundary Limits: concurrent mixed error burst stability,
   _is_public_share_path boundaries, _validation_error_to_problem sanitization, and
   _send_internal_error_problem request-id fallback.
"""

from __future__ import annotations

import asyncio
import base64
import time
import uuid
from typing import TYPE_CHECKING, Literal
from unittest.mock import patch

import httpx
import pytest
from fastapi import APIRouter, FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from sqlalchemy import text

from database.models import (
    Attachment,
    AttachmentReference,
    Cycle,
    Doc,
    Issue,
    IssueComment,
    IssueModule,
    Module,
    Page,
    Project,
    Sticky,
    View,
    ViewLayout,
)
from kanban.api.problems import PROBLEM_MEDIA_TYPE, ProblemException, problem_exception_handler
from kanban.api.timing import TimingFloor
from kanban.api.v1 import public_shares as public_shares_mod
from kanban.api.v1.public_shares import (
    _run_rate_limiters,
    _validation_error_to_problem,
)
from kanban.app import create_app
from kanban.attachments.storage import LocalFilesystemBlobStore
from kanban.security.headers import (
    CSP_POLICY,
    SecurityHeadersMiddleware,
    _is_public_share_path,
)
from kanban.security.ratelimit import RateLimitDecision, RateLimitPolicy
from kanban.services import public_share_service as svc
from kanban.services.activity import ActivityEventType, record_activity
from kanban.settings import Settings
from kanban.tests.security.helpers import create_registered_object, rebuild_era

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from pathlib import Path

    from starlette.types import Message, Receive, Scope, Send

    from kanban.tests.api.conftest import ApiEnv, SeededUser

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


class _AllowAllLimiter:
    """In-memory rate limiter permitting all requests for error-path tests."""

    async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
        del policy, key
        return RateLimitDecision(allowed=True, remaining=100, retry_after_seconds=0)


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP factor so AAL2 admin share governance calls succeed."""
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


def _assert_public_share_headers(resp: httpx.Response) -> None:
    """Assert mandatory public share non-caching, non-indexing, and security headers."""
    assert resp.headers.get("referrer-policy") == "no-referrer"
    assert resp.headers.get("cache-control") == "no-store, max-age=0"
    assert resp.headers.get("x-robots-tag") == "noindex, nofollow, noarchive"
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert resp.headers.get("x-frame-options") == "DENY"
    assert resp.headers.get("content-security-policy") is not None


async def _seed_public_share_fixture(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> tuple[str, uuid.UUID, uuid.UUID]:
    """Seed a full project with issue, attachment, icon, and active public share token."""
    ws_admin = await make_user("ps08_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, ws_admin)

    proj_id = await make_project("PS08", created_by=ws_admin, modules_enabled=True)
    blob_store = LocalFilesystemBlobStore(tmp_path / "blobs_ps08")
    api_env.client._transport.app.state.attachment_blob_store = blob_store  # type: ignore[attr-defined]  # noqa: SLF001

    icon_key, icon_sha = blob_store.store(_TINY_PNG)
    proj = await api_env.seed.get(Project, proj_id)
    assert proj is not None
    proj.icon_type = "image"
    proj.icon_storage_key = icon_key
    proj.icon_content_type = "image/png"
    proj.icon_sha256 = icon_sha

    state_id = (
        await api_env.seed.execute(
            text(
                "SELECT id FROM workflow_states WHERE project_id = :pid "
                "ORDER BY sort_order ASC LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).scalar_one()
    priority_id = (
        await api_env.seed.execute(
            text(
                "SELECT id FROM project_priorities WHERE project_id = :pid "
                "ORDER BY sort_order ASC LIMIT 1"
            ),
            {"pid": proj_id},
        )
    ).scalar_one()

    seq = (
        await api_env.seed.execute(text("SELECT allocate_issue_sequence(:pid)"), {"pid": proj_id})
    ).scalar_one()
    issue_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="issue",
        key="PS08-1",
        title="Public share happy path issue",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Issue(
            id=issue_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            sequence_id=seq,
            summary="Public share happy path issue",
            description_markdown="Safe markdown description",
            state_id=state_id,
            priority_id=priority_id,
            created_by_id=ws_admin.id,
            original_created_by_id=ws_admin.id,
            ancestry_path=str(seq),
            board_rank=f"0|h{seq:05d}:",
        )
    )
    api_env.seed.add(
        IssueComment(
            workspace_id=api_env.workspace_id,
            issue_id=issue_id,
            author_id=ws_admin.id,
            body_markdown="Public share comment",
        )
    )
    await record_activity(
        api_env.seed,
        workspace_id=api_env.workspace_id,
        object_id=issue_id,
        actor_principal_id=ws_admin.id,
        event_type=ActivityEventType.ISSUE_CREATED,
        payload={"key": "PS08-1"},
    )

    cycle_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="cycle",
        key="PS08/cycles/sprint-1",
        title="Cycle One",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Cycle(
            id=cycle_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Cycle One",
            status="active",
        )
    )
    module_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="module",
        key="PS08/modules/core",
        title="Module One",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Module(
            id=module_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            name="Module One",
            status="in_progress",
        )
    )
    await api_env.seed.flush()
    api_env.seed.add(
        IssueModule(workspace_id=api_env.workspace_id, issue_id=issue_id, module_id=module_id)
    )

    doc_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="doc",
        key="PS08/docs/guide",
        title="Public Doc",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Doc(
            id=doc_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            title="Public Doc",
            body_markdown="Guide content",
            hierarchy_path="guide",
        )
    )
    page_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="page",
        key="PS08/docs/guide/intro",
        title="Page One",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Page(
            id=page_id,
            workspace_id=api_env.workspace_id,
            doc_id=doc_id,
            title="Page One",
            body_markdown="Hello doc page",
            hierarchy_path="guide.intro",
        )
    )
    sticky_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="sticky",
        key="PS08/stickies/note-1",
        title="Sticky Note",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        Sticky(
            id=sticky_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            body_markdown="Sticky note",
            color_token="sky",  # noqa: S106
        )
    )
    view_id = await create_registered_object(
        api_env.seed,
        api_env.workspace_id,
        kind="view",
        key="PS08/views/board",
        title="Board View",
        project_id=proj_id,
        created_by_id=ws_admin.id,
    )
    api_env.seed.add(
        View(
            id=view_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            owner_principal_id=ws_admin.id,
            visibility="project",
            name="Board View",
            layout=ViewLayout.BOARD,
            filters_json={},
        )
    )

    att_id = uuid.uuid4()
    att_key, att_sha = blob_store.store(_TINY_PNG)
    api_env.seed.add(
        Attachment(
            id=att_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            issue_id=issue_id,
            uploaded_by_id=ws_admin.id,
            original_filename="pixel.png",
            content_type="image/png",
            byte_size=len(_TINY_PNG),
            blob_sha256=att_sha,
            storage_key=att_key,
        )
    )
    await api_env.seed.flush()
    api_env.seed.add(
        AttachmentReference(
            attachment_id=att_id,
            workspace_id=api_env.workspace_id,
            project_id=proj_id,
            source_type="issue",
            source_id=issue_id,
        )
    )

    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    create_resp = await as_principal(ws_admin, aal_level=2).post(
        "/api/v1/projects/PS08/public-shares",
        json={
            "name": "PS08 Full Share",
            "shared_views": [
                "board",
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
    assert create_resp.status_code == 201, create_resp.text
    token = str(create_resp.json()["share_path"]).removeprefix("/share/")
    api_env.resolver.principal = None
    return token, state_id, att_id


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Category 1: Existing authorized /api/v1/public/shares/* endpoints and DTOs stay intact."""
    token, state_id, att_id = await _seed_public_share_fixture(
        api_env, make_user, make_project, as_principal, tmp_path
    )

    endpoints = [
        f"/api/v1/public/shares/{token}",
        f"/api/v1/public/shares/{token}/issues?state_id={state_id}&limit=10&offset=0",
        f"/api/v1/public/shares/{token}/issues/PS08-1",
        f"/api/v1/public/shares/{token}/issues/PS08-1/comments",
        f"/api/v1/public/shares/{token}/issues/PS08-1/history",
        f"/api/v1/public/shares/{token}/cycles",
        f"/api/v1/public/shares/{token}/modules",
        f"/api/v1/public/shares/{token}/docs",
        f"/api/v1/public/shares/{token}/stickies",
        f"/api/v1/public/shares/{token}/analytics?trials=20",
        f"/api/v1/public/shares/{token}/views",
        f"/api/v1/public/shares/{token}/attachments/{att_id}",
        f"/api/v1/public/shares/{token}/icon",
    ]
    for url in endpoints:
        resp = await api_env.client.get(url)
        assert resp.status_code == 200, f"Expected 200 on {url}: {resp.text}"
        _assert_public_share_headers(resp)

    manifest = (await api_env.client.get(f"/api/v1/public/shares/{token}")).json()
    assert manifest["share_name"] == "PS08 Full Share"
    assert manifest["project"]["identifier"] == "PS08"
    issue_detail = (await api_env.client.get(f"/api/v1/public/shares/{token}/issues/PS08-1")).json()
    assert issue_detail["key"] == "PS08-1"
    assert issue_detail["summary"] == "Public share happy path issue"


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2_exploit_bypass_closure_422_headers_and_timing(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    make_project: Callable[..., Awaitable[uuid.UUID]],
    as_principal: Callable[..., httpx.AsyncClient],
    tmp_path: Path,
) -> None:
    """Category 2a: 422 validation errors on public shares carry headers and timing_floor(25.0)."""
    token, _state_id, _att_id = await _seed_public_share_fixture(
        api_env, make_user, make_project, as_principal, tmp_path
    )

    recorded_floors: list[tuple[float, bool]] = []

    class _SpyTimingFloor(TimingFloor):
        async def __aexit__(
            self,
            exc_type: type[BaseException] | None,
            exc_val: BaseException | None,
            exc_tb: object,
        ) -> None:
            recorded_floors.append((self.floor_ms, exc_type is RequestValidationError))
            await super().__aexit__(exc_type, exc_val, exc_tb)

    exploit_urls = [
        f"/api/v1/public/shares/{token}/attachments/not-a-valid-uuid",
        f"/api/v1/public/shares/{token}/issues?state_id=not-a-uuid",
        f"/api/v1/public/shares/{token}/issues?cycle_id=bad-cycle",
        f"/api/v1/public/shares/{token}/issues?module_id=bad-module",
        f"/api/v1/public/shares/{token}/issues?limit=-1",
        f"/api/v1/public/shares/{token}/issues?limit=99999",
        f"/api/v1/public/shares/{token}/issues?offset=-5",
        f"/api/v1/public/shares/{token}/analytics?trials=99999",
        f"/api/v1/public/shares/{token}/analytics?trials=notanint",
        f"/api/v1/public/shares/{token}/docs?limit=0",
    ]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(public_shares_mod, "timing_floor", _SpyTimingFloor)
        for url in exploit_urls:
            recorded_floors.clear()
            start = time.monotonic()
            resp = await api_env.client.get(url)
            elapsed_ms = (time.monotonic() - start) * 1000.0

            assert resp.status_code == 422, f"Expected 422 for {url}, got {resp.status_code}"
            _assert_public_share_headers(resp)
            assert resp.headers.get("content-type") == PROBLEM_MEDIA_TYPE
            body = resp.json()
            assert body["code"] == "VALIDATION_FAILED"
            assert body["status"] == 422
            assert any(floor == 25.0 and saw_val_err for floor, saw_val_err in recorded_floors)
            assert elapsed_ms >= 20.0, f"Timing floor bypassed on {url}: {elapsed_ms:.2f}ms"

    # Verify fallback 404 and unsupported method responses on /api/v1/public/shares/*
    r_404 = await api_env.client.get(f"/api/v1/public/shares/{token}/nonexistent-subroute")
    assert r_404.status_code == 404
    _assert_public_share_headers(r_404)

    r_post = await api_env.client.post(f"/api/v1/public/shares/{token}/issues")
    assert r_post.status_code in (404, 405)
    _assert_public_share_headers(r_post)


@pytest.mark.asyncio
async def test_case_2b_exploit_bypass_closure_500_errors_stamped(tmp_path: Path) -> None:
    """Category 2b: Unexpected 500s on /api/v1/public/shares/* carry public share headers."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")

    # 1. Route raising RuntimeError because session_factory is None
    app = create_app(Settings(web_dist=dist_dir, deployment_mode="production"))
    app.state.rate_limiter = _AllowAllLimiter()
    token = "shr_" + "a" * 43

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://localhost",
    ) as client:
        r_500 = await client.get(f"/api/v1/public/shares/{token}/issues")
        assert r_500.status_code == 500
        _assert_public_share_headers(r_500)
        assert r_500.headers.get("content-type") == PROBLEM_MEDIA_TYPE
        data = r_500.json()
        assert data["code"] == "INTERNAL_ERROR"
        assert data["status"] == 500
        assert "session_factory" not in r_500.text
        assert "RuntimeError" not in r_500.text

        # 2. Unexpected service exception inside timing_floor
        with patch.object(
            public_shares_mod,
            "_get_session_factory",
            side_effect=RuntimeError("secret_internal_connection_dsn"),
        ):
            r_svc_500 = await client.get(f"/api/v1/public/shares/{token}/cycles")
        assert r_svc_500.status_code == 500
        _assert_public_share_headers(r_svc_500)
        assert "secret_internal_connection_dsn" not in r_svc_500.text

    # 3. Exception raised inside an inner ASGI app wrapped by SecurityHeadersMiddleware
    async def crashing_inner(scope: Scope, receive: Receive, send: Send) -> None:
        del scope, receive, send
        msg = "inner_middleware_boom"
        raise RuntimeError(msg)

    mw = SecurityHeadersMiddleware(
        crashing_inner,
        settings=Settings(web_dist=dist_dir, deployment_mode="production"),
    )
    sent_messages: list[Message] = []

    async def dummy_receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def capture_send(msg: Message) -> None:
        sent_messages.append(msg)

    scope: Scope = {
        "type": "http",
        "method": "GET",
        "path": f"/api/v1/public/shares/{token}/issues",
        "scheme": "https",
        "headers": [],
        "state": {"request_id": "req12345678"},
    }
    with pytest.raises(RuntimeError, match="inner_middleware_boom"):
        await mw(scope, dummy_receive, capture_send)

    assert len(sent_messages) == 2
    start_msg = sent_messages[0]
    assert start_msg["type"] == "http.response.start"
    assert start_msg["status"] == 500
    hdrs = {k.lower(): v for k, v in start_msg["headers"]}
    assert hdrs[b"cache-control"] == b"no-store, max-age=0"
    assert hdrs[b"x-robots-tag"] == b"noindex, nofollow, noarchive"
    assert hdrs[b"referrer-policy"] == b"no-referrer"
    assert hdrs[b"x-request-id"] == b"req12345678"
    assert b"strict-transport-security" in hdrs


@pytest.mark.asyncio
async def test_case_3_environment_and_mode_compatibility_parity(tmp_path: Path) -> None:
    """Category 3a: Production vs standalone HSTS parity and HEAD 500 handling."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
    token = "shr_" + "b" * 43

    # 1. Production vs standalone HSTS parity on public share 500 and 422
    modes: tuple[tuple[Literal["production", "standalone"], bool], ...] = (
        ("production", True),
        ("standalone", False),
    )
    for mode, expect_hsts in modes:
        app = create_app(Settings(web_dist=dist_dir, deployment_mode=mode))
        app.state.rate_limiter = _AllowAllLimiter()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
            base_url="http://localhost",
        ) as client:
            r_422 = await client.get(f"/api/v1/public/shares/{token}/issues?limit=-1")
            assert r_422.status_code == 422
            _assert_public_share_headers(r_422)
            assert ("strict-transport-security" in r_422.headers) is expect_hsts

            r_500 = await client.get(f"/api/v1/public/shares/{token}/issues")
            assert r_500.status_code == 500
            _assert_public_share_headers(r_500)
            assert ("strict-transport-security" in r_500.headers) is expect_hsts

    # 2. HEAD 500 response via SecurityHeadersMiddleware emits empty body and full headers
    async def head_crash(_scope: Scope, _receive: Receive, _send: Send) -> None:
        msg = "head_crash"
        raise RuntimeError(msg)

    head_mw = SecurityHeadersMiddleware(
        head_crash, settings=Settings(web_dist=dist_dir, deployment_mode="production")
    )
    head_msgs: list[Message] = []

    async def dummy_recv() -> Message:
        return {"type": "http.request", "body": b""}

    async def cap_head(m: Message) -> None:
        head_msgs.append(m)

    with pytest.raises(RuntimeError, match="head_crash"):
        await head_mw(
            {
                "type": "http",
                "method": "HEAD",
                "path": f"/api/v1/public/shares/{token}/issues",
                "scheme": "https",
                "headers": [],
            },
            dummy_recv,
            cap_head,
        )
    assert head_msgs[0]["status"] == 500
    assert head_msgs[1]["body"] == b""


@pytest.mark.asyncio
async def test_case_3b_cleartext_block_and_header_overwrite_parity(tmp_path: Path) -> None:
    """Category 3b: Standalone cleartext block and header replacement without duplication."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
    token = "shr_" + "b" * 43

    # 1. Standalone cleartext block (400/403) on /api/v1/public/shares/* stamps public headers
    blocked_app = create_app(
        Settings(
            web_dist=dist_dir,
            deployment_mode="standalone",
            block_cleartext_http=True,
            standalone_cleartext_hosts=frozenset({"localhost"}),
        )
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=blocked_app),
        base_url="http://localhost",
    ) as client:
        r_403 = await client.get(
            f"/api/v1/public/shares/{token}", headers={"Host": "evil.example.com"}
        )
        assert r_403.status_code == 403
        _assert_public_share_headers(r_403)

        r_400 = await client.get(f"/api/v1/public/shares/{token}", headers={"Host": ""})
        assert r_400.status_code == 400
        _assert_public_share_headers(r_400)

    # 2. Inner app weak Cache-Control / indexable X-Robots-Tag is replaced, not duplicated
    inner_app = FastAPI()

    @inner_app.get("/api/v1/public/shares/{tok}")
    def weak_public(tok: str) -> Response:
        del tok
        resp = Response(content="ok", media_type="text/plain")
        resp.headers["Cache-Control"] = "public, max-age=86400"
        resp.headers["X-Robots-Tag"] = "index, follow"
        return resp

    @inner_app.get("/api/v1/health")
    def health_ok() -> Response:
        return Response(content="ok", media_type="text/plain")

    inner_app.add_middleware(
        SecurityHeadersMiddleware,
        settings=Settings(deployment_mode="production"),
    )
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=inner_app), base_url="http://localhost"
    ) as client:
        r_pub = await client.get(f"/api/v1/public/shares/{token}")
        assert r_pub.status_code == 200
        assert r_pub.headers.get_list("cache-control") == ["no-store, max-age=0"]
        assert r_pub.headers.get_list("x-robots-tag") == ["noindex, nofollow, noarchive"]
        assert r_pub.headers.get("content-security-policy") == CSP_POLICY

        # Non-public paths remain unaffected by public share Cache-Control / X-Robots-Tag
        r_health = await client.get("/api/v1/health")
        assert r_health.status_code == 200
        assert "cache-control" not in r_health.headers
        assert "x-robots-tag" not in r_health.headers


@pytest.mark.asyncio
async def test_case_4_concurrency_and_boundary_limits(tmp_path: Path) -> None:
    """Category 4a: Concurrent error burst stability and path/validation boundaries."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")

    app = create_app(Settings(web_dist=dist_dir, deployment_mode="production"))
    app.state.rate_limiter = _AllowAllLimiter()
    token = "shr_" + "c" * 43

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://localhost",
    ) as client:
        tasks = [
            client.get(f"/api/v1/public/shares/{token}/attachments/not-uuid"),
            client.get(f"/api/v1/public/shares/{token}/issues?limit=-1"),
            client.get(f"/api/v1/public/shares/{token}/unknown"),
            client.get(f"/api/v1/public/shares/{token}/issues"),
        ] * 5
        responses = await asyncio.gather(*tasks)

    assert len(responses) == 20
    for idx, resp in enumerate(responses):
        expected_status = (422, 422, 404, 500)[idx % 4]
        assert resp.status_code == expected_status
        _assert_public_share_headers(resp)
        assert len(resp.headers.get_list("cache-control")) == 1
        assert len(resp.headers.get_list("x-robots-tag")) == 1

    assert _is_public_share_path("/api/v1/public/shares") is True
    assert _is_public_share_path("/api/v1/public/shares/") is True
    assert _is_public_share_path("/api/v1/public/shares/shr_123/issues") is True
    assert _is_public_share_path("/api/v1/public/shares-evil") is False
    assert _is_public_share_path("/api/v1/projects/PS08/public-shares") is False
    assert _is_public_share_path("/api/v1/health") is False

    empty_err = RequestValidationError(errors=[])
    prob_empty = _validation_error_to_problem(empty_err)
    assert prob_empty.status == 422
    assert prob_empty.errors is None
    assert prob_empty.headers == svc.PUBLIC_SHARE_HEADERS

    body_err = RequestValidationError(
        errors=[
            {
                "loc": ("body",),
                "msg": "Bad payload [URL: https://errors.pydantic.dev/2.10/v/value_error]",
                "type": "value_error",
            }
        ]
    )
    prob_body = _validation_error_to_problem(body_err)
    assert prob_body.errors is not None
    assert prob_body.errors[0].path == "body"
    assert prob_body.errors[0].message == "Bad payload"
    assert "errors.pydantic.dev" not in prob_body.errors[0].message


@pytest.mark.asyncio
async def test_case_4b_route_problem_header_merge_boundaries() -> None:
    """Category 4b: ProblemException header merge and empty rate limiter guard."""
    token = "shr_" + "c" * 43
    probe_app = FastAPI()
    probe_router = APIRouter(
        prefix="/api/v1/public/shares/{token}",
        route_class=public_shares_mod.PublicShareRoute,
    )

    @probe_router.get("/rate-probe")
    async def _raise_429(token: str) -> Response:
        del token
        raise ProblemException(
            code="RATE_LIMITED",
            status=429,
            title="Too Many Requests",
            headers={"Retry-After": "42"},
        )

    @probe_router.get("/no-headers-probe")
    async def _raise_400_no_hdrs(token: str) -> Response:
        del token
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
        )

    probe_app.include_router(probe_router)
    probe_app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=probe_app), base_url="http://localhost"
    ) as client:
        r_429 = await client.get(f"/api/v1/public/shares/{token}/rate-probe")
        assert r_429.status_code == 429
        assert r_429.headers.get("retry-after") == "42"
        assert r_429.headers.get("cache-control") == "no-store, max-age=0"
        assert r_429.headers.get("x-robots-tag") == "noindex, nofollow, noarchive"

        r_400 = await client.get(f"/api/v1/public/shares/{token}/no-headers-probe")
        assert r_400.status_code == 400
        assert r_400.headers.get("cache-control") == "no-store, max-age=0"
        assert r_400.headers.get("x-robots-tag") == "noindex, nofollow, noarchive"

    fake_req = Request({"type": "http", "headers": []})
    with pytest.raises(RuntimeError, match="At least one rate limiter is required"):
        await _run_rate_limiters(fake_req, ())


@pytest.mark.asyncio
async def test_case_4c_middleware_error_stream_boundaries(tmp_path: Path) -> None:
    """Category 4c: Non-ASCII request-id fallback, non-public error, and mid-stream crash."""
    dist_dir = tmp_path / "web_dist"
    dist_dir.mkdir()
    (dist_dir / "index.html").write_text("<!doctype html><html></html>", encoding="utf-8")
    token = "shr_" + "c" * 43

    async def recv_empty() -> Message:
        return {"type": "http.request", "body": b""}

    async def crash_pub(_s: Scope, _r: Receive, _snd: Send) -> None:
        msg = "fallback_req_id"
        raise RuntimeError(msg)

    mw = SecurityHeadersMiddleware(
        crash_pub,
        settings=Settings(web_dist=dist_dir, deployment_mode="standalone"),
    )
    captured: list[Message] = []

    async def capture(msg: Message) -> None:
        captured.append(msg)

    with pytest.raises(RuntimeError, match="fallback_req_id"):
        await mw(
            {
                "type": "http",
                "method": "GET",
                "path": f"/api/v1/public/shares/{token}",
                "state": {"request_id": "\u2603-non-ascii"},
                "headers": [],
            },
            recv_empty,
            capture,
        )
    hdrs = {k.lower(): v for k, v in captured[0]["headers"]}
    fallback_req_id = hdrs[b"x-request-id"].decode("ascii")
    assert len(fallback_req_id) == 32
    assert hdrs[b"cache-control"] == b"no-store, max-age=0"
    assert hdrs[b"x-robots-tag"] == b"noindex, nofollow, noarchive"

    non_pub_mw = SecurityHeadersMiddleware(
        crash_pub, settings=Settings(web_dist=dist_dir, deployment_mode="production")
    )
    non_pub_msgs: list[Message] = []

    async def cap_non_pub(m: Message) -> None:
        non_pub_msgs.append(m)

    with pytest.raises(RuntimeError, match="fallback_req_id"):
        await non_pub_mw(
            {"type": "http", "method": "GET", "path": "/api/v1/health", "headers": []},
            recv_empty,
            cap_non_pub,
        )
    assert non_pub_msgs == []

    async def mid_stream_crash(_s: Scope, _r: Receive, snd: Send) -> None:
        await snd({"type": "http.response.start", "status": 200, "headers": []})
        msg = "after_start_boom"
        raise RuntimeError(msg)

    mid_mw = SecurityHeadersMiddleware(
        mid_stream_crash, settings=Settings(web_dist=dist_dir, deployment_mode="production")
    )
    mid_msgs: list[Message] = []

    async def cap_mid(m: Message) -> None:
        mid_msgs.append(m)

    with pytest.raises(RuntimeError, match="after_start_boom"):
        await mid_mw(
            {
                "type": "http",
                "method": "GET",
                "path": f"/api/v1/public/shares/{token}/issues",
                "headers": [],
            },
            recv_empty,
            cap_mid,
        )
    assert len(mid_msgs) == 1
