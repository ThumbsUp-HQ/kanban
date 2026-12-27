# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-734 (SEC-INFRA-010).

Covers CWE-250 closure across multi-container Docker Compose files:
1. All tmpfs mounts across all 9 services enforce noexec,nosuid,nodev,size=<cap>.
2. Valkey requires ACL authentication (--aclfile /run/secrets/valkey_acl) with
   secret scoping (valkey and kanban-api only) and authenticated healthcheck.
3. All 9 services declare explicit non-root user directives (including
   reverse-proxy 65532:65532 + NET_BIND_SERVICE, postgres 999:999, valkey 999:999).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, cast

import yaml

from scripts.check_compose_networks import validate_compose_dict

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILES = (
    REPO_ROOT / "docker-compose.yml",
    REPO_ROOT / "deploy" / "compose" / "docker-compose.yml",
)
MAX_TMPFS_SIZE_MB = 64
SIZE_RE = re.compile(r"(?:^|,)size=(\d+)m(?:,|$)")


def _load_compose(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_010_valkey_acl_and_nonroot_services_configured() -> None:
    """Valkey enforces --aclfile and all 9 services declare explicit non-root users."""
    expected_users = {
        "reverse-proxy": "65532:65532",
        "kanban-api": "65532:65532",
        "kanban-migrate": "65532:65532",
        "mcp-server": "65532:65532",
        "agent-runtime": "65532:65532",
        "script-sandbox": "10001:10001",
        "outbox-relay": "65532:65532",
        "postgres": "999:999",
        "valkey": "999:999",
    }

    for compose_path in COMPOSE_FILES:
        data = _load_compose(compose_path)
        assert "valkey_acl" in data["secrets"]

        services = data["services"]
        for svc_name, expected_user in expected_users.items():
            assert services[svc_name].get("user") == expected_user, (
                f"{compose_path} {svc_name} must run as {expected_user}"
            )

        assert "NET_BIND_SERVICE" in (services["reverse-proxy"].get("cap_add") or [])

        valkey = services["valkey"]
        assert "--aclfile" in valkey["command"]
        assert "/run/secrets/valkey_server_acl" in valkey["command"]
        assert set(valkey["secrets"]) == {"valkey_server_acl"}
        hc_cmd = " ".join(str(x) for x in valkey["healthcheck"]["test"])
        assert "/run/secrets/valkey_server_acl" in hc_cmd
        assert "REDISCLI_AUTH=" in hc_cmd
        assert "valkey-cli -a " not in hc_cmd

        api_svc = services["kanban-api"]
        assert "valkey_acl" in set(api_svc["secrets"])
        assert api_svc["environment"]["KANBAN_VALKEY_ACL_FILE"] == "/run/secrets/valkey_acl"

        relay_svc = services["outbox-relay"]
        assert "valkey_acl" in set(relay_svc["secrets"])
        assert relay_svc["environment"]["KANBAN_VALKEY_ACL_FILE"] == "/run/secrets/valkey_acl"
        assert relay_svc["depends_on"]["valkey"]["condition"] == "service_healthy"


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-010 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_010_blocks_executable_unbounded_tmpfs_and_unauth_valkey() -> None:
    """Every tmpfs mount sets noexec,nosuid,nodev,size=; zero root/unauth services exist."""
    for compose_path in COMPOSE_FILES:
        services = _load_compose(compose_path)["services"]
        for svc_name, svc_cfg in services.items():
            user = str(svc_cfg.get("user") or "")
            assert user, f"{compose_path} {svc_name} missing explicit non-root user"
            uid = user.split(":", 1)[0]
            assert uid not in {"0", "root"}, f"{compose_path} {svc_name} runs as root"

            tmpfs_list = svc_cfg.get("tmpfs") or []
            assert tmpfs_list, f"{compose_path} {svc_name} expected hardened tmpfs entries"
            for entry in tmpfs_list:
                entry_str = str(entry)
                assert ":" in entry_str, f"{compose_path} {svc_name} unhardened tmpfs: {entry_str}"
                opts = entry_str.split(":", 1)[1].split(",")
                for required_opt in ("noexec", "nosuid", "nodev"):
                    assert required_opt in opts, (
                        f"{compose_path} {svc_name} tmpfs missing {required_opt}: {entry_str}"
                    )
                for banned_opt in ("exec", "suid", "dev"):
                    assert banned_opt not in opts, (
                        f"{compose_path} {svc_name} tmpfs permits {banned_opt}: {entry_str}"
                    )
                assert SIZE_RE.search(entry_str.split(":", 1)[1]), (
                    f"{compose_path} {svc_name} tmpfs missing bounded size=<N>m: {entry_str}"
                )

            if svc_name not in {"kanban-api", "outbox-relay"}:
                assert "valkey_acl" not in set(svc_cfg.get("secrets") or [])
            if svc_name != "valkey":
                assert "valkey_server_acl" not in set(svc_cfg.get("secrets") or [])


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_010_uid_owned_runtime_tmpfs_and_network_policy_parity() -> None:
    """Postgres and script-sandbox tmpfs preserve matching UID/GID ownership and Compose parity."""
    for compose_path in COMPOSE_FILES:
        data = _load_compose(compose_path)
        assert validate_compose_dict(data) == [], f"{compose_path} failed network checks"

        pg_tmpfs = [str(e) for e in data["services"]["postgres"]["tmpfs"]]
        pg_run = next(e for e in pg_tmpfs if e.startswith("/var/run/postgresql:"))
        assert "uid=999" in pg_run
        assert "gid=999" in pg_run

        sb_tmpfs = [str(e) for e in data["services"]["script-sandbox"]["tmpfs"]]
        sb_run = next(e for e in sb_tmpfs if e.startswith("/run/kanban/sandbox:"))
        assert "uid=10001" in sb_run
        assert "gid=10001" in sb_run
        assert "mode=0700" in sb_run


# -----------------------------------------------------------------------------
# Case 4: Boundary Thresholds & Size Cap Enforcement
# -----------------------------------------------------------------------------
def test_sec_infra_010_tmpfs_size_caps_bounded() -> None:
    """Every tmpfs size cap across both Compose files is strictly bounded (1..64 MiB)."""
    for compose_path in COMPOSE_FILES:
        services = _load_compose(compose_path)["services"]
        for svc_name, svc_cfg in services.items():
            for entry in svc_cfg.get("tmpfs") or []:
                opts_str = str(entry).split(":", 1)[1]
                match = SIZE_RE.search(opts_str)
                assert match is not None
                size_mb = int(match.group(1))
                assert 1 <= size_mb <= MAX_TMPFS_SIZE_MB, (
                    f"{compose_path} {svc_name} tmpfs size {size_mb}m > {MAX_TMPFS_SIZE_MB}m"
                )
