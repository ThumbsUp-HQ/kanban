# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Runtime settings and environment configuration for the Kanban platform."""

from __future__ import annotations

import importlib
import json
import os
import re
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Final, Literal, Self
from urllib.parse import urlparse

from pydantic import AliasChoices, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from kanban.origin_utils import (
    normalize_public_origin,
    parse_extra_public_origins_env,
    parse_extra_public_origins_raw,
    reject_control_or_surrogate_chars,
)

if TYPE_CHECKING:
    from types import ModuleType

__all__ = [
    "MAX_TRASH_RETENTION_DAYS",
    "Settings",
    "get_settings",
    "is_air_gap_env_enabled",
    "normalize_public_origin",
    "parse_extra_public_origins_env",
    "reject_control_or_surrogate_chars",
    "resolve_air_gap_mode",
]

MAX_TRASH_RETENTION_DAYS: Final[int] = 365
MAX_SECURITY_CONTACT_LENGTH: Final[int] = 256
_SECURITY_EXPIRES_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def _database_dsn_module() -> ModuleType:
    """Load the dependency-free ``database.dsn`` helper lazily (layering rationale below).

    ``mcp`` reaches this module transitively (``mcp.auth -> kanban.security.client_ip ->
    kanban.settings``) and must stay statically unable to reach the ``database`` package, so
    the ``*_FILE`` secret DSN helper is resolved at validation time through ``importlib``
    (the same pattern ``kanban.app`` uses for ``mcp.app``) instead of a module-level import.
    """
    return importlib.import_module("database.dsn")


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
        repr=False,
        validation_alias=AliasChoices(
            "KANBAN_DATABASE_URL",
            "KB_DATABASE_URL",
            "DATABASE_URL",
        ),
    )
    agent_runtime_database_url: str | None = Field(
        default=None,
        repr=False,
        validation_alias=AliasChoices(
            "KANBAN_AGENT_RUNTIME_DATABASE_URL",
            "KB_AGENT_RUNTIME_DATABASE_URL",
            "agent_runtime_database_url",
        ),
    )
    valkey_url: str | None = Field(
        default=None,
        repr=False,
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
    expose_openapi_docs: bool | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "KB_EXPOSE_OPENAPI_DOCS",
            "KANBAN_EXPOSE_OPENAPI_DOCS",
            "expose_openapi_docs",
        ),
    )
    allow_insecure_http_cookies: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "KB_ALLOW_INSECURE_HTTP_COOKIES",
            "KANBAN_ALLOW_INSECURE_HTTP_COOKIES",
            "allow_insecure_http_cookies",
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
    def _resolve_file_backed_credentials(self) -> Self:
        """Assemble database_url / valkey_url from *_FILE secret pointers when unset.

        Explicit URLs always win. Otherwise KANBAN_DB_HOST plus KANBAN_DB_PASSWORD_FILE yields
        a TCP asyncpg DSN (user default kanban_app) and KANBAN_VALKEY_ACL_FILE yields a redis
        URL. Failures surface as SecretFileError messages that never contain secret material.
        """
        if "database_url" not in self.model_fields_set and (
            os.environ.get("KANBAN_DB_PASSWORD_FILE", "").strip()
        ):
            file_dsn = _database_dsn_module().resolve_tcp_dsn_from_password_file(
                default_user="kanban_app",
                password_file_envs=("KANBAN_DB_PASSWORD_FILE",),
            )
            if file_dsn is not None:
                object.__setattr__(self, "database_url", file_dsn)
        if "agent_runtime_database_url" not in self.model_fields_set:
            agent_rt_dsn = _database_dsn_module().resolve_agent_runtime_database_dsn()
            if agent_rt_dsn is not None:
                object.__setattr__(self, "agent_runtime_database_url", agent_rt_dsn)
        if "valkey_url" not in self.model_fields_set:
            acl_url = _database_dsn_module().resolve_valkey_url_from_acl_file()
            if acl_url is not None:
                object.__setattr__(self, "valkey_url", acl_url)
        return self

    @model_validator(mode="after")
    def _resolve_openapi_docs_default(self) -> Self:
        """Disable public OpenAPI and interactive docs by default in production mode."""
        if self.expose_openapi_docs is None:
            object.__setattr__(self, "expose_openapi_docs", self.deployment_mode != "production")
        return self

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
