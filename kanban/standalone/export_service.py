# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Standalone single-container deployment utilities and export service (KB-P3-52).

Provides:
- Reading standalone container status from /run/kanban/standalone_status.json
- Direct subprocess execution of pg_dump (zero-shell, strict args)
- AES-256-GCM envelope encryption (.kbkp) with PBKDF2 or HKDF key derivation
- Generation of secret-free production docker-compose.yml and promotion runbook
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from sqlalchemy.engine.url import make_url
from sqlalchemy.exc import SQLAlchemyError

from deploy.standalone.storage_probe import probe
from kanban.settings import resolve_air_gap_mode

if TYPE_CHECKING:
    from kanban.settings import Settings

logger = logging.getLogger(__name__)

# KBKP Format Constants
KBKP_MAGIC: Final[bytes] = b"KBKP"
KBKP_VERSION: Final[int] = 1
KDF_MODE_PASSPHRASE_PBKDF2: Final[int] = 1
KDF_MODE_MASTER_KEK_HKDF: Final[int] = 2

SALT_BYTES: Final[int] = 16
NONCE_BYTES: Final[int] = 12
PBKDF2_ITERATIONS: Final[int] = 600_000
KEY_BYTES: Final[int] = 32

HEADER_LENGTH: Final[int] = len(KBKP_MAGIC) + 1 + 1 + SALT_BYTES + NONCE_BYTES  # 34 bytes

DEFAULT_STATUS_PATH: Final[Path] = Path("/run/kanban/standalone_status.json")
POSTGRES_IMAGE: Final[str] = (
    "pgvector/pgvector:pg16@sha256:0dd3149a06e4579a0d70d8fef9945636cd514005e7237deb27f9b67886f8dc4f"
)
VALKEY_IMAGE: Final[str] = (
    "valkey/valkey:8.0-alpine@sha256:19f0b3d350f5e6de618086d79ecdc9c474ab159bebb16ed95a92e4211562fee5"
)
CADDY_IMAGE: Final[str] = (
    "caddy:2.8-alpine@sha256:af32e97399febea808609119bb21544d0265c58a02836576e32a2d082c262c17"
)
DEFAULT_EGRESS_ALLOWLIST: Final[str] = (
    "api.openai.com,generativelanguage.googleapis.com,api.anthropic.com"
)

_DB_QUERY_PW_RE: Final[re.Pattern[str]] = re.compile(
    r"((?:^|[?&\s])password\x3d)([^\s&]*)",
    re.IGNORECASE,
)


def redact_database_url(raw_url: str) -> str:
    """Redact passwords from database URLs before logging or printing."""
    try:
        rendered = make_url(raw_url).render_as_string(hide_password=True)
    except Exception:  # noqa: BLE001
        scheme_sep = raw_url.find("://")
        if scheme_sep != -1:
            prefix = raw_url[: scheme_sep + 3]
            rest = raw_url[scheme_sep + 3 :]
            cut = len(rest)
            for delim in ("/", "?", "#"):
                idx = rest.find(delim)
                if idx != -1 and idx < cut:
                    cut = idx
            authority, suffix = rest[:cut], rest[cut:]
            if "@" in authority:
                userinfo, hostinfo = authority.rsplit("@", 1)
                if ":" in userinfo:
                    user_part, _ = userinfo.split(":", 1)
                    authority = f"{user_part}:***@{hostinfo}"
            rendered = prefix + authority + suffix
        else:
            rendered = raw_url
    return _DB_QUERY_PW_RE.sub(r"\1***", rendered)


class BackupError(Exception):
    """Raised when backup extraction, encryption, or validation fails."""


class RestoreError(Exception):
    """Raised when backup decryption or header validation fails."""


@dataclass(frozen=True)
class ComposeExportPayload:
    """Secret-free production Docker Compose specification and promotion runbook."""

    filename: str
    compose_yaml: str
    env_template: str
    migration_steps_markdown: str
    single_container_compose_yaml: str = ""


def get_standalone_status(
    status_path: Path | None = None,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Read runtime deployment and storage status descriptor.

    Reads from status_path (or KB_STANDALONE_STATUS_PATH / /run/kanban/standalone_status.json).
    Defaults to production_multi_container when file is missing or empty.
    """
    path = status_path
    if path is None:
        env_path = os.environ.get("KB_STANDALONE_STATUS_PATH")
        path = Path(env_path) if env_path else DEFAULT_STATUS_PATH

    air_gap = resolve_air_gap_mode(settings)

    local_llm_host = os.environ.get("KANBAN_LOCAL_LLM_HOST") or os.environ.get("LOCAL_LLM_HOST")

    settings_mode = getattr(settings, "deployment_mode", None) if settings is not None else None
    if not settings_mode:
        settings_mode = os.environ.get("KANBAN_DEPLOYMENT_MODE")

    if path.is_file():
        try:
            content = path.read_text(encoding="utf-8").strip()
            if content:
                data = json.loads(content)
                raw_mode = data.get("mode", settings_mode or "standalone_embedded_pg")
                deployment_mode = (
                    "standalone_embedded_pg"
                    if raw_mode in ("standalone_embedded_pg", "standalone")
                    else "production_multi_container"
                )
                return {
                    "deployment_mode": deployment_mode,
                    "persistent_volume": bool(data.get("persistent_volume", False)),
                    "data_mount_point": data.get("data_mount_point"),
                    "data_mount_fstype": data.get("data_mount_fstype"),
                    "tier_b_sandbox_available": bool(data.get("tier_b_sandbox_available", False)),
                    "air_gap_mode": bool(data.get("air_gap_mode", False)) or air_gap,
                    "local_llm_endpoint_host": data.get("local_llm_endpoint_host", local_llm_host),
                }
        except Exception:
            logger.warning("Failed to parse standalone status from %s", path, exc_info=True)

    # Respect settings.deployment_mode when file is absent or corrupt
    if settings_mode in ("standalone", "standalone_embedded_pg"):
        persistent = False
        data_mount_point: str | None = "/var/lib/kanban/data"
        data_mount_fstype: str | None = "ext4"
        tier_b_available = False
        try:
            live_probe = probe(Path("/var/lib/kanban/data"), mode="standalone_embedded_pg")
            persistent = live_probe.persistent_volume
            if live_probe.data_mount_point:
                data_mount_point = live_probe.data_mount_point
            if live_probe.data_mount_fstype:
                data_mount_fstype = live_probe.data_mount_fstype
            tier_b_available = live_probe.tier_b_sandbox_available
        except Exception:
            logger.debug("Live storage probe fallback failed", exc_info=True)

        return {
            "deployment_mode": "standalone_embedded_pg",
            "persistent_volume": persistent,
            "data_mount_point": data_mount_point,
            "data_mount_fstype": data_mount_fstype,
            "tier_b_sandbox_available": tier_b_available,
            "air_gap_mode": air_gap,
            "local_llm_endpoint_host": local_llm_host,
        }

    # Default to production multi-container when file is absent or corrupt
    return {
        "deployment_mode": "production_multi_container",
        "persistent_volume": True,
        "data_mount_point": None,
        "data_mount_fstype": None,
        "tier_b_sandbox_available": True,
        "air_gap_mode": air_gap,
        "local_llm_endpoint_host": local_llm_host,
    }


def encrypt_backup(
    data: bytes,
    *,
    passphrase: str | None = None,
    master_kek: bytes | None = None,
) -> bytes:
    """Encrypt raw database dump bytes into a self-describing .kbkp envelope.

    Uses AES-256-GCM. Derives key via PBKDF2-HMAC-SHA256 (600,000 iterations) from
    passphrase, or HKDF-SHA256 from master_kek.
    """
    if passphrase is None and master_kek is None:
        msg = "Either passphrase or master_kek must be provided"
        raise BackupError(msg)

    salt = os.urandom(SALT_BYTES)
    nonce = os.urandom(NONCE_BYTES)

    if passphrase is not None:
        kdf_mode = KDF_MODE_PASSPHRASE_PBKDF2
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=KEY_BYTES,
            salt=salt,
            iterations=PBKDF2_ITERATIONS,
        )
        derived_key = kdf.derive(passphrase.encode("utf-8"))
    elif master_kek is not None:
        kdf_mode = KDF_MODE_MASTER_KEK_HKDF
        # CASCADING CONTRACT [CRYP-01, CRYP-04]: Frozen HKDF info & 34B header AAD for .kbkp.
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=KEY_BYTES,
            salt=salt,
            info=b"kanban-standalone-backup-v1",
        )
        derived_key = hkdf.derive(master_kek)

    header = KBKP_MAGIC + bytes([KBKP_VERSION, kdf_mode]) + salt + nonce

    aesgcm = AESGCM(derived_key)
    # Header acts as Additional Authenticated Data (AAD)
    ciphertext = aesgcm.encrypt(nonce, data, header)

    return header + ciphertext


def decrypt_backup(
    payload: bytes,
    *,
    passphrase: str | None = None,
    master_kek: bytes | None = None,
) -> bytes:
    """Decrypt a .kbkp envelope back to raw database dump bytes."""
    if len(payload) < HEADER_LENGTH + 16:
        msg = "Payload too short to contain valid .kbkp envelope"
        raise RestoreError(msg)

    magic = payload[:4]
    if magic != KBKP_MAGIC:
        msg = f"Invalid magic header: {magic!r}, expected {KBKP_MAGIC!r}"
        raise RestoreError(msg)

    version = payload[4]
    if version != KBKP_VERSION:
        msg = f"Unsupported backup version: {version}, expected {KBKP_VERSION}"
        raise RestoreError(msg)

    kdf_mode = payload[5]
    salt = payload[6:22]
    nonce = payload[22:34]
    header = payload[:HEADER_LENGTH]
    ciphertext = payload[HEADER_LENGTH:]

    if kdf_mode == KDF_MODE_PASSPHRASE_PBKDF2:
        if passphrase is None:
            msg = "Passphrase required to decrypt this backup archive"
            raise RestoreError(msg)
        kdf = PBKDF2HMAC(
            algorithm=hashes.SHA256(),
            length=KEY_BYTES,
            salt=salt,
            iterations=PBKDF2_ITERATIONS,
        )
        derived_key = kdf.derive(passphrase.encode("utf-8"))
    elif kdf_mode == KDF_MODE_MASTER_KEK_HKDF:
        if master_kek is None:
            msg = "MASTER_KEK required to decrypt this backup archive"
            raise RestoreError(msg)
        hkdf = HKDF(
            algorithm=hashes.SHA256(),
            length=KEY_BYTES,
            salt=salt,
            info=b"kanban-standalone-backup-v1",
        )
        derived_key = hkdf.derive(master_kek)
    else:
        msg = f"Unknown KDF mode: {kdf_mode}"
        raise RestoreError(msg)

    aesgcm = AESGCM(derived_key)
    try:
        return aesgcm.decrypt(nonce, ciphertext, header)
    except Exception as exc:
        msg = "Decryption failed: invalid passphrase or corrupted payload"
        raise RestoreError(msg) from exc


async def run_pg_dump(  # noqa: C901, PLR0912, PLR0913, PLR0915
    *,
    pg_dump_bin: str | None = None,
    db_name: str = "kanban",
    db_user: str = "kanban_migrator",
    socket_dir: str | None = None,
    port: int | None = None,
    extra_env: dict[str, str] | None = None,
    settings: Settings | None = None,
    database_url: str | None = None,
) -> bytes:
    """Execute pg_dump over direct subprocess (zero shell) and return raw bytes."""
    ops_sock = Path(
        os.environ.get("KB_OPS_SOCK")
        or (f"{socket_dir}/.kb_ops.sock" if socket_dir else "/run/postgresql/.kb_ops.sock")
    )
    is_socket = await asyncio.to_thread(ops_sock.is_socket)
    if is_socket:
        dump_err: BackupError | None = None
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(120.0)
                client.connect(str(ops_sock))
                rpc_payload = {
                    "op": "pg_dump_raw",
                    "auth_token": os.environ.get("KB_OPS_TOKEN", ""),
                }
                client.sendall(json.dumps(rpc_payload).encode("utf-8") + b"\n")
                raw = b""
                while not raw.endswith(b"\n"):
                    chunk = client.recv(65536)
                    if not chunk:
                        break
                    raw += chunk
                resp = json.loads(raw.decode("utf-8"))
                if resp.get("status") == "ok":
                    return base64.b64decode(resp["data_b64"])
                msg = f"Privileged pg_dump failed: {resp.get('message')}"
                dump_err = BackupError(msg)
        except (OSError, json.JSONDecodeError, KeyError) as exc:
            logger.warning("Failed to dump via ops socket: %s; falling back to direct dump", exc)
        if dump_err is not None:
            raise dump_err

    binary = (
        pg_dump_bin
        or os.environ.get("KB_PG_DUMP_PATH")
        or shutil.which("pg_dump")
        or "/usr/bin/pg_dump"
    )

    resolved_db_name = db_name
    resolved_db_user = db_user
    resolved_host = socket_dir or os.environ.get("KB_TEST_PGHOST") or os.environ.get("PGHOST")
    resolved_port = port or os.environ.get("PGPORT")
    env_password: str | None = None

    url_str = (
        database_url
        or os.environ.get("KANBAN_MIGRATOR_DATABASE_URL")
        or (getattr(settings, "database_url", None) if settings else None)
    )
    if url_str:
        try:
            parsed_url = make_url(str(url_str))
            if parsed_url.database:
                resolved_db_name = parsed_url.database
            if parsed_url.username:
                resolved_db_user = parsed_url.username
            if parsed_url.host and not socket_dir:
                resolved_host = parsed_url.host
            if parsed_url.port and not port:
                resolved_port = parsed_url.port
            if parsed_url.password:
                env_password = parsed_url.password
        except (SQLAlchemyError, ValueError, TypeError) as exc:
            logger.warning(
                "Could not parse database_url for pg_dump (%s): ***",
                type(exc).__name__,
            )

    args = [
        binary,
        "--format=custom",
        "--no-password",
        "--enable-row-security",
        "-U",
        resolved_db_user,
        "-d",
        resolved_db_name,
    ]

    if resolved_host:
        args.extend(["-h", str(resolved_host)])

    if resolved_port:
        args.extend(["-p", str(resolved_port)])

    env = os.environ.copy()
    if env_password:
        env["PGPASSWORD"] = env_password
    if extra_env:
        env.update(extra_env)

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout, stderr = await proc.communicate()
    except FileNotFoundError as exc:
        msg = f"pg_dump binary not found at '{binary}'"
        raise BackupError(msg) from exc
    except Exception as exc:
        msg = f"Subprocess execution error during pg_dump: {exc}"
        raise BackupError(msg) from exc

    if proc.returncode != 0:
        err_msg = stderr.decode("utf-8", errors="replace").strip()
        msg = f"pg_dump exited with code {proc.returncode}: {err_msg}"
        raise BackupError(msg)

    return stdout


def generate_compose_export() -> ComposeExportPayload:
    """Generate production Docker Compose YAML and promotion migration guide.

    Implements the canonical S2.4 / KB-P0-11 5-network 9-service multi-container topology:
    - edge_net: bridge (reverse-proxy only: 80/443/8444)
    - app_net: internal (reverse-proxy <-> kanban-api <-> mcp-server <-> agent-runtime)
    - data_net: internal (kanban-api / kanban-migrate / outbox-relay <-> postgres & valkey)
    - sandbox_net: internal (kanban-api <-> script-sandbox)
    - egress_llm_net: bridge (outbound LLM egress for agent-runtime)

    Strict Invariants:
    - Zero plaintext secrets or keyring values appear in compose_yaml or env_template.
    - Per-consumer-UID secret mounts (0600/0400) prevent UID 999 vs 65532 deadlocks.
    - mcp-server and script-sandbox NEVER attach to data_net.
    """
    compose_yaml = """# ----------------------------------------------------------------------------
# 👍kanban: Hardened Production Multi-Container Topology (Spec S2.4, KB-P0-11)
# ----------------------------------------------------------------------------
# Architecture:
# - reverse-proxy (Caddy): Terminates TLS 1.3 (:80/:443) and runner mTLS (:8444)
# - postgres: Isolated on internal data_net with per-UID 999:999 role secrets
# - valkey: Isolated on internal data_net with ACL auth & REDISCLI_AUTH healthcheck
# - kanban-api: Least-privilege kanban_app (NOBYPASSRLS; FORCE RLS enforced)
# - kanban-migrate: Isolated on data_net using kanban_migrator
# - outbox-relay: Isolated on data_net using kanban_relay & valkey_acl
# - agent-runtime: Uses scoped KANBAN_SERVICE_KEY_FILE + :ro git-mirrors
# - mcp-server: Isolated on internal app_net (FORBIDDEN from data_net)
# - script-sandbox: Isolated on internal sandbox_net (FORBIDDEN from data_net)
# ----------------------------------------------------------------------------

services:
  reverse-proxy:
    image: __CADDY_IMAGE__
    restart: unless-stopped
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    cap_add:
      - NET_BIND_SERVICE
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 256m
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
      - /var/run:rw,noexec,nosuid,nodev,size=16m
    ports:
      - "80:80"
      - "443:443"
      - "443:443/udp"
      - "8444:8444"
    networks:
      edge_net: {}
      app_net:
        ipv4_address: 172.28.0.10
    volumes:
      - caddy_data:/data
      - caddy_config:/config
      - web_dist:/srv/www:ro
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
    environment:
      KB_DOMAIN: "${KB_DOMAIN:-localhost}"
      KB_PUBLIC_ORIGIN: "${KB_PUBLIC_ORIGIN:-https://${KB_DOMAIN:-localhost}}"

  kanban-api:
    image: thumbs-up-kanban:latest
    restart: unless-stopped
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 200
    mem_limit: 512m
    # CASCADING CONTRACT [STOR-07]: Ephemeral runtime sockets & status only.
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
      - /run/kanban:rw,noexec,nosuid,nodev,size=16m
    # CASCADING CONTRACT [STOR-02, STOR-03, STOR-04, STOR-05]: Persistent stateful volumes.
    volumes:
      - attachments_data:/var/lib/kanban/data/attachments
      - git_mirrors_data:/var/lib/kanban/data/git-mirrors
      - backups_data:/var/lib/kanban/data/backups
      - imports_data:/var/lib/kanban/data/imports
    command:
      - "uvicorn"
      - "kanban.app:create_app"
      - "--factory"
      - "--host"
      - "0.0.0.0"
      - "--port"
      - "8000"
      - "--no-proxy-headers"
    environment:
      KB_PUBLIC_ORIGIN: "${KB_PUBLIC_ORIGIN:-https://${KB_DOMAIN:-localhost}}"
      KB_TRUSTED_PROXIES: "${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}"
      KANBAN_AIR_GAP_MODE: "${AIR_GAP_MODE:-false}"
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "kanban"
      KANBAN_DB_USER: "kanban_app"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/kanban_app_password"
      KANBAN_AGENT_RUNTIME_DB_USER: "kanban_agent_runtime"
      KANBAN_AGENT_RUNTIME_PASSWORD_FILE: "/run/secrets/kanban_agent_runtime_password"
      KANBAN_VALKEY_ACL_FILE: "/run/secrets/valkey_acl"
      KANBAN_MASTER_KEK_FILE: "/run/secrets/master_kek"
      KANBAN_AUTH_PEPPER_FILE: "/run/secrets/auth_pepper"
      KANBAN_SESSION_HMAC_KEY_FILE: "/run/secrets/session_hmac_key"
      # Remote script sandbox over the private internal sandbox_net (zero local fallback).
      KANBAN_SANDBOX_ADDR: "script-sandbox:8765"
      # Explicitly opt in to plaintext TCP strictly over Docker's internal: true sandbox_net.
      KANBAN_SANDBOX_ALLOW_PLAINTEXT_TCP: "1"
      KB_DATA_DIR: "/var/lib/kanban/data"
      KANBAN_ATTACHMENT_DIR: "/var/lib/kanban/data/attachments"
      KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"
      KB_BACKUP_DIR: "/var/lib/kanban/data/backups"
      KANBAN_IMPORTS_DIR: "/var/lib/kanban/data/imports"
    depends_on:
      postgres:
        condition: service_healthy
      kanban-migrate:
        condition: service_completed_successfully
      valkey:
        condition: service_healthy
    secrets:
      - kanban_app_password
      - kanban_agent_runtime_password
      - valkey_acl
      - master_kek
      - auth_pepper
      - session_hmac_key
    networks:
      - app_net
      - data_net
      - sandbox_net

  kanban-migrate:
    image: thumbs-up-kanban:latest
    restart: "no"
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 256m
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
    depends_on:
      postgres:
        condition: service_healthy
    command: ["alembic", "upgrade", "head"]
    environment:
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "kanban"
      KANBAN_DB_USER: "kanban_migrator"
      KANBAN_MIGRATOR_PASSWORD_FILE: "/run/secrets/kanban_migrator_password"
    secrets:
      - kanban_migrator_password
    networks:
      - data_net

  mcp-server:
    image: thumbs-up-kanban:latest
    restart: unless-stopped
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 512m
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
    depends_on:
      - kanban-api
    command:
      - "uvicorn"
      - "mcp.app:create_mcp_app"
      - "--factory"
      - "--host"
      - "0.0.0.0"
      - "--port"
      - "8000"
      - "--no-proxy-headers"
    environment:
      KB_PUBLIC_ORIGIN: "${KB_PUBLIC_ORIGIN:-https://${KB_DOMAIN:-localhost}}"
      KB_TRUSTED_PROXIES: "${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}"
      # Stateless gateway: calls kanban-api with scoped internal HMAC (mcp-gateway subkey only).
      KB_MCP_MODE: "internal_hmac"
      KB_MCP_KANBAN_API_BASE_URL: "http://kanban-api:8000"
      KANBAN_SERVICE_KEY_FILE: "/run/secrets/mcp_gateway_key"
    secrets:
      - mcp_gateway_key
    networks:
      - app_net

  agent-runtime:
    image: thumbs-up-kanban:latest
    restart: unless-stopped
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 1024m
    depends_on:
      - kanban-api
    command: ["kanban-agent", "run-gate-worker"]
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
      - /run/kanban:rw,noexec,nosuid,nodev,size=16m
    # CASCADING CONTRACT [STOR-03]: Read-only bare git mirrors shared with kanban-api.
    volumes:
      - git_mirrors_data:/var/lib/kanban/data/git-mirrors:ro
    environment:
      KANBAN_API_BASE_URL: "http://kanban-api:8000"
      KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"
      KANBAN_SERVICE_KEY_FILE: "/run/secrets/agent_runtime_key"
      KANBAN_EGRESS_ALLOWLIST: "${KANBAN_EGRESS_ALLOWLIST:-__EGRESS_ALLOWLIST__}"
    secrets:
      - agent_runtime_key
    networks:
      - app_net
      - egress_llm_net

  script-sandbox:
    image: thumbs-up-kanban:sandbox
    profiles:
      - sandbox
    restart: unless-stopped
    read_only: true
    user: "10001:10001"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 50
    mem_limit: 256m
    # Isolated dedicated sandbox socket tmpfs (never shares root /run/kanban STOR-07 wholesale).
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=32m
      - /run/kanban/sandbox:uid=10001,gid=10001,mode=0700,noexec,nosuid,nodev,size=16m
    environment:
      KANBAN_SANDBOX_SOCK: "/run/kanban/sandbox/worker.sock"
      # TCP listener is reachable only on the internal sandbox_net (no published ports).
      KANBAN_SANDBOX_TCP_ADDR: "0.0.0.0:8765"
    command: ["run"]
    healthcheck:
      test: ["CMD", "python", "-m", "kanban.sandbox.worker", "--healthcheck", "--require-socket"]
      interval: 15s
      timeout: 5s
      retries: 3
    networks:
      - sandbox_net

  outbox-relay:
    image: thumbs-up-kanban:latest
    restart: unless-stopped
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 256m
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
    depends_on:
      kanban-migrate:
        condition: service_completed_successfully
      valkey:
        condition: service_healthy
    command: ["python", "-m", "database.outbox.relay"]
    environment:
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "kanban"
      KANBAN_DB_USER: "kanban_relay"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/kanban_relay_password"
      KANBAN_VALKEY_ACL_FILE: "/run/secrets/valkey_acl"
    secrets:
      - kanban_relay_password
      - valkey_acl
    networks:
      - data_net

  postgres:
    image: __POSTGRES_IMAGE__
    restart: unless-stopped
    read_only: true
    user: "999:999"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 200
    mem_limit: 1024m
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
      - /var/run/postgresql:rw,noexec,nosuid,nodev,size=16m,uid=999,gid=999
    environment:
      POSTGRES_DB: "${POSTGRES_DB:-kanban}"
      POSTGRES_USER: "${POSTGRES_USER:-postgres}"
      POSTGRES_PASSWORD_FILE: "/run/secrets/postgres_password"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/postgres_kanban_app_password"
      KANBAN_MIGRATOR_PASSWORD_FILE: "/run/secrets/postgres_kanban_migrator_password"
      KANBAN_RELAY_PASSWORD_FILE: "/run/secrets/postgres_kanban_relay_password"
      KANBAN_AGENT_RUNTIME_PASSWORD_FILE: "/run/secrets/postgres_kanban_agent_runtime_password"
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./init-db-roles.sh:/docker-entrypoint-initdb.d/01-kanban-roles.sh:ro
    secrets:
      - postgres_password
      - postgres_kanban_app_password
      - postgres_kanban_migrator_password
      - postgres_kanban_relay_password
      - postgres_kanban_agent_runtime_password
    networks:
      - data_net
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER:-postgres} -d kanban"]
      interval: 5s
      timeout: 5s
      retries: 5

  valkey:
    image: __VALKEY_IMAGE__
    restart: unless-stopped
    read_only: true
    user: "999:999"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 256m
    command: ["valkey-server", "--aclfile", "/run/secrets/valkey_server_acl", "--save", "60", "1"]
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
    volumes:
      - valkeydata:/data
    secrets:
      - valkey_server_acl
    networks:
      - data_net
    healthcheck:
      test:
        - "CMD-SHELL"
        - >-
          REDISCLI_AUTH="$(sed -n 's/.*>\\([^ ]*\\).*/\\1/p'
          /run/secrets/valkey_server_acl | head -n1)" valkey-cli ping | grep -q PONG
      interval: 5s
      timeout: 5s
      retries: 5

networks:
  edge_net:
    driver: bridge
  app_net:
    internal: true
    ipam:
      config:
        - subnet: 172.28.0.0/16
  data_net:
    internal: true
  sandbox_net:
    internal: true
  egress_llm_net:
    driver: bridge
    labels:
      com.kanban.egress_policy: "allowlisted-llm-providers-only"

secrets:
  # Per-consumer-UID secret mounts (0600/0400): UID 999:999 vs UID 65532:65532.
  postgres_password:
    file: ./secrets/postgres_password.txt
  postgres_kanban_app_password:
    file: ./secrets/postgres_kanban_app_password.txt
  postgres_kanban_migrator_password:
    file: ./secrets/postgres_kanban_migrator_password.txt
  postgres_kanban_relay_password:
    file: ./secrets/postgres_kanban_relay_password.txt
  postgres_kanban_agent_runtime_password:
    file: ./secrets/postgres_kanban_agent_runtime_password.txt
  valkey_server_acl:
    file: ./secrets/valkey_server_acl.txt
  kanban_app_password:
    file: ./secrets/kanban_app_password.txt
  kanban_migrator_password:
    file: ./secrets/kanban_migrator_password.txt
  kanban_relay_password:
    file: ./secrets/kanban_relay_password.txt
  kanban_agent_runtime_password:
    file: ./secrets/kanban_agent_runtime_password.txt
  valkey_acl:
    file: ./secrets/valkey_acl.txt
  master_kek:
    file: ./secrets/master_kek.txt
  auth_pepper:
    file: ./secrets/auth_pepper.txt
  session_hmac_key:
    file: ./secrets/session_hmac_key.txt
  agent_runtime_key:
    file: ./secrets/agent_runtime_key.txt
  mcp_gateway_key:
    file: ./secrets/mcp_gateway_key.txt

volumes:
  caddy_data:
  caddy_config:
  web_dist:
  pgdata:
  valkeydata:
  attachments_data:
  git_mirrors_data:
  backups_data:
  imports_data:
"""

    env_template = """# ----------------------------------------------------------------------------
# 👍kanban Production Environment Configuration (.env)
# ----------------------------------------------------------------------------
# Non-secret deployment metadata ONLY. Never store plaintext passwords or root
# keys in .env; populate mode-0600/0400 per-UID files under ./secrets/*.txt:
#   - UID 999:999 (postgres/valkey): postgres_password.txt,
#     postgres_kanban_app_password.txt, postgres_kanban_migrator_password.txt,
#     postgres_kanban_relay_password.txt,
#     postgres_kanban_agent_runtime_password.txt, valkey_server_acl.txt
#   - UID 65532:65532 (app services): kanban_app_password.txt,
#     kanban_migrator_password.txt, kanban_relay_password.txt,
#     kanban_agent_runtime_password.txt, valkey_acl.txt,
#     master_kek.txt, auth_pepper.txt, session_hmac_key.txt,
#     agent_runtime_key.txt, mcp_gateway_key.txt
#
# IMPORTANT [STOR-06 / CRYP-01 / CRYP-02]:
# When promoting an existing standalone database, carry over your existing
# MASTER_KEK and KB_AUTH_PEPPER from /var/lib/kanban/data/secrets/keyring.json
# into ./secrets/master_kek.txt and ./secrets/auth_pepper.txt. NEVER regenerate
# MASTER_KEK or KB_AUTH_PEPPER on DB restore!
# ----------------------------------------------------------------------------

KB_DOMAIN=kanban.example.com
KB_PUBLIC_ORIGIN=https://kanban.example.com
KB_TRUSTED_PROXIES=172.28.0.10/32,127.0.0.1/32
AIR_GAP_MODE=false
POSTGRES_DB=kanban
POSTGRES_USER=postgres
"""

    migration_steps_markdown = """### Standalone to Production Multi-Container Promotion Runbook

Follow these four steps to promote your standalone instance to a production
deployment without data or key loss:

#### Step 1: Carry Over Root Cryptographic Keys & Rotate Transport Secrets
**CRITICAL:** Do **NOT** mint new `MASTER_KEK` or `AUTH_PEPPER` values when
restoring an existing standalone database! Regenerating `MASTER_KEK` bricks
envelope-encrypted OAuth/OIDC/LDAP/AI/TOTP secrets, and regenerating
`AUTH_PEPPER` (`KB_AUTH_PEPPER`) locks out all Local Admin Argon2id passwords.
Carry over `MASTER_KEK` and `KB_AUTH_PEPPER` from
`/var/lib/kanban/data/secrets/keyring.json`, derive a scoped
`secrets/agent_runtime_key.txt` subkey for `agent-runtime` and a scoped
`secrets/mcp_gateway_key.txt` subkey for `mcp-server`, and generate fresh
values **only** for `SESSION_HMAC_KEY` and least-privilege database role passwords:
```bash
# Extract existing MASTER_KEK and KB_AUTH_PEPPER from standalone keyring.json
# and derive scoped HKDF subkeys for agent-runtime and mcp-server (never expose root MASTER_KEK)
mkdir -p secrets && chmod 700 secrets
docker exec kanban-standalone python3 -c "
import base64, json
from kanban.security.keys import derive_subkey
kr = json.load(open('/var/lib/kanban/data/secrets/keyring.json'))
open('secrets/master_kek.txt', 'w').write(kr['MASTER_KEK'] + '\\n')
open('secrets/auth_pepper.txt', 'w').write(kr['KB_AUTH_PEPPER'] + '\\n')
kek = base64.b64decode(
    kr['MASTER_KEK'] + '=' * (-len(kr['MASTER_KEK']) % 4),
    altchars=b'-_',
    validate=True,
)
agent_key = base64.urlsafe_b64encode(
    derive_subkey(kek, 'internal-service-v2/agent-runtime')
).decode().rstrip('=')
open('secrets/agent_runtime_key.txt', 'w').write(agent_key + '\\n')
mcp_key = base64.urlsafe_b64encode(
    derive_subkey(kek, 'internal-service-v2/mcp-gateway')
).decode().rstrip('=')
open('secrets/mcp_gateway_key.txt', 'w').write(mcp_key + '\\n')
"

# Generate fresh rotated SESSION_HMAC_KEY, Valkey ACL, and per-UID role password files
python3 -c "import secrets, base64
s = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip('=')
open('secrets/session_hmac_key.txt', 'w').write(s + '\\n')
vk_pw = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip('=')
vk_acl = f'user default on >{vk_pw} ~* &* +@all\\n'
open('secrets/valkey_acl.txt', 'w').write(vk_acl)
open('secrets/valkey_server_acl.txt', 'w').write(vk_acl)
open('secrets/postgres_password.txt', 'w').write(secrets.token_hex(24) + '\\n')
for name in (
    'kanban_app_password',
    'kanban_migrator_password',
    'kanban_relay_password',
    'kanban_agent_runtime_password',
):
    pw = secrets.token_hex(24) + '\\n'
    open(f'secrets/{name}.txt', 'w').write(pw)
    open(f'secrets/postgres_{name}.txt', 'w').write(pw)
"
chmod 600 secrets/*.txt
# Match per-consumer UIDs so 0600/0400 files remain strictly readable by each container:
# chown 999:999 secrets/postgres_*.txt secrets/valkey_server_acl.txt
# chown 65532:65532 secrets/kanban_*.txt secrets/valkey_acl.txt \\
#   secrets/master_kek.txt secrets/auth_pepper.txt secrets/session_hmac_key.txt \\
#   secrets/agent_runtime_key.txt secrets/mcp_gateway_key.txt
```

#### Step 2: Create Full Encrypted Backup Including Attachments & Keyring
Use `kanban-ctl backup create` (with `--attachments-dir` and `--include-secrets`)
or download an encrypted `.kbkp` snapshot from the Standalone Status Panel:
```bash
docker exec kanban-standalone kanban-ctl backup create \
  --out /var/lib/kanban/data/backups/promotion-cutover.kbbak \
  --db-url "postgresql://postgres@/kanban?host=/var/run/postgresql" \
  --include-secrets \
  --keyring /var/lib/kanban/data/secrets/keyring.json \
  --attachments-dir /var/lib/kanban/data/attachments
```

#### Step 3: Boot PostgreSQL Container, Initialize Roles & Restore Database + Attachments
Start PostgreSQL 16, ensure least-privilege `kanban_app` (`NOBYPASSRLS`),
`kanban_migrator`, and `kanban_relay` (`NOBYPASSRLS`) roles exist, and restore
both the database dump and content-addressed attachments/icons into `attachments_data`:
```bash
# Start the PostgreSQL database service
docker compose up -d postgres

# Wait for PostgreSQL healthcheck
docker compose exec postgres pg_isready -U postgres -d kanban

# Initialize least-privilege database roles (kanban_app & kanban_relay strictly NOBYPASSRLS)
docker compose exec -T postgres psql -v ON_ERROR_STOP=1 -U postgres -d kanban \
  -v app_pw="${KANBAN_APP_DB_PASSWORD}" \
  -v migrator_pw="${KANBAN_MIGRATOR_DB_PASSWORD}" \
  -v relay_pw="${KANBAN_RELAY_DB_PASSWORD}" \
  -v agent_rt_pw="${KANBAN_AGENT_RUNTIME_DB_PASSWORD}" <<'EOSQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_migrator') THEN
    CREATE ROLE kanban_migrator LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_app') THEN
    CREATE ROLE kanban_app LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_relay') THEN
    CREATE ROLE kanban_relay LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kanban_agent_runtime') THEN
    CREATE ROLE kanban_agent_runtime LOGIN;
  END IF;
END $$;
ALTER ROLE kanban_migrator
  NOSUPERUSER NOCREATEDB CREATEROLE NOREPLICATION BYPASSRLS PASSWORD :'migrator_pw';
ALTER ROLE kanban_app
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'app_pw';
ALTER ROLE kanban_relay
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'relay_pw';
ALTER ROLE kanban_agent_runtime
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT PASSWORD :'agent_rt_pw';
ALTER ROLE kanban_agent_runtime SET default_transaction_read_only = on;
EOSQL

# Restore database, attachments, and entity icons from .kbbak (or pg_restore for .kbkp)
TARGET_DATABASE_URL="postgresql://postgres:${POSTGRES_PASSWORD}@localhost:5432/kanban" \
kanban-ctl restore \
  --in promotion-cutover.kbbak \
  --restore-attachments-dir /var/lib/docker/volumes/$(basename "$PWD")_attachments_data/_data \
  --confirm-overwrite
```

#### Step 4: Launch Hardened Multi-Container Stack
Boot all platform services with persistent `attachments_data`,
`git_mirrors_data`, `backups_data`, and `imports_data` volumes mounted:
```bash
docker compose up -d
docker compose ps
```
"""

    # Standalone Single-Container Deployment (docker-compose.standalone.yml)
    # -----------------------------------------------------------------
    header_sep = "# " + "-" * 65
    single_container_compose_yaml = (
        f"{header_sep}\n"
        "# 👍kanban: Standalone Single-Container Deployment (docker-compose.yml)\n"
        f"{header_sep}\n"
        "services:\n"
        "  kanban:\n"
        "    image: thumbs-up-kanban:latest\n"
        "    container_name: kanban-standalone\n"
        "    restart: unless-stopped\n"
        "    ports:\n"
        '      - "${PORT:-8080}:8080"\n'
        "    volumes:\n"
        "      - kanban_data:/var/lib/kanban/data\n"
        "    environment:\n"
        '      KANBAN_PUBLIC_BASE_URL: "${PUBLIC_BASE_URL:-http://localhost:8080}"\n'
        '      KANBAN_AIR_GAP_MODE: "${AIR_GAP_MODE:-false}"\n'
        "\n"
        "volumes:\n"
        "  kanban_data:\n"
    )

    return ComposeExportPayload(
        filename="docker-compose.yml",
        compose_yaml=(
            compose_yaml.replace("__CADDY_IMAGE__", CADDY_IMAGE)
            .replace("__POSTGRES_IMAGE__", POSTGRES_IMAGE)
            .replace("__VALKEY_IMAGE__", VALKEY_IMAGE)
            .replace("__EGRESS_ALLOWLIST__", DEFAULT_EGRESS_ALLOWLIST)
            .strip()
            + "\n"
        ),
        env_template=env_template.strip() + "\n",
        migration_steps_markdown=migration_steps_markdown.strip() + "\n",
        single_container_compose_yaml=single_container_compose_yaml.strip() + "\n",
    )
