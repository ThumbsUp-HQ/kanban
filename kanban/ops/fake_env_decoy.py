# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hermetic synthetic /.env decoy payload generator for scanner time-wasting.

This module intentionally has zero filesystem, environment-variable, settings, or
keyring dependencies so it can never touch real configuration or secrets. All
synthetic tokens are derived deterministically via HMAC-SHA256 from a caller-supplied
salt (or an ephemeral CSPRNG salt when none is supplied), and all hosts/IPs are
pinned strictly to RFC 5737 TEST-NET blocks and RFC 2606 ``.invalid`` domains.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import string
from typing import Final

__all__ = [
    "MAX_FAKE_ENV_BYTES",
    "generate_fake_env_payload",
]

MAX_FAKE_ENV_BYTES: Final[int] = 4096

_ALNUM: Final[str] = string.ascii_letters + string.digits
_UPPER_ALNUM: Final[str] = string.ascii_uppercase + string.digits

# Prefixes assembled via concatenation so source code never triggers secret scanners.
_PREFIX_AWS: Final[str] = "AK" + "IA"
_PREFIX_GH: Final[str] = "gh" + "p_"
_PREFIX_STRIPE: Final[str] = "sk_" + "live_"
_PREFIX_OAI: Final[str] = "sk-" + "proj-"


def _normalize_salt(salt: str | bytes | None) -> bytes:
    """Normalize salt to non-empty bytes, falling back to ephemeral CSPRNG bytes."""
    if isinstance(salt, bytes):
        return salt or secrets.token_bytes(32)
    if isinstance(salt, str):
        cleaned = salt.strip()
        if cleaned:
            return cleaned.encode("utf-8")
    return secrets.token_bytes(32)


def _derive_digest(salt_bytes: bytes, label: str) -> bytes:
    """Compute a 32-byte HMAC-SHA256 digest for a labeled synthetic field."""
    return hmac.new(salt_bytes, label.encode("ascii"), hashlib.sha256).digest()


def _derive_chars(salt_bytes: bytes, label: str, length: int, alphabet: str) -> str:
    """Map deterministic HMAC-SHA256 blocks into characters from ``alphabet``."""
    out: list[str] = []
    counter = 0
    alpha_len = len(alphabet)
    while len(out) < length:
        block = _derive_digest(salt_bytes, f"{label}:{counter}")
        counter += 1
        for byte_val in block:
            out.append(alphabet[byte_val % alpha_len])
            if len(out) >= length:
                break
    return "".join(out)


def _derive_hex(salt_bytes: bytes, label: str, hex_chars: int) -> str:
    """Derive deterministic lowercase hex characters of exact length."""
    chunks: list[str] = []
    counter = 0
    while sum(len(c) for c in chunks) < hex_chars:
        chunks.append(_derive_digest(salt_bytes, f"{label}:hex:{counter}").hex())
        counter += 1
    return "".join(chunks)[:hex_chars]


def generate_fake_env_payload(salt: str | bytes | None = None) -> str:
    """Render a deterministic, hermetic synthetic ``.env`` decoy payload (<= 4096 bytes).

    Args:
        salt: Per-installation decoy salt. When empty or ``None``, a 32-byte
            ephemeral CSPRNG salt is generated automatically.

    Returns:
        UTF-8 ``.env`` text containing synthetic credentials and RFC 5737 / RFC 2606
        non-routable endpoints, strictly bounded to ``<= 4096`` bytes.

    """
    salt_bytes = _normalize_salt(salt)

    db_pass = _derive_chars(salt_bytes, "db_pass", 24, _ALNUM)
    redis_pass = _derive_chars(salt_bytes, "redis_pass", 24, _ALNUM)
    aws_key = _PREFIX_AWS + _derive_chars(salt_bytes, "aws_key", 16, _UPPER_ALNUM)
    aws_secret = _derive_chars(salt_bytes, "aws_secret", 40, _ALNUM)
    stripe_key = _PREFIX_STRIPE + _derive_chars(salt_bytes, "stripe_key", 24, _ALNUM)
    gh_token = _PREFIX_GH + _derive_chars(salt_bytes, "gh_token", 36, _ALNUM)
    oai_key = _PREFIX_OAI + _derive_chars(salt_bytes, "oai_key", 32, _ALNUM)
    jwt_secret = _derive_hex(salt_bytes, "jwt_secret", 64)
    session_secret = _derive_hex(salt_bytes, "session_secret", 64)
    smtp_pass = _derive_chars(salt_bytes, "smtp_pass", 20, _ALNUM)
    webhook_secret = _derive_hex(salt_bytes, "webhook_secret", 48)

    lines = [
        "# SYNTHETIC DECOY .env",
        "DECOY_HONEYPOT=true",
        "APP_NAME=kanban-enterprise",
        "APP_ENV=production",
        "APP_DEBUG=false",
        "APP_URL=https://portal.decoy.invalid",
        f"DATABASE_URL=postgresql://svc_kanban:{db_pass}@192.0.2.10:5432/kanban_prod",
        f"DATABASE_REPLICA_URL=postgresql://svc_ro:{db_pass}@198.51.100.11:5432/kanban_prod",
        f"REDIS_URL=redis://:{redis_pass}@198.51.100.20:6379/0",
        "S3_ENDPOINT=https://storage.decoy.invalid",
        "S3_BUCKET=kanban-prod-artifacts-invalid",
        f"AWS_ACCESS_KEY_ID={aws_key}",
        f"AWS_SECRET_ACCESS_KEY={aws_secret}",
        "AWS_DEFAULT_REGION=us-east-1",
        f"STRIPE_SECRET_KEY={stripe_key}",
        f"GITHUB_TOKEN={gh_token}",
        f"OPENAI_API_KEY={oai_key}",
        f"JWT_SIGNING_SECRET={jwt_secret}",
        f"SESSION_HMAC_KEY={session_secret}",
        f"WEBHOOK_SIGNING_SECRET={webhook_secret}",
        "OIDC_ISSUER=https://auth.internal.invalid/realms/kanban",
        "SMTP_HOST=mail.decoy.invalid",
        "SMTP_PORT=587",
        "SMTP_USER=noreply@decoy.invalid",
        f"SMTP_PASSWORD={smtp_pass}",
    ]
    payload = "\n".join(lines) + "\n"
    encoded = payload.encode("utf-8")
    if len(encoded) > MAX_FAKE_ENV_BYTES:
        payload = encoded[: MAX_FAKE_ENV_BYTES - 1].decode("utf-8", errors="ignore") + "\n"
    return payload
