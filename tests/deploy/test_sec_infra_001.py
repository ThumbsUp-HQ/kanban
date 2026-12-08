# Copyright 2026 Kanban Platform Contributors
# Apache-2.0 License. See LICENSE for details.
"""Security regression & contract tests for KAN-700 (SEC-INFRA-001).

Covers CWE-732 closure for standalone keyring parent directory ownership (0:0, 0700),
non-writable /var/lib/kanban/data against directory-swap attacks, O_NOFOLLOW + fstat()
symlink rejection, entrypoint enforcement, and full non-regression across modes.
"""

from __future__ import annotations

import errno
import os
import re
import stat
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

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
    monkeypatch.setattr(
        Path,
        "chmod",
        lambda self, mode: (chmod_calls.append((str(self), mode)), orig_chmod(self, mode))[0],
    )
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
    monkeypatch.setattr(
        "os.execve",
        lambda p, a, e: (
            recorded_exec.append((p, a, e)),
            (_ for _ in ()).throw(SystemExit(0)),
        ),
    )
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
        Path,
        "chmod",
        lambda _self, _mode: (_ for _ in ()).throw(OSError("denied")),
    )
    with pytest.raises(KeyringError, match="must have mode 0700"):
        load_or_create_keyring(bad_dir / "keyring.json")


def test_sec_infra_001_unreadable_root_secrets_dir_no_eacces_crash_for_app_uid(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Unmocked kernel EACCES on 0700 root secrets/ does not crash audit or backup."""
    if os.geteuid() == 0:
        pytest.skip("Kernel EACCES directory traversal denial requires non-root UID")

    from kanban.ops.backup_service import _read_secrets_carryover  # noqa: PLC0415
    from kanban.ops.storage_audit import audit_storage_persistence  # noqa: PLC0415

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
        findings = audit_storage_persistence(force=True)
        assert isinstance(findings, list)

        # 2. Scheduled/direct backup secrets carryover with env keys set succeeds silently
        monkeypatch.setenv("KB_MASTER_KEK_B64", "env_kek_b64")
        monkeypatch.setenv("KB_AUTH_PEPPER_B64", "env_pep_b64")
        carry_env = _read_secrets_carryover(keyring_path)
        assert carry_env == {"MASTER_KEK": "env_kek_b64", "KB_AUTH_PEPPER": "env_pep_b64"}

        # 3. Even without env keys, _read_secrets_carryover degrades gracefully without crashing
        monkeypatch.delenv("KB_MASTER_KEK_B64", raising=False)
        monkeypatch.delenv("KANBAN_MASTER_KEK", raising=False)
        monkeypatch.delenv("KB_AUTH_PEPPER_B64", raising=False)
        monkeypatch.delenv("KANBAN_AUTH_PEPPER", raising=False)
        carry_fallback = _read_secrets_carryover(keyring_path)
        assert len(carry_fallback["MASTER_KEK"]) >= 32
        assert len(carry_fallback["KB_AUTH_PEPPER"]) >= 32
    finally:
        secrets_dir.chmod(0o700)
