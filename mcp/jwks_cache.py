# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Bounded ``kid``-keyed ES256 public key cache for zero-MASTER_KEK MCP JWT verification.

The multi-container ``mcp-server`` never holds ``MASTER_KEK``. It verifies OAuth access
tokens with public keys fetched from ``kanban-api`` ``/oauth/jwks.json`` over ``app_net``.

Rules of engagement:
    - Only ``kty == "EC"``, ``crv == "P-256"``, ES256 public keys are cached (no ``d``).
    - At most ``MAX_CACHED_KEYS`` (16) keys; entries expire after ``JWKS_TTL_S`` (300s).
    - An unknown ``kid`` triggers at most one refresh per ``REFRESH_COOLDOWN_S`` (>= 10s),
      so a flood of forged ``kid`` values cannot DoS ``kanban-api`` through this cache.
    - Fetch failures, malformed documents, and invalid entries fail closed (``None``).
    - ``jku``/``x5u``/embedded ``jwk`` are never consulted; the only key source is the
      statically configured ``kanban-api`` base URL.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import TYPE_CHECKING, Any, Final

from kanban.oauth.jwt import (
    MAX_JWT_KID_LENGTH,
    OAuthTokenError,
    import_public_jwks_key,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from joserfc.jwk import ECKey

__all__ = [
    "JWKS_TTL_S",
    "MAX_CACHED_KEYS",
    "REFRESH_COOLDOWN_S",
    "JwksKeyCache",
]

_logger: Final[logging.Logger] = logging.getLogger(__name__)

MAX_CACHED_KEYS: Final[int] = 16
JWKS_TTL_S: Final[float] = 300.0
REFRESH_COOLDOWN_S: Final[float] = 10.0


class JwksKeyCache:
    """Async, lock-guarded JWKS public key cache with TTL and refresh cooldown."""

    def __init__(
        self,
        fetcher: Callable[[], Awaitable[object]],
        *,
        ttl_s: float = JWKS_TTL_S,
        max_keys: int = MAX_CACHED_KEYS,
        refresh_cooldown_s: float = REFRESH_COOLDOWN_S,
        time_provider: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize cache with an async JWKS document fetcher."""
        self._fetcher: Final[Callable[[], Awaitable[object]]] = fetcher
        self._ttl_s: Final[float] = ttl_s
        self._max_keys: Final[int] = min(max_keys, MAX_CACHED_KEYS)
        self._cooldown_s: Final[float] = max(refresh_cooldown_s, REFRESH_COOLDOWN_S)
        self._now: Final[Callable[[], float]] = time_provider
        self._keys: dict[str, ECKey] = {}
        self._fetched_at: float | None = None
        self._last_attempt_at: float | None = None
        self._lock: Final[asyncio.Lock] = asyncio.Lock()

    def _fresh_key(self, kid: str, now: float) -> ECKey | None:
        if self._fetched_at is None or now - self._fetched_at >= self._ttl_s:
            return None
        return self._keys.get(kid)

    def _cooldown_active(self, now: float) -> bool:
        return self._last_attempt_at is not None and now - self._last_attempt_at < self._cooldown_s

    def _ingest(self, document: object) -> None:
        """Replace cached keys from a validated JWKS document (invalid entries skipped)."""
        raw_keys: Any = document.get("keys") if isinstance(document, dict) else None
        if not isinstance(raw_keys, list):
            return
        fresh: dict[str, ECKey] = {}
        for entry in raw_keys[: self._max_keys]:
            kid = entry.get("kid") if isinstance(entry, dict) else None
            if not isinstance(kid, str) or not kid or len(kid) > MAX_JWT_KID_LENGTH:
                continue
            try:
                fresh[kid] = import_public_jwks_key(entry)
            except OAuthTokenError:
                continue
        self._keys = fresh
        self._fetched_at = self._now()

    async def get_key(self, kid: str) -> ECKey | None:
        """Return the cached/refreshed public key for ``kid`` or ``None`` (fail closed)."""
        async with self._lock:
            now = self._now()
            cached = self._fresh_key(kid, now)
            if cached is not None:
                return cached
            if self._cooldown_active(now):
                return None
            self._last_attempt_at = now
            try:
                document = await self._fetcher()
            except Exception:  # noqa: BLE001  # any fetch failure must fail closed
                _logger.warning("JWKS refresh from kanban-api failed", exc_info=False)
                return None
            self._ingest(document)
            return self._fresh_key(kid, self._now())
