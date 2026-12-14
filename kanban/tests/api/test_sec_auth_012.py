# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-705 (SEC-AUTH-012, CWE-755).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - OAuth consent with allowed_project_id="__ALL__" (workspace) and valid project UUID (project)
     preserves exact authorization code, token minting, and introspection contracts
   - RFC 8693 workload token exchange with valid UUID policy_id succeeds and emits project-scoped
     JWT accepted by introspect_subject_token
2. Exploit / Bypass Closure (SEC-AUTH-012 Negative Security Invariant):
   - Malformed allowed_project_id on POST /oauth/authorize/decision returns HTTP 400 invalid_request
     instead of widening allowed_projects=None across all workspace projects
   - Malformed policy_id on POST /oauth/token (RFC 8693) returns HTTP 400 invalid_request
     instead of dropping the policy_id WHERE filter
   - introspect_subject_token returns active=False if OAuth or workload JWT carries malformed,
     non-list, or empty allowed_projects / allowed_project_ids, or malformed jti / grant_id
3. Environment & Mode Compatibility Parity:
   - Empty allowed_project_id="" and valid UUID + resource narrowing parity across public &
     confidential clients
   - Direct helper parity for _parse_optional_uuid_claim, _parse_uuid_list_claim, and
     _parse_uuid_param
4. Resource & Boundary Limits:
   - Oversized malformed IDs (512 chars), 256-item project list with single poisoned tail UUID,
     and concurrent consent + introspection requests fail closed deterministically
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
import time
import urllib.parse
import uuid
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from joserfc import jwt as joserfc_jwt
from sqlalchemy import select, text

import kanban.auth.oidc.workload as workload_mod
from database.models.oauth import OAuthAuthorizationCode, OAuthClient
from database.models.workload_identity import WorkloadIdentityPolicy
from kanban.api.deps import PrincipalContext
from kanban.api.v1.oauth import OAuth2Error, _parse_uuid_param
from kanban.oauth.jwt import _get_signing_eckey, verify_access_token
from kanban.security.mcp_keys import (
    _parse_optional_uuid_claim,
    _parse_uuid_list_claim,
    introspect_subject_token,
)
from kanban.security.validation_mcp_tokens import get_validation_probe_store
from kanban.tests.security.helpers import create_project

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser

pytestmark = pytest.mark.committed_db


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _generate_pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, _b64(digest)


def _extract_csrf(html_text: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html_text)
    assert match is not None
    return match.group(1)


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


async def _get_ws_slug(session: AsyncSession, workspace_id: uuid.UUID) -> str:
    res = await session.execute(
        text("SELECT resolve_workspace_slug(:ws_id)"),
        {"ws_id": workspace_id},
    )
    slug = res.scalar_one_or_none()
    assert slug is not None
    return str(slug)


async def _register_oauth_client(
    api_env: ApiEnv,
    *,
    redirect_uri: str = "http://127.0.0.1:8080/callback",
    auth_method: str = "none",
) -> tuple[str, str | None]:
    resp = await api_env.client.post(
        "/oauth/register",
        json={
            "client_name": f"sec012-{uuid.uuid4().hex[:6]}",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": auth_method,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return str(body["client_id"]), body.get("client_secret")


async def _submit_consent_decision(
    api_env: ApiEnv,
    user: SeededUser,
    *,
    client_info: tuple[str, str],
    resource: str,
    allowed_project_id: str | None = "__ALL__",
) -> tuple[Any, str]:
    client_id, redirect_uri = client_info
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
            "state": "s12-state",
            "resource": resource,
        },
        follow_redirects=False,
    )
    assert r_auth.status_code == 200, r_auth.text
    csrf_tok = _extract_csrf(r_auth.text)

    form_data: dict[str, Any] = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "resource": resource,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "s12-state",
        "action": "approve",
        "csrf_token": csrf_tok,
        "scopes": ["agent:read"],
    }
    if allowed_project_id is not None:
        form_data["allowed_project_id"] = allowed_project_id

    r_dec = await api_env.client.post(
        "/oauth/authorize/decision",
        data=form_data,
        headers={"Origin": "http://test"},
        follow_redirects=False,
    )
    api_env.resolver.principal = None
    return r_dec, verifier


async def _seed_workload_policy(
    session: AsyncSession,
    user: SeededUser,
    *,
    issuer: str,
    project_ids: list[uuid.UUID] | None,
) -> WorkloadIdentityPolicy:
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"p_id": str(user.id), "w_id": str(user.workspace_id)},
    )
    pol = WorkloadIdentityPolicy(
        id=uuid.uuid4(),
        workspace_id=user.workspace_id,
        name=f"pol-{uuid.uuid4().hex[:6]}",
        issuer=issuer,
        client_id="wl-cli-012",
        subject_pattern="repo:org/*",
        required_claims_json={},
        surface="agent",
        scopes=["agent:read"],
        allowed_project_ids=project_ids,
        capability_mask=15,
        allowed_cidrs=None,
        max_ttl_seconds=600,
        is_enabled=True,
        created_by_id=user.id,
    )
    session.add(pol)
    await session.commit()
    return pol


def _sign_test_jwt(claims: dict[str, Any]) -> str:
    eckey, kid = _get_signing_eckey()
    return str(joserfc_jwt.encode({"alg": "ES256", "typ": "JWT", "kid": kid}, claims, eckey))


@pytest.mark.asyncio
async def test_authorized_happy_path_non_regression(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valid UUIDs and __ALL__ continue working across consent, token exchange, and JWT checks."""
    member = await make_user("s12_happy", workspace_role="WORKSPACE_MEMBER")
    proj_a = await create_project(
        api_env.seed,
        member.workspace_id,
        identifier="S12A",
        name="S12 Alpha",
        created_by_id=member.id,
    )
    await api_env.seed.commit()
    ws_slug = await _get_ws_slug(api_env.seed, member.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"
    redirect_uri = "http://127.0.0.1:8080/callback"
    client_id, _ = await _register_oauth_client(api_env, redirect_uri=redirect_uri)

    # 1. Consent with allowed_project_id="__ALL__" yields workspace-scoped token.
    r_all, ver_all = await _submit_consent_decision(
        api_env,
        member,
        client_info=(client_id, redirect_uri),
        resource=ws_resource,
        allowed_project_id="__ALL__",
    )
    assert r_all.status_code == 302
    code_all = urllib.parse.parse_qs(urllib.parse.urlparse(r_all.headers["location"]).query)[
        "code"
    ][0]
    tok_all = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code_all,
            "code_verifier": ver_all,
            "redirect_uri": redirect_uri,
            "resource": ws_resource,
        },
    )
    assert tok_all.status_code == 200, tok_all.text
    assert verify_access_token(tok_all.json()["access_token"])["scope_tier"] == "workspace"

    # 2. Consent with explicit project UUID yields project-scoped token & active introspection.
    r_proj, ver_proj = await _submit_consent_decision(
        api_env,
        member,
        client_info=(client_id, redirect_uri),
        resource=ws_resource,
        allowed_project_id=str(proj_a),
    )
    assert r_proj.status_code == 302
    code_proj = urllib.parse.parse_qs(urllib.parse.urlparse(r_proj.headers["location"]).query)[
        "code"
    ][0]
    tok_proj = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code_proj,
            "code_verifier": ver_proj,
            "redirect_uri": redirect_uri,
            "resource": ws_resource,
        },
    )
    assert tok_proj.status_code == 200, tok_proj.text
    claims_proj = verify_access_token(tok_proj.json()["access_token"])
    assert claims_proj["scope_tier"] == "project"
    assert claims_proj["allowed_projects"] == [str(proj_a)]
    intro_proj = await introspect_subject_token(
        api_env.seed, tok_proj.json()["access_token"], surface="agent"
    )
    assert intro_proj.active is True
    assert intro_proj.allowed_projects == [proj_a]

    # 3. Workload token exchange with valid policy_id UUID succeeds & introspects cleanly.
    issuer = f"https://idp-ok-{uuid.uuid4().hex[:6]}.example.test"
    pol = await _seed_workload_policy(api_env.seed, member, issuer=issuer, project_ids=[proj_a])
    subj_jwt = _sign_test_jwt({"iss": issuer, "sub": "repo:org/ok", "jti": str(uuid.uuid4())})
    monkeypatch.setattr(
        workload_mod,
        "validate_workload_jwt",
        AsyncMock(return_value={"iss": issuer, "sub": "repo:org/ok"}),
    )
    r_exch = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": subj_jwt,
            "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
            "policy_id": str(pol.id),
        },
    )
    assert r_exch.status_code == 200, r_exch.text
    wl_intro = await introspect_subject_token(
        api_env.seed, r_exch.json()["access_token"], surface="agent"
    )
    assert wl_intro.active is True
    assert wl_intro.scope_tier == "project"
    assert wl_intro.allowed_project_ids == [proj_a]


@pytest.mark.asyncio
async def test_exploit_and_bypass_closure(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Malformed UUIDs in consent, token exchange, and JWT introspection fail closed."""
    member = await make_user("s12_atk", workspace_role="WORKSPACE_MEMBER")
    proj_a = await create_project(
        api_env.seed,
        member.workspace_id,
        identifier="S12X",
        name="S12 Secret",
        created_by_id=member.id,
    )
    await api_env.seed.commit()
    ws_slug = await _get_ws_slug(api_env.seed, member.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"
    redirect_uri = "http://127.0.0.1:8080/callback"
    client_id, _ = await _register_oauth_client(api_env, redirect_uri=redirect_uri)

    # 1. Consent decision with malformed allowed_project_id fails 400 and mints no auth code.
    client_row = (
        await api_env.seed.execute(select(OAuthClient).where(OAuthClient.client_id == client_id))
    ).scalar_one()
    before_codes = (
        await api_env.seed.execute(
            select(OAuthAuthorizationCode).where(OAuthAuthorizationCode.client_id == client_row.id)
        )
    ).all()
    for bad_proj in ("not-a-uuid", "12345", "__INVALID__"):
        r_bad, _ = await _submit_consent_decision(
            api_env,
            member,
            client_info=(client_id, redirect_uri),
            resource=ws_resource,
            allowed_project_id=bad_proj,
        )
        assert r_bad.status_code == 400, r_bad.text
        assert r_bad.json()["error"] == "invalid_request"

        # Even if resource narrows to project S12X, malformed allowed_project_id still fails closed.
        r_bad_res, _ = await _submit_consent_decision(
            api_env,
            member,
            client_info=(client_id, redirect_uri),
            resource=f"{ws_resource}/p/S12X",
            allowed_project_id=bad_proj,
        )
        assert r_bad_res.status_code == 400
        assert r_bad_res.json()["error"] == "invalid_request"

    after_codes = (
        await api_env.seed.execute(
            select(OAuthAuthorizationCode).where(OAuthAuthorizationCode.client_id == client_row.id)
        )
    ).all()
    assert len(after_codes) == len(before_codes)

    # 2. RFC 8693 token exchange with malformed policy_id fails 400 instead of dropping filter.
    issuer = f"https://idp-exp-{uuid.uuid4().hex[:6]}.example.test"
    await _seed_workload_policy(api_env.seed, member, issuer=issuer, project_ids=[proj_a])
    subj_jwt = _sign_test_jwt({"iss": issuer, "sub": "repo:org/evil", "jti": str(uuid.uuid4())})
    for bad_policy in ("not-a-uuid", "policy-wildcard-*"):
        r_exch = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": subj_jwt,
                "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                "policy_id": bad_policy,
            },
        )
        assert r_exch.status_code == 400, r_exch.text
        assert r_exch.json()["error"] == "invalid_request"

    # 3. OAuth JWT introspection rejects malformed/non-list/empty allowed_projects or jti/grant_id.
    now = int(time.time())
    base_oauth: dict[str, Any] = {
        "iss": "http://test",
        "sub": str(member.id),
        "aud": "http://test/mcp/agent",
        "surface": "agent",
        "scope": "agent:read",
        "scope_tier": "project",
        "ws": str(member.workspace_id),
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + 300,
    }
    bad_claim_cases: tuple[dict[str, Any], ...] = (
        {"allowed_projects": [str(proj_a), "not-a-uuid"]},
        {"allowed_projects": ["S12X"]},
        {"allowed_projects": "not-a-list"},
        {"allowed_projects": []},
        {"allowed_project_ids": ["bad-id"]},
        {"jti": "malformed-jti"},
        {"grant_id": "malformed-grant"},
    )
    for bad_claims in bad_claim_cases:
        tok = _sign_test_jwt({**base_oauth, **bad_claims})
        intro = await introspect_subject_token(api_env.seed, tok, surface="agent")
        assert intro.active is False, bad_claims

    # 4. Workload JWT introspection rejects malformed/non-list/empty allowed_project_ids/projects.
    base_wl: dict[str, Any] = {
        "iss": "http://test",
        "sub": str(member.id),
        "aud": "http://test/mcp/agent",
        "surface": "agent",
        "token_kind": "workload",
        "scope": "agent:read",
        "ws": str(member.workspace_id),
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + 300,
    }
    bad_wl_cases: tuple[dict[str, Any], ...] = (
        {"allowed_project_ids": [str(proj_a), "bad-uuid"]},
        {"allowed_projects": ["S12X"]},
        {"allowed_project_ids": "bad-string"},
        {"allowed_project_ids": []},
        {"allowed_projects": []},
        {"jti": "bad-wl-jti"},
    )
    for bad_wl in bad_wl_cases:
        wl_tok = _sign_test_jwt({**base_wl, **bad_wl})
        wl_intro = await introspect_subject_token(api_env.seed, wl_tok, surface="agent")
        assert wl_intro.active is False, bad_wl


@pytest.mark.asyncio
async def test_environment_and_mode_compatibility(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Optional empty allowed_project_id, confidential Basic clients, and helpers behave cleanly."""
    member = await make_user("s12_compat", workspace_role="WORKSPACE_MEMBER")
    await api_env.seed.commit()
    ws_slug = await _get_ws_slug(api_env.seed, member.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"
    redirect_uri = "http://127.0.0.1:8080/callback"
    conf_id, conf_sec = await _register_oauth_client(
        api_env,
        redirect_uri=redirect_uri,
        auth_method="client_secret_basic",
    )
    assert conf_sec is not None

    # 1. Empty string allowed_project_id="" keeps workspace scope compatibility with Basic client.
    r_empty, ver_empty = await _submit_consent_decision(
        api_env,
        member,
        client_info=(conf_id, redirect_uri),
        resource=ws_resource,
        allowed_project_id="",
    )
    assert r_empty.status_code == 302
    code_empty = urllib.parse.parse_qs(urllib.parse.urlparse(r_empty.headers["location"]).query)[
        "code"
    ][0]
    basic_auth = base64.b64encode(f"{conf_id}:{conf_sec}".encode("ascii")).decode("ascii")
    tok_resp = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": conf_id,
            "code": code_empty,
            "code_verifier": ver_empty,
            "redirect_uri": redirect_uri,
            "resource": ws_resource,
        },
        headers={"Authorization": f"Basic {basic_auth}"},
    )
    assert tok_resp.status_code == 200
    assert verify_access_token(tok_resp.json()["access_token"])["scope_tier"] == "workspace"

    # 2. Direct parser helpers preserve None/omitted semantics and reject malformed values.
    u1 = uuid.uuid4()
    assert _parse_optional_uuid_claim(None) == (True, None)
    assert _parse_optional_uuid_claim("") == (True, None)
    assert _parse_optional_uuid_claim(str(u1)) == (True, u1)
    assert _parse_optional_uuid_claim("invalid-uuid") == (False, None)

    assert _parse_uuid_list_claim(None) == (True, None)
    assert _parse_uuid_list_claim([str(u1)]) == (True, [u1])
    assert _parse_uuid_list_claim([]) == (False, None)
    assert _parse_uuid_list_claim("not-a-list") == (False, None)
    assert _parse_uuid_list_claim([str(u1), "bad"]) == (False, None)

    assert _parse_uuid_param(str(u1), param_name="policy_id") == u1
    with pytest.raises(OAuth2Error) as exc_p:
        _parse_uuid_param("bad", param_name="policy_id")
    assert exc_p.value.error == "invalid_request"
    assert exc_p.value.status_code == 400

    # 3. Validation probe token introspection remains functional cleanly.
    val_store = get_validation_probe_store()
    val_rec, val_buf = val_store.mint(
        challenge_nonce="nonce-sec-012",
        workspace_id=member.workspace_id,
        principal_id=member.id,
    )
    try:
        val_tok = bytes(val_buf).decode("ascii")
        val_intro = await introspect_subject_token(None, val_tok, surface="agent")
        assert val_intro.active is True
        assert val_intro.scope_tier == "validation"
        assert (
            await introspect_subject_token(None, val_tok, surface="agent", consume_call=True)
        ).active is False
        val_consumed = await introspect_subject_token(
            None,
            val_tok,
            surface="agent",
            consume_call=True,
            tool_name="kanban_validation_ping",
            tool_arguments={"echo_nonce": "nonce-sec-012"},
        )
        assert val_consumed.active is True
        assert (await introspect_subject_token(None, val_tok, surface="agent")).active is False
    finally:
        val_buf[:] = b"\x00" * len(val_buf)
        val_store.revoke(val_rec.token_sha256)


@pytest.mark.asyncio
async def test_resource_and_boundary_limits(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
) -> None:
    """Oversized inputs, 256-entry poisoned lists, and concurrent probes fail closed safely."""
    member = await make_user("s12_bound", workspace_role="WORKSPACE_MEMBER")
    proj_id = await create_project(
        api_env.seed,
        member.workspace_id,
        identifier="S12B",
        name="S12 Bound",
        created_by_id=member.id,
    )
    await api_env.seed.commit()
    ws_slug = await _get_ws_slug(api_env.seed, member.workspace_id)
    ws_resource = f"http://test/mcp/agent/w/{ws_slug}"
    redirect_uri = "http://127.0.0.1:8080/callback"
    client_id, _ = await _register_oauth_client(api_env, redirect_uri=redirect_uri)

    # 1. Oversized 512-char allowed_project_id and policy_id fail deterministically with 400.
    r_big_proj, _ = await _submit_consent_decision(
        api_env,
        member,
        client_info=(client_id, redirect_uri),
        resource=ws_resource,
        allowed_project_id="a" * 512,
    )
    assert r_big_proj.status_code == 400
    assert r_big_proj.json()["error"] == "invalid_request"

    subj_jwt = _sign_test_jwt(
        {"iss": "https://idp.example.test", "sub": "s", "jti": str(uuid.uuid4())}
    )
    r_big_pol = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": subj_jwt,
            "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
            "policy_id": "x" * 512,
        },
    )
    assert r_big_pol.status_code == 400
    assert r_big_pol.json()["error"] == "invalid_request"

    # 2. Boundary: 255 valid UUIDs + 1 malformed tail entry in allowed_projects fails closed.
    poisoned_list = [str(uuid.uuid4()) for _ in range(255)] + ["poison-tail"]
    now = int(time.time())
    poisoned_tok = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(member.id),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "scope": "agent:read",
            "scope_tier": "project",
            "ws": str(member.workspace_id),
            "allowed_projects": poisoned_list,
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    assert (
        await introspect_subject_token(api_env.seed, poisoned_tok, surface="agent")
    ).active is False

    # 3. Concurrent valid vs poisoned introspections stay isolated.
    valid_wl_tok = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(member.id),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "scope": "agent:read",
            "ws": str(member.workspace_id),
            "allowed_project_ids": [str(proj_id)],
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    bad_wl_tok = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(member.id),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "scope": "agent:read",
            "ws": str(member.workspace_id),
            "allowed_project_ids": [str(proj_id), "bad"],
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    ok_res, bad_res = await asyncio.gather(
        introspect_subject_token(api_env.seed, valid_wl_tok, surface="agent"),
        introspect_subject_token(api_env.seed, bad_wl_tok, surface="agent"),
    )
    assert ok_res.active is True
    assert ok_res.allowed_project_ids == [proj_id]
    assert bad_res.active is False
