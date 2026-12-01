"""Media proxy service coordinating air-gap checks, DNS pinning, and fetch (S5.4, S10.2)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from kanban.media_proxy.client import MediaFetchOptions, PinnedTlsMediaClient
from kanban.media_proxy.placeholder import (
    AIR_GAP_PLACEHOLDER_PNG,
    AIR_GAP_STATUS_HEADER,
    DefaultAirGapChecker,
)
from kanban.media_proxy.signing import validate_external_image_url
from kanban.media_proxy.ssrf import (
    get_media_proxy_allowed_hosts,
    resolve_and_select_pinned_ip,
)

if TYPE_CHECKING:
    from uuid import UUID

    from kanban.media_proxy.client import PinnedConnectionTransport
    from kanban.media_proxy.placeholder import AirGapChecker
    from kanban.media_proxy.ssrf import AsyncHostResolver


class MediaProxyService:
    """High-level media proxy service coordinating SSRF defense and retrieval."""

    def __init__(
        self,
        resolver: AsyncHostResolver | None = None,
        client: PinnedTlsMediaClient | None = None,
        air_gap_checker: AirGapChecker | None = None,
        transport: PinnedConnectionTransport | None = None,
        allowed_hosts: frozenset[str] | None = None,
    ) -> None:
        """Initialize service with optional custom resolver, client, or air-gap checker."""
        self._resolver = resolver
        self._allowed_hosts = allowed_hosts
        self._client = client or PinnedTlsMediaClient(
            transport=transport,
            resolver=resolver,
            allowed_hosts=allowed_hosts,
        )
        self._air_gap_checker = air_gap_checker or DefaultAirGapChecker()

    async def fetch_proxy_media(
        self,
        url: str,
        workspace_id: UUID | None = None,
        *,
        allowed_hosts: frozenset[str] | None = None,
    ) -> tuple[str, bytes, dict[str, str]]:
        """Retrieve external media or return air-gap placeholder.

        Returns tuple of (content_type, body_bytes, extra_headers).
        """
        if self._air_gap_checker.is_air_gap_enabled(workspace_id):
            headers = {
                "X-Kanban-Media-Status": AIR_GAP_STATUS_HEADER,
                "Cache-Control": "private, no-store",
            }
            return "image/png", AIR_GAP_PLACEHOLDER_PNG, headers

        active_allowed = (
            allowed_hosts
            if allowed_hosts is not None
            else (
                self._allowed_hosts
                if self._allowed_hosts is not None
                else get_media_proxy_allowed_hosts()
            )
        )

        parsed = validate_external_image_url(url, allowed_hosts=active_allowed)
        hostname = parsed.hostname or ""

        pinned_ip = await resolve_and_select_pinned_ip(
            hostname,
            resolver=self._resolver,
            allowed_hosts=active_allowed,
        )

        path_and_query = parsed.path or "/"
        if parsed.query:
            path_and_query = f"{path_and_query}?{parsed.query}"

        fetch_opts = MediaFetchOptions(
            scheme=parsed.scheme.lower(),
            port=parsed.port,
            resolver=self._resolver,
            allowed_hosts=active_allowed,
        )
        content_type, body_bytes = await self._client.fetch_media(
            pinned_ip=pinned_ip,
            original_host=hostname,
            path_and_query=path_and_query,
            options=fetch_opts,
        )

        headers = {
            "Cache-Control": "private, max-age=3600",
        }
        return content_type, body_bytes, headers
