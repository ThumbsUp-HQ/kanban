"""Standalone to production Compose bundle exporter.

Emits hardened 5-network docker-compose.yml, Caddyfile, and .env.production
carrying over MASTER_KEK and KB_AUTH_PEPPER while configuring trusted proxies,
runner mTLS listeners, and header stripping.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from kanban.ops.compose_export import (
    CADDY_IMAGE,
    CSP_VALUE,
    ENV_FILE_MODE,
    INTERNAL_ROUTES_NORM_REGEX,
    POSTGRES_IMAGE,
    VALKEY_IMAGE,
    _assert_no_symlink_targets,
    _get_caddyfile_content,
    _get_compose_template,
    _get_init_db_roles_script,
    _write_env_file_atomic,
    validate_domain,
)
from kanban.security.keys import derive_subkey

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "CADDY_IMAGE",
    "CSP_VALUE",
    "ENV_FILE_MODE",
    "INTERNAL_ROUTES_NORM_REGEX",
    "POSTGRES_IMAGE",
    "VALKEY_IMAGE",
    "ComposeExportSummary",
    "_get_caddyfile_content",
    "_get_compose_template",
    "export_production_bundle",
    "validate_domain",
]

logger = logging.getLogger("kanban.standalone.compose_export")

_ROOT_KEY_BYTES: Final[int] = 32


@dataclass(frozen=True)
class ComposeExportSummary:
    """Summary of exported standalone to production bundle."""

    out_dir: Path
    compose_path: Path
    caddyfile_path: Path
    env_path: Path
    carried_over_secrets: bool
    domain: str


def _generate_secret_b64url() -> str:
    """Generate 256-bit CSPRNG secret encoded as unpadded base64url string."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii").rstrip("=")


def _decode_root_key(value: str) -> bytes | None:
    """Strictly decode a 32-byte base64url root key with validate=True; None when invalid."""
    if not value or not value.isascii():
        return None
    try:
        decoded = base64.b64decode(
            value + "=" * (-len(value) % 4),
            altchars=b"-_",
            validate=True,
        )
    except (ValueError, binascii.Error):
        return None
    return decoded if len(decoded) == _ROOT_KEY_BYTES else None


def _load_standalone_keyring(keyring_path: Path) -> dict[str, Any] | None:
    """Read and validate standalone keyring.json file if present."""
    if not keyring_path.is_file():
        return None
    try:
        content = keyring_path.read_text(encoding="utf-8")
        data = json.loads(content)
        if isinstance(data, dict):
            return data
    except (OSError, json.JSONDecodeError, KeyError, ValueError) as err:
        logger.warning("Could not read standalone keyring at %s: %s", keyring_path, err)
    return None


def _resolve_standalone_keys(keyring_path: Path | None) -> tuple[str, str, bool]:
    """Carry over valid 32-byte KEK/pepper from standalone keyring or mint fresh 256-bit keys."""
    carried_over = False
    master_kek_b64 = ""
    pepper_b64 = ""

    if keyring_path is not None:
        keyring_data = _load_standalone_keyring(keyring_path)
        if keyring_data:
            candidate_kek = str(keyring_data.get("MASTER_KEK", ""))
            candidate_pepper = str(keyring_data.get("KB_AUTH_PEPPER", ""))
            # Fail closed on partial, malformed, or non-32-byte key material.
            if (
                _decode_root_key(candidate_kek) is not None
                and _decode_root_key(candidate_pepper) is not None
            ):
                master_kek_b64 = candidate_kek
                pepper_b64 = candidate_pepper
                carried_over = True
            else:
                logger.warning("Standalone keyring at %s is incomplete or malformed", keyring_path)

    return (
        master_kek_b64 or _generate_secret_b64url(),
        pepper_b64 or _generate_secret_b64url(),
        carried_over,
    )


def export_production_bundle(
    out_dir: Path,
    *,
    keyring_path: Path | None = None,
    domain: str = "localhost",
) -> ComposeExportSummary:
    """Export hardened 5-network multi-container production bundle."""
    validated_domain = validate_domain(domain)
    if out_dir.is_symlink():
        msg = f"Refusing to write bundle to symlinked directory: {out_dir}"
        raise ValueError(msg)
    out_dir.mkdir(parents=True, exist_ok=True)
    secrets_dir = out_dir / "secrets"
    if secrets_dir.is_symlink():
        msg = f"Refusing to write secrets to symlinked directory: {secrets_dir}"
        raise ValueError(msg)
    secrets_dir.mkdir(parents=True, exist_ok=True)
    secrets_dir.chmod(0o700)

    compose_path = out_dir / "docker-compose.yml"
    caddyfile_path = out_dir / "Caddyfile"
    init_roles_path = out_dir / "init-db-roles.sh"
    env_path = out_dir / ".env.production"
    secret_paths = (
        secrets_dir / "postgres_password.txt",
        secrets_dir / "postgres_kanban_app_password.txt",
        secrets_dir / "postgres_kanban_migrator_password.txt",
        secrets_dir / "postgres_kanban_relay_password.txt",
        secrets_dir / "postgres_kanban_agent_runtime_password.txt",
        secrets_dir / "valkey_server_acl.txt",
        secrets_dir / "kanban_app_password.txt",
        secrets_dir / "kanban_migrator_password.txt",
        secrets_dir / "kanban_relay_password.txt",
        secrets_dir / "kanban_agent_runtime_password.txt",
        secrets_dir / "agent_runtime_key.txt",
        secrets_dir / "valkey_acl.txt",
        secrets_dir / "mcp_gateway_key.txt",
        secrets_dir / "master_kek.txt",
        secrets_dir / "auth_pepper.txt",
        secrets_dir / "session_hmac_key.txt",
    )
    _assert_no_symlink_targets(
        (compose_path, caddyfile_path, init_roles_path, env_path, *secret_paths)
    )

    master_kek_b64, pepper_b64, carried_over = _resolve_standalone_keys(keyring_path)
    kek_bytes = _decode_root_key(master_kek_b64)
    if kek_bytes is None:  # pragma: no cover - fresh keys are always 32 bytes
        msg = "MASTER_KEK is not a valid base64url root key"
        raise ValueError(msg)
    agent_service_key_b64 = (
        base64.urlsafe_b64encode(derive_subkey(kek_bytes, "internal-service-v2/agent-runtime"))
        .decode("ascii")
        .rstrip("=")
    )
    mcp_gateway_key_b64 = (
        base64.urlsafe_b64encode(derive_subkey(kek_bytes, "internal-service-v2/mcp-gateway"))
        .decode("ascii")
        .rstrip("=")
    )

    compose_path.write_text(_get_compose_template(), encoding="utf-8")
    caddyfile_path.write_text(_get_caddyfile_content(validated_domain), encoding="utf-8")
    init_roles_path.write_text(_get_init_db_roles_script(), encoding="utf-8")
    init_roles_path.chmod(0o750)

    fresh_pg_password = _generate_secret_b64url()
    fresh_app_password = _generate_secret_b64url()
    fresh_migrator_password = _generate_secret_b64url()
    fresh_relay_password = _generate_secret_b64url()
    fresh_agent_runtime_password = _generate_secret_b64url()
    fresh_session_key_b64 = _generate_secret_b64url()
    fresh_valkey_password = _generate_secret_b64url()
    valkey_acl_line = f"user default on >{fresh_valkey_password} ~* &* +@all"

    # Non-secret deployment metadata only; all credentials live in ./secrets/*.txt (*_FILE).
    env_content = (
        "\n".join(
            [
                f"KB_DOMAIN={validated_domain}",
                f"KB_PUBLIC_ORIGIN=https://{validated_domain}",
                "KB_TRUSTED_PROXIES=172.28.0.10/32,127.0.0.1/32",
                "POSTGRES_DB=kanban",
                "POSTGRES_USER=postgres",
            ]
        )
        + "\n"
    )
    _write_env_file_atomic(env_path, env_content)

    # Scoped per-consumer-UID secret files (0600) mounted via Docker Compose secrets.
    secret_values = (
        fresh_pg_password,
        fresh_app_password,
        fresh_migrator_password,
        fresh_relay_password,
        fresh_agent_runtime_password,
        valkey_acl_line,
        fresh_app_password,
        fresh_migrator_password,
        fresh_relay_password,
        fresh_agent_runtime_password,
        agent_service_key_b64,
        valkey_acl_line,
        mcp_gateway_key_b64,
        master_kek_b64,
        pepper_b64,
        fresh_session_key_b64,
    )
    for secret_path, secret_value in zip(secret_paths, secret_values, strict=True):
        _write_env_file_atomic(secret_path, f"{secret_value}\n")

    return ComposeExportSummary(
        out_dir=out_dir,
        compose_path=compose_path,
        caddyfile_path=caddyfile_path,
        env_path=env_path,
        carried_over_secrets=carried_over,
        domain=validated_domain,
    )
