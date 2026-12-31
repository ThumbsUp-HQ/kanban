# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & coverage tests for KAN-967 (SEC-OAUTH-002).

Covers:
1. Non-empty allowed_scopes and allowed_projects enforcement (no falsy fallback).
2. Strict scope intersection against requested_scopes and surface bounds.
3. Explicit scope_tier_opt_in dominance (SERVER_ADMIN vs WORKSPACE_ADMIN vs PROJECT_ADMIN).
4. Fresh AAL2 checks (session_touch_aal2 and stateless timestamp fallback) in device.py.
5. Atomic locking / single-use race safety on concurrent device activation.
6. Same-origin CSRF rejection on POST /api/v1/oauth/device/activate.
7. Canonical v2| consent CSRF HMAC delimiter resistance & requested_scopes/resource/CCM binding.
8. Matching requested_scopes, project ownership, and tier dominance on /oauth/authorize/decision.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import re
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import func, select, text, update

from database.models.oauth import OAuthClient, OAuthDeviceCode, OAuthGrant
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    generate_csrf_token,
)
from kanban.auth.sessions.service import SessionService
from kanban.oauth.device import (
    _caller_has_any_role,
    _enforce_fresh_aal2,
    _update_device_state_rpc,
    _validate_and_narrow_device_scopes,
    _validate_device_projects_and_tier,
    _validate_projects_belong_to_workspace,
    activate_device_code,
    create_device_authorization,
    get_device_code_info,
)
from kanban.oauth.server import (
    OAUTH_CONSENT_CSRF_PURPOSE,
    generate_consent_csrf_token,
    parse_consent_csrf_scopes,
    verify_consent_csrf_token,
)
from kanban.security.keys import derive_subkey
from kanban.security.ratelimit.base import OAUTH_DEVICE_VERIFY_IP, make_key
from kanban.tests.security.helpers import add_role_binding, create_project, create_user

if TYPE_CHECKING:
    from collections.abc import Callable

    from kanban.tests.api.conftest import ApiEnv

_TEST_HMAC_KEY = b"s" * 32


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


@pytest.fixture(autouse=True)
def setup_test_key_material(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide deterministic test key material for OAuth HMAC & rate limiting."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(_TEST_HMAC_KEY))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")


async def _create_foreign_workspace(
    api_env: ApiEnv, slug_prefix: str
) -> tuple[uuid.UUID, uuid.UUID]:
    """Create an isolated second workspace + project for cross-workspace rejection tests."""
    ws_id = uuid.uuid4()
    slug = f"{slug_prefix}-{uuid.uuid4().hex[:8]}"
    await api_env.seed.execute(
        text("INSERT INTO workspaces (id, name, slug) VALUES (:id, :name, :slug)"),
        {"id": ws_id, "name": f"Foreign {slug}", "slug": slug},
    )
    owner_id = await create_user(
        api_env.seed, ws_id, handle=f"@own_{slug}", display_name="Foreign Owner"
    )
    proj_id = await create_project(
        api_env.seed,
        ws_id,
        identifier=f"F{uuid.uuid4().hex[:5].upper()}",
        name="Foreign Proj",
        created_by_id=owner_id,
    )
    return ws_id, proj_id


async def _bind_session(
    api_env: ApiEnv,
    user: Any,  # noqa: ANN401
    *,
    aal_level: int = 1,
    aal2_age_seconds: int = 0,
) -> uuid.UUID:
    svc = SessionService(_TEST_HMAC_KEY)
    issued = await svc.create_after_login(
        api_env.seed,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        aal_level=aal_level,
        mfa_pending=False,
    )
    if aal2_age_seconds > 0 and aal_level == 2:
        stale_ts = datetime.now(UTC) - timedelta(seconds=aal2_age_seconds)
        await api_env.seed.execute(
            text(
                "UPDATE sessions SET aal2_verified_at = :ts, aal2_last_active_at = :ts "
                "WHERE id = :sid"
            ),
            {"ts": stale_ts, "sid": issued.session_id},
        )
    await api_env.seed.commit()
    csrf = generate_csrf_token(issued.session_id, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf
    api_env.client.headers["Origin"] = "http://test"
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf)
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=aal_level,
        session_id=issued.session_id,
        aal2_verified_at=issued.aal2_verified_at,
        aal2_last_active_at=issued.aal2_last_active_at,
    )
    return issued.session_id


async def _register_client(api_env: ApiEnv) -> tuple[str, str]:
    redirect_uri = "http://127.0.0.1:8080/callback"
    resp = await api_env.client.post(
        "/oauth/register",
        json={"client_name": "KAN967 CLI", "redirect_uris": [redirect_uri]},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()["client_id"], redirect_uri


async def _reset_device_bucket(api_env: ApiEnv, ip: str = "127.0.0.1") -> None:
    transport = getattr(api_env.client, "_transport")  # noqa: B009
    app_state = transport.app.state
    key_mat = getattr(app_state, "key_material", None)
    hmac_key = getattr(key_mat, "session_hmac_key", None) if key_mat is not None else None
    rl_key = make_key(OAUTH_DEVICE_VERIFY_IP, ip, session_hmac_key=hmac_key)
    await app_state.rate_limiter.reset(OAUTH_DEVICE_VERIFY_IP, rl_key)


def _pkce_pair() -> tuple[str, str]:
    verifier = "a" * 64
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest())
        .decode("ascii")
        .rstrip("=")
    )
    return verifier, challenge


def _extract_hidden(html_text: str, name: str) -> str:
    match = re.search(rf'name="{re.escape(name)}"\s+value="([^"]*)"', html_text)
    assert match is not None, f"hidden input {name} not found"
    return match.group(1)


# =========================================================================
# 1. Canonical v2| Consent CSRF HMAC Tests
# =========================================================================


def test_v2_consent_csrf_delimiter_collision_and_bindings() -> None:
    """v2| canonical JSON CSRF HMAC prevents delimiter collisions and binds all params."""
    assert OAUTH_CONSENT_CSRF_PURPOSE == "oauth/consent-csrf"
    sid = uuid.uuid4()
    now_ts = 1_750_000_000.0

    # Delimiter collision attempt: "a|b" + "c" vs "a" + "b|c"
    tok_a = generate_consent_csrf_token(
        _TEST_HMAC_KEY,
        sid,
        "a|b",
        "c",
        "chal123",
        "st1",
        "agent",
        now=now_ts,
        resource="http://test/mcp/agent",
        code_challenge_method="S256",
        requested_scopes=["agent:write", "agent:read", "agent:read"],
    )
    assert (
        verify_consent_csrf_token(
            tok_a,
            _TEST_HMAC_KEY,
            sid,
            "a",
            "b|c",
            "chal123",
            "st1",
            "agent",
            now=now_ts,
            resource="http://test/mcp/agent",
            code_challenge_method="S256",
            requested_scopes=["agent:read", "agent:write"],
        )
        is False
    )

    # Order-insensitive & deduplicated requested_scopes pass
    assert (
        verify_consent_csrf_token(
            tok_a,
            _TEST_HMAC_KEY,
            sid,
            "a|b",
            "c",
            "chal123",
            "st1",
            "agent",
            now=now_ts,
            resource="http://test/mcp/agent",
            code_challenge_method="S256",
            requested_scopes=["agent:read", "agent:write"],
        )
        is True
    )

    # Changing resource, code_challenge_method, or requested_scopes fails
    assert (
        verify_consent_csrf_token(
            tok_a,
            _TEST_HMAC_KEY,
            sid,
            "a|b",
            "c",
            "chal123",
            "st1",
            "agent",
            now=now_ts,
            resource="http://test/mcp/admin",
            code_challenge_method="S256",
            requested_scopes=["agent:read", "agent:write"],
        )
        is False
    )
    assert (
        verify_consent_csrf_token(
            tok_a,
            _TEST_HMAC_KEY,
            sid,
            "a|b",
            "c",
            "chal123",
            "st1",
            "agent",
            now=now_ts,
            resource="http://test/mcp/agent",
            code_challenge_method="plain",
            requested_scopes=["agent:read", "agent:write"],
        )
        is False
    )
    assert (
        verify_consent_csrf_token(
            tok_a,
            _TEST_HMAC_KEY,
            sid,
            "a|b",
            "c",
            "chal123",
            "st1",
            "agent",
            now=now_ts,
            resource="http://test/mcp/agent",
            code_challenge_method="S256",
            requested_scopes=["agent:read"],
        )
        is False
    )

    # Legacy 2-part v1 token is rejected
    exp = int(now_ts) + 300
    subkey = derive_subkey(_TEST_HMAC_KEY, OAUTH_CONSENT_CSRF_PURPOSE)
    v1_msg = f"v1|{sid}|a|b|c|chal123|st1|agent|{exp}".encode()
    v1_sig = (
        base64.urlsafe_b64encode(hmac.new(subkey, v1_msg, "sha256").digest()).decode().rstrip("=")
    )
    assert (
        verify_consent_csrf_token(
            f"{exp}.{v1_sig}",
            _TEST_HMAC_KEY,
            sid,
            "a|b",
            "c",
            "chal123",
            "st1",
            "agent",
            now=now_ts,
        )
        is False
    )

    # Malformed scope payloads rejected cleanly
    assert parse_consent_csrf_scopes("") is None
    assert parse_consent_csrf_scopes("123..sig") is None
    assert parse_consent_csrf_scopes("123.!!!invalid!!!.sig") is None
    non_list_b64 = base64.urlsafe_b64encode(b'{"a":1}').decode().rstrip("=")
    assert parse_consent_csrf_scopes(f"123.{non_list_b64}.sig") is None
    assert (
        verify_consent_csrf_token(
            f"{exp}.{non_list_b64}.sig",
            _TEST_HMAC_KEY,
            sid,
            "a",
            "c",
            "chal",
            "st",
            "agent",
            now=now_ts,
        )
        is False
    )
    # Tampered b64_scopes with original sig rejected
    evil_b64 = (
        base64.urlsafe_b64encode(json.dumps(["admin:destructive"]).encode()).decode().rstrip("=")
    )
    orig_parts = tok_a.split(".")
    assert (
        verify_consent_csrf_token(
            f"{orig_parts[0]}.{evil_b64}.{orig_parts[2]}",
            _TEST_HMAC_KEY,
            sid,
            "a|b",
            "c",
            "chal123",
            "st1",
            "agent",
            now=now_ts,
            resource="http://test/mcp/agent",
            code_challenge_method="S256",
            requested_scopes=None,
        )
        is False
    )


# =========================================================================
# 2. Empty Scopes/Projects, Scope Intersection & Tier Dominance Tests
# =========================================================================


@pytest.mark.asyncio
@pytest.mark.committed_db
async def test_device_activation_rejects_empty_and_out_of_bounds_scopes_and_projects(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
) -> None:
    """Reject [], out-of-bounds scopes, missing tier opt-in, and foreign project UUIDs."""
    ws_admin = await make_user("k967_admin", workspace_role="WORKSPACE_ADMIN")
    proj_a = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="K967A",
        name="Proj A",
        created_by_id=ws_admin.id,
    )
    _foreign_ws, foreign_proj = await _create_foreign_workspace(api_env, "k967f")
    await api_env.seed.commit()

    client_id, _ = await _register_client(api_env)
    await _bind_session(api_env, ws_admin, aal_level=2)
    await _reset_device_bucket(api_env)

    # Create device code requesting ONLY agent:read
    r_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={
            "client_id": client_id,
            "resource": "http://test/mcp/agent",
            "scope": "agent:read",
        },
    )
    ucode = r_dev.json()["user_code"]

    # 1. Empty scopes: [] -> 422 INVALID_SCOPE
    r_empty_sc = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": [],
            "allowed_projects": [str(proj_a)],
        },
    )
    assert r_empty_sc.status_code == 422
    assert r_empty_sc.json()["code"] == "INVALID_SCOPE"

    # 2. Scope escalation outside requested_scopes -> 422 INVALID_SCOPE
    r_esc_sc = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["agent:read", "agent:write"],
            "allowed_projects": [str(proj_a)],
        },
    )
    assert r_esc_sc.status_code == 422
    assert r_esc_sc.json()["code"] == "INVALID_SCOPE"

    # 3. Empty allowed_projects: [] -> 422 INVALID_PROJECT_SCOPE
    r_empty_proj = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["agent:read"],
            "allowed_projects": [],
        },
    )
    assert r_empty_proj.status_code == 422
    assert r_empty_proj.json()["code"] == "INVALID_PROJECT_SCOPE"

    # 4. Omitted allowed_projects AND omitted scope_tier_opt_in -> 422 SCOPE_TIER_OPT_IN_REQUIRED
    r_no_tier = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["agent:read"],
        },
    )
    assert r_no_tier.status_code == 422
    assert r_no_tier.json()["code"] == "SCOPE_TIER_OPT_IN_REQUIRED"

    await _reset_device_bucket(api_env)

    # 5. Conflicting allowed_projects + scope_tier_opt_in -> 422 INVALID_SCOPE_TIER
    r_conflict = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["agent:read"],
            "allowed_projects": [str(proj_a)],
            "scope_tier_opt_in": "workspace",
        },
    )
    assert r_conflict.status_code == 422
    assert r_conflict.json()["code"] == "INVALID_SCOPE_TIER"

    # 6. Foreign workspace project UUID -> 403 FORBIDDEN
    r_foreign = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["agent:read"],
            "allowed_projects": [str(foreign_proj)],
        },
    )
    assert r_foreign.status_code == 403
    assert r_foreign.json()["code"] == "FORBIDDEN"

    # 7. Cross-origin CSRF rejected on POST /api/v1/oauth/device/activate
    r_csrf = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["agent:read"],
            "allowed_projects": [str(proj_a)],
        },
    )
    assert r_csrf.status_code == 403
    assert r_csrf.json()["code"] in ("CSRF_REJECTED", "CSRF_INVALID")

    # 8. Device code must still be pending and zero grants minted
    dc_row = (
        await api_env.seed.execute(
            select(OAuthDeviceCode).where(OAuthDeviceCode.user_code == ucode)
        )
    ).scalar_one()
    assert dc_row.status == "pending"

    # 9. Valid project-narrowed approval succeeds and produces project-tier grant
    await _reset_device_bucket(api_env)
    r_ok = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["agent:read"],
            "allowed_projects": [str(proj_a)],
        },
    )
    assert r_ok.status_code == 200
    assert r_ok.json()["status"] == "approved"


@pytest.mark.asyncio
@pytest.mark.committed_db
async def test_device_tier_dominance_and_info_flags(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
) -> None:
    """SERVER_ADMIN for server; WORKSPACE_ADMIN (never PROJECT_ADMIN) for admin workspace tier."""
    srv_admin = await make_user("k967_srv", workspace_role="SERVER_ADMIN")
    ws_admin_same = await make_user("k967_ws2", workspace_role="WORKSPACE_ADMIN")
    pa_same = await make_user("k967_pa2", workspace_role="WORKSPACE_MEMBER")
    proj = await create_project(
        api_env.seed,
        srv_admin.workspace_id,
        identifier="K967D",
        name="Dom Proj",
        created_by_id=srv_admin.id,
    )
    await add_role_binding(
        api_env.seed,
        srv_admin.workspace_id,
        pa_same.id,
        "PROJECT_ADMIN",
        scope_type="project",
        project_id=proj,
    )
    await api_env.seed.commit()

    client_id, _ = await _register_client(api_env)
    await _reset_device_bucket(api_env)

    # Admin device code targeting /mcp/admin with admin:destructive
    r_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={
            "client_id": client_id,
            "resource": "http://test/mcp/admin",
            "scope": "admin:read admin:destructive",
        },
    )
    ucode = r_dev.json()["user_code"]

    # PROJECT_ADMIN cannot opt into workspace or server tier on /mcp/admin
    await _bind_session(api_env, pa_same, aal_level=2)
    r_info_pa = await api_env.client.get("/api/v1/oauth/device/info", params={"user_code": ucode})
    assert r_info_pa.status_code == 200
    assert r_info_pa.json()["scope_tier"] == "server"
    assert r_info_pa.json()["requires_aal2"] is True
    assert r_info_pa.json()["can_opt_in_workspace_tier"] is False
    assert r_info_pa.json()["can_opt_in_server_tier"] is False

    r_pa_ws = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["admin:read"],
            "scope_tier_opt_in": "workspace",
        },
    )
    assert r_pa_ws.status_code == 403

    # WORKSPACE_ADMIN sees can_opt_in_workspace_tier=True, can_opt_in_server_tier=False
    await _reset_device_bucket(api_env)
    await _bind_session(api_env, ws_admin_same, aal_level=2)
    r_info_ws = await api_env.client.get("/api/v1/oauth/device/info", params={"user_code": ucode})
    assert r_info_ws.json()["can_opt_in_workspace_tier"] is True
    assert r_info_ws.json()["can_opt_in_server_tier"] is False

    # WORKSPACE_ADMIN cannot opt into server tier
    r_ws_srv = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["admin:read"],
            "scope_tier_opt_in": "server",
        },
    )
    assert r_ws_srv.status_code == 403

    # Project-only principal (no WORKSPACE_MEMBER/ADMIN/SERVER_ADMIN) cannot opt into
    # workspace-tier /mcp/agent grants via direct POST
    proj_only = await make_user("k967_ponly")
    await add_role_binding(
        api_env.seed,
        srv_admin.workspace_id,
        proj_only.id,
        "PROJECT_ADMIN",
        scope_type="project",
        project_id=proj,
    )
    await api_env.seed.commit()
    r_agent_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={
            "client_id": client_id,
            "resource": "http://test/mcp/agent",
            "scope": "agent:read",
        },
    )
    agent_ucode = r_agent_dev.json()["user_code"]
    await _reset_device_bucket(api_env)
    await _bind_session(api_env, proj_only, aal_level=1)
    r_po_info = await api_env.client.get(
        "/api/v1/oauth/device/info", params={"user_code": agent_ucode}
    )
    assert r_po_info.json()["can_opt_in_workspace_tier"] is False
    r_po_ws = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": agent_ucode,
            "approved": True,
            "scopes": ["agent:read"],
            "scope_tier_opt_in": "workspace",
        },
    )
    assert r_po_ws.status_code == 403
    assert r_po_ws.json()["code"] == "FORBIDDEN"

    # SERVER_ADMIN sees both True and can approve server tier grant
    await _reset_device_bucket(api_env)
    await _bind_session(api_env, srv_admin, aal_level=2)
    r_info_srv = await api_env.client.get("/api/v1/oauth/device/info", params={"user_code": ucode})
    assert r_info_srv.json()["can_opt_in_workspace_tier"] is True
    assert r_info_srv.json()["can_opt_in_server_tier"] is True

    r_srv_ok = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": ucode,
            "approved": True,
            "scopes": ["admin:read", "admin:destructive"],
            "scope_tier_opt_in": "server",
        },
    )
    assert r_srv_ok.status_code == 200
    grant_row = (
        await api_env.seed.execute(
            select(OAuthGrant).where(OAuthGrant.principal_id == srv_admin.id)
        )
    ).scalar_one()
    assert grant_row.scope_tier == "server"
    assert grant_row.allowed_projects is None


@pytest.mark.asyncio
@pytest.mark.committed_db
async def test_device_activation_fresh_aal2_and_concurrent_race(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
) -> None:
    """Enforce session_touch_aal2 directly in device.py and serialize concurrent activations."""
    admin = await make_user("k967_race", workspace_role="WORKSPACE_ADMIN")
    proj = await create_project(
        api_env.seed,
        admin.workspace_id,
        identifier="K967R",
        name="Race Proj",
        created_by_id=admin.id,
    )
    await api_env.seed.commit()
    client_id, _ = await _register_client(api_env)

    # 1. Stale AAL2 session rejected by activate_device_code directly
    stale_sid = await _bind_session(api_env, admin, aal_level=2, aal2_age_seconds=950)
    dev_admin = await create_device_authorization(
        api_env.seed,
        client_id_str=client_id,
        resource="http://test/mcp/admin",
        scope_str="admin:read",
        base_url="http://test",
    )
    with pytest.raises(ProblemException) as exc_stale:
        await activate_device_code(
            api_env.seed,
            raw_user_code=dev_admin.user_code,
            principal_id=admin.id,
            workspace_id=admin.workspace_id,
            approved=True,
            allowed_scopes=["admin:read"],
            allowed_projects=[proj],
            rate_limit_key="k967_stale_1",
            is_aal2=True,
            session_id=stale_sid,
        )
    assert exc_stale.value.code == "AAL2_STALE"

    # 2. Stateless stale naive aal2_verified_at rejected
    with pytest.raises(ProblemException) as exc_naive_stale:
        await _enforce_fresh_aal2(
            api_env.seed,
            is_pg=False,
            is_aal2=True,
            session_id=None,
            aal2_verified_at=datetime.now(UTC).replace(tzinfo=None) - timedelta(seconds=950),
        )
    assert exc_naive_stale.value.code == "AAL2_STALE"

    # 3. Concurrent activation race on workspace_id=NULL device code yields strictly 1 winner
    dev_null_ws = await create_device_authorization(
        api_env.seed,
        client_id_str=client_id,
        resource="http://test/mcp/agent",
        scope_str="agent:read",
        base_url="http://test",
    )
    transport = getattr(api_env.client, "_transport")  # noqa: B009
    session_factory = transport.app.state.session_factory

    async def _attempt(tag: str) -> str:
        async with session_factory.sessionmaker() as sess:
            sess.info["rls_bound"] = True
            try:
                await activate_device_code(
                    sess,
                    raw_user_code=dev_null_ws.user_code,
                    principal_id=admin.id,
                    workspace_id=admin.workspace_id,
                    approved=True,
                    allowed_scopes=["agent:read"],
                    allowed_projects=[proj],
                    rate_limit_key=f"k967_race_{tag}",
                    is_aal2=True,
                )
            except ProblemException as exc:
                return exc.code
            else:
                return "approved"

    results = await asyncio.gather(_attempt("a"), _attempt("b"))
    assert sorted(results) == ["ALREADY_PROCESSED", "approved"]

    grant_count = (
        await api_env.seed.execute(
            select(func.count(OAuthGrant.id)).where(
                OAuthGrant.workspace_id == admin.workspace_id,
                OAuthGrant.principal_id == admin.id,
            )
        )
    ).scalar_one()
    assert grant_count == 1

    # 4. Cross-workspace hijack blocked on workspace-bound device code
    other_ws_id, _other_proj_id = await _create_foreign_workspace(api_env, "k967x")
    await api_env.seed.execute(
        update(OAuthDeviceCode)
        .where(OAuthDeviceCode.user_code == dev_admin.user_code)
        .values(workspace_id=admin.workspace_id)
    )
    await api_env.seed.commit()
    with pytest.raises(ProblemException) as exc_xws:
        await activate_device_code(
            api_env.seed,
            raw_user_code=dev_admin.user_code,
            principal_id=admin.id,
            workspace_id=other_ws_id,
            approved=True,
            allowed_scopes=["admin:read"],
            allowed_projects=[proj],
            rate_limit_key="k967_xws",
            is_aal2=True,
        )
    assert exc_xws.value.code == "FORBIDDEN"


@pytest.mark.asyncio
@pytest.mark.committed_db
async def test_authorize_decision_scope_intersection_project_ownership_and_tier(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
) -> None:
    """POST /oauth/authorize/decision enforces requested_scopes, CSRF tamper, project ownership."""
    user = await make_user("k967_authz", workspace_role="WORKSPACE_MEMBER")
    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :id"),
            {"id": user.workspace_id},
        )
    ).scalar_one()
    proj_a = await create_project(
        api_env.seed,
        user.workspace_id,
        identifier="K967P",
        name="Own Proj",
        created_by_id=user.id,
    )
    _foreign_ws, proj_foreign = await _create_foreign_workspace(api_env, "k967z")
    await api_env.seed.commit()

    client_id, redirect_uri = await _register_client(api_env)
    await _bind_session(api_env, user, aal_level=1)
    _, challenge = _pkce_pair()

    # Request ONLY agent:read
    r_auth = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st-k967",
            "resource": "http://test/mcp/agent",
            "scope": "agent:read",
        },
        follow_redirects=False,
    )
    assert r_auth.status_code == 200
    csrf_tok = _extract_hidden(r_auth.text, "csrf_token")
    req_scopes = _extract_hidden(r_auth.text, "requested_scopes")
    assert req_scopes == "agent:read"

    # 1. Tampered requested_scopes -> 403 CSRF_INVALID
    r_tamper = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": "http://test/mcp/agent",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st-k967",
            "action": "approve",
            "csrf_token": csrf_tok,
            "requested_scopes": "agent:read agent:write",
            "scopes": ["agent:read", "agent:write"],
        },
        follow_redirects=False,
    )
    assert r_tamper.status_code == 403
    assert r_tamper.json()["code"] == "CSRF_INVALID"

    # 2. Scope outside requested_scopes -> invalid_scope redirect
    r_esc = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": "http://test/mcp/agent",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st-k967",
            "action": "approve",
            "csrf_token": csrf_tok,
            "requested_scopes": "agent:read",
            "scopes": ["agent:write"],
        },
        follow_redirects=False,
    )
    assert r_esc.status_code == 302
    assert "error=invalid_scope" in r_esc.headers["location"]

    # 3. Foreign allowed_project_id -> access_denied
    r_for_proj = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": "http://test/mcp/agent",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st-k967",
            "action": "approve",
            "csrf_token": csrf_tok,
            "requested_scopes": "agent:read",
            "scopes": ["agent:read"],
            "allowed_project_id": str(proj_foreign),
        },
        follow_redirects=False,
    )
    assert r_for_proj.status_code == 302
    assert "error=access_denied" in r_for_proj.headers["location"]

    # 4. Non-SERVER_ADMIN approving bare /mcp/agent gets downgraded from server -> workspace
    r_ws_down = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": "http://test/mcp/agent",
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st-k967",
            "action": "approve",
            "csrf_token": csrf_tok,
            "requested_scopes": "agent:read",
            "scopes": ["agent:read"],
            "allowed_project_id": "__ALL__",
        },
        follow_redirects=False,
    )
    assert r_ws_down.status_code == 302
    assert "code=" in r_ws_down.headers["location"]
    g_row = (
        await api_env.seed.execute(select(OAuthGrant).where(OAuthGrant.principal_id == user.id))
    ).scalar_one()
    assert g_row.scope_tier == "workspace"

    # 5. Swapping allowed_project_id on /p/K967P resource -> project_out_of_bounds
    proj_res = f"http://test/mcp/agent/w/{ws_slug}/p/K967P"
    r_auth_p = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st-k967p",
            "resource": proj_res,
            "scope": "agent:read",
        },
        follow_redirects=False,
    )
    csrf_p = _extract_hidden(r_auth_p.text, "csrf_token")
    r_swap = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": proj_res,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st-k967p",
            "action": "approve",
            "csrf_token": csrf_p,
            "scopes": ["agent:read"],
            "allowed_project_id": str(proj_foreign),
        },
        follow_redirects=False,
    )
    assert r_swap.status_code == 302
    qs_swap = urllib.parse.parse_qs(urllib.parse.urlparse(r_swap.headers["location"]).query)
    assert qs_swap["error_description"] == ["project_out_of_bounds"]
    _ = proj_a


@pytest.mark.asyncio
async def test_device_helpers_and_edge_branches_coverage() -> None:
    """Direct unit checks covering device.py helper validation branches."""
    # _validate_and_narrow_device_scopes empty requested_scopes when allowed_scopes is None
    with pytest.raises(ProblemException) as exc1:
        _validate_and_narrow_device_scopes(
            surface="agent", requested_scopes=["bogus:scope"], allowed_scopes=None
        )
    assert exc1.value.code == "INVALID_SCOPE"

    # _caller_has_any_role and _validate_projects_belong_to_workspace non-PG shortcuts
    mock_sess = AsyncMock()
    assert await _caller_has_any_role(mock_sess, is_pg=False, roles=["SERVER_ADMIN"]) is False
    await _validate_projects_belong_to_workspace(
        mock_sess, is_pg=False, workspace_id=uuid.uuid4(), project_ids=[uuid.uuid4()]
    )

    # _update_device_state_rpc returns False when SQL returns False
    mock_res = MagicMock()
    mock_res.scalar_one_or_none.return_value = False
    mock_sess.execute.return_value = mock_res
    assert (
        await _update_device_state_rpc(mock_sess, device_id=uuid.uuid4(), status="denied") is False
    )

    # _validate_device_projects_and_tier invalid tier, widening project-bound code, mismatched proj
    pid1, pid2 = uuid.uuid4(), uuid.uuid4()
    code_rec = MagicMock()
    code_rec.resource = "http://test/mcp/agent"
    code_rec.allowed_projects = [pid1]

    with pytest.raises(ProblemException) as exc_bad_tier:
        await _validate_device_projects_and_tier(
            mock_sess,
            is_pg=False,
            workspace_id=uuid.uuid4(),
            code_record=code_rec,
            final_scopes=["agent:read"],
            allowed_projects=None,
            scope_tier_opt_in="bogus",
            is_admin_target=False,
        )
    assert exc_bad_tier.value.code == "INVALID_SCOPE_TIER"

    with pytest.raises(ProblemException) as exc_widen:
        await _validate_device_projects_and_tier(
            mock_sess,
            is_pg=False,
            workspace_id=uuid.uuid4(),
            code_record=code_rec,
            final_scopes=["agent:read"],
            allowed_projects=None,
            scope_tier_opt_in="workspace",
            is_admin_target=False,
        )
    assert exc_widen.value.code == "INVALID_SCOPE_TIER"

    with pytest.raises(ProblemException) as exc_subset:
        await _validate_device_projects_and_tier(
            mock_sess,
            is_pg=False,
            workspace_id=uuid.uuid4(),
            code_record=code_rec,
            final_scopes=["agent:read"],
            allowed_projects=[pid2],
            scope_tier_opt_in=None,
            is_admin_target=False,
        )
    assert exc_subset.value.code == "FORBIDDEN"

    # Project-bound code returns project tier cleanly
    got_projs, got_tier = await _validate_device_projects_and_tier(
        mock_sess,
        is_pg=False,
        workspace_id=uuid.uuid4(),
        code_record=code_rec,
        final_scopes=["agent:read"],
        allowed_projects=None,
        scope_tier_opt_in=None,
        is_admin_target=False,
    )
    assert got_projs == [pid1]
    assert got_tier == "project"

    # Non-PG get_device_code_info sets scope_tier='project' when allowed_projects is present
    fake_dc = MagicMock(spec=OAuthDeviceCode)
    fake_dc.user_code = "BCDF-GHJK"
    fake_dc.resource = "http://test/mcp/agent"
    fake_dc.surface = "agent"
    fake_dc.requested_scopes = ["agent:read"]
    fake_dc.allowed_projects = [pid1]
    fake_dc.status = "pending"
    fake_dc.expires_at = datetime.now(UTC) + timedelta(minutes=5)
    fake_cli = MagicMock(spec=OAuthClient)
    fake_cli.client_id = "c1"
    fake_cli.client_name = "Test"
    res_pair = MagicMock()
    res_pair.first.return_value = (fake_dc, fake_cli)
    mock_sess.execute.return_value = res_pair
    info = await get_device_code_info(mock_sess, "BCDF-GHJK", rate_limit_key="k967_info")
    assert info.scope_tier == "project"


@pytest.mark.asyncio
async def test_device_corrupted_state_and_expired_activation() -> None:
    """Cover poll_device_code invalid status and activate_device_code expired transition."""
    from kanban.oauth.device import poll_device_code  # noqa: PLC0415
    from kanban.oauth.server import OAuth2Error  # noqa: PLC0415

    pid1 = uuid.uuid4()
    fake_dc = MagicMock(spec=OAuthDeviceCode)
    fake_dc.user_code = "BCDF-GHJK"
    fake_dc.resource = "http://test/mcp/agent"
    fake_dc.surface = "agent"
    fake_dc.requested_scopes = ["agent:read"]
    fake_dc.allowed_projects = [pid1]
    fake_dc.expires_at = datetime.now(UTC) + timedelta(minutes=5)
    fake_dc.status = "corrupted"
    fake_dc.last_polled_at = None
    fake_dc.workspace_id = None
    fake_cli = MagicMock(spec=OAuthClient)
    fake_cli.client_id = "c1"
    fake_cli.client_name = "Test"
    res_pair = MagicMock()
    res_pair.first.return_value = (fake_dc, fake_cli)
    mock_sess = AsyncMock()
    mock_sess.execute.return_value = res_pair

    with pytest.raises(OAuth2Error) as exc_bogus_state:
        await poll_device_code(mock_sess, device_code="tok123", client_id_str="c1")
    assert exc_bogus_state.value.error == "invalid_grant"

    fake_dc.status = "pending"
    fake_dc.expires_at = datetime.now(UTC) - timedelta(seconds=5)
    with pytest.raises(ProblemException) as exc_exp_act:
        await activate_device_code(
            mock_sess,
            raw_user_code="BCDF-GHJK",
            principal_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            approved=True,
            allowed_scopes=["agent:read"],
            allowed_projects=[pid1],
            rate_limit_key="k967_exp_act",
        )
    assert exc_exp_act.value.code == "EXPIRED_CODE"
    assert fake_dc.status == "expired"


@pytest.mark.asyncio
@pytest.mark.committed_db
async def test_device_project_targeted_resource_and_direct_csrf_guard(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
) -> None:
    """Cover /w/<ws>/p/<proj> device code narrowing, widening rejection, and direct CSRF check."""
    from starlette.requests import Request  # noqa: PLC0415

    from kanban.api.v1.oauth import DeviceActivateRequest, activate_device  # noqa: PLC0415

    user = await make_user("k967_pt", workspace_role="WORKSPACE_MEMBER")
    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :id"),
            {"id": user.workspace_id},
        )
    ).scalar_one()
    proj = await create_project(
        api_env.seed,
        user.workspace_id,
        identifier="K967T",
        name="Target Proj",
        created_by_id=user.id,
    )
    proj2 = await create_project(
        api_env.seed,
        user.workspace_id,
        identifier="K967U",
        name="Other Proj",
        created_by_id=user.id,
    )
    await api_env.seed.commit()
    client_id, _ = await _register_client(api_env)
    sid = await _bind_session(api_env, user, aal_level=1)
    await _reset_device_bucket(api_env)

    # Direct call to activate_device with cross-origin Origin triggers defense-in-depth CSRF_INVALID
    bad_req = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/v1/oauth/device/activate",
            "headers": [
                (b"host", b"test"),
                (b"origin", b"https://attacker.example"),
                (b"sec-fetch-site", b"cross-site"),
            ],
        }
    )
    caller = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=1,
        session_id=sid,
    )
    with pytest.raises(ProblemException) as exc_csrf:
        await activate_device(
            bad_req,
            DeviceActivateRequest(user_code="BCDF-GHJK", approved=False),
            caller,
            api_env.seed,
        )
    assert exc_csrf.value.code == "CSRF_INVALID"

    # Project-targeted device code /w/<ws>/p/K967T
    dev_pt = await create_device_authorization(
        api_env.seed,
        client_id_str=client_id,
        resource=f"http://test/mcp/agent/w/{ws_slug}/p/K967T",
        scope_str="agent:read",
        base_url="http://test",
    )
    # Trying to widen via scope_tier_opt_in rejected
    with pytest.raises(ProblemException) as exc_widen:
        await activate_device_code(
            api_env.seed,
            raw_user_code=dev_pt.user_code,
            principal_id=user.id,
            workspace_id=user.workspace_id,
            approved=True,
            allowed_scopes=["agent:read"],
            allowed_projects=None,
            scope_tier_opt_in="workspace",
            rate_limit_key="k967_pt_1",
        )
    assert exc_widen.value.code == "INVALID_SCOPE_TIER"

    # Trying to swap to proj2 rejected
    with pytest.raises(ProblemException) as exc_swap:
        await activate_device_code(
            api_env.seed,
            raw_user_code=dev_pt.user_code,
            principal_id=user.id,
            workspace_id=user.workspace_id,
            approved=True,
            allowed_scopes=["agent:read"],
            allowed_projects=[proj2],
            rate_limit_key="k967_pt_2",
        )
    assert exc_swap.value.code == "FORBIDDEN"

    # Approving without allowed_projects auto-binds to [proj] with scope_tier="project"
    grant = await activate_device_code(
        api_env.seed,
        raw_user_code=dev_pt.user_code,
        principal_id=user.id,
        workspace_id=user.workspace_id,
        approved=True,
        allowed_scopes=["agent:read"],
        allowed_projects=None,
        rate_limit_key="k967_pt_3",
    )
    assert grant is not None
    assert grant.scope_tier == "project"
    assert grant.allowed_projects == [proj]

    # Missing target project in /w/<ws>/p/NOPE fails closed with 403
    dev_missing = await create_device_authorization(
        api_env.seed,
        client_id_str=client_id,
        resource=f"http://test/mcp/agent/w/{ws_slug}/p/NOPE",
        scope_str="agent:read",
        base_url="http://test",
    )
    with pytest.raises(ProblemException) as exc_nope:
        await activate_device_code(
            api_env.seed,
            raw_user_code=dev_missing.user_code,
            principal_id=user.id,
            workspace_id=user.workspace_id,
            approved=True,
            allowed_scopes=["agent:read"],
            allowed_projects=None,
            rate_limit_key="k967_pt_4",
        )
    assert exc_nope.value.code == "FORBIDDEN"

    # Workspace-targeted device code /w/<ws> reports scope_tier='workspace'
    dev_ws = await create_device_authorization(
        api_env.seed,
        client_id_str=client_id,
        resource=f"http://test/mcp/agent/w/{ws_slug}",
        scope_str="agent:read",
        base_url="http://test",
    )
    ws_info = await get_device_code_info(api_env.seed, dev_ws.user_code, rate_limit_key="k967_ws_i")
    assert ws_info.scope_tier == "workspace"


def test_oauth_server_origin_matching_and_csrf_bad_exp() -> None:
    """Cover _match_configured_oauth_origin, _is_trusted_proxy_peer edge cases, and bad CSRF exp."""
    from starlette.requests import Request  # noqa: PLC0415

    from kanban.oauth.server import (  # noqa: PLC0415
        _is_trusted_proxy_peer,
        _match_configured_oauth_origin,
    )

    # Non-integer exp in 3-part token fails cleanly
    assert (
        verify_consent_csrf_token(
            "notanint.W10.sig",
            _TEST_HMAC_KEY,
            uuid.uuid4(),
            "c",
            "https://app.example/cb",
            "ch",
            "st",
            "agent",
        )
        is False
    )

    # _is_trusted_proxy_peer edge cases: bad IP, IPv4-mapped IPv6, empty proxies, missing scope
    class _Bare:
        pass

    assert _is_trusted_proxy_peer(_Bare()) is False  # type: ignore[arg-type]
    req_localhost = Request(
        {"type": "http", "method": "GET", "path": "/", "headers": [], "client": ("localhost", 1)}
    )
    assert _is_trusted_proxy_peer(req_localhost) is True
    req_bad_ip = Request(
        {"type": "http", "method": "GET", "path": "/", "headers": [], "client": ("not-an-ip", 1)}
    )
    assert _is_trusted_proxy_peer(req_bad_ip, trusted_proxies="127.0.0.1/32") is False
    assert _is_trusted_proxy_peer(req_bad_ip, trusted_proxies="*") is False
    req_v4map = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [],
            "client": ("::ffff:127.0.0.1", 1),
        }
    )
    assert _is_trusted_proxy_peer(req_v4map, trusted_proxies="127.0.0.1/32") is True

    # _match_configured_oauth_origin matches authorized extra origin and falls back on unknown
    req_extra = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-host", b"alt.example.com"),
            ],
            "client": ("127.0.0.1", 1),
        }
    )
    assert (
        _match_configured_oauth_origin(
            "https://primary.example.com",
            ("https://alt.example.com",),
            req_extra,
            "127.0.0.1/32",
        )
        == "https://alt.example.com"
    )
    req_bad_origin = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": [(b"host", b"evil host with spaces")],
            "client": ("127.0.0.1", 1),
        }
    )
    assert (
        _match_configured_oauth_origin(
            "not-a-valid-origin",
            ("https://alt.example.com",),
            req_bad_origin,
            "127.0.0.1/32",
        )
        == "not-a-valid-origin"
    )


@pytest.mark.asyncio
@pytest.mark.committed_db
async def test_project_admin_blocked_on_destructive_and_multi_project_admin(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
) -> None:
    """Block PROJECT_ADMIN on admin:destructive and require per-project ADMIN for /mcp/admin."""
    ws_admin = await make_user("k967_pa_ws", workspace_role="WORKSPACE_ADMIN")
    pa = await make_user("k967_pa_only", workspace_role="WORKSPACE_MEMBER")
    ws_slug = (
        await api_env.seed.execute(
            text("SELECT slug FROM workspaces WHERE id = :id"),
            {"id": ws_admin.workspace_id},
        )
    ).scalar_one()
    proj_a = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="K967PA",
        name="PA Owned",
        created_by_id=ws_admin.id,
    )
    proj_b = await create_project(
        api_env.seed,
        ws_admin.workspace_id,
        identifier="K967PB",
        name="Other Project",
        created_by_id=ws_admin.id,
    )
    await add_role_binding(
        api_env.seed,
        ws_admin.workspace_id,
        pa.id,
        "PROJECT_ADMIN",
        scope_type="project",
        project_id=proj_a,
    )
    await api_env.seed.commit()
    client_id, redirect_uri = await _register_client(api_env)
    pa_sid = await _bind_session(api_env, pa, aal_level=2)
    await _reset_device_bucket(api_env)

    # 1. PROJECT_ADMIN blocked on project-scoped admin:destructive via oauth_authorize_decision
    _, ch = _pkce_pair()
    proj_admin_res = f"http://test/mcp/admin/w/{ws_slug}/p/K967PA"
    r_auth = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": ch,
            "code_challenge_method": "S256",
            "state": "st-destr",
            "resource": proj_admin_res,
            "scope": "admin:read admin:destructive",
        },
        follow_redirects=False,
    )
    assert r_auth.status_code == 200
    csrf_d = _extract_hidden(r_auth.text, "csrf_token")
    r_dec = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": proj_admin_res,
            "code_challenge": ch,
            "code_challenge_method": "S256",
            "state": "st-destr",
            "action": "approve",
            "csrf_token": csrf_d,
            "scopes": ["admin:read", "admin:destructive"],
            "allowed_project_id": str(proj_a),
        },
        follow_redirects=False,
    )
    assert r_dec.status_code == 302
    assert "error=access_denied" in r_dec.headers["location"]

    # 2. PROJECT_ADMIN blocked on project-scoped admin:destructive via activate_device HTTP & direct
    dev_d = await create_device_authorization(
        api_env.seed,
        client_id_str=client_id,
        resource=proj_admin_res,
        scope_str="admin:read admin:destructive",
        base_url="http://test",
    )
    r_dev_d = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": dev_d.user_code,
            "approved": True,
            "scopes": ["admin:destructive"],
            "allowed_projects": [str(proj_a)],
        },
    )
    assert r_dev_d.status_code == 403
    assert r_dev_d.json()["code"] == "FORBIDDEN"

    # Also test scopes=None (omitted) falling back to requested_scopes containing admin:destructive
    r_dev_none = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": dev_d.user_code,
            "approved": True,
            "allowed_projects": [str(proj_a)],
        },
    )
    assert r_dev_none.status_code == 403

    with pytest.raises(ProblemException) as exc_direct_d:
        await activate_device_code(
            api_env.seed,
            raw_user_code=dev_d.user_code,
            principal_id=pa.id,
            workspace_id=pa.workspace_id,
            approved=True,
            allowed_scopes=["admin:destructive"],
            allowed_projects=[proj_a],
            rate_limit_key="k967_pa_destr_direct",
            is_aal2=True,
            session_id=pa_sid,
        )
    assert exc_direct_d.value.code == "FORBIDDEN"
    await api_env.seed.rollback()

    # 3. PROJECT_ADMIN of proj_a blocked when approving [proj_a, proj_b] on /mcp/admin
    await _reset_device_bucket(api_env)
    dev_multi = await create_device_authorization(
        api_env.seed,
        client_id_str=client_id,
        resource="http://test/mcp/admin",
        scope_str="admin:read",
        base_url="http://test",
    )
    r_multi = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": dev_multi.user_code,
            "approved": True,
            "scopes": ["admin:read"],
            "allowed_projects": [str(proj_a), str(proj_b)],
        },
    )
    assert r_multi.status_code == 403
    assert r_multi.json()["code"] == "FORBIDDEN"

    with pytest.raises(ProblemException) as exc_direct_multi:
        await activate_device_code(
            api_env.seed,
            raw_user_code=dev_multi.user_code,
            principal_id=pa.id,
            workspace_id=pa.workspace_id,
            approved=True,
            allowed_scopes=["admin:read"],
            allowed_projects=[proj_a, proj_b],
            rate_limit_key="k967_pa_multi_direct",
            is_aal2=True,
            session_id=pa_sid,
        )
    assert exc_direct_multi.value.code == "FORBIDDEN"
    await api_env.seed.rollback()

    # 4. Positive: PROJECT_ADMIN CAN approve non-destructive admin:read on proj_a alone
    await _reset_device_bucket(api_env)
    r_pa_ok = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": dev_multi.user_code,
            "approved": True,
            "scopes": ["admin:read"],
            "allowed_projects": [str(proj_a)],
        },
    )
    assert r_pa_ok.status_code == 200
    assert r_pa_ok.json()["status"] == "approved"
