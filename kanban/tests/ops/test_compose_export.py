"""Unit tests for standalone to production Compose bundle exporter."""

from __future__ import annotations

import base64
import json
import re
import stat
from typing import TYPE_CHECKING

import pytest
import yaml

from kanban.ops.compose_export import export_production_bundle

if TYPE_CHECKING:
    from pathlib import Path


def test_compose_export_with_keyring_carryover(tmp_path: Path) -> None:  # noqa: PLR0915
    """Test exporting compose bundle carrying over MASTER_KEK and KB_AUTH_PEPPER."""
    # Create synthetic standalone keyring.json
    keyring_dir = tmp_path / "secrets"
    keyring_dir.mkdir(parents=True)
    keyring_file = keyring_dir / "keyring.json"

    master_kek = base64.urlsafe_b64encode(b"\x11" * 32).decode("ascii").rstrip("=")
    auth_pepper = base64.urlsafe_b64encode(b"\x22" * 32).decode("ascii").rstrip("=")
    old_session_key = base64.urlsafe_b64encode(b"\x33" * 32).decode("ascii").rstrip("=")

    keyring_file.write_text(
        json.dumps(
            {
                "version": 1,
                "created_at": "2026-11-11T00:00:00Z",
                "MASTER_KEK": master_kek,
                "KB_AUTH_PEPPER": auth_pepper,
                "SESSION_HMAC_KEY": old_session_key,
                "db_roles": {
                    "kanban_app": "app_pw_123",
                    "kanban_migrator": "mig_pw_123",
                },
            }
        ),
        encoding="utf-8",
    )
    keyring_file.chmod(0o600)

    out_dir = tmp_path / "prod_bundle"
    domain = "kanban.production.corp"

    summary = export_production_bundle(
        out_dir=out_dir,
        keyring_path=keyring_file,
        domain=domain,
    )

    assert summary.carried_over_secrets is True
    assert summary.domain == domain

    # 1. Verify docker-compose.yml structure and network isolation
    assert summary.compose_path.is_file()
    compose_content = summary.compose_path.read_text(encoding="utf-8")
    compose_data = yaml.safe_load(compose_content)

    assert "services" in compose_data
    assert "networks" in compose_data

    # Networks check
    networks = compose_data["networks"]
    assert "edge_net" in networks
    assert networks["app_net"].get("internal") is True
    assert networks["data_net"].get("internal") is True
    assert networks["sandbox_net"].get("internal") is True
    assert "egress_llm_net" in networks

    # Services check
    services = compose_data["services"]
    assert "reverse-proxy" in services
    assert set(services["reverse-proxy"]["networks"]) == {"edge_net", "app_net"}

    assert "kanban-api" in services
    assert set(services["kanban-api"]["networks"]) == {"app_net", "data_net", "sandbox_net"}

    # CRITICAL: mcp-server must strictly NOT be on data_net
    assert "mcp-server" in services
    assert set(services["mcp-server"]["networks"]) == {"app_net"}
    assert "data_net" not in services["mcp-server"]["networks"]

    assert "agent-runtime" in services
    assert set(services["agent-runtime"]["networks"]) == {"app_net", "egress_llm_net"}
    assert "data_net" not in services["agent-runtime"]["networks"]
    assert services["agent-runtime"]["command"] == ["kanban-agent", "run-gate-worker"]
    assert "agent_placeholder" not in compose_content
    agent_env = services["agent-runtime"].get("environment", {})
    assert agent_env == {
        "KANBAN_API_BASE_URL": "http://kanban-api:8000",
        "KANBAN_REPO_MIRROR_DIR": "/var/lib/kanban/data/git-mirrors",
        "KANBAN_SERVICE_KEY_FILE": "/run/secrets/agent_runtime_key",
        "KANBAN_EGRESS_ALLOWLIST": (
            "${KANBAN_EGRESS_ALLOWLIST:-api.openai.com,generativelanguage.googleapis.com,api.anthropic.com}"
        ),
    }
    assert "env_file" not in services["agent-runtime"]
    for forbidden_secret in (
        "POSTGRES_PASSWORD",
        "KANBAN_APP_PASSWORD",
        "KANBAN_MIGRATOR_PASSWORD",
        "KANBAN_RELAY_PASSWORD",
        "VALKEY_PASSWORD",
        "KB_MASTER_KEK_B64",
        "KANBAN_MASTER_KEK",
        "KANBAN_MASTER_KEK_FILE",
        "KB_AUTH_PEPPER_B64",
        "KB_SESSION_HMAC_KEY_B64",
    ):
        assert forbidden_secret not in agent_env

    assert "script-sandbox" in services
    assert set(services["script-sandbox"]["networks"]) == {"sandbox_net"}
    assert services["script-sandbox"]["user"] == "10001:10001"
    sandbox_tmpfs = set(services["script-sandbox"].get("tmpfs", []))
    assert "/run/kanban/sandbox:uid=10001,gid=10001,mode=0700,noexec,nosuid,nodev,size=16m" in (
        sandbox_tmpfs
    )
    assert "/run/kanban" not in sandbox_tmpfs
    assert services["script-sandbox"]["environment"]["KANBAN_SANDBOX_SOCK"] == (
        "/run/kanban/sandbox/worker.sock"
    )
    assert "8444:8444" in services["reverse-proxy"]["ports"]

    assert "postgres" in services
    assert set(services["postgres"]["networks"]) == {"data_net"}

    assert "valkey" in services
    assert set(services["valkey"]["networks"]) == {"data_net"}

    # 2. Verify Caddyfile content
    assert summary.caddyfile_path.is_file()
    caddy_content = summary.caddyfile_path.read_text(encoding="utf-8")
    assert domain in caddy_content
    assert "admin off" in caddy_content
    assert "handle /.well-known/oauth-* {" in caddy_content
    assert "handle /.well-known/* {" not in caddy_content
    assert ":8444 {" in caddy_content
    assert "protocols tls1.3" in caddy_content
    assert "Content-Security-Policy" in caddy_content
    assert "reverse_proxy kanban-api:8000" in caddy_content
    assert "reverse_proxy mcp-server:8000" in caddy_content
    assert "@internal_routes path_regexp" in caddy_content
    assert "@internal_routes_norm path_regexp" in caddy_content
    assert re.search(r"handle\s+@internal_routes\s*\{\s*respond\s+404\s*\}", caddy_content)
    assert re.search(r"handle\s+@internal_routes_norm\s*\{\s*respond\s+404\s*\}", caddy_content)
    assert not re.search(r"^\s*respond\s+@internal_routes\s+404", caddy_content, re.MULTILINE)
    # Empty web_dist volume must fall back to kanban-api instead of a Caddy 404 trap.
    assert "@has_static file /index.html" in caddy_content
    assert "handle /llms* {" in caddy_content
    static_tail = caddy_content[caddy_content.index("@has_static file /index.html") :]
    assert "reverse_proxy kanban-api:8000" in static_tail.split(":8444")[0]
    assert "header_up -X-KB-Service-Principal" in caddy_content
    assert "header_up -X-KB-Internal-Auth" in caddy_content
    assert "header_up -X-KB-Internal-Signature" in caddy_content

    # 2b. Scoped mcp-gateway HKDF subkey (never the root MASTER_KEK) is mounted as a secret
    mcp_key_path = out_dir / "secrets" / "mcp_gateway_key.txt"
    assert mcp_key_path.is_file()
    assert stat.S_IMODE(mcp_key_path.stat().st_mode) == 0o600
    mcp_key_text = mcp_key_path.read_text(encoding="utf-8").strip()
    assert mcp_key_text
    assert mcp_key_text != master_kek
    assert mcp_key_text != auth_pepper
    assert "mcp_gateway_key" in compose_data["secrets"]
    assert services["mcp-server"]["environment"]["KB_MCP_MODE"] == "internal_hmac"
    assert services["kanban-api"]["environment"]["KANBAN_SANDBOX_ADDR"] == "script-sandbox:8765"
    assert services["script-sandbox"]["environment"]["KANBAN_SANDBOX_TCP_ADDR"] == "0.0.0.0:8765"

    # 3. Verify .env.production holds non-secret metadata only and secrets/* hold *_FILE values
    assert summary.env_path.is_file()
    mode = stat.S_IMODE(summary.env_path.stat().st_mode)
    assert mode == 0o600

    env_content = summary.env_path.read_text(encoding="utf-8")
    env_vars: dict[str, str] = {}
    for line in env_content.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            env_vars[k.strip()] = v.strip()

    assert env_vars["KB_DOMAIN"] == domain
    for plaintext_secret_key in (
        "KB_MASTER_KEK_B64",
        "KB_AUTH_PEPPER_B64",
        "KB_SESSION_HMAC_KEY_B64",
        "POSTGRES_PASSWORD",
        "KANBAN_APP_PASSWORD",
        "KANBAN_MIGRATOR_PASSWORD",
        "KANBAN_RELAY_PASSWORD",
        "VALKEY_PASSWORD",
    ):
        assert plaintext_secret_key not in env_vars
    for split_env in (".env.api", ".env.migrate", ".env.relay"):
        assert not (out_dir / split_env).exists()

    # Preserved and rotated cryptographic keys live strictly in mode-0600 secrets/*.txt
    secrets_dir = out_dir / "secrets"
    assert (secrets_dir / "master_kek.txt").read_text(encoding="utf-8").strip() == master_kek
    assert (secrets_dir / "auth_pepper.txt").read_text(encoding="utf-8").strip() == auth_pepper
    session_key_val = (secrets_dir / "session_hmac_key.txt").read_text(encoding="utf-8").strip()
    assert session_key_val != old_session_key
    assert len(session_key_val) >= 32

    for pw_file in (
        "postgres_password.txt",
        "kanban_app_password.txt",
        "kanban_migrator_password.txt",
        "kanban_relay_password.txt",
        "valkey_acl.txt",
        "master_kek.txt",
        "auth_pepper.txt",
        "session_hmac_key.txt",
    ):
        target_pw = secrets_dir / pw_file
        assert target_pw.is_file()
        assert stat.S_IMODE(target_pw.stat().st_mode) == 0o600
        assert target_pw.read_text(encoding="utf-8").strip()

    assert "valkey_acl" in set(services["outbox-relay"]["secrets"])
    assert services["outbox-relay"]["environment"]["KANBAN_VALKEY_ACL_FILE"] == (
        "/run/secrets/valkey_acl"
    )
    assert services["outbox-relay"]["depends_on"]["valkey"]["condition"] == "service_healthy"


def test_compose_export_without_keyring(tmp_path: Path) -> None:
    """Test exporting compose bundle when no standalone keyring exists."""
    out_dir = tmp_path / "fresh_prod"
    summary = export_production_bundle(
        out_dir=out_dir,
        keyring_path=None,
        domain="fresh.kanban.local",
    )

    assert summary.carried_over_secrets is False
    assert summary.env_path.is_file()
    mode = stat.S_IMODE(summary.env_path.stat().st_mode)
    assert mode == 0o600

    env_content = summary.env_path.read_text(encoding="utf-8")
    assert "KB_PUBLIC_ORIGIN=https://fresh.kanban.local" in env_content
    assert "KB_MASTER_KEK_B64=" not in env_content
    for secret_name in (
        "master_kek.txt",
        "auth_pepper.txt",
        "session_hmac_key.txt",
        "postgres_password.txt",
        "kanban_app_password.txt",
        "kanban_migrator_password.txt",
        "kanban_relay_password.txt",
        "valkey_acl.txt",
    ):
        assert (out_dir / "secrets" / secret_name).is_file()


def test_compose_export_pins_public_origin_and_manifest_csp(tmp_path: Path) -> None:
    """Verify KB_PUBLIC_ORIGIN and manifest-src/wss CSP pinning in exported bundle."""
    out_dir = tmp_path / "csp_bundle"
    domain = "board.example.org"
    summary = export_production_bundle(out_dir=out_dir, domain=domain)

    compose_data = yaml.safe_load(summary.compose_path.read_text(encoding="utf-8"))
    for svc in ("reverse-proxy", "kanban-api", "mcp-server"):
        assert "KB_PUBLIC_ORIGIN" in compose_data["services"][svc]["environment"]

    caddy_text = summary.caddyfile_path.read_text(encoding="utf-8")
    assert "manifest-src 'self';" in caddy_text
    assert f"connect-src 'self' wss://{domain};" in caddy_text


def test_compose_export_nonexistent_or_corrupt_keyring(tmp_path: Path) -> None:
    """Verify ops compose export fails closed on missing, corrupt, or partial keyrings."""
    with pytest.raises(ValueError, match="Failed to load standalone keyring"):
        export_production_bundle(
            out_dir=tmp_path / "missing_kr",
            keyring_path=tmp_path / "does_not_exist.json",
        )

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{invalid", encoding="utf-8")
    corrupt.chmod(0o600)
    with pytest.raises(ValueError, match="Failed to load standalone keyring"):
        export_production_bundle(out_dir=tmp_path / "corrupt_kr", keyring_path=corrupt)

    list_kr = tmp_path / "list.json"
    list_kr.write_text("[1, 2]", encoding="utf-8")
    list_kr.chmod(0o600)
    with pytest.raises(ValueError, match="Failed to load standalone keyring"):
        export_production_bundle(out_dir=tmp_path / "list_kr", keyring_path=list_kr)

    partial_kr = tmp_path / "partial.json"
    partial_kr.write_text(json.dumps({"MASTER_KEK": "only-kek"}), encoding="utf-8")
    partial_kr.chmod(0o600)
    with pytest.raises(ValueError, match="Failed to load standalone keyring"):
        export_production_bundle(out_dir=tmp_path / "partial_kr", keyring_path=partial_kr)
