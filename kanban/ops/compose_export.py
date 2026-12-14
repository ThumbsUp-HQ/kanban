"""Standalone to production Compose bundle exporter.

Emits hardened 5-network docker-compose.yml, Caddyfile, and .env.production
carrying over MASTER_KEK and KB_AUTH_PEPPER while rotating session keys.
"""

from __future__ import annotations

import base64
import contextlib
import logging
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from kanban.security.headers import build_csp_policy
from kanban.security.keys import KeyMaterialError, load_key_material
from kanban.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger("kanban.ops.compose_export")

ENV_FILE_MODE: Final[int] = 0o600

POSTGRES_IMAGE: Final[str] = (
    "pgvector/pgvector:pg16@sha256:0dd3149a06e4579a0d70d8fef9945636cd514005e7237deb27f9b67886f8dc4f"
)
VALKEY_IMAGE: Final[str] = (
    "valkey/valkey:8.0-alpine@sha256:19f0b3d350f5e6de618086d79ecdc9c474ab159bebb16ed95a92e4211562fee5"
)
CADDY_IMAGE: Final[str] = (
    "caddy:2.8-alpine@sha256:af32e97399febea808609119bb21544d0265c58a02836576e32a2d082c262c17"
)

CSP_VALUE: Final[str] = build_csp_policy()


def _get_compose_template() -> str:
    """Return formatted docker-compose.yml content enforcing 5-network isolation."""
    return f"""services:
  reverse-proxy:
    image: {CADDY_IMAGE}
    restart: unless-stopped
    read_only: true
    cap_drop:
      - ALL
    cap_add:
      - NET_BIND_SERVICE
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 256m
    tmpfs:
      - /tmp
      - /var/run
    ports:
      - "80:80"
      - "443:443"
      - "443:443/udp"
    networks:
      - edge_net
      - app_net
    volumes:
      - caddy_data:/data
      - caddy_config:/config
      - web_dist:/srv/www:ro
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
    environment:
      KB_DOMAIN: "${{KB_DOMAIN}}"
      KB_PUBLIC_ORIGIN: "${{KB_PUBLIC_ORIGIN:-https://${{KB_DOMAIN:-localhost}}}}"

  kanban-api:
    image: kanban:runtime-slim
    restart: unless-stopped
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 200
    mem_limit: 512m
    # CASCADING CONTRACT [STOR-07]: Ephemeral runtime sockets & status only; never stateful blobs.
    tmpfs:
      - /tmp
      - /run/kanban
    # CASCADING CONTRACT [STOR-02, STOR-03, STOR-04, STOR-05]: Persistent stateful volumes.
    volumes:
      - attachments_data:/var/lib/kanban/data/attachments
      - git_mirrors_data:/var/lib/kanban/data/git-mirrors
      - backups_data:/var/lib/kanban/data/backups
      - imports_data:/var/lib/kanban/data/imports
    environment:
      KB_PUBLIC_ORIGIN: "${{KB_PUBLIC_ORIGIN:-https://${{KB_DOMAIN:-localhost}}}}"
      KB_DATA_DIR: "/var/lib/kanban/data"
      KANBAN_ATTACHMENT_DIR: "/var/lib/kanban/data/attachments"
      KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"
      KB_BACKUP_DIR: "/var/lib/kanban/data/backups"
      KANBAN_IMPORTS_DIR: "/var/lib/kanban/data/imports"
    command:
      - "uvicorn"
      - "kanban.app:create_app"
      - "--factory"
      - "--host"
      - "0.0.0.0"
      - "--port"
      - "8000"
      - "--proxy-headers"
      - "--forwarded-allow-ips=*"
    networks:
      - app_net
      - data_net
    depends_on:
      postgres:
        condition: service_healthy
      kanban-migrate:
        condition: service_completed_successfully
    env_file:
      - .env.production

  kanban-migrate:
    image: kanban:runtime-slim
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
      - /tmp
    command: ["alembic", "upgrade", "head"]
    networks:
      - data_net
    depends_on:
      postgres:
        condition: service_healthy
    env_file:
      - .env.production

  mcp-server:
    image: kanban:runtime-slim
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
      - /tmp
    environment:
      KB_PUBLIC_ORIGIN: "${{KB_PUBLIC_ORIGIN:-https://${{KB_DOMAIN:-localhost}}}}"
    command:
      - "uvicorn"
      - "mcp.app:create_mcp_app"
      - "--factory"
      - "--host"
      - "0.0.0.0"
      - "--port"
      - "8000"
      - "--proxy-headers"
      - "--forwarded-allow-ips=*"
    networks:
      - app_net

  agent-runtime:
    image: kanban:runtime-slim
    restart: unless-stopped
    read_only: true
    user: "65532:65532"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 1024m
    tmpfs:
      - /tmp
      - /run/kanban
    # CASCADING CONTRACT [STOR-03]: Shared bare git mirrors volume with kanban-api.
    volumes:
      - git_mirrors_data:/var/lib/kanban/data/git-mirrors
    environment:
      KANBAN_API_BASE_URL: "http://kanban-api:8000"
      KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"
      KB_MASTER_KEK_B64: "${{KB_MASTER_KEK_B64}}"
    command: ["kanban-agent", "run-gate-worker"]
    networks:
      - app_net
      - egress_llm_net
    depends_on:
      - kanban-api

  script-sandbox:
    image: kanban:sandbox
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
      - /tmp
      - /run/kanban/sandbox:uid=10001,gid=10001,mode=0700
    environment:
      KANBAN_SANDBOX_SOCK: "/run/kanban/sandbox/worker.sock"
    command: ["run"]
    healthcheck:
      test: ["CMD", "python", "-m", "kanban.sandbox.worker", "--healthcheck", "--require-socket"]
      interval: 15s
      timeout: 5s
      retries: 3
    networks:
      - sandbox_net

  outbox-relay:
    image: kanban:runtime-slim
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
      - /tmp
    command: ["python", "-m", "database.outbox.relay"]
    networks:
      - data_net
    depends_on:
      kanban-migrate:
        condition: service_completed_successfully
    env_file:
      - .env.production

  postgres:
    image: {POSTGRES_IMAGE}
    restart: unless-stopped
    read_only: true
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 200
    mem_limit: 1024m
    tmpfs:
      - /tmp
      - /var/run/postgresql
    volumes:
      - pgdata:/var/lib/postgresql/data
    environment:
      POSTGRES_DB: "${{POSTGRES_DB:-kanban}}"
      POSTGRES_USER: "${{POSTGRES_USER:-postgres}}"
      POSTGRES_PASSWORD: "${{POSTGRES_PASSWORD}}"
    networks:
      - data_net
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${{POSTGRES_USER:-postgres}}"]
      interval: 5s
      timeout: 5s
      retries: 5

  valkey:
    image: {VALKEY_IMAGE}
    restart: unless-stopped
    read_only: true
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 256m
    tmpfs:
      - /tmp
    volumes:
      - valkeydata:/data
    networks:
      - data_net
    healthcheck:
      test: ["CMD", "valkey-cli", "ping"]
      interval: 5s
      timeout: 5s
      retries: 5

networks:
  edge_net:
    driver: bridge
  app_net:
    internal: true
  data_net:
    internal: true
  sandbox_net:
    internal: true
  egress_llm_net:
    driver: bridge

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


def _get_caddyfile_content(domain: str, *, public_origin: str | None = None) -> str:
    """Return formatted Caddyfile for domain terminating TLS 1.3."""
    origin = (public_origin or f"https://{domain}").strip().rstrip("/")
    csp_value = build_csp_policy(Settings(deployment_mode="production", public_origin=origin))
    return f"""{{
	servers {{
		protocols h1 h2 h3
	}}
}}

{domain} {{
	tls {{
		protocols tls1.3
	}}

	header {{
		Content-Security-Policy "{csp_value}"
		Strict-Transport-Security "max-age=63072000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		Referrer-Policy "no-referrer"
		X-Frame-Options "DENY"
		-Server
	}}

	@internal_routes path /internal/* /api/v1/internal/*
	respond @internal_routes 404

	handle /.well-known/* {{
		reverse_proxy kanban-api:8000 {{
			header_up -X-Client-Cert-Pem
			header_up -X-Client-Cert-Der-B64
			header_up -X-Client-Cert-CN
			header_up -X-SSL-Client-Cert
			header_up -X-KB-Service-Principal
			header_up -X-KB-Internal-Auth
			header_up -X-KB-Internal-Timestamp
			header_up -X-KB-Internal-Signature
		}}
	}}

	handle /oauth/* {{
		reverse_proxy kanban-api:8000 {{
			header_up -X-Client-Cert-Pem
			header_up -X-Client-Cert-Der-B64
			header_up -X-Client-Cert-CN
			header_up -X-SSL-Client-Cert
			header_up -X-KB-Service-Principal
			header_up -X-KB-Internal-Auth
			header_up -X-KB-Internal-Timestamp
			header_up -X-KB-Internal-Signature
		}}
	}}

	handle /api/* {{
		reverse_proxy kanban-api:8000 {{
			header_up -X-Client-Cert-Pem
			header_up -X-Client-Cert-Der-B64
			header_up -X-Client-Cert-CN
			header_up -X-SSL-Client-Cert
			header_up -X-KB-Service-Principal
			header_up -X-KB-Internal-Auth
			header_up -X-KB-Internal-Timestamp
			header_up -X-KB-Internal-Signature
		}}
	}}

	handle /ws {{
		reverse_proxy kanban-api:8000 {{
			flush_interval -1
			header_up -X-Client-Cert-Pem
			header_up -X-Client-Cert-Der-B64
			header_up -X-Client-Cert-CN
			header_up -X-SSL-Client-Cert
			header_up -X-KB-Service-Principal
			header_up -X-KB-Internal-Auth
			header_up -X-KB-Internal-Timestamp
			header_up -X-KB-Internal-Signature
		}}
	}}

	handle /sse* {{
		reverse_proxy kanban-api:8000 {{
			flush_interval -1
			header_up -X-Client-Cert-Pem
			header_up -X-Client-Cert-Der-B64
			header_up -X-Client-Cert-CN
			header_up -X-SSL-Client-Cert
			header_up -X-KB-Service-Principal
			header_up -X-KB-Internal-Auth
			header_up -X-KB-Internal-Timestamp
			header_up -X-KB-Internal-Signature
		}}
	}}

	@mcp path /mcp /mcp/*
	handle @mcp {{
		reverse_proxy mcp-server:8000 {{
			flush_interval -1
			header_up -X-Client-Cert-Pem
			header_up -X-Client-Cert-Der-B64
			header_up -X-Client-Cert-CN
			header_up -X-SSL-Client-Cert
			header_up -X-KB-Service-Principal
			header_up -X-KB-Internal-Auth
			header_up -X-KB-Internal-Timestamp
			header_up -X-KB-Internal-Signature
		}}
	}}

	handle {{
		root * /srv/www
		try_files {{path}} /index.html
		file_server {{
			precompressed br gzip
		}}
		@assets path /assets/*
		header @assets Cache-Control "public, max-age=31536000, immutable"
		@html path / /index.html
		header @html Cache-Control "no-cache"
	}}
}}
"""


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


def _load_standalone_keyring(keyring_path: Path) -> dict[str, str]:
    """Read and validate standalone keyring.json via load_key_material(); fail closed."""
    try:
        key_material = load_key_material(keyring_file=keyring_path)
    except (KeyMaterialError, OSError, ValueError) as err:
        msg = f"Failed to load standalone keyring at {keyring_path}: {err}"
        raise ValueError(msg) from err
    return {
        "MASTER_KEK": base64.urlsafe_b64encode(key_material.master_kek).decode("ascii").rstrip("="),
        "KB_AUTH_PEPPER": base64.urlsafe_b64encode(key_material.auth_pepper)
        .decode("ascii")
        .rstrip("="),
    }


def _write_env_file_atomic(env_path: Path, env_content: str) -> None:
    """Create .env.production atomically with mode 0600 via O_CREAT | O_EXCL | O_NOFOLLOW."""
    if env_path.is_symlink():
        msg = f"Refusing to write environment file to symlinked path: {env_path}"
        raise ValueError(msg)

    tmp_env = env_path.with_name(f".{env_path.name}.{os.getpid()}.{os.urandom(8).hex()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(str(tmp_env), flags, ENV_FILE_MODE)
    try:
        os.fchmod(fd, ENV_FILE_MODE)
        payload = env_content.encode("utf-8")
        view = memoryview(payload)
        written = 0
        while written < len(view):
            written += os.write(fd, view[written:])
    except Exception:
        with contextlib.suppress(OSError):
            tmp_env.unlink(missing_ok=True)
        raise
    finally:
        with contextlib.suppress(OSError):
            os.close(fd)

    if env_path.is_symlink():
        with contextlib.suppress(OSError):
            tmp_env.unlink(missing_ok=True)
        msg = f"Refusing to write environment file to symlinked path: {env_path}"
        raise ValueError(msg)
    try:
        tmp_env.replace(env_path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_env.unlink(missing_ok=True)
        raise


def export_production_bundle(
    out_dir: Path,
    *,
    keyring_path: Path | None = None,
    domain: str = "localhost",
) -> ComposeExportSummary:
    """Export hardened 5-network multi-container production bundle."""
    if keyring_path is not None:
        keyring_data = _load_standalone_keyring(keyring_path)
        master_kek_b64 = keyring_data["MASTER_KEK"]
        pepper_b64 = keyring_data["KB_AUTH_PEPPER"]
        carried_over = True
    else:
        master_kek_b64 = _generate_secret_b64url()
        pepper_b64 = _generate_secret_b64url()
        carried_over = False

    out_dir.mkdir(parents=True, exist_ok=True)

    compose_path = out_dir / "docker-compose.yml"
    compose_path.write_text(_get_compose_template(), encoding="utf-8")

    caddyfile_path = out_dir / "Caddyfile"
    caddyfile_path.write_text(_get_caddyfile_content(domain), encoding="utf-8")

    fresh_session_key_b64 = _generate_secret_b64url()
    fresh_pg_password = _generate_secret_b64url()
    fresh_app_password = _generate_secret_b64url()
    fresh_migrator_password = _generate_secret_b64url()
    fresh_valkey_password = _generate_secret_b64url()

    env_lines = [
        f"KB_DOMAIN={domain}",
        f"KB_PUBLIC_ORIGIN=https://{domain}",
        f"KB_MASTER_KEK_B64={master_kek_b64}",
        f"KB_AUTH_PEPPER_B64={pepper_b64}",
        f"KB_SESSION_HMAC_KEY_B64={fresh_session_key_b64}",
        "POSTGRES_DB=kanban",
        "POSTGRES_USER=postgres",
        f"POSTGRES_PASSWORD={fresh_pg_password}",
        f"KANBAN_APP_PASSWORD={fresh_app_password}",
        f"KANBAN_MIGRATOR_PASSWORD={fresh_migrator_password}",
        f"VALKEY_PASSWORD={fresh_valkey_password}",
    ]
    env_content = "\n".join(env_lines) + "\n"

    env_path = out_dir / ".env.production"
    _write_env_file_atomic(env_path, env_content)

    return ComposeExportSummary(
        out_dir=out_dir,
        compose_path=compose_path,
        caddyfile_path=caddyfile_path,
        env_path=env_path,
        carried_over_secrets=carried_over,
        domain=domain,
    )
