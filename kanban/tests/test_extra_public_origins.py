# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests for dual-SAN / multi-domain KB_EXTRA_PUBLIC_ORIGINS support."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest
from pydantic import ValidationError
from starlette.requests import Request

from deploy.standalone.entrypoint import _PASSTHROUGH_ENV_VARS
from kanban.api.ws import is_origin_allowed
from kanban.auth.oidc.flow import OidcFlow
from kanban.auth.sessions.csrf import verify_same_origin_request
from kanban.oauth.server import resolve_public_base_url as oauth_resolve_public_base_url
from kanban.security.headers import build_csp_policy
from kanban.settings import Settings, normalize_public_origin
from mcp.metadata import get_configured_public_origins, resolve_public_base_url_with_source


def _make_request(
    *,
    headers: dict[str, str],
    scheme: str = "https",
    client_ip: str = "127.0.0.1",
    settings: Settings | None = None,
) -> Request:
    """Build a Starlette Request for unit testing proxy and origin resolution."""
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in headers.items()]
    scope: dict[str, Any] = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "scheme": scheme,
        "client": (client_ip, 50000),
        "headers": raw_headers,
        "app": SimpleNamespace(state=SimpleNamespace(settings=settings)),
    }
    return Request(scope)


class TestSettingsExtraPublicOrigins:
    """Validate parsing, normalization, and fail-closed rejection of KB_EXTRA_PUBLIC_ORIGINS."""

    def test_parses_comma_separated_and_json_and_deduplicates(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify comma-separated and JSON list parsing with normalization and deduplication."""
        monkeypatch.setenv(
            "KB_EXTRA_PUBLIC_ORIGINS",
            "https://KANBAN.ADAMOUTLER.COM:443, https://kanban.adamoutler.com",
        )
        s1 = Settings(
            deployment_mode="production",
            public_origin="https://k.hackedyour.info",
        )
        assert s1.extra_public_origins == ("https://kanban.adamoutler.com",)
        assert s1.configured_public_origins == (
            "https://k.hackedyour.info",
            "https://kanban.adamoutler.com",
        )
        assert s1.authorized_public_origins == (
            "https://k.hackedyour.info",
            "https://kanban.adamoutler.com",
        )
        assert ("kanban.adamoutler.com", None) in s1.authorized_public_hosts

        monkeypatch.setenv(
            "KB_EXTRA_PUBLIC_ORIGINS",
            '["https://kanban.adamoutler.com", "https://alt.example.org:8443"]',
        )
        s2 = Settings(
            deployment_mode="production",
            public_origin="https://k.hackedyour.info",
        )
        assert s2.extra_public_origins == (
            "https://kanban.adamoutler.com",
            "https://alt.example.org:8443",
        )
        assert ("alt.example.org", 8443) in s2.authorized_public_hosts

    def test_env_aliases_and_standalone_passthrough(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Verify env var loading and standalone entrypoint passthrough allowlist."""
        monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://k.hackedyour.info")
        monkeypatch.setenv("KB_EXTRA_PUBLIC_ORIGINS", "https://kanban.adamoutler.com")
        s = Settings(deployment_mode="production")
        assert s.extra_public_origins == ("https://kanban.adamoutler.com",)
        assert "KB_EXTRA_PUBLIC_ORIGINS" in _PASSTHROUGH_ENV_VARS
        assert "KANBAN_EXTRA_PUBLIC_ORIGINS" in _PASSTHROUGH_ENV_VARS
        assert "KB_ALLOWED_HOSTS" in _PASSTHROUGH_ENV_VARS

    @pytest.mark.parametrize(
        "bad_origin",
        [
            "http://kanban.adamoutler.com",
            "https://*.adamoutler.com",
            "https://kanban.adamoutler.com/path",
            "https://kanban.adamoutler.com?a=1",
            "https://kanban.adamoutler.com#frag",
            "https://user:pass@kanban.adamoutler.com",
            "https://kanban.adamoutler.com; script-src 'unsafe-inline'",
            "https://kanban.adamoutler.com:99999",
            "ftp://kanban.adamoutler.com",
            "https://kanban.adamoutler.com\r\nX-Injected: 1",
        ],
    )
    def test_rejects_invalid_or_insecure_extra_origins_in_production(
        self, bad_origin: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify hostile, malformed, and cleartext origins fail closed in production."""
        monkeypatch.setenv("KB_EXTRA_PUBLIC_ORIGINS", bad_origin)
        with pytest.raises(ValidationError):
            Settings(
                deployment_mode="production",
                public_origin="https://k.hackedyour.info",
            )

    def test_normalize_public_origin_handles_ipv6_and_idna(self) -> None:
        """Verify IPv6 literal and IDNA punycode normalization."""
        scheme, host, port, canonical = normalize_public_origin("https://[::1]:8443")
        assert (scheme, host, port, canonical) == ("https", "[::1]", 8443, "https://[::1]:8443")

        _, idna_host, _, idna_canonical = normalize_public_origin("https://bücher.example")
        assert idna_host == "xn--bcher-kva.example"
        assert idna_canonical == "https://xn--bcher-kva.example"


class TestDualOriginSecurityConsumers:
    """Verify CSP, WebSocket, OIDC, CSRF, OAuth, and MCP metadata under dual-SAN hosting."""

    def test_csp_connect_src_includes_primary_and_extra_wss(self) -> None:
        """Verify CSP connect-src emits wss:// for both primary and extra origins."""
        settings = Settings(
            deployment_mode="production",
            public_origin="https://k.hackedyour.info",
            extra_public_origins=("https://kanban.adamoutler.com",),
        )
        policy = build_csp_policy(settings)
        assert "connect-src 'self' wss://k.hackedyour.info wss://kanban.adamoutler.com;" in policy
        assert "ws://" not in policy

    def test_websocket_origin_allows_primary_and_extra_rejects_unlisted(self) -> None:
        """Verify WebSocket Origin allowlist permits primary + extra and blocks spoofs."""
        settings = Settings(
            deployment_mode="production",
            public_origin="https://k.hackedyour.info",
            extra_public_origins=("https://kanban.adamoutler.com",),
        )
        assert is_origin_allowed("https://k.hackedyour.info", settings) is True
        assert is_origin_allowed("https://kanban.adamoutler.com", settings) is True
        assert is_origin_allowed("http://kanban.adamoutler.com", settings) is False
        assert is_origin_allowed("https://kanban.adamoutler.com:8443", settings) is False
        assert is_origin_allowed("https://evil.adamoutler.com", settings) is False
        assert is_origin_allowed("https://kanban.adamoutler.com.evil.com", settings) is False
        assert is_origin_allowed("", settings) is False

    def test_oidc_resolve_public_origin_matches_extra_and_blocks_spoof(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify OIDC callback origin resolves extra domain via trusted proxy and blocks spoofs."""
        monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://k.hackedyour.info")
        monkeypatch.setenv("KB_EXTRA_PUBLIC_ORIGINS", "https://kanban.adamoutler.com")
        monkeypatch.setenv("KB_TRUSTED_PROXIES", "192.168.1.10/32")

        flow = OidcFlow(key_material=cast("Any", SimpleNamespace()))
        req_secondary = _make_request(
            headers={
                "host": "kanban.adamoutler.com",
                "x-forwarded-proto": "https",
                "x-forwarded-host": "evil.com, kanban.adamoutler.com",
            },
            scheme="http",
            client_ip="192.168.1.10",
        )
        assert flow._resolve_public_origin(req_secondary) == "https://kanban.adamoutler.com"  # noqa: SLF001

        req_spoof = _make_request(
            headers={
                "host": "evil.com",
                "x-forwarded-proto": "https",
                "x-forwarded-host": "kanban.adamoutler.com, evil.com",
            },
            scheme="http",
            client_ip="192.168.1.10",
        )
        assert flow._resolve_public_origin(req_spoof) == "https://k.hackedyour.info"  # noqa: SLF001

        req_untrusted_peer = _make_request(
            headers={
                "host": "evil.com",
                "x-forwarded-proto": "https",
                "x-forwarded-host": "kanban.adamoutler.com",
            },
            scheme="https",
            client_ip="203.0.113.99",
        )
        assert flow._resolve_public_origin(req_untrusted_peer) == "https://k.hackedyour.info"  # noqa: SLF001

    def test_csrf_allows_primary_and_extra_rejects_evil(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify CSRF same-origin validation permits extra origin and rejects evil origins."""
        monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://k.hackedyour.info")
        monkeypatch.setenv("KB_EXTRA_PUBLIC_ORIGINS", "https://kanban.adamoutler.com")

        req_ok = _make_request(
            headers={
                "host": "kanban.adamoutler.com",
                "origin": "https://kanban.adamoutler.com",
                "sec-fetch-site": "same-origin",
            }
        )
        assert verify_same_origin_request(req_ok) is True

        req_bad = _make_request(
            headers={
                "host": "kanban.adamoutler.com",
                "origin": "https://evil.example.com",
                "sec-fetch-site": "same-origin",
            }
        )
        assert verify_same_origin_request(req_bad) is False

    def test_oauth_and_mcp_metadata_resolve_extra_origin_without_static_cache(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Verify OAuth and MCP metadata resolve extra origin with non-static cache flag."""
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
        assert oauth_resolve_public_base_url(req_extra) == "https://kanban.adamoutler.com"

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
        assert oauth_resolve_public_base_url(req_spoof) == "https://k.hackedyour.info"
