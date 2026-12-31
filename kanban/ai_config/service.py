# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""AI provider configuration service: key custody and air-gap enforcement (KB-P5-05a)."""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import time
import urllib.parse
import uuid
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Final

import httpx
from sqlalchemy import delete, select, text

from database.models.ai import AIProviderConfig, AITokenLedger
from database.session import (
    RLSContext,
    RLSContextError,
    RLSSessionFactory,
    UnboundRLSSessionError,
)
from kanban.ai_config.model_capabilities import (
    MIN_CONTEXT_TOKENS_LOWER,
    ParsedModelMetadata,
    compute_ollama_effective_ctx,
    evaluate_task_eligibility,
    normalize_openai_models_urls,
    parse_gemini_model_entry,
    parse_ollama_ps_metadata,
    parse_ollama_show_capabilities,
    parse_ollama_show_metadata,
    parse_openai_model_entry,
    try_parse_json_dict,
)
from kanban.ai_config.net_guard import (
    LOCAL_AND_PRIVATE_CIDRS,
    EgressDeniedError,
    Resolver,
    SSRFBlockedError,
    is_hard_denied,
    is_local_base_url,
    is_local_or_private_ip,
    is_private_lan_hostname,
    resolve_and_pin,
)
from kanban.security.envelope import (
    BLOB_VERSION,
    CODE_TAG_MISMATCH,
    NONCE_LENGTH_BYTES,
    EnvelopeDecryptError,
    KekProvider,
    SealedSecret,
    StaticKekProvider,
    open_bound,
    seal_bound,
)
from kanban.security.scrubber import scrub_text

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from sqlalchemy.ext.asyncio import AsyncSession

_ALLOWED_PROVIDER_KINDS: Final[frozenset[str]] = frozenset(
    {"openai", "ollama", "gemini", "fixture"}
)
_CLOUD_PROVIDER_KINDS: Final[frozenset[str]] = frozenset({"openai", "gemini"})
_RESIDENCY_REGEX: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9:._-]{1,64}$")
_LOOPBACK_HOSTS: Final[frozenset[str]] = frozenset({"127.0.0.1", "::1", "localhost"})

_MAX_DISPLAY_NAME_LEN: Final[int] = 80
_MAX_MODELS_LEN: Final[int] = 32
_IPV6_VERSION: Final[int] = 6
_MAX_PORT_NUMBER: Final[int] = 65535
_MAX_BASE_PATH_SEGMENTS: Final[int] = 8
_SAFE_BASE_PATH_SEGMENT_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._-]{1,64}\Z")
_FORBIDDEN_BASE_PATH_CHARS: Final[frozenset[str]] = frozenset({"%", "@", "?", "#", "\\"})
_ASCII_SPACE_ORD: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F
_MAX_TOKEN_CAP: Final[int] = 10_000_000_000
_HTTP_200: Final[int] = 200
_HTTP_401: Final[int] = 401
_HTTP_403: Final[int] = 403
_HTTP_404: Final[int] = 404
_MAX_PROBE_RAW_SNIPPET_SCAN: Final[int] = 4096
_MAX_PROBE_SNIPPET_LEN: Final[int] = 200
_MIN_ACTIVE_KEY_REDACT_LEN: Final[int] = 4


class AirGapViolation(Exception):  # noqa: N818
    """Raised when external cloud provider egress is attempted under active air-gap mode."""

    def __init__(
        self,
        message: str = "Outbound cloud egress is denied under air-gap mode",
        code: str = "AIR_GAP_EGRESS_DENIED",
    ) -> None:
        """Initialize AirGapViolation with diagnostic code and message."""
        super().__init__(message)
        self.code = code
        self.message = message


class EnvelopeIntegrityError(EnvelopeDecryptError):
    """Raised when GCM authentication tag verification fails (e.g., bit flipped or tampered)."""

    def __init__(
        self,
        code: str = CODE_TAG_MISMATCH,
        message: str = "Envelope integrity check failed (authentication tag mismatch)",
    ) -> None:
        """Initialize EnvelopeIntegrityError with diagnostic code and message."""
        super().__init__(code)
        self.message = message


class AIConfigValidationError(ValueError):
    """Raised when an AI provider configuration fails validation constraints."""


class AIConfigNotFoundError(KeyError):
    """Raised when the requested AI provider configuration is not found."""


def build_ai_provider_aad(
    config_id: uuid.UUID | str,
    workspace_id: uuid.UUID | str,
    provider_kind: str,
) -> bytes:
    """Construct canonical Additional Authenticated Data (AAD) for provider row binding."""
    # CASCADING CONTRACT [CRYP-04]: Frozen AES-GCM AAD for ai_provider_configs API keys.
    return f"{config_id}|{workspace_id}|{provider_kind}".encode()


def _validate_base_url_host(parsed: urllib.parse.SplitResult) -> None:
    host = (parsed.hostname or "").strip("[]").lower().rstrip(".")
    if not host:
        msg = "base_url must contain a valid host"
        raise AIConfigValidationError(msg)

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None

    if ip is not None:
        if is_hard_denied(ip):
            msg = f"base_url must not target link-local, multicast, or metadata address '{host}'"
            raise AIConfigValidationError(msg)
        if parsed.scheme != "https" and not is_local_or_private_ip(ip):
            msg = (
                "base_url must use HTTPS unless targeting loopback (127.0.0.1, ::1, localhost) "
                f"or private LAN (got {host})"
            )
            raise AIConfigValidationError(msg)
    elif parsed.scheme != "https" and not is_private_lan_hostname(host):
        msg = (
            "base_url must use HTTPS unless targeting loopback (127.0.0.1, ::1, localhost) "
            "or private LAN"
        )
        raise AIConfigValidationError(msg)


def validate_base_url(base_url: str | None) -> str | None:
    """Validate base URL scheme, absence of userinfo/query/fragment, and private LAN rules."""
    if base_url is None:
        return None
    trimmed = base_url.strip()
    if not trimmed:
        return None

    parsed = urllib.parse.urlsplit(trimmed)
    if parsed.scheme not in ("http", "https"):
        msg = f"base_url scheme must be 'http' or 'https' (got {parsed.scheme!r})"
        raise AIConfigValidationError(msg)

    if parsed.username or parsed.password:
        msg = "base_url must not contain userinfo"
        raise AIConfigValidationError(msg)

    if parsed.query:
        msg = "base_url must not contain query parameters"
        raise AIConfigValidationError(msg)

    if parsed.fragment:
        msg = "base_url must not contain fragment"
        raise AIConfigValidationError(msg)

    _validate_base_url_host(parsed)
    return trimmed


def _default_base_url(provider_kind: str) -> str:
    """Return canonical default base URL for the normalized provider_kind."""
    norm_kind = provider_kind.strip().lower()
    if norm_kind == "ollama":
        return "http://127.0.0.1:11434"
    if norm_kind == "gemini":
        return "https://generativelanguage.googleapis.com"
    return "https://api.openai.com/v1"


def _base_url_origin(provider_kind: str, base_url: str | None) -> tuple[str, str, int]:
    """Return canonical RFC-6454 origin tuple (scheme, host, port) for base_url."""
    effective = (
        base_url.strip()
        if base_url is not None and base_url.strip()
        else _default_base_url(provider_kind)
    )
    parsed = urllib.parse.urlsplit(effective)
    scheme = parsed.scheme.lower()
    raw_host = (parsed.hostname or "").strip("[]").lower().rstrip(".")
    try:
        host = str(ipaddress.ip_address(raw_host))
    except ValueError:
        host = raw_host
    default_port = 443 if scheme == "https" else 80
    port = parsed.port or default_port
    return (scheme, host, port)


def _scrub_probe_text(raw: str, *, active_key: str = "") -> str:
    """Scrub known secret patterns and redact any remaining raw/encoded active_key."""
    if not raw:
        return ""
    cleaned = scrub_text(raw)
    if len(active_key) >= _MIN_ACTIVE_KEY_REDACT_LEN:
        cleaned = cleaned.replace(active_key, "[REDACTED:API_KEY]")
        encoded_key = urllib.parse.quote(active_key, safe="")
        if encoded_key != active_key:
            cleaned = cleaned.replace(encoded_key, "[REDACTED:API_KEY]")
    return cleaned


def _scrub_probe_snippet(
    raw: str,
    *,
    active_key: str = "",
    max_len: int = _MAX_PROBE_SNIPPET_LEN,
) -> str:
    """Bound, redact, and scrub upstream HTTP error bodies to safe probe snippets."""
    if not raw:
        return ""
    bounded = raw[:_MAX_PROBE_RAW_SNIPPET_SCAN]
    return _scrub_probe_text(bounded, active_key=active_key)[:max_len]


def _validate_fields(
    provider_kind: str,
    display_name: str,
    model_allowlist: list[str],
    residency_tier: str,
    base_url: str | None,
) -> None:
    """Validate provider configuration field constraints against schema invariants."""
    norm_kind = provider_kind.strip().lower()
    if norm_kind not in _ALLOWED_PROVIDER_KINDS:
        msg = f"provider_kind must be one of {sorted(_ALLOWED_PROVIDER_KINDS)}"
        raise AIConfigValidationError(msg)

    name = display_name.strip()
    if not (1 <= len(name) <= _MAX_DISPLAY_NAME_LEN):
        msg = f"display_name length must be between 1 and {_MAX_DISPLAY_NAME_LEN} (got {len(name)})"
        raise AIConfigValidationError(msg)

    if not (1 <= len(model_allowlist) <= _MAX_MODELS_LEN):
        msg = f"model_allowlist cardinality must be between 1 and {_MAX_MODELS_LEN}"
        raise AIConfigValidationError(msg)

    for idx, model in enumerate(model_allowlist):
        if not model.strip():
            msg = f"model_allowlist entry at index {idx} must be a non-empty string"
            raise AIConfigValidationError(msg)

    tier = residency_tier.strip()
    if not _RESIDENCY_REGEX.match(tier):
        msg = f"residency_tier must match '^[a-z0-9:._-]{{1,64}}$' (got {residency_tier!r})"
        raise AIConfigValidationError(msg)

    validate_base_url(base_url)


def _check_air_gap(
    provider_kind: str,
    base_url: str | None = None,
    *,
    air_gap_mode: bool | None,
) -> None:
    """Enforce air-gap policy: cloud providers are forbidden unless targeting local endpoints."""
    norm_kind = provider_kind.strip().lower()
    if air_gap_mode is True:
        if norm_kind == "ollama" and base_url is not None and base_url.strip():
            if not is_local_base_url(base_url):
                msg = "Air-gap mode is active: ollama base_url must target loopback or private LAN"
                raise AirGapViolation(msg, code="AIR_GAP_EGRESS_DENIED")
            return
        if norm_kind == "openai" and is_local_base_url(base_url):
            return
        if norm_kind in _CLOUD_PROVIDER_KINDS:
            msg = (
                f"Air-gap mode is active: outbound cloud egress to provider '{provider_kind}' "
                f"is strictly prohibited"
            )
            raise AirGapViolation(msg, code="AIR_GAP_EGRESS_DENIED")


_HTTP_OK = 200
_HTTP_BAD_REQUEST = 400
_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403
_HTTP_NOT_FOUND = 404


def _validate_and_rebuild_base_path(raw_path: str) -> str:
    """Validate base_url path segments strictly and return canonical normalized path."""
    if any(
        ord(ch) < _ASCII_SPACE_ORD
        or ord(ch) == _ASCII_DEL_ORD
        or ch.isspace()
        or ch in _FORBIDDEN_BASE_PATH_CHARS
        for ch in raw_path
    ):
        msg = "base_url path contains forbidden characters"
        raise AIConfigValidationError(msg)

    if raw_path in ("", "/"):
        return ""

    if "//" in raw_path:
        msg = "base_url path must not contain empty segments"
        raise AIConfigValidationError(msg)

    trimmed = raw_path.removeprefix("/").removesuffix("/")
    if not trimmed:
        return ""

    segments = trimmed.split("/")
    if len(segments) > _MAX_BASE_PATH_SEGMENTS:
        msg = f"base_url path exceeds maximum of {_MAX_BASE_PATH_SEGMENTS} segments"
        raise AIConfigValidationError(msg)

    for seg in segments:
        if not seg or seg in (".", "..") or not _SAFE_BASE_PATH_SEGMENT_RE.fullmatch(seg):
            msg = "base_url path contains invalid or traversal segment"
            raise AIConfigValidationError(msg)

    return "/" + "/".join(urllib.parse.quote(seg, safe="") for seg in segments)


def _validate_pinned_ip(
    raw_pinned: object,
    host: str,
) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Validate resolve_and_pin output as a concrete, non-hard-denied IP address."""
    pinned_ip: ipaddress.IPv4Address | ipaddress.IPv6Address
    if isinstance(raw_pinned, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
        pinned_ip = raw_pinned
    elif isinstance(raw_pinned, str):
        cleaned = raw_pinned.strip().strip("[]")
        try:
            pinned_ip = ipaddress.ip_address(cleaned)
        except ValueError as exc:
            msg = f"Invalid pinned IP '{raw_pinned}' resolved for host '{host}'"
            raise SSRFBlockedError(msg, code="SSRF_BLOCKED") from exc
    else:
        msg = f"Unexpected pinned IP value resolved for host '{host}'"
        raise SSRFBlockedError(msg, code="SSRF_BLOCKED")

    if is_hard_denied(pinned_ip):
        msg = f"Host '{host}' resolved to hard-denied IP '{pinned_ip}'"
        raise SSRFBlockedError(msg, code="SSRF_BLOCKED")
    return pinned_ip


class AIProviderConfigService:
    """Service managing envelope-encrypted AI provider configurations and air-gap policy."""

    def __init__(
        self,
        session: AsyncSession | None,
        kek_provider: KekProvider | None = None,
        resolver: Resolver | None = None,
        *,
        secret_session_factory: RLSSessionFactory | None = None,
    ) -> None:
        """Initialize service with active database session, KEK provider, and secret pool."""
        self._session = session
        if kek_provider is None:
            try:
                from kanban.security.keys import KeyMaterialError, load_key_material  # noqa: PLC0415

                km = load_key_material()
                kek_provider = StaticKekProvider(
                    {km.master_kek_kid: km.master_kek},
                    current=km.master_kek_kid,
                )
            except (KeyMaterialError, KeyError, ValueError, RuntimeError, TypeError, OSError):
                kek_provider = None
        self._kek = kek_provider
        self._resolver = resolver
        self._secret_session_factory = secret_session_factory

    @staticmethod
    def _seal_key_material(
        config_id: uuid.UUID,
        workspace_id: uuid.UUID,
        provider_kind: str,
        api_key: bytearray | bytes | str,
        kek_provider: KekProvider | None,
    ) -> tuple[bytes, bytes, bytes, str]:
        """Wrap plaintext API key using AES-256-GCM envelope encryption and zero source bytes."""
        if kek_provider is None:
            msg = "No KEK provider configured for AI provider secret sealing"
            raise RuntimeError(msg)
        if isinstance(api_key, str):
            raw_key = bytearray(api_key.encode("utf-8"))
        elif isinstance(api_key, bytes):
            raw_key = bytearray(api_key)
        else:
            raw_key = api_key

        try:
            aad = build_ai_provider_aad(config_id, workspace_id, provider_kind)
            sealed = seal_bound(bytes(raw_key), aad, kek_provider)

            blob = sealed.encrypted_secret_blob
            nonce = blob[1 : 1 + NONCE_LENGTH_BYTES]
            wrapped_key = blob[1 + NONCE_LENGTH_BYTES :]
            wrapped_dek = sealed.wrapped_dek
            dek_kid = sealed.dek_kid

            return wrapped_key, nonce, wrapped_dek, dek_kid
        finally:
            if isinstance(api_key, bytearray):
                for idx in range(len(api_key)):
                    api_key[idx] = 0
            if raw_key is not api_key:
                for idx in range(len(raw_key)):
                    raw_key[idx] = 0

    @staticmethod
    def _unwrap_key_material(  # noqa: PLR0913, PLR0917
        config_id: uuid.UUID,
        workspace_id: uuid.UUID,
        provider_kind: str,
        wrapped_api_key: bytes,
        api_key_nonce: bytes,
        wrapped_dek: bytes,
        dek_kid: str,
        kek_provider: KekProvider | None,
    ) -> bytearray:
        """Unwrap and authenticate encrypted API key returning a mutable bytearray."""
        if kek_provider is None:
            msg = "No KEK provider configured for AI provider secret unwrapping"
            raise RuntimeError(msg)
        aad = build_ai_provider_aad(config_id, workspace_id, provider_kind)
        encrypted_blob = bytes([BLOB_VERSION]) + api_key_nonce + wrapped_api_key
        sealed = SealedSecret(
            encrypted_secret_blob=encrypted_blob,
            wrapped_dek=wrapped_dek,
            dek_kid=dek_kid,
        )

        try:
            return open_bound(sealed, aad, kek_provider)
        except EnvelopeDecryptError as exc:
            raise EnvelopeIntegrityError(
                code=exc.code,
                message=f"Envelope integrity check failed: {exc.code}",
            ) from exc

    async def create_config(  # noqa: PLR0913
        self,
        workspace_id: uuid.UUID,
        provider_kind: str,
        display_name: str,
        model_allowlist: list[str],
        *,
        residency_tier: str = "default",
        project_id: uuid.UUID | None = None,
        base_url: str | None = None,
        priority: int = 100,
        settings_json: dict[str, Any] | None = None,
        api_key: bytearray | bytes | str | None = None,
        is_enabled: bool = True,
        air_gap_mode: bool | None = None,
        config_id: uuid.UUID | None = None,
    ) -> AIProviderConfig:
        """Create and persist a new AI provider configuration."""
        _validate_fields(
            provider_kind=provider_kind,
            display_name=display_name,
            model_allowlist=model_allowlist,
            residency_tier=residency_tier,
            base_url=base_url,
        )
        _check_air_gap(provider_kind, base_url=base_url, air_gap_mode=air_gap_mode)

        assigned_id = config_id if config_id is not None else uuid.uuid4()
        norm_kind = provider_kind.strip().lower()

        wrapped_key: bytes | None = None
        nonce: bytes | None = None
        wrapped_dek: bytes | None = None
        dek_kid: str | None = None

        if api_key is not None:
            wrapped_key, nonce, wrapped_dek, dek_kid = self._seal_key_material(
                config_id=assigned_id,
                workspace_id=workspace_id,
                provider_kind=norm_kind,
                api_key=api_key,
                kek_provider=self._kek,
            )

        config = AIProviderConfig(
            id=assigned_id,
            workspace_id=workspace_id,
            project_id=project_id,
            provider_kind=norm_kind,
            display_name=display_name.strip(),
            base_url=base_url.strip() if base_url else None,
            model_allowlist=[m.strip() for m in model_allowlist],
            residency_tier=residency_tier.strip(),
            priority=priority,
            settings_json=settings_json if settings_json is not None else {},
            wrapped_api_key=wrapped_key,
            api_key_nonce=nonce,
            wrapped_dek=wrapped_dek,
            dek_kid=dek_kid,
            is_enabled=is_enabled,
        )

        app_session = self._require_app_session()
        app_session.add(config)
        await app_session.flush()
        return config

    async def update_config(  # noqa: C901, PLR0912, PLR0913
        self,
        config_id: uuid.UUID,
        *,
        display_name: str | None = None,
        model_allowlist: list[str] | None = None,
        residency_tier: str | None = None,
        base_url: str | None = None,
        priority: int | None = None,
        settings_json: dict[str, Any] | None = None,
        api_key: bytearray | bytes | str | None = None,
        clear_api_key: bool = False,
        is_enabled: bool | None = None,
        air_gap_mode: bool | None = None,
    ) -> AIProviderConfig:
        """Update an existing AI provider configuration."""
        config = await self.get_config(config_id)
        if config is None:
            msg = f"AIProviderConfig {config_id} not found"
            raise AIConfigNotFoundError(msg)

        if air_gap_mode is not None:
            effective_base_url = base_url if base_url is not None else config.base_url
            _check_air_gap(
                config.provider_kind,
                base_url=effective_base_url,
                air_gap_mode=air_gap_mode,
            )

        if display_name is not None:
            name = display_name.strip()
            if not (1 <= len(name) <= _MAX_DISPLAY_NAME_LEN):
                msg = (
                    f"display_name length must be between 1 and {_MAX_DISPLAY_NAME_LEN} "
                    f"(got {len(name)})"
                )
                raise AIConfigValidationError(msg)
            config.display_name = name

        if model_allowlist is not None:
            if not (1 <= len(model_allowlist) <= _MAX_MODELS_LEN):
                msg = (
                    f"model_allowlist cardinality must be between 1 and {_MAX_MODELS_LEN} "
                    f"(got {len(model_allowlist)})"
                )
                raise AIConfigValidationError(msg)
            config.model_allowlist = [m.strip() for m in model_allowlist]

        if residency_tier is not None:
            tier = residency_tier.strip()
            if not _RESIDENCY_REGEX.match(tier):
                msg = f"residency_tier must match '^[a-z0-9:._-]{{1,64}}$' (got {tier!r})"
                raise AIConfigValidationError(msg)
            config.residency_tier = tier

        base_url_origin_changed = False
        if base_url is not None:
            validated_base_url = validate_base_url(base_url)
            base_url_origin_changed = _base_url_origin(
                config.provider_kind, validated_base_url
            ) != _base_url_origin(config.provider_kind, config.base_url)
            config.base_url = validated_base_url

        if priority is not None:
            config.priority = priority

        if settings_json is not None:
            config.settings_json = settings_json

        if is_enabled is not None:
            config.is_enabled = is_enabled

        if clear_api_key or (base_url_origin_changed and api_key is None):
            config.wrapped_api_key = None
            config.api_key_nonce = None
            config.wrapped_dek = None
            config.dek_kid = None
        elif api_key is not None:
            wrapped_key, nonce, wrapped_dek, dek_kid = self._seal_key_material(
                config_id=config.id,
                workspace_id=config.workspace_id,
                provider_kind=config.provider_kind,
                api_key=api_key,
                kek_provider=self._kek,
            )
            config.wrapped_api_key = wrapped_key
            config.api_key_nonce = nonce
            config.wrapped_dek = wrapped_dek
            config.dek_kid = dek_kid

        app_session = self._require_app_session()
        await app_session.flush()
        return config

    async def disable_config(self, config_id: uuid.UUID) -> AIProviderConfig:
        """Mark configuration row as disabled without deleting records."""
        return await self.update_config(config_id, is_enabled=False)

    async def delete_config(self, config_id: uuid.UUID) -> None:
        """Delete an AI provider configuration row and cascaded ledgers."""
        app_session = self._require_app_session()
        stmt = delete(AIProviderConfig).where(AIProviderConfig.id == config_id)
        await app_session.execute(stmt)
        await app_session.flush()

    async def get_config(self, config_id: uuid.UUID) -> AIProviderConfig | None:
        """Retrieve configuration row by primary key."""
        app_session = self._require_app_session()
        stmt = select(AIProviderConfig).where(AIProviderConfig.id == config_id)
        result = await app_session.execute(stmt)
        return result.scalars().first()

    async def list_configs(
        self,
        workspace_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
        *,
        include_projects: bool = True,
    ) -> list[AIProviderConfig]:
        """List provider configurations for workspace, optionally filtered by project."""
        app_session = self._require_app_session()
        stmt = select(AIProviderConfig).where(AIProviderConfig.workspace_id == workspace_id)
        if project_id is not None:
            stmt = stmt.where(AIProviderConfig.project_id == project_id)
        elif not include_projects:
            stmt = stmt.where(AIProviderConfig.project_id.is_(None))
        stmt = stmt.order_by(AIProviderConfig.priority.asc(), AIProviderConfig.created_at.asc())
        result = await app_session.execute(stmt)
        return list(result.scalars().all())

    def to_public_dict(self, config: AIProviderConfig) -> dict[str, Any]:
        """Convert configuration to public dictionary with zero secret leakage."""
        return {
            "id": str(config.id),
            "workspace_id": str(config.workspace_id),
            "project_id": str(config.project_id) if config.project_id is not None else None,
            "provider_kind": config.provider_kind,
            "display_name": config.display_name,
            "base_url": config.base_url,
            "model_allowlist": list(config.model_allowlist),
            "residency_tier": config.residency_tier,
            "priority": config.priority,
            "settings_json": dict(config.settings_json or {}),
            "is_enabled": config.is_enabled,
            "api_key_set": bool(config.wrapped_api_key is not None),
            "created_at": config.created_at.isoformat(),
            "updated_at": config.updated_at.isoformat(),
        }

    @staticmethod
    def _build_secret_read_only_context(caller_ctx: RLSContext) -> RLSContext:
        """Clone caller RLSContext with read_only=True and all narrowing fields intact."""
        ws_allow = (
            frozenset()
            if getattr(caller_ctx, "_deny_all_workspaces", False)
            else caller_ctx.credential_workspaces
        )
        proj_allow = (
            frozenset()
            if getattr(caller_ctx, "_deny_all_projects", False)
            else caller_ctx.credential_projects
        )
        return RLSContext(
            principal_id=caller_ctx.principal_id,
            workspace_id=caller_ctx.workspace_id,
            token_scopes=caller_ctx.token_scopes,
            aal_level=caller_ctx.aal_level,
            user_access_hash=caller_ctx.user_access_hash,
            agent_principal_id=caller_ctx.agent_principal_id,
            ephemeral_project_id=caller_ctx.ephemeral_project_id,
            read_only=True,
            credential_workspaces=ws_allow,
            credential_projects=proj_allow,
            credential_capability_mask=caller_ctx.credential_capability_mask,
            credential_boundary=caller_ctx.credential_boundary,
        )

    def _require_app_session(self) -> AsyncSession:
        """Return active app-role AsyncSession or fail closed."""
        if self._session is None:
            msg = "An active RLS database session is required for this operation"
            raise UnboundRLSSessionError(msg)
        return self._session

    async def unwrap_api_key(
        self,
        config_id: uuid.UUID,
        *,
        secret_override: tuple[bytes, bytes, bytes, str] | None = None,
        rls_context: RLSContext | None = None,
        preloaded_meta: tuple[uuid.UUID, str] | None = None,
    ) -> bytearray:
        """Unwrap envelope-encrypted API key via isolated kanban_agent_runtime secret pool."""
        if preloaded_meta is not None:
            ws_id, kind = preloaded_meta
        else:
            app_session = self._require_app_session()
            cfg_stmt = text(
                "SELECT workspace_id, provider_kind FROM ai_provider_configs WHERE id = :cid"
            )
            cfg_res = await app_session.execute(cfg_stmt, {"cid": config_id})
            cfg_row = cfg_res.mappings().first()
            if cfg_row is None:
                if secret_override is None:
                    msg = f"No secret or configuration found for config {config_id}"
                else:
                    msg = f"AI provider config {config_id} not found"
                raise AIConfigNotFoundError(msg)
            ws_id = cfg_row["workspace_id"]
            kind = str(cfg_row["provider_kind"])

        if secret_override is not None:
            wrapped_key, nonce, wrapped_dek, dek_kid = secret_override
        else:
            fn_stmt = text(
                "SELECT wrapped_api_key, api_key_nonce, wrapped_dek, dek_kid "
                "FROM public.ai_provider_secret(:cid)"
            )
            if self._secret_session_factory is not None:
                caller_ctx = (
                    rls_context
                    if rls_context is not None
                    else (self._session.info.get("rls_context") if self._session else None)
                )
                if not isinstance(caller_ctx, RLSContext):
                    msg = (
                        "Caller RLSContext is required for isolated kanban_agent_runtime "
                        "secret unwrap"
                    )
                    raise UnboundRLSSessionError(msg)
                if caller_ctx.workspace_id != ws_id:
                    msg = "RLSContext workspace_id does not match AI provider config workspace"
                    raise RLSContextError(msg)
                secret_ctx = self._build_secret_read_only_context(caller_ctx)
                async with self._secret_session_factory.session(secret_ctx) as secret_session:
                    res = await secret_session.execute(fn_stmt, {"cid": config_id})
                    row = res.mappings().first()
            else:
                app_session = self._require_app_session()
                res = await app_session.execute(fn_stmt, {"cid": config_id})
                row = res.mappings().first()

            if row is None or row["wrapped_api_key"] is None:
                msg = f"No secret or configuration found for config {config_id}"
                raise AIConfigNotFoundError(msg)

            wrapped_key = bytes(row["wrapped_api_key"])
            nonce = bytes(row["api_key_nonce"])
            wrapped_dek = bytes(row["wrapped_dek"])
            dek_kid = str(row["dek_kid"])

        return self._unwrap_key_material(
            config_id=config_id,
            workspace_id=ws_id,
            provider_kind=kind,
            wrapped_api_key=wrapped_key,
            api_key_nonce=nonce,
            wrapped_dek=wrapped_dek,
            dek_kid=dek_kid,
            kek_provider=self._kek,
        )

    async def get_budgets(
        self,
        provider_config_id: uuid.UUID,
        project_id: uuid.UUID | None = None,
    ) -> list[AITokenLedger]:
        """List active and historical token ledger rows for provider config."""
        app_session = self._require_app_session()
        stmt = select(AITokenLedger).where(AITokenLedger.provider_config_id == provider_config_id)
        if project_id is not None:
            stmt = stmt.where(AITokenLedger.project_id == project_id)
        stmt = stmt.order_by(AITokenLedger.period_start.desc(), AITokenLedger.period_kind.asc())
        result = await app_session.execute(stmt)
        return list(result.scalars().all())

    async def set_budget(  # noqa: PLR0912, PLR0913
        self,
        workspace_id: uuid.UUID,
        provider_config_id: uuid.UUID,
        period_kind: str,
        token_cap: int,
        *,
        project_id: uuid.UUID | None = None,
        now_dt: datetime | None = None,
    ) -> AITokenLedger:
        """Upsert current-period token ledger cap for daily or monthly period."""
        app_session = self._require_app_session()
        if period_kind not in ("daily", "monthly"):
            msg = f"period_kind must be 'daily' or 'monthly' (got {period_kind!r})"
            raise AIConfigValidationError(msg)
        if not (0 <= token_cap <= _MAX_TOKEN_CAP):
            msg = f"token_cap must be between 0 and {_MAX_TOKEN_CAP} (got {token_cap})"
            raise AIConfigValidationError(msg)

        current_utc = now_dt.astimezone(UTC) if now_dt is not None else datetime.now(UTC)
        if period_kind == "daily":
            p_start = current_utc.date()
        else:
            p_start = date(current_utc.year, current_utc.month, 1)

        stmt = select(AITokenLedger).where(
            AITokenLedger.workspace_id == workspace_id,
            AITokenLedger.provider_config_id == provider_config_id,
            AITokenLedger.period_kind == period_kind,
            AITokenLedger.period_start == p_start,
        )
        if project_id is not None:
            stmt = stmt.where(AITokenLedger.project_id == project_id)
        else:
            stmt = stmt.where(AITokenLedger.project_id.is_(None))

        res = await app_session.execute(stmt)
        existing = res.scalars().first()

        if existing is not None:
            if token_cap < existing.tokens_used + existing.tokens_reserved:
                msg = (
                    f"New token_cap ({token_cap}) is less than currently used + reserved tokens "
                    f"({existing.tokens_used + existing.tokens_reserved})"
                )
                raise AIConfigValidationError(msg)
            existing.token_cap = token_cap
            ledger = existing
        else:
            ledger = AITokenLedger(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                project_id=project_id,
                provider_config_id=provider_config_id,
                period_kind=period_kind,
                period_start=p_start,
                token_cap=token_cap,
                tokens_reserved=0,
                tokens_used=0,
            )
            app_session.add(ledger)

        future_stmt = select(AITokenLedger).where(
            AITokenLedger.workspace_id == workspace_id,
            AITokenLedger.provider_config_id == provider_config_id,
            AITokenLedger.period_kind == period_kind,
            AITokenLedger.period_start > p_start,
        )
        if project_id is not None:
            future_stmt = future_stmt.where(AITokenLedger.project_id == project_id)
        else:
            future_stmt = future_stmt.where(AITokenLedger.project_id.is_(None))

        fut_res = await app_session.execute(future_stmt)
        for fut in fut_res.scalars().all():
            if token_cap >= fut.tokens_used + fut.tokens_reserved:
                fut.token_cap = token_cap

        await app_session.flush()
        return ledger

    @staticmethod
    def _build_probe_model_summary(
        entries: list[tuple[str, ParsedModelMetadata, int | None, str | None, bool]],
    ) -> tuple[
        list[str],
        list[dict[str, str]],
        dict[str, dict[str, Any]],
        str | None,
        int | None,
    ]:
        """Filter eligible models, build excluded_models and model_capabilities maps."""
        eligible_models: list[str] = []
        excluded_models: list[dict[str, str]] = []
        capabilities: dict[str, dict[str, Any]] = {}
        flavors: list[str] = []
        max_ctxs: list[int] = []

        for model_id, meta, eff_ctx, source, ctx_known in entries:
            flavors.append(meta.backend_flavor)
            cap_ctx = (
                eff_ctx
                if eff_ctx is not None
                else (meta.slot_ctx_tokens or meta.native_max_ctx_tokens)
            )
            if cap_ctx is not None:
                max_ctxs.append(cap_ctx)
            capabilities[model_id] = {
                "backend_flavor": meta.backend_flavor,
                "native_max_ctx_tokens": meta.native_max_ctx_tokens,
                "slot_ctx_tokens": meta.slot_ctx_tokens,
                "effective_ctx_tokens": eff_ctx,
                "max_output_tokens": meta.max_output_tokens,
                "supports_tools": meta.supports_tools,
                "supports_vision": meta.supports_vision,
                "supports_thinking": meta.supports_thinking,
                "is_embedding": meta.is_embedding,
                "cpu_spill_detected": meta.cpu_spill_detected,
                "source": source,
            }
            eligible, reason_code, reason_msg = evaluate_task_eligibility(
                model=model_id,
                task_kind="agent_gate",
                is_embedding=meta.is_embedding,
                supports_tools=meta.supports_tools,
                effective_ctx_tokens=cap_ctx,
                max_output_tokens=meta.max_output_tokens,
                ctx_known=ctx_known,
            )
            if eligible:
                eligible_models.append(model_id)
            else:
                excluded_models.append(
                    {
                        "id": model_id,
                        "reason_code": reason_code or "MODEL_INELIGIBLE_FOR_TASK",
                        "message": reason_msg or f"Model '{model_id}' is ineligible",
                    }
                )

        backend_flavor = flavors[0] if flavors else None
        server_max_ctx = max(max_ctxs) if max_ctxs else None
        return eligible_models, excluded_models, capabilities, backend_flavor, server_max_ctx

    async def _probe_ollama_models(  # noqa: C901, PLR0913, PLR0915
        self,
        client: httpx.AsyncClient,
        *,
        pinned_base_url: str,
        base_headers: dict[str, str],
        extensions: dict[str, Any],
        active_key: str,
        settings_json: dict[str, Any] | None,
        start_time: float,
    ) -> dict[str, Any]:
        headers = dict(base_headers)
        if active_key:
            headers["Authorization"] = f"Bearer {active_key}"
        base = pinned_base_url.rstrip("/")

        # Best-effort /api/ps BEFORE /api/tags so last GET remains /api/tags
        ps_data: dict[str, Any] | None = None
        try:
            ps_resp = await client.get(f"{base}/api/ps", headers=headers, extensions=extensions)
            if ps_resp.status_code == _HTTP_OK:
                ps_data = try_parse_json_dict(ps_resp)
        except (httpx.TimeoutException, TimeoutError):
            raise
        except Exception:  # noqa: BLE001
            ps_data = None

        tags_url = f"{base}/api/tags"
        resp = await client.get(tags_url, headers=headers, extensions=extensions)
        latency = (time.monotonic() - start_time) * 1000.0
        if resp.status_code != _HTTP_OK:
            body_snip = _scrub_probe_snippet(resp.text, active_key=active_key)
            return {
                "ok": False,
                "latency_ms": round(latency, 2),
                "models": [],
                "model_count": 0,
                "error_code": f"HTTP_{resp.status_code}",
                "message": f"Ollama returned HTTP {resp.status_code}: {body_snip}",
            }

        data = resp.json()
        raw_names = [
            str(m["name"]) for m in data.get("models", []) if isinstance(m, dict) and "name" in m
        ]
        raw_pinned = settings_json.get("num_ctx") if settings_json else None
        pinned_num_ctx = (
            int(raw_pinned)
            if (
                isinstance(raw_pinned, int)
                and not isinstance(raw_pinned, bool)
                and raw_pinned >= MIN_CONTEXT_TOKENS_LOWER
            )
            else None
        )
        raw_cap = settings_json.get("max_context_tokens") if settings_json else None
        user_cap = (
            int(raw_cap)
            if (
                isinstance(raw_cap, int)
                and not isinstance(raw_cap, bool)
                and raw_cap >= MIN_CONTEXT_TOKENS_LOWER
            )
            else None
        )

        sem = asyncio.Semaphore(4)

        async def _inspect_one(
            name: str,
        ) -> tuple[str, ParsedModelMetadata, int | None, str | None, bool]:
            slot_ctx, cpu_spill = parse_ollama_ps_metadata(ps_data, name)
            native_max: int | None = None
            modelfile_ctx: int | None = None
            supports_tools: bool | None = None
            supports_vision: bool | None = None
            supports_thinking: bool | None = None
            is_embed = False
            async with sem:
                try:
                    show_resp = await client.post(
                        f"{base}/api/show",
                        json={"model": name},
                        headers=headers,
                        extensions=extensions,
                    )
                    if show_resp.status_code == _HTTP_OK:
                        show_data = try_parse_json_dict(show_resp)
                        if show_data is not None:
                            (
                                native_max,
                                modelfile_ctx,
                                supports_tools,
                                is_embed,
                            ) = parse_ollama_show_metadata(show_data, model_name=name)
                            show_caps = parse_ollama_show_capabilities(show_data)
                            supports_vision = show_caps["supports_vision"]
                            supports_thinking = show_caps["supports_thinking"]
                except Exception:
                    logger.debug("Ollama /api/show probe failed for %s", name, exc_info=True)
            if not is_embed:
                _, _, _, is_embed = parse_ollama_show_metadata(None, model_name=name)

            ctx_known = (
                pinned_num_ctx is not None
                or slot_ctx is not None
                or modelfile_ctx is not None
                or native_max is not None
            )
            eff_ctx: int | None = None
            source: str | None = None
            if ctx_known:
                eff_ctx, _send, source = compute_ollama_effective_ctx(
                    pinned_num_ctx=pinned_num_ctx,
                    user_cap=user_cap,
                    slot_ctx=slot_ctx,
                    cpu_spill=cpu_spill,
                    modelfile_num_ctx=modelfile_ctx,
                    native_max_ctx=native_max,
                )
            meta = ParsedModelMetadata(
                model_id=name,
                backend_flavor="ollama",
                native_max_ctx_tokens=native_max,
                slot_ctx_tokens=slot_ctx,
                modelfile_num_ctx=modelfile_ctx,
                supports_tools=supports_tools,
                supports_vision=supports_vision,
                supports_thinking=supports_thinking,
                is_embedding=is_embed,
                cpu_spill_detected=cpu_spill,
            )
            return name, meta, eff_ctx, source, ctx_known

        inspected = await asyncio.gather(*(_inspect_one(n) for n in raw_names))
        eligible, excluded, caps, flavor, server_max = self._build_probe_model_summary(
            list(inspected)
        )
        msg = f"Successfully connected to Ollama ({len(eligible)} models available)"
        return {
            "ok": True,
            "latency_ms": round(latency, 2),
            "models": eligible,
            "model_count": len(eligible),
            "error_code": None,
            "message": msg,
            "excluded_models": excluded,
            "model_capabilities": caps,
            "backend_flavor": flavor or "ollama",
            "server_max_ctx_tokens": server_max,
        }

    async def _probe_openai_models(  # noqa: C901, PLR0912, PLR0913, PLR0915
        self,
        client: httpx.AsyncClient,
        *,
        pinned_base_url: str,
        base_headers: dict[str, str],
        extensions: dict[str, Any],
        active_key: str,
        settings_json: dict[str, Any] | None,
        start_time: float,
    ) -> dict[str, Any]:
        base = pinned_base_url.rstrip("/")
        root_url, models_urls, _ = normalize_openai_models_urls(base)
        headers = dict(base_headers)
        if active_key:
            headers["Authorization"] = f"Bearer {active_key}"

        resp: httpx.Response | None = None
        data: dict[str, Any] | None = None
        auth_failed_resp: httpx.Response | None = None
        for m_url in models_urls:
            candidate = await client.get(m_url, headers=headers, extensions=extensions)
            if candidate.status_code in (_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN):
                auth_failed_resp = candidate
                resp = candidate
                break
            resp = candidate
            if candidate.status_code != _HTTP_OK:
                continue
            parsed_dict = try_parse_json_dict(candidate)
            if parsed_dict is not None and isinstance(parsed_dict.get("data"), list):
                data = parsed_dict
                break

        latency = (time.monotonic() - start_time) * 1000.0
        if auth_failed_resp is not None:
            return {
                "ok": False,
                "latency_ms": round(latency, 2),
                "models": [],
                "model_count": 0,
                "error_code": "UPSTREAM_AUTH_FAILED",
                "message": f"OpenAI authentication failed (HTTP {auth_failed_resp.status_code})",
            }
        if resp is None or resp.status_code != _HTTP_OK:
            status_code = resp.status_code if resp is not None else 500
            body_snip = (
                _scrub_probe_snippet(resp.text, active_key=active_key) if resp is not None else ""
            )
            return {
                "ok": False,
                "latency_ms": round(latency, 2),
                "models": [],
                "model_count": 0,
                "error_code": f"HTTP_{status_code}",
                "message": f"OpenAI returned HTTP {status_code}: {body_snip}",
            }
        if data is None:
            return {
                "ok": False,
                "latency_ms": round(latency, 2),
                "models": [],
                "model_count": 0,
                "error_code": "PROBE_ERROR",
                "message": "Upstream /models endpoint returned non-JSON response",
            }

        raw_entries = [m for m in data.get("data", []) if isinstance(m, dict) and "id" in m]
        parsed_entries = [parse_openai_model_entry(m) for m in raw_entries]

        has_owui_ollama = any(p.backend_flavor == "openwebui_ollama" for p in parsed_entries)
        has_llamacpp = any(p.backend_flavor == "llamacpp" for p in parsed_entries)

        owui_ps_data: dict[str, Any] | None = None
        if has_owui_ollama:
            try:
                ps_resp = await client.get(
                    f"{root_url}/ollama/api/ps", headers=headers, extensions=extensions
                )
                if ps_resp.status_code == _HTTP_OK:
                    owui_ps_data = try_parse_json_dict(ps_resp)
            except Exception:  # noqa: BLE001
                owui_ps_data = None

        llamacpp_n_ctx: int | None = None
        if has_llamacpp:
            try:
                props_resp = await client.get(
                    f"{root_url}/props", headers=headers, extensions=extensions
                )
                if props_resp.status_code == _HTTP_OK:
                    props_data = try_parse_json_dict(props_resp)
                    if props_data is not None:
                        dgs = props_data.get("default_generation_settings")
                        n_ctx_val = dgs.get("n_ctx") if isinstance(dgs, dict) else None
                        if isinstance(n_ctx_val, int) and not isinstance(n_ctx_val, bool):
                            llamacpp_n_ctx = n_ctx_val
            except Exception:
                logger.debug("llama.cpp /props probe failed", exc_info=True)

        raw_cap = settings_json.get("max_context_tokens") if settings_json else None
        user_cap = (
            int(raw_cap)
            if (
                isinstance(raw_cap, int)
                and not isinstance(raw_cap, bool)
                and raw_cap >= MIN_CONTEXT_TOKENS_LOWER
            )
            else None
        )

        sem = asyncio.Semaphore(4)

        async def _merge_owui_show(
            meta: ParsedModelMetadata,
        ) -> tuple[int | None, int | None, bool | None, bool | None, bool | None, bool]:
            native_max = meta.native_max_ctx_tokens
            mf_ctx = meta.modelfile_num_ctx
            s_tools = meta.supports_tools
            s_vision = meta.supports_vision
            s_thinking = meta.supports_thinking
            is_embed = meta.is_embedding
            async with sem:
                try:
                    show_resp = await client.post(
                        f"{root_url}/ollama/api/show",
                        json={"model": meta.model_id},
                        headers=headers,
                        extensions=extensions,
                    )
                    show_data = (
                        try_parse_json_dict(show_resp)
                        if show_resp.status_code == _HTTP_OK
                        else None
                    )
                    if show_data is not None:
                        s_native, s_mf, show_tools, show_embed = parse_ollama_show_metadata(
                            show_data, model_name=meta.model_id
                        )
                        show_caps = parse_ollama_show_capabilities(show_data)
                        native_max = native_max or s_native
                        mf_ctx = mf_ctx or s_mf
                        s_tools = show_tools if s_tools is None else s_tools
                        s_vision = show_caps["supports_vision"] if s_vision is None else s_vision
                        s_thinking = (
                            show_caps["supports_thinking"] if s_thinking is None else s_thinking
                        )
                        is_embed = is_embed or show_embed
                except Exception:
                    logger.debug("OpenWebUI /ollama/api/show probe failed", exc_info=True)
            return native_max, mf_ctx, s_tools, s_vision, s_thinking, is_embed

        async def _enrich_entry(
            meta: ParsedModelMetadata,
        ) -> tuple[str, ParsedModelMetadata, int | None, str | None, bool]:
            if meta.backend_flavor == "openwebui_ollama":
                slot_ctx, cpu_spill = parse_ollama_ps_metadata(owui_ps_data, meta.model_id)
                (
                    native_max,
                    mf_ctx,
                    s_tools,
                    s_vision,
                    s_thinking,
                    is_embed,
                ) = await _merge_owui_show(meta)

                enriched = ParsedModelMetadata(
                    model_id=meta.model_id,
                    backend_flavor="openwebui_ollama",
                    native_max_ctx_tokens=native_max,
                    slot_ctx_tokens=slot_ctx,
                    max_output_tokens=meta.max_output_tokens,
                    info_params_num_ctx=meta.info_params_num_ctx,
                    modelfile_num_ctx=mf_ctx,
                    supports_tools=s_tools,
                    supports_vision=s_vision,
                    supports_thinking=s_thinking,
                    is_embedding=is_embed,
                    cpu_spill_detected=cpu_spill,
                )
                ctx_known = (
                    meta.info_params_num_ctx is not None
                    or slot_ctx is not None
                    or mf_ctx is not None
                    or native_max is not None
                )
                if meta.info_params_num_ctx is not None:
                    eff_ctx = (
                        min(meta.info_params_num_ctx, user_cap)
                        if user_cap is not None
                        else meta.info_params_num_ctx
                    )
                    source = "openwebui_params"
                elif ctx_known:
                    eff_ctx, _send, source = compute_ollama_effective_ctx(
                        pinned_num_ctx=None,
                        user_cap=user_cap,
                        slot_ctx=slot_ctx,
                        cpu_spill=cpu_spill,
                        modelfile_num_ctx=mf_ctx,
                        native_max_ctx=native_max,
                    )
                else:
                    eff_ctx, source = None, None
                return meta.model_id, enriched, eff_ctx, source, ctx_known

            if meta.backend_flavor == "llamacpp" and llamacpp_n_ctx is not None:
                enriched = ParsedModelMetadata(
                    model_id=meta.model_id,
                    backend_flavor="llamacpp",
                    native_max_ctx_tokens=meta.native_max_ctx_tokens,
                    slot_ctx_tokens=llamacpp_n_ctx,
                    max_output_tokens=meta.max_output_tokens,
                    supports_tools=meta.supports_tools,
                    is_embedding=meta.is_embedding,
                )
                eff_ctx = min(llamacpp_n_ctx, user_cap) if user_cap else llamacpp_n_ctx
                return meta.model_id, enriched, eff_ctx, "llamacpp", True

            raw_ctx = meta.slot_ctx_tokens or meta.native_max_ctx_tokens
            eff_ctx = min(raw_ctx, user_cap) if (raw_ctx is not None and user_cap) else raw_ctx
            return (
                meta.model_id,
                meta,
                eff_ctx,
                meta.backend_flavor if raw_ctx is not None else None,
                raw_ctx is not None,
            )

        enriched_list = await asyncio.gather(*(_enrich_entry(p) for p in parsed_entries))
        eligible, excluded, caps, flavor, server_max = self._build_probe_model_summary(
            list(enriched_list)
        )
        msg = f"Successfully connected to OpenAI ({len(eligible)} models available)"
        return {
            "ok": True,
            "latency_ms": round(latency, 2),
            "models": eligible,
            "model_count": len(eligible),
            "error_code": None,
            "message": msg,
            "excluded_models": excluded,
            "model_capabilities": caps,
            "backend_flavor": flavor or "openai_compat",
            "server_max_ctx_tokens": server_max,
        }

    async def probe_provider(  # noqa: C901, PLR0911, PLR0912, PLR0913, PLR0915
        self,
        provider_kind: str,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        config_id: uuid.UUID | None = None,
        air_gap_mode: bool | None = None,
        resolver: Resolver | None = None,
        timeout_ms: int | None = None,
        settings_json: dict[str, Any] | None = None,
        preloaded_config: Mapping[str, Any] | None = None,
        rls_context: RLSContext | None = None,
    ) -> dict[str, Any]:
        """Probe upstream provider models and latency with zeroize key cleanup and SSRF defense."""
        norm_kind = provider_kind.strip().lower()

        # 1. Determine base URL
        resolved_base_url: str
        if base_url is not None and base_url.strip():
            try:
                validated = validate_base_url(base_url)
            except AIConfigValidationError as exc:
                return {
                    "ok": False,
                    "latency_ms": 0.0,
                    "models": [],
                    "model_count": 0,
                    "error_code": "INVALID_BASE_URL",
                    "message": str(exc),
                }
            if validated is None:
                return {
                    "ok": False,
                    "latency_ms": 0.0,
                    "models": [],
                    "model_count": 0,
                    "error_code": "INVALID_BASE_URL",
                    "message": "base_url must not be empty",
                }
            resolved_base_url = validated
        else:
            resolved_base_url = _default_base_url(norm_kind)

        # 2. Air gap validation
        try:
            _check_air_gap(norm_kind, base_url=resolved_base_url, air_gap_mode=air_gap_mode)
        except AirGapViolation as exc:
            return {
                "ok": False,
                "latency_ms": 0.0,
                "models": [],
                "model_count": 0,
                "error_code": "AIR_GAP_EGRESS_DENIED",
                "message": str(exc),
            }

        # 3. SSRF defense via resolve_and_pin and target reconstruction
        parsed = urllib.parse.urlsplit(resolved_base_url)
        host = (parsed.hostname or "").strip("[]").rstrip(".")
        is_https = parsed.scheme == "https"
        scheme = "https" if is_https else "http"
        default_port = 443 if is_https else 80
        try:
            parsed_port = parsed.port
        except ValueError as exc:
            return {
                "ok": False,
                "latency_ms": 0.0,
                "models": [],
                "model_count": 0,
                "error_code": "INVALID_BASE_URL",
                "message": f"Invalid base_url port: {exc}",
            }
        raw_port = parsed_port if parsed_port is not None else default_port
        safe_port = int(raw_port)
        if not (1 <= safe_port <= _MAX_PORT_NUMBER):
            return {
                "ok": False,
                "latency_ms": 0.0,
                "models": [],
                "model_count": 0,
                "error_code": "INVALID_BASE_URL",
                "message": "base_url port must be between 1 and 65535",
            }
        try:
            safe_base_path = _validate_and_rebuild_base_path(parsed.path)
        except AIConfigValidationError as exc:
            return {
                "ok": False,
                "latency_ms": 0.0,
                "models": [],
                "model_count": 0,
                "error_code": "INVALID_BASE_URL",
                "message": str(exc),
            }
        try:
            require_local = not is_https or norm_kind == "ollama" or air_gap_mode is True
            allowed_cidrs = LOCAL_AND_PRIVATE_CIDRS if require_local else None
            active_resolver = resolver if resolver is not None else self._resolver
            raw_pinned: Any = await resolve_and_pin(
                host,
                safe_port,
                allowed_cidrs=allowed_cidrs,
                resolver=active_resolver,
            )
            pinned_ip = _validate_pinned_ip(raw_pinned, host)

            if require_local and not is_local_or_private_ip(pinned_ip):
                msg = (
                    f"Endpoint '{host}' resolved to public IP '{pinned_ip}'; "
                    "egress is restricted to local/private addresses"
                )
                raise SSRFBlockedError(msg, code="SSRF_BLOCKED")
        except EgressDeniedError as exc:
            error_code = (
                "AIR_GAP_EGRESS_DENIED"
                if (
                    air_gap_mode is True
                    and norm_kind != "ollama"
                    and exc.code == "OLLAMA_CIDR_DENIED"
                )
                else exc.code
            )
            return {
                "ok": False,
                "latency_ms": 0.0,
                "models": [],
                "model_count": 0,
                "error_code": error_code,
                "message": str(exc),
            }

        # Zero DNS rebinding: construct literal pinned IP target URL and headers
        pinned_ip = ipaddress.ip_address(pinned_ip.packed)
        host_repr = f"[{pinned_ip}]" if pinned_ip.version == _IPV6_VERSION else str(pinned_ip)
        port_suffix = (
            f":{safe_port}" if (parsed_port is not None and safe_port != default_port) else ""
        )
        pinned_base_url = urllib.parse.urlunsplit(
            (scheme, f"{host_repr}{port_suffix}", safe_base_path, "", "")
        )

        host_in_header = f"[{host}]" if ":" in host and not host.startswith("[") else host
        host_header = (
            f"{host_in_header}:{safe_port}"
            if (parsed_port is not None and safe_port != default_port)
            else host_in_header
        )
        base_headers: dict[str, str] = {"Host": host_header}
        extensions: dict[str, Any] = {"sni_hostname": host} if is_https else {}

        # 4. Resolve API key with zeroize cleanup in finally
        key_material: bytearray | None = None
        active_key = ""
        try:
            if api_key is not None and api_key.strip():
                key_material = bytearray(api_key.encode("utf-8"))
            elif config_id is not None:
                cfg_meta: Mapping[str, Any] | None = preloaded_config
                if cfg_meta is None and self._session is not None:
                    cfg_meta_stmt = text(
                        "SELECT workspace_id, provider_kind, base_url, settings_json, dek_kid "
                        "FROM ai_provider_configs WHERE id = :cid"
                    )
                    cfg_meta_res = await self._session.execute(cfg_meta_stmt, {"cid": config_id})
                    raw_meta = cfg_meta_res.mappings().first()
                    cfg_meta = {str(k): v for k, v in raw_meta.items()} if raw_meta else None
                if cfg_meta is not None:
                    if settings_json is None and cfg_meta.get("settings_json"):
                        settings_json = dict(cfg_meta["settings_json"])
                    if cfg_meta.get("dek_kid") is not None:
                        saved_origin = _base_url_origin(
                            str(cfg_meta["provider_kind"]),
                            cfg_meta.get("base_url"),
                        )
                        if saved_origin != _base_url_origin(norm_kind, resolved_base_url):
                            return {
                                "ok": False,
                                "latency_ms": 0.0,
                                "models": [],
                                "model_count": 0,
                                "error_code": "PROBE_ORIGIN_MISMATCH",
                                "message": (
                                    "Saved API key cannot be probed against a different "
                                    "base_url origin"
                                ),
                            }
                        ws_meta = cfg_meta.get("workspace_id")
                        preloaded_meta = (
                            (ws_meta, str(cfg_meta["provider_kind"]))
                            if isinstance(ws_meta, uuid.UUID)
                            else None
                        )
                        try:
                            key_material = await self.unwrap_api_key(
                                config_id,
                                rls_context=rls_context,
                                preloaded_meta=preloaded_meta,
                            )
                        except AIConfigNotFoundError:
                            key_material = None

            active_key = key_material.decode("utf-8") if key_material is not None else ""

            if settings_json is None and config_id is not None and self._session is not None:
                cfg_stmt = text("SELECT settings_json FROM ai_provider_configs WHERE id = :cid")
                cfg_res = await self._session.execute(cfg_stmt, {"cid": config_id})
                row = cfg_res.first()
                if row is not None and row[0]:
                    settings_json = dict(row[0])

            effective_timeout_ms = (
                timeout_ms or (settings_json.get("timeout_ms") if settings_json else None) or 8000
            )
            probe_timeout_s = float(effective_timeout_ms) / 1000.0

            # 5. Dispatch upstream probe request
            start_time = time.monotonic()
            async with (
                asyncio.timeout(probe_timeout_s),
                httpx.AsyncClient(
                    follow_redirects=False,
                    trust_env=False,
                    timeout=httpx.Timeout(probe_timeout_s),
                ) as client,
            ):
                if norm_kind == "ollama":
                    return await self._probe_ollama_models(
                        client,
                        pinned_base_url=pinned_base_url,
                        base_headers=base_headers,
                        extensions=extensions,
                        active_key=active_key,
                        settings_json=settings_json,
                        start_time=start_time,
                    )

                if norm_kind == "gemini":
                    models_url = f"{pinned_base_url.rstrip('/')}/v1beta/models"
                    headers = dict(base_headers)
                    if active_key:
                        headers["x-goog-api-key"] = active_key
                    resp = await client.get(models_url, headers=headers, extensions=extensions)
                    latency = (time.monotonic() - start_time) * 1000.0
                    bad_statuses = (
                        _HTTP_BAD_REQUEST,
                        _HTTP_UNAUTHORIZED,
                        _HTTP_FORBIDDEN,
                    )
                    if active_key.startswith("AQ.") and resp.status_code in bad_statuses:
                        v_host = "aiplatform.googleapis.com"
                        v_port = 443
                        try:
                            v_raw_pinned: Any = await resolve_and_pin(
                                v_host,
                                v_port,
                                allowed_cidrs=allowed_cidrs,
                                resolver=active_resolver,
                            )
                            v_pinned_ip = _validate_pinned_ip(v_raw_pinned, v_host)
                            v_host_repr = (
                                f"[{v_pinned_ip}]"
                                if v_pinned_ip.version == _IPV6_VERSION
                                else str(v_pinned_ip)
                            )
                            vertex_url = (
                                f"https://{v_host_repr}/v1/publishers/google/"
                                "models/gemini-2.5-flash-lite:countTokens"
                            )
                            v_headers = {
                                "Host": v_host,
                                "x-goog-api-key": active_key,
                                "Content-Type": "application/json",
                            }
                            v_extensions: dict[str, Any] = {"sni_hostname": v_host}
                            v_resp = await client.post(
                                vertex_url,
                                headers=v_headers,
                                json={"contents": [{"parts": [{"text": "ping"}]}]},
                                extensions=v_extensions,
                            )
                            if v_resp.status_code == _HTTP_OK:
                                models = [
                                    "gemini-2.5-flash-lite",
                                    "gemini-2.5-flash",
                                    "gemini-2.5-pro",
                                ]
                                msg = (
                                    "Successfully connected to Gemini (Vertex Express) "
                                    f"({len(models)} models available)"
                                )
                                return {
                                    "ok": True,
                                    "latency_ms": round(
                                        (time.monotonic() - start_time) * 1000.0, 2
                                    ),
                                    "models": models,
                                    "model_count": len(models),
                                    "error_code": None,
                                    "message": msg,
                                    "backend_flavor": "gemini",
                                }
                        except EgressDeniedError as v_egress_exc:
                            return {
                                "ok": False,
                                "latency_ms": round((time.monotonic() - start_time) * 1000.0, 2),
                                "models": [],
                                "model_count": 0,
                                "error_code": v_egress_exc.code,
                                "message": str(v_egress_exc),
                            }
                        except Exception as v_exc:  # noqa: BLE001
                            logger.debug(
                                "Vertex express fallback probe failed: %s",
                                _scrub_probe_text(str(v_exc), active_key=active_key),
                            )
                    if resp.status_code in (_HTTP_UNAUTHORIZED, _HTTP_FORBIDDEN):
                        return {
                            "ok": False,
                            "latency_ms": round(latency, 2),
                            "models": [],
                            "model_count": 0,
                            "error_code": "UPSTREAM_AUTH_FAILED",
                            "message": f"Gemini authentication failed (HTTP {resp.status_code})",
                        }
                    if resp.status_code != _HTTP_OK:
                        body_snip = _scrub_probe_snippet(resp.text, active_key=active_key)
                        return {
                            "ok": False,
                            "latency_ms": round(latency, 2),
                            "models": [],
                            "model_count": 0,
                            "error_code": f"HTTP_{resp.status_code}",
                            "message": f"Gemini returned HTTP {resp.status_code}: {body_snip}",
                        }
                    data = resp.json()
                    gemini_entries = [
                        m for m in data.get("models", []) if isinstance(m, dict) and "name" in m
                    ]
                    parsed_gemini = [parse_gemini_model_entry(m) for m in gemini_entries]
                    gemini_tuples = [
                        (
                            p.model_id,
                            p,
                            p.native_max_ctx_tokens,
                            "gemini" if p.native_max_ctx_tokens is not None else None,
                            p.native_max_ctx_tokens is not None,
                        )
                        for p in parsed_gemini
                    ]
                    models, excluded, caps, _flavor, server_max = self._build_probe_model_summary(
                        gemini_tuples
                    )
                    msg = f"Successfully connected to Gemini ({len(models)} models available)"
                    return {
                        "ok": True,
                        "latency_ms": round(latency, 2),
                        "models": models,
                        "model_count": len(models),
                        "error_code": None,
                        "message": msg,
                        "excluded_models": excluded,
                        "model_capabilities": caps,
                        "backend_flavor": "gemini",
                        "server_max_ctx_tokens": server_max,
                    }

                # Default: openai-compatible inference endpoints (including Open WebUI)
                return await self._probe_openai_models(
                    client,
                    pinned_base_url=pinned_base_url,
                    base_headers=base_headers,
                    extensions=extensions,
                    active_key=active_key,
                    settings_json=settings_json,
                    start_time=start_time,
                )

        except httpx.ConnectError as exc:
            err_msg = _scrub_probe_text(str(exc), active_key=active_key)
            return {
                "ok": False,
                "latency_ms": 0.0,
                "models": [],
                "model_count": 0,
                "error_code": "CONNECTION_REFUSED",
                "message": f"Connection refused: {err_msg}",
            }
        except (httpx.TimeoutException, TimeoutError) as exc:
            lat = float(effective_timeout_ms if "effective_timeout_ms" in locals() else 8000.0)
            return {
                "ok": False,
                "latency_ms": lat,
                "models": [],
                "model_count": 0,
                "error_code": "UPSTREAM_TIMEOUT",
                "message": (
                    f"Connection timed out: {_scrub_probe_text(str(exc), active_key=active_key)}"
                ),
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "latency_ms": 0.0,
                "models": [],
                "model_count": 0,
                "error_code": "PROBE_ERROR",
                "message": _scrub_probe_text(str(exc), active_key=active_key),
            }
        finally:
            if key_material is not None:
                for idx in range(len(key_material)):
                    key_material[idx] = 0
