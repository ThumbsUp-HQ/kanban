# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Runtime settings and environment configuration for the Kanban platform."""

from __future__ import annotations

import ipaddress
import json
import os
import re
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Final, Literal, Self
from urllib.parse import urlparse, urlsplit

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

__all__ = [
    "MAX_TRASH_RETENTION_DAYS",
    "Settings",
    "get_settings",
    "is_air_gap_env_enabled",
    "normalize_public_origin",
    "parse_extra_public_origins_env",
    "resolve_air_gap_mode",
]

MAX_TRASH_RETENTION_DAYS: Final[int] = 365
MAX_SECURITY_CONTACT_LENGTH: Final[int] = 256
_ASCII_CONTROL_LIMIT: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_UTF16_SURROGATE_START: Final[int] = 0xD800
_UTF16_SURROGATE_END: Final[int] = 0xDFFF
_MAX_TCP_PORT: Final[int] = 65535
_FORBIDDEN_ORIGIN_CHARS: Final[frozenset[str]] = frozenset(
    {";", '"', "'", "*", "@", "\\", "?", "#"}
)
_SECURITY_EXPIRES_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def reject_control_or_surrogate_chars(value: str, field_name: str) -> None:
    """Reject ASCII control characters, DEL, and UTF-16 surrogates in config strings."""
    for ch in value:
        code = ord(ch)
        if (
            code < _ASCII_CONTROL_LIMIT
            or code == _ASCII_DEL
            or _UTF16_SURROGATE_START <= code <= _UTF16_SURROGATE_END
        ):
            msg = f"{field_name} contains forbidden control character or UTF-16 surrogate"
            raise ValueError(msg)


def _normalize_origin_host(raw_host: str, field_name: str) -> str:
    """Normalize IPv4, IPv6, or IDNA DNS hostname for canonical origin matching."""
    host = raw_host.strip()
    if not host:
        msg = f"{field_name} is missing a hostname"
        raise ValueError(msg)
    try:
        ip_obj = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return f"[{ip_obj.compressed}]" if ip_obj.version == 6 else ip_obj.compressed  # noqa: PLR2004
    try:
        ascii_host = host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        msg = f"{field_name} contains invalid IDNA hostname: {raw_host!r}"
        raise ValueError(msg) from exc
    if (
        not ascii_host
        or ascii_host.startswith(".")
        or ascii_host.endswith(".")
        or ".." in ascii_host
    ):
        msg = f"{field_name} contains invalid hostname: {raw_host!r}"
        raise ValueError(msg)
    return ascii_host


def normalize_public_origin(
    raw: str,
    *,
    field_name: str = "extra_public_origins",
) -> tuple[str, str, int | None, str]:
    """Validate and canonicalize a public origin into (scheme, host, explicit_port, origin)."""
    candidate = raw.strip()
    if not candidate:
        msg = f"{field_name} contains an empty origin"
        raise ValueError(msg)
    reject_control_or_surrogate_chars(candidate, field_name)
    if any(ch.isspace() or ch in _FORBIDDEN_ORIGIN_CHARS for ch in candidate):
        msg = f"{field_name} contains forbidden whitespace or punctuation: {candidate!r}"
        raise ValueError(msg)

    parsed = urlsplit(candidate)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        msg = f"{field_name} must use http:// or https:// scheme: {candidate!r}"
        raise ValueError(msg)
    if parsed.username is not None or parsed.password is not None:
        msg = f"{field_name} must not contain userinfo: {candidate!r}"
        raise ValueError(msg)
    if parsed.path or parsed.query or parsed.fragment:
        msg = f"{field_name} must be a bare origin with no path, query, or fragment: {candidate!r}"
        raise ValueError(msg)
    try:
        port = parsed.port
    except ValueError as exc:
        msg = f"{field_name} contains invalid port: {candidate!r}"
        raise ValueError(msg) from exc
    if port is not None and not (1 <= port <= _MAX_TCP_PORT):
        msg = f"{field_name} port out of range (1..65535): {port}"
        raise ValueError(msg)
    if not parsed.hostname:
        msg = f"{field_name} is missing a hostname: {candidate!r}"
        raise ValueError(msg)

    norm_host = _normalize_origin_host(parsed.hostname, field_name)
    default_port = 443 if scheme == "https" else 80
    explicit_port = None if port in (None, default_port) else port
    authority = f"{norm_host}:{explicit_port}" if explicit_port is not None else norm_host
    return scheme, norm_host, explicit_port, f"{scheme}://{authority}"


def parse_extra_public_origins_raw(
    value: object,
    *,
    field_name: str = "extra_public_origins",
) -> tuple[str, ...]:
    """Parse comma-separated, JSON-array, or iterable extra public origins into canonical tuple."""
    if value is None:
        return ()
    raw_items: list[str]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return ()
        if text.startswith("["):
            try:
                decoded = json.loads(text)
            except json.JSONDecodeError as exc:
                msg = f"{field_name} JSON array is malformed"
                raise ValueError(msg) from exc
            if not isinstance(decoded, list):
                msg = f"{field_name} JSON value must be a list of origin strings"
                raise ValueError(msg)
            raw_items = [str(item) for item in decoded]
        else:
            raw_items = [part.strip() for part in text.split(",") if part.strip()]
    elif isinstance(value, (list, tuple, set, frozenset)):
        raw_items = [str(item) for item in value]
    else:
        msg = f"{field_name} must be a comma-separated string, JSON list, or sequence"
        raise TypeError(msg)

    deduped: list[str] = []
    seen: set[str] = set()
    for item in raw_items:
        _, _, _, canonical = normalize_public_origin(item, field_name=field_name)
        if canonical not in seen:
            seen.add(canonical)
            deduped.append(canonical)
    return tuple(deduped)


def parse_extra_public_origins_env(settings: object | None = None) -> tuple[str, ...]:
    """Resolve canonical extra public origins from env vars or a Settings-like object."""
    for env_key in ("KB_EXTRA_PUBLIC_ORIGINS", "KANBAN_EXTRA_PUBLIC_ORIGINS"):
        raw = os.environ.get(env_key)
        if raw is not None and raw.strip():
            try:
                return parse_extra_public_origins_raw(raw, field_name=env_key)
            except ValueError:
                return ()
    if settings is not None:
        extra = getattr(settings, "extra_public_origins", None)
        if isinstance(extra, tuple):
            return extra
        if isinstance(extra, (list, set, frozenset, str)) and extra:
            try:
                return parse_extra_public_origins_raw(extra)
            except ValueError:
                return ()
    return ()


class Settings(BaseSettings):
    """Platform configuration loaded from environment variables with KB_ or KANBAN_ prefix."""

    model_config = SettingsConfigDict(
        env_prefix="KB_",
        case_sensitive=False,
        extra="ignore",
    )

    deployment_mode: Literal["standalone", "production"] = Field(
        default="production",
        validation_alias=AliasChoices(
            "KB_DEPLOYMENT_MODE",
            "KANBAN_DEPLOYMENT_MODE",
            "deployment_mode",
        ),
    )
    web_dist: Path = Path("kanban/web/dist")
    block_cleartext_http: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "KB_BLOCK_CLEARTEXT_HTTP",
            "KANBAN_BLOCK_CLEARTEXT_HTTP",
            "KB_ENFORCE_HTTPS",
            "KANBAN_ENFORCE_HTTPS",
            "block_cleartext_http",
        ),
    )
    standalone_cleartext_hosts: Annotated[frozenset[str], NoDecode] = frozenset(
        {"localhost", "127.0.0.1", "[::1]"}
    )
    media_proxy_allowed_hosts: Annotated[frozenset[str], NoDecode] = Field(
        default=frozenset(),
        validation_alias=AliasChoices(
            "KANBAN_MEDIA_PROXY_ALLOWED_HOSTS",
            "KB_MEDIA_PROXY_ALLOWED_HOSTS",
            "media_proxy_allowed_hosts",
        ),
    )
    hsts_max_age: int = 63072000
    public_base_url: str = Field(
        default="https://kanban.example",
        validation_alias=AliasChoices(
            "KANBAN_PUBLIC_BASE_URL", "KB_PUBLIC_BASE_URL", "public_base_url"
        ),
    )
    air_gap_mode: bool = Field(
        default=False,
        validation_alias=AliasChoices("KB_AIR_GAP_MODE", "KANBAN_AIR_GAP_MODE", "air_gap_mode"),
    )

    public_origin: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "KB_PUBLIC_ORIGIN",
            "KANBAN_PUBLIC_ORIGIN",
            "PUBLIC_BASE_URL",
            "public_origin",
        ),
    )
    extra_public_origins: Annotated[tuple[str, ...], NoDecode] = Field(
        default=(),
        validation_alias=AliasChoices(
            "KB_EXTRA_PUBLIC_ORIGINS",
            "KANBAN_EXTRA_PUBLIC_ORIGINS",
            "extra_public_origins",
        ),
    )
    security_contact: str = Field(
        default="mailto:security@hackedyour.info",
        validation_alias=AliasChoices(
            "KB_SECURITY_CONTACT",
            "KANBAN_SECURITY_CONTACT",
            "security_contact",
        ),
    )
    security_expires: str = Field(
        default="2027-06-01T00:00:00Z",
        validation_alias=AliasChoices(
            "KB_SECURITY_EXPIRES",
            "KANBAN_SECURITY_EXPIRES",
            "security_expires",
        ),
    )
    webauthn_rp_name: str = Field(
        default="👍kanban",
        validation_alias=AliasChoices(
            "KB_WEBAUTHN_RP_NAME",
            "KANBAN_WEBAUTHN_RP_NAME",
            "webauthn_rp_name",
        ),
    )
    webauthn_rp_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "KB_WEBAUTHN_RP_ID",
            "KANBAN_WEBAUTHN_RP_ID",
            "webauthn_rp_id",
        ),
    )
    webauthn_allow_non_admin_up_only: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "KB_WEBAUTHN_ALLOW_NON_ADMIN_UP_ONLY",
            "KANBAN_WEBAUTHN_ALLOW_NON_ADMIN_UP_ONLY",
            "webauthn_allow_non_admin_up_only",
        ),
    )
    database_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "KANBAN_DATABASE_URL",
            "KB_DATABASE_URL",
            "DATABASE_URL",
        ),
    )
    valkey_url: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "VALKEY_URL",
            "KANBAN_VALKEY_URL",
            "KB_VALKEY_URL",
            "valkey_url",
        ),
    )
    trash_retention_days: int = Field(
        default=30,
        validation_alias=AliasChoices(
            "KANBAN_TRASH_RETENTION_DAYS",
            "KB_TRASH_RETENTION_DAYS",
            "TRASH_RETENTION_DAYS",
        ),
    )
    disable_unlimited_mcp_keys: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "KANBAN_DISABLE_UNLIMITED_MCP_KEYS",
            "KB_DISABLE_UNLIMITED_MCP_KEYS",
            "disable_unlimited_mcp_keys",
        ),
    )
    enable_report_templates: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "KB_ENABLE_REPORT_TEMPLATES",
            "KANBAN_ENABLE_REPORT_TEMPLATES",
            "enable_report_templates",
        ),
    )
    trusted_proxies: str = Field(
        default="",
        validation_alias=AliasChoices(
            "KB_TRUSTED_PROXIES",
            "KANBAN_TRUSTED_PROXIES",
            "trusted_proxies",
        ),
    )
    enable_issue_export: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "KB_ENABLE_ISSUE_EXPORT",
            "KANBAN_ENABLE_ISSUE_EXPORT",
            "enable_issue_export",
        ),
    )
    enable_issue_import: bool = Field(
        default=True,
        validation_alias=AliasChoices(
            "KB_ENABLE_ISSUE_IMPORT",
            "KANBAN_ENABLE_ISSUE_IMPORT",
            "enable_issue_import",
        ),
    )
    # CASCADING CONTRACT [STOR-01..STOR-08]: Unified canonical storage paths under KB_DATA_DIR
    # with full backward-compatible AliasChoices and zero /tmp production defaults.
    data_dir: Path = Field(
        default=Path("/var/lib/kanban/data"),
        validation_alias=AliasChoices(
            "KB_DATA_DIR",
            "KANBAN_DATA_DIR",
            "data_dir",
        ),
    )
    attachments_dir: Path = Field(
        default=Path("/var/lib/kanban/data/attachments"),
        validation_alias=AliasChoices(
            "KANBAN_ATTACHMENT_DIR",
            "KANBAN_ATTACHMENTS_DIR",
            "KB_ATTACHMENT_DIR",
            "KB_ATTACHMENTS_DIR",
            "attachments_dir",
        ),
    )
    git_mirrors_dir: Path = Field(
        default=Path("/var/lib/kanban/data/git-mirrors"),
        validation_alias=AliasChoices(
            "KANBAN_REPO_MIRROR_DIR",
            "KANBAN_GIT_MIRRORS_DIR",
            "KB_GIT_MIRRORS_DIR",
            "KB_REPO_MIRROR_DIR",
            "git_mirrors_dir",
        ),
    )
    backups_dir: Path = Field(
        default=Path("/var/lib/kanban/data/backups"),
        validation_alias=AliasChoices(
            "KB_BACKUP_DIR",
            "KANBAN_BACKUP_DIR",
            "backups_dir",
        ),
    )
    imports_dir: Path = Field(
        default=Path("/var/lib/kanban/data/imports"),
        validation_alias=AliasChoices(
            "KANBAN_IMPORTS_DIR",
            "KB_IMPORTS_DIR",
            "imports_dir",
        ),
    )
    keyring_path: Path = Field(
        default=Path("/var/lib/kanban/data/secrets/keyring.json"),
        validation_alias=AliasChoices(
            "KANBAN_KEYRING_FILE",
            "KB_KEYRING_PATH",
            "keyring_path",
        ),
    )
    run_dir: Path = Field(
        default=Path("/run/kanban"),
        validation_alias=AliasChoices(
            "KB_RUN_DIR",
            "KANBAN_RUN_DIR",
            "run_dir",
        ),
    )
    runner_state_dir: Path = Field(
        default=Path("/var/lib/kanban-runner"),
        validation_alias=AliasChoices(
            "KB_RUNNER_STATE_DIR",
            "KANBAN_RUNNER_STATE_DIR",
            "runner_state_dir",
        ),
    )

    @field_validator("trash_retention_days")
    @classmethod
    def _validate_trash_retention_days(cls, v: int) -> int:
        if not (1 <= v <= MAX_TRASH_RETENTION_DAYS):
            msg = f"trash_retention_days must be between 1 and {MAX_TRASH_RETENTION_DAYS}, got {v}"
            raise ValueError(msg)
        return v

    @field_validator("security_contact")
    @classmethod
    def _validate_security_contact(cls, v: str) -> str:
        reject_control_or_surrogate_chars(v, "security_contact")
        cleaned = v.strip(" ")
        if not cleaned or any(ch.isspace() for ch in cleaned):
            msg = "security_contact must be a non-empty URI or email without whitespace"
            raise ValueError(msg)
        if (
            ":" not in cleaned
            and "/" not in cleaned
            and "?" not in cleaned
            and "#" not in cleaned
            and "@" in cleaned
        ):
            local, sep, domain = cleaned.partition("@")
            if sep and local and domain:
                cleaned = f"mailto:{cleaned}"
        if len(cleaned) > MAX_SECURITY_CONTACT_LENGTH:
            msg = f"security_contact exceeds {MAX_SECURITY_CONTACT_LENGTH} characters"
            raise ValueError(msg)
        parsed = urlparse(cleaned)
        scheme = parsed.scheme.lower()
        if scheme not in ("mailto", "https"):
            msg = f"security_contact scheme {scheme!r} must be 'mailto' or 'https'"
            raise ValueError(msg)
        if scheme == "mailto":
            local, sep, domain = parsed.path.partition("@")
            if parsed.netloc or not (sep and local and domain):
                msg = "security_contact mailto URI must include a valid user@domain address"
                raise ValueError(msg)
        elif not parsed.netloc or not parsed.hostname:
            msg = "security_contact https URI must include a valid host"
            raise ValueError(msg)
        return cleaned

    @field_validator("security_expires")
    @classmethod
    def _validate_security_expires(cls, v: str) -> str:
        reject_control_or_surrogate_chars(v, "security_expires")
        cleaned = v.strip(" ")
        if not _SECURITY_EXPIRES_RE.fullmatch(cleaned):
            msg = "security_expires must use strict RFC 3339 UTC format YYYY-MM-DDTHH:MM:SSZ"
            raise ValueError(msg)
        try:
            datetime.strptime(cleaned, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
        except ValueError as err:
            msg = f"security_expires is not a valid UTC timestamp: {cleaned!r}"
            raise ValueError(msg) from err
        return cleaned

    @field_validator("standalone_cleartext_hosts", mode="before")
    @classmethod
    def _parse_standalone_cleartext_hosts(cls, v: object) -> frozenset[str]:
        defaults = {"localhost", "127.0.0.1", "[::1]"}
        if v is None:
            return frozenset(defaults)
        if isinstance(v, str):
            raw = v.strip()
            if raw.startswith("["):
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, list):
                        entries = {str(s).strip().lower() for s in parsed if str(s).strip()}
                        return frozenset(defaults | entries)
                except ValueError:
                    pass
            entries = {s.strip().lower() for s in raw.replace(",", " ").split() if s.strip()}
            return frozenset(defaults | entries)
        if isinstance(v, (set, frozenset, list, tuple)):
            entries = {str(s).strip().lower() for s in v if str(s).strip()}
            return frozenset(defaults | entries)
        return frozenset(defaults)

    @field_validator("media_proxy_allowed_hosts", mode="before")
    @classmethod
    def _parse_media_proxy_allowed_hosts(cls, v: object) -> frozenset[str]:
        from kanban.media_proxy.ssrf import normalize_allowed_hosts  # noqa: PLC0415

        if isinstance(v, str) or v is None:
            return normalize_allowed_hosts(v)
        if isinstance(v, (set, frozenset, list, tuple)):
            return normalize_allowed_hosts([str(s) for s in v])
        return frozenset()

    @model_validator(mode="after")
    def _validate_public_base_url(self) -> Self:
        url = self.public_base_url.strip().rstrip("/")
        parsed = urlparse(url)
        if self.deployment_mode == "standalone":
            is_allowed = (parsed.scheme == "https") or (
                parsed.scheme == "http"
                and (
                    not self.block_cleartext_http
                    or parsed.hostname in self.standalone_cleartext_hosts
                )
            )
            if not is_allowed:
                msg = (
                    "public_base_url must use https:// or http:// with "
                    "localhost/127.0.0.1 in standalone mode"
                )
                raise ValueError(msg)
        elif parsed.scheme != "https":
            msg = "public_base_url must use https:// in production mode"
            raise ValueError(msg)
        self.public_base_url = url
        return self

    @field_validator("extra_public_origins", mode="before")
    @classmethod
    def _parse_extra_public_origins(cls, v: object) -> tuple[str, ...]:
        return parse_extra_public_origins_raw(v, field_name="extra_public_origins")

    def _validate_extra_origin_schemes(self) -> None:
        """Ensure every extra public origin obeys deployment_mode scheme policy."""
        for extra_origin in self.extra_public_origins:
            ex_scheme, ex_host, _, _ = normalize_public_origin(
                extra_origin, field_name="extra_public_origins"
            )
            if ex_scheme == "http":
                if self.deployment_mode != "standalone":
                    msg = (
                        f"Insecure HTTP extra origin '{extra_origin}' is forbidden "
                        "outside standalone mode"
                    )
                    raise ValueError(msg)
                if self.block_cleartext_http and ex_host not in self.standalone_cleartext_hosts:
                    msg = f"HTTP extra origin host '{ex_host}' is not in standalone_cleartext_hosts"
                    raise ValueError(msg)

    @model_validator(mode="after")
    def _validate_webauthn_and_origin(self) -> Self:
        origin = self.public_origin
        if not origin:
            if self.deployment_mode == "standalone":
                origin = "http://localhost:8080"
            else:
                origin = "https://kanban.hackedyour.info"

        parsed = urlparse(origin)
        scheme = parsed.scheme.lower()
        host = (parsed.hostname or "").lower()

        if scheme == "http":
            if self.deployment_mode != "standalone":
                msg = f"Insecure HTTP origin '{origin}' is forbidden outside standalone mode"
                raise ValueError(msg)
            if self.block_cleartext_http and host not in self.standalone_cleartext_hosts:
                msg = f"HTTP origin host '{host}' is not in standalone_cleartext_hosts"
                raise ValueError(msg)
        elif scheme != "https":
            msg = f"Invalid origin scheme '{scheme}': must be https or standalone http"
            raise ValueError(msg)

        self._validate_extra_origin_schemes()

        rp_id = self.webauthn_rp_id
        if rp_id:
            rp_id = rp_id.strip().lower()
            if not (host == rp_id or host.endswith("." + rp_id)):
                msg = f"WebAuthn RP ID '{rp_id}' is not a valid suffix of origin host '{host}'"
                raise ValueError(msg)
        return self

    @property
    def configured_public_origins(self) -> tuple[str, ...]:
        """Ordered, deduplicated configured public origins (primary + extras), or () if unset."""
        origins: list[str] = []
        primary: str | None = None
        if self.public_origin and self.public_origin.strip():
            primary = self.public_origin.strip().rstrip("/")
        elif self.public_base_url and self.public_base_url.strip():
            cand = self.public_base_url.strip().rstrip("/")
            if cand != "https://kanban.example":
                primary = cand
        if primary:
            origins.append(primary)
        for extra in self.extra_public_origins:
            if extra not in origins:
                origins.append(extra)
        return tuple(origins)

    @property
    def authorized_public_origins(self) -> tuple[str, ...]:
        """Ordered, deduplicated effective primary origin plus any extra authorized origins."""
        origins = [self.effective_origin]
        for extra in self.extra_public_origins:
            if extra not in origins:
                origins.append(extra)
        return tuple(origins)

    @property
    def authorized_public_hosts(self) -> frozenset[tuple[str, int | None]]:
        """Set of (canonical_host, explicit_port_or_none) for configured public origins."""
        hosts: set[tuple[str, int | None]] = set()
        for raw_origin in self.configured_public_origins:
            _, norm_host, explicit_port, _ = normalize_public_origin(raw_origin)
            hosts.add((norm_host, explicit_port))
        return frozenset(hosts)

    @property
    def effective_origin(self) -> str:
        """Effective canonical origin (e.g. 'https://kanban.hackedyour.info')."""
        if self.public_origin:
            return self.public_origin.rstrip("/")
        if self.deployment_mode == "standalone":
            return "http://localhost:8080"
        return "https://kanban.hackedyour.info"

    @property
    def effective_rp_id(self) -> str:
        """Effective WebAuthn RP ID (e.g. 'kanban.hackedyour.info')."""
        # CASCADING CONTRACT [URI-04]: Changing WebAuthn rp_id invalidates all enrolled passkeys.
        if self.webauthn_rp_id:
            return self.webauthn_rp_id.strip().lower()
        parsed = urlparse(self.effective_origin)
        return (parsed.hostname or "").lower()

    @model_validator(mode="after")
    def _derive_storage_paths(self) -> Self:
        """Derive stateful subdirectories under data_dir unless explicitly overridden."""
        if "attachments_dir" not in self.model_fields_set:
            object.__setattr__(self, "attachments_dir", self.data_dir / "attachments")
        if "git_mirrors_dir" not in self.model_fields_set:
            object.__setattr__(self, "git_mirrors_dir", self.data_dir / "git-mirrors")
        if "backups_dir" not in self.model_fields_set:
            object.__setattr__(self, "backups_dir", self.data_dir / "backups")
        if "imports_dir" not in self.model_fields_set:
            object.__setattr__(self, "imports_dir", self.data_dir / "imports")
        if "keyring_path" not in self.model_fields_set:
            object.__setattr__(self, "keyring_path", self.data_dir / "secrets" / "keyring.json")
        return self


@lru_cache
def get_settings() -> Settings:
    """Return cached platform Settings instance."""
    return Settings()


def is_air_gap_env_enabled() -> bool:
    """Return True (fail-closed) when either KB_AIR_GAP_MODE or KANBAN_AIR_GAP_MODE is truthy."""
    for env_name in ("KB_AIR_GAP_MODE", "KANBAN_AIR_GAP_MODE"):
        if os.environ.get(env_name, "").strip().lower() in ("true", "1", "yes", "on"):
            return True
    return False


def resolve_air_gap_mode(settings: Settings | None = None) -> bool:
    """Fail-closed air-gap check across settings and KB_AIR_GAP_MODE / KANBAN_AIR_GAP_MODE."""
    if settings is not None and bool(getattr(settings, "air_gap_mode", False)):
        return True
    return is_air_gap_env_enabled()
