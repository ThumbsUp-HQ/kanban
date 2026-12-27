# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression and contract tests for SEC-OPSIO-009 (KAN-641).

Covers CWE-250 closure for over-privileged secret sharing, superuser DB
connections, wildcard proxy trust, and missing container hardening in
kanban/ops/compose_export.py and kanban/standalone/export_service.py:
1. Authorized Happy-Path Non-Regression: valid 5-network Compose bundle and
   standalone export YAML pass check_compose_networks and STOR-01..08 contracts,
   and scoped agent_runtime_key signs valid internal service auth headers.
2. Exploit / Bypass Closure (SEC-OPSIO-009 Negative Security Invariant):
   - agent-runtime, mcp-server, outbox-relay, and kanban-migrate never mount
     monolithic .env.production and never receive MASTER_KEK, AUTH_PEPPER,
     SESSION_HMAC_KEY, or POSTGRES_PASSWORD.
   - kanban / kanban-api connects as least-privilege kanban_app (NOBYPASSRLS),
     kanban-migrate as kanban_migrator, outbox-relay as kanban_relay, and
     only postgres receives POSTGRES_PASSWORD.
   - Zero --forwarded-allow-ips=*, zero --proxy-headers, zero unpinned
     third-party infra tags; all services enforce read_only: true,
     cap_drop: [ALL], no-new-privileges:true, non-root user, and resource caps.
3. Environment & Mode Compatibility Parity (keyring carryover vs fresh mint,
   custom domain, standalone export payload & runbook parity).
4. Resource, Concurrency & Boundary Limits (atomic 0600 env/secret creation
   under umask 0000, symlinked secrets dir rejection, pids/mem bounds).
"""

from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import re
import stat
from typing import TYPE_CHECKING, Any

import pytest
import yaml

from kanban.ops.compose_export import (
    CADDY_IMAGE,
    POSTGRES_IMAGE,
    VALKEY_IMAGE,
    export_production_bundle,
)
from kanban.security.keys import KeyMaterial, derive_subkey
from kanban.security.service_auth import (
    create_internal_service_auth_header,
    derive_internal_service_key,
)
from kanban.standalone.export_service import generate_compose_export
from scripts.check_compose_networks import validate_compose_dict

if TYPE_CHECKING:
    from pathlib import Path

FORBIDDEN_ROOT_SECRETS_IN_AUX = (
    "KB_MASTER_KEK_B64",
    "KANBAN_MASTER_KEK",
    "KANBAN_MASTER_KEK_FILE",
    "MASTER_KEK",
    "KB_AUTH_PEPPER_B64",
    "KANBAN_AUTH_PEPPER",
    "AUTH_PEPPER",
    "KB_SESSION_HMAC_KEY_B64",
    "KANBAN_SESSION_HMAC_KEY",
    "SESSION_HMAC_KEY",
    "POSTGRES_PASSWORD",
    "KANBAN_APP_PASSWORD",
    "KANBAN_APP_DB_PASSWORD",
    "VALKEY_PASSWORD",
)

PER_SERVICE_FORBIDDEN_ROLE_PASSWORDS: dict[str, tuple[str, ...]] = {
    "agent-runtime": (
        "KANBAN_MIGRATOR_PASSWORD",
        "KANBAN_MIGRATOR_DB_PASSWORD",
        "KANBAN_RELAY_PASSWORD",
        "KANBAN_RELAY_DB_PASSWORD",
    ),
    "mcp-server": (
        "KANBAN_MIGRATOR_PASSWORD",
        "KANBAN_MIGRATOR_DB_PASSWORD",
        "KANBAN_RELAY_PASSWORD",
        "KANBAN_RELAY_DB_PASSWORD",
    ),
    "kanban-migrate": (
        "KANBAN_RELAY_PASSWORD",
        "KANBAN_RELAY_DB_PASSWORD",
    ),
    "outbox-relay": (
        "KANBAN_MIGRATOR_PASSWORD",
        "KANBAN_MIGRATOR_DB_PASSWORD",
    ),
}

EXPECTED_THIRD_PARTY_IMAGES = {
    "postgres": POSTGRES_IMAGE,
    "valkey": VALKEY_IMAGE,
    "reverse-proxy": CADDY_IMAGE,
}


def _b64url_32(seed: int) -> str:
    """Return deterministic 32-byte unpadded base64url key for tests."""
    return base64.urlsafe_b64encode(bytes([seed]) * 32).decode("ascii").rstrip("=")


def _parse_env_file(path: Path) -> dict[str, str]:
    """Parse a KEY=VALUE env file into a dictionary."""
    result: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        result[key.strip()] = val.strip()
    return result


def _assert_container_hardened(svc_name: str, svc_cfg: dict[str, Any]) -> None:
    """Verify read_only, non-root user, cap_drop, no-new-privileges, and resource limits."""
    assert svc_cfg.get("read_only") is True, f"{svc_name} missing read_only: true"

    user = str(svc_cfg.get("user") or "")
    assert user, f"{svc_name} missing explicit non-root user"
    uid = user.split(":", 1)[0]
    assert uid not in {"0", "root"}, f"{svc_name} runs as root ({user})"

    cap_drop = [str(c).upper() for c in (svc_cfg.get("cap_drop") or [])]
    assert "ALL" in cap_drop, f"{svc_name} missing cap_drop: [ALL]"

    sec_opts = [str(o).lower() for o in (svc_cfg.get("security_opt") or [])]
    assert any("no-new-privileges:true" in o for o in sec_opts), (
        f"{svc_name} missing security_opt no-new-privileges:true"
    )

    pids_limit = svc_cfg.get("pids_limit")
    assert isinstance(pids_limit, int), (
        f"{svc_name} missing integer pids_limit (got {pids_limit!r})"
    )
    assert 1 <= pids_limit <= 500, f"{svc_name} out-of-bounds pids_limit (got {pids_limit!r})"

    mem_limit = str(svc_cfg.get("mem_limit") or "")
    assert re.fullmatch(r"\d+[mg]", mem_limit), (
        f"{svc_name} missing bounded mem_limit (got {mem_limit!r})"
    )

    tmpfs_entries = svc_cfg.get("tmpfs") or []
    assert tmpfs_entries, f"{svc_name} missing tmpfs mounts for read_only rootfs"


# ---------------------------------------------------------------------------
# 1. Authorized Happy-Path Non-Regression (Positive)
# ---------------------------------------------------------------------------


def test_case_1_happy_path_exports_pass_network_and_scoped_auth(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Both exporters produce valid hardened YAML and scoped agent-runtime auth works."""
    kr_dir = tmp_path / "keyring"
    kr_dir.mkdir(parents=True)
    kr_path = kr_dir / "keyring.json"
    kek_b64 = _b64url_32(0x19)
    pepper_b64 = _b64url_32(0x2A)
    old_sess_b64 = _b64url_32(0x3B)
    kr_path.write_text(
        json.dumps(
            {
                "version": 1,
                "created_at": "2026-12-13T00:00:00Z",
                "MASTER_KEK": kek_b64,
                "KB_AUTH_PEPPER": pepper_b64,
                "SESSION_HMAC_KEY": old_sess_b64,
            }
        ),
        encoding="utf-8",
    )
    kr_path.chmod(0o600)

    bundle_dir = tmp_path / "prod_bundle"
    summary = export_production_bundle(
        bundle_dir,
        keyring_path=kr_path,
        domain="kanban.corp.example",
    )
    assert summary.carried_over_secrets is True

    ops_compose = yaml.safe_load(summary.compose_path.read_text(encoding="utf-8"))
    assert validate_compose_dict(ops_compose) == []

    # Verify static reverse-proxy IP and pinned trusted proxies matching KAN-785
    app_net_subnets = [
        cfg.get("subnet") for cfg in ops_compose["networks"]["app_net"]["ipam"]["config"]
    ]
    assert "172.28.0.0/16" in app_net_subnets
    assert ops_compose["services"]["reverse-proxy"]["networks"]["app_net"]["ipv4_address"] == (
        "172.28.0.10"
    )
    for api_svc_name in ("kanban-api", "mcp-server"):
        svc = ops_compose["services"][api_svc_name]
        assert "--no-proxy-headers" in svc["command"]
        assert svc["environment"]["KB_TRUSTED_PROXIES"] == (
            "${KB_TRUSTED_PROXIES:-172.28.0.10/32,127.0.0.1/32}"
        )

    # Verify derived scoped agent_runtime_key signs headers accepted by kanban-api root KEK
    agent_key_path = bundle_dir / "secrets" / "agent_runtime_key.txt"
    assert agent_key_path.is_file()
    assert stat.S_IMODE(agent_key_path.stat().st_mode) == 0o600
    expected_subkey = derive_subkey(b"\x19" * 32, "internal-service-v2/agent-runtime")
    expected_subkey_b64 = base64.urlsafe_b64encode(expected_subkey).decode("ascii").rstrip("=")
    assert agent_key_path.read_text(encoding="utf-8").strip() == expected_subkey_b64

    for var in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_MASTER_KEK_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(agent_key_path))
    assert derive_internal_service_key("agent-runtime") == expected_subkey

    agent_hdr = create_internal_service_auth_header(
        principal="agent-runtime",
        method="POST",
        path="/api/v1/internal/gate-worker/claim",
        body_bytes=b"{}",
        timestamp=1700000000.0,
    )
    api_hdr = create_internal_service_auth_header(
        principal="agent-runtime",
        method="POST",
        path="/api/v1/internal/gate-worker/claim",
        body_bytes=b"{}",
        timestamp=1700000000.0,
        key_material=KeyMaterial(
            master_kek=b"\x19" * 32,
            auth_pepper=b"\x2a" * 32,
            session_hmac_key=b"\x4c" * 32,
        ),
    )
    assert agent_hdr == api_hdr

    # Standalone export_service payload is valid YAML and passes full Compose policy checks
    standalone_payload = generate_compose_export()
    standalone_compose = yaml.safe_load(standalone_payload.compose_yaml)
    assert validate_compose_dict(standalone_compose) == []
    assert set(standalone_compose["networks"]) >= {
        "edge_net",
        "app_net",
        "data_net",
        "sandbox_net",
        "egress_llm_net",
    }
    assert "data_net" not in standalone_compose["services"]["mcp-server"]["networks"]
    assert "data_net" not in standalone_compose["services"]["script-sandbox"]["networks"]
    assert "data_net" not in standalone_compose["services"]["agent-runtime"]["networks"]


# ---------------------------------------------------------------------------
# 2. Exploit / Bypass Closure (SEC-OPSIO-009 Negative Security Invariant)
# ---------------------------------------------------------------------------


def _assert_service_file_pointers(label: str, cfg: dict[str, Any], api_name: str) -> None:
    """Assert services use least-privilege *_FILE pointers instead of raw passwords."""
    api_env = cfg["services"][api_name]["environment"]
    assert api_env["KANBAN_DB_USER"] == "kanban_app", f"{label} wrong DB user"
    assert api_env["KANBAN_DB_PASSWORD_FILE"] == "/run/secrets/kanban_app_password"
    assert api_env["KANBAN_MASTER_KEK_FILE"] == "/run/secrets/master_kek"
    assert api_env["KANBAN_AUTH_PEPPER_FILE"] == "/run/secrets/auth_pepper"
    assert api_env["KANBAN_SESSION_HMAC_KEY_FILE"] == "/run/secrets/session_hmac_key"

    mig_env = cfg["services"]["kanban-migrate"]["environment"]
    assert mig_env["KANBAN_DB_USER"] == "kanban_migrator"
    assert mig_env["KANBAN_MIGRATOR_PASSWORD_FILE"] == "/run/secrets/kanban_migrator_password"

    relay_env = cfg["services"]["outbox-relay"]["environment"]
    assert relay_env["KANBAN_DB_USER"] == "kanban_relay"
    assert relay_env["KANBAN_DB_PASSWORD_FILE"] == "/run/secrets/kanban_relay_password"


def _assert_aux_services_isolated(label: str, cfg: dict[str, Any]) -> None:
    """Assert auxiliary services never mount .env.production or receive root/foreign secrets."""
    aux_services = ("agent-runtime", "mcp-server", "outbox-relay", "kanban-migrate")
    services = cfg["services"]
    for svc_name in aux_services:
        assert svc_name in services, f"{label} missing {svc_name}"
        svc = services[svc_name]
        env_files = [str(f) for f in (svc.get("env_file") or [])]
        assert ".env.production" not in env_files, (
            f"{label} {svc_name} mounts monolithic .env.production"
        )
        env_map = svc.get("environment") or {}
        if isinstance(env_map, dict):
            disallowed = (
                FORBIDDEN_ROOT_SECRETS_IN_AUX + PER_SERVICE_FORBIDDEN_ROLE_PASSWORDS[svc_name]
            )
            for forbidden in disallowed:
                assert forbidden not in env_map, (
                    f"{label} {svc_name} leaks {forbidden} in environment"
                )
                for env_val in env_map.values():
                    assert f"${{{forbidden}" not in str(env_val), (
                        f"{label} {svc_name} interpolates {forbidden}"
                    )
        svc_secrets = set(svc.get("secrets") or [])
        assert "master_kek" not in svc_secrets
        assert "postgres_password" not in svc_secrets


def test_case_2_blocks_secret_over_sharing_superuser_db_wildcard_proxy_and_unhardened_containers(
    tmp_path: Path,
) -> None:
    """Enforce least-privilege secrets, kanban_app DB role, pinned images, and hardening."""
    bundle_dir = tmp_path / "hardened_bundle"
    summary = export_production_bundle(bundle_dir, domain="sec.kanban.local")
    ops_raw = summary.compose_path.read_text(encoding="utf-8")
    ops_cfg = yaml.safe_load(ops_raw)

    standalone_payload = generate_compose_export()
    standalone_raw = standalone_payload.compose_yaml
    standalone_cfg = yaml.safe_load(standalone_raw)

    # 2a. Auxiliary containers MUST NOT mount monolithic .env.production or receive root secrets
    _assert_aux_services_isolated("compose_export.py", ops_cfg)
    _assert_aux_services_isolated("export_service.py", standalone_cfg)

    # Verify zero plaintext .env.* secret files in compose_export.py; all credentials use *_FILE
    for split_env in (".env.api", ".env.migrate", ".env.relay"):
        assert not (bundle_dir / split_env).exists()
    for svc_name, svc_cfg in ops_cfg["services"].items():
        assert not svc_cfg.get("env_file"), f"compose_export.py {svc_name} must not mount env_file"

    # 2b. kanban-api connects strictly as kanban_app (never postgres superuser)
    _assert_service_file_pointers("compose_export.py", ops_cfg, "kanban-api")
    _assert_service_file_pointers("export_service.py", standalone_cfg, "kanban-api")

    # 2c. Zero wildcard proxy flags, zero broad 172.28.0.0/16 proxy trust, zero unpinned infra
    for label, raw_text, cfg in (
        ("compose_export.py", ops_raw, ops_cfg),
        ("export_service.py", standalone_raw, standalone_cfg),
    ):
        assert "--forwarded-allow-ips=*" not in raw_text, f"{label} retains --forwarded-allow-ips=*"
        assert "--proxy-headers" not in raw_text, f"{label} retains --proxy-headers"
        assert "172.28.0.0/16" not in str(
            cfg["services"]
            .get("kanban-api", cfg["services"].get("kanban"))["environment"]
            .get("KB_TRUSTED_PROXIES", "")
        )
        assert "172.28.0.0/16" not in str(
            cfg["services"]["mcp-server"]["environment"].get("KB_TRUSTED_PROXIES", "")
        )

        for svc_name, svc_cfg in cfg["services"].items():
            image = str(svc_cfg.get("image") or "")
            if svc_name in EXPECTED_THIRD_PARTY_IMAGES:
                assert image == EXPECTED_THIRD_PARTY_IMAGES[svc_name], (
                    f"{label} {svc_name} image must be pinned digest, got {image}"
                )
                assert "@sha256:" in image
                assert not image.endswith(":latest")

            _assert_container_hardened(f"{label}:{svc_name}", svc_cfg)


# ---------------------------------------------------------------------------
# 3. Environment & Mode Compatibility Parity
# ---------------------------------------------------------------------------


def test_case_3_mode_compatibility_carryover_vs_fresh_and_runbook_parity(
    tmp_path: Path,
) -> None:
    """Fresh vs carryover exports keep distinct keys while matching security posture."""
    fresh_dir = tmp_path / "fresh"
    fresh_summary = export_production_bundle(fresh_dir, keyring_path=None, domain="app.local")
    assert fresh_summary.carried_over_secrets is False

    fresh_prod = _parse_env_file(fresh_summary.env_path)
    assert fresh_prod["KB_TRUSTED_PROXIES"] == "172.28.0.10/32,127.0.0.1/32"
    for secret_key in (
        "KB_MASTER_KEK_B64",
        "KB_AUTH_PEPPER_B64",
        "KB_SESSION_HMAC_KEY_B64",
        "POSTGRES_PASSWORD",
        "KANBAN_APP_PASSWORD",
        "KANBAN_MIGRATOR_PASSWORD",
        "KANBAN_RELAY_PASSWORD",
        "VALKEY_PASSWORD",
    ):
        assert secret_key not in fresh_prod

    # Derived agent_runtime_key matches fresh MASTER_KEK in secrets/master_kek.txt
    fresh_kek_b64 = (fresh_dir / "secrets" / "master_kek.txt").read_text(encoding="utf-8").strip()
    fresh_kek_raw = base64.urlsafe_b64decode(fresh_kek_b64 + "=" * (-len(fresh_kek_b64) % 4))
    expected_fresh_agent_key = (
        base64.urlsafe_b64encode(derive_subkey(fresh_kek_raw, "internal-service-v2/agent-runtime"))
        .decode("ascii")
        .rstrip("=")
    )
    assert (fresh_dir / "secrets" / "agent_runtime_key.txt").read_text(
        encoding="utf-8"
    ).strip() == expected_fresh_agent_key

    # All generated role passwords are distinct 256-bit secrets
    role_passwords = {
        (fresh_dir / "secrets" / "postgres_password.txt").read_text(encoding="utf-8").strip(),
        (fresh_dir / "secrets" / "kanban_app_password.txt").read_text(encoding="utf-8").strip(),
        (fresh_dir / "secrets" / "kanban_migrator_password.txt")
        .read_text(encoding="utf-8")
        .strip(),
        (fresh_dir / "secrets" / "kanban_relay_password.txt").read_text(encoding="utf-8").strip(),
        (fresh_dir / "secrets" / "valkey_acl.txt")
        .read_text(encoding="utf-8")
        .split(">", 1)[1]
        .split()[0],
    }
    assert len(role_passwords) == 5

    # export_service.py env_template holds zero plaintext passwords/keys; runbook documents secrets
    payload = generate_compose_export()
    for forbidden_env_key in (
        "POSTGRES_PASSWORD=",
        "KANBAN_APP_DB_PASSWORD=",
        "KANBAN_MIGRATOR_DB_PASSWORD=",
        "KANBAN_RELAY_DB_PASSWORD=",
        "MASTER_KEK=",
        "AUTH_PEPPER=",
        "SESSION_HMAC_KEY=",
    ):
        assert forbidden_env_key not in payload.env_template
    assert "KB_TRUSTED_PROXIES=172.28.0.10/32,127.0.0.1/32" in payload.env_template
    assert "secrets/agent_runtime_key.txt" in payload.migration_steps_markdown
    assert "NOBYPASSRLS" in payload.migration_steps_markdown


# ---------------------------------------------------------------------------
# 4. Resource, Concurrency & Boundary Limits
# ---------------------------------------------------------------------------


def test_case_4_atomic_0600_secret_files_symlink_rejection_and_concurrency(
    tmp_path: Path,
) -> None:
    """Split env/secret files enforce 0600 under umask 0000 and reject symlink targets."""
    umask_dir = tmp_path / "umask0_bundle"
    old_umask = os.umask(0o000)
    try:
        export_production_bundle(umask_dir, domain="umask.kanban.local")
    finally:
        os.umask(old_umask)

    assert stat.S_IMODE((umask_dir / "secrets").stat().st_mode) == 0o700
    expected_0600_files = [
        umask_dir / ".env.production",
        umask_dir / "secrets" / "postgres_password.txt",
        umask_dir / "secrets" / "kanban_app_password.txt",
        umask_dir / "secrets" / "kanban_migrator_password.txt",
        umask_dir / "secrets" / "kanban_relay_password.txt",
        umask_dir / "secrets" / "agent_runtime_key.txt",
        umask_dir / "secrets" / "mcp_gateway_key.txt",
        umask_dir / "secrets" / "valkey_acl.txt",
        umask_dir / "secrets" / "master_kek.txt",
        umask_dir / "secrets" / "auth_pepper.txt",
        umask_dir / "secrets" / "session_hmac_key.txt",
    ]
    for sec_file in expected_0600_files:
        assert sec_file.is_file(), f"Missing secret file {sec_file}"
        assert stat.S_IMODE(sec_file.stat().st_mode) == 0o600, (
            f"Expected 0600 mode on {sec_file}, got {oct(stat.S_IMODE(sec_file.stat().st_mode))}"
        )

    # Symlinked secrets directory or secret file fails closed
    sym_sec_bundle = tmp_path / "sym_secrets_bundle"
    sym_sec_bundle.mkdir()
    (sym_sec_bundle / "secrets").symlink_to(tmp_path / "victim_dir")
    with pytest.raises(ValueError, match="symlinked directory"):
        export_production_bundle(sym_sec_bundle)

    sym_key_bundle = tmp_path / "sym_key_bundle"
    (sym_key_bundle / "secrets").mkdir(parents=True)
    (sym_key_bundle / "secrets" / "master_kek.txt").symlink_to(tmp_path / "victim_key")
    with pytest.raises(ValueError, match="symlinked path"):
        export_production_bundle(sym_key_bundle)

    # Concurrent exports remain isolated and error-free
    def _run_export(idx: int) -> bool:
        out = tmp_path / f"concurrent_{idx}"
        res = export_production_bundle(out, domain=f"node-{idx}.kanban.local")
        return res.compose_path.is_file() and (out / "secrets" / "master_kek.txt").is_file()

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        outcomes = list(pool.map(_run_export, range(8)))
    assert all(outcomes)
