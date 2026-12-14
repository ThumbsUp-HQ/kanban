# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-778 (SEC-AUTH-018, CWE-294).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - Valid single-use workload OIDC token exchange (POST /oauth/token) succeeds.
   - Valid minted OAuth access token and workload JWT introspection succeed across
     surface='agent'|'docs'|'admin' and REST surface=None (SessionCookieResolver).
2. Exploit / Bypass Closure (SEC-AUTH-018 Negative Security Invariants):
   - Cross-policy workload JTI replay (same-workspace and cross-workspace, including
     trailing-slash issuer normalization) fails closed with 401 WORKLOAD_TOKEN_REPLAYED.
   - Mismatched issuer or non-canonical audience in introspect_subject_token(..., surface=None)
     and REST Authorization: Bearer requests fails closed (active=False / 401).
3. Environment & Mode Compatibility Parity:
   - Standalone localhost (http://localhost:8000) vs production KB_PUBLIC_ORIGIN /
     KANBAN_PUBLIC_ORIGIN / KB_PUBLIC_BASE_URL / KANBAN_PUBLIC_BASE_URL / PUBLIC_BASE_URL.
4. Resource, Concurrency & Boundary Limits:
   - Concurrent cross-policy replay race via asyncio.gather yields strictly 1 success.
   - kanban_app FORCE ROW LEVEL SECURITY preserves global (issuer, jti) uniqueness.
"""

from __future__ import annotations

import asyncio
import base64
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from joserfc import jwt as joserfc_jwt
from joserfc.jwk import KeySet
from sqlalchemy import text

import kanban.auth.oidc.workload as workload_module
from database.models.workload_identity import WorkloadIdentityPolicy
from kanban.auth.oidc.discovery import JwksCache
from kanban.auth.oidc.workload import validate_workload_jwt
from kanban.auth.sessions.resolver import SessionCookieResolver
from kanban.auth.sessions.service import SessionService
from kanban.oauth.jwt import (
    OAuthTokenError,
    _get_signing_eckey,
    _is_canonical_audience,
    get_jwks,
    mint_access_token,
    verify_access_token,
)
from kanban.oauth.server import OAuth2Error
from kanban.security.mcp_keys import introspect_subject_token
from kanban.tests.fixtures.fake_idp import FakeIdP
from kanban.tests.security.helpers import (
    add_role_binding,
    create_user,
    create_workspace,
    rebuild_era,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterator

    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db

_PUBLIC_ORIGIN_ENV_KEYS: tuple[str, ...] = (
    "KB_PUBLIC_ORIGIN",
    "KANBAN_PUBLIC_ORIGIN",
    "KB_PUBLIC_BASE_URL",
    "KANBAN_PUBLIC_BASE_URL",
    "PUBLIC_BASE_URL",
)


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _get_app(api_env: ApiEnv) -> FastAPI:
    return api_env.client._transport.app  # type: ignore[attr-defined,no-any-return]  # noqa: SLF001


@pytest.fixture(autouse=True)
def _setup_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure deterministic test key material and clear public origin env vars."""
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.setenv("KANBAN_MASTER_KEK", _b64(b"k" * 32))
    monkeypatch.setenv("KANBAN_AUTH_PEPPER", _b64(b"p" * 32))
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", _b64(b"s" * 32))
    monkeypatch.setenv("KANBAN_MASTER_KEK_KID", "test-kid-018")
    for key in _PUBLIC_ORIGIN_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def fake_idp() -> FakeIdP:
    """Provide an in-memory RS256 OIDC IdP."""
    return FakeIdP(
        issuer="https://token.actions.githubusercontent.com",
        client_id="https://kanban.example.com",
    )


@pytest.fixture
def idp_client(fake_idp: FakeIdP) -> Iterator[httpx.AsyncClient]:
    """Provide AsyncClient routed to FakeIdP."""
    client = httpx.AsyncClient(transport=fake_idp.as_transport(), base_url=fake_idp.issuer)
    workload_module._test_workload_client = client  # noqa: SLF001
    yield client
    workload_module._test_workload_client = None  # noqa: SLF001


def _install_real_resolver(api_env: ApiEnv) -> None:
    app = _get_app(api_env)
    sess_svc = getattr(app.state, "session_service", None)
    if not isinstance(sess_svc, SessionService):
        sess_svc = SessionService(b"s" * 32)
        app.state.session_service = sess_svc
    real_resolver = SessionCookieResolver(sess_svc, app.state.session_factory)
    api_env.resolver.resolve = real_resolver.resolve  # type: ignore[method-assign]
    api_env.resolver.principal = None


def _sign_server_jwt(claims: dict[str, Any]) -> str:
    eckey, kid = _get_signing_eckey()
    return str(joserfc_jwt.encode({"alg": "ES256", "typ": "JWT", "kid": kid}, claims, eckey))


async def _seed_oauth_grant(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal_id: uuid.UUID,
    surface: str = "agent",
    scope_tier: str = "workspace",
) -> tuple[str, uuid.UUID]:
    client_uuid = uuid.uuid4()
    client_id_str = f"cli-018-{client_uuid.hex[:8]}"
    grant_uuid = uuid.uuid4()
    await session.execute(
        text(
            "INSERT INTO oauth_clients "
            "(id, workspace_id, client_id, client_name, client_type, "
            " redirect_uris, pkce_enforce, status) "
            "VALUES (:id, :ws, :cid, 'SEC018 Client', 'public', "
            " ARRAY['http://127.0.0.1/cb'], true, 'active')"
        ),
        {"id": client_uuid, "ws": workspace_id, "cid": client_id_str},
    )
    await session.execute(
        text(
            "INSERT INTO oauth_grants "
            "(id, workspace_id, client_id, principal_id, surface, scopes, scope_tier) "
            "VALUES (:gid, :ws, :cid, :pid, :surf, ARRAY[:scope], :tier)"
        ),
        {
            "gid": grant_uuid,
            "ws": workspace_id,
            "cid": client_uuid,
            "pid": principal_id,
            "surf": surface,
            "scope": f"{surface}:read",
            "tier": scope_tier,
        },
    )
    await session.commit()
    return client_id_str, grant_uuid


async def _seed_workload_policy(  # noqa: PLR0913
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    creator_id: uuid.UUID,
    name: str,
    issuer: str = "https://token.actions.githubusercontent.com",
    client_id: str = "https://kanban.example.com",
) -> WorkloadIdentityPolicy:
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :pid, true), "
            "set_config('app.workspace_id', :ws, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"pid": str(creator_id), "ws": str(workspace_id)},
    )
    pol = WorkloadIdentityPolicy(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        name=name,
        issuer=issuer,
        client_id=client_id,
        subject_pattern="repo:org/*",
        required_claims_json={},
        surface="agent",
        scopes=["agent:read"],
        capability_mask=15,
        max_ttl_seconds=900,
        is_enabled=True,
        created_by_id=creator_id,
    )
    session.add(pol)
    await session.commit()
    return pol


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_018_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    fake_idp: FakeIdP,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid workload exchange and canonical OAuth JWTs (surface=agent|docs|admin|None) succeed."""
    origin = "http://localhost:8000"
    admin = await make_user("s18_happy", workspace_role="WORKSPACE_ADMIN")
    ws_slug = str(
        (
            await api_env.seed.execute(
                text("SELECT resolve_workspace_slug(:ws_id)"),
                {"ws_id": admin.workspace_id},
            )
        ).scalar_one()
    )

    # 1. Workload OIDC token exchange succeeds once and returns Bearer JWT
    pol = await _seed_workload_policy(
        api_env.seed,
        workspace_id=admin.workspace_id,
        creator_id=admin.id,
        name="SEC018 Happy Policy",
    )
    now = int(time.time())
    id_token = fake_idp.create_id_token(
        subject="repo:org/app:ref:main",
        issuer="https://token.actions.githubusercontent.com",
        audience="https://kanban.example.com",
        iat=now,
        exp=now + 300,
        custom_claims={"jti": f"happy-jti-{uuid.uuid4()}"},
    )
    mock_doc = AsyncMock()
    mock_doc.jwks_uri = "https://token.actions.githubusercontent.com/.well-known/jwks.json"
    keyset = KeySet.import_key_set({"keys": [fake_idp.jwk_public_dict]})

    monkeypatch.setenv("KB_PUBLIC_ORIGIN", origin)
    with (
        patch("kanban.auth.oidc.workload.fetch_discovery", return_value=mock_doc),
        patch.object(JwksCache, "get_keyset", return_value=keyset),
    ):
        ex_resp = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": id_token,
                "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                "policy_id": str(pol.id),
            },
        )
    assert ex_resp.status_code == 200, ex_resp.text
    ex_json = ex_resp.json()
    assert ex_json["token_type"] == "Bearer"
    assert ex_json["issued_token_type"] == "urn:ietf:params:oauth:token-type:access_token"
    assert "refresh_token" not in ex_json

    wl_tok = ex_json["access_token"]
    wl_claims = verify_access_token(
        wl_tok, expected_issuer=origin, require_issuer=True, require_audience=True
    )
    assert wl_claims["iss"] == origin
    assert wl_claims["aud"] == f"{origin}/mcp/agent"

    # Workload JWT introspects cleanly for both surface="agent" and surface=None
    for surf in ("agent", None):
        wl_intro = await introspect_subject_token(api_env.seed, wl_tok, surface=surf)
        assert wl_intro.active is True
        assert wl_intro.token_kind == "workload"
        assert wl_intro.surface == "agent"

    # 2. Minted OAuth JWTs across all canonical surfaces & audiences pass surface=None/explicit
    for surf in ("agent", "docs", "admin"):
        cid, gid = await _seed_oauth_grant(
            api_env.seed,
            workspace_id=admin.workspace_id,
            principal_id=admin.id,
            surface=surf,
            scope_tier="workspace",
        )
        tok = mint_access_token(
            issuer=origin,
            subject=admin.id,
            audience=f"{origin}/mcp/{surf}/w/{ws_slug}",
            surface=surf,
            scopes=[f"{surf}:read"],
            client_id=cid,
            grant_id=gid,
            workspace_id=admin.workspace_id,
            scope_tier="workspace",
        )
        res_explicit = await introspect_subject_token(
            api_env.seed,
            tok,
            surface=surf,
            expected_surface_url=f"{origin}/mcp/{surf}/w/{ws_slug}",
        )
        assert res_explicit.active is True
        assert res_explicit.surface == surf

        res_rest = await introspect_subject_token(api_env.seed, tok, surface=None)
        assert res_rest.active is True
        assert res_rest.token_kind == "oauth"

    # Canonical {origin}/api, {origin}, and {origin}/mcp audiences succeed with surface=None
    cid_api, gid_api = await _seed_oauth_grant(
        api_env.seed,
        workspace_id=admin.workspace_id,
        principal_id=admin.id,
        surface="agent",
        scope_tier="workspace",
    )
    for aud_url in (f"{origin}/api", origin, f"{origin}/mcp", f"{origin}/mcp/w/{ws_slug}"):
        api_tok = mint_access_token(
            issuer=origin,
            subject=admin.id,
            audience=aud_url,
            surface="agent",
            scopes=["agent:read"],
            client_id=cid_api,
            grant_id=gid_api,
            workspace_id=admin.workspace_id,
            scope_tier="workspace",
        )
        res_api = await introspect_subject_token(api_env.seed, api_tok, surface=None)
        assert res_api.active is True, f"Expected active for canonical audience {aud_url}"

    # End-to-end REST API bearer introspection via SessionCookieResolver succeeds
    _install_real_resolver(api_env)
    rest_tok = mint_access_token(
        issuer=origin,
        subject=admin.id,
        audience=f"{origin}/mcp/agent",
        surface="agent",
        scopes=["agent:read"],
        client_id=cid_api,
        grant_id=gid_api,
        workspace_id=admin.workspace_id,
        scope_tier="workspace",
    )
    r_rest = await api_env.client.get(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {rest_tok}"},
    )
    assert r_rest.status_code == 200, r_rest.text


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (SEC-AUTH-018 Negative Security Invariant)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_018_cross_policy_workload_jti_replay_same_and_cross_workspace(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    fake_idp: FakeIdP,
) -> None:
    """Replaying external (issuer, jti) across policies (same/cross workspace) fails closed 401."""
    admin_a = await make_user("s18_replay_a", workspace_role="WORKSPACE_ADMIN")
    ws_b = await create_workspace(api_env.seed, name="SEC018 Tenant B")
    admin_b = await create_user(api_env.seed, ws_b, handle="@s18_replay_b", display_name="Admin B")
    await add_role_binding(
        api_env.seed, ws_b, admin_b, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await rebuild_era(api_env.seed, ws_b)
    await api_env.seed.commit()

    # Two policies in SAME workspace (Policy B has trailing slash on issuer) + one in Workspace B
    pol_a1 = await _seed_workload_policy(
        api_env.seed,
        workspace_id=admin_a.workspace_id,
        creator_id=admin_a.id,
        name="Same-WS Policy A",
        issuer="https://token.actions.githubusercontent.com",
        client_id="https://kanban.example.com",
    )
    pol_a2 = await _seed_workload_policy(
        api_env.seed,
        workspace_id=admin_a.workspace_id,
        creator_id=admin_a.id,
        name="Same-WS Policy B",
        issuer="https://token.actions.githubusercontent.com/",
        client_id="https://kanban.example.com",
    )
    pol_b1 = await _seed_workload_policy(
        api_env.seed,
        workspace_id=ws_b,
        creator_id=admin_b,
        name="Cross-WS Policy B",
        issuer="https://token.actions.githubusercontent.com",
        client_id="https://kanban.example.com",
    )

    mock_doc = AsyncMock()
    mock_doc.jwks_uri = "https://token.actions.githubusercontent.com/.well-known/jwks.json"
    keyset = KeySet.import_key_set({"keys": [fake_idp.jwk_public_dict]})
    now = int(time.time())

    with (
        patch("kanban.auth.oidc.workload.fetch_discovery", return_value=mock_doc),
        patch.object(JwksCache, "get_keyset", return_value=keyset),
    ):
        # 1. Redeem same-workspace token against Policy A1 -> 200 OK
        tok_same = fake_idp.create_id_token(
            subject="repo:org/repo:ref:main",
            issuer="https://token.actions.githubusercontent.com",
            audience="https://kanban.example.com",
            iat=now,
            exp=now + 300,
            custom_claims={"jti": "jti-same-ws-123"},
        )
        r_ok1 = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": tok_same,
                "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                "policy_id": str(pol_a1.id),
            },
        )
        assert r_ok1.status_code == 200, r_ok1.text

        # Replay SAME JWT against Policy A2 (same workspace, trailing-slash issuer) -> 401 REPLAYED
        r_rep_same = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": tok_same,
                "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                "policy_id": str(pol_a2.id),
            },
        )
        assert r_rep_same.status_code == 401, r_rep_same.text
        assert r_rep_same.json()["error"] == "WORKLOAD_TOKEN_REPLAYED"

        # 2. Redeem cross-workspace token against Policy A1 -> 200 OK
        tok_cross = fake_idp.create_id_token(
            subject="repo:org/repo:ref:main",
            issuer="https://token.actions.githubusercontent.com",
            audience="https://kanban.example.com",
            iat=now,
            exp=now + 300,
            custom_claims={"jti": "jti-cross-ws-123"},
        )
        r_ok2 = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": tok_cross,
                "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                "policy_id": str(pol_a1.id),
            },
        )
        assert r_ok2.status_code == 200, r_ok2.text

        # Replay SAME JWT against Policy B1 in Workspace B -> 401 WORKLOAD_TOKEN_REPLAYED
        r_rep_cross = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": tok_cross,
                "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                "policy_id": str(pol_b1.id),
            },
        )
        assert r_rep_cross.status_code == 401, r_rep_cross.text
        assert r_rep_cross.json()["error"] == "WORKLOAD_TOKEN_REPLAYED"

        # Non-PG mock session fallback also includes normalized issuer and enforces replay
        seen_issuers: set[tuple[str, str]] = set()
        mock_sess = AsyncMock()

        async def _mock_exec(stmt: object, _params: dict[str, Any] | None = None) -> MagicMock:
            compiled = stmt.compile()  # type: ignore[attr-defined]
            params = compiled.params
            key_pair = (str(params["issuer"]), str(params["jti"]))
            res = MagicMock()
            if key_pair in seen_issuers:
                res.scalar_one_or_none.return_value = None
            else:
                seen_issuers.add(key_pair)
                res.scalar_one_or_none.return_value = uuid.uuid4()
            return res

        mock_sess.execute.side_effect = _mock_exec
        tok_mock = fake_idp.create_id_token(
            subject="repo:org/repo:ref:main",
            issuer="https://token.actions.githubusercontent.com",
            audience="https://kanban.example.com",
            iat=now,
            exp=now + 300,
            custom_claims={"jti": "jti-mock-018"},
        )
        claims_mock = await validate_workload_jwt(
            session=mock_sess, raw_jwt=tok_mock, policy=pol_a1, now=now
        )
        assert claims_mock["jti"] == "jti-mock-018"
        with pytest.raises(OAuth2Error) as exc_mock_rep:
            await validate_workload_jwt(session=mock_sess, raw_jwt=tok_mock, policy=pol_b1, now=now)
        assert exc_mock_rep.value.status_code == 401
        assert exc_mock_rep.value.error == "WORKLOAD_TOKEN_REPLAYED"


@pytest.mark.asyncio
async def test_sec_auth_018_rejects_mismatched_issuer_and_noncanonical_audience_surface_none(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Mismatched iss or non-canonical aud fails closed on surface=None introspection & REST."""
    admin = await make_user("s18_jwt_atk", workspace_role="WORKSPACE_ADMIN")
    cid, gid = await _seed_oauth_grant(
        api_env.seed,
        workspace_id=admin.workspace_id,
        principal_id=admin.id,
        surface="agent",
        scope_tier="workspace",
    )
    _install_real_resolver(api_env)

    default_origin = "http://localhost:8000"
    now = int(time.time())

    # 1. Mismatched issuer (even with canonical audience and valid ES256 signature)
    bad_iss_tok = _sign_server_jwt(
        {
            "iss": "https://other-issuer.example",
            "sub": str(admin.id),
            "aud": f"{default_origin}/mcp/agent",
            "surface": "agent",
            "scope": "agent:read",
            "client_id": cid,
            "grant_id": str(gid),
            "ws": str(admin.workspace_id),
            "scope_tier": "workspace",
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    res_bad_iss = await introspect_subject_token(api_env.seed, bad_iss_tok, surface=None)
    assert res_bad_iss.active is False
    r_bad_iss_rest = await api_env.client.get(
        "/api/v1/workspaces",
        headers={"Authorization": f"Bearer {bad_iss_tok}"},
    )
    assert r_bad_iss_rest.status_code == 401

    # 2. Non-canonical audiences (foreign origin, unrelated path, path smuggling, query/fragment)
    non_canonical_auds = (
        "https://unrelated-service.example/api",
        f"{default_origin}/unrelated",
        f"{default_origin}/api/v1/other",
        f"{default_origin}/evil/mcp/agent",
        f"{default_origin}/mcp/unknown",
        f"{default_origin}/mcp/agent/w/ws/extra",
        f"{default_origin}/mcp/agent?smuggle=1",
        f"{default_origin}/mcp/agent#frag",
        "http://user@localhost:8000/mcp/agent",
    )
    for bad_aud in non_canonical_auds:
        bad_aud_tok = _sign_server_jwt(
            {
                "iss": default_origin,
                "sub": str(admin.id),
                "aud": bad_aud,
                "surface": "agent",
                "scope": "agent:read",
                "client_id": cid,
                "grant_id": str(gid),
                "ws": str(admin.workspace_id),
                "scope_tier": "workspace",
                "jti": str(uuid.uuid4()),
                "iat": now,
                "exp": now + 300,
            }
        )
        res_bad_aud = await introspect_subject_token(api_env.seed, bad_aud_tok, surface=None)
        assert res_bad_aud.active is False, f"Expected failure for {bad_aud}"
        assert res_bad_aud.reason == "SURFACE_KEY_MISMATCH"
        r_bad_aud_rest = await api_env.client.get(
            "/api/v1/workspaces",
            headers={"Authorization": f"Bearer {bad_aud_tok}"},
        )
        assert r_bad_aud_rest.status_code == 401

    # 3. surface=None still rejects cross-surface aud vs surface claim and invalid workload aud
    cross_surf_tok = _sign_server_jwt(
        {
            "iss": default_origin,
            "sub": str(admin.id),
            "aud": f"{default_origin}/mcp/docs",
            "surface": "agent",
            "scope": "agent:read",
            "client_id": cid,
            "grant_id": str(gid),
            "ws": str(admin.workspace_id),
            "scope_tier": "workspace",
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    res_cross = await introspect_subject_token(api_env.seed, cross_surf_tok, surface=None)
    assert res_cross.active is False
    assert res_cross.reason == "SURFACE_KEY_MISMATCH"

    wl_ws_suffix_tok = _sign_server_jwt(
        {
            "iss": default_origin,
            "sub": str(admin.id),
            "aud": f"{default_origin}/mcp/agent/w/acme",
            "surface": "agent",
            "token_kind": "workload",
            "scope": "agent:read",
            "ws": str(admin.workspace_id),
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    assert (
        await introspect_subject_token(api_env.seed, wl_ws_suffix_tok, surface=None)
    ).reason == "SURFACE_KEY_MISMATCH"

    # Empty expected_issuer fails closed
    valid_tok = mint_access_token(
        issuer=default_origin,
        subject=admin.id,
        audience=f"{default_origin}/mcp/agent",
        surface="agent",
        scopes=["agent:read"],
        client_id=cid,
        grant_id=gid,
        workspace_id=admin.workspace_id,
    )
    assert (
        await introspect_subject_token(api_env.seed, valid_tok, surface=None, expected_issuer="")
    ).active is False


@pytest.mark.asyncio
async def test_sec_auth_018_verify_access_token_canonical_and_subpath_edges(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Direct verify_access_token enforces expected_audiences, subpath issuer, and foreign aud."""
    admin = await make_user("s18_jwt_edges", workspace_role="WORKSPACE_ADMIN")
    cid, gid = await _seed_oauth_grant(
        api_env.seed,
        workspace_id=admin.workspace_id,
        principal_id=admin.id,
        surface="agent",
        scope_tier="workspace",
    )
    default_origin = "http://localhost:8000"
    now = int(time.time())
    valid_tok = mint_access_token(
        issuer=default_origin,
        subject=admin.id,
        audience=f"{default_origin}/mcp/agent",
        surface="agent",
        scopes=["agent:read"],
        client_id=cid,
        grant_id=gid,
        workspace_id=admin.workspace_id,
    )

    assert get_jwks()["keys"]
    claims_exp_aud = verify_access_token(
        valid_tok,
        expected_issuer=default_origin,
        require_issuer=True,
        expected_audiences=[f"{default_origin}/mcp/agent", f"{default_origin}/api"],
    )
    assert claims_exp_aud["sub"] == str(admin.id)

    with pytest.raises(OAuthTokenError) as exc_aud_list:
        verify_access_token(
            valid_tok,
            expected_issuer=default_origin,
            require_issuer=True,
            expected_audiences=[f"{default_origin}/mcp/docs"],
        )
    assert exc_aud_list.value.code == "SURFACE_KEY_MISMATCH"

    assert _is_canonical_audience("", default_origin) is False
    assert _is_canonical_audience(f"{default_origin}/mcp/agent", "") is False

    with pytest.raises(OAuthTokenError):
        verify_access_token(valid_tok, expected_issuer="   ", require_issuer=False)
    with pytest.raises(OAuthTokenError):
        verify_access_token(valid_tok, expected_surface_url="   ")

    no_aud_tok = _sign_server_jwt({"iss": default_origin, "sub": str(admin.id), "exp": now + 300})
    with pytest.raises(OAuthTokenError) as exc_no_aud:
        verify_access_token(no_aud_tok, require_audience=True)
    assert exc_no_aud.value.code == "SURFACE_KEY_MISMATCH"

    with pytest.raises(OAuthTokenError):
        verify_access_token("not.a.jwt")

    subpath_iss = "https://auth.example.com/tenant"
    subpath_tok = mint_access_token(
        issuer=subpath_iss,
        subject=admin.id,
        audience=f"{subpath_iss}/mcp/agent",
        surface="agent",
        scopes=["agent:read"],
        client_id=cid,
        grant_id=gid,
        workspace_id=admin.workspace_id,
        allowed_projects=[uuid.uuid4()],
    )
    assert (
        verify_access_token(
            subpath_tok,
            expected_issuer=subpath_iss,
            require_issuer=True,
            require_audience=True,
        )["aud"]
        == f"{subpath_iss}/mcp/agent"
    )
    subpath_root_tok = mint_access_token(
        issuer=subpath_iss,
        subject=admin.id,
        audience=subpath_iss,
        surface="agent",
        scopes=["agent:read"],
        client_id=cid,
        grant_id=gid,
        workspace_id=admin.workspace_id,
    )
    assert (
        verify_access_token(
            subpath_root_tok,
            expected_issuer=subpath_iss,
            require_issuer=True,
            require_audience=True,
        )["aud"]
        == subpath_iss
    )
    bad_subpath_tok = mint_access_token(
        issuer=subpath_iss,
        subject=admin.id,
        audience="https://auth.example.com/other/mcp/agent",
        surface="agent",
        scopes=["agent:read"],
        client_id=cid,
        grant_id=gid,
        workspace_id=admin.workspace_id,
    )
    with pytest.raises(OAuthTokenError) as exc_subpath:
        verify_access_token(
            bad_subpath_tok,
            expected_issuer=subpath_iss,
            require_issuer=True,
            require_audience=True,
        )
    assert exc_subpath.value.code == "SURFACE_KEY_MISMATCH"

    # Expected surface URL with foreign origin still rejected by origin guard
    assert (
        await introspect_subject_token(
            api_env.seed,
            _sign_server_jwt(
                {
                    "iss": default_origin,
                    "sub": str(admin.id),
                    "aud": "https://foreign.example/mcp/agent",
                    "surface": "agent",
                    "token_kind": "workload",
                    "ws": str(admin.workspace_id),
                    "jti": str(uuid.uuid4()),
                    "iat": now,
                    "exp": now + 300,
                }
            ),
            surface="agent",
            expected_surface_url="https://foreign.example/mcp/agent",
        )
    ).reason == "SURFACE_KEY_MISMATCH"


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_018_environment_mode_parity_standalone_vs_production(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Standalone http://localhost:8000 and production public origin env vars stay in parity."""
    admin = await make_user("s18_parity", workspace_role="WORKSPACE_ADMIN")
    cid, gid = await _seed_oauth_grant(
        api_env.seed,
        workspace_id=admin.workspace_id,
        principal_id=admin.id,
        surface="agent",
        scope_tier="workspace",
    )

    # 1. Standalone default (no env vars set) accepts http://localhost:8000 and rejects prod origin
    sa_tok = mint_access_token(
        issuer="http://localhost:8000",
        subject=admin.id,
        audience="http://localhost:8000/mcp/agent",
        surface="agent",
        scopes=["agent:read"],
        client_id=cid,
        grant_id=gid,
        workspace_id=admin.workspace_id,
    )
    assert (await introspect_subject_token(api_env.seed, sa_tok, surface=None)).active is True

    # 2. Production env vars enforce configured public origin and reject standalone localhost token
    prod_origin = "https://kanban.prod.example"
    for env_var in _PUBLIC_ORIGIN_ENV_KEYS:
        for k in _PUBLIC_ORIGIN_ENV_KEYS:
            monkeypatch.delenv(k, raising=False)
        monkeypatch.setenv(env_var, prod_origin)

        prod_tok = mint_access_token(
            issuer=prod_origin,
            subject=admin.id,
            audience=f"{prod_origin}/mcp/agent",
            surface="agent",
            scopes=["agent:read"],
            client_id=cid,
            grant_id=gid,
            workspace_id=admin.workspace_id,
        )
        assert (await introspect_subject_token(api_env.seed, prod_tok, surface=None)).active is True
        assert (await introspect_subject_token(api_env.seed, sa_tok, surface=None)).active is False


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_auth_018_concurrent_cross_policy_replay_and_rls_isolation(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    fake_idp: FakeIdP,
    db_session: AsyncSession,
) -> None:
    """Concurrent cross-policy race yields 1 success; kanban_app FORCE RLS enforces global JTI."""
    admin_a = await make_user("s18_conc_a", workspace_role="WORKSPACE_ADMIN")
    ws_b = await create_workspace(api_env.seed, name="SEC018 Conc Tenant B")
    admin_b = await create_user(api_env.seed, ws_b, handle="@s18_conc_b", display_name="Conc B")
    await add_role_binding(
        api_env.seed, ws_b, admin_b, role="WORKSPACE_ADMIN", scope_type="workspace"
    )
    await rebuild_era(api_env.seed, ws_b)
    await api_env.seed.commit()

    pol_a = await _seed_workload_policy(
        api_env.seed,
        workspace_id=admin_a.workspace_id,
        creator_id=admin_a.id,
        name="Conc Policy A",
    )
    pol_b = await _seed_workload_policy(
        api_env.seed,
        workspace_id=ws_b,
        creator_id=admin_b,
        name="Conc Policy B",
    )

    now = int(time.time())
    race_tok = fake_idp.create_id_token(
        subject="repo:org/repo:ref:main",
        issuer="https://token.actions.githubusercontent.com",
        audience="https://kanban.example.com",
        iat=now,
        exp=now + 300,
        custom_claims={"jti": f"race-jti-{uuid.uuid4()}"},
    )
    mock_doc = AsyncMock()
    mock_doc.jwks_uri = "https://token.actions.githubusercontent.com/.well-known/jwks.json"
    keyset = KeySet.import_key_set({"keys": [fake_idp.jwk_public_dict]})

    with (
        patch("kanban.auth.oidc.workload.fetch_discovery", return_value=mock_doc),
        patch.object(JwksCache, "get_keyset", return_value=keyset),
    ):
        resp_a, resp_b = await asyncio.gather(
            api_env.client.post(
                "/oauth/token",
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token": race_tok,
                    "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                    "policy_id": str(pol_a.id),
                },
            ),
            api_env.client.post(
                "/oauth/token",
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                    "subject_token": race_tok,
                    "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                    "policy_id": str(pol_b.id),
                },
            ),
        )

    statuses = sorted([resp_a.status_code, resp_b.status_code])
    assert statuses == [200, 401], (resp_a.text, resp_b.text)
    loser = resp_a if resp_a.status_code == 401 else resp_b
    assert loser.json()["error"] == "WORKLOAD_TOKEN_REPLAYED"

    # SAVEPOINT-isolated kanban_app FORCE RLS check for record_workload_jti_replay
    rls_ws_a = await create_workspace(db_session, name="RLS A")
    rls_ws_b = await create_workspace(db_session, name="RLS B")
    rls_pol_a = WorkloadIdentityPolicy(
        id=uuid.uuid4(),
        workspace_id=rls_ws_a,
        name="RLS Pol A",
        issuer="https://rls.idp.example",
        client_id="cid",
        subject_pattern="*",
        surface="agent",
        is_enabled=True,
    )
    rls_pol_b = WorkloadIdentityPolicy(
        id=uuid.uuid4(),
        workspace_id=rls_ws_b,
        name="RLS Pol B",
        issuer="https://rls.idp.example/",
        client_id="cid",
        subject_pattern="*",
        surface="agent",
        is_enabled=True,
    )
    db_session.add_all([rls_pol_a, rls_pol_b])
    await db_session.flush()

    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    await db_session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": str(rls_ws_a)},
    )
    exp_dt = datetime.now(UTC) + timedelta(minutes=5)
    first_id = await db_session.scalar(
        text("SELECT record_workload_jti_replay(:ws, :pid, :jti, :exp)"),
        {"ws": rls_ws_a, "pid": rls_pol_a.id, "jti": "rls-global-jti", "exp": exp_dt},
    )
    assert isinstance(first_id, uuid.UUID)

    await db_session.execute(
        text("SELECT set_config('app.workspace_id', :ws, true)"),
        {"ws": str(rls_ws_b)},
    )
    second_id = await db_session.scalar(
        text("SELECT record_workload_jti_replay(:ws, :pid, :jti, :exp)"),
        {"ws": rls_ws_b, "pid": rls_pol_b.id, "jti": "rls-global-jti", "exp": exp_dt},
    )
    assert second_id is None
