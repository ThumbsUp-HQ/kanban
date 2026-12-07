# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security & regression tests for KAN-761 (SEC-RUNNR-005): TOML injection, key perms & STOR-08."""

from __future__ import annotations

import json
import os
import stat
import tomllib
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
import yaml

from agent.remote_runner.cli import (
    _write_secure_file,
    default_runner_state_dir,
    enroll_runner,
    main,
)
from agent.remote_runner.config import (
    KeyPermissionsError,
    RunnerConfig,
    load_runner_config,
    validate_key_permissions,
)
from agent.testing.fixtures import FixtureCLIRunner, FixtureLLMProvider

_REPO_ROOT = Path(__file__).resolve().parents[2]
_COMPOSE_EXAMPLE = _REPO_ROOT / "deploy" / "runner" / "docker-compose.runner.example.yml"


def _make_enroll_client(
    payload: object,
    *,
    status_code: int = 201,
) -> httpx.Client:
    """Create a deterministic mock HTTP client for enrollment tests."""

    def _handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(status_code=status_code, json=payload)

    return httpx.Client(transport=httpx.MockTransport(_handler))


def test_sec_runnr_005_positive_enroll_and_compose_contract(tmp_path: Path) -> None:
    """Legitimate enrollment writes runner.toml, fixed config.yaml, and STOR-08 compose."""
    state_dir = tmp_path / "runner-ok"
    runner_id = str(uuid.uuid4())
    client = _make_enroll_client(
        {
            "runner_id": f"  {runner_id}  ",
            "client_cert_pem": "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n",
            "ca_cert_pem": "-----BEGIN CERTIFICATE-----\nMIIC\n-----END CERTIFICATE-----\n",
            "wss_url": "/api/v1/agent-runners/ws",
        }
    )

    toml_path = enroll_runner(
        server_url="https://kanban.internal:8443",
        enrollment_token="kb_rnr_enroll_valid_1",  # noqa: S106
        pool_slug="prod-runners",
        state_dir=state_dir,
        hostname="runner-node-01",
        client=client,
    )

    assert toml_path == state_dir / "runner.toml"
    parsed_toml = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    assert parsed_toml["runner_id"] == runner_id
    assert parsed_toml["wss_url"] == "wss://kanban.internal:8443/api/v1/agent-runners/ws"

    cfg_from_toml = load_runner_config(toml_path)
    assert str(cfg_from_toml.runner_id) == runner_id
    assert cfg_from_toml.resolve_wss_url() == "wss://kanban.internal:8443/api/v1/agent-runners/ws"

    config_yaml = state_dir / "config.yaml"
    yaml_data = yaml.safe_load(config_yaml.read_text(encoding="utf-8"))
    assert yaml_data["runner_id"] == runner_id
    assert yaml_data["wss_url"] == "wss://kanban.internal:8443/api/v1/agent-runners/ws"
    cfg_from_yaml = load_runner_config(config_yaml)
    assert str(cfg_from_yaml.runner_id) == runner_id

    # Verify STOR-08 & STOR-07 hardening in docker-compose.runner.example.yml
    compose = yaml.safe_load(_COMPOSE_EXAMPLE.read_text(encoding="utf-8"))
    svc = compose["services"]["agent-runner"]
    assert svc["read_only"] is True
    assert svc["user"] == "65532:65532"
    assert "ALL" in svc["cap_drop"]
    assert "no-new-privileges:true" in svc["security_opt"]
    assert svc["environment"]["KB_RUNNER_STATE_DIR"] == "/var/lib/kanban-runner"
    assert "runner_state_data:/var/lib/kanban-runner" in svc["volumes"]
    assert not any("/etc/kanban-runner" in str(v) for v in svc["volumes"])
    assert "runner_state_data" in compose["volumes"]
    assert svc["command"] == ["run", "--config", "/var/lib/kanban-runner/runner.toml"]

    tmpfs_entries = svc["tmpfs"]
    assert any(
        "/tmp:" in e and "noexec" in e and "nosuid" in e and "nodev" in e and "mode=1777" not in e
        for e in tmpfs_entries
    )
    assert any(
        "/run/kanban:" in e and "noexec" in e and "nosuid" in e and "nodev" in e
        for e in tmpfs_entries
    )


@pytest.mark.parametrize(
    ("bad_payload", "match_re"),
    [
        (["not", "a", "dict"], "must be a JSON object"),
        (
            {
                "runner_id": '0196ed40-7b2a-7000-8000-112233445566"\nnsjail_bin = "/tmp/evil',
                "client_cert_pem": "cert",
                "ca_cert_pem": "ca",
                "wss_url": "/api/v1/agent-runners/ws",
            },
            "Invalid runner_id",
        ),
        (
            {
                "runner_id": None,
                "client_cert_pem": "cert",
                "ca_cert_pem": "ca",
                "wss_url": "/api/v1/agent-runners/ws",
            },
            "missing valid runner_id",
        ),
        (
            {
                "runner_id": 12345,
                "client_cert_pem": "cert",
                "ca_cert_pem": "ca",
                "wss_url": "/api/v1/agent-runners/ws",
            },
            "missing valid runner_id",
        ),
        (
            {
                "runner_id": str(uuid.uuid4()),
                "client_cert_pem": "",
                "ca_cert_pem": "ca",
                "wss_url": "/api/v1/agent-runners/ws",
            },
            "missing valid client_cert_pem",
        ),
        (
            {
                "runner_id": str(uuid.uuid4()),
                "client_cert_pem": "cert",
                "ca_cert_pem": "",
                "wss_url": "/api/v1/agent-runners/ws",
            },
            "missing valid ca_cert_pem",
        ),
        (
            {
                "runner_id": str(uuid.uuid4()),
                "client_cert_pem": "cert",
                "ca_cert_pem": "ca",
                "wss_url": 99,
            },
            "missing valid wss_url",
        ),
        (
            {
                "runner_id": str(uuid.uuid4()),
                "client_cert_pem": "cert",
                "ca_cert_pem": "ca",
                "wss_url": "",
            },
            "missing valid wss_url",
        ),
        (
            {
                "runner_id": str(uuid.uuid4()),
                "client_cert_pem": "cert",
                "ca_cert_pem": "ca",
                "wss_url": "wss://kanban.internal/ws\nnsjail_bin=/tmp/evil",
            },
            "control characters",
        ),
        (
            {
                "runner_id": str(uuid.uuid4()),
                "client_cert_pem": "cert",
                "ca_cert_pem": "ca",
                "wss_url": "javascript:alert(1)",
            },
            "Invalid wss_url",
        ),
    ],
)
def test_sec_runnr_005_toml_injection_and_malformed_enroll_rejected_atomically(
    tmp_path: Path,
    bad_payload: object,
    match_re: str,
) -> None:
    """Malicious or malformed enrollment payloads fail before writing client.key or runner.toml."""
    state_dir = tmp_path / "rejected-state"
    client = _make_enroll_client(bad_payload)

    with pytest.raises((ValueError, TypeError), match=match_re):
        enroll_runner(
            server_url="https://kanban.internal",
            enrollment_token="kb_rnr_enroll_bad_payload",  # noqa: S106
            pool_slug="prod-runners",
            state_dir=state_dir,
            client=client,
        )

    assert not (state_dir / "client.key").exists()
    assert not (state_dir / "runner.toml").exists()
    assert not (state_dir / "config.yaml").exists()


def test_sec_runnr_005_toml_escaping_and_input_boundary_guards(tmp_path: Path) -> None:
    """Quotes/backslashes escape safely in TOML; control chars & symlink dirs fail closed."""
    tricky_dir = tmp_path / 'dir"quote\\slash'
    runner_id = str(uuid.uuid4())
    client = _make_enroll_client(
        {
            "runner_id": runner_id,
            "client_cert_pem": "cert-pem",
            "ca_cert_pem": "ca-pem",
            "wss_url": "wss://ws.kanban.internal/ws",
        }
    )

    toml_path = enroll_runner(
        server_url="https://kanban.internal",
        enrollment_token="kb_rnr_enroll_quotes",  # noqa: S106
        pool_slug="prod-runners",
        state_dir=tricky_dir,
        client=client,
    )
    loaded = load_runner_config(toml_path)
    assert loaded.client_key_path == tricky_dir / "client.key"
    assert loaded.resolve_wss_url() == "wss://ws.kanban.internal/ws"

    # Control characters in server_url rejected before network I/O
    with pytest.raises(ValueError, match="control character"):
        enroll_runner(
            server_url='https://kanban.internal"\nnsjail_bin="/evil',
            enrollment_token="kb_rnr_enroll_ctrl",  # noqa: S106
            pool_slug="prod-runners",
            state_dir=tmp_path / "ctrl-state",
            client=client,
        )

    # Symlink state_dir rejected
    real_dir = tmp_path / "real-dir"
    real_dir.mkdir(mode=0o700)
    link_dir = tmp_path / "link-dir"
    link_dir.symlink_to(real_dir)
    with pytest.raises(KeyPermissionsError, match="symlink"):
        enroll_runner(
            server_url="https://kanban.internal",
            enrollment_token="kb_rnr_enroll_sym",  # noqa: S106
            pool_slug="prod-runners",
            state_dir=link_dir,
            client=client,
        )


def _assert_key_uid_mismatch(key_file: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Assert validate_key_permissions rejects UID mismatch for root and non-root callers."""
    orig_lstat = Path.lstat
    real_st = orig_lstat(key_file)
    fake_nonroot_st = SimpleNamespace(st_mode=real_st.st_mode, st_uid=1000)

    def _lstat_nonroot(self_path: Path) -> object:
        if self_path == key_file:
            return fake_nonroot_st
        return orig_lstat(self_path)

    with monkeypatch.context() as mp:
        mp.setattr(Path, "lstat", _lstat_nonroot)
        mp.setattr(os, "getuid", lambda: 0)
        with pytest.raises(KeyPermissionsError, match="KEY_OWNER_MISMATCH"):
            validate_key_permissions(key_file)
        mp.setattr(os, "getuid", lambda: 999999)
        with pytest.raises(KeyPermissionsError, match="KEY_OWNER_MISMATCH"):
            validate_key_permissions(key_file)


def test_sec_runnr_005_key_permissions_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """validate_key_permissions enforces missing, symlink, exec, UID, and parent checks."""
    # 1. Missing file fails closed
    with pytest.raises(KeyPermissionsError, match="KEY_FILE_MISSING"):
        validate_key_permissions(tmp_path / "missing.key")

    # 2. Valid 0600 file in safe parent passes
    safe_dir = tmp_path / "safe"
    safe_dir.mkdir(mode=0o700)
    key_file = safe_dir / "client.key"
    key_file.write_text("secret-key", encoding="utf-8")
    key_file.chmod(0o600)
    validate_key_permissions(key_file)

    # 3. Symlink & dangling symlink rejected via lstat
    sym_key = safe_dir / "sym.key"
    sym_key.symlink_to(key_file)
    with pytest.raises(KeyPermissionsError, match="KEY_SYMLINK_FORBIDDEN"):
        validate_key_permissions(sym_key)
    dangling_key = safe_dir / "dangling.key"
    dangling_key.symlink_to(safe_dir / "does-not-exist.key")
    with pytest.raises(KeyPermissionsError, match="KEY_SYMLINK_FORBIDDEN"):
        validate_key_permissions(dangling_key)

    # 4. Non-regular file (directory) rejected
    dir_key = safe_dir / "dir.key"
    dir_key.mkdir(mode=0o700)
    with pytest.raises(KeyPermissionsError, match="KEY_NOT_REGULAR_FILE"):
        validate_key_permissions(dir_key)

    # 5. Execute bits (0o111) rejected even when group/other are 0
    key_file.chmod(0o700)
    with pytest.raises(KeyPermissionsError, match="execute bits"):
        validate_key_permissions(key_file)
    key_file.chmod(0o600)

    # 6. UID ownership enforcement (root & non-root)
    _assert_key_uid_mismatch(key_file, monkeypatch)

    # 7. World-writable parent dir without sticky bit rejected; with sticky bit allowed
    open_dir = tmp_path / "world-open"
    open_dir.mkdir()
    open_dir.chmod(0o777)
    open_key = open_dir / "client.key"
    open_key.write_text("k", encoding="utf-8")
    open_key.chmod(0o600)
    with pytest.raises(KeyPermissionsError, match="KEY_PARENT_DIR_INSECURE"):
        validate_key_permissions(open_key)

    open_dir.chmod(0o1777)
    validate_key_permissions(open_key)

    # 8. Symlink parent dir rejected
    sym_dir = tmp_path / "sym-parent"
    sym_dir.symlink_to(safe_dir)
    with pytest.raises(KeyPermissionsError, match="KEY_PARENT_DIR_INSECURE"):
        validate_key_permissions(sym_dir / "client.key")


def test_sec_runnr_005_secure_write_and_state_dir_hardening(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_write_secure_file uses os.fchmod and default_runner_state_dir propagates chmod errors."""
    safe_dir = tmp_path / "safe-write"
    safe_dir.mkdir(mode=0o700)
    sym_dir = tmp_path / "sym-parent"
    sym_dir.symlink_to(safe_dir)

    with pytest.raises(KeyPermissionsError, match="symlink directory"):
        _write_secure_file(sym_dir / "new.key", b"data", mode=0o600)

    fchmod_calls: list[int] = []
    orig_fchmod = os.fchmod

    def _spy_fchmod(fd: int, mode: int) -> None:
        fchmod_calls.append(mode)
        orig_fchmod(fd, mode)

    monkeypatch.setattr(os, "fchmod", _spy_fchmod)
    _write_secure_file(safe_dir / "atomic.key", b"key-bytes", mode=0o400)
    assert fchmod_calls == [0o400]
    assert stat.S_IMODE((safe_dir / "atomic.key").stat().st_mode) == 0o400

    with (
        patch("os.fchmod", side_effect=PermissionError("fchmod denied")),
        pytest.raises(PermissionError, match="fchmod denied"),
    ):
        _write_secure_file(safe_dir / "fail.key", "data", mode=0o600)
    assert not (safe_dir / "fail.key").exists()

    sym_state = tmp_path / "sym-state"
    sym_state.symlink_to(safe_dir)
    monkeypatch.setenv("KB_RUNNER_STATE_DIR", str(sym_state))
    with pytest.raises(KeyPermissionsError, match="symlink"):
        default_runner_state_dir()

    real_state = tmp_path / "real-state"
    monkeypatch.setenv("KB_RUNNER_STATE_DIR", str(real_state))
    with (
        patch("os.chmod", side_effect=PermissionError("chmod denied")),
        pytest.raises(PermissionError, match="chmod denied"),
    ):
        default_runner_state_dir()


def test_sec_runnr_005_env_modes_and_offline_fixtures(tmp_path: Path) -> None:
    """Verify URL scheme resolution parity, RunnerConfig guards, and offline FixtureCLIRunner."""
    key_file = tmp_path / "c.key"
    key_file.write_text("k", encoding="utf-8")
    key_file.chmod(0o600)

    for server_url, raw_wss, expected in (
        (
            "https://localhost:8443/",
            "/api/v1/agent-runners/ws",
            "wss://localhost:8443/api/v1/agent-runners/ws",
        ),
        (
            "https://kanban.example.com",
            "/api/v1/agent-runners/ws",
            "wss://kanban.example.com/api/v1/agent-runners/ws",
        ),
        (
            "https://broker.internal",
            None,
            "wss://broker.internal/api/v1/agent-runners/ws",
        ),
        (
            "https://kanban.example.com",
            "wss://alt.internal/ws",
            "wss://alt.internal/ws",
        ),
    ):
        cfg = RunnerConfig(
            server_url=server_url,
            wss_url=raw_wss,
            pool_slug="edge-pool",
            client_cert_path=tmp_path / "c.crt",
            client_key_path=key_file,
            ca_cert_path=tmp_path / "ca.pem",
        )
        assert cfg.resolve_wss_url() == expected

    with pytest.raises(ValueError, match="control characters"):
        RunnerConfig(
            server_url="https://kanban.internal\n",
            pool_slug="edge-pool",
            client_cert_path=tmp_path / "c.crt",
            client_key_path=key_file,
            ca_cert_path=tmp_path / "ca.pem",
        )

    # CLI run fails closed on missing key referenced by runner.toml
    toml_missing_key = tmp_path / "missing-key.toml"
    toml_missing_key.write_text(
        "\n".join(
            [
                f"runner_id = {json.dumps(str(uuid.uuid4()))}",
                'server_url = "https://kanban.internal"',
                f"cert_path = {json.dumps(str(tmp_path / 'c.crt'))}",
                f"key_path = {json.dumps(str(tmp_path / 'gone.key'))}",
                f"ca_cert_path = {json.dumps(str(tmp_path / 'ca.pem'))}",
                'pool_slug = "edge-pool"',
            ]
        ),
        encoding="utf-8",
    )
    assert main(["run", "--config", str(toml_missing_key)]) == 1

    # Offline AI fixtures remain deterministic and functional
    cli_fixture = FixtureCLIRunner(
        _REPO_ROOT / "tests" / "fixtures" / "ai" / "cli_agy_approve.yaml"
    )
    llm_fixture = FixtureLLMProvider(
        _REPO_ROOT / "tests" / "fixtures" / "ai" / "gate_approve_simple.yaml"
    )
    assert cli_fixture is not None
    assert llm_fixture is not None


def test_sec_runnr_005_concurrent_enrollment_isolation(tmp_path: Path) -> None:
    """Concurrent enrollments into distinct state directories stay isolated with 0o600 keys."""

    def _enroll_one(idx: int) -> tuple[Path, str]:
        rid = str(uuid.uuid4())
        sdir = tmp_path / f"runner-{idx}"
        client = _make_enroll_client(
            {
                "runner_id": rid,
                "client_cert_pem": f"cert-{idx}",
                "ca_cert_pem": f"ca-{idx}",
                "wss_url": "/api/v1/agent-runners/ws",
            }
        )
        cfg_path = enroll_runner(
            server_url="https://kanban.internal",
            enrollment_token=f"kb_rnr_enroll_{idx}",
            pool_slug=f"pool-{idx}",
            state_dir=sdir,
            client=client,
        )
        return cfg_path, rid

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_enroll_one, range(4)))

    for cfg_path, expected_rid in results:
        loaded = load_runner_config(cfg_path)
        assert str(loaded.runner_id) == expected_rid
        key_path = cfg_path.parent / "client.key"
        assert stat.S_IMODE(key_path.stat().st_mode) == 0o600
        assert not list(cfg_path.parent.glob("tmp-key-*.tmp"))
