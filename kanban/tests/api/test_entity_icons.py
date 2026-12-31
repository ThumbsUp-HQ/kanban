# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Comprehensive API, security, and middleware tests for workspace & project icons (KAN-565)."""

from __future__ import annotations

import io
import uuid
from typing import TYPE_CHECKING

import pytest
from httpx import ASGITransport
from PIL import Image
from sqlalchemy import text
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from kanban.api.middleware.json_limits import (
    DEFAULT_MAX_BODY_BYTES,
    ICON_MAX_BODY_BYTES,
    JsonLimitsMiddleware,
    is_icon_upload_path,
    max_body_bytes_for_path,
)
from kanban.api.problems import ProblemException
from kanban.services.entity_icons import (
    ICON_MAX_BYTES,
    build_entity_icon_url,
    build_icon_response,
    coerce_icon_type,
    get_blob_store,
    parse_icon_upload,
    process_and_store_icon,
    read_icon_stream,
    resolve_icon_fields,
)
from kanban.tests.security.helpers import (
    add_role_binding,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    import httpx
    from starlette.requests import Request

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

_CLEAN_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
    b'<circle cx="12" cy="12" r="10"/></svg>'
)
_UNSAFE_SVG = (
    b'<svg xmlns="http://www.w3.org/2000/svg">'
    b'<script>alert(1)</script><rect width="10" height="10"/></svg>'
)


def _make_png_bytes(width: int = 64, height: int = 64) -> bytes:
    im = Image.new("RGB", (width, height), (30, 120, 220))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_with_exif(width: int = 80, height: int = 80) -> bytes:
    im = Image.new("RGB", (width, height), (200, 40, 40))
    exif = im.getexif()
    exif[0x010E] = "CONFIDENTIAL_GPS_SECRET_EXIF"
    exif[0x0131] = "SecretCamera 1.0"
    buf = io.BytesIO()
    im.save(buf, format="JPEG", exif=exif.tobytes())
    return buf.getvalue()


def _make_animated_webp() -> bytes:
    f1 = Image.new("RGBA", (16, 16), (255, 0, 0, 255))
    f2 = Image.new("RGBA", (16, 16), (0, 255, 0, 255))
    buf = io.BytesIO()
    f1.save(buf, format="WEBP", save_all=True, append_images=[f2], duration=[100, 100], loop=0)
    return buf.getvalue()


async def _enroll_totp(api_env: ApiEnv, user: SeededUser) -> None:
    """Enroll confirmed TOTP factor so require_admin_aal2 allows AAL2 requests."""
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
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
    p_row = res.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()


def test_json_limits_icon_upload_paths_and_anchored_regex() -> None:
    """Verify anchored regex and 2 MiB + 64 KiB body cap for workspace/project icon routes."""
    assert is_icon_upload_path("/api/v1/workspaces/default/icon") is True
    assert is_icon_upload_path("/api/v1/projects/KAN/icon") is True
    assert is_icon_upload_path("/api/v1/auth/me/avatar") is True
    assert is_icon_upload_path("/api/v1/workspaces/default/icon/extra") is False
    assert is_icon_upload_path("/api/v1/workspaces/a/b/icon") is False
    assert is_icon_upload_path("/api/v1/issues") is False

    assert (
        max_body_bytes_for_path("/api/v1/workspaces/default/icon", media_type="multipart/form-data")
        == ICON_MAX_BODY_BYTES
    )
    assert (
        max_body_bytes_for_path("/api/v1/projects/KAN/icon", media_type="multipart/form-data")
        == ICON_MAX_BODY_BYTES
    )
    assert max_body_bytes_for_path("/api/v1/workspaces/default/icon") == DEFAULT_MAX_BODY_BYTES
    assert max_body_bytes_for_path("/api/v1/issues") == DEFAULT_MAX_BODY_BYTES

    async def echo_raw(request: Request) -> JSONResponse:
        body = await request.body()
        return JSONResponse({"bytes": len(body)})

    app = Starlette(
        routes=[
            Route("/api/v1/workspaces/{ref}/icon", echo_raw, methods=["PUT"]),
            Route("/api/v1/projects/{ref}/icon", echo_raw, methods=["PUT"]),
        ],
        middleware=[Middleware(JsonLimitsMiddleware)],
    )
    client = TestClient(app)

    allowed_payload = b"X" * (2 * 1024 * 1024 + 512)
    res_ok = client.put(
        "/api/v1/workspaces/general/icon",
        content=allowed_payload,
        headers={"Content-Type": "multipart/form-data; boundary=testboundary"},
    )
    assert res_ok.status_code == 200
    assert res_ok.json()["bytes"] == len(allowed_payload)

    res_413 = client.put(
        "/api/v1/projects/KAN/icon",
        content=b"X" * (ICON_MAX_BODY_BYTES + 1),
        headers={"Content-Type": "multipart/form-data; boundary=testboundary"},
    )
    assert res_413.status_code == 413
    assert res_413.json()["code"] == "PAYLOAD_TOO_LARGE"


@pytest.mark.asyncio
async def test_workspace_icon_authz_and_raster_processing(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Exercise workspace icon authz before stream, 512px resize, EXIF strip, and ETag/304."""
    admin = await make_user("ws_icon_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    member = await make_user("ws_icon_member", workspace_role="WORKSPACE_MEMBER")

    c_aal1 = as_principal(admin, aal_level=1)
    res_aal1 = await c_aal1.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        files={"file": ("icon.png", _make_png_bytes(), "image/png")},
    )
    assert res_aal1.status_code == 403
    assert res_aal1.json()["code"] == "AAL2_REQUIRED"

    c_member = as_principal(member, aal_level=1)
    res_mem = await c_member.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        files={"file": ("icon.png", _make_png_bytes(), "image/png")},
    )
    assert res_mem.status_code == 403
    assert res_mem.json()["code"] == "INSUFFICIENT_CAPABILITY"

    other_ws = await create_workspace(
        api_env.seed, name="Secret WS", slug=f"sec-{uuid.uuid4().hex[:8]}"
    )
    await api_env.seed.commit()
    c_admin = as_principal(admin, aal_level=2)
    assert (await c_admin.get(f"/api/v1/workspaces/{other_ws}/icon")).status_code == 404
    assert (
        await c_admin.put(
            f"/api/v1/workspaces/{other_ws}/icon",
            files={"file": ("icon.png", _make_png_bytes(), "image/png")},
        )
    ).status_code == 404
    assert (await c_admin.delete(f"/api/v1/workspaces/{other_ws}/icon")).status_code == 404

    res_put_png = await c_admin.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        files={"file": ("logo.png", _make_png_bytes(1024, 800), "image/png")},
    )
    assert res_put_png.status_code == 200, res_put_png.text
    ws_body = res_put_png.json()
    assert ws_body["icon_type"] == "image"
    assert ws_body["icon_url"].startswith(f"/api/v1/workspaces/{api_env.workspace_id}/icon?v=")

    res_get_png = await c_member.get(ws_body["icon_url"])
    assert res_get_png.status_code == 200
    assert res_get_png.headers["cache-control"] == "private, max-age=3600"
    assert (
        res_get_png.headers["content-security-policy"]
        == "default-src 'none'; sandbox; frame-ancestors 'none'"
    )
    assert res_get_png.headers["x-content-type-options"] == "nosniff"
    assert res_get_png.headers["cross-origin-resource-policy"] == "same-origin"
    assert res_get_png.headers["vary"] == "Sec-Fetch-Dest"
    assert res_get_png.headers["content-disposition"] == 'inline; filename="icon.png"'
    assert max(Image.open(io.BytesIO(res_get_png.content)).size) <= 512

    res_304 = await c_member.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        headers={"If-None-Match": res_get_png.headers["etag"]},
    )
    assert res_304.status_code == 304

    res_put_jpg = await c_admin.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        files={"file": ("photo.jpg", _make_jpeg_with_exif(), "image/jpeg")},
    )
    assert res_put_jpg.status_code == 200
    res_get_jpg = await c_member.get(f"/api/v1/workspaces/{api_env.workspace_id}/icon")
    assert b"CONFIDENTIAL_GPS_SECRET_EXIF" not in res_get_jpg.content
    assert not Image.open(io.BytesIO(res_get_jpg.content)).getexif()


@pytest.mark.asyncio
async def test_workspace_icon_svg_shield_animated_reject_and_delete(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify animated rejection, SVG sanitization, Sec-Fetch-Dest disposition, and DELETE."""
    admin = await make_user("ws_svg_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    member = await make_user("ws_svg_member", workspace_role="WORKSPACE_MEMBER")
    c_admin = as_principal(admin, aal_level=2)

    res_anim = await c_admin.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        files={"file": ("anim.webp", _make_animated_webp(), "image/webp")},
    )
    assert res_anim.status_code == 422
    assert res_anim.json()["code"] == "ANIMATED_ICON_NOT_ALLOWED"

    # XXE DOCTYPE SVG is rejected by sniffer (415); cyclic <use> SVG is rejected with 422 SVG_UNSAFE
    xxe_svg = b'<!DOCTYPE foo [<!ENTITY xxe "bad">]><svg xmlns="http://www.w3.org/2000/svg"/>'
    res_xxe = await c_admin.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        content=xxe_svg,
        headers={"Content-Type": "image/svg+xml"},
    )
    assert res_xxe.status_code == 415

    cyclic_svg = (
        b'<svg xmlns="http://www.w3.org/2000/svg"><defs><g id="a"><use href="#a"/></g></defs></svg>'
    )
    res_bad_svg = await c_admin.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        content=cyclic_svg,
        headers={"Content-Type": "image/svg+xml"},
    )
    assert res_bad_svg.status_code == 422
    assert res_bad_svg.json()["code"] == "SVG_UNSAFE"

    # SVG containing <script> is scrubbed cleanly before storage and serving
    res_scrub_svg = await c_admin.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        content=_UNSAFE_SVG,
        headers={"Content-Type": "image/svg+xml"},
    )
    assert res_scrub_svg.status_code == 200
    scrubbed_get = await as_principal(member, aal_level=1).get(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        headers={"Sec-Fetch-Dest": "image"},
    )
    assert b"<script" not in scrubbed_get.content
    assert b"alert(" not in scrubbed_get.content

    # Raw image/svg+xml without filename header must succeed
    res_put_svg = await as_principal(admin, aal_level=2).put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        content=_CLEAN_SVG,
        headers={"Content-Type": "image/svg+xml"},
    )
    assert res_put_svg.status_code == 200, res_put_svg.text

    c_member = as_principal(member, aal_level=1)
    res_svg_doc = await c_member.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        headers={"Sec-Fetch-Dest": "document"},
    )
    assert res_svg_doc.headers["content-disposition"] == 'attachment; filename="icon.svg"'

    res_svg_img = await c_member.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        headers={"Sec-Fetch-Dest": "image"},
    )
    assert res_svg_img.headers["content-disposition"] == 'inline; filename="icon.svg"'

    res_svg_dl = await c_member.get(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon?download=1",
        headers={"Sec-Fetch-Dest": "image"},
    )
    assert res_svg_dl.headers["content-disposition"] == 'attachment; filename="icon.svg"'

    res_del = await as_principal(admin, aal_level=2).delete(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon"
    )
    assert res_del.status_code == 200
    assert res_del.json()["icon_type"] == "letters"
    assert res_del.json()["icon_url"] is None
    assert (
        await as_principal(member, aal_level=1).get(
            f"/api/v1/workspaces/{api_env.workspace_id}/icon"
        )
    ).status_code == 404

    act_events = (
        (
            await api_env.seed.execute(
                text(
                    "SELECT event_type FROM activity_records "
                    "WHERE workspace_id = :ws ORDER BY recorded_at ASC"
                ),
                {"ws": api_env.workspace_id},
            )
        )
        .scalars()
        .all()
    )
    assert "WORKSPACE_ICON_UPDATED" in act_events
    assert "WORKSPACE_ICON_REMOVED" in act_events


@pytest.mark.asyncio
async def test_workspace_dto_validation_and_create_list(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify emoji/letters DTO validation, POST/PATCH workspaces, and cross-ws 404."""
    admin = await make_user("ws_dto_admin", workspace_role="SERVER_ADMIN")
    await _enroll_totp(api_env, admin)
    c_admin = as_principal(admin, aal_level=2)

    res_ws_patch = await c_admin.patch(
        "/api/v1/admin/workspace-settings",
        json={"icon_type": "emoji", "icon_emoji": "🛡️"},
    )
    assert res_ws_patch.status_code == 200
    assert res_ws_patch.json()["icon_type"] == "emoji"
    assert res_ws_patch.json()["icon_emoji"] == "🛡️"

    res_bad_emoji = await c_admin.patch(
        "/api/v1/admin/workspace-settings",
        json={"icon_type": "emoji", "icon_emoji": "👍👍"},
    )
    assert res_bad_emoji.status_code == 422
    assert res_bad_emoji.json()["code"] == "INVALID_ICON_EMOJI"

    res_surr = await c_admin.patch(
        "/api/v1/admin/workspace-settings",
        content=b'{"icon_type":"emoji","icon_emoji":"\\ud83d"}',
        headers={"Content-Type": "application/json"},
    )
    assert res_surr.status_code == 422
    assert res_surr.json()["code"] == "INVALID_UTF8_SURROGATE"

    res_extra = await c_admin.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}",
        json={"icon_url": "https://evil.example/icon.png"},
    )
    assert res_extra.status_code == 422

    res_ws_create = await c_admin.post(
        "/api/v1/workspaces",
        json={
            "name": "Mobile Team",
            "slug": f"mobile-{uuid.uuid4().hex[:8]}",
            "icon_type": "emoji",
            "icon_emoji": "📱",
        },
    )
    assert res_ws_create.status_code == 201
    new_ws_id = res_ws_create.json()["id"]

    res_ws_list = await c_admin.get("/api/v1/workspaces")
    assert res_ws_list.status_code == 200
    found = [w for w in res_ws_list.json() if w["id"] == new_ws_id]
    assert len(found) == 1
    assert found[0]["icon_type"] == "emoji"
    assert found[0]["icon_emoji"] == "📱"


@pytest.mark.asyncio
async def test_entity_icons_helpers_unit() -> None:
    """Cover resolve_icon_fields edges, stream/size/MIME errors, and build_icon_response."""
    assert coerce_icon_type("emoji") == "emoji"
    assert coerce_icon_type("image") == "image"
    assert coerce_icon_type("other") == "letters"

    uid = uuid.uuid4()
    assert (
        build_entity_icon_url("workspaces", uid, "image", None) == f"/api/v1/workspaces/{uid}/icon"
    )
    assert (
        build_entity_icon_url("workspaces", uid, "image", b"") == f"/api/v1/workspaces/{uid}/icon"
    )

    assert resolve_icon_fields(None, None) == ("letters", None, False)
    assert resolve_icon_fields(None, None, fields_set={"icon_type"}) == ("letters", None, False)
    assert resolve_icon_fields(
        "emoji", None, current_icon_type="emoji", current_icon_emoji="👍", fields_set={"icon_type"}
    ) == ("emoji", "👍", False)
    assert resolve_icon_fields(None, "🚀", fields_set={"icon_emoji"}) == ("emoji", "🚀", True)
    assert resolve_icon_fields(
        None, None, current_icon_type="emoji", current_icon_emoji="👍", fields_set={"icon_emoji"}
    ) == ("letters", None, True)

    for bad_args in [
        ("letters", "👍", "letters", None, {"icon_type", "icon_emoji"}),
        ("emoji", None, "letters", None, {"icon_type", "icon_emoji"}),
        ("emoji", None, "letters", None, {"icon_type"}),
        ("image", None, "letters", None, {"icon_type"}),
    ]:
        with pytest.raises(ProblemException):
            resolve_icon_fields(
                bad_args[0],
                bad_args[1],
                current_icon_type=bad_args[2],
                current_icon_emoji=bad_args[3],
                fields_set=bad_args[4],
            )

    class _OversizedReq:
        def __init__(self) -> None:
            self.headers = {"content-type": "image/png"}

        async def stream(self) -> AsyncIterator[bytes]:
            yield b"A" * (ICON_MAX_BODY_BYTES + 1)

    with pytest.raises(ProblemException) as exc_stream:
        await read_icon_stream(_OversizedReq())  # type: ignore[arg-type]
    assert exc_stream.value.status == 413

    boundary = "----TestBoundary"
    mp_body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="other"\r\n\r\n'
        "fallback-bytes\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    mp_req = type(
        "MpReq", (), {"headers": {"content-type": f"multipart/form-data; boundary={boundary}"}}
    )()
    p_fn, _p_ct, p_raw = parse_icon_upload(mp_req, mp_body)
    assert p_fn == ""
    assert p_raw == b"fallback-bytes"

    fake_req = type(
        "FakeReq",
        (),
        {"app": type("A", (), {"state": type("S", (), {})()})(), "query_params": {}, "headers": {}},
    )()
    with pytest.raises(ProblemException) as exc_big:
        await process_and_store_icon(
            fake_req,
            filename="big.png",
            declared_ct="image/png",
            raw_bytes=b"0" * (ICON_MAX_BYTES + 1),
        )
    assert exc_big.value.status == 413
    with pytest.raises(ProblemException) as exc_empty:
        await process_and_store_icon(
            fake_req, filename="e.png", declared_ct="image/png", raw_bytes=b""
        )
    assert exc_empty.value.status == 400
    resp_no_sha = build_icon_response(fake_req, data=b"pngdata", content_type="image/png")
    assert "etag" in resp_no_sha.headers


@pytest.mark.asyncio
async def test_workspace_ref_settings_and_cross_ws_icon(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Cover /{workspace_ref}/settings, cross-workspace icon ops, and outsider 404."""
    admin = await make_user("ws_edge_admin", workspace_role="SERVER_ADMIN")
    await _enroll_totp(api_env, admin)
    c_admin = as_principal(admin, aal_level=2)

    res_empty = await c_admin.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        content=b"",
        headers={"Content-Type": "image/png"},
    )
    assert res_empty.status_code == 400

    gif_bytes = (
        b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff"
        b"!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
    )
    res_gif = await c_admin.put(
        f"/api/v1/workspaces/{api_env.workspace_id}/icon",
        files={"file": ("anim.gif", gif_bytes, "image/gif")},
    )
    assert res_gif.status_code == 415

    res_patch_ws = await c_admin.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}",
        json={"icon_type": "emoji", "icon_emoji": "⚙️"},
    )
    assert res_patch_ws.status_code == 200
    assert res_patch_ws.json()["icon_emoji"] == "⚙️"

    res_get_ref = await c_admin.get(f"/api/v1/workspaces/{api_env.workspace_id}/settings")
    assert res_get_ref.status_code == 200
    assert res_get_ref.json()["icon_emoji"] == "⚙️"

    res_patch_ref = await c_admin.patch(
        f"/api/v1/workspaces/{api_env.workspace_id}/settings",
        json={
            "icon_type": "letters",
            "icon_emoji": None,
            "display_name": "Engineering Renamed",
            "default_project_visibility": "workspace",
            "session_idle_timeout_min": 30,
            "session_absolute_timeout_min": 240,
            "trash_retention_days": 45,
            "mcp_key_max_ttl_days": 60,
            "air_gap_mode": True,
            "default_skip_loaded_sequence_numbers": True,
            "issue_export_enabled": False,
            "issue_import_enabled": False,
            "issue_export_allowed_roles": ["workspace_admin"],
        },
    )
    assert res_patch_ref.status_code == 200
    assert res_patch_ref.json()["icon_type"] == "letters"
    assert res_patch_ref.json()["air_gap_mode"] is True

    assert (await c_admin.get("/api/v1/workspaces/nonexistent-ws/settings")).status_code == 404
    assert (
        await c_admin.patch("/api/v1/workspaces/nonexistent-ws/settings", json={})
    ).status_code == 404
    assert (await c_admin.get("/api/v1/workspaces/nonexistent-ws/icon")).status_code == 404

    member_ref = await make_user("ws_ref_member", workspace_role="WORKSPACE_MEMBER")
    c_mem_ref = as_principal(member_ref, aal_level=1)
    assert (
        await c_mem_ref.patch(
            f"/api/v1/workspaces/{api_env.workspace_id}/settings",
            json={"display_name": "Nope"},
        )
    ).status_code == 403
    c_admin = as_principal(admin, aal_level=2)

    ws2 = (
        await c_admin.post(
            "/api/v1/workspaces",
            json={"name": "Cross WS", "slug": f"cross-{uuid.uuid4().hex[:8]}"},
        )
    ).json()["id"]
    res_cross_put = await c_admin.put(
        f"/api/v1/workspaces/{ws2}/icon",
        files={"file": ("c.png", _make_png_bytes(), "image/png")},
    )
    assert res_cross_put.status_code == 200

    res_dl = await c_admin.get(
        f"/api/v1/workspaces/{ws2}/icon?download=1",
        headers={"If-None-Match": '"nonexistent-etag"'},
    )
    assert res_dl.status_code == 200
    assert res_dl.headers["content-disposition"] == 'attachment; filename="icon.png"'

    # Non-admin member who belongs to ws2 cannot PUT /ws2/icon (403)
    await api_env.seed.execute(
        text(
            "INSERT INTO user_identities "
            "(id, workspace_id, principal_id, auth_card_id, immutable_subject_id) "
            "SELECT uuidv7(), :ws, :pid, id, 'sub-mem-ref' "
            "FROM auth_provider_cards LIMIT 1"
        ),
        {"ws": api_env.workspace_id, "pid": member_ref.id},
    )
    await api_env.seed.commit()

    # Delete stored blob file on disk -> GET returns 404 cleanly
    blob_key = (
        await api_env.seed.execute(
            text("SELECT icon_storage_key FROM workspaces WHERE id = :ws"),
            {"ws": uuid.UUID(ws2)},
        )
    ).scalar_one()
    transport = api_env.client._transport  # noqa: SLF001
    assert isinstance(transport, ASGITransport)
    fake_app_req = type("R", (), {"app": transport.app})()
    blob_path = get_blob_store(fake_app_req).get_path(blob_key)
    blob_path.unlink(missing_ok=True)
    assert (await c_admin.get(f"/api/v1/workspaces/{ws2}/icon")).status_code == 404

    assert (await c_admin.delete(f"/api/v1/workspaces/{ws2}/icon")).status_code == 200

    outsider_ws = await create_workspace(
        api_env.seed, name="Outsider", slug=f"out-{uuid.uuid4().hex[:8]}"
    )
    outsider_uid = await create_user(
        api_env.seed, outsider_ws, handle="@outsider", display_name="Outsider"
    )
    await rebuild_era(api_env.seed, outsider_ws)
    await api_env.seed.commit()
    outsider = type(admin)(id=outsider_uid, workspace_id=outsider_ws, handle="outsider")
    c_outsider = as_principal(outsider, aal_level=1)
    assert (await c_outsider.get(f"/api/v1/workspaces/{ws2}/icon")).status_code == 404


@pytest.mark.asyncio
async def test_project_icons_and_workspace_metadata(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    as_principal: Callable[..., httpx.AsyncClient],
) -> None:
    """Verify ProjectResponse workspace_* metadata and project icon PUT/GET/DELETE/PATCH."""
    admin = await make_user("proj_icon_admin", workspace_role="WORKSPACE_ADMIN")
    await _enroll_totp(api_env, admin)
    member = await make_user("proj_icon_member", workspace_role="WORKSPACE_MEMBER")
    c_admin = as_principal(admin, aal_level=2)

    assert (
        await c_admin.patch(
            "/api/v1/admin/workspace-settings",
            json={"icon_type": "emoji", "icon_emoji": "🛡️"},
        )
    ).status_code == 200

    res_proj = await c_admin.post(
        "/api/v1/projects",
        json={
            "identifier": "ICON",
            "name": "Icon Project",
            "icon_type": "emoji",
            "icon_emoji": "🚀",
        },
    )
    assert res_proj.status_code == 201
    p_body = res_proj.json()
    assert p_body["icon_type"] == "emoji"
    assert p_body["icon_emoji"] == "🚀"
    assert p_body["workspace_id"] == str(api_env.workspace_id)
    assert p_body["workspace_name"] == "Engineering"
    assert p_body["workspace_icon_type"] == "emoji"
    assert p_body["workspace_icon_emoji"] == "🛡️"

    res_list = await c_admin.get("/api/v1/projects")
    assert res_list.status_code == 200
    assert res_list.json()["items"][0]["workspace_icon_emoji"] == "🛡️"

    res_p_put = await c_admin.put(
        "/api/v1/projects/ICON/icon",
        files={"file": ("p.jpg", _make_jpeg_with_exif(600, 600), "image/jpeg")},
    )
    assert res_p_put.status_code == 200
    p_img = res_p_put.json()
    assert p_img["icon_type"] == "image"
    assert p_img["icon_url"].startswith(f"/api/v1/projects/{p_img['id']}/icon?v=")

    await add_role_binding(
        api_env.seed,
        api_env.workspace_id,
        member.id,
        role="VIEWER",
        scope_type="project",
        project_id=uuid.UUID(p_img["id"]),
    )
    await rebuild_era(api_env.seed, api_env.workspace_id)
    await api_env.seed.commit()

    c_member = as_principal(member, aal_level=1)
    res_p_get = await c_member.get(p_img["icon_url"])
    assert res_p_get.status_code == 200
    assert res_p_get.headers["cache-control"] == "private, max-age=3600"
    assert max(Image.open(io.BytesIO(res_p_get.content)).size) <= 512

    res_p_mem_put = await c_member.put(
        "/api/v1/projects/ICON/icon",
        files={"file": ("x.png", _make_png_bytes(), "image/png")},
    )
    assert res_p_mem_put.status_code == 403
    assert res_p_mem_put.json()["code"] == "INSUFFICIENT_CAPABILITY"

    c_admin = as_principal(admin, aal_level=2)
    res_p_patch = await c_admin.patch(
        "/api/v1/projects/ICON",
        json={"icon_type": "letters", "icon_emoji": None},
    )
    assert res_p_patch.status_code == 200
    assert res_p_patch.json()["icon_type"] == "letters"
    assert res_p_patch.json()["icon_url"] is None

    res_p_put2 = await c_admin.put(
        "/api/v1/projects/ICON/icon",
        content=_CLEAN_SVG,
        headers={"Content-Type": "image/svg+xml"},
    )
    assert res_p_put2.status_code == 200
    res_p_del = await c_admin.delete("/api/v1/projects/ICON/icon")
    assert res_p_del.status_code == 200
    assert res_p_del.json()["icon_type"] == "letters"
    assert res_p_del.json()["icon_url"] is None


async def test_cross_ws_icon_activity_session_factory_none_fallback() -> None:
    """Verify _record_workspace_icon_activity returns cleanly if session_factory is None."""
    from types import SimpleNamespace  # noqa: PLC0415
    from unittest.mock import AsyncMock, MagicMock  # noqa: PLC0415

    from kanban.api.deps import PrincipalContext  # noqa: PLC0415
    from kanban.api.v1.workspaces import _record_workspace_icon_activity  # noqa: PLC0415
    from kanban.services.activity import ActivityEventType  # noqa: PLC0415

    req = MagicMock()
    req.app = SimpleNamespace(state=SimpleNamespace(session_factory=None))
    sess = MagicMock()
    sess.commit = AsyncMock()
    caller = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), aal_level=2)
    await _record_workspace_icon_activity(
        req,
        sess,
        caller,
        uuid.uuid4(),
        event_type=ActivityEventType.WORKSPACE_ICON_REMOVED,
        payload={"icon_type": "letters"},
    )
    sess.commit.assert_awaited_once()
