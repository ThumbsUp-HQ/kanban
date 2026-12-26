# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Pure-stdlib public-origin validation helpers shared by kanban settings and the MCP gateway.

Rules of engagement:
    - No I/O, no database access, no third-party imports: safe for ``mcp`` to import without
      transitively reaching ``database`` through ``kanban.settings``.
    - ``kanban.settings`` re-exports every public name here for backward compatibility.
    - All functions fail closed with ``ValueError`` on control characters, UTF-16 surrogates,
      userinfo, paths, bad ports, or invalid hostnames.
"""

from __future__ import annotations

import ipaddress
import json
import os
from typing import Final
from urllib.parse import urlsplit

__all__ = [
    "normalize_public_origin",
    "parse_extra_public_origins_env",
    "parse_extra_public_origins_raw",
    "reject_control_or_surrogate_chars",
]

_ASCII_CONTROL_LIMIT: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_UTF16_SURROGATE_START: Final[int] = 0xD800
_UTF16_SURROGATE_END: Final[int] = 0xDFFF
_MAX_TCP_PORT: Final[int] = 65535
_FORBIDDEN_ORIGIN_CHARS: Final[frozenset[str]] = frozenset(
    {";", '"', "'", "*", "@", "\\", "?", "#"}
)


def reject_control_or_surrogate_chars(value: str, field_name: str) -> None:
    """Reject ASCII control characters, DEL, and UTF-16 surrogates in config strings."""
    for ch in value:
        code = ord(ch)
        if (
            code < _ASCII_CONTROL_LIMIT
            or code == _ASCII_DEL
            or _UTF16_SURROGATE_START <= code <= _UTF16_SURROGATE_END
        ):
            msg = f"{field_name} contains forbidden control character or UTF-16 surrogate"
            raise ValueError(msg)


def _normalize_origin_host(raw_host: str, field_name: str) -> str:
    """Normalize IPv4, IPv6, or IDNA DNS hostname for canonical origin matching."""
    host = raw_host.strip()
    if not host:
        msg = f"{field_name} is missing a hostname"
        raise ValueError(msg)
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return f"[{ip_obj.compressed}]" if ip_obj.version == 6 else ip_obj.compressed  # noqa: PLR2004
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        msg = f"{field_name} contains invalid IDNA hostname: {raw_host!r}"
        raise ValueError(msg) from exc
    if (
        not ascii_host
        or ascii_host.startswith(".")
        or ascii_host.endswith(".")
        or ".." in ascii_host
    ):
        msg = f"{field_name} contains invalid hostname: {raw_host!r}"
        raise ValueError(msg)
    return ascii_host


def normalize_public_origin(
    raw: str,
    *,
    field_name: str = "extra_public_origins",
) -> tuple[str, str, int | None, str]:
    """Validate and canonicalize a public origin into (scheme, host, explicit_port, origin)."""
    candidate = raw.strip()
    if not candidate:
        msg = f"{field_name} contains an empty origin"
        raise ValueError(msg)
    reject_control_or_surrogate_chars(candidate, field_name)
    if any(ch.isspace() or ch in _FORBIDDEN_ORIGIN_CHARS for ch in candidate):
        msg = f"{field_name} contains forbidden whitespace or punctuation: {candidate!r}"
        raise ValueError(msg)

    parsed = urlsplit(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        msg = f"{field_name} must use http:// or https:// scheme: {candidate!r}"
        raise ValueError(msg)
    if parsed.username is not None or parsed.password is not None:
        msg = f"{field_name} must not contain userinfo: {candidate!r}"
        raise ValueError(msg)
    if parsed.path or parsed.query or parsed.fragment:
        msg = f"{field_name} must be a bare origin with no path, query, or fragment: {candidate!r}"
        raise ValueError(msg)
    try:
        port = parsed.port
    except ValueError as exc:
        msg = f"{field_name} contains invalid port: {candidate!r}"
        raise ValueError(msg) from exc
    if port is not None and not (1 <= port <= _MAX_TCP_PORT):
        msg = f"{field_name} port out of range (1..65535): {port}"
        raise ValueError(msg)
    if not parsed.hostname:
        msg = f"{field_name} is missing a hostname: {candidate!r}"
        raise ValueError(msg)

    norm_host = _normalize_origin_host(parsed.hostname, field_name)
    default_port = 443 if scheme == "https" else 80
    explicit_port = None if port in (None, default_port) else port
    authority = f"{norm_host}:{explicit_port}" if explicit_port is not None else norm_host
    return scheme, norm_host, explicit_port, f"{scheme}://{authority}"


def parse_extra_public_origins_raw(
    value: object,
    *,
    field_name: str = "extra_public_origins",
) -> tuple[str, ...]:
    """Parse comma-separated, JSON-array, or iterable extra public origins into canonical tuple."""
    if value is None:
        return ()
    raw_items: list[str]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ()
        if text.startswith("["):
            try:
                decoded = json.loads(text)
            except json.JSONDecodeError as exc:
                msg = f"{field_name} JSON array is malformed"
                raise ValueError(msg) from exc
            if not isinstance(decoded, list):
                msg = f"{field_name} JSON value must be a list of origin strings"
                raise ValueError(msg)
            raw_items = [str(item) for item in decoded]
        else:
            raw_items = [part.strip() for part in text.split(",") if part.strip()]
    elif isinstance(value, (list, tuple, set, frozenset)):
        raw_items = [str(item) for item in value]
    else:
        msg = f"{field_name} must be a comma-separated string, JSON list, or sequence"
        raise TypeError(msg)

    deduped: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        _, _, _, canonical = normalize_public_origin(item, field_name=field_name)
        if canonical not in seen:
            seen.add(canonical)
            deduped.append(canonical)
    return tuple(deduped)


def parse_extra_public_origins_env(settings: object | None = None) -> tuple[str, ...]:
    """Resolve canonical extra public origins from env vars or a Settings-like object."""
    for env_key in ("KB_EXTRA_PUBLIC_ORIGINS", "KANBAN_EXTRA_PUBLIC_ORIGINS"):
        raw = os.environ.get(env_key)
        if raw is not None and raw.strip():
            try:
                return parse_extra_public_origins_raw(raw, field_name=env_key)
            except ValueError:
                return ()
    if settings is not None:
        extra = getattr(settings, "extra_public_origins", None)
        if isinstance(extra, tuple):
            return extra
        if isinstance(extra, (list, set, frozenset, str)) and extra:
            try:
                return parse_extra_public_origins_raw(extra)
            except ValueError:
                return ()
    return ()
