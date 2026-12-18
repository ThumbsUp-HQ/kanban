# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for MCP metadata multi-domain KB_EXTRA_PUBLIC_ORIGINS resolution."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

from starlette.requests import Request

from mcp.metadata import get_configured_public_origins, resolve_public_base_url_with_source

if TYPE_CHECKING:
    import pytest


def _make_request(
    *,
    headers: dict[str, str],
    scheme: str = "https",
    client_ip: str = "127.0.0.1",
) -> Request:
    """Build a Starlette Request for unit testing MCP metadata resolution."""
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/.well-known/oauth-protected-resource",
        "scheme": scheme,
        "client": (client_ip, 50000),
        "headers": raw_headers,
        "app": SimpleNamespace(state=SimpleNamespace(settings=None)),
    }
    return Request(scope)


def test_mcp_metadata_resolves_extra_origin_without_static_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify MCP metadata resolves extra origin via trusted proxy with is_static=False."""
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://k.hackedyour.info")
    monkeypatch.setenv("KB_EXTRA_PUBLIC_ORIGINS", "https://kanban.adamoutler.com")
    monkeypatch.setenv("KB_TRUSTED_PROXIES", "192.168.1.10/32")

    assert get_configured_public_origins() == (
        "https://k.hackedyour.info",
        "https://kanban.adamoutler.com",
    )

    req_extra = _make_request(
        headers={
            "host": "kanban.adamoutler.com",
            "x-forwarded-proto": "https",
            "x-forwarded-host": "kanban.adamoutler.com",
        },
        scheme="http",
        client_ip="192.168.1.10",
    )
    base_url, is_static = resolve_public_base_url_with_source(req_extra)
    assert base_url == "https://kanban.adamoutler.com"
    assert is_static is False

    req_spoof = _make_request(
        headers={
            "host": "evil.com",
            "x-forwarded-proto": "https",
            "x-forwarded-host": "evil.com",
        },
        scheme="http",
        client_ip="192.168.1.10",
    )
    fallback_url, fallback_static = resolve_public_base_url_with_source(req_spoof)
    assert fallback_url == "https://k.hackedyour.info"
    assert fallback_static is False
