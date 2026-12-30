# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and integration tests for LDAP proxy-aware IP and fail-closed rate limits (KAN-962)."""

from __future__ import annotations

import asyncio
import ipaddress
import uuid
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import FastAPI

from kanban.api.deps import PrincipalContext
from kanban.api.problems import ProblemException, problem_exception_handler
from kanban.auth.ldap import router as ldap_router
from kanban.auth.ldap.client import LdapBindError, LdapTlsError
from kanban.auth.ldap.router import (
    _normalize_ldap_username,
    get_auth_session,
    get_ldap_service,
)
from kanban.auth.ldap.router import (
    router as auth_ldap_router,
)
from kanban.security.client_ip import _parse_trusted_networks, resolve_client_ip
from kanban.security.ratelimit import AUTH_LOGIN_ACCOUNT, AUTH_LOGIN_IP
from kanban.security.ratelimit.base import RateLimitDecision, RateLimiter, RateLimitPolicy, make_key
from kanban.security.ratelimit.valkey import ValkeyClientError, ValkeyRateLimiter
from kanban.tests.security.fakes import FakeValkey

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

_HMAC_KEY = b"h" * 32


class _RecordingValkey(FakeValkey):
    """FakeValkey tracking observed key hashes for CRYP-03 verification."""

    def __init__(self) -> None:
        super().__init__()
        self.observed_keys: list[str] = []

    async def eval(self, script: str, numkeys: int, *args: object) -> list[int]:
        if numkeys >= 1:
            self.observed_keys.append(str(args[0]))
        return await super().eval(script, numkeys, *args)


class _BrokenValkey:
    """Valkey double raising connection errors or returning malformed Lua replies."""

    def __init__(self, *, exc: Exception | None = None, reply: object = None) -> None:
        self._exc = exc
        self._reply = reply

    async def eval(self, script: str, numkeys: int, *args: object) -> list[int]:
        del script, numkeys, args
        if self._exc is not None:
            raise self._exc
        return cast("list[int]", self._reply)


def _build_ldap_app(
    *,
    rate_limiter: RateLimiter | None,
    trusted_proxies: str = "",
) -> FastAPI:
    app = FastAPI()
    app.add_exception_handler(ProblemException, cast("Any", problem_exception_handler))
    app.include_router(auth_ldap_router, prefix="/api/v1")
    app.state.rate_limiter = rate_limiter
    app.state.key_material = SimpleNamespace(session_hmac_key=_HMAC_KEY)
    app.state.settings = SimpleNamespace(trusted_proxies=trusted_proxies)

    fake_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.scalars.return_value.first.return_value = None
    fake_session.execute.return_value = mock_result

    async def _override_session() -> AsyncIterator[AsyncSession]:
        yield cast("AsyncSession", fake_session)

    mock_service = AsyncMock()

    async def _override_service() -> AsyncMock:
        return mock_service

    app.dependency_overrides[get_auth_session] = _override_session
    app.dependency_overrides[get_ldap_service] = _override_service
    return app


def _make_client_app(
    app: FastAPI,
    *,
    peer_ip: str,
) -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(peer_ip, 44444))
    return httpx.AsyncClient(transport=transport, base_url="https://testserver")


def test_parse_trusted_networks_rejects_wildcards_and_zero_prefix() -> None:
    """Reject *, partial wildcards, 0.0.0.0/0, ::/0, and /0 network objects."""
    assert _parse_trusted_networks("*") == ()
    assert _parse_trusted_networks("0.0.0.0/0") == ()
    assert _parse_trusted_networks("::/0") == ()
    assert _parse_trusted_networks("1.2.3.4/0") == ()
    assert _parse_trusted_networks("10.*") == ()
    assert _parse_trusted_networks([ipaddress.IPv4Network("0.0.0.0/0")]) == ()
    assert _parse_trusted_networks([ipaddress.IPv6Network("::/0")]) == ()

    mixed = _parse_trusted_networks("*, 0.0.0.0/0, ::/0, 10.0.0.0/8, 127.0.0.1/32")
    assert mixed == (
        ipaddress.IPv4Network("10.0.0.0/8"),
        ipaddress.IPv4Network("127.0.0.1/32"),
    )

    spoof_scope = {
        "type": "http",
        "client": ("203.0.113.50", 12345),
        "headers": [(b"x-forwarded-for", b"198.51.100.7")],
    }
    assert resolve_client_ip(spoof_scope, trusted_proxies="*") == "203.0.113.50"
    assert resolve_client_ip(spoof_scope, trusted_proxies="0.0.0.0/0") == "203.0.113.50"
    assert resolve_client_ip(spoof_scope, trusted_proxies="::/0") == "203.0.113.50"


def test_normalize_ldap_username_nfkc_and_hostile_chars() -> None:
    """NFKC + strip + casefold collapses variants and rejects surrogates and controls."""
    assert _normalize_ldap_username("  Alice  ") == "alice"
    assert _normalize_ldap_username("\uff21\uff4c\uff49\uff43\uff45") == "alice"
    assert _normalize_ldap_username("\ufb01lter") == "filter"
    assert _normalize_ldap_username("Stra\u00dfe") == "strasse"

    for bad_surr in ("\ud800", "alice\udfff", "\ud83d"):
        with pytest.raises(ProblemException) as exc:
            _normalize_ldap_username(bad_surr)
        assert exc.value.status == 400
        assert exc.value.code == "INVALID_UTF8_SURROGATE"

    for bad_ctrl in ("alice\x00", "alice\n", "alice\r", "\x07alice", "alice\x7f", "a\x1fb"):
        with pytest.raises(ProblemException) as exc:
            _normalize_ldap_username(bad_ctrl)
        assert exc.value.status == 400
        assert exc.value.code == "VALIDATION_ERROR"

    with pytest.raises(ProblemException) as exc_empty:
        _normalize_ldap_username("  \u3000  ")
    assert exc_empty.value.status == 401
    assert exc_empty.value.code == "INVALID_CREDENTIALS"


@pytest.mark.asyncio
async def test_ldap_trusted_proxy_and_spoofed_xff_rejection() -> None:
    """Trusted proxy XFF selects distinct IP buckets; untrusted peers cannot spoof XFF."""
    fake_vk = _RecordingValkey()
    limiter = ValkeyRateLimiter(fake_vk)
    app = _build_ldap_app(rate_limiter=limiter, trusted_proxies="10.0.0.0/8")

    # 1. Untrusted peer cannot evade AUTH_LOGIN_IP (20/900s) by rotating X-Forwarded-For
    async with _make_client_app(app, peer_ip="203.0.113.9") as client:
        for i in range(20):
            resp = await client.post(
                "/api/v1/auth/ldap/corp/login",
                json={"username": f"user{i}", "password": "wrong"},
                headers={"X-Forwarded-For": f"198.51.100.{i}"},
            )
            assert resp.status_code == 401
        blocked = await client.post(
            "/api/v1/auth/ldap/corp/login",
            json={"username": "user99", "password": "wrong"},
            headers={"X-Forwarded-For": "198.51.100.99"},
        )
        assert blocked.status_code == 429
        assert blocked.json()["code"] == "RATE_LIMITED"
        assert "Retry-After" in blocked.headers

    # 2. Trusted proxy extracts real client IP (separate clients get separate buckets)
    async with _make_client_app(app, peer_ip="10.1.2.3") as client:
        resp_a = await client.post(
            "/api/v1/auth/ldap/corp/login",
            json={"username": "real_a", "password": "wrong"},
            headers={"X-Forwarded-For": "192.0.2.10, 10.1.2.4"},
        )
        assert resp_a.status_code == 401

        expected_a = make_key(AUTH_LOGIN_IP, "192.0.2.10", session_hmac_key=_HMAC_KEY).hex()
        assert any(expected_a in k for k in fake_vk.observed_keys)
        assert all("192.0.2.10" not in k for k in fake_vk.observed_keys)
        assert all("real_a" not in k for k in fake_vk.observed_keys)


@pytest.mark.asyncio
async def test_ldap_nfkc_bucket_equivalence_and_alias_route() -> None:
    """NFKC/case variants share one AUTH_LOGIN_ACCOUNT HMAC bucket across both routes."""
    fake_vk = _RecordingValkey()
    limiter = ValkeyRateLimiter(fake_vk)
    app = _build_ldap_app(rate_limiter=limiter, trusted_proxies="10.0.0.0/8")

    variants = [
        "alice",
        "Alice",
        "\uff21\uff4c\uff49\uff43\uff45",
        "  ALICE  ",
        "\uff41\uff4c\uff49\uff43\uff45",
    ]
    async with _make_client_app(app, peer_ip="10.0.0.1") as client:
        for idx, name in enumerate(variants):
            route = (
                "/api/v1/auth/ldap/corp/login"
                if idx % 2 == 0
                else "/api/v1/auth/cards/corp/ldap-login"
            )
            resp = await client.post(
                route,
                json={"username": name, "password": "wrong"},
                headers={"X-Forwarded-For": f"198.51.100.{idx + 1}"},
            )
            assert resp.status_code == 401

        resp6 = await client.post(
            "/api/v1/auth/ldap/corp/login",
            json={"username": "\uff21\uff2c\uff29\uff23\uff25", "password": "wrong"},
            headers={"X-Forwarded-For": "198.51.100.200"},
        )
        assert resp6.status_code == 429
        assert resp6.json()["code"] == "RATE_LIMITED"

    expected_acct = make_key(AUTH_LOGIN_ACCOUNT, "corp", "alice", session_hmac_key=_HMAC_KEY).hex()
    assert any(expected_acct in k for k in fake_vk.observed_keys)


@pytest.mark.asyncio
async def test_ldap_missing_limiter_and_valkey_outage_fail_closed() -> None:
    """Missing app.state.rate_limiter, backend errors, and short Lua replies fail closed 503."""
    # 1. Missing rate limiter
    app_none = _build_ldap_app(rate_limiter=None)
    async with _make_client_app(app_none, peer_ip="198.51.100.1") as client:
        resp = await client.post(
            "/api/v1/auth/ldap/corp/login",
            json={"username": "alice", "password": "pwd"},
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == "RATE_LIMIT_UNAVAILABLE"

    # 2. Valkey connection failure
    app_err = _build_ldap_app(
        rate_limiter=ValkeyRateLimiter(_BrokenValkey(exc=ConnectionError("down")))
    )
    async with _make_client_app(app_err, peer_ip="198.51.100.1") as client:
        resp = await client.post(
            "/api/v1/auth/ldap/corp/login",
            json={"username": "alice", "password": "pwd"},
        )
        assert resp.status_code == 503
        assert resp.json()["code"] == "RATE_LIMIT_UNAVAILABLE"

    # 3. Short / malformed Lua replies
    bad_replies: Sequence[object] = [[], [1], [1, 2], None, ["bad", 0, 0]]
    for bad in bad_replies:
        vk_lim = ValkeyRateLimiter(_BrokenValkey(reply=bad))
        bad_key = make_key(AUTH_LOGIN_IP, "1.2.3.4", session_hmac_key=_HMAC_KEY)
        with pytest.raises(ValkeyClientError):
            await vk_lim.hit(AUTH_LOGIN_IP, bad_key)

        app_short = _build_ldap_app(rate_limiter=vk_lim)
        async with _make_client_app(app_short, peer_ip="198.51.100.1") as client:
            resp = await client.post(
                "/api/v1/auth/ldap/corp/login",
                json={"username": "alice", "password": "pwd"},
            )
            assert resp.status_code == 503
            assert resp.json()["code"] == "RATE_LIMIT_UNAVAILABLE"


@pytest.mark.asyncio
async def test_ldap_hostile_username_rejected_with_400() -> None:
    """Lone surrogates and control chars return 400 on LDAP login."""
    limiter = ValkeyRateLimiter(FakeValkey())
    app = _build_ldap_app(rate_limiter=limiter)
    async with _make_client_app(app, peer_ip="198.51.100.1") as client:
        r_ctrl = await client.post(
            "/api/v1/auth/ldap/corp/login",
            json={"username": "alice\x00bob", "password": "pwd"},
        )
        assert r_ctrl.status_code == 400
        assert r_ctrl.json()["code"] == "VALIDATION_ERROR"


@pytest.mark.asyncio
async def test_ldap_concurrent_async_burst_atomicity() -> None:
    """Concurrent burst across NFKC variants permits strictly 5 requests and blocks 15 with 429."""
    fake_vk = FakeValkey()
    limiter = ValkeyRateLimiter(fake_vk)
    app = _build_ldap_app(rate_limiter=limiter, trusted_proxies="10.0.0.0/8")

    variants = ["alice", "Alice", "\uff21\uff4c\uff49\uff43\uff45", "ALICE"]
    async with _make_client_app(app, peer_ip="10.0.0.5") as client:
        tasks = [
            client.post(
                "/api/v1/auth/ldap/corp/login",
                json={"username": variants[i % len(variants)], "password": "wrong"},
                headers={"X-Forwarded-For": f"198.51.100.{i + 1}"},
            )
            for i in range(20)
        ]
        responses = await asyncio.gather(*tasks)

    statuses = [r.status_code for r in responses]
    assert statuses.count(401) == 5
    assert statuses.count(429) == 15


@pytest.mark.asyncio
async def test_valkey_fail_open_preserves_backend_exception() -> None:
    """fail_mode='open' propagates raw backend exception for decorator handling."""
    policy = RateLimitPolicy(name="vk_open_test", limit=5, window_seconds=60, fail_mode="open")
    limiter = ValkeyRateLimiter(_BrokenValkey(exc=RuntimeError("boom")))
    with pytest.raises(RuntimeError, match="boom"):
        await limiter.hit(policy, make_key(policy, "x", session_hmac_key=_HMAC_KEY))

    # Sanity check direct RateLimitDecision type
    vk_ok = ValkeyRateLimiter(FakeValkey())
    dec = await vk_ok.hit(policy, make_key(policy, "x", session_hmac_key=_HMAC_KEY))
    assert isinstance(dec, RateLimitDecision)
    assert dec.allowed is True


@pytest.mark.asyncio
async def test_ldap_retry_after_clamped_and_router_edge_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Retry-After clamps to >=1, and router helper/error branches behave cleanly."""

    class _ZeroRetryLimiter:
        async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
            del policy, key
            return RateLimitDecision(allowed=False, remaining=0, retry_after_seconds=0)

        async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
            del policy, key

    app = _build_ldap_app(rate_limiter=_ZeroRetryLimiter())
    async with _make_client_app(app, peer_ip="198.51.100.1") as client:
        resp = await client.post(
            "/api/v1/auth/ldap/corp/login",
            json={"username": "alice", "password": "wrong"},
        )
        assert resp.status_code == 429
        assert resp.headers["Retry-After"] == "1"

    # get_ldap_service constructs service from load_key_material when absent
    km = SimpleNamespace(master_kek_kid="k1", master_kek=b"k" * 32)
    monkeypatch.setattr(ldap_router, "load_key_material", lambda: km)
    bare_req = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                ldap_auth_service=None,
                kek_provider=None,
                key_material=None,
                identity_resolver=None,
                ldap_unix_socket_path=None,
            )
        )
    )
    svc = ldap_router.get_ldap_service(bare_req)  # type: ignore[arg-type]
    assert bare_req.app.state.ldap_auth_service is svc

    # ldap_test_connection fails loudly without session_factory
    principal = PrincipalContext(
        principal_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        aal_level=2,
    )
    no_sf_req = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(session_factory=None)))
    with pytest.raises(RuntimeError, match="No session_factory"):
        await ldap_router.ldap_test_connection(
            uuid.uuid4(),
            no_sf_req,  # type: ignore[arg-type]
            principal,
        )

    # ldap_test_connection maps LdapTlsError, LdapBindError, and TimeoutError cleanly
    card = SimpleNamespace(
        id=uuid.uuid4(),
        provider_kind="LDAP",
        public_config={"server_uri": "ldaps://ldap.example.com:636", "transport_mode": "ldaps"},
        encrypted_secret_blob=None,
        wrapped_dek=None,
        dek_kid=None,
    )
    monkeypatch.setattr(ldap_router, "admin_get", AsyncMock(return_value=card))
    monkeypatch.setattr(ldap_router, "LdapCardConfig", SimpleNamespace)

    class _MockSf:
        def session(self, _ctx: object) -> object:
            class _CM:
                async def __aenter__(self) -> AsyncMock:
                    return AsyncMock()

                async def __aexit__(self, *_a: object) -> None:
                    return None

            return _CM()

    sf_req = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(session_factory=_MockSf(), ldap_unix_socket_path=None)
        )
    )
    for err, expected_code in (
        (LdapTlsError("tls boom"), "TLS_HANDSHAKE_FAILED"),
        (LdapBindError("bind boom"), "BIND_FAILED"),
        (TimeoutError("timed out"), "TIMEOUT"),
    ):

        class _FailClient:
            verified_spki_sha256 = None

            def __init__(self, _cfg: object, unix_socket_path: object = None) -> None:
                del unix_socket_path

            async def connect(self, _err: BaseException = err) -> None:
                raise _err

            async def unbind(self) -> None:
                return None

        monkeypatch.setattr(ldap_router, "LdapTlsHardClient", _FailClient)
        out = await ldap_router.ldap_test_connection(
            card.id,
            sf_req,  # type: ignore[arg-type]
            principal,
        )
        assert out.status_code == 200
        assert f'"error_code":"{expected_code}"' in bytes(out.body).decode()
