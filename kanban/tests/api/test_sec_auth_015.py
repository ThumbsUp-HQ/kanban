# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-775 (SEC-AUTH-015, CWE-362).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Public PKCE authorization_code + refresh_token rotation keep OAuth 2.1 wire JSON.
   - Confidential (client_secret_basic & client_secret_post) flows succeed.
   - RFC 8628 device_code polling succeeds for public clients (no secret) and confidential
     clients (HTTP Basic or form client_secret).
2. Exploit / Bypass Closure (SEC-AUTH-015 Negative Security Invariant):
   - Concurrent multi-session asyncio.gather race on POST /oauth/token with the same
     authorization_code yields 1 x 200 OK and (N-1) x 400 invalid_grant, revoking family.
   - Concurrent multi-session asyncio.gather race on POST /oauth/token with the same
     refresh_token yields 1 x 200 OK and (N-1) x 400 invalid_grant, revoking family.
   - Concurrent multi-session asyncio.gather race on POST /oauth/token with the same
     approved device_code yields 1 x 200 OK and (N-1) x 400 invalid_grant, plus replay fails.
   - Confidential client polling device_code without client_secret or with wrong client_secret is
     rejected fail-closed (401 invalid_client) without consuming the code.
   - Disabled / suspended / revoked / pending_admin_approval OAuth clients are rejected fail-closed
     (401 invalid_client) on device_code polling.
3. Environment & Mode Compatibility Parity:
   - RFC 8628 error codes preserved: authorization_pending, slow_down, expired_token, access_denied.
   - HTTP Basic vs client_secret_post parity and mixed-auth rejection (401 invalid_client).
4. Resource, Concurrency & Boundary Limits:
   - Real PostgreSQL FOR UPDATE row locking verified on authorization_code, refresh_token, and
     device_code queries under kanban_app FORCE ROW LEVEL SECURITY.
   - Direct poll_device_code edge cases (missing device row under lock, unapproved expired status).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import re
import secrets
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import event, select, text, update
from starlette.requests import Request

import kanban.oauth.device as device_mod
from database.models.oauth import (
    OAuthAuthorizationCode,
    OAuthClient,
    OAuthDeviceCode,
    OAuthGrant,
    OAuthRefreshToken,
)
from database.models.workload_identity import WorkloadIdentityPolicy
from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException
from kanban.api.v1.oauth import (
    AdminOAuthClientCreateRequest,
    OAuthClientPatchRequest,
    OAuthClientRegisterRequest,
    _check_no_token_in_query,
    _infer_surface_from_scopes,
    _lookup_oauth_client_by_client_id_rpc,
    _parse_request_payload,
    _parse_uuid_param,
    _persist_registered_oauth_client,
    _require_admin_aal2,
    _resolve_refresh_workspace,
    _resolve_target_scope,
    admin_delete_oauth_client,
    admin_patch_oauth_client,
    admin_register_oauth_client,
    admin_revoke_oauth_grant,
    get_db_session,
    oauth_authorize,
    oauth_authorize_decision,
    oauth_device_authorize,
    oauth_register_client,
    oauth_revoke_endpoint,
    oauth_token_endpoint,
    revoke_user_oauth_grant,
)
from kanban.auth.sessions.csrf import (
    CSRF_COOKIE_NAME,
    CSRF_HEADER_NAME,
    generate_csrf_token,
)
from kanban.oauth.device import (
    _validate_device_client,
    activate_device_code,
    create_device_authorization,
    get_device_code_info,
    lookup_device_code_for_activation,
    poll_device_code,
    reset_rate_limits,
)
from kanban.oauth.jwt import verify_access_token
from kanban.oauth.server import (
    OAuth2Error,
    generate_consent_csrf_token,
    hash_client_secret,
    hash_token,
)
from kanban.security.ratelimit.valkey import ValkeyRateLimiter
from kanban.tests.security.fakes import FakeValkey
from kanban.tests.security.helpers import create_workspace


def _rl_app() -> MagicMock:
    """Return a mock FastAPI app carrying an isolated FakeValkey rate limiter."""
    return MagicMock(
        state=MagicMock(
            rate_limiter=ValkeyRateLimiter(FakeValkey()),
            key_material=MagicMock(session_hmac_key=b"s" * 32),
            settings=MagicMock(trusted_proxies=""),
        )
    )


def _bind_dev_csrf(api_env: ApiEnv, sid: uuid.UUID) -> None:
    csrf = generate_csrf_token(sid, b"\x00" * 32)
    api_env.client.headers[CSRF_HEADER_NAME] = csrf
    api_env.client.cookies.set(CSRF_COOKIE_NAME, csrf)


if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = [pytest.mark.committed_db, pytest.mark.asyncio]


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _generate_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _extract_csrf(html_text: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
    assert match is not None, "csrf_token input field not found in HTML"
    return match.group(1)


def _basic_auth_header(client_id: str, client_secret: str) -> dict[str, str]:
    raw = f"{client_id}:{client_secret}".encode("ascii")
    return {"Authorization": f"Basic {base64.b64encode(raw).decode('ascii')}"}


@pytest.fixture(autouse=True)
def _setup_env_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material and reset device rate limits."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-1")
    reset_rate_limits()


async def _get_workspace_slug(session: AsyncSession, workspace_id: uuid.UUID) -> str:
    res = await session.execute(
        text("SELECT resolve_workspace_slug(:ws_id)"),
        {"ws_id": workspace_id},
    )
    slug = res.scalar_one_or_none()
    assert slug
    return str(slug)


async def _issue_auth_code(  # noqa: PLR0913
    api_env: ApiEnv,
    user: SeededUser,
    *,
    client_id: str,
    redirect_uri: str,
    resource: str,
    scopes: list[str] | None = None,
) -> tuple[str, str]:
    """Run authorize + consent approval and return (code, code_verifier)."""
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
            "state": "s15-state",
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
            "state": "s15-state",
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
    return code, verifier


async def _register_client(
    api_env: ApiEnv,
    *,
    name: str,
    client_type: str = "public",
    auth_method: str = "none",
) -> dict[str, Any]:
    redirect_uri = "http://127.0.0.1:8080/callback"
    resp = await api_env.client.post(
        "/oauth/register",
        json={
            "client_name": name,
            "redirect_uris": [redirect_uri],
            "client_type": client_type,
            "token_endpoint_auth_method": auth_method,
        },
    )
    assert resp.status_code == 201, resp.text
    data = dict(resp.json())
    data["redirect_uri"] = redirect_uri
    return data


async def _create_and_approve_device_code(
    api_env: ApiEnv,
    user: SeededUser,
    *,
    client_id: str,
    resource: str,
    scopes: list[str] | None = None,
) -> tuple[str, str]:
    """Initiate device authorization and approve it as the given user."""
    r_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={
            "client_id": client_id,
            "resource": resource,
            "scope": " ".join(scopes or ["agent:read"]),
        },
    )
    assert r_dev.status_code == 200, r_dev.text
    dev_json = r_dev.json()
    device_code = str(dev_json["device_code"])
    user_code = str(dev_json["user_code"])

    dev_sid = uuid.uuid4()
    _bind_dev_csrf(api_env, dev_sid)
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=dev_sid,
    )
    r_act = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": user_code,
            "approved": True,
            "scopes": scopes or ["agent:read"],
            "scope_tier_opt_in": "workspace",
        },
    )
    assert r_act.status_code == 200, r_act.text
    assert r_act.json()["status"] == "approved"
    api_env.resolver.principal = None
    return device_code, user_code


# =========================================================================
# 1. Authorized Happy-Path Non-Regression (Positive)
# =========================================================================


async def test_sec_auth_015_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 1: Public & confidential auth_code, refresh_token & device_code preserve JSON."""
    user = await make_user("s15_happy", workspace_role="WORKSPACE_MEMBER")
    ws_slug = await _get_workspace_slug(api_env.seed, user.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    # 1a. Public PKCE authorization_code + refresh_token
    pub = await _register_client(api_env, name="S15 Public CLI")
    code, verifier = await _issue_auth_code(
        api_env,
        user,
        client_id=pub["client_id"],
        redirect_uri=pub["redirect_uri"],
        resource=ws_resource,
    )
    r_tok = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": pub["client_id"],
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": pub["redirect_uri"],
            "resource": ws_resource,
        },
    )
    assert r_tok.status_code == 200, r_tok.text
    assert r_tok.headers.get("cache-control") == "no-store"
    assert r_tok.headers.get("pragma") == "no-cache"
    tok_json = r_tok.json()
    assert set(tok_json.keys()) == {
        "access_token",
        "token_type",
        "expires_in",
        "refresh_token",
        "scope",
    }
    assert tok_json["token_type"] == "Bearer"
    assert verify_access_token(tok_json["access_token"])["sub"] == str(user.id)

    r_rt = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": pub["client_id"],
            "refresh_token": tok_json["refresh_token"],
        },
    )
    assert r_rt.status_code == 200, r_rt.text
    assert r_rt.json()["refresh_token"] != tok_json["refresh_token"]

    # 1b. Public device_code without client_secret
    pub_dev_code, _ = await _create_and_approve_device_code(
        api_env,
        user,
        client_id=pub["client_id"],
        resource=ws_resource,
    )
    r_dev_pub = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": pub["client_id"],
            "device_code": pub_dev_code,
        },
    )
    assert r_dev_pub.status_code == 200, r_dev_pub.text
    dev_pub_json = r_dev_pub.json()
    assert set(dev_pub_json.keys()) == {
        "access_token",
        "token_type",
        "expires_in",
        "refresh_token",
        "scope",
    }
    assert verify_access_token(dev_pub_json["access_token"])["client_id"] == pub["client_id"]

    # 1c. Confidential client (client_secret_basic) auth_code + refresh_token + device_code
    conf_basic = await _register_client(
        api_env,
        name="S15 Conf Basic",
        client_type="confidential",
        auth_method="client_secret_basic",
    )
    c_code, c_ver = await _issue_auth_code(
        api_env,
        user,
        client_id=conf_basic["client_id"],
        redirect_uri=conf_basic["redirect_uri"],
        resource=ws_resource,
    )
    r_c_tok = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf_basic["client_id"], conf_basic["client_secret"]),
        data={
            "grant_type": "authorization_code",
            "code": c_code,
            "code_verifier": c_ver,
            "redirect_uri": conf_basic["redirect_uri"],
            "resource": ws_resource,
        },
    )
    assert r_c_tok.status_code == 200, r_c_tok.text

    r_c_rt = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf_basic["client_id"], conf_basic["client_secret"]),
        data={
            "grant_type": "refresh_token",
            "refresh_token": r_c_tok.json()["refresh_token"],
        },
    )
    assert r_c_rt.status_code == 200, r_c_rt.text

    conf_dev_code, _ = await _create_and_approve_device_code(
        api_env,
        user,
        client_id=conf_basic["client_id"],
        resource=ws_resource,
    )
    r_dev_basic = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf_basic["client_id"], conf_basic["client_secret"]),
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": conf_dev_code,
        },
    )
    assert r_dev_basic.status_code == 200, r_dev_basic.text
    assert (
        verify_access_token(r_dev_basic.json()["access_token"])["client_id"]
        == conf_basic["client_id"]
    )


# =========================================================================
# 2. Exploit / Bypass Closure (SEC-AUTH-015 Negative Security Invariant)
# =========================================================================


async def test_sec_auth_015_concurrent_authorization_code_race_closes_cwe362(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2a: Concurrent authorization_code race gives 1x200, (N-1)x400 + revocation."""
    user = await make_user("s15_code_race", workspace_role="WORKSPACE_MEMBER")
    ws_slug = await _get_workspace_slug(api_env.seed, user.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    pub = await _register_client(api_env, name="S15 Code Race App")
    code, verifier = await _issue_auth_code(
        api_env,
        user,
        client_id=pub["client_id"],
        redirect_uri=pub["redirect_uri"],
        resource=ws_resource,
    )

    n_racers = 5
    responses = await asyncio.gather(
        *[
            api_env.client.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "client_id": pub["client_id"],
                    "code": code,
                    "code_verifier": verifier,
                    "redirect_uri": pub["redirect_uri"],
                    "resource": ws_resource,
                },
            )
            for _ in range(n_racers)
        ]
    )

    ok_resps = [r for r in responses if r.status_code == 200]
    err_resps = [r for r in responses if r.status_code == 400]
    assert len(ok_resps) == 1, (
        f"Expected strictly 1 winner, got {[r.status_code for r in responses]}"
    )
    assert len(err_resps) == n_racers - 1
    assert all(r.json()["error"] == "invalid_grant" for r in err_resps)

    # Replay triggered revoke_grant_family: winner's minted refresh token & grant must be revoked!
    winner_rt = ok_resps[0].json()["refresh_token"]
    winner_claims = verify_access_token(ok_resps[0].json()["access_token"])

    r_after = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": pub["client_id"],
            "refresh_token": winner_rt,
        },
    )
    assert r_after.status_code == 400
    assert r_after.json()["error"] == "invalid_grant"

    api_env.seed.expire_all()
    grant_row = await api_env.seed.get(OAuthGrant, winner_claims["grant_id"])
    assert grant_row is not None
    assert grant_row.revoked_at is not None


async def test_sec_auth_015_concurrent_refresh_token_race_closes_cwe362(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2b: Concurrent refresh_token race gives 1x200, (N-1)x400 + family revocation."""
    user = await make_user("s15_rt_race", workspace_role="WORKSPACE_MEMBER")
    ws_slug = await _get_workspace_slug(api_env.seed, user.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    pub = await _register_client(api_env, name="S15 Refresh Race App")
    code, verifier = await _issue_auth_code(
        api_env,
        user,
        client_id=pub["client_id"],
        redirect_uri=pub["redirect_uri"],
        resource=ws_resource,
    )
    r_init = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": pub["client_id"],
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": pub["redirect_uri"],
            "resource": ws_resource,
        },
    )
    assert r_init.status_code == 200
    initial_rt = r_init.json()["refresh_token"]
    grant_id = verify_access_token(r_init.json()["access_token"])["grant_id"]

    n_racers = 5
    responses = await asyncio.gather(
        *[
            api_env.client.post(
                "/oauth/token",
                data={
                    "grant_type": "refresh_token",
                    "client_id": pub["client_id"],
                    "refresh_token": initial_rt,
                },
            )
            for _ in range(n_racers)
        ]
    )

    ok_resps = [r for r in responses if r.status_code == 200]
    err_resps = [r for r in responses if r.status_code == 400]
    assert len(ok_resps) == 1, (
        f"Expected strictly 1 winner, got {[r.status_code for r in responses]}"
    )
    assert len(err_resps) == n_racers - 1
    assert all(r.json()["error"] == "invalid_grant" for r in err_resps)

    # Losers triggered revoke_grant_family -> rotated refresh token and parent grant are revoked!
    rotated_rt = ok_resps[0].json()["refresh_token"]
    r_follow = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": pub["client_id"],
            "refresh_token": rotated_rt,
        },
    )
    assert r_follow.status_code == 400
    assert r_follow.json()["error"] == "invalid_grant"

    api_env.seed.expire_all()
    grant_row = await api_env.seed.get(OAuthGrant, grant_id)
    assert grant_row is not None
    assert grant_row.revoked_at is not None

    active_rts = (
        (
            await api_env.seed.execute(
                select(OAuthRefreshToken).where(
                    OAuthRefreshToken.grant_id == grant_row.id,
                    OAuthRefreshToken.revoked_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    assert active_rts == []


async def test_sec_auth_015_concurrent_device_code_race_closes_cwe362(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2c: Concurrent approved device_code poll gives 1x200 & (N-1)x400 invalid_grant."""
    user = await make_user("s15_dev_race", workspace_role="WORKSPACE_MEMBER")
    ws_slug = await _get_workspace_slug(api_env.seed, user.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    conf = await _register_client(
        api_env,
        name="S15 Device Race Conf",
        client_type="confidential",
        auth_method="client_secret_basic",
    )
    device_code, _ = await _create_and_approve_device_code(
        api_env,
        user,
        client_id=conf["client_id"],
        resource=ws_resource,
    )

    n_racers = 5
    responses = await asyncio.gather(
        *[
            api_env.client.post(
                "/oauth/token",
                headers=_basic_auth_header(conf["client_id"], conf["client_secret"]),
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                    "device_code": device_code,
                },
            )
            for _ in range(n_racers)
        ]
    )

    ok_resps = [r for r in responses if r.status_code == 200]
    err_resps = [r for r in responses if r.status_code == 400]
    assert len(ok_resps) == 1, (
        f"Expected strictly 1 winner, got {[r.status_code for r in responses]}"
    )
    assert len(err_resps) == n_racers - 1
    assert all(r.json()["error"] == "invalid_grant" for r in err_resps)

    # Sequential replay of consumed device_code also returns 400 invalid_grant (never slow_down)
    r_seq = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf["client_id"], conf["client_secret"]),
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
        },
    )
    assert r_seq.status_code == 400
    assert r_seq.json()["error"] == "invalid_grant"

    # Winner's grant & refresh token remain valid
    r_rt = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf["client_id"], conf["client_secret"]),
        data={
            "grant_type": "refresh_token",
            "refresh_token": ok_resps[0].json()["refresh_token"],
        },
    )
    assert r_rt.status_code == 200


async def _fetch_device_poll_state(
    session: AsyncSession,
    device_code_raw: str,
) -> tuple[datetime | None, int, str]:
    """Read persisted last_polled_at, interval_sec, and status from PostgreSQL."""
    row = (
        await session.execute(
            text(
                "SELECT last_polled_at, interval_sec, status "
                "FROM lookup_oauth_device_code_by_hash(:sha)"
            ),
            {"sha": hash_token(device_code_raw)},
        )
    ).first()
    assert row is not None
    return (row[0], int(row[1]), str(row[2]))


async def test_sec_auth_015_confidential_and_inactive_device_polling_rejected(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 2d: Unauthenticated confidential device polling & disabled clients fail closed."""
    user = await make_user("s15_conf_dev", workspace_role="WORKSPACE_MEMBER")
    ws_slug = await _get_workspace_slug(api_env.seed, user.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    conf = await _register_client(
        api_env,
        name="S15 Confidential CLI",
        client_type="confidential",
        auth_method="client_secret_post",
    )

    # Initiate device flow while pending
    r_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": conf["client_id"], "resource": ws_resource},
    )
    assert r_dev.status_code == 200
    device_code = r_dev.json()["device_code"]
    user_code = r_dev.json()["user_code"]
    pending_state_before = await _fetch_device_poll_state(api_env.seed, device_code)
    assert pending_state_before == (None, 5, "pending")

    # 1. Confidential client polling WITHOUT secret while pending -> 401 invalid_client
    r_no_sec_pending = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf["client_id"],
            "device_code": device_code,
        },
    )
    assert r_no_sec_pending.status_code == 401
    assert r_no_sec_pending.json()["error"] == "invalid_client"

    # 2. Confidential client polling WITHOUT client_id or Basic auth -> 401 invalid_client
    r_no_cid = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
        },
    )
    assert r_no_cid.status_code == 401
    assert r_no_cid.json()["error"] == "invalid_client"

    # 2b. Confidential client polling PENDING device code WITH WRONG non-empty secret
    #     (client_secret_post and HTTP Basic, repeated) -> 401 invalid_client, DB untouched
    for _ in range(2):
        r_pend_bad_post = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": conf["client_id"],
                "client_secret": "kb_ocs_wrong_pending_secret",
                "device_code": device_code,
            },
        )
        assert r_pend_bad_post.status_code == 401
        assert r_pend_bad_post.json()["error"] == "invalid_client"

        r_pend_bad_basic = await api_env.client.post(
            "/oauth/token",
            headers=_basic_auth_header(conf["client_id"], "kb_ocs_wrong_pending_basic"),
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "device_code": device_code,
            },
        )
        assert r_pend_bad_basic.status_code == 401
        assert r_pend_bad_basic.json()["error"] == "invalid_client"

    assert await _fetch_device_poll_state(api_env.seed, device_code) == pending_state_before

    # 2c. Confidential client polling DENIED device code WITH WRONG non-empty secret -> 401
    r_dev_denied = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": conf["client_id"], "resource": ws_resource},
    )
    assert r_dev_denied.status_code == 200
    denied_dev_code = r_dev_denied.json()["device_code"]
    denied_user_code = r_dev_denied.json()["user_code"]

    dev_sid = uuid.uuid4()
    _bind_dev_csrf(api_env, dev_sid)
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=dev_sid,
    )
    r_deny_act = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={"user_code": denied_user_code, "approved": False},
    )
    assert r_deny_act.status_code == 200
    api_env.resolver.principal = None

    denied_state_before = await _fetch_device_poll_state(api_env.seed, denied_dev_code)
    assert denied_state_before == (None, 5, "denied")

    r_denied_bad_post = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf["client_id"],
            "client_secret": "kb_ocs_wrong_denied_secret",
            "device_code": denied_dev_code,
        },
    )
    assert r_denied_bad_post.status_code == 401
    assert r_denied_bad_post.json()["error"] == "invalid_client"

    r_denied_bad_basic = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf["client_id"], "kb_ocs_wrong_denied_basic"),
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": denied_dev_code,
        },
    )
    assert r_denied_bad_basic.status_code == 401
    assert r_denied_bad_basic.json()["error"] == "invalid_client"
    assert await _fetch_device_poll_state(api_env.seed, denied_dev_code) == denied_state_before

    # 2d. Confidential client polling UNAPPROVED EXPIRED device code WITH WRONG non-empty secret
    #     (both expires_at<=now and explicit status='expired') -> 401 invalid_client, untouched
    r_dev_exp = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": conf["client_id"], "resource": ws_resource},
    )
    assert r_dev_exp.status_code == 200
    exp_dev_code = r_dev_exp.json()["device_code"]
    exp_user_code = r_dev_exp.json()["user_code"]

    await api_env.seed.execute(
        update(OAuthDeviceCode)
        .where(OAuthDeviceCode.user_code == exp_user_code)
        .values(expires_at=datetime.now(UTC) - timedelta(minutes=5))
    )
    await api_env.seed.commit()
    exp_state_before = await _fetch_device_poll_state(api_env.seed, exp_dev_code)
    assert exp_state_before == (None, 5, "pending")

    for bad_sec in ("kb_ocs_wrong_exp_post",):
        r_exp_bad_post = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": conf["client_id"],
                "client_secret": bad_sec,
                "device_code": exp_dev_code,
            },
        )
        assert r_exp_bad_post.status_code == 401
        assert r_exp_bad_post.json()["error"] == "invalid_client"

    r_exp_bad_basic = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf["client_id"], "kb_ocs_wrong_exp_basic"),
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": exp_dev_code,
        },
    )
    assert r_exp_bad_basic.status_code == 401
    assert r_exp_bad_basic.json()["error"] == "invalid_client"
    assert await _fetch_device_poll_state(api_env.seed, exp_dev_code) == exp_state_before

    await api_env.seed.execute(
        update(OAuthDeviceCode)
        .where(OAuthDeviceCode.user_code == exp_user_code)
        .values(status="expired", expires_at=datetime.now(UTC) + timedelta(minutes=5))
    )
    await api_env.seed.commit()
    exp_status_state_before = await _fetch_device_poll_state(api_env.seed, exp_dev_code)
    assert exp_status_state_before == (None, 5, "expired")

    r_exp_stat_post = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf["client_id"],
            "client_secret": "kb_ocs_wrong_exp_status_secret",
            "device_code": exp_dev_code,
        },
    )
    assert r_exp_stat_post.status_code == 401
    assert r_exp_stat_post.json()["error"] == "invalid_client"

    r_exp_stat_basic = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf["client_id"], "kb_ocs_wrong_exp_status_basic"),
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": exp_dev_code,
        },
    )
    assert r_exp_stat_basic.status_code == 401
    assert r_exp_stat_basic.json()["error"] == "invalid_client"
    assert await _fetch_device_poll_state(api_env.seed, exp_dev_code) == exp_status_state_before

    # Approve the original pending device code
    dev_sid = uuid.uuid4()
    _bind_dev_csrf(api_env, dev_sid)
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=dev_sid,
    )
    r_act = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": user_code,
            "approved": True,
            "scopes": ["agent:read"],
            "scope_tier_opt_in": "workspace",
        },
    )
    assert r_act.status_code == 200
    api_env.resolver.principal = None

    # 3. Confidential client polling approved code WITHOUT secret -> 401 invalid_client
    r_no_sec_approved = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf["client_id"],
            "device_code": device_code,
        },
    )
    assert r_no_sec_approved.status_code == 401
    assert r_no_sec_approved.json()["error"] == "invalid_client"

    # 4. Confidential client polling approved code WITH WRONG secret -> 401 invalid_client
    r_bad_post = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf["client_id"],
            "client_secret": "kb_ocs_wrong_secret_value",
            "device_code": device_code,
        },
    )
    assert r_bad_post.status_code == 401
    assert r_bad_post.json()["error"] == "invalid_client"

    r_bad_basic = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf["client_id"], "kb_ocs_wrong_basic_secret"),
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": device_code,
        },
    )
    assert r_bad_basic.status_code == 401
    assert r_bad_basic.json()["error"] == "invalid_client"

    # 5. Disabled / suspended / revoked / pending_admin_approval client -> 401 invalid_client
    for bad_status in ("disabled", "suspended", "revoked", "pending_admin_approval"):
        await api_env.seed.execute(
            update(OAuthClient)
            .where(OAuthClient.client_id == conf["client_id"])
            .values(status=bad_status)
        )
        await api_env.seed.commit()
        r_dis = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": conf["client_id"],
                "client_secret": conf["client_secret"],
                "device_code": device_code,
            },
        )
        assert r_dis.status_code == 401, f"{bad_status}: {r_dis.text}"
        assert r_dis.json()["error"] == "invalid_client"

    # Reactivate client -> approved code was NOT consumed by failed attempts and now succeeds!
    await api_env.seed.execute(
        update(OAuthClient)
        .where(OAuthClient.client_id == conf["client_id"])
        .values(status="active")
    )
    await api_env.seed.commit()

    r_ok = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf["client_id"],
            "client_secret": conf["client_secret"],
            "device_code": device_code,
        },
    )
    assert r_ok.status_code == 200, r_ok.text
    assert "access_token" in r_ok.json()

    # 6. Cross-workspace admin-registered confidential OAuthClient resolves via SECURITY DEFINER
    other_ws_id = await create_workspace(
        api_env.seed,
        slug=f"s15-other-{uuid.uuid4().hex[:8]}",
        name="S15 Other Workspace",
    )
    cross_secret = "kb_ocs_cross_ws_secret_123456"
    cross_client = OAuthClient(
        client_id=f"kb_cli_cross_{uuid.uuid4().hex[:10]}",
        client_name="S15 Cross Workspace CLI",
        client_type="confidential",
        client_secret_hash=hash_client_secret(cross_secret),
        client_secret_prefix="kb_ocs_cro...",  # noqa: S106
        redirect_uris=["http://127.0.0.1:8080/callback"],
        status="active",
        workspace_id=other_ws_id,
    )
    api_env.seed.add(cross_client)
    await api_env.seed.commit()

    r_cross_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": cross_client.client_id, "resource": ws_resource},
    )
    assert r_cross_dev.status_code == 200
    cross_dev_code = r_cross_dev.json()["device_code"]
    cross_user_code = r_cross_dev.json()["user_code"]
    await api_env.seed.execute(
        update(OAuthDeviceCode)
        .where(OAuthDeviceCode.user_code == cross_user_code)
        .values(workspace_id=user.workspace_id)
    )
    await api_env.seed.commit()
    dev_sid = uuid.uuid4()
    _bind_dev_csrf(api_env, dev_sid)
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=dev_sid,
    )
    r_cross_act = await api_env.client.post(
        "/api/v1/oauth/device/activate",
        json={
            "user_code": cross_user_code,
            "approved": True,
            "scopes": ["agent:read"],
            "scope_tier_opt_in": "workspace",
        },
    )
    assert r_cross_act.status_code == 200, r_cross_act.text
    api_env.resolver.principal = None
    r_cross_bad = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": cross_client.client_id,
            "client_secret": "kb_ocs_wrong_cross_secret",
            "device_code": cross_dev_code,
        },
    )
    assert r_cross_bad.status_code == 401
    assert r_cross_bad.json()["error"] == "invalid_client"

    r_cross_ok = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(cross_client.client_id, cross_secret),
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "device_code": cross_dev_code,
        },
    )
    assert r_cross_ok.status_code == 200, r_cross_ok.text
    assert "access_token" in r_cross_ok.json()


# =========================================================================
# 3. Environment & Mode Compatibility Parity
# =========================================================================


async def test_sec_auth_015_rfc8628_error_and_auth_method_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 3: Pending, slow_down, expired_token, access_denied & Basic/Post parity."""
    user = await make_user("s15_parity", workspace_role="WORKSPACE_MEMBER")
    ws_slug = await _get_workspace_slug(api_env.seed, user.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    # 3a. Confidential client via client_secret_post AND HTTP Basic parity
    conf_post = await _register_client(
        api_env,
        name="S15 Post Parity",
        client_type="confidential",
        auth_method="client_secret_post",
    )
    r_dev = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": conf_post["client_id"], "resource": ws_resource},
    )
    assert r_dev.status_code == 200
    dev_code = r_dev.json()["device_code"]
    user_code = r_dev.json()["user_code"]

    # authorization_pending with valid secret
    r_pend = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf_post["client_id"],
            "client_secret": conf_post["client_secret"],
            "device_code": dev_code,
        },
    )
    assert r_pend.status_code == 400
    assert r_pend.json()["error"] == "authorization_pending"

    # Immediate re-poll -> slow_down
    r_slow = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf_post["client_id"],
            "client_secret": conf_post["client_secret"],
            "device_code": dev_code,
        },
    )
    assert r_slow.status_code == 400
    assert r_slow.json()["error"] == "slow_down"

    # Mixed Basic + body client_secret -> 401 invalid_client
    r_mixed = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(conf_post["client_id"], conf_post["client_secret"]),
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_secret": conf_post["client_secret"],
            "device_code": dev_code,
        },
    )
    assert r_mixed.status_code == 401
    assert r_mixed.json()["error"] == "invalid_client"

    # User denies -> access_denied
    dev_sid = uuid.uuid4()
    _bind_dev_csrf(api_env, dev_sid)
    api_env.resolver.principal = PrincipalContext(
        principal_id=user.id,
        workspace_id=user.workspace_id,
        token_scopes=("session",),
        aal_level=2,
        session_id=dev_sid,
    )
    assert (
        await api_env.client.post(
            "/api/v1/oauth/device/activate",
            json={"user_code": user_code, "approved": False},
        )
    ).status_code == 200
    api_env.resolver.principal = None

    await api_env.seed.execute(
        update(OAuthDeviceCode)
        .where(OAuthDeviceCode.user_code == user_code)
        .values(last_polled_at=datetime.now(UTC) - timedelta(seconds=30))
    )
    await api_env.seed.commit()

    r_denied = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf_post["client_id"],
            "client_secret": conf_post["client_secret"],
            "device_code": dev_code,
        },
    )
    assert r_denied.status_code == 400
    assert r_denied.json()["error"] == "access_denied"

    # Unapproved expired code -> expired_token
    r_dev2 = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": conf_post["client_id"], "resource": ws_resource},
    )
    await api_env.seed.execute(
        update(OAuthDeviceCode)
        .where(OAuthDeviceCode.user_code == r_dev2.json()["user_code"])
        .values(status="expired", expires_at=datetime.now(UTC) + timedelta(minutes=5))
    )
    await api_env.seed.commit()
    r_exp = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": conf_post["client_id"],
            "client_secret": conf_post["client_secret"],
            "device_code": r_dev2.json()["device_code"],
        },
    )
    assert r_exp.status_code == 400
    assert r_exp.json()["error"] == "expired_token"

    # Public client disabled -> 401 invalid_client
    pub = await _register_client(api_env, name="S15 Pub Disabled")
    r_dev3 = await api_env.client.post(
        "/oauth/device/authorize",
        data={"client_id": pub["client_id"], "resource": ws_resource},
    )
    await api_env.seed.execute(
        update(OAuthClient)
        .where(OAuthClient.client_id == pub["client_id"])
        .values(status="disabled")
    )
    await api_env.seed.commit()
    r_pub_dis = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
            "client_id": pub["client_id"],
            "device_code": r_dev3.json()["device_code"],
        },
    )
    assert r_pub_dis.status_code == 401
    assert r_pub_dis.json()["error"] == "invalid_client"


# =========================================================================
# 4. Resource, Concurrency & Boundary Limits
# =========================================================================


async def test_sec_auth_015_pg_for_update_row_locks_and_boundary_cases(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 4: Verify FOR UPDATE SQL statements under kanban_app RLS and defensive error paths."""
    user = await make_user("s15_locks", workspace_role="WORKSPACE_MEMBER")
    ws_slug = await _get_workspace_slug(api_env.seed, user.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    pub = await _register_client(api_env, name="S15 Lock Audit App")
    code, verifier = await _issue_auth_code(
        api_env,
        user,
        client_id=pub["client_id"],
        redirect_uri=pub["redirect_uri"],
        resource=ws_resource,
    )
    dev_code, _ = await _create_and_approve_device_code(
        api_env,
        user,
        client_id=pub["client_id"],
        resource=ws_resource,
    )

    executed_sql: list[str] = []
    engine = api_env.seed.bind
    # Capture queries on app's session_factory engine (kanban_app role)
    app_raw = getattr(api_env.client._transport, "app", None)  # noqa: SLF001
    assert app_raw is not None
    app_engine = app_raw.state.session_factory._engine  # noqa: SLF001

    def _record_sql(
        _conn: Any,  # noqa: ANN401
        _cursor: Any,  # noqa: ANN401
        statement: str,
        _params: Any,  # noqa: ANN401
        _ctx: Any,  # noqa: ANN401
        _execmany: bool,  # noqa: FBT001
    ) -> None:
        executed_sql.append(statement)

    event.listen(app_engine.sync_engine, "before_cursor_execute", _record_sql)
    try:
        # 1. authorization_code exchange
        r_ac = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "authorization_code",
                "client_id": pub["client_id"],
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": pub["redirect_uri"],
                "resource": ws_resource,
            },
        )
        assert r_ac.status_code == 200

        # 2. refresh_token rotation
        r_rt = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "refresh_token",
                "client_id": pub["client_id"],
                "refresh_token": r_ac.json()["refresh_token"],
            },
        )
        assert r_rt.status_code == 200

        # 3. device_code exchange
        r_dc = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": pub["client_id"],
                "device_code": dev_code,
            },
        )
        assert r_dc.status_code == 200
    finally:
        event.remove(app_engine.sync_engine, "before_cursor_execute", _record_sql)

    assert engine is not None
    assert any("oauth_authorization_codes" in s and "FOR UPDATE" in s for s in executed_sql)
    assert any("oauth_refresh_tokens" in s and "FOR UPDATE" in s for s in executed_sql)
    assert any("oauth_device_codes" in s and "FOR UPDATE" in s for s in executed_sql)

    # Defensive boundary paths in poll_device_code (mock session)
    mock_session = AsyncMock()
    mock_res_none = MagicMock()
    mock_res_none.first.return_value = None
    mock_session.execute.return_value = mock_res_none
    with pytest.raises(OAuth2Error) as exc_nf:
        await poll_device_code(mock_session, device_code="missing", client_id_str="c1")
    assert exc_nf.value.error == "invalid_grant"

    # 1. Mock validation of _validate_device_client None + missing client_id confidential
    with pytest.raises(OAuth2Error) as exc_none_cli:
        _validate_device_client(
            None,
            client_id_str="c1",
            client_secret=None,
        )
    assert exc_none_cli.value.error == "invalid_client"

    # 2. Non-PG mock paths for create_device_authorization, get_device_code_info,
    #    lookup_device_code_for_activation, activate_device_code, and poll_device_code
    mock_cli_pub = MagicMock(spec=OAuthClient)
    mock_cli_pub.id = uuid.uuid4()
    mock_cli_pub.client_id = "pub_mock"
    mock_cli_pub.client_name = "Pub Mock"
    mock_cli_pub.client_type = "public"
    mock_cli_pub.status = "active"
    mock_cli_pub.workspace_id = uuid.uuid4()

    mock_sess_create = AsyncMock()
    mock_sess_create.add = MagicMock()
    res_cli_pub = MagicMock()
    res_cli_pub.scalar_one_or_none.return_value = mock_cli_pub
    res_uc_exists = MagicMock()
    res_uc_exists.scalar_one_or_none.return_value = MagicMock()
    res_uc_free = MagicMock()
    res_uc_free.scalar_one_or_none.return_value = None
    mock_sess_create.execute.side_effect = [res_cli_pub, res_uc_exists, res_uc_free]
    created_dev = await create_device_authorization(
        mock_sess_create,
        client_id_str="pub_mock",
        resource="http://test/mcp/agent",
        scope_str="agent:read",
        base_url="http://test",
    )
    assert created_dev.device_code

    # get_device_code_info non-PG not found & found
    mock_sess_info = AsyncMock()
    res_info_none = MagicMock()
    res_info_none.first.return_value = None
    mock_dev_info = MagicMock(spec=OAuthDeviceCode)
    mock_dev_info.user_code = "BCDF-GHJK"
    mock_dev_info.resource = "http://test/mcp/agent"
    mock_dev_info.surface = "agent"
    mock_dev_info.requested_scopes = ["agent:read"]
    mock_dev_info.allowed_projects = None
    mock_dev_info.status = "pending"
    mock_dev_info.expires_at = datetime.now(UTC) + timedelta(minutes=5)
    res_info_ok = MagicMock()
    res_info_ok.first.return_value = (mock_dev_info, mock_cli_pub)
    mock_sess_info.execute.side_effect = [res_info_none, res_info_ok]
    with pytest.raises(ProblemException) as exc_info_nf:
        await get_device_code_info(mock_sess_info, "BCDF-GHJK", rate_limit_key="m_k1")
    assert exc_info_nf.value.code == "NOT_FOUND"
    info_res = await get_device_code_info(mock_sess_info, "BCDF-GHJK", rate_limit_key="m_k2")
    assert info_res.client_id == "pub_mock"

    # lookup_device_code_for_activation non-PG
    res_act_lookup = MagicMock()
    res_act_lookup.scalar_one_or_none.return_value = mock_dev_info
    mock_sess_lookup = AsyncMock()
    mock_sess_lookup.execute.return_value = res_act_lookup
    assert await lookup_device_code_for_activation(mock_sess_lookup, "BCDF-GHJK") is mock_dev_info

    # activate_device_code non-PG (not found, server-level approval, denied)
    mock_sess_act = AsyncMock()
    mock_sess_act.add = MagicMock()
    mock_dev_srv = MagicMock(spec=OAuthDeviceCode)
    mock_dev_srv.id = uuid.uuid4()
    mock_dev_srv.user_code = "BCDF-GHJK"
    mock_dev_srv.resource = "http://test/mcp/agent"
    mock_dev_srv.surface = "agent"
    mock_dev_srv.requested_scopes = ["agent:read"]
    mock_dev_srv.allowed_projects = None
    mock_dev_srv.status = "pending"
    mock_dev_srv.expires_at = datetime.now(UTC) + timedelta(minutes=5)
    res_act_found = MagicMock()
    res_act_found.first.return_value = (mock_dev_srv, mock_cli_pub)
    mock_sess_act.execute.side_effect = [res_info_none, res_act_found]
    with pytest.raises(ProblemException) as exc_act_nf:
        await activate_device_code(
            mock_sess_act,
            raw_user_code="BCDF-GHJK",
            principal_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            approved=True,
            allowed_scopes=None,
            allowed_projects=None,
            rate_limit_key="m_k3",
        )
    assert exc_act_nf.value.code == "NOT_FOUND"
    grant_srv = await activate_device_code(
        mock_sess_act,
        raw_user_code="BCDF-GHJK",
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        approved=True,
        allowed_scopes=None,
        allowed_projects=None,
        scope_tier_opt_in="server",
        is_server_admin=True,
        rate_limit_key="m_k4",
    )
    assert grant_srv is not None
    assert grant_srv.scope_tier == "server"

    # poll_device_code mock: wrong secret rejected & PG locked_record missing
    mock_dev = MagicMock(spec=OAuthDeviceCode)
    mock_dev.expires_at = datetime.now(UTC) + timedelta(minutes=5)
    mock_dev.status = "approved"
    mock_dev.approved_grant_id = None
    mock_dev.last_polled_at = None
    mock_cli = MagicMock(spec=OAuthClient)
    mock_cli.client_id = "conf_cli"
    mock_cli.status = "active"
    mock_cli.client_type = "confidential"
    mock_cli.client_secret_hash = hash_client_secret("good_secret")
    mock_res_pair = MagicMock()
    mock_res_pair.first.return_value = (mock_dev, mock_cli)
    mock_session3 = AsyncMock()
    mock_session3.execute.return_value = mock_res_pair
    with pytest.raises(OAuth2Error) as exc_conf:
        await poll_device_code(
            mock_session3,
            device_code="code123",
            client_id_str="conf_cli",
            client_secret="bad",  # noqa: S106
        )
    assert exc_conf.value.error == "invalid_client"

    # PG session where locked_record vanishes under FOR UPDATE -> 400 invalid_grant
    pg_mock_sess = AsyncMock()
    pg_mock_sess.add = MagicMock()
    res_pg_hash = MagicMock()
    res_pg_hash.first.return_value = (
        uuid.uuid4(),
        "BCDF-GHJK",
        uuid.uuid4(),
        "cli-str",
        "CLI",
        uuid.uuid4(),
        ws_resource,
        "agent",
        ["agent:read"],
        None,
        uuid.uuid4(),
        uuid.uuid4(),
        ["agent:read"],
        "approved",
        datetime.now(UTC),
        datetime.now(UTC) + timedelta(minutes=5),
        None,
        5,
    )
    res_pg_locked_none = MagicMock()
    res_pg_locked_none.scalar_one_or_none.return_value = None
    pg_mock_sess.execute.side_effect = [res_pg_hash, MagicMock(), res_pg_locked_none]

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(device_mod, "_is_real_pg_session", lambda s: s is pg_mock_sess)
        with pytest.raises(OAuth2Error) as exc_locked_none:
            await poll_device_code(pg_mock_sess, device_code="some_code", client_id_str="cli-str")
    assert exc_locked_none.value.error == "invalid_grant"

    # Unapproved expired code on PG mock -> 400 expired_token via _update_device_state_rpc
    pg_exp_sess = AsyncMock()
    res_pg_exp = MagicMock()
    res_pg_exp.first.return_value = (
        uuid.uuid4(),
        "BCDF-GHJK",
        uuid.uuid4(),
        "cli-exp",
        "CLI",
        None,
        ws_resource,
        "agent",
        ["agent:read"],
        None,
        None,
        None,
        None,
        "pending",
        datetime.now(UTC) - timedelta(minutes=20),
        datetime.now(UTC) - timedelta(minutes=1),
        None,
        5,
    )
    res_cli_meta = MagicMock()
    res_cli_meta.first.return_value = (
        uuid.uuid4(),
        None,
        "cli-exp",
        "CLI",
        "public",
        None,
        "active",
        True,
    )
    pg_exp_sess.execute.side_effect = [res_pg_exp, res_cli_meta, MagicMock()]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(device_mod, "_is_real_pg_session", lambda s: s is pg_exp_sess)
        with pytest.raises(OAuth2Error) as exc_pg_exp:
            await poll_device_code(pg_exp_sess, device_code="exp_code", client_id_str="cli-exp")
    assert exc_pg_exp.value.error == "expired_token"

    # Missing client row from lookup_oauth_client_for_token_auth on PG mock -> 401 invalid_client
    pg_missing_cli_sess = AsyncMock()
    res_cli_none = MagicMock()
    res_cli_none.first.return_value = None
    pg_missing_cli_sess.execute.side_effect = [res_pg_exp, res_cli_none]
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(device_mod, "_is_real_pg_session", lambda s: s is pg_missing_cli_sess)
        with pytest.raises(OAuth2Error) as exc_pg_missing_cli:
            await poll_device_code(
                pg_missing_cli_sess, device_code="exp_code", client_id_str="cli-exp"
            )
    assert exc_pg_missing_cli.value.error == "invalid_client"


async def test_sec_auth_015_oauth_endpoint_defensive_branches(  # noqa: PLR0915
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 4b: Exercise defensive helper, consent, token, revoke, and admin branches."""
    # _parse_uuid_param & _check_no_token_in_query & _infer_surface_from_scopes
    with pytest.raises(OAuth2Error) as exc_uuid:
        _parse_uuid_param("not-a-uuid", param_name="policy_id")
    assert exc_uuid.value.error == "invalid_request"
    assert _infer_surface_from_scopes(["docs:read"]) == "docs"
    assert _infer_surface_from_scopes(["admin:read"]) == "admin"
    assert _infer_surface_from_scopes([]) == "agent"

    # Non-PG _lookup_oauth_client_by_client_id_rpc & _persist_registered_oauth_client
    sess_nonpg = AsyncMock()
    sess_nonpg.add = MagicMock()
    res_none_rpc = MagicMock()
    res_none_rpc.scalar_one_or_none.return_value = None
    sess_nonpg.execute.return_value = res_none_rpc
    assert await _lookup_oauth_client_by_client_id_rpc(sess_nonpg, "cid") is None
    await _persist_registered_oauth_client(
        sess_nonpg,
        OAuthClient(
            client_id="c1", client_name="C1", client_type="public", redirect_uris=["https://a/cb"]
        ),
    )

    # _resolve_target_scope unknown ws / non-member / unknown project
    sess_ts = AsyncMock()
    r_none = MagicMock()
    r_none.scalar_one_or_none.return_value = None
    r_ws = MagicMock()
    r_ws.scalar_one_or_none.return_value = uuid.uuid4()
    r_sw_none = MagicMock()
    r_sw_none.first.return_value = None
    r_sw_ok = MagicMock()
    r_sw_ok.first.return_value = (uuid.uuid4(), uuid.uuid4())
    sess_ts.execute.side_effect = [r_none, r_ws, r_sw_none, r_ws, r_sw_ok, r_none]
    with pytest.raises(OAuth2Error):
        await _resolve_target_scope(
            sess_ts, "http://test/mcp/agent/w/missing", "http://test", uuid.uuid4(), uuid.uuid4()
        )
    with pytest.raises(OAuth2Error):
        await _resolve_target_scope(
            sess_ts, "http://test/mcp/agent/w/ws1", "http://test", uuid.uuid4(), uuid.uuid4()
        )
    with pytest.raises(OAuth2Error):
        await _resolve_target_scope(
            sess_ts, "http://test/mcp/agent/w/ws1/p/NOPE", "http://test", uuid.uuid4(), uuid.uuid4()
        )

    req_q = Request(
        {"type": "http", "method": "GET", "query_string": b"access_token=bad", "headers": []}
    )
    with pytest.raises(OAuth2Error):
        _check_no_token_in_query(req_q)

    # get_db_session unconfigured
    req_nofac = Request({"type": "http", "method": "GET", "query_string": b"", "headers": []})
    req_nofac.scope["app"] = MagicMock()
    req_nofac.scope["app"].state = MagicMock(spec=[])
    gen = get_db_session(req_nofac)
    with pytest.raises(RuntimeError):
        await anext(gen)

    # _parse_request_payload JSON valid, invalid & empty form
    req_good_json = Request(
        {
            "type": "http",
            "method": "POST",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
        }
    )
    req_good_json.json = AsyncMock(return_value={"k": "v"})  # type: ignore[method-assign]
    assert await _parse_request_payload(req_good_json) == {"k": "v"}

    req_bad_json = Request(
        {
            "type": "http",
            "method": "POST",
            "query_string": b"",
            "headers": [(b"content-type", b"application/json")],
        }
    )
    req_bad_json.json = AsyncMock(side_effect=ValueError("bad json"))  # type: ignore[method-assign]
    assert await _parse_request_payload(req_bad_json) == {}
    req_empty = Request({"type": "http", "method": "POST", "query_string": b"", "headers": []})
    req_empty.body = AsyncMock(return_value=b"")  # type: ignore[method-assign]
    assert await _parse_request_payload(req_empty) == {}

    # _require_admin_aal2 failures
    aal1_caller = PrincipalContext(
        principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), aal_level=1
    )
    with pytest.raises(ProblemException) as exc_aal:
        await _require_admin_aal2(aal1_caller, AsyncMock())
    assert exc_aal.value.code == "AAL2_REQUIRED"

    aal2_caller = PrincipalContext(
        principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), aal_level=2
    )
    sess_non_admin = AsyncMock()
    res_false = MagicMock()
    res_false.scalar_one.return_value = False
    sess_non_admin.execute.return_value = res_false
    with pytest.raises(ProblemException) as exc_forb:
        await _require_admin_aal2(aal2_caller, sess_non_admin)
    assert exc_forb.value.code == "FORBIDDEN"

    # oauth_register_client empty grant_types + oauth_device_authorize missing params
    req_ok = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oauth/authorize",
            "app": _rl_app(),
            "client": ("10.1.2.3", 1234),
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        }
    )
    with pytest.raises(OAuth2Error) as exc_gt:
        await oauth_register_client(
            req_ok,
            OAuthClientRegisterRequest(redirect_uris=["https://app.example/cb"], grant_types=[]),
            AsyncMock(),
        )
    assert exc_gt.value.error == "invalid_client_metadata"

    req_ok.body = AsyncMock(return_value=b"client_id=")  # type: ignore[method-assign]
    with pytest.raises(OAuth2Error) as exc_dev_req:
        await oauth_device_authorize(req_ok, AsyncMock())
    assert exc_dev_req.value.error == "invalid_request"

    # oauth_authorize parameter checks
    for kwargs in (
        {"response_type": None},
        {"response_type": "token"},
        {"response_type": "code", "client_id": None},
        {"response_type": "code", "client_id": "c1", "redirect_uri": None},
    ):
        with pytest.raises(OAuth2Error):
            await oauth_authorize(req_ok, AsyncMock(), **kwargs)

    # oauth_authorize bad challenge len & invalid scope
    mock_sess_auth = AsyncMock()
    cli_obj = OAuthClient(
        id=uuid.uuid4(),
        client_id="c1",
        client_name="C1",
        client_type="public",
        redirect_uris=["https://app.example/cb"],
        status="active",
        pkce_enforce=True,
    )
    res_cli_auth = MagicMock()
    res_cli_auth.scalar_one_or_none.return_value = cli_obj
    mock_sess_auth.execute.return_value = res_cli_auth
    with pytest.raises(OAuth2Error):
        await oauth_authorize(
            req_ok,
            mock_sess_auth,
            response_type="code",
            client_id="c1",
            redirect_uri="https://app.example/cb",
            code_challenge="short",
            code_challenge_method="S256",
            state="st",
        )
    resp_bad_scope = await oauth_authorize(
        req_ok,
        mock_sess_auth,
        response_type="code",
        client_id="c1",
        redirect_uri="https://app.example/cb",
        code_challenge="a" * 43,
        code_challenge_method="S256",
        state="st",
        resource="https://app.example/mcp/agent",
        scope="admin:write",
    )
    assert resp_bad_scope.status_code == 302
    assert "invalid_scope" in resp_bad_scope.headers["location"]

    # _resolve_refresh_workspace exception path
    g_srv = OAuthGrant(
        id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        principal_id=uuid.uuid4(),
        client_id=uuid.uuid4(),
        surface="agent",
        scopes=["agent:read"],
        scope_tier="server",
    )
    sess_ws_err = AsyncMock()
    res_ws_id = MagicMock()
    res_ws_id.scalar_one_or_none.return_value = uuid.uuid4()
    res_ws_none = MagicMock()
    res_ws_none.first.return_value = None
    sess_ws_err.execute.side_effect = [res_ws_id, MagicMock(), res_ws_none]
    with pytest.raises(OAuth2Error) as exc_ws_mem:
        await _resolve_refresh_workspace(sess_ws_err, g_srv, "foreign-ws", "server")
    assert exc_ws_mem.value.error == "access_denied"

    # oauth_authorize_decision invalid redirect
    req_dec = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oauth/authorize/decision",
            "scheme": "http",
            "server": ("test", 80),
            "query_string": b"",
            "headers": [
                (b"content-type", b"application/x-www-form-urlencoded"),
                (b"origin", b"http://test"),
                (b"host", b"test"),
            ],
        }
    )
    req_dec.scope["app"] = MagicMock()
    req_dec.scope["app"].state = MagicMock(spec=[])
    csrf_tok = generate_consent_csrf_token(
        session_hmac_key=b"s" * 32,
        session_id=aal2_caller.session_id,
        client_id="c1",
        redirect_uri="https://app.example/cb",
        code_challenge="a" * 43,
        state="st",
        surface="agent",
        resource="http://test/mcp/agent",
    )
    req_dec.body = AsyncMock(  # type: ignore[method-assign]
        return_value=(
            f"client_id=c1&redirect_uri=https://app.example/cb&resource=http://test/mcp/agent"
            f"&code_challenge={'a' * 43}&state=st&action=approve&csrf_token={csrf_tok}"
            f"&scopes=agent:read"
        ).encode()
    )
    res_cli_none = MagicMock()
    res_cli_none.scalar_one_or_none.return_value = None
    sess_dec = AsyncMock()
    sess_dec.execute.return_value = res_cli_none
    with pytest.raises(OAuth2Error) as exc_dec_cli:
        await oauth_authorize_decision(req_dec, aal2_caller, sess_dec)
    assert exc_dec_cli.value.error == "invalid_request"

    # oauth_token_endpoint: Basic header errors, missing code, missing refresh_token,
    # missing device_code, unsupported grant_type
    for bad_hdr in (
        b"Basic " + base64.b64encode(b"nocolon"),
        b"Basic !!!not-base64!!!",
    ):
        req_bad_hdr = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/oauth/token",
                "app": _rl_app(),
                "query_string": b"",
                "headers": [
                    (b"content-type", b"application/x-www-form-urlencoded"),
                    (b"authorization", bad_hdr),
                ],
            }
        )
        req_bad_hdr.body = AsyncMock(return_value=b"grant_type=client_credentials")  # type: ignore[method-assign]
        with pytest.raises(OAuth2Error) as exc_bh:
            await oauth_token_endpoint(req_bad_hdr, AsyncMock())
        assert exc_bh.value.error == "invalid_client"

    req_tok = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oauth/token",
            "app": _rl_app(),
            "query_string": b"",
            "headers": [
                (b"content-type", b"application/x-www-form-urlencoded"),
                (b"authorization", b"Basic " + base64.b64encode(b"cid_a:sec_a")),
            ],
        }
    )
    req_tok.body = AsyncMock(return_value=b"grant_type=authorization_code&client_id=cid_b")  # type: ignore[method-assign]
    with pytest.raises(OAuth2Error) as exc_cid_mis:
        await oauth_token_endpoint(req_tok, AsyncMock())
    assert exc_cid_mis.value.error == "invalid_client"

    req_plain = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oauth/token",
            "app": _rl_app(),
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        }
    )
    for body_bytes in (
        b"grant_type=authorization_code",
        b"grant_type=refresh_token",
        b"grant_type=urn:ietf:params:oauth:grant-type:device_code",
        b"grant_type=client_credentials",
    ):
        req_plain.body = AsyncMock(return_value=body_bytes)  # type: ignore[method-assign]
        with pytest.raises(OAuth2Error):
            await oauth_token_endpoint(req_plain, AsyncMock())

    # Admin & self-service 404/400 validation errors + revoke empty/invalid/rt
    sess_admin = AsyncMock()
    res_adm_ok = MagicMock()
    res_adm_ok.scalar_one.return_value = True
    res_none = MagicMock()
    res_none.scalar_one_or_none.return_value = None
    sess_admin.execute.side_effect = [res_none]
    with pytest.raises(ProblemException) as exc_404_grant:
        await revoke_user_oauth_grant(uuid.uuid4(), aal2_caller, sess_admin)
    assert exc_404_grant.value.status == 404

    sess_adm_rev = AsyncMock()
    sess_adm_rev.execute.side_effect = [res_adm_ok, res_none]
    with pytest.raises(ProblemException) as exc_adm_404:
        await admin_revoke_oauth_grant(uuid.uuid4(), aal2_caller, sess_adm_rev)
    assert exc_adm_404.value.status == 404

    sess_admin2 = AsyncMock()
    sess_admin2.execute.return_value = res_adm_ok
    for bad_req in (
        AdminOAuthClientCreateRequest(
            redirect_uris=["https://app.example/cb"],
            token_endpoint_auth_method="bogus",  # noqa: S106
        ),
        AdminOAuthClientCreateRequest(
            redirect_uris=["https://app.example/cb"], grant_types=["client_credentials"]
        ),
        AdminOAuthClientCreateRequest(
            redirect_uris=["https://app.example/cb"], client_type="bogus"
        ),
        AdminOAuthClientCreateRequest(
            redirect_uris=["https://app.example/cb"], client_type="public", pkce_enforce=False
        ),
    ):
        with pytest.raises(ProblemException):
            await admin_register_oauth_client(bad_req, aal2_caller, sess_admin2)

    req_rev = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oauth/revoke",
            "app": _rl_app(),
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        }
    )
    for rev_body in (
        b"token=",
        b"token=eyJhbGciOiJFUzI1NiJ9.bad.sig",
        b"token=opaque_unknown_rt",
    ):
        req_rev.body = AsyncMock(return_value=rev_body)  # type: ignore[method-assign]
        sess_rev = AsyncMock()
        sess_rev.add = MagicMock()
        res_rev_none = MagicMock()
        res_rev_none.scalar_one_or_none.return_value = None
        sess_rev.execute.return_value = res_rev_none
        resp_rev = await oauth_revoke_endpoint(req_rev, sess_rev)
        assert json.loads(bytes(resp_rev.body).decode()) == {}
    monkeypatch.undo()


async def test_sec_auth_015_oauth_coverage_completeness() -> None:  # noqa: PLR0915
    """Case 4c: Cover remaining token, consent, workload exchange, and admin client branches."""
    # 1. authorization_code & refresh_token mismatch/inactive/redirect/resource/PKCE branches
    req_tok = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oauth/token",
            "app": _rl_app(),
            "client": ("127.0.0.1", 8080),
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        }
    )

    # Not found auth code
    sess = AsyncMock()
    res_none = MagicMock()
    res_none.scalar_one_or_none.return_value = None
    sess.execute.return_value = res_none
    req_tok.body = AsyncMock(  # type: ignore[method-assign]
        return_value=b"grant_type=authorization_code&code=nope&redirect_uri=https://a/cb"
    )
    with pytest.raises(OAuth2Error) as exc_ac_nf:
        await oauth_token_endpoint(req_tok, sess)
    assert exc_ac_nf.value.error == "invalid_grant"

    # Active auth code with client_id mismatch, redirect mismatch, resource mismatch, PKCE fail
    code_rec = MagicMock(spec=OAuthAuthorizationCode)
    code_rec.expires_at = datetime.now(UTC) + timedelta(minutes=5)
    code_rec.consumed_at = None
    code_rec.client_id = uuid.uuid4()
    code_rec.redirect_uri = "https://a/cb"
    code_rec.resource = "http://test/mcp/agent"
    code_rec.code_challenge = "challenge"
    res_code = MagicMock()
    res_code.scalar_one_or_none.return_value = code_rec

    cli_rec = MagicMock(spec=OAuthClient)
    cli_rec.id = code_rec.client_id
    cli_rec.client_id = "real_cid"
    cli_rec.client_type = "public"
    cli_rec.pkce_enforce = True
    cli_rec.status = "active"
    res_cli = MagicMock()
    res_cli.scalar_one_or_none.return_value = cli_rec

    # client_id mismatch
    sess.execute.side_effect = [res_code, res_cli]
    req_tok.body = AsyncMock(  # type: ignore[method-assign]
        return_value=b"grant_type=authorization_code&code=c&redirect_uri=https://a/cb&client_id=other"
    )
    with pytest.raises(OAuth2Error) as exc_cid:
        await oauth_token_endpoint(req_tok, sess)
    assert "mismatch" in exc_cid.value.description

    # redirect_uri mismatch
    sess.execute.side_effect = [res_code, res_cli]
    req_tok.body = AsyncMock(  # type: ignore[method-assign]
        return_value=b"grant_type=authorization_code&code=c&redirect_uri=https://evil/cb&client_id=real_cid"
    )
    with pytest.raises(OAuth2Error) as exc_red:
        await oauth_token_endpoint(req_tok, sess)
    assert exc_red.value.description == "redirect_uri mismatch"

    # resource mismatch
    sess.execute.side_effect = [res_code, res_cli]
    req_tok.body = AsyncMock(  # type: ignore[method-assign]
        return_value=b"grant_type=authorization_code&code=c&redirect_uri=https://a/cb&client_id=real_cid&resource=http://other/mcp"
    )
    with pytest.raises(OAuth2Error) as exc_res:
        await oauth_token_endpoint(req_tok, sess)
    assert exc_res.value.description == "resource mismatch"

    # PKCE failure
    sess.execute.side_effect = [res_code, res_cli]
    req_tok.body = AsyncMock(  # type: ignore[method-assign]
        return_value=b"grant_type=authorization_code&code=c&redirect_uri=https://a/cb&client_id=real_cid&code_verifier=bad"
    )
    with pytest.raises(OAuth2Error) as exc_pkce:
        await oauth_token_endpoint(req_tok, sess)
    assert "PKCE" in exc_pkce.value.description

    # refresh_token not found, client_id mismatch, revoked parent grant
    sess.execute.side_effect = None
    sess.execute.return_value = res_none
    req_tok.body = AsyncMock(return_value=b"grant_type=refresh_token&refresh_token=nope")  # type: ignore[method-assign]
    with pytest.raises(OAuth2Error) as exc_rt_nf:
        await oauth_token_endpoint(req_tok, sess)
    assert exc_rt_nf.value.error == "invalid_grant"

    rt_rec = MagicMock(spec=OAuthRefreshToken)
    rt_rec.expires_at = datetime.now(UTC) + timedelta(days=1)
    rt_rec.revoked_at = None
    rt_rec.client_id = cli_rec.id
    rt_rec.grant_id = uuid.uuid4()
    rt_rec.workspace_id = uuid.uuid4()
    res_rt = MagicMock()
    res_rt.scalar_one_or_none.return_value = rt_rec

    sess.execute.side_effect = [res_rt, res_cli]
    req_tok.body = AsyncMock(  # type: ignore[method-assign]
        return_value=b"grant_type=refresh_token&refresh_token=rt&client_id=wrong"
    )
    with pytest.raises(OAuth2Error) as exc_rt_cid:
        await oauth_token_endpoint(req_tok, sess)
    assert "mismatch" in exc_rt_cid.value.description

    rev_grant = MagicMock(spec=OAuthGrant)
    rev_grant.revoked_at = datetime.now(UTC)
    res_rev_g = MagicMock()
    res_rev_g.scalar_one_or_none.return_value = rev_grant
    sess.execute.side_effect = [res_rt, res_cli, res_rev_g]
    req_tok.body = AsyncMock(return_value=b"grant_type=refresh_token&refresh_token=rt")  # type: ignore[method-assign]
    with pytest.raises(OAuth2Error) as exc_pg_rev:
        await oauth_token_endpoint(req_tok, sess)
    assert "Parent grant" in exc_pg_rev.value.description

    # 2. RFC 8693 token-exchange error branches
    for bad_tx in (
        b"grant_type=urn:ietf:params:oauth:grant-type:token-exchange",
        b"grant_type=urn:ietf:params:oauth:grant-type:token-exchange&subject_token=a.b.c&subject_token_type=bad",
    ):
        req_tok.body = AsyncMock(return_value=bad_tx)  # type: ignore[method-assign]
        with pytest.raises(OAuth2Error):
            await oauth_token_endpoint(req_tok, sess)

    def _b64_json(d: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")

    tok_no_iss = f"{_b64_json({'alg': 'RS256'})}.{_b64_json({'sub': 'u1'})}.sig"
    req_tok.body = AsyncMock(  # type: ignore[method-assign]
        return_value=f"grant_type=urn:ietf:params:oauth:grant-type:token-exchange&subject_token={tok_no_iss}&subject_token_type=id_token".encode()
    )
    with pytest.raises(OAuth2Error) as exc_iss:
        await oauth_token_endpoint(req_tok, sess)
    assert "iss" in exc_iss.value.description

    tok_hdr = _b64_json({"alg": "RS256"})
    tok_pay = _b64_json({"iss": "https://idp.example", "sub": "u1"})
    tok_iss = f"{tok_hdr}.{tok_pay}.sig"
    res_pols_empty = MagicMock()
    res_pols_empty.scalars.return_value.all.return_value = []
    sess.execute.side_effect = None
    sess.execute.return_value = res_pols_empty
    req_tok.body = AsyncMock(  # type: ignore[method-assign]
        return_value=f"grant_type=urn:ietf:params:oauth:grant-type:token-exchange&subject_token={tok_iss}&subject_token_type=id_token".encode()
    )
    with pytest.raises(OAuth2Error) as exc_no_pol:
        await oauth_token_endpoint(req_tok, sess)
    assert "No active workload" in exc_no_pol.value.description

    pol = MagicMock(spec=WorkloadIdentityPolicy)
    pol.issuer = "https://idp.example"
    pol.allowed_cidrs = ["10.0.0.0/8"]
    res_pols = MagicMock()
    res_pols.scalars.return_value.all.return_value = [pol]
    sess.execute.return_value = res_pols
    with pytest.raises(OAuth2Error) as exc_cidr:
        await oauth_token_endpoint(req_tok, sess)
    assert exc_cidr.value.status_code == 403

    # 3. oauth_revoke_endpoint with matching refresh_token & admin_revoke/patch/delete
    sess_ok = AsyncMock()
    res_adm_ok = MagicMock()
    res_adm_ok.scalar_one.return_value = True
    res_rt_hit = MagicMock()
    res_rt_hit.scalar_one_or_none.return_value = rt_rec
    sess_ok.execute.side_effect = [res_rt_hit, MagicMock(), MagicMock()]
    req_rev = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oauth/revoke",
            "app": _rl_app(),
            "query_string": b"",
            "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        }
    )
    req_rev.body = AsyncMock(return_value=b"token=raw_rt_123")  # type: ignore[method-assign]
    assert (await oauth_revoke_endpoint(req_rev, sess_ok)).status_code == 200

    caller = PrincipalContext(principal_id=uuid.uuid4(), workspace_id=uuid.uuid4(), aal_level=2)
    mock_nested = MagicMock()
    mock_nested.__aenter__ = AsyncMock(return_value=None)
    mock_nested.__aexit__ = AsyncMock(return_value=None)
    sess_adm = AsyncMock()
    sess_adm.info = {}
    sess_adm.begin_nested = MagicMock(return_value=mock_nested)
    res_grant_hit = MagicMock()
    res_grant_hit.scalar_one_or_none.return_value = MagicMock(
        id=uuid.uuid4(), workspace_id=caller.workspace_id
    )
    res_seq = MagicMock()
    res_seq.scalar_one_or_none.return_value = uuid.uuid4()
    adm_queue = [res_adm_ok, res_grant_hit, MagicMock(), MagicMock(), res_seq]

    def _adm_exec(*_a: object, **_kw: object) -> MagicMock:
        if adm_queue:
            return adm_queue.pop(0)
        fb = MagicMock()
        fb.scalar_one_or_none.return_value = None
        fb.first.return_value = None
        return fb

    sess_adm.execute.side_effect = _adm_exec
    assert (await admin_revoke_oauth_grant(uuid.uuid4(), caller, sess_adm)).status_code == 204

    # admin_patch_oauth_client 404 + success with disabled status revoking active grant
    sess_patch = AsyncMock()
    sess_patch.execute.side_effect = [res_adm_ok, res_none]
    with pytest.raises(ProblemException) as exc_p404:
        await admin_patch_oauth_client(
            "missing", OAuthClientPatchRequest(status="disabled"), caller, sess_patch
        )
    assert exc_p404.value.status == 404

    cli_patch = OAuthClient(
        id=uuid.uuid4(),
        client_id="p_cli",
        client_name="P",
        client_type="public",
        client_secret_prefix=None,
        redirect_uris=["https://a/cb"],
        status="active",
        updated_at=datetime.now(UTC),
    )
    res_cli_patch = MagicMock()
    res_cli_patch.scalar_one_or_none.return_value = cli_patch
    res_grants_list = MagicMock()
    res_grants_list.scalars.return_value.all.return_value = [
        MagicMock(id=uuid.uuid4(), workspace_id=caller.workspace_id)
    ]
    sess_patch2 = AsyncMock()
    sess_patch2.execute.side_effect = [
        res_adm_ok,
        res_cli_patch,
        res_grants_list,
        MagicMock(),
        MagicMock(),
    ]
    r_patch = await admin_patch_oauth_client(
        "p_cli",
        OAuthClientPatchRequest(
            redirect_uris=["https://b.example/cb"],
            client_name="P2",
            status="disabled",
        ),
        caller,
        sess_patch2,
    )
    assert r_patch.status_code == 200

    # admin_delete_oauth_client 404 + soft-revoke
    sess_del = AsyncMock()
    sess_del.execute.side_effect = [res_adm_ok, res_none]
    with pytest.raises(ProblemException) as exc_d404:
        await admin_delete_oauth_client("missing", caller, sess_del)
    assert exc_d404.value.status == 404

    sess_del2 = AsyncMock()
    sess_del2.execute.side_effect = [
        res_adm_ok,
        res_cli_patch,
        res_grants_list,
        MagicMock(),
        MagicMock(),
    ]
    assert (await admin_delete_oauth_client("p_cli", caller, sess_del2)).status_code == 204

    # oauth_authorize_decision with empty scopes + _resolve_target_scope OAuth2Error
    req_dec = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/oauth/authorize/decision",
            "scheme": "http",
            "server": ("test", 80),
            "query_string": b"",
            "headers": [
                (b"content-type", b"application/x-www-form-urlencoded"),
                (b"origin", b"http://test"),
                (b"host", b"test"),
            ],
        }
    )
    req_dec.scope["app"] = MagicMock()
    req_dec.scope["app"].state = MagicMock(spec=[])
    csrf_tok = generate_consent_csrf_token(
        session_hmac_key=b"s" * 32,
        session_id=caller.session_id,
        client_id="p_cli",
        redirect_uri="https://b.example/cb",
        code_challenge="a" * 43,
        state="st",
        surface="agent",
        resource="http://test/mcp/agent",
    )
    cli_patch.status = "active"
    res_cli_active = MagicMock()
    res_cli_active.scalar_one_or_none.return_value = cli_patch
    sess_dec1 = AsyncMock()
    sess_dec1.execute.return_value = res_cli_active
    req_dec.body = AsyncMock(  # type: ignore[method-assign]
        return_value=(
            f"client_id=p_cli&redirect_uri=https://b.example/cb&resource=http://test/mcp/agent"
            f"&code_challenge={'a' * 43}&state=st&action=approve&csrf_token={csrf_tok}&scopes="
        ).encode()
    )
    resp_empty_sc = await oauth_authorize_decision(req_dec, caller, sess_dec1)
    assert resp_empty_sc.status_code == 302
    assert "invalid_scope" in resp_empty_sc.headers["location"]

    # _resolve_target_scope raises OAuth2Error -> redirect access_denied
    csrf_tok_ws = generate_consent_csrf_token(
        session_hmac_key=b"s" * 32,
        session_id=caller.session_id,
        client_id="p_cli",
        redirect_uri="https://b.example/cb",
        code_challenge="a" * 43,
        state="st",
        surface="agent",
        resource="http://test/mcp/agent/w/no-ws",
        requested_scopes=["agent:read"],
    )
    sess_dec2 = AsyncMock()
    sess_dec2.execute.side_effect = [res_cli_active, MagicMock(), res_none]
    req_dec.body = AsyncMock(  # type: ignore[method-assign]
        return_value=(
            f"client_id=p_cli&redirect_uri=https://b.example/cb"
            f"&resource=http://test/mcp/agent/w/no-ws"
            f"&code_challenge={'a' * 43}&state=st&action=approve&csrf_token={csrf_tok_ws}"
            f"&scopes=agent:read"
        ).encode()
    )
    resp_ws_err = await oauth_authorize_decision(req_dec, caller, sess_dec2)
    assert resp_ws_err.status_code == 302
    assert "access_denied" in resp_ws_err.headers["location"]


async def test_sec_auth_015_oauth_dcr_authorize_and_admin_lifecycle(  # noqa: PLR0915
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Case 4d: Live ASGI coverage for DCR errors, authorize errors, and admin client CRUD."""
    admin = await make_user("s15_adm_life", workspace_role="WORKSPACE_ADMIN")
    member = await make_user("s15_mem_life", workspace_role="WORKSPACE_MEMBER")
    ws_slug = await _get_workspace_slug(api_env.seed, admin.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"

    # 1. DCR validation rejections (/oauth/register)
    r_bad_uri = await api_env.client.post(
        "/oauth/register",
        json={"client_name": "Bad URI", "redirect_uris": ["http://evil.example/cb"]},
    )
    assert r_bad_uri.status_code == 400

    r_empty_gt = await api_env.client.post(
        "/oauth/register",
        json={
            "client_name": "Empty GT",
            "redirect_uris": ["http://127.0.0.1:8080/cb"],
            "grant_types": [],
        },
    )
    assert r_empty_gt.status_code == 400

    r_bad_gt = await api_env.client.post(
        "/oauth/register",
        json={
            "client_name": "Bad GT",
            "redirect_uris": ["http://127.0.0.1:8080/cb"],
            "grant_types": ["implicit"],
        },
    )
    assert r_bad_gt.status_code == 400

    r_bad_auth = await api_env.client.post(
        "/oauth/register",
        json={
            "client_name": "Bad Auth",
            "redirect_uris": ["http://127.0.0.1:8080/cb"],
            "token_endpoint_auth_method": "bogus_method",
        },
    )
    assert r_bad_auth.status_code == 400

    # 2. Enroll MFA factor for admin, then register public & confidential clients
    await api_env.seed.execute(
        text("SELECT kb_auth.totp_enroll(:p_id, :blob, :dek, 'test-kid-1')"),
        {
            "p_id": admin.id,
            "blob": b"\x01" + b"\x00" * 28,
            "dek": b"\x01" + b"\x00" * 44,
        },
    )
    res_mfa = await api_env.seed.execute(
        text("SELECT id FROM kb_auth.totp_get_pending(:p_id)"),
        {"p_id": admin.id},
    )
    p_row = res_mfa.mappings().first()
    if p_row:
        await api_env.seed.execute(
            text("SELECT kb_auth.totp_confirm(:p_fid, 100)"),
            {"p_fid": p_row["id"]},
        )
    await api_env.seed.commit()

    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    r_adm_pub = await api_env.client.post(
        "/api/v1/admin/oauth-clients",
        json={
            "client_name": "S15 Admin Pub",
            "redirect_uris": ["https://app.example/cb"],
            "client_type": "public",
            "token_endpoint_auth_method": "none",
        },
    )
    assert r_adm_pub.status_code == 201, r_adm_pub.text
    adm_pub_id = r_adm_pub.json()["client_id"]

    r_adm_conf = await api_env.client.post(
        "/api/v1/admin/oauth-clients",
        json={
            "client_name": "S15 Admin Conf",
            "redirect_uris": ["https://conf.example/cb"],
            "client_type": "confidential",
            "token_endpoint_auth_method": "client_secret_basic",
        },
    )
    assert r_adm_conf.status_code == 201
    adm_conf_id = r_adm_conf.json()["client_id"]

    r_list_env = await api_env.client.get(
        "/api/v1/admin/oauth-clients",
        params={"status": "active", "q": "S15 Admin", "envelope": "true"},
    )
    assert r_list_env.status_code == 200
    assert r_list_env.json()["total"] >= 2

    r_list_raw = await api_env.client.get("/api/v1/admin/oauth-clients")
    assert r_list_raw.status_code == 200
    assert isinstance(r_list_raw.json(), list)

    # Create code + grant on adm_conf_id, then patch disabled and permanent delete
    code_c, verifier_c = await _issue_auth_code(
        api_env,
        admin,
        client_id=adm_conf_id,
        redirect_uri="https://conf.example/cb",
        resource=ws_resource,
    )
    r_tok_c = await api_env.client.post(
        "/oauth/token",
        headers=_basic_auth_header(adm_conf_id, r_adm_conf.json()["client_secret"]),
        data={
            "grant_type": "authorization_code",
            "code": code_c,
            "code_verifier": verifier_c,
            "redirect_uri": "https://conf.example/cb",
            "resource": ws_resource,
        },
    )
    assert r_tok_c.status_code == 200

    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    r_patch = await api_env.client.patch(
        f"/api/v1/admin/oauth-clients/{adm_conf_id}",
        json={
            "client_name": "S15 Admin Conf Updated",
            "redirect_uris": ["https://conf2.example/cb"],
            "status": "disabled",
        },
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["status"] == "disabled"

    # Soft-revoke adm_pub_id, then bulk-delete empty (400) and purge
    r_soft_del = await api_env.client.delete(f"/api/v1/admin/oauth-clients/{adm_pub_id}")
    assert r_soft_del.status_code == 204

    r_bulk_empty = await api_env.client.post(
        "/api/v1/admin/oauth-clients/bulk-delete",
        json={},
    )
    assert r_bulk_empty.status_code == 400

    dcr_unused = await _register_client(api_env, name="S15 Stale DCR")
    r_bulk_ok = await api_env.client.post(
        "/api/v1/admin/oauth-clients/bulk-delete",
        json={
            "client_ids": [dcr_unused["client_id"]],
            "purge_unused_dcr": True,
            "purge_revoked": True,
        },
    )
    assert r_bulk_ok.status_code == 200
    assert dcr_unused["client_id"] in r_bulk_ok.json()["deleted_client_ids"]

    r_perm_del = await api_env.client.delete(
        f"/api/v1/admin/oauth-clients/{adm_conf_id}",
        params={"permanent": "true"},
    )
    assert r_perm_del.status_code == 204
    api_env.resolver.principal = None

    # 3. /oauth/authorize & /oauth/authorize/decision validation & redirect branches
    pub = await _register_client(api_env, name="S15 Authz Edge")
    _, challenge = _generate_pkce()

    # redirect_uri mismatch, bad challenge method, bad challenge len
    assert (
        await api_env.client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": pub["client_id"],
                "redirect_uri": "http://127.0.0.1:8080/wrong",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "st0",
            },
        )
    ).status_code == 400

    assert (
        await api_env.client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": pub["client_id"],
                "redirect_uri": pub["redirect_uri"],
                "code_challenge": challenge,
                "code_challenge_method": "plain",
                "state": "st0",
            },
        )
    ).status_code == 400

    assert (
        await api_env.client.get(
            "/oauth/authorize",
            params={
                "response_type": "code",
                "client_id": pub["client_id"],
                "redirect_uri": pub["redirect_uri"],
                "code_challenge": "short",
                "code_challenge_method": "S256",
                "state": "st0",
            },
        )
    ).status_code == 400

    # Unauthenticated JSON vs browser redirect
    r_unauth_json = await api_env.client.get(
        "/oauth/authorize",
        headers={"Accept": "application/json"},
        params={
            "response_type": "code",
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "scope": "agent:read",
            "state": "st0",
        },
        follow_redirects=False,
    )
    assert r_unauth_json.status_code == 401

    r_unauth_html = await api_env.client.get(
        "/oauth/authorize",
        headers={"Accept": "text/html"},
        params={
            "response_type": "code",
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st0",
        },
        follow_redirects=False,
    )
    assert r_unauth_html.status_code == 302
    assert r_unauth_html.headers["location"].startswith("/login")

    # Authenticated AAL1 member: admin surface denied, invalid_scope, unknown workspace
    api_env.resolver.principal = PrincipalContext(
        principal_id=member.id,
        workspace_id=member.workspace_id,
        token_scopes=("session",),
        aal_level=1,
    )
    r_adm_aal1 = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "http://test/mcp/admin",
            "state": "st1",
        },
        follow_redirects=False,
    )
    assert r_adm_aal1.status_code == 302
    assert "access_denied" in r_adm_aal1.headers["location"]

    r_bad_scope = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": ws_resource,
            "scope": "admin:destructive",
            "state": "st2",
        },
        follow_redirects=False,
    )
    assert r_bad_scope.status_code == 302
    assert "invalid_scope" in r_bad_scope.headers["location"]

    r_bad_ws = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": "http://test/mcp/agent/w/missing-ws-slug",
            "state": "st3",
        },
        follow_redirects=False,
    )
    assert r_bad_ws.status_code == 302
    assert "access_denied" in r_bad_ws.headers["location"]

    # Fetch valid consent CSRF token, then test deny and cross-origin CSRF rejection
    r_auth_ok = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": ws_resource,
            "state": "st4",
        },
        follow_redirects=False,
    )
    assert r_auth_ok.status_code == 200
    csrf_tok = _extract_csrf(r_auth_ok.text)

    r_cross_origin = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "resource": ws_resource,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st4",
            "action": "deny",
            "csrf_token": csrf_tok,
        },
        headers={"Origin": "https://evil.example"},
        follow_redirects=False,
    )
    assert r_cross_origin.status_code == 403

    r_bad_csrf = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "resource": ws_resource,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st4",
            "action": "deny",
            "csrf_token": "tampered_csrf",
        },
        headers={"Origin": "http://test"},
        follow_redirects=False,
    )
    assert r_bad_csrf.status_code == 403

    r_deny = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "resource": ws_resource,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st4",
            "action": "deny",
            "csrf_token": csrf_tok,
            "scopes": "agent:read",
        },
        headers={"Origin": "http://test"},
        follow_redirects=False,
    )
    assert r_deny.status_code == 302
    assert "access_denied" in r_deny.headers["location"]

    # Inactive client redirect on /oauth/authorize & /oauth/authorize/decision
    await api_env.seed.execute(
        update(OAuthClient)
        .where(OAuthClient.client_id == pub["client_id"])
        .values(status="disabled")
    )
    await api_env.seed.commit()
    r_inact_get = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st5",
        },
        follow_redirects=False,
    )
    assert r_inact_get.status_code == 302
    assert "unauthorized_client" in r_inact_get.headers["location"]

    r_inact_post = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": pub["client_id"],
            "redirect_uri": pub["redirect_uri"],
            "resource": ws_resource,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "st4",
            "action": "approve",
            "csrf_token": csrf_tok,
        },
        headers={"Origin": "http://test"},
        follow_redirects=False,
    )
    assert r_inact_post.status_code == 302
    assert "unauthorized_client" in r_inact_post.headers["location"]
    api_env.resolver.principal = None
