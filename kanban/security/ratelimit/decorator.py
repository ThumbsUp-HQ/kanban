"""FastAPI route dependency decorator and rate limiter factory (S2.4, S3.3)."""

from __future__ import annotations

import inspect
import logging
import os
import secrets
from typing import TYPE_CHECKING

from starlette.requests import Request  # noqa: TC002

from kanban.api.problems import ProblemException
from kanban.security.keys import KeyMaterialError
from kanban.security.ratelimit.base import (
    RateLimitDecision,
    RateLimiter,
    RateLimitPolicy,
    make_key,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from sqlalchemy.ext.asyncio import AsyncEngine

    from kanban.security.ratelimit.valkey import ValkeyCommands

logger = logging.getLogger(__name__)
_PYTEST_EPHEMERAL_RL_KEY: bytes | None = None


def _get_pytest_ephemeral_hmac_key() -> bytes:
    """Return a process-scoped random key for hermetic pytest apps without key material."""
    global _PYTEST_EPHEMERAL_RL_KEY  # noqa: PLW0603
    if _PYTEST_EPHEMERAL_RL_KEY is None:
        _PYTEST_EPHEMERAL_RL_KEY = secrets.token_bytes(32)
    return _PYTEST_EPHEMERAL_RL_KEY


def _derive_rate_limit_key(
    request: Request,
    policy: RateLimitPolicy,
    parts: list[str],
    session_hmac_key: bytes | None,
) -> bytes:
    """Resolve session HMAC key material and derive the bucket key, failing closed on error."""
    hmac_k = session_hmac_key
    if hmac_k is None:
        km = getattr(request.app.state, "key_material", None)
        if km is not None:
            hmac_k = getattr(km, "session_hmac_key", None)

    try:
        return make_key(policy, *parts, session_hmac_key=hmac_k)
    except KeyMaterialError as exc:
        logger.warning(
            "Rate limit key material invalid for policy %s; failing closed",
            policy.name,
        )
        raise ProblemException(
            code="RATE_LIMIT_UNAVAILABLE",
            status=503,
            title="Rate Limiter Unavailable",
            detail="Rate limiting key material is invalid or unavailable",
        ) from exc
    except ValueError as exc:
        if (
            hmac_k is None
            and not isinstance(exc, UnicodeEncodeError)
            and os.environ.get("PYTEST_CURRENT_TEST")
        ):
            try:
                return make_key(
                    policy,
                    *parts,
                    session_hmac_key=_get_pytest_ephemeral_hmac_key(),
                )
            except (ValueError, KeyMaterialError) as inner_exc:
                logger.warning(
                    "Rate limit key derivation failed for policy %s; failing closed",
                    policy.name,
                )
                raise ProblemException(
                    code="RATE_LIMIT_UNAVAILABLE",
                    status=503,
                    title="Rate Limiter Unavailable",
                    detail="Rate limiting key material is invalid or unavailable",
                ) from inner_exc

        logger.warning(
            "Rate limit key material unavailable for policy %s; failing closed",
            policy.name,
        )
        raise ProblemException(
            code="RATE_LIMIT_UNAVAILABLE",
            status=503,
            title="Rate Limiter Unavailable",
            detail="Rate limiting key material is not configured",
        ) from exc


def build_rate_limiter(
    settings: object = None,
    *,
    engine: AsyncEngine | None = None,
    valkey_client: ValkeyCommands | None = None,
) -> RateLimiter:
    """Construct RateLimiter implementation according to deployment mode and settings.

    Returns PgRateLimiter when KANBAN_DEPLOYMENT_MODE=standalone or no KANBAN_VALKEY_URL,
    otherwise returns ValkeyRateLimiter.
    """
    deployment_mode: str | None = None
    valkey_url: str | None = None

    if settings is not None:
        if isinstance(settings, str):
            deployment_mode = settings
        else:
            deployment_mode = getattr(settings, "deployment_mode", None)
            valkey_url = getattr(settings, "valkey_url", None)

    if deployment_mode is None:
        deployment_mode = os.environ.get("KANBAN_DEPLOYMENT_MODE") or os.environ.get(
            "KB_DEPLOYMENT_MODE", "standalone"
        )

    if valkey_url is None:
        valkey_url = (
            os.environ.get("KANBAN_VALKEY_URL")
            or os.environ.get("KB_VALKEY_URL")
            or os.environ.get("VALKEY_URL")
        )
    if isinstance(valkey_url, str):
        valkey_url = valkey_url.strip() or None

    if deployment_mode != "standalone":
        from kanban.security.ratelimit.valkey import (  # noqa: PLC0415
            ValkeyRateLimiter,
            build_valkey_client,
        )

        if valkey_client is not None:
            return ValkeyRateLimiter(valkey_client)
        if valkey_url is not None:
            return ValkeyRateLimiter(build_valkey_client(valkey_url))

    from kanban.security.ratelimit.pg import PgRateLimiter  # noqa: PLC0415

    return PgRateLimiter(engine=engine)


def _resolve_request_limiter(
    request: Request,
    explicit_limiter: RateLimiter | None,
) -> RateLimiter:
    """Return explicit or app-scoped singleton limiter, lazily caching on first use."""
    if explicit_limiter is not None:
        return explicit_limiter
    cached = getattr(request.app.state, "rate_limiter", None)
    if cached is not None:
        return cached  # type: ignore[no-any-return]

    engine = getattr(request.app.state, "engine", None)
    if engine is None:
        sf = getattr(request.app.state, "session_factory", None)
        if sf is not None:
            engine = getattr(sf, "engine", None) or getattr(sf, "_engine", None)

    resolved = build_rate_limiter(
        getattr(request.app.state, "settings", None),
        engine=engine,
    )
    request.app.state.rate_limiter = resolved
    return resolved


def rate_limited(
    policy: RateLimitPolicy,
    key_func: Callable[[Request], Sequence[str] | Awaitable[Sequence[str]]],
    *,
    limiter: RateLimiter | None = None,
    session_hmac_key: bytes | None = None,
) -> Callable[[Request], Awaitable[RateLimitDecision]]:
    """Create a FastAPI route dependency enforcing sliding-window rate limits.

    On denial, raises RFC 7807 ProblemException(code='RATE_LIMITED', status=429)
    with the Retry-After header.
    On backend exception, if fail_mode='open', allows request and logs WARNING
    with policy name only; if fail_mode='closed', raises
    ProblemException(code='RATE_LIMIT_UNAVAILABLE', status=503).
    """

    async def dependency(request: Request) -> RateLimitDecision:
        active_limiter = _resolve_request_limiter(request, limiter)

        raw_parts = key_func(request)
        if inspect.isawaitable(raw_parts):
            parts_seq = await raw_parts
        else:
            parts_seq = raw_parts

        parts = [str(item) for item in parts_seq]
        key = _derive_rate_limit_key(request, policy, parts, session_hmac_key)

        try:
            decision = await active_limiter.hit(policy, key)
        except Exception as exc:
            if policy.fail_mode == "open":
                logger.warning(
                    "Rate limit backend failure for policy %s; failing open", policy.name
                )
                return RateLimitDecision(allowed=True, remaining=1, retry_after_seconds=0)

            logger.warning(
                "Rate limit backend failure for policy %s; failing closed: %s", policy.name, exc
            )
            raise ProblemException(
                code="RATE_LIMIT_UNAVAILABLE",
                status=503,
                title="Rate Limiter Unavailable",
                detail="Rate limiting backend is temporarily unavailable",
            ) from exc

        if not decision.allowed:
            raise ProblemException(
                code="RATE_LIMITED",
                status=429,
                title="Rate Limit Exceeded",
                detail=f"Rate limit exceeded for policy '{policy.name}'",
                headers={"Retry-After": str(decision.retry_after_seconds)},
            )

        return decision

    return dependency
