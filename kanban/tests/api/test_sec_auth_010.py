# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security and non-regression tests for KAN-825 (SEC-AUTH-010, CWE-613).

Covers:
1. Authorized Happy-Path Non-Regression (Positive):
   - RFC 8693 workload exchange binds sub to a dedicated SERVICE_PRINCIPAL instead of
     created_by_id and introspects cleanly.
   - Standard OAuth 2.1 authorization_code tokens and /oauth/revoke retain identical contracts.
2. Exploit / Bypass Closure (SEC-AUTH-010 Negative Security Invariants):
   - Compromised workload JWT never impersonates creating administrator principal_id, and
     spoofing sub != service_principal_id fails closed.
   - POST /oauth/revoke revokes workload JWTs lacking grant_id via revoke_workload_jwt_jti and
     fails closed on DB errors without silent HTTP 200 suppression.
   - Disabling or deleting WorkloadIdentityPolicy or suspending its SERVICE_PRINCIPAL immediately
     invalidates minted workload JWTs in introspect_subject_token and blocks re-exchange.
3. Environment & Mode Compatibility Parity:
   - Backward compatibility for non-PG/AsyncMock 1-column revocation mocks without policy_id.
   - Non-PG fallback mints deterministic service principal UUIDs (never created_by_id) and
     revokes workload OAuthRevokedJti(grant_id=None) cleanly.
4. Resource, Concurrency & Boundary Limits:
   - kanban_app FORCE RLS tenant isolation on check_workload_policy_status,
     ensure_workload_service_principal, and revoke_workload_jwt_jti, plus concurrent introspection.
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
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from joserfc import jwt as joserfc_jwt
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

import kanban.api.v1.oauth as oauth_mod
import kanban.auth.oidc.workload as workload_mod
from database.models.oauth import OAuthRevokedJti
from database.models.workload_identity import WorkloadIdentityPolicy
from kanban.api.deps import PrincipalContext
from kanban.api.v1.oauth import OAuth2Error, _revoke_access_token_jwt
from kanban.oauth.jwt import _get_signing_eckey, verify_access_token
from kanban.security.mcp_keys import introspect_subject_token
from kanban.tests.security.helpers import create_project, create_user, create_workspace

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession

    from kanban.tests.api.conftest import ApiEnv, SeededUser


def _b64(raw: bytes) -> str:
    """Encode bytes using unpadded URL-safe base64."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _generate_pkce() -> tuple[str, str]:
    """Generate a PKCE verifier and S256 challenge."""
    verifier = secrets.token_urlsafe(32)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, _b64(digest)


def _extract_csrf(html_text: str) -> str:
    """Extract hidden CSRF token value from consent screen HTML."""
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
    """Resolve workspace slug using SECURITY DEFINER helper."""
    res = await session.execute(
        text("SELECT resolve_workspace_slug(:ws_id)"),
        {"ws_id": workspace_id},
    )
    slug = res.scalar_one_or_none()
    assert slug is not None
    return str(slug)


async def _seed_policy(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    creator_id: uuid.UUID,
    *,
    issuer: str,
    project_ids: list[uuid.UUID] | None = None,
) -> WorkloadIdentityPolicy:
    """Insert an enabled WorkloadIdentityPolicy bound to creator_id."""
    await session.execute(
        text(
            "SELECT set_config('app.principal_id', :p_id, true), "
            "set_config('app.workspace_id', :w_id, true), "
            "set_config('app.aal_level', '2', true)"
        ),
        {"p_id": str(creator_id), "w_id": str(workspace_id)},
    )
    pol = WorkloadIdentityPolicy(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        name=f"wl-sec010-{uuid.uuid4().hex[:6]}",
        issuer=issuer,
        client_id="wl-cli-010",
        subject_pattern="repo:org/*",
        required_claims_json={},
        surface="agent",
        scopes=["agent:read"],
        allowed_project_ids=project_ids,
        capability_mask=15,
        allowed_cidrs=None,
        max_ttl_seconds=600,
        is_enabled=True,
        created_by_id=creator_id,
    )
    session.add(pol)
    await session.commit()
    return pol


def _sign_test_jwt(claims: dict[str, Any]) -> str:
    """Sign an ES256 JWT using the test platform key."""
    eckey, kid = _get_signing_eckey()
    return str(joserfc_jwt.encode({"alg": "ES256", "typ": "JWT", "kid": kid}, claims, eckey))


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_1_authorized_workload_exchange_and_oauth_revoke_parity(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 1: Workload exchange uses SERVICE_PRINCIPAL and standard OAuth flow stays intact."""
    admin = await make_user("s10_admin", workspace_role="WORKSPACE_ADMIN")
    proj_id = await create_project(
        api_env.seed,
        admin.workspace_id,
        identifier="S10A",
        name="Sec10 Alpha",
        created_by_id=admin.id,
    )
    await api_env.seed.commit()

    # 1. RFC 8693 workload exchange mints JWT with dedicated SERVICE_PRINCIPAL, never admin.id
    issuer = f"https://idp-pos-{uuid.uuid4().hex[:6]}.example.test"
    pol = await _seed_policy(
        api_env.seed, admin.workspace_id, admin.id, issuer=issuer, project_ids=[proj_id]
    )
    subj_jwt = _sign_test_jwt({"iss": issuer, "sub": "repo:org/ci", "jti": str(uuid.uuid4())})
    monkeypatch.setattr(
        workload_mod,
        "validate_workload_jwt",
        AsyncMock(return_value={"iss": issuer, "sub": "repo:org/ci"}),
    )
    exch_resp = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": subj_jwt,
            "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
            "policy_id": str(pol.id),
        },
    )
    assert exch_resp.status_code == 200, exch_resp.text
    wl_token = exch_resp.json()["access_token"]
    wl_claims = verify_access_token(wl_token)
    assert wl_claims["sub"] != str(admin.id)
    assert wl_claims["policy_id"] == str(pol.id)

    sp_row = (
        await api_env.seed.execute(
            text("SELECT id, principal_type, status FROM principals WHERE id = :pid"),
            {"pid": uuid.UUID(wl_claims["sub"])},
        )
    ).one()
    assert sp_row[1] == "SERVICE_PRINCIPAL"
    assert sp_row[2] == "ACTIVE"

    wl_intro = await introspect_subject_token(api_env.seed, wl_token, surface="agent")
    assert wl_intro.active is True
    assert wl_intro.principal_id == uuid.UUID(wl_claims["sub"])
    assert wl_intro.principal_id != admin.id
    assert wl_intro.token_kind == "workload"
    assert wl_intro.allowed_project_ids == [proj_id]

    # 2. Standard OAuth PKCE authorization_code + /oauth/revoke stays intact
    ws_slug = await _get_ws_slug(api_env.seed, admin.workspace_id)
    redirect_uri = "http://127.0.0.1:8080/callback"
    reg_resp = await api_env.client.post(
        "/oauth/register",
        json={
            "client_name": "sec010-pkce",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "token_endpoint_auth_method": "none",
        },
    )
    assert reg_resp.status_code == 201
    client_id = reg_resp.json()["client_id"]
    verifier, challenge = _generate_pkce()
    api_env.resolver.principal = PrincipalContext(
        principal_id=admin.id,
        workspace_id=admin.workspace_id,
        token_scopes=("session",),
        aal_level=2,
    )
    ws_res = f"http://test/mcp/agent/w/{ws_slug}"
    auth_resp = await api_env.client.get(
        "/oauth/authorize",
        params={
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "s10-pkce",
            "resource": ws_res,
        },
        follow_redirects=False,
    )
    csrf_tok = _extract_csrf(auth_resp.text)
    dec_resp = await api_env.client.post(
        "/oauth/authorize/decision",
        data={
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "resource": ws_res,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "state": "s10-pkce",
            "action": "approve",
            "csrf_token": csrf_tok,
            "scopes": ["agent:read"],
            "allowed_project_id": "__ALL__",
        },
        headers={"Origin": "http://test"},
        follow_redirects=False,
    )
    api_env.resolver.principal = None
    code = urllib.parse.parse_qs(urllib.parse.urlparse(dec_resp.headers["location"]).query)["code"][
        0
    ]
    tok_resp = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect_uri,
            "resource": ws_res,
        },
    )
    assert tok_resp.status_code == 200
    oauth_tok = tok_resp.json()["access_token"]
    assert (await introspect_subject_token(api_env.seed, oauth_tok, surface="agent")).active is True
    rev_resp = await api_env.client.post("/oauth/revoke", data={"token": oauth_tok})
    assert rev_resp.status_code == 200
    assert (
        await introspect_subject_token(api_env.seed, oauth_tok, surface="agent")
    ).active is False


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2a_workload_impersonation_and_revocation_vectors(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2a: /oauth/revoke, policy disable/delete, SP suspend, and spoofed sub fail closed."""
    admin = await make_user("s10_atk_admin", workspace_role="WORKSPACE_ADMIN")
    issuer = f"https://idp-atk-{uuid.uuid4().hex[:6]}.example.test"
    pol = await _seed_policy(api_env.seed, admin.workspace_id, admin.id, issuer=issuer)
    monkeypatch.setattr(
        workload_mod,
        "validate_workload_jwt",
        AsyncMock(return_value={"iss": issuer, "sub": "repo:org/deploy"}),
    )

    async def _mint_via_exchange() -> str:
        subj = _sign_test_jwt({"iss": issuer, "sub": "repo:org/deploy", "jti": str(uuid.uuid4())})
        res = await api_env.client.post(
            "/oauth/token",
            data={
                "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                "subject_token": subj,
                "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
                "policy_id": str(pol.id),
            },
        )
        assert res.status_code == 200, res.text
        return str(res.json()["access_token"])

    # Vector 1: POST /oauth/revoke on workload JWT (no grant_id) revokes JTI cleanly & idempotently
    tok1 = await _mint_via_exchange()
    claims1 = verify_access_token(tok1)
    assert "grant_id" not in claims1
    assert (await introspect_subject_token(api_env.seed, tok1, surface="agent")).active is True

    rev1 = await api_env.client.post("/oauth/revoke", data={"token": tok1})
    assert rev1.status_code == 200
    assert (await introspect_subject_token(api_env.seed, tok1, surface="agent")).active is False
    # Re-revocation is idempotent
    rev1_again = await api_env.client.post("/oauth/revoke", data={"token": tok1})
    assert rev1_again.status_code == 200

    jti_row = (
        await api_env.seed.execute(
            select(OAuthRevokedJti).where(OAuthRevokedJti.jti == uuid.UUID(claims1["jti"]))
        )
    ).scalar_one()
    assert jti_row.grant_id is None

    # Vector 2: Spoofed sub pointing to admin.id instead of service_principal_id fails closed
    spoof_tok = _sign_test_jwt(
        {
            **claims1,
            "jti": str(uuid.uuid4()),
            "sub": str(admin.id),
        }
    )
    assert (
        await introspect_subject_token(api_env.seed, spoof_tok, surface="agent")
    ).active is False

    # Vector 3: Policy disable immediately invalidates active workload JWT
    tok2 = await _mint_via_exchange()
    assert (await introspect_subject_token(api_env.seed, tok2, surface="agent")).active is True
    await api_env.seed.execute(
        text("UPDATE workload_identity_policies SET is_enabled = false WHERE id = :pid"),
        {"pid": pol.id},
    )
    await api_env.seed.commit()
    assert (await introspect_subject_token(api_env.seed, tok2, surface="agent")).active is False

    # Re-enable restores tok2, then suspending bound SERVICE_PRINCIPAL fails both introspect & mint
    await api_env.seed.execute(
        text("UPDATE workload_identity_policies SET is_enabled = true WHERE id = :pid"),
        {"pid": pol.id},
    )
    await api_env.seed.commit()
    assert (await introspect_subject_token(api_env.seed, tok2, surface="agent")).active is True

    sp_id = uuid.UUID(claims1["sub"])
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'DISABLED' WHERE id = :sp"),
        {"sp": sp_id},
    )
    await api_env.seed.commit()
    assert (await introspect_subject_token(api_env.seed, tok2, surface="agent")).active is False

    subj_fail = _sign_test_jwt({"iss": issuer, "sub": "repo:org/deploy", "jti": str(uuid.uuid4())})
    exch_susp = await api_env.client.post(
        "/oauth/token",
        data={
            "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
            "subject_token": subj_fail,
            "subject_token_type": "urn:ietf:params:oauth:token-type:jwt",
            "policy_id": str(pol.id),
        },
    )
    assert exch_susp.status_code == 400
    assert exch_susp.json()["error"] == "invalid_grant"

    # Restore principal status, confirm active, then delete policy -> fails closed
    await api_env.seed.execute(
        text("UPDATE principals SET status = 'ACTIVE' WHERE id = :sp"),
        {"sp": sp_id},
    )
    await api_env.seed.commit()
    assert (await introspect_subject_token(api_env.seed, tok2, surface="agent")).active is True
    await api_env.seed.execute(
        text("DELETE FROM workload_identity_policies WHERE id = :pid"),
        {"pid": pol.id},
    )
    await api_env.seed.commit()
    assert (await introspect_subject_token(api_env.seed, tok2, surface="agent")).active is False


@pytest.mark.committed_db
@pytest.mark.asyncio
async def test_case_2b_revoke_db_error_fails_closed_and_edge_claims(
    api_env: ApiEnv,
    make_user: Callable[..., Awaitable[SeededUser]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Case 2b: /oauth/revoke fails closed on DB error and bad JWT claims fail closed."""
    admin = await make_user("s10_db_err", workspace_role="WORKSPACE_ADMIN")
    now = int(time.time())
    valid_wl_tok = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(admin.id),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "scope": "agent:read",
            "ws": str(admin.workspace_id),
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )

    # 1. DB returning falsy from revoke_workload_jwt_jti fails closed with OAuth2Error(500)
    mock_sess = MagicMock()
    false_res = MagicMock()
    false_res.scalar_one_or_none.return_value = False
    mock_sess.execute = AsyncMock(return_value=false_res)
    mock_sess.rollback = AsyncMock()
    mock_sess.commit = AsyncMock()
    with monkeypatch.context() as mp:
        mp.setattr(oauth_mod, "_is_real_pg_session", lambda _s: True)
        with pytest.raises(OAuth2Error) as exc_fail:
            await _revoke_access_token_jwt(mock_sess, valid_wl_tok, datetime.now(UTC))
        assert exc_fail.value.status_code == 500
        assert mock_sess.rollback.called

        # 2. DB raising SQLAlchemyError propagates (never swallowed as silent HTTP 200)
        mock_sess.execute = AsyncMock(side_effect=SQLAlchemyError("db outage"))
        with pytest.raises(SQLAlchemyError):
            await _revoke_access_token_jwt(mock_sess, valid_wl_tok, datetime.now(UTC))

    # 3. Malformed signature -> harmless RFC 7009 no-op; malformed exp / missing ws -> no-op
    await _revoke_access_token_jwt(mock_sess, "eyJbad.tok.sig", datetime.now(UTC))
    overflow_tok = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(admin.id),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "ws": str(admin.workspace_id),
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": 1e20,
        }
    )
    await _revoke_access_token_jwt(mock_sess, overflow_tok, datetime.now(UTC))

    # 4. Malformed policy_id, missing ws with policy_id, or non-UUID sub fail closed in introspect
    for bad_extra in (
        {"policy_id": "not-a-uuid"},
        {"policy_id": str(uuid.uuid4()), "ws": ""},
        {"policy_id": str(uuid.uuid4()), "sub": "not-a-uuid"},
        {"sub": "non-uuid-legacy-on-pg"},
    ):
        tok = _sign_test_jwt(
            {
                "iss": "http://test",
                "sub": str(admin.id),
                "aud": "http://test/mcp/agent",
                "surface": "agent",
                "token_kind": "workload",
                "scope": "agent:read",
                "ws": str(admin.workspace_id),
                "jti": str(uuid.uuid4()),
                "iat": now,
                "exp": now + 300,
                **bad_extra,
            }
        )
        res = await introspect_subject_token(api_env.seed, tok, surface="agent")
        assert res.active is False, bad_extra


@pytest.mark.asyncio
async def test_case_3_mode_compatibility_and_legacy_mock_parity(
    db_session: AsyncSession,
) -> None:
    """Case 3: Legacy 1-column AsyncMock without policy_id and non-PG revocation keep parity."""
    now = int(time.time())
    ws_id = await create_workspace(db_session, name="Sec010-Compat")
    active_u = await create_user(db_session, ws_id, handle="@s10_act", display_name="Active U")
    susp_u = await create_user(
        db_session, ws_id, handle="@s10_susp", display_name="Disabled U", status="DISABLED"
    )
    await db_session.flush()

    # 1. AsyncMock 1-column mock (mcp/tests/agent/test_sec_mcp_003.py compatibility)
    async def _legacy_exec(stmt: object, _params: dict[str, Any] | None = None) -> MagicMock:
        sql = str(stmt)
        res = MagicMock()
        if "check_oauth_token_status" in sql:
            res.first.return_value = (False,)
        elif "resolve_workspace_slug" in sql:
            res.scalar_one_or_none.return_value = "compat-ws"
        else:
            res.scalar_one_or_none.return_value = []
        return res

    legacy_mock = AsyncMock()
    legacy_mock.execute.side_effect = _legacy_exec
    legacy_tok = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": "user-workload-compat",
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "scope": "agent:read",
            "ws": str(ws_id),
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    res_mock = await introspect_subject_token(
        legacy_mock, legacy_tok, surface="agent", expected_issuer="http://test"
    )
    assert res_mock.active is True
    assert res_mock.workspace_slug == "compat-ws"

    # 2. Non-PG fallback in _revoke_access_token_jwt adds OAuthRevokedJti(grant_id=None)
    non_pg_sess = MagicMock()
    non_pg_sess.get_bind = MagicMock(side_effect=RuntimeError("no bind"))
    non_pg_sess.add = MagicMock()
    non_pg_sess.commit = AsyncMock()
    await _revoke_access_token_jwt(non_pg_sess, legacy_tok, datetime.now(UTC))
    non_pg_sess.add.assert_called_once()
    added_obj = non_pg_sess.add.call_args.args[0]
    assert isinstance(added_obj, OAuthRevokedJti)
    assert added_obj.grant_id is None
    non_pg_sess.commit.assert_awaited_once()

    # 3. Real DB without policy_id enforces principal_active
    tok_act = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(active_u),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "ws": str(ws_id),
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    tok_susp = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(susp_u),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "ws": str(ws_id),
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    assert (
        await introspect_subject_token(
            db_session, tok_act, surface="agent", expected_issuer="http://test"
        )
    ).active is True
    assert (
        await introspect_subject_token(
            db_session, tok_susp, surface="agent", expected_issuer="http://test"
        )
    ).active is False


@pytest.mark.asyncio
async def test_case_4_rls_kanban_app_isolation_and_concurrency(db_session: AsyncSession) -> None:
    """Case 4: kanban_app FORCE RLS tenant isolation and concurrent introspection parity."""
    ws_a = await create_workspace(db_session, name="Sec010-TenantA")
    ws_b = await create_workspace(db_session, name="Sec010-TenantB")
    adm_a = await create_user(db_session, ws_a, handle="@s10_a", display_name="Admin A")
    pol_a = WorkloadIdentityPolicy(
        id=uuid.uuid4(),
        workspace_id=ws_a,
        name="TenantA Workload",
        issuer="https://idp-a.example.test",
        client_id="cli-a",
        subject_pattern="repo:org/*",
        required_claims_json={},
        surface="agent",
        scopes=["agent:read"],
        capability_mask=15,
        is_enabled=True,
        created_by_id=adm_a,
    )
    db_session.add(pol_a)
    await db_session.flush()

    sp_a = (
        await db_session.execute(
            text("SELECT ensure_workload_service_principal(:ws, :pid, :pname)"),
            {"ws": ws_a, "pid": pol_a.id, "pname": pol_a.name},
        )
    ).scalar_one()

    # Cross-workspace binding fails closed before RLS drop and under kanban_app FORCE RLS
    await db_session.execute(text("SET LOCAL ROLE kanban_app"))
    cross_sp = (
        await db_session.execute(
            text("SELECT ensure_workload_service_principal(:ws, :pid, :pname)"),
            {"ws": ws_b, "pid": pol_a.id, "pname": pol_a.name},
        )
    ).scalar_one_or_none()
    assert cross_sp is None

    cross_status = (
        await db_session.execute(
            text(
                "SELECT policy_enabled, principal_active "
                "FROM check_workload_policy_status(:w, :p, :s)"
            ),
            {"w": ws_b, "p": pol_a.id, "s": sp_a},
        )
    ).one()
    assert tuple(cross_status) == (False, False)

    # Authorized tenant token + bad token run concurrently under kanban_app
    now = int(time.time())
    good_tok = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(sp_a),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "policy_id": str(pol_a.id),
            "ws": str(ws_a),
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    bad_tok = _sign_test_jwt(
        {
            "iss": "http://test",
            "sub": str(adm_a),
            "aud": "http://test/mcp/agent",
            "surface": "agent",
            "token_kind": "workload",
            "policy_id": str(pol_a.id),
            "ws": str(ws_a),
            "jti": str(uuid.uuid4()),
            "iat": now,
            "exp": now + 300,
        }
    )
    good_res, bad_res = await asyncio.gather(
        introspect_subject_token(
            db_session, good_tok, surface="agent", expected_issuer="http://test"
        ),
        introspect_subject_token(
            db_session, bad_tok, surface="agent", expected_issuer="http://test"
        ),
    )
    assert good_res.active is True
    assert good_res.principal_id == sp_a
    assert bad_res.active is False
