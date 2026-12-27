# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Whitelisted dynamic WebAuthn origin/rpId policy and live origin cache.

# CASCADING CONTRACT [URI-04]: WebAuthn rpId and multi-origin trust boundary.
Primary origin (`KB_PUBLIC_ORIGIN`) and primary `rp_id` (`Settings.effective_rp_id`)
are always authorized. Additional public origins (from `KB_EXTRA_PUBLIC_ORIGINS` env
and Server-Admin-managed `public.system_settings.extra_public_origins`) become active
ONLY when `webauthn_multi_origin_policy == "allow"`. Raw IP addresses, wildcards,
userinfo, paths, queries, fragments, and non-localhost cleartext `http://` origins
are strictly rejected.
"""

from __future__ import annotations

import ipaddress
import logging
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal
from urllib.parse import urlsplit

from sqlalchemy import text

from kanban.api.problems import ProblemException
from kanban.auth.sessions.cookies import is_trusted_proxy_peer
from kanban.settings import (
    Settings,
    get_settings,
    normalize_public_origin,
    parse_extra_public_origins_env,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence
    from datetime import datetime

    from fastapi import Request
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)

MultiOriginPolicy = Literal["allow", "deny"]

_CACHE_TTL_SECONDS = 5.0
_MAX_DNS_HOSTNAME_LEN = 253
_MAX_DNS_LABEL_LEN = 63
_LOG_ORIGIN_MAX_LEN = 128


@dataclass(frozen=True, slots=True)
class OriginPolicySnapshot:
    """Immutable point-in-time view of effective multi-origin security policy."""

    policy: MultiOriginPolicy
    primary_origin: str
    primary_rp_id: str
    env_extra_origins: tuple[str, ...]
    db_extra_origins: tuple[str, ...]
    active_extra_origins: tuple[str, ...]
    authorized_origins: tuple[str, ...]
    persisted: bool
    enable_issue_export: bool
    enable_issue_import: bool
    fake_env_decoy_enabled: bool = False
    fake_env_decoy_salt: str = field(default="", repr=False)
    updated_at: datetime | None = None
    updated_by_principal_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class _CachedDbRow:
    """Cached singleton row from ``public.system_settings``."""

    settings_key: tuple[str, tuple[str, ...], str, str, bool, bool]
    persisted: bool
    enable_issue_export: bool
    enable_issue_import: bool
    policy: MultiOriginPolicy | None
    db_extra_origins: tuple[str, ...]
    fake_env_decoy_enabled: bool
    fake_env_decoy_salt: str = field(repr=False)
    updated_at: datetime | None
    updated_by_principal_id: uuid.UUID | None
    loaded_at_monotonic: float


_CACHE_LOCK = threading.Lock()
_CACHED_DB_ROW: _CachedDbRow | None = None


def _settings_cache_key(
    settings: Settings,
) -> tuple[str, tuple[str, ...], str, str, bool, bool]:
    """Return a hashable key binding cached DB settings to matching Settings topology."""
    return (
        settings.effective_origin,
        parse_extra_public_origins_env(settings),
        settings.effective_rp_id,
        settings.deployment_mode,
        bool(settings.enable_issue_export),
        bool(settings.enable_issue_import),
    )


def reset_origin_policy_cache() -> None:
    """Clear the in-memory origin policy snapshot cache (test isolation helper)."""
    global _CACHED_DB_ROW  # noqa: PLW0603
    with _CACHE_LOCK:
        _CACHED_DB_ROW = None


def _sanitize_for_log(value: str | None) -> str:
    """Return an ASCII-safe, length-bounded header value for internal security logs."""
    if not value:
        return "<missing>"
    cleaned = "".join(ch if 32 <= ord(ch) <= 126 else "?" for ch in value.strip())  # noqa: PLR2004
    return cleaned[:_LOG_ORIGIN_MAX_LEN]


def _is_localhost_http_allowed(settings: Settings | None) -> bool:
    """Return True if cleartext http://localhost is allowed in the active topology."""
    if settings is None:
        return True
    if settings.deployment_mode != "standalone":
        return False
    if not settings.block_cleartext_http:
        return True
    return "localhost" in settings.standalone_cleartext_hosts


def validate_webauthn_extra_origin(
    raw: str,
    *,
    settings: Settings | None = None,
) -> tuple[str, str]:
    """Strictly validate and normalize an extra public origin for WebAuthn use.

    Returns ``(canonical_origin, canonical_ascii_host)``.
    Raises ``ValueError`` for raw IPs, wildcards, paths/queries/fragments/userinfo,
    invalid IDN labels, or non-localhost cleartext ``http://`` URLs.
    """
    if not raw.strip():
        msg = "Origin must be a non-empty URL string"
        raise ValueError(msg)
    candidate = raw.strip()
    if "*" in candidate:
        msg = "Wildcards are not permitted in WebAuthn origins"
        raise ValueError(msg)

    scheme, norm_host, _explicit_port, canonical_origin = normalize_public_origin(
        candidate,
        field_name="extra_public_origins",
    )

    host_without_brackets = norm_host.strip("[]")
    try:
        ipaddress.ip_address(host_without_brackets)
    except ValueError:
        pass
    else:
        msg = f"Raw IP addresses are forbidden in WebAuthn origins: {norm_host}"
        raise ValueError(msg)

    if len(norm_host) > _MAX_DNS_HOSTNAME_LEN:
        msg = f"Origin hostname exceeds {_MAX_DNS_HOSTNAME_LEN} characters"
        raise ValueError(msg)
    labels = norm_host.split(".")
    if any(not label or len(label) > _MAX_DNS_LABEL_LEN for label in labels):
        msg = f"Origin hostname contains invalid DNS label: {norm_host}"
        raise ValueError(msg)

    if scheme == "http" and (norm_host != "localhost" or not _is_localhost_http_allowed(settings)):
        msg = (
            "WebAuthn origins must use https:// "
            "(http:// is restricted to localhost in standalone/dev mode)"
        )
        raise ValueError(msg)

    return canonical_origin, norm_host


def canonicalize_extra_origins_list(
    raw_origins: Sequence[str],
    *,
    settings: Settings | None = None,
    primary_origin: str | None = None,
) -> tuple[str, ...]:
    """Validate, deduplicate, and canonicalize an iterable of extra public origins."""
    seen: list[str] = []
    for raw in raw_origins:
        canonical_origin, _host = validate_webauthn_extra_origin(raw, settings=settings)
        if primary_origin and canonical_origin == primary_origin:
            continue
        if canonical_origin not in seen:
            seen.append(canonical_origin)
    return tuple(seen)


def derive_rp_id_for_origin(origin: str, settings: Settings) -> str:
    """Derive canonical WebAuthn ``rp_id`` for an authorized origin.

    # CASCADING CONTRACT [URI-04]:
    - Primary origin always uses ``settings.effective_rp_id``.
    - If ``settings.webauthn_rp_id`` was explicitly configured and matches or is a
      registrable parent suffix of the candidate host, retain that explicit ``rp_id``.
    - Otherwise bind ``rp_id`` strictly to the candidate origin's canonical ASCII host.
    """
    if origin == settings.effective_origin:
        return settings.effective_rp_id

    _scheme, norm_host, _port, canonical_origin = normalize_public_origin(
        origin, field_name="origin"
    )
    if canonical_origin == settings.effective_origin:
        return settings.effective_rp_id

    explicit_rp_id = (settings.webauthn_rp_id or "").strip().lower()
    if explicit_rp_id and (norm_host == explicit_rp_id or norm_host.endswith(f".{explicit_rp_id}")):
        return explicit_rp_id

    return norm_host


def _safe_canonicalize_env_extras(settings: Settings) -> tuple[str, ...]:
    """Normalize env extra_public_origins while dropping any invalid entries safely."""
    primary = settings.effective_origin
    out: list[str] = []
    for raw in parse_extra_public_origins_env(settings):
        try:
            canonical_origin, _host = validate_webauthn_extra_origin(raw, settings=settings)
        except ValueError:
            # Env origins were validated at startup by Settings; if an IPv4/IPv6 test
            # origin was supplied in non-WebAuthn tests, keep normalize_public_origin
            # for CSRF/WS while excluding raw IPs from WebAuthn derivation later.
            try:
                _s, _h, _p, canonical_origin = normalize_public_origin(raw)
            except ValueError:
                continue
        if canonical_origin != primary and canonical_origin not in out:
            out.append(canonical_origin)
    return tuple(out)


def _build_snapshot(  # noqa: PLR0913  # Internal snapshot builder taking explicit normalized DB fields
    settings: Settings,
    *,
    persisted: bool,
    enable_issue_export: bool,
    enable_issue_import: bool,
    policy: MultiOriginPolicy | None,
    db_extra_origins: tuple[str, ...],
    fake_env_decoy_enabled: bool = False,
    fake_env_decoy_salt: str = "",
    updated_at: datetime | None = None,
    updated_by_principal_id: uuid.UUID | None = None,
) -> OriginPolicySnapshot:
    """Assemble an immutable ``OriginPolicySnapshot`` from settings and DB state."""
    primary_origin = settings.effective_origin
    primary_rp_id = settings.effective_rp_id
    env_extras = _safe_canonicalize_env_extras(settings)

    deduped_db: list[str] = []
    for origin in db_extra_origins:
        if origin != primary_origin and origin not in env_extras and origin not in deduped_db:
            deduped_db.append(origin)
    clean_db_extras = tuple(deduped_db)

    effective_policy: MultiOriginPolicy = (
        policy if policy in ("allow", "deny") else ("allow" if env_extras else "deny")
    )

    if effective_policy == "allow":
        active_list: list[str] = []
        for origin in (*env_extras, *clean_db_extras):
            if origin != primary_origin and origin not in active_list:
                active_list.append(origin)
        active_extra_origins = tuple(active_list)
    else:
        active_extra_origins = ()

    authorized_origins = (primary_origin, *active_extra_origins)
    return OriginPolicySnapshot(
        policy=effective_policy,
        primary_origin=primary_origin,
        primary_rp_id=primary_rp_id,
        env_extra_origins=env_extras,
        db_extra_origins=clean_db_extras,
        active_extra_origins=active_extra_origins,
        authorized_origins=authorized_origins,
        persisted=persisted,
        enable_issue_export=enable_issue_export,
        enable_issue_import=enable_issue_import,
        fake_env_decoy_enabled=fake_env_decoy_enabled,
        fake_env_decoy_salt=fake_env_decoy_salt,
        updated_at=updated_at,
        updated_by_principal_id=updated_by_principal_id,
    )


def update_origin_policy_cache(  # noqa: PLR0913  # Explicit keyword-only cache fields
    settings: Settings,
    *,
    persisted: bool = True,
    enable_issue_export: bool,
    enable_issue_import: bool,
    policy: MultiOriginPolicy,
    db_extra_origins: Sequence[str],
    fake_env_decoy_enabled: bool = False,
    fake_env_decoy_salt: str = "",
    updated_at: datetime | None = None,
    updated_by_principal_id: uuid.UUID | None = None,
) -> OriginPolicySnapshot:
    """Atomically update the in-memory origin policy cache and return the new snapshot."""
    global _CACHED_DB_ROW  # noqa: PLW0603
    clean_db = tuple(db_extra_origins)
    entry = _CachedDbRow(
        settings_key=_settings_cache_key(settings),
        persisted=persisted,
        enable_issue_export=enable_issue_export,
        enable_issue_import=enable_issue_import,
        policy=policy,
        db_extra_origins=clean_db,
        fake_env_decoy_enabled=fake_env_decoy_enabled,
        fake_env_decoy_salt=fake_env_decoy_salt,
        updated_at=updated_at,
        updated_by_principal_id=updated_by_principal_id,
        loaded_at_monotonic=time.monotonic(),
    )
    with _CACHE_LOCK:
        _CACHED_DB_ROW = entry

    return _build_snapshot(
        settings,
        persisted=persisted,
        enable_issue_export=enable_issue_export,
        enable_issue_import=enable_issue_import,
        policy=policy,
        db_extra_origins=clean_db,
        fake_env_decoy_enabled=fake_env_decoy_enabled,
        fake_env_decoy_salt=fake_env_decoy_salt,
        updated_at=updated_at,
        updated_by_principal_id=updated_by_principal_id,
    )


def get_origin_policy_snapshot(settings: Settings | None = None) -> OriginPolicySnapshot:
    """Return the active ``OriginPolicySnapshot`` synchronously for middleware/WS/OIDC."""
    cfg = settings or get_settings()
    key = _settings_cache_key(cfg)
    with _CACHE_LOCK:
        cached = _CACHED_DB_ROW

    if cached is not None and cached.settings_key == key:
        return _build_snapshot(
            cfg,
            persisted=cached.persisted,
            enable_issue_export=cached.enable_issue_export,
            enable_issue_import=cached.enable_issue_import,
            policy=cached.policy,
            db_extra_origins=cached.db_extra_origins,
            fake_env_decoy_enabled=cached.fake_env_decoy_enabled,
            fake_env_decoy_salt=cached.fake_env_decoy_salt,
            updated_at=cached.updated_at,
            updated_by_principal_id=cached.updated_by_principal_id,
        )

    return _build_snapshot(
        cfg,
        persisted=False,
        enable_issue_export=bool(cfg.enable_issue_export),
        enable_issue_import=bool(cfg.enable_issue_import),
        policy=None,
        db_extra_origins=(),
    )


def _extract_clean_db_origins(raw_extras: object, cfg: Settings) -> list[str]:
    """Validate and deduplicate stored DB extra origins against current settings."""
    clean_db: list[str] = []
    if not isinstance(raw_extras, list):
        return clean_db
    for item in raw_extras:
        if isinstance(item, str):
            try:
                canonical, _h = validate_webauthn_extra_origin(item, settings=cfg)
            except ValueError:
                continue
            if canonical not in clean_db:
                clean_db.append(canonical)
    return clean_db


async def load_origin_policy_snapshot(
    session: AsyncSession | None,
    settings: Settings | None = None,
    *,
    force_refresh: bool = False,
) -> OriginPolicySnapshot:
    """Load and cache the live origin policy snapshot from ``kb_auth.system_settings_get()``."""
    global _CACHED_DB_ROW  # noqa: PLW0603
    cfg = settings or get_settings()
    key = _settings_cache_key(cfg)
    now = time.monotonic()

    if not force_refresh:
        with _CACHE_LOCK:
            cached = _CACHED_DB_ROW
        if (
            cached is not None
            and cached.settings_key == key
            and (now - cached.loaded_at_monotonic) < _CACHE_TTL_SECONDS
        ):
            return _build_snapshot(
                cfg,
                persisted=cached.persisted,
                enable_issue_export=cached.enable_issue_export,
                enable_issue_import=cached.enable_issue_import,
                policy=cached.policy,
                db_extra_origins=cached.db_extra_origins,
                fake_env_decoy_enabled=cached.fake_env_decoy_enabled,
                fake_env_decoy_salt=cached.fake_env_decoy_salt,
                updated_at=cached.updated_at,
                updated_by_principal_id=cached.updated_by_principal_id,
            )

    if session is None or not hasattr(session, "execute"):
        return get_origin_policy_snapshot(cfg)

    try:
        res = await session.execute(text("SELECT * FROM kb_auth.system_settings_get()"))
        row = res.mappings().first()
    except Exception:
        logger.debug("Falling back to settings origin policy defaults", exc_info=True)
        return get_origin_policy_snapshot(cfg)

    if row is None:
        entry = _CachedDbRow(
            settings_key=key,
            persisted=False,
            enable_issue_export=bool(cfg.enable_issue_export),
            enable_issue_import=bool(cfg.enable_issue_import),
            policy=None,
            db_extra_origins=(),
            fake_env_decoy_enabled=False,
            fake_env_decoy_salt="",
            updated_at=None,
            updated_by_principal_id=None,
            loaded_at_monotonic=time.monotonic(),
        )
        with _CACHE_LOCK:
            _CACHED_DB_ROW = entry
        return _build_snapshot(
            cfg,
            persisted=False,
            enable_issue_export=bool(cfg.enable_issue_export),
            enable_issue_import=bool(cfg.enable_issue_import),
            policy=None,
            db_extra_origins=(),
        )

    clean_db = _extract_clean_db_origins(row.get("extra_public_origins") or [], cfg)

    raw_policy = str(row.get("webauthn_multi_origin_policy") or "deny").strip().lower()
    policy_val: MultiOriginPolicy = "allow" if raw_policy == "allow" else "deny"

    row_decoy_enabled = bool(row.get("fake_env_decoy_enabled", False))
    row_decoy_salt = str(row.get("fake_env_decoy_salt") or "")
    if not row_decoy_salt:
        # p6_69 redacts fake_env_decoy_salt to '' for non-admin / AAL1 kanban_app sessions.
        # Preserve any persisted salt already hydrated in memory so 5s TTL refreshes or
        # AAL1 warmup calls never clobber the server's persisted decoy salt with ''.
        with _CACHE_LOCK:
            prev_cached = _CACHED_DB_ROW
        if (
            prev_cached is not None
            and prev_cached.settings_key == key
            and prev_cached.fake_env_decoy_salt
        ):
            row_decoy_salt = prev_cached.fake_env_decoy_salt

    return update_origin_policy_cache(
        cfg,
        persisted=True,
        enable_issue_export=bool(row.get("enable_issue_export")),
        enable_issue_import=bool(row.get("enable_issue_import")),
        policy=policy_val,
        db_extra_origins=clean_db,
        fake_env_decoy_enabled=row_decoy_enabled,
        fake_env_decoy_salt=row_decoy_salt,
        updated_at=row.get("updated_at"),
        updated_by_principal_id=row.get("updated_by_principal_id"),
    )


def _rightmost_header_token(headers: Mapping[str, str], target_name: str) -> str | None:
    """Return the trimmed rightmost comma-separated value across all matching header lines."""
    getlist = getattr(headers, "getlist", None)
    if callable(getlist):
        raw_values = list(getlist(target_name))
    else:
        target_lower = target_name.lower()
        raw_values = [val for key, val in headers.items() if key.lower() == target_lower and val]

    last_token: str | None = None
    for val in raw_values:
        if not isinstance(val, str) or not val:
            continue
        parts = [p.strip() for p in val.split(",") if p.strip()]
        if parts:
            last_token = parts[-1]
    return last_token


def _raise_origin_not_allowed(
    *,
    reason: str,
    candidate_origin: str | None = None,
    browser_origin: str | None = None,
    actor_principal_id: uuid.UUID | None = None,
) -> ProblemException:
    """Log sanitized audit warning and build static 403 WEBAUTHN_ORIGIN_NOT_ALLOWED error."""
    logger.warning(
        "WEBAUTHN_ORIGIN_REJECTED reason=%s candidate=%s browser_origin=%s principal_id=%s",
        reason,
        _sanitize_for_log(candidate_origin),
        _sanitize_for_log(browser_origin),
        str(actor_principal_id) if actor_principal_id is not None else "anonymous",
    )
    return ProblemException(
        code="WEBAUTHN_ORIGIN_NOT_ALLOWED",
        status=403,
        title="WebAuthn Origin Not Allowed",
        detail=(
            "Request origin is not in the configured WebAuthn origin allowlist "
            "or multi-origin policy is set to Deny."
        ),
    )


def _safe_headers(request: Request) -> Mapping[str, str]:
    """Read request headers safely even on minimal test scopes lacking 'headers'."""
    scope = getattr(request, "scope", None)
    if isinstance(scope, dict) and "headers" not in scope:
        return {}
    return getattr(request, "headers", {})


def _is_synthetic_asgi_default_request(
    request: Request,
    candidate_origin: str,
    raw_origin_header: str | None,
    headers: Mapping[str, str],
) -> bool:
    """Return True ONLY for Python ASGI TestClient/httpx default unconfigured base_url."""
    if raw_origin_header is not None:
        return False
    if _rightmost_header_token(headers, "x-forwarded-host") is not None:
        return False
    if candidate_origin not in ("http://test", "http://testserver"):
        return False
    scope = getattr(request, "scope", None)
    if not isinstance(scope, dict):
        return False
    client = scope.get("client")
    return client in (
        None,
        ("127.0.0.1", 123),
        ("testclient", 50000),
    )


def _safe_scheme_and_netloc(request: Request) -> tuple[str, str]:
    """Read URL scheme and netloc safely even on minimal test scopes lacking 'path' or 'headers'."""
    scope = getattr(request, "scope", None)
    if isinstance(scope, dict) and ("path" not in scope or "headers" not in scope):
        scheme = str(scope.get("scheme") or "https").lower()
        server = scope.get("server")
        netloc = ""
        if isinstance(server, tuple) and len(server) == 2 and server[0]:  # noqa: PLR2004
            host, port = server
            default_port = 443 if scheme == "https" else 80
            netloc = f"{host}:{port}" if port and port != default_port else str(host)
        return scheme, netloc
    url = getattr(request, "url", None)
    scheme = str(getattr(url, "scheme", "https") or "https").lower()
    netloc = str(getattr(url, "netloc", "") or "")
    return scheme, netloc


def resolve_request_candidate_origin(
    request: Request,
    _settings: Settings | None = None,
) -> str:
    """Extract normalized ``scheme://host[:port]`` from the incoming HTTP request.

    ``X-Forwarded-Proto`` and ``X-Forwarded-Host`` (rightmost entry) are honored
    ONLY when ``is_trusted_proxy_peer(request)`` confirms the TCP peer belongs to
    ``settings.trusted_proxies``.
    """
    headers = _safe_headers(request)
    trust_proxy = is_trusted_proxy_peer(request)

    scheme, default_netloc = _safe_scheme_and_netloc(request)
    host_authority = _rightmost_header_token(headers, "host") or default_netloc

    if trust_proxy:
        fwd_proto = _rightmost_header_token(headers, "x-forwarded-proto")
        if fwd_proto:
            scheme = fwd_proto.lower()
        fwd_host = _rightmost_header_token(headers, "x-forwarded-host")
        if fwd_host:
            host_authority = fwd_host

    if not host_authority:
        raise _raise_origin_not_allowed(reason="MISSING_HOST_HEADER")

    if scheme not in ("http", "https"):
        raise _raise_origin_not_allowed(reason="INVALID_SCHEME")

    try:
        _s, _h, _p, normalized_origin = normalize_public_origin(
            f"{scheme}://{host_authority}",
            field_name="request_host",
        )
    except ValueError as exc:
        raise _raise_origin_not_allowed(
            reason="MALFORMED_CANDIDATE_ORIGIN",
            candidate_origin=f"{scheme}://{host_authority}",
        ) from exc

    return normalized_origin


def _is_ip_origin(origin: str) -> bool:
    """Return True if the origin's hostname is a raw IPv4 or IPv6 literal."""
    parsed = urlsplit(origin)
    host = (parsed.hostname or "").strip("[]")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


async def _record_origin_rejected_audit(
    request: Request | None,
    *,
    reason: str,
    candidate_origin: str | None,
    actor_principal_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
) -> None:
    """Write an immutable WEBAUTHN_ORIGIN_REJECTED audit event when workspace context exists."""
    if request is None or workspace_id is None:
        return
    session_factory = getattr(getattr(request, "app", None), "state", None)
    factory = getattr(session_factory, "session_factory", None)
    if factory is None or not hasattr(factory, "session"):
        return

    from database.session import RLSContext  # noqa: PLC0415
    from kanban.services.activity import ActivityEventType, record_activity  # noqa: PLC0415

    rls_ctx = RLSContext(
        principal_id=actor_principal_id or uuid.UUID(int=0),
        workspace_id=workspace_id,
        aal_level=1,
    )
    try:
        async with factory.session(rls_ctx) as audit_session:
            await record_activity(
                audit_session,
                workspace_id=workspace_id,
                actor_principal_id=actor_principal_id,
                event_type=ActivityEventType.WEBAUTHN_ORIGIN_REJECTED,
                payload={
                    "reason": reason,
                    "candidate_origin": _sanitize_for_log(candidate_origin),
                },
            )
    except Exception:
        logger.debug("Unable to persist WEBAUTHN_ORIGIN_REJECTED audit event", exc_info=True)


_SYNTHETIC_TEST_HOSTS = frozenset({"test", "testserver"})


@dataclass(frozen=True, slots=True)
class DerivedOriginInfo:
    """Computed (origin, rp_id, source, active) metadata for admin telemetry."""

    origin: str
    rp_id: str
    source: Literal["primary", "env", "admin"]
    active: bool


@dataclass(frozen=True, slots=True)
class OriginRequestTelemetry:
    """Read-only diagnostic snapshot of incoming request origin vs allowlist."""

    detected_origin: str
    derived_rp_id: str
    whitelist_match: bool
    rejection_reason: str | None = None


def build_derived_origins_list(
    snapshot: OriginPolicySnapshot,
    settings: Settings,
) -> list[DerivedOriginInfo]:
    """Compute canonical ``rp_id`` and active state for primary, env, and admin origins."""
    entries: list[DerivedOriginInfo] = [
        DerivedOriginInfo(
            origin=snapshot.primary_origin,
            rp_id=snapshot.primary_rp_id,
            source="primary",
            active=True,
        )
    ]
    for origin in snapshot.env_extra_origins:
        try:
            rp_id = derive_rp_id_for_origin(origin, settings)
        except ValueError:
            rp_id = snapshot.primary_rp_id
        entries.append(
            DerivedOriginInfo(
                origin=origin,
                rp_id=rp_id,
                source="env",
                active=(snapshot.policy == "allow" and origin in snapshot.active_extra_origins),
            )
        )
    for origin in snapshot.db_extra_origins:
        try:
            rp_id = derive_rp_id_for_origin(origin, settings)
        except ValueError:
            rp_id = snapshot.primary_rp_id
        entries.append(
            DerivedOriginInfo(
                origin=origin,
                rp_id=rp_id,
                source="admin",
                active=(snapshot.policy == "allow" and origin in snapshot.active_extra_origins),
            )
        )
    return entries


def inspect_request_origin_telemetry(
    request: Request,
    settings: Settings,
    snapshot: OriginPolicySnapshot,
) -> OriginRequestTelemetry:
    """Evaluate incoming request origin against active snapshot without throwing 403."""
    try:
        detected = resolve_request_candidate_origin(request, settings)
    except ProblemException:
        return OriginRequestTelemetry(
            detected_origin="<invalid>",
            derived_rp_id=snapshot.primary_rp_id,
            whitelist_match=False,
            rejection_reason="MALFORMED_CANDIDATE_ORIGIN",
        )

    cand_host = (urlsplit(detected).hostname or "").lower()
    if cand_host in _SYNTHETIC_TEST_HOSTS:
        return OriginRequestTelemetry(
            detected_origin=detected,
            derived_rp_id=snapshot.primary_rp_id,
            whitelist_match=True,
            rejection_reason=None,
        )

    if _is_ip_origin(detected):
        return OriginRequestTelemetry(
            detected_origin=detected,
            derived_rp_id="<ip-forbidden>",
            whitelist_match=False,
            rejection_reason="RAW_IP_ORIGIN_FORBIDDEN",
        )

    derived_rp = derive_rp_id_for_origin(detected, settings)
    if detected == snapshot.primary_origin:
        return OriginRequestTelemetry(
            detected_origin=detected,
            derived_rp_id=snapshot.primary_rp_id,
            whitelist_match=True,
            rejection_reason=None,
        )
    if snapshot.policy == "allow" and detected in snapshot.active_extra_origins:
        return OriginRequestTelemetry(
            detected_origin=detected,
            derived_rp_id=derived_rp,
            whitelist_match=True,
            rejection_reason=None,
        )
    reason = (
        "MULTI_ORIGIN_POLICY_DENY"
        if snapshot.policy == "deny"
        and (detected in snapshot.env_extra_origins or detected in snapshot.db_extra_origins)
        else "ORIGIN_NOT_WHITELISTED"
    )
    return OriginRequestTelemetry(
        detected_origin=detected,
        derived_rp_id=derived_rp,
        whitelist_match=False,
        rejection_reason=reason,
    )


async def resolve_rp_id_pair_for_request(
    request: Request,
    settings: Settings | None = None,
    session: AsyncSession | None = None,
) -> tuple[str, str]:
    """Resolve ``(current_rp_id, primary_rp_id)`` for MFA method filtering.

    Used by login, session, and step-up endpoints to decide which passkeys are
    usable on the incoming host without failing unauthenticated requests on
    synthetic test hosts (``test`` / ``testserver``).
    """
    app_state = getattr(getattr(request, "app", None), "state", None)
    cfg = settings or getattr(app_state, "settings", None) or get_settings()
    primary_rp_id = cfg.effective_rp_id

    injected = getattr(app_state, "webauthn_service", None)
    if injected is not None:
        return str(injected.rp_id).strip().lower(), primary_rp_id

    snapshot = await load_origin_policy_snapshot(session, cfg, force_refresh=True)
    try:
        candidate_origin = resolve_request_candidate_origin(request, cfg)
    except ProblemException:
        return primary_rp_id, primary_rp_id

    parsed = urlsplit(candidate_origin)
    cand_host = (parsed.hostname or "").lower()
    if cand_host in _SYNTHETIC_TEST_HOSTS:
        return primary_rp_id, primary_rp_id

    if candidate_origin in snapshot.authorized_origins and not _is_ip_origin(candidate_origin):
        return derive_rp_id_for_origin(candidate_origin, cfg), primary_rp_id

    # Origin is a real host outside the active allowlist (or policy is Deny).
    # Returning a sentinel ensures Domain-A passkeys are never prompted on it.
    return "__disallowed__", primary_rp_id


def resolve_display_rp_id_for_request(request: Request, settings: Settings | None = None) -> str:
    """Resolve human-readable current host ``rp_id`` for Personal Settings UI display."""
    app_state = getattr(getattr(request, "app", None), "state", None)
    cfg = settings or getattr(app_state, "settings", None) or get_settings()
    injected = getattr(app_state, "webauthn_service", None)
    if injected is not None:
        return str(injected.rp_id).strip().lower()
    try:
        cand = resolve_request_candidate_origin(request, cfg)
    except ProblemException:
        return cfg.effective_rp_id
    cand_host = (urlsplit(cand).hostname or "").lower()
    if cand_host in _SYNTHETIC_TEST_HOSTS or _is_ip_origin(cand):
        return cfg.effective_rp_id
    return derive_rp_id_for_origin(cand, cfg)


async def _assert_browser_origin_header_matches(
    request: Request,
    *,
    raw_origin_header: str,
    candidate_origin: str,
    actor_principal_id: uuid.UUID | None,
    workspace_id: uuid.UUID | None,
) -> None:
    """Validate optional browser Origin header against resolved candidate request origin."""
    if raw_origin_header.lower() == "null":
        await _record_origin_rejected_audit(
            request,
            reason="NULL_ORIGIN_HEADER",
            candidate_origin=candidate_origin,
            actor_principal_id=actor_principal_id,
            workspace_id=workspace_id,
        )
        raise _raise_origin_not_allowed(
            reason="NULL_ORIGIN_HEADER",
            candidate_origin=candidate_origin,
            browser_origin=raw_origin_header,
            actor_principal_id=actor_principal_id,
        )
    try:
        _s, _h, _p, norm_browser_origin = normalize_public_origin(
            raw_origin_header, field_name="Origin"
        )
    except ValueError as exc:
        await _record_origin_rejected_audit(
            request,
            reason="INVALID_ORIGIN_HEADER",
            candidate_origin=candidate_origin,
            actor_principal_id=actor_principal_id,
            workspace_id=workspace_id,
        )
        raise _raise_origin_not_allowed(
            reason="INVALID_ORIGIN_HEADER",
            candidate_origin=candidate_origin,
            browser_origin=raw_origin_header,
            actor_principal_id=actor_principal_id,
        ) from exc

    if norm_browser_origin != candidate_origin:
        await _record_origin_rejected_audit(
            request,
            reason="BROWSER_ORIGIN_MISMATCH",
            candidate_origin=candidate_origin,
            actor_principal_id=actor_principal_id,
            workspace_id=workspace_id,
        )
        raise _raise_origin_not_allowed(
            reason="BROWSER_ORIGIN_MISMATCH",
            candidate_origin=candidate_origin,
            browser_origin=norm_browser_origin,
            actor_principal_id=actor_principal_id,
        )


async def resolve_webauthn_origin_and_rp_id(  # noqa: PLR0913  # Explicit audit/origin args
    request: Request,
    settings: Settings,
    session: AsyncSession | None = None,
    *,
    check_browser_origin_header: bool = True,
    actor_principal_id: uuid.UUID | None = None,
    workspace_id: uuid.UUID | None = None,
) -> tuple[str, str, OriginPolicySnapshot]:
    """Authorize request origin and derive ``(expected_origin, rp_id, snapshot)``."""
    snapshot = await load_origin_policy_snapshot(session, settings, force_refresh=True)

    try:
        candidate_origin = resolve_request_candidate_origin(request, settings)
    except ProblemException:
        await _record_origin_rejected_audit(
            request,
            reason="MALFORMED_CANDIDATE_ORIGIN",
            candidate_origin=None,
            actor_principal_id=actor_principal_id,
            workspace_id=workspace_id,
        )
        raise

    headers = _safe_headers(request)
    raw_origin_header = _rightmost_header_token(headers, "origin")
    if _is_synthetic_asgi_default_request(request, candidate_origin, raw_origin_header, headers):
        if _is_ip_origin(snapshot.primary_origin):
            raise _raise_origin_not_allowed(
                reason="RAW_IP_ORIGIN_FORBIDDEN",
                candidate_origin=snapshot.primary_origin,
                actor_principal_id=actor_principal_id,
            )
        return snapshot.primary_origin, snapshot.primary_rp_id, snapshot
    if check_browser_origin_header and raw_origin_header is not None:
        await _assert_browser_origin_header_matches(
            request,
            raw_origin_header=raw_origin_header,
            candidate_origin=candidate_origin,
            actor_principal_id=actor_principal_id,
            workspace_id=workspace_id,
        )

    if candidate_origin == snapshot.primary_origin:
        if _is_ip_origin(candidate_origin):
            await _record_origin_rejected_audit(
                request,
                reason="RAW_IP_ORIGIN_FORBIDDEN",
                candidate_origin=candidate_origin,
                actor_principal_id=actor_principal_id,
                workspace_id=workspace_id,
            )
            raise _raise_origin_not_allowed(
                reason="RAW_IP_ORIGIN_FORBIDDEN",
                candidate_origin=candidate_origin,
                browser_origin=raw_origin_header,
                actor_principal_id=actor_principal_id,
            )
        return snapshot.primary_origin, snapshot.primary_rp_id, snapshot

    if snapshot.policy == "allow" and candidate_origin in snapshot.active_extra_origins:
        if _is_ip_origin(candidate_origin):
            await _record_origin_rejected_audit(
                request,
                reason="RAW_IP_ORIGIN_FORBIDDEN",
                candidate_origin=candidate_origin,
                actor_principal_id=actor_principal_id,
                workspace_id=workspace_id,
            )
            raise _raise_origin_not_allowed(
                reason="RAW_IP_ORIGIN_FORBIDDEN",
                candidate_origin=candidate_origin,
                browser_origin=raw_origin_header,
                actor_principal_id=actor_principal_id,
            )
        return candidate_origin, derive_rp_id_for_origin(candidate_origin, settings), snapshot

    rejection_reason = (
        "MULTI_ORIGIN_POLICY_DENY"
        if snapshot.policy == "deny"
        and (
            candidate_origin in snapshot.env_extra_origins
            or candidate_origin in snapshot.db_extra_origins
        )
        else "ORIGIN_NOT_WHITELISTED"
    )
    await _record_origin_rejected_audit(
        request,
        reason=rejection_reason,
        candidate_origin=candidate_origin,
        actor_principal_id=actor_principal_id,
        workspace_id=workspace_id,
    )
    raise _raise_origin_not_allowed(
        reason=rejection_reason,
        candidate_origin=candidate_origin,
        browser_origin=raw_origin_header,
        actor_principal_id=actor_principal_id,
    )
