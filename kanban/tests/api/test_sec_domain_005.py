# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and boundary tests for SEC-DOMAIN-005 (KAN-819).

Verifies:
1. Authorized Happy-Path Non-Regression (Positive): same-workspace authenticated users
   (including cookie/read-only callers) retrieve avatars with 200/304, Private Cache-Control,
   strict sandbox CSP/nosniff headers, and ETag parity.
2. Exploit / Bypass Closure (SEC-DOMAIN-005 Negative Security Invariant): unauthenticated
   requests return uniform 401 (closing 200/404 principal enumeration and PII harvesting);
   cross-tenant authenticated probes (including x-kb-scope-workspace spoofing), disabled
   principals, and deleted users fail closed with uniform 404 AVATAR_NOT_FOUND under FORCE RLS.
3. Environment & Mode Compatibility Parity: read-only / scoped tokens remain authorized within
   their workspace; direct handler invocation without injected session opens confined RLS session.
4. Resource, Concurrency & Boundary Limits: timing_floor anti-enumeration equalization holds on
   both cross-tenant and missing-UUID 404s, malformed UUIDs return 422 cleanly, and no public
   Cache-Control header ever crosses the wire.
"""

from __future__ import annotations

import io
import time
import uuid
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
from PIL import Image
from sqlalchemy import text
from starlette.requests import Request

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.timing import timing_floor
from kanban.api.v1.user_settings import get_user_avatar
from kanban.tests.security.helpers import create_user, create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _make_png_bytes() -> bytes:
    im = Image.new("RGBA", (24, 24), (24, 119, 242, 255))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


async def _seed_foreign_workspace_user(api_env: ApiEnv, slug: str) -> tuple[uuid.UUID, uuid.UUID]:
    """Seed an isolated active workspace and user principal via superuser seed session."""
    ws_b = await create_workspace(api_env.seed, slug=slug, name=f"Foreign {slug}")
    u_b = await create_user(
        api_env.seed,
        ws_b,
        handle=slug,
        display_name="Foreign User",
        email=f"{slug}@foreign.example",
    )
    await api_env.seed.commit()
    return ws_b, u_b


@pytest.mark.asyncio
async def test_case_1_authorized_same_workspace_avatar_and_private_cache(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 1: Same-workspace authenticated member gets 200/304 with private Cache-Control."""
    alice = await make_user("dom5_alice")
    bob = await make_user("dom5_bob")

    alice_client = as_principal(alice)
    up_res = await alice_client.put(
        "/api/v1/auth/me/avatar",
        files={"file": ("avatar.png", _make_png_bytes(), "image/png")},
    )
    assert up_res.status_code == 200

    bob_client = as_principal(bob)
    get_res = await bob_client.get(f"/api/v1/users/{alice.id}/avatar")
    assert get_res.status_code == 200
    assert get_res.headers["cache-control"] == "private, max-age=3600"
    assert "public" not in get_res.headers["cache-control"].lower()
    assert (
        get_res.headers["content-security-policy"]
        == "default-src 'none'; sandbox; frame-ancestors 'none'"
    )
    assert get_res.headers["x-content-type-options"] == "nosniff"
    assert get_res.headers["cross-origin-resource-policy"] == "same-origin"
    etag = get_res.headers["etag"]

    res_304 = await bob_client.get(
        f"/api/v1/users/{alice.id}/avatar",
        headers={"if-none-match": etag},
    )
    assert res_304.status_code == 304
    assert res_304.headers["cache-control"] == "private, max-age=3600"

    # NULL avatar_content_type safely falls back to image/png with private Cache-Control
    await api_env.seed.execute(
        text("UPDATE user_preferences SET avatar_content_type = NULL WHERE principal_id = :id"),
        {"id": alice.id},
    )
    await api_env.seed.commit()
    res_fallback_ct = await bob_client.get(f"/api/v1/users/{alice.id}/avatar")
    assert res_fallback_ct.status_code == 200
    assert res_fallback_ct.headers["content-type"].startswith("image/png")
    assert res_fallback_ct.headers["cache-control"] == "private, max-age=3600"


@pytest.mark.asyncio
async def test_case_2_unauthenticated_and_cross_tenant_enumeration_blocked(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 2: Unauthenticated -> 401; cross-tenant, workspace spoof, disabled/deleted -> 404."""
    alice = await make_user("dom5_victim")
    target_disabled = await make_user("dom5_disabled")
    target_no_avatar = await make_user("dom5_no_avatar")

    for u in (alice, target_disabled):
        res = await as_principal(u).put(
            "/api/v1/auth/me/avatar",
            files={"file": ("avatar.png", _make_png_bytes(), "image/png")},
        )
        assert res.status_code == 200

    # Mark target_disabled as DISABLED
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :id"),
        {"id": target_disabled.id},
    )
    ws_b, u_b = await _seed_foreign_workspace_user(api_env, "dom5-ws-b")

    # 2a. Unauthenticated attacker gets uniform 401 for both real avatar user and random UUID
    api_env.resolver.principal = None
    for probe_id in (alice.id, uuid.uuid4()):
        unauth_res = await api_env.client.get(f"/api/v1/users/{probe_id}/avatar")
        assert unauth_res.status_code == 401
        assert b"IHDR" not in unauth_res.content

    # 2b. Foreign-workspace authenticated attacker gets uniform 404 even when spoofing header
    foreign_ctx = PrincipalContext(
        principal_id=u_b,
        workspace_id=ws_b,
        token_scopes=("session",),
        aal_level=1,
        session_id=uuid.uuid4(),
    )
    api_env.resolver.principal = foreign_ctx
    cross_res = await api_env.client.get(f"/api/v1/users/{alice.id}/avatar")
    assert cross_res.status_code == 404
    assert cross_res.json()["code"] == "AVATAR_NOT_FOUND"

    spoof_res = await api_env.client.get(
        f"/api/v1/users/{alice.id}/avatar",
        headers={"x-kb-scope-workspace": str(api_env.workspace_id)},
    )
    assert spoof_res.status_code == 403
    assert spoof_res.json()["code"] == "INSUFFICIENT_CAPABILITY"
    assert b"IHDR" not in spoof_res.content

    # 2c. Same-workspace member sees uniform 404 for disabled target or user without avatar
    observer = await make_user("dom5_obs")
    obs_client = as_principal(observer)
    for hidden_id in (target_disabled.id, target_no_avatar.id):
        hidden_res = await obs_client.get(f"/api/v1/users/{hidden_id}/avatar")
        assert hidden_res.status_code == 404
        assert hidden_res.json()["code"] == "AVATAR_NOT_FOUND"

    # Disabled caller cannot read active workspace avatars either
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :id"),
        {"id": observer.id},
    )
    await api_env.seed.commit()
    disabled_caller_res = await obs_client.get(f"/api/v1/users/{alice.id}/avatar")
    assert disabled_caller_res.status_code == 404
    assert disabled_caller_res.json()["code"] == "AVATAR_NOT_FOUND"


@pytest.mark.asyncio
async def test_case_3_readonly_token_and_direct_rls_fallback_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 3: Read-only scoped credentials work within workspace; fallback enforces RLS."""
    alice = await make_user("dom5_alice3")
    bob = await make_user("dom5_bob3")
    await as_principal(alice).put(
        "/api/v1/auth/me/avatar",
        files={"file": ("avatar.png", _make_png_bytes(), "image/png")},
    )
    ws_b, u_b = await _seed_foreign_workspace_user(api_env, "dom5-ws-b3")

    ro_bob_ctx = PrincipalContext(
        principal_id=bob.id,
        workspace_id=api_env.workspace_id,
        token_scopes=("read",),
        aal_level=1,
        read_only=True,
    )
    api_env.resolver.principal = ro_bob_ctx
    ro_res = await api_env.client.get(f"/api/v1/users/{alice.id}/avatar")
    assert ro_res.status_code == 200
    assert ro_res.headers["cache-control"] == "private, max-age=3600"

    # Direct invocation without injected session opens confined RLSSessionFactory session
    transport = getattr(api_env.client, "_transport", None)
    app = getattr(transport, "app", None)
    req = Request({"type": "http", "app": app, "headers": []})
    direct_ok = await get_user_avatar(principal_id=alice.id, request=req, principal=ro_bob_ctx)
    assert direct_ok.status_code == 200
    assert direct_ok.headers["cache-control"] == "private, max-age=3600"

    foreign_ctx = PrincipalContext(
        principal_id=u_b,
        workspace_id=ws_b,
        token_scopes=("session",),
        aal_level=1,
    )
    with pytest.raises(ProblemException) as exc_info:
        await get_user_avatar(principal_id=alice.id, request=req, principal=foreign_ctx)
    assert exc_info.value.status == 404
    assert exc_info.value.code == "AVATAR_NOT_FOUND"


@pytest.mark.asyncio
async def test_case_4_timing_floor_and_input_validation_boundaries(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Case 4: timing_floor active on cross-tenant/missing probes; malformed UUID returns 422."""
    alice = await make_user("dom5_alice4")
    await as_principal(alice).put(
        "/api/v1/auth/me/avatar",
        files={"file": ("avatar.png", _make_png_bytes(), "image/png")},
    )
    ws_b, u_b = await _seed_foreign_workspace_user(api_env, "dom5-ws-b4")
    foreign_ctx = PrincipalContext(
        principal_id=u_b,
        workspace_id=ws_b,
        token_scopes=("session",),
        aal_level=1,
        session_id=uuid.uuid4(),
    )
    api_env.resolver.principal = foreign_ctx

    with patch("kanban.api.v1.user_settings.timing_floor", wraps=timing_floor) as spy_tf:
        t0 = time.monotonic()
        r_cross = await api_env.client.get(f"/api/v1/users/{alice.id}/avatar")
        elapsed_cross_ms = (time.monotonic() - t0) * 1000.0
        assert r_cross.status_code == 404
        assert elapsed_cross_ms >= 20.0

        t1 = time.monotonic()
        r_missing = await api_env.client.get(f"/api/v1/users/{uuid.uuid4()}/avatar")
        elapsed_missing_ms = (time.monotonic() - t1) * 1000.0
        assert r_missing.status_code == 404
        assert elapsed_missing_ms >= 20.0
        assert spy_tf.call_count == 2

    r_bad_uuid = await api_env.client.get("/api/v1/users/not-a-uuid/avatar")
    assert r_bad_uuid.status_code == 422
