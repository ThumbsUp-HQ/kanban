"""Unit tests for standalone to production Compose bundle exporter."""

from __future__ import annotations

import base64
import json
import re
import stat
from pathlib import Path

import yaml

from kanban.standalone.compose_export import export_production_bundle


def test_compose_export_with_keyring_carryover(tmp_path: Path) -> None:  # noqa: PLR0915
    """Test exporting compose bundle carrying over MASTER_KEK and KB_AUTH_PEPPER."""
    # Create synthetic standalone keyring.json
    keyring_dir = tmp_path / "secrets"
    keyring_dir.mkdir(parents=True)
    keyring_file = keyring_dir / "keyring.json"

    master_kek = base64.urlsafe_b64encode(b"\x11" * 32).decode("ascii").rstrip("=")
    auth_pepper = base64.urlsafe_b64encode(b"\x22" * 32).decode("ascii").rstrip("=")
    old_session_key = "s1aB3_OLD_SESSION_KEY_TO_BE_ROTATED_AWAY123"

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
    # Verify port 8444 is exposed on reverse-proxy
    assert "8444:8444" in services["reverse-proxy"]["ports"]

    assert "kanban-api" in services
    assert set(services["kanban-api"]["networks"]) == {"app_net", "data_net", "sandbox_net"}
    # Verify KB_TRUSTED_PROXIES environment variable configured for app_net
    api_env = services["kanban-api"].get("environment", {})
    assert "KB_TRUSTED_PROXIES" in api_env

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
    assert "agent_runtime_key" in set(services["agent-runtime"].get("secrets") or [])
    assert "env_file" not in services["agent-runtime"]
    for forbidden_secret in (
        "POSTGRES_PASSWORD",
        "KANBAN_APP_PASSWORD",
        "KANBAN_MIGRATOR_PASSWORD",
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

    assert "postgres" in services
    assert set(services["postgres"]["networks"]) == {"data_net"}
    assert services["postgres"]["user"] == "999:999"
    assert services["postgres"]["environment"]["POSTGRES_PASSWORD_FILE"] == (
        "/run/secrets/postgres_password"
    )
    assert "./init-db-roles.sh:/docker-entrypoint-initdb.d/01-kanban-roles.sh:ro" in (
        services["postgres"].get("volumes") or []
    )
    assert (out_dir / "init-db-roles.sh").is_file()

    assert "valkey" in services
    assert set(services["valkey"]["networks"]) == {"data_net"}
    assert services["valkey"]["user"] == "999:999"
    assert "--aclfile" in services["valkey"]["command"]
    assert "valkey_server_acl" in set(services["valkey"].get("secrets") or [])
    assert "valkey_acl" in set(services["outbox-relay"].get("secrets") or [])
    assert services["outbox-relay"]["depends_on"]["valkey"]["condition"] == "service_healthy"

    # 2. Verify Caddyfile content
    assert summary.caddyfile_path.is_file()
    caddy_content = summary.caddyfile_path.read_text(encoding="utf-8")
    assert domain in caddy_content
    assert "admin off" in caddy_content
    assert "handle /.well-known/oauth-* {" in caddy_content
    assert "handle /.well-known/* {" not in caddy_content
    assert "protocols tls1.3" in caddy_content
    assert "Content-Security-Policy" in caddy_content
    assert "reverse_proxy kanban-api:8000" in caddy_content
    assert "reverse_proxy mcp-server:8000" in caddy_content

    # Action 1: Stripped spoofable headers and blocked internal routes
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
    assert "header_up -X-Client-Cert-Pem" in caddy_content
    assert "header_up -X-KB-Service-Principal" in caddy_content
    assert "header_up -X-KB-Internal-Auth" in caddy_content

    # Action 2: Dedicated :8444 runner mTLS block
    assert ":8444 {" in caddy_content
    assert "mode require" in caddy_content
    assert "@runner_ws path /api/v1/agent-runners/ws /api/v1/agent-runners/ws/*" in caddy_content
    assert "X-Client-Cert-Pem {http.request.tls.client.certificate_pem}" in caddy_content
    assert "X-Client-Cert-Der-B64 {http.request.tls.client.certificate_der_base64}" in caddy_content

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
    assert env_vars["KB_TRUSTED_PROXIES"] == "172.28.0.10/32,127.0.0.1/32"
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

    secrets_dir = out_dir / "secrets"
    assert (secrets_dir / "master_kek.txt").read_text(encoding="utf-8").strip() == master_kek
    assert (secrets_dir / "auth_pepper.txt").read_text(encoding="utf-8").strip() == auth_pepper
    session_val = (secrets_dir / "session_hmac_key.txt").read_text(encoding="utf-8").strip()
    assert session_val != old_session_key
    assert len(session_val) >= 32
    assert (
        (secrets_dir / "valkey_acl.txt").read_text(encoding="utf-8").startswith("user default on >")
    )
    assert (secrets_dir / "agent_runtime_key.txt").read_text(encoding="utf-8").strip()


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
    assert "KB_TRUSTED_PROXIES=172.28.0.10/32,127.0.0.1/32" in env_content
    assert "KB_MASTER_KEK_B64=" not in env_content
    for secret_name in (
        "master_kek.txt",
        "auth_pepper.txt",
        "session_hmac_key.txt",
        "postgres_password.txt",
        "postgres_kanban_app_password.txt",
        "postgres_kanban_migrator_password.txt",
        "postgres_kanban_relay_password.txt",
        "postgres_kanban_agent_runtime_password.txt",
        "valkey_server_acl.txt",
        "kanban_app_password.txt",
        "kanban_migrator_password.txt",
        "kanban_relay_password.txt",
        "kanban_agent_runtime_password.txt",
        "agent_runtime_key.txt",
        "mcp_gateway_key.txt",
        "valkey_acl.txt",
    ):
        assert (out_dir / "secrets" / secret_name).is_file()


def test_compose_export_rejects_short_16_byte_root_key(tmp_path: Path) -> None:
    """Root keys shorter than 32 bytes are rejected and fresh 32-byte keys minted."""
    import pytest  # noqa: PLC0415

    short_kr = tmp_path / "short_keyring.json"
    short_kr.write_text(
        json.dumps(
            {
                "MASTER_KEK": (base64.urlsafe_b64encode(b"\x11" * 16).decode("ascii").rstrip("=")),
                "KB_AUTH_PEPPER": (
                    base64.urlsafe_b64encode(b"\x22" * 32).decode("ascii").rstrip("=")
                ),
            }
        ),
        encoding="utf-8",
    )
    summary = export_production_bundle(
        out_dir=tmp_path / "short_out",
        keyring_path=short_kr,
        domain="localhost",
    )
    assert summary.carried_over_secrets is False
    minted_kek = (tmp_path / "short_out" / "secrets" / "master_kek.txt").read_text().strip()
    assert len(base64.urlsafe_b64decode(minted_kek + "=" * (-len(minted_kek) % 4))) == 32

    # Malformed non-base64url KEK (validate=True rejects embedded '!' even on 32-byte payload)
    bad_b64_kr = tmp_path / "bad_b64_keyring.json"
    bad_b64_kr.write_text(
        json.dumps(
            {
                "MASTER_KEK": "A" * 42 + "!",
                "KB_AUTH_PEPPER": base64.urlsafe_b64encode(b"\x22" * 32)
                .decode("ascii")
                .rstrip("="),
            }
        ),
        encoding="utf-8",
    )
    assert (
        export_production_bundle(
            out_dir=tmp_path / "bad_b64_out", keyring_path=bad_b64_kr
        ).carried_over_secrets
        is False
    )

    # Short pepper also fails closed and mints fresh 32-byte keys
    short_pepper_kr = tmp_path / "short_pepper_keyring.json"
    short_pepper_kr.write_text(
        json.dumps(
            {
                "MASTER_KEK": base64.urlsafe_b64encode(b"\x11" * 32).decode("ascii").rstrip("="),
                "KB_AUTH_PEPPER": base64.urlsafe_b64encode(b"\x22" * 16)
                .decode("ascii")
                .rstrip("="),
            }
        ),
        encoding="utf-8",
    )
    assert (
        export_production_bundle(
            out_dir=tmp_path / "short_pepper_out", keyring_path=short_pepper_kr
        ).carried_over_secrets
        is False
    )

    # Hostile domain injection fails closed via validate_domain() before directory creation
    from kanban.standalone.compose_export import _decode_root_key  # noqa: PLC0415

    assert _decode_root_key("") is None
    assert _decode_root_key("ñ" * 43) is None

    bad_dom_dir = tmp_path / "bad_dom_out"
    with pytest.raises(ValueError, match="Invalid domain"):
        export_production_bundle(out_dir=bad_dom_dir, domain="evil.example { respond 200 }")
    assert not bad_dom_dir.exists()

    # Symlinked output directory and symlinked secrets directory fail closed
    real_dir = tmp_path / "real_dir"
    real_dir.mkdir()
    sym_out = tmp_path / "sym_out"
    sym_out.symlink_to(real_dir)
    with pytest.raises(ValueError, match="symlinked directory"):
        export_production_bundle(out_dir=sym_out)

    sym_sec_out = tmp_path / "sym_sec_out"
    sym_sec_out.mkdir()
    (sym_sec_out / "secrets").symlink_to(real_dir)
    with pytest.raises(ValueError, match="symlinked directory"):
        export_production_bundle(out_dir=sym_sec_out)


def test_compose_export_nonexistent_or_corrupt_keyring(tmp_path: Path) -> None:
    """Test edge cases with nonexistent, invalid JSON, and non-dict keyring files."""
    # 1. Non-existent path
    out_dir1 = tmp_path / "nonexistent_keyring"
    summary1 = export_production_bundle(
        out_dir=out_dir1,
        keyring_path=tmp_path / "does_not_exist.json",
        domain="localhost",
    )
    assert summary1.carried_over_secrets is False

    # 2. Corrupt JSON
    corrupt_file = tmp_path / "corrupt.json"
    corrupt_file.write_text("NOT_VALID_JSON{", encoding="utf-8")
    out_dir2 = tmp_path / "corrupt_keyring"
    summary2 = export_production_bundle(
        out_dir=out_dir2,
        keyring_path=corrupt_file,
        domain="localhost",
    )
    assert summary2.carried_over_secrets is False

    # 3. Valid JSON but not a dict (e.g., JSON list)
    list_file = tmp_path / "list_keyring.json"
    list_file.write_text("[1, 2, 3]", encoding="utf-8")
    out_dir3 = tmp_path / "list_keyring"
    summary3 = export_production_bundle(
        out_dir=out_dir3,
        keyring_path=list_file,
        domain="localhost",
    )
    assert summary3.carried_over_secrets is False

    # 4. Partial keyring (only MASTER_KEK, missing pepper)
    partial_file = tmp_path / "partial.json"
    partial_file.write_text(json.dumps({"MASTER_KEK": "partial_kek"}), encoding="utf-8")
    out_dir4 = tmp_path / "partial_keyring"
    summary4 = export_production_bundle(
        out_dir=out_dir4,
        keyring_path=partial_file,
        domain="localhost",
    )
    assert summary4.carried_over_secrets is False


def test_standalone_compose_export_and_repo_caddyfile_public_origin(tmp_path: Path) -> None:
    """Verify KB_PUBLIC_ORIGIN and pinned wss CSP in standalone compose_export and repo files."""
    out_dir = tmp_path / "standalone_prod"
    domain = "kanban.corp.local"
    summary = export_production_bundle(out_dir=out_dir, domain=domain)

    compose_data = yaml.safe_load(summary.compose_path.read_text(encoding="utf-8"))
    for svc in ("reverse-proxy", "kanban-api", "mcp-server"):
        assert "KB_PUBLIC_ORIGIN" in compose_data["services"][svc]["environment"]

    caddy_text = summary.caddyfile_path.read_text(encoding="utf-8")
    assert "manifest-src 'self';" in caddy_text
    assert f"connect-src 'self' wss://{domain};" in caddy_text

    env_text = summary.env_path.read_text(encoding="utf-8")
    assert f"KB_PUBLIC_ORIGIN=https://{domain}" in env_text

    repo_root = Path(__file__).resolve().parent.parent.parent.parent
    for rel in ("docker-compose.yml", "deploy/compose/docker-compose.yml"):
        repo_compose = yaml.safe_load((repo_root / rel).read_text(encoding="utf-8"))
        for svc in ("reverse-proxy", "kanban-api", "mcp-server"):
            assert "KB_PUBLIC_ORIGIN" in repo_compose["services"][svc]["environment"]

    repo_caddy = (repo_root / "deploy" / "caddy" / "Caddyfile").read_text(encoding="utf-8")
    assert "connect-src 'self' wss://{$KB_DOMAIN:localhost};" in repo_caddy
