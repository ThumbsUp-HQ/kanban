# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Configuration model and key permission validation for remote runner (KB-P5-22b, S14.2)."""

from __future__ import annotations

import ipaddress
import os
import re
import stat
import sys
import tomllib
import urllib.parse
import uuid  # noqa: TC003
from pathlib import Path
from typing import Any, Final

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

__all__ = [
    "KeyPermissionsError",
    "RunnerConfig",
    "has_control_chars",
    "load_runner_config",
    "validate_key_permissions",
    "validate_runner_config",
]

_POOL_SLUG_REGEX: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
_ASCII_CTRL_MAX: Final[int] = 0x20
_ASCII_DEL: Final[int] = 0x7F
_CLOUD_METADATA_IPV4_NET = ipaddress.ip_network("169.254.0.0/16")
_LINK_LOCAL_IPV6_NET = ipaddress.ip_network("fe80::/10")
_EC2_METADATA_IPV6 = ipaddress.ip_address("fd00:ec2::254")


def _is_forbidden_metadata_host(hostname: str) -> bool:
    stripped = hostname.strip("[]").lower()
    if stripped in ("metadata.google.internal", "metadata"):
        return True
    try:
        addr = ipaddress.ip_address(stripped)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv4Address):
        return addr in _CLOUD_METADATA_IPV4_NET
    return addr in _LINK_LOCAL_IPV6_NET or addr == _EC2_METADATA_IPV6


def has_control_chars(value: str) -> bool:
    """Return True if value contains ASCII control characters or DEL."""
    return any(ord(c) < _ASCII_CTRL_MAX or ord(c) == _ASCII_DEL for c in value)


class KeyPermissionsError(ValueError):
    """Raised when client private key has overly permissive file permissions."""


def _validate_key_file_mode(key_path: Path) -> os.stat_result:
    """Verify key file existence, regular-file type, symlink ban, and 0600/0400 mode."""
    try:
        st = key_path.lstat()
    except OSError as exc:
        msg = f"KEY_FILE_MISSING: Private key does not exist or cannot be stat'd: {key_path}"
        raise KeyPermissionsError(msg) from exc

    if stat.S_ISLNK(st.st_mode):
        msg = f"KEY_SYMLINK_FORBIDDEN: Private key must not be a symlink: {key_path}"
        raise KeyPermissionsError(msg)

    if not stat.S_ISREG(st.st_mode):
        msg = f"KEY_NOT_REGULAR_FILE: Private key target must be a regular file: {key_path}"
        raise KeyPermissionsError(msg)

    st_mode = st.st_mode
    if (st_mode & 0o111) != 0:
        mode_octal = oct(st_mode & 0o777)
        msg = (
            f"KEY_PERMISSIONS_TOO_OPEN: Private key {key_path} permissions {mode_octal} "
            "must not include execute bits (mode 0600 or 0400)."
        )
        raise KeyPermissionsError(msg)

    if (st_mode & 0o077) != 0:
        mode_octal = oct(st_mode & 0o777)
        msg = (
            f"KEY_PERMISSIONS_TOO_OPEN: Private key {key_path} permissions {mode_octal} "
            "are too open. Group and other permissions must be 000 (mode 0600 or 0400)."
        )
        raise KeyPermissionsError(msg)

    return st


def _validate_key_ownership_and_parent(key_path: Path, st: os.stat_result) -> None:
    """Verify POSIX UID ownership and parent directory safety for a private key."""
    if sys.platform != "win32" and hasattr(os, "getuid"):
        current_uid = os.getuid()
        if current_uid == 0 and st.st_uid != 0:
            msg = (
                "KEY_OWNER_MISMATCH: Root process cannot load private key owned by "
                f"UID {st.st_uid} (must be UID 0)"
            )
            raise KeyPermissionsError(msg)
        if current_uid != 0 and st.st_uid not in (current_uid, 0):
            msg = (
                f"KEY_OWNER_MISMATCH: Private key {key_path} owned by UID {st.st_uid}, "
                f"but current UID is {current_uid}"
            )
            raise KeyPermissionsError(msg)

    parent = key_path.parent
    if parent.exists():
        parent_st = parent.lstat()
        if stat.S_ISLNK(parent_st.st_mode):
            msg = f"KEY_PARENT_DIR_INSECURE: Parent directory must not be a symlink: {parent}"
            raise KeyPermissionsError(msg)
        if bool(parent_st.st_mode & 0o002) and not bool(parent_st.st_mode & 0o1000):
            msg = (
                f"KEY_PARENT_DIR_INSECURE: Parent directory {parent} is world-writable "
                "without sticky bit (insecure directory)"
            )
            raise KeyPermissionsError(msg)


def validate_key_permissions(key_path: Path) -> None:
    """Validate private key file existence, symlink safety, ownership, parent dir, and mode."""
    st = _validate_key_file_mode(key_path)
    _validate_key_ownership_and_parent(key_path, st)


class RunnerConfig(BaseModel):
    """Pydantic v2 configuration settings for kanban-agent-runner."""

    model_config = ConfigDict(extra="forbid")

    server_url: str
    pool_slug: str = "default"
    client_cert_path: Path | None = None
    client_key_path: Path | None = None
    ca_cert_path: Path | None = None

    cert_path: Path | None = None
    key_path: Path | None = None
    allowed_repos: list[str] = Field(default_factory=list)

    runner_id: uuid.UUID | None = None
    wss_url: str | None = None
    tls_ca_cert_path: Path | None = None
    tls_use_system_ca: bool = False
    state_dir: Path | None = None
    max_concurrency: int = Field(default=1, ge=1, le=8)
    capabilities: dict[str, Any] = Field(default_factory=dict)
    repo_mounts: dict[str, Path] = Field(default_factory=dict)
    https_proxy: str | None = None
    heartbeat_interval_s: float = Field(default=15.0, ge=1.0, le=60.0)
    nsjail_bin: Path = Path("/usr/bin/nsjail")

    @model_validator(mode="after")
    def _sync_paths(self) -> RunnerConfig:
        if self.client_cert_path is None and self.cert_path is not None:
            self.client_cert_path = self.cert_path
        elif self.cert_path is None and self.client_cert_path is not None:
            self.cert_path = self.client_cert_path

        if self.client_key_path is None and self.key_path is not None:
            self.client_key_path = self.key_path
        elif self.key_path is None and self.client_key_path is not None:
            self.key_path = self.client_key_path

        has_trust_source = (
            self.ca_cert_path is not None
            or self.tls_ca_cert_path is not None
            or self.tls_use_system_ca
        )
        if self.client_cert_path is None or self.client_key_path is None or not has_trust_source:
            msg = "Missing required certificate or key paths"
            raise ValueError(msg)
        return self

    @field_validator("pool_slug")
    @classmethod
    def validate_pool_slug(cls, v: str) -> str:
        """Validate that pool_slug conforms to alphanumeric-hyphen slug format."""
        if not _POOL_SLUG_REGEX.match(v):
            msg = f"Invalid pool_slug '{v}': must match ^[a-z0-9][a-z0-9-]{{1,62}}$"
            raise ValueError(msg)
        return v

    @field_validator("server_url")
    @classmethod
    def validate_server_url(cls, v: str) -> str:
        """Enforce https:// scheme (reject cleartext http://, ws://, or bare hosts)."""
        if has_control_chars(v):
            msg = "Runner server_url must not contain control characters"
            raise ValueError(msg)
        cleaned = v.strip()
        parsed = urllib.parse.urlsplit(cleaned)
        if parsed.scheme.lower() != "https" or not parsed.netloc or not parsed.hostname:
            msg = (
                f"Invalid server_url {v!r}: strict TLS requires an absolute https:// URL "
                "(cleartext http:// is forbidden)"
            )
            raise ValueError(msg)
        if parsed.username or parsed.password:
            msg = "Runner server_url must not contain embedded credentials"
            raise ValueError(msg)
        if parsed.query or parsed.fragment:
            msg = "Runner server_url must not contain query parameters or fragments"
            raise ValueError(msg)
        if _is_forbidden_metadata_host(parsed.hostname):
            msg = (
                "Runner server_url target host is forbidden "
                f"(link-local/metadata): {parsed.hostname}"
            )
            raise ValueError(msg)
        return cleaned

    @field_validator("wss_url")
    @classmethod
    def validate_wss_url(cls, v: str | None) -> str | None:
        """Enforce wss:// scheme or relative path (reject cleartext ws:// or http://)."""
        if v is None:
            return None
        if has_control_chars(v):
            msg = "Runner wss_url must not contain control characters"
            raise ValueError(msg)
        cleaned = v.strip()
        if cleaned.startswith("/") and not cleaned.startswith("//"):
            return cleaned
        parsed = urllib.parse.urlsplit(cleaned)
        if parsed.scheme.lower() != "wss" or not parsed.netloc:
            msg = (
                f"Invalid wss_url {v!r}: strict TLS requires an absolute wss:// URL "
                "or root-relative path (cleartext ws:// and http:// are forbidden)"
            )
            raise ValueError(msg)
        return cleaned

    @staticmethod
    def _derive_ws_base(server_url: str) -> str:
        validated = RunnerConfig.validate_server_url(server_url).rstrip("/")
        return "wss://" + validated[len("https://") :]

    def resolve_wss_url(self) -> str:
        """Resolve full outbound wss:// WebSocket URL (rejecting cleartext downgrades)."""
        ws_base = self._derive_ws_base(self.server_url)
        if self.wss_url:
            candidate = self.validate_wss_url(self.wss_url)
            if candidate is not None:
                if candidate.startswith("/"):
                    return f"{ws_base}{candidate}"
                return candidate
        return f"{ws_base}/api/v1/agent-runners/ws"


def validate_runner_config(config: RunnerConfig) -> None:
    """Validate key permissions and configuration paths."""
    key_path = config.client_key_path or config.key_path
    if key_path is not None:
        validate_key_permissions(key_path)


def load_runner_config(config_path: Path) -> RunnerConfig:
    """Load, parse, and validate RunnerConfig from YAML or TOML file."""
    if not config_path.is_file():
        msg = f"Runner config file not found: {config_path}"
        raise FileNotFoundError(msg)
    raw_content = config_path.read_text(encoding="utf-8")
    if config_path.suffix.lower() == ".toml":
        data = tomllib.loads(raw_content)
    else:
        data = yaml.safe_load(raw_content) or {}
    config = RunnerConfig.model_validate(data)
    validate_runner_config(config)
    return config
