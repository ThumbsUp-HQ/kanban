"""PostgreSQL sliding-window rate limiter implementation (S2.2, S2.4)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from sqlalchemy import text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    create_async_engine,
)

from kanban.security.ratelimit.base import RateLimitDecision, RateLimitPolicy

if TYPE_CHECKING:
    from datetime import datetime


_KEY_LENGTH = 32


class PgRateLimiter:
    """PostgreSQL-backed rate limiter executing kb_infra.rate_limit_hit."""

    def __init__(
        self,
        engine_or_session: AsyncEngine | AsyncConnection | AsyncSession | str | None = None,
        *,
        engine: AsyncEngine | AsyncConnection | None = None,
        session: AsyncSession | None = None,
    ) -> None:
        """Initialize PostgreSQL rate limiter with engine, session, or connection string."""
        self._engine: AsyncEngine | AsyncConnection | None = None
        self._session: AsyncSession | None = None
        self._owns_engine: bool = False

        if isinstance(engine_or_session, (AsyncEngine, AsyncConnection)):
            self._engine = engine_or_session
        elif isinstance(engine_or_session, AsyncSession):
            self._session = engine_or_session
        elif isinstance(engine_or_session, str):
            self._engine = create_async_engine(engine_or_session)
            self._owns_engine = True

        if engine is not None:
            self._engine = engine
            self._owns_engine = False
        if session is not None:
            self._session = session

    def _get_engine(self) -> AsyncEngine:
        """Resolve or lazily initialize the AsyncEngine."""
        if isinstance(self._engine, AsyncEngine):
            return self._engine

        dsn = (
            os.environ.get("KANBAN_DATABASE_URL")
            or os.environ.get("KB_DATABASE_URL")
            or os.environ.get("DATABASE_URL")
        )
        if dsn:
            new_eng = create_async_engine(dsn)
            self._engine = new_eng
            self._owns_engine = True
            return new_eng

        raw_mode = (
            os.environ.get("KANBAN_DEPLOYMENT_MODE")
            or os.environ.get("KB_DEPLOYMENT_MODE")
            or "production"
        )
        deployment_mode = raw_mode.strip().lower()
        test_socket_dir = os.environ.get("KB_TEST_PGHOST", "").strip()
        if deployment_mode != "production" and test_socket_dir:
            user = os.environ.get("KB_TEST_PGUSER", "kanban_test")
            default_dsn = URL.create(
                drivername="postgresql+asyncpg",
                username=user,
                password=os.environ.get("PGPASSWORD", "") or None,
                database="postgres",
                query={"host": test_socket_dir},
            ).render_as_string(hide_password=False)
            new_eng = create_async_engine(default_dsn)
            self._engine = new_eng
            self._owns_engine = True
            return new_eng

        msg = (
            "PgRateLimiter requires a shared AsyncEngine, AsyncSession, or database URL "
            "(KANBAN_DATABASE_URL, KB_DATABASE_URL, or DATABASE_URL); "
            "implicit /tmp/kb-pgsock fallback is disabled"
        )
        raise RuntimeError(msg)

    async def close(self) -> None:
        """Dispose lazily created AsyncEngine if owned by this limiter."""
        if getattr(self, "_owns_engine", False) and isinstance(self._engine, AsyncEngine):
            engine = self._engine
            self._engine = None
            self._owns_engine = False
            await engine.dispose()

    async def hit(
        self,
        policy: RateLimitPolicy,
        key: bytes,
        now: datetime | None = None,
    ) -> RateLimitDecision:
        """Record hit against PostgreSQL bucket and return decision."""
        if len(key) != _KEY_LENGTH:
            msg = f"Rate limit key must be exactly {_KEY_LENGTH} bytes (got {len(key)})"
            raise ValueError(msg)

        if now is not None:
            stmt = text(
                "SELECT allowed, remaining, retry_after "
                "FROM kb_infra.rate_limit_hit(:policy, :key, :limit, :window_s, :now)"
            )
            params = {
                "policy": policy.name,
                "key": key,
                "limit": policy.limit,
                "window_s": policy.window_seconds,
                "now": now,
            }
        else:
            stmt = text(
                "SELECT allowed, remaining, retry_after "
                "FROM kb_infra.rate_limit_hit(:policy, :key, :limit, :window_s)"
            )
            params = {
                "policy": policy.name,
                "key": key,
                "limit": policy.limit,
                "window_s": policy.window_seconds,
            }

        if self._session is not None:
            res = await self._session.execute(stmt, params)
        elif isinstance(self._engine, AsyncConnection):
            res = await self._engine.execute(stmt, params)
        else:
            eng = self._get_engine()
            async with eng.begin() as conn:
                res = await conn.execute(stmt, params)

        row = res.one()
        return RateLimitDecision(
            allowed=bool(row[0]),
            remaining=int(row[1]),
            retry_after_seconds=int(row[2]),
        )

    async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
        """Reset rate limit bucket in PostgreSQL."""
        if len(key) != _KEY_LENGTH:
            msg = f"Rate limit key must be exactly {_KEY_LENGTH} bytes (got {len(key)})"
            raise ValueError(msg)

        stmt = text("SELECT kb_infra.rate_limit_reset(:policy, :key)")
        params = {"policy": policy.name, "key": key}

        if self._session is not None:
            await self._session.execute(stmt, params)
        elif isinstance(self._engine, AsyncConnection):
            await self._engine.execute(stmt, params)
        else:
            eng = self._get_engine()
            async with eng.begin() as conn:
                await conn.execute(stmt, params)
