"""Standalone to production Compose bundle exporter.

Emits hardened 5-network docker-compose.yml, Caddyfile, and .env.production
carrying over MASTER_KEK and KB_AUTH_PEPPER while configuring trusted proxies,
runner mTLS listeners, and header stripping.
"""

from __future__ import annotations

import base64
import json
import logging
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from kanban.ops.compose_export import (
    _assert_no_symlink_targets,
    _get_init_db_roles_script,
    _write_env_file_atomic,
)
from kanban.security.headers import build_csp_policy
from kanban.security.keys import derive_subkey
from kanban.settings import Settings

if TYPE_CHECKING:
    from pathlib import Path

logger = logging.getLogger("kanban.standalone.compose_export")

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
# Normalized-path guard: collapses duplicate slashes, dot segments and %2e/%2f encodings so
# /internal and /api/v1/internal can never reach kanban-api through the public listener.
INTERNAL_ROUTES_NORM_REGEX: Final[str] = (
    r"(?i)(^/+(api/+(v[0-9]+/+)?)*internal($|/|%2f)"
    r"|/(\.|%2e){1,2}/+((api|v[0-9]+)/+)*internal($|/|%2f))"
)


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
      - "8444:8444"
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
      - sandbox_net
    depends_on:
      postgres:
        condition: service_healthy
      kanban-migrate:
        condition: service_completed_successfully
      valkey:
        condition: service_healthy
    environment:
      KB_PUBLIC_ORIGIN: "${{KB_PUBLIC_ORIGIN:-https://${{KB_DOMAIN:-localhost}}}}"
      KB_TRUSTED_PROXIES: "${{KB_TRUSTED_PROXIES:-172.28.0.0/16,127.0.0.1/32}}"
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "kanban"
      KANBAN_DB_USER: "kanban_app"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/kanban_app_password"
      KANBAN_VALKEY_ACL_FILE: "/run/secrets/valkey_acl"
      KANBAN_MASTER_KEK_FILE: "/run/secrets/master_kek"
      KANBAN_AUTH_PEPPER_FILE: "/run/secrets/auth_pepper"
      KANBAN_SESSION_HMAC_KEY_FILE: "/run/secrets/session_hmac_key"
      # Remote script sandbox over the private internal sandbox_net (zero local fallback).
      KANBAN_SANDBOX_ADDR: "script-sandbox:8765"
      KB_DATA_DIR: "/var/lib/kanban/data"
      KANBAN_ATTACHMENT_DIR: "/var/lib/kanban/data/attachments"
      KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"
      KB_BACKUP_DIR: "/var/lib/kanban/data/backups"
      KANBAN_IMPORTS_DIR: "/var/lib/kanban/data/imports"
    secrets:
      - kanban_app_password
      - valkey_acl
      - master_kek
      - auth_pepper
      - session_hmac_key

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
    environment:
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "kanban"
      KANBAN_DB_USER: "kanban_migrator"
      KANBAN_MIGRATOR_PASSWORD_FILE: "/run/secrets/kanban_migrator_password"
    command: ["alembic", "upgrade", "head"]
    networks:
      - data_net
    depends_on:
      postgres:
        condition: service_healthy
    secrets:
      - kanban_migrator_password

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
      # Stateless gateway: calls kanban-api with scoped internal HMAC (mcp-gateway subkey only).
      KB_MCP_MODE: "internal_hmac"
      KB_MCP_KANBAN_API_BASE_URL: "http://kanban-api:8000"
      KANBAN_SERVICE_KEY_FILE: "/run/secrets/mcp_gateway_key"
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
    depends_on:
      - kanban-api
    secrets:
      - mcp_gateway_key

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
      KANBAN_SERVICE_KEY_FILE: "/run/secrets/agent_runtime_key"
    command: ["kanban-agent", "run-gate-worker"]
    networks:
      - app_net
      - egress_llm_net
    depends_on:
      - kanban-api
    secrets:
      - agent_runtime_key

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
      valkey:
        condition: service_healthy
    environment:
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "${{POSTGRES_DB:-kanban}}"
      KANBAN_DB_USER: "kanban_relay"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/kanban_relay_password"
      KANBAN_VALKEY_ACL_FILE: "/run/secrets/valkey_acl"
    secrets:
      - kanban_relay_password
      - valkey_acl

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
      - ./init-db-roles.sh:/docker-entrypoint-initdb.d/01-kanban-roles.sh:ro
    environment:
      POSTGRES_DB: "${{POSTGRES_DB:-kanban}}"
      POSTGRES_USER: "${{POSTGRES_USER:-postgres}}"
      POSTGRES_PASSWORD_FILE: "/run/secrets/postgres_password"
    secrets:
      - postgres_password
      - kanban_app_password
      - kanban_migrator_password
      - kanban_relay_password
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
    # Enforce default-user password auth via /run/secrets/valkey_acl (no nopass).
    command: ["valkey-server", "--aclfile", "/run/secrets/valkey_acl", "--save", "60", "1"]
    tmpfs:
      - /tmp
    volumes:
      - valkeydata:/data
    secrets:
      - valkey_acl
    networks:
      - data_net
    healthcheck:
      test:
        - "CMD-SHELL"
        - >-
          REDISCLI_AUTH="$(sed -n 's/.*>\\([^ ]*\\).*/\\1/p'
          /run/secrets/valkey_acl | head -n1)" valkey-cli ping | grep -q PONG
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

secrets:
  postgres_password:
    file: ./secrets/postgres_password.txt
  kanban_app_password:
    file: ./secrets/kanban_app_password.txt
  kanban_migrator_password:
    file: ./secrets/kanban_migrator_password.txt
  kanban_relay_password:
    file: ./secrets/kanban_relay_password.txt
  agent_runtime_key:
    file: ./secrets/agent_runtime_key.txt
  mcp_gateway_key:
    file: ./secrets/mcp_gateway_key.txt
  valkey_acl:
    file: ./secrets/valkey_acl.txt
  master_kek:
    file: ./secrets/master_kek.txt
  auth_pepper:
    file: ./secrets/auth_pepper.txt
  session_hmac_key:
    file: ./secrets/session_hmac_key.txt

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

	@internal_routes path_regexp (?i)^/(api/(v[0-9]+/)?)?internal($|/|%2f)
	handle @internal_routes {{
		respond 404
	}}

	@internal_routes_norm path_regexp {INTERNAL_ROUTES_NORM_REGEX}
	handle @internal_routes_norm {{
		respond 404
	}}

	handle /llms* {{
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

	# Static SPA when web_dist is populated; otherwise fall through to kanban-api so an
	# empty named volume never turns the root into a Caddy 404 trap.
	handle {{
		root * /srv/www
		@has_static file /index.html
		handle @has_static {{
			try_files {{path}} /index.html
			file_server {{
				precompressed br gzip
			}}
			@assets path /assets/*
			header @assets Cache-Control "public, max-age=31536000, immutable"
			@html path / /index.html
			header @html Cache-Control "no-cache"
		}}
		handle {{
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
	}}
}}

:8444 {{
	tls {{
		protocols tls1.3
		client_auth {{
			mode require
		}}
	}}

	@runner_ws path /api/v1/agent-runners/ws /api/v1/agent-runners/ws/*
	handle @runner_ws {{
		reverse_proxy kanban-api:8000 {{
			flush_interval -1
			header_up X-Client-Cert-Pem {{http.request.tls.client.certificate_pem}}
			header_up X-Client-Cert-Der-B64 {{http.request.tls.client.certificate_der_base64}}
			header_up -X-KB-Service-Principal
			header_up -X-KB-Internal-Auth
			header_up -X-KB-Internal-Timestamp
			header_up -X-KB-Internal-Signature
		}}
	}}

	respond 404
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


_MIN_ROOT_KEY_BYTES: Final[int] = 32


def _decode_root_key(value: str) -> bytes | None:
    """Decode an unpadded base64url root key; return None when malformed or too short."""
    try:
        decoded = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except ValueError:
        return None
    return decoded if len(decoded) >= _MIN_ROOT_KEY_BYTES else None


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
            # Fail closed on partial or malformed key material: the scoped subkeys
            # are derived from MASTER_KEK, so only a 32-byte decodable root key is carried over.
            if candidate_kek and candidate_pepper and _decode_root_key(candidate_kek) is not None:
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
        secrets_dir / "kanban_app_password.txt",
        secrets_dir / "kanban_migrator_password.txt",
        secrets_dir / "kanban_relay_password.txt",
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
    caddyfile_path.write_text(_get_caddyfile_content(domain), encoding="utf-8")
    init_roles_path.write_text(_get_init_db_roles_script(), encoding="utf-8")
    init_roles_path.chmod(0o750)

    fresh_session_key_b64 = _generate_secret_b64url()
    fresh_valkey_password = _generate_secret_b64url()

    # Non-secret deployment metadata only; all credentials live in ./secrets/*.txt (*_FILE).
    env_content = (
        "\n".join(
            [
                f"KB_DOMAIN={domain}",
                f"KB_PUBLIC_ORIGIN=https://{domain}",
                "KB_TRUSTED_PROXIES=172.28.0.0/16",
                "POSTGRES_DB=kanban",
                "POSTGRES_USER=postgres",
            ]
        )
        + "\n"
    )
    _write_env_file_atomic(env_path, env_content)

    # Scoped secret files (0600) mounted into dedicated containers via Docker Compose secrets.
    secret_values = (
        _generate_secret_b64url(),
        _generate_secret_b64url(),
        _generate_secret_b64url(),
        _generate_secret_b64url(),
        agent_service_key_b64,
        f"user default on >{fresh_valkey_password} ~* &* +@all",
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
        domain=domain,
    )
