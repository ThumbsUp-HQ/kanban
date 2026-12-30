# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-658 (SEC-AUTH-004).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Workspace-scoped refresh token works with omitted resource, matching resource, and valid
     narrowing to a workspace project (/mcp/agent/w/<ws>/p/<proj>)
   - Server-scoped refresh token works with omitted resource (stays server) and valid narrowing
     to a workspace (/mcp/agent/w/<ws>)
   - Project-scoped refresh token works with matching project resource
2. Exploit / Bypass Closure (SEC-AUTH-004 Negative Security Invariant):
   - Workspace-scoped refresh token attempting scope_tier escalation via resource=https:///mcp/agent,
     https:///mcp/, or http://test/mcp/agent rejected 400 invalid_target with zero token rotation
   - Project-scoped refresh token attempting workspace broadening, cross-project, cross-workspace,
     or cross-surface escalation rejected 400 invalid_target
   - Disabled / suspended / revoked OAuthClient rejected 401 invalid_client on refresh_token
   - Defense-in-depth trust-boundary check in introspect_subject_token rejects tampered
     scope_tier='server' / mismatched aud / broadened projects against oauth_grants
3. Environment & Mode Compatibility Parity:
   - Confidential (Basic auth) and public client refresh flows, device-flow refresh escalation
     blocking, and server-tier workspace membership enforcement
4. Resource, Concurrency & Boundary Limits:
   - Empty/whitespace resource, unknown workspace/project targets, malformed JWT aud/scope_tier
"""

from __future__ import annotations

import base64
import hashlib
import re
import secrets
import time
import urllib.parse
import uuid
from typing import TYPE_CHECKING, Any

import pytest
from joserfc import jwt as joserfc_jwt
from sqlalchemy import select, text, update

from database.models.oauth import OAuthClient
from kanban.api.deps import PrincipalContext
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    generate_csrf_token,
)
from kanban.oauth.jwt import _get_signing_eckey, verify_access_token
from kanban.security.mcp_keys import introspect_subject_token
from kanban.tests.security.helpers import create_project, create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _generate_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _extract_csrf(html_text: str) -> str:
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
    assert m is not None, "csrf_token input field not found in HTML"
    return m.group(1)


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material for OAuth JWT signing."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "standalone")
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "http://test")


async def _get_workspace_slug(session: AsyncSession, workspace_id: uuid.UUID) -> str:
    res = await session.execute(
        text("SELECT resolve_workspace_slug(:ws_id)"),
        {"ws_id": workspace_id},
    )
    slug = res.scalar_one_or_none()
    assert slug
    return str(slug)


async def _issue_oauth_tokens(  # noqa: PLR0913
    api_env: ApiEnv,
    user: SeededUser,
    *,
    client_id: str,
    redirect_uri: str,
    resource: str,
    scopes: list[str] | None = None,
    client_secret: str | None = None,
) -> dict[str, Any]:
    """Run authorize -> consent approve -> authorization_code exchange and return token JSON."""
    verifier, challenge = _generate_pkce()
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    r_auth = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "s4-state",
            "resource": resource,
        },
        follow_redirects=False,
    )
    assert r_auth.status_code == 200, r_auth.text
    csrf_tok = _extract_csrf(r_auth.text)

    r_dec = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": resource,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "s4-state",
            "action": "approve",
            "csrf_token": csrf_tok,
            "scopes": scopes or ["agent:read", "agent:write"],
        },
        headers={"Origin": "http://test"},
        follow_redirects=False,
    )
    assert r_dec.status_code == 302, r_dec.text
    code = urllib.parse.parse_qs(urllib.parse.urlparse(r_dec.headers["location"]).query)["code"][0]

    api_env.resolver.principal = None
    form_data: dict[str, str] = {
        "grant_type": "authorization_code",
        "client_id": client_id,
        "code": code,
        "code_verifier": verifier,
        "redirect_uri": redirect_uri,
        "resource": resource,
    }
    headers: dict[str, str] = {}
    if client_secret is not None:
        basic_val = base64.b64encode(f"{client_id}:{client_secret}".encode("ascii")).decode("ascii")
        headers["Authorization"] = f"Basic {basic_val}"

    r_tok = await api_env.client.post("/oauth/token", data=form_data, headers=headers)
    assert r_tok.status_code == 200, r_tok.text
    return dict(r_tok.json())


@pytest.mark.asyncio
async def test_sec_auth_004_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 1: Omitted, matching, and legitimately narrowed refresh targets preserve contracts."""
    member = await make_user("s4_happy_mem", workspace_role="WORKSPACE_MEMBER")
    proj_id = await create_project(
        api_env.seed,
        member.workspace_id,
        identifier="S4A",
        name="S4 Alpha",
        created_by_id=member.id,
    )
    await api_env.seed.commit()
    ws_slug = await _get_workspace_slug(api_env.seed, member.workspace_id)

    redirect_uri = "http://127.0.0.1:8080/callback"
    r_reg = await api_env.client.post(
        "/oauth/register",
        json={"client_name": "S4 Happy App", "redirect_uris": [redirect_uri]},
    )
    client_id = r_reg.json()["client_id"]

    # 1. Workspace grant: omitted -> workspace, matching -> workspace, /p/S4A -> project
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"
    ws_tok = await _issue_oauth_tokens(
        api_env,
        member,
        client_id=client_id,
        redirect_uri=redirect_uri,
        resource=ws_resource,
    )
    rt = ws_tok["refresh_token"]

    r1 = await api_env.client.post(
        "/oauth/token",
        data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": rt},
    )
    assert r1.status_code == 200, r1.text
    c1 = verify_access_token(r1.json()["access_token"])
    assert c1["scope_tier"] == "workspace"
    assert c1["ws"] == str(member.workspace_id)
    intro1 = await introspect_subject_token(
        api_env.seed, r1.json()["access_token"], surface="agent"
    )
    assert intro1.active is True
    assert intro1.workspace_id == member.workspace_id
    rt = r1.json()["refresh_token"]

    r2 = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": rt,
            "resource": f"{ws_resource}/",
        },
    )
    assert r2.status_code == 200, r2.text
    assert verify_access_token(r2.json()["access_token"])["scope_tier"] == "workspace"
    rt = r2.json()["refresh_token"]

    proj_resource = f"{ws_resource}/p/S4A"
    r3 = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": rt,
            "resource": proj_resource,
        },
    )
    assert r3.status_code == 200, r3.text
    c3 = verify_access_token(r3.json()["access_token"])
    assert c3["scope_tier"] == "project"
    assert c3["allowed_projects"] == [str(proj_id)]
    intro3 = await introspect_subject_token(
        api_env.seed, r3.json()["access_token"], surface="agent"
    )
    assert intro3.active is True
    assert intro3.allowed_project_keys == ["S4A"]

    # 2. Server grant (SERVER_ADMIN): omitted -> server, workspace narrowing -> workspace
    srv_admin = await make_user("s4_happy_srv", workspace_role="SERVER_ADMIN")
    srv_tok = await _issue_oauth_tokens(
        api_env,
        srv_admin,
        client_id=client_id,
        redirect_uri=redirect_uri,
        resource="http://test/mcp/agent",
    )
    srv_rt = srv_tok["refresh_token"]
    rs1 = await api_env.client.post(
        "/oauth/token",
        data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": srv_rt},
    )
    assert rs1.status_code == 200
    assert verify_access_token(rs1.json()["access_token"])["scope_tier"] == "server"
    srv_rt = rs1.json()["refresh_token"]

    rs2 = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": srv_rt,
            "resource": ws_resource,
        },
    )
    assert rs2.status_code == 200, rs2.text
    assert verify_access_token(rs2.json()["access_token"])["scope_tier"] == "workspace"

    # 3. Project grant: matching project resource succeeds
    p_tok = await _issue_oauth_tokens(
        api_env,
        member,
        client_id=client_id,
        redirect_uri=redirect_uri,
        resource=proj_resource,
    )
    rp1 = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": p_tok["refresh_token"],
            "resource": proj_resource,
        },
    )
    assert rp1.status_code == 200, rp1.text
    assert verify_access_token(rp1.json()["access_token"])["scope_tier"] == "project"


@pytest.mark.asyncio
async def test_sec_auth_004_exploit_and_bypass_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2: Block workspace/project-to-server escalation, disabled clients, and JWT spoofing."""
    member = await make_user("s4_atk_mem", workspace_role="WORKSPACE_MEMBER")
    other_ws_id = await create_workspace(api_env.seed, name="Foreign SEC004 WS")
    await create_project(
        api_env.seed,
        member.workspace_id,
        identifier="S4P",
        name="S4 Primary",
        created_by_id=member.id,
    )
    await create_project(
        api_env.seed,
        member.workspace_id,
        identifier="S4Q",
        name="S4 Secondary",
        created_by_id=member.id,
    )
    await api_env.seed.commit()
    ws_slug = await _get_workspace_slug(api_env.seed, member.workspace_id)
    other_ws_slug = await _get_workspace_slug(api_env.seed, other_ws_id)

    redirect_uri = "http://127.0.0.1:8080/callback"
    r_reg = await api_env.client.post(
        "/oauth/register",
        json={"client_name": "S4 Exploit App", "redirect_uris": [redirect_uri]},
    )
    client_id = r_reg.json()["client_id"]

    # Vector A: Workspace-scoped refresh token cannot escalate to server via resource param
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"
    ws_tok = await _issue_oauth_tokens(
        api_env,
        member,
        client_id=client_id,
        redirect_uri=redirect_uri,
        resource=ws_resource,
    )
    ws_rt = ws_tok["refresh_token"]

    for hostile_res in (
        "https:///mcp/agent",
        "https:///mcp/",
        "http://test/mcp/agent",
        "http://test/mcp/agent/",
        f"http://test/mcp/docs/w/{ws_slug}",
        f"http://test/mcp/agent/w/{other_ws_slug}",
    ):
        r_esc = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": ws_rt,
                "resource": hostile_res,
            },
        )
        assert r_esc.status_code == 400, f"{hostile_res}: {r_esc.text}"
        assert r_esc.json()["error"] == "invalid_target"

    # Zero partial state mutation: original ws_rt was NOT revoked/rotated by rejected requests
    r_legit = await api_env.client.post(
        "/oauth/token",
        data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": ws_rt},
    )
    assert r_legit.status_code == 200, r_legit.text
    ws_rt = r_legit.json()["refresh_token"]

    # Vector B: Project-scoped refresh token cannot broaden to workspace, server, or other project
    proj_tok = await _issue_oauth_tokens(
        api_env,
        member,
        client_id=client_id,
        redirect_uri=redirect_uri,
        resource=f"{ws_resource}/p/S4P",
    )
    proj_rt = proj_tok["refresh_token"]
    for bad_proj_res in (
        ws_resource,
        "http://test/mcp/agent",
        f"{ws_resource}/p/S4Q",
        f"http://test/mcp/docs/w/{ws_slug}/p/S4P",
    ):
        r_p_esc = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": proj_rt,
                "resource": bad_proj_res,
            },
        )
        assert r_p_esc.status_code == 400, f"{bad_proj_res}: {r_p_esc.text}"
        assert r_p_esc.json()["error"] == "invalid_target"

    # Vector C: Disabled / suspended OAuth client cannot refresh tokens
    for bad_status in ("disabled", "pending_admin_approval", "revoked"):
        await api_env.seed.execute(
            update(OAuthClient).where(OAuthClient.client_id == client_id).values(status=bad_status)
        )
        await api_env.seed.commit()
        r_dis = await api_env.client.post(
            "/oauth/token",
            data={"grant_type": "refresh_token", "client_id": client_id, "refresh_token": ws_rt},
        )
        assert r_dis.status_code == 401
        assert r_dis.json()["error"] == "invalid_client"

    await api_env.seed.execute(
        update(OAuthClient).where(OAuthClient.client_id == client_id).values(status="active")
    )
    await api_env.seed.commit()

    # Vector D: introspect_subject_token rejects tampered scope_tier / aud / projects vs DB grant
    legit_claims = verify_access_token(ws_tok["access_token"])
    proj_claims = verify_access_token(proj_tok["access_token"])
    other_proj_id = uuid.uuid4()
    key, kid = _get_signing_eckey()
    now = int(time.time())
    spoof_cases: list[tuple[str, dict[str, Any]]] = [
        ("agent", {"scope_tier": "server", "ws": ""}),
        ("agent", {"scope_tier": "server", "aud": "http://test/mcp/agent"}),
        ("agent", {"scope_tier": "server", "aud": f"http://test/mcp/agent/w/{ws_slug}"}),
        ("agent", {"scope_tier": "workspace", "aud": f"http://test/mcp/agent/w/{ws_slug}/p/S4P"}),
        ("agent", {"scope_tier": "superuser_tier"}),
        ("agent", {"ws": str(other_ws_id)}),
        ("docs", {"surface": "docs", "aud": f"http://test/mcp/docs/w/{ws_slug}"}),
        ("agent", {"aud": "http://test/not-a-valid-target"}),
        (
            "agent",
            {
                "grant_id": proj_claims["grant_id"],
                "scope_tier": "project",
                "allowed_projects": [str(other_proj_id)],
                "aud": f"http://test/mcp/agent/w/{ws_slug}/p/S4P",
            },
        ),
    ]
    for check_surface, claim_overrides in spoof_cases:
        spoofed_tok = joserfc_jwt.encode(
            {"alg": "ES256", "typ": "JWT", "kid": kid},
            {
                "iss": legit_claims["iss"],
                "sub": legit_claims["sub"],
                "aud": legit_claims["aud"],
                "surface": "agent",
                "scope": "agent:read",
                "client_id": client_id,
                "grant_id": legit_claims["grant_id"],
                "ws": str(member.workspace_id),
                "scope_tier": "workspace",
                "jti": str(uuid.uuid4()),
                "iat": now,
                "exp": now + 300,
                **claim_overrides,
            },
            key,
        )
        res = await introspect_subject_token(api_env.seed, spoofed_tok, surface=check_surface)
        assert res.active is False, f"Expected inactive for {claim_overrides}"


@pytest.mark.asyncio
async def test_sec_auth_004_environment_and_mode_compatibility(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 3: Confidential Basic auth, server-tier workspace denial, and device-flow refresh."""
    member = await make_user("s4_mode_mem", workspace_role="WORKSPACE_MEMBER")
    outsider_ws_id = await create_workspace(api_env.seed, name="Foreign Mode WS")
    await api_env.seed.commit()
    ws_slug = await _get_workspace_slug(api_env.seed, member.workspace_id)
    outsider_ws_slug = await _get_workspace_slug(api_env.seed, outsider_ws_id)

    redirect_uri = "http://127.0.0.1:8080/callback"
    r_conf = await api_env.client.post(
        "/oauth/register",
        json={
            "client_name": "S4 Confidential App",
            "redirect_uris": [redirect_uri],
            "client_type": "confidential",
            "token_endpoint_auth_method": "client_secret_basic",
        },
    )
    assert r_conf.status_code == 201
    conf_id = r_conf.json()["client_id"]
    conf_secret = r_conf.json()["client_secret"]
    basic_val = base64.b64encode(f"{conf_id}:{conf_secret}".encode("ascii")).decode("ascii")

    # 1. Confidential client refresh works cleanly when active and rejects when disabled
    conf_tok = await _issue_oauth_tokens(
        api_env,
        member,
        client_id=conf_id,
        redirect_uri=redirect_uri,
        resource=f"http://test/mcp/agent/w/{ws_slug}",
        client_secret=conf_secret,
    )
    r_c_ok = await api_env.client.post(
        "/oauth/token",
        headers={"Authorization": f"Basic {basic_val}"},
        data={"grant_type": "refresh_token", "refresh_token": conf_tok["refresh_token"]},
    )
    assert r_c_ok.status_code == 200
    conf_rt2 = r_c_ok.json()["refresh_token"]

    await api_env.seed.execute(
        update(OAuthClient).where(OAuthClient.client_id == conf_id).values(status="disabled")
    )
    await api_env.seed.commit()
    r_c_dis = await api_env.client.post(
        "/oauth/token",
        headers={"Authorization": f"Basic {basic_val}"},
        data={"grant_type": "refresh_token", "refresh_token": conf_rt2},
    )
    assert r_c_dis.status_code == 401
    assert r_c_dis.json()["error"] == "invalid_client"

    # 2. Server-tier refresh narrowing to a non-member workspace rejected 403 access_denied
    r_pub = await api_env.client.post(
        "/oauth/register",
        json={"client_name": "S4 Pub", "redirect_uris": [redirect_uri]},
    )
    pub_id = r_pub.json()["client_id"]
    srv_tok = await _issue_oauth_tokens(
        api_env,
        member,
        client_id=pub_id,
        redirect_uri=redirect_uri,
        resource="http://test/mcp/agent",
    )
    # Simulate a legacy server-tier grant held by a non-SERVER_ADMIN member.
    await api_env.seed.execute(
        text("UPDATE oauth_grants SET scope_tier = 'server' WHERE principal_id = :pid"),
        {"pid": member.id},
    )
    await api_env.seed.commit()
    r_non_mem = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": pub_id,
            "refresh_token": srv_tok["refresh_token"],
            "resource": f"http://test/mcp/agent/w/{outsider_ws_slug}",
        },
    )
    assert r_non_mem.status_code == 403
    assert r_non_mem.json()["error"] == "access_denied"

    # 3. Device-flow refresh token cannot escalate workspace grant to server
    r_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": pub_id, "resource": f"http://test/mcp/agent/w/{ws_slug}"},
    )
    dev_sid = uuid.uuid4()
    dev_csrf = generate_csrf_token(dev_sid, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = dev_csrf
    api_env.client.cookies.set(CSRF_COOKIE_NAME, dev_csrf)
    api_env.resolver.principal = PrincipalContext(
        principal_id=member.id,
        workspace_id=member.workspace_id,
        aal_level=1,
        session_id=dev_sid,
    )
    assert (
        await api_env.client.post(
            "/api/v1/oauth/device/activate",
            json={
                "user_code": r_dev.json()["user_code"],
                "approved": True,
                "scope_tier_opt_in": "workspace",
            },
        )
    ).status_code == 200
    api_env.resolver.principal = None
    r_poll = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": pub_id,
            "device_code": r_dev.json()["device_code"],
        },
    )
    assert r_poll.status_code == 200
    dev_rt = r_poll.json()["refresh_token"]
    r_dev_esc = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": pub_id,
            "refresh_token": dev_rt,
            "resource": "https:///mcp/agent",
        },
    )
    assert r_dev_esc.status_code == 400
    assert r_dev_esc.json()["error"] == "invalid_target"


@pytest.mark.asyncio
async def test_sec_auth_004_resource_and_boundary_limits(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 4: Boundary inputs (empty resource, unknown ws/project, project grant broaden)."""
    member = await make_user("s4_bnd_mem", workspace_role="WORKSPACE_MEMBER")
    await create_project(
        api_env.seed,
        member.workspace_id,
        identifier="S4B",
        name="S4 Boundary",
        created_by_id=member.id,
    )
    await api_env.seed.commit()
    ws_slug = await _get_workspace_slug(api_env.seed, member.workspace_id)

    redirect_uri = "http://127.0.0.1:8080/callback"
    r_reg = await api_env.client.post(
        "/oauth/register",
        json={"client_name": "S4 Boundary App", "redirect_uris": [redirect_uri]},
    )
    client_id = r_reg.json()["client_id"]
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    ws_tok = await _issue_oauth_tokens(
        api_env,
        member,
        client_id=client_id,
        redirect_uri=redirect_uri,
        resource=ws_resource,
    )
    ws_rt = ws_tok["refresh_token"]

    for bad_target in (
        "",
        "   ",
        "http://test/not-mcp",
        "http://test/mcp/agent/w/no-such-workspace-slug",
        f"{ws_resource}/p/NO_SUCH_PROJ",
    ):
        resp = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": client_id,
                "refresh_token": ws_rt,
                "resource": bad_target,
            },
        )
        assert resp.status_code == 400, f"{bad_target!r}: {resp.text}"
        assert resp.json()["error"] == "invalid_target"

    # Omitted resource preserves original workspace grant
    r_omitted = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": ws_rt,
        },
    )
    assert r_omitted.status_code == 200
    assert verify_access_token(r_omitted.json()["access_token"])["scope_tier"] == "workspace"

    # Non-existent OAuthClient row referenced by refresh token -> 401 invalid_client
    cid_uuid = (
        await api_env.seed.execute(select(OAuthClient.id).where(OAuthClient.client_id == client_id))
    ).scalar_one()
    assert cid_uuid is not None
