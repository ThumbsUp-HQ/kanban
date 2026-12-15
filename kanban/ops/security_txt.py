# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Hardened RFC 9116 /.well-known/security.txt renderer and FastAPI route."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final
from urllib.parse import urlparse

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import PlainTextResponse

from kanban.api.problems import ProblemException
from kanban.settings import Settings, get_settings, reject_control_or_surrogate_chars

if TYPE_CHECKING:
    from starlette.responses import Response

__all__ = [
    "SECURITY_TXT_CACHE_CONTROL",
    "SECURITY_TXT_PATH",
    "SECURITY_TXT_POLICY_URL",
    "SECURITY_TXT_PREFERRED_LANGUAGES",
    "mount_security_txt_route",
    "render_security_txt",
]

SECURITY_TXT_PATH: Final[str] = "/.well-known/security.txt"
SECURITY_TXT_CACHE_CONTROL: Final[str] = "public, max-age=86400"
SECURITY_TXT_PREFERRED_LANGUAGES: Final[str] = "en"
SECURITY_TXT_POLICY_URL: Final[str] = "https://github.com/ThumbsUp-HQ/kanban/blob/main/SECURITY.md"

_MAX_CONTACT_LEN: Final[int] = 256
_EXPIRES_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _assert_safe_directive_value(value: str, field_name: str) -> str:
    """Reject CR, LF, NUL, control characters, surrogates, and internal whitespace."""
    reject_control_or_surrogate_chars(value, field_name)
    cleaned = value.strip(" ")
    if not cleaned or any(ch.isspace() for ch in cleaned):
        msg = f"{field_name} must be non-empty and contain no whitespace"
        raise ValueError(msg)
    return cleaned


def _validated_contact(raw_contact: str) -> str:
    """Defense-in-depth validation of Contact directive value against CRLF and bad schemes."""
    contact = _assert_safe_directive_value(raw_contact, "security_contact")
    if len(contact) > _MAX_CONTACT_LEN:
        msg = f"security_contact exceeds {_MAX_CONTACT_LEN} characters"
        raise ValueError(msg)
    parsed = urlparse(contact)
    if parsed.scheme.lower() not in ("mailto", "https"):
        msg = f"Unsupported security_contact scheme: {parsed.scheme!r}"
        raise ValueError(msg)
    return contact


def _validated_expires(raw_expires: str) -> str:
    """Defense-in-depth validation of Expires directive value against RFC 3339 UTC."""
    expires = _assert_safe_directive_value(raw_expires, "security_expires")
    if not _EXPIRES_RE.fullmatch(expires):
        msg = "security_expires must use strict RFC 3339 UTC format YYYY-MM-DDTHH:MM:SSZ"
        raise ValueError(msg)
    datetime.strptime(expires, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return expires


def _resolve_canonical_url(raw_origin: str) -> str | None:
    """Return HTTPS Canonical URL from configured effective_origin, or None for non-HTTPS."""
    origin = _assert_safe_directive_value(raw_origin, "effective_origin").rstrip("/")
    if not origin.lower().startswith("https://"):
        return None
    parsed = urlparse(origin)
    if (
        parsed.scheme.lower() != "https"
        or not parsed.netloc
        or not parsed.hostname
        or parsed.path
        or parsed.params
        or parsed.query
        or parsed.fragment
    ):
        return None
    normalized_origin = f"https://{parsed.netloc}"
    return f"{normalized_origin}{SECURITY_TXT_PATH}"


def render_security_txt(settings: Settings) -> str:
    """Render an RFC 9116 compliant security.txt document from validated platform Settings.

    Never reads untrusted HTTP request Host headers. Emits Canonical only when
    settings.effective_origin uses HTTPS (omitted on local http://localhost:8080
    per RFC 9116 Section 2.5.1).
    """
    contact = _validated_contact(settings.security_contact)
    expires = _validated_expires(settings.security_expires)
    canonical_url = _resolve_canonical_url(settings.effective_origin)

    lines = [
        f"Contact: {contact}",
        f"Expires: {expires}",
        f"Preferred-Languages: {SECURITY_TXT_PREFERRED_LANGUAGES}",
    ]
    if canonical_url is not None:
        lines.append(f"Canonical: {canonical_url}")
    lines.append(f"Policy: {SECURITY_TXT_POLICY_URL}")
    return "\n".join(lines) + "\n"


def _check_host_header(request: Request) -> None:
    """Reject malformed Host headers containing CR, LF, or NUL bytes."""
    host = request.headers.get("host")
    if host and any(ch in host for ch in ("\r", "\n", "\x00")):
        raise ProblemException(
            code="BAD_REQUEST",
            status=400,
            title="Bad Request",
            detail="Host header contains invalid characters",
        )


def mount_security_txt_route(app: FastAPI) -> None:
    """Mount the unauthenticated RFC 9116 /.well-known/security.txt endpoint."""
    router = APIRouter()

    @router.api_route(
        SECURITY_TXT_PATH,
        methods=["GET", "HEAD"],
        include_in_schema=False,
    )
    async def security_txt_endpoint(request: Request) -> Response:
        _check_host_header(request)
        app_state = getattr(request.app, "state", None)
        app_settings = getattr(app_state, "settings", None) if app_state is not None else None
        active_settings = app_settings if isinstance(app_settings, Settings) else get_settings()

        body = render_security_txt(active_settings)
        headers: dict[str, str] = {"Cache-Control": SECURITY_TXT_CACHE_CONTROL}
        if request.method == "HEAD":
            headers["Content-Length"] = str(len(body.encode("utf-8")))
            return PlainTextResponse(
                content="",
                status_code=200,
                media_type="text/plain; charset=utf-8",
                headers=headers,
            )
        return PlainTextResponse(
            content=body,
            status_code=200,
            media_type="text/plain; charset=utf-8",
            headers=headers,
        )

    app.include_router(router)
