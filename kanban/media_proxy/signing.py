"""HMAC URL signing and validation for external Markdown images (S5.4, S10.2)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import ipaddress
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final
from urllib.parse import quote, urlsplit

from kanban.api.problems import ProblemException
from kanban.media_proxy.ssrf import (
    get_media_proxy_allowed_hosts,
    is_media_host_allowlisted,
    is_public_global_ip,
)
from kanban.security.keys import derive_subkey

if TYPE_CHECKING:
    from urllib.parse import SplitResult

    from kanban.security.keys import KeyMaterial

_MAX_URL_LENGTH = 2048
_MAX_HOST_LENGTH = 253
_MAX_SIG_LENGTH = 64
_HTTPS_PORT = 443

DEFAULT_MEDIA_PROXY_TTL_SECONDS: Final[int] = 86400  # 24 hours
MAX_MEDIA_PROXY_TTL_SECONDS: Final[int] = 604800  # 7 days


def _validate_host(hostname: str | None) -> None:
    """Validate external image hostname bounds and literal IP restrictions."""
    if not hostname:
        msg = "Media URL must contain a non-empty host"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        )

    if len(hostname) > _MAX_HOST_LENGTH:
        msg = f"Media host length exceeds {_MAX_HOST_LENGTH} characters"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        )

    cleaned_host = hostname.strip("[]")
    try:
        ip = ipaddress.ip_address(cleaned_host)
        if not is_public_global_ip(ip):
            msg = f"Literal host IP '{hostname}' belongs to a blocked or private range"
            raise ProblemException(
                code="INVALID_MEDIA_URL",
                status=400,
                title="Invalid Media URL",
                detail=msg,
            )
    except ValueError:
        pass


def _validate_components(
    parsed: SplitResult,
    *,
    is_allowlisted_host: bool = False,
) -> None:
    """Validate URL scheme, credentials, fragment, and port."""
    scheme = parsed.scheme.lower()
    allowed_schemes = ("https", "http") if is_allowlisted_host else ("https",)
    if scheme not in allowed_schemes:
        msg = f"Disallowed URL scheme '{parsed.scheme}'; media proxy requires HTTPS"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        )

    if parsed.username is not None or parsed.password is not None:
        msg = "Media URL must not contain username or password credentials"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        )

    if parsed.fragment:
        msg = "Media URL must not contain a URL fragment identifier"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        )

    try:
        port = parsed.port
    except ValueError as err:
        msg = f"Invalid media port in URL: {err}"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        ) from err

    if not is_allowlisted_host and port not in (None, _HTTPS_PORT):
        msg = f"Disallowed media port '{port}'; media proxy requires port {_HTTPS_PORT}"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        )


def validate_external_image_url(
    url: str,
    *,
    allowed_hosts: frozenset[str] | None = None,
) -> SplitResult:
    """Validate external image URL against strict security boundaries.

    Requires exact scheme 'https' (or 'http' for explicitly allowlisted hosts),
    non-empty ASCII/IDNA hostname <= 253 chars, total URL length <= 2048,
    zero userinfo, zero fragment, and port None or 443 unless allowlisted.
    Rejects literal IP hostnames in blocked or private ranges immediately.
    """
    if not url or not url.strip():
        msg = "Media URL must be a non-empty string"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        )

    if len(url) > _MAX_URL_LENGTH:
        msg = f"Media URL length exceeds {_MAX_URL_LENGTH} characters"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        )

    try:
        parsed = urlsplit(url)
    except ValueError as err:
        msg = f"Failed to parse media URL: {err}"
        raise ProblemException(
            code="INVALID_MEDIA_URL",
            status=400,
            title="Invalid Media URL",
            detail=msg,
        ) from err

    _validate_host(parsed.hostname)
    host_allowed = is_media_host_allowlisted(parsed.hostname, allowed_hosts=allowed_hosts)
    _validate_components(parsed, is_allowlisted_host=host_allowed)
    return parsed


def sign_media_proxy_url(
    url: str,
    key_material: KeyMaterial,
    *,
    expires_in: int = DEFAULT_MEDIA_PROXY_TTL_SECONDS,
    exp: int | None = None,
) -> str:
    """Validate and compute HMAC signature for external media URL with bounded expiration.

    Returns canonical relative proxy URL '/api/v1/media-proxy?u=...&exp=...&sig=...'.
    """
    validate_external_image_url(url, allowed_hosts=get_media_proxy_allowed_hosts())
    now_ts = int(datetime.now(UTC).timestamp())
    if exp is None:
        if expires_in <= 0 or expires_in > MAX_MEDIA_PROXY_TTL_SECONDS:
            msg = f"expires_in must be between 1 and {MAX_MEDIA_PROXY_TTL_SECONDS} seconds"
            raise ProblemException(
                code="INVALID_MEDIA_URL",
                status=400,
                title="Invalid Media URL",
                detail=msg,
            )
        exp = now_ts + expires_in

    subkey = derive_subkey(key_material.session_hmac_key, "media-proxy/url")
    payload = f"{exp}:{url}".encode()
    digest = hmac.new(subkey, payload, hashlib.sha256).digest()
    sig = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    quoted_url = quote(url, safe="")
    return f"/api/v1/media-proxy?u={quoted_url}&exp={exp}&sig={sig}"


def verify_media_proxy_url(
    url: str,
    sig: str,
    key_material: KeyMaterial,
    *,
    exp: int | None = None,
    current_time: int | None = None,
) -> bool:
    """Verify media proxy HMAC signature and bounded expiration using constant-time comparison.

    Executed BEFORE URL parsing or DNS resolution to eliminate unauthenticated work.
    """
    if not sig or len(sig) > _MAX_SIG_LENGTH or not url or exp is None:
        return False

    now_ts = current_time if current_time is not None else int(datetime.now(UTC).timestamp())
    # Reject expired URLs
    if exp < now_ts:
        return False
    # Reject expiration timestamps unreasonably far into the future (bounding)
    if exp > now_ts + MAX_MEDIA_PROXY_TTL_SECONDS + 300:
        return False

    subkey = derive_subkey(key_material.session_hmac_key, "media-proxy/url")
    payload = f"{exp}:{url}".encode()
    expected_digest = hmac.new(subkey, payload, hashlib.sha256).digest()

    padded_sig = sig + "=" * (-len(sig) % 4)
    try:
        candidate_digest = base64.urlsafe_b64decode(padded_sig.encode("ascii"))
    except (ValueError, binascii.Error):
        return False

    return hmac.compare_digest(candidate_digest, expected_digest)
