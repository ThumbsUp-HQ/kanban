# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-700 (SEC-INFRA-001).

Covers CWE-732 closure for standalone keyring parent directory ownership (0:0, 0700),
non-writable /var/lib/kanban/data against directory-swap attacks, O_NOFOLLOW + fstat()
symlink rejection, entrypoint enforcement, and full non-regression across modes.
"""

from __future__ import annotations

import base64
import errno
import hashlib
import io
import json
import os
import re
import socket
import stat
import struct
import subprocess
import tarfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from deploy.standalone.entrypoint import (
    MAX_OPS_PAYLOAD_SIZE,
    OpsSocketServer,
    ensure_attachments_dir,
    execute_privileged_op,
)
from deploy.standalone.entrypoint import main as entrypoint_main
from deploy.standalone.keyring import (
    KEYRING_DIR_MODE,
    KEYRING_FILE_MODE,
    KEYRING_MAX_SIZE_BYTES,
    KeyringError,
    _validate_file_attributes,
    load_or_create_keyring,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE_PATH = REPO_ROOT / "Dockerfile"


def _mock_stat(*, mode: int, uid: int = 0, size: int = 256) -> SimpleNamespace:
    return SimpleNamespace(st_mode=mode, st_uid=uid, st_size=size)


# -----------------------------------------------------------------------------
# Case 1: Authorized Happy-Path Non-Regression (Positive)
# -----------------------------------------------------------------------------
def test_sec_infra_001_dockerfile_and_root_keyring_happy_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Dockerfile & keyring enforce 0:0 0755 data_dir and 0:0 0700 secrets dir."""
    df_text = DOCKERFILE_PATH.read_text(encoding="utf-8")

    assert "install -d -o 0 -g 0 -m 0755 /var/lib/kanban/data" in df_text
    assert "install -d -o 0 -g 0 -m 0700 /var/lib/kanban/data/secrets" in df_text
    assert re.search(
        r"install\s+-d\s+-o\s+65532\s+-g\s+65532\s+-m\s+0750\s+/var/lib/kanban/data/attachments",
        df_text,
    )
    assert re.search(
        r"install\s+-d\s+-o\s+65532\s+-g\s+65532\s+-m\s+0750\s+/var/lib/kanban/data/backups",
        df_text,
    )
    assert not re.search(
        r"install\s+-d\s+.*-o\s+(?:65532|kanban)\b[^\n]*/var/lib/kanban/data/secrets\b",
        df_text,
    )
    assert not re.search(
        r"install\s+-d\s+.*-o\s+(?:65532|kanban)\b[^\n]*/var/lib/kanban/data(?:\s|$|\\)",
        df_text,
    )

    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir(mode=KEYRING_DIR_MODE)
    kr_existing = load_or_create_keyring(secrets_dir / "keyring.json")

    real_fstat = os.fstat

    def _fake_fstat(fd: int) -> SimpleNamespace:
        st = real_fstat(fd)
        return _mock_stat(mode=st.st_mode, uid=0, size=st.st_size)

    monkeypatch.setattr("os.getuid", lambda: 0)
    monkeypatch.setattr("os.fstat", _fake_fstat)

    _validate_file_attributes(secrets_dir / "keyring.json")
    kr_reloaded = load_or_create_keyring(secrets_dir / "keyring.json")
    assert kr_reloaded.master_kek == kr_existing.master_kek
    assert kr_reloaded.auth_pepper == kr_existing.auth_pepper

    fresh_path = tmp_path / "fresh_secrets" / "keyring.json"
    kr_fresh = load_or_create_keyring(fresh_path)
    assert len(kr_fresh.master_kek) == 32


def test_sec_infra_001_entrypoint_hardens_data_and_secrets_ownership(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Entrypoint sets 0:0 0755 data_dir, 0:0 0700 secrets, and 65532 schedule file."""
    kr_existing = load_or_create_keyring(tmp_path / "seed" / "keyring.json")
    pgdata = tmp_path / "ep_data" / "pgdata"
    alembic_ini = tmp_path / "alembic.ini"
    alembic_ini.write_text("[alembic]\n", encoding="utf-8")

    chown_calls: list[tuple[str, int | str, int | str]] = []
    chmod_calls: list[tuple[str, int]] = []
    mock_proc = MagicMock()
    mock_proc.poll.return_value = 0
    mock_proc.returncode = 0

    monkeypatch.setattr("os.getuid", lambda: 0)
    monkeypatch.setattr(
        "shutil.chown",
        lambda p, user, group: chown_calls.append((p, user, group)),
    )
    orig_chmod = Path.chmod

    def _record_chmod(self: Path, mode: int) -> None:
        chmod_calls.append((str(self), mode))
        orig_chmod(self, mode)

    monkeypatch.setattr(Path, "chmod", _record_chmod)
    monkeypatch.setattr(
        "deploy.standalone.entrypoint.run_as_postgres",
        lambda cmd, **_k: subprocess.CompletedProcess(
            cmd,
            0,
            "1" if "-tAc" in cmd else "",
            "",
        ),
    )
    monkeypatch.setattr(
        "deploy.standalone.entrypoint.load_or_create_keyring",
        lambda _p: kr_existing,
    )
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_k: mock_proc)
    orig_is_dir = Path.is_dir
    monkeypatch.setattr(
        Path,
        "is_dir",
        lambda self: True if str(self) == "/run/kanban" else orig_is_dir(self),
    )
    orig_mkdir = Path.mkdir
    monkeypatch.setattr(
        Path,
        "mkdir",
        lambda self, *a, **kw: None if str(self) == "/run/kanban" else orig_mkdir(self, *a, **kw),
    )
    monkeypatch.setenv("KB_PGDATA_DIR", str(pgdata))
    monkeypatch.setenv("KB_RUN_DIR", str(tmp_path / "run"))
    monkeypatch.setenv("KB_ALEMBIC_INI", str(alembic_ini))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)

    assert entrypoint_main([]) == 0
    assert (str(pgdata.parent), 0, 0) in chown_calls
    assert (str(pgdata.parent / "secrets"), 0, 0) in chown_calls
    assert (str(pgdata.parent / "backup_schedule.json"), 65532, 65532) in chown_calls
    assert (str(pgdata.parent), 0o755) in chmod_calls
    assert (str(pgdata.parent / "secrets"), 0o700) in chmod_calls
    assert (pgdata.parent / "backup_schedule.json").is_file()


# -----------------------------------------------------------------------------
# Case 2: Exploit / Bypass Closure (SEC-INFRA-001 Negative Security Invariant)
# -----------------------------------------------------------------------------
def test_sec_infra_001_rejects_uid_65532_parent_and_file_fail_closed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reject UID 65532-owned parent directory and UID 65532-owned keyring when UID == 0."""
    secrets_dir = tmp_path / "secrets_65532"
    secrets_dir.mkdir(mode=KEYRING_DIR_MODE)
    kr_path = secrets_dir / "keyring.json"
    load_or_create_keyring(kr_path)

    real_fstat = os.fstat

    def _fstat_parent_65532(fd: int) -> SimpleNamespace:
        st = real_fstat(fd)
        uid = 65532 if stat.S_ISDIR(st.st_mode) else 0
        return _mock_stat(mode=st.st_mode, uid=uid, size=st.st_size)

    monkeypatch.setattr("os.getuid", lambda: 0)
    monkeypatch.setattr("os.fstat", _fstat_parent_65532)

    with pytest.raises(KeyringError, match="must be owned by UID 0"):
        _validate_file_attributes(kr_path)
    with pytest.raises(KeyringError, match="must be owned by UID 0"):
        load_or_create_keyring(kr_path)

    new_kr_path = secrets_dir / "new_keyring.json"
    with pytest.raises(KeyringError, match="must be owned by UID 0"):
        load_or_create_keyring(new_kr_path)
    assert not new_kr_path.exists()

    def _fstat_file_65532(fd: int) -> SimpleNamespace:
        st = real_fstat(fd)
        uid = 0 if stat.S_ISDIR(st.st_mode) else 65532
        return _mock_stat(mode=st.st_mode, uid=uid, size=st.st_size)

    monkeypatch.setattr("os.fstat", _fstat_file_65532)
    with pytest.raises(KeyringError, match=r"Keyring file .* must be owned by UID 0"):
        load_or_create_keyring(kr_path)


def test_sec_infra_001_rejects_symlinked_parent_in_keyring_and_entrypoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Symlinked parent directory is rejected by keyring loader and entrypoint."""
    real_target_dir = tmp_path / "real_target"
    real_target_dir.mkdir(mode=0o755)
    target_kr = real_target_dir / "keyring.json"
    target_kr.write_text("{}", encoding="utf-8")
    target_kr.chmod(0o600)

    sym_parent = tmp_path / "sym_secrets"
    sym_parent.symlink_to(real_target_dir)

    with pytest.raises(KeyringError, match=r"parent directory .* must not be a symlink"):
        load_or_create_keyring(sym_parent / "keyring.json")
    with pytest.raises(KeyringError, match=r"parent directory .* must not be a symlink"):
        load_or_create_keyring(sym_parent / "brand_new.json")
    assert stat.S_IMODE(real_target_dir.stat().st_mode) == 0o755

    pgdata = tmp_path / "ep_sym" / "pgdata"
    pgdata.parent.mkdir(parents=True)
    (pgdata.parent / "secrets").symlink_to(real_target_dir)
    monkeypatch.setattr("os.getuid", lambda: 0)
    monkeypatch.setenv("KB_PGDATA_DIR", str(pgdata))
    monkeypatch.setenv("KB_RUN_DIR", str(tmp_path / "run_sym"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_PATH", raising=False)

    assert entrypoint_main([]) == 78
    assert "KEYRING_INVALID" in capsys.readouterr().err

    pgdata2 = tmp_path / "ep_sym2" / "pgdata"
    monkeypatch.setenv("KB_PGDATA_DIR", str(pgdata2))
    monkeypatch.setenv("KANBAN_KEYRING_FILE", str(sym_parent / "keyring.json"))
    assert entrypoint_main([]) == 78
    assert "KEYRING_INVALID" in capsys.readouterr().err


# -----------------------------------------------------------------------------
# Case 3: Environment & Mode Compatibility Parity
# -----------------------------------------------------------------------------
def test_sec_infra_001_non_root_and_external_db_mode_parity(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Local non-root dev mode and external_db mode preserve full compatibility."""
    dev_kr = tmp_path / "dev_secrets" / "keyring.json"
    monkeypatch.setattr("os.getuid", lambda: os.geteuid() or 1000)
    kr1 = load_or_create_keyring(dev_kr)
    kr2 = load_or_create_keyring(dev_kr)
    assert kr1.master_kek == kr2.master_kek
    assert stat.S_IMODE(dev_kr.parent.stat().st_mode) == KEYRING_DIR_MODE
    assert stat.S_IMODE(dev_kr.stat().st_mode) == KEYRING_FILE_MODE

    recorded_exec: list[tuple[str, list[str], dict[str, str]]] = []

    def _record_execve(p: str, a: list[str], e: dict[str, str]) -> None:
        recorded_exec.append((p, a, e))
        raise SystemExit(0)

    monkeypatch.setattr("os.execve", _record_execve)
    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://app@db:5432/kanban")
    monkeypatch.setenv("KB_STANDALONE_STATUS_PATH", str(tmp_path / "status.json"))
    with pytest.raises(SystemExit) as exc:
        entrypoint_main([])
    assert exc.value.code == 0
    assert len(recorded_exec) == 1


# -----------------------------------------------------------------------------
# Case 4: Resource, Concurrency & Boundary Limits
# -----------------------------------------------------------------------------
def test_sec_infra_001_nofollow_fstat_toctou_and_non_dir_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise O_NOFOLLOW ELOOP/ENOTDIR and non-directory/non-regular file guards."""
    file_as_parent = tmp_path / "not_a_dir"
    file_as_parent.write_text("x", encoding="utf-8")
    with pytest.raises(KeyringError, match="cannot be opened safely"):
        _validate_file_attributes(file_as_parent / "keyring.json")

    valid_dir = tmp_path / "valid_dir"
    valid_dir.mkdir(mode=KEYRING_DIR_MODE)
    valid_kr = valid_dir / "keyring.json"
    load_or_create_keyring(valid_kr)

    orig_open = os.open

    def _eloop_on_parent(path_str: str, flags: int, *args: int) -> int:
        if path_str == str(valid_dir):
            raise OSError(errno.ELOOP, "Too many levels of symbolic links")
        return orig_open(path_str, flags, *args)

    monkeypatch.setattr("os.open", _eloop_on_parent)
    with pytest.raises(KeyringError, match=r"parent directory .* must not be a symlink"):
        _validate_file_attributes(valid_kr)

    def _eloop_on_file(path_str: str, flags: int, *args: int) -> int:
        if path_str == str(valid_kr):
            raise OSError(errno.ELOOP, "Too many levels of symbolic links")
        return orig_open(path_str, flags, *args)

    monkeypatch.setattr("os.open", _eloop_on_file)
    with pytest.raises(KeyringError, match=r"Keyring file .* must not be a symlink"):
        _validate_file_attributes(valid_kr)

    monkeypatch.setattr("os.open", orig_open)
    with pytest.raises(KeyringError, match="cannot be opened safely"):
        _validate_file_attributes(valid_dir / "missing.json")

    dir_as_file = valid_dir / "subdir_keyring"
    dir_as_file.mkdir(mode=KEYRING_FILE_MODE)
    with pytest.raises(KeyringError, match="must be a regular file"):
        _validate_file_attributes(dir_as_file)

    monkeypatch.setattr(
        "os.fstat",
        lambda _fd: _mock_stat(mode=stat.S_IFREG | 0o700, uid=0, size=0),
    )
    with pytest.raises(KeyringError, match="is not a directory"):
        _validate_file_attributes(valid_kr)


def test_sec_infra_001_size_race_and_create_mode_boundaries(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise 64 KiB boundary, symlink race hook, and failed chmod on creation."""
    valid_dir = tmp_path / "valid_dir"
    valid_dir.mkdir(mode=KEYRING_DIR_MODE)

    border_kr = valid_dir / "border_keyring.json"
    border_kr.write_bytes(b"{" + b" " * (KEYRING_MAX_SIZE_BYTES - 1))
    border_kr.chmod(KEYRING_FILE_MODE)
    with pytest.raises(KeyringError, match="contains invalid JSON"):
        load_or_create_keyring(border_kr)

    border_kr.write_bytes(b" " * (KEYRING_MAX_SIZE_BYTES + 1))
    border_kr.chmod(KEYRING_FILE_MODE)
    with pytest.raises(KeyringError, match="exceeds maximum size of 64 KiB"):
        load_or_create_keyring(border_kr)

    # Also test streaming read cap when fstat lies about size
    real_fstat = os.fstat
    border_kr.write_bytes(b" " * (KEYRING_MAX_SIZE_BYTES + 1))
    border_kr.chmod(KEYRING_FILE_MODE)
    monkeypatch.setattr(
        "os.fstat",
        lambda fd: _mock_stat(
            mode=real_fstat(fd).st_mode,
            uid=real_fstat(fd).st_uid,
            size=1024,
        ),
    )
    with pytest.raises(KeyringError, match="exceeds maximum size of 64 KiB"):
        load_or_create_keyring(border_kr)
    monkeypatch.undo()

    race_dir = tmp_path / "race_dir"
    race_target = tmp_path / "race_target.json"
    load_or_create_keyring(race_target)
    race_kr = race_dir / "keyring.json"

    with pytest.raises(KeyringError, match="must not be a symlink"):
        load_or_create_keyring(
            race_kr,
            _before_replace_hook=lambda: race_kr.symlink_to(race_target),
        )
    assert list(race_dir.glob("*.tmp")) == []

    non_dir_create = tmp_path / "non_dir_create"
    non_dir_create.write_text("file", encoding="utf-8")
    with pytest.raises(KeyringError, match="cannot be opened safely"):
        load_or_create_keyring(non_dir_create / "keyring.json")

    bad_dir = tmp_path / "bad_mode_dir"
    bad_dir.mkdir(mode=0o755)
    monkeypatch.setattr(
        "os.fchmod",
        lambda _fd, _mode: (_ for _ in ()).throw(OSError("denied")),
    )
    with pytest.raises(KeyringError, match="must have mode 0700"):
        load_or_create_keyring(bad_dir / "keyring.json")


def _rpc_call(sock_path: Path, payload: dict[str, object]) -> dict[str, object]:
    raw_req = json.dumps(payload).encode("utf-8") + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(5.0)
        client.connect(str(sock_path))
        client.sendall(raw_req)
        raw = b""
        while not raw.endswith(b"\n"):
            chunk = client.recv(4096)
            if not chunk:
                break
            raw += chunk
    result: dict[str, object] = json.loads(raw.decode("utf-8"))
    return result


def test_sec_infra_001_unreadable_root_secrets_dir_no_eacces_crash_for_app_uid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unmocked kernel EACCES on 0700 root secrets/ fails closed on backup, safe on audit."""
    if os.geteuid() == 0:
        pytest.skip("Kernel EACCES directory traversal denial requires non-root UID")

    from kanban.ops.backup_service import BackupError, _read_secrets_carryover  # noqa: PLC0415
    from kanban.ops.storage_audit import (  # noqa: PLC0415
        _normalize_target_path,
        audit_storage_persistence,
    )

    data_dir = tmp_path / "data"
    for sub in ("attachments", "git-mirrors", "backups", "imports", "secrets"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    secrets_dir = data_dir / "secrets"
    keyring_path = secrets_dir / "keyring.json"
    keyring_path.write_text('{"MASTER_KEK": "file_kek", "KB_AUTH_PEPPER": "file_pep"}')

    monkeypatch.setenv("KB_DATA_DIR", str(data_dir))
    monkeypatch.delenv("KANBAN_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KB_KEYRING_FILE", raising=False)
    monkeypatch.delenv("KANBAN_STANDALONE", raising=False)
    monkeypatch.delenv("KB_STANDALONE", raising=False)

    secrets_dir.chmod(0o000)
    try:
        # Confirm real kernel EACCES is raised by bare Path.exists() / Path.is_file() in Python 3.12
        with pytest.raises(PermissionError):
            keyring_path.exists()
        with pytest.raises(PermissionError):
            keyring_path.is_file()

        # 1. Startup storage audit (Compose UID 65532 mode) must not raise PermissionError
        #    and still normalizes keyring_path via its readable parent directory
        findings = audit_storage_persistence(force=True)
        assert isinstance(findings, list)
        assert _normalize_target_path(keyring_path) == str(secrets_dir.resolve() / "keyring.json")

        # 2. Backup carryover with env keys set returns immediately without touching disk
        env_kek_b64 = base64.urlsafe_b64encode(b"\x11" * 32).decode("ascii").rstrip("=")
        env_pep_b64 = base64.urlsafe_b64encode(b"\x22" * 32).decode("ascii").rstrip("=")
        monkeypatch.setenv("KB_MASTER_KEK_B64", env_kek_b64)
        monkeypatch.setenv("KB_AUTH_PEPPER_B64", env_pep_b64)
        carry_env = _read_secrets_carryover(keyring_path)
        assert carry_env == {"MASTER_KEK": env_kek_b64, "KB_AUTH_PEPPER": env_pep_b64}

        # 3. Without env keys, unreadable keyring_path MUST fail closed with BackupError
        monkeypatch.delenv("KB_MASTER_KEK_B64", raising=False)
        monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
        monkeypatch.delenv("KB_AUTH_PEPPER_B64", raising=False)
        monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)
        with pytest.raises(BackupError, match=r"Failed to (?:read|load) secrets carryover keyring"):
            _read_secrets_carryover(keyring_path)
    finally:
        secrets_dir.chmod(0o700)

    # 4. Invalid JSON, non-dict JSON, or absent explicit keyring fails closed
    keyring_path.write_text("{not-json", encoding="utf-8")
    keyring_path.chmod(0o600)
    with pytest.raises(BackupError, match=r"Failed to (?:read|load) secrets carryover keyring"):
        _read_secrets_carryover(keyring_path)
    keyring_path.write_text("[]", encoding="utf-8")
    keyring_path.chmod(0o600)
    with pytest.raises(BackupError, match=r"[Kk]eyring JSON root must be an object"):
        _read_secrets_carryover(keyring_path)
    with pytest.raises(BackupError, match="Failed to load secrets carryover keyring"):
        _read_secrets_carryover(secrets_dir / "absent_keyring.json")


def test_sec_infra_001_ops_socket_scheduled_backup_carryover(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OpsSocketServer preserves MASTER_KEK and KB_AUTH_PEPPER even with 0000 secrets/."""
    data_dir = tmp_path / "data"
    for sub in ("attachments", "backups", "secrets"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    secrets_dir = data_dir / "secrets"
    kr_path = secrets_dir / "keyring.json"
    kr = load_or_create_keyring(kr_path)

    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    server = OpsSocketServer(run_dir=str(run_dir), keyring=kr)

    monkeypatch.setenv("KB_DATA_DIR", str(data_dir))
    monkeypatch.setenv("KB_KEYRING_PATH", str(kr_path))
    monkeypatch.delenv("KB_MASTER_KEK_B64", raising=False)
    monkeypatch.delenv("KB_AUTH_PEPPER_B64", raising=False)

    # 1. Verify worker_env includes real MASTER_KEK and KB_AUTH_PEPPER when os.geteuid() == 0
    captured_worker_envs: list[dict[str, str]] = []

    def _mock_run_as_pg_backup(
        cmd: list[str],
        *,
        timeout: float = 30.0,
        check: bool = True,
        env: dict[str, str] | None = None,
        input_data: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        _ = (timeout, check, input_data)
        captured_worker_envs.append(dict(env or {}))
        return subprocess.CompletedProcess(
            cmd, 0, stdout=json.dumps({"status": "ok", "filename": "x.kbbak"}), stderr=""
        )

    peer_65532 = struct.pack("3i", 1234, 65532, 65532)
    server.start()
    try:
        with (
            monkeypatch.context() as mp,
        ):
            mp.setattr("os.geteuid", lambda: 0)
            mp.setattr("socket.socket.getsockopt", lambda *_a, **_k: peer_65532)
            mp.setattr("deploy.standalone.entrypoint.run_as_postgres", _mock_run_as_pg_backup)
            out_root = _rpc_call(
                server.sock_path,
                {"op": "scheduled_backup", "auth_token": server.auth_token},
            )
            assert out_root["status"] == "ok"
            assert captured_worker_envs[0]["KB_MASTER_KEK_B64"] == kr.master_kek_b64
            assert captured_worker_envs[0]["KB_AUTH_PEPPER_B64"] == kr.auth_pepper_b64

        # 2. Verify non-root dispatch with 0000 secrets/ preserves MASTER_KEK and KB_AUTH_PEPPER
        if os.geteuid() != 0:
            captured_carry: dict[str, str] = {}

            def _fake_create_backup(**kwargs: object) -> SimpleNamespace:
                from kanban.ops.backup_service import _read_secrets_carryover  # noqa: PLC0415

                carry = _read_secrets_carryover(kwargs["keyring_path"])  # type: ignore[arg-type]
                captured_carry.update(carry)
                return SimpleNamespace(size_bytes=512, duration_seconds=0.1)

            peer_self = struct.pack("3i", 1234, os.geteuid(), os.getegid())
            monkeypatch.setattr("socket.socket.getsockopt", lambda *_a, **_k: peer_self)
            monkeypatch.setattr("deploy.standalone.entrypoint.create_backup", _fake_create_backup)
            secrets_dir.chmod(0o000)
            try:
                out_local = _rpc_call(
                    server.sock_path,
                    {"op": "scheduled_backup", "auth_token": server.auth_token},
                )
                assert out_local["status"] == "ok"
                assert captured_carry == {
                    "MASTER_KEK": kr.master_kek_b64,
                    "KB_AUTH_PEPPER": kr.auth_pepper_b64,
                }
            finally:
                secrets_dir.chmod(0o700)
    finally:
        server.stop()


def _build_test_restore_archive(
    tmp_path: Path,
    arc_path: Path,
    master_kek: bytes,
    restored_kek: str,
    restored_pep: str,
) -> None:
    from kanban.ops.backup_crypto import RawKeySource, encrypt_stream  # noqa: PLC0415
    from kanban.ops.backup_service import MANIFEST_FORMAT_VERSION, BackupManifest  # noqa: PLC0415

    archive_work = tmp_path / "arc_work"
    archive_work.mkdir()
    (archive_work / "database.pgdump").write_bytes(b"PGDMP")
    (archive_work / "attachments" / "sha256" / "aa" / "bb").mkdir(parents=True)
    (archive_work / "attachments" / "sha256" / "aa" / "bb" / "blob").write_bytes(b"hello-att")
    (archive_work / "secrets_carryover.json").write_text(
        json.dumps({"MASTER_KEK": restored_kek, "KB_AUTH_PEPPER": restored_pep}),
        encoding="utf-8",
    )

    att_sha = hashlib.sha256(
        json.dumps(
            {"sha256/aa/bb/blob": hashlib.sha256(b"hello-att").hexdigest()}, sort_keys=True
        ).encode("utf-8")
    ).hexdigest()
    manifest = BackupManifest(
        format_version=MANIFEST_FORMAT_VERSION,
        created_at="2026-01-01T00:00:00Z",
        alembic_revision="head",
        pg_server_version="16",
        sha256_pgdump=hashlib.sha256(b"PGDMP").hexdigest(),
        sha256_attachments_index=att_sha,
        includes_keyring_secrets=True,
        attachments_count=1,
    )
    (archive_work / "manifest.json").write_text(json.dumps(manifest.to_dict()), encoding="utf-8")
    tar_file = tmp_path / "arc.tar"
    with tarfile.open(tar_file, "w") as tar:
        for entry in sorted(archive_work.iterdir(), key=lambda p: p.name):
            tar.add(entry, arcname=entry.name, recursive=True)
    with tar_file.open("rb") as tf, arc_path.open("wb") as out_f:
        encrypt_stream(tf, out_f, RawKeySource(master_kek))


def test_sec_infra_001_ops_socket_restore_splits_root_and_postgres(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Restore delegates DB-only to UID postgres and restores secrets/attachments in PID-1."""
    data_dir = tmp_path / "data"
    for sub in ("attachments", "backups", "secrets"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    secrets_dir = data_dir / "secrets"
    kr_path = secrets_dir / "keyring.json"
    kr = load_or_create_keyring(kr_path)

    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    server = OpsSocketServer(run_dir=str(run_dir), keyring=kr)

    restored_kek = base64.urlsafe_b64encode(b"\x22" * 32).decode("ascii").rstrip("=")
    restored_pep = base64.urlsafe_b64encode(b"\x33" * 32).decode("ascii").rstrip("=")
    arc_path = data_dir / "backups" / "test_restore.kbbak"
    _build_test_restore_archive(tmp_path, arc_path, kr.master_kek, restored_kek, restored_pep)

    pg_restore_inputs: list[dict[str, object]] = []

    def _mock_run_as_pg_restore(
        cmd: list[str],
        *,
        timeout: float = 30.0,
        check: bool = True,
        env: dict[str, str] | None = None,
        input_data: str | None = None,
    ) -> subprocess.CompletedProcess[str]:
        _ = (timeout, check, env)
        pg_restore_inputs.append(json.loads(input_data or "{}"))
        return subprocess.CompletedProcess(
            cmd,
            0,
            stdout=json.dumps(
                {
                    "status": "ok",
                    "report": {
                        "workspaces_verified": 1,
                        "links_audited": 0,
                        "attachments_restored": 0,
                        "secrets_restored": False,
                        "duration_seconds": 0.05,
                    },
                }
            ),
            stderr="",
        )

    chown_records: list[tuple[str, int, int]] = []
    chown_follow_flags: list[tuple[str, bool]] = []
    peer_65532 = struct.pack("3i", 1234, 65532, 65532)

    def _record_chown(p: str | os.PathLike[str], u: int, g: int, **kw: object) -> None:
        chown_records.append((str(p), u, g))
        chown_follow_flags.append((str(p), bool(kw.get("follow_symlinks", True))))

    monkeypatch.setenv("KB_DATA_DIR", str(data_dir))
    monkeypatch.setenv("KB_KEYRING_PATH", str(kr_path))
    monkeypatch.setattr("os.geteuid", lambda: 0)
    monkeypatch.setattr("socket.socket.getsockopt", lambda *_a, **_k: peer_65532)
    monkeypatch.setattr("os.chown", _record_chown)
    monkeypatch.setattr("deploy.standalone.entrypoint.run_as_postgres", _mock_run_as_pg_restore)

    server.start()
    try:
        restore_out = _rpc_call(
            server.sock_path,
            {
                "op": "restore_backup",
                "archive_path": str(arc_path),
                "auth_token": server.auth_token,
                "_db_only": True,
            },
        )
    finally:
        server.stop()

    assert restore_out["status"] == "ok"
    assert pg_restore_inputs[0]["_db_only"] is True
    report = restore_out["report"]
    assert isinstance(report, dict)
    assert report["secrets_restored"] is True
    assert report["attachments_restored"] == 1
    assert (data_dir / "attachments" / "sha256" / "aa" / "bb" / "blob").read_bytes() == b"hello-att"
    reloaded_kr = json.loads(kr_path.read_text(encoding="utf-8"))
    assert reloaded_kr["MASTER_KEK"] == restored_kek
    assert reloaded_kr["KB_AUTH_PEPPER"] == restored_pep
    assert (str(kr_path), 0, 0) in chown_records
    assert (str(secrets_dir), 0, 0) in chown_records
    data_dir_flags = [
        flag
        for path_str, flag in chown_follow_flags
        if path_str.startswith(str(data_dir)) and "kb_restore_root_" not in path_str
    ]
    assert data_dir_flags
    assert all(flag is False for flag in data_dir_flags)


def test_sec_infra_001_keyring_and_entrypoint_edge_error_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Exercise ensure_attachments_dir symlink rejection and keyring OSError inspection guards."""
    att_sym = tmp_path / "att_sym"
    att_sym.symlink_to(tmp_path)
    monkeypatch.setenv("KANBAN_ATTACHMENT_DIR", str(att_sym))
    with pytest.raises(OSError, match="must not be a symlink"):
        ensure_attachments_dir(tmp_path)

    kr_file = tmp_path / "uninspectable" / "keyring.json"
    monkeypatch.setattr(
        Path,
        "exists",
        lambda self: (
            (_ for _ in ()).throw(PermissionError("denied"))
            if self == kr_file
            else Path.is_dir(self) or Path.is_file(self)
        ),
    )
    with pytest.raises(KeyringError, match="cannot be inspected safely"):
        load_or_create_keyring(kr_file)


def test_sec_infra_001_ops_socket_security_guards_and_stdin_limits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify OpsSocketServer start, peer UID, token, payload limits, and pg_dump_raw."""
    monkeypatch.setattr("sys.stdin", io.StringIO("x" * (MAX_OPS_PAYLOAD_SIZE + 1)))
    assert execute_privileged_op() == 1
    monkeypatch.setattr("sys.stdin", io.StringIO("[1, 2, 3]"))
    assert execute_privileged_op() == 1

    sym_dir = tmp_path / "sym_sock_dir"
    sym_dir.mkdir()
    (sym_dir / ".kb_ops.sock").symlink_to(tmp_path / "missing")
    with pytest.raises(OSError, match="must not be a symlink"):
        OpsSocketServer(run_dir=str(sym_dir)).start()

    bad_mode_dir = tmp_path / "bad_mode_sock"
    with monkeypatch.context() as mp:
        mp.setattr("os.chmod", lambda *_a, **_k: None)
        with pytest.raises(OSError, match="Ops socket permissions must be 0660"):
            OpsSocketServer(run_dir=str(bad_mode_dir)).start()

    kr = load_or_create_keyring(tmp_path / "kr_guards" / "keyring.json")
    server = OpsSocketServer(run_dir=str(tmp_path / "sock_guards"), keyring=kr)
    monkeypatch.setattr("os.geteuid", lambda: 1000)
    peer_self = struct.pack("3i", 1234, 1000, 1000)
    monkeypatch.setattr("socket.socket.getsockopt", lambda *_a, **_k: peer_self)
    server.start()
    try:
        bad_tok = _rpc_call(server.sock_path, {"op": "pg_dump_raw", "auth_token": "wrong"})
        assert bad_tok["error_type"] == "PermissionError"
        bad_path = _rpc_call(
            server.sock_path,
            {"op": "scheduled_backup", "auth_token": server.auth_token, "backup_dir": "/tmp"},
        )
        assert bad_path["error_type"] == "ValueError"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
            cli.connect(str(server.sock_path))
            cli.sendall(b"[1, 2]\n")
            resp_list = json.loads(cli.recv(4096).decode("utf-8"))
            assert resp_list["error_type"] == "TypeError"
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cli:
            cli.connect(str(server.sock_path))
            cli.sendall(b"a" * (MAX_OPS_PAYLOAD_SIZE + 1))
            resp_big = json.loads(cli.recv(4096).decode("utf-8"))
            assert resp_big["error_type"] == "ValueError"
        monkeypatch.setattr(
            "deploy.standalone.entrypoint.subprocess.run",
            lambda *_a, **_k: SimpleNamespace(stdout=b"DUMP", returncode=0),
        )
        dump_ok = _rpc_call(
            server.sock_path,
            {"op": "pg_dump_raw", "auth_token": server.auth_token},
        )
        assert dump_ok["status"] == "ok"
        monkeypatch.setattr("os.geteuid", lambda: 0)
        monkeypatch.setattr(
            "socket.socket.getsockopt", lambda *_a, **_k: struct.pack("3i", 1, 9999, 9999)
        )
        bad_uid = _rpc_call(
            server.sock_path,
            {"op": "pg_dump_raw", "auth_token": server.auth_token},
        )
        assert bad_uid["error_type"] == "PermissionError"
    finally:
        server.stop()


def test_sec_infra_001_restore_param_validation_and_db_only_mode(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify restore archive validation (symlink, restricted prefix, missing) and _db_only."""
    real_arc = tmp_path / "real.kbbak"
    real_arc.write_bytes(b"KBBAK")
    sym_arc = tmp_path / "sym.kbbak"
    sym_arc.symlink_to(real_arc)
    assert (
        execute_privileged_op(json.dumps({"op": "restore_backup", "archive_path": str(sym_arc)}))
        == 1
    )
    assert (
        execute_privileged_op(json.dumps({"op": "restore_backup", "archive_path": "/etc/passwd"}))
        == 1
    )
    assert (
        execute_privileged_op(
            json.dumps({"op": "restore_backup", "archive_path": str(tmp_path / "missing.kbbak")})
        )
        == 1
    )

    captured_restore: dict[str, object] = {}

    def _fake_restore(**kwargs: object) -> SimpleNamespace:
        captured_restore.update(kwargs)
        return SimpleNamespace(
            workspaces_verified=1,
            links_audited=0,
            attachments_restored=0,
            secrets_restored=False,
            duration_seconds=0.01,
        )

    monkeypatch.setattr("deploy.standalone.entrypoint.restore_backup", _fake_restore)
    rc = execute_privileged_op(
        json.dumps(
            {
                "op": "restore_backup",
                "archive_path": str(real_arc),
                "passphrase": "pw",
                "_db_only": True,
                "run_dir": str(tmp_path),
            }
        )
    )
    assert rc == 0
    assert captured_restore["target_keyring_path"] is None
    assert captured_restore["restore_attachments_dir"] is None


def test_sec_infra_001_entrypoint_rejects_symlinks_and_writable_data_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Entrypoint rejects symlinked subdirs and exits 78 if data/secrets fail 0:0 check as root."""
    real_target = tmp_path / "real_target"
    real_target.mkdir()

    # 1. Symlinked attachments / backups / imports / git-mirrors / data_dir rejected with exit 78
    for sub in ("backups", "git-mirrors", "imports", "attachments"):
        d = tmp_path / f"case_{sub}"
        d.mkdir()
        (d / sub).symlink_to(real_target)
        monkeypatch.setattr("os.getuid", lambda: 0)
        monkeypatch.setenv("KB_PGDATA_DIR", str(d / "pgdata"))
        monkeypatch.delenv("DATABASE_URL", raising=False)
        monkeypatch.delenv("KANBAN_ATTACHMENT_DIR", raising=False)
        assert entrypoint_main([]) == 78
        assert "must not be a symlink" in capsys.readouterr().err

    # 2. When os.geteuid() == 0 and data_dir chown/chmod fails leaving writable mode, exit 78
    d_err = tmp_path / "chown_err"
    d_err.mkdir(mode=0o777)
    d_err.chmod(0o777)
    with monkeypatch.context() as mp:
        mp.setattr("os.getuid", lambda: 0)
        mp.setattr("os.geteuid", lambda: 0)
        mp.setattr(
            "shutil.chown", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("denied"))
        )
        mp.setattr(
            Path, "chmod", lambda *_a, **_k: (_ for _ in ()).throw(PermissionError("chmod denied"))
        )
        mp.setenv("KB_PGDATA_DIR", str(d_err / "pgdata"))
        assert entrypoint_main([]) == 78
        assert "KEYRING_INVALID" in capsys.readouterr().err

    # 3. When os.geteuid() == 0 and lstat reports UID 65532 on data_dir, fail closed with exit 78
    d_bad_uid = tmp_path / "bad_uid"
    monkeypatch.setattr("os.getuid", lambda: 0)
    monkeypatch.setattr("os.geteuid", lambda: 0)
    monkeypatch.setattr("shutil.chown", lambda *_a, **_k: None)
    orig_lstat = Path.lstat
    monkeypatch.setattr(
        Path,
        "lstat",
        lambda self: (
            SimpleNamespace(st_mode=stat.S_IFDIR | 0o755, st_uid=65532, st_gid=0, st_size=0)
            if self == d_bad_uid
            else orig_lstat(self)
        ),
    )
    monkeypatch.setenv("KB_PGDATA_DIR", str(d_bad_uid / "pgdata"))
    assert entrypoint_main([]) == 78
    assert "non-65532-writable check" in capsys.readouterr().err


def _mock_pg_restore_ok(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        cmd,
        0,
        stdout=json.dumps(
            {
                "status": "ok",
                "report": {
                    "workspaces_verified": 1,
                    "links_audited": 0,
                    "attachments_restored": 0,
                    "secrets_restored": False,
                    "duration_seconds": 0.01,
                },
            }
        ),
        stderr="",
    )


def test_sec_infra_001_restore_rejects_symlinks_in_attachments_tree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CWE-59: Symlinks in attachments/ fail closed with secrets/keyring.json untouched."""
    from deploy.standalone.entrypoint import _restore_files_as_root  # noqa: PLC0415

    data_dir = tmp_path / "data"
    for sub in ("attachments", "backups", "secrets"):
        (data_dir / sub).mkdir(parents=True, exist_ok=True)
    kr_path = data_dir / "secrets" / "keyring.json"
    kr = load_or_create_keyring(kr_path)
    original_kr_bytes = kr_path.read_bytes()

    restored_kek = base64.urlsafe_b64encode(b"\x44" * 32).decode("ascii").rstrip("=")
    restored_pep = base64.urlsafe_b64encode(b"\x55" * 32).decode("ascii").rstrip("=")
    arc_path = data_dir / "backups" / "exploit_restore.kbbak"
    _build_test_restore_archive(tmp_path, arc_path, kr.master_kek, restored_kek, restored_pep)

    run_dir = tmp_path / "run"
    run_dir.mkdir(parents=True)
    server = OpsSocketServer(run_dir=str(run_dir), keyring=kr)

    peer_65532 = struct.pack("3i", 1234, 65532, 65532)
    monkeypatch.setenv("KB_DATA_DIR", str(data_dir))
    monkeypatch.setenv("KB_KEYRING_PATH", str(kr_path))
    monkeypatch.setattr("os.geteuid", lambda: 0)
    monkeypatch.setattr("os.chown", lambda *_a, **_k: None)
    monkeypatch.setattr("socket.socket.getsockopt", lambda *_a, **_k: peer_65532)
    monkeypatch.setattr("deploy.standalone.entrypoint.run_as_postgres", _mock_pg_restore_ok)

    # 1. Top-level file symlink inside attachments/ pointing to secrets/keyring.json
    att_dir = data_dir / "attachments"
    top_sym = att_dir / "evil_top_link"
    top_sym.symlink_to(kr_path)

    server.start()
    try:
        out_top = _rpc_call(
            server.sock_path,
            {
                "op": "restore_backup",
                "archive_path": str(arc_path),
                "auth_token": server.auth_token,
            },
        )
        assert out_top["status"] == "error"
        assert out_top["error_type"] == "RestoreError"
        assert "symlinked attachment path" in str(out_top["message"])
        assert kr_path.read_bytes() == original_kr_bytes

        # 2. Nested subdir symlink inside attachments/sha256/aa/bb/blob -> secrets/keyring.json
        top_sym.unlink()
        nested_dir = att_dir / "sha256" / "aa" / "bb"
        nested_dir.mkdir(parents=True)
        (nested_dir / "blob").symlink_to(kr_path)

        out_nested = _rpc_call(
            server.sock_path,
            {
                "op": "restore_backup",
                "archive_path": str(arc_path),
                "auth_token": server.auth_token,
            },
        )
        assert out_nested["status"] == "error"
        assert out_nested["error_type"] == "RestoreError"
        assert kr_path.read_bytes() == original_kr_bytes
    finally:
        server.stop()

    with pytest.raises(Exception, match="symlinked attachment path"):
        _restore_files_as_root({"archive_path": str(arc_path)})
    assert kr_path.read_bytes() == original_kr_bytes


def test_sec_infra_001_chown_nofollow_and_secrets_symlink_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CWE-59: chown uses follow_symlinks=False and _restore_secrets rejects symlinks."""
    from deploy.standalone.entrypoint import _chown_attachments_tree  # noqa: PLC0415
    from kanban.ops.backup_service import (  # noqa: PLC0415
        RestoreError,
        _restore_attachments,
        _restore_secrets,
    )

    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    kr_path = secrets_dir / "keyring.json"
    load_or_create_keyring(kr_path)
    original_kr_bytes = kr_path.read_bytes()

    att_dir = tmp_path / "attachments"
    nested_dir = att_dir / "sha256" / "aa"
    nested_dir.mkdir(parents=True)
    nested_sym = nested_dir / "blob"
    nested_sym.symlink_to(kr_path)

    chown_calls: list[tuple[str, int, int, bool | None]] = []
    monkeypatch.setattr(
        "os.chown",
        lambda p, u, g, **kw: chown_calls.append((str(p), u, g, kw.get("follow_symlinks"))),
    )
    _chown_attachments_tree(att_dir)
    assert all(p not in (str(nested_sym), str(kr_path)) for p, _, _, _ in chown_calls)
    assert chown_calls
    assert all(follow is False for _, _, _, follow in chown_calls)
    monkeypatch.undo()

    nested_sym.unlink()
    nested_dir.rmdir()
    nested_dir.symlink_to(secrets_dir)
    extract_src = tmp_path / "extract_src"
    (extract_src / "attachments" / "sha256" / "aa" / "bb").mkdir(parents=True)
    (extract_src / "attachments" / "sha256" / "aa" / "bb" / "blob").write_bytes(b"x")
    with pytest.raises(RestoreError, match="symlinked attachment path"):
        _restore_attachments(extract_src, att_dir)
    assert kr_path.read_bytes() == original_kr_bytes

    sym_dest = tmp_path / "sym_att_dest"
    sym_dest.symlink_to(secrets_dir)
    with pytest.raises(RestoreError, match="symlinked attachment path"):
        _restore_attachments(extract_src, sym_dest)

    (extract_src / "secrets_carryover.json").write_text(
        json.dumps(
            {
                "MASTER_KEK": base64.urlsafe_b64encode(b"\x44" * 32).decode("ascii").rstrip("="),
                "KB_AUTH_PEPPER": base64.urlsafe_b64encode(b"\x55" * 32)
                .decode("ascii")
                .rstrip("="),
            }
        ),
        encoding="utf-8",
    )
    sym_kr = tmp_path / "sym_kr.json"
    sym_kr.symlink_to(kr_path)
    with pytest.raises(RestoreError, match="symlinked path"):
        _restore_secrets(extract_src, sym_kr)
    assert kr_path.read_bytes() == original_kr_bytes

    sym_kr_dir = tmp_path / "sym_kr_dir"
    sym_kr_dir.symlink_to(secrets_dir)
    with pytest.raises(RestoreError, match="symlinked path"):
        _restore_secrets(extract_src, sym_kr_dir / "keyring.json")
    assert kr_path.read_bytes() == original_kr_bytes


def test_sec_infra_001_restore_edge_eloop_and_nondir_guards(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CWE-59: Cover ELOOP, non-dir intermediate, and symlinked keyring guards."""
    from deploy.standalone.entrypoint import (  # noqa: PLC0415
        _chown_attachments_tree,
        _restore_files_as_root,
    )
    from kanban.ops.backup_service import (  # noqa: PLC0415
        RestoreError,
        _copy_attachment_nofollow,
        _ensure_real_attachment_parent_dirs,
        _restore_attachments,
        _write_keyring_atomic,
    )

    sym_dest = tmp_path / "sym_att_dest"
    sym_dest.symlink_to(tmp_path)
    _chown_attachments_tree(tmp_path / "does_not_exist")
    _chown_attachments_tree(sym_dest)

    extract_src = tmp_path / "extract_src"
    (extract_src / "attachments" / "sha256" / "aa" / "bb").mkdir(parents=True)
    (extract_src / "attachments" / "sha256" / "aa" / "bb" / "blob").write_bytes(b"x")

    nondir_att = tmp_path / "nondir_att"
    (nondir_att / "sha256").mkdir(parents=True)
    (nondir_att / "sha256" / "aa").write_text("file-not-dir", encoding="utf-8")
    with pytest.raises(RestoreError, match="non-directory attachment path"):
        _restore_attachments(extract_src, nondir_att)

    sym_parent_att = tmp_path / "sym_parent_att"
    (sym_parent_att / "sha256").mkdir(parents=True)
    (sym_parent_att / "sha256" / "aa").symlink_to(tmp_path)
    with pytest.raises(RestoreError, match="symlinked attachment path"):
        _ensure_real_attachment_parent_dirs(sym_parent_att, Path("sha256/aa/bb/blob"))

    race_target_kr = tmp_path / "race_target_kr.json"
    race_target_kr.symlink_to(tmp_path / "missing.json")
    with pytest.raises(RestoreError, match="symlinked path"):
        _write_keyring_atomic(race_target_kr, b"{}")
    assert not list(tmp_path.glob(".race_target_kr.json.*.tmp"))

    orig_open = os.open
    with monkeypatch.context() as mp:
        mp.setattr(
            "os.open",
            lambda p, f, *a: (
                (_ for _ in ()).throw(OSError(errno.ELOOP, "eloop"))
                if str(p).endswith("eloop_target")
                else orig_open(p, f, *a)
            ),
        )
        with pytest.raises(RestoreError, match="symlinked attachment path"):
            _copy_attachment_nofollow(
                extract_src / "attachments" / "sha256" / "aa" / "bb" / "blob",
                tmp_path / "eloop_target",
            )

    sym_kr = tmp_path / "sym_kr.json"
    sym_kr.symlink_to(tmp_path / "missing.json")
    with monkeypatch.context() as mp:
        arc_ok = tmp_path / "ok.kbbak"
        arc_ok.write_bytes(b"KBBAK")
        mp.setenv("KB_KEYRING_PATH", str(sym_kr))
        with pytest.raises(RestoreError, match="symlinked path"):
            _restore_files_as_root({"archive_path": str(arc_ok), "passphrase": "pw"})


def test_sec_infra_001_backup_index_attachments_rejects_symlinks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CWE-59: Backup attachment indexing rejects symlinks and opens sources with O_NOFOLLOW."""
    from kanban.ops.backup_service import (  # noqa: PLC0415
        BackupError,
        _copy_and_hash_attachment_nofollow,
        _index_attachments,
    )

    secret_file = tmp_path / "pgdata_secret"
    secret_file.write_text("POSTGRES_SECRET", encoding="utf-8")

    # 1. Symlinked attachments_dir root rejected
    sym_att_root = tmp_path / "sym_att_root"
    sym_att_root.symlink_to(tmp_path)
    with pytest.raises(BackupError, match="Refusing to archive symlinked attachment path"):
        _index_attachments(sym_att_root, tmp_path / "work1")

    # 2. Top-level symlink inside attachments_dir rejected
    att_dir = tmp_path / "attachments"
    att_dir.mkdir()
    top_link = att_dir / "leak"
    top_link.symlink_to(secret_file)
    with pytest.raises(BackupError, match="Refusing to archive symlinked attachment path"):
        _index_attachments(att_dir, tmp_path / "work2")
    top_link.unlink()

    # 3. Nested symlinked subdirectory and nested symlinked file rejected
    nested = att_dir / "sha256" / "aa"
    nested.mkdir(parents=True)
    nested_link = nested / "bb"
    nested_link.symlink_to(tmp_path)
    with pytest.raises(BackupError, match="Refusing to archive symlinked attachment path"):
        _index_attachments(att_dir, tmp_path / "work3")
    nested_link.unlink()
    nested_file_link = nested / "secret_blob"
    nested_file_link.symlink_to(secret_file)
    with pytest.raises(BackupError, match="Refusing to archive symlinked attachment path"):
        _index_attachments(att_dir, tmp_path / "work4")
    nested_file_link.unlink()

    # 4. Direct _copy_and_hash_attachment_nofollow rejects symlinks and ELOOP
    with pytest.raises(BackupError, match="Refusing to archive symlinked attachment path"):
        _copy_and_hash_attachment_nofollow(sym_att_root, tmp_path / "out_sym")
    orig_open = os.open
    with monkeypatch.context() as mp:
        mp.setattr(
            "os.open",
            lambda p, f, *a: (
                (_ for _ in ()).throw(OSError(errno.ELOOP, "eloop"))
                if str(p).endswith("eloop_src")
                else orig_open(p, f, *a)
            ),
        )
        with pytest.raises(BackupError, match="Refusing to archive symlinked attachment path"):
            _copy_and_hash_attachment_nofollow(tmp_path / "eloop_src", tmp_path / "out_eloop")


def test_sec_infra_001_standalone_custom_keyring_parent_hardened(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """STOR-06: Standalone hardens custom keyring_path.parent != secrets_dir to 0:0 mode 0700."""
    from deploy.standalone.entrypoint import _init_and_harden_standalone_dirs  # noqa: PLC0415

    data_dir = tmp_path / "custom_data"
    custom_secrets = tmp_path / "custom_secrets"
    custom_kr = custom_secrets / "keyring.json"
    chown_calls: list[tuple[str, int | str, int | str]] = []
    chmod_calls: list[tuple[str, int]] = []
    orig_chmod = Path.chmod
    orig_is_dir = Path.is_dir
    orig_mkdir = Path.mkdir

    monkeypatch.setattr("os.getuid", lambda: 0)
    monkeypatch.setattr(
        "shutil.chown",
        lambda p, user, group: chown_calls.append((p, user, group)),
    )

    def _record_chmod(self: Path, mode: int) -> None:
        chmod_calls.append((str(self), mode))
        orig_chmod(self, mode)

    monkeypatch.setattr(Path, "chmod", _record_chmod)
    monkeypatch.setattr(
        Path,
        "is_dir",
        lambda self: True if str(self) == "/run/kanban" else orig_is_dir(self),
    )
    monkeypatch.setattr(
        Path,
        "mkdir",
        lambda self, *a, **kw: None if str(self) == "/run/kanban" else orig_mkdir(self, *a, **kw),
    )
    monkeypatch.delenv("KANBAN_ATTACHMENT_DIR", raising=False)
    monkeypatch.delenv("KANBAN_ATTACHMENTS_DIR", raising=False)
    monkeypatch.delenv("KB_ATTACHMENT_DIR", raising=False)

    assert _init_and_harden_standalone_dirs(data_dir, custom_kr) is True
    assert (str(custom_secrets), 0, 0) in chown_calls
    assert (str(custom_secrets), 0o700) in chmod_calls
    assert stat.S_IMODE(custom_secrets.stat().st_mode) == 0o700


def test_sec_infra_001_standalone_keyring_handoff_past_eacces(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """STOR-06: build_child_env + load_key_material works when secrets/ raises EACCES."""
    from deploy.standalone.entrypoint import build_child_env  # noqa: PLC0415
    from kanban.security.keys import KeyMaterialError, load_key_material  # noqa: PLC0415

    custom_secrets = tmp_path / "custom_secrets"
    custom_kr = custom_secrets / "keyring.json"
    kr = load_or_create_keyring(custom_kr)
    orig_open = os.open

    for env_var in ("KANBAN_KEYRING_FILE", "KB_KEYRING_PATH"):
        for k in (
            "KANBAN_KEYRING_FILE",
            "KB_KEYRING_PATH",
            "KANBAN_MASTER_KEK",
            "KB_MASTER_KEK_B64",
            "KANBAN_AUTH_PEPPER",
            "KB_AUTH_PEPPER_B64",
            "KANBAN_SESSION_HMAC_KEY",
            "KB_SESSION_HMAC_KEY_B64",
            "KB_DEPLOYMENT_MODE",
        ):
            monkeypatch.delenv(k, raising=False)

        monkeypatch.setenv(env_var, str(custom_kr))
        child_env = build_child_env(keyring=kr, run_dir=str(tmp_path / "run"))
        assert child_env[env_var] == str(custom_kr)
        assert child_env["KB_DEPLOYMENT_MODE"] == "standalone"
        for k, v in child_env.items():
            monkeypatch.setenv(k, v)

        if os.geteuid() != 0:
            custom_secrets.chmod(0o000)
            try:
                km = load_key_material()
                assert km.master_kek == kr.master_kek
                assert km.auth_pepper == kr.auth_pepper
                assert km.session_hmac_key == kr.session_hmac_key
            finally:
                custom_secrets.chmod(0o700)

        def _eacces_on_keyring(
            path: str | bytes | os.PathLike[str],
            flags: int,
            mode: int | None = None,
            *,
            dir_fd: int | None = None,
        ) -> int:
            if os.fspath(path) in (str(custom_kr), custom_kr.name):
                raise PermissionError(errno.EACCES, "EACCES")
            if mode is None:
                return orig_open(path, flags, dir_fd=dir_fd)
            return orig_open(path, flags, mode, dir_fd=dir_fd)

        with monkeypatch.context() as mp:
            mp.setattr("os.open", _eacces_on_keyring)
            km_sim = load_key_material()
            assert km_sim.master_kek == kr.master_kek
            assert km_sim.auth_pepper == kr.auth_pepper
            assert km_sim.session_hmac_key == kr.session_hmac_key

            mp.setenv("KB_DEPLOYMENT_MODE", "production")
            with pytest.raises(KeyMaterialError, match="Failed to inspect keyring file"):
                load_key_material()
            with pytest.raises(KeyMaterialError, match="Failed to inspect keyring file"):
                load_key_material(keyring_file=custom_kr)


def test_sec_infra_001_keys_oserror_wrapped_as_key_material_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify file and parent inspection OSErrors raise KeyMaterialError in keys.py."""
    from kanban.security.keys import (  # noqa: PLC0415
        KeyMaterialError,
        validate_keyring_file_permissions,
    )

    custom_secrets = tmp_path / "custom_secrets"
    custom_kr = custom_secrets / "keyring.json"
    load_or_create_keyring(custom_kr)
    orig_open = os.open

    def _open_deny_file(
        path: str | bytes | os.PathLike[str],
        flags: int,
        mode: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if os.fspath(path) in (str(custom_kr), custom_kr.name):
            err_msg = "open denied"
            raise PermissionError(errno.EACCES, err_msg)
        if mode is None:
            return orig_open(path, flags, dir_fd=dir_fd)
        return orig_open(path, flags, mode, dir_fd=dir_fd)

    with monkeypatch.context() as mp:
        mp.setattr("os.open", _open_deny_file)
        with pytest.raises(KeyMaterialError, match="Failed to inspect keyring file"):
            validate_keyring_file_permissions(custom_kr)

    def _open_deny_parent(
        path: str | bytes | os.PathLike[str],
        flags: int,
        mode: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        if os.fspath(path) in (str(custom_secrets), custom_secrets.name):
            err_msg = "parent denied"
            raise PermissionError(errno.EACCES, err_msg)
        if mode is None:
            return orig_open(path, flags, dir_fd=dir_fd)
        return orig_open(path, flags, mode, dir_fd=dir_fd)

    with monkeypatch.context() as mp:
        mp.setattr("os.open", _open_deny_parent)
        with pytest.raises(KeyMaterialError, match="Failed to inspect keyring parent directory"):
            validate_keyring_file_permissions(custom_kr)


def _apply_unreadable_keyring_patches(
    mp: pytest.MonkeyPatch,
    data_dir: Path,
    secrets_dir: Path,
    kr_path: Path,
) -> None:
    """Simulate EACCES on secrets_dir and kr_path when running as root (uid == 0)."""
    orig_exists = Path.exists
    orig_open = os.open
    data_st = data_dir.stat()
    secrets_st = secrets_dir.stat()
    data_id = (data_st.st_dev, data_st.st_ino)
    secrets_id = (secrets_st.st_dev, secrets_st.st_ino)

    def _guarded_open(
        path: str | bytes | os.PathLike[str] | os.PathLike[bytes],
        flags: int,
        mode: int | None = None,
        *,
        dir_fd: int | None = None,
    ) -> int:
        raw = os.fspath(path)
        name = raw.decode() if isinstance(raw, bytes) else raw
        if dir_fd is None:
            if Path(name) in (secrets_dir, kr_path):
                raise PermissionError(errno.EACCES, "EACCES")
            return orig_open(path, flags) if mode is None else orig_open(path, flags, mode)
        fd_st = os.fstat(dir_fd)
        fd_id = (fd_st.st_dev, fd_st.st_ino)
        if (fd_id == data_id and name == secrets_dir.name) or (
            fd_id == secrets_id and name == kr_path.name
        ):
            raise PermissionError(errno.EACCES, "EACCES")
        if mode is None:
            return orig_open(path, flags, dir_fd=dir_fd)
        return orig_open(path, flags, mode, dir_fd=dir_fd)

    mp.setattr(
        Path,
        "exists",
        lambda self: (
            (_ for _ in ()).throw(PermissionError(errno.EACCES, "EACCES"))
            if self in (secrets_dir, kr_path)
            else orig_exists(self)
        ),
    )
    mp.setattr(os, "open", _guarded_open)


@pytest.mark.asyncio
async def test_sec_infra_001_llms_skills_unreadable_secrets_no_500(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """STOR-06/llms_txt: Unreadable 0000 secrets/ returns deterministic 503/200, never 500."""
    import httpx  # noqa: PLC0415

    from kanban.app import create_app  # noqa: PLC0415
    from kanban.ops.llms_txt import clear_skill_signature_cache  # noqa: PLC0415
    from kanban.settings import Settings  # noqa: PLC0415

    for var in (
        "KANBAN_KEYRING_FILE",
        "KB_KEYRING_PATH",
        "KANBAN_MASTER_KEK",
        "KB_MASTER_KEK_B64",
        "KANBAN_AUTH_PEPPER",
        "KB_AUTH_PEPPER_B64",
        "KANBAN_SESSION_HMAC_KEY",
        "KB_SESSION_HMAC_KEY_B64",
        "KB_DEPLOYMENT_MODE",
        "KANBAN_DEPLOYMENT_MODE",
    ):
        monkeypatch.delenv(var, raising=False)
    clear_skill_signature_cache()

    data_dir = tmp_path / "llms_data"
    secrets_dir = data_dir / "secrets"
    secrets_dir.mkdir(parents=True)
    kr_path = secrets_dir / "keyring.json"
    load_or_create_keyring(kr_path)

    async def _exercise_routes() -> None:
        # 1. Fail-closed standalone with default data_dir/secrets/keyring.json (not explicit)
        for sa_settings in (
            Settings(deployment_mode="standalone", data_dir=data_dir),
            Settings(deployment_mode="standalone", keyring_path=kr_path),
        ):
            clear_skill_signature_cache()
            sa_app = create_app(sa_settings)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=sa_app),
                base_url="http://testserver",
            ) as client:
                for route in (
                    "/api/v1/system/skills",
                    "/llms-skills",
                    "/llms-skills/kanban-ticket.md",
                ):
                    res = await client.get(route)
                    assert res.status_code == 503
                    assert res.json()["code"] == "SIGNING_KEY_UNAVAILABLE"

        # 2. Explicit test deployment_mode safely falls back to ephemeral key (HTTP 200)
        from types import SimpleNamespace  # noqa: PLC0415

        clear_skill_signature_cache()
        dev_app = create_app(Settings(data_dir=data_dir))
        dev_app.state.settings = SimpleNamespace(deployment_mode="test", data_dir=data_dir)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=dev_app),
            base_url="http://testserver",
        ) as client:
            res_ok = await client.get("/llms-skills/kanban-ticket.md")
            assert res_ok.status_code == 200

    if os.geteuid() != 0:
        secrets_dir.chmod(0o000)
        try:
            await _exercise_routes()
        finally:
            secrets_dir.chmod(0o700)
    else:
        with monkeypatch.context() as mp:
            _apply_unreadable_keyring_patches(mp, data_dir, secrets_dir, kr_path)
            await _exercise_routes()


def test_sec_infra_001_backup_carryover_rejects_symlinked_keyring(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """CWE-59: _load_keyring_secrets_strict rejects symlinks and opens with O_NOFOLLOW."""
    from kanban.ops.backup_service import (  # noqa: PLC0415
        BackupError,
        _load_keyring_secrets_strict,
    )

    real_kr = tmp_path / "real_keyring.json"
    real_kr.write_text('{"MASTER_KEK": "k", "KB_AUTH_PEPPER": "p"}', encoding="utf-8")

    sym_kr = tmp_path / "sym_keyring.json"
    sym_kr.symlink_to(real_kr)
    with pytest.raises(BackupError, match="path must not be a symlink"):
        _load_keyring_secrets_strict(sym_kr, None, None)

    broken_sym = tmp_path / "broken_keyring.json"
    broken_sym.symlink_to(tmp_path / "nonexistent.json")
    with pytest.raises(BackupError, match="path must not be a symlink"):
        _load_keyring_secrets_strict(broken_sym, None, None)

    dir_kr = tmp_path / "dir_keyring"
    dir_kr.mkdir()
    assert _load_keyring_secrets_strict(dir_kr, "mk", "pp") == ("mk", "pp")

    orig_open = os.open
    with monkeypatch.context() as mp:
        mp.setattr(
            "os.open",
            lambda p, f, *a: (
                (_ for _ in ()).throw(OSError(errno.ELOOP, "eloop"))
                if str(p) == str(real_kr)
                else orig_open(p, f, *a)
            ),
        )
        with pytest.raises(BackupError, match="path must not be a symlink"):
            _load_keyring_secrets_strict(real_kr, None, None)


def test_kan905_caddyfile_edge_parity() -> None:
    """KAN-905: Verify Caddyfile routes /robots.txt, /openapi.json, /.env, 404, robots tag."""
    import re  # noqa: PLC0415

    caddy_text = (Path(__file__).resolve().parents[2] / "deploy" / "caddy" / "Caddyfile").read_text(
        encoding="utf-8"
    )
    active = "\n".join(line for line in caddy_text.splitlines() if not line.strip().startswith("#"))

    for route_prefix in ("/robots.txt", "/openapi.json", "/.env"):
        block_match = re.search(
            rf"handle\s+{re.escape(route_prefix)}\s*\{{[^}}]*reverse_proxy\s+kanban-api:8000\s*\{{[^}}]*import\s+strip_internal_headers[^}}]*\}}[^}}]*\}}",
            active,
            re.DOTALL,
        )
        assert block_match is not None, f"Missing handle {route_prefix} -> kanban-api:8000"

    dot_idx = active.find("@dot_or_encoded_traversal")
    spa_idx = active.find("root * /srv/www")
    env_idx = active.find("handle /.env")
    robots_idx = active.find("handle /robots.txt")
    openapi_idx = active.find("handle /openapi.json")
    assert env_idx != -1
    assert robots_idx != -1
    assert openapi_idx != -1
    assert dot_idx != -1
    assert spa_idx != -1
    assert env_idx < dot_idx < spa_idx
    assert robots_idx < dot_idx
    assert openapi_idx < dot_idx
    dot_match = re.search(
        r"@dot_or_encoded_traversal\s+path_regexp\s+"
        r"(\(\?i\)\(/\\.\|%\(\?:25\)\*\(\?:2e\|2f\|5c\|00\)\))\s+"
        r"handle\s+@dot_or_encoded_traversal\s*\{\s*respond\s+404\s*\}",
        active,
        re.DOTALL,
    )
    assert dot_match is not None
    edge_regex = re.compile(dot_match.group(1))
    for blocked_path in (
        "/.git/HEAD",
        "/%2egit/HEAD",
        "/%252egit/HEAD",
        "/%25252egit/HEAD",
        "/assets/%25252f..%25252findex.html",
        "/assets/%25255csecret",
        "/%252500index",
    ):
        assert edge_regex.search(blocked_path) is not None, f"Caddy missed {blocked_path}"
    for safe_path in ("/assets/app.js", "/projects/KAN-905", "/"):
        assert edge_regex.search(safe_path) is None, f"Caddy falsely blocked {safe_path}"

    mcp_match = re.search(r"handle\s+@mcp\s*\{([^}]*)\}", active, re.DOTALL)
    assert mcp_match is not None
    assert 'header X-Robots-Tag "noindex, nofollow"' in mcp_match.group(1)

    mtls_section = active[active.index(":8444 {") :]
    assert 'X-Robots-Tag "noindex, nofollow"' in mtls_section
