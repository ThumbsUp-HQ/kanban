"""Standalone to production Compose bundle exporter.

Emits hardened 5-network docker-compose.yml, Caddyfile, and .env.production
carrying over MASTER_KEK and KB_AUTH_PEPPER while rotating session keys.
"""

from __future__ import annotations

import base64
import contextlib
import errno
import logging
import os
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from kanban.security.headers import build_csp_policy
from kanban.security.keys import KeyMaterialError, derive_subkey, load_key_material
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
# Normalized-path guard: collapses duplicate slashes, dot segments and %2e/%2f encodings so
# /internal and /api/v1/internal can never reach kanban-api through the public listener.
INTERNAL_ROUTES_NORM_REGEX: Final[str] = (
    r"(?i)(^/+(api/+(v[0-9]+/+)?)*internal($|/|%2f)"
    r"|/(\.|%2e){1,2}/+((api|v[0-9]+)/+)*internal($|/|%2f))"
)
DEFAULT_EGRESS_ALLOWLIST: Final[str] = (
    "api.openai.com,generativelanguage.googleapis.com,api.anthropic.com"
)
_MAX_DOMAIN_LEN: Final[int] = 253
_ASCII_SPACE_ORD: Final[int] = 0x20
_ASCII_DEL_ORD: Final[int] = 0x7F
_DOMAIN_LABEL_RE: Final[re.Pattern[str]] = re.compile(
    r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\Z",
    re.ASCII,
)


def validate_domain(domain: str) -> str:
    """Validate strict RFC 1035/1123 ASCII FQDN (or 'localhost') to prevent injection."""
    raw_domain: object = domain
    if not isinstance(raw_domain, str) or not raw_domain:
        msg = f"Invalid domain {domain!r}: domain must be a non-empty ASCII hostname"
        raise ValueError(msg)
    if not domain.isascii():
        msg = f"Invalid domain {domain!r}: non-ASCII characters are not permitted"
        raise ValueError(msg)
    if len(domain) > _MAX_DOMAIN_LEN:
        msg = f"Invalid domain {domain!r}: exceeds RFC 1035 253-character maximum"
        raise ValueError(msg)
    if domain != domain.strip() or any(
        ord(ch) <= _ASCII_SPACE_ORD or ord(ch) == _ASCII_DEL_ORD for ch in domain
    ):
        msg = f"Invalid domain {domain!r}: whitespace and control characters are forbidden"
        raise ValueError(msg)

    labels = domain.split(".")
    for label in labels:
        if not _DOMAIN_LABEL_RE.fullmatch(label):
            msg = (
                f"Invalid domain {domain!r}: label {label!r} violates RFC 1035/1123 hostname rules"
            )
            raise ValueError(msg)

    if len(labels) == 1:
        if domain.lower() != "localhost":
            msg = (
                f"Invalid domain {domain!r}: single-label hostnames other than "
                "'localhost' are not valid FQDNs"
            )
            raise ValueError(msg)
    elif not any(ch.isalpha() for ch in labels[-1]):
        msg = f"Invalid domain {domain!r}: TLD label {labels[-1]!r} must not be all-numeric"
        raise ValueError(msg)

    return domain


def _get_compose_template() -> str:
    """Return formatted docker-compose.yml content enforcing 5-network isolation."""
    return f"""services:
  reverse-proxy:
    image: {CADDY_IMAGE}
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
      edge_net: {{}}
      app_net:
        ipv4_address: 172.28.0.10
    volumes:
      - caddy_data:/data
      - caddy_config:/config
      - web_dist:/srv/www:ro
      - ./Caddyfile:/etc/caddy/Caddyfile:ro
    environment:
      KB_DOMAIN: "${{KB_DOMAIN:-localhost}}"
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
      - /tmp:rw,noexec,nosuid,nodev,size=64m
      - /run/kanban:rw,noexec,nosuid,nodev,size=16m
    # CASCADING CONTRACT [STOR-02, STOR-03, STOR-04, STOR-05]: Persistent stateful volumes.
    volumes:
      - attachments_data:/var/lib/kanban/data/attachments
      - git_mirrors_data:/var/lib/kanban/data/git-mirrors
      - backups_data:/var/lib/kanban/data/backups
      - imports_data:/var/lib/kanban/data/imports
    environment:
      KB_PUBLIC_ORIGIN: "${{KB_PUBLIC_ORIGIN:-https://${{KB_DOMAIN:-localhost}}}}"
      KB_TRUSTED_PROXIES: "${{KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}}"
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
    command:
      - "uvicorn"
      - "kanban.app:create_app"
      - "--factory"
      - "--host"
      - "0.0.0.0"
      - "--port"
      - "8000"
      - "--no-proxy-headers"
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
    secrets:
      - kanban_app_password
      - kanban_agent_runtime_password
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
      - /tmp:rw,noexec,nosuid,nodev,size=64m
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
      - /tmp:rw,noexec,nosuid,nodev,size=64m
    environment:
      KB_PUBLIC_ORIGIN: "${{KB_PUBLIC_ORIGIN:-https://${{KB_DOMAIN:-localhost}}}}"
      KB_TRUSTED_PROXIES: "${{KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}}"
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
      - "--no-proxy-headers"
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
      - /tmp:rw,noexec,nosuid,nodev,size=64m
      - /run/kanban:rw,noexec,nosuid,nodev,size=16m
    # CASCADING CONTRACT [STOR-03]: Read-only bare git mirrors shared with kanban-api.
    volumes:
      - git_mirrors_data:/var/lib/kanban/data/git-mirrors:ro
    environment:
      KANBAN_API_BASE_URL: "http://kanban-api:8000"
      KANBAN_REPO_MIRROR_DIR: "/var/lib/kanban/data/git-mirrors"
      KANBAN_SERVICE_KEY_FILE: "/run/secrets/agent_runtime_key"
      KANBAN_EGRESS_ALLOWLIST: "${{KANBAN_EGRESS_ALLOWLIST:-{DEFAULT_EGRESS_ALLOWLIST}}}"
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
      - /tmp:rw,noexec,nosuid,nodev,size=64m
    environment:
      KANBAN_DB_HOST: "postgres"
      KANBAN_DB_PORT: "5432"
      KANBAN_DB_NAME: "kanban"
      KANBAN_DB_USER: "kanban_relay"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/kanban_relay_password"
      KANBAN_VALKEY_ACL_FILE: "/run/secrets/valkey_acl"
    command: ["python", "-m", "database.outbox.relay"]
    networks:
      - data_net
    depends_on:
      kanban-migrate:
        condition: service_completed_successfully
      valkey:
        condition: service_healthy
    secrets:
      - kanban_relay_password
      - valkey_acl

  postgres:
    image: {POSTGRES_IMAGE}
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
    volumes:
      - pgdata:/var/lib/postgresql/data
      - ./init-db-roles.sh:/docker-entrypoint-initdb.d/01-kanban-roles.sh:ro
    environment:
      POSTGRES_DB: "${{POSTGRES_DB:-kanban}}"
      POSTGRES_USER: "${{POSTGRES_USER:-postgres}}"
      POSTGRES_PASSWORD_FILE: "/run/secrets/postgres_password"
      KANBAN_DB_PASSWORD_FILE: "/run/secrets/postgres_kanban_app_password"
      KANBAN_MIGRATOR_PASSWORD_FILE: "/run/secrets/postgres_kanban_migrator_password"
      KANBAN_RELAY_PASSWORD_FILE: "/run/secrets/postgres_kanban_relay_password"
      KANBAN_AGENT_RUNTIME_PASSWORD_FILE: "/run/secrets/postgres_kanban_agent_runtime_password"
    secrets:
      - postgres_password
      - postgres_kanban_app_password
      - postgres_kanban_migrator_password
      - postgres_kanban_relay_password
      - postgres_kanban_agent_runtime_password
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
    user: "999:999"
    cap_drop:
      - ALL
    security_opt:
      - "no-new-privileges:true"
    pids_limit: 100
    mem_limit: 256m
    # Enforce default-user password auth via UID-999 /run/secrets/valkey_server_acl (no nopass).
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
    validated_domain = validate_domain(domain)
    if public_origin is not None and any(
        ch in public_origin for ch in ("\r", "\n", "\x00", "{", "}", '"', "'", ";")
    ):
        msg = f"Invalid public_origin {public_origin!r}: forbidden directive characters"
        raise ValueError(msg)
    origin = (public_origin or f"https://{validated_domain}").strip().rstrip("/")
    csp_value = build_csp_policy(Settings(deployment_mode="production", public_origin=origin))
    return f"""{{
	admin off
	servers {{
		protocols h1 h2 h3
	}}
}}

{validated_domain} {{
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

	handle /.well-known/oauth-* {{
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

	handle /.well-known/openid-configuration* {{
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

	handle /.well-known/security.txt {{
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

	handle /robots.txt {{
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

	handle /openapi.json {{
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

	handle /.env {{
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

	@dot_or_encoded_traversal path_regexp (?i)(/\\.|%(?:25)*(?:2e|2f|5c|00))
	handle @dot_or_encoded_traversal {{
		respond 404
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

	header {{
		Strict-Transport-Security "max-age=63072000; includeSubDomains"
		X-Content-Type-Options "nosniff"
		Referrer-Policy "no-referrer"
		X-Frame-Options "DENY"
		X-Robots-Tag "noindex, nofollow"
		-Server
	}}

	@runner_ws path /api/v1/agent-runners/ws /api/v1/agent-runners/ws/*
	handle @runner_ws {{
		reverse_proxy kanban-api:8000 {{
			flush_interval -1
			header_up -X-Client-Cert-CN
			header_up -X-SSL-Client-Cert
			header_up -X-KB-Service-Principal
			header_up -X-KB-Internal-Auth
			header_up -X-KB-Internal-Timestamp
			header_up -X-KB-Internal-Signature
			header_up X-Client-Cert-Pem {{http.request.tls.client.certificate_pem}}
			header_up X-Client-Cert-Der-B64 {{http.request.tls.client.certificate_der_base64}}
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
    try:
        fd = os.open(str(tmp_env), flags, ENV_FILE_MODE)
    except OSError as err:
        if err.errno == errno.ELOOP:
            msg = f"Refusing to write environment file to symlinked path: {env_path}"
            raise ValueError(msg) from err
        raise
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


def _get_init_db_roles_script() -> str:
    """Return idempotent PostgreSQL initdb script provisioning least-privilege roles."""
    return """#!/usr/bin/env bash
set -euo pipefail

APP_PW_FILE="${KANBAN_DB_PASSWORD_FILE:-/run/secrets/kanban_app_password}"
MIGRATOR_PW_FILE="${KANBAN_MIGRATOR_PASSWORD_FILE:-/run/secrets/kanban_migrator_password}"
RELAY_PW_FILE="${KANBAN_RELAY_PASSWORD_FILE:-/run/secrets/kanban_relay_password}"
AGENT_RT_PW_FILE="${KANBAN_AGENT_RUNTIME_PASSWORD_FILE:-/run/secrets/kanban_agent_runtime_password}"

for pw_file in "${APP_PW_FILE}" "${MIGRATOR_PW_FILE}" "${RELAY_PW_FILE}" "${AGENT_RT_PW_FILE}"; do
  if [ ! -r "${pw_file}" ]; then
    echo "init-db-roles.sh: missing readable secret file ${pw_file}" >&2
    exit 1
  fi
done

APP_PW="$(tr -d '\\r\\n' < "${APP_PW_FILE}")"
MIGRATOR_PW="$(tr -d '\\r\\n' < "${MIGRATOR_PW_FILE}")"
RELAY_PW="$(tr -d '\\r\\n' < "${RELAY_PW_FILE}")"
AGENT_RT_PW="$(tr -d '\\r\\n' < "${AGENT_RT_PW_FILE}")"
if [ -z "${APP_PW}" ] || [ -z "${MIGRATOR_PW}" ] \\
   || [ -z "${RELAY_PW}" ] || [ -z "${AGENT_RT_PW}" ]; then
  echo "init-db-roles.sh: role password secret files must not be empty" >&2
  exit 1
fi

psql -v ON_ERROR_STOP=1 --username "${POSTGRES_USER}" --dbname "${POSTGRES_DB}" \\
  -v app_pw="${APP_PW}" \\
  -v migrator_pw="${MIGRATOR_PW}" \\
  -v relay_pw="${RELAY_PW}" \\
  -v agent_rt_pw="${AGENT_RT_PW}" <<'EOSQL'
-- Keep role passwords out of the server log and force SCRAM verifiers.
SET log_statement = 'none';
SET password_encryption = 'scram-sha-256';

CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS ltree;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE EXTENSION IF NOT EXISTS btree_gist;
CREATE EXTENSION IF NOT EXISTS vector;

DO $$
BEGIN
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
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_rls_reader') THEN
    CREATE ROLE app_rls_reader LOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'kb_infra_owner') THEN
    CREATE ROLE kb_infra_owner NOLOGIN NOINHERIT NOBYPASSRLS;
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
ALTER ROLE app_rls_reader  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
ALTER ROLE app_rls_reader  SET default_transaction_read_only = on;
ALTER ROLE kb_infra_owner  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;

GRANT kb_infra_owner TO kanban_migrator;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO kanban_migrator WITH GRANT OPTION;
GRANT USAGE, CREATE ON SCHEMA public TO kb_infra_owner;
GRANT USAGE ON SCHEMA public TO kanban_app, app_rls_reader, kanban_relay, kanban_agent_runtime;

DO $$
BEGIN
  EXECUTE format('GRANT CREATE, TEMPORARY ON DATABASE %I TO kanban_migrator', current_database());
  EXECUTE format('GRANT CONNECT, TEMPORARY ON DATABASE %I TO kanban_app', current_database());
  EXECUTE format(
    'GRANT CONNECT ON DATABASE %I TO kanban_relay, app_rls_reader, kanban_agent_runtime',
    current_database()
  );
END $$;
EOSQL
"""


def _assert_no_symlink_targets(paths: tuple[Path, ...]) -> None:
    """Reject any pre-existing symlink among target output paths."""
    for target_path in paths:
        if target_path.is_symlink():
            msg = f"Refusing to write file to symlinked path: {target_path}"
            raise ValueError(msg)


def _resolve_root_keys(keyring_path: Path | None) -> tuple[str, str, bool]:
    """Load carried-over KEK/pepper from keyring or mint fresh 256-bit keys."""
    if keyring_path is not None:
        keyring_data = _load_standalone_keyring(keyring_path)
        return keyring_data["MASTER_KEK"], keyring_data["KB_AUTH_PEPPER"], True
    return _generate_secret_b64url(), _generate_secret_b64url(), False


def export_production_bundle(
    out_dir: Path,
    *,
    keyring_path: Path | None = None,
    domain: str = "localhost",
) -> ComposeExportSummary:
    """Export hardened 5-network multi-container production bundle."""
    validated_domain = validate_domain(domain)
    master_kek_b64, pepper_b64, carried_over = _resolve_root_keys(keyring_path)

    master_kek_bytes = base64.b64decode(
        master_kek_b64 + "=" * (-len(master_kek_b64) % 4),
        altchars=b"-_",
        validate=True,
    )
    agent_service_key_b64 = (
        base64.urlsafe_b64encode(
            derive_subkey(master_kek_bytes, "internal-service-v2/agent-runtime")
        )
        .decode("ascii")
        .rstrip("=")
    )
    mcp_gateway_key_b64 = (
        base64.urlsafe_b64encode(derive_subkey(master_kek_bytes, "internal-service-v2/mcp-gateway"))
        .decode("ascii")
        .rstrip("=")
    )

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
        (
            compose_path,
            caddyfile_path,
            init_roles_path,
            env_path,
            *secret_paths,
        )
    )

    compose_path.write_text(_get_compose_template(), encoding="utf-8")
    caddyfile_path.write_text(_get_caddyfile_content(validated_domain), encoding="utf-8")
    init_roles_path.write_text(_get_init_db_roles_script(), encoding="utf-8")
    init_roles_path.chmod(0o750)

    fresh_session_key_b64 = _generate_secret_b64url()
    fresh_pg_password = _generate_secret_b64url()
    fresh_app_password = _generate_secret_b64url()
    fresh_migrator_password = _generate_secret_b64url()
    fresh_relay_password = _generate_secret_b64url()
    fresh_agent_runtime_password = _generate_secret_b64url()
    fresh_valkey_password = _generate_secret_b64url()
    valkey_acl_line = f"user default on >{fresh_valkey_password} ~* &* +@all"

    # Non-secret deployment metadata only; all credentials live in ./secrets/*.txt (*_FILE).
    env_lines = [
        f"KB_DOMAIN={validated_domain}",
        f"KB_PUBLIC_ORIGIN=https://{validated_domain}",
        "KB_TRUSTED_PROXIES=172.28.0.10/32,127.0.0.1/32",
        "POSTGRES_DB=kanban",
        "POSTGRES_USER=postgres",
    ]
    env_content = "\n".join(env_lines) + "\n"

    _write_env_file_atomic(env_path, env_content)

    # Scoped per-consumer-UID secret files (0600) mounted via Docker Compose secrets.
    for secret_path, secret_value in zip(
        secret_paths,
        (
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
        ),
        strict=True,
    ):
        _write_env_file_atomic(secret_path, f"{secret_value}\n")

    return ComposeExportSummary(
        out_dir=out_dir,
        compose_path=compose_path,
        caddyfile_path=caddyfile_path,
        env_path=env_path,
        carried_over_secrets=carried_over,
        domain=validated_domain,
    )
