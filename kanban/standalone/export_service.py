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

    Implements the canonical S2.4 / KB-P0-11 multi-container network topology:
    - edge_net: bridge (exposed ports)
    - app_net: internal (kanban app <-> mcp-server)
    - data_net: internal (kanban app <-> postgres)
    - sandbox_net: internal (kanban app <-> sandbox)
    - egress_llm_net: bridge (outbound LLM egress)

    Strict Invariant:
    - Zero secret values or keyring material are included.
    - mcp-server and sandbox containers do NOT attach to data_net.
    """
    compose_yaml = """# ----------------------------------------------------------------------------
# 👍kanban: Hardened Production Multi-Container Topology (Spec S2.4, KB-P0-11)
# ----------------------------------------------------------------------------
# Architecture:
# - postgres: Isolated on internal data_net with persistent volume
# - kanban (Web & API): Bridges edge_net, app_net, data_net, and egress_llm_net
#   using least-privilege kanban_app role (NOBYPASSRLS; FORCE RLS enforced)
# - kanban-migrate: Isolated on data_net using kanban_migrator
# - outbox-relay: Isolated on data_net using kanban_relay (NOBYPASSRLS)
# - agent-runtime: Uses scoped KANBAN_SERVICE_KEY_FILE (never root MASTER_KEK)
# - mcp-server: Isolated on internal app_net (FORBIDDEN from data_net)
# - sandbox: Isolated on internal sandbox_net (FORBIDDEN from data_net)
# ----------------------------------------------------------------------------

services:
  postgres:
    image: __POSTGRES_IMAGE__
    container_name: kanban-postgres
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
      POSTGRES_DB: kanban
      POSTGRES_USER: ${POSTGRES_USER:-postgres}
      POSTGRES_PASSWORD_FILE: /run/secrets/postgres_password
    volumes:
      - kanban_db_data:/var/lib/postgresql/data
    secrets:
      - postgres_password
      - kanban_app_password
      - kanban_migrator_password
      - kanban_relay_password
    networks:
      - data_net
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER:-postgres} -d kanban"]
      interval: 5s
      timeout: 5s
      retries: 5

  kanban-migrate:
    image: thumbs-up-kanban:latest
    container_name: kanban-migrate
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

  kanban:
    image: thumbs-up-kanban:latest
    container_name: kanban-app
    restart: unless-stopped
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 200
    mem_limit: 512m
    depends_on:
      postgres:
        condition: service_healthy
      kanban-migrate:
        condition: service_completed_successfully
    ports:
      - "${PORT:-8080}:8080"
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
      - "8080"
      - "--no-proxy-headers"
    environment:
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "kanban"
      KANBAN_DB_USER: "kanban_app"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/kanban_app_password"
      KANBAN_MASTER_KEK_FILE: "/run/secrets/master_kek"
      KANBAN_AUTH_PEPPER_FILE: "/run/secrets/auth_pepper"
      KANBAN_SESSION_HMAC_KEY_FILE: "/run/secrets/session_hmac_key"
      KANBAN_PUBLIC_BASE_URL: "${PUBLIC_BASE_URL:-http://localhost:8080}"
      KB_TRUSTED_PROXIES: "${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}"
      KANBAN_AIR_GAP_MODE: "${AIR_GAP_MODE:-false}"
      KB_DATA_DIR: "/var/lib/kanban/data"
      KANBAN_ATTACHMENT_DIR: "/var/lib/kanban/data/attachments"
      KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"
      KB_BACKUP_DIR: "/var/lib/kanban/data/backups"
      KANBAN_IMPORTS_DIR: "/var/lib/kanban/data/imports"
      # Remote script sandbox over the private internal sandbox_net (zero local fallback).
      KANBAN_SANDBOX_ADDR: "sandbox:8765"
    secrets:
      - kanban_app_password
      - master_kek
      - auth_pepper
      - session_hmac_key
    networks:
      - edge_net
      - app_net
      - data_net
      - sandbox_net
      - egress_llm_net

  outbox-relay:
    image: thumbs-up-kanban:latest
    container_name: kanban-outbox-relay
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
    command: ["python", "-m", "database.outbox.relay"]
    environment:
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "kanban"
      KANBAN_DB_USER: "kanban_relay"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/kanban_relay_password"
    secrets:
      - kanban_relay_password
    networks:
      - data_net

  agent-runtime:
    image: thumbs-up-kanban:latest
    container_name: kanban-agent-runtime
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
      - kanban
    command: ["kanban-agent", "run-gate-worker"]
    tmpfs:
      - /tmp:rw,noexec,nosuid,nodev,size=64m
      - /run/kanban:rw,noexec,nosuid,nodev,size=16m
    # CASCADING CONTRACT [STOR-03]: Shared bare git mirrors volume with kanban.
    volumes:
      - git_mirrors_data:/var/lib/kanban/data/git-mirrors
    environment:
      KANBAN_API_BASE_URL: "http://kanban:8080"
      KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"
      KANBAN_SERVICE_KEY_FILE: "/run/secrets/agent_runtime_key"
      KANBAN_EGRESS_ALLOWLIST: "${KANBAN_EGRESS_ALLOWLIST:-__EGRESS_ALLOWLIST__}"
    secrets:
      - agent_runtime_key
    networks:
      - app_net
      - egress_llm_net

  mcp-server:
    image: thumbs-up-kanban:latest
    container_name: kanban-mcp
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
      - kanban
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
      KB_PUBLIC_ORIGIN: "${PUBLIC_BASE_URL:-http://localhost:8080}"
      KANBAN_API_BASE_URL: "http://kanban:8080"
      KB_TRUSTED_PROXIES: "${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}"
      # Stateless gateway: calls the API with scoped internal HMAC (mcp-gateway subkey only).
      KB_MCP_MODE: "internal_hmac"
      KB_MCP_KANBAN_API_BASE_URL: "http://kanban:8080"
      KANBAN_SERVICE_KEY_FILE: "/run/secrets/mcp_gateway_key"
    secrets:
      - mcp_gateway_key
    networks:
      - app_net

  sandbox:
    image: thumbs-up-kanban:sandbox
    container_name: kanban-sandbox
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
  postgres_password:
    file: ./secrets/postgres_password.txt
  kanban_app_password:
    file: ./secrets/kanban_app_password.txt
  kanban_migrator_password:
    file: ./secrets/kanban_migrator_password.txt
  kanban_relay_password:
    file: ./secrets/kanban_relay_password.txt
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
  kanban_db_data:
  attachments_data:
  git_mirrors_data:
  backups_data:
  imports_data:
"""

    env_template = """# ----------------------------------------------------------------------------
# 👍kanban Production Environment Configuration (.env)
# ----------------------------------------------------------------------------
# IMPORTANT [STOR-06 / CRYP-01 / CRYP-02]:
# When promoting an existing standalone database, MUST carry over your existing
# MASTER_KEK and KB_AUTH_PEPPER (AUTH_PEPPER) from /var/lib/kanban/data/secrets/keyring.json.
# NEVER regenerate MASTER_KEK or AUTH_PEPPER on DB restore, or encrypted secrets
# and Local Admin Argon2id password hashes will fail verification!
# ----------------------------------------------------------------------------

PORT=8080
PUBLIC_BASE_URL=https://kanban.example.com
KB_TRUSTED_PROXIES=172.28.0.10/32,127.0.0.1/32
AIR_GAP_MODE=false

# Database Credentials (postgres superuser isolated strictly to postgres container)
POSTGRES_PASSWORD=replace-with-secure-postgres-password
KANBAN_APP_DB_PASSWORD=replace-with-secure-app-password
KANBAN_MIGRATOR_DB_PASSWORD=replace-with-secure-migrator-password
KANBAN_RELAY_DB_PASSWORD=replace-with-secure-relay-password

# Platform Keyring (Base64URL encoded 32-byte keys - carry over MASTER_KEK & AUTH_PEPPER!)
MASTER_KEK=replace-with-carried-over-base64url-32byte-master-kek
AUTH_PEPPER=replace-with-carried-over-base64url-32byte-auth-pepper
SESSION_HMAC_KEY=replace-with-fresh-base64url-32byte-session-hmac-key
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
# and derive scoped HKDF subkey for agent-runtime (never expose root MASTER_KEK)
mkdir -p secrets && chmod 700 secrets
docker exec kanban-standalone python3 -c "
import base64, json
from kanban.security.keys import derive_subkey
kr = json.load(open('/var/lib/kanban/data/secrets/keyring.json'))
print('MASTER_KEK=' + kr['MASTER_KEK'])
print('AUTH_PEPPER=' + kr['KB_AUTH_PEPPER'])
open('secrets/master_kek.txt', 'w').write(kr['MASTER_KEK'] + '\\n')
open('secrets/auth_pepper.txt', 'w').write(kr['KB_AUTH_PEPPER'] + '\\n')
kek = base64.urlsafe_b64decode(kr['MASTER_KEK'] + '=' * (-len(kr['MASTER_KEK']) % 4))
agent_key = base64.urlsafe_b64encode(
    derive_subkey(kek, 'internal-service-v2/agent-runtime')
).decode().rstrip('=')
open('secrets/agent_runtime_key.txt', 'w').write(agent_key + '\\n')
mcp_key = base64.urlsafe_b64encode(
    derive_subkey(kek, 'internal-service-v2/mcp-gateway')
).decode().rstrip('=')
open('secrets/mcp_gateway_key.txt', 'w').write(mcp_key + '\\n')
" > .env
chmod 600 secrets/master_kek.txt secrets/auth_pepper.txt \\
  secrets/agent_runtime_key.txt secrets/mcp_gateway_key.txt

# Generate fresh rotated SESSION_HMAC_KEY and least-privilege database role passwords
python3 -c "import secrets, base64
s = base64.urlsafe_b64encode(secrets.token_bytes(32)).decode().rstrip('=')
open('secrets/session_hmac_key.txt', 'w').write(s + '\\n')
print('SESSION_HMAC_KEY=' + s)" >> .env
python3 -c "import secrets
for name, env_var in [
    ('postgres_password', 'POSTGRES_PASSWORD'),
    ('kanban_app_password', 'KANBAN_APP_DB_PASSWORD'),
    ('kanban_migrator_password', 'KANBAN_MIGRATOR_DB_PASSWORD'),
    ('kanban_relay_password', 'KANBAN_RELAY_DB_PASSWORD'),
]:
    pw = secrets.token_hex(24)
    open(f'secrets/{name}.txt', 'w').write(pw + '\\n')
    print(f'{env_var}={pw}')
" >> .env
chmod 600 .env secrets/*.txt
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
  -v relay_pw="${KANBAN_RELAY_DB_PASSWORD}" <<'EOSQL'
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
END $$;
ALTER ROLE kanban_migrator
  NOSUPERUSER NOCREATEDB CREATEROLE NOREPLICATION BYPASSRLS PASSWORD :'migrator_pw';
ALTER ROLE kanban_app
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'app_pw';
ALTER ROLE kanban_relay
  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD :'relay_pw';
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
            compose_yaml.replace("__POSTGRES_IMAGE__", POSTGRES_IMAGE)
            .replace("__EGRESS_ALLOWLIST__", DEFAULT_EGRESS_ALLOWLIST)
            .strip()
            + "\n"
        ),
        env_template=env_template.strip() + "\n",
        migration_steps_markdown=migration_steps_markdown.strip() + "\n",
        single_container_compose_yaml=single_container_compose_yaml.strip() + "\n",
    )
