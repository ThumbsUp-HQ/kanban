# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-697 (SEC-INFRA-008).

Covers CWE-250 closure preventing multi-container Compose stacks from mounting
PostgreSQL superuser secret postgres_password into kanban-api, kanban-migrate,
or outbox-relay:
1. Provision separate Docker secrets (postgres_password, kanban_app_password,
   kanban_migrator_password, master_kek).
2. Restrict postgres_password strictly to postgres service; mount only
   kanban_app_password (NOSUPERUSER NOBYPASSRLS) in kanban-api and outbox-relay
   and only kanban_migrator_password in kanban-migrate.
3. Mount init-db-roles.sh read-only at /docker-entrypoint-initdb.d/ and verify
   parameterized psql role provisioning + fail-closed rejection on empty/missing secrets.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path
from typing import Any, cast

import yaml

from scripts.check_compose_networks import validate_compose_dict

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILES = (
    REPO_ROOT / "docker-compose.yml",
    REPO_ROOT / "deploy" / "compose" / "docker-compose.yml",
)
INIT_ROLES_SCRIPT = REPO_ROOT / "deploy" / "compose" / "init-db-roles.sh"
BOOTSTRAP_ROLES_SQL = REPO_ROOT / "database" / "bootstrap" / "roles.sql"


def _load_compose(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


def _install_fake_psql(tmp_path: Path) -> tuple[Path, Path, Path]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir(parents=True, exist_ok=True)
    args_log = tmp_path / "psql-args.log"
    stdin_log = tmp_path / "psql-stdin.sql"
    fake_psql = fake_bin / "psql"
    fake_psql.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        f'printf "%s\\n" "$@" > "{args_log}"\n'
        f'cat > "{stdin_log}"\n'
        "exit 0\n",
        encoding="utf-8",
    )
    fake_psql.chmod(fake_psql.stat().st_mode | stat.S_IEXEC)
    return fake_bin, args_log, stdin_log


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_008_compose_role_separation_and_initdb(tmp_path: Path) -> None:  # noqa: PLR0915
    """Compose services receive role-scoped secrets and valid initdb role provisioning."""
    for compose_path in COMPOSE_FILES:
        data = _load_compose(compose_path)
        top_secrets = data["secrets"]
        for req_secret in (
            "postgres_password",
            "kanban_app_password",
            "kanban_migrator_password",
            "kanban_relay_password",
            "kanban_agent_runtime_password",
            "master_kek",
        ):
            assert req_secret in top_secrets, f"{compose_path} missing secret {req_secret}"

        services = data["services"]
        api_svc = services["kanban-api"]
        assert {
            "kanban_app_password",
            "kanban_agent_runtime_password",
            "master_kek",
        }.issubset(set(api_svc["secrets"]))
        assert api_svc["environment"]["KANBAN_DB_USER"] == "kanban_app"
        assert (
            api_svc["environment"]["KANBAN_DB_PASSWORD_FILE"] == "/run/secrets/kanban_app_password"
        )
        assert api_svc["environment"]["KANBAN_AGENT_RUNTIME_DB_USER"] == "kanban_agent_runtime"
        assert (
            api_svc["environment"]["KANBAN_AGENT_RUNTIME_PASSWORD_FILE"]
            == "/run/secrets/kanban_agent_runtime_password"
        )

        mig_svc = services["kanban-migrate"]
        assert set(mig_svc["secrets"]) == {"kanban_migrator_password"}
        assert mig_svc["environment"]["KANBAN_DB_USER"] == "kanban_migrator"
        assert (
            mig_svc["environment"]["KANBAN_MIGRATOR_PASSWORD_FILE"]
            == "/run/secrets/kanban_migrator_password"
        )

        relay_svc = services["outbox-relay"]
        assert set(relay_svc["secrets"]) == {"kanban_relay_password", "valkey_acl"}
        assert relay_svc["environment"]["KANBAN_DB_USER"] == "kanban_relay"
        assert (
            relay_svc["environment"]["KANBAN_DB_PASSWORD_FILE"]
            == "/run/secrets/kanban_relay_password"
        )
        assert relay_svc["environment"]["KANBAN_VALKEY_ACL_FILE"] == "/run/secrets/valkey_acl"
        assert relay_svc["depends_on"]["valkey"]["condition"] == "service_healthy"

        pg_svc = services["postgres"]
        assert set(pg_svc["secrets"]) == {
            "postgres_password",
            "postgres_kanban_app_password",
            "postgres_kanban_migrator_password",
            "postgres_kanban_relay_password",
            "postgres_kanban_agent_runtime_password",
        }
        assert (
            pg_svc["environment"]["KANBAN_DB_PASSWORD_FILE"]
            == "/run/secrets/postgres_kanban_app_password"
        )
        assert (
            pg_svc["environment"]["KANBAN_MIGRATOR_PASSWORD_FILE"]
            == "/run/secrets/postgres_kanban_migrator_password"
        )
        assert (
            pg_svc["environment"]["KANBAN_RELAY_PASSWORD_FILE"]
            == "/run/secrets/postgres_kanban_relay_password"
        )
        assert (
            pg_svc["environment"]["KANBAN_AGENT_RUNTIME_PASSWORD_FILE"]
            == "/run/secrets/postgres_kanban_agent_runtime_password"
        )
        assert any(
            str(vol).endswith(":/docker-entrypoint-initdb.d/01-kanban-roles.sh:ro")
            for vol in pg_svc["volumes"]
        )

    assert INIT_ROLES_SCRIPT.is_file()
    fake_bin, args_log, stdin_log = _install_fake_psql(tmp_path)
    app_pw = tmp_path / "app.pw"
    mig_pw = tmp_path / "mig.pw"
    relay_pw = tmp_path / "relay.pw"
    ag_rt_pw = tmp_path / "ag_rt.pw"
    app_pw.write_text("strong-app-pass'quote!\n", encoding="utf-8")
    mig_pw.write_text("strong-mig-pass'quote!\n", encoding="utf-8")
    relay_pw.write_text("strong-relay-pass'quote!\n", encoding="utf-8")
    ag_rt_pw.write_text("strong-agrt-pass'quote!\n", encoding="utf-8")

    env = {
        "PATH": f"{fake_bin}:/usr/bin:/bin",
        "POSTGRES_USER": "postgres",
        "POSTGRES_DB": "kanban",
        "KANBAN_DB_PASSWORD_FILE": str(app_pw),
        "KANBAN_MIGRATOR_PASSWORD_FILE": str(mig_pw),
        "KANBAN_RELAY_PASSWORD_FILE": str(relay_pw),
        "KANBAN_AGENT_RUNTIME_PASSWORD_FILE": str(ag_rt_pw),
    }
    proc = subprocess.run(
        [str(INIT_ROLES_SCRIPT)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    args_text = args_log.read_text(encoding="utf-8")
    sql_text = stdin_log.read_text(encoding="utf-8")
    assert "app_pw=strong-app-pass'quote!" in args_text
    assert "migrator_pw=strong-mig-pass'quote!" in args_text
    assert "relay_pw=strong-relay-pass'quote!" in args_text
    assert "agent_rt_pw=strong-agrt-pass'quote!" in args_text
    assert "strong-app-pass" not in sql_text
    assert "strong-mig-pass" not in sql_text
    assert "strong-relay-pass" not in sql_text
    assert "strong-agrt-pass" not in sql_text
    assert "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS" in sql_text


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-008 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_008_blocks_superuser_and_migrator_secrets_in_app_services() -> None:
    """Only postgres may mount postgres_password; app services never receive BYPASSRLS creds."""
    for compose_path in COMPOSE_FILES:
        services = _load_compose(compose_path)["services"]
        for svc_name, svc_cfg in services.items():
            svc_secrets = set(svc_cfg.get("secrets") or [])
            if svc_name != "postgres":
                assert "postgres_password" not in svc_secrets, (
                    f"{compose_path} {svc_name} must never mount postgres_password"
                )
            if svc_name in {"kanban-api", "outbox-relay", "mcp-server", "agent-runtime"}:
                assert "kanban_migrator_password" not in svc_secrets, (
                    f"{compose_path} {svc_name} must never mount kanban_migrator_password"
                )
            env_map = svc_cfg.get("environment") or {}
            if svc_name != "postgres" and isinstance(env_map, dict):
                assert "POSTGRES_PASSWORD_FILE" not in env_map
                assert "POSTGRES_USER" not in env_map


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_008_parity_with_bootstrap_roles_and_compose_network_policy() -> None:
    """Compose initdb matches database/bootstrap/roles.sql and passes check_compose_networks."""
    bootstrap_sql = BOOTSTRAP_ROLES_SQL.read_text(encoding="utf-8")
    init_sql = INIT_ROLES_SCRIPT.read_text(encoding="utf-8")
    for ext in ("pgcrypto", "ltree", "pg_trgm", "btree_gist", "vector"):
        assert f"CREATE EXTENSION IF NOT EXISTS {ext};" in init_sql
    for role_line in (
        "ALTER ROLE kanban_migrator NOSUPERUSER NOCREATEDB CREATEROLE NOREPLICATION BYPASSRLS",
        "ALTER ROLE kanban_app      NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
        "ALTER ROLE app_rls_reader  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
        "ALTER ROLE kanban_relay    NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
        (
            "ALTER ROLE kanban_agent_runtime "
            "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS NOINHERIT"
        ),
        "ALTER ROLE kb_infra_owner  NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS",
    ):
        assert role_line in bootstrap_sql
        assert role_line in init_sql

    for compose_path in COMPOSE_FILES:
        cfg = _load_compose(compose_path)
        assert validate_compose_dict(cfg) == [], f"{compose_path} failed policy checks"


# -----------------------------------------------------------------------------
# Case 4: Boundary Thresholds & Fail-Closed Secret File Validation
# -----------------------------------------------------------------------------
def test_sec_infra_008_initdb_fails_closed_on_missing_or_empty_secrets(tmp_path: Path) -> None:
    """init-db-roles.sh rejects missing or empty secret files before invoking psql."""
    fake_bin, args_log, _ = _install_fake_psql(tmp_path)
    empty_pw = tmp_path / "empty.pw"
    valid_pw = tmp_path / "valid.pw"
    empty_pw.write_text("\n", encoding="utf-8")
    valid_pw.write_text("nonempty\n", encoding="utf-8")

    # 1. Missing app secret file
    env_missing = {
        "PATH": f"{fake_bin}:{os.environ.get('PATH', '')}",
        "POSTGRES_USER": "postgres",
        "POSTGRES_DB": "kanban",
        "KANBAN_DB_PASSWORD_FILE": str(tmp_path / "missing_app.pw"),
        "KANBAN_MIGRATOR_PASSWORD_FILE": str(valid_pw),
        "KANBAN_RELAY_PASSWORD_FILE": str(valid_pw),
        "KANBAN_AGENT_RUNTIME_PASSWORD_FILE": str(valid_pw),
    }
    p_missing = subprocess.run(
        [str(INIT_ROLES_SCRIPT)],
        env=env_missing,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_missing.returncode == 1
    assert "missing readable secret file" in p_missing.stderr

    # 2. Missing migrator secret file
    env_missing_mig = {
        **env_missing,
        "KANBAN_DB_PASSWORD_FILE": str(valid_pw),
        "KANBAN_MIGRATOR_PASSWORD_FILE": str(tmp_path / "missing_mig.pw"),
    }
    p_missing_mig = subprocess.run(
        [str(INIT_ROLES_SCRIPT)],
        env=env_missing_mig,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_missing_mig.returncode == 1
    assert "missing readable secret file" in p_missing_mig.stderr

    # 3. Empty secret file
    env_empty = {
        **env_missing,
        "KANBAN_DB_PASSWORD_FILE": str(empty_pw),
        "KANBAN_MIGRATOR_PASSWORD_FILE": str(valid_pw),
    }
    p_empty = subprocess.run(
        [str(INIT_ROLES_SCRIPT)],
        env=env_empty,
        capture_output=True,
        text=True,
        check=False,
    )
    assert p_empty.returncode == 1
    assert "must not be empty" in p_empty.stderr
    assert not args_log.exists()
