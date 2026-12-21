# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Unit tests covering edge cases and error branches in ``kanban.auth.origin_policy``."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from starlette.requests import Request

from kanban.api.problems import ProblemException
from kanban.auth.origin_policy import (
    _is_localhost_http_allowed,
    _record_origin_rejected_audit,
    _safe_canonicalize_env_extras,
    _safe_scheme_and_netloc,
    canonicalize_extra_origins_list,
    derive_rp_id_for_origin,
    load_origin_policy_snapshot,
    reset_origin_policy_cache,
    resolve_display_rp_id_for_request,
    resolve_request_candidate_origin,
    resolve_rp_id_pair_for_request,
    resolve_webauthn_origin_and_rp_id,
    update_origin_policy_cache,
    validate_webauthn_extra_origin,
)
from kanban.settings import Settings


def _make_settings(**overrides: object) -> Settings:
    defaults: dict[str, object] = {
        "database_url": "postgresql+asyncpg://u:p@localhost:5432/db",
        "deployment_mode": "standalone",
        "public_origin": "https://k.hackedyour.info",
        "webauthn_rp_id": None,
        "extra_public_origins": "",
        "block_cleartext_http": True,
        "standalone_cleartext_hosts": ("localhost",),
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


def test_validate_and_canonicalize_edge_cases() -> None:
    """Validate DNS length limits, invalid labels, localhost HTTP gating, and dedupe."""
    assert _is_localhost_http_allowed(None) is True
    assert _is_localhost_http_allowed(_make_settings(block_cleartext_http=False)) is True
    assert _is_localhost_http_allowed(_make_settings(block_cleartext_http=True)) is True
    assert (
        _is_localhost_http_allowed(
            _make_settings(deployment_mode="production", block_cleartext_http=False)
        )
        is False
    )

    with pytest.raises(ValueError, match="non-empty"):
        validate_webauthn_extra_origin("   ")

    too_long_label = "a" * 64
    with pytest.raises(ValueError, match=r"invalid IDNA hostname|invalid DNS label"):
        validate_webauthn_extra_origin(f"https://{too_long_label}.example.com")

    long_host = ".".join(["b" * 50] * 5) + ".com"
    with pytest.raises(ValueError, match=r"exceeds 253|invalid IDNA hostname"):
        validate_webauthn_extra_origin(f"https://{long_host}")

    with pytest.raises(ValueError, match="https://"):
        validate_webauthn_extra_origin(
            "http://localhost:8080",
            settings=_make_settings(deployment_mode="production"),
        )

    assert validate_webauthn_extra_origin(
        "http://localhost:8080",
        settings=_make_settings(deployment_mode="standalone"),
    ) == ("http://localhost:8080", "localhost")

    deduped = canonicalize_extra_origins_list(
        [
            "https://k.hackedyour.info",
            "https://alt.adamoutler.com",
            "https://ALT.adamoutler.com",
        ],
        settings=_make_settings(),
        primary_origin="https://k.hackedyour.info",
    )
    assert deduped == ("https://alt.adamoutler.com",)


def test_derive_rp_id_with_explicit_parent_and_env_ip_fallback() -> None:
    """Test parent-domain rp_id retention and env extra_public_origins IP handling."""
    parent_cfg = _make_settings(
        public_origin="https://k.hackedyour.info",
        webauthn_rp_id="hackedyour.info",
    )
    assert derive_rp_id_for_origin("https://k.hackedyour.info", parent_cfg) == "hackedyour.info"
    assert derive_rp_id_for_origin("https://sub.hackedyour.info", parent_cfg) == "hackedyour.info"
    assert (
        derive_rp_id_for_origin("https://kanban.adamoutler.com", parent_cfg)
        == "kanban.adamoutler.com"
    )

    ip_env_cfg = _make_settings(
        extra_public_origins="https://192.168.1.101,https://kanban.adamoutler.com"
    )
    # Valid non-WebAuthn IP falls back to normalize_public_origin
    extras = _safe_canonicalize_env_extras(ip_env_cfg)
    assert extras == ("https://192.168.1.101", "https://kanban.adamoutler.com")


@pytest.mark.asyncio
async def test_load_origin_policy_snapshot_cache_and_fallback() -> None:
    """Verify cache TTL hit, session=None fallback, DB query failure, and empty row."""
    reset_origin_policy_cache()
    cfg = _make_settings()

    # session=None returns settings defaults
    snap_none = await load_origin_policy_snapshot(None, cfg)
    assert snap_none.policy == "deny"
    assert snap_none.persisted is False

    # DB execution exception falls back safely
    broken_session = MagicMock()
    broken_session.execute = AsyncMock(side_effect=RuntimeError("db offline"))
    snap_err = await load_origin_policy_snapshot(broken_session, cfg, force_refresh=True)
    assert snap_err.persisted is False

    # Empty row caches unpersisted defaults
    empty_result = MagicMock()
    empty_result.mappings.return_value.first.return_value = None
    empty_session = MagicMock()
    empty_session.execute = AsyncMock(return_value=empty_result)
    snap_empty = await load_origin_policy_snapshot(empty_session, cfg, force_refresh=True)
    assert snap_empty.persisted is False

    # Cache hit when force_refresh=False avoids executing DB query
    cached = update_origin_policy_cache(
        cfg,
        persisted=True,
        enable_issue_export=True,
        enable_issue_import=True,
        policy="allow",
        db_extra_origins=["https://kanban.adamoutler.com"],
    )
    assert cached.policy == "allow"
    snap_cached = await load_origin_policy_snapshot(broken_session, cfg, force_refresh=False)
    assert snap_cached.policy == "allow"
    assert snap_cached.db_extra_origins == ("https://kanban.adamoutler.com",)

    # Invalid stored origin in DB row is skipped gracefully
    row_result = MagicMock()
    row_result.mappings.return_value.first.return_value = {
        "webauthn_multi_origin_policy": "allow",
        "extra_public_origins": ["https://192.168.1.99", "https://good.adamoutler.com"],
        "enable_issue_export": True,
        "enable_issue_import": False,
        "updated_at": None,
        "updated_by_principal_id": None,
    }
    row_session = MagicMock()
    row_session.execute = AsyncMock(return_value=row_result)
    snap_row = await load_origin_policy_snapshot(row_session, cfg, force_refresh=True)
    assert snap_row.db_extra_origins == ("https://good.adamoutler.com",)
    reset_origin_policy_cache()


@pytest.mark.asyncio
async def test_request_origin_and_rp_id_helpers_edge_cases() -> None:
    """Exercise minimal scopes, injected services, malformed headers, and IP rejection."""
    reset_origin_policy_cache()
    cfg = _make_settings()

    # Minimal scope without 'path' uses server tuple
    minimal_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "server": ("kanban.adamoutler.com", 8443),
            "headers": [],
        }
    )
    assert _safe_scheme_and_netloc(minimal_req) == ("https", "kanban.adamoutler.com:8443")

    # Missing host raises WEBAUTHN_ORIGIN_NOT_ALLOWED
    no_host_req = Request({"type": "http", "scheme": "https", "headers": []})
    with pytest.raises(ProblemException) as exc_missing:
        resolve_request_candidate_origin(no_host_req, cfg)
    assert exc_missing.value.code == "WEBAUTHN_ORIGIN_NOT_ALLOWED"

    # Non-http/https scheme raises WEBAUTHN_ORIGIN_NOT_ALLOWED
    ftp_req = Request(
        {
            "type": "http",
            "scheme": "ftp",
            "headers": [(b"host", b"k.hackedyour.info")],
        }
    )
    with pytest.raises(ProblemException) as exc_scheme:
        resolve_request_candidate_origin(ftp_req, cfg)
    assert exc_scheme.value.code == "WEBAUTHN_ORIGIN_NOT_ALLOWED"

    # Malformed Host raises WEBAUTHN_ORIGIN_NOT_ALLOWED
    bad_host_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "headers": [(b"host", b"bad host!!")],
        }
    )
    with pytest.raises(ProblemException):
        await resolve_webauthn_origin_and_rp_id(bad_host_req, cfg)

    # Injected app.state.webauthn_service overrides resolution
    injected_app = SimpleNamespace(
        state=SimpleNamespace(
            settings=cfg,
            webauthn_service=SimpleNamespace(rp_id="Mock.Example.COM"),
        )
    )
    inj_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "path": "/",
            "headers": [(b"host", b"k.hackedyour.info")],
            "app": injected_app,
        }
    )
    assert await resolve_rp_id_pair_for_request(inj_req) == (
        "mock.example.com",
        "k.hackedyour.info",
    )
    assert resolve_display_rp_id_for_request(inj_req) == "mock.example.com"

    # Disallowed real host returns __disallowed__ rp_id sentinel
    plain_app = SimpleNamespace(state=SimpleNamespace(settings=cfg))
    disallowed_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "path": "/",
            "headers": [(b"host", b"evil.example.com")],
            "app": plain_app,
        }
    )
    assert await resolve_rp_id_pair_for_request(disallowed_req) == (
        "__disallowed__",
        "k.hackedyour.info",
    )
    assert resolve_display_rp_id_for_request(disallowed_req) == "evil.example.com"

    # Synthetic test host + malformed host fallback for rp_id helpers
    test_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/",
            "headers": [(b"host", b"testserver")],
            "app": plain_app,
        }
    )
    assert await resolve_rp_id_pair_for_request(test_req) == (
        "k.hackedyour.info",
        "k.hackedyour.info",
    )
    assert resolve_display_rp_id_for_request(test_req) == "k.hackedyour.info"
    bad_display_req = Request({"type": "http", "scheme": "https", "headers": [], "app": plain_app})
    assert resolve_display_rp_id_for_request(bad_display_req) == "k.hackedyour.info"
    assert await resolve_rp_id_pair_for_request(bad_display_req) == (
        "k.hackedyour.info",
        "k.hackedyour.info",
    )

    # Origin: null and Origin: malformed are rejected
    null_origin_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "path": "/api/v1/auth/webauthn/login/options",
            "headers": [(b"host", b"k.hackedyour.info"), (b"origin", b"null")],
            "app": plain_app,
        }
    )
    with pytest.raises(ProblemException) as exc_null:
        await resolve_webauthn_origin_and_rp_id(null_origin_req, cfg)
    assert exc_null.value.code == "WEBAUTHN_ORIGIN_NOT_ALLOWED"

    bad_origin_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "path": "/api/v1/auth/webauthn/login/options",
            "headers": [(b"host", b"k.hackedyour.info"), (b"origin", b"not-a-url")],
            "app": plain_app,
        }
    )
    with pytest.raises(ProblemException):
        await resolve_webauthn_origin_and_rp_id(bad_origin_req, cfg)

    # Raw IP primary_origin rejected even on synthetic ASGI client or direct request
    ip_cfg = _make_settings(public_origin="https://192.168.1.101")
    ip_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "path": "/api/v1/auth/webauthn/login/options",
            "headers": [(b"host", b"192.168.1.101")],
        }
    )
    with pytest.raises(ProblemException):
        await resolve_webauthn_origin_and_rp_id(ip_req, ip_cfg)

    # Audit recorder returns cleanly when session_factory is absent
    await _record_origin_rejected_audit(
        ip_req,
        reason="RAW_IP",
        candidate_origin="https://192.168.1.101",
        actor_principal_id=None,
        workspace_id=None,
    )


def test_telemetry_and_duplicate_forwarded_headers() -> None:
    """Verify telemetry error states and rightmost duplicate X-Forwarded-Host handling."""
    from kanban.auth.origin_policy import (  # noqa: PLC0415
        OriginPolicySnapshot,
        build_derived_origins_list,
        inspect_request_origin_telemetry,
    )

    cfg = _make_settings()
    no_host_req = Request({"type": "http", "scheme": "https", "headers": []})
    ip_req = Request(
        {
            "type": "http",
            "scheme": "https",
            "path": "/api/v1/auth/webauthn/login/options",
            "headers": [(b"host", b"192.168.1.101")],
        }
    )

    assert derive_rp_id_for_origin("HTTPS://K.HACKEDYOUR.INFO:443", cfg) == "k.hackedyour.info"
    snap = OriginPolicySnapshot(
        policy="allow",
        primary_origin="https://k.hackedyour.info",
        primary_rp_id="k.hackedyour.info",
        env_extra_origins=("not-an-origin",),
        db_extra_origins=("not-an-origin-2",),
        active_extra_origins=(),
        authorized_origins=("https://k.hackedyour.info",),
        enable_issue_export=True,
        enable_issue_import=True,
        persisted=True,
    )
    derived = build_derived_origins_list(snap, cfg)
    assert len(derived) == 3
    assert inspect_request_origin_telemetry(no_host_req, cfg, snap).rejection_reason == (
        "MALFORMED_CANDIDATE_ORIGIN"
    )
    assert inspect_request_origin_telemetry(ip_req, cfg, snap).rejection_reason == (
        "RAW_IP_ORIGIN_FORBIDDEN"
    )

    # Duplicate X-Forwarded-Host header lines from trusted proxy honor the rightmost header line
    dup_fwd_req = Request(
        {
            "type": "http",
            "scheme": "http",
            "path": "/api/v1/auth/webauthn/login/options",
            "client": ("127.0.0.1", 51234),
            "headers": [
                (b"host", b"internal:8000"),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-proto", b"https"),
                (b"x-forwarded-host", b"spoofed.example"),
                (b"x-forwarded-host", b"kanban.adamoutler.com"),
            ],
            "app": SimpleNamespace(
                state=SimpleNamespace(
                    settings=_make_settings(trusted_proxies="127.0.0.1/32"),
                )
            ),
        }
    )
    assert resolve_request_candidate_origin(dup_fwd_req) == "https://kanban.adamoutler.com"
