# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and integration tests for OAuth proxy-aware IP and atomic fail-closed limits (KAN-962)."""

from __future__ import annotations

import asyncio
import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from starlette.requests import Request

import kanban.auth.oidc.workload as workload_mod
import kanban.oauth.device as device_mod
from kanban.api.deps import PrincipalContext, get_principal, get_rls_session
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.api.v1.oauth import (
    OAuth2Error,
    _resolve_oauth_client_ip,
    get_db_session,
    oauth_root_router,
    oauth_token_endpoint,
    oauth_v1_router,
)
from kanban.oauth.device import (
    activate_device_code,
    enforce_device_rate_limit,
    get_device_code_info,
    reset_rate_limits,
)
from kanban.oauth.server import (
    RegistrationRateLimiter,
    _is_trusted_proxy_peer,
    check_registration_rate_limit,
    enforce_registration_rate_limit,
)
from kanban.security.ratelimit.base import (
    OAUTH_DEVICE_AUTHORIZE_IP,
    OAUTH_DEVICE_VERIFY_IP,
    OAUTH_REGISTER_IP,
    OAUTH_REVOKE_IP,
    OAUTH_TOKEN_IP,
    RateLimiter,
    RateLimitPolicy,
    make_key,
)
from kanban.security.ratelimit.valkey import ValkeyRateLimiter
from kanban.tests.security.fakes import FakeValkey

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncSession

_HMAC_KEY = b"o" * 32


class _RecordingValkey(FakeValkey):
    """FakeValkey recording bucket keys for CRYP-03 inspection."""

    def __init__(self) -> None:
        super().__init__()
        self.observed_keys: list[str] = []

    async def eval(self, script: str, numkeys: int, *args: object) -> list[int]:
        if numkeys >= 1:
            self.observed_keys.append(str(args[0]))
        return await super().eval(script, numkeys, *args)


class _FailingValkey:
    """Valkey test double raising errors or returning short Lua replies."""

    def __init__(self, *, exc: Exception | None = None, reply: object = None) -> None:
        self._exc = exc
        self._reply = reply

    async def eval(self, script: str, numkeys: int, *args: object) -> list[int]:
        del script, numkeys, args
        if self._exc is not None:
            raise self._exc
        return cast("list[int]", self._reply)


def _make_session_returning(first_row: object = None) -> AsyncMock:
    session = AsyncMock()
    res = MagicMock()
    res.first.return_value = first_row
    res.scalar_one_or_none.return_value = None
    session.execute.return_value = res
    session.add = MagicMock()
    return session


def _build_oauth_app(
    *,
    rate_limiter: RateLimiter | None,
    trusted_proxies: str = "",
    session_override: AsyncMock | None = None,
) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(ProblemException, cast("Any", problem_exception_handler))

    @app.exception_handler(OAuth2Error)
    async def _oauth_err(_req: Request, exc: OAuth2Error) -> JSONResponse:
        return JSONResponse(
            {"error": exc.error, "error_description": exc.description},
            status_code=exc.status_code,
            headers=dict(exc.headers or {}),
        )

    app.include_router(oauth_root_router)
    app.include_router(oauth_v1_router, prefix="/api/v1")
    app.state.rate_limiter = rate_limiter
    app.state.key_material = SimpleNamespace(session_hmac_key=_HMAC_KEY)
    app.state.settings = SimpleNamespace(trusted_proxies=trusted_proxies)

    sess = session_override or _make_session_returning()

    async def _override_unauth() -> AsyncIterator[AsyncSession]:
        yield cast("AsyncSession", sess)

    async def _override_rls() -> AsyncIterator[AsyncSession]:
        yield cast("AsyncSession", sess)

    def _override_principal() -> PrincipalContext:
        return PrincipalContext(
            principal_id=uuid.uuid4(),
            workspace_id=uuid.uuid4(),
            aal_level=2,
            session_id=uuid.uuid4(),
        )

    app.dependency_overrides[get_db_session] = _override_unauth
    app.dependency_overrides[get_rls_session] = _override_rls
    app.dependency_overrides[get_principal] = _override_principal
    return app


def _client(app: FastAPI, peer_ip: str) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, client=(peer_ip, 50000)),
        base_url="https://testserver",
    )


def test_no_unbounded_in_memory_dicts_remain() -> None:
    """Confirm legacy unbounded _history and _failed_attempts dicts are removed."""
    assert not hasattr(device_mod, "_failed_attempts")
    assert not hasattr(device_mod, "is_rate_limited")
    assert not hasattr(device_mod, "record_failed_attempt")
    assert not hasattr(device_mod, "clear_failed_attempts")

    limiter = RegistrationRateLimiter()
    assert not hasattr(limiter, "_history")

    # reset_rate_limits stays a safe compatibility no-op
    reset_rate_limits()

    # Legacy sync check_registration_rate_limit fails closed (503)
    with pytest.raises(OAuth2Error) as exc:
        check_registration_rate_limit("192.0.2.1")
    assert exc.value.status_code == 503
    assert exc.value.error == "temporarily_unavailable"


def test_oauth_is_trusted_proxy_peer_rejects_wildcards_and_zero_prefix() -> None:
    """_is_trusted_proxy_peer must reject * and /0 CIDRs."""
    req = Request(
        {
            "type": "http",
            "method": "GET",
            "path": "/",
            "client": ("203.0.113.42", 1234),
            "headers": [],
        }
    )
    assert _is_trusted_proxy_peer(req, trusted_proxies="*") is False
    assert _is_trusted_proxy_peer(req, trusted_proxies="0.0.0.0/0") is False
    assert _is_trusted_proxy_peer(req, trusted_proxies="::/0") is False
    assert _is_trusted_proxy_peer(req, trusted_proxies="203.0.113.0/24") is True


@pytest.mark.asyncio
async def test_all_six_oauth_routes_fail_closed_when_limiter_missing_or_broken() -> None:
    """All 6 OAuth routes return 503 when rate_limiter is None, raises, or returns short reply."""
    cases: list[Any] = [
        None,
        ValkeyRateLimiter(_FailingValkey(exc=ConnectionError("valkey down"))),
        ValkeyRateLimiter(_FailingValkey(reply=[1, 2])),
    ]
    for rl in cases:
        app = _build_oauth_app(rate_limiter=rl, trusted_proxies="10.0.0.0/8")
        async with _client(app, "10.0.0.2") as c:
            r_reg = await c.post(
                "/oauth/register",
                json={"client_name": "c", "redirect_uris": ["https://app.example/cb"]},
            )
            assert r_reg.status_code == 503

            r_dev_auth = await c.post(
                "/oauth/device/authorize",
                data={"client_id": "cid", "resource": "https://testserver/mcp/agent"},
            )
            assert r_dev_auth.status_code == 503

            r_dev_info = await c.get(
                "/api/v1/oauth/device/info",
                params={"user_code": "BBBB-BBBB"},
            )
            assert r_dev_info.status_code == 503

            r_dev_act = await c.post(
                "/api/v1/oauth/device/activate",
                json={"user_code": "BBBB-BBBB", "approved": True},
            )
            assert r_dev_act.status_code == 503

            r_tok = await c.post(
                "/oauth/token",
                data={
                    "grant_type": "authorization_code",
                    "code": "x",
                    "redirect_uri": "https://a/b",
                },
            )
            assert r_tok.status_code == 503

            r_rev = await c.post("/oauth/revoke", data={"token": "tok"})
            assert r_rev.status_code == 503


@pytest.mark.asyncio
async def test_all_six_oauth_routes_use_trusted_proxy_ip_and_cryp03_keys() -> None:
    """All 6 OAuth routes derive CRYP-03 HMAC keys from resolve_client_ip."""
    fake_vk = _RecordingValkey()
    limiter = ValkeyRateLimiter(fake_vk)
    app = _build_oauth_app(rate_limiter=limiter, trusted_proxies="10.0.0.0/8")

    client_ip = "198.51.100.77"
    hdrs = {"X-Forwarded-For": f"{client_ip}, 10.0.0.9"}
    async with _client(app, "10.0.0.1") as c:
        await c.post(
            "/oauth/register",
            json={"client_name": "c", "redirect_uris": ["https://app.example/cb"]},
            headers=hdrs,
        )
        await c.post(
            "/oauth/device/authorize",
            data={"client_id": "cid", "resource": "https://testserver/mcp/agent"},
            headers=hdrs,
        )
        await c.get("/api/v1/oauth/device/info", params={"user_code": "BBBB-BBBB"}, headers=hdrs)
        await c.post(
            "/api/v1/oauth/device/activate",
            json={"user_code": "BBBB-BBBB", "approved": False},
            headers=hdrs,
        )
        await c.post(
            "/oauth/token",
            data={"grant_type": "authorization_code", "code": "x", "redirect_uri": "https://a/b"},
            headers=hdrs,
        )
        await c.post("/oauth/revoke", data={"token": "tok"}, headers=hdrs)

    for policy in (
        OAUTH_REGISTER_IP,
        OAUTH_DEVICE_AUTHORIZE_IP,
        OAUTH_DEVICE_VERIFY_IP,
        OAUTH_TOKEN_IP,
        OAUTH_REVOKE_IP,
    ):
        expected_hex = make_key(policy, client_ip, session_hmac_key=_HMAC_KEY).hex()
        assert any(expected_hex in k for k in fake_vk.observed_keys), f"missing {policy.name}"

    assert all(client_ip not in k for k in fake_vk.observed_keys)


@pytest.mark.asyncio
async def test_device_valid_code_does_not_reset_ip_brute_force_bucket() -> None:
    """Looking up or denying/approving a valid device code must NEVER reset the IP bucket."""
    fake_vk = FakeValkey()
    limiter = ValkeyRateLimiter(fake_vk)
    valid_code = "BCDF-GHJK"
    now = datetime.now(UTC)

    code_rec = SimpleNamespace(
        id=uuid.uuid4(),
        user_code=valid_code,
        client_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        resource="https://testserver/mcp/agent",
        surface="agent",
        requested_scopes=["agent:read"],
        allowed_projects=None,
        approved_grant_id=None,
        approved_by_user_id=None,
        approved_scopes=None,
        status="pending",
        created_at=now,
        expires_at=now + timedelta(minutes=10),
        last_polled_at=None,
        interval_sec=5,
    )
    client_rec = SimpleNamespace(id=code_rec.client_id, client_id="cid", client_name="CLI")

    sess_miss = _make_session_returning(None)
    for _ in range(4):
        with pytest.raises(ProblemException) as exc:
            await get_device_code_info(
                cast("AsyncSession", sess_miss),
                "BBBB-BBBB",
                rate_limit_key="198.51.100.5",
                rate_limiter=limiter,
                session_hmac_key=_HMAC_KEY,
            )
        assert exc.value.status == 404

    # 5th hit uses a VALID device code and denies it (previously cleared _failed_attempts!)
    sess_hit = _make_session_returning((code_rec, client_rec))
    await activate_device_code(
        cast("AsyncSession", sess_hit),
        raw_user_code=valid_code,
        principal_id=uuid.uuid4(),
        workspace_id=code_rec.workspace_id,
        approved=False,
        allowed_scopes=None,
        allowed_projects=None,
        rate_limit_key="198.51.100.5",
        rate_limiter=limiter,
        session_hmac_key=_HMAC_KEY,
    )

    # 6th hit MUST be 429 RATE_LIMIT_EXCEEDED (bucket was NOT reset!)
    with pytest.raises(ProblemException) as exc_lim:
        await get_device_code_info(
            cast("AsyncSession", sess_miss),
            "BBBB-BBBB",
            rate_limit_key="198.51.100.5",
            rate_limiter=limiter,
            session_hmac_key=_HMAC_KEY,
        )
    assert exc_lim.value.status == 429
    assert exc_lim.value.code == "RATE_LIMIT_EXCEEDED"
    assert exc_lim.value.headers is not None
    assert "Retry-After" in exc_lim.value.headers


@pytest.mark.asyncio
async def test_device_spoofed_xff_and_concurrent_burst_atomicity() -> None:
    """Untrusted peer cannot rotate XFF; concurrent burst allows strictly 5 hits."""
    fake_vk = FakeValkey()
    limiter = ValkeyRateLimiter(fake_vk)
    app = _build_oauth_app(rate_limiter=limiter, trusted_proxies="10.0.0.0/8")

    async with _client(app, "203.0.113.88") as c:
        tasks = [
            c.get(
                "/api/v1/oauth/device/info",
                params={"user_code": "BBBB-BBBB"},
                headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
            )
            for i in range(15)
        ]
        responses = await asyncio.gather(*tasks)

    statuses = [r.status_code for r in responses]
    assert statuses.count(404) == 5
    assert statuses.count(429) == 10


@pytest.mark.asyncio
async def test_registration_rate_limiter_atomic_burst_and_fail_closed() -> None:
    """RegistrationRateLimiter enforces atomic limits and fails closed without backend."""
    # Missing backend -> 503
    with pytest.raises(OAuth2Error) as exc_none:
        await enforce_registration_rate_limit(None, "192.0.2.5", session_hmac_key=_HMAC_KEY)
    assert exc_none.value.status_code == 503

    with pytest.raises(ProblemException) as exc_dev_none:
        await enforce_device_rate_limit(None, "192.0.2.5", session_hmac_key=_HMAC_KEY)
    assert exc_dev_none.value.status == 503

    tight_policy = RateLimitPolicy(
        name="oauth_reg_test", limit=5, window_seconds=60, fail_mode="closed"
    )
    reg_lim = RegistrationRateLimiter(
        ValkeyRateLimiter(FakeValkey()),
        tight_policy,
        session_hmac_key=_HMAC_KEY,
    )

    async def _attempt() -> int:
        try:
            await reg_lim.check("192.0.2.9")
        except OAuth2Error as exc:
            return exc.status_code
        return 200

    results = await asyncio.gather(*[_attempt() for _ in range(20)])
    assert results.count(200) == 5
    assert results.count(429) == 15


@pytest.mark.asyncio
async def test_workload_cidr_uses_exact_ipv6_without_64_bucketing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Workload CIDR checks use bucket_ipv6=False while rate limits stay /64-bucketed."""

    def _b64_json(obj: dict[str, object]) -> str:
        return base64.urlsafe_b64encode(json.dumps(obj).encode()).decode().rstrip("=")

    subject_jwt = (
        f"{_b64_json({'alg': 'RS256'})}."
        f"{_b64_json({'iss': 'https://issuer.example', 'sub': 'ci'})}.sig"
    )
    body_bytes = (
        "grant_type=urn:ietf:params:oauth:grant-type:token-exchange"
        f"&subject_token={subject_jwt}"
        "&subject_token_type=urn:ietf:params:oauth:token-type:jwt"
    ).encode()

    def _make_workload_req(client_ip: str, limiter: ValkeyRateLimiter) -> Request:
        req = Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/oauth/token",
                "query_string": b"",
                "client": (client_ip, 50000),
                "app": SimpleNamespace(
                    state=SimpleNamespace(
                        rate_limiter=limiter,
                        key_material=SimpleNamespace(session_hmac_key=_HMAC_KEY),
                        settings=SimpleNamespace(trusted_proxies=""),
                    )
                ),
                "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
            }
        )
        req.body = AsyncMock(return_value=body_bytes)  # type: ignore[method-assign]
        return req

    fake_vk = _RecordingValkey()
    limiter = ValkeyRateLimiter(fake_vk)

    req_a = _make_workload_req("2001:db8:abcd:12::1", limiter)
    req_b = _make_workload_req("2001:db8:abcd:12::dead:beef", limiter)
    assert _resolve_oauth_client_ip(req_a) == "2001:db8:abcd:12::/64"
    assert _resolve_oauth_client_ip(req_b) == "2001:db8:abcd:12::/64"
    assert _resolve_oauth_client_ip(req_a, bucket_ipv6=False) == "2001:db8:abcd:12::1"
    assert _resolve_oauth_client_ip(req_b, bucket_ipv6=False) == "2001:db8:abcd:12::dead:beef"

    mock_policy = SimpleNamespace(
        id=uuid.uuid4(),
        name="IPv6 Strict Policy",
        issuer="https://issuer.example",
        client_id="wl-v6",
        is_enabled=True,
        allowed_cidrs=["2001:db8:abcd:12::/120"],
        max_ttl_seconds=3600,
        surface="agent",
        scopes=["agent:read"],
        workspace_id=uuid.uuid4(),
        created_by_id=uuid.uuid4(),
        allowed_project_ids=None,
        capability_mask=None,
    )
    sess = AsyncMock()
    res_pol = MagicMock()
    res_pol.scalars.return_value.all.return_value = [mock_policy]
    sess.execute.return_value = res_pol

    # Neighbor ::dead:beef in same /64 MUST be rejected by ::/120
    with pytest.raises(OAuth2Error) as exc_neighbor:
        await oauth_token_endpoint(req_b, cast("AsyncSession", sess))
    assert exc_neighbor.value.status_code == 403
    assert "2001:db8:abcd:12::dead:beef" in exc_neighbor.value.description

    # Exact host ::1 MUST match ::1/128 (proving /64 stripping bug is fixed)
    mock_policy.allowed_cidrs = ["::1/128"]
    sentinel = RuntimeError("reached_jwt_validation")
    monkeypatch.setattr(workload_mod, "validate_workload_jwt", AsyncMock(side_effect=sentinel))
    req_loop = _make_workload_req("::1", limiter)
    with pytest.raises(RuntimeError, match="reached_jwt_validation"):
        await oauth_token_endpoint(req_loop, cast("AsyncSession", sess))

    # Neighbor ::dead:beef MUST also be rejected by ::1/128 and share the /64 RL bucket with ::1
    expected_v6_bucket = make_key(
        OAUTH_TOKEN_IP, "2001:db8:abcd:12::/64", session_hmac_key=_HMAC_KEY
    ).hex()
    assert any(expected_v6_bucket in k for k in fake_vk.observed_keys)
    with pytest.raises(OAuth2Error) as exc_v6_deny:
        await oauth_token_endpoint(
            _make_workload_req("2001:db8:abcd:12::dead:beef", limiter),
            cast("AsyncSession", sess),
        )
    assert exc_v6_deny.value.status_code == 403
