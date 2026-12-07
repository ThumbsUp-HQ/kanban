"""Media proxy endpoint protecting against SSRF and IP leakage (S5.4, S10.2)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from starlette.requests import Request  # noqa: TC002

from kanban.api.deps import PrincipalContext, get_optional_principal
from kanban.api.problems import ProblemException
from kanban.media_proxy.placeholder import DefaultAirGapChecker
from kanban.media_proxy.service import MediaProxyService
from kanban.media_proxy.signing import validate_external_image_url, verify_media_proxy_url
from kanban.media_proxy.ssrf import get_media_proxy_allowed_hosts
from kanban.security.client_ip import resolve_client_ip
from kanban.security.keys import load_key_material
from kanban.security.ratelimit import MEDIA_PROXY_PRINCIPAL, rate_limited

if TYPE_CHECKING:
    from collections.abc import Sequence

    from kanban.security.keys import KeyMaterial
    from kanban.settings import Settings

router = APIRouter(tags=["media-proxy"])


async def _media_proxy_rate_limit_key(request: Request) -> Sequence[str]:
    """Extract authenticated principal ID or spoof-resistant client IP for rate limit keying."""
    caller = await get_optional_principal(request)
    if caller is not None:
        return [str(caller.principal_id)]
    return [f"anon:{resolve_client_ip(request)}"]


_media_rate_limit_dep = rate_limited(
    MEDIA_PROXY_PRINCIPAL,
    key_func=_media_proxy_rate_limit_key,
)


@router.get(
    "/media-proxy",
    summary="Cookieless SSRF-defended external media proxy",
    dependencies=[Depends(_media_rate_limit_dep)],
)
async def get_media_proxy(  # noqa: PLR0913, PLR0917
    request: Request,
    u: Annotated[str, Query(description="Target external HTTPS image URL")],
    sig: Annotated[
        str | None,
        Query(description="Optional HMAC-SHA256 signature for media URL"),
    ] = None,
    exp: Annotated[
        int | None,
        Query(description="Optional expiration timestamp (UNIX epoch seconds)"),
    ] = None,
    ws: Annotated[
        str | None,
        Query(description="Optional workspace ID bound into signed media URL"),
    ] = None,
    caller: Annotated[PrincipalContext | None, Depends(get_optional_principal)] = None,
) -> Response:
    """Retrieve external Markdown image over DNS-pinned cookieless socket.

    Permits either a valid HMAC-signed (sig, exp[, ws]) query OR an authenticated session/Bearer
    principal while enforcing MEDIA_PROXY_PRINCIPAL rate limits. Unauthenticated callers
    without valid (sig, exp) fail closed (401/403) before URL parsing or DNS lookup.
    """
    ws_uuid: UUID | None = None
    if sig is not None or exp is not None or ws is not None:
        key_mat: KeyMaterial | None = getattr(request.app.state, "key_material", None)
        if key_mat is None:
            key_mat = load_key_material()

        ws_valid = True
        if ws is not None:
            try:
                ws_uuid = UUID(ws)
            except ValueError:
                ws_valid = False

        if (
            not ws_valid
            or sig is None
            or exp is None
            or not verify_media_proxy_url(u, sig, key_mat, exp=exp, workspace_id=ws_uuid)
        ):
            msg = "Missing, expired, or invalid HMAC signature for media proxy URL"
            raise ProblemException(
                code="INVALID_SIGNATURE",
                status=403,
                title="Invalid Signature",
                detail=msg,
            )
    elif caller is None:
        if getattr(request.state, "mfa_pending_principal", False):
            raise ProblemException(
                code="MFA_REQUIRED",
                status=401,
                title="Multi-Factor Authentication Required",
                detail=(
                    "Session requires second-factor verification before accessing this resource."
                ),
            )
        raise ProblemException(
            code="AUTHENTICATION_REQUIRED",
            status=401,
            title="Authentication Required",
            detail=None,
        )

    app_settings: Settings | None = getattr(request.app.state, "settings", None)
    allowed_hosts = get_media_proxy_allowed_hosts(app_settings)

    validate_external_image_url(u, allowed_hosts=allowed_hosts)

    air_gap_checker = getattr(request.app.state, "air_gap_checker", None) or DefaultAirGapChecker(
        request=request
    )
    service: MediaProxyService = getattr(
        request.app.state, "media_proxy_service", None
    ) or MediaProxyService(
        air_gap_checker=air_gap_checker,
        allowed_hosts=allowed_hosts,
    )

    effective_workspace_id = (
        ws_uuid if ws_uuid is not None else (caller.workspace_id if caller is not None else None)
    )
    content_type, body_bytes, extra_headers = await service.fetch_proxy_media(
        u,
        workspace_id=effective_workspace_id,
        allowed_hosts=allowed_hosts,
    )

    response_headers = {
        "content-type": content_type,
        "content-length": str(len(body_bytes)),
        "x-content-type-options": "nosniff",
        "content-security-policy": "default-src 'none'; sandbox",
        "cross-origin-resource-policy": "same-origin",
        "referrer-policy": "no-referrer",
    }
    response_headers.update(extra_headers)

    return Response(
        content=body_bytes,
        status_code=200,
        media_type=content_type,
        headers=response_headers,
    )
