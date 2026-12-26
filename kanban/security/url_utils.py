# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Pure-stdlib URL hostname extraction and matching utilities."""

from __future__ import annotations

import urllib.parse
from typing import Final

__all__ = [
    "extract_url_hostname",
    "url_matches_host",
]

_ASCII_SPACE_ORD: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F


def extract_url_hostname(
    url: object,
    *,
    allowed_schemes: frozenset[str] = frozenset({"http", "https"}),
) -> str | None:
    """Extract and normalize the hostname from a URL, failing closed on invalid inputs."""
    if not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(
        ord(ch) < _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in cleaned
    ):
        return None

    try:
        parsed = urllib.parse.urlsplit(cleaned)
        _ = parsed.port
    except ValueError:
        return None

    if (
        "\\" in parsed.netloc
        or any(ch.isspace() for ch in parsed.netloc)
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None

    norm_schemes = frozenset(s.strip().lower() for s in allowed_schemes)
    scheme = parsed.scheme.lower()
    raw_host = parsed.hostname
    if not scheme or scheme not in norm_schemes or not raw_host:
        return None

    hostname = raw_host.rstrip(".").strip("[]").lower().rstrip(".")
    return hostname or None


def url_matches_host(
    url: object,
    host: str,
    *,
    allow_subdomains: bool = False,
    allowed_schemes: frozenset[str] = frozenset({"http", "https"}),
) -> bool:
    """Return True if url's validated hostname matches host (or a subdomain if enabled)."""
    target = host.strip().rstrip(".").strip("[]").lower().rstrip(".")
    if not target:
        return False

    extracted = extract_url_hostname(url, allowed_schemes=allowed_schemes)
    if extracted is None:
        return False
    if extracted == target:
        return True
    return allow_subdomains and extracted.endswith(f".{target}")
