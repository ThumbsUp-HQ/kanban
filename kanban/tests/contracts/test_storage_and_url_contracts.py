# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""CI parity and round-trip gate for cascading storage, URI, and crypto contracts (KAN-584)."""

# ruff: noqa: PLR0915, C901, SLF001

from __future__ import annotations

import base64
import gzip
import hashlib
import io
import json
import os
import re
import tarfile
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any
from unittest.mock import patch

import pytest
import yaml
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.testing.pg_harness import build_dsn
from deploy.standalone.entrypoint import (
    _PASSTHROUGH_ENV_VARS,
    build_child_env,
    ensure_attachments_dir,
    execute_privileged_op,
)
from kanban.ai_config.service import build_ai_provider_aad
from kanban.api.deps import PrincipalContext
from kanban.attachments.storage import STORAGE_KEY_REGEX, LocalFilesystemBlobStore
from kanban.content.html_to_gfm import is_safe_url, nh3_clean_html
from kanban.exporter.portable_bundle import PortableWorkspaceExporter
from kanban.importer.plane_client import PlaneClient
from kanban.importer.plane_importer import PlaneImporter
from kanban.jobs.scheduled_backup import (
    resolve_backup_dir,
    resolve_schedule_path,
    run_scheduled_backup_pass,
)
from kanban.ops.backup_crypto import BackupIntegrityError, RawKeySource, _compute_chunk_aad
from kanban.ops.backup_service import (
    create_backup,
    resolve_pg_dump_bin,
    restore_backup,
    verify_backup,
)
from kanban.ops.compose_export import _get_compose_template as get_ops_compose_template
from kanban.ops.storage_audit import (
    audit_storage_persistence,
    run_startup_storage_audit,
)
from kanban.repos.mirror import resolve_mirror_base_dir
from kanban.security.envelope import _build_bound_dek_aad, _build_dek_aad, _build_secret_aad
from kanban.security.keys import derive_subkey, load_key_material
from kanban.services.entity_icons import build_entity_icon_url
from kanban.settings import Settings
from kanban.standalone.compose_export import (
    _get_compose_template as get_standalone_compose_template,
)
from kanban.standalone.export_service import generate_compose_export
from kanban.storage_contracts import (
    ALL_CONTRACT_IDS,
    ATTACHMENT_DIR_ENV_VARS,
    AUTH_PEPPER_HKDF_PURPOSES,
    BACKUPS_DIR_ENV_VARS,
    CANONICAL_ATTACHMENTS_DIR,
    CANONICAL_BACKUPS_DIR,
    CANONICAL_DATA_DIR,
    CANONICAL_GIT_MIRRORS_DIR,
    CANONICAL_IMPORTS_DIR,
    CANONICAL_KEYRING_PATH,
    CANONICAL_RUN_DIR,
    CANONICAL_RUNNER_STATE_DIR,
    CRYPTO_DERIVATION_CONTRACTS,
    DATA_DIR_ENV_VARS,
    GIT_MIRRORS_DIR_ENV_VARS,
    IMPORTS_DIR_ENV_VARS,
    KEYRING_FILE_ENV_VARS,
    LEMMA_RECEIPT_HKDF_PURPOSE,
    MASTER_KEK_HKDF_PURPOSES,
    PERSISTED_URI_CONTRACTS,
    RUN_DIR_ENV_VARS,
    RUNNER_STATE_DIR_ENV_VARS,
    SESSION_HMAC_HKDF_PURPOSES,
    STANDALONE_KBKP_HKDF_INFO,
    STORAGE_CONTRACTS,
    resolve_attachments_dir,
    resolve_backups_dir,
    resolve_data_dir,
    resolve_git_mirrors_dir,
    resolve_imports_dir,
    resolve_keyring_path,
    resolve_run_dir,
    resolve_runner_state_dir,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    import httpx

    from kanban.tests.api.conftest import ApiEnv, SeededUser

REPO_ROOT = Path(__file__).resolve().parents[3]
PLANE_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "plane_export_kanba"
_MIN_EXPECTED_TEST_FILES = 2

_ALL_STORAGE_ENV_KEYS: tuple[str, ...] = (
    "KB_DEPLOYMENT_MODE",
    "KANBAN_DEPLOYMENT_MODE",
    *DATA_DIR_ENV_VARS,
    *ATTACHMENT_DIR_ENV_VARS,
    *GIT_MIRRORS_DIR_ENV_VARS,
    *BACKUPS_DIR_ENV_VARS,
    *IMPORTS_DIR_ENV_VARS,
    *KEYRING_FILE_ENV_VARS,
    *RUN_DIR_ENV_VARS,
    *RUNNER_STATE_DIR_ENV_VARS,
)

_FROZEN_KAT_HEX: dict[str, str] = {
    "kek_svc": "32bffcda18b930c291bbf7b083c8bfaf56a4fb8427f9ac9b58c980add76b135f",
    "kek_mcp": "fce967e1fb13070f2bd6c892618e65d46f11369996872c98d270c91471e5ef4c",
    "kek_oidc": "d28554e7100439e97e5830ac3233a8a698ce3ba28ccb07cdbe324ddeb833e371",
    "kek_jwt": "91731c4f8472e7c15c6e8000746623a452e13f73f5652fc56e2fb81266e291c2",
    "kek_ca": "a18bae177b90fb8a732993ce68bfab76c46708999f051987658727e6f74beec9",
    "kek_skills_ed25519": "0a72ce6c9703e2a8df39b6d44df0ffbe3d110ca8c15ba72010d6884efbbd6825",
    "kek_lemma_receipt": "16a25a04ad8cc8951732b2fb1b4ae3720ac3370969f997eaebbd823292935f53",
    "kbkp": "4e1f84ca2f53d43a481bfb0d7f413610b7bff09ff64c224381fa9b78e0999de2",
    "pep_setup": "10962ad2b2f72f3fa9e1452d08801331e2bcfeec377444746735135bec675ce9",
    "pep_mfa": "320d6510cff3af0609192f4c479a166f30078db61eff1a94d76a08c2987f53cc",
    "pep_cf": "e1e1169bb4ce3a1727a75c6f45783e527344976a6610e0a168e16be560498e68",
    "hmac_cookie": "1c9921cf01d1efb1edb307d359f0048854ccc6c03415bfaed72928a2be664343",
    "hmac_csrf": "81294a1fce0a9a58a2b145348c413d3670174a9e741e112a621487a8465cb21f",
    "hmac_rl": "ef86ae75c1b852283c715b3da5bed2d486b00cface7495c5529ea8e262e8f77e",
    "hmac_mp": "e4d80b434e4a9b19f87499c0bbf0b37b95a5ebd89efe1f6818ecb67849b5cac4",
    "hmac_oauth": "65e8cffe2d265db8f41b6d454c8949b3f64770bff1af43d5724b2c7b323e95ff",
    "hmac_att": "f6409be44fef8d0d9397414f670f9dbdc14366b5bf7e744ce0d314b1deb8b6bb",
    "hmac_mcp_sess": "0abccaaadf859e3a0a2173aed73ee6c32fc3ee3d94d6d7e91191fe5a7fd0dbe5",
    "aad_secret": (
        "6b616e62616e2f636172642d7365637265742f76317c0196ed421111700080000000000000017c4f494443"
    ),
    "aad_dek": (
        "6b616e62616e2f636172642d64656b2f76317c0196ed421111700080000000000000017c6b656b2d7631"
    ),
    "aad_bound": "6b616e62616e2f626f756e645f64656b2f76317c6b656b2d76317c746573742d616164",
    "aad_ai": (
        "30313936656434322d313131312d373030302d383030302d3030303030303030303030317c"
        "30313936656434322d323232322d373030302d383030302d3030303030303030303030327c6f70656e6169"
    ),
    "aad_chunk0": "4b4242414b313a000000000000000000",
    "aad_chunk1": "4b4242414b313a000000000000000101",
}

_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def _clear_storage_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in _ALL_STORAGE_ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _ensure_pg_client_bins(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Provide Docker-backed pg_dump/pg_restore shims when host lacks postgresql-client-16."""
    if Path(resolve_pg_dump_bin()).is_file():
        return
    import subprocess  # noqa: PLC0415

    cid_out = subprocess.run(
        ["docker", "ps", "--filter", "ancestor=pgvector/pgvector:pg16", "--format", "{{.Names}}"],
        capture_output=True,
        text=True,
        check=True,
    )
    candidates = [line.strip() for line in cid_out.stdout.splitlines() if line.strip()]
    if not candidates:
        cid_out2 = subprocess.run(
            [
                "docker",
                "ps",
                "--filter",
                "label=com.docker.compose.service=pg-test",
                "--format",
                "{{.Names}}",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        candidates = [line.strip() for line in cid_out2.stdout.splitlines() if line.strip()]
    assert candidates, "No running pgvector/pg16 test container found for pg_dump/pg_restore"
    container_name = candidates[0]

    bin_dir = tmp_path / "pg_bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    dump_shim = bin_dir / "pg_dump"
    dump_shim.write_text(
        "#!/usr/bin/env python3\n"
        "import subprocess, sys\n"
        "args, out_file = [], None\n"
        "it = iter(sys.argv[1:])\n"
        "for a in it:\n"
        "    if a == '-f': out_file = next(it)\n"
        "    elif a == '-h': next(it); args.extend(['-h', '/var/run/postgresql'])\n"
        "    else: args.append(a)\n"
        f"cmd = ['docker', 'exec', {container_name!r}, 'pg_dump', *args]\n"
        "p = subprocess.run(cmd, capture_output=True)\n"
        "if p.returncode != 0: sys.stderr.buffer.write(p.stderr); sys.exit(p.returncode)\n"
        "open(out_file, 'wb').write(p.stdout)\n",
        encoding="utf-8",
    )
    dump_shim.chmod(0o755)

    restore_shim = bin_dir / "pg_restore"
    restore_shim.write_text(
        "#!/usr/bin/env python3\n"
        "import subprocess, sys\n"
        "raw = sys.argv[1:]\n"
        "dump_path = raw[-1]\n"
        "args = []\n"
        "it = iter(raw[:-1])\n"
        "for a in it:\n"
        "    if a == '-h': next(it); args.extend(['-h', '/var/run/postgresql'])\n"
        "    else: args.append(a)\n"
        f"cmd = ['docker', 'exec', '-i', {container_name!r}, 'pg_restore', *args]\n"
        "with open(dump_path, 'rb') as f:\n"
        "    p = subprocess.run(cmd, stdin=f, capture_output=True)\n"
        "if p.returncode != 0: sys.stderr.buffer.write(p.stderr); sys.exit(p.returncode)\n",
        encoding="utf-8",
    )
    restore_shim.chmod(0o755)
    monkeypatch.setenv("KB_PG_DUMP_BIN", str(dump_shim))
    monkeypatch.setenv("KB_PG_RESTORE_BIN", str(restore_shim))


def test_contract_registries_complete_and_zero_tmp_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """STOR-01..08, URI-01..04, CRYP-01..04 exist and have zero /tmp defaults."""
    _clear_storage_env(monkeypatch)

    expected_stor = {f"STOR-0{i}" for i in range(1, 9)}
    expected_uri = {f"URI-0{i}" for i in range(1, 5)}
    expected_cryp = {f"CRYP-0{i}" for i in range(1, 5)}

    assert set(STORAGE_CONTRACTS) == expected_stor
    assert set(PERSISTED_URI_CONTRACTS) == expected_uri
    assert set(CRYPTO_DERIVATION_CONTRACTS) == expected_cryp
    assert expected_stor | expected_uri | expected_cryp == ALL_CONTRACT_IDS

    for cid, contract in STORAGE_CONTRACTS.items():
        path_str = str(contract.canonical_path)
        assert not path_str.startswith("/tmp"), f"{cid} has forbidden /tmp default: {path_str}"

    settings = Settings()
    assert settings.data_dir == CANONICAL_DATA_DIR
    assert settings.attachments_dir == CANONICAL_ATTACHMENTS_DIR
    assert settings.git_mirrors_dir == CANONICAL_GIT_MIRRORS_DIR
    assert settings.backups_dir == CANONICAL_BACKUPS_DIR
    assert settings.imports_dir == CANONICAL_IMPORTS_DIR
    assert settings.keyring_path == CANONICAL_KEYRING_PATH
    assert settings.run_dir == CANONICAL_RUN_DIR
    assert settings.runner_state_dir == CANONICAL_RUNNER_STATE_DIR

    for resolved in (
        resolve_data_dir(),
        resolve_attachments_dir(),
        resolve_git_mirrors_dir(),
        resolve_backups_dir(),
        resolve_imports_dir(),
        resolve_keyring_path(),
        resolve_run_dir(),
        resolve_runner_state_dir(),
    ):
        assert not str(resolved).startswith("/tmp")


def test_kb_data_dir_derivation_and_legacy_alias_precedence(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """KB_DATA_DIR derives stateful subdirs while specific aliases take precedence."""
    _clear_storage_env(monkeypatch)
    custom_root = tmp_path / "srv_kanban_data"
    monkeypatch.setenv("KB_DATA_DIR", str(custom_root))

    settings = Settings()
    assert settings.data_dir == custom_root
    assert settings.attachments_dir == custom_root / "attachments"
    assert settings.git_mirrors_dir == custom_root / "git-mirrors"
    assert settings.backups_dir == custom_root / "backups"
    assert settings.imports_dir == custom_root / "imports"
    assert settings.keyring_path == custom_root / "secrets" / "keyring.json"

    assert resolve_data_dir() == custom_root
    assert resolve_attachments_dir() == custom_root / "attachments"
    assert resolve_git_mirrors_dir() == custom_root / "git-mirrors"
    assert resolve_backups_dir() == custom_root / "backups"
    assert resolve_imports_dir() == custom_root / "imports"
    assert resolve_keyring_path() == custom_root / "secrets" / "keyring.json"
    assert resolve_backup_dir() == custom_root / "backups"
    assert resolve_schedule_path() == custom_root / "backup_schedule.json"

    # Singular, plural, and KB_ attachment aliases all override KB_DATA_DIR/attachments
    for alias in ("KANBAN_ATTACHMENT_DIR", "KANBAN_ATTACHMENTS_DIR", "KB_ATTACHMENT_DIR"):
        _clear_storage_env(monkeypatch)
        monkeypatch.setenv("KB_DATA_DIR", str(custom_root))
        override_att = tmp_path / f"att_{alias.lower()}"
        monkeypatch.setenv(alias, str(override_att))

        alias_settings = Settings()
        assert alias_settings.attachments_dir == override_att
        assert resolve_attachments_dir() == override_att
        env_child = build_child_env(db_url="postgresql+asyncpg://app@/kanban")
        assert env_child["KANBAN_ATTACHMENT_DIR"] == str(override_att)
        assert alias in _PASSTHROUGH_ENV_VARS

    # Git mirror aliases
    for mirror_alias in ("KANBAN_REPO_MIRROR_DIR", "KANBAN_GIT_MIRRORS_DIR", "KB_GIT_MIRRORS_DIR"):
        _clear_storage_env(monkeypatch)
        monkeypatch.setenv("KB_DATA_DIR", str(custom_root))
        override_mirror = tmp_path / f"mirrors_{mirror_alias.lower()}"
        monkeypatch.setenv(mirror_alias, str(override_mirror))
        assert Settings().git_mirrors_dir == override_mirror
        assert resolve_git_mirrors_dir() == override_mirror
        assert resolve_mirror_base_dir() == override_mirror

    # Backup, imports, keyring, run_dir, runner_state_dir aliases + explicit Settings/overrides
    _clear_storage_env(monkeypatch)
    monkeypatch.setenv("KB_BACKUP_DIR", str(tmp_path / "bk"))
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(tmp_path / "imp"))
    monkeypatch.setenv("KB_RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("KB_RUNNER_STATE_DIR", str(tmp_path / "runner"))
    assert resolve_backups_dir() == tmp_path / "bk"
    assert resolve_imports_dir() == tmp_path / "imp"
    assert resolve_run_dir() == tmp_path / "run"
    assert resolve_runner_state_dir() == tmp_path / "runner"

    explicit_settings = Settings(
        data_dir=tmp_path / "explicit_data",
        attachments_dir=tmp_path / "explicit_att",
        git_mirrors_dir=tmp_path / "explicit_git",
        backups_dir=tmp_path / "explicit_bk",
        imports_dir=tmp_path / "explicit_imp",
        keyring_path=tmp_path / "explicit_kr.json",
        run_dir=tmp_path / "explicit_run",
        runner_state_dir=tmp_path / "explicit_runner",
    )
    _clear_storage_env(monkeypatch)
    assert resolve_data_dir(settings=explicit_settings) == tmp_path / "explicit_data"
    assert resolve_attachments_dir(settings=explicit_settings) == tmp_path / "explicit_att"
    assert resolve_git_mirrors_dir(settings=explicit_settings) == tmp_path / "explicit_git"
    assert resolve_backups_dir(settings=explicit_settings) == tmp_path / "explicit_bk"
    assert resolve_imports_dir(settings=explicit_settings) == tmp_path / "explicit_imp"
    assert resolve_keyring_path(settings=explicit_settings) == tmp_path / "explicit_kr.json"
    assert resolve_run_dir(settings=explicit_settings) == tmp_path / "explicit_run"
    assert resolve_runner_state_dir(settings=explicit_settings) == tmp_path / "explicit_runner"

    assert resolve_data_dir(tmp_path / "ov_d") == tmp_path / "ov_d"
    assert resolve_attachments_dir(tmp_path / "ov_a") == tmp_path / "ov_a"
    assert resolve_git_mirrors_dir(tmp_path / "ov_g") == tmp_path / "ov_g"
    assert resolve_backups_dir(tmp_path / "ov_b") == tmp_path / "ov_b"
    assert resolve_imports_dir(tmp_path / "ov_i") == tmp_path / "ov_i"
    assert resolve_keyring_path(tmp_path / "ov_k") == tmp_path / "ov_k"
    assert resolve_run_dir(tmp_path / "ov_r") == tmp_path / "ov_r"
    assert resolve_runner_state_dir(tmp_path / "ov_rn") == tmp_path / "ov_rn"

    # Keyring alias parity in load_key_material (KANBAN_KEYRING_FILE vs KB_KEYRING_PATH)
    keyring_file = tmp_path / "secrets" / "keyring.json"
    keyring_file.parent.mkdir(parents=True, exist_ok=True)
    keyring_file.parent.chmod(0o700)
    b64_key = base64.urlsafe_b64encode(b"\x11" * 32).decode("ascii").rstrip("=")
    keyring_file.write_text(
        json.dumps(
            {
                "MASTER_KEK": b64_key,
                "KB_AUTH_PEPPER": b64_key,
                "SESSION_HMAC_KEY": b64_key,
            }
        ),
        encoding="utf-8",
    )
    keyring_file.chmod(0o600)

    for kr_alias in KEYRING_FILE_ENV_VARS:
        _clear_storage_env(monkeypatch)
        monkeypatch.setenv(kr_alias, str(keyring_file))
        assert resolve_keyring_path() == keyring_file
        km = load_key_material()
        assert km.master_kek == b"\x11" * 32

    # ensure_attachments_dir respects plural KANBAN_ATTACHMENTS_DIR
    _clear_storage_env(monkeypatch)
    plural_att = tmp_path / "plural_entrypoint_att"
    monkeypatch.setenv("KANBAN_ATTACHMENTS_DIR", str(plural_att))
    ensured = ensure_attachments_dir(tmp_path / "unused_data")
    assert ensured == plural_att
    assert ensured.is_dir()


def _assert_agent_runtime_parity(
    label: str,
    agent_svc: dict[str, Any],
    raw_yaml: str,
) -> None:
    agent_vols = set(agent_svc.get("volumes") or [])
    if label in {"docker-compose.yml", "deploy/compose/docker-compose.yml"}:
        assert "git_mirrors_data:/var/lib/kanban/data/git-mirrors:ro" in agent_vols, (
            f"{label} agent-runtime must mount shared git_mirrors_data read-only (:ro)"
        )
    else:
        assert "git_mirrors_data:/var/lib/kanban/data/git-mirrors" in agent_vols, (
            f"{label} agent-runtime missing shared git_mirrors_data mount"
        )
    assert any(
        t == "/run/kanban" or t.startswith("/run/kanban:") for t in (agent_svc.get("tmpfs") or [])
    )
    assert set(agent_svc.get("networks") or []) == {"app_net", "egress_llm_net"}, (
        f"{label} agent-runtime networks drifted from app_net+egress_llm_net"
    )
    assert "data_net" not in set(agent_svc.get("networks") or [])
    assert agent_svc.get("command") == ["kanban-agent", "run-gate-worker"], (
        f"{label} agent-runtime must run kanban-agent run-gate-worker"
    )
    assert "agent_placeholder" not in raw_yaml, (
        f"{label} still references non-existent kanban.agent_placeholder"
    )
    agent_env = agent_svc.get("environment") or {}
    assert "KANBAN_API_BASE_URL" in agent_env, f"{label} agent-runtime missing API base URL"
    assert agent_env.get("KANBAN_REPO_MIRROR_DIR") == "/var/lib/kanban/data/git-mirrors"
    assert not agent_svc.get("env_file"), (
        f"{label} agent-runtime must not mount .env.production via env_file "
        "(leaks DB/Valkey/pepper/session secrets to internet-egressing container)"
    )
    if label in {
        "docker-compose.yml",
        "deploy/compose/docker-compose.yml",
        "kanban/ops/compose_export.py",
        "kanban/standalone/compose_export.py",
        "kanban/standalone/export_service.py",
    }:
        assert "KANBAN_SERVICE_KEY_FILE" in agent_env, (
            f"{label} agent-runtime missing scoped KANBAN_SERVICE_KEY_FILE"
        )
        assert "master_kek" not in set(agent_svc.get("secrets") or []), (
            f"{label} agent-runtime must not mount root master_kek"
        )
        for root_kek_var in (
            "KB_MASTER_KEK_B64",
            "KANBAN_MASTER_KEK",
            "KANBAN_MASTER_KEK_FILE",
        ):
            assert root_kek_var not in agent_env, (
                f"{label} agent-runtime must not receive root {root_kek_var}"
            )
    else:
        assert any(
            k in agent_env
            for k in ("KB_MASTER_KEK_B64", "KANBAN_MASTER_KEK", "KANBAN_MASTER_KEK_FILE")
        ), f"{label} agent-runtime missing least-privilege MASTER_KEK binding"
    for forbidden_secret in (
        "POSTGRES_PASSWORD",
        "KANBAN_APP_PASSWORD",
        "KANBAN_MIGRATOR_PASSWORD",
        "VALKEY_PASSWORD",
        "KB_AUTH_PEPPER_B64",
        "KB_SESSION_HMAC_KEY_B64",
    ):
        assert forbidden_secret not in agent_env, (
            f"{label} agent-runtime must not receive {forbidden_secret}"
        )
    assert "postgres_password" not in set(agent_svc.get("secrets") or [])


def _assert_mcp_and_sandbox_wiring(
    label: str,
    services: dict[str, Any],
    api_svc: dict[str, Any],
    sandbox_svc: dict[str, Any],
) -> None:
    """KAN-868: stateless MCP gateway, remote sandbox TCP wiring, and key scoping."""
    mcp_svc = services["mcp-server"]
    assert set(mcp_svc.get("networks") or []) == {"app_net"}, (
        f"{label} mcp-server must stay strictly on app_net"
    )
    mcp_env = mcp_svc.get("environment") or {}
    assert mcp_env.get("KB_MCP_MODE") == "internal_hmac"
    assert str(mcp_env.get("KB_MCP_KANBAN_API_BASE_URL", "")).startswith("http://kanban")
    assert mcp_env.get("KANBAN_SERVICE_KEY_FILE") == "/run/secrets/mcp_gateway_key"
    assert "mcp_gateway_key" in set(mcp_svc.get("secrets") or [])
    assert "master_kek" not in set(mcp_svc.get("secrets") or []), (
        f"{label} mcp-server must not mount root master_kek"
    )
    for root_kek_var in ("KB_MASTER_KEK_B64", "KANBAN_MASTER_KEK", "KANBAN_MASTER_KEK_FILE"):
        assert root_kek_var not in mcp_env, f"{label} mcp-server must not receive {root_kek_var}"
    assert not mcp_svc.get("env_file"), f"{label} mcp-server must not mount env_file secrets"

    api_env = api_svc.get("environment") or {}
    sandbox_env = sandbox_svc.get("environment") or {}
    sandbox_host = "sandbox" if "sandbox" in services else "script-sandbox"
    assert api_env.get("KANBAN_SANDBOX_ADDR") == f"{sandbox_host}:8765", (
        f"{label} API must reach the sandbox over tcp on sandbox_net"
    )
    assert sandbox_env.get("KANBAN_SANDBOX_TCP_ADDR") == "0.0.0.0:8765"
    assert not sandbox_svc.get("ports"), f"{label} sandbox must never publish ports"


def test_compose_exporter_dockerfile_and_cutover_runbook_parity() -> None:
    """All Compose files/exporters mount persistent volumes, share git-mirrors, and preserve KEK."""
    compose_sources: dict[str, tuple[str, str]] = {
        "docker-compose.yml": (
            (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8"),
            "kanban-api",
        ),
        "deploy/compose/docker-compose.yml": (
            (REPO_ROOT / "deploy" / "compose" / "docker-compose.yml").read_text(encoding="utf-8"),
            "kanban-api",
        ),
        "kanban/ops/compose_export.py": (get_ops_compose_template(), "kanban-api"),
        "kanban/standalone/compose_export.py": (get_standalone_compose_template(), "kanban-api"),
        "kanban/standalone/export_service.py": (
            generate_compose_export().compose_yaml,
            "kanban",
        ),
    }

    expected_api_mounts = {
        "attachments_data:/var/lib/kanban/data/attachments",
        "git_mirrors_data:/var/lib/kanban/data/git-mirrors",
        "backups_data:/var/lib/kanban/data/backups",
        "imports_data:/var/lib/kanban/data/imports",
    }

    for label, (raw_yaml, api_service_name) in compose_sources.items():
        parsed = yaml.safe_load(raw_yaml)
        volumes = parsed.get("volumes") or {}
        for vol_name in ("attachments_data", "git_mirrors_data", "backups_data", "imports_data"):
            assert vol_name in volumes, f"{label} missing top-level named volume {vol_name}"

        services = parsed["services"]
        api_svc = services[api_service_name]
        api_vols = set(api_svc.get("volumes") or [])
        assert expected_api_mounts.issubset(api_vols), f"{label} {api_service_name} missing mounts"

        api_tmpfs = set(api_svc.get("tmpfs") or [])
        assert any(t == "/run/kanban" or t.startswith("/run/kanban:") for t in api_tmpfs), (
            f"{label} {api_service_name} missing /run/kanban tmpfs"
        )

        _assert_agent_runtime_parity(label, services["agent-runtime"], raw_yaml)

        # Hardened sandbox worker contract (UID 10001:10001, isolated tmpfs, sandbox_net only)
        sandbox_name = "script-sandbox" if "script-sandbox" in services else "sandbox"
        sandbox_svc = services[sandbox_name]
        assert sandbox_svc.get("user") == "10001:10001", (
            f"{label} {sandbox_name} must specify explicit user 10001:10001"
        )
        assert set(sandbox_svc.get("networks") or []) == {"sandbox_net"}, (
            f"{label} {sandbox_name} must stay strictly on sandbox_net"
        )
        sandbox_tmpfs = set(sandbox_svc.get("tmpfs") or [])
        assert any(
            t.startswith("/run/kanban/sandbox:uid=10001,gid=10001,mode=0700") for t in sandbox_tmpfs
        ), f"{label} {sandbox_name} missing isolated sandbox tmpfs"
        assert not any(t == "/run/kanban" or t.startswith("/run/kanban:") for t in sandbox_tmpfs), (
            f"{label} {sandbox_name} must never share root /run/kanban STOR-07 wholesale"
        )
        if api_service_name == "kanban-api":
            assert set(api_svc.get("networks") or []) == {"app_net", "data_net", "sandbox_net"}
        else:
            assert "sandbox_net" in set(api_svc.get("networks") or [])
        _assert_mcp_and_sandbox_wiring(label, services, api_svc, sandbox_svc)

        # Zero /tmp stateful env paths
        for svc_name, svc_cfg in services.items():
            env_map = svc_cfg.get("environment") or {}
            if isinstance(env_map, dict):
                for k, v in env_map.items():
                    assert not str(v).startswith("/tmp"), (
                        f"{label} {svc_name} sets {k} to /tmp: {v}"
                    )

    # Cutover runbook MUST carry over MASTER_KEK & AUTH_PEPPER, never minting random ones
    export_payload = generate_compose_export()
    runbook = export_payload.migration_steps_markdown
    assert "MASTER_KEK" in runbook
    assert "KB_AUTH_PEPPER" in runbook
    assert "Do **NOT** mint new `MASTER_KEK` or `AUTH_PEPPER`" in runbook
    assert "print('MASTER_KEK=' + \\\nbase64.urlsafe_b64encode(secrets.token_bytes" not in runbook
    assert "print('AUTH_PEPPER=' + \\\nbase64.urlsafe_b64encode(secrets.token_bytes" not in runbook

    # Dockerfile stage checks (UID 65532 dirs + agent-runner KB_RUNNER_STATE_DIR & VOLUME)
    dockerfile_text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    for required_snippet in (
        "/var/lib/kanban/data/attachments",
        "/var/lib/kanban/data/git-mirrors",
        "/var/lib/kanban/data/backups",
        "/var/lib/kanban/data/imports",
        "/var/lib/kanban/data/secrets",
        "KB_RUNNER_STATE_DIR=/var/lib/kanban-runner",
        "VOLUME /var/lib/kanban-runner",
    ):
        assert required_snippet in dockerfile_text, f"Dockerfile missing {required_snippet}"

    # entrypoint.py uses os.execve(..., child_env), never os.execv
    entrypoint_src = (REPO_ROOT / "deploy" / "standalone" / "entrypoint.py").read_text(
        encoding="utf-8"
    )
    assert "os.execve(cmd[0], cmd, child_env)" in entrypoint_src
    assert "os.execv(" not in entrypoint_src


def test_cascading_contract_annotations_and_docs_invariants() -> None:
    """Every contract ID is annotated in source files and documented in manifests."""
    marker_re = re.compile(r"CASCADING CONTRACT \[([^\]]+)\]:")
    scan_paths = [
        REPO_ROOT / "Dockerfile",
        REPO_ROOT / "docker-compose.yml",
        REPO_ROOT / "deploy",
        REPO_ROOT / "kanban",
        REPO_ROOT / "database" / "models",
        REPO_ROOT / "agent" / "remote_runner",
    ]

    discovered_ids: set[str] = set()
    for target in scan_paths:
        files = [target] if target.is_file() else list(target.rglob("*"))
        for fpath in files:
            is_ignored = (
                not fpath.is_file()
                or "node_modules" in fpath.parts
                or "/tests/" in fpath.as_posix()
            )
            if is_ignored:
                continue
            allowed_ext = {".py", ".ts", ".tsx", ".yml", ".yaml", ""}
            if fpath.suffix not in allowed_ext and fpath.name != "Dockerfile":
                continue
            text_content = fpath.read_text(encoding="utf-8", errors="ignore")
            for match in marker_re.finditer(text_content):
                raw_group = match.group(1)
                if ".." in raw_group:
                    prefix_match = re.match(
                        r"([A-Z]+)-0?(\d+)\.\.[A-Z]+-0?(\d+)",
                        raw_group.strip(),
                    )
                    if prefix_match:
                        pfx, start_n, end_n = (
                            prefix_match.group(1),
                            int(prefix_match.group(2)),
                            int(prefix_match.group(3)),
                        )
                        for idx in range(start_n, end_n + 1):
                            discovered_ids.add(f"{pfx}-{idx:02d}")
                else:
                    for token in raw_group.split(","):
                        clean = token.strip()
                        if clean in ALL_CONTRACT_IDS:
                            discovered_ids.add(clean)

    assert ALL_CONTRACT_IDS.issubset(discovered_ids), (
        f"Missing # CASCADING CONTRACT markers for: {sorted(ALL_CONTRACT_IDS - discovered_ids)}"
    )

    root_agents = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "7. **Cascading Storage, Persisted URI & Key-Derivation Contracts" in root_agents

    for mod_manifest in (
        REPO_ROOT / "kanban" / "AGENTS.md",
        REPO_ROOT / "database" / "AGENTS.md",
        REPO_ROOT / "agent" / "AGENTS.md",
        REPO_ROOT / "mcp" / "AGENTS.md",
    ):
        m_text = mod_manifest.read_text(encoding="utf-8")
        assert any(cid in m_text for cid in ("STOR-", "URI-", "CRYP-")), (
            f"{mod_manifest} missing cascading contract documentation"
        )

    promo_doc = (REPO_ROOT / "docs" / "PROMOTION_AND_BACKUP.md").read_text(encoding="utf-8")
    assert "## 6. Cascading Storage, Persisted URI, and Key-Derivation Contracts" in promo_doc
    assert "--attachments-dir /var/lib/kanban/data/attachments" in promo_doc


def test_frozen_hkdf_and_aes_gcm_aad_kat_vectors() -> None:
    """Verify byte-exact HKDF subkey and AES-GCM AAD Known-Answer Test vectors."""
    root_kek = bytes(range(32))
    root_pepper = bytes(range(32, 64))
    root_hmac = bytes(range(64, 96))
    u1 = uuid.UUID("0196ed42-1111-7000-8000-000000000001")
    u2 = uuid.UUID("0196ed42-2222-7000-8000-000000000002")

    assert len(MASTER_KEK_HKDF_PURPOSES) == 7
    assert len(AUTH_PEPPER_HKDF_PURPOSES) == 3
    assert len(SESSION_HMAC_HKDF_PURPOSES) == 7
    assert STANDALONE_KBKP_HKDF_INFO == b"kanban-standalone-backup-v1"

    actual = {
        "kek_svc": derive_subkey(root_kek, "internal-service-v2/mcp-gateway").hex(),
        "kek_mcp": derive_subkey(root_kek, "mcp-internal-v1").hex(),
        "kek_oidc": derive_subkey(root_kek, "oidc/code-verifier").hex(),
        "kek_jwt": derive_subkey(root_kek, "oauth-jwt-signing-v1").hex(),
        "kek_ca": derive_subkey(root_kek, f"runner-ca/{u1}").hex(),
        "kek_skills_ed25519": derive_subkey(root_kek, "llms-skills-ed25519-v1").hex(),
        "kek_lemma_receipt": derive_subkey(root_kek, LEMMA_RECEIPT_HKDF_PURPOSE).hex(),
        "kbkp": HKDF(
            algorithm=hashes.SHA256(),
            length=32,
            salt=b"\xaa" * 16,
            info=STANDALONE_KBKP_HKDF_INFO,
        )
        .derive(root_kek)
        .hex(),
        "pep_setup": derive_subkey(root_pepper, "setup/claim-token").hex(),
        "pep_mfa": derive_subkey(root_pepper, "mfa/recovery").hex(),
        "pep_cf": derive_subkey(root_pepper, "custom-field-approval/v1").hex(),
        "hmac_cookie": derive_subkey(root_hmac, "session/cookie").hex(),
        "hmac_csrf": derive_subkey(root_hmac, "session/csrf").hex(),
        "hmac_rl": derive_subkey(root_hmac, "ratelimit/key").hex(),
        "hmac_mp": derive_subkey(root_hmac, "media-proxy/url").hex(),
        "hmac_oauth": derive_subkey(root_hmac, "oauth/consent-csrf").hex(),
        "hmac_att": derive_subkey(root_hmac, "attachment/signed-url").hex(),
        "hmac_mcp_sess": derive_subkey(root_hmac, "mcp/session-v1").hex(),
        "aad_secret": _build_secret_aad(u1, "OIDC").hex(),
        "aad_dek": _build_dek_aad(u1, "kek-v1").hex(),
        "aad_bound": _build_bound_dek_aad(b"test-aad", "kek-v1").hex(),
        "aad_ai": build_ai_provider_aad(u1, u2, "openai").hex(),
        "aad_chunk0": _compute_chunk_aad(0, is_final=False).hex(),
        "aad_chunk1": _compute_chunk_aad(1, is_final=True).hex(),
    }
    assert actual == _FROZEN_KAT_HEX


def test_persisted_uri_contracts_and_paste_normalization() -> None:
    """URI-01..03 patterns and paste normalization preserve canonical + historical forms."""
    sample_digest = "a1b2" + "c" * 60
    valid_key = f"sha256/a1/b2/{sample_digest}"
    assert STORAGE_KEY_REGEX.pattern == PERSISTED_URI_CONTRACTS["URI-01"].canonical_pattern
    assert STORAGE_KEY_REGEX.match(valid_key)

    att_uuid = "0196ed42-1111-7000-8000-000000000001"
    uri_forms = (
        f"attachment://att_{att_uuid}",
        f"attachment://{att_uuid}",
        f"/api/v1/attachments/{att_uuid}",
    )
    for uri in uri_forms:
        assert is_safe_url(uri), f"Sanitizer rejected historical attachment URI: {uri}"
        cleaned = nh3_clean_html(f'<img src="{uri}" alt="asset">')
        assert uri in cleaned

    assert not is_safe_url("javascript:alert(1)")

    paste_ts = (
        REPO_ROOT / "kanban" / "web" / "src" / "editor" / "clipboard" / "autoConvertPaste.ts"
    ).read_text(encoding="utf-8")
    assert "`attachment://att_${cleanResultId}`" in paste_ts
    assert "`attachment://${result.id}`" not in paste_ts

    icon_url = build_entity_icon_url("projects", uuid.UUID(att_uuid), "image", b"\xab" * 32)
    assert icon_url == f"/api/v1/projects/{att_uuid}/icon?v={'ab' * 6}"


def test_storage_audit_detector_persistent_vs_ephemeral(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """storage_audit fires on /tmp, tmpfs, overlay, and anon volumes; stays silent on ext4."""
    _clear_storage_env(monkeypatch)

    # 1. Default pytest suppression when force=False and mounts_text=None
    assert audit_storage_persistence() == []

    # 2. Multi-container persistent mounts -> 0 warnings
    persistent_compose_mounts = (
        "overlay / overlay ro,relatime 0 0\n"
        "tmpfs /tmp tmpfs rw,nosuid,nodev 0 0\n"
        "tmpfs /run/kanban tmpfs rw,nosuid,nodev 0 0\n"
        "/dev/sda1 /var/lib/kanban/data/attachments ext4 rw,relatime 0 0\n"
        "/dev/sda1 /var/lib/kanban/data/git-mirrors ext4 rw,relatime 0 0\n"
        "/dev/sda1 /var/lib/kanban/data/backups ext4 rw,relatime 0 0\n"
        "/dev/sda1 /var/lib/kanban/data/imports ext4 rw,relatime 0 0"
    )
    assert audit_storage_persistence(mounts_text=persistent_compose_mounts) == []
    with patch.object(Path, "exists", return_value=True):
        assert audit_storage_persistence(mounts_text=persistent_compose_mounts) == []
        from kanban.ops.storage_audit import _collect_targets_to_audit  # noqa: PLC0415

        host_ids = {
            cid
            for cid, _ in _collect_targets_to_audit(
                None,
                include_runner=False,
                check_host_fs=True,
            )
        }
        assert "STOR-06" in host_ids

    # 3. Standalone persistent volume -> 0 warnings
    standalone_settings = Settings(
        deployment_mode="standalone",
        public_base_url="http://localhost:8080",
    )
    standalone_mounts = (
        "overlay / overlay rw,relatime 0 0\n/dev/nvme0n1p1 /var/lib/kanban/data xfs rw,relatime 0 0"
    )
    assert (
        audit_storage_persistence(
            settings=standalone_settings,
            mounts_text=standalone_mounts,
        )
        == []
    )

    # 4. Unmounted multi-container overlay + /tmp attachment override + runner tmpfs -> warnings
    monkeypatch.setenv("KANBAN_ATTACHMENT_DIR", "/tmp/ephemeral-attachments")
    monkeypatch.setenv("KB_RUNNER_STATE_DIR", "/var/lib/kanban-runner")
    broken_mounts = (
        "# comment line\n"
        "malformed_line\n"
        "overlay / overlay rw,relatime 0 0\n"
        "tmpfs /tmp tmpfs rw,nosuid,nodev 0 0\n"
        "tmpfs /var/lib/kanban-runner tmpfs rw 0 0"
    )
    findings = audit_storage_persistence(mounts_text=broken_mounts, include_runner=True)
    by_id = {f.contract_id: f for f in findings}
    assert {"STOR-02", "STOR-03", "STOR-04", "STOR-05", "STOR-08"}.issubset(by_id)
    assert "ephemeral /tmp path" in by_id["STOR-02"].reason
    assert "overlay" in by_id["STOR-03"].reason
    assert "tmpfs" in by_id["STOR-08"].reason

    # 5. Anonymous Docker volume detection + startup logger
    _clear_storage_env(monkeypatch)
    anon_hash = "a" * 64
    anon_mounts = "/dev/sda1 /var/lib/kanban/data ext4 rw,relatime 0 0\n"
    anon_mountinfo = (
        f"100 50 8:1 /var/lib/docker/volumes/{anon_hash}/_data "
        f"/var/lib/kanban/data rw,relatime - ext4 /dev/sda1 rw\n"
    )
    app = FastAPI()
    app.state.settings = standalone_settings
    with caplog.at_level("WARNING"):
        warnings = run_startup_storage_audit(
            app,
            mounts_text=anon_mounts,
            mountinfo_text=anon_mountinfo,
            force=True,
        )
    assert any("EPHEMERAL_STORAGE_WARNING [STOR-01]" in w for w in warnings)
    assert any("anonymous Docker volume" in w for w in warnings)
    assert app.state.ephemeral_storage_warnings == warnings
    assert any("EPHEMERAL_STORAGE_WARNING [STOR-01]" in rec.message for rec in caplog.records)

    # Existing target path normalization branch
    real_sub = tmp_path / "existing_att"
    real_sub.mkdir()
    monkeypatch.setenv("KANBAN_ATTACHMENT_DIR", str(real_sub))
    monkeypatch.setenv("KB_ENABLE_STORAGE_AUDIT_IN_TESTS", "1")
    live_findings = audit_storage_persistence(mounts_text="tmpfs / tmpfs rw 0 0")
    assert any(f.contract_id == "STOR-02" for f in live_findings)


@pytest.mark.committed_db
async def test_system_status_surfaces_ephemeral_warnings_only_to_server_admin(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
    as_principal: Callable[[SeededUser], httpx.AsyncClient],
) -> None:
    """GET /api/v1/system/status exposes ephemeral_storage_warnings only to SERVER_ADMIN."""
    server_admin = await make_user("stor_srv_admin", workspace_role="SERVER_ADMIN")
    member = await make_user("stor_member", workspace_role="WORKSPACE_MEMBER")

    app = api_env.client._transport.app  # type: ignore[attr-defined]
    sample_warning = (
        "EPHEMERAL_STORAGE_WARNING [STOR-02] Attachments: "
        "path '/tmp/kanban-attachments' resolves to ephemeral /tmp path."
    )
    app.state.ephemeral_storage_warnings = [sample_warning]
    try:
        admin_resp = await as_principal(server_admin).get("/api/v1/system/status")
        assert admin_resp.status_code == 200
        assert admin_resp.json()["ephemeral_storage_warnings"] == [sample_warning]

        member_resp = await as_principal(member).get("/api/v1/system/status")
        assert member_resp.status_code == 200
        assert member_resp.json()["is_server_admin"] is False
        assert member_resp.json()["ephemeral_storage_warnings"] == []
    finally:
        app.state.ephemeral_storage_warnings = []


@pytest.mark.committed_db
async def test_plane_importer_and_portable_exporter_round_trip_blobs(
    api_env: ApiEnv,
    make_user: Callable[..., Any],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """PlaneImporter writes blobs to canonical dir and PortableWorkspaceExporter exports them."""
    _clear_storage_env(monkeypatch)
    canonical_att_dir = tmp_path / "canonical_data" / "attachments"
    monkeypatch.setenv("KANBAN_ATTACHMENT_DIR", str(canonical_att_dir))

    admin = await make_user("plane_cutover_admin", workspace_role="SERVER_ADMIN")
    caller = PrincipalContext(
        principal_id=admin.id,
        workspace_id=api_env.workspace_id,
        aal_level=2,
    )

    bundle = PlaneClient().load_bundle_from_dir(PLANE_FIXTURE_DIR)
    # Instantiate PlaneImporter WITHOUT blob_store_root (exact REST imports.py behavior)
    importer = PlaneImporter(session=api_env.seed, caller=caller)
    assert importer.blob_store_root == canonical_att_dir.resolve()
    assert not str(importer.blob_store_root).startswith("/tmp/kanban-attachments")

    report = await importer.run_import(bundle, dry_run=False)
    await api_env.seed.commit()
    assert report.to_create > 0

    stored_blobs = [p for p in canonical_att_dir.rglob("*") if p.is_file()]
    assert len(stored_blobs) >= 1

    # Export portable bundle with ONLY singular KANBAN_ATTACHMENT_DIR set
    exporter = PortableWorkspaceExporter(
        session=api_env.seed,
        workspace_id=api_env.workspace_id,
        caller=caller,
    )
    assert exporter.attachments_dir == canonical_att_dir.resolve()
    tar_gz_bytes = await exporter.export_bundle(scrub=False)

    with (
        gzip.GzipFile(fileobj=io.BytesIO(tar_gz_bytes), mode="rb") as gz,
        tarfile.TarFile(fileobj=gz, mode="r") as tar,
    ):
        manifest_member = tar.extractfile("manifest.json")
        assert manifest_member is not None
        manifest = json.loads(manifest_member.read().decode("utf-8"))
        att_entries = [m for m in tar.getmembers() if m.name.startswith("attachments/sha256/")]
        assert len(att_entries) >= 1
        for member in att_entries:
            extracted = tar.extractfile(member)
            assert extracted is not None
            payload = extracted.read()
            assert len(payload) > 0, f"Portable bundle wrote 0-byte attachment for {member.name}"
            actual_sha = hashlib.sha256(payload).hexdigest()
            assert manifest["files"][member.name] == actual_sha
            assert member.name.endswith(actual_sha)


async def test_scheduled_backup_and_entrypoint_round_trip_attachments_icons_and_keyring(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """scheduled_backup + restore_backup round-trip sha256 blobs, icons, and keyring secrets."""
    _clear_storage_env(monkeypatch)
    _ensure_pg_client_bins(monkeypatch, tmp_path)
    sock = os.environ.get("KB_TEST_PGHOST", "/tmp/kb-pgsock")
    src_db = f"kb_s584_src_{uuid.uuid4().hex[:8]}"
    dst_db = f"kb_s584_dst_{uuid.uuid4().hex[:8]}"
    admin_dsn = build_dsn("template1", host=sock)

    admin_engine = create_async_engine(admin_dsn, isolation_level="AUTOCOMMIT")
    try:
        async with admin_engine.connect() as conn:
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{src_db}";'))
            await conn.execute(text(f'CREATE DATABASE "{src_db}" TEMPLATE kanban_template;'))
            await conn.execute(text(f'DROP DATABASE IF EXISTS "{dst_db}";'))
            await conn.execute(text(f'CREATE DATABASE "{dst_db}";'))

        src_url = build_dsn(src_db, host=sock)
        dst_url = build_dsn(dst_db, host=sock)

        # Prepare source data_dir with content-addressed attachment blob, entity icon, and keyring
        src_data = tmp_path / "src_data"
        src_att_dir = src_data / "attachments"
        blob_store = LocalFilesystemBlobStore(src_att_dir)
        att_key, att_sha = blob_store.store(_TINY_PNG)
        icon_svg = (
            b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
            b'<rect width="16" height="16"/></svg>'
        )
        icon_dir = src_att_dir / "icons"
        icon_dir.mkdir(parents=True, exist_ok=True)
        icon_file = icon_dir / "workspace-icon.svg"
        icon_file.write_bytes(icon_svg)

        kek_bytes = b"\x22" * 32
        pepper_bytes = b"\x33" * 32
        hmac_bytes = b"\x44" * 32
        kek_b64 = base64.urlsafe_b64encode(kek_bytes).decode("ascii").rstrip("=")
        pepper_b64 = base64.urlsafe_b64encode(pepper_bytes).decode("ascii").rstrip("=")
        hmac_b64 = base64.urlsafe_b64encode(hmac_bytes).decode("ascii").rstrip("=")

        src_keyring = src_data / "secrets" / "keyring.json"
        src_keyring.parent.mkdir(parents=True, exist_ok=True)
        src_keyring.parent.chmod(0o700)
        src_keyring.write_text(
            json.dumps(
                {
                    "version": 1,
                    "created_at": "2026-12-01T00:00:00+00:00",
                    "MASTER_KEK": kek_b64,
                    "KB_AUTH_PEPPER": pepper_b64,
                    "SESSION_HMAC_KEY": hmac_b64,
                    "db_roles": {"kanban_app": hmac_b64, "kanban_migrator": hmac_b64},
                }
            ),
            encoding="utf-8",
        )
        src_keyring.chmod(0o600)

        monkeypatch.setenv("KB_DATA_DIR", str(src_data))
        monkeypatch.setenv("KB_MASTER_KEK_B64", kek_b64)
        monkeypatch.delenv("KB_AUTH_PEPPER_B64", raising=False)
        monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)

        summary = run_scheduled_backup_pass(
            db_url=src_url,
            backup_dir=src_data / "backups",
            config_path=src_data / "backup_schedule.json",
        )
        assert summary is not None
        assert summary.manifest.includes_keyring_secrets is True
        assert summary.manifest.attachments_count == _MIN_EXPECTED_TEST_FILES

        verified_manifest = verify_backup(summary.archive_path, RawKeySource(kek_bytes))
        assert verified_manifest.attachments_count == _MIN_EXPECTED_TEST_FILES

        # Restore into clean destination directory + clean destination DB
        dst_att_dir = tmp_path / "dst_data" / "attachments"
        dst_keyring = tmp_path / "dst_data" / "secrets" / "keyring.json"
        restore_rep = restore_backup(
            archive_path=summary.archive_path,
            target_db_url=dst_url,
            key_source=RawKeySource(kek_bytes),
            confirm_overwrite=True,
            target_keyring_path=dst_keyring,
            restore_attachments_dir=dst_att_dir,
        )
        assert restore_rep.secrets_restored is True
        assert restore_rep.attachments_restored == _MIN_EXPECTED_TEST_FILES

        restored_store = LocalFilesystemBlobStore(dst_att_dir)
        assert restored_store.exists(att_key)
        assert hashlib.sha256(restored_store.read(att_key)).digest() == att_sha
        assert (dst_att_dir / "icons" / "workspace-icon.svg").read_bytes() == icon_svg

        restored_kr = json.loads(dst_keyring.read_text(encoding="utf-8"))
        assert restored_kr["MASTER_KEK"] == kek_b64
        assert restored_kr["KB_AUTH_PEPPER"] == pepper_b64

        # Verify entrypoint execute_privileged_op forwards attachments_dir & keyring_path
        captured_create_kwargs: dict[str, Any] = {}

        def _spy_create_backup(**kwargs: Any) -> Any:  # noqa: ANN401
            captured_create_kwargs.update(kwargs)
            return summary

        with patch("deploy.standalone.entrypoint.create_backup", side_effect=_spy_create_backup):
            rc = execute_privileged_op(
                json.dumps(
                    {
                        "op": "scheduled_backup",
                        "backup_dir": str(src_data / "backups"),
                        "keyring_path": str(src_keyring),
                        "raw_key_b64": base64.b64encode(kek_bytes).decode("ascii"),
                        "run_dir": sock,
                    }
                )
            )
        assert rc == 0
        assert captured_create_kwargs["attachments_dir"] == src_att_dir
        assert captured_create_kwargs["keyring_path"] == src_keyring

        # Verify attachment tamper detection raises BackupIntegrityError
        tamper_work = tmp_path / "tamper_work"
        tamper_work.mkdir()
        bad_archive = tmp_path / "tampered_att.kbbak"
        create_backup(
            db_url=src_url,
            out_path=bad_archive,
            key_source=RawKeySource(kek_bytes),
            attachments_dir=src_att_dir,
        )
        with (
            patch(
                "kanban.ops.backup_service._compute_file_sha256",
                side_effect=lambda p: (
                    "0" * 64
                    if p.name == "workspace-icon.svg"
                    else hashlib.sha256(p.read_bytes()).hexdigest()
                ),
            ),
            pytest.raises(BackupIntegrityError, match="Attachments index SHA-256 mismatch"),
        ):
            verify_backup(bad_archive, RawKeySource(kek_bytes))
    finally:
        async with admin_engine.connect() as conn:
            for db_n in (src_db, dst_db):
                await conn.execute(
                    text(
                        "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                        "WHERE datname = :d AND pid <> pg_backend_pid();"
                    ),
                    {"d": db_n},
                )
                await conn.execute(text(f'DROP DATABASE IF EXISTS "{db_n}";'))
        await admin_engine.dispose()


async def test_storage_contracts_edge_branches_and_module_coverage(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Exercise remaining error/edge branches across storage_audit, settings, backup, and app."""
    import asyncio  # noqa: PLC0415
    from unittest.mock import MagicMock  # noqa: PLC0415

    from kanban.api.problems import ProblemException  # noqa: PLC0415
    from kanban.api.v1.admin.imports import _load_generic_data  # noqa: PLC0415
    from kanban.app import (  # noqa: PLC0415
        _build_internal_and_api_dispatcher,
        _start_outbox_relay,
        _stop_background_task,
        create_internal_app,
        lifespan,
    )
    from kanban.attachments.storage import BlobStorageError  # noqa: PLC0415
    from kanban.jobs.scheduled_backup import (  # noqa: PLC0415
        get_backup_schedule,
        list_backups,
        run_scheduled_backup,
        update_backup_schedule,
    )
    from kanban.ops.storage_audit import (  # noqa: PLC0415
        _is_anonymous_docker_mount,
        _normalize_target_path,
        _read_proc_file,
    )
    from kanban.storage_contracts import _settings_explicit_path  # noqa: PLC0415

    _clear_storage_env(monkeypatch)

    # 1. storage_contracts._settings_explicit_path str value branch
    dummy_settings = MagicMock()
    dummy_settings.model_fields_set = {"data_dir"}
    dummy_settings.data_dir = "  /custom/str/data  "
    assert _settings_explicit_path(dummy_settings, "data_dir") == Path("/custom/str/data")

    # 2. storage_audit helper branches
    assert _is_anonymous_docker_mount("short line\n", "/var/lib/kanban/data") is False
    assert (
        _is_anonymous_docker_mount(
            "100 50 8:1 /named_vol/_data /var/lib/kanban/data rw - ext4 /dev/sda1 rw\n",
            "/var/lib/kanban/data",
        )
        is False
    )
    proc_f = tmp_path / "mounts_sample"
    proc_f.write_text("tmpfs / tmpfs rw 0 0\n", encoding="utf-8")
    assert "tmpfs" in _read_proc_file(proc_f)
    assert _read_proc_file(tmp_path / "missing_mounts") == ""
    with patch.object(Path, "read_text", side_effect=OSError("io")):
        assert _read_proc_file(proc_f) == ""
    with patch.object(Path, "exists", side_effect=OSError("stat")):
        assert _normalize_target_path(Path("/unstatable/path")) == "/unstatable/path"

    # 3. LocalFilesystemBlobStore fail-closed outside pytest, FileExistsError race, and traversal
    with (
        patch.dict(os.environ, {}, clear=True),
        patch.object(Path, "mkdir", side_effect=PermissionError("denied")),
        pytest.raises(PermissionError),
    ):
        LocalFilesystemBlobStore(tmp_path / "denied_blobs")

    race_store = LocalFilesystemBlobStore(tmp_path / "race_blobs")
    with (
        patch.object(Path, "exists", return_value=False),
        patch("os.open", side_effect=FileExistsError("concurrent")),
    ):
        r_key, _ = race_store.store(b"concurrent-payload")
        assert STORAGE_KEY_REGEX.match(r_key)

    valid_key, _ = race_store.store(b"real-payload")
    with (
        patch.object(Path, "resolve", return_value=Path("/etc/passwd")),
        pytest.raises(BlobStorageError, match="traverses outside"),
    ):
        race_store.get_path(valid_key)

    # 4. Settings validators & properties
    with pytest.raises(ValueError, match="trash_retention_days"):
        Settings(trash_retention_days=0)
    s_json = Settings(
        deployment_mode="standalone",
        standalone_cleartext_hosts='["dev.internal"]',  # type: ignore[arg-type]
        public_base_url="http://dev.internal:8080",
        public_origin="http://dev.internal:8080",
    )
    assert "dev.internal" in s_json.standalone_cleartext_hosts
    assert s_json.effective_origin == "http://dev.internal:8080"
    s_bad_json = Settings(standalone_cleartext_hosts="[bad-json")  # type: ignore[arg-type]
    assert "[bad-json" in s_bad_json.standalone_cleartext_hosts
    s_tuple = Settings(standalone_cleartext_hosts=("lan.box",))  # type: ignore[arg-type]
    assert "lan.box" in s_tuple.standalone_cleartext_hosts
    s_non_iter = Settings(standalone_cleartext_hosts=123)  # type: ignore[arg-type]
    assert "localhost" in s_non_iter.standalone_cleartext_hosts
    s_sa = Settings(deployment_mode="standalone", public_base_url="http://localhost:8080")
    assert s_sa.effective_origin == "http://localhost:8080"
    with pytest.raises(ValueError, match="public_base_url must use https:// or http://"):
        Settings(
            deployment_mode="standalone",
            block_cleartext_http=True,
            public_base_url="http://evil.example.com",
        )
    with pytest.raises(ValueError, match="public_base_url must use https:// in production"):
        Settings(deployment_mode="production", public_base_url="http://evil.example.com")
    with pytest.raises(ValueError, match="not in standalone_cleartext_hosts"):
        Settings(
            deployment_mode="standalone",
            block_cleartext_http=True,
            public_base_url="http://localhost:8080",
            public_origin="http://evil.example.com",
        )
    with pytest.raises(ValueError, match="Invalid origin scheme"):
        Settings(public_origin="ftp://kanban.hackedyour.info")

    # 5. scheduled_backup edge branches
    monkeypatch.chdir(tmp_path)
    fb_dir = resolve_backup_dir()
    assert fb_dir.name == "backups"
    corrupt_sched = tmp_path / "corrupt_sched.json"
    corrupt_sched.write_text("{not-json", encoding="utf-8")
    assert get_backup_schedule(corrupt_sched)["enabled"] is False
    monkeypatch.setenv("KB_BACKUP_SCHEDULE_PATH", str(tmp_path / "ro" / "sched.json"))
    orig_write = Path.write_text
    calls = 0

    def _fail_first_write(self_p: Path, data: str, encoding: str = "utf-8") -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError
        return orig_write(self_p, data, encoding=encoding)

    with patch.object(Path, "write_text", _fail_first_write):
        updated = update_backup_schedule(enabled=True, interval_hours=6, retention_count=3)
        assert updated["enabled"] is True
    with (
        patch.object(Path, "write_text", side_effect=OSError("readonly")),
        pytest.raises(OSError, match="readonly"),
    ):
        update_backup_schedule(
            enabled=True,
            interval_hours=6,
            retention_count=3,
            config_path=tmp_path / "explicit.json",
        )
    assert list_backups(tmp_path / "missing_bdir") == []
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with patch("kanban.jobs.scheduled_backup.get_settings") as mock_gs:
        mock_gs.return_value = Settings(database_url="")
        assert run_scheduled_backup_pass(db_url="") is None
    monkeypatch.setenv("KB_MASTER_KEK_B64", base64.urlsafe_b64encode(b"\x11" * 32).decode("ascii"))
    with patch("kanban.jobs.scheduled_backup.create_backup", side_effect=RuntimeError("boom")):
        assert (
            run_scheduled_backup_pass(
                db_url="postgresql+asyncpg://localhost/kb",
                backup_dir=tmp_path / "b",
                config_path=tmp_path / "s.json",
            )
            is None
        )
    with (
        patch(
            "kanban.jobs.scheduled_backup.get_backup_schedule",
            return_value={"enabled": True, "next_run_at": "2000-01-01T00:00:00+00:00"},
        ),
        patch("kanban.jobs.scheduled_backup.run_scheduled_backup_pass", side_effect=RuntimeError),
    ):
        await run_scheduled_backup(None)

    # 6. admin/imports._load_generic_data file, dir, invalid dir, and missing bundle branches
    imp_dir = tmp_path / "imports_root"
    imp_dir.mkdir()
    monkeypatch.setenv("KANBAN_IMPORTS_DIR", str(imp_dir))
    (imp_dir / "sample_json").write_text('[{"id": 1}]', encoding="utf-8")
    (imp_dir / "sample_csv").write_text("id,title\n1,hi\n", encoding="utf-8")
    sub_ok = imp_dir / "gh_bundle"
    sub_ok.mkdir()
    (sub_ok / "issues.json").write_text('[{"number": 1}]', encoding="utf-8")
    sub_empty = imp_dir / "empty_bundle"
    sub_empty.mkdir()
    assert _load_generic_data("sample_json", None) == [{"id": 1}]
    assert _load_generic_data("sample_csv", None) == "id,title\n1,hi\n"
    assert _load_generic_data("gh_bundle", None) == [{"number": 1}]
    with pytest.raises(ProblemException) as exc_inv:
        _load_generic_data("empty_bundle", None)
    assert exc_inv.value.code == "BUNDLE_INVALID"
    with pytest.raises(ProblemException) as exc_req:
        _load_generic_data(None, None)
    assert exc_req.value.code == "BUNDLE_REQUIRED"

    # 7. app.py lifespan, internal app, dispatcher, and outbox relay helpers
    standalone_internal = create_internal_app(None)
    assert standalone_internal.state.session_factory is None
    pub_app = FastAPI()
    pub_app.state.settings = Settings(
        database_url="postgresql+asyncpg://localhost/kb",
    )
    pub_app.state.broker = MagicMock()
    pub_app.state.engine = MagicMock()
    fake_relay = MagicMock()

    async def _wait_stop(ev: asyncio.Event) -> None:
        await ev.wait()

    fake_relay.run_until_stopped = _wait_stop
    with patch("kanban.app.OutboxRelay", return_value=fake_relay):
        r_task, r_ev = _start_outbox_relay(pub_app, MagicMock())
        assert r_task is not None
        await _stop_background_task(r_task, r_ev)

    called_internal = False

    async def _fake_internal(_s: Any, _r: Any, _sn: Any) -> None:  # noqa: ANN401
        nonlocal called_internal
        called_internal = True

    disp = _build_internal_and_api_dispatcher(pub_app, _fake_internal)  # type: ignore[arg-type]
    await disp({"type": "http", "path": "/internal/health"}, None, None)  # type: ignore[arg-type]
    assert called_internal is True

    life_app = FastAPI()
    life_app.state.settings = Settings(database_url="")
    async with lifespan(life_app):
        assert hasattr(life_app.state, "ephemeral_storage_warnings")

    # Additional app.py & import_plane.py branches for >=95% module coverage
    import argparse  # noqa: PLC0415
    from unittest.mock import AsyncMock  # noqa: PLC0415

    from kanban.api.deps import DenyAllResolver  # noqa: PLC0415
    from kanban.app import (  # noqa: PLC0415
        _bootstrap_realtime_state,
        _bootstrap_runtime_state,
        _run_startup_checks,
        _start_gate_worker_if_enabled,
    )
    from kanban.cli.import_plane import _execute_import_db, _run_generic_import  # noqa: PLC0415

    rt_app = FastAPI()
    rt_app.state.settings = Settings(database_url="postgresql+asyncpg://localhost/kb")
    rt_app.state.principal_resolver = DenyAllResolver()
    with (
        patch("kanban.app.load_key_material") as mock_lkm,
        patch("kanban.app.create_async_engine", return_value=MagicMock()),
        patch("kanban.app.build_realtime_broker", side_effect=RuntimeError("no broker")),
        patch("kanban.app.RealtimeHub", side_effect=RuntimeError("no hub")),
    ):
        mock_lkm.return_value = MagicMock(
            master_kek_kid="k1",
            master_kek=b"\x01" * 32,
            session_hmac_key=b"\x02" * 32,
        )
        owned = _bootstrap_runtime_state(rt_app)
        assert owned is not None

    _bootstrap_realtime_state(rt_app, rt_app.state.settings, MagicMock())
    no_eng_app = FastAPI()
    no_eng_app.state.settings = Settings(database_url="postgresql+asyncpg://localhost/kb")
    no_eng_app.state.broker = MagicMock()
    no_eng_sf = MagicMock(_engine=None)
    assert _start_outbox_relay(no_eng_app, no_eng_sf)[0] is None

    err_relay = MagicMock()

    async def _err_relay_fn(_ev: asyncio.Event) -> None:
        raise RuntimeError

    err_relay.run_until_stopped = _err_relay_fn
    with patch("kanban.app.OutboxRelay", return_value=err_relay):
        etask, eev = _start_outbox_relay(pub_app, MagicMock())
        assert etask is not None
        await asyncio.sleep(0)
        await _stop_background_task(etask, eev)

    with patch("kanban.app.OutboxRelay", side_effect=RuntimeError("init fail")):
        assert _start_outbox_relay(pub_app, MagicMock())[0] is None

    with (
        patch("kanban.app.verify_schema_head", side_effect=RuntimeError("schema err")),
        patch("kanban.app.mint_setup_token_if_uninitialized", new=AsyncMock()),
    ):
        await _run_startup_checks(pub_app, MagicMock())

    with patch("importlib.import_module", side_effect=RuntimeError("no gate mod")):
        assert await _start_gate_worker_if_enabled(
            pub_app, should_run=True, session_target=MagicMock()
        ) == (None, None)

    called_pub = False

    async def _fake_pub(_s: Any, _r: Any, _sn: Any) -> None:  # noqa: ANN401
        nonlocal called_pub
        called_pub = True

    disp2 = _build_internal_and_api_dispatcher(_fake_pub, _fake_internal)  # type: ignore[arg-type]
    await disp2({"type": "http", "path": "/api/v1/health"}, None, None)  # type: ignore[arg-type]
    assert called_pub is True

    # import_plane.py bootstrap principal branch (when workspace has 0 existing admins/users)
    mock_sess = AsyncMock()
    res_ws = MagicMock()
    res_ws.scalar_one_or_none.return_value = uuid.uuid4()
    res_none = MagicMock()
    res_none.scalar_one_or_none.return_value = None
    mock_sess.execute.side_effect = [res_ws, res_none, res_none, *(MagicMock() for _ in range(10))]
    mock_cm = AsyncMock()
    mock_cm.__aenter__.return_value = mock_sess
    mock_eng = MagicMock()
    mock_eng.dispose = AsyncMock()
    mock_imp = MagicMock()
    mock_imp.run_import = AsyncMock(
        return_value=MagicMock(
            to_create=1,
            to_update=0,
            unchanged=0,
            sequence_high_water_mark=1,
            rewritten_attachments=0,
            invalid_link_count=0,
            warnings=["w1"],
        )
    )
    cli_args = argparse.Namespace(
        workspace="empty-ws",
        target_project=None,
        exclude_project_identifiers="TEST",
        dry_run=True,
        report_out=None,
    )
    with (
        patch("kanban.cli.import_plane._get_admin_dsn", return_value="postgresql+asyncpg://h/db"),
        patch("kanban.cli.import_plane.create_async_engine", return_value=mock_eng),
        patch("kanban.cli.import_plane.async_sessionmaker", return_value=lambda: mock_cm),
        patch("kanban.cli.import_plane.PlaneImporter", return_value=mock_imp),
    ):
        assert await _execute_import_db(cli_args, MagicMock(), {}) == 0

    csv_file = tmp_path / "linear_export.txt"
    csv_file.write_text("ID,Title\nLIN-1,Hello\n", encoding="utf-8")
    gen_args = argparse.Namespace(
        file=str(csv_file),
        bundle_dir=None,
        user_map=None,
        workspace="empty-ws",
        project_key="LIN",
        dry_run=True,
        report_out=None,
    )
    mock_sess2 = AsyncMock()
    mock_sess2.execute.side_effect = [
        res_ws,
        res_none,
        res_none,
        *(MagicMock() for _ in range(10)),
    ]
    mock_cm2 = AsyncMock()
    mock_cm2.__aenter__.return_value = mock_sess2
    mock_eng2 = MagicMock()
    mock_eng2.dispose = AsyncMock()
    with (
        patch("kanban.cli.import_plane._get_admin_dsn", return_value="postgresql+asyncpg://h/db"),
        patch("kanban.cli.import_plane.create_async_engine", return_value=mock_eng2),
        patch("kanban.cli.import_plane.async_sessionmaker", return_value=lambda: mock_cm2),
        patch("kanban.cli.import_plane.LinearImporter", return_value=mock_imp),
    ):
        assert await asyncio.to_thread(_run_generic_import, gen_args, "linear") == 0
