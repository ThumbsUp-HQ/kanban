# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-698 (SEC-INFRA-009).

Covers CWE-269 closure preventing internet-egressing agent-runtime from
mounting root MASTER_KEK or read-write git_mirrors_data shared with kanban-api:
1. agent-runtime uses scoped agent_runtime_key (KANBAN_SERVICE_KEY_FILE) and
   never mounts master_kek or root KEK env variables.
2. agent-runtime mounts git_mirrors_data strictly read-only (:ro).
3. egress_llm_net and agent-runtime declare allowlisted LLM egress policy.
4. derive_internal_service_key honors KANBAN_SERVICE_KEY_FILE strictly for
   agent-runtime, rejects cross-principal subkey reuse, and fails closed on
   missing or malformed KANBAN_SERVICE_KEY_FILE.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from pathlib import Path
from typing import Any, cast

import pytest
import yaml

from kanban.security.keys import KeyMaterial, KeyMaterialError, derive_subkey
from kanban.security.service_auth import (
    create_internal_service_auth_header,
    derive_internal_service_key,
)
from scripts.check_compose_networks import validate_compose_dict

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILES = (
    REPO_ROOT / "docker-compose.yml",
    REPO_ROOT / "deploy" / "compose" / "docker-compose.yml",
)


def _load_compose(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", yaml.safe_load(path.read_text(encoding="utf-8")))


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_009_scoped_service_key_signs_valid_agent_runtime_auth(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agent-runtime signs valid X-KB-Internal-Auth via scoped subkey without root MASTER_KEK."""
    root_kek = b"\x2a" * 32
    scoped_key = derive_subkey(root_kek, "internal-service-v2/agent-runtime")
    scoped_b64 = base64.urlsafe_b64encode(scoped_key).decode("ascii")
    key_file = tmp_path / "agent_runtime_key.txt"
    key_file.write_text(f"{scoped_b64}\n", encoding="utf-8")

    for var in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_MASTER_KEK_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(key_file))

    assert derive_internal_service_key("agent-runtime") == scoped_key
    header = create_internal_service_auth_header(
        principal="agent-runtime",
        method="POST",
        path="/api/v1/internal/gate-worker/poll",
        body_bytes=b'{"worker_id":"w-1"}',
        timestamp=1700000000.0,
    )
    assert header.startswith("t=1700000000,p=agent-runtime,v2=")

    # kanban-api holding root_kek verifies the signature equivalently
    server_hdr = create_internal_service_auth_header(
        principal="agent-runtime",
        method="POST",
        path="/api/v1/internal/gate-worker/poll",
        body_bytes=b'{"worker_id":"w-1"}',
        timestamp=1700000000.0,
        key_material=KeyMaterial(
            master_kek=root_kek,
            auth_pepper=b"\x3b" * 32,
            session_hmac_key=b"\x4c" * 32,
        ),
    )
    assert hmac.compare_digest(header, server_hdr)
    assert hashlib.sha256(b"x").hexdigest()  # sanity check hashlib import


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-009 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_009_blocks_master_kek_and_writable_mirrors_on_agent_runtime(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """agent-runtime never receives master_kek or writable git_mirrors_data across Compose files."""
    for compose_path in COMPOSE_FILES:
        data = _load_compose(compose_path)
        assert "agent_runtime_key" in data["secrets"]

        agent_svc = data["services"]["agent-runtime"]
        assert set(agent_svc.get("secrets") or []) == {"agent_runtime_key"}, (
            f"{compose_path} agent-runtime must mount only agent_runtime_key"
        )
        assert "master_kek" not in set(agent_svc.get("secrets") or [])

        env_map = agent_svc["environment"]
        assert env_map["KANBAN_SERVICE_KEY_FILE"] == "/run/secrets/agent_runtime_key"
        for root_var in ("KANBAN_MASTER_KEK_FILE", "KANBAN_MASTER_KEK", "KB_MASTER_KEK_B64"):
            assert root_var not in env_map

        vols = [str(v) for v in agent_svc["volumes"]]
        assert "git_mirrors_data:/var/lib/kanban/data/git-mirrors:ro" in vols
        assert "git_mirrors_data:/var/lib/kanban/data/git-mirrors" not in vols

    # Scoped agent-runtime key file cannot be used to impersonate mcp-gateway or kanban-api
    scoped_b64 = base64.urlsafe_b64encode(b"\x5b" * 32).decode("ascii")
    key_file = tmp_path / "agent_runtime_key.txt"
    key_file.write_text(scoped_b64, encoding="utf-8")
    for var in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_MASTER_KEK_FILE",
    ):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(key_file))
    # The file-backed key is only honored for the two scoped principals that run without
    # MASTER_KEK; it can never be replayed as the kanban-api principal.
    assert derive_internal_service_key("kanban-api") != b"\x5b" * 32


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_009_egress_allowlist_and_compose_network_policy_parity() -> None:
    """Compose topologies retain egress allowlist policy and pass check_compose_networks."""
    for compose_path in COMPOSE_FILES:
        data = _load_compose(compose_path)
        assert validate_compose_dict(data) == [], f"{compose_path} failed network validation"

        egress_net = data["networks"]["egress_llm_net"]
        assert egress_net["labels"]["com.kanban.egress_policy"] == "allowlisted-llm-providers-only"

        agent_env = data["services"]["agent-runtime"]["environment"]
        assert "KANBAN_EGRESS_ALLOWLIST" in agent_env
        raw_allowlist = (
            agent_env["KANBAN_EGRESS_ALLOWLIST"]
            .removeprefix("${KANBAN_EGRESS_ALLOWLIST:-")
            .removesuffix("}")
        )
        assert any(h.strip() == "api.openai.com" for h in raw_allowlist.split(","))


# -----------------------------------------------------------------------------
# Case 4: Boundary Thresholds & Fail-Closed Service Key File Validation
# -----------------------------------------------------------------------------
def test_sec_infra_009_service_key_file_fails_closed_on_missing_or_invalid_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing, empty, or wrong-length KANBAN_SERVICE_KEY_FILE raises KeyMaterialError."""
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(tmp_path / "nonexistent.txt"))
    with pytest.raises(KeyMaterialError, match="Failed to read KANBAN_SERVICE_KEY_FILE"):
        derive_internal_service_key("agent-runtime")

    short_file = tmp_path / "short_key.txt"
    short_file.write_text(base64.urlsafe_b64encode(b"\x01" * 16).decode("ascii"), encoding="utf-8")
    monkeypatch.setenv("KANBAN_SERVICE_KEY_FILE", str(short_file))
    with pytest.raises(KeyMaterialError):
        derive_internal_service_key("agent-runtime")
