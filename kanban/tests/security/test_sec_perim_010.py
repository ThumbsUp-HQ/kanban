# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Regression and security boundary tests for KAN-712 / SEC-PERIM-010 (CWE-321)."""

from __future__ import annotations

import asyncio
import base64
import json
from typing import TYPE_CHECKING
from unittest.mock import MagicMock, patch

import pytest
from fastapi import Depends, FastAPI
from httpx import ASGITransport, AsyncClient

from kanban.api.problems import (
    ProblemException,
    problem_exception_handler,
    unhandled_exception_handler,
)
from kanban.security.keys import KeyMaterial, KeyMaterialError
from kanban.security.ratelimit import decorator as rl_decorator
from kanban.security.ratelimit.base import RateLimitDecision, RateLimitPolicy, make_key
from kanban.security.ratelimit.decorator import build_rate_limiter, rate_limited
from kanban.security.ratelimit.pg import PgRateLimiter
from kanban.security.ratelimit.valkey import ValkeyRateLimiter
from kanban.tests.security.fakes import FakeValkey

if TYPE_CHECKING:
    from pathlib import Path

    from starlette.requests import Request

_KEY_ENV_VARS = (
    "KANBAN_SESSION_HMAC_KEY",
    "KB_SESSION_HMAC_KEY_B64",
    "KB_SESSION_HMAC_KEY",
    "KANBAN_KEYRING_FILE",
    "KB_KEYRING_PATH",
    "KANBAN_MASTER_KEK",
    "KB_MASTER_KEK_B64",
    "KANBAN_AUTH_PEPPER",
    "KB_AUTH_PEPPER_B64",
)


def _b64url(raw: bytes) -> str:
    """Encode bytes as unpadded base64url ASCII."""
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _clear_key_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove all keyring and session HMAC environment variables."""
    for env_name in _KEY_ENV_VARS:
        monkeypatch.delenv(env_name, raising=False)


def _build_rl_app(
    policy: RateLimitPolicy,
    *,
    key_material: KeyMaterial | None = None,
    session_hmac_key: bytes | None = None,
    parts: list[str] | None = None,
    limiter: ValkeyRateLimiter | None = None,
) -> FastAPI:
    """Construct a FastAPI app exposing a rate-limited endpoint."""
    app = FastAPI()
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, unhandled_exception_handler)
    if key_material is not None:
        app.state.key_material = key_material

    active_limiter = limiter if limiter is not None else ValkeyRateLimiter(FakeValkey())
    static_parts = parts if parts is not None else ["principal-1", "198.51.100.10"]
    dep = rate_limited(
        policy=policy,
        key_func=lambda _req: static_parts,
        limiter=active_limiter,
        session_hmac_key=session_hmac_key,
    )

    @app.get("/api/v1/protected", dependencies=[Depends(dep)])
    async def protected_endpoint() -> dict[str, str]:
        return {"status": "ok"}

    return app


# ---------------------------------------------------------------------------
# Category 1: Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_010_happy_path_kb_session_hmac_key_b64_and_rate_limited(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify KB_SESSION_HMAC_KEY_B64 drives make_key and rate_limited end-to-end."""
    _clear_key_env(monkeypatch)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    root_secret = b"s" * 32
    monkeypatch.setenv("KB_SESSION_HMAC_KEY_B64", _b64url(root_secret))

    policy = RateLimitPolicy(name="sec_perim_010_happy", limit=2, window_seconds=60)
    derived_from_env = make_key(policy, "user@example.com", "203.0.113.1")
    derived_explicit = make_key(
        policy,
        "user@example.com",
        "203.0.113.1",
        session_hmac_key=root_secret,
    )
    assert len(derived_from_env) == 32
    assert derived_from_env == derived_explicit

    app = _build_rl_app(policy)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        r1 = await client.get("/api/v1/protected")
        assert r1.status_code == 200
        r2 = await client.get("/api/v1/protected")
        assert r2.status_code == 200
        r3 = await client.get("/api/v1/protected")
        assert r3.status_code == 429
        assert r3.json()["code"] == "RATE_LIMITED"


# ---------------------------------------------------------------------------
# Category 2: Exploit / Bypass Closure (CWE-321, KeyMaterialError, Delimiters)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("fail_mode", ["closed", "open"])
async def test_sec_perim_010_missing_key_fails_closed_outside_pytest(
    monkeypatch: pytest.MonkeyPatch,
    fail_mode: str,
) -> None:
    """Missing key material without PYTEST_CURRENT_TEST fails closed 503 and never uses zero key."""
    _clear_key_env(monkeypatch)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    observed_keys: list[bytes | None] = []
    real_make_key = make_key

    def _spy_make_key(
        pol: RateLimitPolicy,
        *parts: str,
        session_hmac_key: bytes | None = None,
    ) -> bytes:
        observed_keys.append(session_hmac_key)
        return real_make_key(pol, *parts, session_hmac_key=session_hmac_key)

    policy = RateLimitPolicy(
        name="sec_perim_010_fail_closed",
        limit=5,
        window_seconds=60,
        fail_mode=fail_mode,  # type: ignore[arg-type]
    )
    app = _build_rl_app(policy)

    with patch("kanban.security.ratelimit.decorator.make_key", side_effect=_spy_make_key):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            resp = await client.get("/api/v1/protected")

    assert resp.status_code == 503
    assert resp.headers["content-type"].startswith("application/problem+json")
    body = resp.json()
    assert body["code"] == "RATE_LIMIT_UNAVAILABLE"
    assert body["status"] == 503
    assert b"\x00" * 32 not in observed_keys


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "env_name",
    ["KB_SESSION_HMAC_KEY_B64", "KANBAN_SESSION_HMAC_KEY", "KB_SESSION_HMAC_KEY"],
)
@pytest.mark.parametrize(
    "bad_value",
    [
        "not-valid-base64!!!",
        _b64url(b"short-key"),
        _b64url(b"x" * 33),
        "   ",
        "",
    ],
)
async def test_sec_perim_010_malformed_env_key_fails_closed_with_503(
    monkeypatch: pytest.MonkeyPatch,
    env_name: str,
    bad_value: str,
) -> None:
    """Malformed env session HMAC keys raise KeyMaterialError and fail closed 503 (never 500)."""
    _clear_key_env(monkeypatch)
    monkeypatch.setenv(env_name, bad_value)

    policy = RateLimitPolicy(name="sec_perim_010_malformed", limit=5, window_seconds=60)
    with pytest.raises(KeyMaterialError):
        make_key(policy, "acct-1")

    # Even with PYTEST_CURRENT_TEST active, malformed env keys must NEVER fall back.
    app = _build_rl_app(policy)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get("/api/v1/protected")

    assert resp.status_code == 503
    assert resp.headers["content-type"].startswith("application/problem+json")
    assert resp.json()["code"] == "RATE_LIMIT_UNAVAILABLE"


@pytest.mark.asyncio
async def test_sec_perim_010_pytest_fallback_never_uses_all_zero_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Hermetic pytest fallback uses a non-zero ephemeral random key, never all-zero."""
    _clear_key_env(monkeypatch)
    monkeypatch.setenv("PYTEST_CURRENT_TEST", "test_sec_perim_010_ephemeral")
    monkeypatch.setattr(rl_decorator, "_PYTEST_EPHEMERAL_RL_KEY", None)

    policy = RateLimitPolicy(name="sec_perim_010_ephemeral", limit=1, window_seconds=60)
    zero_digest = make_key(policy, "principal-1", "198.51.100.10", session_hmac_key=b"\x00" * 32)

    seen_digests: list[bytes] = []
    real_limiter = ValkeyRateLimiter(FakeValkey())
    orig_hit = real_limiter.hit

    async def _spy_hit(pol: RateLimitPolicy, key: bytes) -> object:
        seen_digests.append(key)
        return await orig_hit(pol, key)

    monkeypatch.setattr(real_limiter, "hit", _spy_hit)
    app = _build_rl_app(policy, limiter=real_limiter)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        r1 = await client.get("/api/v1/protected")
        assert r1.status_code == 200
        r2 = await client.get("/api/v1/protected")
        assert r2.status_code == 429

    assert len(seen_digests) == 2
    assert seen_digests[0] == seen_digests[1]
    assert seen_digests[0] != zero_digest
    assert rl_decorator._PYTEST_EPHEMERAL_RL_KEY is not None  # noqa: SLF001
    assert rl_decorator._PYTEST_EPHEMERAL_RL_KEY != b"\x00" * 32  # noqa: SLF001


@pytest.mark.asyncio
async def test_sec_perim_010_invalid_explicit_key_corrupt_keyring_and_surrogate_fail_closed(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Short explicit keys, corrupt keyring files, and lone surrogates fail closed 503."""
    _clear_key_env(monkeypatch)
    policy = RateLimitPolicy(name="sec_perim_010_edges", limit=5, window_seconds=60)

    # 1. Explicit short session_hmac_key (< 16 bytes) -> KeyMaterialError -> 503
    app_short = _build_rl_app(policy, session_hmac_key=b"too-short")
    async with AsyncClient(
        transport=ASGITransport(app=app_short),
        base_url="http://testserver",
    ) as client:
        resp_short = await client.get("/api/v1/protected")
    assert resp_short.status_code == 503
    assert resp_short.json()["code"] == "RATE_LIMIT_UNAVAILABLE"

    # 2. Explicitly configured but corrupt keyring file -> KeyMaterialError -> 503
    bad_keyring = tmp_path / "bad_keyring.json"
    bad_keyring.write_text("{not-json", encoding="utf-8")
    bad_keyring.chmod(0o600)
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(bad_keyring))
    with pytest.raises(KeyMaterialError):
        make_key(policy, "p1")

    app_keyring = _build_rl_app(policy)
    async with AsyncClient(
        transport=ASGITransport(app=app_keyring),
        base_url="http://testserver",
    ) as client:
        resp_kr = await client.get("/api/v1/protected")
    assert resp_kr.status_code == 503
    assert resp_kr.json()["code"] == "RATE_LIMIT_UNAVAILABLE"
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)

    # 3. Lone UTF-16 surrogate in untrusted key part -> 503 (never unhandled 500)
    app_surrogate = _build_rl_app(policy, parts=["bad\ud800part"])
    async with AsyncClient(
        transport=ASGITransport(app=app_surrogate),
        base_url="http://testserver",
    ) as client:
        resp_surr = await client.get("/api/v1/protected")
    assert resp_surr.status_code == 503
    assert resp_surr.json()["code"] == "RATE_LIMIT_UNAVAILABLE"

    # 4. Internal fallback failure inside PYTEST_CURRENT_TEST path -> 503
    with patch("kanban.security.ratelimit.decorator.make_key", side_effect=ValueError("forced")):
        app_inner = _build_rl_app(policy)
        async with AsyncClient(
            transport=ASGITransport(app=app_inner),
            base_url="http://testserver",
        ) as client:
            resp_inner = await client.get("/api/v1/protected")
    assert resp_inner.status_code == 503
    assert resp_inner.json()["code"] == "RATE_LIMIT_UNAVAILABLE"


def test_sec_perim_010_multipart_delimiter_collision_impossible() -> None:
    """Length-prefixed framing prevents delimiter collisions across 0x1f, :, and arity."""
    policy = RateLimitPolicy(name="collision_check", limit=10, window_seconds=60)
    key = b"k" * 32

    collision_pairs = [
        (("a\x1fb", "c"), ("a", "b\x1fc")),
        (("1:a", "b"), ("a", "1:b")),
        (("1:a", "b"), ("1:a1:b",)),
        (("a:b", "c"), ("a", "b:c")),
        (("a", ""), ("a",)),
        (("a\x1f", ""), ("a", "\x1f")),
        (("é\x1fa", "b"), ("é", "a\x1fb")),
    ]
    for left, right in collision_pairs:
        assert make_key(policy, *left, session_hmac_key=key) != make_key(
            policy, *right, session_hmac_key=key
        )


# ---------------------------------------------------------------------------
# Category 3: Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_sec_perim_010_env_keyring_and_app_state_parity(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Identical root session HMAC key produces identical digest across all config sources."""
    root_bytes = b"r" * 32
    root_b64 = _b64url(root_bytes)
    policy = RateLimitPolicy(name="mode_parity_pol", limit=5, window_seconds=60)
    expected = make_key(policy, "tenant-a", "203.0.113.99", session_hmac_key=root_bytes)

    # 1. KB_SESSION_HMAC_KEY_B64 (even when KANBAN_SESSION_HMAC_KEY is empty string)
    _clear_key_env(monkeypatch)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", "")
    monkeypatch.setenv("KB_SESSION_HMAC_KEY_B64", root_b64)
    assert make_key(policy, "tenant-a", "203.0.113.99") == expected

    # 2. KANBAN_SESSION_HMAC_KEY
    _clear_key_env(monkeypatch)
    monkeypatch.setenv("KANBAN_SESSION_HMAC_KEY", root_b64)
    assert make_key(policy, "tenant-a", "203.0.113.99") == expected

    # 3. Legacy KB_SESSION_HMAC_KEY
    _clear_key_env(monkeypatch)
    monkeypatch.setenv("KB_SESSION_HMAC_KEY", root_b64)
    assert make_key(policy, "tenant-a", "203.0.113.99") == expected

    # 4. Keyring file via KB_KEYRING_PATH
    _clear_key_env(monkeypatch)
    kr_path = tmp_path / "keyring.json"
    kr_path.write_text(
        json.dumps(
            {
                "MASTER_KEK": _b64url(b"m" * 32),
                "KB_AUTH_PEPPER": _b64url(b"p" * 32),
                "SESSION_HMAC_KEY": root_b64,
            }
        ),
        encoding="utf-8",
    )
    kr_path.chmod(0o600)
    monkeypatch.setenv("KB_KEYRING_PATH", str(kr_path))
    assert make_key(policy, "tenant-a", "203.0.113.99") == expected


def test_sec_perim_010_standalone_vs_production_limiter_mode_parity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both standalone (PgRateLimiter) and production (ValkeyRateLimiter) wire cleanly."""
    monkeypatch.setenv("KANBAN_DEPLOYMENT_MODE", "standalone")
    monkeypatch.delenv("KANBAN_VALKEY_URL", raising=False)
    monkeypatch.delenv("KB_VALKEY_URL", raising=False)
    monkeypatch.delenv("VALKEY_URL", raising=False)
    assert isinstance(build_rate_limiter(), PgRateLimiter)

    monkeypatch.setenv("KB_DEPLOYMENT_MODE", "production")
    monkeypatch.setenv("KB_VALKEY_URL", "valkey://127.0.0.1:6379/0")
    monkeypatch.delenv("KANBAN_DEPLOYMENT_MODE", raising=False)
    prod_lim = build_rate_limiter()
    assert isinstance(prod_lim, ValkeyRateLimiter)


# ---------------------------------------------------------------------------
# Category 4: Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sec_perim_010_concurrent_enforcement_and_fail_closed_boundary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Concurrent requests obey exact bucket cap with env key and fail closed when unconfigured."""
    _clear_key_env(monkeypatch)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("KB_SESSION_HMAC_KEY_B64", _b64url(b"z" * 32))

    policy = RateLimitPolicy(name="sec_perim_010_conc", limit=4, window_seconds=60)
    app = _build_rl_app(policy)

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        results = await asyncio.gather(*(client.get("/api/v1/protected") for _ in range(10)))

    assert sum(1 for r in results if r.status_code == 200) == 4
    assert sum(1 for r in results if r.status_code == 429) == 6

    # Remove env key outside PYTEST_CURRENT_TEST: all concurrent hits fail closed 503
    _clear_key_env(monkeypatch)
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        fail_results = await asyncio.gather(*(client.get("/api/v1/protected") for _ in range(6)))

    assert all(r.status_code == 503 for r in fail_results)
    assert all(r.json()["code"] == "RATE_LIMIT_UNAVAILABLE" for r in fail_results)


def test_sec_perim_010_key_length_and_arity_boundaries() -> None:
    """Verify minimum key length boundary (15 vs 16 bytes) and multi-arity framing."""
    policy = RateLimitPolicy(name="boundary_pol", limit=1, window_seconds=1)

    with pytest.raises(KeyMaterialError):
        make_key(policy, "x", session_hmac_key=b"a" * 15)

    k16 = make_key(policy, session_hmac_key=b"a" * 16)
    assert len(k16) == 32
    assert make_key(policy, "one", session_hmac_key=b"a" * 16) != k16
    assert make_key(policy, "a" * 2048, session_hmac_key=b"a" * 32) != k16

    # Policy validation boundaries
    with pytest.raises(ValueError, match="Invalid policy name"):
        RateLimitPolicy(name="Bad Name", limit=1, window_seconds=60)
    with pytest.raises(ValueError, match="Invalid limit"):
        RateLimitPolicy(name="valid_pol", limit=0, window_seconds=60)
    with pytest.raises(ValueError, match="Invalid window_seconds"):
        RateLimitPolicy(name="valid_pol", limit=1, window_seconds=86401)
    with pytest.raises(ValueError, match="Invalid fail_mode"):
        RateLimitPolicy(name="valid_pol", limit=1, window_seconds=60, fail_mode="invalid")  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_sec_perim_010_app_state_async_key_func_and_backend_fail_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Cover app.state key_material/rate_limiter caching, async key_func, and backend fail modes."""
    _clear_key_env(monkeypatch)
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)

    # 1. build_rate_limiter string + settings object + valkey_client branches
    assert isinstance(build_rate_limiter("standalone"), PgRateLimiter)

    class _ProdSettings:
        deployment_mode = "production"
        valkey_url = "valkey://127.0.0.1:6379/0"

    assert isinstance(build_rate_limiter(_ProdSettings()), ValkeyRateLimiter)
    assert isinstance(
        build_rate_limiter("production", valkey_client=FakeValkey()),
        ValkeyRateLimiter,
    )

    # 2. app.state.key_material + app.state.rate_limiter + async key_func
    km = KeyMaterial(
        master_kek=b"m" * 32,
        auth_pepper=b"p" * 32,
        session_hmac_key=b"s" * 32,
    )
    app = FastAPI()
    app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
    app.state.key_material = km
    app.state.rate_limiter = ValkeyRateLimiter(FakeValkey())

    async def _async_key(req: Request) -> list[str]:
        return [req.url.path]

    dep = rate_limited(
        RateLimitPolicy(name="state_async_pol", limit=2, window_seconds=60),
        _async_key,
    )

    @app.get("/api/v1/state-async", dependencies=[Depends(dep)])
    async def state_async_route() -> dict[str, str]:
        return {"ok": "yes"}

    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        assert (await client.get("/api/v1/state-async")).status_code == 200

    # 3. Lazy limiter resolution via session_factory + backend failure open/closed
    class _BrokenLimiter:
        async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
            del policy, key
            msg = "backend down"
            raise ConnectionError(msg)

        async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
            del policy, key

    broken = _BrokenLimiter()
    for mode, expected_status in (("open", 200), ("closed", 503)):
        fail_app = FastAPI()
        fail_app.add_exception_handler(ProblemException, problem_exception_handler)  # type: ignore[arg-type]
        fail_app.state.key_material = km
        fail_app.state.settings = "standalone"
        fail_app.state.session_factory = MagicMock(engine=MagicMock())
        fail_dep = rate_limited(
            RateLimitPolicy(
                name=f"backend_{mode}",
                limit=5,
                window_seconds=60,
                fail_mode=mode,  # type: ignore[arg-type]
            ),
            lambda _req: ["sub"],
            limiter=broken,
        )

        @fail_app.get("/api/v1/fail-mode", dependencies=[Depends(fail_dep)])
        async def fail_route() -> dict[str, str]:
            return {"ok": "open"}

        async with AsyncClient(
            transport=ASGITransport(app=fail_app),
            base_url="http://testserver",
        ) as client:
            res = await client.get("/api/v1/fail-mode")
            assert res.status_code == expected_status
            if expected_status == 503:
                assert res.json()["code"] == "RATE_LIMIT_UNAVAILABLE"

    # 4. Lazy limiter caching from app.state.session_factory
    lazy_app = FastAPI()
    lazy_app.state.key_material = km
    lazy_app.state.settings = "standalone"
    lazy_app.state.session_factory = MagicMock(engine=None, _engine=None)
    lazy_dep = rate_limited(
        RateLimitPolicy(name="lazy_sf_pol", limit=5, window_seconds=60, fail_mode="open"),
        lambda _req: ["lazy"],
    )

    @lazy_app.get("/api/v1/lazy-sf", dependencies=[Depends(lazy_dep)])
    async def lazy_route() -> dict[str, str]:
        return {"ok": "lazy"}

    async with AsyncClient(
        transport=ASGITransport(app=lazy_app),
        base_url="http://testserver",
    ) as client:
        assert (await client.get("/api/v1/lazy-sf")).status_code == 200
        assert isinstance(lazy_app.state.rate_limiter, PgRateLimiter)
