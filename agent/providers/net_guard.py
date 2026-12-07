# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Network security guards for LLM providers: resolve-then-check SSRF defense."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from ipaddress import ip_address
from typing import TYPE_CHECKING, Any

import httpx

from agent.providers.errors import EgressDenied, ProviderError
from kanban.ai_config.net_guard import (
    HARD_DENIED_NETWORKS,
    LOCAL_AND_PRIVATE_CIDRS,
    PRIVATE_LAN_NETWORKS,
    EgressDeniedError,
    Resolver,
    _extract_ip,
    is_hard_denied,
    is_local_base_url,
    is_local_or_private_ip,
)
from kanban.ai_config.net_guard import (
    resolve_and_pin as _core_resolve_and_pin,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from ipaddress import IPv4Address, IPv4Network, IPv6Address, IPv6Network

__all__ = [
    "HARD_DENIED_NETWORKS",
    "LOCAL_AND_PRIVATE_CIDRS",
    "PRIVATE_LAN_NETWORKS",
    "EgressPolicy",
    "PinnedEgressTransport",
    "Resolver",
    "_extract_ip",
    "build_pinned_transport",
    "is_hard_denied",
    "is_local_base_url",
    "is_local_or_private_ip",
    "resolve_and_pin",
    "resolve_and_pin_egress",
    "unwrap_provider_error",
]

_DEFAULT_HTTP_PORT = 80
_DEFAULT_HTTPS_PORT = 443


async def resolve_and_pin(
    host: str,
    port: int,
    allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None = None,
    *,
    resolver: Resolver | None = None,
) -> IPv4Address | IPv6Address:
    """Resolve host and verify all resolved addresses against allowed and denied CIDRs.

    Raises EgressDenied with code 'OLLAMA_METADATA_DENIED' if any address matches
    cloud metadata or link-local ranges, or 'OLLAMA_CIDR_DENIED' if any address
    falls outside the allowed CIDR list.
    """
    try:
        return await _core_resolve_and_pin(host, port, allowed_cidrs, resolver=resolver)
    except EgressDeniedError as err:
        raise EgressDenied(err.message, code=err.code) from err


def _is_ip_literal(host: str) -> bool:
    try:
        ip_address(host)
    except ValueError:
        return False
    return True


@dataclass(frozen=True, slots=True)
class EgressPolicy:
    """Explicit CIDR and private-IP policy for runtime DNS pinning."""

    allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None = None
    allow_private_ips: bool | None = None


async def _resolve_with_capture(
    host: str,
    port: int,
    resolver: Resolver | None,
) -> tuple[IPv4Address | IPv6Address, list[IPv4Address | IPv6Address]]:
    observed_ips: list[IPv4Address | IPv6Address] = []

    async def _capturing_resolver(target_host: str, target_port: int) -> Sequence[Any]:
        if resolver is not None:
            records = await resolver(target_host, target_port)
        else:
            loop = asyncio.get_running_loop()
            records = await loop.getaddrinfo(target_host, target_port)
        observed_ips.extend(_extract_ip(item) for item in records)
        return records

    pinned = await resolve_and_pin(host, port, None, resolver=_capturing_resolver)
    return pinned, observed_ips


async def resolve_and_pin_egress(
    host: str,
    port: int,
    *,
    allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None = None,
    allow_private_ips: bool = False,
    resolver: Resolver | None = None,
) -> IPv4Address | IPv6Address:
    """Resolve host at connect time and pin an SSRF-safe target IP address.

    Enforces HARD_DENIED_NETWORKS unconditionally, enforces allowed_cidrs when
    configured (e.g. air-gap or local endpoints), and blocks loopback/RFC1918/ULA
    IPs across ALL DNS answer records unless allow_private_ips is True.
    """
    clean_host = host.strip().strip("[]").rstrip(".").lower()
    if not clean_host:
        msg = "Egress denied: target URL lacks a hostname"
        raise EgressDenied(msg, code="SSRF_BLOCKED")

    if allowed_cidrs is not None:
        return await resolve_and_pin(clean_host, port, allowed_cidrs, resolver=resolver)

    if not allow_private_ips and clean_host in {"localhost", "localhost.localdomain"}:
        msg = f"Egress denied: '{clean_host}' targets loopback hostname on a cloud provider"
        raise EgressDenied(msg, code="SSRF_BLOCKED")

    if _is_ip_literal(clean_host):
        pinned = await resolve_and_pin(clean_host, port, None, resolver=None)
        observed_ips: list[IPv4Address | IPv6Address] = [pinned]
    else:
        pinned, observed_ips = await _resolve_with_capture(clean_host, port, resolver)

    if not allow_private_ips:
        for resolved_ip in observed_ips:
            if is_local_or_private_ip(resolved_ip):
                msg = (
                    f"Egress denied: '{clean_host}' resolves to private or loopback "
                    f"address '{resolved_ip}'"
                )
                raise EgressDenied(msg, code="SSRF_BLOCKED")

    return pinned


class PinnedEgressTransport(httpx.AsyncBaseTransport):
    """HTTPX transport executing runtime resolve_and_pin against SSRF and DNS rebinding."""

    def __init__(
        self,
        *,
        inner_transport: httpx.AsyncBaseTransport | None = None,
        allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None = None,
        allow_private_ips: bool = False,
        resolver: Resolver | None = None,
        resolver_getter: Callable[[], Resolver | None] | None = None,
    ) -> None:
        """Initialize pinned egress transport around an optional inner HTTPX transport."""
        self._inner: httpx.AsyncBaseTransport = (
            inner_transport if inner_transport is not None else httpx.AsyncHTTPTransport()
        )
        self._allowed_cidrs: tuple[IPv4Network | IPv6Network, ...] | None = (
            tuple(allowed_cidrs) if allowed_cidrs is not None else None
        )
        self._allow_private_ips: bool = allow_private_ips
        self._resolver: Resolver | None = resolver
        self._resolver_getter: Callable[[], Resolver | None] | None = resolver_getter

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Resolve and pin target IP on every outbound request, preserving Host and TLS SNI."""
        scheme = request.url.scheme.lower()
        if scheme not in {"http", "https"}:
            msg = f"Egress denied: unsupported URL scheme '{request.url.scheme}'"
            raise EgressDenied(msg, code="SSRF_BLOCKED")

        if request.url.username or request.url.password:
            msg = "Egress denied: target URL must not contain userinfo"
            raise EgressDenied(msg, code="SSRF_BLOCKED")

        raw_host = (request.url.host or "").strip("[]").rstrip(".")
        if not raw_host:
            msg = "Egress denied: target URL lacks a hostname"
            raise EgressDenied(msg, code="SSRF_BLOCKED")

        is_https = scheme == "https"
        port = request.url.port or (_DEFAULT_HTTPS_PORT if is_https else _DEFAULT_HTTP_PORT)
        active_resolver = (
            self._resolver_getter() if self._resolver_getter is not None else self._resolver
        )
        pinned_ip = await resolve_and_pin_egress(
            raw_host,
            port,
            allowed_cidrs=self._allowed_cidrs,
            allow_private_ips=self._allow_private_ips,
            resolver=active_resolver,
        )

        host_header = f"[{raw_host}]" if ":" in raw_host else raw_host
        if request.url.port is not None:
            host_header = f"{host_header}:{request.url.port}"

        headers = httpx.Headers(request.headers)
        headers["host"] = host_header

        extensions = dict(request.extensions)
        if is_https and not _is_ip_literal(raw_host):
            extensions["sni_hostname"] = raw_host

        pinned_url = request.url.copy_with(host=str(pinned_ip))
        pinned_request = httpx.Request(
            method=request.method,
            url=pinned_url,
            headers=headers,
            stream=request.stream,
            extensions=extensions,
        )
        return await self._inner.handle_async_request(pinned_request)

    async def aclose(self) -> None:
        """Close the wrapped HTTPX transport."""
        await self._inner.aclose()


def build_pinned_transport(
    *,
    raw_base_url: str | None,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
    resolver_getter: Callable[[], Resolver | None] | None = None,
    policy: EgressPolicy | None = None,
) -> httpx.AsyncBaseTransport | None:
    """Attach PinnedEgressTransport for runtime or custom-policy provider connections."""
    if isinstance(transport, PinnedEgressTransport):
        return transport

    allowed_cidrs = policy.allowed_cidrs if policy is not None else None
    allow_private_ips = policy.allow_private_ips if policy is not None else None
    should_pin = (
        transport is None
        or resolver is not None
        or allowed_cidrs is not None
        or allow_private_ips is not None
    )
    if not should_pin:
        return transport

    is_local = is_local_base_url(raw_base_url)
    effective_allow_private = is_local if allow_private_ips is None else allow_private_ips
    if allowed_cidrs is not None:
        effective_allowed_cidrs: Sequence[IPv4Network | IPv6Network] | None = allowed_cidrs
    elif effective_allow_private and is_local:
        effective_allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS
    else:
        effective_allowed_cidrs = None

    return PinnedEgressTransport(
        inner_transport=transport,
        allowed_cidrs=effective_allowed_cidrs,
        allow_private_ips=effective_allow_private,
        resolver=resolver,
        resolver_getter=resolver_getter,
    )


def unwrap_provider_error(exc: BaseException, *, max_depth: int = 8) -> ProviderError | None:
    """Walk __cause__ and __context__ links up to max_depth for a wrapped ProviderError."""
    seen: set[int] = set()
    current: BaseException | None = exc
    for _ in range(max_depth + 1):
        if current is None or id(current) in seen:
            return None
        seen.add(id(current))
        if isinstance(current, ProviderError):
            return current
        current = current.__cause__ if current.__cause__ is not None else current.__context__
    return None
