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
import math
import time
from collections import OrderedDict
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
_MAX_NEGATIVE_KIDS: Final[int] = 256
_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_C1_CTRL_MIN: Final[int] = 0x80
_C1_CTRL_MAX: Final[int] = 0x9F
_SURROGATE_MIN: Final[int] = 0xD800
_SURROGATE_MAX: Final[int] = 0xDFFF


def _validated_kid(kid: object) -> str | None:
    """Return kid if it is a bounded printable non-empty string, else None."""
    if not isinstance(kid, str) or not kid or len(kid) > MAX_JWT_KID_LENGTH:
        return None
    for ch in kid:
        cp = ord(ch)
        if (
            cp < _ASCII_CTRL_MAX
            or cp == _ASCII_DEL
            or _C1_CTRL_MIN <= cp <= _C1_CTRL_MAX
            or _SURROGATE_MIN <= cp <= _SURROGATE_MAX
        ):
            return None
    return kid


def _scan_duplicate_kids(raw_keys: list[Any]) -> set[str]:
    """Scan all JWKS key entries and return the set of duplicate validated kid values."""
    seen_kids: set[str] = set()
    duplicate_kids: set[str] = set()
    for entry in raw_keys:
        kid = _validated_kid(entry.get("kid") if isinstance(entry, dict) else None)
        if kid is None:
            continue
        if kid in seen_kids:
            duplicate_kids.add(kid)
        else:
            seen_kids.add(kid)
    for dup_k in duplicate_kids:
        _logger.warning("Duplicate kid %r rejected from JWKS payload", dup_k)
    return duplicate_kids


def _validate_finite_seconds(value: object, *, label: str) -> float:
    """Validate a finite numeric duration in seconds (rejecting bool/NaN/inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        msg = f"{label} must be a finite number"
        raise ValueError(msg)
    return float(value)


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
        ttl_val = _validate_finite_seconds(ttl_s, label="ttl_s")
        cooldown_val = _validate_finite_seconds(refresh_cooldown_s, label="refresh_cooldown_s")
        if isinstance(max_keys, bool) or not isinstance(max_keys, int):
            msg = "max_keys must be an integer"
            raise TypeError(msg)
        self._fetcher: Final[Callable[[], Awaitable[object]]] = fetcher
        self._ttl_s: Final[float] = max(ttl_val, 1.0)
        self._max_keys: Final[int] = max(1, min(max_keys, MAX_CACHED_KEYS))
        self._cooldown_s: Final[float] = max(cooldown_val, REFRESH_COOLDOWN_S)
        self._now: Final[Callable[[], float]] = time_provider
        self._keys: dict[str, ECKey] = {}
        self._fetched_at: float | None = None
        self._last_unknown_refresh_at: float | None = None
        self._last_error_at: float | None = None
        self._negative_kids: OrderedDict[str, float] = OrderedDict()
        self._lock: Final[asyncio.Lock] = asyncio.Lock()

    def _fresh_key(self, kid: str, now: float) -> ECKey | None:
        if self._fetched_at is None or now - self._fetched_at >= self._ttl_s:
            return None
        return self._keys.get(kid)

    def _cooldown_active(self, now: float, *, is_known_expired: bool) -> bool:
        if self._last_error_at is not None and now - self._last_error_at < self._cooldown_s:
            return True
        if is_known_expired:
            return False
        return (
            self._last_unknown_refresh_at is not None
            and now - self._last_unknown_refresh_at < self._cooldown_s
        )

    def _is_negatively_cached(self, kid: str, now: float) -> bool:
        ts = self._negative_kids.get(kid)
        if ts is None:
            return False
        if now - ts >= self._cooldown_s:
            self._negative_kids.pop(kid, None)
            return False
        return True

    def _record_negative_kid(self, kid: str, now: float) -> None:
        if kid in self._negative_kids:
            self._negative_kids.move_to_end(kid)
        elif len(self._negative_kids) >= _MAX_NEGATIVE_KIDS:
            self._negative_kids.popitem(last=False)
        self._negative_kids[kid] = now

    def _ingest(self, document: object) -> bool:
        """Replace cached keys from a validated JWKS document.

        Refuses empty/all-invalid documents so last-known-good keys are never wiped,
        and rejects duplicate ``kid`` entries across the entire ``keys`` list.
        """
        raw_keys: Any = document.get("keys") if isinstance(document, dict) else None
        if not isinstance(raw_keys, list) or not raw_keys:
            return False
        duplicate_kids = _scan_duplicate_kids(raw_keys)

        fresh: dict[str, ECKey] = {}
        for entry in raw_keys:
            if len(fresh) >= self._max_keys:
                break
            if not isinstance(entry, dict):
                continue
            kid = _validated_kid(entry.get("kid"))
            if kid is None or kid in duplicate_kids:
                continue
            try:
                fresh[kid] = import_public_jwks_key(entry)
            except OAuthTokenError:
                continue
        if not fresh:
            _logger.warning("Refusing empty or invalid JWKS payload; preserving cached keys")
            return False
        now = self._now()
        self._keys = fresh
        self._fetched_at = now
        for k in fresh:
            self._negative_kids.pop(k, None)
        for dup_k in duplicate_kids:
            self._record_negative_kid(dup_k, now)
        return True

    async def _refresh_and_lookup(self, kid: str) -> ECKey | None:
        """Fetch JWKS under lock, ingest safely, and return matching key or None."""
        try:
            document = await self._fetcher()
        except Exception:  # noqa: BLE001  # any fetch failure must fail closed
            self._last_error_at = self._now()
            _logger.warning("JWKS refresh from kanban-api failed", exc_info=False)
            return None
        ingested = self._ingest(document)
        after_now = self._now()
        if not ingested:
            self._last_error_at = after_now
            return None
        self._last_error_at = None
        result = self._fresh_key(kid, after_now)
        if result is None:
            self._last_unknown_refresh_at = after_now
            self._record_negative_kid(kid, after_now)
        return result

    async def get_key(self, kid: str) -> ECKey | None:
        """Return the cached/refreshed public key for ``kid`` or ``None`` (fail closed)."""
        clean_kid = _validated_kid(kid)
        if clean_kid is None:
            return None
        async with self._lock:
            now = self._now()
            cached = self._fresh_key(clean_kid, now)
            if cached is not None:
                return cached
            is_known_expired = clean_kid in self._keys
            blocked = (
                not is_known_expired and self._is_negatively_cached(clean_kid, now)
            ) or self._cooldown_active(now, is_known_expired=is_known_expired)
            if blocked:
                return None
            return await self._refresh_and_lookup(clean_kid)
