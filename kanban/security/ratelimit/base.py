"""Base interfaces, data structures, policy validation, and key hashing (S2.4)."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
from dataclasses import dataclass
from typing import Literal, Protocol

_POLICY_NAME_REGEX = re.compile(r"^[a-z0-9_.]{3,48}$")
_MIN_LIMIT = 1
_MAX_LIMIT = 100000
_MIN_WINDOW_SECONDS = 1
_MAX_WINDOW_SECONDS = 86400
_VALID_FAIL_MODES = ("closed", "open")


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    """Configuration contract for sliding-window rate limits.

    Validates bounds on name format, request limit, window duration, and fail mode.
    """

    name: str
    limit: int
    window_seconds: int
    fail_mode: Literal["closed", "open"] = "closed"

    def __post_init__(self) -> None:
        """Validate policy fields against specification boundaries."""
        if not _POLICY_NAME_REGEX.match(self.name):
            msg = f"Invalid policy name: {self.name!r}. Must match regex '^[a-z0-9_.]{{3,48}}$'."
            raise ValueError(msg)

        if not (_MIN_LIMIT <= self.limit <= _MAX_LIMIT):
            msg = (
                f"Invalid limit: {self.limit}. "
                f"Must be an integer between {_MIN_LIMIT} and {_MAX_LIMIT}."
            )
            raise ValueError(msg)

        if not (_MIN_WINDOW_SECONDS <= self.window_seconds <= _MAX_WINDOW_SECONDS):
            msg = (
                f"Invalid window_seconds: {self.window_seconds}. "
                f"Must be an integer between {_MIN_WINDOW_SECONDS} and {_MAX_WINDOW_SECONDS}."
            )
            raise ValueError(msg)

        if self.fail_mode not in _VALID_FAIL_MODES:
            msg = f"Invalid fail_mode: {self.fail_mode!r}. Must be one of {_VALID_FAIL_MODES}."
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Outcome of a rate limit counter inspection."""

    allowed: bool
    remaining: int
    retry_after_seconds: int


class RateLimiter(Protocol):
    """Protocol for sliding-window rate limiter backends."""

    async def hit(self, policy: RateLimitPolicy, key: bytes) -> RateLimitDecision:
        """Record a hit against a rate limit bucket and return decision."""
        ...

    async def reset(self, policy: RateLimitPolicy, key: bytes) -> None:
        """Clear rate limit counter state for the specified key."""
        ...


def _frame_part(value: str) -> bytes:
    """Encode a string part with an unambiguous byte-length prefix."""
    encoded = value.encode("utf-8")
    return f"{len(encoded)}:".encode("ascii") + encoded


def _resolve_session_hmac_env() -> str | None:
    """Return configured session HMAC key env var, preferring non-empty canonical names."""
    env_names = (
        "KANBAN_SESSION_HMAC_KEY",
        "KB_SESSION_HMAC_KEY_B64",
        "KB_SESSION_HMAC_KEY",
    )
    for name in env_names:
        val = os.environ.get(name)
        if val:
            return val
    for name in env_names:
        if name in os.environ:
            return os.environ[name]
    return None


def make_key(
    policy: RateLimitPolicy,
    *parts: str,
    session_hmac_key: bytes | None = None,
) -> bytes:
    """Compute pseudonymous HMAC-SHA256 key for a rate limit bucket.

    Derives a dedicated subkey using derive_subkey(session_hmac_key, 'ratelimit/key')
    over the unambiguously length-prefixed policy name and identifier strings.
    Raw client identifiers (IPs, emails, usernames) are never stored or logged.
    """
    from kanban.security.keys import KeyMaterialError, derive_subkey  # noqa: PLC0415

    root_key = session_hmac_key
    if root_key is None:
        try:
            from kanban.security.keys import load_key_material  # noqa: PLC0415

            root_key = load_key_material().session_hmac_key
        except (KeyMaterialError, KeyError, ValueError, OSError, RuntimeError) as err:
            # Fallback for environments or tests without a complete keyring file
            env_val = _resolve_session_hmac_env()
            if env_val is not None:
                from kanban.security.keys import _decode_b64url_key  # noqa: PLC0415

                root_key = _decode_b64url_key(env_val, "SESSION_HMAC_KEY")
            elif isinstance(err, KeyMaterialError) and (
                os.environ.get("KANBAN_KEYRING_FILE") or os.environ.get("KB_KEYRING_PATH")
            ):
                raise
            else:
                msg = (
                    "session_hmac_key must be provided either explicitly, via "
                    "load_key_material(), or in KB_SESSION_HMAC_KEY_B64 / "
                    "KANBAN_SESSION_HMAC_KEY."
                )
                raise ValueError(msg) from None

    # CASCADING CONTRACT [CRYP-03]: Frozen SESSION_HMAC_KEY HKDF purpose for rate-limit buckets.
    subkey = derive_subkey(root_key, "ratelimit/key")
    payload = b"".join(_frame_part(item) for item in (policy.name, *parts))
    return hmac.new(subkey, payload, hashlib.sha256).digest()


OAUTH_REGISTER_IP = RateLimitPolicy(
    name="oauth_register_ip",
    limit=100,
    window_seconds=3600,
    fail_mode="closed",
)

OAUTH_DEVICE_AUTHORIZE_IP = RateLimitPolicy(
    name="oauth_device_authorize_ip",
    limit=30,
    window_seconds=300,
    fail_mode="closed",
)

OAUTH_DEVICE_VERIFY_IP = RateLimitPolicy(
    name="oauth_device_verify_ip",
    limit=5,
    window_seconds=300,
    fail_mode="closed",
)

OAUTH_TOKEN_IP = RateLimitPolicy(
    name="oauth_token_ip",
    limit=120,
    window_seconds=60,
    fail_mode="closed",
)

OAUTH_REVOKE_IP = RateLimitPolicy(
    name="oauth_revoke_ip",
    limit=60,
    window_seconds=60,
    fail_mode="closed",
)
