"""Cookieless external media proxy with DNS-pinning SSRF protection (S5.4, S10.2)."""

from __future__ import annotations

from kanban.media_proxy.client import (
    MAX_PROXY_BYTES,
    MAX_REDIRECT_HOPS,
    PinnedConnectionTransport,
    PinnedTlsMediaClient,
)
from kanban.media_proxy.placeholder import (
    AIR_GAP_PLACEHOLDER_PNG,
    AIR_GAP_STATUS_HEADER,
    AirGapChecker,
    DefaultAirGapChecker,
)
from kanban.media_proxy.service import MediaProxyService
from kanban.media_proxy.signing import (
    DEFAULT_MEDIA_PROXY_TTL_SECONDS,
    MAX_MEDIA_PROXY_TTL_SECONDS,
    sign_media_proxy_url,
    validate_external_image_url,
    verify_media_proxy_url,
)
from kanban.media_proxy.ssrf import (
    AsyncHostResolver,
    DefaultAsyncHostResolver,
    get_media_proxy_allowed_hosts,
    is_allowed_split_horizon_ip,
    is_media_host_allowlisted,
    is_public_global_ip,
    normalize_allowed_hosts,
    resolve_and_select_pinned_ip,
)

__all__ = [
    "AIR_GAP_PLACEHOLDER_PNG",
    "AIR_GAP_STATUS_HEADER",
    "DEFAULT_MEDIA_PROXY_TTL_SECONDS",
    "MAX_MEDIA_PROXY_TTL_SECONDS",
    "MAX_PROXY_BYTES",
    "MAX_REDIRECT_HOPS",
    "AirGapChecker",
    "AsyncHostResolver",
    "DefaultAirGapChecker",
    "DefaultAsyncHostResolver",
    "MediaProxyService",
    "PinnedConnectionTransport",
    "PinnedTlsMediaClient",
    "get_media_proxy_allowed_hosts",
    "is_allowed_split_horizon_ip",
    "is_media_host_allowlisted",
    "is_public_global_ip",
    "normalize_allowed_hosts",
    "resolve_and_select_pinned_ip",
    "sign_media_proxy_url",
    "validate_external_image_url",
    "verify_media_proxy_url",
]
