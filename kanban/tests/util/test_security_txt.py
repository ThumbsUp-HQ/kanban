# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit and integration tests for RFC 9116 /.well-known/security.txt (KAN-841)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from kanban.app import create_app
from kanban.ops.security_txt import (
    SECURITY_TXT_CACHE_CONTROL,
    SECURITY_TXT_PATH,
    SECURITY_TXT_POLICY_URL,
    mount_security_txt_route,
    render_security_txt,
)
from kanban.settings import Settings, get_settings

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO_ROOT = Path(__file__).resolve().parents[3]
CADDYFILE_PATH = REPO_ROOT / "deploy" / "caddy" / "Caddyfile"
OPENAPI_JSON_PATH = REPO_ROOT / "kanban" / "web" / "openapi.json"


@pytest.fixture(autouse=True)
def _clear_settings_cache() -> Iterator[None]:
    """Ensure cached Settings do not leak across test cases."""
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.mark.asyncio
async def test_security_txt_positive_get_and_head_https_origin(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """GET and HEAD /.well-known/security.txt emit RFC 9116 fields, headers, and HTTPS Canonical."""
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://kanban.example.com")
    spa_dist = tmp_path / "dist"
    spa_dist.mkdir()
    (spa_dist / "index.html").write_text("<html><body>SPA</body></html>", encoding="utf-8")

    settings = Settings(web_dist=spa_dist)
    app = create_app(settings)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        get_resp = await client.get(SECURITY_TXT_PATH)
        assert get_resp.status_code == 200
        assert get_resp.headers["content-type"] == "text/plain; charset=utf-8"
        assert get_resp.headers["cache-control"] == SECURITY_TXT_CACHE_CONTROL
        assert get_resp.headers["x-content-type-options"] == "nosniff"
        assert "default-src 'none'" in get_resp.headers["content-security-policy"]
        assert "SPA" not in get_resp.text

        expected_lines = [
            "Contact: mailto:security@hackedyour.info",
            "Expires: 2027-06-01T00:00:00Z",
            "Preferred-Languages: en",
            "Canonical: https://kanban.example.com/.well-known/security.txt",
            f"Policy: {SECURITY_TXT_POLICY_URL}",
        ]
        assert get_resp.text == "\n".join(expected_lines) + "\n"

        head_resp = await client.head(SECURITY_TXT_PATH)
        assert head_resp.status_code == 200
        assert head_resp.content == b""
        assert head_resp.headers["content-type"] == "text/plain; charset=utf-8"
        assert head_resp.headers["cache-control"] == SECURITY_TXT_CACHE_CONTROL
        assert head_resp.headers["x-content-type-options"] == "nosniff"
        assert head_resp.headers["content-length"] == str(len(get_resp.content))


@pytest.mark.asyncio
async def test_security_txt_standalone_http_omits_canonical(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local http://localhost:8080 omits Canonical per RFC 9116 Section 2.5.1."""
    monkeypatch.delenv("KB_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("KANBAN_PUBLIC_ORIGIN", raising=False)
    monkeypatch.delenv("PUBLIC_BASE_URL", raising=False)
    settings = Settings(deployment_mode="standalone")
    assert settings.effective_origin == "http://localhost:8080"

    app = create_app(settings)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://localhost:8080",
    ) as client:
        resp = await client.get(SECURITY_TXT_PATH)
        assert resp.status_code == 200
        assert "Canonical:" not in resp.text
        assert resp.text == (
            "Contact: mailto:security@hackedyour.info\n"
            "Expires: 2027-06-01T00:00:00Z\n"
            "Preferred-Languages: en\n"
            f"Policy: {SECURITY_TXT_POLICY_URL}\n"
        )


def test_security_contact_normalization_and_env_aliases(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bare email auto-prefixes mailto:, trims outer spaces, and accepts KANBAN_/KB_ aliases."""
    monkeypatch.setenv("KB_SECURITY_CONTACT", "  sec-team@example.org  ")
    monkeypatch.setenv("KB_SECURITY_EXPIRES", " 2028-01-15T12:30:00Z ")
    settings = Settings()
    assert settings.security_contact == "mailto:sec-team@example.org"
    assert settings.security_expires == "2028-01-15T12:30:00Z"

    monkeypatch.delenv("KB_SECURITY_CONTACT", raising=False)
    monkeypatch.delenv("KB_SECURITY_EXPIRES", raising=False)
    monkeypatch.setenv("KANBAN_SECURITY_CONTACT", "https://example.org/security-policy")
    monkeypatch.setenv("KANBAN_SECURITY_EXPIRES", "2029-12-31T23:59:59Z")
    alt_settings = Settings()
    assert alt_settings.security_contact == "https://example.org/security-policy"
    assert alt_settings.security_expires == "2029-12-31T23:59:59Z"


@pytest.mark.parametrize(
    "bad_contact",
    [
        "mailto:sec@example.com\r\nHiring: https://evil.test",
        "mailto:sec@example.com\nHiring: https://evil.test",
        "mailto:sec@example.com\r",
        "mailto:sec@example.com\x00",
        "mailto:sec@example.com\t",
        "mailto:sec@example.com\x1f",
        "mailto:sec@example.com\x7f",
        "mailto:sec@example.com\ud800",
        "mailto:sec@example.com\u2028",
        "mailto:sec@example.com extra",
        "",
        "   ",
        "javascript:alert(1)",
        "http://example.com/security",
        "ftp://example.com/security",
        "data:text/plain,evil",
        "mailto:",
        "mailto:not-an-email",
        "mailto:@example.com",
        "mailto:user@",
        "@example.com",
        "user@",
        "https://",
        "not-a-uri",
        "https://example.com/" + ("a" * 240),
        ("a" * 245) + "@example.com",
    ],
)
def test_security_contact_rejects_crlf_control_surrogates_and_bad_schemes(
    monkeypatch: pytest.MonkeyPatch,
    bad_contact: str,
) -> None:
    """Reject CRLF injection, control chars, surrogates, >256 chars, and non-mailto/https URIs."""
    with pytest.raises((ValidationError, ValueError)):
        Settings(security_contact=bad_contact)
    if "\x00" not in bad_contact and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in bad_contact):
        monkeypatch.setenv("KB_SECURITY_CONTACT", bad_contact)
        with pytest.raises((ValidationError, ValueError)):
            Settings()


@pytest.mark.asyncio
async def test_security_txt_host_header_poisoning_and_crlf_guards(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Untrusted Host headers never poison Canonical and CRLF Host headers fail with 400."""
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://kanban.example.com")
    app = create_app(Settings())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    ) as client:
        poisoned_resp = await client.get(
            SECURITY_TXT_PATH,
            headers={"Host": "attacker.evil.tld"},
        )
        assert poisoned_resp.status_code == 200
        assert "attacker.evil.tld" not in poisoned_resp.text
        assert "Canonical: https://kanban.example.com/.well-known/security.txt" in (
            poisoned_resp.text
        )

        for bad_host in ("evil.example\r\nX-Injected: 1", "evil\nHost: x", "evil\x00host"):
            bad_resp = await client.get(SECURITY_TXT_PATH, headers={"Host": bad_host})
            assert bad_resp.status_code == 400
            assert bad_resp.json()["code"] == "BAD_REQUEST"

        for method in ("POST", "PUT", "PATCH", "DELETE"):
            method_resp = await client.request(method, SECURITY_TXT_PATH)
            assert method_resp.status_code == 405


@pytest.mark.parametrize(
    "bad_expires",
    [
        "",
        "   ",
        "2027-06-01",
        "2027-06-01T00:00:00",
        "2027-06-01T00:00:00+00:00",
        "2027-06-01T00:00:00z",
        "2027-06-01t00:00:00Z",
        "2027-06-01T00:00:00.000Z",
        "2027-02-30T00:00:00Z",
        "2027-13-01T00:00:00Z",
        "2027-06-01T25:00:00Z",
        "2027-06-01T00:00:00Z\r\nHiring: x",
        "2027-06-01T00:00:00Z\x00",
        "2027-06-01T00:00:00Z\ud800",
    ],
)
def test_security_expires_rejects_invalid_and_non_utc_timestamps(
    monkeypatch: pytest.MonkeyPatch,
    bad_expires: str,
) -> None:
    """Invalid, non-UTC, or control-character Expires timestamps fail validation closed."""
    with pytest.raises((ValidationError, ValueError)):
        Settings(security_expires=bad_expires)
    if "\x00" not in bad_expires and not any(0xD800 <= ord(ch) <= 0xDFFF for ch in bad_expires):
        monkeypatch.setenv("KB_SECURITY_EXPIRES", bad_expires)
        with pytest.raises((ValidationError, ValueError)):
            Settings()


def test_security_txt_excluded_from_openapi_schema() -> None:
    """include_in_schema=False keeps OpenAPI schema synced with kanban/web/openapi.json."""
    app = create_app(Settings())
    live_schema = app.openapi()
    assert SECURITY_TXT_PATH not in live_schema["paths"]

    committed_schema = json.loads(OPENAPI_JSON_PATH.read_text(encoding="utf-8"))
    assert SECURITY_TXT_PATH not in committed_schema["paths"]
    assert set(live_schema["paths"].keys()) == set(committed_schema["paths"].keys())


def test_render_security_txt_defense_in_depth_bypassed_model() -> None:
    """render_security_txt enforces safety invariants even on unvalidated Settings instances."""
    bad_contact = Settings.model_construct(
        security_contact="mailto:sec@example.com\r\nEvil: 1",
        security_expires="2027-06-01T00:00:00Z",
        public_origin="https://kanban.example.com",
        deployment_mode="production",
    )
    with pytest.raises(ValueError, match="control character"):
        render_security_txt(bad_contact)

    long_contact = Settings.model_construct(
        security_contact="https://example.com/" + ("a" * 240),
        security_expires="2027-06-01T00:00:00Z",
        public_origin="https://kanban.example.com",
        deployment_mode="production",
    )
    with pytest.raises(ValueError, match="exceeds"):
        render_security_txt(long_contact)

    bad_scheme = Settings.model_construct(
        security_contact="javascript:alert(1)",
        security_expires="2027-06-01T00:00:00Z",
        public_origin="https://kanban.example.com",
        deployment_mode="production",
    )
    with pytest.raises(ValueError, match="Unsupported security_contact scheme"):
        render_security_txt(bad_scheme)

    bad_expires = Settings.model_construct(
        security_contact="mailto:sec@example.com",
        security_expires="2027-06-01",
        public_origin="https://kanban.example.com",
        deployment_mode="production",
    )
    with pytest.raises(ValueError, match="RFC 3339"):
        render_security_txt(bad_expires)

    origin_with_path = Settings.model_construct(
        security_contact="mailto:sec@example.com",
        security_expires="2027-06-01T00:00:00Z",
        public_origin="https://kanban.example.com/subpath",
        deployment_mode="production",
    )
    rendered = render_security_txt(origin_with_path)
    assert "Canonical:" not in rendered

    empty_contact = Settings.model_construct(
        security_contact="   ",
        security_expires="2027-06-01T00:00:00Z",
        public_origin="https://kanban.example.com",
        deployment_mode="production",
    )
    with pytest.raises(ValueError, match="non-empty"):
        render_security_txt(empty_contact)


@pytest.mark.asyncio
async def test_mount_security_txt_route_falls_back_to_get_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Standalone FastAPI app without app.state.settings falls back to get_settings()."""
    monkeypatch.setenv("KB_PUBLIC_ORIGIN", "https://fallback.example.org")
    bare_app = FastAPI()
    mount_security_txt_route(bare_app)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=bare_app),
        base_url="http://testserver",
    ) as client:
        resp = await client.get(SECURITY_TXT_PATH)
        assert resp.status_code == 200
        assert "Canonical: https://fallback.example.org/.well-known/security.txt" in resp.text


def test_caddyfile_routes_well_known_security_txt_to_api() -> None:
    """Caddyfile explicitly proxies /.well-known/security.txt to kanban-api:8000."""
    content = CADDYFILE_PATH.read_text(encoding="utf-8")
    marker = "handle /.well-known/security.txt {"
    assert marker in content
    block = content.split(marker, maxsplit=1)[1].split("}", maxsplit=1)[0]
    assert "reverse_proxy kanban-api:8000" in block
    assert "import strip_internal_headers" in block
